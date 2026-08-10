"""$PL 子模块通信丢包率：多次采样并检查稳定性。"""

from __future__ import annotations

from core.packet_loss_pl import (
    PL_EXPECTED_MODULES,
    PacketLossModuleStat,
    format_pl_table,
    parse_pl_from_response,
    preview_pl_raw,
)
from utils.peripheral_principle_common import (
    LogFn,
    PrincipleReport,
    SendFn,
    StopWaitFn,
    record,
    send_log,
)


def _fetch_pl(
    send: SendFn,
    stop_wait: StopWaitFn,
    *,
    log: LogFn | None = None,
    retries: int = 5,
    interval_sec: float = 1.5,
) -> tuple[list[PacketLossModuleStat], object]:
    """发送 ``$PL`` 并解析；不足则重试。返回 (stats, last_raw)。"""
    last_raw: object = None
    best: list[PacketLossModuleStat] = []
    for attempt in range(max(1, retries)):
        if attempt and stop_wait(interval_sec):
            break
        # 连续读 $PL 前稍作静默，降低与状态轮询抢响应概率
        if stop_wait(0.25 if attempt == 0 else 0.0):
            break
        last_raw = send("$PL")
        stats = parse_pl_from_response(last_raw)
        if len(stats) > len(best):
            best = stats
        if len(stats) >= PL_EXPECTED_MODULES:
            if log and attempt:
                log(f"  $PL 第 {attempt + 1} 次读取成功，解析 {len(stats)} 路")
            return stats, last_raw
        if log and attempt + 1 < retries:
            log(
                f"  $PL 仅解析到 {len(stats)} 路，{interval_sec:.1f}s 后重试 "
                f"({attempt + 1}/{retries})"
            )
    return best, last_raw


def run_packet_loss_stability(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    sample_count: int = 5,
    interval_sec: float = 2.0,
    max_loss_rate: float = 0.0,
    max_rate_span: float = 0.0001,
    min_send_count: int = 1,
) -> PrincipleReport:
    """
    多次读取 ``$PL``，对活跃子模块检查：
    - 丢包率 ≤ ``max_loss_rate``
    - 多次采样极差 ≤ ``max_rate_span``（稳定性）

    单次采样失败会记 FAIL 并继续后续次数，采满设定次数后再汇总。
    """
    report = PrincipleReport(title="子模块通信丢包率")
    samples_n = max(2, int(sample_count))
    interval = max(0.5, float(interval_sec))
    # 至少一半采样成功才进入丢包率稳定性判定
    min_ok = max(1, (samples_n + 1) // 2)
    log(
        f"开始 [{report.title}] 采样 {samples_n} 次，间隔 {interval:g}s，"
        f"丢包上限 {max_loss_rate:.4%}，波动上限 {max_rate_span:.4%}；"
        f"单次失败继续，成功≥{min_ok} 次才判稳定性"
    )
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report

    snapshots: list[list[PacketLossModuleStat]] = []
    sample_fail = 0
    for n in range(samples_n):
        if stop_wait(0):
            record(report, log, "流程", None, "已停止")
            return report
        log(f"  读$PL: 采样 {n + 1}/{samples_n}")
        try:
            stats, raw = _fetch_pl(send, stop_wait, log=log)
        except Exception as e:
            sample_fail += 1
            record(report, log, f"采样{n + 1}", False, str(e))
            if n + 1 < samples_n and stop_wait(interval):
                record(report, log, "流程", None, "已停止")
                return report
            continue
        if not stats:
            sample_fail += 1
            record(
                report,
                log,
                f"采样{n + 1}",
                False,
                f"$PL 无有效数据行；回包预览={preview_pl_raw(raw)}",
            )
            if n + 1 < samples_n and stop_wait(interval):
                record(report, log, "流程", None, "已停止")
                return report
            continue
        snapshots.append(stats)
        log(f"  采样 {n + 1}/{samples_n}：解析 {len(stats)} 路")
        if n + 1 < samples_n and stop_wait(interval):
            record(report, log, "流程", None, "已停止")
            return report

    ok_n = len(snapshots)
    record(
        report,
        log,
        "采样完成度",
        ok_n >= min_ok,
        f"成功 {ok_n}/{samples_n}，失败 {sample_fail}（需≥{min_ok}）",
    )
    if ok_n < min_ok:
        log(report.summary())
        return report

    last = snapshots[-1]
    if len(last) < PL_EXPECTED_MODULES:
        record(
            report,
            log,
            "模块数量",
            None,
            f"期望 {PL_EXPECTED_MODULES} 路，实际 {len(last)} 路",
        )

    by_index: dict[int, list[float]] = {}
    send_by_index: dict[int, list[int]] = {}
    for snap in snapshots:
        for s in snap:
            by_index.setdefault(s.index, []).append(s.loss_probability)
            send_by_index.setdefault(s.index, []).append(s.send_count)

    active_any = False
    for idx in range(max((s.index for snap in snapshots for s in snap), default=-1) + 1):
        rates = by_index.get(idx, [])
        sends = send_by_index.get(idx, [])
        name = last[idx].name if idx < len(last) else f"子模块{idx}"
        max_send = max(sends) if sends else 0
        if max_send < min_send_count:
            record(report, log, name, None, f"无通信 send_max={max_send}")
            continue
        active_any = True
        r_min, r_max = min(rates), max(rates)
        span = r_max - r_min
        last_rate = rates[-1]
        stat = last[idx] if idx < len(last) else None
        prob_ok = stat.probability_ok() if stat else True

        if last_rate > max_loss_rate:
            record(
                report,
                log,
                name,
                False,
                f"丢包率 {last_rate:.6f} > {max_loss_rate:.6f} "
                f"(send={stat.send_count if stat else '?'} loss={stat.loss_count if stat else '?'})",
            )
        elif span > max_rate_span:
            record(
                report,
                log,
                name,
                False,
                f"不稳定 min={r_min:.6f} max={r_max:.6f} span={span:.6f}",
            )
        elif not prob_ok:
            record(
                report,
                log,
                name,
                False,
                f"概率字段不一致 上报={stat.loss_probability:.6f} "
                f"计算={stat.computed_probability:.6f}",
            )
        else:
            record(
                report,
                log,
                name,
                True,
                f"丢包率={last_rate:.6f} span={span:.6f} send={stat.send_count if stat else '?'}",
            )

    if not active_any:
        record(report, log, "活跃通道", False, "所有子模块 send_count 均为 0")
    else:
        log("  末次有效采样明细：")
        for line in format_pl_table(last).splitlines():
            if line.strip():
                log(f"    {line}")

    log(report.summary())
    return report
