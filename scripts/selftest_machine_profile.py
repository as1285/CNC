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
    print(f"[PASS] {msg}")


def test_parse_dollar() -> None:
    text = "$27=5.000\n$130=240.000\n$131=206.000\n$132=127.000\nok\n"
    d = parse_dollar_settings_numeric(text)
    assert abs(d[27] - 5.0) < 1e-6
    assert abs(d[130] - 240.0) < 1e-6
    assert abs(d[132] - 127.0) < 1e-6
    _ok("parse $$ numeric")


def test_parse_version() -> None:
    text = "[main-version:1.0.17],[vice-version:0.5.3],[extended-axis-version:0.0.0]"
    v = parse_version_report(text)
    assert v["main-version"] == "1.0.17"
    assert v["vice-version"] == "0.5.3"
    _ok("parse $V fields")


def test_pulloff_modes() -> None:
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
    assert not old.supports_plus2_pulloff(mode="plus2")
    _ok("pulloff mode + OldVersion gate")


def test_geometry() -> None:
    p = fallback_profile()
    g = p.axis_geometry("X", expect_mm=5.0, tol_mm=1.0)
    assert g["probe"] >= 15.0
    assert g["mid"] < 0
    assert g["travel"] > 0
    _ok("axis geometry from travel")


def test_homing_ui_wire() -> None:
    src = (ROOT / "ui" / "modules" / "homing_test.py").read_text(encoding="utf-8")
    assert "回零回抽验证" in src
    assert "_fetch_machine_profile" in src
    assert "_pulloff_mode" in src
    assert "machine_profile" in src
    _ok("homing_test wired to machine_profile")


def main() -> int:
    test_parse_dollar()
    test_parse_version()
    test_pulloff_modes()
    test_geometry()
    test_homing_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
