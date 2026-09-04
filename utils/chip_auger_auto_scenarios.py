"""排渣螺杆自动测试场景：生成可下发的步骤序列（队列 M 码 / 实时单字节）。

供外设测试→副控制器、一键自动化「排渣螺杆自动测试」共用。
步骤项为 (说明, 指令)，指令为 str（队列）或 bytes（实时 0x04 单字节）。
"""

from __future__ import annotations

from typing import Callable, Iterable, Sequence

Cmd = str | bytes
Step = tuple[str, Cmd]
SpeedFn = Callable[[int], str]  # m_on → "M128.100" 等


SCREW_DEFS: tuple[dict, ...] = (
    {
        "key": "front",
        "name": "前螺杆",
        "open": 128,
        "close": 129,
        "fwd": "M235",
        "rev": "M236",
        "rt_on": 0xBB,
        "rt_off": 0xBC,
        "rt_fwd": 0xDC,
        "rt_rev": 0xDD,
    },
    {
        "key": "left",
        "name": "左螺杆",
        "open": 130,
        "close": 131,
        "fwd": "M237",
        "rev": "M238",
        "rt_on": 0xBD,
        "rt_off": 0xBE,
        "rt_fwd": 0xDE,
        "rt_rev": 0xDF,
    },
    {
        "key": "right",
        "name": "右螺杆",
        "open": 132,
        "close": 133,
        "fwd": "M239",
        "rev": "M240",
        "rt_on": 0xBF,
        "rt_off": 0xA0,
        "rt_fwd": 0xE0,
        "rt_rev": 0xE3,
    },
)

# (id, 短标题, 说明)
SCENARIO_META: tuple[tuple[str, str, str], ...] = (
    (
        "basic_on_off",
        "基础启停",
        "前/左/右依次：开→关（速度取页面%）。",
    ),
    (
        "dir_switch_safe",
        "规范换向",
        "每路：正转→开→关→反转→开→关（先停再切向，防堵转）。",
    ),
    (
        "speed_steps",
        "速度阶梯",
        "每路正转后依次 0%/50%/100% 开→关，核对转速变化。",
    ),
    (
        "triple_concurrent",
        "三路并发",
        "三路同设正转后依次开，再依次关（组合负载）。",
    ),
    (
        "realtime",
        "实时通道",
        "每路实时：正转→开→关→反转→开→关（0x04 单字节，无速度参数、不取页面速度%）。",
    ),
    (
        "mixed_queue_rt",
        "队列+实时对照",
        "每路先队列正转开停（固定满速，不取页面速度%），再实时正转开停（单字节、无速度参数），核对效果一致。",
    ),
    (
        "stress_cycle",
        "压力循环",
        "规范换向 + 速度阶梯 + 三路并发，一轮内连续加压。",
    ),
    (
        "full_suite",
        "综合套件",
        "依次跑：基础启停→规范换向→速度阶梯→三路并发→实时→队列+实时；每段末三路关停。",
    ),
)

SCENARIO_IDS = tuple(s[0] for s in SCENARIO_META)
SCENARIO_TITLE = {s[0]: s[1] for s in SCENARIO_META}
SCENARIO_HINT = {s[0]: s[2] for s in SCENARIO_META}


def open_cmd(m_on: int, percent: float = 100.0) -> str:
    """生成队列开指令 Mxxx.000~100。"""
    p = max(0.0, min(100.0, float(percent)))
    milli = int(round(p / 100.0 * 100))
    return f"M{m_on}.{milli:03d}"


def default_speed_fn(percent: float = 100.0) -> SpeedFn:
    """固定速度百分比的开指令工厂。"""

    def _fn(m_on: int) -> str:
        """按固定百分比生成该路开指令。"""
        return open_cmd(m_on, percent)

    return _fn


def _filter_screws(keys: Sequence[str] | None) -> list[dict]:
    """按 key 筛选螺杆定义，空选则返回全部。"""
    if not keys:
        return list(SCREW_DEFS)
    want = {k.strip().lower() for k in keys}
    out = [s for s in SCREW_DEFS if s["key"] in want]
    return out or list(SCREW_DEFS)


def _close_all(screws: Iterable[dict], tag: str = "收尾关停") -> list[Step]:
    """生成所选螺杆的收尾关停步骤。"""
    return [(f"{tag}-{s['name']}关", f"M{s['close']}") for s in screws]


def _steps_basic_on_off(screws: list[dict], speed_fn: SpeedFn) -> list[Step]:
    """生成各路依次开→关的基础步骤。"""
    steps: list[Step] = []
    for s in screws:
        steps.append((f"{s['name']}开", speed_fn(s["open"])))
        steps.append((f"{s['name']}关", f"M{s['close']}"))
    return steps


def _steps_dir_switch_safe(screws: list[dict], speed_fn: SpeedFn) -> list[Step]:
    """生成先停再换向的正反转步骤。"""
    steps: list[Step] = []
    for s in screws:
        name = s["name"]
        steps.extend(
            [
                (f"{name}正转", s["fwd"]),
                (f"{name}开(正转)", speed_fn(s["open"])),
                (f"{name}关", f"M{s['close']}"),
                (f"{name}反转", s["rev"]),
                (f"{name}开(反转)", speed_fn(s["open"])),
                (f"{name}关", f"M{s['close']}"),
            ]
        )
    return steps


def _steps_speed_steps(screws: list[dict]) -> list[Step]:
    """生成 0/50/100% 速度阶梯开停步骤。"""
    steps: list[Step] = []
    for s in screws:
        name = s["name"]
        m_on, m_off = s["open"], s["close"]
        steps.append((f"{name}正转", s["fwd"]))
        for pct in (0, 50, 100):
            steps.append((f"{name}开({pct}%)", open_cmd(m_on, pct)))
            steps.append((f"{name}关", f"M{m_off}"))
    return steps


def _steps_triple_concurrent(screws: list[dict], speed_fn: SpeedFn) -> list[Step]:
    """三路并发：若勾选不足三路，则对已选螺杆做并发开停。"""
    steps: list[Step] = []
    for s in screws:
        steps.append((f"{s['name']}正转", s["fwd"]))
    for s in screws:
        steps.append((f"{s['name']}开(并发)", speed_fn(s["open"])))
    for s in screws:
        steps.append((f"{s['name']}关(并发)", f"M{s['close']}"))
    return steps


def _steps_realtime(screws: list[dict]) -> list[Step]:
    """生成实时单字节正反转开停步骤。"""
    steps: list[Step] = []
    for s in screws:
        name = s["name"]
        steps.extend(
            [
                (f"{name}实时正转", bytes([s["rt_fwd"]])),
                (f"{name}实时开", bytes([s["rt_on"]])),
                (f"{name}实时关", bytes([s["rt_off"]])),
                (f"{name}实时反转", bytes([s["rt_rev"]])),
                (f"{name}实时开", bytes([s["rt_on"]])),
                (f"{name}实时关", bytes([s["rt_off"]])),
            ]
        )
    return steps


def _steps_mixed_queue_rt(screws: list[dict]) -> list[Step]:
    """队列 vs 实时对照：实时无速度参数，队列开固定 100%、不套用页面速度%。"""
    steps: list[Step] = []
    for s in screws:
        name = s["name"]
        steps.extend(
            [
                (f"{name}队列正转", s["fwd"]),
                (f"{name}队列开", open_cmd(s["open"], 100.0)),
                (f"{name}队列关", f"M{s['close']}"),
                (f"{name}实时正转", bytes([s["rt_fwd"]])),
                (f"{name}实时开", bytes([s["rt_on"]])),
                (f"{name}实时关", bytes([s["rt_off"]])),
            ]
        )
    return steps


def build_chip_auger_steps(
    scenario_id: str,
    *,
    speed_fn: SpeedFn | None = None,
    screw_keys: Sequence[str] | None = None,
    append_close_all: bool = True,
) -> list[Step]:
    """按场景生成一步序列；未知场景回退为规范换向。"""
    sid = (scenario_id or "dir_switch_safe").strip()
    if sid not in SCENARIO_TITLE:
        sid = "dir_switch_safe"
    screws = _filter_screws(screw_keys)
    fn = speed_fn or default_speed_fn(100.0)

    if sid == "basic_on_off":
        steps = _steps_basic_on_off(screws, fn)
    elif sid == "dir_switch_safe":
        steps = _steps_dir_switch_safe(screws, fn)
    elif sid == "speed_steps":
        steps = _steps_speed_steps(screws)
    elif sid == "triple_concurrent":
        steps = _steps_triple_concurrent(screws, fn)
    elif sid == "realtime":
        steps = _steps_realtime(screws)
    elif sid == "mixed_queue_rt":
        steps = _steps_mixed_queue_rt(screws)
    elif sid == "stress_cycle":
        steps = []
        steps.extend(_steps_dir_switch_safe(screws, fn))
        steps.extend(_close_all(screws, "换向后关停"))
        steps.extend(_steps_speed_steps(screws))
        steps.extend(_close_all(screws, "速度后关停"))
        steps.extend(_steps_triple_concurrent(screws, fn))
    elif sid == "full_suite":
        parts = (
            ("基础启停", _steps_basic_on_off(screws, fn)),
            ("规范换向", _steps_dir_switch_safe(screws, fn)),
            ("速度阶梯", _steps_speed_steps(screws)),
            ("三路并发", _steps_triple_concurrent(screws, fn)),
            ("实时通道", _steps_realtime(screws)),
            ("队列+实时", _steps_mixed_queue_rt(screws)),
        )
        steps = []
        for title, part in parts:
            steps.append((f"── {title} ──", ""))  # 标记步，执行时跳过空指令
            steps.extend(part)
            steps.extend(_close_all(screws, f"{title}收尾"))
        # full_suite 已自带收尾
        append_close_all = False
    else:
        steps = _steps_dir_switch_safe(screws, fn)

    if append_close_all:
        steps.extend(_close_all(screws))
    return steps


def format_cmd_for_log(cmd: Cmd) -> str:
    """日志用指令文本。"""
    if isinstance(cmd, (bytes, bytearray)):
        return " ".join(f"0x{b:02X}" for b in cmd)
    return str(cmd) if cmd else "(标记)"
