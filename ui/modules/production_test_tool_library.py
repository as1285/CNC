"""生产测试 → 刀库：对刀坐标、开盖组合、RFID 读写擦除与刀库灯带产测。

由 ``ProductionTestModule`` 注入 executor 与 RFID 控制器。子页首次点开才构建。

- 对刀设置：刀位 XYZ、从 ``$T`` / T 信息回填、写回主控
- 对刀开盖组合：开门 + 对刀动作联调
- RFID 写入 / 芯片读取：``RFIDWriteReadTestController`` 写后读回校验；
  可选外接 RF200 读写器（``rf200.RF200Client``）对照标签
- 刀库灯带：RGB 灯色/刀号指示

``toolData`` 经 ``dispatch`` 进控制器，勿在本页直接解析长 JSON。
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtSerialPort import QSerialPortInfo
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QMessageBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from common.state import machstate
from controllers import (
    RFIDWriteReadTestController,
    build_rfid_write_command,
)
from rf200 import RF200Client
from ui.qt_widget_shims import QLabel, QLineEdit, QPushButton, QtStringVar


class ToolLibraryPanel:
    """刀库子 Tab 集合，由 ProductionTestModule 注入 executor 与控制器。"""

    def __init__(self, host) -> None:
        self.host = host
        self._zero_positions: dict[str, tuple[float, float, float]] = {}
        self._rfid_write_combos: dict[str, QComboBox] = {}
        self._rfid_rd_tool_checks: dict[int, QCheckBox] = {}
        self._rfid_wr_tool_checks: dict[int, QCheckBox] = {}
        self._rfid_erase_tool_checks: dict[int, QCheckBox] = {}
        self._tool_tab_builders: dict[int, Callable[[QWidget], None]] = {}
        self._tool_tabs: QTabWidget | None = None
        self._pending_t_info_coords: tuple[str, ...] | None = None
        self._rf200 = RF200Client()
        self._rf200.log.connect(self._on_rf200_log)
        self._rf200.connected_changed.connect(self._on_rf200_connected_changed)
        self._rf200.tool_data_read.connect(self._on_rf200_tool_data_read)
        self.rf200_port_combo: QComboBox | None = None
        self.rf200_connect_btn: QPushButton | None = None
        self.rf200_status_label: QLabel | None = None

    def build(self, parent: QWidget) -> QTabWidget:
        tabs = QTabWidget(parent)
        self._tool_tabs = tabs
        for title, builder in (
            ("对刀设置", self._build_setting_page),
            ("对刀开盖组合", self._build_probe_combo_page),
            ("RFID写入", self._build_rfid_write_page),
            ("RFID芯片读取", self._build_rfid_read_page),
            ("刀库灯带", self._build_light_page),
        ):
            placeholder = QWidget()
            idx = tabs.addTab(placeholder, title)
            self._tool_tab_builders[idx] = builder
        tabs.currentChanged.connect(self._ensure_tool_tab_built)
        self._ensure_tool_tab_built(tabs.currentIndex())
        return tabs

    def _ensure_tool_tab_built(self, index: int) -> None:
        if index < 0 or self._tool_tabs is None:
            return
        builder = self._tool_tab_builders.pop(index, None)
        if builder is None:
            return
        page = self._tool_tabs.widget(index)
        if page is None or page.layout() is not None:
            return
        builder(page)
        if index == 0:
            self._apply_pending_t_info()

    def callback_t_info(self, *coords: str) -> None:
        self._pending_t_info_coords = coords
        self._apply_pending_t_info()

    def _apply_pending_t_info(self) -> None:
        coords = self._pending_t_info_coords
        if not coords or not hasattr(self, "pos_t1_label"):
            return
        keys = ("T1", "T2", "T3", "T4", "T5", "tool_setting")
        labels = (
            self.pos_t1_label,
            self.pos_t2_label,
            self.pos_t3_label,
            self.pos_t4_label,
            self.pos_t5_label,
            self.tool_setting_label,
        )
        for idx, key in enumerate(keys):
            x, y, z = coords[idx * 3 : idx * 3 + 3]
            self._zero_positions[key] = (float(x), float(y), float(z))
            labels[idx].setText(f"{key.replace('tool_setting', '对刀仪')} X:{x} Y:{y} Z:{z}")

    # ----- pages -----

    def _build_setting_page(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            QLabel(
                "对刀设置：集中显示并设置对刀仪零位、T1～T5 刀位零位；"
                "点击「读取刀库信息」可刷新当前刀库坐标。"
            )
        )
        lay.addWidget(
            QPushButton(page, text="读取刀库信息", command=self._rd_knife, compact=True)
        )
        row = QHBoxLayout()
        row.addWidget(QLabel(page, text="设置当前刀号:"))
        self.current_tool_combo = QComboBox(page)
        self.current_tool_combo.addItems(["T0", "T1", "T2", "T3", "T4", "T5"])
        self.current_tool_combo.setCurrentText("T1")
        row.addWidget(self.current_tool_combo)
        row.addWidget(
            QPushButton(page, text="设置当前刀号", command=self._set_current_tool, compact=True)
        )
        row.addWidget(QPushButton(page, text="松刀", command=lambda: self._send("M234"), compact=True))
        row.addWidget(QPushButton(page, text="紧刀", command=lambda: self._send("M233"), compact=True))
        row.addStretch()
        lay.addLayout(row)

        door_row = QHBoxLayout()
        door_row.addWidget(QLabel(page, text="刀库门:"))
        door_row.addWidget(
            QPushButton(page, text="重置舵机零位", command=lambda: self._send("M123"), compact=True)
        )
        door_row.addWidget(QPushButton(page, text="开门", command=lambda: self._send("M117"), compact=True))
        door_row.addWidget(QPushButton(page, text="关门", command=lambda: self._send("M118"), compact=True))
        door_row.addWidget(QLabel(page, text="开合次数："))
        self.door_cycle_count_var = QtStringVar(value="10")
        door_row.addWidget(QLineEdit(page, textvariable=self.door_cycle_count_var, width=6))
        self.door_cycle_start_btn = QPushButton(
            page, text="开合盖循环", command=self._start_door_cycle, compact=True
        )
        self.door_cycle_stop_btn = QPushButton(
            page, text="停止开合", command=self._stop_door_cycle, compact=True
        )
        self.door_cycle_stop_btn.setEnabled(False)
        door_row.addWidget(self.door_cycle_start_btn)
        door_row.addWidget(self.door_cycle_stop_btn)
        door_row.addStretch()
        lay.addLayout(door_row)
        lay.addWidget(
            QLabel(
                "开合盖循环：默认开盖-关盖 10 次；请观察卡顿/虚位/关盖间隙。"
                "角度工装接入后可自动判定开盖角度。"
            )
        )

        self.tool_setting_label = QLabel(page, text="对刀仪 X: Y: Z:")
        reset_ts = QPushButton(page, text="对刀仪 重置零位", command=self._reset_tool_setting, compact=True)
        go_ts = QPushButton(page, text="对刀仪 回零", command=lambda: self._go_zero("tool_setting"), compact=True)
        ts_row = QHBoxLayout()
        ts_row.addWidget(self.tool_setting_label)
        ts_row.addStretch()
        ts_row.addWidget(reset_ts)
        ts_row.addWidget(go_ts)
        lay.addLayout(ts_row)

        self.pos_t1_label = QLabel(page, text="T1: X: Y: Z:")
        self.pos_t2_label = QLabel(page, text="T2: X: Y: Z:")
        self.pos_t3_label = QLabel(page, text="T3: X: Y: Z:")
        self.pos_t4_label = QLabel(page, text="T4: X: Y: Z:")
        self.pos_t5_label = QLabel(page, text="T5: X: Y: Z:")
        for key, lab, reset_fn in (
            ("T1", self.pos_t1_label, self._reset_t1),
            ("T2", self.pos_t2_label, self._reset_t2),
            ("T3", self.pos_t3_label, self._reset_t3),
            ("T4", self.pos_t4_label, self._reset_t4),
            ("T5", self.pos_t5_label, self._reset_t5),
        ):
            r = QHBoxLayout()
            r.addWidget(lab)
            r.addStretch()
            r.addWidget(
                QPushButton(page, text=f"{key} 重置零位", command=reset_fn, compact=True)
            )
            r.addWidget(
                QPushButton(page, text=f"{key} 回零", command=lambda k=key: self._go_zero(k), compact=True)
            )
            lay.addLayout(r)
        lay.addStretch()

    def _build_probe_combo_page(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            QLabel(
                "重要提示: 需要在设置对刀仪零位坐标以后才可以进行对刀。\n"
                "步骤: 在控制台中控制刀具移动到对刀仪正上方，触碰到对刀仪后上抬约 10mm 点击重置零位。"
            )
        )
        lay.addWidget(
            QLabel(
                "开盖-对刀-关盖重复测试：重复对刀 20 次，记录 Z 坐标偏差；"
                "重复位置偏差＜0.01mm，极差＜0.005mm 为标准。"
            )
        )
        row = QHBoxLayout()
        self.probe_count_var = QtStringVar(value="20")
        row.addWidget(QLineEdit(page, textvariable=self.probe_count_var, width=8))
        self.probe_start_btn = QPushButton(
            page, text="开始执行该次数的对刀", command=self._start_probe_combo, compact=True
        )
        self.probe_stop_btn = QPushButton(
            page, text="停止", command=self._stop_probe_combo, compact=True
        )
        self.probe_stop_btn.setEnabled(False)
        row.addWidget(self.probe_start_btn)
        row.addWidget(self.probe_stop_btn)
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()

    def _build_rfid_write_page(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(
            QLabel(
                "RFID写入格式：$|N刀号|T刀具类型|C涂层|A角度|BD刀刃直径|HD刀柄直径|"
                "SD刀肩直径|P螺距|BL刃长|SL刀肩长度|O总长|F刀刃数|U使用时间|"
            )
        )
        grid = QGridLayout()
        specs = [
            ("刀号 N", "number", ["1", "2", "3", "4", "5"], "1"),
            (
                "刀具类型 T",
                "type",
                ["1 平铣刀", "2 圆鼻铣刀", "3 球刀", "4 圆角倒角刀", "5 倒角刀", "6 锥形刀", "7 T型刀", "8 钻孔刀", "9 螺纹铣刀"],
                "1 平铣刀",
            ),
            ("是否有涂层 C", "coating", ["0 无涂层", "1 有涂层"], "1 有涂层"),
            ("角度 A", "angle", ["0", "15", "20", "30", "45", "60", "90"], "90"),
            ("刀刃直径 BD", "blade_diameter", ["0.1", "0.2", "0.5", "1", "1.6", "2", "3", "3.175", "4", "6", "6.35"], "3.175"),
            ("刀柄直径 HD", "hilt_diameter", ["3.175", "4", "6", "6.35"], "3.175"),
            ("刀肩直径 SD", "shoulder_diameter", ["0.1", "0.2", "0.5", "1", "2", "3", "3.175", "4", "6", "6.35"], "3.175"),
            ("螺距 P", "pitch", ["0", "0.1", "0.2", "0.5", "1", "1.5", "2"], "0.5"),
            ("刃长 BL", "blade_length", ["0", "5", "10", "15", "20", "25", "30", "40", "50"], "10"),
            ("刀肩长度 SL", "shoulder_length", ["0", "5", "10", "15", "20", "25", "30", "40", "50"], "20"),
            ("总长 O", "overall", ["20", "30", "40", "50", "60", "70", "80"], "50"),
            ("刀刃数 F", "flutes", ["1", "2", "3", "4", "5", "6", "7"], "3"),
            ("使用时间 U(min)", "use_time", ["0", "60", "600", "1000", "3000", "6000"], "6000"),
        ]
        for r, (label, key, items, current) in enumerate(specs):
            grid.addWidget(QLabel(page, text=label), r, 0)
            combo = QComboBox(page)
            combo.addItems(items)
            combo.setCurrentText(current)
            grid.addWidget(combo, r, 1)
            self._rfid_write_combos[key] = combo
        lay.addLayout(grid)

        sel_row = QHBoxLayout()
        sel_row.addWidget(QLabel(page, text="参与读写测试的刀位："))
        for tool_no in range(1, 6):
            cb = QCheckBox(page, text=f"T{tool_no}")
            cb.setChecked(True)
            cb.stateChanged.connect(self._update_rfid_wr_tip)
            self._rfid_wr_tool_checks[tool_no] = cb
            sel_row.addWidget(cb)
        sel_row.addWidget(QLabel(page, text="测试轮数："))
        self.rfid_wr_rounds_var = QtStringVar(value="10")
        rounds_edit = QLineEdit(page, textvariable=self.rfid_wr_rounds_var, width=8)
        rounds_edit.textChanged.connect(self._update_rfid_wr_tip)
        sel_row.addWidget(rounds_edit)
        sel_row.addStretch()
        lay.addLayout(sel_row)
        self.rfid_wr_tip = QLabel(page, text="")
        self.rfid_wr_tip.setWordWrap(True)
        lay.addWidget(self.rfid_wr_tip)
        self._update_rfid_wr_tip()

        btn_row = QHBoxLayout()
        btn_row.addWidget(QPushButton(page, text="写入RFID", command=self._write_rfid, compact=True))
        self.rfid_wr_start_btn = QPushButton(
            page, text="一键写入并读取测试", command=self._start_rfid_wr, compact=True
        )
        self.rfid_wr_stop_btn = QPushButton(
            page, text="停止读写测试", command=self._stop_rfid_wr, compact=True
        )
        self.rfid_wr_stop_btn.setEnabled(False)
        btn_row.addWidget(self.rfid_wr_start_btn)
        btn_row.addWidget(self.rfid_wr_stop_btn)
        btn_row.addStretch()
        lay.addLayout(btn_row)

        erase_row = QHBoxLayout()
        erase_row.addWidget(QLabel(page, text="RFID擦除刀位："))
        for tool_no in range(1, 6):
            cb = QCheckBox(page, text=f"T{tool_no}")
            cb.setChecked(True)
            self._rfid_erase_tool_checks[tool_no] = cb
            erase_row.addWidget(cb)
        self.rfid_erase_start_btn = QPushButton(
            page, text="擦除RFID", command=self._start_rfid_erase, compact=True
        )
        self.rfid_erase_stop_btn = QPushButton(
            page, text="停止擦除", command=self._stop_rfid_erase, compact=True
        )
        self.rfid_erase_stop_btn.setEnabled(False)
        erase_row.addWidget(self.rfid_erase_start_btn)
        erase_row.addWidget(self.rfid_erase_stop_btn)
        erase_row.addStretch()
        lay.addLayout(erase_row)
        lay.addWidget(
            QLabel("擦除：先 $A 读 3 次探测有卡刀位，再对勾选候选中有 RFID 的刀位写 0 并校验。")
        )

        rf200 = QGroupBox("RF200  注：支持刀具数据的初始化修改")
        rf_lay = QVBoxLayout(rf200)
        rf_lay.addWidget(
            QLabel(
                "使用上方同一组刀具参数；写入标签 UII/EPC 区，内容为PC 40 00 + 固定16字节刀具数据。"
            )
        )
        port_row = QHBoxLayout()
        port_row.addWidget(QLabel(page, text="串口:"))
        self.rf200_port_combo = QComboBox(page)
        self.rf200_port_combo.setMinimumWidth(120)
        port_row.addWidget(self.rf200_port_combo)
        port_row.addWidget(
            QPushButton(page, text="刷新串口", command=self.refresh_rf200_ports, compact=True)
        )
        self.rf200_connect_btn = QPushButton(
            page, text="连接RF200", command=self.do_toggle_rf200_connection, compact=True
        )
        port_row.addWidget(self.rf200_connect_btn)
        port_row.addStretch()
        rf_lay.addLayout(port_row)
        op_row = QHBoxLayout()
        op_row.addWidget(
            QPushButton(page, text="读取RF200", command=self.do_read_rf200, compact=True)
        )
        op_row.addWidget(
            QPushButton(page, text="写入RF200", command=self.do_write_rf200, compact=True)
        )
        op_row.addWidget(
            QPushButton(page, text="擦除RF200", command=self.do_erase_rf200, compact=True)
        )
        op_row.addStretch()
        rf_lay.addLayout(op_row)
        self.rf200_status_label = QLabel(page, text="RF200 未连接")
        rf_lay.addWidget(self.rf200_status_label)
        lay.addWidget(rf200)
        self.refresh_rf200_ports()
        lay.addStretch()

    def _build_rfid_read_page(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(QLabel("连续读取 10 次要求全部 OK；装取刀 10 来回测试 RFID 稳定性。"))
        sel = QHBoxLayout()
        sel.addWidget(QLabel(page, text="参与读取校验的刀位："))
        for tool_no in range(1, 6):
            cb = QCheckBox(page, text=f"T{tool_no}")
            cb.setChecked(True)
            self._rfid_rd_tool_checks[tool_no] = cb
            sel.addWidget(cb)
        sel.addStretch()
        lay.addLayout(sel)
        lay.addWidget(
            QPushButton(page, text="连续读取10次rfid", command=self._start_rfid_read, compact=True),
            alignment=Qt.AlignmentFlag.AlignLeft,
        )
        row = QHBoxLayout()
        self.tool_change_combo = QComboBox(page)
        self.tool_change_combo.addItems(["T1", "T2", "T3", "T4", "T5"])
        row.addWidget(QLabel(page, text="测试刀位"))
        row.addWidget(self.tool_change_combo)
        self.tool_change_count_var = QtStringVar(value="10")
        row.addWidget(QLabel(page, text="装取刀轮数"))
        row.addWidget(QLineEdit(page, textvariable=self.tool_change_count_var, width=6))
        self.tool_change_start_btn = QPushButton(
            page, text="在装取刀中测试读取rfid", command=self._start_tool_change, compact=True
        )
        self.tool_change_stop_btn = QPushButton(
            page, text="停止", command=self._stop_tool_change, compact=True
        )
        self.tool_change_stop_btn.setEnabled(False)
        row.addWidget(self.tool_change_start_btn)
        row.addWidget(self.tool_change_stop_btn)
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()

    def _build_light_page(self, page: QWidget) -> None:
        lay = QVBoxLayout(page)
        lay.addWidget(QLabel("刀库灯带显示亮度测试，刀库灯带功能状态显示（人工判定）。"))
        lay.addStretch()

    # ----- callbacks from host -----

    def on_probe_finished(self, _result: dict) -> None:
        if not hasattr(self, "probe_start_btn"):
            return
        self.probe_start_btn.setEnabled(True)
        self.probe_stop_btn.setEnabled(False)

    def on_rfid_wr_finished(self, _result: dict) -> None:
        if not hasattr(self, "rfid_wr_start_btn"):
            return
        self.rfid_wr_start_btn.setEnabled(True)
        self.rfid_wr_stop_btn.setEnabled(False)

    def on_rfid_erase_finished(self, result: dict) -> None:
        if hasattr(self, "rfid_erase_start_btn"):
            self.rfid_erase_start_btn.setEnabled(True)
            self.rfid_erase_stop_btn.setEnabled(False)
        self.host._append_log(f"RFID擦除结果: {result.get('result')}")
        if not self.host._any_test_running():
            self.host._stop_poll()

    def on_door_cycle_finished(self, result: dict) -> None:
        if hasattr(self, "door_cycle_start_btn"):
            self.door_cycle_start_btn.setEnabled(True)
            self.door_cycle_stop_btn.setEnabled(False)
        self.host._append_log(
            f"开合盖结果: {result.get('result')}；{result.get('detail', '')}"
        )
        if not self.host._any_test_running():
            self.host._stop_poll()

    def on_tool_change_finished(self, _result: dict) -> None:
        if not hasattr(self, "tool_change_start_btn"):
            return
        self.tool_change_start_btn.setEnabled(True)
        self.tool_change_stop_btn.setEnabled(False)

    def halt(self) -> None:
        if self._rf200.is_open():
            self._rf200.close()

    def refresh_rf200_ports(self) -> None:
        combo = self.rf200_port_combo
        if combo is None:
            return
        current = combo.currentText()
        ports = RF200Client.available_ports()
        combo.clear()
        combo.addItems(ports)
        if current and combo.findText(current) >= 0:
            combo.setCurrentText(current)
        elif ports:
            combo.setCurrentIndex(0)

    def do_toggle_rf200_connection(self) -> None:
        if self._rf200.is_open():
            self._rf200.close()
            return
        combo = self.rf200_port_combo
        port = combo.currentText().strip() if combo is not None else ""
        if not port:
            QMessageBox.warning(self.host.parent, "提示", "未发现可用串口，请刷新后重试")
            return
        try:
            self._rf200.open(port)
        except RuntimeError as exc:
            QMessageBox.warning(self.host.parent, "提示", str(exc))

    def _ensure_rf200_connected(self) -> bool:
        if self._rf200.is_open():
            return True
        QMessageBox.warning(self.host.parent, "提示", "请先连接RF200串口")
        return False

    def do_read_rf200(self) -> None:
        if not self._ensure_rf200_connected():
            return
        try:
            self._rf200.read_tool_data()
        except RuntimeError as exc:
            QMessageBox.warning(self.host.parent, "提示", str(exc))

    def do_write_rf200(self) -> None:
        if not self._ensure_rf200_connected():
            return
        if not self._rfid_write_combos:
            QMessageBox.warning(self.host.parent, "提示", "请先打开 RFID 写入页")
            return
        try:
            self._rf200.write_tool_data(self._rfid_profile())
        except (RuntimeError, ValueError) as exc:
            QMessageBox.warning(self.host.parent, "提示", str(exc))

    def do_erase_rf200(self) -> None:
        if not self._ensure_rf200_connected():
            return
        try:
            self._rf200.erase_tool_data()
        except (RuntimeError, ValueError) as exc:
            QMessageBox.warning(self.host.parent, "提示", str(exc))

    def _on_rf200_log(self, message: str) -> None:
        self.host._append_log(message)
        if self.rf200_status_label is not None and (
            message.startswith("RF200 已") or "未连接" in message or "失败" in message
        ):
            self.rf200_status_label.setText(message)

    def _on_rf200_connected_changed(self, connected: bool) -> None:
        if self.rf200_connect_btn is not None:
            self.rf200_connect_btn.setText("断开RF200" if connected else "连接RF200")
        if self.rf200_status_label is not None:
            self.rf200_status_label.setText("RF200 已连接" if connected else "RF200 未连接")

    def _on_rf200_tool_data_read(self, values: dict) -> None:
        for key, value in values.items():
            if key == "pc":
                continue
            self._set_rfid_combo_value(key, str(value))
        self.host._append_log(f"RF200刀具信息已回填表单：{values}")

    def _set_rfid_combo_value(self, key: str, value: str) -> None:
        combo = self._rfid_write_combos.get(key)
        if combo is None:
            return
        target = str(value).strip()
        for index in range(combo.count()):
            item = combo.itemText(index)
            token = item.strip().split()[0]
            if token == target or item.strip() == target:
                combo.setCurrentIndex(index)
                return
        combo.setEditText(target) if combo.isEditable() else combo.setCurrentText(target)

    # ----- actions -----

    def _ensure_connected(self) -> bool:
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return False
        return True

    def _send(self, cmd: str) -> None:
        if not self._ensure_connected() or self.host._client is None:
            return
        self.host._client.send_text(cmd)

    def _rd_knife(self) -> None:
        if self._ensure_connected():
            self.host._receiving_t_info = True
            self.host._t_info_buffer = ""
            self._send("$T")

    def _set_current_tool(self) -> None:
        if not self._ensure_connected() or self.host._executor is None:
            return
        tool_number = int(self.current_tool_combo.currentText().strip("T"))
        cmd = f"$200={tool_number}"
        self.host._executor.enqueue(cmd)
        self.host._append_log(f"已发送当前刀号设置：{cmd}")

    def _go_zero(self, key: str) -> None:
        if not self._ensure_connected() or self.host._executor is None:
            return
        self._send("M117")
        pos = self._zero_positions.get(key)
        if pos is None:
            QMessageBox.warning(self.host.parent, "提示", "请先点击读取刀库信息获取坐标")
            return
        x, y, z = pos
        move_z = z if key == "tool_setting" else z + 30
        self.host._executor.enqueue(f"G53 G90 G1 X{x:.4f} Y{y:.4f} Z{move_z:.4f} F1000")
        self.host._append_log(f"移动到 {key} 零位上方：X{x:.4f} Y{y:.4f} Z{move_z:.4f}")

    def _reset_tool_setting(self) -> None:
        if not self._ensure_connected() or self.host._executor is None:
            return
        x, y, z = machstate.mpos_x, machstate.mpos_y, machstate.mpos_z
        self._zero_positions["tool_setting"] = (x, y, z)
        self.tool_setting_label.setText(f"对刀仪 X:{x} Y:{y} Z:{z}")
        if machstate.knife_magazine_orientation == 0:
            for p, v in (("$243", x), ("$244", y), ("$245", z)):
                self.host._executor.enqueue(f"{p}={v}")
        else:
            for p, v in (("$225", x), ("$226", y), ("$227", z)):
                self.host._executor.enqueue(f"{p}={v}")

    def _reset_t_slot(self, slot: int, label: QLabel, horizontal: tuple[str, str, str], vertical: tuple[str, str, str]) -> None:
        if not self._ensure_connected() or self.host._executor is None:
            return
        x, y, z = machstate.mpos_x, machstate.mpos_y, machstate.mpos_z
        key = f"T{slot}"
        self._zero_positions[key] = (x, y, z)
        label.setText(f"{key} X:{x} Y:{y} Z:{z}")
        params = horizontal if machstate.knife_magazine_orientation == 0 else vertical
        for p, v in zip(params, (x, y, z)):
            self.host._executor.enqueue(f"{p}={v}")

    def _reset_t1(self) -> None:
        self._reset_t_slot(1, self.pos_t1_label, ("$228", "$229", "$230"), ("$210", "$211", "$212"))

    def _reset_t2(self) -> None:
        self._reset_t_slot(2, self.pos_t2_label, ("$231", "$232", "$233"), ("$213", "$214", "$215"))

    def _reset_t3(self) -> None:
        self._reset_t_slot(3, self.pos_t3_label, ("$234", "$235", "$236"), ("$216", "$217", "$218"))

    def _reset_t4(self) -> None:
        self._reset_t_slot(4, self.pos_t4_label, ("$237", "$238", "$239"), ("$219", "$220", "$221"))

    def _reset_t5(self) -> None:
        if not self._ensure_connected() or self.host._executor is None:
            return
        x, y, z = machstate.mpos_x, machstate.mpos_y, machstate.mpos_z
        self._zero_positions["T5"] = (x, y, z)
        self.pos_t5_label.setText(f"T5 X:{x} Y:{y} Z:{z}")
        if machstate.knife_magazine_orientation == 1:
            params = ("$222", "$223", "$224")
        else:
            params = ("$240", "$241", "$242")
        for p, v in zip(params, (x, y, z)):
            self.host._executor.enqueue(f"{p}={v}")

    def _combo_val(self, key: str) -> str:
        return self._rfid_write_combos[key].currentText().strip().split()[0]

    def _rfid_profile(self) -> dict[str, str]:
        return {
            "type": self._combo_val("type"),
            "coating": self._combo_val("coating"),
            "angle": self._combo_val("angle"),
            "blade_diameter": self._combo_val("blade_diameter"),
            "hilt_diameter": self._combo_val("hilt_diameter"),
            "shoulder_diameter": self._combo_val("shoulder_diameter"),
            "pitch": self._combo_val("pitch"),
            "blade_length": self._combo_val("blade_length"),
            "shoulder_length": self._combo_val("shoulder_length"),
            "overall": self._combo_val("overall"),
            "flutes": self._combo_val("flutes"),
            "use_time": self._combo_val("use_time"),
        }

    def _write_rfid(self) -> None:
        if not self._ensure_connected() or self.host._client is None:
            return
        cmd = build_rfid_write_command(int(self._combo_val("number")), self._rfid_profile())
        self.host._client.send_text(cmd)
        self.host._append_log(f"RFID写入指令已发送：{cmd}")

    def _selected_tools(self, checks: dict[int, QCheckBox]) -> list[int]:
        return [n for n, cb in checks.items() if cb.isChecked()]

    def _parse_wr_rounds(self) -> int | None:
        text = self.rfid_wr_rounds_var.get().strip()
        if not text:
            return RFIDWriteReadTestController.DEFAULT_ROUND_COUNT
        try:
            n = int(text)
        except ValueError:
            return None
        return n if n >= 1 else None

    def _update_rfid_wr_tip(self, *_args) -> None:
        selected = self._selected_tools(self._rfid_wr_tool_checks)
        if not selected:
            self.rfid_wr_tip.setText("读写测试：请先勾选至少一把刀（T1~T5）。")
            return
        rounds = self._parse_wr_rounds()
        if rounds is None:
            self.rfid_wr_tip.setText("读写测试：测试轮数请输入不小于 1 的整数。")
            return
        names = "、".join(f"T{n}" for n in selected)
        use_times = "/".join(
            RFIDWriteReadTestController.TOOL_USE_TIMES[i % len(RFIDWriteReadTestController.TOOL_USE_TIMES)]
            for i in range(len(selected))
        )
        reads = RFIDWriteReadTestController.READS_PER_ROUND
        self.rfid_wr_tip.setText(
            f"读写测试：放入 {names}。共 {rounds} 轮，每轮写入（U={use_times}）后连续读 {reads} 次。"
        )

    def _start_rfid_wr(self) -> None:
        ctrl = self.host._controllers.get("rfid_wr")
        if not self._ensure_connected() or ctrl is None:
            return
        if ctrl.running:
            QMessageBox.warning(self.host.parent, "提示", "RFID 读写测试正在进行中")
            return
        tools = self._selected_tools(self._rfid_wr_tool_checks)
        if not tools:
            QMessageBox.warning(self.host.parent, "提示", "请至少勾选一把刀")
            return
        rounds = self._parse_wr_rounds()
        if rounds is None:
            QMessageBox.warning(self.host.parent, "提示", "测试轮数须为正整数")
            return
        self.rfid_wr_start_btn.setEnabled(False)
        self.rfid_wr_stop_btn.setEnabled(True)
        self.host._start_poll()
        ctrl.start(tool_numbers=tools, round_count=rounds)

    def _stop_rfid_wr(self) -> None:
        ctrl = self.host._controllers.get("rfid_wr")
        if ctrl is not None:
            ctrl.stop()
        self.rfid_wr_start_btn.setEnabled(True)
        self.rfid_wr_stop_btn.setEnabled(False)

    def _start_rfid_erase(self) -> None:
        ctrl = self.host._controllers.get("rfid_erase")
        if not self._ensure_connected() or ctrl is None:
            return
        if ctrl.running:
            QMessageBox.warning(self.host.parent, "提示", "RFID 擦除正在进行中")
            return
        tools = self._selected_tools(self._rfid_erase_tool_checks)
        if not tools:
            QMessageBox.warning(self.host.parent, "提示", "请至少勾选一把刀")
            return
        self.rfid_erase_start_btn.setEnabled(False)
        self.rfid_erase_stop_btn.setEnabled(True)
        self.host._start_poll()
        ctrl.start(tool_numbers=tools)

    def _stop_rfid_erase(self) -> None:
        ctrl = self.host._controllers.get("rfid_erase")
        if ctrl is not None:
            ctrl.stop()
        self.rfid_erase_start_btn.setEnabled(True)
        self.rfid_erase_stop_btn.setEnabled(False)
        if not self.host._any_test_running():
            self.host._stop_poll()

    def _start_door_cycle(self) -> None:
        ctrl = self.host._controllers.get("door_cycle")
        if not self._ensure_connected() or ctrl is None:
            return
        if ctrl.running:
            QMessageBox.warning(self.host.parent, "提示", "开合盖测试正在进行中")
            return
        text = self.door_cycle_count_var.get().strip() or "10"
        try:
            pairs = int(text)
        except ValueError:
            QMessageBox.warning(self.host.parent, "提示", "开合次数须为正整数")
            return
        if pairs < 1:
            QMessageBox.warning(self.host.parent, "提示", "开合次数须为正整数")
            return
        self.door_cycle_start_btn.setEnabled(False)
        self.door_cycle_stop_btn.setEnabled(True)
        self.host._start_poll()
        ctrl.start(pair_count=pairs)

    def _stop_door_cycle(self) -> None:
        ctrl = self.host._controllers.get("door_cycle")
        if ctrl is not None:
            ctrl.stop()
        self.door_cycle_start_btn.setEnabled(True)
        self.door_cycle_stop_btn.setEnabled(False)
        if not self.host._any_test_running():
            self.host._stop_poll()

    def _start_rfid_read(self) -> None:
        ctrl = self.host._controllers.get("rfid_rd")
        if not self._ensure_connected() or ctrl is None:
            return
        tools = self._selected_tools(self._rfid_rd_tool_checks)
        if not tools:
            QMessageBox.warning(self.host.parent, "提示", "请至少勾选一把刀")
            return
        self.host._start_poll()
        ctrl.start(tool_numbers=tools)

    def _start_probe_combo(self) -> None:
        ctrl = self.host._controllers.get("probe")
        if not self._ensure_connected() or ctrl is None:
            return
        if ctrl.running:
            QMessageBox.warning(self.host.parent, "提示", "对刀测试正在进行中")
            return
        try:
            times = int(self.probe_count_var.get())
        except ValueError:
            QMessageBox.warning(self.host.parent, "提示", "对刀次数须为整数")
            return
        self.probe_start_btn.setEnabled(False)
        self.probe_stop_btn.setEnabled(True)
        self.host._start_poll()
        ctrl.start_test(times)

    def _stop_probe_combo(self) -> None:
        ctrl = self.host._controllers.get("probe")
        if ctrl is None or not ctrl.running:
            self.probe_start_btn.setEnabled(True)
            self.probe_stop_btn.setEnabled(False)
            return
        ctrl.running = False
        ctrl.state = ctrl.State.IDLE
        if self.host._executor is not None:
            self.host._executor.clear()
        self.probe_start_btn.setEnabled(True)
        self.probe_stop_btn.setEnabled(False)
        self.host._append_log("对刀测试已停止")

    def _start_tool_change(self) -> None:
        ctrl = self.host._controllers.get("tool_change")
        if not self._ensure_connected() or ctrl is None:
            return
        if ctrl.running:
            QMessageBox.warning(self.host.parent, "提示", "装取刀 RFID 测试正在进行中")
            return
        try:
            count = int(self.tool_change_count_var.get() or "10")
            tool_no = int(self.tool_change_combo.currentText().strip("T"))
        except ValueError:
            QMessageBox.warning(self.host.parent, "提示", "参数无效")
            return
        self.tool_change_start_btn.setEnabled(False)
        self.tool_change_stop_btn.setEnabled(True)
        self.host._start_poll()
        ctrl.start(tool_no, count)

    def _stop_tool_change(self) -> None:
        ctrl = self.host._controllers.get("tool_change")
        if ctrl is None or not ctrl.running:
            self.tool_change_start_btn.setEnabled(True)
            self.tool_change_stop_btn.setEnabled(False)
            return
        ctrl.stop()
        if self.host._executor is not None:
            self.host._executor.clear()
        self.tool_change_start_btn.setEnabled(True)
        self.tool_change_stop_btn.setEnabled(False)
