import tkinter as tk
from tkinter import ttk
import tkinter.scrolledtext as scrolledtext

from ui.ui_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE

from core.single_board_protocol import (
    build_spindle_end_feedback_frame,
    describe_spindle_end_feedback,
    parse_hex_bytes,
    verify_spindle_end_frame,
)

POLL_LENGTH_BYTE = 0x21
POLL_CRC_SEGMENT_LEN = 18


class SingleBoardTestModule:
    def __init__(self, parent, notebook, send_command, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.log = log
        self.sb_notebook = None
        self.result_text = None
        self._poll_spinboxes = {}
        self._poll_combos = {}
        self.sb_segment_text = None
        self.sb_raw_var = None
        self.sb_se_segment_text = None
        self.sb_se_raw_var = None

    def create_tab(self):
        """创建单板测试标签页"""
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="单板测试")

        # 创建左右布局（测试结果区水平宽度约为原先均分时的二分之一 → 列权重 3:1）
        content_frame = ttk.Frame(tab)
        content_frame.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=PAD_PAGE[1])
        content_frame.grid_columnconfigure(0, weight=3)
        content_frame.grid_columnconfigure(1, weight=1)
        content_frame.grid_rowconfigure(0, weight=1)

        # 左侧：测试配置
        left_frame = ttk.Frame(content_frame)
        left_frame.grid(row=0, column=0, sticky=tk.NSEW, padx=(5, 4))

        # 创建单板测试的笔记本
        self.sb_notebook = ttk.Notebook(left_frame)
        self.sb_notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # 右侧：测试结果（宽度约为原来的二分之一，相对原先均分时）
        right_frame = ttk.LabelFrame(content_frame, text="测试结果")
        right_frame.grid(row=0, column=1, sticky=tk.NSEW, padx=(4, 5))

        self.result_text = scrolledtext.ScrolledText(right_frame, height=30, font=FONT_MONO)
        self.result_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        # 刀库测试（当前实现功能）
        self.create_tool_changer_tab()

        # 主轴末端（5A 5A 反馈协议）
        self.create_spindle_end_tab()

        # 预留功能2
        self.create_reserve_tab2()

        # 预留功能3
        self.create_reserve_tab3()

        # 预留功能4
        self.create_reserve_tab4()

        # 预留功能5
        self.create_reserve_tab5()

        # 预留功能6
        self.create_reserve_tab6()

    def create_tool_changer_tab(self):
        """创建刀库测试标签页"""
        tool_changer_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(tool_changer_tab, text="刀库测试")

        # 上方区域可滚动（参数 + 发送）
        upper_wrap = ttk.Frame(tool_changer_tab)
        upper_wrap.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        canvas = tk.Canvas(upper_wrap, highlightthickness=0)
        vsb = ttk.Scrollbar(upper_wrap, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas)

        inner.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas_win = canvas.create_window((0, 0), window=inner, anchor=tk.NW)

        def _sync_upper_width(event):
            canvas.itemconfigure(canvas_win, width=max(event.width, 1))

        canvas.bind("<Configure>", _sync_upper_width)

        def _wheel(event):
            if getattr(event, "delta", 0):
                canvas.yview_scroll(int(-event.delta / 120), "units")

        canvas.bind("<MouseWheel>", _wheel)
        canvas.bind("<Button-4>", lambda e: canvas.yview_scroll(-3, "units"))
        canvas.bind("<Button-5>", lambda e: canvas.yview_scroll(3, "units"))

        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        ttk.Label(
            inner,
            text="上方区域可滚动；拖动中间分隔条可增大「收发结果」高度。",
            font=FONT_UI_SMALL,
        ).pack(fill=tk.X, padx=4, pady=(0, 6))

        quick = ttk.LabelFrame(
            inner,
            text=(
                f"轮询组帧（长度字节 0x{POLL_LENGTH_BYTE:02X}=含帧头共33B，"
                f"CRC段 {POLL_CRC_SEGMENT_LEN}B）"
            ),
        )
        quick.pack(fill=tk.X, pady=(0, 6))

        quick_inner = ttk.Frame(quick)
        quick_inner.pack(fill=tk.X, padx=8, pady=8)

        ttk.Button(
            quick_inner,
            text="生成帧并发送",
            command=self._send_built_frame,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            quick_inner,
            text="CRC校验",
            command=self._crc_check_send_frame,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            quick_inner,
            text="从下方读回参数",
            command=self._load_poll_params_from_hex,
        ).pack(side=tk.LEFT, padx=4)

        params_wrap = ttk.Frame(quick)
        params_wrap.pack(fill=tk.X, padx=4, pady=(0, 6))
        self._build_poll_fields(params_wrap)

        seg_f = ttk.LabelFrame(inner, text="发送帧")
        seg_f.pack(fill=tk.X, pady=(0, 6))
        self.sb_segment_text = scrolledtext.ScrolledText(
            seg_f,
            height=4,
            font=FONT_MONO,
            wrap=tk.WORD,
            state=tk.NORMAL,
        )
        self.sb_segment_text.pack(fill=tk.X, padx=8, pady=8)
        seg_btns = ttk.Frame(seg_f)
        seg_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(seg_btns, text="生成帧并发送", command=self._send_built_frame).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(seg_btns, text="CRC校验", command=self._crc_check_send_frame).pack(
            side=tk.LEFT, padx=4
        )

        raw_f = ttk.LabelFrame(inner, text="备用发送")
        raw_f.pack(fill=tk.X, pady=(0, 4))
        self.sb_raw_var = tk.StringVar()
        ttk.Entry(raw_f, textvariable=self.sb_raw_var, width=100).pack(
            padx=8, pady=4, fill=tk.X
        )
        raw_btns = ttk.Frame(raw_f)
        raw_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(raw_btns, text="发送原始十六进制", command=self._send_raw_hex).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(
            raw_btns,
            text="解析协议：根据协议文档解析数据",
            command=self._parse_raw_protocol,
        ).pack(side=tk.LEFT, padx=4)

        tk.Frame(inner, height=6).pack()

    def create_spindle_end_tab(self):
        """主轴末端反馈：5A 5A / 长度 0x14 / 设备 0x02 / 末字节校验（与刀库 FE FE 独立）。"""
        spindle_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(spindle_tab, text="主轴末端")

        upper_wrap = ttk.Frame(spindle_tab)
        upper_wrap.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        canvas = tk.Canvas(upper_wrap, highlightthickness=0)
        vsb = ttk.Scrollbar(upper_wrap, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas)

        inner.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas_win = canvas.create_window((0, 0), window=inner, anchor=tk.NW)

        def _sync_upper_width(event):
            canvas.itemconfigure(canvas_win, width=max(event.width, 1))

        canvas.bind("<Configure>", _sync_upper_width)

        def _wheel(event):
            if getattr(event, "delta", 0):
                canvas.yview_scroll(int(-event.delta / 120), "units")

        canvas.bind("<MouseWheel>", _wheel)
        canvas.bind("<Button-4>", lambda e: canvas.yview_scroll(-3, "units"))
        canvas.bind("<Button-5>", lambda e: canvas.yview_scroll(3, "units"))

        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        ttk.Label(
            inner,
            text="主轴末端反馈帧：5A 5A | 长度 0x14(20B) | 设备 0x02 | … | 校验和=前 19 字节累加低 8 位。",
            font=FONT_UI_SMALL,
        ).pack(fill=tk.X, padx=4, pady=(0, 6))

        quick = ttk.LabelFrame(inner, text="快捷操作（与刀库页相同的右侧「测试结果」输出）")
        quick.pack(fill=tk.X, pady=(0, 6))

        quick_inner = ttk.Frame(quick)
        quick_inner.pack(fill=tk.X, padx=8, pady=8)

        ttk.Button(
            quick_inner,
            text="校验校验和",
            command=self._spindle_end_verify_checksum,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            quick_inner,
            text="解析至测试结果",
            command=self._spindle_end_parse_to_result,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            quick_inner,
            text="填入示例反馈帧",
            command=self._spindle_end_fill_example,
        ).pack(side=tk.LEFT, padx=4)

        seg_f = ttk.LabelFrame(inner, text="帧数据（20 字节十六进制）")
        seg_f.pack(fill=tk.X, pady=(0, 6))
        self.sb_se_segment_text = scrolledtext.ScrolledText(
            seg_f,
            height=5,
            font=FONT_MONO,
            wrap=tk.WORD,
            state=tk.NORMAL,
        )
        self.sb_se_segment_text.pack(fill=tk.X, padx=8, pady=8)

        seg_btns = ttk.Frame(seg_f)
        seg_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(seg_btns, text="校验校验和", command=self._spindle_end_verify_checksum).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(seg_btns, text="解析至测试结果", command=self._spindle_end_parse_to_result).pack(
            side=tk.LEFT, padx=4
        )

        raw_f = ttk.LabelFrame(inner, text="备用发送")
        raw_f.pack(fill=tk.X, pady=(0, 4))
        self.sb_se_raw_var = tk.StringVar()
        ttk.Entry(raw_f, textvariable=self.sb_se_raw_var, width=100).pack(
            padx=8, pady=4, fill=tk.X
        )
        raw_btns = ttk.Frame(raw_f)
        raw_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(raw_btns, text="发送原始十六进制", command=self._spindle_end_send_raw).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(
            raw_btns,
            text="解析协议（主轴末端）",
            command=self._spindle_end_parse_to_result,
        ).pack(side=tk.LEFT, padx=4)

        tk.Frame(inner, height=6).pack()

    def create_reserve_tab2(self):
        """创建预留功能2标签页"""
        reserve_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(reserve_tab, text="预留功能2")

        info_frame = ttk.LabelFrame(reserve_tab, text="预留功能2")
        info_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        ttk.Label(info_frame, text="该功能暂未实现").pack(padx=5, pady=20)
        ttk.Button(info_frame, text="预留按钮2", state=tk.DISABLED).pack(padx=5, pady=5)

    def create_reserve_tab3(self):
        """创建预留功能3标签页"""
        reserve_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(reserve_tab, text="预留功能3")

        info_frame = ttk.LabelFrame(reserve_tab, text="预留功能3")
        info_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        ttk.Label(info_frame, text="该功能暂未实现").pack(padx=5, pady=20)
        ttk.Button(info_frame, text="预留按钮3", state=tk.DISABLED).pack(padx=5, pady=5)

    def create_reserve_tab4(self):
        """创建预留功能4标签页"""
        reserve_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(reserve_tab, text="预留功能4")

        info_frame = ttk.LabelFrame(reserve_tab, text="预留功能4")
        info_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        ttk.Label(info_frame, text="该功能暂未实现").pack(padx=5, pady=20)
        ttk.Button(info_frame, text="预留按钮4", state=tk.DISABLED).pack(padx=5, pady=5)

    def create_reserve_tab5(self):
        """创建预留功能5标签页"""
        reserve_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(reserve_tab, text="预留功能5")

        info_frame = ttk.LabelFrame(reserve_tab, text="预留功能5")
        info_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        ttk.Label(info_frame, text="该功能暂未实现").pack(padx=5, pady=20)
        ttk.Button(info_frame, text="预留按钮5", state=tk.DISABLED).pack(padx=5, pady=5)

    def create_reserve_tab6(self):
        """创建预留功能6标签页"""
        reserve_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(reserve_tab, text="预留功能6")

        info_frame = ttk.LabelFrame(reserve_tab, text="预留功能6")
        info_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        ttk.Label(info_frame, text="该功能暂未实现").pack(padx=5, pady=20)
        ttk.Button(info_frame, text="预留按钮6", state=tk.DISABLED).pack(padx=5, pady=5)

    def _spin_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        from_: int,
        to: int,
        default: int,
        label_w: int = 8,
        spin_w: int = 5,
    ):
        f = ttk.Frame(parent)
        f.pack(fill=tk.X, pady=1)
        ttk.Label(f, text=label, width=label_w, anchor=tk.W).pack(side=tk.LEFT)
        sp = tk.Spinbox(
            f,
            from_=from_,
            to=to,
            width=spin_w,
            justify=tk.RIGHT,
        )
        sp.delete(0, tk.END)
        sp.insert(0, str(default))
        sp.pack(side=tk.LEFT, padx=(4, 0))
        self._poll_spinboxes[key] = sp
        return sp

    def _combo_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        pairs: list[tuple[str, int]],
        default_val: int,
        label_w: int = 10,
        combo_w: int = 11,
    ):
        f = ttk.Frame(parent)
        f.pack(fill=tk.X, pady=1)
        ttk.Label(f, text=label, width=label_w, anchor=tk.W).pack(side=tk.LEFT)
        labels = [f"{v} {t}" for t, v in pairs]
        val_to_label = {v: f"{v} {t}" for t, v in pairs}
        cb = ttk.Combobox(
            f, values=labels, state="readonly", width=combo_w
        )
        cb.set(val_to_label.get(default_val, labels[0]))
        cb.pack(side=tk.LEFT, padx=(4, 0), fill=tk.X, expand=True)
        self._poll_combos[key] = cb
        return cb

    def _build_poll_fields(self, parent: ttk.Frame):
        """数据区 28B：前缀14B → 直径4 → 螺距4 → 使用时间2 → 刃数·刃长·柄径·总长 各1B；长度字节0x21=含帧头33B。"""
        outer = ttk.Frame(parent)
        outer.pack(fill=tk.X, pady=(0, 4))
        # 单行排 6 组会超出可用宽度导致右侧 Spinbox 被裁切；分两行排列
        row1 = ttk.Frame(outer)
        row1.pack(fill=tk.X, pady=(0, 4))
        row2 = ttk.Frame(outer)
        row2.pack(fill=tk.X)

        g1 = ttk.LabelFrame(row1, text="运动 / 门 / 速度")
        g1.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner1 = ttk.Frame(g1)
        inner1.pack(fill=tk.BOTH, padx=6, pady=4)
        self._combo_col(
            inner1,
            "reset",
            "重置舵机零位",
            [("不校准", 0), ("校准", 1)],
            0,
            label_w=12,
        )
        self._combo_col(
            inner1,
            "door",
            "刀库门开关",
            [("关", 0), ("开", 1), ("不控制", 2)],
            2,
            label_w=12,
        )
        self._spin_col(
            inner1,
            "sp_speed",
            "舵机速度(十进制)",
            0,
            255,
            100,
            label_w=12,
        )

        g2 = ttk.LabelFrame(row1, text="灯色")
        g2.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner2 = ttk.Frame(g2)
        inner2.pack(fill=tk.BOTH, padx=6, pady=4)
        self._combo_col(
            inner2,
            "light",
            "灯色",
            [("不亮", 0), ("1-绿", 1), ("2-红", 2), ("3-蓝", 3), ("4-白", 4)],
            0,
            label_w=8,
        )

        g3 = ttk.LabelFrame(row1, text="RFID / 刀位")
        g3.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner3 = ttk.Frame(g3)
        inner3.pack(fill=tk.BOTH, padx=6, pady=4)
        self._spin_col(
            inner3,
            "rfid_pose",
            "角度",
            0,
            180,
            0,
            label_w=8,
        )
        self._spin_col(
            inner3,
            "rfid_power",
            "亮度RFID功率",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner3,
            "tool_slot",
            "写入刀号",
            0,
            20,
            0,
            label_w=8,
        )

        g4 = ttk.LabelFrame(row2, text="刀型")
        g4.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner4 = ttk.Frame(g4)
        inner4.pack(fill=tk.BOTH, padx=6, pady=4)
        self._spin_col(
            inner4,
            "tool_type",
            "刀类",
            0,
            255,
            0,
            label_w=8,
        )

        g5 = ttk.LabelFrame(row2, text="刀具直径 / 螺距")
        g5.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner5 = ttk.Frame(g5)
        inner5.pack(fill=tk.BOTH, padx=6, pady=4)
        self._spin_col(
            inner5,
            "diameter0",
            "直径B0",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner5,
            "diameter1",
            "直径B1",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner5,
            "diameter2",
            "直径B2",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner5,
            "diameter3",
            "直径B3",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner5,
            "pitch0",
            "螺距B0",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner5,
            "pitch1",
            "螺距B1",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner5,
            "pitch2",
            "螺距B2",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner5,
            "pitch3",
            "螺距B3",
            0,
            255,
            0,
            label_w=8,
        )

        g6 = ttk.LabelFrame(row2, text="使用时间 → 刀数/刃长/柄径/总长")
        g6.pack(side=tk.LEFT, fill=tk.Y, pady=2, anchor=tk.N)
        inner6 = ttk.Frame(g6)
        inner6.pack(fill=tk.BOTH, padx=6, pady=4)
        self._spin_col(
            inner6,
            "time_used",
            "使用时间",
            0,
            65535,
            0,
            label_w=8,
        )
        self._spin_col(
            inner6,
            "blade_count",
            "刃数",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner6,
            "blade_length",
            "刃长",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner6,
            "handle_diameter",
            "柄径",
            0,
            255,
            0,
            label_w=8,
        )
        self._spin_col(
            inner6,
            "total_length",
            "总长",
            0,
            255,
            0,
            label_w=8,
        )

    def _read_spindle_end_hex(self) -> bytes:
        """优先从「帧数据」文本框读十六进制，失败或为空则读「备用发送」。"""
        if self.sb_se_segment_text is not None:
            t = self.sb_se_segment_text.get(1.0, tk.END).strip()
            if t:
                return parse_hex_bytes(t)
        if self.sb_se_raw_var is not None:
            t = (self.sb_se_raw_var.get() or "").strip()
            if t:
                return parse_hex_bytes(t)
        raise ValueError("请输入十六进制数据")

    def _spindle_end_verify_checksum(self):
        """校验 20 字节主轴末端帧的校验和。"""
        try:
            raw = self._read_spindle_end_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        ok, msg = verify_spindle_end_frame(raw)
        line = "主轴末端帧：校验通过。" if ok else f"主轴末端帧：{msg}"
        self.log(line)
        if self.result_text is not None:
            self.result_text.insert(tk.END, line + "\n\n")
            self.result_text.see(tk.END)

    def _spindle_end_parse_to_result(self):
        """将当前输入解析为字段说明并写入右侧测试结果。"""
        try:
            raw = self._read_spindle_end_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        text = describe_spindle_end_feedback(raw)
        self.log("已解析主轴末端反馈帧")
        if self.result_text is not None:
            self.result_text.insert(tk.END, text + "\n\n")
            self.result_text.see(tk.END)

    def _spindle_end_fill_example(self):
        """填入一条校验正确的示例反馈帧（设备 0x02，其余为 0）。"""
        body = bytes([0x02, 0x01]) + bytes(14)
        frame = build_spindle_end_feedback_frame(body)
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_se_segment_text is not None:
            self.sb_se_segment_text.delete(1.0, tk.END)
            self.sb_se_segment_text.insert(tk.END, hex_s + "\n")
        self.log(f"已填入示例主轴末端帧: {hex_s}")

    def _spindle_end_send_raw(self):
        raw_data = (
            (self.sb_se_raw_var.get() if self.sb_se_raw_var is not None else "") or ""
        ).strip()
        if raw_data:
            self.log(f"发送原始十六进制(主轴末端页): {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _send_built_frame(self):
        """生成帧并发送"""
        self.log("生成帧并发送功能暂未实现")

    def _crc_check_send_frame(self):
        """CRC校验"""
        self.log("CRC校验功能暂未实现")

    def _load_poll_params_from_hex(self):
        """从下方读回参数"""
        self.log("从下方读回参数功能暂未实现")

    def _send_raw_hex(self):
        """发送原始十六进制"""
        raw_data = self.sb_raw_var.get().strip()
        if raw_data:
            self.log(f"发送原始十六进制: {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _parse_raw_protocol(self):
        """解析协议"""
        self.log("解析协议功能暂未实现")
