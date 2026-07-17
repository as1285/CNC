"""生产测试：整合 auto_test 各模组测试功能。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtSerialPort import QSerialPortInfo
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QMessageBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from auto_test.common.executor import CommandExecutor, executor_is_connected
from auto_test.common.port import SerialCommandClient
from auto_test.common.state import machstate
from auto_test.controllers import (
    BacklashGapController,
    CenteringController,
    DefaultMainControllerParamsWorker,
    HomingAccuracyController,
    RFIDReadTestController,
    RFIDWriteReadTestController,
    ToolChangeRFIDTestController,
    ToolProbeTestController,
    TravelSurveyController,
    XAbsG53RepeatController,
    ZProbeStressTestController,
    set_grating_scale_reader,
)
from auto_test.dispatch import production_test_dispatch
from auto_test.grating import GratingScaleDevice
from auto_test.limit_aging import (
    default_filename,
    generate_emergency_impact_gcode,
    generate_limit_aging_gcode,
    generate_xyz_limit_aging_gcode,
    parse_cycles,
    write_gcode_file,
)
from ui.qt_style import make_scroll_page, make_scroll_text
from ui.qt_widget_shims import QCheckBox, QGroupBox, QLabel, QLineEdit, QPushButton, QtStringVar


class ProductionTestModule:
    """生产测试主模块：子页涵盖三轴、刀库、探针、第四轴等。"""

    _POLL_MS = 300

    def __init__(self, parent, notebook, send_command_async, is_connected, log) -> None:
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.result_text = None
        self._client: SerialCommandClient | None = None
        self._executor: CommandExecutor | None = None
        self._poll_timer: QTimer | None = None
        self._grating = GratingScaleDevice()
        self._gcode_running = False
        self._default_params_worker: DefaultMainControllerParamsWorker | None = None
        self._controllers: dict = {}

    def create_tab(self) -> None:
        tab = QWidget(self.notebook)
        self.notebook.addTab(tab, "生产测试")
        root = QVBoxLayout(tab)
        root.setContentsMargins(0, 0, 0, 0)

        log_wrap, self.result_text = make_scroll_text(tab, height_lines=8, read_only=True)
        self._sub_tabs = QTabWidget(tab)
        root.addWidget(self._sub_tabs, 1)
        root.addWidget(log_wrap)

        self._build_module_tab()
        self._build_travel_tab()
        self._build_grating_tab()
        self._build_precision_tab()
        self._build_tool_tab()
        self._build_z_probe_tab()
        self._build_fourth_axis_tab()
        self._build_centering_tab()
        self._build_maintenance_tab()
        self._setup_executor()
        self._register_dispatch_handlers()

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

    def _setup_executor(self) -> None:
        self._client = SerialCommandClient(self.send_command_async)
        self._executor = CommandExecutor(self._client)
        self._executor.auto_unlock_enabled = True
        set_grating_scale_reader(self._grating.read_axis)

        self._controllers["travel"] = TravelSurveyController(self._executor)
        self._controllers["xabs"] = XAbsG53RepeatController(self._executor)
        self._controllers["backlash"] = BacklashGapController(self._executor)
        self._controllers["homing"] = HomingAccuracyController(self._executor)
        self._controllers["probe"] = ToolProbeTestController(self._executor)
        self._controllers["rfid_rd"] = RFIDReadTestController(self._executor)
        self._controllers["rfid_wr"] = RFIDWriteReadTestController(self._executor)
        self._controllers["tool_change"] = ToolChangeRFIDTestController(self._executor)
        self._controllers["z_probe"] = ZProbeStressTestController(self._executor)
        self._controllers["centering"] = CenteringController(self._executor)

        for ctrl in self._controllers.values():
            if hasattr(ctrl, "progress"):
                ctrl.progress.connect(self._append_log)

        self._controllers["travel"].finished.connect(self._on_travel_finished)
        self._controllers["probe"].finished.connect(
            lambda r: self._append_log(f"对刀测试完成: {r}")
        )
        self._controllers["rfid_rd"].finished.connect(
            lambda r: self._append_log(f"RFID读取完成: {r}")
        )
        self._controllers["rfid_wr"].finished.connect(
            lambda r: self._append_log(f"RFID读写完成: {r}")
        )
        self._controllers["tool_change"].finished.connect(
            lambda r: self._append_log(f"装取刀RFID完成: {r}")
        )
        self._controllers["centering"].finished.connect(
            lambda r: self._append_log(f"分中完成: {r}")
        )
        self._controllers["xabs"].finished.connect(self._on_xabs_finished)
        self._controllers["backlash"].finished.connect(self._on_backlash_finished)
        self._controllers["homing"].cell_measured.connect(self._on_homing_cell)
        self._controllers["xabs"].cell_measured.connect(self._fill_precision_cell)
        self._controllers["backlash"].cell_measured.connect(self._fill_precision_cell)

    def _register_dispatch_handlers(self) -> None:
        production_test_dispatch.clear()
        production_test_dispatch.register_probe_z(
            self._controllers["probe"].on_probe_result
        )
        production_test_dispatch.register_probe_xyz(
            self._controllers["centering"].on_probe
        )
        production_test_dispatch.register_rfid(
            self._controllers["rfid_rd"].on_rfid_result
        )
        production_test_dispatch.register_rfid(
            self._controllers["rfid_wr"].on_rfid_result
        )
        production_test_dispatch.register_tool_change(
            self._controllers["tool_change"].on_rfid_result
        )

    def handle_serial_text(self, text: str) -> None:
        production_test_dispatch.handle_text(text)

    def handle_serial_rx(self, rx: bytes) -> None:
        production_test_dispatch.handle_rx(rx)

    def _start_poll(self) -> None:
        if self._poll_timer is None:
            timer = QTimer(self.parent)
            timer.setInterval(self._POLL_MS)
            timer.timeout.connect(self._poll_status)
            self._poll_timer = timer
        if self._client is not None:
            self._client.ui_context = self._ui_context()
        self._poll_timer.start()
        self._poll_status()

    def _stop_poll(self) -> None:
        if self._poll_timer is not None:
            self._poll_timer.stop()
        if self._client is not None:
            self._client.ui_context = None

    def _poll_status(self) -> None:
        if not self._any_test_running():
            return
        self.send_command_async(
            "?",
            log_level="INFO",
            quick_debug_ui=True,
            ui_context=self._ui_context(),
            clear_result=False,
        )

    def _any_test_running(self) -> bool:
        for ctrl in self._controllers.values():
            if getattr(ctrl, "running", False):
                return True
        return self._gcode_running

    def halt_for_serial_disconnect(self) -> None:
        self._stop_poll()
        travel = self._controllers.get("travel")
        if travel is not None and travel.running:
            travel.stop()
        zc = self._controllers.get("z_probe")
        if zc is not None and zc.running:
            zc.running = False
        for name in ("probe", "rfid_rd", "rfid_wr", "tool_change", "centering"):
            ctrl = self._controllers.get(name)
            if ctrl is not None and getattr(ctrl, "running", False):
                if hasattr(ctrl, "stop"):
                    ctrl.stop()
        if self._executor is not None:
            self._executor.clear()
        self._gcode_running = False
        if self._grating.is_open():
            self._grating.close()

    # ----- 三模组 Gcode -----

    def _build_module_tab(self) -> None:
        page = QWidget()
        self._sub_tabs.addTab(page, "三模组")
        lay = QVBoxLayout(page)
        row = QHBoxLayout()
        self.cycles_var = QtStringVar(value="100")
        row.addWidget(QLabel(page, text="来回次数："))
        row.addWidget(QLineEdit(page, textvariable=self.cycles_var, width=8))
        for label, cmd in (
            ("急停冲击", self._gen_emergency),
            ("普通老化", lambda: self._gen_aging("XYZ")),
            ("X限位", lambda: self._gen_aging("X")),
            ("Y限位", lambda: self._gen_aging("Y")),
            ("Z限位", lambda: self._gen_aging("Z")),
            ("XYZ限位", self._gen_xyz_limit),
        ):
            row.addWidget(QPushButton(page, text=f"生成{label}Gcode", command=cmd, compact=True))
        row.addStretch()
        lay.addLayout(row)
        run_row = QHBoxLayout()
        run_row.addWidget(QPushButton(page, text="运行Gcode文件", command=self._run_gcode_file))
        run_row.addWidget(QPushButton(page, text="停止Gcode", command=self._stop_gcode))
        run_row.addStretch()
        lay.addLayout(run_row)
        lay.addStretch()

    def _gen_aging(self, axis: str) -> None:
        cycles = parse_cycles(self.cycles_var.get())
        if cycles is None:
            QMessageBox.warning(self.parent, "提示", "来回次数须为正整数")
            return
        try:
            lines = generate_limit_aging_gcode(axis, cycles)
        except ValueError as exc:
            QMessageBox.warning(self.parent, "提示", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(
            self.parent, "保存 G-code", default_filename(axis), "Text (*.txt)"
        )
        if not path:
            return
        out = write_gcode_file(Path(path), lines)
        self._append_log(f"已生成 {axis} G-code: {out}")

    def _gen_xyz_limit(self) -> None:
        cycles = parse_cycles(self.cycles_var.get())
        if cycles is None:
            QMessageBox.warning(self.parent, "提示", "来回次数须为正整数")
            return
        try:
            lines = generate_xyz_limit_aging_gcode(cycles)
        except ValueError as exc:
            QMessageBox.warning(self.parent, "提示", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(
            self.parent, "保存 G-code", default_filename("XYZ轴限位"), "Text (*.txt)"
        )
        if not path:
            return
        out = write_gcode_file(Path(path), lines)
        self._append_log(f"已生成 XYZ限位 G-code: {out}")

    def _gen_emergency(self) -> None:
        cycles = parse_cycles(self.cycles_var.get())
        if cycles is None:
            QMessageBox.warning(self.parent, "提示", "来回次数须为正整数")
            return
        lines = generate_emergency_impact_gcode(cycles)
        path, _ = QFileDialog.getSaveFileName(
            self.parent, "保存急停冲击 G-code", "急停冲击Gcode.txt", "Text (*.txt)"
        )
        if not path:
            return
        out = write_gcode_file(Path(path), lines)
        self._append_log(f"已生成急停冲击 G-code: {out}")

    def _run_gcode_file(self) -> None:
        if not executor_is_connected(self._executor):
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        path, _ = QFileDialog.getOpenFileName(self.parent, "选择 G-code", "", "Text (*.txt)")
        if not path:
            return
        lines = [
            ln.strip()
            for ln in Path(path).read_text(encoding="utf-8", errors="ignore").splitlines()
            if ln.strip() and not ln.strip().startswith(";")
        ]
        if not lines:
            return
        self._gcode_running = True
        self._start_poll()
        self._executor.clear()
        self._executor.enqueue_list(lines)
        self._append_log(f"开始运行 G-code: {path} ({len(lines)} 行)")

        def _watch():
            if self._executor is None or not self._gcode_running:
                return
            if not self._executor.waiting and not self._executor.queue:
                self._gcode_running = False
                self._append_log("G-code 运行完成")
                if not self._any_test_running():
                    self._stop_poll()
                return
            QTimer.singleShot(500, _watch)

        QTimer.singleShot(500, _watch)

    def _stop_gcode(self) -> None:
        self._gcode_running = False
        if self._executor is not None:
            self._executor.clear()
            self._client.send_text("0x85")
            self._client.send_text("$X")
        self._append_log("G-code 已停止")

    # ----- 行程摸底 -----

    def _build_travel_tab(self) -> None:
        page = QWidget()
        self._sub_tabs.addTab(page, "行程摸底")
        lay = QVBoxLayout(page)
        self.travel_tip = QLabel(page, text="")
        self.travel_tip.setWordWrap(True)
        lay.addWidget(self.travel_tip)
        row = QHBoxLayout()
        row.addWidget(QLabel(page, text="参与测试的轴："))
        self.travel_checks: dict[str, QCheckBox] = {}
        for axis in ("X", "Y", "Z"):
            cb = QCheckBox(page, text=axis)
            cb.setChecked(True)
            cb.stateChanged.connect(self._update_travel_tip)
            self.travel_checks[axis] = cb
            row.addWidget(cb)
        row.addWidget(QLabel(page, text="测试次数："))
        self.travel_repeat_var = QtStringVar(value="1")
        repeat_edit = QLineEdit(page, textvariable=self.travel_repeat_var, width=6)
        repeat_edit.textChanged.connect(self._update_travel_tip)
        row.addWidget(repeat_edit)
        row.addStretch()
        lay.addLayout(row)
        btn_row = QHBoxLayout()
        self.travel_start_btn = QPushButton(page, text="开始行程摸底", command=self._start_travel)
        self.travel_stop_btn = QPushButton(page, text="停止", command=self._stop_travel)
        self.travel_stop_btn.setEnabled(False)
        btn_row.addWidget(self.travel_start_btn)
        btn_row.addWidget(self.travel_stop_btn)
        btn_row.addStretch()
        lay.addLayout(btn_row)
        lay.addStretch()
        self._update_travel_tip()

    def _selected_travel_axes(self) -> list[str]:
        return [a for a, cb in self.travel_checks.items() if cb.isChecked()]

    def _parse_repeat(self, var: QtStringVar) -> int | None:
        text = var.get().strip()
        if not text:
            return 1
        try:
            n = int(text)
        except ValueError:
            return None
        return n if n >= 1 else None

    def _update_travel_tip(self, *_args) -> None:
        axes = self._selected_travel_axes()
        if not axes:
            self.travel_tip.setText("请至少勾选一根轴。")
            return
        repeat = self._parse_repeat(self.travel_repeat_var)
        if repeat is None:
            self.travel_tip.setText("测试次数须为不小于 1 的整数。")
            return
        rules = []
        for axis in axes:
            op, limit = TravelSurveyController.CRITERIA[axis]
            rules.append(f"{axis}≥{limit:g}mm" if op == "ge" else f"{axis}>{limit:g}mm")
        self.travel_tip.setText(
            f"共 {repeat} 次；每次回零后以 F50 测 { '/'.join(axes) } 行程；要求 {'，'.join(rules)}。"
        )

    def _start_travel(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        axes = self._selected_travel_axes()
        repeat = self._parse_repeat(self.travel_repeat_var)
        if not axes or repeat is None:
            QMessageBox.warning(self.parent, "提示", "请检查轴选择与测试次数")
            return
        self.travel_start_btn.setEnabled(False)
        self.travel_stop_btn.setEnabled(True)
        self._start_poll()
        self._controllers["travel"].start(axes=axes, repeat_count=repeat)

    def _stop_travel(self) -> None:
        self._controllers["travel"].stop()
        self.travel_start_btn.setEnabled(True)
        self.travel_stop_btn.setEnabled(False)
        if not self._any_test_running():
            self._stop_poll()

    def _on_travel_finished(self, result: dict) -> None:
        self.travel_start_btn.setEnabled(True)
        self.travel_stop_btn.setEnabled(False)
        self._append_log(f"行程摸底结果: {result.get('result')}")
        if not self._any_test_running():
            self._stop_poll()

    # ----- 光栅尺 -----

    def _build_grating_tab(self) -> None:
        page = QWidget()
        self._sub_tabs.addTab(page, "光栅尺")
        lay = QVBoxLayout(page)
        row = QHBoxLayout()
        self.grating_port = QComboBox(page)
        self._refresh_grating_ports()
        row.addWidget(QPushButton(page, text="刷新", command=self._refresh_grating_ports, compact=True))
        row.addWidget(QPushButton(page, text="打开", command=self._open_grating, compact=True))
        row.addWidget(QPushButton(page, text="关闭", command=self._close_grating, compact=True))
        row.addWidget(self.grating_port)
        lay.addLayout(row)
        self.grating_status = QLabel(page, text="未连接")
        lay.addWidget(self.grating_status)
        read_row = QHBoxLayout()
        QPushButton(page, text="读取XYZ", command=self._read_grating_xyz, compact=True).pack_in(read_row)
        for axis in "XYZ":
            QPushButton(page, text=f"{axis}清零", command=lambda a=axis: self._zero_grating(a), compact=True).pack_in(read_row)
        read_row.addStretch()
        lay.addLayout(read_row)
        lay.addStretch()

    def _refresh_grating_ports(self) -> None:
        self.grating_port.clear()
        for info in QSerialPortInfo.availablePorts():
            self.grating_port.addItem(info.portName())

    def _open_grating(self) -> None:
        port = self.grating_port.currentText()
        if not port:
            return
        try:
            self._grating.open(port)
            self.grating_status.setText(f"已连接 {port}")
        except RuntimeError as exc:
            QMessageBox.warning(self.parent, "提示", str(exc))

    def _close_grating(self) -> None:
        self._grating.close()
        self.grating_status.setText("未连接")

    def _read_grating_xyz(self) -> None:
        try:
            _tx, _rx, x, y, z = self._grating.read_xyz()
            self.grating_status.setText(f"X={x:.4f} Y={y:.4f} Z={z:.4f} mm")
        except Exception as exc:
            QMessageBox.warning(self.parent, "提示", str(exc))

    def _zero_grating(self, axis: str) -> None:
        try:
            self._grating.zero_axis(axis)
            self._append_log(f"光栅 {axis} 已清零")
        except Exception as exc:
            QMessageBox.warning(self.parent, "提示", str(exc))

    # ----- 精度 / 回程 / 回零 -----

    def _build_precision_tab(self) -> None:
        page = QWidget()
        self._sub_tabs.addTab(page, "XYZ精度")
        lay = QVBoxLayout(page)
        ctrl_row = QHBoxLayout()
        self.precision_axis = QComboBox(page)
        self.precision_axis.addItems(["X", "Y", "Z"])
        self.precision_feed = QComboBox(page)
        self.precision_feed.addItems(["500", "1500", "3000"])
        self.precision_feed.setCurrentText("1500")
        ctrl_row.addWidget(QLabel(page, text="轴"))
        ctrl_row.addWidget(self.precision_axis)
        ctrl_row.addWidget(QLabel(page, text="F"))
        ctrl_row.addWidget(self.precision_feed)
        QPushButton(page, text="G53重复精度", command=self._start_xabs, compact=True).pack_in(ctrl_row)
        QPushButton(page, text="回程间隙", command=self._start_backlash, compact=True).pack_in(ctrl_row)
        ctrl_row.addStretch()
        lay.addLayout(ctrl_row)
        hint = QLabel(
            page,
            text="回零精度：在下方表格「刻度回零」行点击按钮，对单刻度执行 $HX/$HY/$HZ 回零并读光栅。",
        )
        hint.setWordWrap(True)
        lay.addWidget(hint)
        homing_row = QHBoxLayout()
        self.homing_axis = QComboBox(page)
        self.homing_axis.addItems(["X", "Y", "Z"])
        self.homing_axis.currentTextChanged.connect(self._rebuild_homing_table)
        homing_row.addWidget(QLabel(page, text="回零轴"))
        homing_row.addWidget(self.homing_axis)
        homing_row.addStretch()
        lay.addLayout(homing_row)
        self.homing_table = QTableWidget(page)
        lay.addWidget(self.homing_table, 1)
        self._rebuild_homing_table("X")
        self.precision_table = QTableWidget(page)
        lay.addWidget(self.precision_table, 1)

    def _axis_feed(self) -> tuple[str, float]:
        return self.precision_axis.currentText(), float(self.precision_feed.currentText())

    def _start_xabs(self) -> None:
        if not self._grating.is_open():
            QMessageBox.warning(self.parent, "提示", "请先打开光栅尺串口")
            return
        axis, feed = self._axis_feed()
        self._init_precision_table(
            XAbsG53RepeatController.TOTAL_ROWS,
            XAbsG53RepeatController.MAX_NUM_COLS,
            XAbsG53RepeatController.ROW_LABELS,
            XAbsG53RepeatController.steps_for_axis(axis),
        )
        self._start_poll()
        self._controllers["xabs"].start(axis=axis, feed_mm_min=feed)

    def _start_backlash(self) -> None:
        if not self._grating.is_open():
            QMessageBox.warning(self.parent, "提示", "请先打开光栅尺串口")
            return
        axis, feed = self._axis_feed()
        self._init_precision_table(
            BacklashGapController.TOTAL_ROWS,
            BacklashGapController.MAX_NUM_COLS,
            BacklashGapController.ROW_LABELS,
            BacklashGapController.steps_for_axis(axis),
        )
        self._start_poll()
        self._controllers["backlash"].start(axis=axis, feed_mm_min=feed)

    def _init_precision_table(self, rows, cols, row_labels, steps):
        steps = tuple(steps)
        self.precision_table.setRowCount(rows)
        self.precision_table.setColumnCount(len(steps))
        self.precision_table.setVerticalHeaderLabels(list(row_labels))
        self.precision_table.setHorizontalHeaderLabels([str(s) for s in steps])
        for r in range(rows):
            for c in range(len(steps)):
                self.precision_table.setItem(r, c, QTableWidgetItem(""))

    def _fill_precision_cell(self, row: int, col: int, value: float) -> None:
        item = self.precision_table.item(row, col)
        if item is None:
            item = QTableWidgetItem("")
            self.precision_table.setItem(row, col, item)
        item.setText(f"{value:.4f}")

    def _on_xabs_finished(self, axis, _table, stats) -> None:
        self._append_log(f"{axis} G53重复精度完成: {stats}")
        if not self._any_test_running():
            self._stop_poll()

    def _on_backlash_finished(self, axis, _table, _stats) -> None:
        self._append_log(f"{axis} 回程间隙测试完成")
        if not self._any_test_running():
            self._stop_poll()

    def _rebuild_homing_table(self, axis: str) -> None:
        steps = HomingAccuracyController.measure_steps_for_axis(axis)
        self.homing_table.setRowCount(HomingAccuracyController.TOTAL_ROWS)
        self.homing_table.setColumnCount(len(steps))
        self.homing_table.setVerticalHeaderLabels(list(HomingAccuracyController.ROW_LABELS))
        self.homing_table.setHorizontalHeaderLabels([str(s) for s in steps])
        for c, scale in enumerate(steps):
            btn = QPushButton(self.homing_table, text=f"回零 {scale}", compact=True)
            btn.clicked.connect(lambda _=False, col=c: self._run_homing_point(col))
            self.homing_table.setCellWidget(HomingAccuracyController.ROW_BUTTON, c, btn)
            self.homing_table.setItem(
                HomingAccuracyController.ROW_VALUE, c, QTableWidgetItem("")
            )

    def _run_homing_point(self, col: int) -> None:
        if not self._grating.is_open():
            QMessageBox.warning(self.parent, "提示", "请先打开光栅尺串口")
            return
        axis = self.homing_axis.currentText()
        feed = float(self.precision_feed.currentText())
        self._start_poll()
        self._controllers["homing"].run_point(col, axis, feed)

    def _on_homing_cell(self, row: int, col: int, value: float) -> None:
        item = self.homing_table.item(row, col)
        if item is None:
            item = QTableWidgetItem("")
            self.homing_table.setItem(row, col, item)
        item.setText(f"{value:.6f}")
        if not self._any_test_running():
            self._stop_poll()

    # ----- 刀库 -----

    def _build_tool_tab(self) -> None:
        page = QWidget()
        self._sub_tabs.addTab(page, "刀库")
        lay = QVBoxLayout(page)
        row1 = QHBoxLayout()
        self.probe_times_var = QtStringVar(value="20")
        row1.addWidget(QLabel(page, text="对刀次数"))
        row1.addWidget(QLineEdit(page, textvariable=self.probe_times_var, width=6))
        QPushButton(page, text="对刀重复测试(M124)", command=self._start_probe, compact=True).pack_in(row1)
        row1.addStretch()
        lay.addLayout(row1)
        row2 = QHBoxLayout()
        QPushButton(page, text="RFID读取10次", command=self._start_rfid_read, compact=True).pack_in(row2)
        self.rfid_wr_rounds = QtStringVar(value="10")
        row2.addWidget(QLabel(page, text="读写轮数"))
        row2.addWidget(QLineEdit(page, textvariable=self.rfid_wr_rounds, width=6))
        QPushButton(page, text="RFID一键读写测试", command=self._start_rfid_wr, compact=True).pack_in(row2)
        row2.addStretch()
        lay.addLayout(row2)
        row3 = QHBoxLayout()
        self.tool_change_no = QtStringVar(value="1")
        self.tool_change_count = QtStringVar(value="10")
        row3.addWidget(QLabel(page, text="刀位"))
        row3.addWidget(QLineEdit(page, textvariable=self.tool_change_no, width=4))
        row3.addWidget(QLabel(page, text="次数"))
        row3.addWidget(QLineEdit(page, textvariable=self.tool_change_count, width=4))
        QPushButton(page, text="装取刀RFID稳定性", command=self._start_tool_change, compact=True).pack_in(row3)
        row3.addStretch()
        lay.addLayout(row3)
        lay.addStretch()

    def _start_probe(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        try:
            times = int(self.probe_times_var.get())
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "对刀次数须为整数")
            return
        self._start_poll()
        self._controllers["probe"].start_test(times)

    def _start_rfid_read(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        self._start_poll()
        self._controllers["rfid_rd"].start()

    def _start_rfid_wr(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        try:
            rounds = int(self.rfid_wr_rounds.get())
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "轮数须为整数")
            return
        self._start_poll()
        self._controllers["rfid_wr"].start(round_count=rounds)

    def _start_tool_change(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        try:
            tool_no = int(self.tool_change_no.get())
            count = int(self.tool_change_count.get())
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "刀位/次数须为整数")
            return
        self._start_poll()
        self._controllers["tool_change"].start(tool_no, count)

    # ----- Z 探针 -----

    def _build_z_probe_tab(self) -> None:
        page = QWidget()
        self._sub_tabs.addTab(page, "Z轴探针")
        lay = QVBoxLayout(page)
        lay.addWidget(
            QLabel(
                page,
                text="Z轴探针持续触发：上电后往复 G38.2 探针测试，默认 30 次。",
            )
        )
        row = QHBoxLayout()
        self.z_probe_times = QtStringVar(value="30")
        row.addWidget(QLabel(page, text="来回次数"))
        row.addWidget(QLineEdit(page, textvariable=self.z_probe_times, width=6))
        QPushButton(page, text="探针上移(M115)", command=lambda: self._send_simple("M115"), compact=True).pack_in(row)
        QPushButton(page, text="探针下移(M116)", command=lambda: self._send_simple("M116"), compact=True).pack_in(row)
        QPushButton(page, text="开始往复测试", command=self._start_z_probe, compact=True).pack_in(row)
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()

    def _send_simple(self, cmd: str) -> None:
        if self._client is not None:
            self._client.send_text(cmd)

    def _start_z_probe(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        try:
            times = int(self.z_probe_times.get())
        except ValueError:
            times = 30
        self._start_poll()
        self._controllers["z_probe"].start(times)

    # ----- 第四轴 -----

    def _build_fourth_axis_tab(self) -> None:
        page = QWidget()
        self._sub_tabs.addTab(page, "第四轴")
        lay = QVBoxLayout(page)
        row1 = QHBoxLayout()
        self.fa_angle_var = QtStringVar(value="360")
        row1.addWidget(QLabel(page, text="角度 A"))
        row1.addWidget(QLineEdit(page, textvariable=self.fa_angle_var, width=10))
        row1.addStretch()
        lay.addLayout(row1)
        row2 = QHBoxLayout()
        self.fa_speed_var = QtStringVar(value="3600")
        row2.addWidget(QLabel(page, text="速度(deg/min)"))
        row2.addWidget(QLineEdit(page, textvariable=self.fa_speed_var, width=10))
        QPushButton(page, text="旋转A轴", command=self._rotate_fourth_axis, compact=True).pack_in(row2)
        QPushButton(page, text="A回零", command=lambda: self._send_simple("$HA"), compact=True).pack_in(row2)
        self.fa_elapsed = QLabel(page, text="用时：--")
        row2.addWidget(self.fa_elapsed)
        row2.addStretch()
        lay.addLayout(row2)
        self._fa_timer = QTimer(self.parent)
        self._fa_timer.setInterval(200)
        self._fa_timer.timeout.connect(self._check_fourth_axis_done)
        self._fa_start_angle = 0.0
        self._fa_target_delta = 0.0
        lay.addStretch()

    def _rotate_fourth_axis(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        try:
            angle = float(self.fa_angle_var.get())
            speed = float(self.fa_speed_var.get())
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "角度/速度无效")
            return
        self._fa_start_angle = machstate.mpos_a
        self._fa_target_delta = angle
        self._fa_timer.start()
        self._start_poll()
        self._send_simple(f"G91 G1 A{angle:g} F{speed:g}")

    def _check_fourth_axis_done(self) -> None:
        delta = abs(machstate.mpos_a - self._fa_start_angle)
        if delta >= abs(self._fa_target_delta) - 0.01:
            self._fa_timer.stop()
            self.fa_elapsed.setText(f"完成，A={machstate.mpos_a:.3f}")
            if not self._any_test_running():
                self._stop_poll()

    # ----- 分中 -----

    def _build_centering_tab(self) -> None:
        page = QWidget()
        self._sub_tabs.addTab(page, "分中")
        lay = QVBoxLayout(page)
        row = QHBoxLayout()
        self.center_w_var = QtStringVar(value="50")
        self.center_h_var = QtStringVar(value="50")
        self.center_repeat_var = QtStringVar(value="5")
        row.addWidget(QLabel(page, text="宽"))
        row.addWidget(QLineEdit(page, textvariable=self.center_w_var, width=6))
        row.addWidget(QLabel(page, text="高"))
        row.addWidget(QLineEdit(page, textvariable=self.center_h_var, width=6))
        row.addWidget(QLabel(page, text="重复"))
        row.addWidget(QLineEdit(page, textvariable=self.center_repeat_var, width=4))
        QPushButton(page, text="开始分中", command=self._start_centering, compact=True).pack_in(row)
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()

    def _start_centering(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        try:
            w = float(self.center_w_var.get())
            h = float(self.center_h_var.get())
            repeat = int(self.center_repeat_var.get())
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "参数无效")
            return
        self._start_poll()
        self._controllers["centering"].start(w, h, repeat_count=repeat)

    # ----- 维护 -----

    def _build_maintenance_tab(self) -> None:
        page = QWidget()
        self._sub_tabs.addTab(page, "维护")
        lay = QVBoxLayout(page)
        lay.addWidget(
            QPushButton(page, text="恢复主控默认参数", command=self._restore_default_params),
            alignment=Qt.AlignmentFlag.AlignLeft,
        )
        lay.addStretch()

    def _restore_default_params(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        if self._default_params_worker is not None and self._default_params_worker.isRunning():
            QMessageBox.warning(self.parent, "提示", "正在恢复参数")
            return
        self._default_params_worker = DefaultMainControllerParamsWorker(self._client)
        self._default_params_worker.progress.connect(self._append_log)
        self._default_params_worker.finished.connect(
            lambda ok, msg: self._append_log(msg)
        )
        self._default_params_worker.start()


# QPushButton pack helper
def _patch_pushbutton_pack():
    def pack_in(self, layout: QHBoxLayout):
        layout.addWidget(self)

    if not hasattr(QPushButton, "pack_in"):
        QPushButton.pack_in = pack_in  # type: ignore[attr-defined]


_patch_pushbutton_pack()
