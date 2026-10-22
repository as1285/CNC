"""离线自测：主轴转速自动测试场景构建。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_parse_and_run_simulate() -> None:
    """断言转速列表解析及启停 / 倍率 / XYZ 同步模拟。"""
    from utils.spindle_speed_auto import (
        OVERRIDE_PCTS,
        START_STOP_RPM_MAX,
        START_STOP_RPM_MIN,
        parse_s_from_status,
        parse_speed_list,
        run_spindle_speed_auto,
    )

    assert parse_speed_list("1000, 3000;6000") == [1000, 3000, 6000]
    assert parse_s_from_status("<Ready|MPos:0,0,0|S:311.0|FS:0,0>") == "311.0"
    assert len(OVERRIDE_PCTS) == 8
    assert START_STOP_RPM_MIN == 100 and START_STOP_RPM_MAX == 18000

    sent: list[str] = []

    def send(cmd):
        """测试替身：记录文本或实时字节指令。"""
        if isinstance(cmd, (bytes, bytearray)):
            sent.append(" ".join(f"0x{b:02X}" for b in cmd))
        else:
            sent.append(str(cmd))

    report = run_spindle_speed_auto(
        "start_stop",
        base_rpm=311,
        speed_steps=[1000],
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        rounds=5,
        hold_sec=0.01,
        gap_sec=0.01,
    )
    assert report.ok and report.rounds_done == 5
    assert "M05" in sent
    m03 = [c for c in sent if c.startswith("M03 S")]
    assert len(m03) == 5
    for c in m03:
        rpm = int(c.split("S", 1)[1])
        assert START_STOP_RPM_MIN <= rpm <= START_STOP_RPM_MAX

    sent.clear()
    report2 = run_spindle_speed_auto(
        "override_realtime",
        base_rpm=1000,
        speed_steps=[],
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        rounds=1,
        hold_sec=0.01,
        gap_sec=0.01,
        xy_sync=False,
    )
    assert report2.ok
    assert "0xD0" in sent and "0xD7" in sent

    sent.clear()
    report3 = run_spindle_speed_auto(
        "override_queue",
        base_rpm=1000,
        speed_steps=[],
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        rounds=1,
        hold_sec=0.01,
        gap_sec=0.01,
        xy_sync=True,
        xy_step_mm=5,
        xy_feed=2000,
    )
    assert report3.ok
    assert "M225" in sent and "M232" in sent
    assert any(c.startswith("G91 G1 X") for c in sent)
    assert any(c.startswith("G91 G1 Y") for c in sent)
    assert any(c.startswith("G91 G1 Z") for c in sent)

    sent.clear()
    report4 = run_spindle_speed_auto(
        "override_queue",
        base_rpm=1000,
        speed_steps=[],
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        rounds=1,
        hold_sec=0.01,
        gap_sec=0.01,
        xy_sync=False,
    )
    assert report4.ok
    assert any(c.startswith("G91 G1 Z") for c in sent), "override 须强制 XYZ"
    _ok("parse + start_stop + override + XYZ sync")


def test_m05_waits_until_stopped_then_3s() -> None:
    """M05 后须见到停稳，再等待 3 秒，才发下一档。"""
    from utils.spindle_speed_auto import (
        SPINDLE_STOP_SETTLE_SEC,
        run_spindle_speed_auto,
        spindle_reported_stopped,
    )

    assert not spindle_reported_stopped("<Run|S:1000|M:3|FS:0,800>")
    assert spindle_reported_stopped("<Run|S:1000|M:5|FS:0,120>")
    assert spindle_reported_stopped("<Ready|M:5|S:9599|FS:0,16384>")
    assert not spindle_reported_stopped("<Ready|M:3|S:9599|FS:0,16384>")
    assert spindle_reported_stopped("<Idle|S:1000|M:5|FS:0,0>")
    assert spindle_reported_stopped("<Idle|SS:5|SP:0>")
    assert not spindle_reported_stopped("<Idle|SS:5|SP:40>")
    stale = "<Run|M:3|FS:0,9599>\n<Ready|M:5|FS:0,16384>"
    assert spindle_reported_stopped(stale)

    statuses = [
        "<Idle|S:1000|M:3|FS:0,1000>",
        "<Idle|S:1000|M:5|FS:0,16384>",
        "<Idle|S:3000|M:3|FS:0,3000>",
        "<Idle|S:0|M:5|FS:0,16384>",
    ]
    idx = {"n": 0}
    waits: list[float] = []
    logs: list[str] = []

    def query() -> str:
        """按脚本回放状态，耗尽后保持停稳。"""
        i = idx["n"]
        idx["n"] += 1
        if i < len(statuses):
            return statuses[i]
        return "<Idle|S:0|M:5|FS:0,0>"

    def stop_wait(sec: float) -> bool:
        """记录等待时长，不真正睡眠。"""
        waits.append(sec)
        return False

    sent: list[str] = []

    def send(cmd) -> None:
        """记录发出的文本指令。"""
        sent.append(str(cmd))

    report = run_spindle_speed_auto(
        "speed_steps",
        base_rpm=1000,
        speed_steps=[1000, 3000],
        send=send,
        log=logs.append,
        stop_wait=stop_wait,
        query_status=query,
        rounds=1,
        hold_sec=0.2,
        gap_sec=0.4,
        verify_status=True,
    )
    assert report.ok, report.detail
    assert sent == ["M03 S1000", "M05", "M03 S3000", "M05"]
    assert waits.count(SPINDLE_STOP_SETTLE_SEC) == 2
    text = "\n".join(logs)
    assert "主轴已停稳" in text and "再等待 3s" in text
    stop_at = text.index("停止: M05")
    settled_at = text.index("主轴已停稳", stop_at)
    next_start = text.index("正转 S3000", settled_at)
    assert stop_at < settled_at < next_start
    _ok("M05 waits for stop then 3s")


def test_ui_wire() -> None:
    """断言外设页与 runner 已接主轴转速自动测试。"""
    peri = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "自动测试（原理回归 / 刀柄 / 探针 / 主轴转速）" in peri
    assert "_start_spindle_page_auto_test" in peri
    assert "_start_spindle_speed_auto_test" in peri
    assert "speed:full_suite" in peri
    assert "principle" in peri
    # 步骤日志须写入右侧「测试结果」，不能只打开始/结束摘要
    speed_fn = peri.split("def _start_spindle_speed_auto_test", 1)[1].split(
        "\n    def ", 1
    )[0]
    assert "_make_result_line_batcher" in speed_fn
    assert "append_line" in speed_fn
    assert "xy_sync" in speed_fn
    assert "_spindle_speed_xy_enable" in peri
    assert "_spindle_speed_z_step" in peri
    runner = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    assert "主轴转速自动测试" in runner
    assert "_SpindleSpeedRunner" in runner
    _ok("ui + runner wire")


def main() -> int:
    """运行本文件离线自测。"""
    test_parse_and_run_simulate()
    test_m05_waits_until_stopped_then_3s()
    test_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
