"""点检测试 / 专项测试 → 回归：勾选测试项后串行执行，并汇总导出报告。

顶层「点检测试」放外设项；「专项测试 → 回归」放原理回归。两页用同一个类，按
``categories`` 区分。本文件只负责页面布局，以及把下面几层拼起来：

- ``utils/suite_registry.py``：每个测试项一条规格（分组、参数、预估、超时）和场景预设
- ``ui/modules/suite/``：调度、接线、设置、日志、报告、列表控件（见包说明）
- ``ui/modules/suite_runners.py``：单项后台 Runner

运行中约 100ms 发一次 ``?`` 刷新 ``machstate``；读长回包的项会暂停轮询。实时日志在
``log/auto_test_suite_*.txt``，结束后自动存一份汇总到 ``output/``。
回零 / 限位 / 精度在回零页或生产测试页，不在本套件内。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path
from weakref import WeakSet

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from common.executor import CommandExecutor
from common.port import SerialCommandClient
from core.dispatch import ProductionTestDispatch
from ui.modules.suite.item_panel import ItemPanel
from ui.modules.suite.item_tree import ItemTree
from ui.modules.suite.model import SuiteItem
from ui.modules.suite.report import RunReport
from ui.modules.suite.results import Tally
from ui.modules.suite.scheduler import SuiteScheduler, SuiteStep
from ui.modules.suite.settings import MAX_ROUNDS, RunOptions, SuiteSettings
from ui.modules.suite.suite_log import SuiteLog
from ui.modules.suite.wiring import WiringContext, build_controllers
from ui.qt_style import (
    PAD_PAGE,
    apply_compact_layout,
    make_scroll_text,
    set_button_intent,
    tune_push_button,
    tune_spin_box,
)
from utils.suite_registry import (
    PRESETS,
    SCREEN_SN_ITEM_NAME,
    format_duration_cn,
    items_in,
    validate_registry,
)

_OUTPUT_DIR = Path(__file__).resolve().parents[2] / "output"
_LEFT_WIDTH, _RIGHT_WIDTH = 620, 560


class AutoTestRunner(QObject):
    """一页自动化套件。"""

    _POLL_MS = 100
    # 已打开的套件页。两页共用一台机床，同时只允许一页在跑。
    _pages: WeakSet[AutoTestRunner] = WeakSet()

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
        settings_store=None,
    ):
        """保存主窗口回调。

        ``categories`` 限定展示的分类，空则展示全部；``settings_group`` 让各页分开保存设置。
        """
        super().__init__()
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.items = [SuiteItem(spec) for spec in items_in(categories)]
        self.by_name = {i.name: i for i in self.items}
        self.settings = SuiteSettings(settings_group, store=settings_store)
        self.scheduler: SuiteScheduler | None = None
        self.last_report: RunReport | None = None
        self.suite_log: SuiteLog | None = None
        self._root_tab: QWidget | None = None
        self._dispatch = ProductionTestDispatch()
        self._client: SerialCommandClient | None = None
        self._executor: CommandExecutor | None = None
        self._poll_timer: QTimer | None = None
        self._clock: QTimer | None = None
        self._restoring = False
        self._reading_sn = False
        self._shutdown = False
        AutoTestRunner._pages.add(self)

    # ------------------------------------------------------------------ 建页
    def create_tab(self, notebook=None, *, tab_title: str = "自动化测试", page: QWidget | None = None):
        """创建套件页；page 为占位页时填入而不 addTab。"""
        if page is not None:
            tab = page
        else:
            target = notebook if notebook is not None else self.notebook
            tab = QWidget(target)
            target.addTab(tab, tab_title)
        self._root_tab = tab
        if tab.layout() is not None:
            return
        root = QVBoxLayout(tab)
        apply_compact_layout(
            root, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=6
        )
        root.addLayout(self._build_run_bar(tab))
        self.progress_bar = QProgressBar(tab)
        self.progress_bar.setObjectName("suiteProgress")
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("待命")
        root.addWidget(self.progress_bar)

        split = QSplitter(Qt.Orientation.Horizontal, tab)
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_list_side(split))
        split.addWidget(self._build_detail_side(split))
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([_LEFT_WIDTH, _RIGHT_WIDTH])
        root.addWidget(split, 1)

        self.suite_log = SuiteLog(self.result_text, parent=self)
        self._sync_controls()
        self.parent.schedule_ui(0, self._finish_init)

    def _button(self, parent, text: str, slot, tip: str, *, intent: str = "quiet") -> QPushButton:
        """紧凑按钮。"""
        btn = QPushButton(text, parent)
        tune_push_button(btn, role="compact")
        btn.setToolTip(tip)
        btn.clicked.connect(lambda _checked=False: slot())
        set_button_intent(btn, intent)
        return btn

    @staticmethod
    def _muted(parent, text: str) -> QLabel:
        """灰色提示文字。"""
        label = QLabel(text, parent)
        label.setObjectName("hintMuted")
        return label

    def _build_run_bar(self, tab: QWidget) -> QHBoxLayout:
        """运行条：开始 / 跳过 / 停止固定在最左，后面是整轮选项和计数。"""
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.start_btn = QPushButton("开始测试", tab)
        tune_push_button(self.start_btn, min_width=96)
        self.start_btn.clicked.connect(lambda _checked=False: self.start())
        self.skip_btn = self._button(
            tab, "跳过当前", self._skip, "放弃当前项并继续后面的（不中断整轮）"
        )
        self.stop_btn = self._button(tab, "停止", self._stop, "停止当前项，后面的也不再跑")
        self.rounds_spin = QSpinBox(tab)
        self.rounds_spin.setRange(1, MAX_ROUNDS)
        self.rounds_spin.setToolTip("勾选的项整套重复执行几次")
        tune_spin_box(self.rounds_spin, chars=4)
        self.rounds_spin.valueChanged.connect(lambda _v: self._on_options_changed())
        self.fail_fast_cb = QCheckBox("失败即停", tab)
        self.fail_fast_cb.setChecked(True)
        self.fail_fast_cb.setToolTip("任一项失败或超时后不再跑后面的；跳过不算失败")
        self.fail_fast_cb.toggled.connect(lambda _on: self._on_options_changed())
        self.count_label = self._muted(tab, "已选 0 项")
        self.stats_label = QLabel("", tab)
        bar.addWidget(self.start_btn)
        bar.addWidget(self.skip_btn)
        bar.addWidget(self.stop_btn)
        bar.addSpacing(8)
        bar.addWidget(QLabel("整套重复", tab))
        bar.addWidget(self.rounds_spin)
        bar.addWidget(QLabel("次", tab))
        bar.addWidget(self.fail_fast_cb)
        bar.addSpacing(8)
        bar.addWidget(self.count_label)
        bar.addStretch(1)
        bar.addWidget(self.stats_label)
        return bar

    def _build_list_side(self, parent: QWidget) -> QWidget:
        """左侧：小屏信息、选择工具、测试项列表。"""
        side = QWidget(parent)
        lay = QVBoxLayout(side)
        apply_compact_layout(lay, margins=(0, 0, 4, 0), spacing=6)

        self.sn_label: QLabel | None = None
        self.sn_btn: QPushButton | None = None
        if SCREEN_SN_ITEM_NAME in self.by_name:
            line = QHBoxLayout()
            line.setSpacing(8)
            self.sn_label = QLabel("", side)
            self.sn_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.sn_btn = self._button(
                side, "读取", self._read_sn, "立即向小屏读取硬件版本和 SN，不启动点检"
            )
            line.addWidget(self.sn_label)
            line.addWidget(self.sn_btn)
            line.addStretch(1)
            lay.addLayout(line)
            self._show_sn("", "")

        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.preset_combo = QComboBox(side)
        self.preset_combo.setToolTip("选一个场景，自动勾选对应的项")
        self.preset_combo.addItem("场景预设…", "")
        for name, names in PRESETS.items():
            if all(n in self.by_name for n in names):
                self.preset_combo.addItem(f"{name}（{len(names)} 项）", name)
                self.preset_combo.setItemData(
                    self.preset_combo.count() - 1, "\n".join(names), Qt.ItemDataRole.ToolTipRole
                )
        self.preset_combo.activated.connect(lambda _i: self._apply_preset())
        self.filter_edit = QLineEdit(side)
        self.filter_edit.setPlaceholderText("筛选")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setMaximumWidth(140)
        self.select_all_btn = self._button(
            side, "全选", lambda: self._check_visible(True), "勾选列表里显示的全部项"
        )
        self.clear_btn = self._button(
            side, "清空", lambda: self._check_visible(False), "取消列表里显示的全部项"
        )
        self.pick_failed_btn = self._button(
            side, "勾选未通过项", self._pick_failed, "只勾选上次没通过的项，方便复测"
        )
        tools.addWidget(self.preset_combo)
        tools.addWidget(self.select_all_btn)
        tools.addWidget(self.clear_btn)
        tools.addWidget(self.pick_failed_btn)
        tools.addStretch(1)
        tools.addWidget(self.filter_edit)
        lay.addLayout(tools)

        self.tree = ItemTree(side)
        self.tree.selection_changed.connect(self._on_selection_changed)
        self.tree.current_item_changed.connect(self._on_current_changed)
        self.filter_edit.textChanged.connect(self.tree.apply_filter)
        lay.addWidget(self.tree, 1)
        return side

    def _build_detail_side(self, parent: QWidget) -> QWidget:
        """右侧：选中项的参数，下面是日志和测试说明两个页签。"""
        side = QWidget(parent)
        lay = QVBoxLayout(side)
        apply_compact_layout(lay, margins=(4, 0, 0, 0), spacing=6)
        self.panel = ItemPanel(side)
        self.panel.param_changed.connect(self._on_param_changed)
        lay.addWidget(self.panel)

        self.pages = QTabWidget(side)
        log_wrap, self.result_text = make_scroll_text(self.pages, height_lines=8, read_only=True)
        self.result_text.setMaximumBlockCount(2000)
        self.pages.addTab(log_wrap, "运行日志")
        self.detail_text = QPlainTextEdit(self.pages)
        self.detail_text.setReadOnly(True)
        self.pages.addTab(self.detail_text, "测试说明")
        corner = QWidget(self.pages)
        line = QHBoxLayout(corner)
        line.setContentsMargins(0, 0, 0, 2)
        line.setSpacing(6)
        self.export_btn = self._button(corner, "导出报告", self._export_menu, "导出上次运行的结果")
        self.clear_log_btn = self._button(
            corner, "清空日志", self._clear_log, "只清空显示，不影响日志文件和报告"
        )
        line.addWidget(self.export_btn)
        line.addWidget(self.clear_log_btn)
        self.pages.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        lay.addWidget(self.pages, 1)
        return side

    def _finish_init(self) -> None:
        """页面先显示出来，再接线控制器、恢复设置。"""
        if self._shutdown or self._executor is not None:
            return
        self._client = SerialCommandClient(
            self.send_command_async, on_exchange=self._on_client_exchange
        )
        self._executor = CommandExecutor(self._client)
        sync = getattr(self.parent, "_sync_auto_unlock_executors", None)
        if callable(sync):
            sync()
        self._wire_scheduler()

        self._restoring = True
        try:
            options = self.settings.load(self.items)
            self.rounds_spin.setValue(options.rounds)
            self.fail_fast_cb.setChecked(options.fail_fast)
            self.tree.set_items(self.items)
        finally:
            self._restoring = False
        self._sync_controls()
        try:
            validate_registry()
        except Exception as e:
            self._log(f"[警告] 测试项注册表校验失败: {e}")

    def _wire_scheduler(self) -> None:
        """建调度器，并为本页的项接上控制器。"""
        self.scheduler = SuiteScheduler(log=self._log, set_polling=self._set_polling, parent=self)
        self.scheduler.step_started.connect(self._on_step_started)
        self.scheduler.step_finished.connect(self._on_step_finished)
        self.scheduler.finished.connect(self._on_suite_finished)
        ctx = WiringContext(
            send_sync=self._send_sync,
            executor=self._executor,
            parent=self._root_tab,
            tag_log=lambda tag: lambda msg: self._log(f"[{tag}] {msg}"),
        )
        for name, ctrl in build_controllers(self.by_name, ctx).items():
            self.scheduler.register(name, ctrl)
            if hasattr(ctrl, "on_rfid_result"):
                self._dispatch.register_rfid(ctrl.on_rfid_result)

    # ------------------------------------------------------------------ 发令
    def _send_sync(self, cmd: str | bytes):
        """后台 Runner 用的同步发令。"""
        send = getattr(self.parent, "send_command", None)
        if callable(send):
            return send(cmd, quick_debug_ui=False, log_level="DEBUG")
        self.send_command_async(cmd, log_level="INFO", quick_debug_ui=False, clear_result=False)
        time.sleep(0.15)
        return None

    def _on_client_exchange(self, cmd: str) -> None:
        """状态查询和解锁会刷屏，只记其余的发送。"""
        text = str(cmd or "").strip()
        if text and not text.startswith("?") and text.upper() != "$X":
            self._log(f"发送: {text}")

    def _set_polling(self, on: bool) -> None:
        """开关 ? 状态轮询。"""
        if self._poll_timer is None:
            self._poll_timer = QTimer(self)
            self._poll_timer.setInterval(self._POLL_MS)
            self._poll_timer.timeout.connect(self._poll_status)
        if on and not self._shutdown:
            if not self._poll_timer.isActive():
                self._poll_timer.start()
        else:
            self._poll_timer.stop()

    def _poll_status(self) -> None:
        """发 ? 刷新 machstate。"""
        self.send_command_async("?", log_level="INFO", quick_debug_ui=False, clear_result=False)

    # ------------------------------------------------------------------ 选择与参数
    def selected_items(self) -> list[SuiteItem]:
        """勾选的项，按执行顺序。"""
        return [i for i in self.items if i.enabled]

    def _save_settings(self) -> None:
        """保存勾选、参数和整轮选项。"""
        if not self._restoring:
            options = RunOptions(self.rounds_spin.value(), self.fail_fast_cb.isChecked())
            self.settings.save(self.items, options)

    def _on_selection_changed(self) -> None:
        """勾选变化。"""
        self._sync_controls()
        self._save_settings()

    def _on_options_changed(self) -> None:
        """整轮次数或失败即停变化。"""
        self._sync_controls()
        self._save_settings()

    def _on_param_changed(self, item: SuiteItem) -> None:
        """参数变化：刷新该行和总预估。"""
        self.tree.refresh_item(item)
        self._on_options_changed()

    def _on_current_changed(self, item: SuiteItem | None) -> None:
        """选中另一行：换参数区和说明。"""
        self.panel.show_item(item)
        self.detail_text.setPlainText(item.spec.detail if item is not None else "")

    def _check_visible(self, checked: bool) -> None:
        """全选 / 清空，只作用于筛选出来的项。"""
        self.tree.set_checked([i.name for i in self.tree.visible_items()], checked)

    def _apply_preset(self) -> None:
        """按预设勾选，然后把下拉框放回占位项，同一个预设可以再选一次。"""
        key = self.preset_combo.currentData()
        self.preset_combo.setCurrentIndex(0)
        if not key or self.is_suite_running():
            return
        self.filter_edit.clear()
        self.tree.select_only(PRESETS[key])
        self._log(
            f"已应用预设「{key}」：勾选 {len(PRESETS[key])} 项，"
            f"预估 {format_duration_cn(sum(i.est_sec for i in self.selected_items()))}"
        )

    def _pick_failed(self) -> None:
        """只勾选上次没通过的项。"""
        names = self.last_report.not_passed() if self.last_report else []
        if names:
            self.filter_edit.clear()
            self.tree.select_only(names)
            self._log(f"已勾选上次未通过的 {len(names)} 项: {', '.join(names)}")

    # ------------------------------------------------------------------ 运行
    def is_suite_running(self) -> bool:
        """本页是否正在跑。"""
        return self.scheduler is not None and self.scheduler.active

    def start(self) -> None:
        """按勾选和次数入队，开始串行执行。"""
        if self.scheduler is None or self.is_suite_running():
            return
        problem = self._start_problem()
        if problem:
            QMessageBox.warning(self._root_tab, "提示", problem)
            return
        selected = self.selected_items()
        rounds = self.rounds_spin.value()
        fail_fast = self.fail_fast_cb.isChecked()
        steps = [
            SuiteStep(lap, i.name, dict(i.start_kw), i.timeout_sec, i.spec.pause_poll)
            for lap in range(1, rounds + 1)
            for i in selected
        ]
        for item in self.items:
            item.state = "PENDING" if item.enabled else None
            item.elapsed = None
        self.tree.refresh()
        self._run_names = tuple(i.name for i in selected)
        self._run_est = {i.name: i.est_sec for i in selected}
        path = self.suite_log.open_file()
        total_est = format_duration_cn(sum(self._run_est.values()) * rounds)
        self._log("=" * 60)
        if path:
            self._log(f"实时日志: {path}")
        self._log(
            f"开始一键自动化测试：{len(selected)} 项 × {rounds} 次，"
            f"失败即停={'开' if fail_fast else '关'}，预估约 {total_est}"
        )
        self._log(f"队列: {' → '.join(self._run_names)}")
        for item in selected:
            if item.spec.fields:
                self._log(f"  参数 {item.name}: {item.params_text()}")
        self._log("=" * 60)
        self.pages.setCurrentIndex(0)
        self.progress_bar.setRange(0, len(steps))
        self.progress_bar.setValue(0)
        self._start_clock()
        self.scheduler.start(steps, rounds=rounds, fail_fast=fail_fast)
        self._sync_controls()

    def _start_problem(self) -> str:
        """不能开始的原因；可以开始时为空。"""
        if not self.is_connected():
            return "请先连接设备"
        if not self.selected_items():
            return "请至少勾选一个测试项"
        if self._reading_sn:
            return "正在读取小屏 SN，请稍等"
        if any(p is not self and p.is_suite_running() for p in AutoTestRunner._pages):
            return "点检测试和回归共用一台机床，另一页还在跑，请等它结束"
        return ""

    def _skip(self) -> None:
        """跳过当前项。"""
        self.scheduler.skip_current()

    def _stop(self) -> None:
        """停止整轮。"""
        self.scheduler.stop()

    def _start_clock(self) -> None:
        """每秒刷新一次用时。"""
        if self._clock is None:
            self._clock = QTimer(self)
            self._clock.setInterval(1000)
            self._clock.timeout.connect(self._refresh_stats)
        self._clock.start()

    def _on_step_started(self, step: SuiteStep) -> None:
        """一步开始：更新行状态和进度条。"""
        item = self.by_name[step.name]
        item.state, item.elapsed = "RUNNING", None
        self.tree.refresh_item(item)
        self.tree.reveal(step.name)
        if item.spec.needs_rx:
            self._dispatch.clear_tool_data_buffer()
        sch = self.scheduler
        lap = f"第 {step.round}/{sch.rounds} 次  " if sch.rounds > 1 else ""
        self.progress_bar.setValue(sch.index)
        self.progress_bar.setFormat(f"{lap}{sch.index + 1}/{len(sch.steps)}  {step.name}")

    def _on_step_finished(self, record, payload) -> None:
        """一步结束：更新行状态、进度和计数。"""
        item = self.by_name[record.name]
        item.state, item.elapsed = record.result, record.elapsed
        self.tree.refresh_item(item)
        self.progress_bar.setValue(self.scheduler.index + 1)
        if record.name == SCREEN_SN_ITEM_NAME and isinstance(payload, dict):
            self._show_sn(payload.get("board_hw"), payload.get("sn"))
        self._refresh_stats()

    def _on_suite_finished(self, reason: str) -> None:
        """整轮结束：生成报告、自动保存、恢复界面。"""
        sch = self.scheduler
        self._executor.clear()
        self._clock.stop()
        self.last_report = RunReport(
            names=self._run_names,
            rounds=sch.rounds,
            fail_fast=sch.fail_fast,
            records=tuple(sch.history),
            elapsed_sec=sch.elapsed_sec,
            reason=reason,
            est_sec=self._run_est,
        )
        for item in self.items:
            if item.state in ("PENDING", "RUNNING"):
                item.state = None
        self.tree.refresh()
        self.progress_bar.setFormat(f"已结束  {len(sch.history)}/{len(sch.steps)}")
        for line in self.last_report.summary_lines():
            self._log(line)
        self._autosave()
        if self.suite_log.path:
            self._log(f"实时日志已保存: {self.suite_log.path}")
        self.suite_log.close_file()
        self._refresh_stats()
        self._sync_controls()

    def _autosave(self) -> None:
        """结束时自动存一份汇总，清了日志也能追溯。"""
        path = Path("output") / f"auto_test_suite_autosave_{datetime.now():%Y%m%d_%H%M%S}.txt"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.last_report.write_txt(path)
            self._log(f"已自动保存汇总: {path}")
        except OSError as e:
            self._log(f"自动保存汇总失败: {e}")

    # ------------------------------------------------------------------ 界面同步
    def _sync_controls(self) -> None:
        """按空闲 / 有勾选 / 运行中切换全部控件。

        没勾选时「开始测试」仍可点（会提示先勾选），但不强调。
        """
        running = self.is_suite_running()
        selected = self.selected_items()
        self.start_btn.setText("运行中" if running else "开始测试")
        self.start_btn.setEnabled(not running)
        self.start_btn.setToolTip("" if selected else "请先勾选至少一个测试项")
        set_button_intent(
            self.start_btn, "busy" if running else ("primary" if selected else "quiet")
        )
        for btn, intent in ((self.skip_btn, "warn"), (self.stop_btn, "danger")):
            btn.setEnabled(running)
            set_button_intent(btn, intent if running else "quiet")
        for widget in (
            self.rounds_spin,
            self.fail_fast_cb,
            self.preset_combo,
            self.select_all_btn,
            self.clear_btn,
        ):
            widget.setEnabled(not running)
        self.tree.set_locked(running)
        self.panel.set_locked(running)
        has_failed = bool(self.last_report and self.last_report.not_passed()) and not running
        self.pick_failed_btn.setEnabled(has_failed)
        set_button_intent(self.pick_failed_btn, "warn" if has_failed else "quiet")
        self.export_btn.setEnabled(self.last_report is not None and not running)
        if self.sn_btn is not None:
            self.sn_btn.setEnabled(not running and not self._reading_sn)
        text = f"已选 {len(selected)}/{len(self.items)} 项"
        if selected:
            total = sum(i.est_sec for i in selected) * self.rounds_spin.value()
            text += f"，预估约 {format_duration_cn(total)}"
        self.count_label.setText(text)

    def _refresh_stats(self) -> None:
        """右上角计数和用时。"""
        tally = Tally.of(self.scheduler.history)
        elapsed = format_duration_cn(self.scheduler.elapsed_sec)
        self.stats_label.setText(f"{tally.text()}，用时 {elapsed}")

    # ------------------------------------------------------------------ 小屏 SN
    def _show_sn(self, hw: str | None, sn: str | None) -> None:
        """刷新小屏硬件版本和 SN。"""
        if self.sn_label is not None:
            self.sn_label.setText(f"小屏硬件版本：{hw or '未读取'}    SN：{sn or '未读取'}")

    def _read_sn(self) -> None:
        """单独读取小屏硬件版本和 SN。"""
        if self.is_suite_running() or self._reading_sn:
            return
        if not self.is_connected():
            QMessageBox.warning(self._root_tab, "提示", "请先连接设备")
            return
        self._reading_sn = True
        self.sn_btn.setText("读取中…")
        self._sync_controls()
        self._log("开始读取 SN 和小屏硬件版本")

        def work() -> None:
            """后台发令并解析回包。"""
            from utils.sn_entry import parse_screen_sn_hw_result

            hw = sn = ""
            error = "没有收到回包"
            try:
                parsed = parse_screen_sn_hw_result(self._send_sync("REQUEST_SN_HWVERSION"))
                if parsed:
                    hw, sn = parsed
                    error = ""
            except Exception as e:
                error = str(e)
            self.parent.schedule_ui(0, lambda: self._on_sn_read(hw, sn, error))

        threading.Thread(target=work, daemon=True, name="ScreenSnHw").start()

    def _on_sn_read(self, hw: str, sn: str, error: str) -> None:
        """主线程：显示读取结果。"""
        if self._shutdown:
            return
        self._reading_sn = False
        self.sn_btn.setText("读取")
        self._sync_controls()
        self._show_sn(hw, sn)
        if error:
            self._log(f"未读到小屏硬件版本和 SN：{error}")
        else:
            self._log(f"小屏版本读取完成：硬件版本 {hw or '—'}，SN {sn or '—'}")

    # ------------------------------------------------------------------ 日志与导出
    def _log(self, message: str) -> None:
        """写日志，任何线程可调。"""
        if self.suite_log is not None:
            self.suite_log.write(message)

    def _clear_log(self) -> None:
        """清空日志显示。"""
        self.suite_log.clear_view()

    def _export_menu(self) -> None:
        """在按钮下方弹出格式菜单。"""
        menu = QMenu(self.export_btn)
        for title, suffix in (("Word 报告", "docx"), ("CSV 步骤明细", "csv"), ("TXT 汇总", "txt")):
            menu.addAction(title).triggered.connect(
                lambda _checked=False, s=suffix: self._export(s)
            )
        menu.exec(self.export_btn.mapToGlobal(self.export_btn.rect().bottomLeft()))
        menu.deleteLater()

    def _export(self, suffix: str) -> None:
        """选路径并导出上次运行的报告。"""
        folder = _OUTPUT_DIR
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            folder = Path.home()
        default = folder / f"auto_test_suite_{datetime.now():%Y%m%d_%H%M%S}.{suffix}"
        path, _ = QFileDialog.getSaveFileName(
            self._root_tab, "导出报告", str(default), f"*.{suffix}"
        )
        if not path:
            return
        writer = {
            "docx": self.last_report.write_docx,
            "csv": self.last_report.write_csv,
            "txt": self.last_report.write_txt,
        }[suffix]
        try:
            writer(path)
        except ImportError:
            QMessageBox.critical(
                self._root_tab, "导出失败", "缺少 python-docx，请执行: pip install python-docx"
            )
        except Exception as e:
            QMessageBox.critical(self._root_tab, "导出失败", str(e))
        else:
            self._log(f"报告已导出: {path}")

    # ------------------------------------------------------------------ 主窗口接口
    def needs_serial_rx(self, rx: bytes) -> bool:
        """串口线程可调用：是否有依赖 RX 分发的项在跑。"""
        if not rx or self._shutdown or self.scheduler is None:
            return False
        ctrls = self.scheduler.controllers
        return any(
            i.spec.needs_rx and getattr(ctrls.get(i.name), "running", False) for i in self.items
        )

    def handle_serial_rx(self, rx: bytes) -> None:
        """把 RX 交给本页的 RFID 分发。"""
        if self.needs_serial_rx(rx):
            self._dispatch.handle_rx(rx)

    def halt_for_serial_disconnect(self) -> None:
        """串口断开：停队并恢复界面；没在跑时只停残留控制器，不输出汇总。"""
        if self.scheduler is None:
            return
        self.scheduler.disconnect_stop()
        self._executor.clear()

    def shutdown(self) -> None:
        """关闭程序：停套件、等线程、关日志。"""
        if self._shutdown:
            return
        self._shutdown = True
        if self._clock is not None:
            self._clock.stop()
        if self.scheduler is not None:
            self.scheduler.shutdown()
            self._executor.clear()
            self._join_workers()
        if self.suite_log is not None:
            self.suite_log.shutdown()
        self._dispatch.clear()

    def _join_workers(self, timeout: float = 5.0) -> None:
        """等后台线程退出，避免关窗后还在写界面。"""
        deadline = time.monotonic() + timeout
        for ctrl in self.scheduler.controllers.values():
            thread = getattr(ctrl, "_thread", None)
            if isinstance(thread, threading.Thread) and thread.is_alive():
                thread.join(max(0.0, deadline - time.monotonic()))
