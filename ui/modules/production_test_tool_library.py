"""生产测试 → 刀库：开盖组合、RFID 读写擦除与刀库灯带产测。

由 ``ProductionTestModule`` 注入 executor 与 RFID 控制器。子页首次点开才构建。
对刀设置已迁至外设测试 → 刀库测试 → 对刀设置。

- 对刀开盖组合：开门 + 对刀动作联调
- RFID 写入 / 芯片读取：``RFIDWriteReadTestController`` 写后读回校验；
  可选外接 RF200 读写器（``rf200.RF200Client``）对照标签
- 刀库灯带：RGB 灯色/刀号指示

``toolData`` 经 ``dispatch`` 进控制器，勿在本页直接解析长 JSON。
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QMessageBox,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from controllers import (
    RFIDWriteReadTestController,
    build_rfid_write_command,
)
from rf200 import RF200Client
from ui.qt_style import apply_compact_layout, compact_group_grid, make_scroll_page
from ui.qt_widget_shims import QLabel, QLineEdit, QPushButton, QtStringVar


class ToolLibraryPanel:
    """刀库子 Tab 集合，由 ProductionTestModule 注入 executor 与控制器。"""

    def __init__(self, host) -> None:
        """保存宿主并初始化刀库子页与 RF200 读写器。"""
        self.host = host
        self._rfid_write_combos: dict[str, QComboBox] = {}
        self._rfid_rd_tool_checks: dict[int, QCheckBox] = {}
        self._rfid_wr_tool_checks: dict[int, QCheckBox] = {}
        self._rfid_erase_tool_checks: dict[int, QCheckBox] = {}
        self._tool_tab_builders: dict[int, Callable[[QWidget], None]] = {}
        self._tool_tabs: QTabWidget | None = None
        self._rf200 = RF200Client()
        self._rf200.log.connect(self._on_rf200_log)
        self._rf200.connected_changed.connect(self._on_rf200_connected_changed)
        self._rf200.tool_data_read.connect(self._on_rf200_tool_data_read)
        self.rf200_port_combo: QComboBox | None = None
        self.rf200_connect_btn: QPushButton | None = None
        self.rf200_status_label: QLabel | None = None

    def build(self, parent: QWidget) -> QTabWidget:
        """创建刀库子 Tab 并延迟构建各页。"""
        tabs = QTabWidget(parent)
        self._tool_tabs = tabs
        for title, builder in (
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
        """首次切换到刀库子页时再构建控件。"""
        if index < 0 or self._tool_tabs is None:
            return
        builder = self._tool_tab_builders.pop(index, None)
        if builder is None:
            return
        page = self._tool_tabs.widget(index)
        if page is None or page.layout() is not None:
            return
        builder(page)

    # ----- pages -----

    def _build_probe_combo_page(self, page: QWidget) -> None:
        """创建对刀开盖组合测试页。"""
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
        """创建 RFID 写入、擦除与 RF200 对照页（可滚动，参数三列排布）。"""
        outer = QVBoxLayout(page)
        apply_compact_layout(outer, margins=(0, 0, 0, 0), spacing=0)
        scroll, _inner, lay = make_scroll_page(page)
        outer.addWidget(scroll, 1)

        specs = [
            ("刀号 N", "number", ["1", "2", "3", "4", "5"], "1"),
            (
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
            ),
            ("是否有涂层 C", "coating", ["0 无涂层", "1 有涂层"], "1 有涂层"),
            ("角度 A", "angle", ["0", "15", "20", "30", "45", "60", "90"], "90"),
            (
                "刀刃直径 BD",
                "blade_diameter",
                ["0.1", "0.2", "0.5", "1", "1.6", "2", "3", "3.175", "4", "6", "6.35"],
                "3.175",
            ),
            ("刀柄直径 HD", "hilt_diameter", ["3.175", "4", "6", "6.35"], "3.175"),
            (
                "刀肩直径 SD",
                "shoulder_diameter",
                ["0.1", "0.2", "0.5", "1", "2", "3", "3.175", "4", "6", "6.35"],
                "3.175",
            ),
            ("螺距 P", "pitch", ["0", "0.1", "0.2", "0.5", "1", "1.5", "2"], "0.5"),
            ("刃长 BL", "blade_length", ["0", "5", "10", "15", "20", "25", "30", "40", "50"], "10"),
            (
                "刀肩长度 SL",
                "shoulder_length",
                ["0", "5", "10", "15", "20", "25", "30", "40", "50"],
                "20",
            ),
            ("总长 O", "overall", ["20", "30", "40", "50", "60", "70", "80"], "50"),
            ("刀刃数 F", "flutes", ["1", "2", "3", "4", "5", "6", "7"], "3"),
            ("使用时间 U(min)", "use_time", ["0", "60", "600", "1000", "3000", "6000"], "6000"),
        ]

        param_box = QGroupBox("刀具参数（机床 RFID / RF200 共用）")
        param_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        param_outer = QVBoxLayout(param_box)
        apply_compact_layout(param_outer, margins=(8, 10, 8, 8), spacing=4)
        fmt = QLabel(
            param_box,
            text="格式：$|N|T|C|A|BD|HD|SD|P|BL|SL|O|F|U|（悬停查看字段说明）",
        )
        fmt.setToolTip(
            "RFID写入格式：$|N刀号|T刀具类型|C涂层|A角度|BD刀刃直径|HD刀柄直径|"
            "SD刀肩直径|P螺距|BL刃长|SL刀肩长度|O总长|F刀刃数|U使用时间|"
        )
        fmt.setStyleSheet("color: #666;")
        param_outer.addWidget(fmt)

        grid_host = QWidget(param_box)
        param_outer.addWidget(grid_host)
        grid = compact_group_grid(QGridLayout(grid_host))
        grid_host._qt_grid = grid
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        cols = 3
        for i, (label, key, items, current) in enumerate(specs):
            r, c = divmod(i, cols)
            lab = QLabel(grid_host, text=label)
            lab.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(lab, r, c * 2)
            combo = QComboBox(grid_host)
            combo.addItems(items)
            combo.setCurrentText(current)
            combo.setMinimumWidth(120)
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            grid.addWidget(combo, r, c * 2 + 1)
            self._rfid_write_combos[key] = combo
        for c in range(cols):
            grid.setColumnStretch(c * 2 + 1, 1)
        lay.addWidget(param_box)

        machine_box = QGroupBox("机床 RFID")
        machine_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        m_lay = QVBoxLayout(machine_box)
        apply_compact_layout(m_lay, margins=(8, 10, 8, 8), spacing=6)

        sel_row = QHBoxLayout()
        apply_compact_layout(sel_row, margins=(0, 0, 0, 0), spacing=6)
        sel_row.addWidget(QLabel(machine_box, text="读写刀位:"))
        for tool_no in range(1, 6):
            cb = QCheckBox(machine_box, text=f"T{tool_no}")
            cb.setChecked(True)
            cb.stateChanged.connect(self._update_rfid_wr_tip)
            self._rfid_wr_tool_checks[tool_no] = cb
            sel_row.addWidget(cb)
        sel_row.addSpacing(12)
        sel_row.addWidget(QLabel(machine_box, text="轮数:"))
        self.rfid_wr_rounds_var = QtStringVar(value="10")
        rounds_edit = QLineEdit(machine_box, textvariable=self.rfid_wr_rounds_var, width=6)
        rounds_edit.textChanged.connect(self._update_rfid_wr_tip)
        sel_row.addWidget(rounds_edit)
        sel_row.addStretch(1)
        m_lay.addLayout(sel_row)

        self.rfid_wr_tip = QLabel(machine_box, text="")
        self.rfid_wr_tip.setWordWrap(True)
        self.rfid_wr_tip.setStyleSheet("color: #666;")
        m_lay.addWidget(self.rfid_wr_tip)
        self._update_rfid_wr_tip()

        btn_row = QHBoxLayout()
        apply_compact_layout(btn_row, margins=(0, 0, 0, 0), spacing=6)
        btn_row.addWidget(
            QPushButton(machine_box, text="写入RFID", command=self._write_rfid, compact=True)
        )
        self.rfid_wr_start_btn = QPushButton(
            machine_box, text="一键写入并读取测试", command=self._start_rfid_wr, compact=True
        )
        self.rfid_wr_stop_btn = QPushButton(
            machine_box, text="停止读写测试", command=self._stop_rfid_wr, compact=True
        )
        self.rfid_wr_stop_btn.setEnabled(False)
        btn_row.addWidget(self.rfid_wr_start_btn)
        btn_row.addWidget(self.rfid_wr_stop_btn)
        btn_row.addStretch(1)
        m_lay.addLayout(btn_row)

        erase_row = QHBoxLayout()
        apply_compact_layout(erase_row, margins=(0, 0, 0, 0), spacing=6)
        erase_row.addWidget(QLabel(machine_box, text="擦除刀位:"))
        for tool_no in range(1, 6):
            cb = QCheckBox(machine_box, text=f"T{tool_no}")
            cb.setChecked(True)
            self._rfid_erase_tool_checks[tool_no] = cb
            erase_row.addWidget(cb)
        self.rfid_erase_start_btn = QPushButton(
            machine_box, text="擦除RFID", command=self._start_rfid_erase, compact=True
        )
        self.rfid_erase_stop_btn = QPushButton(
            machine_box, text="停止擦除", command=self._stop_rfid_erase, compact=True
        )
        self.rfid_erase_stop_btn.setEnabled(False)
        erase_row.addWidget(self.rfid_erase_start_btn)
        erase_row.addWidget(self.rfid_erase_stop_btn)
        erase_row.addStretch(1)
        m_lay.addLayout(erase_row)
        erase_tip = QLabel(
            machine_box,
            text="擦除：先 $A 读 3 次探测有卡刀位，再对勾选候选中有 RFID 的刀位写 0 并校验。",
        )
        erase_tip.setWordWrap(True)
        erase_tip.setStyleSheet("color: #666;")
        m_lay.addWidget(erase_tip)
        lay.addWidget(machine_box)

        rf200 = QGroupBox("RF200 外接读写器（可初始化修改刀具数据）")
        rf200.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        rf_lay = QVBoxLayout(rf200)
        apply_compact_layout(rf_lay, margins=(8, 10, 8, 8), spacing=6)
        rf_tip = QLabel(
            rf200,
            text="共用上方刀具参数；写标签 UII/EPC 区（PC 40 00 + 固定16字节刀具数据）。",
        )
        rf_tip.setWordWrap(True)
        rf_tip.setStyleSheet("color: #666;")
        rf_lay.addWidget(rf_tip)

        port_row = QHBoxLayout()
        apply_compact_layout(port_row, margins=(0, 0, 0, 0), spacing=6)
        port_row.addWidget(QLabel(rf200, text="串口:"))
        self.rf200_port_combo = QComboBox(rf200)
        self.rf200_port_combo.setMinimumWidth(120)
        port_row.addWidget(self.rf200_port_combo)
        port_row.addWidget(
            QPushButton(rf200, text="刷新串口", command=self.refresh_rf200_ports, compact=True)
        )
        self.rf200_connect_btn = QPushButton(
            rf200, text="连接RF200", command=self.do_toggle_rf200_connection, compact=True
        )
        port_row.addWidget(self.rf200_connect_btn)
        self.rf200_status_label = QLabel(rf200, text="RF200 未连接")
        port_row.addWidget(self.rf200_status_label)
        port_row.addStretch(1)
        rf_lay.addLayout(port_row)

        op_row = QHBoxLayout()
        apply_compact_layout(op_row, margins=(0, 0, 0, 0), spacing=6)
        op_row.addWidget(
            QPushButton(rf200, text="读取RF200", command=self.do_read_rf200, compact=True)
        )
        op_row.addWidget(
            QPushButton(rf200, text="写入RF200", command=self.do_write_rf200, compact=True)
        )
        op_row.addWidget(
            QPushButton(rf200, text="擦除RF200", command=self.do_erase_rf200, compact=True)
        )
        op_row.addStretch(1)
        rf_lay.addLayout(op_row)
        lay.addWidget(rf200)

        self.refresh_rf200_ports()
        lay.addStretch(1)

    def _build_rfid_read_page(self, page: QWidget) -> None:
        """创建 RFID 连续读取与装取刀测试页。"""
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
        """创建刀库灯带人工点检页。"""
        lay = QVBoxLayout(page)
        lay.addWidget(QLabel("刀库灯带显示亮度测试，刀库灯带功能状态显示（人工判定）。"))
        lay.addStretch()

    # ----- callbacks from host -----

    def on_probe_finished(self, _result: dict) -> None:
        """对刀组合结束时恢复开始/停止按钮。"""
        if not hasattr(self, "probe_start_btn"):
            return
        self.probe_start_btn.setEnabled(True)
        self.probe_stop_btn.setEnabled(False)

    def on_rfid_wr_finished(self, _result: dict) -> None:
        """RFID 读写测试结束时恢复按钮。"""
        if not hasattr(self, "rfid_wr_start_btn"):
            return
        self.rfid_wr_start_btn.setEnabled(True)
        self.rfid_wr_stop_btn.setEnabled(False)

    def on_rfid_erase_finished(self, result: dict) -> None:
        """RFID 擦除结束时恢复按钮并记结果。"""
        if hasattr(self, "rfid_erase_start_btn"):
            self.rfid_erase_start_btn.setEnabled(True)
            self.rfid_erase_stop_btn.setEnabled(False)
        self.host._append_log(f"RFID擦除结果: {result.get('result')}")
        if not self.host._any_test_running():
            self.host._stop_poll()

    def on_tool_change_finished(self, _result: dict) -> None:
        """装取刀 RFID 测试结束时恢复按钮。"""
        if not hasattr(self, "tool_change_start_btn"):
            return
        self.tool_change_start_btn.setEnabled(True)
        self.tool_change_stop_btn.setEnabled(False)

    def halt(self) -> None:
        """关闭 RF200 串口并停止刀库侧资源。"""
        if self._rf200.is_open():
            self._rf200.close()

    def refresh_rf200_ports(self) -> None:
        """刷新 RF200 可用串口列表。"""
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
        """连接或断开 RF200 读写器。"""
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
        """确认 RF200 已连接，否则提示并返回 False。"""
        if self._rf200.is_open():
            return True
        QMessageBox.warning(self.host.parent, "提示", "请先连接RF200串口")
        return False

    def do_read_rf200(self) -> None:
        """从 RF200 读取刀具数据。"""
        if not self._ensure_rf200_connected():
            return
        try:
            self._rf200.read_tool_data()
        except RuntimeError as exc:
            QMessageBox.warning(self.host.parent, "提示", str(exc))

    def do_write_rf200(self) -> None:
        """把当前表单刀具参数写入 RF200。"""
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
        """擦除 RF200 标签上的刀具数据。"""
        if not self._ensure_rf200_connected():
            return
        try:
            self._rf200.erase_tool_data()
        except (RuntimeError, ValueError) as exc:
            QMessageBox.warning(self.host.parent, "提示", str(exc))

    def _on_rf200_log(self, message: str) -> None:
        """把 RF200 日志写入结果区并更新状态。"""
        self.host._append_log(message)
        if self.rf200_status_label is not None and (
            message.startswith("RF200 已") or "未连接" in message or "失败" in message
        ):
            self.rf200_status_label.setText(message)

    def _on_rf200_connected_changed(self, connected: bool) -> None:
        """按连接状态刷新 RF200 按钮与状态标签。"""
        if self.rf200_connect_btn is not None:
            self.rf200_connect_btn.setText("断开RF200" if connected else "连接RF200")
        if self.rf200_status_label is not None:
            self.rf200_status_label.setText("RF200 已连接" if connected else "RF200 未连接")

    def _on_rf200_tool_data_read(self, values: dict) -> None:
        """把 RF200 读到的刀具数据回填表单。"""
        for key, value in values.items():
            if key == "pc":
                continue
            self._set_rfid_combo_value(key, str(value))
        self.host._append_log(f"RF200刀具信息已回填表单：{values}")

    def _set_rfid_combo_value(self, key: str, value: str) -> None:
        """按字段值选中或写入对应下拉框。"""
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
        """确认机床已连接，否则提示并返回 False。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return False
        return True

    def _combo_val(self, key: str) -> str:
        """读取 RFID 写入下拉框的纯数值。"""
        return self._rfid_write_combos[key].currentText().strip().split()[0]

    def _rfid_profile(self) -> dict[str, str]:
        """汇总当前 RFID 写入表单为刀具参数字典。"""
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
        """按表单参数发送一条 RFID 写入指令。"""
        if not self._ensure_connected() or self.host._client is None:
            return
        cmd = build_rfid_write_command(int(self._combo_val("number")), self._rfid_profile())
        self.host._client.send_text(cmd)
        self.host._append_log(f"RFID写入指令已发送：{cmd}")

    def _selected_tools(self, checks: dict[int, QCheckBox]) -> list[int]:
        """返回已勾选的刀号列表。"""
        return [n for n, cb in checks.items() if cb.isChecked()]

    def _parse_wr_rounds(self) -> int | None:
        """解析 RFID 读写测试轮数，非法则返回 None。"""
        text = self.rfid_wr_rounds_var.get().strip()
        if not text:
            return RFIDWriteReadTestController.DEFAULT_ROUND_COUNT
        try:
            n = int(text)
        except ValueError:
            return None
        return n if n >= 1 else None

    def _update_rfid_wr_tip(self, *_args) -> None:
        """刷新 RFID 读写测试提示文本。"""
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
        """启动 RFID 写入并读回校验测试。"""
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
        """停止 RFID 读写测试。"""
        ctrl = self.host._controllers.get("rfid_wr")
        if ctrl is not None:
            ctrl.stop()
        self.rfid_wr_start_btn.setEnabled(True)
        self.rfid_wr_stop_btn.setEnabled(False)

    def _start_rfid_erase(self) -> None:
        """启动 RFID 擦除测试。"""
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
        """停止 RFID 擦除测试。"""
        ctrl = self.host._controllers.get("rfid_erase")
        if ctrl is not None:
            ctrl.stop()
        self.rfid_erase_start_btn.setEnabled(True)
        self.rfid_erase_stop_btn.setEnabled(False)
        if not self.host._any_test_running():
            self.host._stop_poll()

    def _start_rfid_read(self) -> None:
        """启动 RFID 连续读取校验。"""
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
        """启动对刀开盖组合重复测试。"""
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
        """停止对刀开盖组合测试。"""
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
        """启动装取刀过程中的 RFID 稳定性测试。"""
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
        """停止装取刀 RFID 测试。"""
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
