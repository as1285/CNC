from __future__ import annotations

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QApplication,
                               QPlainTextEdit, QDialog,
                               QMessageBox, QRadioButton, QSplitter,
                               QButtonGroup, QFileDialog, QMenu,
                               QStyledItemDelegate, QStyle, QStyleOptionButton, QStyleOptionViewItem,
                               QGridLayout, QStackedWidget, QSpinBox)
from PySide6.QtCore import QModelIndex, QTimer, Qt, QObject, Signal, QDateTime, QSize, QEvent
from PySide6.QtGui import QPainter, QPixmap, QCursor, QAction, QTransform
from qfluentwidgets import (SubtitleLabel, PrimaryPushButton, SearchLineEdit, Slider, TitleLabel,
                            SwitchButton, setTheme, Theme, BodyLabel,BubbleSlider,SpinBox,
                            LineEdit, PrimaryBorderPushButton,PrimaryBorderToggleButton)

from .controllers import CenteringController
from .executor import CommandExecutor, executor_is_connected
from .state import MachineState, machstate
from .widgets_pivot_tab import PivotTabWidget
from .widgets_tool_library import DaoLlibraryWidget

class WrappedTabWidget(QWidget):
    """A small tab container whose tab buttons wrap to multiple rows."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._buttons: list[PrimaryBorderPushButton] = []
        self._min_button_width = 112

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._button_area = QWidget(self)
        self._button_layout = QGridLayout(self._button_area)
        self._button_layout.setContentsMargins(0, 0, 0, 0)
        self._button_layout.setHorizontalSpacing(6)
        self._button_layout.setVerticalSpacing(6)
        layout.addWidget(self._button_area, 0)

        self._stack = QStackedWidget(self)
        layout.addWidget(self._stack, 1)

    def addTab(self, widget: QWidget, title: str) -> int:
        index = self._stack.addWidget(widget)
        button = PrimaryBorderPushButton(title, self)
        button.setCheckable(True)
        button.setMinimumWidth(self._min_button_width)
        button.clicked.connect(lambda _checked=False, i=index: self.setCurrentIndex(i))
        self._buttons.append(button)

        if index == 0:
            button.setChecked(True)
        self._relayout_buttons()
        return index

    def setCurrentIndex(self, index: int):
        self._stack.setCurrentIndex(index)
        for i, button in enumerate(self._buttons):
            button.setChecked(i == index)

    def currentIndex(self) -> int:
        return self._stack.currentIndex()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout_buttons()

    def _relayout_buttons(self):
        while self._button_layout.count():
            item = self._button_layout.takeAt(0)
            if item.widget():
                item.widget().setParent(self._button_area)

        width = max(self._button_area.width(), self.width(), self._min_button_width)
        columns = max(1, width // self._min_button_width)
        for i, button in enumerate(self._buttons):
            self._button_layout.addWidget(button, i // columns, i % columns)


class CompleteMachine(QWidget):
    """整机联调：固件、图像、螺杆、刀库等子项 Tab 与进度信号 progress。"""

    progress = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tab = PivotTabWidget()
        layout = QVBoxLayout(self)
        layout.addWidget(self.tab)
        self._build_tabs()
        self._bind_signals()
        self.executor = None
        self.latest_image_bytes = None
        self.latest_divide_image_bytes = None
        self.waiting_version = False

        self.front_screw_timer = QTimer()
        self.front_screw_timer.setSingleShot(True)
        self.front_screw_timer.timeout.connect(self._stop_front_screw)

        self.left_screw_timer = QTimer()
        self.left_screw_timer.setSingleShot(True)
        self.left_screw_timer.timeout.connect(self._stop_left_screw)

        self.right_screw_timer = QTimer()
        self.right_screw_timer.setSingleShot(True)
        self.right_screw_timer.timeout.connect(self._stop_right_screw)

        self.fan_timer = QTimer()
        self.fan_timer.setSingleShot(True)
        self.fan_timer.timeout.connect(self._stop_fan)

    
    def set_controller(self, executor: CommandExecutor | None):
        self.executor = executor
        self.tool_library_widget.set_controller(executor)
        if executor is None:
            self.centering_controller = None
            return
        self.executor.client.signal.monitor_image_received.connect(
            self.update_camera_image
        )
        self.executor.client.signal.divide_image_received.connect(
            self.update_divide_image
        )
        self.centering_controller = CenteringController(self.executor)
        self.centering_controller.progress.connect(self.progress.emit)
    

    def _build_tabs(self):
        # ===== Tab1：三轴模组 =====
        self.validate_version_widget = QWidget()
        self.tab.addTab(self.validate_version_widget, "固件版本")
        self._build_validate_version_widget_page(self.validate_version_widget)

        self.xyz_run_widget = QWidget()
        self.tab.addTab(self.xyz_run_widget,"XYZ轴触发运行")
        self._build_xyz_run_widget_page(self.xyz_run_widget)

        self.spindle_run_widget = QWidget()
        self.tab.addTab(self.spindle_run_widget,"主轴运行")
        self._build_spindle_run_widget_page(self.spindle_run_widget)

        self.spindle_probe_widget = QWidget()
        self.tab.addTab(self.spindle_probe_widget,"主轴探针")
        self._build_spindle_probe_widget_page(self.spindle_probe_widget)


        self.spindle_fan_widget = QWidget()
        self.tab.addTab(self.spindle_fan_widget,"主轴风道")
        self._build_spindle_fan_widget_page(self.spindle_fan_widget)

        self.vacuum_suction_widget = QWidget()
        self.tab.addTab(self.vacuum_suction_widget, "真空吸盘")
        self._build_vacuum_suction_widget_page(self.vacuum_suction_widget)


        self.spindle_camera_widget = QWidget()
        self.tab.addTab(self.spindle_camera_widget,"主轴摄像头")
        self._build_spindle_camera_widget_page(self.spindle_camera_widget)

        self.monitor_camare_widget = QWidget()
        self.tab.addTab(self.monitor_camare_widget,"监控摄像头")
        self._build_monitor_camare_widget_page(self.monitor_camare_widget)


        self.spindle_light_widget = QWidget()
        self.tab.addTab(self.spindle_light_widget,"主轴照明灯")
        self._build_spindle_light_widget_page(self.spindle_light_widget)


        self.spindle_spray_widget = QWidget()
        self.tab.addTab(self.spindle_spray_widget,"主轴喷雾")
        self._build_spindle_spray_widget_page(self.spindle_spray_widget)


        self.slag_discharge_system = QWidget()
        self.tab.addTab(self.slag_discharge_system,"排渣系统")
        self._build_slag_discharge_system_page(self.slag_discharge_system)

        self.slag_blow_widget = QWidget()
        self.tab.addTab(self.slag_blow_widget, "吹渣")
        self._build_slag_blow_widget_page(self.slag_blow_widget)

        self.tool_library_widget = DaoLlibraryWidget()
        self.tool_library_widget.progress.connect(self.progress.emit)
        self.tab.addTab(self.tool_library_widget, "刀库系统")

        self.clean_air_fan_widget = QWidget()
        self.tab.addTab(self.clean_air_fan_widget,"净风器风扇")
        self._build_clean_air_fan_widget_page(self.clean_air_fan_widget)

        self.check_open_door_widget = QWidget()
        self.tab.addTab(self.check_open_door_widget,"开门检测霍尔")
        self._build_check_open_door_widget_page(self.check_open_door_widget)
    
    def _build_slag_blow_widget_page(self, slag_blow_widget):
        layout_v = QVBoxLayout(slag_blow_widget)
        self.left_rear_slag_blow_btn = PrimaryBorderPushButton("左后吹渣开")
        self.right_rear_slag_blow_btn = PrimaryBorderPushButton("右后吹渣开")
        self.left_middle_slag_blow_btn = PrimaryBorderPushButton("左中吹渣开")
        self.right_middle_slag_blow_btn = PrimaryBorderPushButton("右中吹渣开")
        self.close_slag_blow_btn = PrimaryBorderPushButton("吹渣关")
        self.camera_slag_blow_btn = PrimaryBorderPushButton("摄像头吹渣开")

        for button in (
            self.left_rear_slag_blow_btn,
            self.right_rear_slag_blow_btn,
            self.left_middle_slag_blow_btn,
            self.right_middle_slag_blow_btn,
            self.close_slag_blow_btn,
            self.camera_slag_blow_btn,
        ):
            layout_v.addWidget(button)
        layout_v.addStretch()
    
    def _send_cmd(self, cmd: str):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        self.executor.client.send_text(cmd)

    def _bind_signals(self):
        self.get_version_btn.clicked.connect(self.do_sure_version)
        self.ret_x_btn.clicked.connect(lambda: self._send_cmd("$HX"))
        self.ret_y_btn.clicked.connect(lambda: self._send_cmd("$HY"))
        self.ret_z_btn.clicked.connect(lambda: self._send_cmd("$HZ"))
        self.x_left_limit_btn.clicked.connect(lambda: self.do_xyz_limit_move(x=-300))
        self.x_right_limit_btn.clicked.connect(lambda: self.do_xyz_limit_move(x=50))
        self.y_front_limit_btn.clicked.connect(lambda: self.do_xyz_limit_move(y=50))
        self.y_rear_limit_btn.clicked.connect(lambda: self.do_xyz_limit_move(y=-300))
        self.z_up_limit_btn.clicked.connect(lambda: self.do_xyz_limit_move(x=-200, z=50))
        self.z_down_limit_btn.clicked.connect(lambda: self.do_xyz_limit_move(x=-200, z=-200))
        self.spindle_speed_slider.valueChanged.connect(self._on_spindle_speed_changed)
        self.spindle_rotate_btn.toggled.connect(self._on_spindle_direction_toggled)
        self.spindle_reverse_btn.toggled.connect(self._on_spindle_direction_toggled)
        self.spindle_stop_btn.clicked.connect(self.do_spindle_stop)
        self.light_open_btn.clicked.connect(lambda: self._send_cmd("M138"))
        self.light_close_btn.clicked.connect(lambda: self._send_cmd("M139"))
        self.fan_open_btn.clicked.connect(self.do_fan_test)
        self.vacuum_suction_open_btn.clicked.connect(lambda: self._send_cmd("M125"))
        self.vacuum_suction_close_btn.clicked.connect(lambda: self._send_cmd("M126"))
        self.spray_left_btn.clicked.connect(lambda: self._send_cmd("M7"))
        self.spray_right_btn.clicked.connect(lambda: self._send_cmd("M8"))
        self.spray_close_btn.clicked.connect(lambda: self._send_cmd("M9"))
        self.left_rear_slag_blow_btn.clicked.connect(lambda: self._send_cmd("M101"))
        self.right_rear_slag_blow_btn.clicked.connect(lambda: self._send_cmd("M104"))
        self.left_middle_slag_blow_btn.clicked.connect(lambda: self._send_cmd("M105"))
        self.right_middle_slag_blow_btn.clicked.connect(lambda: self._send_cmd("M106"))
        self.close_slag_blow_btn.clicked.connect(lambda: self._send_cmd("M107"))
        self.camera_slag_blow_btn.clicked.connect(lambda: self._send_cmd("M109"))
        # 前螺杆
        self.front_screw_run_btn.clicked.connect(self.do_front_screw_run)
        self.front_screw_run_btn2.clicked.connect(self.do_front_screw_run2)

        # 左螺杆
        self.left_screw_run_btn.clicked.connect(self.do_left_screw_run)
        self.left_screw_run_btn2.clicked.connect(self.do_left_screw_run2)

        # 右螺杆
        self.right_screw_run_btn.clicked.connect(self.do_right_screw_run)
        self.right_screw_run_btn2.clicked.connect(self.do_right_screw_run2)

        #
        self.clear_air_open_btn.clicked.connect(lambda: self._send_cmd("M102"))
        self.clear_air_close_btn.clicked.connect(lambda: self._send_cmd("M103"))
        self.camare_open_btn.clicked.connect(lambda:self.do_open_camera("OVERALL"))
        self.camare_close_btn.clicked.connect(lambda:self.do_close_camera("OVERALL"))
        self.camare_divide_equally_open_btn.clicked.connect(lambda:self.do_open_camera("TOPVIEW"))
        self.camare_divide_equally_close_btn.clicked.connect(lambda:self.do_close_camera("TOPVIEW"))
        self.run_gcode_btn.clicked.connect(lambda:self.executor.client.send_text("$BS"))
        self.front_screw_stop_btn.clicked.connect(self._stop_front_screw)
        self.left_screw_stop_btn.clicked.connect(self._stop_left_screw)
        self.right_screw_stop_btn.clicked.connect(self._stop_right_screw)
        self.fan_close_btn.clicked.connect(self._close_fan)
        self.probe_down_btn.clicked.connect(lambda: self._send_cmd("M116"))
        self.probe_up_btn.clicked.connect(lambda: self._send_cmd("M115"))
        self.divide_equally_btn.clicked.connect(self.do_divide_equally)

    def do_execute_gcode(self):
        import time
        self.executor.client.send_text("EXECUTE GCODE")
        time.sleep(0.01)
        self.executor.client.send_text("EXECUTE GCODE")
        time.sleep(0.01)
        self.executor.client.send_text("EXECUTE GCODE")
        time.sleep(0.01)
        self.executor.client.send_text("EXECUTE GCODE")


 
    def do_real_run_gcode(self):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        file, _ = QFileDialog.getOpenFileName(
            self, "选择GCode文件", ".", "*.*"
        )
        if file:
            self.executor.client.send_gcode_file(file)
            self.executor.client.send_text("EXECUTE GCODE")

    def _build_check_open_door_widget_page(self,check_open_door_widget):
        layout_v = QVBoxLayout(check_open_door_widget)
        qlabel = SubtitleLabel("测试步骤提示：先关闭防护门，然后小屏打开安全模式，再点击进入加工模式（$BS），等绿灯亮起后开启防护门，看是否急停")
        qlabel.setWordWrap(True)
        self.run_gcode_btn = PrimaryBorderPushButton("进入加工模式（$BS）")
        layout_v.addWidget(qlabel)
        layout_v.addWidget(self.run_gcode_btn)

    def _build_clean_air_fan_widget_page(self,clean_air_fan_widget):
        layout_v = QVBoxLayout(clean_air_fan_widget)
        self.clear_air_open_btn = PrimaryBorderPushButton("净风器风扇开")
        self.clear_air_close_btn = PrimaryBorderPushButton("净风器风扇关")
        layout_v.addWidget(self.clear_air_open_btn)
        layout_v.addWidget(self.clear_air_close_btn)
    
    def _build_monitor_camare_widget_page(self,clean_air_fan_widget):
        layout_h = QHBoxLayout(clean_air_fan_widget)
        self.show_camare_image = BodyLabel("显示区域")
        self.show_camare_image.hide()

        self.show_camare_image.setFixedSize(582, 352)
        self.show_camare_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout_v = QVBoxLayout()
        self.camare_open_btn = PrimaryBorderPushButton("打开摄像头")
        self.camare_close_btn = PrimaryBorderPushButton("关闭摄像头")
        layout_v.addWidget(self.camare_open_btn)
        layout_v.addWidget(self.camare_close_btn)
        layout_h.addWidget(self.show_camare_image,0)
        layout_h.addLayout(layout_v,0)

    def _build_validate_version_widget_page(self,widget):
        layout_v = QVBoxLayout(widget)

        self.current_version_label = SubtitleLabel("当前固件版本：未读取")
        self.get_version_btn = PrimaryBorderPushButton("获取固件版本")
        layout_v.addWidget(self.current_version_label)
        layout_v.addWidget(self.get_version_btn)
    
    def _build_xyz_run_widget_page(self,widget):
        layout_v = QVBoxLayout(widget)
        show_lable = SubtitleLabel("上电后要X轴/Y轴/Z轴要做原点归附，前后限位都要触发，一个来回就好了，按固件逻辑运行就好了，按最大加速度运行")
        show_lable.setWordWrap(True)
        layout_v.addWidget(show_lable)
        self.ret_x_btn=  PrimaryBorderPushButton("X轴原点复归")
        self.ret_y_btn=  PrimaryBorderPushButton("Y轴原点复归")
        self.ret_z_btn=  PrimaryBorderPushButton("Z轴原点复归")
        layout_v.addWidget(self.ret_x_btn)
        layout_v.addWidget(self.ret_y_btn)
        layout_v.addWidget(self.ret_z_btn)

        limit_row1 = QHBoxLayout()
        self.x_left_limit_btn = PrimaryBorderPushButton("X撞左限位(X-300)")
        self.x_right_limit_btn = PrimaryBorderPushButton("X撞右限位(X50)")
        self.y_front_limit_btn = PrimaryBorderPushButton("Y撞前限位(Y50)")
        self.y_rear_limit_btn = PrimaryBorderPushButton("Y撞后限位(Y-300)")
        self.z_up_limit_btn = PrimaryBorderPushButton("Z撞上限位(Z50)")
        self.z_down_limit_btn = PrimaryBorderPushButton("Z撞下限位(Z-200)")
        limit_row1.addWidget(self.x_left_limit_btn)
        limit_row1.addWidget(self.x_right_limit_btn)
        limit_row1.addWidget(self.y_front_limit_btn)
        limit_row1.addWidget(self.y_rear_limit_btn)
        limit_row1.addWidget(self.z_up_limit_btn)
        limit_row1.addWidget(self.z_down_limit_btn)
        limit_row1.addStretch()
        layout_v.addLayout(limit_row1)

        

    def do_xyz_limit_move(self, x: float = 0, y: float = 0, z: float = 0):
        self._send_cmd(f"G53 G90 G1 X{x:g} Y{y:g} Z{z:g} F5000")
    
    def _build_spindle_run_widget_page(self,spindle_run_widget):
        layout_v  = QVBoxLayout(spindle_run_widget)
        spindle_run_tip_label = SubtitleLabel("开始运行前，请用手拨动一下主轴，确认主轴能否正常转动")
        spindle_run_tip_label.setStyleSheet("color: red;")
        spindle_run_tip_label.setWordWrap(True)
        layout_v.addWidget(spindle_run_tip_label)

        speed_layout = QHBoxLayout()
        speed_layout.addWidget(BodyLabel("主轴速度"))
        self.spindle_speed_slider = BubbleSlider(Qt.Orientation.Horizontal)
        self.spindle_speed_slider.setRange(0, 18000)
        self.spindle_speed_slider.setSingleStep(100)
        self.spindle_speed_slider.setPageStep(1000)
        self.spindle_speed_slider.setValue(18000)
        self.spindle_speed_label = BodyLabel("18000")
        speed_layout.addWidget(self.spindle_speed_slider, 1)
        speed_layout.addWidget(self.spindle_speed_label)
        layout_v.addLayout(speed_layout)

        button_layout = QHBoxLayout()
        self.spindle_rotate_btn = PrimaryBorderToggleButton("正转")
        self.spindle_reverse_btn = PrimaryBorderToggleButton("反转")
        self.spindle_stop_btn = PrimaryBorderPushButton("停止转动")
        self.spindle_direction_group = QButtonGroup(spindle_run_widget)
        self.spindle_direction_group.setExclusive(True)
        self.spindle_direction_group.addButton(self.spindle_rotate_btn)
        self.spindle_direction_group.addButton(self.spindle_reverse_btn)
        self.spindle_rotate_btn.setChecked(True)
        button_layout.addWidget(self.spindle_rotate_btn)
        button_layout.addWidget(self.spindle_reverse_btn)
        button_layout.addWidget(self.spindle_stop_btn)
        button_layout.addStretch()
        layout_v.addLayout(button_layout)

    def _get_spindle_speed(self) -> int:
        return int(self.spindle_speed_slider.value())

    def _send_spindle_run_command(self):
        speed = self._get_spindle_speed()
        if self.spindle_rotate_btn.isChecked():
            self._send_cmd(f"M03 S{speed}")
        elif self.spindle_reverse_btn.isChecked():
            self._send_cmd(f"M04 S{speed}")

    def _on_spindle_speed_changed(self, value: int):
        self.spindle_speed_label.setText(str(value))
        if self.spindle_rotate_btn.isChecked() or self.spindle_reverse_btn.isChecked():
            self._send_spindle_run_command()

    def _on_spindle_direction_toggled(self, checked: bool):
        if checked:
            self._send_spindle_run_command()

    def do_spindle_stop(self):
        self._send_cmd("M05")
        self.spindle_direction_group.setExclusive(False)
        self.spindle_rotate_btn.setChecked(False)
        self.spindle_reverse_btn.setChecked(False)
        self.spindle_direction_group.setExclusive(True)


    def _build_spindle_probe_widget_page(self,spindle_probe_widget):
        layout_v = QVBoxLayout(spindle_probe_widget)
        need_label = SubtitleLabel("使用定制的测试块，固件逻辑自动分中测试，以重复分中的数据做判定标准（极差标准判定小于0.005mm）")
        need_label.setWordWrap(True)
        layout_v.addWidget(need_label)
        instruction_label = BodyLabel("前置条件： 需人为将探针下移后移动到物体正上方,填写物体的长度和宽度必须和实际值接近")
        instruction_label.setStyleSheet("color: red;")
        
        instruction_label.setWordWrap(True)
        layout_v.addWidget(instruction_label)

        self.probe_down_btn = PrimaryBorderPushButton("探针下移")
        self.probe_up_btn = PrimaryBorderPushButton("探针上移")
        layout_h1 = QHBoxLayout()
        layout_h1.addWidget(self.probe_down_btn)
        layout_h1.addWidget(self.probe_up_btn)
        layout_v.addLayout(layout_h1)

        self.length_label = BodyLabel("填写物体的长度")
        self.length_lineeidt =LineEdit()
        self.length_lineeidt.setPlaceholderText("填写物体的长度")

        self.width_lable = BodyLabel("填写物体的宽度")
        self.width_lineeidt =LineEdit()
        self.width_lineeidt.setPlaceholderText("填写物体的宽度")

        layout_h2 = QHBoxLayout()
        layout_h2.addWidget(self.length_label)
        layout_h2.addWidget(self.length_lineeidt)
        layout_h2.addStretch()
        layout_h2.addWidget(self.width_lable)
        layout_h2.addWidget(self.width_lineeidt)
        layout_v.addLayout(layout_h2)

        layout_h3 = QHBoxLayout()
        self.slow_probe_count_spin = SpinBox()
        self.slow_probe_count_spin.setRange(1, 99)
        self.slow_probe_count_spin.setValue(5)
        self.slow_probe_count_spin.setFixedWidth(150)
        layout_h3.addWidget(BodyLabel("分中次数"))
        layout_h3.addWidget(self.slow_probe_count_spin)
        self.divide_equally_btn = PrimaryBorderPushButton("开始分中")
        layout_h3.addWidget(self.divide_equally_btn)
        layout_h3.addStretch()
        layout_v.addLayout(layout_h3)
    
    def do_divide_equally(self):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        if self.centering_controller is None:
            QMessageBox.warning(self, "提示", "控制器未初始化")
            return
        try:
            self.centering_controller.start(
                float(self.width_lineeidt.text()),
                float(self.length_lineeidt.text()),
                repeat_count=self.slow_probe_count_spin.value(),
            )
        except Exception as e:
            QMessageBox.information(self, "错误", str(e))

    
    def _build_spindle_fan_widget_page(self,spindle_fan_widget):
        layout_v = QVBoxLayout(spindle_fan_widget)
        self.fan_open_btn = PrimaryBorderPushButton("主轴风扇开（最大转速）维持30s")
        self.fan_close_btn = PrimaryBorderPushButton("主轴风扇关")

        layout_v.addWidget(self.fan_open_btn)
        layout_v.addWidget(self.fan_close_btn)

    def _build_vacuum_suction_widget_page(self, vacuum_suction_widget):
        layout_v = QVBoxLayout(vacuum_suction_widget)
        self.vacuum_suction_open_btn = PrimaryBorderPushButton("开真空吸盘")
        self.vacuum_suction_close_btn = PrimaryBorderPushButton("关真空吸盘")

        layout_v.addWidget(self.vacuum_suction_open_btn)
        layout_v.addWidget(self.vacuum_suction_close_btn)
        layout_v.addStretch()

    def _build_spindle_light_widget_page(self,spindle_light_widget):
        layout_v = QVBoxLayout(spindle_light_widget)
        light_check_label = SubtitleLabel(
            "通过人工观察照明灯是否和上位机按键一致，由人工判定OK/NG。"
        )
        light_check_label.setWordWrap(True)
        self.light_open_btn = PrimaryBorderPushButton("照明灯开")
        self.light_close_btn  = PrimaryBorderPushButton("照明灯关")
        layout_v.addWidget(light_check_label)
        layout_v.addWidget(self.light_open_btn)
        layout_v.addWidget(self.light_close_btn)
    
    def _build_spindle_camera_widget_page(self,spindle_camera_widget):
        layout_h = QHBoxLayout(spindle_camera_widget)
        self.show_divide_equally_image = BodyLabel("显示区域")
        self.show_divide_equally_image.hide()
        self.show_divide_equally_image.setFixedSize(582, 352)
        self.show_divide_equally_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout_v = QVBoxLayout()
        self.camare_divide_equally_open_btn = PrimaryBorderPushButton("打开分中摄像头")
        self.camare_divide_equally_close_btn = PrimaryBorderPushButton("关闭分中摄像头")
        layout_v.addWidget(self.camare_divide_equally_open_btn)
        layout_v.addWidget(self.camare_divide_equally_close_btn)
        layout_h.addWidget(self.show_divide_equally_image,0)
        layout_h.addLayout(layout_v,0)

    def _build_spindle_spray_widget_page(self,spindle_spray_widget):
        layout_v = QVBoxLayout(spindle_spray_widget)
        self.spray_left_btn = PrimaryBorderPushButton("左喷淋开")
        self.spray_right_btn = PrimaryBorderPushButton("右喷淋开")
        self.spray_close_btn = PrimaryBorderPushButton("喷淋关闭")
        layout_v.addWidget(self.spray_left_btn)
        layout_v.addWidget(self.spray_right_btn)
        layout_v.addWidget(self.spray_close_btn)
    
    def _build_slag_discharge_system_page(self,slag_discharge_system):
        layout_v = QVBoxLayout(slag_discharge_system)
        screw_test_label = SubtitleLabel(
            "测试目的：验证螺杆轴向全跳动、电机转动顺畅性，以噪音量化对比判定是否合格。\n"
            "测试条件：空载、装配到位、固定转速、环境稳定。\n"
            "测试步骤：螺杆正转、反转各运行 1 min，记录运行噪音最大值与最小值，计算噪音极差。\n"
            "判定标准：（以标准螺杆为对照）\n"
            "1）无螺杆与内壳、限位结构的摩擦、磕碰异响；\n"
            "2）噪音无明显周期性突变，被测螺杆噪音极差 ≤ 标准螺杆噪音极差；\n"
            "合格判定：正、反转均满足以上要求，判定为合格。"
        )
        screw_test_label.setWordWrap(True)
        layout_v.addWidget(screw_test_label)

        self.front_screw_pos_radio = QRadioButton("前螺杆正转")
        self.front_screw_neg_radio = QRadioButton("前螺杆反转")
        self.front_screw_run_btn = PrimaryBorderPushButton("前螺杆转动定时1min")
        self.front_screw_run_btn2 = PrimaryBorderPushButton("前螺杆转动")
        self.front_screw_stop_btn = PrimaryBorderPushButton("前螺杆停止")

        self.front_screw_group = QButtonGroup(self)
        self.front_screw_group.addButton(self.front_screw_pos_radio)
        self.front_screw_group.addButton(self.front_screw_neg_radio)
        layout_h1 = QHBoxLayout()
        layout_h1.addWidget(self.front_screw_pos_radio)
        layout_h1.addWidget(self.front_screw_neg_radio)
        layout_h1.addWidget(self.front_screw_run_btn)
        layout_h1.addWidget(self.front_screw_run_btn2)

        layout_h1.addWidget(self.front_screw_stop_btn)

        layout_v.addLayout(layout_h1)


        self.left_screw_pos_radio = QRadioButton("左螺杆正转")
        self.left_screw_neg_radio = QRadioButton("左螺杆反转")
        self.left_screw_run_btn = PrimaryBorderPushButton("左螺杆转动定时1min")
        self.left_screw_run_btn2 = PrimaryBorderPushButton("左螺杆转动")
        self.left_screw_stop_btn = PrimaryBorderPushButton("左螺杆停止")
        self.left_screw_group = QButtonGroup(self)
        self.left_screw_group.addButton(self.left_screw_pos_radio)
        self.left_screw_group.addButton(self.left_screw_neg_radio)
        layout_h2 = QHBoxLayout()
        layout_h2.addWidget(self.left_screw_pos_radio)
        layout_h2.addWidget(self.left_screw_neg_radio)
        layout_h2.addWidget(self.left_screw_run_btn)
        layout_h2.addWidget(self.left_screw_run_btn2)

        layout_h2.addWidget(self.left_screw_stop_btn)

        layout_v.addLayout(layout_h2)

        self.right_screw_pos_radio = QRadioButton("右螺杆正转")
        self.right_screw_neg_radio = QRadioButton("右螺杆反转")
        self.right_screw_run_btn = PrimaryBorderPushButton("右螺杆转动定时1min")
        self.right_screw_run_btn2 = PrimaryBorderPushButton("右螺杆转动")
        self.right_screw_stop_btn = PrimaryBorderPushButton("右螺杆停止")

        self.right_screw_group = QButtonGroup(self)
        self.right_screw_group.addButton(self.right_screw_pos_radio)
        self.right_screw_group.addButton(self.right_screw_neg_radio)
        layout_h3 = QHBoxLayout()
        layout_h3.addWidget(self.right_screw_pos_radio)
        layout_h3.addWidget(self.right_screw_neg_radio)
        layout_h3.addWidget(self.right_screw_run_btn)
        layout_h3.addWidget(self.right_screw_run_btn2)
        layout_h3.addWidget(self.right_screw_stop_btn)
        layout_v.addLayout(layout_h3)

        switch_direction_tip_label = SubtitleLabel("当正反转切换时请先停止")
        switch_direction_tip_label.setStyleSheet("color: red;")
        layout_v.addWidget(switch_direction_tip_label)

    def do_open_camera(self, camare_type):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        if camare_type=="OVERALL":
            self.show_camare_image.show()
        elif camare_type=="TOPVIEW":
            self.show_divide_equally_image.show()
        self.executor.client.open_camera(camare_type)

    def do_close_camera(self, camera_type):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        self.executor.client.close_camera(camera_type)
        if camera_type=="OVERALL":
            self.show_camare_image.hide()
            self.latest_image_bytes = None

        elif camera_type=="TOPVIEW":
            self.show_divide_equally_image.hide()
            self.latest_divide_image_bytes = None
    
    def update_camera_image(self, image_bytes):
        """
        接收 GrpcClient 解码后的 JPEG bytes，
        显示到 self.show_camare_image
        """
        try:
            if not image_bytes:
                print("收到空图片数据")
                return
            
            # bytes -> QPixmap
            pixmap = QPixmap()
            ok = pixmap.loadFromData(image_bytes)

            if not ok or pixmap.isNull():
                print("QPixmap.loadFromData() 加载失败")
                return
            
            rotated_pixmap = pixmap.transformed(
                QTransform(),
                Qt.TransformationMode.SmoothTransformation,
            )

            # 按 BodyLabel 大小等比缩放
            scaled_pixmap = rotated_pixmap.scaled(
                QSize(580,350),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            # 显示到 BodyLabel
            self.show_camare_image.setPixmap(scaled_pixmap)
        except Exception as e:
            print("update_camera_image 异常：", e)

    def update_divide_image(self,image_bytes):
        try:
            if not image_bytes:
                print("收到空图片数据")
                return

            # bytes -> QPixmap
            pixmap = QPixmap()
            ok = pixmap.loadFromData(image_bytes)

            if not ok or pixmap.isNull():
                print("QPixmap.loadFromData() 加载失败")
                return
        
            rotated_pixmap = pixmap.transformed(
                QTransform().rotate(-90),
                Qt.TransformationMode.SmoothTransformation,
            )

            # 按 BodyLabel 大小等比缩放
            scaled_pixmap = rotated_pixmap.scaled(
                QSize(580,350),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )

            # 显示到 BodyLabel
            self.show_divide_equally_image.setPixmap(scaled_pixmap)


        except Exception as e:
            print("update_camera_image 异常：", e)
    
    def do_front_screw_run(self):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return

        if self.front_screw_pos_radio.isChecked():
            command = "M235"
        elif self.front_screw_neg_radio.isChecked():
            command = "M236"
        else:
            QMessageBox.warning(self, "提示", "请选择前螺杆转动方向")
            return

        self.executor.client.send_text(command)
        self.front_screw_timer.start(60 * 1000)
    
    def do_front_screw_run2(self):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        # ===== 第一次启动 =====
        if self.front_screw_pos_radio.isChecked():
            self.executor.client.send_text("M235")
        elif self.front_screw_neg_radio.isChecked():
            self.executor.client.send_text("M236")
        else:
            QMessageBox.warning(self, "提示", "请选择前螺杆转动方向")
            return

        # self.executor.client.send_text("M128.100")

    def _stop_front_screw(self):
        self.front_screw_timer.stop()
        if executor_is_connected(self.executor):
            self.executor.client.send_text("M129")
    
    def _stop_left_screw(self):
        self.left_screw_timer.stop()
        if executor_is_connected(self.executor):
            self.executor.client.send_text("M131")
    
    def _stop_right_screw(self):
        self.right_screw_timer.stop()
        if executor_is_connected(self.executor):
            self.executor.client.send_text("M133")
    
    def do_left_screw_run(self):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return

        if self.left_screw_pos_radio.isChecked():
            command = "M237"
        elif self.left_screw_neg_radio.isChecked():
            command = "M238"
        else:
            QMessageBox.warning(self, "提示", "请选择左螺杆转动方向")
            return

        self.executor.client.send_text(command)
        self.left_screw_timer.start(60 * 1000)
    
    def do_left_screw_run2(self):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        # ===== 第一次启动 =====
        if self.left_screw_pos_radio.isChecked():
            self.executor.client.send_text("M237")
        elif self.left_screw_neg_radio.isChecked():
            self.executor.client.send_text("M238")
        else:
            QMessageBox.warning(self, "提示", "请选择左螺杆转动方向")
            return

    def do_right_screw_run(self):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return

        if self.right_screw_pos_radio.isChecked():
            command = "M239"
        elif self.right_screw_neg_radio.isChecked():
            command = "M240"
        else:
            QMessageBox.warning(self, "提示", "请选择右螺杆转动方向")
            return

        self.executor.client.send_text(command)
        self.right_screw_timer.start(60 * 1000)
    
    def do_right_screw_run2(self):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        # ===== 第一次启动 =====
        if self.right_screw_pos_radio.isChecked():
            self.executor.client.send_text("M239")
            print("M239")
        elif self.right_screw_neg_radio.isChecked():
            self.executor.client.send_text("M240")
            print("M240")
        else:
            QMessageBox.warning(self, "提示", "请选择左螺杆转动方向")
            return

        # self.executor.client.send_text("M132.100")

    def do_fan_test(self):
        if self.fan_timer.isActive():
            self.fan_timer.start(30 * 1000)
            return

        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        # 先开启风扇
        print("M108.100")
        self.executor.client.send_text("M108.100")
        self.fan_open_btn.setEnabled(False)
        self.progress.emit("风扇已开启（30秒）")

        # 30秒后自动关闭
        self.fan_timer.start(30 * 1000)
    
    def _stop_fan(self):
        if executor_is_connected(self.executor):
            self.executor.client.send_text("M110")
        self.fan_open_btn.setEnabled(True)
        self.progress.emit("风扇已自动关闭")
    
    def _close_fan(self):
        if not hasattr(self, "executor") or not self.executor:
            return

        if self.fan_timer.isActive():
            self.fan_timer.stop()
        self.executor.client.send_text("M110")
        self.fan_open_btn.setEnabled(True)
        self.progress.emit("风扇已关闭")

    # =============================
    # 点击按钮：发送 $V
    # =============================
    def do_sure_version(self):
        if not self.executor:
            QMessageBox.warning(self, "错误", "未连接设备")
            return

        
        self.executor.client.send_text("$V")

        self.progress.emit("开始读取固件版本")
        self.waiting_version = True

    # =============================
    # 收到返回版本
    # =============================
    def on_version_result(self, main_version: str,magazine_tool_version: str,vice_version: str,spindle_end_version: str,extended_axis_version: str,vise_version: str,handwheel_version: str):
        if not self.waiting_version:
            return

        self.waiting_version = False

        self.current_version_label.setText(
            f"主控版本：{main_version}\n"
            f"刀库版本：{magazine_tool_version}\n"
            f"副控版本：{vice_version}\n"
            f"主轴端板版本：{spindle_end_version}\n"
            f"第四轴版本：{extended_axis_version}\n"
            f"电动虎钳版本：{vise_version}\n"
            f"手轮版本：{handwheel_version}"
        )
        self.progress.emit(
            f"固件版本读取完成：主控 {main_version}，刀库 {magazine_tool_version}，"
            f"副控 {vice_version}，主轴端板 {spindle_end_version}，第四轴 {extended_axis_version}，"
            f"电动虎钳 {vise_version}，手轮 {handwheel_version}"
        )
