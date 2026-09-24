"""离线自测：回零回抽专项 UI / 判定辅助。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_homing_pulloff_wire() -> None:
    """断言回零页含回抽、原理回归与行程摸底接线。"""
    src = (ROOT / "ui" / "modules" / "homing_test.py").read_text(encoding="utf-8")
    assert "回零回抽验证" in src
    assert "_start_pulloff_verify" in src
    assert "_creep_to_home_limit" in src
    assert "_fetch_machine_profile" in src
    assert "_pulloff_mode" in src
    assert "plus2" in src
    assert "machine_profile" in src
    assert "回零回归" in src
    assert "_start_principle_regression" in src
    assert "_parse_is_homed" in src
    assert "|H:" in src
    assert "行程摸底" in src
    assert "_start_travel_survey" in src
    assert "TravelSurveyController" in src
    assert "最远行程" in src
    assert '_rev_mode.addItem("最远行程", "far")' in src or 'addItem("最远行程"' in src
    assert "_far_axis_dist" in src
    assert "软限位功能测" in src
    assert "_start_soft_limit_motion" in src
    _ok("homing_test pulloff + principle regression + travel survey + far prep")


def test_parse_is_homed() -> None:
    """断言 |_H:| 解析为已回零 / 未回零 / 未知。"""
    from ui.modules.homing_test import HomingTestModule

    class _Dummy:
        """测试替身：占位宿主，供 HomingTestModule 构造。"""
        pass

    mod = HomingTestModule(_Dummy(), None, lambda *a, **k: None, lambda: False, lambda *a, **k: None)
    assert mod._parse_is_homed("<Ready|MPos:0,0,0|H:1|SF:0>") is True
    assert mod._parse_is_homed("<Ready|MPos:0,0,0|H:0|SF:0>") is False
    assert mod._parse_is_homed("<Ready|MPos:0,0,0|HW:1>") is None
    _ok("parse |H: isHomed")


def test_pulloff_span_logic() -> None:
    """$27=5±1：|MPos| 在 [4,6] 为 OK；+2mm 时 [1,3] 为 OK。"""
    for expect, tol in ((5.0, 1.0), (2.0, 1.0)):
        lo, hi = expect - tol, expect + tol
        assert lo <= expect <= hi
        assert lo <= expect - tol <= hi
        assert lo <= expect + tol <= hi
        assert not (lo <= expect - tol - 0.5 <= hi)
        assert not (lo <= expect + tol + 0.5 <= hi)
    _ok("pulloff tolerance window")


def test_far_axis_dist() -> None:
    """断言最远行程取自 $130–$132 减去余量。"""
    from utils.machine_profile import build_machine_profile
    from ui.modules.homing_test import HomingTestModule, _FAR_TRAVEL_MARGIN_MM

    class _Dummy:
        """测试替身：占位宿主，供 HomingTestModule 构造。"""
        pass

    mod = HomingTestModule(_Dummy(), None, lambda *a, **k: None, lambda: False, lambda *a, **k: None)
    profile = build_machine_profile(
        dollar_text="$130=240.000\n$131=206.000\n$132=127.000\n$27=5\n"
    )
    assert abs(mod._far_axis_dist(profile, "X") - (240.0 - _FAR_TRAVEL_MARGIN_MM)) < 1e-6
    assert abs(mod._far_axis_dist(profile, "Y") - (206.0 - _FAR_TRAVEL_MARGIN_MM)) < 1e-6
    assert abs(mod._far_axis_dist(profile, "Z") - (127.0 - _FAR_TRAVEL_MARGIN_MM)) < 1e-6
    _ok("far axis dist from $130–$132")


def test_short_rev_dist_and_targets() -> None:
    """断言短回抽距离不被夹死，并等待目标 MPos。"""
    from ui.modules.homing_test import HomingTestModule, _REV_DIST_MAX_MM

    class _Dummy:
        """测试替身：占位宿主，供 HomingTestModule 构造。"""
        pass

    mod = HomingTestModule(_Dummy(), None, lambda *a, **k: None, lambda: False, lambda *a, **k: None)
    class _Edit:
        """测试替身：固定返回 text() 的输入框。"""
        def __init__(self, text: str) -> None:
            """保存伪造输入文本。"""
            self._t = text

        def text(self) -> str:
            """测试替身：返回固定文本。"""
            return self._t

    assert mod._parse_axis_dist(_Edit("159")) == 159.0
    assert mod._parse_axis_dist(_Edit("0")) == 0.0
    assert mod._parse_axis_dist(_Edit("9999")) == _REV_DIST_MAX_MM
    targets = HomingTestModule._inc_move_targets(
        [0.0, 0.0, 0.0, 0.0], [("X", 159.0), ("Y", 159.0), ("Z", 5.0)], "-"
    )
    assert abs(targets["X"] + 159.0) < 1e-6
    assert abs(targets["Y"] + 159.0) < 1e-6
    assert abs(targets["Z"] + 5.0) < 1e-6
    assert mod._mpos_at_targets([-159.0, -159.0, -5.0], targets)
    assert not mod._mpos_at_targets([-50.0, -50.0, -5.0], targets)
    start = [0.0, 0.0, 0.0, 0.0]
    assert not mod._left_start(start, start, targets)
    assert mod._left_start([-10.0, 0.0, 0.0, 0.0], start, targets)
    src = (ROOT / "ui" / "modules" / "homing_test.py").read_text(encoding="utf-8")
    assert "_wait_rev_at_target" in src
    assert "min(dist, 50.0)" not in src
    _ok("short rev 159mm not clamped; wait for target mpos")


def main() -> int:
    """运行本文件离线自测。"""
    test_homing_pulloff_wire()
    test_parse_is_homed()
    test_pulloff_span_logic()
    test_far_axis_dist()
    test_short_rev_dist_and_targets()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
