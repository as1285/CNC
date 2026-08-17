from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QHBoxLayout, QMessageBox, QVBoxLayout, QWidget)
from qfluentwidgets import (BodyLabel, LineEdit, PrimaryBorderPushButton, SubtitleLabel)

from .controllers import ZProbeStressTestController
from .executor import CommandExecutor, executor_is_connected
from .widgets_pivot_tab import PivotTabWidget


class ZAxisProbeWidget(QWidget):
    progress = Signal(str)

    """Z 轴探针持续触发等测试 Tab，绑定 ZProbeStressTestController。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.probe_controller = None
        self.rfid_controller = None
        self.toolchange_rdid = None
        self.tab = PivotTabWidget()
        layout.addWidget(self.tab)
        self._build_tabs()

    def _build_tabs(self):
        self.zprobestress_widget = QWidget()
        self.tab.addTab(self.zprobestress_widget, "Z轴探针持续触发")
        self._build_zprobestress_widget_pages(self.zprobestress_widget)
        self._bind_signals()

    def set_controller(self, executor: CommandExecutor | None):
        self.executor = executor
        if executor is None:
            self.zprobestress_controller = None
            return
        self.zprobestress_controller = ZProbeStressTestController(self.executor)
        self.zprobestress_controller.progress.connect(self.progress.emit)

    def _build_zprobestress_widget_pages(self, zprobestress_widget):
        layout = QVBoxLayout(zprobestress_widget)
        z_probe_test_label = SubtitleLabel(
            "1. 上电做固定Z轴行程持续触发探针，来回测试30次，"
            "Z轴运行无异响卡顿，丝杆无变形。"
        )
        z_probe_test_label.setWordWrap(True)
        layout.addWidget(z_probe_test_label)
        self.probe_up_btn = PrimaryBorderPushButton("探针上移")
        self.probe_down_btn = PrimaryBorderPushButton("探针下移")

        self.count_lineedit = LineEdit()
        self.count_lineedit.setPlaceholderText("设置来回次数")
        self.zprobestress_btn = PrimaryBorderPushButton("Z轴行程持续触发探针")
        hlayout = QHBoxLayout()
        hlayout.addWidget(self.count_lineedit)
        hlayout.addWidget(self.zprobestress_btn)
        layout.addWidget(self.probe_up_btn)
        layout.addWidget(self.probe_down_btn)
        layout.addLayout(hlayout)

    def _bind_signals(self):
        self.zprobestress_btn.clicked.connect(self.do_zprobestress_controller)
        self.probe_down_btn.clicked.connect(self.do_probe_down)
        self.probe_up_btn.clicked.connect(self.do_probe_up)

    def do_zprobestress_controller(self):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        if self.zprobestress_controller is None:
            QMessageBox.warning(self, "提示", "控制器未初始化")
            return
        if count := int(self.count_lineedit.text().strip()):
            self.zprobestress_controller.start(count)
        else:
            self.zprobestress_controller.start()

    def do_probe_down(self):
        if not executor_is_connected(self.executor) or self.zprobestress_controller is None:
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        self.zprobestress_controller.executor.client.send_text("M116")

    def do_probe_up(self):
        if not executor_is_connected(self.executor) or self.zprobestress_controller is None:
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        self.zprobestress_controller.executor.client.send_text("M115")
