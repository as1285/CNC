"""解析 ``$$`` 参数、``$V`` 版本和小屏上报的硬件版本 / SN。"""

from __future__ import annotations

import re

from core.machine_param_settings import (
    parse_dollar_settings_from_lines,
    parse_dollar_settings_from_rx as parse_dollar_settings_str_from_rx,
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
