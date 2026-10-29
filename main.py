"""CNC4 测试工具入口：建 Qt 应用、装诊断、弹出主窗口，退出时记进程结束码。

启动顺序：
1. 滤掉 DirectWrite 打不开点阵字体 ``MS Sans Serif`` 的那行警告
2. ``install_exception_logging``：未捕获异常写入诊断库 / native 日志
3. ``QApplication`` + ``apply_app_style``（明暗主题）
4. 创建 ``ui.main_window.MainWindow``
5. ``app.exec()`` 后 ``record_process_exit``

日常开发：``py -3 main.py``。业务 UI 与通信都在 MainWindow 及 ui/modules，
本文件不组页、不发串口。
"""
import os
import sys


def _silence_legacy_bitmap_font_warning() -> None:
    """滤掉 DirectWrite 无法打开 Windows 点阵字体 MS Sans Serif 的启动警告。"""
    rule = "qt.qpa.fonts=false"
    raw = os.environ.get("QT_LOGGING_RULES", "")
    parts = [part.strip() for part in raw.replace("\n", ";").split(";") if part.strip()]
    if any(part.split("=", 1)[0].strip() == "qt.qpa.fonts" for part in parts):
        return
    parts.append(rule)
    os.environ["QT_LOGGING_RULES"] = ";".join(parts)


_silence_legacy_bitmap_font_warning()

from PySide6.QtWidgets import QApplication

from core.gui_diagnostic_log import install_exception_logging, record_process_exit
from ui.main_window import MainWindow
from ui.qt_style import apply_app_style


def main() -> int:
    """Start the CNC4 test tool."""
    install_exception_logging()

    app = QApplication(sys.argv)
    apply_app_style(app)

    window = MainWindow()
    window.show()
    code = app.exec()
    record_process_exit(code)
    return code


if __name__ == "__main__":
    sys.exit(main())
