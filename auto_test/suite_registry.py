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
    # 运动：回零优先展示，执行时若勾选也会排到队首
    SuiteItemSpec(HOME_ITEM_NAME, "运动", {}, ("motion", "home")),
    SuiteItemSpec("行程摸底-X", "运动", {"axes": ["X"]}, ("motion",)),
    SuiteItemSpec("行程摸底-Y", "运动", {"axes": ["Y"]}, ("motion",)),
    SuiteItemSpec("行程摸底-Z", "运动", {"axes": ["Z"]}, ("motion",)),
    SuiteItemSpec("限位触发-XYZ", "运动", {"repeat_count": 10}, ("motion",)),
    SuiteItemSpec("XY软限位撞击", "运动", {"max_cycles": 3}, ("motion",)),
    SuiteItemSpec("G53重复精度-X", "精度", {}, ("precision", "grating")),
    SuiteItemSpec("回程间隙-X", "精度", {}, ("precision", "grating")),
    # 刀库：RFID → 门控 → 坐标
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
        "探针",
        {"width": 50, "height": 50, "repeat_count": 3},
        ("probe",),
    ),
    SuiteItemSpec("主轴刀柄自动测试", "外设", {"cycles": 3}, ("peripheral",)),
    SuiteItemSpec("主轴转速自动测试", "外设", {}, ("peripheral", "spindle")),
    SuiteItemSpec("探针自动测试", "外设", {"cycles": 3}, ("peripheral",)),
    SuiteItemSpec(
        "刀库门自动测试",
        "外设",
        {"cycles": 3},
        ("peripheral", "door"),
        tooltip="外设页同款：按 MS.TD 位反向开关门并计时",
    ),
    SuiteItemSpec("虎钳自动测试", "外设", {"cycles": 3}, ("peripheral",)),
    SuiteItemSpec("辅助设备自动测试", "外设", {"cycles": 2}, ("peripheral",)),
    SuiteItemSpec("排渣螺杆自动测试", "外设", {"cycles": 1}, ("peripheral", "chip")),
    SuiteItemSpec("排渣螺杆堵转保护", "外设", {}, ("peripheral", "chip", "stall")),
)

SUITE_ITEM_NAMES: tuple[str, ...] = tuple(s.name for s in SUITE_ITEMS)
SUITE_BY_NAME: dict[str, SuiteItemSpec] = {s.name: s for s in SUITE_ITEMS}

# 折叠区默认展开（精度/探针默认收起，减少首屏噪音）
CATEGORY_EXPAND_DEFAULT: dict[str, bool] = {
    "运动": True,
    "精度": False,
    "刀库": True,
    "探针": False,
    "外设": True,
}

# 场景套件「刀库」内排序（与注册表一致时可作校验）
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
    extras = [n for n in names if n not in SUITE_BY_NAME]
    return ordered + extras


def validate_presets() -> None:
    """启动/自测用：预设名必须指向已注册项。"""
    for preset, items in PRESETS.items():
        for name in items:
            if name not in SUITE_BY_NAME:
                raise KeyError(f"preset {preset!r} unknown item {name!r}")
    mag = {s.name for s in SUITE_ITEMS if s.category == "刀库"}
    flat = {n for _, names in MAGAZINE_SUBGROUPS for n in names}
    if mag != flat:
        raise KeyError(f"MAGAZINE_SUBGROUPS mismatch: {mag ^ flat}")
