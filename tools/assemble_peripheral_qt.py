"""Assemble peripheral_test.py: Qt UI + business logic from .bak."""
from __future__ import annotations

import pathlib
import re
import textwrap

ROOT = pathlib.Path(__file__).resolve().parents[1]
BAK = ROOT / "ui/modules/_peripheral_test.py.bak"
OUT = ROOT / "ui/modules/peripheral_test.py"

HEADER = textwrap.dedent('''
import random
import re
import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE, make_scroll_page, make_scroll_text, ui_font

''').lstrip()

UI_METHODS = pathlib.Path(__file__).with_name("_peripheral_qt_ui_snippet.py")


def convert_logic(chunk: str) -> str:
    reps = [
        ("self.parent.root.after(0, apply)", "self.parent.run_on_ui(apply)"),
        ("self.parent.root.after(0, _show_line)", "self.parent.run_on_ui(_show_line)"),
        ("except tk.TclError:", "except RuntimeError:"),
        ("tk.TclError", "RuntimeError"),
        ("self._tool_setting_vars", "self._tool_setting_entries"),
        ("var.set(val)", "entry.setText(val)"),
        ("var = self._tool_setting_vars.get(param)", "entry = self._tool_setting_entries.get(param)"),
        ("self._rfid_write_line_var.set(", "self._rfid_write_line_edit.setText("),
        ("self._rfid_write_line_var.get()", "self._rfid_write_line_edit.text()"),
        ("pct_var.get()", "pct_edit.text()"),
        ("var.get()", "entry.text()"),
        ("self._door_auto_interval_ms.get()", "self._door_auto_interval_ms.text()"),
        ("self._door_auto_repeat_count.get()", "self._door_auto_repeat_count.text()"),
        ("self._rfid_auto_interval_ms.get()", "self._rfid_auto_interval_ms.text()"),
        ("self.tool_number_var.get()", "self.tool_number_entry.text()"),
        ("self.spindle_speed_var.get()", "self.spindle_speed_entry.text()"),
        ("self.probe_distance_var.get()", "self.probe_distance_entry.text()"),
        ("self.probe_feed_var.get()", "self.probe_feed_entry.text()"),
        ("self._feed_ov_step_var.get()", "self._feed_ov_step_edit.text()"),
        ("self._feed_ov_f_var.get()", "self._feed_ov_f_edit.text()"),
        ("self.jog_x_var.get()", "self.jog_x_entry.text()"),
        ("self.jog_y_var.get()", "self.jog_y_entry.text()"),
        ("self.jog_z_var.get()", "self.jog_z_entry.text()"),
        ("self.jog_a_var.get()", "self.jog_a_entry.text()"),
        ("self.motion_jog_speed_var.get()", "self.motion_jog_speed_entry.text()"),
        ("self._rfid_n.get()", "self._rfid_n.text()"),
        ("self._rfid_t.get()", "self._rfid_t.text()"),
        ("self.peripheral_notebook.tab(sel, \"text\")", "self.peripheral_notebook.tabText(sel)"),
        ("sel = self.peripheral_notebook.select()", "sel = self.peripheral_notebook.currentIndex()"),
        ("self._send_dollar_param(str(p), self._tool_setting_vars[p])", "self._send_dollar_param(str(p), self._tool_setting_entries[p])"),
        ("lambda p=param: self._send_dollar_param(str(p), self._tool_setting_vars[p])", "lambda p=param, e=entry: self._send_dollar_param(str(p), e)"),
        ("def _send_dollar_param(self, key: str, var: tk.StringVar)", "def _send_dollar_param(self, key: str, entry: QLineEdit)"),
        ("def _chip_screw_speed_open(self, base_m: int, pct_var: tk.StringVar)", "def _chip_screw_speed_open(self, base_m: int, pct_edit: QLineEdit)"),
        ("self._rfid_p43", "self._rfid_p43"),
        ("self._rfid_p44", "self._rfid_p44"),
        ("self._rfid_p45", "self._rfid_p45"),
        ("self._rfid_p46", "self._rfid_p46"),
    ]
    for a, b in reps:
        chunk = chunk.replace(a, b)
    chunk = re.sub(r"self\._rfid_(\w+)\.get\(\)", r"self._rfid_\1.text()", chunk)
    chunk = re.sub(r"self\._rfid_(\w+)\.set\(", r"self._rfid_\1.setText(", chunk)
    chunk = re.sub(r"self\._spindle_fan_pct\.get\(\)", "self._spindle_fan_pct.text()", chunk)
    return chunk


def main():
    bak_lines = BAK.read_text(encoding="utf-8").splitlines()
    prefix = "\n".join(bak_lines[15:54]) + "\n\n"
    ui = UI_METHODS.read_text(encoding="utf-8")
    b916 = "\n".join(bak_lines[915:947])
    b1042 = "\n".join(bak_lines[1041:])
    business = convert_logic(b916 + "\n" + b1042)
    body = textwrap.dedent(
        '''
class PeripheralTestModule:
    def __init__(self, parent, notebook, send_command, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.log = log
        self.peripheral_notebook = None
        self.result_text = None
        self._door_auto_stop = threading.Event()
        self._door_auto_stop.set()
        self._door_auto_thread = None
        self._rfid_auto_stop = threading.Event()
        self._rfid_auto_stop.set()
        self._rfid_auto_thread = None
        self._tool_setting_entries: dict[int, QLineEdit] = {}
        self._peripheral_tab = None
        self._peripheral_splitter = None
        self._rfid_n = QLineEdit("1")
        self._rfid_t = QLineEdit("1")
        self._rfid_c = QLineEdit("1")
        self._rfid_a = QLineEdit("90")
        self._rfid_bd = QLineEdit("3.175")
        self._rfid_hd = QLineEdit("3.175")
        self._rfid_sd = QLineEdit("3.175")
        self._rfid_p = QLineEdit("0.5")
        self._rfid_bl = QLineEdit("10")
        self._rfid_sl = QLineEdit("20")
        self._rfid_o = QLineEdit("50")
        self._rfid_f = QLineEdit("3")
        self._rfid_u = QLineEdit("6000")
        self._rfid_write_line_edit = QLineEdit()
        self._rfid_auto_interval_ms = QLineEdit("1500")
        self._rfid_p43 = QLineEdit("50")
        self._rfid_p44 = QLineEdit("20")
        self._rfid_p45 = QLineEdit("1.5")
        self._rfid_p46 = QLineEdit("20")
        self._feed_ov_step_edit = QLineEdit("5")
        self._feed_ov_f_edit = QLineEdit("2000")
        self._chip_front_pct = QLineEdit("100")
        self._chip_left_pct = QLineEdit("100")
        self._chip_right_pct = QLineEdit("100")

    def _apply_peripheral_result_sash(self, retry: int = 0) -> None:
        splitter = getattr(self, "_peripheral_splitter", None)
        if splitter is None:
            return
        tw = splitter.width()
        if tw <= 1 and retry < 30:
            self.parent.schedule_ui(100, lambda: self._apply_peripheral_result_sash(retry + 1))
            return
        if tw <= 1:
            return
        min_right = 520
        right_w = max(min_right, int(tw * 0.55))
        left_w = max(int(tw * 0.38), tw - right_w)
        splitter.setSizes([left_w, right_w])

    def _on_main_tab_changed(self, _index: int) -> None:
        if self._peripheral_tab is None:
            return
        if self.notebook.currentWidget() is self._peripheral_tab:
            self._apply_peripheral_result_sash()

'''
    )
    out = HEADER + prefix + body + ui + "\n" + business
    OUT.write_text(out, encoding="utf-8")
    print("wrote", OUT, "lines", out.count(chr(10)))


if __name__ == "__main__":
    main()
