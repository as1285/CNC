"""全局 Qt 样式：明暗主题色板、字体、紧凑布局，以及各页共用的控件微调。

``apply_app_style`` / ``apply_theme`` 在启动时按配置套用浅/深底色。
各页应使用 ``PAD_PAGE``、``apply_compact_layout``、``make_scroll_text``、
``tune_push_button``、``set_button_intent`` 等，避免再写死颜色或字号。控件高度看 ``CTRL_HEIGHT``，
界面字号看 ``FONT_PT_UI``。``current_palette()`` 取当前语义色。
"""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime

from PySide6.QtCore import QPointF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

FORM_CHAR_PX = 7
FORM_COMBO_ARROW_PX = 22

# 全局控件尺寸：按钮 / 单行输入 / 下拉 / 勾选同一高度与字号
FONT_PT_UI = 9
FONT_PT_MONO = 9
CTRL_HEIGHT = 24
CTRL_HEIGHT_JOG = 28
CTRL_PAD_X = 10

BTN_CHAR_WIDTH = 7


def _default_ui_family() -> str:
    """按当前平台返回默认中文界面字体族。"""
    if sys.platform == "win32":
        return "Microsoft YaHei UI"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Segoe UI"


UI_FAMILY = _default_ui_family()

# 两个语义基础字体族：界面通用 + 等宽（日志/代码/数据）
FONT_UI = UI_FAMILY
FONT_MONO = "Consolas"

# 仍被各页 import 的别名（取值均指向上面两族）
FONT_UI_SMALL = FONT_STATUS = FONT_UI

PAD_PAGE = (10, 8)
SPACING_COMPACT = 6
SPACING_SECTION = 10


def apply_compact_layout(
    layout,
    *,
    margins: tuple[int, int, int, int] | None = None,
    spacing: int | None = None,
) -> None:
    """统一紧凑页边距与控件间距。"""
    if margins is not None:
        layout.setContentsMargins(*margins)
    else:
        layout.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])
    layout.setSpacing(spacing if spacing is not None else SPACING_SECTION)


def compact_group_grid(grid: QGridLayout) -> QGridLayout:
    """分组框内网格：小边距、对齐列宽。"""
    grid.setContentsMargins(12, 18, 12, 12)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(SPACING_COMPACT)
    return grid


def tune_push_button(
    btn: QPushButton,
    *,
    role: str = "default",
    min_width: int | None = None,
) -> QPushButton:
    """统一按钮高度；role 只影响宽度策略。点动键略高便于点按。"""
    if role == "jog":
        btn.setProperty("ctrl", "jog")
        btn.setMinimumWidth(min_width or 52)
        btn.setFixedHeight(CTRL_HEIGHT_JOG)
        btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        return btn
    if role == "toolbar":
        hp = QSizePolicy.Policy.Fixed
        default_min = 0
    elif role == "primary":
        hp = QSizePolicy.Policy.Fixed
        default_min = 88
    elif role == "wide":
        hp = QSizePolicy.Policy.Maximum
        default_min = 80
    elif role == "compact":
        hp = QSizePolicy.Policy.Maximum
        default_min = 0
    else:
        hp = QSizePolicy.Policy.Maximum
        default_min = 0

    btn.setProperty("ctrl", role if role in ("primary", "toolbar", "wide", "compact") else "default")
    btn.setFixedHeight(CTRL_HEIGHT)
    width = min_width if min_width is not None else default_min
    if width > 0:
        btn.setMinimumWidth(width)
    btn.setSizePolicy(hp, QSizePolicy.Policy.Fixed)
    return btn


def set_button_intent(btn: QPushButton, intent: str, *, segment: str = "") -> None:
    """给按钮打上语义（primary / danger / warn / quiet / busy），样式走主题 QSS。

    ``segment`` 为 ``left`` / ``right`` 时做成连在一起的一对。意图没变则不刷新。
    """
    segment = segment or ""
    if btn.property("intent") == intent and (btn.property("segment") or "") == segment:
        return
    btn.setProperty("intent", intent)
    btn.setProperty("segment", segment)
    btn.setCursor(
        Qt.CursorShape.ArrowCursor
        if intent == "busy"
        else Qt.CursorShape.PointingHandCursor
    )
    style = btn.style()
    style.unpolish(btn)
    style.polish(btn)
    btn.update()


def _button_intent_qss(p: Palette) -> str:
    """主操作 / 危险 / 警示 / 弱化 / 进行中 五套按钮，明暗各一套填充色。"""
    if p.mode == "dark":
        primary_bg, primary_fg = "#e8ebf0", "#1c2128"
        primary_hover, primary_pressed = "#d5dae2", "#c3cad3"
        danger_bg, danger_fg = "#8a3a36", "#fff5f4"
        danger_hover, danger_pressed = "#a04640", "#6e2e2b"
        warn_bg, warn_fg, warn_border = "#4a3c22", "#f6e0a8", "#e0b04a"
        warn_hover, warn_pressed = "#5c4a2a", "#3d311c"
    else:
        primary_bg, primary_fg = "#2563eb", "#ffffff"
        primary_hover, primary_pressed = "#1d4ed8", "#1e40af"
        danger_bg, danger_fg = "#b91c1c", "#ffffff"
        danger_hover, danger_pressed = "#991b1b", "#7f1d1d"
        warn_bg, warn_fg, warn_border = "#fff7ed", "#9a3412", "#d97706"
        warn_hover, warn_pressed = "#ffedd5", "#fed7aa"
    return f"""
    QPushButton[intent="primary"] {{
        background-color: {primary_bg};
        color: {primary_fg};
        border: 1px solid {primary_bg};
        font-weight: 600;
    }}
    QPushButton[intent="primary"]:hover {{
        background-color: {primary_hover};
        border-color: {primary_hover};
    }}
    QPushButton[intent="primary"]:pressed {{
        background-color: {primary_pressed};
        border-color: {primary_pressed};
    }}
    QPushButton[intent="danger"] {{
        background-color: {danger_bg};
        color: {danger_fg};
        border: 1px solid {danger_bg};
        font-weight: 600;
    }}
    QPushButton[intent="danger"]:hover {{
        background-color: {danger_hover};
        border-color: {danger_hover};
    }}
    QPushButton[intent="danger"]:pressed {{
        background-color: {danger_pressed};
        border-color: {danger_pressed};
    }}
    QPushButton[intent="warn"] {{
        background-color: {warn_bg};
        color: {warn_fg};
        border: 1px solid {warn_border};
        font-weight: 600;
    }}
    QPushButton[intent="warn"]:hover {{
        background-color: {warn_hover};
    }}
    QPushButton[intent="warn"]:pressed {{
        background-color: {warn_pressed};
    }}
    QPushButton[intent="quiet"] {{
        background-color: transparent;
        color: {p.base_fg};
        border: 1px solid {p.border};
        font-weight: 400;
    }}
    QPushButton[intent="quiet"]:hover {{
        background-color: {p.hover_bg};
        border-color: {p.mark};
    }}
    QPushButton[intent="quiet"]:pressed {{
        background-color: {p.pressed_bg};
    }}
    QPushButton[intent="busy"],
    QPushButton[intent="busy"]:disabled {{
        background-color: {p.control_bg};
        color: {p.base_fg};
        border: 1px solid {p.mark};
        font-weight: 600;
    }}
    QPushButton[intent="primary"]:disabled,
    QPushButton[intent="danger"]:disabled,
    QPushButton[intent="warn"]:disabled {{
        background-color: {p.control_bg};
        color: {p.disabled_fg};
        border: 1px solid {p.border};
        font-weight: 400;
    }}
    QPushButton[intent="quiet"]:disabled {{
        background-color: transparent;
        color: {p.disabled_fg};
        border: 1px solid {p.border_soft};
        font-weight: 400;
    }}
    QPushButton[segment="left"] {{
        border-top-right-radius: 0px;
        border-bottom-right-radius: 0px;
    }}
    QPushButton[segment="right"] {{
        border-top-left-radius: 0px;
        border-bottom-left-radius: 0px;
        border-left: none;
    }}
    """


def tune_form_control(
    widget: QWidget,
    *,
    chars: int = 6,
    max_chars: int | None = None,
    fixed: bool = False,
) -> QWidget:
    """按字符数收紧 QComboBox / QLineEdit 宽度，避免表单控件被布局拉得过宽。"""
    is_combo = isinstance(widget, QComboBox)
    extra = FORM_COMBO_ARROW_PX if is_combo else 4
    char_px = FORM_CHAR_PX
    if isinstance(widget, (QLineEdit, QComboBox)):
        fm = widget.fontMetrics()
        char_px = max(
            FORM_CHAR_PX,
            fm.horizontalAdvance("0"),
            fm.horizontalAdvance("M"),
        )
    pad = 8 if is_combo else 4
    min_w = max(44, int(chars) * char_px + extra + pad)
    if fixed or max_chars is None:
        widget.setFixedWidth(min_w)
    else:
        max_w = max(min_w, int(max_chars) * char_px + extra + pad)
        widget.setMinimumWidth(min_w)
        widget.setMaximumWidth(max_w)
    if isinstance(widget, (QLineEdit, QComboBox)):
        widget.setFixedHeight(CTRL_HEIGHT)
    return widget


def tune_spin_box(spin: QSpinBox, *, chars: int = 5) -> QSpinBox:
    """收紧 QSpinBox 宽度（含步进按钮区域）；至少容纳 ``chars`` 位数字。"""
    extra = 28
    w = max(56, int(chars) * FORM_CHAR_PX + extra)
    spin.setFixedWidth(w)
    spin.setFixedHeight(CTRL_HEIGHT)
    return spin


def mono_font(size: int | None = None, *, bold: bool = False) -> QFont:
    """创建指定字号与粗细的等宽字体。"""
    f = QFont(FONT_MONO)
    f.setPointSize(FONT_PT_MONO if size is None else size)
    f.setBold(bold)
    return f


def ui_font(size: int | None = None, *, bold: bool = False) -> QFont:
    """创建指定字号与粗细的界面字体。"""
    f = QFont(FONT_UI)
    f.setPointSize(FONT_PT_UI if size is None else size)
    f.setBold(bold)
    return f


def scroll_text_to_end(edit: QPlainTextEdit) -> None:
    """滚到底部（最新日志）；优先走滚动条，避免大文档上 moveCursor 阻塞主线程。"""
    sb = edit.verticalScrollBar()
    if sb is not None:
        sb.setValue(sb.maximum())
        return
    edit.moveCursor(QTextCursor.MoveOperation.End)
    edit.ensureCursorVisible()


def scroll_text_to_start(edit: QPlainTextEdit) -> None:
    """滚到顶部。内容超出可视区时默认看到开头，滚动条停在最上面。"""

    def _apply() -> None:
        """把竖向滚动条钉在最小值。"""
        try:
            sb = edit.verticalScrollBar()
        except RuntimeError:
            return
        if sb is not None:
            sb.setValue(sb.minimum())

    _apply()
    # 文档变高后滚动条最大值才稳定，下一拍再钉一次，避免被追加逻辑拉回底部。
    QTimer.singleShot(0, _apply)


def scroll_text_view(edit: QPlainTextEdit) -> None:
    """钉顶的测试结果滚到开头，其余文本框滚到最新。"""
    if edit.property("pinScrollTop"):
        scroll_text_to_start(edit)
    else:
        scroll_text_to_end(edit)


class _FollowLatestPlainTextEdit(QPlainTextEdit):
    """追加文本后自动滚到最新行，便于盯实时日志。"""

    def appendPlainText(self, text: str) -> None:
        """追加文本后滚动到最新。"""
        super().appendPlainText(text)
        scroll_text_to_end(self)


class _PinScrollTopPlainTextEdit(QPlainTextEdit):
    """写入后滚到开头，测试结果过长时先看到最上面的内容。"""

    def appendPlainText(self, text: str) -> None:
        """追加后滚动条回到顶部。"""
        super().appendPlainText(text)
        scroll_text_to_start(self)

    def setPlainText(self, text: str) -> None:
        """整段替换后滚动条回到顶部。"""
        super().setPlainText(text)
        scroll_text_to_start(self)


def make_scroll_text(
    parent: QWidget,
    *,
    height_lines: int = 12,
    read_only: bool = True,
    mono_size: int | None = None,
    max_width: int = 0,
    pin_scroll_top: bool = False,
    follow_latest: bool | None = None,
    fixed: bool = False,
) -> tuple[QWidget, QPlainTextEdit]:
    """返回 (容器, QPlainTextEdit)；QPlainTextEdit 自带竖向滚动。

    ``pin_scroll_top=True``：写入后滚动条停在最上面，先看到开头。
    ``follow_latest=True``：追加后自动滚到最新。
    ``fixed=True``：高度钉在 ``height_lines``，不随列高拉伸。
    """
    wrap = QWidget(parent)
    if max_width > 0:
        wrap.setMaximumWidth(int(max_width))
    layout = QVBoxLayout(wrap)
    layout.setContentsMargins(0, 0, 0, 0)
    if pin_scroll_top:
        txt_cls = _PinScrollTopPlainTextEdit
    elif follow_latest:
        txt_cls = _FollowLatestPlainTextEdit
    else:
        txt_cls = QPlainTextEdit
    txt = txt_cls(wrap)
    txt.setProperty("pinScrollTop", bool(pin_scroll_top))
    txt.setFont(mono_font(mono_size))
    txt.setReadOnly(read_only)
    txt.setLineWrapMode(QPlainTextEdit.WidgetWidth)
    # 文本框的 sizeHint 往往按几十个字符计宽，会把分隔条和整页最小宽度顶出屏幕。
    txt.setMinimumWidth(0)
    if height_lines > 0:
        fm = txt.fontMetrics()
        h = fm.lineSpacing() * height_lines + 12
        txt.setMinimumHeight(h)
        if fixed:
            txt.setMaximumHeight(h)
            txt.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            wrap.setFixedHeight(h)
    layout.addWidget(txt)
    return wrap, txt


class WrapLabel(QLabel):
    """换行标签。最小宽度为 0，避免一整句把父布局撑出屏幕。"""

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setWordWrap(True)
        self.setMinimumWidth(0)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        policy.setVerticalPolicy(QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        rect = self.fontMetrics().boundingRect(
            0,
            0,
            max(1, int(width)),
            10000,
            int(Qt.TextFlag.TextWordWrap),
            self.text(),
        )
        return rect.height() + 2

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.heightForWidth(160))

    def sizeHint(self) -> QSize:
        return QSize(160, self.heightForWidth(160))


class ElideLabel(QLabel):
    """单行标签。宽度不够时右侧省略，完整文字放在提示里。"""

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__("", parent)
        self._full_text = ""
        self._applying = False
        self.setMinimumWidth(72)
        self.setMaximumWidth(320)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
        policy.setVerticalPolicy(QSizePolicy.Policy.Fixed)
        self.setSizePolicy(policy)
        if text:
            self.setText(text)

    def setText(self, text: str) -> None:
        self._full_text = str(text)
        self.setToolTip(self._full_text)
        self._apply_elide()
        self.updateGeometry()

    def text(self) -> str:
        return self._full_text

    def sizeHint(self) -> QSize:
        width = self.fontMetrics().horizontalAdvance(self._full_text) + 16
        height = max(super().sizeHint().height(), CTRL_HEIGHT)
        return QSize(min(320, max(72, width)), height)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        if self._applying:
            return
        width = self.contentsRect().width()
        # 还没布局时不要按 0 宽度省略，否则标签会被收成空串。
        if width < 8:
            shown = self._full_text
        else:
            shown = self.fontMetrics().elidedText(
                self._full_text, Qt.TextElideMode.ElideRight, width
            )
        self._applying = True
        try:
            super().setText(shown)
        finally:
            self._applying = False


def make_scroll_page(parent: QWidget) -> tuple[QScrollArea, QWidget, QVBoxLayout]:
    """可滚动页：返回 (QScrollArea, inner, inner_layout)。"""
    scroll = QScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    # 窗口窄到放不下时可以横向滚动，避免右侧按钮看不见也点不到
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    inner = QWidget()
    inner_layout = QVBoxLayout(inner)
    apply_compact_layout(inner_layout, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]))
    inner._qt_vlayout = inner_layout  # 供 pack shim 复用，避免重复创建布局
    scroll.setWidget(inner)
    return scroll, inner, inner_layout


def test_result_timestamp_line() -> str:
    """生成测试结果区使用的毫秒级时间戳行。"""
    return datetime.now().strftime("[%Y-%m-%d %H:%M:%S.%f")[:-3] + "]\n"


_CURRENT_MODE = "light"


@dataclass(frozen=True)
class Palette:
    """一套主题配色 token（明/暗各一份实例）。"""

    mode: str
    window_bg: str
    base_fg: str
    surface: str
    surface_fg: str
    border: str
    border_soft: str
    button_bg: str
    button_fg: str
    button_border: str
    hover_bg: str
    control_bg: str
    pressed_bg: str
    disabled_fg: str
    muted_fg: str
    disabled_mark: str
    mark: str
    selection_bg: str
    tab_fg: str
    tab_hover_fg: str
    tooltip_bg: str
    tooltip_fg: str
    tooltip_border: str
    success: str
    warning: str
    danger: str


# 浅色：灰白底，选中与悬停用蓝色强调
LIGHT = Palette(
    mode="light",
    window_bg="#eef2f6",
    base_fg="#172033",
    surface="#ffffff",
    surface_fg="#111827",
    border="#cbd5e1",
    border_soft="#dbe3ec",
    button_bg="#f8fafc",
    button_fg="#263449",
    button_border="#c5d0dd",
    hover_bg="#e6eef8",
    control_bg="#f1f5f9",
    pressed_bg="#dbeafe",
    disabled_fg="#94a3b8",
    muted_fg="#64748b",
    disabled_mark="#b8c0c8",
    mark="#2563eb",
    selection_bg="#dbeafe",
    tab_fg="#526176",
    tab_hover_fg="#1d4ed8",
    tooltip_bg="#172033",
    tooltip_fg="#f9fafb",
    tooltip_border="#111827",
    success="#15803d",
    warning="#b45309",
    danger="#b91c1c",
)

# 深色：柔和灰蓝（避免纯黑/近黑；输入面略亮于窗口底）
DARK = Palette(
    mode="dark",
    window_bg="#2e333c",
    base_fg="#e4e7ec",
    surface="#3a404b",
    surface_fg="#eef0f3",
    border="#525966",
    border_soft="#4a5160",
    button_bg="#454c59",
    button_fg="#eef0f3",
    button_border="#5a6270",
    hover_bg="#515967",
    control_bg="#454c59",
    pressed_bg="#3d4450",
    disabled_fg="#8a929e",
    muted_fg="#a8b0bc",
    disabled_mark="#6a7280",
    mark="#c0c6d0",
    selection_bg="#515967",
    tab_fg="#c5cad3",
    tab_hover_fg="#eef0f3",
    tooltip_bg="#3a404b",
    tooltip_fg="#f2f4f7",
    tooltip_border="#5a6270",
    success="#62c47a",
    warning="#e0b04a",
    danger="#f07a72",
)


def _palette_for(mode: str) -> Palette:
    """按模式名返回调色板（未知一律回退浅色）。"""
    return DARK if str(mode).strip().lower() == "dark" else LIGHT


def set_switch_state(btn: QPushButton, on: bool | None) -> None:
    """开关按钮着色：开为强调色，关为普通，None 表示还没读到设备状态。"""
    state = "unknown" if on is None else ("on" if on else "off")
    if btn.property("switch") == state:
        return
    btn.setProperty("switch", state)
    style = btn.style()
    style.unpolish(btn)
    style.polish(btn)


def _glyph_url(kind: str, color: str) -> str:
    """画出箭头 / 对勾小图并返回路径。

    Qt 样式表不支持用边框拼三角形，那样会显示成一个色块，所以必须用图片。
    """
    folder = os.path.join(tempfile.gettempdir(), "cnc4_test_tool_ui")
    os.makedirs(folder, exist_ok=True)
    base = os.path.join(folder, f"{kind}_{color.lstrip('#')}")
    shapes = {
        "down": ((3, 4.5), (6, 7.5), (9, 4.5)),
        "up": ((3, 7.5), (6, 4.5), (9, 7.5)),
        "check": ((2.5, 6.2), (5, 8.7), (9.5, 3.5)),
        "dash": ((3, 6), (9, 6)),
    }
    for scale, suffix in ((1, ""), (2, "@2x")):
        path = f"{base}{suffix}.png"
        if os.path.exists(path):
            continue
        image = QImage(12 * scale, 12 * scale, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(color), 1.6 * scale)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline([QPointF(x * scale, y * scale) for x, y in shapes[kind]])
        painter.end()
        image.save(path)
    return f"{base}.png".replace("\\", "/")


def build_qss(p: Palette) -> str:
    """按调色板生成全局 QSS（token 化，支持明暗主题）。"""
    intent = _button_intent_qss(p)
    accent = "#2563eb" if p.mode == "light" else "#5b8def"
    arrow_down = _glyph_url("down", p.muted_fg)
    arrow_up = _glyph_url("up", p.muted_fg)
    arrow_off = _glyph_url("down", p.disabled_mark)
    check = _glyph_url("check", "#ffffff")
    dash = _glyph_url("dash", "#ffffff")
    return f"""
    QMainWindow, QWidget {{
        background-color: {p.window_bg};
        color: {p.base_fg};
        font-family: "{UI_FAMILY}";
        font-size: {FONT_PT_UI}pt;
    }}
    QMainWindow {{
        background-color: {p.window_bg};
    }}
    QWidget#topToolbarFrame {{
        background-color: {p.surface};
        border: 1px solid {p.border_soft};
        border-radius: 10px;
    }}
    QLabel, QCheckBox, QRadioButton, QWidget#plainRow {{
        background-color: transparent;
    }}
    QFrame#cardDivider {{
        background-color: {p.border_soft};
        border: none;
    }}
    QToolTip {{
        background-color: {p.tooltip_bg};
        color: {p.tooltip_fg};
        border: 1px solid {p.tooltip_border};
        padding: 4px 6px;
    }}
    QGroupBox {{
        font-weight: bold;
        font-size: {FONT_PT_UI}pt;
        border: 1px solid {p.border_soft};
        border-radius: 8px;
        margin-top: 9px;
        padding-top: 9px;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 6px;
        padding: 0 3px;
        color: {p.base_fg};
    }}
    QPushButton {{
        background-color: {p.button_bg};
        color: {p.button_fg};
        border: 1px solid {p.button_border};
        border-radius: 6px;
        padding: 0px {CTRL_PAD_X}px;
        min-height: {CTRL_HEIGHT}px;
        font-size: {FONT_PT_UI}pt;
        font-weight: 500;
    }}
    QPushButton[ctrl="jog"] {{
        min-height: {CTRL_HEIGHT_JOG}px;
    }}
    QPushButton:hover {{
        background-color: {p.hover_bg};
    }}
    QPushButton:disabled {{
        color: {p.disabled_fg};
    }}
    QPushButton#accent {{
        background-color: {p.button_bg};
        color: {p.button_fg};
        border: 1px solid {p.button_border};
    }}
    QPushButton#accent:hover {{
        background-color: {p.hover_bg};
    }}
    QLineEdit, QSpinBox, QComboBox {{
        background-color: {p.surface};
        color: {p.surface_fg};
        border: 1px solid {p.border};
        border-radius: 6px;
        padding: 0px 6px;
        min-height: {CTRL_HEIGHT}px;
        font-size: {FONT_PT_UI}pt;
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 22px;
        border: none;
        background-color: transparent;
        border-top-right-radius: 4px;
        border-bottom-right-radius: 4px;
    }}
    QComboBox::drop-down:hover {{
        background-color: {p.hover_bg};
    }}
    QComboBox::drop-down:pressed {{
        background-color: {p.pressed_bg};
    }}
    QComboBox::down-arrow {{
        image: url("{arrow_down}");
        width: 12px;
        height: 12px;
    }}
    QComboBox::down-arrow:disabled {{
        image: url("{arrow_off}");
    }}
    QComboBox QAbstractItemView {{
        background-color: {p.surface};
        color: {p.surface_fg};
        border: 1px solid {p.border};
        selection-background-color: {p.selection_bg};
        selection-color: {p.surface_fg};
        outline: none;
    }}
    QAbstractItemView {{
        outline: none;
        padding: 4px;
    }}
    QSpinBox::up-button, QSpinBox::down-button {{
        subcontrol-origin: border;
        width: 18px;
        background-color: {p.control_bg};
        border-left: 1px solid {p.border};
    }}
    QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
        background-color: {p.hover_bg};
    }}
    QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {{
        background-color: {p.pressed_bg};
    }}
    QSpinBox::up-arrow {{
        image: url("{arrow_up}");
        width: 10px;
        height: 10px;
    }}
    QSpinBox::down-arrow {{
        image: url("{arrow_down}");
        width: 10px;
        height: 10px;
    }}
    QPlainTextEdit {{
        background-color: {p.surface};
        color: {p.surface_fg};
        font-family: "{FONT_MONO}";
        font-size: {FONT_PT_MONO}pt;
        border: 1px solid {p.border};
    }}
    QTabWidget::pane {{
        border: none;
        border-top: 1px solid {p.border_soft};
        background: {p.window_bg};
    }}
    QTabWidget#mainPages::pane {{
        border: none;
    }}
    QTabBar::tab {{
        padding: 6px 14px;
        font-size: {FONT_PT_UI}pt;
        margin-right: 2px;
        border: none;
        border-bottom: 2px solid transparent;
        background: transparent;
        color: {p.tab_fg};
    }}
    QTabBar::tab:selected {{
        color: {accent};
        font-weight: 600;
        border-bottom: 2px solid {accent};
    }}
    QTabBar::tab:!selected:hover {{
        color: {p.tab_hover_fg};
        border-bottom: 2px solid {p.border};
    }}
    QListWidget#navSidebar {{
        background-color: {p.surface};
        border: 1px solid {p.border_soft};
        border-radius: 8px;
        padding: 4px;
    }}
    QListWidget#navSidebar::item {{
        border-radius: 6px;
        padding-left: 10px;
        margin: 1px 0px;
        color: {p.base_fg};
    }}
    QListWidget#navSidebar::item:disabled {{
        color: {p.muted_fg};
        padding-left: 4px;
    }}
    QListWidget#navSidebar::item:hover:enabled {{
        background-color: {p.hover_bg};
    }}
    QListWidget#navSidebar::item:selected {{
        background-color: {accent};
        color: #ffffff;
    }}
    QTreeWidget {{
        font-family: "{FONT_MONO}";
        font-size: {FONT_PT_MONO}pt;
        background-color: {p.surface};
        color: {p.surface_fg};
        alternate-background-color: {p.surface};
    }}
    QTreeWidget::item {{
        background-color: {p.surface};
    }}
    QTreeWidget::item:selected {{
        background-color: {p.selection_bg};
        color: {p.surface_fg};
    }}
    QTreeWidget#suiteTree {{
        font-family: "{FONT_UI}";
        font-size: {FONT_PT_UI}pt;
    }}
    QTreeWidget#suiteTree::item {{
        padding: 3px 6px;
        border-bottom: 1px solid {p.border_soft};
    }}
    QTreeWidget#suiteTree::indicator {{
        width: 14px;
        height: 14px;
        border: 1px solid {p.border};
        border-radius: 3px;
        background-color: {p.surface};
    }}
    QTreeWidget#suiteTree::indicator:checked {{
        image: url("{check}");
        background-color: {accent};
        border-color: {accent};
    }}
    QTreeWidget#suiteTree::indicator:indeterminate {{
        image: url("{dash}");
        background-color: {accent};
        border-color: {accent};
    }}
    QTableWidget {{
        background-color: {p.surface};
        color: {p.surface_fg};
        gridline-color: {p.border_soft};
        alternate-background-color: {p.control_bg};
    }}
    QTableWidget::item:selected {{
        background-color: {p.selection_bg};
        color: {p.surface_fg};
    }}
    QHeaderView::section {{
        background-color: {p.control_bg};
        color: {p.base_fg};
        padding: 4px;
        border: 1px solid {p.border_soft};
    }}
    QProgressBar {{
        border: 1px solid {p.border};
        border-radius: 3px;
        text-align: center;
        min-height: 10px;
    }}
    QProgressBar#suiteProgress::chunk {{
        background-color: {p.selection_bg};
    }}
    QProgressBar::chunk {{
        background-color: {p.mark};
    }}
    QStatusBar {{
        font-size: {FONT_PT_UI}pt;
        padding: 5px 10px;
        background-color: {p.surface};
        color: {p.muted_fg};
        border-top: 1px solid {p.border_soft};
    }}
    QStatusBar::item {{
        border: none;
    }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{
        border: 1px solid {p.mark};
    }}
    QLineEdit:hover, QSpinBox:hover, QComboBox:hover {{
        border: 1px solid {p.mark};
    }}
    QPushButton:pressed {{
        background-color: {p.pressed_bg};
    }}
    QPushButton#accent:pressed {{
        background-color: {p.pressed_bg};
    }}
    {intent}
    QPushButton[switch="on"] {{
        background-color: {p.selection_bg};
        color: {accent if p.mode == "light" else p.base_fg};
        border: 1px solid {accent};
        font-weight: 600;
    }}
    QPushButton[switch="unknown"] {{
        color: {p.muted_fg};
    }}
    QPushButton[switch]:disabled {{
        background-color: transparent;
        color: {p.disabled_fg};
        border: 1px solid {p.border_soft};
        font-weight: 400;
    }}
    QCheckBox, QRadioButton {{
        spacing: 6px;
        min-height: {CTRL_HEIGHT}px;
        font-size: {FONT_PT_UI}pt;
    }}
    QCheckBox::indicator, QRadioButton::indicator {{
        width: 14px;
        height: 14px;
    }}
    QCheckBox::indicator {{
        border: 1px solid {p.border};
        border-radius: 3px;
        background-color: {p.surface};
    }}
    QCheckBox::indicator:hover {{
        border-color: {accent};
    }}
    QCheckBox::indicator:checked {{
        image: url("{check}");
        background-color: {accent};
        border-color: {accent};
    }}
    QCheckBox::indicator:disabled {{
        background-color: {p.control_bg};
        border-color: {p.border_soft};
    }}
    QCheckBox::indicator:checked:disabled {{
        background-color: {p.disabled_mark};
    }}
    QRadioButton::indicator {{
        border: 1px solid {p.border};
        border-radius: 8px;
        background-color: {p.surface};
    }}
    QRadioButton::indicator:hover {{
        border-color: {accent};
    }}
    QRadioButton::indicator:checked {{
        width: 8px;
        height: 8px;
        border: 4px solid {accent};
    }}
    QRadioButton::indicator:disabled {{
        border-color: {p.border_soft};
    }}
    QRadioButton::indicator:checked:disabled {{
        border-color: {p.disabled_mark};
    }}
    QMenu {{
        background-color: {p.surface};
        color: {p.surface_fg};
        border: 1px solid {p.border};
        padding: 4px;
    }}
    QMenu::item {{
        padding: 4px 20px;
        border-radius: 4px;
    }}
    QMenu::item:selected {{
        background-color: {p.selection_bg};
        color: {p.surface_fg};
    }}
    QMenu::separator {{
        height: 1px;
        background: {p.border_soft};
        margin: 4px 8px;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 12px;
        margin: 0;
    }}
    QScrollBar::handle:vertical {{
        background: {p.border};
        min-height: 28px;
        border-radius: 6px;
        margin: 2px;
    }}
    QSplitter::handle {{
        background-color: {p.border_soft};
    }}
    QSplitter::handle:hover {{
        background-color: {p.mark};
    }}
    QScrollBar::handle:vertical:hover {{
        background: {p.mark};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 12px;
        margin: 0;
    }}
    QScrollBar::handle:horizontal {{
        background: {p.border};
        min-width: 28px;
        border-radius: 6px;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {p.mark};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0;
    }}
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
    }}
    QLabel#statusOk {{
        color: {p.success};
    }}
    QFrame#panelCard {{
        background-color: {p.surface};
        border: 1px solid {p.border_soft};
        border-radius: 8px;
    }}
    QLabel#panelCardTitle {{
        font-weight: 700;
        color: {p.base_fg};
        background: transparent;
        border: none;
        padding: 0;
    }}
    QLabel#panelHint {{
        color: {p.muted_fg};
        background: transparent;
        border: none;
        padding: 0;
    }}
    QLabel#statusDanger {{
        color: {p.danger};
        background: transparent;
    }}
    QLabel#statusWarn {{
        color: {p.warning};
    }}
    QLabel#statusRun {{
        color: {p.base_fg};
    }}
    QLabel#hintMuted {{
        color: {p.muted_fg};
    }}
    """


def apply_theme(app: QApplication, mode: str = "light") -> str:
    """应用明/暗主题；返回实际生效的模式名。"""
    global _CURRENT_MODE
    from PySide6.QtGui import QColor, QPalette

    p = _palette_for(mode)
    _CURRENT_MODE = p.mode
    app.setStyle("Fusion")
    app.setFont(QFont(UI_FAMILY, FONT_PT_UI))

    # Fusion 原生色板也跟 token，避免未覆盖控件落到纯黑
    pal = QPalette()
    window = QColor(p.window_bg)
    base = QColor(p.surface)
    text = QColor(p.base_fg)
    surface_fg = QColor(p.surface_fg)
    button = QColor(p.button_bg)
    highlight = QColor(p.selection_bg)
    disabled = QColor(p.disabled_fg)
    pal.setColor(QPalette.ColorRole.Window, window)
    pal.setColor(QPalette.ColorRole.WindowText, text)
    pal.setColor(QPalette.ColorRole.Base, base)
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(p.control_bg))
    pal.setColor(QPalette.ColorRole.Text, surface_fg)
    pal.setColor(QPalette.ColorRole.Button, button)
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(p.button_fg))
    pal.setColor(QPalette.ColorRole.Highlight, highlight)
    pal.setColor(QPalette.ColorRole.HighlightedText, surface_fg)
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p.tooltip_bg))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p.tooltip_fg))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(p.muted_fg))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled)
    app.setPalette(pal)

    app.setStyleSheet(build_qss(p))
    return p.mode


def apply_app_style(
    app: QApplication,
    *,
    bg: str | None = None,
    fg: str | None = None,
    text_bg: str | None = None,
    text_fg: str | None = None,
    button_bg: str | None = None,
    button_fg: str | None = None,
) -> None:
    """兼容旧签名：无参=现代浅色；传入颜色则在浅色 token 基础上覆盖对应项。"""
    global _CURRENT_MODE
    overrides: dict[str, str] = {}
    if bg is not None:
        overrides["window_bg"] = bg
    if fg is not None:
        overrides["base_fg"] = fg
    if text_bg is not None:
        overrides["surface"] = text_bg
    if text_fg is not None:
        overrides["surface_fg"] = text_fg
    if button_bg is not None:
        overrides["button_bg"] = button_bg
    if button_fg is not None:
        overrides["button_fg"] = button_fg
    p = replace(LIGHT, **overrides) if overrides else LIGHT
    _CURRENT_MODE = p.mode
    app.setStyle("Fusion")
    app.setFont(QFont(UI_FAMILY, FONT_PT_UI))
    app.setStyleSheet(build_qss(p))


def current_palette() -> Palette:
    """返回当前生效的调色板实例（供散落样式引用主题语义色）。"""
    return _palette_for(_CURRENT_MODE)


# 机器状态徽章配色（浅色值对齐原实现，深色为新增协调值）
_BADGE_COLORS: dict[str, dict[str, tuple[str, str]]] = {
    "light": {
        "off": ("#666666", "#eeeeee"),
        "ok": ("#1b5e20", "#c8e6c9"),
        "run": ("#374151", "#e5e7eb"),
        "hold": ("#e65100", "#ffe0b2"),
        "alarm": ("#b71c1c", "#ffcdd2"),
    },
    "dark": {
        "off": ("#b0b8c2", "#454c59"),
        "ok": ("#7ad69a", "#2a4636"),
        "run": ("#e4e7ec", "#454c59"),
        "hold": ("#e8c06a", "#4a3c22"),
        "alarm": ("#f59a94", "#4a2a2a"),
    },
}


def status_badge_qss(kind: str, mode: str | None = None) -> str:
    """机器状态徽章 QSS（随主题明暗自适应）。"""
    table = _BADGE_COLORS.get(mode or _CURRENT_MODE, _BADGE_COLORS["light"])
    fg, bg = table.get(kind, table["off"])
    return f"color: {fg}; background: {bg}; padding: 2px 8px; border-radius: 3px;"
