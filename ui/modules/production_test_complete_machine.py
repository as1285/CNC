"""生产测试 · 整机联调（从 auto_test3 CompleteMachine 迁移）。"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer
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

from ui.qt_widget_shims import QLineEdit, QPushButton, QtStringVar


class CompleteMachinePanel:
    """整机子 Tab：固件/XYZ/主轴/外设开关等，由 ProductionTestModule 注入发送接口。"""

    def __init__(self, host) -> None:
        self.host = host
        self._tab_builders: dict[int, Callable[[QWidget], None]] = {}
        self._tabs: QTabWidget | None = None
        self._fan_timer: QTimer | None = None
        self._screw_timers: dict[str, QTimer] = {}

    def build(self, parent: QWidget) -> QTabWidget:
        tabs = QTabWidget(parent)
        self._tabs = tabs
        for title, builder in (
            ("固件版本", self._build_version),
            ("XYZ轴触发运行", self._build_xyz_run),
            ("主轴运行", self._build_spindle_run),
            ("主轴探针", self._build_spindle_probe),
            ("主轴风道", self._build_spindle_fan),
            ("真空吸盘", self._build_vacuum),
            ("主轴摄像头", self._build_spindle_camera),
            ("监控摄像头", self._build_monitor_camera),
            ("主轴照明灯", self._build_light),
            ("主轴喷雾", self._build_spray),
            ("排渣系统", self._build_slag_discharge),
            ("吹渣", self._build_slag_blow),
            ("刀库系统", self._build_tool_hint),
            ("净风器风扇", self._build_clean_air),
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
        self.version_label = QLabel(page, text="当前固件版本：未读取（发送 $V 后看日志/机器信息）")
        self.version_label.setWordWrap(True)
        lay.addWidget(self.version_label)
        lay.addWidget(
            QPushButton(page, text="获取固件版本 ($V)", command=lambda: self._send("$V"), compact=True),
            alignment=Qt.AlignmentFlag.AlignLeft,
        )
        lay.addStretch(1)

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

    def _build_spindle_fan(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            QPushButton(
                page,
                text="主轴风扇开（最大转速，约30s自动关）",
                command=self._fan_open_timed,
                compact=True,
            ),
            alignment=Qt.AlignmentFlag.AlignLeft,
        )
        lay.addWidget(
            QPushButton(page, text="主轴风扇关", command=self._fan_close, compact=True),
            alignment=Qt.AlignmentFlag.AlignLeft,
        )
        lay.addStretch(1)

    def _fan_open_timed(self) -> None:
        self._send("M108.100")
        if self._fan_timer is None:
            self._fan_timer = QTimer(self.host._timer_parent())
            self._fan_timer.setSingleShot(True)
            self._fan_timer.timeout.connect(lambda: self._send("M110"))
        self._fan_timer.start(30_000)

    def _fan_close(self) -> None:
        if self._fan_timer is not None and self._fan_timer.isActive():
            self._fan_timer.stop()
        self._send("M110")

    def _build_vacuum(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addLayout(
            self._btn_row(page, [("开真空吸盘", "M125"), ("关真空吸盘", "M126")])
        )
        lay.addStretch(1)

    def _build_spindle_camera(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "分中摄像头：经小屏发送 [START_TOPVIEW] / [END_TOPVIEW]。"
                "图像预览通道尚未接入本工具，请在小屏确认画面。",
            )
        )
        lay.addLayout(
            self._btn_row(
                page,
                [
                    ("打开分中摄像头", "[START_TOPVIEW]"),
                    ("关闭分中摄像头", "[END_TOPVIEW]"),
                ],
            )
        )
        lay.addStretch(1)

    def _build_monitor_camera(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "监控摄像头：发送 [START_OVERALL] / [END_OVERALL]。图像预览待接入。",
            )
        )
        lay.addLayout(
            self._btn_row(
                page,
                [
                    ("打开摄像头", "[START_OVERALL]"),
                    ("关闭摄像头", "[END_OVERALL]"),
                ],
            )
        )
        lay.addStretch(1)

    def _build_light(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(self._tip(page, "人工观察照明灯是否与按键一致，判定 OK/NG。"))
        lay.addLayout(self._btn_row(page, [("照明灯开", "M138"), ("照明灯关", "M139")]))
        lay.addStretch(1)

    def _build_spray(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addLayout(
            self._btn_row(
                page,
                [("左喷雾", "M7"), ("右喷雾", "M8"), ("喷雾关", "M9")],
            )
        )
        lay.addStretch(1)

    def _build_slag_blow(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addLayout(
            self._btn_row(
                page,
                [
                    ("左后吹渣开", "M101"),
                    ("右后吹渣开", "M104"),
                    ("左中吹渣开", "M105"),
                    ("右中吹渣开", "M106"),
                    ("摄像头吹渣开", "M109"),
                    ("吹渣关", "M107"),
                ],
            )
        )
        lay.addStretch(1)

    def _build_clean_air(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addLayout(
            self._btn_row(page, [("净风器风扇开", "M102"), ("净风器风扇关", "M103")])
        )
        lay.addStretch(1)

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

    def _build_tool_hint(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "完整刀库对刀/RFID/开合盖请使用生产测试「刀库」页。"
                "此处提供常用快捷指令。",
            )
        )
        lay.addLayout(
            self._btn_row(
                page,
                [
                    ("开门 M117", "M117"),
                    ("关门 M118", "M118"),
                    ("对刀 M124", "M124"),
                    ("松刀 M234", "M234"),
                    ("紧刀 M233", "M233"),
                    ("读刀库 $T", "$T"),
                    ("读RFID $A", "$A"),
                ],
            )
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
