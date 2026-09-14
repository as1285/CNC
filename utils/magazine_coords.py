# -*- coding: utf-8 -*-
"""刀库坐标：$210–$245 默认表、相对 1 号刀偏置与换算。"""

from __future__ import annotations

import re

_TOOL_SETTING_BATCH_LINE_RE = re.compile(
    r"(?m)^\s*\$([0-9]{1,4})\s*=\s*([^\r\n#]+?)\s*$"
)

DEFAULT_MAGAZINE_COORDS_BATCH = """$210=-1.736
$211=-31.561
$212=-106.000
$213=-1.336
$214=-65.161
$215=-106.000
$216=-1.436
$217=-97.561
$218=-106.000
$219=-1.336
$220=-130.900
$221=-106.000
$222=-1.536
$223=-163.500
$224=-106.000
$225=-11.836
$226=-3.000
$227=-42.813
$228=-155.180
$229=-12.550
$230=-100.570
$231=-122.180
$232=-12.550
$233=-100.570
$234=-89.180
$235=-12.550
$236=-100.570
$237=-56.180
$238=-12.550
$239=-100.570
$240=-23.180
$241=-12.550
$242=-100.570
$243=-185.000
$244=-21.990
$245=-40.000
"""

# 写回时保留设备 1 号刀，仅更新其余槽
NON_T1_PARAMS: tuple[int, ...] = tuple(
    p
    for p in range(210, 246)
    if p not in (210, 211, 212, 228, 229, 230)
)


def parse_magazine_coord_batch(text: str) -> dict[int, float]:
    """解析 ``$210=…``～``$245=…`` 为参号→浮点值。"""
    out: dict[int, float] = {}
    for m in _TOOL_SETTING_BATCH_LINE_RE.finditer(text or ""):
        try:
            param = int(m.group(1))
            val = float((m.group(2) or "").strip())
        except (ValueError, TypeError):
            continue
        if 210 <= param <= 245:
            out[param] = val
    return out


def magazine_slot_xyz(coords: dict[int, float], start: int, slot: int) -> tuple[float, float, float]:
    """取某朝向第 slot 槽（0=1号刀 … 5=对刀仪）的 XYZ。"""
    p = start + slot * 3
    return (coords[p], coords[p + 1], coords[p + 2])


def magazine_offsets_from_tool1(
    coords: dict[int, float], start: int
) -> list[tuple[float, float, float]]:
    """相对 1 号刀的 6 槽 XYZ 偏移（槽0恒为 0,0,0）。"""
    base = magazine_slot_xyz(coords, start, 0)
    offsets: list[tuple[float, float, float]] = []
    for slot in range(6):
        x, y, z = magazine_slot_xyz(coords, start, slot)
        offsets.append((x - base[0], y - base[1], z - base[2]))
    return offsets


DEFAULT_MAGAZINE_COORDS = parse_magazine_coord_batch(DEFAULT_MAGAZINE_COORDS_BATCH)
MAGAZINE_OFFSETS_VERT = magazine_offsets_from_tool1(DEFAULT_MAGAZINE_COORDS, 210)
MAGAZINE_OFFSETS_HORIZ = magazine_offsets_from_tool1(DEFAULT_MAGAZINE_COORDS, 228)


def pick_tool1_xyz(*sources: dict[int, float], start: int) -> tuple[float, float, float] | None:
    """从多个参号→浮点表中取某朝向 1 号刀 XYZ；按参数顺序优先（粘贴框先于输入框）。"""
    need = (start, start + 1, start + 2)
    for src in sources:
        if not src:
            continue
        if all(p in src for p in need):
            try:
                return (float(src[start]), float(src[start + 1]), float(src[start + 2]))
            except (TypeError, ValueError):
                continue
    return None


def compute_magazine_coords_from_tool1(
    t1_vert: tuple[float, float, float] | None,
    t1_horiz: tuple[float, float, float] | None,
    *,
    offsets_vert: list[tuple[float, float, float]] | None = None,
    offsets_horiz: list[tuple[float, float, float]] | None = None,
) -> dict[int, float]:
    """以校准后的 1 号刀 XYZ 换算刀库坐标。某一朝向为 ``None`` 时不生成该侧。"""
    ov = offsets_vert if offsets_vert is not None else MAGAZINE_OFFSETS_VERT
    oh = offsets_horiz if offsets_horiz is not None else MAGAZINE_OFFSETS_HORIZ
    out: dict[int, float] = {}
    if t1_vert is not None:
        for slot, (dx, dy, dz) in enumerate(ov):
            p = 210 + slot * 3
            out[p] = t1_vert[0] + dx
            out[p + 1] = t1_vert[1] + dy
            out[p + 2] = t1_vert[2] + dz
    if t1_horiz is not None:
        for slot, (dx, dy, dz) in enumerate(oh):
            p = 228 + slot * 3
            out[p] = t1_horiz[0] + dx
            out[p + 1] = t1_horiz[1] + dy
            out[p + 2] = t1_horiz[2] + dz
    return out


def format_magazine_coord_batch(coords: dict[int, float]) -> str:
    """格式化为 ``$N=x.xxx`` 多行文本（三位小数）。"""
    lines = [f"${p}={coords[p]:.3f}" for p in range(210, 246) if p in coords]
    return "\n".join(lines) + ("\n" if lines else "")
