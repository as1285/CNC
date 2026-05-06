import sys
import os

# 添加项目根目录到Python导入路径
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from core.gui_diagnostic_log import install_exception_logging

install_exception_logging()

from ui.tkinter_main import MainWindow
from core.auto_update import check_and_prompt_update
from config.config import GITLAB_PROJECT_ID, GITLAB_TOKEN
import tkinter as tk

if __name__ == "__main__":
    root = tk.Tk()
    app = MainWindow(root)
    
    # 启动后检查更新
    if GITLAB_PROJECT_ID:
        check_and_prompt_update(root, GITLAB_PROJECT_ID, GITLAB_TOKEN)
    
    root.mainloop()
