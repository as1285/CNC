"""生产测试 · Z 轴探针（从 auto_test3 ZAxisProbeWidget 迁移）。"""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QMessageBox, QTabWidget, QVBoxLayout, QWidget

from ui.qt_widget_shims import QLabel, QLineEdit, QPushButton, QtStringVar


class ZProbePanel:
    """Z 轴探针持续触发 + 自动分中（对齐打包版 auto_test3）。"""

    def __init__(self, host) -> None:
        self.host = host
        self.times_var = QtStringVar(value="20")
        self.jig_len_var = QtStringVar(value="50")
        self.jig_wid_var = QtStringVar(value="50")

    def build(self, parent: QWidget) -> QWidget:
        tabs = QTabWidget(parent)
        tabs.addTab(self._build_stress_page(tabs), "Z轴探针持续触发")
        tabs.addTab(self._build_auto_page(tabs), "自动分中")
        return tabs

    def _build_stress_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.addWidget(
            QLabel(
                page,
                text="上电做固定 Z 轴行程持续触发探针；来回测试默认 20 次，每次记录 Z 触发值。"
                "运行应无异响卡顿，丝杆无变形；20 次触发值误差小于 0.01mm。",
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
        row.addWidget(
            QPushButton(page, text="停止", command=self.stop, compact=True)
        )
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()
        return page

    def _build_auto_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        tip = QLabel(
            page,
            text="请使用长度小于 30mm 的治具。自动分中后回到固件零位。"
            "可用「下移4mm / 下移6mm」辅助确认刀具卡住高度。",
        )
        tip.setWordWrap(True)
        lay.addWidget(tip)
        dim = QHBoxLayout()
        dim.addWidget(QLabel(page, text="治具长度"))
        dim.addWidget(QLineEdit(page, textvariable=self.jig_len_var, width=8))
        dim.addWidget(QLabel(page, text="治具宽度"))
        dim.addWidget(QLineEdit(page, textvariable=self.jig_wid_var, width=8))
        dim.addStretch(1)
        lay.addLayout(dim)
        row = QHBoxLayout()
        row.addWidget(
            QPushButton(page, text="自动分中", command=self._auto_center, compact=True)
        )
        row.addWidget(
            QPushButton(page, text="工件回零", command=self._work_home, compact=True)
        )
        row.addWidget(
            QPushButton(
                page,
                text="下移4mm",
                command=lambda: self.host._send_simple("G91 G0 Z-4"),
                compact=True,
            )
        )
        row.addWidget(
            QPushButton(
                page,
                text="下移6mm",
                command=lambda: self.host._send_simple("G91 G0 Z-6"),
                compact=True,
            )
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
            times = 20
        if times <= 0:
            QMessageBox.warning(self.host.parent, "提示", "来回次数必须是正整数")
            return
        self.host._start_poll()
        self.host._append_log("开始Z轴探针往复测试")
        self.host._controllers["z_probe"].start(times)

    def stop(self) -> None:
        ctrl = self.host._controllers.get("z_probe")
        if ctrl is not None and hasattr(ctrl, "stop"):
            ctrl.stop()
        self.host._append_log("Z轴探针测试正在停止")

    def _auto_center(self) -> None:
        ctrl = self.host._controllers.get("centering")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "分中控制器未就绪")
            return
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        try:
            width = float(self.jig_wid_var.get())
            length = float(self.jig_len_var.get())
        except ValueError:
            QMessageBox.warning(self.host.parent, "提示", "治具长度和宽度必须大于0")
            return
        if width <= 0 or length <= 0:
            QMessageBox.warning(self.host.parent, "提示", "治具长度和宽度必须大于0")
            return
        self.host._start_poll()
        self.host._append_log("自动分中进行中，请稍候")
        ctrl.start(width, length, repeat_count=1, mode="fixed")

    def _work_home(self) -> None:
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self.host._send_simple("G53 G90 G0 X0 Y0 Z0")
        self.host._append_log("工件回零：G53 G90 G0 X0 Y0 Z0")
