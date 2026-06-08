"""
使用 NumPy 随机数生成器生成用于测试的简易 G 代码（Grbl/Marlin 风格）。
每次调用可用不同 seed，得到不同随机轨迹；行数由调用方指定。

默认假定 **XY 移动范围约 48mm×48mm 可用区（以原点为中心，含正负坐标）**，**不显式输出 G90**（沿用控制器当前距离模式），
**运动一律用 G91**（不含 G0 快速定位）；X/Y 限制在边距内；Z 与抬刀高度随小行程收紧。
随机进给 **F 为 [1500, 2500] mm/min**（与控制台/外设点动常用 F2000 同量级）。
"""
from __future__ import annotations

import time

import numpy as np

# 简易生成工作区（mm）：较大 XY 行程便于压测；四周留小边；XY 以原点为中心
WORK_XY_MM = 50.0
XY_MARGIN_MM = 1.0
_XY_USABLE = WORK_XY_MM - 2.0 * XY_MARGIN_MM
_XY_HALF = _XY_USABLE / 2.0
XY_LO = -_XY_HALF
XY_HI = _XY_HALF
Z_MIN = -1.5
Z_MAX = 1.5
Z_CLEARANCE = 3.0  # 结束抬刀（mm），勿大于常见小行程 Z

# 进给 F（mm/min）：简单 G 代码测试用常规切削速度
FEED_BODY_MIN = 1500
FEED_BODY_MAX = 2500
HEADER_FEED_1 = 2000
HEADER_FEED_2 = 1000

HEADER = [
    "G21 ; mm",
    "M03 S1000",
    "M09",
    f"G91 X0 Y0 Z1 F{HEADER_FEED_1}",
    f"G91 Z-0.5 F{HEADER_FEED_2}",
]
FOOTER = [
    f"G91 Z{Z_CLEARANCE} F{HEADER_FEED_1}",
    "M05",
    "M30",
]


def _clamp_delta(cur: float, delta: float, lo: float, hi: float) -> float:
    """G91 增量：保证 cur + delta 落在 [lo, hi]。"""
    if cur + delta < lo:
        return lo - cur
    if cur + delta > hi:
        return hi - cur
    return delta


def _random_body_line(
    rng: np.random.Generator,
    pos: dict[str, float],
) -> str:
    """单条随机进给运动（G91）；按当前累计位置限制增量，避免软限位/行程超限。"""
    f = int(rng.integers(FEED_BODY_MIN, FEED_BODY_MAX + 1))
    z_hi = min(Z_MAX, Z_CLEARANCE)

    for _ in range(24):
        mode = int(rng.integers(0, 12))
        if mode <= 3:
            dx = float(rng.uniform(XY_LO, XY_HI))
            dx = _clamp_delta(pos["x"], dx, XY_LO, XY_HI)
            if abs(dx) < 0.001:
                continue
            pos["x"] += dx
            return f"G91 X{dx:.3f} F{f}"
        if mode <= 6:
            dy = float(rng.uniform(XY_LO, XY_HI))
            dy = _clamp_delta(pos["y"], dy, XY_LO, XY_HI)
            if abs(dy) < 0.001:
                continue
            pos["y"] += dy
            return f"G91 Y{dy:.3f} F{f}"
        if mode <= 8:
            dz = float(rng.uniform(Z_MIN, z_hi))
            dz = _clamp_delta(pos["z"], dz, Z_MIN, z_hi)
            if abs(dz) < 0.001:
                continue
            pos["z"] += dz
            return f"G91 Z{dz:.3f} F{f}"
        if mode == 9:
            dx = _clamp_delta(pos["x"], float(rng.uniform(XY_LO, XY_HI)), XY_LO, XY_HI)
            dy = _clamp_delta(pos["y"], float(rng.uniform(XY_LO, XY_HI)), XY_LO, XY_HI)
            if abs(dx) < 0.001 and abs(dy) < 0.001:
                continue
            pos["x"] += dx
            pos["y"] += dy
            return f"G91 X{dx:.3f} Y{dy:.3f} F{f}"
        if mode == 10:
            dx = _clamp_delta(pos["x"], float(rng.uniform(XY_LO, XY_HI)), XY_LO, XY_HI)
            dy = _clamp_delta(pos["y"], float(rng.uniform(XY_LO, XY_HI)), XY_LO, XY_HI)
            dz = _clamp_delta(pos["z"], float(rng.uniform(Z_MIN, z_hi)), Z_MIN, z_hi)
            if abs(dx) < 0.001 and abs(dy) < 0.001 and abs(dz) < 0.001:
                continue
            pos["x"] += dx
            pos["y"] += dy
            pos["z"] += dz
            return f"G91 X{dx:.3f} Y{dy:.3f} Z{dz:.3f} F{f}"
        dz = float(rng.uniform(0.5, min(2.0, z_hi - pos["z"])))
        if dz < 0.001:
            continue
        pos["z"] += dz
        return f"G91 Z{dz:.3f} F{f}"

    return f"G91 X0 Y0 F{f}"


def generate_random_gcode_program(total_lines: int, seed: int | None = None) -> str:
    """
    生成随机测试 G 代码，总行数（含表头表尾）尽量等于 ``total_lines``。

    :param total_lines: 期望总行数，过小则自动压缩为最短可执行片段
    :param seed: 传入则可复现；默认 None 时用当前时间纳秒，每次点击结果不同
    """
    n = int(total_lines)
    if n < 1:
        n = 1
    if n > 100_000:
        n = 100_000

    if seed is None:
        seed = time.time_ns() & 0xFFFFFFFFFFFFFFFF
    rng = np.random.default_rng(seed)

    h, t = len(HEADER), len(FOOTER)
    if n <= h:
        lines = HEADER[:n]
    elif n <= h + t:
        # 表头占满后只放部分结尾
        rest = n - h
        lines = HEADER + FOOTER[:rest]
    else:
        body_n = n - h - t
        pos = {"x": 0.0, "y": 0.0, "z": 0.0}
        body = [_random_body_line(rng, pos) for _ in range(body_n)]
        lines = HEADER + body + FOOTER

    return "\n".join(lines) + "\n"
