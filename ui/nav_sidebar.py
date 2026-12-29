"""主功能导航：左侧分组列表，代替横向平铺的十几个标签。

页面仍由 QTabWidget 管理，各模块照旧 ``addTab`` / ``setCurrentIndex``，
侧栏只跟着它增删和切换，所以功能页不需要知道侧栏存在。
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QTabWidget, QWidget

NAV_WIDTH = 132
NAV_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("常用", ("日志", "控制台", "机器")),
    ("测试", ("主控测试", "外设测试", "生产测试", "专项测试", "点检测试")),
    ("固件", ("固件版本", "OTA升级", "云端版本", "芯片类型")),
    ("工具", ("效率",)),
)
_OTHER_GROUP = "其他"


class NavTabWidget(QTabWidget):
    """隐藏自带标签栏的页面容器，增删页时发出 ``pages_changed``。"""

    pages_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("mainPages")
        self.tabBar().hide()

    def tabInserted(self, index: int) -> None:
        super().tabInserted(index)
        self.tabBar().hide()
        self.pages_changed.emit()

    def tabRemoved(self, index: int) -> None:
        super().tabRemoved(index)
        self.pages_changed.emit()


def grouped_titles(titles: list[str]) -> list[tuple[str, list[str]]]:
    """把已有页面按分组排好；没登记的页放进「其他」，不会丢。"""
    known: set[str] = set()
    out: list[tuple[str, list[str]]] = []
    for group, names in NAV_GROUPS:
        known.update(names)
        present = [name for name in names if name in titles]
        if present:
            out.append((group, present))
    rest = [title for title in titles if title not in known]
    if rest:
        out.append((_OTHER_GROUP, rest))
    return out


class NavSidebar(QListWidget):
    """分组导航列表，和 ``NavTabWidget`` 双向同步。"""

    def __init__(self, pages: NavTabWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pages = pages
        self.setObjectName("navSidebar")
        self.setFixedWidth(NAV_WIDTH)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.currentItemChanged.connect(self._on_item_changed)
        pages.pages_changed.connect(self.rebuild)
        pages.currentChanged.connect(lambda _index: self._sync_selection())
        self.rebuild()

    def rebuild(self) -> None:
        """按当前页面重排列表，保持选中项。"""
        titles = [self._pages.tabText(i) for i in range(self._pages.count())]
        self.blockSignals(True)
        try:
            self.clear()
            for group, names in grouped_titles(titles):
                header = QListWidgetItem(group)
                header.setFlags(Qt.ItemFlag.NoItemFlags)
                header.setSizeHint(QSize(0, 26))
                self.addItem(header)
                for name in names:
                    item = QListWidgetItem(name)
                    item.setData(Qt.ItemDataRole.UserRole, name)
                    item.setSizeHint(QSize(0, 30))
                    self.addItem(item)
        finally:
            self.blockSignals(False)
        self._sync_selection()

    def _sync_selection(self) -> None:
        current = self._pages.tabText(self._pages.currentIndex())
        self.blockSignals(True)
        try:
            for row in range(self.count()):
                if self.item(row).data(Qt.ItemDataRole.UserRole) == current:
                    self.setCurrentRow(row)
                    break
        finally:
            self.blockSignals(False)

    def _on_item_changed(self, item: QListWidgetItem | None, _previous=None) -> None:
        name = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not name:
            return
        for index in range(self._pages.count()):
            if self._pages.tabText(index) == name:
                self._pages.setCurrentIndex(index)
                return
