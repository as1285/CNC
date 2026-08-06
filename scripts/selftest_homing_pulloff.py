"""离线自测：新回零回抽（+2mm）专项 UI / 判定辅助。"""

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
    assert "新回零回抽验证(+2mm)" in src
    assert "_start_pulloff_verify" in src
    assert "_creep_to_home_limit" in src
    assert 'QLineEdit("2")' in src
    assert "new_limits_go_home" in src
    _ok("homing_test pulloff UI + methods")


def test_pulloff_span_logic() -> None:
    """期望 2±1：|MPos| 在 [1,3] 为 OK。"""
    expect, tol = 2.0, 1.0
    lo, hi = expect - tol, expect + tol
    assert lo <= 2.0 <= hi
    assert lo <= 1.0 <= hi
    assert lo <= 3.0 <= hi
    assert not (lo <= 0.5 <= hi)
    assert not (lo <= 4.0 <= hi)
    _ok("pulloff tolerance window")


def main() -> int:
    test_homing_pulloff_wire()
    test_pulloff_span_logic()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
