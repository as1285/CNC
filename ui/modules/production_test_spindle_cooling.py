"""生产测试 → 主轴散热：空转温升，以及按工件边界生成粗/精加工 Gcode。

由 ``ProductionTestModule`` 注入 executor。

- 空转：2000rpm×10min、10000rpm×10min、48000rpm×2.5h，到时自动 M05
- 边界加工：填左右 X、前后 Y、表面 Z，生成粗铣（大切深）和精铣（留量）
  Gcode 文件，再给控制台或小屏下发做长时间散热考核

本页生成文件并启动空转计时，不解析主轴温度曲线。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton as NativePushButton,
    QVBoxLayout,
    QWidget,
)

from common.executor import CommandExecutor, executor_is_connected
from ui.qt_widget_shims import QLineEdit, QPushButton


class SpindleCoolingPanel:
    """主轴散热：空转测试 + 边界坐标生成粗/精加工 G-code。"""

    ROUGH_DEPTH = 45.0
    ROUGH_SPINDLE_SPEED = 12000
    ROUGH_FEED = 3000
    ROUGH_STEP_DOWN = 1.5
    ROUGH_STEP_OVER = 3.0
    FINISH_ALLOWANCE = 0.8
    FINISH_SPINDLE_SPEED = 20000
    FINISH_FEED = 600
    FINISH_STEP_DOWN = 0.2
    FINISH_STEP_OVER = 0.6
    IDLE_TESTS = (
        ("2000转空转10min", 2000, 10 * 60 * 1000),
        ("10000转空转10min", 10000, 10 * 60 * 1000),
        ("48000转速空转2.5h", 48000, int(2.5 * 60 * 60 * 1000)),
    )

    def __init__(self, host) -> None:
        """保存宿主并初始化空转计时与边界坐标输入。"""
        self.host = host
        self._idle_timers: dict[int, QTimer] = {}
        self._idle_buttons: dict[int, NativePushButton] = {}
        self.left_x_edit: QLineEdit | None = None
        self.right_x_edit: QLineEdit | None = None
        self.front_y_edit: QLineEdit | None = None
        self.back_y_edit: QLineEdit | None = None
        self.surface_z_edit: QLineEdit | None = None
        self.rough_spindle_speed_edit: QLineEdit | None = None
        self.rough_feed_edit: QLineEdit | None = None
        self.rough_step_down_edit: QLineEdit | None = None
        self.rough_step_over_edit: QLineEdit | None = None

    @property
    def executor(self) -> CommandExecutor | None:
        """转发宿主的指令执行器。"""
        return self.host._executor

    def build(self, parent: QWidget) -> QWidget:
        """创建主轴空转与边界加工 Gcode 页。"""
        root = QWidget(parent)
        layout_v = QVBoxLayout(root)

        title = QLabel("主轴散热")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout_v.addWidget(title)

        tip = QLabel(
            "填写工件左右 X、前后 Y、表面 Z（机台坐标），"
            "可空转预热后生成粗/精加工 G-code 并运行。"
        )
        tip.setWordWrap(True)
        layout_v.addWidget(tip)

        coordinate_form_layout = QVBoxLayout()
        fields = (
            ("物体左侧 X 值：", "left_x_edit"),
            ("物体右侧 X 值：", "right_x_edit"),
            ("物体前侧 Y 值：", "front_y_edit"),
            ("物体后侧 Y 值：", "back_y_edit"),
            ("物体表面 Z 值：", "surface_z_edit"),
        )
        for label_text, attr_name in fields:
            row_layout = QHBoxLayout()
            line_edit = QLineEdit(root)
            line_edit.setPlaceholderText("请输入坐标值")
            setattr(self, attr_name, line_edit)
            row_layout.addWidget(QLabel(label_text))
            row_layout.addWidget(line_edit)
            coordinate_form_layout.addLayout(row_layout)
        layout_v.addLayout(coordinate_form_layout)

        idle_layout = QHBoxLayout()
        for text, speed, duration_ms in self.IDLE_TESTS:
            button = NativePushButton(text, root)
            button.setCheckable(True)
            timer = QTimer(root)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda s=speed: self._finish_idle_test(s))
            button.toggled.connect(
                lambda checked, s=speed, d=duration_ms: self._toggle_idle_test(
                    s, d, checked
                )
            )
            self._idle_buttons[speed] = button
            self._idle_timers[speed] = timer
            idle_layout.addWidget(button)
        layout_v.addLayout(idle_layout)

        work_zero_layout = QHBoxLayout()
        work_zero_layout.addWidget(
            QPushButton(root, text="运行到工件零点", command=self.do_move_to_work_zero)
        )
        work_zero_layout.addWidget(
            QPushButton(
                root,
                text="设置工件坐标X零点",
                command=lambda: self.do_set_work_axis_zero("X"),
            )
        )
        work_zero_layout.addWidget(
            QPushButton(
                root,
                text="设置工件坐标Y零点",
                command=lambda: self.do_set_work_axis_zero("Y"),
            )
        )
        work_zero_layout.addWidget(
            QPushButton(
                root,
                text="设置工件坐标Z零点",
                command=lambda: self.do_set_work_axis_zero("Z"),
            )
        )
        layout_v.addLayout(work_zero_layout)

        rough_params_layout = QHBoxLayout()
        rough_params_layout.addWidget(QLabel("粗加工45mm，主轴转速"))
        self.rough_spindle_speed_edit = QLineEdit(root)
        self.rough_spindle_speed_edit.setText(str(self.ROUGH_SPINDLE_SPEED))
        self.rough_spindle_speed_edit.setFixedWidth(80)
        rough_params_layout.addWidget(self.rough_spindle_speed_edit)
        rough_params_layout.addWidget(QLabel("转，进给速度"))
        self.rough_feed_edit = QLineEdit(root)
        self.rough_feed_edit.setText(str(self.ROUGH_FEED))
        self.rough_feed_edit.setFixedWidth(80)
        rough_params_layout.addWidget(self.rough_feed_edit)
        rough_params_layout.addWidget(QLabel("mm/min，轴向切深"))
        self.rough_step_down_edit = QLineEdit(root)
        self.rough_step_down_edit.setText(str(self.ROUGH_STEP_DOWN))
        self.rough_step_down_edit.setFixedWidth(70)
        rough_params_layout.addWidget(self.rough_step_down_edit)
        rough_params_layout.addWidget(QLabel("mm，径向切宽"))
        self.rough_step_over_edit = QLineEdit(root)
        self.rough_step_over_edit.setText(str(self.ROUGH_STEP_OVER))
        self.rough_step_over_edit.setFixedWidth(70)
        rough_params_layout.addWidget(self.rough_step_over_edit)
        rough_params_layout.addWidget(QLabel("mm"))
        rough_params_layout.addStretch()
        layout_v.addLayout(rough_params_layout)

        finish_hint = QLabel(
            "精加工0.8mm，主轴转速20000转，进给速度600mm/min，"
            "轴向切深0.2mm，径向切宽0.6mm"
        )
        finish_hint.setWordWrap(True)
        finish_hint.setMinimumWidth(0)
        layout_v.addWidget(finish_hint)

        layout_v.addWidget(
            QPushButton(
                root,
                text="生成G-code",
                command=self.do_generate_gcode,
                primary=True,
            )
        )
        layout_v.addWidget(
            QPushButton(
                root,
                text="运行G-code",
                command=self.do_run_gcode,
                primary=True,
            )
        )
        layout_v.addStretch()
        return root

    def halt(self) -> None:
        """停止全部空转计时并关主轴。"""
        for speed in list(self._idle_buttons):
            self._stop_idle_test(speed, update_button=True)

    def _ensure_connected(self) -> bool:
        """确认设备已连接，否则提示并返回 False。"""
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return False
        return True

    def _toggle_idle_test(self, speed: int, duration_ms: int, checked: bool):
        """按按钮开关启动或停止指定转速空转。"""
        if checked:
            self._start_idle_test(speed, duration_ms)
        else:
            self._stop_idle_test(speed, update_button=False)

    def _start_idle_test(self, speed: int, duration_ms: int):
        """开主轴到指定转速并启动空转计时。"""
        if not self._ensure_connected():
            self._set_idle_button_checked(speed, False)
            return
        for other_speed in list(self._idle_buttons):
            if other_speed != speed:
                self._stop_idle_test(other_speed, update_button=True)
        assert self.executor is not None
        self.executor.client.send_text(f"M03 S{speed}")
        self._idle_timers[speed].start(duration_ms)
        self.host._append_log(f"主轴散热空转开始：S{speed}，时长 {duration_ms} ms")

    def _finish_idle_test(self, speed: int):
        """空转到时后停主轴并记日志。"""
        self._stop_idle_test(speed, update_button=True)
        self.host._append_log(f"主轴散热空转结束：S{speed}")

    def _stop_idle_test(self, speed: int, update_button: bool):
        """停止空转计时、发 M05，可选复位按钮。"""
        timer = self._idle_timers.get(speed)
        if timer is not None and timer.isActive():
            timer.stop()
        if executor_is_connected(self.executor):
            assert self.executor is not None
            self.executor.client.send_text("M05")
        if update_button:
            self._set_idle_button_checked(speed, False)

    def _set_idle_button_checked(self, speed: int, checked: bool):
        """无信号地设置空转按钮勾选状态。"""
        button = self._idle_buttons.get(speed)
        if button is None or button.isChecked() == checked:
            return
        button.blockSignals(True)
        button.setChecked(checked)
        button.blockSignals(False)

    def do_move_to_work_zero(self):
        """按边界中心把机床移到工件零点。"""
        if not self._ensure_connected():
            return
        zero_pos = self._read_work_zero_position()
        if zero_pos is None:
            return
        zero_x, zero_y, zero_z = zero_pos
        safe_z = zero_z + 5.0
        cmds = [
            f"G53 G90 G0 Z{safe_z:g}",
            f"G53 G90 G0 X{zero_x:g} Y{zero_y:g}",
            f"G53 G90 G0 Z{zero_z:g}",
        ]
        assert self.executor is not None
        self.executor.enqueue_list(cmds)

    def do_set_work_axis_zero(self, axis: str):
        """把当前轴位置设为工件坐标零点。"""
        if not self._ensure_connected():
            return
        assert self.executor is not None
        self.executor.enqueue(f"G10 L20 P1 {axis}0")

    def _read_work_zero_position(self) -> tuple[float, float, float] | None:
        """由左右 X、前后 Y 和表面 Z 计算工件零点。"""
        try:
            left_x = float(self.left_x_edit.text().strip())
            right_x = float(self.right_x_edit.text().strip())
            front_y = float(self.front_y_edit.text().strip())
            back_y = float(self.back_y_edit.text().strip())
            zero_z = float(self.surface_z_edit.text().strip())
        except (ValueError, AttributeError):
            QMessageBox.warning(
                self.host.parent, "提示", "请填写有效的左右X、前后Y和表面Z坐标"
            )
            return None
        zero_x = (left_x + right_x) * 0.5
        zero_y = (front_y + back_y) * 0.5
        return zero_x, zero_y, zero_z

    def do_generate_gcode(self):
        """按边界与粗加工参数生成散热 Gcode 文件。"""
        try:
            left_x = float(self.left_x_edit.text().strip())
            right_x = float(self.right_x_edit.text().strip())
            front_y = float(self.front_y_edit.text().strip())
            back_y = float(self.back_y_edit.text().strip())
            surface_z = float(self.surface_z_edit.text().strip())
        except (ValueError, AttributeError):
            QMessageBox.warning(self.host.parent, "提示", "请填写有效的坐标数值")
            return

        try:
            rough_spindle_speed = int(float(self.rough_spindle_speed_edit.text().strip()))
            rough_feed = float(self.rough_feed_edit.text().strip())
            rough_step_down = float(self.rough_step_down_edit.text().strip())
            rough_step_over = float(self.rough_step_over_edit.text().strip())
        except (ValueError, AttributeError):
            QMessageBox.warning(self.host.parent, "提示", "请填写有效的粗加工参数")
            return

        if (
            rough_spindle_speed <= 0
            or rough_feed <= 0
            or rough_step_down <= 0
            or rough_step_over <= 0
        ):
            QMessageBox.warning(self.host.parent, "提示", "粗加工参数必须大于0")
            return

        self.ROUGH_SPINDLE_SPEED = rough_spindle_speed
        self.ROUGH_FEED = rough_feed
        self.ROUGH_STEP_DOWN = rough_step_down
        self.ROUGH_STEP_OVER = rough_step_over

        machine_x_min, machine_x_max = sorted((left_x, right_x))
        machine_y_min, machine_y_max = sorted((front_y, back_y))
        work_width = machine_x_max - machine_x_min
        work_depth = machine_y_max - machine_y_min
        if work_width <= 0 or work_depth <= 0:
            QMessageBox.warning(self.host.parent, "提示", "X/Y边界不能相同")
            return

        default_path = str(Path.cwd() / "spindle_cooling.nc")
        file_path, _ = QFileDialog.getSaveFileName(
            self.host.parent,
            "保存G-code文件",
            default_path,
            "G-code Files (*.nc *.gcode *.tap);;All Files (*)",
        )
        if not file_path:
            return

        lines = self._build_spindle_cooling_gcode(
            work_width,
            work_depth,
            machine_x_min,
            machine_x_max,
            machine_y_min,
            machine_y_max,
            surface_z,
        )
        Path(file_path).write_text("\n".join(lines), encoding="utf-8")
        self.host._append_log(f"主轴散热 G-code 已生成：{file_path}")
        QMessageBox.information(self.host.parent, "提示", f"G-code文件已生成：{file_path}")

    def do_run_gcode(self):
        """复用生产测试页选择并运行 Gcode。"""
        if not self._ensure_connected():
            return
        # 复用生产测试页的 G-code 运行逻辑
        self.host._run_gcode_file()

    def _build_spindle_cooling_gcode(
        self,
        work_width: float,
        work_depth: float,
        machine_x_min: float,
        machine_x_max: float,
        machine_y_min: float,
        machine_y_max: float,
        machine_surface_z: float,
    ) -> list[str]:
        """按工件范围生成粗铣与精铣 Gcode 行。"""
        x_min = -work_width * 0.5
        x_max = work_width * 0.5
        y_min = -work_depth * 0.5
        y_max = work_depth * 0.5
        surface_z = 0.0
        safe_z = 5.0
        final_z = surface_z - self.ROUGH_DEPTH
        rough_final_z = final_z + self.FINISH_ALLOWANCE
        lines = [
            "%",
            "(Spindle cooling machining program)",
            "(Work coordinate mode: X0/Y0 at workpiece center, Z0 at surface)",
            f"(Measured machine X range: {machine_x_min:.3f} to {machine_x_max:.3f})",
            f"(Measured machine Y range: {machine_y_min:.3f} to {machine_y_max:.3f})",
            f"(Measured machine surface Z: {machine_surface_z:.3f})",
            f"(Generated work coordinate range: X{x_min:.3f} to {x_max:.3f}, Y{y_min:.3f} to {y_max:.3f})",
            f"(Rough spindle speed: {self.ROUGH_SPINDLE_SPEED} rpm)",
            f"(Rough feed: {self._format_gcode_number(self.ROUGH_FEED)} mm/min)",
            f"(Rough step down: {self._format_gcode_number(self.ROUGH_STEP_DOWN)} mm)",
            f"(Rough step over: {self._format_gcode_number(self.ROUGH_STEP_OVER)} mm)",
            "G21",
            "G90",
            "G54",
            "G17",
            f"G0 Z{safe_z:.3f}",
            f"M3 S{self.ROUGH_SPINDLE_SPEED}",
        ]

        for z in self._depth_levels(surface_z, rough_final_z, self.ROUGH_STEP_DOWN):
            lines.append(f"(Rough Z{z:.3f})")
            self._append_raster_pass(
                lines,
                x_min,
                x_max,
                y_min,
                y_max,
                z,
                self.ROUGH_STEP_OVER,
                self.ROUGH_FEED,
                safe_z,
            )

        lines.append(f"M3 S{self.FINISH_SPINDLE_SPEED}")
        for z in self._depth_levels(rough_final_z, final_z, self.FINISH_STEP_DOWN):
            lines.append(f"(Finish Z{z:.3f})")
            self._append_raster_pass(
                lines,
                x_min,
                x_max,
                y_min,
                y_max,
                z,
                self.FINISH_STEP_OVER,
                self.FINISH_FEED,
                safe_z,
            )

        lines.extend(
            [
                f"G0 Z{safe_z:.3f}",
                "M5",
                "M30",
                "%",
            ]
        )
        return lines

    def _depth_levels(
        self, start_z: float, target_z: float, step_down: float
    ) -> list[float]:
        """按切深步距生成从起点到目标的 Z 层列表。"""
        levels: list[float] = []
        z = start_z
        while z - step_down > target_z:
            z -= step_down
            levels.append(z)
        if not levels or abs(levels[-1] - target_z) > 0.0001:
            levels.append(target_z)
        return levels

    def _append_raster_pass(
        self,
        lines: list[str],
        x_min: float,
        x_max: float,
        y_min: float,
        y_max: float,
        z: float,
        step_over: float,
        feed: float,
        safe_z: float,
    ):
        """追加一层往复扫掠铣削路径。"""
        lines.append(f"G0 Z{safe_z:.3f}")
        lines.append(f"G0 X{x_min:.3f} Y{y_min:.3f}")
        lines.append(f"G1 Z{z:.3f} F300")

        y = y_min
        direction = 1
        while y <= y_max + 0.0001:
            current_y = min(y, y_max)
            target_x = x_max if direction == 1 else x_min
            lines.append(
                f"G1 X{target_x:.3f} Y{current_y:.3f} F{self._format_gcode_number(feed)}"
            )
            next_y = y + step_over
            if next_y <= y_max + 0.0001:
                lines.append(
                    f"G1 Y{min(next_y, y_max):.3f} F{self._format_gcode_number(feed)}"
                )
            y = next_y
            direction *= -1

    def _format_gcode_number(self, value: float) -> str:
        """把数值格式化为 Gcode 可用的紧凑文本。"""
        return f"{value:g}"
