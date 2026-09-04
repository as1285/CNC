"""生产测试 → Z 轴探针：XY 校准/分中，以及 Z 向反复触发重复性。

由 ``ProductionTestModule`` 注入发送与 ``[PROBE:]`` 分发。

- 探针 XY 校准：给定治具长宽，走自动分中（``CenteringController`` /
  ``SpindleProbeCalibrationController``），算探针相对主轴的 XY 偏差
- Z 轴探针持续触发：默认 20 次来回，记每次 Z 触发值，要求极差 < 0.01mm；
  可用 M115/M116 手动升降探针

探测结果来自状态流 ``[PROBE:x,y,z,…]``，不是按钮回包。
"""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QMessageBox, QTabWidget, QVBoxLayout, QWidget

from ui.qt_widget_shims import QLabel, QLineEdit, QPushButton, QtStringVar


class ZProbePanel:
    """Z 轴探针持续触发 + 探针 XY 校准 / 自动分中 / Z 偏差。"""

    def __init__(self, host) -> None:
        """保存宿主并初始化往复次数与治具尺寸输入。"""
        self.host = host
        self.times_var = QtStringVar(value="20")
        self.jig_len_var = QtStringVar(value="50")
        self.jig_wid_var = QtStringVar(value="50")
        self.cal_len_var = QtStringVar(value="25")
        self.cal_wid_var = QtStringVar(value="25")

    def build(self, parent: QWidget) -> QWidget:
        """创建探针 XY 校准与 Z 向持续触发子页。"""
        tabs = QTabWidget(parent)
        tabs.addTab(self._build_calibrate_page(tabs), "探针XY方向的校准")
        tabs.addTab(self._build_stress_page(tabs), "Z轴探针持续触发")
        return tabs

    def _build_stress_page(self, parent: QWidget) -> QWidget:
        """创建 Z 轴探针往复触发测试页。"""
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

    def _build_calibrate_page(self, parent: QWidget) -> QWidget:
        """创建探针 XY 校准、分中与 Z 偏差页。"""
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        tip = QLabel(
            page,
            text="探针XY偏移校准（请使用长度小于30mm的治具）。"
            "先主轴探针分中得到 C1，再 X+56 换左侧探针分中得到 C2，误差 = C1.xy − C2.xy。"
            "设置 Z 偏差会读取 $35 并减去当前工件 Z 后写回。",
        )
        tip.setWordWrap(True)
        lay.addWidget(tip)
        dim = QHBoxLayout()
        dim.addWidget(QLabel(page, text="治具长度"))
        dim.addWidget(QLineEdit(page, textvariable=self.cal_len_var, width=8))
        dim.addWidget(QLabel(page, text="治具宽度"))
        dim.addWidget(QLineEdit(page, textvariable=self.cal_wid_var, width=8))
        dim.addStretch(1)
        lay.addLayout(dim)
        row = QHBoxLayout()
        row.addWidget(
            QPushButton(page, text="探针校准", command=self._calibrate_xy, compact=True)
        )
        row.addWidget(
            QPushButton(page, text="设置Z偏差", command=self._set_z_offset, compact=True)
        )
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
                command=lambda: self.host._send_simple("G21 G91 G1 Z-6 F100"),
                compact=True,
            )
        )
        row.addStretch()
        lay.addLayout(row)
        auto_dim = QHBoxLayout()
        auto_dim.addWidget(QLabel(page, text="自动分中治具长度"))
        auto_dim.addWidget(QLineEdit(page, textvariable=self.jig_len_var, width=8))
        auto_dim.addWidget(QLabel(page, text="治具宽度"))
        auto_dim.addWidget(QLineEdit(page, textvariable=self.jig_wid_var, width=8))
        auto_dim.addStretch(1)
        lay.addLayout(auto_dim)
        lay.addStretch()
        return page

    def start(self) -> None:
        """启动 Z 轴探针往复触发测试。"""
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
        """停止 Z 轴探针往复测试。"""
        ctrl = self.host._controllers.get("z_probe")
        if ctrl is not None and hasattr(ctrl, "stop"):
            ctrl.stop()
        self.host._append_log("Z轴探针测试正在停止")

    def _fixture_size(self, length_var: QtStringVar, width_var: QtStringVar) -> tuple[float, float] | None:
        """读取并校验治具长宽，非法时提示并返回 None。"""
        try:
            width = float(width_var.get())
            length = float(length_var.get())
        except ValueError:
            QMessageBox.warning(self.host.parent, "提示", "治具长度和宽度必须大于0")
            return None
        if width <= 0 or length <= 0:
            QMessageBox.warning(self.host.parent, "提示", "治具长度和宽度必须大于0")
            return None
        return width, length

    def _auto_center(self) -> None:
        """按治具尺寸启动自动分中。"""
        ctrl = self.host._controllers.get("centering")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "分中控制器未就绪")
            return
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        size = self._fixture_size(self.jig_len_var, self.jig_wid_var)
        if size is None:
            return
        width, length = size
        self.host._start_poll()
        self.host._append_log("自动分中进行中，请稍候")
        ctrl.start(width, length, repeat_count=1, mode="fixed")

    def _calibrate_xy(self) -> None:
        """启动主轴探针相对 XY 偏差校准。"""
        ctrl = self.host._controllers.get("spindle_cal")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "控制器未初始化")
            return
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        size = self._fixture_size(self.cal_len_var, self.cal_wid_var)
        if size is None:
            return
        width, length = size
        self.host._start_poll()
        self.host._append_log("探针校准进行中，请稍候")
        ctrl.start(width, length)

    def _set_z_offset(self) -> None:
        """启动探针 Z 偏差读取与写回。"""
        ctrl = self.host._controllers.get("z_probe_offset")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "控制器未初始化")
            return
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self.host._start_poll()
        self.host._append_log("正在设置探针 Z 偏差，请稍候")
        ctrl.start()

    def _work_home(self) -> None:
        """将工件坐标回零到 G54 原点。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self.host._send_simple("G53 G90 G0 Z-10")
        self.host._send_simple("G54 G90 G0 X0 Y0")
        self.host._send_simple("G54 G90 G0 Z10")
        self.host._append_log("工件回零：G53 Z-10 → G54 X0 Y0 Z10")
