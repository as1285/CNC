"""离线自测：主轴原理回归与转速状态校验。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_parsers() -> None:
    """断言转速 / 模态 / 风扇 / Alarm 状态解析。"""
    from utils.spindle_principle_auto import parse_alarm_code, parse_sf_flag
    from utils.spindle_speed_auto import parse_m_modal, parse_s_rpm, s_within_tol

    st = "<Ready|MPos:0,0,0|S:3000.0|M:3|SF:1|H:1>"
    assert parse_s_rpm(st) == 3000.0
    assert parse_m_modal(st) == 3
    assert parse_sf_flag(st) == 1
    assert s_within_tol(3000.0, 3000.0)
    assert s_within_tol(2400.0, 3000.0 * 0.8)
    assert parse_alarm_code("ALARM:23") == 23
    assert parse_alarm_code("<Alarm:23|MPos:0,0,0>") == 23
    _ok("status parsers")


def test_principle_simulate() -> None:
    """断言主轴原理模拟发出松紧刀、正反转与风扇指令。"""
    from utils.spindle_principle_auto import run_spindle_principle_auto

    sent: list[str] = []
    cm = {"v": 1}

    def send(cmd):
        """测试替身：记录指令并同步伪造夹紧位。"""
        if isinstance(cmd, (bytes, bytearray)):
            sent.append(" ".join(f"0x{b:02X}" for b in cmd))
        else:
            c = str(cmd)
            sent.append(c)
            if c == "M234":
                cm["v"] = 0
            elif c == "M233":
                cm["v"] = 1

    state = {"alarm": False}

    def query():
        """测试替身：按最后指令返回伪造主轴状态。"""
        if state["alarm"]:
            return "<Alarm:23|MPos:0,0,0|S:0.0|M:5|SF:0>"
        s = 3000.0
        m = 3
        sf = 1
        # 粗略跟最后一条
        if sent:
            last = sent[-1]
            if last.startswith("M04"):
                m = 4
            elif last == "M05":
                m = 5
            elif last == "M110":
                sf = 0
            elif last.startswith("M108"):
                sf = 1
            elif last == "0xD3":
                s = 2400.0
            elif last.startswith("M03") and cm["v"] != 1:
                state["alarm"] = True
                return "<Alarm:23|MPos:0,0,0|S:0.0|M:5|SF:0>"
        return f"<Ready|MPos:0,0,0|S:{s}|M:{m}|SF:{sf}>"

    def wait_ms(_bit, targets, _timeout):
        """测试替身：夹紧位命中目标则立刻返回。"""
        return 0.1 if cm["v"] in targets else -1.0

    report = run_spindle_principle_auto(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=query,
        query_ms_bit=lambda _i: cm["v"],
        wait_ms_bit=wait_ms,
        base_rpm=3000,
        hold_sec=0.01,
    )
    assert "M233" in sent and "M234" in sent
    assert any(c.startswith("M03") for c in sent)
    assert "M04 S3000" in sent
    assert "M108.100" in sent and "M110" in sent
    assert any(r[1] == "PASS" for r in report.rows)
    _ok("principle simulate")


def test_ui_wire() -> None:
    """断言外设页原理回归与转速校验接线。"""
    peri = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "原理回归" in peri
    assert "_start_spindle_principle_auto_test" in peri
    assert "spindle_reverse" in peri
    assert "run_spindle_principle_auto" in peri
    assert "自动测试（原理回归 / 刀柄 / 探针 / 主轴转速）" in peri
    spd = (ROOT / "utils" / "spindle_speed_auto.py").read_text(encoding="utf-8")
    assert "_verify_spindle_status" in spd
    assert "checks_fail" in spd
    _ok("ui + speed verify wire")


def main() -> int:
    """运行本文件离线自测。"""
    test_parsers()
    test_principle_simulate()
    test_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
