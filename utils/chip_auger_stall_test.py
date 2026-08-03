"""排渣螺杆堵转保护：规格参数、模拟恢复序列、实机观察判定。

固件逻辑（小屏侧）：
  速度降至堵转阈值 → 停止 → 反转 3s → 再正转；
  在检测周期内最多重复 3 次；若仍触发正转低速阈值则停机判定堵转，
  否则恢复正常排屑。

规格：
  左/右：正常 600Hz，堵转阈值 500Hz，检测周期 20s
  前：正常 1300Hz，堵转阈值 1000Hz，检测周期 35s
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable, Sequence

from utils.chip_auger_auto_scenarios import SCREW_DEFS, SpeedFn, default_speed_fn, open_cmd

# MS 开关：0 关 / 1 正转 / 2 反转；电机状态：0 正常 / 1 异常
SW_OFF, SW_FWD, SW_REV = 0, 1, 2
ST_OK, ST_FAULT = 0, 1

REVERSE_HOLD_SEC = 3.0
MAX_RECOVER_TRIES = 3

STALL_SPECS: dict[str, dict] = {
    "front": {
        "key": "front",
        "name": "前螺杆",
        "normal_hz": 1300,
        "stall_hz": 1000,
        "window_sec": 35.0,
        "sw_field": "FSW",
        "st_field": "FSS",
    },
    "left": {
        "key": "left",
        "name": "左螺杆",
        "normal_hz": 600,
        "stall_hz": 500,
        "window_sec": 20.0,
        "sw_field": "LSW",
        "st_field": "LSS",
    },
    "right": {
        "key": "right",
        "name": "右螺杆",
        "normal_hz": 600,
        "stall_hz": 500,
        "window_sec": 20.0,
        "sw_field": "RSW",
        "st_field": "RSS",
    },
}

STALL_MODE_META: tuple[tuple[str, str, str], ...] = (
    (
        "simulate_recover",
        "模拟恢复序列",
        "主动下发：停→反转3s→正转，循环3次后停机；核对指令时序与开关状态（不依赖实机堵转）。",
    ),
    (
        "observe_protect",
        "实机观察保护",
        "正转运行后请人为制造堵转；在检测周期内统计固件自动「反转恢复」次数并判定停机/恢复。",
    ),
)

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]  # wait(sec) → True if stop requested
QueryMsFn = Callable[[], dict[str, int] | None]


def stall_spec_summary() -> str:
    """一行规格摘要，供 UI 提示。"""
    return (
        "左/右：正常600Hz / 堵转阈值500Hz / 检测周期20s；"
        "前：正常1300Hz / 堵转阈值1000Hz / 检测周期35s；"
        f"恢复：停止→反转{REVERSE_HOLD_SEC:g}s→正转，周期内最多{MAX_RECOVER_TRIES}次。"
    )


def _screw_by_key(key: str) -> dict:
    for s in SCREW_DEFS:
        if s["key"] == key:
            return s
    raise KeyError(key)


def parse_ms_fields_from_status(text: str) -> dict[str, int] | None:
    """从 ``?`` 回包中解析 MS 数字位串，返回字段名→整数值。"""
    if not text:
        return None
    m = re.search(r"<[^>]*MS:([0-9]+)", text)
    if not m:
        m = re.search(r"MS:([0-9]+)", text)
    if not m:
        return None
    compact = m.group(1)
    # 与 machine_status_parse._MS_FIELDS 顺序一致（取前螺杆相关段即可用全表）
    from core.machine_status_parse import _MS_FIELDS

    out: dict[str, int] = {}
    for j, field in enumerate(_MS_FIELDS):
        if j >= len(compact):
            break
        try:
            out[field] = int(compact[j])
        except ValueError:
            continue
    return out


@dataclass
class StallScrewResult:
    """单路螺杆堵转测试结果。"""

    key: str
    name: str
    mode: str
    recover_count: int = 0
    verdict: str = "NG"  # PASS_STALL / PASS_RECOVERED / PASS_SIM / NG / STOPPED
    detail: str = ""
    sw_final: int | None = None
    st_final: int | None = None


@dataclass
class StallTestReport:
    """整次堵转自动测试报告。"""

    mode: str
    results: list[StallScrewResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.results) and all(
            r.verdict.startswith("PASS") for r in self.results
        )

    def summary(self) -> str:
        parts = [f"{r.name}:{r.verdict}" for r in self.results]
        return ("OK" if self.ok else "NG") + " | " + ", ".join(parts)


def _send_and_log(send: SendFn, log: LogFn, label: str, cmd: str | bytes) -> None:
    if isinstance(cmd, (bytes, bytearray)):
        txt = " ".join(f"0x{b:02X}" for b in cmd)
    else:
        txt = str(cmd)
    log(f"  {label}: {txt}")
    send(cmd)


def _wait_or_stop(stop_wait: StopWaitFn, sec: float) -> bool:
    """等待 sec；若请求停止返回 True。"""
    return bool(stop_wait(max(0.0, sec)))


def run_simulate_recover(
    screw_keys: Sequence[str],
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_ms: QueryMsFn | None = None,
    speed_fn: SpeedFn | None = None,
    settle_sec: float = 0.8,
) -> StallTestReport:
    """模拟固件堵转恢复序列：停→反转3s→正转 ×3 →停机。"""
    fn = speed_fn or default_speed_fn(100.0)
    report = StallTestReport(mode="simulate_recover")
    keys = list(screw_keys) or ["front", "left", "right"]

    for key in keys:
        if key not in STALL_SPECS:
            continue
        spec = STALL_SPECS[key]
        screw = _screw_by_key(key)
        name = spec["name"]
        log(
            f"[{name}] 模拟恢复序列开始 "
            f"(正常{spec['normal_hz']}Hz / 阈值{spec['stall_hz']}Hz / "
            f"窗{spec['window_sec']:g}s)"
        )
        result = StallScrewResult(key=key, name=name, mode="simulate_recover")

        _send_and_log(send, log, f"{name}正转", screw["fwd"])
        if _wait_or_stop(stop_wait, 0.15):
            result.verdict = "STOPPED"
            report.results.append(result)
            return report
        _send_and_log(send, log, f"{name}开", fn(screw["open"]))
        if _wait_or_stop(stop_wait, settle_sec):
            result.verdict = "STOPPED"
            report.results.append(result)
            return report

        for attempt in range(1, MAX_RECOVER_TRIES + 1):
            log(f"[{name}] 第 {attempt}/{MAX_RECOVER_TRIES} 次恢复：停止→反转{REVERSE_HOLD_SEC:g}s→正转")
            _send_and_log(send, log, f"{name}关", f"M{screw['close']}")
            if _wait_or_stop(stop_wait, 0.2):
                result.verdict = "STOPPED"
                report.results.append(result)
                return report
            _send_and_log(send, log, f"{name}反转", screw["rev"])
            if _wait_or_stop(stop_wait, 0.15):
                result.verdict = "STOPPED"
                report.results.append(result)
                return report
            _send_and_log(send, log, f"{name}开(反转)", fn(screw["open"]))
            if _wait_or_stop(stop_wait, REVERSE_HOLD_SEC):
                result.verdict = "STOPPED"
                report.results.append(result)
                return report
            _send_and_log(send, log, f"{name}关", f"M{screw['close']}")
            if _wait_or_stop(stop_wait, 0.2):
                result.verdict = "STOPPED"
                report.results.append(result)
                return report
            _send_and_log(send, log, f"{name}正转", screw["fwd"])
            if _wait_or_stop(stop_wait, 0.15):
                result.verdict = "STOPPED"
                report.results.append(result)
                return report
            _send_and_log(send, log, f"{name}开(正转)", fn(screw["open"]))
            if _wait_or_stop(stop_wait, settle_sec):
                result.verdict = "STOPPED"
                report.results.append(result)
                return report
            result.recover_count = attempt

        log(f"[{name}] 3 次恢复后仍按堵转停机：关停")
        _send_and_log(send, log, f"{name}关(堵转停机)", f"M{screw['close']}")
        if _wait_or_stop(stop_wait, settle_sec):
            result.verdict = "STOPPED"
            report.results.append(result)
            return report

        if query_ms:
            ms = query_ms()
            if ms:
                result.sw_final = ms.get(spec["sw_field"])
                result.st_final = ms.get(spec["st_field"])

        if result.sw_final is None or result.sw_final == SW_OFF:
            result.verdict = "PASS_SIM"
            result.detail = (
                f"完成{MAX_RECOVER_TRIES}次恢复序列并停机；"
                f"开关={result.sw_final} 电机={result.st_final}"
            )
        else:
            result.verdict = "NG"
            result.detail = f"期望停机(关)，实际开关={result.sw_final}"
        log(f"[{name}] 结果 {result.verdict}: {result.detail}")
        report.results.append(result)

    return report


def run_observe_protect(
    screw_keys: Sequence[str],
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_ms: QueryMsFn,
    speed_fn: SpeedFn | None = None,
    poll_sec: float = 0.35,
    min_rev_sec: float = 2.0,
) -> StallTestReport:
    """实机观察：正转运行，统计检测窗内固件自动反转恢复次数并判定。"""
    fn = speed_fn or default_speed_fn(100.0)
    report = StallTestReport(mode="observe_protect")
    keys = list(screw_keys) or ["front", "left", "right"]

    for key in keys:
        if key not in STALL_SPECS:
            continue
        spec = STALL_SPECS[key]
        screw = _screw_by_key(key)
        name = spec["name"]
        window = float(spec["window_sec"])
        sw_f, st_f = spec["sw_field"], spec["st_field"]
        log(
            f"[{name}] 实机观察开始：请在 {window:g}s 内制造堵转 "
            f"(正常{spec['normal_hz']}Hz / 阈值{spec['stall_hz']}Hz)"
        )
        result = StallScrewResult(key=key, name=name, mode="observe_protect")

        _send_and_log(send, log, f"{name}正转", screw["fwd"])
        if _wait_or_stop(stop_wait, 0.15):
            result.verdict = "STOPPED"
            report.results.append(result)
            return report
        _send_and_log(send, log, f"{name}开", fn(screw["open"]))
        if _wait_or_stop(stop_wait, 0.8):
            result.verdict = "STOPPED"
            report.results.append(result)
            return report

        t0 = time.time()
        last_sw: int | None = None
        in_rev = False
        rev_t0 = 0.0
        recoveries = 0
        saw_fwd_after_rev = False

        while time.time() - t0 < window:
            if _wait_or_stop(stop_wait, poll_sec):
                result.verdict = "STOPPED"
                result.recover_count = recoveries
                report.results.append(result)
                return report
            ms = query_ms()
            if not ms:
                continue
            sw = int(ms.get(sw_f, -1))
            st = int(ms.get(st_f, -1))
            result.sw_final = sw
            result.st_final = st

            if last_sw is None:
                last_sw = sw
                continue

            # 进入反转：一次恢复尝试开始
            if sw == SW_REV and last_sw != SW_REV:
                in_rev = True
                rev_t0 = time.time()
                recoveries += 1
                log(f"[{name}] 检测到反转恢复 #{recoveries}（开关 {last_sw}→{sw}）")
            # 反转后回到正转：一次恢复完成
            if in_rev and sw == SW_FWD:
                held = time.time() - rev_t0
                in_rev = False
                saw_fwd_after_rev = True
                log(f"[{name}] 反转后重回正转（反转持续约 {held:.1f}s，期望≈{REVERSE_HOLD_SEC:g}s）")
                if held < min_rev_sec:
                    log(f"[{name}] 警告：反转持续偏短（<{min_rev_sec:g}s）")

            # 3 次后停机：关或电机异常
            if recoveries >= MAX_RECOVER_TRIES and sw == SW_OFF:
                log(f"[{name}] 已达 {MAX_RECOVER_TRIES} 次且已关停，提前结束观察")
                break
            if recoveries >= MAX_RECOVER_TRIES and st == ST_FAULT and sw == SW_OFF:
                break

            last_sw = sw

        result.recover_count = recoveries
        # 收尾关停，避免螺杆空转
        _send_and_log(send, log, f"{name}关(观察收尾)", f"M{screw['close']}")
        _wait_or_stop(stop_wait, 0.3)
        ms = query_ms()
        if ms:
            result.sw_final = ms.get(sw_f)
            result.st_final = ms.get(st_f)

        if recoveries >= MAX_RECOVER_TRIES and (
            result.sw_final == SW_OFF or result.st_final == ST_FAULT
        ):
            result.verdict = "PASS_STALL"
            result.detail = (
                f"周期内恢复{recoveries}次后停机判定堵转；"
                f"开关={result.sw_final} 电机={result.st_final}"
            )
        elif 0 < recoveries < MAX_RECOVER_TRIES and (
            saw_fwd_after_rev or result.sw_final == SW_FWD
        ):
            result.verdict = "PASS_RECOVERED"
            result.detail = (
                f"周期内恢复{recoveries}次后恢复正转排屑；"
                f"开关={result.sw_final} 电机={result.st_final}"
            )
        elif recoveries == 0:
            result.verdict = "NG"
            result.detail = "检测周期内未观察到固件反转恢复，请确认是否已制造堵转/频率降至阈值"
        else:
            result.verdict = "NG"
            result.detail = (
                f"恢复{recoveries}次但最终状态不符 "
                f"(开关={result.sw_final} 电机={result.st_final})"
            )
        log(f"[{name}] 结果 {result.verdict}: {result.detail}")
        report.results.append(result)

    return report


def build_stall_simulate_steps(
    screw_keys: Sequence[str] | None = None,
    *,
    speed_fn: SpeedFn | None = None,
) -> list[tuple[str, str | bytes]]:
    """生成可给 StepListRunner 使用的模拟序列（反转保持靠外部 interval，不精确）。

    一键自动化请优先用 run_simulate_recover（内置 3s 等待）。
    """
    fn = speed_fn or default_speed_fn(100.0)
    keys = list(screw_keys) if screw_keys else ["front", "left", "right"]
    steps: list[tuple[str, str | bytes]] = []
    for key in keys:
        if key not in STALL_SPECS:
            continue
        screw = _screw_by_key(key)
        name = STALL_SPECS[key]["name"]
        steps.append((f"── 堵转模拟 {name} ──", ""))
        steps.append((f"{name}正转", screw["fwd"]))
        steps.append((f"{name}开", fn(screw["open"])))
        for i in range(1, MAX_RECOVER_TRIES + 1):
            steps.append((f"{name}恢复{i}-关", f"M{screw['close']}"))
            steps.append((f"{name}恢复{i}-反转", screw["rev"]))
            steps.append((f"{name}恢复{i}-开(反)", fn(screw["open"])))
            # 标记：执行端应对此步额外等待 REVERSE_HOLD_SEC
            steps.append((f"{name}恢复{i}-反转保持{REVERSE_HOLD_SEC:g}s", f"WAIT:{REVERSE_HOLD_SEC}"))
            steps.append((f"{name}恢复{i}-关", f"M{screw['close']}"))
            steps.append((f"{name}恢复{i}-正转", screw["fwd"]))
            steps.append((f"{name}恢复{i}-开(正)", fn(screw["open"])))
        steps.append((f"{name}堵转停机-关", f"M{screw['close']}"))
    return steps


__all__ = [
    "STALL_SPECS",
    "STALL_MODE_META",
    "REVERSE_HOLD_SEC",
    "MAX_RECOVER_TRIES",
    "StallScrewResult",
    "StallTestReport",
    "stall_spec_summary",
    "parse_ms_fields_from_status",
    "run_simulate_recover",
    "run_observe_protect",
    "build_stall_simulate_steps",
    "open_cmd",
]
