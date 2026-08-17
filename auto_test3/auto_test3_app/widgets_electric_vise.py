from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, PrimaryBorderPushButton, SubtitleLabel, TitleLabel)

from .executor import CommandExecutor, executor_is_connected


class ElectricTigerPliersWidget(QWidget):
    """电动虎钳模组：松开、夹紧、停止 M 指令按钮。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.executor = None
        layout_v = QVBoxLayout(self)
        title_label = TitleLabel("电动虎钳功能检测")
        clamp_test_label = SubtitleLabel(
            "1. 夹持能力测试：适配铝合金、不锈钢、黄铜等金属材质，"
            "最大夹持力≥5KN。电动虎钳夹持力测试：采用压力计测量虎钳电动的夹持力，"
            "每次夹持力差异不超过30%。"
        )
        clamp_test_label.setWordWrap(True)
        stall_test_label = SubtitleLabel(
            "2. 电动虎钳堵转保护测试：一直长按到达限位，看是否存在堵转保护，要求有堵转保护。"
        )
        stall_test_label.setWordWrap(True)
        interface_test_label = SubtitleLabel(
            "3. 接口接入识别≤1秒：信号线接上后，确认是否可以正常接通并识别状态。"
        )
        interface_test_label.setWordWrap(True)
        self.loosen_btn = PrimaryBorderPushButton("松开")
        self.clamp_btn = PrimaryBorderPushButton("夹紧")
        self.stop_btn = PrimaryBorderPushButton("停止")
        layout_v.addWidget(title_label, 0, alignment=Qt.AlignmentFlag.AlignCenter)
        layout_v.addWidget(clamp_test_label)
        layout_v.addWidget(stall_test_label)
        layout_v.addWidget(interface_test_label)
        layout_v.addWidget(self.loosen_btn)
        layout_v.addWidget(self.clamp_btn)
        layout_v.addWidget(self.stop_btn)
        layout_v.addStretch()
        self._bind_signals()

    def set_controller(self, executor: CommandExecutor | None):
        self.executor = executor

    def _send_mcode(self, code: str):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        self.executor.client.send_text(code)

    def _bind_signals(self):
        self.loosen_btn.clicked.connect(lambda: self._send_mcode("M241"))
        self.clamp_btn.clicked.connect(lambda: self._send_mcode("M242"))
        self.stop_btn.clicked.connect(lambda: self._send_mcode("M243"))
