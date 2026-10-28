"""离线自测：刚合入的整机 / 自动烧录 / 主轴散热 / XY 软限位（无需真机）。"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit, QMainWindow, QTabWidget, QWidget


class FakeClient:
    """测试替身：记录 send_text 发出的指令。"""
    def __init__(self) -> None:
        """初始化已发送指令列表。"""
        self.sent: list[str] = []

    def send_text(self, cmd: str) -> None:
        """测试替身：记录文本指令。"""
        self.sent.append(cmd)


class FakeConnectedExecutor:
    """最小 executor，供 SoftLimit / 散热空转自测。"""

    class State:
        """伪造执行器状态常量。"""
        READY = "ready"
        WAITING = "waiting"

    def __init__(self, client: FakeClient):
        """初始化最小执行器队列与就绪态。"""
        self.client = client
        self.auto_unlock_enabled = False
        self.queue: list[str] = []
        self.current_cmd: str | None = None
        self.waiting = False
        self.state = self.State.READY

    def enqueue(self, cmd: str) -> None:
        """测试替身：立即转发单条指令到 FakeClient。"""
        self.client.send_text(cmd)
        self.current_cmd = cmd

    def enqueue_list(self, cmds: list[str]) -> None:
        """测试替身：依次转发指令列表。"""
        for cmd in cmds:
            self.enqueue(cmd)

    def clear(self) -> None:
        """测试替身：清空队列并回到就绪。"""
        self.queue.clear()
        self.waiting = False
        self.current_cmd = None
        self.state = self.State.READY


def _patch_connected() -> None:
    """把 executor_is_connected 打成恒真，避免要真机。"""
    import common.executor as ex
    import soft_limit_xy as soft

    def _yes(_executor) -> bool:
        """测试替身：恒返回已连接。"""
        return True

    ex.executor_is_connected = _yes  # type: ignore[assignment]
    soft.executor_is_connected = _yes  # type: ignore[assignment]


def test_imports() -> None:
    """断言合入模块与面板均可导入。"""
    from soft_limit_xy import SoftLimitXYHitController
    from win_software import find_software_install_path, list_installed_software
    from ui.modules.production_test_auto_burn import AutoBurnPanel, HandwheelBurnThread
    from ui.modules.production_test_complete_machine import CompleteMachinePanel
    from ui.modules.production_test_electric_vise import ElectricVisePanel
    from ui.modules.production_test_fourth_axis import FourthAxisPanel
    from ui.modules.production_test_spindle_cooling import SpindleCoolingPanel
    from ui.modules.production_test_xyz import XYZAxisPanel
    from ui.modules.production_test_z_probe import ZProbePanel
    from ui.modules.production_test import ProductionTestModule

    assert SoftLimitXYHitController is not None
    assert callable(list_installed_software)
    assert callable(find_software_install_path)
    assert AutoBurnPanel is not None
    assert HandwheelBurnThread is not None
    assert CompleteMachinePanel is not None
    assert SpindleCoolingPanel is not None
    assert XYZAxisPanel is not None
    assert ZProbePanel is not None
    assert FourthAxisPanel is not None
    assert ElectricVisePanel is not None
    assert ProductionTestModule is not None
    print("[PASS] imports")


def test_ui_wiring_merged_tabs() -> None:
    """断言生产测试各合入页与主窗口转发接线。"""
    pt_file = ROOT / "ui" / "modules" / "production_test.py"
    text = pt_file.read_text(encoding="utf-8")
    for needle in (
        "整机",
        "三轴",
        "主轴散热",
        "自动烧录",
        "SoftLimitXYHitController",
        "_build_complete_machine_tab",
        "_build_xyz_tab",
        "_build_spindle_cooling_tab",
        "_build_auto_burn_tab",
        "_inject_machine_params_from_rx",
        "电动虎钳",
        "_build_electric_vise_tab",
    ):
        assert needle in text, f"missing wiring: {needle}"

    xyz = (ROOT / "ui" / "modules" / "production_test_xyz.py").read_text(encoding="utf-8")
    for needle in (
        "控制台",
        "三模组测试",
        "开始XY软限位撞击",
        "开始行程摸底",
        "开始限位触发",
        "回程间隙",
        "回零精度",
        "虎钳老化",
        "获取虎钳老化大约时间",
        "提示松紧主轴50次",
        "生成第四轴老化Gcode",
    ):
        assert needle in xyz, f"missing xyz wiring: {needle}"

    zp = (ROOT / "ui" / "modules" / "production_test_z_probe.py").read_text(encoding="utf-8")
    for needle in (
        "Z轴探针持续触发",
        "探针XY方向的校准",
        "Z轴分中误差",
        "开始Z轴分中",
        "伸缩次数",
        "每次探测伸缩:关",
        "导出Excel",
        "探针校准",
        "设置Z偏差",
        "自动分中",
        "下移4mm",
        "下移6mm",
        "G21 G91 G1 Z-6 F100",
        "_flush_z_centering_table",
        "_current_z_centering_result",
    ):
        assert needle in zp, f"missing z-probe wiring: {needle}"

    cm = (ROOT / "ui" / "modules" / "production_test_complete_machine.py").read_text(
        encoding="utf-8"
    )
    for needle in (
        "探针/激光",
        "开始随机位置分中",
        "开始固定位置分中",
        "停止",
        "_stop_centering",
        "打开激光",
        "获取平台高度",
        "获取物体高度",
        "Z轴误差统计",
        "show_centering_result",
        "导出Excel",
        "_export_centering_excel",
        "风扇吹渣喷雾",
        "照明灯/状态灯",
        "主轴灯开",
        "主轴风道",
        "真空吸盘",
        "主轴喷雾",
        "吹渣",
        "净风器风扇",
    ):
        assert needle in cm, f"missing complete-machine wiring: {needle}"
    fw = (ROOT / "ui" / "modules" / "production_test_firmware_version.py").read_text(
        encoding="utf-8"
    )
    for needle in ("获取sn和小屏固件版本", "REQUEST_SN_HWVERSION", "获取固件版本"):
        assert needle in fw, f"missing firmware-version wiring: {needle}"
    assert "attach_firmware_version_tab" in text

    mw = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "生产测试需独立转发" in mw
    assert "module.handle_serial_rx(response)" in mw
    assert "分中Z压测" in mw
    assert "_ensure_z_centering_stress_module" in mw
    zs = (ROOT / "ui" / "modules" / "z_centering_stress_test.py").read_text(
        encoding="utf-8"
    )
    for needle in (
        "层1 Z重复性",
        "层2 整机分中",
        "层3 换刀复探",
        "ZWorkZeroReprobeController",
        "use_median_z",
        "G10 L20",
        "handle_serial_rx",
    ):
        assert needle in zs, f"missing z-centering-stress wiring: {needle}"
    print("[PASS] UI wiring for merged tabs")


def test_main_window_dispatch_drains_multiple_batches(app: QApplication) -> None:
    """回归：超过单批数量的后台 UI 回调时，后续批次仍会被继续唤醒。"""
    from ui.main_window import MainWindow

    window = MainWindow.__new__(MainWindow)
    QMainWindow.__init__(window)
    window._ui_dispatch_queue = deque()
    window._ui_dispatch_lock = threading.Lock()
    window._ui_dispatch_armed = False
    window._closing = False
    window._ui_dispatch.connect(
        window._drain_ui_dispatch_queue,
    )
    seen: list[int] = []

    producer = threading.Thread(
        target=lambda: [window.run_on_ui(seen.append, i) for i in range(130)],
        daemon=True,
    )
    producer.start()
    producer.join(timeout=1.0)

    deadline = time.monotonic() + 2.0
    while len(seen) < 130 and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)

    window._closing = True
    assert seen == list(range(130)), (len(seen), seen[-5:])
    window.deleteLater()
    print("[PASS] MainWindow UI dispatch drains >48 callbacks")


def test_idle_status_rx_does_not_need_test_modules() -> None:
    """空闲周期上报不应声明需要回主线程分发给测试页。"""
    from ui.main_window import MainWindow

    window = MainWindow.__new__(MainWindow)
    window.production_test_module = None
    window.auto_test_runner_module = None
    window.z_centering_stress_module = None
    assert window._test_modules_need_serial_rx(b"<Ready|MPos:0.0>") is False

    class _Need:
        """测试替身：仅对探针行声明需要 RX。"""

        def needs_serial_rx(self, rx: bytes) -> bool:
            """探针行才需要。"""
            return b"[PROBE:" in rx

    window.production_test_module = _Need()
    assert window._test_modules_need_serial_rx(b"<Ready|MPos:0.0>") is False
    assert window._test_modules_need_serial_rx(b"[PROBE:1.2]") is True
    print("[PASS] idle status RX skips test-module UI dispatch")


def test_serial_response_wait_is_cancellable() -> None:
    """回归：断开或实时抢占请求可立即打断长命令的响应等待。"""
    from core.serial_communication import SerialCommunication

    class EmptyPort:
        """测试替身：空串口，read 永不返回数据。"""
        is_open = True
        in_waiting = 0

        def read(self, _size: int) -> bytes:
            """测试替身：始终返回空字节。"""
            return b""

    comm = SerialCommunication()
    comm.serial_port = EmptyPort()
    comm._io_cancel.clear()
    result: list[bytes] = []
    worker = threading.Thread(
        target=lambda: result.append(
            comm._read_raw_response_after_send(total_timeout=5.0)
        ),
        daemon=True,
    )
    worker.start()
    time.sleep(0.05)
    comm._io_cancel.set()
    worker.join(timeout=0.5)
    assert not worker.is_alive()
    assert result == [b""], result

    comm._io_cancel.clear()
    comm._response_wait_cancel.clear()
    result.clear()
    worker = threading.Thread(
        target=lambda: result.append(
            comm._read_raw_response_after_send(total_timeout=5.0)
        ),
        daemon=True,
    )
    worker.start()
    time.sleep(0.05)
    comm.interrupt_pending_response()
    worker.join(timeout=0.5)
    assert not worker.is_alive()
    assert result == [b""], result
    assert not comm._io_cancel.is_set()
    print("[PASS] serial response wait cancellation/preemption")


def test_main_window_startup_shutdown_smoke(app: QApplication) -> None:
    """完整创建主窗口、执行延迟模块初始化并关闭，验证线程/定时器收尾。"""
    from ui.main_window import MainWindow

    window = MainWindow()
    # 分帧惰性初始化：等到生产测试/专项测试外壳等模块挂载完成
    ready = False
    for _ in range(400):
        app.processEvents()
        if (
            getattr(window, "production_test_module", None) is not None
            and getattr(window, "_special_test_sub_notebook", None) is not None
            and not getattr(window, "_deferred_module_steps", None)
            and window.notebook.count() >= 8
        ):
            ready = True
            break
        time.sleep(0.01)
    assert ready, (
        f"deferred modules not ready: tabs={window.notebook.count()} "
        f"prod={getattr(window, 'production_test_module', None)} "
        f"special={getattr(window, '_special_test_sub_notebook', None)} "
        f"pending={getattr(window, '_deferred_module_steps', None)}"
    )
    titles = [window.notebook.tabText(i) for i in range(window.notebook.count())]
    for need in ("生产测试", "专项测试", "点检测试", "控制台", "OTA升级", "机器"):
        assert need in titles, titles

    special = getattr(window, "_special_test_sub_notebook", None)
    assert special is not None
    special_titles = [special.tabText(i) for i in range(special.count())]
    assert "自动化测试" not in special_titles, special_titles
    assert "回归" in special_titles, special_titles
    assert "WiFi连断稳定性" in special_titles, special_titles
    assert "分中Z压测" in special_titles, special_titles
    assert "稳定性测试" not in special_titles, special_titles
    assert "一键自动化" not in special_titles, special_titles
    assert "指令浸泡" not in special_titles, special_titles
    assert window._switch_main_tab("一键自动化") is True
    assert window.notebook.tabText(window.notebook.currentIndex()) == "点检测试"
    app.processEvents()
    runner = window.auto_test_runner_module
    assert runner is not None
    assert getattr(runner, "_stat_total_label", None) is not None
    assert getattr(runner, "_export_btn", None) is not None
    assert "导出报告" in runner._export_btn.text()

    prod = window.production_test_module
    window.ensure_all_test_modules_ready()
    for _ in range(30):
        app.processEvents()
    spot = window.auto_test_runner_module
    reg = window.regression_test_module
    assert spot is not None and reg is not None
    assert spot._test_items and all(i.category != "回归" for i in spot._test_items)
    assert reg._test_items and all(i.category == "回归" for i in reg._test_items)
    assert "回归" not in spot._category_groups
    assert set(reg._category_groups) == {"回归"}
    for i in range(prod._sub_tabs.count()):
        prod._ensure_sub_tab_built(i)
        app.processEvents()
        assert prod._sub_tabs.widget(i).layout() is not None

    window.on_close()
    app.processEvents()
    assert window._closing is True
    assert window._log_thread_stop.is_set()
    assert window._serial_cmd_stop.is_set()
    print(
        f"[PASS] MainWindow startup/shutdown smoke tabs={titles} "
        f"special={special_titles}"
    )


def test_soft_limit_xy_start_and_params() -> None:
    """断言软限位启动查 $$、回零顺序与停止发 0x85。"""
    from soft_limit_xy import SoftLimitXYHitController
    from common.state import machstate

    logs: list[str] = []
    client = FakeClient()
    exe = FakeConnectedExecutor(client)
    ctrl = SoftLimitXYHitController(exe)  # type: ignore[arg-type]
    ctrl.progress.connect(logs.append)
    machstate.idle_status = "Ready"

    ctrl.start()
    assert ctrl.running is True
    assert ctrl.phase == "query_params"
    assert "$$" in client.sent, client.sent

    ctrl.on_machine_params({130: "200.5", 131: "180.0", 20: "0"})
    assert ctrl.phase == "homing", ctrl.phase
    assert ctrl._neg_target == (-200.5, -180.0), ctrl._neg_target
    assert "$X" in client.sent, client.sent
    assert "$H" in client.sent, client.sent
    assert client.sent.index("$X") < client.sent.index("$H"), client.sent
    assert any("$130=200.5" in m or "200.5" in m for m in logs), logs

    ctrl.stop()
    assert ctrl.running is False
    assert "0x85" in client.sent
    assert "$X" in client.sent
    print("[PASS] SoftLimitXYHitController start/params/stop")


def test_soft_limit_xy_inject_from_rx_helper() -> None:
    """复现 production_test 对 $$ 回包的正则解析。"""
    import re

    rx = b"$130=205.000\r\n$131=195.500\r\nok\r\n"
    text = rx.decode("utf-8", errors="ignore")
    matches = re.findall(r"\$(\d+)=([^\s\r\n'$]+)", text)
    values = {int(param): value.strip() for param, value in matches}
    assert values[130] == "205.000"
    assert values[131] == "195.500"
    print("[PASS] $$ RX param inject regex")


def test_soft_limit_xy_default_on_timeout(app: QCoreApplication) -> None:
    """断言 $$ 超时后改用默认行程并进入回零。"""
    from soft_limit_xy import SoftLimitXYHitController
    from common.state import machstate

    client = FakeClient()
    exe = FakeConnectedExecutor(client)
    ctrl = SoftLimitXYHitController(exe)  # type: ignore[arg-type]
    ctrl.PARAM_TIMEOUT_MS = 50
    ctrl.POLL_MS = 20
    machstate.idle_status = "Ready"
    ctrl.start()
    assert "$$" in client.sent

    done = {"ok": False}

    def _check():
        """轮询相位，超时后确认已进入 homing。"""
        if ctrl.phase == "homing" or (not ctrl.running and ctrl.phase == "idle"):
            done["ok"] = ctrl.phase == "homing" and "$H" in client.sent
            app.quit()
            return
        QTimer.singleShot(20, _check)

    QTimer.singleShot(80, _check)
    QTimer.singleShot(2000, app.quit)
    app.exec()
    assert done["ok"], f"phase={ctrl.phase} sent={client.sent}"
    ctrl.stop()
    print("[PASS] SoftLimitXYHitController timeout uses default travel")


def test_spindle_cooling_gcode() -> None:
    """断言主轴散热 Gcode 含粗精加工转速与 M30。"""
    from ui.modules.production_test_spindle_cooling import SpindleCoolingPanel

    class Host:
        """测试替身：空宿主，供散热面板构造。"""
        _executor = None
        parent = None

        def _append_log(self, _msg: str) -> None:
            """测试替身：忽略日志。"""
            pass

        def _run_gcode_file(self) -> None:
            """测试替身：忽略 Gcode 下发。"""
            pass

    panel = SpindleCoolingPanel(Host())
    lines = panel._build_spindle_cooling_gcode(
        work_width=40.0,
        work_depth=30.0,
        machine_x_min=10.0,
        machine_x_max=50.0,
        machine_y_min=5.0,
        machine_y_max=35.0,
        machine_surface_z=-2.0,
    )
    text = "\n".join(lines)
    assert "G54" in text
    assert f"M3 S{panel.ROUGH_SPINDLE_SPEED}" in text
    assert f"M3 S{panel.FINISH_SPINDLE_SPEED}" in text
    assert "M5" in text and "M30" in text
    assert any(ln.startswith("G1 ") for ln in lines)
    assert "(Rough " in text and "(Finish " in text
    print("[PASS] SpindleCoolingPanel G-code generate")


def test_spindle_cooling_idle_and_zero(app: QApplication) -> None:
    """断言散热页对刀清零、回零与空转启停指令。"""
    from ui.modules.production_test_spindle_cooling import SpindleCoolingPanel

    client = FakeClient()
    exe = FakeConnectedExecutor(client)

    class Host:
        """测试替身：带 FakeExecutor 的散热页宿主。"""
        parent = None
        _executor = exe

        def _append_log(self, _msg: str) -> None:
            """测试替身：忽略日志。"""
            pass

        def _run_gcode_file(self) -> None:
            """测试替身：忽略 Gcode 下发。"""
            pass

    host = Host()
    panel = SpindleCoolingPanel(host)
    root = QWidget()
    panel.build(root)

    panel.left_x_edit.setText("0")
    panel.right_x_edit.setText("40")
    panel.front_y_edit.setText("0")
    panel.back_y_edit.setText("20")
    panel.surface_z_edit.setText("-1")

    panel.do_set_work_axis_zero("X")
    assert "G10 L20 P1 X0" in client.sent, client.sent

    panel.do_move_to_work_zero()
    assert any(c.startswith("G53 G90 G0 X20") for c in client.sent), client.sent

    panel._start_idle_test(2000, 30)
    assert "M03 S2000" in client.sent
    panel._stop_idle_test(2000, update_button=True)
    assert "M05" in client.sent
    panel.halt()
    print("[PASS] SpindleCoolingPanel idle + work zero")


def test_auto_burn_helpers() -> None:
    """断言烧录分区映射与固件文件查找。"""
    from ui.modules.production_test_auto_burn import AutoBurnPanel

    class Host:
        """测试替身：空宿主，供烧录面板构造。"""
        parent = None

        def _append_log(self, _msg: str) -> None:
            """测试替身：忽略日志。"""
            pass

    panel = AutoBurnPanel(Host())
    assert panel.PARTITION_DIRS["主控"] == "main_control"
    assert panel.PARTITION_DEVICES["主控"] == "STM32F407VE"
    assert panel.PARTITION_CHIP_UI["手轮"] == ("ESP32", "esptool · Type-C 串口")
    assert panel.PARTITION_AB_ADDR["主控"][:2] == ("0x08010000", "0x08040000")
    assert panel.PARTITION_AB_ADDR["刀库"][:2] == ("0x08003800", "0x08009400")
    assert panel.PARTITION_AB_ADDR["虎钳"][:2] == panel.PARTITION_AB_ADDR["第四轴"][:2]
    assert panel.PARTITION_AB_ADDR["副控"][:2] == ("0x08008000", "0x08020000")
    assert panel.PARTITION_AB_ADDR["手轮"][:2] == ("0x20000", "0x200000")
    assert panel.PARTITION_DIRS["手轮"] == "handwheel"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        part = root / "main_control"
        part.mkdir()
        (part / "bootloader.hex").write_text("BL", encoding="utf-8")
        (part / "app.hex").write_text("APP", encoding="utf-8")
        (part / "notes.txt").write_text("x", encoding="utf-8")
        panel.bin_root = root

        bl = panel._find_bootloader_file(part)
        app = panel._find_app_file(part, part / "app.hex")
        assert bl is not None and bl.name == "bootloader.hex"
        assert app is not None and app.name == "app.hex"

        hw = root / "handwheel"
        hw.mkdir()
        (hw / "bootloader.bin").write_bytes(b"1")
        (hw / "partition-table.bin").write_bytes(b"2")
        (hw / "boot_app0.bin").write_bytes(b"3")
        (hw / "app.bin").write_bytes(b"4")
        files = panel._find_handwheel_firmware_files()
        # temporarily point handwheel dir
        panel.bin_root = root
        files = panel._find_handwheel_firmware_files()
        assert files["bootloader"].is_file()
        assert files["partition"].is_file()
        assert files["boot_app0"].is_file()
        assert files["app"].is_file()

    # 仓库内 hex 目录若存在则确认分区子目录
    hex_root = ROOT / "hex"
    if hex_root.is_dir():
        found = [p for p in panel.PARTITION_DIRS.values() if (hex_root / p).is_dir()]
        assert found, f"hex exists but no partition dirs under {hex_root}"
        print(f"[PASS] AutoBurnPanel helpers (hex partitions: {len(found)})")
    else:
        print("[PASS] AutoBurnPanel helpers (no local hex/, skipped dir check)")


def test_auto_burn_ui_build(app: QApplication) -> None:
    """断言烧录页构建分区下拉与芯片型号只读框。"""
    from ui.modules.production_test_auto_burn import AutoBurnPanel

    class Host:
        """测试替身：空宿主，供烧录面板构造。"""
        parent = None

        def _append_log(self, _msg: str) -> None:
            """测试替身：忽略日志。"""
            pass

    panel = AutoBurnPanel(Host())
    root = QWidget()
    w = panel.build(root)
    assert w is not None
    assert not isinstance(w, QTabWidget)
    assert len(panel.file_comboboxes) == len(panel.PARTITIONS)
    assert panel.handwheel_port_combobox is not None
    chip_page = panel.build_chip_type_page(root)
    assert chip_page is not None
    edits = chip_page.findChildren(QLineEdit)
    chips = {e.text() for e in edits if e.isReadOnly()}
    assert "STM32F103C8" in chips
    assert "STM32F407VE" in chips
    assert "ESP32" in chips
    print("[PASS] AutoBurnPanel UI build")


def test_complete_machine_ui_build(app: QApplication) -> None:
    """断言整机子页标题，并解析独立固件版本页的 $V / SN 回包。"""
    from ui.modules.production_test_complete_machine import CompleteMachinePanel
    from ui.modules.production_test_firmware_version import FirmwareVersionPanel

    class Host:
        """测试替身：未连接宿主，供整机面板构建。"""
        parent = None
        _client = None

        def is_connected(self) -> bool:
            """测试替身：返回未连接。"""
            return False

        def send_command_async(self, *_a, **_k) -> None:
            """测试替身：忽略异步指令。"""
            pass

        def _append_log(self, _msg: str) -> None:
            """测试替身：忽略日志。"""
            pass

        def _timer_parent(self):
            """测试替身：返回定时器父控件。"""
            return root

    panel = CompleteMachinePanel(Host())
    root = QWidget()
    tabs = panel.build(root)
    assert tabs.count() >= 7
    titles = [tabs.tabText(i) for i in range(tabs.count())]
    assert "固件版本" not in titles, titles
    for need in (
        "XYZ轴触发运行",
        "主轴运行",
        "探针/激光",
        "风扇吹渣喷雾",
        "摄像头",
        "照明灯/状态灯",
        "排渣系统",
    ):
        assert need in titles, titles
    for i in range(tabs.count()):
        panel._ensure_built(i)
        assert tabs.widget(i).layout() is not None
    print(f"[PASS] CompleteMachinePanel UI build ({tabs.count()} sub-tabs)")

    class LiveHost(Host):
        """测试替身：已连接宿主。"""

        def is_connected(self) -> bool:
            """测试替身：返回已连接。"""
            return True

    live = FirmwareVersionPanel(LiveHost())
    live.build(root)
    live._waiting_version = True
    live.handle_rx(b"[main-version:1.0.29-a,main-hwd:1.2.3]")
    assert "主控：固件版本 1.0.29-a，硬件版本 1.2.3" in live._mcu_labels["main-version"].text()
    live._waiting_sn = True
    live.handle_rx(
        b'REPORT_SN_HWVERSION{"boardHwVersion":"0.5.3","sn":"H01260601A0053A"}'
    )
    assert "0.5.3" in live.small_screen_hw_label.text()
    assert "H01260601A0053A" in live.sn_label.text()
    print("[PASS] FirmwareVersionPanel SN / $V parse")


def test_wifi_wire_unlock_payload_gets_newline() -> None:
    """小屏透传：解锁 FE FE 帧载荷 $X 必须补换行，否则主控常无响应。"""
    from core.wifi_wire import command_to_wifi_wire

    unlock = bytes.fromhex("FE FE 01 00 02 24 58 28 2F FA")
    wire = command_to_wifi_wire(unlock)
    assert wire == b"$X\n", wire
    assert command_to_wifi_wire("$H") == b"$H\n"
    # 非打印实时字节：ASCII 0xNN\\n（对齐 GrpcClient.send_text）；可打印 ? 仍单字节
    assert command_to_wifi_wire(bytes([0x18])) == b"0x18\n"
    assert command_to_wifi_wire(bytes([0xB5])) == b"0xB5\n"
    assert command_to_wifi_wire("0xB5") == b"0xB5\n"
    assert command_to_wifi_wire("?") == b"?"
    print("[PASS] wifi_wire unlock/homing newline normalization")


def test_travel_survey_homing_state_machine(app: QCoreApplication) -> None:
    """行程摸底：发 $H 后不卡在 send_home；见过忙状态再回 Ready 才进入测行程。"""
    from controllers import TravelSurveyController
    from common.state import machstate
    import controllers as ctrl_mod

    ctrl_mod.executor_is_connected = lambda _e: True  # type: ignore[assignment]

    logs: list[str] = []
    results: list[dict] = []
    client = FakeClient()
    exe = FakeConnectedExecutor(client)
    survey = TravelSurveyController(exe)  # type: ignore[arg-type]
    survey.HOMING_TIMEOUT_MS = 5_000
    survey.POLL_MS = 20
    survey.READY_STABLE_MS = 50
    survey.progress.connect(logs.append)
    survey.finished.connect(results.append)

    machstate.idle_status = "Ready"
    machstate.alarm_code = 0
    survey.start(axes=["X"], repeat_count=1)
    assert survey.running
    assert "$X" in client.sent and "$H" in client.sent, client.sent

    # 立刻进入 wait_home_done，不要求先看到非 Ready
    survey._tick_homing()
    assert survey._stage == "wait_home_done", survey._stage
    assert survey._homing_busy_seen is False

    machstate.idle_status = "Homing"
    survey._tick_homing()
    assert survey._homing_busy_seen is True
    assert survey.phase == "homing"

    machstate.idle_status = "Ready"
    survey._tick_homing()
    # 稳定等待
    t0 = time.time()
    while survey.phase == "homing" and time.time() - t0 < 2.0:
        survey._tick_homing()
        app.processEvents()
        time.sleep(0.02)
    assert survey.phase == "axis", (survey.phase, survey._stage, logs[-5:])
    survey.stop()

    # Ready 一直不上报 Homing，但坐标已回零 → 回退判定可继续
    client2 = FakeClient()
    exe2 = FakeConnectedExecutor(client2)
    survey2 = TravelSurveyController(exe2)  # type: ignore[arg-type]
    survey2.HOMING_TIMEOUT_MS = 5_000
    survey2.HOMING_READY_FALLBACK_MS = 50
    survey2.READY_STABLE_MS = 50
    survey2.POLL_MS = 20
    machstate.idle_status = "Ready"
    machstate.mpos_x = machstate.mpos_y = machstate.mpos_z = 0.0
    survey2.start(axes=["X"], repeat_count=1)
    survey2._tick_homing()
    assert survey2._stage == "wait_home_done"
    survey2._home_sent_at = time.time() - 1.0
    t1 = time.time()
    while survey2.phase == "homing" and time.time() - t1 < 2.0:
        survey2._tick_homing()
        app.processEvents()
        time.sleep(0.02)
    assert survey2.phase == "axis", (survey2.phase, survey2._stage)
    survey2.stop()
    print("[PASS] TravelSurveyController homing state machine")


def test_z_centering_table_appends_without_rebuild(app: QApplication) -> None:
    """断言 Z 分中表只追加新行，导出能从控制器 values 取数。"""
    from controllers import compute_z_centering_stats
    from ui.modules.production_test_z_probe import ZProbePanel

    class _Host:
        """测试替身：提供控制器字典。"""

        parent = None
        _controllers: dict

        def __init__(self) -> None:
            self._controllers = {}

    host = _Host()

    class _Ctrl:
        """测试替身：已采到的慢探列表。"""

        values = [-70.17, -70.18, -70.16]
        range_limit = 0.005
        total = 10
        running = True
        start_z = -33.0
        last_result = {}

    host._controllers["z_centering"] = _Ctrl()
    panel = ZProbePanel(host)
    parent = QWidget()
    page = panel._build_z_error_page(parent)
    assert page is not None
    parent.show()
    first = compute_z_centering_stats(
        [-70.17], 0.005, expected_count=10, final=False, include_samples=False
    )
    panel.show_z_centering_result(first)
    app.processEvents()
    assert panel._z_centering_table.rowCount() == 1
    second = compute_z_centering_stats(
        [-70.17, -70.18], 0.005, expected_count=10, final=False, include_samples=False
    )
    panel.show_z_centering_result(second)
    app.processEvents()
    assert panel._z_centering_table.rowCount() == 2
    assert panel._z_table_last_index == 2
    got = panel._current_z_centering_result()
    assert len(got.get("values") or []) == 3
    print("[PASS] z centering table incremental append / export source")


def test_production_test_tab_list(app: QApplication) -> None:
    """断言生产测试顶层/三轴子页与关键控制器齐全。"""
    from ui.modules.production_test import ProductionTestModule
    from PySide6.QtWidgets import QTabWidget

    class Parent(QWidget):
        """测试替身：同步执行 schedule_ui / run_on_ui。"""
        def schedule_ui(self, _ms, func, *args, **kwargs):
            # 同步执行，避免自测依赖事件循环
            """测试替身：立即执行延迟回调。"""
            return func(*args, **kwargs) if not kwargs else func(*args, **kwargs)

        def acquire_rx_interest(self) -> None:
            """测试替身：忽略 RX 订阅。"""
            pass

        def release_rx_interest(self) -> None:
            """测试替身：忽略 RX 退订。"""
            pass

        def run_on_ui(self, func, *args, **kwargs):
            """测试替身：立即执行 UI 回调。"""
            return func(*args, **kwargs)

    parent = Parent()
    notebook = QTabWidget()
    logs: list[str] = []

    mod = ProductionTestModule(
        parent,
        notebook,
        send_command_async=lambda *_a, **_k: None,
        is_connected=lambda: True,
        log=logs.append,
    )
    mod.create_tab()
    # 强制完成初始化与子页构建索引
    titles = [mod._sub_tabs.tabText(i) for i in range(mod._sub_tabs.count())]
    expected = (
        "整机",
        "三轴",
        "刀库",
        "Z轴探针",
        "第四轴",
        "电动虎钳",
        "主轴散热",
        "自动烧录",
    )
    for need in expected:
        assert need in titles, titles
    top_titles = [notebook.tabText(i) for i in range(notebook.count())]
    assert "固件版本" in top_titles, top_titles
    assert mod._firmware_version is not None
    assert mod._firmware_version.result_text is not None

    # 构建全部顶层子页，确认不抛异常
    for title in expected:
        idx = titles.index(title)
        mod._ensure_sub_tab_built(idx)
        page = mod._sub_tabs.widget(idx)
        assert page.layout() is not None, title

    xyz_tabs = mod._xyz._tabs
    assert xyz_tabs is not None
    xyz_titles = [xyz_tabs.tabText(i) for i in range(xyz_tabs.count())]
    for need in (
        "控制台",
        "三模组测试",
        "光栅尺",
        "XYZ精度",
        "回程间隙",
        "回零精度",
    ):
        assert need in xyz_titles, xyz_titles
    for i in range(xyz_tabs.count()):
        mod._xyz._ensure_built(i)
        nested = xyz_tabs.widget(i)
        assert nested is not None and nested.layout() is not None, xyz_titles[i]

    # 控制器与关键按钮
    assert mod.soft_limit_xy_start_btn is not None
    assert mod.soft_limit_xy_stop_btn is not None
    for key in (
        "travel",
        "limit_trigger",
        "soft_limit_xy",
        "xabs",
        "homing",
        "probe",
        "centering",
        "z_probe",
        "z_centering",
        "drawbar",
        "spindle_cal",
        "z_probe_offset",
    ):
        assert key in mod._controllers, key
    assert mod.travel_start_btn is not None
    assert mod.travel_stop_btn is not None

    mod.shutdown()
    print(f"[PASS] ProductionTestModule all tabs={titles}")


def main() -> int:
    """运行本文件离线自测。"""
    _patch_connected()
    failed = 0
    app = QApplication.instance() or QApplication(sys.argv)

    sync_tests = [
        test_imports,
        test_ui_wiring_merged_tabs,
        test_idle_status_rx_does_not_need_test_modules,
        test_serial_response_wait_is_cancellable,
        test_wifi_wire_unlock_payload_gets_newline,
        test_soft_limit_xy_start_and_params,
        test_soft_limit_xy_inject_from_rx_helper,
        test_spindle_cooling_gcode,
        test_auto_burn_helpers,
    ]
    for fn in sync_tests:
        try:
            fn()
        except Exception as exc:
            failed += 1
            print(f"[FAIL] {fn.__name__}: {exc!r}")

    gui_tests = [
        test_main_window_dispatch_drains_multiple_batches,
        test_main_window_startup_shutdown_smoke,
        test_soft_limit_xy_default_on_timeout,
        test_travel_survey_homing_state_machine,
        test_spindle_cooling_idle_and_zero,
        test_auto_burn_ui_build,
        test_complete_machine_ui_build,
        test_z_centering_table_appends_without_rebuild,
        test_production_test_tab_list,
    ]
    for fn in gui_tests:
        try:
            fn(app)
        except Exception as exc:
            failed += 1
            print(f"[FAIL] {fn.__name__}: {exc!r}")

    if failed:
        print(f"\nSELFTEST FAILED: {failed} case(s)")
        return 1
    print("\nSELFTEST ALL PASSED")
    return 0


if __name__ == "__main__":
    code = main()
    os._exit(code)
