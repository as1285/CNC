"""生产测试 → 刀库：刀库灯带人工点检。

由 ``ProductionTestModule`` 注入。子页首次点开才构建。
对刀设置在外设测试 → 刀库测试 → 对刀设置。

- 刀库灯带：RGB 灯色/刀号指示，目视判定
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from ui.qt_widget_shims import QLabel


class ToolLibraryPanel:
    """刀库子 Tab，只保留刀库灯带人工点检。"""

    def __init__(self, host) -> None:
        """保存宿主并初始化刀库子页。"""
        self.host = host
        self._tool_tab_builders: dict[int, Callable[[QWidget], None]] = {}
        self._tool_tabs: QTabWidget | None = None

    def build(self, parent: QWidget) -> QTabWidget:
        """创建刀库子 Tab 并延迟构建各页。"""
        tabs = QTabWidget(parent)
        self._tool_tabs = tabs
        for title, builder in (("刀库灯带", self._build_light_page),):
            placeholder = QWidget()
            idx = tabs.addTab(placeholder, title)
            self._tool_tab_builders[idx] = builder
        tabs.currentChanged.connect(self._ensure_tool_tab_built)
        self._ensure_tool_tab_built(tabs.currentIndex())
        return tabs

    def _ensure_tool_tab_built(self, index: int) -> None:
        """首次切换到刀库子页时再构建控件。"""
        if index < 0 or self._tool_tabs is None:
            return
        builder = self._tool_tab_builders.pop(index, None)
        if builder is None:
            return
        page = self._tool_tabs.widget(index)
        if page is None or page.layout() is not None:
            return
        builder(page)

    def _build_light_page(self, page: QWidget) -> None:
        """创建刀库灯带人工点检页。"""
        lay = QVBoxLayout(page)
        lay.addWidget(QLabel("刀库灯带显示亮度测试，刀库灯带功能状态显示（人工判定）。"))
        lay.addStretch()

    def halt(self) -> None:
        """刀库页无后台资源。"""
        return
