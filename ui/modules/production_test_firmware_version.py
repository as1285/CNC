"""主窗口顶层「固件版本」：读取各板固件/硬件版本，以及小屏硬件版本和 SN。

版式对齐产测软件整机页：加粗单行，底部两个通栏按钮。
发 ``$V`` 解析 ``*-version`` / ``*-hwd``；发 ``REQUEST_SN_HWVERSION`` 读小屏。
由 ``ProductionTestModule`` 注入发送，回包经 ``handle_rx`` 刷新本页。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import make_scroll_text
from utils.machine_profile import parse_report_sn_hwversion, parse_version_report

# $V 回包里的模组：固件 *-version + 硬件 *-hwd
_MCU_VERSION_ROWS = (
    ("主控", "main-version", "main-hwd"),
    ("刀库", "magazine_tool-version", "magazine_tool-hwd"),
    ("副控", "vice-version", "vice-hwd"),
    ("主轴端板", "spindle_end-version", "spindle_end-hwd"),
    ("第四轴", "extended-axis-version", "extended-axis-hwd"),
    ("电动虎钳", "extended-vise-version", "extended-vise-hwd"),
    ("手轮", "handwheel-version", "handwheel-hwd"),
)


class FirmwareVersionPanel:
    """固件版本独立页：模组版本列表、小屏 SN，以及底部查询按钮。"""

    def __init__(self, host) -> None:
        """保存宿主，并初始化版本等待状态。"""
        self.host = host
        self.result_text = None
        self._waiting_version = False
        self._waiting_sn = False
        self._version_parts: dict[str, str] = {}
        self._mcu_labels: dict[str, QLabel] = {}
        self._version_settle: QTimer | None = None
        self.small_screen_hw_label: QLabel | None = None
        self.sn_label: QLabel | None = None
        self._root: QWidget | None = None

    def build(self, parent: QWidget) -> QWidget:
        """创建版本区和下方日志，返回可挂到页签的根控件。"""
        root = QWidget(parent)
        self._root = root
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        split = QSplitter(Qt.Orientation.Vertical)
        lay.addWidget(split, 1)

        page = QWidget()
        self._build_version(page)
        split.addWidget(page)

        log_wrap, self.result_text = make_scroll_text(root, height_lines=5, read_only=True)
        self.result_text.setMaximumBlockCount(500)
        split.addWidget(log_wrap)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([520, 140])
        return root

    def halt(self) -> None:
        """取消尚未收齐的版本或 SN 等待。"""
        self._waiting_version = False
        self._waiting_sn = False
        if self._version_settle is not None:
            self._version_settle.stop()

    def needs_rx(self) -> bool:
        """判断是否正在等待版本或 SN 回包。"""
        return self._waiting_version or self._waiting_sn

    def handle_rx(self, rx: bytes | str) -> None:
        """解析版本/$V 与 SN 回包并刷新标签。"""
        if not self.needs_rx():
            return
        text = rx.decode("utf-8", errors="ignore") if isinstance(rx, (bytes, bytearray)) else str(rx)
        if not text.strip():
            return
        if self._waiting_sn:
            parsed = parse_report_sn_hwversion(text)
            if parsed is not None:
                self._on_small_screen_version(*parsed)
        if self._waiting_version and "version:" in text.lower():
            self._on_version_chunk(text)

    def _version_line(self, page: QWidget, text: str) -> QLabel:
        """加粗单行文案，字号与产测软件固件版本页一致。"""
        lab = QLabel(text, page)
        lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lab.setStyleSheet(
            "QLabel { font-size: 12pt; font-weight: 700; background: transparent; }"
        )
        return lab

    def _version_full_button(self, page: QWidget, text: str, command) -> QPushButton:
        """整页宽的查询按钮，贴在版本区底部。"""
        btn = QPushButton(text, page)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn.setFixedHeight(36)
        btn.setStyleSheet("QPushButton { min-height: 34px; border-radius: 2px; }")
        btn.clicked.connect(command)
        return btn

    @staticmethod
    def _mcu_line(title: str, fw: str, hw: str) -> str:
        """单行模组版本：「固件版本 x，硬件版本 y」。"""
        return f"{title}：固件版本 {fw}，硬件版本 {hw}"

    def _build_version(self, page: QWidget) -> None:
        """创建固件版本与 SN 查询区。"""
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 16, 20, 12)
        lay.setSpacing(8)
        self._mcu_labels = {}
        for title, fw_key, hw_key in _MCU_VERSION_ROWS:
            lab = self._version_line(page, self._mcu_line(title, "未读取", "未读取"))
            lay.addWidget(lab)
            self._mcu_labels[fw_key] = lab
            self._mcu_labels[hw_key] = lab

        lay.addSpacing(18)
        self.small_screen_hw_label = self._version_line(page, "小屏硬件版本：未读取")
        self.sn_label = self._version_line(page, "SN：未读取")
        lay.addWidget(self.small_screen_hw_label)
        lay.addWidget(self.sn_label)
        lay.addStretch(1)
        lay.addWidget(self._version_full_button(page, "获取固件版本", self._query_version))
        lay.addWidget(
            self._version_full_button(page, "获取sn和小屏固件版本", self._query_sn_and_screen)
        )

    def _log(self, message: str) -> None:
        """写入本页下方日志。"""
        if self.result_text is not None:
            self.result_text.appendPlainText(message)
            return
        append = getattr(self.host, "_append_log", None)
        if callable(append):
            append(message)

    def _send(self, cmd: str) -> None:
        """发送文本指令并写入本页日志。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        client = getattr(self.host, "_client", None)
        if client is not None:
            client.send_text(cmd)
        else:
            self.host.send_command_async(cmd)
        self._log(f"固件版本发送: {cmd}")

    def _query_version(self) -> None:
        """发送 $V 并等待各 MCU 版本分段。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self._version_parts.clear()
        self._waiting_version = True
        self._log("开始读取固件版本，等待返回")
        self._log("正在读取固件及硬件版本...")
        self._send("$V")
        self._arm_version_settle()

    def _query_sn_and_screen(self) -> None:
        """请求 SN 与小屏硬件版本。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self._waiting_sn = True
        self._log("开始读取 SN 和小屏硬件版本")
        self._log("正在读取 SN 和小屏硬件版本...")
        self._send("REQUEST_SN_HWVERSION")

    def _arm_version_settle(self) -> None:
        """启动版本回包收齐定时器。"""
        if self._version_settle is None:
            parent = self._root or self.host._timer_parent()
            self._version_settle = QTimer(parent)
            self._version_settle.setSingleShot(True)
            self._version_settle.timeout.connect(self._finish_version_wait)
        self._version_settle.start(1200)

    def _on_version_chunk(self, text: str) -> None:
        """合并一段 $V 回包并刷新 MCU 标签。"""
        parts = parse_version_report(text)
        changed = False
        for key, value in parts.items():
            if key == "raw" or not value:
                continue
            if self._version_parts.get(key) != value:
                self._version_parts[key] = value
                changed = True
        if not changed:
            return
        self._log(f"固件版本分段数据已收到：{parts.get('raw', text.strip())[:240]}")
        self._refresh_mcu_labels()
        self._arm_version_settle()

    def _refresh_mcu_labels(self) -> None:
        """按已收版本刷新各模组标签。"""
        for title, fw_key, hw_key in _MCU_VERSION_ROWS:
            lab = self._mcu_labels.get(fw_key)
            if lab is None:
                continue
            fw = self._version_parts.get(fw_key) or "未读取"
            hw = self._version_parts.get(hw_key) or "未读取"
            lab.setText(self._mcu_line(title, fw, hw))

    def _finish_version_wait(self) -> None:
        """结束版本等待并汇总日志。"""
        if not self._waiting_version:
            return
        self._waiting_version = False
        bits = [
            f"{title} 固件 {self._version_parts.get(fw, '—')} / 硬件 {self._version_parts.get(hw, '—')}"
            for title, fw, hw in _MCU_VERSION_ROWS
        ]
        self._log("固件及硬件版本读取完成：" + "；".join(bits))

    def _on_small_screen_version(self, board_hw_version: str, sn: str) -> None:
        """显示小屏硬件版本与 SN。"""
        self._waiting_sn = False
        hw = board_hw_version or "—"
        serial = sn or "—"
        if self.small_screen_hw_label is not None:
            self.small_screen_hw_label.setText(f"小屏硬件版本：{hw}")
        if self.sn_label is not None:
            self.sn_label.setText(f"SN：{serial}")
        self._log(f"读取到小屏版本：boardHwVersion={hw}, sn={serial}")
        self._log(f"小屏版本读取完成：硬件版本 {hw}，SN {serial}")
