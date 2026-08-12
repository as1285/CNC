"""PySide6 全局样式与字体常量。"""
from __future__ import annotations

import sys
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QGridLayout,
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

BTN_HEIGHT = 24
BTN_HEIGHT_TOOLBAR = 24
BTN_HEIGHT_PRIMARY = 26
BTN_CHAR_WIDTH = 7


def _default_ui_family() -> str:
    """按当前平台返回默认中文界面字体族。"""
    if sys.platform == "win32":
        return "Microsoft YaHei UI"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "Segoe UI"


UI_FAMILY = _default_ui_family()

FONT_UI = UI_FAMILY
FONT_UI_SMALL = UI_FAMILY
FONT_HEADING = UI_FAMILY
FONT_STATUS = UI_FAMILY
FONT_MONO = "Consolas"
FONT_MONO_SMALL = "Consolas"
FONT_MONO_HEADING = "Consolas"

FONT_OTA = UI_FAMILY
FONT_OTA_HEADING = UI_FAMILY
FONT_STABILITY = UI_FAMILY
FONT_STABILITY_HEADING = UI_FAMILY
FONT_SPINDLE = UI_FAMILY
FONT_SPINDLE_HEADING = UI_FAMILY
FONT_SPINDLE_TOP = UI_FAMILY
FONT_SPINDLE_TOP_HEADING = UI_FAMILY

PAD_PAGE = (6, 4)
PAD_SECTION = (4, 3)
SPACING_COMPACT = 4
SPACING_SECTION = 6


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
    grid.setContentsMargins(8, 14, 8, 8)
    grid.setHorizontalSpacing(8)
    grid.setVerticalSpacing(SPACING_COMPACT)
    return grid


def tune_push_button(
    btn: QPushButton,
    *,
    role: str = "default",
    min_width: int | None = None,
) -> QPushButton:
    """统一按钮高度与宽度策略，避免网格/布局把按钮拉得过宽。"""
    if role == "toolbar":
        height = 22
        btn.setFixedHeight(height)
        btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        return btn
    elif role == "primary":
        height = BTN_HEIGHT_PRIMARY
        hp = QSizePolicy.Policy.Fixed
        default_min = 88
    elif role == "wide":
        height = BTN_HEIGHT
        hp = QSizePolicy.Policy.Maximum
        default_min = 80
    elif role == "compact":
        height = 22
        hp = QSizePolicy.Policy.Maximum
        default_min = 0
    elif role == "jog":
        height = 30
        hp = QSizePolicy.Policy.Fixed
        default_min = 52
        btn.setMinimumWidth(min_width or default_min)
        btn.setFixedHeight(height)
        btn.setSizePolicy(hp, QSizePolicy.Policy.Fixed)
        return btn
    else:
        height = BTN_HEIGHT
        hp = QSizePolicy.Policy.Maximum
        default_min = 0

    btn.setFixedHeight(height)
    width = min_width if min_width is not None else default_min
    if width > 0:
        btn.setMinimumWidth(width)
    btn.setSizePolicy(hp, QSizePolicy.Policy.Fixed)
    return btn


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
        widget.setFixedHeight(22)
    return widget


def tune_spin_box(spin: QSpinBox, *, chars: int = 5) -> QSpinBox:
    """收紧 QSpinBox 宽度（含步进按钮区域）；至少容纳 ``chars`` 位数字。"""
    extra = 28
    w = max(56, int(chars) * FORM_CHAR_PX + extra)
    spin.setFixedWidth(w)
    spin.setFixedHeight(22)
    return spin


def mono_font(size: int = 10, *, bold: bool = False) -> QFont:
    """创建指定字号与粗细的等宽字体。"""
    f = QFont(FONT_MONO)
    f.setPointSize(size)
    f.setBold(bold)
    return f


def ui_font(size: int = 10, *, bold: bool = False) -> QFont:
    """创建指定字号与粗细的界面字体。"""
    f = QFont(FONT_UI)
    f.setPointSize(size)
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


def scroll_text_to_top(edit: QPlainTextEdit) -> None:
    """将纯文本控件滚动到顶部。"""
    sb = edit.verticalScrollBar()
    if sb is not None:
        sb.setValue(0)
    edit.moveCursor(QTextCursor.MoveOperation.Start)


def is_pin_top_text_edit(edit: QPlainTextEdit) -> bool:
    """是否为「追加后自动滚到最新」的测试结果文本框（历史名 pin_top，现跟底部）。"""
    return isinstance(edit, _FollowLatestPlainTextEdit)


class _FollowLatestPlainTextEdit(QPlainTextEdit):
    """追加文本后自动滚到最新行，便于盯实时日志。"""

    def appendPlainText(self, text: str) -> None:
        """追加文本后滚动到最新。"""
        super().appendPlainText(text)
        scroll_text_to_end(self)


# 兼容旧名（历史 pin_scroll_top 控件类）
_PinTopPlainTextEdit = _FollowLatestPlainTextEdit


def make_scroll_text(
    parent: QWidget,
    *,
    height_lines: int = 12,
    read_only: bool = True,
    mono_size: int = 10,
    max_width: int = 0,
    pin_scroll_top: bool = False,
    follow_latest: bool | None = None,
) -> tuple[QWidget, QPlainTextEdit]:
    """返回 (容器, QPlainTextEdit)；QPlainTextEdit 自带竖向滚动。

    ``follow_latest=True``（或历史参数 ``pin_scroll_top=True``）：追加后自动滚到最新。
    """
    wrap = QWidget(parent)
    if max_width > 0:
        wrap.setMaximumWidth(int(max_width))
    layout = QVBoxLayout(wrap)
    layout.setContentsMargins(0, 0, 0, 0)
    if follow_latest is None:
        follow_latest = bool(pin_scroll_top)
    txt_cls = _FollowLatestPlainTextEdit if follow_latest else QPlainTextEdit
    txt = txt_cls(wrap)
    txt.setFont(mono_font(mono_size))
    txt.setReadOnly(read_only)
    txt.setLineWrapMode(QPlainTextEdit.WidgetWidth)
    if height_lines > 0:
        fm = txt.fontMetrics()
        txt.setMinimumHeight(fm.lineSpacing() * height_lines + 12)
    layout.addWidget(txt)
    return wrap, txt


def make_scroll_page(parent: QWidget) -> tuple[QScrollArea, QWidget, QVBoxLayout]:
    """可滚动页：返回 (QScrollArea, inner, inner_layout)。"""
    scroll = QScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    inner = QWidget()
    inner_layout = QVBoxLayout(inner)
    apply_compact_layout(inner_layout, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]))
    inner._qt_vlayout = inner_layout  # 供 pack shim 复用，避免重复创建布局
    scroll.setWidget(inner)
    return scroll, inner, inner_layout


def test_result_timestamp_line() -> str:
    """生成测试结果区使用的毫秒级时间戳行。"""
    return datetime.now().strftime("[%Y-%m-%d %H:%M:%S.%f")[:-3] + "]\n"


def apply_app_style(
    app: QApplication,
    *,
    bg: str = "#f5f5f5",
    fg: str = "#222222",
    text_bg: str = "#ffffff",
    text_fg: str = "#1a1a1a",
    button_bg: str = "#e8e8e8",
    button_fg: str = "#222222",
    accent: str = "#0066cc",
) -> None:
    """Fusion + 浅色主题 QSS（对齐 tkinter configure_global_style）。"""
    app.setStyle("Fusion")
    app.setFont(QFont(UI_FAMILY, 10))
    qss = f"""
    QMainWindow, QWidget {{
        background-color: {bg};
        color: {fg};
        font-family: "{UI_FAMILY}";
        font-size: 10pt;
    }}
    QToolTip {{
        background-color: #fffdf2;
        color: #222222;
        border: 1px solid #b8b08a;
        padding: 4px 6px;
    }}
    QGroupBox {{
        font-weight: bold;
        font-size: 9pt;
        border: 1px solid #c8c8c8;
        border-radius: 4px;
        margin-top: 6px;
        padding-top: 6px;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 6px;
        padding: 0 3px;
    }}
    QPushButton {{
        background-color: {button_bg};
        color: {button_fg};
        border: 1px solid #b8b8b8;
        border-radius: 4px;
        padding: 2px 8px;
        min-height: 20px;
        font-size: 9pt;
    }}
    QPushButton:hover {{
        background-color: #dcdcdc;
    }}
    QPushButton:disabled {{
        color: #888888;
    }}
    QPushButton#accent {{
        background-color: {accent};
        color: white;
        border: none;
    }}
    QPushButton#accent:hover {{
        background-color: #0055aa;
    }}
    QLineEdit, QSpinBox, QComboBox {{
        background-color: {text_bg};
        color: {text_fg};
        border: 1px solid #c0c0c0;
        border-radius: 4px;
        padding: 2px 6px;
        min-height: 20px;
        font-size: 9pt;
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 22px;
        border-left: 1px solid #c0c0c0;
        background-color: #ececec;
        border-top-right-radius: 4px;
        border-bottom-right-radius: 4px;
    }}
    QComboBox::drop-down:hover {{
        background-color: #dcdcdc;
    }}
    QComboBox::drop-down:pressed {{
        background-color: #d0d0d0;
    }}
    QComboBox::down-arrow {{
        image: none;
        width: 0;
        height: 0;
        border-left: 5px solid transparent;
        border-right: 5px solid transparent;
        border-top: 6px solid #555555;
        margin-right: 1px;
    }}
    QComboBox::down-arrow:on {{
        border-top: none;
        border-bottom: 6px solid #555555;
    }}
    QComboBox::down-arrow:disabled {{
        border-top-color: #aaaaaa;
    }}
    QComboBox::down-arrow:disabled:on {{
        border-bottom-color: #aaaaaa;
    }}
    QComboBox QAbstractItemView {{
        background-color: {text_bg};
        color: {text_fg};
        border: 1px solid #c0c0c0;
        selection-background-color: #d0d8e8;
        selection-color: {text_fg};
        outline: none;
    }}
    QSpinBox::up-button, QSpinBox::down-button {{
        subcontrol-origin: border;
        width: 18px;
        background-color: #ececec;
        border-left: 1px solid #c0c0c0;
    }}
    QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
        background-color: #dcdcdc;
    }}
    QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {{
        background-color: #d0d0d0;
    }}
    QSpinBox::up-arrow {{
        image: none;
        width: 0;
        height: 0;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-bottom: 5px solid #555555;
    }}
    QSpinBox::down-arrow {{
        image: none;
        width: 0;
        height: 0;
        border-left: 4px solid transparent;
        border-right: 4px solid transparent;
        border-top: 5px solid #555555;
    }}
    QSpinBox::up-arrow:disabled, QSpinBox::down-arrow:disabled {{
        border-bottom-color: #aaaaaa;
        border-top-color: #aaaaaa;
    }}
    QPlainTextEdit {{
        background-color: {text_bg};
        color: {text_fg};
        font-family: "{FONT_MONO}";
        font-size: 9pt;
        border: 1px solid #c0c0c0;
    }}
    QTabWidget::pane {{
        border: 1px solid #c0c0c0;
        background: {bg};
        top: -1px;
    }}
    QTabBar::tab {{
        padding: 6px 12px;
        margin-right: 2px;
        border: 1px solid #c0c0c0;
        border-bottom: none;
        border-top-left-radius: 4px;
        border-top-right-radius: 4px;
        background: #efefef;
        color: #333333;
    }}
    QTabBar::tab:selected {{
        background: #d6e8fa;
        color: {accent};
        font-weight: 600;
        border: 1px solid {accent};
        border-bottom: 2px solid {accent};
        margin-bottom: -1px;
    }}
    QTabBar::tab:!selected:hover {{
        background: #e4e4e4;
        color: #222222;
    }}
    QTreeWidget {{
        font-family: "{FONT_MONO}";
        font-size: 9pt;
        background-color: {text_bg};
        alternate-background-color: {text_bg};
    }}
    QTreeWidget::item {{
        background-color: {text_bg};
        color: {text_fg};
    }}
    QTreeWidget::item:selected {{
        background-color: #d0d8e8;
        color: {text_fg};
    }}
    QHeaderView::section {{
        background-color: #ececec;
        padding: 4px;
        border: 1px solid #c8c8c8;
    }}
    QProgressBar {{
        border: 1px solid #c0c0c0;
        border-radius: 3px;
        text-align: center;
        min-height: 10px;
    }}
    QProgressBar::chunk {{
        background-color: {accent};
    }}
    QStatusBar {{
        font-size: 9pt;
        padding-left: 4px;
    }}
    QStatusBar::item {{
        border: none;
    }}
    """
    app.setStyleSheet(qss)
