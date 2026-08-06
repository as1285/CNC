"""5.3 换刀分支（feature/5.3v-new-change-tool 等）关键路径回归。

覆盖其它分支近期 BUG：换刀中外设互锁、新回零回抽(+2mm)/$27、
松刀门控 Alarm:23、刀库门与主轴停转等可自动化部分。
"""

from __future__ import annotations

import re
import time
from typing import Callable

from utils.machine_profile import build_machine_profile, fallback_profile
from utils.peripheral_principle_common import (
    MS_CM,
    PrincipleReport,
    parse_alarm_code,
    record,
    send_log,
)

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]
QueryStatusFn = Callable[[], str | None]
QueryMsBitFn = Callable[[int], int | None]
WaitMsBitFn = Callable[[int, tuple[int, ...], float], float]


def _status(query: QueryStatusFn) -> str:
    try:
        return query() or ""
    except Exception as e:
        return f"__err__:{e}"


def _busy(text: str) -> bool:
    low = (text or "").lower()
    return any(
        s in low
        for s in ("<homing", "<run", "<jog", "<moving", "<hold", "<check")
    )


def _idle(text: str) -> bool:
    low = (text or "").lower()
    return "<ready" in low or "<idle" in low


def _wait_idle(
    query: QueryStatusFn, stop_wait: StopWaitFn, *, timeout: float = 180.0
) -> tuple[bool, str]:
    t0 = time.time()
    saw_busy = False
    while time.time() - t0 < timeout:
        if stop_wait(0):
            return False, "已停止"
        st = _status(query)
        if parse_alarm_code(st) is not None and "alarm:23" not in st.lower():
            # Alarm:23 在松刀门控用例里是期望；其它报警视为失败
            code = parse_alarm_code(st)
            if code not in (None, 23):
                return False, f"Alarm:{code}"
        if _busy(st):
            saw_busy = True
        if _idle(st) and (saw_busy or time.time() - t0 > 1.0):
            return True, "Idle/Ready"
        if stop_wait(0.25):
            return False, "已停止"
    return False, "等待 Idle 超时"


def _parse_mpos_abs(text: str, axis: str) -> float | None:
    m = re.search(r"MPos:([^|>\r\n]+)", text or "", re.IGNORECASE)
    if not m:
        return None
    parts = [p.strip() for p in m.group(1).split(",") if p.strip() != ""]
    idx = {"X": 0, "Y": 1, "Z": 2, "A": 3}.get(axis.upper())
    if idx is None or idx >= len(parts):
        return None
    try:
        return abs(float(parts[idx]))
    except ValueError:
        return None


def run_toolchange_interlock(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    tool_no: int = 2,
) -> PrincipleReport:
    """换刀过程中注入喷淋/松刀/主轴指令，验证流程不卡死且可收尾。"""
    report = PrincipleReport(title="5.3换刀过程互锁")
    tool_no = max(1, min(int(tool_no), 5))
    log(f"开始 [{report.title}] T{tool_no} 过程中注入 M7/喷气/M234/M03")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.4):
        record(report, log, "流程", None, "已停止")
        return report
    send_log(send, log, "紧刀", "M233")
    stop_wait(1.0)

    send_log(send, log, "换刀", f"T{tool_no}")
    # 等待进入忙态或直接开始注入
    injected = 0
    t0 = time.time()
    while time.time() - t0 < 8.0:
        if stop_wait(0):
            record(report, log, "流程", None, "已停止")
            return report
        st = _status(query_status)
        if _busy(st) or time.time() - t0 > 1.2:
            break
        stop_wait(0.2)

    probes: list[tuple[str, str | bytes]] = [
        ("喷淋M7", "M7"),
        ("实时喷淋", bytes([0xB8])),
        ("松刀M234", "M234"),
        ("主轴M03", "M03 S1000"),
    ]
    for label, cmd in probes:
        if stop_wait(0):
            break
        send_log(send, log, f"互锁注入-{label}", cmd)
        injected += 1
        stop_wait(0.25)

    record(report, log, "互锁指令已注入", injected >= 3, f"注入 {injected} 条")
    ok, detail = _wait_idle(query_status, stop_wait, timeout=180.0)
    record(report, log, "换刀后回到 Idle", ok, detail)
    # 收尾：停轴、关喷淋、紧刀
    for cmd in ("M05", "M9", "M233", "$X"):
        try:
            send(cmd)
        except Exception:
            pass
        stop_wait(0.2)
    st = _status(query_status)
    alarm = parse_alarm_code(st)
    if alarm is not None and alarm not in (0,):
        # 换刀失败类报警记 FAIL；若已 Idle 且无严重码则通过
        if not ok:
            record(report, log, "无致命Alarm", False, f"Alarm:{alarm}")
        else:
            record(report, log, "收尾状态", None, f"Idle 但见 Alarm:{alarm}")
    else:
        record(report, log, "收尾无Alarm", True, "ok")
    log(report.summary())
    return report


def run_pulloff_suite(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    axis: str = "Z",
    mode: str = "plus2",
    tol: float = 1.0,
    feed: float = 50.0,
) -> PrincipleReport:
    """单轴回零后慢速撞限位，按 $27 或 +2mm 判定（5.3 新回零逻辑默认 plus2）。"""
    report = PrincipleReport(title="新回零回抽验证")
    axis = (axis or "Z").upper()
    if axis not in ("X", "Y", "Z"):
        axis = "Z"
    log(f"开始 [{report.title}] 轴={axis} 模式={mode}")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report

    send_log(send, log, "读$$", "$$")
    stop_wait(1.0)
    dollar = _status(query_status)
    send_log(send, log, "读$V", "$V")
    stop_wait(0.6)
    ver = _status(query_status)
    profile = build_machine_profile(dollar_text=dollar, version_text=ver)
    if not profile.settings:
        profile = fallback_profile()
    expect, note = profile.pulloff_expect_mm(mode=mode)
    record(report, log, "期望回抽", True, f"{note} → {expect:g}±{tol:g}")

    cmd = {"X": "$HX", "Y": "$HY", "Z": "$HZ"}[axis]
    send_log(send, log, "回零", cmd)
    ok, detail = _wait_idle(query_status, stop_wait, timeout=180.0)
    record(report, log, f"{cmd} Idle", ok, detail)
    if not ok:
        log(report.summary())
        return report

    geom = profile.axis_geometry(axis, expect_mm=expect, tol_mm=tol)
    target = geom["probe"]
    send_log(send, log, "逼近限位", f"G53 G90 G21 G1 {axis}{target:g} F{feed:g}")
    hit_pos = None
    t0 = time.time()
    while time.time() - t0 < 90.0:
        if stop_wait(0):
            record(report, log, "流程", None, "已停止")
            return report
        st = _status(query_status)
        if parse_alarm_code(st) == 1 or "<alarm" in st.lower():
            hit_pos = _parse_mpos_abs(st, axis)
            break
        if _idle(st) and time.time() - t0 > 2.0:
            record(report, log, "撞限位", False, "未触发硬限位即停稳")
            try:
                send("$X")
            except Exception:
                pass
            log(report.summary())
            return report
        stop_wait(0.25)

    try:
        send("$X")
    except Exception:
        pass
    stop_wait(0.3)
    # 只退让到脱离限位即可；勿回行程中点（Z 半行程下移途中可能撞刀库/工件）
    retract = geom["retract"]
    retract_feed = geom["retract_feed"]
    send_log(
        send, log, "退让脱离限位", f"G53 G90 G21 G1 {axis}{retract:g} F{retract_feed:g}"
    )
    _wait_idle(query_status, stop_wait, timeout=60.0)

    if hit_pos is None:
        record(report, log, "撞限位|MPos|", False, "未解析到触发坐标")
    else:
        lo, hi = expect - tol, expect + tol
        ok_span = lo <= hit_pos <= hi
        record(
            report,
            log,
            f"|MPos|≈期望",
            ok_span,
            f"|MPos|={hit_pos:.4f} 期望={expect:g}±{tol:g}",
        )
    log(report.summary())
    return report


def run_spindle_gate_alarm23(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    wait_ms_bit: WaitMsBitFn | None = None,
    query_ms_bit: QueryMsBitFn | None = None,
) -> PrincipleReport:
    """松刀后 M03 应 Alarm:23（5.3/主轴门控）。"""
    report = PrincipleReport(title="松刀门控Alarm23")
    log(f"开始 [{report.title}]")
    send_log(send, log, "解锁", "$X")
    stop_wait(0.3)
    send_log(send, log, "松刀", "M234")
    if wait_ms_bit is not None:
        t = wait_ms_bit(MS_CM, (0, 2), 45.0)
        record(
            report,
            log,
            "松刀到位",
            t >= 0 or query_ms_bit is None,
            f"{t:.2f}s" if t >= 0 else "超时/无CM",
        )
    else:
        stop_wait(2.0)
    send_log(send, log, "松刀态M03", "M03 S2000")
    alarm = None
    for _ in range(24):
        if stop_wait(0.25):
            break
        alarm = parse_alarm_code(_status(query_status))
        if alarm == 23:
            break
    record(
        report,
        log,
        "M03→Alarm:23",
        alarm == 23,
        f"got={alarm}",
    )
    for cmd in ("M05", "$X", "M233"):
        try:
            send(cmd)
        except Exception:
            pass
        stop_wait(0.3)
    log(report.summary())
    return report
