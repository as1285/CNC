# -*- coding: utf-8 -*-
"""离线自测：OTA 回退 $REV 协议拼装与 $V 分区解析。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ota_rollback import (
    OTA_ROLLBACK_AUTO_ITEMS,
    OTA_ROLLBACK_BAD_COMMANDS,
    OTA_ROLLBACK_TARGETS,
    UPGRADE_KEY_TO_ROLLBACK_KEY,
    build_rev_command,
    clamp_loop_count,
    format_zones_brief,
    opposite_zone,
    read_all_module_zones,
    read_target_zone,
    response_looks_rejected,
    rollback_auto_item_by_key,
    rollback_target_by_key,
    rollback_target_by_rev_id,
    unexpected_zone_changes,
)


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_build_rev_command() -> None:
    """断言协议各模块命令与非法参数。"""
    assert build_rev_command(0, "A") == "$REV=0=A"
    assert build_rev_command(1, "b") == "$REV=1=B"
    assert build_rev_command(3, "A") == "$REV=3=A"
    assert build_rev_command(4, "A") == "$REV=4=A"
    assert build_rev_command(5, "B") == "$REV=5=B"
    assert build_rev_command(6, "B") == "$REV=6=B"
    try:
        build_rev_command(2, "A")
        raise AssertionError("id=2 should fail")
    except ValueError:
        pass
    try:
        build_rev_command(0, "C")
        raise AssertionError("zone C should fail")
    except ValueError:
        pass
    _ok("build $REV command")


def test_target_map() -> None:
    """断言回退编号与升级命令码不是同一套。"""
    assert rollback_target_by_rev_id(0)["label"] == "主控"
    assert rollback_target_by_rev_id(1)["label"] == "刀库"
    assert rollback_target_by_rev_id(6)["label"] == "副控制器"
    assert rollback_target_by_rev_id(4)["label"] == "第四轴"
    assert rollback_target_by_rev_id(5)["label"] == "虎钳"
    assert rollback_target_by_rev_id(2) is None
    mag = rollback_target_by_key("magazine_tool")
    assert mag["rev_id"] == 1
    assert mag["rev_id"] != 6
    ids = {t["rev_id"] for t in OTA_ROLLBACK_TARGETS}
    assert ids == {0, 1, 3, 4, 5, 6}
    _ok("rollback id map")


def test_read_zone_and_opposite() -> None:
    """断言 $V 文本能读出 A/B，副控兼容两个字段名。"""
    sample = (
        "[main-version:1.2.3-B,magazine_tool-version:0.9.1-A,"
        "spindle_end-version:2.0.0_b,vice-version:3.1.0/a,"
        "extended-axis-version:0.1.0-A,extended-vise-version:0.2.0-B]"
    )
    main = rollback_target_by_key("main")
    mag = rollback_target_by_key("magazine_tool")
    end = rollback_target_by_key("spindle_end")
    sub = rollback_target_by_key("sub_controller")
    z, text = read_target_zone(sample, main)
    assert z == "b" and "1.2.3-B" in text
    z, _ = read_target_zone(sample, mag)
    assert z == "a"
    z, _ = read_target_zone(sample, end)
    assert z == "b"
    z, _ = read_target_zone(sample, sub)
    assert z == "a"
    axis = rollback_target_by_key("extended_axis")
    vise = rollback_target_by_key("extended_vise")
    z, _ = read_target_zone(sample, axis)
    assert z == "a"
    z, _ = read_target_zone(sample, vise)
    assert z == "b"
    assert opposite_zone("a") == "B"
    assert opposite_zone("B") == "A"
    _ok("parse $V zone")


def test_reject_detect() -> None:
    """断言 error 回包判失败，空应答不误判。"""
    assert response_looks_rejected("error:2")
    assert response_looks_rejected("FAIL")
    assert not response_looks_rejected("")
    assert not response_looks_rejected("ok")
    _ok("reject detect")


def test_auto_catalog_and_zones() -> None:
    """断言自动化项、非法命令表与各模块快照。"""
    keys = [i["key"] for i in OTA_ROLLBACK_AUTO_ITEMS]
    assert len(keys) == len(set(keys))
    assert rollback_auto_item_by_key("rev_main_pingpong")["uses_loop"]
    assert "ab_upgrade" not in keys
    assert "$REV=2=A" in OTA_ROLLBACK_BAD_COMMANDS
    assert "$REV=4=A" not in OTA_ROLLBACK_BAD_COMMANDS
    assert "$REV=5=A" not in OTA_ROLLBACK_BAD_COMMANDS
    assert "$REV=0=C" in OTA_ROLLBACK_BAD_COMMANDS
    assert clamp_loop_count("3") == 3
    assert clamp_loop_count("x") == 1
    sample = (
        "[main-version:1.0.0-B,magazine_tool-version:1.0.1-A,"
        "spindle_end-version:1.0.2-A,vice-version:1.0.3-B,"
        "extended-axis-version:0.1.0-A,extended-vise-version:0.2.0-B]"
    )
    zones = read_all_module_zones(sample)
    assert zones["main"][0] == "b"
    assert zones["sub_controller"][0] == "b"
    after = dict(zones)
    after["magazine_tool"] = ("b", "1.0.1-B")
    assert unexpected_zone_changes(zones, after, "main") == ["magazine_tool"]
    assert unexpected_zone_changes(zones, after, "magazine_tool") == []
    brief = format_zones_brief(zones)
    assert "主控=B" in brief and "刀库=A" in brief
    assert "第四轴=A" in brief and "虎钳=B" in brief
    assert UPGRADE_KEY_TO_ROLLBACK_KEY["main"] == "main"
    assert UPGRADE_KEY_TO_ROLLBACK_KEY["extended_axis"] == "extended_axis"
    assert UPGRADE_KEY_TO_ROLLBACK_KEY["extended_vise"] == "extended_vise"
    _ok("auto catalog + zone snapshot")


def test_upgrade_target_version_fields() -> None:
    """虎钳/副控升级目标必须读对 $V 字段，不能互相串。"""
    from ui.modules.ota_upgrade import OTA_UPGRADE_TARGETS, extract_version_text

    by_key = {t["key"]: t for t in OTA_UPGRADE_TARGETS}
    assert by_key["extended_vise"]["version_field"] == "extended-vise-version"
    assert by_key["sub_controller"]["version_field"] == "vice-version"
    sample = (
        "vice-version:1.0.10-b\n"
        "extended-vise-version:1.0.4-b\n"
        "main-version:1.0.40-b"
    )
    assert extract_version_text(sample, "extended-vise-version") == "1.0.4-b"
    assert extract_version_text(sample, "vice-version") == "1.0.10-b"
    vise = rollback_target_by_key("extended_vise")
    z, text = read_target_zone(sample, vise)
    assert z == "b" and text == "1.0.4-b"
    _ok("upgrade/rollback vise version fields")


def main() -> int:
    """运行本文件离线自测。"""
    test_build_rev_command()
    test_target_map()
    test_read_zone_and_opposite()
    test_reject_detect()
    test_auto_catalog_and_zones()
    test_upgrade_target_version_fields()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
