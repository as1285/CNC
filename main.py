"""程序入口：创建 QApplication、安装异常诊断、启动主窗口与可选 GitLab 更新检查。"""
import sys

from PySide6.QtWidgets import QApplication

from config.config import GITLAB_PROJECT_ID, GITLAB_TOKEN
from core.auto_update import check_and_prompt_update
from core.gui_diagnostic_log import install_exception_logging, record_process_exit
from ui.main_window import MainWindow
from ui.qt_style import apply_app_style


def main() -> int:
    """Start the CNC4 test tool."""
    install_exception_logging()

    app = QApplication(sys.argv)
    apply_app_style(app)

    window = MainWindow()
    if GITLAB_PROJECT_ID:
        check_and_prompt_update(window, GITLAB_PROJECT_ID, GITLAB_TOKEN)

    window.show()
    code = app.exec()
    record_process_exit(code)
    return code


if __name__ == "__main__":
    sys.exit(main())
