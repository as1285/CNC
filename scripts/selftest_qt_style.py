"""离线自测：全局控件高度 / 字号 token 与 QSS 一致。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QSpinBox

from ui.qt_style import (
    BTN_HEIGHT,
    BTN_HEIGHT_PRIMARY,
    BTN_HEIGHT_TOOLBAR,
    CTRL_HEIGHT,
    CTRL_HEIGHT_JOG,
    FONT_PT_MONO,
    FONT_PT_UI,
    LIGHT,
    build_qss,
    tune_form_control,
    tune_push_button,
    tune_spin_box,
    ui_font,
)


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_tokens() -> None:
    """断言控件高度 / 字号 token 取值一致。"""
    assert CTRL_HEIGHT == 24
    assert BTN_HEIGHT == BTN_HEIGHT_PRIMARY == BTN_HEIGHT_TOOLBAR == CTRL_HEIGHT
    assert CTRL_HEIGHT_JOG > CTRL_HEIGHT
    assert FONT_PT_UI == FONT_PT_MONO == 9
    _ok("control size / font tokens")


def test_qss_uses_tokens() -> None:
    """断言 QSS 使用 FONT_PT_UI 与 CTRL_HEIGHT。"""
    qss = build_qss(LIGHT)
    assert f"font-size: {FONT_PT_UI}pt" in qss
    assert f"min-height: {CTRL_HEIGHT}px" in qss
    assert f"min-height: {CTRL_HEIGHT_JOG}px" in qss
    assert "font-size: 10pt" not in qss
    for intent in ("primary", "danger", "warn", "quiet", "busy"):
        assert f'QPushButton[intent="{intent}"]' in qss
    _ok("QSS uses FONT_PT_UI / CTRL_HEIGHT")


def test_tune_heights(app: QApplication) -> None:
    """断言 tune_* 后的最小高度匹配 token。"""
    del app
    compact = tune_push_button(QPushButton("a"), role="compact")
    default = tune_push_button(QPushButton("b"), role="default")
    primary = tune_push_button(QPushButton("c"), role="primary")
    toolbar = tune_push_button(QPushButton("d"), role="toolbar")
    jog = tune_push_button(QPushButton("e"), role="jog")
    assert compact.minimumHeight() == default.minimumHeight() == CTRL_HEIGHT
    assert primary.minimumHeight() == toolbar.minimumHeight() == CTRL_HEIGHT
    assert jog.minimumHeight() == CTRL_HEIGHT_JOG
    edit = tune_form_control(QLineEdit("1"), chars=4, fixed=True)
    assert edit.minimumHeight() == CTRL_HEIGHT
    spin = tune_spin_box(QSpinBox(), chars=3)
    assert spin.minimumHeight() == CTRL_HEIGHT
    assert ui_font().pointSize() == FONT_PT_UI
    _ok("tune_* heights match CTRL_HEIGHT")


def main() -> int:
    """运行本文件离线自测。"""
    app = QApplication.instance() or QApplication(sys.argv)
    failed = 0
    for fn in (test_tokens, test_qss_uses_tokens):
        try:
            fn()
        except Exception as exc:
            failed += 1
            print(f"[FAIL] {fn.__name__}: {exc!r}")
    try:
        test_tune_heights(app)
    except Exception as exc:
        failed += 1
        print(f"[FAIL] test_tune_heights: {exc!r}")
    if failed:
        print(f"\nSELFTEST FAILED: {failed} case(s)")
        return 1
    print("\nSELFTEST ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
