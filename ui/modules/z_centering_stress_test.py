"""专项测试 → 分中Z压测：三层闭环（Z 重复性 / 整机分中 / 换刀后复探 ΔZ）。

挂载：主窗口「专项测试」子标签，首次切入时构建。
层1 复用 ``ZCenteringRepeatController``；层2 复用 ``CenteringController``（中位数写 G54）；
层3 ``ZWorkZeroReprobeController``：设零 → 换刀 → G53 离刀库 → G54 X0 Y0 → 还刀 T0 → 下探针探 Z。
本页自建 ``CommandExecutor`` 与 ``ProductionTestDispatch``，不占用产测全局 dispatch。
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from common.executor import CommandExecutor
from common.port import SerialCommandClient
from core.controllers import (
    CenteringController,
    ZCenteringRepeatController,
    ZWorkZeroReprobeController,
    format_z_centering_report_lines,
)
from core.dispatch import ProductionTestDispatch
from ui.qt_style import (
    CTRL_HEIGHT,
    FONT_UI_SMALL,
    apply_compact_layout,
    make_scroll_text,
    tune_form_control,
    tune_push_button,
    tune_spin_box,
)
from utils.machine_profile import parse_dollar_settings_numeric
from utils.z_centering_stress import (
    next_enabled_layer,
    overall_suite_result,
    parse_tool_cycle,
    write_z_centering_stress_excel,
)

_SETTINGS_ORG = "CNC4TestTool"
_SETTINGS_APP = "ZCenteringStressTest"
_TAB_TITLE = "分中Z压测"
_TABLE_HEADERS = (
    "层",
    "轮次",
    "刀号",
    "$201",
    "设零Z",
    "复探Z",
    "ΔZ",
    "工件Z",
    "判定",
    "备注",
)


class ZCenteringStressTestModule:
    """分中 Z 三层压测专项页。"""

    _POLL_MS = 100

    def __init__(self, parent, notebook, send_command_async, is_connected, log):
        """保存主窗口回调；执行器与控制器在首次开始时装配。"""
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.result_text = None
        self._settings = QSettings(_SETTINGS_ORG, _SETTINGS_APP)
        self._client: SerialCommandClient | None = None
        self._executor: CommandExecutor | None = None
        self._dispatch = ProductionTestDispatch()
        self._z_ctrl: ZCenteringRepeatController | None = None
        self._center_ctrl: CenteringController | None = None
        self._reprobe_ctrl: ZWorkZeroReprobeController | None = None
        self._poll_timer: QTimer | None = None
        self._poll_rx_held = False
        self._shutdown = False
        self._suite_active = False
        self._user_stop = False
        self._enabled: dict[int, bool] = {1: True, 2: True, 3: True}
        self._current_layer: int | None = None
        self._z_set: float | None = None
        self._need_setzero = False
        self._layer1: dict = {}
        self._layer2: dict = {}
        self._layer3: dict = {}
        self._cb_l1: QCheckBox | None = None
        self._cb_l2: QCheckBox | None = None
        self._cb_l3: QCheckBox | None = None
        self._len_spin: QDoubleSpinBox | None = None
        self._wid_spin: QDoubleSpinBox | None = None
        self._l1_times: QSpinBox | None = None
        self._l1_limit: QDoubleSpinBox | None = None
        self._l2_times: QSpinBox | None = None
        self._l3_times: QSpinBox | None = None
        self._l3_limit: QDoubleSpinBox | None = None
        self._tools_edit: QLineEdit | None = None
        self._start_btn: QPushButton | None = None
        self._stop_btn: QPushButton | None = None
        self._export_btn: QPushButton | None = None
        self._stats_label: QLabel | None = None
        self._progress: QProgressBar | None = None
        self._table: QTableWidget | None = None
        self._root_tab: QWidget | None = None

    @property
    def running(self) -> bool:
        """套件或任一控制器仍在跑。"""
        if self._suite_active:
            return True
        for ctrl in (self._z_ctrl, self._center_ctrl, self._reprobe_ctrl):
            if ctrl is not None and getattr(ctrl, "running", False):
                return True
        return False

    def create_tab(self, notebook=None, *, page: QWidget | None = None) -> None:
        """创建分中 Z 压测页；page 为占位页时填入而不 addTab。"""
        if page is not None:
            tab = page
        else:
            target = notebook if notebook is not None else self.notebook
            tab = QWidget()
            target.addTab(tab, _TAB_TITLE)
        if tab.layout() is not None:
            return
        self._root_tab = tab

        root = QVBoxLayout(tab)
        apply_compact_layout(root, spacing=6)

        hint = QLabel(
            "对准「分中完换刀再回工件零，表面偶发对不上」：层1 只探上表面看探针重复性；"
            "层2 固定位置整机分中，用多次 Z 中位数写 G54（G10 L20）；"
            "层3 取刀后先 G53 抬离刀库再回 G54 X0 Y0，还刀 T0 后才 M122 探 Z；"
            "不在刀库位置降工件 Z，也不带着刀接近表面。"
            "前置：探针下移后停在工件正上方；长度=Y、宽度=X，须接近实物。"
            "快探回包不会再当成慢探；一轮收尾后不再接探。探空（Alarm 5）会清队列、抬刀解锁后重试本轮，不会 $X 接着发剩余 G38.2。"
            "停止会急停并清队列。抬刀按慢探表面+安全高度，不会按未刷新的 Z0 冲到上限。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        root.addWidget(hint)

        box = QGroupBox("参数")
        box_l = QVBoxLayout(box)
        apply_compact_layout(box_l, spacing=4)

        row_cb = QHBoxLayout()
        row_cb.setContentsMargins(0, 0, 0, 0)
        row_cb.setSpacing(8)
        self._cb_l1 = QCheckBox("层1 Z重复性")
        self._cb_l1.setChecked(True)
        self._cb_l1.setToolTip("同一点反复 Z 快探+慢探，只记慢探极差")
        self._cb_l2 = QCheckBox("层2 整机分中")
        self._cb_l2.setChecked(True)
        self._cb_l2.setToolTip("固定位置五面分中，中位数 Z 写 G54")
        self._cb_l3 = QCheckBox("层3 换刀复探")
        self._cb_l3.setChecked(True)
        self._cb_l3.setToolTip("换刀→G53离刀库→G54 X0 Y0→还刀 T0→再下探针探 Z")
        row_cb.addWidget(self._cb_l1)
        row_cb.addWidget(self._cb_l2)
        row_cb.addWidget(self._cb_l3)
        row_cb.addStretch(1)
        box_l.addLayout(row_cb)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(6)
        row1.addWidget(QLabel("长度Y"))
        self._len_spin = self._mm_spin(50.0, 1.0, 300.0)
        self._len_spin.setToolTip("工件长度，分中走 Y 向")
        row1.addWidget(self._len_spin)
        row1.addWidget(QLabel("宽度X"))
        self._wid_spin = self._mm_spin(50.0, 1.0, 300.0)
        self._wid_spin.setToolTip("工件宽度，分中走 X 向")
        row1.addWidget(self._wid_spin)
        row1.addWidget(QLabel("层1次数"))
        self._l1_times = QSpinBox()
        self._l1_times.setRange(1, 2000)
        self._l1_times.setValue(50)
        tune_spin_box(self._l1_times, chars=5)
        row1.addWidget(self._l1_times)
        row1.addWidget(QLabel("极差标准"))
        self._l1_limit = self._mm_spin(0.005, 0.001, 1.0, decimals=3, step=0.001)
        row1.addWidget(self._l1_limit)
        row1.addStretch(1)
        box_l.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(6)
        row2.addWidget(QLabel("层2次数"))
        self._l2_times = QSpinBox()
        self._l2_times.setRange(1, 50)
        self._l2_times.setValue(10)
        tune_spin_box(self._l2_times, chars=4)
        row2.addWidget(self._l2_times)
        row2.addWidget(QLabel("层3轮次"))
        self._l3_times = QSpinBox()
        self._l3_times.setRange(1, 500)
        self._l3_times.setValue(50)
        tune_spin_box(self._l3_times, chars=5)
        row2.addWidget(self._l3_times)
        row2.addWidget(QLabel("ΔZ阈值"))
        self._l3_limit = self._mm_spin(0.02, 0.001, 1.0, decimals=3, step=0.005)
        self._l3_limit.setToolTip("|复探Z−设零Z| 小于该值判 OK")
        row2.addWidget(self._l3_limit)
        row2.addWidget(QLabel("换刀号"))
        self._tools_edit = QLineEdit("1,0")
        self._tools_edit.setToolTip("循环刀号，如 1,0 表示 T1→T0→T1…")
        tune_form_control(self._tools_edit, chars=8, max_chars=20)
        row2.addWidget(self._tools_edit)
        row2.addStretch(1)
        box_l.addLayout(row2)
        root.addWidget(box)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(6)
        self._start_btn = QPushButton("开始")
        tune_push_button(self._start_btn)
        self._start_btn.clicked.connect(self.start)
        self._stop_btn = QPushButton("停止")
        tune_push_button(self._stop_btn)
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self.stop)
        self._export_btn = QPushButton("导出Excel")
        tune_push_button(self._export_btn)
        self._export_btn.clicked.connect(self._export_excel)
        clear_btn = QPushButton("清空日志")
        tune_push_button(clear_btn)
        clear_btn.clicked.connect(self._clear)
        btn_row.addWidget(self._start_btn)
        btn_row.addWidget(self._stop_btn)
        btn_row.addWidget(self._export_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch(1)
        root.addLayout(btn_row)

        self._stats_label = QLabel("尚未开始")
        self._stats_label.setWordWrap(True)
        root.addWidget(self._stats_label)

        self._progress = QProgressBar()
        self._progress.setRange(0, 1)
        self._progress.setValue(0)
        self._progress.setFixedHeight(CTRL_HEIGHT)
        self._progress.setTextVisible(True)
        root.addWidget(self._progress)

        table = QTableWidget(0, len(_TABLE_HEADERS))
        table.setHorizontalHeaderLabels(_TABLE_HEADERS)
        table.setMinimumHeight(140)
        table.verticalHeader().setVisible(False)
        self._table = table
        root.addWidget(table, 1)

        _wrap, self.result_text = make_scroll_text(
            tab, height_lines=10, mono_size=9, pin_scroll_top=True
        )
        root.addWidget(_wrap, 1)
        self._load_settings()
        self._setup_executor()

    @staticmethod
    def _mm_spin(
        default: float,
        lo: float,
        hi: float,
        *,
        decimals: int = 1,
        step: float = 1.0,
    ) -> QDoubleSpinBox:
        """毫米参数旋钮。"""
        spin = QDoubleSpinBox()
        spin.setDecimals(decimals)
        spin.setRange(lo, hi)
        spin.setSingleStep(step)
        spin.setValue(default)
        spin.setFixedHeight(CTRL_HEIGHT)
        spin.setFixedWidth(80)
        return spin

    def _setup_executor(self) -> None:
        """装配本页执行器与三个控制器（只做一次）。"""
        if self._executor is not None:
            return
        parent_w = self._root_tab or self.parent
        self._client = SerialCommandClient(
            self.send_command_async,
            on_exchange=lambda cmd: self._append(f"发送: {cmd}"),
        )
        self._executor = CommandExecutor(self._client)
        # 探空 Alarm 5 后不能 $X 接着发队列里的 G38.2，由分中控制器自己抬刀重试
        self._executor.auto_unlock_enabled = False
        self._z_ctrl = ZCenteringRepeatController(self._executor)
        self._center_ctrl = CenteringController(self._executor)
        self._reprobe_ctrl = ZWorkZeroReprobeController(self._executor)
        for ctrl in (self._z_ctrl, self._center_ctrl, self._reprobe_ctrl):
            ctrl.setParent(parent_w)
            ctrl.progress.connect(self._append)
        self._z_ctrl.finished.connect(self._on_layer1_finished)
        self._center_ctrl.finished.connect(self._on_centering_finished)
        self._reprobe_ctrl.row_ready.connect(self._on_layer3_row)
        self._reprobe_ctrl.finished.connect(self._on_layer3_finished)
        self._wire_dispatch()

    def _wire_dispatch(self) -> None:
        """把 [PROBE:] 分给本页三个控制器（各看 running）。"""
        self._dispatch.clear()
        if self._z_ctrl is not None:
            self._dispatch.register_probe_xyz(self._z_ctrl.on_probe)
        if self._center_ctrl is not None:
            self._dispatch.register_probe_xyz(self._center_ctrl.on_probe)
        if self._reprobe_ctrl is not None:
            self._dispatch.register_probe_xyz(self._reprobe_ctrl.on_probe)

    def _append(self, text: str) -> None:
        """追加本页日志。"""
        line = str(text).rstrip("\n")
        if self.result_text is not None:
            self.result_text.appendPlainText(line)

    def _clear(self) -> None:
        """清空日志与表格。"""
        if self.result_text is not None:
            self.result_text.clear()
        if self._table is not None:
            self._table.setRowCount(0)
        if self._stats_label is not None:
            self._stats_label.setText("尚未开始")
        if self._progress is not None:
            self._progress.setValue(0)

    def _set_running_ui(self, running: bool) -> None:
        """切换开始/停止与参数可编辑。"""
        if self._start_btn is not None:
            self._start_btn.setEnabled(not running)
        if self._stop_btn is not None:
            self._stop_btn.setEnabled(running)
        for w in (
            self._cb_l1,
            self._cb_l2,
            self._cb_l3,
            self._len_spin,
            self._wid_spin,
            self._l1_times,
            self._l1_limit,
            self._l2_times,
            self._l3_times,
            self._l3_limit,
            self._tools_edit,
        ):
            if w is not None:
                w.setEnabled(not running)

    def _load_settings(self) -> None:
        """恢复上次参数。"""
        s = self._settings
        if self._len_spin is not None:
            self._len_spin.setValue(float(s.value("len", 50.0)))
        if self._wid_spin is not None:
            self._wid_spin.setValue(float(s.value("wid", 50.0)))
        if self._l1_times is not None:
            self._l1_times.setValue(int(s.value("l1_times", 50)))
        if self._l1_limit is not None:
            self._l1_limit.setValue(float(s.value("l1_limit", 0.005)))
        if self._l2_times is not None:
            self._l2_times.setValue(int(s.value("l2_times", 10)))
        if self._l3_times is not None:
            self._l3_times.setValue(int(s.value("l3_times", 50)))
        if self._l3_limit is not None:
            self._l3_limit.setValue(float(s.value("l3_limit", 0.02)))
        if self._tools_edit is not None:
            self._tools_edit.setText(str(s.value("tools", "1,0")))
        if self._cb_l1 is not None:
            self._cb_l1.setChecked(s.value("cb1", True) in (True, "true", "1", 1))
        if self._cb_l2 is not None:
            self._cb_l2.setChecked(s.value("cb2", True) in (True, "true", "1", 1))
        if self._cb_l3 is not None:
            self._cb_l3.setChecked(s.value("cb3", True) in (True, "true", "1", 1))

    def _save_settings(self) -> None:
        """记住当前参数。"""
        s = self._settings
        if self._len_spin is not None:
            s.setValue("len", self._len_spin.value())
        if self._wid_spin is not None:
            s.setValue("wid", self._wid_spin.value())
        if self._l1_times is not None:
            s.setValue("l1_times", self._l1_times.value())
        if self._l1_limit is not None:
            s.setValue("l1_limit", self._l1_limit.value())
        if self._l2_times is not None:
            s.setValue("l2_times", self._l2_times.value())
        if self._l3_times is not None:
            s.setValue("l3_times", self._l3_times.value())
        if self._l3_limit is not None:
            s.setValue("l3_limit", self._l3_limit.value())
        if self._tools_edit is not None:
            s.setValue("tools", self._tools_edit.text())
        if self._cb_l1 is not None:
            s.setValue("cb1", self._cb_l1.isChecked())
        if self._cb_l2 is not None:
            s.setValue("cb2", self._cb_l2.isChecked())
        if self._cb_l3 is not None:
            s.setValue("cb3", self._cb_l3.isChecked())

    def start(self) -> None:
        """按勾选层顺序开跑。"""
        if self._suite_active:
            return
        if not callable(self.is_connected) or not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        self._setup_executor()
        self._enabled = {
            1: bool(self._cb_l1 is not None and self._cb_l1.isChecked()),
            2: bool(self._cb_l2 is not None and self._cb_l2.isChecked()),
            3: bool(self._cb_l3 is not None and self._cb_l3.isChecked()),
        }
        if not any(self._enabled.values()):
            QMessageBox.warning(self.parent, "提示", "请至少勾选一层")
            return
        tools = parse_tool_cycle(self._tools_edit.text() if self._tools_edit else "1,0")
        if self._enabled[3] and not tools:
            QMessageBox.warning(self.parent, "提示", "层3 请填写换刀号，例如 1,0")
            return
        if (
            QMessageBox.question(
                self.parent,
                "开始分中Z压测",
                "探针将下移并运动。请确认探针已在工件正上方，长宽接近实物；"
                "层3会换刀。确定开始？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        self._save_settings()
        self._user_stop = False
        self._suite_active = True
        self._current_layer = None
        self._z_set = None
        self._need_setzero = False
        self._layer1 = {}
        self._layer2 = {}
        self._layer3 = {}
        if self._table is not None:
            self._table.setRowCount(0)
        self._set_running_ui(True)
        self._set_stats("压测进行中…")
        total = 0
        if self._enabled[1]:
            total += int(self._l1_times.value() if self._l1_times else 50)
        if self._enabled[2]:
            total += int(self._l2_times.value() if self._l2_times else 10)
        if self._enabled[3]:
            total += int(self._l3_times.value() if self._l3_times else 50)
        if self._progress is not None:
            self._progress.setRange(0, max(1, total))
            self._progress.setValue(0)
        self._append("=" * 48)
        self._append(f"开始分中Z压测 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        self._start_poll()
        self._wait_mpos_then(self._advance)

    def stop(self) -> None:
        """用户停止：急停并收尾。"""
        if not self._suite_active and not self.running:
            return
        self._user_stop = True
        self._append("用户停止")
        self._halt_controllers()
        self._finish_suite("STOPPED")

    def halt_for_serial_disconnect(self) -> None:
        """串口断开时停套件。"""
        if not self._suite_active and not self.running:
            return
        self._user_stop = True
        self._append("连接断开，停止分中Z压测")
        self._halt_controllers()
        self._finish_suite("STOPPED")

    def shutdown(self) -> None:
        """关窗：停轮询与控制器。"""
        self._shutdown = True
        self._user_stop = True
        self._halt_controllers()
        self._stop_poll()
        self._suite_active = False

    def _halt_controllers(self) -> None:
        """急停并 stop 仍在跑的控制器。"""
        for ctrl in (self._z_ctrl, self._center_ctrl, self._reprobe_ctrl):
            if ctrl is not None and getattr(ctrl, "running", False) and hasattr(ctrl, "stop"):
                try:
                    ctrl.stop()
                except Exception:
                    ctrl.running = False
        if self._executor is not None:
            try:
                self._executor.client.send_text("0x85")
            except Exception:
                pass
            self._executor.clear()

    def _wait_idle_then(self, callback, timeout_s: float = 30.0) -> None:
        """等本页运动队列空闲再进下一层，避免层1抬刀未完就开层2。"""
        self._layer_idle_cb = callback
        self._layer_idle_deadline = time.monotonic() + float(timeout_s)
        QTimer.singleShot(80, self._poll_layer_idle)

    def _poll_layer_idle(self) -> None:
        """层间空闲轮询。"""
        if self._user_stop or not self._suite_active:
            return
        from core.controllers import executor_has_pending, machstate_is_alarm

        if machstate_is_alarm():
            self._append("层间检测到报警，停止压测")
            self._finish_suite("NG")
            return
        if executor_has_pending(self._executor):
            if time.monotonic() > getattr(self, "_layer_idle_deadline", 0.0):
                self._append("层间等待超时，继续下一层")
            else:
                QTimer.singleShot(80, self._poll_layer_idle)
                return
        cb = getattr(self, "_layer_idle_cb", None)
        self._layer_idle_cb = None
        if cb:
            cb()

    def _wait_mpos_then(self, callback, timeout_s: float = 2.0) -> None:
        """等 ? 刷到机械坐标再开第一层，避免把默认 Z0 当成起点。"""
        from common.state import machstate

        self._mpos_cb = callback
        self._mpos_deadline = time.monotonic() + float(timeout_s)
        self._mpos_snapshot = (
            float(getattr(machstate, "mpos_x", 0.0) or 0.0),
            float(getattr(machstate, "mpos_y", 0.0) or 0.0),
            float(getattr(machstate, "mpos_z", 0.0) or 0.0),
        )
        QTimer.singleShot(150, self._poll_mpos_ready)

    def _poll_mpos_ready(self) -> None:
        """状态刷新或超时后进入下一层。"""
        if self._user_stop or not self._suite_active:
            return
        from common.state import machstate
        from core.controllers import mpos_z_is_usable

        xyz = (
            float(getattr(machstate, "mpos_x", 0.0) or 0.0),
            float(getattr(machstate, "mpos_y", 0.0) or 0.0),
            float(getattr(machstate, "mpos_z", 0.0) or 0.0),
        )
        ready = mpos_z_is_usable(xyz[2]) or xyz != getattr(
            self, "_mpos_snapshot", (0.0, 0.0, 0.0)
        )
        if not ready and time.monotonic() < getattr(self, "_mpos_deadline", 0.0):
            QTimer.singleShot(80, self._poll_mpos_ready)
            return
        if not mpos_z_is_usable(xyz[2]):
            self._append("机械Z尚未刷新，抬刀将按慢探表面计算")
        cb = getattr(self, "_mpos_cb", None)
        self._mpos_cb = None
        if cb:
            cb()

    def _advance(self) -> None:
        """进入下一勾选层。"""
        if self._user_stop or not self._suite_active:
            return
        nxt = next_enabled_layer(self._enabled, self._current_layer)
        if nxt is None:
            self._finish_suite()
            return
        self._current_layer = nxt
        if nxt == 1:
            self._start_layer1()
        elif nxt == 2:
            self._start_layer2()
        else:
            self._start_layer3()

    def _start_layer1(self) -> None:
        """启动 Z 重复性。"""
        times = int(self._l1_times.value() if self._l1_times else 50)
        limit = float(self._l1_limit.value() if self._l1_limit else 0.005)
        self._append(f"—— 层1 Z重复性 ×{times} ——")
        self._set_stats(f"层1 进行中 0/{times}")
        assert self._z_ctrl is not None
        self._z_ctrl.start(times, limit)

    def _start_layer2(self) -> None:
        """启动固定位置整机分中（中位数 Z 写 G54）。"""
        width = float(self._wid_spin.value() if self._wid_spin else 50.0)
        height = float(self._len_spin.value() if self._len_spin else 50.0)
        times = int(self._l2_times.value() if self._l2_times else 10)
        self._append(f"—— 层2 固定分中 ×{times}（中位数Z写G54）——")
        self._set_stats(f"层2 进行中 0/{times}")
        assert self._center_ctrl is not None
        self._center_ctrl.start(width, height, times, "fixed", use_median_z=True)

    def _start_layer3(self) -> None:
        """有设零 Z 则直接闭环；否则先做一轮分中设零。"""
        if self._z_set is None:
            width = float(self._wid_spin.value() if self._wid_spin else 50.0)
            height = float(self._len_spin.value() if self._len_spin else 50.0)
            self._need_setzero = True
            self._append("—— 层3 前置：先固定分中 1 次设 G54 ——")
            self._set_stats("层3 前置设零中")
            assert self._center_ctrl is not None
            self._center_ctrl.start(width, height, 1, "fixed", use_median_z=True)
            return
        self._run_reprobe()

    def _run_reprobe(self) -> None:
        """启动换刀复探循环。"""
        tools = parse_tool_cycle(self._tools_edit.text() if self._tools_edit else "1,0")
        cycles = int(self._l3_times.value() if self._l3_times else 50)
        limit = float(self._l3_limit.value() if self._l3_limit else 0.02)
        z_set = float(self._z_set if self._z_set is not None else 0.0)
        self._append(f"—— 层3 换刀复探 ×{cycles}，设零Z={z_set:.4f} ——")
        self._set_stats(f"层3 进行中 0/{cycles}")
        assert self._reprobe_ctrl is not None
        self._reprobe_ctrl.start(
            cycles=cycles,
            tools=tools,
            z_set=z_set,
            delta_limit=limit,
        )

    def _on_layer1_finished(self, result: dict) -> None:
        """层1结束：记结果并进下一层。"""
        if self._user_stop or not self._suite_active:
            return
        if self._current_layer != 1:
            return
        self._layer1 = dict(result or {})
        if self._layer1.get("result") == "STOPPED" or self._layer1.get("stopped"):
            self._finish_suite("STOPPED")
            return
        for line in format_z_centering_report_lines(self._layer1, include_samples=False):
            self._append(line)
        done = int(self._layer1.get("count") or 0)
        self._bump_progress(done)
        self._wait_idle_then(self._advance)

    def _on_centering_finished(self, result: dict) -> None:
        """层2或层3前置设零结束。"""
        if self._user_stop or not self._suite_active:
            return
        payload = dict(result or {})
        if payload.get("result") == "STOPPED" or payload.get("stopped"):
            self._finish_suite("STOPPED")
            return
        center = payload.get("center")
        if center:
            self._z_set = float(center[2])
            self._append(
                f"设零表面 Z={self._z_set:.4f}  {payload.get('work_coord_cmd') or ''}"
            )
        if self._need_setzero:
            self._need_setzero = False
            if self._z_set is None:
                self._append("前置设零失败：没有探测中心")
                self._finish_suite("NG")
                return
            self._run_reprobe()
            return
        if self._current_layer != 2:
            return
        self._layer2 = payload
        self._bump_progress(int(self._l2_times.value() if self._l2_times else 10))
        self._wait_idle_then(self._advance)

    def _on_layer3_row(self, row: dict) -> None:
        """层3每一轮写入表格。"""
        self._add_table_row(row)
        total = int(self._l3_times.value() if self._l3_times else 50)
        cur = int(row.get("round") or 0)
        self._set_stats(f"层3 进行中 {cur}/{total}  本轮ΔZ={row.get('delta_z')}")
        if self._progress is not None:
            self._progress.setValue(min(self._progress.maximum(), self._progress.value() + 1))

    def _on_layer3_finished(self, result: dict) -> None:
        """层3结束。"""
        if self._user_stop or not self._suite_active:
            return
        if self._current_layer != 3 and not self._need_setzero:
            # 层3 才应到这里；前置设零走 centering
            if self._current_layer != 3:
                return
        self._layer3 = dict(result or {})
        if self._layer3.get("result") == "STOPPED":
            self._finish_suite("STOPPED")
            return
        self._append(
            f"层3 判定 {self._layer3.get('result')}  "
            f"NG={self._layer3.get('ng_count')}  "
            f"最大|ΔZ|={self._layer3.get('max_abs_delta')}"
        )
        self._advance()

    def _finish_suite(self, forced: str | None = None) -> None:
        """汇总三层并恢复按钮。"""
        if not self._suite_active and forced is None:
            return
        self._suite_active = False
        self._stop_poll()
        result = forced or overall_suite_result(
            self._layer1.get("result") if self._layer1 else None,
            self._layer2.get("result") if self._layer2 else None,
            self._layer3.get("result") if self._layer3 else None,
        )
        self._set_running_ui(False)
        self._set_stats(f"压测结束：{result}")
        self._append(f"分中Z压测总判定：{result}")
        self._last_suite = {
            "result": result,
            "layer1": self._layer1,
            "layer2": self._layer2,
            "layer3": self._layer3,
            "detail": f"层1={self._layer1.get('result') or '未跑'} "
            f"层2={self._layer2.get('result') or '未跑'} "
            f"层3={self._layer3.get('result') or '未跑'}",
        }

    def _suite_payload(self) -> dict:
        """当前可导出的套件结果。"""
        return getattr(
            self,
            "_last_suite",
            {
                "result": overall_suite_result(
                    self._layer1.get("result") if self._layer1 else None,
                    self._layer2.get("result") if self._layer2 else None,
                    self._layer3.get("result") if self._layer3 else None,
                ),
                "layer1": self._layer1,
                "layer2": self._layer2,
                "layer3": self._layer3
                or (
                    {"rows": list(self._reprobe_ctrl.rows)}
                    if self._reprobe_ctrl is not None
                    else {}
                ),
            },
        )

    def _export_excel(self) -> None:
        """导出三层结果到 Excel（不入库）。"""
        payload = self._suite_payload()
        has = bool(payload.get("layer1") or payload.get("layer2") or payload.get("layer3"))
        if not has:
            QMessageBox.information(self.parent, "提示", "还没有可导出的压测数据")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_dir = Path("log")
        default_dir.mkdir(parents=True, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(
            self.parent,
            "导出分中Z压测",
            str(default_dir / f"z_centering_stress_{stamp}.xlsx"),
            "Excel (*.xlsx)",
        )
        if not path:
            return
        try:
            written = write_z_centering_stress_excel(path, payload)
        except Exception as exc:
            QMessageBox.warning(self.parent, "导出失败", str(exc))
            self._append(f"Excel 导出失败: {exc}")
            return
        self._append(f"已导出: {written}")

    def _add_table_row(self, row: dict) -> None:
        """追加一层3数据行。"""
        table = self._table
        if table is None:
            return
        r = table.rowCount()
        table.insertRow(r)
        tool_len = row.get("tool_length")
        values = (
            str(row.get("layer") or 3),
            str(row.get("round") or ""),
            f"T{row.get('tool')}" if row.get("tool") is not None else "",
            "" if tool_len is None else f"{float(tool_len):.4f}",
            f"{float(row.get('z_set') or 0):.4f}",
            f"{float(row.get('z_reprobe') or 0):.4f}",
            f"{float(row.get('delta_z') or 0):+.4f}",
            "" if row.get("wpos_z") is None else f"{float(row['wpos_z']):.4f}",
            str(row.get("verdict") or ""),
            str(row.get("note") or ""),
        )
        for c, text in enumerate(values):
            table.setItem(r, c, QTableWidgetItem(text))
        table.scrollToBottom()

    def _set_stats(self, text: str) -> None:
        """刷新状态行。"""
        if self._stats_label is not None:
            self._stats_label.setText(text)

    def _bump_progress(self, delta: int) -> None:
        """进度条前进一步。"""
        if self._progress is None:
            return
        self._progress.setValue(min(self._progress.maximum(), self._progress.value() + max(0, delta)))

    def _start_poll(self) -> None:
        """约 100ms 发 ?，并占用 RX 兴趣。"""
        parent = self._root_tab or self.parent
        if self._poll_timer is None:
            timer = QTimer(parent)
            timer.setInterval(self._POLL_MS)
            timer.timeout.connect(self._poll_status)
            self._poll_timer = timer
        if self._client is not None:
            self._client.ui_context = None
        if not self._poll_rx_held:
            acquire = getattr(self.parent, "acquire_rx_interest", None)
            if callable(acquire):
                acquire()
                self._poll_rx_held = True
        self._poll_timer.start()
        self._poll_status()

    def _stop_poll(self) -> None:
        """停轮询并释放 RX 兴趣。"""
        if self._poll_timer is not None:
            self._poll_timer.stop()
        if self._client is not None:
            self._client.ui_context = None
        if self._poll_rx_held:
            release = getattr(self.parent, "release_rx_interest", None)
            if callable(release):
                release()
            self._poll_rx_held = False

    def _poll_status(self) -> None:
        """套件运行中发 ?。"""
        if self._shutdown or not self._suite_active:
            self._stop_poll()
            return
        self.send_command_async(
            "?",
            log_level="INFO",
            quick_debug_ui=False,
            clear_result=False,
        )

    def needs_serial_rx(self, rx: bytes) -> bool:
        """套件运行时需要 PROBE / $201。"""
        if self._shutdown or not rx:
            return False
        if not self.running:
            return False
        return True

    def handle_serial_rx(self, rx: bytes) -> None:
        """转发探针块，并解析 $201。"""
        if self._shutdown or not rx:
            return
        if b"[PROBE:" in rx:
            self._dispatch.handle_rx(rx)
        text = rx.decode("utf-8", errors="ignore")
        vals = parse_dollar_settings_numeric(text)
        if vals and self._reprobe_ctrl is not None:
            self._reprobe_ctrl.on_dollar_params(vals)
