"""专项测试 → 回零测试：单轴/全轴回零、反向预移、反复回零、行程摸底与软限位功能测。

挂载：主窗口「专项测试」子标签。后台线程发令，结果写本页文本框。

回零：
- 指令 ``$HX/$HY/$HZ/$HA/$H``；开始前探测是否接受 A 轴
- 推荐「回零前反向移动」：先确认已在零附近，再短距离开限位，或沿所选方向
  一直走到硬限位（Alarm:1，该位移即最大行程，不读 ``$$``），最后正式回零；完成后要求 MPos≈0
- 反复测试统计耗时，检测 Alarm / Grbl error

行程摸底：回零后以 F50 撞两侧硬限位，测实际行程（与生产测试三轴同类，
本页便于回零联调时顺手测）。依赖 ``utils.machine_profile`` 算安全预移。
"""

from __future__ import annotations

import re
import threading
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import (
    FONT_UI_SMALL,
    apply_compact_layout,
    make_scroll_text,
    tune_form_control,
    tune_push_button,
)
from core.wifi_wire import format_wifi_response_text
from utils.grbl_errors import get_grbl_error_explanation
from utils.machine_profile import (
    SAFE_RETRACT_FEED,
    SAFE_RETRACT_MM,
    MachineProfile,
    build_machine_profile,
    fallback_profile,
)

_HOMING_CMDS = {
    "X": "$HX",
    "Y": "$HY",
    "Z": "$HZ",
    "A": "$HA",
    "ALL": "$H",
}
_XYZ = ("X", "Y", "Z")
_XYZA = ("X", "Y", "Z", "A")
# 最远行程：相对走一段足够长的距离，直到硬限位 Alarm:1；这段不是行程值
_FAR_SEEK_MM = 3000.0
# 撞硬限位固定低速，与行程摸底 F50 一致，不用界面进给（界面可能是 5000）
_FAR_SEEK_FEED = 50.0
# 撞上后沿反方向退开，松开开关再回零
_FAR_LIMIT_BACKOFF_MM = 5.0
_FAR_LIMIT_BACKOFF_FEED = 300.0
# 短距预移上限（旧 50mm 会把 159 截成 50，走完就回零）
_REV_DIST_MAX_MM = 500.0
# 预移到位判定：MPos 相对目标允许偏差
_REV_POS_TOL_MM = 2.0
_AXIS_INDEX = {"X": 0, "Y": 1, "Z": 2, "A": 3}
_RE_ALARM_CODE = re.compile(r"(?i)alarm:\s*(\d+)")


def alarm_code_in_text(text: str) -> int | None:
    """从状态或应答里取出 Alarm 编号；没有则返回 None。"""
    m = _RE_ALARM_CODE.search(text or "")
    if not m:
        return None
    return int(m.group(1))


def far_hard_limit_seek_cmd(axis: str, sign: str) -> str:
    """沿所选方向相对走一段足够长的距离，直到硬限位把运动截断。"""
    ax = (axis or "X").upper()
    step = "+" if str(sign).strip() == "+" else "-"
    return f"G21 G91 G1 {ax}{step}{_FAR_SEEK_MM:g} F{_FAR_SEEK_FEED:g}"


def far_hard_limit_backoff_cmd(axis: str, sign: str) -> str:
    """撞限位后沿反方向退开，让开关松开。"""
    ax = (axis or "X").upper()
    back = "-" if str(sign).strip() == "+" else "+"
    return (
        f"G21 G91 G1 {ax}{back}{_FAR_LIMIT_BACKOFF_MM:g} "
        f"F{_FAR_LIMIT_BACKOFF_FEED:g}"
    )


def far_travel_mm(start: float, hit: float) -> float:
    """硬限位触发位置相对起点的距离，即该方向最大行程。"""
    return abs(float(hit) - float(start))


class HomingTestModule:
    """回零专项测试：可先反向移动一小段（或移至最远行程）再执行 $H / $HX…$HA。"""

    def __init__(self, parent, notebook, send_command, is_connected, log):
        """保存主窗口回调并初始化回零/行程摸底状态。"""
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.is_connected = is_connected
        self.log = log
        self.result_text = None
        self._stop = threading.Event()
        self._stop.set()
        self._thread: threading.Thread | None = None
        self._run_gen = 0
        self._has_a_axis: bool | None = None
        self._home_times: list[float] = []
        self._stats_label: QLabel | None = None
        self._pulloff_geom: dict[str, dict[str, float]] = {}
        self._travel_ctrl = None
        self._travel_poll: QTimer | None = None
        self._travel_rx_held = False
        self._travel_tip: QLabel | None = None
        self._travel_start_btn: QPushButton | None = None
        self._travel_stop_btn: QPushButton | None = None
        self._travel_checks: dict[str, QCheckBox] = {}
        self._travel_repeat: QLineEdit | None = None
        # 最远行程若把原本开启的 $20 关掉，回到零位后再写回
        self._far_soft_was_on = False

    def create_tab(self, notebook=None) -> None:
        """创建回零测试页；notebook 可挂到「专项测试」子页。"""
        target = notebook if notebook is not None else self.notebook
        tab = QWidget()
        target.addTab(tab, "回零测试")
        root = QVBoxLayout(tab)
        apply_compact_layout(root, spacing=0)

        controls = QWidget()
        body = QVBoxLayout(controls)
        apply_compact_layout(body, spacing=6)

        hint = QLabel(
            "单轴 $HX…$HA / 全轴 $H；可先反向预移（短距或最远行程）再回零，完成后要求 MPos≈0。"
            "行程摸底：回零后以 F50 撞两侧硬限位测行程。"
            "软限位功能测：开启 $20 后验证 XYZ 行程内能走、超程报 Alarm 2。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        hint.setToolTip(
            "勾选「回零前反向移动」时，先确认 MPos 是否在零位（不在则先回零），"
            "再离开限位（短距，或沿方向走到硬限位），最后正式回零；"
            "开始前会探测是否接受 A 轴指令；反复测试会等待结束并检测 Alarm。"
        )
        body.addWidget(hint)

        prep = QGroupBox("回零前反向移动")
        prep_l = QHBoxLayout(prep)
        apply_compact_layout(prep_l, margins=(8, 14, 8, 8), spacing=6)
        self._rev_enable = QCheckBox("启用（推荐）")
        self._rev_enable.setChecked(True)
        self._rev_enable.setToolTip("回零前先沿反向移动，避免限位上直接 $H 失败")
        prep_l.addWidget(self._rev_enable)
        prep_l.addWidget(QLabel("模式:"))
        self._rev_mode = QComboBox()
        self._rev_mode.addItem("短距", "short")
        self._rev_mode.addItem("最远行程", "far")
        self._rev_mode.setCurrentIndex(0)
        tune_form_control(self._rev_mode, chars=10, fixed=True)
        self._rev_mode.setToolTip(
            "短距：按下方 X/Y/Z 距离预移；"
            "最远行程：不读 $$，各轴沿所选方向以 F50 走到硬限位（Alarm:1），"
            "触发位置相对起点的距离即为最大行程，退开 5mm 后再回零"
        )
        self._rev_mode.currentIndexChanged.connect(self._sync_rev_dist_edits)
        prep_l.addWidget(self._rev_mode)
        prep_l.addWidget(QLabel("方向:"))
        self._rev_dir = QComboBox()
        self._rev_dir.addItems(["负向(-)", "正向(+)"])
        self._rev_dir.setCurrentText("负向(-)")
        tune_form_control(self._rev_dir, chars=10, fixed=True)
        prep_l.addWidget(self._rev_dir)
        prep_l.addWidget(QLabel("距离mm:"))
        self._rev_dist_x = QLineEdit("5")
        self._rev_dist_y = QLineEdit("5")
        self._rev_dist_z = QLineEdit("5")
        for ax, edit in (("X", self._rev_dist_x), ("Y", self._rev_dist_y), ("Z", self._rev_dist_z)):
            prep_l.addWidget(QLabel(f"{ax}:"))
            tune_form_control(edit, chars=5, fixed=True)
            edit.setToolTip(
                f"{ax} 轴短距预移距离(mm)，填 0 则该轴不预移；"
                f"上限 {_REV_DIST_MAX_MM:g}mm；到位后再发回零"
            )
            prep_l.addWidget(edit)
        prep_l.addWidget(QLabel("进给F:"))
        self._rev_feed = QLineEdit("1000")
        tune_form_control(self._rev_feed, chars=6, fixed=True)
        self._rev_feed.setToolTip(
            "短距预移进给。最远行程撞硬限位固定 F50，不用此框，避免高速撞击"
        )
        prep_l.addWidget(self._rev_feed)
        prep_l.addStretch(1)
        body.addWidget(prep)
        self._sync_rev_dist_edits()

        oneshot = QGroupBox("单次回零")
        oneshot_l = QHBoxLayout(oneshot)
        apply_compact_layout(oneshot_l, margins=(8, 14, 8, 8), spacing=6)
        for label, key in (
            ("X轴回零", "X"),
            ("Y轴回零", "Y"),
            ("Z轴回零", "Z"),
            ("A轴回零", "A"),
            ("全轴回零", "ALL"),
        ):
            btn = QPushButton(label)
            tune_push_button(btn, role="default")
            btn.clicked.connect(lambda _=False, k=key: self._start_oneshot(k))
            oneshot_l.addWidget(btn)
        oneshot_l.addStretch(1)
        body.addWidget(oneshot)

        auto = QGroupBox("反复测试")
        auto_l = QVBoxLayout(auto)
        apply_compact_layout(auto_l, margins=(8, 14, 8, 8), spacing=4)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("模式:"))
        self._mode_combo = QComboBox()
        self._mode_combo.addItems(["全轴反复($H)", "分轴轮流($HX…$HA)", "分轴+全轴"])
        tune_form_control(self._mode_combo, chars=16, max_chars=18)
        row.addWidget(self._mode_combo)
        row.addWidget(QLabel("间隔(ms):"))
        self._interval_ms = QLineEdit("2000")
        tune_form_control(self._interval_ms, chars=6, fixed=True)
        row.addWidget(self._interval_ms)
        row.addWidget(QLabel("次数:"))
        self._repeat_count = QLineEdit("10")
        tune_form_control(self._repeat_count, chars=5, fixed=True)
        row.addWidget(self._repeat_count)
        btn_start = QPushButton("开始反复")
        tune_push_button(btn_start, role="primary")
        btn_start.clicked.connect(self._start_auto)
        row.addWidget(btn_start)
        btn_stop = QPushButton("停止")
        tune_push_button(btn_stop, role="compact")
        btn_stop.clicked.connect(self._stop_auto)
        row.addWidget(btn_stop)
        row.addStretch(1)
        auto_l.addLayout(row)
        body.addWidget(auto)

        pulloff = QGroupBox("回零回抽验证")
        pulloff_l = QVBoxLayout(pulloff)
        apply_compact_layout(pulloff_l, margins=(8, 14, 8, 8), spacing=4)
        tip_p = QLabel(
            "开始时读取 $$/$V：默认按 $27（复位返回行程）判定；"
            "可选「新逻辑(+2mm)」仅在非 OldVersion 时启用。"
            "流程：回零 → 慢速压限位 → 用触发 |MPos| 校验期望；逼近/退让距离由 $130–$132 推算。"
        )
        tip_p.setFont(QFont(FONT_UI_SMALL, 9))
        tip_p.setWordWrap(True)
        pulloff_l.addWidget(tip_p)
        prow = QHBoxLayout()
        prow.setSpacing(6)
        prow.addWidget(QLabel("轴:"))
        self._pulloff_axis_x = QCheckBox("X")
        self._pulloff_axis_y = QCheckBox("Y")
        self._pulloff_axis_z = QCheckBox("Z")
        for cb in (self._pulloff_axis_x, self._pulloff_axis_y, self._pulloff_axis_z):
            cb.setChecked(True)
            prow.addWidget(cb)
        prow.addWidget(QLabel("模式:"))
        self._pulloff_mode = QComboBox()
        self._pulloff_mode.addItem("自动($27)", "auto")
        self._pulloff_mode.addItem("新逻辑(+2mm)", "plus2")
        self._pulloff_mode.addItem("强制$27", "dollar27")
        tune_form_control(self._pulloff_mode, chars=14, fixed=True)
        self._pulloff_mode.setToolTip(
            "自动/强制$27：期望=固件 $27；新逻辑(+2mm)：期望=2，"
            "OldVersion（0.5.3/0.5.4/1.2.3）自动回退 $27"
        )
        prow.addWidget(self._pulloff_mode)
        prow.addWidget(QLabel("期望(mm):"))
        self._pulloff_expect = QLineEdit("5")
        tune_form_control(self._pulloff_expect, chars=4, fixed=True)
        self._pulloff_expect.setToolTip("开始验证时会按模式用 $27 或 2 覆盖；也可手动改")
        prow.addWidget(self._pulloff_expect)
        prow.addWidget(QLabel("容差(mm):"))
        self._pulloff_tol = QLineEdit("1")
        tune_form_control(self._pulloff_tol, chars=4, fixed=True)
        self._pulloff_tol.setToolTip("触发 |MPos| 相对期望的允许偏差，默认 ±1")
        prow.addWidget(self._pulloff_tol)
        prow.addWidget(QLabel("逼近F:"))
        self._pulloff_feed = QLineEdit("50")
        tune_form_control(self._pulloff_feed, chars=5, fixed=True)
        prow.addWidget(self._pulloff_feed)
        btn_pulloff = QPushButton("开始验证")
        tune_push_button(btn_pulloff, role="primary")
        btn_pulloff.clicked.connect(self._start_pulloff_verify)
        prow.addWidget(btn_pulloff)
        btn_pulloff_stop = QPushButton("停止")
        tune_push_button(btn_pulloff_stop, role="compact")
        btn_pulloff_stop.clicked.connect(self._stop_auto)
        prow.addWidget(btn_pulloff_stop)
        prow.addStretch(1)
        pulloff_l.addLayout(prow)
        body.addWidget(pulloff)

        travel = QGroupBox("行程摸底")
        travel_l = QVBoxLayout(travel)
        apply_compact_layout(travel_l, margins=(8, 14, 8, 8), spacing=4)
        self._travel_tip = QLabel("")
        self._travel_tip.setFont(QFont(FONT_UI_SMALL, 9))
        self._travel_tip.setWordWrap(True)
        travel_l.addWidget(self._travel_tip)
        trow = QHBoxLayout()
        trow.setSpacing(6)
        trow.addWidget(QLabel("轴:"))
        self._travel_checks = {}
        for axis in ("X", "Y", "Z"):
            cb = QCheckBox(axis)
            cb.setChecked(True)
            cb.toggled.connect(self._update_travel_tip)
            self._travel_checks[axis] = cb
            trow.addWidget(cb)
        trow.addWidget(QLabel("次数:"))
        self._travel_repeat = QLineEdit("1")
        tune_form_control(self._travel_repeat, chars=4, fixed=True)
        self._travel_repeat.setToolTip("重复摸底次数；每次先 $H 再测选中轴两侧限位")
        self._travel_repeat.textChanged.connect(self._update_travel_tip)
        trow.addWidget(self._travel_repeat)
        self._travel_start_btn = QPushButton("开始摸底")
        tune_push_button(self._travel_start_btn, role="primary")
        self._travel_start_btn.clicked.connect(self._start_travel_survey)
        trow.addWidget(self._travel_start_btn)
        self._travel_stop_btn = QPushButton("停止")
        tune_push_button(self._travel_stop_btn, role="compact")
        self._travel_stop_btn.setEnabled(False)
        self._travel_stop_btn.clicked.connect(self._stop_travel_survey)
        trow.addWidget(self._travel_stop_btn)
        trow.addStretch(1)
        travel_l.addLayout(trow)
        body.addWidget(travel)
        self._update_travel_tip()

        soft = QGroupBox("软限位功能测")
        soft_l = QVBoxLayout(soft)
        apply_compact_layout(soft_l, margins=(8, 14, 8, 8), spacing=4)
        tip_s = QLabel(
            "开启 $20 后测 XYZ 运动（需 $22=1）。未回零会先 $H。"
            "行程内（相对 $130–$132 留边）应走到且无报警；"
            "再发超出行程的 G53，应报 Alarm 2 且位置保留。"
            "与产测「XY软限位撞击」不同，本项只验功能、不反复撞击。"
        )
        tip_s.setFont(QFont(FONT_UI_SMALL, 9))
        tip_s.setWordWrap(True)
        soft_l.addWidget(tip_s)
        srow = QHBoxLayout()
        srow.setSpacing(6)
        srow.addWidget(QLabel("轴:"))
        self._sl_axis_x = QCheckBox("X")
        self._sl_axis_y = QCheckBox("Y")
        self._sl_axis_z = QCheckBox("Z")
        self._sl_checks = {"X": self._sl_axis_x, "Y": self._sl_axis_y, "Z": self._sl_axis_z}
        for cb in self._sl_checks.values():
            cb.setChecked(True)
            srow.addWidget(cb)
        srow.addWidget(QLabel("进给F:"))
        self._sl_feed = QLineEdit("1000")
        tune_form_control(self._sl_feed, chars=5, fixed=True)
        self._sl_feed.setToolTip("行程内/回安全点的 G53 进给")
        srow.addWidget(self._sl_feed)
        srow.addWidget(QLabel("留边mm:"))
        self._sl_margin = QLineEdit("5")
        tune_form_control(self._sl_margin, chars=4, fixed=True)
        self._sl_margin.setToolTip("行程内目标 = −(行程−留边)，避免贴着软限位规划")
        srow.addWidget(self._sl_margin)
        srow.addWidget(QLabel("超程mm:"))
        self._sl_overshoot = QLineEdit("2")
        tune_form_control(self._sl_overshoot, chars=4, fixed=True)
        self._sl_overshoot.setToolTip("超程目标 = −(行程+超程)，应触发 Alarm 2")
        srow.addWidget(self._sl_overshoot)
        self._sl_restore = QCheckBox("测完恢复$20")
        self._sl_restore.setChecked(True)
        self._sl_restore.setToolTip("若开始时 $20=0，测完写回 $20=0")
        srow.addWidget(self._sl_restore)
        btn_sl = QPushButton("开始软限位测")
        tune_push_button(btn_sl, role="primary")
        btn_sl.clicked.connect(self._start_soft_limit_motion)
        srow.addWidget(btn_sl)
        btn_sl_stop = QPushButton("停止")
        tune_push_button(btn_sl_stop, role="compact")
        btn_sl_stop.clicked.connect(self._stop_auto)
        srow.addWidget(btn_sl_stop)
        srow.addStretch(1)
        soft_l.addLayout(srow)
        body.addWidget(soft)

        principle = QGroupBox("回零原理回归")
        principle_l = QVBoxLayout(principle)
        apply_compact_layout(principle_l, margins=(8, 14, 8, 8), spacing=4)
        tip_r = QLabel(
            "对照 stm32Grbl limits_go_home：读 $$/$V → $H（MPos≈0 且 |H:1）→ "
            "按 $27 验回抽 → 分轴 $HX/$HY/$HZ → 有第四轴则 $HA。"
            "A 轴回抽固定约 5°、不受 $27；停止按钮可中断。"
        )
        tip_r.setFont(QFont(FONT_UI_SMALL, 9))
        tip_r.setWordWrap(True)
        principle_l.addWidget(tip_r)
        rrow = QHBoxLayout()
        rrow.setSpacing(6)
        self._reg_step_h = QCheckBox("$H+isHomed")
        self._reg_step_pulloff = QCheckBox("$27回抽")
        self._reg_step_axes = QCheckBox("分轴$HX…")
        self._reg_step_a = QCheckBox("含A/$HA")
        for cb in (
            self._reg_step_h,
            self._reg_step_pulloff,
            self._reg_step_axes,
            self._reg_step_a,
        ):
            cb.setChecked(True)
            rrow.addWidget(cb)
        self._reg_step_h.setToolTip("全轴 $H 后校验 MPos≈0 与状态行 |H:1（sys.isHomed）")
        self._reg_step_pulloff.setToolTip("各轴回零后慢速再撞限位，|MPos| 应对齐 $27")
        self._reg_step_axes.setToolTip("分轴回零成功；|H: 仅整机 $H 置 1，分轴不单独置位")
        self._reg_step_a.setToolTip("探测到第四轴时测 $HA；离线则 SKIP（$H 本应静默跳过 A）")
        rrow.addWidget(QLabel("容差:"))
        self._reg_tol = QLineEdit("1")
        tune_form_control(self._reg_tol, chars=4, fixed=True)
        self._reg_tol.setToolTip("回抽 |MPos| 容差(mm)，默认 ±1")
        rrow.addWidget(self._reg_tol)
        btn_reg = QPushButton("开始回归")
        tune_push_button(btn_reg, role="primary")
        btn_reg.clicked.connect(self._start_principle_regression)
        rrow.addWidget(btn_reg)
        btn_reg_stop = QPushButton("停止")
        tune_push_button(btn_reg_stop, role="compact")
        btn_reg_stop.clicked.connect(self._stop_auto)
        rrow.addWidget(btn_reg_stop)
        rrow.addStretch(1)
        principle_l.addLayout(rrow)
        body.addWidget(principle)

        result = QGroupBox("测试结果")
        result_l = QVBoxLayout(result)
        apply_compact_layout(result_l, margins=(6, 12, 6, 6), spacing=2)
        self._stats_label = QLabel("回零耗时: 暂无")
        self._stats_label.setFont(QFont(FONT_UI_SMALL, 9))
        self._stats_label.setToolTip("统计正式回零（离开零位后再 $H）的耗时")
        result_l.addWidget(self._stats_label)
        _wrap, self.result_text = make_scroll_text(
            result, height_lines=18, mono_size=9, pin_scroll_top=True
        )
        result_l.addWidget(_wrap, 1)
        result.setMinimumHeight(280)
        result.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(controls)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(6)
        splitter.addWidget(scroll)
        splitter.addWidget(result)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([360, 420])
        root.addWidget(splitter)

    def _append(self, text: str) -> None:
        """线程安全追加结果。"""
        def apply() -> None:
            """在 UI 线程把一行结果追加到文本框。"""
            if self.result_text is not None:
                self.result_text.appendPlainText(text)

        try:
            self.parent.run_on_ui(apply)
        except Exception:
            self.log(text)

    def _clear(self) -> None:
        """清空本页测试结果文本框。"""

        def apply() -> None:
            """在 UI 线程清空结果文本框。"""
            if self.result_text is not None:
                self.result_text.clear()

        try:
            self.parent.run_on_ui(apply)
        except Exception:
            pass

    def _reset_home_stats(self) -> None:
        """清空回零耗时统计并重置状态条。"""
        self._home_times = []
        self._set_stats_text("回零耗时: 暂无")

    def _set_stats_text(self, text: str) -> None:
        """线程安全刷新回零耗时统计条。"""

        def apply() -> None:
            """在 UI 线程更新统计标签文案。"""
            if self._stats_label is not None:
                self._stats_label.setText(text)

        try:
            self.parent.run_on_ui(apply)
        except Exception:
            pass

    def _record_home_time(self, elapsed_sec: float | None) -> None:
        """记录一次正式回零耗时并刷新统计条。"""
        if elapsed_sec is None or elapsed_sec < 0:
            return
        self._home_times.append(float(elapsed_sec))
        times = self._home_times
        avg = sum(times) / len(times)
        self._set_stats_text(
            f"回零耗时: 最近 {times[-1]:.2f}s | 平均 {avg:.2f}s | "
            f"最小 {min(times):.2f}s | 最大 {max(times):.2f}s | 次数 {len(times)}"
        )

    def _fmt_sec(self, elapsed_sec: float | None) -> str:
        """把耗时格式化为「耗时 x.xxs」后缀。"""
        if elapsed_sec is None:
            return ""
        return f" 耗时 {elapsed_sec:.2f}s"

    def _rx_text(self, response) -> str:
        """把串口/Wi-Fi 回包转成可读文本。"""
        if response is None:
            return ""
        if isinstance(response, (bytes, bytearray)):
            text = format_wifi_response_text(bytes(response))
            if text:
                return text
            return bytes(response).decode("utf-8", errors="replace")
        return str(response)

    def _status_name(self, text: str) -> str:
        """从状态行提取状态名，如 Ready / Moving / Homing。"""
        m = re.search(r"<([A-Za-z]+)", text or "")
        return m.group(1) if m else ""

    def _is_busy_status(self, text: str) -> bool:
        """判断状态行是否仍在运动/回零/暂停。"""
        low = (text or "").lower()
        return any(
            s in low
            for s in ("<homing", "<home", "<run", "<jog", "<moving", "<hold", "<check")
        )

    def _is_idle_status(self, text: str) -> bool:
        """判断状态行是否已回到 Idle/Ready。"""
        low = (text or "").lower()
        return "<ready" in low or "<idle" in low

    def _fault_from_text(self, text: str, *, status_poll: bool = False) -> str | None:
        """从回包提取 Alarm/error；状态轮询时忽略噪声 error。"""
        if not text:
            return None
        low = text.lower()
        if "<alarm" in low:
            snippet = text.strip().replace("\n", " ")
            if len(snippet) > 160:
                snippet = snippet[:160] + "…"
            return f"状态 Alarm（{snippet}）"
        m = re.search(r"(?i)alarm:\s*(\d+)", text)
        if m:
            return f"alarm:{m.group(1)}"
        # 状态轮询时常夹带 [error: ?]/error:1 等噪声；有状态行则忽略全部 error
        if status_poll and self._status_name(text):
            return None
        m = re.search(r"(?i)error:\s*(\d+)", text)
        if m:
            code = m.group(1)
            # 仅 error:1（Letter expected）在 ? 轮询中多为噪声，不当作失败
            if status_poll and code == "1":
                return None
            return f"error:{code} — {get_grbl_error_explanation(code)}"
        return None

    def _hold_rx_interest(self):
        """整段回零流程保持上报处理窗口，避免等待期间日志静默。"""
        acquire = getattr(self.parent, "acquire_rx_interest", None)
        release = getattr(self.parent, "release_rx_interest", None)
        if callable(acquire):
            acquire()
        return release if callable(release) else None

    def _wait_idle(self, *, timeout_sec: float = 60.0, label: str = "运动") -> tuple[bool, str]:
        """轮询 ? 直至出现过运动后再回到 Idle/Ready；不把指令刚下发时的 Idle 当完成。"""
        t0 = time.time()
        saw_busy = False
        last_progress = 0.0
        while time.time() - t0 < timeout_sec:
            if self._stop.is_set():
                return False, "已停止"
            try:
                st = self.send_command("?", quick_debug_ui=False, log_level="DEBUG")
            except Exception as e:
                return False, f"状态查询失败: {e}"
            st_text = self._rx_text(st)
            fault = self._fault_from_text(st_text, status_poll=True)
            if fault:
                return False, fault
            status = self._status_name(st_text) or "?"
            now = time.time()
            if now - last_progress >= 2.0:
                elapsed = now - t0
                self._append(f"  {label}中… {elapsed:.0f}s 状态={status}\n")
                self.log(f"回零测试: {label}中 {elapsed:.0f}s 状态={status}", "INFO")
                last_progress = now
            if self._is_busy_status(st_text):
                saw_busy = True
                time.sleep(0.2)
                continue
            if self._is_idle_status(st_text) and saw_busy:
                return True, f"{label}完成（{status or 'Idle/Ready'}）"
            time.sleep(0.2)
        return False, f"{label}超时 {timeout_sec:.0f}s"

    def _parse_axis_dist(self, edit: QLineEdit, *, default: float = 5.0) -> float:
        """解析单轴距离；0 表示该轴不预移。"""
        try:
            dist = float((edit.text() or str(default)).strip())
        except ValueError:
            dist = default
        return max(0.0, min(dist, _REV_DIST_MAX_MM))

    @staticmethod
    def _inc_move_targets(
        start_mpos: list[float] | None,
        moves: list[tuple[str, float]],
        sign: str,
    ) -> dict[str, float]:
        """相对起点计算各轴增量预移目标 MPos。"""
        if not start_mpos:
            return {}
        out: dict[str, float] = {}
        for ax, dist in moves:
            idx = _AXIS_INDEX.get(ax.upper(), -1)
            if idx < 0 or idx >= len(start_mpos):
                continue
            delta = dist if sign == "+" else -dist
            out[ax.upper()] = start_mpos[idx] + delta
        return out

    def _mpos_at_targets(
        self, coords: list[float] | None, targets: dict[str, float], *, tol: float = _REV_POS_TOL_MM
    ) -> bool:
        """当前 MPos 是否都落在预移目标附近。"""
        if not targets or not coords:
            return False
        for ax, exp in targets.items():
            idx = _AXIS_INDEX.get(ax, -1)
            if idx < 0 or idx >= len(coords):
                return False
            if abs(coords[idx] - exp) > tol:
                return False
        return True

    def _left_start(
        self,
        coords: list[float] | None,
        start_mpos: list[float] | None,
        targets: dict[str, float],
    ) -> bool:
        """任一预移轴相对起点移动超过到位容差，视为已经走开。"""
        if not coords or not start_mpos or not targets:
            return False
        for ax in targets:
            idx = _AXIS_INDEX.get(ax, -1)
            if idx < 0 or idx >= len(coords) or idx >= len(start_mpos):
                continue
            if abs(coords[idx] - start_mpos[idx]) > _REV_POS_TOL_MM:
                return True
        return False

    def _wait_rev_at_target(
        self,
        *,
        targets: dict[str, float],
        timeout_sec: float,
        label: str = "反向移动",
        start_mpos: list[float] | None = None,
    ) -> tuple[bool, str]:
        """坐标落到预移距离且回到 Idle/Ready 后才允许发回零。

        未识别的状态不能当成已停。必须先看到离开起点或运动态，
        再连续两拍停在目标上，避免运动刚启动就把 $H 发出去。
        """
        t0 = time.time()
        last_progress = 0.0
        last_pos = ""
        saw_leave = False
        settled = 0
        while time.time() - t0 < timeout_sec:
            if self._stop.is_set():
                return False, "已停止"
            try:
                st = self.send_command("?", quick_debug_ui=False, log_level="DEBUG")
            except Exception as e:
                return False, f"状态查询失败: {e}"
            st_text = self._rx_text(st)
            fault = self._fault_from_text(st_text, status_poll=True)
            if fault:
                return False, fault
            coords = self._parse_mpos(st_text)
            if coords:
                last_pos = ",".join(f"{c:.3f}" for c in coords[:4])
            status = self._status_name(st_text) or "?"
            now = time.time()
            if now - last_progress >= 2.0:
                elapsed = now - t0
                self._append(f"  {label}中… {elapsed:.0f}s 状态={status} MPos:[{last_pos or '—'}]\n")
                self.log(
                    f"回零测试: {label}中 {elapsed:.0f}s 状态={status} MPos:[{last_pos or '—'}]",
                    "INFO",
                )
                last_progress = now
            if self._is_busy_status(st_text) or self._left_start(coords, start_mpos, targets):
                saw_leave = True
            at_target = self._mpos_at_targets(coords, targets)
            idle = self._is_idle_status(st_text)
            if saw_leave and at_target and idle and not self._is_busy_status(st_text):
                settled += 1
                if settled >= 2:
                    return True, f"{label}到位 MPos:[{last_pos}]"
            else:
                settled = 0
            time.sleep(0.15)
        hint = f" 最后MPos:[{last_pos}]" if last_pos else ""
        if targets:
            exp = ",".join(f"{ax}={v:.3f}" for ax, v in targets.items())
            hint += f" 目标[{exp}]"
        return False, f"{label}未到位超时 {timeout_sec:.0f}s{hint}"

    def _rev_mode_id(self) -> str:
        """预移模式：short=短距 / far=最远行程。"""
        try:
            mid = self._rev_mode.currentData()
            if mid in ("short", "far"):
                return str(mid)
        except Exception:
            pass
        return "short"

    def _sync_rev_dist_edits(self, *_args) -> None:
        """最远行程模式禁用短距输入框（距离不参与计算）。"""
        far = self._rev_mode_id() == "far"
        for ax, edit in (
            ("X", self._rev_dist_x),
            ("Y", self._rev_dist_y),
            ("Z", self._rev_dist_z),
        ):
            edit.setEnabled(not far)
            if far:
                edit.setToolTip("最远行程不使用此距离，撞到硬限位才记最大行程")
            else:
                edit.setToolTip(
                    f"{ax} 轴短距预移距离(mm)，填 0 则该轴不预移；"
                    f"上限 {_REV_DIST_MAX_MM:g}mm；到位后再发回零"
                )

    def _rev_params(self) -> tuple[bool, str, dict[str, float], float, str]:
        """返回 (启用, 符号+/-, 各轴距离mm, 进给, 模式)。

        短距：A 轴沿用 Z 距离；最远行程不使用这些距离。
        """
        enabled = bool(self._rev_enable.isChecked())
        mode = self._rev_mode_id()
        sign = "+"
        try:
            if "负" in (self._rev_dir.currentText() or ""):
                sign = "-"
        except Exception:
            pass
        dx = self._parse_axis_dist(self._rev_dist_x)
        dy = self._parse_axis_dist(self._rev_dist_y)
        dz = self._parse_axis_dist(self._rev_dist_z)
        dists = {"X": dx, "Y": dy, "Z": dz, "A": dz}
        try:
            feed = float((self._rev_feed.text() or "1000").strip())
        except ValueError:
            feed = 1000.0
        feed = max(1.0, min(feed, 10000.0))
        return enabled, sign, dists, feed, mode

    def _probe_has_a_axis(self) -> bool:
        """通过 $V 中 extended-axis-version 字段检测是否有第四轴。"""
        self._append("A轴检测: 发送 $V 查询第四轴版本\n")
        try:
            resp = self.send_command("$V", quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            self._append(f"A轴检测失败（按无A处理）: {e}\n")
            self._has_a_axis = False
            return False
        text = self._rx_text(resp)
        m = re.search(r"extended-axis-version\s*:\s*([^,\]\|]+)", text, re.IGNORECASE)
        ver = m.group(1).strip() if m else ""
        has_a = bool(ver and ver != "0.0.0")
        if has_a:
            self._append(f"A轴检测: 检测到第四轴（extended-axis-version: {ver}）\n")
        else:
            self._append(f"A轴检测: 未检测到第四轴（extended-axis-version: {ver or '无'}）→ 跳过 A/$HA\n")
        self._has_a_axis = has_a
        return has_a

    def _motion_axes(self, key: str) -> tuple[str, ...]:
        """反向预移/分轴用到的轴列表（无 A 时不含 A）。"""
        has_a = self._has_a_axis
        if has_a is None:
            has_a = self._probe_has_a_axis()
        if key == "ALL":
            return _XYZA if has_a else _XYZ
        if key == "A" and not has_a:
            return ()
        return (key,)

    def _parse_mpos(self, text: str) -> list[float] | None:
        """从状态文本解析 MPos 坐标列表。"""
        m = re.search(r"MPos:([^|>\r\n]+)", text or "", re.IGNORECASE)
        if not m:
            return None
        parts = [p.strip() for p in m.group(1).split(",") if p.strip() != ""]
        try:
            return [float(p) for p in parts]
        except ValueError:
            return None

    def _parse_is_homed(self, text: str) -> bool | None:
        """从实时状态解析 ``|H:``（sys.isHomed）；无字段返回 None。"""
        m = re.search(r"\|H:(\d+)", text or "")
        if not m:
            return None
        return m.group(1) != "0"

    def _read_is_homed(self) -> tuple[bool | None, str]:
        """查 ? 返回 (isHomed, 原始片段说明)。"""
        st = self._query_status_text()
        if st.startswith("__query_fail__:"):
            return None, st
        flag = self._parse_is_homed(st)
        if flag is None:
            return None, "状态行无 |H: 字段"
        return flag, f"|H:{1 if flag else 0}"

    def _axes_to_verify(self, key: str) -> tuple[str, ...]:
        """回零成功后需校验为 0 的轴。"""
        has_a = bool(self._has_a_axis)
        if key == "ALL":
            return _XYZA if has_a else _XYZ
        if key == "A":
            return ("A",) if has_a else ()
        return (key,)

    def _verify_home_mpos(self, key: str, text: str, *, tol: float = 0.05) -> tuple[bool, str]:
        """回零完成后以 MPos≈0 判定成功。"""
        coords = self._parse_mpos(text)
        if not coords:
            return False, "未解析到 MPos，无法判定回零"
        axis_index = {"X": 0, "Y": 1, "Z": 2, "A": 3}
        axes = self._axes_to_verify(key)
        if not axes:
            return False, "无待校验轴"
        bad: list[str] = []
        for ax in axes:
            i = axis_index[ax]
            if i >= len(coords):
                bad.append(f"{ax}=缺失")
                continue
            if abs(coords[i]) > tol:
                bad.append(f"{ax}={coords[i]:.3f}")
        shown = ",".join(f"{c:.3f}" for c in coords[: max(3, len(axes))])
        if bad:
            return False, f"MPos:[{shown}] 未回零（{', '.join(bad)}）"
        return True, f"MPos:[{shown}] 已回零"

    def _query_status_text(self) -> str:
        """发送 ? 并返回可读文本。"""
        try:
            st = self.send_command("?", quick_debug_ui=False, log_level="DEBUG")
        except Exception as e:
            return f"__query_fail__:{e}"
        return self._rx_text(st)

    def _run_home_command(
        self,
        key: str,
        cmd: str,
        *,
        timeout_sec: float = 180.0,
        label: str = "回零",
    ) -> tuple[bool, str, float]:
        """发送回零指令，等待结束并以 MPos≈0 判定。返回 (成功, 说明, 耗时秒)。"""
        self._append(f"发送{label}: {cmd}\n")
        self.log(f"回零测试: 发送 {cmd}（{label}），等待完成…", "INFO")
        t0 = time.time()

        def _elapsed() -> float:
            """返回本次回零已用秒数。"""
            return max(0.0, time.time() - t0)

        try:
            resp = self.send_command(cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            return False, f"发送失败: {e}", _elapsed()
        text = self._rx_text(resp)
        if text.strip():
            self._append(f"  即时应答: {text.strip()[:300]}\n")
        # 即时应答常夹带 [error: $H]/error:1，有状态行则不据此失败
        fault = self._fault_from_text(text, status_poll=bool(self._status_name(text)))
        if fault:
            return False, fault, _elapsed()

        saw_busy = self._is_busy_status(text)
        last_progress = 0.0
        while time.time() - t0 < timeout_sec:
            if self._stop.is_set():
                return False, "已停止", _elapsed()
            st_text = self._query_status_text()
            if st_text.startswith("__query_fail__:"):
                return False, f"状态查询失败: {st_text.split(':', 1)[-1]}", _elapsed()
            fault = self._fault_from_text(st_text, status_poll=True)
            if fault:
                return False, fault, _elapsed()
            if not self._status_name(st_text):
                time.sleep(0.4)
                continue
            status = self._status_name(st_text) or "?"
            now = time.time()
            if now - last_progress >= 2.0:
                elapsed = now - t0
                self._append(f"  {label}中… {elapsed:.0f}s 状态={status}\n")
                self.log(f"回零测试: {label}中 {elapsed:.0f}s 状态={status}", "INFO")
                last_progress = now
            if self._is_busy_status(st_text):
                saw_busy = True
                time.sleep(0.4)
                continue
            if self._is_idle_status(st_text):
                if saw_busy or (now - t0) > 1.5:
                    time.sleep(0.3)
                    verify_text = self._query_status_text()
                    if verify_text.startswith("__query_fail__:"):
                        return (
                            False,
                            f"{label}后坐标查询失败: {verify_text.split(':', 1)[-1]}",
                            _elapsed(),
                        )
                    if not self._parse_mpos(verify_text):
                        verify_text = st_text
                    ok_m, detail_m = self._verify_home_mpos(key, verify_text)
                    sec = _elapsed()
                    self._append(f"  {label}后校验: {detail_m}（{sec:.2f}s）\n")
                    self.log(
                        f"回零测试: {detail_m}（{sec:.2f}s）",
                        "INFO" if ok_m else "ERROR",
                    )
                    if ok_m:
                        return True, detail_m, sec
                    if (now - t0) < timeout_sec - 2.0:
                        time.sleep(0.6)
                        continue
                    return False, detail_m, sec
            time.sleep(0.4)
        return False, f"超时 {timeout_sec:.0f}s 未回到 Idle/Ready 或坐标未归零", _elapsed()

    def _ensure_at_zero(
        self, key: str, cmd: str, *, timeout_sec: float = 180.0
    ) -> tuple[bool, str, float | None]:
        """查询当前坐标；若不在零位则先回零。返回 (ok, 说明, 预回零耗时或 None)。"""
        st_text = self._query_status_text()
        if st_text.startswith("__query_fail__:"):
            return False, f"坐标查询失败: {st_text.split(':', 1)[-1]}", None
        if self._parse_mpos(st_text):
            ok_m, detail_m = self._verify_home_mpos(key, st_text)
            if ok_m:
                self._append(f"当前已在零位: {detail_m}\n")
                return True, detail_m, None
            self._append(f"当前不在零位: {detail_m} → 先回零\n")
            self.log(f"回零测试: 当前不在零位，先执行 {cmd}", "INFO")
        else:
            self._append("当前坐标未知 → 先回零\n")
            self.log(f"回零测试: 坐标未知，先执行 {cmd}", "INFO")
        ok, detail, sec = self._run_home_command(
            key, cmd, timeout_sec=timeout_sec, label="预回零"
        )
        return ok, detail, sec

    def _send_rev_move_cmd(
        self,
        cmd: str,
        *,
        wait_sec: float,
        moves: list[tuple[str, float]],
        sign: str,
    ) -> tuple[bool, str]:
        """发送一条预移 G1，等到 MPos 接近目标后再回零；error:1 视为跳过。"""
        start_mpos = None
        start_text = self._query_status_text()
        if not start_text.startswith("__query_fail__:"):
            start_mpos = self._parse_mpos(start_text)
        targets = self._inc_move_targets(start_mpos, moves, sign)
        if start_mpos and targets:
            shown = ",".join(f"{ax}={v:.3f}" for ax, v in targets.items())
            self._append(f"反向预移目标 MPos: {shown}\n")
        self._append(f"反向预移: {cmd}\n")
        try:
            resp = self.send_command(cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            return False, f"反向移动发送失败: {e}"
        text = self._rx_text(resp)
        fault = self._fault_from_text(text, status_poll=bool(self._status_name(text)))
        if fault:
            if "error:1" in fault:
                self._append(f"  反向预移被主控拒绝（{fault}），跳过预移直接回零\n")
                return True, "已跳过（主控拒绝预移指令）"
            return False, fault
        if targets:
            ok, detail = self._wait_rev_at_target(
                targets=targets, timeout_sec=wait_sec, start_mpos=start_mpos
            )
        else:
            ok, detail = self._wait_idle(timeout_sec=wait_sec, label="反向移动")
        if not ok:
            if "error:1" in detail:
                self._append(f"  反向预移被主控拒绝（{detail}），跳过预移直接回零\n")
                return True, "已跳过（主控拒绝预移指令）"
            return False, detail
        return True, detail

    def _abort_far_motion(self) -> None:
        """缓停并解锁，避免没撞到限位时轴还在走。"""
        self._append("  停止走向硬限位: 缓停\n")
        try:
            self.send_command(chr(0x19), quick_debug_ui=False, log_level="INFO")
        except Exception:
            pass
        time.sleep(0.2)
        try:
            self.send_command("$X", quick_debug_ui=False, log_level="INFO")
        except Exception:
            pass

    def _restore_g90(self) -> None:
        """预移结束后回到绝对坐标。"""
        try:
            self.send_command("G90", quick_debug_ui=False, log_level="INFO")
        except Exception:
            pass

    def _maybe_restore_far_soft_limit(self) -> None:
        """回到零位后再打开软限位；停在行程外时不写 $20=1。"""
        if not self._far_soft_was_on:
            return
        st = self._query_status_text()
        coords = None if st.startswith("__query_fail__:") else self._parse_mpos(st)
        near = bool(coords) and all(abs(float(c)) <= 1.0 for c in coords[:3])
        if not near:
            self._append("软限位保持关闭（不在零位，未写回 $20=1）\n")
            return
        self._append("恢复软限位: $20=1\n")
        try:
            self.send_command("$20=1", quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            self._append(f"恢复软限位失败: {e}\n")
            return
        self._far_soft_was_on = False

    def _wait_until_hard_limit(
        self,
        *,
        axis: str,
        start_pos: float | None,
        timeout_sec: float,
        label: str,
    ) -> tuple[str, str]:
        """轮询直到硬限位 Alarm:1。见过运动后又停稳且无报警，视为没撞到。"""
        t0 = time.time()
        last_progress = 0.0
        saw_motion = False
        idle_hits = 0
        last_move_pos = start_pos
        last_move_at = t0
        while time.time() - t0 < timeout_sec:
            if self._stop.is_set():
                return "stop", "已停止"
            st_text = self._query_status_text()
            if st_text.startswith("__query_fail__:"):
                return "fault", f"状态查询失败: {st_text.split(':', 1)[-1]}"
            if self._is_alarm1_text(st_text):
                return "alarm1", st_text
            code = alarm_code_in_text(st_text)
            if code is not None:
                return "fault", st_text
            fault = self._fault_from_text(st_text, status_poll=True)
            if fault:
                return "fault", fault
            pos = self._mpos_axis(axis, st_text)
            now = time.time()
            if pos is not None and (
                last_move_pos is None or abs(pos - last_move_pos) > 0.5
            ):
                last_move_pos = pos
                last_move_at = now
            if (
                pos is not None
                and start_pos is not None
                and abs(pos - start_pos) > 1.0
            ):
                saw_motion = True
            if self._is_busy_status(st_text):
                saw_motion = True
            if now - last_progress >= 2.0:
                shown = f"{pos:.3f}" if pos is not None else "—"
                self._append(
                    f"  {label}中… {now - t0:.0f}s "
                    f"状态={self._status_name(st_text) or '?'} MPos.{axis}={shown}\n"
                )
                last_progress = now
            moved = (
                last_move_pos is not None
                and start_pos is not None
                and abs(last_move_pos - start_pos) > 1.0
            )
            if moved and now - last_move_at > 8.0:
                return "stall", st_text
            if self._is_idle_status(st_text) and saw_motion:
                idle_hits += 1
                if idle_hits >= 2:
                    return "idle", st_text
            else:
                idle_hits = 0
            if self._is_idle_status(st_text) and not saw_motion and now - t0 > 10.0:
                return "nostart", st_text
            time.sleep(0.2)
        return "timeout", f"{label}超时 {timeout_sec:.0f}s"

    def _wait_backoff_idle(self, *, timeout_sec: float = 20.0, label: str = "退离限位") -> tuple[bool, str]:
        """短退让：见过运动或超过 1s 后的 Idle/Ready 即完成。"""
        t0 = time.time()
        saw_busy = False
        while time.time() - t0 < timeout_sec:
            if self._stop.is_set():
                return False, "已停止"
            st_text = self._query_status_text()
            if st_text.startswith("__query_fail__:"):
                return False, f"状态查询失败: {st_text.split(':', 1)[-1]}"
            if "<alarm" in (st_text or "").lower() or alarm_code_in_text(st_text) is not None:
                snippet = st_text.strip().replace("\n", " ")
                return False, f"{label}触发报警: {snippet[:160]}"
            if self._is_busy_status(st_text):
                saw_busy = True
            elif self._is_idle_status(st_text) and (saw_busy or time.time() - t0 > 1.0):
                return True, f"{label}完成"
            time.sleep(0.15)
        return False, f"{label}超时 {timeout_sec:.0f}s"

    def _backoff_hard_limit(self, axis: str, sign: str) -> tuple[bool, str]:
        """解锁并退开硬限位开关。"""
        try:
            self.send_command("$X", quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            return False, f"{axis} 解锁失败: {e}"
        time.sleep(0.3)
        cmd = far_hard_limit_backoff_cmd(axis, sign)
        self._append(f"  [{axis}] 退离硬限位: {cmd}\n")
        try:
            resp = self.send_command(cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            return False, f"{axis} 退离发送失败: {e}"
        text = self._rx_text(resp)
        if self._is_alarm1_text(text) or (
            alarm_code_in_text(text) not in (None,) and "<alarm" in text.lower()
        ):
            snippet = text.strip().replace("\n", " ")
            return False, f"{axis} 退离时再次报警: {snippet[:160]}"
        return self._wait_backoff_idle(label=f"{axis}退离限位")

    def _seek_one_hard_limit(self, axis: str, sign: str) -> tuple[bool, str]:
        """单轴走到硬限位，用触发位移作为最大行程，然后退开。"""
        start_text = self._query_status_text()
        start_pos = None
        if not start_text.startswith("__query_fail__:"):
            start_pos = self._mpos_axis(axis, start_text)
        cmd = far_hard_limit_seek_cmd(axis, sign)
        timeout = max(90.0, min(900.0, (_FAR_SEEK_MM / _FAR_SEEK_FEED) * 60.0 + 20.0))
        self._append(f"  [{axis}] 走向硬限位: {cmd}\n")
        try:
            resp = self.send_command(cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            return False, f"{axis} 发送失败: {e}"
        text = self._rx_text(resp)
        if self._is_alarm1_text(text):
            outcome, detail = "alarm1", text
        else:
            code = alarm_code_in_text(text)
            if code == 2:
                self._abort_far_motion()
                return False, f"{axis} 触发软限位 Alarm:2，未到硬限位"
            fault = self._fault_from_text(text, status_poll=bool(self._status_name(text)))
            if fault:
                self._abort_far_motion()
                return False, f"{axis} {fault}"
            outcome, detail = self._wait_until_hard_limit(
                axis=axis,
                start_pos=start_pos,
                timeout_sec=timeout,
                label=f"{axis}撞硬限位",
            )
        if outcome == "stop":
            self._abort_far_motion()
            return False, "已停止"
        if outcome != "alarm1":
            self._abort_far_motion()
            if outcome == "idle":
                return False, f"{axis} 走完 {_FAR_SEEK_MM:g}mm 仍未触发硬限位"
            if outcome == "nostart":
                return False, f"{axis} 指令已发但未开始运动"
            if outcome == "stall":
                return False, f"{axis} 位置不再变化且未触发硬限位，已停止"
            if alarm_code_in_text(detail) == 2:
                return False, f"{axis} 触发软限位 Alarm:2，未到硬限位"
            return False, f"{axis} 未撞到硬限位: {detail}"
        pos = self._mpos_axis(axis, detail)
        if pos is None:
            st2 = self._query_status_text()
            pos = self._mpos_axis(axis, st2)
        if pos is None:
            self._backoff_hard_limit(axis, sign)
            return False, f"{axis} 已 Alarm:1 但未解析到 MPos"
        if start_pos is None:
            travel = abs(pos)
            where = "起点未知"
        else:
            travel = far_travel_mm(start_pos, pos)
            where = f"起点 {start_pos:.3f}"
        self._append(
            f"  [{axis}] 硬限位 MPos={pos:.3f}（{where}）→ 最大行程 {travel:.3f} mm\n"
        )
        ok_back, back_detail = self._backoff_hard_limit(axis, sign)
        if not ok_back:
            return False, back_detail
        return True, f"{axis} 最大行程 {travel:.3f} mm"

    def _reverse_to_hard_limits(self, axes: tuple[str, ...] | list[str], sign: str) -> tuple[bool, str]:
        """XYZ 分轴撞硬限位。不读 $130–$132。"""
        seek_axes = [ax for ax in axes if ax in _XYZ]
        if not seek_axes:
            return True, "最远行程只测 XYZ，已跳过"
        was_on = bool(getattr(self.parent, "_soft_limit_on", False)) or self._far_soft_was_on
        self._far_soft_was_on = was_on
        self._append(
            f"最远行程: 不读 $$，方向{sign}，走到硬限位 Alarm:1 记为最大行程，"
            f"进给 F{_FAR_SEEK_FEED:g}\n"
        )
        self._append("关闭软限位: $20=0\n")
        try:
            self.send_command("$20=0", quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            self._append(f"关闭软限位失败: {e}\n")
        time.sleep(0.3)
        parts: list[str] = []
        try:
            for ax in seek_axes:
                if self._stop.is_set():
                    self._abort_far_motion()
                    return False, "已停止"
                ok, detail = self._seek_one_hard_limit(ax, sign)
                if not ok:
                    return False, detail
                parts.append(detail)
            return True, "最远行程 " + "；".join(parts)
        finally:
            self._restore_g90()

    def _reverse_move_before_home(self, key: str) -> tuple[bool, str]:
        """回零前反向预移（短距或最远行程）；未启用则直接成功。"""
        enabled, sign, dists, feed, mode = self._rev_params()
        if not enabled:
            return True, "未启用反向移动"
        axes = self._motion_axes(key)
        if not axes:
            return False, "无 A 轴，跳过 A 向预移"

        if mode == "far":
            return self._reverse_to_hard_limits(axes, sign)

        moves: list[tuple[str, float]] = []
        for ax in axes:
            d = float(dists.get(ax, 0.0) or 0.0)
            if d > 0:
                moves.append((ax, d))
        if not moves:
            return True, "各轴距离为 0，跳过反向预移"

        f = f"{feed:g}"
        last_detail = "预移完成"
        words = [f"{ax}{sign}{d:g}" for ax, d in moves]
        max_d = max(d for _, d in moves)
        wait_sec = max(60.0, min(600.0, (max_d / max(feed, 1.0)) * 60.0 + 45.0))
        ok, detail = self._send_rev_move_cmd(
            f"G21 G91 G1 {' '.join(words)} F{f}",
            wait_sec=wait_sec,
            moves=moves,
            sign=sign,
        )
        if not ok:
            return False, detail
        if "已跳过" in detail:
            return True, detail
        last_detail = detail

        try:
            self.send_command("G90", quick_debug_ui=False, log_level="INFO")
        except Exception:
            pass
        return True, last_detail

    def _execute_homing_once(
        self, key: str, cmd: str, *, timeout_sec: float = 180.0
    ) -> tuple[bool, str, float | None]:
        """先确认零位→可选反向预移→再回零。返回 (成功, 说明, 正式回零耗时秒)。"""
        if not self.is_connected():
            return False, "未连接", None
        if key == "A" and not (
            self._has_a_axis if self._has_a_axis is not None else self._probe_has_a_axis()
        ):
            return False, "无 A 轴，已跳过 $HA", None

        try:
            # 1) 当前不在零位则先回零
            ok, detail, pre_sec = self._ensure_at_zero(key, cmd, timeout_sec=timeout_sec)
            if not ok:
                return False, f"预回零失败: {detail}", pre_sec

            enabled, _, _, _, mode = self._rev_params()
            # 未启用反向预移：已在零位即可（若刚做了预回零，记入耗时）
            if not enabled:
                return True, detail, pre_sec

            # 2) 从零位反向离开（短距或最远行程）
            ok, detail = self._reverse_move_before_home(key)
            if not ok:
                return False, f"反向预移失败: {detail}", None
            if detail and "未启用" not in detail:
                self._append(f"  {detail}\n")
            if "跳过反向预移" in detail or "已跳过" in detail:
                return True, detail if "MPos" in detail else "已在零位（预移跳过）", None

            # 3) 正式回零并校验（最远行程后回零可能更久）
            home_timeout = timeout_sec
            if mode == "far":
                home_timeout = max(timeout_sec, 300.0)
            return self._run_home_command(key, cmd, timeout_sec=home_timeout, label="回零")
        finally:
            self._maybe_restore_far_soft_limit()

    def _round_steps(self, *, has_a: bool) -> list[tuple[str, str, str]]:
        """(显示标签, 轴键, 指令)。"""
        mode = ""
        try:
            mode = self._mode_combo.currentText()
        except Exception:
            mode = "全轴反复($H)"
        axis_steps = [
            ("X", "X", "$HX"),
            ("Y", "Y", "$HY"),
            ("Z", "Z", "$HZ"),
        ]
        if has_a:
            axis_steps.append(("A", "A", "$HA"))
        if "分轴+全轴" in mode:
            return axis_steps + [("全轴", "ALL", "$H")]
        if "分轴" in mode:
            return axis_steps
        return [("全轴", "ALL", "$H")]

    def _busy(self) -> bool:
        """仅在「线程仍活着且未请求停止」时视为占用，避免停止后仍弹「正在进行中」。"""
        t = self._thread
        return t is not None and t.is_alive() and not self._stop.is_set()

    def _prepare_start(self) -> bool:
        """开始前清理上一轮；若仍在跑则提示。成功返回 True。"""
        if self._busy():
            QMessageBox.warning(self.parent, "提示", "回零测试正在进行中，请先停止")
            return False
        t = self._thread
        if t is not None and t.is_alive():
            # 后台可能仍在等待串口响应；UI 线程绝不能 join，否则按钮会表现为卡死。
            self._append("上一轮正在停止，请稍候再开始\n")
            self.log("回零测试: 上一轮后台仍在停止中", "WARNING")
            return False
        self._thread = None
        return True

    def _stop_auto(self) -> None:
        """请求停止回零循环及行程摸底。"""
        self._stop.set()
        self._run_gen += 1
        self._stop_travel_survey()
        self._append("回零测试: 已请求停止\n")
        self.log("回零测试: 已请求停止", "INFO")
        t = self._thread
        if t is not None and t.is_alive():
            self._append("回零测试: 停止已生效（后台通信若未返回会自行结束）\n")
        else:
            self._thread = None

    def _travel_selected_axes(self) -> list[str]:
        """返回行程摸底已勾选的轴。"""
        return [a for a, cb in self._travel_checks.items() if cb.isChecked()]

    def _parse_travel_repeat(self) -> int | None:
        """解析行程摸底次数；非法输入返回 None。"""
        raw = (self._travel_repeat.text() if self._travel_repeat else "1").strip()
        if not raw:
            return 1
        try:
            n = int(raw)
        except ValueError:
            return None
        return n if n >= 1 else None

    def _update_travel_tip(self, *_args) -> None:
        """按勾选轴和次数刷新行程摸底提示。"""
        if self._travel_tip is None:
            return
        from controllers import TravelSurveyController

        axes = self._travel_selected_axes()
        if not axes:
            self._travel_tip.setText("请至少勾选一根轴。")
            return
        repeat = self._parse_travel_repeat()
        if repeat is None:
            self._travel_tip.setText("测试次数须为不小于 1 的整数。")
            return
        rules = []
        for axis in axes:
            op, limit = TravelSurveyController.CRITERIA[axis]
            rules.append(f"{axis}≥{limit:g}mm" if op == "ge" else f"{axis}>{limit:g}mm")
        self._travel_tip.setText(
            f"共 {repeat} 次；每次回零后以 F50 测 {'/'.join(axes)} 行程；要求 {'，'.join(rules)}。"
        )

    def _ensure_travel_controller(self):
        """懒创建行程摸底控制器并接线进度/结束信号。"""
        if self._travel_ctrl is not None:
            return self._travel_ctrl
        from common.executor import CommandExecutor
        from common.port import SerialCommandClient
        from controllers import TravelSurveyController

        send_async = getattr(self.parent, "_send_command_async", None)
        if not callable(send_async):
            raise RuntimeError("主窗口无 _send_command_async")

        def on_exchange(cmd: str) -> None:
            """把行程摸底发出的指令记入结果区。"""
            self._append(f"行程摸底 发送: {cmd}")

        client = SerialCommandClient(send_async, on_exchange=on_exchange)
        executor = CommandExecutor(client)
        ctrl = TravelSurveyController(executor)
        # 挂到 parent，避免模块对象非 QObject 导致无事件循环父级
        ctrl.setParent(self.parent)
        ctrl.progress.connect(
            lambda msg: self._append(f"[行程摸底] {msg}"),
            Qt.ConnectionType.QueuedConnection,
        )
        ctrl.finished.connect(
            self._on_travel_finished,
            Qt.ConnectionType.QueuedConnection,
        )
        self._travel_ctrl = ctrl
        sync = getattr(self.parent, "_sync_auto_unlock_executors", None)
        if callable(sync):
            sync()
        return ctrl

    def _start_travel_poll(self) -> None:
        """启动行程摸底状态轮询并保持 RX 窗口。"""
        if self._travel_poll is None:
            timer = QTimer(self.parent)
            timer.setInterval(100)
            timer.timeout.connect(self._poll_travel_status)
            self._travel_poll = timer
        if not self._travel_rx_held:
            acquire = getattr(self.parent, "acquire_rx_interest", None)
            if callable(acquire):
                acquire()
                self._travel_rx_held = True
        self._travel_poll.start()

    def _stop_travel_poll(self) -> None:
        """停止行程摸底轮询并释放 RX 窗口。"""
        if self._travel_poll is not None:
            self._travel_poll.stop()
        if self._travel_rx_held:
            release = getattr(self.parent, "release_rx_interest", None)
            if callable(release):
                release()
            self._travel_rx_held = False

    def _poll_travel_status(self) -> None:
        """摸底运行中周期性发送 ? 刷新机台状态。"""
        ctrl = self._travel_ctrl
        if ctrl is None or not getattr(ctrl, "running", False):
            self._stop_travel_poll()
            return
        send_async = getattr(self.parent, "_send_command_async", None)
        if callable(send_async):
            send_async("?", log_level="INFO", quick_debug_ui=False, clear_result=False)

    def _start_travel_survey(self) -> None:
        """校验参数后启动行程摸底控制器。"""
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        if self._thread is not None and self._thread.is_alive():
            QMessageBox.warning(self.parent, "提示", "回零测试正在进行中，请先停止")
            return
        axes = self._travel_selected_axes()
        repeat = self._parse_travel_repeat()
        if not axes or repeat is None:
            QMessageBox.warning(self.parent, "提示", "请检查轴选择与测试次数")
            return
        try:
            ctrl = self._ensure_travel_controller()
        except Exception as e:
            QMessageBox.critical(self.parent, "错误", f"行程摸底初始化失败: {e}")
            return
        if getattr(ctrl, "running", False):
            QMessageBox.warning(self.parent, "提示", "行程摸底已在运行中")
            return
        if self._travel_start_btn is not None:
            self._travel_start_btn.setEnabled(False)
        if self._travel_stop_btn is not None:
            self._travel_stop_btn.setEnabled(True)
        self._append(
            f"=== 行程摸底 开始 轴={'/'.join(axes)} 次数={repeat} ===\n"
        )
        self.log(f"回零测试: 开始行程摸底 轴={axes} 次数={repeat}", "INFO")
        self._start_travel_poll()
        ctrl.start(axes=axes, repeat_count=repeat)

    def _stop_travel_survey(self) -> None:
        """请求停止行程摸底并恢复按钮。"""
        ctrl = self._travel_ctrl
        if ctrl is not None and getattr(ctrl, "running", False):
            ctrl.stop()
            self._append("行程摸底: 已请求停止\n")
            self.log("回零测试: 行程摸底已停止", "INFO")
        self._stop_travel_poll()
        if self._travel_start_btn is not None:
            self._travel_start_btn.setEnabled(True)
        if self._travel_stop_btn is not None:
            self._travel_stop_btn.setEnabled(False)

    def _on_travel_finished(self, result: dict) -> None:
        """行程摸底结束：停轮询、恢复按钮并写结果。"""
        self._stop_travel_poll()
        if self._travel_start_btn is not None:
            self._travel_start_btn.setEnabled(True)
        if self._travel_stop_btn is not None:
            self._travel_stop_btn.setEnabled(False)
        summary = result.get("result") if isinstance(result, dict) else result
        self._append(f"行程摸底结果: {summary}\n")
        self.log(f"回零测试: 行程摸底结果 {summary}", "INFO")

    def _soft_limit_selected_axes(self) -> list[str]:
        """返回软限位功能测已勾选的轴。"""
        return [ax for ax, cb in self._sl_checks.items() if cb.isChecked()]

    def _soft_limit_params(self) -> tuple[float, float, float]:
        """读取进给、留边、超程并钳制范围。"""
        try:
            feed = float((self._sl_feed.text() or "1000").strip())
        except ValueError:
            feed = 1000.0
        try:
            margin = float((self._sl_margin.text() or "5").strip())
        except ValueError:
            margin = 5.0
        try:
            overshoot = float((self._sl_overshoot.text() or "2").strip())
        except ValueError:
            overshoot = 2.0
        return (
            max(50.0, min(feed, 5000.0)),
            max(0.5, min(margin, 50.0)),
            max(0.5, min(overshoot, 20.0)),
        )

    def _start_soft_limit_motion(self) -> None:
        """启动软限位开启后的 XYZ 行程内/超程功能测。"""
        if not self._prepare_start():
            return
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        if self._travel_ctrl is not None and getattr(self._travel_ctrl, "running", False):
            QMessageBox.warning(self.parent, "提示", "行程摸底正在进行中，请先停止")
            return
        axes = self._soft_limit_selected_axes()
        if not axes:
            QMessageBox.warning(self.parent, "提示", "请至少勾选一根轴（X/Y/Z）")
            return
        feed, margin, overshoot = self._soft_limit_params()
        restore = bool(self._sl_restore.isChecked())

        from utils.soft_limit_motion import run_soft_limit_motion_auto

        self._stop.clear()
        self._run_gen += 1
        gen = self._run_gen
        self._clear()
        self._append(
            f"=== 软限位功能测：轴={','.join(axes)} F={feed:g} "
            f"留边={margin:g}mm 超程={overshoot:g}mm "
            f"{'测完恢复$20' if restore else '保持$20=1'} ===\n"
        )

        def worker() -> None:
            """后台执行软限位功能测。"""
            release_rx = self._hold_rx_interest()
            try:
                if gen != self._run_gen or self._stop.is_set():
                    return

                def send(cmd):
                    """下发指令并回显到结果区。"""
                    self._append(f"发送: {cmd}\n")
                    return self.send_command(cmd, quick_debug_ui=False, log_level="INFO")

                def stop_wait(sec: float) -> bool:
                    """停止事件或换代则中断。"""
                    return self._stop.wait(sec) or gen != self._run_gen

                report = run_soft_limit_motion_auto(
                    send=send,
                    log=lambda msg: self._append(f"{msg}\n"),
                    stop_wait=stop_wait,
                    query_status=self._query_status_text,
                    axes=tuple(axes),
                    feed=feed,
                    margin=margin,
                    overshoot=overshoot,
                    restore_soft_limit=restore,
                )
                self._append(f"\n=== {report.summary()} ===\n")
                self.log(f"软限位功能测结束: {report.summary()}", "INFO")
            except Exception as e:
                self._append(f"软限位功能测异常: {e}\n")
                self.log(f"软限位功能测异常: {e}", "ERROR")
            finally:
                if release_rx is not None:
                    try:
                        release_rx()
                    except Exception:
                        pass
                if gen == self._run_gen:
                    self._stop.set()
                if self._thread is threading.current_thread():
                    self._thread = None

        self._thread = threading.Thread(
            target=worker, daemon=True, name="SoftLimitMotion"
        )
        self._thread.start()
        self.log(
            f"软限位功能测已启动（轴={','.join(axes)} F={feed:g}）",
            "INFO",
        )

    # 无 $$ 时的回抽逼近/退让兜底；退让统一取小回退，勿用行程中点
    _PULLOFF_SOFT = {
        "X": {"probe": 25.0, "retract": -SAFE_RETRACT_MM, "retract_feed": SAFE_RETRACT_FEED},
        "Y": {"probe": 25.0, "retract": -SAFE_RETRACT_MM, "retract_feed": SAFE_RETRACT_FEED},
        "Z": {"probe": 25.0, "retract": -SAFE_RETRACT_MM, "retract_feed": SAFE_RETRACT_FEED},
    }

    def _pulloff_selected_axes(self) -> list[str]:
        """返回回抽验证已勾选的 X/Y/Z 轴。"""
        axes: list[str] = []
        if self._pulloff_axis_x.isChecked():
            axes.append("X")
        if self._pulloff_axis_y.isChecked():
            axes.append("Y")
        if self._pulloff_axis_z.isChecked():
            axes.append("Z")
        return axes

    def _pulloff_mode_key(self) -> str:
        """解析回抽模式：auto / plus2 / dollar27。"""
        data = self._pulloff_mode.currentData()
        if isinstance(data, str) and data:
            return data
        text = (self._pulloff_mode.currentText() or "").strip()
        if "2mm" in text or "+2" in text:
            return "plus2"
        if "强制" in text:
            return "dollar27"
        return "auto"

    def _pulloff_params(self) -> tuple[float, float, float]:
        """读取回抽期望、容差与逼近进给并钳制范围。"""
        try:
            expect = float((self._pulloff_expect.text() or "5").strip())
        except ValueError:
            expect = 5.0
        try:
            tol = float((self._pulloff_tol.text() or "1").strip())
        except ValueError:
            tol = 1.0
        try:
            feed = float((self._pulloff_feed.text() or "50").strip())
        except ValueError:
            feed = 50.0
        expect = max(0.1, min(expect, 50.0))
        tol = max(0.05, min(tol, 20.0))
        feed = max(1.0, min(feed, 500.0))
        return expect, tol, feed

    def _fetch_machine_profile(self) -> MachineProfile:
        """发送 $$ / $V 构建机台 profile；失败则用默认值。"""
        dollar_text = ""
        version_text = ""
        try:
            self._append("机台参数: 发送 $$ …\n")
            resp = self.send_command("$$", quick_debug_ui=False, log_level="INFO")
            dollar_text = self._rx_text(resp)
        except Exception as e:
            self._append(f"机台参数: $$ 失败（将用默认）: {e}\n")
        try:
            self._append("机台参数: 发送 $V …\n")
            resp_v = self.send_command("$V", quick_debug_ui=False, log_level="INFO")
            version_text = self._rx_text(resp_v)
        except Exception as e:
            self._append(f"机台参数: $V 失败（版本门控可能不准）: {e}\n")
        profile = build_machine_profile(
            dollar_text=dollar_text or None,
            version_text=version_text or None,
        )
        if not profile.settings:
            profile = fallback_profile()
            if version_text:
                v = build_machine_profile(version_text=version_text)
                profile.main_version = v.main_version
                profile.vice_version = v.vice_version
                profile.extended_axis_version = v.extended_axis_version
                profile.raw_v = v.raw_v
                profile.source = "fallback+$V"
        self._append(f"机台参数: {profile.summary()}\n")
        return profile

    def _apply_pulloff_profile(
        self, profile: MachineProfile, *, mode: str, tol: float
    ) -> tuple[float, str]:
        """按 profile+模式计算期望，并缓存各轴几何；期望框在 UI 线程刷新。"""
        expect, note = profile.pulloff_expect_mm(mode=mode)
        tol = max(0.05, min(float(tol), 20.0))
        geom: dict[str, dict[str, float]] = {}
        for ax in ("X", "Y", "Z"):
            geom[ax] = profile.axis_geometry(ax, expect_mm=expect, tol_mm=tol)
        self._pulloff_geom = geom
        expect_txt = f"{expect:g}"

        def apply() -> None:
            """在 UI 线程把计算出的期望回抽写回输入框。"""
            self._pulloff_expect.setText(expect_txt)

        try:
            self.parent.run_on_ui(apply)
        except Exception:
            pass
        return expect, note

    def _axis_soft(self, axis: str) -> dict[str, float]:
        """取该轴回抽逼近/退让几何，缺省用兜底表。"""
        soft = self._pulloff_geom.get(axis) or self._PULLOFF_SOFT.get(axis)
        if soft:
            return soft
        return {
            "probe": 25.0,
            "retract": -SAFE_RETRACT_MM,
            "retract_feed": SAFE_RETRACT_FEED,
        }

    def _mpos_axis(self, axis: str, text: str) -> float | None:
        """从状态文本解析指定轴的 MPos。"""
        coords = self._parse_mpos(text)
        if not coords:
            return None
        idx = {"X": 0, "Y": 1, "Z": 2, "A": 3}.get(axis)
        if idx is None or idx >= len(coords):
            return None
        return float(coords[idx])

    def _is_alarm1_text(self, text: str) -> bool:
        """判断回包是否为限位 Alarm:1。"""
        low = (text or "").lower()
        if "<alarm" not in low and "alarm:" not in low:
            return False
        m = re.search(r"(?i)alarm:\s*(\d+)", text or "")
        if m:
            return int(m.group(1)) == 1
        # 状态行为 <Alarm:1|...> 或仅 Alarm 且无其它码时保守当作限位
        m2 = re.search(r"(?i)<alarm:(\d+)", text or "")
        if m2:
            return int(m2.group(1)) == 1
        return "<alarm" in low

    def _wait_alarm1_or_idle(
        self, *, timeout_sec: float = 90.0, label: str = "逼近限位"
    ) -> tuple[str, str]:
        """轮询直至 Alarm:1（成功撞限位）或非预期故障/超时。

        返回 ``(outcome, detail)``：outcome 为 ``alarm1`` / ``idle`` / ``fault`` / ``stop`` / ``timeout``。
        """
        t0 = time.time()
        last_progress = 0.0
        while time.time() - t0 < timeout_sec:
            if self._stop.is_set():
                return "stop", "已停止"
            st_text = self._query_status_text()
            if st_text.startswith("__query_fail__:"):
                return "fault", f"状态查询失败: {st_text.split(':', 1)[-1]}"
            if self._is_alarm1_text(st_text):
                return "alarm1", st_text
            fault = self._fault_from_text(st_text, status_poll=True)
            if fault and "Alarm" in fault:
                # 其它 Alarm 码
                if not self._is_alarm1_text(st_text):
                    return "fault", fault
            elif fault:
                return "fault", fault
            status = self._status_name(st_text) or "?"
            now = time.time()
            if now - last_progress >= 2.0:
                self._append(f"  {label}中… {now - t0:.0f}s 状态={status}\n")
                last_progress = now
            if self._is_idle_status(st_text):
                # 未撞到限位就停稳 → 目标不够远或限位未触发
                return "idle", st_text
            time.sleep(0.25)
        return "timeout", f"{label}超时 {timeout_sec:.0f}s"

    def _creep_to_home_limit(
        self, axis: str, *, feed: float, timeout_sec: float = 90.0
    ) -> tuple[bool, float | None, str]:
        """从零点慢速压向回零侧硬限位，返回 (撞到限位?, |MPos|, 说明)。"""
        soft = self._axis_soft(axis)
        target = float(soft["probe"])
        cmd = f"G53 G90 G21 G1 {axis}{target:g} F{feed:g}"
        self._append(f"  [{axis}] 慢速逼近限位: {cmd}\n")
        try:
            self.send_command(cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            return False, None, f"发送失败: {e}"
        outcome, detail = self._wait_alarm1_or_idle(
            timeout_sec=timeout_sec, label=f"{axis}逼近限位"
        )
        if outcome == "stop":
            return False, None, detail
        if outcome == "fault":
            return False, None, detail
        if outcome == "timeout":
            return False, None, detail
        if outcome == "idle":
            return False, None, f"未触发硬限位即停稳（目标 {axis}={target:g}）"
        # alarm1
        pos = self._mpos_axis(axis, detail if isinstance(detail, str) else "")
        if pos is None:
            st2 = self._query_status_text()
            pos = self._mpos_axis(axis, st2)
        if pos is None:
            return True, None, "已 Alarm:1 但未解析到 MPos"
        return True, abs(pos), f"Alarm:1 MPos.{axis}={pos:.4f} |MPos|={abs(pos):.4f}"

    def _unlock_and_retract(self, axis: str) -> None:
        """解锁并小幅退让脱离限位（勿回行程中点，Z 下移可能撞刀库）。"""
        soft = self._axis_soft(axis)
        retract = float(soft.get("retract", -SAFE_RETRACT_MM))
        feed = float(soft.get("retract_feed", SAFE_RETRACT_FEED))
        try:
            self.send_command("$X", quick_debug_ui=False, log_level="INFO")
        except Exception:
            pass
        time.sleep(0.3)
        cmd = f"G53 G90 G21 G1 {axis}{retract:g} F{feed:g}"
        self._append(f"  [{axis}] 解锁退让: {cmd}\n")
        try:
            self.send_command(cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            self._append(f"  [{axis}] 退让发送失败: {e}\n")
            return
        ok, detail = self._wait_idle(timeout_sec=60.0, label=f"{axis}退让")
        if not ok:
            self._append(f"  [{axis}] 退让异常: {detail}\n")
            try:
                self.send_command("$X", quick_debug_ui=False, log_level="INFO")
            except Exception:
                pass

    def _verify_axis_pulloff(
        self, axis: str, *, expect: float, tol: float, feed: float
    ) -> tuple[bool, str]:
        """单轴：回零 → 慢速撞限位 → 判 |MPos|∈[expect±tol]。"""
        cmd = _HOMING_CMDS[axis]
        ok, detail, home_sec = self._execute_homing_once(axis, cmd)
        if not ok:
            return False, f"回零失败: {detail}"
        if home_sec is not None:
            self._record_home_time(home_sec)
        self._append(f"  [{axis}] 回零通过 — {detail}{self._fmt_sec(home_sec)}\n")

        hit, abs_pos, creep_detail = self._creep_to_home_limit(axis, feed=feed)
        self._append(f"  [{axis}] {creep_detail}\n")
        if not hit or abs_pos is None:
            self._unlock_and_retract(axis)
            return False, creep_detail

        lo, hi = expect - tol, expect + tol
        ok_span = lo <= abs_pos <= hi
        verdict = "OK" if ok_span else "NG"
        msg = (
            f"触发 |MPos|={abs_pos:.4f} 期望={expect:g}±{tol:g} "
            f"[{lo:g},{hi:g}] → {verdict}"
        )
        self._unlock_and_retract(axis)
        return ok_span, msg

    def _start_pulloff_verify(self) -> None:
        """开始回零回抽验证（默认 $27；可选 +2mm 门控）。"""
        if not self._prepare_start():
            return
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        axes = self._pulloff_selected_axes()
        if not axes:
            QMessageBox.warning(self.parent, "提示", "请至少勾选一根轴（X/Y/Z）")
            return
        mode = self._pulloff_mode_key()
        _, tol, feed = self._pulloff_params()

        self._stop.clear()
        self._run_gen += 1
        gen = self._run_gen
        self._has_a_axis = False
        self._pulloff_geom = {}
        self._clear()
        self._reset_home_stats()
        self._append(
            f"=== 回零回抽验证：轴={','.join(axes)} 模式={mode} "
            f"容差±{tol:g}mm 逼近F={feed:g} ===\n"
            "先读 $$/$V，再按模式确定期望回抽…\n\n"
        )

        def worker() -> None:
            """后台按轴执行回零回抽验证。"""
            release_rx = self._hold_rx_interest()
            ok_n = 0
            fail_n = 0
            try:
                if gen != self._run_gen or self._stop.is_set():
                    return
                profile = self._fetch_machine_profile()
                expect, note = self._apply_pulloff_profile(
                    profile, mode=mode, tol=tol
                )
                self._append(f"判定: {note} → 期望={expect:g}±{tol:g}mm\n")
                for ax in axes:
                    g = self._axis_soft(ax)
                    self._append(
                        f"  [{ax}] 行程≈{g.get('travel', 0):g} "
                        f"逼近={g['probe']:g} 退让={g['retract']:g}\n"
                    )
                self._append("\n")
                self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                for axis in axes:
                    if gen != self._run_gen or self._stop.is_set():
                        self._append("已停止\n")
                        break
                    self._append(f"—— {axis} 轴 ——\n")
                    self.log(f"回抽验证: 开始 {axis} 轴", "INFO")
                    try:
                        self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                    except Exception:
                        pass
                    ok, msg = self._verify_axis_pulloff(
                        axis, expect=expect, tol=tol, feed=feed
                    )
                    if gen != self._run_gen:
                        self._append("已停止\n")
                        break
                    if ok:
                        ok_n += 1
                        self._append(f"  [{axis}] {msg}\n")
                        self.log(f"回抽验证 {axis}: {msg}", "INFO")
                    else:
                        fail_n += 1
                        self._append(f"  [{axis}] {msg}\n")
                        self.log(f"回抽验证 {axis}: {msg}", "WARNING")
                else:
                    total = ok_n + fail_n
                    summary = (
                        f"通过 {ok_n}/{total}，失败 {fail_n}"
                        if total
                        else "未执行"
                    )
                    self._append(f"\n=== 回零回抽验证结束：{summary} ===\n")
                    self.log(f"回抽验证结束: {summary}", "INFO")
            except Exception as e:
                self._append(f"回抽验证异常: {e}\n")
                self.log(f"回抽验证异常: {e}", "ERROR")
            finally:
                if release_rx is not None:
                    try:
                        release_rx()
                    except Exception:
                        pass
                if gen == self._run_gen:
                    self._stop.set()
                if self._thread is threading.current_thread():
                    self._thread = None

        self._thread = threading.Thread(
            target=worker, daemon=True, name="HomingPulloffVerify"
        )
        self._thread.start()
        self.log(
            f"回抽验证已启动（轴={','.join(axes)} 模式={mode} 容差±{tol:g}）",
            "INFO",
        )

    def _reg_tol_feed(self) -> tuple[float, float]:
        """读取原理回归的回抽容差与逼近进给。"""
        try:
            tol = float((self._reg_tol.text() or "1").strip())
        except ValueError:
            tol = 1.0
        try:
            feed = float((self._pulloff_feed.text() or "50").strip())
        except ValueError:
            feed = 50.0
        return max(0.05, min(tol, 20.0)), max(1.0, min(feed, 500.0))

    def _reg_record(
        self, rows: list[tuple[str, str, str]], name: str, ok: bool | None, detail: str
    ) -> None:
        """ok: True=PASS False=FAIL None=SKIP。"""
        if ok is True:
            mark = "PASS"
        elif ok is False:
            mark = "FAIL"
        else:
            mark = "SKIP"
        rows.append((name, mark, detail))
        self._append(f"  [{mark}] {name}: {detail}\n")
        level = "INFO" if ok is not False else "WARNING"
        self.log(f"回零回归 {mark} {name}: {detail}", level)

    def _reg_stopped(self, gen: int) -> bool:
        """本轮回归是否已被新一轮或停止请求作废。"""
        return gen != self._run_gen or self._stop.is_set()

    def _start_principle_regression(self) -> None:
        """一键：profile → $H/isHomed → $27 回抽 → 分轴 → 可选 A。"""
        if not self._prepare_start():
            return
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        do_h = self._reg_step_h.isChecked()
        do_pulloff = self._reg_step_pulloff.isChecked()
        do_axes = self._reg_step_axes.isChecked()
        do_a = self._reg_step_a.isChecked()
        if not any((do_h, do_pulloff, do_axes, do_a)):
            QMessageBox.warning(self.parent, "提示", "请至少勾选一项回归步骤")
            return
        tol, feed = self._reg_tol_feed()
        axes = self._pulloff_selected_axes() or ["X", "Y", "Z"]

        self._stop.clear()
        self._run_gen += 1
        gen = self._run_gen
        self._has_a_axis = None
        self._pulloff_geom = {}
        self._clear()
        self._reset_home_stats()
        self._append(
            "=== 回零原理回归（对照 limits_go_home / $27）===\n"
            f"步骤: $H={do_h} 回抽={do_pulloff} 分轴={do_axes} A={do_a} "
            f"轴={','.join(axes)} 容差±{tol:g} 逼近F={feed:g}\n\n"
        )

        def worker() -> None:
            """后台执行回零原理回归各步骤并汇总。"""
            release_rx = self._hold_rx_interest()
            rows: list[tuple[str, str, str]] = []
            try:
                if self._reg_stopped(gen):
                    return
                try:
                    self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                except Exception:
                    pass

                profile = self._fetch_machine_profile()
                expect, note = self._apply_pulloff_profile(
                    profile, mode="dollar27", tol=tol
                )
                self._append(f"判定基准: {note} → 期望回抽={expect:g}±{tol:g}mm\n\n")

                has_a = self._probe_has_a_axis()

                # —— 1) 全轴 $H + isHomed ——
                if do_h and not self._reg_stopped(gen):
                    self._append("—— [1] $H 全流程 + isHomed ——\n")
                    ok, detail, home_sec = self._run_home_command(
                        "ALL", "$H", label="全轴回零"
                    )
                    if self._reg_stopped(gen):
                        self._append("已停止\n")
                        return
                    if home_sec is not None and ok:
                        self._record_home_time(home_sec)
                    self._reg_record(
                        rows,
                        "$H MPos≈0",
                        ok,
                        f"{detail}{self._fmt_sec(home_sec)}",
                    )
                    if ok:
                        flag, hdetail = self._read_is_homed()
                        if flag is None:
                            self._reg_record(
                                rows, "$H → |H:1", None, f"无法读取 ({hdetail})"
                            )
                        else:
                            self._reg_record(
                                rows,
                                "$H → |H:1",
                                flag is True,
                                f"{hdetail}（期望 1，整机 $H 成功置 sys.isHomed）",
                            )
                    else:
                        self._reg_record(
                            rows, "$H → |H:1", False, "因 $H 失败跳过 isHomed 判定"
                        )

                # —— 2) $27 回抽 ——
                if do_pulloff and not self._reg_stopped(gen):
                    self._append(
                        f"—— [2] $27 回抽验证（期望={expect:g}±{tol:g}）——\n"
                    )
                    for axis in axes:
                        if self._reg_stopped(gen):
                            self._append("已停止\n")
                            return
                        try:
                            self.send_command(
                                "$X", quick_debug_ui=False, log_level="INFO"
                            )
                        except Exception:
                            pass
                        ok, msg = self._verify_axis_pulloff(
                            axis, expect=expect, tol=tol, feed=feed
                        )
                        self._reg_record(rows, f"{axis} 回抽=$27", ok, msg)

                # —— 3) 分轴 ——
                if do_axes and not self._reg_stopped(gen):
                    self._append("—— [3] 分轴 $HX/$HY/$HZ ——\n")
                    for axis in axes:
                        if self._reg_stopped(gen):
                            self._append("已停止\n")
                            return
                        try:
                            self.send_command(
                                "$X", quick_debug_ui=False, log_level="INFO"
                            )
                        except Exception:
                            pass
                        # 先离开零点，避免“已在零位”掩盖 seek
                        self._unlock_and_retract(axis)
                        if self._reg_stopped(gen):
                            return
                        cmd = _HOMING_CMDS[axis]
                        ok, detail, home_sec = self._run_home_command(
                            axis, cmd, label=f"{axis}分轴回零"
                        )
                        if home_sec is not None and ok:
                            self._record_home_time(home_sec)
                        self._reg_record(
                            rows,
                            f"{cmd} MPos≈0",
                            ok,
                            f"{detail}{self._fmt_sec(home_sec)}",
                        )
                    flag, hdetail = self._read_is_homed()
                    if flag is None:
                        self._reg_record(
                            rows, "分轴后 |H:", None, f"无法读取 ({hdetail})"
                        )
                    elif do_h:
                        # 前面已成功 $H 时，分轴不应单独清零 isHomed
                        self._reg_record(
                            rows,
                            "分轴后 |H:保持",
                            flag is True,
                            f"{hdetail}（此前 $H 成功时应仍为 1；"
                            "分轴路径不置/不清 isHomed）",
                        )
                    else:
                        self._reg_record(
                            rows,
                            "分轴后 |H:",
                            None,
                            f"{hdetail}（未跑 $H：分轴成功也不置 isHomed=1，仅记录）",
                        )

                # —— 4) A 轴 ——
                if do_a and not self._reg_stopped(gen):
                    self._append("—— [4] A 轴 $HA ——\n")
                    if not has_a:
                        self._reg_record(
                            rows,
                            "$HA",
                            None,
                            "未检测到第四轴（$H 应静默跳过 A；"
                            "在线时 $HA 离线会 Alarm:9）",
                        )
                    else:
                        try:
                            self.send_command(
                                "$X", quick_debug_ui=False, log_level="INFO"
                            )
                        except Exception:
                            pass
                        ok, detail, home_sec = self._run_home_command(
                            "A", "$HA", label="A轴回零"
                        )
                        if home_sec is not None and ok:
                            self._record_home_time(home_sec)
                        self._reg_record(
                            rows,
                            "$HA MPos≈0",
                            ok,
                            f"{detail}{self._fmt_sec(home_sec)}；"
                            "A 回抽固定≈5°，勿用 $27 卡",
                        )

                # 汇总
                if self._reg_stopped(gen):
                    self._append("已停止\n")
                    return
                pass_n = sum(1 for _, m, _ in rows if m == "PASS")
                fail_n = sum(1 for _, m, _ in rows if m == "FAIL")
                skip_n = sum(1 for _, m, _ in rows if m == "SKIP")
                self._append("\n=== 回零原理回归汇总 ===\n")
                for name, mark, detail in rows:
                    self._append(f"  {mark:4}  {name}: {detail}\n")
                summary = f"PASS {pass_n} / FAIL {fail_n} / SKIP {skip_n}"
                self._append(f"\n结果: {summary}\n")
                self.log(f"回零原理回归结束: {summary}", "INFO")
            except Exception as e:
                self._append(f"回零原理回归异常: {e}\n")
                self.log(f"回零原理回归异常: {e}", "ERROR")
            finally:
                if release_rx is not None:
                    try:
                        release_rx()
                    except Exception:
                        pass
                if gen == self._run_gen:
                    self._stop.set()
                if self._thread is threading.current_thread():
                    self._thread = None

        self._thread = threading.Thread(
            target=worker, daemon=True, name="HomingPrincipleRegression"
        )
        self._thread.start()
        self.log("回零原理回归已启动", "INFO")

    def _start_oneshot(self, key: str) -> None:
        """启动单轴或全轴单次回零。"""
        if not self._prepare_start():
            return
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        cmd = _HOMING_CMDS.get(key, "$H")
        self._stop.clear()
        self._run_gen += 1
        gen = self._run_gen
        self._has_a_axis = None
        self._clear()
        self._reset_home_stats()
        self._append(f"=== 单次回零: {key} → {cmd} ===\n")

        def worker() -> None:
            """后台执行一次回零并写通过/失败。"""
            release_rx = self._hold_rx_interest()
            try:
                if gen != self._run_gen or self._stop.is_set():
                    return
                self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                has_a = self._probe_has_a_axis()
                if key == "A" and not has_a:
                    self._append("结果: 跳过 — 无 A 轴，不发送 $HA\n")
                    self.log("回零测试跳过: 无 A 轴", "INFO")
                    return
                if gen != self._run_gen or self._stop.is_set():
                    self._append("已停止\n")
                    return
                ok, detail, home_sec = self._execute_homing_once(key, cmd)
                if gen != self._run_gen:
                    return
                if ok:
                    if home_sec is not None:
                        self._record_home_time(home_sec)
                    self._append(f"结果: 通过 — {detail}{self._fmt_sec(home_sec)}\n")
                    self.log(
                        f"回零测试通过: {cmd} — {detail}{self._fmt_sec(home_sec)}",
                        "INFO",
                    )
                else:
                    self._append(f"结果: 失败 — {detail}{self._fmt_sec(home_sec)}\n")
                    self.log(
                        f"回零测试失败: {cmd} — {detail}{self._fmt_sec(home_sec)}",
                        "ERROR",
                    )
            except Exception as e:
                self._append(f"回零异常: {e}\n")
                self.log(f"回零测试异常: {e}", "ERROR")
            finally:
                if release_rx is not None:
                    try:
                        release_rx()
                    except Exception:
                        pass
                if gen == self._run_gen:
                    self._stop.set()
                if self._thread is threading.current_thread():
                    self._thread = None

        self._thread = threading.Thread(target=worker, daemon=True, name="HomingOneShot")
        self._thread.start()

    def _start_auto(self) -> None:
        """按模式启动多轮反复回零测试。"""
        if not self._prepare_start():
            return
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        try:
            interval_ms = int(float((self._interval_ms.text() or "2000").strip()))
        except ValueError:
            interval_ms = 2000
        interval_ms = max(200, min(interval_ms, 600_000))
        try:
            n = int(float((self._repeat_count.text() or "1").strip()))
        except ValueError:
            n = 1
        n = max(1, min(n, 10_000))
        interval_sec = interval_ms / 1000.0
        enabled, sign, dists, feed, mode = self._rev_params()

        self._stop.clear()
        self._run_gen += 1
        gen = self._run_gen
        self._has_a_axis = None
        self._clear()
        self._reset_home_stats()
        self._append(
            f"=== 回零反复测试（共 {n} 轮，间隔 {interval_ms} ms）===\n"
        )
        if enabled:
            if mode == "far":
                self._append(
                    f"反向预移: 最远行程(撞硬限位) 方向{sign} "
                    f"F{_FAR_SEEK_FEED:g}\n"
                )
            else:
                self._append(
                    f"反向预移: 短距 方向{sign} "
                    f"X={dists['X']:g} Y={dists['Y']:g} Z={dists['Z']:g}mm F{feed:g}\n"
                )
        else:
            self._append("反向预移: 关闭\n")

        def worker() -> None:
            """后台按轮执行反复回零并统计成败。"""
            ok_n = 0
            fail_n = 0
            release_rx = self._hold_rx_interest()
            try:
                if gen != self._run_gen or self._stop.is_set():
                    return
                self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                has_a = self._probe_has_a_axis()
                steps = self._round_steps(has_a=has_a)
                self._append(f"每轮指令: {[c for _, _, c in steps]}\n\n")
                for i in range(n):
                    if gen != self._run_gen or self._stop.is_set():
                        self._append(f"在第 {i + 1}/{n} 轮前已停止\n")
                        break
                    self._append(f"—— 第 {i + 1}/{n} 轮 ——\n")
                    self.log(f"回零反复: 第 {i + 1}/{n} 轮开始", "INFO")
                    self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                    round_ok = True
                    for label, key, cmd in steps:
                        if gen != self._run_gen or self._stop.is_set():
                            round_ok = False
                            self._append("已停止\n")
                            break
                        ok, detail, home_sec = self._execute_homing_once(key, cmd)
                        if gen != self._run_gen:
                            round_ok = False
                            self._append("已停止\n")
                            break
                        if ok:
                            if home_sec is not None:
                                self._record_home_time(home_sec)
                            self._append(
                                f"  [{label}] 通过 — {detail}{self._fmt_sec(home_sec)}\n"
                            )
                        else:
                            round_ok = False
                            fail_n += 1
                            self._append(
                                f"  [{label}] 失败 — {detail}{self._fmt_sec(home_sec)}\n"
                            )
                            self.log(
                                f"回零反复失败 第{i + 1}轮 {label} {cmd}: {detail}",
                                "ERROR",
                            )
                            self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                    else:
                        if round_ok:
                            ok_n += 1
                        if i < n - 1:
                            self._append(f"等待间隔 {interval_ms} ms…\n")
                            self.log(
                                f"回零反复: 第 {i + 1} 轮结束，等待 {interval_ms} ms",
                                "INFO",
                            )
                            if self._stop.wait(interval_sec) or gen != self._run_gen:
                                self._append(f"在第 {i + 1}/{n} 轮后已停止\n")
                                break
                        continue
                    break
                else:
                    times = self._home_times
                    if times:
                        avg = sum(times) / len(times)
                        time_summary = (
                            f"，回零耗时 平均 {avg:.2f}s / "
                            f"最小 {min(times):.2f}s / 最大 {max(times):.2f}s "
                            f"（{len(times)} 次）"
                        )
                    else:
                        time_summary = ""
                    self._append(
                        f"\n=== 回零反复结束：成功轮次 {ok_n}/{n}，失败指令次数 {fail_n}"
                        f"{time_summary} ===\n"
                    )
                    self.log(
                        f"回零反复结束: 成功轮次 {ok_n}/{n}，失败指令 {fail_n}{time_summary}",
                        "INFO",
                    )
            except Exception as e:
                self._append(f"回零反复异常: {e}\n")
                self.log(f"回零反复异常: {e}", "ERROR")
            finally:
                if release_rx is not None:
                    try:
                        release_rx()
                    except Exception:
                        pass
                if gen == self._run_gen:
                    self._stop.set()
                if self._thread is threading.current_thread():
                    self._thread = None

        self._thread = threading.Thread(target=worker, daemon=True, name="HomingAutoTest")
        self._thread.start()
        self.log(f"回零反复测试已启动（{n} 轮，间隔 {interval_ms} ms）", "INFO")
