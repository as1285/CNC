from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets.components.navigation.pivot import Pivot


class PivotTabWidget(QWidget):
    """Small QTabWidget-like wrapper implemented with Pivot + QStackedWidget."""

    currentChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pivot = Pivot()
        self.stacked_widget = QStackedWidget(self)
        self._route_indexes = {}

        self.pivot_scroll_area = QScrollArea(self)
        self.pivot_scroll_area.setWidget(self.pivot)
        self.pivot_scroll_area.setWidgetResizable(False)
        self.pivot_scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        self.pivot_scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.pivot_scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.pivot_scroll_area.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.pivot_scroll_area.setMinimumWidth(0)
        self.pivot_scroll_area.setFixedHeight(self.pivot.sizeHint().height() + 16)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.pivot_scroll_area)
        layout.addWidget(self.stacked_widget, 1)

        self.pivot.currentItemChanged.connect(self._on_current_item_changed)

    def addTab(self, widget: QWidget, title: str) -> int:
        route_key = f"tab_{self.stacked_widget.count()}"
        index = self.stacked_widget.addWidget(widget)
        self._route_indexes[route_key] = index
        self.pivot.addItem(route_key, title)
        self.pivot.adjustSize()
        self.pivot_scroll_area.setFixedHeight(self.pivot.sizeHint().height() + 16)
        if index == 0:
            self.pivot.setCurrentItem(route_key)
            self.stacked_widget.setCurrentIndex(0)
        return index

    def setCurrentIndex(self, index: int):
        if index < 0 or index >= self.stacked_widget.count():
            return
        self.stacked_widget.setCurrentIndex(index)
        for route_key, route_index in self._route_indexes.items():
            if route_index == index:
                self.pivot.setCurrentItem(route_key)
                break

    def currentIndex(self) -> int:
        return self.stacked_widget.currentIndex()

    def widget(self, index: int) -> QWidget | None:
        return self.stacked_widget.widget(index)

    def _on_current_item_changed(self, route_key: str):
        index = self._route_indexes[route_key]
        self.stacked_widget.setCurrentIndex(index)
        self.currentChanged.emit(index)
