"""稳定性测试预设命令目录与报告辅助函数。"""
from __future__ import annotations

import os

from core.single_board_protocol import (
    build_spindle_end_example_feedback,
    build_sub_controller_example_frame,
    default_poll_send_frame,
)

_STABILITY_PRESET_CACHE: dict[str, list[str]] | None = None

_STABILITY_MAIN_M_PRESETS: dict[str, list[str]] = {
    "main_queue": ["$X"],
    "peripheral_tool_door": ["M117", "M118"],
    "peripheral_probe": ["M122", "M121"],
    "peripheral_spindle": ["M108.100", "M109", "M110", "M233", "M234"],
    "peripheral_spray": ["M7", "M8", "M9"],
    "peripheral_chip_blow": ["M104", "M105", "M106", "M107"],
    "peripheral_aux": ["M125", "M126", "M138", "M139"],
    "peripheral_sub_screw": [
        "M128.100",
        "M129",
        "M130.100",
        "M131",
        "M132.100",
        "M133",
    ],
    "peripheral_sub_dir": ["M235", "M236", "M237", "M238", "M239", "M240"],
}

STABILITY_FIRMWARE_OPTIONS: list[tuple[str, str]] = [
    ("main_queue", "主控 · 解锁/复位 ($X)"),
    ("peripheral_tool_door", "主控 · 刀库门 (M117/M118)"),
    ("peripheral_probe", "主控 · 探针 (M122/M121)"),
    ("peripheral_spindle", "主控 · 主轴风扇/刀柄 (M108–M110/M233/M234)"),
    ("peripheral_spray", "主控 · 喷淋 (M7/M8/M9)"),
    ("peripheral_chip_blow", "主控 · 吹渣 (M104–M107)"),
    ("peripheral_aux", "主控 · 照明/真空吸盘 (M125/M126/M138/M139)"),
    ("peripheral_sub_screw", "主控 · 排渣螺杆启停 (M128–M133)"),
    ("peripheral_sub_dir", "主控 · 排渣螺杆方向 (M235–M240)"),
    ("tool_magazine", "单板 · 刀库轮询 (HEX)"),
    ("spindle_end", "单板 · 主轴末端板 (HEX)"),
    ("sub_controller", "单板 · 副控制器板 (HEX)"),
]


def _bytes_to_hex_cmd_line(frame: bytes) -> str:
    """将字节帧格式化为界面可粘贴的十六进制命令行。"""
    return " ".join(f"{b:02X}" for b in frame)


def _build_stability_preset_cache() -> dict[str, list[str]]:
    """构建稳定性测试固件场景预设缓存，避免重复生成示例帧。"""
    presets = dict(_STABILITY_MAIN_M_PRESETS)
    presets["tool_magazine"] = [_bytes_to_hex_cmd_line(default_poll_send_frame())]
    presets["spindle_end"] = [_bytes_to_hex_cmd_line(build_spindle_end_example_feedback())]
    presets["sub_controller"] = [_bytes_to_hex_cmd_line(build_sub_controller_example_frame())]
    return presets


def build_stability_axis_move_commands(
    step_x: float, step_y: float, step_z: float, feed: float
) -> list[str]:
    """按步距生成稳定性测试用 G91 增量直线移动指令。"""
    f_str = str(int(feed)) if feed == int(feed) else f"{feed:g}"

    def _axis_pair(axis: str, step: float) -> list[str]:
        """为单个轴生成正反向 G91 增量移动指令。"""
        if step == 0:
            return []
        s = f"{step:g}"
        return [
            f"G21 G91 G1 {axis}{s} F{f_str}",
            f"G21 G91 G1 {axis}{-step:g} F{f_str}",
        ]

    cmds: list[str] = []
    cmds.extend(_axis_pair("X", step_x))
    cmds.extend(_axis_pair("Y", step_y))
    cmds.extend(_axis_pair("Z", step_z))
    return cmds


def stability_ui_prefs_path(base_dir: str) -> str:
    """返回稳定性测试界面偏好文件路径。"""
    return os.path.join(base_dir, "config", "stability_ui_prefs.json")


def build_stability_report_preset_catalog() -> tuple[list[dict], list[str]]:
    """生成 Word 报告所需的固件场景预设目录和主控命令列表。"""
    catalog = [
        {"label": label, "commands": list(get_stability_preset_commands(key))}
        for key, label in STABILITY_FIRMWARE_OPTIONS
    ]
    return catalog, list(_collect_stability_main_m_commands())


def _collect_stability_main_m_commands() -> list[str]:
    """合并全部主控预设场景中的 M/G 文本指令。"""
    seen: set[str] = set()
    all_main: list[str] = []
    for cmds in _STABILITY_MAIN_M_PRESETS.values():
        for c in cmds:
            if c not in seen:
                seen.add(c)
                all_main.append(c)
    return all_main


def get_stability_preset_commands(preset_key: str) -> list[str]:
    """返回指定固件稳定性场景的一组预设命令行副本。"""
    global _STABILITY_PRESET_CACHE
    if _STABILITY_PRESET_CACHE is None:
        _STABILITY_PRESET_CACHE = _build_stability_preset_cache()
    lines = _STABILITY_PRESET_CACHE.get(preset_key)
    if not lines:
        lines = _STABILITY_PRESET_CACHE["main_queue"]
    return list(lines)
