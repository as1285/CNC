"""Convert peripheral_test.py and single_board_test.py tk->Qt (mechanical + UI stubs)."""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]

QT_HEADER = '''from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import (
    FONT_MONO,
    FONT_UI_SMALL,
    PAD_PAGE,
    make_scroll_page,
    make_scroll_text,
    scroll_text_to_end,
    ui_font,
)

'''

COMMON_REPL = [
    (r"import tkinter as tk\n", ""),
    (r"from tkinter import ttk\n", ""),
    (r"import random\nimport re\nimport threading\n\n", "import random\nimport re\nimport threading\n\n"),
    (r"from ui\.ui_style import[\s\S]*?\)\n", ""),
    (r"configure_spindle_tab_styles\([^\)]+\)\n\s*", ""),
    (r"text_frame_vertical_scrollbar\(", "make_scroll_text("),
    (r"self\.parent\.root\.after\(0, apply\)", "self.parent.run_on_ui(apply)"),
    (r"self\.parent\.root\.after\(0, _show_line\)", "self.parent.run_on_ui(_show_line)"),
    (r"self\.parent\.root\.after\(0, apply\)", "self.parent.run_on_ui(apply)"),
    (r"self\.notebook\.bind\(\"<<NotebookTabChanged>>\",[^\n]+\n", ""),
    (r"self\.notebook\.select\(\)", "self.notebook.currentIndex()"),
    (r"self\.peripheral_notebook\.select\(\)", "self.peripheral_notebook.currentIndex()"),
    (r"self\.peripheral_notebook\.tab\(sel, \"text\"\)", "self.peripheral_notebook.tabText(sel)"),
    (r"except tk\.TclError:", "except RuntimeError:"),
    (r"tk\.TclError", "RuntimeError"),
    (r"\.delete\(1\.0, tk\.END\)", ".clear()"),
    (r"\.insert\(tk\.END,", ".appendPlainText("),
    (r"\.get\(1\.0, tk\.END\)", ".toPlainText()"),
    (r"\.see\(tk\.END\)", "scroll_text_to_end(self.result_text)"),
    (r"tk\.StringVar\(value=", "PLACEHOLDER_VAR("),
    (r"tk\.BooleanVar\(value=", "PLACEHOLDER_BOOL("),
    (r"tk\.Spinbox\(", "QSpinBox("),
    (r"ttk\.Style\(self\.parent\.root\)", "None  # style"),
    (r"_style\.configure\([^\)]+\)\n", ""),
]


def convert_business_logic(text: str) -> str:
    for pat, rep in COMMON_REPL:
        text = re.sub(pat, rep, text)
    text = text.replace("var.get()", "entry.text()")
    text = text.replace("var.set(", "entry.setText(")
    text = text.replace("self._tool_setting_vars", "self._tool_setting_entries")
    text = text.replace("pct_var.get()", "pct_edit.text()")
    text = text.replace("self._rfid_n.get()", "self._rfid_n.text()")
    text = text.replace("self._rfid_t.get()", "self._rfid_t.text()")
    text = text.replace("self._rfid_write_line_var.get()", "self._rfid_write_line_edit.text()")
    text = text.replace("self._rfid_write_line_var.set(", "self._rfid_write_line_edit.setText(")
    text = text.replace("self._door_auto_interval_ms.get()", "self._door_auto_interval_ms.text()")
    text = text.replace("self._door_auto_repeat_count.get()", "self._door_auto_repeat_count.text()")
    text = text.replace("self._rfid_auto_interval_ms.get()", "self._rfid_auto_interval_ms.text()")
    text = text.replace("self.tool_number_var.get()", "self.tool_number_entry.text()")
    text = text.replace("self.spindle_speed_var.get()", "self.spindle_speed_entry.text()")
    text = text.replace("self.probe_distance_var.get()", "self.probe_distance_entry.text()")
    text = text.replace("self.probe_feed_var.get()", "self.probe_feed_entry.text()")
    text = text.replace("self._feed_ov_step_var.get()", "self._feed_ov_step_edit.text()")
    text = text.replace("self._feed_ov_f_var.get()", "self._feed_ov_f_edit.text()")
    text = text.replace("self.jog_x_var.get()", "self.jog_x_entry.text()")
    text = text.replace("self.jog_y_var.get()", "self.jog_y_entry.text()")
    text = text.replace("self.jog_z_var.get()", "self.jog_z_entry.text()")
    text = text.replace("self.jog_a_var.get()", "self.jog_a_entry.text()")
    text = text.replace("self.motion_jog_speed_var.get()", "self.motion_jog_speed_entry.text()")
    text = text.replace("self._tc_var_interval_ms.get()", "self._tc_var_interval_ms.text()")
    return text


def extract_class_body(path: pathlib.Path) -> str:
    text = path.read_text(encoding="utf-8")
    m = re.search(r"(# 从 \$T[\s\S]*?)(class \w+:[\s\S]*)", text)
    if not m:
        raise SystemExit(f"cannot parse {path}")
    prefix, rest = m.group(1), m.group(2)
    return prefix, rest


def write_converted(name: str):
    src = ROOT / "ui" / "modules" / name
    prefix, body = extract_class_body(src)
    # keep module doc + parse funcs from original start
    orig = src.read_text(encoding="utf-8")
    pre = orig.split("class ")[0]
    pre = re.sub(r"import tkinter as tk\nfrom tkinter import ttk\n\n", "", pre)
    pre = re.sub(r"from ui\.ui_style import[\s\S]*?\)\n", "", pre)
    out = pre.strip() + "\n\n" + QT_HEADER + "class " + body
    out = convert_business_logic(out)
    src.write_text(out, encoding="utf-8")
    print("wrote", name, len(out))


if __name__ == "__main__":
    write_converted("single_board_test.py")
