"""点检测试 / 专项测试回归：勾选套件项后串行执行，并汇总导出报告。

挂载：顶层「点检测试」放外设（含 RFID 读写）；「专项测试 → 回归」放原理回归。模块分三层：

- ``utils/suite_registry.py``：测试项 / 预设 / 超时与预估（纯数据注册表）
- ``ui/modules/suite_runners.py``：单项后台 Runner（MS 位循环、步骤序列、
  主轴转速、原理回归），线程骨架统一在 ``_SuiteRunnerBase``
- 本文件：套件页 UI、勾选与逐项参数、队列调度、统计与导出

执行路径：
1. 勾选项按 ``default_run_order`` 入队，可多轮、失败即停、跳过当前、重跑失败。
2. ``_init_controllers`` 按表接线：RFID/分中走 ``core/controllers.py``（依赖 RX 分发），
   外设循环见 ``_MS_CYCLE_SPECS`` / ``_AUX_DEVICE_STEPS``，进给倍率、反复换刀、
   第四轴往返和原理回归走对应 Runner。
3. 运行中约 100ms 发 ``?`` 刷新 ``machstate``；``$PL`` / ``$T`` 等长回包项暂停轮询。
4. 实时日志 ``log/auto_test_suite_*.txt``；汇总可导出 TXT / CSV / Word。

回零 / 限位 / 精度仍在回零页或生产测试页，不在本套件内。
串口断开时 ``halt_for_serial_disconnect`` 会停队并恢复按钮。
"""
from __future__ import annotations

import csv
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, QTimer, Qt, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from common.executor import CommandExecutor
from common.port import SerialCommandClient
from core.dispatch import ProductionTestDispatch
from utils.suite_registry import (
    CATEGORY_EXPAND_DEFAULT,
    CATEGORY_ORDER,
    MAGAZINE_SUBGROUPS,
    OUTSIDE_GROUP_ITEMS,
    PRESETS,
    REGRESSION_ORDER,
    SUITE_BY_NAME,
    SUITE_ITEMS,
    VERSION_CHECK_NAME,
    default_run_order,
    estimate_total_sec,
    format_duration_cn,
    item_check_specs,
    item_choice_specs,
    item_detail,
    item_est_sec,
    item_param_specs,
    item_timeout_sec,
    HEADER_ITEMS,
    normalize_check_values,
    validate_presets,
)

_OUTSIDE_GROUP_NAMES = frozenset(OUTSIDE_GROUP_ITEMS)
from ui.qt_style import (
    PAD_PAGE,
    current_palette,
    apply_compact_layout,
    make_scroll_text,
    scroll_text_to_end,
    set_button_intent,
    tune_push_button,
    tune_spin_box,
)
from ui.qt_widget_shims import QCheckBox, QLabel, QPushButton, QProgressBar

_SETTINGS_ORG = "CNC4TestTool"
_SETTINGS_APP = "AutoTestRunner"
# 无历史勾选时不再自动套「新版本点检」。升级后若保存的正好是那一套整页勾选，只清一次。
_BLANK_SELECTION_REV = "1"
# 外设轮数从 3/2 改为 1 后，只迁移仍停在旧默认值的保存项，用户改过的轮数保留。
_PERIPHERAL_ROUND_REV = "1"
_OLD_PERIPHERAL_ROUNDS: dict[str, tuple[str, int]] = {
    "主轴刀柄自动测试": ("cycles", 3),
    "探针自动测试": ("cycles", 3),
    "刀库门自动测试": ("cycles", 3),
    "辅助设备自动测试": ("cycles", 2),
}
_QUIET_EXCHANGE_CMDS = frozenset({"?", "$X", "$x"})
# 点检列表行高。比全局 24px 再矮一档，让外设项在左栏里排得更密。
_SUITE_ROW_H = 22
# 旧套件项名 → 合并后的 RFID 读写项（写后读回校验）
_SUITE_ITEM_ALIASES: dict[str, str] = {
    "RFID读取测试": "RFID读写测试",
    "RFID写入读回校验": "RFID读写测试",
}
# 这些项用同步 send 读长回包，套件 100ms ? 轮询会抢 gRPC/串口应答
_PAUSE_STATUS_POLL_ITEMS = frozenset(
    {
        "子模块通信丢包率",
        "对刀原理回归",
        "获取sn和小屏固件版本",
    }
)

# MS 位循环外设项：位号与正反指令对齐外设测试页；(项名, 日志标签, Runner 参数)
# 虎钳 allow_missing_bit：VCS 停在 2/3/6 或缺位时按间隔开环发令，不能空等 0/1。
_MS_CYCLE_SPECS: tuple[tuple[str, str, dict], ...] = (
    (
        "主轴刀柄自动测试",
        "主轴刀柄",
        # CM: 0松=M234，1紧=M233。cmd_set_1 必须是把该位置成 1 的指令。
        dict(
            bit_index=28,
            cmd_set_1="M233",
            cmd_set_0="M234",
            label_1="紧刀",
            label_0="松刀",
            settle_values=(0, 1),
        ),
    ),
    (
        "探针自动测试",
        "探针",
        dict(bit_index=29, cmd_set_1="M122", cmd_set_0="M121", label_1="下移", label_0="上移"),
    ),
    (
        "刀库门自动测试",
        "刀库门",
        dict(
            bit_index=27,
            cmd_set_1="M117",
            cmd_set_0="M118",
            label_1="开门",
            label_0="关门",
            timeout_sec=45.0,
        ),
    ),
    (
        "虎钳自动测试",
        "虎钳",
        dict(
            bit_index=37,
            cmd_set_1="M242",
            cmd_set_0="M241",
            label_1="夹紧",
            label_0="松开",
            interval_ms=3000,
            timeout_sec=30.0,
            settle_values=(0, 1, 6),
            allow_missing_bit=True,
        ),
    ),
)

# 辅助设备步骤序列：风扇 / 吸盘 / 灯光逐个开关（不含喷淋、吹渣、主轴喷气）
_AUX_DEVICE_STEPS: tuple[tuple[str, str], ...] = (
    ("空气净化风扇开", "M102"),
    ("空气净化风扇关", "M103"),
    ("真空吸盘开", "M125"),
    ("真空吸盘关", "M126"),
    ("照明灯开", "M138"),
    ("照明灯关", "M139"),
    ("状态灯红色", "M244"),
    ("状态灯蓝色", "M245"),
    ("状态灯绿色", "M246"),
    ("主轴灯光开", "M247"),
    ("主轴灯光关", "M248"),
)


def _suite_result_is_pass(res: str | None) -> bool:
    """判断套件结果串是否算通过（含 OK/DONE/PASS）。"""
    if not res:
        return False
    u = str(res).upper()
    if u.startswith("SKIP") or u.startswith("FAIL") or "NG" in u or "TIMEOUT" in u or "STOPPED" in u:
        return False
    return "OK" in u or "DONE" in u or "PASS" in u


class _TestItem:
    """套件列表中的一项：勾选、参数控件与运行结果。"""

    def __init__(self, name: str, category: str, start_kw: dict | None = None):
        """按注册表项名、分类和启动参数初始化。"""
        self.name = name
        self.category = category
        self.start_kw = start_kw or {}
        self.enabled = True
        self.checkbox: QCheckBox | None = None
        self.badge: QLabel | None = None
        self.param_spins: dict = {}
        self.param_choices: dict = {}
        self.param_checks: dict[str, dict[int, QCheckBox]] = {}
        self.result: str | None = None
        self.results: list[str] = []
        self.row_widget: QWidget | None = None
        self.detail_button = None
        self.start_kw = self._clone_start_kw(self.start_kw)

    @staticmethod
    def _clone_start_kw(start_kw: dict) -> dict:
        """拷贝启动参数，列表另存一份，避免改勾选时写回注册表。"""
        cloned: dict = {}
        for key, value in start_kw.items():
            cloned[key] = list(value) if isinstance(value, (list, tuple)) else value
        return cloned


class _CollapsibleGroupBox(QWidget):
    """可折叠分类框：全选复选 + 展开按钮 + 内容区。"""

    category_toggled = Signal(str, bool)

    def __init__(
        self,
        title: str,
        expanded: bool = True,
        parent=None,
    ):
        """创建分类标题行与可折叠内容区。"""
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(4)
        self._cat_check = QCheckBox(self, text="全选")
        self._cat_check.setToolTip("勾选/取消本分类全部项目")
        self._cat_check.setFixedHeight(_SUITE_ROW_H)
        # 勾选框默认会把多余宽度吃掉，把标题顶到最右边
        self._cat_check.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._cat_check.toggled.connect(
            lambda checked: self.category_toggled.emit(title, checked)
        )
        head.addWidget(self._cat_check)
        self._btn = QPushButton(self, text=title)
        self._btn.setCheckable(True)
        self._btn.setChecked(expanded)
        self._btn.setFixedHeight(_SUITE_ROW_H)
        self._btn.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._btn.clicked.connect(self._toggle)
        self._apply_button_style(expanded)
        head.addWidget(self._btn, 0)
        head.addStretch(1)
        self._layout.addLayout(head)

        self._content = QWidget(self)
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(2, 0, 2, 0)
        self._content_layout.setSpacing(0)
        self._content.setVisible(expanded)
        self._content.setObjectName("suiteCatBody")
        _p = current_palette()
        self._content.setStyleSheet(
            "QWidget#suiteCatBody {"
            f"  border: 1px solid {_p.border};"
            "  border-radius: 3px;"
            f"  background: {_p.surface};"
            "}"
        )
        self._layout.addWidget(self._content)

    def content_layout(self) -> QVBoxLayout:
        """返回分类内容区布局，供挂测试项行。"""
        return self._content_layout

    def set_category_check_state(self, checked: bool) -> None:
        """外部同步分类全选框状态（不触发信号）。"""
        self._cat_check.blockSignals(True)
        self._cat_check.setChecked(checked)
        self._cat_check.blockSignals(False)

    def set_expanded(self, expanded: bool) -> None:
        """外部展开/收起（勾选后自动展开、筛选命中时展开）。"""
        self._btn.setChecked(bool(expanded))
        self._toggle(bool(expanded))

    def set_title(self, text: str) -> None:
        """更新分类展开按钮标题。"""
        self._btn.setText(text)

    def _apply_button_style(self, checked: bool) -> None:
        """标题按钮只包住文字，展开时换底色。"""
        _p = current_palette()
        bg = _p.hover_bg if checked else _p.control_bg
        self._btn.setStyleSheet(
            "QPushButton { text-align: left; padding: 0px 6px; "
            f"border: 1px solid {_p.border}; border-radius: 3px; "
            f"background: {bg}; font-weight: bold; }}"
        )

    def _toggle(self, checked: bool):
        """展开或收起分类内容区。"""
        self._content.setVisible(checked)
        self._apply_button_style(checked)


class AutoTestRunner(QObject):
    """点检测试页：勾选套件项后串行调度并汇总导出。"""

    _POLL_MS = 100
    # 兜底超时；实际按 suite_registry.item_timeout_sec(项名) 逐项设定
    _TEST_TIMEOUT_MS = 600000
    # 启动后若控制器既未置 running 也未回报结果，视为前置条件不满足
    _START_GRACE_MS = 2500
    # 后台线程请求刷新结果区日志（QueuedConnection → 主线程）
    _request_log_flush = Signal()

    def __init__(
        self,
        parent,
        notebook,
        send_command_async,
        is_connected,
        log,
        *,
        categories: tuple[str, ...] | None = None,
        settings_group: str = "",
    ):
        """保存主窗口回调并初始化套件队列与统计状态。

        ``categories`` 限定展示的分类；空则展示全部。``settings_group`` 分开保存勾选。
        """
        super().__init__()
        self._categories = tuple(categories) if categories else None
        self._request_log_flush.connect(
            self._flush_pending_log_ui, Qt.ConnectionType.QueuedConnection
        )
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.result_text: QPlainTextEdit | None = None
        self._client: SerialCommandClient | None = None
        self._executor: CommandExecutor | None = None
        self._poll_timer: QTimer | None = None
        self._controllers: dict = {}
        self._dispatch = ProductionTestDispatch()
        self._shutdown = False
        self._running_index = -1
        self._test_items: list[_TestItem] = []
        self._root_tab: QWidget | None = None
        self._count_label: QLabel | None = None
        self._timeout_timer: QTimer | None = None
        self._round_history: list[dict] = []
        self._fail_fast = True
        self._suite_started_at: float | None = None
        self._suite_elapsed_sec = 0.0
        self._last_summary_lines: list[str] = []
        self._settings = QSettings(_SETTINGS_ORG, _SETTINGS_APP)
        if settings_group:
            self._settings.beginGroup(settings_group)
        # 运行代号：每次开始 +1；迟到的 finished / 定时器按代号丢弃，避免串轮污染统计
        self._run_gen = 0
        self._suite_active = False
        self._queued_tests: list[tuple[int, _TestItem]] = []
        self._current_ctrl = None
        self._current_test_name = ""
        self._test_start_time = 0.0
        self._current_round_no = 1
        self._suite_rounds = 1
        self._skip_requested = False
        self._filter_edit = None
        self._est_label: QLabel | None = None
        self._suite_log_lock = threading.Lock()
        self._suite_log_path: str | None = None
        self._suite_log_file = None
        self._pending_log_lines: list[str] = []
        self._pending_log_flush_armed = False

    def _send_sync(self, cmd: str | bytes):
        """同步发令（外设 MS 位轮询 / 回零 / 排渣步骤用）。"""
        send = getattr(self.parent, "send_command", None)
        if callable(send):
            return send(cmd, quick_debug_ui=False, log_level="DEBUG")
        self.send_command_async(cmd, log_level="INFO", quick_debug_ui=False, clear_result=False)
        time.sleep(0.15)
        return None

    def _on_client_exchange(self, cmd: str) -> None:
        """过滤状态查询/解锁刷屏，仅记录有意义的发送。"""
        text = str(cmd or "").strip()
        if not text or text in _QUIET_EXCHANGE_CMDS:
            return
        if text.startswith("?") or text.upper() == "$X":
            return
        self._append_log(f"发送: {text}")

    def is_suite_running(self) -> bool:
        """场景套件是否正在执行（以运行标志为准，不看按钮状态）。"""
        return bool(self._suite_active)

    def create_tab(self, notebook=None, *, tab_title: str = "自动化测试", page: QWidget | None = None):
        """创建自动化测试（场景套件）页；page 为占位页时填入而不 addTab。"""
        if page is not None:
            tab = page
            self._root_tab = tab
        else:
            target = notebook if notebook is not None else self.notebook
            tab = QWidget(target)
            self._root_tab = tab
            target.addTab(tab, tab_title)
        if tab.layout() is not None:
            return
        root = QVBoxLayout(tab)
        apply_compact_layout(
            root, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=4
        )

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.select_all_btn = QPushButton(tab, text="全选", command=self._select_all, compact=True)
        self.deselect_all_btn = QPushButton(tab, text="全不选", command=self._deselect_all, compact=True)
        tune_push_button(self.select_all_btn, role="compact")
        tune_push_button(self.deselect_all_btn, role="compact")
        set_button_intent(self.select_all_btn, "quiet", segment="left")
        set_button_intent(self.deselect_all_btn, "quiet", segment="right")
        select_pair = QWidget(tab)
        select_lay = QHBoxLayout(select_pair)
        select_lay.setContentsMargins(0, 0, 0, 0)
        select_lay.setSpacing(0)
        select_lay.addWidget(self.select_all_btn)
        select_lay.addWidget(self.deselect_all_btn)
        self._count_label = QLabel(tab, text="已选 0/0 项")
        self._count_label.setObjectName("hintMuted")
        self._count_label.setWordWrap(False)
        self._count_label.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self._fit_label_line(self._count_label)
        self._preset_combo = QComboBox(tab)
        self._preset_combo.addItem("（场景预设）", "")
        visible_names = None
        if self._categories:
            visible_names = {
                spec.name for spec in SUITE_ITEMS if spec.category in self._categories
            }
        for name, names in PRESETS.items():
            shown = [n for n in names if visible_names is None or n in visible_names]
            if not shown:
                continue
            est = format_duration_cn(estimate_total_sec(shown))
            self._preset_combo.addItem(f"{name}（{len(shown)}项/约{est}）", name)
            self._preset_combo.setItemData(
                self._preset_combo.count() - 1,
                "、".join(shown),
                Qt.ItemDataRole.ToolTipRole,
            )
        self._preset_combo.setMinimumWidth(180)
        self._preset_combo.setToolTip("选择后自动勾选对应项目")
        self._preset_combo.currentIndexChanged.connect(self._on_preset_combo_changed)
        self.rerun_failed_btn = QPushButton(
            tab, text="重跑失败项", command=self._select_failed_only, compact=True
        )
        tune_push_button(self.rerun_failed_btn, role="compact")
        self.rerun_failed_btn.setEnabled(False)
        self.rerun_failed_btn.setToolTip("仅勾选上次未通过的项目，便于复测")
        set_button_intent(self.rerun_failed_btn, "quiet")
        self._fail_fast_cb = QCheckBox(tab, text="失败即停", command=self._on_fail_fast_toggle)
        # 列表还没建，勾选信号会把已保存的项目写成空
        self._fail_fast_cb.blockSignals(True)
        self._fail_fast_cb.setChecked(True)
        self._fail_fast_cb.blockSignals(False)
        self._fail_fast_cb.setToolTip("任一项 FAIL/NG/TIMEOUT 后停止后续项")
        self._rounds_label = QLabel(tab, text="次数:")
        self._rounds_label.setWordWrap(False)
        self._rounds_spin = QSpinBox(tab)
        self._rounds_spin.setRange(1, 9999)
        self._rounds_spin.setValue(1)
        self._rounds_spin.setToolTip("整轮勾选项目重复执行次数")
        self._rounds_spin.valueChanged.connect(lambda _v: self._on_rounds_changed())
        tune_spin_box(self._rounds_spin, chars=4)
        self._filter_edit = QLineEdit(tab)
        self._filter_edit.setPlaceholderText("筛选名称/标签")
        self._filter_edit.setClearButtonEnabled(True)
        self._filter_edit.textChanged.connect(self._apply_item_filter)
        self._filter_edit.setMaximumWidth(160)
        self._est_label = QLabel(tab, text="预估: —")
        self._est_label.setObjectName("hintMuted")
        self._est_label.setWordWrap(False)
        self._est_label.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self._fit_label_line(self._est_label)
        self.start_btn = QPushButton(tab, text="开始测试", command=self._start_all, primary=True)
        self.start_btn.setToolTip("请先勾选至少一个测试项")
        self.skip_btn = QPushButton(
            tab, text="跳过当前", command=self._skip_current_test, compact=True
        )
        tune_push_button(self.skip_btn, role="compact", min_width=76)
        self.skip_btn.setEnabled(False)
        self.skip_btn.setToolTip("放弃当前项并继续后续队列（不中断整轮）")
        self.stop_btn = QPushButton(tab, text="停止", command=self._stop_all, compact=True)
        tune_push_button(self.stop_btn, role="compact", min_width=64)
        self.stop_btn.setEnabled(False)
        self.stop_btn.setToolTip("停止当前项，并结束后面还没跑的项目")
        top_row.addWidget(select_pair)
        top_row.addWidget(self._count_label)
        top_row.addWidget(self._preset_combo)
        top_row.addWidget(self._fail_fast_cb)
        top_row.addWidget(self._rounds_label)
        top_row.addWidget(self._rounds_spin)
        top_row.addWidget(self._filter_edit)
        top_row.addWidget(self._est_label)
        top_row.addStretch(1)
        top_row.addWidget(self.rerun_failed_btn)
        top_row.addWidget(self.start_btn)
        top_row.addWidget(self.skip_btn)
        top_row.addWidget(self.stop_btn)
        root.addLayout(top_row)

        self.progress_bar = QProgressBar(tab)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("待命")
        root.addWidget(self.progress_bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        scroll = QScrollArea(tab)
        scroll.setWidgetResizable(True)
        self._scroll_content = QWidget()
        self._scroll_content.setObjectName("suiteList")
        # 比全局 24px 控件再紧一档，只作用在这份列表上
        self._scroll_content.setStyleSheet(
            "#suiteList QCheckBox { min-height: 18px; spacing: 3px; }"
            "#suiteList QLineEdit, #suiteList QComboBox { min-height: 18px; padding: 0px 3px; }"
            "#suiteList QPushButton { min-height: 18px; padding: 0px 6px; }"
        )
        self._check_layout = QVBoxLayout(self._scroll_content)
        self._check_layout.setContentsMargins(2, 2, 2, 2)
        self._check_layout.setSpacing(2)
        self._check_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self._scroll_content)
        split.addWidget(scroll)

        log_wrap, self.result_text = make_scroll_text(tab, height_lines=18, read_only=True)
        self.result_text.setMaximumBlockCount(2000)
        split.addWidget(log_wrap)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([420, 580])
        root.addWidget(split, 1)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)
        self._run_status_label = QLabel(tab, text="未运行")
        self._run_status_label.setObjectName("hintMuted")
        self._run_status_label.setWordWrap(True)
        bottom_row.addWidget(self._run_status_label, 1)

        stats_wrap = QHBoxLayout()
        stats_wrap.setSpacing(6)
        self._stat_total_label = QLabel(tab, text="0")
        self._stat_pass_label = QLabel(tab, text="0")
        self._stat_fail_label = QLabel(tab, text="0")
        self._stat_rate_label = QLabel(tab, text="0%")
        self._stat_elapsed_label = QLabel(tab, text="0.0s")
        for lab, val in (
            ("已执行", self._stat_total_label),
            ("成功", self._stat_pass_label),
            ("失败", self._stat_fail_label),
            ("成功率", self._stat_rate_label),
            ("总耗时", self._stat_elapsed_label),
        ):
            stats_wrap.addWidget(QLabel(tab, text=f"{lab}:"))
            stats_wrap.addWidget(val)
        bottom_row.addLayout(stats_wrap)

        self._export_btn = QPushButton(
            tab, text="导出报告", command=self._export_report_menu, compact=True
        )
        self._export_btn.setToolTip("导出 TXT / CSV / Word 报告")
        self._clear_log_btn = QPushButton(
            tab, text="清空日志", command=self._clear_result_log, compact=True
        )
        self._clear_log_btn.setToolTip("只清空右侧日志，不影响已生成的汇总")
        for btn in (
            self._export_btn,
            self._clear_log_btn,
        ):
            tune_push_button(btn, role="compact")
            set_button_intent(btn, "quiet")
            bottom_row.addWidget(btn)
        root.addLayout(bottom_row)
        self._sync_run_buttons()

        self.parent.schedule_ui(0, self._finish_init)

    def _finish_init(self):
        """延迟完成执行器、测试列表与设置恢复。"""
        if self._shutdown or self._executor is not None:
            return
        self._setup_executor()
        self._build_test_list(self._scroll_content)
        self._restore_settings()
        self._validate_registry()

    def _setup_executor(self):
        """创建串口客户端、执行器并接线各控制器。"""
        self._client = SerialCommandClient(
            self.send_command_async,
            on_exchange=self._on_client_exchange,
        )
        self._executor = CommandExecutor(self._client)
        sync = getattr(self.parent, "_sync_auto_unlock_executors", None)
        if callable(sync):
            sync()
        self._init_controllers()

    def _validate_registry(self) -> None:
        """启动即校验注册表/预设一致性，避免带着坏预设上线。"""
        try:
            validate_presets()
        except Exception as e:
            self._append_log(f"[警告] 测试项注册表校验失败: {e}")

    def _init_controllers(self):
        """按注册表建测试项，并逐项接线控制器 / Runner。"""
        self._controllers = {}
        specs = SUITE_ITEMS
        if self._categories:
            specs = [spec for spec in SUITE_ITEMS if spec.category in self._categories]
        self._test_items = [
            _TestItem(spec.name, spec.category, dict(spec.start_kw))
            for spec in specs
        ]
        self._wire_dispatch_controllers()
        self._wire_dispatch_handlers()
        self._wire_peripheral_runners()
        self._wire_screen_sn_runner()
        self._wire_principle_runners()

    def _register(self, name: str, ctrl) -> None:
        """登记控制器：progress 带项名前缀；finished 一律 QueuedConnection 回主线程。"""
        if hasattr(ctrl, "progress"):
            ctrl.progress.connect(self._tag_log(name))
        if hasattr(ctrl, "finished"):
            ctrl.finished.connect(
                self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection
            )
        self._controllers[name] = ctrl

    def _tag_log(self, tag: str):
        """带 [标签] 前缀的日志回调（runner on_log 与控制器 progress 共用）。"""
        return lambda msg: self._append_log(f"[{tag}] {msg}")

    def _wire_dispatch_controllers(self) -> None:
        """RFID：core.controllers 状态机，依赖串口 RX 分发 toolData。"""
        from core.controllers import RFIDWriteReadTestController

        parent_w = self._root_tab or self.parent
        for name, cls in (
            ("RFID读写测试", RFIDWriteReadTestController),
        ):
            c = cls(self._executor)
            c.setParent(parent_w)
            self._register(name, c)

    def _wire_screen_sn_runner(self) -> None:
        """小屏 SN / 硬件版本：同步 REQUEST_SN_HWVERSION。"""
        from ui.modules.suite_runners import _ScreenSnHwRunner

        name = "获取sn和小屏固件版本"
        if not any(it.name == name for it in self._test_items):
            return
        parent_w = self._root_tab or self.parent
        self._register(
            name,
            _ScreenSnHwRunner(
                self._send_sync,
                parent=parent_w,
                on_log=self._tag_log("小屏SN"),
            ),
        )

    def _wire_peripheral_runners(self) -> None:
        """外设循环项：MS 位循环 / 步骤序列 / 专项 Runner（对齐外设测试页）。"""
        from ui.modules.suite_runners import (
            _FeedOverrideRunner,
            _FnReportRunner,
            _MsBitCycleRunner,
            _SpindleSpeedRunner,
            _StepListRunner,
            _ToolChangeCycleRunner,
            run_fourth_axis_spot_check,
        )
        from utils.chip_auger_auto_scenarios import build_chip_auger_steps
        from utils.feed_override_auto import run_feed_override_auto

        parent_w = self._root_tab or self.parent
        for name, tag, spec in _MS_CYCLE_SPECS:
            kw = dict(
                cycles=1,
                settle_values=(0, 1),
                parent=parent_w,
                on_log=self._tag_log(tag),
            )
            kw.update(spec)
            self._register(name, _MsBitCycleRunner(self._send_sync, **kw))
        self._register(
            "主轴转速自动测试",
            _SpindleSpeedRunner(
                self._send_sync,
                base_rpm=3000,
                parent=parent_w,
                on_log=self._tag_log("主轴转速"),
            ),
        )
        self._register(
            "辅助设备自动测试",
            _StepListRunner(
                self._send_sync,
                list(_AUX_DEVICE_STEPS),
                cycles=1,
                interval_ms=1200,
                parent=parent_w,
                on_log=self._tag_log("辅助"),
            ),
        )
        # 综合套件：基础启停/规范换向/速度阶梯/三路并发/实时/队列+实时
        self._register(
            "排渣螺杆自动测试",
            _StepListRunner(
                self._send_sync,
                build_chip_auger_steps("full_suite"),
                cycles=1,
                interval_ms=500,
                parent=parent_w,
                on_log=self._tag_log("排渣"),
                steps_factory=build_chip_auger_steps,
            ),
        )
        self._register(
            "进给倍率自动测试",
            _FeedOverrideRunner(
                self._send_sync,
                run_fn=run_feed_override_auto,
                parent=parent_w,
                on_log=self._tag_log("进给倍率"),
                name="FeedOverride",
            ),
        )
        self._register(
            "反复换刀自动测试",
            _ToolChangeCycleRunner(
                self._send_sync,
                parent=parent_w,
                on_log=self._tag_log("换刀"),
            ),
        )
        self._register(
            "第四轴往返丢步检查",
            _FnReportRunner(
                self._send_sync,
                run_fn=run_fourth_axis_spot_check,
                parent=parent_w,
                on_log=self._tag_log("第四轴"),
                name="FourthAxisSpot",
            ),
        )

    def _wire_principle_runners(self) -> None:
        """回归分类：原理回归 / 5.3 换刀分支 / $PL 丢包，统一走 _FnReportRunner。"""
        from ui.modules.suite_runners import _FnReportRunner
        from utils.branch53_regression_auto import run_toolchange_interlock
        from utils.packet_loss_stability_auto import run_packet_loss_stability
        from utils.peripheral_principle_auto import (
            run_aux_principle,
            run_chip_auger_principle,
            run_fourth_axis_principle,
            run_magazine_principle,
            run_tool_setting_principle,
            run_vise_principle,
        )
        from utils.spindle_principle_auto import run_spindle_principle_auto

        parent_w = self._root_tab or self.parent
        for name, fn, tag in (
            ("主轴原理回归", run_spindle_principle_auto, "主轴原理"),
            ("刀库原理回归", run_magazine_principle, "刀库原理"),
            ("5.3换刀过程互锁", run_toolchange_interlock, "换刀互锁"),
            ("对刀原理回归", run_tool_setting_principle, "对刀原理"),
            ("第四轴原理回归", run_fourth_axis_principle, "第四轴原理"),
            ("虎钳原理回归", run_vise_principle, "虎钳原理"),
            ("辅助设备原理回归", run_aux_principle, "辅助原理"),
            ("排渣螺杆原理回归", run_chip_auger_principle, "排渣原理"),
            ("子模块通信丢包率", run_packet_loss_stability, "丢包率"),
        ):
            self._register(
                name,
                _FnReportRunner(
                    self._send_sync,
                    run_fn=fn,
                    parent=parent_w,
                    on_log=self._tag_log(tag),
                    name=name,
                ),
            )

    def _wire_dispatch_handlers(self) -> None:
        """注册本页控制器的 RFID 回调（独立于生产测试全局 dispatch）。"""
        self._dispatch.clear()
        for name in ("RFID读写测试",):
            ctrl = self._controllers.get(name)
            if ctrl is not None and hasattr(ctrl, "on_rfid_result"):
                self._dispatch.register_rfid(ctrl.on_rfid_result)

    def _ctrl_result_str(self, result) -> str:
        """把控制器 finished 载荷压成结果串。"""
        if isinstance(result, dict):
            res = str(result.get("result", "OK"))
            detail = str(result.get("detail") or "").strip()
            if detail and not _suite_result_is_pass(res):
                return f"{res} ({detail})"
            return res
        return str(result)

    def _on_ctrl_finished(self, result):
        """单项结束：登记结果、失败即停或调度下一项。"""
        if self._shutdown:
            return
        # 套件已结束（停止/断连/失败即停）后迟到的信号一律丢弃，避免污染统计
        if not self._suite_active:
            return
        self._cancel_timeout()
        elapsed = time.monotonic() - self._test_start_time
        name = self._current_test_name
        if name == "获取sn和小屏固件版本" and isinstance(result, dict):
            self._show_screen_sn(
                str(result.get("board_hw") or ""),
                str(result.get("sn") or ""),
            )
        item = next((i for i in self._test_items if i.name == name), None)
        res = self._ctrl_result_str(result)
        round_no = getattr(self, "_current_round_no", 1)
        self._current_ctrl = None
        if item is not None:
            self._record_step(round_no, item, res, elapsed)
            self._append_log(
                f"<<< [{self._running_index + 1}/{len(self._queued_tests)}] "
                f"完成: {name} -> {res} ({elapsed:.1f}s)"
            )
        self.progress_bar.setValue(self._running_index + 1)
        self._update_progress_ui()
        if name in _PAUSE_STATUS_POLL_ITEMS and self._suite_active:
            self._start_poll()
        # 用户主动跳过不触发失败即停
        skipped_by_user = self._skip_requested
        self._skip_requested = False
        if self._fail_fast and not skipped_by_user and not _suite_result_is_pass(res):
            self._append_log(f"!!! 失败即停：中止后续项（{name} -> {res}）")
            self._halt_all_controllers()
            self._queued_tests = []
            self._finish_all()
            return
        self._schedule_next(200)

    def _make_suite_item_widget(self, parent, item: _TestItem):
        """构建单项行：勾选框 + 状态徽标 + 注册表声明的参数 SpinBox。"""
        cb = QCheckBox(parent, text=item.name, command=lambda i=item: self._on_check_toggle(i))
        cb.setChecked(False)
        cb.setFixedHeight(_SUITE_ROW_H)
        # 按文字宽度排，多余空白留给行尾，避免把参数顶开
        cb.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        spec = SUITE_BY_NAME.get(item.name)
        est = item_est_sec(item.name)
        tip_parts = []
        if spec is not None and spec.tooltip:
            tip_parts.append(spec.tooltip)
        tip_parts.append(
            f"预估 {format_duration_cn(est)}，超时上限 {item_timeout_sec(item.name):.0f}s"
        )
        cb.setToolTip("\n".join(tip_parts))
        item.enabled = False
        item.checkbox = cb

        wrap = QWidget(parent)
        wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        h = QHBoxLayout(wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(2)
        h.addWidget(cb, 0)

        badge = QLabel(wrap, text="")
        badge.setWordWrap(False)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedWidth(0)
        badge.hide()
        badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        badge.setToolTip("运行状态：待测 / 运行中 / 通过 / 失败 / 跳过")
        item.badge = badge
        h.addWidget(badge, 0)

        for cg in item_check_specs(item.name):
            boxes: dict[int, QCheckBox] = {}
            selected = {
                int(v) for v in item.start_kw.get(cg.key, cg.default)
            }
            if not selected:
                selected = set(cg.default)
            for value, title in cg.options:
                box = QCheckBox(wrap, text=title)
                box.setFixedHeight(_SUITE_ROW_H)
                box.setChecked(value in selected)
                if cg.tooltip:
                    box.setToolTip(cg.tooltip)
                box.toggled.connect(
                    lambda _on, it=item, spec=cg: self._on_item_checks_changed(it, spec)
                )
                boxes[value] = box
                h.addWidget(box, 0)
            item.param_checks[cg.key] = boxes
            item.start_kw[cg.key] = [value for value, _title in cg.options if value in selected]

        for cs in item_choice_specs(item.name):
            h.addWidget(self._suite_tag(wrap, cs.label), 0)
            combo = QComboBox(wrap)
            combo.setFixedHeight(_SUITE_ROW_H)
            for value, title in cs.options:
                combo.addItem(title, value)
            cur = str(item.start_kw.get(cs.key, cs.default))
            idx = combo.findData(cur)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            if cs.tooltip:
                combo.setToolTip(cs.tooltip)
            combo.currentIndexChanged.connect(
                lambda _i, it=item, key=cs.key, cb=combo: self._on_item_choice_changed(
                    it, key, cb.currentData()
                )
            )
            item.param_choices[cs.key] = combo
            h.addWidget(combo, 0)

        for ps in item_param_specs(item.name):
            h.addWidget(self._suite_tag(wrap, ps.label), 0)
            edit = QLineEdit(wrap)
            cur = int(item.start_kw.get(ps.key, ps.default))
            edit.setText(str(cur))
            edit.setValidator(QIntValidator(ps.minimum, ps.maximum, edit))
            edit.setFixedWidth(max(36, 8 + 8 * max(2, len(str(ps.maximum)))))
            edit.setFixedHeight(_SUITE_ROW_H)
            edit.setAlignment(Qt.AlignmentFlag.AlignRight)
            tip = ps.tooltip or f"参数 {ps.key}"
            edit.setToolTip(
                f"{tip}（范围 {ps.minimum}–{ps.maximum}，默认 {ps.default}；可直接键盘输入）"
            )
            edit.editingFinished.connect(
                lambda it=item, key=ps.key, ed=edit, spec=ps: self._on_item_param_edited(
                    it, key, ed, spec
                )
            )
            item.param_spins[ps.key] = edit
            h.addWidget(edit, 0)
        detail_btn = QPushButton(
            wrap,
            text="详情",
            compact=True,
            command=lambda n=item.name: self._show_item_detail(n),
        )
        detail_btn.setToolTip("查看这项的实现和步骤")
        detail_btn.setFixedHeight(_SUITE_ROW_H)
        set_button_intent(detail_btn, "quiet")
        item.detail_button = detail_btn
        h.addWidget(detail_btn, 0)
        h.addStretch(1)
        return wrap

    @staticmethod
    def _suite_tag(parent, text: str) -> QLabel:
        """行内短标签：不换行，避免把这一行撑高。"""
        lab = QLabel(parent, text=text)
        lab.setWordWrap(False)
        return lab

    def _show_item_detail(self, name: str) -> None:
        """弹出该项的实现说明和步骤。"""
        host = self._root_tab if isinstance(getattr(self, "_root_tab", None), QWidget) else None
        dlg = QDialog(host)
        dlg.setWindowTitle(name)
        dlg.setMinimumSize(520, 360)
        dlg.resize(640, 480)
        root = QVBoxLayout(dlg)
        apply_compact_layout(root, margins=(8, 8, 8, 8), spacing=6)
        text = QPlainTextEdit(dlg)
        text.setReadOnly(True)
        text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        body = item_detail(name).strip() or "这项还没有说明。"
        text.setPlainText(body)
        root.addWidget(text, 1)
        close_btn = QPushButton(dlg, text="关闭", command=dlg.accept, compact=True)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(close_btn)
        root.addLayout(bar)
        dlg.exec()

    @staticmethod
    def _clamped_param_value(item: _TestItem, spec, edit: QLineEdit) -> int:
        """读取参数输入框并按注册表范围钳制；非法输入回退当前值。"""
        raw = (edit.text() or "").strip()
        try:
            num = int(raw)
        except ValueError:
            num = int(item.start_kw.get(spec.key, spec.default))
        return max(spec.minimum, min(spec.maximum, num))

    def _on_item_param_edited(
        self, item: _TestItem, key: str, edit: QLineEdit, spec
    ) -> None:
        """参数输入框失焦后校验并写回 start_kw。"""
        num = self._clamped_param_value(item, spec, edit)
        edit.setText(str(num))
        item.start_kw[key] = num
        self._persist_settings()

    def _sync_item_params_from_edits(self) -> None:
        """开始前从输入框同步参数（避免未失焦时仍用旧值）。"""
        for item in self._test_items:
            for cg in item_check_specs(item.name):
                selected = self._selected_check_values(item, cg)
                if selected:
                    item.start_kw[cg.key] = selected
            for ps in item_param_specs(item.name):
                edit = (getattr(item, "param_spins", {}) or {}).get(ps.key)
                if edit is None:
                    continue
                num = self._clamped_param_value(item, ps, edit)
                edit.setText(str(num))
                item.start_kw[ps.key] = num

    def _selected_check_values(self, item: _TestItem, spec) -> list[int]:
        """按选项顺序读取当前勾中的多选值。"""
        boxes = (getattr(item, "param_checks", {}) or {}).get(spec.key) or {}
        return [
            value
            for value, _title in spec.options
            if boxes.get(value) is not None and boxes[value].isChecked()
        ]

    def _apply_check_group(self, item: _TestItem, spec, values: list[int]) -> None:
        """写回多选参数，并同步复选框；空选择回退默认。"""
        allowed = {value for value, _title in spec.options}
        selected = [int(v) for v in values if int(v) in allowed]
        if not selected:
            selected = list(spec.default)
        order = [value for value, _title in spec.options]
        selected = [value for value in order if value in set(selected)]
        item.start_kw[spec.key] = selected
        boxes = (getattr(item, "param_checks", {}) or {}).get(spec.key) or {}
        chosen = set(selected)
        for value, box in boxes.items():
            box.blockSignals(True)
            box.setChecked(value in chosen)
            box.blockSignals(False)

    def _on_item_checks_changed(self, item: _TestItem, spec) -> None:
        """刀号等复选框改动写回 start_kw；不允许一把都不选。"""
        selected = self._selected_check_values(item, spec)
        if not selected:
            self._apply_check_group(item, spec, list(item.start_kw.get(spec.key) or spec.default))
            return
        item.start_kw[spec.key] = selected
        self._persist_settings()

    def _on_item_choice_changed(self, item: _TestItem, key: str, value) -> None:
        """场景下拉改动写回 start_kw 并持久化。"""
        if value is None:
            return
        item.start_kw[key] = str(value)
        self._persist_settings()

    def _set_item_badge(self, item: _TestItem, state: str | None) -> None:
        """更新逐项状态徽标（PENDING/RUNNING 或结果串）。空闲时不占位。"""
        badge = getattr(item, "badge", None)
        if badge is None:
            return
        if state is None:
            badge.setText("")
            badge.setStyleSheet("")
            badge.hide()
            return
        _p = current_palette()
        tip = ""
        if state == "PENDING":
            text, style = "待测", f"color:{_p.muted_fg};"
        elif state == "RUNNING":
            text, style = "运行中", f"color:{_p.base_fg}; font-weight:bold;"
        else:
            tip = str(state)
            if _suite_result_is_pass(tip):
                text, style = "通过", f"color:{_p.success}; font-weight:bold;"
            elif tip.upper().startswith("SKIP"):
                text, style = "跳过", f"color:{_p.warning};"
            else:
                text, style = "失败", f"color:{_p.danger}; font-weight:bold;"
        badge.setText(text)
        badge.setStyleSheet(style)
        badge.setToolTip(tip or "运行状态：待测 / 运行中 / 通过 / 失败 / 跳过")
        badge.setFixedWidth(badge.fontMetrics().horizontalAdvance("运行中") + 8)
        badge.show()

    def _add_items_grid(self, host_layout, parent, items: list[_TestItem], *, cols: int = 1) -> None:
        """单列列表：参数输入对齐，避免双列网格错位。"""
        gl = QGridLayout()
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setHorizontalSpacing(4)
        gl.setVerticalSpacing(0)
        for c in range(cols):
            gl.setColumnStretch(c, 1)
        for i, item in enumerate(items):
            cell = self._make_suite_item_widget(parent, item)
            item.row_widget = cell
            gl.addWidget(cell, i // cols, i % cols)
        host_layout.addLayout(gl)

    def _ordered_magazine_items(self, items: list[_TestItem]) -> list[_TestItem]:
        """刀库项按 RFID → 门控 → 坐标顺序排列。"""
        by_name = {it.name: it for it in items}
        ordered: list[_TestItem] = []
        seen: set[str] = set()
        for _title, names in MAGAZINE_SUBGROUPS:
            for name in names:
                it = by_name.get(name)
                if it is not None:
                    ordered.append(it)
                    seen.add(name)
        ordered.extend(it for it in items if it.name not in seen)
        return ordered

    def _ordered_regression_items(self, items: list[_TestItem]) -> list[_TestItem]:
        """回归项按 REGRESSION_ORDER 排列。"""
        by_name = {it.name: it for it in items}
        ordered: list[_TestItem] = []
        seen: set[str] = set()
        for name in REGRESSION_ORDER:
            it = by_name.get(name)
            if it is not None:
                ordered.append(it)
                seen.add(name)
        ordered.extend(it for it in items if it.name not in seen)
        return ordered

    def _is_outside_item(self, item: _TestItem) -> bool:
        """该项是否铺在折叠框外（不计入所属分类的全选与标题）。"""
        return item.name in _OUTSIDE_GROUP_NAMES

    def _outside_items(self) -> list[_TestItem]:
        """组外项按注册表声明的顺序。"""
        by_name = {it.name: it for it in self._test_items}
        return [by_name[name] for name in OUTSIDE_GROUP_ITEMS if name in by_name]

    def _place_outside_items(self, parent) -> None:
        """把组外项铺在折叠框之间，不套分类边框。"""
        items = self._outside_items()
        if not items:
            self._outside_host = None
            return
        host = QWidget(parent)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._add_items_grid(lay, host, items, cols=1)
        self._check_layout.addWidget(host)
        self._outside_host = host

    def _place_header_items(self, parent) -> None:
        """点检测试顶部：小屏硬件版本、SN，以及可单独读取的按钮。"""
        by_name = {it.name: it for it in self._test_items}
        items = [by_name[name] for name in HEADER_ITEMS if name in by_name]
        if not items:
            self._header_host = None
            self._screen_hw_label = None
            self._screen_sn_label = None
            self._screen_sn_btn = None
            return
        host = QWidget(parent)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 2)
        lay.setSpacing(0)
        self._screen_hw_label = QLabel(host, text="小屏硬件版本：未读取")
        self._screen_sn_label = QLabel(host, text="SN：未读取")
        self._screen_hw_label.setWordWrap(False)
        self._screen_sn_label.setWordWrap(False)
        lay.addWidget(self._screen_hw_label)
        lay.addWidget(self._screen_sn_label)
        self._screen_sn_btn = QPushButton(
            host,
            text="获取sn和小屏固件版本",
            command=self._query_screen_sn_now,
            compact=True,
        )
        self._screen_sn_btn.setFixedHeight(_SUITE_ROW_H)
        self._screen_sn_btn.setToolTip("立即向小屏读取硬件版本和 SN，不启动整套点检")
        set_button_intent(self._screen_sn_btn, "quiet")
        btn_row = QHBoxLayout()
        btn_row.addWidget(self._screen_sn_btn, 0)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)
        self._add_items_grid(lay, host, items, cols=1)
        self._check_layout.addWidget(host)
        self._header_host = host

    def _show_screen_sn(self, hw: str, sn: str) -> None:
        """刷新顶部的小屏硬件版本和 SN。"""
        hw_lab = getattr(self, "_screen_hw_label", None)
        sn_lab = getattr(self, "_screen_sn_label", None)
        if hw_lab is not None:
            hw_lab.setText(f"小屏硬件版本：{hw or '未读取'}")
        if sn_lab is not None:
            sn_lab.setText(f"SN：{sn or '未读取'}")

    def _post_ui(self, fn) -> None:
        """把界面更新送回主线程。"""
        schedule = getattr(self.parent, "schedule_ui", None)
        if callable(schedule):
            schedule(0, fn)
            return
        run_on_ui = getattr(self.parent, "run_on_ui", None)
        if callable(run_on_ui):
            run_on_ui(fn)
            return
        fn()

    def _query_screen_sn_now(self) -> None:
        """立即读取小屏硬件版本和 SN。"""
        host = self._root_tab if isinstance(getattr(self, "_root_tab", None), QWidget) else None
        if self.is_suite_running():
            QMessageBox.information(host, "提示", "点检正在运行，请结束后再单独读取")
            return
        if not self.is_connected():
            QMessageBox.warning(host, "提示", "请先连接设备")
            return
        self._append_log("开始读取 SN 和小屏硬件版本")
        self._show_screen_sn("读取中", "读取中")
        self._set_screen_sn_busy(True)

        def work() -> None:
            """后台发令并解析回包。"""
            from utils.sn_entry import parse_screen_sn_hw_result

            err = ""
            parsed = None
            try:
                parsed = parse_screen_sn_hw_result(self._send_sync("REQUEST_SN_HWVERSION"))
            except Exception as e:
                err = str(e)

            def apply() -> None:
                """主线程刷新标签和日志。"""
                if self._shutdown:
                    return
                self._set_screen_sn_busy(False)
                if parsed:
                    hw, sn = parsed
                    self._show_screen_sn(hw, sn)
                    self._append_log(
                        f"小屏版本读取完成：硬件版本 {hw or '—'}，SN {sn or '—'}"
                    )
                    return
                self._show_screen_sn("", "")
                tail = f"：{err}" if err else ""
                self._append_log(f"未读到小屏硬件版本和 SN{tail}")

            self._post_ui(apply)

        threading.Thread(target=work, daemon=True, name="ScreenSnHw").start()

    def _set_category_checks(self, category: str, checked: bool) -> None:
        """分组全选 / 清空；筛选生效时只作用于可见项，组外项不跟该分类走。"""
        if self.is_suite_running():
            return
        for item in self._test_items:
            if (
                item.category != category
                or self._is_outside_item(item)
                or item.name in HEADER_ITEMS
                or self._item_filtered_out(item)
            ):
                continue
            item.enabled = checked
            if item.checkbox is not None:
                item.checkbox.setChecked(checked)
        self._update_count()
        self._persist_settings()

    def _item_filtered_out(self, item: _TestItem) -> bool:
        """该项是否已被筛选隐藏（未建行控件时视为可见）。"""
        row = getattr(item, "row_widget", None)
        return bool(row is not None and row.isHidden())

    def _build_test_list(self, parent):
        """按分类折叠框铺出套件项；顶部放小屏 SN，组外项放在刀库与外设之间。"""
        outside_names = _OUTSIDE_GROUP_NAMES
        header_names = set(HEADER_ITEMS)
        categories: dict[str, list[_TestItem]] = {}
        for item in self._test_items:
            if item.name in outside_names or item.name in header_names:
                continue
            categories.setdefault(item.category, []).append(item)

        self._category_groups = {}
        self._outside_host = None
        self._place_header_items(parent)
        cat_names = [c for c in CATEGORY_ORDER if c in categories]
        cat_names.extend(c for c in categories if c not in cat_names)
        outside_placed = False
        for cat in cat_names:
            if cat == "外设" and not outside_placed:
                self._place_outside_items(parent)
                outside_placed = True
            items = categories[cat]
            expanded = CATEGORY_EXPAND_DEFAULT.get(cat, True)
            if len(cat_names) == 1:
                expanded = True
            gb = _CollapsibleGroupBox(
                cat,
                expanded=expanded,
                parent=parent,
            )
            gb.category_toggled.connect(self._set_category_checks)
            if cat == "刀库":
                items = self._ordered_magazine_items(items)
            elif cat == "回归":
                items = self._ordered_regression_items(items)
            gb.set_title(f"{cat}（0/{len(items)}）")
            self._add_items_grid(gb.content_layout(), gb, items, cols=1)
            self._check_layout.addWidget(gb)
            self._category_groups[cat] = gb
        if not outside_placed:
            self._place_outside_items(parent)
        self._update_count()

    def _clear_result_log(self) -> None:
        """清空右侧运行日志（不影响已缓存的末次汇总，便于再导出）。"""
        if self.result_text is not None:
            self.result_text.clear()
        self._append_log("（日志已清空）")

    def _set_suite_selection_enabled(self, enabled: bool) -> None:
        """运行中锁定勾选/预设，避免误改队列。"""
        for item in self._test_items:
            if item.checkbox is not None:
                item.checkbox.setEnabled(enabled)
        for w in (
            getattr(self, "select_all_btn", None),
            getattr(self, "deselect_all_btn", None),
            getattr(self, "_preset_combo", None),
            getattr(self, "_fail_fast_cb", None),
            getattr(self, "_rounds_spin", None),
            getattr(self, "rerun_failed_btn", None),
            getattr(self, "_screen_sn_btn", None),
        ):
            if w is None:
                continue
            if (
                w is getattr(self, "_screen_sn_btn", None)
                and enabled
                and w.property("intent") == "busy"
            ):
                w.setEnabled(False)
                continue
            w.setEnabled(enabled)
        for item in self._test_items:
            for sp in (getattr(item, "param_spins", {}) or {}).values():
                sp.setEnabled(enabled)
            for cb in (getattr(item, "param_choices", {}) or {}).values():
                cb.setEnabled(enabled)
        if enabled:
            self._refresh_rerun_button()

    def _update_progress_ui(self, *, finished: bool = False) -> None:
        """同步进度条文案与运行状态。"""
        queued = getattr(self, "_queued_tests", []) or []
        n = len(queued)
        idx = getattr(self, "_running_index", -1) + 1
        cur = getattr(self, "_current_test_name", "") or ""
        if finished:
            self.progress_bar.setFormat(f"完成 {n}/{n}" if n else "完成")
            return
        if n <= 0:
            self.progress_bar.setFormat("待命")
            return
        self.progress_bar.setMaximum(n)
        self.progress_bar.setValue(max(0, min(idx, n)))
        label = f"{idx}/{n}"
        if cur:
            label = f"{label} {cur}"
        self.progress_bar.setFormat(label)
        if getattr(self, "_run_status_label", None) is not None and self.is_suite_running():
            self._run_status_label.setText(f"运行中 {label}")

    def _on_check_toggle(self, item: _TestItem):
        """单项勾选变化后刷新计数并持久化。"""
        item.enabled = item.checkbox is not None and item.checkbox.isChecked()
        self._update_count()
        self._persist_settings()

    def _on_fail_fast_toggle(self):
        """同步「失败即停」开关并写入设置。"""
        self._fail_fast = bool(self._fail_fast_cb.isChecked())
        self._persist_settings()

    def _on_rounds_changed(self) -> None:
        """轮次变化后刷新预估耗时并持久化。"""
        self._refresh_estimate_label()
        self._persist_settings()

    def _update_count(self):
        """刷新已选计数、分类标题与预估耗时。"""
        if self._count_label is not None:
            n = sum(1 for i in self._test_items if i.enabled)
            total = len(self._test_items)
            self._count_label.setText(f"已选 {n}/{total} 项")
            self._fit_label_line(self._count_label)
        self._update_category_headers()
        self._refresh_estimate_label()
        self._sync_run_buttons()

    def _select_all(self):
        """顶部全选；筛选生效时只勾选可见项。"""
        if self.is_suite_running():
            return
        for item in self._test_items:
            if self._item_filtered_out(item):
                continue
            item.enabled = True
            if item.checkbox:
                item.checkbox.setChecked(True)
        self._update_count()
        self._persist_settings()

    def _deselect_all(self):
        """顶部全不选；筛选生效时只清除可见项。"""
        if self.is_suite_running():
            return
        for item in self._test_items:
            if self._item_filtered_out(item):
                continue
            item.enabled = False
            if item.checkbox:
                item.checkbox.setChecked(False)
        self._update_count()
        self._persist_settings()

    def _on_preset_combo_changed(self, _index: int) -> None:
        """选中预设即应用，省去二次点击（占位项不动作）。"""
        if self.is_suite_running():
            return
        key = self._preset_combo.currentData()
        if key and key in PRESETS:
            self._apply_selected_preset()

    def _apply_selected_preset(self) -> None:
        """按当前下拉预设勾选对应测试项。"""
        key = self._preset_combo.currentData()
        if not key or key not in PRESETS:
            QMessageBox.information(self.parent, "提示", "请先选择场景预设")
            return
        present = {item.name for item in self._test_items}
        wanted = set(PRESETS[key]) & present
        self._set_selection(wanted)
        self._append_log(
            f"已应用预设「{key}」：勾选 {len(wanted)} 项，"
            f"预估 {format_duration_cn(estimate_total_sec(sorted(wanted)))}"
        )

    def _set_selection(self, wanted: set[str]) -> None:
        """按名称集合设置勾选，并展开含勾选项的分类。"""
        for item in self._test_items:
            on = item.name in wanted
            item.enabled = on
            if item.checkbox is not None:
                item.checkbox.setChecked(on)
        self._expand_categories_with_selection()
        self._update_count()
        self._persist_settings()

    def _expand_categories_with_selection(self) -> None:
        """避免「勾了但看不见」：有勾选项的分类自动展开。"""
        groups = getattr(self, "_category_groups", {}) or {}
        for cat, gb in groups.items():
            has_on = any(i.enabled for i in self._test_items if i.category == cat)
            if has_on and hasattr(gb, "set_expanded"):
                try:
                    gb.set_expanded(True)
                except Exception:
                    pass

    def _select_failed_only(self) -> None:
        """仅勾选上次未通过项，便于复测。"""
        names = self._failed_item_names()
        if not names:
            QMessageBox.information(self.parent, "提示", "上次运行没有未通过项")
            return
        self._set_selection(set(names))
        self._append_log(f"已勾选上次未通过的 {len(names)} 项: {', '.join(names)}")

    def _selected_count(self) -> int:
        """当前勾选的测试项数量。"""
        return sum(1 for item in self._test_items if item.enabled)

    def _sync_run_buttons(self) -> None:
        """按空闲 / 有勾选 / 运行中切换开始、跳过、停止的文案和强调。

        没勾选时「开始测试」保持可点（点下去会提示先勾选），但不做成主按钮。
        跑起来之后开始键变成不可点的「运行中」，跳过和停止才成为可操作按钮。
        """
        start = getattr(self, "start_btn", None)
        if start is None:
            return
        running = self.is_suite_running()
        picked = self._selected_count() > 0
        sig = (running, picked)
        if sig != getattr(self, "_run_button_sig", None):
            self._run_button_sig = sig
            skip = getattr(self, "skip_btn", None)
            stop = getattr(self, "stop_btn", None)
            if running:
                start.setText("运行中")
                start.setEnabled(False)
                start.setToolTip("测试进行中，可跳过当前项或停止")
                set_button_intent(start, "busy")
                if skip is not None:
                    skip.setEnabled(True)
                    set_button_intent(skip, "warn")
                if stop is not None:
                    stop.setEnabled(True)
                    set_button_intent(stop, "danger")
            else:
                start.setText("开始测试")
                start.setEnabled(True)
                start.setToolTip(
                    "按当前勾选开始串行测试" if picked else "请先勾选至少一个测试项"
                )
                set_button_intent(start, "primary" if picked else "quiet")
                if skip is not None:
                    skip.setEnabled(False)
                    set_button_intent(skip, "quiet")
                if stop is not None:
                    stop.setEnabled(False)
                    set_button_intent(stop, "quiet")
        self._refresh_rerun_button()

    def _set_screen_sn_busy(self, busy: bool) -> None:
        """单独读 SN 时把按钮改成「读取中」，结束后恢复。"""
        btn = getattr(self, "_screen_sn_btn", None)
        if btn is None:
            return
        if busy:
            btn.setText("读取中…")
            btn.setEnabled(False)
            set_button_intent(btn, "busy")
            return
        btn.setText("获取sn和小屏固件版本")
        btn.setEnabled(not self.is_suite_running())
        set_button_intent(btn, "quiet")

    def _refresh_rerun_button(self) -> None:
        """有未通过项且未在跑时才启用「重跑失败项」，并亮成警示按钮。"""
        btn = getattr(self, "rerun_failed_btn", None)
        if btn is None:
            return
        on = bool(self._failed_item_names()) and not self.is_suite_running()
        btn.setEnabled(on)
        set_button_intent(btn, "warn" if on else "quiet")

    def _apply_item_filter(self, text: str) -> None:
        """按名称/分类/标签过滤显示，空串还原全部。"""
        key = str(text or "").strip().lower()
        groups = getattr(self, "_category_groups", {}) or {}
        visible_by_cat: dict[str, int] = {}
        outside_visible = 0
        for item in self._test_items:
            spec = SUITE_BY_NAME.get(item.name)
            hay = f"{item.name} {item.category} {' '.join(spec.tags) if spec else ''}".lower()
            show = (not key) or (key in hay)
            row = getattr(item, "row_widget", None)
            if row is not None:
                row.setVisible(show)
            if not show:
                continue
            if self._is_outside_item(item):
                outside_visible += 1
            else:
                visible_by_cat[item.category] = visible_by_cat.get(item.category, 0) + 1
        host = getattr(self, "_outside_host", None)
        if host is not None:
            host.setVisible(bool(outside_visible) or not key)
        for cat, gb in groups.items():
            n = visible_by_cat.get(cat, 0)
            gb.setVisible(bool(n) or not key)
            if key and n and hasattr(gb, "set_expanded"):
                try:
                    gb.set_expanded(True)
                except Exception:
                    pass
        self._update_category_headers()

    def _update_category_headers(self) -> None:
        """分类标题显示 已选/总数，并同步分类全选框状态。"""
        groups = getattr(self, "_category_groups", {}) or {}
        for cat, gb in groups.items():
            items = [
                i
                for i in self._test_items
                if i.category == cat
                and not self._is_outside_item(i)
                and i.name not in HEADER_ITEMS
            ]
            on = sum(1 for i in items if i.enabled)
            btn = getattr(gb, "_btn", None)
            if btn is not None:
                btn.setText(f"{cat}（{on}/{len(items)}）")
            # 同步分类全选框：全选/全不选/部分三种状态
            all_on = bool(items) and on == len(items)
            gb.set_category_check_state(all_on)

    def _refresh_estimate_label(self) -> None:
        """刷新预估耗时提示（随勾选与次数变化）。"""
        lab = getattr(self, "_est_label", None)
        if lab is None:
            return
        names = [i.name for i in self._test_items if i.enabled]
        if not names:
            lab.setText("预估: —")
            self._fit_label_line(lab)
            return
        try:
            rounds = int(self._rounds_spin.value())
        except Exception:
            rounds = 1
        est = estimate_total_sec(names, rounds=rounds)
        suffix = f" × {rounds} 次" if rounds > 1 else ""
        lab.setText(f"预估: 约 {format_duration_cn(est)}{suffix}")
        self._fit_label_line(lab)

    def _fit_label_line(self, label) -> None:
        """工具条上的短标签保持单行，宽度跟住文字，避免被挤成两行或裁掉。"""
        if label is None:
            return
        label.setWordWrap(False)
        label.setMinimumWidth(label.fontMetrics().horizontalAdvance(label.text()) + 8)

    def _persist_settings(self) -> None:
        """把勾选、轮次、失败即停和逐项参数写入 QSettings。"""
        try:
            selected = [i.name for i in self._test_items if i.enabled]
            self._settings.setValue("selected_items", selected)
            self._settings.setValue("rounds", int(self._rounds_spin.value()))
            self._settings.setValue("fail_fast", bool(self._fail_fast_cb.isChecked()))
            # 逐项参数：仅存注册表声明过的键，形如 "项名/键=值"
            flat: list[str] = []
            for item in self._test_items:
                for cg in item_check_specs(item.name):
                    vals = item.start_kw.get(cg.key, list(cg.default))
                    text = ",".join(str(int(v)) for v in vals)
                    flat.append(f"{item.name}/{cg.key}={text}")
                for ps in item_param_specs(item.name):
                    val = item.start_kw.get(ps.key, ps.default)
                    flat.append(f"{item.name}/{ps.key}={int(val)}")
                for cs in item_choice_specs(item.name):
                    val = item.start_kw.get(cs.key, cs.default)
                    flat.append(f"{item.name}/{cs.key}={val}")
            self._settings.setValue("item_params", flat)
        except Exception:
            pass

    def _restore_settings(self) -> None:
        """从 QSettings 恢复勾选、轮次与失败即停。没有历史时一项都不勾。"""
        try:
            fail_fast = self._settings.value("fail_fast", True)
            if isinstance(fail_fast, str):
                fail_fast = fail_fast.lower() in ("1", "true", "yes")
            self._fail_fast = bool(fail_fast)
            self._fail_fast_cb.blockSignals(True)
            self._fail_fast_cb.setChecked(self._fail_fast)
            self._fail_fast_cb.blockSignals(False)
            rounds = self._settings.value("rounds", 1)
            try:
                self._rounds_spin.blockSignals(True)
                self._rounds_spin.setValue(max(1, min(9999, int(rounds))))
            except (TypeError, ValueError):
                pass
            finally:
                self._rounds_spin.blockSignals(False)
            selected = self._settings.value("selected_items", [])
            if isinstance(selected, str):
                selected = [selected] if selected else []
            if not isinstance(selected, (list, tuple)):
                selected = []
            wanted = set(str(x) for x in selected)
            if wanted & set(_SUITE_ITEM_ALIASES):
                wanted = {_SUITE_ITEM_ALIASES.get(n, n) for n in wanted}
            wanted = self._without_legacy_full_select(wanted)
            if wanted:
                for item in self._test_items:
                    on = item.name in wanted
                    item.enabled = on
                    if item.checkbox is not None:
                        item.checkbox.setChecked(on)
            self._restore_item_params()
            self._migrate_peripheral_round_defaults()
            self._update_count()
        except Exception:
            pass

    def _without_legacy_full_select(self, wanted: set[str]) -> set[str]:
        """旧版无记录时会整页勾上「新版本点检」并写回。升级后默认全不选，这种整页勾选清一次。"""
        if str(self._settings.value("blank_selection_rev", "") or "") == _BLANK_SELECTION_REV:
            return wanted
        self._settings.setValue("blank_selection_rev", _BLANK_SELECTION_REV)
        page_names = {item.name for item in self._test_items}
        legacy = set(PRESETS.get(VERSION_CHECK_NAME, ())) & page_names
        if wanted and legacy and wanted == legacy:
            self._settings.setValue("selected_items", [])
            return set()
        return wanted

    def _restore_item_params(self) -> None:
        """恢复逐项参数（越界或未注册的键忽略）。"""
        raw = self._settings.value("item_params", [])
        if isinstance(raw, str):
            raw = [raw] if raw else []
        if not isinstance(raw, (list, tuple)):
            return
        by_name = {i.name: i for i in self._test_items}
        for entry in raw:
            text = str(entry)
            if "/" not in text or "=" not in text:
                continue
            name, rest = text.split("/", 1)
            key, _, val = rest.partition("=")
            name = _SUITE_ITEM_ALIASES.get(name, name)
            if name == "RFID读写测试" and key == "rounds":
                key = "round_count"
            if name == "RFID读写测试" and key == "tool_no":
                key = "tool_numbers"
            item = by_name.get(name)
            if item is None:
                continue
            group = next((g for g in item_check_specs(name) if g.key == key), None)
            if group is not None:
                selected = normalize_check_values(group, val)
                if selected is None:
                    continue
                self._apply_check_group(item, group, selected)
                continue
            choice = next((c for c in item_choice_specs(name) if c.key == key), None)
            if choice is not None:
                if val not in [v for v, _t in choice.options]:
                    continue
                item.start_kw[key] = val
                combo = (getattr(item, "param_choices", {}) or {}).get(key)
                if combo is not None:
                    idx = combo.findData(val)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
                continue
            spec = next((p for p in item_param_specs(name) if p.key == key), None)
            if spec is None:
                continue
            try:
                num = int(val)
            except ValueError:
                continue
            if not (spec.minimum <= num <= spec.maximum):
                continue
            item.start_kw[key] = num
            sp = (getattr(item, "param_spins", {}) or {}).get(key)
            if sp is not None:
                sp.setText(str(num))

    def _migrate_peripheral_round_defaults(self) -> None:
        """把仍保存着旧默认轮数的外设项收成 1 轮，只做一次。"""
        rev = self._settings.value("peripheral_round_default_rev", "")
        if str(rev) == _PERIPHERAL_ROUND_REV:
            return
        for item in self._test_items:
            spec = _OLD_PERIPHERAL_ROUNDS.get(item.name)
            if spec is None:
                continue
            key, old = spec
            try:
                cur = int(item.start_kw.get(key, old))
            except (TypeError, ValueError):
                continue
            if cur != old:
                continue
            item.start_kw[key] = 1
            edit = (getattr(item, "param_spins", {}) or {}).get(key)
            if edit is not None:
                edit.setText("1")
        self._settings.setValue("peripheral_round_default_rev", _PERIPHERAL_ROUND_REV)
        self._persist_settings()

    def _reset_stats_ui(self) -> None:
        """开始测试前清空统计显示。"""
        if getattr(self, "_run_status_label", None) is not None:
            self._run_status_label.setText("运行中…")
        for lab, text in (
            (getattr(self, "_stat_total_label", None), "0"),
            (getattr(self, "_stat_pass_label", None), "0"),
            (getattr(self, "_stat_fail_label", None), "0"),
            (getattr(self, "_stat_rate_label", None), "0%"),
            (getattr(self, "_stat_elapsed_label", None), "0.0s"),
        ):
            if lab is not None:
                lab.setText(text)

    def _refresh_stats_ui(self, *, finished: bool = False) -> None:
        """按 ``_round_history`` 刷新统计区。"""
        history = list(getattr(self, "_round_history", []) or [])
        total = len(history)
        passed = sum(1 for h in history if _suite_result_is_pass(h.get("result")))
        failed = total - passed
        rate = f"{100.0 * passed / total:.1f}%" if total else "0%"
        started = getattr(self, "_suite_started_at", None)
        if self._suite_active and started is not None:
            elapsed = time.monotonic() - started
        else:
            elapsed = float(getattr(self, "_suite_elapsed_sec", 0.0) or 0.0)
        if getattr(self, "_stat_total_label", None) is not None:
            self._stat_total_label.setText(str(total))
            self._stat_pass_label.setText(str(passed))
            self._stat_fail_label.setText(str(failed))
            self._stat_rate_label.setText(rate)
            self._stat_elapsed_label.setText(f"{elapsed:.1f}s")
        if getattr(self, "_run_status_label", None) is not None:
            if finished:
                self._run_status_label.setText(
                    f"已结束：通过 {passed}/{total}，成功率 {rate}，总耗时 {elapsed:.1f}s"
                )
            elif self.is_suite_running():
                cur = getattr(self, "_current_test_name", "") or ""
                idx = getattr(self, "_running_index", -1) + 1
                n = len(getattr(self, "_queued_tests", []) or [])
                self._run_status_label.setText(
                    f"运行中 {idx}/{n}" + (f" — {cur}" if cur else "")
                )

    def _export_report_menu(self) -> None:
        """导出报告：单按钮弹格式选择，替代原来三个并排按钮。"""
        from PySide6.QtWidgets import QInputDialog

        formats = ["TXT 摘要", "CSV 步骤明细", "Word 报告"]
        choice, ok = QInputDialog.getItem(
            self.parent,
            "导出报告",
            "选择导出格式：",
            formats,
            0,
            editable=False,
        )
        if not ok:
            return
        if choice.startswith("TXT"):
            self._export_results()
        elif choice.startswith("CSV"):
            self._export_csv()
        elif choice.startswith("Word"):
            self._export_word()

    def _ask_save_path(
        self,
        title: str,
        default_name: str,
        file_filter: str,
        *,
        directory: Path | None = None,
    ) -> str:
        """统一导出保存对话框；默认目录为仓库 output/（建不了则用户目录）。"""
        default_dir = directory or (Path(__file__).resolve().parents[2] / "output")
        try:
            default_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            default_dir = Path.home()
        path, _ = QFileDialog.getSaveFileName(
            self.parent, title, str(default_dir / default_name), file_filter
        )
        return path

    def _export_results(self) -> None:
        """把末次汇总导出为 TXT。"""
        lines = list(self._last_summary_lines)
        if not lines and self.result_text is not None:
            lines = [self.result_text.toPlainText()]
        if not lines or not any(str(x).strip() for x in lines):
            QMessageBox.information(self.parent, "提示", "暂无结果可导出，请先运行测试")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._ask_save_path(
            "导出场景套件结果", f"auto_test_suite_{stamp}.txt", "Text (*.txt)"
        )
        if not path:
            return
        try:
            Path(path).write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
            self._append_log(f"结果已导出: {path}")
        except Exception as e:
            QMessageBox.warning(self.parent, "导出失败", str(e))

    def _export_csv(self) -> None:
        """导出步骤明细 CSV。"""
        history = list(getattr(self, "_round_history", []) or [])
        if not history:
            QMessageBox.information(self.parent, "提示", "没有测试结果可以导出")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._ask_save_path(
            "导出 CSV",
            f"auto_test_suite_{stamp}.csv",
            "CSV文件 (*.csv);;所有文件 (*.*)",
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(
                    [
                        f"# 导出时间 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                        f"轮数={getattr(self, '_suite_rounds', 1)}",
                        f"失败即停={'开' if getattr(self, '_fail_fast', True) else '关'}",
                        f"总耗时={float(getattr(self, '_suite_elapsed_sec', 0.0)):.1f}s",
                    ]
                )
                writer.writerow(
                    ["轮次", "分类", "项目", "结果", "是否通过", "耗时(s)", "预估(s)"]
                )
                for h in history:
                    name = str(h.get("name", ""))
                    spec = SUITE_BY_NAME.get(name)
                    writer.writerow(
                        [
                            h.get("round", ""),
                            spec.category if spec else "",
                            name,
                            h.get("result", ""),
                            "是" if _suite_result_is_pass(h.get("result")) else "否",
                            f"{float(h.get('elapsed') or 0):.2f}",
                            f"{item_est_sec(name):.0f}" if spec else "",
                        ]
                    )
            QMessageBox.information(self.parent, "成功", f"CSV 已导出:\n{path}")
            self._append_log(f"CSV 已导出: {path}")
        except Exception as e:
            QMessageBox.critical(self.parent, "错误", f"导出失败: {e}")

    def _export_word(self) -> None:
        """导出场景套件 Word 报告。"""
        history = list(getattr(self, "_round_history", []) or [])
        if not history and not self._last_summary_lines:
            QMessageBox.information(self.parent, "提示", "没有测试结果可以导出")
            return
        from utils.suite_report_docx import write_suite_report_docx

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._ask_save_path(
            "导出 Word 报告",
            f"场景套件测试报告_{stamp}.docx",
            "Word 文档 (*.docx);;所有文件 (*.*)",
            directory=Path(__file__).resolve().parents[2],
        )
        if not path:
            return
        elapsed = float(getattr(self, "_suite_elapsed_sec", 0.0) or 0.0)
        steps = [
            {
                "round": h.get("round"),
                "name": h.get("name"),
                "result": h.get("result"),
                "elapsed": h.get("elapsed"),
                "pass": _suite_result_is_pass(h.get("result")),
            }
            for h in history
        ]
        config = {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "duration_text": f"{elapsed:.1f}s（{format_duration_cn(elapsed)}）",
            "rounds": getattr(self, "_suite_rounds", 1),
            "fail_fast": bool(getattr(self, "_fail_fast", True)),
            "selected_items": [i.name for i in self._test_items if i.enabled],
            "summary_text": "\n".join(self._last_summary_lines),
        }
        try:
            out = write_suite_report_docx(path, steps=steps, config=config)
            QMessageBox.information(self.parent, "成功", f"Word 报告已保存:\n{out}")
            self._append_log(f"Word 报告已导出: {out}")
        except ImportError as e:
            QMessageBox.critical(
                self.parent,
                "错误",
                f"缺少依赖 python-docx，请执行: pip install python-docx\n{e}",
            )
        except Exception as e:
            QMessageBox.critical(self.parent, "错误", f"导出 Word 报告失败: {e}")

    def _open_suite_log_file(self) -> None:
        """一键自动化开始时创建实时日志文件（逐行 flush，闪退可保留已写内容）。"""
        self._close_suite_log_file()
        try:
            log_dir = Path("log")
            log_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = log_dir / f"auto_test_suite_{stamp}.txt"
            f = open(path, "w", encoding="utf-8", buffering=1)
            f.write(
                f"# 一键自动化实时日志 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            )
            f.flush()
            self._suite_log_file = f
            self._suite_log_path = str(path)
            try:
                from utils.log_retention import prune_log_files

                prune_log_files(
                    log_dir,
                    pattern="auto_test_suite_*.txt",
                    keep=3,
                    protect={path},
                )
            except Exception:
                pass
        except OSError:
            self._suite_log_file = None
            self._suite_log_path = None

    def _write_suite_log_line(self, message: str) -> None:
        """向实时日志文件追加一行并立即 flush。"""
        if self._suite_log_file is None:
            return
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}\n"
        with self._suite_log_lock:
            try:
                self._suite_log_file.write(line)
                self._suite_log_file.flush()
            except OSError:
                self._close_suite_log_file()

    def _close_suite_log_file(self) -> str | None:
        """关闭实时日志文件并返回已写路径。"""
        path = self._suite_log_path
        with self._suite_log_lock:
            f = self._suite_log_file
            self._suite_log_file = None
            self._suite_log_path = None
            if f is not None:
                try:
                    f.flush()
                    f.close()
                except OSError:
                    pass
        return path

    def _append_log_ui(self, message: str) -> None:
        """仅主线程：追加右侧结果区文本。"""
        if self._shutdown or self.result_text is None:
            return
        self.result_text.appendPlainText(message)
        scroll_text_to_end(self.result_text)

    def _flush_pending_log_ui(self) -> None:
        """主线程：批量刷新后台线程累积的日志行。"""
        with self._suite_log_lock:
            lines = self._pending_log_lines
            self._pending_log_lines = []
            self._pending_log_flush_armed = False
        if self._shutdown or self.result_text is None:
            return
        if not lines:
            return
        self.result_text.appendPlainText("\n".join(lines))
        scroll_text_to_end(self.result_text)
        with self._suite_log_lock:
            if self._pending_log_lines and not self._pending_log_flush_armed:
                self._pending_log_flush_armed = True
                self._request_log_flush.emit()

    def _append_log(self, message: str):
        """写文件并线程安全追加到右侧结果区。"""
        if self._shutdown:
            return
        self._write_suite_log_line(message)
        parent = self.parent
        run_on_ui = getattr(parent, "run_on_ui", None)
        if self.result_text is None:
            if callable(run_on_ui):
                run_on_ui(self.log, message)
            else:
                self.log(message)
            return
        if threading.current_thread() is threading.main_thread():
            self._append_log_ui(message)
            return
        schedule = False
        with self._suite_log_lock:
            self._pending_log_lines.append(message)
            if not self._pending_log_flush_armed:
                self._pending_log_flush_armed = True
                schedule = True
        if schedule:
            self._request_log_flush.emit()

    def _start_poll(self):
        """启动约 100ms 的 ? 状态轮询。"""
        if self._shutdown:
            return
        parent = self._root_tab or self.parent
        if self._poll_timer is None:
            timer = QTimer(parent)
            timer.setInterval(self._POLL_MS)
            timer.timeout.connect(self._poll_status)
            self._poll_timer = timer
        if self._client is not None:
            self._client.ui_context = None
        self._poll_timer.start()

    def _stop_poll(self):
        """停止状态轮询定时器。"""
        if self._poll_timer is not None:
            self._poll_timer.stop()
        if self._client is not None:
            self._client.ui_context = None

    def _poll_status(self):
        """定时发送 ? 刷新 machstate。"""
        if self._shutdown:
            self._stop_poll()
            return
        self.send_command_async("?", log_level="INFO", quick_debug_ui=False, clear_result=False)

    def _start_all(self):
        """按勾选与轮次入队，开始串行执行套件。"""
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        self._sync_item_params_from_edits()
        selected = [item for item in self._test_items if item.enabled]
        if not selected:
            QMessageBox.warning(self.parent, "提示", "请至少勾选一个测试项")
            return
        try:
            rounds = int(self._rounds_spin.value())
        except Exception:
            rounds = 1
        rounds = max(1, min(rounds, 9999))
        self._fail_fast = bool(self._fail_fast_cb.isChecked())
        self._persist_settings()
        order_names = default_run_order([i.name for i in selected])
        by_name = {i.name: i for i in selected}
        ordered = [by_name[n] for n in order_names if n in by_name]
        for item in self._test_items:
            item.result = None
            item.results = []
        self._suite_rounds = rounds
        self._round_history = []
        self._last_summary_lines = []
        self._queued_tests = []
        for r in range(rounds):
            for item in ordered:
                self._queued_tests.append((r + 1, item))
        for item in self._test_items:
            self._set_item_badge(item, "PENDING" if item.enabled else None)
        self._running_index = -1
        self._run_gen += 1
        self._suite_active = True
        self._skip_requested = False
        self._suite_started_at = time.monotonic()
        self._suite_elapsed_sec = 0.0
        self._reset_stats_ui()
        self._sync_run_buttons()
        self._set_suite_selection_enabled(False)
        self._open_suite_log_file()
        if self._suite_log_path:
            self._append_log(f"实时日志: {self._suite_log_path}")
        self._append_log("=" * 60)
        if rounds > 1:
            self._append_log(
                f"开始一键自动化测试，共 {len(ordered)} 项 × {rounds} 次"
                f"（合计 {len(self._queued_tests)} 步；失败即停={'开' if self._fail_fast else '关'}）"
            )
        else:
            self._append_log(
                f"开始一键自动化测试，共 {len(ordered)} 项"
                f"（失败即停={'开' if self._fail_fast else '关'}）"
            )
        order_preview = " → ".join(i.name for i in ordered[:8])
        if len(ordered) > 8:
            order_preview += f" → …（共 {len(ordered)} 项）"
        self._append_log(f"队列: {order_preview}")
        est = estimate_total_sec([i.name for i in ordered], rounds=rounds)
        self._append_log(f"预估总耗时: 约 {format_duration_cn(est)}（按经验值估算，实机可能不同）")
        self._append_log("=" * 60)
        self.progress_bar.setValue(0)
        self.progress_bar.setMaximum(len(self._queued_tests))
        self.progress_bar.setFormat("启动中…")
        self._start_poll()
        self._run_next_test()

    def _record_step(
        self, round_no: int, item: _TestItem, result: str, elapsed: float
    ) -> None:
        """统一登记单步结果：项状态 + 历史 + 统计 + 逐项徽标。"""
        item.result = result
        item.results.append(result)
        self._round_history.append(
            {
                "round": round_no,
                "name": item.name,
                "result": result,
                "elapsed": float(elapsed),
            }
        )
        self._refresh_stats_ui()
        self._set_item_badge(item, result)

    def _run_next_test(self, gen: int | None = None):
        """取出队列下一项并启动对应控制器。"""
        if self._shutdown:
            return
        if gen is not None and gen != self._run_gen:
            return
        self._running_index += 1
        if self._running_index >= len(self._queued_tests):
            self._finish_all()
            return
        round_no, item = self._queued_tests[self._running_index]
        self._current_round_no = round_no
        rounds = getattr(self, "_suite_rounds", 1) or 1
        if rounds > 1:
            self._append_log(
                f"\n>>> [{self._running_index + 1}/{len(self._queued_tests)}] "
                f"第 {round_no}/{rounds} 次 — 正在执行: {item.name}"
            )
        else:
            self._append_log(
                f"\n>>> [{self._running_index + 1}/{len(self._queued_tests)}] 正在执行: {item.name}"
            )
        ctrl = self._controllers.get(item.name)
        if ctrl is None:
            self._append_log(f"   跳过: 未找到控制器 {item.name}")
            self._record_step(round_no, item, "SKIP:无控制器", 0.0)
            self._schedule_next(100)
            return
        self._current_ctrl = ctrl
        self._current_test_name = item.name
        self._test_start_time = time.monotonic()
        self._skip_requested = False
        self._set_item_badge(item, "RUNNING")
        self._arm_timeout(item.name)
        self._update_progress_ui()
        if item.name in _PAUSE_STATUS_POLL_ITEMS:
            self._stop_poll()
            self._append_log("   （已暂停状态轮询，避免与 $PL/$T 抢应答）")
        if item.name == "RFID读写测试":
            self._dispatch.clear_tool_data_buffer()

        try:
            kw = dict(item.start_kw)
            ctrl.start(**kw)
            # 控制器可能因前置条件不满足直接 return（不置 running 也不发 finished），
            # 宽限期后仍未启动则判为 SKIP，避免整队卡到超时。
            self._arm_start_grace(self._run_gen, self._running_index)
        except Exception as e:
            self._cancel_timeout()
            self._append_log(f"   启动失败: {e}")
            self._append_log(f"   参数: {item.start_kw}")
            self._record_step(round_no, item, f"FAIL: {e}", 0.0)
            self._schedule_next(100)

    def _arm_start_grace(self, gen: int, index: int) -> None:
        """启动宽限：到点若控制器仍未 running 且未回报，则判 SKIP 并继续。"""
        QTimer.singleShot(
            self._START_GRACE_MS,
            self._root_tab or self.parent,
            lambda: self._check_start_grace(gen, index),
        )

    def _check_start_grace(self, gen: int, index: int) -> None:
        """宽限期后仍未 running 则记 SKIP 并继续。"""
        if self._shutdown or gen != self._run_gen:
            return
        if self._running_index != index or not self._suite_active:
            return
        ctrl = self._current_ctrl
        if ctrl is None or getattr(ctrl, "running", False):
            return
        name = self._current_test_name or ""
        self._append_log(
            f"   跳过: {name} 未进入运行态（前置条件不满足，如未选轴/未连接/无该外设）"
        )
        self._cancel_timeout()
        self._on_ctrl_finished({"result": "SKIP:未启动"})

    def _arm_timeout(self, item_name: str):
        """按项设定卡死超时（注册表 item_timeout_sec）。"""
        self._cancel_timeout()
        ms = int(item_timeout_sec(item_name) * 1000)
        self._current_timeout_ms = ms
        gen = self._run_gen
        t = QTimer(self._root_tab or self.parent)
        t.setSingleShot(True)
        t.timeout.connect(lambda g=gen: self._on_test_timeout(g))
        t.start(ms)
        self._timeout_timer = t

    def _cancel_timeout(self):
        """取消当前项的卡死超时定时器。"""
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
            self._timeout_timer.deleteLater()
            self._timeout_timer = None

    def _on_test_timeout(self, gen: int | None = None):
        """单项超时：停控制器并以 TIMEOUT 收尾。"""
        if self._shutdown:
            return
        if gen is not None and gen != self._run_gen:
            return
        name = self._current_test_name
        limit = getattr(self, "_current_timeout_ms", self._TEST_TIMEOUT_MS)
        self._append_log(f"!!! 超时: {name}（上限 {limit / 1000:.0f}s）")
        if self._current_ctrl is not None and getattr(self._current_ctrl, "running", False):
            if hasattr(self._current_ctrl, "stop"):
                try:
                    self._current_ctrl.stop()
                except Exception:
                    pass
        self._on_ctrl_finished({"result": "TIMEOUT"})

    def _skip_current_test(self):
        """跳过当前项，继续后续队列（不影响其余项）。"""
        if not self._suite_active or self._current_ctrl is None:
            return
        name = self._current_test_name or ""
        self._skip_requested = True
        self._append_log(f"\n>> 用户跳过当前项: {name}")
        if getattr(self._current_ctrl, "running", False) and hasattr(
            self._current_ctrl, "stop"
        ):
            try:
                self._current_ctrl.stop()
            except Exception:
                pass
        self._cancel_timeout()
        self._on_ctrl_finished({"result": "SKIP:用户跳过"})

    def _schedule_next(self, ms: int):
        """延迟后调度下一项，过期代号会被丢弃。"""
        gen = self._run_gen
        t = QTimer(self._root_tab or self.parent)
        t.setSingleShot(True)
        t.timeout.connect(lambda g=gen: self._run_next_test(g))
        t.start(ms)

    def _finish_all(self):
        """结束套件：停轮询、写汇总并恢复按钮。"""
        self._stop_poll()
        self._cancel_timeout()
        # 冻结总耗时，之后刷新统计/导出都用这个值，避免结束后继续增长
        started = getattr(self, "_suite_started_at", None)
        if started is not None:
            self._suite_elapsed_sec = time.monotonic() - started
        self._suite_active = False
        self._current_ctrl = None
        self._sync_run_buttons()
        self._set_suite_selection_enabled(True)
        self.progress_bar.setValue(self.progress_bar.maximum())
        self._update_progress_ui(finished=True)
        summary: list[str] = []

        def _out(msg: str) -> None:
            """同时写入汇总缓存和结果区。"""
            summary.append(msg)
            self._append_log(msg)

        _out("=" * 60)
        rounds = getattr(self, "_suite_rounds", 1) or 1
        history = getattr(self, "_round_history", []) or []
        total_elapsed = float(getattr(self, "_suite_elapsed_sec", 0.0) or 0.0)

        if rounds > 1 and history:
            for r in range(1, rounds + 1):
                steps = [h for h in history if h.get("round") == r]
                if not steps:
                    continue
                ok_n = sum(1 for h in steps if _suite_result_is_pass(h.get("result")))
                fail_n = len(steps) - ok_n
                _out(f"—— 第 {r}/{rounds} 轮汇总：通过 {ok_n}，失败 {fail_n} ——")
                for h in steps:
                    st = "PASS" if _suite_result_is_pass(h.get("result")) else "FAIL"
                    _out(
                        f"  [{st}] {h.get('name')}: {h.get('result')} ({h.get('elapsed', 0):.1f}s)"
                    )

        enabled_items = [i for i in self._test_items if i.enabled]
        total = len(enabled_items)
        passed = sum(1 for i in enabled_items if _suite_result_is_pass(i.result))
        skipped = sum(1 for i in enabled_items if not i.result)
        failed = sum(
            1
            for i in enabled_items
            if i.result and not _suite_result_is_pass(i.result)
        )
        if rounds > 1:
            step_ok = sum(1 for h in history if _suite_result_is_pass(h.get("result")))
            step_fail = len(history) - step_ok
            _out(
                f"一键自动化测试完成: {total} 项 × {rounds} 次，"
                f"步骤通过 {step_ok}，步骤失败 {step_fail}；"
                f"末轮项通过 {passed}/{total}；总耗时 {total_elapsed:.1f}s"
            )
        else:
            _out(
                f"一键自动化测试完成: 共 {total} 项, 通过 {passed}, "
                f"失败 {failed}, 跳过 {skipped}；总耗时 {total_elapsed:.1f}s"
            )
            for item in enabled_items:
                if item.result:
                    status = "PASS" if _suite_result_is_pass(item.result) else "FAIL"
                    _out(f"  [{status}] {item.name}: {item.result}")
                else:
                    _out(f"  [SKIP] {item.name}: 未执行")
        if rounds > 1:
            for item in enabled_items:
                if item.results:
                    joined = " | ".join(item.results)
                    _out(f"  [历次] {item.name}: {joined}")
                else:
                    _out(f"  [SKIP] {item.name}: 未执行")
        failed_names = self._failed_item_names()
        if failed_names:
            _out(f"失败/未通过项（可用「重跑失败项」重选）: {', '.join(failed_names)}")
        _out("=" * 60)
        self._last_summary_lines = summary
        self._refresh_stats_ui(finished=True)
        self._refresh_rerun_button()
        self._persist_settings()
        self._autosave_summary()
        saved_log = self._suite_log_path
        if saved_log:
            _out(f"实时日志已保存: {saved_log}")
        self._close_suite_log_file()

    def _failed_item_names(self) -> list[str]:
        """本次运行中未通过（含 FAIL/NG/TIMEOUT/SKIP）的项名，按队列顺序去重。"""
        names: list[str] = []
        for h in getattr(self, "_round_history", []) or []:
            if _suite_result_is_pass(h.get("result")):
                continue
            name = str(h.get("name") or "")
            if name and name not in names:
                names.append(name)
        return names

    def _autosave_summary(self) -> None:
        """结束时自动落盘一份汇总，避免误清日志后无从追溯。"""
        lines = list(getattr(self, "_last_summary_lines", []) or [])
        if not lines:
            return
        try:
            out_dir = Path("output")
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = out_dir / f"auto_test_suite_autosave_{stamp}.txt"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self._append_log(f"已自动保存汇总: {path}")
        except Exception as e:
            self._append_log(f"自动保存汇总失败: {e}")

    def _any_dispatch_test_running(self) -> bool:
        """是否有依赖 RX 分发的 RFID 项正在跑。"""
        names = (
            "RFID读写测试",
        )
        for name in names:
            ctrl = self._controllers.get(name)
            if ctrl is not None and getattr(ctrl, "running", False):
                return True
        return False

    def needs_serial_rx(self, rx: bytes) -> bool:
        """分发项运行中才声明需要串口 RX。"""
        if not rx or self._shutdown:
            return False
        if self._any_dispatch_test_running():
            return True
        return False

    def handle_serial_rx(self, rx: bytes) -> None:
        """把 RX 交给本页 RFID/分中 dispatch。"""
        if not rx or self._shutdown:
            return
        if self._any_dispatch_test_running():
            self._dispatch.handle_rx(rx)

    def _stop_all(self):
        """用户停止：记下当前项并收队结束。"""
        if not self._suite_active:
            return
        self._append_log("\n!!! 用户停止测试 !!!")
        if self._current_ctrl is not None and getattr(self._current_ctrl, "running", False):
            if hasattr(self._current_ctrl, "stop"):
                try:
                    self._current_ctrl.stop()
                except Exception:
                    pass
        # 记下当前项为「已停止」，否则该项在汇总里会显示为未执行
        idx = self._running_index
        if 0 <= idx < len(self._queued_tests):
            round_no, item = self._queued_tests[idx]
            if item.result is None or len(item.results) < round_no:
                elapsed = time.monotonic() - (self._test_start_time or time.monotonic())
                self._record_step(round_no, item, "STOPPED", max(0.0, elapsed))
        self._halt_all_controllers()
        self._queued_tests = []
        self._finish_all()

    def _halt_all_controllers(self):
        """停轮询并逐个 stop 仍在跑的控制器。"""
        self._stop_poll()
        self._cancel_timeout()
        for name, ctrl in self._controllers.items():
            if getattr(ctrl, "running", False) and hasattr(ctrl, "stop"):
                try:
                    ctrl.stop()
                except Exception:
                    pass
            elif getattr(ctrl, "running", False):
                ctrl.running = False
        if self._executor is not None:
            self._executor.clear()

    def halt_for_serial_disconnect(self):
        """串口断开时停队并恢复按钮，未在跑则只停控制器。"""
        # 未在跑套件时不要输出汇总，否则每次断开都刷一段假的「完成 0 项」
        if not self._suite_active:
            self._halt_all_controllers()
            return
        self._append_log("\n!!! 连接断开，停止一键自动化 !!!")
        idx = self._running_index
        if 0 <= idx < len(self._queued_tests):
            round_no, item = self._queued_tests[idx]
            if item.result is None or len(item.results) < round_no:
                elapsed = time.monotonic() - (self._test_start_time or time.monotonic())
                self._record_step(round_no, item, "FAIL: 连接断开", max(0.0, elapsed))
        self._halt_all_controllers()
        self._queued_tests = []
        try:
            self._finish_all()
        except Exception:
            # 断连时 UI 可能已半销毁，至少恢复按钮与运行标志
            self._suite_active = False
            try:
                self._sync_run_buttons()
            except Exception:
                pass

    def _join_worker_threads(self, timeout: float = 5.0) -> None:
        """停止后等待后台 runner 线程退出，避免关闭窗口时仍在写 UI。"""
        seen: set[int] = set()
        threads: list[threading.Thread] = []
        for ctrl in self._controllers.values():
            cid = id(ctrl)
            if cid in seen:
                continue
            seen.add(cid)
            th = getattr(ctrl, "_thread", None)
            if isinstance(th, threading.Thread) and th.is_alive():
                threads.append(th)
        deadline = time.monotonic() + timeout
        for th in threads:
            remain = max(0.0, deadline - time.monotonic())
            if remain <= 0:
                break
            th.join(timeout=remain)

    def shutdown(self):
        """关闭页面：停套件、等线程并清日志缓冲。"""
        if self._shutdown:
            return
        self._shutdown = True
        self._suite_active = False
        self._halt_all_controllers()
        self._join_worker_threads()
        if threading.current_thread() is threading.main_thread():
            self._flush_pending_log_ui()
        with self._suite_log_lock:
            self._pending_log_lines.clear()
            self._pending_log_flush_armed = False
        self._close_suite_log_file()
        self._dispatch.clear()
