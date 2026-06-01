import random
import re
import threading

import tkinter as tk
from tkinter import ttk

from ui.ui_style import (
    FONT_MONO,
    FONT_UI_SMALL,
    PAD_PAGE,
    configure_spindle_tab_styles,
    text_frame_vertical_scrollbar,
)

# 从 $T 等回包原始字节中抓取 Grbl 风格 $N=value。
# 值必须严格匹配数值 token，避免把同一缓冲里紧挨着的其它帧（如 0x06 载荷「R」、CRC、FA）吃进「数值」导致 0.153R 类乱码。
_TOOL_SETTING_DOLLAR_LINE_RE = re.compile(
    rb"\$([0-9]{1,4})\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
)


def parse_dollar_param_lines_from_controller_rx(rx: bytes) -> dict[int, str]:
    """解析固件回显中的 ``$200=…``、``$210=…`` 等行，返回参号→字符串值（后者覆盖前者）。"""
    out: dict[int, str] = {}
    if not rx:
        return out
    for m in _TOOL_SETTING_DOLLAR_LINE_RE.finditer(rx):
        try:
            n = int(m.group(1))
        except ValueError:
            continue
        val = m.group(2).decode("utf-8", errors="replace").strip()
        out[n] = val
    return out


def _tool_setting_magazine_rows(start_param: int, orientation: str) -> list[tuple[int, str, str]]:
    """对刀仪参数：$210–$227（竖）、$228–$245（横），默认值与协议说明一致。"""
    blocks = [
        ("1号刀", (2.0, 0.0, 0.0)),
        ("2号刀", (-1.0, 10.0, 10.0)),
        ("3号刀", (-1.0, 20.0, 20.0)),
        ("4号刀", (-1.0, 30.0, 30.0)),
        ("5号刀", (-1.0, 40.0, 40.0)),
        ("对刀仪", (-1.0, 50.0, 50.0)),
    ]
    rows: list[tuple[int, str, str]] = []
    p = start_param
    for name, xyz in blocks:
        for axis, v in zip("XYZ", xyz):
            rows.append((p, f"刀库{orientation}·{name}{axis}坐标", f"{v:.3f}"))
            p += 1
    return rows


class PeripheralTestModule:
    def __init__(self, parent, notebook, send_command, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.log = log
        self.peripheral_notebook = None
        self.result_text = None
        self._door_auto_stop = threading.Event()
        self._door_auto_stop.set()
        self._door_auto_thread = None
        self._rfid_auto_stop = threading.Event()
        self._rfid_auto_stop.set()
        self._rfid_auto_thread = None
        self._tool_setting_vars: dict[int, tk.StringVar] = {}
        self._peripheral_tab = None
        self._peripheral_paned = None

    def _apply_peripheral_result_sash(self, retry: int = 0) -> None:
        """「测试结果」默认约占 55% 宽；切换回本页时重新应用（避免初次在隐藏标签上算错宽度）。"""
        paned = getattr(self, "_peripheral_paned", None)
        tab = getattr(self, "_peripheral_tab", None)
        if paned is None or tab is None:
            return
        try:
            paned.update_idletasks()
            tw = int(paned.winfo_width())
            if tw <= 1 and retry < 30:
                tab.after(100, lambda: self._apply_peripheral_result_sash(retry + 1))
                return
            if tw <= 1:
                return
            min_right = 520
            right_w = max(min_right, int(tw * 0.55))
            paned.sashpos(0, max(tw - right_w, int(tw * 0.38)))
        except tk.TclError:
            pass

    def _on_peripheral_tab_shown(self, _event=None) -> None:
        if self._peripheral_tab is None:
            return
        try:
            if self.notebook.select() != str(self._peripheral_tab):
                return
        except tk.TclError:
            return
        self._apply_peripheral_result_sash()

    def create_peripheral_tab(self):
        """创建外设测试标签页"""
        peripheral_tab = ttk.Frame(self.notebook)
        self.notebook.add(peripheral_tab, text="外设测试")
        self._peripheral_tab = peripheral_tab
        
        # 可拖拽分隔：默认「测试结果」约占 55% 宽
        paned = ttk.Panedwindow(peripheral_tab, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=PAD_PAGE[1])
        self._peripheral_paned = paned

        left_frame = ttk.Frame(paned)
        right_frame = ttk.LabelFrame(paned, text="测试结果")
        try:
            paned.add(left_frame, weight=2)
            paned.add(right_frame, weight=5)
        except tk.TclError:
            paned.add(left_frame)
            paned.add(right_frame)

        peripheral_tab.after(200, self._apply_peripheral_result_sash)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_peripheral_tab_shown, add="+")
        self.peripheral_notebook = ttk.Notebook(left_frame)
        self.peripheral_notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        rt_outer, self.result_text = text_frame_vertical_scrollbar(
            right_frame, height=30, font=FONT_MONO
        )
        rt_outer.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 刀库测试
        self.create_tool_changer_tab()
        
        # 主轴控制测试
        self.create_spindle_tab()
        
        # 辅助设备测试
        self.create_auxiliary_tab()

        # 虎钳（主控 M241/M242/M243 + 实时 0xE4/0xE5/0xE6）
        self.create_vise_tab()

        # 副控制器（排渣）
        self.create_subcontroller_tab()
        
        # 运动控制测试
        self.create_motion_tab()

        # 对刀测试（$200–$245）
        self.create_tool_setting_tab()
    
    def create_tool_changer_tab(self):
        """创建刀库测试标签页（左侧可滚动，避免窗体较矮时底部区块被裁切）"""
        tool_changer_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(tool_changer_tab, text="刀库测试")
        tool_changer_tab.grid_rowconfigure(0, weight=1)
        tool_changer_tab.grid_columnconfigure(0, weight=1)
        scroll_canvas = tk.Canvas(tool_changer_tab, highlightthickness=0, borderwidth=0)
        vsb = ttk.Scrollbar(
            tool_changer_tab, orient=tk.VERTICAL, command=scroll_canvas.yview
        )
        inner = ttk.Frame(scroll_canvas)
        inner_id = scroll_canvas.create_window((0, 0), window=inner, anchor=tk.NW)

        def _on_inner_configure(_event=None):
            scroll_canvas.configure(scrollregion=scroll_canvas.bbox("all"))

        inner.bind("<Configure>", _on_inner_configure)

        def _on_canvas_configure(event):
            w = max(event.width, 1)
            scroll_canvas.itemconfigure(inner_id, width=w)

        scroll_canvas.bind("<Configure>", _on_canvas_configure)

        def _wheel(event):
            if getattr(event, "delta", 0):
                scroll_canvas.yview_scroll(int(-event.delta / 120), "units")

        scroll_canvas.bind("<MouseWheel>", _wheel)
        scroll_canvas.bind("<Button-4>", lambda e: scroll_canvas.yview_scroll(-3, "units"))
        scroll_canvas.bind(
            "<Button-5>", lambda e: scroll_canvas.yview_scroll(3, "units")
        )

        scroll_canvas.configure(yscrollcommand=vsb.set)
        scroll_canvas.grid(row=0, column=0, sticky=tk.NSEW)
        vsb.grid(row=0, column=1, sticky=tk.NS)

        def _peripheral_tools_scroll(event):
            d = getattr(event, "delta", 0) or 0
            if d:
                scroll_canvas.yview_scroll(int(-d / 120), "units")

        def _peripheral_tools_scroll_b4(_event):
            scroll_canvas.yview_scroll(-3, "units")

        def _peripheral_tools_scroll_b5(_event):
            scroll_canvas.yview_scroll(3, "units")

        def _bind_tool_changer_scroll(widg):
            for ch in widg.winfo_children():
                ch.bind("<MouseWheel>", _peripheral_tools_scroll)
                ch.bind("<Button-4>", _peripheral_tools_scroll_b4)
                ch.bind("<Button-5>", _peripheral_tools_scroll_b5)
                _bind_tool_changer_scroll(ch)

        # 刀库控制
        tool_control_frame = ttk.LabelFrame(inner, text="刀库控制")
        tool_control_frame.pack(padx=10, pady=10, fill=tk.X)
        _style = ttk.Style(self.parent.root)
        _style.configure("PeripheralTool.TButton", font=FONT_UI_SMALL, padding=(4, 2))
        _tool_btn_kw = {"style": "PeripheralTool.TButton"}

        # 换刀
        ttk.Label(tool_control_frame, text="刀号:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.tool_number_var = tk.StringVar(value="1")
        self.tool_number_entry = ttk.Entry(tool_control_frame, textvariable=self.tool_number_var, width=10)
        self.tool_number_entry.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)

        ttk.Button(tool_control_frame, text="换刀", command=self.change_tool).grid(
            row=0, column=2, padx=5, pady=5, sticky=tk.W
        )

        # 门控与刀库信息、舵机：单独一行 Frame 横向 pack，避免 grid 列宽不足时被挤成两行
        tool_btn_row = ttk.Frame(tool_control_frame)
        tool_btn_row.grid(row=1, column=0, columnspan=3, sticky=tk.EW, pady=(0, 4))
        tool_control_frame.grid_columnconfigure(0, weight=1)
        for txt, cmd in (
            ("开门", lambda: self.send_command("M117")),
            ("关门", lambda: self.send_command("M118")),
            ("获取刀库信息", lambda: self.send_command("$T")),
            ("读取全部刀信息", lambda: self.send_command("$A")),
            ("重置刀库舵机零位", lambda: self.send_command("M123")),
        ):
            ttk.Button(tool_btn_row, text=txt, command=cmd, **_tool_btn_kw).pack(
                side=tk.LEFT, padx=3, pady=4
            )

        door_auto_row = ttk.Frame(tool_control_frame)
        door_auto_row.grid(row=2, column=0, columnspan=3, sticky=tk.W, pady=(6, 2))
        self._door_auto_interval_ms = tk.StringVar(value="1000")
        self._door_auto_repeat_count = tk.StringVar(value="5")
        ttk.Label(door_auto_row, text="开门关门自动测", font=FONT_UI_SMALL).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Label(door_auto_row, text="间隔(ms):", font=FONT_UI_SMALL).pack(side=tk.LEFT, padx=(0, 2))
        ttk.Entry(door_auto_row, textvariable=self._door_auto_interval_ms, width=8).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Label(door_auto_row, text="次数(开+关=1次):", font=FONT_UI_SMALL).pack(side=tk.LEFT, padx=(0, 2))
        ttk.Entry(door_auto_row, textvariable=self._door_auto_repeat_count, width=6).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(
            door_auto_row,
            text="开始",
            command=self._start_door_open_close_auto_test,
            **_tool_btn_kw,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            door_auto_row,
            text="停止",
            command=self._stop_door_open_close_auto_test,
            **_tool_btn_kw,
        ).pack(side=tk.LEFT, padx=4)
        
        # RFID 数据写入
        rfid_frame = ttk.LabelFrame(inner, text="RFID 数据写入")
        rfid_frame.pack(padx=10, pady=(0, 10), fill=tk.X)
        rfid_params = ttk.Frame(rfid_frame)
        rfid_params.pack(fill=tk.X, padx=6, pady=2)
        self._rfid_n = tk.StringVar(value="1")
        self._rfid_t = tk.StringVar(value="1")
        self._rfid_c = tk.StringVar(value="1")
        self._rfid_a = tk.StringVar(value="90")
        self._rfid_bd = tk.StringVar(value="3.175")
        self._rfid_hd = tk.StringVar(value="3.175")
        self._rfid_sd = tk.StringVar(value="3.175")
        self._rfid_p = tk.StringVar(value="0.5")
        self._rfid_bl = tk.StringVar(value="10")
        self._rfid_sl = tk.StringVar(value="20")
        self._rfid_o = tk.StringVar(value="50")
        self._rfid_f = tk.StringVar(value="3")
        self._rfid_u = tk.StringVar(value="6000")
        self._rfid_write_line_var = tk.StringVar()
        # 参数分两行排列（上行 7 项、下行 6 项）
        for spec in (
            (0, 0, "N 刀号", self._rfid_n),
            (0, 1, "T 刀类", self._rfid_t),
            (0, 2, "C 涂层", self._rfid_c),
            (0, 3, "A 角度", self._rfid_a),
            (0, 4, "BD 刀刃直径", self._rfid_bd, 10),
            (0, 5, "HD 刀柄直径", self._rfid_hd, 10),
            (0, 6, "SD 刀肩直径", self._rfid_sd, 10),
            (1, 0, "P 螺距", self._rfid_p, 8),
            (1, 1, "BL 刃长", self._rfid_bl),
            (1, 2, "SL 刀肩长", self._rfid_sl),
            (1, 3, "O 总长", self._rfid_o),
            (1, 4, "F 刃数", self._rfid_f),
            (1, 5, "U 使用时间", self._rfid_u, 10),
        ):
            r, c, lab, var = spec[0], spec[1], spec[2], spec[3]
            w = spec[4] if len(spec) > 4 else 8
            cell = ttk.Frame(rfid_params)
            cell.grid(row=r, column=c, padx=3, pady=2, sticky=tk.NW)
            ttk.Label(cell, text=lab, font=FONT_UI_SMALL).pack(anchor=tk.W)
            ttk.Entry(cell, textvariable=var, width=w).pack(anchor=tk.W)
        self._sync_rfid_write_line_from_fields()
        line_row = ttk.Frame(rfid_frame)
        line_row.pack(fill=tk.X, padx=8, pady=4)
        ttk.Label(line_row, text="当前指令行:", font=FONT_UI_SMALL).pack(anchor=tk.W)
        ttk.Entry(line_row, textvariable=self._rfid_write_line_var, font=FONT_MONO, width=1).pack(
            fill=tk.X, pady=2, ipady=2
        )
        btn_row = ttk.Frame(rfid_frame)
        btn_row.pack(fill=tk.X, padx=8, pady=(0, 6))
        ttk.Button(btn_row, text="从参数生成", command=self._sync_rfid_write_line_from_fields).pack(
            side=tk.LEFT, padx=4, pady=2
        )
        ttk.Button(btn_row, text="RFID数据写入", command=self._send_rfid_data_write).pack(
            side=tk.LEFT, padx=4, pady=2
        )

        rfid_auto_row = ttk.Frame(rfid_frame)
        rfid_auto_row.pack(fill=tk.X, padx=8, pady=(4, 6))
        self._rfid_auto_interval_ms = tk.StringVar(value="1500")
        ttk.Label(rfid_auto_row, text="RFID自动写入", font=FONT_UI_SMALL).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Label(rfid_auto_row, text="(刀号1–5,T=1,其余随机)", font=FONT_UI_SMALL).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Label(rfid_auto_row, text="间隔(ms):", font=FONT_UI_SMALL).pack(side=tk.LEFT, padx=(0, 2))
        ttk.Entry(rfid_auto_row, textvariable=self._rfid_auto_interval_ms, width=8).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(
            rfid_auto_row,
            text="开始",
            command=self._start_rfid_auto_write_test,
            style="PeripheralTool.TButton",
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            rfid_auto_row,
            text="停止",
            command=self._stop_rfid_auto_write_test,
            style="PeripheralTool.TButton",
        ).pack(side=tk.LEFT, padx=4)
        
        # RFID 参数指令
        rfid_cmd_frame = ttk.LabelFrame(inner, text="RFID 参数指令")
        rfid_cmd_frame.pack(padx=10, pady=(0, 8), fill=tk.X)
        r_sa = ttk.Frame(rfid_cmd_frame)
        r_sa.pack(fill=tk.X, padx=8, pady=4)
        ttk.Button(
            r_sa, text="读RFID功率 ($SA)", command=lambda: self.send_command("$SA")
        ).pack(side=tk.LEFT, padx=4, pady=2)
        pgrid = ttk.Frame(rfid_cmd_frame)
        pgrid.pack(fill=tk.X, padx=6, pady=(0, 6))
        self._rfid_p43 = tk.StringVar(value="50")
        self._rfid_p44 = tk.StringVar(value="20")
        self._rfid_p45 = tk.StringVar(value="1.5")
        self._rfid_p46 = tk.StringVar(value="20")
        for r, c, label, var, k in (
            (0, 0, "$43 读取次数", self._rfid_p43, "43"),
            (0, 1, "$44 读取阈值", self._rfid_p44, "44"),
            (1, 0, "$45 左右读取距离", self._rfid_p45, "45"),
            (1, 1, "$46 RFID功率", self._rfid_p46, "46"),
        ):
            cell = ttk.Frame(pgrid)
            cell.grid(row=r, column=c, padx=5, pady=4, sticky=tk.W)
            ttk.Label(cell, text=label, font=FONT_UI_SMALL).grid(row=0, column=0, columnspan=2, sticky=tk.W)
            e = ttk.Entry(cell, textvariable=var, width=10)
            e.grid(row=1, column=0, padx=2, pady=2, sticky=tk.W)
            ttk.Button(
                cell, text="发送", width=6, command=lambda key=k, v=var: self._send_dollar_param(key, v)
            ).grid(row=1, column=1, padx=2, pady=2)
        for _seq, _fn in (
            ("<MouseWheel>", _peripheral_tools_scroll),
            ("<Button-4>", _peripheral_tools_scroll_b4),
            ("<Button-5>", _peripheral_tools_scroll_b5),
        ):
            inner.bind(_seq, _fn)
        _bind_tool_changer_scroll(inner)
    
    def create_spindle_tab(self):
        """创建主轴控制测试标签页"""
        configure_spindle_tab_styles(ttk.Style(self.parent.root))
        _sl, _sb, _sf, _se = "Spindle.TLabel", "Spindle.TButton", "Spindle.TLabelframe", "Spindle.TEntry"
        _slt, _sbt, _sft, _set = (
            "SpindleTop.TLabel",
            "SpindleTop.TButton",
            "SpindleTop.TLabelframe",
            "SpindleTop.TEntry",
        )
        _tp = dict(padx=3, pady=2)

        spindle_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(spindle_tab, text="主轴控制")
        
        # 主轴控制
        spindle_control_frame = ttk.LabelFrame(spindle_tab, text="主轴控制", style=_sft)
        spindle_control_frame.pack(padx=8, pady=(6, 3), fill=tk.X)

        spindle_top = ttk.Frame(spindle_control_frame)
        spindle_top.pack(fill=tk.X, padx=3, pady=2)

        spindle_left = ttk.Frame(spindle_top)
        spindle_left.pack(side=tk.LEFT, anchor=tk.NW)

        tool_holder_block = ttk.Frame(spindle_top)
        tool_holder_block.pack(side=tk.RIGHT, anchor=tk.NE, padx=(12, 0))
        ttk.Label(tool_holder_block, text="刀柄:", style=_slt).pack(anchor=tk.W)
        tool_holder_btns = ttk.Frame(tool_holder_block)
        tool_holder_btns.pack(anchor=tk.E, pady=(2, 0))

        queue_tool = ttk.Frame(tool_holder_btns)
        queue_tool.pack(side=tk.LEFT)
        ttk.Label(queue_tool, text="队列 (0x01)", style=_slt).pack(anchor=tk.W)
        q_tool_btns = ttk.Frame(queue_tool)
        q_tool_btns.pack(anchor=tk.W, pady=(2, 0))
        ttk.Button(
            q_tool_btns,
            text="紧刀 (M233)",
            command=lambda: self.send_command("M233"),
            style=_sbt,
        ).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(
            q_tool_btns,
            text="松刀 (M234)",
            command=lambda: self.send_command("M234"),
            style=_sbt,
        ).pack(side=tk.LEFT)

        rt_tool = ttk.Frame(tool_holder_btns)
        rt_tool.pack(side=tk.LEFT, padx=(24, 0))
        ttk.Label(rt_tool, text="实时 (0x04，单字节)", style=_slt).pack(anchor=tk.W)
        r_tool_btns = ttk.Frame(rt_tool)
        r_tool_btns.pack(anchor=tk.W, pady=(2, 0))
        ttk.Button(
            r_tool_btns,
            text="紧刀",
            command=lambda: self.send_command(bytes([0xD8])),
            style=_sbt,
        ).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(
            r_tool_btns,
            text="松刀",
            command=lambda: self.send_command(bytes([0xD9])),
            style=_sbt,
        ).pack(side=tk.LEFT)
        
        # 主轴旋转
        ttk.Label(spindle_left, text="转速:", style=_slt).grid(row=0, column=0, **_tp, sticky=tk.W)
        self.spindle_speed_var = tk.StringVar(value="1000")
        self.spindle_speed_entry = ttk.Entry(
            spindle_left, textvariable=self.spindle_speed_var, width=10, style=_set
        )
        self.spindle_speed_entry.grid(row=0, column=1, **_tp, sticky=tk.W)
        
        ttk.Button(spindle_left, text="正转", command=self.spindle_forward, style=_sbt).grid(
            row=0, column=2, **_tp, sticky=tk.W
        )
        ttk.Button(
            spindle_left,
            text="停止",
            command=lambda: self.send_command("M05"),
            style=_sbt,
        ).grid(row=0, column=3, **_tp, sticky=tk.W)
        
        # 主轴风扇：M108.000~M108.100，小数点后为转速百分比（与排渣螺杆小数规则相同）
        ttk.Label(spindle_left, text="风扇:", style=_slt).grid(row=1, column=0, **_tp, sticky=tk.W)
        ttk.Label(spindle_left, text="转速(%)", style=_slt).grid(
            row=1, column=1, padx=(2, 3), pady=2, sticky=tk.E
        )
        self._spindle_fan_pct = tk.StringVar(value="100")
        ttk.Entry(spindle_left, textvariable=self._spindle_fan_pct, width=6, style=_set).grid(
            row=1, column=2, padx=3, pady=2, sticky=tk.W
        )
        ttk.Button(
            spindle_left,
            text="主轴风扇开",
            command=lambda: self._chip_screw_speed_open(108, self._spindle_fan_pct),
            style=_sbt,
        ).grid(row=1, column=3, **_tp, sticky=tk.W)
        ttk.Button(
            spindle_left,
            text="风扇关",
            command=lambda: self.send_command("M110"),
            style=_sbt,
        ).grid(row=1, column=4, **_tp, sticky=tk.W)

        # 探针（原独立「探针测试」页，已并入本页）
        probe_control_frame = ttk.LabelFrame(spindle_tab, text="探针控制", style=_sft)
        probe_control_frame.pack(padx=8, pady=(2, 3), fill=tk.X)
        ttk.Button(
            probe_control_frame, text="探针上移", command=lambda: self.send_command("M121"), style=_sbt
        ).pack(side=tk.LEFT, padx=3, pady=2)
        ttk.Button(
            probe_control_frame, text="探针下移", command=lambda: self.send_command("M122"), style=_sbt
        ).pack(side=tk.LEFT, padx=3, pady=2)
        ttk.Button(
            probe_control_frame, text="对刀", command=lambda: self.send_command("M124"), style=_sbt
        ).pack(side=tk.LEFT, padx=3, pady=2)

        probe_use_frame = ttk.LabelFrame(spindle_tab, text="探针使用", style=_sft)
        probe_use_frame.pack(padx=8, pady=(2, 4), fill=tk.X)
        ttk.Label(probe_use_frame, text="探测距离:", style=_slt).grid(row=0, column=0, **_tp, sticky=tk.W)
        self.probe_distance_var = tk.StringVar(value="50")
        self.probe_distance_entry = ttk.Entry(
            probe_use_frame, textvariable=self.probe_distance_var, width=10, style=_set
        )
        self.probe_distance_entry.grid(row=0, column=1, **_tp, sticky=tk.W)
        ttk.Label(probe_use_frame, text="进给速度:", style=_slt).grid(row=0, column=2, **_tp, sticky=tk.W)
        self.probe_feed_var = tk.StringVar(value="100")
        self.probe_feed_entry = ttk.Entry(
            probe_use_frame, textvariable=self.probe_feed_var, width=10, style=_set
        )
        self.probe_feed_entry.grid(row=0, column=3, **_tp, sticky=tk.W)
        ttk.Button(
            probe_use_frame, text="开始探测", command=self.start_probe, style=_sbt
        ).grid(row=0, column=4, **_tp, sticky=tk.W)

        # 倍率协议：进给 M200–M215（0xC0–0xCF）、主轴转速倍率 M225–M232（0xD0–0xD7）
        override_frame = ttk.LabelFrame(spindle_tab, text="倍率协议", style=_sf)
        override_frame.pack(padx=8, pady=(2, 8), fill=tk.X)
        override_frame.grid_columnconfigure(1, weight=1)

        ttk.Label(override_frame, text="进给倍率 (M200–M215 / 0xC0–0xCF):", style=_sl).grid(
            row=0, column=0, columnspan=2, padx=5, pady=(4, 2), sticky=tk.W
        )
        ttk.Label(override_frame, text="队列 (0x01)", style=_slt).grid(
            row=1, column=0, padx=5, pady=(0, 2), sticky=tk.W
        )
        ttk.Label(override_frame, text="实时 (0x04，单字节)", style=_slt).grid(
            row=1, column=1, padx=(16, 5), pady=(0, 2), sticky=tk.W
        )
        feed_grid = ttk.Frame(override_frame)
        feed_grid.grid(row=2, column=0, sticky=tk.NW, padx=5, pady=(0, 4))
        for i, pct in enumerate(range(0, 151, 10)):
            mc = 200 + pct // 10
            r, c = divmod(i, 8)
            ttk.Button(
                feed_grid,
                text=f"{pct}%",
                width=5,
                command=lambda m=mc: self.send_command(f"M{m}"),
                style=_sb,
            ).grid(row=r, column=c, padx=2, pady=2)

        feed_rt_grid = ttk.Frame(override_frame)
        feed_rt_grid.grid(row=2, column=1, sticky=tk.NW, padx=(16, 5), pady=(0, 6))
        for i, pct in enumerate(range(0, 151, 10)):
            hx = 0xC0 + pct // 10
            r, c = divmod(i, 8)
            ttk.Button(
                feed_rt_grid,
                text=f"{pct}%",
                width=5,
                command=lambda b=hx: self.send_command(bytes([b])),
                style=_sb,
            ).grid(row=r, column=c, padx=2, pady=2)

        ttk.Label(
            override_frame,
            text="增量移动 (G91 G1，切削进给，受进给倍率影响；非 $J 点动):",
            style=_sl,
        ).grid(row=3, column=0, columnspan=2, padx=5, pady=(6, 2), sticky=tk.W)
        g1_block = ttk.Frame(override_frame)
        g1_block.grid(row=4, column=0, columnspan=2, sticky=tk.W, padx=5, pady=(0, 6))
        self._feed_ov_step_var = tk.StringVar(value="5")
        self._feed_ov_f_var = tk.StringVar(value="2000")
        g1_params = ttk.Frame(g1_block)
        g1_params.pack(anchor=tk.W)
        ttk.Label(g1_params, text="步距(mm):", style=_sl).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Entry(g1_params, textvariable=self._feed_ov_step_var, width=8, style=_se).pack(
            side=tk.LEFT, padx=(0, 12)
        )
        ttk.Label(g1_params, text="F(mm/min):", style=_sl).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Entry(g1_params, textvariable=self._feed_ov_f_var, width=10, style=_se).pack(
            side=tk.LEFT
        )

        g1_btn_frame = ttk.Frame(g1_block)
        g1_btn_frame.pack(anchor=tk.W, pady=(6, 0))
        _bw = 5

        def _ov_g1(axis: str, sign: int):
            return lambda: self._send_feed_override_g1(axis, sign)

        ttk.Button(g1_btn_frame, text="Y+", width=_bw, command=_ov_g1("Y", 1), style=_sb).grid(
            row=0, column=1, padx=2, pady=2
        )
        ttk.Button(g1_btn_frame, text="Z+", width=_bw, command=_ov_g1("Z", 1), style=_sb).grid(
            row=0, column=2, padx=2, pady=2
        )
        ttk.Button(g1_btn_frame, text="A+", width=_bw, command=_ov_g1("A", 1), style=_sb).grid(
            row=0, column=3, padx=2, pady=2
        )
        ttk.Button(g1_btn_frame, text="X-", width=_bw, command=_ov_g1("X", -1), style=_sb).grid(
            row=1, column=0, padx=2, pady=2
        )
        ttk.Button(g1_btn_frame, text="X+", width=_bw, command=_ov_g1("X", 1), style=_sb).grid(
            row=1, column=2, padx=2, pady=2
        )
        ttk.Button(g1_btn_frame, text="Y-", width=_bw, command=_ov_g1("Y", -1), style=_sb).grid(
            row=2, column=1, padx=2, pady=2
        )
        ttk.Button(g1_btn_frame, text="Z-", width=_bw, command=_ov_g1("Z", -1), style=_sb).grid(
            row=2, column=2, padx=2, pady=2
        )
        ttk.Button(g1_btn_frame, text="A-", width=_bw, command=_ov_g1("A", -1), style=_sb).grid(
            row=2, column=3, padx=2, pady=2
        )

        ttk.Label(override_frame, text="主轴转速倍率 (M225–M232 / 0xD0–0xD7):", style=_sl).grid(
            row=5, column=0, columnspan=2, padx=5, pady=(4, 2), sticky=tk.W
        )
        ttk.Label(override_frame, text="队列 (0x01)", style=_slt).grid(
            row=6, column=0, padx=5, pady=(0, 2), sticky=tk.W
        )
        ttk.Label(override_frame, text="实时 (0x04，单字节)", style=_slt).grid(
            row=6, column=1, padx=(16, 5), pady=(0, 2), sticky=tk.W
        )
        spin_btns = ttk.Frame(override_frame)
        spin_btns.grid(row=7, column=0, sticky=tk.NW, padx=5, pady=(0, 4))
        for pct in range(50, 121, 10):
            mc = 225 + (pct - 50) // 10
            ttk.Button(
                spin_btns,
                text=f"{pct}%",
                width=6,
                command=lambda m=mc: self.send_command(f"M{m}"),
                style=_sb,
            ).pack(side=tk.LEFT, padx=2)

        spin_rt_btns = ttk.Frame(override_frame)
        spin_rt_btns.grid(row=7, column=1, sticky=tk.NW, padx=(16, 5), pady=(0, 4))
        for pct in range(50, 121, 10):
            hx = 0xD0 + (pct - 50) // 10
            ttk.Button(
                spin_rt_btns,
                text=f"{pct}%",
                width=6,
                command=lambda b=hx: self.send_command(bytes([b])),
                style=_sb,
            ).pack(side=tk.LEFT, padx=2)

    def create_auxiliary_tab(self):
        """创建辅助设备测试标签页"""
        auxiliary_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(auxiliary_tab, text="辅助设备")
        
        # 喷淋控制
        spray_frame = ttk.LabelFrame(auxiliary_tab, text="喷淋控制")
        spray_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(spray_frame, text="左喷淋开", command=lambda: self.send_command("M7")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(spray_frame, text="右喷淋开", command=lambda: self.send_command("M8")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(spray_frame, text="喷淋关", command=lambda: self.send_command("M9")).pack(side=tk.LEFT, padx=5, pady=5)
        
        # 吹渣控制
        air_frame = ttk.LabelFrame(auxiliary_tab, text="吹渣控制")
        air_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(air_frame, text="前吹渣开", command=lambda: self.send_command("M104")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(air_frame, text="中吹渣开", command=lambda: self.send_command("M105")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(air_frame, text="后吹渣开", command=lambda: self.send_command("M106")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(air_frame, text="吹渣关", command=lambda: self.send_command("M107")).pack(side=tk.LEFT, padx=5, pady=5)
        
        # 其他辅助设备
        other_frame = ttk.LabelFrame(auxiliary_tab, text="其他设备")
        other_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(other_frame, text="空气净化风扇开", command=lambda: self.send_command("M102")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_frame, text="空气净化风扇关", command=lambda: self.send_command("M103")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_frame, text="真空吸盘开", command=lambda: self.send_command("M125")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_frame, text="真空吸盘关", command=lambda: self.send_command("M126")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_frame, text="照明灯开", command=lambda: self.send_command("M138")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_frame, text="照明灯关", command=lambda: self.send_command("M139")).pack(side=tk.LEFT, padx=5, pady=5)

    def create_vise_tab(self) -> None:
        """虎钳：队列 M241/M242/M243；实时载荷 0xE4/0xE5/0xE6（走实时消息 0x04，不进长队列）。"""
        tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(tab, text="虎钳")
        _style = ttk.Style(self.parent.root)
        _style.configure("PeripheralTool.TButton", font=FONT_UI_SMALL, padding=(4, 2))
        sty = {"style": "PeripheralTool.TButton"}

        ttk.Label(
            tab,
            text="左侧队列为 M 字（0x01）；右侧实时为单字节（0x04），使用「实时消息序号」。",
            font=FONT_UI_SMALL,
            wraplength=520,
        ).pack(anchor=tk.W, padx=12, pady=(10, 4))

        cmd_row = ttk.Frame(tab)
        cmd_row.pack(padx=10, pady=8, fill=tk.X)

        queue_frame = ttk.LabelFrame(cmd_row, text="队列指令（消息 ID 0x01）")
        queue_frame.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8))
        q_row = ttk.Frame(queue_frame)
        q_row.pack(fill=tk.X, padx=8, pady=8)
        ttk.Button(
            q_row,
            text="虎钳松开 (M241)",
            command=lambda: self.send_command("M241"),
            **sty,
        ).pack(side=tk.LEFT, padx=5, pady=4)
        ttk.Button(
            q_row,
            text="虎钳加紧 (M242)",
            command=lambda: self.send_command("M242"),
            **sty,
        ).pack(side=tk.LEFT, padx=5, pady=4)
        ttk.Button(
            q_row,
            text="虎钳停止 (M243)",
            command=lambda: self.send_command("M243"),
            **sty,
        ).pack(side=tk.LEFT, padx=5, pady=4)

        rt_frame = ttk.LabelFrame(cmd_row, text="实时指令（消息 ID 0x04，载荷单字节）")
        rt_frame.pack(side=tk.LEFT, fill=tk.Y)
        r_row = ttk.Frame(rt_frame)
        r_row.pack(fill=tk.X, padx=8, pady=8)
        ttk.Button(
            r_row,
            text="虎钳松开",
            command=lambda: self.send_command(bytes([0xE4])),
            **sty,
        ).pack(side=tk.LEFT, padx=5, pady=4)
        ttk.Button(
            r_row,
            text="虎钳加紧",
            command=lambda: self.send_command(bytes([0xE5])),
            **sty,
        ).pack(side=tk.LEFT, padx=5, pady=4)
        ttk.Button(
            r_row,
            text="虎钳停止",
            command=lambda: self.send_command(bytes([0xE6])),
            **sty,
        ).pack(side=tk.LEFT, padx=5, pady=4)
    
    def create_motion_tab(self):
        """创建运动控制测试标签页"""
        motion_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(motion_tab, text="运动控制")
        
        # 点动控制
        jog_frame = ttk.LabelFrame(motion_tab, text="点动控制")
        jog_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Label(jog_frame, text="X轴:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.jog_x_var = tk.StringVar(value="0")
        self.jog_x_entry = ttk.Entry(jog_frame, textvariable=self.jog_x_var, width=10)
        self.jog_x_entry.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(jog_frame, text="Y轴:").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.jog_y_var = tk.StringVar(value="0")
        self.jog_y_entry = ttk.Entry(jog_frame, textvariable=self.jog_y_var, width=10)
        self.jog_y_entry.grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(jog_frame, text="Z轴:").grid(row=0, column=4, padx=5, pady=5, sticky=tk.W)
        self.jog_z_var = tk.StringVar(value="0")
        self.jog_z_entry = ttk.Entry(jog_frame, textvariable=self.jog_z_var, width=10)
        self.jog_z_entry.grid(row=0, column=5, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(jog_frame, text="A轴(角度):").grid(row=0, column=6, padx=5, pady=5, sticky=tk.W)
        self.jog_a_var = tk.StringVar(value="0")
        self.jog_a_entry = ttk.Entry(jog_frame, textvariable=self.jog_a_var, width=10)
        self.jog_a_entry.grid(row=0, column=7, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(jog_frame, text="速度:").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        self.motion_jog_speed_var = tk.StringVar(value="3000")
        self.motion_jog_speed_entry = ttk.Entry(jog_frame, textvariable=self.motion_jog_speed_var, width=10)
        self.motion_jog_speed_entry.grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Button(jog_frame, text="点动", command=self.jog_move).grid(row=1, column=2, padx=5, pady=5, sticky=tk.W)
        ttk.Button(jog_frame, text="点动停止", command=self.jog_stop).grid(row=1, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 其他运动控制
        other_motion_frame = ttk.LabelFrame(motion_tab, text="其他运动控制")
        other_motion_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(other_motion_frame, text="回零", command=lambda: self.send_command("$H")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_motion_frame, text="设置零点", command=lambda: self.send_command("G92 X0 Y0 Z0")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_motion_frame, text="设置X零点", command=lambda: self.send_command("G10 L20 P1 X0")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_motion_frame, text="设置Y零点", command=lambda: self.send_command("G10 L20 P1 Y0")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_motion_frame, text="设置Z零点", command=lambda: self.send_command("G10 L20 P1 Z0")).pack(side=tk.LEFT, padx=5, pady=5)
    
    def create_tool_setting_tab(self) -> None:
        """对刀测试：$200–$202 基本参数；$210–$227 刀库竖着；$228–$245 刀库横着（单行发送 $N=value）。"""
        tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(tab, text="对刀测试")
        tab.grid_rowconfigure(0, weight=1)
        tab.grid_columnconfigure(0, weight=1)

        scroll_canvas = tk.Canvas(tab, highlightthickness=0, borderwidth=0)
        vsb = ttk.Scrollbar(tab, orient=tk.VERTICAL, command=scroll_canvas.yview)
        inner = ttk.Frame(scroll_canvas)
        inner_id = scroll_canvas.create_window((0, 0), window=inner, anchor=tk.NW)

        def _on_inner_configure(_event=None):
            scroll_canvas.configure(scrollregion=scroll_canvas.bbox("all"))

        inner.bind("<Configure>", _on_inner_configure)

        def _on_canvas_configure(event):
            w = max(event.width, 1)
            scroll_canvas.itemconfigure(inner_id, width=w)

        scroll_canvas.bind("<Configure>", _on_canvas_configure)

        def _wheel(event):
            d = getattr(event, "delta", 0) or 0
            if d:
                scroll_canvas.yview_scroll(int(-d / 120), "units")

        scroll_canvas.bind("<MouseWheel>", _wheel)
        scroll_canvas.bind("<Button-4>", lambda e: scroll_canvas.yview_scroll(-3, "units"))
        scroll_canvas.bind("<Button-5>", lambda e: scroll_canvas.yview_scroll(3, "units"))
        scroll_canvas.configure(yscrollcommand=vsb.set)
        scroll_canvas.grid(row=0, column=0, sticky=tk.NSEW)
        vsb.grid(row=0, column=1, sticky=tk.NS)

        _style = ttk.Style(self.parent.root)
        _style.configure("PeripheralTool.TButton", font=FONT_UI_SMALL, padding=(4, 2))
        btn_kw: dict = {"style": "PeripheralTool.TButton"}

        def _bind_toolset_scroll(widg):
            for ch in widg.winfo_children():
                ch.bind("<MouseWheel>", _wheel)
                ch.bind("<Button-4>", lambda e: scroll_canvas.yview_scroll(-3, "units"))
                ch.bind("<Button-5>", lambda e: scroll_canvas.yview_scroll(3, "units"))
                _bind_toolset_scroll(ch)

        top_bar = ttk.Frame(inner)
        top_bar.pack(fill=tk.X, padx=10, pady=(4, 6))
        ttk.Button(
            top_bar,
            text="从设备读取 ($T)",
            command=self._request_tool_setting_from_device,
            **btn_kw,
        ).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Label(
            top_bar,
            text="下方数值应与固件 $T 回显一致；其它页发送 $T 时，若当前子页为「对刀测试」也会同步更新。",
            font=FONT_UI_SMALL,
        ).pack(side=tk.LEFT, padx=(0, 0))

        def _add_section(title: str, rows: list[tuple[int, str, str]]) -> None:
            lf = ttk.LabelFrame(inner, text=title)
            lf.pack(padx=10, pady=10, fill=tk.X)
            head = ttk.Frame(lf)
            head.pack(fill=tk.X, padx=4, pady=(4, 2))
            ttk.Label(head, text="参数", width=9, font=FONT_UI_SMALL).pack(side=tk.LEFT, padx=2)
            ttk.Label(head, text="说明", font=FONT_UI_SMALL).pack(side=tk.LEFT, padx=4, expand=True, fill=tk.X)
            ttk.Label(head, text="数值", font=FONT_UI_SMALL).pack(side=tk.LEFT, padx=4)
            ttk.Label(head, text="", width=7).pack(side=tk.LEFT)
            for param, label, default in rows:
                rowf = ttk.Frame(lf)
                rowf.pack(fill=tk.X, padx=4, pady=1)
                var = tk.StringVar(value=default)
                self._tool_setting_vars[param] = var
                ttk.Label(rowf, text=f"${param}", width=9, font=FONT_MONO).pack(side=tk.LEFT, padx=2)
                ttk.Label(rowf, text=label, font=FONT_UI_SMALL).pack(
                    side=tk.LEFT, padx=4, expand=True, fill=tk.X
                )
                ttk.Entry(rowf, textvariable=var, width=12).pack(side=tk.LEFT, padx=4)
                ttk.Button(
                    rowf,
                    text="发送",
                    command=lambda p=param: self._send_dollar_param(str(p), self._tool_setting_vars[p]),
                    **btn_kw,
                ).pack(side=tk.LEFT, padx=4)

            def _send_group() -> None:
                for p, _, _ in rows:
                    self._send_dollar_param(str(p), self._tool_setting_vars[p])

            ttk.Button(lf, text="发送本组全部", command=_send_group, **btn_kw).pack(
                anchor=tk.W, padx=8, pady=(6, 8)
            )

        _add_section(
            "基本参数 ($200–$202)",
            [
                (200, "当前刀号", "0"),
                (201, "刀长", "0"),
                (202, "对刀时Z值", "0"),
            ],
        )
        _add_section("刀库竖着 ($210–$227)", _tool_setting_magazine_rows(210, "竖着"))
        _add_section("刀库横着 ($228–$245)", _tool_setting_magazine_rows(228, "横着"))

        tip = ttk.Label(
            inner,
            text=(
                "数据来源：发送 $T 后固件回显的 $200–$202、$210–$245 等行（与「刀库测试」获取刀库信息相同指令）。"
                "单条修改后点「发送」写回；整组可点「发送本组全部」。"
            ),
            font=FONT_UI_SMALL,
            wraplength=560,
            justify=tk.LEFT,
        )
        tip.pack(anchor=tk.W, padx=12, pady=(0, 12))
        _bind_toolset_scroll(inner)

    def _request_tool_setting_from_device(self) -> None:
        """发送 ``$T``；回包经主窗口转发后在本页填入 ``$N=value``。"""
        self.send_command("$T")

    def schedule_tool_setting_from_t_response(self, rx: bytes) -> None:
        """串口线程可调用：从原始回包解析 ``$N=value``，仅当当前子页为「对刀测试」时更新输入框。"""
        if not rx:
            return
        mapping = parse_dollar_param_lines_from_controller_rx(rx)

        def apply():
            try:
                sel = self.peripheral_notebook.select()
                tab = self.peripheral_notebook.tab(sel, "text")
            except tk.TclError:
                return
            if tab != "对刀测试":
                return
            n = 0
            for param, val in mapping.items():
                var = self._tool_setting_vars.get(param)
                if var is None:
                    continue
                var.set(val)
                n += 1
            if n:
                self.log(f"对刀测试: 已从 $T 回显更新 {n} 个参数字段", "INFO")

        try:
            self.parent.root.after(0, apply)
        except tk.TclError:
            pass

    def create_subcontroller_tab(self):
        """副控制器 · 排渣：螺杆启停（M128–M133 / 0xBB–0xA0）、方向（M235–M240 / 0xDC–0xE3）"""
        tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(tab, text="副控制器")
        _style = ttk.Style(self.parent.root)
        _style.configure("PeripheralTool.TButton", font=FONT_UI_SMALL, padding=(4, 2))
        sty = {"style": "PeripheralTool.TButton"}

        run_frame = ttk.LabelFrame(tab, text="排渣 · 螺杆启停（M128–M133 / 0xBB–0xA0）")
        run_frame.pack(padx=10, pady=10, fill=tk.X)
        run_frame.grid_columnconfigure(1, weight=1)
        ttk.Label(
            run_frame,
            text="队列：M128/M130/M132.xxx 小数点后 000~100 为转速%；实时：单字节 0x04，默认 100% 开。",
            font=FONT_UI_SMALL,
        ).grid(row=0, column=0, columnspan=2, padx=6, pady=(4, 6), sticky=tk.W)
        ttk.Label(run_frame, text="队列 (0x01)", font=FONT_UI_SMALL).grid(
            row=1, column=0, padx=6, pady=(0, 2), sticky=tk.W
        )
        ttk.Label(run_frame, text="实时 (0x04，单字节)", font=FONT_UI_SMALL).grid(
            row=1, column=1, padx=(20, 6), pady=(0, 2), sticky=tk.W
        )

        self._chip_front_pct = tk.StringVar(value="100")
        self._chip_left_pct = tk.StringVar(value="100")
        self._chip_right_pct = tk.StringVar(value="100")

        screws = (
            ("前螺杆", 128, 129, self._chip_front_pct, 0xBB, 0xBC),
            ("左螺杆", 130, 131, self._chip_left_pct, 0xBD, 0xBE),
            ("右螺杆", 132, 133, self._chip_right_pct, 0xBF, 0xA0),
        )
        for i, (name, m_on, m_off, pct_var, hx_on, hx_off) in enumerate(screws, start=2):
            q_row = ttk.Frame(run_frame)
            q_row.grid(row=i, column=0, padx=6, pady=4, sticky=tk.W)
            ttk.Label(q_row, text=f"{name}：").pack(side=tk.LEFT, padx=(0, 4))
            ttk.Label(q_row, text="转速(%)", font=FONT_UI_SMALL).pack(side=tk.LEFT, padx=(0, 2))
            ttk.Entry(q_row, textvariable=pct_var, width=6).pack(side=tk.LEFT, padx=(0, 6))
            ttk.Button(
                q_row,
                text="开",
                command=lambda mo=m_on, pv=pct_var: self._chip_screw_speed_open(mo, pv),
                **sty,
            ).pack(side=tk.LEFT, padx=2)
            ttk.Button(
                q_row,
                text="关",
                command=lambda c=m_off: self.send_command(f"M{c}"),
                **sty,
            ).pack(side=tk.LEFT, padx=2)

            rt_row = ttk.Frame(run_frame)
            rt_row.grid(row=i, column=1, padx=(20, 6), pady=4, sticky=tk.W)
            ttk.Button(
                rt_row,
                text=f"{name}开(100%)",
                command=lambda b=hx_on: self.send_command(bytes([b])),
                **sty,
            ).pack(side=tk.LEFT, padx=2)
            ttk.Button(
                rt_row,
                text=f"{name}关",
                command=lambda b=hx_off: self.send_command(bytes([b])),
                **sty,
            ).pack(side=tk.LEFT, padx=2)

        dir_frame = ttk.LabelFrame(tab, text="排渣 · 螺杆方向（M235–M240 / 0xDC–0xE3）")
        dir_frame.pack(padx=10, pady=(0, 10), fill=tk.X)
        dirs = (
            ("前螺杆正转", "M235", 0xDC),
            ("前螺杆反转", "M236", 0xDD),
            ("左螺杆正转", "M237", 0xDE),
            ("左螺杆反转", "M238", 0xDF),
            ("右螺杆正转", "M239", 0xE0),
            ("右螺杆反转", "M240", 0xE3),
        )
        dir_row = ttk.Frame(dir_frame)
        dir_row.pack(padx=6, pady=8, fill=tk.X)

        q_dir = ttk.LabelFrame(dir_row, text="队列 (0x01)")
        q_dir.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 12))
        rt_dir = ttk.LabelFrame(dir_row, text="实时 (0x04，单字节)")
        rt_dir.pack(side=tk.LEFT, fill=tk.Y)

        for i, (txt, m_cmd, hx) in enumerate(dirs):
            r, c = divmod(i, 3)
            ttk.Button(q_dir, text=txt, command=lambda c=m_cmd: self.send_command(c), **sty).grid(
                row=r, column=c, padx=3, pady=4, sticky=tk.W
            )
            ttk.Button(rt_dir, text=txt, command=lambda b=hx: self.send_command(bytes([b])), **sty).grid(
                row=r, column=c, padx=3, pady=4, sticky=tk.W
            )

    def _chip_screw_speed_open(self, base_m: int, pct_var: tk.StringVar) -> None:
        """发送 M<base>.xxx：xxx 为 000~100，表示 0%~100%（排渣螺杆启停、主轴风扇 M108 等）。"""
        try:
            p = float((pct_var.get() or "").strip())
        except ValueError:
            p = 100.0
        p = max(0.0, min(100.0, p))
        milli = int(round(p / 100.0 * 100))
        self.send_command(f"M{base_m}.{milli:03d}")

    def _build_rfid_write_line(self) -> str:
        """组 RFID 数据写入行：$|N|…|T|…| 与协议表一致。"""
        g = lambda v, d: (v or "").strip() or d
        n = g(self._rfid_n.get(), "1")
        t = g(self._rfid_t.get(), "1")
        c = g(self._rfid_c.get(), "1")
        a = g(self._rfid_a.get(), "90")
        bd = g(self._rfid_bd.get(), "3.175")
        hd = g(self._rfid_hd.get(), "3.175")
        sd = g(self._rfid_sd.get(), "3.175")
        p = g(self._rfid_p.get(), "0.5")
        bl = g(self._rfid_bl.get(), "10")
        sl = g(self._rfid_sl.get(), "20")
        o = g(self._rfid_o.get(), "50")
        f = g(self._rfid_f.get(), "3")
        u = g(self._rfid_u.get(), "6000")
        return f"$|N{n}|T{t}|C{c}|A{a}|BD{bd}|HD{hd}|SD{sd}|P{p}|BL{bl}|SL{sl}|O{o}|F{f}|U{u}|"
    
    def _sync_rfid_write_line_from_fields(self) -> None:
        self._rfid_write_line_var.set(self._build_rfid_write_line())
    
    def _send_rfid_data_write(self) -> None:
        self._sync_rfid_write_line_from_fields()
        self.send_command(self._rfid_write_line_var.get().strip())

    def _peripheral_result_ui_context(self):
        """外设测试右侧「测试结果」控件上下文（供后台 RFID 自动写入等固定写入）。"""
        rt = self.result_text
        return (rt, False) if rt is not None else None

    def _stop_rfid_auto_write_test(self) -> None:
        self._rfid_auto_stop.set()
        self.log("RFID自动写入: 已请求停止", "INFO")

    def _random_rfid_write_line(self, n: int) -> str:
        """生成刀号 n、刀类 1、其余字段随机的 RFID 写入行（与 _build_rfid_write_line 格式一致）。"""
        t = 1
        c = str(random.randint(1, 3))
        a = str(random.randint(45, 135))
        bd = f"{random.uniform(2.0, 8.0):.3f}"
        hd = f"{random.uniform(2.0, 8.0):.3f}"
        sd = f"{random.uniform(2.0, 8.0):.3f}"
        p = f"{random.uniform(0.2, 2.0):.1f}"
        bl = str(random.randint(6, 45))
        sl = str(random.randint(8, 55))
        o = str(random.randint(30, 100))
        f = str(random.randint(2, 8))
        u = str(random.randint(0, 9999))
        return (
            f"$|N{n}|T{t}|C{c}|A{a}|BD{bd}|HD{hd}|SD{sd}|"
            f"P{p}|BL{bl}|SL{sl}|O{o}|F{f}|U{u}|"
        )

    def _start_rfid_auto_write_test(self) -> None:
        """依次对刀号 1–5 发送随机参数 RFID 写入（T 固定为 1）。"""
        if self._rfid_auto_thread is not None and self._rfid_auto_thread.is_alive():
            self.log("RFID自动写入已在运行中", "WARNING")
            return
        try:
            interval_ms = int(float((self._rfid_auto_interval_ms.get() or "1500").strip()))
        except ValueError:
            interval_ms = 1500
        interval_ms = max(100, min(interval_ms, 600_000))
        interval_sec = interval_ms / 1000.0

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            self.parent.insert_test_result_block(
                ui_ctx[0],
                "=== RFID 自动写入（刀号 1–5，T=1，其余随机）===\n\n",
            )

        self._rfid_auto_stop.clear()

        def worker() -> None:
            try:
                for n in range(1, 6):
                    if self._rfid_auto_stop.is_set():
                        self.log(f"RFID自动写入: 在刀号 {n} 前已停止", "INFO")
                        break
                    cmd = self._random_rfid_write_line(n)
                    self.log(f"RFID自动写入: 刀号 {n}/5 → {cmd}", "INFO")

                    def _show_line(c: str = cmd) -> None:
                        try:
                            self._rfid_write_line_var.set(c)
                            self._rfid_n.set(str(n))
                            self._rfid_t.set("1")
                        except tk.TclError:
                            pass

                    try:
                        self.parent.root.after(0, _show_line)
                    except Exception:
                        pass

                    self.send_command(
                        cmd,
                        ui_context=ui_ctx,
                        clear_result=False,
                    )
                    if n < 5 and self._rfid_auto_stop.wait(interval_sec):
                        break
                else:
                    self.log("RFID自动写入: 刀号 1–5 已全部发送", "INFO")
            except Exception as e:
                self.log(f"RFID自动写入异常: {e}", "ERROR")
            finally:
                self._rfid_auto_stop.set()

        self._rfid_auto_thread = threading.Thread(
            target=worker, daemon=True, name="RfidAutoWriteTest"
        )
        self._rfid_auto_thread.start()
        self.log(
            f"RFID自动写入: 已启动（间隔 {interval_ms} ms，刀号 1–5，T=1，其余随机）",
            "INFO",
        )
    
    def _send_dollar_param(self, key: str, var: tk.StringVar) -> None:
        """发送 $key=value 形式的 RFID/刀库参数字符串（如 $43=50）。"""
        v = (var.get() or "").strip()
        if not v:
            return
        self.send_command(f"${key}={v}")
    
    def change_tool(self):
        """换刀"""
        tool_number = self.tool_number_var.get()
        if tool_number:
            self.send_command(f"T{tool_number}")

    def _stop_door_open_close_auto_test(self) -> None:
        """停止开门关门自动测试（后台线程内会尽快退出）。"""
        self._door_auto_stop.set()
        self.log("刀库门自动测试: 已请求停止", "INFO")

    def _start_door_open_close_auto_test(self) -> None:
        """按间隔与次数循环发送 M117 开门、M118 关门（每轮先开后关）。"""
        if self._door_auto_thread is not None and self._door_auto_thread.is_alive():
            self.log("刀库门自动测试已在运行中", "WARNING")
            return
        try:
            interval_ms = int(float((self._door_auto_interval_ms.get() or "1000").strip()))
        except ValueError:
            interval_ms = 1000
        interval_ms = max(50, min(interval_ms, 600_000))
        try:
            n = int(float((self._door_auto_repeat_count.get() or "1").strip()))
        except ValueError:
            n = 1
        n = max(1, min(n, 10_000))
        interval_sec = interval_ms / 1000.0

        self._door_auto_stop.clear()

        def worker() -> None:
            try:
                for i in range(n):
                    if self._door_auto_stop.is_set():
                        self.log(f"刀库门自动测试: 在第 {i + 1}/{n} 轮前已停止", "INFO")
                        break
                    self.log(f"刀库门自动测试: 第 {i + 1}/{n} 轮 — 开门 M117", "INFO")
                    self.send_command("M117")
                    if self._door_auto_stop.wait(interval_sec):
                        break
                    self.log(f"刀库门自动测试: 第 {i + 1}/{n} 轮 — 关门 M118", "INFO")
                    self.send_command("M118")
                    if i < n - 1 and self._door_auto_stop.wait(interval_sec):
                        break
                else:
                    self.log("刀库门自动测试: 全部轮次已完成", "INFO")
            except Exception as e:
                self.log(f"刀库门自动测试异常: {e}", "ERROR")
            finally:
                self._door_auto_stop.set()

        self._door_auto_thread = threading.Thread(
            target=worker, daemon=True, name="DoorOpenCloseAutoTest"
        )
        self._door_auto_thread.start()
        self.log(
            f"刀库门自动测试: 已启动（间隔 {interval_ms} ms，共 {n} 轮，每轮 M117→M118）",
            "INFO",
        )
    
    def _send_feed_override_g1(self, axis: str, sign: int) -> None:
        """进给倍率区：单轴增量直线切削 G91 G1（带 F，受进给倍率影响）。"""
        step = self._feed_ov_step_var.get().strip()
        fv = self._feed_ov_f_var.get().strip()
        if not step or not fv:
            return
        try:
            float(step)
            float(fv)
        except ValueError:
            self.log("增量移动: 步距与 F 须为数字", "WARNING")
            return
        if axis not in ("X", "Y", "Z", "A"):
            return
        coord = f"{axis}{step}" if sign > 0 else f"{axis}-{step}"
        self.send_command(f"G21 G91 G1 {coord} F{fv}")

    def spindle_forward(self):
        """主轴正转"""
        speed = self.spindle_speed_var.get()
        if speed:
            self.send_command(f"M03 S{speed}")
    
    def start_probe(self):
        """开始探测"""
        distance = self.probe_distance_var.get()
        feed = self.probe_feed_var.get()
        if distance and feed:
            self.send_command(f"G38.2 G91 Z-{distance} F{feed}")
    
    def jog_move(self):
        """点动移动（含 A 轴角度，正负均可；速度对应 G 代码 F，等价 $J=G21G91…）"""
        x = self.jog_x_var.get().strip()
        y = self.jog_y_var.get().strip()
        z = self.jog_z_var.get().strip()
        a = self.jog_a_var.get().strip()
        speed = self.motion_jog_speed_var.get().strip()
        if not speed:
            return
        if x == "" or y == "" or z == "" or a == "":
            return
        # 等价于 G91 增量：$J=G21G91X…Y…Z…A…F…（例：A100 F100 → …A100…F100）
        self.send_command(f"$J=G21G91X{x}Y{y}Z{z}A{a}F{speed}")
    
    def jog_stop(self):
        """点动停止"""
        # 发送固定的点动停止指令
        # FE FE 04 00 01 85 D7 1C FA
        # 注意：这里使用chr(0x85)作为命令，send_command会自动处理序列号和CRC
        self.send_command(chr(0x85))
