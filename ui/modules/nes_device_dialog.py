"""设备详情窗口：诊断、实时状态、上下线、MQTT 日志、加工结果和产测记录。

从「NES 版本」表格双击打开，不挡主窗口，可以同时开几台。子页第一次切到时才加载，
请求在后台线程执行，结果经 ``host.run_on_ui`` 回到主线程。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.nes_device_detail import SECTIONS, DeviceRef, Section, load_section
from ui.modules.iot_shadow_query import WrappingLabel
from ui.qt_style import mono_font, tune_push_button

MAX_COLUMN_WIDTH = 520


class _SectionPage(QWidget):
    """一个子页：说明、表格和所选行的原始内容。"""

    def __init__(self, dialog: "NesDeviceDialog", loader, uses_window: bool) -> None:
        super().__init__()
        self._dialog = dialog
        self._loader = loader
        self.uses_window = uses_window
        self.loaded = False
        self.busy = False
        self._details: list[str] = []
        # 刷新或换时间范围后，先前请求的结果作废。
        self._ticket = 0

        layout = QVBoxLayout(self)
        self.summary = WrappingLabel("")
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.summary)
        split = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(0, 0)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.currentCellChanged.connect(lambda row, *_rest: self._show_detail(row))
        split.addWidget(self.table)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setFont(mono_font())
        self.detail.setPlaceholderText("点一行，这里显示平台返回的完整内容。")
        split.addWidget(self.detail)
        split.setSizes([420, 130])
        layout.addWidget(split, 1)
        self.more_button = QPushButton("加载更早的记录")
        tune_push_button(self.more_button, role="compact", min_width=120)
        self.more_button.clicked.connect(lambda checked=False: self.load(more=True))
        self.more_button.setVisible(False)
        layout.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignLeft)

    def load(self, *, more: bool = False) -> None:
        """加载或刷新；``more`` 时接在现有记录后面。"""
        if more and self.busy:
            return
        self._ticket += 1
        ticket = self._ticket
        offset = self.table.rowCount() if more else 0
        self.loaded = self.busy = True
        self.more_button.setEnabled(False)
        self.summary.setText("正在加载…")
        dialog, loader = self._dialog, self._loader
        client, device, window = dialog.client, dialog.device, dialog.window_key()

        def task() -> None:
            section: Section | None = None
            error = ""
            try:
                section = load_section(loader, client, device, window, offset)
            except Exception as exc:
                error = str(exc)
            dialog.host.run_on_ui(lambda: self._finish(ticket, section, error, more))

        threading.Thread(target=task, daemon=True).start()

    def _finish(self, ticket: int, section: Section | None, error: str, more: bool) -> None:
        if self._dialog.closed or ticket != self._ticket:
            return
        self.busy = False
        self.more_button.setEnabled(True)
        if section is None:
            self.summary.setText(f"加载失败：{error}")
            if not more:
                self._fill(Section("", []), 0)
            return
        self.summary.setText(section.summary)
        self._fill(section, self.table.rowCount() if more else 0)

    def _fill(self, section: Section, start: int) -> None:
        if start == 0:
            self._details = []
            self.detail.clear()
            self.table.clear()
            self.table.setColumnCount(len(section.header))
            self.table.setHorizontalHeaderLabels(section.header)
        self._details += section.details
        self.table.setRowCount(start + len(section.rows))
        for row, cells in enumerate(section.rows, start):
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        for column in range(self.table.columnCount()):
            if self.table.columnWidth(column) > MAX_COLUMN_WIDTH:
                self.table.setColumnWidth(column, MAX_COLUMN_WIDTH)
        self.more_button.setVisible(section.more)

    def _show_detail(self, row: int) -> None:
        self.detail.setPlainText(self._details[row] if 0 <= row < len(self._details) else "")


class NesDeviceDialog(QDialog):
    """一台设备的详情窗口。"""

    def __init__(self, host, client, device: DeviceRef, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.host = host
        self.client = client
        self.device = device
        self.closed = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("设备详情 · " + device.sn)
        self.resize(1080, 680)
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        name = QLabel(device.sn + (f"    设备号 {device.thing_name}" if device.thing_name else ""))
        name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bar.addWidget(name)
        bar.addStretch(1)
        self.window_label = QLabel("时间范围")
        bar.addWidget(self.window_label)
        self.window_combo = QComboBox()
        for label, key in (("最近 1 小时", "1h"), ("最近 24 小时", "24h"), ("最近 7 天", "7d")):
            self.window_combo.addItem(label, key)
        self.window_combo.setCurrentIndex(1)
        bar.addWidget(self.window_combo)
        self.refresh_button = QPushButton("刷新")
        tune_push_button(self.refresh_button, role="compact", min_width=72)
        self.refresh_button.clicked.connect(lambda checked=False: self.current_page().load())
        bar.addWidget(self.refresh_button)
        layout.addLayout(bar)
        self.tabs = QTabWidget()
        self.pages = []
        for title, loader, uses_window in SECTIONS:
            page = _SectionPage(self, loader, uses_window)
            self.pages.append(page)
            self.tabs.addTab(page, title)
        layout.addWidget(self.tabs, 1)
        self.window_combo.currentIndexChanged.connect(lambda index: self._window_changed())
        self.tabs.currentChanged.connect(lambda index: self._tab_opened())
        self.finished.connect(lambda result: self._mark_closed())
        self._tab_opened()

    def window_key(self) -> str:
        return self.window_combo.currentData()

    def current_page(self) -> _SectionPage:
        return self.pages[self.tabs.currentIndex()]

    def _tab_opened(self) -> None:
        page = self.current_page()
        self.window_label.setEnabled(page.uses_window)
        self.window_combo.setEnabled(page.uses_window)
        if not page.loaded:
            page.load()

    def _window_changed(self) -> None:
        for page in self.pages:
            if page.uses_window:
                page.loaded = False
        self._tab_opened()

    def _mark_closed(self) -> None:
        self.closed = True
