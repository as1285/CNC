"""
全局 UI 字体与 ttk 样式约定（中文界面优先使用系统 UI 字体，等宽区使用 Consolas）。
"""
from __future__ import annotations

import sys
from datetime import datetime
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

# OTA 升级页：比全局正文再小一号，压缩按钮与分区标题占用高度
FONT_OTA = (UI_FAMILY, 8)
FONT_OTA_HEADING = (UI_FAMILY, 8, "bold")

# 稳定性测试页：与 OTA 类似，压缩纵向占用，避免底部按钮被挤出可视区域
FONT_STABILITY = (UI_FAMILY, 8)
FONT_STABILITY_HEADING = (UI_FAMILY, 8, "bold")

# 外设测试 · 主轴控制（含探针、倍率按钮网）：缩小正文以减轻拥挤
FONT_SPINDLE = (UI_FAMILY, 8)
FONT_SPINDLE_HEADING = (UI_FAMILY, 8, "bold")
# 主轴控制 / 探针区再压一档（页面上方信息密度）
FONT_SPINDLE_TOP = (UI_FAMILY, 7)
FONT_SPINDLE_TOP_HEADING = (UI_FAMILY, 7, "bold")


def configure_spindle_tab_styles(style: ttk.Style) -> None:
    """外设「主轴控制」子页专用 ttk 样式（与 OTA/稳定性页同级思路）。"""
    style.configure("Spindle.TLabel", font=FONT_SPINDLE)
    style.configure("Spindle.TButton", font=FONT_SPINDLE, padding=(4, 1))
    style.configure("Spindle.TLabelframe", font=FONT_SPINDLE)
    style.configure("Spindle.TLabelframe.Label", font=FONT_SPINDLE_HEADING)
    style.configure("Spindle.TEntry", font=("Consolas", 8))
    style.configure("SpindleTop.TLabel", font=FONT_SPINDLE_TOP)
    style.configure("SpindleTop.TButton", font=FONT_SPINDLE_TOP, padding=(3, 0))
    style.configure("SpindleTop.TLabelframe", font=FONT_SPINDLE_TOP)
    style.configure("SpindleTop.TLabelframe.Label", font=FONT_SPINDLE_TOP_HEADING)
    style.configure("SpindleTop.TEntry", font=("Consolas", 7))


def configure_stability_tab_styles(style: ttk.Style, *, accent: str = "#0066cc") -> None:
    """稳定性测试专用 ttk 样式（在主窗口 configure_global_style 之后调用）。"""
    style.configure("Stability.TLabel", font=FONT_STABILITY)
    style.configure("Stability.TButton", font=FONT_STABILITY, padding=(5, 2))
    style.configure("Stability.TLabelframe", font=FONT_STABILITY)
    style.configure("Stability.TLabelframe.Label", font=FONT_STABILITY_HEADING)
    style.configure("Stability.TEntry", font=FONT_MONO_SMALL)
    style.configure(
        "Stability.Accent.TButton",
        background=accent,
        foreground="white",
        font=FONT_STABILITY,
        padding=(7, 3),
    )


def configure_ota_tab_styles(style: ttk.Style) -> None:
    """OTA 升级标签页专用 ttk 样式（在主窗口 configure_global_style 之后调用）。"""
    style.configure("OTA.TLabel", font=FONT_OTA)
    style.configure("OTA.TButton", font=FONT_OTA, padding=(5, 2))
    style.configure("OTA.TLabelframe", font=FONT_OTA)
    style.configure("OTA.TLabelframe.Label", font=FONT_OTA_HEADING)
    style.configure("OTA.TEntry", font=FONT_MONO_SMALL)
    style.configure("OTA.TCombobox", font=FONT_OTA)
    style.configure("OTA.Horizontal.TProgressbar", thickness=8)
    style.configure("OTA.Treeview", font=FONT_MONO_SMALL, rowheight=20)
    style.configure("OTA.Treeview.Heading", font=FONT_MONO_HEADING)


# 外边距 (padx, pady)：页面级 / 区块级 / 控件级
PAD_PAGE = (12, 10)
PAD_SECTION = (10, 8)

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
    # 主窗口顶部工具条：与 Accent 同色，减小竖向内边距以压缩顶栏高度
    style.configure(
        "ToolbarAccent.TButton",
        background=accent,
        foreground="white",
        font=FONT_UI,
        padding=(8, 3),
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
    style.configure("TNotebook", padding=(2, 2))
    style.configure("TNotebook.Tab", padding=(12, 4), font=FONT_UI)
    style.configure("Treeview", font=FONT_MONO_SMALL, rowheight=24)
    style.configure("Treeview.Heading", font=FONT_MONO_HEADING)
    style.configure(
        "Horizontal.TProgressbar",
        thickness=10,
    )


def configure_main_window_layout(root: tk.Tk) -> None:
    """主窗口默认最小尺寸（略增大以适配统一字号）。"""
    root.minsize(880, 620)


def test_result_timestamp_line() -> str:
    """「测试结果」等多行控件每追加一块正文时使用的块首时间行（精确到毫秒）。"""
    return datetime.now().strftime("[%Y-%m-%d %H:%M:%S.%f")[:-3] + "]\n"


def text_frame_vertical_scrollbar(parent: tk.Misc, **text_kw):
    """
    在 ``parent`` 内创建 ``tk.Text`` + 右侧 ``ttk.Scrollbar``（竖向）。
    返回 ``(outer_frame, text_widget)``；请将 ``outer_frame`` 用 pack/grid 放入布局。
    """
    outer = ttk.Frame(parent)
    txt = tk.Text(outer, **text_kw)
    vsb = ttk.Scrollbar(outer, orient=tk.VERTICAL, command=txt.yview)
    txt.configure(yscrollcommand=vsb.set)
    vsb.pack(side=tk.RIGHT, fill=tk.Y)
    txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    return outer, txt
