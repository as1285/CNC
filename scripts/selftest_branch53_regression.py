"""离线自测：5.3 换刀分支回归工具函数与预设注册。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    print(f"[PASS] {msg}")


def test_interlock_simulate() -> None:
    from utils.branch53_regression_auto import run_toolchange_interlock

    sent: list[str] = []
    state = {"n": 0}

    def query():
        state["n"] += 1
        if state["n"] < 4:
            return "<Moving|MPos:0,0,0>"
        return "<Ready|MPos:0,0,0>"

    def send(cmd):
        if isinstance(cmd, (bytes, bytearray)):
            sent.append(" ".join(f"0x{b:02X}" for b in cmd))
        else:
            sent.append(str(cmd))

    report = run_toolchange_interlock(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=query,
        tool_no=2,
    )
    assert "T2" in sent
    assert "M7" in sent and "M234" in sent
    assert any(r[1] == "PASS" for r in report.rows)
    _ok("toolchange interlock simulate")


def test_alarm23_simulate() -> None:
    from utils.branch53_regression_auto import run_spindle_gate_alarm23

    def query():
        return "<Alarm:23|MPos:0,0,0>"

    report = run_spindle_gate_alarm23(
        send=lambda _c: None,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=query,
    )
    assert any(n == "M03→Alarm:23" and m == "PASS" for n, m, _ in report.rows)
    _ok("alarm23 simulate")


def test_preset_registered() -> None:
    from auto_test.suite_registry import PRESETS, SUITE_BY_NAME, validate_presets

    validate_presets()
    assert "5.3换刀分支回归" in PRESETS
    for name in PRESETS["5.3换刀分支回归"]:
        assert name in SUITE_BY_NAME, name
    _ok("5.3 preset registered")


def main() -> int:
    test_interlock_simulate()
    test_alarm23_simulate()
    test_preset_registered()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
