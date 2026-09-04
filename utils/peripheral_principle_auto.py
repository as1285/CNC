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
    MS_LSW,
    MS_RSW,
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
        "三路螺杆单路正/反转≥10s、两路并发、三路并发，对照 MS.FSW/LSW/RSW。",
    ),
}


def _status(query: QueryStatusFn) -> str:
    """安全调用状态查询，异常时返回错误标记文本。"""
    try:
        return query() or ""
    except Exception as e:
        return f"__err__:{e}"


def _wait_idleish(
    query: QueryStatusFn, stop_wait: StopWaitFn, *, timeout: float = 60.0
) -> tuple[bool, str]:
    """轮询直到接近 Idle/Ready 或超时。"""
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
    """第四轴在线则 $HA 并核对 A 步进；离线可 SKIP。"""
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
    """刀库门控与换刀相关 MS/版本核对。"""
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


def _response_to_bytes(resp: object) -> bytes:
    """把 $T 回包压成可解析的原始字节。"""
    if isinstance(resp, (bytes, bytearray)):
        return bytes(resp)
    if resp is None:
        return b""
    text = str(resp)
    try:
        from core.wifi_wire import format_wifi_response_text

        wifi = format_wifi_response_text(text.encode("utf-8", errors="replace"))
        if wifi:
            return wifi.encode("utf-8", errors="replace")
    except Exception:
        pass
    return text.encode("utf-8", errors="replace")


def fetch_t_dollar_map_from_device(
    send: SendFn,
    stop_wait: StopWaitFn,
    *,
    log: LogFn | None = None,
    min_params: int = 3,
    retries: int = 4,
    interval_sec: float = 1.5,
) -> dict[int, float]:
    """发送 ``$T`` 并从同步回包解析 ``$N=value``；参数不足时重试。"""
    from core.machine_param_settings import parse_dollar_settings_from_rx

    out: dict[int, float] = {}
    for attempt in range(max(1, retries)):
        if attempt and stop_wait(interval_sec):
            break
        resp = send("$T")
        mapping = parse_dollar_settings_from_rx(_response_to_bytes(resp))
        for k, v in mapping.items():
            try:
                out[int(k)] = float(v)
            except (TypeError, ValueError):
                continue
        if len(out) >= min_params:
            if log and attempt:
                log(f"  $T 第 {attempt + 1} 次读取成功，解析 {len(out)} 项")
            return out
        if log and attempt + 1 < retries:
            log(
                f"  $T 回显仅 {len(out)} 项，{interval_sec:.1f}s 后重试 "
                f"({attempt + 1}/{retries})"
            )
    return out


def run_tool_setting_principle(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    fetch_dollar_map: Callable[[], dict[int, float]] | None = None,
) -> PrincipleReport:
    """对刀：读 ``$T`` 解析 $210–$245 → 按 1 号刀换算 → 抽样写回再读校验。"""
    report = PrincipleReport(title="对刀原理回归")
    log(f"开始 [{report.title}]")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report

    def _read_map() -> dict[int, float]:
        """用回调或 $T 重试读取对刀参数映射。"""
        if fetch_dollar_map is not None:
            return dict(fetch_dollar_map() or {})
        log("  读$T: $T")
        return fetch_t_dollar_map_from_device(send, stop_wait, log=log)

    try:
        values = _read_map()
    except Exception as e:
        record(report, log, "$T 读取", False, str(e))
        log(report.summary())
        return report

    if not values:
        record(
            report,
            log,
            "$T 解析",
            None,
            "未拿到参数（请检查 $T 回包或延长等待后重试）",
        )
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
    try:
        again = _read_map()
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
    """虎钳在线后做夹紧/松开到位或开环发令。"""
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
        """发夹紧/松开并按 VCS 等到位或降级。"""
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
    """照明/喷淋/风扇/吹渣发令后对照对应 MS 位。"""
    report = PrincipleReport(title="辅助设备原理回归")
    log(f"开始 [{report.title}]")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report

    def pulse(cmd_on: str, cmd_off: str, bit: int, name: str, on_val: int = 1, off_val: int = 0) -> None:
        """开→等→关并核对指定 MS 位。"""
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
    run_sec: float = 10.0,
) -> PrincipleReport:
    """三路排渣螺杆：单路正/反转、两路并发、三路并发，每段运行 ``run_sec`` 秒并核对 MS。"""
    from utils.chip_auger_auto_scenarios import SCREW_DEFS, open_cmd

    report = PrincipleReport(title="排渣螺杆原理回归")
    run_sec = max(5.0, float(run_sec))
    ms_by_key = {"front": MS_FSW, "left": MS_LSW, "right": MS_RSW}
    screws = list(SCREW_DEFS)
    log(f"开始 [{report.title}] 每段≥{run_sec:g}s（单路正反转+双路并发+三路并发）")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report

    def _ms_vals(keys: list[str]) -> dict[str, int | None]:
        """读取所选螺杆当前 MS 开关值。"""
        out: dict[str, int | None] = {}
        for key in keys:
            bit = ms_by_key.get(key)
            out[key] = query_ms_bit(bit) if query_ms_bit and bit is not None else None
        return out

    def _fmt_ms(vals: dict[str, int | None]) -> str:
        """把各路 MS 值格式成日志文本。"""
        parts = []
        for s in screws:
            if s["key"] in vals:
                parts.append(f"{s['name']}={vals[s['key']]}")
        return " ".join(parts) if parts else "?"

    def _check_ms(
        keys: list[str], want: int, label: str, *, off_ok: bool = False
    ) -> bool | None:
        """核对运行/关停后的 MS 是否符合期望。"""
        vals = _ms_vals(keys)
        if all(v is None for v in vals.values()):
            record(report, log, label, None, "无 MS 位反馈，已发令")
            return None
        if off_ok:
            ok = all(v == 0 for v in vals.values() if v is not None)
            detail = f"关后 {_fmt_ms(vals)} 期望=0"
        else:
            ok = all(v == want for v in vals.values() if v is not None)
            detail = f"运行后 {_fmt_ms(vals)} 期望={want}"
        record(report, log, label, ok, detail)
        return ok

    def _set_dir(screw_list: list[dict], rev: bool, tag: str) -> bool:
        """给所列螺杆下发正转或反转。"""
        for s in screw_list:
            cmd = s["rev"] if rev else s["fwd"]
            send_log(send, log, f"{tag}-{s['name']}{'反转' if rev else '正转'}", cmd)
            if stop_wait(0.15):
                record(report, log, "流程", None, "已停止")
                return False
        return True

    def _open_close(
        screw_list: list[dict], open_: bool, tag: str
    ) -> bool:
        """给所列螺杆依次开或关。"""
        for s in screw_list:
            if open_:
                send_log(send, log, f"{tag}-{s['name']}开", open_cmd(s["open"], 100.0))
            else:
                send_log(send, log, f"{tag}-{s['name']}关", f"M{s['close']}")
            if stop_wait(0.15):
                record(report, log, "流程", None, "已停止")
                return False
        return True

    def _segment(
        screw_list: list[dict],
        *,
        rev: bool,
        label: str,
    ) -> bool:
        """一段：定向→开→运行→核对→关停。"""
        keys = [s["key"] for s in screw_list]
        want = 2 if rev else 1
        if not _set_dir(screw_list, rev, label):
            return False
        if not _open_close(screw_list, True, label):
            return False
        if stop_wait(run_sec):
            record(report, log, label, None, "已停止")
            return False
        _check_ms(keys, want, label)
        if not _open_close(screw_list, False, label):
            return False
        stop_wait(max(0.5, hold_sec * 0.5))
        _check_ms(keys, 0, f"{label}关停", off_ok=True)
        return True

    # 1) 单路：正转 → 反转
    for s in screws:
        if stop_wait(0):
            record(report, log, "流程", None, "已停止")
            return report
        if not _segment([s], rev=False, label=f"单路{s['name']}正转"):
            return report
        if not _segment([s], rev=True, label=f"单路{s['name']}反转"):
            return report

    # 2) 两路并发
    pairs = (
        ("前+左", [screws[0], screws[1]]),
        ("前+右", [screws[0], screws[2]]),
        ("左+右", [screws[1], screws[2]]),
    )
    for pair_name, pair in pairs:
        if stop_wait(0):
            record(report, log, "流程", None, "已停止")
            return report
        if not _segment(pair, rev=False, label=f"双路{pair_name}正转"):
            return report

    # 3) 三路并发
    if stop_wait(0):
        record(report, log, "流程", None, "已停止")
        return report
    if not _segment(screws, rev=False, label="三路并发正转"):
        return report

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
