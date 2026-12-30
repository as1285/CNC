# -*- coding: utf-8 -*-
"""自动化套件的注册表：每个测试项一条 ``SuiteItemSpec``，外加场景预设（纯数据，无 Qt）。

新增一项要做三件事：
1. 在 ``SUITE_ITEMS`` 里加一条。分组、参数、预估、超时都写在这一条里，不用再改别的表。
2. 在 ``utils/suite_item_details.py`` 写实现说明。
3. 在 ``ui/modules/suite/wiring.py`` 登记它由哪个控制器 / Runner 执行。

``SUITE_ITEMS`` 的先后就是执行顺序，也是列表里的显示顺序。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from utils.suite_item_details import ITEM_DETAILS

# 页面分类：点检测试页放外设，专项测试 → 回归页放原理回归
CATEGORY_SPOT = "外设"
CATEGORY_REGRESSION = "回归"

# 列表分组
GROUP_COMM = "识别与通信"
GROUP_SPINDLE = "主轴"
GROUP_FEED = "探针与进给"
GROUP_MAGAZINE = "刀库与换刀"
GROUP_FIXTURE = "夹具与第四轴"
GROUP_AUX = "辅助与排渣"

SCREEN_SN_ITEM_NAME = "获取sn和小屏固件版本"
RFID_ITEM_NAME = "RFID读写测试"


@dataclass(frozen=True)
class ParamSpec:
    """整数参数。``brief`` 是列表「参数」列里的写法。"""

    key: str
    label: str
    minimum: int
    maximum: int
    default: int
    tooltip: str = ""
    unit: str = ""
    brief: str = "{}"

    def normalize(self, raw) -> int | None:
        """收成范围内的整数；不是整数或越界返回 None。"""
        try:
            num = int(raw)
        except (TypeError, ValueError):
            return None
        return num if self.minimum <= num <= self.maximum else None

    def describe(self, value) -> str:
        """列表里的参数短文本。"""
        return self.brief.format(value)


@dataclass(frozen=True)
class ChoiceSpec:
    """单选参数，options 为 (值, 显示名)。"""

    key: str
    label: str
    options: tuple[tuple[str, str], ...]
    default: str
    tooltip: str = ""

    def normalize(self, raw) -> str | None:
        """只接受候选值。"""
        text = str(raw)
        return text if text in dict(self.options) else None

    def describe(self, value) -> str:
        """列表里的参数短文本。"""
        return dict(self.options).get(value, str(value))


@dataclass(frozen=True)
class CheckGroupSpec:
    """多选参数，options 为 (值, 显示名)。至少要选一个。"""

    key: str
    label: str
    options: tuple[tuple[int, str], ...]
    default: tuple[int, ...]
    tooltip: str = ""

    def normalize(self, raw) -> list[int] | None:
        """接受列表或逗号分隔文本，按选项顺序去重；没有合法值返回 None。"""
        if isinstance(raw, (list, tuple, set, frozenset)):
            parts = list(raw)
        else:
            parts = str(raw).replace(";", ",").split(",")
        picked: set[int] = set()
        for part in parts:
            try:
                picked.add(int(str(part).strip()))
            except ValueError:
                continue
        return [value for value, _title in self.options if value in picked] or None

    def describe(self, value) -> str:
        """列表里的参数短文本。"""
        titles = dict(self.options)
        return "、".join(titles.get(v, str(v)) for v in value)


@dataclass(frozen=True)
class SuiteItemSpec:
    """一个测试项的全部信息。"""

    name: str
    category: str
    group: str
    # 默认参数下的预估耗时与卡死上限（秒）
    est_sec: float
    timeout_sec: float
    start_kw: dict = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    tooltip: str = ""
    checks: tuple[CheckGroupSpec, ...] = ()
    choices: tuple[ChoiceSpec, ...] = ()
    params: tuple[ParamSpec, ...] = ()
    # 工作量相对默认参数的倍数；轮数调大后预估和超时一起放大
    scale: Callable[[dict], float] | None = None
    # 用同步 send 读长回包，运行时要停掉 100ms 的 ? 轮询，否则会抢应答
    pause_poll: bool = False
    # 要从串口 RX 分发拿数据（toolData）
    needs_rx: bool = False

    @property
    def fields(self) -> tuple:
        """全部可调参数，按界面显示顺序。"""
        return (*self.checks, *self.choices, *self.params)

    @property
    def detail(self) -> str:
        """实现说明。"""
        return ITEM_DETAILS.get(self.name, "").strip() or self.tooltip.strip()


def _times(key: str) -> Callable[[dict], float]:
    """耗时与某个次数参数成正比（默认 1 次）。"""
    return lambda kw: float(kw.get(key, 1))


def _spindle_speed_choices() -> tuple[tuple[str, str], ...]:
    """主轴转速自动测的场景。"""
    from utils.spindle_speed_auto import SCENARIO_META

    return tuple((sid, title) for sid, title, _h in SCENARIO_META)


def _chip_auger_choices() -> tuple[tuple[str, str], ...]:
    """排渣螺杆自动测的场景。"""
    from utils.chip_auger_auto_scenarios import SCENARIO_META

    return tuple((sid, title) for sid, title, _h in SCENARIO_META)


def _rounds(key: str, maximum: int, tooltip: str) -> ParamSpec:
    """轮数参数，默认 1。"""
    return ParamSpec(key, "轮数", 1, maximum, 1, tooltip, unit="轮", brief="{}轮")


SUITE_ITEMS: tuple[SuiteItemSpec, ...] = (
    # —— 点检 ——
    SuiteItemSpec(
        SCREEN_SN_ITEM_NAME,
        CATEGORY_SPOT,
        GROUP_COMM,
        est_sec=8,
        timeout_sec=30,
        tags=("peripheral", "sn", "screen"),
        tooltip="发 REQUEST_SN_HWVERSION，读回小屏硬件版本和 SN",
        pause_poll=True,
    ),
    SuiteItemSpec(
        RFID_ITEM_NAME,
        CATEGORY_SPOT,
        GROUP_COMM,
        est_sec=40,
        timeout_sec=600,
        start_kw={"tool_numbers": [1], "round_count": 1, "reads_per_round": 3},
        tags=("magazine", "rfid"),
        tooltip="勾选刀号后按刀写入标准刀参，再 $A 读回比对（可多选，与生产/外设页同款）",
        checks=(
            CheckGroupSpec(
                "tool_numbers",
                "刀号",
                tuple((n, f"T{n}") for n in range(1, 6)),
                (1,),
                "参与写入读回的刀号，可多选；至少保留一把",
            ),
        ),
        params=(
            _rounds("round_count", 100, "写入-读回轮数"),
            ParamSpec(
                "reads_per_round", "每轮读取", 1, 20, 3, "每轮 $A 读取次数",
                unit="次", brief="读{}次",
            ),
        ),
        scale=lambda kw: (
            len(kw.get("tool_numbers", [1]))
            * kw.get("round_count", 1)
            * max(1.0, kw.get("reads_per_round", 3) / 3.0)
        ),
        needs_rx=True,
    ),
    SuiteItemSpec(
        "主轴刀柄自动测试",
        CATEGORY_SPOT,
        GROUP_SPINDLE,
        est_sec=15,
        timeout_sec=300,
        start_kw={"cycles": 1},
        tags=("peripheral",),
        tooltip="按 MS.CM 位反向松刀 / 紧刀并计时",
        params=(_rounds("cycles", 200, "紧松刀循环轮数"),),
        scale=_times("cycles"),
    ),
    SuiteItemSpec(
        "主轴转速自动测试",
        CATEGORY_SPOT,
        GROUP_SPINDLE,
        est_sec=180,
        timeout_sec=900,
        start_kw={"scenario": "full_suite", "rounds": 1},
        tags=("peripheral", "spindle"),
        tooltip="外设主轴页同款：可选启停、转速阶梯或综合套件",
        choices=(
            ChoiceSpec(
                "scenario", "场景", _spindle_speed_choices(), "full_suite",
                "对齐外设主轴页的转速场景选择",
            ),
        ),
        params=(_rounds("rounds", 100, "场景重复轮数"),),
        scale=_times("rounds"),
    ),
    SuiteItemSpec(
        "探针自动测试",
        CATEGORY_SPOT,
        GROUP_FEED,
        est_sec=15,
        timeout_sec=300,
        start_kw={"cycles": 1},
        tags=("peripheral",),
        tooltip="按 MS 位反向升降探针并计时",
        params=(_rounds("cycles", 200, "探针升降轮数"),),
        scale=_times("cycles"),
    ),
    SuiteItemSpec(
        "进给倍率自动测试",
        CATEGORY_SPOT,
        GROUP_FEED,
        est_sec=120,
        timeout_sec=3600,
        start_kw={"distance_mm": 100, "feed_mm_min": 300, "cycles": 1},
        tags=("peripheral", "feed"),
        tooltip="外设主轴页同款：沿 X 来回，每程把实时进给倍率从 10% 打到 150%",
        params=(
            ParamSpec(
                "distance_mm", "距离", 10, 200, 100, "沿 X 的移动距离",
                unit="mm", brief="{}mm",
            ),
            ParamSpec(
                "feed_mm_min", "进给 F", 50, 3000, 300,
                "编程进给，运动中再按实时倍率缩放", unit="mm/min", brief="F{}",
            ),
            ParamSpec(
                "cycles", "来回", 1, 50, 1,
                "1 次 = 去程 + 回程，每程都测 10%～150%", unit="次", brief="{}次",
            ),
        ),
        scale=lambda kw: (
            kw.get("cycles", 1)
            * kw.get("distance_mm", 100) / 100.0
            * 300.0 / max(1, kw.get("feed_mm_min", 300))
        ),
    ),
    SuiteItemSpec(
        "刀库门自动测试",
        CATEGORY_SPOT,
        GROUP_MAGAZINE,
        est_sec=15,
        timeout_sec=300,
        start_kw={"cycles": 1},
        tags=("peripheral", "door"),
        tooltip="外设页同款：按 MS.TD 位反向开关门并计时",
        params=(_rounds("cycles", 200, "开关门轮数"),),
        scale=_times("cycles"),
    ),
    SuiteItemSpec(
        "反复换刀自动测试",
        CATEGORY_SPOT,
        GROUP_MAGAZINE,
        est_sec=90,
        timeout_sec=600,
        start_kw={"tool_numbers": [1], "cycles": 1, "interval_ms": 500},
        tags=("peripheral", "magazine", "toolchange"),
        tooltip="按勾选刀号发 T 指令，等到状态刀号一致；含 T0 还刀",
        checks=(
            CheckGroupSpec(
                "tool_numbers",
                "刀号",
                tuple((n, f"T{n}") for n in range(0, 6)),
                (1,),
                "参与循环的刀号，含 T0 还刀；至少保留一把",
            ),
        ),
        params=(
            ParamSpec(
                "cycles", "换刀", 1, 20, 1, "换刀总次数；多把刀按勾选顺序循环",
                unit="次", brief="{}次",
            ),
        ),
        scale=_times("cycles"),
    ),
    SuiteItemSpec(
        "虎钳自动测试",
        CATEGORY_SPOT,
        GROUP_FIXTURE,
        est_sec=12,
        timeout_sec=180,
        start_kw={"cycles": 1},
        tags=("peripheral", "vise"),
        tooltip="按 MS.VCS 反向夹紧/松开；只有 0/1 等到位，其余按间隔开环发令",
        params=(_rounds("cycles", 50, "夹紧/松开轮数"),),
        scale=_times("cycles"),
    ),
    SuiteItemSpec(
        "第四轴往返丢步检查",
        CATEGORY_SPOT,
        GROUP_FIXTURE,
        est_sec=20,
        timeout_sec=300,
        start_kw={"rounds": 1},
        tags=("peripheral", "aaxis"),
        tooltip="A 轴 ±5° 快速往返并核对 MPos.A；点检默认 1 轮，不是外设页的 1000 轮老化",
        params=(_rounds("rounds", 20, "A±5° 往返轮数"),),
        scale=_times("rounds"),
    ),
    SuiteItemSpec(
        "辅助设备自动测试",
        CATEGORY_SPOT,
        GROUP_AUX,
        est_sec=30,
        timeout_sec=300,
        start_kw={"cycles": 1},
        tags=("peripheral",),
        tooltip="风扇、真空吸盘、照明、状态灯、主轴灯逐个开关；不含喷淋、吹渣",
        params=(_rounds("cycles", 100, "辅助序列轮数"),),
        scale=_times("cycles"),
    ),
    SuiteItemSpec(
        "排渣螺杆自动测试",
        CATEGORY_SPOT,
        GROUP_AUX,
        est_sec=150,
        timeout_sec=900,
        start_kw={"cycles": 1, "scenario": "full_suite"},
        tags=("peripheral", "chip"),
        tooltip="外设副控页同款：可选基础启停/规范换向/速度阶梯/并发/实时/压力/综合",
        choices=(
            ChoiceSpec(
                "scenario", "场景", _chip_auger_choices(), "full_suite",
                "对齐外设副控页的排渣场景选择",
            ),
        ),
        params=(_rounds("cycles", 50, "场景重复轮数"),),
        scale=_times("cycles"),
    ),
    # —— 回归：原理回归 + 5.3 换刀分支相关路径 ——
    SuiteItemSpec(
        "主轴原理回归",
        CATEGORY_REGRESSION,
        GROUP_SPINDLE,
        est_sec=90,
        timeout_sec=600,
        tags=("regression", "principle", "spindle", "branch53"),
        tooltip="紧刀→M03 |S|/|M|→倍率→风扇→松刀门控 Alarm:23（含原独立 Alarm23 项）",
    ),
    SuiteItemSpec(
        "刀库原理回归",
        CATEGORY_REGRESSION,
        GROUP_MAGAZINE,
        est_sec=25,
        timeout_sec=300,
        tags=("regression", "magazine", "principle"),
        tooltip="$V/TK → M117/M118 验 MS.TD（门控语义；循环耐久用「刀库门自动测试」）",
    ),
    SuiteItemSpec(
        "5.3换刀过程互锁",
        CATEGORY_REGRESSION,
        GROUP_MAGAZINE,
        est_sec=120,
        timeout_sec=600,
        start_kw={"tool_no": 2},
        tags=("regression", "magazine", "interlock", "branch53"),
        tooltip="换刀过程中注入喷淋/松刀/主轴，验证不卡死可收尾（对照 5.3 换刀分支）",
        params=(
            ParamSpec("tool_no", "目标刀号", 1, 5, 2, "换刀目标刀号", brief="T{}"),
        ),
    ),
    SuiteItemSpec(
        "对刀原理回归",
        CATEGORY_REGRESSION,
        GROUP_MAGAZINE,
        est_sec=25,
        timeout_sec=300,
        tags=("regression", "tool_setting", "principle"),
        tooltip="$T 解析 → 按 1 号刀换算 → 抽样写回校验",
        pause_poll=True,
    ),
    SuiteItemSpec(
        "第四轴原理回归",
        CATEGORY_REGRESSION,
        GROUP_FIXTURE,
        est_sec=40,
        timeout_sec=300,
        tags=("regression", "aaxis", "principle"),
        tooltip="$HA + A±；离线测 Alarm:9",
    ),
    SuiteItemSpec(
        "虎钳原理回归",
        CATEGORY_REGRESSION,
        GROUP_FIXTURE,
        est_sec=30,
        timeout_sec=300,
        tags=("regression", "vise", "principle"),
        tooltip="EV/$V → M242/M241 → M243",
    ),
    SuiteItemSpec(
        "辅助设备原理回归",
        CATEGORY_REGRESSION,
        GROUP_AUX,
        est_sec=30,
        timeout_sec=300,
        tags=("regression", "aux", "principle"),
        tooltip="照明/风扇对照 MS；不含喷淋、吹渣、主轴喷气",
    ),
    SuiteItemSpec(
        "排渣螺杆原理回归",
        CATEGORY_REGRESSION,
        GROUP_AUX,
        est_sec=150,
        timeout_sec=600,
        start_kw={"run_sec": 10},
        tags=("regression", "chip", "principle"),
        tooltip="三路螺杆单路正/反转、两路并发、三路并发，每段对照 MS",
        params=(
            ParamSpec(
                "run_sec", "每段时长", 5, 60, 10, "每段正/反转或并发运行时长",
                unit="秒", brief="每段{}秒",
            ),
        ),
        scale=lambda kw: kw.get("run_sec", 10) / 10.0,
    ),
    SuiteItemSpec(
        "子模块通信丢包率",
        CATEGORY_REGRESSION,
        GROUP_COMM,
        est_sec=35,
        timeout_sec=120,
        start_kw={"sample_count": 5, "interval_sec": 2},
        tags=("regression", "comm", "packet_loss"),
        tooltip="$PL 多次采样：检查各子模块丢包率与波动稳定性",
        params=(
            ParamSpec(
                "sample_count", "采样", 2, 20, 5, "$PL 采样次数",
                unit="次", brief="采样{}次",
            ),
            ParamSpec(
                "interval_sec", "间隔", 1, 30, 2, "两次采样的间隔",
                unit="秒", brief="隔{}秒",
            ),
        ),
        # 单次采样约 5 秒应答 + 间隔
        scale=lambda kw: (
            kw.get("sample_count", 5) * (5 + kw.get("interval_sec", 2)) / 35.0
        ),
        pause_poll=True,
    ),
)

SUITE_ITEM_NAMES: tuple[str, ...] = tuple(s.name for s in SUITE_ITEMS)
SUITE_BY_NAME: dict[str, SuiteItemSpec] = {s.name: s for s in SUITE_ITEMS}


def items_in(categories: Iterable[str] | None = None) -> tuple[SuiteItemSpec, ...]:
    """指定分类下的测试项，按执行顺序；不传则返回全部。"""
    if categories is None:
        return SUITE_ITEMS
    wanted = set(categories)
    return tuple(s for s in SUITE_ITEMS if s.category in wanted)


VERSION_CHECK_NAME = "新版本点检"
VERSION_CHECK_ITEMS: tuple[str, ...] = tuple(s.name for s in items_in((CATEGORY_SPOT,)))
REGRESSION_ITEMS: tuple[str, ...] = tuple(
    s.name for s in items_in((CATEGORY_REGRESSION,))
)

# 场景预设。一个预设只放同一页的项，选了就能整套跑。
PRESETS: dict[str, tuple[str, ...]] = {
    # 点检测试页
    VERSION_CHECK_NAME: VERSION_CHECK_ITEMS,
    "外设冒烟": (
        "主轴刀柄自动测试",
        "探针自动测试",
        "刀库门自动测试",
        "辅助设备自动测试",
    ),
    "刀库全套": (
        RFID_ITEM_NAME,
        "刀库门自动测试",
        "反复换刀自动测试",
    ),
    # 回归页
    "固件原理回归": REGRESSION_ITEMS,
    # 对照 5.3 换刀分支：原理语义 + 分支专属路径，不含对刀抽样和丢包统计
    "5.3换刀分支回归": (
        "主轴原理回归",
        "刀库原理回归",
        "5.3换刀过程互锁",
        "第四轴原理回归",
        "虎钳原理回归",
        "辅助设备原理回归",
        "排渣螺杆原理回归",
    ),
}


def item_scale(name: str, kw: dict | None = None) -> float:
    """该项在给定参数下的工作量倍数；没有 scale 或没给参数时为 1。"""
    spec = SUITE_BY_NAME[name]
    if kw is None or spec.scale is None:
        return 1.0
    return max(0.0, float(spec.scale(kw)))


def item_est_sec(name: str, kw: dict | None = None) -> float:
    """预估耗时（秒），随参数放大或缩小。"""
    return float(SUITE_BY_NAME[name].est_sec) * item_scale(name, kw)


def item_timeout_sec(name: str, kw: dict | None = None) -> float:
    """卡死上限（秒）。参数调大时跟着放宽，调小时不收紧。"""
    return float(SUITE_BY_NAME[name].timeout_sec) * max(1.0, item_scale(name, kw))


def estimate_total_sec(names: Iterable[str], *, rounds: int = 1) -> float:
    """按默认参数预估整轮总耗时（秒）。"""
    return sum(item_est_sec(n) for n in names) * max(1, int(rounds))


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


def default_run_order(names: Iterable[str]) -> list[str]:
    """按注册表顺序排列已选项。"""
    selected = set(names)
    return [n for n in SUITE_ITEM_NAMES if n in selected]


def _validate_item(spec: SuiteItemSpec) -> None:
    """单项自洽：参数默认值合法、与 start_kw 一致，超时宽于预估，有说明。"""
    name = spec.name
    if spec.timeout_sec <= spec.est_sec:
        raise ValueError(f"{name} 超时 {spec.timeout_sec} 未宽于预估 {spec.est_sec}")
    if not ITEM_DETAILS.get(name, "").strip():
        raise KeyError(f"suite_item_details 缺少 {name!r}")
    for fs in spec.fields:
        default = list(fs.default) if isinstance(fs, CheckGroupSpec) else fs.default
        if fs.normalize(default) != default:
            raise ValueError(f"{name} 参数 {fs.key} 默认值不合法")
        if spec.start_kw.get(fs.key) != default:
            raise ValueError(f"{name} 参数 {fs.key} 与 start_kw 不一致")
    if spec.scale is not None and abs(spec.scale(spec.start_kw) - 1.0) > 1e-9:
        raise ValueError(f"{name} 默认参数下的工作量倍数应为 1")


def validate_registry() -> None:
    """启动/自测用：项、分组、预设、说明互相对得上，否则抛错。"""
    if len(SUITE_BY_NAME) != len(SUITE_ITEMS):
        raise ValueError("测试项重名")
    for spec in SUITE_ITEMS:
        _validate_item(spec)
    extra = set(ITEM_DETAILS) - set(SUITE_BY_NAME)
    if extra:
        raise KeyError(f"suite_item_details 有未注册的项 {sorted(extra)!r}")
    # 同页同组的项必须连续，这样列表从上到下就是执行顺序
    for category in {s.category for s in SUITE_ITEMS}:
        seen: list[str] = []
        for spec in items_in((category,)):
            if spec.group in seen[:-1]:
                raise ValueError(f"{category} 的分组 {spec.group!r} 不连续")
            if not seen or seen[-1] != spec.group:
                seen.append(spec.group)
    for preset, names in PRESETS.items():
        unknown = [n for n in names if n not in SUITE_BY_NAME]
        if unknown:
            raise KeyError(f"预设 {preset!r} 含未注册项 {unknown!r}")
        if len({SUITE_BY_NAME[n].category for n in names}) != 1:
            raise ValueError(f"预设 {preset!r} 跨了页面")
