"""主轴末端板 V1.0.50：松刀 26000 脉冲上限专项自检。

固件行为：松刀（M234 / 下降转到限位）时，不论松刀限位先触发或脉冲走满上限，
均应视为「已到达松刀限位」，主控 MS.CM 最终为 0，且不报 Alarm 23/29。

本模块只做发令与 MS/Alarm 判定；「脉冲上限路径」需台架屏蔽松刀限位，工具无法代劳。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from utils.spindle_principle_auto import parse_alarm_code

try:
    from common.ms_verify import ms_bit_label
except ImportError:
    def ms_bit_label(bit_index: int, value: int | None) -> str:  # type: ignore[misc]
        return f"MS.bit{bit_index}={value}"

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]
QueryStatusFn = Callable[[], str | None]
QueryMsBitFn = Callable[[int], int | None]
WaitMsBitFn = Callable[[int, tuple[int, ...], float], float]

CM_BIT = 28  # MS 位29 拉刀主轴，见 core.cnc4_protocol.DRAWBAR_SPINDLE_STATUS
UNCLAMP_PULSE_LIMIT = 26000
FAIL_ALARM_CODES = (23, 29)
TIGHT_COMMAND = "M233"
LOOSE_COMMAND = "M234"
# 耗时超过此阈值时，日志提示可能走了「脉冲上限」而非「限位先触发」
PULSE_PATH_ELAPSED_HINT_SEC = 15.0


@dataclass
class UnclampPulseLimitReport:
    """松刀脉冲上限自检结果。"""

    rows: list[tuple[str, str, str]] = field(default_factory=list)

    def add(self, name: str, ok: bool | None, detail: str) -> None:
        """追加一行 PASS/FAIL/SKIP。"""
        if ok is True:
            mark = "PASS"
        elif ok is False:
            mark = "FAIL"
        else:
            mark = "SKIP"
        self.rows.append((name, mark, detail))

    @property
    def ok(self) -> bool:
        """有 PASS 且无 FAIL 才算通过。"""
        return any(m == "PASS" for _, m, _ in self.rows) and not any(
            m == "FAIL" for _, m, _ in self.rows
        )

    def summary(self) -> str:
        """统计 PASS/FAIL/SKIP 并给出总评。"""
        p = sum(1 for _, m, _ in self.rows if m == "PASS")
        f = sum(1 for _, m, _ in self.rows if m == "FAIL")
        s = sum(1 for _, m, _ in self.rows if m == "SKIP")
        st = "OK" if self.ok else ("NG" if f else "SKIP")
        return f"{st} | 松刀26000上限 PASS {p} / FAIL {f} / SKIP {s}"


def _cm_label(query_ms_bit: QueryMsBitFn | None, bit: int = CM_BIT) -> str:
    """当前 MS.CM 可读说明。"""
    val = query_ms_bit(bit) if query_ms_bit is not None else None
    return ms_bit_label(bit, val)


def _wait_failed(elapsed: float, query_ms_bit: QueryMsBitFn | None) -> tuple[bool, str]:
    """解析 wait_ms_bit 返回值；-2 为限位/急停故障。"""
    if elapsed == -2.0:
        return True, f"故障态 {_cm_label(query_ms_bit)}"
    if elapsed < 0:
        return True, f"超时/停止（最后 {_cm_label(query_ms_bit)}）"
    return False, ""


def _check_alarm(
    query_status: QueryStatusFn | None,
    record: Callable[[str, bool | None, str], None],
    context: str,
) -> int | None:
    """查询当前 Alarm 码；23/29 记 FAIL 并返回码。"""
    if query_status is None:
        return None
    st = query_status() or ""
    alarm = parse_alarm_code(st)
    if alarm in FAIL_ALARM_CODES:
        record(
            f"{context} Alarm:{alarm}",
            False,
            f"出现 ALARM:{alarm}（松刀/换刀失败，不符合 V1.0.50 预期）",
        )
    return alarm


def run_unclamp_pulse_limit_auto(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn | None = None,
    query_ms_bit: QueryMsBitFn | None = None,
    wait_ms_bit: WaitMsBitFn | None = None,
    timeout_sec: float = 120.0,
    pulse_limit: int = UNCLAMP_PULSE_LIMIT,
    verify_round_trip: bool = True,
) -> UnclampPulseLimitReport:
    """紧刀 → 松刀等 CM=0 →（可选）再紧刀；全程不应 Alarm 23/29。"""
    report = UnclampPulseLimitReport()
    timeout_sec = max(30.0, min(float(timeout_sec), 300.0))
    pulse_limit = max(1, int(pulse_limit))

    def record(name: str, ok: bool | None, detail: str) -> None:
        """写日志并记入报告。"""
        report.add(name, ok, detail)
        mark = {True: "PASS", False: "FAIL", None: "SKIP"}[ok]
        log(f"  [{mark}] {name}: {detail}")

    def stopped() -> bool:
        """是否已请求停止。"""
        return bool(stop_wait(0))

    log(
        f"开始松刀 {pulse_limit} 脉冲上限自检（超时 {timeout_sec:.0f}s）；"
        "脉冲路径需台架屏蔽松刀限位"
    )
    log(f"  当前 {_cm_label(query_ms_bit)}")

    if stopped():
        record("用户停止", None, "启动前已停止")
        return report

    alarm = _check_alarm(query_status, record, "启动前")
    if alarm in FAIL_ALARM_CODES:
        return report

    # —— 1) 确保紧刀 ——
    cur = query_ms_bit(CM_BIT) if query_ms_bit is not None else None
    if cur != 1:
        log(f"── [1] 先发紧刀 {TIGHT_COMMAND}（当前 {_cm_label(query_ms_bit)}）──")
        send(TIGHT_COMMAND)
        if wait_ms_bit is not None:
            elapsed = wait_ms_bit(CM_BIT, (1,), 45.0)
            if stopped():
                record("紧刀到位", None, "用户停止")
                return report
            failed, reason = _wait_failed(elapsed, query_ms_bit)
            if failed:
                record("紧刀到位", False, reason)
                return report
            record("紧刀到位", True, f"MS.CM=1，耗时 {elapsed:.2f}s")
        else:
            record("紧刀到位", None, "无 wait_ms_bit，跳过等待")
    else:
        record("紧刀前置", True, "已处于 MS.CM=1(紧)")

    if stopped():
        return report

    alarm = _check_alarm(query_status, record, "紧刀后")
    if alarm in FAIL_ALARM_CODES:
        return report

    # —— 2) 松刀等 CM=0 ——
    log(f"── [2] 松刀 {LOOSE_COMMAND}，等待 MS.CM=0（上限 {pulse_limit} 脉冲语义）──")
    t0 = time.monotonic()
    send(LOOSE_COMMAND)
    elapsed = -1.0
    if wait_ms_bit is not None:
        elapsed = wait_ms_bit(CM_BIT, (0,), timeout_sec)
    if stopped():
        record("松刀到位", None, "用户停止")
        return report

    alarm = _check_alarm(query_status, record, "松刀后")
    if alarm in FAIL_ALARM_CODES:
        return report

    failed, reason = _wait_failed(elapsed, query_ms_bit)
    if failed:
        extra = (
            "；脉冲路径请确认已屏蔽限位且主轴末端板 ≥ V1.0.50"
            if elapsed < 0 and elapsed != -2.0
            else ""
        )
        record("松刀到位", False, reason + extra)
        return report

    path_hint = (
        "耗时较长，可能为脉冲走满上限路径"
        if elapsed >= PULSE_PATH_ELAPSED_HINT_SEC
        else "耗时较短，可能为限位先触发路径"
    )
    record(
        "松刀到位",
        True,
        f"MS.CM=0，耗时 {elapsed:.2f}s；{path_hint}（固件上限 {pulse_limit} 脉冲）",
    )

    # —— 3) 往返紧刀 ——
    if verify_round_trip and not stopped():
        log(f"── [3] 往返验证：再发紧刀 {TIGHT_COMMAND} ──")
        send(TIGHT_COMMAND)
        if wait_ms_bit is not None:
            elapsed2 = wait_ms_bit(CM_BIT, (1,), 45.0)
            if stopped():
                record("往返紧刀", None, "用户停止")
                return report
            failed, reason = _wait_failed(elapsed2, query_ms_bit)
            if failed:
                record("往返紧刀", False, reason)
                return report
            record("往返紧刀", True, f"MS.CM=1，耗时 {elapsed2:.2f}s")
        else:
            record("往返紧刀", None, "无 wait_ms_bit，跳过")

        alarm = _check_alarm(query_status, record, "往返紧刀后")
        if alarm in FAIL_ALARM_CODES:
            return report

    total = time.monotonic() - t0
    log(f"完成，松刀阶段总耗时约 {total:.1f}s")
    return report
