"""主轴转速自动测试：启停、转速阶梯、倍率扫描（队列/实时）。

指令：``M03 S{rpm}`` 正转、``M05`` 停止；
倍率队列 ``M225``～``M232``（50%～120%），实时 ``0xD0``～``0xD7``。
倍率扫描须穿插 XYZ 相对往返：主轴倍率/加工速率(FS) 仅在轴运动中可观测。

判定（有 ``query_status`` 时）：对照固件 ``|S:`` 为**指令转速**、``|M:`` 为模态
3/4/5；无实际 VFD 反馈，故按指令值容差校验，避免假 tach 失败。

``M05`` 之后轮询到主轴停转（``|M:5|`` 或 ``|SS:5|``；若有实测 ``|SP:|`` 还须接近 0），
再等待 3 秒才发下一步。``|FS:|`` 的主轴数在停稳后仍可能保持非 0（如 16384），不拿它当停转条件。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import Callable, Sequence

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]
QueryStatusFn = Callable[[], str | None]

DEFAULT_SPEED_STEPS = (1000, 3000, 6000, 10000)
OVERRIDE_PCTS = tuple(range(50, 121, 10))  # 50..120
# 启停循环每轮随机转速范围（可被 max_rpm / $30 上限裁剪）
START_STOP_RPM_MIN = 100
START_STOP_RPM_MAX = 18000
DEFAULT_XY_STEP_MM = 5.0
DEFAULT_XY_FEED = 2000.0
# 指令 S 相对期望的允许相对误差（固件报告常带小数）
S_TOL_RATIO = 0.08
S_TOL_ABS = 80.0
# M05 后：轮询到停稳，再固定多等这么久，避免主轴还在转就升下一档
SPINDLE_STOP_SETTLE_SEC = 3.0
SPINDLE_STOP_POLL_SEC = 0.25
SPINDLE_STOP_TIMEOUT_SEC = 90.0
# |SP:| 实测转速绝对值不超过该值视为已经停转。|FS:| 不参与判定。
SPINDLE_STOP_RPM_EPS = 1.0

SCENARIO_META: tuple[tuple[str, str, str], ...] = (
    (
        "start_stop",
        "启停循环",
        f"每轮在 {START_STOP_RPM_MIN}～{START_STOP_RPM_MAX} 随机取转速，"
        "发 M03→保持→M05；校验状态 |M:3| 与 |S:≈指令|。",
    ),
    (
        "speed_steps",
        "转速阶梯",
        "按转速列表依次 M03 Sxxx→保持→M05；校验 |S:|/|M:|；默认 1000/3000/6000/10000。",
    ),
    (
        "override_queue",
        "倍率扫描(队列)",
        "先 M03 基准转速，再依次 M225～M232（50%～120%）；"
        "校验 |S:≈基准×倍率|；每档后 XYZ 相对往返（观测倍率/进给），最后 M05。",
    ),
    (
        "override_realtime",
        "倍率扫描(实时)",
        "先 M03 基准转速，再依次实时 0xD0～0xD7；"
        "校验 |S:≈基准×倍率|；每档后 XYZ 相对往返（观测倍率/进给），最后 M05。",
    ),
    (
        "full_suite",
        "综合套件",
        "启停1轮 → 转速阶梯 → 实时倍率扫描；逐步校验 |S:|/|M:|。",
    ),
)

SCENARIO_TITLE = {s[0]: s[1] for s in SCENARIO_META}
SCENARIO_HINT = {s[0]: s[2] for s in SCENARIO_META}


@dataclass
class SpindleSpeedReport:
    """主轴转速自动测试结果。"""

    scenario: str
    rounds_done: int = 0
    steps_ok: int = 0
    checks_ok: int = 0
    checks_fail: int = 0
    detail: str = ""
    samples: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """有轮次、无失败/停止且校验全过才算通过。"""
        if self.rounds_done <= 0:
            return False
        if self.detail.startswith("STOPPED") or self.detail.startswith("FAIL"):
            return False
        if self.checks_fail > 0:
            return False
        return True

    def summary(self) -> str:
        """格式化场景、轮次与校验计数。"""
        if self.detail.startswith("STOPPED"):
            st = "STOPPED"
        elif self.ok:
            st = "OK"
        else:
            st = "NG"
        return (
            f"{st} | {SCENARIO_TITLE.get(self.scenario, self.scenario)} "
            f"轮次={self.rounds_done} 步骤={self.steps_ok} "
            f"校验={self.checks_ok}/{self.checks_ok + self.checks_fail}"
        )


def parse_speed_list(text: str, fallback: Sequence[int] = DEFAULT_SPEED_STEPS) -> list[int]:
    """解析 ``1000,3000,6000`` 或空格分隔转速列表。"""
    out: list[int] = []
    for part in re.split(r"[,;\s]+", (text or "").strip()):
        if not part:
            continue
        try:
            v = int(float(part))
        except ValueError:
            continue
        if v >= 0:
            out.append(min(v, 100_000))
    return out or list(fallback)


def parse_s_from_status(text: str) -> str | None:
    """从 ``?`` 状态行取主轴 S 字段原文。"""
    if not text:
        return None
    m = re.search(r"\|S:([^|>]+)", text)
    if m:
        return m.group(1).strip()
    return None


def parse_s_rpm(text: str) -> float | None:
    """解析状态行 ``|S:`` 为转速数值。"""
    raw = parse_s_from_status(text)
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def parse_m_modal(text: str) -> int | None:
    """解析 ``|M:3/4/5`` 主轴模态；无字段返回 None。"""
    if not text:
        return None
    m = re.search(r"\|M:(\d+)", text)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def parse_ss_modal(text: str) -> int | None:
    """解析产线 ``|SS:`` 主轴状态；无字段返回 None。"""
    if not text:
        return None
    m = re.search(r"\|SS:(\d+)", text)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def parse_sp_rpm(text: str) -> float | None:
    """解析产线 ``|SP:`` 主轴转速。"""
    if not text:
        return None
    m = re.search(r"\|SP:([^|>]+)", text)
    if not m:
        return None
    try:
        return float(m.group(1).strip())
    except ValueError:
        return None


def parse_fs_spindle_rpm(text: str) -> float | None:
    """解析 ``|FS:进给,主轴转速|`` 的主轴转速。"""
    if not text:
        return None
    m = re.search(r"\|FS:([^|>]+)", text)
    if not m:
        return None
    parts = [p.strip() for p in m.group(1).split(",")]
    if len(parts) < 2:
        return None
    try:
        return float(parts[1])
    except ValueError:
        return None


def _status_line_for_stop(text: str) -> str:
    """多条状态行时取最后一条带主轴字段的，避免命中缓冲里更早的运行行。"""
    lines = re.findall(r"<[^>]*>", text or "")
    if not lines:
        return text or ""
    for line in reversed(lines):
        if any(key in line for key in ("|M:", "|SS:", "|SP:", "|FS:")):
            return line
    return lines[-1]


def spindle_reported_stopped(text: str) -> bool:
    """状态行是否表示主轴已经停转。

    ``|M:5|`` 或 ``|SS:5|`` 即停稳。有实测 ``|SP:|`` 时还须接近 0。
    ``|FS:|`` 的主轴数停稳后仍可能非 0，不参与判定。
    """
    line = _status_line_for_stop(text)
    if not line:
        return False
    sp = parse_sp_rpm(line)
    if sp is not None and abs(sp) > SPINDLE_STOP_RPM_EPS:
        return False
    ss = parse_ss_modal(line)
    modal = parse_m_modal(line)
    if ss == 5 or modal == 5:
        return True
    if sp is not None:
        return abs(sp) <= SPINDLE_STOP_RPM_EPS
    return False


def _stop_snapshot(text: str) -> str:
    """把停稳判定用到的字段收成一行日志。"""
    text = _status_line_for_stop(text)
    bits: list[str] = []
    modal = parse_m_modal(text)
    if modal is not None:
        bits.append(f"|M:{modal}|")
    ss = parse_ss_modal(text)
    if ss is not None:
        bits.append(f"|SS:{ss}|")
    sp = parse_sp_rpm(text)
    if sp is not None:
        bits.append(f"|SP:{sp:g}|")
    fs = parse_fs_spindle_rpm(text)
    if fs is not None:
        bits.append(f"|FS转速:{fs:g}|")
    return (" " + " ".join(bits)) if bits else ""


def s_within_tol(got: float, expect: float) -> bool:
    """指令 S 容差：相对 + 绝对取较大者。"""
    band = max(S_TOL_ABS, abs(expect) * S_TOL_RATIO)
    return abs(got - expect) <= band


def _send_log(send: SendFn, log: LogFn, label: str, cmd: str | bytes) -> None:
    """先打日志再下发队列或实时指令。"""
    if isinstance(cmd, (bytes, bytearray)):
        txt = " ".join(f"0x{b:02X}" for b in cmd)
    else:
        txt = str(cmd)
    log(f"  {label}: {txt}")
    send(cmd)


def _wait(stop_wait: StopWaitFn, sec: float) -> bool:
    """等待指定秒数，停止请求则返回 True。"""
    return bool(stop_wait(max(0.0, sec)))


def _verify_spindle_status(
    query_status: QueryStatusFn | None,
    log: LogFn,
    report: SpindleSpeedReport,
    *,
    tag: str,
    expect_s: float | None = None,
    expect_m: int | None = None,
) -> bool:
    """有 query 时校验 |S:|/|M:|；无 query 则跳过（不记失败）。"""
    if not query_status:
        return True
    try:
        text = query_status() or ""
    except Exception as e:
        report.checks_fail += 1
        log(f"  [{tag}] 状态查询失败: {e}")
        return False
    if not text.strip():
        report.checks_fail += 1
        log(f"  [{tag}] 状态空，无法校验")
        return False
    ok = True
    if expect_m is not None:
        got_m = parse_m_modal(text)
        if got_m is None:
            log(f"  [{tag}] 无 |M: 字段（跳过模态校验）")
        elif got_m != expect_m:
            ok = False
            log(f"  [{tag}] |M:={got_m} 期望 {expect_m} → NG")
        else:
            log(f"  [{tag}] |M:={got_m} OK")
    if expect_s is not None:
        got_s = parse_s_rpm(text)
        if got_s is None:
            log(f"  [{tag}] 无 |S: 字段（跳过转速校验）")
        elif not s_within_tol(got_s, expect_s):
            ok = False
            log(f"  [{tag}] |S:={got_s:g} 期望≈{expect_s:g} → NG")
        else:
            log(f"  [{tag}] |S:={got_s:g}≈{expect_s:g} OK")
    if ok:
        report.checks_ok += 1
    else:
        report.checks_fail += 1
        report.samples.append(f"{tag}:FAIL")
    return ok


def _xy_move_wait_sec(step_mm: float, feed: float) -> float:
    """按距离/进给估算单段移动等待（秒），feed 为 mm/min。"""
    return max(0.25, abs(step_mm) / max(feed, 1.0) * 60.0 + 0.2)


def run_spindle_speed_auto(
    scenario_id: str,
    *,
    base_rpm: int,
    speed_steps: Sequence[int],
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn | None = None,
    rounds: int = 1,
    hold_sec: float = 2.0,
    gap_sec: float = 0.5,
    xy_sync: bool | None = None,
    xy_step_mm: float = DEFAULT_XY_STEP_MM,
    z_step_mm: float | None = None,
    xy_feed: float = DEFAULT_XY_FEED,
    max_rpm: int | None = None,
    verify_status: bool = True,
) -> SpindleSpeedReport:
    """执行主轴转速自动测试场景。

    ``xy_sync``：倍率扫描(队列/实时)强制开启 XYZ 往返（倍率/速率须运动中观测）；
    其它场景默认关闭。显式 ``False`` 对倍率扫描无效。
    ``max_rpm``：裁剪随机/阶梯上限（通常取固件 ``$30``）。
    ``verify_status``：有 query 时校验指令 ``|S:``/``|M:``。
    """
    sid = (scenario_id or "start_stop").strip()
    if sid not in SCENARIO_TITLE:
        sid = "start_stop"
    rounds = max(1, min(int(rounds), 100_000))
    hold_sec = max(0.2, min(float(hold_sec), 600.0))
    gap_sec = max(0.05, min(float(gap_sec), 60.0))
    rpm_hi = START_STOP_RPM_MAX
    if max_rpm is not None and int(max_rpm) > 0:
        rpm_hi = max(START_STOP_RPM_MIN, min(int(max_rpm), START_STOP_RPM_MAX))
    base_rpm = max(0, min(int(base_rpm), rpm_hi))
    steps = [min(int(v), rpm_hi) for v in (list(speed_steps) or list(DEFAULT_SPEED_STEPS))]
    xy_step_mm = max(0.1, min(float(xy_step_mm), 50.0))
    z_step_mm = xy_step_mm if z_step_mm is None else max(0.1, min(float(z_step_mm), 50.0))
    xy_feed = max(50.0, min(float(xy_feed), 10000.0))
    if sid in ("override_queue", "override_realtime"):
        xy_sync = True
    elif xy_sync is None:
        xy_sync = False
    else:
        xy_sync = bool(xy_sync)
    do_verify = bool(verify_status) and query_status is not None

    report = SpindleSpeedReport(scenario=sid)
    if sid == "start_stop":
        log(
            f"开始 [{SCENARIO_TITLE[sid]}] S={START_STOP_RPM_MIN}～{rpm_hi} "
            f"保持={hold_sec:g}s 间隔={gap_sec:g}s 轮次={rounds} "
            f"状态校验={'开' if do_verify else '关'}"
        )
    else:
        xy_txt = (
            f" XYZ同步=开 ΔXY={xy_step_mm:g} ΔZ={z_step_mm:g}mm F={xy_feed:g}"
            if xy_sync and sid in ("override_queue", "override_realtime", "full_suite")
            else ""
        )
        log(
            f"开始 [{SCENARIO_TITLE[sid]}] 基准S={base_rpm} 保持={hold_sec:g}s "
            f"间隔={gap_sec:g}s 轮次={rounds}{xy_txt} "
            f"状态校验={'开' if do_verify else '关'}"
        )

    def one_xyz_path() -> bool:
        """相对坐标 +X +Y +Z -X -Y -Z，运动中观测主轴倍率/加工速率(FS)。"""
        if not xy_sync:
            return True
        d = xy_step_mm
        dz = z_step_mm
        f = xy_feed
        wait_xy = _xy_move_wait_sec(d, f)
        wait_z = _xy_move_wait_sec(dz, f)
        segs = (
            ("XYZ+X", f"G91 G1 X{d:g} F{f:g}", wait_xy),
            ("XYZ+Y", f"G91 G1 Y{d:g} F{f:g}", wait_xy),
            ("XYZ+Z", f"G91 G1 Z{dz:g} F{f:g}", wait_z),
            ("XYZ-X", f"G91 G1 X{-d:g} F{f:g}", wait_xy),
            ("XYZ-Y", f"G91 G1 Y{-d:g} F{f:g}", wait_xy),
            ("XYZ-Z", f"G91 G1 Z{-dz:g} F{f:g}", wait_z),
        )
        log(f"  XYZ往返：ΔXY={d:g} ΔZ={dz:g}mm F={f:g}（观测倍率/进给）")
        for label, cmd, wait_sec in segs:
            _send_log(send, log, label, cmd)
            if _wait(stop_wait, wait_sec):
                return False
            report.steps_ok += 1
        return True

    def check(tag: str, *, expect_s: float | None = None, expect_m: int | None = None) -> bool:
        """按期望 S/M 核对状态行（可关闭校验）。"""
        if not do_verify:
            return True
        return _verify_spindle_status(
            query_status,
            log,
            report,
            tag=tag,
            expect_s=expect_s,
            expect_m=expect_m,
        )

    def stop_and_settle() -> bool:
        """发 M05，轮询到主轴停稳后再等 3 秒。用户停止或超时返回 False。"""
        _send_log(send, log, "停止", "M05")
        if query_status is not None:
            log("  等待主轴停稳")
            waited = 0.0
            snapshot = ""
            next_progress_log = 2.0
            while True:
                if stop_wait(0):
                    return False
                try:
                    text = query_status() or ""
                except Exception as e:
                    text = ""
                    log(f"  停稳查询失败: {e}")
                if spindle_reported_stopped(text):
                    snapshot = _stop_snapshot(text)
                    break
                if waited >= next_progress_log:
                    log(f"  仍在等停稳{_stop_snapshot(text) or '（无主轴状态）'}")
                    next_progress_log += 2.0
                if waited >= SPINDLE_STOP_TIMEOUT_SEC:
                    report.checks_fail += 1
                    report.detail = f"FAIL: 主轴停稳超时 {SPINDLE_STOP_TIMEOUT_SEC:g}s"
                    log(report.detail)
                    return False
                if _wait(stop_wait, SPINDLE_STOP_POLL_SEC):
                    return False
                waited += SPINDLE_STOP_POLL_SEC
            log(f"  主轴已停稳{snapshot}，再等待 {SPINDLE_STOP_SETTLE_SEC:g}s")
        else:
            log(f"  无状态查询，M05 后等待 {SPINDLE_STOP_SETTLE_SEC:g}s")
        return not _wait(stop_wait, SPINDLE_STOP_SETTLE_SEC)

    def one_start_stop() -> bool:
        """随机转速正转保持后 M05 停止。"""
        rpm = random.randint(START_STOP_RPM_MIN, rpm_hi)
        _send_log(send, log, f"正转 S{rpm}", f"M03 S{rpm}")
        if _wait(stop_wait, hold_sec):
            return False
        if not check(f"S{rpm}", expect_s=float(rpm), expect_m=3):
            return False
        report.steps_ok += 1
        if not stop_and_settle():
            return False
        if not check("M05", expect_m=5):
            return False
        report.steps_ok += 1
        return True

    def one_speed_steps() -> bool:
        """按阶梯转速依次正转并停止。"""
        for rpm in steps:
            _send_log(send, log, f"正转 S{rpm}", f"M03 S{rpm}")
            if _wait(stop_wait, hold_sec):
                return False
            if not check(f"S{rpm}", expect_s=float(rpm), expect_m=3):
                return False
            report.steps_ok += 1
            if not stop_and_settle():
                return False
            report.steps_ok += 1
        return True

    def one_override_queue() -> bool:
        """队列倍率阶梯并穿插 XYZ 观测。"""
        _send_log(send, log, "正转(基准)", f"M03 S{base_rpm}")
        if _wait(stop_wait, hold_sec):
            return False
        if not check("基准", expect_s=float(base_rpm), expect_m=3):
            return False
        report.steps_ok += 1
        for i, pct in enumerate(OVERRIDE_PCTS):
            m = 225 + i
            expect = float(base_rpm) * (pct / 100.0)
            _send_log(send, log, f"倍率{pct}%", f"M{m}")
            if _wait(stop_wait, max(0.15, min(hold_sec, 0.5))):
                return False
            if not one_xyz_path():
                return False
            if not check(f"倍率{pct}%", expect_s=expect, expect_m=3):
                return False
            report.steps_ok += 1
        if not stop_and_settle():
            return False
        report.steps_ok += 1
        return True

    def one_override_rt() -> bool:
        """实时倍率阶梯并穿插 XYZ 观测。"""
        _send_log(send, log, "正转(基准)", f"M03 S{base_rpm}")
        if _wait(stop_wait, hold_sec):
            return False
        if not check("基准", expect_s=float(base_rpm), expect_m=3):
            return False
        report.steps_ok += 1
        for i, pct in enumerate(OVERRIDE_PCTS):
            hx = 0xD0 + i
            expect = float(base_rpm) * (pct / 100.0)
            _send_log(send, log, f"实时倍率{pct}%", bytes([hx]))
            if _wait(stop_wait, max(0.15, min(hold_sec, 0.5))):
                return False
            if not one_xyz_path():
                return False
            if not check(f"实时{pct}%", expect_s=expect, expect_m=3):
                return False
            report.steps_ok += 1
        if not stop_and_settle():
            return False
        report.steps_ok += 1
        return True

    def one_full() -> bool:
        """依次跑启停、转速阶梯与实时倍率。"""
        log("── 启停 ──")
        if not one_start_stop():
            return False
        log("── 转速阶梯 ──")
        if not one_speed_steps():
            return False
        log("── 实时倍率 ──")
        return one_override_rt()

    runners = {
        "start_stop": one_start_stop,
        "speed_steps": one_speed_steps,
        "override_queue": one_override_queue,
        "override_realtime": one_override_rt,
        "full_suite": one_full,
    }
    run_one = runners[sid]

    try:
        for i in range(rounds):
            if stop_wait(0):
                report.detail = "STOPPED"
                break
            log(f"第 {i + 1}/{rounds} 轮")
            if not run_one():
                if report.checks_fail > 0 and not report.detail.startswith("STOPPED"):
                    if not report.detail.startswith("FAIL"):
                        report.detail = f"FAIL: 状态校验失败 {report.checks_fail} 项"
                else:
                    report.detail = "STOPPED"
                try:
                    send("M05")
                except Exception:
                    pass
                break
            report.rounds_done += 1
        else:
            if report.checks_fail > 0:
                report.detail = f"FAIL: 状态校验失败 {report.checks_fail} 项"
            else:
                report.detail = "完成"
    except Exception as e:
        report.detail = f"FAIL: {e}"
        try:
            send("M05")
        except Exception:
            pass

    log(report.summary())
    return report
