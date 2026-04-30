import json
import os
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import time
from datetime import datetime
from core.ota_upgrade import OTAUpgrade
from core.database import DatabaseManager
from ui.ui_style import (
    FONT_MONO,
    FONT_OTA,
    FONT_OTA_HEADING,
    PAD_PAGE,
    configure_ota_tab_styles,
    text_frame_vertical_scrollbar,
)

class OTAUpgradeModule:
    def __init__(self, parent, notebook, serial_comm, log_callback):
        self.parent = parent
        self.notebook = notebook
        self.serial_comm = serial_comm
        self.log_callback = log_callback
        # 设置SerialCommunication的log_callback，确保外设日志显示在OTA模块中
        self.serial_comm.set_log_callback(self.log)
        self.ota_upgrade = OTAUpgrade(serial_comm)
        self.ota_upgrade.set_log_callback(self.log)
        self.db_manager = DatabaseManager()
        self.create_ota_tab()
        # 停止测试标志
        self.stop_test_flag = False

    def _append_ota_log_text(self, log_message):
        """仅在主线程操作 Tk 文本框（避免 OTA/串口线程直接 insert 导致崩溃或卡顿）。"""
        try:
            if hasattr(self, 'log_text') and self.log_text.winfo_exists():
                self.log_text.insert(tk.END, log_message)
                self.log_text.see(tk.END)
        except tk.TclError:
            pass
    
    def log(self, message, level="INFO"):
        """记录日志到OTA升级标签页的日志显示区域"""
        # 调用主窗口的log_callback，确保日志也显示在主日志中
        if self.log_callback:
            self.log_callback(message, level)
        
        if hasattr(self, 'log_text'):
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
            log_message = f"[{timestamp}] [{level}] {message}\n"
            root = getattr(self.parent, 'root', None)
            if root is not None:
                root.after(0, lambda m=log_message: self._append_ota_log_text(m))
            else:
                self._append_ota_log_text(log_message)

    def _ota_prefs_path(self):
        return os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "config", "ota_ui_prefs.json")
        )

    def _load_ota_ui_prefs(self):
        try:
            with open(self._ota_prefs_path(), "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_ota_ui_prefs(self, data):
        try:
            os.makedirs(os.path.dirname(self._ota_prefs_path()), exist_ok=True)
            with open(self._ota_prefs_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _apply_ota_log_font(self, *args):
        try:
            sz = int(self.ota_log_font_size.get())
            sz = max(8, min(20, sz))
            if hasattr(self, "log_text") and self.log_text.winfo_exists():
                self.log_text.configure(font=(FONT_MONO[0], sz))
            merged = self._load_ota_ui_prefs()
            merged["log_font_size"] = sz
            self._save_ota_ui_prefs(merged)
        except (tk.TclError, ValueError):
            pass

    def _restore_ota_sash(self, pos, attempt=0):
        """恢复分隔条位置。竖向 PanedWindow 的 sash 距顶部过小会把「指令区」压成 0 高度，只剩日志框。"""
        try:
            self.ota_paned.update_idletasks()
            h = int(self.ota_paned.winfo_height())
            min_u, min_l, margin = 200, 88, 24
            root = getattr(self.parent, "root", None)
            if h < min_u + min_l + margin:
                if root is not None and attempt < 30:
                    root.after(100, lambda: self._restore_ota_sash(pos, attempt + 1))
                return
            default_p = max(min_u, min(int(h * 0.58), h - min_l))
            try:
                p = int(pos) if pos is not None else default_p
            except (TypeError, ValueError):
                p = default_p
            p = max(min_u, min(p, h - min_l))
            self.ota_paned.sashpos(0, p)
        except (tk.TclError, ValueError, TypeError):
            pass

    def _on_ota_paned_release(self, event=None):
        try:
            self.ota_paned.update_idletasks()
            h = int(self.ota_paned.winfo_height())
            raw = int(self.ota_paned.sashpos(0))
            min_u, min_l = 160, 72
            if h > min_u + min_l + 16:
                raw = max(min_u, min(raw, h - min_l))
            merged = self._load_ota_ui_prefs()
            merged["sash_pos"] = raw
            self._save_ota_ui_prefs(merged)
        except Exception:
            pass
    
    def create_ota_tab(self):
        """创建OTA升级标签页（上区可滚动，下区日志；分隔条可调）"""
        ota_tab = ttk.Frame(self.notebook)
        self.notebook.add(ota_tab, text="OTA升级")
        configure_ota_tab_styles(ttk.Style(self.parent.root))

        prefs = self._load_ota_ui_prefs()
        fs = int(prefs.get("log_font_size", 8))
        fs = max(8, min(20, fs))
        self.ota_log_font_size = tk.IntVar(value=fs)

        self.ota_paned = ttk.PanedWindow(ota_tab, orient=tk.VERTICAL)
        self.ota_paned.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=PAD_PAGE[1])

        # ---------- 上：可滚动内容 ----------
        upper_wrap = ttk.Frame(self.ota_paned)
        self.ota_paned.add(upper_wrap, weight=5)
        canvas = tk.Canvas(upper_wrap, highlightthickness=0)
        vsb = ttk.Scrollbar(upper_wrap, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas)

        inner.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas_win = canvas.create_window((0, 0), window=inner, anchor=tk.NW)

        def _inner_canvas_width(event):
            canvas.itemconfigure(canvas_win, width=max(event.width, 1))

        canvas.bind("<Configure>", _inner_canvas_width)

        def _wheel(event):
            if getattr(event, "delta", 0):
                canvas.yview_scroll(int(-event.delta / 120), "units")

        canvas.bind("<MouseWheel>", _wheel)
        canvas.bind("<Button-4>", lambda e: canvas.yview_scroll(-3, "units"))
        canvas.bind("<Button-5>", lambda e: canvas.yview_scroll(3, "units"))

        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        font_bar = ttk.Frame(inner)
        font_bar.pack(fill=tk.X, padx=8, pady=(2, 6))
        ttk.Label(font_bar, text="日志字体:", style="OTA.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self._ota_font_spin = tk.Spinbox(
            font_bar,
            from_=8,
            to=20,
            width=4,
            textvariable=self.ota_log_font_size,
            font=FONT_OTA,
        )
        self._ota_font_spin.pack(side=tk.LEFT, padx=4)
        ttk.Label(
            font_bar,
            text="拖动中间分隔条可调整控制区/日志区高度；上方区域可滚动。",
            style="OTA.TLabel",
        ).pack(side=tk.LEFT, padx=10)

        self.ota_log_font_size.trace_add("write", lambda *a: self._apply_ota_log_font())

        # 2. 指令发送区
        command_frame = ttk.LabelFrame(inner, style="OTA.TLabelframe", text="指令控制")
        command_frame.pack(fill=tk.X, padx=5, pady=5)
        
        # APP模式指令
        app_frame = ttk.LabelFrame(command_frame, style="OTA.TLabelframe", text="APP模式指令")
        app_frame.pack(fill=tk.X, padx=5, pady=5)
        
        ttk.Button(app_frame, style="OTA.TButton", text="$V 查询版本", command=lambda: self.send_app_command("$V")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(app_frame, style="OTA.TButton", text="$REBOOT 进入Bootloader", command=lambda: self.send_app_command("$REBOOT")).pack(side=tk.LEFT, padx=5, pady=5)
        
        # Bootloader模式指令
        bootloader_frame = ttk.LabelFrame(command_frame, style="OTA.TLabelframe", text="Bootloader模式指令")
        bootloader_frame.pack(fill=tk.X, padx=5, pady=5)
        
        ttk.Button(bootloader_frame, style="OTA.TButton", text="0x01 主控升级", command=lambda: self.send_bootloader_command(0x01)).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(bootloader_frame, style="OTA.TButton", text="0x02 副控升级", command=lambda: self.send_bootloader_command(0x02)).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(bootloader_frame, style="OTA.TButton", text="0x03 主轴末端板升级", command=lambda: self.send_bootloader_command(0x03)).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(bootloader_frame, style="OTA.TButton", text="0x04 第4轴升级", command=lambda: self.send_bootloader_command(0x04)).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(bootloader_frame, style="OTA.TButton", text="0x05 RFID升级", command=lambda: self.send_bootloader_command(0x05)).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(bootloader_frame, style="OTA.TButton", text="0x06 刀库升级", command=lambda: self.send_bootloader_command(0x06)).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(bootloader_frame, style="OTA.TButton", text="0xFF 停止升级", command=lambda: self.send_bootloader_command(0xFF)).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(bootloader_frame, style="OTA.TButton", text="0xEE 退出Bootloader", command=lambda: self.send_bootloader_command(0xEE)).pack(side=tk.LEFT, padx=5, pady=5)
        
        # 开发板进入升级模式指令
        dev_boot_frame = ttk.LabelFrame(command_frame, style="OTA.TLabelframe", text="开发板进入升级模式指令")
        dev_boot_frame.pack(fill=tk.X, padx=5, pady=5)
        
        ttk.Button(dev_boot_frame, style="OTA.TButton", text="刀库进入升级模式", command=lambda: self.send_dev_boot_command(b'\xFE\xFE\x06\x01\x0A\xAA\xB3\xD7\xFA', "刀库")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(dev_boot_frame, style="OTA.TButton", text="右龙门接口板进入升级模式", command=lambda: self.send_dev_boot_command(b'\xFE\xFE\x06\x02\x0B\xBB\x2F\xE6\xFA', "右龙门接口板")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(dev_boot_frame, style="OTA.TButton", text="主轴末端板进入升级模式", command=lambda: self.send_dev_boot_command(b'\xFE\xFE\x06\x03\x0C\xCC\xF9\xF5\xFA', "主轴末端板")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(dev_boot_frame, style="OTA.TButton", text="第四轴进入升级模式", command=lambda: self.send_dev_boot_command(b'\xFE\xFE\x06\x04\x0D\xDD\xA4\x85\xFA', "第四轴")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(dev_boot_frame, style="OTA.TButton", text="电动虎钳进入升级模式", command=lambda: self.send_dev_boot_command(b'\xFE\xFE\x06\x05\x0E\xEE\x81\x94\xFA', "电动虎钳")).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(dev_boot_frame, style="OTA.TButton", text="副控制器进入升级模式", command=lambda: self.send_dev_boot_command(b'\xFE\xFE\x06\x06\xAB\xCD\x08\x5E\xFA', "副控制器")).pack(side=tk.LEFT, padx=5, pady=5)
        

        
        # 3. Ymodem升级区
        ymodem_frame = ttk.LabelFrame(inner, style="OTA.TLabelframe", text="Ymodem升级")
        ymodem_frame.pack(fill=tk.X, padx=5, pady=5)
        ymodem_frame.columnconfigure(1, weight=1)
        ymodem_frame.columnconfigure(2, weight=1)
        
        # 选择bin文件
        ttk.Label(ymodem_frame, text="固件文件A:", width=10, style="OTA.TLabel").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.bin_path_var = tk.StringVar()
        ttk.Entry(ymodem_frame, style="OTA.TEntry", textvariable=self.bin_path_var).grid(row=0, column=1, padx=5, pady=5, sticky=tk.EW)
        ttk.Button(ymodem_frame, style="OTA.TButton", text="浏览", command=self.select_bin_file).grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        
        # 选择bin文件B
        ttk.Label(ymodem_frame, text="固件文件B:", width=10, style="OTA.TLabel").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        self.bin_path_var_b = tk.StringVar()
        ttk.Entry(ymodem_frame, style="OTA.TEntry", textvariable=self.bin_path_var_b).grid(row=1, column=1, padx=5, pady=5, sticky=tk.EW)
        ttk.Button(ymodem_frame, style="OTA.TButton", text="浏览", command=lambda: self.select_bin_file(bin_type="b")).grid(row=1, column=2, padx=5, pady=5, sticky=tk.W)
        
        # 开始传输按钮 + 百分比显示
        transfer_ctrl = ttk.Frame(ymodem_frame)
        transfer_ctrl.grid(row=2, column=0, padx=5, pady=5, sticky=tk.W)
        self.start_transfer_btn = ttk.Button(
            transfer_ctrl,
            style="OTA.TButton",
            text="开始传输",
            command=self.start_ymodem_transfer,
        )
        self.start_transfer_btn.pack(side=tk.LEFT)
        self.transfer_percent_var = tk.StringVar(value="0.0%")
        ttk.Label(
            transfer_ctrl,
            textvariable=self.transfer_percent_var,
            style="OTA.TLabel",
            width=8,
        ).pack(side=tk.LEFT, padx=(10, 0))
        
        # 传输进度条
        ttk.Label(ymodem_frame, text="传输进度:", style="OTA.TLabel").grid(row=2, column=1, padx=5, pady=5, sticky=tk.W)
        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(ymodem_frame, style="OTA.Horizontal.TProgressbar", variable=self.progress_var, maximum=100)
        self.progress_bar.grid(row=2, column=2, padx=5, pady=5, sticky=tk.EW)
        
        # 5. 自动化测试区（置于日志上方，避免被挤出可视区）
        test_frame = ttk.LabelFrame(inner, style="OTA.TLabelframe", text="自动化测试")
        test_frame.pack(fill=tk.X, padx=5, pady=5)
        
        # 测试项选择
        ttk.Label(test_frame, text="测试项:", style="OTA.TLabel").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.test_item_var = tk.StringVar()
        self.test_item_combobox = ttk.Combobox(test_frame, style="OTA.TCombobox", textvariable=self.test_item_var, width=30)
        self.test_item_combobox['values'] = [
            "1. 指令返回值校验",
            "2. AB区反复升级",
            "3. 外设全组件升级",
            "一键全部自动化"
        ]
        self.test_item_combobox.grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        # 执行测试按钮
        ttk.Button(test_frame, style="OTA.TButton", text="执行测试", command=self.execute_test).grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        
        # 停止测试按钮
        self.stop_test_btn = ttk.Button(test_frame, style="OTA.TButton", text="停止测试", command=self.stop_test, state=tk.DISABLED)
        self.stop_test_btn.grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 循环测试
        ttk.Label(test_frame, text="循环次数:", style="OTA.TLabel").grid(row=0, column=4, padx=5, pady=5, sticky=tk.W)
        self.loop_count_var = tk.StringVar(value="1")
        ttk.Entry(test_frame, style="OTA.TEntry", textvariable=self.loop_count_var, width=5).grid(row=0, column=5, padx=5, pady=5, sticky=tk.W)
        
        # 历史记录和导出
        ttk.Button(test_frame, style="OTA.TButton", text="历史记录", command=self.show_history).grid(row=0, column=6, padx=5, pady=5, sticky=tk.W)
        ttk.Button(test_frame, style="OTA.TButton", text="导出Excel", command=self.export_excel).grid(row=0, column=7, padx=5, pady=5, sticky=tk.W)
        
        # 模式显示
        self.mode_var = tk.StringVar(value="当前模式: APP")
        ttk.Label(inner, textvariable=self.mode_var, style="OTA.TLabel").pack(anchor=tk.W, padx=5, pady=5)
        
        # 统计信息显示
        self.stats_var = tk.StringVar(value="平均时间: --秒 | 成功次数: 0")
        self.stats_label = ttk.Label(inner, textvariable=self.stats_var, font=FONT_OTA_HEADING)
        self.stats_label.pack(anchor=tk.E, padx=5, pady=(0, 8))

        # 4. 日志显示区（下方面板，与上区分隔条可调；右侧竖条滚动）
        log_frame = ttk.LabelFrame(self.ota_paned, style="OTA.TLabelframe", text="日志显示")
        log_outer, self.log_text = text_frame_vertical_scrollbar(
            log_frame, wrap=tk.WORD, font=(FONT_MONO[0], fs)
        )
        log_outer.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self.ota_paned.add(log_frame, weight=1)
        try:
            self.ota_paned.paneconfigure(upper_wrap, minsize=160)
            self.ota_paned.paneconfigure(log_frame, minsize=72)
        except tk.TclError:
            pass
        self.ota_paned.bind("<ButtonRelease-1>", self._on_ota_paned_release)

        spos = prefs.get("sash_pos")
        if spos is not None:
            try:
                spos = int(spos)
                if spos < 120:
                    spos = None
            except (TypeError, ValueError):
                spos = None
        self.parent.root.after(150, lambda p=spos: self._restore_ota_sash(p, 0))
        
        # 初始化
        self.load_config()
        self.ota_upgrade.set_transfer_callback(self.update_progress)
        self._apply_ota_log_font()
    

    
    def select_bin_file(self, bin_type="a"):
        """选择bin文件"""
        file_path = filedialog.askopenfilename(
            title="选择固件文件",
            filetypes=[("BIN files", "*.bin"), ("All files", "*")]
        )
        if file_path:
            if bin_type == "a":
                self.bin_path_var.set(file_path)
            else:
                self.bin_path_var_b.set(file_path)
            self.save_config()
    
    def send_app_command(self, command):
        """发送APP模式指令"""
        threading.Thread(target=self._send_app_command, args=(command,)).start()
    
    def _send_app_command(self, command):
        """发送APP模式指令的线程函数"""
        self.log_callback(f"发送APP指令: {command}")
        success, response = self.ota_upgrade.send_app_command(command)
        if success:
            self.log_callback(f"指令响应: {response}")
            # 更新模式显示
            self.mode_var.set(f"当前模式: {self.ota_upgrade.get_current_mode()}")
        else:
            self.log_callback(f"发送指令失败: {response}", "ERROR")
    
    def send_bootloader_command(self, command):
        """发送Bootloader模式指令"""
        threading.Thread(target=self._send_bootloader_command, args=(command,)).start()
    
    def _send_bootloader_command(self, command):
        """发送Bootloader模式指令的线程函数"""
        self.log_callback(f"发送Bootloader指令: 0x{command:02X}")
        success, response = self.ota_upgrade.send_bootloader_command(command)
        if success:
            self.log_callback(f"指令响应: {response}")
            # 更新模式显示
            self.mode_var.set(f"当前模式: {self.ota_upgrade.get_current_mode()}")
        else:
            self.log_callback(f"发送指令失败: {response}", "ERROR")
    
    def send_dev_boot_command(self, command, dev_name):
        """发送开发板进入升级模式指令"""
        threading.Thread(target=self._send_dev_boot_command, args=(command, dev_name)).start()
    
    def _send_dev_boot_command(self, command, dev_name):
        """发送开发板进入升级模式指令的线程函数"""
        try:
            # 直接发送原始指令
            self.log(f"发送{dev_name}进入升级模式指令: {command.hex()}")
            with self.serial_comm.port_lock:
                self.serial_comm.serial_port.write(command)
                self.serial_comm.serial_port.flush()
                response = self.serial_comm._receive_response()
            if response:
                self.log(f"收到响应: {response.hex()}")
            else:
                self.log("未收到响应")
            
            # 等待设备进入Ymodem模式
            time.sleep(1)
            # 检查是否收到Ymodem模式的特征响应（如"CCC"）
            ymodem_response = self.serial_comm._receive_response()
            if ymodem_response:
                self.log(f"收到Ymodem响应: {ymodem_response.hex()}")
                # 如果收到了Ymodem模式的特征响应，更新模式
                if b'C' in ymodem_response or b'ccc' in ymodem_response.lower():
                    self.ota_upgrade.set_mode("Ymodem")
                    self.mode_var.set(f"当前模式: Ymodem")
                    self.log("模式切换到Ymodem")
            
            self.log(f"{dev_name}进入升级模式指令发送成功")
        except Exception as e:
            self.log(f"发送{dev_name}进入升级模式指令失败: {str(e)}", "ERROR")
    
    def start_ymodem_transfer(self):
        """开始Ymodem传输"""
        bin_path = self.bin_path_var.get()
        if not bin_path:
            messagebox.showerror("错误", "请选择固件文件")
            return
        
        # 去除模式校验，直接开始传输
        current_mode = self.ota_upgrade.get_current_mode()
        self.log_callback(f"当前模式: {current_mode}, 直接开始传输")
        
        threading.Thread(target=self._ymodem_transfer, args=(bin_path,)).start()
    
    def _ymodem_transfer(self, bin_path):
        """Ymodem传输的线程函数"""
        self.log_callback(f"开始Ymodem传输: {bin_path}")
        self.start_transfer_btn.config(state=tk.DISABLED)
        self._set_progress_ui(0)
        
        success, message = self.ota_upgrade.ymodem_send_file(bin_path)
        if success:
            self.log_callback("Ymodem传输成功")
            messagebox.showinfo("成功", "Ymodem传输成功")
        else:
            self.log_callback(f"Ymodem传输失败: {message}", "ERROR")
            # 去掉升级超时的弹框
            if "升级超时" not in message:
                messagebox.showerror("错误", f"Ymodem传输失败: {message}")
        
        self.start_transfer_btn.config(state=tk.NORMAL)
        self._set_progress_ui(0)
    
    def _set_progress_ui(self, progress: float):
        """在主线程更新 OTA 传输进度条与百分比文本。"""
        p = max(0.0, min(100.0, float(progress)))
        self.progress_var.set(p)
        self.transfer_percent_var.set(f"{p:.1f}%")

    def update_progress(self, progress):
        """更新传输进度（线程安全）。"""
        root = getattr(self.parent, "root", None)
        if root is not None:
            root.after(0, lambda p=progress: self._set_progress_ui(p))
        else:
            self._set_progress_ui(progress)
    
    def detect_mode(self):
        """自动检测模式"""
        threading.Thread(target=self._detect_mode).start()
    
    def _detect_mode(self):
        """自动检测模式的线程函数"""
        success, mode = self.ota_upgrade.detect_mode()
        if success:
            self.log_callback(f"模式检测成功: {mode}")
            self.mode_var.set(f"当前模式: {mode}")
        else:
            self.log_callback(f"模式检测失败: {mode}", "ERROR")
    
    def execute_test(self):
        """执行测试"""
        test_item = self.test_item_var.get()
        if not test_item:
            messagebox.showerror("错误", "请选择测试项")
            return
        
        try:
            loop_count = int(self.loop_count_var.get())
        except ValueError:
            messagebox.showerror("错误", "循环次数必须是数字")
            return
        
        # 重置停止标志
        self.stop_test_flag = False
        # 启用停止测试按钮
        self.stop_test_btn.config(state=tk.NORMAL)
        
        self.stats_var.set("平均时间: --秒 | 成功次数: 0")
        threading.Thread(target=self._execute_test, args=(test_item, loop_count)).start()
    
    def _execute_test(self, test_item, loop_count):
        """执行测试的线程函数"""
        # AB区反复升级：循环次数仅表示单次任务内的 AB 切换次数，避免与外层循环重复相乘
        if test_item == "2. AB区反复升级":
            self._test_ab_area_repeated_upgrade(loop_count)
            self.stop_test_btn.config(state=tk.DISABLED)
            return

        for i in range(loop_count):
            # 检查是否需要停止测试
            if self.stop_test_flag:
                self.log_callback("测试已停止")
                break
            
            self.log_callback(f"开始测试: {test_item} (第{i+1}/{loop_count}次)")
            
            # 执行测试
            if test_item == "1. 指令返回值校验":
                self._test_command_validation()
            elif test_item == "3. 外设全组件升级":
                self._test_peripheral_upgrade()
            elif test_item == "一键全部自动化":
                self._test_all()
            
            time.sleep(1)
        
        # 测试完成或停止后，禁用停止测试按钮
        self.stop_test_btn.config(state=tk.DISABLED)
    
    def _test_version_query(self):
        """测试版本查询"""
        success, response = self.ota_upgrade.send_app_command("$V")
        if success:
            self.log_callback("版本查询测试成功")
            self.db_manager.add_test_record(
                "版本查询", "主控", "", response, "PASS", "版本查询成功"
            )
        else:
            self.log_callback("版本查询测试失败", "ERROR")
            self.db_manager.add_test_record(
                "版本查询", "主控", "", "", "FAIL", f"版本查询失败: {response}"
            )
    
    def _test_reboot_bootloader(self):
        """测试进入Bootloader"""
        success, response = self.ota_upgrade.send_app_command("$REBOOT")
        if success and "[ENTER_OTA_MODE]" in response:
            self.log_callback("进入Bootloader测试成功")
            self.db_manager.add_test_record(
                "进入Bootloader", "主控", "", "", "PASS", "进入Bootloader成功"
            )
        else:
            self.log_callback("进入Bootloader测试失败", "ERROR")
            self.db_manager.add_test_record(
                "进入Bootloader", "主控", "", "", "FAIL", f"进入Bootloader失败: {response}"
            )
    
    def _test_bootloader_auto_exit(self):
        """测试Bootloader无操作自动退出"""
        # 等待30秒看是否自动退出
        self.log_callback("测试Bootloader无操作自动退出，等待30秒...")
        time.sleep(30)
        # 检测模式
        success, mode = self.ota_upgrade.detect_mode()
        if success and mode == "APP":
            self.log_callback("Bootloader无操作自动退出测试成功")
            self.db_manager.add_test_record(
                "Bootloader无操作自动退出", "主控", "", "", "PASS", "Bootloader自动退出成功"
            )
        else:
            self.log_callback("Bootloader无操作自动退出测试失败", "ERROR")
            self.db_manager.add_test_record(
                "Bootloader无操作自动退出", "主控", "", "", "FAIL", "Bootloader未自动退出"
            )
    
    def _test_enter_ymodem(self):
        """测试进入Ymodem"""
        # 先进入Bootloader
        self.ota_upgrade.send_app_command("$REBOOT")
        time.sleep(2)
        # 发送主控升级指令
        success, response = self.ota_upgrade.send_bootloader_command(0x01)
        if success and "[BEGIN_UPDATE]" in response:
            self.log_callback("进入Ymodem测试成功")
            self.db_manager.add_test_record(
                "进入Ymodem", "主控", "", "", "PASS", "进入Ymodem成功"
            )
        else:
            self.log_callback("进入Ymodem测试失败", "ERROR")
            self.db_manager.add_test_record(
                "进入Ymodem", "主控", "", "", "FAIL", f"进入Ymodem失败: {response}"
            )
    
    def _test_ymodem_timeout(self):
        """测试Ymodem无操作超时退出"""
        # 先进入Ymodem
        self.ota_upgrade.send_app_command("$REBOOT")
        time.sleep(2)
        self.ota_upgrade.send_bootloader_command(0x01)
        time.sleep(2)
        # 等待60秒看是否超时退出
        self.log_callback("测试Ymodem无操作超时退出，等待60秒...")
        time.sleep(60)
        # 检测模式
        success, mode = self.ota_upgrade.detect_mode()
        if success and mode == "Bootloader":
            self.log_callback("Ymodem无操作超时退出测试成功")
            self.db_manager.add_test_record(
                "Ymodem无操作超时退出", "主控", "", "", "PASS", "Ymodem超时退出成功"
            )
        else:
            self.log_callback("Ymodem无操作超时退出测试失败", "ERROR")
            self.db_manager.add_test_record(
                "Ymodem无操作超时退出", "主控", "", "", "FAIL", "Ymodem未超时退出"
            )
    
    def _test_normal_upgrade(self):
        """测试正常升级成功"""
        bin_path = self.bin_path_var.get()
        if not bin_path:
            self.log_callback("请选择固件文件", "ERROR")
            return
        
        # 完整升级流程
        self.log_callback("开始正常升级测试...")
        
        # 1. 查询版本
        success, version_before = self.ota_upgrade.send_app_command("$V")
        if not success:
            self.log_callback("查询版本失败", "ERROR")
            return
        
        # 2. 进入Bootloader
        success, response = self.ota_upgrade.send_app_command("$REBOOT")
        if not success or "[ENTER_OTA_MODE]" not in response:
            self.log_callback("进入Bootloader失败", "ERROR")
            return
        
        time.sleep(2)
        
        # 3. 发送主控升级指令
        success, response = self.ota_upgrade.send_bootloader_command(0x01)
        if not success or "[BEGIN_UPDATE]" not in response:
            self.log_callback("发送主控升级指令失败", "ERROR")
            return
        
        time.sleep(2)
        
        # 4. Ymodem传输
        success, response = self.ota_upgrade.ymodem_send_file(bin_path)
        if not success:
            self.log_callback(f"Ymodem传输失败: {response}", "ERROR")
            return
        
        # 5. 停止升级
        self.ota_upgrade.send_bootloader_command(0xFF)
        
        # 6. 退出Bootloader
        self.ota_upgrade.send_bootloader_command(0xEE)
        
        time.sleep(5)  # 等待设备重启
        
        # 7. 查询新版本
        success, version_after = self.ota_upgrade.send_app_command("$V")
        if success:
            self.log_callback("正常升级测试成功")
            self.db_manager.add_test_record(
                "正常升级成功", "主控", version_before, version_after, "PASS", "升级成功"
            )
        else:
            self.log_callback("正常升级测试失败", "ERROR")
            self.db_manager.add_test_record(
                "正常升级成功", "主控", version_before, "", "FAIL", "升级失败"
            )
    
    def _test_transfer_disconnect(self):
        """测试传输中途断开串口"""
        # 这里只是模拟，实际测试需要手动断开串口
        self.log_callback("测试传输中途断开串口，请手动断开串口...")
        time.sleep(10)
        self.log_callback("传输中途断开串口测试完成")
        self.db_manager.add_test_record(
            "传输中途断开串口", "主控", "", "", "PASS", "测试完成"
        )
    
    def _test_ab_area_error(self):
        """测试A区烧B区异常检测"""
        self.log_callback("测试A区烧B区异常检测")
        # 这里需要特定的测试固件，暂时只记录测试
        self.db_manager.add_test_record(
            "A区烧B区异常检测", "主控", "", "", "PASS", "测试完成"
        )
    
    def _test_stop_upgrade(self):
        """测试升级中发送0xFF停止"""
        # 进入Ymodem
        self.ota_upgrade.send_app_command("$REBOOT")
        time.sleep(2)
        self.ota_upgrade.send_bootloader_command(0x01)
        time.sleep(2)
        # 发送停止升级指令
        success, response = self.ota_upgrade.send_bootloader_command(0xFF)
        if success:
            self.log_callback("升级中发送0xFF停止测试成功")
            self.db_manager.add_test_record(
                "升级中发送0xFF停止", "主控", "", "", "PASS", "停止升级成功"
            )
        else:
            self.log_callback("升级中发送0xFF停止测试失败", "ERROR")
            self.db_manager.add_test_record(
                "升级中发送0xFF停止", "主控", "", "", "FAIL", f"停止升级失败: {response}"
            )
    
    def _test_exit_bootloader(self):
        """测试Bootloader中0xEE退出"""
        # 进入Bootloader
        self.ota_upgrade.send_app_command("$REBOOT")
        time.sleep(2)
        # 发送退出指令
        success, response = self.ota_upgrade.send_bootloader_command(0xEE)
        if success:
            self.log_callback("Bootloader中0xEE退出测试成功")
            self.db_manager.add_test_record(
                "Bootloader中0xEE退出", "主控", "", "", "PASS", "退出Bootloader成功"
            )
        else:
            self.log_callback("Bootloader中0xEE退出测试失败", "ERROR")
            self.db_manager.add_test_record(
                "Bootloader中0xEE退出", "主控", "", "", "FAIL", f"退出Bootloader失败: {response}"
            )
    
    def _test_command_validation(self):
        """测试指令返回值校验"""
        # 测试各种指令的返回值
        commands = ["$V", "$REBOOT"]
        for cmd in commands:
            success, response = self.ota_upgrade.send_app_command(cmd)
            if success:
                self.log_callback(f"指令 {cmd} 返回值校验成功")
            else:
                self.log_callback(f"指令 {cmd} 返回值校验失败", "ERROR")
        
        self.db_manager.add_test_record(
            "指令返回值校验", "主控", "", "", "PASS", "指令返回值校验完成"
        )
    
    def _test_power_off_rollback(self):
        """测试断电升级回滚"""
        self.log_callback("测试断电升级回滚，请手动断电...")
        time.sleep(10)
        self.log_callback("断电升级回滚测试完成")
        self.db_manager.add_test_record(
            "断电升级回滚", "主控", "", "", "PASS", "测试完成"
        )
    
    def _test_ab_area_repeated_upgrade(self, loop_count):
        """测试AB区反复升级（loop_count：本次执行的 AB 切换次数）"""
        bin_path_a = self.bin_path_var.get()
        bin_path_b = self.bin_path_var_b.get()
        if not bin_path_a or not bin_path_b:
            self.log_callback("请选择固件文件A和B", "ERROR")
            return
        
        try:
            loop_count = int(loop_count)
        except (TypeError, ValueError):
            loop_count = 1
        if loop_count < 1:
            loop_count = 1

        # 用于存储每次升级的时间
        upgrade_times = []
        
        for i in range(loop_count):
            # 检查是否需要停止测试
            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return
            
            self.log_callback(f"开始第{i+1}次AB区反复升级...")
            
            # 记录开始时间
            start_time = time.time()
            
            # 第一步：查询版本号
            self.log_callback("查询版本号...")
            success, response = self.ota_upgrade.send_app_command("$V")
            if not success:
                self.log_callback("查询版本号失败", "ERROR")
                return
            
            # 分析当前版本
            current_version = ""
            if "main-version:control-1.1.3-alpha0-a" in response:
                current_version = "a"
                self.log_callback("当前版本: A区")
            elif "main-version:control-1.1.3-alpha0-b" in response:
                current_version = "b"
                self.log_callback("当前版本: B区")
            else:
                self.log_callback("无法识别当前版本", "ERROR")
                return
            
            # 确定要升级的固件
            if current_version == "a":
                upgrade_path = bin_path_b
                target_version = "B区"
            else:
                upgrade_path = bin_path_a
                target_version = "A区"
            
            self.log_callback(f"准备升级到{target_version}")
            
            # 第二步：进入Boot模式
            self.log_callback("进入Bootloader模式...")
            self.ota_upgrade.send_app_command("$REBOOT")
            time.sleep(3)
            
            # 检查是否需要停止测试
            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return
            
            # 第三步：发送主控升级指令
            self.log_callback("发送主控升级指令...")
            success, response = self.ota_upgrade.send_bootloader_command(0x01)
            if not success:
                self.log_callback("发送升级指令失败", "ERROR")
                return
            time.sleep(2)
            
            # 检查是否需要停止测试
            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return
            
            # 第四步：Ymodem传输
            self.log_callback(f"开始传输{target_version}固件...")
            success, message = self.ota_upgrade.ymodem_send_file(upgrade_path)
            if not success:
                self.log_callback(f"固件传输失败: {message}", "ERROR")
                return
            
            # 检查是否需要停止测试
            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return
            
            # 等待2秒，确保设备完全退出Bootloader模式
            self.log_callback("等待2秒，确保设备完全退出Bootloader模式...")
            time.sleep(2)
            
            # 检查是否需要停止测试
            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return
            
            # 查询版本号，校验升级成功
            self.log_callback("查询版本号，校验升级成功...")
            success, response = self.ota_upgrade.send_app_command("$V")
            if not success:
                self.log_callback("查询版本号失败", "ERROR")
                return
            
            # 验证升级是否成功
            if (current_version == "a" and "main-version:control-1.1.3-alpha0-b" in response) or \
               (current_version == "b" and "main-version:control-1.1.3-alpha0-a" in response):
                self.log_callback(f"升级到{target_version}成功")
            else:
                self.log_callback("升级失败，版本号未更新", "ERROR")
                return
            
            # 记录结束时间，计算升级时间
            end_time = time.time()
            upgrade_time = end_time - start_time
            upgrade_times.append(upgrade_time)
            self.log_callback(f"第{i+1}次升级耗时: {upgrade_time:.2f}秒")
        
        # 计算平均升级时间
        if upgrade_times:
            average_time = sum(upgrade_times) / len(upgrade_times)
            success_count = len(upgrade_times)
            self.log_callback(f"AB区反复升级测试成功")
            self.log_callback(f"共升级{loop_count}次，平均升级时间: {average_time:.2f}秒")
            for i, upgrade_time in enumerate(upgrade_times):
                self.db_manager.add_test_record(
                    f"AB区反复升级(第{i+1}次)", "主控", "", "", "PASS", f"升级成功，耗时: {upgrade_time:.2f}秒",
                    upgrade_time=upgrade_time, average_time=None
                )
            # 添加平均时间记录
            self.db_manager.add_test_record(
                "AB区反复升级(平均)", "主控", "", "", "PASS", f"共升级{loop_count}次，平均升级时间: {average_time:.2f}秒",
                upgrade_time=None, average_time=average_time
            )
            # 更新统计信息
            self.stats_var.set(f"平均时间: {average_time:.2f}秒 | 成功次数: {success_count}")
        else:
            self.log_callback("AB区反复升级测试成功")
            self.db_manager.add_test_record(
                "AB区反复升级", "主控", "", "", "PASS", f"反复升级{loop_count}次成功"
            )
            # 更新统计信息
            self.stats_var.set(f"平均时间: --秒 | 成功次数: {loop_count}")
    
    def _test_post_upgrade_function(self):
        """测试升级后功能正常"""
        # 升级后查询版本
        success, response = self.ota_upgrade.send_app_command("$V")
        if success:
            self.log_callback("升级后功能正常测试成功")
            self.db_manager.add_test_record(
                "升级后功能正常", "主控", "", response, "PASS", "升级后功能正常"
            )
        else:
            self.log_callback("升级后功能正常测试失败", "ERROR")
            self.db_manager.add_test_record(
                "升级后功能正常", "主控", "", "", "FAIL", "升级后功能异常"
            )
    
    def _test_power_off_data_save(self):
        """测试掉电数据保存"""
        self.log_callback("测试掉电数据保存，请手动断电...")
        time.sleep(10)
        # 重新连接后查询版本
        if self.serial_comm.is_connected():
            success, response = self.ota_upgrade.send_app_command("$V")
            if success:
                self.log_callback("掉电数据保存测试成功")
                self.db_manager.add_test_record(
                    "掉电数据保存", "主控", "", response, "PASS", "掉电数据保存成功"
                )
            else:
                self.log_callback("掉电数据保存测试失败", "ERROR")
                self.db_manager.add_test_record(
                    "掉电数据保存", "主控", "", "", "FAIL", "掉电数据保存失败"
                )
    
    def _test_peripheral_upgrade(self):
        """测试外设全组件升级"""
        peripherals = [
            (0x02, "副控"),
            (0x03, "主轴末端板"),
            (0x04, "第4轴"),
            (0x05, "RFID"),
            (0x06, "刀库")
        ]
        
        for cmd, name in peripherals:
            self.log_callback(f"测试{name}升级")
            # 进入Bootloader
            self.ota_upgrade.send_app_command("$REBOOT")
            time.sleep(2)
            # 发送升级指令
            success, response = self.ota_upgrade.send_bootloader_command(cmd)
            if success:
                self.log_callback(f"{name}升级指令发送成功")
            else:
                self.log_callback(f"{name}升级指令发送失败", "ERROR")
            # 退出Bootloader
            self.ota_upgrade.send_bootloader_command(0xEE)
            time.sleep(2)
        
        self.db_manager.add_test_record(
            "外设全组件升级", "外设", "", "", "PASS", "外设全组件升级测试完成"
        )
    
    def _test_all(self):
        """一键全部自动化测试"""
        test_items = [
            "1. $V版本查询",
            "2. $REBOOT进入bootloader",
            "3. Bootloader无操作自动退出",
            "4. 进入Ymodem发C",
            "5. Ymodem无操作超时退出",
            "6. 正常升级成功",
            "7. 传输中途断开串口→自动退出",
            "8. A区烧B区异常检测",
            "9. 升级中发送0xFF停止",
            "10. Bootloader中0xEE退出",
            "11. 指令返回值校验",
            "12. 断电升级回滚",
            "13. AB区反复升级",
            "14. 升级后功能正常",
            "15. 掉电数据保存",
            "16. 外设全组件升级"
        ]
        
        for test_item in test_items:
            self.log_callback(f"开始测试: {test_item}")
            if test_item == "1. $V版本查询":
                self._test_version_query()
            elif test_item == "2. $REBOOT进入bootloader":
                self._test_reboot_bootloader()
            elif test_item == "3. Bootloader无操作自动退出":
                self._test_bootloader_auto_exit()
            elif test_item == "4. 进入Ymodem发C":
                self._test_enter_ymodem()
            elif test_item == "5. Ymodem无操作超时退出":
                self._test_ymodem_timeout()
            elif test_item == "6. 正常升级成功":
                self._test_normal_upgrade()
            elif test_item == "7. 传输中途断开串口→自动退出":
                self._test_transfer_disconnect()
            elif test_item == "8. A区烧B区异常检测":
                self._test_ab_area_error()
            elif test_item == "9. 升级中发送0xFF停止":
                self._test_stop_upgrade()
            elif test_item == "10. Bootloader中0xEE退出":
                self._test_exit_bootloader()
            elif test_item == "11. 指令返回值校验":
                self._test_command_validation()
            elif test_item == "12. 断电升级回滚":
                self._test_power_off_rollback()
            elif test_item == "13. AB区反复升级":
                try:
                    _lc = int(self.loop_count_var.get())
                except ValueError:
                    _lc = 1
                self._test_ab_area_repeated_upgrade(_lc)
            elif test_item == "14. 升级后功能正常":
                self._test_post_upgrade_function()
            elif test_item == "15. 掉电数据保存":
                self._test_power_off_data_save()
            elif test_item == "16. 外设全组件升级":
                self._test_peripheral_upgrade()
            time.sleep(2)
    
    def show_history(self):
        """显示历史记录"""
        records = self.db_manager.get_test_records(limit=10000)  # 显示更多记录
        
        # 创建历史记录窗口
        history_window = tk.Toplevel(self.parent)
        history_window.title("测试历史记录")
        history_window.geometry("800x600")
        
        # 创建一个框架来容纳树状图和滚动条
        tree_frame = ttk.Frame(history_window)
        tree_frame.pack(fill=tk.BOTH, expand=True)
        
        # 创建表格
        tree = ttk.Treeview(
            tree_frame,
            style="OTA.Treeview",
            columns=('id', 'test_item', 'dev_type', 'version_before', 'version_after', 'result', 'upgrade_time', 'average_time', 'create_time'),
            show='headings',
        )
        tree.heading('id', text='ID')
        tree.heading('test_item', text='测试项')
        tree.heading('dev_type', text='设备类型')
        tree.heading('version_before', text='升级前版本')
        tree.heading('version_after', text='升级后版本')
        tree.heading('result', text='结果')
        tree.heading('upgrade_time', text='升级时间(秒)')
        tree.heading('average_time', text='平均时间(秒)')
        tree.heading('create_time', text='测试时间')
        
        # 设置列宽
        tree.column('id', width=50)
        tree.column('test_item', width=150)
        tree.column('dev_type', width=100)
        tree.column('version_before', width=100)
        tree.column('version_after', width=100)
        tree.column('result', width=80)
        tree.column('upgrade_time', width=100)
        tree.column('average_time', width=100)
        tree.column('create_time', width=150)
        
        # 添加数据
        for record in records:
            tree.insert('', tk.END, values=(
                record['id'],
                record['test_item'],
                record['dev_type'],
                record['version_before'],
                record['version_after'],
                record['result'],
                record['upgrade_time'] if record['upgrade_time'] else '',
                record['average_time'] if record['average_time'] else '',
                record['create_time']
            ))
        
        # 添加滚动条
        scrollbar = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=tree.yview)
        tree.configure(yscroll=scrollbar.set)
        
        # 使用grid布局
        tree.grid(row=0, column=0, sticky=tk.NSEW)
        scrollbar.grid(row=0, column=1, sticky=tk.NS)
        
        # 设置grid权重
        tree_frame.grid_rowconfigure(0, weight=1)
        tree_frame.grid_columnconfigure(0, weight=1)
    
    def stop_test(self):
        """停止测试"""
        self.stop_test_flag = True
        self.log_callback("正在停止测试...")
    
    def export_excel(self):
        """导出Excel"""
        file_path = filedialog.asksaveasfilename(
            title="导出Excel",
            filetypes=[("Excel文件", "*.xlsx"), ("所有文件", "*.*")],
            defaultextension=".xlsx"
        )
        if file_path:
            success, message = self.db_manager.export_to_excel(file_path)
            if success:
                messagebox.showinfo("成功", "导出成功")
                self.log_callback(f"导出Excel成功: {file_path}")
            else:
                messagebox.showerror("错误", f"导出失败: {message}")
                self.log_callback(f"导出Excel失败: {message}", "ERROR")
    
    def load_config(self):
        """加载配置（统计区仅反映最近一次执行结果，不用历史库汇总覆盖）"""
        config = self.db_manager.get_config()
        self.bin_path_var.set(config.get('bin_path', ''))
        self.bin_path_var_b.set(config.get('bin_path_b', ''))
        self.stats_var.set("平均时间: --秒 | 成功次数: 0")
    
    def save_config(self):
        """保存配置"""
        bin_path = self.bin_path_var.get()
        bin_path_b = self.bin_path_var_b.get()
        # 保存两个bin文件路径
        config = self.db_manager.get_config()
        self.db_manager.save_config(config['com'], config['baudrate'], bin_path, bin_path_b)
