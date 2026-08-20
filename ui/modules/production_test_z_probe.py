"""生产测试 · Z 轴探针（从 auto_test3 ZAxisProbeWidget 迁移）。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QMessageBox, QVBoxLayout, QWidget

from ui.qt_widget_shims import QLabel, QLineEdit, QPushButton, QtStringVar


class ZProbePanel:
    """Z 轴探针持续触发页。"""

    def __init__(self, host) -> None:
        self.host = host
        self.times_var = QtStringVar(value="30")

    def build(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.addWidget(
            QLabel(
                page,
                text="上电后做固定 Z 轴行程持续触发探针；运行应无异响卡顿，丝杆无变形。",
            )
        )
        row = QHBoxLayout()
        row.addWidget(QLabel(page, text="来回次数"))
        row.addWidget(QLineEdit(page, textvariable=self.times_var, width=6))
        row.addWidget(
            QPushButton(
                page,
                text="探针上移(M115)",
                command=lambda: self.host._send_simple("M115"),
                compact=True,
            )
        )
        row.addWidget(
            QPushButton(
                page,
                text="探针下移(M116)",
                command=lambda: self.host._send_simple("M116"),
                compact=True,
            )
        )
        row.addWidget(
            QPushButton(page, text="开始往复测试", command=self.start, compact=True)
        )
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()
        return page

    def start(self) -> None:
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        try:
            times = int(self.times_var.get())
        except ValueError:
            times = 30
        self.host._start_poll()
        self.host._controllers["z_probe"].start(times)
