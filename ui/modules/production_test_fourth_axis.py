"""生产测试 → 第四轴：按角度或转速转 A 轴，对照实际角速度做产测点检。

由 ``ProductionTestModule`` 注入发令。界面列出转速/扭矩/夹持/精度等检查项，
操作是设目标角（默认 360°）和速度（°/min 或 rpm），发 G 代码旋转，
用 ``machstate.mpos_a`` 算实际速度。

丢步往返、原理回归在外设页或一键自动化，本页是产线第四轴功能检测。
"""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from common.state import machstate
from ui.qt_widget_shims import QLabel, QLineEdit, QPushButton, QtStringVar


class FourthAxisPanel:
    """A 轴按角度/min 或 rpm 旋转，并显示实际速度。"""

    def __init__(self, host) -> None:
        """保存宿主并初始化 A 轴旋转计时与速度输入。"""
        self.host = host
        self._timer: QTimer | None = None
        self._start_angle: float | None = None
        self._finish_angle: float | None = None
        self._set_speed: float | None = None
        self._start_time: float | None = None
        self.angle_var = QtStringVar(value="360")
        self.degree_speed_var = QtStringVar(value="3600")
        self.rpm_speed_var = QtStringVar(value="20")

    def build(self, parent: QWidget) -> QWidget:
        """创建第四轴功能检测页。"""
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.addWidget(
            QLabel(page, text="第四轴功能检测"),
            alignment=Qt.AlignmentFlag.AlignCenter,
        )
        for text in (
            "1. 转速≥20RPM（5-20RPM无极调速）。",
            "2. 扭矩≥8N·m（峰值12N·m）。",
            "3. 最大夹持10kg，转速误差≤+5%。",
            "4. 旋转精度≤±0.008°；5. 轴跳动千分表测量。",
            "6. 接口接入识别≤1秒；7. 故障联动暂停识别准确。",
        ):
            tip = QLabel(page, text=text)
            tip.setWordWrap(True)
            lay.addWidget(tip)
        speed_tip = QLabel(
            page,
            text="测试提示：A轴最大速度 $113=10000，加速度 $123=850，$103=720",
        )
        speed_tip.setWordWrap(True)
        speed_tip.setObjectName("statusDanger")
        lay.addWidget(speed_tip)

        angle_row = QHBoxLayout()
        angle_row.addWidget(QLabel(page, text="旋转角度 A"))
        fa_edit = QLineEdit(page, textvariable=self.angle_var, width=20)
        fa_edit.setPlaceholderText("360 或 360*2")
        angle_row.addWidget(fa_edit)
        lay.addLayout(angle_row)

        speed_row = QHBoxLayout()
        self.degree_radio = QRadioButton(page, text="角度/min")
        self.rpm_radio = QRadioButton(page, text="rpm(转/min)")
        self.degree_radio.setChecked(True)
        group = QButtonGroup(page)
        group.addButton(self.degree_radio)
        group.addButton(self.rpm_radio)
        speed_row.addWidget(self.degree_radio)
        speed_row.addWidget(QLineEdit(page, textvariable=self.degree_speed_var, width=10))
        speed_row.addWidget(self.rpm_radio)
        speed_row.addWidget(QLineEdit(page, textvariable=self.rpm_speed_var, width=10))
        lay.addLayout(speed_row)

        run_row = QHBoxLayout()
        run_row.addWidget(
            QPushButton(
                page, text="按所选速度旋转A轴", command=self.rotate, compact=True
            )
        )
        run_row.addWidget(
            QPushButton(
                page,
                text="A轴值回零",
                command=lambda: self.host._send_simple("$HA"),
                compact=True,
            )
        )
        self.elapsed_label = QLabel(page, text="用时：--")
        self.actual_speed_label = QLabel(page, text="实际速度：--")
        run_row.addWidget(self.elapsed_label)
        run_row.addWidget(self.actual_speed_label)
        run_row.addStretch()
        lay.addLayout(run_row)
        lay.addStretch()

        self._timer = QTimer(self.host._timer_parent())
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._check_done)
        return page

    def halt(self) -> None:
        """停止旋转完成检测定时器。"""
        if self._timer is not None:
            self._timer.stop()

    @staticmethod
    def _parse_multiply(text: str) -> float:
        """解析「360」或「360*2」形式的角度/倍率文本。"""
        parts = [part.strip() for part in text.strip().split("*")]
        if not parts or any(part == "" for part in parts):
            raise ValueError("empty")
        result = 1.0
        for part in parts:
            result *= float(part)
        return result

    def rotate(self) -> None:
        """按所选速度发送 A 轴相对旋转并开始计时。"""
        if self.host._shutdown or not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        try:
            angle = self._parse_multiply(self.angle_var.get())
        except ValueError:
            QMessageBox.warning(
                self.host.parent, "提示", "请填写有效旋转角度，例如 360 或 360*2"
            )
            return
        try:
            if self.rpm_radio.isChecked():
                rpm = float(self.rpm_speed_var.get())
                speed_deg_min = rpm * 360.0
            else:
                speed_deg_min = float(self.degree_speed_var.get())
        except ValueError:
            QMessageBox.warning(self.host.parent, "提示", "请填写有效转速")
            return
        self._start_angle = machstate.mpos_a
        self._finish_angle = self._start_angle + angle
        self._set_speed = speed_deg_min
        self._start_time = time.monotonic()
        self.elapsed_label.setText("用时：计时中...")
        self.actual_speed_label.setText("实际速度：--")
        if self._timer is not None:
            self._timer.start()
        self.host._start_poll()
        self.host._send_simple(f"G91 G1 A{angle:g} F{speed_deg_min:g}")

    def _check_done(self) -> None:
        """轮询 A 轴到位后计算实际角速度与误差。"""
        if self.host._shutdown:
            self.halt()
            return
        if self._finish_angle is None or self._start_time is None:
            self.halt()
            return
        elapsed = time.monotonic() - self._start_time
        self.elapsed_label.setText(f"用时：{elapsed:.2f}s")
        if abs(machstate.mpos_a - self._finish_angle) > 0.001:
            return
        self.halt()
        self.elapsed_label.setText(f"用时：{elapsed:.2f}s")
        if elapsed > 0 and self._start_angle is not None and self._set_speed:
            actual_angle = abs(self._finish_angle - self._start_angle)
            actual_deg_min = actual_angle / elapsed * 60.0
            actual_rpm = actual_deg_min / 360.0
            speed_error = actual_deg_min - self._set_speed
            speed_error_rate = speed_error / self._set_speed * 100.0
            self.actual_speed_label.setText(
                f"实际速度：{actual_deg_min:.2f}°/min ({actual_rpm:.3f} rpm)，"
                f"误差：{speed_error:+.2f}°/min ({speed_error_rate:+.2f}%)"
            )
        self._start_angle = None
        self._finish_angle = None
        self._set_speed = None
        self._start_time = None
        if not self.host._any_test_running():
            self.host._stop_poll()
