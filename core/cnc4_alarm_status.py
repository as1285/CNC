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
    0: "手动急停或硬急停松开后",
    1: "硬限位已触发。机器位置可能因突然停机而丢失。强烈建议重新归零。",
    2: "软限位报警。G代码运动目标超出机器行程。机器位置保留。报警可以安全解锁。",
    3: "循环中止：运动中复位。机器位置可能因突然停止而丢失。强烈建议重新归位。",
    4: "探针在探测开始时就已经被触发",
    5: "超过探测距离后还没探测到",
    6: "回零过程中被重置",
    7: "回零过程中门被打开（当前系统没有）",
    8: "回零时已经在限位上",
    9: "超过回零距离后还没找到限位",
    10: "硬急停按下",
    11: "电机报警-x（x 为 1、2、3、4…；上报形如 Alarm:11-x，含两级报警码）",
    12: "主轴通信异常",
    13: "刀库异常",
    14: "装卸刀报警",
    15: "对刀仪异常",
    16: "刀库舵机超时",
    17: "队列清理超时",
    18: "RFID读取",
    19: "RFID写入",
    20: "RFID翻转超时",
    21: "探针升降超时",
    22: "防护门打开报警",
    23: "松刀/紧刀失败（超时）请检查当前加紧电机是否有问题",
    24: "主轴变频器故障，有两级子故障码（Alarm:24-xx-yy）",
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
    35: "变频器参数配置失败",
    36: "未设置主轴电机类型",
    37: "激光模式下，执行换刀报错",
    38: "运行Gcode时，强行打开刀库门",
    39: "换刀时，RFID检查有刀（仅打开 $53=1 时有效）",
    41: "还刀后刀库 RFID 没读到刀",
    42: "松刀补偿到一半后堵转报警（$65 可打开和关闭）",
    43: "（占位暂不使用）",
    44: "松紧刀头上下限位异常",
    45: "紧刀未到限位时堵转",
    46: "松刀未到限位时堵转",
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
    11: "limits motor_alarm：驱动 ALARM 脚 → EXEC_ALARM_MOTOR（Alarm:11-x，x=1、2、3、4…）",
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
    35: "主轴/变频器参数写入或校验失败",
    36: "主轴初始化：未配置电机类型",
    37: "激光模式下执行换刀",
    38: "G-code 运行中打开刀库门",
    39: "换刀时 RFID 检到有刀（仅 $53=1 生效）",
    41: "还刀完成后刀库 RFID 未读到刀",
    42: "松刀补偿行程走到一半堵转（$65=1 检测，$65=0 关闭）",
    43: "占位码，当前不使用",
    44: "松紧刀头上下限位信号异常",
    45: "紧刀过程未到达限位即堵转",
    46: "松刀过程未到达限位即堵转",
}

STATUS_WORD_DESCRIPTION: dict[str, str] = {
    "Ready": "空闲",
    "Moving": "移动中",
    "Pause": "暂停",
    "Homing": "回零",
    "ATC": "换刀中",
}

# 小屏软急停 / 急停松开后的锁存码：可安全发 $X。硬急停按下（10）不解锁。
SOFT_ESTOP_ALARM_CODES: frozenset[int] = frozenset({0, 3})
AUTO_UNLOCK_COOLDOWN_SEC = 2.0


def status_word(status: str | None) -> str:
    """状态行首字段，去掉 ``Alarm:0`` 中的码。"""
    raw = str(status or "").strip()
    if ":" in raw:
        raw = raw.split(":", 1)[0].strip()
    return raw


def alarm_code_from_status(status: str | None, code: int | None = None) -> int | None:
    """优先用显式码，否则从 ``Alarm:N`` / ``Alarm:24-xx-yy`` 取主码。"""
    if code is not None:
        try:
            return int(code)
        except (TypeError, ValueError):
            pass
    raw = str(status or "").strip()
    if ":" not in raw:
        return None
    rest = raw.split(":", 1)[1].strip()
    head = rest.split("-", 1)[0].strip()
    if head.isdigit():
        return int(head)
    return None


def is_soft_estop_alarm(status: str | None, code: int | None = None) -> bool:
    """是否为可自动解锁的软急停锁存（Alarm:0 / Alarm:3）。"""
    if status_word(status).lower() != "alarm":
        return False
    n = alarm_code_from_status(status, code)
    if n is None:
        n = 0
    return n in SOFT_ESTOP_ALARM_CODES


def should_auto_unlock_on_status(
    *,
    enabled: bool,
    prev_status: str | None,
    status: str | None,
    code: int | None = None,
    prev_code: int | None = None,
    now_mono: float = 0.0,
    last_unlock_mono: float = 0.0,
    cooldown_sec: float = AUTO_UNLOCK_COOLDOWN_SEC,
    unlock_busy: bool = False,
    connected: bool = True,
) -> bool:
    """进入软急停锁存（含 Alarm:10→0）时是否应自动发解锁。"""
    if not enabled or unlock_busy or not connected:
        return False
    if not is_soft_estop_alarm(status, code):
        return False
    if is_soft_estop_alarm(prev_status, prev_code):
        return False
    if last_unlock_mono and now_mono and (now_mono - last_unlock_mono) < cooldown_sec:
        return False
    return True


# Alarm:N、Alarm:11-x，或 Alarm:24-xx-yy（主轴变频器两级子码）
_RE_ALARM = re.compile(
    r"^Alarm:\s*(\d+)(?:-(\d+)(?:-(\d+))?)?\s*$", re.IGNORECASE
)
_RE_ALARM_ANYWHERE = re.compile(
    r"Alarm:\s*(\d+)(?:-(\d+)(?:-(\d+))?)?", re.IGNORECASE
)


def describe_alarm_code(code: int) -> Optional[str]:
    """返回 Alarm:N 的中文说明；未知编号返回 None。"""
    return ALARM_CODE_DESCRIPTION.get(int(code) & 0xFF)


def describe_alarm_trigger(code: int) -> Optional[str]:
    """返回固件侧触发摘要；未知返回 None。"""
    return ALARM_CODE_TRIGGER.get(int(code) & 0xFF)


def alarm_code_display(code: int) -> str:
    """故障码表「码」列：11/24 带出子码形态。"""
    n = int(code)
    if n == 11:
        return "11-x"
    if n == 24:
        return "24-xx-yy"
    return str(n)


def describe_alarm_11_subcode(sub: int) -> str:
    """解析 Alarm:11-x 电机子码。x 的两级细则未收录时只标出编号。"""
    return f"电机报警-{int(sub)}"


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


def _describe_alarm_with_subcodes(
    code: int, sub_xx: int | None = None, sub_yy: int | None = None
) -> str:
    """按主码和可选子码生成说明。"""
    n = int(code) & 0xFF
    if n == 24 and sub_xx is not None and sub_yy is not None:
        return describe_alarm_24_subcodes(sub_xx, sub_yy)
    if n == 11 and sub_xx is not None and sub_yy is None:
        return describe_alarm_11_subcode(sub_xx)
    if n == 11 and sub_xx is not None and sub_yy is not None:
        return f"电机报警（一级子码 {sub_xx}，二级子码 {sub_yy}）"
    return describe_alarm_code(n) or ""


def format_alarm_code_line(
    code: int, *, sub_xx: int | None = None, sub_yy: int | None = None
) -> str:
    """单行展示：Alarm:N — 说明（11 可带 -x，24 可带 -xx-yy）。"""
    n = int(code) & 0xFF
    desc = _describe_alarm_with_subcodes(n, sub_xx, sub_yy) or "（未收录编号，请对照固件 system.h）"
    if n == 24 and sub_xx is not None and sub_yy is not None:
        return f"Alarm:24-{sub_xx}-{sub_yy} — {desc}"
    if n == 11 and sub_xx is not None and sub_yy is not None:
        return f"Alarm:11-{sub_xx}-{sub_yy} — {desc}"
    if n == 11 and sub_xx is not None:
        return f"Alarm:11-{sub_xx} — {desc}"
    return f"Alarm:{n} — {desc}"


def format_alarm_code_detail(
    code: int, *, sub_xx: int | None = None, sub_yy: int | None = None
) -> str:
    """说明 + 固件触发（供日志/弹窗详情）。"""
    n = int(code) & 0xFF
    desc = _describe_alarm_with_subcodes(n, sub_xx, sub_yy) or "（未收录）"
    trig = describe_alarm_trigger(n)
    if trig:
        return f"{desc}\n  触发: {trig}"
    return desc


def _alarm_match_parts(
    m: re.Match[str],
) -> tuple[int, int | None, int | None]:
    """从正则匹配提取 (主码, 可选一级子码, 可选二级子码)。"""
    code = int(m.group(1), 10)
    g2, g3 = m.group(2), m.group(3)
    xx = int(g2, 10) if g2 is not None else None
    yy = int(g3, 10) if g3 is not None else None
    return code, xx, yy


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
            expl = _describe_alarm_with_subcodes(code, xx, yy) or None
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
    lines.append(f"{'码':<10}  {'说明':<48}  固件触发")
    lines.append("-" * 110)
    for code, desc, trig in iter_alarm_code_table():
        lines.append(f"{alarm_code_display(code):<10}  {desc:<48}  {trig}")
    lines.append("")
    lines.append("Alarm:11 扩展：串口可能上报 Alarm:11-x（电机编号 x=1、2、3、4…）。")
    lines.append(
        "Alarm:24 扩展：串口可能上报 Alarm:24-xx-yy（两级变频器子故障码）；"
        "子码释义见 ALARM_24_SUBCODE_*。"
    )
    lines.append("")
    lines.append("状态字")
    for word, desc in iter_status_word_table():
        lines.append(f"{word:<10}  {desc}")
    lines.append("")
    lines.append("详细报警信息：https://www.grbl.cc/1-5")
    return "\n".join(lines) + "\n"


def iter_status_word_table() -> list[tuple[str, str]]:
    """状态字表：(状态, 说明)，按现场常用顺序。"""
    order = ("Ready", "Moving", "Pause", "Homing", "ATC")
    return [(word, STATUS_WORD_DESCRIPTION[word]) for word in order]
