"""主控 G 指令（队列通道）专项测试页。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from auto_test.gcode_cmd_cases import (
    GCodeCase,
    build_cases,
    effective_safe_cases,
    filter_cases,
)
from ui.qt_style import (
    FONT_UI_SMALL,
    PAD_PAGE,
    make_scroll_text,
    tune_form_control,
    tune_push_button,
    ui_font,
)
from ui.qt_widget_shims import QLineEdit


_RISK_LABEL = {
    "safe": "安全",
    "caution": "注意",
    "dangerous": "危险",
}

_RISK_COLOR = {
    "safe": QColor("#1b5e20"),
    "caution": QColor("#e65100"),
    "dangerous": QColor("#b71c1c"),
}


class GCodeCmdTestModule:
    """按模态组生成并下发 G 指令用例。"""

    def __init__(self, parent, notebook, send_command_async, is_connected, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.result_text = None
        self._cases: list[GCodeCase] = []
        self._table: QTableWidget | None = None
        self._step_edit: QLineEdit | None = None
        self._feed_edit: QLineEdit | None = None
        self._allow_caution: QCheckBox | None = None
        self._allow_dangerous: QCheckBox | None = None
        self._only_effective: QCheckBox | None = None
        self._unlock_before_send: QCheckBox | None = None
        self._stop_flag = False

    def get_ui_context(self):
        return (self.result_text, False)

    def create_tab(self) -> None:
        tab = QWidget()
        self.notebook.addTab(tab, "G指令测试")
        root = QHBoxLayout(tab)
        root.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])

        left = QVBoxLayout()
        root.addLayout(left, 3)

        hint = QLabel(
            "按 GRBL 官方规则生成可下发用例（参考 gnea/grbl commands.md）。"
            "不同模态组可同行（如 G21 G17 G90 G94）；同行不可出现同组指令（error:21）；"
            "G1/G2/G3 须先有 F（error:22）；G53 必须与 G0/G1 同行（error:30）。"
            "建议先 $H 且抬 Z。「发送全部有效项」只下发 GRBL 支持的安全用例。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        left.addWidget(hint)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("步距mm："))
        self._step_edit = QLineEdit(tab)
        self._step_edit.setText("2")
        tune_form_control(self._step_edit, chars=6, fixed=True)
        bar.addWidget(self._step_edit)
        bar.addWidget(QLabel("进给F："))
        self._feed_edit = QLineEdit(tab)
        self._feed_edit.setText("800")
        tune_form_control(self._feed_edit, chars=8, fixed=True)
        bar.addWidget(self._feed_edit)

        btn_gen = QPushButton("生成用例")
        tune_push_button(btn_gen, role="primary")
        btn_gen.clicked.connect(self._regenerate)
        bar.addWidget(btn_gen)

        btn_sel = QPushButton("发送选中")
        tune_push_button(btn_sel, role="default")
        btn_sel.clicked.connect(self._send_selected)
        bar.addWidget(btn_sel)

        btn_eff = QPushButton("发送全部有效项")
        tune_push_button(btn_eff, role="primary")
        btn_eff.setToolTip("仅发送 GRBL 支持且风险为「安全」的用例（推荐）")
        btn_eff.clicked.connect(self._send_all_effective)
        bar.addWidget(btn_eff)

        btn_safe = QPushButton("发送全部安全项")
        tune_push_button(btn_safe, role="default")
        btn_safe.clicked.connect(self._send_all_safe)
        bar.addWidget(btn_safe)

        btn_stop = QPushButton("停止")
        tune_push_button(btn_stop, role="compact")
        btn_stop.clicked.connect(self._stop)
        bar.addWidget(btn_stop)

        btn_g = QPushButton("$G")
        tune_push_button(btn_g, role="compact")
        btn_g.clicked.connect(lambda: self._send_one("$G"))
        bar.addWidget(btn_g)

        btn_x = QPushButton("$X")
        tune_push_button(btn_x, role="compact")
        btn_x.clicked.connect(lambda: self._send_one("$X"))
        bar.addWidget(btn_x)

        btn_halt = QPushButton("急停停发")
        tune_push_button(btn_halt, role="compact")
        btn_halt.clicked.connect(lambda: self._send_one(bytes([0x85])))
        bar.addWidget(btn_halt)
        bar.addStretch()
        left.addLayout(bar)

        risk_row = QHBoxLayout()
        self._only_effective = QCheckBox("仅显示有效指令")
        self._only_effective.setChecked(True)
        self._only_effective.setToolTip("隐藏 G81/G82/G83/G98/G99 等拒收探测项")
        self._only_effective.stateChanged.connect(lambda *_: self._fill_table())
        self._unlock_before_send = QCheckBox("发送前先 $X 解锁")
        self._unlock_before_send.setChecked(True)
        self._allow_caution = QCheckBox("允许「注意」项批量/选中发送")
        self._allow_dangerous = QCheckBox("允许「危险」指令（需二次确认）")
        risk_row.addWidget(self._only_effective)
        risk_row.addWidget(self._unlock_before_send)
        risk_row.addWidget(self._allow_caution)
        risk_row.addWidget(self._allow_dangerous)
        risk_row.addStretch()
        left.addLayout(risk_row)

        self._table = QTableWidget(0, 7, tab)
        self._table.setHorizontalHeaderLabels(
            ("选", "模态组", "指令", "风险", "有效", "说明", "用例行")
        )
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        left.addWidget(self._table, 1)

        right = QGroupBox("测试结果")
        right.setMinimumWidth(360)
        right_layout = QVBoxLayout(right)
        rt_outer, self.result_text = make_scroll_text(
            right, height_lines=28, read_only=False, pin_scroll_top=True
        )
        right_layout.addWidget(rt_outer)
        root.addWidget(right, 2)

        self._regenerate()

    def _append_result(self, text: str) -> None:
        if self.result_text is None:
            self.log(text)
            return
        self.result_text.appendPlainText(text)

    def _parse_params(self) -> tuple[float, float] | None:
        try:
            step = float((self._step_edit.text() if self._step_edit else "2").strip())
            feed = float((self._feed_edit.text() if self._feed_edit else "800").strip())
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "步距与进给须为有效数字")
            return None
        if step <= 0 or feed <= 0:
            QMessageBox.warning(self.parent, "提示", "步距与进给必须大于 0")
            return None
        return step, feed

    def _regenerate(self) -> None:
        params = self._parse_params()
        if params is None:
            return
        step, feed = params
        self._cases = build_cases(step_mm=step, feed=feed)
        self._fill_table(precheck_effective_safe=True)
        n_eff = len(effective_safe_cases(self._cases))
        self._append_result(
            f"已生成 {len(self._cases)} 条用例（有效安全 {n_eff} 条，"
            f"步距={step:g} mm，F={feed:g}）"
        )

    def _visible_cases(self) -> list[GCodeCase]:
        only_eff = bool(self._only_effective and self._only_effective.isChecked())
        if only_eff:
            return [c for c in self._cases if c.effective]
        return list(self._cases)

    def _fill_table(self, *, precheck_effective_safe: bool = False) -> None:
        table = self._table
        if table is None:
            return
        table.setRowCount(0)
        for case in self._visible_cases():
            row = table.rowCount()
            table.insertRow(row)
            check = QTableWidgetItem()
            check.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
            if precheck_effective_safe and case.risk == "safe" and case.effective:
                check.setCheckState(Qt.CheckState.Checked)
            else:
                check.setCheckState(Qt.CheckState.Unchecked)
            check.setData(Qt.ItemDataRole.UserRole, case.id)
            table.setItem(row, 0, check)
            table.setItem(row, 1, QTableWidgetItem(case.group))
            table.setItem(row, 2, QTableWidgetItem(case.code))
            risk_item = QTableWidgetItem(_RISK_LABEL.get(case.risk, case.risk))
            risk_item.setForeground(_RISK_COLOR.get(case.risk, QColor("#000")))
            table.setItem(row, 3, risk_item)
            eff_item = QTableWidgetItem("有效" if case.effective else "拒收探测")
            if case.effective:
                eff_item.setForeground(QColor("#1b5e20"))
            else:
                eff_item.setForeground(QColor("#e65100"))
            table.setItem(row, 4, eff_item)
            table.setItem(row, 5, QTableWidgetItem(case.desc))
            preview = " | ".join(case.lines)
            line_item = QTableWidgetItem(preview)
            line_item.setFont(ui_font(8))
            table.setItem(row, 6, line_item)

    def _case_by_id(self, case_id: str) -> GCodeCase | None:
        for c in self._cases:
            if c.id == case_id:
                return c
        return None

    def _selected_cases(self) -> list[GCodeCase]:
        table = self._table
        if table is None:
            return []
        out: list[GCodeCase] = []
        for row in range(table.rowCount()):
            item = table.item(row, 0)
            if item is None or item.checkState() != Qt.CheckState.Checked:
                continue
            cid = item.data(Qt.ItemDataRole.UserRole)
            case = self._case_by_id(str(cid))
            if case is not None:
                out.append(case)
        return out

    def _ensure_connected(self) -> bool:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return False
        return True

    def _risk_allowed(self, case: GCodeCase) -> bool:
        if case.risk == "safe":
            return True
        if case.risk == "caution":
            return bool(self._allow_caution and self._allow_caution.isChecked())
        if case.risk == "dangerous":
            return bool(self._allow_dangerous and self._allow_dangerous.isChecked())
        return False

    def _confirm_dangerous(self, cases: list[GCodeCase]) -> bool:
        dangerous = [c for c in cases if c.risk == "dangerous"]
        if not dangerous:
            return True
        names = ", ".join(c.code for c in dangerous[:12])
        if len(dangerous) > 12:
            names += "…"
        ret = QMessageBox.warning(
            self.parent,
            "确认危险指令",
            f"即将发送 {len(dangerous)} 条危险用例（{names}）。\n"
            "请确认机床安全、探针/坐标系状态正确。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return ret == QMessageBox.StandardButton.Yes

    def _send_one(self, cmd) -> None:
        if not self._ensure_connected():
            return
        self.send_command_async(cmd, ui_context=self.get_ui_context())
        if isinstance(cmd, (bytes, bytearray)):
            self._append_result(f"发送: {cmd!r}")
        else:
            self._append_result(f"发送: {cmd}")

    def _send_case(self, case: GCodeCase) -> None:
        self._append_result(
            f"—— {case.code} [{_RISK_LABEL.get(case.risk)}] {case.desc} ——"
        )
        for line in case.lines:
            if self._stop_flag:
                self._append_result("已停止")
                return
            self.send_command_async(line, ui_context=self.get_ui_context())
            self._append_result(f"  > {line}")

    def _send_cases(self, cases: list[GCodeCase]) -> None:
        if not cases:
            QMessageBox.information(self.parent, "提示", "没有可发送的用例")
            return
        if not self._ensure_connected():
            return
        blocked = [c for c in cases if not self._risk_allowed(c)]
        if blocked:
            QMessageBox.warning(
                self.parent,
                "提示",
                "选中项含未勾选允许的注意/危险指令："
                + ", ".join(c.code for c in blocked[:10]),
            )
            return
        if not self._confirm_dangerous(cases):
            return
        self._stop_flag = False
        if self._unlock_before_send and self._unlock_before_send.isChecked():
            self.send_command_async("$X", ui_context=self.get_ui_context())
            self._append_result("发送前解锁: $X")
        for case in cases:
            if self._stop_flag:
                break
            self._send_case(case)
        self._append_result(f"本批结束，共 {len(cases)} 条用例")

    def _send_selected(self) -> None:
        self._send_cases(self._selected_cases())

    def _send_all_effective(self) -> None:
        """推荐：仅发送 GRBL 支持且安全的有效用例。"""
        self._send_cases(effective_safe_cases(self._cases))

    def _send_all_safe(self) -> None:
        allow_c = bool(self._allow_caution and self._allow_caution.isChecked())
        allow_d = bool(self._allow_dangerous and self._allow_dangerous.isChecked())
        # 「发送全部安全项」：默认只 safe；勾选后才扩展
        if allow_c or allow_d:
            cases = filter_cases(
                self._cases, allow_caution=allow_c, allow_dangerous=allow_d
            )
        else:
            cases = filter_cases(self._cases, allow_caution=False, allow_dangerous=False)
        self._send_cases(cases)

    def _stop(self) -> None:
        self._stop_flag = True
        if self.is_connected():
            self.send_command_async(bytes([0x85]), ui_context=self.get_ui_context())
            self.send_command_async("$X", ui_context=self.get_ui_context())
        self._append_result("已请求停止（0x85 + $X）")
