"""行程摸底测试页：从 auto_test 三模组测试迁移。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QMessageBox, QVBoxLayout, QWidget

from auto_test.travel_survey.controller import TravelSurveyController
from auto_test.travel_survey.port import TravelSurveyPort
from ui.qt_style import make_scroll_page, make_scroll_text
from ui.qt_widget_shims import QCheckBox, QGroupBox, QLabel, QLineEdit, QPushButton, QtStringVar


class TravelSurveyTestModule:
    """行程摸底测试 UI 与控制器绑定。"""

    _POLL_MS = 300

    def __init__(self, parent, notebook, send_command_async, is_connected, log) -> None:
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.result_text = None
        self._port: TravelSurveyPort | None = None
        self._controller: TravelSurveyController | None = None
        self._poll_timer: QTimer | None = None
        self.travel_axis_checks: dict[str, QCheckBox] = {}
        self.travel_repeat_count_var: QtStringVar | None = None
        self.travel_survey_btn: QPushButton | None = None
        self.stop_travel_survey_btn: QPushButton | None = None
        self.travel_tip_label: QLabel | None = None

    def create_tab(self) -> None:
        tab = QWidget(self.notebook)
        self.notebook.addTab(tab, "行程摸底")
        tab_layout = QVBoxLayout(tab)
        tab_layout.setContentsMargins(0, 0, 0, 0)
        scroll, scrollable, inner = make_scroll_page(tab)
        tab_layout.addWidget(scroll)
        inner.setAlignment(Qt.AlignmentFlag.AlignTop)

        test_group = QGroupBox(scrollable, text="行程摸底测试")
        inner.addWidget(test_group)
        group_layout = QVBoxLayout(test_group)

        self.travel_tip_label = QLabel(test_group, text="")
        self.travel_tip_label.setWordWrap(True)
        group_layout.addWidget(self.travel_tip_label)

        select_row = QHBoxLayout()
        select_row.addWidget(QLabel(test_group, text="参与测试的轴："))
        for axis in ("X", "Y", "Z"):
            checkbox = QCheckBox(test_group, text=axis)
            checkbox.setChecked(True)
            checkbox.stateChanged.connect(self._update_travel_survey_tip)
            self.travel_axis_checks[axis] = checkbox
            select_row.addWidget(checkbox)
        select_row.addWidget(QLabel(test_group, text="测试次数："))
        self.travel_repeat_count_var = QtStringVar(value="1")
        repeat_edit = QLineEdit(test_group, textvariable=self.travel_repeat_count_var, width=6)
        repeat_edit.setFixedWidth(80)
        repeat_edit.textChanged.connect(self._update_travel_survey_tip)
        select_row.addWidget(repeat_edit)
        select_row.addStretch()
        group_layout.addLayout(select_row)

        btn_row = QHBoxLayout()
        self.travel_survey_btn = QPushButton(
            test_group, text="开始行程摸底测试", command=self.do_travel_survey
        )
        self.stop_travel_survey_btn = QPushButton(
            test_group,
            text="停止行程摸底",
            command=self.do_stop_travel_survey,
        )
        self.stop_travel_survey_btn.setEnabled(False)
        btn_row.addWidget(self.travel_survey_btn)
        btn_row.addWidget(self.stop_travel_survey_btn)
        btn_row.addStretch()
        group_layout.addLayout(btn_row)

        log_group = QGroupBox(scrollable, text="测试日志")
        inner.addWidget(log_group, 1)
        log_layout = QVBoxLayout(log_group)
        log_wrap, self.result_text = make_scroll_text(log_group, height_lines=16, read_only=True)
        log_layout.addWidget(log_wrap)

        inner.addStretch(1)
        self._ensure_controller()
        self._update_travel_survey_tip()

    def _ensure_controller(self) -> None:
        self._port = TravelSurveyPort(self.send_command_async, self.is_connected)
        self._controller = TravelSurveyController(self._port)
        self._controller.progress.connect(self._on_progress)
        self._controller.finished.connect(self._on_finished)

    def _ui_context(self):
        return (self.result_text, False)

    def _append_log(self, message: str) -> None:
        if self.result_text is None:
            self.log(message)
            return
        text = self.result_text.toPlainText()
        block = message if not text else f"{text.rstrip()}\n{message}"
        self.result_text.setPlainText(block)
        cursor = self.result_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.result_text.setTextCursor(cursor)

    def _on_progress(self, message: str) -> None:
        self._append_log(message)
        self.log(message)

    def _start_status_poll(self) -> None:
        if self._poll_timer is None:
            timer = QTimer(self.parent)
            timer.setInterval(self._POLL_MS)
            timer.timeout.connect(self._poll_machine_status)
            self._poll_timer = timer
        if self._port is not None:
            self._port.client.ui_context = self._ui_context()
        self._poll_timer.start()
        self._poll_machine_status()

    def _stop_status_poll(self) -> None:
        if self._poll_timer is not None:
            self._poll_timer.stop()
        if self._port is not None:
            self._port.client.ui_context = None

    def _poll_machine_status(self) -> None:
        if self._controller is None or not self._controller.running:
            return
        self.send_command_async(
            "?",
            log_level="INFO",
            quick_debug_ui=True,
            ui_context=self._ui_context(),
            clear_result=False,
        )

    def halt_for_serial_disconnect(self) -> None:
        if self._controller is not None and self._controller.running:
            self._controller.stop()
        self._stop_status_poll()
        if self.travel_survey_btn is not None:
            self.travel_survey_btn.setEnabled(True)
        if self.stop_travel_survey_btn is not None:
            self.stop_travel_survey_btn.setEnabled(False)

    def do_travel_survey(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        if self._controller is None:
            self._ensure_controller()
        if self._controller.running:
            QMessageBox.warning(self.parent, "提示", "行程摸底测试正在进行中")
            return
        axes = self._selected_travel_axes()
        if not axes:
            QMessageBox.warning(self.parent, "提示", "请至少勾选一根轴（X/Y/Z）")
            return
        repeat_count = self._parse_travel_repeat_count()
        if repeat_count is None:
            QMessageBox.warning(self.parent, "提示", "测试次数请输入不小于 1 的整数")
            return
        if self.result_text is not None:
            self.result_text.clear()
        self.travel_survey_btn.setEnabled(False)
        self.stop_travel_survey_btn.setEnabled(True)
        self._start_status_poll()
        self._controller.start(axes=axes, repeat_count=repeat_count)

    def do_stop_travel_survey(self) -> None:
        if self._controller is not None:
            self._controller.stop()
        self._stop_status_poll()
        self.travel_survey_btn.setEnabled(True)
        self.stop_travel_survey_btn.setEnabled(False)

    def _selected_travel_axes(self) -> list[str]:
        return [
            axis
            for axis, checkbox in self.travel_axis_checks.items()
            if checkbox.isChecked()
        ]

    def _parse_travel_repeat_count(self) -> int | None:
        text = (self.travel_repeat_count_var.get() if self.travel_repeat_count_var else "").strip()
        if not text:
            return 1
        try:
            value = int(text)
        except ValueError:
            return None
        if value < 1:
            return None
        return value

    def _update_travel_survey_tip(self, *_args) -> None:
        if self.travel_tip_label is None:
            return
        axes = self._selected_travel_axes()
        if not axes:
            self.travel_tip_label.setText("行程摸底测试：请至少勾选一根轴（X/Y/Z）。")
            return
        repeat_count = self._parse_travel_repeat_count()
        if repeat_count is None:
            self.travel_tip_label.setText("行程摸底测试：测试次数请输入不小于 1 的整数。")
            return
        names = "/".join(axes)
        rules = []
        for axis in axes:
            op, limit = TravelSurveyController.CRITERIA[axis]
            rules.append(
                f"{axis}≥{limit:g}mm" if op == "ge" else f"{axis}>{limit:g}mm"
            )
        self.travel_tip_label.setText(
            f"行程摸底测试：共 {repeat_count} 次。"
            f"每次先回零，{names} 以 F50 分别触发两侧限位并测行程；"
            f"全部次数完成后取平均值判定；要求 {'，'.join(rules)}。"
        )

    def _on_finished(self, result: dict) -> None:
        self._stop_status_poll()
        self.travel_survey_btn.setEnabled(True)
        self.stop_travel_survey_btn.setEnabled(False)
        self._append_log("======行程摸底测试完成=====")
        axes = result.get("axes") or list((result.get("travels") or {}).keys())
        if axes:
            self._append_log("axes:" + ",".join(axes))
        repeat_total = result.get("repeat_total")
        repeat_done = result.get("repeat_done")
        if repeat_total is not None:
            self._append_log(f"repeat:{repeat_done}/{repeat_total}")
        samples = result.get("samples") or {}
        travels = result.get("travels") or {}
        limits = result.get("limits") or {}
        axis_ok = result.get("axis_ok") or {}
        criteria = result.get("criteria") or {}
        for axis in axes:
            axis_samples = samples.get(axis) or []
            if axis_samples:
                self._append_log(
                    f"{axis}_samples:"
                    + ",".join(f"{float(v):.4f}" for v in axis_samples)
                )
            travel = travels.get(axis)
            sides = limits.get(axis) or {}
            need = criteria.get(axis, "")
            status = "OK" if axis_ok.get(axis) else "NG"
            travel_text = "—" if travel is None else f"{float(travel):.4f}"
            self._append_log(
                f"{axis}: avg={travel_text} mm "
                f"(last pos={sides.get('pos')}, neg={sides.get('neg')}) "
                f"要求{need} -> {status}"
            )
        if result.get("detail"):
            self._append_log(f"detail:{result['detail']}")
        self._append_log(f"result:{result.get('result')}")
