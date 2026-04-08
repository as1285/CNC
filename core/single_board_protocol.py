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

    segment: bytes  # 含首字节「指令长度」；须 len(segment)==segment[0]，容错解析时可能不一致
    crc_received: int
    crc_valid: bool
    # True：首字节「指令长度」== len(segment)；False：CRC 按实际字节算通过，但长度字段与实长不符
    length_byte_matches_segment: bool = True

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
    例：轮询发送 0x21 字节段 -> 首字节 0x21，其后 32 字节为「设备id+CMD+数据」…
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


def _try_parse_lenient_trailing_fa(
    data: bytes, start: int
) -> Optional[tuple[SingleBoardFrame, int]]:
    """
    当「指令长度」声称的字节数超过缓冲区实际长度，但整段 FE FE…FA 的 CRC 正确时，
    按「从长度字节到 CRC 前」的实际长度作为指令段解析（常见于长度字段多写 2 等错误）。
    """
    rem = len(data) - start
    if rem < 7:
        return None
    if data[start : start + 2] != FRAME_HEADER:
        return None
    if data[start + rem - 1] != FRAME_TAIL[0]:
        return None
    seglen = rem - 5
    if seglen < 1:
        return None
    seg_end = start + 2 + seglen
    segment = data[start + 2 : seg_end]
    crc_hi = data[seg_end]
    crc_lo = data[seg_end + 1]
    if data[seg_end + 2] != FRAME_TAIL[0]:
        return None
    crc_recv = (crc_hi << 8) | crc_lo
    crc_calc = crc16_modbus(segment)
    if crc_recv != crc_calc:
        return None
    lb = segment[0]
    length_ok = lb == len(segment)
    frame = SingleBoardFrame(
        segment=segment,
        crc_received=crc_recv,
        crc_valid=True,
        length_byte_matches_segment=length_ok,
    )
    return frame, start + rem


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
        return _try_parse_lenient_trailing_fa(data, start)
    seg_end = start + 2 + lb
    segment = data[start + 2 : seg_end]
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
        length_byte_matches_segment=True,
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


def _light_color_name(v: int) -> str:
    m = {0: "不亮", 1: "绿", 2: "红", 3: "蓝", 4: "白"}
    return m.get(v, f"值{v}")


def _door_name(v: int) -> str:
    m = {0: "关", 1: "开", 2: "不控制"}
    return m.get(v, f"值{v}")


def describe_poll_send_payload(data: bytes) -> str:
    """轮询发送数据区（长度字节之后、设备id/CMD 之后）→ 协议字段说明文本。"""
    if len(data) != POLL_DATA_LEN:
        return ""
    p = PollSendPayload.from_bytes(data)
    dh = " ".join(f"{x:02X}" for x in p.tool_diameter)
    ph = " ".join(f"{x:02X}" for x in p.tool_pitch)
    lines = [
        "  【轮询发送 · 数据区逐字段】（紧跟「设备id + CMD」之后，共 "
        f"{POLL_DATA_LEN} 字节）",
        f"  重置舵机零位: {p.reset_servo_zero} (0不校准 1校准)",
        f"  刀库门开关: {p.door_switch} ({_door_name(p.door_switch)})",
        f"  舵机速度: 高=0x{p.servo_speed_hi:02X} 低=0x{p.servo_speed_lo:02X}",
        f"  灯1~5: {p.light1} {_light_color_name(p.light1)}, "
        f"{p.light2} {_light_color_name(p.light2)}, "
        f"{p.light3} {_light_color_name(p.light3)}, "
        f"{p.light4} {_light_color_name(p.light4)}, "
        f"{p.light5} {_light_color_name(p.light5)} (0不亮1绿2红3蓝4白)",
        f"  亮度: {p.brightness}",
        f"  RFID功率: {p.rfid_power} (0~20)",
        f"  写入刀号: {p.write_tool_no} (0不写入 1~5刀号)",
        f"  刀类: {p.tool_class}  角度: {p.angle}",
        f"  刀具直径(6B): {dh}",
        f"  刀具螺距(6B): {ph}",
        f"  刀刃数: {p.blade_count}  刃长: {p.edge_length}  "
        f"刀柄径: {p.shank_diameter}  总长: {p.total_length}",
    ]
    return "\n".join(lines)


def describe_poll_response_payload(data: bytes) -> str:
    """
    轮询返回数据区字段示意（协议表「轮询数据返回」；段长因固件可能为 0x1D/0x1E 等）。
    数据区 = segment[3:]，下列下标相对 data[0]。
    """
    if len(data) < 4:
        return ""
    lines = [
        "  【轮询返回 · 数据区字段示意】",
        "  (下标从数据区首字节计；与固件表对齐时：刀库门运动、舵机状态、RFID、安装位、刀号…)",
    ]
    b = data
    lines.append(f"  [0] 刀库门是否在运动: {b[0]} (0未运动 1运动中)")
    if len(b) > 1:
        lines.append(f"  [1] 舵机状态码: {b[1]}")
    if len(b) > 2:
        lines.append(f"  [2] 当前RFID功率等: {b[2]}")
    if len(b) > 3:
        lines.append(f"  [3] 刀库安装位置: {b[3]} (约定 0/1 竖/横等以固件为准)")
    if len(b) > 4:
        lines.append(f"  [4] 刀号: {b[4]}")
    if len(b) > 5:
        lines.append(f"  [5] 刀类: {b[5]}")
    if len(b) > 6:
        lines.append(f"  [6] 角度: {b[6]}")
    rest = len(b) - 7
    if rest > 0:
        tail = " ".join(f"{x:02X}" for x in b[7:])
        lines.append(f"  [7..] 直径/螺距/刃长等及版本号等({rest} 字节): {tail}")
    return "\n".join(lines)


def format_single_board_protocol_detail(frame: SingleBoardFrame, index: int = 1) -> str:
    """帧结构 + CRC + 按协议逐字段说明（若可识别）。"""
    blocks = [format_frame_lines(frame, index)]
    seg = frame.segment
    data = frame.data_after_cmd
    if seg and len(data) == POLL_DATA_LEN:
        blocks.append(describe_poll_send_payload(data))
    elif seg and seg[0] == POLL_SEND_SEGMENT_LEN and len(data) != POLL_DATA_LEN:
        blocks.append(
            f"  (长度字节为 0x{POLL_SEND_SEGMENT_LEN:02X} 时数据区应为 {POLL_DATA_LEN} 字节，"
            f"当前 {len(data)} 字节，与协议不符；请补全数据或改正长度字节。)"
        )
    elif seg and seg[0] == 0x1D and len(data) >= 5:
        blocks.append(describe_poll_response_payload(data))
    elif seg and seg[0] == 0x1E and len(data) >= 5:
        blocks.append(describe_poll_response_payload(data))
    else:
        blocks.append(
            f"  (段长 0x{seg[0]:02X}，参数区 {len(data)} 字节；"
            f"非 0x{POLL_SEND_SEGMENT_LEN:02X} 轮询发送或未实现的返回布局时仅显示 HEX，见上行。)"
        )
    return "\n".join(blocks)


def format_frame_lines(frame: SingleBoardFrame, index: int) -> str:
    seg = frame.segment
    hex_full = seg.hex().upper()
    dev = frame.device_id
    cmd = frame.cmd
    dev_s = f"0x{dev:02X}" if dev is not None else "—"
    cmd_s = f"0x{cmd:02X}" if cmd is not None else "—"
    lb_note = ""
    if not frame.length_byte_matches_segment:
        lb_note = (
            f" 【注意】指令长度字节声称 0x{frame.length_byte:02X}（{frame.length_byte} 字节段），"
            f"实际本段 {len(seg)} 字节（CRC 按实际 {len(seg)} 字节校验通过；"
            f"组帧时应使首字节=段总长，或补全缺失数据）。"
        )
    lines = [
        f"帧 {index}: 指令长度字节=0x{frame.length_byte:02X} 实长={len(seg)} 字节 "
        f"设备id={dev_s} CMD={cmd_s} "
        f"MODBUS CRC={'通过' if frame.crc_valid else '失败'} (收到 0x{frame.crc_received:04X}){lb_note}",
        f"  指令段(HEX): {' '.join(hex_full[i : i + 2] for i in range(0, len(hex_full), 2))}",
    ]
    if len(seg) > 3:
        rest = seg[3:].hex().upper()
        lines.append(f"  参数区(HEX): {' '.join(rest[i : i + 2] for i in range(0, len(rest), 2))}")
    return "\n".join(lines)


# 轮询发送：指令长度字节 0x21（33 字节段 = 长度 + 设备id + CMD + 30 字节数据）
POLL_SEND_SEGMENT_LEN = 0x21
# segment[3:] 为数据区，共 30 字节（不含 FE FE；「指令长度」不含帧头）
POLL_DATA_LEN = POLL_SEND_SEGMENT_LEN - 3  # 30

# 数据区相对 segment[3] 的偏移（与协议表「长度字节之后」字段一致）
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
OFF_TOOL_DIAM = 14  # 6 字节
OFF_TOOL_PITCH = 20  # 6 字节
OFF_BLADE_COUNT = 26
OFF_EDGE_LEN = 27
OFF_SHANK_DIAM = 28
OFF_TOTAL_LEN = 29  # 数据区末字节（共 30 字节）


@dataclass
class PollSendPayload:
    """轮询发送数据区 segment[3:]，共 30 字节（位于「设备id、CMD」之后）。"""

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
        )


def build_poll_send_segment(
    device_id: int = 0x01,
    cmd: int = 0x01,
    payload: Optional[PollSendPayload] = None,
) -> bytes:
    """组轮询发送指令段：固定长度 0x21（33 字节）。"""
    if payload is None:
        data = bytes(POLL_DATA_LEN)
    else:
        data = payload.to_bytes()
    body = bytes([device_id & 0xFF, cmd & 0xFF]) + data
    segment = bytes([POLL_SEND_SEGMENT_LEN]) + body
    if len(segment) != POLL_SEND_SEGMENT_LEN or segment[0] != POLL_SEND_SEGMENT_LEN:
        raise ValueError("轮询指令段长度须为 0x21")
    return segment


def default_poll_send_segment() -> bytes:
    """轮询发送示例指令段（33 字节）：21 01 01 + 30 个 00。"""
    return build_poll_send_segment()


def default_poll_send_frame() -> bytes:
    """完整轮询发送帧（含 FE FE、MODBUS CRC、FA）。"""
    return build_frame(default_poll_send_segment())
