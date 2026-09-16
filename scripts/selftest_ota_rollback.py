# -*- coding: utf-8 -*-
"""离线自测：OTA 回退 $REV 协议拼装与 $V 分区解析。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ota_rollback import (
    OTA_ROLLBACK_TARGETS,
    build_rev_command,
    opposite_zone,
    read_target_zone,
    response_looks_rejected,
    rollback_target_by_key,
    rollback_target_by_rev_id,
)


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_build_rev_command() -> None:
    """断言协议四模块命令与非法参数。"""
    assert build_rev_command(0, "A") == "$REV=0=A"
    assert build_rev_command(1, "b") == "$REV=1=B"
    assert build_rev_command(3, "A") == "$REV=3=A"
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
    assert rollback_target_by_rev_id(2) is None
    mag = rollback_target_by_key("magazine_tool")
    assert mag["rev_id"] == 1
    assert mag["rev_id"] != 6
    ids = {t["rev_id"] for t in OTA_ROLLBACK_TARGETS}
    assert ids == {0, 1, 3, 6}
    _ok("rollback id map")


def test_read_zone_and_opposite() -> None:
    """断言 $V 文本能读出 A/B，副控兼容两个字段名。"""
    sample = (
        "[main-version:1.2.3-B,magazine_tool-version:0.9.1-A,"
        "spindle_end-version:2.0.0_b,vice-version:3.1.0/a]"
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


def main() -> int:
    """运行本文件离线自测。"""
    test_build_rev_command()
    test_target_map()
    test_read_zone_and_opposite()
    test_reject_detect()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
