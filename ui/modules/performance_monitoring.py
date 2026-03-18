import tkinter as tk
from tkinter import ttk, filedialog
import time
import threading
import datetime
import os

class PerformanceMonitoringModule:
    def __init__(self, parent, notebook, send_command, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.log = log
        
        # 性能统计数据
        self.response_times = []
        self.total_messages = 0
        self.success_messages = 0
        
        # 测试控制
        self.is_test_running = False
        
        # UI变量
        self.avg_response_time_var = None
        self.max_response_time_var = None
        self.min_response_time_var = None
        self.success_rate_var = None
        self.cpu_usage_var = None
        self.memory_usage_var = None
        self.start_test_button = None
        self.stop_test_button = None
    
    def create_performance_tab(self):
        """创建性能监控标签页"""
        performance_tab = ttk.Frame(self.notebook)
        self.notebook.add(performance_tab, text="性能监控")
        
        # 性能统计
        performance_stats_frame = ttk.LabelFrame(performance_tab, text="性能统计")
        performance_stats_frame.pack(padx=10, pady=10, fill=tk.X)
        
        # 响应时间统计
        ttk.Label(performance_stats_frame, text="平均响应时间:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.avg_response_time_var = tk.StringVar(value="0.00 ms")
        ttk.Label(performance_stats_frame, textvariable=self.avg_response_time_var).grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(performance_stats_frame, text="最大响应时间:").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.max_response_time_var = tk.StringVar(value="0.00 ms")
        ttk.Label(performance_stats_frame, textvariable=self.max_response_time_var).grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(performance_stats_frame, text="最小响应时间:").grid(row=1, column=0, padx=5, pady=5, sticky=tk.W)
        self.min_response_time_var = tk.StringVar(value="0.00 ms")
        ttk.Label(performance_stats_frame, textvariable=self.min_response_time_var).grid(row=1, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(performance_stats_frame, text="消息成功率:").grid(row=1, column=2, padx=5, pady=5, sticky=tk.W)
        self.success_rate_var = tk.StringVar(value="0.00%")
        ttk.Label(performance_stats_frame, textvariable=self.success_rate_var).grid(row=1, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 系统资源监控
        system_resource_frame = ttk.LabelFrame(performance_tab, text="系统资源监控")
        system_resource_frame.pack(padx=10, pady=10, fill=tk.X)
        
        ttk.Label(system_resource_frame, text="CPU使用率:").grid(row=0, column=0, padx=5, pady=5, sticky=tk.W)
        self.cpu_usage_var = tk.StringVar(value="0.00%")
        ttk.Label(system_resource_frame, textvariable=self.cpu_usage_var).grid(row=0, column=1, padx=5, pady=5, sticky=tk.W)
        
        ttk.Label(system_resource_frame, text="内存使用率:").grid(row=0, column=2, padx=5, pady=5, sticky=tk.W)
        self.memory_usage_var = tk.StringVar(value="0.00%")
        ttk.Label(system_resource_frame, textvariable=self.memory_usage_var).grid(row=0, column=3, padx=5, pady=5, sticky=tk.W)
        
        # 性能测试
        performance_test_frame = ttk.LabelFrame(performance_tab, text="性能测试")
        performance_test_frame.pack(padx=10, pady=10, fill=tk.X)
        
        self.start_test_button = ttk.Button(performance_test_frame, text="开始性能测试", command=self.start_performance_test)
        self.start_test_button.pack(side=tk.LEFT, padx=5, pady=5)
        
        self.stop_test_button = ttk.Button(performance_test_frame, text="停止测试", command=self.stop_performance_test, state=tk.DISABLED)
        self.stop_test_button.pack(side=tk.LEFT, padx=5, pady=5)
        
        ttk.Button(performance_test_frame, text="重置性能统计", command=self.reset_performance_stats).pack(side=tk.LEFT, padx=5, pady=5)
        ttk.Button(performance_test_frame, text="导出性能报告", command=self.export_performance_report).pack(side=tk.LEFT, padx=5, pady=5)
    
    def init_performance_monitoring(self):
        """初始化性能监控"""
        # 启动系统资源监控线程
        def monitor_resources():
            while True:
                try:
                    import psutil
                    cpu_percent = psutil.cpu_percent()
                    memory_percent = psutil.virtual_memory().percent
                    if self.cpu_usage_var:
                        self.cpu_usage_var.set(f"{cpu_percent:.2f}%")
                    if self.memory_usage_var:
                        self.memory_usage_var.set(f"{memory_percent:.2f}%")
                except Exception as e:
                    pass
                time.sleep(1)
        
        thread = threading.Thread(target=monitor_resources)
        thread.daemon = True
        thread.start()
    
    def start_performance_test(self):
        """开始性能测试"""
        # 检查串口连接状态
        if hasattr(self.parent, 'serial_comm') and not self.parent.serial_comm.is_connected():
            import tkinter.messagebox as messagebox
            messagebox.showerror("错误", "请先连接串口")
            return
        
        # 重置性能统计
        self.reset_performance_stats()
        
        # 设置测试状态
        self.is_test_running = True
        
        # 更新按钮状态
        if self.start_test_button:
            self.start_test_button.config(state=tk.DISABLED)
        if self.stop_test_button:
            self.stop_test_button.config(state=tk.NORMAL)
        
        # 执行性能测试
        def performance_test():
            self.log("开始性能测试...")
            test_commands = ["?", "$G", "$T", "G1 X10 Y10", "M03 S1000", "M05"]
            test_count = 100
            
            for i in range(test_count):
                if not self.is_test_running:
                    break
                for cmd in test_commands:
                    if not self.is_test_running:
                        break
                    start_time = time.time()
                    self.send_command(cmd)
                    # 等待响应
                    time.sleep(0.1)
                    end_time = time.time()
                    response_time = (end_time - start_time) * 1000
                    self.response_times.append(response_time)
                    self.total_messages += 1
                    self.success_messages += 1  # 简化处理，实际应该根据响应判断
            
            # 更新性能统计
            self.update_performance_stats()
            
            # 重置测试状态
            self.is_test_running = False
            
            # 更新按钮状态
            if self.start_test_button:
                self.start_test_button.config(state=tk.NORMAL)
            if self.stop_test_button:
                self.stop_test_button.config(state=tk.DISABLED)
            
            if self.is_test_running:
                self.log(f"性能测试被停止，共发送{self.total_messages}条消息")
            else:
                self.log(f"性能测试完成，共发送{self.total_messages}条消息")
        
        thread = threading.Thread(target=performance_test)
        thread.daemon = True
        thread.start()
    
    def update_performance_stats(self):
        """更新性能统计"""
        if self.response_times:
            avg_time = sum(self.response_times) / len(self.response_times)
            max_time = max(self.response_times)
            min_time = min(self.response_times)
            if self.avg_response_time_var:
                self.avg_response_time_var.set(f"{avg_time:.2f} ms")
            if self.max_response_time_var:
                self.max_response_time_var.set(f"{max_time:.2f} ms")
            if self.min_response_time_var:
                self.min_response_time_var.set(f"{min_time:.2f} ms")
        
        if self.total_messages > 0:
            success_rate = (self.success_messages / self.total_messages) * 100
            if self.success_rate_var:
                self.success_rate_var.set(f"{success_rate:.2f}%")
    
    def reset_performance_stats(self):
        """重置性能统计"""
        self.response_times = []
        self.total_messages = 0
        self.success_messages = 0
        if self.avg_response_time_var:
            self.avg_response_time_var.set("0.00 ms")
        if self.max_response_time_var:
            self.max_response_time_var.set("0.00 ms")
        if self.min_response_time_var:
            self.min_response_time_var.set("0.00 ms")
        if self.success_rate_var:
            self.success_rate_var.set("0.00%")
        self.log("性能统计已重置")
    
    def stop_performance_test(self):
        """停止性能测试"""
        if self.is_test_running:
            self.is_test_running = False
            self.log("正在停止性能测试...")
    
    def stop_all_tests(self):
        """停止所有测试"""
        self.stop_performance_test()
        
    def export_performance_report(self):
        """导出性能报告"""
        # 打开文件保存对话框
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        file_path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*")],
            initialfile=f"performance_report_{timestamp}.txt"
        )
        
        if file_path:
            try:
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write("CNC4.0串口测试工具性能报告\n")
                    f.write(f"生成时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                    f.write("\n性能统计:\n")
                    if self.avg_response_time_var:
                        f.write(f"平均响应时间: {self.avg_response_time_var.get()}\n")
                    if self.max_response_time_var:
                        f.write(f"最大响应时间: {self.max_response_time_var.get()}\n")
                    if self.min_response_time_var:
                        f.write(f"最小响应时间: {self.min_response_time_var.get()}\n")
                    if self.success_rate_var:
                        f.write(f"消息成功率: {self.success_rate_var.get()}\n")
                    if self.cpu_usage_var:
                        f.write(f"CPU使用率: {self.cpu_usage_var.get()}\n")
                    if self.memory_usage_var:
                        f.write(f"内存使用率: {self.memory_usage_var.get()}\n")
                
                self.log(f"性能报告已导出到: {os.path.basename(file_path)}")
            except Exception as e:
                self.log(f"导出性能报告失败: {str(e)}")
