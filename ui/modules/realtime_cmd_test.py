"""实时指令：按分组点选主控 0x04 单字节实时指令，看设备是否立即响应。

挂载：外设测试左栏「实时指令」。载荷为单字节（点动停 0x85、缓停 0x19、
描边激光、喷淋、吹渣等），走快车道，可打断慢命令的响应等待。

应答写到外设页右侧共用的「测试结果」。这些指令不进 G 代码队列，固件应立刻执行。
分组表在本文件 ``_REALTIME_CMD_GROUPS``。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QGroupBox,
    QGridLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import (
    FONT_UI_SMALL,
    compact_group_grid,
    make_scroll_page,
    tune_push_button,
)

# (分组标题, [(hex, M字/符号, 功能说明), ...])
_REALTIME_CMD_GROUPS: list[tuple[str, list[tuple[int, str, str]]]] = [
    (
        "基本控制",
        [
            (0x85, "—", "点动停止"),
            (0x19, "—", "缓停，不报警"),
            (0xB4, "—", "描边激光开启"),
            (0xB5, "—", "描边激光关闭"),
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
    (
        "主轴灯光",
        [
            (0xEA, "M247", "主轴灯光开"),
            (0xEB, "M248", "主轴灯光关"),
        ],
    ),
]


class RealtimeCmdTestModule:
    """外设子页：按分组发送主控 0x04 单字节实时指令。"""

    def __init__(self, parent, notebook, send_command_async, log, is_connected=None):
        """初始化实时指令测试页的依赖和结果区引用。"""
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.log = log
        self.result_text = None
        # is_connected 保留兼容旧调用签名
        self.is_connected = is_connected

    def get_ui_context(self):
        """返回实时指令页的测试结果写入上下文。"""
        return (self.result_text, False)

    def _send_byte(self, hx: int) -> None:
        """通过实时通道发送单字节指令。"""
        self.send_command_async(bytes([hx & 0xFF]), ui_context=self.get_ui_context())

    def create_tab(self, page: QWidget) -> None:
        """把实时指令按钮填进外设子页。应答写到外设右侧共用结果框。"""
        scroll, inner, inner_layout = make_scroll_page(page)
        hint = QLabel(
            "载荷为单字节 hex，走实时消息 0x04（与队列 M 字不同通道）；序号使用「实时消息序号」。"
            "换刀进行中固件会忽略喷淋(0xB8/B9/BA)、主轴喷气(0xE1/E2) 等；专项验证见「换刀专项 → 外设互锁」。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        inner_layout.addWidget(hint)

        for title, items in _REALTIME_CMD_GROUPS:
            cols = 2 if len(items) > 2 else len(items)
            self._add_button_group(inner, inner_layout, title, items, cols=cols)
        inner_layout.addStretch(1)

        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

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
        compact_group_grid(grid)
        grid.setHorizontalSpacing(3)
        grid.setVerticalSpacing(3)
        for i, (hx, m_ref, desc) in enumerate(items):
            r, c = divmod(i, cols)
            btn = QPushButton(desc)
            tune_push_button(btn, role="compact")
            btn.setMaximumWidth(min(120, max(56, len(desc) * 13 + 16)))
            btn.clicked.connect(lambda checked=False, b=hx: self._send_byte(b))
            grid.addWidget(btn, r, c, Qt.AlignmentFlag.AlignLeft)
            tip_parts = [desc, f"0x{hx:02X}"]
            if m_ref and m_ref != "—":
                tip_parts.append(m_ref)
            btn.setToolTip(" · ".join(tip_parts))
