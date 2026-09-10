"""小屏 WiFi / gRPC 连断稳定性：反复断开、重连，再发探测指令核对数据通道。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from core.wifi_wire import format_wifi_response_text
from utils.peripheral_principle_common import (
    LogFn,
    PrincipleReport,
    SendFn,
    StopWaitFn,
    record,
)

ConnectFn = Callable[[], tuple[bool, str]]
DisconnectFn = Callable[[], tuple[bool, str]]
ConnectedFn = Callable[[], bool]

DEFAULT_PROBE_COMMANDS = "?, $I"


@dataclass
class WifiCycleResult:
    """单轮连断 + 通信结果。"""

    cycle: int
    disconnect_ok: bool | None
    disconnect_ms: float
    disconnect_detail: str
    connect_ok: bool
    connect_ms: float
    connect_detail: str
    comm_ok: bool
    comm_ms: float
    comm_detail: str

    @property
    def ok(self) -> bool:
        """断开未失败且连接、通信都成功。"""
        return self.disconnect_ok is not False and self.connect_ok and self.comm_ok


@dataclass
class WifiStabilityStats:
    """整轮连断测试计数与耗时。"""

    cycles_planned: int = 0
    cycles_done: int = 0
    connect_ok: int = 0
    connect_fail: int = 0
    comm_ok: int = 0
    comm_fail: int = 0
    disconnect_ok: int = 0
    disconnect_fail: int = 0
    connect_ms: list[float] = field(default_factory=list)
    comm_ms: list[float] = field(default_factory=list)
    results: list[WifiCycleResult] = field(default_factory=list)

    def add_cycle(self, row: WifiCycleResult) -> None:
        """累计一轮结果。"""
        self.cycles_done += 1
        self.results.append(row)
        if row.connect_ok:
            self.connect_ok += 1
            self.connect_ms.append(row.connect_ms)
        else:
            self.connect_fail += 1
        if row.comm_ok:
            self.comm_ok += 1
            self.comm_ms.append(row.comm_ms)
        else:
            self.comm_fail += 1
        if row.disconnect_ok is True:
            self.disconnect_ok += 1
        elif row.disconnect_ok is False:
            self.disconnect_fail += 1

    def headline(self) -> str:
        """一行汇总：成功率与耗时区间。"""
        done = max(0, self.cycles_done)
        return (
            f"完成 {done}/{self.cycles_planned}  "
            f"连接 {self.connect_ok}/{done}  "
            f"通信 {self.comm_ok}/{done}  "
            f"断开 {self.disconnect_ok}  "
            f"连接耗时 {_ms_span(self.connect_ms)}  "
            f"通信 {_ms_span(self.comm_ms)}"
        )


def _ms_span(values: list[float]) -> str:
    """耗时列表格式化为 min~max (均 avg)。"""
    if not values:
        return "—"
    lo = min(values)
    hi = max(values)
    avg = sum(values) / len(values)
    return f"{lo:.0f}~{hi:.0f}ms (均 {avg:.0f})"


def parse_probe_commands(text: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """把「?, $I」或空白/逗号分隔文本拆成探测指令列表。"""
    if isinstance(text, (list, tuple)):
        return [str(x).strip() for x in text if str(x).strip()]
    parts: list[str] = []
    raw = str(text or "").replace("，", ",").replace(";", ",")
    for chunk in raw.split(","):
        for tok in chunk.split():
            item = tok.strip()
            if item:
                parts.append(item)
    return parts or ["?"]


def preview_comm_response(raw: object, *, max_chars: int = 80) -> str:
    """把 send_command 回包压成一行预览。"""
    if raw is None:
        return ""
    if isinstance(raw, dict):
        text = str(raw.get("payload_text") or "").strip()
        if text:
            return text.replace("\n", " ")[:max_chars]
        blob = raw.get("raw")
        if isinstance(blob, (bytes, bytearray)) and blob:
            return format_wifi_response_text(bytes(blob), max_chars=max_chars).replace(
                "\n", " "
            )[:max_chars]
        return ""
    if isinstance(raw, (bytes, bytearray)):
        if not raw:
            return ""
        return format_wifi_response_text(bytes(raw), max_chars=max_chars).replace(
            "\n", " "
        )[:max_chars]
    return str(raw).strip().replace("\n", " ")[:max_chars]


def comm_response_ok(raw: object) -> tuple[bool, str]:
    """只要链路带回非空应答即视为通信成功（含 error:N，说明小屏已转发）。"""
    if raw is None:
        return False, "无回包"
    if isinstance(raw, tuple) and raw:
        sent_ok = raw[0]
        info = raw[1] if len(raw) > 1 else None
        if not sent_ok:
            preview = preview_comm_response(info) or str(info or "发送失败")
            return False, preview[:80]
        raw = info
    if isinstance(raw, dict):
        preview = preview_comm_response(raw)
        if preview:
            return True, preview
        frames = raw.get("frames") or []
        if frames:
            return True, f"frames={len(frames)}"
        return False, "回包为空"
    if isinstance(raw, (bytes, bytearray)):
        if not raw:
            return False, "空字节"
        return True, preview_comm_response(raw) or f"{len(raw)}B"
    text = str(raw).strip()
    if not text:
        return False, "空文本"
    return True, text.replace("\n", " ")[:80]


def _elapsed_ms(t0: float, clock: Callable[[], float]) -> float:
    """单调时钟差值，毫秒。"""
    return max(0.0, (clock() - t0) * 1000.0)


def _notify_cycle(
    callback: Callable[[WifiStabilityStats], None] | None,
    stats: WifiStabilityStats,
) -> None:
    """每轮结束通知 UI；回调异常不影响后续轮次。"""
    if callback is None:
        return
    try:
        callback(stats)
    except Exception:
        pass


def run_wifi_connection_stability(
    *,
    connect: ConnectFn,
    disconnect: DisconnectFn,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    is_connected: ConnectedFn | None = None,
    cycles: int = 20,
    disconnect_hold_sec: float = 2.0,
    settle_sec: float = 0.5,
    interval_sec: float = 1.0,
    probe_commands: str | list[str] | tuple[str, ...] | None = DEFAULT_PROBE_COMMANDS,
    fail_fast: bool = False,
    keep_connected: bool = True,
    clock: Callable[[], float] | None = None,
    on_cycle_done: Callable[[WifiStabilityStats], None] | None = None,
) -> tuple[PrincipleReport, WifiStabilityStats]:
    """
    每轮：若已连接则断开并等待 → 重连 → 稳定片刻 → 按探测指令发令核对回包。

    ``connect`` / ``disconnect`` 由调用方注入（真机走 ``SerialCommunication``）。
    ``clock`` 仅供自测注入假时钟；默认 ``time.monotonic``。
    """
    import time as _time

    mono = clock or _time.monotonic
    report = PrincipleReport(title="小屏 WiFi 连断稳定性")
    planned = max(1, int(cycles))
    hold = max(0.0, float(disconnect_hold_sec))
    settle = max(0.0, float(settle_sec))
    gap = max(0.0, float(interval_sec))
    probes = parse_probe_commands(probe_commands)
    stats = WifiStabilityStats(cycles_planned=planned)
    log(
        f"开始 [{report.title}] {planned} 轮：断开保持 {hold:g}s，"
        f"连接后稳定 {settle:g}s，轮间隔 {gap:g}s，探测 {probes}"
        f"{'，失败即停' if fail_fast else ''}"
    )

    def _connected() -> bool:
        if is_connected is None:
            return False
        try:
            return bool(is_connected())
        except Exception:
            return False

    for n in range(1, planned + 1):
        if stop_wait(0):
            record(report, log, "流程", None, "已停止")
            break
        log(f"—— 第 {n}/{planned} 轮 ——")

        disc_ok: bool | None = None
        disc_ms = 0.0
        disc_detail = "已断开，跳过"
        if _connected():
            t0 = mono()
            try:
                ok, msg = disconnect()
            except Exception as exc:
                ok, msg = False, str(exc)
            disc_ms = _elapsed_ms(t0, mono)
            disc_ok = bool(ok)
            disc_detail = f"{msg} ({disc_ms:.0f}ms)"
            log(f"  断开: {disc_detail}")
            if disc_ok and hold > 0 and stop_wait(hold):
                record(report, log, "流程", None, "已停止")
                break
        else:
            log(f"  断开: {disc_detail}")

        if disc_ok is False:
            record(report, log, f"第{n}轮断开", False, disc_detail)
            row = WifiCycleResult(
                n, disc_ok, disc_ms, disc_detail, False, 0.0, "未连接", False, 0.0, "未连接"
            )
            stats.add_cycle(row)
            _notify_cycle(on_cycle_done, stats)
            if fail_fast:
                log("失败即停")
                break
            if n < planned and stop_wait(gap):
                record(report, log, "流程", None, "已停止")
                break
            continue

        t0 = mono()
        try:
            cok, cmsg = connect()
        except Exception as exc:
            cok, cmsg = False, str(exc)
        connect_ms = _elapsed_ms(t0, mono)
        connect_ok = bool(cok)
        connect_detail = f"{cmsg} ({connect_ms:.0f}ms)"
        log(f"  连接: {connect_detail}")
        if not connect_ok:
            record(report, log, f"第{n}轮连接", False, connect_detail)
            stats.add_cycle(
                WifiCycleResult(
                    n,
                    disc_ok,
                    disc_ms,
                    disc_detail,
                    False,
                    connect_ms,
                    connect_detail,
                    False,
                    0.0,
                    "未连接，跳过通信",
                )
            )
            _notify_cycle(on_cycle_done, stats)
            if fail_fast:
                log("失败即停")
                break
            if n < planned and stop_wait(gap):
                record(report, log, "流程", None, "已停止")
                break
            continue

        if settle > 0 and stop_wait(settle):
            record(report, log, "流程", None, "已停止")
            break

        comm_ok = True
        comm_parts: list[str] = []
        t_comm = mono()
        stopped_mid_comm = False
        for cmd in probes:
            if stop_wait(0):
                stopped_mid_comm = True
                break
            try:
                raw = send(cmd)
            except Exception as exc:
                comm_ok = False
                comm_parts.append(f"{cmd}: {exc}")
                break
            ok, preview = comm_response_ok(raw)
            comm_parts.append(f"{cmd}→{preview}")
            if not ok:
                comm_ok = False
                break
        if stopped_mid_comm:
            record(report, log, "流程", None, "已停止")
            break
        comm_ms = _elapsed_ms(t_comm, mono)
        comm_detail = f"{'; '.join(comm_parts)} ({comm_ms:.0f}ms)"
        row = WifiCycleResult(
            n,
            disc_ok,
            disc_ms,
            disc_detail,
            True,
            connect_ms,
            connect_detail,
            comm_ok,
            comm_ms,
            comm_detail,
        )
        stats.add_cycle(row)
        _notify_cycle(on_cycle_done, stats)
        record(
            report,
            log,
            f"第{n}轮",
            row.ok,
            f"连{connect_ms:.0f}ms 通{comm_ms:.0f}ms {comm_detail}",
        )
        if not row.ok and fail_fast:
            log("失败即停")
            break
        if n < planned and stop_wait(gap):
            record(report, log, "流程", None, "已停止")
            break

    if not keep_connected and _connected():
        try:
            ok, msg = disconnect()
            log(f"结束后断开: {msg}" if ok else f"结束后断开失败: {msg}")
        except Exception as exc:
            log(f"结束后断开失败: {exc}")

    if stats.cycles_done:
        record(
            report,
            log,
            "连接成功率",
            stats.connect_fail == 0,
            f"{stats.connect_ok}/{stats.cycles_done}  {_ms_span(stats.connect_ms)}",
        )
        record(
            report,
            log,
            "通信成功率",
            stats.comm_fail == 0,
            f"{stats.comm_ok}/{stats.cycles_done}  {_ms_span(stats.comm_ms)}",
        )
        if stats.disconnect_fail:
            record(
                report,
                log,
                "断开成功率",
                False,
                f"失败 {stats.disconnect_fail} 次",
            )
    else:
        stopped = any(name == "流程" and mark == "SKIP" for name, mark, _ in report.rows)
        if not stopped:
            record(report, log, "采样", False, "未完成任何一轮")

    log(stats.headline())
    log(report.summary())
    return report, stats
