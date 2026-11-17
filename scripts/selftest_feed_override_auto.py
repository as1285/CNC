"""离线自测：进给倍率自动测试的方向选择与运动中校验。"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_plan_direction() -> None:
    """机械坐标靠近 0 向左，靠近负向行程尽头向右，两侧都不够则不动。"""
    from utils.feed_override_auto import plan_x_move

    left = plan_x_move(0.0, 100.0, 300.0)
    assert left.ok and left.direction == "向左" and left.delta_mm == -100.0
    assert abs(left.target_x - (-100.0)) < 1e-6

    right = plan_x_move(-250.0, 100.0, 300.0)
    assert right.ok and right.direction == "向右" and right.delta_mm == 100.0
    assert abs(right.target_x - (-150.0)) < 1e-6

    tie = plan_x_move(-150.0, 100.0, 300.0)
    assert tie.ok and tie.direction == "向右"

    blocked = plan_x_move(-10.0, 100.0, 50.0)
    assert not blocked.ok and blocked.delta_mm == 0.0

    unknown = plan_x_move(0.0, 100.0, None)
    assert unknown.ok and unknown.direction == "向左"
    deep = plan_x_move(-180.0, 100.0, None)
    assert deep.ok and deep.direction == "向右"
    full = plan_x_move(-200.0, 200.0, None)
    assert full.ok and full.direction == "向右" and abs(full.target_x) < 1e-6
    forced_left = plan_x_move(-150.0, 100.0, 300.0, prefer="向左")
    assert forced_left.ok and forced_left.direction == "向左"
    fallback = plan_x_move(0.0, 100.0, 300.0, prefer="向右")
    assert fallback.ok and fallback.direction == "向左" and "指定向右" in fallback.detail
    _ok("plan x direction")


def test_parse_status_fields() -> None:
    """FR/FB/FS/MPos/$130 解析。"""
    from utils.feed_override_auto import (
        feed_override_realtime_byte,
        merge_status,
        parse_feed_override_pct,
        parse_fs_feed,
        parse_mpos_x,
        parse_x_max_travel,
    )

    assert feed_override_realtime_byte(50) == bytes([0xC5])
    assert feed_override_realtime_byte(100) == bytes([0xCA])
    assert feed_override_realtime_byte(150) == bytes([0xCF])
    assert feed_override_realtime_byte(80) == bytes([0xC8])
    text = "<Ready|MPos:-20.500,1,2,0|FR:80|FS:240,0>"
    data = merge_status(text)
    assert parse_mpos_x(data) == -20.5
    assert parse_feed_override_pct(data) == 80
    assert parse_fs_feed(data) == 240
    both = merge_status("<Ready|MPos:0,0,0|FR:100|FB:50|FS:1,0>")
    assert parse_feed_override_pct(both) == 50
    assert parse_x_max_travel("$130=240.000\nok") == 240.0
    assert parse_x_max_travel("ok") is None
    _ok("parse status")


def _run_with(
    mpos: float,
    travel: float,
    *,
    fs_scale: float = 1.0,
    feed: float = 300.0,
    idle_after: int = 80,
    cycles: int = 1,
):
    """用脚本状态机跑一遍自动测试。fs_scale=0 时实际进给始终为 0。"""
    from utils.feed_override_auto import run_feed_override_auto

    state = {
        "x": mpos,
        "target": mpos,
        "fr": 100,
        "moving": False,
        "polls": 0,
        "feed": feed,
    }
    sent: list[object] = []

    def send(cmd):
        """记录指令，并按 G53 / 实时字节更新替身状态。"""
        sent.append(cmd if isinstance(cmd, str) else bytes(cmd))
        if isinstance(cmd, (bytes, bytearray)):
            byte = cmd[0]
            if 0xC0 <= byte <= 0xCF:
                state["fr"] = (byte - 0xC0) * 10
            return b"ok"
        text = str(cmd)
        if text.strip() == "$130":
            return f"$130={travel:.3f}\nok".encode()
        match = re.search(r"X([-+]?\d+(?:\.\d+)?)", text)
        if match and "G53" in text:
            state["target"] = float(match.group(1))
            feed_m = re.search(r"F([-+]?\d+(?:\.\d+)?)", text)
            if feed_m:
                state["feed"] = float(feed_m.group(1))
            state["moving"] = True
            state["polls"] = 0
        return b"ok"

    def query() -> str:
        """运动若干次点名后回到目标点 Ready。"""
        if state["moving"]:
            state["polls"] += 1
            if state["polls"] > idle_after:
                state["moving"] = False
                state["x"] = state["target"]
            else:
                fs = state["feed"] * state["fr"] / 100.0 * fs_scale
                return (
                    f"<Moving|MPos:{state['x']:.4f},0,0,0|"
                    f"FR:{state['fr']}|FS:{fs:.1f},0>"
                )
        return f"<Ready|MPos:{state['x']:.4f},0,0,0|FR:{state['fr']}|FS:0,0>"

    holds: list[float] = []

    def stop_wait(sec: float) -> bool:
        """记下不少于 0.5 秒的保持，测试里不等待。"""
        if sec >= 0.5:
            holds.append(sec)
        return False

    logs: list[str] = []
    report = run_feed_override_auto(
        send=send,
        log=logs.append,
        stop_wait=stop_wait,
        query_status=query,
        distance_mm=100.0,
        feed_mm_min=feed,
        cycles=cycles,
    )
    return report, sent, logs, holds


def test_run_moves_left_and_checks_override() -> None:
    """X=0、$130=300 时去程向左 100、回程回到 0；每程 10%～150% 保持约 1 秒。"""
    from utils.feed_override_auto import DEFAULT_FEED_OVERRIDE_PCTS, coerce_cycles

    assert coerce_cycles(0) == 1
    assert coerce_cycles("x") == 1
    assert coerce_cycles(5000) == 999
    report, sent, logs, holds = _run_with(0.0, 300.0)
    assert report.ok, (report.detail, logs)
    assert report.direction == "来回"
    assert report.cycles == 1
    assert report.checks_ok == 2 * (len(DEFAULT_FEED_OVERRIDE_PCTS) + 1)
    assert DEFAULT_FEED_OVERRIDE_PCTS[0] == 10
    assert DEFAULT_FEED_OVERRIDE_PCTS[-1] == 150
    assert 0 not in DEFAULT_FEED_OVERRIDE_PCTS
    assert len(holds) == 2 * len(DEFAULT_FEED_OVERRIDE_PCTS)
    assert all(0.8 <= sec <= 1.05 for sec in holds)
    text_cmds = [c for c in sent if isinstance(c, str) and "G53" in c]
    assert len(text_cmds) == 2, text_cmds
    assert "G53 G90 G1 X-100.0000" in text_cmds[0]
    assert "G53 G90 G1 X0.0000" in text_cmds[1]
    blobs = [c for c in sent if isinstance(c, bytes)]
    assert bytes([0xC0]) not in blobs
    assert blobs.count(bytes([0xC1])) == 2
    assert blobs.count(bytes([0xCF])) == 2
    assert blobs[-1] == bytes([0xCA])
    assert bytes([0x19]) not in blobs
    assert any("向左" in line for line in logs)
    assert any("回程" in line for line in logs)
    _ok("run left and verify")


def test_run_repeats_round_trips() -> None:
    """次数 2 时去、回各两趟。"""
    from utils.feed_override_auto import DEFAULT_FEED_OVERRIDE_PCTS

    report, sent, _logs, _holds = _run_with(0.0, 300.0, cycles=2)
    assert report.ok, report.detail
    assert report.cycles == 2
    moves = [c for c in sent if isinstance(c, str) and "G53" in c]
    assert [round(float(c.split("X", 1)[1].split()[0]), 3) for c in moves] == [
        -100.0,
        0.0,
        -100.0,
        0.0,
    ]
    assert report.checks_ok == 4 * (len(DEFAULT_FEED_OVERRIDE_PCTS) + 1)
    _ok("two round trips")


def test_run_reverses_when_segment_ends() -> None:
    """一程还没测完就到位时，换向把剩余档位测完。"""
    report, sent, logs, _holds = _run_with(0.0, 300.0, idle_after=8)
    assert report.ok, (report.detail, logs[-8:])
    moves = [c for c in sent if isinstance(c, str) and "G53" in c]
    assert len(moves) > 2, moves
    assert any("换向" in line for line in logs)
    _ok("reverse to finish leg")


def test_run_refuses_short_travel() -> None:
    """两侧剩余都不够 100 mm 时不发 G53。"""
    report, sent, _logs, _holds = _run_with(-10.0, 50.0)
    assert not report.ok
    assert report.detail.startswith("FAIL")
    assert not any(isinstance(c, str) and "G53" in c for c in sent)
    assert not any(c == bytes([0x19]) for c in sent)
    _ok("refuse short travel")


def test_run_fails_when_feed_does_not_follow() -> None:
    """实际进给不随倍率变化时判失败，并缓停。"""
    report, sent, _logs, _holds = _run_with(0.0, 300.0, fs_scale=0.0)
    assert not report.ok
    assert report.checks_fail >= 1
    assert bytes([0x19]) in [c for c in sent if isinstance(c, bytes)]
    _ok("fs mismatch fails")


def test_ui_wire() -> None:
    """外设页倍率区已挂上开始/停止。"""
    peri = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "_start_feed_override_auto" in peri
    assert "_stop_feed_override_auto" in peri
    assert "_feed_ov_cycles" in peri
    assert "MAX_DISTANCE_MM" in peri
    assert "10% 到 150%" in peri
    assert "1 次 = 去程 + 回程" in peri
    spec = (ROOT / "CNC4TestTool.spec").read_text(encoding="utf-8")
    assert "utils.feed_override_auto" in spec
    _ok("ui wire")


def main() -> int:
    """运行本文件离线自测。"""
    test_plan_direction()
    test_parse_status_fields()
    test_run_moves_left_and_checks_override()
    test_run_repeats_round_trips()
    test_run_reverses_when_segment_ends()
    test_run_refuses_short_travel()
    test_run_fails_when_feed_does_not_follow()
    test_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
