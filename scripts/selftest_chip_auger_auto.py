"""离线自测：排渣螺杆多场景自动测试步骤构建。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_scenario_catalog() -> None:
    """断言排渣螺杆场景目录含 full_suite 等项。"""
    from utils.chip_auger_auto_scenarios import SCENARIO_META, SCENARIO_TITLE

    assert len(SCENARIO_META) >= 6
    assert "full_suite" in SCENARIO_TITLE
    assert "dir_switch_safe" in SCENARIO_TITLE
    _ok(f"scenario catalog count={len(SCENARIO_META)}")


def test_build_steps_cover_commands() -> None:
    """断言各场景步骤覆盖启停、换向、转速与实时指令。"""
    from utils.chip_auger_auto_scenarios import build_chip_auger_steps, format_cmd_for_log

    basic = build_chip_auger_steps("basic_on_off")
    assert any(c == "M128.100" for _, c in basic)
    assert any(c == "M129" for _, c in basic)

    safe = build_chip_auger_steps("dir_switch_safe", screw_keys=["front"])
    cmds = [c for _, c in safe if c]
    assert "M235" in cmds and "M236" in cmds
    # 先停再切：正转开后先关再反转
    text = " ".join(str(c) for c in cmds)
    assert text.index("M235") < text.index("M128.100") < text.index("M129") < text.index("M236")

    speed = build_chip_auger_steps("speed_steps", screw_keys=["left"])
    scmds = [c for _, c in speed if isinstance(c, str)]
    assert "M130.000" in scmds and "M130.050" in scmds and "M130.100" in scmds

    rt = build_chip_auger_steps("realtime", screw_keys=["right"], append_close_all=False)
    assert any(isinstance(c, bytes) and c == bytes([0xBF]) for _, c in rt)
    assert any(isinstance(c, bytes) and c == bytes([0xE3]) for _, c in rt)

    mixed = build_chip_auger_steps(
        "mixed_queue_rt",
        screw_keys=["front"],
        speed_fn=lambda _m: "M128.050",
        append_close_all=False,
    )
    mixed_cmds = [c for _, c in mixed]
    assert "M128.100" in mixed_cmds
    assert "M128.050" not in mixed_cmds
    assert any(isinstance(c, bytes) and c == bytes([0xBB]) for c in mixed_cmds)

    suite = build_chip_auger_steps("full_suite")
    assert len(suite) > 40
    assert any(label.startswith("──") for label, _ in suite)
    assert format_cmd_for_log(bytes([0xBB])) == "0xBB"
    _ok(f"step builders ok suite_steps={len(suite)}")


def test_peripheral_and_runner_wire() -> None:
    """断言外设页与 runner/注册表已接线螺杆多场景，堵转面板已去掉。"""
    peri = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "build_chip_auger_steps" in peri
    assert "螺杆自动测试（多场景）" in peri
    assert "_chip_screw_auto_scenario" in peri
    assert "_chip_screw_auto_param_tip" in peri
    assert "堵转保护自动测试" not in peri
    assert "_start_chip_stall_auto_test" not in peri
    aux_fn = peri.split("def _start_aux_auto_test", 1)[1].split("def _stop_chip_screw_auto_test", 1)[0]
    assert "result_log" in aux_fn
    assert "quick_debug_ui=False" in aux_fn

    from ui.modules.suite.wiring import FACTORIES
    from utils.suite_registry import SUITE_BY_NAME

    assert SUITE_BY_NAME["排渣螺杆自动测试"].start_kw == {"cycles": 1, "scenario": "full_suite"}
    assert "排渣螺杆自动测试" in FACTORIES
    _ok("peripheral + runner wiring")


def main() -> int:
    """运行本文件离线自测。"""
    test_scenario_catalog()
    test_build_steps_cover_commands()
    test_peripheral_and_runner_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
