"""生产测试 → 三轴：XYZ 行程、精度与限位相关产测子页。

由 ``ProductionTestModule`` 注入 executor / 光栅尺。子页首次点开才构建。

- 三模组测试：软限位 XY 撞击、限位反复触发、拉刀循环、G53 绝对重复、限位老化/急停冲击 Gcode 生成（``limit_aging``）
- XYZ 精度：光栅读数与机械坐标对比

控制器完成判定看 ``machstate``，不是「有回包就算过」。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtSerialPort import QSerialPortInfo
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from common.executor import executor_is_connected
from core.controllers import (
    TravelSurveyController,
    XAbsG53RepeatController,
)
from utils.limit_aging import (
    default_filename,
    estimate_vise_time_seconds,
    format_hms,
    generate_a_axis_gcode,
    generate_emergency_impact_gcode,
    generate_limit_aging_gcode,
    generate_vise_gcode,
    generate_xyz_limit_aging_gcode,
    parse_cycles,
    write_gcode_file,
)
from core.limit_trigger_repeat import LimitTriggerRepeatController
from ui.qt_widget_shims import QCheckBox, QLabel, QLineEdit, QPushButton, QtStringVar


class XYZAxisPanel:
    """三轴子 Tab 集合。"""

    def __init__(self, host) -> None:
        """保存宿主并初始化三轴子页。"""
        self.host = host
        self._builders: dict[int, Callable[[QWidget], None]] = {}
        self._tabs: QTabWidget | None = None
        self.soft_limit_xy_start_btn: QPushButton | None = None
        self.soft_limit_xy_stop_btn: QPushButton | None = None
        self.travel_start_btn: QPushButton | None = None
        self.travel_stop_btn: QPushButton | None = None
        self.drawbar_start_btn: QPushButton | None = None
        self.drawbar_stop_btn: QPushButton | None = None
        self._x_abs_stat_labels: list[QLabel] = []

    def build(self, parent: QWidget) -> QTabWidget:
        """创建三轴子 Tab 并延迟构建各页。"""
        tabs = QTabWidget(parent)
        self._tabs = tabs
        for title, builder in (
            ("三模组测试", self._build_module),
            ("XYZ精度", self._build_precision),
        ):
            placeholder = QWidget()
            idx = tabs.addTab(placeholder, title)
            self._builders[idx] = builder
        tabs.currentChanged.connect(self._ensure_built)
        self._ensure_built(tabs.currentIndex())
        return tabs

    def _ensure_built(self, index: int) -> None:
        """首次切换到子页时再构建控件。"""
        if index < 0 or self._tabs is None:
            return
        builder = self._builders.pop(index, None)
        if builder is None:
            return
        page = self._tabs.widget(index)
        if page is None or page.layout() is not None:
            return
        builder(page)

    def halt(self) -> None:
        """预留停止入口，供宿主在切页或退出时调用。"""
        return

    # ----- 三模组测试：老化 Gcode + 行程摸底 + 限位触发 + 软限位 -----

    def _build_module(self, page: QWidget) -> None:
        """创建三模组测试页（老化 Gcode、行程、限位）。"""
        lay = QVBoxLayout(page)
        row = QHBoxLayout()
        self.cycles_var = QtStringVar(value="100")
        row.addWidget(QLabel(page, text="来回次数："))
        row.addWidget(QLineEdit(page, textvariable=self.cycles_var, width=8))
        for label, cmd in (
            ("急停冲击", self._gen_emergency),
            ("普通老化", lambda: self._gen_aging("XYZ")),
            ("X限位", lambda: self._gen_aging("X")),
            ("Y限位", lambda: self._gen_aging("Y")),
            ("Z限位", lambda: self._gen_aging("Z")),
            ("XYZ限位", self._gen_xyz_limit),
            ("虎钳老化", self._gen_vise),
        ):
            row.addWidget(
                QPushButton(page, text=f"生成{label}Gcode", command=cmd, compact=True)
            )
        row.addStretch()
        lay.addLayout(row)
        extra_row = QHBoxLayout()
        extra_row.addWidget(
            QPushButton(
                page, text="获取虎钳老化大约时间", command=self._get_vise_time, compact=True
            )
        )
        extra_row.addWidget(QLabel(page, text="第四轴老化时间（分钟）"))
        self.a_axis_min_var = QtStringVar(value="10")
        extra_row.addWidget(QLineEdit(page, textvariable=self.a_axis_min_var, width=6))
        extra_row.addWidget(
            QPushButton(
                page, text="生成第四轴老化Gcode", command=self._gen_a_axis, compact=True
            )
        )
        extra_row.addStretch()
        lay.addLayout(extra_row)
        run_row = QHBoxLayout()
        run_row.addWidget(
            QPushButton(page, text="运行Gcode文件", command=self._run_gcode_file)
        )
        run_row.addWidget(QPushButton(page, text="停止Gcode", command=self._stop_gcode))
        run_row.addStretch()
        lay.addLayout(run_row)

        self.travel_tip = QLabel(page, text="")
        self.travel_tip.setWordWrap(True)
        lay.addWidget(self.travel_tip)
        travel_row = QHBoxLayout()
        travel_row.addWidget(QLabel(page, text="行程摸底轴："))
        self.travel_checks: dict[str, QCheckBox] = {}
        for axis in ("X", "Y", "Z"):
            cb = QCheckBox(page, text=axis)
            cb.setChecked(True)
            cb.stateChanged.connect(self._update_travel_tip)
            self.travel_checks[axis] = cb
            travel_row.addWidget(cb)
        travel_row.addWidget(QLabel(page, text="次数："))
        self.travel_repeat_var = QtStringVar(value="1")
        repeat_edit = QLineEdit(page, textvariable=self.travel_repeat_var, width=6)
        repeat_edit.textChanged.connect(self._update_travel_tip)
        travel_row.addWidget(repeat_edit)
        self.travel_start_btn = QPushButton(
            page, text="开始行程摸底", command=self._start_travel
        )
        self.travel_stop_btn = QPushButton(page, text="停止行程摸底", command=self._stop_travel)
        self.travel_stop_btn.setEnabled(False)
        travel_row.addWidget(self.travel_start_btn)
        travel_row.addWidget(self.travel_stop_btn)
        travel_row.addStretch()
        lay.addLayout(travel_row)
        self._update_travel_tip()

        self.limit_tip = QLabel(page, text="")
        self.limit_tip.setWordWrap(True)
        lay.addWidget(self.limit_tip)
        limit_row = QHBoxLayout()
        limit_row.addWidget(QLabel(page, text="限位触发轴："))
        self.limit_checks: dict[str, QCheckBox] = {}
        for axis in ("X", "Y", "Z"):
            cb = QCheckBox(page, text=axis)
            cb.setChecked(True)
            cb.stateChanged.connect(self._update_limit_tip)
            self.limit_checks[axis] = cb
            limit_row.addWidget(cb)
        limit_row.addWidget(QLabel(page, text="每侧次数："))
        self.limit_repeat_var = QtStringVar(value="100")
        limit_edit = QLineEdit(page, textvariable=self.limit_repeat_var, width=6)
        limit_edit.textChanged.connect(self._update_limit_tip)
        limit_row.addWidget(limit_edit)
        self.limit_start_btn = QPushButton(
            page, text="开始限位触发", command=self._start_limit_trigger
        )
        self.limit_stop_btn = QPushButton(
            page, text="停止限位触发", command=self._stop_limit_trigger
        )
        self.limit_stop_btn.setEnabled(False)
        limit_row.addWidget(self.limit_start_btn)
        limit_row.addWidget(self.limit_stop_btn)
        limit_row.addStretch()
        lay.addLayout(limit_row)
        self._update_limit_tip()

        soft_row = QHBoxLayout()
        soft_row.addWidget(QLabel(page, text="XY软限位撞击："))
        self.soft_limit_xy_start_btn = QPushButton(
            page, text="开始XY软限位撞击", command=self._start_soft_limit_xy
        )
        self.soft_limit_xy_stop_btn = QPushButton(
            page, text="停止XY软限位撞击", command=self._stop_soft_limit_xy
        )
        self.soft_limit_xy_stop_btn.setEnabled(False)
        soft_row.addWidget(self.soft_limit_xy_start_btn)
        soft_row.addWidget(self.soft_limit_xy_stop_btn)
        soft_row.addStretch()
        lay.addLayout(soft_row)

        drawbar_row = QHBoxLayout()
        drawbar_row.addWidget(QLabel(page, text="拉刀主轴松紧："))
        self.drawbar_start_btn = QPushButton(
            page, text="提示松紧主轴50次", command=self._start_drawbar_cycle, compact=True
        )
        self.drawbar_stop_btn = QPushButton(
            page, text="停止松紧主轴测试", command=self._stop_drawbar_cycle, compact=True
        )
        self.drawbar_stop_btn.setEnabled(False)
        drawbar_row.addWidget(self.drawbar_start_btn)
        drawbar_row.addWidget(self.drawbar_stop_btn)
        drawbar_row.addStretch()
        lay.addLayout(drawbar_row)
        lay.addStretch()

    def _gen_aging(self, axis: str) -> None:
        """生成指定轴的限位老化 Gcode。"""
        cycles = parse_cycles(self.cycles_var.get())
        if cycles is None:
            QMessageBox.warning(self.host.parent, "提示", "来回次数须为正整数")
            return
        try:
            lines = generate_limit_aging_gcode(axis, cycles)
        except ValueError as exc:
            QMessageBox.warning(self.host.parent, "提示", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(
            self.host.parent, "保存 G-code", default_filename(axis), "Text (*.txt)"
        )
        if not path:
            return
        out = write_gcode_file(Path(path), lines)
        self.host._append_log(f"已生成 {axis} G-code: {out}")

    def _gen_xyz_limit(self) -> None:
        """生成 XYZ 限位老化 Gcode。"""
        cycles = parse_cycles(self.cycles_var.get())
        if cycles is None:
            QMessageBox.warning(self.host.parent, "提示", "来回次数须为正整数")
            return
        try:
            lines = generate_xyz_limit_aging_gcode(cycles)
        except ValueError as exc:
            QMessageBox.warning(self.host.parent, "提示", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(
            self.host.parent, "保存 G-code", default_filename("XYZ轴限位"), "Text (*.txt)"
        )
        if not path:
            return
        out = write_gcode_file(Path(path), lines)
        self.host._append_log(f"已生成 XYZ限位 G-code: {out}")

    def _gen_emergency(self) -> None:
        """生成急停冲击 Gcode。"""
        cycles = parse_cycles(self.cycles_var.get())
        if cycles is None:
            QMessageBox.warning(self.host.parent, "提示", "来回次数须为正整数")
            return
        lines = generate_emergency_impact_gcode(cycles)
        path, _ = QFileDialog.getSaveFileName(
            self.host.parent, "保存急停冲击 G-code", "急停冲击Gcode.txt", "Text (*.txt)"
        )
        if not path:
            return
        out = write_gcode_file(Path(path), lines)
        self.host._append_log(f"已生成急停冲击 G-code: {out}")

    def _gen_vise(self) -> None:
        """生成虎钳老化 Gcode。"""
        cycles = parse_cycles(self.cycles_var.get())
        if cycles is None:
            QMessageBox.warning(self.host.parent, "提示", "来回次数须为正整数")
            return
        try:
            lines = generate_vise_gcode(cycles)
        except ValueError as exc:
            QMessageBox.warning(self.host.parent, "提示", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(
            self.host.parent, "保存虎钳老化 G-code", default_filename("VISE"), "Text (*.txt)"
        )
        if not path:
            return
        out = write_gcode_file(Path(path), lines)
        self.host._append_log(f"已生成虎钳老化 G-code: {out}，来回 {cycles} 次")

    def _get_vise_time(self) -> None:
        """估算并显示虎钳老化时长。"""
        cycles = parse_cycles(self.cycles_var.get())
        if cycles is None:
            QMessageBox.warning(self.host.parent, "提示", "来回次数须为正整数")
            return
        seconds = estimate_vise_time_seconds(cycles)
        text = format_hms(seconds)
        self.host._append_log(f"虎钳老化大约时间：{text}（{cycles} 个来回）")
        QMessageBox.information(self.host.parent, "虎钳老化时间", f"{text}\n来回 {cycles} 次")

    def _gen_a_axis(self) -> None:
        """生成第四轴老化 Gcode。"""
        try:
            minutes = float((self.a_axis_min_var.get() or "").strip())
        except ValueError:
            QMessageBox.warning(self.host.parent, "提示", "第四轴老化时间必须是数字")
            return
        if minutes <= 0:
            QMessageBox.warning(self.host.parent, "提示", "第四轴老化时间必须大于 0")
            return
        lines = generate_a_axis_gcode(minutes)
        path, _ = QFileDialog.getSaveFileName(
            self.host.parent, "保存第四轴老化 G-code", default_filename("A"), "Text (*.txt)"
        )
        if not path:
            return
        out = write_gcode_file(Path(path), lines)
        self.host._append_log(f"已生成第四轴老化 G-code: {out}（{minutes:g} 分钟）")

    def _start_drawbar_cycle(self) -> None:
        """启动拉刀主轴循环测试。"""
        ctrl = self.host._controllers.get("drawbar")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "松紧主轴控制器未初始化")
            return
        if not executor_is_connected(self.host._executor):
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        if ctrl.running:
            return
        self.drawbar_start_btn.setEnabled(False)
        self.drawbar_stop_btn.setEnabled(True)
        self.host._start_poll()
        ctrl.start(50)

    def _stop_drawbar_cycle(self) -> None:
        """停止拉刀主轴循环测试。"""
        ctrl = self.host._controllers.get("drawbar")
        if ctrl is not None and ctrl.running:
            ctrl.stop()
        if getattr(self, "drawbar_start_btn", None) is not None:
            self.drawbar_start_btn.setEnabled(True)
            self.drawbar_stop_btn.setEnabled(False)

    def on_drawbar_finished(self, result: dict) -> None:
        """拉刀循环结束时恢复按钮并记日志。"""
        if getattr(self, "drawbar_start_btn", None) is not None:
            self.drawbar_start_btn.setEnabled(True)
            self.drawbar_stop_btn.setEnabled(False)
        self.host._append_log(
            f"拉刀主轴松紧测试完成：{result.get('result')} "
            f"{result.get('completed')}/{result.get('total')}"
        )

    def _run_gcode_file(self) -> None:
        """选择并下发 Gcode 文件。"""
        if not executor_is_connected(self.host._executor):
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        path, _ = QFileDialog.getOpenFileName(
            self.host.parent,
            "选择 G-code",
            "",
            "G-code (*.txt *.nc *.gcode *.tap);;All Files (*)",
        )
        if not path:
            return
        lines = [
            ln.strip()
            for ln in Path(path).read_text(encoding="utf-8", errors="ignore").splitlines()
            if ln.strip() and not ln.strip().startswith(";")
        ]
        if not lines:
            return
        self.host._gcode_running = True
        self.host._start_poll()
        self.host._executor.clear()
        self.host._executor.enqueue_list(lines)
        self.host._append_log(f"开始运行 G-code: {path} ({len(lines)} 行)")

        def _watch():
            """监视 Gcode 运行结束后停止轮询。"""
            if self.host._shutdown or self.host._executor is None or not self.host._gcode_running:
                return
            if not self.host._executor.waiting and not self.host._executor.queue:
                self.host._gcode_running = False
                self.host._append_log("G-code 运行完成")
                if not self.host._any_test_running():
                    self.host._stop_poll()
                return
            QTimer.singleShot(500, self.host._timer_parent(), _watch)

        QTimer.singleShot(500, self.host._timer_parent(), _watch)

    def _stop_gcode(self) -> None:
        """停止正在运行的 Gcode。"""
        self.host._gcode_running = False
        if self.host._executor is not None:
            self.host._executor.clear()
        self.host.send_command_async(bytes([0x85]))
        if self.host._client is not None:
            self.host._client.send_text("$X")
        self.host._append_log("G-code 已停止")

    def _start_soft_limit_xy(self) -> None:
        """启动软限位 XY 撞击测试。"""
        ctrl = self.host._controllers.get("soft_limit_xy")
        if ctrl is None:
            return
        if ctrl.running:
            self.host._append_log("XY 软限位撞击测试正在进行中")
            return
        if not executor_is_connected(self.host._executor):
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        if self.soft_limit_xy_start_btn is not None:
            self.soft_limit_xy_start_btn.setEnabled(False)
        if self.soft_limit_xy_stop_btn is not None:
            self.soft_limit_xy_stop_btn.setEnabled(True)
        self.host._start_poll()
        ctrl.start()

    def _stop_soft_limit_xy(self) -> None:
        """停止软限位 XY 撞击测试。"""
        ctrl = self.host._controllers.get("soft_limit_xy")
        if ctrl is not None and ctrl.running:
            ctrl.stop()
        else:
            self.on_soft_limit_xy_finished()

    def on_soft_limit_xy_finished(self) -> None:
        """软限位测试结束时恢复按钮。"""
        if self.soft_limit_xy_start_btn is not None:
            self.soft_limit_xy_start_btn.setEnabled(True)
        if self.soft_limit_xy_stop_btn is not None:
            self.soft_limit_xy_stop_btn.setEnabled(False)
        if not self.host._any_test_running():
            self.host._stop_poll()

    @staticmethod
    def _parse_repeat(var: QtStringVar) -> int | None:
        """解析重复次数，非法则返回 None。"""
        text = var.get().strip()
        if not text:
            return 1
        try:
            n = int(text)
        except ValueError:
            return None
        return n if n >= 1 else None

    def _selected_travel_axes(self) -> list[str]:
        """返回已勾选的行程摸底轴。"""
        return [a for a, cb in self.travel_checks.items() if cb.isChecked()]

    def _update_travel_tip(self, *_args) -> None:
        """刷新行程摸底提示文本。"""
        axes = self._selected_travel_axes()
        if not axes:
            self.travel_tip.setText("请至少勾选一根轴。")
            return
        repeat = self._parse_repeat(self.travel_repeat_var)
        if repeat is None:
            self.travel_tip.setText("测试次数须为不小于 1 的整数。")
            return
        rules = []
        for axis in axes:
            op, limit = TravelSurveyController.CRITERIA[axis]
            rules.append(f"{axis}≥{limit:g}mm" if op == "ge" else f"{axis}>{limit:g}mm")
        self.travel_tip.setText(
            f"行程摸底共 {repeat} 次；每次回零后以 F50 测 {'/'.join(axes)}；要求 {'，'.join(rules)}。"
        )

    def _start_travel(self) -> None:
        """启动行程摸底测试。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        axes = self._selected_travel_axes()
        repeat = self._parse_repeat(self.travel_repeat_var)
        if not axes or repeat is None:
            QMessageBox.warning(self.host.parent, "提示", "请检查轴选择与测试次数")
            return
        self.travel_start_btn.setEnabled(False)
        self.travel_stop_btn.setEnabled(True)
        self.host._start_poll()
        self.host._controllers["travel"].start(axes=axes, repeat_count=repeat)

    def _stop_travel(self) -> None:
        """停止行程摸底测试。"""
        self.host._controllers["travel"].stop()
        self.travel_start_btn.setEnabled(True)
        self.travel_stop_btn.setEnabled(False)
        if not self.host._any_test_running():
            self.host._stop_poll()

    def on_travel_finished(self, result: dict) -> None:
        """行程摸底结束时恢复按钮并记结果。"""
        if self.travel_start_btn is not None:
            self.travel_start_btn.setEnabled(True)
        if self.travel_stop_btn is not None:
            self.travel_stop_btn.setEnabled(False)
        self.host._append_log(f"行程摸底结果: {result.get('result')}")
        if not self.host._any_test_running():
            self.host._stop_poll()

    def _selected_limit_axes(self) -> list[str]:
        """返回已勾选的限位触发轴。"""
        return [a for a, cb in self.limit_checks.items() if cb.isChecked()]

    def _update_limit_tip(self, *_args) -> None:
        """刷新限位触发提示文本。"""
        axes = self._selected_limit_axes()
        if not axes:
            self.limit_tip.setText("请至少勾选一根轴。")
            return
        repeat = self._parse_repeat(self.limit_repeat_var)
        if repeat is None:
            self.limit_tip.setText("每侧次数须为不小于 1 的整数。")
            return
        tol = LimitTriggerRepeatController.TOLERANCE_MM
        self.limit_tip.setText(
            f"限位触发：回零后以 F50 触发 {'/'.join(axes)} 两侧；"
            f"每侧 {repeat} 次；同侧坐标极差 ≤ {tol:.2f} mm 判定 OK。"
        )

    def _start_limit_trigger(self) -> None:
        """启动限位反复触发测试。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        axes = self._selected_limit_axes()
        repeat = self._parse_repeat(self.limit_repeat_var)
        if not axes or repeat is None:
            QMessageBox.warning(self.host.parent, "提示", "请检查轴选择与每侧次数")
            return
        self.limit_start_btn.setEnabled(False)
        self.limit_stop_btn.setEnabled(True)
        self.host._start_poll()
        self.host._controllers["limit_trigger"].start(axes=axes, repeat_count=repeat)

    def _stop_limit_trigger(self) -> None:
        """停止限位反复触发测试。"""
        self.host._controllers["limit_trigger"].stop()
        self.limit_start_btn.setEnabled(True)
        self.limit_stop_btn.setEnabled(False)
        if not self.host._any_test_running():
            self.host._stop_poll()

    def on_limit_trigger_finished(self, result: dict) -> None:
        """限位触发结束时恢复按钮并记结果。"""
        if self.limit_start_btn is not None:
            self.limit_start_btn.setEnabled(True)
        if self.limit_stop_btn is not None:
            self.limit_stop_btn.setEnabled(False)
        self.host._append_log(f"限位触发结果: {result.get('result')}")
        if not self.host._any_test_running():
            self.host._stop_poll()

    def _refresh_grating_ports(self) -> None:
        """刷新光栅尺串口列表，供 XYZ 精度对照读数。"""
        if not hasattr(self, "grating_port"):
            return
        self.grating_port.clear()
        for info in QSerialPortInfo.availablePorts():
            self.grating_port.addItem(info.portName())

    def _open_grating(self) -> None:
        """打开所选光栅尺串口，供 XYZ 精度对照读数。"""
        port = self.grating_port.currentText()
        if not port:
            return
        try:
            self.host._grating.open(port)
            self.grating_status.setText(f"已连接 {port}")
            self.host._append_log(f"光栅尺已打开串口 {port}")
        except RuntimeError as exc:
            QMessageBox.warning(self.host.parent, "提示", str(exc))

    def _close_grating(self) -> None:
        """关闭光栅尺串口。"""
        self.host._grating.close()
        if hasattr(self, "grating_status"):
            self.grating_status.setText("未连接")
        self.host._append_log("光栅尺已关闭")

    # ----- XYZ精度 -----

    def _build_precision(self, page: QWidget) -> None:
        """创建 XYZ 精度测试页。"""
        lay = QVBoxLayout(page)
        hint = QLabel(
            page,
            text=(
                "G53 单轴行程：X/Y 表头 0～200（步距 25）；Z 表头 0～100。"
                "5 个来回共 10 行；结束后下方显示负向/正向各四项统计（mm）。"
                "请先在本页打开光栅尺串口。"
            ),
        )
        hint.setWordWrap(True)
        lay.addWidget(hint)
        port_row = QHBoxLayout()
        self.grating_port = QComboBox(page)
        self._refresh_grating_ports()
        self.grating_status = QLabel(page, text="未连接")
        port_row.addWidget(QLabel(page, text="光栅尺"))
        port_row.addWidget(self.grating_port)
        port_row.addWidget(
            QPushButton(page, text="刷新", command=self._refresh_grating_ports, compact=True)
        )
        port_row.addWidget(
            QPushButton(page, text="打开", command=self._open_grating, compact=True)
        )
        port_row.addWidget(
            QPushButton(page, text="关闭", command=self._close_grating, compact=True)
        )
        port_row.addWidget(self.grating_status)
        port_row.addStretch()
        lay.addLayout(port_row)
        ctrl_row = QHBoxLayout()
        self.precision_axis = QComboBox(page)
        self.precision_axis.addItems(["X", "Y", "Z"])
        self.precision_feed = QComboBox(page)
        self.precision_feed.addItems(["500", "1500", "3000"])
        self.precision_feed.setCurrentText("1500")
        ctrl_row.addWidget(QLabel(page, text="轴"))
        ctrl_row.addWidget(self.precision_axis)
        ctrl_row.addWidget(QLabel(page, text="F"))
        ctrl_row.addWidget(self.precision_feed)
        ctrl_row.addWidget(
            QPushButton(page, text="开始 G53 行程（5 来回）", command=self._start_xabs, compact=True)
        )
        ctrl_row.addStretch()
        lay.addLayout(ctrl_row)
        self.precision_table = QTableWidget(page)
        lay.addWidget(self.precision_table, 1)
        stat_row = QHBoxLayout()
        minus_col = QVBoxLayout()
        plus_col = QVBoxLayout()
        self._x_abs_stat_labels = []
        for spec in XAbsG53RepeatController.STAT_SUMMARY_SPECS:
            dk, _mk, dcn, mcn = spec
            lab = QLabel(page, text=f"{dcn} {mcn}（mm）：—")
            self._x_abs_stat_labels.append(lab)
            if dk == "minus":
                minus_col.addWidget(lab)
            else:
                plus_col.addWidget(lab)
        stat_row.addLayout(minus_col, 1)
        stat_row.addLayout(plus_col, 1)
        lay.addLayout(stat_row)
        self._reset_xabs_stat_labels()

    def _start_xabs(self) -> None:
        """启动 G53 绝对坐标重复精度测试。"""
        if not self.host._grating.is_open():
            QMessageBox.warning(self.host.parent, "提示", "请先打开光栅尺串口")
            return
        axis = self.precision_axis.currentText()
        feed = float(self.precision_feed.currentText())
        self._reset_xabs_stat_labels()
        self._init_table(
            self.precision_table,
            XAbsG53RepeatController.TOTAL_ROWS,
            XAbsG53RepeatController.ROW_LABELS,
            XAbsG53RepeatController.steps_for_axis(axis),
        )
        self.host._start_poll()
        self.host._controllers["xabs"].start(axis=axis, feed_mm_min=feed)

    @staticmethod
    def _init_table(table: QTableWidget, rows, row_labels, steps) -> None:
        """按行标签与步距初始化结果表。"""
        steps = tuple(steps)
        table.setRowCount(rows)
        table.setColumnCount(len(steps))
        table.setVerticalHeaderLabels(list(row_labels))
        table.setHorizontalHeaderLabels([str(s) for s in steps])
        for r in range(rows):
            for c in range(len(steps)):
                table.setItem(r, c, QTableWidgetItem(""))

    def fill_precision_cell(self, row: int, col: int, value: float) -> None:
        """把精度测量值填入表格。"""
        if not hasattr(self, "precision_table"):
            return
        self._fill_cell(self.precision_table, row, col, value, 4)

    @staticmethod
    def _fill_cell(table: QTableWidget, row: int, col: int, value: float, digits: int) -> None:
        """按指定小数位写入表格单元格。"""
        item = table.item(row, col)
        if item is None:
            item = QTableWidgetItem("")
            table.setItem(row, col, item)
        item.setText(f"{value:.{digits}f}")

    def _reset_xabs_stat_labels(self) -> None:
        """清空精度统计标签。"""
        for lab, spec in zip(
            self._x_abs_stat_labels, XAbsG53RepeatController.STAT_SUMMARY_SPECS, strict=True
        ):
            _dk, _mk, dcn, mcn = spec
            lab.setText(f"{dcn} {mcn}（mm）：—")

    def on_xabs_finished(self, axis, full, stats) -> None:
        """精度测试结束时填写统计并记日志。"""
        table = self.precision_table
        nrows = min(len(full), XAbsG53RepeatController.TOTAL_ROWS)
        for r in range(nrows):
            row = full[r]
            ncols = min(len(row), table.columnCount())
            for c in range(ncols):
                v = row[c]
                txt = "" if v is None else f"{float(v):.4f}"
                item = table.item(r, c)
                if item is None:
                    table.setItem(r, c, QTableWidgetItem(txt))
                else:
                    item.setText(txt)
        for lab, spec in zip(
            self._x_abs_stat_labels, XAbsG53RepeatController.STAT_SUMMARY_SPECS, strict=True
        ):
            dk, mk, dcn, mcn = spec
            block = stats.get(dk) or {}
            v = block.get(mk)
            lab.setText(f"{dcn} {mcn}（mm）：{XAbsG53RepeatController.format_stat_mm(v)}")
        self.host._append_log(f"{axis} G53重复精度完成: {stats}")
        if not self.host._any_test_running():
            self.host._stop_poll()
