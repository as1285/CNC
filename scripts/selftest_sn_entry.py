# -*- coding: utf-8 -*-
"""自测：SN 录入小屏 — HWTD 解析、响应码判定、回读比对。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ack_frame(message_id: int, error_code: int, sequence: int = 0) -> bytes:
    """组一条最小主控应答帧（测试不校验 CRC）。"""
    payload = bytes((error_code & 0xFF,))
    return bytes((0xFE, 0xFE, message_id & 0xFF, sequence & 0xFF, 1, payload[0], 0x00, 0x00, 0xFA))


def test_coerce_send_command_response() -> None:
    """断言 send_command 的 hex 字符串能还原成应答帧。"""
    from utils.sn_entry import coerce_send_command_response

    frame = _ack_frame(0x02, 0x00)
    assert coerce_send_command_response(frame) == frame
    assert coerce_send_command_response(frame.hex().upper()) == frame
    assert coerce_send_command_response("FE FE 02 00 01 00 00 00 FA") == frame
    assert coerce_send_command_response(None) is None
    _ok("coerce send_command response")


def test_extract_sn_from_hwtd() -> None:
    """断言从 HWTD 命令提取 SN，非法串返回 None。"""
    from utils.sn_entry import extract_sn_from_hwtd

    cmd = "HWTD:1|8|0|5|4|0|H01260601A0051A|0|20260709"
    assert extract_sn_from_hwtd(cmd) == "H01260601A0051A"
    assert extract_sn_from_hwtd("HWTD:1|16|0|5|3|0|SN123|0|20260709") == "SN123"
    assert extract_sn_from_hwtd("bad") is None
    _ok("extract SN from HWTD")


def test_parse_ctrl_ack_error_code() -> None:
    """断言能从队列成功/失败应答读出节 3.4 响应码。"""
    from utils.sn_entry import parse_ctrl_ack_error_code

    code, detail = parse_ctrl_ack_error_code(_ack_frame(0x02, 0x00))
    assert code == 0x00, detail
    assert "0x00" in detail
    code, detail = parse_ctrl_ack_error_code(_ack_frame(0x03, 0x03))
    assert code == 0x03, detail
    code, detail = parse_ctrl_ack_error_code(b"")
    assert code is None and "无回包" in detail
    code, detail = parse_ctrl_ack_error_code(b"<Ready|MPos:0,0,0,0>")
    assert code is None and "未解析到响应码" in detail
    _ok("parse ctrl ack error code")


def test_judge_hwtd_write_response() -> None:
    """断言写入判定：响应码 0x00 成功；非 0 失败；回读 SN 优先。"""
    from utils.sn_entry import judge_hwtd_write_response, should_fallback_sn_readback

    ok, msg = judge_hwtd_write_response(_ack_frame(0x02, 0x00), "H012608001A0003A")
    assert ok and "响应码" in msg and "0x00" in msg, msg
    ok, msg = judge_hwtd_write_response(_ack_frame(0x02, 0x03), "H012608001A0003A")
    assert not ok and "0x03" in msg, msg
    report = b'REPORT_SN_HWVERSION{"boardHwVersion":"0.5.3","sn":"H012608001A0003A"}'
    ok, msg = judge_hwtd_write_response(report, "H012608001A0003A")
    assert ok and "H012608001A0003A" in msg, msg
    ok, msg = judge_hwtd_write_response(report, "OTHERSN")
    assert not ok and "OTHERSN" in msg, msg
    ok, msg = judge_hwtd_write_response(None, "H012608001A0003A")
    assert not ok and should_fallback_sn_readback(msg)
    ok, msg = judge_hwtd_write_response(b"<Ready|MPos:0,0,0,0>", "H012608001A0003A")
    assert not ok and should_fallback_sn_readback(msg)
    ok, msg = judge_hwtd_write_response(b"ok\n", "H012608001A0003A")
    assert ok and "ok" in msg.lower(), msg
    _ok("judge HWTD write response")


def test_is_sn_entry_exchange_command() -> None:
    """断言 HWTD 文本/二进制载荷和 REQUEST_SN 都走加长收包。"""
    from utils.sn_entry import is_sn_entry_exchange_command

    assert is_sn_entry_exchange_command(
        "HWTD:1|16|0|5|3|0|H012608001A0003A|0|20260709"
    )
    assert is_sn_entry_exchange_command(b"HWTD:" + b"\x00" * 8)
    assert is_sn_entry_exchange_command("REQUEST_SN_HWVERSION")
    assert not is_sn_entry_exchange_command("?")
    _ok("SN entry exchange command detect")


def test_parse_report_sn_hwversion() -> None:
    """断言 REPORT_SN_HWVERSION 解析硬件版本与 SN。"""
    from utils.machine_profile import parse_report_sn_hwversion

    resp = 'REPORT_SN_HWVERSION{"boardHwVersion":"0.5.3","sn":"H01260601A0051A"}'
    hw, sn = parse_report_sn_hwversion(resp)
    assert hw == "0.5.3" and sn == "H01260601A0051A"
    assert parse_report_sn_hwversion("nope") is None
    _ok("parse REPORT_SN_HWVERSION")


def test_wiring() -> None:
    """断言主窗口 SN 录入改为同步发送并判定响应码。"""
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_sn_entry_worker" in src
    assert "judge_hwtd_write_response" in src
    assert "REQUEST_SN_HWVERSION" in src
    assert "send_command(to_send, quick_debug_ui=False)" in src
    assert "_is_sn_entry_exchange_command" in src
    assert "_sn_entry_wait_monitor_sn" in src
    assert "超时未收到小屏回读" not in src
    _ok("SN entry wiring")


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def main() -> int:
    """运行本文件离线自测。"""
    test_coerce_send_command_response()
    test_extract_sn_from_hwtd()
    test_parse_ctrl_ack_error_code()
    test_judge_hwtd_write_response()
    test_is_sn_entry_exchange_command()
    test_parse_report_sn_hwversion()
    test_wiring()
    print("selftest_sn_entry: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
