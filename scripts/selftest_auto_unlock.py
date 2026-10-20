# -*- coding: utf-8 -*-
"""离线自测：顶部自动解锁开关与软急停接线。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {name}")


def test_main_window_wiring() -> None:
    """断言主窗口已接自动解锁开关与状态触发。"""
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_toggle_auto_unlock" in src
    assert "_maybe_auto_unlock_from_status" in src
    assert "自动解锁:关" in src or "_auto_unlock_toggle_label" in src
    assert "ui.auto_unlock" in src
    assert "should_auto_unlock_on_status" in src
    assert "_sync_auto_unlock_executors" in src
    _ok("main_window auto-unlock toggle wired")


def test_background_executors_follow_toggle() -> None:
    """关着自动解锁时，后台执行器不能再在报警沿上发 $X。"""
    from ui.main_window import MainWindow

    class _Executor:
        auto_unlock_enabled = True

    class _Module:
        def __init__(self) -> None:
            self._executor = _Executor()

    class _Travel:
        def __init__(self) -> None:
            self.executor = _Executor()

    class _Homing:
        def __init__(self) -> None:
            self._travel_ctrl = _Travel()

    host = type("Host", (), {})()
    host._auto_unlock_enabled = False
    host.production_test_module = _Module()
    host.auto_test_runner_module = _Module()
    host.homing_test_module = _Homing()
    MainWindow._sync_auto_unlock_executors(host)
    assert host.production_test_module._executor.auto_unlock_enabled is False
    assert host.auto_test_runner_module._executor.auto_unlock_enabled is False
    assert host.homing_test_module._travel_ctrl.executor.auto_unlock_enabled is False
    host._auto_unlock_enabled = True
    MainWindow._sync_auto_unlock_executors(host)
    assert host.production_test_module._executor.auto_unlock_enabled is True
    prod = (ROOT / "ui" / "modules" / "production_test.py").read_text(encoding="utf-8")
    runner = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    assert "auto_unlock_enabled = True" not in prod
    assert "auto_unlock_enabled = True" not in runner
    _ok("background executors follow auto-unlock toggle")


def test_gcode_keeps_sending_on_error9() -> None:
    """断言执行 GCODE 遇到 error:9 不中止，只重试当前行。"""
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "GCODE_LOCK_RETRY_SEC" in src
    assert "已中止 GCODE" not in src
    assert "error:9（锁定/小屏急停），继续发送" in src
    _ok("gcode keeps sending on error:9")


def test_config_default_has_auto_unlock() -> None:
    """断言默认配置含 ui.auto_unlock。"""
    src = (ROOT / "config" / "config_manager.py").read_text(encoding="utf-8")
    assert '"auto_unlock"' in src
    assert '"auto_unlock": True' in src
    _ok("config default auto_unlock")


def main() -> int:
    """运行本文件离线自测。"""
    test_main_window_wiring()
    test_background_executors_follow_toggle()
    test_config_default_has_auto_unlock()
    test_gcode_keeps_sending_on_error9()
    print("\nAll auto_unlock selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
