import sys
import os

# 添加项目根目录到Python导入路径
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from core.gui_diagnostic_log import install_exception_logging

install_exception_logging()

from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow
from ui.qt_style import apply_app_style
from core.auto_update import check_and_prompt_update
from config.config import GITLAB_PROJECT_ID, GITLAB_TOKEN

if __name__ == "__main__":
    app = QApplication(sys.argv)
    apply_app_style(app)

    window = MainWindow()

    if GITLAB_PROJECT_ID:
        check_and_prompt_update(window, GITLAB_PROJECT_ID, GITLAB_TOKEN)

    window.show()
    sys.exit(app.exec())
