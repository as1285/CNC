"""选中测试项的参数区：标题、一句话说明、参数控件。"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ui.modules.suite.model import SuiteItem
from ui.qt_style import WrapLabel, tune_spin_box
from utils.suite_registry import CheckGroupSpec, ChoiceSpec, ParamSpec


class ItemPanel(QWidget):
    """按注册表的参数声明生成控件，改动直接写回测试项。"""

    param_changed = Signal(object)  # SuiteItem

    def __init__(self, parent=None):
        """先建空壳，选中测试项后再填。"""
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)
        self.title = QLabel(self)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.hint = WrapLabel(parent=self)
        self.hint.setObjectName("hintMuted")
        root.addWidget(self.title)
        root.addWidget(self.hint)
        self._form: QWidget | None = None
        self._locked = False
        self.item: SuiteItem | None = None
        # 参数键 → 控件（多选为 {值: 勾选框}），供自测和刷新使用
        self.editors: dict[str, object] = {}
        self.show_item(None)

    def show_item(self, item: SuiteItem | None) -> None:
        """切换到另一个测试项。"""
        self.item = item
        self.editors = {}
        if self._form is not None:
            self.layout().removeWidget(self._form)
            self._form.hide()
            self._form.deleteLater()
        self._form = QWidget(self)
        grid = QGridLayout(self._form)
        grid.setContentsMargins(0, 2, 0, 2)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        if item is None:
            self.title.setText("未选中测试项")
            self.hint.setText("点左侧任意一行，在这里改它的参数。")
        else:
            self.title.setText(item.name)
            self.hint.setText(item.spec.tooltip)
            for row, fs in enumerate(item.spec.fields):
                label = QLabel(fs.label, self._form)
                label.setToolTip(fs.tooltip)
                grid.addWidget(label, row, 0)
                line = QHBoxLayout()
                line.setSpacing(8)
                self._add_editor(line, fs)
                line.addStretch(1)
                grid.addLayout(line, row, 1)
            if not item.spec.fields:
                note = QLabel("这一项没有可调参数。", self._form)
                note.setObjectName("hintMuted")
                grid.addWidget(note, 0, 0, 1, 2)
        self._form.setEnabled(not self._locked)
        self.layout().addWidget(self._form)

    def set_locked(self, locked: bool) -> None:
        """运行中锁住参数。"""
        self._locked = locked
        self._form.setEnabled(not locked)

    # ---- 控件 ----
    def _add_editor(self, line: QHBoxLayout, fs) -> None:
        """按参数类型建控件。"""
        value = self.item.start_kw[fs.key]
        if isinstance(fs, CheckGroupSpec):
            boxes: dict[int, QCheckBox] = {}
            for option, title in fs.options:
                box = QCheckBox(title, self._form)
                box.setChecked(option in value)
                box.setToolTip(fs.tooltip)
                box.toggled.connect(lambda _on, spec=fs: self._on_checks(spec))
                boxes[option] = box
                line.addWidget(box)
            self.editors[fs.key] = boxes
        elif isinstance(fs, ChoiceSpec):
            combo = QComboBox(self._form)
            for option, title in fs.options:
                combo.addItem(title, option)
            combo.setCurrentIndex(combo.findData(value))
            combo.setToolTip(fs.tooltip)
            combo.currentIndexChanged.connect(
                lambda _i, key=fs.key, cb=combo: self._write(key, cb.currentData())
            )
            self.editors[fs.key] = combo
            line.addWidget(combo)
        elif isinstance(fs, ParamSpec):
            spin = QSpinBox(self._form)
            spin.setRange(fs.minimum, fs.maximum)
            spin.setValue(value)
            spin.setToolTip(
                f"{fs.tooltip}（范围 {fs.minimum}–{fs.maximum}，默认 {fs.default}）"
            )
            tune_spin_box(spin, chars=6)
            spin.valueChanged.connect(lambda num, key=fs.key: self._write(key, num))
            self.editors[fs.key] = spin
            line.addWidget(spin)
            if fs.unit:
                line.addWidget(QLabel(fs.unit, self._form))

    def _on_checks(self, fs: CheckGroupSpec) -> None:
        """多选改动；最后一个不让取消。"""
        boxes = self.editors[fs.key]
        picked = [option for option, box in boxes.items() if box.isChecked()]
        if picked:
            self._write(fs.key, picked)
            return
        for option in self.item.start_kw[fs.key]:
            boxes[option].blockSignals(True)
            boxes[option].setChecked(True)
            boxes[option].blockSignals(False)

    def _write(self, key: str, value) -> None:
        """写回测试项并通知页面。"""
        if self.item is not None and self.item.set_param(key, value):
            self.param_changed.emit(self.item)
