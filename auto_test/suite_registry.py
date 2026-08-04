# -*- coding: utf-8 -*-
"""一键自动化：测试项注册表与场景预设（纯数据，无 Qt）。"""

from __future__ import annotations

from dataclasses import dataclass, field


HOME_ITEM_NAME = "全轴回零($H)"


@dataclass(frozen=True)
class SuiteItemSpec:
    """单项规格。"""

    name: str
    category: str
    start_kw: dict = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    tooltip: str = ""


SUITE_ITEMS: tuple[SuiteItemSpec, ...] = (
    SuiteItemSpec("行程摸底-X", "行程摸底", {"axes": ["X"]}, ("motion",)),
    SuiteItemSpec("行程摸底-Y", "行程摸底", {"axes": ["Y"]}, ("motion",)),
    SuiteItemSpec("行程摸底-Z", "行程摸底", {"axes": ["Z"]}, ("motion",)),
    SuiteItemSpec("限位触发-XYZ", "限位触发", {"repeat_count": 10}, ("motion",)),
    SuiteItemSpec("G53重复精度-X", "精度测试", {}, ("precision", "grating")),
    SuiteItemSpec("回程间隙-X", "精度测试", {}, ("precision", "grating")),
    # 刀库：按 RFID → 门控 → 坐标 梳理；UI 用 MAGAZINE_SUBGROUPS 分子区展示
    SuiteItemSpec("RFID读取测试", "刀库", {"tool_numbers": [1, 2, 3, 4, 5]}, ("magazine", "rfid")),
    SuiteItemSpec("RFID读写测试", "刀库", {}, ("magazine", "rfid")),
    SuiteItemSpec("RFID擦除测试", "刀库", {"tool_numbers": [1, 2]}, ("magazine", "rfid")),
    SuiteItemSpec(
        "装取刀RFID测试",
        "刀库",
        {"tool_no": 1, "total_count": 5},
        ("magazine", "rfid"),
    ),
    SuiteItemSpec(
        "刀库门循环",
        "刀库",
        {"pair_count": 3},
        ("magazine", "door"),
        tooltip="生产测试刀库门循环（换刀流程向 ToolDoorCycle）",
    ),
    SuiteItemSpec(
        "刀库坐标按1号刀换算",
        "刀库",
        {},
        ("magazine", "magazine_coords"),
        tooltip="读取 $T 后按 1 号刀相对偏置换算并写回 2–5 号与对刀仪（保留 1 号刀）",
    ),
    SuiteItemSpec("Z轴探针往复", "探针", {"times": 10}, ("probe",)),
    SuiteItemSpec(
        "分中测试-50x50",
        "分中",
        {"width": 50, "height": 50, "repeat_count": 3},
        ("probe",),
    ),
    SuiteItemSpec("XY软限位撞击", "软限位", {"max_cycles": 3}, ("motion",)),
    SuiteItemSpec(HOME_ITEM_NAME, "回零", {}, ("motion", "home")),
    SuiteItemSpec("主轴刀柄自动测试", "外设测试", {"cycles": 3}, ("peripheral",)),
    SuiteItemSpec("主轴转速自动测试", "外设测试", {}, ("peripheral", "spindle")),
    SuiteItemSpec("探针自动测试", "外设测试", {"cycles": 3}, ("peripheral",)),
    SuiteItemSpec(
        "刀库门自动测试",
        "外设测试",
        {"cycles": 3},
        ("peripheral", "door"),
        tooltip="外设页同款：按 MS.TD 位反向开关门并计时",
    ),
    SuiteItemSpec("虎钳自动测试", "外设测试", {"cycles": 3}, ("peripheral",)),
    SuiteItemSpec("辅助设备自动测试", "外设测试", {"cycles": 2}, ("peripheral",)),
    SuiteItemSpec("排渣螺杆自动测试", "外设测试", {"cycles": 1}, ("peripheral", "chip")),
    SuiteItemSpec("排渣螺杆堵转保护", "外设测试", {}, ("peripheral", "chip", "stall")),
)

SUITE_ITEM_NAMES: tuple[str, ...] = tuple(s.name for s in SUITE_ITEMS)
SUITE_BY_NAME: dict[str, SuiteItemSpec] = {s.name: s for s in SUITE_ITEMS}

# 场景套件「刀库」折叠区内的子分组（名称顺序即展示顺序）
MAGAZINE_SUBGROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "RFID",
        ("RFID读取测试", "RFID读写测试", "RFID擦除测试", "装取刀RFID测试"),
    ),
    ("门控", ("刀库门循环",)),
    ("坐标", ("刀库坐标按1号刀换算",)),
)

PRESETS: dict[str, tuple[str, ...]] = {
    "外设冒烟": (
        "主轴刀柄自动测试",
        "探针自动测试",
        "刀库门自动测试",
        "虎钳自动测试",
        "辅助设备自动测试",
    ),
    "刀库全套": (
        "RFID读取测试",
        "RFID读写测试",
        "RFID擦除测试",
        "装取刀RFID测试",
        "刀库门循环",
        "刀库坐标按1号刀换算",
    ),
    "精度相关": (
        "G53重复精度-X",
        "回程间隙-X",
    ),
    "运动安全": (
        HOME_ITEM_NAME,
        "行程摸底-X",
        "行程摸底-Y",
        "行程摸底-Z",
        "限位触发-XYZ",
    ),
}


def default_run_order(names: list[str] | tuple[str, ...]) -> list[str]:
    """若勾选全轴回零则置队首，其余按注册表顺序。"""
    selected = set(names)
    ordered = [n for n in SUITE_ITEM_NAMES if n in selected]
    if HOME_ITEM_NAME in selected:
        ordered = [HOME_ITEM_NAME] + [n for n in ordered if n != HOME_ITEM_NAME]
    # 兜底：注册表外名称保持原相对顺序
    extras = [n for n in names if n not in SUITE_BY_NAME]
    return ordered + extras


def validate_presets() -> None:
    """启动/自测用：预设名必须指向已注册项。"""
    for preset, items in PRESETS.items():
        for name in items:
            if name not in SUITE_BY_NAME:
                raise KeyError(f"preset {preset!r} unknown item {name!r}")
