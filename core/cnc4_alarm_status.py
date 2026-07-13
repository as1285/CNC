# -*- coding: utf-8 -*-
"""
主控 0x06 等文本载荷中的 Alarm:N、Ready/Moving 等：与《主控》协议表一致的说明（用于解析日志与「测试结果」）。
"""
from __future__ import annotations

import re
from typing import Optional

# Alarm:N → 说明（N 为十进制，与下位机上报一致）
ALARM_CODE_DESCRIPTION: dict[int, str] = {
    0: "手动急停或硬急停松开后",
    1: "“硬限位”，硬限位已触发。机器位置可能因突然停机而丢失。强烈建议重新归零。",
    2: "“软限位”，软限位报警。G代码运动目标超出机器行程。机器位置保留。报警可以安全解锁。",
    3: "“循环中止”，运动中复位。机器位置可能因突然停止而丢失。强烈建议重新归位。",
    4: "探针在探测开始时就已经被触发",
    5: "超过探测距离后还没探测到",
    6: "回零过程中被重置",
    7: "回零过程中门被打开(当前系统没有)",
    8: "回零时已经在限位上",
    9: "超过回零距离后还没找到限位",
    10: "硬急停按下",
    11: "电机报警",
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
}

# 整段载荷为单词时的状态机说明
STATUS_WORD_DESCRIPTION: dict[str, str] = {
    "Ready": "空闲",
    "Moving": "移动中",
    "Pause": "暂停",
    "Homing": "回零",
    "ATC": "换刀中",
}

_RE_ALARM = re.compile(r"^Alarm:\s*(\d+)\s*$", re.IGNORECASE)
_RE_ALARM_ANYWHERE = re.compile(r"Alarm:\s*(\d+)", re.IGNORECASE)
_RE_GRBL_HOLD = re.compile(r"<\s*Hold(?:\||:)", re.IGNORECASE)
_RE_GRBL_ALARM_STATE = re.compile(r"<\s*Alarm(?:\||:)", re.IGNORECASE)
_RE_HEX_RUN = re.compile(r"[0-9A-Fa-f]{20,}")

# 稳定性测试等场景：出现下列 Alarm 码即视为需停发指令（硬急停）
_SAFETY_HALT_ALARM_CODES = frozenset({10})

_BYTES_MSG_PLEASE_UNLOCK = b"MSG:Please unlock"
_BYTES_BRACKET_MSG_PLEASE_UNLOCK = b"[MSG:Please unlock]"


def describe_alarm_code(code: int) -> Optional[str]:
    """???????????????"""
    return ALARM_CODE_DESCRIPTION.get(code & 0xFF)


def explain_cnc4_alarm_status_payload(text: str) -> Optional[str]:
    """
    从一段可打印载荷中解析首条 ``Alarm:N`` 或整段为状态词时的中文说明；无则返回 None。
    多行时自上而下取第一条 ``Alarm:`` 行；否则若去首尾空白后整段为 Ready/Moving 等则释义。
    """
    if not text or not str(text).strip():
        return None
    s = str(text)
    for line in s.splitlines():
        line = line.strip()
        if not line:
            continue
        m = _RE_ALARM.match(line)
        if m:
            n = int(m.group(1), 10)
            return describe_alarm_code(n)
    whole = s.strip()
    if whole in STATUS_WORD_DESCRIPTION:
        return STATUS_WORD_DESCRIPTION[whole]
    return None


def detect_device_safety_halt(text: str) -> Optional[str]:
    """
    从日志/载荷文本判断是否处于「设备锁定」或「急停」类安全状态。
    若应停止自动发指令则返回简短原因说明，否则返回 None。
    """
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
    """从日志行中的连续十六进制串还原字节（如「直接读取到外设响应数据: FEFE…」）。"""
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
    """日志文本 + 内嵌十六进制载荷一并检测（覆盖纯 HEX 日志行）。"""
    hit = detect_device_safety_halt(message)
    if hit:
        return hit
    embedded = _bytes_from_embedded_hex_log(message)
    if embedded:
        return detect_device_safety_halt_in_bytes(embedded)
    return None


def detect_device_safety_halt_in_bytes(data: bytes) -> Optional[str]:
    """从串口原始字节（含 0x06 状态行）检测安全停机条件。"""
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
