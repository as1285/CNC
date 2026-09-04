"""限位老化 / 急停冲击 G-code 生成。"""

from __future__ import annotations

from pathlib import Path

from config_loader import LIMIT_AGING_CYCLES, LIMIT_AGING_FILENAMES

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
    """把文本解析为正整数循环次数，无效返回 None。"""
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
    """按配置展开指定轴的限位老化 G-code。"""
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
    """按循环次数交错展开 XYZ 三轴限位老化。"""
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
    """按循环次数展开急停冲击 G-code。"""
    lines: list[str] = []
    for _ in range(cycles):
        lines.extend(EMERGENCY_IMPACT_CYCLE_LINES)
    return [line.strip() for line in lines if line.strip()]


def generate_vise_gcode(cycles: int) -> list[str]:
    """生成虎钳开合老化 G-code。"""
    return generate_limit_aging_gcode("VISE", cycles)


def vise_cycle_seconds() -> float:
    """按配置中 G4 P 毫秒值估算每个来回秒数（开+关）。"""
    lines = LIMIT_AGING_CYCLES.get("VISE") or []
    total_ms = 0.0
    for line in lines:
        text = line.strip().upper()
        if text.startswith("G4") and "P" in text:
            try:
                total_ms += float(text.split("P", 1)[1].strip().split()[0])
            except ValueError:
                continue
    return total_ms / 1000.0 if total_ms > 0 else 48.0


def estimate_vise_time_seconds(cycles: int) -> float:
    """按循环次数估算虎钳老化总秒数。"""
    return max(0, int(cycles)) * vise_cycle_seconds()


def format_hms(total_seconds: float) -> str:
    """把秒数格式化为时分秒中文文本。"""
    seconds = max(0, int(round(total_seconds)))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}时{minutes:02d}分{secs:02d}秒"


def generate_a_axis_gcode(minutes: float, feed_deg_min: float = 3600.0) -> list[str]:
    """按分钟数生成第四轴连续转动 G-code（默认 3600°/min）。"""
    angle = float(minutes) * float(feed_deg_min)
    feed = float(feed_deg_min)
    return [
        "G91",
        f"G1 A{angle:.3f} F{feed:.3f}".rstrip("0").rstrip("."),
    ]


def default_filename(axis: str) -> str:
    """按轴类型返回默认输出文件名。"""
    axis = axis.upper()
    if axis == "XYZ":
        return LIMIT_AGING_FILENAMES.get("XYZ", "普通老化.txt")
    if axis == "XYZ轴限位":
        return LIMIT_AGING_FILENAMES.get("XYZ轴限位", "XYZ轴限位老化.txt")
    if axis == "VISE":
        return LIMIT_AGING_FILENAMES.get("VISE", "虎钳老化.txt")
    if axis == "A":
        return LIMIT_AGING_FILENAMES.get("A", "第四轴老化.txt")
    return LIMIT_AGING_FILENAMES.get(axis, f"{axis}轴限位老化.txt")


def write_gcode_file(path: Path, lines: list[str]) -> Path:
    """把 G-code 行写入 .txt 并返回实际路径。"""
    file_path = path if path.suffix.lower() == ".txt" else path.with_suffix(".txt")
    file_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return file_path
