"""生产测试：整合 auto_test 各模组测试功能。"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtSerialPort import QSerialPortInfo
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QMessageBox,
    QPlainTextEdit,
    QRadioButton,
    QSplitter,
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
    RFIDEraseController,
    RFIDReadTestController,
    RFIDWriteReadTestController,
    ToolChangeRFIDTestController,
    ToolDoorCycleController,
    ToolProbeTestController,
    TravelSurveyController,
    XAbsG53RepeatController,
    ZProbeStressTestController,
    set_grating_scale_reader,
)
from auto_test.limit_trigger_repeat import LimitTriggerRepeatController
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
from auto_test.soft_limit_xy import SoftLimitXYHitController
from auto_test.tool_library_t_info import try_parse_t_info_buffer
from ui.modules.production_test_auto_burn import AutoBurnPanel
from ui.modules.production_test_complete_machine import CompleteMachinePanel
from ui.modules.production_test_spindle_cooling import SpindleCoolingPanel
from ui.modules.production_test_tool_library import ToolLibraryPanel
from ui.qt_style import PAD_PAGE, apply_compact_layout, make_scroll_text
from ui.qt_widget_shims import QCheckBox, QLabel, QLineEdit, QPushButton, QtStringVar

class ProductionTestModule:
    """生产测试主模块：子页涵盖三轴、刀库、探针、第四轴等。"""

    _POLL_MS = 200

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
        self._tool_library = ToolLibraryPanel(self)
        self._complete_machine = CompleteMachinePanel(self)
        self._auto_burn = AutoBurnPanel(self)
        self._spindle_cooling = SpindleCoolingPanel(self)
        self._receiving_t_info = False
        self._t_info_buffer = ""
        self._x_abs_stat_labels: list[QLabel] = []
        self._root_tab: QWidget | None = None
        self._shutdown = False
        self._fa_timer: QTimer | None = None
        self._sub_tab_builders: dict[int, Callable[[QWidget], None]] = {}
        self.soft_limit_xy_start_btn: QPushButton | None = None
        self.soft_limit_xy_stop_btn: QPushButton | None = None
        self._jog_press_timer: QTimer | None = None
        self._jog_axis: str | None = None
        self._jog_direction: str | None = None
        self._jog_long_press = False

    def create_tab(self) -> None:
        tab = QWidget(self.notebook)
        self._root_tab = tab
        self.notebook.addTab(tab, "生产测试")
        root = QVBoxLayout(tab)
        apply_compact_layout(
            root, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=4
        )

        split = QSplitter(Qt.Orientation.Vertical)
        root.addWidget(split, 1)

        self._sub_tabs = QTabWidget(tab)
        split.addWidget(self._sub_tabs)

        log_wrap, self.result_text = make_scroll_text(tab, height_lines=5, read_only=True)
        self.result_text.setMaximumBlockCount(500)
        split.addWidget(log_wrap)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([520, 140])

        for title, builder in (
            ("整机", self._build_complete_machine_tab),
            ("控制台", self._build_console_tab),
            ("三模组", self._build_module_tab),
            ("行程摸底", self._build_travel_tab),
            ("限位触发", self._build_limit_trigger_tab),
            ("光栅尺", self._build_grating_tab),
            ("XYZ精度", self._build_precision_tab),
            ("刀库", self._build_tool_tab),
            ("Z轴探针", self._build_z_probe_tab),
            ("第四轴", self._build_fourth_axis_tab),
            ("电动虎钳", self._build_electric_vise_tab),
            ("分中", self._build_centering_tab),
            ("主轴散热", self._build_spindle_cooling_tab),
            ("自动烧录", self._build_auto_burn_tab),
            ("维护", self._build_maintenance_tab),
        ):
            placeholder = QWidget()
            idx = self._sub_tabs.addTab(placeholder, title)
            self._sub_tab_builders[idx] = builder

        self._sub_tabs.currentChanged.connect(self._ensure_sub_tab_built)
        # 先露出生产测试壳，下一帧再挂控制器，缩短切到该页时的卡顿
        self.parent.schedule_ui(0, self._finish_production_init)

    def _finish_production_init(self) -> None:
        if self._shutdown or self._executor is not None:
            return
        self._setup_executor()
        self._register_dispatch_handlers()
        self._ensure_sub_tab_built(self._sub_tabs.currentIndex())

    def _ensure_sub_tab_built(self, index: int) -> None:
        """首次切换到子页时再构建控件，加快启动与切页响应。"""
        if self._shutdown or index < 0:
            return
        if self._executor is None:
            self._finish_production_init()
            if self._executor is None:
                return
        builder = self._sub_tab_builders.pop(index, None)
        if builder is None:
            return
        page = self._sub_tabs.widget(index)
        if page is None or page.layout() is not None:
            return
        builder(page)

    def _ui_context(self):
        return (self.result_text, False)

    def _append_log(self, message: str) -> None:
        if threading.current_thread() is not threading.main_thread():
            self.parent.run_on_ui(self._append_log, message)
            return
        if self._shutdown:
            return
        if self.result_text is None:
            self.log(message)
            return
        self.result_text.appendPlainText(message)
        cursor = self.result_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.result_text.setTextCursor(cursor)

    def _setup_executor(self) -> None:
        self._client = SerialCommandClient(
            self.send_command_async,
            on_exchange=lambda cmd: self._append_log(f"发送: {cmd}"),
        )
        self._executor = CommandExecutor(self._client)
        self._executor.auto_unlock_enabled = True
        set_grating_scale_reader(self._grating.read_axis)

        self._controllers["travel"] = TravelSurveyController(self._executor)
        self._controllers["limit_trigger"] = LimitTriggerRepeatController(self._executor)
        self._controllers["xabs"] = XAbsG53RepeatController(self._executor)
        self._controllers["backlash"] = BacklashGapController(self._executor)
        self._controllers["homing"] = HomingAccuracyController(self._executor)
        self._controllers["probe"] = ToolProbeTestController(self._executor)
        self._controllers["rfid_rd"] = RFIDReadTestController(self._executor)
        self._controllers["rfid_wr"] = RFIDWriteReadTestController(self._executor)
        self._controllers["rfid_erase"] = RFIDEraseController(self._executor)
        self._controllers["door_cycle"] = ToolDoorCycleController(self._executor)
        self._controllers["tool_change"] = ToolChangeRFIDTestController(self._executor)
        self._controllers["z_probe"] = ZProbeStressTestController(self._executor)
        self._controllers["centering"] = CenteringController(self._executor)
        self._controllers["soft_limit_xy"] = SoftLimitXYHitController(self._executor)
        timer_parent = self._timer_parent()
        for ctrl in self._controllers.values():
            ctrl.setParent(timer_parent)
            if hasattr(ctrl, "progress"):
                ctrl.progress.connect(self._append_log)

        self._controllers["travel"].finished.connect(self._on_travel_finished)
        self._controllers["limit_trigger"].finished.connect(self._on_limit_trigger_finished)
        self._controllers["probe"].finished.connect(
            lambda r: self._append_log(f"对刀测试完成: {r}")
        )
        self._controllers["rfid_rd"].finished.connect(
            lambda r: self._append_log(f"RFID读取完成: {r}")
        )
        self._controllers["rfid_wr"].finished.connect(
            lambda r: self._append_log(f"RFID读写完成: {r}")
        )
        self._controllers["rfid_erase"].finished.connect(self._tool_library.on_rfid_erase_finished)
        self._controllers["door_cycle"].finished.connect(self._tool_library.on_door_cycle_finished)
        self._controllers["tool_change"].finished.connect(
            lambda r: self._append_log(f"装取刀RFID完成: {r}")
        )
        self._controllers["centering"].finished.connect(self._on_centering_finished)
        self._controllers["xabs"].finished.connect(self._on_xabs_finished)
        self._controllers["probe"].finished.connect(self._tool_library.on_probe_finished)
        self._controllers["rfid_wr"].finished.connect(self._tool_library.on_rfid_wr_finished)
        self._controllers["tool_change"].finished.connect(self._tool_library.on_tool_change_finished)
        self._controllers["backlash"].finished.connect(self._on_backlash_finished)
        self._controllers["homing"].cell_measured.connect(self._on_homing_cell)
        self._controllers["xabs"].cell_measured.connect(self._fill_precision_cell)
        self._controllers["backlash"].cell_measured.connect(self._fill_precision_cell)
        self._controllers["soft_limit_xy"].finished.connect(self._on_soft_limit_xy_finished)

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
        production_test_dispatch.register_rfid(
            self._controllers["rfid_erase"].on_rfid_result
        )
        production_test_dispatch.register_tool_change(
            self._controllers["tool_change"].on_rfid_result
        )

    def needs_serial_rx(self, rx: bytes) -> bool:
        """测试运行、刀库 $T、或 $$ 机器参数注入时需要处理串口数据。"""
        if self._shutdown or not rx:
            return False
        if self._receiving_t_info or b"$210=" in rx or b"$228=" in rx:
            return True
        soft = self._controllers.get("soft_limit_xy")
        if soft is not None and getattr(soft, "running", False) and b"$" in rx:
            return True
        if not self._any_test_running():
            return False
        if b"[PROBE:" in rx or b"toolData" in rx or b"tooldata" in rx.lower():
            return True
        return b"\xfe\xfe" in rx.lower()

    def handle_serial_rx(self, rx: bytes) -> None:
        if self._shutdown or not rx:
            return
        if self._any_test_running() and (
            b"[PROBE:" in rx
            or b"toolData" in rx
            or b"tooldata" in rx.lower()
            or b"\xfe\xfe" in rx.lower()
        ):
            production_test_dispatch.handle_rx(rx)
        soft = self._controllers.get("soft_limit_xy")
        if soft is not None and getattr(soft, "running", False):
            self._inject_machine_params_from_rx(rx, soft)
        if b"$210=" in rx or b"$228=" in rx:
            self._receiving_t_info = True
        if self._receiving_t_info:
            text = rx.decode("utf-8", errors="ignore")
            self._t_info_buffer += text
            parsed = try_parse_t_info_buffer(
                self._t_info_buffer, machstate.knife_magazine_orientation
            )
            if parsed is not None:
                coords, _ok = parsed
                self._tool_library.callback_t_info(*coords)
                self._receiving_t_info = False
                self._t_info_buffer = ""
                self._append_log("刀库坐标已更新（$T）")

    def _inject_machine_params_from_rx(self, rx: bytes, soft) -> None:
        text = rx.decode("utf-8", errors="ignore")
        matches = re.findall(r"\$(\d+)=([^\s\r\n'$]+)", text)
        if not matches:
            return
        values = {int(param): value.strip() for param, value in matches}
        soft.on_machine_params(values)

    def _timer_parent(self) -> QWidget:
        return self._root_tab or self.parent

    def _start_poll(self) -> None:
        if self._shutdown:
            return
        parent = self._timer_parent()
        if self._poll_timer is None:
            timer = QTimer(parent)
            timer.setInterval(self._POLL_MS)
            timer.timeout.connect(self._poll_status)
            self._poll_timer = timer
        # 不再把 result_text 绑到 client.ui_context，避免 ? 轮询与 WiFi 状态报文刷屏
        if self._client is not None:
            self._client.ui_context = None
        # 测试运行期间保持 RX 兴趣，避免空闲监控丢弃小屏状态推送
        if not getattr(self, "_poll_rx_held", False):
            acquire = getattr(self.parent, "acquire_rx_interest", None)
            if callable(acquire):
                acquire()
                self._poll_rx_held = True
        self._poll_timer.start()
        self._poll_status()

    def _stop_poll(self) -> None:
        if self._poll_timer is not None:
            self._poll_timer.stop()
        if self._client is not None:
            self._client.ui_context = None
        if getattr(self, "_poll_rx_held", False):
            release = getattr(self.parent, "release_rx_interest", None)
            if callable(release):
                release()
            self._poll_rx_held = False

    def _poll_status(self) -> None:
        if self._shutdown or not self._any_test_running():
            self._stop_poll()
            return
        # 轮询 ? 仅更新 machstate，绝不写入本页日志
        self.send_command_async(
            "?",
            log_level="INFO",
            quick_debug_ui=False,
            clear_result=False,
        )

    def _any_test_running(self) -> bool:
        for ctrl in self._controllers.values():
            if getattr(ctrl, "running", False):
                return True
        return self._gcode_running

    def halt_for_serial_disconnect(self) -> None:
        self._halt_all_tests()

    def shutdown(self) -> None:
        """窗口关闭或应用退出：停止全部定时器与后台测试，避免销毁后仍 startTimer。"""
        if self._shutdown:
            return
        self._shutdown = True
        self._halt_all_tests()
        production_test_dispatch.clear()
        worker = self._default_params_worker
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            # 工作线程每 20ms 检查中断；只留很短的收尾窗口，避免关闭界面卡 2 秒。
            worker.wait(300)
        if worker is None or not worker.isRunning():
            self._default_params_worker = None

    def _halt_all_tests(self) -> None:
        self._stop_poll()
        if self._fa_timer is not None:
            self._fa_timer.stop()
        self._stop_jog_move()
        if self._jog_press_timer is not None:
            self._jog_press_timer.stop()
        self._spindle_cooling.halt()
        self._complete_machine.halt()
        travel = self._controllers.get("travel")
        if travel is not None and travel.running:
            travel.stop()
        for name in self._controllers:
            ctrl = self._controllers[name]
            if getattr(ctrl, "running", False) and hasattr(ctrl, "stop"):
                ctrl.stop()
            elif getattr(ctrl, "running", False):
                ctrl.running = False
        if self._executor is not None:
            self._executor.clear()
        self._gcode_running = False
        if self._grating.is_open():
            self._grating.close()
        if self.soft_limit_xy_start_btn is not None:
            self.soft_limit_xy_start_btn.setEnabled(True)
        if self.soft_limit_xy_stop_btn is not None:
            self.soft_limit_xy_stop_btn.setEnabled(False)

    # ----- 整机 -----

    def _build_complete_machine_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._complete_machine.build(page), 1)

    # ----- 三轴控制台（从 auto_test3 三轴模组迁入） -----

    def _build_console_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        jog_box = QGroupBox("XYZ相对移动（支持长按连续移动）")
        jog_lay = QVBoxLayout(jog_box)
        self._jog_step_edits: dict[str, QLineEdit] = {}
        for axis in ("X", "Y", "Z"):
            row = QHBoxLayout()
            minus_edit = QLineEdit(page)
            minus_edit.setPlaceholderText(f"{axis} 步进")
            minus_edit.setMaximumWidth(80)
            plus_edit = QLineEdit(page)
            plus_edit.setPlaceholderText(f"{axis} 步进")
            plus_edit.setMaximumWidth(80)
            self._jog_step_edits[f"{axis}-"] = minus_edit
            self._jog_step_edits[f"{axis}+"] = plus_edit
            minus_btn = QPushButton(page, text=f"{axis}-", compact=True)
            plus_btn = QPushButton(page, text=f"{axis}+", compact=True)
            minus_btn.pressed.connect(lambda a=axis: self._jog_pressed(a, "-"))
            minus_btn.released.connect(self._jog_released)
            plus_btn.pressed.connect(lambda a=axis: self._jog_pressed(a, "+"))
            plus_btn.released.connect(self._jog_released)
            row.addWidget(minus_edit)
            row.addWidget(minus_btn)
            row.addStretch(1)
            row.addWidget(plus_edit)
            row.addWidget(plus_btn)
            jog_lay.addLayout(row)
        lay.addWidget(jog_box)

        abs_box = QGroupBox("XYZ绝对移动")
        abs_row = QHBoxLayout(abs_box)
        self.console_abs_x = QtStringVar()
        self.console_abs_y = QtStringVar()
        self.console_abs_z = QtStringVar()
        x_edit = QLineEdit(page, textvariable=self.console_abs_x, width=10)
        x_edit.setPlaceholderText("X的绝对坐标")
        y_edit = QLineEdit(page, textvariable=self.console_abs_y, width=10)
        y_edit.setPlaceholderText("Y的绝对坐标")
        z_edit = QLineEdit(page, textvariable=self.console_abs_z, width=10)
        z_edit.setPlaceholderText("Z的绝对坐标")
        abs_row.addWidget(x_edit)
        abs_row.addWidget(y_edit)
        abs_row.addWidget(z_edit)
        abs_row.addWidget(
            QPushButton(page, text="移动到该绝对坐标", command=self._console_absolute_move, compact=True)
        )
        lay.addWidget(abs_box)

        bottom = QHBoxLayout()
        bottom.addWidget(QLabel(page, text="给进"))
        self.console_feed = QComboBox(page)
        self.console_feed.addItems(["0.01mm", "0.1mm", "1mm", "5mm", "10mm", "50mm"])
        self.console_feed.setCurrentText("5mm")
        bottom.addWidget(self.console_feed)
        bottom.addWidget(QLabel(page, text="速率"))
        self.console_speed = QComboBox(page)
        self.console_speed.addItems(["10", "50", "100", "200", "500", "1000", "2000", "3000", "4000"])
        self.console_speed.setCurrentText("1000")
        bottom.addWidget(self.console_speed)
        bottom.addStretch(1)
        bottom.addWidget(
            QPushButton(page, text="XYZ三轴原点复归", command=lambda: self._send_simple("$H"), compact=True)
        )
        lay.addLayout(bottom)
        lay.addStretch(1)

        self._jog_press_timer = QTimer(self._timer_parent())
        self._jog_press_timer.setSingleShot(True)
        self._jog_press_timer.timeout.connect(self._start_long_press_jog)

    def _console_feed_mm(self) -> str:
        return self.console_feed.currentText().replace("mm", "")

    def _console_speed(self) -> str:
        return self.console_speed.currentText()

    def _jog_step_text(self, axis: str, direction: str) -> str:
        edit = self._jog_step_edits.get(f"{axis}{direction}")
        return edit.text().strip() if edit is not None else ""

    def _jog_pressed(self, axis: str, direction: str) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        self._jog_axis = axis
        self._jog_direction = direction
        self._jog_long_press = False
        if self._jog_press_timer is not None:
            self._jog_press_timer.start(300)

    def _jog_released(self) -> None:
        timer = self._jog_press_timer
        if timer is not None and timer.isActive():
            timer.stop()
            self._jog_single_step()
        elif self._jog_long_press:
            self._stop_jog_move()
        self._jog_axis = None
        self._jog_direction = None
        self._jog_long_press = False

    def _start_long_press_jog(self) -> None:
        if self._jog_axis is None or self._jog_direction is None:
            return
        self._jog_long_press = True
        self._start_jog_move(self._jog_axis, self._jog_direction)

    def _jog_single_step(self) -> None:
        axis, direction = self._jog_axis, self._jog_direction
        if not axis or not direction:
            return
        step = self._jog_step_text(axis, direction)
        if step:
            try:
                float(step)
            except ValueError:
                QMessageBox.warning(self.parent, "提示", "填写的值必须是数字")
                return
        else:
            step = self._console_feed_mm()
        sign = "" if direction == "+" else "-"
        cmd = f"$J=G21G91{axis}{sign}{step}F{self._console_speed()}"
        self._append_log(f"单步移动: {cmd}")
        self._send_simple(cmd)

    def _start_jog_move(self, axis: str, direction: str) -> None:
        sign = "" if direction == "+" else "-"
        pos = {
            "X": machstate.mpos_x,
            "Y": machstate.mpos_y,
            "Z": machstate.mpos_z,
        }[axis]
        if axis == "X":
            max_value = abs(pos) if direction == "+" else abs(-230 - pos)
        elif axis == "Y":
            max_value = abs(pos) if direction == "+" else abs(-200 - pos)
        else:
            max_value = abs(pos) if direction == "+" else abs(-100 - pos)
        cmd = f"$J=G21 G91 {axis}{sign}{max_value:g} F{self._console_speed()}"
        self._append_log(f"连续移动: {cmd}")
        self._send_simple(cmd)

    def _stop_jog_move(self) -> None:
        if not self._jog_long_press:
            return
        self._append_log("停止连续移动: 0x85")
        self.send_command_async(bytes([0x85]))

    def _console_absolute_move(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        try:
            x = float(self.console_abs_x.get())
            y = float(self.console_abs_y.get())
            z = float(self.console_abs_z.get())
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "请填写有效的XYZ绝对坐标")
            return
        cmd = f"G53 G90 G0 X{x:g} Y{y:g} Z{z:g} F{self._console_speed()}"
        self._append_log(f"绝对坐标移动: {cmd}")
        self._send_simple(cmd)

    # ----- 三模组 Gcode -----

    def _build_module_tab(self, page: QWidget) -> None:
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

        soft_row = QHBoxLayout()
        soft_row.addWidget(QLabel(page, text="XY软限位撞击："))
        self.soft_limit_xy_start_btn = QPushButton(
            page, text="开始XY软限位撞击", command=self._start_soft_limit_xy
        )
        self.soft_limit_xy_stop_btn = QPushButton(
            page, text="停止XY软限位撞击", command=self._stop_soft_limit_xy
        )
        self.soft_limit_xy_stop_btn.setEnabled(False)
        soft_row.addWidget(self.soft_limit_xy_start_btn)
        soft_row.addWidget(self.soft_limit_xy_stop_btn)
        soft_row.addStretch()
        lay.addLayout(soft_row)
        lay.addStretch()

    def _start_soft_limit_xy(self) -> None:
        ctrl = self._controllers.get("soft_limit_xy")
        if ctrl is None:
            return
        if ctrl.running:
            self._append_log("XY 软限位撞击测试正在进行中")
            return
        if not executor_is_connected(self._executor):
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        if self.soft_limit_xy_start_btn is not None:
            self.soft_limit_xy_start_btn.setEnabled(False)
        if self.soft_limit_xy_stop_btn is not None:
            self.soft_limit_xy_stop_btn.setEnabled(True)
        self._start_poll()
        ctrl.start()

    def _stop_soft_limit_xy(self) -> None:
        ctrl = self._controllers.get("soft_limit_xy")
        if ctrl is not None and ctrl.running:
            ctrl.stop()
        else:
            self._on_soft_limit_xy_finished()

    def _on_soft_limit_xy_finished(self) -> None:
        if self.soft_limit_xy_start_btn is not None:
            self.soft_limit_xy_start_btn.setEnabled(True)
        if self.soft_limit_xy_stop_btn is not None:
            self.soft_limit_xy_stop_btn.setEnabled(False)
        if not self._any_test_running():
            self._stop_poll()

    def _build_spindle_cooling_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._spindle_cooling.build(page), 1)

    def _build_auto_burn_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._auto_burn.build(page), 1)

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
        path, _ = QFileDialog.getOpenFileName(
            self.parent,
            "选择 G-code",
            "",
            "G-code (*.txt *.nc *.gcode *.tap);;All Files (*)",
        )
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
            if self._shutdown or self._executor is None or not self._gcode_running:
                return
            if not self._executor.waiting and not self._executor.queue:
                self._gcode_running = False
                self._append_log("G-code 运行完成")
                if not self._any_test_running():
                    self._stop_poll()
                return
            QTimer.singleShot(500, self._timer_parent(), _watch)

        QTimer.singleShot(500, self._timer_parent(), _watch)

    def _stop_gcode(self) -> None:
        self._gcode_running = False
        if self._executor is not None:
            self._executor.clear()
            self._client.send_text("0x85")
            self._client.send_text("$X")
        self._append_log("G-code 已停止")

    # ----- 行程摸底 -----

    def _build_travel_tab(self, page: QWidget) -> None:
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

    # ----- 限位触发 -----

    def _build_limit_trigger_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        self.limit_tip = QLabel(page, text="")
        self.limit_tip.setWordWrap(True)
        lay.addWidget(self.limit_tip)
        row = QHBoxLayout()
        row.addWidget(QLabel(page, text="参与测试的轴："))
        self.limit_checks: dict[str, QCheckBox] = {}
        for axis in ("X", "Y", "Z"):
            cb = QCheckBox(page, text=axis)
            cb.setChecked(True)
            cb.stateChanged.connect(self._update_limit_tip)
            self.limit_checks[axis] = cb
            row.addWidget(cb)
        row.addWidget(QLabel(page, text="每侧次数："))
        self.limit_repeat_var = QtStringVar(value="100")
        repeat_edit = QLineEdit(page, textvariable=self.limit_repeat_var, width=6)
        repeat_edit.textChanged.connect(self._update_limit_tip)
        row.addWidget(repeat_edit)
        row.addStretch()
        lay.addLayout(row)
        btn_row = QHBoxLayout()
        self.limit_start_btn = QPushButton(
            page, text="开始限位触发测试", command=self._start_limit_trigger
        )
        self.limit_stop_btn = QPushButton(
            page, text="停止", command=self._stop_limit_trigger
        )
        self.limit_stop_btn.setEnabled(False)
        btn_row.addWidget(self.limit_start_btn)
        btn_row.addWidget(self.limit_stop_btn)
        btn_row.addStretch()
        lay.addLayout(btn_row)
        lay.addStretch()
        self._update_limit_tip()

    def _selected_limit_axes(self) -> list[str]:
        return [a for a, cb in self.limit_checks.items() if cb.isChecked()]

    def _update_limit_tip(self, *_args) -> None:
        axes = self._selected_limit_axes()
        if not axes:
            self.limit_tip.setText("请至少勾选一根轴。")
            return
        repeat = self._parse_repeat(self.limit_repeat_var)
        if repeat is None:
            self.limit_tip.setText("每侧次数须为不小于 1 的整数。")
            return
        tol = LimitTriggerRepeatController.TOLERANCE_MM
        self.limit_tip.setText(
            f"回零后以 F50 触发 {'/'.join(axes)} 两侧限位；"
            f"每侧 {repeat} 次；同侧坐标极差 ≤ {tol:.2f} mm 判定 OK。"
        )

    def _start_limit_trigger(self) -> None:
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        axes = self._selected_limit_axes()
        repeat = self._parse_repeat(self.limit_repeat_var)
        if not axes or repeat is None:
            QMessageBox.warning(self.parent, "提示", "请检查轴选择与每侧次数")
            return
        self.limit_start_btn.setEnabled(False)
        self.limit_stop_btn.setEnabled(True)
        self._start_poll()
        self._controllers["limit_trigger"].start(axes=axes, repeat_count=repeat)

    def _stop_limit_trigger(self) -> None:
        self._controllers["limit_trigger"].stop()
        self.limit_start_btn.setEnabled(True)
        self.limit_stop_btn.setEnabled(False)
        if not self._any_test_running():
            self._stop_poll()

    def _on_limit_trigger_finished(self, result: dict) -> None:
        self.limit_start_btn.setEnabled(True)
        self.limit_stop_btn.setEnabled(False)
        self._append_log(f"限位触发结果: {result.get('result')}")
        if not self._any_test_running():
            self._stop_poll()

    # ----- 光栅尺 -----

    def _build_grating_tab(self, page: QWidget) -> None:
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
        self.grating_x_label = QLabel(page, text="X: ---")
        self.grating_y_label = QLabel(page, text="Y: ---")
        self.grating_z_label = QLabel(page, text="Z: ---")
        lay.addWidget(self.grating_status)
        lay.addWidget(self.grating_x_label)
        lay.addWidget(self.grating_y_label)
        lay.addWidget(self.grating_z_label)
        read_row = QHBoxLayout()
        read_row.addWidget(QPushButton(page, text="读取XYZ", command=self._read_grating_xyz, compact=True))
        for axis in "XYZ":
            read_row.addWidget(
                QPushButton(page, text=f"{axis}清零", command=lambda a=axis: self._zero_grating(a), compact=True)
            )
        read_row.addWidget(
            QPushButton(page, text="全部清零", command=self._zero_grating_all, compact=True)
        )
        read_row.addStretch()
        lay.addLayout(read_row)
        self.grating_log = QPlainTextEdit(page)
        self.grating_log.setReadOnly(True)
        self.grating_log.setMaximumBlockCount(200)
        lay.addWidget(self.grating_log, 1)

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
            self._grating_log(f"已打开串口 {port}")
        except RuntimeError as exc:
            QMessageBox.warning(self.parent, "提示", str(exc))

    def _grating_log(self, message: str) -> None:
        if hasattr(self, "grating_log"):
            self.grating_log.appendPlainText(message)

    def _close_grating(self) -> None:
        self._grating.close()
        self.grating_status.setText("未连接")
        self.grating_x_label.setText("X: ---")
        self.grating_y_label.setText("Y: ---")
        self.grating_z_label.setText("Z: ---")
        self._grating_log("光栅尺已关闭")

    def _read_grating_xyz(self) -> None:
        try:
            tx, rx, x, y, z = self._grating.read_xyz()
            self.grating_x_label.setText(f"X: {x:.4f} mm")
            self.grating_y_label.setText(f"Y: {y:.4f} mm")
            self.grating_z_label.setText(f"Z: {z:.4f} mm")
            self.grating_status.setText("读取成功")
            self._grating_log(f"TX={tx.hex()} RX={rx.hex()} X={x:.4f} Y={y:.4f} Z={z:.4f}")
        except Exception as exc:
            QMessageBox.warning(self.parent, "提示", str(exc))

    def _zero_grating(self, axis: str) -> None:
        try:
            frame = self._grating.zero_axis(axis)
            self._grating_log(f"{axis} 已清零 TX={frame.hex()}")
            self._append_log(f"光栅 {axis} 已清零")
        except Exception as exc:
            QMessageBox.warning(self.parent, "提示", str(exc))

    def _zero_grating_all(self) -> None:
        for axis in "XYZ":
            try:
                frame = self._grating.zero_axis(axis)
                self._grating_log(f"{axis} 全部清零 TX={frame.hex()}")
            except Exception as exc:
                QMessageBox.warning(self.parent, "提示", str(exc))
                return
        self._append_log("光栅 XYZ 已全部清零")

    # ----- 精度 / 回程 / 回零 -----

    def _build_precision_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        hint = QLabel(
            page,
            text=(
                "G53 单轴行程：X/Y 表头 0～200（步距 25）；Z 表头 0～100。"
                "5 个来回共 10 行；结束后下方显示负向/正向各四项统计（mm）。"
                "请先在「光栅尺」页打开串口。"
            ),
        )
        hint.setWordWrap(True)
        lay.addWidget(hint)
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
        ctrl_row.addWidget(QPushButton(page, text="G53重复精度", command=self._start_xabs, compact=True))
        ctrl_row.addWidget(QPushButton(page, text="回程间隙", command=self._start_backlash, compact=True))
        ctrl_row.addStretch()
        lay.addLayout(ctrl_row)
        self.precision_table = QTableWidget(page)
        lay.addWidget(self.precision_table, 1)
        stat_row = QHBoxLayout()
        minus_col = QVBoxLayout()
        plus_col = QVBoxLayout()
        self._x_abs_stat_labels = []
        for spec in XAbsG53RepeatController.STAT_SUMMARY_SPECS:
            dk, _mk, dcn, mcn = spec
            lab = QLabel(page, text=f"{dcn} {mcn}（mm）：—")
            self._x_abs_stat_labels.append(lab)
            if dk == "minus":
                minus_col.addWidget(lab)
            else:
                plus_col.addWidget(lab)
        stat_row.addLayout(minus_col, 1)
        stat_row.addLayout(plus_col, 1)
        lay.addLayout(stat_row)
        self._reset_xabs_stat_labels()

        homing_hint = QLabel(
            page,
            text="回零精度：在下方表格点击按钮，对单刻度执行 $HX/$HY/$HZ 回零并读光栅。",
        )
        homing_hint.setWordWrap(True)
        lay.addWidget(homing_hint)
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

    def _axis_feed(self) -> tuple[str, float]:
        return self.precision_axis.currentText(), float(self.precision_feed.currentText())

    def _start_xabs(self) -> None:
        if not self._grating.is_open():
            QMessageBox.warning(self.parent, "提示", "请先打开光栅尺串口")
            return
        axis, feed = self._axis_feed()
        self._reset_xabs_stat_labels()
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

    def _reset_xabs_stat_labels(self) -> None:
        for lab, spec in zip(
            self._x_abs_stat_labels, XAbsG53RepeatController.STAT_SUMMARY_SPECS, strict=True
        ):
            _dk, _mk, dcn, mcn = spec
            lab.setText(f"{dcn} {mcn}（mm）：—")

    def _on_xabs_finished(self, axis, full, stats) -> None:
        nrows = min(len(full), XAbsG53RepeatController.TOTAL_ROWS)
        for r in range(nrows):
            row = full[r]
            ncols = min(len(row), self.precision_table.columnCount())
            for c in range(ncols):
                v = row[c]
                txt = "" if v is None else f"{float(v):.4f}"
                item = self.precision_table.item(r, c)
                if item is None:
                    item = QTableWidgetItem(txt)
                    self.precision_table.setItem(r, c, item)
                else:
                    item.setText(txt)
        for lab, spec in zip(
            self._x_abs_stat_labels, XAbsG53RepeatController.STAT_SUMMARY_SPECS, strict=True
        ):
            dk, mk, dcn, mcn = spec
            block = stats.get(dk) or {}
            v = block.get(mk)
            lab.setText(
                f"{dcn} {mcn}（mm）：{XAbsG53RepeatController.format_stat_mm(v)}"
            )
        self._append_log(f"{axis} G53重复精度完成: {stats}")
        if not self._any_test_running():
            self._stop_poll()

    def _on_backlash_finished(self, axis, full, _stats) -> None:
        nrows = min(len(full), BacklashGapController.TOTAL_ROWS)
        for r in range(nrows):
            row = full[r]
            ncols = min(len(row), self.precision_table.columnCount())
            for c in range(ncols):
                v = row[c]
                txt = "" if v is None else f"{float(v):.4f}"
                item = self.precision_table.item(r, c)
                if item is None:
                    self.precision_table.setItem(r, c, QTableWidgetItem(txt))
                else:
                    item.setText(txt)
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

    def _build_tool_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(self._tool_library.build(page), 1)

    # ----- Z 探针 -----

    def _build_z_probe_tab(self, page: QWidget) -> None:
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
        row.addWidget(QPushButton(page, text="探针上移(M115)", command=lambda: self._send_simple("M115"), compact=True))
        row.addWidget(QPushButton(page, text="探针下移(M116)", command=lambda: self._send_simple("M116"), compact=True))
        row.addWidget(QPushButton(page, text="开始往复测试", command=self._start_z_probe, compact=True))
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

    def _build_fourth_axis_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(QLabel(page, text="第四轴功能检测"), alignment=Qt.AlignmentFlag.AlignCenter)
        for text in (
            "1. 转速≥20RPM（5-20RPM无极调速）。",
            "2. 扭矩≥8N·m（峰值12N·m）。",
            "3. 最大夹持10kg，转速误差≤+5%。",
            "4. 旋转精度≤±0.008°；5. 轴跳动千分表测量。",
            "6. 接口接入识别≤1秒；7. 故障联动暂停识别准确。",
        ):
            tip = QLabel(page, text=text)
            tip.setWordWrap(True)
            lay.addWidget(tip)
        speed_tip = QLabel(
            page,
            text="测试提示：A轴最大速度 $113=10000，加速度 $123=850，$103=720",
        )
        speed_tip.setWordWrap(True)
        speed_tip.setStyleSheet("color: red;")
        lay.addWidget(speed_tip)

        angle_row = QHBoxLayout()
        angle_row.addWidget(QLabel(page, text="旋转角度 A"))
        self.fa_angle_var = QtStringVar(value="360")
        fa_edit = QLineEdit(page, textvariable=self.fa_angle_var, width=20)
        fa_edit.setPlaceholderText("360 或 360*2")
        angle_row.addWidget(fa_edit)
        lay.addLayout(angle_row)

        speed_row = QHBoxLayout()
        self.fa_degree_radio = QRadioButton(page, text="角度/min")
        self.fa_rpm_radio = QRadioButton(page, text="rpm(转/min)")
        self.fa_degree_radio.setChecked(True)
        speed_group = QButtonGroup(page)
        speed_group.addButton(self.fa_degree_radio)
        speed_group.addButton(self.fa_rpm_radio)
        self.fa_degree_speed_var = QtStringVar(value="3600")
        self.fa_rpm_speed_var = QtStringVar(value="20")
        speed_row.addWidget(self.fa_degree_radio)
        speed_row.addWidget(QLineEdit(page, textvariable=self.fa_degree_speed_var, width=10))
        speed_row.addWidget(self.fa_rpm_radio)
        speed_row.addWidget(QLineEdit(page, textvariable=self.fa_rpm_speed_var, width=10))
        lay.addLayout(speed_row)

        run_row = QHBoxLayout()
        run_row.addWidget(QPushButton(page, text="按所选速度旋转A轴", command=self._rotate_fourth_axis, compact=True))
        run_row.addWidget(QPushButton(page, text="A轴值回零", command=lambda: self._send_simple("$HA"), compact=True))
        self.fa_elapsed = QLabel(page, text="用时：--")
        self.fa_actual_speed = QLabel(page, text="实际速度：--")
        run_row.addWidget(self.fa_elapsed)
        run_row.addWidget(self.fa_actual_speed)
        run_row.addStretch()
        lay.addLayout(run_row)
        lay.addStretch()

        self._fa_timer = QTimer(self._timer_parent())
        self._fa_timer.setInterval(100)
        self._fa_timer.timeout.connect(self._check_fourth_axis_done)
        self._fa_rotate_start_angle: float | None = None
        self._fa_rotate_finish_angle: float | None = None
        self._fa_rotate_set_speed: float | None = None
        self._fa_rotate_start_time: float | None = None

    def _parse_multiply_number(self, text: str) -> float:
        parts = [part.strip() for part in text.strip().split("*")]
        if not parts or any(part == "" for part in parts):
            raise ValueError("empty")
        result = 1.0
        for part in parts:
            result *= float(part)
        return result

    def _rotate_fourth_axis(self) -> None:
        if self._shutdown or not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        try:
            angle = self._parse_multiply_number(self.fa_angle_var.get())
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "请填写有效旋转角度，例如 360 或 360*2")
            return
        try:
            if self.fa_rpm_radio.isChecked():
                rpm = float(self.fa_rpm_speed_var.get())
                speed_deg_min = rpm * 360.0
            else:
                speed_deg_min = float(self.fa_degree_speed_var.get())
        except ValueError:
            QMessageBox.warning(self.parent, "提示", "请填写有效转速")
            return
        self._fa_rotate_start_angle = machstate.mpos_a
        self._fa_rotate_finish_angle = self._fa_rotate_start_angle + angle
        self._fa_rotate_set_speed = speed_deg_min
        self._fa_rotate_start_time = time.monotonic()
        self.fa_elapsed.setText("用时：计时中...")
        self.fa_actual_speed.setText("实际速度：--")
        self._fa_timer.start()
        self._start_poll()
        self._send_simple(f"G91 G1 A{angle:g} F{speed_deg_min:g}")

    def _check_fourth_axis_done(self) -> None:
        if self._shutdown:
            if self._fa_timer is not None:
                self._fa_timer.stop()
            return
        if self._fa_rotate_finish_angle is None or self._fa_rotate_start_time is None:
            self._fa_timer.stop()
            return
        elapsed = time.monotonic() - self._fa_rotate_start_time
        self.fa_elapsed.setText(f"用时：{elapsed:.2f}s")
        if abs(machstate.mpos_a - self._fa_rotate_finish_angle) <= 0.001:
            self._fa_timer.stop()
            self.fa_elapsed.setText(f"用时：{elapsed:.2f}s")
            if (
                elapsed > 0
                and self._fa_rotate_start_angle is not None
                and self._fa_rotate_set_speed
            ):
                actual_angle = abs(self._fa_rotate_finish_angle - self._fa_rotate_start_angle)
                actual_deg_min = actual_angle / elapsed * 60.0
                actual_rpm = actual_deg_min / 360.0
                speed_error = actual_deg_min - self._fa_rotate_set_speed
                speed_error_rate = speed_error / self._fa_rotate_set_speed * 100.0
                self.fa_actual_speed.setText(
                    f"实际速度：{actual_deg_min:.2f}°/min ({actual_rpm:.3f} rpm)，"
                    f"误差：{speed_error:+.2f}°/min ({speed_error_rate:+.2f}%)"
                )
            self._fa_rotate_start_angle = None
            self._fa_rotate_finish_angle = None
            self._fa_rotate_set_speed = None
            self._fa_rotate_start_time = None
            if not self._any_test_running():
                self._stop_poll()

    # ----- 电动虎钳 -----

    def _build_electric_vise_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(QLabel(page, text="电动虎钳功能检测"), alignment=Qt.AlignmentFlag.AlignCenter)
        for text in (
            "1. 夹持能力测试：适配铝合金、不锈钢、黄铜等金属材质，最大夹持力≥5KN。"
            "采用压力计测量，每次夹持力差异不超过30%。",
            "2. 堵转保护：一直长按到达限位，看是否存在堵转保护，要求有堵转保护。",
            "3. 接口接入识别≤1秒：信号线接上后，确认是否可以正常接通并识别状态。",
        ):
            tip = QLabel(page, text=text)
            tip.setWordWrap(True)
            lay.addWidget(tip)
        row = QHBoxLayout()
        loosen = QPushButton(page, text="松开", compact=True)
        clamp = QPushButton(page, text="夹紧", compact=True)
        stop = QPushButton(page, text="停止", compact=True)
        loosen.pressed.connect(lambda: self._send_simple("M241"))
        loosen.released.connect(lambda: self._send_simple("M243"))
        clamp.pressed.connect(lambda: self._send_simple("M242"))
        clamp.released.connect(lambda: self._send_simple("M243"))
        stop.clicked.connect(lambda: self._send_simple("M243"))
        row.addWidget(loosen)
        row.addWidget(clamp)
        row.addWidget(stop)
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()

    # ----- 分中 -----

    def _build_centering_tab(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            QLabel(
                page,
                text="重复分中极差标准判定小于 0.005mm；填写工件宽高须接近实际尺寸。",
            )
        )
        pre = QLabel(
            page,
            text="前置：探针下移后移动到物体正上方，再填写长宽并开始分中。",
        )
        pre.setStyleSheet("color: red;")
        pre.setWordWrap(True)
        lay.addWidget(pre)
        probe_row = QHBoxLayout()
        probe_row.addWidget(QPushButton(page, text="探针下移(M116)", command=lambda: self._send_simple("M116"), compact=True))
        probe_row.addWidget(QPushButton(page, text="探针上移(M115)", command=lambda: self._send_simple("M115"), compact=True))
        probe_row.addStretch()
        lay.addLayout(probe_row)
        row = QHBoxLayout()
        self.center_w_var = QtStringVar(value="50")
        self.center_h_var = QtStringVar(value="50")
        self.center_repeat_var = QtStringVar(value="5")
        row.addWidget(QLabel(page, text="宽"))
        row.addWidget(QLineEdit(page, textvariable=self.center_w_var, width=6))
        row.addWidget(QLabel(page, text="高"))
        row.addWidget(QLineEdit(page, textvariable=self.center_h_var, width=6))
        row.addWidget(QLabel(page, text="分中次数"))
        row.addWidget(QLineEdit(page, textvariable=self.center_repeat_var, width=4))
        row.addWidget(QPushButton(page, text="开始分中", command=self._start_centering, compact=True))
        row.addStretch()
        lay.addLayout(row)
        self.centering_summary = QPlainTextEdit(page)
        self.centering_summary.setReadOnly(True)
        self.centering_summary.setMaximumBlockCount(100)
        lay.addWidget(self.centering_summary, 1)

    def _on_centering_finished(self, result: dict) -> None:
        faces = result.get("faces") or {}
        face_names = {"z": "上", "xl": "左", "xr": "右", "yu": "前", "yd": "后"}
        lines = [f"分中总判定：{result.get('result', '—')}", "—— 各面慢探极差 ——"]
        for key, label in face_names.items():
            info = faces.get(key) or {}
            rng = info.get("range_error")
            verdict = info.get("result", "—")
            if rng is None:
                lines.append(f"{label}面：无数据 ({verdict})")
            else:
                lines.append(f"{label}面 极差={rng:.4f}mm ({verdict})")
        text = "\n".join(lines)
        self.centering_summary.setPlainText(text)
        self._append_log(text)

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

    def _build_maintenance_tab(self, page: QWidget) -> None:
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
        self._default_params_worker.progress.connect(
            lambda msg: self.parent.run_on_ui(self._append_log, msg)
        )
        self._default_params_worker.finished.connect(
            lambda _ok, msg: self.parent.run_on_ui(self._append_log, msg)
        )
        self._default_params_worker.start()
