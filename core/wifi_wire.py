"""小屏 WiFi/gRPC 透传：载荷不经 FE FE … FA 封装，原样发送。"""
from __future__ import annotations

import base64
import re

from config.config import FRAME_HEADER, FRAME_TAIL

_REALTIME_SINGLE_CHARS = frozenset(
    chr(c)
    for c in (
        0x85,
        0x18,
        0x19,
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
    """队列/文本指令补行结束符（GRBL 按行解析）。"""
    if not line:
        return line
    if line.endswith("\n") or line.endswith("\r"):
        return line
    return line + "\n"


def _realtime_byte_to_wifi_ascii(b: int) -> bytes:
    """小屏 gRPC：非打印实时字节以 ASCII ``0xNN\\n`` 下发（对齐 auto_test GrpcClient.send_text）。

    可打印实时符（``?`` / ``!`` / ``~`` 等）仍发单字节，避免打断状态轮询。
    """
    value = b & 0xFF
    if 32 <= value <= 126:
        return bytes([value])
    return f"0x{value:02X}\n".encode("ascii")


def _encode_text_payload(command: str, *, realtime: bool) -> bytes:
    """文本指令编码；实时非打印字节走小屏 ASCII hex 行。"""
    if realtime:
        if len(command) == 1:
            return _realtime_byte_to_wifi_ascii(ord(command))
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


def _normalize_wifi_payload(payload: bytes) -> bytes:
    """FE FE 帧剥离后的载荷规范化：ASCII 队列指令补 ``\\n``；单字节实时见 ``_realtime_byte_to_wifi_ascii``。"""
    if not payload:
        return payload
    if len(payload) == 1:
        return _realtime_byte_to_wifi_ascii(payload[0])
    try:
        text = payload.decode("ascii")
    except UnicodeDecodeError:
        return payload
    if not text or not all(32 <= ord(c) <= 126 for c in text):
        return payload
    # 如解锁帧载荷 ``$X``、回零 ``$H``：小屏透传需行结束符，否则主控常无响应
    return _append_grbl_line_terminator_if_needed(text).encode("utf-8")


def command_to_wifi_wire(command: str | bytes) -> bytes:
    """M138 → ``M138\\n``；实时 ``0xB5`` → ``0xB5\\n``；完整 FE FE 帧 → 仅载荷（ASCII 补换行）。"""
    if isinstance(command, bytes):
        return _normalize_wifi_payload(extract_frame_payload(command))

    parsed = _try_parse_hex_frame_string(command)
    if parsed is not None:
        return _normalize_wifi_payload(extract_frame_payload(parsed))

    # 顶部输入 ``0xB5``：与 auto_test 一致，按实时 hex 行下发
    stripped = command.strip()
    if re.fullmatch(r"(?i)0x[0-9a-f]{1,2}", stripped):
        try:
            value = int(stripped, 16)
        except ValueError:
            value = -1
        if 0 <= value <= 255:
            return _realtime_byte_to_wifi_ascii(value)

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


def _looks_like_base64_text(text: str) -> bool:
    """判断整段文本是否像 Base64 编码（含 URL-safe 变体）。"""
    compact = re.sub(r"\s+", "", text)
    if len(compact) < 16 or len(compact) % 4 != 0:
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9+/=_-]+", compact))


def _decode_base64_ascii(data: bytes) -> bytes | None:
    """gRPC 上报偶为 Base64 包装的 ASCII；解码后供 FE FE / 明文解析。"""
    text = _decode_display_text(data)
    if not text or not _looks_like_base64_text(text):
        return None
    compact = re.sub(r"\s+", "", text)
    pad = compact + "=" * ((4 - len(compact) % 4) % 4)
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            decoded = decoder(pad)
        except Exception:
            continue
        if not decoded:
            continue
        if decoded[:2] == FRAME_HEADER or b"\xfe\xfe" in decoded:
            return decoded
        hex_inner = _decode_ascii_hex_dump(decoded)
        if hex_inner and (hex_inner[:2] == FRAME_HEADER or b"\xfe\xfe" in hex_inner):
            return decoded
        try:
            inner_text = decoded.decode("utf-8")
        except UnicodeDecodeError:
            if len(decoded) >= 8:
                return decoded
            continue
        if any(
            key in inner_text
            for key in ("toolData", "MPos", "WPos", "Ready", "Idle", "Alarm", "$")
        ):
            return decoded
        if inner_text.strip().startswith("<") and ">" in inner_text:
            return decoded
    return None


def wifi_response_decode_candidates(data: bytes) -> list[bytes]:
    """返回 WiFi 响应的可解析候选：原始、Base64、ASCII HEX、内嵌 HEX 块解码。"""
    candidates: list[bytes] = []
    queue = [data]
    while queue:
        candidate = queue.pop(0)
        if not candidate or candidate in candidates:
            continue
        candidates.append(candidate)
        decoded_b64 = _decode_base64_ascii(candidate)
        if decoded_b64 and decoded_b64 not in candidates:
            queue.append(decoded_b64)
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
        if text and not _looks_like_base64_text(text):
            display = text
            break

    if not display:
        display = " ".join(f"{b:02X}" for b in data)

    from utils.grbl_errors import enrich_grbl_error_lines

    display = enrich_grbl_error_lines(display)

    if len(display) > max_chars:
        return display[:max_chars] + f" …(共 {len(display)} 字符，已截断显示)"
    return display


def format_wifi_monitor_log(data: bytes, *, max_chars: int = 4000) -> str:
    """日志页 gRPC 上报：与指令响应相同的多层解码（HEX/Base64/FE FE 载荷）。"""
    return format_wifi_response_text(data, max_chars=max_chars)


def is_grpc_plain_text_line(line: str) -> bool:
    """与 auto_test GrpcClient 一致：状态行、JSON、$ 参数等应原样透传，不做 HEX 解码。"""
    s = line.strip()
    if not s:
        return False
    if s.startswith("<"):
        return True
    if "toolData" in s:
        return True
    if s.startswith("$") or s.startswith("{"):
        return True
    if s.startswith("'") and ("toolData" in s or s.startswith("'{$")):
        return True
    low = s.lower()
    if "error:" in low or "alarm:" in low or "msg:" in low:
        return True
    return False


def is_grpc_hex_wire_line(line: str) -> bool:
    """判断一行是否为小屏转发的 ASCII-HEX 主控帧（而非 JSON/状态文本）。"""
    s = line.strip()
    if not s or is_grpc_plain_text_line(s):
        return False
    compact = re.sub(r"\s+", "", s)
    if len(compact) < 8 or len(compact) % 2 != 0:
        return False
    hex_ratio = sum(ch in "0123456789ABCDEFabcdef" for ch in compact) / len(compact)
    if hex_ratio < 0.95:
        return False
    try:
        raw = bytes.fromhex(compact)
    except ValueError:
        return False
    return raw[:2] == FRAME_HEADER or b"\xfe\xfe" in raw


def grpc_text_lines_to_rx_chunks(text: str) -> list[bytes]:
    """将 gRPC Text 响应拆行并转为 serial read 缓冲块（对齐 auto_test handle_message 文本路径）。"""
    chunks: list[bytes] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.strip()
        if not line:
            continue
        if is_grpc_hex_wire_line(line):
            compact = re.sub(r"\s+", "", line)
            try:
                parsed = bytes.fromhex(compact)
            except ValueError:
                parsed = b""
            if parsed:
                chunks.append(parsed)
            continue
        chunks.append((line + "\n").encode("utf-8"))
    return chunks
