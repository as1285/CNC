# -*- coding: utf-8 -*-
"""侧栏导航自测：分组不漏页，侧栏和页面双向同步，外设按钮文字不被截断。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from ui.nav_sidebar import NavSidebar, NavTabWidget


def _title(item) -> str:
    return item.text().strip()


def main() -> int:
    app = QApplication.instance() or QApplication([])
    pages = NavTabWidget()
    sidebar = NavSidebar(pages)
    titles = ["日志", "外设测试", "OTA升级", "效率", "没归组的新页"]
    for title in titles:
        pages.addTab(QWidget(), title)
    app.processEvents()

    rows = {
        _title(sidebar.item(i)): i
        for i in range(sidebar.count())
        if sidebar.item(i).flags() & Qt.ItemFlag.ItemIsSelectable
    }
    assert set(titles) <= set(rows), f"侧栏缺页: {set(titles) - set(rows)}"
    print("[PASS] 每个页面都在侧栏里")

    for index, title in enumerate(titles):
        sidebar.setCurrentRow(rows[title])
        assert pages.currentIndex() == index, title
    for index, title in enumerate(titles):
        pages.setCurrentIndex(index)
        assert sidebar.currentRow() == rows[title], title
    print("[PASS] 侧栏与页面双向同步")

    from ui.modules.peripheral_test import PeripheralTestModule

    button = PeripheralTestModule._pbtn(None, "一段比较长的按钮文字", lambda: None, max_width=20)
    assert button.maximumWidth() >= button.sizeHint().width()
    print("[PASS] 按钮上限不小于文字宽度")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
