    def _pbtn(self, text, slot, small=True):
        b = QPushButton(text)
        if small:
            b.setFont(ui_font(8))
        b.clicked.connect(slot)
        return b

    def _scroll_tab(self, title):
        tab = QWidget()
        self.peripheral_notebook.addTab(tab, title)
        scroll, inner, lay = make_scroll_page(tab)
        tab_layout = QVBoxLayout(tab)
        tab_layout.setContentsMargins(0, 0, 0, 0)
        tab_layout.addWidget(scroll)
        return inner, lay

    def create_peripheral_tab(self):
        """创建外设测试标签页"""
        self._peripheral_tab = QWidget()
        self.notebook.addTab(self._peripheral_tab, "外设测试")
        outer = QHBoxLayout(self._peripheral_tab)
        outer.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])

        self._peripheral_splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(self._peripheral_splitter)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(10, 10, 10, 10)
        self.peripheral_notebook = QTabWidget()
        left_layout.addWidget(self.peripheral_notebook)
        self._peripheral_splitter.addWidget(left)

        right = QGroupBox("测试结果")
        right_layout = QVBoxLayout(right)
        rt_outer, self.result_text = make_scroll_text(right, height_lines=30, read_only=False)
        right_layout.addWidget(rt_outer)
        self._peripheral_splitter.addWidget(right)
        self._peripheral_splitter.setStretchFactor(0, 2)
        self._peripheral_splitter.setStretchFactor(1, 5)

        self.notebook.currentChanged.connect(self._on_main_tab_changed)
        self.parent.schedule_ui(200, self._apply_peripheral_result_sash)

        self.create_tool_changer_tab()
        self.create_spindle_tab()
        self.create_auxiliary_tab()
        self.create_vise_tab()
        self.create_subcontroller_tab()
        self.create_motion_tab()
        self.create_tool_setting_tab()

    def create_auxiliary_tab(self):
        _inner, lay = self._scroll_tab("辅助设备")
        spray = QGroupBox("喷淋控制")
        spray_l = QHBoxLayout(spray)
        for t, c in (("左喷淋开", "M7"), ("右喷淋开", "M8"), ("喷淋关", "M9")):
            spray_l.addWidget(self._pbtn(t, lambda cmd=c: self.send_command(cmd)))
        lay.addWidget(spray)
        air = QGroupBox("吹渣控制")
        air_l = QHBoxLayout(air)
        for t, c in (("前吹渣开", "M104"), ("中吹渣开", "M105"), ("后吹渣开", "M106"), ("吹渣关", "M107")):
            air_l.addWidget(self._pbtn(t, lambda cmd=c: self.send_command(cmd)))
        lay.addWidget(air)
        other = QGroupBox("其他设备")
        other_l = QHBoxLayout(other)
        for t, c in (
            ("空气净化风扇开", "M102"), ("空气净化风扇关", "M103"),
            ("真空吸盘开", "M125"), ("真空吸盘关", "M126"),
            ("照明灯开", "M138"), ("照明灯关", "M139"),
        ):
            other_l.addWidget(self._pbtn(t, lambda cmd=c: self.send_command(cmd)))
        lay.addWidget(other)
        lay.addStretch()

    def create_vise_tab(self):
        tab = QWidget()
        self.peripheral_notebook.addTab(tab, "虎钳")
        layout = QVBoxLayout(tab)
        tip = QLabel("左侧队列为 M 字（0x01）；右侧实时为单字节（0x04），使用「实时消息序号」。")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        row = QHBoxLayout()
        qf = QGroupBox("队列指令（消息 ID 0x01）")
        ql = QHBoxLayout(qf)
        for t, c in (("虎钳松开 (M241)", "M241"), ("虎钳加紧 (M242)", "M242"), ("虎钳停止 (M243)", "M243")):
            ql.addWidget(self._pbtn(t, lambda cmd=c: self.send_command(cmd)))
        rf = QGroupBox("实时指令（消息 ID 0x04，载荷单字节）")
        rl = QHBoxLayout(rf)
        for t, hx in (("虎钳松开", 0xE4), ("虎钳加紧", 0xE5), ("虎钳停止", 0xE6)):
            rl.addWidget(self._pbtn(t, lambda b=hx: self.send_command(bytes([b]))))
        row.addWidget(qf)
        row.addWidget(rf)
        layout.addLayout(row)
        layout.addStretch()

    def create_motion_tab(self):
        _inner, lay = self._scroll_tab("运动控制")
        jog = QGroupBox("点动控制")
        grid = QGridLayout(jog)
        self.jog_x_entry = QLineEdit("0")
        self.jog_y_entry = QLineEdit("0")
        self.jog_z_entry = QLineEdit("0")
        self.jog_a_entry = QLineEdit("0")
        self.motion_jog_speed_entry = QLineEdit("3000")
        for i, (lab, w) in enumerate(
            [("X轴:", self.jog_x_entry), ("Y轴:", self.jog_y_entry), ("Z轴:", self.jog_z_entry), ("A轴(角度):", self.jog_a_entry)]
        ):
            grid.addWidget(QLabel(lab), 0, i * 2)
            grid.addWidget(w, 0, i * 2 + 1)
        grid.addWidget(QLabel("速度:"), 1, 0)
        grid.addWidget(self.motion_jog_speed_entry, 1, 1)
        grid.addWidget(self._pbtn("点动", self.jog_move), 1, 2)
        grid.addWidget(self._pbtn("点动停止", self.jog_stop), 1, 3)
        lay.addWidget(jog)
        other = QGroupBox("其他运动控制")
        ol = QHBoxLayout(other)
        for t, c in (
            ("回零", "$H"), ("设置零点", "G92 X0 Y0 Z0"),
            ("设置X零点", "G10 L20 P1 X0"), ("设置Y零点", "G10 L20 P1 Y0"), ("设置Z零点", "G10 L20 P1 Z0"),
        ):
            ol.addWidget(self._pbtn(t, lambda cmd=c: self.send_command(cmd)))
        lay.addWidget(other)
        lay.addStretch()

    def create_tool_changer_tab(self):
        """刀库测试（简化 Qt 布局，保留核心业务控件）"""
        _inner, lay = self._scroll_tab("刀库测试")
        tc = QGroupBox("刀库控制")
        tc_l = QVBoxLayout(tc)
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("刀号:"))
        self.tool_number_entry = QLineEdit("1")
        self.tool_number_entry.setMaximumWidth(80)
        row1.addWidget(self.tool_number_entry)
        row1.addWidget(self._pbtn("换刀", self.change_tool))
        row1.addStretch()
        tc_l.addLayout(row1)
        row2 = QHBoxLayout()
        for t, c in (
            ("开门", "M117"), ("关门", "M118"), ("获取刀库信息", "$T"),
            ("读取全部刀信息", "$A"), ("重置刀库舵机零位", "M123"),
        ):
            row2.addWidget(self._pbtn(t, lambda cmd=c: self.send_command(cmd)))
        tc_l.addLayout(row2)
        door = QHBoxLayout()
        self._door_auto_interval_ms = QLineEdit("1000")
        self._door_auto_repeat_count = QLineEdit("5")
        door.addWidget(QLabel("开门关门自动测 间隔(ms):"))
        door.addWidget(self._door_auto_interval_ms)
        door.addWidget(QLabel("次数:"))
        door.addWidget(self._door_auto_repeat_count)
        door.addWidget(self._pbtn("开始", self._start_door_open_close_auto_test))
        door.addWidget(self._pbtn("停止", self._stop_door_open_close_auto_test))
        tc_l.addLayout(door)
        lay.addWidget(tc)
        lay.addStretch()

    def create_spindle_tab(self):
        _inner, lay = self._scroll_tab("主轴控制")
        sc = QGroupBox("主轴控制")
        sg = QGridLayout(sc)
        self.spindle_speed_entry = QLineEdit("1000")
        self._spindle_fan_pct = QLineEdit("100")
        sg.addWidget(QLabel("转速:"), 0, 0)
        sg.addWidget(self.spindle_speed_entry, 0, 1)
        sg.addWidget(self._pbtn("正转", self.spindle_forward), 0, 2)
        sg.addWidget(self._pbtn("停止", lambda: self.send_command("M05")), 0, 3)
        sg.addWidget(QLabel("风扇转速(%):"), 1, 0)
        sg.addWidget(self._spindle_fan_pct, 1, 1)
        sg.addWidget(self._pbtn("主轴风扇开", lambda: self._chip_screw_speed_open(108, self._spindle_fan_pct)), 1, 2)
        sg.addWidget(self._pbtn("风扇关", lambda: self.send_command("M110")), 1, 3)
        lay.addWidget(sc)
        probe = QGroupBox("探针使用")
        pg = QGridLayout(probe)
        self.probe_distance_entry = QLineEdit("50")
        self.probe_feed_entry = QLineEdit("100")
        pg.addWidget(QLabel("探测距离:"), 0, 0)
        pg.addWidget(self.probe_distance_entry, 0, 1)
        pg.addWidget(QLabel("进给速度:"), 0, 2)
        pg.addWidget(self.probe_feed_entry, 0, 3)
        pg.addWidget(self._pbtn("开始探测", self.start_probe), 0, 4)
        lay.addWidget(probe)
        lay.addStretch()

    def create_subcontroller_tab(self):
        _inner, lay = self._scroll_tab("副控制器")
        lay.addWidget(QLabel("排渣螺杆/方向控制（简化布局；完整按钮网可后续补全）。"))
        row = QHBoxLayout()
        row.addWidget(self._pbtn("前螺杆开 M128", lambda: self._chip_screw_speed_open(128, self._chip_front_pct)))
        row.addWidget(self._chip_front_pct)
        lay.addLayout(row)
        lay.addStretch()

    def create_tool_setting_tab(self):
        _inner, lay = self._scroll_tab("对刀测试")
        top = QHBoxLayout()
        top.addWidget(self._pbtn("从设备读取 ($T)", self._request_tool_setting_from_device))
        top.addWidget(QLabel("发送 $T 后同步 $200–$245 字段"))
        lay.addLayout(top)
        for title, rows in (
            ("基本参数 ($200–$202)", [(200, "当前刀号", "0"), (201, "刀长", "0"), (202, "对刀时Z值", "0")]),
        ):
            gf = QGroupBox(title)
            gl = QVBoxLayout(gf)
            for param, label, default in rows:
                r = QHBoxLayout()
                entry = QLineEdit(default)
                self._tool_setting_entries[param] = entry
                r.addWidget(QLabel(f"${param}"))
                r.addWidget(QLabel(label))
                r.addWidget(entry)
                r.addWidget(self._pbtn("发送", lambda p=param, e=entry: self._send_dollar_param(str(p), e)))
                gl.addLayout(r)
            lay.addWidget(gf)
        lay.addStretch()
