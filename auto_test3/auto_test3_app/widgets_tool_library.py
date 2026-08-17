from __future__ import annotations

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QApplication,
                               QTableWidgetItem, QPlainTextEdit, QDialog, QTableWidget,
                               QMessageBox, QHeaderView, QRadioButton, QSplitter,QSpacerItem,
                               QButtonGroup, QCheckBox, QFileDialog, QMenu,
                               QStyledItemDelegate, QStyle, QStyleOptionButton, QStyleOptionViewItem)
from PySide6.QtCore import QModelIndex, QTimer, Qt, QObject, Signal, QDateTime, QSize, QEvent
from qfluentwidgets import (SubtitleLabel, PrimaryPushButton, SearchLineEdit, TitleLabel,
                            SwitchButton, setTheme, Theme, BodyLabel,FlowLayout,
                            ComboBox, LineEdit, PrimaryBorderPushButton)

from .controllers import (
    RFIDEraseController,
    RFIDReadTestController,
    RFIDWriteReadTestController,
    ToolChangeRFIDTestController,
    ToolDoorCycleController,
    ToolProbeTestController,
    build_rfid_write_command,
)
from .executor import CommandExecutor, executor_is_connected
from .state import machstate
from .widgets_pivot_tab import PivotTabWidget

class DaoLlibraryWidget(QWidget):
    progress = Signal(str)
    probe_finished = Signal(dict)
    rfid_rd_finished = Signal(dict)
    rfid_wr_finished = Signal(dict)
    toolchange_finished = Signal(dict)

    """刀库相关 Tab：对刀探针统计、RFID 读取、换刀 RFID 稳定性等。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tab = PivotTabWidget()
        layout = QVBoxLayout(self)
        layout.addWidget(self.tab)
        self.executor = None
        self.probe_controller = None
        self.rfid_controller = None
        self.rfid_wr_controller = None
        self.tool_change_controller = None
        self.rfid_erase_controller = None
        self.door_cycle_controller = None
        self._zero_positions: dict[str, tuple[float, float, float]] = {}
        self._build_tabs()
    
    def _build_tabs(self):
        self.tool_setting_setting_widget = QWidget()
        self.tab.addTab(self.tool_setting_setting_widget, "对刀设置")

        self.tool_setting_widget = QWidget()
        self.tab.addTab(self.tool_setting_widget, "对刀开盖组合")

        self.rfid_write_widget = QWidget()
        self.tab.addTab(self.rfid_write_widget, "RFID写入")

        self.rfid_read_widget = QWidget()
        self.tab.addTab(self.rfid_read_widget,"RFID芯片读取")

        self.tool_setting_light_widget = QWidget()
        self.tab.addTab(self.tool_setting_light_widget,"刀库灯带")

        self._build_tool_setting_setting_page()
        self._build_tool_setting_widget_page()
        self._build_rfid_write_widget_page()
        self._build_rfid_read_widget_page()
        self._build_tool_setting_light_widget_page()

        self._bind_signals()
    
    def set_controller(self, executor: CommandExecutor | None):
        """注入执行器并创建刀库/RFID 用 QObject 控制器。"""
        self.executor = executor
        if executor is None:
            self.probe_controller = None
            self.rfid_controller = None
            self.rfid_wr_controller = None
            self.tool_change_controller = None
            self.rfid_erase_controller = None
            self.door_cycle_controller = None
            return
        self.probe_controller = ToolProbeTestController(executor)
        self.rfid_controller = RFIDReadTestController(executor)
        self.rfid_wr_controller = RFIDWriteReadTestController(executor)
        self.tool_change_controller = ToolChangeRFIDTestController(executor)
        self.rfid_erase_controller = RFIDEraseController(executor)
        self.door_cycle_controller = ToolDoorCycleController(executor)
        self._bind_controller_signals()

    def _ensure_connected(self) -> bool:
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return False
        return True

    def _bind_controller_signals(self):
        self.probe_controller.progress.connect(self.progress.emit)
        self.probe_controller.finished.connect(self.probe_finished.emit)
        self.probe_controller.finished.connect(self._on_tool_probe_finished)

        self.rfid_controller.progress.connect(self.progress.emit)
        self.rfid_controller.finished.connect(self.rfid_rd_finished.emit)

        self.rfid_wr_controller.progress.connect(self.progress.emit)
        self.rfid_wr_controller.finished.connect(self.rfid_wr_finished.emit)
        self.rfid_wr_controller.finished.connect(self._on_rfid_wr_finished)

        self.tool_change_controller.progress.connect(self.progress.emit)
        self.tool_change_controller.finished.connect(self.toolchange_finished.emit)
        self.rfid_erase_controller.progress.connect(self.progress.emit)
        self.rfid_erase_controller.finished.connect(self._on_rfid_erase_finished)
        self.door_cycle_controller.progress.connect(self.progress.emit)
        self.door_cycle_controller.finished.connect(self._on_door_cycle_finished)
        self.tool_change_controller.finished.connect(self._on_tool_change_finished)


    def _build_tool_setting_setting_page(self):
        layout_v = QVBoxLayout(self.tool_setting_setting_widget)

        label_info = SubtitleLabel(
            "对刀设置：集中显示并设置对刀仪零位、T1～T5 刀位零位；"
            "点击「读取刀库信息」可刷新当前刀库坐标。"
        )
        label_info.setWordWrap(True)
        layout_v.addWidget(label_info)

        self.rd_knife_btn = PrimaryBorderPushButton("读取刀库信息")
        layout_v.addWidget(self.rd_knife_btn, 0)

        current_tool_row = QHBoxLayout()
        current_tool_row.addWidget(BodyLabel("设置当前刀号:"))
        self.current_tool_combo = ComboBox()
        self.current_tool_combo.addItems(["T0", "T1", "T2", "T3", "T4", "T5"])
        self.current_tool_combo.setCurrentText("T1")
        self.set_current_tool_btn = PrimaryBorderPushButton("设置当前刀号")
        current_tool_row.addWidget(self.current_tool_combo)
        current_tool_row.addWidget(self.set_current_tool_btn)
        current_tool_row.addStretch()
        self.loose_knife_btn = PrimaryBorderPushButton("松刀")
        self.tight_knife_btn = PrimaryBorderPushButton("紧刀")
        current_tool_row.addWidget(self.loose_knife_btn)
        current_tool_row.addWidget(self.tight_knife_btn)
        layout_v.addLayout(current_tool_row)

        label_show = BodyLabel("刀库门:")
        self.reset_probe_zero_btn = PrimaryBorderPushButton("重置舵机零位")
        self.tool_setting_door_open_btn = PrimaryBorderPushButton("开门")
        self.tool_setting_door_close_btn = PrimaryBorderPushButton("关门")
        layout_h2 = QHBoxLayout()
        layout_h2.addStretch()
        layout_h2.addWidget(label_show)
        layout_h2.addWidget(self.reset_probe_zero_btn)
        layout_h2.addWidget(self.tool_setting_door_open_btn)
        layout_h2.addWidget(self.tool_setting_door_close_btn)
        self.door_cycle_count_edit = LineEdit()
        self.door_cycle_count_edit.setText("10")
        self.door_cycle_count_edit.setPlaceholderText("开合次数")
        self.door_cycle_count_edit.setFixedWidth(72)
        self.door_cycle_btn = PrimaryBorderPushButton("开合盖循环")
        self.stop_door_cycle_btn = PrimaryBorderPushButton("停止开合")
        self.stop_door_cycle_btn.setEnabled(False)
        layout_h2.addWidget(self.door_cycle_count_edit)
        layout_h2.addWidget(self.door_cycle_btn)
        layout_h2.addWidget(self.stop_door_cycle_btn)
        layout_v.addLayout(layout_h2)

        self.tool_setting_lable = BodyLabel("对刀仪 X: Y: Z:")
        self.reset_tool_setting_btn = PrimaryBorderPushButton("对刀仪 重置零位")
        self.go_tool_setting_btn = PrimaryBorderPushButton("对刀仪 回零")
        tool_setting_row = QHBoxLayout()
        tool_setting_row.addWidget(self.tool_setting_lable)
        tool_setting_row.addStretch()
        tool_setting_row.addWidget(self.reset_tool_setting_btn, 0)
        tool_setting_row.addWidget(self.go_tool_setting_btn, 0)
        layout_v.addLayout(tool_setting_row)

        self.pos_t1_lable = BodyLabel("T1: X: Y: Z:")
        self.pos_t2_lable = BodyLabel("T2: X: Y: Z:")
        self.pos_t3_lable = BodyLabel("T3: X: Y: Z:")
        self.pos_t4_lable = BodyLabel("T4: X: Y: Z:")
        self.pos_t5_lable = BodyLabel("T5: X: Y: Z:")
        self.reset_t1_btn = PrimaryBorderPushButton("T1 重置零位")
        self.reset_t2_btn = PrimaryBorderPushButton("T2 重置零位")
        self.reset_t3_btn = PrimaryBorderPushButton("T3 重置零位")
        self.reset_t4_btn = PrimaryBorderPushButton("T4 重置零位")
        self.reset_t5_btn = PrimaryBorderPushButton("T5 重置零位")
        self.go_t1_btn = PrimaryBorderPushButton("T1 回零")
        self.go_t2_btn = PrimaryBorderPushButton("T2 回零")
        self.go_t3_btn = PrimaryBorderPushButton("T3 回零")
        self.go_t4_btn = PrimaryBorderPushButton("T4 回零")
        self.go_t5_btn = PrimaryBorderPushButton("T5 回零")

        for lab, reset_btn, go_btn in (
            (self.pos_t1_lable, self.reset_t1_btn, self.go_t1_btn),
            (self.pos_t2_lable, self.reset_t2_btn, self.go_t2_btn),
            (self.pos_t3_lable, self.reset_t3_btn, self.go_t3_btn),
            (self.pos_t4_lable, self.reset_t4_btn, self.go_t4_btn),
            (self.pos_t5_lable, self.reset_t5_btn, self.go_t5_btn),
        ):
            row = QHBoxLayout()
            row.addWidget(lab)
            row.addStretch()
            row.addWidget(reset_btn, 0)
            row.addWidget(go_btn, 0)
            layout_v.addLayout(row)

        layout_v.addStretch()


    def _build_tool_setting_widget_page(self):
        layout_v = QVBoxLayout(self.tool_setting_widget)
        self.count_edit = LineEdit()
        self.count_edit.setText("20")
        self.count_edit.setPlaceholderText("对刀次数")
        self.tool_setting = PrimaryBorderPushButton("开始执行该次数的对刀")
        self.stop_tool_setting_btn = PrimaryBorderPushButton("停止")
        self.stop_tool_setting_btn.setEnabled(False)
        layout_h = QHBoxLayout()
        layout_h.addWidget(self.count_edit,0)
        layout_h.addWidget(self.tool_setting)
        layout_h.addWidget(self.stop_tool_setting_btn)

        label_info = SubtitleLabel("重要提示: 需要在设置对刀仪零位坐标以后才可以进行对刀\n步骤: 在控制台中控制刀具移动到对刀仪的正上方,触碰到对刀仪以后上抬10mm左右点击重置零位")
        label_info.setWordWrap(True)
        repeat_probe_label = SubtitleLabel(
            "1. 开盖-对刀-关盖，重复对刀精度偏差测试：重复对刀20次，"
            "记录对刀仪Z轴坐标位置偏差，重复位置偏差＜0.01mm；"
            "确认对刀仪是否回弹，极差小于0.005mm为标准。"
        )
        repeat_probe_label.setWordWrap(True)
        layout_v.addWidget(label_info)
        layout_v.addWidget(repeat_probe_label)
        layout_v.addLayout(layout_h)

    def _build_rfid_write_widget_page(self):
        flow_layout = FlowLayout(self.rfid_write_widget)
        flow_layout.setHorizontalSpacing(16)
        flow_layout.setVerticalSpacing(12)

        info_label = SubtitleLabel(
            "RFID写入格式：$|N刀号|T刀具类型|C涂层|A角度|BD刀刃直径|HD刀柄直径|"
            "SD刀肩直径|P螺距|BL刃长|SL刀肩长度|O总长|F刀刃数|U使用时间|"
        )
        info_label.setWordWrap(True)
        info_label.setMinimumWidth(900)
        flow_layout.addWidget(info_label)

        self.rfid_write_combos = {}

        def add_combo_row(label: str, key: str, items: list[str], current: str | None = None):
            field_widget = QWidget()
            row = QHBoxLayout(field_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(BodyLabel(label))
            row.addItem(QSpacerItem(12, 1))
            combo = ComboBox()
            combo.setMinimumWidth(130)
            combo.addItems(items)
            if current is not None:
                combo.setCurrentText(current)
            row.addWidget(combo)
            flow_layout.addWidget(field_widget)
            self.rfid_write_combos[key] = combo

        add_combo_row("刀号 N", "number", ["1", "2", "3", "4", "5"], "1")
        add_combo_row(
            "刀具类型 T",
            "type",
            [
                "1 平铣刀",
                "2 圆鼻铣刀",
                "3 球刀",
                "4 圆角倒角刀",
                "5 倒角刀",
                "6 锥形刀",
                "7 T型刀",
                "8 钻孔刀",
                "9 螺纹铣刀",
            ],
            "1 平铣刀",
        )
        add_combo_row("是否有涂层 C", "coating", ["0 无涂层", "1 有涂层"], "1 有涂层")
        add_combo_row("角度 A", "angle", ["0", "15", "20", "30", "45", "60", "90"], "90")
        add_combo_row("刀刃直径 BD", "blade_diameter", ["0.1", "0.2", "0.5", "1", "1.6", "2", "3", "3.175", "4", "6", "6.35"], "3.175")
        add_combo_row("刀柄直径 HD", "hilt_diameter", ["3.175", "4", "6", "6.35"], "3.175")
        add_combo_row("刀肩直径 SD", "shoulder_diameter", ["0.1", "0.2", "0.5", "1", "2", "3", "3.175", "4", "6", "6.35"], "3.175")
        add_combo_row("螺距 P", "pitch", ["0", "0.1", "0.2", "0.5", "1", "1.5", "2"], "0.5")
        add_combo_row("刃长 BL", "blade_length", ["0", "5", "10", "15", "20", "25", "30", "40", "50"], "10")
        add_combo_row("刀肩长度 SL", "shoulder_length", ["0", "5", "10", "15", "20", "25", "30", "40", "50"], "20")
        add_combo_row("总长 O", "overall", ["20", "30", "40", "50", "60", "70", "80"], "50")
        add_combo_row("刀刃数 F", "flutes", ["1", "2", "3", "4", "5", "6", "7"], "3")
        add_combo_row("使用时间 U(min)", "use_time", ["0", "60", "600", "1000", "3000", "6000"], "6000")

        self.rfid_write_btn = PrimaryBorderPushButton("写入RFID")
        self.rfid_write_read_test_btn = PrimaryBorderPushButton("一键写入并读取测试")
        self.rfid_write_read_stop_btn = PrimaryBorderPushButton("停止读写测试")
        self.rfid_write_read_stop_btn.setEnabled(False)

        tool_select_widget = QWidget()
        tool_select_layout = QHBoxLayout(tool_select_widget)
        tool_select_layout.setContentsMargins(0, 0, 0, 0)
        tool_select_layout.addWidget(BodyLabel("参与读写测试的刀位："))
        self.rfid_wr_tool_checks: dict[int, QCheckBox] = {}
        for tool_no in range(1, 6):
            checkbox = QCheckBox(f"T{tool_no}")
            checkbox.setChecked(True)
            checkbox.stateChanged.connect(self._update_rfid_wr_tip)
            self.rfid_wr_tool_checks[tool_no] = checkbox
            tool_select_layout.addWidget(checkbox)
        tool_select_layout.addWidget(BodyLabel("测试轮数："))
        self.rfid_wr_round_count = LineEdit()
        self.rfid_wr_round_count.setText("10")
        self.rfid_wr_round_count.setPlaceholderText("写入轮数，默认10")
        self.rfid_wr_round_count.setFixedWidth(100)
        self.rfid_wr_round_count.textChanged.connect(self._update_rfid_wr_tip)
        tool_select_layout.addWidget(self.rfid_wr_round_count)
        tool_select_layout.addStretch()
        tool_select_widget.setMinimumWidth(900)

        self.rfid_wr_tip_label = SubtitleLabel("")
        self.rfid_wr_tip_label.setWordWrap(True)
        self.rfid_wr_tip_label.setMinimumWidth(900)
        self._update_rfid_wr_tip()

        flow_layout.addWidget(tool_select_widget)
        flow_layout.addWidget(self.rfid_wr_tip_label)
        flow_layout.addWidget(self.rfid_write_btn)
        flow_layout.addWidget(self.rfid_write_read_test_btn)
        flow_layout.addWidget(self.rfid_write_read_stop_btn)

        erase_widget = QWidget()
        erase_row = QHBoxLayout(erase_widget)
        erase_row.setContentsMargins(0, 0, 0, 0)
        erase_row.addWidget(BodyLabel("RFID擦除刀位："))
        self.rfid_erase_tool_checks: dict[int, QCheckBox] = {}
        for tool_no in range(1, 6):
            checkbox = QCheckBox(f"T{tool_no}")
            checkbox.setChecked(True)
            self.rfid_erase_tool_checks[tool_no] = checkbox
            erase_row.addWidget(checkbox)
        self.rfid_erase_btn = PrimaryBorderPushButton("擦除RFID")
        self.stop_rfid_erase_btn = PrimaryBorderPushButton("停止擦除")
        self.stop_rfid_erase_btn.setEnabled(False)
        erase_row.addWidget(self.rfid_erase_btn)
        erase_row.addWidget(self.stop_rfid_erase_btn)
        erase_row.addStretch()
        erase_widget.setMinimumWidth(900)
        flow_layout.addWidget(erase_widget)
    
    def _build_rfid_read_widget_page(self):
        layout_v = QVBoxLayout(self.rfid_read_widget)
        read_result_label = SubtitleLabel(
            "1. 连续读取10次要求10次全部读取OK，一次出现异常则判定为测试NG。"
        )
        read_result_label.setWordWrap(True)
        manual_check_label = SubtitleLabel(
            "2. 人工随机取放，确认RFID可以正常读取识别。"
        )
        manual_check_label.setWordWrap(True)
        tool_change_label = SubtitleLabel(
            "3. 装刀和取刀为一个测试来回，测试10个来回，同RFID自动判定装刀取刀是否正常。"
        )
        tool_change_label.setWordWrap(True)
        layout_v.addWidget(read_result_label)
        layout_v.addWidget(manual_check_label)
        layout_v.addWidget(tool_change_label)

        read_select_layout = QHBoxLayout()
        read_select_layout.addWidget(BodyLabel("参与读取校验的刀位："))
        self.rfid_rd_tool_checks: dict[int, QCheckBox] = {}
        for tool_no in range(1, 6):
            checkbox = QCheckBox(f"T{tool_no}")
            checkbox.setChecked(True)
            self.rfid_rd_tool_checks[tool_no] = checkbox
            read_select_layout.addWidget(checkbox)
        read_select_layout.addStretch()
        layout_v.addLayout(read_select_layout)

        self.rd_rfid_btn = PrimaryBorderPushButton("连续读取10次rfid")

        h_layout6= QHBoxLayout()
        h_layout6.addWidget(self.rd_rfid_btn)
        h_layout6.addStretch()
        layout_v.addLayout(h_layout6)

        self.show_test_t_label = BodyLabel("选择当前测试的刀具位置:")
        self.tool_change_btn = PrimaryBorderPushButton("在装取刀中测试读取rfid")
        self.stop_tool_change_btn = PrimaryBorderPushButton("停止")
        self.stop_tool_change_btn.setEnabled(False)
        self.t_num_combobox = ComboBox()
        self.t_num_combobox.addItems(["T1","T2","T3","T4","T5"])
        self.t_num_combobox.setCurrentText("T1")
        self.count_t = LineEdit()
        self.count_t.setPlaceholderText("装取刀轮数（需求10轮）")
        layout2_h = QHBoxLayout()
        layout2_h.addWidget(self.show_test_t_label)
        layout2_h.addWidget(self.t_num_combobox)
        layout2_h.addWidget(self.count_t)
        layout2_h.addWidget(self.tool_change_btn)
        layout2_h.addWidget(self.stop_tool_change_btn)
        layout2_h.addStretch()
        layout_v.addLayout(layout2_h)


    def _build_tool_setting_light_widget_page(self):
        layout_v = QVBoxLayout(self.tool_setting_light_widget)
        label = SubtitleLabel("刀库灯带显示亮度测试，刀库灯带功能状态显示")
        layout_v.addWidget(label)

    def _bind_signals(self):
        self.tool_setting.clicked.connect(self.do_tool_setting)
        self.stop_tool_setting_btn.clicked.connect(self.do_stop_tool_setting)
        self.rfid_write_btn.clicked.connect(self.do_write_rfid)
        self.rfid_write_read_test_btn.clicked.connect(self.do_rfid_write_read_test)
        self.rfid_write_read_stop_btn.clicked.connect(self.do_stop_rfid_write_read_test)
        self.rd_rfid_btn.clicked.connect(self.do_rd_rfid)
        self.tool_change_btn.clicked.connect(self.do_toolchange_rfid)
        self.stop_tool_change_btn.clicked.connect(self.do_stop_toolchange_rfid)
        self.tool_setting_door_open_btn.clicked.connect(self.do_open_tool_setting_door)
        self.tool_setting_door_close_btn.clicked.connect(self.do_close_tool_setting_door)
        self.door_cycle_btn.clicked.connect(self.do_door_cycle)
        self.stop_door_cycle_btn.clicked.connect(self.do_stop_door_cycle)
        self.rfid_erase_btn.clicked.connect(self.do_rfid_erase)
        self.stop_rfid_erase_btn.clicked.connect(self.do_stop_rfid_erase)
        self.reset_probe_zero_btn.clicked.connect(self.do_reset_probe_zero)
        self.reset_tool_setting_btn.clicked.connect(self.do_reset_tool_setting)
        self.reset_t1_btn.clicked.connect(self.do_reset_t1)
        self.reset_t2_btn.clicked.connect(self.do_reset_t2)
        self.reset_t3_btn.clicked.connect(self.do_reset_t3)
        self.reset_t4_btn.clicked.connect(self.do_reset_t4)
        self.reset_t5_btn.clicked.connect(self.do_reset_t5)
        self.rd_knife_btn.clicked.connect(self.do_rd_knife)
        self.set_current_tool_btn.clicked.connect(self.do_set_current_tool_number)
        self.go_tool_setting_btn.clicked.connect(
            lambda: self.do_go_zero_position("tool_setting")
        )
        self.go_t1_btn.clicked.connect(lambda: self.do_go_zero_position("T1"))
        self.go_t2_btn.clicked.connect(lambda: self.do_go_zero_position("T2"))
        self.go_t3_btn.clicked.connect(lambda: self.do_go_zero_position("T3"))
        self.go_t4_btn.clicked.connect(lambda: self.do_go_zero_position("T4"))
        self.go_t5_btn.clicked.connect(lambda: self.do_go_zero_position("T5"))
        self.loose_knife_btn.clicked.connect(lambda: self.executor.client.send_text("M234"))
        self.tight_knife_btn.clicked.connect(lambda: self.executor.client.send_text("M233"))
    
    def do_open_tool_setting_door(self):
        if not self._ensure_connected():
            return
        self.executor.client.send_text("M117")

    def do_close_tool_setting_door(self):
        if not self._ensure_connected():
            return
        self.executor.client.send_text("M118")

    def do_door_cycle(self):
        if not self._ensure_connected() or not self.door_cycle_controller:
            return
        text = self.door_cycle_count_edit.text().strip() or "10"
        try:
            count = int(text)
        except ValueError:
            QMessageBox.warning(self, "提示", "开合次数须为不小于 1 的整数")
            return
        if count < 1:
            QMessageBox.warning(self, "提示", "开合次数须为不小于 1 的整数")
            return
        self.door_cycle_btn.setEnabled(False)
        self.stop_door_cycle_btn.setEnabled(True)
        self.door_cycle_controller.start(pair_count=count)

    def do_stop_door_cycle(self):
        if self.door_cycle_controller:
            self.door_cycle_controller.stop()
        self.door_cycle_btn.setEnabled(True)
        self.stop_door_cycle_btn.setEnabled(False)

    def _on_door_cycle_finished(self, result: dict):
        self.door_cycle_btn.setEnabled(True)
        self.stop_door_cycle_btn.setEnabled(False)
        self.progress.emit(f"开合盖完成: {result}")

    def do_rfid_erase(self):
        if not self._ensure_connected() or not self.rfid_erase_controller:
            return
        tools = [n for n, cb in self.rfid_erase_tool_checks.items() if cb.isChecked()]
        if not tools:
            QMessageBox.warning(self, "提示", "请至少选择一个擦除刀位")
            return
        self.rfid_erase_btn.setEnabled(False)
        self.stop_rfid_erase_btn.setEnabled(True)
        self.rfid_erase_controller.start(tool_numbers=tools)

    def do_stop_rfid_erase(self):
        if self.rfid_erase_controller:
            self.rfid_erase_controller.stop()
        self.rfid_erase_btn.setEnabled(True)
        self.stop_rfid_erase_btn.setEnabled(False)

    def _on_rfid_erase_finished(self, result: dict):
        self.rfid_erase_btn.setEnabled(True)
        self.stop_rfid_erase_btn.setEnabled(False)
        self.progress.emit(f"RFID擦除完成: {result}")

    def do_reset_probe_zero(self):
        if not self._ensure_connected():
            return
        self.executor.client.send_text("M123")

    def _rfid_combo_value(self, key: str) -> str:
        return self.rfid_write_combos[key].currentText().strip().split()[0]

    def do_write_rfid(self):
        if not self._ensure_connected():
            return

        cmd = build_rfid_write_command(
            int(self._rfid_combo_value("number")),
            self._current_rfid_profile(),
        )
        self.executor.client.send_text(cmd)
        self.progress.emit(f"RFID写入指令已发送：{cmd}")

    def _current_rfid_profile(self) -> dict[str, str]:
        return {
            "type": self._rfid_combo_value("type"),
            "coating": self._rfid_combo_value("coating"),
            "angle": self._rfid_combo_value("angle"),
            "blade_diameter": self._rfid_combo_value("blade_diameter"),
            "hilt_diameter": self._rfid_combo_value("hilt_diameter"),
            "shoulder_diameter": self._rfid_combo_value("shoulder_diameter"),
            "pitch": self._rfid_combo_value("pitch"),
            "blade_length": self._rfid_combo_value("blade_length"),
            "shoulder_length": self._rfid_combo_value("shoulder_length"),
            "overall": self._rfid_combo_value("overall"),
            "flutes": self._rfid_combo_value("flutes"),
            "use_time": self._rfid_combo_value("use_time"),
        }

    def _selected_tool_numbers(self, checks: dict[int, QCheckBox]) -> list[int]:
        return [tool_no for tool_no, checkbox in checks.items() if checkbox.isChecked()]

    def _parse_rfid_wr_round_count(self) -> int | None:
        text = self.rfid_wr_round_count.text().strip()
        if not text:
            return RFIDWriteReadTestController.DEFAULT_ROUND_COUNT
        try:
            value = int(text)
        except ValueError:
            return None
        if value < 1:
            return None
        return value

    def _update_rfid_wr_tip(self, *_args):
        selected = self._selected_tool_numbers(self.rfid_wr_tool_checks)
        if not selected:
            self.rfid_wr_tip_label.setText(
                "读写测试：请先勾选至少一把刀（T1~T5）。"
            )
            return
        round_count = self._parse_rfid_wr_round_count()
        if round_count is None:
            self.rfid_wr_tip_label.setText(
                "读写测试：测试轮数请输入不小于 1 的整数。"
            )
            return
        names = "、".join(f"T{n}" for n in selected)
        use_times = "/".join(
            RFIDWriteReadTestController.TOOL_USE_TIMES[i]
            for i in range(len(selected))
        )
        reads = RFIDWriteReadTestController.READS_PER_ROUND
        self.rfid_wr_tip_label.setText(
            f"读写测试：请先放入选中的刀（{names}）。共 {round_count} 轮："
            f"每轮先写入 RFID（U={use_times}），再连续读取 {reads} 次；"
            f"单轮 {reads} 次全部匹配则该轮 OK，全部轮次 OK 才判定整体 OK，"
            "任一轮异常则整体 NG。"
        )

    def do_rfid_write_read_test(self):
        if not self._ensure_connected():
            return
        if not self.rfid_wr_controller:
            QMessageBox.warning(self, "错误", "未连接测试控制器")
            return
        if self.rfid_wr_controller.running:
            QMessageBox.warning(self, "提示", "RFID 读写测试正在进行中")
            return

        tool_numbers = self._selected_tool_numbers(self.rfid_wr_tool_checks)
        if not tool_numbers:
            QMessageBox.warning(self, "提示", "请至少勾选一把刀（T1~T5）")
            return

        round_count = self._parse_rfid_wr_round_count()
        if round_count is None:
            QMessageBox.warning(self, "提示", "测试轮数请输入不小于 1 的整数")
            return

        self.rfid_write_read_test_btn.setEnabled(False)
        self.rfid_write_read_stop_btn.setEnabled(True)
        self.rfid_wr_controller.start(
            tool_numbers=tool_numbers,
            round_count=round_count,
        )

    def do_stop_rfid_write_read_test(self):
        if not self.rfid_wr_controller:
            return
        self.rfid_wr_controller.stop()
        self.rfid_write_read_test_btn.setEnabled(True)
        self.rfid_write_read_stop_btn.setEnabled(False)

    def do_rd_knife(self):
        if not self._ensure_connected():
            return
        self.executor.client.send_text("$T")

    def do_set_current_tool_number(self):
        if not self._ensure_connected():
            return

        tool_number = int(self.current_tool_combo.currentText().strip("T"))
        command = f"$200={tool_number}"
        self.executor.enqueue(command)
        self.progress.emit(f"已发送当前刀号设置：{command}")

    def _set_zero_position(self, key: str, x, y, z):
        """缓存某个刀位/对刀仪零位坐标，供“回零”按钮移动使用。"""
        self._zero_positions[key] = (float(x), float(y), float(z))

    def callback_t_info(
        self,
        x1,
        y1,
        z1,
        x2,
        y2,
        z2,
        x3,
        y3,
        z3,
        x4,
        y4,
        z4,
        x5,
        y5,
        z5,
        x6,
        y6,
        z6,
    ):
        self._set_zero_position("T1", x1, y1, z1)
        self._set_zero_position("T2", x2, y2, z2)
        self._set_zero_position("T3", x3, y3, z3)
        self._set_zero_position("T4", x4, y4, z4)
        self._set_zero_position("T5", x5, y5, z5)
        self._set_zero_position("tool_setting", x6, y6, z6)
        self.pos_t1_lable.setText(f"T1 X:{x1} Y:{y1} Z:{z1}")
        self.pos_t2_lable.setText(f"T2 X:{x2} Y:{y2} Z:{z2}")
        self.pos_t3_lable.setText(f"T3 X:{x3} Y:{y3} Z:{z3}")
        self.pos_t4_lable.setText(f"T4 X:{x4} Y:{y4} Z:{z4}")
        self.pos_t5_lable.setText(f"T5 X:{x5} Y:{y5} Z:{z5}")
        self.tool_setting_lable.setText(f"对刀仪 X:{x6} Y:{y6} Z:{z6}")

    def do_go_zero_position(self, key: str):
        """移动主轴到已读取/已设置的零位坐标。"""
        if not self._ensure_connected():
            return
        self.executor.client.send_text("M117")
        pos = self._zero_positions.get(key)
        if pos is None:
            QMessageBox.warning(self, "提示", "请先点击读取刀库信息按钮获取坐标")
            return
        x, y, z = pos
        if key != "tool_setting":
            move_z = z + 30

        self.executor.enqueue(f"G53 G90 G1 X{x:.4f} Y{y:.4f} Z{move_z:.4f} F1000")
        self.progress.emit(
            f"主轴回到 {key} 零位上方30mm：X{x:.4f} Y{y:.4f} Z{move_z:.4f}"
        )

    def do_reset_t1(self):
        if not self._ensure_connected():
            return
        self._set_zero_position("T1", machstate.mpos_x, machstate.mpos_y, machstate.mpos_z)
        self.pos_t1_lable.setText(f"T1 X:{machstate.mpos_x} Y:{machstate.mpos_y} Z:{machstate.mpos_z}")
        #刀库横着
        if machstate.knife_magazine_orientation==0:
            self.executor.enqueue(f"$228={machstate.mpos_x}")
            self.executor.enqueue(f"$229={machstate.mpos_y}")
            self.executor.enqueue(f"$230={machstate.mpos_z}")
        else:
            self.executor.enqueue(f"$210={machstate.mpos_x}")
            self.executor.enqueue(f"$211={machstate.mpos_y}")
            self.executor.enqueue(f"$212={machstate.mpos_z}")

    def do_reset_t2(self):
        if not self._ensure_connected():
            return
        self._set_zero_position("T2", machstate.mpos_x, machstate.mpos_y, machstate.mpos_z)
        self.pos_t2_lable.setText(f"T2 X:{machstate.mpos_x} Y:{machstate.mpos_y} Z:{machstate.mpos_z}")
        if machstate.knife_magazine_orientation==0:
            self.executor.enqueue(f"$231={machstate.mpos_x}")
            self.executor.enqueue(f"$232={machstate.mpos_y}")
            self.executor.enqueue(f"$233={machstate.mpos_z}")
        else:
            self.executor.enqueue(f"$213={machstate.mpos_x}")
            self.executor.enqueue(f"$214={machstate.mpos_y}")
            self.executor.enqueue(f"$215={machstate.mpos_z}")
    
    def do_reset_t3(self):
        if not self._ensure_connected():
            return
        self._set_zero_position("T3", machstate.mpos_x, machstate.mpos_y, machstate.mpos_z)
        self.pos_t3_lable.setText(f"T3 X:{machstate.mpos_x} Y:{machstate.mpos_y} Z:{machstate.mpos_z}")
        if machstate.knife_magazine_orientation==0:
            self.executor.enqueue(f"$234={machstate.mpos_x}")
            self.executor.enqueue(f"$235={machstate.mpos_y}")
            self.executor.enqueue(f"$236={machstate.mpos_z}")
        else:
            self.executor.enqueue(f"$216={machstate.mpos_x}")
            self.executor.enqueue(f"$217={machstate.mpos_y}")
            self.executor.enqueue(f"$218={machstate.mpos_z}")
    
    def do_reset_t4(self):
        if not self._ensure_connected():
            return
        self._set_zero_position("T4", machstate.mpos_x, machstate.mpos_y, machstate.mpos_z)
        self.pos_t4_lable.setText(f"T4 X:{machstate.mpos_x} Y:{machstate.mpos_y} Z:{machstate.mpos_z}")
        #刀库横着
        if machstate.knife_magazine_orientation==0:
            self.executor.enqueue(f"$237={machstate.mpos_x}")
            self.executor.enqueue(f"$238={machstate.mpos_y}")
            self.executor.enqueue(f"$239={machstate.mpos_z}")
        #刀库竖着
        else:
            self.executor.enqueue(f"$219={machstate.mpos_x}")
            self.executor.enqueue(f"$220={machstate.mpos_y}")
            self.executor.enqueue(f"$221={machstate.mpos_z}")
    
    def do_reset_t5(self):
        if not self._ensure_connected():
            return
        self._set_zero_position("T5", machstate.mpos_x, machstate.mpos_y, machstate.mpos_z)
        self.pos_t5_lable.setText(f"T5 X:{machstate.mpos_x} Y:{machstate.mpos_y} Z:{machstate.mpos_z}")
        #刀库竖着
        if machstate.knife_magazine_orientation==1:
            self.executor.enqueue(f"$222={machstate.mpos_x}")
            self.executor.enqueue(f"$223={machstate.mpos_y}")
            self.executor.enqueue(f"$224={machstate.mpos_z}")
        #刀库横着
        else:
            self.executor.enqueue(f"$240={machstate.mpos_x}")
            self.executor.enqueue(f"$241={machstate.mpos_y}")
            self.executor.enqueue(f"$242={machstate.mpos_z}")
    
    def do_reset_tool_setting(self):
        if not self._ensure_connected():
            return
        self._set_zero_position(
            "tool_setting",
            machstate.mpos_x,
            machstate.mpos_y,
            machstate.mpos_z,
        )
        self.tool_setting_lable.setText(f"对刀仪 X:{machstate.mpos_x} Y:{machstate.mpos_y} Z:{machstate.mpos_z}")
        if machstate.knife_magazine_orientation==0:
            self.executor.enqueue(f"$243={machstate.mpos_x}")
            self.executor.enqueue(f"$244={machstate.mpos_y}")
            self.executor.enqueue(f"$245={machstate.mpos_z}")
        else:
            self.executor.enqueue(f"$225={machstate.mpos_x}")
            self.executor.enqueue(f"$226={machstate.mpos_y}")
            self.executor.enqueue(f"$227={machstate.mpos_z}")


    def do_tool_setting(self):
        if not self.probe_controller:
            QMessageBox.warning(self, "错误", "未连接测试控制器")
            return
        if self.probe_controller.running:
            QMessageBox.warning(self, "提示", "对刀测试正在进行中")
            return
        self.tool_setting.setEnabled(False)
        self.stop_tool_setting_btn.setEnabled(True)
        self.probe_controller.start_test(int(self.count_edit.text()))

    def do_stop_tool_setting(self):
        if not self.probe_controller or not self.probe_controller.running:
            self.tool_setting.setEnabled(True)
            self.stop_tool_setting_btn.setEnabled(False)
            return

        self.probe_controller.running = False
        self.probe_controller.state = self.probe_controller.State.IDLE
        if self.executor is not None:
            self.executor.clear()
        self.tool_setting.setEnabled(True)
        self.stop_tool_setting_btn.setEnabled(False)
        self.progress.emit("对刀测试已停止")

    def _on_tool_probe_finished(self, _result):
        self.tool_setting.setEnabled(True)
        self.stop_tool_setting_btn.setEnabled(False)
    
    def do_rd_rfid(self):
        if not self.rfid_controller:
            QMessageBox.warning(self, "错误", "未连接测试控制器")
            return
        tool_numbers = self._selected_tool_numbers(self.rfid_rd_tool_checks)
        if not tool_numbers:
            QMessageBox.warning(self, "提示", "请至少勾选一把刀（T1~T5）")
            return
        self.rfid_controller.start(tool_numbers=tool_numbers)

    def _on_rfid_wr_finished(self, _result):
        self.rfid_write_read_test_btn.setEnabled(True)
        self.rfid_write_read_stop_btn.setEnabled(False)
    
    def do_toolchange_rfid(self):
        if not self.tool_change_controller:
            QMessageBox.warning(self, "错误", "未连接测试控制器")
            return
        if self.tool_change_controller.running:
            QMessageBox.warning(self, "提示", "装取刀 RFID 测试正在进行中")
            return

        times = int(self.count_t.text().strip())
        t = int(self.t_num_combobox.currentText().strip("T"))
        self.tool_change_btn.setEnabled(False)
        self.stop_tool_change_btn.setEnabled(True)
        if times:
            self.tool_change_controller.start(t,times)
        else:
            self.tool_change_controller.start(t,10)

    def do_stop_toolchange_rfid(self):
        if not self.tool_change_controller or not self.tool_change_controller.running:
            self.tool_change_btn.setEnabled(True)
            self.stop_tool_change_btn.setEnabled(False)
            return

        self.tool_change_controller.stop()
        if self.executor is not None:
            self.executor.clear()
        self.tool_change_btn.setEnabled(True)
        self.stop_tool_change_btn.setEnabled(False)

    def _on_tool_change_finished(self, _result):
        self.tool_change_btn.setEnabled(True)
        self.stop_tool_change_btn.setEnabled(False)


