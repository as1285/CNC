"""
单板直连外设固件协议（与主控测试 CRC/帧布局完全独立）。

帧结构（协议文档）::
    FE FE | 指令长度 | 设备id | 指令CMD | 数据… | CRC高位 | CRC低位 | FA

- **CRC-16/MODBUS**（多项式 0xA001，初值 0xFFFF），与主控侧 `utils.crc_utils.calculate_crc` 不同。
- **CRC 计算范围**：不含帧头 FE FE；对「从指令长度字节起至数据末字节」整段做 MODBUS CRC。
- **指令长度字节 0x21**：表示 **含 FE FE 两字节帧头在内共 33（0x21）字节**；故 FE FE 之后、参与 CRC 的指令段长度为 **31 字节**（≠ 0x21）。**主轴末端/副控轮询发送** 长度字节协议固定 **0x12**，指令段仍为 **16 字节**。其它指令一般满足「长度字节 == 该指令段字节数」。

**数据区（segment[3:]）28 字节**::
    14B 控制前缀 → 刀具直径 4B → 刀具螺距 4B → 刃数·刃长·柄径·总长 各 1B → **使用时间 uint16 小端（末 2B，紧挨数据区末尾）**。

**刀库·轮询数据返回**（协议表整帧 byte0～byte31，共 32B 示例布局）::
    ``FE FE`` | 长度 ``0x1E`` | 设备 ``0x01`` | CMD ``0x01`` | 参数区 24B（byte5 刀库门状态 0关/1开/2半开；byte6 舵机状态码；byte7 RFID 功率；byte8 安装 1竖/0横；byte9 刀号；byte10 刀类；byte11 角度；byte12～15 直径 4B；byte16～19 螺距 4B；byte20 刀刃数；byte21 刃长；byte22 柄径；byte23 总长；byte24～25 使用时间 uint16 小端；byte26～28 版本；）| CRC16 | ``0xFA``。
    解析入参 ``data`` = ``segment[3:]``，下标 0 对应整帧 byte5；见 ``describe_poll_response_payload``。

部分文档示例帧头为 AA 55、帧尾为校验和与 CRLF；本工具组帧仍为 FE FE + MODBUS CRC + FA。

**舵机监测响应**（整帧 37B）：FE FE + 指令段 32B（首字节 0x20）+ CRC2 + FA；字段见 `describe_servo_response_segment`。

**主轴末端·轮询数据发送**（整帧 21B）：``FE FE`` | 指令长度字节 **固定 ``0x12``**（指令段仍为 16B，该字节与段长数值不一致时以设备为准）| 设备 ``0x03`` | CMD ``0x01`` | 探针/拉刀、灯光与测距、步进参数… | **MODBUS CRC16** | 帧尾 ``0xFA``；见 ``verify_spindle_end_frame`` / ``describe_spindle_end_feedback``（21B 分支）。

**主轴末端·轮询数据返回**（整帧 22B）：``FE FE`` | 指令长度（参与 CRC 的段首字节，**段长 17B 时须为 0x11**；文档亦见写作 ``0x13``，解析时以 17 字节段做 CRC）| 设备 ``0x03`` | CMD ``0x01`` | 探针/拉刀电机状态 | byte7 bit0 毛刷脱落 | 主轴温度 float32（大端）| 激光测距 float32（大端）| 版本号 3B | CRC16 | ``0xFA``；见 ``verify_spindle_end_poll_response_frame``。

**副控制器板**（整帧 21B，与上者同帧型/CRC）：**轮询数据发送** 字段同主轴末端轮询；**反馈回传** 见 ``describe_sub_controller_feedback``；校验 ``verify_sub_controller_frame``。

**第四轴**：**轮询发送** 整帧 9B（Len ``0x06``，CRC 段 4B）；协议表 **byte5 步进使能控制**（0:失能，1:使能）。**轮询接收** 整帧 14B（Len ``0x09``，指令段 9B）；设备 ``0x04``、CMD ``0x01``；见 ``build_fourth_axis_send_frame`` / ``describe_fourth_axis_recv``。

**电动虎钳**：**轮询发送 / 轮询接收** 整帧均为 14B（指令段 9B，Len ``0x09``；协议表发送 Len 常写作 ``0x0A`` 时以 14B 整帧为准）；设备 ``0x05``、CMD ``0x01``；见 ``describe_electric_vise_send`` / ``describe_electric_vise_recv``。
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

# 刀库·轮询数据返回：文档长度字节 0x1E→参与 CRC 的指令段 30B（FE FE 后至 CRC 前）；参数区 24B 见 describe_poll_response_payload
POLL_RESPONSE_LENGTH_BYTE = 0x1E
POLL_RESPONSE_CRC_SEGMENT_LEN = POLL_RESPONSE_LENGTH_BYTE  # 与「首字节=段长」约定一致时为 30
# 参数区相对 segment[3] / 整帧 byte5～byte28
POLL_RESPONSE_PARAM_LEN = 24

# 舵机监测响应（协议表）：整帧 37B = FE FE + 指令段 32B + CRC2 + FA；指令段首字节 0x20=32
SERVO_RESPONSE_LENGTH_BYTE = 0x20
SERVO_RESPONSE_SEGMENT_LEN = 32

# 主轴末端 / 副控轮询发送：协议固定长度字节 0x12，参与 CRC 的指令段 16B（≠ 0x12）
SPINDLE_END_FE_LENGTH_BYTE = 0x12
SPINDLE_END_FE_LENGTH_BYTE_LEGACY = 0x10
SPINDLE_END_FE_SEGMENT_LEN = 16

# 主轴末端·轮询返回：指令段 17B；长度字节 0x11 或文档 0x13（均按 17B 段算 CRC）
SPINDLE_END_RESP_SEGMENT_LEN = 17
SPINDLE_END_RESP_LENGTH_BYTE = 0x11
SPINDLE_END_RESP_LENGTH_BYTE_DOC_ALT = 0x13
SPINDLE_END_RESP_FRAME_SIZE = 2 + SPINDLE_END_RESP_SEGMENT_LEN + 2 + 1  # 22


def crc_segment_len_from_length_byte(lb: int) -> int:
    """由长度字段得到 FE FE 之后、CRC 之前的指令段字节数。"""
    if lb == POLL_LENGTH_BYTE:
        return POLL_CRC_SEGMENT_LEN
    if lb == POLL_RESPONSE_LENGTH_BYTE:
        return POLL_RESPONSE_CRC_SEGMENT_LEN
    if lb in (SPINDLE_END_FE_LENGTH_BYTE, SPINDLE_END_FE_LENGTH_BYTE_LEGACY):
        return SPINDLE_END_FE_SEGMENT_LEN
    if lb in (SPINDLE_END_RESP_LENGTH_BYTE, SPINDLE_END_RESP_LENGTH_BYTE_DOC_ALT):
        return SPINDLE_END_RESP_SEGMENT_LEN
    return lb


def _length_field_matches_segment(lb: int, seg_len: int) -> bool:
    """???????????????????????"""
    if lb == POLL_LENGTH_BYTE:
        return seg_len == POLL_CRC_SEGMENT_LEN
    if lb == POLL_RESPONSE_LENGTH_BYTE:
        return seg_len == POLL_RESPONSE_CRC_SEGMENT_LEN
    if lb in (SPINDLE_END_FE_LENGTH_BYTE, SPINDLE_END_FE_LENGTH_BYTE_LEGACY):
        return seg_len == SPINDLE_END_FE_SEGMENT_LEN
    if lb in (SPINDLE_END_RESP_LENGTH_BYTE, SPINDLE_END_RESP_LENGTH_BYTE_DOC_ALT):
        return seg_len == SPINDLE_END_RESP_SEGMENT_LEN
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

    segment: bytes  # 含首字节「指令长度」；轮询 0x21→31B；主轴/副控 0x12→16B；容错解析时可能不一致
    crc_received: int
    crc_valid: bool
    # True：长度字段与段长一致（含 0x21/31、0x12/16 等特例）；False：CRC 通过但长度语义不符
    length_byte_matches_segment: bool = True

    @property
    def length_byte(self) -> int:
        """??????????????"""
        return self.segment[0] if self.segment else 0

    @property
    def device_id(self) -> Optional[int]:
        """????????? ID?"""
        return self.segment[1] if len(self.segment) > 1 else None

    @property
    def cmd(self) -> Optional[int]:
        """????????????"""
        return self.segment[2] if len(self.segment) > 2 else None

    @property
    def data_after_cmd(self) -> bytes:
        """???????????????"""
        return self.segment[3:] if len(self.segment) > 3 else b""


def build_frame(segment: bytes) -> bytes:
    """
    组完整帧。segment 为 FE FE 之后、CRC 之前的指令段（首字节为「指令长度」）。
    一般约定 segment[0] == len(segment)；轮询发送时首字节固定 0x21 且 len(segment)==31（0x21 表示含帧头共 33 字节）；
    主轴末端/副控轮询发送首字节固定 0x12 且 len(segment)==16。
    """
    if not segment:
        raise ValueError("指令段为空")
    lb = segment[0]
    if not _length_field_matches_segment(lb, len(segment)):
        raise ValueError(
            f"指令长度字节为 0x{lb:02X}，与本段长度 {len(segment)} 字节不符；"
            "轮询发送时应为 31 字节且首字节 0x21；主轴/副控轮询为 16 字节且首字节 0x12；"
            "其它指令时首字节须等于段总长。"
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
    """??????????????????"""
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
    """????????????????????"""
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
    """???????????????"""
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
    """??????????????"""
    m = {0: "不亮", 1: "绿", 2: "红", 3: "蓝", 4: "白"}
    return m.get(v, f"值{v}")


def _door_name(v: int) -> str:
    """????????????????"""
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
        f"  刃数/刃长/柄径/总长: 各 1 字节 — "
        f"{p.blade_count}, {p.edge_length}, {p.shank_diameter}, {p.total_length}",
        f"  使用时间: uint16 小端（数据区末 2B）— {p.usage_time}",
    ]
    return "\n".join(lines)


def _tool_mag_poll_response_door_name(v: int) -> str:
    """?????????????????"""
    m = {0: "关门", 1: "开门", 2: "半开"}
    return m.get(v, f"未文档值{v}")


def _tool_mag_poll_response_mount_name(v: int) -> str:
    # 协议：1/0 — 竖/横
    """???????????????"""
    m = {1: "竖装", 0: "横装"}
    return m.get(v, f"未文档值{v}")


def describe_poll_response_payload(data: bytes) -> str:
    """
    刀库「轮询数据返回」参数区（协议表整帧 byte5～byte28，共 24 字节）。

    入参 ``data`` = 指令段 ``segment[3:]``（紧接长度、设备 id、CMD 之后），
    下标 0 对应整帧 byte5。长度字节常见 ``0x1E``（指令段 30B）、亦见 ``0x1D`` 等；
    若 ``len(data)`` 大于 `POLL_RESPONSE_PARAM_LEN`，末尾多出的字节以「表外/保留」列出。
    """
    if not data:
        return ""
    b = data
    lines = [
        "  【刀库·轮询数据返回·参数区】"
        f"（下标相对 segment[3]，即整帧 byte 下标 = 本下标+5；文档共 {POLL_RESPONSE_PARAM_LEN}B）",
    ]
    lines.append(
        f"  [0] 刀库门状态(整帧byte5): {b[0]} — {_tool_mag_poll_response_door_name(b[0])}"
    )
    if len(b) > 1:
        lines.append(f"  [1] 舵机状态码(整帧byte6): {b[1]}")
    if len(b) > 2:
        lines.append(f"  [2] 当前RFID功率(整帧byte7): {b[2]}")
    if len(b) > 3:
        lines.append(
            f"  [3] 刀库安装位置(整帧byte8): {b[3]} — "
            f"{_tool_mag_poll_response_mount_name(b[3])}"
        )
    if len(b) > 4:
        lines.append(f"  [4] 刀号(整帧byte9, 文档1~5): {b[4]}")
    if len(b) > 5:
        lines.append(f"  [5] 刀类(整帧byte10): {b[5]}")
    if len(b) > 6:
        lines.append(f"  [6] 角度(整帧byte11): {b[6]}")
    if len(b) >= 11:
        dh = " ".join(f"{x:02X}" for x in b[7:11])
        d_u32 = int.from_bytes(b[7:11], "little")
        lines.append(
            f"  [7:10] 刀具直径（独立参数，4B 小端 uint32；整帧 byte12~15）"
            f"HEX {dh}；十进制: {d_u32}"
        )
    elif len(b) > 7:
        lines.append(
            "  [7..] 刀具直径(不完整): " + " ".join(f"{x:02X}" for x in b[7:])
        )
    if len(b) >= 15:
        ph = " ".join(f"{x:02X}" for x in b[11:15])
        p_u32 = int.from_bytes(b[11:15], "little")
        lines.append(
            f"  [11:14] 刀具螺距（独立参数，4B 小端 uint32；整帧 byte16~19）"
            f"HEX {ph}；十进制: {p_u32}"
        )
    elif len(b) > 11:
        lines.append(
            "  [11..] 刀具螺距(不完整): " + " ".join(f"{x:02X}" for x in b[11:])
        )
    if len(b) > 15:
        lines.append(f"  [15] 刀刃数(整帧byte20): {b[15]}")
    if len(b) > 16:
        lines.append(f"  [16] 刃长(整帧byte21): {b[16]} (0x{b[16]:02X})")
    if len(b) > 17:
        lines.append(f"  [17] 刀柄直径(整帧byte22): {b[17]}")
    if len(b) > 18:
        lines.append(f"  [18] 总长(整帧byte23): {b[18]}")
    if len(b) >= 21:
        ut = int.from_bytes(b[19:21], "little")
        lines.append(
            f"  [19:20] 使用时间 uint16 小端(整帧byte24~25): {ut}"
        )
    elif len(b) > 19:
        lines.append(
            "  [19:20] 使用时间(不完整): "
            + " ".join(f"{x:02X}" for x in b[19:])
        )
    if len(b) >= 24:
        vm, vn, vp = b[21], b[22], b[23]
        lines.append(
            f"  [21:23] 版本号(整帧byte26~28): v{vm}.{vn}.{vp} "
            f"(HEX {vm:02X} {vn:02X} {vp:02X}；例 v1.0.0→01 00 00)"
        )
    elif len(b) > 21:
        lines.append(
            "  [21..] 版本号(不完整): " + " ".join(f"{x:02X}" for x in b[21:])
        )
    if len(b) > POLL_RESPONSE_PARAM_LEN:
        tail = b[POLL_RESPONSE_PARAM_LEN:]
        lines.append(
            f"  [{POLL_RESPONSE_PARAM_LEN}..] 参数区尾段({len(tail)}B，表外/保留): "
            + " ".join(f"{x:02X}" for x in tail)
        )
    return "\n".join(lines)


def _f32_le(buf: bytes, off: int) -> float:
    """??? IEEE754 ?????? float32?"""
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
    elif seg and seg[0] in (0x1D, POLL_RESPONSE_LENGTH_BYTE) and len(data) >= 1:
        blocks.append(describe_poll_response_payload(data))
    elif (
        seg
        and len(seg) == SPINDLE_END_RESP_SEGMENT_LEN
        and seg[0]
        in (SPINDLE_END_RESP_LENGTH_BYTE, SPINDLE_END_RESP_LENGTH_BYTE_DOC_ALT)
        and seg[1] == SPINDLE_END_FE_DEVICE_ID
        and seg[2] == SPINDLE_END_FE_CMD
    ):
        cr = frame.crc_received
        raw22 = (
            FRAME_HEADER
            + seg
            + bytes([(cr >> 8) & 0xFF, cr & 0xFF, FRAME_TAIL[0]])
        )
        blocks.append(describe_spindle_end_poll_response(raw22))
    elif (
        seg
        and len(seg) == SPINDLE_END_FE_SEGMENT_LEN
        and seg[0]
        in (SPINDLE_END_FE_LENGTH_BYTE, SPINDLE_END_FE_LENGTH_BYTE_LEGACY)
        and seg[1] == SPINDLE_END_FE_DEVICE_ID
        and seg[2] == SPINDLE_END_FE_CMD
    ):
        cr = frame.crc_received
        raw21 = (
            FRAME_HEADER
            + seg
            + bytes([(cr >> 8) & 0xFF, cr & 0xFF, FRAME_TAIL[0]])
        )
        blocks.append(_describe_spindle_end_poll_send_frame(raw21))
    else:
        blocks.append(
            f"  (段长 0x{seg[0]:02X}，参数区 {len(data)} 字节；"
            f"非 0x{POLL_LENGTH_BYTE:02X} 轮询发送或未实现的返回布局时仅显示 HEX，见上行。)"
        )
    return "\n".join(blocks)


def format_single_board_peripheral_exchange(
    sent: bytes,
    recv: bytes,
    *,
    sent_hex_line: str = "",
    recv_hex_line: str = "",
    no_recv: bool = False,
) -> str:
    """单板 MODBUS（FE FE … FA）：一次外设收发写入「测试结果」的正文（与主控 ``_parse_frame`` 独立）。"""

    def _format_side(buf: bytes) -> str:
        """???????????????????"""
        if not buf:
            return "（空）\n"
        frames = parse_all(buf)
        if frames:
            return (
                "\n".join(
                    format_single_board_protocol_detail(fr, index=i + 1)
                    for i, fr in enumerate(frames)
                )
                + "\n"
            )
        if buf.startswith(FRAME_HEADER):
            fb = describe_spindle_end_feedback(buf)
            if not fb.startswith("【主轴末端】帧头非"):
                return fb + "\n"
        hx = " ".join(f"{b:02X}" for b in buf)
        return (
            "未按单板 MODBUS 切出完整 FE FE…FA 帧（长度/CRC/帧尾请核对）。\n"
            f"HEX: {hx}\n"
        )

    lines: list[str] = ["=== 单板协议 · 解析结果 ===\n\n"]
    if sent_hex_line:
        lines.append(f"已发送: {sent_hex_line}\n")
    if no_recv:
        lines.append("收到响应: （无）\n")
    elif recv_hex_line:
        lines.append(f"收到响应: {recv_hex_line}\n")
    lines.append("\n【已发送】\n")
    lines.append(_format_side(sent) if sent else "（无）\n")
    lines.append("\n【接收】\n")
    if no_recv or not recv:
        lines.append("未收到响应。\n" if no_recv else "（空）\n")
    else:
        # 主轴末端轮询返回 22B：单独输出「响应数据解析」，避免淹没在通用帧摘要中
        if (
            len(recv) >= SPINDLE_END_RESP_FRAME_SIZE
            and recv.startswith(FRAME_HEADER)
            and recv[2]
            in (SPINDLE_END_RESP_LENGTH_BYTE, SPINDLE_END_RESP_LENGTH_BYTE_DOC_ALT)
            and recv[3] == SPINDLE_END_FE_DEVICE_ID
            and recv[4] == SPINDLE_END_FE_CMD
        ):
            lines.append("【响应数据解析】主轴末端·轮询返回\n\n")
            lines.append(describe_spindle_end_poll_response(recv))
            lines.append("\n")
        else:
            lines.append(_format_side(recv))
    return "".join(lines)


def format_frame_lines(frame: SingleBoardFrame, index: int) -> str:
    """??????????????"""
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
# 14B 前缀 → 直径4 → 螺距4 → 刃数·刃长·柄径·总长 各1B → 使用时间 uint16 小端（末 2B）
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
OFF_BLADE_COUNT = 22
OFF_EDGE_LEN = 23
OFF_SHANK_DIAM = 24
OFF_TOTAL_LEN = 25
OFF_USAGE_TIME = 26  # uint16 LE，数据区最后 2 字节（相对 segment[3] 下标 26~27）


def _u16_le(data: bytes, off: int) -> int:
    """????????? 16 ???????"""
    return int.from_bytes(data[off : off + 2], "little")


def _u32_le(data: bytes, off: int) -> int:
    """????????? 32 ???????"""
    return int.from_bytes(data[off : off + 4], "little")


def _set_u16_le(buf: bytearray, off: int, v: int) -> None:
    """???? 16 ?????????????"""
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
        """?????????? 28 ??????"""
        b = bytearray(POLL_DATA_LEN)

        def _u8(name: str, v: int) -> int:
            """?????????????"""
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
        b[OFF_BLADE_COUNT] = _u8("blade_count", self.blade_count)
        b[OFF_EDGE_LEN] = _u8("edge_length", self.edge_length)
        b[OFF_SHANK_DIAM] = _u8("shank_diameter", self.shank_diameter)
        b[OFF_TOTAL_LEN] = _u8("total_length", self.total_length)
        _set_u16_le(b, OFF_USAGE_TIME, self.usage_time)
        if len(b) != POLL_DATA_LEN:
            raise RuntimeError("内部错误：负载长度")
        return bytes(b)

    @classmethod
    def from_bytes(cls, data: bytes) -> "PollSendPayload":
        """? 28 ????????????????"""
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


# 整帧 36B = FE FE + 31B 指令段 + CRC(2) + FA
POLL_SEND_FRAME_SIZE = 2 + POLL_CRC_SEGMENT_LEN + 2 + 1


def verify_poll_send_frame(raw: bytes) -> tuple[bool, str]:
    """校验刀库（轮询 0x21）整帧：帧头/长度/CRC/帧尾。设备默认 0x01、CMD 0x01 与 `build_poll_send_segment` 一致。"""
    if len(raw) != POLL_SEND_FRAME_SIZE:
        return (
            False,
            f"刀库轮询整帧须为 {POLL_SEND_FRAME_SIZE} 字节，当前 {len(raw)}",
        )
    if raw[0:2] != FRAME_HEADER:
        return False, "帧头须为 FE FE"
    if raw[-1] != FRAME_TAIL[0]:
        return False, f"帧尾须为 0x{FRAME_TAIL[0]:02X}"
    segment = raw[2 : 2 + POLL_CRC_SEGMENT_LEN]
    if len(segment) != POLL_CRC_SEGMENT_LEN:
        return False, "指令段长度异常"
    if segment[0] != POLL_LENGTH_BYTE:
        return (
            False,
            f"轮询段首字节须为 0x{POLL_LENGTH_BYTE:02X}（0x{segment[0]:02X}）",
        )
    off = 2 + POLL_CRC_SEGMENT_LEN
    crc_recv = (raw[off] << 8) | raw[off + 1]
    crc_calc = crc16_modbus(segment)
    if crc_recv != crc_calc:
        return (
            False,
            f"MODBUS CRC 不符：收到 0x{crc_recv:04X}，计算 0x{crc_calc:04X}",
        )
    return True, ""


# ---------------------------------------------------------------------------
# 主轴末端·轮询数据发送（与刀库同属 FE FE + MODBUS CRC + FA）
# 指令段 16B：首字节长度字段协议固定 0x12（见文件顶部 SPINDLE_END_FE_*）；设备 0x03、CMD 0x01、数据 13B。
# 整帧：FE FE + 16B 指令段 + CRC 高/低 + FA = 21 字节（协议表 byte0～byte20）。
# 步数/速度：高字节在前（大端 uint16）。
# ---------------------------------------------------------------------------

SPINDLE_END_FE_DEVICE_ID = 0x03
SPINDLE_END_FE_CMD = 0x01
SPINDLE_END_FE_FRAME_SIZE = 2 + SPINDLE_END_FE_SEGMENT_LEN + 2 + 1  # 21

# 轮询数据返回帧长、长度字节见文件顶部 SPINDLE_END_RESP_*

_SPINDLE_PROBE_STATE_TXT = (
    "0:不运动",
    "1:上升转到限位",
    "2:下降转到限位",
    "3:上升转指定步数",
    "4:下降转指定步数",
)
_SPINDLE_PULL_STATE_TXT = (
    "0:不运动",
    "1:上升转到限位（紧刀）",
    "2:下降转到限位(松刀)",
    "3:上升转指定步数",
    "4:下降转指定步数",
)


def _spindle_fe_u16_be(seg: bytes, off: int) -> int:
    """协议表「高字节」「低字节」→ 大端无符号 16 位。"""
    return (seg[off] << 8) | seg[off + 1]


def verify_spindle_end_poll_response_frame(raw: bytes) -> tuple[bool, str]:
    """校验主轴末端「轮询数据返回」帧（22B：FE FE、17B 指令段、MODBUS CRC、FA）。"""
    if len(raw) < SPINDLE_END_RESP_FRAME_SIZE:
        return (
            False,
            f"轮询返回帧须至少 {SPINDLE_END_RESP_FRAME_SIZE} 字节，当前 {len(raw)}",
        )
    raw = raw[:SPINDLE_END_RESP_FRAME_SIZE]
    if raw[0:2] != FRAME_HEADER:
        return False, "帧头须为 FE FE"
    if raw[-1] != FRAME_TAIL[0]:
        return False, "帧尾须为 FA"
    segment = raw[2 : 2 + SPINDLE_END_RESP_SEGMENT_LEN]
    if len(segment) != SPINDLE_END_RESP_SEGMENT_LEN:
        return False, "指令段长度异常"
    lb = segment[0]
    if lb not in (
        SPINDLE_END_RESP_LENGTH_BYTE,
        SPINDLE_END_RESP_LENGTH_BYTE_DOC_ALT,
    ):
        return (
            False,
            f"指令长度须为 0x{SPINDLE_END_RESP_LENGTH_BYTE:02X}（或文档 0x{SPINDLE_END_RESP_LENGTH_BYTE_DOC_ALT:02X}），收到 0x{lb:02X}",
        )
    if segment[1] != SPINDLE_END_FE_DEVICE_ID:
        return (
            False,
            f"设备 ID 须为 0x{SPINDLE_END_FE_DEVICE_ID:02X}，收到 0x{segment[1]:02X}",
        )
    if segment[2] != SPINDLE_END_FE_CMD:
        return (
            False,
            f"CMD 须为 0x{SPINDLE_END_FE_CMD:02X}，收到 0x{segment[2]:02X}",
        )
    crc_recv = (raw[19] << 8) | raw[20]
    crc_calc = crc16_modbus(segment)
    if crc_recv != crc_calc:
        return (
            False,
            f"CRC 不符：计算 0x{crc_calc:04X}，收到 0x{crc_recv:04X}",
        )
    return True, ""


def verify_spindle_end_frame(raw: bytes) -> tuple[bool, str]:
    """校验主轴末端轮询「数据发送」帧（FE FE、长度字节 0x12、设备 0x03、MODBUS CRC、FA）。"""
    if len(raw) != SPINDLE_END_FE_FRAME_SIZE:
        return (
            False,
            f"长度须为 {SPINDLE_END_FE_FRAME_SIZE} 字节，当前 {len(raw)}",
        )
    if raw[0:2] != FRAME_HEADER:
        return False, "帧头须为 FE FE"
    if raw[-1] != FRAME_TAIL[0]:
        return False, "帧尾须为 FA"
    segment = raw[2 : 2 + SPINDLE_END_FE_SEGMENT_LEN]
    if len(segment) != SPINDLE_END_FE_SEGMENT_LEN:
        return False, "指令段长度异常"
    if segment[0] not in (
        SPINDLE_END_FE_LENGTH_BYTE,
        SPINDLE_END_FE_LENGTH_BYTE_LEGACY,
    ):
        return (
            False,
            f"指令长度须为 0x{SPINDLE_END_FE_LENGTH_BYTE:02X}（或旧版 0x{SPINDLE_END_FE_LENGTH_BYTE_LEGACY:02X}），收到 0x{segment[0]:02X}",
        )
    if segment[1] != SPINDLE_END_FE_DEVICE_ID:
        return (
            False,
            f"设备 ID 须为 0x{SPINDLE_END_FE_DEVICE_ID:02X}，收到 0x{segment[1]:02X}",
        )
    crc_recv = (raw[18] << 8) | raw[19]
    crc_calc = crc16_modbus(segment)
    if crc_recv != crc_calc:
        return (
            False,
            f"CRC 不符：计算 0x{crc_calc:04X}，收到 0x{crc_recv:04X}",
        )
    return True, ""


def build_spindle_end_poll_segment(
    probe_state: int,
    pull_state: int,
    lights_laser_byte: int,
    probe_steps: int,
    probe_speed: int,
    pull_steps: int,
    pull_speed: int,
    fan_pwm: int,
    laser_pwm: int,
) -> bytes:
    """组 16 字节指令段（首字节固定 0x12）。步数/速度按大端写入 16 位字段。"""
    body = bytes(
        [
            probe_state & 0xFF,
            pull_state & 0xFF,
            lights_laser_byte & 0xFF,
            (probe_steps >> 8) & 0xFF,
            probe_steps & 0xFF,
            (probe_speed >> 8) & 0xFF,
            probe_speed & 0xFF,
            (pull_steps >> 8) & 0xFF,
            pull_steps & 0xFF,
            (pull_speed >> 8) & 0xFF,
            pull_speed & 0xFF,
            fan_pwm & 0xFF,
            laser_pwm & 0xFF,
        ]
    )
    if len(body) != 13:
        raise ValueError("内部错误：数据区长度")
    segment = (
        bytes([SPINDLE_END_FE_LENGTH_BYTE])
        + bytes([SPINDLE_END_FE_DEVICE_ID, SPINDLE_END_FE_CMD])
        + body
    )
    if len(segment) != SPINDLE_END_FE_SEGMENT_LEN:
        raise ValueError("内部错误：指令段长度")
    return segment


def build_spindle_end_example_feedback() -> bytes:
    """示例轮询帧：设备 0x03、CMD 0x01，参数与预留全 0，CRC 由 ``build_frame`` 计算。"""
    seg = build_spindle_end_poll_segment(0, 0, 0, 0, 0, 0, 0, 0, 0)
    return build_frame(seg)


def _fmt_spindle_motion(v: int, table: tuple[str, ...]) -> str:
    """?????????????????"""
    if 0 <= v < len(table):
        return table[v]
    return f"未定义值 {v}"


def _fmt_spindle_resp_probe(v: int) -> str:
    """轮询返回：1/0/2/3 → 降/升/中间/在运动（协议表 byte5）。"""
    m = {0: "升", 1: "降", 2: "中间", 3: "在运动"}
    return m.get(v, f"未定义值 {v}")


def _fmt_spindle_resp_pull(v: int) -> str:
    """轮询返回：1/0/2/3 → 紧/松/中间/在运动（协议表 byte6）。"""
    m = {0: "松", 1: "紧", 2: "中间", 3: "在运动"}
    return m.get(v, f"未定义值 {v}")


def describe_spindle_end_poll_response(raw: bytes) -> str:
    """主轴末端「轮询数据返回」22B 帧字段说明（协议表 byte0～byte21）。"""
    total = len(raw)
    if total < SPINDLE_END_RESP_FRAME_SIZE:
        return (
            f"【主轴末端·轮询数据返回】需要至少 {SPINDLE_END_RESP_FRAME_SIZE} 字节，当前 {total} 字节。"
        )
    chunk = raw[:SPINDLE_END_RESP_FRAME_SIZE]
    ok, msg = verify_spindle_end_poll_response_frame(chunk)
    segment = chunk[2 : 2 + SPINDLE_END_RESP_SEGMENT_LEN]
    s = segment
    probe = s[3]
    pull = s[4]
    brush = bool(s[5] & 1)
    temp_f = struct.unpack(">f", bytes(s[6:10]))[0]
    laser_f = struct.unpack(">f", bytes(s[10:14]))[0]
    v1, v2, v3 = s[14], s[15], s[16]
    crc_recv = (chunk[19] << 8) | chunk[20]
    crc_calc = crc16_modbus(segment)

    lb_note = ""
    if s[0] == SPINDLE_END_RESP_LENGTH_BYTE_DOC_ALT:
        lb_note = "（与段长 17 不一致；CRC 已按 17 字节指令段校验）"

    lines = [
        "【主轴末端·轮询数据返回】FE FE | 指令段 17B | MODBUS CRC16 | FA，整帧 22 字节（byte0～byte21）",
        f"  HEX（前 {SPINDLE_END_RESP_FRAME_SIZE} 字节）: "
        + " ".join(f"{x:02X}" for x in chunk),
        f"  CRC/帧尾: {'通过' if ok else '失败 — ' + msg}",
        f"  [byte2] 指令长度: 0x{s[0]:02X}{lb_note}",
        f"  [byte3] 设备 ID: 0x{s[1]:02X}",
        f"  [byte4] 指令 CMD: 0x{s[2]:02X}",
        f"  [byte5] 探针电机状态: {probe} — {_fmt_spindle_resp_probe(probe)}",
        f"  [byte6] 拉刀电机状态: {pull} — {_fmt_spindle_resp_pull(pull)}",
        f"  [byte7] 毛刷脱落检测(bit0): {1 if brush else 0} — {'有' if brush else '无'}（其余 bit 保留 0x{s[5] & 0xFE:02X}）",
        f"  [byte8～11] 主轴温度(float32 大端): {temp_f:.4f} ℃",
        f"  [byte12～15] 激光测距(float32 大端): {laser_f:.4f}",
        f"  [byte16～18] 版本号: {v1}.{v2}.{v3}（三字节依次为 主.次.修订）",
        f"  [byte19～20] CRC16: 0x{crc_recv:04X}"
        + ("" if ok else f"（期望 0x{crc_calc:04X}）"),
        f"  [byte21] 帧尾: 0x{chunk[21]:02X}",
    ]
    if total > SPINDLE_END_RESP_FRAME_SIZE:
        rest = raw[SPINDLE_END_RESP_FRAME_SIZE :]
        lines.append(
            f"\n【提示】输入共 {total} 字节，已按前 {SPINDLE_END_RESP_FRAME_SIZE} 字节解析；"
            f"后续 {len(rest)} 字节: {' '.join(f'{b:02X}' for b in rest[:32])}"
            + (" …" if len(rest) > 32 else "")
        )
    return "\n".join(lines)


def summarize_spindle_end_poll_response_for_log(raw: bytes) -> str:
    """主轴末端 22B 轮询返回的一行摘要（供日志）；无法识别或校验失败时返回空串。"""
    if len(raw) < SPINDLE_END_RESP_FRAME_SIZE or raw[0:2] != FRAME_HEADER:
        return ""
    chunk = raw[:SPINDLE_END_RESP_FRAME_SIZE]
    ok, msg = verify_spindle_end_poll_response_frame(chunk)
    if not ok:
        return f"响应帧未通过校验: {msg}"
    s = chunk[2 : 2 + SPINDLE_END_RESP_SEGMENT_LEN]
    probe, pull = s[3], s[4]
    brush = bool(s[5] & 1)
    temp_f = struct.unpack(">f", bytes(s[6:10]))[0]
    laser_f = struct.unpack(">f", bytes(s[10:14]))[0]
    ver = f"{s[14]}.{s[15]}.{s[16]}"
    return (
        f"主轴末端响应 探针={probe} 拉刀={pull} 毛刷={'有' if brush else '无'} "
        f"温度={temp_f:.2f}℃ 测距={laser_f:.4f} 版本={ver}"
    )


def _describe_spindle_end_poll_send_frame(raw: bytes) -> str:
    """主轴末端「轮询数据发送」21B 帧字段说明（不强制 CRC 通过，便于排错）。"""
    if len(raw) != SPINDLE_END_FE_FRAME_SIZE:
        return (
            f"【主轴末端·轮询数据发送】需要 {SPINDLE_END_FE_FRAME_SIZE} 字节，当前 {len(raw)} 字节。"
        )

    ok, msg = verify_spindle_end_frame(raw)
    segment = raw[2 : 2 + SPINDLE_END_FE_SEGMENT_LEN]
    s = segment
    lights = s[5]
    light_on = bool(lights & 0x02)
    laser_sw = bool(lights & 0x01)
    pr_steps = _spindle_fe_u16_be(s, 6)
    pr_spd = _spindle_fe_u16_be(s, 8)
    pl_steps = _spindle_fe_u16_be(s, 10)
    pl_spd = _spindle_fe_u16_be(s, 12)
    fan = s[14]
    laser_out = s[15]

    crc_recv = (raw[18] << 8) | raw[19]
    crc_calc = crc16_modbus(segment)

    lines = [
        "【主轴末端·轮询数据发送】FE FE + MODBUS CRC + FA，整帧 21 字节",
        f"  HEX: {' '.join(f'{x:02X}' for x in raw)}",
        f"  CRC/帧尾: {'通过' if ok else '失败 — ' + msg}",
        f"  [2] 指令长度: 0x{s[0]:02X}（指令段 {SPINDLE_END_FE_SEGMENT_LEN} 字节）",
        f"  [3] 设备 ID: 0x{s[1]:02X}"
        + (
            "（主轴末端）"
            if s[1] == SPINDLE_END_FE_DEVICE_ID
            else "（与协议 0x03 不一致）"
        ),
        f"  [4] 指令 CMD: 0x{s[2]:02X}",
        f"  [5] 探针步进运动状态: {s[3]} — {_fmt_spindle_motion(s[3], _SPINDLE_PROBE_STATE_TXT)}",
        f"  [6] 拉刀步进运动状态: {s[4]} — {_fmt_spindle_motion(s[4], _SPINDLE_PULL_STATE_TXT)}",
        f"  [7] 主轴灯光(bit1)/激光测距(bit0): 0x{lights:02X} — "
        f"灯光{'开' if light_on else '关'}，测距{'开' if laser_sw else '关'}",
        f"  [8-9] 探针步进运动步数(高在前): {pr_steps}",
        f"  [10-11] 探针步进速度(高在前): {pr_spd}",
        f"  [12-13] 拉刀步进运动步数(高在前): {pl_steps}",
        f"  [14-15] 拉刀步进速度(高在前): {pl_spd}",
        f"  [16] 风扇调速: {fan}（0~100）",
        f"  [17] 激光器 PWM: {laser_out}（0~255）",
        f"  [18-19] CRC16: 0x{crc_recv:04X}"
        + ("" if ok else f"（期望 0x{crc_calc:04X}）"),
        f"  [20] 帧尾: 0x{raw[20]:02X}",
    ]
    return "\n".join(lines)


def describe_spindle_end_feedback(raw: bytes) -> str:
    """主轴末端：区分 22B 轮询返回、21B 轮询发送、或多帧 21B 粘连。"""
    if not raw:
        return "【主轴末端】无数据。"
    if raw[0:2] != FRAME_HEADER:
        return f"【主轴末端】帧头非 FE FE（当前: {raw[:2].hex().upper() if len(raw) >= 2 else raw.hex()}）。"

    # 轮询数据返回：首字节为 0x11 或文档 0x13，且总长 ≥22
    if len(raw) >= SPINDLE_END_RESP_FRAME_SIZE:
        lb = raw[2]
        if lb in (SPINDLE_END_RESP_LENGTH_BYTE, SPINDLE_END_RESP_LENGTH_BYTE_DOC_ALT):
            return describe_spindle_end_poll_response(raw)

    # 多帧轮询发送（如 42B = 2×21B）
    if (
        len(raw) % SPINDLE_END_FE_FRAME_SIZE == 0
        and len(raw) >= SPINDLE_END_FE_FRAME_SIZE
        and raw[2]
        in (SPINDLE_END_FE_LENGTH_BYTE, SPINDLE_END_FE_LENGTH_BYTE_LEGACY)
    ):
        parts: list[str] = []
        for i in range(0, len(raw), SPINDLE_END_FE_FRAME_SIZE):
            chunk = raw[i : i + SPINDLE_END_FE_FRAME_SIZE]
            if len(chunk) != SPINDLE_END_FE_FRAME_SIZE:
                break
            parts.append(_describe_spindle_end_poll_send_frame(chunk))
        if len(parts) > 1:
            return "\n\n---\n\n".join(parts)
        if len(parts) == 1:
            return parts[0]

    if len(raw) == SPINDLE_END_FE_FRAME_SIZE:
        return _describe_spindle_end_poll_send_frame(raw)

    if len(raw) > SPINDLE_END_FE_FRAME_SIZE and raw[2] in (
        SPINDLE_END_FE_LENGTH_BYTE,
        SPINDLE_END_FE_LENGTH_BYTE_LEGACY,
    ):
        return (
            _describe_spindle_end_poll_send_frame(raw[:SPINDLE_END_FE_FRAME_SIZE])
            + f"\n\n【提示】共 {len(raw)} 字节，首段按 21B 轮询发送解析；其余字节未解析。"
        )

    if len(raw) < SPINDLE_END_FE_FRAME_SIZE:
        return (
            f"【主轴末端】数据过短：{len(raw)} 字节（轮询发送须 21B，轮询返回须 ≥22B）。"
        )

    return (
        _describe_spindle_end_poll_send_frame(raw[:SPINDLE_END_FE_FRAME_SIZE])
        + "\n\n【提示】首字节与长度组合未识别；上为按首 21B 轮询发送帧的解析尝试。"
    )


# 副控制器·轮询发送 数据区（协议表）：灯与亮度 5B + 电磁阀位 2B(大端) + 螺杆×3 + 转速×3 = 13B
SUB_CTRL_LAMP_SUM = 160
SUB_CTRL_SOLENOID_BIT_NAMES = (
    "主轴喷气电磁阀",
    "右水箱电磁阀",
    "左水箱电磁阀",
    "空气净化风扇",
    "真空吸盘电磁阀",
    "喷雾电磁阀",
    "照明灯",
    "摄像头吹渣电磁阀",
    "右中吹渣电磁阀",
    "左中吹渣电磁阀",
    "右后吹渣电磁阀",
    "左后吹渣电磁阀",
)


def build_sub_controller_poll_send_segment(
    lamp1_count: int,
    lamp1_color: int,
    lamp2_count: int,
    lamp2_color: int,
    brightness: int,
    solenoid_bits: int,
    screw_front: int,
    screw_left: int,
    screw_right: int,
    rpm_front: int,
    rpm_left: int,
    rpm_right: int,
) -> bytes:
    """
    组副控制器轮询发送的 16 字节指令段（长度字节固定 0x12 | 0x03 | 0x01 | 数据 13B）。
    灯1+灯2 数量之和须为 160；颜色 0~4；电磁阀位为 12 路有效（低 12 bit，高 4 bit 预留）。
    螺杆 0 停 / 1 正转 / 2 反转；转速 0~100。
    """
    if (lamp1_count & 0xFF) + (lamp2_count & 0xFF) != SUB_CTRL_LAMP_SUM:
        raise ValueError(f"灯1+灯2 数量须为 {SUB_CTRL_LAMP_SUM}，当前为 {(lamp1_count & 0xFF) + (lamp2_count & 0xFF)}")
    solenoid_bits &= 0xFFFF
    body = bytes(
        [
            lamp1_count & 0xFF,
            lamp1_color & 0xFF,
            lamp2_count & 0xFF,
            lamp2_color & 0xFF,
            brightness & 0xFF,
            (solenoid_bits >> 8) & 0xFF,
            solenoid_bits & 0xFF,
            screw_front & 0xFF,
            screw_left & 0xFF,
            screw_right & 0xFF,
            rpm_front & 0xFF,
            rpm_left & 0xFF,
            rpm_right & 0xFF,
        ]
    )
    if len(body) != 13:
        raise ValueError("副控制器数据区须 13 字节")
    return (
        bytes([SPINDLE_END_FE_LENGTH_BYTE, SPINDLE_END_FE_DEVICE_ID, SPINDLE_END_FE_CMD])
        + body
    )


def _fmt_lamp_color(v: int) -> str:
    """????????????????"""
    m = {0: "不亮", 1: "绿色", 2: "红色", 3: "蓝色", 4: "白色"}
    return m.get(v, f"值{v}")


def _fmt_screw_mode(v: int) -> str:
    """???????????????"""
    m = {0: "停", 1: "正转", 2: "反转"}
    return m.get(v, f"值{v}")


def describe_sub_controller_poll_send(raw: bytes) -> str:
    """副控制器板「轮询数据发送」— 灯/电磁阀/螺杆协议布局。"""
    if len(raw) != SPINDLE_END_FE_FRAME_SIZE:
        return (
            f"【副控制器板·轮询发送】需要 {SPINDLE_END_FE_FRAME_SIZE} 字节，当前 {len(raw)} 字节。"
        )
    ok, msg = verify_spindle_end_frame(raw)
    s = raw[2 : 2 + SPINDLE_END_FE_SEGMENT_LEN]
    l1c, l1col, l2c, l2col = s[3], s[4], s[5], s[6]
    bright = s[7]
    sol_w = (s[8] << 8) | s[9]
    sf, sl, sr = s[10], s[11], s[12]
    rf, rl, rr = s[13], s[14], s[15]
    crc_recv = (raw[18] << 8) | raw[19]
    crc_calc = crc16_modbus(s)

    sol_lines = []
    for i, name in enumerate(SUB_CTRL_SOLENOID_BIT_NAMES):
        on = bool((sol_w >> i) & 1)
        sol_lines.append(f"    bit{i} {name}: {'开' if on else '关'}")

    lines = [
        "【副控制器板·轮询数据发送】FE FE + MODBUS CRC + FA，整帧 21 字节",
        f"  HEX: {' '.join(f'{x:02X}' for x in raw)}",
        f"  CRC/帧尾: {'通过' if ok else '失败 — ' + msg}",
        f"  [2] 指令长度: 0x{s[0]:02X}（指令段 {SPINDLE_END_FE_SEGMENT_LEN} 字节）",
        f"  [3] 设备 ID: 0x{s[1]:02X}（副控制器）",
        f"  [4] 指令 CMD: 0x{s[2]:02X}",
        f"  [5] 第一种灯数量: {l1c}（灯1+灯2={l1c + l2c}，须为 {SUB_CTRL_LAMP_SUM}）",
        f"  [6] 第一种灯颜色: {l1col} — {_fmt_lamp_color(l1col)}",
        f"  [7] 第二种灯数量: {l2c}",
        f"  [8] 第二种灯颜色: {l2col} — {_fmt_lamp_color(l2col)}",
        f"  [9] 亮度: {bright}（0~255）",
        f"  [10-11] 电磁阀与风扇位(大端 uint16): 0x{sol_w:04X}",
        *sol_lines,
        f"  [12] 前螺杆控制: {sf} — {_fmt_screw_mode(sf)}",
        f"  [13] 左螺杆控制: {sl} — {_fmt_screw_mode(sl)}",
        f"  [14] 右螺杆控制: {sr} — {_fmt_screw_mode(sr)}",
        f"  [15] 前螺杆转速: {rf}（0~100）",
        f"  [16] 左螺杆转速: {rl}（0~100）",
        f"  [17] 右螺杆转速: {rr}（0~100）",
        f"  [18-19] CRC16: 0x{crc_recv:04X}"
        + ("" if ok else f"（期望 0x{crc_calc:04X}）"),
        f"  [20] 帧尾: 0x{raw[20]:02X}",
    ]
    return "\n".join(lines)


_SUB_FB_SIGNAL_NAMES = (
    "探针上限位",
    "探针下限位",
    "拉刀上限位",
    "拉刀下限位",
    "探针信号",
    "主轴夹紧信号",
    "主轴松开信号",
)


def _fmt_sub_controller_feedback_signals(byte_val: int) -> str:
    """????????????????????"""
    parts = []
    for i in range(min(7, len(_SUB_FB_SIGNAL_NAMES))):
        st = "触发" if (byte_val >> i) & 1 else "未触发"
        parts.append(f"{_SUB_FB_SIGNAL_NAMES[i]}:{st}")
    return "；".join(parts)


def describe_sub_controller_feedback(raw: bytes) -> str:
    """副控制器板「反馈回传」帧字段说明（与轮询同 21B 帧型）。"""
    if len(raw) != SPINDLE_END_FE_FRAME_SIZE:
        return (
            f"【副控制器板·反馈】需要 {SPINDLE_END_FE_FRAME_SIZE} 字节，当前 {len(raw)} 字节。"
        )

    ok, msg = verify_spindle_end_frame(raw)
    s = raw[2 : 2 + SPINDLE_END_FE_SEGMENT_LEN]
    laser_r = _spindle_fe_u16_be(s, 5)
    pr_pos = _spindle_fe_u16_be(s, 7)
    dr_pos = _spindle_fe_u16_be(s, 9)
    temp_b = s[11]
    hum_b = s[12]
    rsv = s[13:16]

    crc_recv = (raw[18] << 8) | raw[19]
    crc_calc = crc16_modbus(s)

    lines = [
        "【副控制器板·反馈回传】FE FE + MODBUS CRC + FA，整帧 21 字节",
        f"  HEX: {' '.join(f'{x:02X}' for x in raw)}",
        f"  CRC/帧尾: {'通过' if ok else '失败 — ' + msg}",
        f"  [2] 指令长度: 0x{s[0]:02X}（指令段 {SPINDLE_END_FE_SEGMENT_LEN} 字节）",
        f"  [3] 设备 ID: 0x{s[1]:02X}"
        + (
            "（副控制器）"
            if s[1] == SPINDLE_END_FE_DEVICE_ID
            else "（与协议 0x03 不一致）"
        ),
        f"  [4] 指令 CMD: 0x{s[2]:02X}",
        f"  [5] 状态: 0x{s[3]:02X}",
        f"  [6] 限位与输入信号: 0x{s[4]:02X} — {_fmt_sub_controller_feedback_signals(s[4])}",
        f"  [7-8] 激光测距值(高在前): {laser_r}",
        f"  [9-10] 探针步进位置(高在前): {pr_pos}",
        f"  [11-12] 拉刀步进位置(高在前): {dr_pos}",
        f"  [13] 温度: {temp_b}",
        f"  [14] 湿度: {hum_b}",
        f"  [15-17] 预留: 0x{rsv[0]:02X} 0x{rsv[1]:02X} 0x{rsv[2]:02X}",
        f"  [18-19] CRC16: 0x{crc_recv:04X}"
        + ("" if ok else f"（期望 0x{crc_calc:04X}）"),
        f"  [20] 帧尾: 0x{raw[20]:02X}",
    ]
    return "\n".join(lines)


def verify_sub_controller_frame(raw: bytes) -> tuple[bool, str]:
    """副控制器板帧校验（与主轴末端轮询同一帧型）。"""
    return verify_spindle_end_frame(raw)


def build_sub_controller_example_frame() -> bytes:
    """示例轮询发送帧：灯1/灯2 各 80、颜色 0、亮度 0，其余全 0。"""
    seg = build_sub_controller_poll_send_segment(80, 0, 80, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    return build_frame(seg)


# ---------------------------------------------------------------------------
# 第四轴：轮询发送 9B；轮询接收 14B（指令段 9B，Len=0x09）
# CRC：与其它 FE FE 帧相同，自指令长度字节起至数据末字节（参与段内全部字节）。
# 发送：Len=0x06，段参与 CRC 的为 4 字节 [06,04,01,使能]（整帧 9B）。
# 接收：Len=0x09，指令段 9 字节 + CRC + FA。
# ---------------------------------------------------------------------------

FOURTH_AXIS_DEVICE_ID = 0x04
FOURTH_AXIS_CMD = 0x01
FOURTH_AXIS_SEND_LEN_BYTE = 0x06
FOURTH_AXIS_RECV_LEN_BYTE = 0x09
FOURTH_AXIS_SEND_FRAME_SIZE = 9
FOURTH_AXIS_RECV_SEGMENT_LEN = 9
FOURTH_AXIS_RECV_FRAME_SIZE = 2 + FOURTH_AXIS_RECV_SEGMENT_LEN + 2 + 1  # 14


def _fourth_axis_crc_segment_send() -> slice:
    """发送帧参与 CRC 的连续区间（索引 2～5，共 4 字节）。"""
    return slice(2, 6)


def build_fourth_axis_send_frame(stepper_enable: int) -> bytes:
    """组第四轴轮询发送帧（9 字节）。协议表 byte5：步进使能控制 — 0:失能，1:使能。"""
    seg = bytes(
        [
            FOURTH_AXIS_SEND_LEN_BYTE,
            FOURTH_AXIS_DEVICE_ID,
            FOURTH_AXIS_CMD,
            stepper_enable & 0x01,
        ]
    )
    crc = crc16_modbus(seg)
    return (
        FRAME_HEADER
        + seg
        + bytes([(crc >> 8) & 0xFF, crc & 0xFF])
        + FRAME_TAIL
    )


def verify_fourth_axis_send_frame(raw: bytes) -> tuple[bool, str]:
    """校验第四轴轮询发送帧。"""
    if len(raw) != FOURTH_AXIS_SEND_FRAME_SIZE:
        return (
            False,
            f"发送帧须为 {FOURTH_AXIS_SEND_FRAME_SIZE} 字节，当前 {len(raw)}",
        )
    if raw[0:2] != FRAME_HEADER:
        return False, "帧头须为 FE FE"
    if raw[8] != FRAME_TAIL[0]:
        return False, "帧尾须为 FA"
    seg = raw[_fourth_axis_crc_segment_send()]
    if len(seg) != 4:
        return False, "CRC 段异常"
    if seg[0] != FOURTH_AXIS_SEND_LEN_BYTE:
        return (
            False,
            f"指令长度须为 0x{FOURTH_AXIS_SEND_LEN_BYTE:02X}，收到 0x{seg[0]:02X}",
        )
    if seg[1] != FOURTH_AXIS_DEVICE_ID:
        return (
            False,
            f"设备 ID 须为 0x{FOURTH_AXIS_DEVICE_ID:02X}，收到 0x{seg[1]:02X}",
        )
    if seg[2] != FOURTH_AXIS_CMD:
        return False, f"CMD 须为 0x{FOURTH_AXIS_CMD:02X}，收到 0x{seg[2]:02X}"
    crc_recv = (raw[6] << 8) | raw[7]
    crc_calc = crc16_modbus(seg)
    if crc_recv != crc_calc:
        return (
            False,
            f"CRC 不符：计算 0x{crc_calc:04X}，收到 0x{crc_recv:04X}",
        )
    return True, ""


def verify_fourth_axis_recv_frame(raw: bytes) -> tuple[bool, str]:
    """校验第四轴轮询接收帧。"""
    if len(raw) != FOURTH_AXIS_RECV_FRAME_SIZE:
        return (
            False,
            f"接收帧须为 {FOURTH_AXIS_RECV_FRAME_SIZE} 字节，当前 {len(raw)}",
        )
    if raw[0:2] != FRAME_HEADER:
        return False, "帧头须为 FE FE"
    if raw[13] != FRAME_TAIL[0]:
        return False, "帧尾须为 FA"
    segment = raw[2 : 2 + FOURTH_AXIS_RECV_SEGMENT_LEN]
    if len(segment) != FOURTH_AXIS_RECV_SEGMENT_LEN:
        return False, "指令段长度异常"
    if segment[0] != FOURTH_AXIS_RECV_LEN_BYTE:
        return (
            False,
            f"指令长度须为 0x{FOURTH_AXIS_RECV_LEN_BYTE:02X}，收到 0x{segment[0]:02X}",
        )
    if segment[1] != FOURTH_AXIS_DEVICE_ID:
        return (
            False,
            f"设备 ID 须为 0x{FOURTH_AXIS_DEVICE_ID:02X}，收到 0x{segment[1]:02X}",
        )
    if segment[2] != FOURTH_AXIS_CMD:
        return False, f"CMD 须为 0x{FOURTH_AXIS_CMD:02X}，收到 0x{segment[2]:02X}"
    crc_recv = (raw[11] << 8) | raw[12]
    crc_calc = crc16_modbus(segment)
    if crc_recv != crc_calc:
        return (
            False,
            f"CRC 不符：计算 0x{crc_calc:04X}，收到 0x{crc_recv:04X}",
        )
    return True, ""


def describe_fourth_axis_send(raw: bytes) -> str:
    """第四轴轮询发送字段说明。"""
    if len(raw) != FOURTH_AXIS_SEND_FRAME_SIZE:
        return (
            f"【第四轴·轮询发送】需要 {FOURTH_AXIS_SEND_FRAME_SIZE} 字节，当前 {len(raw)} 字节。"
        )
    ok, msg = verify_fourth_axis_send_frame(raw)
    seg = raw[2:6]
    en = seg[3]
    crc_recv = (raw[6] << 8) | raw[7]
    crc_calc = crc16_modbus(seg)
    en_txt = "1:使能" if en == 1 else ("0:失能" if en == 0 else f"未定义值 {en}")
    lines = [
        "【第四轴·轮询数据发送】FE FE + MODBUS CRC + FA，整帧 9 字节",
        f"  HEX: {' '.join(f'{x:02X}' for x in raw)}",
        f"  CRC/帧尾: {'通过' if ok else '失败 — ' + msg}",
        f"  [2] 指令长度: 0x{seg[0]:02X}",
        f"  [3] 设备 ID: 0x{seg[1]:02X}（第四轴）",
        f"  [4] 指令 CMD: 0x{seg[2]:02X}",
        f"  [5] 协议表 byte5 步进使能控制: {en} — {en_txt}",
        f"  [6-7] CRC16: 0x{crc_recv:04X}"
        + ("" if ok else f"（期望 0x{crc_calc:04X}）"),
        f"  [8] 帧尾: 0x{raw[8]:02X}",
    ]
    return "\n".join(lines)


def describe_fourth_axis_recv(raw: bytes) -> str:
    """第四轴轮询接收字段说明。"""
    if len(raw) != FOURTH_AXIS_RECV_FRAME_SIZE:
        return (
            f"【第四轴·轮询接收】需要 {FOURTH_AXIS_RECV_FRAME_SIZE} 字节，当前 {len(raw)} 字节。"
        )
    ok, msg = verify_fourth_axis_recv_frame(raw)
    s = raw[2 : 2 + FOURTH_AXIS_RECV_SEGMENT_LEN]
    alarm = s[3]
    v1, v2, v3 = s[4], s[5], s[6]
    rsv = s[7:9]
    crc_recv = (raw[11] << 8) | raw[12]
    crc_calc = crc16_modbus(s)
    alarm_txt = "报警" if alarm == 1 else ("正常" if alarm == 0 else f"值 {alarm}")
    ver_txt = f"v{v1}.{v2}.{v3}"
    lines = [
        "【第四轴·轮询接收】FE FE + MODBUS CRC + FA，整帧 14 字节",
        f"  HEX: {' '.join(f'{x:02X}' for x in raw)}",
        f"  CRC/帧尾: {'通过' if ok else '失败 — ' + msg}",
        f"  [2] 指令长度: 0x{s[0]:02X}（指令段 {FOURTH_AXIS_RECV_SEGMENT_LEN} 字节）",
        f"  [3] 设备 ID: 0x{s[1]:02X}（第四轴）",
        f"  [4] 指令 CMD: 0x{s[2]:02X}",
        f"  [5] 电机是否报警: {alarm} — {alarm_txt}",
        f"  [6-8] 版本号(示例 v1.0.0 → 01 00 00): {v1} {v2} {v3} → {ver_txt}",
        f"  [9-10] 预留: 0x{rsv[0]:02X} 0x{rsv[1]:02X}",
        f"  [11-12] CRC16: 0x{crc_recv:04X}"
        + ("" if ok else f"（期望 0x{crc_calc:04X}）"),
        f"  [13] 帧尾: 0x{raw[13]:02X}",
    ]
    return "\n".join(lines)


def build_fourth_axis_example_send() -> bytes:
    """示例发送帧：步进失能。"""
    return build_fourth_axis_send_frame(0)


def build_fourth_axis_example_recv() -> bytes:
    """示例接收帧：无报警，版本 v1.0.0，预留 0。"""
    body = bytes([0x00, 0x01, 0x00, 0x00, 0x00, 0x00])
    segment = (
        bytes([FOURTH_AXIS_RECV_LEN_BYTE, FOURTH_AXIS_DEVICE_ID, FOURTH_AXIS_CMD])
        + body
    )
    if len(segment) != FOURTH_AXIS_RECV_SEGMENT_LEN:
        raise ValueError("第四轴接收指令段长度")
    crc = crc16_modbus(segment)
    return (
        FRAME_HEADER
        + segment
        + bytes([(crc >> 8) & 0xFF, crc & 0xFF])
        + FRAME_TAIL
    )


# ---------------------------------------------------------------------------
# 电动虎钳：轮询发送 / 轮询接收 整帧均为 14B（指令段 9B，Len=0x09）
# 协议表「发送」长度常写作 0x0A；按列计数 byte0～byte13 为 14 字节时，指令段为 9 字节，长度字节为 0x09。
# 步数、速度：高字节在前（大端 uint16）；CRC 为指令段 MODBUS。
# ---------------------------------------------------------------------------

ELECTRIC_VISE_DEVICE_ID = 0x05
ELECTRIC_VISE_CMD = 0x01
ELECTRIC_VISE_LEN_BYTE = 0x09
ELECTRIC_VISE_SEGMENT_LEN = 9
ELECTRIC_VISE_FRAME_SIZE = 2 + ELECTRIC_VISE_SEGMENT_LEN + 2 + 1  # 14

_VISE_MOTION_SEND_TXT = (
    "0:不运动",
    "1:松开到堵转",
    "2:紧锁到堵转",
    "3:松到指定步数",
    "4:紧到指定步数",
)


def build_electric_vise_send_frame(
    motion_state: int,
    step_count: int,
    speed: int,
    encoder_delta: int,
) -> bytes:
    """组电动虎钳轮询发送帧（14 字节）。"""
    segment = bytes(
        [
            ELECTRIC_VISE_LEN_BYTE,
            ELECTRIC_VISE_DEVICE_ID,
            ELECTRIC_VISE_CMD,
            motion_state & 0xFF,
            (step_count >> 8) & 0xFF,
            step_count & 0xFF,
            (speed >> 8) & 0xFF,
            speed & 0xFF,
            encoder_delta & 0xFF,
        ]
    )
    if len(segment) != ELECTRIC_VISE_SEGMENT_LEN:
        raise ValueError("电动虎钳指令段长度")
    crc = crc16_modbus(segment)
    return (
        FRAME_HEADER
        + segment
        + bytes([(crc >> 8) & 0xFF, crc & 0xFF])
        + FRAME_TAIL
    )


def verify_electric_vise_frame(raw: bytes) -> tuple[bool, str]:
    """校验电动虎钳 14 字节帧（发送与接收同总长、同 CRC 规则）。"""
    if len(raw) != ELECTRIC_VISE_FRAME_SIZE:
        return (
            False,
            f"帧须为 {ELECTRIC_VISE_FRAME_SIZE} 字节，当前 {len(raw)}",
        )
    if raw[0:2] != FRAME_HEADER:
        return False, "帧头须为 FE FE"
    if raw[13] != FRAME_TAIL[0]:
        return False, "帧尾须为 FA"
    segment = raw[2 : 2 + ELECTRIC_VISE_SEGMENT_LEN]
    if len(segment) != ELECTRIC_VISE_SEGMENT_LEN:
        return False, "指令段长度异常"
    if segment[0] != ELECTRIC_VISE_LEN_BYTE:
        return (
            False,
            f"指令长度须为 0x{ELECTRIC_VISE_LEN_BYTE:02X}，收到 0x{segment[0]:02X}",
        )
    if segment[1] != ELECTRIC_VISE_DEVICE_ID:
        return (
            False,
            f"设备 ID 须为 0x{ELECTRIC_VISE_DEVICE_ID:02X}，收到 0x{segment[1]:02X}",
        )
    if segment[2] != ELECTRIC_VISE_CMD:
        return False, f"CMD 须为 0x{ELECTRIC_VISE_CMD:02X}，收到 0x{segment[2]:02X}"
    crc_recv = (raw[11] << 8) | raw[12]
    crc_calc = crc16_modbus(segment)
    if crc_recv != crc_calc:
        return (
            False,
            f"CRC 不符：计算 0x{crc_calc:04X}，收到 0x{crc_recv:04X}",
        )
    return True, ""


def describe_electric_vise_send(raw: bytes) -> str:
    """电动虎钳轮询发送字段说明。"""
    if len(raw) != ELECTRIC_VISE_FRAME_SIZE:
        return (
            f"【电动虎钳·轮询发送】需要 {ELECTRIC_VISE_FRAME_SIZE} 字节，当前 {len(raw)} 字节。"
        )
    ok, msg = verify_electric_vise_frame(raw)
    s = raw[2 : 2 + ELECTRIC_VISE_SEGMENT_LEN]
    st = s[3]
    steps = _spindle_fe_u16_be(s, 4)
    spd = _spindle_fe_u16_be(s, 6)
    enc = s[8]
    crc_recv = (raw[11] << 8) | raw[12]
    crc_calc = crc16_modbus(s)
    st_txt = _fmt_spindle_motion(st, _VISE_MOTION_SEND_TXT)
    lines = [
        "【电动虎钳·轮询数据发送】FE FE + MODBUS CRC + FA，整帧 14 字节",
        f"  HEX: {' '.join(f'{x:02X}' for x in raw)}",
        f"  CRC/帧尾: {'通过' if ok else '失败 — ' + msg}",
        f"  [2] 指令长度: 0x{s[0]:02X}（协议表发送常写 0x0A 时以 14B 整帧为准）",
        f"  [3] 设备 ID: 0x{s[1]:02X}（电动虎钳）",
        f"  [4] 指令 CMD: 0x{s[2]:02X}",
        f"  [5] 协议表 byte5 步进运动状态: {st} — {st_txt}",
        f"  [6-7] 协议表 byte6～7 步进运动步数(高在前): {steps}",
        f"  [8-9] 协议表 byte8～9 步进速度(高在前): {spd}",
        f"  [10] 协议表 byte10 编码器变化值: {enc}",
        f"  [11-12] CRC16: 0x{crc_recv:04X}"
        + ("" if ok else f"（期望 0x{crc_calc:04X}）"),
        f"  [13] 帧尾: 0x{raw[13]:02X}",
    ]
    return "\n".join(lines)


def describe_electric_vise_recv(raw: bytes) -> str:
    """电动虎钳轮询接收字段说明。"""
    if len(raw) != ELECTRIC_VISE_FRAME_SIZE:
        return (
            f"【电动虎钳·轮询接收】需要 {ELECTRIC_VISE_FRAME_SIZE} 字节，当前 {len(raw)} 字节。"
        )
    ok, msg = verify_electric_vise_frame(raw)
    s = raw[2 : 2 + ELECTRIC_VISE_SEGMENT_LEN]
    moving = s[3]
    vise = s[4]
    alarm = s[5]
    v1, v2, v3 = s[6], s[7], s[8]
    crc_recv = (raw[11] << 8) | raw[12]
    crc_calc = crc16_modbus(s)
    mov_txt = "运动" if moving == 1 else ("没运动" if moving == 0 else f"值{moving}")
    vise_txt = "夹紧" if vise == 1 else ("松开" if vise == 0 else f"值{vise}")
    alarm_txt = "报警" if alarm == 1 else ("不报警" if alarm == 0 else f"值{alarm}")
    ver_txt = f"v{v1}.{v2}.{v3}"
    lines = [
        "【电动虎钳·轮询接收】FE FE + MODBUS CRC + FA，整帧 14 字节",
        f"  HEX: {' '.join(f'{x:02X}' for x in raw)}",
        f"  CRC/帧尾: {'通过' if ok else '失败 — ' + msg}",
        f"  [2] 指令长度: 0x{s[0]:02X}（指令段 {ELECTRIC_VISE_SEGMENT_LEN} 字节）",
        f"  [3] 设备 ID: 0x{s[1]:02X}（电动虎钳）",
        f"  [4] 指令 CMD: 0x{s[2]:02X}",
        f"  [5] 电机是否在运动: {moving} — {mov_txt}",
        f"  [6] 虎钳状态: {vise} — {vise_txt}",
        f"  [7] 电机是否报警: {alarm} — {alarm_txt}",
        f"  [8-10] 版本号(示例 v1.0.0 → 01 00 00): {v1} {v2} {v3} → {ver_txt}",
        f"  [11-12] CRC16: 0x{crc_recv:04X}"
        + ("" if ok else f"（期望 0x{crc_calc:04X}）"),
        f"  [13] 帧尾: 0x{raw[13]:02X}",
    ]
    return "\n".join(lines)


def build_electric_vise_example_send() -> bytes:
    """示例发送帧：不运动，步数/速度/编码器变化为 0。"""
    return build_electric_vise_send_frame(0, 0, 0, 0)


def build_electric_vise_example_recv() -> bytes:
    """示例接收帧：未运动、松开、无报警，版本 v1.0.0。"""
    segment = bytes(
        [
            ELECTRIC_VISE_LEN_BYTE,
            ELECTRIC_VISE_DEVICE_ID,
            ELECTRIC_VISE_CMD,
            0x00,
            0x00,
            0x00,
            0x01,
            0x00,
            0x00,
        ]
    )
    crc = crc16_modbus(segment)
    return (
        FRAME_HEADER
        + segment
        + bytes([(crc >> 8) & 0xFF, crc & 0xFF])
        + FRAME_TAIL
    )
