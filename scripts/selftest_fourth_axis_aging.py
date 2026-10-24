"""离线自测：第四轴快速往返 / 丢步检查。"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


class _FakeAxis:
    """模拟：发令后短暂 Run，再 Idle；支持回程人为丢步。"""

    def __init__(self, *, lose_on_return: float = 0.0) -> None:
        """初始化模拟 A 轴位置、忙态与可选回程丢步。"""
        self.a = 0.0
        self._state = "Idle"
        self._busy_until = 0.0
        self._pending_delta = 0.0
        self.lose_on_return = lose_on_return
        self.sent: list[str] = []

    def send(self, cmd) -> None:
        """测试替身：解析 G91 A 增量并进入短暂 Run。"""
        c = str(cmd)
        self.sent.append(c)
        if "G91 G1 A" not in c or "X" in c or "Y" in c:
            if c.startswith("G91 G1 X") or c.startswith("G91 G1 Y"):
                self._state = "Run"
                self._busy_until = time.time() + 0.02
            return
        m = re.search(r"A(-?\d+(?:\.\d+)?)", c)
        if not m:
            return
        delta = float(m.group(1))
        if delta < 0 and self.lose_on_return:
            delta = delta + self.lose_on_return
        self._pending_delta = delta
        self._state = "Run"
        self._busy_until = time.time() + 0.03

    def _tick(self) -> None:
        """忙时到期后累加角度并回到 Idle。"""
        if self._state == "Run" and time.time() >= self._busy_until:
            self.a += self._pending_delta
            self._pending_delta = 0.0
            self._state = "Idle"

    def query_status(self) -> str:
        """测试替身：返回含 A 轴 MPos 的伪造状态行。"""
        self._tick()
        return f"<{self._state}|MPos:0.000,0.000,0.000,{self.a:.4f}|FS:0,0>"

    def stop_wait(self, sec: float) -> bool:
        """测试替身：短暂休眠且不请求停止。"""
        if sec and sec > 0:
            time.sleep(min(sec, 0.05))
        return False


def test_parse_and_run() -> None:
    """断言角度解析、A±往返、XY 同步且无丢步。"""
    from utils.fourth_axis_aging import (
        parse_a_from_status,
        parse_angle_list,
        run_fourth_axis_aging,
    )

    assert parse_angle_list("360") == [360.0]
    assert parse_angle_list("90, 180;360") == [90.0, 180.0, 360.0]
    assert parse_a_from_status("<Idle|MPos:0.000,0.000,0.000,12.500|FS:0,0>") == 12.5

    axis = _FakeAxis()
    report = run_fourth_axis_aging(
        angles_deg=[5],
        feed_deg_min=20000,
        send=axis.send,
        log=lambda _m: None,
        stop_wait=axis.stop_wait,
        rounds=2,
        dwell_sec=0.0,
        xy_sync=True,
        xy_step_mm=5,
        xy_feed=2000,
        check_lost_steps=True,
        lost_tol_deg=0.05,
        query_status=axis.query_status,
        get_a=lambda: axis.a,
    )
    assert report.ok and report.rounds_done == 2
    assert report.lost_steps == 0
    assert any("G91 G1 A5" in c for c in axis.sent)
    assert any("G91 G1 A-5" in c for c in axis.sent)
    assert any(c.startswith("G91 G1 X") for c in axis.sent)
    _ok("parse + A±5 + XY sync + no lost")


def test_detect_lost_steps() -> None:
    """断言检测到丢步且 fail_on_lost 时立即停。"""
    from utils.fourth_axis_aging import run_fourth_axis_aging

    axis = _FakeAxis(lose_on_return=0.2)
    report = run_fourth_axis_aging(
        angles_deg=[5],
        feed_deg_min=20000,
        send=axis.send,
        log=lambda _m: None,
        stop_wait=axis.stop_wait,
        rounds=5,
        dwell_sec=0.0,
        check_lost_steps=True,
        lost_tol_deg=0.05,
        fail_on_lost=True,
        query_status=axis.query_status,
    )
    assert not report.ok
    assert report.lost_steps >= 1
    assert report.rounds_done == 0
    assert "丢步" in report.detail or report.lost_steps > 0
    _ok("lost-step detection stops when fail_on_lost")


def test_continue_after_lost() -> None:
    """断言丢步后仍跑完轮次但报告失败。"""
    from utils.fourth_axis_aging import run_fourth_axis_aging

    axis = _FakeAxis(lose_on_return=0.2)
    report = run_fourth_axis_aging(
        angles_deg=[5],
        feed_deg_min=20000,
        send=axis.send,
        log=lambda _m: None,
        stop_wait=axis.stop_wait,
        rounds=3,
        dwell_sec=0.0,
        check_lost_steps=True,
        lost_tol_deg=0.05,
        fail_on_lost=False,
        query_status=axis.query_status,
    )
    assert report.rounds_done == 3
    assert report.lost_steps >= 1
    assert not report.ok
    _ok("continue motion after lost steps")


def test_no_false_lost_on_mid_motion() -> None:
    """运动中读到中间角不应判丢步：须等 Idle 稳定。"""
    from utils.fourth_axis_aging import run_fourth_axis_aging

    axis = _FakeAxis()
    # 拉长 Run，模拟加减速过程中 MPos 未到终点
    old_send = axis.send

    def slow_send(cmd):
        """测试替身：拉长 Run，模拟加减速中间角。"""
        old_send(cmd)
        if axis._state == "Run":
            axis._busy_until = time.time() + 0.15

    report = run_fourth_axis_aging(
        angles_deg=[5],
        feed_deg_min=20000,
        send=slow_send,
        log=lambda _m: None,
        stop_wait=axis.stop_wait,
        rounds=1,
        dwell_sec=0.0,
        check_lost_steps=True,
        lost_tol_deg=0.05,
        query_status=axis.query_status,
        get_a=lambda: axis.a,
    )
    assert report.ok and report.lost_steps == 0
    _ok("no false lost while settling")


def test_slow_rpc_does_not_poll_every_segment() -> None:
    """慢 RPC 时短行程不能靠连续点名 ? 才往下走，XY 四段只确认一次。"""
    from utils.fourth_axis_aging import run_fourth_axis_aging

    axis = _FakeAxis()
    calls = {"n": 0}

    def slow_send(cmd) -> None:
        """测试替身：发令本身也要一轮往返。"""
        time.sleep(0.05)
        axis.send(cmd)

    def slow_query() -> str:
        """测试替身：状态查询固定 200ms，模拟网络 / RPC 延时。"""
        calls["n"] += 1
        time.sleep(0.2)
        return axis.query_status()

    logs: list[str] = []
    report = run_fourth_axis_aging(
        angles_deg=[5],
        feed_deg_min=20000,
        send=slow_send,
        log=logs.append,
        stop_wait=axis.stop_wait,
        rounds=1,
        dwell_sec=0.0,
        xy_sync=True,
        xy_step_mm=5,
        xy_feed=2000,
        check_lost_steps=True,
        lost_tol_deg=0.05,
        query_status=slow_query,
        get_a=lambda: axis.a,
    )
    assert report.ok and report.lost_steps == 0, report.summary()
    assert calls["n"] <= 10, calls["n"]
    assert not any("未等到稳定 Idle" in line for line in logs)
    assert any("四段连续下发" in line for line in logs)
    _ok(f"slow rpc queries={calls['n']} <= 10")


def test_position_at_target_settles_while_run() -> None:
    """坐标已经在目标上时，状态字仍是 Run 也算出到位，不能跳过丢步判定。"""
    from utils.fourth_axis_aging import run_fourth_axis_aging

    axis = _FakeAxis()

    def send_arrive(cmd) -> None:
        """发令后坐标立刻到终点，但状态一直报 Run。"""
        axis.send(cmd)
        if axis._state == "Run":
            axis.a += axis._pending_delta
            axis._pending_delta = 0.0
            axis._state = "Run"

    def query_run() -> str:
        """测试替身：只回 Run，模拟 Idle 字晚于坐标。"""
        return f"<Run|MPos:0.000,0.000,0.000,{axis.a:.4f}|FS:0,0>"

    logs: list[str] = []
    report = run_fourth_axis_aging(
        angles_deg=[15],
        feed_deg_min=20000,
        send=send_arrive,
        log=logs.append,
        stop_wait=axis.stop_wait,
        rounds=1,
        dwell_sec=0.0,
        check_lost_steps=True,
        lost_tol_deg=0.05,
        query_status=query_run,
        get_a=lambda: axis.a,
    )
    assert report.ok and report.lost_steps == 0, (report.summary(), logs)
    assert not any("未确认到位" in line for line in logs), logs
    assert any("核对OK" in line for line in logs), logs
    _ok("arrive on MPos while status still Run")


def test_ui_wire() -> None:
    """断言外设页接线且生产测试已去掉第四轴老化。"""
    peri = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "create_fourth_axis_tab" in peri
    assert "检查丢步" in peri
    assert "周期状态" in peri
    prod = (ROOT / "ui" / "modules" / "production_test.py").read_text(encoding="utf-8")
    assert "第四轴快速往返" not in prod
    assert "run_fourth_axis_aging" not in prod
    util = (ROOT / "utils" / "fourth_axis_aging.py").read_text(encoding="utf-8")
    assert "_wait_a_move_settled" in util
    assert "parse_busy_from_status" in util
    assert "peek_status" in util
    serial = (ROOT / "core" / "serial_communication.py").read_text(encoding="utf-8")
    assert "stop_on_status_line" in serial
    main = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert 'cmd_u[:1] in ("G", "M")' in main
    _ok("peripheral + util settle wire; production aging removed")


def main() -> int:
    """运行本文件离线自测。"""
    test_parse_and_run()
    test_detect_lost_steps()
    test_continue_after_lost()
    test_no_false_lost_on_mid_motion()
    test_slow_rpc_does_not_poll_every_segment()
    test_position_at_target_settles_while_run()
    test_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
