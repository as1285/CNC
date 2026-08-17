from numpy.char import center
import requests
from dataclasses import fields

from PySide6.QtWidgets import (QWidget, QTabWidget, QVBoxLayout, QHBoxLayout,
                               QApplication, QTableWidgetItem, QPlainTextEdit, QDialog,
                               QTableWidget, QMessageBox, QHeaderView, QRadioButton,
                               QSplitter, QButtonGroup, QCheckBox, QFileDialog,
                               QMenu, QStyledItemDelegate, QStyle, QStyleOptionButton,
                               QStyleOptionViewItem)
from PySide6.QtCore import QModelIndex, QTimer, Qt, QObject, Signal, QDateTime, QSize, QEvent
from PySide6.QtGui import QIcon
from qfluentwidgets import (SubtitleLabel, PrimaryPushButton, SearchLineEdit, TitleLabel,
                            SwitchButton, setTheme, Theme, BodyLabel,ToggleToolButton,
                            ComboBox, LineEdit)

from .config import BASE_URL as base_url
from .state import machstate


class MachineStateWindow(QDialog):
    """非模态机器状态窗口：实时展示全局 machstate 字段。"""

    FIELD_LABELS = {
        "idle_status": "空闲状态",
        "mpos_x": "机械坐标 X",
        "mpos_y": "机械坐标 Y",
        "mpos_z": "机械坐标 Z",
        "mpos_a": "机械坐标 A(第四轴)",
        "wpos_x": "工件坐标 X",
        "wpos_y": "工件坐标 Y",
        "wpos_z": "工件坐标 Z",
        "wpos_a": "工件坐标 A(第四轴)",
        "if_home_status": "回过零点状态",
        "current_knife_number": "当前刀号",
        "current_speed": "当前进给速度",
        "spindle_speed": "主轴转速",
        "spindle_status": "主轴状态",
        "current_workpiece_coordinates": "当前工件坐标系",
        "spindle_temperature": "主轴温度",
        "laser_ranging_value": "激光测距值",
        "spindle_override": "主轴倍率",
        "feed_override": "进给倍率",
        "fan_speed_percentage": "风扇速度百分比",
        "front_screw_percentage": "前排渣速度百分比",
        "left_screw_percentage": "左排渣速度百分比",
        "right_screw_percentage": "右排渣速度百分比",
        "Bf": "规划与串口缓存区大小",
        "FS": "实际进给与主轴速度",
        "current_run_line": "当前执行行号",
        "left_water_status": "左水箱状态",
        "right_water_status": "右水箱状态",
        "run_gcode_status": "G-code 执行状态",
        "laser_ranging_status": "激光测距状态",
        "protect_door": "防护门状态",
        "light_lamp": "照明灯状态",
        "air_filtration": "空气过滤状态",
        "spindle_fan_status": "主轴风扇状态",
        "suction_cup_status": "真空吸盘状态",
        "knife_magazine_orientation": "刀库安装方向",
        "brush_status": "毛刷接入",
        "handwheel": "手轮接入",
        "sub_controller": "副控制器接入",
        "fourth_axis": "第四轴接入",
        "electric_vise": "电动虎钳接入",
        "spindle_end_plate": "主轴末端板接入",
        "rfid_communication": "RFID通信接入",
        "laser_device": "激光器接入",
        "knife_magazine": "刀库接入",
        "front_screw_motor_switch": "前排渣电机开关",
        "left_screw_motor_switch": "左排渣电机开关",
        "right_screw_motor_switch": "右排渣电机开关",
        "front_screw_motor_status": "前排渣电机状态",
        "left_screw_motor_status": "左排渣电机状态",
        "right_screw_motor_status": "右排渣电机状态",
        "communication_reset_status": "通信重置状态",
        "knife_magazine_servo_status": "刀库舵机状态",
        "drawbar_spindle_status": "拉刀主轴状态",
        "probe_lift_status": "探针升缩状态",
        "cooling_spray_status": "冷却喷出状态",
        "slag_blow_nozzle_status": "吹渣气嘴状态",
        "safety_mode": "安全模式",
        "slag_discharge_door_sensor": "排渣门传感器",
        "slag_discharge_pipe_sensor": "排渣管道传感器",
        "external_eeprom_exists": "外部EEPROM 接入",
        "engraving_laser_exists": "雕刻激光器接入",
        "vise_clamp_status": "虎钳加紧状态",
        "vise_motor_alarm": "虎钳电机报警",
        "inverter_communication_status": "变频器通信状态",
    }

    VALUE_MEANINGS = {
        "idle_status": {"Ready": "空闲", 
                "Alarm": "警告",
                "Pause": "暂停",
                "Moving": "移动中",
                "Homing": "回零中",
                },
        "spindle_status": {3: "正转", 4: "反转", 5: "停止"},
        "left_water_status": {0: "没水", 1: "有水"},
        "right_water_status": {0: "没水", 1: "有水"},
        "run_gcode_status": {0: "未执行 G-code", 1: "正在执行 G-code"},
        "laser_ranging_status": {0: "无激光测距", 1: "有激光测距"},
        "protect_door": {0: "关", 1: "开"},
        "light_lamp": {0: "关", 1: "开"},
        "air_filtration": {0: "关", 1: "开"},
        "spindle_fan_status": {0: "关", 1: "开"},
        "suction_cup_status": {0: "关", 1: "开"},
        "knife_magazine_orientation": {0: "横向", 1: "纵向"},
        "brush_status": {0: "无", 1: "有"},
        "handwheel": {0: "无", 1: "有"},
        "sub_controller": {0: "无", 1: "有"},
        "fourth_axis": {0: "无", 1: "有"},
        "electric_vise": {0: "无", 1: "有"},
        "spindle_end_plate": {0: "无", 1: "有"},
        "rfid_communication": {0: "无", 1: "有"},
        "laser_device": {0: "无", 1: "有"},
        "knife_magazine": {0: "无", 1: "有"},
        "front_screw_motor_switch": {0: "关闭", 1: "正转", 2: "反转"},
        "left_screw_motor_switch": {0: "关闭", 1: "正转", 2: "反转"},
        "right_screw_motor_switch": {0: "关闭", 1: "正转", 2: "反转"},
        "front_screw_motor_status": {0: "正常", 1: "异常"},
        "left_screw_motor_status": {0: "正常", 1: "异常"},
        "right_screw_motor_status": {0: "正常", 1: "异常"},
        "communication_reset_status": {0: "无需重置", 1: "需要重置"},
        "knife_magazine_servo_status": {0: "关", 1: "开", 2: "中间", 3: "正在运动"},
        "drawbar_spindle_status": {0: "松", 1: "紧", 2: "中间", 3: "正在运动"},
        "probe_lift_status": {0: "升", 1: "降", 2: "中间", 3: "正在运动"},
        "cooling_spray_status": {0: "关", 1: "左", 2: "右"},
        "slag_blow_nozzle_status": {
            0: "关",
            1: "左后",
            2: "右后",
            3: "左中",
            4: "右中",
            5: "摄像头吹渣",
        },
        "safety_mode": {0: "关闭", 1: "打开"},
        "slag_discharge_door_sensor": {0: "关闭", 1: "打开"},
        "slag_discharge_pipe_sensor": {0: "断开", 1: "连接"},
        "external_eeprom_exists": {0: "无", 1: "有"},
        "engraving_laser_exists": {0: "无", 1: "有"},
        "vise_clamp_status": {0: "松开", 1: "夹紧",2:"堵转",3:"静止"},
        "vise_motor_alarm": {0: "未报警", 1: "报警"},
        "inverter_communication_status": {0: "正常", 1: "异常"},
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setModal(False)
        self.setWindowTitle("机器状态")
        self.resize(300, 720)

        layout = QVBoxLayout(self)
        self.filter_edit = LineEdit()
        self.filter_edit.setPlaceholderText("输入关键字后按回车筛选")
        self.filter_edit.returnPressed.connect(self._apply_row_filter)

        layout_h = QHBoxLayout()
        layout.addWidget(self.filter_edit)
        
        layout.addLayout(layout_h)

        self.connect_btn = ToggleToolButton()
        self.connect_btn.setIcon(QIcon(":logo/image/connected.png"))
        self.connect_btn.setToolTip("接入查看")
        layout_h.addWidget(self.connect_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.biotech_btn = ToggleToolButton()
        self.biotech_btn.setIcon(QIcon(":logo/image/biotech.png"))
        self.biotech_btn.setToolTip("排渣")
        layout_h.addWidget(self.biotech_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.drill_btn = ToggleToolButton()
        self.drill_btn.setIcon(QIcon(":logo/image/drill.png"))
        self.drill_btn.setToolTip("主轴")
        layout_h.addWidget(self.drill_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.pliers_btn = ToggleToolButton()
        self.pliers_btn.setIcon(QIcon(":logo/image/pliers.png"))
        self.pliers_btn.setToolTip("虎钳")
        layout_h.addWidget(self.pliers_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.axis_btn = ToggleToolButton()
        self.axis_btn.setIcon(QIcon(":logo/image/a-axis.png"))
        self.axis_btn.setToolTip("第四轴")
        layout_h.addWidget(self.axis_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.water_tank_btn = ToggleToolButton()
        self.water_tank_btn.setIcon(QIcon(":logo/image/water-tank.png"))
        self.water_tank_btn.setToolTip("水箱")
        layout_h.addWidget(self.water_tank_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._quick_filter_buttons = (
            self.connect_btn,
            self.biotech_btn,
            self.drill_btn,
            self.pliers_btn,
            self.axis_btn
        )
        for btn, keyword in (
            (self.connect_btn, "接入"),
            (self.biotech_btn, "排渣"),
            (self.drill_btn, "主轴"),
            (self.pliers_btn, "虎钳"),
            (self.axis_btn, "第四轴"),
            (self.water_tank_btn, "水箱"),
        ):
            btn.clicked.connect(
                lambda checked=False, b=btn, k=keyword: self._on_quick_filter_clicked(b, k)
            )

        self.table = QTableWidget()
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(["字段", "当前值", "含义"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        layout.addWidget(self.table)

        self._state_fields = list(fields(type(machstate)))
        self._filter_keyword = ""
        self.table.setRowCount(len(self._state_fields))
        for row, field in enumerate(self._state_fields):
            self.table.setItem(row, 0, QTableWidgetItem(self._label_for(field.name)))
            self.table.setItem(row, 1, QTableWidgetItem(""))
            self.table.setItem(row, 2, QTableWidgetItem(""))

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(300)
        self.refresh_timer.timeout.connect(self.refresh_state)
        self.refresh_state()
        self.refresh_timer.start()
    
    def _on_quick_filter_clicked(self, source_btn: ToggleToolButton, keyword: str):
        if source_btn.isChecked():
            for btn in self._quick_filter_buttons:
                if btn is not source_btn:
                    btn.blockSignals(True)
                    btn.setChecked(False)
                    btn.blockSignals(False)
            self.filter_edit.setText(keyword)
            self._apply_row_filter()
        else:
            self.filter_edit.clear()
            self._apply_row_filter()

    def refresh_state(self):
        for row, field in enumerate(self._state_fields):
            value = getattr(machstate, field.name, "")
            text = str(value)
            meaning = self._meaning_for(field.name, value)
            self._set_cell_text(row, 1, text)
            self._set_cell_text(row, 2, meaning)
        self._apply_row_filter()

    def _apply_row_filter(self):
        self._filter_keyword = self.filter_edit.text().strip().lower()
        for row, field in enumerate(self._state_fields):
            if not self._filter_keyword:
                self.table.setRowHidden(row, False)
                continue

            label = self._label_for(field.name)
            value_item = self.table.item(row, 1)
            meaning_item = self.table.item(row, 2)
            value = value_item.text() if value_item else ""
            meaning = meaning_item.text() if meaning_item else ""
            haystack = f"{label} {value} {meaning} {field.name}".lower()
            self.table.setRowHidden(row, self._filter_keyword not in haystack)

    def _label_for(self, field_name: str) -> str:
        return self.FIELD_LABELS.get(field_name, field_name)

    def _meaning_for(self, field_name: str, value) -> str:
        meaning_map = self.VALUE_MEANINGS.get(field_name)
        if meaning_map is not None:
            return meaning_map.get(value, "未知")
        if field_name.startswith(("mpos_", "wpos_")):
            return "mm"
        if field_name == "current_knife_number":
            return f"T{value}"
        if field_name == "current_speed":
            return "mm/min"
        if field_name == "spindle_speed":
            return "rpm"
        if field_name == "current_workpiece_coordinates":
            return f"G{value}" if value else "未解析"
        if field_name == "spindle_temperature":
            return "°C"
        if field_name == "laser_ranging_value":
            return "mm"
        if field_name in ("spindle_override", "feed_override") or field_name.endswith(
            "_percentage"
        ):
            return "%"
        if field_name == "current_run_line":
            return "G-code 行号"
        if field_name == "FS":
            return "设备原始 FS 字段"
        return ""

    def _set_cell_text(self, row: int, col: int, text: str):
        item = self.table.item(row, col)
        if item is None:
            self.table.setItem(row, col, QTableWidgetItem(text))
        elif item.text() != text:
            item.setText(text)

    def closeEvent(self, event):
        self.refresh_timer.stop()
        super().closeEvent(event)


class MachineParamsWindow(QDialog):
    """非模态主控机器参数窗口：展示 $$ 返回的 $xx=xx 参数。"""

    param_change_requested = Signal(int, str)

    DESCRIPTION_MIN_WIDTH = 360
    DESCRIPTION_MAX_WIDTH = 560
    VALUE_MIN_WIDTH = 64
    WINDOW_MIN_WIDTH = 460

    PARAM_LABELS = {
        0: "步进脉冲时间(us，不得低于3微秒，推荐10微秒)",
        1: "步进空闲延时(毫秒)",
        2: "步进脉冲颠倒(颠倒脉冲)",
        3: "方向颠倒接口",
        4: "步进使能翻转",
        5: "限位引脚翻转",
        6: "探测引脚翻转",
        10: "状态报告",
        11: "节点偏差",
        12: "圆弧公差",
        13: "位置坐标单位设置",
        20: "启用软限位，超出限制后报警",
        21: "启用硬限位，触发后停止运动并报警",
        22: "归为使能位",
        23: "复位方向翻转",
        24: "复位寻找速度(高进给寻找限位后，再以慢速度移动到零点；此参数为慢速度)",
        25: "复位给进速度",
        26: "复位消抖(毫秒，5-25毫秒最好)",
        27: "复位返回行程",
        30: "最大主轴转速，rpm",
        31: "最小主轴转速，rpm",
        32: "激光模式",
        33: "探针主轴x偏移",
        34: "探针主轴y偏移",
        35: "探针主轴z偏移",
        36: "探针下移补充步数",
        37: "RIFD与刀具y轴偏移距离",
        38: "是否自动开启风扇",
        39: "是否自动开启吹渣",
        40: "RIFD摆臂摆入补偿步数",
        41: "RIFD摆臂摆出补偿步数",
        42: "自动老化开启",
        43: "rfid读取次数",
        44: "rfid读取阈值",
        45: "rfid左右读取距离",
        46: "rfid功率",
        47: "是否打开log输出",
        48: "指示灯亮度",
        49: "启用安全门防护模式",
        50:"是否启用A轴角度限制[0-360]",
        100: "X轴多少脉冲一毫米",
        101: "Y轴多少脉冲一毫米",
        102: "Z轴多少脉冲一毫米",
        103: "A轴多少脉冲一度",
        110: "X轴最大速度(mm/分钟)(这也是G0的进给速度)",
        111: "Y轴最大速度(mm/分钟)",
        112: "Z轴最大速度(mm/分钟)",
        113: "A轴的最大速度",
        120: "X轴的加速度(mm/平方秒)",
        121: "Y轴的加速度",
        122: "Z轴的加速度",
        123: "A轴的加速度",
        130: "X轴的最大行程",
        131: "Y轴的最大行程",
        132: "Z轴的最大行程",
        133: "A轴的最大行程",
        200: "当前刀号",
        201: "刀长",
        202: "对刀时Z值",
        210: "刀库竖着：1号刀X坐标",
        211: "刀库竖着：1号刀Y坐标",
        212: "刀库竖着：1号刀Z坐标",
        213: "刀库竖着：2号刀X坐标",
        214: "刀库竖着：2号刀Y坐标",
        215: "刀库竖着：2号刀Z坐标",
        216: "刀库竖着：3号刀X坐标",
        217: "刀库竖着：3号刀Y坐标",
        218: "刀库竖着：3号刀Z坐标",
        219: "刀库竖着：4号刀X坐标",
        220: "刀库竖着：4号刀Y坐标",
        221: "刀库竖着：4号刀Z坐标",
        222: "刀库竖着：5号刀X坐标",
        223: "刀库竖着：5号刀Y坐标",
        224: "刀库竖着：5号刀Z坐标",
        225: "刀库竖着：对刀仪X坐标",
        226: "刀库竖着：对刀仪Y坐标",
        227: "刀库竖着：对刀仪Z坐标",
        228: "刀库横着：1号刀X坐标",
        229: "刀库横着：1号刀Y坐标",
        230: "刀库横着：1号刀Z坐标",
        231: "刀库横着：2号刀X坐标",
        232: "刀库横着：2号刀Y坐标",
        233: "刀库横着：2号刀Z坐标",
        234: "刀库横着：3号刀X坐标",
        235: "刀库横着：3号刀Y坐标",
        236: "刀库横着：3号刀Z坐标",
        237: "刀库横着：4号刀X坐标",
        238: "刀库横着：4号刀Y坐标",
        239: "刀库横着：4号刀Z坐标",
        240: "刀库横着：5号刀X坐标",
        241: "刀库横着：5号刀Y坐标",
        242: "刀库横着：5号刀Z坐标",
        243: "刀库横着：对刀仪X坐标",
        244: "刀库横着：对刀仪Y坐标",
        245: "刀库横着：对刀仪Z坐标",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setModal(False)
        self.setWindowTitle("主控机器参数")
        self.resize(760, 720)

        layout = QVBoxLayout(self)
        self.table = QTableWidget()
        self.table.setColumnCount(2)
        self.table.setHorizontalHeaderLabels(["参数说明", "值"])
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.setEditTriggers(
            QTableWidget.EditTrigger.DoubleClicked
            | QTableWidget.EditTrigger.EditKeyPressed
            | QTableWidget.EditTrigger.SelectedClicked
        )
        self.table.setAlternatingRowColors(True)
        layout.addWidget(self.table)

        self._row_by_param = {}
        self._param_by_row = {}
        self._updating_params = False
        for param in self.PARAM_LABELS:
            self._ensure_row(param)
        self.table.itemChanged.connect(self._on_item_changed)

    def clear_values(self):
        self._updating_params = True
        for row in range(self.table.rowCount()):
            self._set_value_item(row, "")
        self._updating_params = False
        self._adjust_table_width_to_values()

    def update_params(self, values: dict[int, str]):
        self._updating_params = True
        for param, value in values.items():
            row = self._ensure_row(param)
            self._set_value_item(row, value)
        self._updating_params = False
        self._adjust_table_width_to_values()

    def _ensure_row(self, param: int) -> int:
        if param in self._row_by_param:
            return self._row_by_param[param]

        row = self.table.rowCount()
        self.table.insertRow(row)
        label = self.PARAM_LABELS.get(param, "未知参数")
        label_item = QTableWidgetItem(f"${param} {label}")
        label_item.setFlags(label_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(row, 0, label_item)
        self._set_value_item(row, "")
        self._row_by_param[param] = row
        self._param_by_row[row] = param
        return row

    def _set_value_item(self, row: int, value: str):
        item = self.table.item(row, 1)
        if item is None:
            item = QTableWidgetItem(str(value))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 1, item)
        else:
            item.setText(str(value))

    def _on_item_changed(self, item: QTableWidgetItem):
        if self._updating_params or item.column() != 1:
            return

        param = self._param_by_row.get(item.row())
        if param is None:
            return

        value = item.text().strip()
        if not value:
            return

        if item.text() != value:
            self._updating_params = True
            item.setText(value)
            self._updating_params = False
        self._adjust_table_width_to_values()
        self.param_change_requested.emit(param, value)

    def _adjust_table_width_to_values(self):
        self.table.resizeColumnToContents(1)

        header = self.table.horizontalHeader()
        value_width = max(
            self.table.columnWidth(1),
            header.sectionSizeHint(1),
            self.VALUE_MIN_WIDTH,
        )
        description_width = min(
            max(self.table.sizeHintForColumn(0), self.DESCRIPTION_MIN_WIDTH),
            self.DESCRIPTION_MAX_WIDTH,
        )

        margins = self.layout().contentsMargins()
        extra_width = (
            self.table.verticalHeader().width()
            + self.table.verticalScrollBar().sizeHint().width()
            + self.table.frameWidth() * 2
            + margins.left()
            + margins.right()
            + 24
        )
        target_width = max(
            self.WINDOW_MIN_WIDTH,
            description_width + value_width + extra_width,
        )
        screen = QApplication.primaryScreen()
        if screen is not None:
            target_width = min(
                target_width,
                screen.availableGeometry().width() - 80,
            )

        if abs(self.width() - target_width) > 8:
            self.resize(target_width, self.height())

class SubmitResultwindow(QDialog):
    """填写 SN/模组/项目等并 POST 到 base_url 提交测试结果。"""

    def __init__(self,parent=None):
        super().__init__(parent)
        self.setModal(True)
        self.setWindowTitle("测试结果填写")
        self.setFixedSize(600, 300)

        layout_v = QVBoxLayout()

        sn_lable = BodyLabel("SN:")
        self.sn_lineedit = LineEdit()

        h_layout = QHBoxLayout()
        h_layout.addWidget(sn_lable)
        h_layout.addWidget(self.sn_lineedit)

        module_lable = BodyLabel("模组:")
        self.module_combobox = ComboBox()
        self.module_combobox.addItems(["三轴模组","刀库模组","手轮模组","第四轴","电动虎钳","Z轴探针组件","打刀组件","水箱组件","整机"])
        self.module_combobox.currentTextChanged.connect(self.do_module_changed)

        project_label = BodyLabel("测试项目")
        self.project_combobox  = ComboBox()
        self.project_combobox.addItems(["三轴模组测试","XYZ精度测试","回程间隙测试","回零精度测试"])

        h2_layout = QHBoxLayout()
        h2_layout.addWidget(module_lable)
        h2_layout.addWidget(self.module_combobox)
        h2_layout.addWidget(project_label)
        h2_layout.addWidget(self.project_combobox,1)

        result_label = BodyLabel("结果：")
        self.result_combobox = ComboBox()
        self.result_combobox.addItems(["Pass","Fail"])

        h3_layout = QHBoxLayout()
        h3_layout.addWidget(result_label)
        h3_layout.addWidget(self.result_combobox)
        h3_layout.addStretch()

        remark_label = BodyLabel("备注:")
        self.remark_plaintext = QPlainTextEdit()

        h4_layout = QHBoxLayout()
        h4_layout.addWidget(remark_label,0,Qt.AlignmentFlag.AlignTop)
        h4_layout.addWidget(self.remark_plaintext)

        self.submit_btn = PrimaryPushButton("提交")
        self.submit_btn.clicked.connect(self.do_submit_result)


        layout_v.addLayout(h_layout)
        layout_v.addLayout(h2_layout)
        layout_v.addLayout(h3_layout)
        layout_v.addLayout(h4_layout)
        layout_v.addWidget(self.submit_btn,0,Qt.AlignmentFlag.AlignRight)
        
        layout_v.addStretch()
        self.setLayout(layout_v)

    def do_module_changed(self,module):
        if module=="三轴模组":
            self.project_combobox.clear()
            self.project_combobox.addItems(["三轴模组测试","XYZ精度测试","回程间隙测试","回零精度测试"])
        elif module=="刀库模组":
            self.project_combobox.clear()
            self.project_combobox.addItems(["对刀/开合盖组合测试","RFID芯片读取测试","灯带状态检测"])

        elif module=="手轮模组":
            self.project_combobox.clear()
            self.project_combobox.addItems(["按钮检测","旋钮的操作测试和精度测试"])

        elif module=="第四轴":
            self.project_combobox.clear()
            self.project_combobox.addItems(["功能检测"])
            self.project_combobox.setCurrentText("功能检测")
        
        elif module=="电动虎钳":
            self.project_combobox.clear()
            self.project_combobox.addItems(["功能检测"])
            self.project_combobox.setCurrentText("功能检测")

        
        elif module=="Z轴探针组件":
            self.project_combobox.clear()
            self.project_combobox.addItems(["功能检测"])
            self.project_combobox.setCurrentText("功能检测")

        
        elif module=="打刀组件":
            self.project_combobox.clear()
            self.project_combobox.addItems(["功能检测"])
            self.project_combobox.setCurrentText("功能检测")
        
        elif module=="水箱组件":
            self.project_combobox.clear()
            self.project_combobox.addItems(["功能检测"])
            self.project_combobox.setCurrentText("功能检测")
        
        elif module=="整机":
            self.project_combobox.clear()
            self.project_combobox.addItems(["整机固件版本检测","XYZ轴触发运行测试","主轴运行测试","主轴探针测试","主轴风道测试",
                                            "主轴摄像头测试","主轴位移传感器测试","主轴夹刀摩擦力测试","主轴照明灯测试","主轴喷雾测试",
                                            "排渣系统功能检测","刀库刀/开合盖组合测试","刀库RFID芯片读取测试","刀库灯带状态检测",
                                            "上电循环测试","净化器风扇","监控摄像头测试","开门检测霍尔测试","水位检测","水箱开关门测试",
                                            "气密测试","核心板固件版本检测","接口检测：USB/网线/C口/D口/FPC接口","WiFi连接测试",
                                            "屏幕触屏操控测试","急停测试","状态指示灯检测","第四轴链路测试","电动虎钳链路测试","手轮链路测试",
                                            "整机老化测试","激光器雕刻测试","标准件切削精度测试"])

    def do_submit_result(self,checked):
        if not self.sn_lineedit.text().strip():
            QMessageBox.information(self,"提示","sn不能为空")
            return
        data = {
            "sn": self.sn_lineedit.text().strip(),
            "module": self.module_combobox.currentText(),
            "test_project": self.project_combobox.currentText(),
            "result": self.result_combobox.currentText(),
            "remark": self.remark_plaintext.toPlainText()
        }

        try:
            r = requests.post(f"{base_url}/save", json=data)
            print(4005,r.text)
            if r.json().get("message")=="保存成功":
                QMessageBox.information(self,"提示","保存成功")
            else:
                print(4008)
                QMessageBox.information(self,"提示",r.json().get("error"))


        except Exception as e:
            QMessageBox.critical(self,"错误",str(e))


class SearchResultWindow(QDialog):
    def __init__(self,parent):
        super().__init__(parent)
        self.setModal(True)
        self.setWindowTitle("查看测试结果")
        self.resize(600, 300)
        layout_v = QVBoxLayout(self)

        self.sn_lineedit = SearchLineEdit()
        self.sn_lineedit.setPlaceholderText("输入需要查找的sn")

        self.sn_lineedit.searchButton.clicked.connect(self.do_rearch)
        self.sn_lineedit.returnPressed.connect(self.do_rearch)

        self.result_tablewidget = QTableWidget()
        self.result_tablewidget.setColumnCount(5)
        self.result_tablewidget.setHorizontalHeaderLabels(["sn","模组","测试项目","测试结果","备注"])
        self.result_tablewidget.horizontalHeader().setStretchLastSection(True)
        self.result_tablewidget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)

        layout_v.addWidget(self.sn_lineedit)
        layout_v.addWidget(self.result_tablewidget)

    

    def do_rearch(self):
        # 获取SN
        sn = self.sn_lineedit.text().strip()


        if sn:
            url = f"{base_url}/query?sn={sn}"
        else:
            url = f"{base_url}/query"

        try:
            response = requests.get(url)
            print(4052,response.text)

            # 转json
            result = response.json()

            # 清空表格
            self.result_tablewidget.setRowCount(0)

            # 没数据
            if "data" not in result:
                QMessageBox.information(self, "提示", "未查询到数据")
                return

            data_list = result["data"]

            # 设置行数
            self.result_tablewidget.setRowCount(len(data_list))

            # 填充数据
            for row, item in enumerate(data_list):

                self.result_tablewidget.setItem(
                    row, 0,
                    QTableWidgetItem(item["sn"])
                )

                self.result_tablewidget.setItem(
                    row, 1,
                    QTableWidgetItem(item["module"])
                )

                self.result_tablewidget.setItem(
                    row, 2,
                    QTableWidgetItem(item["test_project"])
                )

                self.result_tablewidget.setItem(
                    row, 3,
                    QTableWidgetItem(item["result"])
                )

                self.result_tablewidget.setItem(
                    row, 4,
                    QTableWidgetItem(item["remark"])
                )

        except Exception as e:

            QMessageBox.critical(
                self,
                "错误",
                str(e)
            )
