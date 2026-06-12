"""Assemble single_board_test.py from .bak business logic + Qt UI snippet."""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
BAK = ROOT / "ui/modules/_single_board_test.py.bak"
OUT = ROOT / "ui/modules/single_board_test.py"
UI = pathlib.Path(__file__).with_name("_single_board_qt_ui_snippet.py")

HEADER = '''from __future__ import annotations

import random

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE, make_scroll_page, make_scroll_text, scroll_text_to_end, ui_font

'''


def convert(chunk: str) -> str:
    reps = [
        ("self.parent.root.after(", "self.parent.schedule_ui("),
        ("self._tc_root().after(", "self.parent.schedule_ui("),
        ("self._tc_root().after_cancel(", "self.parent.cancel_scheduled_ui("),
        ("except tk.TclError:", "except RuntimeError:"),
        ("tk.TclError", "RuntimeError"),
        (".delete(1.0, tk.END)", ".clear()"),
        (".insert(tk.END,", ".appendPlainText("),
        (".get(1.0, tk.END)", ".toPlainText()"),
        (".see(tk.END)", "scroll_text_to_end(self.result_text)"),
        ("self.sb_raw_var.get()", "self.sb_raw_var.text()"),
        ("self.sb_sc_parse_kind.get()", "self.sb_sc_parse_kind.currentText()"),
        ("self.sb_fa_parse_kind.get()", "self.sb_fa_parse_kind.currentText()"),
        ("self.sb_ev_parse_kind.get()", "self.sb_ev_parse_kind.currentText()"),
        ("self._tc_var_interval_ms.get()", "self._tc_var_interval_ms.text()"),
        ("int(str(self._poll_spinboxes[key].get()).strip())", "self._poll_spinboxes[key].value()"),
        ("self._poll_spinboxes[key].get()", "str(self._poll_spinboxes[key].value())"),
        ("sp.delete(0, tk.END)", "pass  # spin"),
        ("sp.insert(0, str(value))", "sp.setValue(value)"),
        ("st = tk.DISABLED if running else tk.NORMAL", "st = not running"),
        (".config(state=st)", ".setEnabled(st)"),
        ("cb.set(", "cb.setCurrentText("),
        ("self.sb_sc_parse_kind.set(", "self.sb_sc_parse_kind.setCurrentText("),
    ]
    for a, b in reps:
        chunk = chunk.replace(a, b)
    chunk = re.sub(r"self\._tc_var_(\w+)\.get\(\)", r"self._tc_var_\1.text()", chunk)
    return chunk


def main():
    lines = BAK.read_text(encoding="utf-8").splitlines()
    prefix = "\n".join(lines[6:65]) + "\n\n"  # imports core.single_board... through class attrs start
    prefix = re.sub(r"import tkinter as tk\nfrom tkinter import ttk\n\n", "", prefix)
    prefix = re.sub(r"from ui\.ui_style import[\s\S]*?\)\n", "", prefix)
    body = '''
class SingleBoardTestModule:
    def __init__(self, parent, notebook, send_command, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.log = log
        self.sb_notebook = None
        self.result_text = None
        self._poll_spinboxes = {}
        self._poll_combos = {}
        self._se_spinboxes = {}
        self._se_combos = {}
        self.sb_segment_text = None
        self.sb_raw_var = None
        self._tc_auto_timer = None
        self._tc_door_st = None
        self._tc_light_st = None
        self._tc_write_tool_st = None
        self._tc_door_light_st = None

'''
    ui = UI.read_text(encoding="utf-8")
    # business helpers from _poll_get_combo_int (line 1603) onward
    business = convert("\n".join(lines[1602:1905] + lines[2273:]))
    OUT.write_text(HEADER + prefix + body + ui + "\n" + business, encoding="utf-8")
    print("wrote", OUT, "lines", OUT.read_text(encoding="utf-8").count(chr(10)))


if __name__ == "__main__":
    main()
