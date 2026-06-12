"""Post-fix main_window.py after mechanical migration."""
from __future__ import annotations

import pathlib
import re

PATH = pathlib.Path(__file__).resolve().parents[1] / "ui" / "main_window.py"


def main():
    text = PATH.read_text(encoding="utf-8")

    # broken style.configure removal
    text = re.sub(r"\n\s+style = None  # style\n\s+tree\.configure\(style=[^\n]+\n", "\n", text)

    # QScrollBar import
    if "QScrollBar" not in text.split("from PySide6.QtWidgets import")[1].split(")")[0]:
        text = text.replace(
            "QScrollArea,\n    QSplitter,",
            "QScrollArea,\n    QScrollBar,\n    QSplitter,",
        )

    # tree tk API -> Qt (minimal)
    text = text.replace('tree.heading("command", text="发送指令")', 'tree.setHeaderLabels(["发送指令", "功能"])')
    text = text.replace('tree.heading("function", text="功能")\n', "")
    text = re.sub(
        r'tree\.column\("[^"]+",[^\n]+\n',
        "",
        text,
    )
    text = re.sub(
        r"tree_scroll = QScrollBar\([^\n]+\n\s+tree\.configure\(yscrollcommand=[^\n]+\n\s+tree_scroll\.pack[^\n]+\n",
        "",
        text,
    )
    text = text.replace("tree.yview", "lambda *a: None")
    text = text.replace("tree.pack(", "tree_wrap_layout = QVBoxLayout(tree_wrap); tree_wrap_layout.addWidget(tree); tree  # pack(")

    # sticky broken combos
    text = re.sub(r"sticky='n'W", "sticky='nw'", text)
    text = re.sub(r"sticky='n'S", "sticky='ns'", text)
    text = re.sub(r"sticky='s'W", "sticky='sw'", text)

    # menu broken replacements
    text = text.replace("self.menu_bar = QMenu(self)\n        self.config(menu=self.menu_bar)", "self.menu_bar = self.menuBar()")
    text = text.replace('tool_menu.addAction("退出", self.quit)', 'tool_menu.addAction("退出", self.close)')

    # status bar leftover pack
    text = re.sub(
        r"self\.status_bar = QLabel\([\s\S]*?\)\n\s*self\.status_bar\.pack\([^\)]+\)\n",
        "",
        text,
    )

    # paned sash -> splitter
    text = text.replace("paned.sashpos(", "paned.setSizes([  # sashpos(")
    text = text.replace("paned.winfo_width()", "paned.width()")

    # log text tags
    text = text.replace("self.log_text.tag_config(", "# tag_config(")
    text = text.replace("self.log_text.config(state=False)", "self.log_text.setReadOnly(True)")
    text = text.replace("self.log_text.config(state=True)", "self.log_text.setReadOnly(False)")

    # gcode edit_modified
    text = text.replace(".edit_modified(False)", "")
    text = text.replace(".edit_modified(True)", "")

    # QFileDialog tuple index
    text = re.sub(
        r"QFileDialog\.getOpenFileName\(([^)]+)\)",
        r"QFileDialog.getOpenFileName(\1)[0]",
        text,
    )
    text = re.sub(
        r"QFileDialog\.getSaveFileName\(([^)]+)\)",
        r"QFileDialog.getSaveFileName(\1)[0]",
        text,
    )

    PATH.write_text(text, encoding="utf-8")
    print("post-fixed", PATH)


if __name__ == "__main__":
    main()
