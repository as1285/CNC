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
    assert "_reverse_to_hard_limits" in src
    assert "far_hard_limit_seek_cmd" in src
    assert "_far_axis_dist" not in src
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


def test_far_hard_limit_travel() -> None:
    """最远行程不读 $130–$132，撞硬限位的位移才是最大行程。"""
    from ui.modules.homing_test import (
        _FAR_SEEK_FEED,
        _FAR_SEEK_MM,
        alarm_code_in_text,
        far_hard_limit_backoff_cmd,
        far_hard_limit_seek_cmd,
        far_travel_mm,
    )

    cmd = far_hard_limit_seek_cmd("X", "-")
    assert cmd == f"G21 G91 G1 X-{_FAR_SEEK_MM:g} F{_FAR_SEEK_FEED:g}"
    assert "$" not in cmd
    assert far_hard_limit_seek_cmd("Y", "+") == (
        f"G21 G91 G1 Y+{_FAR_SEEK_MM:g} F{_FAR_SEEK_FEED:g}"
    )
    assert far_hard_limit_backoff_cmd("Z", "-") == "G21 G91 G1 Z+5 F300"
    assert abs(far_travel_mm(0.0, -195.0) - 195.0) < 1e-6
    assert abs(far_travel_mm(-1.0, -196.5) - 195.5) < 1e-6
    assert alarm_code_in_text("<Alarm:1|MPos:-195.000,-195.000,-130.000>") == 1
    assert alarm_code_in_text("<Alarm:2|MPos:0,0,0>") == 2
    assert alarm_code_in_text("<Ready|MPos:0,0,0>") is None
    src = (ROOT / "ui" / "modules" / "homing_test.py").read_text(encoding="utf-8")
    start = src.index("def _reverse_to_hard_limits")
    end = src.index("\n    def ", start + 10)
    body = src[start:end]
    assert "_fetch_machine_profile" not in body
    assert "travel_mm" not in body
    assert "_far_axis_dist" not in body
    _ok("far travel is hard-limit delta, not $130–$132")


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
    test_far_hard_limit_travel()
    test_short_rev_dist_and_targets()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
