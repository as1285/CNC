"""主轴原理回归：对照 stm32Grbl 紧刀门控 / 指令转速 / 倍率 / 风扇。

要点（固件行为）：
- 未确认紧刀时 ``M3`` → **ALARM:23**（非 22）
- ``|S:`` / ``|M:`` 为指令值，无 VFD 实测转速
- 倍率用 ``M225–M232`` / ``0xD0–D7``（绝对 50–120%），勿依赖 0x9A 细调验 VFD
- 风扇 ``M108.xxx`` / ``M110``；``|SF:`` 为开关标记
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from utils.spindle_speed_auto import (
    parse_m_modal,
    parse_s_rpm,
    s_within_tol,
)

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]
QueryStatusFn = Callable[[], str | None]
QueryMsBitFn = Callable[[int], int | None]
WaitMsBitFn = Callable[[int, tuple[int, ...], float], float]

CM_BIT = 28  # MS.CM: 0松 1紧 2中间 3运动


@dataclass
class SpindlePrincipleReport:
    """原理回归结果行。"""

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
        return f"{st} | 原理回归 PASS {p} / FAIL {f} / SKIP {s}"


def parse_alarm_code(text: str) -> int | None:
    """从状态文本解析 Alarm 编号。"""
    if not text:
        return None
    m = re.search(r"(?i)alarm:\s*(\d+)", text)
    if m:
        return int(m.group(1))
    m2 = re.search(r"(?i)<alarm:(\d+)", text)
    if m2:
        return int(m2.group(1))
    return None


def parse_sf_flag(text: str) -> int | None:
    """``|SF:`` 主轴风扇状态标记。"""
    m = re.search(r"\|SF:(\d+)", text or "")
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _send_log(send: SendFn, log: LogFn, label: str, cmd: str | bytes) -> None:
    """先打日志再下发队列或实时指令。"""
    if isinstance(cmd, (bytes, bytearray)):
        txt = " ".join(f"0x{b:02X}" for b in cmd)
    else:
        txt = str(cmd)
    log(f"  {label}: {txt}")
    send(cmd)


def run_spindle_principle_auto(
    *,
    send: SendFn,
    log: LogFn,
    stop_wait: StopWaitFn,
    query_status: QueryStatusFn,
    query_ms_bit: QueryMsBitFn | None = None,
    wait_ms_bit: WaitMsBitFn | None = None,
    base_rpm: int = 3000,
    hold_sec: float = 1.5,
    do_alarm23: bool = True,
    do_fan: bool = True,
    do_override: bool = True,
    do_reverse: bool = True,
) -> SpindlePrincipleReport:
    """跑主轴安全/协议关键路径。"""
    report = SpindlePrincipleReport()
    base_rpm = max(100, min(int(base_rpm), 18000))
    hold_sec = max(0.3, min(float(hold_sec), 30.0))

    def stopped() -> bool:
        """立即探测是否已请求停止。"""
        return bool(stop_wait(0))

    def wait(sec: float) -> bool:
        """等待指定秒数，停止请求则返回 True。"""
        return bool(stop_wait(max(0.0, sec)))

    def status() -> str:
        """安全读取状态行，异常时返回错误标记。"""
        try:
            return query_status() or ""
        except Exception as e:
            return f"__err__:{e}"

    def record(name: str, ok: bool | None, detail: str) -> None:
        """写入报告一行并同步打到日志。"""
        report.add(name, ok, detail)
        mark = "PASS" if ok is True else ("FAIL" if ok is False else "SKIP")
        log(f"  [{mark}] {name}: {detail}")

    log(
        f"开始 [主轴原理回归] 基准S={base_rpm} 保持={hold_sec:g}s "
        f"Alarm23={do_alarm23} 风扇={do_fan} 倍率={do_override} 反转={do_reverse}"
    )

    try:
        _send_log(send, log, "解锁", "$X")
        if wait(0.4) or stopped():
            record("流程", None, "已停止")
            return report

        # —— 1) 紧刀 ——
        log("── [1] 紧刀 M233 / MS.CM=1 ──")
        _send_log(send, log, "紧刀", "M233")
        clamp_ok = False
        if wait_ms_bit is not None:
            elapsed = wait_ms_bit(CM_BIT, (1,), 45.0)
            if elapsed < 0:
                if stopped():
                    record("紧刀 CM=1", None, "已停止")
                    return report
                cur = query_ms_bit(CM_BIT) if query_ms_bit else None
                record("紧刀 CM=1", False, f"等待超时 CM={cur}")
            else:
                clamp_ok = True
                record("紧刀 CM=1", True, f"到位 {elapsed:.2f}s")
        else:
            if wait(hold_sec):
                record("紧刀", None, "已停止")
                return report
            record("紧刀 M233", None, "无 MS 回调，仅已发送")
            clamp_ok = True

        # —— 2) 正转 + |S|/|M| ——
        if clamp_ok and not stopped():
            log("── [2] M03 + 指令转速校验 ──")
            _send_log(send, log, "正转", f"M03 S{base_rpm}")
            if wait(hold_sec) or stopped():
                record("M03 校验", None, "已停止")
                return report
            st = status()
            got_s = parse_s_rpm(st)
            got_m = parse_m_modal(st)
            ok_s = got_s is not None and s_within_tol(got_s, float(base_rpm))
            ok_m = got_m == 3 if got_m is not None else None
            if got_s is None and got_m is None:
                record("M03 |S|/|M:", None, "状态无字段，跳过（仅发令）")
            else:
                parts = []
                if got_m is not None:
                    parts.append(f"|M:={got_m}")
                if got_s is not None:
                    parts.append(f"|S:={got_s:g}")
                record(
                    "M03 |S|/|M:",
                    bool(ok_s) and (ok_m is not False),
                    " ".join(parts) + f" 期望 S≈{base_rpm} M=3",
                )

        # —— 3) 绝对倍率（队列 100%）——
        if do_override and clamp_ok and not stopped():
            log("── [3] 倍率 M230(100%) ──")
            _send_log(send, log, "倍率100%", "M230")
            if wait(max(0.4, min(hold_sec, 1.0))) or stopped():
                record("倍率 M230", None, "已停止")
                return report
            st = status()
            got_s = parse_s_rpm(st)
            if got_s is None:
                record("倍率后 |S:", None, "无 |S: 字段")
            else:
                record(
                    "倍率后 |S:≈基准",
                    s_within_tol(got_s, float(base_rpm)),
                    f"|S:={got_s:g} 期望≈{base_rpm}",
                )
            _send_log(send, log, "实时80%", bytes([0xD3]))  # 0xD0=50 … 0xD3=80
            if wait(max(0.4, min(hold_sec, 1.0))):
                record("实时倍率", None, "已停止")
                return report
            expect80 = float(base_rpm) * 0.8
            got_s = parse_s_rpm(status())
            if got_s is None:
                record("实时0xD3 |S:", None, "无 |S:")
            else:
                record(
                    "实时0xD3 |S:≈80%",
                    s_within_tol(got_s, expect80),
                    f"|S:={got_s:g} 期望≈{expect80:g}",
                )

        # —— 4) 反转 M04 ——
        if do_reverse and clamp_ok and not stopped():
            log("── [4] M04 反转模态 ──")
            _send_log(send, log, "反转", f"M04 S{base_rpm}")
            if wait(hold_sec) or stopped():
                record("M04", None, "已停止")
                return report
            got_m = parse_m_modal(status())
            if got_m is None:
                record("M04 |M:4", None, "无 |M: 字段")
            else:
                record("M04 |M:4", got_m == 4, f"|M:={got_m}")

        # —— 5) 停止 ——
        if not stopped():
            _send_log(send, log, "停止", "M05")
            wait(0.5)

        # —— 6) 风扇 ——
        if do_fan and not stopped():
            log("── [6] 风扇 M108.100 / M110 ──")
            _send_log(send, log, "风扇100%", "M108.100")
            if wait(0.8) or stopped():
                record("风扇开", None, "已停止")
                return report
            sf = parse_sf_flag(status())
            if sf is None:
                record("风扇开 |SF:", None, "无 |SF:（已发 M108.100）")
            else:
                record("风扇开 |SF:", sf != 0, f"|SF:={sf} 期望非0")
            _send_log(send, log, "风扇关", "M110")
            if wait(0.8):
                record("风扇关", None, "已停止")
                return report
            sf2 = parse_sf_flag(status())
            if sf2 is None:
                record("风扇关 |SF:", None, "无 |SF:")
            else:
                record("风扇关 |SF:", sf2 == 0, f"|SF:={sf2} 期望0")

        # —— 7) 松刀后 M3 → Alarm 23 ——
        if do_alarm23 and not stopped():
            log("── [7] 松刀后 M03 → Alarm:23 ──")
            _send_log(send, log, "松刀", "M234")
            if wait_ms_bit is not None:
                elapsed = wait_ms_bit(CM_BIT, (0,), 45.0)
                if elapsed < 0 and not stopped():
                    cur = query_ms_bit(CM_BIT) if query_ms_bit else None
                    record("松刀 CM=0", False, f"等待超时 CM={cur}")
                elif elapsed >= 0:
                    record("松刀 CM=0", True, f"到位 {elapsed:.2f}s")
            else:
                wait(hold_sec)
            if stopped():
                record("Alarm23", None, "已停止")
                return report
            # 清可能的旧报警显示后发 M03
            try:
                send("$X")
            except Exception:
                pass
            wait(0.3)
            _send_log(send, log, "松刀态正转(应报警)", f"M03 S{base_rpm}")
            # 轮询报警
            alarm = None
            t_left = 5.0
            while t_left > 0:
                if stopped():
                    break
                st = status()
                alarm = parse_alarm_code(st)
                if alarm == 23:
                    break
                # 应答文本也可能带 alarm
                step = 0.25
                if wait(step):
                    break
                t_left -= step
            if stopped():
                record("Alarm:23", None, "已停止")
            elif alarm == 23:
                record("松刀后 M03→Alarm:23", True, "ALARM:23 紧刀未确认")
            elif alarm is not None:
                record(
                    "松刀后 M03→Alarm:23",
                    False,
                    f"得到 Alarm:{alarm}（期望 23；勿用 22）",
                )
            else:
                record(
                    "松刀后 M03→Alarm:23",
                    False,
                    "未观察到 Alarm:23（门开静默拦截或末端离线时可能不同）",
                )
            try:
                send("M05")
            except Exception:
                pass
            try:
                send("$X")
            except Exception:
                pass
            wait(0.3)
            _send_log(send, log, "恢复紧刀", "M233")
            if wait_ms_bit is not None:
                wait_ms_bit(CM_BIT, (1,), 45.0)

        log(report.summary())
        for name, mark, detail in report.rows:
            log(f"  {mark:4}  {name}: {detail}")
    except Exception as e:
        record("异常", False, str(e))
        try:
            send("M05")
        except Exception:
            pass
        log(report.summary())
    return report
