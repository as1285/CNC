"""离线自测：外设各模块原理回归。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_module_meta() -> None:
    """断言外设原理模块 META 与 RUNNERS 对齐。"""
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
    """断言辅助设备原理模拟有 PASS 行。"""
    from utils.peripheral_principle_auto import run_aux_principle

    bits = {5: 0, 6: 0}  # L AF
    sent: list[str] = []

    def send(cmd):
        """测试替身：按指令翻转伪造 MS 位。"""
        c = str(cmd)
        sent.append(c)
        if c == "M138":
            bits[5] = 1
        elif c == "M139":
            bits[5] = 0
        elif c == "M102":
            bits[6] = 1
        elif c == "M103":
            bits[6] = 0

    report = run_aux_principle(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=lambda: "<Ready|MPos:0,0,0>",
        query_ms_bit=lambda i: bits.get(i),
        hold_sec=0.01,
    )
    assert any(m == "PASS" for _, m, _ in report.rows)
    blocked = {"M7", "M8", "M9", "M104", "M105", "M106", "M107", "M113", "M114"}
    assert blocked.isdisjoint(sent), sent
    _ok("aux principle simulate")


def test_magazine_offline_skip() -> None:
    """断言刀库离线（版本 0.0.0）记 SKIP。"""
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
    """断言对刀原理能解析 $T 回包。"""
    from utils.peripheral_principle_auto import run_tool_setting_principle

    t_payload = (
        b"$210=1.0\n$211=2.0\n$212=3.0\n"
        b"$228=1.0\n$229=2.0\n$230=3.0\n"
        b"$213=4.0\n"
    )
    calls: list[str] = []

    def send(cmd):
        """测试替身：$T 返回刀库坐标载荷。"""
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


def test_chip_auger_principle_simulate() -> None:
    """断言三螺杆原理模拟发出正反转指令且有 PASS。"""
    from utils.peripheral_principle_auto import run_chip_auger_principle

    # MS: FSW LSW RSW at index 20-22 (0-based in string)
    ms = ["0"] * 40
    state: dict[str, int] = {"front": 0, "left": 0, "right": 0}
    bit = {"front": 20, "left": 21, "right": 22}
    sent: list[str] = []

    def _sync_ms() -> None:
        """把螺杆状态写回伪造 MS 串。"""
        for key, idx in bit.items():
            ms[idx] = str(state[key])

    def send(cmd):
        """测试替身：按指令更新螺杆转向状态。"""
        c = str(cmd) if not isinstance(cmd, (bytes, bytearray)) else ""
        if isinstance(cmd, (bytes, bytearray)):
            sent.append("bytes")
            return None
        sent.append(c)
        if c.startswith("M235"):
            state["front"] = 1
        elif c.startswith("M236"):
            state["front"] = 2
        elif c.startswith("M237"):
            state["left"] = 1
        elif c.startswith("M238"):
            state["left"] = 2
        elif c.startswith("M239"):
            state["right"] = 1
        elif c.startswith("M240"):
            state["right"] = 2
        elif c.startswith("M128."):
            state["front"] = state["front"] or 1
        elif c == "M129":
            state["front"] = 0
        elif c.startswith("M130."):
            state["left"] = state["left"] or 1
        elif c == "M131":
            state["left"] = 0
        elif c.startswith("M132."):
            state["right"] = state["right"] or 1
        elif c == "M133":
            state["right"] = 0
        _sync_ms()
        return None

    def query_ms(i: int) -> int | None:
        """测试替身：按位返回伪造 MS 值。"""
        _sync_ms()
        if i < 0 or i >= len(ms):
            return None
        return int(ms[i])

    report = run_chip_auger_principle(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=lambda: "<Ready|MS:" + "".join(ms) + ">",
        query_ms_bit=query_ms,
        run_sec=0.01,
    )
    assert any(r[1] == "PASS" for r in report.rows), report.rows
    assert "M235" in sent and "M237" in sent and "M239" in sent
    _ok("chip auger principle multi-screw simulate")


def test_ui_wire() -> None:
    """断言外设页各模块原理回归条已接线。刀库和虎钳页不再放原理回归条。"""
    peri = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "_add_principle_bar" in peri
    assert "_start_peripheral_principle" in peri
    assert "vise_cycle_cmds" in peri
    assert "vise_closed_loop" in peri
    for mid in (
        '"tool_setting"',
        '"chip_auger"',
    ):
        assert mid in peri
    assert '_add_principle_bar(layout, "vise")' not in peri
    assert '_add_principle_bar(lay, "fourth_axis")' not in peri
    assert '_add_principle_bar(tab_layout, "aux"' not in peri
    assert '_add_principle_bar(lay, "magazine")' not in peri
    _ok("peripheral_test principle bars")


def main() -> int:
    """运行本文件离线自测。"""
    test_module_meta()
    test_aux_simulate()
    test_magazine_offline_skip()
    test_tool_setting_reads_t_response()
    test_chip_auger_principle_simulate()
    test_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
