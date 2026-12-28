# -*- coding: utf-8 -*-
"""离线自测：RFID 写入读回校验。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {name}")


def test_parse_tool_data_matrix() -> None:
    """断言旧版 toolData 矩阵解析刀号与寿命。"""
    from core.tool_data_format import parse_tool_data_matrix

    legacy = (
        "{toolData:[[1,1,90.0,3.175,3.175,3.175,0.5,10.0,20.0,50.0,3,6000],"
        "[null],[null],[null],[null]]}"
    )
    m = parse_tool_data_matrix(legacy)
    assert m is not None and len(m) >= 1
    assert m[0][0] == 1 and m[0][-1] == 6000
    _ok("parse_tool_data_matrix legacy")


def test_parse_rfid_write_command() -> None:
    """断言写入指令解析、重建与换刀号。"""
    from core.controllers import (
        build_rfid_write_command,
        parse_rfid_write_command,
        substitute_rfid_write_tool_no,
    )

    cmd = (
        "$|N2|T1|C1|A90|BD3.175|HD3.175|SD3.175|P0.5|"
        "BL10|SL20|O50|F3|U6000|"
    )
    tool_no, profile = parse_rfid_write_command(cmd)
    assert tool_no == 2
    assert profile["type"] == "1"
    assert profile["blade_diameter"] == "3.175"
    assert profile["use_time"] == "6000"
    rebuilt = build_rfid_write_command(tool_no, profile)
    assert "N2" in rebuilt and "BD3.175" in rebuilt
    swapped = substitute_rfid_write_tool_no(cmd, 5)
    assert "|N5|" in swapped and "|N2|" not in swapped
    assert substitute_rfid_write_tool_no("", 3) == ""
    _ok("parse_rfid_write_command")


def test_run_rfid_write_verify_match() -> None:
    """断言写入后 $A 回读匹配判定 OK。"""
    from utils.rfid_write_verify_auto import run_rfid_write_verify

    sent: list[str] = []
    payload = (
        "{'toolData':[[1,1,90.0,3.175,3.175,3.175,0.5,10.0,20.0,50.0,3,6000],"
        "[null],[null],[null],[null]]}"
    )

    def send(cmd):
        """测试替身：$A 返回匹配 toolData。"""
        sent.append(str(cmd))
        if str(cmd).strip().upper() == "$A":
            return payload
        return "ok"

    report = run_rfid_write_verify(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        tool_no=1,
        rounds=1,
        reads_per_round=2,
        write_settle_sec=0.0,
        read_gap_sec=0.0,
    )
    assert any("$200=1" in s for s in sent), sent
    assert any(s.startswith("$|N1|") for s in sent), sent
    assert sent.count("$A") == 2
    assert report.ok, report.rows
    _ok("run_rfid_write_verify match")


def test_run_rfid_write_verify_manual_command() -> None:
    """断言手工写入指令原样发出且回读匹配。"""
    from utils.rfid_write_verify_auto import run_rfid_write_verify

    sent: list[str] = []
    manual = "$|N2|T9|C8|A45|BD1|HD2|SD3|P0.1|BL4|SL5|O6|F7|U8|"
    payload = (
        "{'toolData':[[null],"
        "[9,8,45.0,1.0,2.0,3.0,0.1,4.0,5.0,6.0,7,8],"
        "[null],[null],[null]]}"
    )

    def send(cmd):
        """测试替身：$A 返回对应槽位 toolData。"""
        sent.append(str(cmd))
        if str(cmd).strip().upper() == "$A":
            return payload
        return "ok"

    report = run_rfid_write_verify(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        tool_no=2,
        profile={
            "type": "9",
            "coating": "8",
            "angle": "45",
            "blade_diameter": "1",
            "hilt_diameter": "2",
            "shoulder_diameter": "3",
            "pitch": "0.1",
            "blade_length": "4",
            "shoulder_length": "5",
            "overall": "6",
            "flutes": "7",
            "use_time": "8",
        },
        write_command=manual,
        rounds=1,
        reads_per_round=1,
        write_settle_sec=0.0,
        read_gap_sec=0.0,
    )
    assert manual in sent, sent
    assert report.ok, report.rows
    _ok("run_rfid_write_verify manual write_command")


def test_wires() -> None:
    """断言套件项、外设页与 runner 已接写入读回。"""
    from utils.suite_registry import SUITE_BY_NAME

    spec = SUITE_BY_NAME["RFID读写测试"]
    assert spec.category == "外设"
    assert spec.start_kw.get("tool_numbers") == [1]
    assert "tool_no" not in spec.start_kw
    assert "reads_per_round" in spec.start_kw
    src = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "写入读回校验" in src
    assert "_start_rfid_write_verify" in src
    assert "_rfid_write_line_text" in src
    assert "write_command=write_cmd" in src
    assert "setReadOnly(False)" in src
    assert "_rfid_write_tool_checks" in src
    assert "_selected_rfid_write_tools" in src
    assert "_rfid_write_line_for_tool" in src
    send_src = src.split("def _send_rfid_data_write", 1)[1].split("def ", 1)[0]
    assert "_sync_rfid_write_line_from_fields" not in send_src
    assert "_selected_rfid_write_tools" in send_src
    assert "_rfid_write_line_for_tool" in send_src
    runner = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    assert "RFIDWriteReadTestController" in runner
    assert "RFID写入读回校验" not in runner or "_SUITE_ITEM_ALIASES" in runner
    _ok("UI + suite wiring")


def main() -> int:
    """运行本文件离线自测。"""
    test_parse_tool_data_matrix()
    test_parse_rfid_write_command()
    test_run_rfid_write_verify_match()
    test_run_rfid_write_verify_manual_command()
    test_wires()
    print("\nAll rfid_write_verify selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
