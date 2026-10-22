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
    from utils.chip_auger_auto_scenarios import SCENARIO_IDS, SCENARIO_META, SCENARIO_TITLE

    assert len(SCENARIO_META) >= 6
    assert "full_suite" in SCENARIO_IDS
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

    runner = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    registry = (ROOT / "suite_registry.py").read_text(encoding="utf-8")
    assert 'build_chip_auger_steps("full_suite")' in runner
    assert '排渣螺杆自动测试", "外设测试", {"cycles": 1}' in registry or (
        '"cycles": 1' in registry and "排渣螺杆自动测试" in registry
    )
    assert "排渣螺杆堵转保护" not in runner and "排渣螺杆堵转保护" not in registry
    assert "_ChipStallRunner" not in runner
    _ok("peripheral + runner wiring")


def test_stall_specs_and_simulate() -> None:
    """断言堵转规格并模拟三次反转恢复序列。"""
    from utils.chip_auger_stall_test import (
        MAX_RECOVER_TRIES,
        REVERSE_HOLD_SEC,
        STALL_SPECS,
        parse_ms_fields_from_status,
        run_simulate_recover,
        stall_spec_summary,
    )

    assert STALL_SPECS["front"]["normal_hz"] == 1300
    assert STALL_SPECS["front"]["stall_hz"] == 1000
    assert STALL_SPECS["front"]["window_sec"] == 35.0
    assert STALL_SPECS["left"]["normal_hz"] == 600
    assert STALL_SPECS["left"]["stall_hz"] == 500
    assert STALL_SPECS["right"]["window_sec"] == 20.0
    assert REVERSE_HOLD_SEC == 3.0
    assert MAX_RECOVER_TRIES == 3
    assert "500Hz" in stall_spec_summary()

    sent: list[str] = []

    def send(cmd):
        """测试替身：记录发出的指令。"""
        sent.append(cmd if isinstance(cmd, str) else repr(cmd))

    report = run_simulate_recover(
        ["front"],
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_ms=lambda: {"FSW": 0, "FSS": 0},
    )
    assert report.ok
    assert report.results[0].verdict == "PASS_SIM"
    assert report.results[0].recover_count == 3
    assert "M236" in sent and "M235" in sent and "M129" in sent
    # 反转保持不应被跳过：至少有开(反转)指令
    assert any("M128." in c for c in sent)

    ms = parse_ms_fields_from_status("<Ready|MS:000000000000000000001200>")
    assert ms is not None
    assert ms.get("FSW") == 1
    assert ms.get("LSW") == 2
    _ok("stall specs + simulate sequence")


def main() -> int:
    """运行本文件离线自测。"""
    test_scenario_catalog()
    test_build_steps_cover_commands()
    test_peripheral_and_runner_wire()
    test_stall_specs_and_simulate()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
