import sys
import os

# 添加项目根目录到Python导入路径
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from ui.tkinter_main import MainWindow
from core.auto_update import check_and_prompt_update
from config.config import GITLAB_PROJECT_ID, GITLAB_TOKEN, UPDATE_MODE, UPDATE_SERVER_URL
import tkinter as tk

if __name__ == "__main__":
    root = tk.Tk()
    app = MainWindow(root)
    
    # 启动后检查更新（仅在内网模式下且配置了服务器地址时）
    if UPDATE_MODE == "local" and UPDATE_SERVER_URL:
        check_and_prompt_update(root)
    elif UPDATE_MODE == "gitlab" and GITLAB_PROJECT_ID:
        check_and_prompt_update(root, GITLAB_PROJECT_ID, GITLAB_TOKEN)
    
    root.mainloop()
