"""从 ``$$`` / ``$V`` 解析机台行程与回零回抽等参数，供专项测试使用。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from core.machine_param_settings import (
    parse_dollar_settings_from_lines,
    parse_dollar_settings_from_rx as parse_dollar_settings_str_from_rx,
)

# 固件侧 OldVersion 启发式：这些副控/主控版本走标准 $27 回抽，无固定 +2mm
_OLD_VERSION_HINTS = ("0.5.3", "0.5.4", "1.2.3")

DEFAULT_HOMING_PULLOFF_MM = 5.0
DEFAULT_TRAVEL = {"X": 240.0, "Y": 206.0, "Z": 127.0}
NEW_PULLOFF_EXTRA_MM = 2.0

# 撞限位后的退让：只脱离限位，不跑到行程中点（半行程回中曾在 Z 轴险撞刀库）
SAFE_RETRACT_MM = 10.0
SAFE_RETRACT_FEED = 300.0


@dataclass
class MachineProfile:
    """机台参数快照（一次 ``$$``/``$V`` 查询结果）。"""

    settings: dict[int, float] = field(default_factory=dict)
    main_version: str = ""
    vice_version: str = ""
    extended_axis_version: str = ""
    raw_v: str = ""
    source: str = ""  # "$$+$V" / "$$" / "fallback"

    @property
    def homing_pulloff_mm(self) -> float:
        """读取 $27 回抽量，缺省用默认 5mm。"""
        v = self.settings.get(27)
        if v is None or v <= 0:
            return DEFAULT_HOMING_PULLOFF_MM
        return float(v)

    def travel_mm(self, axis: str) -> float:
        """按轴读取 $130–$133 行程，缺省用内置默认。"""
        key = {"X": 130, "Y": 131, "Z": 132, "A": 133}.get((axis or "").upper())
        if key is None:
            return DEFAULT_TRAVEL.get((axis or "X").upper(), 200.0)
        v = self.settings.get(key)
        if v is None or abs(v) < 1e-6:
            return DEFAULT_TRAVEL.get((axis or "X").upper(), 200.0)
        return abs(float(v))

    @property
    def is_old_version_hint(self) -> bool:
        """副控/主控版本串命中已知 OldVersion 列表。"""
        blob = " ".join(
            (
                self.main_version,
                self.vice_version,
                self.extended_axis_version,
                self.raw_v,
            )
        )
        return any(h in blob for h in _OLD_VERSION_HINTS)

    def pulloff_expect_mm(self, *, mode: str) -> tuple[float, str]:
        """按判定模式返回 (期望回抽 mm, 说明)。

        mode:
          - ``auto`` / ``dollar27``: 用 ``$27``（当前固件树默认行为）
          - ``plus2``: 固定 +2mm；OldVersion 自动回退到 ``$27``
        """
        m = (mode or "auto").strip().lower()
        pulloff = self.homing_pulloff_mm
        if m in ("plus2", "new", "+2", "2mm"):
            if self.is_old_version_hint:
                return (
                    pulloff,
                    f"新逻辑(+2mm)被 OldVersion 门控拦截 → 改用 $27={pulloff:g}",
                )
            return (
                NEW_PULLOFF_EXTRA_MM,
                f"新逻辑(+2mm)；$27={pulloff:g}（对照）",
            )
        note = f"标准回抽 $27={pulloff:g}"
        if m in ("auto",):
            note = f"自动→{note}"
        if self.is_old_version_hint:
            note += "（OldVersion 提示）"
        return pulloff, note

    def axis_geometry(
        self, axis: str, *, expect_mm: float, tol_mm: float
    ) -> dict[str, float]:
        """回抽逼近/退让几何：正向逼近略超过期望，撞限位后只做小幅负向退让。

        ``retract`` 取「刚好脱离限位」的小回退（默认 10mm），而非行程中点：
        Z 轴半行程回中会从限位附近一路下移数十毫米，途中可能撞刀库/工件，
        且这段距离与被测的回抽量无关，纯属多余行程。
        """
        ax = (axis or "X").upper()
        travel = self.travel_mm(ax)
        probe = max(expect_mm + tol_mm + 5.0, 15.0, expect_mm * 2.0)
        # 不超过行程的 15%，避免冲过太远（正方向过零）
        probe = min(probe, max(15.0, travel * 0.15))
        # 退让优先取 SAFE_RETRACT_MM 并夹到行程 20% 以内；但下限是「必须真正脱离
        # 限位」（回抽量 + 容差 + 余量），宁可超过 20% 也不能停在限位上。
        need = expect_mm + tol_mm + 2.0
        retract = -max(need, min(SAFE_RETRACT_MM, travel * 0.2))
        return {
            "probe": probe,
            "retract": retract,
            "retract_feed": SAFE_RETRACT_FEED,
            "travel": travel,
        }

    def summary(self) -> str:
        """一行摘要 $27/行程与主副控版本。"""
        return (
            f"$27={self.homing_pulloff_mm:g} "
            f"$130={self.travel_mm('X'):g} "
            f"$131={self.travel_mm('Y'):g} "
            f"$132={self.travel_mm('Z'):g} "
            f"main={self.main_version or '?'} "
            f"vice={self.vice_version or '?'} "
            f"src={self.source or '?'}"
        )


def _settings_to_float(raw: dict[int, str | float]) -> dict[int, float]:
    """把 $N 映射规范成 int→float。"""
    out: dict[int, float] = {}
    for k, v in (raw or {}).items():
        try:
            out[int(k)] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def parse_dollar_settings_numeric(text: str | bytes | None) -> dict[int, float]:
    """从文本或原始回包提取 ``$N=值`` → float。"""
    if text is None:
        return {}
    if isinstance(text, (bytes, bytearray)):
        return _settings_to_float(parse_dollar_settings_str_from_rx(bytes(text)))
    s = str(text)
    lines = [ln.strip() for ln in s.replace("\r\n", "\n").split("\n") if ln.strip()]
    out = _settings_to_float(parse_dollar_settings_from_lines(lines))
    if out:
        return out
    # 行内夹杂时用全局正则兜底
    return _settings_to_float(
        {int(a): b for a, b in re.findall(r"\$(\d+)\s*=\s*([^\s\r\n;]+)", s)}
    )


def parse_version_report(text: str) -> dict[str, str]:
    """解析 ``$V`` / ``[main-version:…]`` 风格版本串（含 ``*-hwd`` 硬件版本）。"""
    t = text or ""
    out: dict[str, str] = {"raw": t.strip()[:500]}
    for m in re.finditer(
        r"([A-Za-z0-9_-]+-(?:version|hwd))\s*:\s*([^,\]\|]+)",
        t,
        re.IGNORECASE,
    ):
        out[m.group(1).strip().lower()] = m.group(2).strip()
    if "main-version" not in out:
        m = re.search(r"(?<![A-Za-z0-9_-])version\s*:\s*([^,\]\|]+)", t, re.IGNORECASE)
        if m:
            out["main-version"] = m.group(1).strip()
    return out


def parse_report_sn_hwversion(text: str) -> tuple[str, str] | None:
    """解析小屏 ``REPORT_SN_HWVERSION{...}``，返回 ``(boardHwVersion, sn)``。"""
    import json

    t = text or ""
    if "REPORT_SN_HWVERSION" not in t:
        return None
    start = t.find("{")
    end = t.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(t[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    hw = str(data.get("boardHwVersion") or data.get("board_hw_version") or "").strip()
    sn = str(data.get("sn") or data.get("SN") or "").strip()
    if not hw and not sn:
        return None
    return hw, sn


def build_machine_profile(
    *,
    dollar_text: str | bytes | None = None,
    version_text: str | None = None,
    settings: dict[int, float] | None = None,
) -> MachineProfile:
    """合并 ``$$`` 与 ``$V`` 结果为 MachineProfile。"""
    parsed = dict(settings or {})
    if dollar_text is not None:
        parsed.update(parse_dollar_settings_numeric(dollar_text))
    vers = parse_version_report(version_text or "")
    src_parts = []
    if parsed:
        src_parts.append("$$")
    if vers.get("main-version") or vers.get("vice-version"):
        src_parts.append("$V")
    if not src_parts:
        src_parts.append("fallback")
    return MachineProfile(
        settings=parsed,
        main_version=vers.get("main-version", ""),
        vice_version=vers.get("vice-version", ""),
        extended_axis_version=vers.get("extended-axis-version", ""),
        raw_v=vers.get("raw", ""),
        source="+".join(src_parts),
    )


def fallback_profile() -> MachineProfile:
    """无固件回包时的默认 profile（与历史 AXIS_SOFT 量级接近）。"""
    return MachineProfile(
        settings={
            27: DEFAULT_HOMING_PULLOFF_MM,
            130: DEFAULT_TRAVEL["X"],
            131: DEFAULT_TRAVEL["Y"],
            132: DEFAULT_TRAVEL["Z"],
        },
        source="fallback",
    )
