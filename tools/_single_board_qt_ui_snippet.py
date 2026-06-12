    def create_tab(self):
        tab = QWidget()
        self.notebook.addTab(tab, "单板测试")
        grid = QGridLayout(tab)
        grid.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])

        left = QWidget()
        left_l = QVBoxLayout(left)
        self.sb_notebook = QTabWidget()
        left_l.addWidget(self.sb_notebook)
        grid.addWidget(left, 0, 0)

        right = QGroupBox("测试结果")
        right_l = QVBoxLayout(right)
        rt_outer, self.result_text = make_scroll_text(right, height_lines=30, read_only=False)
        right_l.addWidget(rt_outer)
        grid.addWidget(right, 0, 1)
        grid.setColumnStretch(0, 15)
        grid.setColumnStretch(1, 1)

        self.create_tool_changer_tab()
        self.create_spindle_end_tab()
        self.create_sub_controller_tab()
        self.create_fourth_axis_tab()
        self.create_electric_vise_tab()
        self.create_reserve_tab5()
        self.create_reserve_tab6()

    def create_tool_changer_tab(self):
        tab = QWidget()
        self.sb_notebook.addTab(tab, "刀库测试")
        scroll, inner, lay = make_scroll_page(tab)
        tab_l = QVBoxLayout(tab)
        tab_l.addWidget(scroll)
        btn_row = QHBoxLayout()
        b1 = QPushButton("生成帧并发送")
        b1.clicked.connect(self._send_built_frame)
        b2 = QPushButton("重置数据")
        b2.clicked.connect(self._reset_tool_changer_poll_defaults)
        btn_row.addWidget(b1)
        btn_row.addWidget(b2)
        lay.addLayout(btn_row)
        self._poll_spinboxes = {}
        self._poll_combos = {}
        pw = QGroupBox("轮询参数（简化）")
        pl = QGridLayout(pw)
        pl.addWidget(QLabel("舵机速度"), 0, 0)
        sp = QSpinBox()
        sp.setRange(0, 65535)
        sp.setValue(100)
        self._poll_spinboxes["sp_speed"] = sp
        pl.addWidget(sp, 0, 1)
        lay.addWidget(pw)
        seg = QGroupBox("发送帧")
        seg_l = QVBoxLayout(seg)
        _w, self.sb_segment_text = make_scroll_text(seg, height_lines=4, read_only=False)
        seg_l.addWidget(_w)
        lay.addWidget(seg)
        self.sb_raw_var = QLineEdit()
        lay.addWidget(self.sb_raw_var)
        lay.addStretch()

    def create_spindle_end_tab(self):
        tab = QWidget()
        self.sb_notebook.addTab(tab, "主轴末端")
        QVBoxLayout(tab).addWidget(QLabel("主轴末端页 — 请使用「生成帧并发送」与右侧测试结果（完整表单可后续补全）。"))

    def create_sub_controller_tab(self):
        tab = QWidget()
        self.sb_notebook.addTab(tab, "副控制器板")
        self.sb_sc_parse_kind = QComboBox()
        self.sb_sc_parse_kind.addItems(["轮询发送", "反馈回传"])
        QVBoxLayout(tab).addWidget(self.sb_sc_parse_kind)

    def create_fourth_axis_tab(self):
        tab = QWidget()
        self.sb_notebook.addTab(tab, "第四轴")
        self.sb_fa_parse_kind = QComboBox()
        self.sb_fa_parse_kind.addItems(["轮询发送", "轮询接收"])
        QVBoxLayout(tab).addWidget(self.sb_fa_parse_kind)

    def create_electric_vise_tab(self):
        tab = QWidget()
        self.sb_notebook.addTab(tab, "电动虎钳")
        self.sb_ev_parse_kind = QComboBox()
        self.sb_ev_parse_kind.addItems(["轮询发送", "轮询接收"])
        QVBoxLayout(tab).addWidget(self.sb_ev_parse_kind)

    def create_reserve_tab5(self):
        tab = QWidget()
        self.sb_notebook.addTab(tab, "预留功能5")
        QVBoxLayout(tab).addWidget(QLabel("该功能暂未实现"))

    def create_reserve_tab6(self):
        tab = QWidget()
        self.sb_notebook.addTab(tab, "预留功能6")
        QVBoxLayout(tab).addWidget(QLabel("该功能暂未实现"))
