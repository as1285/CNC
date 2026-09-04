"""生产测试 → 电动虎钳：长按松开/夹紧做堵转保护点检，松手即停。

由 ``ProductionTestModule`` 发 M 码：
- 按住「松开」→ M241，松开鼠标 → M243 停止
- 按住「夹紧」→ M242，松开鼠标 → M243
- 「停止」→ M243

用于确认长按到限位有堵转保护、信号线接入后能识别。
虎钳原理回归（EV/$V、MS 对照）在外设页或自动化套件，不在本页。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ui.qt_widget_shims import QLabel, QPushButton


class ElectricVisePanel:
    """松开/夹紧长按堵转，松手发停止。"""

    def __init__(self, host) -> None:
        """保存宿主模块引用，供按钮发 M 码。"""
        self.host = host

    def build(self, parent: QWidget) -> QWidget:
        """创建电动虎钳长按松开/夹紧检测页。"""
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.addWidget(
            QLabel(page, text="电动虎钳功能检测"),
            alignment=Qt.AlignmentFlag.AlignCenter,
        )
        for text in (
            "1. 夹持能力测试：适配铝合金、不锈钢、黄铜等金属材质，最大夹持力≥5KN。"
            "采用压力计测量，每次夹持力差异不超过30%。",
            "2. 堵转保护：一直长按到达限位，看是否存在堵转保护，要求有堵转保护。",
            "3. 接口接入识别≤1秒：信号线接上后，确认是否可以正常接通并识别状态。",
        ):
            tip = QLabel(page, text=text)
            tip.setWordWrap(True)
            lay.addWidget(tip)
        row = QHBoxLayout()
        loosen = QPushButton(page, text="松开", compact=True)
        clamp = QPushButton(page, text="夹紧", compact=True)
        stop = QPushButton(page, text="停止", compact=True)
        loosen.pressed.connect(lambda: self.host._send_simple("M241"))
        loosen.released.connect(lambda: self.host._send_simple("M243"))
        clamp.pressed.connect(lambda: self.host._send_simple("M242"))
        clamp.released.connect(lambda: self.host._send_simple("M243"))
        stop.clicked.connect(lambda: self.host._send_simple("M243"))
        row.addWidget(loosen)
        row.addWidget(clamp)
        row.addWidget(stop)
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()
        return page
