"""Generate Qt peripheral_test.py and single_board_test.py from .bak tk sources."""
from __future__ import annotations

import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]

QT_IMPORTS = '''from PySide6.QtCore import Qt, QTimer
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
    mono_font,
    scroll_text_to_end,
    ui_font,
)

'''


def load_bak(name: str) -> str:
    p = ROOT / "ui" / "modules" / f"_{name}.bak"
    if not p.exists():
        data = subprocess.check_output(["git", "show", f"HEAD:ui/modules/{name}"])
        p.write_bytes(data)
    return p.read_text(encoding="utf-8")


def strip_tk_header(text: str) -> str:
    text = re.sub(r"^import tkinter as tk\n", "", text)
    text = re.sub(r"^from tkinter import [^\n]+\n", "", text, flags=re.M)
    text = re.sub(r"from ui\.ui_style import[\s\S]*?\)\n", "", text)
    return text


def apply_logic_replacements(text: str) -> str:
    reps = [
        ("self.parent.root.after(0, apply)", "self.parent.run_on_ui(apply)"),
        ("self.parent.root.after(0, _show_line)", "self.parent.run_on_ui(_show_line)"),
        ("self.parent.root.after(0, lambda m=log_message:", "self.parent.run_on_ui(lambda m=log_message:"),
        ("self._tc_root().after(", "self.parent.schedule_ui("),
        ("self._tc_root().after_cancel(", "self.parent.cancel_scheduled_ui("),
        ("self.parent.root.after", "self.parent.schedule_ui"),
        ("except tk.TclError:", "except RuntimeError:"),
        ("tk.TclError", "RuntimeError"),
        (".delete(1.0, tk.END)", ".clear()"),
        (".insert(tk.END,", ".appendPlainText("),
        (".get(1.0, tk.END)", ".toPlainText()"),
        (".see(tk.END)", ""),
        ("text_frame_vertical_scrollbar(", "make_scroll_text("),
        ("configure_spindle_tab_styles(ttk.Style(self.parent.root))", ""),
        ("ttk.Style(self.parent.root)", "None"),
        ("_style.configure(", "# _style.configure("),
        ("self._tool_setting_vars", "self._tool_setting_entries"),
        ("self._sc_sol_vars[name].get()", "self._sc_sol_checks[name].isChecked()"),
        ("self._sc_sol_vars[name].set(", "self._sc_sol_checks[name].setChecked("),
        ("self._tc_var_write_tool_mode.get()", "self._tc_write_tool_mode_group.checkedButton().property('mode') or 'fixed'"),
        ("self.sb_sc_parse_kind.get()", "self.sb_sc_parse_kind.currentText()"),
        ("self.sb_fa_parse_kind.get()", "self.sb_fa_parse_kind.currentText()"),
        ("self.sb_ev_parse_kind.get()", "self.sb_ev_parse_kind.currentText()"),
        ("self._poll_spinboxes[key].get()", "int(self._poll_spinboxes[key].value())"),
        ("self._se_spinboxes[key].get()", "int(self._se_spinboxes[key].value())"),
        ("self._sc_spinboxes[key].get()", "int(self._sc_spinboxes[key].value())"),
        ("self._ev_spinboxes[key].get()", "int(self._ev_spinboxes[key].value())"),
        ("sp.delete(0, tk.END)", "sp.setValue"),
        ("sp.insert(0, str(value))", "(sp.setValue(value) or None)"),
        ("self._poll_set_spin", "self._poll_set_spin"),
    ]
    for a, b in reps:
        text = text.replace(a, b)
    # StringVar .get/.set -> entry
    text = re.sub(r"self\.(_[\w]+)\.get\(\)", r"self.\1.text()", text)
    text = re.sub(r"self\.(_[\w]+)\.set\(", r"self.\1.setText(", text)
    text = re.sub(r"self\.(tool_number_var|spindle_speed_var|probe_\w+_var|jog_\w+_var|motion_jog_speed_var)\.get\(\)",
                  lambda m: f"self.{m.group(1).replace('_var','_entry')}.text()", text)
    text = re.sub(r"var\.get\(\)", "entry.text()", text)
    text = re.sub(r"var\.set\(", "entry.setText(", text)
    text = re.sub(r"pct_var\.get\(\)", "pct_edit.text()", text)
    return text


def convert_notebook_patterns(text: str) -> str:
    text = re.sub(
        r"(\w+) = ttk\.Frame\((self\.\w+)\)\n\s+\2\.add\(\1, text=\"([^\"]+)\"\)",
        r'\1 = QWidget()\n        \2.addTab(\1, "\3")',
        text,
    )
    text = text.replace("ttk.Notebook(", "QTabWidget(")
    text = text.replace("self.peripheral_notebook.add(", "self.peripheral_notebook.addTab(")
    text = text.replace("self.sb_notebook.add(", "self.sb_notebook.addTab(")
    text = re.sub(r"\.add\((\w+), text=", r".addTab(\1, ", text)
    return text


def convert_widget_patterns(text: str) -> str:
    text = text.replace("ttk.LabelFrame", "QGroupBox")
    text = text.replace("ttk.Button", "QPushButton")
    text = text.replace("ttk.Entry", "QLineEdit")
    text = text.replace("ttk.Combobox", "QComboBox")
    text = text.replace("ttk.Checkbutton", "QCheckBox")
    text = text.replace("ttk.Radiobutton", "QRadioButton")
    text = text.replace("ttk.Frame", "QWidget")
    text = text.replace("ttk.Label", "QLabel")
    text = text.replace("ttk.Progressbar", "QProgressBar")
    text = text.replace("tk.Spinbox", "QSpinBox")
    text = text.replace("tk.Canvas", "QScrollArea  # was Canvas")
    text = text.replace("ttk.Scrollbar", "QScrollBar")
    text = text.replace("ttk.Treeview", "QTreeWidget")
    text = text.replace("ttk.Panedwindow", "QSplitter")
    text = text.replace("ttk.PanedWindow", "QSplitter")
    text = re.sub(r"tk\.StringVar\(value=([^)]+)\)", r"_PLACEHOLDER_LINE(\1)", text)
    text = re.sub(r"tk\.BooleanVar\(value=([^)]+)\)", r"_PLACEHOLDER_BOOL(\1)", text)
    text = re.sub(r"tk\.IntVar\(value=([^)]+)\)", r"_PLACEHOLDER_INT(\1)", text)
    return text


def build(name: str) -> None:
    raw = load_bak(name)
    raw = strip_tk_header(raw)
    raw = convert_notebook_patterns(raw)
    raw = convert_widget_patterns(raw)
    raw = apply_logic_replacements(raw)
    out = QT_IMPORTS + raw
    out_path = ROOT / "ui" / "modules" / name
    out_path.write_text(out, encoding="utf-8")
    print("built", name, "chars", len(out))


if __name__ == "__main__":
    build("peripheral_test.py")
    build("single_board_test.py")
