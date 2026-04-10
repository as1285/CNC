"""
全局 UI 字体与 ttk 样式约定（中文界面优先使用系统 UI 字体，等宽区使用 Consolas）。
"""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk


def _default_ui_family() -> str:
    if sys.platform == "win32":
        return "Microsoft YaHei UI"
    if sys.platform == "darwin":
        return "PingFang SC"
    return "TkDefaultFont"


UI_FAMILY = _default_ui_family()

# 正文字体（按钮、标签、选项卡）
FONT_UI = (UI_FAMILY, 10)
FONT_UI_SMALL = (UI_FAMILY, 9)
# 小节标题（LabelFrame 标题、分区标题）
FONT_HEADING = (UI_FAMILY, 10, "bold")
# 状态栏、辅助说明
FONT_STATUS = (UI_FAMILY, 9)
# 等宽：日志、协议、十六进制、树表格内容
FONT_MONO = ("Consolas", 10)
FONT_MONO_SMALL = ("Consolas", 9)
FONT_MONO_HEADING = ("Consolas", 9, "bold")

# 外边距 (padx, pady)：页面级 / 区块级 / 控件级
PAD_PAGE = (12, 10)
PAD_SECTION = (10, 8)
PAD_WIDGET = (6, 4)


def configure_global_style(
    style: ttk.Style,
    *,
    bg: str,
    fg: str,
    text_bg: str,
    text_fg: str,
    button_bg: str,
    button_fg: str,
    accent: str,
) -> None:
    """
    统一设置 ttk 字体、内边距与常用部件样式。
    需在 style.theme_use(...) 之后调用。
    """
    style.configure(
        ".",
        background=bg,
        foreground=fg,
        font=FONT_UI,
        fieldbackground=text_bg,
    )
    style.configure("TLabel", background=bg, foreground=fg, font=FONT_UI)
    style.configure(
        "TButton",
        background=button_bg,
        foreground=button_fg,
        font=FONT_UI,
        padding=(10, 5),
    )
    style.configure(
        "Accent.TButton",
        background=accent,
        foreground="white",
        font=FONT_UI,
        padding=(12, 6),
    )
    style.configure("TLabelframe", background=bg, foreground=fg)
    style.configure("TLabelframe.Label", background=bg, foreground=fg, font=FONT_HEADING)
    style.configure(
        "TEntry",
        background=text_bg,
        foreground=text_fg,
        fieldbackground=text_bg,
        font=FONT_MONO_SMALL,
    )
    style.configure(
        "TCombobox",
        background=text_bg,
        foreground=text_fg,
        fieldbackground=text_bg,
        font=FONT_UI,
    )
    style.configure("TNotebook", padding=(2, 4))
    style.configure("TNotebook.Tab", padding=(14, 6), font=FONT_UI)
    style.configure("Treeview", font=FONT_MONO_SMALL, rowheight=24)
    style.configure("Treeview.Heading", font=FONT_MONO_HEADING)
    style.configure(
        "Horizontal.TProgressbar",
        thickness=10,
    )


def configure_main_window_layout(root: tk.Tk) -> None:
    """主窗口默认最小尺寸（略增大以适配统一字号）。"""
    root.minsize(880, 620)
