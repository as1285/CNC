"""RFID 自动写入 → ``$A`` 读回 → 字段校验（对照写入参数）。"""

from __future__ import annotations

from typing import Callable

from core.controllers import (
    build_rfid_write_command,
    rfid_profile_to_read_row,
    rfid_rows_match,
)
from core.tool_data_format import parse_tool_data_matrix
from utils.peripheral_principle_common import (
    PrincipleReport,
    record,
    send_log,
)

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]

_DEFAULT_PROFILE: dict[str, str] = {
    "type": "1",
    "coating": "1",
    "angle": "90",
    "blade_diameter": "3.175",
    "hilt_diameter": "3.175",
    "shoulder_diameter": "3.175",
    "pitch": "0.5",
    "blade_length": "10",
    "shoulder_length": "20",
    "overall": "50",
    "flutes": "3",
    "use_time": "6000",
}


def _resp_text(resp: object) -> str:
    """把 $A 等回包转成可解析文本。"""
    if resp is None:
        return ""
    if isinstance(resp, (bytes, bytearray)):
        from core.wifi_wire import format_wifi_response_text

        text = format_wifi_response_text(bytes(resp)) or ""
        if text.strip():
            return text
        return bytes(resp).decode("utf-8", errors="replace")
    return str(resp)


def _default_profile() -> dict[str, str]:
    """返回默认 RFID 写入字段副本。"""
    return dict(_DEFAULT_PROFILE)


def run_rfid_write_verify(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    tool_no: int = 1,
    profile: dict[str, str] | None = None,
    write_command: str | None = None,
    rounds: int = 1,
    reads_per_round: int = 3,
    write_settle_sec: float = 2.0,
    read_gap_sec: float = 0.4,
) -> PrincipleReport:
    """写入当前刀参数后 ``$A`` 读回，校验对应刀位字段与写入一致。"""
    report = PrincipleReport(title="RFID写入读回校验")
    tool_no = max(1, min(int(tool_no), 5))
    rounds = max(1, int(rounds))
    reads_per_round = max(1, int(reads_per_round))
    prof = dict(profile or _default_profile())
    expected = rfid_profile_to_read_row(prof)
    write_cmd = (write_command or "").strip() or build_rfid_write_command(tool_no, prof)

    log(
        f"开始 [{report.title}] T{tool_no} 轮数={rounds} "
        f"每轮读={reads_per_round} 指令={write_cmd}"
    )
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report

    for rnd in range(1, rounds + 1):
        if stop_wait(0):
            record(report, log, "流程", None, "已停止")
            return report
        log(f"—— 第 {rnd}/{rounds} 轮 ——")
        send_log(send, log, f"当前刀号$200", f"$200={tool_no}")
        if stop_wait(0.35):
            record(report, log, "流程", None, "已停止")
            return report
        send_log(send, log, f"写入T{tool_no}", write_cmd)
        if stop_wait(write_settle_sec):
            record(report, log, "流程", None, "已停止")
            return report
        record(report, log, f"R{rnd} 写入已发", True, write_cmd)

        ok_reads = 0
        for ri in range(1, reads_per_round + 1):
            if stop_wait(0):
                record(report, log, "流程", None, "已停止")
                return report
            resp = send("$A")
            text = _resp_text(resp)
            matrix = parse_tool_data_matrix(resp)
            if matrix is None:
                matrix = parse_tool_data_matrix(text)
            if matrix is None or len(matrix) < tool_no:
                record(
                    report,
                    log,
                    f"R{rnd} 读{ri}/$A",
                    False,
                    f"未解析到 toolData（len={len(matrix) if matrix else 0}）",
                )
            else:
                actual = matrix[tool_no - 1]
                matched = rfid_rows_match(actual, expected)
                if matched:
                    ok_reads += 1
                record(
                    report,
                    log,
                    f"R{rnd} 读{ri} T{tool_no}",
                    matched,
                    f"期望={expected} 实际={actual}",
                )
            if stop_wait(read_gap_sec):
                record(report, log, "流程", None, "已停止")
                return report

        record(
            report,
            log,
            f"R{rnd} 读回汇总",
            ok_reads == reads_per_round,
            f"{ok_reads}/{reads_per_round}",
        )

    log(report.summary())
    return report
