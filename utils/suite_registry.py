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


# 点检测试列表顶部单独展示，仍算外设，计入「新版本点检」。
SCREEN_SN_ITEM_NAME = "获取sn和小屏固件版本"
HEADER_ITEMS: tuple[str, ...] = (SCREEN_SN_ITEM_NAME,)


SUITE_ITEMS: tuple[SuiteItemSpec, ...] = (
    SuiteItemSpec(
        SCREEN_SN_ITEM_NAME,
        "外设",
        {},
        ("peripheral", "sn", "screen"),
        tooltip="发 REQUEST_SN_HWVERSION，读回小屏硬件版本和 SN",
    ),
    # RFID 写后读回：并进外设组，排在主轴刀柄前面。
    SuiteItemSpec(
        "RFID读写测试",
        "外设",
        {"tool_numbers": [1], "round_count": 1, "reads_per_round": 3},
        ("magazine", "rfid"),
        tooltip="勾选刀号后按刀写入标准刀参，再 $A 读回比对（可多选，与生产/外设页同款）",
    ),
    SuiteItemSpec("主轴刀柄自动测试", "外设", {"cycles": 1}, ("peripheral",)),
    SuiteItemSpec(
        "主轴转速自动测试",
        "外设",
        {"scenario": "full_suite", "rounds": 1},
        ("peripheral", "spindle"),
        tooltip="外设主轴页同款：可选启停、转速阶梯或综合套件",
    ),
    SuiteItemSpec("探针自动测试", "外设", {"cycles": 1}, ("peripheral",)),
    SuiteItemSpec(
        "进给倍率自动测试",
        "外设",
        {"distance_mm": 100, "feed_mm_min": 300, "cycles": 1},
        ("peripheral", "feed"),
        tooltip="外设主轴页同款：沿 X 来回，每程把实时进给倍率从 10% 打到 150%",
    ),
    SuiteItemSpec(
        "刀库门自动测试",
        "外设",
        {"cycles": 1},
        ("peripheral", "door"),
        tooltip="外设页同款：按 MS.TD 位反向开关门并计时",
    ),
    SuiteItemSpec(
        "反复换刀自动测试",
        "外设",
        {"tool_numbers": [1], "cycles": 1, "interval_ms": 500},
        ("peripheral", "magazine", "toolchange"),
        tooltip="按勾选刀号发 T 指令，等到状态刀号一致；含 T0 还刀",
    ),
    SuiteItemSpec(
        "虎钳自动测试",
        "外设",
        {"cycles": 1},
        ("peripheral", "vise"),
        tooltip="按 MS.VCS 反向夹紧/松开；只有 0/1 等到位，其余按间隔开环发令",
    ),
    SuiteItemSpec(
        "第四轴往返丢步检查",
        "外设",
        {"rounds": 1},
        ("peripheral", "aaxis"),
        tooltip="A 轴 ±5° 快速往返并核对 MPos.A；点检默认 1 轮，不是外设页的 1000 轮老化",
    ),
    SuiteItemSpec("辅助设备自动测试", "外设", {"cycles": 1}, ("peripheral",)),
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
        tooltip="照明/风扇对照 MS；不含喷淋、吹渣、主轴喷气",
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

# 折叠区展示顺序与默认展开。点检用的外设放前面，原理回归默认收起。
CATEGORY_ORDER: tuple[str, ...] = (
    "外设",
    "回归",
)

# 不进分类折叠框、铺在各分类之间的项。目前为空。
OUTSIDE_GROUP_ITEMS: tuple[str, ...] = ()

CATEGORY_EXPAND_DEFAULT: dict[str, bool] = {
    "外设": True,
    "回归": False,
}

# 若再有「刀库」分类，按这里的顺序排。RFID 读写已并进外设，目前为空。
MAGAZINE_SUBGROUPS: tuple[tuple[str, tuple[str, ...]], ...] = ()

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
    ),
    # 整机一键：全部套件项
    "整机全项": tuple(SUITE_ITEM_NAMES),
}


# —— 每项超时与预估耗时（秒）——
# 超时是「卡死上限」，宽于预估数倍；未列出的项走 DEFAULT_*。
DEFAULT_ITEM_TIMEOUT_SEC = 600.0
DEFAULT_ITEM_EST_SEC = 60.0

ITEM_TIMEOUT_SEC: dict[str, float] = {
    SCREEN_SN_ITEM_NAME: 30.0,
    "RFID读写测试": 600.0,
    "主轴刀柄自动测试": 300.0,
    "主轴转速自动测试": 900.0,
    "探针自动测试": 300.0,
    "进给倍率自动测试": 3600.0,
    "刀库门自动测试": 300.0,
    "反复换刀自动测试": 600.0,
    "虎钳自动测试": 180.0,
    "第四轴往返丢步检查": 300.0,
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
    SCREEN_SN_ITEM_NAME: 8.0,
    "RFID读写测试": 40.0,
    "主轴刀柄自动测试": 15.0,
    "主轴转速自动测试": 180.0,
    "探针自动测试": 15.0,
    "进给倍率自动测试": 120.0,
    "刀库门自动测试": 15.0,
    "反复换刀自动测试": 90.0,
    "虎钳自动测试": 12.0,
    "第四轴往返丢步检查": 20.0,
    "辅助设备自动测试": 30.0,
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
    "反复换刀自动测试": (
        CheckGroupSpec(
            "tool_numbers",
            tuple((n, f"T{n}") for n in range(0, 6)),
            (1,),
            "参与循环的刀号，含 T0 还刀；至少保留一把",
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
    "RFID读写测试": (
        ParamSpec("round_count", "轮", 1, 100, 1, "写入-读回轮数"),
        ParamSpec("reads_per_round", "读", 1, 20, 3, "每轮 $A 读取次数"),
    ),
    "主轴刀柄自动测试": (ParamSpec("cycles", "轮", 1, 200, 1, "紧松刀循环轮数"),),
    "探针自动测试": (ParamSpec("cycles", "轮", 1, 200, 1, "探针升降轮数"),),
    "进给倍率自动测试": (
        ParamSpec("distance_mm", "距离", 10, 200, 100, "沿 X 的移动距离，毫米"),
        ParamSpec("feed_mm_min", "F", 50, 3000, 300, "编程进给 mm/min，运动中再按实时倍率缩放"),
        ParamSpec("cycles", "次", 1, 50, 1, "来回次数。1 次 = 去程 + 回程，每程都测 10%～150%"),
    ),
    "刀库门自动测试": (ParamSpec("cycles", "轮", 1, 200, 1, "开关门轮数"),),
    "反复换刀自动测试": (ParamSpec("cycles", "次", 1, 20, 1, "换刀次数；多把刀按勾选顺序循环"),),
    "虎钳自动测试": (ParamSpec("cycles", "轮", 1, 50, 1, "夹紧/松开轮数"),),
    "第四轴往返丢步检查": (ParamSpec("rounds", "轮", 1, 20, 1, "A±5° 往返轮数"),),
    "辅助设备自动测试": (ParamSpec("cycles", "轮", 1, 100, 1, "辅助序列轮数"),),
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


# 套件页「详情」：实现方式和步骤。与控制器/Runner 保持一致。
ITEM_DETAILS: dict[str, str] = {
    "获取sn和小屏固件版本": """\
做什么
向小屏读取硬件版本和机器 SN，并显示在点检测试页顶部。

怎么实现
发送 REQUEST_SN_HWVERSION。小屏回 REPORT_SN_HWVERSION，里面有 boardHwVersion 和 sn。
这一项会暂停状态轮询，避免 ? 把回包抢走。点检测试顶部的「获取sn和小屏固件版本」按钮走同一条读取，不经过整套队列。

步骤
1. 发 REQUEST_SN_HWVERSION。
2. 等待 REPORT_SN_HWVERSION。
3. 取出小屏硬件版本和 SN，写到页面顶部和日志。

通过
硬件版本和 SN 都读到非空内容。缺任一字段，或没有这包回执，记为失败。
""",
    "RFID读写测试": """\
做什么
按页面勾选的刀号写入一套标准刀参，再用 $A 读回，逐项核对字段是否一致。刀号可多选。

怎么实现
套件把勾选刀号、轮数、每轮读取次数交给 RFIDWriteReadTestController。
写入不走运动队列：先发 $200=刀号选中刀位，再发 $|N刀号|T…| 这一行刀参。多把刀按刀号依次写。
读回单独发 $A。串口里的 toolData 分发给 on_rfid_result，按各刀位字段和写入值比对。

步骤
1. 为每把勾选的刀生成标准刀参（类型、涂层、直径、刃长等；使用时间按刀号区分）。
2. 每一轮依次写：对每把刀发 $200=刀号，短间隔后再发写入行。
3. 写完后连续发 $A，次数等于页面上的「读」。
4. 每次读回都和刚写入的各刀位字段比对。
5. 按页面「轮」重复。

通过
每一轮、每一次读回，勾选刀位都与写入一致。
""",
    "主轴刀柄自动测试": """\
做什么
反复紧刀、松刀，看拉刀状态位是否跟着到位。

怎么实现
按机床状态 MS 的拉刀位反向发令，再用 ? 轮询等到该位变成目标值。次数用页面「轮」。
紧刀是 M233（位变为 1），松刀是 M234（位变为 0）。

步骤
1. 读当前拉刀位，并先等到它稳定在 0 或 1。
2. 当前已是紧刀：先松再紧。否则先紧再松。
3. 每一侧都等到位后再发下一侧。
4. 重复到设定轮数。

通过
每一轮两侧都在超时内到位。
""",
    "主轴转速自动测试": """\
做什么
按所选场景转主轴，核对状态里的转速 |S:| 和模态 |M:|。

怎么实现
_SpindleSpeedRunner 调用主轴转速自动测。页面「场景」决定跑哪一段，「轮」是整段重复次数。
综合套件的顺序是：启停 1 轮 → 转速阶梯 → 实时倍率扫描。

步骤
启停循环：在转速范围内随机取一个转速，M03 保持后再 M05，核对 |M:3| 和 |S:≈指令|。
转速阶梯：按 1000 / 3000 / 6000 / 10000 依次 M03、保持、M05，核对 |S:| 和 |M:|。
综合套件：先做上面的启停和阶梯，再发实时倍率 0xD0～0xD7（50%～120%），每档后 XYZ 相对往返，最后 M05。

通过
设定轮次都跑完，且转速、模态校验没有失败。
""",
    "探针自动测试": """\
做什么
反复降下、升起探针，看探针状态位是否跟着到位。

怎么实现
按 MS 探针位反向发令，再用 ? 轮询等到位。次数用页面「轮」。
下移是 M122（位变为 1），上移是 M121（位变为 0）。

步骤
1. 读当前探针位。
2. 当前已降下就先升起再降下，否则先降下再升起。
3. 每一侧都等到位后再发下一侧。
4. 重复到设定轮数。

通过
每一轮两侧都在超时内到位。
""",
    "进给倍率自动测试": """\
做什么
沿 X 来回走，运动中把实时进给倍率从 10% 打到 150%，核对状态里的倍率 FR/FB 和实际进给 FS。

怎么实现
与外设主轴页同一套进给倍率自动测。1 次 = 去程 + 回程。
去程先读机械坐标 X 和 $130，哪边剩余行程够就往哪边走；回程走相反方向。
距离、进给和次数用页面上的「距离」「F」「次」。不含 0%（0% 会把进给停住）。停止时发缓停。

步骤
1. 确认机床空闲且没有报警，读出 X 和 $130。
2. 去程发 G53 直线移动。运动中依次发实时倍率 10% 到 150%，每档保持约 1 秒并核对 FR/FB 与 FS。
3. 这一程一段距离走不完就换向，把剩余档位测完。
4. 回程反向再测一遍 10% 到 150%。
5. 重复到设定次数。

通过
每个来回的去程和回程，各档倍率都核对通过。
""",
    "刀库门自动测试": """\
做什么
反复开关刀库门，看门状态位是否跟着到位。

怎么实现
按 MS 的刀库门位（TD）反向发令，再用 ? 轮询等到位。次数用页面「轮」。单侧等待上限 45 秒。
开门是 M117（TD=1），关门是 M118（TD=0）。

步骤
1. 读当前门位。
2. 当前已开就先关再开，否则先开再关。
3. 每一侧都等到位后再发下一侧。
4. 重复到设定轮数。

通过
每一轮两侧都在 45 秒内到位。
""",
    "反复换刀自动测试": """\
做什么
按勾选刀号依次换刀，等到状态里的刀号变成目标刀。T0 是还刀。

怎么实现
每次发 T{刀号}。回包里已经是目标刀号就立刻算到位，否则继续读状态，单次上限 120 秒。
「次」是换刀次数。勾了多把刀就按 T0→T5 的顺序循环。每次到位后再等 0.5 秒。

步骤
1. 取下一把勾选的刀，发 T 刀号。
2. 等到状态 |T:| 与目标一致。指令被拒绝，或过程中报警，这一项失败。
3. 重复到设定次数。

通过
每一次都在 120 秒内换成目标刀号。
""",
    "虎钳自动测试": """\
做什么
按虎钳状态位反向夹紧、松开。

怎么实现
看 MS.VCS（位 37）。夹紧是 M242（位变为 1），松开是 M241（位变为 0）。
只有当前位是 0 或 1 才闭环等到位。运动中、初始静止(6)，或者状态里还没有这个位时，按约 3 秒间隔开环发令，不再空等。

步骤
1. 读当前 VCS。
2. 已经夹紧就先松开再夹紧，否则先夹紧再松开。
3. 重复到设定轮数。

通过
设定轮次的两侧指令都完成。能读到 0/1 时，两侧都要到位。
""",
    "第四轴往返丢步检查": """\
做什么
让 A 轴按 5° 快速正转再反转，核对是否回到起点。

怎么实现
与外设第四轴页同一套往返丢步检查。步长固定 5°，进给 20000°/min，容差 0.05°。
页面「轮」默认 1。外设页上的老化默认是 1000 轮，点检不照搬，避免一条链跑太久。首次超差即停。

步骤
1. 读当前 MPos.A 作为起点。
2. 发 G91 G1 A5 F20000，等到位。
3. 再发 A-5，等到位，比较是否回到起点。
4. 按「轮」重复。

通过
每一轮回到起点的误差都不超过 0.05°。读不到 A，或超差，记为失败。
""",
    "辅助设备自动测试": """\
做什么
按固定顺序把风扇、吸盘和灯光各开一次、关一次。不测喷淋、吹渣和主轴喷气。

怎么实现
_StepListRunner 按步骤表逐条发送，每条之间间隔约 1.2 秒。页面「轮」是整表重复次数。

步骤
每一轮按这个顺序发令：
空气净化风扇开 M102 → 关 M103
真空吸盘开 M125 → 关 M126
照明灯开 M138 → 关 M139
状态灯红 M244 → 蓝 M245 → 绿 M246
主轴灯开 M247 → 关 M248
然后进入下一轮。

通过
设定轮次的步骤都发完且中途未停止。
""",
    "排渣螺杆自动测试": """\
做什么
按所选场景运转前、左、右三路排渣螺杆。

怎么实现
_StepListRunner 用场景工厂生成步骤表，再按表逐条发送。页面「场景」决定跑哪一段，「轮」是该段重复次数。默认是综合套件，只跑 1 轮。

步骤
基础启停：前、左、右依次开再关。
规范换向：每路正转开停，再反转开停（先停再切向）。
速度阶梯：每路正转后依次按 0%、50%、100% 开停。
三路并发：三路同时正转后依次开，再依次关。
实时通道：每路用实时单字节做正转开停、反转开停。
队列+实时对照：每路先走队列满速开停，再走实时开停。
压力循环：一轮里接连做规范换向、速度阶梯、三路并发。
综合套件：按基础启停 → 规范换向 → 速度阶梯 → 三路并发 → 实时 → 队列+实时 的顺序全部跑完，每段结束三路关停。

通过
所选场景的步骤都发完且中途未停止。
""",
    "主轴原理回归": """\
做什么
走一遍主轴的关键路径：紧刀、正转、倍率、反转、风扇，以及松刀后禁止转主轴。

怎么实现
原理回归统一由 _FnReportRunner 调用 run_spindle_principle_auto。每步发令后读状态或 MS 位记 PASS / FAIL / SKIP。

步骤
1. 发 $X 解锁。
2. 紧刀 M233，等到拉刀位 CM=1。
3. M03 到基准转速，核对 |M:3| 和 |S:≈指令|。
4. 队列倍率 M230（100%），再发实时 0xD3（80%），核对 |S:|。
5. M04 反转，核对 |M:4|，然后 M05 停转。
6. 风扇 M108.100 开、M110 关，核对 |SF:|。
7. 松刀 M234，等到 CM=0，再发 M03。这一步应出现 Alarm:23。随后 M05、$X，并恢复紧刀 M233。

通过
上述检查项通过。没有状态字段的单项记为跳过，不单独判失败。
""",
    "刀库原理回归": """\
做什么
确认刀库在线，并核对开门、关门是否反映到门状态位。循环耐久用「刀库门自动测试」，这一项只做一次门控。

怎么实现
_FnReportRunner 调用 run_magazine_principle。先读版本和 MS.TK 判断刀库是否在线，在线后再开关门并等 TD 位。

步骤
1. 发 $X 解锁，再发 $V 读版本。
2. 刀库版本在线，或 MS.TK=1，才继续。否则跳过门动作。
3. 发 M117，等到门位 TD=1。
4. 发 M118，等到门位 TD=0。
5. 再发 $T，能解析出参数则记一笔，状态行里看不到则跳过。

通过
在线时开门、关门都在时限内到位。刀库不在线时该项跳过门动作。
""",
    "5.3换刀过程互锁": """\
做什么
换刀还在进行时插入喷淋、松刀和主轴指令，确认流程不会卡死，结束后能回到空闲。

怎么实现
_FnReportRunner 调用 run_toolchange_interlock。目标刀号用页面上的 T（默认 T2）。换刀发出后，在机床变忙或稍等之后连续注入互锁指令，再等回到空闲并收尾。

步骤
1. 发 $X 解锁，再发 M233 紧刀。
2. 发 T{刀号} 开始换刀。
3. 换刀过程中依次注入：喷淋 M7、实时喷淋、松刀 M234、主轴 M03 S1000。
4. 等待机床回到空闲，上限约 180 秒。
5. 收尾依次发 M05、M9、M233、$X。

通过
互锁指令已注入，并且换刀后能回到空闲。
""",
    "对刀原理回归": """\
做什么
读出对刀参数，按 1 号刀换算，再抽样写回并读出来核对。

怎么实现
_FnReportRunner 调用 run_tool_setting_principle。这一项会暂停套件的状态轮询，避免 ? 和 $T 的长回包抢应答。

步骤
1. 发 $X 解锁。
2. 发 $T，解析 $210–$245。
3. 按 1 号刀做换算。
4. 抽一个参数写回，再读一次，核对该值。

通过
$T 能读到参数，写回再读的差值在允许范围内。
""",
    "第四轴原理回归": """\
做什么
第四轴在线时做回零和一小段往返；离线时确认 $HA 会报 Alarm:9。

怎么实现
_FnReportRunner 调用 run_fourth_axis_principle。在线看版本或 MS.FA。步进默认 5°，进给 2000，允许误差 0.5°。

步骤
在线：
1. 发 $X，再发 $V 确认在线。
2. 发 $HA 做 A 回零，等空闲，核对 A 接近 0。
3. 发 G91 G1 A5 F2000，核对位移约 +5°。
4. 再发 A-5，核对回到起点附近。
离线：
1. 发 $HA。
2. 观察到 Alarm:9 后发 $X 解除。

通过
在线时回零和往返位移都在 0.5° 内。离线时以 Alarm:9 为预期；没有稳定观察到则记为跳过。
""",
    "虎钳原理回归": """\
做什么
虎钳在线后做一次夹紧、松开，并试实时通道，最后停。

怎么实现
_FnReportRunner 调用 run_vise_principle。在线看虎钳版本或 MS.EV。夹紧/松开后等 MS.VCS；固件状态里还没有该位时，记为已发令。

步骤
1. 发 $X，再发 $V。
2. 不在线则跳过。
3. 发 M242 夹紧，等到 VCS=1。
4. 发 M241 松开，等到 VCS=0。
5. 再发实时夹紧 0xE5、实时松开 0xE4。
6. 发 M243 停止。

通过
在线且能读到 VCS 时，夹紧、松开都到位。没有 VCS 位时，该项记为已发令。
""",
    "辅助设备原理回归": """\
做什么
把照明和风扇各开一次再关上，对照对应的 MS 位。状态灯和主轴灯只确认指令发出。不测喷淋、吹渣和主轴喷气。

怎么实现
_FnReportRunner 调用 run_aux_principle。每一对开/关之后读 MS 位。没有该位时记为已发令。

步骤
1. 发 $X 解锁。
2. 照明：M138 开、M139 关，对照灯光位。
3. 净化风扇：M102 开、M103 关，对照风扇位。
4. 状态灯 M244、M246，主轴灯 M247、M248。这两类没有统一的 MS 位，只记录已发令。

通过
能读到 MS 位时，关闭后的位值正确。读不到位时记为已发令。
""",
    "排渣螺杆原理回归": """\
做什么
让前、左、右三路螺杆分别正转、反转，再做两路并发和三路并发，每段对照 MS。

怎么实现
_FnReportRunner 调用 run_chip_auger_principle。每段运行时间用页面上的秒数，最短 5 秒，默认 10 秒。运行中和关停后分别读对应螺杆的 MS 位。

步骤
1. 发 $X 解锁。
2. 每一路单独正转，跑满设定秒数，核对 MS 为运行；再关停，核对 MS 为 0。然后同样做反转。
3. 选两路同时正转、运行、关停，核对这两路的 MS。
4. 三路同时正转、运行、关停，核对三路 MS。

通过
能读到 MS 时，运行段和关停段的位值都正确。
""",
    "子模块通信丢包率": """\
做什么
多次读取 $PL，看各子模块丢包率是否为 0，以及几次采样之间是否稳定。

怎么实现
_FnReportRunner 调用 run_packet_loss_stability。这一项会暂停套件的状态轮询，避免 ? 和 $PL 抢应答。
页面「次」是采样次数（至少按 2 次执行），「秒」是两次采样的间隔。
单次采样失败会记下来并继续，成功次数够一半以上才做稳定性判定。

步骤
1. 发 $X 解锁。
2. 按间隔反复发 $PL，直到采满次数。
3. 对有通信计数的子模块，检查丢包率不超过上限（默认 0），并且各次采样的极差不超过波动上限。

通过
采样成功次数足够，且活跃子模块的丢包率和波动都在上限内。
""",
}


def item_detail(name: str) -> str:
    """套件项的实现说明；未登记时回退到 tooltip。"""
    text = ITEM_DETAILS.get(name, "").strip()
    if text:
        return text
    spec = SUITE_BY_NAME.get(name)
    if spec is not None and spec.tooltip:
        return spec.tooltip.strip()
    return ""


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
    for name in HEADER_ITEMS:
        if name not in SUITE_BY_NAME:
            raise KeyError(f"HEADER_ITEMS unknown item {name!r}")
        if SUITE_BY_NAME[name].category not in ("刀库", "外设"):
            raise KeyError(f"HEADER_ITEMS {name!r} 应计入点检分类")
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
        if not ITEM_DETAILS.get(name, "").strip():
            raise KeyError(f"ITEM_DETAILS missing {name!r}")
    extra_details = set(ITEM_DETAILS) - set(SUITE_ITEM_NAMES)
    if extra_details:
        raise KeyError(f"ITEM_DETAILS unknown item {sorted(extra_details)!r}")
