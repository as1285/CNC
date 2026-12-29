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

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from core.gui_diagnostic_log import install_exception_logging, record_process_exit


def _show_splash(app: QApplication) -> QLabel:
    """先给出启动提示，再加载主窗口代码，避免双击后长时间没有反应。"""
    splash = QLabel("CNC4 测试工具正在启动…")
    splash.setWindowFlags(Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint)
    splash.setAlignment(Qt.AlignmentFlag.AlignCenter)
    splash.setFixedSize(320, 90)
    splash.show()
    app.processEvents()
    return splash


def _preload_grpc_for_wifi(window) -> None:
    """上次用小屏连接时，在主窗口出现前加载 grpc。

    放到窗口出现后再加载，Windows 上会和界面抢资源，表现为刚打开就卡住。
    """
    if not window._connection_mode_is_wifi():
        return
    try:
        import core.grpc_screen_bridge  # noqa: F401
    except Exception as exc:
        window.log(f"预加载 gRPC 失败: {exc}", "WARNING")


def main() -> int:
    """Start the CNC4 test tool."""
    install_exception_logging()

    app = QApplication(sys.argv)
    splash = _show_splash(app)
    from ui.main_window import MainWindow
    from ui.qt_style import apply_app_style

    apply_app_style(app)

    window = MainWindow()
    _preload_grpc_for_wifi(window)
    window.show()
    splash.close()
    code = app.exec()
    record_process_exit(code)
    return code


if __name__ == "__main__":
    sys.exit(main())
