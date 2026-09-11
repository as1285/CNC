"""离线自测：松刀 26000 脉冲上限专项逻辑。"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_report_summary() -> None:
    """断言报告 summary 统计。"""
    from utils.unclamp_pulse_limit_auto import UnclampPulseLimitReport

    r = UnclampPulseLimitReport()
    r.add("a", True, "ok")
    assert r.ok
    assert "OK" in r.summary()
    r.add("b", False, "bad")
    assert not r.ok
    assert "NG" in r.summary()
    _ok("report summary")


def test_limit_switch_path_simulate() -> None:
    """模拟限位先触发：松刀快速 CM=0，无 Alarm。"""
    from utils.unclamp_pulse_limit_auto import run_unclamp_pulse_limit_auto

    cm = {"v": 1}
    sent: list[str] = []
    stop = threading.Event()

    def send(cmd):
        """测试替身：M234 立即松。"""
        sent.append(str(cmd))
        if cmd == "M234":
            cm["v"] = 0
        elif cmd == "M233":
            cm["v"] = 1

    def query_ms(_bit):
        return cm["v"]

    def wait_ms(_bit, targets, _timeout):
        if cm["v"] in targets:
            return 0.5
        return -1.0

    report = run_unclamp_pulse_limit_auto(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda sec: stop.wait(sec),
        query_status=lambda: "<Ready|CM:1>",
        query_ms_bit=query_ms,
        wait_ms_bit=wait_ms,
        timeout_sec=60.0,
    )
    assert report.ok, report.rows
    assert "M234" in sent
    assert "M233" in sent
    _ok("limit-switch path simulate")


def test_alarm23_fails() -> None:
    """松刀后出现 Alarm 23 应 FAIL。"""
    from utils.unclamp_pulse_limit_auto import run_unclamp_pulse_limit_auto

    cm = {"v": 1}
    alarm_after_loose = {"v": False}

    def send(cmd):
        """M234 后仍保持紧刀态（模拟失败）。"""
        if cmd == "M234":
            alarm_after_loose["v"] = True
            cm["v"] = 3

    def query_status():
        if alarm_after_loose["v"]:
            return "<Alarm:23|CM:3>"
        return "<Ready|CM:1>"

    def query_ms(_bit):
        return cm["v"]

    def wait_ms(_bit, targets, _timeout):
        if alarm_after_loose["v"]:
            return -1.0
        if cm["v"] in targets:
            return 0.2
        return -1.0

    report = run_unclamp_pulse_limit_auto(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda sec: threading.Event().wait(sec),
        query_status=query_status,
        query_ms_bit=query_ms,
        wait_ms_bit=wait_ms,
        verify_round_trip=False,
    )
    assert not report.ok
    assert any("23" in d and "ALARM" in d.upper() for _, m, d in report.rows if m == "FAIL")
    _ok("alarm 23 fails")


def test_peripheral_ui_wired() -> None:
    """外设主轴页应挂载松刀26000上限入口。"""
    src = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "松刀26000上限" in src
    assert "unclamp26000" in src
    assert "_start_unclamp_pulse_limit_auto_test" in src
    assert "run_unclamp_pulse_limit_auto" in src
    _ok("peripheral UI wired")


def main() -> None:
    """跑全部松刀脉冲上限自测。"""
    test_report_summary()
    test_limit_switch_path_simulate()
    test_alarm23_fails()
    test_peripheral_ui_wired()
    print("\nAll unclamp_pulse_limit selftests passed.")


if __name__ == "__main__":
    raise SystemExit(main())
