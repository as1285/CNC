"""专项测试：软限位开启后测 XYZ 行程内运动与超程报警。

流程：读 $$ → 确认 $22 → 必要时 $H → $20=1 → 各轴 G53 走到行程内目标
（应 Idle 且到位）→ 再发超出 $130–$132 的目标（应 Alarm 2，位置保留）。
与产测「XY 软限位撞击」不同：本项验证功能，不反复撞击。
"""

from __future__ import annotations

import re
import time
from typing import Callable

from utils.machine_profile import build_machine_profile, fallback_profile
from utils.peripheral_principle_common import (
    PrincipleReport,
    parse_alarm_code,
    record,
)

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]
QueryStatusFn = Callable[[], str | None]

_AXIS_INDEX = {"X": 0, "Y": 1, "Z": 2}
_POS_TOL_MM = 2.0


def axis_soft_limit_targets(
    travel: float, *, margin: float = 5.0, overshoot: float = 2.0
) -> dict[str, float]:
    """按负向行程算三个机械目标：行程内、安全点、超程。"""
    travel = abs(float(travel))
    if travel < 1.0:
        travel = 1.0
    margin = float(margin)
    overshoot = max(0.5, float(overshoot))
    max_margin = max(0.5, travel * 0.2)
    if margin < 0.5:
        margin = 0.5
    if margin > max_margin:
        margin = max_margin
    if travel <= margin + 1.0:
        margin = max(0.5, travel * 0.1)
    return {
        "travel": travel,
        "margin": margin,
        "overshoot_mm": overshoot,
        "in_range": -(travel - margin),
        "safe": -margin,
        "overshoot": -(travel + overshoot),
    }


def parse_mpos(text: str) -> list[float] | None:
    """从状态行解析 MPos 列表。"""
    m = re.search(r"MPos:([^|>\r\n]+)", text or "", re.IGNORECASE)
    if not m:
        return None
    parts = [p.strip() for p in m.group(1).split(",") if p.strip() != ""]
    try:
        return [float(p) for p in parts]
    except ValueError:
        return None


def parse_is_homed(text: str) -> bool | None:
    """从 ``|H:`` 解析是否已回零。"""
    m = re.search(r"\|H:(\d+)", text or "")
    if not m:
        return None
    return m.group(1) != "0"


def axis_mpos(coords: list[float] | None, axis: str) -> float | None:
    """取指定轴的机械坐标。"""
    if not coords:
        return None
    idx = _AXIS_INDEX.get((axis or "").upper(), -1)
    if idx < 0 or idx >= len(coords):
        return None
    return float(coords[idx])


def judge_in_range(actual: float | None, target: float, *, tol: float = _POS_TOL_MM) -> bool:
    """行程内运动是否走到目标附近。"""
    if actual is None:
        return False
    return abs(float(actual) - float(target)) <= float(tol)


def judge_overshoot(
    alarm_code: int | None,
    actual: float | None,
    *,
    overshoot_target: float,
    before: float | None,
    tol: float = _POS_TOL_MM,
) -> tuple[bool, str]:
    """超程应报 Alarm 2，且位置保留（未走到非法目标）。"""
    if alarm_code != 2:
        return False, f"期望 Alarm:2，实际 {alarm_code if alarm_code is not None else '无报警'}"
    if actual is None:
        return False, "Alarm:2 但未读到 MPos"
    if abs(float(actual) - float(overshoot_target)) <= float(tol):
        return False, f"已走到超程目标 {overshoot_target:.3f}，软限位未拦住"
    if before is not None and abs(float(actual) - float(before)) > float(tol):
        return (
            False,
            f"Alarm:2 但位置未保留 报警前={before:.3f} 报警后={actual:.3f}",
        )
    return True, f"Alarm:2 位置保留 {actual:.3f}"


def _status(query: QueryStatusFn) -> str:
    """安全查询状态行。"""
    try:
        return query() or ""
    except Exception as e:
        return f"__err__:{e}"


def _busy(text: str) -> bool:
    """状态行是否在运动/回零。"""
    low = (text or "").lower()
    return any(s in low for s in ("<homing", "<home", "<run", "<jog", "<moving", "<hold"))


def _idle(text: str) -> bool:
    """状态行是否 Idle/Ready。"""
    low = (text or "").lower()
    return "<ready" in low or "<idle" in low


def _wait_idle(
    query: QueryStatusFn, stop_wait: StopWaitFn, *, timeout: float, allow_no_busy: bool = False
) -> tuple[bool, str]:
    """等到曾忙碌再回到 Idle；遇非 2 号报警则失败。"""
    t0 = time.time()
    saw_busy = False
    last = ""
    while time.time() - t0 < timeout:
        if stop_wait(0):
            return False, "已停止"
        last = _status(query)
        code = parse_alarm_code(last)
        if code is not None:
            return False, f"Alarm:{code}"
        if _busy(last):
            saw_busy = True
        if _idle(last) and (saw_busy or allow_no_busy):
            return True, "Idle/Ready"
        if stop_wait(0.2):
            return False, "已停止"
    return False, f"等待 Idle 超时（{last[:80] if last else '无状态'}）"


def _wait_alarm2(
    query: QueryStatusFn, stop_wait: StopWaitFn, *, timeout: float, first: str = ""
) -> tuple[int | None, str]:
    """等到 Alarm 2 或其它报警。返回 (alarm_code, 状态文本)。"""
    last = first or ""
    code = parse_alarm_code(last)
    if code is not None:
        return code, last
    t0 = time.time()
    while time.time() - t0 < timeout:
        if stop_wait(0):
            return None, "已停止"
        last = _status(query)
        code = parse_alarm_code(last)
        if code is not None:
            return code, last
        if stop_wait(0.15):
            return None, "已停止"
    return None, last


def _rx_text(response) -> str:
    """把回包转成文本。"""
    if response is None:
        return ""
    if isinstance(response, (bytes, bytearray)):
        return bytes(response).decode("utf-8", errors="replace")
    return str(response)


def run_soft_limit_motion_auto(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    axes: tuple[str, ...] = ("X", "Y", "Z"),
    feed: float = 1000.0,
    margin: float = 5.0,
    overshoot: float = 2.0,
    restore_soft_limit: bool = True,
    home_if_needed: bool = True,
    pos_tol: float = _POS_TOL_MM,
    move_timeout: float = 90.0,
    alarm_timeout: float = 8.0,
) -> PrincipleReport:
    """跑软限位功能测，返回 PASS/FAIL 报告。"""
    report = PrincipleReport(title="软限位功能测")
    picked = tuple(ax for ax in axes if ax.upper() in _AXIS_INDEX)
    if not picked:
        record(report, log, "轴选择", False, "未选择 X/Y/Z")
        return report

    log("读 $$ 取 $20/$22/$130–$132")
    dollar = _rx_text(send("$$"))
    profile = build_machine_profile(dollar_text=dollar or None)
    if not profile.settings:
        profile = fallback_profile()
        log(f"  $$ 无有效参数，改用默认行程 {profile.summary()}")
    else:
        log(f"  {profile.summary()}")

    s20 = float(profile.settings.get(20) or 0.0)
    s22 = float(profile.settings.get(22) or 0.0)
    if s22 < 0.5:
        record(report, log, "$22回零使能", False, "$22=0，开启软限位会 error:10，请先 $22=1")
        return report
    record(report, log, "$22回零使能", True, "$22=1")

    st = _status(query_status)
    homed = parse_is_homed(st)
    if homed is False or (homed is None and home_if_needed):
        if not home_if_needed:
            record(report, log, "已回零", False, "未回零且不允许自动 $H")
            return report
        log("未回零，先 $H")
        send("$H")
        ok, detail = _wait_idle(query_status, stop_wait, timeout=180.0)
        if not ok:
            record(report, log, "自动回零", False, detail)
            return report
        st = _status(query_status)
        homed = parse_is_homed(st)
        if homed is False:
            record(report, log, "自动回零", False, " $H 后仍 |H:0")
            return report
        record(report, log, "自动回零", True, "已 $H")
    else:
        record(report, log, "已回零", True, "|H:1" if homed else "状态行无 |H:，继续")

    log("开启软限位 $20=1")
    send("$20=1")
    if stop_wait(0.2):
        record(report, log, "$20=1", None, "已停止")
        return report
    record(report, log, "$20=1", True, "已下发")

    feed = max(50.0, min(float(feed), 5000.0))
    try:
        for axis in picked:
            if stop_wait(0):
                record(report, log, f"{axis}轴", None, "已停止")
                break
            travel = profile.travel_mm(axis)
            tgt = axis_soft_limit_targets(travel, margin=margin, overshoot=overshoot)
            log(
                f"{axis} 行程={tgt['travel']:g} 行程内={tgt['in_range']:.3f} "
                f"超程={tgt['overshoot']:.3f} F={feed:g}"
            )

            in_cmd = f"G53 G90 G21 G1 {axis}{tgt['in_range']:.3f} F{feed:g}"
            log(f"  行程内: {in_cmd}")
            send(in_cmd)
            ok, detail = _wait_idle(query_status, stop_wait, timeout=move_timeout)
            st = _status(query_status)
            actual = axis_mpos(parse_mpos(st), axis)
            if not ok:
                record(report, log, f"{axis}行程内运动", False, detail)
                send("$X")
                continue
            if not judge_in_range(actual, tgt["in_range"], tol=pos_tol):
                record(
                    report,
                    log,
                    f"{axis}行程内运动",
                    False,
                    f"目标 {tgt['in_range']:.3f} 实际 {actual if actual is not None else '—'}",
                )
                continue
            record(
                report,
                log,
                f"{axis}行程内运动",
                True,
                f"到位 {actual:.3f}（目标 {tgt['in_range']:.3f}）",
            )

            safe_cmd = f"G53 G90 G21 G1 {axis}{tgt['safe']:.3f} F{feed:g}"
            log(f"  回到安全点: {safe_cmd}")
            send(safe_cmd)
            ok, detail = _wait_idle(
                query_status, stop_wait, timeout=move_timeout, allow_no_busy=True
            )
            if not ok:
                record(report, log, f"{axis}回安全点", False, detail)
                send("$X")
                continue
            st = _status(query_status)
            before = axis_mpos(parse_mpos(st), axis)

            over_cmd = f"G53 G90 G21 G1 {axis}{tgt['overshoot']:.3f} F{feed:g}"
            log(f"  超程: {over_cmd}")
            first = _rx_text(send(over_cmd))
            code, alarm_st = _wait_alarm2(
                query_status, stop_wait, timeout=alarm_timeout, first=first
            )
            st = alarm_st if parse_mpos(alarm_st or "") else _status(query_status)
            after = axis_mpos(parse_mpos(st), axis)
            ok, why = judge_overshoot(
                code,
                after,
                overshoot_target=tgt["overshoot"],
                before=before,
                tol=pos_tol,
            )
            record(report, log, f"{axis}超程软限位", ok, why)
            send("$X")
            if stop_wait(0.3):
                break
            send(safe_cmd)
            _wait_idle(query_status, stop_wait, timeout=move_timeout, allow_no_busy=True)
    finally:
        if restore_soft_limit and s20 < 0.5:
            log("恢复 $20=0")
            try:
                send("$X")
                send("$20=0")
            except Exception:
                pass
            record(report, log, "恢复$20", True, "已写回 $20=0")
        elif not restore_soft_limit:
            record(report, log, "恢复$20", None, "保持 $20=1")

    return report
