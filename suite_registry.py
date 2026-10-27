# -*- coding: utf-8 -*-
"""一键自动化：测试项注册表与场景预设（纯数据，无 Qt）。"""

from __future__ import annotations

from dataclasses import dataclass, field


HOME_ITEM_NAME = "回零回归"


@dataclass(frozen=True)
class SuiteItemSpec:
    """单项规格。"""

    name: str
    category: str
    start_kw: dict = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    tooltip: str = ""


@dataclass(frozen=True)
class ParamSpec:
    """单项可调参数（供套件页生成 SpinBox）。"""

    key: str
    label: str
    minimum: int
    maximum: int
    default: int
    tooltip: str = ""


@dataclass(frozen=True)
class ChoiceSpec:
    """单项枚举参数（供套件页生成下拉框），options 为 (值, 显示名)。"""

    key: str
    label: str
    options: tuple[tuple[str, str], ...]
    default: str
    tooltip: str = ""


@dataclass(frozen=True)
class CheckGroupSpec:
    """一组可多选参数（供套件页生成复选框），options 为 (值, 显示名)。"""

    key: str
    options: tuple[tuple[int, str], ...]
    default: tuple[int, ...]
    tooltip: str = ""


SUITE_ITEMS: tuple[SuiteItemSpec, ...] = (
    # 刀库：RFID（写后读回校验）
    SuiteItemSpec(
        "RFID读写测试",
        "刀库",
        {"tool_numbers": [1], "round_count": 1, "reads_per_round": 3},
        ("magazine", "rfid"),
        tooltip="勾选刀号后按刀写入标准刀参，再 $A 读回比对（可多选，与生产/外设页同款）",
    ),
    SuiteItemSpec(
        "装取刀RFID测试",
        "刀库",
        {"tool_no": 1, "total_count": 5},
        ("magazine", "rfid"),
    ),
    SuiteItemSpec(
        "分中测试-50x50",
        "外设",
        {"width": 50, "height": 50, "repeat_count": 3},
        ("peripheral", "probe"),
    ),
    SuiteItemSpec("主轴刀柄自动测试", "外设", {"cycles": 3}, ("peripheral",)),
    SuiteItemSpec(
        "主轴转速自动测试",
        "外设",
        {"scenario": "full_suite", "rounds": 1},
        ("peripheral", "spindle"),
        tooltip="外设主轴页同款：可选启停/阶梯/倍率(队列|实时)/综合套件",
    ),
    SuiteItemSpec("探针自动测试", "外设", {"cycles": 3}, ("peripheral",)),
    SuiteItemSpec(
        "刀库门自动测试",
        "外设",
        {"cycles": 3},
        ("peripheral", "door"),
        tooltip="外设页同款：按 MS.TD 位反向开关门并计时",
    ),
    SuiteItemSpec("辅助设备自动测试", "外设", {"cycles": 2}, ("peripheral",)),
    SuiteItemSpec(
        "排渣螺杆自动测试",
        "外设",
        {"cycles": 1, "scenario": "full_suite"},
        ("peripheral", "chip"),
        tooltip="外设副控页同款：可选基础启停/规范换向/速度阶梯/并发/实时/压力/综合",
    ),
    # —— 回归：原理回归 + 5.3 换刀分支相关路径（独立折叠区，便于一键勾选）——
    SuiteItemSpec(
        "主轴原理回归",
        "回归",
        {},
        ("regression", "principle", "spindle", "branch53"),
        tooltip="紧刀→M03 |S|/|M|→倍率→风扇→松刀门控 Alarm:23（含原独立 Alarm23 项）",
    ),
    SuiteItemSpec(
        "刀库原理回归",
        "回归",
        {},
        ("regression", "magazine", "principle"),
        tooltip="$V/TK → M117/M118 验 MS.TD（门控语义；循环耐久用「刀库门自动测试」）",
    ),
    SuiteItemSpec(
        "5.3换刀过程互锁",
        "回归",
        {"tool_no": 2},
        ("regression", "magazine", "interlock", "branch53"),
        tooltip="换刀过程中注入喷淋/松刀/主轴，验证不卡死可收尾（对照 5.3 换刀分支）",
    ),
    SuiteItemSpec(
        "对刀原理回归",
        "回归",
        {},
        ("regression", "tool_setting", "principle"),
        tooltip="$T 解析 → 按 1 号刀换算 → 抽样写回校验",
    ),
    SuiteItemSpec(
        "第四轴原理回归",
        "回归",
        {},
        ("regression", "aaxis", "principle"),
        tooltip="$HA + A±；离线测 Alarm:9",
    ),
    SuiteItemSpec(
        "虎钳原理回归",
        "回归",
        {},
        ("regression", "vise", "principle"),
        tooltip="EV/$V → M242/M241 → M243",
    ),
    SuiteItemSpec(
        "辅助设备原理回归",
        "回归",
        {},
        ("regression", "aux", "principle"),
        tooltip="照明/喷淋/风扇/吹渣对照 MS",
    ),
    SuiteItemSpec(
        "排渣螺杆原理回归",
        "回归",
        {},
        ("regression", "chip", "principle"),
        tooltip="三路螺杆单路正/反转、两路并发、三路并发，每段≥10s 对照 MS",
    ),
    SuiteItemSpec(
        "子模块通信丢包率",
        "回归",
        {"sample_count": 5, "interval_sec": 2},
        ("regression", "comm", "packet_loss"),
        tooltip="$PL 多次采样：检查各子模块丢包率与波动稳定性",
    ),
)

SUITE_ITEM_NAMES: tuple[str, ...] = tuple(s.name for s in SUITE_ITEMS)
SUITE_BY_NAME: dict[str, SuiteItemSpec] = {s.name: s for s in SUITE_ITEMS}

# 折叠区展示顺序与默认展开。点检用的刀库/外设放前面，原理回归默认收起。
CATEGORY_ORDER: tuple[str, ...] = (
    "刀库",
    "外设",
    "回归",
)

# 仍属外设功能（计入新版本点检），但列表上不进「外设」折叠框，铺在刀库与外设之间。
OUTSIDE_GROUP_ITEMS: tuple[str, ...] = (
    "分中测试-50x50",
)

CATEGORY_EXPAND_DEFAULT: dict[str, bool] = {
    "刀库": True,
    "外设": True,
    "回归": False,
}

# 场景套件「刀库」内排序（与注册表一致时可作校验）
MAGAZINE_SUBGROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "RFID",
        (
            "RFID读写测试",
            "装取刀RFID测试",
        ),
    ),
)

# 「回归」区内展示顺序
REGRESSION_ORDER: tuple[str, ...] = (
    "主轴原理回归",
    "刀库原理回归",
    "5.3换刀过程互锁",
    "对刀原理回归",
    "第四轴原理回归",
    "虎钳原理回归",
    "辅助设备原理回归",
    "排渣螺杆原理回归",
    "子模块通信丢包率",
)

# 新版本点检：刀库与外设的功能自动化，不含原理回归。
VERSION_CHECK_NAME = "新版本点检"
VERSION_CHECK_ITEMS: tuple[str, ...] = tuple(
    s.name for s in SUITE_ITEMS if s.category in ("刀库", "外设")
)

PRESETS: dict[str, tuple[str, ...]] = {
    VERSION_CHECK_NAME: VERSION_CHECK_ITEMS,
    "固件原理回归": tuple(REGRESSION_ORDER),
    # 对照 5.3 换刀分支：原理语义 + 分支专属路径；耐久循环留给「外设冒烟」
    "5.3换刀分支回归": (
        "主轴原理回归",
        "刀库原理回归",
        "5.3换刀过程互锁",
        "RFID读写测试",
        "装取刀RFID测试",
        "探针自动测试",
        "排渣螺杆原理回归",
        "辅助设备原理回归",
        "虎钳原理回归",
        "第四轴原理回归",
    ),
    "外设冒烟": (
        "主轴刀柄自动测试",
        "探针自动测试",
        "刀库门自动测试",
        "辅助设备自动测试",
    ),
    "刀库全套": (
        "RFID读写测试",
        "装取刀RFID测试",
    ),
    # 整机一键：全部套件项
    "整机全项": tuple(SUITE_ITEM_NAMES),
}


# —— 每项超时与预估耗时（秒）——
# 超时是「卡死上限」，宽于预估数倍；未列出的项走 DEFAULT_*。
DEFAULT_ITEM_TIMEOUT_SEC = 600.0
DEFAULT_ITEM_EST_SEC = 60.0

ITEM_TIMEOUT_SEC: dict[str, float] = {
    "RFID读写测试": 600.0,
    "装取刀RFID测试": 1800.0,
    "分中测试-50x50": 900.0,
    "主轴刀柄自动测试": 300.0,
    "主轴转速自动测试": 900.0,
    "探针自动测试": 300.0,
    "刀库门自动测试": 300.0,
    "辅助设备自动测试": 300.0,
    "排渣螺杆自动测试": 900.0,
    "主轴原理回归": 600.0,
    "刀库原理回归": 300.0,
    "5.3换刀过程互锁": 600.0,
    "对刀原理回归": 300.0,
    "第四轴原理回归": 300.0,
    "虎钳原理回归": 300.0,
    "辅助设备原理回归": 300.0,
    "排渣螺杆原理回归": 600.0,
    "子模块通信丢包率": 120.0,
}

ITEM_EST_SEC: dict[str, float] = {
    "RFID读写测试": 40.0,
    "装取刀RFID测试": 300.0,
    "分中测试-50x50": 180.0,
    "主轴刀柄自动测试": 40.0,
    "主轴转速自动测试": 180.0,
    "探针自动测试": 40.0,
    "刀库门自动测试": 40.0,
    "辅助设备自动测试": 60.0,
    "排渣螺杆自动测试": 150.0,
    "主轴原理回归": 90.0,
    "刀库原理回归": 25.0,
    "5.3换刀过程互锁": 120.0,
    "对刀原理回归": 25.0,
    "第四轴原理回归": 40.0,
    "虎钳原理回归": 30.0,
    "辅助设备原理回归": 30.0,
    "排渣螺杆原理回归": 150.0,
    "子模块通信丢包率": 35.0,
}

def _spindle_speed_choices() -> tuple[tuple[str, str], ...]:
    """从主轴转速自动测元数据生成套件下拉选项。"""
    from utils.spindle_speed_auto import SCENARIO_META

    return tuple((sid, title) for sid, title, _h in SCENARIO_META)


def _chip_auger_choices() -> tuple[tuple[str, str], ...]:
    """从排渣螺杆自动测元数据生成套件下拉选项。"""
    from utils.chip_auger_auto_scenarios import SCENARIO_META

    return tuple((sid, title) for sid, title, _h in SCENARIO_META)


# —— 逐项枚举参数（套件页据此生成下拉框）——
ITEM_CHOICE_SPECS: dict[str, tuple[ChoiceSpec, ...]] = {
    "主轴转速自动测试": (
        ChoiceSpec(
            "scenario",
            "场景",
            _spindle_speed_choices(),
            "full_suite",
            "对齐外设主轴页的转速场景选择",
        ),
    ),
    "排渣螺杆自动测试": (
        ChoiceSpec(
            "scenario",
            "场景",
            _chip_auger_choices(),
            "full_suite",
            "对齐外设副控页的排渣场景选择",
        ),
    ),
}


def item_choice_specs(name: str) -> tuple[ChoiceSpec, ...]:
    """该项枚举参数列表；无则空元组。"""
    return ITEM_CHOICE_SPECS.get(name, ())


# —— 逐项多选参数（套件页据此生成复选框）——
ITEM_CHECK_SPECS: dict[str, tuple[CheckGroupSpec, ...]] = {
    "RFID读写测试": (
        CheckGroupSpec(
            "tool_numbers",
            tuple((n, f"T{n}") for n in range(1, 6)),
            (1,),
            "参与写入读回的刀号，可多选；至少保留一把",
        ),
    ),
}


def item_check_specs(name: str) -> tuple[CheckGroupSpec, ...]:
    """该项多选参数列表；无则空元组。"""
    return ITEM_CHECK_SPECS.get(name, ())


def normalize_check_values(spec: CheckGroupSpec, raw: str) -> list[int] | None:
    """把逗号分隔的勾选值收成选项顺序；没有合法值时返回 None。"""
    allowed = {value for value, _title in spec.options}
    found: list[int] = []
    for part in str(raw).replace(";", ",").split(","):
        text = part.strip()
        if not text:
            continue
        try:
            num = int(text)
        except ValueError:
            continue
        if num in allowed and num not in found:
            found.append(num)
    if not found:
        return None
    order = [value for value, _title in spec.options]
    return [num for num in order if num in set(found)]


# —— 逐项可调参数（套件页据此生成 SpinBox）——
ITEM_PARAM_SPECS: dict[str, tuple[ParamSpec, ...]] = {
    "装取刀RFID测试": (
        ParamSpec("tool_no", "T", 1, 5, 1, "起始刀号"),
        ParamSpec("total_count", "次", 1, 100, 5, "装取刀往复次数"),
    ),
    "RFID读写测试": (
        ParamSpec("round_count", "轮", 1, 100, 1, "写入-读回轮数"),
        ParamSpec("reads_per_round", "读", 1, 20, 3, "每轮 $A 读取次数"),
    ),
    "分中测试-50x50": (
        ParamSpec("repeat_count", "次", 1, 50, 3, "分中重复次数"),
    ),
    "主轴刀柄自动测试": (ParamSpec("cycles", "轮", 1, 200, 3, "紧松刀循环轮数"),),
    "探针自动测试": (ParamSpec("cycles", "轮", 1, 200, 3, "探针升降轮数"),),
    "刀库门自动测试": (ParamSpec("cycles", "轮", 1, 200, 3, "开关门轮数"),),
    "辅助设备自动测试": (ParamSpec("cycles", "轮", 1, 100, 2, "辅助序列轮数"),),
    "排渣螺杆自动测试": (ParamSpec("cycles", "轮", 1, 50, 1, "排渣套件轮数"),),
    "排渣螺杆原理回归": (
        ParamSpec("run_sec", "秒", 5, 60, 10, "每段正/反转或并发运行时长"),
    ),
    "子模块通信丢包率": (
        ParamSpec("sample_count", "次", 2, 20, 5, "$PL 采样次数"),
        ParamSpec("interval_sec", "秒", 1, 30, 2, "采样间隔"),
    ),
    "5.3换刀过程互锁": (ParamSpec("tool_no", "T", 1, 5, 2, "换刀目标刀号"),),
    "主轴转速自动测试": (ParamSpec("rounds", "轮", 1, 100, 1, "场景重复轮数"),),
}


def item_timeout_sec(name: str) -> float:
    """该项的卡死超时上限（秒）。"""
    return ITEM_TIMEOUT_SEC.get(name, DEFAULT_ITEM_TIMEOUT_SEC)


def item_est_sec(name: str) -> float:
    """该项的预估耗时（秒），供总时长预估。"""
    return ITEM_EST_SEC.get(name, DEFAULT_ITEM_EST_SEC)


def item_param_specs(name: str) -> tuple[ParamSpec, ...]:
    """该项可调参数列表；无则空元组。"""
    return ITEM_PARAM_SPECS.get(name, ())


def estimate_total_sec(names: list[str] | tuple[str, ...], *, rounds: int = 1) -> float:
    """预估整轮总耗时（秒）。"""
    per_round = sum(item_est_sec(n) for n in names)
    return per_round * max(1, int(rounds))


def format_duration_cn(seconds: float) -> str:
    """秒 → 中文简写时长（如 1小时23分 / 5分30秒 / 42秒）。"""
    total = int(max(0.0, float(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}小时{m}分" if m else f"{h}小时"
    if m:
        return f"{m}分{s}秒" if s else f"{m}分"
    return f"{s}秒"


def default_run_order(names: list[str] | tuple[str, ...]) -> list[str]:
    """按注册表顺序排列已选项。"""
    selected = set(names)
    ordered = [n for n in SUITE_ITEM_NAMES if n in selected]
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
    for name in OUTSIDE_GROUP_ITEMS:
        if name not in SUITE_BY_NAME:
            raise KeyError(f"OUTSIDE_GROUP_ITEMS unknown item {name!r}")
    reg = {s.name for s in SUITE_ITEMS if s.category == "回归"}
    if set(REGRESSION_ORDER) != reg:
        raise KeyError(f"REGRESSION_ORDER mismatch: {set(REGRESSION_ORDER) ^ reg}")
    cats = {s.category for s in SUITE_ITEMS}
    if set(CATEGORY_ORDER) != cats:
        raise KeyError(f"CATEGORY_ORDER mismatch: {set(CATEGORY_ORDER) ^ cats}")
    for name in ITEM_TIMEOUT_SEC:
        if name not in SUITE_BY_NAME:
            raise KeyError(f"ITEM_TIMEOUT_SEC unknown item {name!r}")
    for name in ITEM_EST_SEC:
        if name not in SUITE_BY_NAME:
            raise KeyError(f"ITEM_EST_SEC unknown item {name!r}")
    for name, specs in ITEM_PARAM_SPECS.items():
        if name not in SUITE_BY_NAME:
            raise KeyError(f"ITEM_PARAM_SPECS unknown item {name!r}")
        for ps in specs:
            if not (ps.minimum <= ps.default <= ps.maximum):
                raise ValueError(f"{name} 参数 {ps.key} 默认值越界")
    for name, choices in ITEM_CHOICE_SPECS.items():
        if name not in SUITE_BY_NAME:
            raise KeyError(f"ITEM_CHOICE_SPECS unknown item {name!r}")
        for cs in choices:
            values = [v for v, _t in cs.options]
            if not values:
                raise ValueError(f"{name} 枚举 {cs.key} 无候选值")
            if cs.default not in values:
                raise ValueError(f"{name} 枚举 {cs.key} 默认值不在候选内")
    for name, groups in ITEM_CHECK_SPECS.items():
        if name not in SUITE_BY_NAME:
            raise KeyError(f"ITEM_CHECK_SPECS unknown item {name!r}")
        spec = SUITE_BY_NAME[name]
        for cg in groups:
            values = [v for v, _t in cg.options]
            if len(values) != len(set(values)) or not values:
                raise ValueError(f"{name} 多选 {cg.key} 候选无效")
            if not cg.default or any(v not in values for v in cg.default):
                raise ValueError(f"{name} 多选 {cg.key} 默认值不在候选内")
            got = spec.start_kw.get(cg.key)
            if list(got or []) != [v for v in cg.default]:
                raise ValueError(f"{name} 多选 {cg.key} 与 start_kw 不一致")
    # 超时须宽于预估，否则正常执行会被误判卡死
    for name in SUITE_ITEM_NAMES:
        if item_timeout_sec(name) <= item_est_sec(name):
            raise ValueError(f"{name} 超时 {item_timeout_sec(name)} 未宽于预估")
