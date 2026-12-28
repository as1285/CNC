"""生产测试 → Z 轴探针：XY 校准/分中，以及 Z 向反复触发重复性。

由 ``ProductionTestModule`` 注入发送与 ``[PROBE:]`` 分发。

- 探针 XY 校准：给定治具长宽，走自动分中（``CenteringController`` /
  ``SpindleProbeCalibrationController``），算探针相对主轴的 XY 偏差
- Z 轴分中误差：只做上表面双段探测（快探+慢探），多次回到同一机械 Z
  再探，统计逐次偏差/极差/3σ；默认可导出 Excel；极差标准 < 0.005mm
- Z 轴探针持续触发：每轮降下探针、快探、慢探记录、升起；极差 < 0.01mm。也可只做探针重复伸缩

探测结果来自状态流 ``[PROBE:x,y,z,…]``，不是按钮回包。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.controllers import (
    compute_z_centering_stats,
    format_z_centering_report_lines,
    iter_z_centering_sample_rows,
)
from ui.qt_style import tune_spin_box
from ui.qt_widget_shims import QLabel, QLineEdit, QPushButton, QtStringVar
from utils.z_centering_excel import write_z_centering_excel

_Z_TABLE_MAX_ROWS = 200


class ZProbePanel:
    """Z 轴分中误差 + 探针 XY 校准 / 自动分中 / Z 偏差 / 往复触发。"""

    def __init__(self, host) -> None:
        """保存宿主并初始化往复次数与治具尺寸输入。"""
        self.host = host
        self.times_var = QtStringVar(value="20")
        self.jig_len_var = QtStringVar(value="50")
        self.jig_wid_var = QtStringVar(value="50")
        self.cal_len_var = QtStringVar(value="25")
        self.cal_wid_var = QtStringVar(value="25")
        self._z_centering_times: QSpinBox | None = None
        self._z_centering_limit: QDoubleSpinBox | None = None
        self._z_centering_status = None
        self._z_centering_result = None
        self._z_centering_table: QTableWidget | None = None
        self._z_centering_export_btn: QPushButton | None = None
        self._z_centering_stroke_count: QSpinBox | None = None
        self._z_centering_cycle_probe = None
        self._z_centering_last_result: dict = {}
        self._z_table_last_index = 0
        self._z_table_refresh_pending = False

    def build(self, parent: QWidget) -> QWidget:
        """创建探针 XY 校准、Z 分中误差与 Z 向持续触发子页。"""
        tabs = QTabWidget(parent)
        tabs.addTab(self._build_calibrate_page(tabs), "探针XY方向的校准")
        tabs.addTab(self._build_z_error_page(tabs), "Z轴分中误差")
        tabs.addTab(self._build_stress_page(tabs), "Z轴探针持续触发")
        return tabs

    def _build_z_error_page(self, parent: QWidget) -> QWidget:
        """创建仅测 Z 上表面重复分中误差/精度的页面。"""
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        tip = QLabel(
            page,
            text="专门测 Z 轴分中误差/精度：只做上表面双段探测（快探+慢探），不测 XY 四边。"
            "前置：探针下移后移到工件正上方。每轮结束后回到同一机械 Z 再探。"
            "「每次探测伸缩」显示开/关。打开后，每次慢探回到起点，按「伸缩次数」收放探针（一次 = M121 收起 + M122 放下），再探下一次。"
            "总判定看慢探极差，默认标准 < 0.005mm；单次看 |Z−均值| 是否落入半带宽（标准/2）。"
            f"页内表格只显示最近 {_Z_TABLE_MAX_ROWS} 次以免卡死，完整逐次数据请导出 Excel。",
        )
        tip.setWordWrap(True)
        lay.addWidget(tip)
        row = QHBoxLayout()
        row.addWidget(QLabel(page, text="探测次数"))
        times = QSpinBox(page)
        times.setRange(2, 99999)
        times.setValue(10)
        tune_spin_box(times, chars=5)
        self._z_centering_times = times
        row.addWidget(times)
        row.addWidget(QLabel(page, text="极差标准(mm)"))
        limit = QDoubleSpinBox(page)
        limit.setDecimals(4)
        limit.setRange(0.0001, 1.0)
        limit.setSingleStep(0.001)
        limit.setValue(0.005)
        self._z_centering_limit = limit
        row.addWidget(limit)
        row.addWidget(
            QPushButton(
                page,
                text="探针下移(M122)",
                command=lambda: self.host._send_simple("M122"),
                compact=True,
            )
        )
        row.addWidget(
            QPushButton(
                page,
                text="探针上移(M121)",
                command=lambda: self.host._send_simple("M121"),
                compact=True,
            )
        )
        cycle_btn = QPushButton(page, text="每次探测伸缩:关", compact=True)
        cycle_btn.setCheckable(True)
        cycle_btn.setToolTip("点一下切换。开：每次分中回到起点后按伸缩次数收放探针。关：不伸缩。")
        cycle_btn.toggled.connect(self._on_stroke_toggled)
        self._z_centering_cycle_probe = cycle_btn
        row.addWidget(cycle_btn)
        row.addWidget(QLabel(page, text="伸缩次数"))
        stroke = QSpinBox(page)
        stroke.setRange(1, 30)
        stroke.setValue(1)
        tune_spin_box(stroke, chars=3)
        stroke.setToolTip("开关为开时，每次分中后收放探针的次数。一次 = M121 收起 + M122 放下。")
        self._z_centering_stroke_count = stroke
        row.addWidget(stroke)
        row.addWidget(
            QPushButton(page, text="开始Z轴分中", command=self._start_z_centering, compact=True)
        )
        row.addWidget(
            QPushButton(page, text="停止", command=self._stop_z_centering, compact=True)
        )
        export_btn = QPushButton(
            page, text="导出Excel", command=self._export_z_centering_excel, compact=True
        )
        export_btn.setEnabled(False)
        self._z_centering_export_btn = export_btn
        row.addWidget(export_btn)
        row.addStretch()
        lay.addLayout(row)
        self._z_centering_status = QLabel(page, text="尚未开始")
        self._z_centering_status.setWordWrap(True)
        lay.addWidget(self._z_centering_status)
        self._z_centering_result = QLabel(page, text="本次统计：—")
        self._z_centering_result.setWordWrap(True)
        lay.addWidget(self._z_centering_result)
        table = QTableWidget(0, 7, page)
        table.setHorizontalHeaderLabels(
            ("序号", "慢探Z", "Δ均值", "Δ首次", "|Δ均值|", "标记", "单次判定")
        )
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        hdr = table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setStretchLastSection(True)
        for col, width in enumerate((56, 88, 88, 88, 88, 72, 88)):
            table.setColumnWidth(col, width)
        table.setMinimumHeight(180)
        self._z_centering_table = table
        lay.addWidget(table, 1)
        return page

    def _start_z_centering(self) -> None:
        """启动仅 Z 轴的重复分中误差测试。"""
        ctrl = self.host._controllers.get("z_centering")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "Z轴分中控制器未就绪")
            return
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        times = 10 if self._z_centering_times is None else int(self._z_centering_times.value())
        limit = (
            0.005 if self._z_centering_limit is None else float(self._z_centering_limit.value())
        )
        self.show_z_centering_progress("Z轴分中误差测试进行中…")
        self.show_z_centering_result({})
        self.host._start_poll()
        cycle_on = bool(
            self._z_centering_cycle_probe is not None
            and self._z_centering_cycle_probe.isChecked()
        )
        strokes = 0
        if cycle_on and self._z_centering_stroke_count is not None:
            strokes = max(1, int(self._z_centering_stroke_count.value()))
        self.host._append_log(
            "开始Z轴分中误差测试"
            + (f"（每次分中后伸缩 {strokes} 次）" if strokes else "")
        )
        ctrl.start(times, range_limit=limit, stroke_count=strokes)

    def _on_stroke_toggled(self, checked: bool) -> None:
        """按钮文字跟着开关变，避免勾选后看不出当前状态。"""
        btn = getattr(self, "_z_centering_cycle_probe", None)
        if btn is not None:
            btn.setText("每次探测伸缩:开" if checked else "每次探测伸缩:关")
        if checked:
            spin = getattr(self, "_z_centering_stroke_count", None)
            if spin is not None and int(spin.value()) < 1:
                spin.setValue(1)

    def _stop_z_centering(self) -> None:
        """停止 Z 轴分中误差测试。"""
        self.host._append_log("Z轴分中误差测试正在停止")
        ctrl = self.host._controllers.get("z_centering")
        if ctrl is not None and hasattr(ctrl, "stop"):
            ctrl.stop()

    def show_z_centering_progress(self, text: str) -> None:
        """刷新页内进度文案。"""
        label = getattr(self, "_z_centering_status", None)
        if label is not None:
            label.setText(text or "—")

    def show_z_centering_result(self, result: dict) -> None:
        """立刻刷新摘要并点亮导出；表格改到下一拍只追加新行，避免卡死导出。"""
        self._z_centering_last_result = dict(result or {})
        label = getattr(self, "_z_centering_result", None)
        table = getattr(self, "_z_centering_table", None)
        export_btn = getattr(self, "_z_centering_export_btn", None)
        values = list((result or {}).get("values") or [])
        if export_btn is not None:
            export_btn.setEnabled(bool(values))
        if label is not None:
            if not result:
                label.setText("本次统计：—")
            else:
                lines = format_z_centering_report_lines(result, include_samples=False)
                extra = ""
                if len(values) > _Z_TABLE_MAX_ROWS:
                    extra = (
                        f"\n表格仅显示最近{_Z_TABLE_MAX_ROWS}次 / 共{len(values)}次，完整数据请导出 Excel"
                    )
                label.setText(("\n".join(lines) + extra) if lines else "本次统计：—")
        if table is None:
            return
        if not values:
            table.setRowCount(0)
            self._z_table_last_index = 0
            self._z_table_refresh_pending = False
            return
        self._schedule_z_table_refresh()

    def _schedule_z_table_refresh(self) -> None:
        """合并同一事件循环里的多次刷表，避免派发队列把主线程堵死。"""
        if self._z_table_refresh_pending:
            return
        self._z_table_refresh_pending = True
        QTimer.singleShot(0, self._flush_z_centering_table)

    def _fill_z_centering_row(self, table: QTableWidget, row_idx: int, row: dict) -> None:
        """写入表格一行。"""
        keys = (
            ("index", False),
            ("z", True),
            ("delta_mean", True),
            ("delta_first", True),
            ("abs_delta_mean", True),
            ("mark", False),
            ("verdict", False),
        )
        for c, (key, numeric) in enumerate(keys):
            raw = row.get(key)
            if raw is None:
                text = ""
            elif numeric:
                text = f"{float(raw):+.4f}" if key.startswith("delta") else f"{float(raw):.4f}"
            else:
                text = str(raw)
            table.setItem(row_idx, c, QTableWidgetItem(text))

    def _flush_z_centering_table(self) -> None:
        """只追加尚未画出的行，超过上限时丢掉最旧行。"""
        self._z_table_refresh_pending = False
        table = getattr(self, "_z_centering_table", None)
        result = self._z_centering_last_result or {}
        values = list(result.get("values") or [])
        if table is None:
            return
        if not values:
            table.setRowCount(0)
            self._z_table_last_index = 0
            return
        last = int(self._z_table_last_index or 0)
        if len(values) < last:
            table.setRowCount(0)
            last = 0
        new_rows = list(iter_z_centering_sample_rows(result, offset=last))
        if not new_rows:
            self._z_table_last_index = len(values)
            return
        table.setUpdatesEnabled(False)
        try:
            for row in new_rows:
                r = table.rowCount()
                table.insertRow(r)
                self._fill_z_centering_row(table, r, row)
            extra = table.rowCount() - _Z_TABLE_MAX_ROWS
            for _ in range(max(0, extra)):
                table.removeRow(0)
        finally:
            table.setUpdatesEnabled(True)
        self._z_table_last_index = len(values)
        table.scrollToBottom()

    def _current_z_centering_result(self) -> dict:
        """导出优先用控制器里的慢探列表，避免 UI 摘要落后或 samples 为空。"""
        result = dict(self._z_centering_last_result or {})
        ctrl = getattr(self.host, "_controllers", {}).get("z_centering")
        if ctrl is None:
            return result
        ctrl_values = list(getattr(ctrl, "values", None) or [])
        ui_values = list(result.get("values") or [])
        cached = dict(getattr(ctrl, "last_result", None) or {})
        cached_values = list(cached.get("values") or [])
        if len(cached_values) >= max(len(ctrl_values), len(ui_values)) and cached_values:
            return cached
        if len(ctrl_values) > len(ui_values):
            return compute_z_centering_stats(
                ctrl_values,
                float(getattr(ctrl, "range_limit", 0.005) or 0.005),
                expected_count=getattr(ctrl, "total", None),
                final=not bool(getattr(ctrl, "running", False)),
                start_z=getattr(ctrl, "start_z", None),
                include_samples=False,
            )
        return result

    def _export_z_centering_excel(self) -> None:
        """把当前逐次数据与汇总统计导出为 Excel。"""
        result = self._current_z_centering_result()
        if not (result.get("samples") or result.get("values")):
            QMessageBox.information(
                self.host.parent, "提示", "暂无逐次数据可导出，请先跑完或至少采到一次慢探"
            )
            return
        default_dir = Path(__file__).resolve().parents[2] / "output"
        try:
            default_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            default_dir = Path.home()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path, _ = QFileDialog.getSaveFileName(
            self.host.parent,
            "导出Z轴分中误差",
            str(default_dir / f"z_centering_{stamp}.xlsx"),
            "Excel (*.xlsx)",
        )
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            written = write_z_centering_excel(path, result)
        except Exception as exc:
            QMessageBox.critical(self.host.parent, "导出失败", str(exc))
            self.host._append_log(f"Z轴分中 Excel 导出失败: {exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.host._append_log(f"Z轴分中误差已导出: {written}")
        QMessageBox.information(self.host.parent, "成功", f"Excel 已导出:\n{written}")

    def _build_stress_page(self, parent: QWidget) -> QWidget:
        """创建 Z 轴探针往复触发测试页。"""
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        tip = QLabel(
            page,
            text="1. 每次先降下探针，沿 Z 向下快探后再慢探并记录触发值，然后升起探针。"
            "默认来回 20 次；Z轴运行无异响卡顿，丝杆无变形，慢探触发值误差小于0.01mm。"
            "探针重复伸缩会查询探针状态，上移或下移到位后再发下一条。",
        )
        tip.setWordWrap(True)
        lay.addWidget(tip)
        row = QHBoxLayout()
        row.addWidget(QLabel(page, text="设置来回次数（默认20次）"))
        row.addWidget(QLineEdit(page, textvariable=self.times_var, width=6))
        row.addWidget(
            QPushButton(page, text="探针重复伸缩", command=self.start_stroke, compact=True)
        )
        row.addWidget(
            QPushButton(
                page, text="Z轴行程持续触发探针", command=self.start, compact=True
            )
        )
        row.addWidget(
            QPushButton(page, text="停止", command=self.stop, compact=True)
        )
        row.addStretch()
        lay.addLayout(row)
        self._stress_status = QLabel(page, text="尚未开始")
        self._stress_status.setWordWrap(True)
        lay.addWidget(self._stress_status)
        ctrl = self.host._controllers.get("z_probe")
        if ctrl is not None:
            ctrl.progress.connect(self._on_stress_progress)
            ctrl.finished.connect(self._on_stress_finished)
        lay.addStretch()
        return page

    def _build_calibrate_page(self, parent: QWidget) -> QWidget:
        """创建探针 XY 校准、分中与 Z 偏差页。"""
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        tip = QLabel(
            page,
            text="探针XY偏移校准（请使用长度小于30mm的治具）。"
            "先主轴探针分中得到 C1，再 X+56 换左侧探针分中得到 C2，误差 = C1.xy − C2.xy。"
            "设置 Z 偏差会读取 $35 并减去当前工件 Z 后写回。",
        )
        tip.setWordWrap(True)
        lay.addWidget(tip)
        dim = QHBoxLayout()
        dim.addWidget(QLabel(page, text="治具长度"))
        dim.addWidget(QLineEdit(page, textvariable=self.cal_len_var, width=8))
        dim.addWidget(QLabel(page, text="治具宽度"))
        dim.addWidget(QLineEdit(page, textvariable=self.cal_wid_var, width=8))
        dim.addStretch(1)
        lay.addLayout(dim)
        row = QHBoxLayout()
        row.addWidget(
            QPushButton(page, text="探针校准", command=self._calibrate_xy, compact=True)
        )
        row.addWidget(
            QPushButton(page, text="设置Z偏差", command=self._set_z_offset, compact=True)
        )
        row.addWidget(
            QPushButton(page, text="自动分中", command=self._auto_center, compact=True)
        )
        row.addWidget(
            QPushButton(page, text="工件回零", command=self._work_home, compact=True)
        )
        row.addWidget(
            QPushButton(
                page,
                text="下移4mm",
                command=lambda: self.host._send_simple("G91 G0 Z-4"),
                compact=True,
            )
        )
        row.addWidget(
            QPushButton(
                page,
                text="下移6mm",
                command=lambda: self.host._send_simple("G21 G91 G1 Z-6 F100"),
                compact=True,
            )
        )
        row.addStretch()
        lay.addLayout(row)
        auto_dim = QHBoxLayout()
        auto_dim.addWidget(QLabel(page, text="自动分中治具长度"))
        auto_dim.addWidget(QLineEdit(page, textvariable=self.jig_len_var, width=8))
        auto_dim.addWidget(QLabel(page, text="治具宽度"))
        auto_dim.addWidget(QLineEdit(page, textvariable=self.jig_wid_var, width=8))
        auto_dim.addStretch(1)
        lay.addLayout(auto_dim)
        lay.addStretch()
        return page

    def _stress_times(self) -> int | None:
        """读取来回次数；非法时提示并返回 None。"""
        try:
            times = int(self.times_var.get())
        except ValueError:
            times = 20
        if times <= 0:
            QMessageBox.warning(self.host.parent, "提示", "来回次数必须是正整数")
            return None
        return times

    def _on_stress_progress(self, text: str) -> None:
        """往复过程写到页内状态和生产测试日志。"""
        label = getattr(self, "_stress_status", None)
        if label is not None:
            label.setText(str(text))
        self.host._append_log(str(text))

    def _on_stress_finished(self, result: dict) -> None:
        """把极差判定写到页内状态。"""
        label = getattr(self, "_stress_status", None)
        if label is None:
            return
        label.setText(
            f"{result.get('result', '—')}  {result.get('detail', '')}"
        )

    def start_stroke(self) -> None:
        """按来回次数只做探针升起/降下。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        times = self._stress_times()
        if times is None:
            return
        ctrl = self.host._controllers.get("z_probe")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "探针控制器未就绪")
            return
        ctrl.start_stroke(times)
        self.host._start_poll()

    def start(self) -> None:
        """启动 Z 轴行程持续触发：降下、快探、慢探记录、升起。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        times = self._stress_times()
        if times is None:
            return
        ctrl = self.host._controllers.get("z_probe")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "探针控制器未就绪")
            return
        ctrl.start(times)
        self.host._start_poll()

    def stop(self) -> None:
        """停止 Z 轴探针往复测试。"""
        ctrl = self.host._controllers.get("z_probe")
        if ctrl is not None and hasattr(ctrl, "stop"):
            ctrl.stop()
        self.host._append_log("Z轴探针测试正在停止")

    def _fixture_size(self, length_var: QtStringVar, width_var: QtStringVar) -> tuple[float, float] | None:
        """读取并校验治具长宽，非法时提示并返回 None。"""
        try:
            width = float(width_var.get())
            length = float(length_var.get())
        except ValueError:
            QMessageBox.warning(self.host.parent, "提示", "治具长度和宽度必须大于0")
            return None
        if width <= 0 or length <= 0:
            QMessageBox.warning(self.host.parent, "提示", "治具长度和宽度必须大于0")
            return None
        return width, length

    def _auto_center(self) -> None:
        """按治具尺寸启动自动分中。"""
        ctrl = self.host._controllers.get("centering")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "分中控制器未就绪")
            return
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        size = self._fixture_size(self.jig_len_var, self.jig_wid_var)
        if size is None:
            return
        width, length = size
        self.host._start_poll()
        self.host._append_log("自动分中进行中，请稍候")
        ctrl.start(width, length, repeat_count=1, mode="fixed")

    def _calibrate_xy(self) -> None:
        """启动主轴探针相对 XY 偏差校准。"""
        ctrl = self.host._controllers.get("spindle_cal")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "控制器未初始化")
            return
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        size = self._fixture_size(self.cal_len_var, self.cal_wid_var)
        if size is None:
            return
        width, length = size
        self.host._start_poll()
        self.host._append_log("探针校准进行中，请稍候")
        ctrl.start(width, length)

    def _set_z_offset(self) -> None:
        """启动探针 Z 偏差读取与写回。"""
        ctrl = self.host._controllers.get("z_probe_offset")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "控制器未初始化")
            return
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self.host._start_poll()
        self.host._append_log("正在设置探针 Z 偏差，请稍候")
        ctrl.start()

    def _work_home(self) -> None:
        """将工件坐标回零到 G54 原点。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self.host._send_simple("G53 G90 G0 Z-10")
        self.host._send_simple("G54 G90 G0 X0 Y0")
        self.host._send_simple("G54 G90 G0 Z10")
        self.host._append_log("工件回零：G53 Z-10 → G54 X0 Y0 Z10")
