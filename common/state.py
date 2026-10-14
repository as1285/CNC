from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class MachineState:
    """从设备状态报文解析出的实时量（生产测试共用）。"""

    idle_status: str = "Ready"
    alarm_code: int = 0
    mpos_x: float = 0.0
    mpos_y: float = 0.0
    mpos_z: float = 0.0
    mpos_a: float = 0.0
    # 刀库安装方向：0 横向($228+)，1 纵向($210+)；来自 MS.TP
    knife_magazine_orientation: int = 1
    # 当前刀号（来自状态行 T 字段）
    tool_number: int = 0
    # 周期状态行 MS 位串（如探针 PM、刀柄 CM）；由自动上报持续刷新
    ms_bits: str = ""
    # LD：激光测距值（mm）
    laser_ranging_value: float = 0.0
    # 工件坐标（来自状态行 WPos）
    wpos_x: float = 0.0
    wpos_y: float = 0.0
    wpos_z: float = 0.0
    wpos_a: float = 0.0
    # 拉刀主轴：MS 位 29（0-based 28），码表见 core.cnc4_protocol.DRAWBAR_SPINDLE_STATUS
    drawbar_spindle_status: int = 0
    # $$ 里的探针相对主轴偏移；$33/$34/$35。None 表示还没读到。
    probe_offset_x: float | None = None
    probe_offset_y: float | None = None
    probe_offset_z: float | None = None
    # $33/$34/$35 探针相对主轴偏移；None 表示还没从固件读到
    probe_offset_x: float | None = None
    probe_offset_y: float | None = None
    probe_offset_z: float | None = None


machstate = MachineState()


def _parse_coord_axis(raw: Any, index: int) -> float:
    """从逗号分隔坐标串中取指定轴浮点值，失败为 0。"""
    text = str(raw or "")
    parts = [p.strip() for p in text.split(",")]
    if index >= len(parts) or not parts[index]:
        return 0.0
    try:
        return float(parts[index])
    except ValueError:
        return 0.0


def get_ms_bit(bit_index: int) -> int | None:
    """读取周期上报缓存的 MS 指定位；无数据或越界返回 None。"""
    bits = machstate.ms_bits or ""
    if bit_index < 0 or bit_index >= len(bits):
        return None
    ch = bits[bit_index]
    if not ch.isdigit():
        return None
    return int(ch)


def update_machstate_from_parsed(data: dict[str, Any]) -> None:
    """用解析后的状态字典刷新全局 machstate。"""
    if not data:
        return
    status = str(data.get("status") or machstate.idle_status)
    machstate.idle_status = status
    if "codeStatus" in data:
        try:
            machstate.alarm_code = int(data["codeStatus"])
        except (TypeError, ValueError):
            machstate.alarm_code = 0
    elif status.strip().lower() != "alarm":
        machstate.alarm_code = 0
    machstate.mpos_x = _parse_coord_axis(data.get("MPos"), 0)
    machstate.mpos_y = _parse_coord_axis(data.get("MPos"), 1)
    machstate.mpos_z = _parse_coord_axis(data.get("MPos"), 2)
    machstate.mpos_a = _parse_coord_axis(data.get("MPos"), 3)
    if "WPos" in data:
        machstate.wpos_x = _parse_coord_axis(data.get("WPos"), 0)
        machstate.wpos_y = _parse_coord_axis(data.get("WPos"), 1)
        machstate.wpos_z = _parse_coord_axis(data.get("WPos"), 2)
        machstate.wpos_a = _parse_coord_axis(data.get("WPos"), 3)
    if "TP" in data:
        try:
            machstate.knife_magazine_orientation = int(data["TP"])
        except (TypeError, ValueError):
            pass
    if "T" in data:
        try:
            machstate.tool_number = int(data["T"])
        except (TypeError, ValueError):
            pass
    if "MS" in data:
        compact = str(data.get("MS") or "").strip()
        if compact:
            machstate.ms_bits = compact
            drawbar = get_ms_bit(28)
            if drawbar is not None:
                machstate.drawbar_spindle_status = drawbar
    if "LD" in data:
        try:
            machstate.laser_ranging_value = float(data["LD"])
        except (TypeError, ValueError):
            pass
