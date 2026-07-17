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


machstate = MachineState()


def _parse_coord_axis(raw: Any, index: int) -> float:
    text = str(raw or "")
    parts = [p.strip() for p in text.split(",")]
    if index >= len(parts) or not parts[index]:
        return 0.0
    try:
        return float(parts[index])
    except ValueError:
        return 0.0


def update_machstate_from_parsed(data: dict[str, Any]) -> None:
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


def update_machstate_from_rx(rx: bytes) -> None:
    if not rx:
        return
    from core.cnc4_protocol import extract_cnc4_bracket_status_line_from_rx
    from core.machine_status_parse import parse_machine_status_text

    bracket = extract_cnc4_bracket_status_line_from_rx(rx)
    if not bracket:
        return
    update_machstate_from_parsed(parse_machine_status_text(bracket))
