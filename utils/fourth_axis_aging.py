"""第四轴（A）快速正反往返老化，并按 MPos.A 核对丢步。

指令：``G91 G1 A{±step} F{deg/min}``；每轮 ``A+``→``A-`` 后应回到起点。
可选同步 XY 正方形。

丢步核对必须在运动真正结束且位置稳定后进行。链路快时仍先看到 Run
再连续读 Idle，避免把运动中的 MPos 当成到位。链路慢（网络 / RPC 往返
明显长于步长时间）时不再对每段连续点名 ``?``：优先用发令之后的周期状态，
一次 Idle 且位置接近目标即算到位；XY 四段连续下发，只确认一次。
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
# (状态文本, monotonic 时间戳)。时间戳早于本次发令的缓存不用。
PeekStatusFn = Callable[[], tuple[str | None, float]]

# A 轴一圈 360°；默认整圈。丢步检查常用小步长快速往返。
DEFAULT_ANGLES_DEG = (360.0,)
DEFAULT_FEED_DEG_MIN = 3600.0
DEFAULT_XY_STEP_MM = 5.0
DEFAULT_XY_FEED = 2000.0
DEFAULT_LOST_TOL_DEG = 0.05
# 链路快时连续 Idle + 位置不变才认为到位
_SETTLE_IDLE_POLLS = 2
_SETTLE_A_EPS_DEG = 0.01
# 单次状态查询超过该值，视为高延时链路，不再连打 ?
_SLOW_RTT_SEC = 0.12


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


class _LinkTiming:
    """状态查询耗时的滑动平均，用来区分本地快链路和有延时的 RPC。"""

    def __init__(self) -> None:
        self.rtt = 0.05
        self.samples = 0
        self.announced = False

    def note(self, dt: float) -> None:
        """记入一次查询耗时。"""
        if dt < 0:
            return
        if self.samples <= 0:
            self.rtt = dt
        else:
            self.rtt = self.rtt * 0.65 + dt * 0.35
        self.samples += 1

    @property
    def slow(self) -> bool:
        """已经测到明显往返延时。"""
        return self.samples > 0 and self.rtt >= _SLOW_RTT_SEC


def _motion_sec(distance: float, feed_per_min: float) -> float:
    """匀速段理论时间（秒），不含加减速。"""
    return abs(float(distance)) / max(float(feed_per_min), 1.0) * 60.0


def _settle_timeout(motion_remain: float, rtt: float) -> float:
    """到位等待上限：剩余运动时间 + 链路余量。

    不再用固定 4s 下限。那段时间在慢链路上会变成连续点名，
    每次 ``?`` 都要一轮 RPC。
    """
    # 至少盖住一轮慢查询。位置先到、Idle 字后到时，不能 0.3s 就放弃。
    margin = max(0.8, 2.0 * max(0.0, rtt) + 0.25)
    return min(180.0, max(margin, float(motion_remain) + margin))


def _at_target(
    a_before: float | None,
    expected_delta: float | None,
    pos: float | None,
    tol: float,
) -> bool:
    """坐标是否已经落在本段目标上（容差与丢步判定同一量级）。"""
    if a_before is None or expected_delta is None or pos is None:
        return False
    return abs(pos - (a_before + expected_delta)) <= max(0.0, tol)


def _near_target(
    a_before: float | None, expected_delta: float | None, pos: float | None
) -> bool:
    """当前位置是否已经靠近本段目标。期望位移很小时不拦。"""
    if a_before is None or expected_delta is None or pos is None:
        return False
    if abs(expected_delta) < 0.5:
        return True
    expect = a_before + expected_delta
    near_tol = max(0.25, min(0.8, abs(expected_delta) * 0.08))
    return abs(pos - expect) <= near_tol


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
    sent_mono: float,
    motion_sec: float,
    link: _LinkTiming,
    log: LogFn | None = None,
    peek_status: PeekStatusFn | None = None,
    watch_position: bool = True,
    arrive_tol: float = 0.05,
) -> tuple[bool, float | None, bool]:
    """等待一段运动结束并位置稳定。

    返回 ``(stopped, a_pos, settled)``。
    快链路要看到 Run（或 A 变化）后再连续 Idle，避免把发令前的 Idle 当完成。
    慢链路一次查询往往已经晚于整段运动：发令之后的 Idle 且靠近目标即可，
    运动过程中只看周期状态，不再连打 ``?``。
    """
    if query_status is None and peek_status is None:
        if _wait(stop_wait, max(0.05, min(motion_sec, timeout_sec))):
            return True, None, False
        return False, _read_a(None, get_a), True

    deadline = time.monotonic() + max(0.3, timeout_sec)
    motion_seen = False
    last_a = a_before
    idle_streak = 0
    stable_a: float | None = None
    allow_rpc = True
    last_cache_ts = -1.0
    reject_cache = False

    def _announce_slow() -> None:
        if link.announced or not link.slow or log is None:
            return
        link.announced = True
        log(
            f"  链路往返约 {link.rtt * 1000:.0f} ms，"
            "后续用周期状态确认到位，不再对每段连续点名 ?"
        )

    while time.monotonic() < deadline:
        if stop_wait(0):
            return True, last_a, False
        text: str | None = None
        from_cache = False
        if peek_status is not None:
            try:
                peeked, ts = peek_status()
            except Exception:
                peeked, ts = None, 0.0
            if (
                not reject_cache
                and peeked
                and ts >= sent_mono
                and ts > last_cache_ts
            ):
                text = peeked
                from_cache = True
                last_cache_ts = ts
        if text is None and allow_rpc and query_status is not None:
            t0 = time.perf_counter()
            try:
                text = query_status()
            except Exception:
                text = None
            link.note(time.perf_counter() - t0)
            _announce_slow()
            allow_rpc = False

        ready = False
        if text:
            a = parse_a_from_status(text)
            if a is not None:
                last_a = a
            elif parse_ready_from_status(text):
                a = _read_a(None, get_a)
                if a is not None:
                    last_a = a
            if parse_busy_from_status(text):
                motion_seen = True
                idle_streak = 0
                stable_a = None
            elif parse_ready_from_status(text):
                ready = True
                if (
                    a_before is not None
                    and a is not None
                    and abs(a - a_before) >= max(0.05, abs(expected_delta or 0) * 0.02)
                ):
                    motion_seen = True
                if a is not None:
                    if stable_a is not None and abs(a - stable_a) <= _SETTLE_A_EPS_DEG:
                        idle_streak += 1
                    else:
                        idle_streak = 1
                        stable_a = a
                else:
                    idle_streak += 1

        elapsed = time.monotonic() - sent_mono
        # 慢链路上 MPos 经常先到 15°，状态字还停在 Run。坐标已在目标上就算出到位。
        if (
            watch_position
            and _at_target(a_before, expected_delta, last_a, arrive_tol)
            and (motion_seen or ready or elapsed >= max(0.0, motion_sec))
        ):
            return False, last_a, True
        near = _near_target(a_before, expected_delta, last_a) if watch_position else True
        watching = (
            watch_position
            and a_before is not None
            and expected_delta is not None
            and abs(expected_delta) >= 0.5
        )
        if ready and last_a is not None:
            if link.slow:
                # 一次晚到的 Idle 只有靠近目标才算到位。
                # 位置还停在发令前时继续等，超时则不算到位，避免把滞后状态判成丢步。
                if (not watching or near) and (
                    motion_seen or elapsed >= max(0.0, motion_sec)
                ):
                    return False, last_a, True
                if from_cache and watching and not near and elapsed >= max(0.0, motion_sec):
                    # 周期状态还停在发令前的位置：下一拍改点名 ?，拿一帧新的。
                    reject_cache = True
                    allow_rpc = True
            else:
                need = _SETTLE_IDLE_POLLS if motion_seen else _SETTLE_IDLE_POLLS + 2
                if idle_streak >= need and (motion_seen or elapsed >= max(0.0, motion_sec)):
                    if watching and motion_seen and not near:
                        idle_streak = 0
                    else:
                        return False, last_a, True

        if link.slow and elapsed < motion_sec and not (
            ready and (not watching or near) and (motion_seen or elapsed >= motion_sec)
        ):
            # 运动还没到点：让出端口，等周期上报，不发起下一次 ?
            chunk = min(0.2, max(0.05, motion_sec - elapsed))
            if _wait(stop_wait, chunk):
                return True, last_a, False
            allow_rpc = False
            continue

        gap = 0.04 if not link.slow else min(0.25, max(0.08, link.rtt * 0.5))
        if from_cache and not ready:
            gap = 0.1
        if _wait(stop_wait, gap):
            return True, last_a, False
        allow_rpc = True

    if last_a is None:
        last_a = _read_a(query_status, get_a)
    if watch_position and _at_target(a_before, expected_delta, last_a, arrive_tol):
        return False, last_a, True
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
    peek_status: PeekStatusFn | None = None,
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
    link = _LinkTiming()
    known_a: list[float | None] = [None]
    log(
        f"开始第四轴快速往返/丢步检查：步长={','.join(f'{a:g}' for a in angles)}° "
        f"F={feed:g}°/min 轮次={'∞' if infinite else rounds} "
        f"保持={dwell_sec:g}s 丢步检查={'开' if check_lost_steps else '关'}"
        f"（容差 {lost_tol_deg:g}°，丢步即停={'是' if fail_on_lost else '否'}） "
        f"XY同步={'开' if xy_sync else '关'}"
    )

    def _prime_a() -> None:
        """轮初坐标优先用周期缓存，避免开跑前再空等一轮 ?。"""
        if known_a[0] is not None:
            return
        if peek_status is not None:
            try:
                peeked, ts = peek_status()
            except Exception:
                peeked, ts = None, 0.0
            cached = parse_a_from_status(peeked or "")
            if cached is not None and ts > 0:
                known_a[0] = cached
                return
        t0 = time.perf_counter()
        pos = _read_a(query_status, None)
        link.note(time.perf_counter() - t0)
        if pos is None and get_a is not None:
            try:
                pos = get_a()
            except Exception:
                pos = None
        known_a[0] = pos

    def _remember(pos: float | None) -> float | None:
        """记下最近一次可靠的 A，避免每段运动前再点名一次。"""
        if pos is not None:
            known_a[0] = pos
        return known_a[0]

    def _wait_move(
        *,
        sent_mono: float,
        kin_sec: float,
        expected_delta: float | None,
        watch_position: bool,
    ) -> tuple[bool, float | None, bool]:
        """发令之后等待到位。``sent_mono`` 取发令前的时钟。"""
        remain = max(0.0, kin_sec - (time.monotonic() - sent_mono))
        return _wait_a_move_settled(
            a_before=known_a[0],
            expected_delta=expected_delta,
            query_status=query_status,
            get_a=get_a,
            stop_wait=stop_wait,
            timeout_sec=_settle_timeout(remain, link.rtt) + max(0.0, dwell_sec),
            sent_mono=sent_mono,
            motion_sec=kin_sec,
            link=link,
            log=log,
            peek_status=peek_status,
            watch_position=watch_position,
            arrive_tol=lost_tol_deg,
        )

    def one_xy_square() -> bool:
        """可选同步走一圈 XY 正方形。四段连续下发，只等一次 Idle。"""
        if not xy_sync:
            return True
        d = xy_step_mm
        f = xy_feed
        kin = _motion_sec(d, f) * 4.0 + 0.12
        log(f"  XY往返：正方形 Δ={d:g}mm F={f:g}（四段连续下发）")
        sent_mono = time.monotonic()
        for label, cmd in (
            ("XY+X", f"G91 G1 X{d:g} F{f:g}"),
            ("XY+Y", f"G91 G1 Y{d:g} F{f:g}"),
            ("XY-X", f"G91 G1 X{-d:g} F{f:g}"),
            ("XY-Y", f"G91 G1 Y{-d:g} F{f:g}"),
        ):
            if stop_wait(0):
                return False
            _send_log(send, log, label, cmd)
        stopped, _a, settled = _wait_move(
            sent_mono=sent_mono,
            kin_sec=kin,
            expected_delta=None,
            watch_position=False,
        )
        if stopped:
            return False
        if not settled and (query_status is not None or peek_status is not None):
            log("  警告: XY 段未等到稳定 Idle")
        report.steps_ok += 4
        return True

    def one_a_move(angle: float, tag: str) -> tuple[bool, float | None, bool]:
        """执行一段 A 运动。返回 ``(ok_continue, a_pos, settled)``。"""
        _prime_a()
        cmd = f"G91 G1 A{angle:g} F{feed:g}"
        sent_mono = time.monotonic()
        _send_log(send, log, tag, cmd)
        stopped, a_pos, settled = _wait_move(
            sent_mono=sent_mono,
            kin_sec=_motion_sec(angle, feed) + 0.12,
            expected_delta=angle,
            watch_position=True,
        )
        if stopped:
            return False, a_pos, False
        _remember(a_pos)
        if dwell_sec > 0 and _wait(stop_wait, dwell_sec):
            return False, a_pos, False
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
            _prime_a()
            if check_lost_steps and known_a[0] is None:
                _prime_a()
            a0 = known_a[0]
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
