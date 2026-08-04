"""第四轴（A）快速正反往返老化，并按 MPos.A 核对丢步。

指令：``G91 G1 A{±step} F{deg/min}``；每轮 ``A+``→``A-`` 后应回到起点。
可选同步 XY 正方形。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable, Sequence

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]
QueryStatusFn = Callable[[], str | None]
GetAFn = Callable[[], float | None]

# A 轴一圈 360°；默认整圈。丢步检查常用小步长快速往返。
DEFAULT_ANGLES_DEG = (360.0,)
DEFAULT_FEED_DEG_MIN = 3600.0
DEFAULT_XY_STEP_MM = 5.0
DEFAULT_XY_FEED = 2000.0
DEFAULT_LOST_TOL_DEG = 0.05


@dataclass
class FourthAxisAgingReport:
    """第四轴老化 / 丢步检查结果。"""

    rounds_done: int = 0
    steps_ok: int = 0
    lost_steps: int = 0
    max_error_deg: float = 0.0
    detail: str = ""
    samples: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        if self.lost_steps > 0:
            return False
        d = str(self.detail)
        if d.startswith(("STOPPED", "FAIL", "NG")):
            return False
        return self.rounds_done > 0

    def summary(self) -> str:
        if self.lost_steps > 0:
            st = "NG"
        elif "STOPPED" in str(self.detail):
            st = "STOPPED"
        elif self.ok:
            st = "OK"
        else:
            st = "NG"
        return (
            f"{st} | 第四轴老化 轮次={self.rounds_done} 步骤={self.steps_ok} "
            f"丢步={self.lost_steps} 最大误差={self.max_error_deg:.4f}°"
        )


def parse_angle_list(
    text: str, fallback: Sequence[float] = DEFAULT_ANGLES_DEG
) -> list[float]:
    """解析 ``90,180,360`` 或单步长角度列表（度）。"""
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


def parse_a_from_status(text: str) -> float | None:
    """从 ``?`` / 周期状态行解析 MPos 第四轴 A。"""
    if not text:
        return None
    m = re.search(r"\|MPos:([^|>\r\n]+)", text, re.IGNORECASE)
    if not m:
        m = re.search(r"MPos:([^|>\r\n]+)", text, re.IGNORECASE)
    if not m:
        return None
    parts = [p.strip() for p in m.group(1).split(",")]
    if len(parts) < 4:
        return None
    try:
        return float(parts[3])
    except ValueError:
        return None


def parse_ready_from_status(text: str) -> bool:
    """状态是否 Idle/Ready。"""
    if not text:
        return False
    low = text.lower()
    return "<ready" in low or "<idle" in low


def _send_log(send: SendFn, log: LogFn, label: str, cmd: str) -> None:
    log(f"  {label}: {cmd}")
    send(cmd)


def _wait(stop_wait: StopWaitFn, sec: float) -> bool:
    return bool(stop_wait(max(0.0, sec)))


def _a_move_wait_sec(angle_deg: float, feed_deg_min: float) -> float:
    # 快速小角度时下限缩短，便于高频往返
    base = abs(angle_deg) / max(feed_deg_min, 1.0) * 60.0 + 0.12
    return max(0.08, min(base, 120.0))


def _xy_move_wait_sec(step_mm: float, feed: float) -> float:
    return max(0.15, abs(step_mm) / max(feed, 1.0) * 60.0 + 0.15)


def _read_a(
    query_status: QueryStatusFn | None,
    get_a: GetAFn | None,
) -> float | None:
    if query_status is not None:
        try:
            text = query_status()
        except Exception:
            text = None
        a = parse_a_from_status(text or "")
        if a is not None:
            return a
    if get_a is not None:
        try:
            return get_a()
        except Exception:
            return None
    return None


def _wait_ready_a(
    *,
    query_status: QueryStatusFn | None,
    get_a: GetAFn | None,
    stop_wait: StopWaitFn,
    timeout_sec: float,
) -> tuple[bool, float | None, bool]:
    """等到 Ready（若可查询）并读取 A。

    返回 ``(stopped, a_pos, ready_seen)``。
    """
    deadline = time.time() + max(0.2, timeout_sec)
    last_a: float | None = None
    ready_seen = False
    while time.time() < deadline:
        if stop_wait(0):
            return True, last_a, ready_seen
        text = None
        if query_status is not None:
            try:
                text = query_status()
            except Exception:
                text = None
            if text:
                a = parse_a_from_status(text)
                if a is not None:
                    last_a = a
                if parse_ready_from_status(text):
                    ready_seen = True
                    if last_a is None:
                        last_a = _read_a(None, get_a)
                    return False, last_a, True
        else:
            last_a = _read_a(None, get_a)
            # 无状态查询时靠超时估算等待
            break
        if stop_wait(0.05):
            return True, last_a, ready_seen
    if last_a is None:
        last_a = _read_a(query_status, get_a)
    return False, last_a, ready_seen


def run_fourth_axis_aging(
    *,
    angles_deg: Sequence[float],
    feed_deg_min: float,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    rounds: int = 10,
    dwell_sec: float = 0.05,
    xy_sync: bool = False,
    xy_step_mm: float = DEFAULT_XY_STEP_MM,
    xy_feed: float = DEFAULT_XY_FEED,
    check_lost_steps: bool = True,
    lost_tol_deg: float = DEFAULT_LOST_TOL_DEG,
    fail_on_lost: bool = True,
    query_status: QueryStatusFn | None = None,
    get_a: GetAFn | None = None,
) -> FourthAxisAgingReport:
    """快速 A± 往返；核对每轮回到起点的误差以检测丢步。

    ``rounds=0`` 无限循环。``check_lost_steps`` 开启时在每轮 ``A+/A-`` 后
    比较 MPos.A 与轮初值，超差记为丢步。
    """
    angles = [float(a) for a in (angles_deg or DEFAULT_ANGLES_DEG) if abs(float(a)) > 1e-6]
    if not angles:
        angles = list(DEFAULT_ANGLES_DEG)
    feed = max(30.0, min(float(feed_deg_min), 200000.0))
    dwell_sec = max(0.0, min(float(dwell_sec), 60.0))
    xy_step_mm = max(0.1, min(float(xy_step_mm), 50.0))
    xy_feed = max(50.0, min(float(xy_feed), 100000.0))
    lost_tol_deg = max(0.001, min(float(lost_tol_deg), 5.0))
    infinite = int(rounds) <= 0
    rounds = 10_000_000 if infinite else max(1, min(int(rounds), 1_000_000))

    report = FourthAxisAgingReport()
    log(
        f"开始第四轴快速往返/丢步检查：步长={','.join(f'{a:g}' for a in angles)}° "
        f"F={feed:g}°/min 轮次={'∞' if infinite else rounds} "
        f"保持={dwell_sec:g}s 丢步检查={'开' if check_lost_steps else '关'}"
        f"（容差 {lost_tol_deg:g}°） XY同步={'开' if xy_sync else '关'}"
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
            stopped, _a, _ = _wait_ready_a(
                query_status=query_status,
                get_a=get_a,
                stop_wait=stop_wait,
                timeout_sec=wait_sec + 2.0,
            )
            if stopped:
                return False
            if query_status is None and _wait(stop_wait, wait_sec):
                return False
            report.steps_ok += 1
        return True

    def one_a_move(angle: float, tag: str) -> tuple[bool, float | None]:
        cmd = f"G91 G1 A{angle:g} F{feed:g}"
        _send_log(send, log, tag, cmd)
        timeout = _a_move_wait_sec(angle, feed) + 1.5
        stopped, a_pos, _ready = _wait_ready_a(
            query_status=query_status,
            get_a=get_a,
            stop_wait=stop_wait,
            timeout_sec=timeout,
        )
        if stopped:
            return False, a_pos
        if query_status is None:
            if _wait(stop_wait, _a_move_wait_sec(angle, feed)):
                return False, a_pos
            a_pos = _read_a(None, get_a)
        if dwell_sec > 0 and _wait(stop_wait, dwell_sec):
            return False, a_pos
        report.steps_ok += 1
        return True, a_pos

    try:
        for i in range(rounds):
            if stop_wait(0):
                report.detail = "STOPPED"
                break
            log(f"第 {i + 1}{'/∞' if infinite else f'/{rounds}'} 轮")
            a0 = _read_a(query_status, get_a)
            if check_lost_steps and a0 is None:
                # 强制 ? 再取一次
                a0 = _read_a(query_status, get_a)
            stopped = False
            for ang in angles:
                step = abs(ang)
                if stop_wait(0):
                    stopped = True
                    break
                ok, a_mid = one_a_move(step, f"A+{step:g}°")
                if not ok:
                    stopped = True
                    break
                if check_lost_steps and a0 is not None and a_mid is not None:
                    err_mid = abs(a_mid - (a0 + step))
                    report.max_error_deg = max(report.max_error_deg, err_mid)
                    if err_mid > lost_tol_deg:
                        report.lost_steps += 1
                        msg = (
                            f"丢步(去程): 期望 A={a0 + step:.4f} 实际={a_mid:.4f} "
                            f"误差={err_mid:.4f}° > {lost_tol_deg:g}°"
                        )
                        log(f"  !!! {msg}")
                        report.samples.append(msg)
                        if fail_on_lost:
                            report.detail = f"NG: {msg}"
                            stopped = True
                            break
                if not one_xy_square():
                    stopped = True
                    break
                ok, a_back = one_a_move(-step, f"A-{step:g}°")
                if not ok:
                    stopped = True
                    break
                if check_lost_steps and a0 is not None and a_back is not None:
                    err = abs(a_back - a0)
                    report.max_error_deg = max(report.max_error_deg, err)
                    if err > lost_tol_deg:
                        report.lost_steps += 1
                        msg = (
                            f"丢步(往返): 起点 A={a0:.4f} 回到={a_back:.4f} "
                            f"误差={err:.4f}° > {lost_tol_deg:g}°"
                        )
                        log(f"  !!! {msg}")
                        report.samples.append(msg)
                        if fail_on_lost:
                            report.detail = f"NG: {msg}"
                            stopped = True
                            break
                    elif (i + 1) % 50 == 0 or i < 3:
                        log(
                            f"  核对OK: 起点={a0:.4f} 回到={a_back:.4f} "
                            f"误差={err:.4f}°"
                        )
                if not one_xy_square():
                    stopped = True
                    break
                # 下一角度以当前位置为新基准
                if a_back is not None:
                    a0 = a_back
            if stopped:
                if not report.detail:
                    report.detail = "STOPPED"
                break
            report.rounds_done += 1
        else:
            if report.lost_steps > 0:
                report.detail = f"NG: 共丢步 {report.lost_steps} 次"
            else:
                report.detail = "完成"
    except Exception as e:
        report.detail = f"FAIL: {e}"

    log(report.summary())
    return report
