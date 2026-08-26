"""CNC4 测试工具入口：建 Qt 应用、装诊断、弹出主窗口，退出时记进程结束码。

启动顺序：
1. ``install_exception_logging``：未捕获异常写入诊断库 / native 日志
2. ``QApplication`` + ``apply_app_style``（明暗主题）
3. 创建 ``ui.main_window.MainWindow``
4. 若 ``config.config.GITLAB_PROJECT_ID`` 有值，提示 GitLab 更新
5. ``app.exec()`` 后 ``record_process_exit``

日常开发：``py -3 main.py``。业务 UI 与通信都在 MainWindow 及 ui/modules，
本文件不组页、不发串口。
"""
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
