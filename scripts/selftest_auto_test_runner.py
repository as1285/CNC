# -*- coding: utf-8 -*-
"""一键自动化（AutoTestRunner）离线自测：注册表、预设、软限位、dispatch、外设 Runner。"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    print(f"[PASS] {name}")


def test_soft_limit_max_cycles_api() -> None:
    from auto_test.soft_limit_xy import SoftLimitXYHitController

    sig = inspect.signature(SoftLimitXYHitController.start)
    assert "max_cycles" in sig.parameters, sig
    _ok("SoftLimitXYHitController.start(max_cycles=...)")


def test_dispatch_rfid_and_probe() -> None:
    from auto_test.dispatch import ProductionTestDispatch

    d = ProductionTestDispatch()
    seen: dict[str, object] = {}

    def on_z(z: float) -> None:
        seen["z"] = z

    def on_xyz(x: float, y: float, z: float) -> None:
        seen["xyz"] = (x, y, z)

    def on_rfid(ok: bool, data) -> None:
        seen["rfid"] = (ok, data)

    def on_tool(data) -> None:
        seen["tool"] = data

    d.register_probe_z(on_z)
    d.register_probe_xyz(on_xyz)
    d.register_rfid(on_rfid)
    d.register_tool_change(on_tool)

    d.handle_text("[PROBE:1.0,2.0,3.0,0.0:1]")
    assert seen.get("z") == 3.0
    assert seen.get("xyz") == (1.0, 2.0, 3.0)

    payload = '{"toolData":[[1,2,3]]}'
    d.handle_text(payload)
    assert "rfid" in seen and "tool" in seen
    _ok("ProductionTestDispatch PROBE/toolData")


def test_suite_registry() -> None:
    from auto_test.suite_registry import (
        CATEGORY_EXPAND_DEFAULT,
        CATEGORY_ORDER,
        HOME_ITEM_NAME,
        MAGAZINE_SUBGROUPS,
        PRESETS,
        REGRESSION_ORDER,
        SUITE_BY_NAME,
        SUITE_ITEM_NAMES,
        SUITE_ITEMS,
        default_run_order,
        validate_presets,
    )

    validate_presets()
    assert len(SUITE_ITEMS) == 36, len(SUITE_ITEMS)
    assert "RFID写入读回校验" in SUITE_BY_NAME
    assert "对刀重复测试" not in SUITE_BY_NAME
    assert "刀库坐标按1号刀换算" in SUITE_BY_NAME
    assert HOME_ITEM_NAME in SUITE_BY_NAME
    assert set(PRESETS) >= {
        "外设冒烟",
        "刀库全套",
        "精度相关",
        "运动安全",
        "5.3换刀分支回归",
        "固件原理回归",
    }
    assert "主轴原理回归" in SUITE_BY_NAME
    assert "5.3换刀过程互锁" in SUITE_BY_NAME
    assert "新回零回抽验证" in SUITE_BY_NAME
    assert "回零原理回归" in SUITE_BY_NAME
    assert "对刀原理回归" in SUITE_BY_NAME
    assert "虎钳原理回归" in SUITE_BY_NAME
    cats = {s.category for s in SUITE_ITEMS}
    assert cats == {"回归", "运动", "精度", "刀库", "探针", "外设"}, cats
    assert set(CATEGORY_EXPAND_DEFAULT) == cats
    assert CATEGORY_ORDER[0] == "回归"
    assert set(REGRESSION_ORDER) == {s.name for s in SUITE_ITEMS if s.category == "回归"}
    assert SUITE_BY_NAME["主轴原理回归"].category == "回归"
    mag_names = [s.name for s in SUITE_ITEMS if s.category == "刀库"]
    flat = [n for _, names in MAGAZINE_SUBGROUPS for n in names]
    assert set(flat) == set(mag_names)
    assert mag_names[:4] == [
        "RFID读取测试",
        "RFID读写测试",
        "RFID擦除测试",
        "装取刀RFID测试",
    ]
    ordered = default_run_order(
        ["行程摸底-X", HOME_ITEM_NAME, "虎钳自动测试"]
    )
    assert ordered[0] == HOME_ITEM_NAME
    assert ordered[1:] == ["行程摸底-X", "虎钳自动测试"]
    assert len(SUITE_ITEM_NAMES) == len(set(SUITE_ITEM_NAMES))
    branch = PRESETS["5.3换刀分支回归"]
    assert branch[0] == HOME_ITEM_NAME
    assert "5.3换刀过程互锁" in branch and "新回零回抽验证" in branch
    assert PRESETS["固件原理回归"] == REGRESSION_ORDER
    _ok("suite_registry 36 items + 回归 category + RFID verify")


def test_registry_wiring_in_runner() -> None:
    src = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    assert "from auto_test.suite_registry import" in src
    assert "SUITE_ITEMS" in src
    assert "MAGAZINE_SUBGROUPS" in src
    assert "CATEGORY_EXPAND_DEFAULT" in src
    assert "CATEGORY_ORDER" in src
    assert "REGRESSION_ORDER" in src
    assert "_ordered_magazine_items" in src
    assert "_ordered_regression_items" in src
    assert "_set_category_checks" in src
    assert "_clear_result_log" in src
    assert "_set_suite_selection_enabled" in src
    assert "_FnReportRunner" in src
    assert "run_toolchange_interlock" in src
    assert "run_homing_principle_auto" in src
    assert "run_vise_principle" in src
    assert "run_tool_setting_principle" in src
    assert "run_rfid_write_verify" in src
    assert "主轴原理回归" in src
    assert "回零原理回归" in src
    assert "RFID写入读回校验" in src
    assert "ToolProbeTestController" not in src
    assert "_MagazineCoordsFromT1Runner" in src
    assert "刀库坐标按1号刀换算" in src
    assert "_fail_fast" in src
    assert "_apply_selected_preset" in src
    assert "_export_results" in src
    assert "_on_client_exchange" in src
    assert "_persist_settings" in src
    assert "default_run_order" in src
    assert '"max_cycles": 3' in (ROOT / "auto_test" / "suite_registry.py").read_text(
        encoding="utf-8"
    )
    assert "次/侧" in src
    assert "RFID写入读回校验" in src
    assert 'item.name in ("装取刀RFID测试", "5.3换刀过程互锁", "RFID写入读回校验")' in src
    assert "M233" in src and "M234" in src
    assert 'build_chip_auger_steps("full_suite")' in src
    _ok("runner wiring: registry/presets/fail-fast/export/regression")


def test_grating_gate_in_runner() -> None:
    src = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    assert "G53重复精度-X" in src and "_grating_scale_reader" in src
    assert "无光栅尺" in src
    _ok("G53/回程间隙 grating gate")


def test_ms_bit_runner_api() -> None:
    from ui.modules.auto_test_runner import (
        _ChipStallRunner,
        _HomeAllRunner,
        _MagazineCoordsFromT1Runner,
        _MsBitCycleRunner,
        _SpindleSpeedRunner,
        _StepListRunner,
        _suite_result_is_pass,
    )

    assert "bit_index" in inspect.signature(_MsBitCycleRunner.__init__).parameters
    assert "steps" in inspect.signature(_StepListRunner.__init__).parameters
    assert hasattr(_HomeAllRunner, "start")
    assert hasattr(_ChipStallRunner, "start")
    assert hasattr(_SpindleSpeedRunner, "start")
    assert hasattr(_MagazineCoordsFromT1Runner, "start")
    assert _suite_result_is_pass("OK")
    assert not _suite_result_is_pass("NG")
    assert not _suite_result_is_pass("TIMEOUT")
    _ok("_MsBitCycleRunner / _StepListRunner / spindle-stall / magazine runners API")


def test_fail_fast_logic() -> None:
    """失败即停：模拟队列截断判定（不启完整 Qt 页）。"""
    from ui.modules.auto_test_runner import _suite_result_is_pass

    history = [
        {"round": 1, "name": "A", "result": "OK"},
        {"round": 1, "name": "B", "result": "NG"},
    ]
    # 若失败即停，后续 C 不应入 history
    assert _suite_result_is_pass(history[0]["result"])
    assert not _suite_result_is_pass(history[1]["result"])
    remaining = ["C", "D"]
    if not _suite_result_is_pass(history[-1]["result"]):
        remaining = []
    assert remaining == []
    _ok("fail-fast queue truncation logic")


def main() -> int:
    test_soft_limit_max_cycles_api()
    test_dispatch_rfid_and_probe()
    test_suite_registry()
    test_registry_wiring_in_runner()
    test_grating_gate_in_runner()
    test_ms_bit_runner_api()
    test_fail_fast_logic()
    print("\nAll auto_test_runner selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
