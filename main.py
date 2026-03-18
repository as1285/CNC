import sys
import os

# 添加项目根目录到Python导入路径
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from ui.tkinter_main import MainWindow
import tkinter as tk

if __name__ == "__main__":
    root = tk.Tk()
    app = MainWindow(root)
    root.mainloop()
