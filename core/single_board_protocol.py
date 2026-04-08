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
from typing import Generator, List, Optional, Tuple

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
# 指令段内偏移：segment[0]=长度, [1]=设备id, [2]=CMD, [3:34] 为协议数据区（31 字节）
POLL_DATA_LEN = POLL_SEND_SEGMENT_LEN - 3  # 31

# 数据区相对 segment[3] 的偏移（与协议表「帧内 byte5 起」一一对应）
OFF_RESET_SERVO = 0  # 1 校准 / 0 不校准
OFF_DOOR = 1  # 0 关 / 1 开 / 2 不控制
OFF_SPEED_HI = 2
OFF_SPEED_LO = 3
OFF_LIGHT1 = 4
OFF_LIGHT2 = 5
OFF_LIGHT3 = 6
OFF_LIGHT4 = 7
OFF_LIGHT5 = 8
OFF_BRIGHTNESS = 9  # 0~255
OFF_RFID_POWER = 10  # 0~20
OFF_WRITE_TOOL_NO = 11  # 0 不写入；1~5 刀号
OFF_TOOL_CLASS = 12
OFF_ANGLE = 13
# 以下占位与协议表「刀具直径 / 螺距」多格一致：各 6 字节原始数据（可按固件约定解释）
OFF_TOOL_DIAM = 14  # 6 字节
OFF_TOOL_PITCH = 20  # 6 字节
OFF_BLADE_COUNT = 26
OFF_EDGE_LEN = 27
OFF_SHANK_DIAM = 28
OFF_TOTAL_LEN = 29
OFF_USAGE_TIME = 30  # 1 字节（余量已含于 31 字节数据区内）


@dataclass
class PollSendPayload:
    """轮询发送数据区（segment[3:34]，共 31 字节），字段与协议文档 byte5~byte35 前数据区一致。"""

    reset_servo_zero: int = 0  # 0/1
    door_switch: int = 0  # 0/1/2
    servo_speed_hi: int = 0
    servo_speed_lo: int = 0
    light1: int = 0
    light2: int = 0
    light3: int = 0
    light4: int = 0
    light5: int = 0
    brightness: int = 0
    rfid_power: int = 0
    write_tool_no: int = 0
    tool_class: int = 0
    angle: int = 0
    tool_diameter: Tuple[int, int, int, int, int, int] = (0, 0, 0, 0, 0, 0)
    tool_pitch: Tuple[int, int, int, int, int, int] = (0, 0, 0, 0, 0, 0)
    blade_count: int = 0
    edge_length: int = 0
    shank_diameter: int = 0
    total_length: int = 0
    usage_time: int = 0

    def to_bytes(self) -> bytes:
        b = bytearray(POLL_DATA_LEN)

        def _u8(name: str, v: int) -> int:
            x = int(v) & 0xFF
            return x

        b[OFF_RESET_SERVO] = _u8("reset_servo_zero", self.reset_servo_zero)
        if b[OFF_RESET_SERVO] not in (0, 1):
            raise ValueError("重置舵机零位 仅能为 0 或 1")
        b[OFF_DOOR] = _u8("door_switch", self.door_switch)
        if b[OFF_DOOR] not in (0, 1, 2):
            raise ValueError("刀库门开关 仅能为 0/1/2")
        b[OFF_SPEED_HI] = _u8("servo_speed_hi", self.servo_speed_hi)
        b[OFF_SPEED_LO] = _u8("servo_speed_lo", self.servo_speed_lo)
        for i, k in enumerate(
            (self.light1, self.light2, self.light3, self.light4, self.light5)
        ):
            x = _u8(f"light{i+1}", k)
            if x > 4:
                raise ValueError("灯颜色 仅能为 0~4")
            b[OFF_LIGHT1 + i] = x
        br = _u8("brightness", self.brightness)
        if br > 255:
            raise ValueError("亮度 0~255")
        b[OFF_BRIGHTNESS] = br
        rp = _u8("rfid_power", self.rfid_power)
        if rp > 20:
            raise ValueError("RFID 功率 0~20")
        b[OFF_RFID_POWER] = rp
        wn = _u8("write_tool_no", self.write_tool_no)
        if wn > 5:
            raise ValueError("写入刀号 0 或 1~5")
        b[OFF_WRITE_TOOL_NO] = wn
        b[OFF_TOOL_CLASS] = _u8("tool_class", self.tool_class)
        b[OFF_ANGLE] = _u8("angle", self.angle)
        if len(self.tool_diameter) != 6:
            raise ValueError("刀具直径 须为 6 字节")
        if len(self.tool_pitch) != 6:
            raise ValueError("刀具螺距 须为 6 字节")
        for j, v in enumerate(self.tool_diameter):
            b[OFF_TOOL_DIAM + j] = _u8(f"tool_diameter[{j}]", v)
        for j, v in enumerate(self.tool_pitch):
            b[OFF_TOOL_PITCH + j] = _u8(f"tool_pitch[{j}]", v)
        b[OFF_BLADE_COUNT] = _u8("blade_count", self.blade_count)
        b[OFF_EDGE_LEN] = _u8("edge_length", self.edge_length)
        b[OFF_SHANK_DIAM] = _u8("shank_diameter", self.shank_diameter)
        b[OFF_TOTAL_LEN] = _u8("total_length", self.total_length)
        b[OFF_USAGE_TIME] = _u8("usage_time", self.usage_time)
        if len(b) != POLL_DATA_LEN:
            raise RuntimeError("内部错误：负载长度")
        return bytes(b)

    @classmethod
    def from_bytes(cls, data: bytes) -> "PollSendPayload":
        if len(data) != POLL_DATA_LEN:
            raise ValueError(f"数据区须为 {POLL_DATA_LEN} 字节")
        d = data
        return cls(
            reset_servo_zero=d[OFF_RESET_SERVO],
            door_switch=d[OFF_DOOR],
            servo_speed_hi=d[OFF_SPEED_HI],
            servo_speed_lo=d[OFF_SPEED_LO],
            light1=d[OFF_LIGHT1],
            light2=d[OFF_LIGHT2],
            light3=d[OFF_LIGHT3],
            light4=d[OFF_LIGHT4],
            light5=d[OFF_LIGHT5],
            brightness=d[OFF_BRIGHTNESS],
            rfid_power=d[OFF_RFID_POWER],
            write_tool_no=d[OFF_WRITE_TOOL_NO],
            tool_class=d[OFF_TOOL_CLASS],
            angle=d[OFF_ANGLE],
            tool_diameter=tuple(d[OFF_TOOL_DIAM : OFF_TOOL_DIAM + 6]),
            tool_pitch=tuple(d[OFF_TOOL_PITCH : OFF_TOOL_PITCH + 6]),
            blade_count=d[OFF_BLADE_COUNT],
            edge_length=d[OFF_EDGE_LEN],
            shank_diameter=d[OFF_SHANK_DIAM],
            total_length=d[OFF_TOTAL_LEN],
            usage_time=d[OFF_USAGE_TIME],
        )


def build_poll_send_segment(
    device_id: int = 0x01,
    cmd: int = 0x01,
    payload: Optional[PollSendPayload] = None,
) -> bytes:
    """组轮询发送指令段：固定长度 0x22。"""
    if payload is None:
        data = bytes(POLL_DATA_LEN)
    else:
        data = payload.to_bytes()
    body = bytes([device_id & 0xFF, cmd & 0xFF]) + data
    segment = bytes([POLL_SEND_SEGMENT_LEN]) + body
    if len(segment) != POLL_SEND_SEGMENT_LEN or segment[0] != POLL_SEND_SEGMENT_LEN:
        raise ValueError("轮询指令段长度须为 0x22")
    return segment


def default_poll_send_segment() -> bytes:
    """轮询发送示例指令段（34 字节）：22 01 01 + 31 个 00。"""
    return build_poll_send_segment()


def default_poll_send_frame() -> bytes:
    """完整轮询发送帧（含 FE FE、MODBUS CRC、FA）。"""
    return build_frame(default_poll_send_segment())
