"""主控实时指令（消息 ID 0x04，载荷单字节）专项测试页。"""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import (
    FONT_UI_SMALL,
    PAD_PAGE,
    make_scroll_page,
    make_scroll_text,
    tune_form_control,
    tune_push_button,
    ui_font,
)

# (分组标题, [(hex, M字/符号, 功能说明), ...])
_REALTIME_CMD_GROUPS: list[tuple[str, list[tuple[int, str, str]]]] = [
    (
        "基本控制",
        [
            (0x85, "—", "点动停止"),
            (0x84, "—", "描边激光开启"),
            (0x85, "—", "描边激光关闭"),
            (0x21, "!", "加工中暂停"),
            (0x7E, "~", "加工暂停后开始"),
            (0x3F, "?", "获取机器信息"),
            (0x86, "—", "开始手轮"),
            (0x87, "—", "关闭手轮"),
        ],
    ),
    (
        "喷淋",
        [
            (0xB8, "M7", "左喷淋开"),
            (0xB9, "M8", "右喷淋开"),
            (0xBA, "M9", "喷淋关"),
        ],
    ),
    (
        "吹渣 / 环境",
        [
            (0xDB, "M101", "左后吹渣开"),
            (0xB0, "M104", "右后吹渣开"),
            (0xB1, "M105", "左中吹渣开"),
            (0xB2, "M106", "右中吹渣开"),
            (0xB3, "M107", "吹渣关"),
            (0xDA, "M109", "摄像头吹渣开"),
            (0xA2, "M102", "空气净化风扇开"),
            (0xA3, "M103", "空气净化风扇关"),
        ],
    ),
    (
        "主轴喷气 / 真空 / 照明",
        [
            (0xE1, "M113", "主轴喷气电磁阀开"),
            (0xE2, "M114", "主轴喷气电磁阀关"),
            (0xAB, "M125", "真空吸盘开"),
            (0xAC, "M126", "真空吸盘关"),
            (0xA4, "M138", "照明灯开"),
            (0xA5, "M139", "照明灯关"),
        ],
    ),
    (
        "主轴风扇",
        [
            (0xA8, "M108", "主轴风扇开(100%)"),
            (0xA9, "M110", "主轴风扇关"),
        ],
    ),
    (
        "刀柄 / 虎钳",
        [
            (0xD8, "M233", "紧刀"),
            (0xD9, "M234", "松刀"),
            (0xE4, "M241", "虎钳松开"),
            (0xE5, "M242", "虎钳加紧"),
        ],
    ),
    (
        "状态灯",
        [
            (0xE7, "M244", "状态灯红色"),
            (0xE8, "M245", "状态灯蓝色"),
            (0xE9, "M246", "状态灯绿色"),
        ],
    ),
]

# 加工暂停 / 恢复（实时单字节）
_CMD_PAUSE = 0x21  # !
_CMD_RESUME = 0x7E  # ~


class RealtimeCmdTestModule:
    def __init__(self, parent, notebook, send_command_async, log, is_connected=None):
        """初始化实时指令测试页的依赖和结果区引用。"""
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.log = log
        if is_connected is not None:
            self.is_connected = is_connected
        else:
            self.is_connected = lambda: bool(
                getattr(parent, "serial_comm", None)
                and parent.serial_comm.is_connected()
            )
        self.result_text = None
        self._cycle_stop = threading.Event()
        self._cycle_stop.set()
        self._cycle_thread: threading.Thread | None = None
        self._cycle_gen = 0
        self._interval_edit: QLineEdit | None = None
        self._count_edit: QLineEdit | None = None
        self._cycle_status: QLabel | None = None
        self._btn_cycle_start: QPushButton | None = None
        self._btn_cycle_stop: QPushButton | None = None

    def get_ui_context(self):
        """返回实时指令页的测试结果写入上下文。"""
        return (self.result_text, False)

    def _send_byte(self, hx: int) -> None:
        """通过实时通道发送单字节指令。"""
        self.send_command_async(bytes([hx & 0xFF]), ui_context=self.get_ui_context())

    def create_tab(self) -> None:
        """创建实时指令按钮分组和测试结果区域。"""
        tab = QWidget()
        self.notebook.addTab(tab, "实时指令测试")
        content = QHBoxLayout(tab)
        content.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])

        scroll, inner, inner_layout = make_scroll_page(tab)
        content.addWidget(scroll, 1)

        hint = QLabel(
            "载荷为单字节 hex，走实时消息 0x04（与队列 M 字不同通道）；序号使用「实时消息序号」。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        inner_layout.addWidget(hint)

        self._add_pause_resume_cycle_group(inner, inner_layout)

        for title, items in _REALTIME_CMD_GROUPS:
            cols = 2 if len(items) > 2 else len(items)
            self._add_button_group(inner, inner_layout, title, items, cols=cols)

        inner_layout.addStretch()

        right = QGroupBox("测试结果")
        right.setMinimumWidth(400)
        right_layout = QVBoxLayout(right)
        rt_outer, self.result_text = make_scroll_text(
            right, height_lines=30, read_only=False, pin_scroll_top=True
        )
        right_layout.addWidget(rt_outer)
        content.addWidget(right, 1)

    def _add_button_group(
        self,
        parent: QWidget,
        parent_layout: QVBoxLayout,
        title: str,
        items: list[tuple[int, str, str]],
        *,
        cols: int,
    ) -> None:
        """按分组配置创建实时指令按钮网格。"""
        lf = QGroupBox(title)
        parent_layout.addWidget(lf)
        grid = QGridLayout(lf)
        grid.setContentsMargins(6, 12, 6, 6)
        grid.setHorizontalSpacing(3)
        grid.setVerticalSpacing(3)
        for i, (hx, m_ref, desc) in enumerate(items):
            r, c = divmod(i, cols)
            btn = QPushButton(desc)
            btn.setFont(ui_font(8))
            tune_push_button(btn, role="compact")
            btn.setMaximumWidth(min(120, max(56, len(desc) * 13 + 16)))
            btn.clicked.connect(lambda checked=False, b=hx: self._send_byte(b))
            grid.addWidget(btn, r, c, Qt.AlignmentFlag.AlignLeft)
            tip_parts = [desc, f"0x{hx:02X}"]
            if m_ref and m_ref != "—":
                tip_parts.append(m_ref)
            btn.setToolTip(" · ".join(tip_parts))

    def _add_pause_resume_cycle_group(self, parent: QWidget, parent_layout: QVBoxLayout) -> None:
        """反复交替发送「开始(~)」与「暂停(!)」，间隔可自定义。"""
        gb = QGroupBox("反复暂停/开始加工测试")
        parent_layout.addWidget(gb)
        lay = QVBoxLayout(gb)
        lay.setContentsMargins(8, 14, 8, 8)
        lay.setSpacing(6)

        tip = QLabel(
            "按设定间隔交替发送 ~（加工暂停后开始）与 !（加工中暂停）。"
            "次数填 0 表示一直循环直到点停止。"
        )
        tip.setFont(QFont(FONT_UI_SMALL, 9))
        tip.setWordWrap(True)
        lay.addWidget(tip)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("间隔(ms):"))
        self._interval_edit = QLineEdit("2000")
        self._interval_edit.setFixedWidth(80)
        self._interval_edit.setToolTip("每次开始/暂停之间的等待毫秒数，最小 100")
        tune_form_control(self._interval_edit)
        row.addWidget(self._interval_edit)

        row.addWidget(QLabel("次数:"))
        self._count_edit = QLineEdit("0")
        self._count_edit.setFixedWidth(64)
        self._count_edit.setToolTip("完整「开始→暂停」轮数；0=无限循环")
        tune_form_control(self._count_edit)
        row.addWidget(self._count_edit)

        self._btn_cycle_start = QPushButton("开始测试")
        tune_push_button(self._btn_cycle_start, role="compact")
        self._btn_cycle_start.clicked.connect(self.start_pause_resume_cycle)
        row.addWidget(self._btn_cycle_start)

        self._btn_cycle_stop = QPushButton("停止")
        tune_push_button(self._btn_cycle_stop, role="compact")
        self._btn_cycle_stop.clicked.connect(self.stop_pause_resume_cycle)
        self._btn_cycle_stop.setEnabled(False)
        row.addWidget(self._btn_cycle_stop)
        row.addStretch(1)
        lay.addLayout(row)

        self._cycle_status = QLabel("状态: 空闲")
        self._cycle_status.setFont(QFont(FONT_UI_SMALL, 9))
        lay.addWidget(self._cycle_status)

    def _append_result(self, message: str) -> None:
        """把一行结果写到本页结果区与主日志。"""
        line = message.rstrip("\n") + "\n"

        def _ui() -> None:
            rt = self.result_text
            if rt is None:
                return
            try:
                rt.appendPlainText(line.rstrip("\n"))
            except Exception:
                pass

        run_on_ui = getattr(self.parent, "run_on_ui", None)
        if callable(run_on_ui):
            run_on_ui(_ui)
        else:
            _ui()
        try:
            self.log(message.rstrip("\n"), "INFO")
        except Exception:
            pass

    def _set_cycle_ui_running(self, running: bool) -> None:
        """更新开始/停止按钮与状态文案。"""

        def _ui() -> None:
            if self._btn_cycle_start is not None:
                self._btn_cycle_start.setEnabled(not running)
            if self._btn_cycle_stop is not None:
                self._btn_cycle_stop.setEnabled(running)
            if self._interval_edit is not None:
                self._interval_edit.setEnabled(not running)
            if self._count_edit is not None:
                self._count_edit.setEnabled(not running)
            if self._cycle_status is not None and not running:
                self._cycle_status.setText("状态: 空闲")

        run_on_ui = getattr(self.parent, "run_on_ui", None)
        if callable(run_on_ui):
            run_on_ui(_ui)
        else:
            _ui()

    def _set_cycle_status(self, text: str) -> None:
        """刷新状态标签。"""

        def _ui() -> None:
            if self._cycle_status is not None:
                self._cycle_status.setText(text)

        run_on_ui = getattr(self.parent, "run_on_ui", None)
        if callable(run_on_ui):
            run_on_ui(_ui)
        else:
            _ui()

    def start_pause_resume_cycle(
        self,
        *,
        interval_ms: int | None = None,
        count: int | None = None,
    ) -> None:
        """开始反复发送开始(~) / 暂停(!)。interval_ms/count 可从控制台覆盖。"""
        if not self._cycle_stop.is_set():
            QMessageBox.information(self.parent, "提示", "反复暂停/开始测试已在进行中")
            return
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接串口或小屏 gRPC")
            return

        if interval_ms is None:
            try:
                interval_ms = int(
                    float((self._interval_edit.text() if self._interval_edit else "2000").strip())
                )
            except ValueError:
                interval_ms = 2000
        interval_ms = max(100, min(int(interval_ms), 600_000))

        if count is None:
            try:
                count = int(float((self._count_edit.text() if self._count_edit else "0").strip()))
            except ValueError:
                count = 0
        count = max(0, min(int(count), 100_000))
        infinite = count == 0
        interval_sec = interval_ms / 1000.0

        # 同步控件显示（控制台启动时）
        if self._interval_edit is not None:
            self._interval_edit.setText(str(interval_ms))
        if self._count_edit is not None:
            self._count_edit.setText(str(count))

        self._cycle_stop.clear()
        self._cycle_gen += 1
        gen = self._cycle_gen
        self._set_cycle_ui_running(True)
        rounds_desc = "无限" if infinite else str(count)
        self._append_result(
            f"=== 反复暂停/开始加工：间隔 {interval_ms} ms，轮数 {rounds_desc} ==="
        )
        self._set_cycle_status(f"状态: 运行中（间隔 {interval_ms} ms）")

        def worker() -> None:
            round_i = 0
            stopped_early = False
            try:
                while True:
                    if self._cycle_stop.is_set() or gen != self._cycle_gen:
                        stopped_early = True
                        break
                    if not self.is_connected():
                        self._append_result("连接已断开，停止反复暂停/开始测试")
                        stopped_early = True
                        break
                    if not infinite and round_i >= count:
                        break
                    round_i += 1
                    label = f"{round_i}" if infinite else f"{round_i}/{count}"
                    self._set_cycle_status(f"状态: 第 {label} 轮 — 发送开始(~)")
                    self._append_result(f"[{label}] 开始加工 ~ (0x7E)")
                    self._send_byte(_CMD_RESUME)
                    if self._cycle_stop.wait(interval_sec) or gen != self._cycle_gen:
                        stopped_early = True
                        break
                    if not self.is_connected():
                        self._append_result("连接已断开，停止反复暂停/开始测试")
                        stopped_early = True
                        break
                    self._set_cycle_status(f"状态: 第 {label} 轮 — 发送暂停(!)")
                    self._append_result(f"[{label}] 暂停加工 ! (0x21)")
                    self._send_byte(_CMD_PAUSE)
                    if self._cycle_stop.wait(interval_sec) or gen != self._cycle_gen:
                        stopped_early = True
                        break
                if stopped_early:
                    self._append_result(f"已停止（完成 {round_i} 轮）")
                else:
                    self._append_result(f"反复暂停/开始加工完成，共 {round_i} 轮")
            except Exception as e:
                self._append_result(f"反复暂停/开始异常: {e}")
            finally:
                if gen == self._cycle_gen:
                    self._cycle_stop.set()
                    self._set_cycle_ui_running(False)

        self._cycle_thread = threading.Thread(
            target=worker, daemon=True, name="PauseResumeCycle"
        )
        self._cycle_thread.start()

    def stop_pause_resume_cycle(self) -> None:
        """停止反复暂停/开始循环（由后台线程收尾并写日志）。"""
        if self._cycle_stop.is_set():
            return
        self._cycle_stop.set()
