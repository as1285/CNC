"""回零原理回归（可挂自动化套件）：对照 limits_go_home / isHomed / 分轴。"""

from __future__ import annotations

import re
import time
from typing import Callable

from utils.machine_profile import build_machine_profile, fallback_profile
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
    """等到曾忙碌再回到 Idle，遇报警则失败。"""
    t0 = time.time()
    saw_busy = False
    while time.time() - t0 < timeout:
        if stop_wait(0):
            return False, "已停止"
        st = _status(query)
        code = parse_alarm_code(st)
        if code is not None and code not in (0,):
            return False, f"Alarm:{code}"
        if _busy(st):
            saw_busy = True
        if _idle(st) and (saw_busy or time.time() - t0 > 1.0):
            return True, "Idle/Ready"
        if stop_wait(0.25):
            return False, "已停止"
    return False, "等待 Idle 超时"


def _parse_mpos_near_zero(text: str, *, tol: float = 0.5) -> tuple[bool, str]:
    """判断 XYZ 机械坐标是否都在容差内接近零。"""
    m = re.search(r"MPos:([^|>\r\n]+)", text or "", re.IGNORECASE)
    if not m:
        return False, "无 MPos"
    parts = [p.strip() for p in m.group(1).split(",") if p.strip() != ""]
    try:
        vals = [float(p) for p in parts[:3]]
    except ValueError:
        return False, f"MPos 解析失败: {m.group(1)}"
    if len(vals) < 3:
        return False, f"MPos 轴数不足: {vals}"
    ok = all(abs(v) <= tol for v in vals)
    return ok, f"MPos={vals}"


def _read_is_homed(text: str) -> int | None:
    """从状态行解析 |H: 回零完成标志。"""
    m = re.search(r"\|H:(\d+)", text or "")
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def run_homing_principle_auto(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    do_h: bool = True,
    do_axes: bool = True,
    do_a: bool = True,
    axes: str | list[str] | None = None,
) -> PrincipleReport:
    """$H+|H:1 → 分轴 $HX/$HY/$HZ → 可选 $HA（A 在线时）。

    一键自动化请用 ``run_homing_suite``（含回抽撞限位校验）。
    """
    report = PrincipleReport(title="回零原理回归")
    if isinstance(axes, str):
        ax_list = [a.strip().upper() for a in axes.replace(",", " ").split() if a.strip()]
    elif axes:
        ax_list = [str(a).upper() for a in axes]
    else:
        ax_list = ["X", "Y", "Z"]
    ax_list = [a for a in ax_list if a in ("X", "Y", "Z")] or ["X", "Y", "Z"]

    log(f"开始 [{report.title}] $H={do_h} 分轴={do_axes} A={do_a} 轴={','.join(ax_list)}")
    send_log(send, log, "解锁", "$X")
    if stop_wait(0.3):
        record(report, log, "流程", None, "已停止")
        return report

    send_log(send, log, "读$$", "$$")
    stop_wait(0.8)
    dollar = _status(query_status)
    send_log(send, log, "读$V", "$V")
    stop_wait(0.5)
    ver = _status(query_status)
    profile = build_machine_profile(dollar_text=dollar, version_text=ver)
    if not profile.settings:
        profile = fallback_profile()
    record(
        report,
        log,
        "机台参数",
        True,
        f"$27={profile.homing_pulloff_mm:g} "
        f"main={profile.main_version or '-'} "
        f"ext={profile.extended_axis_version or '-'}",
    )

    if do_h:
        send_log(send, log, "全轴回零", "$H")
        ok, detail = _wait_idle(query_status, stop_wait, timeout=240.0)
        st = _status(query_status)
        near, mpos_detail = _parse_mpos_near_zero(st)
        record(report, log, "$H Idle", ok, detail)
        record(report, log, "$H MPos≈0", ok and near, mpos_detail if ok else detail)
        hflag = _read_is_homed(st)
        if hflag is None:
            # Idle 后再读一次
            stop_wait(0.3)
            hflag = _read_is_homed(_status(query_status))
        if hflag is None:
            record(report, log, "$H → |H:1", None, "状态无 |H: 字段")
        else:
            record(
                report,
                log,
                "$H → |H:1",
                hflag == 1,
                f"|H:{hflag}（整机 $H 成功应置 sys.isHomed）",
            )

    if do_axes:
        for axis in ax_list:
            if stop_wait(0):
                record(report, log, "流程", None, "已停止")
                return report
            try:
                send("$X")
            except Exception:
                pass
            stop_wait(0.2)
            cmd = {"X": "$HX", "Y": "$HY", "Z": "$HZ"}[axis]
            send_log(send, log, f"{axis}分轴回零", cmd)
            ok, detail = _wait_idle(query_status, stop_wait, timeout=180.0)
            st = _status(query_status)
            near, mpos_detail = _parse_mpos_near_zero(st)
            record(
                report,
                log,
                f"{cmd} MPos≈0",
                ok and near,
                f"{detail}; {mpos_detail}",
            )

    if do_a:
        ext = (profile.extended_axis_version or "").strip()
        online = bool(ext) and ext not in ("0.0.0", "0", "0.0")
        if not online:
            record(
                report,
                log,
                "$HA",
                None,
                "未检测到第四轴版本（$H 应静默跳过 A）",
            )
        else:
            try:
                send("$X")
            except Exception:
                pass
            stop_wait(0.2)
            send_log(send, log, "A轴回零", "$HA")
            ok, detail = _wait_idle(query_status, stop_wait, timeout=120.0)
            record(
                report,
                log,
                "$HA Idle",
                ok,
                f"{detail}；A 回抽固定≈5°，勿用 $27 卡",
            )

    log(report.summary())
    return report


def _merge_principle_report(dst: PrincipleReport, src: PrincipleReport, *, prefix: str = "") -> None:
    """把源报告行合并进目标报告。"""
    for name, mark, detail in src.rows:
        ok = True if mark == "PASS" else (False if mark == "FAIL" else None)
        dst.add(f"{prefix}{name}" if prefix else name, ok, detail)


def run_homing_suite(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    do_h: bool = True,
    do_axes: bool = True,
    do_a: bool = True,
    do_pulloff: bool = True,
    axes: str | list[str] | None = None,
    axis: str = "Z",
    mode: str = "plus2",
    tol: float = 1.0,
    feed: float = 50.0,
) -> PrincipleReport:
    """一键自动化统一回零：$H/分轴/A 轴流程 + 可选回抽撞限位校验。"""
    from utils.branch53_regression_auto import run_pulloff_suite

    report = PrincipleReport(title="回零回归")
    log(
        f"开始 [回零回归] $H={do_h} 分轴={do_axes} A={do_a} "
        f"回抽={do_pulloff} 轴={axis} 模式={mode}"
    )
    principle = run_homing_principle_auto(
        send=send,
        log=log,
        stop_wait=stop_wait,
        query_status=query_status,
        do_h=do_h,
        do_axes=do_axes,
        do_a=do_a,
        axes=axes,
    )
    _merge_principle_report(report, principle, prefix="[流程] " if do_pulloff else "")

    if not do_pulloff:
        log(report.summary())
        return report
    if stop_wait(0):
        record(report, log, "流程", None, "已停止")
        log(report.summary())
        return report

    log("—— [回抽] 撞限位校验 ——")
    pulloff = run_pulloff_suite(
        send=send,
        log=log,
        stop_wait=stop_wait,
        query_status=query_status,
        axis=axis,
        mode=mode,
        tol=tol,
        feed=feed,
    )
    _merge_principle_report(report, pulloff, prefix="[回抽] ")
    log(report.summary())
    return report
