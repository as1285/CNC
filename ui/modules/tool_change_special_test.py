"""换刀专项测试：按还刀/拿刀/刀库/主轴末端板场景做手工联调与结果登记。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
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
    apply_compact_layout,
    make_scroll_text,
    tune_form_control,
    tune_push_button,
    ui_font,
)


class _Verdict(str, Enum):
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
}


def _parse_trigger_cmds(raw: str) -> list[str]:
    """支持单条，或用 / 、 , 、| 、空白分隔的多条指令。"""
    if not (raw or "").strip():
        return []
    return [p for p in re.split(r"[/,|\s]+", raw.strip()) if p]


def _trigger_button_label(cmd: str) -> str:
    if cmd in _TRIGGER_LABELS:
        return _TRIGGER_LABELS[cmd]
    return f"执行触发 ({cmd})"


@dataclass
class _Scenario:
    sid: str
    title: str
    setup: str
    action: str
    expect: str
    trigger_cmd: str = ""
    notes: str = ""
    verdict: _Verdict = field(default=_Verdict.UNTESTED)

    def trigger_cmds(self) -> list[str]:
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
        notes="先点「执行触发 (T0)」启动还刀，过程中用「暂停/恢复」再塞刀；恢复后应报警",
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
        notes="可先点「探针下 (M122)」放下探针，再点「执行触发 (T1)」",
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

_OPTIMIZE_NOTES = (
    "（待补充）换刀逻辑优化项：请产品/固件补充后在此登记验证项。"
)

_CATEGORIES: list[tuple[str, list[_Scenario]]] = [
    ("一、还刀流程场景", _RETURN_SCENARIOS),
    ("二、拿刀流程场景", _PICK_SCENARIOS),
    ("三、刀库 / 对刀仪相关", _MAGAZINE_SCENARIOS),
    ("三、主轴末端板相关", _SPINDLE_SCENARIOS),
]


class _CollapsibleSection(QWidget):
    """简易可折叠分组。"""

    def __init__(self, title: str, expanded: bool = True, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._btn = QPushButton(title)
        self._btn.setCheckable(True)
        self._btn.setChecked(expanded)
        self._btn.setFont(ui_font(9))
        self._btn.setStyleSheet(
            "QPushButton { text-align: left; padding: 5px 8px; "
            "border: 1px solid #ccc; background: #f0f0f0; font-weight: bold; }"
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
        self._body.setVisible(checked)


class ToolChangeSpecialTestModule:
    """换刀专项：场景清单 + 辅助发令 + 通过/失败登记。"""

    def __init__(self, parent, notebook, send_command_async, is_connected, log):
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
        self._summary_label: QLabel | None = None
        self._tool_edit: QLineEdit | None = None
        self._current_tool_edit: QLineEdit | None = None

    def create_tab(self, notebook=None) -> None:
        """创建换刀专项页；notebook 可挂到「专项测试」子页。"""
        target = notebook if notebook is not None else self.notebook
        tab = QWidget()
        target.addTab(tab, "换刀专项测试")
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

        helper_sec = _CollapsibleSection("辅助操作（队列指令）", expanded=False)
        helper_sec.body_layout.setContentsMargins(0, 0, 0, 0)
        helper_sec.body_layout.addWidget(self._build_helper_bar(helper_sec._body))
        root.addWidget(helper_sec)

        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split, 1)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_host = QWidget()
        left_l = QVBoxLayout(left_host)
        apply_compact_layout(left_l, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=8)

        for cat_title, items in _CATEGORIES:
            sec = _CollapsibleSection(cat_title, expanded=True)
            for sc in items:
                sec.body_layout.addWidget(self._build_scenario_card(sc))
            left_l.addWidget(sec)

        opt = _CollapsibleSection("四、换刀逻辑优化项", expanded=False)
        opt.body_layout.addWidget(QLabel(_OPTIMIZE_NOTES))
        left_l.addWidget(opt)
        left_l.addStretch(1)
        left_scroll.setWidget(left_host)
        split.addWidget(left_scroll)

        right = QGroupBox("测试记录")
        right_l = QVBoxLayout(right)
        self._summary_label = QLabel("汇总: 未测 —")
        self._summary_label.setFont(ui_font(9))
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

    def _build_helper_bar(self, parent: QWidget) -> QWidget:
        host = QWidget(parent)
        lay = QVBoxLayout(host)
        apply_compact_layout(lay, margins=(4, 4, 4, 4), spacing=6)

        row_tool = QHBoxLayout()
        row_tool.setSpacing(6)
        row_tool.addWidget(QLabel("当前刀号 $200="))
        self._current_tool_edit = QLineEdit("0")
        self._current_tool_edit.setFixedWidth(48)
        tune_form_control(self._current_tool_edit)
        row_tool.addWidget(self._current_tool_edit)
        b_set = QPushButton("设置")
        tune_push_button(b_set, role="compact")
        b_set.clicked.connect(self._set_current_tool)
        row_tool.addWidget(b_set)
        row_tool.addSpacing(12)
        row_tool.addWidget(QLabel("目标刀 Tn:"))
        self._tool_edit = QLineEdit("1")
        self._tool_edit.setFixedWidth(48)
        tune_form_control(self._tool_edit)
        row_tool.addWidget(self._tool_edit)
        for label, cmd in (("还刀 T0", "T0"), ("换刀 Tn", None), ("解锁 $X", "$X")):
            btn = QPushButton(label)
            tune_push_button(btn, role="compact")
            if cmd is None:
                btn.clicked.connect(self._send_target_tool)
            else:
                btn.clicked.connect(lambda checked=False, c=cmd: self._send(c))
            row_tool.addWidget(btn)
        row_tool.addStretch(1)
        lay.addLayout(row_tool)

        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        helpers = (
            ("$T 刀库信息", "$T"),
            ("$A RFID", "$A"),
            ("对刀 M124", "M124"),
            ("开门 M117", "M117"),
            ("关门 M118", "M118"),
            ("紧刀 M233", "M233"),
            ("松刀 M234", "M234"),
            ("探针上 M121", "M121"),
            ("探针下 M122", "M122"),
            ("暂停 !", "!"),
            ("恢复 ~", "~"),
        )
        for i, (label, cmd) in enumerate(helpers):
            btn = QPushButton(label)
            tune_push_button(btn, role="compact")
            btn.clicked.connect(lambda checked=False, c=cmd: self._send(c))
            grid.addWidget(btn, i // 6, i % 6)
        lay.addLayout(grid)
        tip = QLabel("暂停/恢复仅用于还刀场景六：流程中暂停→塞刀→再恢复")
        tip.setFont(QFont(FONT_UI_SMALL, 8))
        tip.setStyleSheet("color: #666;")
        lay.addWidget(tip)
        return host

    def _build_scenario_card(self, sc: _Scenario) -> QFrame:
        card = QFrame()
        card.setFrameShape(QFrame.Shape.StyledPanel)
        card.setStyleSheet(
            "QFrame { border: 1px solid #ddd; border-radius: 4px; background: #fafafa; }"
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
            row.setFont(QFont(FONT_UI_SMALL, 8))
            row.setStyleSheet("border: none; background: transparent; color: #333;")
            lay.addWidget(row)
        if sc.notes:
            note = QLabel(f"备注：{sc.notes}")
            note.setWordWrap(True)
            note.setFont(QFont(FONT_UI_SMALL, 8))
            note.setStyleSheet("border: none; background: transparent; color: #666;")
            lay.addWidget(note)

        ctrl = QHBoxLayout()
        for cmd in sc.trigger_cmds():
            run_btn = QPushButton(_trigger_button_label(cmd))
            tune_push_button(run_btn, role="compact")
            run_btn.clicked.connect(
                lambda checked=False, c=cmd, s=sc: self._run_scenario_trigger(s, c)
            )
            ctrl.addWidget(run_btn)

        grp = QButtonGroup(card)
        self._verdict_groups[sc.sid] = grp
        for v in (_Verdict.UNTESTED, _Verdict.PASS, _Verdict.FAIL, _Verdict.SKIP):
            rb = QRadioButton(v.value)
            rb.setFont(QFont(FONT_UI_SMALL, 8))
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
        if self.is_connected and self.is_connected():
            return True
        QMessageBox.warning(self.parent, "提示", "请先连接串口或小屏 gRPC")
        return False

    def _send(self, cmd: str) -> None:
        if not cmd:
            return
        if not self._ensure_connected():
            return
        self._append(f"发送: {cmd}")
        self.log(f"[换刀专项] 发送: {cmd}", "INFO")
        self.send_command_async(cmd, ui_context=(self.result_text, False))

    def _send_target_tool(self) -> None:
        raw = (self._tool_edit.text() if self._tool_edit else "1").strip()
        try:
            n = int(raw)
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "目标刀号须为整数")
            return
        n = max(0, min(n, 99))
        self._send(f"T{n}")

    def _set_current_tool(self) -> None:
        raw = (self._current_tool_edit.text() if self._current_tool_edit else "0").strip()
        try:
            n = int(raw)
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "当前刀号须为整数")
            return
        n = max(0, min(n, 99))
        self._send(f"$200={n}")

    def _run_scenario_trigger(self, sc: _Scenario, cmd: str) -> None:
        self._append(f"—— {sc.sid} {sc.title} ——")
        self._append(f"前置: {sc.setup}")
        self._append(f"预期: {sc.expect}")
        self._send(cmd)

    def _on_verdict(self, sc: _Scenario, verdict: _Verdict) -> None:
        sc.verdict = verdict
        self._append(f"登记 {sc.sid}: {verdict.value}")
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        counts = {v: 0 for v in _Verdict}
        for sc in self._scenarios:
            counts[sc.verdict] = counts.get(sc.verdict, 0) + 1
        total = len(self._scenarios)
        text = (
            f"汇总: 共 {total} 项 | "
            f"通过 {counts[_Verdict.PASS]} | "
            f"失败 {counts[_Verdict.FAIL]} | "
            f"跳过 {counts[_Verdict.SKIP]} | "
            f"未测 {counts[_Verdict.UNTESTED]}"
        )
        if self._summary_label is not None:
            self._summary_label.setText(text)

    def _reset_all_verdicts(self) -> None:
        for sc in self._scenarios:
            sc.verdict = _Verdict.UNTESTED
            grp = self._verdict_groups.get(sc.sid)
            if grp is None:
                continue
            for btn in grp.buttons():
                if btn.text() == _Verdict.UNTESTED.value:
                    btn.setChecked(True)
                    break
        self._append("已重置全部场景判定")
        self._refresh_summary()

    def _export_results(self) -> None:
        lines = ["# 换刀专项测试记录", ""]
        for cat, items in _CATEGORIES:
            lines.append(f"## {cat}")
            for sc in items:
                lines.append(f"- [{sc.verdict.value}] {sc.sid} {sc.title}")
                lines.append(f"  前置: {sc.setup}")
                lines.append(f"  操作: {sc.action}")
                lines.append(f"  预期: {sc.expect}")
            lines.append("")
        lines.append("## 四、换刀逻辑优化项")
        lines.append(_OPTIMIZE_NOTES)
        body = "\n".join(lines)
        if self.result_text is not None:
            try:
                self.result_text.appendPlainText("\n" + body)
            except Exception:
                pass
        self._append("已将判定结果追加到右侧记录区（可复制保存）")
        self.log("[换刀专项] 已导出场景判定到结果区", "INFO")

    def _clear_log(self) -> None:
        if self.result_text is not None:
            try:
                self.result_text.clear()
            except Exception:
                pass

    def _append(self, message: str) -> None:
        if self.result_text is None:
            return
        try:
            self.result_text.appendPlainText(message.rstrip("\n"))
        except Exception:
            pass
