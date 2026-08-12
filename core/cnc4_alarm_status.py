# -*- coding: utf-8 -*-
"""
主控 ``Alarm:N`` / 状态行 ``<Alarm:N|...>`` 释义（对照 stm32Grbl ``system.h`` +
``feature/5.3v-new-change-tool`` 触发点）。

用于协议解析日志、「测试结果」与工具菜单「Alarm 故障码表」。
"""
from __future__ import annotations

import re
from typing import Optional

# Alarm:N → 现场说明（与产品故障码表一致）
ALARM_CODE_DESCRIPTION: dict[int, str] = {
    0: "手动急停或硬急停松开后（锁存清除，非主动报故）",
    1: "硬限位已触发。机器位置可能因突然停机而丢失。强烈建议重新归零。",
    2: "软限位报警。G代码运动目标超出机器行程。机器位置保留。报警可以安全解锁。",
    3: "循环中止：运动中复位。机器位置可能因突然停止而丢失。强烈建议重新归位。",
    4: "探针在探测开始时就已经被触发",
    5: "超过探测距离后还没探测到",
    6: "回零过程中被重置",
    7: "回零过程中门被打开（当前系统多数机型未启用）",
    8: "回零时已经在限位上（回抽 pulloff 失败）",
    9: "超过回零距离后还没找到限位",
    10: "硬急停按下",
    11: "电机报警（驱动器 ALARM 脚）",
    12: "主轴通信异常（变频器/485；部分版本路径未启用）",
    13: "刀库异常（换刀巡检：刀库离线或状态不符）",
    14: "装卸刀报警（换刀流程通用失败兜底）",
    15: "对刀仪异常（对刀循环开始时已触发）",
    16: "刀库舵机超时",
    17: "队列清理超时（部分版本已注释未报）",
    18: "RFID 读取超时",
    19: "RFID 写入超时",
    20: "RFID 翻转超时",
    21: "探针升降超时",
    22: "防护门打开报警（固件亦定义：松刀状态下禁止启动主轴）",
    23: "松刀/紧刀失败（超时）请检查当前加紧电机是否有问题",
    24: "主轴变频器故障（两级子故障码，格式 Alarm:24-xx-yy）",
    25: "探针移动过程中异常触发",
    26: "换刀/还刀时 刀库开门失败",
    27: "换刀/还刀时 刀库关门失败",
    28: "换刀/还刀时 紧刀失败",
    29: "换刀/还刀时 松刀失败",
    30: "换刀/还刀时 主轴停转失败",
    31: "换刀/还刀时 探针电机抬起失败",
    32: "换刀/还刀时 对刀时对刀仪已触发",
    33: "换刀/还刀时 刀具状态错误：记录T0但对刀发现有刀",
    34: "换刀/还刀时 换刀开门期间喷气/喷淋未关",
}

# Alarm:24-xx-yy：一级子码 xx → 说明（对照产品故障码表；未收录则仅显示编号）
ALARM_24_SUBCODE_L1: dict[int, str] = {
    # 待对照故障码表 G 列补全，例如变频器类型/故障大类
}

# Alarm:24-xx-yy：二级子码 yy → 说明（可与一级组合；优先用 (xx,yy) 精确表）
ALARM_24_SUBCODE_L2: dict[int, str] = {
    # 待对照故障码表补全，例如过流/过压/过载等
}

# 精确组合优先：(xx, yy) → 说明
ALARM_24_SUBCODE_PAIR: dict[tuple[int, int], str] = {
    # 例：(1, 8): "汇腾过流保护"
}

# 固件侧触发摘要（对照 main / feature/5.3v-new-change-tool 源码）
ALARM_CODE_TRIGGER: dict[int, str] = {
    0: "alarm_clear_latched / motion_control：急停释放后 g_alarm_code=0",
    1: "limits.c / motion_control.c：硬限位 ISR 或运动中撞限位 → EXEC_ALARM_HARD_LIMIT",
    2: "limits.c：软限位目标超行程 → EXEC_ALARM_SOFT_LIMIT",
    3: "motion_control mc_reset：运动中复位；已有更具体锁存码时不覆盖",
    4: "motion_control probe：G38 开始前 probe 已接通 → PROBE_FAIL_INITIAL",
    5: "motion_control probe：探测行程走完未接触 → PROBE_FAIL_CONTACT",
    6: "limits_go_home / 扩展轴：回零中 EXEC_RESET → HOMING_FAIL_RESET",
    7: "回零中安全门打开 → HOMING_FAIL_DOOR（多数机型无门输入）",
    8: "回零回抽后限位仍压住 → HOMING_FAIL_PULLOFF",
    9: "回零逼近未找到限位；第四轴离线 $HA → HOMING_FAIL_APPROACH",
    10: "limits HandleStopIT：硬急停脚有效 → EXEC_ALARM_STOP",
    11: "limits motor_alarm：驱动 ALARM 脚 → EXEC_ALARM_MOTOR（附 Motor:XYZ 位）",
    12: "spindle_control/uart4：VFD 通信异常（部分树注释未报）",
    13: "new_change_tool tc_cycle_check：刀库离线/不在线 → EXEC_TOOL_MAGAZINE_ERROR",
    14: "tool_change / protocol：换刀失败且无细分码 → EXEC_CHANGE_TOOL_ERROR",
    15: "motion_control G37：对刀开始前对刀仪已触发 → TOOL_SETTING_FAIL_INITIAL",
    16: "magazine_tool_control：舵机翻盖超时 → TOOL_FLIP_TIMEOUT",
    17: "protocol clear_task_loop 超时（5.3 已注释）→ TASK_CLEAR_TIMEOUT",
    18: "rfid_control：读卡超时 → RFID_READ_TIMEOUT",
    19: "rfid_control：写卡超时 → RFID_WRITE_TIMEOUT",
    20: "rfid_control：RFID 翻转/转位超时 → RFID_FLIP_TIMEOUT",
    21: "spindle_end_control：探针升降到位超时 → PROBE_MOVE_TIMEOUT",
    22: "system.h EXEC_ALARM_TOOL_UNCLAMP_SPINDLE：松刀态 M03；status_check 门控路径常注释",
    23: "spindle_control/spindle_end：紧刀未确认启主轴或夹紧/松刀超时 → TOOL_CLAMP_UNCONFIRMED",
    24: "uart4 HT_Inverter_Protect / INVT_Protect 等：变频器故障上报 → SPINDLE_OVERLOAD（串口常带 Alarm:24-xx-yy）",
    25: "spindle_end_probe_collision_poll：探针保持触发 → PROBE_COLLISION",
    26: "new_change_tool _open_magazine_tool：换刀/还刀开门重试后仍未开 → MAGAZINE_OPEN_ERROR",
    27: "new_change_tool _close_magazine_tool：换刀/还刀关门重试后仍未关 → MAGAZINE_CLOSE_ERROR",
    28: "new_change_tool _clamp_tool_motor / tc_cycle_check：换刀/还刀未到紧刀态 → CLAMP_TOOL_MOTOR_ERROR",
    29: "new_change_tool _release_tool_motor / tc_cycle_check：换刀/还刀未到松刀态 → RELEASE_TOOL_MOTOR_ERROR",
    30: "new_change_tool _stop_spindle / tc_cycle_check：换刀/还刀停转后仍运转 → SPINDLE_STOP_ERROR",
    31: "new_change_tool _up_probe_motor：换刀/还刀探针电机未抬起到位 → PROBE_MOTOR_UP_ERROR",
    32: "new_change_tool 对刀前 probe 已触发 → PROBE_TRIGGERED",
    33: "new_change_tool：settings.tool==0 但碰刀/RFID 检测有刀 → TOOL_STATUS_ERROR",
    34: "new_change_tool tc_cycle_check：开门巡检时喷淋/喷气仍开 → AIR_JET_DURING_ATC",
}

STATUS_WORD_DESCRIPTION: dict[str, str] = {
    "Ready": "空闲",
    "Moving": "移动中",
    "Pause": "暂停",
    "Homing": "回零",
    "ATC": "换刀中",
}

# Alarm:N 或 Alarm:24-xx-yy（主轴变频器两级子码）
_RE_ALARM = re.compile(
    r"^Alarm:\s*(\d+)(?:-(\d+)-(\d+))?\s*$", re.IGNORECASE
)
_RE_ALARM_ANYWHERE = re.compile(
    r"Alarm:\s*(\d+)(?:-(\d+)-(\d+))?", re.IGNORECASE
)
_RE_GRBL_HOLD = re.compile(r"<\s*Hold(?:\||:)", re.IGNORECASE)
_RE_GRBL_ALARM_STATE = re.compile(r"<\s*Alarm(?:\||:)", re.IGNORECASE)
_RE_HEX_RUN = re.compile(r"[0-9A-Fa-f]{20,}")

_SAFETY_HALT_ALARM_CODES = frozenset({10})

_BYTES_MSG_PLEASE_UNLOCK = b"MSG:Please unlock"
_BYTES_BRACKET_MSG_PLEASE_UNLOCK = b"[MSG:Please unlock]"


def describe_alarm_code(code: int) -> Optional[str]:
    """返回 Alarm:N 的中文说明；未知编号返回 None。"""
    return ALARM_CODE_DESCRIPTION.get(int(code) & 0xFF)


def describe_alarm_trigger(code: int) -> Optional[str]:
    """返回固件侧触发摘要；未知返回 None。"""
    return ALARM_CODE_TRIGGER.get(int(code) & 0xFF)


def describe_alarm_24_subcodes(xx: int, yy: int) -> str:
    """解析 Alarm:24-xx-yy 两级子故障码说明。"""
    pair = ALARM_24_SUBCODE_PAIR.get((int(xx), int(yy)))
    if pair:
        return f"主轴变频器故障：{pair}（子码 {xx}-{yy}）"
    l1 = ALARM_24_SUBCODE_L1.get(int(xx))
    l2 = ALARM_24_SUBCODE_L2.get(int(yy))
    parts: list[str] = ["主轴变频器故障"]
    if l1 or l2:
        if l1:
            parts.append(f"一级[{xx}]{l1}")
        else:
            parts.append(f"一级子码 {xx}")
        if l2:
            parts.append(f"二级[{yy}]{l2}")
        else:
            parts.append(f"二级子码 {yy}")
        return "；".join(parts)
    return f"主轴变频器故障（一级子码 {xx}，二级子码 {yy}；子码释义待对照故障码表补全）"


def format_alarm_code_line(
    code: int, *, sub_xx: int | None = None, sub_yy: int | None = None
) -> str:
    """单行展示：Alarm:N — 说明（24 可带 -xx-yy）。"""
    n = int(code) & 0xFF
    if n == 24 and sub_xx is not None and sub_yy is not None:
        desc = describe_alarm_24_subcodes(sub_xx, sub_yy)
        return f"Alarm:24-{sub_xx}-{sub_yy} — {desc}"
    desc = describe_alarm_code(n) or "（未收录编号，请对照固件 system.h）"
    return f"Alarm:{n} — {desc}"


def format_alarm_code_detail(
    code: int, *, sub_xx: int | None = None, sub_yy: int | None = None
) -> str:
    """说明 + 固件触发（供日志/弹窗详情）。"""
    n = int(code) & 0xFF
    if n == 24 and sub_xx is not None and sub_yy is not None:
        desc = describe_alarm_24_subcodes(sub_xx, sub_yy)
    else:
        desc = describe_alarm_code(n) or "（未收录）"
    trig = describe_alarm_trigger(n)
    if trig:
        return f"{desc}\n  触发: {trig}"
    return desc


def _alarm_match_parts(
    m: re.Match[str],
) -> tuple[int, int | None, int | None]:
    """从正则匹配提取 (主码, 可选 xx, 可选 yy)。"""
    code = int(m.group(1), 10)
    g2, g3 = m.group(2), m.group(3)
    if g2 is not None and g3 is not None:
        return code, int(g2, 10), int(g3, 10)
    return code, None, None


def explain_cnc4_alarm_status_payload(text: str) -> Optional[str]:
    """从载荷解析首条 Alarm:N / Alarm:24-xx-yy 或状态词说明。"""
    if not text or not str(text).strip():
        return None
    s = str(text)
    for line in s.splitlines():
        line = line.strip()
        if not line:
            continue
        m = _RE_ALARM.match(line) or _RE_ALARM_ANYWHERE.search(line)
        if m:
            code, xx, yy = _alarm_match_parts(m)
            return format_alarm_code_detail(code, sub_xx=xx, sub_yy=yy)
    whole = s.strip()
    if whole in STATUS_WORD_DESCRIPTION:
        return STATUS_WORD_DESCRIPTION[whole]
    m3 = _RE_ALARM_ANYWHERE.search(whole)
    if m3:
        code, xx, yy = _alarm_match_parts(m3)
        return format_alarm_code_detail(code, sub_xx=xx, sub_yy=yy)
    return None


def enrich_cnc4_alarm_lines(text: str) -> str:
    """在含 ``Alarm:N`` / ``Alarm:24-xx-yy`` 的行末追加中文说明。"""
    if not text:
        return text
    had_trailing_nl = text.endswith("\n") or text.endswith("\r\n")
    norm = text.replace("\r\n", "\n").rstrip("\n")
    if not norm:
        return "\n" if had_trailing_nl else text
    out_lines: list[str] = []
    for line in norm.split("\n"):
        m = _RE_ALARM_ANYWHERE.search(line)
        if m:
            code, xx, yy = _alarm_match_parts(m)
            if code == 24 and xx is not None and yy is not None:
                expl = describe_alarm_24_subcodes(xx, yy)
            else:
                expl = describe_alarm_code(code)
            if expl and "—" not in line and expl not in line:
                out_lines.append(f"{line.rstrip()}    — {expl}")
                continue
        out_lines.append(line)
    result = "\n".join(out_lines)
    if had_trailing_nl:
        result += "\n"
    return result


def iter_alarm_code_table() -> list[tuple[int, str, str]]:
    """故障码表行：(code, 说明, 触发原因)。"""
    codes = sorted(set(ALARM_CODE_DESCRIPTION) | set(ALARM_CODE_TRIGGER))
    return [
        (
            c,
            ALARM_CODE_DESCRIPTION.get(c, ""),
            ALARM_CODE_TRIGGER.get(c, ""),
        )
        for c in codes
    ]


def format_alarm_code_table_text() -> str:
    """纯文本故障码表（菜单导出/复制用）。"""
    lines = ["Alarm 故障码表（对照 stm32Grbl system.h / 5.3 换刀分支）", ""]
    lines.append(f"{'码':>4}  {'说明':<48}  固件触发")
    lines.append("-" * 110)
    for code, desc, trig in iter_alarm_code_table():
        lines.append(f"{code:4d}  {desc:<48}  {trig}")
    lines.append("")
    lines.append(
        "Alarm:24 扩展：串口可能上报 Alarm:24-xx-yy（两级变频器子故障码）；"
        "子码释义见 ALARM_24_SUBCODE_*。"
    )
    return "\n".join(lines) + "\n"


def detect_device_safety_halt(text: str) -> Optional[str]:
    """若应停止自动发指令则返回原因，否则 None。"""
    if not text or not str(text).strip():
        return None
    s = str(text)
    sl = s.lower()

    if (
        "[msg:please unlock]" in sl
        or "msg:please unlock" in sl
        or "please unlock" in sl
    ):
        return "[MSG:Please unlock]"
    if "error:9" in sl or "g-code 锁定" in sl or "g-code lock" in sl:
        return "设备 G 代码锁定"
    if "error:50" in sl or "e-stop" in sl or "急停已激活" in s:
        return "急停已激活"
    if "硬急停按下" in s:
        return "硬急停按下"
    if _RE_GRBL_HOLD.search(s):
        return "设备状态 Hold（锁定/报警）"
    if _RE_GRBL_ALARM_STATE.search(s):
        m = _RE_ALARM_ANYWHERE.search(s)
        if m:
            code = int(m.group(1), 10)
            return format_alarm_code_line(code)
        return "设备状态 Alarm"

    for m in _RE_ALARM_ANYWHERE.finditer(s):
        code = int(m.group(1), 10)
        if code in _SAFETY_HALT_ALARM_CODES:
            return describe_alarm_code(code) or f"Alarm:{code}"

    if "报警/状态:" in s:
        tail = s.split("报警/状态:", 1)[-1].strip()
        if tail and ("急停" in tail or "锁定" in tail or "unlock" in tail.lower()):
            return tail.split("\n", 1)[0].strip()[:80]

    return None


def _bytes_from_embedded_hex_log(text: str) -> bytes | None:
    if not text:
        return None
    runs = _RE_HEX_RUN.findall(str(text))
    if not runs:
        return None
    best = max(runs, key=len)
    if len(best) < 20 or len(best) % 2 != 0:
        return None
    try:
        return bytes.fromhex(best)
    except ValueError:
        return None


def detect_device_safety_halt_from_log_message(message: str) -> Optional[str]:
    hit = detect_device_safety_halt(message)
    if hit:
        return hit
    embedded = _bytes_from_embedded_hex_log(message)
    if embedded:
        return detect_device_safety_halt_in_bytes(embedded)
    return None


def detect_device_safety_halt_in_bytes(data: bytes) -> Optional[str]:
    if not data:
        return None
    if _BYTES_BRACKET_MSG_PLEASE_UNLOCK in data or _BYTES_MSG_PLEASE_UNLOCK in data:
        return "[MSG:Please unlock]"
    from core.cnc4_protocol import extract_cnc4_bracket_status_line_from_rx

    bracket = extract_cnc4_bracket_status_line_from_rx(data)
    if bracket:
        hit = detect_device_safety_halt(bracket)
        if hit:
            return hit
    try:
        return detect_device_safety_halt(data.decode("utf-8", errors="ignore"))
    except Exception:
        return None
