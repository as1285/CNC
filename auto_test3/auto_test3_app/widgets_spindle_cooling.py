from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)
from qfluentwidgets import (InfoTextPushButton, PrimaryBorderToggleButton, TitleLabel, PrimaryPushButton,
                            LineEdit, CaptionLabel, BodyLabel)

from .clients import SerialClient
from .executor import CommandExecutor, executor_is_connected
import resource_rc


class SpindleCoolingWidget(QWidget):
    """主轴散热页：记录待测试物体边界坐标并生成加工 G-code。"""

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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.executor = None
        self._idle_timers = {}
        self._idle_buttons = {}
        layout_v = QVBoxLayout(self)
        title_label = TitleLabel("主轴散热")
        layout_v.addWidget(title_label, 0, alignment=Qt.AlignmentFlag.AlignCenter)

        coordinate_layout = QHBoxLayout()
        self.prompt_image_label = BodyLabel()
        prompt_pixmap = QPixmap(":/image/image/burn.png")
        if prompt_pixmap.isNull():
            self.prompt_image_label.setText("提示图片未加载")
            self.prompt_image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        else:
            self.prompt_image_label.setPixmap(
                prompt_pixmap.scaled(
                    260,
                    220,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        coordinate_layout.addWidget(self.prompt_image_label)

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
            label = BodyLabel(label_text)
            line_edit = LineEdit()
            line_edit.setPlaceholderText("请输入坐标值")
            setattr(self, attr_name, line_edit)
            row_layout.addWidget(label)
            row_layout.addWidget(line_edit)
            coordinate_form_layout.addLayout(row_layout)
        coordinate_layout.addLayout(coordinate_form_layout)
        layout_v.addLayout(coordinate_layout)

        idle_layout = QHBoxLayout()
        for text, speed, duration_ms in self.IDLE_TESTS:
            button = PrimaryBorderToggleButton(text)
            button.setCheckable(True)
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(
                lambda speed=speed: self._finish_idle_test(speed)
            )
            button.toggled.connect(
                lambda checked, speed=speed, duration_ms=duration_ms: (
                    self._toggle_idle_test(speed, duration_ms, checked)
                )
            )
            self._idle_buttons[speed] = button
            self._idle_timers[speed] = timer
            idle_layout.addWidget(button)
        layout_v.addLayout(idle_layout)

        work_zero_layout = QHBoxLayout()
        self.move_to_work_zero_btn = InfoTextPushButton("运行到工件零点")
        self.set_work_x_zero_btn = InfoTextPushButton("设置工件坐标x零点")
        self.set_work_y_zero_btn = InfoTextPushButton("设置工件坐标y零点")
        self.set_work_z_zero_btn = InfoTextPushButton("设置工件坐标z零点")
        self.move_to_work_zero_btn.clicked.connect(self.do_move_to_work_zero)
        self.set_work_x_zero_btn.clicked.connect(lambda: self.do_set_work_axis_zero("X"))
        self.set_work_y_zero_btn.clicked.connect(lambda: self.do_set_work_axis_zero("Y"))
        self.set_work_z_zero_btn.clicked.connect(lambda: self.do_set_work_axis_zero("Z"))
        work_zero_layout.addWidget(self.move_to_work_zero_btn)
        work_zero_layout.addWidget(self.set_work_x_zero_btn)
        work_zero_layout.addWidget(self.set_work_y_zero_btn)
        work_zero_layout.addWidget(self.set_work_z_zero_btn)
        layout_v.addLayout(work_zero_layout)

        rough_params_layout = QHBoxLayout()
        rough_params_layout.addWidget(BodyLabel("粗加工45mm，主轴转速"))
        self.rough_spindle_speed_edit = LineEdit()
        self.rough_spindle_speed_edit.setText(str(self.ROUGH_SPINDLE_SPEED))
        self.rough_spindle_speed_edit.setFixedWidth(80)
        rough_params_layout.addWidget(self.rough_spindle_speed_edit)
        rough_params_layout.addWidget(BodyLabel("转，进给速度"))
        self.rough_feed_edit = LineEdit()
        self.rough_feed_edit.setText(str(self.ROUGH_FEED))
        self.rough_feed_edit.setFixedWidth(80)
        rough_params_layout.addWidget(self.rough_feed_edit)
        rough_params_layout.addWidget(BodyLabel("mm/min，轴向切深"))
        self.rough_step_down_edit = LineEdit()
        self.rough_step_down_edit.setText(str(self.ROUGH_STEP_DOWN))
        self.rough_step_down_edit.setFixedWidth(70)
        rough_params_layout.addWidget(self.rough_step_down_edit)
        rough_params_layout.addWidget(BodyLabel("mm，径向切宽"))
        self.rough_step_over_edit = LineEdit()
        self.rough_step_over_edit.setText(str(self.ROUGH_STEP_OVER))
        self.rough_step_over_edit.setFixedWidth(70)
        rough_params_layout.addWidget(self.rough_step_over_edit)
        rough_params_layout.addWidget(BodyLabel("mm；"))
        rough_params_layout.addStretch()
        layout_v.addLayout(rough_params_layout)

        finish_params_label = BodyLabel(
            "精加工0.8mm，主轴转速20000转，进给速度600mm/min，"
            "轴向切深0.2mm，径向切宽0.6mm"
        )
        layout_v.addWidget(finish_params_label)

        self.generate_gcode_btn = PrimaryPushButton("生成G-code（可右键菜单->查看刀路->播放刀路确认）")
        self.generate_gcode_btn.clicked.connect(self.do_generate_gcode)
        layout_v.addWidget(self.generate_gcode_btn)
        self.run_gcode_btn = PrimaryPushButton("运行G-code")
        self.run_gcode_btn.clicked.connect(self.do_run_gcode)
        layout_v.addWidget(self.run_gcode_btn)
        layout_v.addStretch()

    def set_controller(self, executor: CommandExecutor | None):
        self.executor = executor
        if executor is None:
            for speed in list(self._idle_buttons):
                self._stop_idle_test(speed, update_button=True)

    def _ensure_connected(self) -> bool:
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return False
        return True

    def _toggle_idle_test(self, speed: int, duration_ms: int, checked: bool):
        if checked:
            self._start_idle_test(speed, duration_ms)
        else:
            self._stop_idle_test(speed, update_button=False)

    def _start_idle_test(self, speed: int, duration_ms: int):
        if not self._ensure_connected():
            self._set_idle_button_checked(speed, False)
            return

        for other_speed in list(self._idle_buttons):
            if other_speed != speed:
                self._stop_idle_test(other_speed, update_button=True)

        self.executor.client.send_text(f"M03 S{speed}")
        self._idle_timers[speed].start(duration_ms)

    def _finish_idle_test(self, speed: int):
        self._stop_idle_test(speed, update_button=True)

    def _stop_idle_test(self, speed: int, update_button: bool):
        timer = self._idle_timers.get(speed)
        if timer is not None and timer.isActive():
            timer.stop()

        if executor_is_connected(self.executor):
            self.executor.client.send_text("M05")

        if update_button:
            self._set_idle_button_checked(speed, False)

    def _set_idle_button_checked(self, speed: int, checked: bool):
        button:QPushButton = self._idle_buttons.get(speed)
        if button is None or button.isChecked() == checked:
            return
        button.blockSignals(True)
        button.setChecked(checked)
        button.blockSignals(False)

    def do_move_to_work_zero(self):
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
        self.executor.enqueue_list(cmds)

    def do_set_work_axis_zero(self, axis: str):
        if not self._ensure_connected():
            return
        self.executor.enqueue(f"G10 L20 P1 {axis}0")

    def _read_work_zero_position(self) -> tuple[float, float, float] | None:
        try:
            left_x = float(self.left_x_edit.text().strip())
            right_x = float(self.right_x_edit.text().strip())
            front_y = float(self.front_y_edit.text().strip())
            back_y = float(self.back_y_edit.text().strip())
            zero_z = float(self.surface_z_edit.text().strip())
        except ValueError:
            QMessageBox.warning(self, "提示", "请填写有效的左右X、前后Y和表面Z坐标")
            return None

        zero_x = (left_x + right_x) * 0.5
        zero_y = (front_y + back_y) * 0.5
        return zero_x, zero_y, zero_z

    def do_generate_gcode(self):
        try:
            left_x = float(self.left_x_edit.text().strip())
            right_x = float(self.right_x_edit.text().strip())
            front_y = float(self.front_y_edit.text().strip())
            back_y = float(self.back_y_edit.text().strip())
            surface_z = float(self.surface_z_edit.text().strip())
        except ValueError:
            QMessageBox.warning(self, "提示", "请填写有效的坐标数值")
            return

        try:
            rough_spindle_speed = int(float(self.rough_spindle_speed_edit.text().strip()))
            rough_feed = float(self.rough_feed_edit.text().strip())
            rough_step_down = float(self.rough_step_down_edit.text().strip())
            rough_step_over = float(self.rough_step_over_edit.text().strip())
        except ValueError:
            QMessageBox.warning(self, "提示", "请填写有效的粗加工参数")
            return

        if rough_spindle_speed <= 0 or rough_feed <= 0 or rough_step_down <= 0 or rough_step_over <= 0:
            QMessageBox.warning(self, "提示", "粗加工参数必须大于0")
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
            QMessageBox.warning(self, "提示", "X/Y边界不能相同")
            return

        default_path = str(Path.cwd() / "spindle_cooling.nc")
        file_path, _ = QFileDialog.getSaveFileName(
            self,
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
        QMessageBox.information(self, "提示", f"G-code文件已生成：{file_path}")

    def do_run_gcode(self):
        if not self._ensure_connected():
            return

        if not isinstance(self.executor.client, SerialClient):
            QMessageBox.warning(self, "提示", "运行G-code文件需要使用串口连接")
            return

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择G-code文件",
            str(Path.cwd()),
            "G-code Files (*.nc *.gcode *.tap *.txt);;All Files (*)",
        )
        if not file_path:
            return

        self.executor.client.send_gcode_file(file_path)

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

    def _depth_levels(self, start_z: float, target_z: float, step_down: float) -> list[float]:
        levels = []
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
        feed: int,
        safe_z: float,
    ):
        lines.append(f"G0 Z{safe_z:.3f}")
        lines.append(f"G0 X{x_min:.3f} Y{y_min:.3f}")
        lines.append(f"G1 Z{z:.3f} F300")

        y = y_min
        direction = 1
        while y <= y_max + 0.0001:
            current_y = min(y, y_max)
            target_x = x_max if direction == 1 else x_min
            lines.append(f"G1 X{target_x:.3f} Y{current_y:.3f} F{self._format_gcode_number(feed)}")
            next_y = y + step_over
            if next_y <= y_max + 0.0001:
                lines.append(f"G1 Y{min(next_y, y_max):.3f} F{self._format_gcode_number(feed)}")
            y = next_y
            direction *= -1

    def _format_gcode_number(self, value: float) -> str:
        return f"{value:g}"
