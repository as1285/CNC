# -*- coding: utf-8 -*-
"""OTA 回退：``$REV=id=A|B`` 把指定模块切到 A/B 分区。

id=0 主控、id=1 刀库、id=3 主轴末端、id=4 第四轴、id=5 虎钳、id=6 副控制器。
与升级页 Bootloader 命令码不是同一套（升级 0x06 是刀库，这里 6 是副控）。
"""
from __future__ import annotations

import re

OTA_ROLLBACK_REV_IDS = frozenset({0, 1, 3, 4, 5, 6})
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
        "key": "extended_axis",
        "label": "第四轴",
        "rev_id": 4,
        "version_fields": ("extended-axis-version",),
        "may_reboot": False,
    },
    {
        "key": "extended_vise",
        "label": "虎钳",
        "rev_id": 5,
        "version_fields": ("extended-vise-version",),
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
    # 停在空白/逗号/括号，避免多行 $V 把后续字段粘进来。
    m = re.search(
        rf"{re.escape(version_field)}:\s*([^\s,\]|;]+)",
        response,
        re.IGNORECASE,
    )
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


def read_all_module_zones(response: str) -> dict[str, tuple[str | None, str]]:
    """从一次 ``$V`` 读取各回退模块分区。"""
    return {t["key"]: read_target_zone(response, t) for t in OTA_ROLLBACK_TARGETS}


def unexpected_zone_changes(
    before: dict[str, tuple[str | None, str]],
    after: dict[str, tuple[str | None, str]],
    changed_key: str | None = None,
) -> list[str]:
    """返回不该变却变了的模块 key。"""
    bad: list[str] = []
    for key, (zone0, _) in before.items():
        if changed_key and key == changed_key:
            continue
        zone1 = (after.get(key) or (None, ""))[0]
        if zone0 and zone1 and zone0 != zone1:
            bad.append(key)
    return bad


def format_zones_brief(zones: dict[str, tuple[str | None, str]]) -> str:
    """各模块分区一句话。"""
    parts: list[str] = []
    for target in OTA_ROLLBACK_TARGETS:
        zone, text = zones.get(target["key"], (None, ""))
        mark = zone.upper() if zone else "?"
        extra = f" {text}" if text and zone else ""
        parts.append(f"{target['label']}={mark}{extra}")
    return "；".join(parts)


# 自动化测试项（测试下拉里的 data）
OTA_ROLLBACK_AUTO_ITEMS: tuple[dict, ...] = (
    {
        "key": "rev_current_flip",
        "title": "回退-当前模块切到另一套",
        "uses_loop": True,
        "touches_main": False,
    },
    {
        "key": "rev_main_flip",
        "title": "回退-主控切到另一套",
        "uses_loop": True,
        "touches_main": True,
    },
    {
        "key": "rev_periph_each",
        "title": "回退-外设各切一次",
        "uses_loop": True,
        "touches_main": False,
    },
    {
        "key": "rev_same_zone",
        "title": "回退-已经在这套再切一次",
        "uses_loop": True,
        "touches_main": True,
    },
    {
        "key": "rev_main_pingpong",
        "title": "回退-主控两套来回切",
        "uses_loop": True,
        "touches_main": True,
    },
    {
        "key": "rev_bad_cmd",
        "title": "回退-错误命令扫描",
        "uses_loop": False,
        "touches_main": False,
    },
    {
        "key": "rev_after_upgrade",
        "title": "回退-先升级再回滚",
        "uses_loop": True,
        "touches_main": True,
    },
)

# 非法/残缺命令：应被拒绝，各模块分区不变（小写单独观察）
OTA_ROLLBACK_BAD_COMMANDS: tuple[str, ...] = (
    "$REV=2=A",
    "$REV=7=A",
    "$REV=99=A",
    "$REV=-1=A",
    "$REV=0=C",
    "$REV=1=AB",
    "$REV=3=1",
    "$REV",
    "$REV=",
    "$REV==A",
    "$REV=0=",
    "$REV=A=0",
    "$REV=0=A=x",
    "$REV=01=A",
    "$REV=0 =A",
    "$REV =0=A",
)

OTA_ROLLBACK_LOWERCASE_COMMANDS: tuple[str, ...] = (
    "$REV=0=a",
    "$REV=1=b",
)

# 升级目标 key → 回退目标 key
UPGRADE_KEY_TO_ROLLBACK_KEY: dict[str, str] = {
    "main": "main",
    "magazine_tool": "magazine_tool",
    "spindle_end": "spindle_end",
    "extended_axis": "extended_axis",
    "extended_vise": "extended_vise",
    "sub_controller": "sub_controller",
}


def rollback_auto_item_by_key(key: str | None) -> dict | None:
    """按自动化项 key 查找。"""
    for item in OTA_ROLLBACK_AUTO_ITEMS:
        if item["key"] == key:
            return item
    return None


def clamp_loop_count(value) -> int:
    """循环次数至少 1。"""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 1
    return max(1, n)
