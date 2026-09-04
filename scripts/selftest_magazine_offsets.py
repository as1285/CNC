#!/usr/bin/env python3
"""刀库坐标相对 1 号刀偏置换算自测。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.magazine_coords import (
    DEFAULT_MAGAZINE_COORDS,
    MAGAZINE_OFFSETS_HORIZ,
    MAGAZINE_OFFSETS_VERT,
    compute_magazine_coords_from_tool1,
    format_magazine_coord_batch,
)


def main() -> int:
    """运行本文件离线自测。"""
    t1_v = (
        DEFAULT_MAGAZINE_COORDS[210],
        DEFAULT_MAGAZINE_COORDS[211],
        DEFAULT_MAGAZINE_COORDS[212],
    )
    t1_h = (
        DEFAULT_MAGAZINE_COORDS[228],
        DEFAULT_MAGAZINE_COORDS[229],
        DEFAULT_MAGAZINE_COORDS[230],
    )
    got = compute_magazine_coords_from_tool1(t1_v, t1_h)
    for p in range(210, 246):
        assert abs(got[p] - DEFAULT_MAGAZINE_COORDS[p]) < 1e-9, (
            p,
            got[p],
            DEFAULT_MAGAZINE_COORDS[p],
        )
    assert MAGAZINE_OFFSETS_VERT[0] == (0.0, 0.0, 0.0)
    assert MAGAZINE_OFFSETS_HORIZ[0] == (0.0, 0.0, 0.0)
    for i, expect_dx in enumerate((0.0, 33.0, 66.0, 99.0, 132.0)):
        assert abs(MAGAZINE_OFFSETS_HORIZ[i][0] - expect_dx) < 1e-9
    shifted = compute_magazine_coords_from_tool1(
        (t1_v[0] + 1.0, t1_v[1] - 2.0, t1_v[2] + 3.0),
        (t1_h[0] + 1.0, t1_h[1] - 2.0, t1_h[2] + 3.0),
    )
    assert abs(shifted[213] - (DEFAULT_MAGAZINE_COORDS[213] + 1.0)) < 1e-9
    assert abs(shifted[231] - (DEFAULT_MAGAZINE_COORDS[231] + 1.0)) < 1e-9
    text = format_magazine_coord_batch(got)
    assert "$210=-1.736" in text and "$245=-40.000" in text
    # peripheral_test 仍 re-export 兼容符号
    from ui.modules import peripheral_test as pe

    assert pe.compute_magazine_coords_from_tool1 is compute_magazine_coords_from_tool1
    print("[PASS] magazine offsets round-trip + horizontal pitch")
    print("vert offsets (rel T1):")
    for i, o in enumerate(MAGAZINE_OFFSETS_VERT):
        label = ("T1", "T2", "T3", "T4", "T5", "对刀仪")[i]
        print(f"  {label}: dX={o[0]:+.3f} dY={o[1]:+.3f} dZ={o[2]:+.3f}")
    print("horiz offsets (rel T1):")
    for i, o in enumerate(MAGAZINE_OFFSETS_HORIZ):
        label = ("T1", "T2", "T3", "T4", "T5", "对刀仪")[i]
        print(f"  {label}: dX={o[0]:+.3f} dY={o[1]:+.3f} dZ={o[2]:+.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
