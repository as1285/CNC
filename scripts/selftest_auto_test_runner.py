# -*- coding: utf-8 -*-
"""一键自动化（AutoTestRunner）离线自测：注册表、软限位、装取刀、dispatch、外设 MS 位、多轮统计。"""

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


def test_registry_and_tool_change_checkbox() -> None:
    src = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    names = [
        "行程摸底-X",
        "行程摸底-Y",
        "行程摸底-Z",
        "限位触发-XYZ",
        "G53重复精度-X",
        "回程间隙-X",
        "对刀重复测试",
        "RFID读取测试",
        "RFID读写测试",
        "RFID擦除测试",
        "刀库门循环",
        "装取刀RFID测试",
        "Z轴探针往复",
        "分中测试-50x50",
        "XY软限位撞击",
        "全轴回零($H)",
        "主轴刀柄自动测试",
        "主轴转速自动测试",
        "探针自动测试",
        "刀库门自动测试",
        "虎钳自动测试",
        "辅助设备自动测试",
        "排渣螺杆自动测试",
        "排渣螺杆堵转保护",
    ]
    for n in names:
        assert f'_TestItem("{n}"' in src, n
    assert '"max_cycles": 3' in src
    assert '"repeat_count": 10' in src
    assert "_wire_dispatch_handlers" in src
    assert "_inject_machine_params_from_rx" in src
    assert "_MsBitCycleRunner" in src
    assert "_StepListRunner" in src
    assert "_ChipStallRunner" in src
    assert "_SpindleSpeedRunner" in src
    assert "_HomeAllRunner" in src
    assert "_round_history" in src
    assert "次/侧" in src
    assert 'item.name == "装取刀RFID测试"' in src
    assert "h.addWidget(cb)" in src
    assert "M233" in src and "M234" in src
    assert 'build_chip_auger_steps("full_suite")' in src
    _ok("24-item registry + peripherals/homing/multi-round")


def test_grating_gate_in_runner() -> None:
    src = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    assert "G53重复精度-X" in src and "_grating_scale_reader" in src
    assert "无光栅尺" in src
    _ok("G53/回程间隙 grating gate")


def test_ms_bit_runner_api() -> None:
    from ui.modules.auto_test_runner import (
        _ChipStallRunner,
        _HomeAllRunner,
        _MsBitCycleRunner,
        _SpindleSpeedRunner,
        _StepListRunner,
    )

    assert "bit_index" in inspect.signature(_MsBitCycleRunner.__init__).parameters
    assert "steps" in inspect.signature(_StepListRunner.__init__).parameters
    assert hasattr(_HomeAllRunner, "start")
    assert hasattr(_ChipStallRunner, "start")
    assert hasattr(_SpindleSpeedRunner, "start")
    _ok("_MsBitCycleRunner / _StepListRunner / spindle-stall runners API")


def main() -> int:
    test_soft_limit_max_cycles_api()
    test_dispatch_rfid_and_probe()
    test_registry_and_tool_change_checkbox()
    test_grating_gate_in_runner()
    test_ms_bit_runner_api()
    print("\nAll auto_test_runner selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
