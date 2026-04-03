import tkinter as tk
from tkinter import ttk
import tkinter.scrolledtext as scrolledtext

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
        content_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # 左侧：测试配置
        left_frame = ttk.Frame(content_frame)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5)
        
        # 创建外设测试的笔记本
        self.peripheral_notebook = ttk.Notebook(left_frame)
        self.peripheral_notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 右侧：测试结果
        right_frame = ttk.LabelFrame(content_frame, text="测试结果", width=400)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5)
        
        self.result_text = scrolledtext.ScrolledText(right_frame, height=30, font=('Consolas', 10))
        self.result_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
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
        
        # RFID测试
        self.create_rfid_tab()
        
        # 右龙门接口版测试
        self.create_right_gantry_tab()
        
        # 第四轴测试
        self.create_fourth_axis_tab()
        
        # 电动虎钳测试
        self.create_electric_vice_tab()
        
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
        
        # RFID摆臂控制
        ttk.Button(tool_control_frame, text="摆臂内摆", command=lambda: self.send_command("M119")).grid(row=2, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Button(tool_control_frame, text="摆臂外摆", command=lambda: self.send_command("M120")).grid(row=2, column=1, padx=5, pady=5, sticky=tk.W)
        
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
        
        ttk.Label(jog_frame, text="速度:").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        self.jog_speed_var = tk.StringVar(value="100")
        self.jog_speed_entry = ttk.Entry(jog_frame, textvariable=self.jog_speed_var, width=10)
        self.jog_speed_entry.grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Button(jog_frame, text="点动", command=self.jog_move).grid(row=1, column=2, padx=5, pady=5, sticky=tk.W)
        ttk.Button(jog_frame, text="点动停止", command=lambda: self.send_command(chr(0x85))).grid(row=1, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 其他运动控制
        other_motion_frame = ttk.LabelFrame(motion_tab, text="其他运动控制")
        other_motion_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(other_motion_frame, text="回零", command=lambda: self.send_command("$H")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_motion_frame, text="设置零点", command=lambda: self.send_command("G92 X0 Y0 Z0")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_motion_frame, text="设置X零点", command=lambda: self.send_command("G10 L20 P1 X0")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_motion_frame, text="设置Y零点", command=lambda: self.send_command("G10 L20 P1 Y0")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_motion_frame, text="设置Z零点", command=lambda: self.send_command("G10 L20 P1 Z0")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_motion_frame, text="开始手轮", command=lambda: self.send_command(chr(0xB6))).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(other_motion_frame, text="关闭手轮", command=lambda: self.send_command(chr(0xB7))).pack(side=tk.LEFT, padx=5, pady=5)
    
    def create_rfid_tab(self):
        """创建RFID测试标签页"""
        rfid_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(rfid_tab, text="RFID测试")
        
        # RFID控制
        rfid_control_frame = ttk.LabelFrame(rfid_tab, text="RFID控制")
        rfid_control_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(rfid_control_frame, text="移动读取", command=lambda: self.send_command("M127")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(rfid_control_frame, text="读取功率", command=lambda: self.send_command("$SA")).pack(side=tk.LEFT, padx=5, pady=5)
        
        # RFID功率设置
        rfid_power_frame = ttk.LabelFrame(rfid_tab, text="RFID功率设置")
        rfid_power_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Label(rfid_power_frame, text="功率:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.rfid_power_var = tk.StringVar(value="20")
        self.rfid_power_entry = ttk.Entry(rfid_power_frame, textvariable=self.rfid_power_var, width=10)
        self.rfid_power_entry.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Button(rfid_power_frame, text="设置功率", command=self.set_rfid_power).grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
    
    def create_right_gantry_tab(self):
        """创建右龙门接口版测试标签页"""
        right_gantry_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(right_gantry_tab, text="右龙门接口版测试")
        
        # RFID摆臂控制
        arm_control_frame = ttk.LabelFrame(right_gantry_tab, text="RFID摆臂控制")
        arm_control_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(arm_control_frame, text="摆臂内摆", command=lambda: self.send_command("M119")).grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Button(arm_control_frame, text="摆臂外摆", command=lambda: self.send_command("M120")).grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        ttk.Button(arm_control_frame, text="运动到限位", command=lambda: self.send_command("M121")).grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Button(arm_control_frame, text="限位补偿", command=lambda: self.send_command("M122")).grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        # RFID功率设置与读取
        power_frame = ttk.LabelFrame(right_gantry_tab, text="RFID功率设置")
        power_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Label(power_frame, text="功率档位 (1-20):").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.rfid_power_var = tk.StringVar(value="10")
        self.rfid_power_entry = ttk.Entry(power_frame, textvariable=self.rfid_power_var, width=10)
        self.rfid_power_entry.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Button(power_frame, text="设置功率", command=lambda: self.send_command(f"M125 P{self.rfid_power_var.get()}")).grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        ttk.Button(power_frame, text="读取功率", command=lambda: self.send_command("M126")).grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        
        # RFID信息读取
        read_frame = ttk.LabelFrame(right_gantry_tab, text="RFID信息读取")
        read_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Label(read_frame, text="读取次数:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.rfid_read_count_var = tk.StringVar(value="1")
        self.rfid_read_count_entry = ttk.Entry(read_frame, textvariable=self.rfid_read_count_var, width=10)
        self.rfid_read_count_entry.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(read_frame, text="阈值:").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.rfid_threshold_var = tk.StringVar(value="50")
        self.rfid_threshold_entry = ttk.Entry(read_frame, textvariable=self.rfid_threshold_var, width=10)
        self.rfid_threshold_entry.grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        ttk.Button(read_frame, text="读取RFID信息", command=lambda: self.send_command(f"M127 C{self.rfid_read_count_var.get()} T{self.rfid_threshold_var.get()}")).grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Button(read_frame, text="透传模式测试", command=lambda: self.send_command("M128")).grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 步进电机状态查询
        motor_frame = ttk.LabelFrame(right_gantry_tab, text="步进电机状态")
        motor_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(motor_frame, text="查询步进电机状态", command=lambda: self.send_command("M129")).pack(padx=5, pady=5, anchor=tk.W)
        ttk.Button(motor_frame, text="查询版本号", command=lambda: self.send_command("M130")).pack(padx=5, pady=5, anchor=tk.W)

    def create_fourth_axis_tab(self):
        """创建第四轴测试标签页"""
        fourth_axis_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(fourth_axis_tab, text="第四轴测试")
        
        # 状态查询
        status_frame = ttk.LabelFrame(fourth_axis_tab, text="状态查询")
        status_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(status_frame, text="查询电机状态", command=lambda: self.send_command("M133")).pack(padx=5, pady=5, anchor=tk.W)
        ttk.Button(status_frame, text="查询版本号", command=lambda: self.send_command("M134")).pack(padx=5, pady=5, anchor=tk.W)
        ttk.Button(status_frame, text="热插拔测试", command=lambda: self.send_command("M135")).pack(padx=5, pady=5, anchor=tk.W)

    def create_electric_vice_tab(self):
        """创建电动虎钳测试标签页"""
        electric_vice_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(electric_vice_tab, text="电动虎钳测试")
        
        # 虎钳控制
        vice_control_frame = ttk.LabelFrame(electric_vice_tab, text="虎钳控制")
        vice_control_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(vice_control_frame, text="虎钳夹紧", command=lambda: self.send_command("M136")).grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Button(vice_control_frame, text="虎钳松开", command=lambda: self.send_command("M137")).grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        ttk.Button(vice_control_frame, text="堵转保护测试", command=lambda: self.send_command("M138")).grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        
        # 状态查询
        status_frame = ttk.LabelFrame(electric_vice_tab, text="状态查询")
        status_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(status_frame, text="读取报警IO", command=lambda: self.send_command("M139")).pack(padx=5, pady=5, anchor=tk.W)
        ttk.Button(status_frame, text="查询版本号", command=lambda: self.send_command("M140")).pack(padx=5, pady=5, anchor=tk.W)

    def create_handwheel_tab(self):
        """创建手轮测试标签页"""
        handwheel_tab = ttk.Frame(self.peripheral_notebook)
        self.peripheral_notebook.add(handwheel_tab, text="手轮测试")
        
        # 轴点动控制
        jog_frame = ttk.LabelFrame(handwheel_tab, text="轴点动控制")
        jog_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Label(jog_frame, text="每步距离 (mm):").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.jog_step_var = tk.StringVar(value="0.1")
        self.jog_step_entry = ttk.Entry(jog_frame, textvariable=self.jog_step_var, width=10)
        self.jog_step_entry.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(jog_frame, text="移动速度:").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.jog_speed_var = tk.StringVar(value="1000")
        self.jog_speed_entry = ttk.Entry(jog_frame, textvariable=self.jog_speed_var, width=10)
        self.jog_speed_entry.grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 方向按钮
        direction_frame = ttk.Frame(jog_frame)
        direction_frame.grid(row=1, column=0, columnspan=4, padx=5, pady=5, sticky=tk.W)
        
        ttk.Button(direction_frame, text="X+", command=lambda: self.send_command(f"$J=G21G91X{self.jog_step_var.get()}Y0Z0F{self.jog_speed_var.get()}")).grid(row=0, column=1, padx=2, pady=2)
        ttk.Button(direction_frame, text="Y+", command=lambda: self.send_command(f"$J=G21G91X0Y{self.jog_step_var.get()}Z0F{self.jog_speed_var.get()}")).grid(row=1, column=2, padx=2, pady=2)
        ttk.Button(direction_frame, text="Z+", command=lambda: self.send_command(f"$J=G21G91X0Y0Z{self.jog_step_var.get()}F{self.jog_speed_var.get()}")).grid(row=1, column=1, padx=2, pady=2)
        ttk.Button(direction_frame, text="A+", command=lambda: self.send_command(f"$J=G21G91A{self.jog_step_var.get()}F{self.jog_speed_var.get()}")).grid(row=1, column=0, padx=2, pady=2)
        
        ttk.Button(direction_frame, text="X-", command=lambda: self.send_command(f"$J=G21G91X-{self.jog_step_var.get()}Y0Z0F{self.jog_speed_var.get()}")).grid(row=2, column=1, padx=2, pady=2)
        ttk.Button(direction_frame, text="Y-", command=lambda: self.send_command(f"$J=G21G91X0Y-{self.jog_step_var.get()}Z0F{self.jog_speed_var.get()}")).grid(row=1, column=3, padx=2, pady=2)
        ttk.Button(direction_frame, text="Z-", command=lambda: self.send_command(f"$J=G21G91X0Y0Z-{self.jog_step_var.get()}F{self.jog_speed_var.get()}")).grid(row=3, column=1, padx=2, pady=2)
        ttk.Button(direction_frame, text="A-", command=lambda: self.send_command(f"$J=G21G91A-{self.jog_step_var.get()}F{self.jog_speed_var.get()}")).grid(row=1, column=4, padx=2, pady=2)
        
        # 功能测试
        function_frame = ttk.LabelFrame(handwheel_tab, text="功能测试")
        function_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(function_frame, text="分中功能测试", command=lambda: self.send_command("M141")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(function_frame, text="屏幕显示测试", command=lambda: self.send_command("M142")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(function_frame, text="自动锁定测试", command=lambda: self.send_command("M143")).pack(side=tk.LEFT, padx=5, pady=5)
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
        """点动移动"""
        x = self.jog_x_var.get()
        y = self.jog_y_var.get()
        z = self.jog_z_var.get()
        speed = self.jog_speed_var.get()
        if x and y and z and speed:
            self.send_command(f"$J=G21G91X{x}Y{y}Z{z}F{speed}")
    
    def set_rfid_power(self):
        """设置RFID功率"""
        power = self.rfid_power_var.get()
        if power:
            self.send_command(f"$46={power}")
    
    def _parse_frame(self, frame_data, frame_type):
        """解析帧数据（支持多条指令）"""
        if not frame_data:
            self.result_text.insert(tk.END, "解析失败: 数据为空\n")
            return
        
        # 显示原始输入数据
        hex_frame = ' '.join(f'{b:02X}' for b in frame_data)
        self.result_text.insert(tk.END, f"{frame_type} (十六进制):\n{hex_frame}\n\n")
        
        # 寻找所有FE FE开头的指令
        index = 0
        frame_count = 0
        while index < len(frame_data):
            # 寻找FE FE帧头
            if index + 1 < len(frame_data) and frame_data[index] == 0xFE and frame_data[index + 1] == 0xFE:
                frame_count += 1
                self.result_text.insert(tk.END, f"\n=== 指令 {frame_count} ===\n")
                
                # 提取帧数据
                frame_start = index
                
                # 检查最小帧长度
                if index + 8 >= len(frame_data):
                    self.result_text.insert(tk.END, "解析失败: 帧长度不足\n")
                    index += 2  # 跳过当前FE FE
                    continue
                
                # 提取各个字段
                message_id = frame_data[index + 2]
                sequence = frame_data[index + 3]
                payload_length = frame_data[index + 4]
                
                # 计算期望的帧长度
                expected_length = 8 + payload_length
                
                # 检查帧长度
                if index + expected_length > len(frame_data):
                    self.result_text.insert(tk.END, "解析失败: 帧长度不足\n")
                    index += 2  # 跳过当前FE FE
                    continue
                
                # 提取完整帧
                frame = frame_data[index:index+expected_length]
                payload = frame[5:5+payload_length]
                # 大端字节序处理CRC（与发送时保持一致）
                crc_received = (frame[5+payload_length] << 8) | frame[5+payload_length+1]
                frame_tail = frame[5+payload_length+2]
                
                # 验证帧尾
                if frame_tail == 0xFA:
                    # 计算CRC
                    from utils.crc_utils import calculate_crc
                    frame_to_crc = frame[0:5+payload_length]
                    crc_calculated = calculate_crc(frame_to_crc)
                    
                    # 验证CRC
                    crc_valid = (crc_received == crc_calculated)
                    
                    # 解析消息类型
                    message_type = "未知"
                    if message_id == 0x01:
                        message_type = "队列消息"
                    elif message_id == 0x02:
                        message_type = "队列消息成功响应"
                    elif message_id == 0x03:
                        message_type = "队列消息失败响应"
                    elif message_id == 0x04:
                        message_type = "实时消息"
                    elif message_id == 0x05:
                        message_type = "实时消息响应"
                    elif message_id == 0x06:
                        message_type = "状态上报"
                    
                    # 解析错误码
                    error_code = ""
                    error_message = ""
                    if payload_length > 0:
                        error_code_value = payload[0]
                        if error_code_value == 0x00:
                            error_message = "一切正常"
                        elif error_code_value == 0x01:
                            error_message = "CRC校验失败"
                        elif error_code_value == 0x02:
                            error_message = "队列缓冲区满"
                        elif error_code_value == 0x03:
                            error_message = "消息序号错误"
                        elif error_code_value == 0x04:
                            error_message = "载荷超出255字节"
                        elif error_code_value == 0x05:
                            error_message = "帧尾丢失"
                        elif error_code_value == 0x06:
                            error_message = "载荷长度错误"
                        elif error_code_value == 0x07:
                            error_message = "消息类型错误"
                        error_code = f"0x{error_code_value:02X} ({error_message})"
                    
                    # 显示解析结果
                    self.result_text.insert(tk.END, "解析结果:\n")
                    self.result_text.insert(tk.END, f"帧头: FE FE\n")
                    self.result_text.insert(tk.END, f"消息ID: 0x{message_id:02X} ({message_type})\n")
                    self.result_text.insert(tk.END, f"消息序号: 0x{sequence:02X}\n")
                    self.result_text.insert(tk.END, f"载荷长度: {payload_length}\n")
                    
                    # 先显示载荷数据
                    payload_str = ""
                    try:
                        payload_str = payload.decode('utf-8')
                        # 检查是否为可打印字符
                        if all(32 <= ord(c) <= 126 or c in '\r\n\t' for c in payload_str):
                            self.result_text.insert(tk.END, f"载荷: {payload_str}\n")
                        else:
                            # 不可打印字符，显示为十六进制
                            hex_str = ' '.join(f'{b:02X}' for b in payload)
                            self.result_text.insert(tk.END, f"载荷 (十六进制): {hex_str}\n")
                    except:
                        # 解码失败，显示为十六进制
                        hex_str = ' '.join(f'{b:02X}' for b in payload)
                        self.result_text.insert(tk.END, f"载荷 (十六进制): {hex_str}\n")
                    
                    # 解析载荷数据中的告警信息和状态信息
                    try:
                        if payload_str:
                            # 解析告警信息
                            if payload_str.startswith('Alarm:') or payload_str.startswith('error:'):
                                alarm_code_map = {
                                    '0': '手动急停或硬急停松开后',
                                    '1': '硬限位已触发。机器位置可能因突然停机而丢失。强烈建议重新归零。',
                                    '2': '软限位报警。G代码运动目标超出机器行程。机器位置保留。报警可以安全解锁。',
                                    '3': '循环中止，运动中复位。机器位置可能因突然停止而丢失。强烈建议重新归位。',
                                    '4': '探针在探测开始时就已经被触发',
                                    '5': '超过探测距离后还没探测到',
                                    '6': '回零过程中被重置',
                                    '7': '回零过程中门被打开(当前系统没有)',
                                    '8': '回零时已经在限位上',
                                    '9': '超过回零距离后还没找到限位',
                                    '10': '硬急停按下',
                                    '11': '电机报警',
                                    '12': '主轴通信异常',
                                    '13': '刀库异常',
                                    '14': '装卸刀报警',
                                    '15': '对刀仪异常',
                                    '16': '刀库舵机超时',
                                    '17': '队列清理超时',
                                    '18': 'RFID读取',
                                    '19': 'RFID写入',
                                    '20': 'RFID翻转超时',
                                    '21': '探针升降超时'
                                }
                                alarm_num = payload_str.split(':')[1].strip()
                                if alarm_num in alarm_code_map:
                                    if payload_str.startswith('Alarm:'):
                                        self.result_text.insert(tk.END, f"告警解释: {alarm_code_map[alarm_num]}\n")
                                    else:
                                        self.result_text.insert(tk.END, f"错误解释: {alarm_code_map[alarm_num]}\n")
                            # 解析状态信息
                            elif payload_str in ['Ready', 'Moving', 'Pause', 'Homing']:
                                status_map = {
                                    'Ready': '空闲',
                                    'Moving': '加工',
                                    'Pause': '暂停',
                                    'Homing': '回零'
                                }
                                if payload_str in status_map:
                                    self.result_text.insert(tk.END, f"状态解释: {status_map[payload_str]}\n")
                    except:
                        pass
                    
                    # 解析外设协议
                    if message_id == 0x01:  # 刀库相关指令/副控制器指令（3月3日前）
                        # 检查命令码判断是刀库还是副控制器
                        if payload and payload[0] in [0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11]:
                            self._parse_sub_controller_command(payload, payload_length)
                        else:
                            self._parse_tool_changer_command(payload, payload_length)
                    elif message_id == 0x02:  # 右龙门接口版指令
                        self._parse_right_gantry_command(payload, payload_length)
                    elif message_id == 0x03:  # 主轴末端板指令
                        self._parse_spindle_end_command(payload, payload_length)
                    elif message_id == 0x04:  # 第四轴指令
                        self._parse_fourth_axis_command(payload, payload_length)
                    elif message_id == 0x05:  # 电动虎钳指令
                        self._parse_electric_vise_command(payload, payload_length)
                    elif message_id == 0x06:  # 右龙门接口版响应/副控制器指令（3月3日后）
                        # 检查命令码判断是右龙门还是副控制器
                        if payload and payload[0] in [0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11]:
                            self._parse_sub_controller_command(payload, payload_length)
                        else:
                            self._parse_right_gantry_response(payload, payload_length)
                    elif message_id == 0x07:  # 主轴末端板响应
                        self._parse_spindle_end_response(payload, payload_length)
                    elif message_id == 0x08:  # 第四轴响应
                        self._parse_fourth_axis_response(payload, payload_length)
                    elif message_id == 0x09:  # 电动虎钳响应
                        self._parse_electric_vise_response(payload, payload_length)
                    elif message_id == 0x0A:  # 实时消息响应
                        self._parse_realtime_response(payload, payload_length)
                    # 副控制器响应（根据命令码判断）
                    elif payload and payload[0] in [0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11]:
                        self._parse_sub_controller_response(payload, payload_length)
                    else:
                        # 其他指令解析
                        try:
                            payload_str = payload.decode('utf-8')
                            # 解析错误码
                            if payload_str.startswith('error:'):
                                error_code_map = {
                                    '1': '没有找到预期的命令字母，G代码字由一个字母和一个值组成。',
                                    '2': '数字格式错误，缺少预期的G代码字值或数值格式无效。',
                                    '3': 'Invalid statement，Grbl ‘$’ 系统命令未被识别或支持。',
                                    '8': 'Not idle，Grbl ‘$’ 命令不能使用，除非 Grbl 是 IDLE。确保工作期间的平稳运行。',
                                    '9': 'G-code lock，G-code指令在报警或点动状态下被锁定。',
                                    '20': '不支持的命令，在块中发现不支持或无效的g代码命令。'
                                }
                                error_num = payload_str.split(':')[1].strip()
                                if error_num in error_code_map:
                                    self.result_text.insert(tk.END, f"错误解释: {error_code_map[error_num]}\n")
                            # 解析报警码
                            elif payload_str.startswith('Alarm:'):
                                alarm_code_map = {
                                    '0': '手动急停或硬急停松开后',
                                    '1': '硬限位已触发。机器位置可能因突然停机而丢失。强烈建议重新归零。',
                                    '2': '软限位报警。G代码运动目标超出机器行程。机器位置保留。报警可以安全解锁。',
                                    '3': '循环中止，运动中复位。机器位置可能因突然停止而丢失。强烈建议重新归位。',
                                    '4': '探针在探测开始时就已经被触发',
                                    '5': '超过探测距离后还没探测到',
                                    '6': '回零过程中被重置',
                                    '7': '回零过程中门被打开(当前系统没有)',
                                    '8': '回零时已经在限位上',
                                    '9': '超过回零距离后还没找到限位',
                                    '10': '硬急停按下',
                                    '11': '电机报警',
                                    '12': '主轴通信异常',
                                    '13': '刀库异常',
                                    '14': '装卸刀报警',
                                    '15': '对刀仪异常',
                                    '16': '刀库舵机超时',
                                    '17': '队列清理超时',
                                    '18': 'RFID读取',
                                    '19': 'RFID写入',
                                    '20': 'RFID翻转超时',
                                    '21': '探针升降超时'
                                }
                                alarm_num = payload_str.split(':')[1].strip()
                                if alarm_num in alarm_code_map:
                                    self.result_text.insert(tk.END, f"报警解释: {alarm_code_map[alarm_num]}\n")
                            # 解析状态信息
                            elif payload_str in ['Ready', 'Moving', 'Pause', 'Homing']:
                                status_map = {
                                    'Ready': '空闲',
                                    'Moving': '加工',
                                    'Pause': '暂停',
                                    'Homing': '回零'
                                }
                                if payload_str in status_map:
                                    self.result_text.insert(tk.END, f"状态解释: {status_map[payload_str]}\n")
                        except:
                            pass
                    
                    # 显示CRC校验结果
                    self.result_text.insert(tk.END, f"CRC接收值: 0x{crc_received:04X}\n")
                    self.result_text.insert(tk.END, f"CRC计算值: 0x{crc_calculated:04X}\n")
                    self.result_text.insert(tk.END, f"CRC校验: {'通过' if crc_valid else '失败'}\n")
                    self.result_text.insert(tk.END, f"帧尾: 0x{frame_tail:02X} (正确)\n")
                    if payload_length > 0:
                        self.result_text.insert(tk.END, f"错误码: {error_code}\n")
                    
                    # 移动到下一个帧
                    index += expected_length
                else:
                    # 帧尾错误
                    self.result_text.insert(tk.END, "解析失败: 帧尾错误\n")
                    index += 2  # 跳过当前FE FE
                    continue
            else:
                # 跳过非FE FE开头的字节
                index += 1
        
        if frame_count == 0:
            self.result_text.insert(tk.END, "解析失败: 未找到FE FE开头的指令\n")
    
    def _parse_tool_changer_command(self, payload, payload_length):
        """解析刀库相关指令"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 刀库指令\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体命令
        if cmd == 0x01:
            # 控制刀库舵机转指定电位值
            if len(content) >= 2:
                position_high = content[0]
                position_low = content[1]
                position = (position_high << 8) | position_low
                self.result_text.insert(tk.END, f"功能: 控制刀库舵机转指定电位值\n")
                self.result_text.insert(tk.END, f"舵机位置: {position} (0x{position_high:02X}{position_low:02X})\n")
        elif cmd == 0x02:
            # 读取刀库舵机的电位值
            if len(content) >= 2:
                position_high = content[0]
                position_low = content[1]
                position = (position_high << 8) | position_low
                self.result_text.insert(tk.END, f"功能: 读取刀库舵机的电位值\n")
                self.result_text.insert(tk.END, f"当前电位值: {position} (0x{position_high:02X}{position_low:02X})\n")
                if position == 0:
                    self.result_text.insert(tk.END, "说明: 未接舵机\n")
        elif cmd == 0x03:
            # 重置舵机零位
            self.result_text.insert(tk.END, f"功能: 重置舵机零位\n")
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, "状态: 重置成功\n")
        elif cmd == 0x04:
            # 控制刀库LED灯
            if len(content) >= 15:
                leds = []
                for i in range(5):
                    g = content[i*3]
                    r = content[i*3+1]
                    b = content[i*3+2]
                    leds.append(f"灯{i+1}: G={g}, R={r}, B={b}")
                self.result_text.insert(tk.END, f"功能: 控制刀库LED灯\n")
                for led in leds:
                    self.result_text.insert(tk.END, f"{led}\n")
                if len(content) >= 16 and content[15] == 0x01:
                    self.result_text.insert(tk.END, "状态: 设置成功\n")
        elif cmd == 0x05:
            # 控制刀库舵机转指定电位值(带速度)
            if len(content) >= 4:
                position_high = content[0]
                position_low = content[1]
                speed_high = content[2]
                speed_low = content[3]
                position = (position_high << 8) | position_low
                speed = (speed_high << 8) | speed_low
                self.result_text.insert(tk.END, f"功能: 控制刀库舵机转指定电位值(带速度)\n")
                self.result_text.insert(tk.END, f"舵机位置: {position} (0x{position_high:02X}{position_low:02X})\n")
                self.result_text.insert(tk.END, f"舵机速度: {speed} (0x{speed_high:02X}{speed_low:02X})\n")
        elif cmd == 0x06:
            # 空指令（用于检测是否有刀库）
            self.result_text.insert(tk.END, f"功能: 空指令（用于检测是否有刀库）\n")
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, "状态: 检测到刀库\n")
        elif cmd == 0x07:
            # 舵机+灯光+RFID功率设置
            if len(content) >= 12:
                reset_zero = content[0]
                position_high = content[1]
                position_low = content[2]
                speed_high = content[3]
                speed_low = content[4]
                led1 = content[5]
                led2 = content[6]
                led3 = content[7]
                led4 = content[8]
                led5 = content[9]
                brightness = content[10]
                rfid_power = content[11]
                
                position = (position_high << 8) | position_low
                speed = (speed_high << 8) | speed_low
                
                led_colors = {
                    0: "不亮",
                    1: "绿",
                    2: "红",
                    3: "蓝",
                    4: "白"
                }
                
                self.result_text.insert(tk.END, f"功能: 舵机+灯光+RFID功率设置\n")
                self.result_text.insert(tk.END, f"重置舵机零位: {'校准' if reset_zero == 1 else '不校准'}\n")
                self.result_text.insert(tk.END, f"舵机位置: {position} (0x{position_high:02X}{position_low:02X})\n")
                self.result_text.insert(tk.END, f"舵机速度: {speed} (0x{speed_high:02X}{speed_low:02X})\n")
                self.result_text.insert(tk.END, f"灯1颜色: {led_colors.get(led1, '未知')}\n")
                self.result_text.insert(tk.END, f"灯2颜色: {led_colors.get(led2, '未知')}\n")
                self.result_text.insert(tk.END, f"灯3颜色: {led_colors.get(led3, '未知')}\n")
                self.result_text.insert(tk.END, f"灯4颜色: {led_colors.get(led4, '未知')}\n")
                self.result_text.insert(tk.END, f"灯5颜色: {led_colors.get(led5, '未知')}\n")
                self.result_text.insert(tk.END, f"亮度: {brightness}\n")
                self.result_text.insert(tk.END, f"RFID功率: {rfid_power}\n")
        elif cmd == 0x08:
            # RFID读取指令
            if len(content) >= 3:
                antenna = content[0]
                read_count = content[1]
                threshold = content[2]
                self.result_text.insert(tk.END, f"功能: RFID读取指令\n")
                self.result_text.insert(tk.END, f"天线通道: {antenna}\n")
                self.result_text.insert(tk.END, f"读取次数: {read_count}\n")
                self.result_text.insert(tk.END, f"读取阈值: {threshold}\n")
        elif cmd == 0x09:
            # RFID写入指令
            if len(content) >= 9:
                tool_type = content[0]
                angle = content[1]
                diameter = content[2]
                pitch = content[3]
                blade_count = content[4]
                blade_length = content[5]
                handle_diameter = content[6]
                total_length = content[7]
                usage_time = content[8]
                
                self.result_text.insert(tk.END, f"功能: RFID写入指令\n")
                self.result_text.insert(tk.END, f"刀类: {tool_type}\n")
                self.result_text.insert(tk.END, f"角度: {angle}\n")
                self.result_text.insert(tk.END, f"刀具直径: {diameter}\n")
                self.result_text.insert(tk.END, f"刀具螺距: {pitch}\n")
                self.result_text.insert(tk.END, f"刀刃数: {blade_count}\n")
                self.result_text.insert(tk.END, f"刃长: {blade_length}\n")
                self.result_text.insert(tk.END, f"刀柄直径: {handle_diameter}\n")
                self.result_text.insert(tk.END, f"总长: {total_length}\n")
                self.result_text.insert(tk.END, f"使用时间: {usage_time}\n")
    
    def _parse_right_gantry_command(self, payload, payload_length):
        """解析右龙门接口版指令"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 右龙门接口版指令\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体命令
        if cmd == 0x01:
            # RFID步进翻转控制
            if len(content) >= 3:
                direction = content[0]
                speed_high = content[1]
                speed_low = content[2]
                speed = (speed_high << 8) | speed_low
                direction_str = "顺时针" if direction == 1 else "逆时针"
                self.result_text.insert(tk.END, f"功能: RFID步进翻转控制\n")
                self.result_text.insert(tk.END, f"方向: {direction_str}\n")
                self.result_text.insert(tk.END, f"速度: {speed} (0x{speed_high:02X}{speed_low:02X})\n")
        elif cmd == 0x02:
            # RFID步进翻转指定位置控制
            if len(content) >= 5:
                direction = content[0]
                distance_high = content[1]
                distance_low = content[2]
                speed_high = content[3]
                speed_low = content[4]
                distance = (distance_high << 8) | distance_low
                speed = (speed_high << 8) | speed_low
                direction_str = "外" if direction == 1 else "里"
                self.result_text.insert(tk.END, f"功能: RFID步进翻转指定位置控制\n")
                self.result_text.insert(tk.END, f"相对运动方向: {direction_str}\n")
                self.result_text.insert(tk.END, f"相对运动距离: {distance} (0x{distance_high:02X}{distance_low:02X})\n")
                self.result_text.insert(tk.END, f"速度: {speed} (0x{speed_high:02X}{speed_low:02X})\n")
        elif cmd == 0x03:
            # 电磁铁开关
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 电磁铁开关\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x04:
            # RFID读取
            if len(content) >= 2:
                read_count = content[0]
                threshold = content[1]
                self.result_text.insert(tk.END, f"功能: RFID读取\n")
                self.result_text.insert(tk.END, f"读取次数: {read_count}\n")
                self.result_text.insert(tk.END, f"读取阈值: {threshold}\n")
                self.result_text.insert(tk.END, f"说明: 没读到全返回0，将每次读到的数据储存起来，保留读到最多的值\n")
        elif cmd == 0x05:
            # 读取RFID功率
            self.result_text.insert(tk.END, f"功能: 读取RFID功率\n")
            self.result_text.insert(tk.END, f"说明: 没接RFID时，功率返回0\n")
        elif cmd == 0x06:
            # 设置RFID功率
            if len(content) >= 1:
                power = content[0]
                self.result_text.insert(tk.END, f"功能: 设置RFID功率\n")
                self.result_text.insert(tk.END, f"功率: {power}\n")
        elif cmd == 0x07:
            # 与RFID通信
            self.result_text.insert(tk.END, f"功能: 与RFID通信\n")
            self.result_text.insert(tk.END, f"说明: 收到的内容发送给RFID，把RFID返回的内容发送回来\n")
            if len(content) > 0:
                hex_str = ' '.join(f'{b:02X}' for b in content)
                self.result_text.insert(tk.END, f"通信内容 (十六进制): {hex_str}\n")
        elif cmd == 0x08:
            # 查询电机是否在运动
            self.result_text.insert(tk.END, f"功能: 查询电机是否在运动\n")
        elif cmd == 0x09:
            # 空指令（用于检测通信）
            self.result_text.insert(tk.END, f"功能: 空指令（用于检测通信）\n")
        elif cmd == 0x0A:
            # OTA升级
            if len(content) >= 1 and content[0] == 0xBB:
                self.result_text.insert(tk.END, f"功能: OTA升级\n")
                self.result_text.insert(tk.END, f"升级参数: 0xBB\n")
    
    def _parse_realtime_response(self, payload, payload_length):
        """解析实时消息响应"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 实时消息响应\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体响应
        if cmd == 0x01:
            # 控制刀库舵机转指定电位值响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 控制刀库舵机转指定电位值响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x02:
            # 读取刀库舵机的电位值响应
            if len(content) >= 2:
                position_high = content[0]
                position_low = content[1]
                position = (position_high << 8) | position_low
                self.result_text.insert(tk.END, f"功能: 读取刀库舵机的电位值响应\n")
                self.result_text.insert(tk.END, f"当前电位值: {position} (0x{position_high:02X}{position_low:02X})\n")
        elif cmd == 0x03:
            # 重置舵机零位响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 重置舵机零位响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x04:
            # 控制刀库LED灯响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 控制刀库LED灯响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x05:
            # 控制刀库舵机转指定电位值(带速度)响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 控制刀库舵机转指定电位值(带速度)响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x06:
            # 空指令响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 空指令响应\n")
                self.result_text.insert(tk.END, f"状态: 检测到刀库\n")
        elif cmd == 0x07:
            # 舵机+灯光+RFID功率设置响应
            if len(content) >= 7:
                position_high = content[0]
                position_low = content[1]
                status = content[2]
                rfid_power = content[3]
                version1 = content[4]
                version2 = content[5]
                version3 = content[6]
                
                position = (position_high << 8) | position_low
                
                self.result_text.insert(tk.END, f"功能: 舵机+灯光+RFID功率设置响应\n")
                self.result_text.insert(tk.END, f"当前舵机位置: {position} (0x{position_high:02X}{position_low:02X})\n")
                self.result_text.insert(tk.END, f"舵机状态码: {status}\n")
                self.result_text.insert(tk.END, f"当前RFID功率: {rfid_power}\n")
                self.result_text.insert(tk.END, f"版本号: {version1}.{version2}.{version3}\n")
        elif cmd == 0x08:
            # RFID读取指令响应
            if len(content) >= 16:
                tool_type = content[0]
                angle = content[1]
                diameter = (content[2] << 24) | (content[3] << 16) | (content[4] << 8) | content[5]
                pitch = (content[6] << 24) | (content[7] << 16) | (content[8] << 8) | content[9]
                blade_count = content[10]
                blade_length = content[11]
                handle_diameter = content[12]
                total_length = content[13]
                usage_time = (content[14] << 8) | content[15]
                
                self.result_text.insert(tk.END, f"功能: RFID读取指令响应\n")
                self.result_text.insert(tk.END, f"刀类: {tool_type}\n")
                self.result_text.insert(tk.END, f"角度: {angle}\n")
                self.result_text.insert(tk.END, f"刀具直径: {diameter}\n")
                self.result_text.insert(tk.END, f"刀具螺距: {pitch}\n")
                self.result_text.insert(tk.END, f"刀刃数: {blade_count}\n")
                self.result_text.insert(tk.END, f"刃长: {blade_length}\n")
                self.result_text.insert(tk.END, f"刀柄直径: {handle_diameter}\n")
                self.result_text.insert(tk.END, f"总长: {total_length}\n")
                self.result_text.insert(tk.END, f"使用时间: {usage_time}\n")
    
    def _parse_right_gantry_response(self, payload, payload_length):
        """解析右龙门接口版响应"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 右龙门接口版响应\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体响应
        if cmd == 0x01:
            # RFID步进翻转控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: RFID步进翻转控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x02:
            # RFID步进翻转指定位置控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: RFID步进翻转指定位置控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x03:
            # 电磁铁开关响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 电磁铁开关响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x04:
            # RFID读取响应
            if len(content) >= 16:
                tool_type = content[0]
                angle = content[1]
                diameter = (content[2] << 24) | (content[3] << 16) | (content[4] << 8) | content[5]
                pitch = (content[6] << 24) | (content[7] << 16) | (content[8] << 8) | content[9]
                blade_count = content[10]
                blade_length = content[11]
                handle_diameter = content[12]
                total_length = content[13]
                usage_time = (content[14] << 8) | content[15]
                
                self.result_text.insert(tk.END, f"功能: RFID读取响应\n")
                self.result_text.insert(tk.END, f"刀类: {tool_type}\n")
                self.result_text.insert(tk.END, f"角度: {angle}\n")
                self.result_text.insert(tk.END, f"刀具直径: {diameter}\n")
                self.result_text.insert(tk.END, f"刀具螺距: {pitch}\n")
                self.result_text.insert(tk.END, f"刀刃数: {blade_count}\n")
                self.result_text.insert(tk.END, f"刃长: {blade_length}\n")
                self.result_text.insert(tk.END, f"刀柄直径: {handle_diameter}\n")
                self.result_text.insert(tk.END, f"总长: {total_length}\n")
                self.result_text.insert(tk.END, f"使用时间: {usage_time}\n")
        elif cmd == 0x05:
            # 读取RFID功率响应
            if len(content) >= 1:
                power = content[0]
                self.result_text.insert(tk.END, f"功能: 读取RFID功率响应\n")
                self.result_text.insert(tk.END, f"当前功率: {power}\n")
                if power == 0:
                    self.result_text.insert(tk.END, "说明: 未接RFID\n")
        elif cmd == 0x06:
            # 设置RFID功率响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 设置RFID功率响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x07:
            # 与RFID通信响应
            self.result_text.insert(tk.END, f"功能: 与RFID通信响应\n")
            if len(content) > 0:
                hex_str = ' '.join(f'{b:02X}' for b in content)
                self.result_text.insert(tk.END, f"通信内容 (十六进制): {hex_str}\n")
        elif cmd == 0x08:
            # 查询电机是否在运动响应
            if len(content) >= 1:
                state = content[0]
                state_str = "运动中" if state == 1 else "未运动"
                self.result_text.insert(tk.END, f"功能: 查询电机是否在运动响应\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x09:
            # 空指令响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 空指令响应\n")
                self.result_text.insert(tk.END, f"状态: 通信正常\n")
    
    def _parse_spindle_end_command(self, payload, payload_length):
        """解析主轴末端板指令"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 主轴末端板指令\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体命令
        if cmd == 0x01:
            # 探针步进升降控制
            if len(content) >= 3:
                direction = content[0]
                speed_high = content[1]
                speed_low = content[2]
                speed = (speed_high << 8) | speed_low
                direction_str = "降" if direction == 1 else "升"
                self.result_text.insert(tk.END, f"功能: 探针步进升降控制\n")
                self.result_text.insert(tk.END, f"方向: {direction_str}\n")
                self.result_text.insert(tk.END, f"速度: {speed} (0x{speed_high:02X}{speed_low:02X})\n")
        elif cmd == 0x02:
            # 探针步进升降指定位置控制
            if len(content) >= 5:
                direction = content[0]
                distance_high = content[1]
                distance_low = content[2]
                speed_high = content[3]
                speed_low = content[4]
                distance = (distance_high << 8) | distance_low
                speed = (speed_high << 8) | speed_low
                direction_str = "降" if direction == 1 else "升"
                self.result_text.insert(tk.END, f"功能: 探针步进升降指定位置控制\n")
                self.result_text.insert(tk.END, f"相对运动方向: {direction_str}\n")
                self.result_text.insert(tk.END, f"相对运动距离: {distance} (0x{distance_high:02X}{distance_low:02X})\n")
                self.result_text.insert(tk.END, f"速度: {speed} (0x{speed_high:02X}{speed_low:02X})\n")
        elif cmd == 0x03:
            # 激光器控制
            if len(content) >= 1:
                pwm = content[0]
                self.result_text.insert(tk.END, f"功能: 激光器控制\n")
                self.result_text.insert(tk.END, f"激光器PWM输出值: {pwm} (0~255)\n")
        elif cmd == 0x04:
            # 主轴灯光控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 主轴灯光控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x05:
            # 激光测距开关
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 激光测距开关\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
                self.result_text.insert(tk.END, f"说明: 打开后一直读取\n")
        elif cmd == 0x06:
            # 机器状态读取
            self.result_text.insert(tk.END, f"功能: 机器状态读取\n")
            self.result_text.insert(tk.END, f"说明: 激光器没开返回0，温度传感器异常返回0\n")
        elif cmd == 0x07:
            # 查询电机是否在运动
            self.result_text.insert(tk.END, f"功能: 查询电机是否在运动\n")
        elif cmd == 0x08:
            # 空指令（用于检测通信）
            self.result_text.insert(tk.END, f"功能: 空指令（用于检测通信）\n")
        elif cmd == 0x0A:
            # OTA升级
            if len(content) >= 1 and content[0] == 0xBB:
                self.result_text.insert(tk.END, f"功能: OTA升级\n")
                self.result_text.insert(tk.END, f"升级参数: 0xBB\n")
    
    def _parse_spindle_end_response(self, payload, payload_length):
        """解析主轴末端板响应"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 主轴末端板响应\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体响应
        if cmd == 0x01:
            # 探针步进升降控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 探针步进升降控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x02:
            # 探针步进升降指定位置控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 探针步进升降指定位置控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x03:
            # 激光器控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 激光器控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x04:
            # 主轴灯光控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 主轴灯光控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x05:
            # 激光测距开关响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 激光测距开关响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x06:
            # 机器状态读取响应
            if len(content) >= 8:
                brush_detect = content[0]
                spindle_temp = content[1]
                left_fan_temp = content[2]
                right_fan_temp = content[3]
                # 激光测距浮点型 (4字节)
                laser_distance = (content[4] << 24) | (content[5] << 16) | (content[6] << 8) | content[7]
                
                self.result_text.insert(tk.END, f"功能: 机器状态读取响应\n")
                self.result_text.insert(tk.END, f"毛刷脱落检测: {'正常' if brush_detect == 0 else '脱落'}\n")
                self.result_text.insert(tk.END, f"主轴温度传感器: {spindle_temp}°C\n")
                self.result_text.insert(tk.END, f"左风扇温度传感器: {left_fan_temp}°C\n")
                self.result_text.insert(tk.END, f"右风扇温度传感器: {right_fan_temp}°C\n")
                self.result_text.insert(tk.END, f"激光测距: {laser_distance}\n")
                if all(b == 0 for b in content):
                    self.result_text.insert(tk.END, "说明: 全返回00\n")
        elif cmd == 0x07:
            # 查询电机是否在运动响应
            if len(content) >= 1:
                state = content[0]
                state_str = "运动中" if state == 1 else "未运动"
                self.result_text.insert(tk.END, f"功能: 查询电机是否在运动响应\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x08:
            # 空指令响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 空指令响应\n")
                self.result_text.insert(tk.END, f"状态: 通信正常\n")
    
    def _parse_fourth_axis_command(self, payload, payload_length):
        """解析第四轴指令"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 第四轴指令\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体命令
        if cmd == 0x01:
            # 空指令（用于检测是否有第四轴）
            self.result_text.insert(tk.END, f"功能: 空指令（用于检测是否有第四轴）\n")
            if len(content) >= 1:
                state = content[0]
                state_str = "使能" if state == 1 else "失能"
                self.result_text.insert(tk.END, f"步进使能控制: {state_str}\n")
    
    def _parse_fourth_axis_response(self, payload, payload_length):
        """解析第四轴响应"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 第四轴响应\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体响应
        if cmd == 0x01:
            # 空指令响应
            if len(content) == 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 空指令响应\n")
                self.result_text.insert(tk.END, f"状态: 检测到第四轴\n")
            elif len(content) >= 4:
                # 轮询数据发送（步进使能控制）响应
                alarm = content[0]
                version1 = content[1]
                version2 = content[2]
                version3 = content[3]
                
                self.result_text.insert(tk.END, f"功能: 轮询数据发送（步进使能控制）响应\n")
                self.result_text.insert(tk.END, f"电机是否报警: {'报警' if alarm == 1 else '正常'}\n")
                self.result_text.insert(tk.END, f"版本号: {version1}.{version2}.{version3}\n")
    
    def _parse_electric_vise_command(self, payload, payload_length):
        """解析电动虎钳指令"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 电动虎钳指令\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体命令
        if cmd == 0x01:
            # 虎钳控制
            if len(content) >= 1:
                control = content[0]
                control_str = "松" if control == 1 else "紧" if control == 0 else "停"
                self.result_text.insert(tk.END, f"功能: 虎钳控制\n")
                self.result_text.insert(tk.END, f"控制: {control_str}\n")
                self.result_text.insert(tk.END, f"说明: 运动到堵转保护、收到停止指令后停止\n")
        elif cmd == 0x02:
            # 虎钳正负转
            if len(content) >= 5:
                direction = content[0]
                distance_high = content[1]
                distance_low = content[2]
                speed_high = content[3]
                speed_low = content[4]
                distance = (distance_high << 8) | distance_low
                speed = (speed_high << 8) | speed_low
                direction_str = "开" if direction == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 虎钳正负转\n")
                self.result_text.insert(tk.END, f"相对运动方向: {direction_str}\n")
                self.result_text.insert(tk.END, f"相对运动距离: {distance} (0x{distance_high:02X}{distance_low:02X})\n")
                self.result_text.insert(tk.END, f"速度: {speed} (0x{speed_high:02X}{speed_low:02X})\n")
                self.result_text.insert(tk.END, f"说明: 控制正负转、如果堵转则不动\n")
        elif cmd == 0x03:
            # 空指令（用于检测是否有虎钳）
            self.result_text.insert(tk.END, f"功能: 空指令（用于检测是否有虎钳）\n")
    
    def _parse_electric_vise_response(self, payload, payload_length):
        """解析电动虎钳响应"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 电动虎钳响应\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体响应
        if cmd == 0x01:
            # 虎钳控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 虎钳控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
            elif len(content) >= 4:
                # 轮询数据发送（步进运动控制）响应
                moving = content[0]
                version1 = content[1]
                version2 = content[2]
                version3 = content[3]
                
                self.result_text.insert(tk.END, f"功能: 轮询数据发送（步进运动控制）响应\n")
                self.result_text.insert(tk.END, f"电机是否在运动: {'是' if moving == 1 else '否'}\n")
                self.result_text.insert(tk.END, f"版本号: {version1}.{version2}.{version3}\n")
        elif cmd == 0x02:
            # 虎钳正负转响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 虎钳正负转响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x03:
            # 空指令响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 空指令响应\n")
                self.result_text.insert(tk.END, f"状态: 检测到虎钳\n")
    
    def _parse_sub_controller_command(self, payload, payload_length):
        """解析副控制器指令"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 副控制器指令\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体命令
        if cmd == 0x01:
            # 状态指示灯控制(全色)
            if len(content) >= 3:
                g = content[0]
                r = content[1]
                b = content[2]
                self.result_text.insert(tk.END, f"功能: 状态指示灯控制(全色)\n")
                self.result_text.insert(tk.END, f"颜色: G={g}, R={r}, B={b}\n")
                self.result_text.insert(tk.END, f"说明: 点亮160个灯珠，颜色都一样\n")
        elif cmd == 0x02:
            # 状态指示灯控制(双色)
            if len(content) >= 8:
                light1_count = content[0]
                light1_g = content[1]
                light1_r = content[2]
                light1_b = content[3]
                light2_count = content[4]
                light2_g = content[5]
                light2_r = content[6]
                light2_b = content[7]
                self.result_text.insert(tk.END, f"功能: 状态指示灯控制(双色)\n")
                self.result_text.insert(tk.END, f"灯1: 数量={light1_count}, 颜色=G={light1_g}, R={light1_r}, B={light1_b}\n")
                self.result_text.insert(tk.END, f"灯2: 数量={light2_count}, 颜色=G={light2_g}, R={light2_r}, B={light2_b}\n")
        elif cmd == 0x03:
            # 照明灯控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 照明灯控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x04:
            # 喷雾电磁阀控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 喷雾电磁阀控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x05:
            # 真空吸盘电磁阀控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 真空吸盘电磁阀控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x06:
            # 空气净化风扇控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 空气净化风扇控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x07:
            # 主轴左风扇控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 主轴左风扇控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x08:
            # 主轴右风扇控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 主轴右风扇控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x09:
            # 左水箱电磁阀控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 左水箱电磁阀控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x0A:
            # 右水箱电磁阀控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 右水箱电磁阀控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x0B:
            # 前吹渣电磁阀控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 前吹渣电磁阀控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x0C:
            # 中吹渣电磁阀控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 中吹渣电磁阀控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x0D:
            # 后吹渣电磁阀控制
            if len(content) >= 1:
                state = content[0]
                state_str = "开" if state == 1 else "关"
                self.result_text.insert(tk.END, f"功能: 后吹渣电磁阀控制\n")
                self.result_text.insert(tk.END, f"状态: {state_str}\n")
        elif cmd == 0x0E:
            # 机器状态读取
            self.result_text.insert(tk.END, f"功能: 机器状态读取\n")
        elif cmd == 0x0F:
            # 空指令（用于检测通信）
            self.result_text.insert(tk.END, f"功能: 空指令（用于检测通信）\n")
        elif cmd == 0x10:
            # 吹渣控制
            if len(content) >= 1:
                control = content[0]
                control_str = "全关" if control == 0 else "前开" if control == 1 else "中开" if control == 2 else "后开"
                self.result_text.insert(tk.END, f"功能: 吹渣控制\n")
                self.result_text.insert(tk.END, f"控制: {control_str}\n")
                self.result_text.insert(tk.END, f"说明: 其中一个开的时候要把其他的都关了\n")
        elif cmd == 0x11:
            # 水箱电磁阀控制
            if len(content) >= 1:
                control = content[0]
                control_str = "全关" if control == 0 else "左开" if control == 1 else "右开"
                self.result_text.insert(tk.END, f"功能: 水箱电磁阀控制\n")
                self.result_text.insert(tk.END, f"控制: {control_str}\n")
                self.result_text.insert(tk.END, f"说明: 其中一个开的时候要把其他的都关了\n")
        elif cmd == 0x0A:
            # OTA升级
            if len(content) >= 1 and content[0] == 0xBB:
                self.result_text.insert(tk.END, f"功能: OTA升级\n")
                self.result_text.insert(tk.END, f"升级参数: 0xBB\n")
    
    def _parse_sub_controller_response(self, payload, payload_length):
        """解析副控制器响应"""
        if payload_length == 0:
            return
        
        cmd = payload[0]
        content = payload[1:]
        
        self.result_text.insert(tk.END, f"指令类型: 副控制器响应\n")
        self.result_text.insert(tk.END, f"命令码: 0x{cmd:02X}\n")
        
        # 解析具体响应
        if cmd == 0x01:
            # 状态指示灯控制(全色)响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 状态指示灯控制(全色)响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
            elif len(content) >= 4:
                # 轮询数据发送（灯光+电磁阀控制）响应
                status = content[0]
                version1 = content[1]
                version2 = content[2]
                version3 = content[3]
                
                door_open = (status & 0x01) != 0
                drawer_open = (status & 0x02) != 0
                left_level = (status & 0x04) != 0
                right_level = (status & 0x08) != 0
                
                self.result_text.insert(tk.END, f"功能: 轮询数据发送（灯光+电磁阀控制）响应\n")
                self.result_text.insert(tk.END, f"开门检测状态: {'开' if door_open else '关'}\n")
                self.result_text.insert(tk.END, f"抽屉拉出检测: {'开' if drawer_open else '关'}\n")
                self.result_text.insert(tk.END, f"液位检测左: {'有水' if left_level else '没水'}\n")
                self.result_text.insert(tk.END, f"液位检测右: {'有水' if right_level else '没水'}\n")
                self.result_text.insert(tk.END, f"版本号: {version1}.{version2}.{version3}\n")
        elif cmd == 0x02:
            # 状态指示灯控制(双色)响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 状态指示灯控制(双色)响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x03:
            # 照明灯控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 照明灯控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x04:
            # 喷雾电磁阀控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 喷雾电磁阀控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x05:
            # 真空吸盘电磁阀控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 真空吸盘电磁阀控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x06:
            # 空气净化风扇控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 空气净化风扇控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x07:
            # 主轴左风扇控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 主轴左风扇控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x08:
            # 主轴右风扇控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 主轴右风扇控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x09:
            # 左水箱电磁阀控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 左水箱电磁阀控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x0A:
            # 右水箱电磁阀控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 右水箱电磁阀控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x0B:
            # 前吹渣电磁阀控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 前吹渣电磁阀控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x0C:
            # 中吹渣电磁阀控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 中吹渣电磁阀控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x0D:
            # 后吹渣电磁阀控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 后吹渣电磁阀控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x0E:
            # 机器状态读取响应
            if len(content) >= 4:
                door_open = content[0]
                drawer_open = content[1]
                left_level = content[2]
                right_level = content[3]
                
                self.result_text.insert(tk.END, f"功能: 机器状态读取响应\n")
                self.result_text.insert(tk.END, f"开门检测状态: {'开' if door_open == 1 else '关'}\n")
                self.result_text.insert(tk.END, f"抽屉拉出检测: {'开' if drawer_open == 1 else '关'}\n")
                self.result_text.insert(tk.END, f"液位检测左: {'有水' if left_level == 1 else '没水'}\n")
                self.result_text.insert(tk.END, f"液位检测右: {'有水' if right_level == 1 else '没水'}\n")
        elif cmd == 0x0F:
            # 空指令响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 空指令响应\n")
                self.result_text.insert(tk.END, f"状态: 通信正常\n")
        elif cmd == 0x10:
            # 吹渣控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 吹渣控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
        elif cmd == 0x11:
            # 水箱电磁阀控制响应
            if len(content) >= 1 and content[0] == 0x01:
                self.result_text.insert(tk.END, f"功能: 水箱电磁阀控制响应\n")
                self.result_text.insert(tk.END, f"状态: 成功\n")
