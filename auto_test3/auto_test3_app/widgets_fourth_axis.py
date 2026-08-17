from __future__ import annotations

import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QMessageBox, QRadioButton,
                               QVBoxLayout, QWidget)
from qfluentwidgets import (BodyLabel, LineEdit, PrimaryBorderPushButton, SubtitleLabel,
                            TitleLabel)

from .executor import CommandExecutor, executor_is_connected
from .state import machstate


class FourthAxisWidget(QWidget):
    """第四轴模组：支持按角度/min或rpm控制A轴旋转。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.executor = None
        self._rotate_target_angle = None
        self._rotate_start_angle = None
        self._rotate_finish_angle = None
        self._rotate_set_speed_deg_min = None
        self._rotate_start_time = None
        self.rotate_elapsed_timer = QTimer(self)
        self.rotate_elapsed_timer.setInterval(100)
        self.rotate_elapsed_timer.timeout.connect(self._check_rotate_finished)

        layout_v = QVBoxLayout(self)
        title_label = TitleLabel("第四轴功能检测")
        layout_v.addWidget(title_label, 0, alignment=Qt.AlignmentFlag.AlignCenter)

        test_labels = (
            "1. 转速≥20RPM（5-20RPM无极调速）。",
            "2. 扭矩≥8N·m（峰值12N·m）。",
            "3. 最大夹持10kg，转速误差≤+5%。",
            "4. 旋转精度：第四轴选取5个角度，每个角度测量旋转精度得最大偏差，精度≤±0.008°。",
            "5. 第四轴轴跳动测试：第四轴固定标准测试轴跳动工具，采用千分表测量。",
            "6. 接口接入识别≤1秒，信号线接上后，是否可以正常确认接通状态。",
            "7. 故障联动暂停状态识别准确，手动别停旋转状态。",
        )
        for text in test_labels:
            label = SubtitleLabel(text)
            label.setWordWrap(True)
            layout_v.addWidget(label)

        speed_setting_tip_label = SubtitleLabel(
            "测试提示：在测试的时候需要把A轴的最大速度$113设置成10000，加速度$123设置成850"
            "$103设置成720，方法：右键菜单-->查看主控机器参数-->$103，$113，$123"
        )
        speed_setting_tip_label.setWordWrap(True)
        speed_setting_tip_label.setStyleSheet("color: red;")
        layout_v.addWidget(speed_setting_tip_label)

        angle_layout = QHBoxLayout()
        angle_layout.addWidget(BodyLabel("旋转角度 A:"))
        self.rotate_angle_edit = LineEdit()
        self.rotate_angle_edit.setPlaceholderText("填写旋转角度，支持乘号*，例如 360 或 360*2")
        angle_layout.addWidget(self.rotate_angle_edit)
        layout_v.addLayout(angle_layout)

        speed_layout = QHBoxLayout()
        self.degree_speed_radio = QRadioButton("使用角度/min")
        self.rpm_speed_radio = QRadioButton("使用rpm(转/min)")
        self.degree_speed_radio.setChecked(True)
        self.speed_group = QButtonGroup(self)
        self.speed_group.addButton(self.degree_speed_radio)
        self.speed_group.addButton(self.rpm_speed_radio)
        self.degree_speed_edit = LineEdit()
        self.degree_speed_edit.setPlaceholderText("角度/min")
        self.rpm_speed_edit = LineEdit()
        self.rpm_speed_edit.setPlaceholderText("rpm(转/min)")
        speed_layout.addWidget(self.degree_speed_radio)
        speed_layout.addWidget(self.degree_speed_edit)
        speed_layout.addWidget(self.rpm_speed_radio)
        speed_layout.addWidget(self.rpm_speed_edit)
        layout_v.addLayout(speed_layout)

        rotate_layout = QHBoxLayout()
        self.rotate_btn = PrimaryBorderPushButton("按所选速度旋转A轴")
        self.zero_a_btn = PrimaryBorderPushButton("A轴值回零")
        self.rotate_elapsed_label = BodyLabel("用时：--")
        self.rotate_actual_speed_label = BodyLabel("实际速度：--")
        rotate_layout.addWidget(self.rotate_btn)
        rotate_layout.addWidget(self.zero_a_btn)
        rotate_layout.addWidget(self.rotate_elapsed_label)
        rotate_layout.addWidget(self.rotate_actual_speed_label)
        rotate_layout.addStretch()
        layout_v.addLayout(rotate_layout)

        layout_v.addStretch()

        self._bind_signals()

    def set_controller(self, executor: CommandExecutor | None):
        self.executor = executor
        if executor is None:
            self.rotate_elapsed_timer.stop()

    def _bind_signals(self):
        self.rotate_btn.clicked.connect(self.do_rotate_axis)
        self.zero_a_btn.clicked.connect(self.do_zero_a_axis)

    def _ensure_connected(self) -> bool:
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return False
        return True

    def _send_cmd(self, cmd: str):
        if not self._ensure_connected():
            return False
        self.executor.client.send_text(cmd)
        return True

    def _parse_multiply_number(self, text: str) -> float:
        parts = [part.strip() for part in text.strip().split("*")]
        if not parts or any(part == "" for part in parts):
            raise ValueError
        result = 1.0
        for part in parts:
            result *= float(part)
        return result

    def do_rotate_axis(self):
        try:
            angle = self._parse_multiply_number(self.rotate_angle_edit.text())
        except ValueError:
            QMessageBox.warning(self, "提示", "请填写有效的旋转角度，例如 360 或 360*2")
            return

        try:
            if self.rpm_speed_radio.isChecked():
                rpm = float(self.rpm_speed_edit.text().strip())
                speed_deg_min = rpm * 360.0
            else:
                speed_deg_min = float(self.degree_speed_edit.text().strip())
        except ValueError:
            QMessageBox.warning(self, "提示", "请填写有效的转速")
            return

        if self._send_cmd(f"G91 G1 A{angle:g} F{speed_deg_min:g}"):
            self._start_rotate_timing(angle, speed_deg_min)

    def _start_rotate_timing(self, target_angle: float, set_speed_deg_min: float):
        self._rotate_target_angle = target_angle
        self._rotate_start_angle = machstate.mpos_a
        self._rotate_finish_angle = self._rotate_start_angle + target_angle
        self._rotate_set_speed_deg_min = set_speed_deg_min
        self._rotate_start_time = time.monotonic()
        self.rotate_elapsed_label.setText("用时：计时中...")
        self.rotate_actual_speed_label.setText("实际速度：--")
        self.rotate_elapsed_timer.start()

    def _check_rotate_finished(self):
        if (
            self._rotate_target_angle is None
            or self._rotate_start_angle is None
            or self._rotate_finish_angle is None
            or self._rotate_start_time is None
        ):
            self.rotate_elapsed_timer.stop()
            return

        elapsed = time.monotonic() - self._rotate_start_time
        self.rotate_elapsed_label.setText(f"用时：{elapsed:.2f}s")
        if abs(machstate.mpos_a - self._rotate_finish_angle) <= 0.001:
            self.rotate_elapsed_timer.stop()
            self.rotate_elapsed_label.setText(f"用时：{elapsed:.2f}s")
            if elapsed > 0:
                actual_angle = abs(self._rotate_finish_angle - self._rotate_start_angle)
                actual_deg_min = actual_angle / elapsed * 60.0
                actual_rpm = actual_deg_min / 360.0
                speed_error = actual_deg_min - self._rotate_set_speed_deg_min
                speed_error_rate = (
                    speed_error / self._rotate_set_speed_deg_min * 100.0
                    if self._rotate_set_speed_deg_min
                    else 0.0
                )
                self.rotate_actual_speed_label.setText(
                    f"实际速度：{actual_deg_min:.2f}°/min ({actual_rpm:.3f} rpm)，"
                    f"误差：{speed_error:+.2f}°/min ({speed_error_rate:+.2f}%)"
                )
            self._rotate_target_angle = None
            self._rotate_start_angle = None
            self._rotate_finish_angle = None
            self._rotate_set_speed_deg_min = None
            self._rotate_start_time = None

    def do_zero_a_axis(self):
        self._send_cmd("$HA")
