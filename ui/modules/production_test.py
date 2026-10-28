"""生产测试入口：装配整机/三轴/刀库等产测子页，并转发串口回包给各状态机。

挂载：主窗口顶层「生产测试」。上半是子标签（首次点开才建控件），下半是共用结果日志。

子页文件：
- 固件版本在主窗口顶层页签（``production_test_firmware_version``），不在整机子页里
- 整机 ``production_test_complete_machine``
- 三轴 ``production_test_xyz``
- 刀库 ``production_test_tool_library``
- Z 探针 ``production_test_z_probe``（含仅 Z 轴分中误差）
- 第四轴 / 虎钳 / 散热 / 烧录 对应 ``production_test_*.py``
- 「芯片类型」一览挂在主窗口顶层（``AutoBurnPanel.build_chip_type_page``），不在产测子页内

运动不靠「发完即成功」：``SerialCommandClient`` → ``CommandExecutor`` 按
``machstate.idle_status``（Ready/Moving/Homing/ATC）再发下一条；
``dispatch.ProductionTestDispatch`` 把 ``[PROBE:]``、``toolData`` 分给
``controllers.py``。约 100ms 轮询 ``?``。三轴精度要先开光栅尺串口。
断开时 ``halt_for_serial_disconnect`` 停所有控制器。
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from common.executor import CommandExecutor
from common.port import SerialCommandClient
from controllers import format_z_centering_report_lines
from dispatch import production_test_dispatch
from ui.qt_style import PAD_PAGE, apply_compact_layout, make_scroll_text
from ui.qt_widget_shims import QPushButton


class ProductionTestModule:
    """生产测试主模块：顶层页对齐独立产测（整机/三轴/刀库/第四轴等）。"""

    _POLL_MS = 100

    def __init__(self, parent, notebook, send_command_async, is_connected, log) -> None:
        """初始化生产测试模块的依赖、子面板和控制器容器。"""
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.result_text = None
        self._client: SerialCommandClient | None = None
        self._executor: CommandExecutor | None = None
        self._poll_timer: QTimer | None = None
        self._grating = None
        self._gcode_running = False
        self._controllers: dict = {}
        self._xyz = None
        self._tool_library = None
        self._complete_machine = None
        self._firmware_version = None
        self._auto_burn = None
        self._spindle_cooling = None
        self._z_probe = None
        self._fourth_axis = None
        self._electric_vise = None
        self._root_tab: QWidget | None = None
        self._shutdown = False
        self._sub_tab_builders: dict[int, Callable[[QWidget], None]] = {}
        self._poll_rx_held = False

    @property
    def soft_limit_xy_start_btn(self) -> QPushButton | None:
        """转发三轴页软限位 XY 开始按钮。"""
        return None if self._xyz is None else self._xyz.soft_limit_xy_start_btn

    @property
    def soft_limit_xy_stop_btn(self) -> QPushButton | None:
        """转发三轴页软限位 XY 停止按钮。"""
        return None if self._xyz is None else self._xyz.soft_limit_xy_stop_btn

    @property
    def travel_start_btn(self) -> QPushButton | None:
        """转发三轴页行程摸底开始按钮。"""
        return None if self._xyz is None else self._xyz.travel_start_btn

    @property
    def travel_stop_btn(self) -> QPushButton | None:
        """转发三轴页行程摸底停止按钮。"""
        return None if self._xyz is None else self._xyz.travel_stop_btn

    def _ensure_auto_burn(self):
        """芯片类型页与自动烧录子页共用同一烧录面板。"""
        if self._auto_burn is None:
            from ui.modules.production_test_auto_burn import AutoBurnPanel

            self._auto_burn = AutoBurnPanel(self)
        return self._auto_burn

    def _ensure_panels(self) -> None:
        """首次用到时再导入并实例化各产测子面板。"""
        if self._xyz is not None:
            return
        from ui.modules.production_test_complete_machine import CompleteMachinePanel
        from ui.modules.production_test_electric_vise import ElectricVisePanel
        from ui.modules.production_test_fourth_axis import FourthAxisPanel
        from ui.modules.production_test_spindle_cooling import SpindleCoolingPanel
        from ui.modules.production_test_tool_library import ToolLibraryPanel
        from ui.modules.production_test_xyz import XYZAxisPanel
        from ui.modules.production_test_z_probe import ZProbePanel

        self._xyz = XYZAxisPanel(self)
        self._tool_library = ToolLibraryPanel(self)
        self._complete_machine = CompleteMachinePanel(self)
        self._spindle_cooling = SpindleCoolingPanel(self)
        self._z_probe = ZProbePanel(self)
        self._fourth_axis = FourthAxisPanel(self)
        self._electric_vise = ElectricVisePanel(self)

    def create_tab(self) -> None:
        """创建生产测试顶层页及各子标签占位。"""
        tab = QWidget(self.notebook)
        self._root_tab = tab
        self.notebook.addTab(tab, "生产测试")
        root = QVBoxLayout(tab)
        apply_compact_layout(
            root, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=4
        )
        tools = QHBoxLayout()
        tools.setSpacing(6)
        for label, opener in (
            ("SN绑定", self._open_sn_binding),
            ("SN绑定查询", self._open_sn_search),
            ("填写测试结果", self._open_submit_result),
        ):
            btn = QPushButton(tab, text=label, compact=True)
            btn.clicked.connect(opener)
            tools.addWidget(btn)
        tools.addStretch(1)
        root.addLayout(tools)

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
            ("三轴", self._build_xyz_tab),
            ("刀库", self._build_tool_tab),
            ("Z轴探针", self._build_z_probe_tab),
            ("第四轴", self._build_fourth_axis_tab),
            ("电动虎钳", self._build_electric_vise_tab),
            ("主轴散热", self._build_spindle_cooling_tab),
            ("自动烧录", self._build_auto_burn_tab),
        ):
            placeholder = QWidget()
            idx = self._sub_tabs.addTab(placeholder, title)
            self._sub_tab_builders[idx] = builder

        self._sub_tabs.currentChanged.connect(self._ensure_sub_tab_built)
        self.attach_firmware_version_tab()
        self.parent.schedule_ui(0, self._finish_production_init)

    def attach_firmware_version_tab(self) -> None:
        """在主窗口顶层、生产测试页后面挂独立的固件版本页。"""
        if self._firmware_version is not None:
            return
        from ui.modules.production_test_firmware_version import FirmwareVersionPanel

        self._firmware_version = FirmwareVersionPanel(self)
        page = self._firmware_version.build(self.notebook)
        prod_idx = -1
        for i in range(self.notebook.count()):
            if self.notebook.tabText(i) == "生产测试":
                prod_idx = i
                break
        if prod_idx >= 0:
            self.notebook.insertTab(prod_idx + 1, page, "固件版本")
        else:
            self.notebook.addTab(page, "固件版本")

    def _open_sn_binding(self) -> None:
        """打开整机/部件 SN 绑定窗口。"""
        from ui.modules.lab_records import SnBindingDialog

        SnBindingDialog(self.parent).exec()

    def _open_sn_search(self) -> None:
        """打开 SN 绑定查询窗口。"""
        from ui.modules.lab_records import SnBindingSearchDialog

        SnBindingSearchDialog(self.parent).exec()

    def _open_submit_result(self) -> None:
        """打开测试结果提交窗口。"""
        from ui.modules.lab_records import SubmitResultDialog

        SubmitResultDialog(self.parent).exec()

    def _finish_production_init(self) -> None:
        """补齐执行器、分发注册并构建当前子页。"""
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

    def _append_log(self, message: str) -> None:
        """把日志追加到结果区，非 UI 线程则切回主线程。"""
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
        """创建串口执行器并装配各产测控制器。"""
        from controllers import (
            BacklashGapController,
            CenteringController,
            DrawbarSpindleCycleController,
            HomingAccuracyController,
            RFIDEraseController,
            RFIDReadTestController,
            RFIDWriteReadTestController,
            SpindleProbeCalibrationController,
            ToolChangeRFIDTestController,
            ToolProbeTestController,
            TravelSurveyController,
            XAbsG53RepeatController,
            ZCenteringRepeatController,
            ZProbeOffsetController,
            ZProbeStressTestController,
            set_grating_scale_reader,
        )
        from grating import GratingScaleDevice
        from limit_trigger_repeat import LimitTriggerRepeatController
        from soft_limit_xy import SoftLimitXYHitController

        self._ensure_panels()
        if self._grating is None:
            self._grating = GratingScaleDevice()
        self._client = SerialCommandClient(
            self.send_command_async,
            on_exchange=lambda cmd: self._append_log(f"发送: {cmd}"),
        )
        self._executor = CommandExecutor(self._client)
        sync = getattr(self.parent, "_sync_auto_unlock_executors", None)
        if callable(sync):
            sync()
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
        self._controllers["tool_change"] = ToolChangeRFIDTestController(self._executor)
        self._controllers["z_probe"] = ZProbeStressTestController(self._executor)
        self._controllers["z_centering"] = ZCenteringRepeatController(self._executor)
        self._controllers["centering"] = CenteringController(self._executor)
        self._controllers["spindle_cal"] = SpindleProbeCalibrationController(self._executor)
        self._controllers["z_probe_offset"] = ZProbeOffsetController(self._executor)
        self._controllers["drawbar"] = DrawbarSpindleCycleController(self._executor)
        self._controllers["soft_limit_xy"] = SoftLimitXYHitController(self._executor)
        timer_parent = self._timer_parent()
        for ctrl in self._controllers.values():
            ctrl.setParent(timer_parent)
            if hasattr(ctrl, "progress"):
                ctrl.progress.connect(self._append_log)

        self._controllers["travel"].finished.connect(self._xyz.on_travel_finished)
        self._controllers["limit_trigger"].finished.connect(
            self._xyz.on_limit_trigger_finished
        )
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
        self._controllers["tool_change"].finished.connect(
            lambda r: self._append_log(f"装取刀RFID完成: {r}")
        )
        self._controllers["centering"].finished.connect(self._on_centering_finished)
        self._controllers["centering"].z_stats_changed.connect(self._on_centering_z_stats)
        self._controllers["z_centering"].finished.connect(self._on_z_centering_finished)
        self._controllers["z_centering"].progress.connect(self._on_z_centering_progress)
        self._controllers["z_centering"].stats_changed.connect(self._on_z_centering_stats)
        self._controllers["spindle_cal"].finished.connect(self._on_spindle_cal_finished)
        self._controllers["z_probe_offset"].finished.connect(self._on_z_probe_offset_finished)
        self._controllers["drawbar"].finished.connect(self._xyz.on_drawbar_finished)
        self._controllers["xabs"].finished.connect(self._xyz.on_xabs_finished)
        self._controllers["probe"].finished.connect(self._tool_library.on_probe_finished)
        self._controllers["rfid_wr"].finished.connect(self._tool_library.on_rfid_wr_finished)
        self._controllers["tool_change"].finished.connect(self._tool_library.on_tool_change_finished)
        self._controllers["backlash"].finished.connect(self._xyz.on_backlash_finished)
        self._controllers["homing"].cell_measured.connect(self._xyz.on_homing_cell)
        self._controllers["xabs"].cell_measured.connect(self._xyz.fill_precision_cell)
        self._controllers["backlash"].cell_measured.connect(self._xyz.fill_backlash_cell)
        self._controllers["soft_limit_xy"].finished.connect(
            self._xyz.on_soft_limit_xy_finished
        )

    def _register_dispatch_handlers(self) -> None:
        """把探针与 RFID 回包分发给对应控制器。"""
        production_test_dispatch.clear()
        production_test_dispatch.register_probe_z(
            self._controllers["probe"].on_probe_result
        )
        production_test_dispatch.register_probe_xyz(
            self._controllers["centering"].on_probe
        )
        production_test_dispatch.register_probe_xyz(
            self._controllers["spindle_cal"].on_probe
        )
        production_test_dispatch.register_probe_xyz(
            self._controllers["z_centering"].on_probe
        )
        production_test_dispatch.register_probe_xyz(
            self._controllers["z_probe"].on_probe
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
        """测试运行、固件版本回包、或 $$ 机器参数注入时需要处理串口数据。"""
        if self._shutdown or not rx:
            return False
        fw = self._firmware_version
        if fw is not None and fw.needs_rx():
            return True
        if b"REPORT_SN_HWVERSION" in rx:
            return True
        soft = self._controllers.get("soft_limit_xy")
        if soft is not None and getattr(soft, "running", False) and b"$" in rx:
            return True
        zoff = self._controllers.get("z_probe_offset")
        if zoff is not None and getattr(zoff, "running", False) and b"$" in rx:
            return True
        if not self._any_test_running():
            return False
        if b"[PROBE:" in rx or b"toolData" in rx or b"tooldata" in rx.lower():
            return True
        return b"\xfe\xfe" in rx.lower()

    def handle_serial_rx(self, rx: bytes) -> None:
        """把串口回包转给固件版本页、分发器和运行中的控制器。"""
        if self._shutdown or not rx:
            return
        fw = self._firmware_version
        if fw is not None:
            fw.handle_rx(rx)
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
        zoff = self._controllers.get("z_probe_offset")
        if zoff is not None and getattr(zoff, "running", False):
            zoff.on_response(rx.decode("utf-8", errors="ignore"))

    def _inject_machine_params_from_rx(self, rx: bytes, soft) -> None:
        """从回包解析 $$ 参数并注入软限位控制器。"""
        text = rx.decode("utf-8", errors="ignore")
        matches = re.findall(r"\$(\d+)=([^\s\r\n'$]+)", text)
        if not matches:
            return
        values = {int(param): value.strip() for param, value in matches}
        soft.on_machine_params(values)

    def _timer_parent(self) -> QWidget:
        """返回定时器应挂靠的存活控件。"""
        return self._root_tab or self.parent

    def _start_poll(self) -> None:
        """启动状态轮询并占用串口接收兴趣。"""
        if self._shutdown:
            return
        parent = self._timer_parent()
        if self._poll_timer is None:
            timer = QTimer(parent)
            timer.setInterval(self._POLL_MS)
            timer.timeout.connect(self._poll_status)
            self._poll_timer = timer
        if self._client is not None:
            self._client.ui_context = None
        if not self._poll_rx_held:
            acquire = getattr(self.parent, "acquire_rx_interest", None)
            if callable(acquire):
                acquire()
                self._poll_rx_held = True
        self._poll_timer.start()
        self._poll_status()

    def _stop_poll(self) -> None:
        """停止状态轮询并释放串口接收兴趣。"""
        if self._poll_timer is not None:
            self._poll_timer.stop()
        if self._client is not None:
            self._client.ui_context = None
        if self._poll_rx_held:
            release = getattr(self.parent, "release_rx_interest", None)
            if callable(release):
                release()
            self._poll_rx_held = False

    def _poll_status(self) -> None:
        """定时发送 ? 查询机床状态。"""
        if self._shutdown or not self._any_test_running():
            self._stop_poll()
            return
        self.send_command_async(
            "?",
            log_level="INFO",
            quick_debug_ui=False,
            clear_result=False,
        )

    def _any_test_running(self) -> bool:
        """判断是否有控制器或 G-code 仍在运行。"""
        for ctrl in self._controllers.values():
            if getattr(ctrl, "running", False):
                return True
        return self._gcode_running

    def halt_for_serial_disconnect(self) -> None:
        """串口断开时停止全部产测。"""
        self._halt_all_tests()

    def shutdown(self) -> None:
        """窗口关闭或应用退出：停止全部定时器与后台测试，避免销毁后仍 startTimer。"""
        if self._shutdown:
            return
        self._shutdown = True
        self._halt_all_tests()
        production_test_dispatch.clear()

    def _halt_all_tests(self) -> None:
        """停止轮询、子页与全部控制器。"""
        self._stop_poll()
        for panel in (
            self._xyz,
            self._tool_library,
            self._fourth_axis,
            self._spindle_cooling,
            self._complete_machine,
            self._firmware_version,
        ):
            if panel is not None:
                panel.halt()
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
        if self._grating is not None and self._grating.is_open():
            self._grating.close()
        if self.soft_limit_xy_start_btn is not None:
            self.soft_limit_xy_start_btn.setEnabled(True)
        if self.soft_limit_xy_stop_btn is not None:
            self.soft_limit_xy_stop_btn.setEnabled(False)

    def _send_simple(self, cmd: str) -> None:
        """通过串口客户端发送一条文本指令。"""
        if self._client is not None:
            self._client.send_text(cmd)

    def _on_z_centering_progress(self, text: str) -> None:
        """把 Z 轴分中进度同步到子页状态行。"""
        if self._z_probe is not None:
            self._z_probe.show_z_centering_progress(text)

    def _on_z_centering_stats(self, result: dict) -> None:
        """测试进行中刷新页内逐次表，不写结束汇总。"""
        if self._z_probe is not None:
            self._z_probe.show_z_centering_result(result)

    def _on_z_centering_finished(self, result: dict) -> None:
        """记录 Z 轴分中逐次偏差、极差/3σ 与判定。"""
        self._append_log("\n".join(format_z_centering_report_lines(result, include_samples=False)))
        if self._z_probe is not None:
            self._z_probe.show_z_centering_result(result)
        if not self._any_test_running():
            self._stop_poll()

    def _on_centering_z_stats(self, stats: dict) -> None:
        """每完成一次上表面慢探，把该次 Z 误差刷到探针页上方。"""
        if self._complete_machine is not None:
            self._complete_machine.show_centering_z_stats(stats)

    def _on_centering_finished(self, result: dict) -> None:
        """记录自动分中各面极差、Z 轴误差统计与判定。"""
        if result.get("stopped"):
            self._append_log("分中已停止")
            if self._complete_machine is not None:
                self._complete_machine.show_centering_result(result)
            if not self._any_test_running():
                self._stop_poll()
            return
        faces = result.get("faces") or {}
        face_names = {"z": "上", "xl": "左", "xr": "右", "yu": "前", "yd": "后"}
        mode = result.get("mode") or "fixed"
        mode_label = "随机位置" if mode == "random" else "固定位置"
        limit = result.get("range_limit")
        limit_text = f"<{limit}mm" if limit is not None else "—"
        lines = [
            f"{mode_label}分中总判定：{result.get('result', '—')}（极差标准 {limit_text}）",
            "—— 各面慢探极差 ——",
        ]
        for key, label in face_names.items():
            info = faces.get(key) or {}
            rng = info.get("range_error")
            verdict = info.get("result", "—")
            values = info.get("values") or []
            if rng is None:
                lines.append(f"{label}面：无数据 ({verdict})")
            else:
                values_text = ", ".join(f"{v:.4f}" for v in values)
                lines.append(
                    f"{label}面 极差={rng:.4f}mm ({verdict})  "
                    f"慢探{len(values)}次 [{values_text}]"
                )
        z_stats = result.get("z_stats") or {}
        if z_stats.get("values"):
            sample_n = len(z_stats.get("values") or [])
            lines.extend(
                format_z_centering_report_lines(
                    z_stats,
                    include_samples=sample_n <= 20,
                    sample_limit=20,
                )
            )
        center = result.get("center")
        if center:
            cx, cy, cz = center
            cmd = result.get("work_coord_cmd") or ""
            extra = f" → {cmd}" if cmd else ""
            lines.append(f"探测中心（机床坐标）：X{cx:.4f} Y{cy:.4f} Z{cz:.4f}{extra}")
        elif result.get("center") is None and "center" in result:
            lines.append("探测中心不完整，未设置工件坐标")
        self._append_log("\n".join(lines))
        if self._complete_machine is not None:
            self._complete_machine.show_centering_result(result)
        if not self._any_test_running():
            self._stop_poll()

    def _on_spindle_cal_finished(self, result: dict) -> None:
        """记录主轴探针 XY 校准结果。"""
        dx = result.get("dx")
        dy = result.get("dy")
        if dx is None or dy is None:
            self._append_log(f"主轴探针校准结束：{result.get('result', '—')}")
        else:
            self._append_log(
                f"主轴探针校准完成：{result.get('result')} ΔX={dx:.4f} ΔY={dy:.4f}"
            )
        if not self._any_test_running():
            self._stop_poll()

    def _on_z_probe_offset_finished(self, result: dict) -> None:
        """记录探针 Z 偏差测试结果。"""
        self._append_log(f"探针 Z 偏差：{result.get('result', '—')}")
        if not self._any_test_running():
            self._stop_poll()

    def _build_complete_machine_tab(self, page: QWidget) -> None:
        """构建整机产测子页。"""
        self._ensure_panels()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._complete_machine.build(page), 1)

    def _build_xyz_tab(self, page: QWidget) -> None:
        """构建三轴产测子页。"""
        self._ensure_panels()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._xyz.build(page), 1)

    def _build_tool_tab(self, page: QWidget) -> None:
        """构建刀库产测子页。"""
        self._ensure_panels()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._tool_library.build(page), 1)

    def _build_z_probe_tab(self, page: QWidget) -> None:
        """构建 Z 轴探针产测子页。"""
        self._ensure_panels()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._z_probe.build(page), 1)

    def _build_fourth_axis_tab(self, page: QWidget) -> None:
        """构建第四轴产测子页。"""
        self._ensure_panels()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._fourth_axis.build(page), 1)

    def _build_electric_vise_tab(self, page: QWidget) -> None:
        """构建电动虎钳子页。"""
        self._ensure_panels()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._electric_vise.build(page), 1)

    def _build_spindle_cooling_tab(self, page: QWidget) -> None:
        """构建主轴散热子页。"""
        self._ensure_panels()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._spindle_cooling.build(page), 1)

    def _build_auto_burn_tab(self, page: QWidget) -> None:
        """构建自动烧录子页。"""
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._ensure_auto_burn().build(page), 1)
