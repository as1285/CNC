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


SUITE_ITEMS: tuple[SuiteItemSpec, ...] = (
    # 运动：回零优先展示，执行时若勾选也会排到队首
    SuiteItemSpec(HOME_ITEM_NAME, "运动", {}, ("motion", "home")),
    SuiteItemSpec("行程摸底-X", "运动", {"axes": ["X"]}, ("motion",)),
    SuiteItemSpec("行程摸底-Y", "运动", {"axes": ["Y"]}, ("motion",)),
    SuiteItemSpec("行程摸底-Z", "运动", {"axes": ["Z"]}, ("motion",)),
    SuiteItemSpec("限位触发-XYZ", "运动", {"repeat_count": 10}, ("motion",)),
    SuiteItemSpec("XY软限位撞击", "运动", {"max_cycles": 3}, ("motion",)),
    SuiteItemSpec("G53重复精度-X", "精度", {"axis": "X"}, ("precision", "grating")),
    SuiteItemSpec("G53重复精度-Y", "精度", {"axis": "Y"}, ("precision", "grating")),
    SuiteItemSpec("G53重复精度-Z", "精度", {"axis": "Z"}, ("precision", "grating")),
    SuiteItemSpec("回程间隙-X", "精度", {"axis": "X"}, ("precision", "grating")),
    SuiteItemSpec("回程间隙-Y", "精度", {"axis": "Y"}, ("precision", "grating")),
    SuiteItemSpec("回程间隙-Z", "精度", {"axis": "Z"}, ("precision", "grating")),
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
        "RFID写入读回校验",
        "刀库",
        {"tool_no": 1, "rounds": 1, "reads_per_round": 3},
        ("magazine", "rfid", "verify"),
        tooltip="$200=N → 写标准刀参 → $A 读回比对字段（外设刀库页同款）",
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
    SuiteItemSpec("虎钳自动测试", "外设", {"cycles": 3}, ("peripheral",)),
    SuiteItemSpec("辅助设备自动测试", "外设", {"cycles": 2}, ("peripheral",)),
    SuiteItemSpec(
        "排渣螺杆自动测试",
        "外设",
        {"cycles": 1, "scenario": "full_suite"},
        ("peripheral", "chip"),
        tooltip="外设副控页同款：可选基础启停/规范换向/速度阶梯/并发/实时/压力/综合",
    ),
    SuiteItemSpec("排渣螺杆堵转保护", "外设", {}, ("peripheral", "chip", "stall")),
    SuiteItemSpec(
        "第四轴往返丢步检查",
        "外设",
        {"rounds": 5, "check_lost_steps": True},
        ("peripheral", "aaxis", "aging"),
        tooltip="外设第四轴页同款：A± 快速往返，核对回位误差检测丢步",
    ),
    # —— 回归：原理回归 + 5.3 换刀分支相关路径（独立折叠区，便于一键勾选）——
    SuiteItemSpec(
        "回零原理回归",
        "回归",
        {},
        ("regression", "homing", "principle"),
        tooltip="$H+|H:1 → 分轴 → 可选 $HA（对照 limits_go_home）",
    ),
    SuiteItemSpec(
        "新回零回抽验证",
        "回归",
        {"axis": "Z", "mode": "plus2"},
        ("regression", "homing", "pulloff", "branch53"),
        tooltip="5.3 新回零：脱离限位后再多移约 +2mm；也可改 mode=$27",
    ),
    SuiteItemSpec(
        "主轴原理回归",
        "回归",
        {},
        ("regression", "principle", "spindle"),
        tooltip="紧刀→M03 |S|/|M|→倍率→风扇→松刀 Alarm:23",
    ),
    SuiteItemSpec(
        "松刀门控Alarm23",
        "回归",
        {},
        ("regression", "spindle", "branch53"),
        tooltip="M234 后 M03 应 Alarm:23",
    ),
    SuiteItemSpec(
        "刀库原理回归",
        "回归",
        {},
        ("regression", "magazine", "principle"),
        tooltip="$V/TK → M117/M118 验 MS.TD",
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
        tooltip="前螺杆 M128/M129 对照 MS.FSW",
    ),
)

SUITE_ITEM_NAMES: tuple[str, ...] = tuple(s.name for s in SUITE_ITEMS)
SUITE_BY_NAME: dict[str, SuiteItemSpec] = {s.name: s for s in SUITE_ITEMS}

# 折叠区展示顺序与默认展开
CATEGORY_ORDER: tuple[str, ...] = (
    "回归",
    "运动",
    "刀库",
    "外设",
    "探针",
    "精度",
)

CATEGORY_EXPAND_DEFAULT: dict[str, bool] = {
    "回归": True,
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
        (
            "RFID读取测试",
            "RFID读写测试",
            "RFID擦除测试",
            "装取刀RFID测试",
            "RFID写入读回校验",
        ),
    ),
    ("门控", ("刀库门循环",)),
    ("坐标", ("刀库坐标按1号刀换算",)),
)

# 「回归」区内展示顺序
REGRESSION_ORDER: tuple[str, ...] = (
    "回零原理回归",
    "新回零回抽验证",
    "主轴原理回归",
    "松刀门控Alarm23",
    "刀库原理回归",
    "5.3换刀过程互锁",
    "对刀原理回归",
    "第四轴原理回归",
    "虎钳原理回归",
    "辅助设备原理回归",
    "排渣螺杆原理回归",
)

PRESETS: dict[str, tuple[str, ...]] = {
    "固件原理回归": tuple(REGRESSION_ORDER),
    # 对照 feature/5.3v-new-change-tool / fix/T21… / open-door-bug 等近期修 BUG
    "5.3换刀分支回归": (
        HOME_ITEM_NAME,
        "回零原理回归",
        "新回零回抽验证",
        "主轴原理回归",
        "松刀门控Alarm23",
        "主轴刀柄自动测试",
        "刀库原理回归",
        "刀库门自动测试",
        "5.3换刀过程互锁",
        "RFID写入读回校验",
        "装取刀RFID测试",
        "刀库坐标按1号刀换算",
        "对刀原理回归",
        "探针自动测试",
        "排渣螺杆自动测试",
        "排渣螺杆原理回归",
        "XY软限位撞击",
        "辅助设备自动测试",
        "辅助设备原理回归",
        "虎钳原理回归",
        "第四轴原理回归",
    ),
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
        "RFID写入读回校验",
        "装取刀RFID测试",
        "刀库门循环",
        "刀库坐标按1号刀换算",
    ),
    "精度相关": (
        "G53重复精度-X",
        "G53重复精度-Y",
        "G53重复精度-Z",
        "回程间隙-X",
        "回程间隙-Y",
        "回程间隙-Z",
    ),
    "运动安全": (
        HOME_ITEM_NAME,
        "行程摸底-X",
        "行程摸底-Y",
        "行程摸底-Z",
        "限位触发-XYZ",
    ),
    # 整机一键：除强依赖光栅尺的精度项外全跑一遍
    "整机全项(除精度)": tuple(
        n for n in SUITE_ITEM_NAMES if SUITE_BY_NAME[n].category != "精度"
    ),
}


# —— 每项超时与预估耗时（秒）——
# 超时是「卡死上限」，宽于预估数倍；未列出的项走 DEFAULT_*。
DEFAULT_ITEM_TIMEOUT_SEC = 600.0
DEFAULT_ITEM_EST_SEC = 60.0

ITEM_TIMEOUT_SEC: dict[str, float] = {
    HOME_ITEM_NAME: 300.0,
    "行程摸底-X": 600.0,
    "行程摸底-Y": 600.0,
    "行程摸底-Z": 600.0,
    "限位触发-XYZ": 1800.0,
    "XY软限位撞击": 900.0,
    "G53重复精度-X": 900.0,
    "G53重复精度-Y": 900.0,
    "G53重复精度-Z": 900.0,
    "回程间隙-X": 900.0,
    "回程间隙-Y": 900.0,
    "回程间隙-Z": 900.0,
    "RFID读取测试": 300.0,
    "RFID读写测试": 1800.0,
    "RFID擦除测试": 300.0,
    "装取刀RFID测试": 1800.0,
    "RFID写入读回校验": 600.0,
    "刀库门循环": 300.0,
    "刀库坐标按1号刀换算": 180.0,
    "Z轴探针往复": 900.0,
    "分中测试-50x50": 900.0,
    "主轴刀柄自动测试": 300.0,
    "主轴转速自动测试": 900.0,
    "探针自动测试": 300.0,
    "刀库门自动测试": 300.0,
    "虎钳自动测试": 300.0,
    "辅助设备自动测试": 300.0,
    "排渣螺杆自动测试": 900.0,
    "排渣螺杆堵转保护": 600.0,
    "第四轴往返丢步检查": 1200.0,
    "回零原理回归": 900.0,
    "新回零回抽验证": 600.0,
    "主轴原理回归": 600.0,
    "松刀门控Alarm23": 300.0,
    "刀库原理回归": 300.0,
    "5.3换刀过程互锁": 600.0,
    "对刀原理回归": 300.0,
    "第四轴原理回归": 300.0,
    "虎钳原理回归": 300.0,
    "辅助设备原理回归": 300.0,
    "排渣螺杆原理回归": 300.0,
}

ITEM_EST_SEC: dict[str, float] = {
    HOME_ITEM_NAME: 45.0,
    "行程摸底-X": 90.0,
    "行程摸底-Y": 90.0,
    "行程摸底-Z": 70.0,
    "限位触发-XYZ": 240.0,
    "XY软限位撞击": 120.0,
    "G53重复精度-X": 150.0,
    "G53重复精度-Y": 150.0,
    "G53重复精度-Z": 150.0,
    "回程间隙-X": 150.0,
    "回程间隙-Y": 150.0,
    "回程间隙-Z": 150.0,
    "RFID读取测试": 40.0,
    "RFID读写测试": 300.0,
    "RFID擦除测试": 40.0,
    "装取刀RFID测试": 300.0,
    "RFID写入读回校验": 40.0,
    "刀库门循环": 40.0,
    "刀库坐标按1号刀换算": 25.0,
    "Z轴探针往复": 120.0,
    "分中测试-50x50": 180.0,
    "主轴刀柄自动测试": 40.0,
    "主轴转速自动测试": 180.0,
    "探针自动测试": 40.0,
    "刀库门自动测试": 40.0,
    "虎钳自动测试": 60.0,
    "辅助设备自动测试": 60.0,
    "排渣螺杆自动测试": 150.0,
    "排渣螺杆堵转保护": 120.0,
    "第四轴往返丢步检查": 180.0,
    "回零原理回归": 240.0,
    "新回零回抽验证": 90.0,
    "主轴原理回归": 90.0,
    "松刀门控Alarm23": 30.0,
    "刀库原理回归": 25.0,
    "5.3换刀过程互锁": 120.0,
    "对刀原理回归": 25.0,
    "第四轴原理回归": 40.0,
    "虎钳原理回归": 30.0,
    "辅助设备原理回归": 30.0,
    "排渣螺杆原理回归": 30.0,
}

def _spindle_speed_choices() -> tuple[tuple[str, str], ...]:
    from utils.spindle_speed_auto import SCENARIO_META

    return tuple((sid, title) for sid, title, _h in SCENARIO_META)


def _chip_auger_choices() -> tuple[tuple[str, str], ...]:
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


# —— 逐项可调参数（套件页据此生成 SpinBox）——
ITEM_PARAM_SPECS: dict[str, tuple[ParamSpec, ...]] = {
    "限位触发-XYZ": (
        ParamSpec("repeat_count", "次/侧", 1, 500, 10, "每侧限位触发重复次数"),
    ),
    "XY软限位撞击": (ParamSpec("max_cycles", "轮", 1, 200, 3, "撞击循环轮数"),),
    "行程摸底-X": (ParamSpec("repeat_count", "次", 1, 50, 1, "重复摸底次数"),),
    "行程摸底-Y": (ParamSpec("repeat_count", "次", 1, 50, 1, "重复摸底次数"),),
    "行程摸底-Z": (ParamSpec("repeat_count", "次", 1, 50, 1, "重复摸底次数"),),
    "装取刀RFID测试": (
        ParamSpec("tool_no", "T", 1, 5, 1, "起始刀号"),
        ParamSpec("total_count", "次", 1, 100, 5, "装取刀往复次数"),
    ),
    "RFID写入读回校验": (
        ParamSpec("tool_no", "T", 1, 5, 1, "目标刀号"),
        ParamSpec("rounds", "轮", 1, 100, 1, "写入-读回轮数"),
        ParamSpec("reads_per_round", "读", 1, 20, 3, "每轮 $A 读取次数"),
    ),
    "RFID读写测试": (ParamSpec("round_count", "轮", 1, 100, 10, "写入并读取轮数"),),
    "刀库门循环": (ParamSpec("pair_count", "对", 1, 200, 3, "开关门次数"),),
    "Z轴探针往复": (ParamSpec("times", "次", 1, 200, 10, "探针往复次数"),),
    "分中测试-50x50": (
        ParamSpec("repeat_count", "次", 1, 50, 3, "分中重复次数"),
    ),
    "主轴刀柄自动测试": (ParamSpec("cycles", "轮", 1, 200, 3, "紧松刀循环轮数"),),
    "探针自动测试": (ParamSpec("cycles", "轮", 1, 200, 3, "探针升降轮数"),),
    "刀库门自动测试": (ParamSpec("cycles", "轮", 1, 200, 3, "开关门轮数"),),
    "虎钳自动测试": (ParamSpec("cycles", "轮", 1, 200, 3, "夹松循环轮数"),),
    "辅助设备自动测试": (ParamSpec("cycles", "轮", 1, 100, 2, "辅助序列轮数"),),
    "排渣螺杆自动测试": (ParamSpec("cycles", "轮", 1, 50, 1, "排渣套件轮数"),),
    "5.3换刀过程互锁": (ParamSpec("tool_no", "T", 1, 5, 2, "换刀目标刀号"),),
    "主轴转速自动测试": (ParamSpec("rounds", "轮", 1, 100, 1, "场景重复轮数"),),
    "第四轴往返丢步检查": (
        ParamSpec("rounds", "轮", 1, 10000, 5, "A± 往返轮数"),
    ),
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
    # 超时须宽于预估，否则正常执行会被误判卡死
    for name in SUITE_ITEM_NAMES:
        if item_timeout_sec(name) <= item_est_sec(name):
            raise ValueError(f"{name} 超时 {item_timeout_sec(name)} 未宽于预估")
