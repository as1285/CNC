"""外设原理回归共用：结果表、发令、状态/MS/版本解析。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

SendFn = Callable[[str | bytes], object]
LogFn = Callable[[str], None]
StopWaitFn = Callable[[float], bool]
QueryStatusFn = Callable[[], str | None]
QueryMsBitFn = Callable[[int], int | None]
WaitMsBitFn = Callable[[int, tuple[int, ...], float], float]

# MS 0-based（与 core/machine_status_parse._MS_FIELDS 一致）
MS_L = 5
MS_AF = 6
MS_SC = 13
MS_FA = 14
MS_EV = 15
MS_SE = 16
MS_TK = 19
MS_FSW = 20
MS_LSW = 21
MS_RSW = 22
MS_TD = 27
MS_CM = 28
MS_PM = 29
MS_C = 30
MS_B = 31
MS_LA2 = 36
MS_VCS = 37


@dataclass
class PrincipleReport:
    """PASS/FAIL/SKIP 汇总。"""

    title: str = "原理回归"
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
        return f"{st} | {self.title} PASS {p} / FAIL {f} / SKIP {s}"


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


def parse_version_field(text: str, key: str) -> str:
    """从 $V 类文本提取指定版本字段。"""
    m = re.search(rf"{re.escape(key)}\s*:\s*([^,\]\|]+)", text or "", re.IGNORECASE)
    return (m.group(1).strip() if m else "") or ""


def version_online(ver: str) -> bool:
    """版本串非空且不是 0.0.0 视为在线。"""
    v = (ver or "").strip()
    return bool(v) and v not in ("0.0.0", "0", "0.0")


def parse_mpos_a(text: str) -> float | None:
    """从状态行解析第四轴机械坐标。"""
    m = re.search(r"MPos:([^|>\r\n]+)", text or "", re.IGNORECASE)
    if not m:
        return None
    parts = [p.strip() for p in m.group(1).split(",") if p.strip() != ""]
    if len(parts) < 4:
        return None
    try:
        return float(parts[3])
    except ValueError:
        return None


def send_log(send: SendFn, log: LogFn, label: str, cmd: str | bytes) -> None:
    """先打日志再下发队列或实时指令。"""
    if isinstance(cmd, (bytes, bytearray)):
        txt = " ".join(f"0x{b:02X}" for b in cmd)
    else:
        txt = str(cmd)
    log(f"  {label}: {txt}")
    send(cmd)


def record(report: PrincipleReport, log: LogFn, name: str, ok: bool | None, detail: str) -> None:
    """写入报告一行并同步打到日志。"""
    report.add(name, ok, detail)
    mark = "PASS" if ok is True else ("FAIL" if ok is False else "SKIP")
    log(f"  [{mark}] {name}: {detail}")
