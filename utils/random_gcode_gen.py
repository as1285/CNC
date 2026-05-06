"""
使用 NumPy 随机数生成器生成用于测试的简易 G 代码（Grbl/Marlin 风格）。
每次调用可用不同 seed，得到不同随机轨迹；行数由调用方指定。

默认假定 **XY 移动范围约 48mm×48mm 可用区（以原点为中心，含正负坐标）**，**不显式输出 G90**（沿用控制器当前距离模式），
**运动一律用 G91**（不含 G0 快速定位）；X/Y 限制在边距内；Z 与抬刀高度随小行程收紧。
随机进给 **F 为基准区间 [200,900) 的 8%**（在先减慢 60% 的基础上再减慢 80%，即再保留 20%）。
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

# 随机行 F∈[200,900) 再乘以下系数（0.4×0.2=0.08：在上版基础上再减慢 80%）
FEED_BODY_MULTIPLIER = 0.08
_HEADER_F1 = max(1, int(300 * FEED_BODY_MULTIPLIER))
_HEADER_F2 = max(1, int(100 * FEED_BODY_MULTIPLIER))

HEADER = [
    "G21 ; mm",
    "M03 S1000",
    "M09",
    f"G91 X0 Y0 Z1 F{_HEADER_F1}",
    f"G91 Z-0.5 F{_HEADER_F2}",
]
FOOTER = [
    f"G91 Z{Z_CLEARANCE} F{_HEADER_F1}",
    "M05",
    "M30",
]


def _random_body_line(rng: np.random.Generator) -> str:
    """单条随机进给运动（G91，X/Y 在 [XY_LO, XY_HI]，含正负）。"""
    mode = rng.integers(0, 12)
    f = max(1, int(rng.integers(200, 900) * FEED_BODY_MULTIPLIER))

    if mode <= 3:
        x = float(rng.uniform(XY_LO, XY_HI))
        return f"G91 X{x:.3f} F{f}"
    if mode <= 6:
        y = float(rng.uniform(XY_LO, XY_HI))
        return f"G91 Y{y:.3f} F{f}"
    if mode <= 8:
        z = float(rng.uniform(Z_MIN, Z_MAX))
        return f"G91 Z{z:.3f} F{f}"
    if mode == 9:
        x = float(rng.uniform(XY_LO, XY_HI))
        y = float(rng.uniform(XY_LO, XY_HI))
        return f"G91 X{x:.3f} Y{y:.3f} F{f}"
    if mode == 10:
        x = float(rng.uniform(XY_LO, XY_HI))
        y = float(rng.uniform(XY_LO, XY_HI))
        z = float(rng.uniform(Z_MIN, Z_MAX))
        return f"G91 X{x:.3f} Y{y:.3f} Z{z:.3f} F{f}"
    # 偶尔抬刀（略高于工件表面），仍用 G91
    z = float(rng.uniform(1.0, min(2.5, Z_CLEARANCE)))
    return f"G91 Z{z:.3f} F{f}"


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
        body = [_random_body_line(rng) for _ in range(body_n)]
        lines = HEADER + body + FOOTER

    return "\n".join(lines) + "\n"
