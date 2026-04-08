"""
单板直连外设固件协议（与主控测试 CRC/帧布局完全独立）。

帧结构（协议文档）::
    FE FE | 指令长度 | 设备id | 指令CMD | 数据… | CRC高位 | CRC低位 | FA

- **CRC-16/MODBUS**（多项式 0xA001，初值 0xFFFF），与主控侧 `utils.crc_utils.calculate_crc` 不同。
- **CRC 计算范围**：不含帧头 FE FE；对「从指令长度字节起至数据末字节」整段做 MODBUS CRC（即首字节为长度、且长度值等于该段总字节数）。
- 指令长度字节 = 从该字节起至数据区最后一个字节的**总字节数**（含长度自身）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generator, List, Optional

FRAME_HEADER = b"\xFE\xFE"
FRAME_TAIL = b"\xFA"


def crc16_modbus(data: bytes) -> int:
    """CRC-16/MODBUS（与主控 CRC 无关）。"""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


@dataclass
class SingleBoardFrame:
    """解析得到的一帧（长度字段起至数据末为 segment）。"""

    segment: bytes  # 含首字节「指令长度」，长度==len(segment)
    crc_received: int
    crc_valid: bool

    @property
    def length_byte(self) -> int:
        return self.segment[0] if self.segment else 0

    @property
    def device_id(self) -> Optional[int]:
        return self.segment[1] if len(self.segment) > 1 else None

    @property
    def cmd(self) -> Optional[int]:
        return self.segment[2] if len(self.segment) > 2 else None

    @property
    def data_after_cmd(self) -> bytes:
        return self.segment[3:] if len(self.segment) > 3 else b""


def build_frame(segment: bytes) -> bytes:
    """
    组完整帧。segment 必须从「指令长度」字节开始，且 segment[0] == len(segment)。
    例：轮询发送 0x22 字节段 -> 首字节 0x22，其后 33 字节为设备id/CMD/参数…
    """
    if not segment:
        raise ValueError("指令段为空")
    lb = segment[0]
    if lb != len(segment):
        raise ValueError(
            f"指令长度字节为 0x{lb:02X}，但本段实际为 {len(segment)} 字节；"
            "首字节须等于本段总字节数（含自身）。"
        )
    crc = crc16_modbus(segment)
    hi = (crc >> 8) & 0xFF
    lo = crc & 0xFF
    return FRAME_HEADER + segment + bytes([hi, lo]) + FRAME_TAIL


def build_frame_from_body(length_byte: int, body: bytes) -> bytes:
    """
    用「长度字节」+「其后数据」组 segment；要求 length_byte == 1 + len(body)。
    body 为 设备id、CMD、参数…（不含长度字节）。
    """
    segment = bytes([length_byte & 0xFF]) + body
    return build_frame(segment)


def _try_parse_one(data: bytes, start: int) -> Optional[tuple[SingleBoardFrame, int]]:
    if start + 2 + 1 + 2 + 1 > len(data):
        return None
    if data[start : start + 2] != FRAME_HEADER:
        return None
    lb = data[start + 2]
    if lb < 1:
        return None
    total = 2 + lb + 2 + 1
    if start + total > len(data):
        return None
    seg_end = start + 2 + lb
    segment = data[start + 2 : seg_end]
    if len(segment) != lb:
        return None
    crc_hi = data[seg_end]
    crc_lo = data[seg_end + 1]
    if data[seg_end + 2] != 0xFA:
        return None
    crc_recv = (crc_hi << 8) | crc_lo
    crc_calc = crc16_modbus(segment)
    crc_valid = crc_recv == crc_calc
    frame = SingleBoardFrame(
        segment=segment,
        crc_received=crc_recv,
        crc_valid=crc_valid,
    )
    return frame, start + total


def iter_frames(data: bytes) -> Generator[SingleBoardFrame, None, None]:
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
    parts = text.replace(",", " ").split()
    if not parts:
        return b""
    return bytes(int(p, 16) for p in parts)


def format_frame_lines(frame: SingleBoardFrame, index: int) -> str:
    seg = frame.segment
    hex_full = seg.hex().upper()
    dev = frame.device_id
    cmd = frame.cmd
    dev_s = f"0x{dev:02X}" if dev is not None else "—"
    cmd_s = f"0x{cmd:02X}" if cmd is not None else "—"
    lines = [
        f"帧 {index}: 指令长度=0x{frame.length_byte:02X} ({len(seg)} 字节) "
        f"设备id={dev_s} CMD={cmd_s} "
        f"MODBUS CRC={'通过' if frame.crc_valid else '失败'} (收到 0x{frame.crc_received:04X})",
        f"  指令段(HEX): {' '.join(hex_full[i : i + 2] for i in range(0, len(hex_full), 2))}",
    ]
    if len(seg) > 3:
        rest = seg[3:].hex().upper()
        lines.append(f"  参数区(HEX): {' '.join(rest[i : i + 2] for i in range(0, len(rest), 2))}")
    return "\n".join(lines)


# 轮询数据发送示例：长度 0x22，设备 0x01，CMD 0x01，其余填 0（共 34 字节段）
POLL_SEND_SEGMENT_LEN = 0x22


def default_poll_send_segment() -> bytes:
    """轮询发送示例指令段（34 字节）：22 01 01 + 31 个 00。"""
    body = bytes([0x01, 0x01]) + bytes(POLL_SEND_SEGMENT_LEN - 1 - 2)
    assert len(body) == POLL_SEND_SEGMENT_LEN - 1
    return bytes([POLL_SEND_SEGMENT_LEN]) + body


def default_poll_send_frame() -> bytes:
    """完整轮询发送帧（含 FE FE、MODBUS CRC、FA）。"""
    return build_frame(default_poll_send_segment())
