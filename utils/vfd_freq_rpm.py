"""变频器显示频率 ↔ 主轴转速换算（对齐固件 spindle_rpm_to_hz）。

硬件 0.5.4（英威腾）屏显为实际 Hz；寄存器单位 0.01 Hz。
- JST / HXL（2 极）：f = n/60，n = f×60
- 德磁 DC（4 极）：f = n/30，n = f×30；rpm≥17970 时写入频率钳到 599.00 Hz

旧协议（汇腾等）另用 rpm/6，本模块默认按屏显 Hz 换算，不走旧标度。
"""
from __future__ import annotations

from typing import Literal

MotorKind = Literal["jst_hxl", "dc"]

MOTOR_LABELS: dict[MotorKind, str] = {
    "jst_hxl": "JST/HXL（2极）",
    "dc": "德磁DC（4极）",
}

# 与固件一致：DC 在高转速钳位到 599.00 Hz
DC_HZ_CLAMP = 599.0
DC_RPM_CLAMP_FROM = 17970.0


def rpm_per_hz(motor: MotorKind) -> float:
    """返回该电机「1 Hz 对应多少 rpm」。"""
    if motor == "dc":
        return 30.0
    return 60.0


def rpm_to_hz(rpm: float, motor: MotorKind = "jst_hxl") -> float:
    """转速 → 屏显频率（Hz）。DC 高转速按固件钳到 599.00。"""
    if rpm < 0:
        raise ValueError("转速不能为负")
    hz = rpm / rpm_per_hz(motor)
    if motor == "dc" and rpm >= DC_RPM_CLAMP_FROM and hz > 0:
        return DC_HZ_CLAMP
    return hz


def hz_to_rpm(hz: float, motor: MotorKind = "jst_hxl") -> float:
    """屏显频率（Hz）→ 转速。按极数反算，不做钳位还原。"""
    if hz < 0:
        raise ValueError("频率不能为负")
    return hz * rpm_per_hz(motor)


def hz_to_register(hz: float) -> int:
    """实际 Hz → 英威腾 0.01 Hz 寄存器值（四舍五入）。"""
    if hz < 0:
        raise ValueError("频率不能为负")
    return int(round(hz * 100.0))


def register_to_hz(reg: int) -> float:
    """0.01 Hz 寄存器值 → 实际 Hz。"""
    if reg < 0:
        raise ValueError("寄存器值不能为负")
    return reg / 100.0


def format_hz(hz: float) -> str:
    """格式化屏显频率，保留两位小数。"""
    return f"{hz:.2f}"


def format_rpm(rpm: float) -> str:
    """格式化转速；接近整数时去掉多余小数。"""
    if abs(rpm - round(rpm)) < 1e-6:
        return str(int(round(rpm)))
    return f"{rpm:.2f}"
