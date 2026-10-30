# -*- coding: utf-8 -*-
"""SN 录入小屏：从 HWTD 取 SN，并按回包响应码 / 回读 SN 判定写入结果。"""
from __future__ import annotations

from core.cnc4_protocol import MAIN_CTRL_ERROR_CODE, serial_parse_payload_error
from utils.machine_profile import parse_report_sn_hwversion

_FRAME_HEADER = b"\xfe\xfe"
_FRAME_TAIL = 0xFA


def coerce_send_command_response(response) -> bytes | None:
    """把 ``send_command`` 的返回值收成字节。

    串口路径常返回连续十六进制字符串，WiFi 路径返回原始 ``bytes``。
    """
    if response is None:
        return None
    if isinstance(response, (bytes, bytearray)):
        return bytes(response)
    if isinstance(response, str):
        compact = "".join(response.split())
        if compact:
            try:
                return bytes.fromhex(compact)
            except ValueError:
                return response.encode("utf-8", errors="replace")
        return None
    return None


def _exchange_command_head(command) -> str:
    """取指令开头，便于区分 HWTD 写入和 REQUEST_SN 回读。"""
    if isinstance(command, str):
        return command.strip().upper()
    if isinstance(command, (bytes, bytearray)):
        return bytes(command[:24]).split(b"\x00", 1)[0].decode("ascii", errors="ignore").upper()
    return ""


def is_sn_entry_exchange_command(command) -> bool:
    """HWTD 写入或 REQUEST_SN 回读，收包窗口不同于普通指令。"""
    head = _exchange_command_head(command)
    return head.startswith("HWTD") or head.startswith("REQUEST_SN_HWVERSION")


def is_request_sn_hwversion_command(command) -> bool:
    """纯回读 ``REQUEST_SN_HWVERSION``。收齐 REPORT 即可结束，不必占满 HWTD 的长窗口。"""
    return _exchange_command_head(command).startswith("REQUEST_SN_HWVERSION")


def request_sn_report_ready(buf: bytes) -> bool:
    """缓冲里已经有可解析的 ``REPORT_SN_HWVERSION``。"""
    if not buf or b"REPORT_SN_HWVERSION" not in buf:
        return False
    from utils.machine_profile import parse_report_sn_hwversion

    text = bytes(buf).decode("utf-8", errors="ignore")
    return parse_report_sn_hwversion(text) is not None


def extract_sn_from_hwtd(cmd: str) -> str | None:
    """从 ``HWTD:...|SN|...`` 文本取第 7 个字段（SN）。"""
    try:
        fields = (cmd or "").split("|")
        return fields[6].strip() if len(fields) >= 7 else None
    except Exception:
        return None


def _iter_ctrl_frames(raw: bytes):
    """遍历 ``FE FE`` 主控帧，产出 ``(message_id, payload)``。"""
    data = raw or b""
    i = 0
    n = len(data)
    while i + 8 <= n:
        if data[i : i + 2] != _FRAME_HEADER:
            i += 1
            continue
        mid = data[i + 2]
        plen = data[i + 4]
        flen = 8 + plen
        if plen > 255 or i + flen > n:
            i += 1
            continue
        if data[i + flen - 1] != _FRAME_TAIL:
            i += 1
            continue
        yield mid, data[i + 5 : i + 5 + plen]
        i += flen


def _response_blobs(response: bytes) -> list[bytes]:
    """原始回包及 WiFi 再解码候选。"""
    blobs = [response]
    try:
        from core.wifi_wire import wifi_response_decode_candidates

        for cand in wifi_response_decode_candidates(response):
            if cand and cand not in blobs:
                blobs.append(cand)
    except Exception:
        pass
    return blobs


def _text_from_blob(blob: bytes) -> str:
    """把回包里的明文和 FE FE 载荷拼成可解析文本。"""
    parts: list[str] = []
    plain = blob.decode("utf-8", errors="ignore")
    if plain.strip():
        parts.append(plain)
    for _mid, payload in _iter_ctrl_frames(blob):
        try:
            text = payload.decode("utf-8", errors="ignore")
        except Exception:
            text = ""
        if text.strip():
            parts.append(text)
    return "\n".join(parts)


def parse_ctrl_ack_error_code(response: bytes | None) -> tuple[int | None, str]:
    """从队列/实时应答帧读取节 3.4 响应码。没有应答帧则 ``(None, 说明)``。"""
    if not response:
        return None, "无回包"
    for blob in _response_blobs(response):
        for mid, payload in _iter_ctrl_frames(blob):
            if (int(mid) & 0xFF) not in (0x02, 0x03, 0x05):
                continue
            code, name = serial_parse_payload_error(mid, payload, len(payload))
            if code is None:
                continue
            label = name or MAIN_CTRL_ERROR_CODE.get(code, f"0x{code:02X}")
            return code, f"0x{code:02X} {label}"
    return None, "未解析到响应码"


def parse_report_sn_from_response(response: bytes | None) -> tuple[str, str] | None:
    """从回包明文或 FE FE 载荷解析 ``REPORT_SN_HWVERSION``。"""
    if not response:
        return None
    for blob in _response_blobs(response):
        parsed = parse_report_sn_hwversion(_text_from_blob(blob))
        if parsed is not None:
            return parsed
    return None


def parse_screen_sn_hw_result(response) -> tuple[str, str] | None:
    """从 ``send_command`` 的返回值解析 ``(boardHwVersion, sn)``。"""
    raw = coerce_send_command_response(response)
    parsed = parse_report_sn_from_response(raw)
    if parsed is not None:
        return parsed
    if isinstance(response, str) and "REPORT_SN_HWVERSION" in response:
        return parse_report_sn_hwversion(response)
    return None


def judge_hwtd_write_response(
    response: bytes | None, expected_sn: str = ""
) -> tuple[bool, str]:
    """判定 HWTD 写入结果。

    优先比对 ``REPORT_SN_HWVERSION`` 回读 SN；否则看节 3.4 响应码 ``0x00`` 为成功。
    """
    if not response:
        return False, "无回包，未读到响应码"
    parsed = parse_report_sn_from_response(response)
    if parsed is not None:
        _hw, sn = parsed
        if expected_sn and sn and sn != expected_sn:
            return False, f"写入失败：期望 SN={expected_sn}，回读 SN={sn}"
        if sn:
            return True, f"写入成功（回读 SN={sn}）"
    code, detail = parse_ctrl_ack_error_code(response)
    if code is not None:
        if code == 0x00:
            return True, f"写入成功（响应码 {detail}）"
        return False, f"写入失败：响应码 {detail}"
    text = _text_from_blob(response)
    low = text.lower()
    if "error:" in low or "fail" in low:
        return False, f"小屏回失败：{text.strip()[:160]}"
    stripped = text.strip()
    if stripped.lower() in {"ok", "ok.", "success", "done"} or stripped == "0":
        return True, f"写入成功（{stripped}）"
    return False, "未解析到响应码"


def should_fallback_sn_readback(message: str) -> bool:
    """无应答码/无回包时，再发 ``REQUEST_SN_HWVERSION`` 核对。"""
    msg = message or ""
    return "未解析到响应码" in msg or "无回包" in msg
