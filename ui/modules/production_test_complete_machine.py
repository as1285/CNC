"""生产测试 · 整机联调（从 auto_test3 CompleteMachine 迁移）。"""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap, QTransform
from PySide6.QtWidgets import (
    QButtonGroup,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QRadioButton,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import make_scroll_text
from ui.qt_widget_shims import QLineEdit, QPushButton, QtStringVar


class _CameraFrameHub(QObject):
    """把后台 gRPC 图像帧抛回 UI 线程。"""

    frame = Signal(str, bytes)  # kind, jpeg


class CompleteMachinePanel:
    """整机子 Tab：固件/XYZ/主轴/外设开关等，由 ProductionTestModule 注入发送接口。"""

    def __init__(self, host) -> None:
        self.host = host
        self._tab_builders: dict[int, Callable[[QWidget], None]] = {}
        self._tabs: QTabWidget | None = None
        self._screw_timers: dict[str, QTimer] = {}
        self._camera_hub = _CameraFrameHub()
        self._camera_hub.frame.connect(
            self._on_camera_frame,
            Qt.ConnectionType.QueuedConnection,
        )
        self._topview_label: QLabel | None = None
        self._overall_label: QLabel | None = None
        self._camera_status: dict[str, QLabel] = {}
        self._camera_busy: set[str] = set()
        self._ensure_camera_callback()

    def build(self, parent: QWidget) -> QTabWidget:
        tabs = QTabWidget(parent)
        self._tabs = tabs
        for title, builder in (
            ("固件版本", self._build_version),
            ("XYZ轴触发运行", self._build_xyz_run),
            ("主轴运行", self._build_spindle_run),
            ("主轴探针", self._build_spindle_probe),
            ("主轴摄像头", self._build_spindle_camera),
            ("监控摄像头", self._build_monitor_camera),
            ("排渣系统", self._build_slag_discharge),
            ("开门检测霍尔", self._build_door_hall),
        ):
            page = QWidget()
            idx = tabs.addTab(page, title)
            self._tab_builders[idx] = builder
        tabs.currentChanged.connect(self._ensure_built)
        self._ensure_built(tabs.currentIndex())
        return tabs

    def _ensure_built(self, index: int) -> None:
        builder = self._tab_builders.pop(index, None)
        if builder is None:
            return
        page = self._tabs.widget(index) if self._tabs else None
        if page is None or page.layout() is not None:
            return
        builder(page)

    # ----- helpers -----

    def _send(self, cmd: str) -> None:
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        if self.host._client is not None:
            self.host._client.send_text(cmd)
        else:
            self.host.send_command_async(cmd)
        self.host._append_log(f"整机发送: {cmd}")

    def _btn_row(self, page: QWidget, items: list[tuple[str, str]]) -> QHBoxLayout:
        row = QHBoxLayout()
        for text, cmd in items:
            row.addWidget(
                QPushButton(page, text=text, command=lambda c=cmd: self._send(c), compact=True)
            )
        row.addStretch(1)
        return row

    def _tip(self, page: QWidget, text: str, *, danger: bool = False) -> QLabel:
        lab = QLabel(page, text=text)
        lab.setWordWrap(True)
        if danger:
            lab.setStyleSheet("color: #c0392b;")
        return lab

    # ----- pages -----

    def _build_version(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        self.version_label = QLabel(page, text="当前固件版本：未读取")
        self.version_label.setWordWrap(True)
        lay.addWidget(self.version_label)
        lay.addWidget(
            QPushButton(page, text="获取固件版本 ($V)", command=lambda: self._query_version(), compact=True),
            alignment=Qt.AlignmentFlag.AlignLeft,
        )
        rt_outer, self._version_result_text = make_scroll_text(
            page, height_lines=10, read_only=True, pin_scroll_top=False
        )
        lay.addWidget(rt_outer, 1)

    def _query_version(self) -> None:
        self._version_result_text.clear()
        self.host.parent._send_command_async(
            "$V",
            log_level="INFO",
            quick_debug_ui=True,
            ui_context=(self._version_result_text, False),
            clear_result=True,
        )

    def _build_xyz_run(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "上电后 X/Y/Z 原点归附，前后限位各触发一个来回；按固件逻辑与最大加速度运行。",
            )
        )
        lay.addLayout(
            self._btn_row(
                page,
                [
                    ("X轴原点复归", "$HX"),
                    ("Y轴原点复归", "$HY"),
                    ("Z轴原点复归", "$HZ"),
                ],
            )
        )

        def limit_move(x: float = 0, y: float = 0, z: float = 0) -> None:
            self._send(f"G53 G90 G1 X{x:g} Y{y:g} Z{z:g} F5000")

        lim = QHBoxLayout()
        for text, kwargs in (
            ("X撞左限位(X-300)", {"x": -300}),
            ("X撞右限位(X50)", {"x": 50}),
            ("Y撞前限位(Y50)", {"y": 50}),
            ("Y撞后限位(Y-300)", {"y": -300}),
            ("Z撞上限位(Z50)", {"x": -200, "z": 50}),
            ("Z撞下限位(Z-200)", {"x": -200, "z": -200}),
        ):
            lim.addWidget(
                QPushButton(
                    page,
                    text=text,
                    command=lambda k=kwargs: limit_move(**k),
                    compact=True,
                )
            )
        lim.addStretch(1)
        lay.addLayout(lim)
        lay.addStretch(1)

    def _build_spindle_run(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(self._tip(page, "开始前请用手拨动主轴，确认能正常转动。", danger=True))
        speed_row = QHBoxLayout()
        speed_row.addWidget(QLabel(page, text="主轴速度"))
        self.spindle_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.spindle_speed_slider.setRange(0, 18000)
        self.spindle_speed_slider.setSingleStep(100)
        self.spindle_speed_slider.setPageStep(1000)
        self.spindle_speed_slider.setValue(18000)
        self.spindle_speed_label = QLabel(page, text="18000")
        self.spindle_speed_slider.valueChanged.connect(
            lambda v: self.spindle_speed_label.setText(str(v))
        )
        speed_row.addWidget(self.spindle_speed_slider, 1)
        speed_row.addWidget(self.spindle_speed_label)
        lay.addLayout(speed_row)

        self.spindle_fwd = QRadioButton("正转", page)
        self.spindle_rev = QRadioButton("反转", page)
        self.spindle_fwd.setChecked(True)
        grp = QButtonGroup(page)
        grp.setExclusive(True)
        grp.addButton(self.spindle_fwd)
        grp.addButton(self.spindle_rev)
        btn_row = QHBoxLayout()
        btn_row.addWidget(self.spindle_fwd)
        btn_row.addWidget(self.spindle_rev)
        btn_row.addWidget(
            QPushButton(page, text="启动", command=self._spindle_start, compact=True)
        )
        btn_row.addWidget(
            QPushButton(page, text="停止转动", command=lambda: self._send("M05"), compact=True)
        )
        btn_row.addStretch(1)
        lay.addLayout(btn_row)
        lay.addStretch(1)

    def _spindle_start(self) -> None:
        speed = int(self.spindle_speed_slider.value())
        if self.spindle_fwd.isChecked():
            self._send(f"M03 S{speed}")
        else:
            self._send(f"M04 S{speed}")

    def _build_spindle_probe(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "使用定制测试块自动分中；重复分中极差标准 < 0.005mm。",
            )
        )
        lay.addWidget(
            self._tip(
                page,
                "前置：探针下移后移到物体正上方；长/宽须接近实际值。",
                danger=True,
            )
        )
        lay.addLayout(
            self._btn_row(
                page,
                [("探针下移", "M116"), ("探针上移", "M115")],
            )
        )
        dim = QHBoxLayout()
        dim.addWidget(QLabel(page, text="长度"))
        self.probe_len_var = QtStringVar(value="50")
        dim.addWidget(QLineEdit(page, textvariable=self.probe_len_var, width=8))
        dim.addWidget(QLabel(page, text="宽度"))
        self.probe_wid_var = QtStringVar(value="50")
        dim.addWidget(QLineEdit(page, textvariable=self.probe_wid_var, width=8))
        dim.addWidget(QLabel(page, text="次数"))
        self.probe_repeat = QSpinBox(page)
        self.probe_repeat.setRange(1, 50)
        self.probe_repeat.setValue(3)
        dim.addWidget(self.probe_repeat)
        dim.addStretch(1)
        lay.addLayout(dim)
        lay.addWidget(
            QPushButton(page, text="开始分中", command=self._start_centering, compact=True),
            alignment=Qt.AlignmentFlag.AlignLeft,
        )
        lay.addStretch(1)

    def _start_centering(self) -> None:
        ctrl = self.host._controllers.get("centering")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "分中控制器未就绪")
            return
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        try:
            w = float(self.probe_wid_var.get())
            h = float(self.probe_len_var.get())
        except ValueError:
            QMessageBox.warning(self.host.parent, "提示", "长/宽须为数字")
            return
        self.host._start_poll()
        ctrl.start(w, h, repeat_count=int(self.probe_repeat.value()))

    def _build_spindle_camera(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "分中摄像头（TOPVIEW）：需「小屏连接 (gRPC)」。"
                "打开后本页显示预览；TOPVIEW 画面会旋转 -90° 以匹配安装方向。",
            )
        )
        status = QLabel(page, text="状态：未打开")
        self._camera_status["TOPVIEW"] = status
        lay.addWidget(status)
        preview = QLabel(page)
        preview.setMinimumSize(QSize(480, 300))
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setStyleSheet("background:#1a1a1a; color:#aaa; border:1px solid #444;")
        preview.setText("预览区（打开后显示）")
        self._topview_label = preview
        lay.addWidget(preview, 1)
        lay.addLayout(
            self._btn_row_cmds(
                page,
                [
                    ("打开分中摄像头", lambda: self._open_camera("TOPVIEW")),
                    ("关闭分中摄像头", lambda: self._close_camera("TOPVIEW")),
                ],
            )
        )

    def _build_monitor_camera(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "监控摄像头（OVERALL）：需「小屏连接 (gRPC)」。打开后本页显示预览。",
            )
        )
        status = QLabel(page, text="状态：未打开")
        self._camera_status["OVERALL"] = status
        lay.addWidget(status)
        preview = QLabel(page)
        preview.setMinimumSize(QSize(480, 300))
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setStyleSheet("background:#1a1a1a; color:#aaa; border:1px solid #444;")
        preview.setText("预览区（打开后显示）")
        self._overall_label = preview
        lay.addWidget(preview, 1)
        lay.addLayout(
            self._btn_row_cmds(
                page,
                [
                    ("打开摄像头", lambda: self._open_camera("OVERALL")),
                    ("关闭摄像头", lambda: self._close_camera("OVERALL")),
                ],
            )
        )

    def _btn_row_cmds(
        self, page: QWidget, items: list[tuple[str, Callable[[], None]]]
    ) -> QHBoxLayout:
        row = QHBoxLayout()
        for text, cmd in items:
            row.addWidget(QPushButton(page, text=text, command=cmd, compact=True))
        row.addStretch(1)
        return row

    def _serial_comm(self):
        parent = getattr(self.host, "parent", None)
        return getattr(parent, "serial_comm", None)

    def _ensure_camera_callback(self) -> None:
        sc = self._serial_comm()
        if sc is None:
            return
        sc.set_camera_frame_callback(
            lambda kind, jpeg: self._camera_hub.frame.emit(kind, jpeg)
        )

    def _set_camera_status(self, kind: str, text: str) -> None:
        lab = self._camera_status.get(kind)
        if lab is not None:
            lab.setText(text)

    def _open_camera(self, kind: str) -> None:
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self._ensure_camera_callback()
        sc = self._serial_comm()
        if sc is None:
            QMessageBox.warning(self.host.parent, "提示", "串口模块不可用")
            return
        if kind in self._camera_busy:
            return
        self._camera_busy.add(kind)
        self._set_camera_status(kind, "状态：正在打开…")

        def worker() -> None:
            ok, msg = sc.open_camera(kind)

            def finish() -> None:
                self._camera_busy.discard(kind)
                self._set_camera_status(kind, f"状态：{msg}")
                self.host._append_log(f"摄像头 {kind}: {msg}")
                if not ok:
                    QMessageBox.warning(self.host.parent, "提示", msg)
                    return
                label = (
                    self._topview_label
                    if kind == "TOPVIEW"
                    else self._overall_label
                )
                if label is not None:
                    label.setText("等待图像流…")

            self.host.parent.run_on_ui(finish)

        threading.Thread(
            target=worker,
            daemon=True,
            name=f"CameraOpen-{kind}",
        ).start()

    def _close_camera(self, kind: str) -> None:
        sc = self._serial_comm()
        if sc is None:
            return
        if kind in self._camera_busy:
            return
        self._camera_busy.add(kind)
        self._set_camera_status(kind, "状态：正在关闭…")

        def worker() -> None:
            ok, msg = sc.close_camera(kind)

            def finish() -> None:
                self._camera_busy.discard(kind)
                self._set_camera_status(kind, f"状态：{msg}")
                self.host._append_log(f"摄像头 {kind}: {msg}")
                label = (
                    self._topview_label
                    if kind == "TOPVIEW"
                    else self._overall_label
                )
                if label is not None:
                    label.clear()
                    label.setText("预览区（已关闭）")
                if not ok:
                    QMessageBox.warning(self.host.parent, "提示", msg)

            self.host.parent.run_on_ui(finish)

        threading.Thread(
            target=worker,
            daemon=True,
            name=f"CameraClose-{kind}",
        ).start()

    def _on_camera_frame(self, kind: str, jpeg: bytes) -> None:
        label = self._topview_label if kind == "TOPVIEW" else self._overall_label
        if label is None or not jpeg:
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(jpeg) or pixmap.isNull():
            return
        if kind == "TOPVIEW":
            pixmap = pixmap.transformed(
                QTransform().rotate(-90),
                Qt.TransformationMode.SmoothTransformation,
            )
        scaled = pixmap.scaled(
            label.size() if label.width() > 40 else QSize(580, 350),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        label.setPixmap(scaled)
        self._set_camera_status(kind, f"状态：预览中（{kind}）")

    def _build_door_hall(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "先关闭防护门 → 小屏开安全模式 → 点「进入加工模式($BS)」→ 绿灯亮后开门，检查是否急停。",
            )
        )
        lay.addWidget(
            QPushButton(page, text="进入加工模式 ($BS)", command=lambda: self._send("$BS"), compact=True),
            alignment=Qt.AlignmentFlag.AlignLeft,
        )
        lay.addStretch(1)

    def _build_slag_discharge(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(self._tip(page, "排渣螺杆：先选方向再开；切换正反转前请先停止。", danger=True))

        def add_screw(title: str, key: str, pos_m: str, neg_m: str, stop_m: str, start_m: str) -> None:
            box = QGroupBox(title)
            bl = QVBoxLayout(box)
            dir_row = QHBoxLayout()
            pos = QRadioButton("正转", box)
            neg = QRadioButton("反转", box)
            pos.setChecked(True)
            g = QButtonGroup(box)
            g.addButton(pos)
            g.addButton(neg)
            dir_row.addWidget(pos)
            dir_row.addWidget(neg)
            dir_row.addStretch(1)
            bl.addLayout(dir_row)
            act = QHBoxLayout()

            def run_dir() -> None:
                self._send(pos_m if pos.isChecked() else neg_m)
                timer = self._screw_timers.get(key)
                if timer is None:
                    timer = QTimer(self.host._timer_parent())
                    timer.setSingleShot(True)
                    timer.timeout.connect(lambda m=stop_m: self._send(m))
                    self._screw_timers[key] = timer
                timer.start(60_000)

            def run_on() -> None:
                self._send(pos_m if pos.isChecked() else neg_m)
                self._send(start_m)

            def stop() -> None:
                t = self._screw_timers.get(key)
                if t is not None and t.isActive():
                    t.stop()
                self._send(stop_m)

            act.addWidget(QPushButton(box, text="开(方向+60s停)", command=run_dir, compact=True))
            act.addWidget(QPushButton(box, text="开(方向+启停码)", command=run_on, compact=True))
            act.addWidget(QPushButton(box, text="停", command=stop, compact=True))
            act.addStretch(1)
            bl.addLayout(act)
            lay.addWidget(box)

        add_screw("前螺杆", "front", "M235", "M236", "M129", "M128.100")
        add_screw("左螺杆", "left", "M237", "M238", "M131", "M130.100")
        add_screw("右螺杆", "right", "M239", "M240", "M133", "M132.100")
        lay.addStretch(1)
