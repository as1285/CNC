"""tkinter_main.py -> main_window.py (PySide6) — v2 conservative converter."""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "ui" / "tkinter_main.py"
DST = ROOT / "ui" / "main_window.py"

HEADER = r'''"""CNC4.0 串口测试工具主窗口（PySide6）。"""
from __future__ import annotations

import csv
import json
import os
import queue
import re
import sys
import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QFont, QIcon, QKeySequence, QShortcut, QTextCharFormat, QTextCursor, QColor
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from ui.qt_widget_shims import (
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QtBooleanVar,
    QtDoubleVar,
    QtStringVar,
)

from utils.crc_utils import calculate_crc
from utils.grbl_errors import (
    enrich_grbl_error_lines,
    get_grbl_error_explanation,
    response_hex_contains_grbl_error,
)

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.serial_communication import SerialCommunication
from core.single_board_protocol import (
    build_spindle_end_example_feedback,
    build_sub_controller_example_frame,
    default_poll_send_frame,
)
from core.cnc4_protocol import (
    main_ctrl_message_id_brief,
    main_ctrl_frame_error_string_for_test_result,
    format_cnc4_status_full,
    format_hex_payload_as_section34,
)
from core.cnc4_alarm_status import (
    detect_device_safety_halt,
    detect_device_safety_halt_from_log_message,
    detect_device_safety_halt_in_bytes,
    explain_cnc4_alarm_status_payload,
)
from core.tool_data_format import format_tool_data_response
from core.ota_upgrade import serial_data_is_ota_active_report
from core.gui_diagnostic_log import attach_ui_watchdog
from config.config import COMMON_COMMANDS, DEFAULT_BAUDRATE, MESSAGE_TYPE_QUEUE, MESSAGE_TYPE_REALTIME
from config.config_manager import ConfigManager
from ui.modules.machine_info import MachineInfoModule, build_get_machine_info_frame
from ui.modules.machine_params import MachineParamsModule
from ui.modules.peripheral_test import PeripheralTestModule
from ui.modules.realtime_cmd_test import RealtimeCmdTestModule
from ui.qt_style import (
    FONT_HEADING,
    FONT_MONO,
    FONT_MONO_HEADING,
    FONT_MONO_SMALL,
    FONT_STATUS,
    FONT_UI,
    FONT_UI_SMALL,
    PAD_PAGE,
    PAD_SECTION,
    apply_app_style,
    make_scroll_page,
    make_scroll_text,
    mono_font,
    scroll_text_to_end,
    test_result_timestamp_line,
    ui_font,
)

_LOG_LEVEL_COLORS = {
    "INFO": "#000000",
    "ERROR": "#ff0000",
    "WARNING": "#ff8c00",
    "DEBUG": "#0066cc",
    "GCODE": "#008000",
    "MONITOR": "#006064",
}


def _widget_alive(w) -> bool:
    try:
        return w is not None
    except RuntimeError:
        return False


'''

CLASS_PREFIX = '''
class MainWindow(QMainWindow):
    """PySide6 主窗口。"""

    def run_on_ui(self, func, *args, **kwargs):
        if threading.current_thread() is threading.main_thread():
            try:
                return func(*args, **kwargs) if not kwargs else func(*args, **kwargs)
            except RuntimeError:
                return None
        def apply():
            try:
                func(*args, **kwargs) if kwargs else (func(*args) if args else func())
            except RuntimeError:
                pass
        QTimer.singleShot(0, apply)

    def schedule_ui(self, ms, func, *args, **kwargs):
        timer = QTimer(self)
        timer.setSingleShot(True)
        tid = id(timer)
        self._ui_timers = getattr(self, "_ui_timers", {})
        self._ui_timers[tid] = timer
        def wrapped():
            self._ui_timers.pop(tid, None)
            try:
                func(*args, **kwargs) if kwargs else (func(*args) if args else func())
            except RuntimeError:
                pass
        timer.timeout.connect(wrapped)
        timer.start(int(ms))
        return tid

    def cancel_scheduled_ui(self, timer_id) -> None:
        t = getattr(self, "_ui_timers", {}).pop(timer_id, None)
        if t:
            t.stop()
            t.deleteLater()

    def _run_on_ui_thread(self, func, *args, **kwargs):
        return self.run_on_ui(func, *args, **kwargs)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.on_close()
        event.accept()

'''


def extract_helpers(src: str) -> str:
    m = re.search(r"^def _unlock_frame_bytes", src, re.M)
    end = re.search(r"^class MainWindow:", src, re.M)
    return src[m.start() : end.start()].strip() + "\n\n"


def convert_body(src: str) -> str:
    m = re.search(r"^class MainWindow:\s*\n(.*)", src, re.M | re.S)
    if not m:
        raise SystemExit("MainWindow class not found")
    body = m.group(1)

    body = re.sub(r"def __init__\(self, root\):\s*\n\s*self\.root = root\s*\n", "def __init__(self):\n        super().__init__()\n", body, count=1)
    body = re.sub(r"\bself\.root\b", "self", body)
    body = re.sub(r"(?<![.\w])root\b(?!\w)", "self", body)

    # scheduling
    body = body.replace("self.after_cancel(", "self.cancel_scheduled_ui(")
    body = re.sub(r"self\.after\(0,\s*", "self.run_on_ui(", body)
    body = re.sub(r"self\.after\((\d+),\s*", r"self.schedule_ui(\1, ", body)

    # dialogs
    body = body.replace("messagebox.", "QMessageBox.")
    body = body.replace("filedialog.", "QFileDialog.")

    # vars
    body = body.replace("tk.StringVar", "QtStringVar")
    body = body.replace("tk.BooleanVar", "QtBooleanVar")
    body = body.replace("tk.DoubleVar", "QtDoubleVar")
    body = body.replace("tk.IntVar", "QtStringVar")

    # widgets (order matters — long names first)
    body = body.replace("ttk.PanedWindow", "QSplitter")
    body = body.replace("ttk.Panedwindow", "QSplitter")
    body = body.replace("ttk.LabelFrame", "QGroupBox")
    body = body.replace("ttk.Checkbutton", "QCheckBox")
    body = body.replace("ttk.Radiobutton", "QRadioButton")
    body = body.replace("ttk.Combobox", "QComboBox")
    body = body.replace("ttk.Progressbar", "QProgressBar")
    body = body.replace("ttk.Scrollbar", "QScrollBar")
    body = body.replace("ttk.Treeview", "QTreeWidget")
    body = body.replace("ttk.Button", "QPushButton")
    body = body.replace("ttk.Entry", "QLineEdit")
    body = body.replace("ttk.Label", "QLabel")
    body = body.replace("ttk.Frame", "QWidget")
    body = body.replace("ttk.Notebook", "QTabWidget")
    body = body.replace("tk.Menu", "QMenu")
    body = body.replace("tk.Label", "QLabel")
    body = body.replace("tk.Text", "QPlainTextEdit")
    body = body.replace("tk.Canvas", "QScrollArea")
    body = body.replace("tk.Spinbox", "QSpinBox")

    # notebook API
    body = re.sub(r"self\.notebook\.add\((\w+),\s*text=\"([^\"]+)\"\)", r'self.notebook.add(\1, text="\2")', body)
    body = re.sub(r"sub_notebook\.add\((\w+),\s*text=\"([^\"]+)\"\)", r'sub_notebook.add(\1, text="\2")', body)
    body = body.replace("self.notebook.select()", "self.notebook.currentIndex()")
    body = body.replace('self.notebook.tab(self.notebook.currentIndex(), "text")', "self.notebook.tabText(self.notebook.currentIndex())")

    # text
    body = body.replace("text_frame_vertical_scrollbar(", "make_scroll_text(")
    body = body.replace(".delete(1.0, tk.END)", ".clear()")
    body = re.sub(r'\.delete\("1\.0",[^\)]+\)', ".clear()", body)
    body = body.replace(".insert(tk.END,", ".appendPlainText(")
    body = body.replace(".get(1.0, tk.END)", ".toPlainText()")
    body = body.replace(".see(tk.END)", "scroll_text_to_end(self)  # ")
    body = body.replace(".winfo_exists()", "_widget_alive(self)")

    # tk constants in pack/grid — keep side=tk.LEFT etc. shims handle str
    body = body.replace("tk.TclError", "RuntimeError")

    # matplotlib
    body = body.replace("backend_tkagg", "backend_qtagg")
    body = body.replace("FigureCanvasTkAgg", "FigureCanvasQTAgg")

    # window
    body = body.replace("self.title(", "self.setWindowTitle(")
    body = re.sub(
        r'self\.geometry\(ui_config\.get\("window_geometry", "1200x800"\)\)',
        'geo = ui_config.get("window_geometry", "1200x800")\n        try:\n            w, h = geo.split("x")\n            self.resize(int(w), int(h))\n        except (ValueError, AttributeError):\n            self.resize(1200, 800)',
        body,
        count=1,
    )
    body = re.sub(
        r"try:\s*\n\s*icon_path = os\.path\.join[\s\S]*?except:\s*\n\s*pass",
        'try:\n            icon_path = os.path.join(os.path.dirname(__file__), "..", "icon.ico")\n            if os.path.exists(icon_path):\n                self.setWindowIcon(QIcon(icon_path))\n        except Exception:\n            pass',
        body,
        count=1,
    )
    body = body.replace("configure_main_window_layout(self)\n", "")
    body = re.sub(r"configure_stability_tab_styles\([^\)]+\)\n\s*", "", body)
    body = body.replace('self.bind(\'<Configure>\', self.on_window_resize)\n', "")
    body = body.replace('self.protocol("WM_DELETE_WINDOW", self.on_close)\n', "")

    # theme
    body = re.sub(
        r"def setup_theme\(self\):[\s\S]*?if hasattr\(self, \"status_bar\"\):[\s\S]*?self\.status_bar\.configure\([^\)]+\)\n",
        '''def setup_theme(self):
        """设置主题（QSS 由 apply_app_style 统一处理）。"""
        app = QApplication.instance()
        if app is not None:
            bg = self.theme_config.get("bg", "#f5f5f5")
            fg = self.theme_config.get("fg", "#222222")
            apply_app_style(
                app,
                bg=bg,
                fg=fg,
                text_bg=self.theme_config.get("text_bg", "#ffffff"),
                text_fg=self.theme_config.get("text_fg", "#1a1a1a"),
                button_bg=self.theme_config.get("button_bg", "#e8e8e8"),
                button_fg=self.theme_config.get("button_fg", "#222222"),
                accent=self.theme_config.get("accent", "#0066cc"),
            )
''',
        body,
        count=1,
    )
    body = body.replace("self.update()", "QApplication.processEvents()")

    # menu
    body = re.sub(
        r"self\.menu_bar = tk\.Menu\(self\)\n\s+self\.config\(menu=self\.menu_bar\)\n\s*\n\s*# 创建工具菜单\n\s*tool_menu = tk\.Menu\(self\.menu_bar, tearoff=0\)\n\s*self\.menu_bar\.add_cascade\(label=\"工具\", menu=tool_menu\)\n\s*tool_menu\.add_command\(label=\"切换主题\", command=self\.switch_theme\)\n\s*tool_menu\.add_separator\(\)\n\s*tool_menu\.add_command\(label=\"退出\", command=self\.quit\)",
        'menubar = self.menuBar()\n        tool_menu = menubar.addMenu("工具")\n        tool_menu.addAction("切换主题", self.switch_theme)\n        tool_menu.addSeparator()\n        tool_menu.addAction("退出", self.close)',
        body,
    )

    # status bar
    body = re.sub(
        r"self\.status_var = tk\.StringVar\(\)\n\s*self\.status_var\.set\(\"未连接\"\)\n\s*self\.status_bar = tk\.Label\([\s\S]*?\)\n\s*self\.status_bar\.pack\([^\)]+\)",
        'self.status_var = QtStringVar("未连接")\n        self.status_bar = self.statusBar()\n        self.status_bar.showMessage("未连接")',
        body,
        count=1,
    )
    body = body.replace("self.status_var.set(", "self.status_var.set(")
    body = body.replace('self.status_bar.configure(', "# status_bar ")

    # central layout for notebook
    body = re.sub(
        r"# 顶部工具条[\s\S]*?self\.notebook\.pack\(fill=tk\.BOTH, expand=True, padx=PAD_PAGE\[0\], pady=\(0, PAD_PAGE\[1\]\)\)",
        '''# 中央布局
        self._central = QWidget()
        self.setCentralWidget(self._central)
        self._central_layout = QVBoxLayout(self._central)
        self._central_layout.setContentsMargins(PAD_PAGE[0], 4, PAD_PAGE[0], PAD_PAGE[1])

        top_frame = QWidget(self._central)
        self._central_layout.addWidget(top_frame)
        top_frame.pack(side=tk.TOP, fill=tk.X, padx=PAD_PAGE[0], pady=(4, 2))

        right_frame = QWidget(top_frame)
        right_frame.pack(side=tk.RIGHT)

        button_frame = QWidget(right_frame)
        button_frame.pack(fill=tk.X, padx=(4, 0), pady=1)

        self.unlock_status_var = QtStringVar("")
        self.estop_status_var = QtStringVar("")
        QLabel(button_frame, textvariable=self.unlock_status_var, font=FONT_STATUS, foreground="green").pack(
            side=tk.RIGHT, padx=(8, 4)
        )
        QLabel(button_frame, textvariable=self.estop_status_var, font=FONT_STATUS, foreground="red").pack(
            side=tk.RIGHT, padx=(4, 0)
        )
        QPushButton(button_frame, text="解锁", command=self.unlock_machine).pack(side=tk.RIGHT, padx=(4, 0), pady=1)
        QPushButton(button_frame, text="急停", command=self.send_main_control_emergency_stop).pack(side=tk.RIGHT, padx=(4, 0), pady=1)
        QPushButton(button_frame, text="机械回零", command=lambda: self._send_command_async("$H")).pack(side=tk.RIGHT, padx=(4, 0), pady=1)

        self.notebook = QTabWidget(self._central)
        self._central_layout.addWidget(self.notebook, 1)''',
        body,
        count=1,
    )

    # QFileDialog API fixes
    body = body.replace("QFileDialog.askopenfilename", "QFileDialog.getOpenFileName")
    body = body.replace("QFileDialog.asksaveasfilename", "QFileDialog.getSaveFileName")
    body = body.replace("QMessageBox.showwarning", "QMessageBox.warning")
    body = body.replace("QMessageBox.showerror", "QMessageBox.critical")
    body = body.replace("QMessageBox.showinfo", "QMessageBox.information")

    # connect_button.config(text=
    body = body.replace(".config(text=", ".setText(" if False else ".setText(")
    body = re.sub(r"(\w+)\.config\(text=\"([^\"]+)\"\)", r'\1.setText("\2")', body)
    body = re.sub(r"(\w+)\.config\(state=tk\.DISABLED\)", r"\1.setEnabled(False)", body)
    body = re.sub(r"(\w+)\.config\(state=tk\.NORMAL\)", r"\1.setEnabled(True)", body)
    body = re.sub(r"(\w+)\.config\(state=False\)", r"\1.setEnabled(False)", body)
    body = re.sub(r"(\w+)\.config\(state=True\)", r"\1.setEnabled(True)", body)

    # progress bar
        body = body.replace("self.progress_var.set(", "self.progress_bar.setValue(")

    # insert_test_result_block yview
    body = body.replace("out.yview_moveto(0)", "pass  # scroll top")

    # _get_main_control_sequence_var return type
    body = body.replace("-> tk.StringVar:", "-> QtStringVar:")

    # make_scroll_text returns tuple - fix assignments
    body = re.sub(
        r"(\s+)payload_wrap, payload_text = make_scroll_text\(",
        r"\1_, payload_text = make_scroll_text(",
        body,
    )

    body = body.replace("ttk.Style()", "None  # style")
    body = body.replace("self.style = ttk.Style()", "self.style = None  # style")
    body = body.replace("style.theme_use(", "# theme_use(")
    body = body.replace("tk.Toplevel(", "QDialog(")

    # tk constants (WORD before W; ttk.Style before tk.S)
    for tk_name, py_str in (
        ("tk.WORD", "None  # wrap"),
        ("tk.SUNKEN", "None"),
        ("tk.NSEW", "'nsew'"),
        ("tk.NW", "'nw'"),
        ("tk.EW", "'ew'"),
        ("tk.END", "''"),
        ("tk.DISABLED", "False"),
        ("tk.NORMAL", "True"),
        ("tk.TOP", "'top'"),
        ("tk.BOTTOM", "'bottom'"),
        ("tk.LEFT", "'left'"),
        ("tk.RIGHT", "'right'"),
        ("tk.BOTH", "'both'"),
        ("tk.HORIZONTAL", "'horizontal'"),
        ("tk.VERTICAL", "'vertical'"),
        ("tk.X", "'x'"),
        ("tk.Y", "'y'"),
        ("tk.W", "'w'"),
        ("tk.E", "'e'"),
        ("tk.N", "'n'"),
        ("tk.S", "'s'"),
    ):
        body = body.replace(tk_name, py_str)

    # make_scroll_text kwargs cleanup
    body = re.sub(r", wrap=[^,\)]+", "", body)
    body = re.sub(r", width=\d+", "", body)
    body = re.sub(r"height=(\d+)", r"height_lines=\1", body)
    body = re.sub(r", font=FONT_MONO_SMALL\b", ", mono_size=9", body)
    body = re.sub(r", font=FONT_MONO\b(?!_)", ", mono_size=10", body)
    body = re.sub(r", font=FONT_UI\b(?!_)", ", mono_size=10", body)

    # remove trailing tk main if present
    body = re.sub(r"\n\s*if __name__ == [\"']__main__[\"']:[\s\S]*$", "", body)

    return body


def main():
    src = SRC.read_text(encoding="utf-8")
    helpers = extract_helpers(src)
    body = convert_body(src)
    out = HEADER + helpers + CLASS_PREFIX + body

    out = out.replace('self.status_var.set(f"已连接到', 'self.status_bar.showMessage(f"已连接到')
    out = out.replace('self.status_var.set("未连接")', 'self.status_bar.showMessage("未连接")')
    out = re.sub(r", wrap='w'ORD", "", out)
    out = re.sub(r"wrap='w'ORD", "", out)
    out = out.replace("t's'tyle()", "None  # style")
    out = re.sub(r"sticky='n'W", "sticky='nw'", out)
    out = re.sub(r"sticky='n'S", "sticky='ns'", out)

    DST.write_text(out, encoding="utf-8")
    print(f"Wrote {DST}: {out.count(chr(10))} lines")


if __name__ == "__main__":
    main()
