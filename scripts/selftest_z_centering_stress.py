"""离线自测：分中 Z 压测纯逻辑、层3 行、Excel、专项页接线。"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_delta_and_layers() -> None:
    """断言 ΔZ、换刀号解析与层顺序。"""
    from utils.z_centering_stress import (
        build_layer3_row,
        compute_delta_z,
        next_enabled_layer,
        overall_suite_result,
        parse_tool_cycle,
        summarize_layer3,
        verdict_delta_z,
    )

    assert parse_tool_cycle("1,0") == [1, 0]
    assert parse_tool_cycle("T1 T0 T2") == [1, 0, 2]
    assert parse_tool_cycle("") == []
    assert abs(compute_delta_z(-69.91, -69.93) - 0.02) < 1e-9
    assert verdict_delta_z(0.019, 0.02) == "OK"
    assert verdict_delta_z(0.02, 0.02) == "NG"
    assert next_enabled_layer({1: True, 2: True, 3: True}, None) == 1
    assert next_enabled_layer({1: False, 2: True, 3: True}, None) == 2
    assert next_enabled_layer({1: True, 2: False, 3: True}, 1) == 3
    assert next_enabled_layer({1: True, 2: True, 3: False}, 2) is None
    row = build_layer3_row(
        round_no=3,
        tool=1,
        z_set=-70.0,
        z_reprobe=-69.985,
        delta_limit=0.02,
        tool_length=12.5,
        wpos_z=0.015,
    )
    assert row["verdict"] == "OK"
    assert abs(row["delta_z"] - 0.015) < 1e-9
    ng = build_layer3_row(
        round_no=4, tool=0, z_set=-70.0, z_reprobe=-69.97, delta_limit=0.02
    )
    assert ng["verdict"] == "NG"
    summary = summarize_layer3([row, ng], 0.02)
    assert summary["result"] == "NG"
    assert summary["ng_count"] == 1
    assert summary["count"] == 2
    assert overall_suite_result("OK", "OK", "NG") == "NG"
    assert overall_suite_result("OK", None, "OK") == "OK"
    assert overall_suite_result("OK", "STOPPED") == "STOPPED"
    print("[PASS] delta / layers / tool cycle")


def test_probe_echo_ignored_after_finish() -> None:
    """快探后短窗口内的重复回包丢掉；同一表面的真慢探（窗口外）仍要收下。"""
    from core.controllers import (
        CenteringController,
        ZCenteringRepeatController,
        probe_event_is_echo,
    )

    assert probe_event_is_echo(100.0, now=100.1)
    assert not probe_event_is_echo(100.0, now=100.5)

    class _Client:
        def send_text(self, cmd: str) -> None:
            return None

    class _Ex:
        def __init__(self) -> None:
            self.cmds: list[str] = []
            self.client = _Client()
            self.waiting = False
            self.queue: list[str] = []

        def enqueue(self, cmd: str) -> None:
            self.cmds.append(cmd)

        def enqueue_list(self, cmds: list[str]) -> None:
            self.cmds.extend(cmds)

        def clear(self) -> None:
            self.queue.clear()

        def has_pending(self) -> bool:
            return False

    ctrl = CenteringController(_Ex())
    ctrl.running = True
    ctrl.state = ctrl.State.DOWN
    ctrl.repeat_count = 3
    ctrl.current_round = 0
    ctrl.start_x = -126.0
    ctrl.start_y = -81.0
    ctrl.start_z = -72.0
    ctrl._arm_fast_probe()
    ctrl.on_probe(0.0, -110.4, -74.0)
    assert ctrl.stage == ctrl.Stage.SLOW
    n = len(ctrl.executor.cmds)
    ctrl.on_probe(0.0, -110.4, -74.0)
    assert len(ctrl.executor.cmds) == n
    ctrl._accepting_probe = False
    ctrl.on_probe(0.0, -109.4, -74.0)
    assert len(ctrl.executor.cmds) == n
    ctrl._finish()
    before = [c for c in ctrl.executor.cmds if "G38.2" in str(c)]
    ctrl.on_probe(0.0, -110.4, -74.0)
    after = [c for c in ctrl.executor.cmds if "G38.2" in str(c)]
    assert after == before
    src = (ROOT / "core" / "controllers.py").read_text(encoding="utf-8")
    assert "_accepting_probe" in src and "_recover_probe_alarm" in src
    assert "PROBE_ECHO_WINDOW_S" in src

    zc = ZCenteringRepeatController(_Ex())
    zc.running = True
    zc.total = 1
    zc.stage = zc.Stage.FAST
    zc.on_probe(0.0, 0.0, -72.94)
    assert zc.stage == zc.Stage.SLOW
    zc.on_probe(0.0, 0.0, -72.94)
    assert zc.values == []
    zc._slow_arm_mono = time.monotonic() - 1.0
    zc.on_probe(0.0, 0.0, -72.94)
    assert zc.values == [-72.94]
    print("[PASS] probe echo ignored; same-Z slow probe still accepted")


def test_g53_lift_uses_surface_not_zero() -> None:
    """起点 Z0（未刷到 ?）时抬刀必须按慢探表面，不能发 G53 Z6。"""
    from core.controllers import (
        CenteringController,
        ZCenteringRepeatController,
        adopt_start_z_from_probe,
        g53_lift_z,
        g53_z_lift_cmds,
        mpos_z_is_usable,
    )

    assert not mpos_z_is_usable(0.0)
    assert not mpos_z_is_usable(2.689)
    assert mpos_z_is_usable(-64.127)
    assert abs(adopt_start_z_from_probe(0.0, -72.897, 1.0) + 71.897) < 1e-6
    assert abs(adopt_start_z_from_probe(-64.127, -72.897, 1.0) + 64.127) < 1e-6
    assert g53_lift_z(0.0, -72.897, extra=6) == -66.897
    assert abs(g53_lift_z(-64.127, -72.897, extra=6) + 58.127) < 1e-6
    assert g53_lift_z(0.0, extra=6) is None
    assert g53_z_lift_cmds(start_z=0.0, surface_z=-72.897, extra=6) == [
        "G53 G90 G0 Z-66.8970"
    ]
    assert g53_z_lift_cmds(start_z=0.0, surface_z=None, extra=6) == ["G91 G0 Z6"]

    class _Client:
        def send_text(self, cmd: str) -> None:
            return None

    class _Ex:
        def __init__(self) -> None:
            self.cmds: list[str] = []
            self.client = _Client()
            self.waiting = False
            self.queue: list[str] = []

        def enqueue(self, cmd: str) -> None:
            self.cmds.append(cmd)

        def enqueue_list(self, cmds: list[str]) -> None:
            self.cmds.extend(cmds)

        def has_pending(self) -> bool:
            return False

    zc = ZCenteringRepeatController(_Ex())
    zc.running = True
    zc.total = 1
    zc.start_z = 0.0
    zc.stage = zc.Stage.SLOW
    zc._slow_arm_mono = time.monotonic() - 1.0
    zc.on_probe(0.0, 0.0, -72.897)
    assert abs(zc.start_z + 71.897) < 1e-6
    assert any("Z-65.8970" in str(c) for c in zc.executor.cmds)
    assert not any("Z6.0000" in str(c) for c in zc.executor.cmds)

    ctrl = CenteringController(_Ex())
    ctrl.start_z = 0.0
    ctrl.safe_z = 6
    ctrl._apply_detected_center_as_work_zero((-5.0, 2.0, -49.5))
    assert any("Z-43.5000" in str(c) for c in ctrl.executor.cmds)
    assert not any("Z6.0000" in str(c) for c in ctrl.executor.cmds)
    print("[PASS] G53 lift uses surface, never Z6 from start 0")


def test_excel_and_median_g54() -> None:
    """断言 Excel 写出，以及层2 中位数 Z 会进 G54。"""
    from core.controllers import (
        CenteringController,
        compute_z_centering_stats,
    )
    from utils.z_centering_stress import write_z_centering_stress_excel

    class _Client:
        def send_text(self, cmd: str) -> None:
            return None

    class _Ex:
        def __init__(self) -> None:
            self.cmds: list[str] = []
            self.client = _Client()
            self.waiting = False

        def enqueue(self, cmd: str) -> None:
            self.cmds.append(cmd)

    ctrl = CenteringController(_Ex())
    ctrl.use_median_z = True
    ctrl.start_z = -40.0
    ctrl.slow_probe_history = {"z": [-50.0, -50.02, -50.01]}
    ctrl.data = {"xl": -20.0, "xr": 10.0, "yu": 8.0, "yd": -4.0}
    ctrl.zero_z = -50.02
    center = ctrl._compute_detected_center()
    assert center[2] == -50.02
    from core.controllers import _median

    med = _median(ctrl.slow_probe_history["z"])
    assert abs(med + 50.01) < 1e-9
    summary = ctrl._apply_detected_center_as_work_zero((center[0], center[1], med))
    # 停在探针表面上方，不把主轴降到表面以下
    assert f"停在 Z{med + 10:.4f}" in summary
    for cmd in ctrl.executor.cmds:
        if str(cmd).startswith("G53 G90 G0 Z"):
            assert float(str(cmd).split("Z", 1)[1]) > med

    layer1 = compute_z_centering_stats([-10.0, -10.002, -10.001], 0.005, expected_count=3)
    row = {
        "layer": 3,
        "round": 1,
        "tool": 1,
        "tool_length": 11.2,
        "z_set": -70.0,
        "z_reprobe": -69.99,
        "delta_z": 0.01,
        "wpos_z": 0.01,
        "verdict": "OK",
        "note": "",
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "stress.xlsx"
        written = write_z_centering_stress_excel(
            path,
            {
                "result": "OK",
                "layer1": layer1,
                "layer2": {
                    "result": "OK",
                    "range_limit": 0.005,
                    "center": (-5.0, 2.0, -50.01),
                    "work_coord_cmd": "G10 L20",
                    "faces": {"z": {"range_error": 0.002, "result": "OK"}},
                },
                "layer3": {"result": "OK", "rows": [row], "count": 1, "ng_count": 0},
                "detail": "自测",
            },
        )
        assert written.exists()
        assert written.stat().st_size > 0
    print("[PASS] excel + median Z for G54")


def test_layer3_controller_probe_row() -> None:
    """断言层3 慢探会算出 ΔZ 行。"""
    from core.controllers import ZWorkZeroReprobeController
    from common.state import machstate

    class _Client:
        def __init__(self) -> None:
            self.sent: list[str] = []

        def send_text(self, cmd: str) -> None:
            self.sent.append(cmd)

    class _Ex:
        def __init__(self) -> None:
            self.cmds: list[str] = []
            self.lists: list[list[str]] = []
            self.client = _Client()
            self.waiting = False

        def enqueue(self, cmd: str) -> None:
            self.cmds.append(cmd)

        def enqueue_list(self, cmds: list[str]) -> None:
            self.lists.append(list(cmds))
            self.cmds.extend(cmds)

        def clear(self) -> None:
            self.cmds.clear()

    rows: list[dict] = []
    ctrl = ZWorkZeroReprobeController(_Ex())
    ctrl.running = True
    ctrl.total = 2
    ctrl.current = 1
    ctrl.z_set = -70.0
    ctrl.delta_limit = 0.02
    ctrl._target_tool = 1
    ctrl.last_tool_length = 12.0
    ctrl.state = ctrl.State.PROBE_FAST
    ctrl.on_probe(0.0, 0.0, -69.5)
    assert ctrl.state == ctrl.State.PROBE_SLOW
    machstate.wpos_z = 0.012
    ctrl.row_ready.connect(rows.append)
    ctrl._slow_arm_mono = time.monotonic() - 1.0
    ctrl.on_probe(0.0, 0.0, -69.988)
    assert rows
    assert rows[0]["verdict"] == "OK"
    assert abs(rows[0]["delta_z"] - 0.012) < 1e-9
    assert rows[0]["tool"] == 1
    assert ctrl.state == ctrl.State.WAIT_LIFT
    assert any("M121" in str(c) for c in ctrl.executor.cmds)
    print("[PASS] layer3 probe ΔZ row")


def test_layer3_return_tool_before_probe() -> None:
    """取刀后先 G53 离刀库；还刀后再 M122；接近 Z2 必须在探针下到位之后。"""
    from common.state import machstate
    from core.controllers import ZWorkZeroReprobeController

    class _Client:
        def send_text(self, cmd: str) -> None:
            return None

    class _Ex:
        def __init__(self) -> None:
            self.cmds: list[str] = []
            self.client = _Client()
            self.waiting = False

        def enqueue(self, cmd: str) -> None:
            self.cmds.append(cmd)

        def enqueue_list(self, cmds: list[str]) -> None:
            self.cmds.extend(cmds)

    saved_tool = machstate.tool_number
    saved_idle = machstate.idle_status
    try:
        machstate.tool_number = 1
        machstate.idle_status = "Ready"
        ctrl = ZWorkZeroReprobeController(_Ex())
        ctrl.running = True
        ctrl._target_tool = 1
        ctrl.state = ctrl.State.WAIT_XY_SAFE
        ctrl._idle_started = time.monotonic()
        ctrl._wait_xy_then_return()
        assert ctrl.state == ctrl.State.WAIT_RETURN
        assert any(str(c).startswith("G53 G90 G0 Z-10") for c in ctrl.executor.cmds)
        assert any("G54 G90 G0 X0 Y0" in str(c) for c in ctrl.executor.cmds)
        assert not any("Z2.000" in str(c) for c in ctrl.executor.cmds)
        assert not any(
            str(c).startswith("G54 G90 G0 Z") or str(c).startswith("G90 G0 Z")
            for c in ctrl.executor.cmds
        )
        assert "M122" not in ctrl.executor.cmds
        ctrl._wait_then_return_tool()
        assert "T0 M06" in ctrl.executor.cmds
        assert "M122" not in ctrl.executor.cmds
        machstate.tool_number = 0
        ctrl._tool_wait_started = time.monotonic()
        ctrl._wait_return_tool()
        assert "M122" in ctrl.executor.cmds
        assert ctrl.executor.cmds.index("T0 M06") < ctrl.executor.cmds.index("M122")
        g53_at = next(
            i for i, c in enumerate(ctrl.executor.cmds) if str(c).startswith("G53 G90 G0 Z-10")
        )
        m116_at = ctrl.executor.cmds.index("M122")
        z2_at = next(
            i for i, c in enumerate(ctrl.executor.cmds) if "Z2.000" in str(c)
        )
        assert g53_at < m116_at < z2_at
        assert any(
            str(c).startswith("G53 G90 G0 Z-10")
            for c in ctrl.executor.cmds[ctrl.executor.cmds.index("T0 M06") : m116_at]
        )

        ctrl0 = ZWorkZeroReprobeController(_Ex())
        ctrl0.running = True
        ctrl0._target_tool = 0
        ctrl0.state = ctrl0.State.WAIT_XY_SAFE
        ctrl0._idle_started = time.monotonic()
        ctrl0._wait_xy_then_return()
        assert ctrl0.state == ctrl0.State.WAIT_DEPLOY
        ctrl0._wait_xy_then_deploy()
        assert "M122" in ctrl0.executor.cmds
        assert "T0 M06" not in ctrl0.executor.cmds
    finally:
        machstate.tool_number = saved_tool
        machstate.idle_status = saved_idle
    print("[PASS] layer3 return tool before M122")


def test_ui_tab_and_wiring() -> None:
    """断言专项页可构建，主窗口 / spec 已接线。"""
    from PySide6.QtWidgets import QApplication, QTabWidget

    from ui.modules.z_centering_stress_test import ZCenteringStressTestModule

    app = QApplication.instance() or QApplication([])

    class _FakeParent:
        def run_on_ui(self, func, *args, **kwargs):
            return func(*args, **kwargs) if kwargs else (func(*args) if args else func())

        def log(self, message, level="INFO"):
            return None

        def acquire_rx_interest(self):
            return None

        def release_rx_interest(self):
            return None

    nb = QTabWidget()
    mod = ZCenteringStressTestModule(
        _FakeParent(),
        nb,
        lambda *a, **k: None,
        lambda: False,
        lambda *a, **k: None,
    )
    mod.create_tab(nb)
    assert nb.count() == 1
    assert nb.tabText(0) == "分中Z压测"
    assert mod.result_text is not None
    assert mod._cb_l1 is not None and mod._cb_l1.isChecked()
    assert mod._cb_l3 is not None
    assert "G10 L20" in (mod.result_text.toPlainText() or "") or "还刀" in str(
        mod._cb_l3.toolTip()
    )
    assert not mod.running
    mw = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    for needle in (
        "_ensure_z_centering_stress_module",
        "z_centering_stress_module",
        "分中Z压测",
        "_halt_z_centering_stress_for_serial_disconnect",
        "stress.handle_serial_rx(response)",
    ):
        assert needle in mw, needle
    spec = (ROOT / "CNC4TestTool.spec").read_text(encoding="utf-8")
    assert "ui.modules.z_centering_stress_test" in spec
    assert "utils.z_centering_stress" in spec
    src = (ROOT / "core" / "controllers.py").read_text(encoding="utf-8")
    assert "use_median_z" in src
    assert "class ZWorkZeroReprobeController" in src
    zs = (ROOT / "ui" / "modules" / "z_centering_stress_test.py").read_text(
        encoding="utf-8"
    )
    assert "auto_unlock_enabled = False" in zs
    assert "_wait_idle_then" in zs
    assert "_wait_mpos_then" in zs
    assert "还刀 T0" in zs
    print("[PASS] UI tab + main window / spec wiring")
    app.processEvents()


def test_z_probe_strokes_before_each_fast_probe() -> None:
    """伸缩次数为 2 时，回到起点后做两轮 M121+M122，再快探。"""
    from common.state import machstate
    from core.controllers import ZCenteringRepeatController

    class _Client:
        def send_text(self, cmd: str) -> None:
            return None

    class _Ex:
        def __init__(self) -> None:
            self.cmds: list[str] = []
            self.client = _Client()
            self.waiting = False

        def enqueue(self, cmd: str) -> None:
            self.cmds.append(cmd)

        def enqueue_list(self, cmds: list[str]) -> None:
            self.cmds.extend(cmds)

        def has_pending(self) -> bool:
            return False

        def clear(self) -> None:
            return None

    zc = ZCenteringRepeatController(_Ex())
    zc.running = True
    zc.total = 2
    zc.current = 1
    zc.stroke_count = 2
    zc._after_stroke = "next"
    machstate.ms_bits = "0" * 30
    zc._begin_probe()
    assert "G38.2" in zc.executor.cmds[-1]
    zc.executor.cmds.clear()
    zc._wait_and_begin_next()
    assert zc.executor.cmds[-1] == "M121"

    def _down_then_up_ready() -> None:
        zc._wait_stroke()
        bits = list("0" * 30)
        bits[29] = "1"
        machstate.ms_bits = "".join(bits)
        zc._wait_stroke()
        machstate.ms_bits = "0" * 30

    _down_then_up_ready()
    assert zc.executor.cmds.count("M121") == 2
    assert zc.executor.cmds.count("M122") == 1
    _down_then_up_ready()
    assert zc.executor.cmds.count("M122") == 2
    assert any("G38.2" in c for c in zc.executor.cmds)
    assert zc.stage == zc.Stage.FAST
    print("[PASS] Z probe strokes N times after each centering sample")


def main() -> int:
    """运行本文件离线自测。"""
    test_delta_and_layers()
    test_probe_echo_ignored_after_finish()
    test_g53_lift_uses_surface_not_zero()
    test_excel_and_median_g54()
    test_layer3_controller_probe_row()
    test_layer3_return_tool_before_probe()
    test_ui_tab_and_wiring()
    test_z_probe_strokes_before_each_fast_probe()
    print("\nAll z_centering_stress selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
