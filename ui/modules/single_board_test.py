"""外设测试 → 单板测试：直连外设固件，组轮询帧、解析回包，不经主控 G 代码。

挂载：外设测试子标签「单板测试」（挂在 PeripheralTestModule.peripheral_notebook）。
协议见 ``core/single_board_protocol.py``：``FE FE | 长度 | 设备id | CMD | 数据 | MODBUS CRC | FA``。
CRC 是 CRC-16/MODBUS（多项式 0xA001），与主控 ``utils.crc_utils`` 不同，禁止混用。

子页：
- 刀库：轮询组帧、门/舵机/RFID/刀参解析、RGB 五灯同色/异色自动
- 主轴末端：探针/拉刀/灯光/测距轮询与反馈解析
- 副控制器：排渣阀与螺杆相关轮询
- 第四轴 / 电动虎钳：短帧轮询发送与接收解析

表单控件由 ``single_board_fields_qt.py`` 生成。预留功能 5/6 未实现，不挂空白页。
发令仍经主窗口异步队列，但载荷是单板完整帧，不是主控 0x01/0x04 消息。
"""
from __future__ import annotations

import random

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.modules.single_board_fields_qt import (
    build_electric_vise_poll_fields,
    build_fourth_axis_poll_fields,
    build_poll_fields,
    build_spindle_end_poll_fields,
    build_sub_controller_poll_fields,
    combo_int,
    set_combo,
    set_spin,
    spin_int,
)
from ui.qt_style import (
    PAD_PAGE,
    apply_compact_layout,
    make_scroll_page,
    make_scroll_text,
    scroll_text_to_end,
    tune_form_control,
    tune_push_button,
    ui_font,
)

from core.single_board_protocol import (
    ELECTRIC_VISE_FRAME_SIZE,
    ELECTRIC_VISE_SEGMENT_LEN,
    FOURTH_AXIS_SEND_FRAME_SIZE,
    POLL_SEND_FRAME_SIZE,
    PollSendPayload,
    SPINDLE_END_FE_FRAME_SIZE,
    SPINDLE_END_FE_SEGMENT_LEN,
    SUB_CTRL_LAMP_SUM,
    SUB_CTRL_SOLENOID_BIT_NAMES,
    build_electric_vise_example_recv,
    build_electric_vise_example_send,
    build_electric_vise_send_frame,
    build_fourth_axis_example_recv,
    build_fourth_axis_example_send,
    build_fourth_axis_send_frame,
    build_frame,
    build_poll_send_segment,
    build_spindle_end_example_feedback,
    build_spindle_end_poll_segment,
    build_sub_controller_example_frame,
    build_sub_controller_poll_send_segment,
    describe_electric_vise_recv,
    describe_electric_vise_send,
    describe_fourth_axis_recv,
    describe_fourth_axis_send,
    describe_spindle_end_feedback,
    describe_sub_controller_feedback,
    describe_sub_controller_poll_send,
    format_single_board_protocol_detail,
    iter_frames,
    parse_hex_bytes,
    verify_electric_vise_frame,
    verify_fourth_axis_send_frame,
    verify_poll_send_frame,
    verify_spindle_end_frame,
    verify_sub_controller_frame,
)

POLL_LENGTH_BYTE = 0x21
POLL_CRC_SEGMENT_LEN = 18

# 刀库·5 灯自动测试：同色模式（每步一行，一轮内依次执行）
_TC_AUTO_LIGHT_PATTERNS_SAME: tuple[tuple[int, int, int, int, int], ...] = (
    (0, 0, 0, 0, 0),
    (1, 1, 1, 1, 1),
    (2, 2, 2, 2, 2),
    (3, 3, 3, 3, 3),
    (4, 4, 4, 4, 4),
)

# 刀库·5 灯自动测试：不同色模式（每步 5 灯颜色均不相同，并轮转）
_TC_AUTO_LIGHT_PATTERNS_MIXED: tuple[tuple[int, int, int, int, int], ...] = (
    (1, 2, 3, 4, 0),
    (2, 3, 4, 0, 1),
    (3, 4, 0, 1, 2),
    (4, 0, 1, 2, 3),
    (0, 1, 2, 3, 4),
)


class SingleBoardTestModule:
    def __init__(self, parent, notebook, send_command, log):
        """初始化单板测试页的依赖、控件引用和自动测试状态。"""
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.log = log
        self.sb_notebook = None
        self.result_text = None
        self._poll_spinboxes = {}
        self._poll_combos = {}
        self._se_spinboxes = {}
        self._se_combos = {}
        self.sb_segment_text = None
        self.sb_raw_var = None
        self.sb_se_segment_text = None
        self.sb_se_raw_var = None
        self.sb_sc_segment_text = None
        self.sb_sc_raw_var = None
        self.sb_sc_parse_kind = None
        self._sc_spinboxes = {}
        self._sc_combos = {}
        self._sc_sol_vars = {}
        self.sb_fa_segment_text = None
        self.sb_fa_raw_var = None
        self.sb_fa_parse_kind = None
        self._fa_combos = {}
        self.sb_ev_segment_text = None
        self.sb_ev_raw_var = None
        self.sb_ev_parse_kind = None
        self._ev_spinboxes = {}
        self._ev_combos = {}
        self._tc_auto_after_id = None
        self._tc_door_st = None
        self._tc_light_st = None
        self._tc_write_tool_st = None
        self._tc_door_light_st = None
        self._tc_var_interval_ms = QLineEdit("500")
        self._tc_var_door_pairs = QLineEdit("20")
        self._tc_var_light_rounds = QLineEdit("5")
        self._tc_var_write_tool_count = QLineEdit("30")
        self._tc_var_write_tool_fixed_slot = QLineEdit("1")
        self._tc_rb_fixed = None
        self._tc_rb_poll = None
        self._tc_rb_random = None
        self._tc_btn_door = None
        self._tc_btn_light_same = None
        self._tc_btn_light_mixed = None
        self._tc_btn_write_tool = None
        self._tc_btn_door_light = None

    def create_tab(self):
        """创建单板测试主标签页和各单板子页。"""
        from PySide6.QtWidgets import QSplitter

        tab = QWidget()
        self.notebook.addTab(tab, "单板测试")
        root = QHBoxLayout(tab)
        apply_compact_layout(
            root, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=4
        )

        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split, 1)

        left = QWidget()
        left_l = QVBoxLayout(left)
        left_l.setContentsMargins(0, 0, 0, 0)
        self.sb_notebook = QTabWidget()
        left_l.addWidget(self.sb_notebook)
        split.addWidget(left)

        right = QGroupBox("测试结果")
        right_l = QVBoxLayout(right)
        apply_compact_layout(right_l, margins=(8, 14, 8, 8), spacing=4)
        rt_outer, self.result_text = make_scroll_text(
            right, height_lines=30, read_only=False, pin_scroll_top=True
        )
        right_l.addWidget(rt_outer, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 1)
        split.setSizes([800, 400])

        self.create_tool_changer_tab()
        self.create_spindle_end_tab()
        self.create_sub_controller_tab()
        self.create_fourth_axis_tab()
        self.create_electric_vise_tab()
        # 预留功能5/6 暂未实现，不挂到 notebook，避免空白页

    def _scroll_tab(self, title: str):
        """创建带滚动区域的单板子标签页布局。"""
        tab = QWidget()
        self.sb_notebook.addTab(tab, title)
        scroll, _inner, lay = make_scroll_page(tab)
        tab_l = QVBoxLayout(tab)
        tab_l.setContentsMargins(0, 0, 0, 0)
        tab_l.addWidget(scroll)
        return lay

    def _pbtn(self, text: str, slot, small: bool = True) -> QPushButton:
        """创建单板页统一样式按钮并绑定回调。"""
        b = QPushButton(text)
        if small:
            b.setFont(ui_font(8))
        tune_push_button(b, role="compact")
        b.clicked.connect(lambda checked=False: slot())
        return b

    def _btn_row(self, *widgets, spacing: int = 10) -> QHBoxLayout:
        """水平按钮行：统一间距，末尾留白避免控件被拉散。"""
        row = QHBoxLayout()
        row.setSpacing(spacing)
        row.setContentsMargins(0, 4, 0, 4)
        for w in widgets:
            row.addWidget(w)
        row.addStretch(1)
        return row

    def _end_result(self) -> None:
        """解析结果写入后滚到最新日志。"""
        if self.result_text is not None:
            scroll_text_to_end(self.result_text)

    def _tc_write_tool_mode_value(self) -> str:
        """读取刀库自动写刀模式的单选按钮取值。"""
        if self._tc_rb_poll is not None and self._tc_rb_poll.isChecked():
            return "poll"
        if self._tc_rb_random is not None and self._tc_rb_random.isChecked():
            return "random"
        return "fixed"

    def _add_segment_block(
        self,
        lay: QVBoxLayout,
        title: str,
        segment_attr: str,
        gen_fn,
        parse_fn,
        height: int = 4,
    ) -> None:
        """添加带生成发送和解析按钮的十六进制帧文本区。"""
        seg = QGroupBox(title)
        seg_l = QVBoxLayout(seg)
        w, txt = make_scroll_text(seg, height_lines=height, read_only=False, max_width=420)
        setattr(self, segment_attr, txt)
        seg_l.addWidget(w, 0, Qt.AlignmentFlag.AlignLeft)
        seg_l.addLayout(
            self._btn_row(
                self._pbtn("生成帧并发送", gen_fn),
                self._pbtn("解析至测试结果", parse_fn),
            )
        )
        lay.addWidget(seg)

    def _add_raw_block(
        self,
        lay: QVBoxLayout,
        raw_attr: str,
        send_raw_fn,
        parse_fn,
        parse_label: str,
    ) -> None:
        """添加备用原始十六进制发送输入区。"""
        raw_f = QGroupBox("备用发送")
        raw_l = QVBoxLayout(raw_f)
        raw_edit = QLineEdit()
        tune_form_control(raw_edit, chars=24, max_chars=36)
        setattr(self, raw_attr, raw_edit)
        raw_l.addWidget(raw_edit, 0, Qt.AlignmentFlag.AlignLeft)
        raw_l.addLayout(
            self._btn_row(
                self._pbtn("发送原始十六进制", send_raw_fn),
                self._pbtn(parse_label, parse_fn),
            )
        )
        lay.addWidget(raw_f)

    def create_tool_changer_tab(self):
        """创建刀库单板组帧、解析和自动测试子页。"""
        lay = self._scroll_tab("刀库测试")
        lay.addWidget(
            QLabel("上方区域可滚动；拖动中间分隔条可调整「测试结果」宽度。")
        )
        quick = QGroupBox(
            f"轮询组帧（长度字节 0x{POLL_LENGTH_BYTE:02X}=含帧头共33B，"
            f"CRC段 {POLL_CRC_SEGMENT_LEN}B）"
        )
        qi = QVBoxLayout(quick)
        qi.addLayout(
            self._btn_row(
                self._pbtn("生成帧并发送", self._send_built_frame),
                self._pbtn("从下方读回参数", self._load_poll_params_from_hex),
                self._pbtn("重置数据", self._reset_tool_changer_poll_defaults),
            )
        )
        self._poll_spinboxes = {}
        self._poll_combos = {}
        build_poll_fields(self, qi)
        lay.addWidget(quick)

        auto_f = QGroupBox(
            "自动测试（按页面参数组帧，重复「生成并发送」；门/灯以外沿用当前值；"
            "「自动写刀」仅改刀位/刀类/刀具几何与时间，其余控件保持当前值）"
        )
        auto_l = QVBoxLayout(auto_f)
        r1 = QHBoxLayout()
        r1.addWidget(QLabel("步进间隔(ms)"))
        tune_form_control(self._tc_var_interval_ms, chars=4, fixed=True)
        r1.addWidget(self._tc_var_interval_ms)
        r1.addSpacing(8)
        r1.addWidget(QLabel("门测试：完整开→关次数"))
        tune_form_control(self._tc_var_door_pairs, chars=3, fixed=True)
        r1.addWidget(self._tc_var_door_pairs)
        r1.addStretch(1)
        auto_l.addLayout(r1)
        r2 = QHBoxLayout()
        r2.addWidget(QLabel("5灯：完整轮次"))
        tune_form_control(self._tc_var_light_rounds, chars=3, fixed=True)
        r2.addWidget(self._tc_var_light_rounds)
        r2.addWidget(
            QLabel("同色：灭→绿→红→蓝→白；不同色轮转；亮度/RFID功率=20", font=ui_font(8))
        )
        r2.addStretch(1)
        auto_l.addLayout(r2)
        r_write = QHBoxLayout()
        r_write.addWidget(QLabel("自动写刀"))
        self._tc_rb_fixed = QRadioButton("固定刀号")
        self._tc_rb_fixed.setChecked(True)
        self._tc_rb_poll = QRadioButton("轮询1～5")
        self._tc_rb_random = QRadioButton("随机刀号")
        r_write.addWidget(self._tc_rb_fixed)
        r_write.addWidget(self._tc_rb_poll)
        r_write.addWidget(self._tc_rb_random)
        r_write.addWidget(QLabel("固定(1~5)"))
        tune_form_control(self._tc_var_write_tool_fixed_slot, chars=2, fixed=True)
        r_write.addWidget(self._tc_var_write_tool_fixed_slot)
        r_write.addWidget(QLabel("发送次数"))
        tune_form_control(self._tc_var_write_tool_count, chars=3, fixed=True)
        r_write.addWidget(self._tc_var_write_tool_count)
        self._tc_btn_write_tool = self._pbtn("开始：自动写刀", self._tc_start_write_tool_auto)
        r_write.addWidget(self._tc_btn_write_tool)
        r_write.addStretch(1)
        auto_l.addLayout(r_write)
        self._tc_btn_door = self._pbtn("开始：自动开关门", self._tc_start_door_auto)
        self._tc_btn_light_same = self._pbtn("开始：5灯同色变色", self._tc_start_light_same_auto)
        self._tc_btn_light_mixed = self._pbtn("开始：5灯不同色变色", self._tc_start_light_mixed_auto)
        self._tc_btn_door_light = self._pbtn("开始：开关门+变灯色", self._tc_start_door_light_combined_auto)
        auto_l.addLayout(
            self._btn_row(
                self._tc_btn_door,
                self._tc_btn_light_same,
                self._tc_btn_light_mixed,
                spacing=8,
            )
        )
        auto_l.addLayout(
            self._btn_row(
                self._tc_btn_door_light,
                self._pbtn("停止自动测试", self._tc_user_stop),
                spacing=8,
            )
        )
        lay.addWidget(auto_f)

        self._add_segment_block(lay, "发送帧", "sb_segment_text", self._send_built_frame, self._parse_raw_protocol)
        self.sb_raw_var = QLineEdit()
        raw_f = QGroupBox("备用发送")
        raw_l = QVBoxLayout(raw_f)
        tune_form_control(self.sb_raw_var, chars=24, max_chars=36)
        raw_l.addWidget(self.sb_raw_var, 0, Qt.AlignmentFlag.AlignLeft)
        raw_l.addLayout(
            self._btn_row(
                self._pbtn("发送原始十六进制", self._send_raw_hex),
                self._pbtn("解析协议：根据协议文档解析数据", self._parse_raw_protocol),
            )
        )
        lay.addWidget(raw_f)
        lay.addStretch()

    def create_spindle_end_tab(self):
        """创建主轴末端板组帧、解析和示例子页。"""
        lay = self._scroll_tab("主轴末端")
        lay.addWidget(
            QLabel(
                "主轴末端：轮询发送整帧 21B（第 3 字节长度固定 0x12、设备 0x03、CMD 0x01、灯光/步进等 | "
                "MODBUS CRC16 | FA）。轮询返回整帧 22B。「解析协议」自动区分 21B 与 ≥22B。"
            )
        )
        quick = QGroupBox("轮询组帧（长度字节固定 0x12，指令段 16B，整帧 21B，与刀库相同 MODBUS CRC）")
        qi = QVBoxLayout(quick)
        qi.addLayout(
            self._btn_row(
                self._pbtn("生成帧并发送", self._spindle_end_generate_and_send),
                self._pbtn("从下方读回参数", self._spindle_end_load_params_from_hex),
            )
        )
        build_spindle_end_poll_fields(self, qi)
        lay.addWidget(quick)
        quick2 = QGroupBox("快捷操作（右侧「测试结果」）")
        quick2.setLayout(
            self._btn_row(
                self._pbtn("解析至测试结果", self._spindle_end_parse_to_result),
                self._pbtn("填入示例帧", self._spindle_end_fill_example),
            )
        )
        lay.addWidget(quick2)
        self._add_segment_block(
            lay, "发送帧", "sb_se_segment_text",
            self._spindle_end_generate_and_send, self._spindle_end_parse_to_result, height=5,
        )
        self._add_raw_block(
            lay, "sb_se_raw_var", self._spindle_end_send_raw,
            self._spindle_end_parse_to_result, "解析协议（主轴末端）",
        )
        lay.addStretch()

    def create_sub_controller_tab(self):
        """创建副控制器板组帧、解析和示例子页。"""
        lay = self._scroll_tab("副控制器板")
        lay.addWidget(
            QLabel(
                "副控制器板（21B）：轮询发送灯/亮度/电磁阀/螺杆；反馈回传状态与测距等。"
                "解析「轮询发送」时请选下方「解析为」。"
            )
        )
        quick_poll = QGroupBox("轮询组帧（长度字节 0x12，整帧 21B，与刀库相同 MODBUS CRC）")
        qpi = QVBoxLayout(quick_poll)
        qpi.addLayout(
            self._btn_row(
                self._pbtn("生成帧并发送", self._sub_controller_generate_and_send),
                self._pbtn("从下方读回参数", self._sub_controller_load_params_from_hex),
            )
        )
        build_sub_controller_poll_fields(self, qpi)
        lay.addWidget(quick_poll)
        quick = QGroupBox("解析与示例（右侧「测试结果」）")
        qi = QHBoxLayout()
        qi.setSpacing(10)
        qi.setContentsMargins(0, 4, 0, 4)
        self.sb_sc_parse_kind = QComboBox()
        self.sb_sc_parse_kind.addItems(["轮询发送", "反馈回传"])
        tune_form_control(self.sb_sc_parse_kind, chars=6, fixed=True)
        qi.addWidget(QLabel("解析为"))
        qi.addWidget(self.sb_sc_parse_kind)
        qi.addSpacing(12)
        qi.addWidget(self._pbtn("解析至测试结果", self._sub_controller_parse_to_result))
        qi.addWidget(self._pbtn("填入示例帧", self._sub_controller_fill_example))
        qi.addStretch(1)
        quick.setLayout(qi)
        lay.addWidget(quick)
        self._add_segment_block(
            lay, "发送帧", "sb_sc_segment_text",
            self._sub_controller_generate_and_send, self._sub_controller_parse_to_result, height=5,
        )
        self._add_raw_block(
            lay, "sb_sc_raw_var", self._sub_controller_send_raw,
            self._sub_controller_parse_to_result, "解析协议（副控制器板）",
        )
        lay.addStretch()

    def create_fourth_axis_tab(self):
        """创建第四轴组帧、解析和示例子页。"""
        lay = self._scroll_tab("第四轴")
        lay.addWidget(
            QLabel(
                "第四轴：轮询发送 9B；轮询接收 14B（设备 0x04，MODBUS CRC）。"
                "解析前请选择「解析为」；CRC 校验按帧长自动区分 9/14 字节。"
            )
        )
        quick_poll = QGroupBox("轮询组帧（仅轮询发送 9B：byte5 步进使能控制）")
        qpi = QVBoxLayout(quick_poll)
        qpi.addLayout(
            self._btn_row(
                self._pbtn("生成帧并发送", self._fourth_axis_generate_and_send),
                self._pbtn("从下方读回参数", self._fourth_axis_load_params_from_hex),
            )
        )
        build_fourth_axis_poll_fields(self, qpi)
        lay.addWidget(quick_poll)
        quick = QGroupBox("快捷操作（右侧「测试结果」输出）")
        qi = QHBoxLayout()
        qi.setSpacing(10)
        qi.setContentsMargins(0, 4, 0, 4)
        self.sb_fa_parse_kind = QComboBox()
        self.sb_fa_parse_kind.addItems(["轮询发送", "轮询接收"])
        tune_form_control(self.sb_fa_parse_kind, chars=6, fixed=True)
        qi.addWidget(QLabel("解析为"))
        qi.addWidget(self.sb_fa_parse_kind)
        qi.addSpacing(12)
        qi.addWidget(self._pbtn("解析至测试结果", self._fourth_axis_parse_to_result))
        qi.addWidget(self._pbtn("填入示例帧", self._fourth_axis_fill_example))
        qi.addStretch(1)
        quick.setLayout(qi)
        lay.addWidget(quick)
        seg = QGroupBox("帧数据（发送 9B / 接收 14B 十六进制）")
        seg_l = QVBoxLayout(seg)
        w, self.sb_fa_segment_text = make_scroll_text(seg, height_lines=5, read_only=False, max_width=420)
        seg_l.addWidget(w, 0, Qt.AlignmentFlag.AlignLeft)
        seg_l.addLayout(
            self._btn_row(
                self._pbtn("生成帧并发送", self._fourth_axis_generate_and_send),
                self._pbtn("解析至测试结果", self._fourth_axis_parse_to_result),
            )
        )
        lay.addWidget(seg)
        self._add_raw_block(
            lay, "sb_fa_raw_var", self._fourth_axis_send_raw,
            self._fourth_axis_parse_to_result, "解析协议（第四轴）",
        )
        lay.addStretch()

    def create_electric_vise_tab(self):
        """创建电动虎钳组帧、解析和示例子页。"""
        lay = self._scroll_tab("电动虎钳")
        lay.addWidget(
            QLabel(
                "电动虎钳：发送/接收整帧均为 14B（设备 0x05，MODBUS CRC）。"
                "轮询发送：步进运动状态、步数、速度、编码器变化值。"
            )
        )
        quick_poll = QGroupBox("轮询组帧（协议表 byte5～byte10，整帧 14B，MODBUS CRC）")
        qpi = QVBoxLayout(quick_poll)
        qpi.addLayout(
            self._btn_row(
                self._pbtn("生成帧并发送", self._electric_vise_generate_and_send),
                self._pbtn("从下方读回参数", self._electric_vise_load_params_from_hex),
            )
        )
        build_electric_vise_poll_fields(self, qpi)
        lay.addWidget(quick_poll)
        quick = QGroupBox("快捷操作（右侧「测试结果」）")
        qi = QHBoxLayout()
        qi.setSpacing(10)
        qi.setContentsMargins(0, 4, 0, 4)
        self.sb_ev_parse_kind = QComboBox()
        self.sb_ev_parse_kind.addItems(["轮询发送", "轮询接收"])
        tune_form_control(self.sb_ev_parse_kind, chars=6, fixed=True)
        qi.addWidget(QLabel("解析为"))
        qi.addWidget(self.sb_ev_parse_kind)
        qi.addSpacing(12)
        qi.addWidget(self._pbtn("解析至测试结果", self._electric_vise_parse_to_result))
        qi.addWidget(self._pbtn("填入示例帧", self._electric_vise_fill_example))
        qi.addStretch(1)
        quick.setLayout(qi)
        lay.addWidget(quick)
        seg = QGroupBox("帧数据")
        seg_l = QVBoxLayout(seg)
        w, self.sb_ev_segment_text = make_scroll_text(seg, height_lines=5, read_only=False, max_width=420)
        seg_l.addWidget(w, 0, Qt.AlignmentFlag.AlignLeft)
        seg_l.addLayout(
            self._btn_row(
                self._pbtn("生成帧并发送", self._electric_vise_generate_and_send),
                self._pbtn("解析至测试结果", self._electric_vise_parse_to_result),
            )
        )
        lay.addWidget(seg)
        self._add_raw_block(
            lay, "sb_ev_raw_var", self._electric_vise_send_raw,
            self._electric_vise_parse_to_result, "解析协议（电动虎钳）",
        )
        lay.addStretch()

    def create_reserve_tab5(self):
        """创建第五个预留功能子页。"""
        tab = QWidget()
        self.sb_notebook.addTab(tab, "预留功能5")
        QVBoxLayout(tab).addWidget(QLabel("该功能暂未实现"))

    def create_reserve_tab6(self):
        """创建第六个预留功能子页。"""
        tab = QWidget()
        self.sb_notebook.addTab(tab, "预留功能6")
        QVBoxLayout(tab).addWidget(QLabel("该功能暂未实现"))

    def _poll_get_combo_int(self, key: str) -> int:
        """读取刀库轮询下拉框的整数取值。"""
        return combo_int(self._poll_combos[key])

    def _poll_get_spin_int(self, key: str) -> int:
        """读取刀库轮询数值控件的整数取值。"""
        return spin_int(self._poll_spinboxes[key])

    def _poll_set_combo(self, key: str, value: int, pairs: list[tuple[str, int]]) -> None:
        """设置刀库轮询下拉框到指定协议值。"""
        set_combo(self._poll_combos[key], value, pairs)

    def _poll_set_spin(self, key: str, value: int) -> None:
        """设置刀库轮询数值控件到指定值。"""
        set_spin(self._poll_spinboxes[key], value)

    def _reset_tool_changer_poll_defaults(self) -> None:
        """轮询组帧区恢复默认：舵机速度 1000、亮度/RFID 功率 20，其余数值与下拉均为 0。"""
        try:
            self._poll_set_combo("reset", 0, self._tc_reset_pairs)
            self._poll_set_combo("door", 0, self._tc_door_pairs)
            self._poll_set_spin("sp_speed", 1000)
            for i in range(1, 6):
                self._poll_set_combo(f"light{i}", 0, self._tc_light_pairs)
            self._poll_set_spin("rfid_pose", 0)
            self._poll_set_spin("rfid_power", 20)
            self._poll_set_spin("tool_slot", 0)
            self._poll_set_spin("tool_type", 0)
            self._poll_set_spin("tool_diameter_dec", 0)
            self._poll_set_spin("tool_pitch_dec", 0)
            self._poll_set_spin("blade_count", 0)
            self._poll_set_spin("blade_length", 0)
            self._poll_set_spin("handle_diameter", 0)
            self._poll_set_spin("total_length", 0)
            self._poll_set_spin("time_used", 0)
        except (KeyError, RuntimeError) as e:
            self.log(f"重置刀库轮询参数失败: {e}", level="ERROR")
            return
        self.log(
            "刀库轮询参数已重置为默认（舵机速度=1000，亮度/RFID功率=20，其余为 0）"
        )

    def _tool_changer_frame_from_ui(self) -> bytes:
        """由刀库轮询区参数组完整 36B FE FE 帧（设备 0x01、CMD 0x01，MODBUS CRC + FA）。"""
        sp = min(65535, max(0, self._poll_get_spin_int("sp_speed")))
        lights = [self._poll_get_combo_int(f"light{i}") & 0xFF for i in range(1, 6)]
        v_rfid = self._poll_get_spin_int("rfid_power")
        br = min(255, max(0, v_rfid))
        rfp = min(20, max(0, v_rfid))
        wn = min(5, max(0, self._poll_get_spin_int("tool_slot")))
        d_u32 = max(0, min(0xFFFFFFFF, self._poll_get_spin_int("tool_diameter_dec")))
        p_u32 = max(0, min(0xFFFFFFFF, self._poll_get_spin_int("tool_pitch_dec")))
        tool_diameter = tuple(int.to_bytes(d_u32, 4, "little"))
        tool_pitch = tuple(int.to_bytes(p_u32, 4, "little"))
        p = PollSendPayload(
            reset_servo_zero=self._poll_get_combo_int("reset"),
            door_switch=self._poll_get_combo_int("door"),
            servo_speed_hi=(sp >> 8) & 0xFF,
            servo_speed_lo=sp & 0xFF,
            light1=lights[0],
            light2=lights[1],
            light3=lights[2],
            light4=lights[3],
            light5=lights[4],
            brightness=br,
            rfid_power=rfp,
            write_tool_no=wn,
            tool_class=self._poll_get_spin_int("tool_type") & 0xFF,
            angle=self._poll_get_spin_int("rfid_pose") & 0xFF,
            tool_diameter=tool_diameter,
            tool_pitch=tool_pitch,
            usage_time=self._poll_get_spin_int("time_used") & 0xFFFF,
            blade_count=self._poll_get_spin_int("blade_count") & 0xFF,
            edge_length=self._poll_get_spin_int("blade_length") & 0xFF,
            shank_diameter=self._poll_get_spin_int("handle_diameter") & 0xFF,
            total_length=self._poll_get_spin_int("total_length") & 0xFF,
        )
        seg = build_poll_send_segment(0x01, 0x01, p)
        return build_frame(seg)

    def _read_tool_changer_hex(self) -> bytes:
        """优先从「发送帧」读十六进制，失败或为空则读「备用发送」。"""
        if self.sb_segment_text is not None:
            t = self.sb_segment_text.toPlainText().strip()
            if t:
                return parse_hex_bytes(t)
        if self.sb_raw_var is not None:
            t = (self.sb_raw_var.text() or "").strip()
            if t:
                return parse_hex_bytes(t)
        raise ValueError("请输入十六进制数据")

    def _read_spindle_end_hex(self) -> bytes:
        """优先从「帧数据」文本框读十六进制，失败或为空则读「备用发送」。"""
        if self.sb_se_segment_text is not None:
            t = self.sb_se_segment_text.toPlainText().strip()
            if t:
                return parse_hex_bytes(t)
        if self.sb_se_raw_var is not None:
            t = (self.sb_se_raw_var.text() or "").strip()
            if t:
                return parse_hex_bytes(t)
        raise ValueError("请输入十六进制数据")

    def _spindle_end_generate_and_send(self):
        """按上方参数组帧并写入「发送帧」后下发。"""
        try:
            frame = self._spindle_end_frame_from_ui()
        except (ValueError, KeyError) as e:
            self.log(f"主轴末端组帧失败: {e}", level="ERROR")
            return
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_se_segment_text is not None:
            self.sb_se_segment_text.clear()
            self.sb_se_segment_text.appendPlainText( hex_s + "\n")
        self.send_command(hex_s)
        self.log(f"已生成并发送主轴末端帧: {hex_s}")

    def _spindle_end_load_params_from_hex(self):
        """从「发送帧」文本框读入 21B 帧并回填上方参数。"""
        if self.sb_se_segment_text is None:
            self.log("发送帧文本框未初始化", level="ERROR")
            return
        t = self.sb_se_segment_text.toPlainText().strip()
        if not t:
            self.log("请先在「发送帧」中粘贴十六进制", level="ERROR")
            return
        try:
            raw = parse_hex_bytes(t)
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != SPINDLE_END_FE_FRAME_SIZE:
            self.log(
                f"须为 {SPINDLE_END_FE_FRAME_SIZE} 字节，当前 {len(raw)}",
                level="ERROR",
            )
            return
        ok, msg = verify_spindle_end_frame(raw)
        if not ok:
            self.log(f"帧未通过校验，仍尝试回填: {msg}", level="ERROR")
        s = raw[2 : 2 + SPINDLE_END_FE_SEGMENT_LEN]
        self._se_set_combo("se_probe", s[3], self._se_probe_pairs)
        self._se_set_combo("se_pull", s[4], self._se_pull_pairs)
        lb = s[5]
        self._se_set_combo("se_light", (lb >> 1) & 1, self._se_onoff_pairs)
        self._se_set_combo("se_laser_sw", lb & 1, self._se_onoff_pairs)
        self._se_set_spin("se_probe_steps", (s[6] << 8) | s[7])
        self._se_set_spin("se_probe_spd", (s[8] << 8) | s[9])
        self._se_set_spin("se_pull_steps", (s[10] << 8) | s[11])
        self._se_set_spin("se_pull_spd", (s[12] << 8) | s[13])
        self._se_set_spin("se_fan", min(100, max(0, s[14])))
        self._se_set_spin("se_laser_pwm", min(255, max(0, s[15])))
        self.log("已从下方发送帧读回主轴末端参数")

    def _spindle_end_parse_to_result(self):
        """将当前输入解析为字段说明并写入右侧测试结果。"""
        try:
            raw = self._read_spindle_end_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        text = describe_spindle_end_feedback(raw)
        self.log("已解析主轴末端轮询帧")
        if self.result_text is not None:
            self.parent.insert_test_result_block(self.result_text, text + "\n\n")
            self._end_result()

    def _spindle_end_fill_example(self):
        """填入一条 CRC 正确的示例轮询帧（设备 0x03，参数全 0）。"""
        frame = build_spindle_end_example_feedback()
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_se_segment_text is not None:
            self.sb_se_segment_text.clear()
            self.sb_se_segment_text.appendPlainText( hex_s + "\n")
        self.log(f"已填入示例主轴末端轮询帧: {hex_s}")

    def _spindle_end_send_raw(self):
        """发送主轴末端页输入的原始十六进制数据。"""
        raw_data = (
            (self.sb_se_raw_var.text() if self.sb_se_raw_var is not None else "") or ""
        ).strip()
        if raw_data:
            self.log(f"发送原始十六进制(主轴末端页): {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _sub_controller_generate_and_send(self):
        """按上方参数组帧并写入「发送帧」后下发。"""
        try:
            frame = self._sub_controller_frame_from_ui()
        except (ValueError, KeyError) as e:
            self.log(f"副控制器组帧失败: {e}", level="ERROR")
            return
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_sc_segment_text is not None:
            self.sb_sc_segment_text.clear()
            self.sb_sc_segment_text.appendPlainText( hex_s + "\n")
        self.send_command(hex_s)
        self.log(f"已生成并发送副控制器帧: {hex_s}")

    def _sub_controller_load_params_from_hex(self):
        """从「发送帧」文本框读入 21B 帧并回填上方参数。"""
        if self.sb_sc_segment_text is None:
            self.log("发送帧文本框未初始化", level="ERROR")
            return
        t = self.sb_sc_segment_text.toPlainText().strip()
        if not t:
            self.log("请先在「发送帧」中粘贴十六进制", level="ERROR")
            return
        try:
            raw = parse_hex_bytes(t)
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != SPINDLE_END_FE_FRAME_SIZE:
            self.log(
                f"须为 {SPINDLE_END_FE_FRAME_SIZE} 字节，当前 {len(raw)}",
                level="ERROR",
            )
            return
        ok, msg = verify_sub_controller_frame(raw)
        if not ok:
            self.log(f"帧未通过校验，仍尝试回填: {msg}", level="ERROR")
        s = raw[2 : 2 + SPINDLE_END_FE_SEGMENT_LEN]
        self._sc_set_spin("sc_l1n", s[3])
        self._sc_set_combo("sc_l1c", s[4], self._sc_color_pairs)
        self._sc_set_spin("sc_l2n", s[5])
        self._sc_set_combo("sc_l2c", s[6], self._sc_color_pairs)
        self._sc_set_spin("sc_bright", min(255, max(0, s[7])))
        sol_w = (s[8] << 8) | s[9]
        for i, name in enumerate(SUB_CTRL_SOLENOID_BIT_NAMES):
            self._sc_sol_vars[name].setChecked(bool((sol_w >> i) & 1))
        for key, idx in (
            ("sc_sf", 10),
            ("sc_sl", 11),
            ("sc_sr", 12),
        ):
            self._sc_set_combo(key, min(2, max(0, s[idx])), self._sc_screw_pairs)
        self._sc_set_spin("sc_rpm_f", min(100, max(0, s[13])))
        self._sc_set_spin("sc_rpm_l", min(100, max(0, s[14])))
        self._sc_set_spin("sc_rpm_r", min(100, max(0, s[15])))
        self.log("已从下方发送帧读回副控制器参数")

    def _read_sub_controller_hex(self) -> bytes:
        """优先从「帧数据」文本框读十六进制，失败或为空则读「备用发送」。"""
        if self.sb_sc_segment_text is not None:
            t = self.sb_sc_segment_text.toPlainText().strip()
            if t:
                return parse_hex_bytes(t)
        if self.sb_sc_raw_var is not None:
            t = (self.sb_sc_raw_var.text() or "").strip()
            if t:
                return parse_hex_bytes(t)
        raise ValueError("请输入十六进制数据")

    def _sub_controller_parse_to_result(self):
        """按「解析为」将当前输入解析并写入右侧测试结果。"""
        try:
            raw = self._read_sub_controller_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        kind = (
            self.sb_sc_parse_kind.currentText()
            if self.sb_sc_parse_kind is not None
            else "轮询发送"
        )
        if kind == "反馈回传":
            text = describe_sub_controller_feedback(raw)
            self.log("已解析副控制器板·反馈回传")
        else:
            text = describe_sub_controller_poll_send(raw)
            self.log("已解析副控制器板·轮询发送")
        if self.result_text is not None:
            self.parent.insert_test_result_block(self.result_text, text + "\n\n")
            self._end_result()

    def _sub_controller_fill_example(self):
        """填入 CRC 正确的示例帧（设备 0x03，数据区全 0）。"""
        frame = build_sub_controller_example_frame()
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_sc_segment_text is not None:
            self.sb_sc_segment_text.clear()
            self.sb_sc_segment_text.appendPlainText( hex_s + "\n")
        self.log(f"已填入示例副控制器板帧: {hex_s}")

    def _sub_controller_send_raw(self):
        """发送副控制器板页输入的原始十六进制数据。"""
        raw_data = (
            (self.sb_sc_raw_var.text() if self.sb_sc_raw_var is not None else "") or ""
        ).strip()
        if raw_data:
            self.log(f"发送原始十六进制(副控制器板页): {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _send_built_frame(self) -> bool:
        """按刀库轮询区参数组帧、写入「发送帧」并下发（与主轴/副控子页行为一致）。"""
        try:
            frame = self._tool_changer_frame_from_ui()
        except (ValueError, KeyError) as e:
            self.log(f"刀库组帧失败: {e}", level="ERROR")
            return False
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_segment_text is not None:
            self.sb_segment_text.clear()
            self.sb_segment_text.appendPlainText( hex_s + "\n")
        self.send_command(hex_s)
        self.log(f"已生成并发送刀库轮询帧: {hex_s}")
        return True

    def _load_poll_params_from_hex(self):
        """从「发送帧」读入 36B 轮询帧并回填刀库区参数（长度字节 0x21）。"""
        if self.sb_segment_text is None:
            self.log("发送帧文本框未初始化", level="ERROR")
            return
        t = self.sb_segment_text.toPlainText().strip()
        if not t:
            self.log("请先在「发送帧」中粘贴十六进制", level="ERROR")
            return
        try:
            raw = parse_hex_bytes(t)
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != POLL_SEND_FRAME_SIZE:
            self.log(
                f"须为 {POLL_SEND_FRAME_SIZE} 字节，当前 {len(raw)}",
                level="ERROR",
            )
            return
        ok, msg = verify_poll_send_frame(raw)
        if not ok:
            self.log(f"帧未通过 CRC 等校验，仍尝试回填: {msg}", level="ERROR")
        data_28 = raw[5:33]  # segment[3:31] → 28 字节数据区
        p = PollSendPayload.from_bytes(data_28)
        self._poll_set_combo("reset", p.reset_servo_zero, self._tc_reset_pairs)
        self._poll_set_combo("door", p.door_switch, self._tc_door_pairs)
        sp_c = ((p.servo_speed_hi & 0xFF) << 8) | (p.servo_speed_lo & 0xFF)
        self._poll_set_spin("sp_speed", min(65535, sp_c))
        for i, attr in enumerate(
            ("light1", "light2", "light3", "light4", "light5"), start=1
        ):
            self._poll_set_combo(
                f"light{i}", getattr(p, attr) & 0xFF, self._tc_light_pairs
            )
        # 界面单格「亮度RFID功率」组帧时映射到 brightness；读回时填亮度
        self._poll_set_spin("rfid_power", p.brightness)
        self._poll_set_spin("tool_slot", p.write_tool_no)
        self._poll_set_spin("rfid_pose", p.angle)
        self._poll_set_spin("tool_type", p.tool_class)
        self._poll_set_spin(
            "tool_diameter_dec", int.from_bytes(bytes(p.tool_diameter), "little")
        )
        self._poll_set_spin(
            "tool_pitch_dec", int.from_bytes(bytes(p.tool_pitch), "little")
        )
        self._poll_set_spin("time_used", p.usage_time)
        self._poll_set_spin("blade_count", p.blade_count)
        self._poll_set_spin("blade_length", p.edge_length)
        self._poll_set_spin("handle_diameter", p.shank_diameter)
        self._poll_set_spin("total_length", p.total_length)
        self.log("已从下方发送帧读回刀库轮询参数")

    def _tc_set_auto_ui(self, running: bool) -> None:
        """按自动任务运行状态启用或禁用刀库自动测试按钮。"""
        st = not running
        if getattr(self, "_tc_btn_door", None) is not None:
            self._tc_btn_door.setEnabled(st)
        if getattr(self, "_tc_btn_light_same", None) is not None:
            self._tc_btn_light_same.setEnabled(st)
        if getattr(self, "_tc_btn_light_mixed", None) is not None:
            self._tc_btn_light_mixed.setEnabled(st)
        if getattr(self, "_tc_btn_write_tool", None) is not None:
            self._tc_btn_write_tool.setEnabled(st)
        if getattr(self, "_tc_btn_door_light", None) is not None:
            self._tc_btn_door_light.setEnabled(st)

    def _tc_user_stop(self) -> None:
        """停止当前刀库自动任务并恢复按钮状态。"""
        if self._tc_auto_after_id is not None:
            try:
                self.parent.cancel_scheduled_ui(self._tc_auto_after_id)
            except (RuntimeError, ValueError, TypeError):
                pass
        self._tc_auto_after_id = None
        self._tc_door_st = None
        self._tc_light_st = None
        self._tc_write_tool_st = None
        self._tc_door_light_st = None
        self._tc_set_auto_ui(False)
        self.log("刀库自动: 已停止。")

    def _tc_finish_auto(self, msg: str) -> None:
        """结束刀库自动任务、清理状态并输出完成消息。"""
        if self._tc_auto_after_id is not None:
            try:
                self.parent.cancel_scheduled_ui(self._tc_auto_after_id)
            except (RuntimeError, ValueError, TypeError):
                pass
        self._tc_auto_after_id = None
        self._tc_door_st = None
        self._tc_light_st = None
        self._tc_write_tool_st = None
        self._tc_door_light_st = None
        self._tc_set_auto_ui(False)
        if msg:
            self.log(msg)

    def _tc_start_door_light_combined_auto(self) -> None:
        """同一步进间隔内：交替开关门 + 按「不同色」灯序变色，每步一次组帧发送。"""
        if (
            self._tc_door_st is not None
            or self._tc_light_st is not None
            or self._tc_write_tool_st is not None
            or self._tc_door_light_st is not None
            or self._tc_auto_after_id is not None
        ):
            self.log("刀库自动: 已有任务在运行，请先停止。", level="ERROR")
            return
        try:
            interval_ms = int((self._tc_var_interval_ms.text() or "500").strip())
            n_pairs = int((self._tc_var_door_pairs.text() or "1").strip())
            n_rounds = int((self._tc_var_light_rounds.text() or "1").strip())
        except ValueError:
            self.log(
                "刀库自动[开关门+灯]: 步进间隔、门次数、5灯轮次须为整数。",
                level="ERROR",
            )
            return
        if not (50 <= interval_ms <= 120000):
            self.log("刀库自动: 步进间隔须在 50~120000 ms。", level="ERROR")
            return
        if not (1 <= n_pairs <= 10000):
            self.log("刀库自动: 完整开→关次数须在 1～10000。", level="ERROR")
            return
        if not (1 <= n_rounds <= 1000):
            self.log("刀库自动: 5灯轮次须在 1～1000。", level="ERROR")
            return
        patterns = _TC_AUTO_LIGHT_PATTERNS_MIXED
        n_pair_sends = 2 * n_pairs
        n_light_sends = n_rounds * len(patterns)
        max_steps = max(n_pair_sends, n_light_sends)
        self._tc_door_light_st = {
            "step": 0,
            "max_steps": max_steps,
            "interval_ms": interval_ms,
            "n_pair_sends": n_pair_sends,
            "patterns": patterns,
        }
        self._tc_set_auto_ui(True)
        self.log(
            f"刀库自动[开关门+变灯色]: 共 {max_steps} 步（门 {n_pair_sends} 次开关发送，"
            f"灯 {n_light_sends} 步不同色轮），间隔 {interval_ms} ms；"
            "每步舵机速度=1000、亮度/RFID功率=20。"
        )
        self._tc_door_light_combined_step()

    def _tc_door_light_combined_step(self) -> None:
        """执行开关门和灯色联动自动测试的一步。"""
        st = self._tc_door_light_st
        if st is None:
            return
        if st["step"] >= st["max_steps"]:
            self._tc_finish_auto("刀库自动[开关门+变灯色]: 已完成。")
            return
        s = st["step"]
        nps = st["n_pair_sends"]
        if s < nps:
            if s % 2 == 0:
                self._poll_set_combo("door", 1, self._tc_door_pairs)
            else:
                self._poll_set_combo("door", 0, self._tc_door_pairs)
        else:
            self._poll_set_combo("door", 0, self._tc_door_pairs)
        self._poll_set_spin("sp_speed", 1000)
        self._poll_set_spin("rfid_power", 20)
        pats = st["patterns"]
        pat = pats[s % len(pats)]
        for i, v in enumerate(pat, start=1):
            self._poll_set_combo(f"light{i}", v, self._tc_light_pairs)
        if not self._send_built_frame():
            self._tc_finish_auto("刀库自动[开关门+变灯色]: 组帧失败，已中止。")
            return
        door_note = (
            "门:开"
            if s < nps and s % 2 == 0
            else ("门:关" if s < nps else "门:关(门序已结束)")
        )
        self.log(
            f"刀库自动[开关门+变灯色]: 第 {s + 1}/{st['max_steps']} 步 {door_note} "
            f"灯1~5={pat}"
        )
        st["step"] += 1
        if st["step"] >= st["max_steps"]:
            self._tc_finish_auto("刀库自动[开关门+变灯色]: 已完成。")
            return
        self._tc_auto_after_id = self.parent.schedule_ui(
            st["interval_ms"], self._tc_door_light_combined_step
        )

    def _tc_randomize_poll_tool_geometry(self) -> None:
        """刀类=1，直径/螺距/刃数/刃长/柄径/总长/使用时间随机（不改门、灯、舵机速度等）。"""
        self._poll_set_spin("tool_type", 1)
        self._poll_set_spin("tool_diameter_dec", random.getrandbits(32))
        self._poll_set_spin("tool_pitch_dec", random.getrandbits(32))
        self._poll_set_spin("blade_count", random.randint(0, 255))
        self._poll_set_spin("blade_length", random.randint(0, 255))
        self._poll_set_spin("handle_diameter", random.randint(0, 255))
        self._poll_set_spin("total_length", random.randint(0, 255))
        self._poll_set_spin("time_used", random.randint(0, 65535))

    def _tc_write_tool_resolve_slot(self, st: dict) -> int:
        """按自动写刀模式解析本次写入刀号。"""
        mode = st["mode"]
        if mode == "fixed":
            return max(1, min(5, int(st["fixed_slot"])))
        if mode == "poll":
            return (st["step"] % 5) + 1
        return random.randint(1, 5)

    def _tc_start_write_tool_auto(self) -> None:
        """启动刀库自动写刀测试。"""
        if (
            self._tc_door_st is not None
            or self._tc_light_st is not None
            or self._tc_write_tool_st is not None
            or self._tc_door_light_st is not None
            or self._tc_auto_after_id is not None
        ):
            self.log("刀库自动: 已有任务在运行，请先停止。", level="ERROR")
            return
        mode = self._tc_write_tool_mode_value()
        if mode not in ("fixed", "poll", "random"):
            mode = "fixed"
        try:
            interval_ms = int((self._tc_var_interval_ms.text() or "500").strip())
            n_send = int((self._tc_var_write_tool_count.text() or "30").strip())
            fixed_slot = int((self._tc_var_write_tool_fixed_slot.text() or "1").strip())
        except ValueError:
            self.log(
                "刀库自动[写刀]: 步进间隔、发送次数、固定刀号须为整数。",
                level="ERROR",
            )
            return
        if not (50 <= interval_ms <= 120000):
            self.log("刀库自动: 步进间隔须在 50~120000 ms。", level="ERROR")
            return
        if not (1 <= n_send <= 10000):
            self.log("刀库自动[写刀]: 发送次数须在 1～10000。", level="ERROR")
            return
        if mode == "fixed" and not (1 <= fixed_slot <= 5):
            self.log("刀库自动[写刀]: 固定刀号须在 1～5。", level="ERROR")
            return
        fixed_slot = max(1, min(5, fixed_slot))
        self._tc_write_tool_st = {
            "mode": mode,
            "step": 0,
            "max_steps": n_send,
            "interval_ms": interval_ms,
            "fixed_slot": fixed_slot,
        }
        self._tc_set_auto_ui(True)
        mode_cn = {"fixed": "固定刀号", "poll": "轮询1～5", "random": "随机刀号"}[mode]
        self.log(
            f"刀库自动[写刀·{mode_cn}]: 共 {n_send} 次，间隔 {interval_ms} ms；"
            "写入刀号按模式；刀类=1；直径/螺距/刃数/刃长/柄径/总长/使用时间每步随机。"
        )
        self._tc_write_tool_auto_step()

    def _tc_write_tool_auto_step(self) -> None:
        """执行自动写刀测试的一步组帧发送。"""
        st = self._tc_write_tool_st
        if st is None:
            return
        if st["step"] >= st["max_steps"]:
            self._tc_finish_auto("刀库自动[写刀]: 已完成。")
            return
        slot = self._tc_write_tool_resolve_slot(st)
        self._poll_set_spin("tool_slot", slot)
        self._tc_randomize_poll_tool_geometry()
        if not self._send_built_frame():
            self._tc_finish_auto("刀库自动[写刀]: 组帧失败，已中止。")
            return
        mode_cn = {
            "fixed": "固定刀号",
            "poll": "轮询1～5",
            "random": "随机刀号",
        }[st["mode"]]
        self.log(
            f"刀库自动[写刀·{mode_cn}]: 第 {st['step'] + 1}/{st['max_steps']} 次 "
            f"写入刀号={slot} 刀类=1（几何与使用时间已随机）"
        )
        st["step"] += 1
        if st["step"] >= st["max_steps"]:
            self._tc_finish_auto("刀库自动[写刀]: 已完成。")
            return
        self._tc_auto_after_id = self.parent.schedule_ui(
            st["interval_ms"], self._tc_write_tool_auto_step
        )

    def _tc_start_door_auto(self) -> None:
        """启动刀库自动开关门测试。"""
        if (
            self._tc_door_st is not None
            or self._tc_light_st is not None
            or self._tc_write_tool_st is not None
            or self._tc_door_light_st is not None
            or self._tc_auto_after_id is not None
        ):
            self.log("刀库自动: 已有任务在运行，请先停止。", level="ERROR")
            return
        try:
            interval_ms = int((self._tc_var_interval_ms.text() or "500").strip())
            n_pairs = int((self._tc_var_door_pairs.text() or "1").strip())
        except ValueError:
            self.log("刀库自动: 步进间隔、门次数 须为整数。", level="ERROR")
            return
        if not (50 <= interval_ms <= 120000):
            self.log("刀库自动: 步进间隔须在 50~120000 ms。", level="ERROR")
            return
        if not (1 <= n_pairs <= 10000):
            self.log("刀库自动: 完整开→关次数须在 1~10000。", level="ERROR")
            return
        self._tc_door_st = {
            "phase": 0,
            "cycle": 0,
            "target": n_pairs,
            "interval_ms": interval_ms,
        }
        self._tc_set_auto_ui(True)
        self.log(
            f"刀库自动[开关门]: 开始，共 {n_pairs} 次开→关，间隔 {interval_ms} ms；"
            "每步固定舵机速度=1000。"
        )
        self._tc_door_auto_step()

    def _tc_door_auto_step(self) -> None:
        """执行刀库自动开关门测试的一步。"""
        if self._tc_door_st is None:
            return
        s = self._tc_door_st
        self._poll_set_spin("sp_speed", 1000)
        if s["phase"] == 0:
            self._poll_set_combo("door", 1, self._tc_door_pairs)
            if not self._send_built_frame():
                self._tc_finish_auto("刀库自动[开关门]: 组帧失败，已中止。")
                return
            self.log(
                f"刀库自动[开关门]: 开门 第 {s['cycle'] + 1}/{s['target']} 次"
            )
            s["phase"] = 1
        else:
            self._poll_set_combo("door", 0, self._tc_door_pairs)
            if not self._send_built_frame():
                self._tc_finish_auto("刀库自动[开关门]: 组帧失败，已中止。")
                return
            s["cycle"] += 1
            s["phase"] = 0
            self.log(
                f"刀库自动[开关门]: 关门 已结束第 {s['cycle']}/{s['target']} 次"
            )
            if s["cycle"] >= s["target"]:
                self._tc_finish_auto("刀库自动[开关门]: 已完成。")
                return
        self._tc_auto_after_id = self.parent.schedule_ui(
            s["interval_ms"], self._tc_door_auto_step
        )

    def _tc_start_light_same_auto(self) -> None:
        """启动五灯同色变色自动测试。"""
        self._tc_start_light_auto_core(
            _TC_AUTO_LIGHT_PATTERNS_SAME,
            "5灯同色",
        )

    def _tc_start_light_mixed_auto(self) -> None:
        """启动五灯不同色变色自动测试。"""
        self._tc_start_light_auto_core(
            _TC_AUTO_LIGHT_PATTERNS_MIXED,
            "5灯不同色",
        )

    def _tc_start_light_auto_core(
        self,
        patterns: tuple[tuple[int, int, int, int, int], ...],
        mode_name: str,
    ) -> None:
        """按指定灯色模式启动刀库灯光自动测试。"""
        if (
            self._tc_door_st is not None
            or self._tc_light_st is not None
            or self._tc_write_tool_st is not None
            or self._tc_door_light_st is not None
            or self._tc_auto_after_id is not None
        ):
            self.log("刀库自动: 已有任务在运行，请先停止。", level="ERROR")
            return
        try:
            interval_ms = int((self._tc_var_interval_ms.text() or "500").strip())
            n_rounds = int((self._tc_var_light_rounds.text() or "1").strip())
        except ValueError:
            self.log("刀库自动: 步进间隔、灯轮次 须为整数。", level="ERROR")
            return
        if not (50 <= interval_ms <= 120000):
            self.log("刀库自动: 步进间隔须在 50~120000 ms。", level="ERROR")
            return
        if not (1 <= n_rounds <= 1000):
            self.log("刀库自动: 5灯轮次须在 1~1000。", level="ERROR")
            return
        max_steps = n_rounds * len(patterns)
        self._tc_light_st = {
            "step": 0,
            "max_steps": max_steps,
            "patterns": patterns,
            "interval_ms": interval_ms,
            "mode_name": mode_name,
        }
        self._tc_set_auto_ui(True)
        per_round = len(patterns)
        self.log(
            f"刀库自动[{mode_name}]: 开始，共 {n_rounds} 轮（{per_round} 步/轮 = {max_steps} 次发送），"
            f"间隔 {interval_ms} ms；每步固定「亮度/RFID功率」= 20（否则灯可能不亮）。"
        )
        self._tc_light_auto_step()

    def _tc_light_auto_step(self) -> None:
        """执行刀库灯光自动测试的一步。"""
        if self._tc_light_st is None:
            return
        s = self._tc_light_st
        if s["step"] >= s["max_steps"]:
            self._tc_finish_auto(f"刀库自动[{s['mode_name']}]: 已完成。")
            return
        pats = s["patterns"]
        n_pat = len(pats)
        pat = pats[s["step"] % n_pat]
        rnd = s["step"] // n_pat + 1
        sub = s["step"] % n_pat + 1
        # 组帧时 RFID 功率须为 20 灯才亮（与界面「亮度/RFID功率」单格一致）
        self._poll_set_spin("rfid_power", 20)
        for i, v in enumerate(pat, start=1):
            self._poll_set_combo(f"light{i}", v, self._tc_light_pairs)
        if not self._send_built_frame():
            self._tc_finish_auto(f"刀库自动[{s['mode_name']}]: 组帧失败，已中止。")
            return
        self.log(
            f"刀库自动[{s['mode_name']}]: 第 {rnd} 轮 第 {sub}/{n_pat} 步 颜色(灯1~5)={pat}"
        )
        s["step"] += 1
        if s["step"] >= s["max_steps"]:
            self._tc_finish_auto(f"刀库自动[{s['mode_name']}]: 已完成。")
            return
        self._tc_auto_after_id = self.parent.schedule_ui(
            s["interval_ms"], self._tc_light_auto_step
        )

    def _spindle_end_frame_from_ui(self) -> bytes:
        """根据当前主轴末端板界面参数生成轮询发送帧。"""
        light = combo_int(self._se_combos["se_light"]) & 1
        laser = combo_int(self._se_combos["se_laser_sw"]) & 1
        lights_byte = (light << 1) | laser
        seg = build_spindle_end_poll_segment(
            combo_int(self._se_combos["se_probe"]),
            combo_int(self._se_combos["se_pull"]),
            lights_byte,
            spin_int(self._se_spinboxes["se_probe_steps"]),
            spin_int(self._se_spinboxes["se_probe_spd"]),
            spin_int(self._se_spinboxes["se_pull_steps"]),
            spin_int(self._se_spinboxes["se_pull_spd"]),
            spin_int(self._se_spinboxes["se_fan"]),
            spin_int(self._se_spinboxes["se_laser_pwm"]),
        )
        return build_frame(seg)

    def _se_set_combo(self, key: str, value: int, pairs: list[tuple[str, int]]) -> None:
        """设置主轴末端板下拉框到指定协议值。"""
        set_combo(self._se_combos[key], value, pairs)

    def _se_set_spin(self, key: str, value: int) -> None:
        """设置主轴末端板数值控件到指定值。"""
        set_spin(self._se_spinboxes[key], value)

    def _sub_controller_frame_from_ui(self) -> bytes:
        """根据当前副控制器板界面参数生成轮询发送帧。"""
        n1 = spin_int(self._sc_spinboxes["sc_l1n"])
        n2 = spin_int(self._sc_spinboxes["sc_l2n"])
        if n1 + n2 != SUB_CTRL_LAMP_SUM:
            raise ValueError(f"灯1+灯2 数量须为 {SUB_CTRL_LAMP_SUM}，当前为 {n1 + n2}")
        bits = 0
        for i, name in enumerate(SUB_CTRL_SOLENOID_BIT_NAMES):
            if self._sc_sol_vars[name].isChecked():
                bits |= 1 << i
        seg = build_sub_controller_poll_send_segment(
            n1,
            combo_int(self._sc_combos["sc_l1c"]),
            n2,
            combo_int(self._sc_combos["sc_l2c"]),
            spin_int(self._sc_spinboxes["sc_bright"]),
            bits,
            combo_int(self._sc_combos["sc_sf"]),
            combo_int(self._sc_combos["sc_sl"]),
            combo_int(self._sc_combos["sc_sr"]),
            spin_int(self._sc_spinboxes["sc_rpm_f"]),
            spin_int(self._sc_spinboxes["sc_rpm_l"]),
            spin_int(self._sc_spinboxes["sc_rpm_r"]),
        )
        return build_frame(seg)

    def _sc_set_combo(self, key: str, value: int, pairs: list[tuple[str, int]]) -> None:
        """设置副控制器板下拉框到指定协议值。"""
        set_combo(self._sc_combos[key], value, pairs)

    def _sc_set_spin(self, key: str, value: int) -> None:
        """设置副控制器板数值控件到指定值。"""
        set_spin(self._sc_spinboxes[key], value)

    def _fourth_axis_frame_from_ui(self) -> bytes:
        """根据当前第四轴界面参数生成轮询发送帧。"""
        return build_fourth_axis_send_frame(combo_int(self._fa_combos["fa_enable"]))

    def _fourth_axis_generate_and_send(self):
        """按第四轴参数组帧并写入帧数据后下发。"""
        try:
            frame = self._fourth_axis_frame_from_ui()
        except (ValueError, KeyError) as e:
            self.log(f"第四轴组帧失败: {e}", level="ERROR")
            return
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_fa_segment_text is not None:
            self.sb_fa_segment_text.clear()
            self.sb_fa_segment_text.appendPlainText(hex_s + "\n")
        self.send_command(hex_s)
        self.log(f"已生成并发送第四轴轮询发送帧: {hex_s}")

    def _fourth_axis_load_params_from_hex(self):
        """从帧数据文本框读入第四轴发送帧并回填参数。"""
        if self.sb_fa_segment_text is None:
            self.log("帧数据文本框未初始化", level="ERROR")
            return
        t = self.sb_fa_segment_text.toPlainText().strip()
        if not t:
            self.log("请先在「帧数据」中粘贴十六进制", level="ERROR")
            return
        try:
            raw = parse_hex_bytes(t)
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != FOURTH_AXIS_SEND_FRAME_SIZE:
            self.log(
                f"读回参数须为轮询发送 {FOURTH_AXIS_SEND_FRAME_SIZE} 字节，当前 {len(raw)}",
                level="ERROR",
            )
            return
        ok, msg = verify_fourth_axis_send_frame(raw)
        if not ok:
            self.log(f"帧未通过校验，仍尝试回填: {msg}", level="ERROR")
        set_combo(self._fa_combos["fa_enable"], raw[5] & 0x01, self._fa_enable_pairs)
        self.log("已从下方帧数据读回第四轴步进使能控制")

    def _read_fourth_axis_hex(self) -> bytes:
        """优先从第四轴帧数据文本框读取十六进制，失败则读取备用发送。"""
        if self.sb_fa_segment_text is not None:
            t = self.sb_fa_segment_text.toPlainText().strip()
            if t:
                return parse_hex_bytes(t)
        if self.sb_fa_raw_var is not None:
            t = (self.sb_fa_raw_var.text() or "").strip()
            if t:
                return parse_hex_bytes(t)
        raise ValueError("请输入十六进制数据")

    def _fourth_axis_parse_to_result(self):
        """按解析类型解析第四轴帧并写入测试结果。"""
        try:
            raw = self._read_fourth_axis_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        kind = (
            self.sb_fa_parse_kind.currentText()
            if self.sb_fa_parse_kind is not None
            else "轮询发送"
        )
        if kind == "轮询接收":
            text = describe_fourth_axis_recv(raw)
            self.log("已解析第四轴·轮询接收")
        else:
            text = describe_fourth_axis_send(raw)
            self.log("已解析第四轴·轮询发送")
        if self.result_text is not None:
            self.parent.insert_test_result_block(self.result_text, text + "\n\n")
            self._end_result()

    def _fourth_axis_fill_example(self):
        """按当前解析类型填入第四轴示例帧。"""
        kind = (
            self.sb_fa_parse_kind.currentText()
            if self.sb_fa_parse_kind is not None
            else "轮询发送"
        )
        if kind == "轮询接收":
            frame = build_fourth_axis_example_recv()
            label = "接收"
        else:
            frame = build_fourth_axis_example_send()
            label = "发送"
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_fa_segment_text is not None:
            self.sb_fa_segment_text.clear()
            self.sb_fa_segment_text.appendPlainText(hex_s + "\n")
        self.log(f"已填入第四轴示例（{label}）: {hex_s}")

    def _fourth_axis_send_raw(self):
        """发送第四轴页输入的原始十六进制数据。"""
        raw_data = (
            (self.sb_fa_raw_var.text() if self.sb_fa_raw_var is not None else "") or ""
        ).strip()
        if raw_data:
            self.log(f"发送原始十六进制(第四轴页): {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _electric_vise_frame_from_ui(self) -> bytes:
        """根据当前电动虎钳界面参数生成轮询发送帧。"""
        return build_electric_vise_send_frame(
            combo_int(self._ev_combos["ev_motion"]),
            spin_int(self._ev_spinboxes["ev_steps"]),
            spin_int(self._ev_spinboxes["ev_speed"]),
            spin_int(self._ev_spinboxes["ev_enc"]),
        )

    def _electric_vise_generate_and_send(self):
        """按电动虎钳参数组帧并写入帧数据后下发。"""
        try:
            frame = self._electric_vise_frame_from_ui()
        except (ValueError, KeyError) as e:
            self.log(f"电动虎钳组帧失败: {e}", level="ERROR")
            return
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_ev_segment_text is not None:
            self.sb_ev_segment_text.clear()
            self.sb_ev_segment_text.appendPlainText(hex_s + "\n")
        self.send_command(hex_s)
        self.log(f"已生成并发送电动虎钳帧: {hex_s}")

    def _electric_vise_load_params_from_hex(self):
        """从帧数据文本框读入电动虎钳帧并回填参数。"""
        if self.sb_ev_segment_text is None:
            self.log("帧数据文本框未初始化", level="ERROR")
            return
        t = self.sb_ev_segment_text.toPlainText().strip()
        if not t:
            self.log("请先在「帧数据」中粘贴十六进制", level="ERROR")
            return
        try:
            raw = parse_hex_bytes(t)
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != ELECTRIC_VISE_FRAME_SIZE:
            self.log(f"须为 {ELECTRIC_VISE_FRAME_SIZE} 字节，当前 {len(raw)}", level="ERROR")
            return
        ok, msg = verify_electric_vise_frame(raw)
        if not ok:
            self.log(f"帧未通过校验，仍尝试回填: {msg}", level="ERROR")
        s = raw[2 : 2 + ELECTRIC_VISE_SEGMENT_LEN]
        set_combo(self._ev_combos["ev_motion"], min(4, max(0, s[3])), self._ev_motion_pairs)
        steps = (s[4] << 8) | s[5]
        spd = (s[6] << 8) | s[7]
        set_spin(self._ev_spinboxes["ev_steps"], min(65535, max(0, steps)))
        set_spin(self._ev_spinboxes["ev_speed"], min(65535, max(0, spd)))
        set_spin(self._ev_spinboxes["ev_enc"], min(255, max(0, s[8])))
        self.log("已从下方帧数据读回电动虎钳轮询发送参数")

    def _read_electric_vise_hex(self) -> bytes:
        """优先从电动虎钳帧数据文本框读取十六进制，失败则读取备用发送。"""
        if self.sb_ev_segment_text is not None:
            t = self.sb_ev_segment_text.toPlainText().strip()
            if t:
                return parse_hex_bytes(t)
        if self.sb_ev_raw_var is not None:
            t = (self.sb_ev_raw_var.text() or "").strip()
            if t:
                return parse_hex_bytes(t)
        raise ValueError("请输入十六进制数据")

    def _electric_vise_parse_to_result(self):
        """按解析类型解析电动虎钳帧并写入测试结果。"""
        try:
            raw = self._read_electric_vise_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        if len(raw) != ELECTRIC_VISE_FRAME_SIZE:
            self.log(
                f"电动虎钳：解析需要 {ELECTRIC_VISE_FRAME_SIZE} 字节帧。",
                level="ERROR",
            )
            return
        kind = (
            self.sb_ev_parse_kind.currentText()
            if self.sb_ev_parse_kind is not None
            else "轮询发送"
        )
        if kind == "轮询接收":
            text = describe_electric_vise_recv(raw)
            self.log("已解析电动虎钳·轮询接收")
        else:
            text = describe_electric_vise_send(raw)
            self.log("已解析电动虎钳·轮询发送")
        if self.result_text is not None:
            self.parent.insert_test_result_block(self.result_text, text + "\n\n")
            self._end_result()

    def _electric_vise_fill_example(self):
        """按当前解析类型填入电动虎钳示例帧。"""
        kind = (
            self.sb_ev_parse_kind.currentText()
            if self.sb_ev_parse_kind is not None
            else "轮询发送"
        )
        if kind == "轮询接收":
            frame = build_electric_vise_example_recv()
            label = "接收"
        else:
            frame = build_electric_vise_example_send()
            label = "发送"
        hex_s = " ".join(f"{b:02X}" for b in frame)
        if self.sb_ev_segment_text is not None:
            self.sb_ev_segment_text.clear()
            self.sb_ev_segment_text.appendPlainText(hex_s + "\n")
        self.log(f"已填入电动虎钳示例（{label}）: {hex_s}")

    def _electric_vise_send_raw(self):
        """发送电动虎钳页输入的原始十六进制数据。"""
        raw_data = (
            (self.sb_ev_raw_var.text() if self.sb_ev_raw_var is not None else "") or ""
        ).strip()
        if raw_data:
            self.log(f"发送原始十六进制(电动虎钳页): {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _send_raw_hex(self):
        """发送原始十六进制"""
        raw_data = self.sb_raw_var.text().strip()
        if raw_data:
            self.log(f"发送原始十六进制: {raw_data}")
            self.send_command(raw_data)
        else:
            self.log("请输入要发送的十六进制数据")

    def _parse_raw_protocol(self):
        """根据协议文档解析「发送帧」或「备用发送」中的十六进制（可能多帧 FE FE…FA）。"""
        try:
            raw = self._read_tool_changer_hex()
        except ValueError as e:
            self.log(str(e), level="ERROR")
            return
        parts: list[str] = []
        n = 0
        for fr in iter_frames(raw):
            n += 1
            parts.append(format_single_board_protocol_detail(fr, n))
        if not parts:
            self.log("未解析到有效 FE FE…FA 帧（请检查长度与 CRC）", level="ERROR")
            return
        block = "\n\n".join(parts)
        self.log("已按单板协议解析数据")
        if self.result_text is not None:
            self.parent.insert_test_result_block(self.result_text, block + "\n\n")
            self._end_result()