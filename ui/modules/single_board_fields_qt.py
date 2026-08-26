"""单板测试表单工厂：按协议字段生成轮询发送/接收的 SpinBox、ComboBox 网格。

无独立标签页。``single_board_test.py`` 各子页调用：
``build_poll_fields``（刀库）、``build_spindle_end_poll_fields``、
``build_sub_controller_poll_fields``、``build_fourth_axis_poll_fields``、
``build_electric_vise_poll_fields``。

选项文案与取值来自 ``single_board_protocol``（如副控电磁阀位名）。
``combo_int`` / ``spin_int`` / ``set_combo`` / ``set_spin`` 用于读写控件，
避免各子页重复排版。
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.single_board_protocol import SUB_CTRL_SOLENOID_BIT_NAMES
from ui.qt_style import tune_form_control, tune_spin_box


def _combo_labels(pairs: list[tuple[str, int]]) -> tuple[list[str], dict[int, str]]:
    """把协议选项转换为下拉框显示文本和取值映射。"""
    labels = [f"{v} {t}" for t, v in pairs]
    val_to_label = {v: f"{v} {t}" for t, v in pairs}
    return labels, val_to_label


def _tune_combo(cb: QComboBox, pairs: list[tuple[str, int]]) -> None:
    """按选项文本长度调整下拉框宽度。"""
    labels, _ = _combo_labels(pairs)
    max_len = max(len(label) for label in labels)
    tune_form_control(
        cb,
        chars=min(max_len, 12),
        max_chars=min(max_len + 1, 14),
        fixed=max_len <= 10,
    )


def _tune_spin_widget(
    w: QSpinBox | QLineEdit,
    *,
    min_v: int,
    max_v: int,
    wide: bool = False,
) -> None:
    """按取值范围和显示需求调整数值输入控件宽度。"""
    if isinstance(w, QSpinBox):
        digits = len(str(max(max_v, abs(min_v))))
        tune_spin_box(w, chars=max(3, min(digits, 6)))
    else:
        tune_form_control(w, chars=10 if wide else 5, max_chars=12 if wide else 7, fixed=not wide)


def combo_int(cb: QComboBox) -> int:
    """从下拉框当前文本前缀读取整数值。"""
    return int(cb.currentText().strip().split()[0])


def spin_int(w: QSpinBox | QLineEdit) -> int:
    """从数值框或输入框读取整数值。"""
    if isinstance(w, QLineEdit):
        return int((w.text() or "0").strip())
    return w.value()


def set_combo(cb: QComboBox, value: int, pairs: list[tuple[str, int]]) -> None:
    """按整数值选择下拉框中的协议选项。"""
    _, val_to_label = _combo_labels(pairs)
    if value in val_to_label:
        cb.setCurrentText(val_to_label[value])
    else:
        t0, v0 = pairs[0]
        cb.setCurrentText(f"{v0} {t0}")


def set_spin(w: QSpinBox | QLineEdit, value: int) -> None:
    """将整数值写入数值框或输入框。"""
    if isinstance(w, QLineEdit):
        w.setText(str(value))
    else:
        w.setValue(value)


def add_combo_row(
    parent_layout: QVBoxLayout,
    store: dict,
    key: str,
    label: str,
    pairs: list[tuple[str, int]],
    default_val: int,
    hbox: QHBoxLayout | None = None,
) -> QComboBox:
    """新增一行带标签的协议下拉框并保存引用。"""
    row = QWidget()
    hl = QHBoxLayout(row)
    hl.setContentsMargins(0, 0, 0, 0)
    hl.setSpacing(4)
    hl.addWidget(QLabel(label))
    labels, val_to_label = _combo_labels(pairs)
    cb = QComboBox()
    cb.addItems(labels)
    cb.setCurrentText(val_to_label.get(default_val, labels[0]))
    _tune_combo(cb, pairs)
    store[key] = cb
    hl.addWidget(cb)
    hl.addStretch(1)
    if hbox is not None:
        hbox.addWidget(row)
    else:
        parent_layout.addWidget(row)
    return cb


def add_spin_row(
    parent_layout: QVBoxLayout,
    store: dict,
    key: str,
    label: str,
    min_v: int,
    max_v: int,
    default: int,
    hbox: QHBoxLayout | None = None,
    wide: bool = False,
) -> QSpinBox | QLineEdit:
    """新增一行带标签的协议数值输入控件并保存引用。"""
    row = QWidget()
    hl = QHBoxLayout(row)
    hl.setContentsMargins(0, 0, 0, 0)
    hl.setSpacing(4)
    hl.addWidget(QLabel(label))
    if max_v > 2147483647:
        w: QSpinBox | QLineEdit = QLineEdit(str(default))
    else:
        sp = QSpinBox()
        sp.setRange(min_v, max_v)
        sp.setValue(default)
        w = sp
    _tune_spin_widget(w, min_v=min_v, max_v=max_v, wide=wide)
    store[key] = w
    hl.addWidget(w)
    hl.addStretch(1)
    if hbox is not None:
        hbox.addWidget(row)
    else:
        parent_layout.addWidget(row)
    return w


def build_poll_fields(mod, lay: QVBoxLayout) -> None:
    """构建刀库轮询发送参数字段。"""
    outer = QWidget()
    outer_v = QVBoxLayout(outer)
    outer_v.setSpacing(4)
    row1 = QHBoxLayout()
    row1.setSpacing(6)
    row2 = QGridLayout()
    row2.setHorizontalSpacing(8)

    g1 = QGroupBox("运动 / 门 / 速度")
    g1l = QVBoxLayout(g1)
    g1l.setSpacing(2)
    mod._tc_reset_pairs = [("不校准", 0), ("校准", 1)]
    mod._tc_door_pairs = [("关", 0), ("开", 1), ("不控制", 2)]
    add_combo_row(g1l, mod._poll_combos, "reset", "重置舵机零位", mod._tc_reset_pairs, 0)
    add_combo_row(g1l, mod._poll_combos, "door", "刀库门开关", mod._tc_door_pairs, 2)
    add_spin_row(g1l, mod._poll_spinboxes, "sp_speed", "舵机速度(十进制)", 0, 65535, 100)
    row1.addWidget(g1, 0)

    g2 = QGroupBox("灯1～灯5 颜色")
    g2l = QVBoxLayout(g2)
    g2l.setSpacing(2)
    mod._tc_light_pairs = [
        ("不亮", 0), ("1-绿", 1), ("2-红", 2), ("3-蓝", 3), ("4-白", 4),
    ]
    for i in range(1, 6):
        add_combo_row(g2l, mod._poll_combos, f"light{i}", f"灯{i}", mod._tc_light_pairs, 4)
    row1.addWidget(g2, 0)

    g3 = QGroupBox("RFID / 刀位")
    g3l = QVBoxLayout(g3)
    g3l.setSpacing(2)
    add_spin_row(g3l, mod._poll_spinboxes, "rfid_pose", "角度", 0, 180, 0)
    add_spin_row(g3l, mod._poll_spinboxes, "rfid_power", "亮度RFID功率", 0, 255, 0)
    add_spin_row(g3l, mod._poll_spinboxes, "tool_slot", "写入刀号", 0, 20, 0)
    row1.addWidget(g3, 0)
    row1.addStretch(1)
    outer_v.addLayout(row1)

    g4 = QGroupBox("刀型")
    g4l = QVBoxLayout(g4)
    add_spin_row(g4l, mod._poll_spinboxes, "tool_type", "刀类", 0, 255, 0)
    row2.addWidget(g4, 0, 0, 4, 1)

    g5 = QGroupBox("刀具直径 / 螺距")
    g5l = QVBoxLayout(g5)
    add_spin_row(g5l, mod._poll_spinboxes, "tool_diameter_dec", "刀具直径(十进制)", 0, 0xFFFFFFFF, 0, wide=True)
    add_spin_row(g5l, mod._poll_spinboxes, "tool_pitch_dec", "刀具螺距(十进制)", 0, 0xFFFFFFFF, 0, wide=True)
    row2.addWidget(g5, 0, 1, 4, 1)

    g6 = QGroupBox("刃数 / 刃长 / 柄径 / 总长 → 使用时间")
    g6l = QVBoxLayout(g6)
    h6a = QHBoxLayout()
    h6a.setSpacing(6)
    add_spin_row(g6l, mod._poll_spinboxes, "blade_count", "刃数", 0, 255, 0, hbox=h6a)
    add_spin_row(g6l, mod._poll_spinboxes, "blade_length", "刃长", 0, 255, 0, hbox=h6a)
    g6l.addLayout(h6a)
    h6b = QHBoxLayout()
    h6b.setSpacing(6)
    add_spin_row(g6l, mod._poll_spinboxes, "handle_diameter", "柄径", 0, 255, 0, hbox=h6b)
    add_spin_row(g6l, mod._poll_spinboxes, "total_length", "总长", 0, 255, 0, hbox=h6b)
    g6l.addLayout(h6b)
    h6c = QHBoxLayout()
    add_spin_row(g6l, mod._poll_spinboxes, "time_used", "使用时间", 0, 65535, 0, hbox=h6c)
    g6l.addLayout(h6c)
    row2.addWidget(g6, 0, 2, 4, 1)
    row2.setColumnStretch(0, 0)
    row2.setColumnStretch(1, 0)
    row2.setColumnStretch(2, 1)
    outer_v.addLayout(row2)
    lay.addWidget(outer)


def build_spindle_end_poll_fields(mod, lay: QVBoxLayout) -> None:
    """构建主轴末端板轮询发送参数字段。"""
    mod._se_probe_pairs = [
        ("不运动", 0), ("上升转到限位", 1), ("下降转到限位", 2),
        ("上升转指定步数", 3), ("下降转指定步数", 4),
    ]
    mod._se_pull_pairs = [
        ("不运动", 0), ("上升转到限位（紧刀）", 1), ("下降转到限位(松刀)", 2),
        ("上升转指定步数", 3), ("下降转指定步数", 4),
    ]
    mod._se_onoff_pairs = [("关", 0), ("开", 1)]

    outer = QWidget()
    ov = QVBoxLayout(outer)
    ov.setSpacing(4)
    row1 = QHBoxLayout()
    row1.setSpacing(6)
    row2 = QHBoxLayout()
    row2.setSpacing(6)

    g1 = QGroupBox("探针 / 拉刀")
    g1l = QVBoxLayout(g1)
    g1l.setSpacing(2)
    add_combo_row(g1l, mod._se_combos, "se_probe", "探针步进运动", mod._se_probe_pairs, 0)
    add_combo_row(g1l, mod._se_combos, "se_pull", "拉刀步进运动", mod._se_pull_pairs, 0)
    row1.addWidget(g1, 0)

    g2 = QGroupBox("灯光 / 测距")
    g2l = QVBoxLayout(g2)
    g2l.setSpacing(2)
    add_combo_row(g2l, mod._se_combos, "se_light", "主轴灯光", mod._se_onoff_pairs, 0)
    add_combo_row(g2l, mod._se_combos, "se_laser_sw", "激光测距开关", mod._se_onoff_pairs, 0)
    row1.addWidget(g2, 0)
    row1.addStretch(1)
    ov.addLayout(row1)

    g3 = QGroupBox("步数与速度（大端）")
    g3l = QVBoxLayout(g3)
    h1 = QHBoxLayout()
    h1.setSpacing(6)
    add_spin_row(g3l, mod._se_spinboxes, "se_probe_steps", "探针步进步数", 0, 65535, 0, hbox=h1)
    add_spin_row(g3l, mod._se_spinboxes, "se_probe_spd", "探针步进速度", 0, 65535, 0, hbox=h1)
    g3l.addLayout(h1)
    h2 = QHBoxLayout()
    h2.setSpacing(6)
    add_spin_row(g3l, mod._se_spinboxes, "se_pull_steps", "拉刀步进步数", 0, 65535, 0, hbox=h2)
    add_spin_row(g3l, mod._se_spinboxes, "se_pull_spd", "拉刀步进速度", 0, 65535, 0, hbox=h2)
    g3l.addLayout(h2)
    row2.addWidget(g3, 1)

    g4 = QGroupBox("风扇 / 激光")
    g4l = QVBoxLayout(g4)
    add_spin_row(g4l, mod._se_spinboxes, "se_fan", "风扇调速", 0, 100, 0)
    add_spin_row(g4l, mod._se_spinboxes, "se_laser_pwm", "激光器 PWM", 0, 255, 0)
    row2.addWidget(g4, 0)
    row2.addStretch(1)
    ov.addLayout(row2)
    lay.addWidget(outer)


def build_sub_controller_poll_fields(mod, lay: QVBoxLayout) -> None:
    """构建副控制器板轮询发送参数字段。"""
    mod._sc_color_pairs = [
        ("不亮", 0), ("绿色", 1), ("红色", 2), ("蓝色", 3), ("白色", 4),
    ]
    mod._sc_screw_pairs = [("停", 0), ("正转", 1), ("反转", 2)]

    outer = QWidget()
    ov = QVBoxLayout(outer)
    ov.setSpacing(4)

    g1 = QGroupBox("照明（灯1+灯2 数量之和须为 160）")
    g1l = QVBoxLayout(g1)
    h_lamp = QHBoxLayout()
    h_lamp.setSpacing(6)
    add_spin_row(g1l, mod._sc_spinboxes, "sc_l1n", "第一种灯数量", 0, 160, 80, hbox=h_lamp)
    add_combo_row(g1l, mod._sc_combos, "sc_l1c", "第一种灯颜色", mod._sc_color_pairs, 0, hbox=h_lamp)
    add_spin_row(g1l, mod._sc_spinboxes, "sc_l2n", "第二种灯数量", 0, 160, 80, hbox=h_lamp)
    add_combo_row(g1l, mod._sc_combos, "sc_l2c", "第二种灯颜色", mod._sc_color_pairs, 0, hbox=h_lamp)
    add_spin_row(g1l, mod._sc_spinboxes, "sc_bright", "亮度", 0, 255, 0, hbox=h_lamp)
    h_lamp.addStretch(1)
    g1l.addLayout(h_lamp)
    ov.addWidget(g1)

    g2 = QGroupBox("电磁阀与风扇（位图 bit0～bit11）")
    g2l = QVBoxLayout(g2)
    sol_w = QWidget()
    sol_grid = QGridLayout(sol_w)
    sol_grid.setHorizontalSpacing(8)
    for i, name in enumerate(SUB_CTRL_SOLENOID_BIT_NAMES):
        cb = QCheckBox(name)
        mod._sc_sol_vars[name] = cb
        r, c = divmod(i, 6)
        sol_grid.addWidget(cb, r, c)
    g2l.addWidget(sol_w)
    ov.addWidget(g2)

    g3 = QGroupBox("螺杆 / 转速")
    g3l = QVBoxLayout(g3)
    h1 = QHBoxLayout()
    h1.setSpacing(6)
    add_combo_row(g3l, mod._sc_combos, "sc_sf", "前螺杆", mod._sc_screw_pairs, 0, hbox=h1)
    add_combo_row(g3l, mod._sc_combos, "sc_sl", "左螺杆", mod._sc_screw_pairs, 0, hbox=h1)
    add_combo_row(g3l, mod._sc_combos, "sc_sr", "右螺杆", mod._sc_screw_pairs, 0, hbox=h1)
    h1.addStretch(1)
    g3l.addLayout(h1)
    h2 = QHBoxLayout()
    h2.setSpacing(6)
    add_spin_row(g3l, mod._sc_spinboxes, "sc_rpm_f", "前螺杆转速", 0, 100, 0, hbox=h2)
    add_spin_row(g3l, mod._sc_spinboxes, "sc_rpm_l", "左螺杆转速", 0, 100, 0, hbox=h2)
    add_spin_row(g3l, mod._sc_spinboxes, "sc_rpm_r", "右螺杆转速", 0, 100, 0, hbox=h2)
    h2.addStretch(1)
    g3l.addLayout(h2)
    ov.addWidget(g3)
    lay.addWidget(outer)


def build_fourth_axis_poll_fields(mod, lay: QVBoxLayout) -> None:
    """构建第四轴轮询发送参数字段。"""
    mod._fa_enable_pairs = [("失能", 0), ("使能", 1)]
    g = QGroupBox("轮询发送（协议表 byte5）")
    gl = QVBoxLayout(g)
    add_combo_row(gl, mod._fa_combos, "fa_enable", "步进使能控制", mod._fa_enable_pairs, 0)
    lay.addWidget(g)


def build_electric_vise_poll_fields(mod, lay: QVBoxLayout) -> None:
    """构建电动虎钳轮询发送参数字段。"""
    mod._ev_motion_pairs = [
        ("不运动", 0), ("松开到堵转", 1), ("紧锁到堵转", 2),
        ("松到指定步数", 3), ("紧到指定步数", 4),
    ]
    g = QGroupBox("轮询发送（byte5～byte10）")
    gl = QVBoxLayout(g)
    add_combo_row(gl, mod._ev_combos, "ev_motion", "步进运动状态", mod._ev_motion_pairs, 0)
    add_spin_row(gl, mod._ev_spinboxes, "ev_steps", "步进运动步数(uint16)", 0, 65535, 0)
    add_spin_row(gl, mod._ev_spinboxes, "ev_speed", "步进速度(uint16)", 0, 65535, 0)
    add_spin_row(gl, mod._ev_spinboxes, "ev_enc", "编码器变化值", 0, 255, 0)
    lay.addWidget(g)
