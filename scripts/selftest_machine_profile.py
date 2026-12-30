"""离线自测：machine_profile 解析参数与版本。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.machine_profile import (
    parse_dollar_settings_numeric,
    parse_version_report,
)


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_parse_dollar() -> None:
    """断言 $$ 数值解析 $27/$130/$132。"""
    text = "$27=5.000\n$130=240.000\n$131=206.000\n$132=127.000\nok\n"
    d = parse_dollar_settings_numeric(text)
    assert abs(d[27] - 5.0) < 1e-6
    assert abs(d[130] - 240.0) < 1e-6
    assert abs(d[132] - 127.0) < 1e-6
    _ok("parse $$ numeric")


def test_parse_version() -> None:
    """断言 $V 字段与打包版本串解析。"""
    text = "[main-version:1.0.17],[vice-version:0.5.3],[extended-axis-version:0.0.0]"
    v = parse_version_report(text)
    assert v["main-version"] == "1.0.17"
    assert v["vice-version"] == "0.5.3"
    packed = (
        "[main-version:1.0.29-a,main-hwd:1.2.3,magazine_tool-version:1.0.8-a,"
        "magazine_tool-hwd:3]"
    )
    v2 = parse_version_report(packed)
    assert v2["main-version"] == "1.0.29-a"
    assert v2["main-hwd"] == "1.2.3"
    assert v2["magazine_tool-hwd"] == "3"
    _ok("parse $V fields")


def test_parse_report_sn_hwversion() -> None:
    """断言 REPORT_SN_HWVERSION 解析硬件版本与 SN。"""
    from utils.machine_profile import parse_report_sn_hwversion

    parsed = parse_report_sn_hwversion(
        'REPORT_SN_HWVERSION{"boardHwVersion":"0.5.3","sn":"H01260601A0053A"}'
    )
    assert parsed == ("0.5.3", "H01260601A0053A")
    assert parse_report_sn_hwversion("ok") is None
    _ok("parse REPORT_SN_HWVERSION")


def test_pulloff_helpers_removed() -> None:
    """回抽验证已从回零页和 5.3 回归里拿掉。"""
    b53 = (ROOT / "utils" / "branch53_regression_auto.py").read_text(encoding="utf-8")
    profile = (ROOT / "utils" / "machine_profile.py").read_text(encoding="utf-8")
    homing = (ROOT / "ui" / "modules" / "homing_test.py").read_text(encoding="utf-8")
    assert "run_pulloff_suite" not in b53
    assert "def pulloff_expect_mm" not in profile
    assert "def axis_geometry" not in profile
    assert "回零回抽验证" not in homing
    assert "def _unlock_and_retract" not in homing
    _ok("pulloff helpers removed")


def test_homing_ui_wire() -> None:
    """回零页不再挂回抽验证与原理回归。"""
    src = (ROOT / "ui" / "modules" / "homing_test.py").read_text(encoding="utf-8")
    assert "回零回抽验证" not in src
    assert "回零原理回归" not in src
    assert "_fetch_machine_profile" not in src
    assert "_pulloff_mode" not in src
    assert "_start_principle_regression" not in src
    _ok("homing page no longer hosts pulloff or principle regression")


def main() -> int:
    """运行本文件离线自测。"""
    test_parse_dollar()
    test_parse_version()
    test_parse_report_sn_hwversion()
    test_pulloff_helpers_removed()
    test_homing_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
