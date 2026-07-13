"""小屏 WiFi/gRPC 透传：载荷不经 FE FE … FA 封装，原样发送。"""
from __future__ import annotations

from config.config import FRAME_HEADER, FRAME_TAIL

_REALTIME_SINGLE_CHARS = frozenset(
    chr(c)
    for c in (
        0x85,
        0x18,
        0xE4,
        0xE5,
        0xE6,
        ord("!"),
        ord("~"),
        ord("?"),
    )
)


def extract_frame_payload(data: bytes) -> bytes:
    """若已是完整主控帧，仅取载荷字节。"""
    if len(data) >= 9 and data[:2] == FRAME_HEADER and data[-1:] == FRAME_TAIL:
        plen = data[4]
        if len(data) == 8 + plen:
            return bytes(data[5 : 5 + plen])
    return data


def _is_realtime_wire_command(command: str | bytes) -> bool:
    """???????????????????"""
    if isinstance(command, bytes):
        return len(command) == 1
    if isinstance(command, str):
        if command in _REALTIME_SINGLE_CHARS:
            return True
        if len(command) == 1:
            o = ord(command)
            return 0xC0 <= o <= 0xCF or 0xD0 <= o <= 0xD7
    return False


def _append_grbl_line_terminator_if_needed(line: str) -> str:
    """????????? GRBL ?????"""
    if not line:
        return line
    if line.endswith("\n") or line.endswith("\r"):
        return line
    return line + "\n"


def _encode_text_payload(command: str, *, realtime: bool) -> bytes:
    """?????????????????"""
    if realtime:
        return command.encode("latin-1")
    return _append_grbl_line_terminator_if_needed(command).encode("utf-8")


def _try_parse_hex_frame_string(command: str) -> bytes | None:
    """???????????????????"""
    compact = "".join(command.strip().split())
    if len(compact) < 18 or len(compact) % 2:
        return None
    if not all(c in "0123456789ABCDEFabcdef" for c in compact):
        return None
    try:
        raw = bytes.fromhex(compact)
    except ValueError:
        return None
    if len(raw) < 9 or raw[:2] != FRAME_HEADER or raw[-1] != 0xFA:
        return None
    return raw


def command_to_wifi_wire(command: str | bytes) -> bytes:
    """M138 → ``M138\\n``；``0x18`` → ``\\x18``；完整 FE FE 帧 → 仅载荷。"""
    if isinstance(command, bytes):
        return extract_frame_payload(command)

    parsed = _try_parse_hex_frame_string(command)
    if parsed is not None:
        return extract_frame_payload(parsed)

    realtime = _is_realtime_wire_command(command)
    return _encode_text_payload(command, realtime=realtime)


def format_wifi_wire_log(data: bytes) -> str:
    """? WiFi ??????????????????"""
    if not data:
        return ""
    if len(data) == 1:
        return f"0x{data[0]:02X}"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return " ".join(f"{b:02X}" for b in data)
    if text.isprintable() or any(c in text for c in "\r\n\t"):
        return repr(text)
    return " ".join(f"{b:02X}" for b in data)


def _decode_display_text(data: bytes) -> str | None:
    """???????????? UTF-8 ???"""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if all(ch.isprintable() or ch in "\r\n\t" for ch in text):
        return text
    return None


def _decode_ascii_hex_dump(data: bytes) -> bytes | None:
    """??? ASCII ???????????"""
    text = _decode_display_text(data)
    if not text:
        return None
    compact = "".join(text.split())
    if len(compact) < 2 or len(compact) % 2:
        return None
    if not all(ch in "0123456789ABCDEFabcdef" for ch in compact):
        return None
    try:
        return bytes.fromhex(compact)
    except ValueError:
        return None


def _embedded_ascii_hex_blobs(data: bytes) -> list[bytes]:
    """????????????????"""
    text = _decode_display_text(data)
    if not text:
        return []
    import re

    blobs: list[bytes] = []
    for m in re.finditer(
        r"(?:(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?![0-9A-Fa-f])[\s\r\n]+){8,}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])",
        text,
    ):
        compact = "".join(m.group(0).split())
        if len(compact) % 2 != 0:
            continue
        try:
            decoded = bytes.fromhex(compact)
        except ValueError:
            continue
        if decoded and decoded != data and decoded not in blobs:
            blobs.append(decoded)
    return blobs


def wifi_response_decode_candidates(data: bytes) -> list[bytes]:
    """返回 WiFi 响应的可解析候选：原始、整段 ASCII HEX 解码、内嵌 HEX 块解码。"""
    candidates: list[bytes] = []
    queue = [data]
    while queue:
        candidate = queue.pop(0)
        if not candidate or candidate in candidates:
            continue
        candidates.append(candidate)
        decoded_hex = _decode_ascii_hex_dump(candidate)
        if decoded_hex and decoded_hex not in candidates:
            queue.append(decoded_hex)
        for blob in _embedded_ascii_hex_blobs(candidate):
            if blob and blob not in candidates:
                queue.append(blob)
    return candidates


def _iter_fe_fe_payloads(data: bytes):
    """???????? FE FE ?????"""
    index = 0
    while index + 8 <= len(data):
        if data[index : index + 2] != FRAME_HEADER:
            index += 1
            continue
        payload_length = data[index + 4]
        expected_length = 8 + payload_length
        if index + expected_length > len(data):
            index += 1
            continue
        frame = data[index : index + expected_length]
        if frame[-1:] != FRAME_TAIL:
            index += 1
            continue
        yield bytes(frame[5 : 5 + payload_length])
        index += expected_length


def format_wifi_response_text(data: bytes, *, max_chars: int = 4000) -> str:
    """WiFi/gRPC 指令响应展示：优先把主控帧载荷转成可读 ASCII/UTF-8。"""
    if not data:
        return ""

    display = ""
    for candidate in wifi_response_decode_candidates(data):
        payload_texts: list[str] = []
        for payload in _iter_fe_fe_payloads(candidate):
            text = _decode_display_text(payload)
            if text is not None and text:
                payload_texts.append(text)
            elif payload:
                payload_texts.append(" ".join(f"{b:02X}" for b in payload))
        if payload_texts:
            display = "\n".join(part.rstrip("\r\n") for part in payload_texts if part)
            break
        text = _decode_display_text(candidate)
        if text:
            display = text
            break

    if not display:
        display = " ".join(f"{b:02X}" for b in data)

    if len(display) > max_chars:
        return display[:max_chars] + f" …(共 {len(display)} 字符，已截断显示)"
    return display


def format_wifi_monitor_log(data: bytes, *, max_chars: int = 4000) -> str:
    """日志页 gRPC 上报：优先显示可读 ASCII/UTF-8 文本，非文本回退 hex。"""
    if not data:
        return ""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = ""
    if text and all(ch.isprintable() or ch in "\r\n\t" for ch in text):
        display = text.strip()
        if len(display) > max_chars:
            return display[:max_chars] + f" …(共 {len(display)} 字符，已截断显示)"
        return display

    hx = " ".join(f"{b:02X}" for b in data)
    if len(hx) > max_chars:
        return hx[:max_chars] + f" …(共 {len(data)} 字节，已截断显示)"
    return hx
