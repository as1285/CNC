import random
import tkinter as tk
from tkinter import ttk

from ui.ui_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE, text_frame_vertical_scrollbar

from core.single_board_protocol import (
    ELECTRIC_VISE_FRAME_SIZE,
    ELECTRIC_VISE_SEGMENT_LEN,
    FOURTH_AXIS_SEND_FRAME_SIZE,
    POLL_SEND_FRAME_SIZE,
    PollSendPayload,
    SPINDLE_END_FE_FRAME_SIZE,
    SPINDLE_END_FE_SEGMENT_LEN,
    SUB_CTRL_LAMP_SUM,
    SUB_CTRL_SOLENOID_BIT_NAMES,
    build_electric_vise_example_recv,
    build_electric_vise_example_send,
    build_electric_vise_send_frame,
    build_fourth_axis_example_recv,
    build_fourth_axis_example_send,
    build_fourth_axis_send_frame,
    build_frame,
    build_poll_send_segment,
    build_spindle_end_example_feedback,
    build_spindle_end_poll_segment,
    build_sub_controller_example_frame,
    build_sub_controller_poll_send_segment,
    describe_electric_vise_recv,
    describe_electric_vise_send,
    describe_fourth_axis_recv,
    describe_fourth_axis_send,
    describe_spindle_end_feedback,
    describe_sub_controller_feedback,
    describe_sub_controller_poll_send,
    format_single_board_protocol_detail,
    iter_frames,
    parse_hex_bytes,
    verify_electric_vise_frame,
    verify_fourth_axis_send_frame,
    verify_poll_send_frame,
    verify_spindle_end_frame,
    verify_sub_controller_frame,
)

POLL_LENGTH_BYTE = 0x21
POLL_CRC_SEGMENT_LEN = 18

# 刀库·5 灯自动测试：同色模式（每步一行，一轮内依次执行）
_TC_AUTO_LIGHT_PATTERNS_SAME: tuple[tuple[int, int, int, int, int], ...] = (
    (0, 0, 0, 0, 0),
    (1, 1, 1, 1, 1),
    (2, 2, 2, 2, 2),
    (3, 3, 3, 3, 3),
    (4, 4, 4, 4, 4),
)

# 刀库·5 灯自动测试：不同色模式（每步 5 灯颜色均不相同，并轮转）
_TC_AUTO_LIGHT_PATTERNS_MIXED: tuple[tuple[int, int, int, int, int], ...] = (
    (1, 2, 3, 4, 0),
    (2, 3, 4, 0, 1),
    (3, 4, 0, 1, 2),
    (4, 0, 1, 2, 3),
    (0, 1, 2, 3, 4),
)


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
        self._se_spinboxes = {}
        self._se_combos = {}
        self.sb_segment_text = None
        self.sb_raw_var = None
        self.sb_se_segment_text = None
        self.sb_se_raw_var = None
        self.sb_sc_segment_text = None
        self.sb_sc_raw_var = None
        self.sb_sc_parse_kind = None
        self._sc_spinboxes = {}
        self._sc_combos = {}
        self._sc_sol_vars = {}
        self.sb_fa_segment_text = None
        self.sb_fa_raw_var = None
        self.sb_fa_parse_kind = None
        self._fa_combos = {}
        self.sb_ev_segment_text = None
        self.sb_ev_raw_var = None
        self.sb_ev_parse_kind = None
        self._ev_spinboxes = {}
        self._ev_combos = {}
        # 刀库页：自动测试（非阻塞分步，after 调度）
        self._tc_auto_after_id: str | None = None
        self._tc_door_st: dict | None = None
        self._tc_light_st: dict | None = None
        self._tc_write_tool_st: dict | None = None
        self._tc_door_light_st: dict | None = None

    def create_tab(self):
        """创建单板测试标签页"""
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="单板测试")

        # 创建左右布局（测试结果区宽度约为均分右栏的一半：列权重 15:1 + 文本列宽限制）
        content_frame = ttk.Frame(tab)
        content_frame.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=PAD_PAGE[1])
        content_frame.grid_columnconfigure(0, weight=15)
        content_frame.grid_columnconfigure(1, weight=1)
        content_frame.grid_rowconfigure(0, weight=1)

        # 左侧：测试配置
        left_frame = ttk.Frame(content_frame)
        left_frame.grid(row=0, column=0, sticky=tk.NSEW, padx=(5, 4))

        # 创建单板测试的笔记本
        self.sb_notebook = ttk.Notebook(left_frame)
        self.sb_notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # 右侧：测试结果（窄栏；width 按字符列数限制，避免 Text 默认 ~80 列撑满半屏）
        right_frame = ttk.LabelFrame(content_frame, text="测试结果")
        right_frame.grid(row=0, column=1, sticky=tk.NSEW, padx=(4, 5))

        rt_outer, self.result_text = text_frame_vertical_scrollbar(
            right_frame,
            height=30,
            width=40,
            font=FONT_MONO,
        )
        rt_outer.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        # 刀库测试（当前实现功能）
        self.create_tool_changer_tab()

        # 主轴末端（FE FE 轮询，与刀库同 CRC 规则）
        self.create_spindle_end_tab()

        # 副控制器板（轮询发送 / 反馈回传，21B FE FE）
        self.create_sub_controller_tab()

        # 第四轴（9B 发送 / 14B 接收）
        self.create_fourth_axis_tab()

        # 电动虎钳（14B 发送/接收）
        self.create_electric_vise_tab()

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
            text="从下方读回参数",
            command=self._load_poll_params_from_hex,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            quick_inner,
            text="重置数据",
            command=self._reset_tool_changer_poll_defaults,
        ).pack(side=tk.LEFT, padx=4)

        params_wrap = ttk.Frame(quick)
        params_wrap.pack(fill=tk.X, padx=4, pady=(0, 6))
        self._build_poll_fields(params_wrap)

        auto_f = ttk.LabelFrame(
            inner,
            text=(
                "自动测试（按页面参数组帧，重复「生成并发送」；门/灯以外沿用当前值；"
                "「自动写刀」仅改刀位/刀类/刀具几何与时间，其余控件保持当前值）"
            ),
        )
        auto_f.pack(fill=tk.X, pady=(0, 6))

        # 第 1 行：步进间隔、门测试次数
        tc_r1 = ttk.Frame(auto_f)
        tc_r1.pack(fill=tk.X, padx=8, pady=(6, 4))
        ttk.Label(tc_r1, text="步进间隔(ms)").pack(side=tk.LEFT, padx=(0, 4))
        self._tc_var_interval_ms = tk.StringVar(value="500")
        tk.Spinbox(
            tc_r1,
            from_=100,
            to=60000,
            increment=50,
            textvariable=self._tc_var_interval_ms,
            width=7,
            justify=tk.RIGHT,
        ).pack(side=tk.LEFT, padx=(0, 20))
        ttk.Label(tc_r1, text="门测试：完整开→关次数").pack(side=tk.LEFT, padx=(0, 4))
        self._tc_var_door_pairs = tk.StringVar(value="20")
        tk.Spinbox(
            tc_r1,
            from_=1,
            to=10000,
            textvariable=self._tc_var_door_pairs,
            width=6,
            justify=tk.RIGHT,
        ).pack(side=tk.LEFT)

        # 第 2 行：5 灯轮次与说明
        tc_r2 = ttk.Frame(auto_f)
        tc_r2.pack(fill=tk.X, padx=8, pady=(0, 4))
        ttk.Label(tc_r2, text="5灯：完整轮次").pack(side=tk.LEFT, padx=(0, 4))
        self._tc_var_light_rounds = tk.StringVar(value="5")
        tk.Spinbox(
            tc_r2,
            from_=1,
            to=1000,
            textvariable=self._tc_var_light_rounds,
            width=5,
            justify=tk.RIGHT,
        ).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Label(
            tc_r2,
            text="同色模式：灭→绿→红→蓝→白；不同色模式：5灯不同色轮转；每步固定「亮度/RFID功率」=20。",
            font=FONT_UI_SMALL,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, anchor=tk.W)

        # 自动写刀：固定刀号 / 轮询 1～5 / 随机刀号；刀类固定 1，直径螺距与几何、使用时间随机
        tc_r_write = ttk.Frame(auto_f)
        tc_r_write.pack(fill=tk.X, padx=8, pady=(0, 4))
        ttk.Label(tc_r_write, text="自动写刀").pack(side=tk.LEFT, padx=(0, 6))
        self._tc_var_write_tool_mode = tk.StringVar(value="fixed")
        ttk.Radiobutton(
            tc_r_write,
            text="固定刀号",
            variable=self._tc_var_write_tool_mode,
            value="fixed",
        ).pack(side=tk.LEFT, padx=2)
        ttk.Radiobutton(
            tc_r_write,
            text="轮询1～5",
            variable=self._tc_var_write_tool_mode,
            value="poll",
        ).pack(side=tk.LEFT, padx=2)
        ttk.Radiobutton(
            tc_r_write,
            text="随机刀号",
            variable=self._tc_var_write_tool_mode,
            value="random",
        ).pack(side=tk.LEFT, padx=2)
        ttk.Label(tc_r_write, text="固定(1~5)").pack(side=tk.LEFT, padx=(10, 2))
        self._tc_var_write_tool_fixed_slot = tk.StringVar(value="1")
        tk.Spinbox(
            tc_r_write,
            from_=1,
            to=5,
            width=4,
            textvariable=self._tc_var_write_tool_fixed_slot,
            justify=tk.RIGHT,
        ).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Label(tc_r_write, text="发送次数").pack(side=tk.LEFT, padx=(0, 2))
        self._tc_var_write_tool_count = tk.StringVar(value="30")
        tk.Spinbox(
            tc_r_write,
            from_=1,
            to=10000,
            width=6,
            textvariable=self._tc_var_write_tool_count,
            justify=tk.RIGHT,
        ).pack(side=tk.LEFT, padx=(0, 8))
        self._tc_btn_write_tool = ttk.Button(
            tc_r_write,
            text="开始：自动写刀",
            command=self._tc_start_write_tool_auto,
        )
        self._tc_btn_write_tool.pack(side=tk.LEFT, padx=4)

        # 第 3 行：操作按钮
        tc_r3 = ttk.Frame(auto_f)
        tc_r3.pack(fill=tk.X, padx=8, pady=(0, 8))
        self._tc_btn_door = ttk.Button(
            tc_r3,
            text="开始：自动开关门",
            command=self._tc_start_door_auto,
        )
        self._tc_btn_door.pack(side=tk.LEFT, padx=(0, 4))
        self._tc_btn_light_same = ttk.Button(
            tc_r3,
            text="开始：5灯同色变色",
            command=self._tc_start_light_same_auto,
        )
        self._tc_btn_light_same.pack(side=tk.LEFT, padx=4)
        self._tc_btn_light_mixed = ttk.Button(
            tc_r3,
            text="开始：5灯不同色变色",
            command=self._tc_start_light_mixed_auto,
        )
        self._tc_btn_light_mixed.pack(side=tk.LEFT, padx=4)
        self._tc_btn_door_light = ttk.Button(
            tc_r3,
            text="开始：开关门+变灯色",
            command=self._tc_start_door_light_combined_auto,
        )
        self._tc_btn_door_light.pack(side=tk.LEFT, padx=4)
        ttk.Button(tc_r3, text="停止自动测试", command=self._tc_user_stop).pack(
            side=tk.LEFT, padx=4
        )

        seg_f = ttk.LabelFrame(inner, text="发送帧")
        seg_f.pack(fill=tk.X, pady=(0, 6))
        _w, self.sb_segment_text = text_frame_vertical_scrollbar(
            seg_f,
            height=4,
            font=FONT_MONO,
            wrap=tk.WORD,
            state=tk.NORMAL,
        )
        _w.pack(fill=tk.X, padx=8, pady=8)
        seg_btns = ttk.Frame(seg_f)
        seg_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(seg_btns, text="生成帧并发送", command=self._send_built_frame).pack(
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
        """主轴末端：FE FE 轮询帧，长度字节固定 0x12、设备 0x03、MODBUS CRC + FA（与刀库同族）。"""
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
            text=(
                "主轴末端：轮询发送整帧 21B（第 3 字节长度固定 0x12、设备 0x03、CMD 0x01、灯光/步进等 | MODBUS CRC16 | FA）。"
                "轮询返回整帧 22B（长度 0x11 或文档 0x13、byte5/6 电机状态、byte7 毛刷脱落、"
                "byte8～11 主轴温度 float 大端、byte12～15 激光测距 float 大端、byte16～18 版本号 | CRC | FA）。"
                "「解析协议」自动区分 21B 与 ≥22B。"
            ),
            font=FONT_UI_SMALL,
        ).pack(fill=tk.X, padx=4, pady=(0, 6))

        quick = ttk.LabelFrame(
            inner,
            text="轮询组帧（长度字节固定 0x12，指令段 16B，整帧 21B，与刀库相同 MODBUS CRC）",
        )
        quick.pack(fill=tk.X, pady=(0, 6))

        quick_inner = ttk.Frame(quick)
        quick_inner.pack(fill=tk.X, padx=8, pady=8)

        ttk.Button(
            quick_inner,
            text="生成帧并发送",
            command=self._spindle_end_generate_and_send,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            quick_inner,
            text="从下方读回参数",
            command=self._spindle_end_load_params_from_hex,
        ).pack(side=tk.LEFT, padx=4)

        params_wrap = ttk.Frame(quick)
        params_wrap.pack(fill=tk.X, padx=4, pady=(0, 6))
        self._build_spindle_end_poll_fields(params_wrap)

        quick2 = ttk.LabelFrame(inner, text="快捷操作（右侧「测试结果」）")
        quick2.pack(fill=tk.X, pady=(0, 6))

        q2 = ttk.Frame(quick2)
        q2.pack(fill=tk.X, padx=8, pady=8)

        ttk.Button(
            q2,
            text="解析至测试结果",
            command=self._spindle_end_parse_to_result,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            q2,
            text="填入示例帧",
            command=self._spindle_end_fill_example,
        ).pack(side=tk.LEFT, padx=4)

        seg_f = ttk.LabelFrame(inner, text="发送帧")
        seg_f.pack(fill=tk.X, pady=(0, 6))
        _w, self.sb_se_segment_text = text_frame_vertical_scrollbar(
            seg_f,
            height=5,
            font=FONT_MONO,
            wrap=tk.WORD,
            state=tk.NORMAL,
        )
        _w.pack(fill=tk.X, padx=8, pady=8)

        seg_btns = ttk.Frame(seg_f)
        seg_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(
            seg_btns,
            text="生成帧并发送",
            command=self._spindle_end_generate_and_send,
        ).pack(side=tk.LEFT, padx=4)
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

    def create_sub_controller_tab(self):
        """副控制器板：与主轴末端同 21B 帧型；解析时区分轮询发送 / 反馈回传。"""
        sc_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(sc_tab, text="副控制器板")

        upper_wrap = ttk.Frame(sc_tab)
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
            text=(
                "副控制器板（21B）：FE FE | 指令长度字节固定 0x12 | 设备 0x03 | CMD 0x01 | … | MODBUS CRC16 | FA。"
                "轮询发送：灯数量/颜色/亮度、电磁阀位(12 路)、螺杆停转、转速；"
                "反馈回传：状态、限位与输入、激光测距、步进位置、温湿度。"
                "解析「轮询发送」时请选择下方「解析为」。"
            ),
            font=FONT_UI_SMALL,
        ).pack(fill=tk.X, padx=4, pady=(0, 6))

        quick_poll = ttk.LabelFrame(
            inner,
            text="轮询组帧（长度字节 0x12，整帧 21B，与刀库相同 MODBUS CRC）",
        )
        quick_poll.pack(fill=tk.X, pady=(0, 6))

        qpi = ttk.Frame(quick_poll)
        qpi.pack(fill=tk.X, padx=8, pady=8)

        ttk.Button(
            qpi,
            text="生成帧并发送",
            command=self._sub_controller_generate_and_send,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            qpi,
            text="从下方读回参数",
            command=self._sub_controller_load_params_from_hex,
        ).pack(side=tk.LEFT, padx=4)

        params_wrap = ttk.Frame(quick_poll)
        params_wrap.pack(fill=tk.X, padx=4, pady=(0, 6))
        self._build_sub_controller_poll_fields(params_wrap)

        quick = ttk.LabelFrame(inner, text="解析与示例（右侧「测试结果」）")
        quick.pack(fill=tk.X, pady=(0, 6))

        quick_inner = ttk.Frame(quick)
        quick_inner.pack(fill=tk.X, padx=8, pady=8)

        self.sb_sc_parse_kind = tk.StringVar(value="轮询发送")
        ttk.Label(quick_inner, text="解析为").pack(side=tk.LEFT, padx=(0, 4))
        ttk.Combobox(
            quick_inner,
            textvariable=self.sb_sc_parse_kind,
            values=("轮询发送", "反馈回传"),
            state="readonly",
            width=10,
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Button(
            quick_inner,
            text="解析至测试结果",
            command=self._sub_controller_parse_to_result,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            quick_inner,
            text="填入示例帧",
            command=self._sub_controller_fill_example,
        ).pack(side=tk.LEFT, padx=4)

        seg_f = ttk.LabelFrame(inner, text="发送帧")
        seg_f.pack(fill=tk.X, pady=(0, 6))
        _w, self.sb_sc_segment_text = text_frame_vertical_scrollbar(
            seg_f,
            height=5,
            font=FONT_MONO,
            wrap=tk.WORD,
            state=tk.NORMAL,
        )
        _w.pack(fill=tk.X, padx=8, pady=8)

        seg_btns = ttk.Frame(seg_f)
        seg_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(
            seg_btns,
            text="生成帧并发送",
            command=self._sub_controller_generate_and_send,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            seg_btns, text="解析至测试结果", command=self._sub_controller_parse_to_result
        ).pack(side=tk.LEFT, padx=4)

        raw_f = ttk.LabelFrame(inner, text="备用发送")
        raw_f.pack(fill=tk.X, pady=(0, 4))
        self.sb_sc_raw_var = tk.StringVar()
        ttk.Entry(raw_f, textvariable=self.sb_sc_raw_var, width=100).pack(
            padx=8, pady=4, fill=tk.X
        )
        raw_btns = ttk.Frame(raw_f)
        raw_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(raw_btns, text="发送原始十六进制", command=self._sub_controller_send_raw).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(
            raw_btns,
            text="解析协议（副控制器板）",
            command=self._sub_controller_parse_to_result,
        ).pack(side=tk.LEFT, padx=4)

        tk.Frame(inner, height=6).pack()

    def create_fourth_axis_tab(self):
        """第四轴：轮询发送 9B、轮询接收 14B（设备 0x04，MODBUS CRC）。"""
        fa_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(fa_tab, text="第四轴")

        upper_wrap = ttk.Frame(fa_tab)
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
            text=(
                "第四轴：轮询发送 9B（FE FE | Len 0x06 | 设备 0x04 | CMD 0x01 | "
                "协议表 byte5 步进使能控制 0:失能/1:使能 | CRC | FA）；"
                "轮询接收 14B（Len 0x09 | … | 报警 | 版本号 3B | 预留 2B | CRC | FA）。"
                "解析前请选择「解析为」。CRC 校验按帧长自动区分 9/14 字节。"
            ),
            font=FONT_UI_SMALL,
        ).pack(fill=tk.X, padx=4, pady=(0, 6))

        quick_poll = ttk.LabelFrame(
            inner,
            text="轮询组帧（仅轮询发送 9B：byte5 步进使能控制）",
        )
        quick_poll.pack(fill=tk.X, pady=(0, 6))

        qpi = ttk.Frame(quick_poll)
        qpi.pack(fill=tk.X, padx=8, pady=8)

        ttk.Button(
            qpi,
            text="生成帧并发送",
            command=self._fourth_axis_generate_and_send,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            qpi,
            text="从下方读回参数",
            command=self._fourth_axis_load_params_from_hex,
        ).pack(side=tk.LEFT, padx=4)

        params_wrap = ttk.Frame(quick_poll)
        params_wrap.pack(fill=tk.X, padx=4, pady=(0, 6))
        self._build_fourth_axis_poll_fields(params_wrap)

        quick = ttk.LabelFrame(inner, text="快捷操作（右侧「测试结果」输出）")
        quick.pack(fill=tk.X, pady=(0, 6))

        quick_inner = ttk.Frame(quick)
        quick_inner.pack(fill=tk.X, padx=8, pady=8)

        self.sb_fa_parse_kind = tk.StringVar(value="轮询发送")
        ttk.Label(quick_inner, text="解析为").pack(side=tk.LEFT, padx=(0, 4))
        ttk.Combobox(
            quick_inner,
            textvariable=self.sb_fa_parse_kind,
            values=("轮询发送", "轮询接收"),
            state="readonly",
            width=10,
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Button(
            quick_inner,
            text="解析至测试结果",
            command=self._fourth_axis_parse_to_result,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            quick_inner,
            text="填入示例帧",
            command=self._fourth_axis_fill_example,
        ).pack(side=tk.LEFT, padx=4)

        seg_f = ttk.LabelFrame(inner, text="帧数据（发送 9B / 接收 14B 十六进制）")
        seg_f.pack(fill=tk.X, pady=(0, 6))
        _w, self.sb_fa_segment_text = text_frame_vertical_scrollbar(
            seg_f,
            height=5,
            font=FONT_MONO,
            wrap=tk.WORD,
            state=tk.NORMAL,
        )
        _w.pack(fill=tk.X, padx=8, pady=8)

        seg_btns = ttk.Frame(seg_f)
        seg_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(
            seg_btns,
            text="生成帧并发送",
            command=self._fourth_axis_generate_and_send,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            seg_btns, text="解析至测试结果", command=self._fourth_axis_parse_to_result
        ).pack(side=tk.LEFT, padx=4)

        raw_f = ttk.LabelFrame(inner, text="备用发送")
        raw_f.pack(fill=tk.X, pady=(0, 4))
        self.sb_fa_raw_var = tk.StringVar()
        ttk.Entry(raw_f, textvariable=self.sb_fa_raw_var, width=100).pack(
            padx=8, pady=4, fill=tk.X
        )
        raw_btns = ttk.Frame(raw_f)
        raw_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(raw_btns, text="发送原始十六进制", command=self._fourth_axis_send_raw).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(
            raw_btns,
            text="解析协议（第四轴）",
            command=self._fourth_axis_parse_to_result,
        ).pack(side=tk.LEFT, padx=4)

        tk.Frame(inner, height=6).pack()

    def create_electric_vise_tab(self):
        """电动虎钳：轮询发送 / 轮询接收均为 14B（设备 0x05，MODBUS CRC）。"""
        ev_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(ev_tab, text="电动虎钳")

        upper_wrap = ttk.Frame(ev_tab)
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
            text=(
                "电动虎钳：发送/接收整帧均为 14B（FE FE | Len 0x09 | 设备 0x05 | CMD 0x01 | … | CRC | FA）。"
                "轮询发送数据：协议表 byte5 步进运动状态，byte6～7 步数(高在前)，byte8～9 速度(高在前)，byte10 编码器变化值；"
                "接收：是否运动、虎钳夹紧/松开、报警、版本号 3 字节。"
                "协议表发送 Len 常写 0x0A，本工具按 14B 整帧与 Len 0x09 解析。"
            ),
            font=FONT_UI_SMALL,
        ).pack(fill=tk.X, padx=4, pady=(0, 6))

        quick_poll = ttk.LabelFrame(
            inner,
            text="轮询组帧（协议表 byte5～byte10，整帧 14B，MODBUS CRC）",
        )
        quick_poll.pack(fill=tk.X, pady=(0, 6))

        qpi = ttk.Frame(quick_poll)
        qpi.pack(fill=tk.X, padx=8, pady=8)

        ttk.Button(
            qpi,
            text="生成帧并发送",
            command=self._electric_vise_generate_and_send,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            qpi,
            text="从下方读回参数",
            command=self._electric_vise_load_params_from_hex,
        ).pack(side=tk.LEFT, padx=4)

        params_wrap = ttk.Frame(quick_poll)
        params_wrap.pack(fill=tk.X, padx=4, pady=(0, 6))
        self._build_electric_vise_poll_fields(params_wrap)

        quick = ttk.LabelFrame(inner, text="快捷操作（右侧「测试结果」输出）")
        quick.pack(fill=tk.X, pady=(0, 6))

        quick_inner = ttk.Frame(quick)
        quick_inner.pack(fill=tk.X, padx=8, pady=8)

        self.sb_ev_parse_kind = tk.StringVar(value="轮询发送")
        ttk.Label(quick_inner, text="解析为").pack(side=tk.LEFT, padx=(0, 4))
        ttk.Combobox(
            quick_inner,
            textvariable=self.sb_ev_parse_kind,
            values=("轮询发送", "轮询接收"),
            state="readonly",
            width=10,
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Button(
            quick_inner,
            text="解析至测试结果",
            command=self._electric_vise_parse_to_result,
        ).pack(side=tk.LEFT, padx=4)

        ttk.Button(
            quick_inner,
            text="填入示例帧",
            command=self._electric_vise_fill_example,
        ).pack(side=tk.LEFT, padx=4)

        seg_f = ttk.LabelFrame(inner, text="帧数据（发送 / 接收均为 14 字节十六进制）")
        seg_f.pack(fill=tk.X, pady=(0, 6))
        _w, self.sb_ev_segment_text = text_frame_vertical_scrollbar(
            seg_f,
            height=5,
            font=FONT_MONO,
            wrap=tk.WORD,
            state=tk.NORMAL,
        )
        _w.pack(fill=tk.X, padx=8, pady=8)

        seg_btns = ttk.Frame(seg_f)
        seg_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(
            seg_btns,
            text="生成帧并发送",
            command=self._electric_vise_generate_and_send,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            seg_btns, text="解析至测试结果", command=self._electric_vise_parse_to_result
        ).pack(side=tk.LEFT, padx=4)

        raw_f = ttk.LabelFrame(inner, text="备用发送")
        raw_f.pack(fill=tk.X, pady=(0, 4))
        self.sb_ev_raw_var = tk.StringVar()
        ttk.Entry(raw_f, textvariable=self.sb_ev_raw_var, width=100).pack(
            padx=8, pady=4, fill=tk.X
        )
        raw_btns = ttk.Frame(raw_f)
        raw_btns.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(raw_btns, text="发送原始十六进制", command=self._electric_vise_send_raw).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(
            raw_btns,
            text="解析协议（电动虎钳）",
            command=self._electric_vise_parse_to_result,
        ).pack(side=tk.LEFT, padx=4)

        tk.Frame(inner, height=6).pack()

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
        inline: bool = False,
    ):
        f = ttk.Frame(parent)
        if inline:
            f.pack(side=tk.LEFT, padx=3, pady=1)
        else:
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

    def _se_spin_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        from_: int,
        to: int,
        default: int,
        label_w: int = 12,
        spin_w: int = 6,
        inline: bool = False,
    ):
        f = ttk.Frame(parent)
        if inline:
            f.pack(side=tk.LEFT, padx=3, pady=1)
        else:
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
        self._se_spinboxes[key] = sp
        return sp

    def _se_combo_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        pairs: list[tuple[str, int]],
        default_val: int,
        label_w: int = 12,
        combo_w: int = 22,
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
        self._se_combos[key] = cb
        return cb

    def _build_spindle_end_poll_fields(self, parent: ttk.Frame):
        """主轴末端协议数据区：探针/拉刀状态、灯光与测距、步数与速度、风扇与激光。"""
        self._se_probe_pairs = [
            ("不运动", 0),
            ("上升转到限位", 1),
            ("下降转到限位", 2),
            ("上升转指定步数", 3),
            ("下降转指定步数", 4),
        ]
        self._se_pull_pairs = [
            ("不运动", 0),
            ("上升转到限位（紧刀）", 1),
            ("下降转到限位(松刀)", 2),
            ("上升转指定步数", 3),
            ("下降转指定步数", 4),
        ]
        self._se_onoff_pairs = [("关", 0), ("开", 1)]

        outer = ttk.Frame(parent)
        outer.pack(fill=tk.X, pady=(0, 4))
        row1 = ttk.Frame(outer)
        row1.pack(fill=tk.X, pady=(0, 4))
        row2 = ttk.Frame(outer)
        row2.pack(fill=tk.X)

        g1 = ttk.LabelFrame(row1, text="探针 / 拉刀")
        g1.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner1 = ttk.Frame(g1)
        inner1.pack(fill=tk.BOTH, padx=6, pady=4)
        self._se_combo_col(
            inner1,
            "se_probe",
            "探针步进运动",
            self._se_probe_pairs,
            0,
            label_w=14,
        )
        self._se_combo_col(
            inner1,
            "se_pull",
            "拉刀步进运动",
            self._se_pull_pairs,
            0,
            label_w=14,
        )

        g2 = ttk.LabelFrame(row1, text="灯光 / 测距")
        g2.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner2 = ttk.Frame(g2)
        inner2.pack(fill=tk.BOTH, padx=6, pady=4)
        self._se_combo_col(
            inner2,
            "se_light",
            "主轴灯光",
            self._se_onoff_pairs,
            0,
            label_w=10,
        )
        self._se_combo_col(
            inner2,
            "se_laser_sw",
            "激光测距开关",
            self._se_onoff_pairs,
            0,
            label_w=12,
        )

        g3 = ttk.LabelFrame(row2, text="步数与速度（大端）")
        g3.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6), pady=2, anchor=tk.N)
        inner3 = ttk.Frame(g3)
        inner3.pack(fill=tk.BOTH, padx=6, pady=4)
        h_se_steps1 = ttk.Frame(inner3)
        h_se_steps1.pack(fill=tk.X, pady=(0, 2))
        self._se_spin_col(
            h_se_steps1,
            "se_probe_steps",
            "探针步进步数",
            0,
            65535,
            0,
            label_w=10,
            inline=True,
        )
        self._se_spin_col(
            h_se_steps1,
            "se_probe_spd",
            "探针步进速度",
            0,
            65535,
            0,
            label_w=10,
            inline=True,
        )
        h_se_steps2 = ttk.Frame(inner3)
        h_se_steps2.pack(fill=tk.X)
        self._se_spin_col(
            h_se_steps2,
            "se_pull_steps",
            "拉刀步进步数",
            0,
            65535,
            0,
            label_w=10,
            inline=True,
        )
        self._se_spin_col(
            h_se_steps2,
            "se_pull_spd",
            "拉刀步进速度",
            0,
            65535,
            0,
            label_w=10,
            inline=True,
        )

        g4 = ttk.LabelFrame(row2, text="风扇 / 激光")
        g4.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner4 = ttk.Frame(g4)
        inner4.pack(fill=tk.BOTH, padx=6, pady=4)
        self._se_spin_col(inner4, "se_fan", "风扇调速", 0, 100, 0, label_w=10)
        self._se_spin_col(
            inner4, "se_laser_pwm", "激光器 PWM", 0, 255, 0, label_w=10
        )

    def _se_get_combo_int(self, key: str) -> int:
        cb = self._se_combos[key]
        s = cb.get().strip()
        return int(s.split()[0])

    def _se_get_spin_int(self, key: str) -> int:
        return int(str(self._se_spinboxes[key].get()).strip())

    def _se_set_combo(self, key: str, value: int, pairs: list[tuple[str, int]]) -> None:
        val_to_label = {v: f"{v} {t}" for t, v in pairs}
        cb = self._se_combos[key]
        if value in val_to_label:
            cb.set(val_to_label[value])
        else:
            t0, v0 = pairs[0]
            cb.set(f"{v0} {t0}")

    def _se_set_spin(self, key: str, value: int) -> None:
        sp = self._se_spinboxes[key]
        sp.delete(0, tk.END)
        sp.insert(0, str(value))

    def _spindle_end_frame_from_ui(self) -> bytes:
        """由界面参数组完整 FE FE 轮询帧（21B）。"""
        light = self._se_get_combo_int("se_light") & 1
        laser = self._se_get_combo_int("se_laser_sw") & 1
        lights_byte = (light << 1) | laser
        seg = build_spindle_end_poll_segment(
            self._se_get_combo_int("se_probe"),
            self._se_get_combo_int("se_pull"),
            lights_byte,
            self._se_get_spin_int("se_probe_steps"),
            self._se_get_spin_int("se_probe_spd"),
            self._se_get_spin_int("se_pull_steps"),
            self._se_get_spin_int("se_pull_spd"),
            self._se_get_spin_int("se_fan"),
            self._se_get_spin_int("se_laser_pwm"),
        )
        return build_frame(seg)

    def _sc_spin_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        from_: int,
        to: int,
        default: int,
        label_w: int = 12,
        spin_w: int = 6,
        inline: bool = False,
    ):
        f = ttk.Frame(parent)
        if inline:
            f.pack(side=tk.LEFT, padx=3, pady=1)
        else:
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
        self._sc_spinboxes[key] = sp
        return sp

    def _sc_combo_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        pairs: list[tuple[str, int]],
        default_val: int,
        label_w: int = 12,
        combo_w: int = 14,
        inline: bool = False,
    ):
        f = ttk.Frame(parent)
        if inline:
            f.pack(side=tk.LEFT, padx=3, pady=1)
        else:
            f.pack(fill=tk.X, pady=1)
        ttk.Label(f, text=label, width=label_w, anchor=tk.W).pack(side=tk.LEFT)
        labels = [f"{v} {t}" for t, v in pairs]
        val_to_label = {v: f"{v} {t}" for t, v in pairs}
        cb = ttk.Combobox(
            f, values=labels, state="readonly", width=combo_w
        )
        cb.set(val_to_label.get(default_val, labels[0]))
        if inline:
            cb.pack(side=tk.LEFT, padx=(4, 0))
        else:
            cb.pack(side=tk.LEFT, padx=(4, 0), fill=tk.X, expand=True)
        self._sc_combos[key] = cb
        return cb

    def _build_sub_controller_poll_fields(self, parent: ttk.Frame):
        """副控制器轮询发送数据区：灯、亮度、电磁阀位、螺杆与转速。"""
        self._sc_color_pairs = [
            ("不亮", 0),
            ("绿色", 1),
            ("红色", 2),
            ("蓝色", 3),
            ("白色", 4),
        ]
        self._sc_screw_pairs = [("停", 0), ("正转", 1), ("反转", 2)]

        outer = ttk.Frame(parent)
        outer.pack(fill=tk.X, pady=(0, 4))
        row1 = ttk.Frame(outer)
        row1.pack(fill=tk.X, pady=(0, 4))
        row2 = ttk.Frame(outer)
        row2.pack(fill=tk.X, pady=(0, 4))
        row3 = ttk.Frame(outer)
        row3.pack(fill=tk.X)

        g1 = ttk.LabelFrame(row1, text="照明（灯1+灯2 数量之和须为 160）")
        g1.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6), pady=2, anchor=tk.N)
        inner1 = ttk.Frame(g1)
        inner1.pack(fill=tk.BOTH, padx=6, pady=4)
        h_lamp = ttk.Frame(inner1)
        h_lamp.pack(fill=tk.X)
        self._sc_spin_col(
            h_lamp, "sc_l1n", "第一种灯数量", 0, 160, 80, label_w=10, inline=True
        )
        self._sc_combo_col(
            h_lamp, "sc_l1c", "第一种灯颜色", self._sc_color_pairs, 0, label_w=8, inline=True, combo_w=9
        )
        self._sc_spin_col(
            h_lamp, "sc_l2n", "第二种灯数量", 0, 160, 80, label_w=10, inline=True
        )
        self._sc_combo_col(
            h_lamp, "sc_l2c", "第二种灯颜色", self._sc_color_pairs, 0, label_w=8, inline=True, combo_w=9
        )
        self._sc_spin_col(
            h_lamp, "sc_bright", "亮度", 0, 255, 0, label_w=6, inline=True, spin_w=5
        )

        g2 = ttk.LabelFrame(row2, text="电磁阀与风扇（位图 bit0～bit11）")
        g2.pack(fill=tk.X, padx=(0, 0), pady=2)
        inner2 = ttk.Frame(g2)
        inner2.pack(fill=tk.BOTH, padx=6, pady=4)
        sol_grid = ttk.Frame(inner2)
        sol_grid.pack(fill=tk.X)
        for i, name in enumerate(SUB_CTRL_SOLENOID_BIT_NAMES):
            self._sc_sol_vars[name] = tk.BooleanVar(value=False)
            r, c = divmod(i, 6)  # 2 行 × 6 列
            ttk.Checkbutton(
                sol_grid,
                text=name,
                variable=self._sc_sol_vars[name],
            ).grid(row=r, column=c, sticky=tk.W, padx=4, pady=2)

        g3 = ttk.LabelFrame(row3, text="螺杆 / 转速")
        g3.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6), pady=2, anchor=tk.N)
        inner3 = ttk.Frame(g3)
        inner3.pack(fill=tk.BOTH, padx=6, pady=4)
        h_screw1 = ttk.Frame(inner3)
        h_screw1.pack(fill=tk.X, pady=(0, 2))
        self._sc_combo_col(
            h_screw1, "sc_sf", "前螺杆", self._sc_screw_pairs, 0, label_w=8, inline=True, combo_w=8
        )
        self._sc_combo_col(
            h_screw1, "sc_sl", "左螺杆", self._sc_screw_pairs, 0, label_w=8, inline=True, combo_w=8
        )
        self._sc_combo_col(
            h_screw1, "sc_sr", "右螺杆", self._sc_screw_pairs, 0, label_w=8, inline=True, combo_w=8
        )
        h_screw2 = ttk.Frame(inner3)
        h_screw2.pack(fill=tk.X, pady=(0, 0))
        self._sc_spin_col(
            h_screw2, "sc_rpm_f", "前螺杆转速", 0, 100, 0, label_w=10, inline=True
        )
        self._sc_spin_col(
            h_screw2, "sc_rpm_l", "左螺杆转速", 0, 100, 0, label_w=10, inline=True
        )
        self._sc_spin_col(
            h_screw2, "sc_rpm_r", "右螺杆转速", 0, 100, 0, label_w=10, inline=True
        )

    def _sc_get_combo_int(self, key: str) -> int:
        cb = self._sc_combos[key]
        s = cb.get().strip()
        return int(s.split()[0])

    def _sc_get_spin_int(self, key: str) -> int:
        return int(str(self._sc_spinboxes[key].get()).strip())

    def _sc_set_combo(self, key: str, value: int, pairs: list[tuple[str, int]]) -> None:
        val_to_label = {v: f"{v} {t}" for t, v in pairs}
        cb = self._sc_combos[key]
        if value in val_to_label:
            cb.set(val_to_label[value])
        else:
            t0, v0 = pairs[0]
            cb.set(f"{v0} {t0}")

    def _sc_set_spin(self, key: str, value: int) -> None:
        sp = self._sc_spinboxes[key]
        sp.delete(0, tk.END)
        sp.insert(0, str(value))

    def _sub_controller_frame_from_ui(self) -> bytes:
        n1 = self._sc_get_spin_int("sc_l1n")
        n2 = self._sc_get_spin_int("sc_l2n")
        if n1 + n2 != SUB_CTRL_LAMP_SUM:
            raise ValueError(
                f"灯1+灯2 数量须为 {SUB_CTRL_LAMP_SUM}，当前为 {n1 + n2}"
            )
        bits = 0
        for i, name in enumerate(SUB_CTRL_SOLENOID_BIT_NAMES):
            if self._sc_sol_vars[name].get():
                bits |= 1 << i
        seg = build_sub_controller_poll_send_segment(
            n1,
            self._sc_get_combo_int("sc_l1c"),
            n2,
            self._sc_get_combo_int("sc_l2c"),
            self._sc_get_spin_int("sc_bright"),
            bits,
            self._sc_get_combo_int("sc_sf"),
            self._sc_get_combo_int("sc_sl"),
            self._sc_get_combo_int("sc_sr"),
            self._sc_get_spin_int("sc_rpm_f"),
            self._sc_get_spin_int("sc_rpm_l"),
            self._sc_get_spin_int("sc_rpm_r"),
        )
        return build_frame(seg)

    def _build_poll_fields(self, parent: ttk.Frame):
        """数据区 28B：前缀14B → 直径4 → 螺距4 → 刃数·刃长·柄径·总长 各1B → 使用时间2（末）；长度字节0x21=含帧头33B。
        刀型 / 直径·螺距(各十进制 uint32 小端) / 使用与几何 三列在第二行栅格对齐。"""
        outer = ttk.Frame(parent)
        outer.pack(fill=tk.X, pady=(0, 4))
        # 单行排 6 组会超出可用宽度导致右侧 Spinbox 被裁切；分两行排列
        row1 = ttk.Frame(outer)
        row1.pack(fill=tk.X, pady=(0, 4))
        row2 = ttk.Frame(outer)
        row2.pack(fill=tk.X)
        row2.columnconfigure(0, weight=0)
        row2.columnconfigure(1, weight=1)
        row2.columnconfigure(2, weight=1)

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
            65535,
            100,
            label_w=12,
        )

        g2 = ttk.LabelFrame(row1, text="灯1～灯5 颜色")
        g2.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 6), pady=2, anchor=tk.N)
        inner2 = ttk.Frame(g2)
        inner2.pack(fill=tk.BOTH, padx=6, pady=4)
        self._tc_light_pairs = [
            ("不亮", 0),
            ("1-绿", 1),
            ("2-红", 2),
            ("3-蓝", 3),
            ("4-白", 4),
        ]
        for i in range(1, 6):
            self._combo_col(
                inner2,
                f"light{i}",
                f"灯{i}",
                self._tc_light_pairs,
                4,
                label_w=5,
                combo_w=9,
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
        g4.grid(row=0, column=0, rowspan=4, sticky=tk.NSEW, padx=(0, 6), pady=2)
        inner4 = ttk.Frame(g4)
        inner4.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)
        self._spin_col(inner4, "tool_type", "刀类", 0, 255, 0, label_w=8)

        g5 = ttk.LabelFrame(row2, text="刀具直径 / 螺距")
        g5.grid(row=0, column=1, rowspan=4, sticky=tk.NSEW, padx=(0, 6), pady=2)
        inner5 = ttk.Frame(g5)
        inner5.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)
        # 与「舵机速度(十进制)」相同：各 4 字节按小端 uint32 合一为十进制输入
        self._spin_col(
            inner5,
            "tool_diameter_dec",
            "刀具直径(十进制)",
            0,
            0xFFFFFFFF,
            0,
            label_w=14,
            spin_w=12,
        )
        self._spin_col(
            inner5,
            "tool_pitch_dec",
            "刀具螺距(十进制)",
            0,
            0xFFFFFFFF,
            0,
            label_w=14,
            spin_w=12,
        )

        g6 = ttk.LabelFrame(row2, text="刃数 / 刃长 / 柄径 / 总长 → 使用时间")
        g6.grid(row=0, column=2, rowspan=4, sticky=tk.NSEW, pady=2)
        inner6 = ttk.Frame(g6)
        inner6.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)
        h6a = ttk.Frame(inner6)
        h6a.pack(fill=tk.X, pady=2)
        self._spin_col(
            h6a, "blade_count", "刃数", 0, 255, 0, label_w=6, inline=True
        )
        self._spin_col(
            h6a, "blade_length", "刃长", 0, 255, 0, label_w=6, inline=True
        )
        h6b = ttk.Frame(inner6)
        h6b.pack(fill=tk.X, pady=2)
        self._spin_col(
            h6b, "handle_diameter", "柄径", 0, 255, 0, label_w=6, inline=True
        )
        self._spin_col(
            h6b, "total_length", "总长", 0, 255, 0, label_w=6, inline=True
        )
        h6c = ttk.Frame(inner6)
        h6c.pack(fill=tk.X, pady=2)
        self._spin_col(
            h6c, "time_used", "使用时间", 0, 65535, 0, label_w=8, spin_w=6, inline=True
        )
        # 占位，与左侧「刀型 / 直径螺距」块垂直大致对齐
        ttk.Frame(inner6).pack(fill=tk.X, pady=2, ipady=6)
        # 与上列 Combo 选项一致，供「从下方读回」回填
        self._tc_reset_pairs = [("不校准", 0), ("校准", 1)]
        self._tc_door_pairs = [("关", 0), ("开", 1), ("不控制", 2)]

    def _poll_get_combo_int(self, key: str) -> int:
        cb = self._poll_combos[key]
        s = cb.get().strip()
        return int(s.split()[0])

    def _poll_get_spin_int(self, key: str) -> int:
        return int(str(self._poll_spinboxes[key].get()).strip())

    def _poll_set_combo(self, key: str, value: int, pairs: list[tuple[str, int]]) -> None:
        val_to_label = {v: f"{v} {t}" for t, v in pairs}
        cb = self._poll_combos[key]
        if value in val_to_label:
            cb.set(val_to_label[value])
        else:
            t0, v0 = pairs[0]
            cb.set(f"{v0} {t0}")

    def _poll_set_spin(self, key: str, value: int) -> None:
        sp = self._poll_spinboxes[key]
        sp.delete(0, tk.END)
        sp.insert(0, str(value))

    def _reset_tool_changer_poll_defaults(self) -> None:
        """轮询组帧区恢复默认：舵机速度 1000、亮度/RFID 功率 20，其余数值与下拉均为 0。"""
        try:
            self._poll_set_combo("reset", 0, self._tc_reset_pairs)
            self._poll_set_combo("door", 0, self._tc_door_pairs)
            self._poll_set_spin("sp_speed", 1000)
            for i in range(1, 6):
                self._poll_set_combo(f"light{i}", 0, self._tc_light_pairs)
            self._poll_set_spin("rfid_pose", 0)
            self._poll_set_spin("rfid_power", 20)
            self._poll_set_spin("tool_slot", 0)
            self._poll_set_spin("tool_type", 0)
            self._poll_set_spin("tool_diameter_dec", 0)
            self._poll_set_spin("tool_pitch_dec", 0)
            self._poll_set_spin("blade_count", 0)
            self._poll_set_spin("blade_length", 0)
            self._poll_set_spin("handle_diameter", 0)
            self._poll_set_spin("total_length", 0)
            self._poll_set_spin("time_used", 0)
        except (KeyError, tk.TclError) as e:
            self.log(f"重置刀库轮询参数失败: {e}", level="ERROR")
            return
        self.log(
            "刀库轮询参数已重置为默认（舵机速度=1000，亮度/RFID功率=20，其余为 0）"
        )

    def _tool_changer_frame_from_ui(self) -> bytes:
        """由刀库轮询区参数组完整 36B FE FE 帧（设备 0x01、CMD 0x01，MODBUS CRC + FA）。"""
        sp = min(65535, max(0, self._poll_get_spin_int("sp_speed")))
        lights = [self._poll_get_combo_int(f"light{i}") & 0xFF for i in range(1, 6)]
        v_rfid = self._poll_get_spin_int("rfid_power")
        br = min(255, max(0, v_rfid))
        rfp = min(20, max(0, v_rfid))
        wn = min(5, max(0, self._poll_get_spin_int("tool_slot")))
        d_u32 = max(0, min(0xFFFFFFFF, self._poll_get_spin_int("tool_diameter_dec")))
        p_u32 = max(0, min(0xFFFFFFFF, self._poll_get_spin_int("tool_pitch_dec")))
        tool_diameter = tuple(int.to_bytes(d_u32, 4, "little"))
        tool_pitch = tuple(int.to_bytes(p_u32, 4, "little"))
        p = PollSendPayload(
            reset_servo_zero=self._poll_get_combo_int("reset"),
            door_switch=self._poll_get_combo_int("door"),
            servo_speed_hi=(sp >> 8) & 0xFF,
            servo_speed_lo=sp & 0xFF,
            light1=lights[0],
            light2=lights[1],
            light3=lights[2],
            light4=lights[3],
            light5=lights[4],
            brightness=br,
            rfid_power=rfp,
            write_tool_no=wn,
            tool_class=self._poll_get_spin_int("tool_type") & 0xFF,
            angle=self._poll_get_spin_int("rfid_pose") & 0xFF,
            tool_diameter=tool_diameter,
            tool_pitch=tool_pitch,
            usage_time=self._poll_get_spin_int("time_used") & 0xFFFF,
            blade_count=self._poll_get_spin_int("blade_count") & 0xFF,
            edge_length=self._poll_get_spin_int("blade_length") & 0xFF,
            shank_diameter=self._poll_get_spin_int("handle_diameter") & 0xFF,
            total_length=self._poll_get_spin_int("total_length") & 0xFF,
        )
        seg = build_poll_send_segment(0x01, 0x01, p)
        return build_frame(seg)

    def _read_tool_changer_hex(self) -> bytes:
        """优先从「发送帧」读十六进制，失败或为空则读「备用发送」。"""
        if self.sb_segment_text is not None:
            t = self.sb_segment_text.get(1.0, tk.END).strip()
            if t:
                return parse_hex_bytes(t)
        if self.sb_raw_var is not None:
            t = (self.sb_raw_var.get() or "").strip()
            if t:
                return parse_hex_bytes(t)
        raise ValueError("请输入十六进制数据")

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

    def _spindle_end_generate_and_send(self):
        """按上方参数组帧并写入「发送帧」后下发。"""
        try:
            frame = self._spindle_end_frame_from_ui()
        except (ValueError, KeyError) as e:
            self.log(f"主轴末端组帧失败: {e}", level="ERROR")
            return
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_se_segment_text is not None:
            self.sb_se_segment_text.delete(1.0, tk.END)
            self.sb_se_segment_text.insert(tk.END, hex_s + "\n")
        self.send_command(hex_s)
        self.log(f"已生成并发送主轴末端帧: {hex_s}")

    def _spindle_end_load_params_from_hex(self):
        """从「发送帧」文本框读入 21B 帧并回填上方参数。"""
        if self.sb_se_segment_text is None:
            self.log("发送帧文本框未初始化", level="ERROR")
            return
        t = self.sb_se_segment_text.get(1.0, tk.END).strip()
        if not t:
            self.log("请先在「发送帧」中粘贴十六进制", level="ERROR")
            return
        try:
            raw = parse_hex_bytes(t)
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != SPINDLE_END_FE_FRAME_SIZE:
            self.log(
                f"须为 {SPINDLE_END_FE_FRAME_SIZE} 字节，当前 {len(raw)}",
                level="ERROR",
            )
            return
        ok, msg = verify_spindle_end_frame(raw)
        if not ok:
            self.log(f"帧未通过校验，仍尝试回填: {msg}", level="ERROR")
        s = raw[2 : 2 + SPINDLE_END_FE_SEGMENT_LEN]
        self._se_set_combo("se_probe", s[3], self._se_probe_pairs)
        self._se_set_combo("se_pull", s[4], self._se_pull_pairs)
        lb = s[5]
        self._se_set_combo("se_light", (lb >> 1) & 1, self._se_onoff_pairs)
        self._se_set_combo("se_laser_sw", lb & 1, self._se_onoff_pairs)
        self._se_set_spin("se_probe_steps", (s[6] << 8) | s[7])
        self._se_set_spin("se_probe_spd", (s[8] << 8) | s[9])
        self._se_set_spin("se_pull_steps", (s[10] << 8) | s[11])
        self._se_set_spin("se_pull_spd", (s[12] << 8) | s[13])
        self._se_set_spin("se_fan", min(100, max(0, s[14])))
        self._se_set_spin("se_laser_pwm", min(255, max(0, s[15])))
        self.log("已从下方发送帧读回主轴末端参数")

    def _spindle_end_parse_to_result(self):
        """将当前输入解析为字段说明并写入右侧测试结果。"""
        try:
            raw = self._read_spindle_end_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        text = describe_spindle_end_feedback(raw)
        self.log("已解析主轴末端轮询帧")
        if self.result_text is not None:
            self.parent.insert_test_result_block(self.result_text, text + "\n\n")
            self.result_text.see(tk.END)

    def _spindle_end_fill_example(self):
        """填入一条 CRC 正确的示例轮询帧（设备 0x03，参数全 0）。"""
        frame = build_spindle_end_example_feedback()
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_se_segment_text is not None:
            self.sb_se_segment_text.delete(1.0, tk.END)
            self.sb_se_segment_text.insert(tk.END, hex_s + "\n")
        self.log(f"已填入示例主轴末端轮询帧: {hex_s}")

    def _spindle_end_send_raw(self):
        raw_data = (
            (self.sb_se_raw_var.get() if self.sb_se_raw_var is not None else "") or ""
        ).strip()
        if raw_data:
            self.log(f"发送原始十六进制(主轴末端页): {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _sub_controller_generate_and_send(self):
        """按上方参数组帧并写入「发送帧」后下发。"""
        try:
            frame = self._sub_controller_frame_from_ui()
        except (ValueError, KeyError) as e:
            self.log(f"副控制器组帧失败: {e}", level="ERROR")
            return
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_sc_segment_text is not None:
            self.sb_sc_segment_text.delete(1.0, tk.END)
            self.sb_sc_segment_text.insert(tk.END, hex_s + "\n")
        self.send_command(hex_s)
        self.log(f"已生成并发送副控制器帧: {hex_s}")

    def _sub_controller_load_params_from_hex(self):
        """从「发送帧」文本框读入 21B 帧并回填上方参数。"""
        if self.sb_sc_segment_text is None:
            self.log("发送帧文本框未初始化", level="ERROR")
            return
        t = self.sb_sc_segment_text.get(1.0, tk.END).strip()
        if not t:
            self.log("请先在「发送帧」中粘贴十六进制", level="ERROR")
            return
        try:
            raw = parse_hex_bytes(t)
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != SPINDLE_END_FE_FRAME_SIZE:
            self.log(
                f"须为 {SPINDLE_END_FE_FRAME_SIZE} 字节，当前 {len(raw)}",
                level="ERROR",
            )
            return
        ok, msg = verify_sub_controller_frame(raw)
        if not ok:
            self.log(f"帧未通过校验，仍尝试回填: {msg}", level="ERROR")
        s = raw[2 : 2 + SPINDLE_END_FE_SEGMENT_LEN]
        self._sc_set_spin("sc_l1n", s[3])
        self._sc_set_combo("sc_l1c", s[4], self._sc_color_pairs)
        self._sc_set_spin("sc_l2n", s[5])
        self._sc_set_combo("sc_l2c", s[6], self._sc_color_pairs)
        self._sc_set_spin("sc_bright", min(255, max(0, s[7])))
        sol_w = (s[8] << 8) | s[9]
        for i, name in enumerate(SUB_CTRL_SOLENOID_BIT_NAMES):
            self._sc_sol_vars[name].set(bool((sol_w >> i) & 1))
        for key, idx in (
            ("sc_sf", 10),
            ("sc_sl", 11),
            ("sc_sr", 12),
        ):
            self._sc_set_combo(key, min(2, max(0, s[idx])), self._sc_screw_pairs)
        self._sc_set_spin("sc_rpm_f", min(100, max(0, s[13])))
        self._sc_set_spin("sc_rpm_l", min(100, max(0, s[14])))
        self._sc_set_spin("sc_rpm_r", min(100, max(0, s[15])))
        self.log("已从下方发送帧读回副控制器参数")

    def _read_sub_controller_hex(self) -> bytes:
        """优先从「帧数据」文本框读十六进制，失败或为空则读「备用发送」。"""
        if self.sb_sc_segment_text is not None:
            t = self.sb_sc_segment_text.get(1.0, tk.END).strip()
            if t:
                return parse_hex_bytes(t)
        if self.sb_sc_raw_var is not None:
            t = (self.sb_sc_raw_var.get() or "").strip()
            if t:
                return parse_hex_bytes(t)
        raise ValueError("请输入十六进制数据")

    def _sub_controller_parse_to_result(self):
        """按「解析为」将当前输入解析并写入右侧测试结果。"""
        try:
            raw = self._read_sub_controller_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        kind = (
            self.sb_sc_parse_kind.get()
            if self.sb_sc_parse_kind is not None
            else "轮询发送"
        )
        if kind == "反馈回传":
            text = describe_sub_controller_feedback(raw)
            self.log("已解析副控制器板·反馈回传")
        else:
            text = describe_sub_controller_poll_send(raw)
            self.log("已解析副控制器板·轮询发送")
        if self.result_text is not None:
            self.parent.insert_test_result_block(self.result_text, text + "\n\n")
            self.result_text.see(tk.END)

    def _sub_controller_fill_example(self):
        """填入 CRC 正确的示例帧（设备 0x03，数据区全 0）。"""
        frame = build_sub_controller_example_frame()
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_sc_segment_text is not None:
            self.sb_sc_segment_text.delete(1.0, tk.END)
            self.sb_sc_segment_text.insert(tk.END, hex_s + "\n")
        self.log(f"已填入示例副控制器板帧: {hex_s}")

    def _sub_controller_send_raw(self):
        raw_data = (
            (self.sb_sc_raw_var.get() if self.sb_sc_raw_var is not None else "") or ""
        ).strip()
        if raw_data:
            self.log(f"发送原始十六进制(副控制器板页): {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _fa_combo_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        pairs: list[tuple[str, int]],
        default_val: int,
        label_w: int = 14,
        combo_w: int = 12,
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
        self._fa_combos[key] = cb
        return cb

    def _build_fourth_axis_poll_fields(self, parent: ttk.Frame):
        """协议表 byte5：步进使能控制（0:失能 / 1:使能）。"""
        self._fa_enable_pairs = [("失能", 0), ("使能", 1)]
        outer = ttk.Frame(parent)
        outer.pack(fill=tk.X, pady=(0, 4))
        g = ttk.LabelFrame(outer, text="轮询发送（协议表 byte5）")
        g.pack(fill=tk.X, pady=2)
        inner = ttk.Frame(g)
        inner.pack(fill=tk.BOTH, padx=6, pady=4)
        self._fa_combo_col(
            inner, "fa_enable", "步进使能控制", self._fa_enable_pairs, 0, label_w=14
        )

    def _fa_get_combo_int(self, key: str) -> int:
        cb = self._fa_combos[key]
        s = cb.get().strip()
        return int(s.split()[0])

    def _fa_set_combo(self, key: str, value: int, pairs: list[tuple[str, int]]) -> None:
        val_to_label = {v: f"{v} {t}" for t, v in pairs}
        cb = self._fa_combos[key]
        if value in val_to_label:
            cb.set(val_to_label[value])
        else:
            t0, v0 = pairs[0]
            cb.set(f"{v0} {t0}")

    def _fourth_axis_frame_from_ui(self) -> bytes:
        return build_fourth_axis_send_frame(self._fa_get_combo_int("fa_enable"))

    def _fourth_axis_generate_and_send(self):
        try:
            frame = self._fourth_axis_frame_from_ui()
        except (ValueError, KeyError) as e:
            self.log(f"第四轴组帧失败: {e}", level="ERROR")
            return
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_fa_segment_text is not None:
            self.sb_fa_segment_text.delete(1.0, tk.END)
            self.sb_fa_segment_text.insert(tk.END, hex_s + "\n")
        self.send_command(hex_s)
        self.log(f"已生成并发送第四轴轮询发送帧: {hex_s}")

    def _fourth_axis_load_params_from_hex(self):
        """从「帧数据」读 9B 轮询发送帧并回填步进使能控制。"""
        if self.sb_fa_segment_text is None:
            self.log("帧数据文本框未初始化", level="ERROR")
            return
        t = self.sb_fa_segment_text.get(1.0, tk.END).strip()
        if not t:
            self.log("请先在「帧数据」中粘贴十六进制", level="ERROR")
            return
        try:
            raw = parse_hex_bytes(t)
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != FOURTH_AXIS_SEND_FRAME_SIZE:
            self.log(
                f"读回参数须为轮询发送 {FOURTH_AXIS_SEND_FRAME_SIZE} 字节，当前 {len(raw)}",
                level="ERROR",
            )
            return
        ok, msg = verify_fourth_axis_send_frame(raw)
        if not ok:
            self.log(f"帧未通过校验，仍尝试回填: {msg}", level="ERROR")
        en = raw[5] & 0x01
        self._fa_set_combo("fa_enable", en, self._fa_enable_pairs)
        self.log("已从下方帧数据读回第四轴步进使能控制")

    def _read_fourth_axis_hex(self) -> bytes:
        """优先从「帧数据」文本框读十六进制，失败或为空则读「备用发送」。"""
        if self.sb_fa_segment_text is not None:
            t = self.sb_fa_segment_text.get(1.0, tk.END).strip()
            if t:
                return parse_hex_bytes(t)
        if self.sb_fa_raw_var is not None:
            t = (self.sb_fa_raw_var.get() or "").strip()
            if t:
                return parse_hex_bytes(t)
        raise ValueError("请输入十六进制数据")

    def _fourth_axis_parse_to_result(self):
        try:
            raw = self._read_fourth_axis_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        kind = (
            self.sb_fa_parse_kind.get()
            if self.sb_fa_parse_kind is not None
            else "轮询发送"
        )
        if kind == "轮询接收":
            text = describe_fourth_axis_recv(raw)
            self.log("已解析第四轴·轮询接收")
        else:
            text = describe_fourth_axis_send(raw)
            self.log("已解析第四轴·轮询发送")
        if self.result_text is not None:
            self.parent.insert_test_result_block(self.result_text, text + "\n\n")
            self.result_text.see(tk.END)

    def _fourth_axis_fill_example(self):
        kind = (
            self.sb_fa_parse_kind.get()
            if self.sb_fa_parse_kind is not None
            else "轮询发送"
        )
        if kind == "轮询接收":
            frame = build_fourth_axis_example_recv()
            label = "接收"
        else:
            frame = build_fourth_axis_example_send()
            label = "发送"
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_fa_segment_text is not None:
            self.sb_fa_segment_text.delete(1.0, tk.END)
            self.sb_fa_segment_text.insert(tk.END, hex_s + "\n")
        self.log(f"已填入第四轴示例（{label}）: {hex_s}")

    def _fourth_axis_send_raw(self):
        raw_data = (
            (self.sb_fa_raw_var.get() if self.sb_fa_raw_var is not None else "") or ""
        ).strip()
        if raw_data:
            self.log(f"发送原始十六进制(第四轴页): {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _ev_spin_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        from_: int,
        to: int,
        default: int,
        label_w: int = 14,
        spin_w: int = 6,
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
        self._ev_spinboxes[key] = sp
        return sp

    def _ev_combo_col(
        self,
        parent: ttk.Frame,
        key: str,
        label: str,
        pairs: list[tuple[str, int]],
        default_val: int,
        label_w: int = 14,
        combo_w: int = 18,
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
        self._ev_combos[key] = cb
        return cb

    def _build_electric_vise_poll_fields(self, parent: ttk.Frame):
        """协议表 byte5～byte10：状态、步数、速度、编码器。"""
        self._ev_motion_pairs = [
            ("不运动", 0),
            ("松开到堵转", 1),
            ("紧锁到堵转", 2),
            ("松到指定步数", 3),
            ("紧到指定步数", 4),
        ]
        outer = ttk.Frame(parent)
        outer.pack(fill=tk.X, pady=(0, 4))
        g = ttk.LabelFrame(outer, text="轮询发送（byte5～byte10）")
        g.pack(fill=tk.X, pady=2)
        inner = ttk.Frame(g)
        inner.pack(fill=tk.BOTH, padx=6, pady=4)
        self._ev_combo_col(
            inner, "ev_motion", "步进运动状态", self._ev_motion_pairs, 0, label_w=14
        )
        self._ev_spin_col(inner, "ev_steps", "步进运动步数(uint16)", 0, 65535, 0)
        self._ev_spin_col(inner, "ev_speed", "步进速度(uint16)", 0, 65535, 0)
        self._ev_spin_col(inner, "ev_enc", "编码器变化值", 0, 255, 0)

    def _ev_get_combo_int(self, key: str) -> int:
        cb = self._ev_combos[key]
        s = cb.get().strip()
        return int(s.split()[0])

    def _ev_get_spin_int(self, key: str) -> int:
        return int(str(self._ev_spinboxes[key].get()).strip())

    def _ev_set_combo(self, key: str, value: int, pairs: list[tuple[str, int]]) -> None:
        val_to_label = {v: f"{v} {t}" for t, v in pairs}
        cb = self._ev_combos[key]
        if value in val_to_label:
            cb.set(val_to_label[value])
        else:
            t0, v0 = pairs[0]
            cb.set(f"{v0} {t0}")

    def _ev_set_spin(self, key: str, value: int) -> None:
        sp = self._ev_spinboxes[key]
        sp.delete(0, tk.END)
        sp.insert(0, str(value))

    def _electric_vise_frame_from_ui(self) -> bytes:
        return build_electric_vise_send_frame(
            self._ev_get_combo_int("ev_motion"),
            self._ev_get_spin_int("ev_steps"),
            self._ev_get_spin_int("ev_speed"),
            self._ev_get_spin_int("ev_enc"),
        )

    def _electric_vise_generate_and_send(self):
        try:
            frame = self._electric_vise_frame_from_ui()
        except (ValueError, KeyError) as e:
            self.log(f"电动虎钳组帧失败: {e}", level="ERROR")
            return
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_ev_segment_text is not None:
            self.sb_ev_segment_text.delete(1.0, tk.END)
            self.sb_ev_segment_text.insert(tk.END, hex_s + "\n")
        self.send_command(hex_s)
        self.log(f"已生成并发送电动虎钳帧: {hex_s}")

    def _electric_vise_load_params_from_hex(self):
        """从「帧数据」读 14B 轮询发送帧并回填（按轮询发送段布局）。"""
        if self.sb_ev_segment_text is None:
            self.log("帧数据文本框未初始化", level="ERROR")
            return
        t = self.sb_ev_segment_text.get(1.0, tk.END).strip()
        if not t:
            self.log("请先在「帧数据」中粘贴十六进制", level="ERROR")
            return
        try:
            raw = parse_hex_bytes(t)
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != ELECTRIC_VISE_FRAME_SIZE:
            self.log(
                f"须为 {ELECTRIC_VISE_FRAME_SIZE} 字节，当前 {len(raw)}",
                level="ERROR",
            )
            return
        ok, msg = verify_electric_vise_frame(raw)
        if not ok:
            self.log(f"帧未通过校验，仍尝试回填: {msg}", level="ERROR")
        s = raw[2 : 2 + ELECTRIC_VISE_SEGMENT_LEN]
        self._ev_set_combo("ev_motion", min(4, max(0, s[3])), self._ev_motion_pairs)
        steps = (s[4] << 8) | s[5]
        spd = (s[6] << 8) | s[7]
        self._ev_set_spin("ev_steps", min(65535, max(0, steps)))
        self._ev_set_spin("ev_speed", min(65535, max(0, spd)))
        self._ev_set_spin("ev_enc", min(255, max(0, s[8])))
        self.log("已从下方帧数据读回电动虎钳轮询发送参数")

    def _read_electric_vise_hex(self) -> bytes:
        """优先从「帧数据」文本框读十六进制，失败或为空则读「备用发送」。"""
        if self.sb_ev_segment_text is not None:
            t = self.sb_ev_segment_text.get(1.0, tk.END).strip()
            if t:
                return parse_hex_bytes(t)
        if self.sb_ev_raw_var is not None:
            t = (self.sb_ev_raw_var.get() or "").strip()
            if t:
                return parse_hex_bytes(t)
        raise ValueError("请输入十六进制数据")

    def _electric_vise_parse_to_result(self):
        try:
            raw = self._read_electric_vise_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != ELECTRIC_VISE_FRAME_SIZE:
            self.log(
                f"电动虎钳：解析需要 {ELECTRIC_VISE_FRAME_SIZE} 字节帧。",
                level="ERROR",
            )
            return
        kind = (
            self.sb_ev_parse_kind.get()
            if self.sb_ev_parse_kind is not None
            else "轮询发送"
        )
        if kind == "轮询接收":
            text = describe_electric_vise_recv(raw)
            self.log("已解析电动虎钳·轮询接收")
        else:
            text = describe_electric_vise_send(raw)
            self.log("已解析电动虎钳·轮询发送")
        if self.result_text is not None:
            self.parent.insert_test_result_block(self.result_text, text + "\n\n")
            self.result_text.see(tk.END)

    def _electric_vise_fill_example(self):
        kind = (
            self.sb_ev_parse_kind.get()
            if self.sb_ev_parse_kind is not None
            else "轮询发送"
        )
        if kind == "轮询接收":
            frame = build_electric_vise_example_recv()
            label = "接收"
        else:
            frame = build_electric_vise_example_send()
            label = "发送"
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_ev_segment_text is not None:
            self.sb_ev_segment_text.delete(1.0, tk.END)
            self.sb_ev_segment_text.insert(tk.END, hex_s + "\n")
        self.log(f"已填入电动虎钳示例（{label}）: {hex_s}")

    def _electric_vise_send_raw(self):
        raw_data = (
            (self.sb_ev_raw_var.get() if self.sb_ev_raw_var is not None else "") or ""
        ).strip()
        if raw_data:
            self.log(f"发送原始十六进制(电动虎钳页): {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _send_built_frame(self) -> bool:
        """按刀库轮询区参数组帧、写入「发送帧」并下发（与主轴/副控子页行为一致）。"""
        try:
            frame = self._tool_changer_frame_from_ui()
        except (ValueError, KeyError) as e:
            self.log(f"刀库组帧失败: {e}", level="ERROR")
            return False
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_segment_text is not None:
            self.sb_segment_text.delete(1.0, tk.END)
            self.sb_segment_text.insert(tk.END, hex_s + "\n")
        self.send_command(hex_s)
        self.log(f"已生成并发送刀库轮询帧: {hex_s}")
        return True

    def _load_poll_params_from_hex(self):
        """从「发送帧」读入 36B 轮询帧并回填刀库区参数（长度字节 0x21）。"""
        if self.sb_segment_text is None:
            self.log("发送帧文本框未初始化", level="ERROR")
            return
        t = self.sb_segment_text.get(1.0, tk.END).strip()
        if not t:
            self.log("请先在「发送帧」中粘贴十六进制", level="ERROR")
            return
        try:
            raw = parse_hex_bytes(t)
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != POLL_SEND_FRAME_SIZE:
            self.log(
                f"须为 {POLL_SEND_FRAME_SIZE} 字节，当前 {len(raw)}",
                level="ERROR",
            )
            return
        ok, msg = verify_poll_send_frame(raw)
        if not ok:
            self.log(f"帧未通过 CRC 等校验，仍尝试回填: {msg}", level="ERROR")
        data_28 = raw[5:33]  # segment[3:31] → 28 字节数据区
        p = PollSendPayload.from_bytes(data_28)
        self._poll_set_combo("reset", p.reset_servo_zero, self._tc_reset_pairs)
        self._poll_set_combo("door", p.door_switch, self._tc_door_pairs)
        sp_c = ((p.servo_speed_hi & 0xFF) << 8) | (p.servo_speed_lo & 0xFF)
        self._poll_set_spin("sp_speed", min(65535, sp_c))
        for i, attr in enumerate(
            ("light1", "light2", "light3", "light4", "light5"), start=1
        ):
            self._poll_set_combo(
                f"light{i}", getattr(p, attr) & 0xFF, self._tc_light_pairs
            )
        # 界面单格「亮度RFID功率」组帧时映射到 brightness；读回时填亮度
        self._poll_set_spin("rfid_power", p.brightness)
        self._poll_set_spin("tool_slot", p.write_tool_no)
        self._poll_set_spin("rfid_pose", p.angle)
        self._poll_set_spin("tool_type", p.tool_class)
        self._poll_set_spin(
            "tool_diameter_dec", int.from_bytes(bytes(p.tool_diameter), "little")
        )
        self._poll_set_spin(
            "tool_pitch_dec", int.from_bytes(bytes(p.tool_pitch), "little")
        )
        self._poll_set_spin("time_used", p.usage_time)
        self._poll_set_spin("blade_count", p.blade_count)
        self._poll_set_spin("blade_length", p.edge_length)
        self._poll_set_spin("handle_diameter", p.shank_diameter)
        self._poll_set_spin("total_length", p.total_length)
        self.log("已从下方发送帧读回刀库轮询参数")

    def _tc_root(self):
        return getattr(self.parent, "root", self.parent)

    def _tc_set_auto_ui(self, running: bool) -> None:
        st = tk.DISABLED if running else tk.NORMAL
        if getattr(self, "_tc_btn_door", None) is not None:
            self._tc_btn_door.config(state=st)
        if getattr(self, "_tc_btn_light_same", None) is not None:
            self._tc_btn_light_same.config(state=st)
        if getattr(self, "_tc_btn_light_mixed", None) is not None:
            self._tc_btn_light_mixed.config(state=st)
        if getattr(self, "_tc_btn_write_tool", None) is not None:
            self._tc_btn_write_tool.config(state=st)
        if getattr(self, "_tc_btn_door_light", None) is not None:
            self._tc_btn_door_light.config(state=st)

    def _tc_user_stop(self) -> None:
        if self._tc_auto_after_id is not None:
            try:
                self._tc_root().after_cancel(self._tc_auto_after_id)
            except (tk.TclError, ValueError, TypeError):
                pass
        self._tc_auto_after_id = None
        self._tc_door_st = None
        self._tc_light_st = None
        self._tc_write_tool_st = None
        self._tc_door_light_st = None
        self._tc_set_auto_ui(False)
        self.log("刀库自动: 已停止。")

    def _tc_finish_auto(self, msg: str) -> None:
        if self._tc_auto_after_id is not None:
            try:
                self._tc_root().after_cancel(self._tc_auto_after_id)
            except (tk.TclError, ValueError, TypeError):
                pass
        self._tc_auto_after_id = None
        self._tc_door_st = None
        self._tc_light_st = None
        self._tc_write_tool_st = None
        self._tc_door_light_st = None
        self._tc_set_auto_ui(False)
        if msg:
            self.log(msg)

    def _tc_start_door_light_combined_auto(self) -> None:
        """同一步进间隔内：交替开关门 + 按「不同色」灯序变色，每步一次组帧发送。"""
        if (
            self._tc_door_st is not None
            or self._tc_light_st is not None
            or self._tc_write_tool_st is not None
            or self._tc_door_light_st is not None
            or self._tc_auto_after_id is not None
        ):
            self.log("刀库自动: 已有任务在运行，请先停止。", level="ERROR")
            return
        try:
            interval_ms = int((self._tc_var_interval_ms.get() or "500").strip())
            n_pairs = int((self._tc_var_door_pairs.get() or "1").strip())
            n_rounds = int((self._tc_var_light_rounds.get() or "1").strip())
        except ValueError:
            self.log(
                "刀库自动[开关门+灯]: 步进间隔、门次数、5灯轮次须为整数。",
                level="ERROR",
            )
            return
        if not (50 <= interval_ms <= 120000):
            self.log("刀库自动: 步进间隔须在 50~120000 ms。", level="ERROR")
            return
        if not (1 <= n_pairs <= 10000):
            self.log("刀库自动: 完整开→关次数须在 1～10000。", level="ERROR")
            return
        if not (1 <= n_rounds <= 1000):
            self.log("刀库自动: 5灯轮次须在 1～1000。", level="ERROR")
            return
        patterns = _TC_AUTO_LIGHT_PATTERNS_MIXED
        n_pair_sends = 2 * n_pairs
        n_light_sends = n_rounds * len(patterns)
        max_steps = max(n_pair_sends, n_light_sends)
        self._tc_door_light_st = {
            "step": 0,
            "max_steps": max_steps,
            "interval_ms": interval_ms,
            "n_pair_sends": n_pair_sends,
            "patterns": patterns,
        }
        self._tc_set_auto_ui(True)
        self.log(
            f"刀库自动[开关门+变灯色]: 共 {max_steps} 步（门 {n_pair_sends} 次开关发送，"
            f"灯 {n_light_sends} 步不同色轮），间隔 {interval_ms} ms；"
            "每步舵机速度=1000、亮度/RFID功率=20。"
        )
        self._tc_door_light_combined_step()

    def _tc_door_light_combined_step(self) -> None:
        st = self._tc_door_light_st
        if st is None:
            return
        if st["step"] >= st["max_steps"]:
            self._tc_finish_auto("刀库自动[开关门+变灯色]: 已完成。")
            return
        s = st["step"]
        nps = st["n_pair_sends"]
        if s < nps:
            if s % 2 == 0:
                self._poll_set_combo("door", 1, self._tc_door_pairs)
            else:
                self._poll_set_combo("door", 0, self._tc_door_pairs)
        else:
            self._poll_set_combo("door", 0, self._tc_door_pairs)
        self._poll_set_spin("sp_speed", 1000)
        self._poll_set_spin("rfid_power", 20)
        pats = st["patterns"]
        pat = pats[s % len(pats)]
        for i, v in enumerate(pat, start=1):
            self._poll_set_combo(f"light{i}", v, self._tc_light_pairs)
        if not self._send_built_frame():
            self._tc_finish_auto("刀库自动[开关门+变灯色]: 组帧失败，已中止。")
            return
        door_note = (
            "门:开"
            if s < nps and s % 2 == 0
            else ("门:关" if s < nps else "门:关(门序已结束)")
        )
        self.log(
            f"刀库自动[开关门+变灯色]: 第 {s + 1}/{st['max_steps']} 步 {door_note} "
            f"灯1~5={pat}"
        )
        st["step"] += 1
        if st["step"] >= st["max_steps"]:
            self._tc_finish_auto("刀库自动[开关门+变灯色]: 已完成。")
            return
        self._tc_auto_after_id = self._tc_root().after(
            st["interval_ms"], self._tc_door_light_combined_step
        )

    def _tc_randomize_poll_tool_geometry(self) -> None:
        """刀类=1，直径/螺距/刃数/刃长/柄径/总长/使用时间随机（不改门、灯、舵机速度等）。"""
        self._poll_set_spin("tool_type", 1)
        self._poll_set_spin("tool_diameter_dec", random.getrandbits(32))
        self._poll_set_spin("tool_pitch_dec", random.getrandbits(32))
        self._poll_set_spin("blade_count", random.randint(0, 255))
        self._poll_set_spin("blade_length", random.randint(0, 255))
        self._poll_set_spin("handle_diameter", random.randint(0, 255))
        self._poll_set_spin("total_length", random.randint(0, 255))
        self._poll_set_spin("time_used", random.randint(0, 65535))

    def _tc_write_tool_resolve_slot(self, st: dict) -> int:
        mode = st["mode"]
        if mode == "fixed":
            return max(1, min(5, int(st["fixed_slot"])))
        if mode == "poll":
            return (st["step"] % 5) + 1
        return random.randint(1, 5)

    def _tc_start_write_tool_auto(self) -> None:
        if (
            self._tc_door_st is not None
            or self._tc_light_st is not None
            or self._tc_write_tool_st is not None
            or self._tc_door_light_st is not None
            or self._tc_auto_after_id is not None
        ):
            self.log("刀库自动: 已有任务在运行，请先停止。", level="ERROR")
            return
        mode = (self._tc_var_write_tool_mode.get() or "fixed").strip()
        if mode not in ("fixed", "poll", "random"):
            mode = "fixed"
        try:
            interval_ms = int((self._tc_var_interval_ms.get() or "500").strip())
            n_send = int((self._tc_var_write_tool_count.get() or "30").strip())
            fixed_slot = int((self._tc_var_write_tool_fixed_slot.get() or "1").strip())
        except ValueError:
            self.log(
                "刀库自动[写刀]: 步进间隔、发送次数、固定刀号须为整数。",
                level="ERROR",
            )
            return
        if not (50 <= interval_ms <= 120000):
            self.log("刀库自动: 步进间隔须在 50~120000 ms。", level="ERROR")
            return
        if not (1 <= n_send <= 10000):
            self.log("刀库自动[写刀]: 发送次数须在 1～10000。", level="ERROR")
            return
        if mode == "fixed" and not (1 <= fixed_slot <= 5):
            self.log("刀库自动[写刀]: 固定刀号须在 1～5。", level="ERROR")
            return
        fixed_slot = max(1, min(5, fixed_slot))
        self._tc_write_tool_st = {
            "mode": mode,
            "step": 0,
            "max_steps": n_send,
            "interval_ms": interval_ms,
            "fixed_slot": fixed_slot,
        }
        self._tc_set_auto_ui(True)
        mode_cn = {"fixed": "固定刀号", "poll": "轮询1～5", "random": "随机刀号"}[mode]
        self.log(
            f"刀库自动[写刀·{mode_cn}]: 共 {n_send} 次，间隔 {interval_ms} ms；"
            "写入刀号按模式；刀类=1；直径/螺距/刃数/刃长/柄径/总长/使用时间每步随机。"
        )
        self._tc_write_tool_auto_step()

    def _tc_write_tool_auto_step(self) -> None:
        st = self._tc_write_tool_st
        if st is None:
            return
        if st["step"] >= st["max_steps"]:
            self._tc_finish_auto("刀库自动[写刀]: 已完成。")
            return
        slot = self._tc_write_tool_resolve_slot(st)
        self._poll_set_spin("tool_slot", slot)
        self._tc_randomize_poll_tool_geometry()
        if not self._send_built_frame():
            self._tc_finish_auto("刀库自动[写刀]: 组帧失败，已中止。")
            return
        mode_cn = {
            "fixed": "固定刀号",
            "poll": "轮询1～5",
            "random": "随机刀号",
        }[st["mode"]]
        self.log(
            f"刀库自动[写刀·{mode_cn}]: 第 {st['step'] + 1}/{st['max_steps']} 次 "
            f"写入刀号={slot} 刀类=1（几何与使用时间已随机）"
        )
        st["step"] += 1
        if st["step"] >= st["max_steps"]:
            self._tc_finish_auto("刀库自动[写刀]: 已完成。")
            return
        self._tc_auto_after_id = self._tc_root().after(
            st["interval_ms"], self._tc_write_tool_auto_step
        )

    def _tc_start_door_auto(self) -> None:
        if (
            self._tc_door_st is not None
            or self._tc_light_st is not None
            or self._tc_write_tool_st is not None
            or self._tc_door_light_st is not None
            or self._tc_auto_after_id is not None
        ):
            self.log("刀库自动: 已有任务在运行，请先停止。", level="ERROR")
            return
        try:
            interval_ms = int((self._tc_var_interval_ms.get() or "500").strip())
            n_pairs = int((self._tc_var_door_pairs.get() or "1").strip())
        except ValueError:
            self.log("刀库自动: 步进间隔、门次数 须为整数。", level="ERROR")
            return
        if not (50 <= interval_ms <= 120000):
            self.log("刀库自动: 步进间隔须在 50~120000 ms。", level="ERROR")
            return
        if not (1 <= n_pairs <= 10000):
            self.log("刀库自动: 完整开→关次数须在 1~10000。", level="ERROR")
            return
        self._tc_door_st = {
            "phase": 0,
            "cycle": 0,
            "target": n_pairs,
            "interval_ms": interval_ms,
        }
        self._tc_set_auto_ui(True)
        self.log(
            f"刀库自动[开关门]: 开始，共 {n_pairs} 次开→关，间隔 {interval_ms} ms；"
            "每步固定舵机速度=1000。"
        )
        self._tc_door_auto_step()

    def _tc_door_auto_step(self) -> None:
        if self._tc_door_st is None:
            return
        s = self._tc_door_st
        self._poll_set_spin("sp_speed", 1000)
        if s["phase"] == 0:
            self._poll_set_combo("door", 1, self._tc_door_pairs)
            if not self._send_built_frame():
                self._tc_finish_auto("刀库自动[开关门]: 组帧失败，已中止。")
                return
            self.log(
                f"刀库自动[开关门]: 开门 第 {s['cycle'] + 1}/{s['target']} 次"
            )
            s["phase"] = 1
        else:
            self._poll_set_combo("door", 0, self._tc_door_pairs)
            if not self._send_built_frame():
                self._tc_finish_auto("刀库自动[开关门]: 组帧失败，已中止。")
                return
            s["cycle"] += 1
            s["phase"] = 0
            self.log(
                f"刀库自动[开关门]: 关门 已结束第 {s['cycle']}/{s['target']} 次"
            )
            if s["cycle"] >= s["target"]:
                self._tc_finish_auto("刀库自动[开关门]: 已完成。")
                return
        self._tc_auto_after_id = self._tc_root().after(
            s["interval_ms"], self._tc_door_auto_step
        )

    def _tc_start_light_same_auto(self) -> None:
        self._tc_start_light_auto_core(
            _TC_AUTO_LIGHT_PATTERNS_SAME,
            "5灯同色",
        )

    def _tc_start_light_mixed_auto(self) -> None:
        self._tc_start_light_auto_core(
            _TC_AUTO_LIGHT_PATTERNS_MIXED,
            "5灯不同色",
        )

    def _tc_start_light_auto_core(
        self,
        patterns: tuple[tuple[int, int, int, int, int], ...],
        mode_name: str,
    ) -> None:
        if (
            self._tc_door_st is not None
            or self._tc_light_st is not None
            or self._tc_write_tool_st is not None
            or self._tc_door_light_st is not None
            or self._tc_auto_after_id is not None
        ):
            self.log("刀库自动: 已有任务在运行，请先停止。", level="ERROR")
            return
        try:
            interval_ms = int((self._tc_var_interval_ms.get() or "500").strip())
            n_rounds = int((self._tc_var_light_rounds.get() or "1").strip())
        except ValueError:
            self.log("刀库自动: 步进间隔、灯轮次 须为整数。", level="ERROR")
            return
        if not (50 <= interval_ms <= 120000):
            self.log("刀库自动: 步进间隔须在 50~120000 ms。", level="ERROR")
            return
        if not (1 <= n_rounds <= 1000):
            self.log("刀库自动: 5灯轮次须在 1~1000。", level="ERROR")
            return
        max_steps = n_rounds * len(patterns)
        self._tc_light_st = {
            "step": 0,
            "max_steps": max_steps,
            "patterns": patterns,
            "interval_ms": interval_ms,
            "mode_name": mode_name,
        }
        self._tc_set_auto_ui(True)
        per_round = len(patterns)
        self.log(
            f"刀库自动[{mode_name}]: 开始，共 {n_rounds} 轮（{per_round} 步/轮 = {max_steps} 次发送），"
            f"间隔 {interval_ms} ms；每步固定「亮度/RFID功率」= 20（否则灯可能不亮）。"
        )
        self._tc_light_auto_step()

    def _tc_light_auto_step(self) -> None:
        if self._tc_light_st is None:
            return
        s = self._tc_light_st
        if s["step"] >= s["max_steps"]:
            self._tc_finish_auto(f"刀库自动[{s['mode_name']}]: 已完成。")
            return
        pats = s["patterns"]
        n_pat = len(pats)
        pat = pats[s["step"] % n_pat]
        rnd = s["step"] // n_pat + 1
        sub = s["step"] % n_pat + 1
        # 组帧时 RFID 功率须为 20 灯才亮（与界面「亮度/RFID功率」单格一致）
        self._poll_set_spin("rfid_power", 20)
        for i, v in enumerate(pat, start=1):
            self._poll_set_combo(f"light{i}", v, self._tc_light_pairs)
        if not self._send_built_frame():
            self._tc_finish_auto(f"刀库自动[{s['mode_name']}]: 组帧失败，已中止。")
            return
        self.log(
            f"刀库自动[{s['mode_name']}]: 第 {rnd} 轮 第 {sub}/{n_pat} 步 颜色(灯1~5)={pat}"
        )
        s["step"] += 1
        if s["step"] >= s["max_steps"]:
            self._tc_finish_auto(f"刀库自动[{s['mode_name']}]: 已完成。")
            return
        self._tc_auto_after_id = self._tc_root().after(
            s["interval_ms"], self._tc_light_auto_step
        )

    def _send_raw_hex(self):
        """发送原始十六进制"""
        raw_data = self.sb_raw_var.get().strip()
        if raw_data:
            self.log(f"发送原始十六进制: {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _parse_raw_protocol(self):
        """根据协议文档解析「发送帧」或「备用发送」中的十六进制（可能多帧 FE FE…FA）。"""
        try:
            raw = self._read_tool_changer_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        parts: list[str] = []
        n = 0
        for fr in iter_frames(raw):
            n += 1
            parts.append(format_single_board_protocol_detail(fr, n))
        if not parts:
            self.log("未解析到有效 FE FE…FA 帧（请检查长度与 CRC）", level="ERROR")
            return
        block = "\n\n".join(parts)
        self.log("已按单板协议解析数据")
        if self.result_text is not None:
            self.parent.insert_test_result_block(self.result_text, block + "\n\n")
            self.result_text.see(tk.END)
