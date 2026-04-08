"""
单板直连外设固件时的帧格式（与主控「消息ID+序号+长度」布局不同）。

帧结构（与 Excel 协议表一致）::
    FE FE | 源/设备地址 | 序号 | 消息类型 | 数据长度 | 载荷… | CRC16(大端) | FA

- CRC 计算范围：从帧头第一个 FE 到载荷最后一个字节（与主控侧 calculate_crc 用法相同）。
- 载荷长度 0~255 字节。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generator, List, Optional

from utils.crc_utils import calculate_crc

FRAME_HEADER = b"\xFE\xFE"
FRAME_TAIL = b"\xFA"
MIN_FRAME_LEN = 9  # FE FE + 4 字节头字段 + 0 字节载荷 + CRC2 + FA


@dataclass
class SingleBoardFrame:
    source: int
    sequence: int
    message_type: int
    payload: bytes
    crc_valid: bool


def build_frame(source: int, sequence: int, message_type: int, payload: bytes) -> bytes:
    if len(payload) > 255:
        raise ValueError("载荷长度不能超过 255 字节")
    body = bytearray()
    body.extend(FRAME_HEADER)
    body.append(source & 0xFF)
    body.append(sequence & 0xFF)
    body.append(message_type & 0xFF)
    body.append(len(payload) & 0xFF)
    body.extend(payload)
    crc = calculate_crc(bytes(body))
    body.extend(crc.to_bytes(2, byteorder="big"))
    body.extend(FRAME_TAIL)
    return bytes(body)


def _try_parse_one(data: bytes, start: int) -> Optional[tuple[SingleBoardFrame, int]]:
    """从 start 起尝试解析一帧；成功返回 (帧, 下一字节下标)。"""
    if start + MIN_FRAME_LEN > len(data):
        return None
    if data[start : start + 2] != FRAME_HEADER:
        return None
    source = data[start + 2]
    sequence = data[start + 3]
    message_type = data[start + 4]
    plen = data[start + 5]
    total = 6 + plen + 2 + 1
    if start + total > len(data):
        return None
    end_payload = start + 6 + plen
    frame_wo_crc = data[start:end_payload]
    crc_recv = (data[end_payload] << 8) | data[end_payload + 1]
    if data[end_payload + 2] != 0xFA:
        return None
    crc_calc = calculate_crc(frame_wo_crc)
    crc_valid = crc_recv == crc_calc
    payload = data[start + 6 : end_payload]
    return (
        SingleBoardFrame(
            source=source,
            sequence=sequence,
            message_type=message_type,
            payload=payload,
            crc_valid=crc_valid,
        ),
        start + total,
    )


def iter_frames(data: bytes) -> Generator[SingleBoardFrame, None, None]:
    """从缓冲区中提取所有合法单板帧（跳过无法识别的字节）。"""
    i = 0
    while i < len(data):
        parsed = _try_parse_one(data, i)
        if parsed is not None:
            frame, next_i = parsed
            yield frame
            i = next_i
            continue
        i += 1


def parse_all(data: bytes) -> List[SingleBoardFrame]:
    return list(iter_frames(data))


def parse_hex_bytes(text: str) -> bytes:
    """空格分隔十六进制，如 '01 02 AB'。"""
    parts = text.replace(",", " ").split()
    if not parts:
        return b""
    return bytes(int(p, 16) for p in parts)


def format_frame_lines(frame: SingleBoardFrame, index: int) -> str:
    """人类可读的单行说明 + 多行详情。"""
    plen = len(frame.payload)
    try:
        ptxt = frame.payload.decode("utf-8")
        if all(32 <= ord(c) <= 126 or c in "\r\n\t" for c in ptxt):
            payload_disp = repr(ptxt)
        else:
            payload_disp = frame.payload.hex().upper()
    except Exception:
        payload_disp = frame.payload.hex().upper()
    lines = [
        f"帧 {index}: 源/地址=0x{frame.source:02X} 序号=0x{frame.sequence:02X} "
        f"类型=0x{frame.message_type:02X} 长度={plen} CRC={'通过' if frame.crc_valid else '失败'}",
        f"  载荷: {payload_disp}",
    ]
    return "\n".join(lines)
