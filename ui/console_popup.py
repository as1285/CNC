"""右键浮动控制台：在任意页弹出点动、回零、解锁、急停，不必切到控制台页。

由主窗口工具菜单 / 右键唤起。按钮复用主窗口同一套 ``_send_command_async``
（$H、$X、0x18、轴点动等）。窗口失焦或 Esc 关闭，不占顶层标签。

只做常用动作快捷入口；Gcode 文件仍在控制台页。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QCursor, QFont
from PySide6.QtWidgets import (
    QComboBox,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import FONT_PT_UI, UI_FAMILY

_STEP_OPTIONS = ("0.1mm", "0.5mm", "1mm", "5mm", "10mm", "50mm")
_CUSTOM = "自定义"
_RATE_OPTIONS = ("100", "500", "1000", "2000", "5000", "10000")

_PANEL_STYLE = """
QWidget#ConsolePopupPanel {
    background: #34393e;
    border: 1px solid #24282c;
    border-radius: 12px;
}
QLabel#ConsolePopupTitle {
    color: #f3f3f3;
    background: transparent;
    font-size: 13px;
    font-weight: 600;
}
QWidget#ConsolePopupHeader {
    background: #34393e;
    border-radius: 6px;
}
QPushButton#ConsoleJogBtn {
    background: #777e86;
    color: #ffffff;
    border: 1px solid #6a7178;
    border-radius: 8px;
    min-width: 72px;
    min-height: 58px;
    font-size: 16px;
    font-weight: 600;
    padding: 4px 8px;
}
QPushButton#ConsoleJogBtn:hover {
    background: #858c94;
    border-color: #949ba3;
}
QPushButton#ConsoleJogBtn:pressed {
    background: #666d74;
}
QPushButton#ConsoleCenterBtn {
    background: #777e86;
    color: #4cf45f;
    border: 1px solid #6a7178;
    border-radius: 8px;
    min-width: 72px;
    min-height: 58px;
    font-size: 24px;
    font-weight: 700;
    padding: 4px 8px;
}
QPushButton#ConsoleCenterBtn:hover {
    background: #858c94;
    border-color: #949ba3;
}
QPushButton#ConsoleCenterBtn:pressed {
    background: #666d74;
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
QPushButton#ConsoleMachineHomeBtn {
    background: #5b6b7a;
    color: #ffffff;
    border: none;
    border-radius: 5px;
    min-width: 72px;
    min-height: 24px;
    font-size: 12px;
    font-weight: 600;
    padding: 2px 8px;
}
QPushButton#ConsoleMachineHomeBtn:hover { background: #6b7b8a; }
QPushButton#ConsoleWorkHomeBtn {
    background: #4a6b8a;
    color: #ffffff;
    border: none;
    border-radius: 5px;
    min-width: 88px;
    min-height: 24px;
    font-size: 12px;
    font-weight: 600;
    padding: 2px 8px;
}
QPushButton#ConsoleWorkHomeBtn:hover { background: #5a7b9a; }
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
    background: #5f666d;
    color: #ffffff;
    border: 1px solid #767d84;
    border-radius: 4px;
    min-width: 26px;
    min-height: 22px;
    font-size: 15px;
    font-weight: 600;
    padding: 0;
}
QPushButton#ConsoleCloseBtn:hover {
    color: #ffffff;
    background: #d9534f;
    border-color: #e57373;
}
QComboBox#ConsoleParamCombo {
    background: #ffffff;
    color: #222222;
    border: 1px solid #cccccc;
    border-radius: 6px;
    min-height: 30px;
    min-width: 88px;
    padding: 2px 8px;
    font-size: 12px;
}
QComboBox#ConsoleParamCombo QLineEdit {
    background: transparent;
    color: #222222;
    border: none;
    padding: 0;
    selection-background-color: #c5d8f0;
    selection-color: #222222;
}
QLabel#ConsoleParamLabel {
    color: #222222;
    background: #dde2e6;
    border-radius: 4px;
    min-height: 30px;
    padding: 2px 8px;
    font-size: 12px;
    font-weight: 600;
}
QWidget#ConsoleCoordPanel {
    background: #dde2e6;
    border-radius: 8px;
}
QLabel#ConsoleCoordSection {
    color: #4a4f55;
    font-size: 12px;
    font-weight: 700;
    padding: 0 2px;
}
QLabel#ConsoleCoordAxis {
    background: #858a90;
    color: #ffffff;
    border-radius: 5px;
    min-width: 48px;
    min-height: 22px;
    font-size: 11px;
    font-weight: 700;
    padding: 2px 6px;
}
QLabel#ConsoleCoordValue {
    background: #777d83;
    color: #ffffff;
    border-radius: 5px;
    min-width: 56px;
    min-height: 22px;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 6px;
}
QLabel#ConsoleCoordValueWork {
    background: #777d83;
    color: #ffffff;
    border-radius: 5px;
    min-width: 56px;
    min-height: 22px;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 6px;
}
QLabel#ConsoleCoordValueWork:hover {
    background: #8a9096;
    border: 1px solid #a8b0b8;
}
"""


class ConsolePopup(QWidget):
    """产线小屏风格的浮动控制台。"""

    def __init__(
        self,
        host: QWidget,
        *,
        on_jog,
        on_home,
        on_unlock,
        on_estop,
        on_work_home=None,
        on_set_work_zero=None,
    ) -> None:
        """初始化控制台弹窗的控件、回调和拖动状态。"""
        super().__init__(host, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self._host = host
        self._on_jog = on_jog
        self._on_home = on_home
        self._on_work_home = on_work_home
        self._on_set_work_zero = on_set_work_zero
        self._on_unlock = on_unlock
        self._on_estop = on_estop
        self._drag_offset: QPoint | None = None
        self._coord_labels: dict[tuple[str, str], QLabel] = {}
        self._work_zero_labels: dict[QLabel, str] = {}
        self._drag_widgets: set[QWidget] = set()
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
        lay.setContentsMargins(16, 12, 16, 16)
        lay.setSpacing(12)

        header_widget = QWidget(panel)
        header_widget.setObjectName("ConsolePopupHeader")
        header_widget.setCursor(Qt.CursorShape.SizeAllCursor)
        header_widget.installEventFilter(self)
        self._drag_widgets.add(header_widget)
        header = QHBoxLayout(header_widget)
        header.setContentsMargins(8, 2, 4, 2)
        header.setSpacing(6)
        title = QLabel("控制台", header_widget)
        title.setObjectName("ConsolePopupTitle")
        title.installEventFilter(self)
        self._drag_widgets.add(title)
        header.addWidget(title)
        header.addStretch(1)
        close_btn = QPushButton("×", header_widget)
        close_btn.setObjectName("ConsoleCloseBtn")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        header.addWidget(close_btn)
        lay.addWidget(header_widget)

        body_row = QHBoxLayout()
        body_row.setSpacing(10)

        coord_panel = QWidget(panel)
        coord_panel.setObjectName("ConsoleCoordPanel")
        coord_l = QVBoxLayout(coord_panel)
        coord_l.setContentsMargins(10, 10, 10, 10)
        coord_l.setSpacing(8)
        self._add_coord_section(coord_l, "机械坐标", "machine", show_machine_home=True)
        self._add_coord_section(coord_l, "工作坐标", "work", show_work_home=True)
        body_row.addWidget(coord_panel)

        jog_grid = QGridLayout()
        jog_grid.setHorizontalSpacing(8)
        jog_grid.setVerticalSpacing(8)
        for label, axis, sign, row, col in (
            ("A+", "A", 1, 0, 0),
            ("Y-", "Y", -1, 0, 1),
            ("Z+", "Z", 1, 0, 2),
            ("X-", "X", -1, 1, 0),
            ("X+", "X", 1, 1, 2),
            ("A-", "A", -1, 2, 0),
            ("Y+", "Y", 1, 2, 1),
            ("Z-", "Z", -1, 2, 2),
        ):
            btn = QPushButton(label, panel)
            btn.setObjectName("ConsoleJogBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, a=axis, s=sign: self._jog(a, s))
            jog_grid.addWidget(btn, row, col)
        center_btn = QPushButton("⊙", panel)
        center_btn.setObjectName("ConsoleCenterBtn")
        center_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        center_btn.setToolTip("回零")
        center_btn.clicked.connect(self._on_home)
        jog_grid.addWidget(center_btn, 1, 1)
        body_row.addLayout(jog_grid)
        lay.addLayout(body_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        step_lbl = QLabel("给进:", panel)
        step_lbl.setObjectName("ConsoleParamLabel")
        self._step_combo = QComboBox(panel)
        self._step_combo.setObjectName("ConsoleParamCombo")
        self._step_combo.setEditable(True)
        self._step_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._step_combo.setToolTip("选预设，或选「自定义」后输入距离，例如 2.5 或 2.5mm")
        self._step_combo.addItems([*_STEP_OPTIONS, _CUSTOM])
        self._step_combo.setCurrentText("5mm")
        self._step_combo.activated.connect(self._on_step_activated)
        step_edit = self._step_combo.lineEdit()
        if step_edit is not None:
            step_edit.setPlaceholderText("输入 mm")

        rate_lbl = QLabel("速率:", panel)
        rate_lbl.setObjectName("ConsoleParamLabel")
        self._rate_combo = QComboBox(panel)
        self._rate_combo.setObjectName("ConsoleParamCombo")
        self._rate_combo.setEditable(True)
        self._rate_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._rate_combo.setToolTip("选预设，或选「自定义」后输入进给速率，例如 1500")
        self._rate_combo.addItems([*_RATE_OPTIONS, _CUSTOM])
        self._rate_combo.setCurrentText("1000")
        self._rate_combo.activated.connect(self._on_rate_activated)
        rate_edit = self._rate_combo.lineEdit()
        if rate_edit is not None:
            rate_edit.setPlaceholderText("输入速率")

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

        font = QFont(UI_FAMILY, FONT_PT_UI)
        self.setFont(font)
        self.adjustSize()
        self.setFixedSize(self.sizeHint().expandedTo(self.minimumSizeHint()))

    def _add_coord_section(
        self,
        layout: QVBoxLayout,
        title: str,
        key: str,
        *,
        show_machine_home: bool = False,
        show_work_home: bool = False,
    ) -> None:
        """创建一组机械或工作坐标显示行。"""
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title_lbl = QLabel(title, self)
        title_lbl.setObjectName("ConsoleCoordSection")
        title_row.addWidget(title_lbl)
        title_row.addStretch(1)
        if show_machine_home:
            home_btn = QPushButton("机械回零", self)
            home_btn.setObjectName("ConsoleMachineHomeBtn")
            home_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            home_btn.setToolTip("发送 $H，各轴回机械原点")
            home_btn.clicked.connect(self._on_home)
            title_row.addWidget(home_btn)
        if show_work_home and self._on_work_home is not None:
            work_btn = QPushButton("工件左边回零", self)
            work_btn.setObjectName("ConsoleWorkHomeBtn")
            work_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            work_btn.setToolTip(
                "工件回零：先抬刀 G53 Z-10，再 G54 到 X0 Y0，最后到 Z10"
            )
            work_btn.clicked.connect(self._on_work_home)
            title_row.addWidget(work_btn)
        layout.addLayout(title_row)
        row = QHBoxLayout()
        row.setSpacing(4)
        for axis in ("X", "Y", "Z", "A"):
            cell = QVBoxLayout()
            cell.setSpacing(3)
            axis_lbl = QLabel(axis, self)
            axis_lbl.setObjectName("ConsoleCoordAxis")
            axis_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            val_lbl = QLabel("0.00", self)
            val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if key == "work":
                val_lbl.setObjectName("ConsoleCoordValueWork")
                val_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
                val_lbl.setToolTip(f"双击设置 {axis} 轴工件零点（G10 L20 P1 {axis}0）")
                val_lbl.installEventFilter(self)
                self._work_zero_labels[val_lbl] = axis
            else:
                val_lbl.setObjectName("ConsoleCoordValue")
            self._coord_labels[(key, axis)] = val_lbl
            cell.addWidget(axis_lbl)
            cell.addWidget(val_lbl)
            row.addLayout(cell)
        layout.addLayout(row)

    def set_status_rows(self, rows: list[tuple[str, str, str]] | tuple[tuple[str, str, str], ...]) -> None:
        """从周期上报解析出的状态行提取 MPos/WPos 并刷新显示。"""
        coords: dict[tuple[str, str], str] = {}
        for name, value, _meaning in rows or ():
            text = str(name or "").strip()
            parts = text.split()
            if len(parts) != 2:
                continue
            prefix, axis = parts
            if axis not in ("X", "Y", "Z", "A"):
                continue
            if prefix == "机械坐标":
                coords[("machine", axis)] = str(value or "0")
            elif prefix in ("工件坐标", "工作坐标"):
                coords[("work", axis)] = str(value or "0")
        for key, label in self._coord_labels.items():
            raw = coords.get(key)
            if raw is None:
                continue
            try:
                label.setText(f"{float(raw):.2f}")
            except ValueError:
                label.setText(raw)

    def _on_step_activated(self, index: int) -> None:
        """选中「自定义」后清空并聚焦，让用户直接输入毫米数。"""
        if self._step_combo.itemText(index) != _CUSTOM:
            return
        edit = self._step_combo.lineEdit()
        if edit is None:
            return
        edit.clear()
        edit.setPlaceholderText("输入 mm")
        QTimer.singleShot(0, edit.setFocus)

    def _on_rate_activated(self, index: int) -> None:
        """选中「自定义」后清空并聚焦，让用户直接输入进给速率。"""
        if self._rate_combo.itemText(index) != _CUSTOM:
            return
        edit = self._rate_combo.lineEdit()
        if edit is None:
            return
        edit.clear()
        edit.setPlaceholderText("输入速率")
        QTimer.singleShot(0, edit.setFocus)

    def _step_value(self) -> str:
        """读取并校验控制台点动步距。"""
        text = self._step_combo.currentText().lower().replace("mm", "").replace(_CUSTOM, "").strip()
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
        """读取并校验控制台点动速率。"""
        text = self._rate_combo.currentText().replace(_CUSTOM, "").strip()
        try:
            value = float(text)
        except ValueError:
            self._rate_combo.setCurrentText("1000")
            return "1000"
        if value <= 0:
            self._rate_combo.setCurrentText("1000")
            return "1000"
        return f"{value:g}"

    def _jog(self, axis: str, sign: int) -> None:
        """按轴向、步距和速率触发一次点动。"""
        step = self._step_value()
        rate = self._rate_value()
        delta = f"{axis}{'-' if sign < 0 else ''}{step}"
        self._on_jog(delta, rate)

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API name
        """标题拖动；工作坐标双击设零。"""
        axis = self._work_zero_labels.get(obj)
        if axis is not None:
            if (
                event.type() == QEvent.Type.MouseButtonDblClick
                and event.button() == Qt.MouseButton.LeftButton
            ):
                if self._on_set_work_zero is not None:
                    self._on_set_work_zero(axis)
                event.accept()
                return True
            return super().eventFilter(obj, event)

        if obj not in self._drag_widgets:
            return super().eventFilter(obj, event)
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
        """在鼠标附近显示控制台并限制在屏幕可用区域内。"""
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
