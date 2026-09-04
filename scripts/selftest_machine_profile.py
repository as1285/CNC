"""离线自测：machine_profile 解析与回抽门控。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.machine_profile import (
    NEW_PULLOFF_EXTRA_MM,
    build_machine_profile,
    fallback_profile,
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


def test_pulloff_modes() -> None:
    """断言回抽期望随 auto/plus2 与旧版门控变化。"""
    p = build_machine_profile(
        dollar_text="$27=5\n$130=240\n$131=206\n$132=127\n",
        version_text="[main-version:1.0.17],[vice-version:1.0.0]",
    )
    e_auto, n_auto = p.pulloff_expect_mm(mode="auto")
    assert abs(e_auto - 5.0) < 1e-6
    assert "$27" in n_auto
    e2, n2 = p.pulloff_expect_mm(mode="plus2")
    assert abs(e2 - NEW_PULLOFF_EXTRA_MM) < 1e-6
    assert "2" in n2

    old = build_machine_profile(
        dollar_text="$27=5\n$130=240\n",
        version_text="[vice-version:0.5.3]",
    )
    assert old.is_old_version_hint
    e_old, n_old = old.pulloff_expect_mm(mode="plus2")
    assert abs(e_old - 5.0) < 1e-6
    assert "OldVersion" in n_old
    _ok("pulloff mode + OldVersion gate")


def test_geometry() -> None:
    """断言轴几何由行程推导且不含 mid。"""
    p = fallback_profile()
    g = p.axis_geometry("X", expect_mm=5.0, tol_mm=1.0)
    assert g["probe"] >= 15.0
    assert g["retract"] < 0
    assert "mid" not in g
    assert g["travel"] > 0
    _ok("axis geometry from travel")


def test_safe_retract_not_half_travel() -> None:
    """撞限位后只小幅退让：曾用半行程回中，Z 下移 63.5mm 险撞刀库。"""
    from utils.machine_profile import SAFE_RETRACT_FEED, SAFE_RETRACT_MM

    p = fallback_profile()
    for ax in ("X", "Y", "Z"):
        g = p.axis_geometry(ax, expect_mm=2.0, tol_mm=1.0)
        r = g["retract"]
        assert r < 0, (ax, r)
        # 必须远小于半行程；Z 应为 -10 而非 -63.5
        assert abs(r) <= SAFE_RETRACT_MM + 1e-6, (ax, r)
        half_travel = max(20.0, g["travel"] * 0.5)
        assert abs(r) < half_travel / 2, (ax, r, half_travel)
        assert g["retract_feed"] == SAFE_RETRACT_FEED
        assert g["retract_feed"] <= 500.0
    z = p.axis_geometry("Z", expect_mm=2.0, tol_mm=1.0)
    assert abs(z["retract"] - (-10.0)) < 1e-6, z["retract"]

    # 退让必须真正脱离限位：始终大于 回抽期望+容差
    for expect, tol in ((2.0, 1.0), (5.0, 1.0), (40.0, 5.0)):
        g = p.axis_geometry("Z", expect_mm=expect, tol_mm=tol)
        assert abs(g["retract"]) > expect + tol, (expect, tol, g["retract"])

    # 短行程轴也不能停在限位上
    short = build_machine_profile(dollar_text="$130=30.000\n$131=30.000\n$132=30.000\n$27=5.000")
    g = short.axis_geometry("Z", expect_mm=2.0, tol_mm=1.0)
    assert abs(g["retract"]) > 3.0, g["retract"]
    assert abs(g["retract"]) <= 10.0, g["retract"]
    _ok("safe retract replaces half-travel mid (Z -10 @ F300)")


def test_no_half_travel_motion_left() -> None:
    """两处调用点都不得再按 mid 发运动指令，且不得用 F1500 退让。"""
    b53 = (ROOT / "utils" / "branch53_regression_auto.py").read_text(encoding="utf-8")
    assert 'geom["retract"]' in b53
    assert 'geom["mid"]' not in b53, "回抽验证不应再回行程中点"
    assert "F1500" not in b53, "退让不应使用快速进给"
    assert "退让脱离限位" in b53

    homing = (ROOT / "ui" / "modules" / "homing_test.py").read_text(encoding="utf-8")
    seg = homing.split("def _unlock_and_retract", 1)[1].split("def _verify_axis_pulloff", 1)[0]
    assert '"retract"' in seg
    assert '["mid"]' not in seg, "回零页退让不应再用行程中点"
    assert "F1500" not in seg, "回零页退让不应使用快速进给"
    assert "g['mid']" not in homing, "回零页日志不应再引用 mid"
    _ok("no half-travel retract motion remains")


def test_homing_ui_wire() -> None:
    """断言回零页已接 machine_profile。"""
    src = (ROOT / "ui" / "modules" / "homing_test.py").read_text(encoding="utf-8")
    assert "回零回抽验证" in src
    assert "_fetch_machine_profile" in src
    assert "_pulloff_mode" in src
    assert "machine_profile" in src
    _ok("homing_test wired to machine_profile")


def main() -> int:
    """运行本文件离线自测。"""
    test_parse_dollar()
    test_parse_version()
    test_parse_report_sn_hwversion()
    test_pulloff_modes()
    test_geometry()
    test_safe_retract_not_half_travel()
    test_no_half_travel_motion_left()
    test_homing_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
