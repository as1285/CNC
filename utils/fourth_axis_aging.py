"""第四轴（A）往返老化：多角度正反向循环，可选同步 XY 往返。

指令：``G91 G1 A{±angle} F{deg/min}``；XY 为相对正方形。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Sequence

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]

# A 轴一圈 360°；老化默认按整圈步长往返
DEFAULT_ANGLES_DEG = (360.0,)
DEFAULT_FEED_DEG_MIN = 3600.0
DEFAULT_XY_STEP_MM = 5.0
DEFAULT_XY_FEED = 2000.0


@dataclass
class FourthAxisAgingReport:
    """第四轴老化结果。"""

    rounds_done: int = 0
    steps_ok: int = 0
    detail: str = ""
    samples: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.rounds_done > 0 and not str(self.detail).startswith(
            ("STOPPED", "FAIL")
        )

    def summary(self) -> str:
        st = "OK" if self.ok else (
            "STOPPED" if "STOPPED" in self.detail else "NG"
        )
        return f"{st} | 第四轴老化 轮次={self.rounds_done} 步骤={self.steps_ok}"


def parse_angle_list(
    text: str, fallback: Sequence[float] = DEFAULT_ANGLES_DEG
) -> list[float]:
    """解析 ``90,180,360`` 角度列表（度）。"""
    out: list[float] = []
    for part in re.split(r"[,;\s]+", (text or "").strip()):
        if not part:
            continue
        try:
            v = float(part)
        except ValueError:
            continue
        if abs(v) > 1e-6:
            out.append(max(-36000.0, min(36000.0, v)))
    return out or list(fallback)


def _send_log(send: SendFn, log: LogFn, label: str, cmd: str) -> None:
    log(f"  {label}: {cmd}")
    send(cmd)


def _wait(stop_wait: StopWaitFn, sec: float) -> bool:
    return bool(stop_wait(max(0.0, sec)))


def _a_move_wait_sec(angle_deg: float, feed_deg_min: float) -> float:
    return max(0.3, abs(angle_deg) / max(feed_deg_min, 1.0) * 60.0 + 0.35)


def _xy_move_wait_sec(step_mm: float, feed: float) -> float:
    return max(0.25, abs(step_mm) / max(feed, 1.0) * 60.0 + 0.2)


def run_fourth_axis_aging(
    *,
    angles_deg: Sequence[float],
    feed_deg_min: float,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    rounds: int = 10,
    dwell_sec: float = 0.3,
    xy_sync: bool = False,
    xy_step_mm: float = DEFAULT_XY_STEP_MM,
    xy_feed: float = DEFAULT_XY_FEED,
) -> FourthAxisAgingReport:
    """执行第四轴多角度正反向老化。

    每轮对每个角度：``A+`` →（可选 XY）→ ``A-`` →（可选 XY）。
    ``rounds=0`` 表示无限循环，直至 stop。
    """
    angles = [float(a) for a in (angles_deg or DEFAULT_ANGLES_DEG) if abs(float(a)) > 1e-6]
    if not angles:
        angles = list(DEFAULT_ANGLES_DEG)
    feed = max(30.0, min(float(feed_deg_min), 100000.0))
    dwell_sec = max(0.05, min(float(dwell_sec), 60.0))
    xy_step_mm = max(0.1, min(float(xy_step_mm), 50.0))
    xy_feed = max(50.0, min(float(xy_feed), 10000.0))
    infinite = int(rounds) <= 0
    rounds = 10_000_000 if infinite else max(1, min(int(rounds), 1_000_000))

    report = FourthAxisAgingReport()
    log(
        f"开始第四轴老化：角度={','.join(f'{a:g}' for a in angles)}° "
        f"F={feed:g}°/min 轮次={'∞' if infinite else rounds} "
        f"保持={dwell_sec:g}s XY同步={'开' if xy_sync else '关'}"
        + (
            f" Δ={xy_step_mm:g}mm Fxy={xy_feed:g}"
            if xy_sync
            else ""
        )
    )

    def one_xy_square() -> bool:
        if not xy_sync:
            return True
        d = xy_step_mm
        f = xy_feed
        wait_sec = _xy_move_wait_sec(d, f)
        log(f"  XY往返：正方形 Δ={d:g}mm F={f:g}")
        for label, cmd in (
            ("XY+X", f"G91 G1 X{d:g} F{f:g}"),
            ("XY+Y", f"G91 G1 Y{d:g} F{f:g}"),
            ("XY-X", f"G91 G1 X{-d:g} F{f:g}"),
            ("XY-Y", f"G91 G1 Y{-d:g} F{f:g}"),
        ):
            _send_log(send, log, label, cmd)
            if _wait(stop_wait, wait_sec):
                return False
            report.steps_ok += 1
        return True

    def one_a_move(angle: float, tag: str) -> bool:
        cmd = f"G91 G1 A{angle:g} F{feed:g}"
        _send_log(send, log, tag, cmd)
        if _wait(stop_wait, _a_move_wait_sec(angle, feed)):
            return False
        if _wait(stop_wait, dwell_sec):
            return False
        report.steps_ok += 1
        return True

    try:
        for i in range(rounds):
            if stop_wait(0):
                report.detail = "STOPPED"
                break
            log(f"第 {i + 1}{'/∞' if infinite else f'/{rounds}'} 轮")
            stopped = False
            for ang in angles:
                if stop_wait(0):
                    stopped = True
                    break
                if not one_a_move(abs(ang), f"A+{abs(ang):g}°"):
                    stopped = True
                    break
                if not one_xy_square():
                    stopped = True
                    break
                if not one_a_move(-abs(ang), f"A-{abs(ang):g}°"):
                    stopped = True
                    break
                if not one_xy_square():
                    stopped = True
                    break
            if stopped:
                report.detail = "STOPPED"
                break
            report.rounds_done += 1
        else:
            report.detail = "完成"
    except Exception as e:
        report.detail = f"FAIL: {e}"

    log(report.summary())
    return report
