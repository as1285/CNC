"""主轴转速自动测试：启停、转速阶梯、倍率扫描（队列/实时）。

指令：``M03 S{rpm}`` 正转、``M05`` 停止；
倍率队列 ``M225``～``M232``（50%～120%），实时 ``0xD0``～``0xD7``。
倍率扫描可同步穿插 XY 相对往返，验证倍率变化下进给联动。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import Callable, Sequence

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]
QueryStatusFn = Callable[[], str | None]

DEFAULT_SPEED_STEPS = (1000, 3000, 6000, 10000)
OVERRIDE_PCTS = tuple(range(50, 121, 10))  # 50..120
# 启停循环每轮随机转速范围
START_STOP_RPM_MIN = 100
START_STOP_RPM_MAX = 18000
DEFAULT_XY_STEP_MM = 5.0
DEFAULT_XY_FEED = 2000.0

SCENARIO_META: tuple[tuple[str, str, str], ...] = (
    (
        "start_stop",
        "启停循环",
        f"每轮在 {START_STOP_RPM_MIN}～{START_STOP_RPM_MAX} 随机取转速，"
        "发 M03→保持→M05；核对主轴能启停。",
    ),
    (
        "speed_steps",
        "转速阶梯",
        "按转速列表依次 M03 Sxxx→保持→M05；默认 1000/3000/6000/10000。",
    ),
    (
        "override_queue",
        "倍率扫描(队列)",
        "先 M03 基准转速，再依次 M225～M232（50%～120%）；"
        "每档倍率后同步做 XY 相对往返，最后 M05。",
    ),
    (
        "override_realtime",
        "倍率扫描(实时)",
        "先 M03 基准转速，再依次实时 0xD0～0xD7；"
        "每档倍率后同步做 XY 相对往返，最后 M05。",
    ),
    (
        "full_suite",
        "综合套件",
        "启停1轮 → 转速阶梯 → 实时倍率扫描；每段结束 M05。",
    ),
)

SCENARIO_TITLE = {s[0]: s[1] for s in SCENARIO_META}
SCENARIO_HINT = {s[0]: s[2] for s in SCENARIO_META}


@dataclass
class SpindleSpeedReport:
    """主轴转速自动测试结果。"""

    scenario: str
    rounds_done: int = 0
    steps_ok: int = 0
    detail: str = ""
    samples: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.rounds_done > 0 and not self.detail.startswith("STOPPED")

    def summary(self) -> str:
        st = "OK" if self.ok else ("STOPPED" if "STOPPED" in self.detail else "NG")
        return f"{st} | {SCENARIO_TITLE.get(self.scenario, self.scenario)} 轮次={self.rounds_done} 步骤={self.steps_ok}"


def parse_speed_list(text: str, fallback: Sequence[int] = DEFAULT_SPEED_STEPS) -> list[int]:
    """解析 ``1000,3000,6000`` 或空格分隔转速列表。"""
    out: list[int] = []
    for part in re.split(r"[,;\s]+", (text or "").strip()):
        if not part:
            continue
        try:
            v = int(float(part))
        except ValueError:
            continue
        if v >= 0:
            out.append(min(v, 100_000))
    return out or list(fallback)


def parse_s_from_status(text: str) -> str | None:
    """从 ``?`` 状态行取主轴 S 字段。"""
    if not text:
        return None
    m = re.search(r"\|S:([^|>]+)", text)
    if m:
        return m.group(1).strip()
    return None


def _send_log(send: SendFn, log: LogFn, label: str, cmd: str | bytes) -> None:
    if isinstance(cmd, (bytes, bytearray)):
        txt = " ".join(f"0x{b:02X}" for b in cmd)
    else:
        txt = str(cmd)
    log(f"  {label}: {txt}")
    send(cmd)


def _wait(stop_wait: StopWaitFn, sec: float) -> bool:
    return bool(stop_wait(max(0.0, sec)))


def _maybe_log_s(query_status: QueryStatusFn | None, log: LogFn, tag: str) -> None:
    if not query_status:
        return
    try:
        text = query_status()
    except Exception:
        return
    s_val = parse_s_from_status(text or "")
    if s_val is not None:
        log(f"  [{tag}] 状态行 S={s_val}")


def _xy_move_wait_sec(step_mm: float, feed: float) -> float:
    """按距离/进给估算单段移动等待（秒），feed 为 mm/min。"""
    return max(0.25, abs(step_mm) / max(feed, 1.0) * 60.0 + 0.2)


def run_spindle_speed_auto(
    scenario_id: str,
    *,
    base_rpm: int,
    speed_steps: Sequence[int],
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn | None = None,
    rounds: int = 1,
    hold_sec: float = 2.0,
    gap_sec: float = 0.5,
    xy_sync: bool | None = None,
    xy_step_mm: float = DEFAULT_XY_STEP_MM,
    xy_feed: float = DEFAULT_XY_FEED,
) -> SpindleSpeedReport:
    """执行主轴转速自动测试场景。

    ``xy_sync``：倍率扫描场景默认开启，每档倍率后做 XY 相对正方形往返；
    其它场景默认关闭。显式传入可覆盖。
    """
    sid = (scenario_id or "start_stop").strip()
    if sid not in SCENARIO_TITLE:
        sid = "start_stop"
    rounds = max(1, min(int(rounds), 100_000))
    hold_sec = max(0.2, min(float(hold_sec), 600.0))
    gap_sec = max(0.05, min(float(gap_sec), 60.0))
    base_rpm = max(0, min(int(base_rpm), 100_000))
    steps = list(speed_steps) or list(DEFAULT_SPEED_STEPS)
    xy_step_mm = max(0.1, min(float(xy_step_mm), 50.0))
    xy_feed = max(50.0, min(float(xy_feed), 10000.0))
    if xy_sync is None:
        xy_sync = sid in ("override_queue", "override_realtime")
    else:
        xy_sync = bool(xy_sync)

    report = SpindleSpeedReport(scenario=sid)
    if sid == "start_stop":
        log(
            f"开始 [{SCENARIO_TITLE[sid]}] S={START_STOP_RPM_MIN}～{START_STOP_RPM_MAX} "
            f"保持={hold_sec:g}s 间隔={gap_sec:g}s 轮次={rounds}"
        )
    else:
        xy_txt = (
            f" XY同步=开 Δ={xy_step_mm:g}mm F={xy_feed:g}"
            if xy_sync and sid in ("override_queue", "override_realtime", "full_suite")
            else ""
        )
        log(
            f"开始 [{SCENARIO_TITLE[sid]}] 基准S={base_rpm} 保持={hold_sec:g}s "
            f"间隔={gap_sec:g}s 轮次={rounds}{xy_txt}"
        )

    def one_xy_square() -> bool:
        """相对坐标系走一圈正方形（+X +Y -X -Y），与当前主轴倍率同步。"""
        if not xy_sync:
            return True
        d = xy_step_mm
        f = xy_feed
        wait_sec = _xy_move_wait_sec(d, f)
        segs = (
            ("XY+X", f"G91 G1 X{d:g} F{f:g}"),
            ("XY+Y", f"G91 G1 Y{d:g} F{f:g}"),
            ("XY-X", f"G91 G1 X{-d:g} F{f:g}"),
            ("XY-Y", f"G91 G1 Y{-d:g} F{f:g}"),
        )
        log(f"  XY往返：正方形 Δ={d:g}mm F={f:g}")
        for label, cmd in segs:
            _send_log(send, log, label, cmd)
            if _wait(stop_wait, wait_sec):
                return False
            report.steps_ok += 1
        return True

    def one_start_stop() -> bool:
        rpm = random.randint(START_STOP_RPM_MIN, START_STOP_RPM_MAX)
        _send_log(send, log, f"正转 S{rpm}", f"M03 S{rpm}")
        if _wait(stop_wait, hold_sec):
            return False
        _maybe_log_s(query_status, log, f"S{rpm}")
        report.steps_ok += 1
        _send_log(send, log, "停止", "M05")
        if _wait(stop_wait, gap_sec):
            return False
        report.steps_ok += 1
        return True

    def one_speed_steps() -> bool:
        for rpm in steps:
            _send_log(send, log, f"正转 S{rpm}", f"M03 S{rpm}")
            if _wait(stop_wait, hold_sec):
                return False
            _maybe_log_s(query_status, log, f"S{rpm}")
            report.steps_ok += 1
            _send_log(send, log, "停止", "M05")
            if _wait(stop_wait, gap_sec):
                return False
            report.steps_ok += 1
        return True

    def one_override_queue() -> bool:
        _send_log(send, log, "正转(基准)", f"M03 S{base_rpm}")
        if _wait(stop_wait, hold_sec):
            return False
        report.steps_ok += 1
        for i, pct in enumerate(OVERRIDE_PCTS):
            m = 225 + i
            _send_log(send, log, f"倍率{pct}%", f"M{m}")
            if _wait(stop_wait, max(0.15, min(hold_sec, 0.5))):
                return False
            if not one_xy_square():
                return False
            _maybe_log_s(query_status, log, f"倍率{pct}%")
            report.steps_ok += 1
        _send_log(send, log, "停止", "M05")
        if _wait(stop_wait, gap_sec):
            return False
        report.steps_ok += 1
        return True

    def one_override_rt() -> bool:
        _send_log(send, log, "正转(基准)", f"M03 S{base_rpm}")
        if _wait(stop_wait, hold_sec):
            return False
        report.steps_ok += 1
        for i, pct in enumerate(OVERRIDE_PCTS):
            hx = 0xD0 + i
            _send_log(send, log, f"实时倍率{pct}%", bytes([hx]))
            if _wait(stop_wait, max(0.15, min(hold_sec, 0.5))):
                return False
            if not one_xy_square():
                return False
            _maybe_log_s(query_status, log, f"实时{pct}%")
            report.steps_ok += 1
        _send_log(send, log, "停止", "M05")
        if _wait(stop_wait, gap_sec):
            return False
        report.steps_ok += 1
        return True

    def one_full() -> bool:
        log("── 启停 ──")
        if not one_start_stop():
            return False
        log("── 转速阶梯 ──")
        if not one_speed_steps():
            return False
        log("── 实时倍率 ──")
        return one_override_rt()

    runners = {
        "start_stop": one_start_stop,
        "speed_steps": one_speed_steps,
        "override_queue": one_override_queue,
        "override_realtime": one_override_rt,
        "full_suite": one_full,
    }
    run_one = runners[sid]

    try:
        for i in range(rounds):
            if stop_wait(0):
                report.detail = "STOPPED"
                break
            log(f"第 {i + 1}/{rounds} 轮")
            if not run_one():
                report.detail = "STOPPED"
                try:
                    send("M05")
                except Exception:
                    pass
                break
            report.rounds_done += 1
        else:
            report.detail = "完成"
    except Exception as e:
        report.detail = f"FAIL: {e}"
        try:
            send("M05")
        except Exception:
            pass

    log(report.summary())
    return report
