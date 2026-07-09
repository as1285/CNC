"""右键弹出的浮动控制台（点动 / 回零 / 解锁 / 急停）。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QCursor, QFont
from PySide6.QtWidgets import (
    QComboBox,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import UI_FAMILY

_STEP_OPTIONS = ("0.1mm", "0.5mm", "1mm", "5mm", "10mm", "50mm")
_RATE_OPTIONS = ("100", "500", "1000", "2000", "5000", "10000")

_PANEL_STYLE = """
QWidget#ConsolePopupPanel {
    background: #f2f2f2;
    border: 1px solid #d8d8d8;
    border-radius: 10px;
}
QLabel#ConsolePopupTitle {
    color: #333333;
    font-size: 13px;
    font-weight: 600;
}
QPushButton#ConsoleJogBtn {
    background: #ffffff;
    color: #222222;
    border: 1px solid #cccccc;
    border-radius: 6px;
    min-width: 52px;
    min-height: 34px;
    font-size: 13px;
    font-weight: 600;
    padding: 4px 8px;
}
QPushButton#ConsoleJogBtn:hover {
    background: #fafafa;
    border-color: #b0b0b0;
}
QPushButton#ConsoleJogBtn:pressed {
    background: #ececec;
}
QPushButton#ConsoleHomeBtn {
    background: #9e9e9e;
    color: #ffffff;
    border: none;
    border-radius: 6px;
    min-width: 56px;
    min-height: 34px;
    font-size: 13px;
    font-weight: 600;
    padding: 4px 10px;
}
QPushButton#ConsoleHomeBtn:hover { background: #8a8a8a; }
QPushButton#ConsoleUnlockBtn {
    background: #4a8f5f;
    color: #ffffff;
    border: none;
    border-radius: 6px;
    min-width: 56px;
    min-height: 34px;
    font-size: 13px;
    font-weight: 600;
    padding: 4px 10px;
}
QPushButton#ConsoleUnlockBtn:hover { background: #3f7a51; }
QPushButton#ConsoleEstopBtn {
    background: #e53935;
    color: #ffffff;
    border: none;
    border-radius: 6px;
    min-width: 56px;
    min-height: 34px;
    font-size: 13px;
    font-weight: 600;
    padding: 4px 10px;
}
QPushButton#ConsoleEstopBtn:hover { background: #d32f2f; }
QPushButton#ConsoleCloseBtn {
    background: transparent;
    color: #666666;
    border: none;
    min-width: 24px;
    min-height: 24px;
    font-size: 16px;
    font-weight: 600;
    padding: 0;
}
QPushButton#ConsoleCloseBtn:hover {
    color: #222222;
    background: rgba(0, 0, 0, 0.06);
    border-radius: 4px;
}
QComboBox#ConsoleParamCombo {
    background: #ffffff;
    color: #222222;
    border: 1px solid #cccccc;
    border-radius: 6px;
    min-height: 30px;
    padding: 2px 8px;
    font-size: 12px;
}
QLabel#ConsoleParamLabel {
    color: #444444;
    font-size: 12px;
}
"""


class ConsolePopup(QWidget):
    """产线小屏风格的浮动控制台。"""

    def __init__(self, host: QWidget, *, on_jog, on_home, on_unlock, on_estop) -> None:
        super().__init__(host, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self._host = host
        self._on_jog = on_jog
        self._on_home = on_home
        self._on_unlock = on_unlock
        self._on_estop = on_estop
        self._drag_offset: QPoint | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setObjectName("ConsolePopupRoot")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)

        panel = QWidget(self)
        panel.setObjectName("ConsolePopupPanel")
        panel.setStyleSheet(_PANEL_STYLE)
        shadow = QGraphicsDropShadowEffect(panel)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 4)
        shadow.setColor(Qt.GlobalColor.black)
        panel.setGraphicsEffect(shadow)
        outer.addWidget(panel)

        lay = QVBoxLayout(panel)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(10)

        header_widget = QWidget(panel)
        header_widget.setCursor(Qt.CursorShape.SizeAllCursor)
        header_widget.installEventFilter(self)
        header = QHBoxLayout(header_widget)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        icon = QLabel("⚙", header_widget)
        icon.setStyleSheet("color: #e67e22; font-size: 16px;")
        icon.installEventFilter(self)
        title = QLabel("控制台", header_widget)
        title.setObjectName("ConsolePopupTitle")
        title.installEventFilter(self)
        header.addWidget(icon)
        header.addWidget(title)
        header.addStretch(1)
        close_btn = QPushButton("×", header_widget)
        close_btn.setObjectName("ConsoleCloseBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        header.addWidget(close_btn)
        lay.addWidget(header_widget)

        jog_row = QHBoxLayout()
        jog_row.setSpacing(8)
        for label, axis, sign in (
            ("X-", "X", -1),
            ("X+", "X", 1),
            ("Y-", "Y", -1),
            ("Y+", "Y", 1),
            ("Z-", "Z", -1),
            ("Z+", "Z", 1),
            ("A-", "A", -1),
            ("A+", "A", 1),
        ):
            btn = QPushButton(label, panel)
            btn.setObjectName("ConsoleJogBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, a=axis, s=sign: self._jog(a, s))
            jog_row.addWidget(btn)
        lay.addLayout(jog_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        step_lbl = QLabel("给进:", panel)
        step_lbl.setObjectName("ConsoleParamLabel")
        self._step_combo = QComboBox(panel)
        self._step_combo.setObjectName("ConsoleParamCombo")
        self._step_combo.setEditable(True)
        self._step_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._step_combo.setToolTip("可手动输入距离，例如 2.5 或 2.5mm")
        self._step_combo.addItems(_STEP_OPTIONS)
        self._step_combo.setCurrentText("5mm")

        rate_lbl = QLabel("速率:", panel)
        rate_lbl.setObjectName("ConsoleParamLabel")
        self._rate_combo = QComboBox(panel)
        self._rate_combo.setObjectName("ConsoleParamCombo")
        self._rate_combo.addItems(_RATE_OPTIONS)
        self._rate_combo.setCurrentText("1000")

        home_btn = QPushButton("回零", panel)
        home_btn.setObjectName("ConsoleHomeBtn")
        home_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        home_btn.clicked.connect(self._on_home)

        unlock_btn = QPushButton("解锁", panel)
        unlock_btn.setObjectName("ConsoleUnlockBtn")
        unlock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        unlock_btn.clicked.connect(self._on_unlock)

        estop_btn = QPushButton("急停", panel)
        estop_btn.setObjectName("ConsoleEstopBtn")
        estop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        estop_btn.clicked.connect(self._on_estop)

        action_row.addWidget(step_lbl)
        action_row.addWidget(self._step_combo)
        action_row.addSpacing(4)
        action_row.addWidget(rate_lbl)
        action_row.addWidget(self._rate_combo)
        action_row.addSpacing(6)
        action_row.addWidget(home_btn)
        action_row.addWidget(unlock_btn)
        action_row.addWidget(estop_btn)
        lay.addLayout(action_row)

        font = QFont(UI_FAMILY, 10)
        self.setFont(font)
        self.adjustSize()
        self.setFixedSize(self.sizeHint().expandedTo(self.minimumSizeHint()))

    def _step_value(self) -> str:
        text = self._step_combo.currentText().lower().replace("mm", "").strip()
        try:
            value = float(text)
        except ValueError:
            self._step_combo.setCurrentText("5mm")
            return "5"
        if value <= 0:
            self._step_combo.setCurrentText("5mm")
            return "5"
        return f"{value:g}"

    def _rate_value(self) -> str:
        return self._rate_combo.currentText().strip() or "1000"

    def _jog(self, axis: str, sign: int) -> None:
        step = self._step_value()
        rate = self._rate_value()
        delta = f"{axis}{'-' if sign < 0 else ''}{step}"
        self._on_jog(delta, rate)

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API name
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

    def show_at_cursor(self) -> None:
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
