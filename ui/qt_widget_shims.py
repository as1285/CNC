"""Tkinter-like pack/grid/var helpers on PySide6 widgets (migration bridge)."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from ui.qt_style import BTN_CHAR_WIDTH, tune_form_control, tune_push_button

from PySide6.QtWidgets import (
    QCheckBox as _QCheckBox,
    QComboBox as _QComboBox,
    QGridLayout,
    QGroupBox as _QGroupBox,
    QHBoxLayout,
    QLabel as _QLabel,
    QLineEdit as _QLineEdit,
    QPlainTextEdit as _QPlainTextEdit,
    QProgressBar as _QProgressBar,
    QPushButton as _QPushButton,
    QRadioButton as _QRadioButton,
    QSizePolicy,
    QSplitter as _QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

_SHIMS_INSTALLED = False


class QtStringVar:
    def __init__(self, value: str = ""):
        """初始化字符串变量桥接器并保存绑定控件列表。"""
        self._value = str(value)
        self._widgets: list[Any] = []

    def get(self) -> str:
        """返回当前字符串值。"""
        return self._value

    def set(self, value) -> None:
        """更新字符串值并同步所有已绑定控件。"""
        self._value = str(value)
        for rb, rv in getattr(self, "_radio_group", ()) or ():
            rb.blockSignals(True)
            rb.setChecked(str(rv) == str(value))
            rb.blockSignals(False)
        for w in self._widgets:
            if isinstance(w, _QLineEdit):
                w.blockSignals(True)
                w.setText(self._value)
                w.blockSignals(False)
            elif isinstance(w, _QPlainTextEdit):
                w.blockSignals(True)
                w.setPlainText(self._value)
                w.blockSignals(False)
            elif isinstance(w, _QComboBox):
                w.blockSignals(True)
                w.setCurrentText(self._value)
                w.blockSignals(False)
            elif isinstance(w, _QLabel):
                w.setText(self._value)

    def trace_add(self, mode, callback):
        """记录兼容 Tk 变量追踪的回调。"""
        self._trace = callback

    def _bind_widget(self, w) -> None:
        """把 Qt 控件绑定到字符串变量并同步初始值。"""
        self._widgets.append(w)
        if isinstance(w, _QLineEdit):
            w.textChanged.connect(self.set)
            w.setText(self._value)
        elif isinstance(w, _QPlainTextEdit):
            w.textChanged.connect(lambda *_: self.set(w.toPlainText()))
            w.setPlainText(self._value)
        elif isinstance(w, _QComboBox):
            w.currentTextChanged.connect(self.set)
            if w.count() == 0 or w.findText(self._value) < 0:
                w.addItem(self._value)
            w.setCurrentText(self._value)
        elif isinstance(w, _QLabel):
            w.setText(self._value)


class QtBooleanVar:
    def __init__(self, value: bool = False):
        """初始化布尔变量桥接器并保存绑定复选框。"""
        self._value = bool(value)
        self._widgets: list[_QCheckBox] = []

    def get(self) -> bool:
        """返回当前布尔值。"""
        return self._value

    def set(self, value) -> None:
        """更新布尔值并同步所有已绑定复选框。"""
        self._value = bool(value)
        for w in self._widgets:
            w.blockSignals(True)
            w.setChecked(self._value)
            w.blockSignals(False)

    def _bind_widget(self, w: _QCheckBox) -> None:
        """把复选框绑定到布尔变量并同步初始状态。"""
        self._widgets.append(w)
        w.setChecked(self._value)
        w.toggled.connect(self.set)


class QtDoubleVar:
    def __init__(self, value: float = 0.0):
        """初始化浮点变量桥接器并保存绑定进度条。"""
        self._value = float(value)
        self._widgets: list[QProgressBar] = []

    def get(self) -> float:
        """返回当前浮点值。"""
        return self._value

    def set(self, value) -> None:
        """更新浮点值并同步所有已绑定进度条。"""
        self._value = float(value)
        for w in self._widgets:
            w.setValue(int(self._value))

    def _bind_widget(self, w: QProgressBar) -> None:
        """把进度条绑定到浮点变量并同步当前值。"""
        self._widgets.append(w)
        w.setValue(int(self._value))


def _side_to_align(side) -> Qt.AlignmentFlag:
    """将 Tk 风格 side 参数转换为 Qt 对齐标志。"""
    s = str(side).lower()
    if "right" in s:
        return Qt.AlignmentFlag.AlignRight
    if "left" in s:
        return Qt.AlignmentFlag.AlignLeft
    if "bottom" in s:
        return Qt.AlignmentFlag.AlignBottom
    return Qt.AlignmentFlag.AlignTop


def _layout_for_parent(parent: QWidget, horizontal: bool):
    """获取或创建父控件上的水平或垂直布局。"""
    key = "_qt_hlayout" if horizontal else "_qt_vlayout"
    lay = getattr(parent, key, None)
    if lay is not None:
        return lay

    existing = parent.layout()
    if existing is not None:
        if isinstance(existing, QHBoxLayout):
            parent._qt_hlayout = existing
            return existing
        if isinstance(existing, QVBoxLayout):
            parent._qt_vlayout = existing
            return existing

    other_key = "_qt_vlayout" if horizontal else "_qt_hlayout"
    if getattr(parent, other_key, None) is not None:
        return getattr(parent, other_key)

    lay = QHBoxLayout(parent) if horizontal else QVBoxLayout(parent)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    setattr(parent, key, lay)
    return lay


def _apply_pack_size_policy(widget: QWidget, fill=None, expand: bool = False) -> None:
    """Tk ``fill`` / ``expand`` → Qt size policy（不改变父级布局方向）。"""
    sp = widget.sizePolicy()
    if (
        sp.horizontalPolicy() == QSizePolicy.Policy.Fixed
        and sp.verticalPolicy() == QSizePolicy.Policy.Fixed
    ):
        return
    hp = QSizePolicy.Policy.Preferred
    vp = QSizePolicy.Policy.Preferred
    if fill is not None:
        f = str(fill).lower()
        if "x" in f or "both" in f:
            hp = QSizePolicy.Policy.Expanding
        if "y" in f or "both" in f:
            vp = QSizePolicy.Policy.Expanding
    if expand:
        hp = QSizePolicy.Policy.Expanding
        vp = QSizePolicy.Policy.Expanding
    sp = widget.sizePolicy()
    sp.setHorizontalPolicy(hp)
    sp.setVerticalPolicy(vp)
    widget.setSizePolicy(sp)


def _margins(padx=0, pady=0):
    """把 Tk 风格 padx/pady 参数转换为整数边距。"""
    if isinstance(padx, tuple):
        px = padx[0] if len(padx) > 0 else 0
    else:
        px = int(padx or 0)
    if isinstance(pady, tuple):
        py = pady[0] if len(pady) > 0 else 0
    elif isinstance(pady, (list, tuple)):
        py = int(pady[0]) if pady else 0
    else:
        py = int(pady or 0)
    return px, py


def _widget_pack(self: QWidget, side=None, fill=None, expand=False, padx=0, pady=0, **_) -> None:
    """为控件模拟 Tk pack 布局行为。"""
    parent = self.parentWidget()
    if parent is None:
        return
    side_s = str(side).lower() if side is not None else ""
    horizontal = "left" in side_s or "right" in side_s
    lay = _layout_for_parent(parent, horizontal)
    _apply_pack_size_policy(self, fill=fill, expand=expand)
    lay.addWidget(self)
    if expand:
        lay.addStretch(1)


def _widget_grid(self: QWidget, row=0, column=0, rowspan=1, columnspan=1, sticky=None, padx=0, pady=0, **_) -> None:
    """为控件模拟 Tk grid 布局行为。"""
    parent = self.parentWidget()
    if parent is None:
        return
    gl = getattr(parent, "_qt_grid", None)
    if gl is None:
        gl = QGridLayout(parent)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setHorizontalSpacing(6)
        gl.setVerticalSpacing(4)
        parent._qt_grid = gl
    sticky_align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    if sticky:
        st = str(sticky).lower()
        if "n" in st and "w" in st:
            sticky_align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        elif "n" in st and "e" in st:
            sticky_align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop
        elif "s" in st and "e" in st:
            sticky_align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom
        elif "ew" in st:
            sticky_align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            sp = self.sizePolicy()
            sp.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            self.setSizePolicy(sp)
            gl.setColumnStretch(column, 1)
        elif "nsew" in st:
            sticky_align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            sp = self.sizePolicy()
            sp.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            sp.setVerticalPolicy(QSizePolicy.Policy.Expanding)
            self.setSizePolicy(sp)
            gl.setColumnStretch(column, 1)
            gl.setRowStretch(row, 1)
    gl.addWidget(self, row, column, rowspan, columnspan, sticky_align)


def _widget_configure(self, **kw) -> None:
    """为控件模拟常用 Tk configure 参数。"""
    if "state" in kw:
        en = kw["state"] not in (False, "disabled", "readonly")
        self.setEnabled(en)
        if isinstance(self, (_QLineEdit, _QComboBox)):
            self.setReadOnly(kw["state"] == "readonly")
    if "text" in kw and isinstance(self, _QLabel):
        self.setText(str(kw["text"]))
    if "font" in kw:
        f = kw["font"]
        if isinstance(f, (tuple, list)) and len(f) >= 1:
            qf = QFont(str(f[0]), int(f[1]) if len(f) > 1 else 10)
            if len(f) > 2 and "bold" in str(f[2]).lower():
                qf.setBold(True)
            self.setFont(qf)
    if "foreground" in kw and isinstance(self, _QLabel):
        self.setStyleSheet(f"color: {kw['foreground']};")
    if "bg" in kw or "background" in kw:
        bg = kw.get("bg") or kw.get("background")
        self.setStyleSheet(getattr(self, "styleSheet", lambda: "")() + f" background-color: {bg};")


def _make_groupbox(parent, text="", **kw) -> _QGroupBox:
    """创建兼容 Tk 调用风格的分组框。"""
    gb = _QGroupBox(str(text), parent)
    return gb


def _make_label(parent=None, text="", textvariable=None, font=None, foreground=None, **kw) -> _QLabel:
    """``QLabel(parent, text=...)`` 或仅 ``QLabel("文本")``。"""
    actual_parent = None
    label_text = str(text)
    if parent is not None:
        if isinstance(parent, QWidget):
            actual_parent = parent
        else:
            label_text = str(parent)
    lbl = _QLabel(label_text, actual_parent)
    if textvariable is not None:
        textvariable._bind_widget(lbl)
    if font:
        _widget_configure(lbl, font=font)
    if foreground:
        _widget_configure(lbl, foreground=foreground)
    return lbl


def _make_line_edit(parent, textvariable=None, width=0, font=None, **kw) -> _QLineEdit:
    """创建兼容 Tk textvariable 与宽度参数的单行输入框。"""
    initial = textvariable.get() if textvariable else ""
    edit = _QLineEdit(initial, parent)
    if width:
        tune_form_control(edit, chars=int(width), fixed=True)
    if textvariable:
        textvariable._bind_widget(edit)
    if font:
        _widget_configure(edit, font=font)
    return edit


class _ShimComboBox(_QComboBox):
    def __getitem__(self, key):
        """读取兼容 Tk 的下拉框配置项。"""
        if key == "values":
            return [self.itemText(i) for i in range(self.count())]
        raise KeyError(key)

    def __setitem__(self, key, val):
        """写入兼容 Tk 的下拉框配置项。"""
        if key == "values":
            desired = self.currentText()
            self.clear()
            items = [str(v) for v in val]
            if desired and desired not in items:
                items.insert(0, desired)
            self.addItems(items)
            if desired:
                idx = self.findText(desired)
                if idx >= 0:
                    self.setCurrentIndex(idx)
            elif items:
                self.setCurrentIndex(0)
            return
        raise KeyError(key)

    def showPopup(self) -> None:
        """显示下拉列表前执行延迟刷新回调。"""
        cb = getattr(self, "_before_show_popup", None)
        if callable(cb):
            cb()
        super().showPopup()

    def current(self, index=None):
        """读取或设置兼容 Tk 的当前下拉索引。"""
        if index is not None:
            self.setCurrentIndex(int(index))
            return int(index)
        return self.currentIndex()

    def get(self) -> str:
        """返回下拉框当前文本。"""
        return self.currentText()


def _make_combo(parent, textvariable=None, values=None, width=0, state=None, **kw) -> _ShimComboBox:
    """创建兼容 Tk 取值接口的下拉框。"""
    combo = _ShimComboBox(parent)
    if values:
        combo.addItems([str(v) for v in values])
    if textvariable:
        textvariable._bind_widget(combo)
    if width:
        tune_form_control(combo, chars=min(int(width), 12), max_chars=int(width), fixed=int(width) <= 6)
    combo.setEditable(bool(kw.get("editable")))
    if state == "readonly":
        combo.setEditable(False)

    def _set_values(items):
        """延迟更新兼容 Tk 的下拉选项列表。"""
        combo["values"] = items

    combo._shim_set_values = _set_values
    return combo


def _make_button(parent, text="", command=None, **kw) -> _QPushButton:
    """创建兼容 Tk command 参数的按钮。"""
    btn = _QPushButton(str(text), parent)
    if command:
        btn.clicked.connect(lambda checked=False: command())
    if kw.get("style", "").endswith("Accent") or "Accent" in str(kw.get("style", "")):
        btn.setObjectName("accent")
    width = kw.get("width")
    if kw.get("jog"):
        tune_push_button(btn, role="jog")
    elif kw.get("toolbar"):
        tune_push_button(btn, role="toolbar")
    elif kw.get("primary"):
        tune_push_button(
            btn,
            role="primary",
            min_width=int(width) * BTN_CHAR_WIDTH if width else None,
        )
    elif width and int(width) >= 10:
        tune_push_button(btn, role="wide", min_width=int(width) * BTN_CHAR_WIDTH)
    elif kw.get("compact"):
        tune_push_button(btn, role="compact")
    else:
        tune_push_button(btn, role="default")
    return btn


def _make_radio(parent, text="", variable=None, value="", command=None, **kw) -> _QRadioButton:
    """创建兼容 Tk 变量绑定的单选按钮。"""
    rb = _QRadioButton(str(text), parent)
    if variable is not None:
        if not hasattr(variable, "_radio_group"):
            variable._radio_group = []
            variable._value = variable.get() if hasattr(variable, "get") else value
        variable._radio_group.append((rb, str(value)))
        if str(value) == str(getattr(variable, "_value", value)):
            rb.setChecked(True)

        def on_toggled(checked, v=value):
            """在单选按钮选中时同步变量并触发回调。"""
            if checked:
                variable.set(v)
                if command:
                    command()

        rb.toggled.connect(on_toggled)
    return rb


def _make_check(parent, text="", variable=None, command=None, **kw) -> _QCheckBox:
    """创建兼容 Tk 变量绑定的复选框。"""
    cb = _QCheckBox(str(text), parent)
    if variable:
        variable._bind_widget(cb)
    if command:
        cb.toggled.connect(lambda _: command())
    return cb


def _make_progressbar(parent, variable=None, maximum=100, **kw) -> _QProgressBar:
    """创建兼容变量绑定的 Qt 进度条。"""
    bar = _QProgressBar(parent)
    bar.setRange(0, int(maximum))
    if variable is not None:
        variable._bind_widget(bar)
    return bar


def _make_splitter(parent=None, orient="horizontal", **kw) -> _QSplitter:
    """Tk 风格 ``QSplitter(parent, orient=...)`` 或原生 ``QSplitter(Qt.Orientation.*)``。"""
    o = Qt.Orientation.Horizontal
    actual_parent = None

    if parent is not None:
        if isinstance(parent, QWidget):
            actual_parent = parent
        elif isinstance(parent, Qt.Orientation):
            o = parent
        elif "vertical" in str(parent).lower():
            o = Qt.Orientation.Vertical

    if isinstance(orient, Qt.Orientation):
        o = orient
    elif orient and "vertical" in str(orient).lower():
        o = Qt.Orientation.Vertical

    return _QSplitter(o, actual_parent)


def _splitter_add(self: _QSplitter, widget, weight=0, **_) -> None:
    """为 QSplitter 提供 Tk 风格 add 方法。"""
    self.addWidget(widget)
    if weight:
        idx = self.indexOf(widget)
        if idx >= 0:
            self.setStretchFactor(idx, int(weight))


def _tab_add(self: QTabWidget, widget, text="", **_) -> None:
    """为 QTabWidget 提供 Tk 风格 add 方法。"""
    self.addTab(widget, text)


def install_qt_widget_shims() -> None:
    """安装 Tk 风格控件别名与布局方法。"""
    global _SHIMS_INSTALLED
    if _SHIMS_INSTALLED:
        return
    _SHIMS_INSTALLED = True

    QWidget.pack = _widget_pack  # type: ignore[attr-defined]
    QWidget.grid = _widget_grid  # type: ignore[attr-defined]
    QWidget.configure = _widget_configure  # type: ignore[attr-defined]
    QWidget.config = _widget_configure  # type: ignore[attr-defined]
    QWidget.bind = lambda self, *a, **k: None  # type: ignore[attr-defined]
    QWidget.columnconfigure = lambda self, *a, **k: None  # type: ignore[attr-defined]
    QWidget.grid_columnconfigure = lambda self, *a, **k: None  # type: ignore[attr-defined]
    QWidget.grid_rowconfigure = lambda self, *a, **k: None  # type: ignore[attr-defined]
    QWidget.rowconfigure = lambda self, *a, **k: None  # type: ignore[attr-defined]
    QWidget.winfo_exists = lambda self: True  # type: ignore[attr-defined]
    QWidget.yview_moveto = lambda self, *a, **k: None  # type: ignore[attr-defined]
    QWidget.pack_propagate = lambda self, *a, **k: None  # type: ignore[attr-defined]
    QWidget.grid_propagate = lambda self, *a, **k: None  # type: ignore[attr-defined]
    QWidget.update_idletasks = lambda self, *a, **k: None  # type: ignore[attr-defined]

    _QSplitter.add = _splitter_add  # type: ignore[attr-defined]
    QTabWidget.add = _tab_add  # type: ignore[attr-defined]


# Tk 风格工厂（main_window 直接 import 这些名称）
QLabel = _make_label
QLineEdit = _make_line_edit
QComboBox = _make_combo
QPushButton = _make_button
QRadioButton = _make_radio
QCheckBox = _make_check
QGroupBox = _make_groupbox
QSplitter = _make_splitter
QProgressBar = _make_progressbar

install_qt_widget_shims()
