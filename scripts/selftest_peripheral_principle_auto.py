"""离线自测：外设各模块原理回归。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    print(f"[PASS] {msg}")


def test_module_meta() -> None:
    from utils.peripheral_principle_auto import MODULE_META, RUNNERS

    for mid in (
        "fourth_axis",
        "magazine",
        "tool_setting",
        "vise",
        "aux",
        "chip_auger",
    ):
        assert mid in MODULE_META and mid in RUNNERS
    _ok("module meta + runners")


def test_aux_simulate() -> None:
    from utils.peripheral_principle_auto import run_aux_principle

    bits = {5: 0, 6: 0, 30: 0, 31: 0}  # L AF C B

    def send(cmd):
        c = str(cmd)
        if c == "M138":
            bits[5] = 1
        elif c == "M139":
            bits[5] = 0
        elif c == "M7":
            bits[30] = 1
        elif c == "M9":
            bits[30] = 0
        elif c == "M102":
            bits[6] = 1
        elif c == "M103":
            bits[6] = 0
        elif c == "M104":
            bits[31] = 1
        elif c == "M107":
            bits[31] = 0

    report = run_aux_principle(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=lambda: "<Ready|MPos:0,0,0>",
        query_ms_bit=lambda i: bits.get(i),
        hold_sec=0.01,
    )
    assert any(m == "PASS" for _, m, _ in report.rows)
    _ok("aux principle simulate")


def test_magazine_offline_skip() -> None:
    from utils.peripheral_principle_auto import run_magazine_principle

    report = run_magazine_principle(
        send=lambda _c: None,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=lambda: "[magazine_tool-version:0.0.0]",
        query_ms_bit=lambda _i: 0,
        wait_ms_bit=lambda *_a: -1.0,
    )
    assert any(m == "SKIP" for _, m, _ in report.rows)
    _ok("magazine offline skip")


def test_tool_setting_reads_t_response() -> None:
    from utils.peripheral_principle_auto import run_tool_setting_principle

    t_payload = (
        b"$210=1.0\n$211=2.0\n$212=3.0\n"
        b"$228=1.0\n$229=2.0\n$230=3.0\n"
        b"$213=4.0\n"
    )
    calls: list[str] = []

    def send(cmd):
        calls.append(str(cmd))
        if str(cmd) == "$T":
            return t_payload
        return b"ok"

    report = run_tool_setting_principle(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=lambda: "",
    )
    assert any(m == "PASS" for _, m, _ in report.rows), report.rows
    assert calls.count("$T") >= 1
    _ok("tool_setting $T parse + convert")


def test_ui_wire() -> None:
    peri = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "_add_principle_bar" in peri
    assert "_start_peripheral_principle" in peri
    for mid in (
        '"fourth_axis"',
        '"magazine"',
        '"tool_setting"',
        '"vise"',
        '"aux"',
        '"chip_auger"',
    ):
        assert mid in peri
    _ok("peripheral_test principle bars")


def main() -> int:
    test_module_meta()
    test_aux_simulate()
    test_magazine_offline_skip()
    test_tool_setting_reads_t_response()
    test_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
