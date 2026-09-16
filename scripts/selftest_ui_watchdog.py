"""离线自测：UI 看门狗心跳间隙分类（锁屏/休眠 vs 真卡死）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ui_watchdog import classify_heartbeat_gap


def main() -> int:
    """运行本文件离线自测。"""
    assert classify_heartbeat_gap(1.0, 18.0) == "ok"
    assert classify_heartbeat_gap(18.0, 18.0) == "ok"
    assert classify_heartbeat_gap(18.1, 18.0) == "stall"
    assert classify_heartbeat_gap(40.0, 18.0) == "stall"
    # 锁屏/休眠后恢复：间隙远大于 stall
    assert classify_heartbeat_gap(60.0, 18.0) == "resume_from_pause"
    assert classify_heartbeat_gap(3600.0, 18.0) == "resume_from_pause"
    src = (ROOT / "core" / "ui_watchdog.py").read_text(encoding="utf-8")
    assert "PreciseTimer" in src
    assert "resume_from_pause" in src
    assert "当前UI回调" in src
    mw = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "budget_sec" in mw
    assert "_test_modules_need_serial_rx" in mw
    assert "beginEditBlock" in mw
    print("selftest_ui_watchdog: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
