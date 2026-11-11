# -*- coding: utf-8 -*-
"""
CNC4.0 主控串口通信帧协议（V1.1.0 测试文档 节3.x）。

与 `core/single_board_protocol`（刀库轮询 0x21 等外设固件）完全独立。

队列消息(0x01) / 实时消息(0x04) 发送；响应：队列 0x02/0x03、实时 0x05、状态上报 0x06 等；CRC 为 MODBUS/工具侧实现。
"""
from __future__ import annotations
import re

# 节 3.4 错误码 — 成功/失败响应载荷首字节（队列 0x02/0x03 与 实时 0x05 均按此表）
MAIN_CTRL_ERROR_CODE: dict[int, str] = {
    0x00: "一切正常",
    # 0x01 为应答**载荷**内状态，与「本响应帧整帧的 CRC(收到/重算)是否通过」无必然矛盾
    0x01: "设备回告 CRC/判读类(节3.4, 多指对前序报文或设备内部判读, 非本行整帧传输错误)",
    0x02: "队列缓冲区满",
    0x03: "消息序号错误",
    0x04: "载荷超出255字节",
    0x05: "帧尾丢失",
    0x06: "载荷长度错误",
    0x07: "消息类型错误",
}

# 节 3.2~3.3 消息ID 含义
MAIN_CTRL_MSG_ID: dict[int, str] = {
    0x01: "队列消息(发送, 3.2)",
    0x02: "队列成功响应(3.3) — 载荷首字节为3.4错误码",
    0x03: "队列失败响应(3.3) — 载荷首字节为3.4错误码",
    0x04: "实时消息(发送, 3.2)",
    0x05: "实时消息响应(3.3) — 成功/失败均为此ID，以载荷首字节3.4错码区分",
    0x06: "状态/扩展上报(如指令备注「状态上报」时的内容帧)",
}


def main_ctrl_error_line(first_byte: int) -> str:
    """?????? 3.4 ???????"""
    b = int(first_byte) & 0xFF
    name = MAIN_CTRL_ERROR_CODE.get(b)
    if name:
        return f"0x{b:02X} — {name}"
    return f"0x{b:02X} — 协议表外(节3.4 定义 0x00~0x07)"


def main_ctrl_message_id_brief(message_id: int) -> str:
    """?????? ID ????????"""
    return MAIN_CTRL_MSG_ID.get(int(message_id) & 0xFF, f"0x{int(message_id) & 0xFF:02X} 未在文档3.2~3.3列表")


def main_ctrl_frame_error_string_for_test_result(
    message_id: int, payload: bytes, payload_is_printable_text: bool
) -> str:
    """
    主控相关「测试结果」中「载荷/错误说明」用。

    按文档：0x02、0x03、0x05 的响应载荷首字节为节3.4 错码；0x06 多为状态文本(如<>状态行)不按首字节错码解释。
    """
    if not payload:
        return ""
    mid = int(message_id) & 0xFF
    if mid in (0x02, 0x03, 0x05):
        return main_ctrl_error_line(payload[0])
    if mid == 0x06 and payload_is_printable_text:
        return ""  # 非节3.4 单字节错码语义
    if mid == 0x06:
        return main_ctrl_error_line(payload[0])
    return ""


# 状态行 <> 内 `键:值` 段 — 与 CNC4.0/Grbl 风格报告一致（用户协议表扩展）
CNC4_STATUS_FIELD_LABELS: dict[str, str] = {
    "Ready": "设备状态 Ready",
    "Idle": "设备状态 Idle",
    "Alarm": "设备状态 Alarm",
    "Hold": "设备状态 Hold",
    "Pause": "设备状态 Pause",
    "Moving": "设备状态 Moving",
    "Homing": "设备状态 Homing",
    "Run": "设备状态 Run",
    "MPos": "机械坐标 MPos (X,Y,Z,A mm)",
    "WPos": "工件坐标 WPos (X,Y,Z,A mm)",
    "T": "当前刀号 T",
    "F": "进给速度 F",
    "S": "主轴转速 S",
    "M": "主轴状态 M (3正转/4反转/5停)",
    "G": "当前工件坐标系 G",
    "ST": "主轴温度 ST",
    "LD": "激光测距值 LD",
    "SR": "主轴倍率 SR (%)",
    "FR": "进给倍率 FR (%)",
    "FP": "风扇速度百分比 FP (%)",
    "BS": "前螺杆百分比 BS (%)",
    "LS": "左螺杆百分比 LS (%)",
    "RS": "右螺杆百分比 RS (%)",
    "TM": "刀库舵机状态码 TM",
    "CM": "夹紧电机状态码 CM",
    "PM": "探针电机状态码 PM",
    "Bf": "规划与串口缓存区剩余 Bf (规划块,串口字符)",
    "FS": "实际进给与主轴速度 FS (两值逗号)",
    "Ln": "当前执行行数 Ln",
    "Pc": "探针电机电流 Pc (1.0.22+)",
    "Cc": "夹紧电机电流 Cc (1.0.22+)",
    "Ic": "变频器工作电流 Ic (mA)",
    "MS": "机器状态位 MS (二进制位串, 位1→位47)",
    # 以下为旧版/兼容字段
    "LW": "左部状态 LW(依固件)",
    "RW": "右部状态 RW(依固件)",
    "R": "R(依固件)",
    "TD": "刀库/刀具 TD(依固件)",
    "D": "D(依固件)",
    "HW": "手轮/硬件 HW(依固件)",
    "C": "C(依固件)",
    "L": "L(依固件)",
    "AF": "空气过滤 AF(依固件)",
    "H": "回过零点 H(依固件)",
    "SF": "主轴倍率 SF(%) 或 MS位主轴风扇(依上下文)",
    "FB": "加工速率倍率 FB(%)",
    "Abnormal": "异常信息 Abnormal",
    "REV": "REV(依固件)",
    "CL": "CL(依固件)",
    "ZERO": "ZERO(依固件)",
    "SCO": "SCO(依固件)",
    "LFT": "左风扇温度 LFT",
    "RFT": "右风扇温度 RFT",
    "DR": "电磁阀状态 DR",
}


# MS 位 29/30（拉刀主轴 / 探针升缩）— 2026 协议扩展 4–7
DRAWBAR_SPINDLE_STATUS: dict[int, str] = {
    0: "松",
    1: "紧",
    2: "中间",
    3: "正在运动",  # 9.15 后不使用，兼容旧固件
    4: "限位异常",
    5: "急停态未知",
    6: "紧刀中",
    7: "松刀中",
}
PROBE_LIFT_STATUS: dict[int, str] = {
    0: "升",
    1: "降",
    2: "中间",
    3: "正在运动",
    4: "限位异常",
    5: "急停态未知",
    6: "下降中",
    7: "上升中",
}

_MS_STATUS_DECODE_SPEC: list[tuple[str, dict[int, str]]] = [
    ("左水箱状态", {1: "有", 0: "无"}),
    ("右水箱状态", {1: "有", 0: "无"}),
    ("执行Gcode", {1: "是", 0: "否"}),
    ("激光测距", {1: "开", 0: "关"}),
    ("防护门", {1: "开", 0: "关"}),
    ("照明灯", {1: "开", 0: "关"}),
    ("空气过滤", {1: "开", 0: "关"}),
    ("回过零点", {1: "是", 0: "否"}),
    ("主轴风扇", {1: "开", 0: "关"}),
    ("真空吸盘", {1: "开", 0: "关"}),
    ("刀库安装位置", {1: "竖", 0: "横"}),
    ("毛刷状态", {1: "有", 0: "无"}),
    ("手轮", {1: "有", 0: "无"}),
    ("副控制器", {1: "有", 0: "无"}),
    ("第四轴", {1: "有", 0: "无"}),
    ("电动虎钳", {1: "有", 0: "无"}),
    ("主轴末端板", {1: "有", 0: "无"}),
    ("RFID通信", {1: "有", 0: "无"}),
    ("激光器", {1: "有", 0: "无"}),
    ("刀库", {1: "有", 0: "无"}),
    ("前螺杆电机开关", {2: "反转", 1: "正转", 0: "关"}),
    ("左螺杆电机开关", {2: "反转", 1: "正转", 0: "关"}),
    ("右螺杆电机开关", {2: "反转", 1: "正转", 0: "关"}),
    ("前螺杆电机状态", {0: "正常", 1: "异常"}),
    ("左螺杆电机状态", {0: "正常", 1: "异常"}),
    ("右螺杆电机状态", {0: "正常", 1: "异常"}),
    ("通信状态重置", {0: "无需", 1: "需要"}),
    ("刀库舵机状态", {1: "开", 0: "关", 2: "中间", 3: "正在运动"}),
    ("拉刀主轴状态", DRAWBAR_SPINDLE_STATUS),
    ("探针升缩状态", PROBE_LIFT_STATUS),
    ("冷却喷出", {0: "关", 1: "左", 2: "右"}),
    ("吹渣气嘴", {0: "关", 1: "左后", 2: "右后", 3: "左中", 4: "右中", 5: "摄像头吹渣"}),
    ("安全模式", {0: "关闭", 1: "打开"}),
    # 位 34–36：1.2.7 之前固件无，后续版本增加
    ("排渣门传感器", {0: "关闭", 1: "打开"}),
    ("排渣管道传感器", {0: "断开", 1: "连接"}),
    ("外部EEPROM存在", {0: "无", 1: "有"}),
    # 位 37：主轴灯光状态（2026/7/30 修订，原「激光器是否接入」字段废弃）
    ("主轴灯光状态", {0: "关", 1: "开"}),
    # 位 38–40：虎钳/变频器（固件 1.0.16+ / 出货 1.2.8 标注 1.0.3+）
    (
        "虎钳加紧状态",
        {
            0: "松开",
            1: "夹紧",
            2: "从松开到静止",
            3: "从夹紧到静止",
            4: "从松开到堵转",
            5: "从夹紧到堵转",
            6: "启动时初始静止",
            7: "从夹紧到堵转后仍持续堵转",
        },
    ),
    ("虎钳电机报警", {0: "未报警", 1: "报警"}),
    ("变频器通信正常", {0: "正常", 1: "异常"}),
    # 位 41–42
    ("主轴喷气状态", {0: "未开启", 1: "开启"}),
    ("刀库舵机校准状态", {0: "未校准", 1: "已校准", 2: "校准失败", 3: "校准中"}),
    # 位 43–44：1.0.53 起，拉刀电机松刀补偿堵转
    ("拉刀松刀补偿后堵转", {1: "堵转", 0: "不堵转"}),
    ("拉刀松刀补偿前堵转", {1: "堵转", 0: "不堵转"}),
    # 位 45–47：毛刷头装卸与分段接入
    ("毛刷头需要装卸", {0: "无需装卸", 1: "需要装上毛刷", 2: "需要卸载毛刷"}),
    ("一段毛刷接入", {0: "未接入", 1: "接入"}),
    ("二段毛刷接入", {0: "未接入", 1: "接入"}),
]


def ms_status_bit_label(bit: int) -> str | None:
    """MS 位号（1 起）对应的状态名；越界返回 None。"""
    idx = int(bit) - 1
    if 0 <= idx < len(_MS_STATUS_DECODE_SPEC):
        return _MS_STATUS_DECODE_SPEC[idx][0]
    return None


def _decode_ms_rows_and_footer(compact: str) -> tuple[list[tuple[int, str, int, str]], list[str]]:
    """
    将已去掉空白、且为纯数字的 MS 位串解码为行数据与页脚提示（内部用）。

    约定：`MS` 为按位串，左到右对应状态位 1..N（与现网固件输出顺序一致）。
    """
    rows: list[tuple[int, str, int, str]] = []
    footers: list[str] = []
    spec_len = len(_MS_STATUS_DECODE_SPEC)
    decode_len = min(len(compact), spec_len)
    for i in range(decode_len):
        bit_no = i + 1
        state_name, value_map = _MS_STATUS_DECODE_SPEC[i]
        ch = compact[i]
        val = int(ch)
        meaning = value_map.get(val, f"未定义值{val}")
        rows.append((bit_no, state_name, val, meaning))

    if len(compact) < spec_len:
        footers.append(
            f"（MS长度不足：当前 {len(compact)} 位，协议定义 {spec_len} 位；后续状态位未解码）"
        )
    elif len(compact) > spec_len:
        extra = compact[spec_len:]
        footers.append(f"（MS长度超出：协议定义 {spec_len} 位，额外位数据: {extra}）")
    return rows, footers


def decode_ms_status_field_for_ui(ms_raw: str | None) -> tuple[list[tuple[int, str, int, str]], str | None]:
    """
    供界面表格展示：返回 (各行: 位号, 名称, 数字, 文义), 可选整段提示。

    无法解码时 rows 为空，第二项为简短错误说明。
    """
    raw = (ms_raw or "").strip()
    if not raw:
        return [], None
    compact = re.sub(r"\s+", "", raw)
    if not re.fullmatch(r"[0-9]+", compact):
        return [], "MS 含非数字字符，无法按状态位表解码"

    rows, footers = _decode_ms_rows_and_footer(compact)
    note = " ".join(footers) if footers else None
    return rows, note


def extract_ms_digit_run_from_rx(rx: bytes) -> str | None:
    """从主控侧原始接收缓冲中提取 `MS:` 后的数字位串；多段时取最长一段。"""
    if not rx:
        return None
    best: str | None = None
    best_len = 0
    for m in re.finditer(rb"MS:([0-9]+)", rx):
        chunk = m.group(1).decode("ascii")
        if len(chunk) > best_len:
            best_len = len(chunk)
            best = chunk
    return best


def _format_ms_status_decode(ms_raw: str) -> str:
    """按协议文档对状态行 `MS` 字段逐位解码（文本块，写入「测试结果」）。"""
    raw = (ms_raw or "").strip()
    if not raw:
        return ""
    compact = re.sub(r"\s+", "", raw)
    if not re.fullmatch(r"[0-9]+", compact):
        return "    （MS含非数字字符，无法按状态位表解码）\n"

    lines: list[str] = []
    lines.append(
        f"    —— MS 状态位分解（位1→位{len(_MS_STATUS_DECODE_SPEC)}，按原串左到右）——"
    )
    rows, footers = _decode_ms_rows_and_footer(compact)
    for bit_no, state_name, val, meaning in rows:
        lines.append(f"    · [{bit_no:02d}] {state_name}: {val} ({meaning})")
    for f in footers:
        lines.append(f"    {f}")
    return "\n".join(lines) + "\n"


def format_cnc4_status_bracket_body(body: str, *, omit_ms_bit_decode: bool = False) -> str:
    """
    将尖括号内正文（无首尾 <>）按 `|` 拆段，对 `键:值` 做逐行说明（供「测试结果」追加）。

    无法识别键时仍原样输出值说明。
    ``omit_ms_bit_decode=True`` 时仅输出 ``[MS]=…`` 一行，不追加 MS 按位分解（供另有表格展示 MS 的界面）。
    """
    body = (body or "").strip()
    if not body:
        return ""
    parts = body.split("|")
    out_lines: list[str] = []
    out_lines.append("  —— 状态行字段分解(协议/Grbl 风格) ——")
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if ":" in p:
            k, _sep, v = p.partition(":")
            k = k.strip()
            v = v.strip()
            label = CNC4_STATUS_FIELD_LABELS.get(k, f"字段 {k!r}")
            extra = ""
            if k.lower() == "alarm" and v.isdigit():
                from core.cnc4_alarm_status import (
                    describe_alarm_code,
                    describe_alarm_trigger,
                )

                desc = describe_alarm_code(int(v, 10))
                trig = describe_alarm_trigger(int(v, 10))
                if desc:
                    extra = f"\n    说明: {desc}"
                    if trig:
                        extra += f"\n    触发: {trig}"
            out_lines.append(f"  · {label}\n    [{k}] = {v}{extra}")
            if k == "MS" and not omit_ms_bit_decode:
                ms_detail = _format_ms_status_decode(v)
                if ms_detail:
                    out_lines.append(ms_detail.rstrip("\n"))
        else:
            label = CNC4_STATUS_FIELD_LABELS.get(p, "无冒号段(常为状态名)")
            out_lines.append(f"  · {label}\n    {p}")
    return "\n".join(out_lines) + "\n"


def format_cnc4_status_full(text: str, *, omit_ms_bit_decode: bool = False) -> str:
    """
    若 `text` 为 `<...>` 整段状态，返回原文 + 分解；否则返回空串。
    """
    t = (text or "").strip()
    if len(t) < 2 or not (t[0] == "<" and t[-1] == ">"):
        return ""
    inner = t[1:-1]
    return format_cnc4_status_bracket_body(inner, omit_ms_bit_decode=omit_ms_bit_decode)


def _looks_like_ascii_text(data: bytes) -> str | None:
    """缓冲以可打印文本为主时返回解码字符串，否则 None。"""
    if not data:
        return None
    text = data.decode("utf-8", errors="replace")
    if not text.strip():
        return None
    n = len(text)
    ok = sum(1 for c in text if c.isprintable() or c in "\r\n\t")
    if ok / n < 0.7:
        return None
    return text


def format_non_fefe_as_ascii(data: bytes, *, omit_ms_bit_decode: bool = False) -> str | None:
    """无 ``FE FE`` 帧头时，把原始缓冲当 ASCII 解释（含 ``<Ready|…>`` 字段分解）。"""
    text = _looks_like_ascii_text(data)
    if text is None:
        return None
    out: list[str] = ["未找到 FE FE 帧头，按 ASCII 解释:"]
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        s = raw_line.strip()
        if not s:
            continue
        # 前缀避免结果框把整行当周期性状态上报剥离
        out.append(f"  ASCII: {s}")
        if len(s) >= 2 and s[0] == "<" and s[-1] == ">":
            decomp = format_cnc4_status_full(s, omit_ms_bit_decode=omit_ms_bit_decode)
            if decomp:
                out.append(decomp.rstrip())
    if len(out) <= 1:
        return None
    return "\n".join(out) + "\n"


def is_cnc_status_report_text(text: str) -> bool:
    """是否为 Grbl/主控周期性状态行（如 ``<Ready|MPos:...>``）。"""
    s = (text or "").strip()
    if not s.startswith("<"):
        return False
    if "MPos:" in s or "WPos:" in s:
        return True
    return (
        s.startswith("<Ready")
        or s.startswith("<Idle")
        or s.startswith("<Alarm")
        or s.startswith("<Hold")
        or s.startswith("<Pause")
        or s.startswith("<Moving")
        or s.startswith("<Run")
        or s.startswith("<Home")
        or s.startswith("<Jog")
        or s.startswith("<Check")
    )


def _bracket_status_line_rank(inner: str) -> tuple[int, int, int, int]:
    """从缓冲中多条 ``<…>`` 状态行里择优：含 MPos/WPos、含 BS/LS/RS 螺杆速度者优先。"""
    has_mpos = "MPos:" in inner or "WPos:" in inner
    has_screw_pct = any(f"{k}:" in inner for k in ("BS", "LS", "RS"))
    return (
        1 if has_screw_pct else 0,
        1 if has_mpos else 0,
        inner.count("|"),
        len(inner),
    )


def iter_cnc4_bracket_status_lines_from_rx(rx: bytes) -> list[str]:
    """按出现顺序收集缓冲里全部尖括号状态行。"""
    if not rx:
        return []
    found: list[str] = []
    i = 0
    while i < len(rx):
        try:
            a = rx.index(b"<", i)
        except ValueError:
            break
        try:
            b = rx.index(b">", a + 1)
        except ValueError:
            break
        chunk = rx[a : b + 1]
        try:
            s = chunk.decode("ascii")
        except UnicodeDecodeError:
            i = a + 1
            continue
        inner = s[1:-1]
        if "|" not in inner or len(inner) < 12:
            i = b + 1
            continue
        found.append(s)
        i = b + 1
    return found


def extract_cnc4_bracket_status_line_from_rx(rx: bytes) -> str | None:
    """
    从原始接收缓冲中提取一条尖括号状态行 ``<Ready|MPos:...>``。

    缓冲中可能含多帧二进制；仅在 ``<`` 与 ``>`` 之间为纯 ASCII 且含 ``|`` 的片段中选取。
    多条并存时优先：含 ``BS/LS/RS`` 螺杆速度字段 > 含 ``MPos/WPos`` > 字段段数多 > 更长。
    """
    best: str | None = None
    best_key = (-1, -1, -1, -1)
    for s in iter_cnc4_bracket_status_lines_from_rx(rx):
        key = _bracket_status_line_rank(s[1:-1])
        if key > best_key:
            best_key = key
            best = s
    return best


def strip_cnc_status_reports_from_rx(rx: bytes) -> bytes:
    """从接收缓冲去掉周期性 ``<Ready|MPos:...>`` 段，保留 $V/协议帧等业务数据。"""
    if not rx or b"<" not in rx:
        return rx
    out = bytearray()
    i = 0
    n = len(rx)
    while i < n:
        a = rx.find(b"<", i)
        if a < 0:
            out.extend(rx[i:])
            break
        out.extend(rx[i:a])
        b = rx.find(b">", a + 1)
        if b < 0:
            out.extend(rx[a:])
            break
        chunk = rx[a : b + 1]
        try:
            text = chunk.decode("ascii")
        except UnicodeDecodeError:
            out.extend(chunk)
            i = b + 1
            continue
        if is_cnc_status_report_text(text):
            i = b + 1
            while i < n and rx[i] in (0x0A, 0x0D):
                i += 1
            continue
        out.extend(chunk)
        i = b + 1
    return bytes(out)


_STATUS_INLINE_RE = re.compile(
    r"<(?:Ready|Idle|Alarm|Hold|Pause|Moving|Run|Home|Jog|Check)\b[^>\r\n]*>",
    re.IGNORECASE,
)


def strip_cnc_status_report_lines(text: str) -> str:
    """去掉文本中的周期性状态行，保留业务响应。"""
    if not text:
        return ""
    text = _STATUS_INLINE_RE.sub("", text)
    kept: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if is_cnc_status_report_text(s):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def format_hex_payload_as_section34(message_id: int, payload: bytes) -> str | None:
    """单字节且为 0x02/0x03/0x05 时返回节3.4 文义，否则 None。"""
    if len(payload) != 1:
        return None
    if int(message_id) & 0xFF not in (0x02, 0x03, 0x05):
        return None
    return main_ctrl_error_line(payload[0])


def _payload_is_printable_ascii_bytes(payload: bytes) -> bool:
    """???????? UTF-8 ????????"""
    try:
        s = payload.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return False
    return all(32 <= ord(c) <= 126 or c in "\r\n\t" for c in s)


def serial_parse_payload_error(
    message_id: int, payload: bytes, payload_len: int
) -> tuple[int | None, str | None]:
    """
    串口侧解析一帧的「3.4 错码/说明」: 仅对 0x02/0x03/0x05 取首字节表；
    0x06 为可打印文本时不作为错码；其它发送类 ID 不填错码。
    """
    if payload_len <= 0 or not payload:
        return None, None
    mid = int(message_id) & 0xFF
    table = MAIN_CTRL_ERROR_CODE
    if mid in (0x02, 0x03, 0x05):
        b = payload[0] & 0xFF
        return b, table.get(b) or f"0x{b:02X} 表外(节3.4)"
    if mid == 0x06 and _payload_is_printable_ascii_bytes(payload):
        return None, "状态/文本载荷(不按节3.4单字节错码解)"
    if mid == 0x06:
        b = payload[0] & 0xFF
        return b, table.get(b) or f"0x{b:02X} 表外(节3.4)"
    return None, None
