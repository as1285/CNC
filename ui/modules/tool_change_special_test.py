"""专项测试 → 换刀专项测试：按产品换刀逻辑做手工场景联调，并登记通过/失败。

挂载：主窗口「专项测试」子标签，与回零并列。一键自动化在顶层「点检测试」。

本页不跑自动状态机，而是把还刀 / 拿刀 / 刀库 / 主轴末端 / 换刀过程互锁
做成场景卡片。每张卡写清前置条件、操作、期望结果；点「执行触发」发
T0/T1、M117/M118、松紧刀、喷淋、暂停/恢复等指令，人工对照现场后勾选
未测/通过/失败/跳过。

场景分组（与固件换刀文档对齐）：
- 还刀 R1–R8：空刀还刀、刀号不符、RFID 刀位占用、还刀途中塞刀等
- 拿刀 P1–P5：空刀取刀、取刀失败、已是目标刀等
- 刀库 / 主轴末端 / 过程互锁：开门、探针、紧松刀、喷淋互锁

发令走主窗口 ``_send_command_async``。结果可导出文本，便于对照 5.3 换刀分支。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import (
    FONT_UI_SMALL,
    PAD_PAGE,
    current_palette,
    apply_compact_layout,
    make_scroll_text,
    scroll_text_view,
    tune_form_control,
    tune_push_button,
    ui_font,
)
from utils.tool_change_cmd import ensure_tool_change_command, tool_change_command


class _Verdict(str, Enum):
    """场景人工判定：未测 / 通过 / 失败 / 跳过。"""

    UNTESTED = "未测"
    PASS = "通过"
    FAIL = "失败"
    SKIP = "跳过"


# 场景卡发令按钮文案（未列出的仍用「执行触发 (cmd)」）
_TRIGGER_LABELS: dict[str, str] = {
    "M117": "开门 (M117)",
    "M118": "关门 (M118)",
    "!": "暂停 (!)",
    "~": "恢复 (~)",
    "M121": "探针上 (M121)",
    "M122": "探针下 (M122)",
    "M233": "紧刀 (M233)",
    "M234": "松刀 (M234)",
    "$T": "$T 刀库信息",
    "$A": "$A RFID",
    "M124": "对刀 (M124)",
    "0xB8": "左喷淋开 (0xB8)",
    "0xB9": "右喷淋开 (0xB9)",
    "0xBA": "喷淋关 (0xBA)",
    "0xE1": "主轴喷气开 (0xE1)",
    "0xE2": "主轴喷气关 (0xE2)",
}

_HEX_BYTE_RE = re.compile(r"^0x([0-9A-Fa-f]{1,2})$")


def _parse_trigger_cmds(raw: str) -> list[str]:
    """支持单条，或用 / 、 , 、| 分隔的多条指令。空格留给 ``T0 M06`` 这类一行多字。"""
    if not (raw or "").strip():
        return []
    return [ensure_tool_change_command(p) for p in re.split(r"[/,|]+", raw.strip()) if p.strip()]


def _trigger_button_label(cmd: str) -> str:
    """把触发指令映射为按钮文案，未登记的仍用「执行触发」。"""
    key = cmd.strip()
    if key in _TRIGGER_LABELS:
        return _TRIGGER_LABELS[key]
    # 统一 0xB8 / 0xb8
    m = _HEX_BYTE_RE.match(key)
    if m:
        norm = f"0x{int(m.group(1), 16):02X}"
        if norm in _TRIGGER_LABELS:
            return _TRIGGER_LABELS[norm]
    return f"执行触发 ({cmd})"


def _coerce_send_payload(cmd: str) -> str | bytes:
    """``0xHH`` → 实时单字节；其余按队列字符串下发。"""
    m = _HEX_BYTE_RE.match((cmd or "").strip())
    if m:
        return bytes([int(m.group(1), 16)])
    return cmd


@dataclass
class _Scenario:
    """一张换刀场景卡：前置、操作、预期与人工判定。"""

    sid: str
    title: str
    setup: str
    action: str
    expect: str
    trigger_cmd: str = ""
    notes: str = ""
    verdict: _Verdict = field(default=_Verdict.UNTESTED)

    def trigger_cmds(self) -> list[str]:
        """拆分本场景要下发的触发指令列表。"""
        return _parse_trigger_cmds(self.trigger_cmd)


# ---------------------------------------------------------------------------
# 场景定义（与产品换刀逻辑文档对齐）
# ---------------------------------------------------------------------------

_RETURN_SCENARIOS: list[_Scenario] = [
    _Scenario(
        "R1",
        "场景一：T0 空刀还刀",
        "当前刀号 T0，实际主轴无刀（T0）",
        "执行 T0 还刀指令",
        "先去对刀仪检测，检测无刀后，直接结束还刀",
        "T0",
    ),
    _Scenario(
        "R2",
        "场景二：刀号 T0 但实际有刀",
        "当前刀号 T0，实际主轴夹着 T1",
        "执行 T0 还刀指令",
        "先去对刀仪检测，检测到有刀后，直接报警",
        "T0",
    ),
    _Scenario(
        "R3",
        "场景三：正常还刀 T1→T0",
        "当前刀号 T1，实际为 T1；RFID 检测 T1 刀位无刀",
        "执行 T0 还刀指令",
        "对刀仪检测到有刀 → 归还 T1 → 再对刀仪检测无刀 → 还刀完成",
        "T0",
    ),
    _Scenario(
        "R4",
        "场景四：还刀失败（对刀仪仍有刀）",
        "当前刀号 T1，实际为 T1；RFID 检测 T1 刀位无刀；人为制造还刀失败",
        "执行 T0 还刀指令",
        "对刀仪检测到有刀 → 尝试归还 T1 → 再对刀仪检测仍有刀 → 直接报警",
        "T0",
    ),
    _Scenario(
        "R5",
        "场景五：目标刀位已有刀（RFID）",
        "当前刀号 T1，实际为 T1；RFID 检测 T1 刀位已有刀（须保证 RFID/标签可靠）",
        "执行 T0 还刀指令",
        "对刀仪检测到有刀后，RFID 发现 T1 有刀 → 直接报警",
        "T0",
        notes="保障 RFID 可靠性及刀具必须有标签",
    ),
    _Scenario(
        "R6",
        "场景六：还刀途中往 T1 塞刀（极端）",
        "当前刀号 T1，实际为 T1；还刀时 T1 检测无刀",
        "执行 T0 → 发送暂停 → 在 T1 刀位塞刀 → 再恢复还刀",
        "还刀到 T1 前全程检测 T1 是否有刀；若存在则直接报警",
        "T0/!/~",
        notes="先点「执行触发 (T0 M06)」启动还刀，过程中用「暂停/恢复」再塞刀；恢复后应报警",
    ),
    _Scenario(
        "R7",
        "场景七：刀号 T1 但实际无刀",
        "当前刀号 T1，实际主轴无刀（T0）",
        "执行 T0 还刀指令",
        "先去对刀仪检测，检测到无刀后，直接报警",
        "T0",
    ),
    _Scenario(
        "R8",
        "场景八：刀号 T1 实际为 T2",
        "当前刀号 T1，实际夹着 T2（无法识别夹持刀号）",
        "执行 T0 还刀指令",
        "对刀仪有刀后：若 T1 刀位有刀走场景五；若无刀走场景三；无法判断夹持是哪把刀",
        "T0",
    ),
]

_PICK_SCENARIOS: list[_Scenario] = [
    _Scenario(
        "P1",
        "场景一：空刀正常拿 T1",
        "当前刀号 T0，实际 T0，目标 T1",
        "执行 T1 换刀",
        "对刀仪无刀 → 去拿 T1 → 再到对刀仪确认有刀 → 完成",
        "T1",
    ),
    _Scenario(
        "P2",
        "场景二：拿刀失败（对刀仪仍无刀）",
        "当前刀号 T0，实际 T0，目标 T1；人为制造拿刀失败",
        "执行 T1 换刀",
        "对刀仪无刀 → 去拿 T1 → 再到对刀仪仍无刀 → 直接报警",
        "T1",
    ),
    _Scenario(
        "P3",
        "场景三：刀号 T0 但实际有刀要拿刀",
        "当前刀号 T0，实际已夹 T1，目标 T1",
        "执行 T1 换刀",
        "先去对刀仪检测，检测到有刀，直接报警",
        "T1",
    ),
    _Scenario(
        "P4",
        "场景四：已是目标刀，直接结束",
        "当前刀号 T1，实际 T1，目标 T1",
        "执行 T1 换刀",
        "对刀仪检测到有刀，结束换刀流程",
        "T1",
    ),
    _Scenario(
        "P5",
        "场景五：刀号 T1 实际为 T2，目标 T1",
        "当前刀号 T1，实际 T2，目标 T1",
        "执行 T1 换刀",
        "走场景四逻辑；当前无法判断夹持是哪把刀",
        "T1",
    ),
    _Scenario(
        "P6",
        "场景六：T1→T2 正常换刀",
        "当前刀号 T1，实际 T1，目标 T2；RFID 检测 T1 位无刀",
        "执行 T2 换刀",
        "对刀仪有刀 + RFID T1 无刀 → 还 T1 → 对刀仪无刀 → 拿 T2 → 对刀成功 → 完成",
        "T2",
        notes="若 RFID 检测到 T1 有刀会报警",
    ),
    _Scenario(
        "P7",
        "场景七：换刀时 T1 刀位已有刀",
        "当前刀号 T1，实际 T1，目标 T2；RFID 检测 T1 位有刀",
        "执行 T2 换刀",
        "检测到 T1 位有刀，直接报警",
        "T2",
    ),
    _Scenario(
        "P8",
        "场景八：换刀过程中 T1 未能成功还刀",
        "当前刀号 T1，实际 T1，目标 T2；RFID T1 无刀；人为使还刀失败",
        "执行 T2 换刀",
        "对刀仪有刀 → 去还 T1 → 再对刀仪仍有刀 → 直接报警",
        "T2",
    ),
    _Scenario(
        "P9",
        "场景九：刀号 T1 实际无刀，目标 T1",
        "当前刀号 T1，实际 T0（无刀），目标 T1",
        "执行 T1 换刀",
        "对刀仪无刀时把当前刀具设为 T0，再去拿 T1",
        "T1",
    ),
]

_MAGAZINE_SCENARIOS: list[_Scenario] = [
    _Scenario(
        "M1",
        "场景一：过程中刀库门未打开",
        "准备执行还刀/换刀，但刀库门保持关闭",
        "执行 T0 或 Tn",
        "还刀/换刀终止，机器报警",
        "T0",
    ),
    _Scenario(
        "M2",
        "场景二：过程中发送开关门指令",
        "还刀/换刀进行中",
        "发送 M117/M118",
        "发送的开关门指令不执行",
        "M117/M118",
        notes="换刀进行中点本卡「开门/关门」尝试下发，预期指令不执行",
    ),
    _Scenario(
        "M3",
        "场景三：过程中手动关闭刀库门",
        "还刀/换刀进行中，刀库门已打开",
        "手动关闭刀库门",
        "检测刀库关闭，机器直接报警",
        "",
    ),
    _Scenario(
        "M4",
        "场景四：过程中需要开门",
        "还刀/换刀需要开门时",
        "观察刀库门动作",
        "刀库门打开，继续执行流程",
        "",
    ),
    _Scenario(
        "M5",
        "场景五：无刀库但 GCODE 含换刀/还刀",
        "机床配置为无刀库",
        "执行含 T/还刀 的程序或指令",
        "机器直接报警",
        "T1",
    ),
    _Scenario(
        "M6",
        "场景六：对刀仪探测前已被触发",
        "对刀仪在探测前已处于触发状态",
        "执行还刀/换刀或对刀探测",
        "机器报警",
        "M124",
    ),
    _Scenario(
        "M7",
        "场景七：对刀仪失效无法触发",
        "对刀仪失效或无法被触发",
        "执行还刀/换刀或对刀探测",
        "机器报警",
        "M124",
    ),
]

_SPINDLE_SCENARIOS: list[_Scenario] = [
    _Scenario(
        "S1",
        "场景一：松紧刀失败",
        "换刀/还刀过程中人为制造松紧刀失败",
        "执行换刀/还刀",
        "机器报警",
        "T1",
    ),
    _Scenario(
        "S2",
        "场景二：探针未收回",
        "换刀/还刀前探针处于未收回状态",
        "执行换刀/还刀",
        "先收回探针；成功则继续，否则报警",
        "M122/T1",
        notes="可先点「探针下 (M122)」放下探针，再点「执行触发 (T1 M06)」",
    ),
    _Scenario(
        "S3",
        "场景三：主轴末端板掉线",
        "换刀/还刀过程中断开主轴末端板通信",
        "执行换刀/还刀并掉线",
        "机器报警",
        "T1",
    ),
]

# 对齐固件：tool_change_active 时忽略喷淋/冷却/主轴喷气等实时指令
_INTERLOCK_SCENARIOS: list[_Scenario] = [
    _Scenario(
        "I1",
        "换刀中实时左/右喷淋开无效",
        "换刀或还刀进行中（tool_change_active）",
        "先 T1 启动换刀，过程中点左喷淋开 / 右喷淋开实时指令",
        "喷淋不动作；换刀流程不被打断",
        "T1/0xB8/0xB9",
        notes="固件：CMD_OPEN_L/R_COOLANT 在 tool_change_active 时直接忽略",
    ),
    _Scenario(
        "I2",
        "换刀中实时喷淋关无效",
        "换刀前先开喷淋；再进入换刀过程",
        "换刀进行中点喷淋关实时指令",
        "喷淋状态不变（关指令被忽略）；换刀继续",
        "T1/0xBA",
        notes="固件：CMD_CLOSE_COOLANT 在 tool_change_active 时忽略",
    ),
    _Scenario(
        "I3",
        "换刀中主轴喷气开/关无效",
        "换刀或还刀进行中",
        "过程中点主轴喷气开、再点关（实时 0xE1/0xE2）",
        "喷气阀不动作；换刀流程不被打断",
        "T1/0xE1/0xE2",
        notes="固件：CMD_M113/M114 在 tool_change_active 时忽略",
    ),
    _Scenario(
        "I4",
        "换刀结束后喷淋/喷气恢复可控",
        "刚完成一次换刀，机器空闲",
        "依次发左喷淋开→关、主轴喷气开→关",
        "均可正常执行，界面/实际与指令一致",
        "0xB8/0xBA/0xE1/0xE2",
        notes="对照 I1～I3：非换刀态应生效",
    ),
]

_OPTIMIZE_NOTES = (
    "已纳入「五、换刀过程外设互锁」：tool_change_active 时屏蔽喷淋/冷却/主轴喷气实时指令"
    "（见 stm32Grbl 新换刀方案）。其它优化项仍可由产品补充。"
)

_CATEGORIES: list[tuple[str, list[_Scenario]]] = [
    ("一、还刀流程场景", _RETURN_SCENARIOS),
    ("二、拿刀流程场景", _PICK_SCENARIOS),
    ("三、刀库 / 对刀仪相关", _MAGAZINE_SCENARIOS),
    ("四、主轴末端板相关", _SPINDLE_SCENARIOS),
    ("五、换刀过程外设互锁", _INTERLOCK_SCENARIOS),
]


class _CollapsibleSection(QWidget):
    """简易可折叠分组。"""

    def __init__(self, title: str, expanded: bool = True, parent=None):
        """创建可折叠分组标题与内容区。"""
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._btn = QPushButton(title)
        self._btn.setCheckable(True)
        self._btn.setChecked(expanded)
        self._btn.setFont(ui_font(9))
        _p = current_palette()
        self._btn.setStyleSheet(
            "QPushButton { text-align: left; padding: 5px 8px; "
            f"border: 1px solid {_p.border}; background: {_p.control_bg}; font-weight: bold; }}"
        )
        self._btn.toggled.connect(self._on_toggle)
        root.addWidget(self._btn)
        self._body = QWidget()
        self.body_layout = QVBoxLayout(self._body)
        self.body_layout.setContentsMargins(6, 6, 6, 6)
        self.body_layout.setSpacing(6)
        self._body.setVisible(expanded)
        root.addWidget(self._body)

    def _on_toggle(self, checked: bool) -> None:
        """折叠按钮切换时显示或隐藏内容区。"""
        self._body.setVisible(checked)

    def set_expanded(self, expanded: bool) -> None:
        """外部展开或收起本分组。"""
        self._btn.setChecked(expanded)


class ToolChangeSpecialTestModule:
    """换刀专项：场景清单 + 辅助发令 + 通过/失败登记。"""

    def __init__(self, parent, notebook, send_command_async, is_connected, log):
        """保存主窗口回调并展开全部换刀场景。"""
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.result_text = None
        self._scenarios: list[_Scenario] = []
        for _, items in _CATEGORIES:
            self._scenarios.extend(items)
        self._verdict_groups: dict[str, QButtonGroup] = {}
        self._scenario_cards: dict[str, QFrame] = {}
        self._category_sections: list[_CollapsibleSection] = []
        self._opt_section: _CollapsibleSection | None = None
        self._filter_untested: QCheckBox | None = None
        self._summary_label: QLabel | None = None
        self._tool_edit: QLineEdit | None = None

    def create_tab(self, notebook=None, *, page: QWidget | None = None) -> None:
        """创建换刀专项页；notebook 可挂到「专项测试」子页；page 为占位页时填入。"""
        if page is not None:
            tab = page
        else:
            target = notebook if notebook is not None else self.notebook
            tab = QWidget()
            target.addTab(tab, "换刀专项测试")
        if tab.layout() is not None:
            return
        root = QVBoxLayout(tab)
        apply_compact_layout(root, spacing=6)

        hint = QLabel("按场景前置条件摆机 → 执行触发 → 对照预期 → 登记通过/失败（多数需人工配合）。")
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        hint.setToolTip(
            "按换刀逻辑场景做专项联调：先按「前置条件」摆好主轴/刀库/RFID 状态，"
            "再点「执行触发」下发指令，观察是否符合「预期」，最后登记通过/失败。"
            "多数场景需人工配合（塞刀、关门、掉线等），本页不自动判定报警文案。"
        )
        root.addWidget(hint)

        root.addWidget(self._build_sticky_toolbar(tab))

        helper_sec = _CollapsibleSection("更多辅助指令（探针/紧松刀等）", expanded=False)
        helper_sec.body_layout.setContentsMargins(0, 0, 0, 0)
        helper_sec.body_layout.addWidget(self._build_helper_extra(helper_sec._body))
        root.addWidget(helper_sec)

        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split, 1)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_host = QWidget()
        left_l = QVBoxLayout(left_host)
        apply_compact_layout(left_l, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=8)

        self._category_sections.clear()
        for cat_title, items in _CATEGORIES:
            sec = _CollapsibleSection(cat_title, expanded=True)
            for sc in items:
                card = self._build_scenario_card(sc)
                self._scenario_cards[sc.sid] = card
                sec.body_layout.addWidget(card)
            self._category_sections.append(sec)
            left_l.addWidget(sec)

        self._opt_section = _CollapsibleSection("六、换刀逻辑优化项", expanded=False)
        opt_lbl = QLabel(_OPTIMIZE_NOTES)
        opt_lbl.setWordWrap(True)
        self._opt_section.body_layout.addWidget(opt_lbl)
        left_l.addWidget(self._opt_section)
        left_l.addStretch(1)
        left_scroll.setWidget(left_host)
        split.addWidget(left_scroll)

        right = QGroupBox("测试记录")
        right_l = QVBoxLayout(right)
        self._summary_label = QLabel("汇总: 未测 —")
        self._summary_label.setFont(ui_font(9))
        self._summary_label.setWordWrap(True)
        right_l.addWidget(self._summary_label)
        btn_row = QHBoxLayout()
        for text, handler in (
            ("刷新汇总", self._refresh_summary),
            ("全部重置", self._reset_all_verdicts),
            ("导出记录", self._export_results),
            ("清空日志", self._clear_log),
        ):
            b = QPushButton(text)
            tune_push_button(b, role="compact")
            b.clicked.connect(handler)
            btn_row.addWidget(b)
        btn_row.addStretch(1)
        right_l.addLayout(btn_row)
        rt_wrap, self.result_text = make_scroll_text(
            right, height_lines=28, read_only=False, pin_scroll_top=True
        )
        right_l.addWidget(rt_wrap, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([720, 480])

        self._append("=== 换刀专项测试就绪 ===")
        self._refresh_summary()

    def _build_sticky_toolbar(self, parent: QWidget) -> QWidget:
        """构建顶部快捷发令条与筛选/展开按钮。"""
        host = QFrame(parent)
        host.setFrameShape(QFrame.Shape.StyledPanel)
        _p = current_palette()
        host.setStyleSheet(f"QFrame {{ background: {_p.surface}; border: 1px solid {_p.border}; border-radius: 4px; }}")
        lay = QVBoxLayout(host)
        apply_compact_layout(lay, margins=(6, 4, 6, 4), spacing=4)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        row1.addWidget(QLabel("Tn:"))
        self._tool_edit = QLineEdit("1")
        self._tool_edit.setFixedWidth(40)
        tune_form_control(self._tool_edit)
        row1.addWidget(self._tool_edit)
        for label, cmd in (("还刀 T0 M06", tool_change_command(0)), ("换刀 Tn", None), ("解锁 $X", "$X")):
            btn = QPushButton(label)
            tune_push_button(btn, role="compact")
            if cmd is None:
                btn.clicked.connect(self._send_target_tool)
            else:
                btn.clicked.connect(lambda checked=False, c=cmd: self._send(c))
            row1.addWidget(btn)
        for label, cmd in (("$T", "$T"), ("$A", "$A"), ("开门", "M117"), ("关门", "M118"), ("暂停", "!"), ("恢复", "~")):
            btn = QPushButton(label)
            tune_push_button(btn, role="compact")
            btn.clicked.connect(lambda checked=False, c=cmd: self._send(c))
            row1.addWidget(btn)
        row1.addStretch(1)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        self._filter_untested = QCheckBox("仅未测")
        self._filter_untested.setFont(QFont(FONT_UI_SMALL, 9))
        self._filter_untested.setToolTip("勾选后只显示尚未登记通过/失败/跳过的场景")
        self._filter_untested.toggled.connect(self._apply_untested_filter)
        row2.addWidget(self._filter_untested)
        b_exp = QPushButton("全部展开")
        tune_push_button(b_exp, role="compact")
        b_exp.clicked.connect(lambda: self._set_all_sections_expanded(True))
        row2.addWidget(b_exp)
        b_col = QPushButton("全部折叠")
        tune_push_button(b_col, role="compact")
        b_col.clicked.connect(lambda: self._set_all_sections_expanded(False))
        row2.addWidget(b_col)
        row2.addStretch(1)
        tip = QLabel("探针/紧松刀等见下方「更多辅助指令」")
        tip.setFont(QFont(FONT_UI_SMALL, 9))
        tip.setObjectName("hintMuted")
        row2.addWidget(tip)
        lay.addLayout(row2)
        return host

    def _build_helper_extra(self, parent: QWidget) -> QWidget:
        """构建探针/紧松刀等折叠区辅助按钮。"""
        host = QWidget(parent)
        lay = QVBoxLayout(host)
        apply_compact_layout(lay, margins=(4, 4, 4, 4), spacing=4)
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        helpers = (
            ("对刀 M124", "M124"),
            ("紧刀 M233", "M233"),
            ("松刀 M234", "M234"),
            ("探针上 M121", "M121"),
            ("探针下 M122", "M122"),
        )
        for i, (label, cmd) in enumerate(helpers):
            btn = QPushButton(label)
            tune_push_button(btn, role="compact")
            btn.clicked.connect(lambda checked=False, c=cmd: self._send(c))
            grid.addWidget(btn, 0, i)
        lay.addLayout(grid)
        tip = QLabel("暂停/恢复用于还刀场景六：流程中暂停→塞刀→再恢复（快捷条已有）")
        tip.setFont(QFont(FONT_UI_SMALL, 9))
        tip.setObjectName("hintMuted")
        lay.addWidget(tip)
        return host

    def _build_scenario_card(self, sc: _Scenario) -> QFrame:
        """生成一张场景卡：说明、触发按钮与判定单选。"""
        card = QFrame()
        card.setFrameShape(QFrame.Shape.StyledPanel)
        _p = current_palette()
        card.setStyleSheet(
            f"QFrame {{ border: 1px solid {_p.border}; border-radius: 4px; background: {_p.surface}; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(3)

        title = QLabel(f"{sc.sid}  {sc.title}")
        title.setFont(ui_font(9))
        title.setStyleSheet("font-weight: bold; border: none; background: transparent;")
        lay.addWidget(title)

        for label, text in (
            ("前置", sc.setup),
            ("操作", sc.action),
            ("预期", sc.expect),
        ):
            row = QLabel(f"{label}：{text}")
            row.setWordWrap(True)
            row.setFont(QFont(FONT_UI_SMALL, 9))
            row.setStyleSheet("border: none; background: transparent;")
            lay.addWidget(row)
        if sc.notes:
            note = QLabel(f"备注：{sc.notes}")
            note.setWordWrap(True)
            note.setFont(QFont(FONT_UI_SMALL, 9))
            note.setStyleSheet(f"border: none; background: transparent; color: {current_palette().muted_fg};")
            lay.addWidget(note)

        ctrl = QHBoxLayout()
        for cmd in sc.trigger_cmds():
            run_btn = QPushButton(_trigger_button_label(cmd))
            tune_push_button(run_btn, role="compact")
            run_btn.clicked.connect(
                lambda checked=False, c=cmd, s=sc: self._run_scenario_trigger(s, c)
            )
            ctrl.addWidget(run_btn)

        for short, verdict in (("过", _Verdict.PASS), ("败", _Verdict.FAIL), ("跳", _Verdict.SKIP)):
            qb = QPushButton(short)
            tune_push_button(qb, role="compact")
            qb.setFixedWidth(28)
            qb.setToolTip(verdict.value)
            qb.clicked.connect(
                lambda checked=False, s=sc, vv=verdict: self._set_verdict_via_ui(s, vv)
            )
            ctrl.addWidget(qb)

        grp = QButtonGroup(card)
        self._verdict_groups[sc.sid] = grp
        for v in (_Verdict.UNTESTED, _Verdict.PASS, _Verdict.FAIL, _Verdict.SKIP):
            rb = QRadioButton(v.value)
            rb.setFont(QFont(FONT_UI_SMALL, 9))
            if v is _Verdict.UNTESTED:
                rb.setChecked(True)
            grp.addButton(rb)
            ctrl.addWidget(rb)
            rb.toggled.connect(
                lambda checked, s=sc, vv=v: checked and self._on_verdict(s, vv)
            )
        ctrl.addStretch(1)
        lay.addLayout(ctrl)
        return card

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------

    def _ensure_connected(self) -> bool:
        """未连接时弹提示并返回 False。"""
        if self.is_connected and self.is_connected():
            return True
        QMessageBox.warning(self.parent, "提示", "请先连接串口或小屏 gRPC")
        return False

    def _send(self, cmd: str) -> None:
        """校验连接后下发队列或实时指令。"""
        if not cmd:
            return
        if not self._ensure_connected():
            return
        payload = _coerce_send_payload(cmd)
        if isinstance(payload, (bytes, bytearray)):
            log_txt = " ".join(f"0x{b:02X}" for b in payload) + " (实时)"
        else:
            log_txt = str(payload)
        self._append(f"发送: {log_txt}")
        self.log(f"[换刀专项] 发送: {log_txt}", "INFO")
        self.send_command_async(payload, ui_context=(self.result_text, False))

    def _send_target_tool(self) -> None:
        """按输入框刀号发送 Tn M06 换刀。"""
        raw = (self._tool_edit.text() if self._tool_edit else "1").strip()
        try:
            n = int(raw)
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "目标刀号须为整数")
            return
        n = max(0, min(n, 99))
        self._send(tool_change_command(n))

    def _run_scenario_trigger(self, sc: _Scenario, cmd: str) -> None:
        """记录场景前置/预期后下发触发指令。"""
        self._append(f"—— {sc.sid} {sc.title} ——")
        self._append(f"前置: {sc.setup}")
        self._append(f"预期: {sc.expect}")
        self._send(cmd)
        self._scroll_log_to_end()

    def _set_verdict_via_ui(self, sc: _Scenario, verdict: _Verdict) -> None:
        """快捷按钮同步选中对应判定单选。"""
        grp = self._verdict_groups.get(sc.sid)
        if grp is None:
            self._on_verdict(sc, verdict)
            return
        for btn in grp.buttons():
            if btn.text() == verdict.value:
                btn.setChecked(True)
                return
        self._on_verdict(sc, verdict)

    def _on_verdict(self, sc: _Scenario, verdict: _Verdict) -> None:
        """登记场景判定并刷新汇总与筛选。"""
        sc.verdict = verdict
        ts = datetime.now().strftime("%H:%M:%S")
        self._append(f"[{ts}] 登记 {sc.sid}: {verdict.value}")
        self._refresh_summary()
        self._apply_untested_filter()

    def _refresh_summary(self) -> None:
        """统计通过/失败/跳过/未测并更新右侧汇总。"""
        counts = {v: 0 for v in _Verdict}
        for sc in self._scenarios:
            counts[sc.verdict] = counts.get(sc.verdict, 0) + 1
        total = len(self._scenarios)
        untested_ids = [sc.sid for sc in self._scenarios if sc.verdict is _Verdict.UNTESTED]
        untested_preview = ", ".join(untested_ids[:12])
        if len(untested_ids) > 12:
            untested_preview += f" …(+{len(untested_ids) - 12})"
        text = (
            f"汇总: 共 {total} 项 | "
            f"通过 {counts[_Verdict.PASS]} | "
            f"失败 {counts[_Verdict.FAIL]} | "
            f"跳过 {counts[_Verdict.SKIP]} | "
            f"未测 {counts[_Verdict.UNTESTED]}"
        )
        if untested_ids:
            text += f"\n未测: {untested_preview}"
        else:
            text += "\n未测: （无）"
        if self._summary_label is not None:
            self._summary_label.setText(text)

    def _apply_untested_filter(self, *_args) -> None:
        """勾选「仅未测」时隐藏已登记场景卡。"""
        only = bool(self._filter_untested and self._filter_untested.isChecked())
        for sc in self._scenarios:
            card = self._scenario_cards.get(sc.sid)
            if card is None:
                continue
            if only:
                card.setVisible(sc.verdict is _Verdict.UNTESTED)
            else:
                card.setVisible(True)
        # 分类：过滤开启且组内全无可见卡时仍保留标题，避免布局跳动过大
        for sec in self._category_sections:
            if not only:
                sec.setVisible(True)
                continue
            any_visible = False
            for i in range(sec.body_layout.count()):
                w = sec.body_layout.itemAt(i).widget()
                if w is not None and w.isVisible():
                    any_visible = True
                    break
            sec.setVisible(any_visible)

    def _set_all_sections_expanded(self, expanded: bool) -> None:
        """展开或折叠全部场景分组。"""
        for sec in self._category_sections:
            sec.set_expanded(expanded)
        if self._opt_section is not None:
            self._opt_section.set_expanded(expanded)

    def _reset_all_verdicts(self) -> None:
        """把全部场景判定恢复为未测。"""
        for sc in self._scenarios:
            sc.verdict = _Verdict.UNTESTED
            grp = self._verdict_groups.get(sc.sid)
            if grp is None:
                continue
            for btn in grp.buttons():
                if btn.text() == _Verdict.UNTESTED.value:
                    btn.setChecked(True)
                    break
        self._append(f"[{datetime.now().strftime('%H:%M:%S')}] 已重置全部场景判定")
        self._refresh_summary()
        self._apply_untested_filter()

    def _build_export_markdown(self) -> str:
        """生成换刀专项测试记录的 Markdown 文本。"""
        lines = [
            "# 换刀专项测试记录",
            "",
            f"导出时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            "",
        ]
        for cat, items in _CATEGORIES:
            lines.append(f"## {cat}")
            for sc in items:
                lines.append(f"- [{sc.verdict.value}] {sc.sid} {sc.title}")
                lines.append(f"  前置: {sc.setup}")
                lines.append(f"  操作: {sc.action}")
                lines.append(f"  预期: {sc.expect}")
            lines.append("")
        lines.append("## 五、换刀逻辑优化项")
        lines.append(_OPTIMIZE_NOTES)
        return "\n".join(lines)

    def _export_results(self) -> None:
        """导出场景判定到文件，或追加到右侧记录区。"""
        body = self._build_export_markdown()
        if self.result_text is not None:
            try:
                self.result_text.appendPlainText("\n" + body)
            except Exception:
                pass
        default_name = f"换刀专项测试记录_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
        path, _ = QFileDialog.getSaveFileName(
            self.parent,
            "导出换刀专项测试记录",
            str(Path.home() / default_name),
            "Markdown (*.md);;All Files (*)",
        )
        if path:
            try:
                Path(path).write_text(body, encoding="utf-8")
                self._append(f"[{datetime.now().strftime('%H:%M:%S')}] 已导出到文件: {path}")
                self.log(f"[换刀专项] 已导出场景判定到 {path}", "INFO")
            except Exception as e:
                QMessageBox.critical(self.parent, "错误", f"保存失败: {e}")
                self._append(f"导出文件失败: {e}")
        else:
            self._append(
                f"[{datetime.now().strftime('%H:%M:%S')}] 已将判定结果追加到右侧记录区（未选择文件）"
            )
            self.log("[换刀专项] 已导出场景判定到结果区", "INFO")

    def _clear_log(self) -> None:
        """清空右侧测试记录文本。"""
        if self.result_text is not None:
            try:
                self.result_text.clear()
            except Exception:
                pass

    def _scroll_log_to_end(self) -> None:
        """测试结果过长时停在最上面。"""
        if self.result_text is None:
            return
        try:
            scroll_text_view(self.result_text)
        except Exception:
            pass

    def _append(self, message: str) -> None:
        """向右侧记录区追加一行，过长时停在最上面。"""
        if self.result_text is None:
            return
        try:
            self.result_text.appendPlainText(message.rstrip("\n"))
            self._scroll_log_to_end()
        except Exception:
            pass
