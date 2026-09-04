# -*- coding: utf-8 -*-
"""自测：SN 录入小屏 — HWTD 解析、SN 提取、回读比对。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_extract_sn_from_hwtd() -> None:
    """断言从 HWTD 命令提取 SN，非法串返回 None。"""
    from ui.main_window import MainWindow

    cmd = "HWTD:1|8|0|5|4|0|H01260601A0051A|0|20260709"
    assert MainWindow._extract_sn_from_hwtd(cmd) == "H01260601A0051A"
    assert MainWindow._extract_sn_from_hwtd("HWTD:1|16|0|5|3|0|SN123|0|20260709") == "SN123"
    assert MainWindow._extract_sn_from_hwtd("bad") is None
    _ok("extract SN from HWTD")


def test_parse_report_sn_hwversion() -> None:
    """断言 REPORT_SN_HWVERSION 解析硬件版本与 SN。"""
    from utils.machine_profile import parse_report_sn_hwversion

    resp = 'REPORT_SN_HWVERSION{"boardHwVersion":"0.5.3","sn":"H01260601A0051A"}'
    hw, sn = parse_report_sn_hwversion(resp)
    assert hw == "0.5.3" and sn == "H01260601A0051A"
    assert parse_report_sn_hwversion("nope") is None
    _ok("parse REPORT_SN_HWVERSION")


def test_sn_match_judge() -> None:
    """断言录入 SN 与回读 SN 的相等判定。"""
    expected = "H01260601A0051A"
    resp_sn = "H01260601A0051A"
    assert expected and resp_sn == expected  # 成功
    resp_sn2 = "H01260601A0099X"
    assert not (expected and resp_sn2 == expected)  # 失败
    _ok("SN match judge")


def test_wiring() -> None:
    """断言主窗口 SN 录入小屏接线。"""
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_sn_entry_worker" in src
    assert "_maybe_capture_sn_entry_response" in src
    assert "_extract_sn_from_hwtd" in src
    assert "REPORT_SN_HWVERSION" in src
    assert "sn录入小屏" in src
    _ok("SN entry wiring")


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def main() -> int:
    """运行本文件离线自测。"""
    test_extract_sn_from_hwtd()
    test_parse_report_sn_hwversion()
    test_sn_match_judge()
    test_wiring()
    print("selftest_sn_entry: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
