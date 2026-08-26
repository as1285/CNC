"""实时指令测试：按分组点选主控 0x04 单字节实时指令，看设备是否立即响应。

挂载：主窗口顶层「实时指令测试」。载荷为单字节（急停 0x18、缓停 0x19、
点动停 0x85、加工暂停 ``!`` / 恢复 ``~``、主轴/进给倍率、手轮、喷淋、
描边激光等），走快车道，可打断慢命令的响应等待。

右侧结果框看应答。这些指令不进 G 代码队列，固件应立刻执行。
分组表在本文件 ``_REALTIME_CMD_GROUPS``。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QGroupBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import (
    FONT_UI_SMALL,
    PAD_PAGE,
    apply_compact_layout,
    compact_group_grid,
    make_scroll_page,
    make_scroll_text,
    tune_push_button,
    ui_font,
)

# (分组标题, [(hex, M字/符号, 功能说明), ...])
_REALTIME_CMD_GROUPS: list[tuple[str, list[tuple[int, str, str]]]] = [
    (
        "基本控制",
        [
            (0x85, "—", "点动停止"),
            (0x18, "—", "急停"),
            (0x19, "—", "缓停，不报警"),
            (0xB4, "—", "描边激光开启"),
            (0xB5, "—", "描边激光关闭"),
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
    (
        "主轴灯光",
        [
            (0xEA, "M247", "主轴灯光开"),
            (0xEB, "M248", "主轴灯光关"),
        ],
    ),
]


class RealtimeCmdTestModule:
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

    def create_tab(self) -> None:
        """创建实时指令按钮分组和测试结果区域。"""
        tab = QWidget()
        self.notebook.addTab(tab, "实时指令测试")
        content = QHBoxLayout(tab)
        apply_compact_layout(
            content, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=4
        )

        split = QSplitter(Qt.Orientation.Horizontal)
        content.addWidget(split, 1)

        scroll, inner, inner_layout = make_scroll_page(tab)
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

        split.addWidget(scroll)

        right = QGroupBox("测试结果")
        right.setMinimumWidth(320)
        right_layout = QVBoxLayout(right)
        apply_compact_layout(right_layout, margins=(8, 14, 8, 8), spacing=4)
        rt_outer, self.result_text = make_scroll_text(
            right, height_lines=30, read_only=False, pin_scroll_top=True
        )
        right_layout.addWidget(rt_outer, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([480, 560])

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
            btn.setFont(ui_font(8))
            tune_push_button(btn, role="compact")
            btn.setMaximumWidth(min(120, max(56, len(desc) * 13 + 16)))
            btn.clicked.connect(lambda checked=False, b=hx: self._send_byte(b))
            grid.addWidget(btn, r, c, Qt.AlignmentFlag.AlignLeft)
            tip_parts = [desc, f"0x{hx:02X}"]
            if m_ref and m_ref != "—":
                tip_parts.append(m_ref)
            btn.setToolTip(" · ".join(tip_parts))
