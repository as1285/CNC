# -*- coding: utf-8 -*-
"""对刀本地快照：保存 / 解析自测。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.tool_setting_snapshot import (  # noqa: E402
    TOOL_SETTING_PARAM_IDS,
    build_snapshot,
    format_params_as_dollar_lines,
    load_snapshot_file,
    parse_snapshot,
    save_snapshot_file,
    tool_setting_snapshot_path,
)


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_param_ids_cover_tool_and_magazine() -> None:
    """断言快照参数号覆盖对刀与刀库、排除无关号。"""
    assert 200 in TOOL_SETTING_PARAM_IDS and 202 in TOOL_SETTING_PARAM_IDS
    assert 210 in TOOL_SETTING_PARAM_IDS and 245 in TOOL_SETTING_PARAM_IDS
    assert 203 not in TOOL_SETTING_PARAM_IDS
    assert 209 not in TOOL_SETTING_PARAM_IDS
    _ok("param id range")


def test_build_and_parse_roundtrip() -> None:
    """断言构建/解析往返且过滤未知参数。"""
    params = {200: "1", 210: "-1.736", 245: "-40.000", 999: "ignore"}
    snap = build_snapshot(params, saved_at="2026-08-24 10:00:00")
    assert snap["version"] == 1
    assert "999" not in snap["params"]
    out, when = parse_snapshot(snap)
    assert when == "2026-08-24 10:00:00"
    assert out[200] == "1"
    assert out[210] == "-1.736"
    assert out[245] == "-40.000"
    _ok("build/parse roundtrip")


def test_save_load_file() -> None:
    """断言快照文件保存加载与默认路径。"""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config" / "tool_setting_snapshot.json"
        params = {201: "12.5", 211: "-31.561", 228: "1.0"}
        save_snapshot_file(path, params)
        loaded, _when = load_snapshot_file(path)
        assert loaded == params
        # path helper under custom root
        assert tool_setting_snapshot_path(Path(tmp)) == path
    _ok("save/load file")


def test_format_magazine_only() -> None:
    """断言 only_magazine 只输出刀库 $ 行。"""
    text = format_params_as_dollar_lines(
        {200: "0", 210: "1.0", 211: "2.0"}, only_magazine=True
    )
    assert "$200=" not in text
    assert "$210=1.0" in text
    assert "$211=2.0" in text
    _ok("format magazine-only lines")


def test_parse_rejects_empty() -> None:
    """断言空 params 快照抛 ValueError。"""
    try:
        parse_snapshot({"version": 1, "params": {}})
    except ValueError:
        _ok("reject empty params")
        return
    raise AssertionError("expected ValueError")


def main() -> int:
    """运行本文件离线自测。"""
    test_param_ids_cover_tool_and_magazine()
    test_build_and_parse_roundtrip()
    test_save_load_file()
    test_format_magazine_only()
    test_parse_rejects_empty()
    print("selftest_tool_setting_snapshot: all passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
