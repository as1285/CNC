"""
单板直连外设固件协议（与主控测试 CRC/帧布局完全独立）。

帧结构（协议文档）::
    FE FE | 指令长度 | 设备id | 指令CMD | 数据… | CRC高位 | CRC低位 | FA

- **CRC-16/MODBUS**（多项式 0xA001，初值 0xFFFF），与主控侧 `utils.crc_utils.calculate_crc` 不同。
- **CRC 计算范围**：不含帧头 FE FE；对「从指令长度字节起至数据末字节」整段做 MODBUS CRC。
- **指令长度字节 0x21**：表示 **含 FE FE 两字节帧头在内共 33（0x21）字节**；故 FE FE 之后、参与 CRC 的指令段长度为 **31 字节**（≠ 0x21）。其它指令仍满足「长度字节 == 该指令段字节数」。

**数据区（segment[3:]）28 字节**::
    14B 控制前缀 → 刀具直径 4B → 刀具螺距 4B → 使用时间 uint16 小端 → 刃数·刃长·柄径·总长 各 1B。

部分文档示例帧头为 AA 55、帧尾为校验和与 CRLF；本工具组帧仍为 FE FE + MODBUS CRC + FA。

**舵机监测响应**（整帧 37B）：FE FE + 指令段 32B（首字节 0x20）+ CRC2 + FA；字段见 `describe_servo_response_segment`。

**主轴末端反馈**（整帧 20B）：``5A 5A`` | 长度 ``0x14`` | 设备 ``0x02`` | … | 单字节校验（前 19 字节累加和低 8 位）；见 ``describe_spindle_end_feedback``。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Generator, List, Optional, Tuple

FRAME_HEADER = b"\xFE\xFE"
FRAME_TAIL = b"\xFA"

# 轮询：长度字段 0x21 表示「含 FE FE 帧头在内共 33 字节」，故 FE FE 之后参与 CRC 的指令段为 31 字节
POLL_LENGTH_BYTE = 0x21
POLL_CRC_SEGMENT_LEN = POLL_LENGTH_BYTE - 2  # 31
POLL_DATA_LEN = POLL_CRC_SEGMENT_LEN - 3  # 28（长度+设备+CMD 后）

# 舵机监测响应（协议表）：整帧 37B = FE FE + 指令段 32B + CRC2 + FA；指令段首字节 0x20=32
SERVO_RESPONSE_LENGTH_BYTE = 0x20
SERVO_RESPONSE_SEGMENT_LEN = 32


def crc_segment_len_from_length_byte(lb: int) -> int:
    """由长度字段得到 FE FE 之后、CRC 之前的指令段字节数。"""
    if lb == POLL_LENGTH_BYTE:
        return POLL_CRC_SEGMENT_LEN
    return lb


def _length_field_matches_segment(lb: int, seg_len: int) -> bool:
    if lb == POLL_LENGTH_BYTE:
        return seg_len == POLL_CRC_SEGMENT_LEN
    return lb == seg_len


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

    segment: bytes  # 含首字节「指令长度」；轮询发送 0x21 时 len(segment)==31，容错解析时可能不一致
    crc_received: int
    crc_valid: bool
    # True：长度字段与段长一致（轮询 0x21 对应 31 字节段）；False：CRC 通过但长度语义不符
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
    组完整帧。segment 为 FE FE 之后、CRC 之前的指令段（首字节为「指令长度」）。
    一般约定 segment[0] == len(segment)；轮询发送时首字节固定 0x21 且 len(segment)==31（0x21 表示含帧头共 33 字节）。
    """
    if not segment:
        raise ValueError("指令段为空")
    lb = segment[0]
    if not _length_field_matches_segment(lb, len(segment)):
        raise ValueError(
            f"指令长度字节为 0x{lb:02X}，与本段长度 {len(segment)} 字节不符；"
            "轮询发送时应为 31 字节且首字节 0x21，其它指令时首字节须等于段总长。"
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
    length_ok = _length_field_matches_segment(lb, len(segment))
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
    seg_len = crc_segment_len_from_length_byte(lb)
    total = 2 + seg_len + 2 + 1
    if start + total > len(data):
        return _try_parse_lenient_trailing_fa(data, start)
    seg_end = start + 2 + seg_len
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
        length_byte_matches_segment=_length_field_matches_segment(lb, len(segment)),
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
    """将文本解析为 bytes。

    支持：空格/逗号/换行分隔的片段；无分隔的连续十六进制（按每 2 个字符一字节）；
    片段形如 ``0xFF`` 表示单字节。
    """
    out = bytearray()
    for raw in text.replace(",", " ").split():
        part = raw.strip()
        if not part:
            continue
        if part.lower().startswith("0x"):
            v = int(part, 0)
            if not 0 <= v <= 255:
                raise ValueError(f"0x 形式字节须在 0–255: {part!r}")
            out.append(v)
            continue
        if not all(c in "0123456789abcdefABCDEF" for c in part):
            raise ValueError(f"含非十六进制字符: {part!r}")
        n = len(part)
        if n % 2 == 0:
            out.extend(int(part[i : i + 2], 16) for i in range(0, n, 2))
        else:
            v = int(part, 16)
            if not 0 <= v <= 255:
                raise ValueError(
                    "奇数位连续十六进制无法对应单字节；请改为偶数个字符（每字节 2 位十六进制）"
                )
            out.append(v)
    return bytes(out)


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
        f"  舵机速度: 十进制={(p.servo_speed_hi << 8) | (p.servo_speed_lo & 0xFF)} "
        f"(高=0x{p.servo_speed_hi:02X} 低=0x{p.servo_speed_lo:02X})",
        f"  灯1~5: {p.light1} {_light_color_name(p.light1)}, "
        f"{p.light2} {_light_color_name(p.light2)}, "
        f"{p.light3} {_light_color_name(p.light3)}, "
        f"{p.light4} {_light_color_name(p.light4)}, "
        f"{p.light5} {_light_color_name(p.light5)} (0不亮1绿2红3蓝4白)",
        f"  亮度: {p.brightness}",
        f"  RFID功率: {p.rfid_power} (0~20)",
        f"  写入刀号: {p.write_tool_no} (0不写入 1~5刀号)",
        f"  刀类: {p.tool_class}  角度: {p.angle}",
        f"  刀具直径(4B): {dh}",
        f"  刀具螺距(4B): {ph}",
        f"  使用时间: uint16 小端 — {p.usage_time}",
        f"  刃数/刃长/柄径/总长: 各 1 字节 — "
        f"{p.blade_count}, {p.edge_length}, {p.shank_diameter}, {p.total_length}",
    ]
    return "\n".join(lines)


def describe_poll_response_payload(data: bytes) -> str:
    """
    轮询返回数据区字段示意（协议表「轮询数据返回」；段长因固件可能为 0x1D/0x1E 等）。
    数据区 = segment[3:]，下列下标相对 data[0]。
    [7..] 中末尾 3 字节为版本号，按 v主.次.修订 显示（如 02 00 01→v2.0.1）。
    """
    if len(data) < 4:
        return ""
    b = data
    lines = [
        f"  [0] 刀库门是否在运动: {b[0]} (0未运动 1运动中)",
    ]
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
        if rest >= 3:
            vm, vn, vp = b[-3], b[-2], b[-1]
            ver = f"v{vm}.{vn}.{vp}"
            mid = b[7:-3]
            if mid:
                lines.append(
                    f"  [7..{len(b) - 4}] 直径/螺距/刃长等({len(mid)} 字节): "
                    + " ".join(f"{x:02X}" for x in mid)
                )
            lines.append(
                f"  [{len(b) - 3}..{len(b) - 1}] 版本号: {ver} "
                f"(HEX {vm:02X} {vn:02X} {vp:02X}；例 02 00 01→v2.0.1)"
            )
        else:
            tail = " ".join(f"{x:02X}" for x in b[7:])
            lines.append(f"  [7..] 数据尾({rest} 字节，不足3字节无法拆版本): {tail}")
    return "\n".join(lines)


def _f32_le(buf: bytes, off: int) -> float:
    return struct.unpack_from("<f", buf, off)[0]


def describe_servo_response_segment(segment: bytes) -> str:
    """
    舵机监测响应指令段（32 字节，byte2~byte33，相对协议表「整帧」下标）。
    segment[0]=长度 0x20；[1]命令 [2]子命令 [3]设备ID [4]舵机ID；
    [5:7]舵机速度 uint16 小端；[7:11]舵机1~4位置；[11:15]使能；[15:19]故障；
    [19:22][23:26]电压/电流 float32 小端（与版本字节区重叠时以固件为准）；
    版本号三段：协议表 byte26~28 = 整帧下标 [25][26][27] = 段内 [23][24][25]（例 v1.0.0→01 00 00）；
    [27:31]舵机1~4温度；[31]预留。
    """
    if len(segment) != SERVO_RESPONSE_SEGMENT_LEN:
        return ""
    s = segment
    # 与轮询发送侧一致：先高字节后低字节
    spd = ((s[5] & 0xFF) << 8) | (s[6] & 0xFF)
    v = _f32_le(s, 19)
    c = _f32_le(s, 23)
    lines = [
        "  【舵机监测响应 · 字段解析】（指令段 32 字节，IEEE754 浮点为 little-endian）",
        f"  [0] 长度: {s[0]} (0x{s[0]:02X})",
        f"  [1] 命令: 0x{s[1]:02X}",
        f"  [2] 子命令: 0x{s[2]:02X}",
        f"  [3] 设备ID: 0x{s[3]:02X}",
        f"  [4] 舵机ID: 0x{s[4]:02X}",
        f"  [5:6] 舵机速度: 十进制={spd} (HEX {s[5]:02X} {s[6]:02X})",
        f"  [7] 舵机1位置: {s[7]}",
        f"  [8] 舵机2位置: {s[8]}",
        f"  [9] 舵机3位置: {s[9]}",
        f"  [10] 舵机4位置: {s[10]}",
        f"  [11] 舵机1使能: {s[11]}",
        f"  [12] 舵机2使能: {s[12]}",
        f"  [13] 舵机3使能: {s[13]}",
        f"  [14] 舵机4使能: {s[14]}",
        f"  [15] 舵机1故障: {s[15]}",
        f"  [16] 舵机2故障: {s[16]}",
        f"  [17] 舵机3故障: {s[17]}",
        f"  [18] 舵机4故障: {s[18]}",
        f"  [19:22] 电压(float): {v:.6g}",
        f"  [23:26] 电流(float): {c:.6g}",
        f"  [23][24][25] 版本号: v{s[23]}.{s[24]}.{s[25]} "
        f"(HEX {s[23]:02X} {s[24]:02X} {s[25]:02X}；协议 byte26~28→整帧[25]~[27]→段内 23~25；例 v1.0.0→01 00 00)",
        f"  [27] 舵机1温度: {s[27]}",
        f"  [28] 舵机2温度: {s[28]}",
        f"  [29] 舵机3温度: {s[29]}",
        f"  [30] 舵机4温度: {s[30]}",
        f"  [31] 预留: {s[31]}",
    ]
    return "\n".join(lines)


def format_servo_response_frame_lines(frame: SingleBoardFrame, index: int = 1) -> str:
    """舵机监测响应帧的摘要行（与轮询发送段字段含义不同，勿混用 device/cmd 属性）。"""
    seg = frame.segment
    hex_full = seg.hex().upper()
    lb_note = ""
    if not frame.length_byte_matches_segment:
        lb_note = (
            f" 【注意】长度字节与段长关系见协议（0x20 对应 32 字节段）。"
        )
    cmd, sc, dev, sid = seg[1], seg[2], seg[3], seg[4]
    ver = f"v{seg[23]}.{seg[24]}.{seg[25]}"
    lines = [
        f"帧 {index}: 【舵机监测响应】长度=0x{frame.length_byte:02X} 段长={len(seg)}B "
        f"版本={ver} "
        f"命令=0x{cmd:02X} 子命令=0x{sc:02X} 设备ID=0x{dev:02X} 舵机ID=0x{sid:02X} "
        f"MODBUS CRC={'通过' if frame.crc_valid else '失败'} (收到 0x{frame.crc_received:04X}){lb_note}",
        f"  指令段(HEX): {' '.join(hex_full[i : i + 2] for i in range(0, len(hex_full), 2))}",
    ]
    if len(seg) > 5:
        tail = seg[5:].hex().upper()
        lines.append(
            f"  自舵机速度起(HEX): {' '.join(tail[i : i + 2] for i in range(0, len(tail), 2))}"
        )
    return "\n".join(lines)


def format_single_board_protocol_detail(frame: SingleBoardFrame, index: int = 1) -> str:
    """帧结构 + CRC + 按协议逐字段说明（若可识别）。"""
    seg = frame.segment
    if (
        seg
        and len(seg) == SERVO_RESPONSE_SEGMENT_LEN
        and seg[0] == SERVO_RESPONSE_LENGTH_BYTE
    ):
        return "\n".join(
            [
                format_servo_response_frame_lines(frame, index),
                describe_servo_response_segment(seg),
            ]
        )

    blocks = [format_frame_lines(frame, index)]
    seg = frame.segment
    data = frame.data_after_cmd
    if seg and len(data) == POLL_DATA_LEN:
        blocks.append(describe_poll_send_payload(data))
    elif seg and seg[0] == POLL_LENGTH_BYTE and len(data) != POLL_DATA_LEN:
        blocks.append(
            f"  (长度字节为 0x{POLL_LENGTH_BYTE:02X} 时数据区应为 {POLL_DATA_LEN} 字节，"
            f"当前 {len(data)} 字节，与协议不符；请补全数据或改正长度字节。)"
        )
    elif seg and seg[0] == 0x1D and len(data) >= 5:
        blocks.append(describe_poll_response_payload(data))
    elif seg and seg[0] == 0x1E and len(data) >= 5:
        blocks.append(describe_poll_response_payload(data))
    else:
        blocks.append(
            f"  (段长 0x{seg[0]:02X}，参数区 {len(data)} 字节；"
            f"非 0x{POLL_LENGTH_BYTE:02X} 轮询发送或未实现的返回布局时仅显示 HEX，见上行。)"
        )
    return "\n".join(blocks)


def format_frame_lines(frame: SingleBoardFrame, index: int) -> str:
    seg = frame.segment
    hex_full = seg.hex().upper()
    dev = frame.device_id
    cmd = frame.cmd
    dev_s = f"0x{dev:02X}" if dev is not None else "—"
    cmd_s = f"0x{cmd:02X}" if cmd is not None else "—"
    lines = [
        f"帧 {index}: 指令长度字节=0x{frame.length_byte:02X} 实长={len(seg)} 字节 "
        f"设备id={dev_s} CMD={cmd_s} "
        f"MODBUS CRC={'通过' if frame.crc_valid else '失败'} (收到 0x{frame.crc_received:04X})",
        f"  指令段(HEX): {' '.join(hex_full[i : i + 2] for i in range(0, len(hex_full), 2))}",
    ]
    if len(seg) > 3:
        rest = seg[3:].hex().upper()
        lines.append(f"  参数区(HEX): {' '.join(rest[i : i + 2] for i in range(0, len(rest), 2))}")
    return "\n".join(lines)


# POLL_LENGTH_BYTE / POLL_CRC_SEGMENT_LEN / POLL_DATA_LEN 见文件顶部常量

# 数据区相对 segment[3] 的偏移（28 字节）
# 14B 前缀 → 直径4 → 螺距4 → 使用时间2 → 刃数·刃长·柄径·总长 各1B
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
OFF_TOOL_DIAM = 14  # 4 字节（协议 byte19~22）
OFF_TOOL_PITCH = 18  # 4 字节（协议 byte23~26）
OFF_USAGE_TIME = 22  # uint16 LE
OFF_BLADE_COUNT = 24
OFF_EDGE_LEN = 25
OFF_SHANK_DIAM = 26
OFF_TOTAL_LEN = 27


def _u16_le(data: bytes, off: int) -> int:
    return int.from_bytes(data[off : off + 2], "little")


def _set_u16_le(buf: bytearray, off: int, v: int) -> None:
    buf[off : off + 2] = (int(v) & 0xFFFF).to_bytes(2, "little")


@dataclass
class PollSendPayload:
    """轮询发送数据区 segment[3:]，共 28 字节（「设备id、CMD」之后；长度字节 0x21 含帧头共 33 字节）。"""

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
    tool_diameter: Tuple[int, int, int, int] = (0, 0, 0, 0)
    tool_pitch: Tuple[int, int, int, int] = (0, 0, 0, 0)
    usage_time: int = 0  # 0~65535，uint16 小端
    blade_count: int = 0  # 0~255
    edge_length: int = 0
    shank_diameter: int = 0  # 线包 1 字节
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
        if len(self.tool_diameter) != 4:
            raise ValueError("刀具直径 须为 4 字节")
        if len(self.tool_pitch) != 4:
            raise ValueError("刀具螺距 须为 4 字节")
        for j, v in enumerate(self.tool_diameter):
            b[OFF_TOOL_DIAM + j] = _u8(f"tool_diameter[{j}]", v)
        for j, v in enumerate(self.tool_pitch):
            b[OFF_TOOL_PITCH + j] = _u8(f"tool_pitch[{j}]", v)
        _set_u16_le(b, OFF_USAGE_TIME, self.usage_time)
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
            tool_diameter=tuple(d[OFF_TOOL_DIAM : OFF_TOOL_DIAM + 4]),
            tool_pitch=tuple(d[OFF_TOOL_PITCH : OFF_TOOL_PITCH + 4]),
            usage_time=_u16_le(d, OFF_USAGE_TIME),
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
    """组轮询发送指令段：首字节 0x21，总长 31 字节（FE FE 之后、CRC 之前）。"""
    if payload is None:
        data = bytes(POLL_DATA_LEN)
    else:
        data = payload.to_bytes()
    body = bytes([device_id & 0xFF, cmd & 0xFF]) + data
    segment = bytes([POLL_LENGTH_BYTE]) + body
    if len(segment) != POLL_CRC_SEGMENT_LEN or segment[0] != POLL_LENGTH_BYTE:
        raise ValueError(
            f"轮询指令段须为 {POLL_CRC_SEGMENT_LEN} 字节且首字节为 0x{POLL_LENGTH_BYTE:02X}"
        )
    return segment


def default_poll_send_segment() -> bytes:
    """轮询发送示例指令段（31 字节）：21 01 01 + 28 个 00 数据。"""
    return build_poll_send_segment()


def default_poll_send_frame() -> bytes:
    """完整轮询发送帧（含 FE FE、MODBUS CRC、FA）。"""
    return build_frame(default_poll_send_segment())


# ---------------------------------------------------------------------------
# 主轴末端反馈（与 FE FE 刀库帧独立）：5A 5A | 长度 | … | 单字节校验
# 协议：总长 20 字节（0x14）；设备 ID 0x02；末字节为前 19 字节累加和低 8 位。
# ---------------------------------------------------------------------------

SPINDLE_END_HEADER = b"\x5A\x5A"
SPINDLE_END_LENGTH_BYTE = 0x14
SPINDLE_END_FRAME_SIZE = 20
SPINDLE_END_DEVICE_ID = 0x02


def spindle_end_checksum_byte(data_19: bytes) -> int:
    """第 20 字节校验：前 19 字节无符号累加，取低 8 位。"""
    if len(data_19) != 19:
        raise ValueError("须恰好 19 字节")
    return sum(data_19) & 0xFF


def verify_spindle_end_frame(raw: bytes) -> tuple[bool, str]:
    """校验主轴末端 20 字节反馈帧；通过时第二项为空串。"""
    if len(raw) != SPINDLE_END_FRAME_SIZE:
        return False, f"长度须为 {SPINDLE_END_FRAME_SIZE} 字节，当前 {len(raw)}"
    if raw[0:2] != SPINDLE_END_HEADER:
        return False, "帧头须为 5A 5A"
    if raw[2] != SPINDLE_END_LENGTH_BYTE:
        return (
            False,
            f"长度字节须为 0x{SPINDLE_END_LENGTH_BYTE:02X}（总帧长 20 字节），"
            f"收到 0x{raw[2]:02X}",
        )
    calc = spindle_end_checksum_byte(raw[0:19])
    if calc != raw[19]:
        return (
            False,
            f"校验和不符：按前 19 字节累加低 8 位=0x{calc:02X}，末字节=0x{raw[19]:02X}",
        )
    return True, ""


def build_spindle_end_feedback_frame(body_byte3_to_18: bytes) -> bytes:
    """
    组 20 字节反馈帧：``body_byte3_to_18`` 为协议 byte3～byte18，共 **16** 字节
    （设备 ID、软件版本、传感器…至三字节预留）。自动加 5A5A、长度 0x14、末字节校验。
    """
    if len(body_byte3_to_18) != 16:
        raise ValueError("body 须为 16 字节（协议 byte3～byte18）")
    frame_19 = (
        SPINDLE_END_HEADER + bytes([SPINDLE_END_LENGTH_BYTE]) + body_byte3_to_18
    )
    cs = spindle_end_checksum_byte(frame_19)
    return frame_19 + bytes([cs])


def describe_spindle_end_feedback(raw: bytes) -> str:
    """
    将 20 字节主轴末端反馈解析为可读文本（不强制校验通过，便于排错）。
    若长度/帧头/长度字节不符，仍尽量按偏移说明。
    """
    if len(raw) != SPINDLE_END_FRAME_SIZE:
        return f"【主轴末端】需要 {SPINDLE_END_FRAME_SIZE} 字节，当前 {len(raw)} 字节。"

    ok_cs, cs_msg = verify_spindle_end_frame(raw)
    b = raw
    dev = b[3]
    sw = b[4]
    tool_sensor = b[5]
    cyl = b[6]
    cool = b[7]
    rsv8 = b[8]
    rpm = (b[9] << 8) | b[10]
    rsv11 = b[11]
    power = b[12]
    rsv13 = b[13]
    hw = b[14]
    err = b[15]
    rsv16_18 = b[16:19]
    chk = b[19]

    tool_txt = "松开" if tool_sensor == 0 else ("夹紧" if tool_sensor == 1 else f"值{tool_sensor}")
    cyl_txt = "缩回" if cyl == 0 else ("伸出" if cyl == 1 else f"值{cyl}")
    cool_txt = "关" if cool == 0 else ("开" if cool == 1 else f"值{cool}")

    lines = [
        "【主轴末端反馈】5A 5A 协议（设备 0x02）",
        f"  HEX: {' '.join(f'{x:02X}' for x in raw)}",
        f"  校验: {'通过' if ok_cs else '失败 — ' + cs_msg}",
        f"  [3] 设备ID: 0x{dev:02X}"
        + (
            "（主轴末端）"
            if dev == SPINDLE_END_DEVICE_ID
            else "（与协议主轴末端 0x02 不一致）"
        ),
        f"  [4] 软件版本: 0x{sw:02X}",
        f"  [5] 刀具传感器: {tool_sensor} — {tool_txt}",
        f"  [6] 气缸传感器: {cyl} — {cyl_txt}",
        f"  [7] 冷却: {cool} — {cool_txt}",
        f"  [8] 预留: 0x{rsv8:02X}",
        f"  [9-10] 主轴转速(RPM): {rpm} (高字节 0x{b[9]:02X} 低字节 0x{b[10]:02X})",
        f"  [11] 预留: 0x{rsv11:02X}",
        f"  [12] 功率值: {power}",
        f"  [13] 预留: 0x{rsv13:02X}",
        f"  [14] 硬件版本: 0x{hw:02X}",
        f"  [15] 错误/状态码: 0x{err:02X} (二进制 {err:08b})",
        f"  [16-18] 预留: {' '.join(f'{x:02X}' for x in rsv16_18)}",
        f"  [19] 校验和: 0x{chk:02X}"
        + ("" if ok_cs else f"（期望 0x{spindle_end_checksum_byte(raw[0:19]):02X}）"),
    ]
    return "\n".join(lines)
