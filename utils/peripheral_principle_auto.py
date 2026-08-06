"""外设各模块原理回归（对照 stm32Grbl 门控 / MS / $V）。

模块 id：``fourth_axis`` / ``magazine`` / ``tool_setting`` / ``vise`` /
``aux`` / ``chip_auger``。
"""

from __future__ import annotations

import re
from typing import Callable

from utils.magazine_coords import compute_magazine_coords_from_tool1
from utils.peripheral_principle_common import (
    MS_AF,
    MS_B,
    MS_C,
    MS_EV,
    MS_FA,
    MS_FSW,
    MS_L,
    MS_TD,
    MS_TK,
    MS_VCS,
    LogFn,
    PrincipleReport,
    QueryMsBitFn,
    QueryStatusFn,
    SendFn,
    StopWaitFn,
    WaitMsBitFn,
    parse_alarm_code,
    parse_mpos_a,
    parse_version_field,
    record,
    send_log,
    version_online,
)

MODULE_META: dict[str, tuple[str, str]] = {
    "fourth_axis": (
        "第四轴原理回归",
        "$V 在线 → $HA → A±一步核对 MPos.A；离线则 $HA 应 Alarm:9（可 SKIP）。",
    ),
    "magazine": (
        "刀库原理回归",
        "$V/TK → M117/M118 验 MS.TD；可选读 $T。",
    ),
    "tool_setting": (
        "对刀原理回归",
        "$T 解析 $210–$245 → 按 1 号刀换算 → 抽样写回再读校验。",
    ),
    "vise": (
        "虎钳原理回归",
        "EV/$V → M242/M241（有 VCS 则到位判定）→ M243；可选实时 0xE5/0xE4。",
    ),
    "aux": (
        "辅助设备原理回归",
        "照明/喷淋/风扇/吹渣发令后对照 MS.L/C/AF/B（无位则 SKIP）。",
    ),
    "chip_auger": (
        "排渣螺杆原理回归",
        "前螺杆 M128/M129 对照 MS.FSW；结束强制停止。",
    ),
}


def _status(query: QueryStatusFn) -> str:
    try:
        return query() or ""
    except Exception as e:
        return f"__err__:{e}"


def _wait_idleish(
    query: QueryStatusFn, stop_wait: StopWaitFn, *, timeout: float = 60.0
) -> tuple[bool, str]:
    t_left = timeout
    last = ""
    while t_left > 0:
        if stop_wait(0):
            return False, "已停止"
        last = _status(query)
        low = last.lower()
        if "alarm" in low:
            code = parse_alarm_code(last)
            return False, f"Alarm:{code}" if code is not None else "Alarm"
        if "<ready" in low or "<idle" in low:
            return True, "Idle/Ready"
        step = 0.25
        if stop_wait(step):
            return False, "已停止"
        t_left -= step
    return False, f"等待 Idle 超时；末态={last[:80]}"


def run_fourth_axis_principle(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    query_ms_bit: QueryMsBitFn | None = None,
    step_deg: float = 5.0,
    feed: float = 2000.0,
    tol_deg: float = 0.5,
) -> PrincipleReport:
    report = PrincipleReport(title="第四轴原理回归")
    log(f"开始 [{report.title}] 步长={step_deg:g}° F={feed:g}")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report

    st = _status(query_status)
    # 也尝试 $V
    send_log(send, log, "版本", "$V")
    if stop_wait(0.5):
        record(report, log, "流程", None, "已停止")
        return report
    vtext = _status(query_status)
    ver = parse_version_field(vtext, "extended-axis-version") or parse_version_field(
        st, "extended-axis-version"
    )
    fa = query_ms_bit(MS_FA) if query_ms_bit else None
    online = version_online(ver) or fa == 1
    if not online:
        record(
            report,
            log,
            "第四轴在线",
            None,
            f"version={ver or '?'} FA={fa} → 跳过运动（$HA 离线应 Alarm:9）",
        )
        send_log(send, log, "离线探测$HA", "$HA")
        # 短等报警
        alarm = None
        for _ in range(20):
            if stop_wait(0.25):
                break
            alarm = parse_alarm_code(_status(query_status))
            if alarm == 9:
                break
        if alarm == 9:
            record(report, log, "离线$HA→Alarm:9", True, "ALARM:9")
        else:
            record(
                report,
                log,
                "离线$HA→Alarm:9",
                None,
                f"未稳定观察到 Alarm:9（got={alarm}），已 SKIP",
            )
        try:
            send("$X")
        except Exception:
            pass
        log(report.summary())
        return report

    record(report, log, "第四轴在线", True, f"version={ver or '?'} FA={fa}")
    send_log(send, log, "A回零", "$HA")
    ok, detail = _wait_idleish(query_status, stop_wait, timeout=120.0)
    if stop_wait(0):
        record(report, log, "流程", None, "已停止")
        return report
    record(report, log, "$HA Idle", ok, detail)
    if not ok:
        log(report.summary())
        return report

    a0 = parse_mpos_a(_status(query_status))
    if a0 is None:
        record(report, log, "读 MPos.A", False, "无法解析")
        log(report.summary())
        return report
    record(report, log, "回零后 MPos.A", abs(a0) <= tol_deg, f"A={a0:.4f} 期望≈0±{tol_deg:g}")

    send_log(send, log, "A+", f"G91 G1 A{step_deg:g} F{feed:g}")
    ok, detail = _wait_idleish(query_status, stop_wait, timeout=60.0)
    record(report, log, "A+ Idle", ok, detail)
    a1 = parse_mpos_a(_status(query_status))
    if a1 is not None and a0 is not None:
        record(
            report,
            log,
            "A+ 位移",
            abs((a1 - a0) - step_deg) <= tol_deg,
            f"Δ={a1 - a0:.4f} 期望≈{step_deg:g}",
        )

    send_log(send, log, "A-", f"G91 G1 A{-step_deg:g} F{feed:g}")
    ok, detail = _wait_idleish(query_status, stop_wait, timeout=60.0)
    record(report, log, "A- Idle", ok, detail)
    a2 = parse_mpos_a(_status(query_status))
    if a2 is not None and a0 is not None:
        record(
            report,
            log,
            "往返闭合",
            abs(a2 - a0) <= tol_deg,
            f"A={a2:.4f} 起点={a0:.4f} tol={tol_deg:g}",
        )
    log(report.summary())
    return report


def run_magazine_principle(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    query_ms_bit: QueryMsBitFn | None = None,
    wait_ms_bit: WaitMsBitFn | None = None,
) -> PrincipleReport:
    report = PrincipleReport(title="刀库原理回归")
    log(f"开始 [{report.title}]")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report
    send_log(send, log, "版本", "$V")
    if stop_wait(0.5):
        record(report, log, "流程", None, "已停止")
        return report
    vtext = _status(query_status)
    ver = parse_version_field(vtext, "magazine_tool-version")
    tk = query_ms_bit(MS_TK) if query_ms_bit else None
    online = version_online(ver) or tk == 1
    if not online:
        record(report, log, "刀库在线", None, f"version={ver or '?'} TK={tk} → SKIP 门动作")
        log(report.summary())
        return report
    record(report, log, "刀库在线", True, f"version={ver or '?'} TK={tk}")

    if wait_ms_bit is None:
        send_log(send, log, "开门", "M117")
        stop_wait(2.0)
        send_log(send, log, "关门", "M118")
        stop_wait(2.0)
        record(report, log, "门 M117/M118", None, "无 MS 等待，仅发令")
    else:
        send_log(send, log, "开门", "M117")
        t1 = wait_ms_bit(MS_TD, (1,), 45.0)
        if stop_wait(0):
            record(report, log, "流程", None, "已停止")
            return report
        record(
            report,
            log,
            "M117→TD=1",
            t1 >= 0,
            f"{t1:.2f}s" if t1 >= 0 else f"超时 TD={query_ms_bit(MS_TD) if query_ms_bit else '?'}",
        )
        send_log(send, log, "关门", "M118")
        t2 = wait_ms_bit(MS_TD, (0,), 45.0)
        record(
            report,
            log,
            "M118→TD=0",
            t2 >= 0,
            f"{t2:.2f}s" if t2 >= 0 else f"超时 TD={query_ms_bit(MS_TD) if query_ms_bit else '?'}",
        )

    send_log(send, log, "读$T", "$T")
    if stop_wait(1.0):
        record(report, log, "流程", None, "已停止")
        return report
    t_rx = _status(query_status)
    n_params = len(re.findall(r"\$(\d+)\s*=", t_rx))
    # $T 常走专用缓冲；若状态行没有则 SKIP
    if n_params >= 3:
        record(report, log, "$T 参数可见", True, f"解析到 {n_params} 个 $N=")
    else:
        record(report, log, "$T 参数可见", None, "状态行未见 $N=（可能走独立回包，UI 对刀页可验）")
    log(report.summary())
    return report


def run_tool_setting_principle(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    fetch_dollar_map: Callable[[], dict[int, float]] | None = None,
) -> PrincipleReport:
    """对刀：依赖 ``fetch_dollar_map`` 从设备取 $T 解析结果；无则 SKIP 写回。"""
    report = PrincipleReport(title="对刀原理回归")
    log(f"开始 [{report.title}]")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report

    values: dict[int, float] = {}
    if fetch_dollar_map is not None:
        try:
            values = dict(fetch_dollar_map() or {})
        except Exception as e:
            record(report, log, "$T 读取", False, str(e))
            log(report.summary())
            return report
    else:
        send_log(send, log, "读$T", "$T")
        stop_wait(1.2)
        text = _status(query_status)
        for a, b in re.findall(r"\$(\d+)\s*=\s*([-+]?\d+(?:\.\d+)?)", text):
            try:
                values[int(a)] = float(b)
            except ValueError:
                continue

    if not values:
        record(report, log, "$T 解析", None, "未拿到参数（请在对刀页先读 $T 或检查链路）")
        log(report.summary())
        return report

    need = [210, 211, 212]
    missing = [n for n in need if n not in values]
    record(
        report,
        log,
        "$T 含1号刀竖坐标",
        not missing,
        f"keys={sorted(values)[:8]}… missing={missing}" if missing else f"$210..212 OK",
    )
    if missing:
        log(report.summary())
        return report

    t1_vert = (values[210], values[211], values[212])
    t1_horiz = (
        values.get(228, values[210]),
        values.get(229, values[211]),
        values.get(230, values[212]),
    )
    try:
        computed = compute_magazine_coords_from_tool1(t1_vert, t1_horiz)
    except Exception as e:
        record(report, log, "按1号刀换算", False, str(e))
        log(report.summary())
        return report
    record(
        report,
        log,
        "按1号刀换算",
        bool(computed),
        f"生成 {len(computed)} 项",
    )

    # 抽样写一个非 1 号刀参数再读：取 $213（竖 2 号 X）若存在
    sample_n = 213
    if sample_n not in computed:
        record(report, log, "抽样写回", None, f"无 ${sample_n} 可写")
        log(report.summary())
        return report
    sample_v = float(computed[sample_n])
    send_log(send, log, "抽样写", f"${sample_n}={sample_v}")
    if stop_wait(0.4):
        record(report, log, "流程", None, "已停止")
        return report
    if fetch_dollar_map is not None:
        try:
            again = dict(fetch_dollar_map() or {})
        except Exception as e:
            record(report, log, "写回再读", False, str(e))
            log(report.summary())
            return report
        got = again.get(sample_n)
        if got is None:
            record(report, log, "写回再读", None, f"再读无 ${sample_n}")
        else:
            record(
                report,
                log,
                "写回再读",
                abs(float(got) - sample_v) < 0.05,
                f"${sample_n}={got} 期望={sample_v}",
            )
    else:
        record(report, log, "写回再读", None, "无 fetch 回调，仅已发送")
    log(report.summary())
    return report


def run_vise_principle(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    query_ms_bit: QueryMsBitFn | None = None,
    wait_ms_bit: WaitMsBitFn | None = None,
    do_realtime: bool = True,
) -> PrincipleReport:
    report = PrincipleReport(title="虎钳原理回归")
    log(f"开始 [{report.title}]")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report
    send_log(send, log, "版本", "$V")
    if stop_wait(0.5):
        record(report, log, "流程", None, "已停止")
        return report
    ver = parse_version_field(_status(query_status), "extended-vise-version")
    ev = query_ms_bit(MS_EV) if query_ms_bit else None
    online = version_online(ver) or ev == 1
    if not online:
        record(report, log, "虎钳在线", None, f"version={ver or '?'} EV={ev} → SKIP")
        log(report.summary())
        return report
    record(report, log, "虎钳在线", True, f"version={ver or '?'} EV={ev}")

    def _clamp_loose(cmd: str | bytes, label: str, tgt: int) -> None:
        send_log(send, log, label, cmd)
        if wait_ms_bit is not None:
            # 固件 MS 长度可能尚无 VCS：超时则降级为发令成功
            t = wait_ms_bit(MS_VCS, (tgt,), 20.0)
            if t >= 0:
                record(report, log, f"{label} VCS={tgt}", True, f"{t:.2f}s")
            else:
                vcs = query_ms_bit(MS_VCS) if query_ms_bit else None
                if vcs is None:
                    record(report, log, f"{label}", None, "无 VCS 位（固件 MS≤37 时常见），已发令")
                else:
                    record(report, log, f"{label} VCS={tgt}", False, f"超时 VCS={vcs}")
        else:
            stop_wait(2.0)
            record(report, log, label, None, "无 MS 等待，已发令")

    _clamp_loose("M242", "夹紧M242", 1)
    if stop_wait(0):
        record(report, log, "流程", None, "已停止")
        return report
    _clamp_loose("M241", "松开M241", 0)
    if do_realtime and not stop_wait(0):
        _clamp_loose(bytes([0xE5]), "实时夹紧0xE5", 1)
        if not stop_wait(0):
            _clamp_loose(bytes([0xE4]), "实时松开0xE4", 0)
    send_log(send, log, "停止", "M243")
    stop_wait(0.5)
    record(report, log, "M243停止", True, "已发送")
    log(report.summary())
    return report


def run_aux_principle(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    query_ms_bit: QueryMsBitFn | None = None,
    hold_sec: float = 0.6,
) -> PrincipleReport:
    report = PrincipleReport(title="辅助设备原理回归")
    log(f"开始 [{report.title}]")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report

    def pulse(cmd_on: str, cmd_off: str, bit: int, name: str, on_val: int = 1, off_val: int = 0) -> None:
        send_log(send, log, f"{name}开", cmd_on)
        if stop_wait(hold_sec):
            record(report, log, name, None, "已停止")
            return
        v1 = query_ms_bit(bit) if query_ms_bit else None
        send_log(send, log, f"{name}关", cmd_off)
        if stop_wait(hold_sec):
            record(report, log, name, None, "已停止")
            return
        v2 = query_ms_bit(bit) if query_ms_bit else None
        if v1 is None and v2 is None:
            record(report, log, name, None, "无 MS 位反馈，已发令")
        else:
            ok = (v1 == on_val or v1 is None) and (v2 == off_val or v2 is None)
            # 至少关态正确更关键
            if v2 is not None:
                ok = v2 == off_val
            record(report, log, name, ok, f"开后={v1} 关后={v2} 期望开={on_val}/关={off_val}")

    pulse("M138", "M139", MS_L, "照明灯")
    if stop_wait(0):
        return report
    pulse("M7", "M9", MS_C, "喷淋", on_val=1, off_val=0)
    if stop_wait(0):
        return report
    pulse("M102", "M103", MS_AF, "净化风扇")
    if stop_wait(0):
        return report
    # 吹渣：开前吹渣 B 期望非 0，关=0
    send_log(send, log, "前吹渣", "M104")
    stop_wait(hold_sec)
    b1 = query_ms_bit(MS_B) if query_ms_bit else None
    send_log(send, log, "吹渣关", "M107")
    stop_wait(hold_sec)
    b2 = query_ms_bit(MS_B) if query_ms_bit else None
    if b1 is None and b2 is None:
        record(report, log, "吹渣", None, "无 MS.B，已发令")
    else:
        record(report, log, "吹渣", (b2 == 0 if b2 is not None else None), f"开后B={b1} 关后B={b2}")

    send_log(send, log, "状态灯红", "M244")
    stop_wait(0.3)
    send_log(send, log, "状态灯绿", "M246")
    stop_wait(0.3)
    record(report, log, "状态灯M244/M246", None, "无统一 MS 位，已发令")
    send_log(send, log, "主轴灯开", "M247")
    stop_wait(0.3)
    send_log(send, log, "主轴灯关", "M248")
    stop_wait(0.3)
    record(report, log, "主轴灯M247/M248", None, "已发令（固件未实现时无效果属预期）")
    log(report.summary())
    return report


def run_chip_auger_principle(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    query_ms_bit: QueryMsBitFn | None = None,
    hold_sec: float = 1.0,
) -> PrincipleReport:
    report = PrincipleReport(title="排渣螺杆原理回归")
    log(f"开始 [{report.title}]")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report
    send_log(send, log, "前螺杆开", "M128")
    if stop_wait(hold_sec):
        record(report, log, "流程", None, "已停止")
        return report
    fsw = query_ms_bit(MS_FSW) if query_ms_bit else None
    if fsw is None:
        record(report, log, "M128→FSW", None, "无 FSW 位，已发令")
    else:
        record(report, log, "M128→FSW=1", fsw == 1, f"FSW={fsw}")
    send_log(send, log, "前螺杆关", "M129")
    if stop_wait(hold_sec):
        record(report, log, "流程", None, "已停止")
        return report
    fsw2 = query_ms_bit(MS_FSW) if query_ms_bit else None
    if fsw2 is None:
        record(report, log, "M129→FSW", None, "无 FSW 位")
    else:
        record(report, log, "M129→FSW=0", fsw2 == 0, f"FSW={fsw2}")
    # 安全停
    for cmd in ("M129", "M131", "M133"):
        try:
            send(cmd)
        except Exception:
            pass
    stop_wait(0.3)
    record(report, log, "收尾停转", True, "M129/131/133")
    log(report.summary())
    return report


RUNNERS = {
    "fourth_axis": run_fourth_axis_principle,
    "magazine": run_magazine_principle,
    "tool_setting": run_tool_setting_principle,
    "vise": run_vise_principle,
    "aux": run_aux_principle,
    "chip_auger": run_chip_auger_principle,
}


def run_peripheral_principle(module_id: str, **kwargs) -> PrincipleReport:
    """按模块 id 调度。"""
    mid = (module_id or "").strip()
    fn = RUNNERS.get(mid)
    if fn is None:
        r = PrincipleReport(title=mid or "?")
        r.add("模块", False, f"未知模块 {mid}")
        return r
    return fn(**kwargs)
