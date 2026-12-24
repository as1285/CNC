"""5.3 换刀分支关键路径：换刀过程中注入外设指令，确认流程能收尾。"""

from __future__ import annotations

import time
from typing import Callable

from utils.peripheral_principle_common import (
    PrincipleReport,
    parse_alarm_code,
    record,
    send_log,
)

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]
QueryStatusFn = Callable[[], str | None]


def _status(query: QueryStatusFn) -> str:
    """安全调用状态查询，异常时返回错误标记文本。"""
    try:
        return query() or ""
    except Exception as e:
        return f"__err__:{e}"


def _busy(text: str) -> bool:
    """状态行是否处于回零/运动等忙碌态。"""
    low = (text or "").lower()
    return any(
        s in low
        for s in ("<homing", "<run", "<jog", "<moving", "<hold", "<check")
    )


def _idle(text: str) -> bool:
    """状态行是否 Idle/Ready。"""
    low = (text or "").lower()
    return "<ready" in low or "<idle" in low


def _wait_idle(
    query: QueryStatusFn, stop_wait: StopWaitFn, *, timeout: float = 180.0
) -> tuple[bool, str]:
    """等到曾忙碌再回到 Idle；Alarm:23 可忽略。"""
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

    from utils.tool_change_cmd import tool_change_command

    send_log(send, log, "换刀", tool_change_command(tool_no))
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
