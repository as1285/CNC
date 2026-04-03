import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox, filedialog
import threading
import time
import sys
import os
import csv
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from utils.crc_utils import calculate_crc

# 添加项目根目录到Python模块搜索路径
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from core.serial_communication import SerialCommunication
from config.config import COMMON_COMMANDS, DEFAULT_BAUDRATE
from config.config_manager import ConfigManager
from ui.modules.peripheral_test import PeripheralTestModule

class MainWindow:
    def __init__(self, root):
        self.root = root
        
        # 初始化配置管理器
        self.config_manager = ConfigManager()
        
        # 获取UI配置
        ui_config = self.config_manager.get_ui_config()
        self.root.title(ui_config.get("window_title", "CNC4.0 串口测试工具"))
        self.root.geometry(ui_config.get("window_geometry", "1200x800"))
        
        # 设置窗口图标（如果有）
        try:
            icon_path = os.path.join(os.path.dirname(__file__), "..", "icon.ico")
            if os.path.exists(icon_path):
                self.root.iconbitmap(icon_path)
        except:
            pass
        
        # 设置窗口最小尺寸
        self.root.minsize(800, 600)
        
        # 主题相关
        self.current_theme = ui_config.get("theme", "light")
        self.theme_config = self.config_manager.get_theme_config(self.current_theme)
        self.setup_theme()
        
        # 绑定窗口大小变化事件
        self.root.bind('<Configure>', self.on_window_resize)
        
        # 绑定窗口关闭事件
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        
        # 绑定快捷键
        self.bind_shortcuts()
        
        # 初始化串口通信
        self.serial_comm = SerialCommunication()
        # 设置日志回调函数
        self.serial_comm.set_log_callback(self.log)
        
        # 初始化线程池，根据CPU核心数动态调整
        import concurrent.futures
        import multiprocessing
        # 获取CPU核心数
        cpu_count = multiprocessing.cpu_count()
        # 根据CPU核心数设置线程池大小，一般为核心数的1-2倍
        max_workers = max(4, min(cpu_count * 2, 16))  # 最少4个，最多16个
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)
        

        
        # 日志队列，用于异步处理日志更新
        import queue
        self.log_queue = queue.Queue()
        self.log_max_length = 1000
        # 日志批处理参数
        self.log_batch_size = 20  # 每批处理的日志数量
        self.log_batch_interval = 0.05  # 批处理间隔（秒）
        # 启动日志处理线程
        self.log_thread = threading.Thread(target=self._process_log_queue)
        self.log_thread.daemon = True
        self.log_thread.start()
        
        # 当前测试用例文件路径
        self.current_test_file = os.path.join(os.getcwd(), "主控固件的测试用例.xlsx")
        
        # 创建标签页
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        
        # 创建首页标签页（模仿串口调试助手）
        self.create_home_tab()
        
        # 创建串口配置标签页
        self.create_serial_tab()
        

        

        

        
        # 创建日志标签页
        self.create_log_tab()
        

        
        # 初始化各个测试模块
        self.init_test_modules()
        
        # 创建菜单栏
        self.menu_bar = tk.Menu(self.root)
        self.root.config(menu=self.menu_bar)
        
        # 创建工具菜单
        tool_menu = tk.Menu(self.menu_bar, tearoff=0)
        self.menu_bar.add_cascade(label="工具", menu=tool_menu)
        tool_menu.add_command(label="切换主题", command=self.switch_theme)
        tool_menu.add_separator()
        tool_menu.add_command(label="退出", command=self.root.quit)
        
        # 创建状态栏
        self.status_var = tk.StringVar()
        self.status_var.set("未连接")
        self.status_bar = tk.Label(self.root, textvariable=self.status_var, bd=1, relief=tk.SUNKEN, anchor=tk.W)
        self.status_bar.pack(side=tk.BOTTOM, fill=tk.X)
        
        # 自动搜索并连接串口
        self.auto_connect_serial()

    def auto_connect_serial(self):
        """自动搜索并连接串口"""
        try:
            # 刷新串口列表
            ports = self.serial_comm.get_available_ports()
            self.port_combo['values'] = ports
            
            # 检查是否有可用串口
            if ports:
                # 选择第一个串口
                port = ports[0]
                self.port_var.set(port)
                
                # 获取当前配置
                baudrate = int(self.baudrate_var.get())
                data_bits = int(self.data_bits_var.get())
                stop_bits = float(self.stop_bits_var.get())
                parity = self.parity_var.get()[0]
                flow_control = self.flow_control_var.get()
                timeout = float(self.timeout_var.get())
                
                # 尝试连接
                success, message = self.serial_comm.connect(port, baudrate, data_bits, stop_bits, parity, flow_control, timeout)
                if success:
                    self.connect_button.config(text="断开")
                    self.status_var.set(f"已连接到 {port}")
                    self.log(f"自动连接串口: {message}")
                else:
                    self.log(f"自动连接串口失败: {message}")
            else:
                self.log("未找到可用串口")
        except Exception as e:
            self.log(f"自动连接串口异常: {str(e)}")

    def create_main_control_test_tab(self):
        """创建主控测试标签页"""
        main_control_tab = ttk.Frame(self.notebook)
        self.notebook.add(main_control_tab, text="主控测试")
        
        # 创建左右布局
        content_frame = ttk.Frame(main_control_tab)
        content_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # 左侧：测试配置和结果
        left_frame = ttk.Frame(content_frame)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5)
        
        # 添加滚动条
        canvas = tk.Canvas(left_frame)
        scrollbar = ttk.Scrollbar(left_frame, orient=tk.VERTICAL, command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor=tk.NW)
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # 测试配置
        config_frame = ttk.LabelFrame(scrollable_frame, text="测试配置")
        config_frame.pack(padx=10, pady=10, fill=tk.X)
        
        # 消息类型选择
        ttk.Label(config_frame, text="消息类型:").grid(row=0, column=0, padx=10, pady=5, sticky=tk.W)
        self.main_control_message_type_var = tk.StringVar(value="队列消息")
        # 使用单选按钮替代下拉框
        message_type_frame = ttk.Frame(config_frame)
        message_type_frame.grid(row=0, column=1, padx=10, pady=5, sticky=tk.W)
        ttk.Radiobutton(message_type_frame, text="队列消息", variable=self.main_control_message_type_var, value="队列消息").pack(side=tk.LEFT, padx=5)
        ttk.Radiobutton(message_type_frame, text="实时消息", variable=self.main_control_message_type_var, value="实时消息").pack(side=tk.LEFT, padx=5)
        
        # 载荷数据
        ttk.Label(config_frame, text="载荷数据:").grid(row=1, column=0, padx=10, pady=5, sticky=tk.NW)
        self.main_control_payload_var = tk.StringVar(value="$X")
        # 改为多行文本框
        payload_text = tk.Text(config_frame, height=5, width=30)
        payload_text.grid(row=1, column=1, padx=10, pady=5, sticky=tk.W)
        payload_text.insert(tk.END, "$X")
        self.main_control_payload_text = payload_text
        
        # 序号设置
        ttk.Label(config_frame, text="队列消息序号 (十六进制):").grid(row=2, column=0, padx=10, pady=5, sticky=tk.W)
        self.queue_sequence_var = tk.StringVar(value="0")
        queue_sequence_entry = ttk.Entry(config_frame, textvariable=self.queue_sequence_var, width=10)
        queue_sequence_entry.grid(row=2, column=1, padx=10, pady=5, sticky=tk.W)
        
        ttk.Label(config_frame, text="实时消息序号 (十六进制):").grid(row=3, column=0, padx=10, pady=5, sticky=tk.W)
        self.real_time_sequence_var = tk.StringVar(value="0")
        real_time_sequence_entry = ttk.Entry(config_frame, textvariable=self.real_time_sequence_var, width=10)
        real_time_sequence_entry.grid(row=3, column=1, padx=10, pady=5, sticky=tk.W)
        
        # 输入十六进制指令
        ttk.Label(config_frame, text="输入指令:").grid(row=4, column=0, padx=10, pady=5, sticky=tk.W)
        self.main_control_input_var = tk.StringVar(value="FE FE 01 00 02 24 58 28 2F FA")
        input_entry = ttk.Entry(config_frame, textvariable=self.main_control_input_var, width=30)
        input_entry.grid(row=4, column=1, padx=10, pady=5, sticky=tk.W)
        # 发送输入指令按钮
        ttk.Button(config_frame, text="发送指令", command=self.send_main_control_input_command).grid(row=4, column=2, padx=5, pady=5, sticky=tk.W)
        # CRC校验按钮
        ttk.Button(config_frame, text="CRC校验", command=self.check_input_crc).grid(row=4, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 操作按钮
        button_frame = ttk.Frame(scrollable_frame)
        button_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(button_frame, text="生成协议指令", command=self.generate_main_control_protocol, style="Accent.TButton").pack(side=tk.LEFT, padx=5)

        ttk.Button(button_frame, text="批量发送", command=self.batch_send_payloads, style="Accent.TButton").pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="解析输入指令", command=self.parse_main_control_input).pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="测试CRC校验", command=self.test_main_control_crc).pack(side=tk.LEFT, padx=5)
        
        # 急停按钮
        ttk.Button(button_frame, text="急停", command=self.emergency_stop, style="Accent.TButton").pack(side=tk.LEFT, padx=5)
        
        # 解锁和回零按钮
        ttk.Button(button_frame, text="解锁", command=self.unlock_machine, style="Accent.TButton").pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="回零", command=self.home_machine, style="Accent.TButton").pack(side=tk.LEFT, padx=5)
        
        # 测试结果
        result_frame = ttk.LabelFrame(scrollable_frame, text="测试结果")
        result_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        self.main_control_result_text = scrolledtext.ScrolledText(result_frame, height=30, font=('Consolas', 10))
        self.main_control_result_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 右侧：协议定义文档
        right_frame = ttk.LabelFrame(content_frame, text="协议定义", width=250)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=False, padx=5)
        
        # 创建表格
        columns = ("command", "function", "response")
        tree = ttk.Treeview(right_frame, columns=columns, show="headings")
        
        # 设置字体大小
        style = ttk.Style()
        style.configure("Treeview", font=('Consolas', 8))
        style.configure("Treeview.Heading", font=('Consolas', 8, 'bold'))
        
        # 设置列标题
        tree.heading("command", text="发送指令")
        tree.heading("function", text="功能")
        tree.heading("response", text="返回")
        
        # 设置列宽
        tree.column("command", width=80)
        tree.column("function", width=70)
        tree.column("response", width=120, minwidth=100)
        
        # 添加滚动条
        scrollbar = ttk.Scrollbar(right_frame, orient=tk.VERTICAL, command=tree.yview)
        tree.configure(yscroll=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        tree.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 协议定义数据
        protocol_data = [
            ("G1 X10", "移动", ""),
            ("T+刀号", "换刀", ""),
            ("M124", "对刀", "beforeTool:换刀前刀号    nowTool：换刀后刀号"),
            ("(0x18)", "急停", "[MSG:Please unlock]"),
            ("$X", "解锁", "[MSG:Caution: Unlocked]"),
            ("$H", "回零", ""),
            ("M03 S+转速", "主轴旋转+转速", ""),
            ("M05", "主轴停止转动", ""),
            ("$J=G21G91X{移动位置}Y{移动位置}Z{移动位置}F{移动速度}", "点动(增量，单位mm)", ""),
            ("(0x85)", "点动停止", ""),
            ("G10 L20 P1 X0", "设置工件坐标x零点", "0"),
            ("G10 L20 P1 Y0", "设置工件坐标y零点", ""),
            ("G10 L20 P1 Z0", "设置工件坐标z零点", ""),
            ("G10 L2 P1 X0", "手轮x分中", ""),
            ("G10 L2 P1 Y0", "手轮y分中", ""),
            ("G10 L2 P1 Z0", "手轮z分中", ""),
            ("!(0x21)", "加工中暂停", ""),
            ("~(0x7E)", "加工暂停后开始", ""),
            ("?(0x3F)", "获取机器信息", "<Ready|MPos:-162.000,-109.500,-95.000,0.000|WPos:0.000,0.000,0.000,0.000|LD:12.22|T:1|F:30|ST:0|LFT:0|RFT:0|LW:0|RW:0|R:0|TD:0|D:0|DR:0|C:0|L:0|AF:0|H:1|SF:0|FB:0|S:3000|M:5|G:54|Bf:35,255|FS:0,0| Ln: 111>"),
            ("", "", "使用|分隔，1:机器状态，MPos：机械坐标，WPos:工件坐标，LS:激光是否开启,LD:激光测距数据,T:当前刀号(int)，F:进给速度(int)，ST:主轴温度(float)，LFT:左风扇温度(float)，RFT:右风扇温度(float)，LW:左水箱(bool)，RW:右水箱(bool)，R: 是否正在执行Gcode(bool)，TD:刀库门开关状态(bool)，D：防护门状态(bool)，DR: 抽屉拉出检测(bool)，C：喷洒状态(int)，L：照明灯开关状态(bool)，AF：空气过滤开关状态(bool) ，H：是否回过零点(bool), SF: 主轴风扇开启状态(int:1左风扇开、2右风扇开，0两个关)，FB: 吹渣风扇状态 ,S:主轴转速(int)，M:主轴状态(3正转，4反转，5不转)，G：当前工件坐标系(int)，Bf：内存缓冲区与串口缓冲区剩余大小，FS：实际进给与主轴速度，Ln:当前执行行数，"),
            ("G53 G90 G0 Z-10\nG54 G90 G0 X0 Y0\nG54 G90 G0 Z10", "工件回零", ""),
            ("$T", "获取刀库信息", "[14:12:21.073]收←◆$210=2.000\n$211=0.000\n$212=0.000\n$213=-1.000\n$214=10.000\n$215=10.000\n$216=-1.000\n$217=20.000\n$218=20.000\n$219=-1.000\n$220=30.000\n$221=30.000\n$222=-1.000\n$223=40.000\n$224=40.000\n$225=-1.000\n$226=50.000\n$227=50.000\n$228=-1.000\n$229=60.000\n$230=60.000\n$231=-1.000\n$232=70.000\n$233=70.000\n$234=-1.000\n$235=80.000\n$236=80.000\nok"),
            ("（案例，210对应获取刀库信息的数值）$210=新坐标", "更新刀具坐标", ""),
            ("G38.2 G91 Z-50 F100", "探针使用", "[探针:x值,y值,z值,A值:是否探测成功,对刀高度]"),
            ("$200=1", "更改刀号", ""),
            ("G10 L20 P1 A0", "A0清零", ""),
            ("$HA", "A轴回零", ""),
            ("M102(0xA2)", "空气净化风扇开启", ""),
            ("M103(0xA3)", "空气净化风扇关闭", ""),
            ("M138(0xA4)", "照明灯开启", ""),
            ("M139(0xA5)", "照明灯关闭", ""),
            ("M117", "刀库门开启", ""),
            ("M118", "刀库门开启关", ""),
            ("M7(0xB8)", "左喷洒1开", ""),
            ("M8(0xB9)", "右喷洒2开", ""),
            ("M9(0xBA)", "喷洒关", ""),
            ("$BS", "gcode开始", ""),
            ("$BE", "gcode结束", ""),
            ("$LE", "激光扫描结束", ""),
            ("$A", "读取全部刀信息", "格式：{toolData:[[刀类型,角度,直径,螺距,刀刃数，刃长，刀柄直径，刀具总长，刀具使用时间(单位min)]，[刀类型,角度,直径,螺距,刀刃数，刃长，刀柄直径，刀具总长，刀具使用时间(单位min)]，......]}"),
            ("M127", "移动读取", "{tool1:[刀类型,角度,直径,螺距,刀刃数，刃长，刀柄直径，刀具总长，刀具使用时间(单位min)]}"),
            ("$V", "获取版本号", "[version:1.0.1]"),
            ("M108(0xA8)", "主轴左风扇开启", ""),
            ("M109(0xAA)", "主轴右风扇开启", ""),
            ("M110(0xA9)", "主轴风扇关闭", ""),
            ("M104(0xB0)", "前吹渣开", ""),
            ("M105(0xB1)", "中吹渣开", ""),
            ("M106(0xB2)", "后吹渣开", ""),
            ("M107(0xB3)", "吹渣关", ""),
            ("M125(0xAB)", "真空吸盘开启", ""),
            ("M126(0xAC)", "真空吸盘关闭", ""),
            ("0xB4", "描边激光开启", ""),
            ("0xB5", "描边激光关", ""),
            ("0xB6", "开始手轮", ""),
            ("0xB7", "关闭手轮", ""),
            ("M119", "RFID摆臂内摆", ""),
            ("M120", "RFID摆臂外摆", ""),
            ("M121", "探针上移", ""),
            ("M122", "探针下移", ""),
            ("$#", "获取工件坐标系和刀具偏移参数、探针参数", ""),
            ("$W", "重置对刀零点", ""),
            ("$RST=*", "系统参数重置", ""),
            ("$SA", "读RFID功率", ""),
            ("M123", "重置刀库舵机零位", ""),
            ("$$", "机器参数", ""),
        ]
        
        # 填充数据
        for item in protocol_data:
            tree.insert("", tk.END, values=item)
        
        # 添加复制功能
        def copy_selected():
            try:
                selected_items = tree.selection()
                if selected_items:
                    item = selected_items[0]
                    values = tree.item(item, "values")
                    # 复制发送指令列
                    import pyperclip
                    pyperclip.copy(values[0])
                    # 显示复制成功提示
                    self.log("已复制选中的指令到剪贴板")
            except Exception as e:
                self.log(f"复制失败: {str(e)}", "ERROR")
        
        # 创建右键菜单
        menu = tk.Menu(right_frame, tearoff=0)
        menu.add_command(label="复制指令", command=copy_selected)
        
        # 绑定右键菜单
        def show_menu(event):
            item = tree.identify_row(event.y)
            if item:
                tree.selection_set(item)
                menu.post(event.x_root, event.y_root)
        
        tree.bind("<Button-3>", show_menu)
        
        # 允许选择单元格并复制
        tree.bind("<Control-c>", lambda e: copy_selected())
        
        # 允许双击编辑（如果需要）
        def on_double_click(event):
            item = tree.identify_row(event.y)
            if item:
                # 这里可以添加编辑功能
                pass
        
        tree.bind("<Double-1>", on_double_click)
    
    def create_test_case_tab(self):
        """创建导入用例测试标签页"""
        test_case_tab = ttk.Frame(self.notebook)
        self.notebook.add(test_case_tab, text="导入用例测试")
        
        # 创建可滚动的主框架
        main_frame = ttk.Frame(test_case_tab)
        main_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 添加滚动条
        canvas = tk.Canvas(main_frame)
        scrollbar = ttk.Scrollbar(main_frame, orient=tk.VERTICAL, command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor=tk.NW)
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # 测试用例选择区域
        case_frame = ttk.LabelFrame(scrollable_frame, text="测试用例选择")
        case_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Label(case_frame, text="选择用例:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.test_case_var = tk.StringVar()
        self.test_case_combobox = ttk.Combobox(case_frame, textvariable=self.test_case_var, width=50)
        self.test_case_combobox.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 保存原始用例列表
        self.original_test_cases = []
        
        # 绑定下拉框选择事件
        self.test_case_combobox.bind("<<ComboboxSelected>>", self.on_case_selected)
        # 绑定输入事件，实现模糊搜索
        self.test_case_combobox.bind("<KeyRelease>", self.on_test_case_search)
        
        # 加载用例按钮
        ttk.Button(case_frame, text="加载用例", command=self.load_test_cases).grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        
        # 导入本地文件按钮
        ttk.Button(case_frame, text="导入本地文件", command=self.import_local_file).grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 用例详情区域
        detail_frame = ttk.LabelFrame(scrollable_frame, text="用例详情")
        detail_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        self.case_detail_text = scrolledtext.ScrolledText(detail_frame, height=20, font=('Consolas', 10))
        self.case_detail_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 执行按钮
        button_frame = ttk.Frame(scrollable_frame)
        button_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(button_frame, text="执行测试", command=self.execute_test_case, style="Accent.TButton").pack(side=tk.LEFT, padx=5)
        
        # 测试结果
        result_frame = ttk.LabelFrame(scrollable_frame, text="测试结果")
        result_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        self.test_case_result_text = scrolledtext.ScrolledText(result_frame, height=20, font=('Consolas', 10))
        self.test_case_result_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
    
    def create_serial_tab(self):
        """创建串口配置标签页"""
        serial_tab = ttk.Frame(self.notebook)
        self.notebook.add(serial_tab, text="串口配置")
        
        # 创建可滚动的主框架
        main_frame = ttk.Frame(serial_tab)
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # 添加滚动条
        canvas = tk.Canvas(main_frame)
        scrollbar = ttk.Scrollbar(main_frame, orient=tk.VERTICAL, command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor=tk.NW)
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # 串口设置
        serial_frame = ttk.LabelFrame(scrollable_frame, text="串口设置")
        serial_frame.pack(padx=10, pady=10, fill=tk.X)
        
        # 创建网格布局
        serial_frame.grid_columnconfigure(1, weight=1)
        serial_frame.grid_columnconfigure(3, weight=1)
        
        # 串口选择
        ttk.Label(serial_frame, text="串口:").grid(row=0, column=0, padx=10, pady=10, sticky=tk.W)
        self.port_var = tk.StringVar()
        self.port_combo = ttk.Combobox(serial_frame, textvariable=self.port_var)
        self.port_combo['values'] = self.serial_comm.get_available_ports()
        self.port_combo.grid(row=0, column=1, padx=10, pady=10, sticky=tk.EW)
        
        # 波特率
        ttk.Label(serial_frame, text="波特率:").grid(row=0, column=2, padx=10, pady=10, sticky=tk.W)
        self.baudrate_var = tk.StringVar(value=str(DEFAULT_BAUDRATE))
        self.baudrate_combo = ttk.Combobox(serial_frame, textvariable=self.baudrate_var)
        self.baudrate_combo['values'] = ["9600", "19200", "38400", "57600", "115200"]
        self.baudrate_combo.grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 数据位
        ttk.Label(serial_frame, text="数据位:").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        self.data_bits_var = tk.StringVar(value="8")
        self.data_bits_combo = ttk.Combobox(serial_frame, textvariable=self.data_bits_var)
        self.data_bits_combo['values'] = ["5", "6", "7", "8"]
        self.data_bits_combo.grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 停止位
        ttk.Label(serial_frame, text="停止位:").grid(row=1, column=2, padx=5, pady=5, sticky=tk.W)
        self.stop_bits_var = tk.StringVar(value="1")
        self.stop_bits_combo = ttk.Combobox(serial_frame, textvariable=self.stop_bits_var)
        self.stop_bits_combo['values'] = ["1", "1.5", "2"]
        self.stop_bits_combo.grid(row=1, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 校验位
        ttk.Label(serial_frame, text="校验位:").grid(row=2, column=0, padx=5, pady=5, sticky=tk.W)
        self.parity_var = tk.StringVar(value="None")
        self.parity_combo = ttk.Combobox(serial_frame, textvariable=self.parity_var)
        self.parity_combo['values'] = ["None", "Even", "Odd", "Mark", "Space"]
        self.parity_combo.grid(row=2, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 刷新按钮
        self.refresh_button = ttk.Button(serial_frame, text="刷新串口", command=self.refresh_ports)
        self.refresh_button.grid(row=2, column=2, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 高级设置
        advanced_frame = ttk.LabelFrame(scrollable_frame, text="高级设置")
        advanced_frame.pack(padx=10, pady=10, fill=tk.X)
        
        # 流控制
        ttk.Label(advanced_frame, text="流控制:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.flow_control_var = tk.StringVar(value="None")
        flow_control_combo = ttk.Combobox(advanced_frame, textvariable=self.flow_control_var, values=["None", "XON/XOFF", "RTS/CTS", "DSR/DTR"], width=10)
        flow_control_combo.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 超时设置
        ttk.Label(advanced_frame, text="超时 (秒):").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.timeout_var = tk.StringVar(value="3")
        timeout_entry = ttk.Entry(advanced_frame, textvariable=self.timeout_var, width=5)
        timeout_entry.grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 连接按钮
        self.connect_button = ttk.Button(scrollable_frame, text="连接", command=self.toggle_connection)
        self.connect_button.pack(padx=10, pady=10, fill=tk.X)
        
        # 添加底部空间，确保所有内容都能滚动到
        ttk.Frame(scrollable_frame, height=20).pack()
    

    

    
    def create_log_tab(self):
        """创建日志标签页"""
        log_tab = ttk.Frame(self.notebook)
        self.notebook.add(log_tab, text="日志")
        
        # 创建可滚动的主框架
        main_frame = ttk.Frame(log_tab)
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # 添加滚动条
        canvas = tk.Canvas(main_frame)
        scrollbar = ttk.Scrollbar(main_frame, orient=tk.VERTICAL, command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor=tk.NW)
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # 搜索和过滤区域
        search_frame = ttk.LabelFrame(scrollable_frame, text="搜索和过滤")
        search_frame.pack(padx=10, pady=5, fill=tk.X)
        
        # 搜索框
        ttk.Label(search_frame, text="搜索:").pack(side=tk.LEFT, padx=5, pady=5)
        self.search_var = tk.StringVar()
        search_entry = ttk.Entry(search_frame, textvariable=self.search_var, width=30)
        search_entry.pack(side=tk.LEFT, padx=5, pady=5)
        
        # 搜索按钮
        search_button = ttk.Button(search_frame, text="搜索", command=self.search_log)
        search_button.pack(side=tk.LEFT, padx=5, pady=5)
        
        # 过滤选项
        ttk.Label(search_frame, text="过滤:").pack(side=tk.LEFT, padx=10, pady=5)
        self.filter_var = tk.StringVar(value="全部")
        filter_combo = ttk.Combobox(search_frame, textvariable=self.filter_var, values=["全部", "错误", "成功", "警告"], width=10)
        filter_combo.pack(side=tk.LEFT, padx=5, pady=5)
        
        # 应用过滤按钮
        filter_button = ttk.Button(search_frame, text="应用过滤", command=self.apply_filter)
        filter_button.pack(side=tk.LEFT, padx=5, pady=5)
        
        # 日志级别
        ttk.Label(search_frame, text="日志级别:").pack(side=tk.LEFT, padx=10, pady=5)
        self.log_level_var = tk.StringVar(value="全部")
        log_level_combo = ttk.Combobox(search_frame, textvariable=self.log_level_var, values=["全部", "INFO", "ERROR", "WARNING", "DEBUG"], width=10)
        log_level_combo.pack(side=tk.LEFT, padx=5, pady=5)
        
        # 应用级别过滤按钮
        level_filter_button = ttk.Button(search_frame, text="应用级别过滤", command=self.apply_level_filter)
        level_filter_button.pack(side=tk.LEFT, padx=5, pady=5)
        
        # 重置按钮
        reset_button = ttk.Button(search_frame, text="重置", command=self.reset_log_filters)
        reset_button.pack(side=tk.LEFT, padx=5, pady=5)
        
        # 日志显示区域
        log_frame = ttk.LabelFrame(scrollable_frame, text="日志内容")
        log_frame.pack(padx=10, pady=10, fill=tk.X)
        
        self.log_text = scrolledtext.ScrolledText(log_frame, font=('Consolas', 9), height=20)
        self.log_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        self.log_text.config(state=tk.DISABLED)
        
        # 配置日志文本框的标签（用于颜色区分）
        self.log_text.tag_config('INFO', foreground='#000000')
        self.log_text.tag_config('ERROR', foreground='#ff0000')
        self.log_text.tag_config('WARNING', foreground='#ff8c00')
        self.log_text.tag_config('DEBUG', foreground='#0066cc')
        
        # 保存原始日志内容，格式为 [(log_message, level), ...]
        self.original_log_content = []
        
        # 按钮区域
        log_buttons_frame = ttk.Frame(scrollable_frame)
        log_buttons_frame.pack(padx=10, pady=10, fill=tk.X)
        
        self.clear_log_button = ttk.Button(log_buttons_frame, text="清空日志", command=self.clear_log)
        self.clear_log_button.pack(side=tk.LEFT, padx=5)
        
        self.export_log_button = ttk.Button(log_buttons_frame, text="导出日志", command=self.export_log)
        self.export_log_button.pack(side=tk.LEFT, padx=5)
        
        # 添加底部空间，确保所有内容都能滚动到
        ttk.Frame(scrollable_frame, height=20).pack()
    
    def refresh_ports(self):
        """刷新串口列表"""
        self.port_combo['values'] = self.serial_comm.get_available_ports()
        self.log("已刷新串口列表")
    
    def toggle_connection(self):
        """切换连接状态"""
        if self.serial_comm.is_connected():
            # 断开连接
            success, message = self.serial_comm.disconnect()
            if success:
                self.connect_button.config(text="连接")
                self.status_var.set("未连接")
                self.log(f"串口断开: {message}")
            else:
                messagebox.showerror("错误", message)
        else:
            # 连接串口
            port = self.port_var.get()
            if not port:
                messagebox.showerror("错误", "请选择串口")
                return
            
            baudrate = int(self.baudrate_var.get())
            data_bits = int(self.data_bits_var.get())
            stop_bits = float(self.stop_bits_var.get())
            parity = self.parity_var.get()[0]
            flow_control = self.flow_control_var.get()
            timeout = float(self.timeout_var.get())
            
            success, message = self.serial_comm.connect(port, baudrate, data_bits, stop_bits, parity, flow_control, timeout)
            if success:
                self.connect_button.config(text="断开")
                self.status_var.set(f"已连接到 {port}")
                self.log(f"串口连接: {message}")
            else:
                messagebox.showerror("错误", message)
    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    
    def bind_shortcuts(self):
        """绑定快捷键"""
        # 全局快捷键
        self.root.bind('<Control-q>', lambda event: self.root.quit())  # Ctrl+Q 退出
        self.root.bind('<Control-t>', lambda event: self.switch_theme())  # Ctrl+T 切换主题
        


        
        # 串口配置标签页快捷键
        self.root.bind('<Control-7>', lambda event: self.toggle_connection())  # Ctrl+7 连接/断开串口
        self.root.bind('<Control-8>', lambda event: self.refresh_ports())  # Ctrl+8 刷新串口列表
        


    
    def __init__(self, root):
        self.root = root
        self.root.title("CNC4 测试工具")
        self.root.geometry("1000x700")
        
        # 导入必要的模块
        import threading
        import concurrent.futures
        import tkinter as tk
        
        # 状态栏变量
        self.status_var = tk.StringVar()
        self.status_var.set("未连接")
        
        # 线程池 - 根据CPU核心数动态调整
        import os
        import multiprocessing
        # 获取CPU核心数
        cpu_count = multiprocessing.cpu_count()
        # 根据CPU核心数设置线程池大小，一般为核心数的1-2倍
        max_workers = max(4, min(cpu_count * 2, 16))  # 最少4个，最多16个
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)
        
        # 串口通信
        from core.serial_communication import SerialCommunication
        self.serial_comm = SerialCommunication()
        # 设置日志回调函数
        self.serial_comm.set_log_callback(self.log)
        
        # 状态解析器

        
        # 配置管理器
        from config.config_manager import ConfigManager
        self.config_manager = ConfigManager()
        

        
        # 响应时间统计
        self.response_times = []
        self.response_times_max_length = 1000  # 最多保存1000条响应时间记录
        self.total_messages = 0
        self.success_messages = 0
        
        # 命令历史记录
        self.command_history = []
        self.command_history_set = set()
        self.history_max_length = 50  # 最多保存50条命令历史
        
        
        
        # 日志队列，用于异步处理日志更新
        import queue
        self.log_queue = queue.Queue()
        self.log_max_length = 1000  # 最多保存1000条日志
        # 日志批处理参数
        self.log_batch_size = 10  # 每批处理的日志数量
        self.log_batch_interval = 0.1  # 批处理间隔（秒）
        # 启动日志处理线程
        self.log_thread = threading.Thread(target=self._process_log_queue)
        self.log_thread.daemon = True
        self.log_thread.start()
        
        # 状态缓存，用于减少UI更新
        self.last_status = {}
        
        # 创建标签页
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        
        # 创建标签页
        self.create_serial_tab()
        self.create_log_tab()
        
        # 创建高级测试标签页

        
        # 创建主控测试标签页
        self.create_main_control_test_tab()
        
        # 创建导入用例测试标签页
        self.create_test_case_tab()
        
        # 绑定事件
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        
        # 加载配置
        self.load_config()
        
        # 绑定快捷键
        self.bind_shortcuts()
        
        # 加载命令模板

        
        # 初始化测试模块
        self.init_test_modules()
    
    def load_config(self):
        """加载配置"""
        try:
            # 从配置管理器加载配置
            # 这里可以添加具体的配置加载逻辑
            pass
        except Exception as e:
            self.log(f"加载配置失败: {str(e)}", "ERROR")
    
    def log(self, message, level="INFO"):
        """记录日志"""
        from datetime import datetime
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_message = f"[{timestamp}] [{level}] {message}\n"
        
        # 添加到日志队列
        self.log_queue.put((log_message, level))
    
    def _process_log_queue(self):
        """处理日志队列"""
        import queue
        import time
        
        while True:
            try:
                # 批量处理日志
                batch_logs = []
                batch_start = time.time()
                
                # 收集一批日志
                while len(batch_logs) < self.log_batch_size and time.time() - batch_start < self.log_batch_interval:
                    try:
                        # 尝试从队列中获取日志消息，使用更短的超时时间
                        log_message, level = self.log_queue.get(timeout=0.001)
                        batch_logs.append((log_message, level))
                    except queue.Empty:
                        break
                
                # 如果有日志需要处理
                if batch_logs:
                    # 保存到原始日志内容，包含级别信息
                    self.original_log_content.extend(batch_logs)
                    
                    # 限制日志长度
                    if len(self.original_log_content) > self.log_max_length:
                        self.original_log_content = self.original_log_content[-self.log_max_length:]
                    
                    # 根据当前显示级别过滤，批量更新UI
                    if hasattr(self, 'log_level_var') and hasattr(self, 'log_text'):
                        current_level = self.log_level_var.get()
                        filtered_logs = [(msg, lvl) for msg, lvl in batch_logs if current_level == "全部" or lvl == current_level]
                        
                        if filtered_logs:
                            # 使用after方法在主线程更新UI
                            def update_ui(logs):
                                # 添加安全检查，确保log_text组件仍然存在
                                if hasattr(self, 'log_text') and self.log_text.winfo_exists():
                                    try:
                                        self.log_text.config(state=tk.NORMAL)
                                        # 批量插入日志
                                        for log_message, level in logs:
                                            # 根据日志级别使用不同的标签
                                            self.log_text.insert(tk.END, log_message, level)
                                        # 限制日志文本框长度
                                        line_count = int(float(self.log_text.index('end-1c')))
                                        if line_count > self.log_max_length:
                                            self.log_text.delete("1.0", f"{line_count - self.log_max_length + 50}.0")
                                        self.log_text.see(tk.END)
                                        self.log_text.config(state=tk.DISABLED)
                                    except Exception as e:
                                        # 忽略UI更新错误，避免线程崩溃
                                        pass
                            
                            self.root.after(0, update_ui, filtered_logs)
                    
                    # 标记所有任务完成
                    for _ in batch_logs:
                        self.log_queue.task_done()
                else:
                    # 没有日志，短暂休眠
                    time.sleep(0.001)
            except Exception as e:
                # 避免日志处理线程崩溃
                pass
    
    def clear_log(self):
        """清空日志"""
        # 添加安全检查，确保log_text组件仍然存在
        if hasattr(self, 'log_text') and self.log_text.winfo_exists():
            try:
                self.log_text.config(state=tk.NORMAL)
                self.log_text.delete(1.0, tk.END)
                self.log_text.config(state=tk.DISABLED)
                self.original_log_content = []
            except Exception as e:
                # 忽略UI更新错误，避免线程崩溃
                pass
    
    def _filter_logs(self):
        """通用日志过滤方法"""
        # 添加安全检查，确保相关组件仍然存在
        if not (hasattr(self, 'search_var') and hasattr(self, 'filter_var') and hasattr(self, 'log_level_var') and hasattr(self, 'log_text') and self.log_text.winfo_exists()):
            return
        
        search_text = self.search_var.get().lower()
        filter_type = self.filter_var.get()
        log_level = self.log_level_var.get()
        
        filtered_logs = []
        for log_message, level in self.original_log_content:
            # 应用内容搜索过滤
            if search_text and search_text not in log_message.lower():
                continue
            
            # 应用类型过滤
            if filter_type != "全部":
                if filter_type == "错误" and "错误" not in log_message:
                    continue
                elif filter_type == "成功" and "成功" not in log_message:
                    continue
                elif filter_type == "警告" and "警告" not in log_message:
                    continue
            
            # 应用日志级别过滤
            if log_level != "全部" and level != log_level:
                continue
            
            filtered_logs.append((log_message, level))
        
        return filtered_logs
    
    def _update_log_display(self, filtered_logs):
        """更新日志显示"""
        # 添加安全检查，确保log_text组件仍然存在
        if not (hasattr(self, 'log_text') and self.log_text.winfo_exists()):
            return 0
        
        try:
            # 清空日志显示
            self.log_text.config(state=tk.NORMAL)
            self.log_text.delete(1.0, tk.END)
            
            # 批量插入过滤后的日志
            for log_message, level in filtered_logs:
                self.log_text.insert(tk.END, log_message, level)
            
            self.log_text.config(state=tk.DISABLED)
            return len(filtered_logs)
        except Exception as e:
            # 忽略UI更新错误，避免线程崩溃
            return 0
    
    def search_log(self):
        """搜索日志"""
        # 添加安全检查，确保相关组件仍然存在
        if not (hasattr(self, 'search_var') and hasattr(self, 'log_text') and self.log_text.winfo_exists()):
            return
        
        search_text = self.search_var.get().lower()
        if not search_text:
            messagebox.showinfo("提示", "请输入搜索内容")
            return
        
        # 过滤日志
        filtered_logs = self._filter_logs()
        # 更新显示
        filtered_count = self._update_log_display(filtered_logs)
        
        self.log(f"搜索完成，找到 {filtered_count} 条匹配的日志")
    
    def apply_filter(self):
        """应用过滤"""
        # 过滤日志
        filtered_logs = self._filter_logs()
        # 更新显示
        filtered_count = self._update_log_display(filtered_logs)
        
        self.log(f"应用过滤完成，显示 {filtered_count} 条日志")
    
    def apply_level_filter(self):
        """应用日志级别过滤"""
        # 过滤日志
        filtered_logs = self._filter_logs()
        # 更新显示
        filtered_count = self._update_log_display(filtered_logs)
        
        self.log(f"应用日志级别过滤完成，显示 {filtered_count} 条日志")
    
    def reset_log_filters(self):
        """重置日志过滤"""
        # 清空搜索框和过滤选项
        self.search_var.set("")
        self.filter_var.set("全部")
        self.log_level_var.set("全部")
        
        # 显示所有原始日志
        filtered_count = self._update_log_display(self.original_log_content)
        
        self.log("日志过滤已重置")

    def export_log(self):
        """导出日志"""
        from tkinter import filedialog
        import os
        
        # 打开文件保存对话框
        file_path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*")],
            initialfile=f"cnc4_test_log_{self.get_current_time()}.txt"
        )
        
        if file_path:
            try:
                # 获取日志内容
                self.log_text.config(state=tk.NORMAL)
                log_content = self.log_text.get(1.0, tk.END)
                self.log_text.config(state=tk.DISABLED)
                
                # 写入文件
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(log_content)
                
                self.log(f"日志已导出到: {os.path.basename(file_path)}")
            except Exception as e:
                self.log(f"导出日志失败: {str(e)}")
    


    def get_current_time(self):
        """获取当前时间字符串"""
        from datetime import datetime
        return datetime.now().strftime("%Y%m%d_%H%M%S")
    
    def toggle_auto_refresh(self):
        """切换自动刷新状态"""
        if self.auto_refresh_var.get():
            # 启动自动刷新
            self.auto_refresh_running = True
            self.auto_refresh_thread = threading.Thread(target=self.auto_refresh_loop)
            self.auto_refresh_thread.daemon = True
            self.auto_refresh_thread.start()
            self.log("自动刷新已启动")
        else:
            # 停止自动刷新
            self.auto_refresh_running = False
            self.log("自动刷新已停止")
    
    def auto_refresh_loop(self):
        """自动刷新循环"""
        while self.auto_refresh_running:
            try:
                if self.serial_comm.is_connected():
                    # 自动刷新状态
                    self.refresh_status()
                interval = int(self.refresh_interval_var.get())
                time.sleep(interval)
            except Exception as e:
                self.log(f"自动刷新错误: {str(e)}")
                time.sleep(1)
    

    

    

    

    

    


    def setup_theme(self):
        """设置主题"""
        # 创建样式
        self.style = ttk.Style()
        
        # 重置样式
        self.style.theme_use('clam')
        
        # 获取主题颜色
        bg = self.theme_config.get('bg', '#f0f0f0')
        fg = self.theme_config.get('fg', '#000000')
        button_bg = self.theme_config.get('button_bg', '#e0e0e0')
        button_fg = self.theme_config.get('button_fg', '#000000')
        frame_bg = self.theme_config.get('frame_bg', '#ffffff')
        frame_fg = self.theme_config.get('frame_fg', '#000000')
        text_bg = self.theme_config.get('text_bg', '#ffffff')
        text_fg = self.theme_config.get('text_fg', '#000000')
        accent = self.theme_config.get('accent', '#0066cc')
        
        # 设置根窗口颜色
        self.root.configure(bg=bg)
        
        # 设置样式
        self.style.configure('.',
                           background=bg,
                           foreground=fg,
                           fieldbackground=text_bg,
                           font=('Arial', 9))
        
        # 设置标签样式
        self.style.configure('TLabel',
                           background=bg,
                           foreground=fg)
        
        # 设置按钮样式
        self.style.configure('TButton',
                           background=button_bg,
                           foreground=button_fg,
                           borderwidth=1,
                           relief='raised')
        
        # 设置强调按钮样式
        self.style.configure('Accent.TButton',
                           background=accent,
                           foreground='white',
                           borderwidth=1,
                           relief='raised')
        
        # 设置框架样式
        self.style.configure('TLabelframe',
                           background=bg,
                           foreground=fg)
        
        self.style.configure('TLabelframe.Label',
                           background=bg,
                           foreground=fg)
        
        # 设置输入框样式
        self.style.configure('TEntry',
                           background=text_bg,
                           foreground=text_fg,
                           borderwidth=1,
                           relief='sunken')
        
        # 设置组合框样式
        self.style.configure('TCombobox',
                           background=text_bg,
                           foreground=text_fg,
                           fieldbackground=text_bg)
        
        # 设置文本框样式
        if hasattr(self, 'response_text'):
            self.response_text.configure(bg=text_bg, fg=text_fg)
        

        
        if hasattr(self, 'log_text'):
            self.log_text.configure(bg=text_bg, fg=text_fg)
        
        # 更新状态栏
        if hasattr(self, 'status_bar'):
            self.status_bar.configure(bg=bg, fg=fg)
    
    def switch_theme(self):
        """切换主题"""
        # 切换主题
        new_theme = 'dark' if self.current_theme == 'light' else 'light'
        self.current_theme = new_theme
        self.theme_config = self.config_manager.get_theme_config(new_theme)
        self.config_manager.set_theme(new_theme)
        
        # 重新设置主题
        self.setup_theme()
        
        # 刷新界面
        self.root.update()
        
        # 记录日志
        self.log(f"主题已切换为: {new_theme}")
    

    
    def batch_send_payloads(self):
        """批量发送载荷数据"""
        try:
            # 检查串口是否连接
            if not self.serial_comm.is_connected():
                self.main_control_result_text.delete(1.0, tk.END)
                self.main_control_result_text.insert(tk.END, f"串口未连接，无法发送\n")
                return
            
            # 清空结果文本框
            self.main_control_result_text.delete(1.0, tk.END)

            # 获取测试配置
            message_type = self.main_control_message_type_var.get()
            
            # 确定消息ID和序列号
            if message_type == "队列消息":
                message_id = 0x01
                try:
                    current_seq = int(self.queue_sequence_var.get(), 16)
                    # 确保序列号在0-255的范围内
                    current_seq = current_seq % 256
                    self.main_control_result_text.insert(tk.END, f"当前队列消息序列号: {current_seq}\n\n")
                except ValueError:
                    try:
                        # 如果十六进制解析失败，尝试解析为十进制
                        current_seq = int(self.queue_sequence_var.get())
                        # 确保序列号在0-255的范围内
                        current_seq = current_seq % 256
                        self.main_control_result_text.insert(tk.END, f"当前队列消息序列号: {current_seq}\n\n")
                    except ValueError:
                        # 如果都失败，使用默认值0
                        current_seq = 0
                        self.queue_sequence_var.set(f"{current_seq}")
                        self.main_control_result_text.insert(tk.END, f"使用默认队列消息序列号: {current_seq}\n\n")
            else:
                message_id = 0x04
                try:
                    current_seq = int(self.real_time_sequence_var.get(), 16)
                    # 确保序列号在0-255的范围内
                    current_seq = current_seq % 256
                    self.main_control_result_text.insert(tk.END, f"当前实时消息序列号: {current_seq}\n\n")
                except ValueError:
                    try:
                        # 如果十六进制解析失败，尝试解析为十进制
                        current_seq = int(self.real_time_sequence_var.get())
                        # 确保序列号在0-255的范围内
                        current_seq = current_seq % 256
                        self.main_control_result_text.insert(tk.END, f"当前实时消息序列号: {current_seq}\n\n")
                    except ValueError:
                        # 如果都失败，使用默认值0
                        current_seq = 0
                        self.real_time_sequence_var.set(f"{current_seq}")
                        self.main_control_result_text.insert(tk.END, f"使用默认实时消息序列号: {current_seq}\n\n")
            
            # 构建帧
            frame_header = b'\xFE\xFE'
            frame_tail = b'\xFA'
            
            # 获取多行载荷数据
            payloads = self.main_control_payload_text.get(1.0, tk.END).strip().split('\n')
            # 过滤空行
            payloads = [p.strip() for p in payloads if p.strip()]
            
            if not payloads:
                self.main_control_result_text.insert(tk.END, "没有有效的载荷数据\n")
                return
            
            # 生成所有协议帧并拼接
            combined_frame = b''
            sequence = current_seq
            
            for i, payload in enumerate(payloads):
                # 处理载荷
                payload_bytes = payload.encode('utf-8')
                payload_length = len(payload_bytes)
                
                # 构建帧内容
                frame = frame_header
                frame += message_id.to_bytes(1, byteorder='big')
                frame += sequence.to_bytes(1, byteorder='big')
                frame += payload_length.to_bytes(1, byteorder='big')
                frame += payload_bytes
                
                # 计算CRC
                from utils.crc_utils import calculate_crc
                crc = calculate_crc(frame)
                frame += crc.to_bytes(2, byteorder='big')
                frame += frame_tail
                
                # 拼接帧
                combined_frame += frame
                
                # 显示当前帧信息
                hex_frame = ' '.join(f'{b:02X}' for b in frame)
                self.main_control_result_text.insert(tk.END, f"帧 {i+1} (十六进制):\n{hex_frame}\n")
                self.main_control_result_text.insert(tk.END, f"  消息序号: 0x{sequence:02X}\n")
                self.main_control_result_text.insert(tk.END, f"  载荷: {payload}\n\n")
                
                # 序列号自增
                sequence = (sequence + 1) % 256
            
            # 显示组合帧
            hex_combined = ' '.join(f'{b:02X}' for b in combined_frame)
            self.main_control_result_text.insert(tk.END, f"组合帧 (十六进制):\n{hex_combined}\n\n")
            
            # 发送帧
            if self.serial_comm.is_connected():
                # 使用serial_comm的send_command方法发送命令和接收响应
                success, response_info = self.serial_comm.send_command(combined_frame)
                response = response_info.get('raw', b'') if success else b''
                
                # 记录接收到的响应数据
                if response:
                    self.log(f"从send_command读取到批量发送响应数据: {response.hex().upper()}")
                else:
                    self.log("未接收到批量发送响应数据")

                # 显示响应信息
                if response:
                    # 显示原始响应数据
                    hex_response = ' '.join(f'{b:02X}' for b in response)
                    self.main_control_result_text.insert(tk.END, f"\n接收数据 (十六进制):\n{hex_response}\n\n")
                    
                    # 解析响应帧
                    self._parse_frame(response, "批量发送响应")
                    
                    # 记录执行日志
                    command_str = ' '.join(f'{b:02X}' for b in combined_frame)
                    response_str = ' '.join(f'{b:02X}' for b in response)
                    self.record_execution(command_str, response_str, f"成功 - 发送 {len(payloads)} 个帧")
                else:
                    self.main_control_result_text.insert(tk.END, f"\n未收到响应\n")
                    # 记录执行日志
                    command_str = ' '.join(f'{b:02X}' for b in combined_frame)
                    self.record_execution(command_str, "", f"失败 - 无响应")
            else:
                self.main_control_result_text.insert(tk.END, f"\n串口未连接，无法发送\n")
                # 记录执行日志
                command_str = ' '.join(f'{b:02X}' for b in combined_frame)
                self.record_execution(command_str, "", f"失败 - 串口未连接")
            
            # 更新序列号输入框为最后使用的序列号
            if message_type == "队列消息":
                self.queue_sequence_var.set(f"{sequence}")
                self.main_control_result_text.insert(tk.END, f"\n下次使用的队列消息序列号: 0x{sequence:02X}\n")
            else:
                self.real_time_sequence_var.set(f"{sequence}")
                self.main_control_result_text.insert(tk.END, f"\n下次使用的实时消息序列号: 0x{sequence:02X}\n")
            
        except Exception as e:
            self.log(f"批量发送失败: {str(e)}")
            messagebox.showerror("错误", f"批量发送失败: {str(e)}")
    
    def test_main_control_crc(self):
        """测试CRC校验"""
        try:
            # 获取测试配置
            message_type = self.main_control_message_type_var.get()
            # 从多行文本框获取第一行作为载荷
            payload = self.main_control_payload_text.get(1.0, tk.END).strip().split('\n')[0].strip()
            
            # 确定消息ID和序列号
            if message_type == "队列消息":
                message_id = 0x01
                sequence = int(self.queue_sequence_var.get(), 16)
            else:
                message_id = 0x04
                sequence = int(self.real_time_sequence_var.get(), 16)
            
            # 构建帧
            frame_header = b'\xFE\xFE'
            frame_tail = b'\xFA'
            
            # 处理载荷
            payload_bytes = payload.encode('utf-8')
            payload_length = len(payload_bytes)
            
            # 构建帧内容
            frame = frame_header
            frame += message_id.to_bytes(1, byteorder='big')
            frame += sequence.to_bytes(1, byteorder='big')
            frame += payload_length.to_bytes(1, byteorder='big')
            frame += payload_bytes
            
            # 计算正确CRC
            from utils.crc_utils import calculate_crc
            correct_crc = calculate_crc(frame)
            
            # 构建正确帧
            correct_frame = frame + correct_crc.to_bytes(2, byteorder='big') + frame_tail
            
            # 构建错误CRC帧
            wrong_crc = (correct_crc + 1) % 0xFFFF
            wrong_frame = frame + wrong_crc.to_bytes(2, byteorder='big') + frame_tail
            
            # 显示测试结果

            self.main_control_result_text.delete(1.0, tk.END)
            
            # 显示正确帧
            correct_hex = ' '.join(f'{b:02X}' for b in correct_frame)
            self.main_control_result_text.insert(tk.END, f"正确CRC帧 (十六进制):\n{correct_hex}\n\n")
            
            # 显示错误帧
            wrong_hex = ' '.join(f'{b:02X}' for b in wrong_frame)
            self.main_control_result_text.insert(tk.END, f"错误CRC帧 (十六进制):\n{wrong_hex}\n\n")
            
            # 显示CRC信息
            self.main_control_result_text.insert(tk.END, f"正确CRC: 0x{correct_crc:04X}\n")
            self.main_control_result_text.insert(tk.END, f"错误CRC: 0x{wrong_crc:04X}\n")
            

            
        except Exception as e:
            self.log(f"测试CRC校验失败: {str(e)}")
            messagebox.showerror("错误", f"测试CRC校验失败: {str(e)}")
    
    def test_main_control_sequence_error(self):
        """测试序号错误"""
        try:
            # 获取测试配置
            message_type = self.main_control_message_type_var.get()
            payload = self.main_control_payload_var.get()
            
            # 确定消息ID和序列号
            if message_type == "队列消息":
                message_id = 0x01
                sequence = int(self.queue_sequence_var.get(), 16)
            else:
                message_id = 0x04
                sequence = int(self.real_time_sequence_var.get(), 16)
            
            # 构建帧
            frame_header = b'\xFE\xFE'
            frame_tail = b'\xFA'
            
            # 处理载荷
            payload_bytes = payload.encode('utf-8')
            payload_length = len(payload_bytes)
            
            # 构建正确序号帧
            correct_frame = frame_header
            correct_frame += message_id.to_bytes(1, byteorder='big')
            correct_frame += sequence.to_bytes(1, byteorder='big')
            correct_frame += payload_length.to_bytes(1, byteorder='big')
            correct_frame += payload_bytes
            
            # 计算CRC
            from utils.crc_utils import calculate_crc
            crc = calculate_crc(correct_frame)
            correct_frame += crc.to_bytes(2, byteorder='big')
            correct_frame += frame_tail
            
            # 构建错误序号帧（跳过一个序号）
            wrong_sequence = (sequence + 2) % 256
            wrong_frame = frame_header
            wrong_frame += message_id.to_bytes(1, byteorder='big')
            wrong_frame += wrong_sequence.to_bytes(1, byteorder='big')
            wrong_frame += payload_length.to_bytes(1, byteorder='big')
            wrong_frame += payload_bytes
            
            # 计算CRC
            crc = calculate_crc(wrong_frame)
            wrong_frame += crc.to_bytes(2, byteorder='big')
            wrong_frame += frame_tail
            
            # 显示测试结果

            self.main_control_result_text.delete(1.0, tk.END)
            
            # 显示正确序号帧
            correct_hex = ' '.join(f'{b:02X}' for b in correct_frame)
            self.main_control_result_text.insert(tk.END, f"正确序号帧 (序号: {sequence}):\n{correct_hex}\n\n")
            
            # 显示错误序号帧
            wrong_hex = ' '.join(f'{b:02X}' for b in wrong_frame)
            self.main_control_result_text.insert(tk.END, f"错误序号帧 (序号: {wrong_sequence}):\n{wrong_hex}\n\n")
            

            
        except Exception as e:
            self.log(f"测试序号错误失败: {str(e)}")
            messagebox.showerror("错误", f"测试序号错误失败: {str(e)}")
    
    def test_main_control_emergency_stop(self):
        """测试急停功能"""
        try:
            # 构建急停命令帧
            frame_header = b'\xFE\xFE'
            message_id = 0x04  # 实时消息
            sequence = 0
            payload = "~"  # 急停命令
            payload_bytes = payload.encode('utf-8')
            payload_length = len(payload_bytes)
            frame_tail = b'\xFA'
            
            # 构建帧
            frame = frame_header
            frame += message_id.to_bytes(1, byteorder='big')
            frame += sequence.to_bytes(1, byteorder='big')
            frame += payload_length.to_bytes(1, byteorder='big')
            frame += payload_bytes
            
            # 计算CRC
            from utils.crc_utils import calculate_crc
            crc = calculate_crc(frame)
            frame += crc.to_bytes(2, byteorder='big')
            frame += frame_tail
            
            # 显示测试结果

            self.main_control_result_text.delete(1.0, tk.END)
            
            # 显示急停命令帧
            hex_frame = ' '.join(f'{b:02X}' for b in frame)
            self.main_control_result_text.insert(tk.END, f"急停命令帧 (十六进制):\n{hex_frame}\n\n")
            
            # 显示急停后序号重置信息
            self.main_control_result_text.insert(tk.END, "急停后，队列消息序号应重置为0\n")
            self.main_control_result_text.insert(tk.END, "实时消息序号不受急停影响\n")
            
            # 发送急停命令
            if self.serial_comm.is_connected():
                # 发送命令
                success, response_info = self.serial_comm.send_command(payload, message_type=message_id)
                self.main_control_result_text.insert(tk.END, f"\n已发送急停命令\n")
                
                if success:
                    # 提取响应数据
                    response = response_info.get('raw', b'')
                    if response:
                        hex_response = ' '.join(f'{b:02X}' for b in response)
                        self.main_control_result_text.insert(tk.END, f"响应 (十六进制):\n{hex_response}\n")
            else:
                self.main_control_result_text.insert(tk.END, f"\n串口未连接，无法发送\n")
            

            
        except Exception as e:
            self.log(f"测试急停功能失败: {str(e)}")
            messagebox.showerror("错误", f"测试急停功能失败: {str(e)}")
    
    def generate_main_control_protocol(self):
        """生成协议指令"""
        try:
            # 获取测试配置
            message_type = self.main_control_message_type_var.get()
            # 从多行文本框获取所有载荷行
            payloads = self.main_control_payload_text.get(1.0, tk.END).strip().split('\n')
            # 过滤空行
            payloads = [p.strip() for p in payloads if p.strip()]
            
            # 确定消息ID和序列号
            if message_type == "队列消息":
                message_id = 0x01
                sequence = int(self.queue_sequence_var.get(), 16)
            else:
                message_id = 0x04
                sequence = int(self.real_time_sequence_var.get(), 16)
            
            # 构建帧
            frame_header = b'\xFE\xFE'
            frame_tail = b'\xFA'
            
            # 生成所有帧
            frames = []
            for i, payload in enumerate(payloads):
                # 处理载荷
                payload_bytes = payload.encode('utf-8')
                payload_length = len(payload_bytes)
                
                # 构建帧内容
                frame = frame_header
                frame += message_id.to_bytes(1, byteorder='big')
                current_sequence = (sequence + i) % 256
                frame += current_sequence.to_bytes(1, byteorder='big')
                frame += payload_length.to_bytes(1, byteorder='big')
                frame += payload_bytes
                
                # 计算CRC
                from utils.crc_utils import calculate_crc
                crc = calculate_crc(frame)
                frame += crc.to_bytes(2, byteorder='big')
                frame += frame_tail
                
                frames.append(frame)
            
            # 拼接所有帧
            combined_frame = b''.join(frames)
            
            # 显示测试结果
            self.main_control_result_text.delete(1.0, tk.END)
            
            # 显示完整的拼接后的帧
            hex_combined = ' '.join(f'{b:02X}' for b in combined_frame)
            self.main_control_result_text.insert(tk.END, f"生成的协议指令 (十六进制):\n{hex_combined}\n\n")
            
            # 显示每个帧的详细信息
            for i, frame in enumerate(frames):
                current_sequence = (sequence + i) % 256
                # 解析帧信息
                payload_length = frame[4]
                payload = frame[5:5+payload_length].decode('utf-8')
                crc = (frame[-3] << 8) | frame[-2]
                
                self.main_control_result_text.insert(tk.END, f"帧 {i+1}:\n")
                self.main_control_result_text.insert(tk.END, f"  帧头: FE FE\n")
                self.main_control_result_text.insert(tk.END, f"  消息ID: 0x{message_id:02X}\n")
                self.main_control_result_text.insert(tk.END, f"  消息序号: 0x{current_sequence:02X}\n")
                self.main_control_result_text.insert(tk.END, f"  载荷长度: {payload_length}\n")
                self.main_control_result_text.insert(tk.END, f"  载荷: {payload}\n")
                self.main_control_result_text.insert(tk.END, f"  CRC: 0x{crc:04X}\n")
                self.main_control_result_text.insert(tk.END, f"  帧尾: FA\n\n")
            
            # 显示生成成功信息
            self.main_control_result_text.insert(tk.END, f"\n协议指令生成成功，未发送\n")
            

            
        except Exception as e:
            self.log(f"生成协议指令失败: {str(e)}")
            messagebox.showerror("错误", f"生成协议指令失败: {str(e)}")
    
    def parse_main_control_response(self):
        """解析响应数据"""
        try:
            # 从串口读取响应数据
            if self.serial_comm.is_connected():
                # 读取响应数据
                import time
                start_time = time.time()
                response = b''
                
                # 等待响应，最多等待2秒
                while time.time() - start_time < 2.0:
                    # 检查是否有完整的帧
                    if hasattr(self.serial_comm, '_response_buffer'):
                        with getattr(self.serial_comm, '_buffer_lock', None) if hasattr(self.serial_comm, '_buffer_lock') else None:
                            buffer = getattr(self.serial_comm, '_response_buffer', b'')
                            if buffer:
                                # 查找完整的帧
                                frame_header = b'\xFE\xFE'
                                frame_tail = b'\xFA'
                                header_pos = buffer.find(frame_header)
                                if header_pos != -1:
                                    tail_pos = buffer.find(frame_tail, header_pos)
                                    if tail_pos != -1:
                                        response = buffer[header_pos:tail_pos+len(frame_tail)]
                                        break
                    time.sleep(0.1)
                
                if response:
                    # 显示原始响应数据
        
                    self.main_control_result_text.delete(1.0, tk.END)
                    
                    hex_response = ' '.join(f'{b:02X}' for b in response)
                    self.main_control_result_text.insert(tk.END, f"原始响应数据 (十六进制):\n{hex_response}\n\n")
                    
                    # 解析响应帧
                    self._parse_frame(response, "响应数据")
                else:
        
                    self.main_control_result_text.delete(1.0, tk.END)
                    self.main_control_result_text.insert(tk.END, "未收到响应数据\n")
                    self.log("解析响应数据: 未收到响应")
            else:
    
                self.main_control_result_text.delete(1.0, tk.END)
                self.main_control_result_text.insert(tk.END, "串口未连接，无法读取响应数据\n")
            

            
        except Exception as e:
            self.log(f"解析响应数据失败: {str(e)}")
            messagebox.showerror("错误", f"解析响应数据失败: {str(e)}")
    
    def parse_main_control_input(self):
        """解析输入指令"""
        try:
            # 获取输入的十六进制字符串
            input_hex = self.main_control_input_var.get().strip()
            
            # 转换为字节数据
            hex_bytes = input_hex.split()
            try:
                if len(hex_bytes) == 1 and len(hex_bytes[0]) % 2 == 0:
                    # 处理连续的十六进制字符串
                    hex_str = hex_bytes[0]
                    frame_data = bytes.fromhex(hex_str)
                else:
                    # 处理空格分隔的十六进制字符串
                    frame_data = bytes([int(b, 16) for b in hex_bytes])
            except ValueError:

                self.main_control_result_text.delete(1.0, tk.END)
                self.main_control_result_text.insert(tk.END, "解析失败: 输入的十六进制格式错误\n")

                return
            
            # 显示原始输入数据

            self.main_control_result_text.delete(1.0, tk.END)
            
            hex_frame = ' '.join(f'{b:02X}' for b in frame_data)
            self.main_control_result_text.insert(tk.END, f"输入指令 (十六进制):\n{hex_frame}\n\n")
            
            # 解析帧
            self._parse_frame(frame_data, "输入指令")
            

            
        except Exception as e:
            self.log(f"解析输入指令失败: {str(e)}")
            messagebox.showerror("错误", f"解析输入指令失败: {str(e)}")
    
    def send_main_control_input_command(self):
        """发送输入指令"""
        try:
            # 检查串口是否连接
            if not self.serial_comm.is_connected():
                self.main_control_result_text.delete(1.0, tk.END)
                self.main_control_result_text.insert(tk.END, "发送失败: 串口未连接\n")
                return
            
            # 清空结果文本框
            self.main_control_result_text.delete(1.0, tk.END)
            
            # 获取当前消息类型
            message_type = self.main_control_message_type_var.get()
            
            # 获取当前消息序列号
            current_seq = self.get_current_sequence()
            if current_seq is None:
                # 如果无法获取当前序列号，尝试从输入框获取
                try:
                    if message_type == "队列消息":
                        current_seq = int(self.queue_sequence_var.get(), 16)
                    else:
                        current_seq = int(self.real_time_sequence_var.get(), 16)
                    # 确保序列号在0-255的范围内
                    current_seq = current_seq % 256
                    self.main_control_result_text.insert(tk.END, f"从输入框获取序列号: {current_seq}\n\n")
                except ValueError:
                    try:
                        # 如果十六进制解析失败，尝试解析为十进制
                        if message_type == "队列消息":
                            current_seq = int(self.queue_sequence_var.get())
                        else:
                            current_seq = int(self.real_time_sequence_var.get())
                        # 确保序列号在0-255的范围内
                        current_seq = current_seq % 256
                        self.main_control_result_text.insert(tk.END, f"从输入框获取序列号: {current_seq}\n\n")
                    except ValueError:
                        # 如果都失败，使用默认值0
                        current_seq = 0
                        if message_type == "队列消息":
                            self.queue_sequence_var.set(f"{current_seq}")
                        else:
                            self.real_time_sequence_var.set(f"{current_seq}")
                        self.main_control_result_text.insert(tk.END, f"使用默认序列号: {current_seq}\n\n")
            else:
                # 使用获取到的序列号
                self.main_control_result_text.insert(tk.END, f"当前消息序列号: {current_seq}\n\n")
            
            # 获取输入的十六进制字符串
            input_hex = self.main_control_input_var.get().strip()
            
            # 拆分多条指令（每条指令以FE FE开头，FA结尾）
            import re
            # 匹配完整的帧：FE FE 开头，FA 结尾
            frame_pattern = re.compile(r'(FE\s+FE.*?\s+FA)', re.DOTALL)
            frames = frame_pattern.findall(input_hex)
            
            if not frames:
                # 如果没有匹配到完整的帧，尝试作为单条指令处理
                hex_bytes = input_hex.split()
                try:
                    frame_data = bytes([int(b, 16) for b in hex_bytes])
                    frames = [input_hex]
                except ValueError:
                    self.main_control_result_text.delete(1.0, tk.END)
                    self.main_control_result_text.insert(tk.END, "发送失败: 输入的十六进制格式错误\n")
                    return
            
            # 处理每条指令
            processed_frames = []
            responses = []
            
            # 清空串口缓冲区
            if hasattr(self.serial_comm, 'serial_port') and self.serial_comm.serial_port:
                while self.serial_comm.serial_port.in_waiting > 0:
                    self.serial_comm.serial_port.read(self.serial_comm.serial_port.in_waiting)
            
            for i, frame_str in enumerate(frames):
                # 转换为字节数据
                hex_bytes = frame_str.split()
                try:
                    frame_data = bytes([int(b, 16) for b in hex_bytes])
                except ValueError:
                    self.main_control_result_text.insert(tk.END, f"第 {i+1} 条指令格式错误，跳过\n")
                    continue
                
                # 检查帧头和帧尾
                if not (len(frame_data) >= 9 and frame_data[0] == 0xFE and frame_data[1] == 0xFE and frame_data[-1] == 0xFA):
                    self.main_control_result_text.insert(tk.END, f"第 {i+1} 条指令格式错误，跳过\n")
                    continue
                
                # 提取载荷长度
                payload_length = frame_data[4]
                
                # 计算期望的帧长度
                expected_length = 8 + payload_length
                
                # 检查帧长度
                if len(frame_data) != expected_length:
                    self.main_control_result_text.insert(tk.END, f"第 {i+1} 条指令长度错误，跳过\n")
                    continue
                
                # 如果获取到了当前序列号，更新帧中的序列号
                if current_seq is not None:
                    # 更新帧中的序列号
                    frame_data = frame_data[:3] + current_seq.to_bytes(1, byteorder='big') + frame_data[4:]
                    
                    # 重新计算CRC
                    from utils.crc_utils import calculate_crc
                    frame_to_crc = frame_data[0:-3]  # 不包括CRC和帧尾
                    crc_calculated = calculate_crc(frame_to_crc)
                    
                    # 构建修正后的帧数据
                    frame_data = frame_data[0:-3] + crc_calculated.to_bytes(2, byteorder='big') + frame_data[-1:]
                    
                    # 显示序列号和CRC修正信息
                    self.main_control_result_text.insert(tk.END, f"第 {i+1} 条指令:\n")
                    self.main_control_result_text.insert(tk.END, f"序列号更新: {current_seq}\n")
                    self.main_control_result_text.insert(tk.END, f"CRC值已重新计算\n")
                else:
                    # 计算正确的CRC值
                    from utils.crc_utils import calculate_crc
                    frame_to_crc = frame_data[0:-3]  # 不包括CRC和帧尾
                    crc_calculated = calculate_crc(frame_to_crc)
                    
                    # 提取当前CRC值（大端字节序）
                    crc_received = (frame_data[-3] << 8) | frame_data[-2]
                    
                    # 如果CRC值不正确，修正它
                    if crc_received != crc_calculated:
                        # 构建修正后的帧数据
                        corrected_frame = frame_data[0:-3] + crc_calculated.to_bytes(2, byteorder='big') + frame_data[-1:]
                        frame_data = corrected_frame
                        
                        # 显示CRC修正信息
                        self.main_control_result_text.insert(tk.END, f"第 {i+1} 条指令:\n")
                        self.main_control_result_text.insert(tk.END, f"CRC值修正:\n")
                        self.main_control_result_text.insert(tk.END, f"原CRC值: 0x{crc_received:04X}\n")
                        self.main_control_result_text.insert(tk.END, f"修正后CRC值: 0x{crc_calculated:04X}\n")
                
                # 发送指令
                if hasattr(self.serial_comm, 'serial_port') and self.serial_comm.serial_port:
                    # 显示发送的序列号
                    self.main_control_result_text.insert(tk.END, f"发送序列号: {current_seq}\n")
                    
                    # 显示发送结果
                    hex_frame = ' '.join(f'{b:02X}' for b in frame_data)
                    self.main_control_result_text.insert(tk.END, f"已发送指令: {hex_frame}\n")
                    
                    # 提取载荷
                    if len(frame_data) >= 9:
                        # 提取载荷长度
                        payload_length = frame_data[4]
                        # 提取载荷
                        payload = frame_data[5:5+payload_length]
                        
                        # 发送命令
                        success, response_info = self.serial_comm.send_command(frame_data)
                        response = response_info.get('raw', b'') if success else b''
                        
                        if response:
                            # 显示原始响应数据
                            hex_response = ' '.join(f'{b:02X}' for b in response)
                            self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                            
                            # 解析响应帧
                            self._parse_frame(response, f"第 {i+1} 条指令的响应")
                            
                            responses.append(response)
                        else:
                            self.main_control_result_text.insert(tk.END, "未收到响应\n")
                    
                    # 添加到处理后的帧列表
                    processed_frames.append(frame_data)
                    
                    # 每条指令发送后递增序列号
                    if current_seq is not None:
                        current_seq = (current_seq + 1) % 256
                else:
                    self.main_control_result_text.insert(tk.END, "串口未连接，跳过发送\n")
            
            # 所有指令处理完成后，更新序列号输入框（使用十六进制格式）
            # 只有在没有因为序列号错误而更新序列号的情况下才更新
            if current_seq is not None and processed_frames:
                if message_type == "队列消息":
                    current_seq_str = self.queue_sequence_var.get()
                    try:
                        current_seq_input = int(current_seq_str, 16) if current_seq_str else 0
                    except ValueError:
                        current_seq_input = 0
                    
                    if current_seq_input == current_seq:
                        self.queue_sequence_var.set(f"{current_seq:X}")
                        self.main_control_result_text.insert(tk.END, f"\n更新队列消息序列号为: 0x{current_seq:02X}\n")
                else:
                    current_seq_str = self.real_time_sequence_var.get()
                    try:
                        current_seq_input = int(current_seq_str, 16) if current_seq_str else 0
                    except ValueError:
                        current_seq_input = 0
                    
                    if current_seq_input == current_seq:
                        self.real_time_sequence_var.set(f"{current_seq:X}")
                        self.main_control_result_text.insert(tk.END, f"\n更新实时消息序列号为: 0x{current_seq:02X}\n")
            
            # 如果没有有效的帧，返回
            if not processed_frames:
                self.main_control_result_text.insert(tk.END, "没有有效的指令可以发送\n")
                return
            
            # 显示发送总结
            self.main_control_result_text.insert(tk.END, f"\n共发送 {len(processed_frames)} 条指令\n")
            if responses:
                self.main_control_result_text.insert(tk.END, f"收到 {len(responses)} 条响应\n")
        except Exception as e:
            self.log(f"发送输入指令失败: {str(e)}")
            messagebox.showerror("错误", f"发送输入指令失败: {str(e)}")

    def get_current_sequence(self):
        """获取当前的消息序列号"""
        try:
            # 获取当前消息类型
            message_type = self.main_control_message_type_var.get()
            
            # 根据消息类型选择序列号变量
            if message_type == "队列消息":
                sequence_var = self.queue_sequence_var
            else:
                sequence_var = self.real_time_sequence_var
            
            # 从输入框获取序列号
            try:
                current_seq = int(sequence_var.get(), 16)
                # 确保序列号在0-255的范围内
                return current_seq % 256
            except ValueError:
                try:
                    # 如果十六进制解析失败，尝试解析为十进制
                    current_seq = int(sequence_var.get())
                    # 确保序列号在0-255的范围内
                    return current_seq % 256
                except ValueError:
                    # 如果都失败，使用默认值0
                    return 0
        except Exception as e:
            self.log(f"获取序列号失败: {str(e)}")
            return None
    
    def emergency_stop(self):
        """发送急停指令"""
        try:
            # 检查串口是否连接
            if not self.serial_comm.is_connected():
                messagebox.showerror("错误", "串口未连接")
                return
            
            # 清空测试结果文本框
            self.main_control_result_text.delete(1.0, tk.END)
            
            # 急停指令载荷
            emergency_cmd = "!"
            
            # 生成协议指令
            message_type = 4  # 实时消息
            try:
                current_seq = int(self.real_time_sequence_var.get(), 16)
            except ValueError:
                current_seq = 0
            
            # 构建帧
            payload = emergency_cmd.encode('utf-8')
            frame = bytearray()
            frame.extend(b'\xFE\xFE')  # 帧头
            frame.append(message_type)
            frame.append(current_seq)
            frame.append(len(payload))  # 载荷长度
            frame.extend(payload)
            
            # 计算CRC
            crc = calculate_crc(bytes(frame))
            frame.append((crc >> 8) & 0xFF)
            frame.append(crc & 0xFF)
            frame.append(0xFA)  # 帧尾
            
            # 显示发送的指令
            frame_hex = ' '.join(f'{b:02X}' for b in frame)
            self.main_control_result_text.insert(tk.END, f"发送急停指令: {emergency_cmd}\n")
            self.main_control_result_text.insert(tk.END, f"帧数据: {frame_hex}\n")
            
            # 发送命令
            success, response_info = self.serial_comm.send_command(frame)
            response = response_info.get('raw', b'') if success else b''
            
            if response:
                # 显示原始响应数据
                hex_response = ' '.join(f'{b:02X}' for b in response)
                self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                
                # 解析响应
                self._parse_frame(response, "急停指令响应")
                
                # 检查是否有序列号错误
                sequence_error = False
                correct_sequence = None
                
                # 解析响应帧，寻找序列号错误
                index = 0
                while index < len(response):
                    # 寻找FE FE帧头
                    if index + 1 < len(response) and response[index] == 0xFE and response[index + 1] == 0xFE:
                        # 提取帧数据
                        if index + 8 >= len(response):
                            index += 2
                            continue
                        
                        message_id = response[index + 2]
                        sequence = response[index + 3]
                        payload_length = response[index + 4]
                        expected_length = 8 + payload_length
                        
                        if index + expected_length > len(response):
                            index += 2
                            continue
                        
                        frame = response[index:index+expected_length]
                        payload = frame[5:5+payload_length]
                        frame_tail = frame[5+payload_length+2]
                        
                        if frame_tail == 0xFA:
                            # 检查错误码
                            if payload_length > 0:
                                error_code = payload[0]
                                if error_code == 0x03:  # 消息序号错误
                                    sequence_error = True
                                    # 提取正确的序列号（从响应的序列号字段）
                                    correct_sequence = sequence
                                    self.main_control_result_text.insert(tk.END, f"序列号错误，正确序列号为: 0x{correct_sequence:02X}\n")
                                    break
                        index += 2
                    else:
                        index += 1
                
                if sequence_error and correct_sequence is not None:
                    # 更新序列号
                    self.real_time_sequence_var.set(f"{correct_sequence:X}")
                    current_seq = correct_sequence
                    
                    # 重新构建帧
                    frame = bytearray()
                    frame.extend(b'\xFE\xFE')  # 帧头
                    frame.append(message_type)
                    frame.append(current_seq)
                    frame.append(len(payload))  # 载荷长度
                    frame.extend(payload)
                    
                    # 计算CRC
                    crc = calculate_crc(bytes(frame))
                    frame.append((crc >> 8) & 0xFF)
                    frame.append(crc & 0xFF)
                    frame.append(0xFA)  # 帧尾
                    
                    # 显示重新发送的指令
                    frame_hex = ' '.join(f'{b:02X}' for b in frame)
                    self.main_control_result_text.insert(tk.END, f"重新发送急停指令（修正序列号）: {emergency_cmd}\n")
                    self.main_control_result_text.insert(tk.END, f"帧数据: {frame_hex}\n")
                    
                    # 重新发送命令
                    success, response_info = self.serial_comm.send_command(frame)
                    response = response_info.get('raw', b'') if success else b''
                    
                    if response:
                        # 显示重新发送的响应
                        hex_response = ' '.join(f'{b:02X}' for b in response)
                        self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                        
                        # 解析响应
                        self._parse_frame(response, "重新发送响应数据")
                        
                        # 更新序列号为下一个值
                        current_seq = (current_seq + 1) % 256
                        self.real_time_sequence_var.set(f"{current_seq:X}")
                        
                        # 记录日志
                        self.log(f"重新发送急停指令成功")
                    else:
                        # 显示失败结果
                        self.main_control_result_text.insert(tk.END, f"重新发送后未收到响应\n")
                        
                        # 记录日志
                        self.log("重新发送急停指令失败，未收到响应")
                else:
                    # 更新序列号
                    current_seq = (current_seq + 1) % 256
                    self.real_time_sequence_var.set(f"{current_seq:X}")
                    
                    # 记录日志
                    self.log(f"发送急停指令成功")
            else:
                # 显示失败结果
                self.main_control_result_text.insert(tk.END, f"未收到响应\n")
                
                # 记录日志
                self.log("发送急停指令失败，未收到响应")
        except Exception as e:
            self.log(f"发送急停指令失败: {str(e)}")
            messagebox.showerror("错误", f"发送急停指令失败: {str(e)}")
    
    def unlock_machine(self):
        """发送解锁指令"""
        try:
            # 检查串口是否连接
            if not self.serial_comm.is_connected():
                messagebox.showerror("错误", "串口未连接")
                return
            
            # 清空测试结果文本框
            self.main_control_result_text.delete(1.0, tk.END)
            
            # 固定的解锁指令
            unlock_cmd = "$X"
            fixed_command = "FE FE 01 00 02 24 58 28 2F FA"
            
            # 解析十六进制指令
            hex_bytes = fixed_command.split()
            frame = bytes([int(b, 16) for b in hex_bytes])
            
            # 显示发送的指令
            self.main_control_result_text.insert(tk.END, f"发送解锁指令: {unlock_cmd}\n")
            self.main_control_result_text.insert(tk.END, f"帧数据: {fixed_command}\n")
            
            # 发送命令
            success, response_info = self.serial_comm.send_command(frame)
            response = response_info.get('raw', b'') if success else b''
            frames = response_info.get('frames', []) if success else []
            
            if response or frames:
                # 显示原始响应数据
                hex_response = ' '.join(f'{b:02X}' for b in response)
                self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                
                # 解析响应
                self._parse_frame(response, "响应数据")
                
                # 记录日志
                self.log(f"发送解锁指令成功")
            else:
                # 显示失败结果
                self.main_control_result_text.insert(tk.END, f"未收到响应\n")
                
                # 记录日志
                self.log("发送解锁指令失败，未收到响应")
        except Exception as e:
            self.log(f"发送解锁指令失败: {str(e)}")
            messagebox.showerror("错误", f"发送解锁指令失败: {str(e)}")
    
    def home_machine(self):
        """发送回零指令"""
        try:
            # 检查串口是否连接
            if not self.serial_comm.is_connected():
                messagebox.showerror("错误", "串口未连接")
                return
            
            # 清空测试结果文本框
            self.main_control_result_text.delete(1.0, tk.END)
            
            # 回零指令
            home_cmd = "$H"
            
            # 生成协议指令
            message_type = 1  # 队列消息
            try:
                current_seq = int(self.queue_sequence_var.get(), 16)
            except ValueError:
                current_seq = 0
            
            # 构建帧
            payload = home_cmd.encode('utf-8')
            frame = bytearray()
            frame.extend(b'\xFE\xFE')  # 帧头
            frame.append(message_type)
            frame.append(current_seq)
            frame.append(len(payload))  # 载荷长度
            frame.extend(payload)
            
            # 计算CRC
            crc = calculate_crc(bytes(frame))
            frame.append((crc >> 8) & 0xFF)
            frame.append(crc & 0xFF)
            frame.append(0xFA)  # 帧尾
            
            # 显示发送的指令
            frame_hex = ' '.join(f'{b:02X}' for b in frame)
            self.main_control_result_text.insert(tk.END, f"发送回零指令: {home_cmd}\n")
            self.main_control_result_text.insert(tk.END, f"帧数据: {frame_hex}\n")
            
            # 发送命令
            success, response_info = self.serial_comm.send_command(frame)
            response = response_info.get('raw', b'') if success else b''
            
            if response:
                # 显示原始响应数据
                hex_response = ' '.join(f'{b:02X}' for b in response)
                self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                
                # 解析响应
                self._parse_frame(response, "响应数据")
                
                # 检查是否有序列号错误
                sequence_error = False
                correct_sequence = None
                
                # 解析响应帧，寻找序列号错误
                index = 0
                while index < len(response):
                    # 寻找FE FE帧头
                    if index + 1 < len(response) and response[index] == 0xFE and response[index + 1] == 0xFE:
                        # 提取帧数据
                        if index + 8 >= len(response):
                            index += 2
                            continue
                        
                        message_id = response[index + 2]
                        sequence = response[index + 3]
                        payload_length = response[index + 4]
                        expected_length = 8 + payload_length
                        
                        if index + expected_length > len(response):
                            index += 2
                            continue
                        
                        frame = response[index:index+expected_length]
                        payload = frame[5:5+payload_length]
                        frame_tail = frame[5+payload_length+2]
                        
                        if frame_tail == 0xFA:
                            # 检查错误码
                            if payload_length > 0:
                                error_code = payload[0]
                                if error_code == 0x03:  # 消息序号错误
                                    sequence_error = True
                                    # 提取正确的序列号（从响应的序列号字段）
                                    correct_sequence = sequence
                                    self.main_control_result_text.insert(tk.END, f"序列号错误，正确序列号为: 0x{correct_sequence:02X}\n")
                                    break
                        index += 2
                    else:
                        index += 1
                
                if sequence_error and correct_sequence is not None:
                    # 更新序列号
                    self.queue_sequence_var.set(f"{correct_sequence:X}")
                    current_seq = correct_sequence
                    
                    # 重新构建帧
                    frame = bytearray()
                    frame.extend(b'\xFE\xFE')  # 帧头
                    frame.append(message_type)
                    frame.append(current_seq)
                    frame.append(len(payload))  # 载荷长度
                    frame.extend(payload)
                    
                    # 计算CRC
                    crc = calculate_crc(bytes(frame))
                    frame.append((crc >> 8) & 0xFF)
                    frame.append(crc & 0xFF)
                    frame.append(0xFA)  # 帧尾
                    
                    # 显示重新发送的指令
                    frame_hex = ' '.join(f'{b:02X}' for b in frame)
                    self.main_control_result_text.insert(tk.END, f"重新发送回零指令（修正序列号）: {home_cmd}\n")
                    self.main_control_result_text.insert(tk.END, f"帧数据: {frame_hex}\n")
                    
                    # 重新发送命令
                    success, response_info = self.serial_comm.send_command(frame)
                    response = response_info.get('raw', b'') if success else b''
                    
                    if response:
                        # 显示重新发送的响应
                        hex_response = ' '.join(f'{b:02X}' for b in response)
                        self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                        
                        # 解析响应
                        self._parse_frame(response, "重新发送响应数据")
                        
                        # 更新序列号为下一个值
                        current_seq = (current_seq + 1) % 256
                        self.queue_sequence_var.set(f"{current_seq:X}")
                        
                        # 记录日志
                        self.log(f"重新发送回零指令成功")
                    else:
                        # 显示失败结果
                        self.main_control_result_text.insert(tk.END, f"重新发送后未收到响应\n")
                        
                        # 记录日志
                        self.log("重新发送回零指令失败，未收到响应")
                else:
                    # 更新序列号
                    current_seq = (current_seq + 1) % 256
                    self.queue_sequence_var.set(f"{current_seq:X}")
                    
                    # 记录日志
                    self.log(f"发送回零指令成功")
            else:
                # 显示失败结果
                self.main_control_result_text.insert(tk.END, f"未收到响应\n")
                
                # 记录日志
                self.log("发送回零指令失败，未收到响应")
        except Exception as e:
            self.log(f"发送回零指令失败: {str(e)}")
            messagebox.showerror("错误", f"发送回零指令失败: {str(e)}")
    
    def check_input_crc(self):
        """校验输入指令的CRC值"""
        try:
            # 获取输入的十六进制字符串
            input_hex = self.main_control_input_var.get().strip()
            
            # 转换为字节数据
            hex_bytes = input_hex.split()
            try:
                frame_data = bytes([int(b, 16) for b in hex_bytes])
            except ValueError:
                self.main_control_result_text.delete(1.0, tk.END)
                self.main_control_result_text.insert(tk.END, "CRC校验失败: 输入的十六进制格式错误\n")
                return
            
            # 检查帧头和帧尾
            if not (len(frame_data) >= 9 and frame_data[0] == 0xFE and frame_data[1] == 0xFE and frame_data[-1] == 0xFA):
                self.main_control_result_text.delete(1.0, tk.END)
                self.main_control_result_text.insert(tk.END, "CRC校验失败: 帧格式错误，需要FE FE开头和FA结尾\n")
                return
            
            # 提取载荷长度
            payload_length = frame_data[4]
            
            # 计算期望的帧长度
            expected_length = 8 + payload_length
            
            # 检查帧长度
            if len(frame_data) != expected_length:
                self.main_control_result_text.delete(1.0, tk.END)
                self.main_control_result_text.insert(tk.END, f"CRC校验失败: 帧长度错误，期望 {expected_length} 字节，实际 {len(frame_data)} 字节\n")
                return
            
            # 提取CRC值（大端字节序）
            crc_received = (frame_data[-3] << 8) | frame_data[-2]
            
            # 计算CRC
            from utils.crc_utils import calculate_crc
            frame_to_crc = frame_data[0:-3]  # 不包括CRC和帧尾
            crc_calculated = calculate_crc(frame_to_crc)
            
            # 显示校验结果
            self.main_control_result_text.delete(1.0, tk.END)
            self.main_control_result_text.insert(tk.END, f"输入指令 (十六进制):\n{input_hex}\n\n")
            self.main_control_result_text.insert(tk.END, f"CRC接收值: 0x{crc_received:04X}\n")
            self.main_control_result_text.insert(tk.END, f"CRC计算值: 0x{crc_calculated:04X}\n")
            
            if crc_received == crc_calculated:
                self.main_control_result_text.insert(tk.END, "CRC校验: 通过\n")
                self.main_control_result_text.insert(tk.END, "\nCRC校验成功！\n")
            else:
                self.main_control_result_text.insert(tk.END, "CRC校验: 失败\n")
                self.main_control_result_text.insert(tk.END, "\nCRC校验失败，计算值与接收值不匹配\n")
                
                # 使用正确的CRC值重新构建帧
                corrected_frame = frame_data[:-3] + crc_calculated.to_bytes(2, byteorder='big') + frame_data[-1:]
                # 转换为十六进制字符串，每个字节之间有空格
                corrected_hex = ' '.join(f'{b:02X}' for b in corrected_frame)
                # 更新输入指令输入框
                self.main_control_input_var.set(corrected_hex)
                self.main_control_result_text.insert(tk.END, f"\n已更新输入指令为正确的CRC值: {corrected_hex}\n")
                
            # 记录日志
            self.log(f"CRC校验输入指令: {input_hex}, 接收值: 0x{crc_received:04X}, 计算值: 0x{crc_calculated:04X}, 结果: {'通过' if crc_received == crc_calculated else '失败'}")
        except Exception as e:
            self.log(f"CRC校验失败: {str(e)}")
            messagebox.showerror("错误", f"CRC校验失败: {str(e)}")
    

    
    def load_test_cases(self):
        """加载测试用例"""
        try:
            import os
            import pandas as pd
            
            # 构建Excel文件路径
            file_path = os.path.join(os.getcwd(), "主控固件的测试用例.xlsx")
            self.current_test_file = file_path
            
            if not os.path.exists(file_path):
                messagebox.showerror("错误", f"文件不存在: {file_path}")
                return
            
            # 读取Excel文件
            df = pd.read_excel(file_path)
            
            # 提取用例标题
            if '标题' in df.columns:
                case_titles = df['标题'].dropna().tolist()
                # 保存原始用例列表
                self.original_test_cases = case_titles
                self.test_case_combobox['values'] = case_titles
                
                if case_titles:
                    self.test_case_var.set(case_titles[0])
                    self.display_case_detail(df, case_titles[0])
                self.log(f"成功加载测试用例文件: {file_path}")
            else:
                messagebox.showerror("错误", "Excel文件中缺少'标题'列")
        except Exception as e:
            self.log(f"加载测试用例失败: {str(e)}")
            messagebox.showerror("错误", f"加载测试用例失败: {str(e)}")
    
    def import_local_file(self):
        """导入本地测试用例文件"""
        try:
            from tkinter import filedialog
            import pandas as pd
            
            # 打开文件选择对话框
            file_path = filedialog.askopenfilename(
                title="选择测试用例文件",
                filetypes=[("Excel文件", "*.xlsx"), ("所有文件", "*")]
            )
            
            if not file_path:
                return  # 用户取消选择
            
            # 更新当前测试用例文件路径
            self.current_test_file = file_path
            
            # 读取Excel文件
            df = pd.read_excel(file_path)
            
            # 提取用例标题
            if '标题' in df.columns:
                case_titles = df['标题'].dropna().tolist()
                # 保存原始用例列表
                self.original_test_cases = case_titles
                self.test_case_combobox['values'] = case_titles
                
                if case_titles:
                    self.test_case_var.set(case_titles[0])
                    self.display_case_detail(df, case_titles[0])
                self.log(f"成功导入测试用例文件: {file_path}")
            else:
                messagebox.showerror("错误", "Excel文件中缺少'标题'列")
        except Exception as e:
            self.log(f"导入测试用例失败: {str(e)}")
            messagebox.showerror("错误", f"导入测试用例失败: {str(e)}")
    
    def display_case_detail(self, df, title):
        """显示用例详情"""
        try:
            import pandas as pd
            # 查找对应标题的行
            case_row = df[df['标题'] == title].iloc[0]
            
            # 构建详情文本
            detail_text = f"用例标题: {title}\n\n"
            
            # 显示协议帧信息
            if '协议帧' in case_row:
                protocol_frame = case_row['协议帧']
                detail_text += f"协议帧: {protocol_frame}\n\n"
                
                # 解析协议帧，提取payload参数
                if isinstance(protocol_frame, str):
                    # 简单解析，假设协议帧格式为 FE FE 01 00 02 24 58 28 2F FA
                    parts = protocol_frame.split()
                    if len(parts) >= 8:
                        payload_start = 6  # 第7个元素开始是payload
                        payload_length = int(parts[4], 16)  # 第5个元素是payload长度
                        payload = ' '.join(parts[payload_start:payload_start + payload_length])
                        detail_text += f"Payload参数: {payload}\n"
                        detail_text += f"Payload长度: {payload_length} 字节\n\n"
            
            # 显示其他信息
            for col in df.columns:
                if col not in ['标题', '协议帧']:
                    # 避免使用pd.notna，直接检查值是否为NaN
                    value = case_row[col]
                    if value == value:  # 检查是否为NaN
                        detail_text += f"{col}: {value}\n"
            
            # 更新详情文本框
            self.case_detail_text.delete(1.0, tk.END)
            self.case_detail_text.insert(tk.END, detail_text)
        except Exception as e:
            self.log(f"显示用例详情失败: {str(e)}")
            messagebox.showerror("错误", f"显示用例详情失败: {str(e)}")
    
    def on_case_selected(self, event):
        """当选择用例时更新详情"""
        try:
            import pandas as pd
            
            # 获取选中的用例标题
            selected_title = self.test_case_var.get()
            if not selected_title:
                return
            
            # 读取Excel文件
            df = pd.read_excel(self.current_test_file)
            
            # 显示用例详情
            self.display_case_detail(df, selected_title)
        except Exception as e:
            self.log(f"更新用例详情失败: {str(e)}")
            messagebox.showerror("错误", f"更新用例详情失败: {str(e)}")
    
    def on_test_case_search(self, event):
        """实现用例下拉框的模糊搜索"""
        try:
            # 获取当前输入的搜索关键词
            search_term = self.test_case_var.get().lower()
            
            # 如果搜索词为空，恢复原始用例列表
            if not search_term:
                self.test_case_combobox['values'] = self.original_test_cases
                return
            
            # 筛选匹配的用例
            filtered_cases = [case for case in self.original_test_cases if search_term in case.lower()]
            
            # 更新下拉框选项
            self.test_case_combobox['values'] = filtered_cases
            
            # 如果有匹配的结果，自动选择第一个
            if filtered_cases:
                self.test_case_var.set(filtered_cases[0])
                # 显示选中用例的详情
                self.on_case_selected(None)
        except Exception as e:
            self.log(f"用例搜索失败: {str(e)}")
    
    def execute_test_case(self):
        """执行测试用例"""
        try:
            import pandas as pd
            
            # 获取选中的用例标题
            selected_title = self.test_case_var.get()
            if not selected_title:
                messagebox.showerror("错误", "请先选择测试用例")
                return
            
            # 检查串口是否连接
            if not self.serial_comm.is_connected():
                messagebox.showerror("错误", "串口未连接")
                return
            
            # 读取Excel文件
            df = pd.read_excel(self.current_test_file)
            
            # 查找对应标题的行
            case_row = df[df['标题'] == selected_title].iloc[0]
            
            # 获取协议帧，优先使用'协议帧'列，其次使用'下发指令'列
            protocol_frame = None
            if '协议帧' in case_row:
                protocol_frame = case_row['协议帧']
            elif '下发指令' in case_row:
                protocol_frame = case_row['下发指令']
            
            if protocol_frame is not None:
                if isinstance(protocol_frame, str):
                    # 解析协议帧
                    parts = protocol_frame.split()
                    try:
                        frame_data = bytes([int(b, 16) for b in parts])
                    except ValueError:
                        messagebox.showerror("错误", "协议帧格式错误")
                        return
                    
                    # 检查帧头和帧尾
                    if not (len(frame_data) >= 9 and frame_data[0] == 0xFE and frame_data[1] == 0xFE and frame_data[-1] == 0xFA):
                        messagebox.showerror("错误", "协议帧格式错误，需要FE FE开头和FA结尾")
                        return
                    
                    # 获取当前消息类型
                    message_type = self.main_control_message_type_var.get()
                    
                    # 获取当前消息序列号
                    current_seq = self.get_current_sequence()
                    if current_seq is None:
                        # 如果无法获取当前序列号，尝试从输入框获取
                        try:
                            if message_type == "队列消息":
                                current_seq = int(self.queue_sequence_var.get(), 16)
                            else:
                                current_seq = int(self.real_time_sequence_var.get(), 16)
                            # 确保序列号在0-255的范围内
                            current_seq = current_seq % 256
                            self.test_case_result_text.insert(tk.END, f"从输入框获取序列号: {current_seq}\n")
                        except ValueError:
                            # 如果输入框中的值无效，使用默认值0
                            current_seq = 0
                            if message_type == "队列消息":
                                self.queue_sequence_var.set(f"{current_seq:X}")
                            else:
                                self.real_time_sequence_var.set(f"{current_seq:X}")
                            self.test_case_result_text.insert(tk.END, f"使用默认序列号: 0x{current_seq:02X}\n")
                    else:
                        # 更新序列号输入框
                        if message_type == "队列消息":
                            self.queue_sequence_var.set(f"{current_seq:X}")
                        else:
                            self.real_time_sequence_var.set(f"{current_seq:X}")
                        self.test_case_result_text.insert(tk.END, f"已同步消息序列号: 0x{current_seq:02X}\n")
                    
                    # 更新帧中的序列号
                    frame_data = frame_data[:3] + current_seq.to_bytes(1, byteorder='big') + frame_data[4:]
                    
                    # 重新计算CRC
                    from utils.crc_utils import calculate_crc
                    frame_to_crc = frame_data[0:-3]  # 不包括CRC和帧尾
                    crc_calculated = calculate_crc(frame_to_crc)
                    
                    # 构建修正后的帧数据
                    frame_data = frame_data[0:-3] + crc_calculated.to_bytes(2, byteorder='big') + frame_data[-1:]
                    
                    # 显示序列号和CRC修正信息
                    self.test_case_result_text.insert(tk.END, f"序列号更新: {current_seq}\n")
                    self.test_case_result_text.insert(tk.END, f"CRC值已重新计算\n")
                    
                    # 发送指令
                    # 显示执行结果
                    hex_frame = ' '.join(f'{b:02X}' for b in frame_data)
                    self.test_case_result_text.delete(1.0, tk.END)
                    self.test_case_result_text.insert(tk.END, f"执行结果:\n")
                    self.test_case_result_text.insert(tk.END, f"已发送指令: {hex_frame}\n")
                    
                    # 使用send_command方法发送命令和获取响应
                    success, response_info = self.serial_comm.send_command(frame_data)
                    response = response_info.get('raw', b'') if success else b''
                    
                    if response:
                        hex_response = ' '.join(f'{b:02X}' for b in response)
                        self.test_case_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                        
                        # 解析响应帧
                        self._parse_frame(response, "响应数据")
                        
                        # 在测试用例结果框中显示解析后的内容
                        self.test_case_result_text.insert(tk.END, "\n=== 响应解析 ===\n")
                        
                        # 收集所有载荷
                        payloads = []
                        index = 0
                        while index < len(response):
                            # 寻找FE FE帧头
                            if index + 1 < len(response) and response[index] == 0xFE and response[index + 1] == 0xFE:
                                # 提取帧数据
                                if index + 8 >= len(response):
                                    index += 2
                                    continue
                                
                                message_id = response[index + 2]
                                sequence = response[index + 3]
                                payload_length = response[index + 4]
                                expected_length = 8 + payload_length
                                
                                if index + expected_length > len(response):
                                    index += 2
                                    continue
                                
                                frame = response[index:index+expected_length]
                                payload = frame[5:5+payload_length]
                                frame_tail = frame[5+payload_length+2]
                                
                                if frame_tail == 0xFA:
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
                                    if payload_length > 0:
                                        error_code = payload[0]
                                        error_message = ""
                                        if error_code == 0x00:
                                            error_message = "一切正常"
                                        elif error_code == 0x01:
                                            error_message = "CRC校验失败"
                                        elif error_code == 0x02:
                                            error_message = "队列缓冲区满"
                                        elif error_code == 0x03:
                                            error_message = "消息序号错误"
                                        elif error_code == 0x04:
                                            error_message = "载荷超出255字节"
                                        elif error_code == 0x05:
                                            error_message = "帧尾丢失"
                                        elif error_code == 0x06:
                                            error_message = "载荷长度错误"
                                        elif error_code == 0x07:
                                            error_message = "消息类型错误"
                                        error_code = f"0x{error_code:02X} ({error_message})"
                                    
                                    # 解析载荷内容
                                    if payload_length > 0:
                                        try:
                                            payload_str = payload.decode('utf-8')
                                            # 检查是否为可打印字符
                                            if all(32 <= ord(c) <= 126 or c in '\r\n\t' for c in payload_str):
                                                self.test_case_result_text.insert(tk.END, f"消息类型: {message_type}\n")
                                                self.test_case_result_text.insert(tk.END, f"序列号: {sequence}\n")
                                                if error_code:
                                                    self.test_case_result_text.insert(tk.END, f"错误码: {error_code}\n")
                                                self.test_case_result_text.insert(tk.END, f"载荷内容: {payload_str}\n")
                                            else:
                                                # 不可打印字符，显示为十六进制
                                                hex_str = ' '.join(f'{b:02X}' for b in payload)
                                                self.test_case_result_text.insert(tk.END, f"消息类型: {message_type}\n")
                                                self.test_case_result_text.insert(tk.END, f"序列号: {sequence}\n")
                                                if error_code:
                                                    self.test_case_result_text.insert(tk.END, f"错误码: {error_code}\n")
                                                self.test_case_result_text.insert(tk.END, f"载荷内容 (十六进制): {hex_str}\n")
                                        except:
                                            # 解码失败，显示为十六进制
                                            hex_str = ' '.join(f'{b:02X}' for b in payload)
                                            self.test_case_result_text.insert(tk.END, f"消息类型: {message_type}\n")
                                            self.test_case_result_text.insert(tk.END, f"序列号: {sequence}\n")
                                            if error_code:
                                                self.test_case_result_text.insert(tk.END, f"错误码: {error_code}\n")
                                            self.test_case_result_text.insert(tk.END, f"载荷内容 (十六进制): {hex_str}\n")
                                    
                                    # 移动到下一个帧
                                    index += expected_length
                                else:
                                    index += 2
                            else:
                                index += 1
                        
                        # 从响应中提取序列号并更新
                        if len(response) >= 8:
                            # 解析响应帧结构
                            resp_msg_id = response[2]
                            resp_seq = response[3]
                            payload_length = response[4]
                            
                            # 检查响应是否成功（错误码为0）
                            error_code = None
                            if len(response) >= 5 + payload_length:
                                if payload_length > 0:
                                    error_code = response[5]
                                else:
                                    error_code = 0
                            else:
                                error_code = 0
                            
                            if error_code == 0:
                                # 如果响应成功，更新序列号为发送的序列号 + 1
                                current_seq = (current_seq + 1) % 256
                                if message_type == "队列消息":
                                    self.queue_sequence_var.set(f"{current_seq:X}")
                                else:
                                    self.real_time_sequence_var.set(f"{current_seq:X}")
                            else:
                                # 如果响应失败（消息序号错误），仍然使用发送的序列号 + 1
                                # 这样可以确保序列号始终是累加的，避免跳变
                                current_seq = (current_seq + 1) % 256
                                if message_type == "队列消息":
                                    self.queue_sequence_var.set(f"{current_seq:X}")
                                else:
                                    self.real_time_sequence_var.set(f"{current_seq:X}")
                    else:
                        self.test_case_result_text.insert(tk.END, "未收到响应\n")
                        # 如果没有收到响应，序列号仍然递增
                        current_seq = (current_seq + 1) % 256
                        if message_type == "队列消息":
                            self.queue_sequence_var.set(f"{current_seq:X}")
                        else:
                            self.real_time_sequence_var.set(f"{current_seq:X}")
                else:
                    messagebox.showerror("错误", "协议帧为空")
            else:
                messagebox.showerror("错误", "用例中缺少协议帧")
        except Exception as e:
            self.log(f"执行测试用例失败: {str(e)}")
            messagebox.showerror("错误", f"执行测试用例失败: {str(e)}")

    def _parse_frame(self, frame_data, frame_type):
        """解析帧数据（支持多条指令）"""
        if not frame_data:
            self.log("协议解析: 数据为空")
            # 使用after方法在主线程更新UI
            self.root.after(0, lambda: self.main_control_result_text.insert(tk.END, "解析失败: 数据为空\n"))
            return
        
        # 在子线程中执行解析，避免阻塞主线程
        def parse_task():
            # 记录原始数据
            raw_data_hex = ' '.join(f'{b:02X}' for b in frame_data)
            self.log(f"协议解析: 开始解析{frame_type}，原始数据: {raw_data_hex}")
            
            # 收集所有载荷
            payloads = []
            frames_info = []
            ui_updates = []
            
            # 寻找所有FE FE开头的指令
            index = 0
            frame_count = 0
            while index < len(frame_data):
                # 寻找FE FE帧头
                if index + 1 < len(frame_data) and frame_data[index] == 0xFE and frame_data[index + 1] == 0xFE:
                    frame_count += 1
                    
                    # 提取帧数据
                    frame_start = index
                    
                    # 检查最小帧长度
                    if index + 8 >= len(frame_data):
                        self.log(f"协议解析: 帧长度不足，当前位置: {index}, 剩余数据长度: {len(frame_data) - index}")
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
                        self.log(f"协议解析: 帧长度不足，期望长度: {expected_length}, 剩余数据长度: {len(frame_data) - index}")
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
                        
                        # 解析载荷内容
                        payload_info = {}
                        payload_content = ""
                        if payload_length > 0:
                            try:
                                payload_str = payload.decode('utf-8')
                                # 检查是否为可打印字符
                                if all(32 <= ord(c) <= 126 or c in '\r\n\t' for c in payload_str):
                                    payload_info['type'] = 'text'
                                    payload_info['content'] = payload_str
                                    payload_info['message_type'] = message_type
                                    payload_content = payload_str
                                    # 解析错误码、报警码、状态信息等...
                                else:
                                    # 不可打印字符，显示为十六进制
                                    hex_str = ' '.join(f'{b:02X}' for b in payload)
                                    payload_info['type'] = 'hex'
                                    payload_info['content'] = hex_str
                                    payload_info['message_type'] = message_type
                                    payload_content = f"[十六进制] {hex_str}"
                            except:
                                # 解码失败，显示为十六进制
                                hex_str = ' '.join(f'{b:02X}' for b in payload)
                                payload_info['type'] = 'hex'
                                payload_info['content'] = hex_str
                                payload_info['message_type'] = message_type
                                payload_content = f"[十六进制] {hex_str}"
                        
                        # 存储帧信息
                        frames_info.append({
                            'frame_count': frame_count,
                            'message_id': message_id,
                            'message_type': message_type,
                            'sequence': sequence,
                            'payload_length': payload_length,
                            'payload': payload,
                            'payload_info': payload_info,
                            'crc_received': crc_received,
                            'crc_calculated': crc_calculated,
                            'crc_valid': crc_valid,
                            'frame_tail': frame_tail,
                            'error_code': error_code
                        })
                        
                        # 记录详细的解析结果到日志
                        self.log(f"协议解析: 帧 {frame_count} - 消息类型: {message_type}, 序列号: {sequence}, 载荷长度: {payload_length} 字节")
                        if error_code:
                            self.log(f"协议解析: 帧 {frame_count} - 错误码: {error_code}")
                        if payload_content:
                            self.log(f"协议解析: 帧 {frame_count} - 载荷内容: {payload_content}")
                        self.log(f"协议解析: 帧 {frame_count} - CRC验证: {'通过' if crc_valid else '失败'}")
                        
                        # 处理序列号错误：当收到消息序号错误（0x03）时，使用响应中的序列号作为正确的序列号
                        if message_id == 0x03 and payload_length > 0:
                            error_code_value = payload[0]
                            if error_code_value == 0x03:  # 消息序号错误
                                # 响应中的序列号字段包含正确的序列号
                                correct_sequence = sequence
                                self.log(f"协议解析: 检测到序列号错误，响应中包含的正确序列号: 0x{correct_sequence:02X}")
                                # 在主线程中更新序列号输入框（使用十六进制格式）
                                def update_sequence():
                                    # 根据消息类型更新对应的序列号变量
                                    if message_type == "队列消息":
                                        self.queue_sequence_var.set(f"{correct_sequence:X}")
                                    else:
                                        self.real_time_sequence_var.set(f"{correct_sequence:X}")
                                self.root.after(0, update_sequence)
                                # 添加到UI更新
                                ui_updates.append(f"\n检测到序列号错误，已更新{message_type}序列号为: 0x{correct_sequence:02X}\n")
                        
                        # 收集载荷
                        if payload_length > 0:
                            payloads.append(payload_info)
                        
                        # 移动到下一个帧
                        index += expected_length
                    else:
                        self.log(f"协议解析: 帧尾错误，期望0xFA，实际0x{frame_tail:02X}")
                        index += 2  # 跳过当前FE FE
                else:
                    index += 1  # 移动到下一个字节
            
            # 准备UI更新内容
            if frames_info:
                # 先显示所有载荷
                for i, frame_info in enumerate(frames_info):
                    if frame_info['payload_length'] > 0:
                        payload_info = frame_info['payload_info']
                        if payload_info['type'] == 'text':
                            ui_updates.append(f"{payload_info['content']}\n")
                        else:
                            ui_updates.append(f"{payload_info['content']}\n")
                ui_updates.append("\n")
                
                # 然后显示帧的详细信息
                ui_updates.append("=== 所有帧 ===\n")
                for i, frame_info in enumerate(frames_info):
                    # 显示帧信息
                    ui_updates.append(f"帧 {i+1} (消息类型: {frame_info['message_type']}, 序列号: 0x{frame_info['sequence']:02X})\n")
                    
                    # 显示载荷内容
                    if frame_info['payload_length'] > 0:
                        payload_info = frame_info['payload_info']
                        if payload_info['type'] == 'text':
                            ui_updates.append(f"  载荷: {payload_info['content']}\n")
                            # 显示错误解释、报警解释、状态解释等...
                            payload_str = payload_info['content']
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
                                    ui_updates.append(f"  错误解释: {error_code_map[error_num]}\n")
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
                                    '13': '刀库通信异常',
                                    '14': '冷却系统异常',
                                    '15': '润滑系统异常',
                                    '16': '气压异常',
                                    '17': '温度异常',
                                    '18': '电压异常',
                                    '19': '软件异常',
                                    '20': '未知报警'
                                }
                                alarm_num = payload_str.split(':')[1].strip()
                                if alarm_num in alarm_code_map:
                                    ui_updates.append(f"  报警解释: {alarm_code_map[alarm_num]}\n")
                            elif payload_str.startswith('<') and payload_str.endswith('>'):
                                # 解析状态信息
                                status_info = payload_str.strip('<>')
                                ui_updates.append(f"  状态信息: {status_info}\n")
                        else:
                            ui_updates.append(f"  载荷: {payload_info['content']}\n")
                    else:
                        ui_updates.append(f"  无载荷\n")
                    
                    # 显示错误码
                    if frame_info['error_code']:
                        ui_updates.append(f"  错误码: {frame_info['error_code']}\n")
                    
                    # 显示CRC验证结果
                    ui_updates.append(f"  CRC验证: {'通过' if frame_info['crc_valid'] else '失败'}\n")
                    
                    # 空行
                    ui_updates.append("\n")
            
            # 批量更新UI
            if ui_updates:
                def update_ui():
                    for update in ui_updates:
                        self.main_control_result_text.insert(tk.END, update)
                    # 限制日志文本框长度
                    line_count = int(float(self.main_control_result_text.index('end-1c')))
                    if line_count > 1000:
                        self.main_control_result_text.delete("1.0", f"{line_count - 1000 + 100}.0")
                    self.main_control_result_text.see(tk.END)
                
                self.root.after(0, update_ui)
            
            # 记录解析完成信息
            if frame_count == 0:
                self.log("协议解析: 未找到FE FE开头的指令")
            else:
                self.log(f"协议解析: 完成解析，共找到{frame_count}个帧")
        
        # 启动子线程
        import threading
        parse_thread = threading.Thread(target=parse_task)
        parse_thread.daemon = True
        parse_thread.start()
    
    def on_window_resize(self, event):
        """窗口大小变化事件处理"""
        # 获取新的窗口尺寸
        width = event.width
        height = event.height
        
        # 保存窗口尺寸到配置
        self.config_manager.set("ui.window_geometry", f"{width}x{height}")
        
        # 可以在这里添加其他响应式布局调整逻辑
        # 例如根据窗口尺寸调整控件大小、位置等
    


    def create_home_tab(self):
        """创建首页标签页（模仿串口调试助手）"""
        home_tab = ttk.Frame(self.notebook)
        self.notebook.add(home_tab, text="首页")
        
        # 创建左右布局
        left_frame = ttk.Frame(home_tab, width=200)
        left_frame.pack(side=tk.LEFT, fill=tk.Y, padx=5, pady=5)
        
        right_frame = ttk.Frame(home_tab)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # 左侧：串口设置
        serial_frame = ttk.LabelFrame(left_frame, text="串口设置")
        serial_frame.pack(padx=5, pady=5, fill=tk.X)
        
        # 串口号
        ttk.Label(serial_frame, text="串口号:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.home_port_var = tk.StringVar()
        self.home_port_combo = ttk.Combobox(serial_frame, textvariable=self.home_port_var)
        self.home_port_combo['values'] = self.serial_comm.get_available_ports()
        self.home_port_combo.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 波特率
        ttk.Label(serial_frame, text="波特率:").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        self.home_baudrate_var = tk.StringVar(value="115200")
        self.home_baudrate_combo = ttk.Combobox(serial_frame, textvariable=self.home_baudrate_var)
        self.home_baudrate_combo['values'] = ["9600", "19200", "38400", "57600", "115200"]
        self.home_baudrate_combo.grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 数据位
        ttk.Label(serial_frame, text="数据位:").grid(row=2, column=0, padx=5, pady=5, sticky=tk.W)
        self.home_data_bits_var = tk.StringVar(value="8")
        self.home_data_bits_combo = ttk.Combobox(serial_frame, textvariable=self.home_data_bits_var)
        self.home_data_bits_combo['values'] = ["5", "6", "7", "8"]
        self.home_data_bits_combo.grid(row=2, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 停止位
        ttk.Label(serial_frame, text="停止位:").grid(row=3, column=0, padx=5, pady=5, sticky=tk.W)
        self.home_stop_bits_var = tk.StringVar(value="1")
        self.home_stop_bits_combo = ttk.Combobox(serial_frame, textvariable=self.home_stop_bits_var)
        self.home_stop_bits_combo['values'] = ["1", "1.5", "2"]
        self.home_stop_bits_combo.grid(row=3, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 校验位
        ttk.Label(serial_frame, text="校验位:").grid(row=4, column=0, padx=5, pady=5, sticky=tk.W)
        self.home_parity_var = tk.StringVar(value="NONE")
        self.home_parity_combo = ttk.Combobox(serial_frame, textvariable=self.home_parity_var)
        self.home_parity_combo['values'] = ["NONE", "EVEN", "ODD", "MARK", "SPACE"]
        self.home_parity_combo.grid(row=4, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 流控制
        ttk.Label(serial_frame, text="流控制:").grid(row=5, column=0, padx=5, pady=5, sticky=tk.W)
        self.home_flow_control_var = tk.StringVar(value="NONE")
        self.home_flow_control_combo = ttk.Combobox(serial_frame, textvariable=self.home_flow_control_var)
        self.home_flow_control_combo['values'] = ["NONE", "XON/XOFF", "RTS/CTS", "DSR/DTR"]
        self.home_flow_control_combo.grid(row=5, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 刷新按钮
        ttk.Button(serial_frame, text="刷新", command=self.refresh_home_ports).grid(row=6, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 连接按钮
        self.home_connect_button = ttk.Button(serial_frame, text="关闭", command=self.home_toggle_connection)
        self.home_connect_button.grid(row=7, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 左侧：接收设置
        receive_frame = ttk.LabelFrame(left_frame, text="接收设置")
        receive_frame.pack(padx=5, pady=5, fill=tk.X)
        
        # ASCII/HEX模式
        self.home_receive_mode_var = tk.StringVar(value="HEX")
        ttk.Radiobutton(receive_frame, text="ASCII", variable=self.home_receive_mode_var, value="ASCII").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Radiobutton(receive_frame, text="HEX", variable=self.home_receive_mode_var, value="HEX").grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 按日志模式显示
        self.home_log_mode_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(receive_frame, text="按日志模式显示", variable=self.home_log_mode_var).grid(row=1, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 接收区自动换行
        self.home_auto_wrap_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(receive_frame, text="接收区自动换行", variable=self.home_auto_wrap_var).grid(row=2, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 接收数据不显示
        self.home_hide_receive_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(receive_frame, text="接收数据不显示", variable=self.home_hide_receive_var).grid(row=3, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 接收保存到文件
        self.home_save_receive_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(receive_frame, text="接收保存到文件", variable=self.home_save_receive_var).grid(row=4, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 按钮
        button_frame = ttk.Frame(receive_frame)
        button_frame.grid(row=5, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        ttk.Button(button_frame, text="自动滚屏").pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="清除接收").pack(side=tk.LEFT, padx=5)
        
        # 左侧：其他功能按钮
        function_frame = ttk.LabelFrame(left_frame, text="其他功能")
        function_frame.pack(padx=5, pady=5, fill=tk.X)
        
        ttk.Button(function_frame, text="自动应答").pack(padx=5, pady=5, fill=tk.X)
        ttk.Button(function_frame, text="点缀打印").pack(padx=5, pady=5, fill=tk.X)
        ttk.Button(function_frame, text="批量发送").pack(padx=5, pady=5, fill=tk.X)
        ttk.Button(function_frame, text="校验计算").pack(padx=5, pady=5, fill=tk.X)
        ttk.Button(function_frame, text="数据波形").pack(padx=5, pady=5, fill=tk.X)
        ttk.Button(function_frame, text="界面主题").pack(padx=5, pady=5, fill=tk.X)
        ttk.Button(function_frame, text="ASCII/表").pack(padx=5, pady=5, fill=tk.X)
        ttk.Button(function_frame, text="更多工具").pack(padx=5, pady=5, fill=tk.X)
        
        # 左侧：发送设置
        send_frame = ttk.LabelFrame(left_frame, text="发送设置")
        send_frame.pack(padx=5, pady=5, fill=tk.X)
        
        # ASCII/HEX模式
        self.home_send_mode_var = tk.StringVar(value="HEX")
        ttk.Radiobutton(send_frame, text="ASCII", variable=self.home_send_mode_var, value="ASCII").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Radiobutton(send_frame, text="HEX", variable=self.home_send_mode_var, value="HEX").grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        # FILE传输文件
        self.home_file_transfer_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(send_frame, text="FILE 传输文件", variable=self.home_file_transfer_var).grid(row=1, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 自动解析转义符
        self.home_auto_escape_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(send_frame, text="自动解析转义符", variable=self.home_auto_escape_var).grid(row=2, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 自动发送时加位
        self.home_auto_add_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(send_frame, text="自动发送时加位", variable=self.home_auto_add_var).grid(row=3, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 循环周期
        ttk.Label(send_frame, text="循环周期 1000 ms").grid(row=4, column=0, columnspan=2, padx=5, pady=5, sticky=tk.W)
        
        # 按钮
        ttk.Button(send_frame, text="快捷指令").pack(padx=5, pady=5, fill=tk.X)
        ttk.Button(send_frame, text="历史发送").pack(padx=5, pady=5, fill=tk.X)
        
        # 右侧：数据日志显示
        log_frame = ttk.LabelFrame(right_frame, text="数据日志")
        log_frame.pack(padx=5, pady=5, fill=tk.BOTH, expand=True)
        
        self.home_log_text = scrolledtext.ScrolledText(log_frame, font=('Consolas', 10))
        self.home_log_text.pack(padx=5, pady=5, fill=tk.BOTH, expand=True)
        self.home_log_text.config(state=tk.DISABLED)
        
        # 配置日志文本框的标签（用于颜色区分）
        self.home_log_text.tag_config('SEND', foreground='#0000ff')
        self.home_log_text.tag_config('RECV', foreground='#008000')
        
        # 底部：数据发送区域
        send_input_frame = ttk.Frame(right_frame)
        send_input_frame.pack(padx=5, pady=5, fill=tk.X)
        
        ttk.Label(send_input_frame, text="数据发送:").pack(side=tk.LEFT, padx=5, pady=5)
        self.home_send_var = tk.StringVar()
        self.home_send_entry = ttk.Entry(send_input_frame, textvariable=self.home_send_var, font=('Consolas', 10))
        self.home_send_entry.pack(side=tk.LEFT, padx=5, pady=5, fill=tk.X, expand=True)
        
        ttk.Button(send_input_frame, text="发送", command=self.home_send_command).pack(side=tk.RIGHT, padx=5, pady=5)
        
        # 底部：状态栏
        status_frame = ttk.Frame(right_frame)
        status_frame.pack(padx=5, pady=5, fill=tk.X)
        
        ttk.Label(status_frame, text="| 1.DCD ").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(status_frame, text="2.RXD ").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(status_frame, text="3.TXD ").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(status_frame, text="4.DTR ●").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(status_frame, text="5.GND ").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(status_frame, text="6.DSR ").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(status_frame, text="7.RTS ●").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(status_frame, text="8.CTS ").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(status_frame, text="9.RI ").pack(side=tk.LEFT, padx=5, pady=5)
    
    def refresh_home_ports(self):
        """刷新首页串口列表"""
        self.home_port_combo['values'] = self.serial_comm.get_available_ports()
        self.log("已刷新串口列表")
    
    def home_toggle_connection(self):
        """切换首页连接状态"""
        if self.serial_comm.is_connected():
            # 断开连接
            success, message = self.serial_comm.disconnect()
            if success:
                self.home_connect_button.config(text="关闭")
                self.status_var.set("未连接")
                self.log(f"串口断开: {message}")
        else:
            # 连接串口
            port = self.home_port_var.get()
            if not port:
                messagebox.showerror("错误", "请选择串口")
                return
            
            baudrate = int(self.home_baudrate_var.get())
            data_bits = int(self.home_data_bits_var.get())
            stop_bits = float(self.home_stop_bits_var.get())
            parity = self.home_parity_var.get()[0]
            flow_control = self.home_flow_control_var.get()
            
            success, message = self.serial_comm.connect(port, baudrate, data_bits, stop_bits, parity, flow_control)
            if success:
                self.home_connect_button.config(text="关闭")
                self.status_var.set(f"已连接到 {port}")
                self.log(f"串口连接: {message}")
            else:
                messagebox.showerror("错误", message)
    
    def home_send_command(self):
        """首页发送命令"""
        messagebox.showerror("错误", "指令发送功能已被删除")

    def create_tool_tab(self):
        """创建效率标签页"""
        tool_tab = ttk.Frame(self.notebook)
        self.notebook.add(tool_tab, text="效率")
        
        # 创建可滚动的主框架
        main_frame = ttk.Frame(tool_tab)
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # 添加滚动条
        canvas = tk.Canvas(main_frame)
        scrollbar = ttk.Scrollbar(main_frame, orient=tk.VERTICAL, command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(
                scrollregion=canvas.bbox("all")
            )
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor=tk.NW)
        canvas.configure(yscrollcommand=scrollbar.set)
        
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        

        
        # 执行记录功能
        record_frame = ttk.LabelFrame(scrollable_frame, text="执行记录")
        record_frame.pack(padx=10, pady=10, fill=tk.X)
        
        # 执行记录开关
        self.record_enabled_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(record_frame, text="开启执行记录", variable=self.record_enabled_var, command=self.toggle_record).grid(row=0, column=0, padx=10, pady=5, sticky=tk.W)
        
        # 记录管理按钮
        button_frame = ttk.Frame(record_frame)
        button_frame.grid(row=0, column=1, padx=10, pady=5, sticky=tk.W)
        ttk.Button(button_frame, text="查看记录", command=self.view_records).pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="清空记录", command=self.clear_records).pack(side=tk.LEFT, padx=5)
        
        # 初始化数据库
        self.init_database()
        
        # 16进制和ASCII码互相转化功能
        hex_ascii_frame = ttk.LabelFrame(scrollable_frame, text="16进制和ASCII码转换")
        hex_ascii_frame.pack(padx=10, pady=10, fill=tk.X)
        
        # 16进制转ASCII
        ttk.Label(hex_ascii_frame, text="16进制转ASCII:").grid(row=0, column=0, padx=10, pady=5, sticky=tk.W)
        self.hex_to_ascii_var = tk.StringVar()
        hex_to_ascii_entry = ttk.Entry(hex_ascii_frame, textvariable=self.hex_to_ascii_var, width=50)
        hex_to_ascii_entry.grid(row=0, column=1, padx=10, pady=5, sticky=tk.W)
        
        ttk.Button(hex_ascii_frame, text="转换", command=self.hex_to_ascii).grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(hex_ascii_frame, text="结果:").grid(row=1, column=0, padx=10, pady=5, sticky=tk.W)
        self.hex_to_ascii_result_var = tk.StringVar()
        hex_to_ascii_result_entry = ttk.Entry(hex_ascii_frame, textvariable=self.hex_to_ascii_result_var, width=50, state='readonly')
        hex_to_ascii_result_entry.grid(row=1, column=1, padx=10, pady=5, sticky=tk.W)
        
        # ASCII转16进制
        ttk.Label(hex_ascii_frame, text="ASCII转16进制:").grid(row=2, column=0, padx=10, pady=5, sticky=tk.W)
        self.ascii_to_hex_var = tk.StringVar()
        ascii_to_hex_entry = ttk.Entry(hex_ascii_frame, textvariable=self.ascii_to_hex_var, width=50)
        ascii_to_hex_entry.grid(row=2, column=1, padx=10, pady=5, sticky=tk.W)
        
        ttk.Button(hex_ascii_frame, text="转换", command=self.ascii_to_hex).grid(row=2, column=2, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(hex_ascii_frame, text="结果:").grid(row=3, column=0, padx=10, pady=5, sticky=tk.W)
        self.ascii_to_hex_result_var = tk.StringVar()
        ascii_to_hex_result_entry = ttk.Entry(hex_ascii_frame, textvariable=self.ascii_to_hex_result_var, width=50, state='readonly')
        ascii_to_hex_result_entry.grid(row=3, column=1, padx=10, pady=5, sticky=tk.W)
        

    
    def init_database(self):
        """初始化数据库"""
        try:
            import sqlite3
            import os
            
            # 数据库文件路径
            db_path = os.path.join(os.getcwd(), 'execution_records.db')
            
            # 连接数据库
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            
            # 创建执行记录表
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS execution_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    command TEXT,
                    response TEXT,
                    status TEXT
                )
            ''')
            
            # 提交并关闭连接
            conn.commit()
            conn.close()
            
            self.log("数据库初始化成功")
        except Exception as e:
            self.log(f"数据库初始化失败: {str(e)}")
    

    
    def toggle_record(self):
        """切换执行记录功能"""
        if self.record_enabled_var.get():
            self.log("执行记录功能已开启")
        else:
            self.log("执行记录功能已关闭")
    
    def view_records(self):
        """查看执行记录"""
        try:
            import sqlite3
            import os
            
            # 数据库文件路径
            db_path = os.path.join(os.getcwd(), 'execution_records.db')
            
            # 连接数据库
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            
            # 查询记录
            cursor.execute('SELECT * FROM execution_records ORDER BY timestamp DESC LIMIT 100')
            records = cursor.fetchall()
            
            # 关闭连接
            conn.close()
            
            # 创建查看记录窗口
            record_window = tk.Toplevel(self.root)
            record_window.title("执行记录")
            record_window.geometry("800x400")
            
            # 创建滚动条
            canvas = tk.Canvas(record_window)
            scrollbar = ttk.Scrollbar(record_window, orient=tk.VERTICAL, command=canvas.yview)
            scrollable_frame = ttk.Frame(canvas)
            
            scrollable_frame.bind(
                "<Configure>",
                lambda e: canvas.configure(
                    scrollregion=canvas.bbox("all")
                )
            )
            
            canvas.create_window((0, 0), window=scrollable_frame, anchor=tk.NW)
            canvas.configure(yscrollcommand=scrollbar.set)
            
            canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            
            # 显示记录
            if records:
                for i, record in enumerate(records):
                    record_frame = ttk.Frame(scrollable_frame, relief=tk.RAISED, borderwidth=1)
                    record_frame.pack(padx=10, pady=5, fill=tk.X)
                    
                    ttk.Label(record_frame, text=f"时间: {record[1]}", font=('Consolas', 10)).pack(anchor=tk.W)
                    ttk.Label(record_frame, text=f"命令: {record[2]}", font=('Consolas', 10)).pack(anchor=tk.W)
                    ttk.Label(record_frame, text=f"响应: {record[3]}", font=('Consolas', 10)).pack(anchor=tk.W)
                    ttk.Label(record_frame, text=f"状态: {record[4]}", font=('Consolas', 10)).pack(anchor=tk.W)
            else:
                ttk.Label(scrollable_frame, text="暂无执行记录", font=('微软雅黑', 12)).pack(padx=10, pady=20)
                
        except Exception as e:
            self.log(f"查看执行记录失败: {str(e)}")
            messagebox.showerror("错误", f"查看执行记录失败: {str(e)}")
    
    def clear_records(self):
        """清空执行记录"""
        try:
            import sqlite3
            import os
            
            # 确认清空
            if messagebox.askyesno("确认", "确定要清空所有执行记录吗？"):
                # 数据库文件路径
                db_path = os.path.join(os.getcwd(), 'execution_records.db')
                
                # 连接数据库
                conn = sqlite3.connect(db_path)
                cursor = conn.cursor()
                
                # 清空表
                cursor.execute('DELETE FROM execution_records')
                
                # 提交并关闭连接
                conn.commit()
                conn.close()
                
                self.log("执行记录已清空")
                messagebox.showinfo("成功", "执行记录已清空")
        except Exception as e:
            self.log(f"清空执行记录失败: {str(e)}")
            messagebox.showerror("错误", f"清空执行记录失败: {str(e)}")
    
    def record_execution(self, command, response, status):
        """记录执行日志到数据库"""
        try:
            # 检查是否开启执行记录
            if not self.record_enabled_var.get():
                return
            
            import sqlite3
            import os
            from datetime import datetime
            
            # 数据库文件路径
            db_path = os.path.join(os.getcwd(), 'execution_records.db')
            
            # 连接数据库
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            
            # 获取当前时间
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            
            # 插入记录
            cursor.execute('''
                INSERT INTO execution_records (timestamp, command, response, status)
                VALUES (?, ?, ?, ?)
            ''', (timestamp, command, response, status))
            
            # 提交并关闭连接
            conn.commit()
            conn.close()
        except Exception as e:
            self.log(f"记录执行日志失败: {str(e)}")
    
    def hex_to_ascii(self):
        """16进制转ASCII"""
        try:
            # 获取输入的16进制数据
            input_data = self.hex_to_ascii_var.get().strip()
            if not input_data:
                self.hex_to_ascii_result_var.set("请输入16进制数据")
                return
            
            # 解析16进制数据
            data = bytearray()
            if ' ' in input_data:
                # 有空格分隔的情况
                hex_bytes = input_data.split()
                for hex_byte in hex_bytes:
                    data.append(int(hex_byte, 16))
            else:
                # 没有空格分隔的情况，每两个字符分割
                if len(input_data) % 2 != 0:
                    self.hex_to_ascii_result_var.set("16进制数据长度必须为偶数")
                    return
                for i in range(0, len(input_data), 2):
                    hex_byte = input_data[i:i+2]
                    data.append(int(hex_byte, 16))
            
            # 尝试识别和去除帧头、帧尾、CRC等信息
            processed_data = bytearray()
            index = 0
            while index < len(data):
                # 寻找FE FE帧头
                if index + 1 < len(data) and data[index] == 0xFE and data[index + 1] == 0xFE:
                    # 检查最小帧长度
                    if index + 8 >= len(data):
                        index += 2  # 跳过当前FE FE
                        continue
                    
                    # 提取各个字段
                    message_id = data[index + 2]
                    sequence = data[index + 3]
                    payload_length = data[index + 4]
                    
                    # 计算期望的帧长度
                    expected_length = 8 + payload_length
                    
                    # 检查帧长度
                    if index + expected_length > len(data):
                        index += 2  # 跳过当前FE FE
                        continue
                    
                    # 提取载荷
                    payload = data[index + 5:index + 5 + payload_length]
                    frame_tail = data[index + 5 + payload_length + 2]
                    
                    # 验证帧尾
                    if frame_tail == 0xFA:
                        # 添加载荷到处理后的数据
                        processed_data.extend(payload)
                        # 移动到下一个帧
                        index += expected_length
                    else:
                        index += 2  # 跳过当前FE FE
                else:
                    # 不是帧头，直接添加到处理后的数据
                    processed_data.append(data[index])
                    index += 1
            
            # 如果没有找到帧结构，使用原始数据
            if not processed_data:
                processed_data = data
            
            # 转换为ASCII
            ascii_str = processed_data.decode('utf-8', errors='replace')
            
            # 显示结果
            self.hex_to_ascii_result_var.set(ascii_str)
            self.log(f"16进制转ASCII成功: 输入={input_data}, 结果={ascii_str}")
        except Exception as e:
            self.hex_to_ascii_result_var.set(f"转换失败: {str(e)}")
            self.log(f"16进制转ASCII失败: {str(e)}")
    
    def ascii_to_hex(self):
        """ASCII转16进制"""
        try:
            # 获取输入的ASCII数据
            input_data = self.ascii_to_hex_var.get().strip()
            if not input_data:
                self.ascii_to_hex_result_var.set("请输入ASCII数据")
                return
            
            # 转换为16进制
            hex_str = ' '.join(f'{ord(c):02X}' for c in input_data)
            
            # 显示结果
            self.ascii_to_hex_result_var.set(hex_str)
            self.log(f"ASCII转16进制成功: 输入={input_data}, 结果={hex_str}")
        except Exception as e:
            self.ascii_to_hex_result_var.set(f"转换失败: {str(e)}")
            self.log(f"ASCII转16进制失败: {str(e)}")
    


    def init_test_modules(self):
        """初始化测试模块"""
        # 外设测试模块（使用新的send_command方法）
        self.peripheral_test_module = PeripheralTestModule(self, self.notebook, self.send_command, self.log)
        self.peripheral_test_module.create_peripheral_tab()
        
        # 创建OTA升级标签页
        from ui.modules.ota_upgrade import OTAUpgradeModule
        self.ota_upgrade_module = OTAUpgradeModule(self, self.notebook, self.serial_comm, self.log)
        
        # 创建效率标签页（放在外设测试后面）
        self.create_tool_tab()
        
        # 创建稳定性测试标签页
        self.create_stability_test_tab()


    
    def create_stability_test_tab(self):
        """创建稳定性测试标签页"""
        stability_tab = ttk.Frame(self.notebook)
        self.notebook.add(stability_tab, text="稳定性测试")
        
        # 测试配置区域
        config_frame = ttk.LabelFrame(stability_tab, text="测试配置")
        config_frame.pack(padx=10, pady=10, fill=tk.X)
        
        # 测试时间设置
        time_frame = ttk.Frame(config_frame)
        time_frame.pack(padx=10, pady=5, fill=tk.X)
        ttk.Label(time_frame, text="测试时间:").pack(side=tk.LEFT, padx=5, pady=5)
        self.stability_test_hours_var = tk.StringVar(value="0")
        ttk.Entry(time_frame, textvariable=self.stability_test_hours_var, width=5).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(time_frame, text="小时").pack(side=tk.LEFT, padx=5, pady=5)
        self.stability_test_minutes_var = tk.StringVar(value="1")
        ttk.Entry(time_frame, textvariable=self.stability_test_minutes_var, width=5).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(time_frame, text="分钟").pack(side=tk.LEFT, padx=5, pady=5)
        
        # 测试次数设置
        count_frame = ttk.Frame(config_frame)
        count_frame.pack(padx=10, pady=5, fill=tk.X)
        ttk.Label(count_frame, text="测试次数:").pack(side=tk.LEFT, padx=5, pady=5)
        self.stability_test_max_count_var = tk.StringVar(value="0")
        ttk.Entry(count_frame, textvariable=self.stability_test_max_count_var, width=10).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(count_frame, text="（0表示无限次）").pack(side=tk.LEFT, padx=5, pady=5)
        
        # 测试命令设置
        cmd_frame = ttk.Frame(config_frame)
        cmd_frame.pack(padx=10, pady=5, fill=tk.X)
        ttk.Label(cmd_frame, text="测试命令:").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(cmd_frame, text="（每行一个命令）").pack(side=tk.LEFT, padx=5, pady=5)
        self.stability_test_cmd_text = tk.Text(cmd_frame, height=3, width=30, wrap=tk.WORD)
        self.stability_test_cmd_text.pack(side=tk.LEFT, padx=5, pady=5)
        self.stability_test_cmd_text.insert(tk.END, "$X")
        
        # 发送间隔设置
        interval_frame = ttk.Frame(config_frame)
        interval_frame.pack(padx=10, pady=5, fill=tk.X)
        ttk.Label(interval_frame, text="发送间隔（秒）:").pack(side=tk.LEFT, padx=5, pady=5)
        self.stability_test_interval_var = tk.StringVar(value="1")
        ttk.Entry(interval_frame, textvariable=self.stability_test_interval_var, width=10).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(interval_frame, text="秒").pack(side=tk.LEFT, padx=5, pady=5)
        
        # 测试结果显示区域
        result_frame = ttk.LabelFrame(stability_tab, text="测试结果")
        result_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 测试结果文本框
        self.stability_test_text = tk.Text(result_frame, height=10, wrap=tk.WORD)
        self.stability_test_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 统计数据显示区域
        stats_frame = ttk.LabelFrame(stability_tab, text="统计数据")
        stats_frame.pack(padx=10, pady=10, fill=tk.X)
        
        # 统计数据网格
        stats_grid = ttk.Frame(stats_frame)
        stats_grid.pack(padx=10, pady=5, fill=tk.X)
        
        # 测试次数
        ttk.Label(stats_grid, text="测试次数:").grid(row=0, column=0, padx=10, pady=5, sticky=tk.W)
        self.stability_test_count_var = tk.StringVar(value="0")
        ttk.Label(stats_grid, textvariable=self.stability_test_count_var).grid(row=0, column=1, padx=10, pady=5, sticky=tk.W)
        
        # 成功次数
        ttk.Label(stats_grid, text="成功次数:").grid(row=0, column=2, padx=10, pady=5, sticky=tk.W)
        self.stability_test_success_var = tk.StringVar(value="0")
        ttk.Label(stats_grid, textvariable=self.stability_test_success_var).grid(row=0, column=3, padx=10, pady=5, sticky=tk.W)
        
        # 成功率
        ttk.Label(stats_grid, text="成功率:").grid(row=1, column=0, padx=10, pady=5, sticky=tk.W)
        self.stability_test_success_rate_var = tk.StringVar(value="0%")
        ttk.Label(stats_grid, textvariable=self.stability_test_success_rate_var).grid(row=1, column=1, padx=10, pady=5, sticky=tk.W)
        
        # 平均响应时间
        ttk.Label(stats_grid, text="平均响应时间:").grid(row=1, column=2, padx=10, pady=5, sticky=tk.W)
        self.stability_test_avg_time_var = tk.StringVar(value="0ms")
        ttk.Label(stats_grid, textvariable=self.stability_test_avg_time_var).grid(row=1, column=3, padx=10, pady=5, sticky=tk.W)
        
        # 响应数据正确率
        ttk.Label(stats_grid, text="响应数据正确率:").grid(row=2, column=0, padx=10, pady=5, sticky=tk.W)
        self.stability_test_accuracy_var = tk.StringVar(value="0%")
        ttk.Label(stats_grid, textvariable=self.stability_test_accuracy_var).grid(row=2, column=1, padx=10, pady=5, sticky=tk.W)
        
        # 最长响应时间指令
        ttk.Label(stats_grid, text="最长响应时间指令:").grid(row=3, column=0, padx=10, pady=5, sticky=tk.W)
        self.stability_test_max_time_cmd_var = tk.StringVar(value="无")
        ttk.Label(stats_grid, textvariable=self.stability_test_max_time_cmd_var).grid(row=3, column=1, padx=10, pady=5, sticky=tk.W)
        
        # 最长响应时间
        ttk.Label(stats_grid, text="最长响应时间:").grid(row=3, column=2, padx=10, pady=5, sticky=tk.W)
        self.stability_test_max_time_value_var = tk.StringVar(value="0ms")
        ttk.Label(stats_grid, textvariable=self.stability_test_max_time_value_var).grid(row=3, column=3, padx=10, pady=5, sticky=tk.W)
        
        # 操作按钮
        button_frame = ttk.Frame(stability_tab)
        button_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(button_frame, text="开始测试", command=self.start_stability_test, style="Accent.TButton").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(button_frame, text="停止测试", command=self.stop_stability_test, style="Accent.TButton").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(button_frame, text="解锁", command=self.stability_test_unlock, style="Accent.TButton").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(button_frame, text="急停", command=self.emergency_stop, style="Accent.TButton").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(button_frame, text="导出结果", command=self.export_stability_test, style="Accent.TButton").pack(side=tk.LEFT, padx=5, pady=5)
        
        # 测试状态
        self.stability_test_running = False
        self.stability_test_timer = None
        self.stability_test_start_time = None
        self.stability_test_results = []

    def stability_test_unlock(self):
        """在稳定性测试页面发送解锁指令"""
        try:
            # 检查串口是否连接
            if not self.serial_comm.is_connected():
                messagebox.showerror("错误", "串口未连接")
                return
            
            # 固定的解锁指令
            unlock_cmd = "$X"
            fixed_command = "FE FE 01 00 02 24 58 28 2F FA"
            
            # 解析十六进制指令
            hex_bytes = fixed_command.split()
            frame = bytes([int(b, 16) for b in hex_bytes])
            
            # 记录DEBUG日志
            self.log(f"[DEBUG] 解锁指令准备: 命令={unlock_cmd}, 十六进制={fixed_command}", "DEBUG")
            
            # 记录日志
            self.log(f"发送解锁指令: {unlock_cmd} -> {fixed_command}")
            
            # 显示解锁操作
            self.stability_test_text.insert(tk.END, f"正在发送解锁指令...\n")
            self.stability_test_text.see(tk.END)
            self.root.update_idletasks()
            
            # 记录DEBUG日志
            self.log(f"[DEBUG] 开始发送解锁指令", "DEBUG")
            
            # 发送命令
            success, response_info = self.serial_comm.send_command(frame)
            
            # 记录DEBUG日志
            self.log(f"[DEBUG] 发送命令结果: success={success}, response_info={response_info}", "DEBUG")
            
            response = response_info.get('raw', b'') if success else b''
            frames = response_info.get('frames', []) if success else []
            
            # 记录DEBUG日志
            self.log(f"[DEBUG] 响应数据: response={response}, frames={frames}", "DEBUG")
            
            if response or frames:
                # 计算一次十六进制字符串
                hex_response = ' '.join(f'{b:02X}' for b in response)
                # 显示响应
                self.stability_test_text.insert(tk.END, f"收到响应: {hex_response}\n")
                self.stability_test_text.see(tk.END)
                # 记录日志
                self.log(f"解锁指令发送成功，收到响应: {hex_response}")
                # 记录DEBUG日志
                self.log(f"[DEBUG] 解锁指令执行成功", "DEBUG")
            else:
                # 显示失败结果
                self.stability_test_text.insert(tk.END, f"未收到响应\n")
                self.stability_test_text.see(tk.END)
                # 记录日志
                self.log("发送解锁指令失败，未收到响应")
                # 记录DEBUG日志
                self.log(f"[DEBUG] 解锁指令执行失败: 未收到响应", "DEBUG")
        except Exception as e:
            self.log(f"发送解锁指令失败: {str(e)}")
            # 记录DEBUG日志
            self.log(f"[DEBUG] 解锁指令执行异常: {str(e)}", "DEBUG")
            messagebox.showerror("错误", f"发送解锁指令失败: {str(e)}")

    def start_stability_test(self):
        """开始稳定性测试"""
        if self.stability_test_running:
            messagebox.showinfo("提示", "测试已经在运行中")
            return
        
        # 重置测试数据
        self.stability_test_results = []
        self.stability_test_count_var.set("0")
        self.stability_test_success_var.set("0")
        self.stability_test_success_rate_var.set("0%")
        self.stability_test_avg_time_var.set("0ms")
        self.stability_test_accuracy_var.set("0%")
        self.stability_test_max_time_cmd_var.set("无")
        self.stability_test_max_time_value_var.set("0ms")
        self.stability_test_text.delete(1.0, tk.END)
        
        # 获取当前消息类型
        message_type = self.main_control_message_type_var.get()
        
        # 从输入框获取校验后的序列号作为起始序列号
        try:
            # 尝试将输入框中的值解析为十六进制
            if message_type == "队列消息":
                self.stability_test_sequence = int(self.queue_sequence_var.get(), 16)
            else:
                self.stability_test_sequence = int(self.real_time_sequence_var.get(), 16)
            # 确保序列号在0-255的范围内
            self.stability_test_sequence = self.stability_test_sequence % 256
            self.stability_test_text.insert(tk.END, f"使用校验后的{message_type}序列号作为起始序列号: 0x{self.stability_test_sequence:02X}\n")
        except ValueError:
            try:
                # 如果十六进制解析失败，尝试解析为十进制
                if message_type == "队列消息":
                    self.stability_test_sequence = int(self.queue_sequence_var.get())
                else:
                    self.stability_test_sequence = int(self.real_time_sequence_var.get())
                # 确保序列号在0-255的范围内
                self.stability_test_sequence = self.stability_test_sequence % 256
                self.stability_test_text.insert(tk.END, f"使用校验后的{message_type}序列号作为起始序列号: 0x{self.stability_test_sequence:02X}\n")
            except ValueError:
                # 如果都失败，使用默认值0
                self.stability_test_sequence = 0
                self.stability_test_text.insert(tk.END, f"使用默认序列号作为起始序列号: 0x{self.stability_test_sequence:02X}\n")
        
        # 获取测试配置
        try:
            test_hours = int(self.stability_test_hours_var.get())
            test_minutes = int(self.stability_test_minutes_var.get())
            test_max_count = int(self.stability_test_max_count_var.get())
            test_cmds = self.stability_test_cmd_text.get(1.0, tk.END).strip().split('\n')
            # 过滤空命令
            test_cmds = [cmd.strip() for cmd in test_cmds if cmd.strip()]
            test_interval = float(self.stability_test_interval_var.get())
        except ValueError:
            messagebox.showerror("错误", "测试配置参数无效")
            return
        
        if not test_cmds:
            messagebox.showerror("错误", "请输入测试命令")
            return
        
        # 开始测试
        self.stability_test_running = True
        self.stability_test_start_time = time.time()
        self.stability_test_end_time = self.stability_test_start_time + test_hours * 3600 + test_minutes * 60
        self.stability_test_max_count = test_max_count
        
        # 记录日志
        self.log(f"开始稳定性测试，持续 {test_hours} 小时 {test_minutes} 分钟，测试命令: {', '.join(test_cmds)}")
        
        # 开始测试循环
        self.current_cmd_index = 0
        self.test_cmds = test_cmds
        self.run_stability_test(test_interval)
    
    def run_stability_test(self, test_interval):
        """运行稳定性测试"""
        if not self.stability_test_running:
            return
        
        # 检查测试是否超时
        if time.time() > self.stability_test_end_time:
            self.stop_stability_test()
            return
        
        # 检查测试次数是否达到上限
        current_count = len(self.stability_test_results)
        if self.stability_test_max_count > 0 and current_count >= self.stability_test_max_count:
            self.stop_stability_test()
            return
        
        # 获取当前测试命令
        test_cmd = self.test_cmds[self.current_cmd_index]
        
        # 发送测试命令
        start_time = time.time()
        try:
            # 构建协议帧
            message_type = "队列消息"
            payload = test_cmd
            
            # 确定消息ID
            message_id = 0x01 if message_type == "队列消息" else 0x04
            
            # 构建帧
            frame_header = b'\xFE\xFE'
            frame_tail = b'\xFA'
            
            # 处理载荷
            payload_bytes = payload.encode('utf-8')
            payload_length = len(payload_bytes)
            
            # 构建帧内容
            frame = bytearray(frame_header)
            frame.extend(message_id.to_bytes(1, byteorder='big'))
            # 使用稳定性测试专用序列号
            sequence = self.stability_test_sequence
            frame.extend(sequence.to_bytes(1, byteorder='big'))
            frame.extend(payload_length.to_bytes(1, byteorder='big'))
            frame.extend(payload_bytes)
            
            # 计算CRC
            from utils.crc_utils import calculate_crc
            crc = calculate_crc(frame)
            frame.extend(crc.to_bytes(2, byteorder='big'))
            frame.extend(frame_tail)
            
            # 发送命令
            if hasattr(self, 'serial_comm') and self.serial_comm and self.serial_comm.is_connected:
                # 将bytearray转换为bytes类型，避免被send_command方法重新构建帧
                frame_bytes = bytes(frame)
                success_flag, response_data = self.serial_comm.send_command(frame_bytes)
                end_time = time.time()
                response_time = (end_time - start_time) * 1000  # 转换为毫秒
                
                # 校验响应
                # 只要有响应数据就是成功
                success = success_flag and response_data is not None
                accuracy = 100 if success else 0
                
                # 格式化发送和响应数据
                send_data = ' '.join(f'{b:02X}' for b in frame_bytes)
                if isinstance(response_data, bytes):
                    response_hex = ' '.join(f'{b:02X}' for b in response_data)
                else:
                    response_hex = str(response_data)
                
                # 记录测试结果
                self.stability_test_results.append({
                    'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'command': test_cmd,
                    'success': success,
                    'response_time': response_time,
                    'accuracy': accuracy,
                    'response': response_data,
                    'send_data': send_data,
                    'response_data': response_hex,
                    'error': None if success_flag else response_data
                })
                
                # 更新统计数据
                self.update_stability_test_stats()
                
                # 显示测试结果
                if success:
                    result_str = f"[{time.strftime('%H:%M:%S')}] 发送: {test_cmd} | 响应: 成功 | 响应时间: {response_time:.2f}ms\n"
                    result_str += f"发送数据: {send_data}\n"
                    result_str += f"响应数据: {response_hex}\n"
                else:
                    result_str = f"[{time.strftime('%H:%M:%S')}] 发送: {test_cmd} | 响应: 失败 | 响应时间: {response_time:.2f}ms\n"
                    result_str += f"发送数据: {send_data}\n"
                    result_str += f"响应数据: {response_hex}\n"
                    result_str += f"失败原因: {response_data if not success_flag else '无响应'}\n"
                self.stability_test_text.insert(tk.END, result_str)
                self.stability_test_text.see(tk.END)
                
                # 序列号自增，0-FF循环
                self.stability_test_sequence = (self.stability_test_sequence + 1) % 256
            else:
                # 串口未连接
                end_time = time.time()
                response_time = (end_time - start_time) * 1000
                
                # 格式化发送数据
                frame_bytes = bytes(frame)
                send_data = ' '.join(f'{b:02X}' for b in frame_bytes)
                response_data = "无"
                error = "串口未连接"
                
                # 记录测试结果
                self.stability_test_results.append({
                    'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'command': test_cmd,
                    'success': False,
                    'response_time': response_time,
                    'accuracy': 0,
                    'response': "串口未连接",
                    'send_data': send_data,
                    'response_data': response_data,
                    'error': error
                })
                
                # 更新统计数据
                self.update_stability_test_stats()
                
                # 显示测试结果
                result_str = f"[{time.strftime('%H:%M:%S')}] 发送: {test_cmd} | 响应: 失败 | 响应时间: {response_time:.2f}ms\n"
                result_str += f"发送数据: {send_data}\n"
                result_str += f"响应数据: {response_data}\n"
                result_str += f"失败原因: {error}\n"
                self.stability_test_text.insert(tk.END, result_str)
                self.stability_test_text.see(tk.END)
                
                # 串口未连接时自动停止测试
                self.stop_stability_test()
        except Exception as e:
            end_time = time.time()
            response_time = (end_time - start_time) * 1000
            
            # 格式化发送数据
            frame_bytes = bytes(frame)
            send_data = ' '.join(f'{b:02X}' for b in frame_bytes)
            response_data = "无"
            error = str(e)
            
            # 记录测试结果
            self.stability_test_results.append({
                'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
                'command': test_cmd,
                'success': False,
                'response_time': response_time,
                'accuracy': 0,
                'response': f"错误: {error}",
                'send_data': send_data,
                'response_data': response_data,
                'error': error
            })
            
            # 更新统计数据
            self.update_stability_test_stats()
            
            # 显示测试结果
            result_str = f"[{time.strftime('%H:%M:%S')}] 发送: {test_cmd} | 响应: 失败 | 响应时间: {response_time:.2f}ms\n"
            result_str += f"发送数据: {send_data}\n"
            result_str += f"响应数据: {response_data}\n"
            result_str += f"失败原因: {error}\n"
            self.stability_test_text.insert(tk.END, result_str)
            self.stability_test_text.see(tk.END)
            
            # 序列号自增，0-FF循环
            self.stability_test_sequence = (self.stability_test_sequence + 1) % 256
        
        # 更新命令索引，循环执行
        self.current_cmd_index = (self.current_cmd_index + 1) % len(self.test_cmds)
        
        # 安排下一次测试
        # 当发送间隔为0秒时，设置为500毫秒，避免界面卡死
        if test_interval == 0:
            actual_interval = 0.5  # 500毫秒
        else:
            actual_interval = test_interval
        self.stability_test_timer = self.root.after(int(actual_interval * 1000), self.run_stability_test, actual_interval)
    
    def stop_stability_test(self):
        """停止稳定性测试"""
        if not self.stability_test_running:
            return
        
        # 取消定时器
        if self.stability_test_timer:
            self.root.after_cancel(self.stability_test_timer)
            self.stability_test_timer = None
        
        # 停止测试
        self.stability_test_running = False
        
        # 记录日志
        test_duration = time.time() - self.stability_test_start_time
        hours, remainder = divmod(test_duration, 3600)
        minutes, seconds = divmod(remainder, 60)
        self.log(f"稳定性测试停止，持续时间: {int(hours)}小时{int(minutes)}分钟{int(seconds)}秒")
        
        # 显示测试完成信息
        completion_str = f"\n测试完成，持续时间: {int(hours)}小时{int(minutes)}分钟{int(seconds)}秒\n"
        self.stability_test_text.insert(tk.END, completion_str)
        self.stability_test_text.see(tk.END)
        
        # 生成测试结果图表
        if self.stability_test_results:
            self.generate_stability_test_charts()
    
    def generate_stability_test_charts(self):
        """生成稳定性测试结果图表"""
        try:
            # 配置matplotlib使用中文字体
            plt.rcParams['font.sans-serif'] = ['SimHei', 'DejaVu Sans']  # 用来正常显示中文标签
            plt.rcParams['axes.unicode_minus'] = False  # 用来正常显示负号
            
            # 创建图表窗口
            chart_window = tk.Toplevel(self.root)
            chart_window.title("稳定性测试结果图表")
            chart_window.geometry("1200x800")
            
            # 提取测试数据
            timestamps = []
            response_times = []
            success_status = []
            commands = []
            
            for result in self.stability_test_results:
                timestamps.append(result['timestamp'])
                response_times.append(result['response_time'])
                success_status.append(1 if result['success'] else 0)
                commands.append(result['command'])
            
            # 创建主框架
            main_frame = ttk.Frame(chart_window)
            main_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
            
            # 1. 响应时间趋势图
            response_time_frame = ttk.LabelFrame(main_frame, text="响应时间趋势")
            response_time_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
            
            fig1, ax1 = plt.subplots(figsize=(10, 4))
            ax1.plot(range(len(response_times)), response_times, marker='o', markersize=2, linestyle='-', color='b')
            ax1.set_xlabel('测试次数')
            ax1.set_ylabel('响应时间 (ms)')
            ax1.set_title('响应时间趋势')
            ax1.grid(True, alpha=0.3)
            
            canvas1 = FigureCanvasTkAgg(fig1, master=response_time_frame)
            canvas1.draw()
            canvas1.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            
            # 2. 成功率饼图
            success_rate_frame = ttk.LabelFrame(main_frame, text="测试结果分布")
            success_rate_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
            
            success_count = sum(success_status)
            failure_count = len(success_status) - success_count
            
            fig2, ax2 = plt.subplots(figsize=(6, 6))
            ax2.pie([success_count, failure_count], labels=['成功', '失败'], autopct='%1.1f%%', startangle=90)
            ax2.axis('equal')  # 保证饼图是正圆形
            ax2.set_title('测试结果分布')
            
            canvas2 = FigureCanvasTkAgg(fig2, master=success_rate_frame)
            canvas2.draw()
            canvas2.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            
            # 3. 命令执行频率柱状图
            command_frame = ttk.LabelFrame(main_frame, text="命令执行频率")
            command_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
            
            # 统计命令执行次数
            command_counts = {}
            for cmd in commands:
                if cmd in command_counts:
                    command_counts[cmd] += 1
                else:
                    command_counts[cmd] = 1
            
            # 处理命令名称，确保特殊字符不会导致解析错误
            cmd_names = []
            cmd_counts = []
            for cmd, count in command_counts.items():
                # 清理命令字符串，确保它可以被正确显示
                try:
                    # 对命令字符串进行安全处理
                    safe_cmd = str(cmd)[:20]  # 限制长度
                    cmd_names.append(safe_cmd)
                    cmd_counts.append(count)
                except Exception:
                    # 如果处理失败，使用占位符
                    cmd_names.append("未知命令")
                    cmd_counts.append(count)
            
            fig3, ax3 = plt.subplots(figsize=(10, 4))
            ax3.bar(range(len(cmd_names)), cmd_counts, color='g')
            ax3.set_xlabel('命令')
            ax3.set_ylabel('执行次数')
            ax3.set_title('命令执行频率')
            ax3.set_xticks(range(len(cmd_names)))
            ax3.set_xticklabels(cmd_names, rotation=45, ha='right')
            ax3.grid(True, alpha=0.3, axis='y')
            
            canvas3 = FigureCanvasTkAgg(fig3, master=command_frame)
            canvas3.draw()
            canvas3.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            
            # 调整布局
            plt.tight_layout()
            
        except Exception as e:
            self.log(f"生成图表失败: {str(e)}")
            messagebox.showerror("错误", f"生成图表失败: {str(e)}")
    
    def update_stability_test_stats(self):
        """更新稳定性测试统计数据"""
        total_tests = len(self.stability_test_results)
        if total_tests == 0:
            return
        
        # 计算成功次数
        success_count = sum(1 for result in self.stability_test_results if result['success'])
        
        # 计算成功率
        success_rate = (success_count / total_tests) * 100
        
        # 计算平均响应时间
        total_response_time = sum(result['response_time'] for result in self.stability_test_results)
        avg_response_time = total_response_time / total_tests
        
        # 计算响应数据正确率
        total_accuracy = sum(result['accuracy'] for result in self.stability_test_results)
        avg_accuracy = total_accuracy / total_tests
        
        # 按指令统计响应时间
        command_response_times = {}
        command_counts = {}
        
        for result in self.stability_test_results:
            cmd = result['command']
            if cmd not in command_response_times:
                command_response_times[cmd] = 0
                command_counts[cmd] = 0
            command_response_times[cmd] += result['response_time']
            command_counts[cmd] += 1
        
        # 计算每个指令的平均响应时间
        command_avg_times = {}
        for cmd, total_time in command_response_times.items():
            command_avg_times[cmd] = total_time / command_counts[cmd]
        
        # 找出响应时间最长的指令
        if command_avg_times:
            max_time_cmd = max(command_avg_times, key=command_avg_times.get)
            max_time_value = command_avg_times[max_time_cmd]
            # 更新UI显示最长响应时间的指令
            self.stability_test_max_time_cmd_var.set(max_time_cmd)
            self.stability_test_max_time_value_var.set(f"{max_time_value:.2f}ms")
        
        # 更新UI
        self.stability_test_count_var.set(str(total_tests))
        self.stability_test_success_var.set(str(success_count))
        self.stability_test_success_rate_var.set(f"{success_rate:.2f}%")
        self.stability_test_avg_time_var.set(f"{avg_response_time:.2f}ms")
        self.stability_test_accuracy_var.set(f"{avg_accuracy:.2f}%")
    
    def export_stability_test(self):
        """导出稳定性测试结果"""
        if not self.stability_test_results:
            messagebox.showinfo("提示", "没有测试结果可以导出")
            return
        
        # 选择导出文件路径
        file_path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV文件", "*.csv"), ("所有文件", "*.*")],
            title="导出测试结果"
        )
        
        if not file_path:
            return
        
        try:
            # 写入CSV文件
            with open(file_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                # 写入表头
                writer.writerow(['时间', '命令', '是否成功', '响应时间(ms)', '正确率(%)', '响应'])
                # 写入数据
                for result in self.stability_test_results:
                    writer.writerow([
                        result['timestamp'],
                        result['command'],
                        '是' if result['success'] else '否',
                        f"{result['response_time']:.2f}",
                        f"{result['accuracy']:.2f}",
                        str(result['response'])
                    ])
            
            messagebox.showinfo("成功", f"测试结果已导出到: {file_path}")
            self.log(f"稳定性测试结果已导出到: {file_path}")
        except Exception as e:
            messagebox.showerror("错误", f"导出失败: {str(e)}")
            self.log(f"导出稳定性测试结果失败: {str(e)}")

    def send_command(self, command):
        """发送外设指令（与主控测试模块协议同步）"""
        try:
            # 构建协议帧
            message_type = "队列消息"
            payload = command
            
            # 确定消息ID
            message_id = 0x01 if message_type == "队列消息" else 0x04
            
            # 构建帧
            frame_header = b'\xFE\xFE'
            frame_tail = b'\xFA'
            
            # 处理载荷
            payload_bytes = payload.encode('utf-8')
            payload_length = len(payload_bytes)
            
            # 确定消息类型和序列号
            message_type = "队列消息"  # 外设测试默认使用队列消息
            if message_type == "队列消息":
                sequence = int(self.queue_sequence_var.get(), 16)
            else:
                sequence = int(self.real_time_sequence_var.get(), 16)
            
            # 构建帧内容
            frame = bytearray(frame_header)
            frame.extend(message_id.to_bytes(1, byteorder='big'))
            frame.extend(sequence.to_bytes(1, byteorder='big'))
            frame.extend(payload_length.to_bytes(1, byteorder='big'))
            frame.extend(payload_bytes)
            
            # 计算CRC（与主控测试模块一致）
            from utils.crc_utils import calculate_crc
            crc = calculate_crc(frame)
            frame.extend(crc.to_bytes(2, byteorder='big'))
            frame.extend(frame_tail)
            
            # 检查串口是否连接
            if not self.serial_comm.is_connected():
                self.log(f"发送指令失败: 串口未连接 - {command}")
                return
            
            # 记录日志
            hex_frame = ' '.join(f'{b:02X}' for b in frame)
            self.log(f"发送外设指令: {command} -> {hex_frame}")
            
            # 直接使用串口write方法发送数据
            self.serial_comm.serial_port.write(frame)
            
            # 直接从串口读取响应数据
            import time
            response = b''
            start_time = time.time()
            # 等待响应数据，最多等待3秒
            while time.time() - start_time < 3:
                if self.serial_comm.serial_port.in_waiting > 0:
                    data = self.serial_comm.serial_port.read(self.serial_comm.serial_port.in_waiting)
                    response += data
                    # 检查是否收到完整的帧（以FA结尾）
                    if b'\xFA' in response:
                        # 等待一小段时间，确保所有数据都已接收
                        time.sleep(0.1)
                        # 读取剩余数据
                        if self.serial_comm.serial_port.in_waiting > 0:
                            data = self.serial_comm.serial_port.read(self.serial_comm.serial_port.in_waiting)
                            response += data
                        break
                time.sleep(0.01)
            
            # 记录接收到的响应数据
            if response:
                self.log(f"直接读取到外设响应数据: {response.hex().upper()}")
            else:
                self.log(f"未接收到外设响应数据: {command}")
            
            if response:
                # 计算一次十六进制字符串
                hex_response = ' '.join(f'{b:02X}' for b in response)
                # 显示原始响应数据
                if hasattr(self, 'peripheral_test_module') and hasattr(self.peripheral_test_module, 'result_text'):
                    self.peripheral_test_module.result_text.delete(1.0, tk.END)
                    # 显示发送的原始帧
                    self.peripheral_test_module.result_text.insert(tk.END, f"发送的原始帧 (十六进制):\n{hex_frame}\n\n")
                    
                    # 解析发送帧的载荷数据
                    try:
                        # 检查是否是完整的帧
                        if len(frame) >= 9 and frame[:2] == b'\xFE\xFE' and frame[-1] == 0xFA:
                            # 提取载荷长度
                            payload_length = frame[4]
                            # 提取载荷数据
                            if payload_length > 0 and len(frame) >= 5 + payload_length + 2 + 1:
                                payload = frame[5:5+payload_length]
                                # 显示发送帧的载荷数据
                                self.peripheral_test_module.result_text.insert(tk.END, "发送帧载荷数据:\n")
                                try:
                                    payload_str = payload.decode('utf-8')
                                    # 检查是否为可打印字符
                                    if all(32 <= ord(c) <= 126 or c in '\r\n\t' for c in payload_str):
                                        self.peripheral_test_module.result_text.insert(tk.END, f"  文本格式: {payload_str}\n")
                                    # 显示十六进制格式
                                    hex_str = ' '.join(f'{b:02X}' for b in payload)
                                    self.peripheral_test_module.result_text.insert(tk.END, f"  十六进制格式: {hex_str}\n")
                                    
                                    # 解析载荷数据中的告警信息和状态信息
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
                                                    self.peripheral_test_module.result_text.insert(tk.END, f"  告警解释: {alarm_code_map[alarm_num]}\n")
                                                else:
                                                    self.peripheral_test_module.result_text.insert(tk.END, f"  错误解释: {alarm_code_map[alarm_num]}\n")
                                        # 解析状态信息
                                        elif payload_str in ['Ready', 'Moving', 'Pause', 'Homing']:
                                            status_map = {
                                                'Ready': '空闲',
                                                'Moving': '加工',
                                                'Pause': '暂停',
                                                'Homing': '回零'
                                            }
                                            if payload_str in status_map:
                                                self.peripheral_test_module.result_text.insert(tk.END, f"  状态解释: {status_map[payload_str]}\n")
                                except:
                                    # 解码失败，显示为十六进制
                                    hex_str = ' '.join(f'{b:02X}' for b in payload)
                                    self.peripheral_test_module.result_text.insert(tk.END, f"  十六进制格式: {hex_str}\n")
                                self.peripheral_test_module.result_text.insert(tk.END, "\n")
                    except:
                        pass
                    
                    # 显示原始响应数据
                    self.peripheral_test_module.result_text.insert(tk.END, f"原始响应数据 (十六进制):\n{hex_response}\n\n")
                    
                    # 提取并显示载荷数据
                    index = 0
                    response_data = response
                    while index < len(response_data):
                        # 寻找帧头 FE FE
                        if response_data[index:index+2] == b'\xFE\xFE':
                            # 提取消息ID
                            message_id = response_data[index+2]
                            # 提取载荷长度
                            payload_length = response_data[index+4]
                            # 计算帧长度
                            frame_length = 2 + 1 + 1 + 1 + payload_length + 2 + 1  # FE FE + 消息ID + 序列号 + 载荷长度 + 载荷 + CRC + FA
                            
                            if index + frame_length <= len(response_data):
                                # 提取载荷
                                payload = response_data[index+5:index+5+payload_length]
                                # 提取帧尾
                                frame_tail = response_data[index+5+payload_length+2]
                                
                                if frame_tail == 0xFA and payload_length > 0:
                                    # 显示载荷数据
                                    self.peripheral_test_module.result_text.insert(tk.END, "载荷数据:\n")
                                    try:
                                        payload_str = payload.decode('utf-8')
                                        # 检查是否为可打印字符
                                        if all(32 <= ord(c) <= 126 or c in '\r\n\t' for c in payload_str):
                                            self.peripheral_test_module.result_text.insert(tk.END, f"  文本格式: {payload_str}\n")
                                        # 显示十六进制格式
                                        hex_str = ' '.join(f'{b:02X}' for b in payload)
                                        self.peripheral_test_module.result_text.insert(tk.END, f"  十六进制格式: {hex_str}\n")
                                    except:
                                        # 解码失败，显示为十六进制
                                        hex_str = ' '.join(f'{b:02X}' for b in payload)
                                        self.peripheral_test_module.result_text.insert(tk.END, f"  十六进制格式: {hex_str}\n")
                                    self.peripheral_test_module.result_text.insert(tk.END, "\n")
                        index += 1
                    
                    # 解析响应帧
                    self.peripheral_test_module._parse_frame(response, "外设响应数据")
                else:
                    # 回退到主控测试模块的解析
                    self._parse_frame(response, "外设响应数据")
                self.log(f"接收外设响应: {hex_response}")
                
                # 检查是否是消息序号错误
                # 解析响应帧，检查是否有错误码0x03
                index = 0
                response_data = response
                sequence_error = False
                correct_sequence = None
                
                while index < len(response_data):
                    # 寻找帧头 FE FE
                    if response_data[index:index+2] == b'\xFE\xFE':
                        # 提取消息ID
                        message_id = response_data[index+2]
                        # 提取序列号
                        response_sequence = response_data[index+3]
                        # 提取载荷长度
                        payload_length = response_data[index+4]
                        # 计算帧长度
                        frame_length = 2 + 1 + 1 + 1 + payload_length + 2 + 1  # FE FE + 消息ID + 序列号 + 载荷长度 + 载荷 + CRC + FA
                        
                        if index + frame_length <= len(response_data):
                            # 提取载荷
                            payload = response_data[index+5:index+5+payload_length]
                            # 提取帧尾
                            frame_tail = response_data[index+5+payload_length+2]
                            
                            if frame_tail == 0xFA and payload_length > 0:
                                # 提取错误码
                                error_code = payload[0]
                                if error_code == 0x03:
                                    # 消息序号错误，使用响应中的序列号重新发送
                                    correct_sequence = response_sequence
                                    sequence_error = True
                                    self.log(f"消息序号错误，调整序列号为: {correct_sequence}")
                                    break
                    index += 1
                
                if sequence_error and correct_sequence is not None:
                    # 更新序列号
                    if message_type == "队列消息":
                        self.queue_sequence_var.set(f"{correct_sequence:X}")
                    else:
                        self.real_time_sequence_var.set(f"{correct_sequence:X}")
                    
                    # 重新构建帧并发送
                    self.log(f"重新发送外设指令: {command}")
                    
                    # 构建新的帧
                    new_frame = bytearray(frame_header)
                    new_frame.extend(message_id.to_bytes(1, byteorder='big'))
                    new_frame.extend(correct_sequence.to_bytes(1, byteorder='big'))
                    new_frame.extend(payload_length.to_bytes(1, byteorder='big'))
                    new_frame.extend(payload_bytes)
                    
                    # 计算CRC
                    crc = calculate_crc(new_frame)
                    new_frame.extend(crc.to_bytes(2, byteorder='big'))
                    new_frame.extend(frame_tail)
                    
                    # 发送新帧
                    self.serial_comm.serial_port.write(new_frame)
                    
                    # 记录日志
                    hex_new_frame = ' '.join(f'{b:02X}' for b in new_frame)
                    self.log(f"重新发送外设指令: {command} -> {hex_new_frame}")
                    
                    # 读取响应
                    new_response = b''
                    start_time = time.time()
                    while time.time() - start_time < 3:
                        if self.serial_comm.serial_port.in_waiting > 0:
                            data = self.serial_comm.serial_port.read(self.serial_comm.serial_port.in_waiting)
                            new_response += data
                            if b'\xFA' in new_response:
                                time.sleep(0.1)
                                if self.serial_comm.serial_port.in_waiting > 0:
                                    data = self.serial_comm.serial_port.read(self.serial_comm.serial_port.in_waiting)
                                    new_response += data
                                break
                        time.sleep(0.01)
                    
                    # 处理新响应
                    if new_response:
                        hex_new_response = ' '.join(f'{b:02X}' for b in new_response)
                        self.log(f"接收到重新发送的响应: {hex_new_response}")
                        
                        # 显示新响应
                        if hasattr(self, 'peripheral_test_module') and hasattr(self.peripheral_test_module, 'result_text'):
                            self.peripheral_test_module.result_text.insert(tk.END, f"重新发送的响应 (十六进制):\n{hex_new_response}\n\n")
                            # 解析新响应
                            self.peripheral_test_module._parse_frame(new_response, "重新发送的响应")
                        else:
                            # 回退到主控测试模块的解析
                            self._parse_frame(new_response, "重新发送的响应")
                    else:
                        self.log(f"未收到重新发送的响应: {command}")
                    
                    # 更新序列号
                    sequence = (correct_sequence + 1) % 256
                    if message_type == "队列消息":
                        self.queue_sequence_var.set(f"{sequence:X}")
                    else:
                        self.real_time_sequence_var.set(f"{sequence:X}")
                    
                    return
            else:
                self.log(f"未收到外设响应: {command}")
            
            # 更新序列号，与主控测试一致
            sequence = (sequence + 1) % 256
            if message_type == "队列消息":
                self.queue_sequence_var.set(f"{sequence:X}")
            else:
                self.real_time_sequence_var.set(f"{sequence:X}")
        except Exception as e:
            self.log(f"发送外设指令失败: {str(e)} - {command}")

    def on_close(self):
        """窗口关闭处理"""
        # 停止所有测试
        
        
        
        # 断开串口连接
        if hasattr(self, 'serial_comm'):
            self.serial_comm.disconnect()
        
        # 关闭窗口
        self.root.destroy()

if __name__ == "__main__":
    root = tk.Tk()
    app = MainWindow(root)
    root.mainloop()