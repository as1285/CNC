import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox, filedialog
import threading
import time
import sys
import os
import csv
import re
from utils.crc_utils import calculate_crc
from utils.grbl_errors import (
    GRBL_ERROR_CODE_EXPLANATIONS,
    enrich_grbl_error_lines,
    response_hex_contains_grbl_error,
)

# 添加项目根目录到Python模块搜索路径
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from core.serial_communication import SerialCommunication
from config.config import COMMON_COMMANDS, DEFAULT_BAUDRATE
from config.config_manager import ConfigManager
from ui.modules.peripheral_test import PeripheralTestModule
from ui.ui_style import (
    FONT_HEADING,
    FONT_MONO,
    FONT_MONO_HEADING,
    FONT_MONO_SMALL,
    FONT_STATUS,
    FONT_UI,
    PAD_PAGE,
    PAD_SECTION,
    configure_global_style,
    configure_main_window_layout,
)

def _payload_is_printable_ascii(payload: bytes) -> bool:
    """状态上报等文本流载荷：可打印 ASCII 时不应按队列协议解释首字节为错误码。"""
    if not payload:
        return False
    try:
        s = payload.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return bool(s) and all(32 <= ord(c) <= 126 or c in "\r\n\t" for c in s)


def _try_parse_raw_hex_protocol_frame(command) -> bytes | None:
    """若整段为已封装的 FE FE … FA 十六进制帧，返回原始字节；否则 None（交给 send_command 按载荷再封装）。"""
    if not isinstance(command, str):
        return None
    compact = "".join(command.strip().split())
    if len(compact) < 18 or len(compact) % 2:  # 至少 9 字节 = 18 个 hex 字符
        return None
    if not re.fullmatch(r"[0-9A-Fa-f]+", compact):
        return None
    try:
        raw = bytes.fromhex(compact)
    except ValueError:
        return None
    if len(raw) < 9 or raw[0:2] != b"\xFE\xFE" or raw[-1] != 0xFA:
        return None
    return raw


def _raw_frame_with_sequence_byte(frame: bytes, seq: int) -> bytes:
    """将 FE FE … FA 完整帧的第 4 字节（序号）改为 seq，并按协议重算 CRC（与主控组帧一致）。"""
    from utils.crc_utils import calculate_crc

    if len(frame) < 9 or frame[0:2] != b"\xFE\xFE" or frame[-1] != 0xFA:
        return frame
    plen = frame[4]
    if len(frame) != 8 + plen:
        return frame
    buf = bytearray(frame)
    buf[3] = seq & 0xFF
    prefix = bytes(buf[: 5 + plen])
    crc = calculate_crc(prefix)
    buf[5 + plen] = (crc >> 8) & 0xFF
    buf[5 + plen + 1] = crc & 0xFF
    return bytes(buf)


def validate_quick_debug_response(frame_data: bytes) -> tuple[bool, str]:
    """校验快速调试单条指令的响应：各 FE FE 帧 CRC 通过；0x02 协议错误码为 0x00；0x03 失败；0x06 文本含 error: 时需为 error:0。"""
    if not frame_data:
        return False, "无响应数据"
    index = 0
    found_valid = False
    while index < len(frame_data):
        if index + 1 < len(frame_data) and frame_data[index] == 0xFE and frame_data[index + 1] == 0xFE:
            if index + 8 > len(frame_data):
                return False, "帧头后数据不足"
            message_id = frame_data[index + 2]
            payload_length = frame_data[index + 4]
            expected_length = 8 + payload_length
            if index + expected_length > len(frame_data):
                return False, "帧长度不足"
            frame = frame_data[index : index + expected_length]
            payload = frame[5 : 5 + payload_length]
            crc_received = (frame[5 + payload_length] << 8) | frame[5 + payload_length + 1]
            frame_tail = frame[5 + payload_length + 2]
            if frame_tail != 0xFA:
                return False, f"帧尾错误 0x{frame_tail:02X}"
            crc_calculated = calculate_crc(frame[0 : 5 + payload_length])
            if crc_received != crc_calculated:
                return False, "CRC校验失败"
            found_valid = True
            if message_id == 0x03:
                ec = payload[0] if payload_length > 0 else 0xFF
                return False, f"队列失败响应 错误码 0x{ec:02X}"
            if message_id == 0x02 and payload_length > 0:
                if payload[0] != 0x00:
                    return False, f"错误码 0x{payload[0]:02X}"
            if message_id == 0x06 and payload_length > 0 and _payload_is_printable_ascii(payload):
                s = payload.decode("utf-8", errors="replace")
                for line in s.replace("\r\n", "\n").split("\n"):
                    line = line.strip()
                    if line.lower().startswith("error:"):
                        part = line.split(":", 1)[1].strip().split()
                        if not part:
                            return False, line
                        try:
                            num = int(part[0])
                            if num != 0:
                                return False, f"Grbl error:{num}"
                        except ValueError:
                            return False, line
            index += expected_length
        else:
            index += 1
    if not found_valid:
        return False, "未解析到有效帧"
    return True, ""


# 快速调试「一键自检」核心指令（与各「开」/动作一致，去重后顺序）
QUICK_DEBUG_SELFTEST_STEPS = [
    ("空气净化 开", "M102"),
    ("加工除屑（左）开", "M104"),
    ("加工除屑（右）开", "M106"),
    ("台面吹洁 开", "M105"),
    ("摄像头磁铁/真空/RFID电磁 开", "M125"),
    ("照明灯 开", "M138"),
    ("喷笔电磁阀 开", "M7"),
    ("RFID读写器 上翻", "M113"),
    ("RFID读写器 下翻", "M114"),
    ("刀库门 开", "M117"),
    ("读取刀库全部信息", "M127"),
    ("探针 上移", "M121"),
    ("探针 下移", "M122"),
    ("描边激光 开", "0xB4"),
    ("冷却开02 / 水箱电磁阀（右）开", "M8"),
]

# 控制台「执行GCODE」：行间发送间隔；全部行发出后再等待一段时间再置「完成」（设备运动常滞后于上位机）
GCODE_EXEC_LINE_DELAY_SEC = 0.5
GCODE_EXEC_FINISH_SETTLE_SEC = 3.0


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
        
        configure_main_window_layout(self.root)
        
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
        
        # 主控测试 / 统计用状态
        self.response_times = []
        self.response_times_max_length = 1000
        self.total_messages = 0
        self.success_messages = 0
        self.command_history = []
        self.command_history_set = set()
        self.history_max_length = 50
        self.last_status = {}
        self._gcode_stop_event = threading.Event()
        # send_command 含串口读写在 GCODE 工作线程与 UI 线程均可能调用，必须互斥；RLock 允许序号错误时递归重发
        self._send_command_lock = threading.RLock()

        # 顶部工具条（单行：状态 + 急停/解锁，压缩竖向留白）
        top_frame = ttk.Frame(root)
        top_frame.pack(side=tk.TOP, fill=tk.X, padx=PAD_PAGE[0], pady=(4, 2))

        right_frame = ttk.Frame(top_frame)
        right_frame.pack(side=tk.RIGHT)

        button_frame = ttk.Frame(right_frame)
        button_frame.pack(fill=tk.X, padx=(4, 0), pady=1)

        self.estop_status_var = tk.StringVar(value="")
        self.unlock_status_var = tk.StringVar(value="")

        ttk.Label(button_frame, textvariable=self.unlock_status_var, font=FONT_STATUS, foreground="green").pack(
            side=tk.RIGHT, padx=(8, 4)
        )
        ttk.Label(button_frame, textvariable=self.estop_status_var, font=FONT_STATUS, foreground="red").pack(
            side=tk.RIGHT, padx=(4, 0)
        )
        ttk.Button(
            button_frame,
            text="解锁",
            command=self.unlock_machine,
            style="ToolbarAccent.TButton",
        ).pack(side=tk.RIGHT, padx=(4, 0), pady=1)
        ttk.Button(
            button_frame,
            text="急停",
            command=self.send_main_control_emergency_stop,
            style="ToolbarAccent.TButton",
        ).pack(side=tk.RIGHT, padx=(4, 0), pady=1)
        
        # 创建标签页
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=(0, PAD_PAGE[1]))
        
        # 创建串口配置标签页
        self.create_serial_tab()
        

        

        

        
        # 创建日志标签页
        self.create_log_tab()
        
        self.create_main_control_test_tab()
        self.create_test_case_tab()
        
        # 外设测试、OTA、效率、稳定性测试
        self.init_test_modules()
        
        self.load_config()
        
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
        self.status_bar = tk.Label(
            self.root,
            textvariable=self.status_var,
            bd=1,
            relief=tk.SUNKEN,
            anchor=tk.W,
            font=FONT_STATUS,
        )
        self.status_bar.pack(side=tk.BOTTOM, fill=tk.X, padx=2, pady=1)
        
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
        
        main_control_tab.columnconfigure(0, weight=1)
        main_control_tab.rowconfigure(0, weight=1)
        
        paned = ttk.Panedwindow(main_control_tab, orient=tk.HORIZONTAL)
        paned.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        
        left_pane = ttk.Frame(paned)
        right_pane = ttk.LabelFrame(paned, text="协议定义", padding=4)
        try:
            paned.add(left_pane, weight=8)
            paned.add(right_pane, weight=2)
        except tk.TclError:
            paned.add(left_pane)
            paned.add(right_pane)
        
        left_pane.columnconfigure(0, weight=1)
        left_pane.rowconfigure(2, weight=1)
        
        # --- 测试配置 ---
        config_frame = ttk.LabelFrame(left_pane, text="测试配置", padding=8)
        config_frame.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        config_frame.columnconfigure(1, weight=1)
        
        ttk.Label(config_frame, text="消息类型:").grid(row=0, column=0, padx=(0, 8), pady=4, sticky=tk.W)
        self.main_control_message_type_var = tk.StringVar(value="队列消息")
        message_type_frame = ttk.Frame(config_frame)
        message_type_frame.grid(row=0, column=1, columnspan=3, padx=0, pady=4, sticky=tk.W)
        ttk.Radiobutton(message_type_frame, text="队列消息", variable=self.main_control_message_type_var, value="队列消息").pack(side=tk.LEFT, padx=(0, 12))
        ttk.Radiobutton(message_type_frame, text="实时消息", variable=self.main_control_message_type_var, value="实时消息").pack(side=tk.LEFT)
        
        ttk.Label(config_frame, text="载荷数据:").grid(row=1, column=0, padx=(0, 8), pady=4, sticky=tk.NW)
        payload_text = tk.Text(config_frame, height=3, width=48, wrap=tk.WORD, font=FONT_MONO)
        payload_text.grid(row=1, column=1, columnspan=3, padx=0, pady=4, sticky="nsew")
        payload_text.insert(tk.END, "$X")
        self.main_control_payload_text = payload_text
        
        ttk.Label(config_frame, text="队列消息序号 (十六进制):").grid(row=2, column=0, padx=(0, 8), pady=4, sticky=tk.W)
        self.main_control_sequence_var = tk.StringVar(value="0")
        ttk.Entry(config_frame, textvariable=self.main_control_sequence_var, width=12).grid(row=2, column=1, padx=0, pady=4, sticky=tk.W)
        
        ttk.Label(config_frame, text="实时消息序号 (十六进制):").grid(row=3, column=0, padx=(0, 8), pady=4, sticky=tk.W)
        self.real_time_sequence_var = tk.StringVar(value="0")
        ttk.Entry(config_frame, textvariable=self.real_time_sequence_var, width=12).grid(row=3, column=1, padx=0, pady=4, sticky=tk.W)
        
        ttk.Label(config_frame, text="输入指令:").grid(row=4, column=0, padx=(0, 8), pady=4, sticky=tk.W)
        self.main_control_input_var = tk.StringVar(value="FE FE 01 00 02 24 58 28 2F FA")
        input_entry = ttk.Entry(config_frame, textvariable=self.main_control_input_var, font=FONT_MONO)
        input_entry.grid(row=4, column=1, columnspan=2, padx=0, pady=4, sticky="ew")
        
        send_crc_inner = ttk.Frame(config_frame)
        send_crc_inner.grid(row=4, column=3, padx=(8, 0), pady=4, sticky=tk.E)
        ttk.Button(send_crc_inner, text="发送指令", command=self.send_main_control_input_command).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(send_crc_inner, text="CRC校验", command=self.check_input_crc).pack(side=tk.LEFT)

        self.main_control_send_raw_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            config_frame,
            text="原样发送（不自动改序号/CRC，发送后不自增序号）",
            variable=self.main_control_send_raw_var,
        ).grid(row=5, column=0, columnspan=4, padx=(0, 8), pady=(4, 0), sticky=tk.W)
        
        # --- 常用操作（高亮按钮与解析类按钮分区）---
        actions_frame = ttk.LabelFrame(left_pane, text="常用操作", padding=8)
        actions_frame.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        actions_inner = ttk.Frame(actions_frame)
        actions_inner.pack(fill=tk.X)
        row_a = ttk.Frame(actions_inner)
        row_a.pack(fill=tk.X)
        row_b = ttk.Frame(actions_inner)
        row_b.pack(fill=tk.X, pady=(6, 0))
        
        ttk.Button(row_a, text="生成协议指令", command=self.generate_main_control_protocol, style="Accent.TButton").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(row_a, text="批量发送", command=self.batch_send_payloads, style="Accent.TButton").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(row_a, text="解析输入指令", command=self.parse_main_control_input).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(row_a, text="测试CRC校验", command=self.test_main_control_crc).pack(side=tk.LEFT, padx=(0, 6))
        
        ttk.Button(row_b, text="获取机器信息", command=self.get_machine_info).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(row_b, text="解锁", command=self.unlock_machine, style="Accent.TButton").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(row_b, text="回零", command=self.home_machine, style="Accent.TButton").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(row_b, text="急停", command=self.send_main_control_emergency_stop, style="Accent.TButton").pack(side=tk.LEFT, padx=(0, 6))
        
        # --- 测试结果（占据左侧剩余垂直空间）---
        result_frame = ttk.LabelFrame(left_pane, text="测试结果", padding=8)
        result_frame.grid(row=2, column=0, sticky="nsew")
        result_frame.rowconfigure(0, weight=1)
        result_frame.columnconfigure(0, weight=1)
        
        self.main_control_result_text = scrolledtext.ScrolledText(
            result_frame, height=12, font=FONT_MONO, wrap=tk.WORD
        )
        self.main_control_result_text.grid(row=0, column=0, sticky="nsew")
        
        # --- 右侧协议表 ---
        tree_wrap = ttk.Frame(right_pane)
        tree_wrap.pack(fill=tk.BOTH, expand=True)
        
        columns = ("command", "function")
        tree = ttk.Treeview(tree_wrap, columns=columns, show="headings")
        
        style = ttk.Style()
        style.configure("MainCtrlProtocol.Treeview", font=FONT_MONO_SMALL, rowheight=24)
        style.configure("MainCtrlProtocol.Treeview.Heading", font=FONT_MONO_HEADING)
        tree.configure(style="MainCtrlProtocol.Treeview")
        
        tree.heading("command", text="发送指令")
        tree.heading("function", text="功能")
        
        # 右侧面板收窄：指令列固定偏好宽度，功能列可拉伸但默认较窄
        tree.column("command", width=100, minwidth=72, stretch=False)
        tree.column("function", width=130, minwidth=88, stretch=True)
        
        tree_scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=tree.yview)
        tree.configure(yscrollcommand=tree_scroll.set)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        
        # 首次显示后将分割条靠右，限制「协议定义」约 220～260px（随窗口略调）
        def _main_ctrl_protocol_sash():
            try:
                tw = paned.winfo_width()
                if tw <= 1:
                    return
                margin = 14  # LabelFrame padding + 滚动条余量
                want_right = min(260, max(200, int(tw * 0.22)))
                paned.sashpos(0, max(tw - want_right - margin, int(tw * 0.55)))
            except tk.TclError:
                pass
        
        self.root.after(200, _main_ctrl_protocol_sash)
        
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
        
        # 填充数据（仅两列：发送指令、功能；第三元组元素为历史「返回」说明，已不在界面展示）
        for item in protocol_data:
            tree.insert("", tk.END, values=item[:2])
        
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
        menu = tk.Menu(right_pane, tearoff=0)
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
        
        self.case_detail_text = scrolledtext.ScrolledText(detail_frame, height=20, font=FONT_MONO)
        self.case_detail_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 执行按钮
        button_frame = ttk.Frame(scrollable_frame)
        button_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Button(button_frame, text="执行测试", command=self.execute_test_case, style="Accent.TButton").pack(side=tk.LEFT, padx=5)
        
        # 测试结果
        result_frame = ttk.LabelFrame(scrollable_frame, text="测试结果")
        result_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        self.test_case_result_text = scrolledtext.ScrolledText(result_frame, height=20, font=FONT_MONO)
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
        log_level_combo = ttk.Combobox(search_frame, textvariable=self.log_level_var, values=["全部", "INFO", "ERROR", "WARNING", "DEBUG", "GCODE"], width=10)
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
        
        self.log_text = scrolledtext.ScrolledText(log_frame, font=FONT_MONO_SMALL, height=20)
        self.log_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        self.log_text.config(state=tk.DISABLED)
        
        # 配置日志文本框的标签（用于颜色区分）
        self.log_text.tag_config('INFO', foreground='#000000')
        self.log_text.tag_config('ERROR', foreground='#ff0000')
        self.log_text.tag_config('WARNING', foreground='#ff8c00')
        self.log_text.tag_config('DEBUG', foreground='#0066cc')
        self.log_text.tag_config('GCODE', foreground='#008000') # 绿色用于GCODE日志
        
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
        self.style = ttk.Style()
        self.style.theme_use("clam")

        bg = self.theme_config.get("bg", "#f0f0f0")
        fg = self.theme_config.get("fg", "#000000")
        button_bg = self.theme_config.get("button_bg", "#e0e0e0")
        button_fg = self.theme_config.get("button_fg", "#000000")
        text_bg = self.theme_config.get("text_bg", "#ffffff")
        text_fg = self.theme_config.get("text_fg", "#000000")
        accent = self.theme_config.get("accent", "#0066cc")

        self.root.configure(bg=bg)

        configure_global_style(
            self.style,
            bg=bg,
            fg=fg,
            text_bg=text_bg,
            text_fg=text_fg,
            button_bg=button_bg,
            button_fg=button_fg,
            accent=accent,
        )

        if hasattr(self, "response_text"):
            self.response_text.configure(bg=text_bg, fg=text_fg)

        if hasattr(self, "log_text"):
            self.log_text.configure(bg=text_bg, fg=text_fg)

        if hasattr(self, "status_bar"):
            self.status_bar.configure(bg=bg, fg=fg, font=FONT_STATUS)
    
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

            # 获取当前消息序列号
            current_seq = self.get_current_sequence()
            if current_seq is None:
                # 如果无法获取当前序列号，尝试从输入框获取
                try:
                    current_seq = int(self.main_control_sequence_var.get(), 16)
                    # 确保序列号在0-255的范围内
                    current_seq = current_seq % 256
                    self.main_control_result_text.insert(tk.END, f"从输入框获取序列号: {current_seq}\n\n")
                except ValueError:
                    try:
                        # 如果十六进制解析失败，尝试解析为十进制
                        current_seq = int(self.main_control_sequence_var.get())
                        # 确保序列号在0-255的范围内
                        current_seq = current_seq % 256
                        self.main_control_result_text.insert(tk.END, f"从输入框获取序列号: {current_seq}\n\n")
                    except ValueError:
                        # 如果都失败，使用默认值0
                        current_seq = 0
                        self.main_control_sequence_var.set(f"{current_seq}")
                        self.main_control_result_text.insert(tk.END, f"使用默认序列号: {current_seq}\n\n")
            else:
                # 使用获取到的序列号
                self.main_control_result_text.insert(tk.END, f"当前消息序列号: {current_seq}\n\n")
            
            # 获取测试配置
            message_type = self.main_control_message_type_var.get()
            
            # 确定消息ID
            if message_type == "队列消息":
                message_id = 0x01
            else:
                message_id = 0x04
            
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
                else:
                    self.main_control_result_text.insert(tk.END, f"\n未收到响应\n")
            else:
                self.main_control_result_text.insert(tk.END, f"\n串口未连接，无法发送\n")
            
            # 更新序列号输入框为最后使用的序列号
            self.main_control_sequence_var.set(f"{sequence}")
            self.main_control_result_text.insert(tk.END, f"\n下次使用的序列号: 0x{sequence:02X}\n")
            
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
            sequence = int(self.main_control_sequence_var.get(), 16)
            
            # 确定消息ID
            if message_type == "队列消息":
                message_id = 0x01
            else:
                message_id = 0x04
            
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
            payload = self.main_control_payload_text.get(1.0, tk.END).strip().split("\n")[0].strip()
            sequence = int(self.main_control_sequence_var.get(), 16)
            
            # 确定消息ID
            if message_type == "队列消息":
                message_id = 0x01
            else:
                message_id = 0x04
            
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
            sequence = int(self.main_control_sequence_var.get(), 16)
            
            # 确定消息ID
            if message_type == "队列消息":
                message_id = 0x01
            else:
                message_id = 0x04
            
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

            raw_send = bool(self.main_control_send_raw_var.get())

            # 自动模式：不再用界面「队列消息序号」覆盖输入帧第 4 字节；序号以输入十六进制为准，仅校验/修正 CRC。
            if raw_send:
                self.main_control_result_text.insert(
                    tk.END,
                    "原样发送：按输入框十六进制直接下发，不修改序号与CRC，发送后不自增界面序号。\n\n",
                )
            else:
                self.main_control_result_text.insert(
                    tk.END,
                    "自动模式：保留输入帧内序号字节，仅按载荷重算 CRC（错误则修正）；发送后按本帧序号自增界面序号。\n\n",
                )

            last_next_seq = None  # 非原样发送时，最后一条帧的「下一序号」用于刷新界面
            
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

                if raw_send:
                    self.main_control_result_text.insert(tk.END, f"第 {i+1} 条指令（原样发送）:\n")
                    if len(frame_data) > 3:
                        self.main_control_result_text.insert(
                            tk.END, f"帧内序号字节: 0x{frame_data[3]:02X}\n"
                        )
                    hex_frame = " ".join(f"{b:02X}" for b in frame_data)
                    self.main_control_result_text.insert(tk.END, f"已发送指令: {hex_frame}\n")
                    if hasattr(self.serial_comm, "serial_port") and self.serial_comm.serial_port:
                        success, response_info = self.serial_comm.send_command(frame_data)
                        response = response_info.get("raw", b"") if success else b""
                        if response:
                            hex_response = " ".join(f"{b:02X}" for b in response)
                            self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                            self._parse_frame(response, f"第 {i+1} 条指令的响应")
                            responses.append(response)
                        else:
                            self.main_control_result_text.insert(tk.END, "未收到响应\n")
                        processed_frames.append(frame_data)
                    else:
                        self.main_control_result_text.insert(tk.END, "串口未连接，跳过发送\n")
                    continue
                
                # 自动：不改写帧内序号字节，仅校验并必要时修正 CRC
                from utils.crc_utils import calculate_crc

                seq_in_frame = frame_data[3]
                frame_to_crc = frame_data[0:-3]
                crc_calculated = calculate_crc(frame_to_crc)
                crc_received = (frame_data[-3] << 8) | frame_data[-2]
                self.main_control_result_text.insert(tk.END, f"第 {i+1} 条指令:\n")
                self.main_control_result_text.insert(
                    tk.END,
                    f"帧内序号字节: 0x{seq_in_frame:02X} ({seq_in_frame})\n",
                )
                if crc_received != crc_calculated:
                    frame_data = (
                        frame_data[0:-3]
                        + crc_calculated.to_bytes(2, byteorder="big")
                        + frame_data[-1:]
                    )
                    self.main_control_result_text.insert(tk.END, f"CRC已修正: 0x{crc_received:04X} → 0x{crc_calculated:04X}\n")
                else:
                    self.main_control_result_text.insert(tk.END, f"CRC与载荷一致: 0x{crc_calculated:04X}\n")

                # 发送指令
                if hasattr(self.serial_comm, 'serial_port') and self.serial_comm.serial_port:
                    hex_frame = " ".join(f"{b:02X}" for b in frame_data)
                    self.main_control_result_text.insert(tk.END, f"已发送指令: {hex_frame}\n")

                    if len(frame_data) >= 9:
                        success, response_info = self.serial_comm.send_command(frame_data)
                        response = response_info.get("raw", b"") if success else b""

                        if response:
                            hex_response = " ".join(f"{b:02X}" for b in response)
                            self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                            self._parse_frame(response, f"第 {i+1} 条指令的响应")
                            responses.append(response)
                        else:
                            self.main_control_result_text.insert(tk.END, "未收到响应\n")

                    processed_frames.append(frame_data)
                    last_next_seq = (frame_data[3] + 1) % 256
                else:
                    self.main_control_result_text.insert(tk.END, "串口未连接，跳过发送\n")

            # 非原样发送且成功发出至少一帧时，将界面队列序号更新为「最后一帧序号+1」
            if not raw_send and processed_frames and last_next_seq is not None:
                self.main_control_sequence_var.set(f"{last_next_seq:X}")
                self.main_control_result_text.insert(
                    tk.END,
                    f"\n界面队列序号已更新为下一序号: 0x{last_next_seq:02X}\n",
                )
            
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
            # 从输入框获取序列号
            try:
                current_seq = int(self.main_control_sequence_var.get(), 16)
                # 确保序列号在0-255的范围内
                return current_seq % 256
            except ValueError:
                try:
                    # 如果十六进制解析失败，尝试解析为十进制
                    current_seq = int(self.main_control_sequence_var.get())
                    # 确保序列号在0-255的范围内
                    return current_seq % 256
                except ValueError:
                    # 如果都失败，使用默认值0
                    return 0
        except Exception as e:
            self.log(f"获取序列号失败: {str(e)}")
            return None
    
    def _extract_sequence_error_expected_seq(self, response_data):
        """若响应中含「消息序号错误」(载荷首字节 0x03)，返回设备帧中的期望序号（帧内序号字节）。
        队列响应 0x02/0x03 与实时响应 0x05 均可能携带协议错误码 0x03。"""
        if not response_data:
            return None
        index = 0
        while index < len(response_data):
            if index + 1 < len(response_data) and response_data[index] == 0xFE and response_data[index + 1] == 0xFE:
                if index + 8 > len(response_data):
                    index += 2
                    continue
                payload_length = response_data[index + 4]
                expected_length = 8 + payload_length
                if index + expected_length > len(response_data):
                    index += 2
                    continue
                frame = response_data[index : index + expected_length]
                if frame[-1] != 0xFA:
                    index += 2
                    continue
                payload = frame[5 : 5 + payload_length]
                msg_id = frame[2]
                if payload_length > 0 and payload[0] == 0x03 and msg_id in (0x02, 0x03, 0x05):
                    return frame[3]
                index += expected_length
            else:
                index += 1
        return None

    def send_main_control_emergency_stop(self):
        """急停：实时消息 0x04，载荷 0x18；序号与「实时消息序号」一致，CRC 按帧重算。若响应含序号错误(0x05/载荷0x03)则按帧内序号改正并重发。"""
        try:
            if not self.serial_comm.is_connected():
                messagebox.showerror("错误", "串口未连接")
                return

            # 清空状态标签
            self.estop_status_var.set("")
            self.unlock_status_var.set("")

            from utils.crc_utils import calculate_crc

            def build_estop_frame(seq_byte):
                seq_byte &= 0xFF
                head = bytes([0xFE, 0xFE, 0x04, seq_byte, 0x01, 0x18])
                crc = calculate_crc(head)
                return head + bytes([(crc >> 8) & 0xFF, crc & 0xFF, 0xFA])

            self.main_control_result_text.delete(1.0, tk.END)
            try:
                seq = int(self.real_time_sequence_var.get(), 16) & 0xFF
            except ValueError:
                seq = 0
            self.serial_comm.realtime_sequence = seq
            self.main_control_result_text.insert(
                tk.END,
                f"急停：实时消息，载荷 0x18；当前实时序号 0x{seq:02X}\n\n",
            )

            max_attempts = 5

            for attempt in range(1, max_attempts + 1):
                frame = build_estop_frame(seq)
                hex_frame = " ".join(f"{b:02X}" for b in frame)
                self.main_control_result_text.insert(tk.END, f"第 {attempt} 次发送: {hex_frame}\n")

                success, response_info = self.serial_comm.send_command(frame)
                response = response_info.get("raw", b"") if success else b""
                err = (
                    response_info.get("error_code")
                    if success and isinstance(response_info, dict)
                    else None
                )

                if not response:
                    self.main_control_result_text.insert(tk.END, "未收到响应\n")
                    self.estop_status_var.set("急停失败（无响应）")
                    break

                hex_response = " ".join(f"{b:02X}" for b in response)
                self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")

                expected_seq = self._extract_sequence_error_expected_seq(response)
                if expected_seq is not None:
                    self.main_control_result_text.insert(
                        tk.END,
                        f"消息序号错误，已按设备提示将序号改为 0x{expected_seq:02X} 并重发\n\n",
                    )
                    self.real_time_sequence_var.set(f"{expected_seq:X}")
                    self.serial_comm.realtime_sequence = expected_seq
                    seq = expected_seq
                    continue

                if err == 0x03:
                    self.main_control_result_text.insert(tk.END, "设备仍报告消息序号错误，无法解析期望序号\n")
                    self.estop_status_var.set("急停失败（序号错误）")
                    break

                self.main_control_result_text.insert(tk.END, "\n")
                self._parse_frame(response, "急停响应")
                next_seq = (seq + 1) % 256
                self.real_time_sequence_var.set(f"{next_seq:X}")
                self.serial_comm.realtime_sequence = next_seq
                self.estop_status_var.set("急停成功")
                break
            else:
                self.main_control_result_text.insert(tk.END, f"\n已达最大重试次数 ({max_attempts})，请检查设备或先「校验序列号」\n")
                self.estop_status_var.set("急停失败（重试超限）")

        except Exception as e:
            self.log(f"急停发送失败: {str(e)}")
            messagebox.showerror("错误", f"急停发送失败: {str(e)}")

    def verify_sequence(self):
        """校验当前的消息序列号"""
        try:
            # 检查串口是否连接
            if not self.serial_comm.is_connected():
                messagebox.showerror("错误", "串口未连接")
                return
            
            # 清空测试结果文本框
            self.main_control_result_text.delete(1.0, tk.END)
            
            # 发送指定的指令：FE FE 01 00 02 24 58 28 2F FA
            # 解析十六进制指令
            command_hex = "FE FE 01 00 02 24 58 28 2F FA"
            hex_bytes = command_hex.split()
            frame_data = bytes([int(b, 16) for b in hex_bytes])
            
            # 显示发送的指令
            self.main_control_result_text.insert(tk.END, f"发送校验指令: {command_hex}\n")
            
            # 发送命令
            success, response_info = self.serial_comm.send_command(frame_data)
            response = response_info.get('raw', b'') if success else b''
            
            if response:
                # 显示原始响应数据
                hex_response = ' '.join(f'{b:02X}' for b in response)
                self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                
                # 解析响应帧，寻找正确的序列号
                current_seq = None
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
                        frame_tail = frame[5+payload_length+2]
                        
                        if frame_tail == 0xFA:
                            # 找到有效的帧，使用其序列号
                            current_seq = sequence
                            self.main_control_result_text.insert(tk.END, f"从响应中提取到序列号: 0x{current_seq:02X}\n")
                            break
                        else:
                            index += 2
                    else:
                        index += 1
                
                if current_seq is not None:
                    # 更新序列号输入框（使用十六进制格式）
                    self.main_control_sequence_var.set(f"{current_seq:X}")
                    
                    # 显示校验结果
                    self.main_control_result_text.insert(tk.END, f"序列号校验成功\n")
                    self.main_control_result_text.insert(tk.END, f"当前的消息序列号: 0x{current_seq:02X}\n")
                    self.main_control_result_text.insert(tk.END, f"下一条指令应使用的序列号: 0x{(current_seq + 1) % 256:02X}\n")
                    
                    # 记录日志
                    self.log(f"序列号校验成功，当前序列号: 0x{current_seq:02X}")
                else:
                    # 显示校验失败结果
                    self.main_control_result_text.insert(tk.END, f"序列号校验失败\n")
                    self.main_control_result_text.insert(tk.END, f"无法从响应中提取序列号\n")
                    
                    # 记录日志
                    self.log("序列号校验失败，无法从响应中提取序列号")
            else:
                # 显示校验失败结果
                self.main_control_result_text.insert(tk.END, f"序列号校验失败\n")
                self.main_control_result_text.insert(tk.END, f"未收到响应\n")
                
                # 记录日志
                self.log("序列号校验失败，未收到响应")
        except Exception as e:
            self.log(f"校验序列号失败: {str(e)}")
            messagebox.showerror("错误", f"校验序列号失败: {str(e)}")

    def get_machine_info(self):
        """获取机器信息"""
        try:
            # 检查串口是否连接
            if not self.serial_comm.is_connected():
                messagebox.showerror("错误", "串口未连接")
                return
            
            # 清空测试结果文本框
            self.main_control_result_text.delete(1.0, tk.END)
            
            # 获取当前实时消息序列号
            try:
                sequence = int(self.real_time_sequence_var.get(), 16)
            except ValueError:
                sequence = 0
            
            # 构建获取机器信息指令
            # FE FE 04 [sequence] 01 3F [CRC] FA
            payload = b'\x3F'
            message_id = 0x04
            payload_length = len(payload)
            
            # 构建帧头
            frame = b'\xFE\xFE'
            frame += bytes([message_id])
            frame += bytes([sequence])
            frame += bytes([payload_length])
            frame += payload
            
            # 计算CRC
            crc = calculate_crc(frame[2:])
            frame += crc.to_bytes(2, byteorder='big')
            frame += b'\xFA'
            
            # 转换为十六进制字符串
            command_hex = ' '.join(f'{b:02X}' for b in frame)
            
            # 显示发送的指令
            self.main_control_result_text.insert(tk.END, f"发送获取机器信息指令: {command_hex}\n")
            
            # 发送命令
            success, response_info = self.serial_comm.send_command(frame)
            response = response_info.get('raw', b'') if success else b''
            
            if response:
                # 显示原始响应数据
                hex_response = ' '.join(f'{b:02X}' for b in response)
                self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                
                # 解析响应帧，寻找正确的序列号
                index = 0
                while index < len(response):
                    # 寻找FE FE帧头
                    if index + 1 < len(response) and response[index] == 0xFE and response[index + 1] == 0xFE:
                        # 提取帧数据
                        if index + 8 >= len(response):
                            index += 2
                            continue
                        
                        message_id = response[index + 2]
                        response_sequence = response[index + 3]
                        payload_length = response[index + 4]
                        expected_length = 8 + payload_length
                        
                        if index + expected_length > len(response):
                            index += 2
                            continue
                        
                        payload = response[index + 5:index + 5 + payload_length]
                        frame_tail = response[index + 7 + payload_length]
                        
                        # 检查帧尾是否正确
                        if frame_tail != 0xFA:
                            index += 2
                            continue
                        
                        # 检查是否是消息序号错误
                        if payload_length > 0 and payload[0] == 0x03:
                            # 提取正确的序列号
                            correct_sequence = response_sequence
                            self.real_time_sequence_var.set(f"{correct_sequence:X}")
                            self.main_control_result_text.insert(tk.END, f"序列号错误，已自动更正为: 0x{correct_sequence:02X}\n")
                            
                            # 使用正确的序列号重新构建指令
                            frame = b'\xFE\xFE'
                            frame += bytes([0x04])
                            frame += bytes([correct_sequence])
                            frame += bytes([1])
                            frame += b'\x3F'
                            
                            # 计算CRC
                            crc = calculate_crc(frame[2:])
                            frame += crc.to_bytes(2, byteorder='big')
                            frame += b'\xFA'
                            
                            # 转换为十六进制字符串
                            corrected_command_hex = ' '.join(f'{b:02X}' for b in frame)
                            
                            # 重新发送指令
                            self.main_control_result_text.insert(tk.END, f"重新发送指令: {corrected_command_hex}\n")
                            success, response_info = self.serial_comm.send_command(frame)
                            response = response_info.get('raw', b'') if success else b''
                            
                            if response:
                                hex_response = ' '.join(f'{b:02X}' for b in response)
                                self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")
                        
                        index += expected_length
                    else:
                        index += 1
            else:
                self.main_control_result_text.insert(tk.END, "未收到响应\n")
                
        except Exception as e:
            self.log(f"获取机器信息失败: {str(e)}")
            messagebox.showerror("错误", f"获取机器信息失败: {str(e)}")

    def unlock_machine(self):
        """发送解锁指令（队列消息 $X）；按当前「队列消息序号」组帧，序号错误时按设备提示改正并重发。"""
        try:
            if not self.serial_comm.is_connected():
                messagebox.showerror("错误", "串口未连接")
                return

            self.estop_status_var.set("")
            self.unlock_status_var.set("")

            from utils.crc_utils import calculate_crc

            def build_unlock_frame(seq_byte):
                seq_byte &= 0xFF
                head = bytes([0xFE, 0xFE, 0x01, seq_byte, 0x02, 0x24, 0x58])
                crc = calculate_crc(head)
                return head + bytes([(crc >> 8) & 0xFF, crc & 0xFF, 0xFA])

            self.main_control_result_text.delete(1.0, tk.END)
            unlock_cmd = "$X"
            try:
                seq = int(self.main_control_sequence_var.get(), 16) & 0xFF
            except ValueError:
                seq = 0
            self.serial_comm.queue_sequence = seq
            self.main_control_result_text.insert(
                tk.END,
                f"解锁：队列消息载荷 $X；当前队列序号 0x{seq:02X}\n\n",
            )

            max_attempts = 5
            for attempt in range(1, max_attempts + 1):
                frame = build_unlock_frame(seq)
                fixed_command = " ".join(f"{b:02X}" for b in frame)
                self.main_control_result_text.insert(tk.END, f"第 {attempt} 次发送解锁: {unlock_cmd}\n")
                self.main_control_result_text.insert(tk.END, f"帧数据: {fixed_command}\n")

                success, response_info = self.serial_comm.send_command(frame)
                response = response_info.get("raw", b"") if success else b""
                err = (
                    response_info.get("error_code")
                    if success and isinstance(response_info, dict)
                    else None
                )

                if not response:
                    self.main_control_result_text.insert(tk.END, "未收到响应\n")
                    self.unlock_status_var.set("解锁失败（无响应）")
                    self.log("发送解锁指令失败，未收到响应")
                    break

                hex_response = " ".join(f"{b:02X}" for b in response)
                self.main_control_result_text.insert(tk.END, f"收到响应: {hex_response}\n")

                expected_seq = self._extract_sequence_error_expected_seq(response)
                if expected_seq is not None:
                    self.main_control_result_text.insert(
                        tk.END,
                        f"消息序号错误，已按设备提示将序号改为 0x{expected_seq:02X} 并重发\n\n",
                    )
                    self.main_control_sequence_var.set(f"{expected_seq:X}")
                    self.serial_comm.queue_sequence = expected_seq
                    seq = expected_seq
                    continue

                if err == 0x03:
                    self.main_control_result_text.insert(tk.END, "设备仍报告消息序号错误，无法解析期望序号\n")
                    self.unlock_status_var.set("解锁失败（序号错误）")
                    self.log("解锁失败：序号错误")
                    break

                self._parse_frame(response, "解锁响应")
                next_seq = (seq + 1) % 256
                self.main_control_sequence_var.set(f"{next_seq:X}")
                self.serial_comm.queue_sequence = next_seq
                self.unlock_status_var.set("解锁成功")
                self.log("发送解锁指令成功")
                break
            else:
                self.main_control_result_text.insert(
                    tk.END,
                    f"\n已达最大重试次数 ({max_attempts})，请检查设备或先「校验序列号」\n",
                )
                self.unlock_status_var.set("解锁失败（重试超限）")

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
                current_seq = int(self.main_control_sequence_var.get(), 16)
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
                
                # 更新序列号
                current_seq = (current_seq + 1) % 256
                self.main_control_sequence_var.set(f"{current_seq:X}")
                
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
                    
                    # 获取当前消息序列号
                    current_seq = self.get_current_sequence()
                    if current_seq is None:
                        # 如果无法获取当前序列号，尝试从输入框获取
                        try:
                            current_seq = int(self.main_control_sequence_var.get(), 16)
                            # 确保序列号在0-255的范围内
                            current_seq = current_seq % 256
                            self.test_case_result_text.insert(tk.END, f"从输入框获取序列号: {current_seq}\n")
                        except ValueError:
                            # 如果输入框中的值无效，使用默认值0
                            current_seq = 0
                            self.main_control_sequence_var.set(f"{current_seq:X}")
                            self.test_case_result_text.insert(tk.END, f"使用默认序列号: 0x{current_seq:02X}\n")
                    else:
                        # 更新序列号输入框
                        self.main_control_sequence_var.set(f"{current_seq:X}")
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
                                    
                                    # 解析错误码（与 _parse_frame 一致：0x06 文本状态勿当队列错误码）
                                    error_code = ""
                                    if payload_length > 0:
                                        if message_id in (0x02, 0x03):
                                            ec = payload[0]
                                        elif message_id == 0x06 and _payload_is_printable_ascii(payload):
                                            ec = None
                                        else:
                                            ec = payload[0]
                                        if ec is not None:
                                            error_message = ""
                                            if ec == 0x00:
                                                error_message = "一切正常"
                                            elif ec == 0x01:
                                                error_message = "CRC校验失败"
                                            elif ec == 0x02:
                                                error_message = "队列缓冲区满"
                                            elif ec == 0x03:
                                                error_message = "消息序号错误"
                                            elif ec == 0x04:
                                                error_message = "载荷超出255字节"
                                            elif ec == 0x05:
                                                error_message = "帧尾丢失"
                                            elif ec == 0x06:
                                                error_message = "载荷长度错误"
                                            elif ec == 0x07:
                                                error_message = "消息类型错误"
                                            error_code = (
                                                f"0x{ec:02X} ({error_message})" if error_message else f"0x{ec:02X} ()"
                                            )
                                    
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
                                self.main_control_sequence_var.set(f"{current_seq:X}")
                            else:
                                # 如果响应失败（消息序号错误），仍然使用发送的序列号 + 1
                                # 这样可以确保序列号始终是累加的，避免跳变
                                current_seq = (current_seq + 1) % 256
                                self.main_control_sequence_var.set(f"{current_seq:X}")
                    else:
                        self.test_case_result_text.insert(tk.END, "未收到响应\n")
                        # 如果没有收到响应，序列号仍然递增
                        current_seq = (current_seq + 1) % 256
                        self.main_control_sequence_var.set(f"{current_seq:X}")
                else:
                    messagebox.showerror("错误", "协议帧为空")
            else:
                messagebox.showerror("错误", "用例中缺少协议帧")
        except Exception as e:
            self.log(f"执行测试用例失败: {str(e)}")
            messagebox.showerror("错误", f"执行测试用例失败: {str(e)}")

    def _trim_result_text_widget(self, text_widget, max_lines=1000):
        """限制 ScrolledText 行数，避免无限增长"""
        try:
            if not text_widget or not text_widget.winfo_exists():
                return
            line_count = int(float(text_widget.index("end-1c")))
            if line_count > max_lines:
                text_widget.delete("1.0", f"{line_count - max_lines + 100}.0")
        except tk.TclError:
            pass

    def _parse_frame(self, frame_data, frame_type, result_widget=None):
        """解析帧数据（支持多条指令）。result_widget 默认主控测试结果；外设测试可传入右侧结果框。"""
        out = result_widget if result_widget is not None else self.main_control_result_text
        if not frame_data:
            self.log("协议解析: 数据为空")

            def _empty_msg():
                try:
                    if out and out.winfo_exists():
                        out.insert(tk.END, "解析失败: 数据为空\n")
                except tk.TclError:
                    pass

            self.root.after(0, _empty_msg)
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
            sequence_error_notice = None  # 解析结束后统一附在输出末尾，避免夹在帧列表中间难读
            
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
                        
                        # 解析错误码：仅队列成功/失败响应(0x02/0x03)首字节为协议错误码；
                        # 状态上报 0x06 若为 Grbl 文本(ok、4R、[BF:x] 等)勿把首字节当错误码。
                        error_code = ""
                        error_message = ""
                        if payload_length > 0:
                            if message_id in (0x02, 0x03):
                                error_code_value = payload[0]
                            elif message_id == 0x06 and _payload_is_printable_ascii(payload):
                                error_code_value = None
                            else:
                                error_code_value = payload[0]
                            if error_code_value is not None:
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
                                else:
                                    error_message = ""
                                error_code = f"0x{error_code_value:02X} ({error_message})" if error_message else f"0x{error_code_value:02X} ()"
                        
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
                        if payload_content:
                            self.log(f"协议解析: 帧 {frame_count} - 载荷内容: {payload_content}")
                        if not crc_valid:
                            self.log(f"协议解析: 帧 {frame_count} - CRC验证: 失败")
                        if error_code and "一切正常" not in error_code:
                            self.log(f"协议解析: 帧 {frame_count} - 错误码: {error_code}")
                        
                        # 处理序列号错误：当收到消息序号错误（0x03）时，使用响应中的序列号作为正确的序列号
                        if message_id == 0x03 and payload_length > 0:
                            error_code_value = payload[0]
                            if error_code_value == 0x03:  # 消息序号错误
                                # 响应中的序列号字段包含正确的序列号
                                correct_sequence = sequence
                                self.log(f"协议解析: 检测到序列号错误，响应中包含的正确序列号: 0x{correct_sequence:02X}")
                                # 在主线程中更新序列号输入框（使用十六进制格式）
                                def update_sequence():
                                    self.main_control_sequence_var.set(f"{correct_sequence:X}")
                                self.root.after(0, update_sequence)
                                sequence_error_notice = (
                                    f"\n【序列号】设备返回队列失败(载荷首字节=消息序号错误)。"
                                    f"已将主控序号输入框同步为响应帧内序号: 0x{correct_sequence:02X}。"
                                    f"若下一条仍失败，请确认固件期望的是「下一包序号」还是「本包重试同一序号」。\n"
                                )
                        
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
                # 显示帧的详细信息
                ui_updates.append("=== 所有帧 ===\n")
                for i, frame_info in enumerate(frames_info):
                    # 显示帧信息
                    ui_updates.append(f"帧 {i+1} (消息类型: {frame_info['message_type']}, 序列号: 0x{frame_info['sequence']:02X})\n")
                    
                    # 显示载荷内容
                    if frame_info['payload_length'] > 0:
                        payload_info = frame_info['payload_info']
                        if payload_info['type'] == 'text':
                            payload_str = payload_info['content']
                            pl_disp = enrich_grbl_error_lines(payload_str).rstrip('\n')
                            ui_updates.append(f"  载荷: {pl_disp}\n")
                            # 显示报警解释、状态解释等...
                            if payload_str.startswith('Alarm:'):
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
                            elif re.search(r"(?i)error:\s*\d+", payload_str):
                                # Grbl 文本 error:N，勿与队列协议首字节错误码(0x00–0x07)混用
                                m_err = re.search(r"(?i)error:\s*(\d+)", payload_str)
                                if m_err:
                                    error_num = m_err.group(1)
                                    error_explanation = GRBL_ERROR_CODE_EXPLANATIONS.get(error_num)
                                    if error_explanation:
                                        ui_updates.append(f"  错误解释: {error_explanation}\n")
                                        self.log(f"协议解析: 帧 {i+1} - 错误解释: {error_explanation}")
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
                
                if sequence_error_notice:
                    ui_updates.append(sequence_error_notice)
            
            # 批量更新UI
            if ui_updates:
                def update_ui():
                    try:
                        if not out or not out.winfo_exists():
                            return
                        for update in ui_updates:
                            out.insert(tk.END, update)
                        self._trim_result_text_widget(out, 1000)
                        out.see(tk.END)
                    except tk.TclError:
                        pass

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
        

        
        # 16进制和ASCII码互相转化功能
        hex_ascii_frame = ttk.LabelFrame(scrollable_frame, text="16进制、10进制与ASCII码转换")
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

        # 16进制转10进制（支持空格/逗号分隔多段，或 0x 前缀）
        ttk.Label(hex_ascii_frame, text="16进制转10进制:").grid(row=4, column=0, padx=10, pady=5, sticky=tk.W)
        self.hex_to_dec_var = tk.StringVar()
        hex_to_dec_entry = ttk.Entry(hex_ascii_frame, textvariable=self.hex_to_dec_var, width=50)
        hex_to_dec_entry.grid(row=4, column=1, padx=10, pady=5, sticky=tk.W)
        ttk.Button(hex_ascii_frame, text="转换", command=self.hex_to_decimal).grid(row=4, column=2, padx=5, pady=5, sticky=tk.W)
        ttk.Label(hex_ascii_frame, text="结果:").grid(row=5, column=0, padx=10, pady=5, sticky=tk.W)
        self.hex_to_dec_result_var = tk.StringVar()
        hex_to_dec_result_entry = ttk.Entry(hex_ascii_frame, textvariable=self.hex_to_dec_result_var, width=50, state="readonly")
        hex_to_dec_result_entry.grid(row=5, column=1, padx=10, pady=5, sticky=tk.W)
        
        # 10进制转16进制（支持空格/逗号分隔多段）
        ttk.Label(hex_ascii_frame, text="10进制转16进制:").grid(row=6, column=0, padx=10, pady=5, sticky=tk.W)
        self.dec_to_hex_var = tk.StringVar()
        dec_to_hex_entry = ttk.Entry(hex_ascii_frame, textvariable=self.dec_to_hex_var, width=50)
        dec_to_hex_entry.grid(row=6, column=1, padx=10, pady=5, sticky=tk.W)
        ttk.Button(hex_ascii_frame, text="转换", command=self.decimal_to_hex).grid(row=6, column=2, padx=5, pady=5, sticky=tk.W)
        ttk.Label(hex_ascii_frame, text="结果:").grid(row=7, column=0, padx=10, pady=5, sticky=tk.W)
        self.dec_to_hex_result_var = tk.StringVar()
        dec_to_hex_result_entry = ttk.Entry(hex_ascii_frame, textvariable=self.dec_to_hex_result_var, width=50, state="readonly")
        dec_to_hex_result_entry.grid(row=7, column=1, padx=10, pady=5, sticky=tk.W)

    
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

    def hex_to_decimal(self):
        """16进制转10进制：空格或逗号分隔多段；单段可为连续十六进制（含 0x 前缀）。"""
        try:
            raw = self.hex_to_dec_var.get().strip()
            if not raw:
                self.hex_to_dec_result_var.set("请输入16进制")
                return
            parts = [p for p in re.split(r"[\s,]+", raw.replace("，", ",")) if p.strip()]
            if not parts:
                self.hex_to_dec_result_var.set("请输入16进制")
                return
            decimals = []
            for p in parts:
                token = p.strip()
                if token.lower().startswith("0x"):
                    token = token[2:]
                if not re.fullmatch(r"[0-9A-Fa-f]+", token):
                    self.hex_to_dec_result_var.set(f"非法十六进制: {p!r}")
                    return
                decimals.append(str(int(token, 16)))
            out = " ".join(decimals)
            self.hex_to_dec_result_var.set(out)
            self.log(f"16进制转10进制: 输入={raw}, 结果={out}")
        except Exception as e:
            self.hex_to_dec_result_var.set(f"转换失败: {str(e)}")
            self.log(f"16进制转10进制失败: {str(e)}")
    
    def decimal_to_hex(self):
        """10进制转16进制：空格或逗号分隔多段。"""
        try:
            raw = self.dec_to_hex_var.get().strip()
            if not raw:
                self.dec_to_hex_result_var.set("请输入10进制")
                return
            parts = [p for p in re.split(r"[\s,]+", raw.replace("，", ",")) if p.strip()]
            if not parts:
                self.dec_to_hex_result_var.set("请输入10进制")
                return
            hex_values = []
            for p in parts:
                token = p.strip()
                if not re.fullmatch(r"[0-9]+", token):
                    self.dec_to_hex_result_var.set(f"非法十进制: {p!r}")
                    return
                hex_values.append(f"{int(token):02X}")
            out = " ".join(hex_values)
            self.dec_to_hex_result_var.set(out)
            self.log(f"10进制转16进制: 输入={raw}, 结果={out}")
        except Exception as e:
            self.dec_to_hex_result_var.set(f"转换失败: {str(e)}")
            self.log(f"10进制转16进制失败: {str(e)}")

    def init_test_modules(self):
        """初始化测试模块"""
        # 外设测试模块（使用新的send_command方法）
        self.peripheral_test_module = PeripheralTestModule(self, self.notebook, self.send_command, self.log)
        self.peripheral_test_module.create_peripheral_tab()
        
        # 单板直连外设固件测试（协议字段顺序与主控不同，见 core/single_board_protocol）
        from ui.modules.single_board_test import SingleBoardTestModule
        self.single_board_module = SingleBoardTestModule(self)
        self.single_board_module.create_tab()
        
        # 创建OTA升级标签页
        from ui.modules.ota_upgrade import OTAUpgradeModule
        self.ota_upgrade_module = OTAUpgradeModule(self, self.notebook, self.serial_comm, self.log)
        
        # 创建控制台标签页
        self.create_console_tab()
        
        # 创建设备信息标签页
        self.create_device_info_tab()
        
        # 创建快速调试标签页
        self.create_quick_debug_tab()
        
        # 创建效率标签页（放在外设测试后面）
        self.create_tool_tab()
        
        # 创建稳定性测试标签页
        self.create_stability_test_tab()


    
    def create_console_tab(self):
        """创建控制台标签页"""
        console_tab = ttk.Frame(self.notebook)
        self.notebook.add(console_tab, text="控制台")
        
        # 创建主框架，分为左右两部分
        main_frame = ttk.Frame(console_tab)
        main_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 左侧：GCODE部分
        left_frame = ttk.Frame(main_frame)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # GCODE子标签页
        sub_notebook = ttk.Notebook(left_frame)
        sub_notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # 控制台子标签页
        control_sub_tab = ttk.Frame(sub_notebook)
        sub_notebook.add(control_sub_tab, text="控制台")
        
        # 控制台内容
        control_frame = ttk.Frame(control_sub_tab)
        control_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 机械回零和检查工件零位按钮
        zero_frame = ttk.Frame(control_frame)
        zero_frame.pack(padx=10, pady=10, fill=tk.X)
        ttk.Button(zero_frame, text="机械回零", command=lambda: self.send_command("$H")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(zero_frame, text="检查工件零位", command=lambda: self.send_command("G54 G90 G0 X0 Y0 Z10")).pack(side=tk.LEFT, padx=5, pady=5)
        
        # 主轴转速
        spindle_frame = ttk.Frame(control_frame)
        spindle_frame.pack(padx=10, pady=10, fill=tk.X)
        ttk.Label(spindle_frame, text="主轴转速:").pack(side=tk.LEFT, padx=5, pady=5)
        self.spindle_speed_var = tk.StringVar(value="2000")
        ttk.Entry(spindle_frame, textvariable=self.spindle_speed_var, width=10).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(spindle_frame, text="启动主轴", command=lambda: self.send_command(f"M03 S{self.spindle_speed_var.get()}")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(spindle_frame, text="停止主轴", command=lambda: self.send_command("M05")).pack(side=tk.LEFT, padx=5, pady=5)
        
        # 方向控制按钮
        direction_frame = ttk.Frame(control_frame)
        direction_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 进给速度和速率设置
        speed_frame = ttk.Frame(direction_frame)
        speed_frame.pack(padx=10, pady=10, fill=tk.X)
        ttk.Label(speed_frame, text="进给:").pack(side=tk.LEFT, padx=5, pady=5)
        self.feed_rate_var = tk.StringVar(value="5")
        ttk.Combobox(speed_frame, textvariable=self.feed_rate_var, values=["1", "5", "10", "20", "50"], width=5).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(speed_frame, text="mm/min").pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(speed_frame, text="速率:").pack(side=tk.LEFT, padx=5, pady=5)
        self.speed_var = tk.StringVar(value="2000")
        ttk.Entry(speed_frame, textvariable=self.speed_var, width=10).pack(side=tk.LEFT, padx=5, pady=5)
        
        # 方向按钮网格
        btn_frame = ttk.Frame(direction_frame)
        btn_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 第一行
        ttk.Button(btn_frame, text="Y+", command=lambda: self.send_command(f"$J=G21G91X0Y{self.feed_rate_var.get()}Z0F{self.speed_var.get()}")).grid(row=0, column=1, padx=5, pady=5)
        ttk.Button(btn_frame, text="Z+", command=lambda: self.send_command(f"$J=G21G91X0Y0Z{self.feed_rate_var.get()}F{self.speed_var.get()}")).grid(row=0, column=2, padx=5, pady=5)
        ttk.Button(btn_frame, text="A+", command=lambda: self.send_command(f"$J=G21G91A{self.feed_rate_var.get()}F{self.speed_var.get()}")).grid(row=0, column=3, padx=5, pady=5)
        
        # 第二行
        ttk.Button(btn_frame, text="X-", command=lambda: self.send_command(f"$J=G21G91X-{self.feed_rate_var.get()}Y0Z0F{self.speed_var.get()}")).grid(row=1, column=0, padx=5, pady=5)
        ttk.Button(btn_frame, text="||", command=lambda: self.send_command("!"), style="Accent.TButton").grid(row=1, column=1, padx=5, pady=5)
        ttk.Button(btn_frame, text="X+", command=lambda: self.send_command(f"$J=G21G91X{self.feed_rate_var.get()}Y0Z0F{self.speed_var.get()}")).grid(row=1, column=2, padx=5, pady=5)
        
        # 第三行
        ttk.Button(btn_frame, text="Y-", command=lambda: self.send_command(f"$J=G21G91X0Y-{self.feed_rate_var.get()}Z0F{self.speed_var.get()}")).grid(row=2, column=1, padx=5, pady=5)
        ttk.Button(btn_frame, text="Z-", command=lambda: self.send_command(f"$J=G21G91X0Y0Z-{self.feed_rate_var.get()}F{self.speed_var.get()}")).grid(row=2, column=2, padx=5, pady=5)
        ttk.Button(btn_frame, text="A-", command=lambda: self.send_command(f"$J=G21G91A-{self.feed_rate_var.get()}F{self.speed_var.get()}")).grid(row=2, column=3, padx=5, pady=5)
        
        # 关闭按钮
        ttk.Button(control_frame, text="关闭", command=lambda: self.send_command("M05")).pack(padx=10, pady=10)
        
        # GCODE子标签页
        gcode_sub_tab = ttk.Frame(sub_notebook)
        sub_notebook.add(gcode_sub_tab, text="Gcode")
        
        # GCODE内容
        gcode_frame = ttk.Frame(gcode_sub_tab)
        gcode_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 顶部：文件操作
        file_frame = ttk.Frame(gcode_frame)
        file_frame.pack(fill=tk.X, padx=10, pady=10)
        
        ttk.Button(file_frame, text="导入GCODE文件", command=self.import_gcode_file).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(file_frame, text="生成简单GCODE", command=self.generate_simple_gcode).pack(side=tk.LEFT, padx=5, pady=5)
        
        # 选项
        option_frame = ttk.Frame(gcode_frame)
        option_frame.pack(fill=tk.X, padx=10, pady=5)
        
        ttk.Checkbutton(option_frame, text="圆弧拟合").pack(side=tk.LEFT, padx=10, pady=5)
        ttk.Checkbutton(option_frame, text="曲面拟合").pack(side=tk.LEFT, padx=10, pady=5)
        ttk.Checkbutton(option_frame, text="角度补偿").pack(side=tk.LEFT, padx=10, pady=5)
        
        # GCODE内容和解释
        gcode_content_frame = ttk.LabelFrame(gcode_frame, text="GCODE内容")
        gcode_content_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 左右分割
        gcode_split_frame = ttk.Frame(gcode_content_frame)
        gcode_split_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 左侧：GCODE代码
        left_gcode_frame = ttk.Frame(gcode_split_frame)
        left_gcode_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        left_gcode_frame.pack_propagate(False)
        left_gcode_frame.config(width=300)
        
        self.gcode_text = scrolledtext.ScrolledText(left_gcode_frame, height=20, font=FONT_MONO, wrap=tk.WORD)
        self.gcode_text.pack(fill=tk.BOTH, expand=True)
        
        # 右侧：GCODE解释
        right_explanation_frame = ttk.Frame(gcode_split_frame)
        right_explanation_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        right_explanation_frame.pack_propagate(False)
        right_explanation_frame.config(width=400)
        
        ttk.Label(right_explanation_frame, text="GCODE解释", font=FONT_HEADING).pack(anchor=tk.W, padx=5, pady=5)
        
        self.gcode_explanation_text = scrolledtext.ScrolledText(right_explanation_frame, height=18, font=FONT_UI, wrap=tk.WORD)
        self.gcode_explanation_text.pack(fill=tk.BOTH, expand=True)
        
        # 绑定GCODE文本框的事件，当内容变化时更新解释
        self.gcode_text.bind('<<Modified>>', self.update_gcode_explanation)
        self.gcode_text.bind('<ButtonRelease-1>', self.update_gcode_explanation)
        
        # GCODE运行日志子标签页
        gcode_run_log_sub_tab = ttk.Frame(sub_notebook)
        sub_notebook.add(gcode_run_log_sub_tab, text="当前GCODE运行日志")
        
        # 日志内容
        log_frame = ttk.Frame(gcode_run_log_sub_tab)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 调试输入
        input_frame = ttk.Frame(log_frame)
        input_frame.pack(fill=tk.X, padx=10, pady=10)
        
        self.debug_input_var = tk.StringVar()
        ttk.Entry(input_frame, textvariable=self.debug_input_var, width=50).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(input_frame, text="发送", command=lambda: self.send_command(self.debug_input_var.get())).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(input_frame, text="清除", command=lambda: self.debug_input_var.set("")).pack(side=tk.LEFT, padx=5, pady=5)
        
        # 日志输出
        output_frame = ttk.LabelFrame(log_frame, text="日志输出")
        output_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        self.gcode_run_log_text = scrolledtext.ScrolledText(output_frame, height=20, font=FONT_MONO, wrap=tk.WORD)
        self.gcode_run_log_text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 右侧：加工部分
        right_frame = ttk.Frame(main_frame)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 加工进度
        progress_frame = ttk.LabelFrame(right_frame, text="加工进度")
        progress_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 进度条
        self.progress_var = tk.DoubleVar(value=0)
        progress_bar = ttk.Progressbar(progress_frame, variable=self.progress_var, maximum=100)
        progress_bar.pack(padx=10, pady=10, fill=tk.X)
        
        # 进度信息
        progress_info_frame = ttk.Frame(progress_frame)
        progress_info_frame.pack(fill=tk.X, padx=10, pady=5)
        
        self.progress_percent_var = tk.StringVar(value="0%")
        ttk.Label(progress_info_frame, textvariable=self.progress_percent_var).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Label(progress_info_frame, text="预计时间: 00:00:00").pack(side=tk.RIGHT, padx=5, pady=5)
        ttk.Label(progress_info_frame, text="剩余: 00:00:00").pack(side=tk.RIGHT, padx=5, pady=5)
        
        # 当前执行的GCODE
        self.gcode_execution_text = scrolledtext.ScrolledText(progress_frame, height=10, font=FONT_MONO, wrap=tk.WORD)
        self.gcode_execution_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 运行 / GCODE 控制（分两行，避免过宽时「停止」被挤出可视区）
        run_row1 = ttk.Frame(right_frame)
        run_row1.pack(fill=tk.X, padx=10, pady=(10, 4))
        run_row2 = ttk.Frame(right_frame)
        run_row2.pack(fill=tk.X, padx=10, pady=(0, 10))
        
        ttk.Button(run_row1, text="运行程序", command=lambda: self.send_command("$BS"), style="Accent.TButton", width=14).pack(side=tk.LEFT, padx=(0, 8), pady=4)
        ttk.Button(run_row1, text="执行GCODE", command=self.execute_gcode, style="Accent.TButton", width=14).pack(side=tk.LEFT, padx=8, pady=4)
        ttk.Button(
            run_row1,
            text="停止GCODE",
            command=self.stop_gcode_execution,
            width=14,
        ).pack(side=tk.LEFT, padx=8, pady=4)
        ttk.Button(
            run_row2,
            text="加工中暂停",
            command=self.on_gcode_pause_during_machining,
            width=14,
        ).pack(side=tk.LEFT, padx=(0, 8), pady=4)
        ttk.Button(
            run_row2,
            text="加工暂停后开始",
            command=lambda: self._send_command_async("FE FE 04 00 01 7E 89 68 FA"),
            width=14,
        ).pack(side=tk.LEFT, padx=8, pady=4)
        ttk.Button(run_row2, text="gcode结束", command=self.on_gcode_end_button, width=14).pack(side=tk.LEFT, padx=8, pady=4)
        
        # 状态信息
        status_frame = ttk.Frame(right_frame)
        status_frame.pack(fill=tk.X, padx=10, pady=10)
        
        status_grid = ttk.Frame(status_frame)
        status_grid.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        ttk.Label(status_grid, text="当前刀号: T0").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Label(status_grid, text="进给速度: 0").grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        ttk.Label(status_grid, text="主轴转速: 0").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)

    def create_device_info_tab(self):
        """创建设备信息标签页"""
        device_info_tab = ttk.Frame(self.notebook)
        self.notebook.add(device_info_tab, text="设备信息")
        
        # 主框架
        main_frame = ttk.Frame(device_info_tab)
        main_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 顶部：查询按钮
        top_frame = ttk.Frame(main_frame)
        top_frame.pack(fill=tk.X, padx=10, pady=10)
        ttk.Button(top_frame, text="查询设备信息", command=self.update_device_info, style="Accent.TButton").pack(side=tk.LEFT, padx=5, pady=5)
        
        # 左侧：设备基本信息
        left_frame = ttk.Frame(main_frame)
        left_frame.pack(side=tk.LEFT, fill=tk.Y, padx=10, pady=10)
        
        # 设备信息
        info_frame = ttk.LabelFrame(left_frame, text="设备信息")
        info_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        info_grid = ttk.Frame(info_frame)
        info_grid.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        ttk.Label(info_grid, text="设备型号:", width=15, anchor=tk.E).grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Label(info_grid, text="NestWorks CNC V1").grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(info_grid, text="连接方式:", width=15, anchor=tk.E).grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Label(info_grid, text="LAN / WiFi / USB").grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(info_grid, text="累计工作时长:", width=15, anchor=tk.E).grid(row=2, column=0, padx=5, pady=5, sticky=tk.W)
        self.work_hours_var = tk.StringVar(value="-")
        ttk.Label(info_grid, textvariable=self.work_hours_var).grid(row=2, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(info_grid, text="当前固件版本:", width=15, anchor=tk.E).grid(row=3, column=0, padx=5, pady=5, sticky=tk.W)
        self.firmware_version_var = tk.StringVar(value="-")
        ttk.Label(info_grid, textvariable=self.firmware_version_var).grid(row=3, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(info_grid, text="最新固件版本:", width=15, anchor=tk.E).grid(row=4, column=0, padx=5, pady=5, sticky=tk.W)
        self.latest_firmware_var = tk.StringVar(value="-")
        ttk.Label(info_grid, textvariable=self.latest_firmware_var).grid(row=4, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 右侧：状态参数和机床参数
        right_frame = ttk.Frame(main_frame)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 状态参数
        status_frame = ttk.LabelFrame(right_frame, text="状态参数")
        status_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 主轴核心状态
        spindle_frame = ttk.Frame(status_frame)
        spindle_frame.pack(fill=tk.X, padx=10, pady=10)
        
        ttk.Label(spindle_frame, text="主轴核心状态", font=FONT_HEADING).pack(anchor=tk.W, padx=5, pady=5)
        
        spindle_grid = ttk.Frame(spindle_frame)
        spindle_grid.pack(padx=10, pady=5, fill=tk.BOTH, expand=True)
        
        ttk.Label(spindle_grid, text="主轴状态:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.spindle_status_var = tk.StringVar(value="-")
        ttk.Label(spindle_grid, textvariable=self.spindle_status_var, width=15, relief=tk.SUNKEN).grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(spindle_grid, text="主轴转速:").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.spindle_speed_var = tk.StringVar(value="-")
        ttk.Label(spindle_grid, textvariable=self.spindle_speed_var, width=10, relief=tk.SUNKEN).grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(spindle_grid, text="主轴温度:").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        self.spindle_temp_var = tk.StringVar(value="0°C")
        ttk.Label(spindle_grid, textvariable=self.spindle_temp_var, width=10, relief=tk.SUNKEN).grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(spindle_grid, text="实际进给与进给速度:").grid(row=1, column=2, padx=5, pady=5, sticky=tk.W)
        self.actual_feed_rate_var = tk.StringVar(value="-")
        ttk.Label(spindle_grid, textvariable=self.actual_feed_rate_var, width=15, relief=tk.SUNKEN).grid(row=1, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 运动与位置坐标
        position_frame = ttk.Frame(status_frame)
        position_frame.pack(fill=tk.X, padx=10, pady=10)
        
        ttk.Label(position_frame, text="运动与位置坐标", font=FONT_HEADING).pack(anchor=tk.W, padx=5, pady=5)
        
        position_grid = ttk.Frame(position_frame)
        position_grid.pack(padx=10, pady=5, fill=tk.BOTH, expand=True)
        
        ttk.Label(position_grid, text="机械坐标:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.machine_coords_var = tk.StringVar(value="X:0.00 Y:0.00 Z:0.00 A:0.00")
        ttk.Label(position_grid, textvariable=self.machine_coords_var, width=20, relief=tk.SUNKEN).grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(position_grid, text="工件坐标:").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.workpiece_coords_var = tk.StringVar(value="X:0.00 Y:0.00 Z:0.00 A:0.00")
        ttk.Label(position_grid, textvariable=self.workpiece_coords_var, width=20, relief=tk.SUNKEN).grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(position_grid, text="当前工作坐标系:").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        self.work_coords_system_var = tk.StringVar(value="G54")
        ttk.Label(position_grid, textvariable=self.work_coords_system_var, width=10, relief=tk.SUNKEN).grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(position_grid, text="进给速度:").grid(row=1, column=2, padx=5, pady=5, sticky=tk.W)
        self.feed_speed_var = tk.StringVar(value="-")
        ttk.Label(position_grid, textvariable=self.feed_speed_var, width=10, relief=tk.SUNKEN).grid(row=1, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 加工任务时状态
        task_frame = ttk.Frame(status_frame)
        task_frame.pack(fill=tk.X, padx=10, pady=10)
        
        ttk.Label(task_frame, text="加工任务时状态", font=FONT_HEADING).pack(anchor=tk.W, padx=5, pady=5)
        
        task_grid = ttk.Frame(task_frame)
        task_grid.pack(padx=10, pady=5, fill=tk.BOTH, expand=True)
        
        ttk.Label(task_grid, text="机器状态:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.machine_status_var = tk.StringVar(value="-")
        ttk.Label(task_grid, textvariable=self.machine_status_var, width=15, relief=tk.SUNKEN).grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(task_grid, text="当前执行行数:").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.current_line_var = tk.StringVar(value="-")
        ttk.Label(task_grid, textvariable=self.current_line_var, width=10, relief=tk.SUNKEN).grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(task_grid, text="当前刀号:").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        self.current_tool_var = tk.StringVar(value="-")
        ttk.Label(task_grid, textvariable=self.current_tool_var, width=10, relief=tk.SUNKEN).grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(task_grid, text="最近正在执行Gcode:").grid(row=1, column=2, padx=5, pady=5, sticky=tk.W)
        self.current_gcode_var = tk.StringVar(value="-")
        ttk.Label(task_grid, textvariable=self.current_gcode_var, width=20, relief=tk.SUNKEN).grid(row=1, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 机床参数
        machine_frame = ttk.LabelFrame(right_frame, text="机床参数")
        machine_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        machine_grid = ttk.Frame(machine_frame)
        machine_grid.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        
        # 最大工作行程
        ttk.Label(machine_grid, text="最大工作行程", font=FONT_HEADING).grid(row=0, column=0, padx=5, pady=5, sticky=tk.W, columnspan=2)
        
        ttk.Label(machine_grid, text="X轴: 234.84mm").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Label(machine_grid, text="Y轴: 217.00mm").grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        ttk.Label(machine_grid, text="Z轴: 132.43mm").grid(row=2, column=0, padx=5, pady=5, sticky=tk.W)
        
        # 导出机床参数
        ttk.Label(machine_grid, text="导出机床参数").grid(row=3, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Button(machine_grid, text="后处理文件").grid(row=3, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 刀具系统
        ttk.Label(machine_grid, text="刀具系统", font=FONT_HEADING).grid(row=4, column=0, padx=5, pady=5, sticky=tk.W, columnspan=2)
        
        ttk.Label(machine_grid, text="RFD自动换刀").grid(row=5, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Label(machine_grid, text="最大刀具容量: 5").grid(row=5, column=1, padx=5, pady=5, sticky=tk.W)
        ttk.Label(machine_grid, text="最大刀具直径: 6mm").grid(row=6, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Label(machine_grid, text="最大刀具长度: 60mm").grid(row=6, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 控制元件
        ttk.Label(machine_grid, text="控制元件", font=FONT_HEADING).grid(row=7, column=0, padx=5, pady=5, sticky=tk.W, columnspan=2)
        
        ttk.Label(machine_grid, text="GYBL").grid(row=8, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Label(machine_grid, text="主轴最高转速: 18,000 RPM").grid(row=9, column=0, padx=5, pady=5, sticky=tk.W)
        ttk.Label(machine_grid, text="电机: 3轴步进").grid(row=9, column=1, padx=5, pady=5, sticky=tk.W)
    
    def update_device_info(self):
        """更新设备信息"""
        # 发送设备信息查询命令
        command = "FE FE 04 01 01 3F E6 BD FA"
        response = self.send_command(command)
        
        # 检查响应中是否包含error:9
        if response:
            # 将十六进制响应转换为字符串
            try:
                # 查找error:9的十六进制表示
                if "6572726F723A39" in response:
                    # 弹框提示急停解锁
                    tk.messagebox.showwarning("急停警告", "设备处于急停状态，请解锁急停")
            except Exception as e:
                self.log(f"解析响应失败: {str(e)}")
        
        # 记录日志
        self.log("设备信息已更新")

    def create_quick_debug_tab(self):
        """创建快速调试标签页"""
        quick_debug_tab = ttk.Frame(self.notebook)
        self.notebook.add(quick_debug_tab, text="快速调试")
        
        # 创建主框架
        main_frame = ttk.Frame(quick_debug_tab)
        main_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 左侧：控制按钮区域
        left_frame = ttk.Frame(main_frame)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 控制按钮
        control_frame = ttk.LabelFrame(left_frame, text="控制按钮")
        control_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 控制按钮网格
        control_grid = ttk.Frame(control_frame)
        control_grid.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        self._quick_debug_selftest_busy = False
        selftest_row = ttk.Frame(control_grid)
        selftest_row.grid(row=0, column=0, columnspan=6, sticky=tk.W, padx=5, pady=(0, 8))
        ttk.Label(selftest_row, text="一键自检:").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            selftest_row,
            text="开始自检",
            command=self.start_quick_debug_selftest,
        ).pack(side=tk.LEFT, padx=4)
        self.quick_debug_selftest_indicator = tk.Canvas(
            selftest_row, width=22, height=22, highlightthickness=0
        )
        self.quick_debug_selftest_indicator.pack(side=tk.LEFT, padx=8)
        self._quick_debug_selftest_light = self.quick_debug_selftest_indicator.create_oval(
            2, 2, 20, 20, fill="#888888", outline=""
        )
        
        # 右侧：日志结果显示区域
        right_frame = ttk.LabelFrame(main_frame, text="日志结果")
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 日志结果文本框
        self.quick_debug_result_text = scrolledtext.ScrolledText(
            right_frame, height=20, font=FONT_MONO, wrap=tk.WORD
        )
        self.quick_debug_result_text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # 第一列控制项
        controls1 = [
            ("空气净化", [("开", "M102"), ("关", "M103")]),
            ("加工除屑（左）", [("开", "M104"), ("关", "M107")]),
            ("加工除屑（右）", [("开", "M106"), ("关", "M107")]),
            ("台面吹洁", [("开", "M105"), ("关", "M107")]),
            ("摄像头磁铁", [("开", "M125"), ("关", "M126")]),
            ("照明灯", [("开", "M138"), ("关", "M139")]),
            ("真空吸盘", [("开", "M125"), ("关", "M126")]),
            ("喷笔电磁阀", [("开", "M7"), ("关", "M9")])
        ]
        
        for i, (label, buttons) in enumerate(controls1):
            ttk.Label(control_grid, text=label).grid(row=i + 1, column=0, padx=5, pady=5, sticky=tk.W)
            for j, (button_text, command) in enumerate(buttons):
                ttk.Button(control_grid, text=button_text, command=lambda cmd=command: self.send_command(cmd)).grid(
                    row=i + 1, column=j + 1, padx=5, pady=5
                )
        
        # 第二列控制项
        controls2 = [
            ("RFID电磁铁", [("开", "M125"), ("关", "M126")]),
            ("RFID读写器", [("上翻", "M113"), ("下翻", "M114")]),
            ("刀库门", [("开", "M117"), ("关", "M118")]),
            ("读取刀库全部信息", [("移动读取", "M127")]),
            ("探针", [("上移", "M121"), ("下移", "M122")]),
            ("描边激光", [("开", "0xB4"), ("关", "0xB5")]),
            ("冷却", [("开01", "M7"), ("开02", "M8"), ("关", "M9")]),
            ("水箱电磁阀（左）", [("开", "M7"), ("关", "M9")]),
            ("水箱电磁阀（右）", [("开", "M8"), ("关", "M9")])
        ]
        
        for i, (label, buttons) in enumerate(controls2):
            ttk.Label(control_grid, text=label).grid(row=i + 1, column=3, padx=5, pady=5, sticky=tk.W)
            for j, (button_text, command) in enumerate(buttons):
                ttk.Button(control_grid, text=button_text, command=lambda cmd=command: self.send_command(cmd)).grid(
                    row=i + 1, column=j + 4, padx=5, pady=5
                )
        

    def _set_quick_debug_selftest_light(self, state: str):
        """state: 'idle' | 'ok' | 'fail'"""
        colors = {"idle": "#888888", "ok": "#22c55e", "fail": "#ef4444"}
        c = colors.get(state, colors["idle"])
        try:
            self.quick_debug_selftest_indicator.itemconfig(self._quick_debug_selftest_light, fill=c)
        except tk.TclError:
            pass

    def start_quick_debug_selftest(self):
        """快速调试：顺序发送核心指令并校验响应，全部通过亮绿灯，否则红灯。"""
        if getattr(self, "_quick_debug_selftest_busy", False):
            return
        if not self.serial_comm.is_connected():
            messagebox.showerror("错误", "串口未连接")
            return
        self._quick_debug_selftest_busy = True
        self._set_quick_debug_selftest_light("idle")
        self._quick_debug_selftest_idx = 0
        self._quick_debug_selftest_results = []
        rt = self.quick_debug_result_text
        rt.delete(1.0, tk.END)
        rt.insert(tk.END, "=== 一键自检开始 ===\n")
        rt.insert(tk.END, f"共 {len(QUICK_DEBUG_SELFTEST_STEPS)} 条指令\n\n")
        self._quick_debug_selftest_run_next()

    def _quick_debug_selftest_run_next(self):
        if not getattr(self, "_quick_debug_selftest_busy", False):
            return
        steps = QUICK_DEBUG_SELFTEST_STEPS
        idx = self._quick_debug_selftest_idx
        if idx >= len(steps):
            self._quick_debug_selftest_finish()
            return
        name, cmd = steps[idx]
        rt = self.quick_debug_result_text
        rt.insert(tk.END, f"[{idx + 1}/{len(steps)}] {name} ({cmd}) ... ")
        rt.see(tk.END)
        self.root.update_idletasks()

        ret = self.send_command(cmd, quick_debug_ui=False)
        ok = False
        reason = ""
        if ret is None:
            reason = "未收到响应或发送失败"
        else:
            try:
                resp = bytes.fromhex(ret)
            except ValueError:
                reason = "响应格式异常"
            else:
                ok, reason = validate_quick_debug_response(resp)

        line_tail = "通过\n" if ok else f"失败 — {reason}\n"
        rt.insert(tk.END, line_tail)
        rt.see(tk.END)
        self._quick_debug_selftest_results.append((name, cmd, ok, reason))
        if not ok:
            self._quick_debug_selftest_finish()
            return
        self._quick_debug_selftest_idx = idx + 1
        self.root.after(30, self._quick_debug_selftest_run_next)

    def _quick_debug_selftest_finish(self):
        self._quick_debug_selftest_busy = False
        results = getattr(self, "_quick_debug_selftest_results", [])
        all_ok = bool(results) and all(r[2] for r in results)
        self._set_quick_debug_selftest_light("ok" if all_ok else "fail")
        rt = self.quick_debug_result_text
        rt.insert(tk.END, "\n=== 自检结束 ===\n")
        rt.insert(
            tk.END,
            "全部通过，通信校验正常。\n" if all_ok else "存在失败项，请查看上述步骤。\n",
        )
        rt.see(tk.END)

    def create_stability_test_tab(self):
        """创建稳定性测试标签页"""
        stability_tab = ttk.Frame(self.notebook)
        self.notebook.add(stability_tab, text="稳定性测试")
        
        # 测试配置区域
        config_frame = ttk.LabelFrame(stability_tab, text="测试配置")
        config_frame.pack(padx=PAD_SECTION[0], pady=PAD_SECTION[1], fill=tk.X)
        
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
        self.stability_test_cmd_text = tk.Text(cmd_frame, height=3, width=30, wrap=tk.WORD, font=FONT_MONO)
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
        self.stability_test_text = tk.Text(result_frame, height=10, wrap=tk.WORD, font=FONT_MONO)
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
        ttk.Button(button_frame, text="获取机器信息", command=self.get_machine_info, style="Accent.TButton").pack(side=tk.LEFT, padx=5, pady=5)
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
        
        # 先执行获取机器信息功能，获取正确的序列号
        self.stability_test_text.insert(tk.END, "正在获取机器信息...\n")
        self.root.update_idletasks()
        
        # 执行获取机器信息
        self.get_machine_info()
        
        # 从输入框获取校验后的序列号作为起始序列号
        try:
            # 尝试将输入框中的值解析为十六进制
            self.stability_test_sequence = int(self.main_control_sequence_var.get(), 16)
            # 确保序列号在0-255的范围内
            self.stability_test_sequence = self.stability_test_sequence % 256
            self.stability_test_text.insert(tk.END, f"使用校验后的序列号作为起始序列号: 0x{self.stability_test_sequence:02X}\n")
        except ValueError:
            try:
                # 如果十六进制解析失败，尝试解析为十进制
                self.stability_test_sequence = int(self.main_control_sequence_var.get())
                # 确保序列号在0-255的范围内
                self.stability_test_sequence = self.stability_test_sequence % 256
                self.stability_test_text.insert(tk.END, f"使用校验后的序列号作为起始序列号: 0x{self.stability_test_sequence:02X}\n")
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
            import matplotlib.pyplot as plt
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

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

    def import_gcode_file(self):
        """导入GCODE文件"""
        try:
            file_path = filedialog.askopenfilename(
                title="选择GCODE文件",
                filetypes=[("GCODE文件", "*.nc *.gcode *.txt"), ("所有文件", "*.*")]
            )
            if file_path:
                with open(file_path, 'r', encoding='utf-8') as f:
                    gcode_content = f.read()
                self.gcode_text.delete(1.0, tk.END)
                self.gcode_text.insert(tk.END, gcode_content)
                self.log(f"导入GCODE文件成功: {file_path}", level="GCODE")
        except Exception as e:
            self.log(f"导入GCODE文件失败: {str(e)}", level="ERROR")
    
    def generate_simple_gcode(self):
        """生成简单GCODE（程序化展开为数百行：相对坐标 G91，往复与组合运动）"""
        try:
            lines = [
                "G21",
                "G91",
                "M03 S1000",
                "M09",
                "G0 Z2",
                "G1 Z-3 F100",
            ]
            # 多段相似测试，段内距离/进给略变化（约 28 段 × 17 行 + 头尾 ≈ 480 行）
            for seg in range(1, 29):
                d = 5 + (seg % 11) * 2  # 5,7,...,25
                feed = 360 + (seg % 8) * 35
                lines.append(f"# --- 段 {seg} ---")
                lines.append(f"G1 X{d} F{feed}")
                lines.append(f"G1 X{-d}")
                lines.append(f"G1 X{d // 2} F{feed + 20}")
                lines.append(f"G1 X{-d // 2}")
                lines.append(f"G1 Y{d}")
                lines.append(f"G1 Y{-d}")
                lines.append(f"G1 Y{d // 3}")
                lines.append(f"G1 Y{-d // 3}")
                lines.append("G1 Z2")
                lines.append("G1 Z-2")
                lines.append("G1 Z1")
                lines.append("G1 Z-1")
                hx = max(1, d // 2)
                hy = max(1, d // 2)
                hz = max(1, d // 8)
                lines.append(f"G1 X{hx} Y{hy} Z{hz}")
                lines.append(f"G1 X{-hx} Y{-hy} Z{-hz}")
                lines.append(f"G1 X{hx} Y{-hy} Z{hz}")
                lines.append(f"G1 X{-hx} Y{hy} Z{-hz}")
            lines.extend(["G0 Z10", "M05", "M30"])
            gcode = "\n".join(lines) + "\n"
            self.gcode_text.delete(1.0, tk.END)
            self.gcode_text.insert(tk.END, gcode)
            self.log(f"生成简单GCODE成功（共 {len(lines)} 行）", level="GCODE")
        except Exception as e:
            self.log(f"生成简单GCODE失败: {str(e)}", level="ERROR")
    
    def execute_gcode(self):
        """在独立线程中执行GCODE列表里面的指令"""
        self._gcode_stop_event.clear()
        threading.Thread(target=self._execute_gcode_worker, daemon=True).start()

    def stop_gcode_execution(self):
        """请求停止正在执行的 GCODE（工作线程在行间检测后退出，不发急停）。"""
        self._gcode_stop_event.set()
        self.log("已请求停止 GCODE 执行", level="GCODE")

    def on_gcode_pause_during_machining(self):
        """加工中暂停：先停止继续下发 GCODE，再发设备暂停帧。"""
        self.stop_gcode_execution()
        self._send_command_async("FE FE 04 00 01 21 22 72 FA")

    def on_gcode_end_button(self):
        """gcode结束：先停止继续下发 GCODE，再发 $BE。"""
        self.stop_gcode_execution()
        self._send_command_async("$BE")

    def _execute_gcode_worker(self):
        """GCODE执行的工作线程"""
        try:
            # 从GCODE编辑器中获取内容
            gcode_content = self.gcode_text.get(1.0, tk.END)
            # 按行分割GCODE指令
            gcode_lines = gcode_content.strip().split('\n')
            
            # 过滤掉注释和空白行
            valid_lines = [line.strip() for line in gcode_lines if line.strip() and not line.strip().startswith(';')]
            
            if not valid_lines:
                self.log("GCODE列表为空，无法执行")
                return
            
            total_lines = len(valid_lines)
            self.log(f"开始执行GCODE，共{total_lines}行有效指令", level="GCODE")
            
            # 重置进度条和执行文本
            self.progress_var.set(0)
            self.progress_percent_var.set("0%")
            self.gcode_execution_text.delete(1.0, tk.END)
            self.gcode_execution_text.insert(tk.END, f"开始执行，总计 {total_lines} 行\n")
            
            # 同时在GCODE运行日志中显示
            self.gcode_run_log_text.delete(1.0, tk.END)
            self.gcode_run_log_text.insert(tk.END, f"开始执行GCODE，共 {total_lines} 行有效指令\n")
            
            # 逐行执行GCODE指令
            executed_count = 0
            for i, line in enumerate(valid_lines, 1):
                if self._gcode_stop_event.is_set():
                    break
                # 发送GCODE指令
                ret = self.send_command(line, log_level="GCODE")
                if not self.serial_comm.is_connected():
                    self._gcode_stop_event.set()
                    self.log("串口未连接，已中止 GCODE 执行", level="ERROR")
                    break
                if response_hex_contains_grbl_error(ret, 9):
                    self._gcode_stop_event.set()
                    executed_count = i
                    self.log(
                        f"设备返回 Grbl error:9（G-code 锁定），已中止 GCODE（第 {i}/{total_lines} 行: {line}）",
                        level="GCODE",
                    )
                    break
                executed_count += 1

                # 更新UI：日志、执行文本、进度条
                self.log(f"GCODE进度: [{i}/{total_lines}] 执行指令: {line}", level="GCODE")
                
                # 在执行文本框中显示当前指令
                self.gcode_execution_text.insert(tk.END, f"[{i}/{total_lines}] {line}\n")
                self.gcode_execution_text.see(tk.END)
                
                # 在GCODE运行日志中显示
                self.gcode_run_log_text.insert(tk.END, f"[{i}/{total_lines}] {line}\n")
                self.gcode_run_log_text.see(tk.END)
                
                # 更新进度条和进度百分比
                progress = (i / total_lines) * 100
                self.progress_var.set(progress)
                self.progress_percent_var.set(f"{int(progress)}%")
                
                # 强制更新UI（虽然在子线程，但tkinter的set/insert在某些平台上会有延迟或刷新不及时）
                self.root.update_idletasks()
                
                # 行间间隔，给控制器/队列消化时间（可调 GCODE_EXEC_LINE_DELAY_SEC）
                t_end = time.time() + GCODE_EXEC_LINE_DELAY_SEC
                while time.time() < t_end:
                    if self._gcode_stop_event.is_set():
                        break
                    time.sleep(0.05)
                if self._gcode_stop_event.is_set():
                    break
            
            if self._gcode_stop_event.is_set():
                done = executed_count
                self.log(f"GCODE已停止（已执行约 {done}/{total_lines} 行）", level="GCODE")
                self.gcode_execution_text.insert(
                    tk.END,
                    f"GCODE已停止（已执行 {done}/{total_lines} 行）\n",
                )
                self.gcode_execution_text.see(tk.END)
                self.gcode_run_log_text.insert(
                    tk.END,
                    f"GCODE已停止（已执行 {done}/{total_lines} 行）\n",
                )
                self.gcode_run_log_text.see(tk.END)
                return
            
            # 末行已发出后设备仍可能运动数秒；再置 100% 与「完成」避免界面早于实际停稳
            if GCODE_EXEC_FINISH_SETTLE_SEC > 0:
                self.log(
                    f"已发送全部 GCODE，等待设备运动结束（{GCODE_EXEC_FINISH_SETTLE_SEC:.1f}s）…",
                    level="GCODE",
                )
                settle_end = time.time() + GCODE_EXEC_FINISH_SETTLE_SEC
                while time.time() < settle_end:
                    if self._gcode_stop_event.is_set():
                        self.log("GCODE：收尾等待被停止请求打断", level="GCODE")
                        return
                    time.sleep(0.05)
            
            # 完成后设置进度为100%
            self.progress_var.set(100)
            self.progress_percent_var.set("100%")
            self.gcode_execution_text.insert(tk.END, "GCODE执行完成\n")
            self.gcode_execution_text.see(tk.END)
            
            # 在GCODE运行日志中显示
            self.gcode_run_log_text.insert(tk.END, "GCODE执行完成\n")
            self.gcode_run_log_text.see(tk.END)
            self.log("GCODE执行完成", level="GCODE")
        except Exception as e:
            error_msg = f"执行GCODE失败: {str(e)}"
            self.log(error_msg, level="ERROR")
            self.gcode_execution_text.insert(tk.END, f"错误: {error_msg}\n")
            self.gcode_execution_text.see(tk.END)
            
            # 在GCODE运行日志中显示
            self.gcode_run_log_text.insert(tk.END, f"错误: {error_msg}\n")
            self.gcode_run_log_text.see(tk.END)
    
    def update_gcode_explanation(self, event=None):
        """更新GCODE解释"""
        try:
            # 从GCODE编辑器中获取内容
            gcode_content = self.gcode_text.get(1.0, tk.END)
            # 按行分割GCODE指令
            gcode_lines = gcode_content.strip().split('\n')
            
            # 定义GCODE指令解释字典
            gcode_explanations = {
                'G21': '设置单位为毫米',
                'G54': '使用工件坐标系1',
                'G90': '使用绝对坐标',
                'M06': '换刀',
                'T1': '选择刀具1',
                'M03': '主轴正转',
                'S1000': '主轴转速设置为1000rpm',
                'M09': '冷却液关闭',
                'G0': '快速移动',
                'G1': '线性进给',
                'F100': '进给速度设置为100mm/min',
                'F400': '进给速度设置为400mm/min',
                'M05': '主轴停止',
                'M30': '程序结束并复位'
            }
            
            # 生成解释
            explanation = []
            for i, line in enumerate(gcode_lines, 1):
                # 去除注释和空白
                line = line.strip()
                if not line or line.startswith(';'):
                    continue
                
                # 解析行中的指令
                commands = line.split()
                line_explanation = f"第{i}行: {line}\n"
                
                for cmd in commands:
                    if cmd in gcode_explanations:
                        line_explanation += f"  - {cmd}: {gcode_explanations[cmd]}\n"
                    else:
                        # 尝试解析坐标指令
                        if cmd.startswith('X'):
                            line_explanation += f"  - X坐标: {cmd[1:]}\n"
                        elif cmd.startswith('Y'):
                            line_explanation += f"  - Y坐标: {cmd[1:]}\n"
                        elif cmd.startswith('Z'):
                            line_explanation += f"  - Z坐标: {cmd[1:]}\n"
                        elif cmd.startswith('A'):
                            line_explanation += f"  - A轴: {cmd[1:]}\n"
                        elif cmd.startswith('F'):
                            line_explanation += f"  - 进给速度: {cmd[1:]}mm/min\n"
                        elif cmd.startswith('S'):
                            line_explanation += f"  - 主轴转速: {cmd[1:]}rpm\n"
                        elif cmd.startswith('T'):
                            line_explanation += f"  - 刀具号: {cmd[1:]}\n"
                
                explanation.append(line_explanation)
            
            # 更新解释文本框
            self.gcode_explanation_text.delete(1.0, tk.END)
            if explanation:
                self.gcode_explanation_text.insert(tk.END, '\n'.join(explanation))
            else:
                self.gcode_explanation_text.insert(tk.END, "请输入GCODE代码以查看解释")
                
            # 重置修改标志
            self.gcode_text.edit_modified(False)
        except Exception as e:
            self.log(f"更新GCODE解释失败: {str(e)}")
    
    def _send_command_async(self, command, log_level="INFO", quick_debug_ui=True):
        """在后台线程执行 send_command，避免加工中与 GCODE 并发串口时阻塞 UI 主线程。"""
        def run():
            try:
                self.send_command(command, log_level=log_level, quick_debug_ui=quick_debug_ui)
            except Exception as e:
                self.log(f"异步发送外设指令失败: {e}", level="ERROR")

        threading.Thread(target=run, daemon=True).start()

    def send_command(self, command, log_level="INFO", quick_debug_ui=True, _seq_retries_remaining=3):
        """发送外设指令（与主控测试模块协议同步）。
        quick_debug_ui=False 时不更新快速调试/外设结果框、不调用解析（供一键自检等批量场景）。"""
        try:
            with self._send_command_lock:
                return self._send_command_impl(
                    command,
                    log_level=log_level,
                    quick_debug_ui=quick_debug_ui,
                    _seq_retries_remaining=_seq_retries_remaining,
                )
        except PermissionError as e:
            self.log(
                f"发送外设指令失败: 串口写入被拒绝（可能被其他线程占用或端口异常），请重连串口或关闭其他占用该端口的程序。{e} — {command}",
                level="ERROR",
            )
            return None
        except Exception as e:
            self.log(f"发送外设指令失败: {str(e)} - {command}")
            return None

    def _send_command_impl(self, command, log_level="INFO", quick_debug_ui=True, _seq_retries_remaining=3):
        """send_command 的实际逻辑（须在 _send_command_lock 内调用）。"""
        raw_frame = _try_parse_raw_hex_protocol_frame(command)
        if raw_frame is not None:
            frame = bytearray(raw_frame)
            mid = frame[2]
            message_type = "实时消息" if mid in (0x04, 0x05) else "队列消息"
            sequence = frame[3]
        else:
            # 构建协议帧
            # 对于点动停止指令（chr(0x85)），使用实时消息
            if command == chr(0x85):
                message_type = "实时消息"
            else:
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

            # 使用当前消息序号
            if message_type == "实时消息":
                sequence = int(self.real_time_sequence_var.get(), 16)
            else:
                sequence = int(self.main_control_sequence_var.get(), 16)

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

        sent_mid = frame[2]

        # 检查串口是否连接
        if not self.serial_comm.is_connected():
            self.log(f"发送指令失败: 串口未连接 - {command}", level="ERROR")
            return None

        # 记录日志（完整十六进制帧直发，不再二次封装）
        hex_frame = " ".join(f"{b:02X}" for b in frame)
        if raw_frame is not None:
            self.log(f"发送外设指令: {hex_frame}", level=log_level)
        else:
            self.log(f"发送外设指令: {command} -> {hex_frame}", level=log_level)

        # 与 SerialCommunication.send_command 共用同一端口锁，避免多线程 WriteFile 冲突 (PermissionError)
        response = self.serial_comm.write_frame_and_read_raw(bytes(frame))

        # 记录接收到的响应数据
        if response:
            self.log(f"直接读取到外设响应数据: {response.hex().upper()}")
        else:
            self.log(f"未接收到外设响应数据: {command}")
            # 在快速调试标签页显示未收到响应
            if quick_debug_ui and hasattr(self, "quick_debug_result_text"):
                rt = self.quick_debug_result_text
                rt.delete(1.0, tk.END)
                rt.insert(tk.END, f"已发送指令: {hex_frame}\n\n")
                rt.insert(tk.END, "未收到响应\n")

        if response:
            hex_response = " ".join(f"{b:02X}" for b in response)

            # 检查是否是消息序号错误
            # 解析响应帧，检查是否有错误码0x03
            index = 0
            response_data = response
            while index < len(response_data):
                # 寻找帧头 FE FE
                if response_data[index : index + 2] == b"\xFE\xFE":
                    # 提取消息ID
                    message_id = response_data[index + 2]
                    # 提取序列号
                    response_sequence = response_data[index + 3]
                    # 提取载荷长度
                    payload_length = response_data[index + 4]
                    # 计算帧长度
                    frame_length = 2 + 1 + 1 + 1 + payload_length + 2 + 1  # FE FE + 消息ID + 序列号 + 载荷长度 + 载荷 + CRC + FA

                    if index + frame_length <= len(response_data):
                        # 提取载荷
                        payload = response_data[index + 5 : index + 5 + payload_length]
                        # 提取帧尾
                        frame_tail = response_data[index + 5 + payload_length + 2]

                        if frame_tail == 0xFA and payload_length > 0:
                            error_code = payload[0]
                            resp_mid = message_id
                            if error_code != 0x03:
                                index += 1
                                continue
                            if _seq_retries_remaining <= 0:
                                self.log("消息序号错误：已达自动重试上限，请检查「队列/实时消息序号」或设备状态")
                                break

                            correct_sequence = response_sequence

                            # 队列成功/失败响应 0x02、0x03：更新界面序号后按原 command 重发（封装路径会重算帧）
                            if resp_mid in (0x02, 0x03):
                                self.log(f"消息序号错误，调整序列号为: {correct_sequence}")
                                if message_type == "实时消息":
                                    self.real_time_sequence_var.set(f"{correct_sequence:X}")
                                    self.serial_comm.realtime_sequence = correct_sequence
                                else:
                                    self.main_control_sequence_var.set(f"{correct_sequence:X}")
                                    self.serial_comm.queue_sequence = correct_sequence
                                self.log(f"重新发送外设指令: {command}")
                                self.send_command(
                                    command,
                                    log_level=log_level,
                                    quick_debug_ui=quick_debug_ui,
                                    _seq_retries_remaining=_seq_retries_remaining - 1,
                                )
                                return None

                            # 实时响应 0x05 且载荷 0x03：设备提示序号错误；原始十六进制帧需改第 4 字节并重算 CRC
                            if resp_mid == 0x05:
                                self.log(f"消息序号错误(实时响应 0x05)，设备期望序号: 0x{correct_sequence:02X}")
                                if raw_frame is not None:
                                    patched = _raw_frame_with_sequence_byte(bytes(frame), correct_sequence)
                                    if len(patched) != len(frame) or patched == bytes(frame):
                                        self.log("无法修补原始帧序号，放弃自动重发", level="ERROR")
                                        break
                                    new_cmd = " ".join(f"{b:02X}" for b in patched)
                                    if sent_mid in (0x04, 0x05):
                                        self.real_time_sequence_var.set(f"{correct_sequence:X}")
                                        self.serial_comm.realtime_sequence = correct_sequence
                                    else:
                                        self.main_control_sequence_var.set(f"{correct_sequence:X}")
                                        self.serial_comm.queue_sequence = correct_sequence
                                    self.log(f"已更正序号并重发: {new_cmd}")
                                    self.send_command(
                                        new_cmd,
                                        log_level=log_level,
                                        quick_debug_ui=quick_debug_ui,
                                        _seq_retries_remaining=_seq_retries_remaining - 1,
                                    )
                                    return None
                                if message_type == "实时消息":
                                    self.real_time_sequence_var.set(f"{correct_sequence:X}")
                                    self.serial_comm.realtime_sequence = correct_sequence
                                else:
                                    self.main_control_sequence_var.set(f"{correct_sequence:X}")
                                    self.serial_comm.queue_sequence = correct_sequence
                                self.log(f"重新发送外设指令: {command}")
                                self.send_command(
                                    command,
                                    log_level=log_level,
                                    quick_debug_ui=quick_debug_ui,
                                    _seq_retries_remaining=_seq_retries_remaining - 1,
                                )
                                return None
                index += 1

            # 如果不是序列号错误，显示解析结果
            if quick_debug_ui:
                if hasattr(self, "quick_debug_result_text"):
                    rt = self.quick_debug_result_text
                    rt.delete(1.0, tk.END)
                    rt.insert(tk.END, f"已发送指令: {hex_frame}\n\n")
                    rt.insert(tk.END, f"收到响应: {hex_response}\n\n")
                    self._parse_frame(
                        response,
                        "快速调试指令响应",
                        result_widget=rt,
                    )
                elif hasattr(self, "peripheral_test_module") and getattr(self.peripheral_test_module, "result_text", None):
                    rt = self.peripheral_test_module.result_text
                    rt.delete(1.0, tk.END)
                    rt.insert(tk.END, f"已发送指令: {hex_frame}\n\n")
                    rt.insert(tk.END, f"收到响应: {hex_response}\n\n")
                    self._parse_frame(
                        response,
                        "外设指令响应",
                        result_widget=rt,
                    )
                else:
                    self._parse_frame(response, "外设响应数据")
            self.log(f"接收外设响应: {hex_response}")
        else:
            self.log(f"未收到外设响应: {command}")
            if quick_debug_ui and hasattr(self, "peripheral_test_module") and getattr(
                self.peripheral_test_module, "result_text", None
            ):
                rt = self.peripheral_test_module.result_text
                rt.delete(1.0, tk.END)
                rt.insert(tk.END, f"已发送指令: {hex_frame}\n\n未收到响应\n")

        # 更新序列号，与主控测试一致
        sequence = (sequence + 1) % 256
        if message_type == "实时消息":
            self.real_time_sequence_var.set(f"{sequence:X}")
        else:
            self.main_control_sequence_var.set(f"{sequence:X}")

        # 返回响应内容
        return response.hex().upper() if response else None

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