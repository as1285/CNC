"""解析主控状态行 ``<Ready|MPos:...>`` 并生成机器状态表行（对齐 Nest Studio getMachineStatus）。"""
from __future__ import annotations

import json
import re
from typing import Any

from core.cnc4_protocol import (
    DRAWBAR_SPINDLE_STATUS,
    PROBE_LIFT_STATUS,
    _MS_STATUS_DECODE_SPEC,
)

_MS_FIELDS = (
    "WL", "WR", "R", "LR", "D", "L", "AF", "H", "SF", "VC", "TP", "BR", "HW", "SC",
    "FA", "EV", "SE", "RF", "LA", "TK", "FSW", "LSW", "RSW", "FSS", "LSS", "RSS",
    "CR", "TD", "CM", "PM", "C", "B", "SA", "CO", "CP", "EEPROM", "LA2", "VCS",
    "VCA", "VFD", "SJ", "TDC", "CSA", "CSB", "BRN", "BR1", "BR2",
)

_MS_FIELD_LABELS: dict[str, str] = {
    "WL": "左水箱状态",
    "WR": "右水箱状态",
    "R": "执行 Gcode",
    "LR": "激光测距",
    "D": "防护门",
    "L": "照明灯",
    "AF": "空气过滤",
    "H": "回过零点",
    "SF": "主轴风扇",
    "VC": "真空吸盘",
    "TP": "刀库安装位置",
    "BR": "毛刷状态",
    "HW": "手轮",
    "SC": "副控制器",
    "FA": "第四轴",
    "EV": "电动虎钳",
    "SE": "主轴末端板",
    "RF": "RFID 通信",
    "LA": "激光器",
    "TK": "刀库",
    "FSW": "前螺杆电机开关",
    "LSW": "左螺杆电机开关",
    "RSW": "右螺杆电机开关",
    "FSS": "前螺杆电机状态",
    "LSS": "左螺杆电机状态",
    "RSS": "右螺杆电机状态",
    "CR": "通信状态重置",
    "TD": "刀库舵机状态",
    "CM": "拉刀主轴状态",
    "PM": "探针升缩状态",
    "C": "冷却喷出",
    "B": "吹渣气嘴",
    "SA": "安全模式",
    "CO": "排渣门传感器",
    "CP": "排渣管道传感器",
    "EEPROM": "外部 EEPROM 存在",
    "LA2": "主轴灯光状态",
    "VCS": "虎钳加紧状态",
    "VCA": "虎钳电机报警",
    "VFD": "变频器通信正常",
    "SJ": "主轴喷气状态",
    "TDC": "刀库舵机校准状态",
    "CSA": "拉刀松刀补偿后堵转",
    "CSB": "拉刀松刀补偿前堵转",
    "BRN": "毛刷头需要装卸",
    "BR1": "一段毛刷接入",
    "BR2": "二段毛刷接入",
}

if len(_MS_FIELDS) != len(_MS_STATUS_DECODE_SPEC):
    raise RuntimeError(
        f"MS 字段数 {len(_MS_FIELDS)} 与解码表 {len(_MS_STATUS_DECODE_SPEC)} 不一致"
    )

_SPINDLE_STATUS = {"3": "正转", "4": "反转", "5": "停止"}
# 状态行 CM: 夹紧电机状态码（与 MS 位29 拉刀主轴同码表）
_CLAMP_MOTOR_STATUS = DRAWBAR_SPINDLE_STATUS
_PROBE_MOTOR_STATUS = PROBE_LIFT_STATUS

# 周期上报首字段 → 工具栏中文；未列出的保持原文
_PERIODIC_STATUS_ZH: dict[str, str] = {
    "Idle": "空闲",
    "Ready": "就绪",
    "Moving": "运动",
    "Run": "运行",
    "Hold": "暂停",
    "Pause": "暂停",
    "Alarm": "报警",
    "Home": "回零",
    "Homing": "回零",
    "Jog": "点动",
    "Check": "检查",
    "Door": "防护门",
    "Sleep": "休眠",
}


def format_periodic_status_badge(data: dict[str, Any]) -> tuple[str, str]:
    """把周期上报解析结果压成工具栏短文案与配色种类。

    返回 ``(显示文本, kind)``，kind 为 ``off/ok/run/hold/alarm``。
    """
    raw = str(data.get("status") or "").strip()
    if not raw:
        return "周期: —", "off"
    head, _, rest = raw.partition(":")
    head = head.strip() or raw
    zh = _PERIODIC_STATUS_ZH.get(head, head)
    if head.lower() == "alarm":
        return f"周期: {zh} {raw}", "alarm"
    bits = [f"周期: {zh}"]
    if zh != head:
        bits[0] = f"周期: {zh}({head})"
    t = data.get("T")
    if t is not None and str(t) != "":
        bits.append(f"T{t}")
    s = data.get("S")
    if s not in (None, "", "0"):
        bits.append(f"S{s}")
    kind = {
        "Hold": "hold",
        "Pause": "hold",
        "Door": "hold",
        "Moving": "run",
        "Run": "run",
        "Jog": "run",
        "Home": "run",
        "Homing": "run",
    }.get(head, "ok")
    return "  ".join(bits), kind


def _is_spindle_override_sf(val: Any) -> bool:
    """状态行 ``SF`` 为倍率百分比；MS 位里的 SF 仅为 0/1 风扇开关。"""
    if val is None:
        return False
    try:
        n = int(val)
    except (TypeError, ValueError):
        return False
    return n > 1


def parse_machine_status_text(status_text: str) -> dict[str, Any]:
    """将 ``<...>`` 状态行解析为 machineData 字典。"""
    cleaned = (status_text or "").strip()
    if cleaned.startswith("<"):
        cleaned = cleaned[1:]
    if cleaned.endswith(">"):
        cleaned = cleaned[:-1]
    if not cleaned:
        return {}

    parts = cleaned.split("|")
    data: dict[str, Any] = {}
    first = parts[0].strip()
    if ":" in first:
        status_name, _, code = first.partition(":")
        data["status"] = status_name.strip()
        code = code.strip()
        if code.isdigit():
            data["codeStatus"] = int(code)
    else:
        data["status"] = first

    for item in parts[1:]:
        item = item.strip()
        if ":" not in item:
            continue
        name, _, key = item.partition(":")
        name = name.strip()
        key = key.strip()
        if not name:
            continue
        if name == "S":
            m_val = str(data.get("M", key))
            data["S"] = "0" if m_val == "5" else key
        elif name == "SF":
            # 状态行 SF:百分比 与 MS 位「主轴风扇」同名；倍率单独记，避免被 MS 覆盖后闪烁
            data["SF"] = key
            if _is_spindle_override_sf(key):
                data["SFpct"] = key
        elif name in ("T", "G", "Ln", "Pc", "Cc", "Ic", "TM"):
            try:
                data[name] = int(key)
            except ValueError:
                data[name] = key
        elif name == "CM":
            # 状态行「夹紧电机状态码」与 MS.CM（拉刀主轴）重名，单独保留
            try:
                data["CMc"] = int(key)
            except ValueError:
                data["CMc"] = key
        elif name == "PM":
            # 状态行「探针电机状态码」与 MS.PM（探针升缩）重名，单独保留
            try:
                data["PMc"] = int(key)
            except ValueError:
                data["PMc"] = key
        elif name == "MS":
            compact = re.sub(r"\s+", "", key)
            # MS 展开会写入 SF=风扇位；保留此前解析到的主轴倍率百分比
            sf_pct = data.get("SFpct")
            for j, field in enumerate(_MS_FIELDS):
                ch = compact[j] if j < len(compact) else "0"
                try:
                    data[field] = int(ch)
                except ValueError:
                    data[field] = ch
            data["MS"] = compact
            if sf_pct is not None:
                data["SFpct"] = sf_pct
        elif name == "Abnormal":
            try:
                data[name] = json.loads(key)
            except json.JSONDecodeError:
                data[name] = key
        elif name in ("REV", "CL", "ZERO", "SCO"):
            try:
                data[name] = int(key)
            except ValueError:
                data[name] = key
        else:
            data[name] = key
            if name == "SR" and _is_spindle_override_sf(key):
                data["SFpct"] = key
    return data


def merge_machine_status_snapshots(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
) -> dict[str, Any]:
    """合并连续状态快照：当帧缺字段时保留上一帧值，避免机器状态表闪烁。"""
    if not previous:
        return dict(current or {})
    if not current:
        return dict(previous)
    merged = dict(previous)
    merged.update(current)
    # 当前帧未带倍率时，沿用粘滞的 SFpct
    if "SFpct" not in current and previous.get("SFpct") is not None:
        merged["SFpct"] = previous["SFpct"]
    return merged


def _meaning_for_ms_field(field: str, val: Any) -> str:
    """?? MS ??????????????"""
    idx = _MS_FIELDS.index(field) if field in _MS_FIELDS else -1
    if 0 <= idx < len(_MS_STATUS_DECODE_SPEC):
        _name, mapping = _MS_STATUS_DECODE_SPEC[idx]
        try:
            return mapping.get(int(val), f"未定义值{val}")
        except (TypeError, ValueError):
            return str(val)
    return ""


def _split_coords(prefix: str, raw: Any, axes: tuple[str, ...]) -> list[tuple[str, str, str]]:
    """?????????????????"""
    text = str(raw or "")
    parts = [p.strip() for p in text.split(",")]
    while len(parts) < len(axes):
        parts.append("")
    rows: list[tuple[str, str, str]] = []
    for axis, val in zip(axes, parts):
        rows.append((f"{prefix} {axis}", val or "—", "mm"))
    return rows


def fs_actual_pair(data: dict[str, Any] | None) -> tuple[str, str]:
    """``FS`` 的两个值：实际进给、实际主轴速度。缺任一则用 ``—``。"""
    raw = str((data or {}).get("FS") or "").strip()
    if not raw:
        return "—", "—"
    parts = [part.strip() for part in raw.split(",")]
    feed = parts[0] if parts and parts[0] else "—"
    spindle = parts[1] if len(parts) > 1 and parts[1] else "—"
    return feed, spindle


def rate_override_pair(data: dict[str, Any] | None) -> tuple[tuple[str, str] | None, tuple[str, str] | None]:
    """从状态字典取出进给倍率与主轴倍率，返回 ``((键, 值), (键, 值))``。"""
    src = data or {}
    feed: tuple[str, str] | None = None
    if "FB" in src:
        feed = ("FB", str(src["FB"]))
    elif "FR" in src:
        feed = ("FR", str(src["FR"]))
    spindle: tuple[str, str] | None = None
    sf_pct = src.get("SFpct")
    if _is_spindle_override_sf(sf_pct):
        spindle = ("SR" if "SR" in src else "SF", str(sf_pct))
    elif _is_spindle_override_sf(src.get("SF")):
        spindle = ("SF", str(src["SF"]))
    elif "SR" in src:
        spindle = ("SR", str(src["SR"]))
    return feed, spindle


def parse_merged_machine_status_from_rx(rx: bytes | None) -> dict[str, Any]:
    """合并同一回包里的多条状态。螺杆速度行常不含 FR/SR，倍率要从另一条带过来。"""
    from core.cnc4_protocol import iter_cnc4_bracket_status_lines_from_rx

    merged: dict[str, Any] | None = None
    for line in iter_cnc4_bracket_status_lines_from_rx(bytes(rx or b"")):
        merged = merge_machine_status_snapshots(merged, parse_machine_status_text(line))
    return merged or {}


def format_rate_override_banner(data: dict[str, Any] | None) -> str:
    """机器信息页顶栏：进给/主轴倍率，以及 FS 的实际进给与主轴速度。"""
    feed, spindle = rate_override_pair(data)
    fs_feed, fs_spin = fs_actual_pair(data)
    feed_txt = f"{feed[0]}: {feed[1]}%" if feed else "—"
    spin_txt = f"{spindle[0]}: {spindle[1]}%" if spindle else "—"
    return (
        f"进给倍率 {feed_txt}\n"
        f"主轴倍率 {spin_txt}\n"
        f"实际进给 {fs_feed}\n"
        f"主轴速度 {fs_spin}"
    )


def format_rate_override_toolbar(data: dict[str, Any] | None) -> str:
    """连接栏右上角单行：倍率，以及 FS 的实际进给与主轴速度。"""
    feed, spindle = rate_override_pair(data)
    fs_feed, fs_spin = fs_actual_pair(data)
    feed_txt = f"{feed[0]}: {feed[1]}%" if feed else "—"
    spin_txt = f"{spindle[0]}: {spindle[1]}%" if spindle else "—"
    return (
        f"进给倍率 {feed_txt}   主轴倍率 {spin_txt}"
        f"   实际进给 {fs_feed}   主轴速度 {fs_spin}"
    )


def build_machine_status_table_rows(data: dict[str, Any]) -> list[tuple[str, str, str]]:
    """生成 (字段, 当前值, 含义) 列表。"""
    if not data:
        return []

    rows: list[tuple[str, str, str]] = []

    rows.extend(_split_coords("机械坐标", data.get("MPos"), ("X", "Y", "Z", "A")))
    rows.extend(_split_coords("工件坐标", data.get("WPos"), ("X", "Y", "Z", "A")))

    if "DR" in data:
        rows.append(("电磁阀状态", str(data["DR"]), ""))
    elif "D" in data:
        rows.append(("电磁阀状态", str(data["D"]), _meaning_for_ms_field("D", data["D"])))

    # 主轴状态：产线 SS: 或旧字段 M:
    if "SS" in data:
        ss_val = str(data["SS"])
        rows.append(("主轴状态", ss_val, _SPINDLE_STATUS.get(ss_val, "")))
    elif "M" in data:
        m_val = str(data["M"])
        rows.append(("主轴状态", m_val, _SPINDLE_STATUS.get(m_val, "")))

    if "G" in data:
        g = data["G"]
        rows.append(("当前工件坐标系", str(g), f"G{g}" if str(g).isdigit() else ""))

    if "ST" in data:
        rows.append(("主轴温度", str(data["ST"]), "°C"))

    # 产线小屏：FB=加工速率倍率；主轴倍率优先用 SFpct（避免被 MS.SF 风扇位覆盖）
    sf_pct = data.get("SFpct")
    if "FB" in data:
        rows.append(("加工速率倍率", str(data["FB"]), "%"))
    elif "FR" in data:
        rows.append(("加工速率倍率", str(data["FR"]), "%"))
    if _is_spindle_override_sf(sf_pct):
        rows.append(("主轴倍率", str(sf_pct), "%"))
    elif _is_spindle_override_sf(data.get("SF")):
        rows.append(("主轴倍率", str(data["SF"]), "%"))
    elif "SR" in data:
        rows.append(("主轴倍率", str(data["SR"]), "%"))

    for label, key, unit in (
        ("风扇速度", "FP", "%"),
        ("前螺杆速度", "BS", "%"),
        ("左螺杆速度", "LS", "%"),
        ("右螺杆速度", "RS", "%"),
    ):
        if key in data:
            rows.append((label, str(data[key]), unit))

    extras: tuple[tuple[str, str, str | None], ...] = (
        ("当前刀号", "T", "T"),
        ("进给速度", "F", None),
        # 产线 SP: 优先；否则用状态行 S:
        ("主轴转速", "SP", None),
        ("主轴转速", "S", None),
        ("激光测距", "LD", "mm"),
        ("左风扇温度", "LFT", "°C"),
        ("右风扇温度", "RFT", "°C"),
        ("实际进给与主轴速度", "FS", None),
        ("缓冲剩余", "Bf", None),
        ("当前执行行数", "Ln", None),
        ("刀库舵机状态码", "TM", None),
        ("夹紧电机状态码", "CMc", None),
        ("探针电机状态码", "PMc", None),
        ("探针电机电流", "Pc", None),
        ("夹紧电机电流", "Cc", None),
        ("变频器工作电流", "Ic", "mA"),
    )
    seen_labels: set[str] = set()
    for label, key, unit in extras:
        if key not in data or label in seen_labels:
            continue
        val = data[key]
        meaning = unit or ""
        if unit == "T":
            meaning = f"T{val}"
        elif key == "CMc":
            try:
                meaning = _CLAMP_MOTOR_STATUS.get(int(val), "")
            except (TypeError, ValueError):
                meaning = ""
        elif key == "PMc":
            try:
                meaning = _PROBE_MOTOR_STATUS.get(int(val), "")
            except (TypeError, ValueError):
                meaning = ""
        rows.append((label, str(val), meaning))
        seen_labels.add(label)

    ms_raw = data.get("MS")
    if isinstance(ms_raw, str) and ms_raw:
        _ = ms_raw  # MS 已展开为各字段，见下方循环

    for field in _MS_FIELDS:
        if field not in data:
            continue
        # 主轴倍率已单独展示；MS.SF 仍显示为「主轴风扇」
        if field == "SF" and _is_spindle_override_sf(data.get("SF")) and "SFpct" not in data:
            continue
        val = data[field]
        label = _MS_FIELD_LABELS.get(field, field)
        rows.append((label, str(val), _meaning_for_ms_field(field, val)))

    status = str(data.get("status", "")).strip()
    if status:
        rows.append(("设备状态", status, ""))

    return rows
