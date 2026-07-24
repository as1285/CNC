from __future__ import annotations

import re
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from auto_test.common.executor import CommandExecutor, executor_is_connected
from auto_test.common.port import SerialCommandClient
from auto_test.controllers import (
    BacklashGapController,
    CenteringController,
    RFIDEraseController,
    RFIDReadTestController,
    RFIDWriteReadTestController,
    ToolChangeRFIDTestController,
    ToolDoorCycleController,
    ToolProbeTestController,
    TravelSurveyController,
    XAbsG53RepeatController,
    ZProbeStressTestController,
)
from auto_test.dispatch import parse_probe_xyz
from auto_test.limit_trigger_repeat import LimitTriggerRepeatController
from auto_test.soft_limit_xy import SoftLimitXYHitController
from ui.qt_style import make_scroll_text
from ui.qt_widget_shims import QCheckBox, QLabel, QPushButton, QProgressBar


class _TestItem:
    def __init__(self, name: str, category: str, controller_cls: type, start_kw: dict | None = None):
        self.name = name
        self.category = category
        self.controller_cls = controller_cls
        self.start_kw = start_kw or {}
        self.enabled = True
        self.checkbox: QCheckBox | None = None
        self.result: str | None = None


class _CmdSequenceRunner(QObject):
    finished = Signal(dict)

    def __init__(self, send_cmd, commands: list[str], interval_ms: int = 1000, parent=None):
        super().__init__(parent)
        self._send_cmd = send_cmd
        self._commands = commands
        self._interval = interval_ms
        self._index = 0
        self.running = False

    def start(self):
        if self.running:
            return
        self.running = True
        self._index = 0
        self._next()

    def stop(self):
        self.running = False
        self._index = 0

    def _next(self):
        if not self.running or self._index >= len(self._commands):
            self.running = False
            self.finished.emit({"result": "OK", "count": self._index})
            return
        self._send_cmd(self._commands[self._index])
        self._index += 1
        QTimer.singleShot(self._interval, self, self._next)


class _CycleCmdRunner(QObject):
    finished = Signal(dict)

    def __init__(self, send_cmd, cmd_a: str, cmd_b: str, cycles: int = 5, interval_ms: int = 1500, parent=None):
        super().__init__(parent)
        self._send_cmd = send_cmd
        self._cmd_a = cmd_a
        self._cmd_b = cmd_b
        self._cycles = cycles
        self._interval = interval_ms
        self._count = 0
        self._phase = 0
        self.running = False

    def start(self):
        if self.running:
            return
        self.running = True
        self._count = 0
        self._phase = 0
        self._next()

    def stop(self):
        self.running = False

    def _next(self):
        if not self.running or self._count >= self._cycles:
            self.running = False
            self.finished.emit({"result": "OK", "cycles": self._count})
            return
        if self._phase == 0:
            self._send_cmd(self._cmd_a)
            self._phase = 1
        else:
            self._send_cmd(self._cmd_b)
            self._phase = 0
            self._count += 1
        QTimer.singleShot(self._interval, self, self._next)


class _CollapsibleGroupBox(QWidget):
    def __init__(self, title: str, expanded: bool = True, parent=None):
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        self._btn = QPushButton(self, text=title)
        self._btn.setCheckable(True)
        self._btn.setChecked(expanded)
        self._btn.clicked.connect(self._toggle)
        self._btn.setStyleSheet(
            "QPushButton { text-align: left; padding: 4px 8px; "
            "border: 1px solid #ccc; border-radius: 3px; "
            "background: #f0f0f0; font-weight: bold; }"
            "QPushButton:checked { border-bottom: none; border-radius: 3px 3px 0 0; }"
        )
        self._layout.addWidget(self._btn)

        self._content = QWidget(self)
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(8, 8, 8, 8)
        self._content.setVisible(expanded)
        self._layout.addWidget(self._content)

    def content_layout(self) -> QVBoxLayout:
        return self._content_layout

    def _toggle(self, checked: bool):
        self._content.setVisible(checked)
        self._btn.setText(self._btn.text())
        if checked:
            self._btn.setStyleSheet(
                "QPushButton { text-align: left; padding: 4px 8px; "
                "border: 1px solid #ccc; border-radius: 3px 3px 0 0; "
                "background: #f0f0f0; font-weight: bold; }"
            )
        else:
            self._btn.setStyleSheet(
                "QPushButton { text-align: left; padding: 4px 8px; "
                "border: 1px solid #ccc; border-radius: 3px; "
                "background: #f0f0f0; font-weight: bold; }"
            )


class AutoTestRunner(QObject):
    _POLL_MS = 300
    _TEST_TIMEOUT_MS = 600000

    def __init__(self, parent, notebook, send_command_async, is_connected, log, serial_comm=None):
        super().__init__()
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.serial_comm = serial_comm
        self.result_text: QPlainTextEdit | None = None
        self._client: SerialCommandClient | None = None
        self._executor: CommandExecutor | None = None
        self._poll_timer: QTimer | None = None
        self._controllers: dict = {}
        self._centering_controller: CenteringController | None = None
        self._shutdown = False
        self._running_index = -1
        self._test_items: list[_TestItem] = []
        self._root_tab: QWidget | None = None
        self._count_label: QLabel | None = None
        self._timeout_timer: QTimer | None = None

    def create_tab(self):
        tab = QWidget(self.notebook)
        self._root_tab = tab
        self.notebook.addTab(tab, "一键自动化")
        root = QVBoxLayout(tab)
        root.setContentsMargins(4, 4, 4, 4)

        top_row = QHBoxLayout()
        self.select_all_btn = QPushButton(tab, text="全选", command=self._select_all)
        self.deselect_all_btn = QPushButton(tab, text="全不选", command=self._deselect_all)
        self._count_label = QLabel(tab, text="已选 0/0 项")
        self._count_label.setStyleSheet("color: #666;")
        self._rounds_label = QLabel(tab, text="次数:")
        self._rounds_spin = QSpinBox(tab)
        self._rounds_spin.setRange(1, 9999)
        self._rounds_spin.setValue(1)
        self._rounds_spin.setToolTip("整轮勾选项目重复执行次数")
        self._rounds_spin.setMaximumWidth(72)
        self.start_btn = QPushButton(tab, text="开始测试", command=self._start_all, primary=True)
        self.stop_btn = QPushButton(tab, text="停止", command=self._stop_all)
        self.stop_btn.setEnabled(False)
        top_row.addWidget(self.select_all_btn)
        top_row.addWidget(self.deselect_all_btn)
        top_row.addWidget(self._count_label)
        top_row.addWidget(self._rounds_label)
        top_row.addWidget(self._rounds_spin)
        top_row.addStretch(1)
        top_row.addWidget(self.start_btn)
        top_row.addWidget(self.stop_btn)
        root.addLayout(top_row)

        self.progress_bar = QProgressBar(tab)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        root.addWidget(self.progress_bar)

        mid_row = QHBoxLayout()
        scroll = QScrollArea(tab)
        scroll.setWidgetResizable(True)
        self._scroll_content = QWidget()
        self._check_layout = QVBoxLayout(self._scroll_content)
        self._check_layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(self._scroll_content)
        mid_row.addWidget(scroll, 1)

        log_wrap, self.result_text = make_scroll_text(tab, height_lines=18, read_only=True)
        self.result_text.setMaximumBlockCount(500)
        mid_row.addWidget(log_wrap, 1)
        root.addLayout(mid_row, 1)

        self.parent.schedule_ui(0, self._finish_init)

    def _finish_init(self):
        if self._shutdown or self._executor is not None:
            return
        self._setup_executor()
        self._build_test_list(self._scroll_content)

    def _setup_executor(self):
        self._client = SerialCommandClient(
            self.send_command_async,
            on_exchange=lambda cmd: self._append_log(f"发送: {cmd}"),
        )
        self._executor = CommandExecutor(self._client)
        self._executor.auto_unlock_enabled = True
        self._init_controllers()

    def _init_controllers(self):
        self._controllers = {}
        self._test_items = []

        self._test_items.append(_TestItem("行程摸底-X", "行程摸底", None, {"axes": ["X"]}))
        self._test_items.append(_TestItem("行程摸底-Y", "行程摸底", None, {"axes": ["Y"]}))
        self._test_items.append(_TestItem("行程摸底-Z", "行程摸底", None, {"axes": ["Z"]}))
        self._test_items.append(_TestItem("限位触发-XYZ", "限位触发", None))
        self._test_items.append(_TestItem("G53重复精度-X", "精度测试", None))
        self._test_items.append(_TestItem("回程间隙-X", "精度测试", None))
        self._test_items.append(_TestItem("对刀重复测试", "刀库", None, {"times": 5}))
        self._test_items.append(_TestItem("RFID读取测试", "刀库", None, {"tool_numbers": [1, 2, 3, 4, 5]}))
        self._test_items.append(_TestItem("RFID读写测试", "刀库", None, {}))
        self._test_items.append(_TestItem("RFID擦除测试", "刀库", None, {"tool_numbers": [1, 2]}))
        self._test_items.append(_TestItem("刀库门循环", "刀库", None, {"pair_count": 3}))
        self._test_items.append(_TestItem("装取刀RFID测试", "刀库", None, {"tool_no": 1, "total_count": 5}))
        self._test_items.append(_TestItem("Z轴探针往复", "探针", None, {"times": 10}))
        self._test_items.append(_TestItem("分中测试-50x50", "分中", None, {"width": 50, "height": 50, "repeat_count": 3}))
        self._test_items.append(_TestItem("XY软限位撞击", "软限位", None, {}))

        self._test_items.append(_TestItem("主轴自动测试", "外设测试", None, {}))
        self._test_items.append(_TestItem("探针自动测试", "外设测试", None, {}))
        self._test_items.append(_TestItem("刀库门自动测试", "外设测试", None, {}))
        self._test_items.append(_TestItem("虎钳自动测试", "外设测试", None, {}))
        self._test_items.append(_TestItem("辅助设备自动测试", "外设测试", None, {}))
        self._test_items.append(_TestItem("排渣螺杆自动测试", "外设测试", None, {}))

        self._init_default_controllers()

    def _init_default_controllers(self):
        ctrl = TravelSurveyController(self._executor)
        ctrl.setParent(self._root_tab or self.parent)
        ctrl.finished.connect(self._on_ctrl_finished)
        for k in ("行程摸底-X", "行程摸底-Y", "行程摸底-Z"):
            self._controllers[k] = ctrl

        ctrl2 = LimitTriggerRepeatController(self._executor)
        ctrl2.setParent(self._root_tab or self.parent)
        ctrl2.finished.connect(self._on_limit_trigger_finished)
        self._controllers["限位触发-XYZ"] = ctrl2

        ctrl3 = XAbsG53RepeatController(self._executor)
        ctrl3.setParent(self._root_tab or self.parent)
        ctrl3.finished.connect(self._on_xabs_finished)
        self._controllers["G53重复精度-X"] = ctrl3

        ctrl4 = BacklashGapController(self._executor)
        ctrl4.setParent(self._root_tab or self.parent)
        ctrl4.finished.connect(self._on_backlash_finished)
        self._controllers["回程间隙-X"] = ctrl4

        ctrl5 = ToolProbeTestController(self._executor)
        ctrl5.setParent(self._root_tab or self.parent)
        ctrl5.progress.connect(lambda msg: self._append_log(f"[对刀重复测试] {msg}"))
        ctrl5.finished.connect(self._on_ctrl_finished)
        self._controllers["对刀重复测试"] = ctrl5

        for name, cls in [
            ("RFID读取测试", RFIDReadTestController),
            ("RFID读写测试", RFIDWriteReadTestController),
            ("RFID擦除测试", RFIDEraseController),
            ("刀库门循环", ToolDoorCycleController),
            ("装取刀RFID测试", ToolChangeRFIDTestController),
            ("Z轴探针往复", ZProbeStressTestController),
            ("分中测试-50x50", CenteringController),
            ("XY软限位撞击", SoftLimitXYHitController),
        ]:
            c = cls(self._executor)
            c.setParent(self._root_tab or self.parent)
            if hasattr(c, "progress"):
                c.progress.connect(lambda msg, n=name: self._append_log(f"[{n}] {msg}"))
            if hasattr(c, "finished"):
                if name == "XY软限位撞击":
                    c.finished.connect(lambda: self._on_ctrl_finished({"result": "OK"}))
                else:
                    c.finished.connect(self._on_ctrl_finished)
            self._controllers[name] = c
            if isinstance(c, CenteringController):
                self._centering_controller = c

        peripheral_tests = [
            ("主轴自动测试", ["M03 S3000"], ["M05"], 3, 2000),
            ("探针自动测试", ["M121"], ["M122"], 3, 13000),
            ("刀库门自动测试", ["M117"], ["M118"], 3, 1000),
            ("虎钳自动测试", ["M241"], ["M242"], 3, 3000),
            ("辅助设备自动测试", ["M7", "M104", "M102", "M125", "M138"], [], 2, 1200),
            ("排渣螺杆自动测试", ["M128.100", "M130.100", "M132.100"], ["M129", "M131", "M133"], 2, 1200),
        ]
        for name, cmds_on, cmds_off, cycles, interval in peripheral_tests:
            if cmds_on and cmds_off:
                c = _CycleCmdRunner(self.send_command_async, cmds_on[0], cmds_off[0], cycles, interval, self._root_tab or self.parent)
            else:
                c = _CmdSequenceRunner(self.send_command_async, cmds_on + cmds_off, interval, self._root_tab or self.parent)
            c.finished.connect(self._on_ctrl_finished)
            self._controllers[name] = c

    def _ctrl_result_str(self, result) -> str:
        if isinstance(result, dict):
            return result.get("result", str(result))
        if isinstance(result, tuple):
            return f"axis={result[0]}"
        return str(result)

    def _on_limit_trigger_finished(self, result: dict):
        self._on_ctrl_finished(result)

    def _on_xabs_finished(self, axis: str, full: list, stats: dict):
        self._on_ctrl_finished({"result": f"{axis} OK" if stats else f"{axis} NG", "axis": axis})

    def _on_backlash_finished(self, axis: str, full: list, stats: dict):
        self._on_ctrl_finished({"result": f"{axis} OK" if full else f"{axis} NG", "axis": axis})

    def _on_ctrl_finished(self, result):
        if self._shutdown:
            return
        self._cancel_timeout()
        elapsed = time.monotonic() - self._test_start_time
        name = self._current_test_name
        item = next((i for i in self._test_items if i.name == name), None)
        if item:
            res = self._ctrl_result_str(result)
            item.result = res
            self._append_log(f"<<< [{self._running_index + 1}/{len(self._queued_tests)}] 完成: {name} -> {res} ({elapsed:.1f}s)")
        self.progress_bar.setValue(self._running_index + 1)
        QTimer.singleShot(200, self._root_tab or self.parent, self._run_next_test)

    def _build_test_list(self, parent):
        categories = {}
        for item in self._test_items:
            categories.setdefault(item.category, []).append(item)

        for cat, items in categories.items():
            gb = _CollapsibleGroupBox(cat, expanded=True, parent=parent)
            gl = QGridLayout()
            gl.setContentsMargins(0, 4, 0, 4)
            gl.setHorizontalSpacing(12)
            gl.setVerticalSpacing(4)
            for i, item in enumerate(items):
                cb = QCheckBox(gb, text=item.name, command=lambda i=item: self._on_check_toggle(i))
                cb.setChecked(False)
                item.enabled = False
                item.checkbox = cb
                if item.name == "装取刀RFID测试":
                    h = QHBoxLayout()
                    h.setContentsMargins(0, 0, 0, 0)
                    h.addWidget(QLabel(gb, text="T"))
                    sp = QSpinBox(gb)
                    sp.setRange(1, 5)
                    sp.setValue(item.start_kw.get("tool_no", 1))
                    sp.valueChanged.connect(lambda v, kw=item: kw.start_kw.update({"tool_no": v}))
                    h.addWidget(sp)
                    gl.addLayout(h, i // 3, i % 3, 1, 2)
                else:
                    gl.addWidget(cb, i // 3, i % 3)
            gb.content_layout().addLayout(gl)
            self._check_layout.addWidget(gb)
        self._check_layout.addStretch(1)
        self._update_count()

    def _on_check_toggle(self, item: _TestItem):
        item.enabled = item.checkbox is not None and item.checkbox.isChecked()
        self._update_count()

    def _update_count(self):
        if self._count_label is None:
            return
        n = sum(1 for i in self._test_items if i.enabled)
        total = len(self._test_items)
        self._count_label.setText(f"已选 {n}/{total} 项")

    def _select_all(self):
        for item in self._test_items:
            if item.checkbox:
                item.checkbox.setChecked(True)
            item.enabled = True
        self._update_count()

    def _deselect_all(self):
        for item in self._test_items:
            if item.checkbox:
                item.checkbox.setChecked(False)
            item.enabled = False
        self._update_count()

    def _append_log(self, message: str):
        if self._shutdown:
            return
        if self.result_text is None:
            self.log(message)
            return
        self.result_text.appendPlainText(message)
        cursor = self.result_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.result_text.setTextCursor(cursor)

    def _start_poll(self):
        if self._shutdown:
            return
        parent = self._root_tab or self.parent
        if self._poll_timer is None:
            timer = QTimer(parent)
            timer.setInterval(self._POLL_MS)
            timer.timeout.connect(self._poll_status)
            self._poll_timer = timer
        if self._client is not None:
            self._client.ui_context = None
        self._poll_timer.start()

    def _stop_poll(self):
        if self._poll_timer is not None:
            self._poll_timer.stop()
        if self._client is not None:
            self._client.ui_context = None

    def _poll_status(self):
        if self._shutdown:
            self._stop_poll()
            return
        self.send_command_async("?", log_level="INFO", quick_debug_ui=False, clear_result=False)

    def _start_all(self):
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        selected = [item for item in self._test_items if item.enabled]
        if not selected:
            QMessageBox.warning(self.parent, "提示", "请至少勾选一个测试项")
            return
        try:
            rounds = int(self._rounds_spin.value())
        except Exception:
            rounds = 1
        rounds = max(1, min(rounds, 9999))
        for item in self._test_items:
            item.result = None
        self._suite_rounds = rounds
        self._queued_tests = []
        for r in range(rounds):
            for item in selected:
                self._queued_tests.append((r + 1, item))
        self._running_index = -1
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self._append_log("=" * 60)
        if rounds > 1:
            self._append_log(
                f"开始一键自动化测试，共 {len(selected)} 项 × {rounds} 次"
                f"（合计 {len(self._queued_tests)} 步）"
            )
        else:
            self._append_log(f"开始一键自动化测试，共 {len(selected)} 项")
        self._append_log("=" * 60)
        self.progress_bar.setValue(0)
        self.progress_bar.setMaximum(len(self._queued_tests))
        self._start_poll()
        self._run_next_test()

    def _run_next_test(self):
        self._running_index += 1
        if self._running_index >= len(self._queued_tests):
            self._finish_all()
            return
        round_no, item = self._queued_tests[self._running_index]
        rounds = getattr(self, "_suite_rounds", 1) or 1
        if rounds > 1:
            self._append_log(
                f"\n>>> [{self._running_index + 1}/{len(self._queued_tests)}] "
                f"第 {round_no}/{rounds} 次 — 正在执行: {item.name}"
            )
        else:
            self._append_log(
                f"\n>>> [{self._running_index + 1}/{len(self._queued_tests)}] 正在执行: {item.name}"
            )
        ctrl = self._controllers.get(item.name)
        if ctrl is None:
            self._append_log(f"   跳过: 未找到控制器 {item.name}")
            self._schedule_next(100)
            return
        self._current_ctrl = ctrl
        self._current_test_name = item.name
        self._test_start_time = time.monotonic()
        self._arm_timeout()

        try:
            if hasattr(ctrl, "start_test"):
                ctrl.start_test(**item.start_kw)
            elif hasattr(ctrl, "start"):
                ctrl.start(**item.start_kw)
            else:
                self._append_log(f"   错误: 控制器无 start/start_test 方法")
                self._cancel_timeout()
                self._schedule_next(100)
                return
            if not hasattr(ctrl, "finished"):
                self._poll_ctrl_running(ctrl, item.name)
        except Exception as e:
            self._cancel_timeout()
            self._append_log(f"   启动失败: {e}")
            self._append_log(f"   参数: {item.start_kw}")
            self._schedule_next(100)

    def _arm_timeout(self):
        self._cancel_timeout()
        t = QTimer(self._root_tab or self.parent)
        t.setSingleShot(True)
        t.timeout.connect(self._on_test_timeout)
        t.start(self._TEST_TIMEOUT_MS)
        self._timeout_timer = t

    def _cancel_timeout(self):
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
            self._timeout_timer.deleteLater()
            self._timeout_timer = None

    def _on_test_timeout(self):
        if self._shutdown:
            return
        name = self._current_test_name
        self._append_log(f"!!! 超时: {name}（{self._TEST_TIMEOUT_MS//60000}min）")
        if self._current_ctrl is not None and getattr(self._current_ctrl, "running", False):
            if hasattr(self._current_ctrl, "stop"):
                try:
                    self._current_ctrl.stop()
                except Exception:
                    pass
        self._on_ctrl_finished({"result": "TIMEOUT"})

    def _poll_ctrl_running(self, ctrl, name: str):
        if self._shutdown:
            return
        if not getattr(ctrl, "running", False):
            elapsed = time.monotonic() - self._test_start_time
            self._cancel_timeout()
            self._append_log(f"<<< [{self._running_index + 1}/{len(self._queued_tests)}] 完成: {name} ({elapsed:.1f}s)")
            item = next((i for i in self._test_items if i.name == name), None)
            if item:
                item.result = "OK"
            self.progress_bar.setValue(self._running_index + 1)
            self._schedule_next(200)
            return
        QTimer.singleShot(200, self._root_tab or self.parent, lambda: self._poll_ctrl_running(ctrl, name))

    def _schedule_next(self, ms: int):
        t = QTimer(self._root_tab or self.parent)
        t.setSingleShot(True)
        t.timeout.connect(self._run_next_test)
        t.start(ms)

    def _finish_all(self):
        self._stop_poll()
        self._cancel_timeout()
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.progress_bar.setValue(self.progress_bar.maximum())
        self._append_log("=" * 60)
        total = len([i for i in self._test_items if i.enabled])
        passed = sum(
            1 for i in self._test_items
            if i.enabled and i.result and ("OK" in str(i.result).upper() or "DONE" in str(i.result).upper())
        )
        failed = total - passed
        rounds = getattr(self, "_suite_rounds", 1) or 1
        if rounds > 1:
            self._append_log(
                f"一键自动化测试完成: {total} 项 × {rounds} 次，"
                f"通过 {passed}, 失败 {failed}"
            )
        else:
            self._append_log(f"一键自动化测试完成: 共 {total} 项, 通过 {passed}, 失败 {failed}")
        for item in self._test_items:
            if item.enabled and item.result:
                status = "PASS" if ("OK" in str(item.result).upper() or "DONE" in str(item.result).upper()) else "FAIL"
                self._append_log(f"  [{status}] {item.name}: {item.result}")
            elif item.enabled and item.result is None:
                self._append_log(f"  [SKIP] {item.name}: 未执行")
        self._append_log("=" * 60)
        self._current_ctrl = None

    def needs_serial_rx(self, rx: bytes) -> bool:
        if not rx or self._shutdown:
            return False
        if b"[PROBE:" not in rx:
            return False
        cc = self._centering_controller
        return cc is not None and getattr(cc, "running", False)

    def handle_serial_rx(self, rx: bytes) -> None:
        if not rx:
            return
        cc = self._centering_controller
        if cc is None:
            return
        text = rx.decode("utf-8", errors="ignore")
        for block in re.split(r"[\r\n]+", text):
            block = block.strip()
            if not block:
                continue
            if "[PROBE:" in block:
                xyz = parse_probe_xyz(block)
                if xyz is not None:
                    cc.on_probe(*xyz)

    def _stop_all(self):
        self._append_log("\n!!! 用户停止测试 !!!")
        if self._current_ctrl is not None and getattr(self._current_ctrl, "running", False):
            if hasattr(self._current_ctrl, "stop"):
                try:
                    self._current_ctrl.stop()
                except Exception:
                    pass
        self._halt_all_controllers()
        self._queued_tests = []
        self._running_index = len(self._queued_tests) if hasattr(self, "_queued_tests") else 0
        self._finish_all()

    def _halt_all_controllers(self):
        self._stop_poll()
        self._cancel_timeout()
        for name, ctrl in self._controllers.items():
            if getattr(ctrl, "running", False) and hasattr(ctrl, "stop"):
                try:
                    ctrl.stop()
                except Exception:
                    pass
            elif getattr(ctrl, "running", False):
                ctrl.running = False
        if self._executor is not None:
            self._executor.clear()

    def halt_for_serial_disconnect(self):
        self._halt_all_controllers()

    def shutdown(self):
        if self._shutdown:
            return
        self._shutdown = True
        self._halt_all_controllers()
