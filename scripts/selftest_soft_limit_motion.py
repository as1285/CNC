# -*- coding: utf-8 -*-
"""离线自测：软限位功能测目标计算、超程判定与模拟流程。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_targets() -> None:
    """断言负向行程内/超程目标。"""
    from utils.soft_limit_motion import axis_soft_limit_targets

    t = axis_soft_limit_targets(240.0, margin=5.0, overshoot=2.0)
    assert abs(t["in_range"] + 235.0) < 1e-6
    assert abs(t["safe"] + 5.0) < 1e-6
    assert abs(t["overshoot"] + 242.0) < 1e-6
    z = axis_soft_limit_targets(127.0, margin=5.0, overshoot=2.0)
    assert abs(z["in_range"] + 122.0) < 1e-6
    assert abs(z["overshoot"] + 129.0) < 1e-6
    _ok("axis_soft_limit_targets")


def test_judge() -> None:
    """断言行程内到位与超程 Alarm 2 位置保留。"""
    from utils.soft_limit_motion import judge_in_range, judge_overshoot

    assert judge_in_range(-235.1, -235.0)
    assert not judge_in_range(-200.0, -235.0)
    assert not judge_in_range(None, -235.0)
    ok, _ = judge_overshoot(2, -5.0, overshoot_target=-242.0, before=-5.0)
    assert ok
    bad_alarm, why = judge_overshoot(1, -5.0, overshoot_target=-242.0, before=-5.0)
    assert not bad_alarm and "Alarm:2" in why
    reached, _ = judge_overshoot(2, -242.0, overshoot_target=-242.0, before=-5.0)
    assert not reached
    moved, _ = judge_overshoot(2, -20.0, overshoot_target=-242.0, before=-5.0)
    assert not moved
    _ok("judge in-range / overshoot")


def test_run_soft_limit_motion_sim() -> None:
    """模拟 $$ / $20 / G53：行程内到位，超程回 Alarm 2。"""
    from utils.soft_limit_motion import run_soft_limit_motion_auto

    sent: list[str] = []
    pos = {"X": 0.0, "Y": 0.0, "Z": 0.0}
    alarm = {"code": None}
    phase = {"n": 0}

    def send(cmd):
        """测试替身：记录指令并按软限位规则改内部状态。"""
        text = str(cmd)
        sent.append(text)
        if text == "$$":
            return "$20=0\n$22=1\n$130=240.000\n$131=206.000\n$132=127.000\nok\n"
        if text == "$20=1":
            return "ok"
        if text == "$20=0":
            return "ok"
        if text == "$X":
            alarm["code"] = None
            return "ok"
        if text.startswith("G53") and "X-" in text:
            val = float(text.split("X", 1)[1].split()[0])
            if val < -240.0:
                alarm["code"] = 2
                return "ALARM:2"
            pos["X"] = val
            return "ok"
        if text.startswith("G53") and "Y-" in text:
            val = float(text.split("Y", 1)[1].split()[0])
            if val < -206.0:
                alarm["code"] = 2
                return "ALARM:2"
            pos["Y"] = val
            return "ok"
        if text.startswith("G53") and "Z-" in text:
            val = float(text.split("Z", 1)[1].split()[0])
            if val < -127.0:
                alarm["code"] = 2
                return "ALARM:2"
            pos["Z"] = val
            return "ok"
        return "ok"

    def query():
        """测试替身：给出 Idle 或 Alarm 状态行。"""
        phase["n"] += 1
        mpos = f"{pos['X']:.3f},{pos['Y']:.3f},{pos['Z']:.3f}"
        if alarm["code"] == 2:
            return f"<Alarm:2|MPos:{mpos}|H:1>"
        if phase["n"] % 3 == 1:
            return f"<Moving|MPos:{mpos}|H:1>"
        return f"<Ready|MPos:{mpos}|H:1>"

    report = run_soft_limit_motion_auto(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=query,
        axes=("X", "Y", "Z"),
        feed=1000.0,
        margin=5.0,
        overshoot=2.0,
        restore_soft_limit=True,
        home_if_needed=False,
    )
    assert any(c == "$20=1" for c in sent), sent
    assert any(c == "$20=0" for c in sent), sent
    assert any("G53" in c and "X-235" in c for c in sent), sent
    assert any("G53" in c and "X-242" in c for c in sent), sent
    names = {n: m for n, m, _d in report.rows}
    assert names.get("$22回零使能") == "PASS"
    assert names.get("X行程内运动") == "PASS"
    assert names.get("X超程软限位") == "PASS"
    assert names.get("Y超程软限位") == "PASS"
    assert names.get("Z超程软限位") == "PASS"
    assert report.ok
    _ok("run_soft_limit_motion_auto simulated XYZ")


def test_reject_without_homing_enable() -> None:
    """$22=0 时应直接失败，不下发 $20=1。"""
    from utils.soft_limit_motion import run_soft_limit_motion_auto

    sent: list[str] = []

    def send(cmd):
        """测试替身：$$ 回报未开回零。"""
        sent.append(str(cmd))
        if cmd == "$$":
            return "$20=0\n$22=0\n$130=240\n$131=206\n$132=127\n"
        return "ok"

    report = run_soft_limit_motion_auto(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=lambda: "<Ready|MPos:0,0,0|H:0>",
        axes=("X",),
        home_if_needed=False,
    )
    assert "$20=1" not in sent
    assert any(n == "$22回零使能" and m == "FAIL" for n, m, _d in report.rows)
    _ok("$22=0 rejects soft limit test")


def test_homing_ui_wire() -> None:
    """断言回零页挂上软限位功能测。"""
    src = (ROOT / "ui" / "modules" / "homing_test.py").read_text(encoding="utf-8")
    for needle in (
        "软限位功能测",
        "_start_soft_limit_motion",
        "run_soft_limit_motion_auto",
        "开始软限位测",
        "测完恢复$20",
    ):
        assert needle in src, needle
    _ok("homing_test soft-limit UI wired")


def main() -> int:
    """运行本文件离线自测。"""
    test_targets()
    test_judge()
    test_run_soft_limit_motion_sim()
    test_reject_without_homing_enable()
    test_homing_ui_wire()
    print("\nAll soft_limit_motion selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
