# -*- coding: utf-8 -*-
"""OTA 回退：``$REV=id=A|B`` 把指定模块切到 A/B 分区。

协议编号与升级页 Bootloader 命令码不是同一套：
id=0 主控、id=1 刀库、id=3 主轴末端、id=6 副控制器。
"""
from __future__ import annotations

import re

OTA_ROLLBACK_REV_IDS = frozenset({0, 1, 3, 6})
OTA_ROLLBACK_ZONES = frozenset({"A", "B"})

OTA_ROLLBACK_TARGETS: tuple[dict, ...] = (
    {
        "key": "main",
        "label": "主控",
        "rev_id": 0,
        "version_fields": ("main-version",),
        "may_reboot": True,
    },
    {
        "key": "magazine_tool",
        "label": "刀库",
        "rev_id": 1,
        "version_fields": ("magazine_tool-version",),
        "may_reboot": False,
    },
    {
        "key": "spindle_end",
        "label": "主轴末端",
        "rev_id": 3,
        "version_fields": ("spindle_end-version",),
        "may_reboot": False,
    },
    {
        "key": "sub_controller",
        "label": "副控制器",
        "rev_id": 6,
        "version_fields": ("sub-version", "vice-version"),
        "may_reboot": False,
    },
)


def rollback_target_by_key(key: str | None) -> dict:
    """按 key 查找回退目标；未知则回主控。"""
    for target in OTA_ROLLBACK_TARGETS:
        if target["key"] == key:
            return target
    return OTA_ROLLBACK_TARGETS[0]


def rollback_target_by_rev_id(rev_id: int) -> dict | None:
    """按协议 id 查找回退目标；未定义则 None。"""
    rid = int(rev_id)
    for target in OTA_ROLLBACK_TARGETS:
        if target["rev_id"] == rid:
            return target
    return None


def build_rev_command(rev_id: int, zone: str) -> str:
    """生成 ``$REV=id=A`` / ``$REV=id=B``。"""
    rid = int(rev_id)
    if rid not in OTA_ROLLBACK_REV_IDS:
        raise ValueError(f"不支持的回退编号: {rid}")
    z = str(zone).strip().upper()
    if z not in OTA_ROLLBACK_ZONES:
        raise ValueError(f"分区只能是 A 或 B: {zone}")
    return f"$REV={rid}={z}"


def opposite_zone(zone: str) -> str:
    """当前 A 则另一套为 B，反之亦然。"""
    z = str(zone).strip().upper()
    if z == "A":
        return "B"
    if z == "B":
        return "A"
    raise ValueError(f"无法对 {zone} 取另一套")


def parse_ab_suffix(version_text: str) -> str | None:
    """从版本文本解析 A/B 分区，返回 ``a`` / ``b``。"""
    ver = (version_text or "").strip().lower()
    if not ver:
        return None
    for suffix in ("-a", "_a", "/a"):
        if ver.endswith(suffix):
            return "a"
    for suffix in ("-b", "_b", "/b"):
        if ver.endswith(suffix):
            return "b"
    if ver.endswith("a"):
        return "a"
    if ver.endswith("b"):
        return "b"
    return None


def extract_version_field(response: str, version_field: str) -> str:
    """从 ``$V`` 文本提取指定 version 字段。"""
    if not response or not version_field:
        return ""
    m = re.search(rf"{re.escape(version_field)}:([^,\]|]+)", response, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def read_target_zone(response: str, target: dict) -> tuple[str | None, str]:
    """从 ``$V`` 读取目标模块分区与版本文本。"""
    for field in target.get("version_fields") or ():
        text = extract_version_field(response, field)
        if text:
            return parse_ab_suffix(text), text
    return None, ""


def response_looks_rejected(text: str) -> bool:
    """粗判回退应答是否失败（固件未给专用错误码时看 error/fail）。"""
    low = (text or "").lower()
    if not low.strip():
        return False
    return bool(re.search(r"\berror\b|\bfail\b|未实现|unimplemented", low))
