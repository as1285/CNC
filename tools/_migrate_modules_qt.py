"""One-off helper: mechanical tk->qt text transforms for large module files."""
from __future__ import annotations

import pathlib
import re
import sys

QT_IMPORTS = '''from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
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

'''


def convert_file(path: pathlib.Path) -> str:
    text = path.read_text(encoding="utf-8")
    # strip tk imports block at top (keep other imports)
    text = re.sub(
        r"^import tkinter as tk\n(?:from tkinter import [^\n]+\n)+",
        "",
        text,
        count=1,
        flags=re.M,
    )
    text = text.replace("from ui.ui_style import", "from ui.qt_style import")
    text = re.sub(r", configure_spindle_tab_styles", "", text)
    text = re.sub(r", configure_ota_tab_styles", "", text)
    text = re.sub(r", text_frame_vertical_scrollbar", "", text)
    text = re.sub(r"    configure_spindle_tab_styles\([^\)]+\)\n", "", text)
    text = re.sub(r"    configure_ota_tab_styles\([^\)]+\)\n", "", text)

    # threading UI marshaling
    text = text.replace("self.parent.root.after", "self.parent.schedule_ui")
    text = text.replace("getattr(self.parent, 'root', None)", "self.parent")
    text = text.replace('getattr(self.parent, "root", None)', "self.parent")
    text = re.sub(
        r"if root is not None:\n\s+root\.after\(0, lambda([^)]*)\)",
        r"self.parent.run_on_ui(lambda\1)",
        text,
    )
    text = text.replace("self._tc_root().after(", "self.parent.schedule_ui(")
    text = text.replace("self._tc_root().after_cancel(", "self.parent.cancel_scheduled_ui(")
    text = re.sub(r"\btab\.after\(", "self.parent.schedule_ui(", text)
    text = re.sub(r"peripheral_tab\.after\(", "self.parent.schedule_ui(", text)

    # dialogs
    text = text.replace("messagebox.", "QMessageBox.")
    text = text.replace("filedialog.", "QFileDialog.")

    # text widget ops (rough)
    text = text.replace(".delete(1.0, tk.END)", ".clear()")
    text = text.replace(".insert(tk.END,", ".appendPlainText(")
    text = text.replace(".get(1.0, tk.END)", ".toPlainText()")
    text = text.replace(".see(tk.END)", "")
    text = text.replace("scroll_text_to_end(", "# scroll_text_to_end(")

    # misc tk
    text = text.replace("tk.TclError", "RuntimeError")
    text = text.replace("except tk.TclError", "except RuntimeError")
    text = text.replace("tk.DISABLED", "False")
    text = text.replace("tk.NORMAL", "True")

    # prepend qt imports after module docstring / first imports
    if "from PySide6" not in text:
        m = re.match(r'("""[\s\S]*?"""\n\n)?', text)
        if m and m.group(0):
            text = m.group(0) + QT_IMPORTS + text[len(m.group(0)) :]
        else:
            text = QT_IMPORTS + text

    return text


if __name__ == "__main__":
    root = pathlib.Path(__file__).resolve().parents[1]
    names = sys.argv[1:] or ["ota_upgrade.py", "peripheral_test.py", "single_board_test.py"]
    for name in names:
        src = root / "ui" / "modules" / name
        out = convert_file(src)
        src.write_text(out, encoding="utf-8")
        print("converted", name, "->", len(out))
