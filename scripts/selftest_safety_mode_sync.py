# -*- coding: utf-8 -*-
"""离线自测：顶部安全模式与 $$ $49 / MS.SA 同步接线。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    print(f"[PASS] {name}")


def _dollar_value_as_on(raw: str | None) -> bool | None:
    """与 MainWindow._dollar_value_as_on 保持同逻辑（避免拉起整窗）。"""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return float(text) != 0.0
    except ValueError:
        low = text.lower()
        if low in ("on", "true", "yes", "开"):
            return True
        if low in ("off", "false", "no", "关"):
            return False
        return None


def test_dollar_value_as_on() -> None:
    assert _dollar_value_as_on("0") is False
    assert _dollar_value_as_on("0.0") is False
    assert _dollar_value_as_on("1") is True
    assert _dollar_value_as_on("1.0") is True
    assert _dollar_value_as_on("") is None
    _ok("$49 value parse")


def test_wiring() -> None:
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_sync_safety_mode_from_dollar_settings" in src
    assert "_refresh_safety_mode_from_device" in src
    assert "_sync_safety_mode_from_status_parsed" in src
    assert "安全模式:—" in src
    assert 'f"$49={val}"' in src or '"$49=' in src
    mp = (ROOT / "ui" / "modules" / "machine_params.py").read_text(encoding="utf-8")
    assert "_sync_safety_mode_from_dollar_settings" in mp
    # 静态方法体仍在主窗口
    assert "def _dollar_value_as_on" in src
    _ok("wiring")


def main() -> int:
    test_dollar_value_as_on()
    test_wiring()
    print("\nAll safety_mode sync selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
