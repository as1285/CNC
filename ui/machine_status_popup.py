"""右键机器状态弹窗：把当前 ``<Ready|MPos:…|MS:…>`` 拆成字段 / 值 / 含义表。

数据来自主窗口已解析的 ``machstate`` / 状态表行，本窗不单独发 ``?``。
连接栏周期徽章变化时主窗口会刷新本表。用于联调时盯坐标、刀号、MS 位，
不必打开「机器信息」页。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QCursor, QFont
from PySide6.QtWidgets import (
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizeGrip,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import UI_FAMILY

_PANEL_STYLE = """
QWidget#MachineStatusPanel {
    background: #f5f5f5;
    border: 1px solid #d8d8d8;
    border-radius: 10px;
}
QLabel#MachineStatusTitle {
    color: #333333;
    font-size: 13px;
    font-weight: 600;
}
QPushButton#MachineStatusCloseBtn {
    background: transparent;
    color: #666666;
    border: none;
    min-width: 24px;
    min-height: 24px;
    font-size: 16px;
    font-weight: 600;
    padding: 0;
}
QPushButton#MachineStatusCloseBtn:hover {
    color: #222222;
    background: rgba(0, 0, 0, 0.06);
    border-radius: 4px;
}
QPushButton#MachineStatusPollBtn {
    background: #ffffff;
    color: #333333;
    border: 1px solid #cccccc;
    border-radius: 5px;
    min-height: 24px;
    padding: 2px 10px;
    font-size: 12px;
}
QPushButton#MachineStatusPollBtn:checked {
    background: #4a8f5f;
    color: #ffffff;
    border-color: #4a8f5f;
}
QPushButton#MachineStatusPollBtn:hover {
    border-color: #999999;
}
QLineEdit#MachineStatusFilter {
    background: #ffffff;
    border: none;
    border-bottom: 2px solid #7b5cff;
    border-radius: 0px;
    min-height: 30px;
    padding: 4px 8px;
    font-size: 12px;
}
QTableWidget#MachineStatusTable {
    background: #ffffff;
    border: 1px solid #e0e0e0;
    border-radius: 6px;
    gridline-color: #ececec;
    font-size: 12px;
}
QTableWidget#MachineStatusTable::item {
    padding: 4px 6px;
}
QHeaderView::section {
    background: #efefef;
    color: #333333;
    border: none;
    border-bottom: 1px solid #dddddd;
    border-right: 1px solid #e8e8e8;
    padding: 6px 8px;
    font-size: 12px;
    font-weight: 600;
}
"""


class MachineStatusPopup(QWidget):
    """产线小屏风格的机器状态浮动表。"""

    def __init__(self, host: QWidget) -> None:
        """初始化机器状态弹窗的表格、筛选框和轮询开关。"""
        super().__init__(host, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self._host = host
        self._all_rows: list[tuple[str, str, str]] = []
        self._drag_offset: QPoint | None = None
        self._polling_enabled = True
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)

        panel = QWidget(self)
        panel.setObjectName("MachineStatusPanel")
        panel.setStyleSheet(_PANEL_STYLE)
        shadow = QGraphicsDropShadowEffect(panel)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 4)
        shadow.setColor(Qt.GlobalColor.black)
        panel.setGraphicsEffect(shadow)
        outer.addWidget(panel)

        lay = QVBoxLayout(panel)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(8)

        header_widget = QWidget(panel)
        header_widget.setCursor(Qt.CursorShape.SizeAllCursor)
        header_widget.installEventFilter(self)
        header = QHBoxLayout(header_widget)
        header.setContentsMargins(0, 0, 0, 0)
        icon = QLabel("⚙", header_widget)
        icon.setStyleSheet("color: #e67e22; font-size: 16px;")
        icon.installEventFilter(self)
        title = QLabel("机器状态", header_widget)
        title.setObjectName("MachineStatusTitle")
        title.installEventFilter(self)
        header.addWidget(icon)
        header.addWidget(title)
        header.addStretch(1)
        self._poll_btn = QPushButton("轮询查询：开启", header_widget)
        self._poll_btn.setObjectName("MachineStatusPollBtn")
        self._poll_btn.setCheckable(True)
        self._poll_btn.setChecked(True)
        self._poll_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._poll_btn.clicked.connect(self._toggle_polling)
        header.addWidget(self._poll_btn)
        close_btn = QPushButton("×", header_widget)
        close_btn.setObjectName("MachineStatusCloseBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        header.addWidget(close_btn)
        lay.addWidget(header_widget)

        self._filter_edit = QLineEdit(panel)
        self._filter_edit.setObjectName("MachineStatusFilter")
        self._filter_edit.setPlaceholderText("输入关键字即时筛选")
        self._filter_edit.textChanged.connect(self._apply_filter)
        lay.addWidget(self._filter_edit)

        self._table = QTableWidget(0, 4, panel)
        self._table.setObjectName("MachineStatusTable")
        self._table.setHorizontalHeaderLabels(["", "字段", "当前值", "含义"])
        self._table.verticalHeader().setVisible(False)
        self._table.setAlternatingRowColors(True)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setShowGrid(True)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._table.setColumnWidth(0, 36)
        lay.addWidget(self._table, 1)

        grip_row = QHBoxLayout()
        grip_row.setContentsMargins(0, 0, 0, 0)
        grip_row.addStretch(1)
        grip = QSizeGrip(panel)
        grip.setToolTip("拖动可缩放窗口")
        grip_row.addWidget(grip, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        lay.addLayout(grip_row)

        self.setFont(QFont(UI_FAMILY, 10))
        self.setMinimumSize(460, 340)
        self.resize(620, 520)

    def is_polling_enabled(self) -> bool:
        """返回机器状态弹窗的轮询开关状态。"""
        return self._polling_enabled

    def _toggle_polling(self) -> None:
        """切换轮询状态并通知宿主窗口。"""
        self._polling_enabled = self._poll_btn.isChecked()
        self._poll_btn.setText(
            "轮询查询：开启" if self._polling_enabled else "轮询查询：关闭"
        )
        host = self._host
        on_changed = getattr(host, "_on_machine_status_popup_polling_changed", None)
        if callable(on_changed):
            on_changed(self._polling_enabled)

    def set_rows(self, rows: list[tuple[str, str, str]]) -> None:
        """接收新的状态行数据并按当前关键字刷新表格。"""
        normalized = [tuple(row) for row in rows]
        if normalized == self._all_rows:
            return
        self._all_rows = normalized
        keyword = self._filter_edit.text().strip()
        self._render_rows(self._filter_rows(keyword))

    def _filter_rows(self, keyword: str) -> list[tuple[str, str, str]]:
        """按关键字筛选字段、当前值和含义三列。"""
        if not keyword:
            return self._all_rows
        key = keyword.casefold()
        return [
            row
            for row in self._all_rows
            if key in row[0].casefold() or key in row[1].casefold() or key in row[2].casefold()
        ]

    def _apply_filter(self) -> None:
        """应用输入框中的关键字筛选并重绘表格。"""
        keyword = self._filter_edit.text().strip()
        self._render_rows(self._filter_rows(keyword))

    def _render_rows(self, rows: list[tuple[str, str, str]]) -> None:
        """将状态行渲染到机器状态表格中。"""
        table = self._table
        table.setUpdatesEnabled(False)
        try:
            table.setRowCount(len(rows))
            for i, (field, value, meaning) in enumerate(rows, start=1):
                for col, text in enumerate((str(i), field, value, meaning)):
                    item = table.item(i - 1, col)
                    if item is None:
                        item = QTableWidgetItem(text)
                        item.setTextAlignment(
                            int(Qt.AlignmentFlag.AlignVCenter)
                            | int(
                                Qt.AlignmentFlag.AlignLeft
                                if col
                                else Qt.AlignmentFlag.AlignCenter
                            )
                        )
                        table.setItem(i - 1, col, item)
                    elif item.text() != text:
                        item.setText(text)
        finally:
            table.setUpdatesEnabled(True)

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API name
        """处理机器状态弹窗标题区的鼠标拖动事件。"""
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return True
        if event.type() == QEvent.Type.MouseMove and self._drag_offset is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                self.move(event.globalPosition().toPoint() - self._drag_offset)
                event.accept()
                return True
        if event.type() == QEvent.Type.MouseButtonRelease:
            self._drag_offset = None
        return super().eventFilter(obj, event)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        """关闭弹窗时通知宿主窗口清理引用。"""
        host = self._host
        on_closed = getattr(host, "_on_machine_status_popup_closed", None)
        if callable(on_closed):
            on_closed()
        super().closeEvent(event)

    def show_at_cursor(self) -> None:
        """在鼠标附近显示状态弹窗并限制在屏幕可用区域内。"""
        pos = QCursor.pos()
        screen = self.screen() or self._host.screen()
        if screen is not None:
            geo = screen.availableGeometry()
            x = min(max(pos.x(), geo.left()), geo.right() - self.width())
            y = min(max(pos.y(), geo.top()), geo.bottom() - self.height())
            pos = QPoint(x, y)
        self.move(pos)
        self.show()
        self.raise_()
        self.activateWindow()
