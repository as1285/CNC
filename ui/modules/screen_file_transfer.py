"""控制台 → 小屏文件：经 gRPC ``ContentType.Gcode`` 把加工程序分片发给小屏。

挂载：控制台子标签「小屏文件」。仅小屏 gRPC 模式可用；串口模式按钮禁用。

协议与 Nest Studio / auto_test3 一致（``core.gcode_screen_transfer``）：
1. begin：总片数、总字节
2. chunk×N：index 从 1，content 为 base64，默认片 256KiB
3. end

载荷为 UTF-8「文件名\\n」+ 正文。支持 .nc/.gcode/.txt/.cnc/.ngc；
超过 8MB 会确认。编码与换行可改。传输在后台线程，避免卡住 UI。
这是把程序存到小屏/主控文件区，不是控制台「逐行执行 Gcode」。
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import (
    FONT_UI_SMALL,
    PAD_PAGE,
    apply_compact_layout,
    make_scroll_text,
    tune_form_control,
    tune_push_button,
)
from ui.qt_widget_shims import QComboBox, QGroupBox, QLabel, QLineEdit, QPushButton, QtStringVar

_ALLOWED_SUFFIXES = (".nc", ".gcode", ".txt", ".cnc", ".ngc")
_LARGE_CONFIRM_BYTES = 8 * 1024 * 1024


class ScreenFileTransferModule:
    """向小屏发送 G-code 文件的可测 UI（需小屏 gRPC）。"""

    def __init__(self, parent, serial_comm, log) -> None:
        """保存主窗口、串口抽象与日志回调。"""
        self.parent = parent
        self.serial_comm = serial_comm
        self.log = log
        self._busy = False
        self._path_var = QtStringVar(value="")
        self._status_var = QtStringVar(value="请选择 .nc / .gcode / .txt 文件")
        self._path_edit: QLineEdit | None = None
        self._encoding_combo: QComboBox | None = None
        self._wrap_combo: QComboBox | None = None
        self._send_btn: QPushButton | None = None
        self._log_text = None
        self._hint_label: QLabel | None = None

    def create_tab(self, notebook) -> None:
        """在控制台子 notebook 上创建「小屏文件」页。"""
        tab = QWidget()
        notebook.addTab(tab, "小屏文件")
        root = QVBoxLayout(tab)
        apply_compact_layout(
            root, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=8
        )

        hint = QLabel(
            "经小屏 gRPC 的 sendMessage（ContentType=Gcode）按 begin/chunk/end 分片发送加工程序"
            "（与 Nest Studio / auto_test3 一致）。需先连接「小屏 gRPC」。"
            "裸文件/文件名头仅供协议联调，小屏通常无法识别。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        self._hint_label = hint
        root.addWidget(hint)

        file_gb = QGroupBox(tab, text="文件")
        file_l = QVBoxLayout(file_gb)
        file_l.setContentsMargins(8, 14, 8, 8)
        file_l.setSpacing(6)

        path_row = QHBoxLayout()
        path_row.setSpacing(6)
        self._path_edit = QLineEdit(tab, textvariable=self._path_var)
        tune_form_control(self._path_edit, chars=40, max_chars=80)
        self._path_edit.setPlaceholderText("选择本地 G-code 文件…")
        path_row.addWidget(self._path_edit, 1)
        browse_btn = QPushButton(tab, text="浏览…", command=self._browse_file, compact=True)
        path_row.addWidget(browse_btn)
        file_l.addLayout(path_row)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(8)
        opt_row.addWidget(QLabel(tab, text="编码"))
        self._encoding_combo = QComboBox(tab)
        self._encoding_combo["values"] = ["utf-8", "gbk", "latin-1"]
        self._encoding_combo.setCurrentIndex(0)
        tune_form_control(self._encoding_combo, chars=10, fixed=True)
        opt_row.addWidget(self._encoding_combo)

        opt_row.addWidget(QLabel(tab, text="包装格式"))
        self._wrap_combo = QComboBox(tab)
        self._wrap_combo.addItem("分片协议 (chunked)", "chunked")
        self._wrap_combo.addItem("裸文件内容 (raw)", "raw")
        self._wrap_combo.addItem("文件名头 (name_header)", "name_header")
        self._wrap_combo.setCurrentIndex(0)
        tune_form_control(self._wrap_combo, chars=24, max_chars=30)
        opt_row.addWidget(self._wrap_combo)
        opt_row.addStretch(1)
        file_l.addLayout(opt_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self._send_btn = QPushButton(
            tab, text="发送到小屏", command=self._on_send_clicked, primary=True
        )
        tune_push_button(self._send_btn, role="default")
        btn_row.addWidget(self._send_btn)
        btn_row.addWidget(
            QPushButton(tab, text="清空日志", command=self._clear_log, compact=True)
        )
        btn_row.addStretch(1)
        file_l.addLayout(btn_row)
        file_l.addWidget(QLabel(tab, textvariable=self._status_var))
        root.addWidget(file_gb)

        log_gb = QGroupBox(tab, text="传输日志")
        log_l = QVBoxLayout(log_gb)
        log_l.setContentsMargins(8, 14, 8, 8)
        log_wrap, self._log_text = make_scroll_text(log_gb, height_lines=14, mono_size=9)
        log_l.addWidget(log_wrap)
        root.addWidget(log_gb, stretch=1)

        self._bind_gcode_rx_callback()
        self.refresh_connection_state()

    def refresh_connection_state(self) -> None:
        """按当前连接方式更新按钮可用状态。"""
        wifi = bool(
            getattr(self.serial_comm, "is_wifi_mode", False)
            and self.serial_comm.is_connected()
        )
        if self._send_btn is not None:
            self._send_btn.setEnabled(wifi and not self._busy)
        if wifi:
            self._status_var.set("小屏 gRPC 已连接，可发送文件")
        elif self.serial_comm.is_connected():
            self._status_var.set("当前为串口模式：请切换到「小屏 gRPC」并连接后再发送")
        else:
            self._status_var.set("未连接：请先用顶部连接条连接小屏 gRPC")

    def _bind_gcode_rx_callback(self) -> None:
        """注册小屏 Gcode 回包，写入本页日志。"""

        def on_gcode(raw: bytes) -> None:
            """收到小屏 Gcode 回包后写入本页日志。"""
            preview = raw[:400].decode("utf-8", errors="replace")
            self._append_log(
                f"收到 Gcode 回包 {len(raw)} 字节: {preview[:200]}"
                + ("…" if len(raw) > 200 else "")
            )

        try:
            self.serial_comm.set_gcode_message_callback(on_gcode)
        except Exception:
            pass

    def _browse_file(self) -> None:
        """选择本地加工程序文件。"""
        path, _ = QFileDialog.getOpenFileName(
            self.parent,
            "选择 G-code 文件",
            self._path_var.get() or "",
            "G-code (*.nc *.gcode *.txt *.cnc *.ngc);;所有文件 (*.*)",
        )
        if path:
            self._path_var.set(path)
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            self._status_var.set(f"已选: {Path(path).name}（{size} 字节）")

    def _clear_log(self) -> None:
        """清空本页传输日志。"""
        if self._log_text is not None:
            self._log_text.clear()

    def _append_log(self, message: str) -> None:
        """线程安全地追加一行传输日志，并写入主日志。"""

        def apply() -> None:
            """主线程追加传输日志并镜像到主日志。"""
            if self._log_text is not None:
                self._log_text.appendPlainText(message)
            self.log(f"[小屏文件] {message}")

        if threading.current_thread() is threading.main_thread():
            apply()
        else:
            self.parent.run_on_ui(apply)

    def _current_encoding(self) -> str:
        """读取编码下拉当前值。"""
        if self._encoding_combo is None:
            return "utf-8"
        text = (self._encoding_combo.currentText() or "utf-8").strip()
        return text or "utf-8"

    def _current_wrap_mode(self) -> str:
        """读取包装格式（优先 userData）。"""
        if self._wrap_combo is None:
            return "chunked"
        data = self._wrap_combo.currentData()
        if data:
            return str(data)
        text = (self._wrap_combo.currentText() or "").lower()
        if "name_header" in text or "文件名" in text:
            return "name_header"
        if "raw" in text or "裸" in text:
            return "raw"
        return "chunked"

    def _on_send_clicked(self) -> None:
        """校验条件后后台发送。"""
        if self._busy:
            return
        path = (self._path_var.get() or "").strip()
        if not path:
            QMessageBox.warning(self.parent, "提示", "请先选择要发送的文件")
            return
        if not Path(path).is_file():
            QMessageBox.warning(self.parent, "提示", f"文件不存在:\n{path}")
            return
        if not self.serial_comm.is_connected() or not self.serial_comm.is_wifi_mode:
            QMessageBox.warning(
                self.parent,
                "提示",
                "请先用顶部连接条切换到「小屏 gRPC」并连接。",
            )
            self.refresh_connection_state()
            return

        try:
            size = os.path.getsize(path)
        except OSError as e:
            QMessageBox.critical(self.parent, "错误", f"无法读取文件大小: {e}")
            return
        if size > _LARGE_CONFIRM_BYTES:
            reply = QMessageBox.question(
                self.parent,
                "确认",
                f"文件约 {size / (1024 * 1024):.1f} MB，将经 gRPC 分片发送，是否继续？",
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        encoding = self._current_encoding()
        wrap_mode = self._current_wrap_mode()
        self._busy = True
        self.refresh_connection_state()
        self._append_log(
            f"开始发送: {Path(path).name}（{size} 字节，encoding={encoding}，wrap={wrap_mode}）"
        )
        self._bind_gcode_rx_callback()

        def worker() -> None:
            """后台经 gRPC 把选中的 G-code 文件发到小屏。"""
            try:
                ok, msg = self.serial_comm.send_gcode_file_to_screen(
                    path, encoding=encoding, wrap_mode=wrap_mode
                )
                self._append_log(("成功: " if ok else "失败: ") + msg)

                def done() -> None:
                    """主线程结束发送并刷新连接状态。"""
                    self._busy = False
                    self._status_var.set(msg)
                    self.refresh_connection_state()
                    if not ok:
                        QMessageBox.warning(self.parent, "发送失败", msg)

                self.parent.run_on_ui(done)
            except Exception as e:
                self._append_log(f"异常: {e}")

                def fail() -> None:
                    """主线程处理发送异常并恢复空闲状态。"""
                    self._busy = False
                    self.refresh_connection_state()
                    QMessageBox.critical(self.parent, "错误", str(e))

                self.parent.run_on_ui(fail)

        threading.Thread(target=worker, daemon=True, name="ScreenGcodeSend").start()
