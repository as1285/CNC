"""进给倍率自动测试：沿 X 来回，运动中改实时倍率并校验。

向右为机械坐标 +X（靠近 0），向左为 -X（靠近 ``-$130``）。
1 次 = 去程 + 回程。去程按剩余行程选向，回程走相反方向。
实时进给倍率 ``0xC0``～``0xCF`` 对应 0%～150%（每档 10%）。
0% 会把进给停住，自动流程不发 0%。其余每档保持 1 秒再换下一档。
一程里一段行程盖不住全部档位时，换向再走，直到这一程各档都核对完。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]
QueryStatusFn = Callable[[], str | None]

# 除 0% 外每档都测。0% 会把进给停住，100 mm / 200 mm 行程走不完。
DEFAULT_FEED_OVERRIDE_PCTS: tuple[int, ...] = tuple(range(10, 151, 10))
# 距离输入上限（mm）。允许走到机械 0，不再内缩 2 mm。
MAX_DISTANCE_MM = 200.0
# 来回次数上限。1 次 = 去程 + 回程。
MAX_CYCLES = 999
X_LIMIT_MARGIN_MM = 0.0
# 到位允许误差。只在单段走完时核对。
POSITION_TOL_MM = 2.0
# 实际进给 FS 相对「编程 F × 倍率」的容差。
FS_TOL_RATIO = 0.20
FS_TOL_ABS = 15.0
OVERRIDE_PCT_TOL = 1.0
MOTION_START_TIMEOUT_SEC = 8.0
OVERRIDE_SETTLE_SEC = 2.0
# 每一档倍率至少保持这么久，再发下一档。
OVERRIDE_HOLD_SEC = 1.0

_DOLLAR_130_RE = re.compile(r"\$130\s*=\s*([-+]?\d+(?:\.\d+)?)")
_STATUS_RE = re.compile(r"<[^<>]*>")
_IDLE_NAMES = frozenset({"idle", "ready"})
_MOVING_NAMES = frozenset({"run", "jog", "moving", "home", "homing"})


@dataclass
class XMovePlan:
    """一次 X 向移动的方向与目标。``ok`` 为假时不应发运动。"""

    ok: bool
    delta_mm: float
    direction: str
    target_x: float
    detail: str


@dataclass
class FeedOverrideReport:
    """进给倍率自动测试结果。"""

    direction: str = ""
    target_x: float | None = None
    checks_ok: int = 0
    checks_fail: int = 0
    detail: str = ""
    cycles: int = 0

    @property
    def ok(self) -> bool:
        """校验全过且走完计划行程才算通过。"""
        if self.checks_fail > 0:
            return False
        if self.detail.startswith("STOPPED") or self.detail.startswith("FAIL"):
            return False
        return self.checks_ok > 0 and self.detail == "完成"

    def summary(self) -> str:
        """一行结论。"""
        if self.detail.startswith("STOPPED"):
            st = "STOPPED"
        elif self.ok:
            st = "OK"
        else:
            st = "NG"
        where = self.direction or "未移动"
        times = f" {self.cycles}次" if self.cycles and self.direction == "来回" else ""
        return (
            f"{st} | 进给倍率自动测试 {where}{times} "
            f"校验={self.checks_ok}/{self.checks_ok + self.checks_fail}"
        )


def coerce_cycles(value: object) -> int:
    """来回次数收成 1～999。空值、小数和非法输入当作 1。"""
    try:
        cycles = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1
    if cycles < 1:
        return 1
    return min(cycles, MAX_CYCLES)


def feed_override_realtime_byte(pct: int) -> bytes:
    """进给倍率百分比 → 实时单字节。50% 为 ``0xC5``，100% 为 ``0xCA``。"""
    if pct % 10 != 0 or pct < 0 or pct > 150:
        raise ValueError(f"进给倍率须为 0～150 且为 10 的倍数，收到 {pct}")
    return bytes([0xC0 + pct // 10])


def response_text(resp: object) -> str:
    """把发令回包转成可检索文本。"""
    if resp is None:
        return ""
    if isinstance(resp, (bytes, bytearray)):
        return bytes(resp).decode("utf-8", errors="replace")
    return str(resp)


def parse_x_max_travel(text: str) -> float | None:
    """从 ``$130=`` 回显取 X 最大行程（正值，毫米）。"""
    match = _DOLLAR_130_RE.search(text or "")
    if not match:
        return None
    try:
        value = abs(float(match.group(1)))
    except ValueError:
        return None
    if value <= 1.0:
        return None
    return value


def merge_status(text: str) -> dict:
    """合并回包里全部尖括号状态行；后出现的字段覆盖先出现的。"""
    from core.machine_status_parse import parse_machine_status_text

    merged: dict = {}
    for line in _STATUS_RE.findall(text or ""):
        parsed = parse_machine_status_text(line)
        if parsed:
            merged.update(parsed)
    return merged


def parse_feed_override_pct(data: dict | None) -> float | None:
    """状态里的进给倍率：优先 FB，其次 FR，再其次 Grbl ``Ov`` 第一段。"""
    src = data or {}
    for key in ("FB", "FR"):
        if key in src and str(src.get(key) or "").strip():
            return _parse_pct(src.get(key))
    if src.get("Ov") not in (None, ""):
        return _parse_pct(src.get("Ov"))
    return None


def parse_fs_feed(data: dict | None) -> float | None:
    """``FS`` 第一段：实际进给（mm/min）。"""
    raw = str((data or {}).get("FS") or "").strip()
    if not raw:
        return None
    return _parse_pct(raw.split(",")[0])


def parse_mpos_x(data: dict | None) -> float | None:
    """机械坐标 X。没有 MPos 时返回 None。"""
    raw = (data or {}).get("MPos")
    if raw is None or str(raw).strip() == "":
        return None
    part = str(raw).split(",")[0].strip()
    if not part:
        return None
    try:
        return float(part)
    except ValueError:
        return None


def plan_x_move(
    mpos_x: float,
    distance_mm: float,
    x_max_travel: float | None,
    prefer: str | None = None,
) -> XMovePlan:
    """按当前机械坐标 X 决定向左还是向右移动 ``distance_mm``。

    行程已知时，只走向剩余空间不少于该距离的一侧（可到机械 0 与 ``-$130``）。
    两侧都够则走向剩余更多的一侧；一样多时向右。
    ``prefer`` 为「向右」或「向左」时，这一侧够就按来回走这一侧；不够再改自动选向。
    读不到 ``$130`` 时：向右到机械 0 的剩余不足该距离则向左，否则向右。
    """
    distance = abs(float(distance_mm))
    if distance <= 0:
        return XMovePlan(False, 0.0, "", mpos_x, "移动距离须大于 0")

    margin = X_LIMIT_MARGIN_MM
    right_room = (-margin) - mpos_x
    travel = x_max_travel if x_max_travel and x_max_travel > 1.0 else None
    left_room = None
    if travel is not None:
        left_room = mpos_x - (-travel + margin)

    def _finish(delta: float, direction: str, detail: str) -> XMovePlan:
        target = mpos_x + delta
        if travel is not None:
            low = -travel + margin
            high = -margin
            if target < low - 1e-6 or target > high + 1e-6:
                return XMovePlan(
                    False,
                    0.0,
                    "",
                    mpos_x,
                    f"目标 X{target:.3f} 超出机械行程 [{low:.3f}, {high:.3f}]",
                )
        return XMovePlan(True, delta, direction, target, detail)

    right_ok = right_room + 1e-6 >= distance
    left_ok = left_room is not None and left_room + 1e-6 >= distance
    want = prefer if prefer in ("向右", "向左") else None

    def _auto() -> XMovePlan:
        """不指定方向时，按剩余行程选向。"""
        if travel is None:
            if right_room + 1e-6 >= distance:
                return _finish(
                    distance,
                    "向右",
                    f"未读到 $130，向右到机械 0 还有 {right_room:.1f} mm，向右 {distance:g} mm",
                )
            return _finish(
                -distance,
                "向左",
                f"未读到 $130，向右剩余 {max(0.0, right_room):.1f} mm 不足 {distance:g}，向左 {distance:g} mm",
            )
        if right_ok and left_ok:
            if right_room >= (left_room or 0.0):
                return _finish(
                    distance,
                    "向右",
                    f"X={mpos_x:.3f} $130={travel:g} 向右剩余 {right_room:.1f} mm、"
                    f"向左剩余 {left_room:.1f} mm，向右 {distance:g} mm",
                )
            return _finish(
                -distance,
                "向左",
                f"X={mpos_x:.3f} $130={travel:g} 向右剩余 {right_room:.1f} mm、"
                f"向左剩余 {left_room:.1f} mm，向左 {distance:g} mm",
            )
        if right_ok:
            return _finish(
                distance,
                "向右",
                f"X={mpos_x:.3f} $130={travel:g} 仅向右剩余 {right_room:.1f} mm 够 {distance:g} mm",
            )
        if left_ok:
            return _finish(
                -distance,
                "向左",
                f"X={mpos_x:.3f} $130={travel:g} 仅向左剩余 {left_room:.1f} mm 够 {distance:g} mm",
            )
        left_txt = "—" if left_room is None else f"{left_room:.1f}"
        return XMovePlan(
            False,
            0.0,
            "",
            mpos_x,
            f"X={mpos_x:.3f} $130={travel:g} 向右剩余 {max(0.0, right_room):.1f} mm、"
            f"向左剩余 {left_txt} mm，都不够 {distance:g} mm",
        )

    if want == "向右" and right_ok:
        return _finish(
            distance,
            "向右",
            f"按来回向右 {distance:g} mm（向右剩余 {right_room:.1f} mm）",
        )
    if want == "向左" and (left_ok or travel is None):
        if travel is None:
            return _finish(-distance, "向左", f"未读到 $130，按来回向左 {distance:g} mm")
        return _finish(
            -distance,
            "向左",
            f"按来回向左 {distance:g} mm（向左剩余 {left_room:.1f} mm）",
        )
    chosen = _auto()
    if want and chosen.ok:
        chosen.detail = f"指定{want}剩余不够 {distance:g} mm，{chosen.detail}"
    return chosen


def fs_tolerance(expected_feed: float) -> float:
    """实际进给允许偏差（mm/min）。"""
    return max(FS_TOL_ABS, abs(expected_feed) * FS_TOL_RATIO)


def run_feed_override_auto(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    distance_mm: float = 100.0,
    feed_mm_min: float = 300.0,
    override_pcts: tuple[int, ...] | list[int] = DEFAULT_FEED_OVERRIDE_PCTS,
    cycles: int = 1,
) -> FeedOverrideReport:
    """按次数沿 X 来回。1 次含去程和回程，每程运动中核对 FR/FB 与 FS。"""
    report = FeedOverrideReport()
    pcts = tuple(int(p) for p in override_pcts) or DEFAULT_FEED_OVERRIDE_PCTS
    distance = abs(float(distance_mm))
    feed = float(feed_mm_min)
    cycle_count = coerce_cycles(cycles)
    report.cycles = cycle_count
    stopped = False
    changed_override = False
    moved = False

    def halted() -> bool:
        """用户已请求停止。"""
        return bool(stop_wait(0))

    def query() -> str:
        """点名状态；异常记入文本前缀。"""
        try:
            return query_status() or ""
        except Exception as exc:
            return f"__err__:{exc}"

    def soft_stop() -> None:
        """缓停当前 G1，不报警。"""
        try:
            send(bytes([0x19]))
            log("缓停 0x19")
        except Exception as exc:
            log(f"缓停失败: {exc}")

    try:
        if halted():
            report.detail = "STOPPED"
            return report

        status = query()
        data = merge_status(status)
        if _is_alarm(status, data):
            report.detail = "FAIL: 当前为报警状态，请先解锁"
            log(report.detail)
            return report
        mpos_x = parse_mpos_x(data)
        if mpos_x is None:
            report.detail = "FAIL: 状态行没有机械坐标 X"
            log(report.detail)
            return report
        if not _is_idle(data):
            name = str(data.get("status") or "").strip() or "非空闲"
            report.detail = f"FAIL: 机床不在空闲（{name}），请等运动结束再测"
            log(report.detail)
            return report

        travel_resp = send("$130")
        travel = parse_x_max_travel(response_text(travel_resp))
        log(f"来回 {cycle_count} 次，每程 {distance:g} mm，F={feed:g}")
        outbound = ""

        def run_leg(prefer: str | None, title: str) -> bool:
            """走一程并在运动中核对全部档位。失败时写好 report.detail。"""
            nonlocal stopped, changed_override, moved, outbound
            log(title)
            if halted():
                stopped = True
                report.detail = "STOPPED"
                if moved:
                    soft_stop()
                return False
            text = query()
            leg_data = merge_status(text)
            if _is_alarm(text, leg_data):
                report.detail = f"FAIL: {_alarm_detail(text)}"
                log(report.detail)
                return False
            origin_x = parse_mpos_x(leg_data)
            if origin_x is None:
                report.detail = "FAIL: 状态行没有机械坐标 X"
                log(report.detail)
                return False
            if not _is_idle(leg_data):
                name = str(leg_data.get("status") or "").strip() or "非空闲"
                report.detail = f"FAIL: 机床不在空闲（{name}），请等运动结束再测"
                log(report.detail)
                return False

            plan = plan_x_move(origin_x, distance, travel, prefer=prefer)
            log(plan.detail)
            if not plan.ok:
                report.detail = f"FAIL: {plan.detail}"
                return False
            if not outbound:
                outbound = plan.direction
            report.direction = "来回"
            report.target_x = plan.target_x
            leg_dir = plan.direction
            first_target = plan.target_x
            segments = 1
            log(
                f"机械坐标 X={origin_x:.4f} → {plan.direction} "
                f"目标 X={plan.target_x:.4f} F={feed:g}"
            )
            if not moved:
                send("G21 G94")
            move = f"G53 G90 G1 X{plan.target_x:.4f} F{feed:g}"
            move_resp = response_text(send(move)).lower()
            moved = True
            log(f"移动: {move}")
            if "error:" in move_resp:
                report.detail = f"FAIL: 移动被拒绝 {move_resp.strip()[:120]}"
                log(report.detail)
                return False
            if not _wait_until(
                query, stop_wait, _is_moving_text, MOTION_START_TIMEOUT_SEC
            ):
                if halted():
                    stopped = True
                    report.detail = "STOPPED"
                    soft_stop()
                    return False
                fresh = query()
                if _is_alarm(fresh, merge_status(fresh)):
                    report.detail = f"FAIL: {_alarm_detail(fresh)}"
                else:
                    report.detail = "FAIL: 发出移动后未进入运动"
                log(report.detail)
                return False

            def start_another(origin: float) -> bool:
                """本段走完后换到相反方向，给后面的档位留运动时间。"""
                nonlocal segments, stopped, leg_dir
                opposite = "向左" if leg_dir == "向右" else "向右"
                nxt = plan_x_move(origin, distance, travel, prefer=opposite)
                log(nxt.detail)
                if not nxt.ok:
                    report.detail = f"FAIL: {nxt.detail}"
                    log(report.detail)
                    return False
                leg_dir = nxt.direction
                report.target_x = nxt.target_x
                cmd = f"G53 G90 G1 X{nxt.target_x:.4f} F{feed:g}"
                resp = response_text(send(cmd)).lower()
                log(f"移动: {cmd}")
                segments += 1
                if "error:" in resp:
                    report.detail = f"FAIL: 移动被拒绝 {resp.strip()[:120]}"
                    log(report.detail)
                    return False
                if not _wait_until(
                    query, stop_wait, _is_moving_text, MOTION_START_TIMEOUT_SEC
                ):
                    if halted():
                        stopped = True
                        report.detail = "STOPPED"
                        soft_stop()
                        return False
                    fresh = query()
                    if _is_alarm(fresh, merge_status(fresh)):
                        report.detail = f"FAIL: {_alarm_detail(fresh)}"
                    else:
                        report.detail = "FAIL: 发出移动后未进入运动"
                    log(report.detail)
                    return False
                return True

            def ensure_moving() -> bool:
                """不在运动中就换向再走。已经在走则直接返回。"""
                nonlocal stopped
                if halted():
                    stopped = True
                    report.detail = "STOPPED"
                    soft_stop()
                    return False
                fresh = query()
                if _is_alarm(fresh):
                    report.detail = f"FAIL: {_alarm_detail(fresh)}"
                    log(report.detail)
                    return False
                if _is_moving_text(fresh):
                    return True
                here = parse_mpos_x(merge_status(fresh))
                if here is None:
                    report.detail = "FAIL: 续走时读不到机械坐标 X"
                    log(report.detail)
                    return False
                log("本段已走完，换向继续")
                return start_another(here)

            for pct in pcts:
                if not ensure_moving():
                    if report.detail == "STOPPED":
                        stopped = True
                    return False
                expect_feed = feed * (pct / 100.0)
                payload = feed_override_realtime_byte(pct)
                changed_override = True
                started = time.monotonic()
                send(payload)
                log(f"实时进给倍率 {pct}% ({payload.hex()})")
                ok, reason = _wait_override_sample(
                    query,
                    stop_wait,
                    pct=pct,
                    expect_feed=expect_feed,
                )
                if reason == "STOPPED":
                    stopped = True
                    report.detail = "STOPPED"
                    soft_stop()
                    return False
                if not ok and "运动已结束" in reason:
                    if not ensure_moving():
                        if report.detail == "STOPPED":
                            stopped = True
                        return False
                    send(payload)
                    ok, reason = _wait_override_sample(
                        query,
                        stop_wait,
                        pct=pct,
                        expect_feed=expect_feed,
                    )
                    if reason == "STOPPED":
                        stopped = True
                        report.detail = "STOPPED"
                        soft_stop()
                        return False
                if not ok:
                    report.checks_fail += 1
                    report.detail = f"FAIL: {pct}% {reason}"
                    log(report.detail)
                    soft_stop()
                    return False
                report.checks_ok += 1
                log(f"  通过 {reason}")
                remain = OVERRIDE_HOLD_SEC - (time.monotonic() - started)
                if remain > 0 and stop_wait(remain):
                    stopped = True
                    report.detail = "STOPPED"
                    soft_stop()
                    return False

            timeout = _motion_timeout_sec(distance, feed, pcts)
            reached, end_text = _wait_idle(query, stop_wait, timeout)
            if halted() or end_text == "STOPPED":
                stopped = True
                report.detail = "STOPPED"
                soft_stop()
                return False
            if not reached:
                report.checks_fail += 1
                if _is_alarm(end_text):
                    report.detail = f"FAIL: {_alarm_detail(end_text)}"
                else:
                    report.detail = f"FAIL: 等待到位超时 {end_text}"
                log(report.detail)
                soft_stop()
                return False
            end_data = merge_status(end_text)
            if _is_alarm(end_text, end_data):
                report.checks_fail += 1
                report.detail = f"FAIL: {_alarm_detail(end_text)}"
                log(report.detail)
                return False
            end_x = parse_mpos_x(end_data)
            if end_x is None:
                report.checks_fail += 1
                report.detail = "FAIL: 到位后读不到机械坐标 X"
                log(report.detail)
                return False
            if segments == 1:
                err = abs(end_x - first_target)
                if err > POSITION_TOL_MM:
                    report.checks_fail += 1
                    report.detail = (
                        f"FAIL: 到位 X={end_x:.4f} 目标 {first_target:.4f} "
                        f"误差 {err:.3f} mm"
                    )
                    log(report.detail)
                    return False
                report.checks_ok += 1
                log(f"  到位 X={end_x:.4f} 误差 {err:.3f} mm")
            else:
                log(f"  换向后续走结束 X={end_x:.4f}")
            return True

        for index in range(1, cycle_count + 1):
            if not run_leg(outbound or None, f"第 {index}/{cycle_count} 次来回 · 去程"):
                return report
            back = "向左" if outbound == "向右" else "向右"
            if not run_leg(back, f"第 {index}/{cycle_count} 次来回 · 回程"):
                return report
        report.detail = "完成"
        return report
    except Exception as exc:
        report.detail = f"FAIL: {exc}"
        log(report.detail)
        if not stopped:
            soft_stop()
        return report
    finally:
        if changed_override:
            try:
                send(feed_override_realtime_byte(100))
                log("恢复进给倍率 100%")
            except Exception:
                pass
        log(report.summary())


def _parse_pct(raw: object) -> float | None:
    """解析百分比或进给数值，允许带 %。"""
    text = str(raw or "").strip().rstrip("%").strip()
    if not text:
        return None
    try:
        return float(text.split(",")[0].strip())
    except ValueError:
        return None


def _status_name(data: dict) -> str:
    """状态名小写。"""
    return str(data.get("status") or "").strip().lower()


def _is_idle(data: dict) -> bool:
    """Ready / Idle。"""
    return _status_name(data) in _IDLE_NAMES


def _is_moving_text(text: str) -> bool:
    """状态是否处于运动。"""
    data = merge_status(text)
    return _status_name(data) in _MOVING_NAMES


def _is_alarm(text: str, data: dict | None = None) -> bool:
    """状态或原文里出现 Alarm。"""
    name = _status_name(data or merge_status(text))
    if name.startswith("alarm"):
        return True
    return bool(re.search(r"<(?:Alarm|ALARM)\b", text or ""))


def _alarm_detail(text: str) -> str:
    """截一段报警状态，便于写进结果。"""
    match = re.search(r"<Alarm[^>]*>", text or "", flags=re.IGNORECASE)
    if match:
        return match.group(0)[:160]
    return "报警"


def _wait_until(query, stop_wait, predicate, timeout_sec: float) -> bool:
    """轮询直到条件成立。报警或停止返回 False。"""
    elapsed = 0.0
    step = 0.2
    while elapsed <= timeout_sec:
        if stop_wait(0):
            return False
        text = query()
        if _is_alarm(text):
            return False
        if predicate(text):
            return True
        if stop_wait(step):
            return False
        elapsed += step
    return False


def _wait_override_sample(
    query,
    stop_wait,
    *,
    pct: float,
    expect_feed: float,
) -> tuple[bool, str]:
    """在运动中等到倍率与实际进给同时落入容差。"""
    elapsed = 0.0
    step = 0.2
    last = "没有状态"
    tol = fs_tolerance(expect_feed)
    while elapsed <= OVERRIDE_SETTLE_SEC:
        if stop_wait(0):
            return False, "STOPPED"
        text = query()
        data = merge_status(text)
        if _is_alarm(text, data):
            return False, _alarm_detail(text)
        if _is_idle(data):
            return False, "运动已结束，来不及核对这一档倍率"
        if _status_name(data) in {"hold", "pause"}:
            return False, "运动被暂停"
        got_pct = parse_feed_override_pct(data)
        got_fs = parse_fs_feed(data)
        pct_ok = got_pct is not None and abs(got_pct - pct) <= OVERRIDE_PCT_TOL
        fs_ok = got_fs is not None and abs(got_fs - expect_feed) <= tol
        last = (
            f"FR/FB={got_pct if got_pct is not None else '—'} "
            f"FS={got_fs if got_fs is not None else '—'} "
            f"期望 {pct:g}% / {expect_feed:.0f} mm/min（±{tol:.0f}）"
        )
        if pct_ok and fs_ok and _is_moving_text(text):
            return True, last
        if stop_wait(step):
            return False, "STOPPED"
        elapsed += step
    return False, f"超时 {last}"


def _wait_idle(query, stop_wait, timeout_sec: float) -> tuple[bool, str]:
    """等到 Idle/Ready，返回 (是否到位, 末次状态或原因)。"""
    elapsed = 0.0
    step = 0.25
    last = ""
    while elapsed <= timeout_sec:
        if stop_wait(0):
            return False, "STOPPED"
        last = query()
        data = merge_status(last)
        if _is_alarm(last, data):
            return False, last
        if _is_idle(data):
            return True, last
        if stop_wait(step):
            return False, "STOPPED"
        elapsed += step
    snippet = (last or "").replace("\n", " ")[:120]
    return False, snippet or "无状态"


def _motion_timeout_sec(distance_mm: float, feed_mm_min: float, pcts: tuple[int, ...]) -> float:
    """按最慢一档倍率估算走完的等待上限。"""
    feed = max(feed_mm_min, 1.0)
    slow = min(pcts) / 100.0 if pcts else 0.5
    slow = max(slow, 0.2)
    seconds = (abs(distance_mm) / (feed * slow)) * 60.0
    return min(300.0, max(30.0, seconds * 2.0 + 10.0))
