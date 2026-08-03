#!/usr/bin/env python3
"""刀库坐标相对 1 号刀偏置换算自测。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ui.modules.peripheral_test import (
    _DEFAULT_MAGAZINE_COORDS,
    _MAGAZINE_OFFSETS_HORIZ,
    _MAGAZINE_OFFSETS_VERT,
    compute_magazine_coords_from_tool1,
    format_magazine_coord_batch,
)


def main() -> None:
    t1_v = (
        _DEFAULT_MAGAZINE_COORDS[210],
        _DEFAULT_MAGAZINE_COORDS[211],
        _DEFAULT_MAGAZINE_COORDS[212],
    )
    t1_h = (
        _DEFAULT_MAGAZINE_COORDS[228],
        _DEFAULT_MAGAZINE_COORDS[229],
        _DEFAULT_MAGAZINE_COORDS[230],
    )
    got = compute_magazine_coords_from_tool1(t1_v, t1_h)
    for p in range(210, 246):
        assert abs(got[p] - _DEFAULT_MAGAZINE_COORDS[p]) < 1e-9, (
            p,
            got[p],
            _DEFAULT_MAGAZINE_COORDS[p],
        )
    assert _MAGAZINE_OFFSETS_VERT[0] == (0.0, 0.0, 0.0)
    assert _MAGAZINE_OFFSETS_HORIZ[0] == (0.0, 0.0, 0.0)
    # 横库刀间距应为 +33mm X
    for i, expect_dx in enumerate((0.0, 33.0, 66.0, 99.0, 132.0), start=0):
        if i >= 5:
            break
        assert abs(_MAGAZINE_OFFSETS_HORIZ[i][0] - expect_dx) < 1e-9
    # 平移 1 号刀后结构保持
    shifted = compute_magazine_coords_from_tool1(
        (t1_v[0] + 1.0, t1_v[1] - 2.0, t1_v[2] + 3.0),
        (t1_h[0] + 1.0, t1_h[1] - 2.0, t1_h[2] + 3.0),
    )
    assert abs(shifted[213] - (_DEFAULT_MAGAZINE_COORDS[213] + 1.0)) < 1e-9
    assert abs(shifted[231] - (_DEFAULT_MAGAZINE_COORDS[231] + 1.0)) < 1e-9
    text = format_magazine_coord_batch(got)
    assert "$210=-1.736" in text and "$245=-40.000" in text
    print("[PASS] magazine offsets round-trip + horizontal pitch")
    print("vert offsets (rel T1):")
    for i, o in enumerate(_MAGAZINE_OFFSETS_VERT):
        label = ("T1", "T2", "T3", "T4", "T5", "对刀仪")[i]
        print(f"  {label}: dX={o[0]:+.3f} dY={o[1]:+.3f} dZ={o[2]:+.3f}")
    print("horiz offsets (rel T1):")
    for i, o in enumerate(_MAGAZINE_OFFSETS_HORIZ):
        label = ("T1", "T2", "T3", "T4", "T5", "对刀仪")[i]
        print(f"  {label}: dX={o[0]:+.3f} dY={o[1]:+.3f} dZ={o[2]:+.3f}")


if __name__ == "__main__":
    main()
