"""解析 ``$T`` 回显中的刀库/对刀仪坐标参数。"""

from __future__ import annotations

import re


def t_info_param_range(orientation: int) -> tuple[int, int]:
    """刀库横向 start=228；纵向 start=210。"""
    if orientation == 0:
        return 228, 245
    return 210, 227


def try_parse_t_info_buffer(
    buffer: str, orientation: int
) -> tuple[tuple[str, ...], bool] | None:
    """
    从累积的 ``$T`` 文本提取 T1～T5 与对刀仪共 18 个坐标字符串。
    收齐返回 (x1,y1,z1,…,x6,y6,z6)，否则 None。
    """
    start, end = t_info_param_range(orientation)
    if f"${end}=" not in buffer:
        return None
    values: dict[int, str] = {}
    for i in range(start, end + 1):
        match = re.search(rf"\${i}=(-?\d+(?:\.\d+)?)", buffer)
        if not match:
            return None
        values[i] = match.group(1).strip()
    coords = tuple(values[start + j] for j in range(18))
    return coords, True
