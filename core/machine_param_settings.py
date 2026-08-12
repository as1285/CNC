# -*- coding: utf-8 -*-
"""
主控 ``$$`` 机器参数响应：从 FE FE…FA 载荷中提取 ``$N=值`` 行并按协议表释义。
"""
from __future__ import annotations

import re
from typing import Iterable

from utils.crc_utils import calculate_crc

# $编号 → 说明（与 CNC4.0 工具侧协议表一致；固件未返回的编号不展示释义）
_MACHINE_PARAM_ROWS: list[tuple[int, str]] = [
    (0, "$0 步进脉冲时间(us，不得低于 3 微秒，推荐 10 微秒)"),
    (
        1,
        "$1 步进空闲延时(ms)：运动结束到脉冲无效前的延时；255 表示始终有效",
    ),
    (2, "$2 步进脉冲颠倒(颠倒脉冲)"),
    (3, "$3 方向颠倒接口"),
    (4, "$4 步进使能翻转"),
    (5, "$5 限位引脚翻转"),
    (6, "$6 探测引脚翻转"),
    (10, "$10 状态报告"),
    (11, "$11 节点偏差"),
    (12, "$12 圆弧公差"),
    (13, "$13 位置坐标单位设置"),
    (20, "$20 启用软限位，超出限制后报警"),
    (21, "$21 启用硬限位，触发后停止运动并报警"),
    (22, "$22 归为使能位"),
    (23, "$23 复位方向翻转"),
    (24, "$24 复位寻找速度(慢速接近零点)"),
    (25, "$25 复位进给速度"),
    (26, "$26 复位消抖(ms，5–25ms 较好)"),
    (27, "$27 复位返回行程"),
    (30, "$30 最大主轴转速(rpm)"),
    (31, "$31 最小主轴转速(rpm)"),
    (32, "$32 激光模式"),
    (33, "$33 探针主轴 X 偏移"),
    (34, "$34 探针主轴 Y 偏移"),
    (35, "$35 探针主轴 Z 偏移"),
    (36, "$36 探针下移补充步数"),
    (37, "$37 RFID 与刀具 Y 轴偏移距离"),
    (38, "$38 是否自动开启风扇"),
    (39, "$39 是否自动开启吹渣"),
    (40, "$40 RFID 摆臂摆入补偿步数"),
    (41, "$41 RFID 摆臂摆出补偿步数"),
    (42, "$42 自动老化开启"),
    (43, "$43 RFID 读取次数"),
    (44, "$44 RFID 读取阈值"),
    (45, "$45 RFID 左右读取距离"),
    (46, "$46 RFID 功率"),
    (47, "$47 是否打开 log 输出"),
    (48, "$48 指示灯亮度"),
    (49, "$49 启用安全门防护模式"),
    (50, "$50 启用 A 轴显示限制在[360-0]"),
    (100, "$100 X 轴脉冲/mm"),
    (101, "$101 Y 轴脉冲/mm"),
    (102, "$102 Z 轴脉冲/mm"),
    (103, "$103 A 轴脉冲/度"),
    (110, "$110 X 轴最大速度(mm/min，亦为 G0 进给)"),
    (111, "$111 Y 轴最大速度(mm/min)"),
    (112, "$112 Z 轴最大速度(mm/min)"),
    (113, "$113 A 轴最大速度"),
    (120, "$120 X 轴加速度(mm/s²)"),
    (121, "$121 Y 轴加速度(mm/s²)"),
    (122, "$122 Z 轴加速度(mm/s²)"),
    (123, "$123 A 轴加速度(mm/s²)"),
    (130, "$130 X 轴最大行程(mm)"),
    (131, "$131 Y 轴最大行程(mm)"),
    (132, "$132 Z 轴最大行程(mm)"),
    (133, "$133 A 轴最大行程(mm)"),
    (200, "$200 当前刀号"),
    (201, "$201 刀长"),
    (202, "$202 对刀时 Z 值"),
    (210, "$210 刀库竖：1 号刀 X 坐标"),
    (211, "$211 刀库竖：1 号刀 Y 坐标"),
    (212, "$212 刀库竖：1 号刀 Z 坐标"),
    (213, "$213 刀库竖：2 号刀 X 坐标"),
    (214, "$214 刀库竖：2 号刀 Y 坐标"),
    (215, "$215 刀库竖：2 号刀 Z 坐标"),
    (216, "$216 刀库竖：3 号刀 X 坐标"),
    (217, "$217 刀库竖：3 号刀 Y 坐标"),
    (218, "$218 刀库竖：3 号刀 Z 坐标"),
    (219, "$219 刀库竖：4 号刀 X 坐标"),
    (220, "$220 刀库竖：4 号刀 Y 坐标"),
    (221, "$221 刀库竖：4 号刀 Z 坐标"),
    (222, "$222 刀库竖：5 号刀 X 坐标"),
    (223, "$223 刀库竖：5 号刀 Y 坐标"),
    (224, "$224 刀库竖：5 号刀 Z 坐标"),
    (225, "$225 刀库竖：对刀仪 X 坐标"),
    (226, "$226 刀库竖：对刀仪 Y 坐标"),
    (227, "$227 刀库竖：对刀仪 Z 坐标"),
    (228, "$228 刀库横：1 号刀 X 坐标"),
    (229, "$229 刀库横：1 号刀 Y 坐标"),
    (230, "$230 刀库横：1 号刀 Z 坐标"),
    (231, "$231 刀库横：2 号刀 X 坐标"),
    (232, "$232 刀库横：2 号刀 Y 坐标"),
    (233, "$233 刀库横：2 号刀 Z 坐标"),
    (234, "$234 刀库横：3 号刀 X 坐标"),
    (235, "$235 刀库横：3 号刀 Y 坐标"),
    (236, "$236 刀库横：3 号刀 Z 坐标"),
    (237, "$237 刀库横：4 号刀 X 坐标"),
    (238, "$238 刀库横：4 号刀 Y 坐标"),
    (239, "$239 刀库横：4 号刀 Z 坐标"),
    (240, "$240 刀库横：5 号刀 X 坐标"),
    (241, "$241 刀库横：5 号刀 Y 坐标"),
    (242, "$242 刀库横：5 号刀 Z 坐标"),
    (243, "$243 刀库横：对刀仪 X 坐标"),
    (244, "$244 刀库横：对刀仪 Y 坐标"),
    (245, "$245 刀库横：对刀仪 Z 坐标"),
]

MACHINE_PARAM_DOLLAR_DESC: dict[int, str] = dict(_MACHINE_PARAM_ROWS)

# 出厂/工具侧约定的默认参数（与「机器参数」页「填入/写入默认值」一致）
DEFAULT_MACHINE_PARAM_VALUES: dict[int, str] = {
    0: "20",
    1: "25",
    2: "0",
    3: "0",
    4: "0",
    5: "0",
    6: "0",
    10: "2",
    11: "0.010",
    12: "0.002",
    13: "0",
    20: "0",
    21: "1",
    22: "1",
    23: "0",
    24: "50",
    25: "500",
    26: "250",
    27: "5",
    30: "18000",
    31: "0",
    32: "0",
    33: "-55",
    34: "0",
    35: "-54",
    36: "0",
    37: "38",
    38: "0",
    39: "0",
    40: "0",
    41: "0",
    42: "0",
    43: "50",
    44: "20",
    45: "1.5",
    46: "20",
    47: "0",
    48: "255",
    49: "0",
    50: "0",
    100: "640",
    101: "640",
    102: "640",
    103: "720",
    110: "5000",
    111: "5000",
    112: "3500",
    113: "5000",
    120: "400",
    121: "400",
    122: "280",
    123: "400",
    130: "200.000",
    131: "200.000",
    132: "200.000",
    133: "200.000",
    200: "0",
    201: "0",
    202: "0",
    210: "2.000",
    211: "0.000",
    212: "0.000",
    213: "-1.000",
    214: "10.000",
    215: "10.000",
    216: "-1.000",
    217: "20.000",
    218: "20.000",
    219: "-1.000",
    220: "30.000",
    221: "30.000",
    222: "-1.000",
    223: "40.000",
    224: "40.000",
    225: "-1.000",
    226: "50.000",
    227: "50.000",
    228: "2.000",
    229: "0.000",
    230: "0.000",
    231: "-1.000",
    232: "10.000",
    233: "10.000",
    234: "-1.000",
    235: "20.000",
    236: "20.000",
    237: "-1.000",
    238: "30.000",
    239: "30.000",
    240: "-1.000",
    241: "40.000",
    242: "40.000",
    243: "-1.000",
    244: "50.000",
    245: "50.000",
}

_RE_DOLLAR_SETTING = re.compile(r"^\s*\$([0-9]+)\s*=\s*(.*)\s*$")


def iter_machine_param_spec_rows() -> list[tuple[int, str]]:
    """协议表全部 ``$N`` 项：(参号, 说明文案)，供界面预填列表。"""
    return list(_MACHINE_PARAM_ROWS)


def iter_default_machine_param_commands() -> list[str]:
    """默认参数写入指令列表（按参号升序）。"""
    return [f"${n}={DEFAULT_MACHINE_PARAM_VALUES[n]}" for n in sorted(DEFAULT_MACHINE_PARAM_VALUES)]


def parse_dollar_settings_from_lines(lines: Iterable[str]) -> dict[int, str]:
    """从 ``$N=值`` 文本行解析参号→值。"""
    out: dict[int, str] = {}
    for raw in lines:
        line = (raw or "").strip()
        if not line:
            continue
        m = _RE_DOLLAR_SETTING.match(line)
        if m:
            out[int(m.group(1), 10)] = (m.group(2) or "").strip()
    return out


def parse_dollar_settings_from_rx(data: bytes) -> dict[int, str]:
    """从原始串口缓冲（FE FE…FA）、WiFi ASCII HEX 或混合显示文本中提取 ``$N=值``。"""
    return parse_dollar_settings_from_lines(_iter_candidate_text_lines(data))


def _ascii_hex_to_bytes(data: bytes) -> bytes | None:
    """????? ASCII ????????????"""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    compact = "".join(text.split())
    if not compact or len(compact) % 2 != 0:
        return None
    if not all(c in "0123456789ABCDEFabcdef" for c in compact):
        return None
    try:
        decoded = bytes.fromhex(compact)
    except ValueError:
        return None
    return decoded if decoded and decoded != data else None


def _embedded_ascii_hex_blobs(data: bytes) -> list[bytes]:
    """??????????? ASCII ??????"""
    try:
        text = data.decode("utf-8", errors="ignore")
    except Exception:
        return []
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


def _iter_fe_fe_payload_bytes(data: bytes) -> list[bytes]:
    """????????? CRC ??? FE FE ????"""
    payloads: list[bytes] = []
    index = 0
    n = len(data)
    while index < n:
        if index + 1 < n and data[index] == 0xFE and data[index + 1] == 0xFE:
            if index + 5 > n:
                index += 1
                continue
            payload_length = data[index + 4]
            expected_length = 8 + payload_length
            if index + expected_length > n:
                index += 1
                continue
            frame = data[index : index + expected_length]
            if frame[-1] != 0xFA:
                index += 1
                continue
            crc_calc = calculate_crc(frame[: 5 + payload_length])
            crc_recv = (frame[5 + payload_length] << 8) | frame[5 + payload_length + 1]
            if crc_calc != crc_recv:
                index += 1
                continue
            payloads.append(frame[5 : 5 + payload_length])
            index += expected_length
        else:
            index += 1
    return payloads


def _iter_candidate_text_lines(data: bytes) -> list[str]:
    """?????HEX ???????????????"""
    lines: list[str] = []
    candidates: list[bytes] = []
    queue = [data]
    while queue:
        candidate = queue.pop(0)
        if not candidate or candidate in candidates:
            continue
        candidates.append(candidate)

        try:
            text = candidate.decode("utf-8", errors="replace")
        except Exception:
            text = ""
        for ln in text.replace("\r\n", "\n").split("\n"):
            t = ln.strip()
            if t:
                lines.append(t)

        decoded = _ascii_hex_to_bytes(candidate)
        if decoded and decoded not in candidates:
            queue.append(decoded)
        for decoded_blob in _embedded_ascii_hex_blobs(candidate):
            if decoded_blob and decoded_blob not in candidates:
                queue.append(decoded_blob)
        for payload in _iter_fe_fe_payload_bytes(candidate):
            if payload and payload not in candidates:
                queue.append(payload)
    return lines


def iter_fe_fe_payload_text_lines(data: bytes) -> list[str]:
    """
    从原始字节中扫描 FE FE…FA 帧，将各帧 UTF-8 载荷按行拆出（去空行），顺序与线上帧一致。
    仅 CRC 校验通过的帧参与输出。
    """
    lines: list[str] = []
    index = 0
    n = len(data)
    while index < n:
        if index + 1 < n and data[index] == 0xFE and data[index + 1] == 0xFE:
            if index + 5 > n:
                index += 1
                continue
            payload_length = data[index + 4]
            expected_length = 8 + payload_length
            if index + expected_length > n:
                index += 1
                continue
            frame = data[index : index + expected_length]
            if frame[-1] != 0xFA:
                index += 1
                continue
            crc_calc = calculate_crc(frame[: 5 + payload_length])
            crc_recv = (frame[5 + payload_length] << 8) | frame[5 + payload_length + 1]
            if crc_calc != crc_recv:
                index += 1
                continue
            payload = frame[5 : 5 + payload_length]
            try:
                s = payload.decode("utf-8")
            except UnicodeDecodeError:
                s = payload.decode("utf-8", errors="replace")
            for ln in s.replace("\r\n", "\n").split("\n"):
                t = ln.strip()
                if t:
                    lines.append(t)
            index += expected_length
        else:
            index += 1
    return lines


def format_machine_param_lines(lines: Iterable[str]) -> str:
    """
    将 ``$N=值`` / ``ok`` 等行格式化为「测试结果」追加块。
    """
    out: list[str] = []
    out.append("=== 机器参数($$)逐项说明 ===\n")
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if low == "ok":
            out.append("  ok\n")
            out.append("      （参数列表结束；固件约定）\n")
            continue
        m = _RE_DOLLAR_SETTING.match(line)
        if m:
            num = int(m.group(1), 10)
            val = (m.group(2) or "").strip()
            desc = MACHINE_PARAM_DOLLAR_DESC.get(num)
            out.append(f"  ${num} = {val}\n")
            if desc:
                out.append(f"      {desc}\n")
            else:
                out.append("      （当前协议表未列出该项说明）\n")
            continue
        out.append(f"  {line}\n")
    return "".join(out)
