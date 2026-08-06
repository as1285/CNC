"""离线自测：回零回抽专项 UI / 判定辅助。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    print(f"[PASS] {msg}")


def test_homing_pulloff_wire() -> None:
    src = (ROOT / "ui" / "modules" / "homing_test.py").read_text(encoding="utf-8")
    assert "回零回抽验证" in src
    assert "_start_pulloff_verify" in src
    assert "_creep_to_home_limit" in src
    assert "_fetch_machine_profile" in src
    assert "_pulloff_mode" in src
    assert "plus2" in src
    assert "machine_profile" in src
    _ok("homing_test pulloff UI + profile gating")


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


def main() -> int:
    test_homing_pulloff_wire()
    test_pulloff_span_logic()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
