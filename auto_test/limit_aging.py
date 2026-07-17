"""限位老化 / 急停冲击 G-code 生成。"""

from __future__ import annotations

from pathlib import Path

from auto_test.config_loader import LIMIT_AGING_CYCLES, LIMIT_AGING_FILENAMES

EMERGENCY_IMPACT_DEFAULT_NAME = "急停冲击Gcode.txt"
EMERGENCY_IMPACT_FEED_X = 5000
EMERGENCY_IMPACT_FEED_Y = 5000
EMERGENCY_IMPACT_FEED_Z = 3500
EMERGENCY_IMPACT_CYCLE_LINES = (
    "G53 G90 G0 X0",
    f"$J=G21 G91 X-200 F{EMERGENCY_IMPACT_FEED_X}",
    "0x85",
    "G53 G90 G0 X-200",
    f"$J=G21 G91 X200 F{EMERGENCY_IMPACT_FEED_X}",
    "0x85",
    "G53 G90 G0 Y0",
    f"$J=G21 G91 Y-200 F{EMERGENCY_IMPACT_FEED_Y}",
    "0x85",
    "G53 G90 G0 Y-200",
    f"$J=G21 G91 Y200 F{EMERGENCY_IMPACT_FEED_Y}",
    "0x85",
    "G53 G90 G0 Z0",
    f"$J=G21 G91 Z-120 F{EMERGENCY_IMPACT_FEED_Z}",
    "0x85",
    "G53 G90 G0 Z-120",
    f"$J=G21 G91 Z120 F{EMERGENCY_IMPACT_FEED_Z}",
    "0x85",
    "G53 G90 G0 X0 Y0 Z0",
)


def parse_cycles(text: str) -> int | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        cycles = int(text)
    except ValueError:
        return None
    if cycles <= 0:
        return None
    return cycles


def generate_limit_aging_gcode(axis: str, cycles: int) -> list[str]:
    axis = axis.upper()
    cycle_lines = LIMIT_AGING_CYCLES.get(axis)
    if not cycle_lines:
        raise ValueError(f"config.json 中未配置 limit_aging_cycles.{axis}")
    lines: list[str] = []
    if axis == "Z":
        lines.append("G53 G90 G0 X-200")
    for _ in range(cycles):
        lines.extend(cycle_lines)
    return [line.strip() for line in lines if line.strip()]


def generate_xyz_limit_aging_gcode(cycles: int) -> list[str]:
    axes = ("X", "Y", "Z")
    missing = [axis for axis in axes if not LIMIT_AGING_CYCLES.get(axis)]
    if missing:
        raise ValueError(f"缺少配置: {', '.join(missing)}")
    lines: list[str] = ["G53 G90 G0 X-200"]
    for _ in range(cycles):
        for axis in axes:
            lines.extend(LIMIT_AGING_CYCLES[axis])
    return [line.strip() for line in lines if line.strip()]


def generate_emergency_impact_gcode(cycles: int) -> list[str]:
    lines: list[str] = []
    for _ in range(cycles):
        lines.extend(EMERGENCY_IMPACT_CYCLE_LINES)
    return [line.strip() for line in lines if line.strip()]


def default_filename(axis: str) -> str:
    axis = axis.upper()
    if axis == "XYZ":
        return LIMIT_AGING_FILENAMES.get("XYZ", "普通老化.txt")
    if axis == "XYZ轴限位":
        return LIMIT_AGING_FILENAMES.get("XYZ轴限位", "XYZ轴限位老化.txt")
    return LIMIT_AGING_FILENAMES.get(axis, f"{axis}轴限位老化.txt")


def write_gcode_file(path: Path, lines: list[str]) -> Path:
    file_path = path if path.suffix.lower() == ".txt" else path.with_suffix(".txt")
    file_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return file_path
