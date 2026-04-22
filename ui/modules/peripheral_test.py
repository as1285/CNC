import tkinter as tk
from tkinter import ttk

from ui.ui_style import FONT_MONO, PAD_PAGE, text_frame_vertical_scrollbar

class PeripheralTestModule:
    def __init__(self, parent, notebook, send_command, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.log = log
        self.peripheral_notebook = None
        self.result_text = None
        
    def create_peripheral_tab(self):
        """创建外设测试标签页"""
        peripheral_tab = ttk.Frame(self.notebook)
        self.notebook.add(peripheral_tab, text="外设测试")
        
        # 创建左右布局
        content_frame = ttk.Frame(peripheral_tab)
        content_frame.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=PAD_PAGE[1])
        
        # 左侧：测试配置
        left_frame = ttk.Frame(content_frame)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5)
        
        # 创建外设测试的笔记本
        self.peripheral_notebook = ttk.Notebook(left_frame)
        self.peripheral_notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 右侧：测试结果
        right_frame = ttk.LabelFrame(content_frame, text="测试结果", width=400)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5)
        
        rt_outer, self.result_text = text_frame_vertical_scrollbar(
            right_frame, height=30, font=FONT_MONO
        )
        rt_outer.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 刀库测试
        self.create_tool_changer_tab()
        
        # 主轴控制测试
        self.create_spindle_tab()
        
        # 探针测试
        self.create_probe_tab()
        
        # 辅助设备测试
        self.create_auxiliary_tab()
        
        # 运动控制测试
        self.create_motion_tab()
        
        # 手轮测试
        self.create_handwheel_tab()
    
    def create_tool_changer_tab(self):
        """创建刀库测试标签页"""
        tool_changer_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(tool_changer_tab, text="刀库测试")
        
        # 刀库控制
        tool_control_frame = ttk.LabelFrame(tool_changer_tab, text="刀库控制")
        tool_control_frame.pack(padx=10, pady=10, fill=tk.X)
        
        # 换刀
        ttk.Label(tool_control_frame, text="刀号:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.tool_number_var = tk.StringVar(value="1")
        self.tool_number_entry = ttk.Entry(tool_control_frame, textvariable=self.tool_number_var, width=10)
        self.tool_number_entry.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Button(tool_control_frame, text="换刀", command=self.change_tool).grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        
        # 刀库门控制
        ttk.Button(tool_control_frame, text="开门", command=lambda: self.send_command("M117")).grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Button(tool_control_frame, text="关门", command=lambda: self.send_command("M118")).grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 刀库信息
        tool_info_frame = ttk.LabelFrame(tool_changer_tab, text="刀库信息")
        tool_info_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        ttk.Button(tool_info_frame, text="获取刀库信息", command=lambda: self.send_command("$T")).pack(padx=5, pady=5, anchor=tk.W)
        ttk.Button(tool_info_frame, text="读取全部刀信息", command=lambda: self.send_command("$A")).pack(padx=5, pady=5, anchor=tk.W)
        ttk.Button(tool_info_frame, text="重置刀库舵机零位", command=lambda: self.send_command("M123")).pack(padx=5, pady=5, anchor=tk.W)
    
    def create_spindle_tab(self):
        """创建主轴控制测试标签页"""
        spindle_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(spindle_tab, text="主轴控制")
        
        # 主轴控制
        spindle_control_frame = ttk.LabelFrame(spindle_tab, text="主轴控制")
        spindle_control_frame.pack(padx=10, pady=10, fill=tk.X)
        
        # 主轴旋转
        ttk.Label(spindle_control_frame, text="转速:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.spindle_speed_var = tk.StringVar(value="1000")
        self.spindle_speed_entry = ttk.Entry(spindle_control_frame, textvariable=self.spindle_speed_var, width=10)
        self.spindle_speed_entry.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Button(spindle_control_frame, text="正转", command=self.spindle_forward).grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        ttk.Button(spindle_control_frame, text="停止", command=lambda: self.send_command("M05")).grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 主轴风扇控制
        ttk.Label(spindle_control_frame, text="风扇:").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Button(spindle_control_frame, text="左风扇开", command=lambda: self.send_command("M108")).grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        ttk.Button(spindle_control_frame, text="右风扇开", command=lambda: self.send_command("M109")).grid(row=1, column=2, padx=5, pady=5, sticky=tk.W)
        ttk.Button(spindle_control_frame, text="风扇关", command=lambda: self.send_command("M110")).grid(row=1, column=3, padx=5, pady=5, sticky=tk.W)

        # 倍率协议：进给 M200–M215（0xC0–0xCF）、主轴转速倍率 M225–M232（0xD0–0xD7）
        override_frame = ttk.LabelFrame(spindle_tab, text="倍率协议")
        override_frame.pack(padx=10, pady=10, fill=tk.X)

        ttk.Label(override_frame, text="进给倍率 (M200–M215):").grid(
            row=0, column=0, padx=5, pady=(4, 2), sticky=tk.W
        )
        feed_grid = ttk.Frame(override_frame)
        feed_grid.grid(row=1, column=0, sticky=tk.W, padx=5, pady=(0, 6))
        for i, pct in enumerate(range(0, 151, 10)):
            mc = 200 + pct // 10
            r, c = divmod(i, 8)
            ttk.Button(
                feed_grid,
                text=f"{pct}%",
                width=5,
                command=lambda m=mc: self.send_command(f"M{m}"),
            ).grid(row=r, column=c, padx=2, pady=2)

        ttk.Label(override_frame, text="主轴转速倍率 (M225–M232):").grid(
            row=2, column=0, padx=5, pady=(4, 2), sticky=tk.W
        )
        spin_btns = ttk.Frame(override_frame)
        spin_btns.grid(row=3, column=0, sticky=tk.W, padx=5, pady=(0, 4))
        for pct in range(50, 121, 10):
            mc = 225 + (pct - 50) // 10
            ttk.Button(
                spin_btns,
                text=f"{pct}%",
                width=6,
                command=lambda m=mc: self.send_command(f"M{m}"),
            ).pack(side=tk.LEFT, padx=2)

    def create_probe_tab(self):
        """创建探针测试标签页"""
        probe_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(probe_tab, text="探针测试")
        
        # 探针控制
        probe_control_frame = ttk.LabelFrame(probe_tab, text="探针控制")
        probe_control_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(probe_control_frame, text="探针上移", command=lambda: self.send_command("M121")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(probe_control_frame, text="探针下移", command=lambda: self.send_command("M122")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(probe_control_frame, text="对刀", command=lambda: self.send_command("M124")).pack(side=tk.LEFT, padx=5, pady=5)
        
        # 探针使用
        probe_use_frame = ttk.LabelFrame(probe_tab, text="探针使用")
        probe_use_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Label(probe_use_frame, text="探测距离:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.probe_distance_var = tk.StringVar(value="50")
        self.probe_distance_entry = ttk.Entry(probe_use_frame, textvariable=self.probe_distance_var, width=10)
        self.probe_distance_entry.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(probe_use_frame, text="进给速度:").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.probe_feed_var = tk.StringVar(value="100")
        self.probe_feed_entry = ttk.Entry(probe_use_frame, textvariable=self.probe_feed_var, width=10)
        self.probe_feed_entry.grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        ttk.Button(probe_use_frame, text="开始探测", command=self.start_probe).grid(row=0, column=4, padx=5, pady=5, sticky=tk.W)
    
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
    
    def create_handwheel_tab(self):
        """创建手轮测试标签页"""
        handwheel_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(handwheel_tab, text="手轮测试")
        
        # 轴点动控制
        jog_frame = ttk.LabelFrame(handwheel_tab, text="轴点动控制")
        jog_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Label(jog_frame, text="每步距离 (mm):").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.handwheel_jog_step_var = tk.StringVar(value="10")
        self.handwheel_jog_step_entry = ttk.Entry(jog_frame, textvariable=self.handwheel_jog_step_var, width=10)
        self.handwheel_jog_step_entry.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(jog_frame, text="移动速度:").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.handwheel_jog_speed_var = tk.StringVar(value="3000")
        self.handwheel_jog_speed_entry = ttk.Entry(jog_frame, textvariable=self.handwheel_jog_speed_var, width=10)
        self.handwheel_jog_speed_entry.grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 方向按钮
        direction_frame = ttk.Frame(jog_frame)
        direction_frame.grid(row=1, column=0, columnspan=4, padx=5, pady=5, sticky=tk.W)
        
        ttk.Button(direction_frame, text="X+", command=lambda: self.send_command(f"$J=G21G91X{self.handwheel_jog_step_var.get()}Y0Z0F{self.handwheel_jog_speed_var.get()}")).grid(row=0, column=1, padx=2, pady=2)
        ttk.Button(direction_frame, text="Y+", command=lambda: self.send_command(f"$J=G21G91X0Y{self.handwheel_jog_step_var.get()}Z0F{self.handwheel_jog_speed_var.get()}")).grid(row=1, column=2, padx=2, pady=2)
        ttk.Button(direction_frame, text="Z+", command=lambda: self.send_command(f"$J=G21G91X0Y0Z{self.handwheel_jog_step_var.get()}F{self.handwheel_jog_speed_var.get()}")).grid(row=1, column=1, padx=2, pady=2)
        ttk.Button(direction_frame, text="A+", command=lambda: self.send_command(f"$J=G21G91A{self.handwheel_jog_step_var.get()}F{self.handwheel_jog_speed_var.get()}")).grid(row=1, column=0, padx=2, pady=2)
        
        ttk.Button(direction_frame, text="X-", command=lambda: self.send_command(f"$J=G21G91X-{self.handwheel_jog_step_var.get()}Y0Z0F{self.handwheel_jog_speed_var.get()}")).grid(row=2, column=1, padx=2, pady=2)
        ttk.Button(direction_frame, text="Y-", command=lambda: self.send_command(f"$J=G21G91X0Y-{self.handwheel_jog_step_var.get()}Z0F{self.handwheel_jog_speed_var.get()}")).grid(row=1, column=3, padx=2, pady=2)
        ttk.Button(direction_frame, text="Z-", command=lambda: self.send_command(f"$J=G21G91X0Y0Z-{self.handwheel_jog_step_var.get()}F{self.handwheel_jog_speed_var.get()}")).grid(row=3, column=1, padx=2, pady=2)
        ttk.Button(direction_frame, text="A-", command=lambda: self.send_command(f"$J=G21G91A-{self.handwheel_jog_step_var.get()}F{self.handwheel_jog_speed_var.get()}")).grid(row=1, column=4, padx=2, pady=2)
        
        # 功能测试
        function_frame = ttk.LabelFrame(handwheel_tab, text="功能测试")
        function_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(function_frame, text="查询版本号", command=lambda: self.send_command("M144")).pack(side=tk.LEFT, padx=5, pady=5)
    
    def change_tool(self):
        """换刀"""
        tool_number = self.tool_number_var.get()
        if tool_number:
            self.send_command(f"T{tool_number}")
    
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
