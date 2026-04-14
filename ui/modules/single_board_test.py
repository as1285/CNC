import tkinter as tk
from tkinter import ttk
import tkinter.scrolledtext as scrolledtext

from ui.ui_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE


class SingleBoardTestModule:
    def __init__(self, parent, notebook, send_command, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.log = log
        self.sb_notebook = None
        self.result_text = None

    def create_tab(self):
        """创建单板测试标签页"""
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="单板测试")

        # 创建左右布局
        content_frame = ttk.Frame(tab)
        content_frame.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=PAD_PAGE[1])

        # 左侧：测试配置
        left_frame = ttk.Frame(content_frame)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5)

        # 创建单板测试的笔记本
        self.sb_notebook = ttk.Notebook(left_frame)
        self.sb_notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # 右侧：测试结果
        right_frame = ttk.LabelFrame(content_frame, text="测试结果", width=400)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5)

        self.result_text = scrolledtext.ScrolledText(right_frame, height=30, font=FONT_MONO)
        self.result_text.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        # 刀库测试（当前实现功能）
        self.create_tool_changer_tab()

        # 预留功能1
        self.create_reserve_tab1()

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

    def create_reserve_tab1(self):
        """创建预留功能1标签页"""
        reserve_tab = ttk.Frame(self.sb_notebook)
        self.sb_notebook.add(reserve_tab, text="预留功能1")

        info_frame = ttk.LabelFrame(reserve_tab, text="预留功能1")
        info_frame.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)

        ttk.Label(info_frame, text="该功能暂未实现").pack(padx=5, pady=20)
        ttk.Button(info_frame, text="预留按钮1", state=tk.DISABLED).pack(padx=5, pady=5)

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

    def change_tool(self):
        """换刀功能"""
        tool_number = self.tool_number_var.get()
        try:
            tool_num = int(tool_number)
            if 1 <= tool_num <= 20:
                command = f"M6 T{tool_num}"
                self.send_command(command)
                self.log(f"发送换刀命令: {command}")
            else:
                self.log("刀号必须在1-20之间")
        except ValueError:
            self.log("请输入有效的刀号")
