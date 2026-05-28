"""主控实时指令（消息 ID 0x04，载荷单字节）专项测试页。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ui.ui_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE, text_frame_vertical_scrollbar

# (分组标题, [(hex, M字/符号, 功能说明), ...])
_REALTIME_CMD_GROUPS: list[tuple[str, list[tuple[int, str, str]]]] = [
    (
        "基本控制",
        [
            (0x18, "—", "急停"),
            (0x85, "—", "点动停止"),
            (0x84, "—", "描边激光开启"),
            (0x85, "—", "描边激光关闭"),
            (0x21, "!", "加工中暂停"),
            (0x7E, "~", "加工暂停后开始"),
            (0x3F, "?", "获取机器信息"),
            (0x86, "—", "开始手轮"),
            (0x87, "—", "关闭手轮"),
        ],
    ),
    (
        "喷淋",
        [
            (0xB8, "M7", "左喷淋开"),
            (0xB9, "M8", "右喷淋开"),
            (0xBA, "M9", "喷淋关"),
        ],
    ),
    (
        "吹渣 / 环境",
        [
            (0xDB, "M101", "左后吹渣开"),
            (0xB0, "M104", "右后吹渣开"),
            (0xB1, "M105", "左中吹渣开"),
            (0xB2, "M106", "右中吹渣开"),
            (0xB3, "M107", "吹渣关"),
            (0xDA, "M109", "摄像头吹渣开"),
            (0xA2, "M102", "空气净化风扇开"),
            (0xA3, "M103", "空气净化风扇关"),
        ],
    ),
    (
        "主轴喷气 / 真空 / 照明",
        [
            (0xE1, "M113", "主轴喷气电磁阀开"),
            (0xE2, "M114", "主轴喷气电磁阀关"),
            (0xAB, "M125", "真空吸盘开"),
            (0xAC, "M126", "真空吸盘关"),
            (0xA4, "M138", "照明灯开"),
            (0xA5, "M139", "照明灯关"),
        ],
    ),
    (
        "主轴风扇",
        [
            (0xA8, "M108", "主轴风扇开(100%)"),
            (0xA9, "M110", "主轴风扇关"),
        ],
    ),
    (
        "排渣螺杆（开/关）",
        [
            (0x8B, "M128", "前螺杆开(100%)"),
            (0xBC, "M129", "前螺杆关"),
            (0x8D, "M130", "左螺杆开(100%)"),
            (0xBE, "M131", "左螺杆关"),
            (0x8F, "M132", "右螺杆开(100%)"),
            (0xA0, "M133", "右螺杆关"),
        ],
    ),
    (
        "排渣螺杆（转向）",
        [
            (0xDC, "M235", "前螺杆正转"),
            (0xDD, "M236", "前螺杆反转"),
            (0xDE, "M237", "左螺杆正转"),
            (0xDF, "M238", "左螺杆反转"),
            (0xE0, "M239", "右螺杆正转"),
            (0xE3, "M240", "右螺杆反转"),
        ],
    ),
    (
        "刀柄 / 虎钳",
        [
            (0xD8, "M233", "紧刀"),
            (0xD9, "M234", "松刀"),
            (0xE4, "M241", "虎钳松开"),
            (0xE5, "M242", "虎钳加紧"),
            (0xE6, "M243", "虎钳停止"),
        ],
    ),
    (
        "状态灯",
        [
            (0xE7, "M244", "状态灯红色"),
            (0xE8, "M245", "状态灯蓝色"),
            (0xE9, "M246", "状态灯绿色"),
        ],
    ),
]

_FEED_OVERRIDE = [
    (0xC0 + i, f"M{200 + i}", f"进给倍率 {i * 10}%") for i in range(16)
]
_SPINDLE_OVERRIDE = [
    (0xD0 + i, f"M{225 + i}", f"主轴转速 {50 + i * 10}%") for i in range(8)
]


class RealtimeCmdTestModule:
    def __init__(self, parent, notebook, send_command_async, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.log = log
        self.result_text = None

    def get_ui_context(self):
        return (self.result_text, False)

    def _send_byte(self, hx: int) -> None:
        self.send_command_async(bytes([hx & 0xFF]), ui_context=self.get_ui_context())

    def create_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="实时指令测试")

        content = ttk.Frame(tab)
        content.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=PAD_PAGE[1])

        left = ttk.Frame(content)
        left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))

        right = ttk.LabelFrame(content, text="测试结果", width=400)
        right.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)
        rt_outer, self.result_text = text_frame_vertical_scrollbar(
            right, height=30, font=FONT_MONO
        )
        rt_outer.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        left.grid_rowconfigure(0, weight=1)
        left.grid_columnconfigure(0, weight=1)
        canvas = tk.Canvas(left, highlightthickness=0, borderwidth=0)
        vsb = ttk.Scrollbar(left, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner_id = canvas.create_window((0, 0), window=inner, anchor=tk.NW)

        def _on_inner_configure(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        inner.bind("<Configure>", _on_inner_configure)

        def _on_canvas_configure(event):
            canvas.itemconfigure(inner_id, width=max(event.width, 1))

        canvas.bind("<Configure>", _on_canvas_configure)
        canvas.configure(yscrollcommand=vsb.set)
        canvas.grid(row=0, column=0, sticky=tk.NSEW)
        vsb.grid(row=0, column=1, sticky=tk.NS)

        for seq in ("<MouseWheel>",):
            canvas.bind(seq, lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))
        canvas.bind("<Button-4>", lambda _e: canvas.yview_scroll(-3, "units"))
        canvas.bind("<Button-5>", lambda _e: canvas.yview_scroll(3, "units"))

        ttk.Label(
            inner,
            text="载荷为单字节 hex，走实时消息 0x04（与队列 M 字不同通道）；序号使用「实时消息序号」。",
            font=FONT_UI_SMALL,
            wraplength=640,
        ).pack(anchor=tk.W, padx=8, pady=(4, 8))

        sty = ttk.Style(self.parent.root)
        sty.configure("RtCmd.TButton", font=FONT_UI_SMALL, padding=(4, 3))
        btn_kw = {"style": "RtCmd.TButton", "width": 14}
        btn_kw_compact = {"style": "RtCmd.TButton", "width": 10}

        for title, items in _REALTIME_CMD_GROUPS:
            self._add_button_group(inner, title, items, btn_kw, cols=4)

        self._add_button_group(inner, "进给倍率", _FEED_OVERRIDE, btn_kw_compact, cols=8)
        self._add_button_group(inner, "主轴转速倍率", _SPINDLE_OVERRIDE, btn_kw_compact, cols=8)

    def _add_button_group(
        self,
        parent: ttk.Frame,
        title: str,
        items: list[tuple[int, str, str]],
        btn_kw: dict,
        *,
        cols: int,
    ) -> None:
        lf = ttk.LabelFrame(parent, text=title)
        lf.pack(padx=8, pady=6, fill=tk.X)
        grid = ttk.Frame(lf)
        grid.pack(fill=tk.X, padx=6, pady=6)
        for i, (hx, m_ref, desc) in enumerate(items):
            r, c = divmod(i, cols)
            btn = ttk.Button(
                grid,
                text=desc,
                command=lambda b=hx: self._send_byte(b),
                **btn_kw,
            )
            btn.grid(row=r, column=c, padx=2, pady=2, sticky=tk.W)
            tip_parts = [desc, f"0x{hx:02X}"]
            if m_ref and m_ref != "—":
                tip_parts.append(m_ref)
            self._attach_tooltip(btn, " · ".join(tip_parts))

    def _attach_tooltip(self, widget: tk.Widget, text: str) -> None:
        tip: tk.Toplevel | None = None

        def show(_event=None):
            nonlocal tip
            if tip is not None:
                return
            tip = tk.Toplevel(widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{widget.winfo_rootx() + 12}+{widget.winfo_rooty() + 24}")
            ttk.Label(tip, text=text, font=FONT_UI_SMALL, padding=4).pack()

        def hide(_event=None):
            nonlocal tip
            if tip is not None:
                tip.destroy()
                tip = None

        widget.bind("<Enter>", show)
        widget.bind("<Leave>", hide)
