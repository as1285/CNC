"""第四轴（A）快速正反往返老化，并按 MPos.A 核对丢步。

指令：``G91 G1 A{±step} F{deg/min}``；每轮 ``A+``→``A-`` 后应回到起点。
可选同步 XY 正方形。

丢步核对必须在运动真正结束且位置稳定后进行：发令后先等进入运动
（或 A 发生变化），再等 Idle/Ready，并做连续稳定读数，避免把运动中
的 MPos 误判为丢步。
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
# 连续 Idle + 位置不变才认为到位
_SETTLE_IDLE_POLLS = 3
_SETTLE_A_EPS_DEG = 0.01
_BUSY_WAIT_SEC = 1.2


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
        """有轮次且无丢步/失败标记才算通过。"""
        if self.lost_steps > 0:
            return False
        d = str(self.detail)
        if d.startswith(("STOPPED", "FAIL", "NG", "TIMEOUT")):
            return False
        return self.rounds_done > 0

    def summary(self) -> str:
        """格式化轮次、丢步与最大误差。"""
        if self.lost_steps > 0:
            st = "NG"
        elif str(self.detail).startswith("TIMEOUT"):
            st = "TIMEOUT"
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


def parse_busy_from_status(text: str) -> bool:
    """状态是否在运动中（非 Idle/Ready 的状态行）。"""
    if not text or "<" not in text:
        return False
    return not parse_ready_from_status(text)


def _send_log(send: SendFn, log: LogFn, label: str, cmd: str) -> None:
    """先打日志再下发一条文本指令。"""
    log(f"  {label}: {cmd}")
    send(cmd)


def _wait(stop_wait: StopWaitFn, sec: float) -> bool:
    """等待指定秒数，停止请求则返回 True。"""
    return bool(stop_wait(max(0.0, sec)))


def _a_move_wait_sec(angle_deg: float, feed_deg_min: float) -> float:
    """估算单段 A 运动最长等待（含加减速余量）。

    高 F 小角度时理论时间极短，但加减速往往占主导；过短会读到运动中位置。
    """
    base = abs(angle_deg) / max(feed_deg_min, 1.0) * 60.0
    accel_margin = 2.5
    return max(4.0, min(base + accel_margin, 180.0))


def _xy_move_wait_sec(step_mm: float, feed: float) -> float:
    """估算一段 XY 运动的最长等待秒数。"""
    return max(0.5, abs(step_mm) / max(feed, 1.0) * 60.0 + 0.5)


def _read_a(
    query_status: QueryStatusFn | None,
    get_a: GetAFn | None,
) -> float | None:
    """优先从状态行解析 A，其次用回调取值。"""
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


def _wait_a_move_settled(
    *,
    a_before: float | None,
    expected_delta: float | None,
    query_status: QueryStatusFn | None,
    get_a: GetAFn | None,
    stop_wait: StopWaitFn,
    timeout_sec: float,
) -> tuple[bool, float | None, bool]:
    """等待一段 A 运动结束并位置稳定。

    返回 ``(stopped, a_pos, settled)``。
    ``settled=True`` 表示已见到运动迹象后再次 Idle，且连续读数稳定。
    """
    if query_status is None:
        # 无状态查询：按估算时间等待后读一次
        if _wait(stop_wait, max(0.2, timeout_sec * 0.5)):
            return True, None, False
        return False, _read_a(None, get_a), True

    deadline = time.time() + max(1.0, timeout_sec)
    busy_deadline = time.time() + _BUSY_WAIT_SEC
    motion_seen = False
    last_a = a_before
    idle_streak = 0
    stable_a: float | None = None

    # 阶段1：等进入运动（Run）或 A 相对发令前变化，避免把发令前的 Idle 当完成
    while time.time() < busy_deadline:
        if stop_wait(0):
            return True, last_a, False
        try:
            text = query_status()
        except Exception:
            text = None
        if text:
            a = parse_a_from_status(text)
            if a is not None:
                last_a = a
            if parse_busy_from_status(text):
                motion_seen = True
                break
            if (
                a_before is not None
                and a is not None
                and abs(a - a_before) >= max(0.05, abs(expected_delta or 0) * 0.02)
            ):
                motion_seen = True
                break
        if stop_wait(0.04):
            return True, last_a, False

    # 阶段2：等 Idle 且位置连续稳定
    while time.time() < deadline:
        if stop_wait(0):
            return True, last_a, False
        try:
            text = query_status()
        except Exception:
            text = None
        if text:
            a = parse_a_from_status(text)
            if a is not None:
                last_a = a
            if parse_busy_from_status(text):
                motion_seen = True
                idle_streak = 0
                stable_a = None
            elif parse_ready_from_status(text):
                if a is None:
                    a = _read_a(None, get_a)
                    if a is not None:
                        last_a = a
                if a is not None:
                    if (
                        stable_a is not None
                        and abs(a - stable_a) <= _SETTLE_A_EPS_DEG
                    ):
                        idle_streak += 1
                    else:
                        idle_streak = 1
                        stable_a = a
                else:
                    idle_streak += 1
                # 未见运动迹象时多等几拍，降低「发令前 Idle」误判
                need = _SETTLE_IDLE_POLLS if motion_seen else _SETTLE_IDLE_POLLS + 2
                if idle_streak >= need and last_a is not None:
                    # 若已知期望位移，离目标仍远则继续等（避免把中间角当到位）
                    if (
                        motion_seen
                        and a_before is not None
                        and expected_delta is not None
                        and abs(expected_delta) >= 0.5
                    ):
                        expect = a_before + expected_delta
                        # 5° 步长时约 0.4°；原先 1.75° 过宽，48.5° 会被误判到位
                        near_tol = max(0.25, min(0.8, abs(expected_delta) * 0.08))
                        if abs(last_a - expect) > near_tol:
                            idle_streak = 0
                            if stop_wait(0.05):
                                return True, last_a, False
                            continue
                    return False, last_a, True
        if stop_wait(0.05):
            return True, last_a, False

    if last_a is None:
        last_a = _read_a(query_status, get_a)
    return False, last_a, False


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
    fail_on_lost: bool = False,
    query_status: QueryStatusFn | None = None,
    get_a: GetAFn | None = None,
) -> FourthAxisAgingReport:
    """快速 A± 往返；核对每轮回到起点的误差以检测丢步。

    ``rounds=0`` 无限循环。``check_lost_steps`` 开启时在每轮 ``A+/A-`` 后
    比较稳定后的 MPos.A 与轮初值，超差记为丢步。
    默认 ``fail_on_lost=False``：丢步只记统计并继续运动；为 True 时首次丢步即停。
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
        f"（容差 {lost_tol_deg:g}°，丢步即停={'是' if fail_on_lost else '否'}） "
        f"XY同步={'开' if xy_sync else '关'}"
    )

    def one_xy_square() -> bool:
        """可选同步走一圈 XY 正方形。"""
        if not xy_sync:
            return True
        d = xy_step_mm
        f = xy_feed
        wait_sec = _xy_move_wait_sec(d, f)
        log(f"  XY往返：正方形 Δ={d:g}mm F={f:g}")
        for label, cmd, delta_hint in (
            ("XY+X", f"G91 G1 X{d:g} F{f:g}", None),
            ("XY+Y", f"G91 G1 Y{d:g} F{f:g}", None),
            ("XY-X", f"G91 G1 X{-d:g} F{f:g}", None),
            ("XY-Y", f"G91 G1 Y{-d:g} F{f:g}", None),
        ):
            a_before = _read_a(query_status, get_a)
            _send_log(send, log, label, cmd)
            stopped, _a, settled = _wait_a_move_settled(
                a_before=a_before,
                expected_delta=delta_hint,
                query_status=query_status,
                get_a=get_a,
                stop_wait=stop_wait,
                timeout_sec=wait_sec + 3.0,
            )
            if stopped:
                return False
            if not settled and query_status is not None:
                log("  警告: XY 段未等到稳定 Idle")
            report.steps_ok += 1
        return True

    def one_a_move(angle: float, tag: str) -> tuple[bool, float | None, bool]:
        """执行一段 A 运动。返回 ``(ok_continue, a_pos, settled)``。"""
        a_before = _read_a(query_status, get_a)
        cmd = f"G91 G1 A{angle:g} F{feed:g}"
        _send_log(send, log, tag, cmd)
        timeout = _a_move_wait_sec(angle, feed) + max(0.0, dwell_sec)
        stopped, a_pos, settled = _wait_a_move_settled(
            a_before=a_before,
            expected_delta=angle,
            query_status=query_status,
            get_a=get_a,
            stop_wait=stop_wait,
            timeout_sec=timeout,
        )
        if stopped:
            return False, a_pos, False
        if dwell_sec > 0 and _wait(stop_wait, dwell_sec):
            return False, a_pos, False
        # 保持后再读一次，避免刚进 Idle 时 MPos 仍滞后
        a_pos = _read_a(query_status, get_a)
        if not settled:
            log(
                f"  警告: {tag} 未确认到位（可能仍在运动或状态滞后），"
                f"当前A={a_pos if a_pos is not None else 'N/A'}"
            )
            return True, a_pos, False
        report.steps_ok += 1
        return True, a_pos, True

    try:
        for i in range(rounds):
            if stop_wait(0):
                report.detail = "STOPPED"
                break
            log(f"第 {i + 1}{'/∞' if infinite else f'/{rounds}'} 轮")
            a0 = _read_a(query_status, get_a)
            if check_lost_steps and a0 is None:
                a0 = _read_a(query_status, get_a)
            stopped = False
            for ang in angles:
                step = abs(ang)
                if stop_wait(0):
                    stopped = True
                    break
                ok, a_mid, mid_ok = one_a_move(step, f"A+{step:g}°")
                if not ok:
                    stopped = True
                    break
                if check_lost_steps and not mid_ok:
                    log(
                        f"  警告: 去程未稳定，跳过本段丢步判定 "
                        f"(A={a_mid if a_mid is not None else 'N/A'})，继续运动"
                    )
                elif check_lost_steps and a0 is not None and a_mid is not None and mid_ok:
                    err_mid = abs(a_mid - (a0 + step))
                    report.max_error_deg = max(report.max_error_deg, err_mid)
                    if err_mid > lost_tol_deg:
                        report.lost_steps += 1
                        msg = (
                            f"丢步(去程): 期望 A={a0 + step:.4f} 实际={a_mid:.4f} "
                            f"误差={err_mid:.4f}° > {lost_tol_deg:g}°"
                        )
                        log(f"  !!! {msg}" + ("" if fail_on_lost else "（继续）"))
                        report.samples.append(msg)
                        if fail_on_lost:
                            report.detail = f"NG: {msg}"
                            stopped = True
                            break
                if not one_xy_square():
                    stopped = True
                    break
                ok, a_back, back_ok = one_a_move(-step, f"A-{step:g}°")
                if not ok:
                    stopped = True
                    break
                if check_lost_steps and not back_ok:
                    log(
                        f"  警告: 回程未稳定，跳过本段丢步判定 "
                        f"(A={a_back if a_back is not None else 'N/A'})，继续运动"
                    )
                elif check_lost_steps and a0 is not None and a_back is not None and back_ok:
                    err = abs(a_back - a0)
                    report.max_error_deg = max(report.max_error_deg, err)
                    if err > lost_tol_deg:
                        report.lost_steps += 1
                        msg = (
                            f"丢步(往返): 起点 A={a0:.4f} 回到={a_back:.4f} "
                            f"误差={err:.4f}° > {lost_tol_deg:g}°"
                        )
                        log(f"  !!! {msg}" + ("" if fail_on_lost else "（继续）"))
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
                # 下一角度/轮以实际位置为基准，避免单次误差连锁
                if a_back is not None:
                    a0 = a_back
                elif a_mid is not None:
                    a0 = a_mid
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
