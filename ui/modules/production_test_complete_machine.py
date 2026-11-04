"""生产测试 → 整机：整机级功能点检（轴运行、主轴、探针/激光、摄像头）。

由 ``ProductionTestModule`` 注入发送与日志。子页首次点开才构建。

固件版本与小屏 SN 在主窗口顶层「固件版本」页，不在本页。

- XYZ 触发运行 / 主轴运行：点动或循环，看状态是否跟上
- 探针/激光：实时字节 0xB4/0xB5 开关测距激光，对照 LD
- 摄像头：仅小屏 gRPC，预览 TOPVIEW / OVERALL JPEG

本页是产线整机点检，不是原理回归套件。
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap, QTransform
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QRadioButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from common.state import machstate
from ui.qt_widget_shims import QLineEdit, QPushButton, QtStringVar

# 与独立产测 auto_test3 一致：实时通道打开/关闭测距激光
LASER_ON_BYTE = 0xB4
LASER_OFF_BYTE = 0xB5


class _CameraFrameHub(QObject):
    """把后台 gRPC 图像帧抛回 UI 线程。"""

    frame = Signal(str, bytes)  # kind, jpeg
    note = Signal(str)


class CompleteMachinePanel:
    """整机子 Tab：XYZ/主轴/外设开关等，由 ProductionTestModule 注入发送接口。"""

    def __init__(self, host) -> None:
        """保存宿主并初始化整机子页与摄像头状态。"""
        self.host = host
        self._tab_builders: dict[int, Callable[[QWidget], None]] = {}
        self._tabs: QTabWidget | None = None
        self._camera_hub = _CameraFrameHub()
        self._camera_hub.frame.connect(
            self._on_camera_frame,
            Qt.ConnectionType.QueuedConnection,
        )
        self._camera_hub.note.connect(
            self._on_camera_stream_note,
            Qt.ConnectionType.QueuedConnection,
        )
        self._camera_stream_note = ""
        self._topview_label: QLabel | None = None
        self._overall_label: QLabel | None = None
        self._camera_status: dict[str, QLabel] = {}
        self._camera_busy: set[str] = set()
        self._platform_height: float | None = None
        self._ensure_camera_callback()

    def build(self, parent: QWidget) -> QTabWidget:
        """创建整机子 Tab 并延迟构建各页。"""
        tabs = QTabWidget(parent)
        tabs.setDocumentMode(True)
        tabs.setUsesScrollButtons(True)
        tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self._tabs = tabs
        for title, builder in (
            ("XYZ轴触发运行", self._build_xyz_run),
            ("主轴运行", self._build_spindle_run),
            ("探针/激光", self._build_spindle_probe),
            ("摄像头", self._build_cameras),
        ):
            page = QWidget()
            idx = tabs.addTab(page, title)
            self._tab_builders[idx] = builder
        tabs.currentChanged.connect(self._ensure_built)
        self._ensure_built(tabs.currentIndex())
        return tabs

    def halt(self) -> None:
        """整机页当前没有需要停下的定时动作。"""
        return

    def _ensure_built(self, index: int) -> None:
        """首次切换到子页时再构建控件。"""
        builder = self._tab_builders.pop(index, None)
        if builder is None:
            return
        page = self._tabs.widget(index) if self._tabs else None
        if page is None or page.layout() is not None:
            return
        builder(page)
        lay = page.layout()
        if lay is not None:
            lay.setContentsMargins(8, 8, 8, 8)
            lay.setSpacing(8)
            lay.setAlignment(Qt.AlignmentFlag.AlignTop)

    # ----- helpers -----

    def _send(self, cmd: str) -> None:
        """发送文本指令并写入整机日志。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        if self.host._client is not None:
            self.host._client.send_text(cmd)
        else:
            self.host.send_command_async(cmd)
        self.host._append_log(f"整机发送: {cmd}")

    def _send_realtime(self, hx: int) -> None:
        """发送单字节实时指令。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self.host.send_command_async(bytes([hx & 0xFF]))
        self.host._append_log(f"整机实时: 0x{hx:02X}")

    def _btn_row(self, page: QWidget, items: list[tuple[str, str]]) -> QHBoxLayout:
        """按文案与指令生成一排发送按钮。"""
        row = QHBoxLayout()
        for text, cmd in items:
            row.addWidget(
                QPushButton(page, text=text, command=lambda c=cmd: self._send(c), compact=True)
            )
        row.addStretch(1)
        return row

    def _tip(self, page: QWidget, text: str, *, danger: bool = False) -> QLabel:
        """创建可换行提示标签，可选标红。"""
        lab = QLabel(page, text=text)
        lab.setWordWrap(True)
        lab.setObjectName("statusDanger" if danger else "panelHint")
        return lab

    def _card(self, parent: QWidget, title: str) -> tuple[QFrame, QVBoxLayout]:
        """一块贴着内容高度的分区，避免整页被空框撑开。"""
        card = QFrame(parent)
        card.setObjectName("panelCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(8)
        caption = QLabel(title, card)
        caption.setObjectName("panelCardTitle")
        lay.addWidget(caption)
        return card, lay

    def _button_grid(
        self,
        parent: QWidget,
        items: list[tuple[str, Callable[[], None]]],
        *,
        columns: int = 3,
    ) -> QGridLayout:
        """按钮按格子排，不拉成一条横跨整页的空行。"""
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        for index, (text, command) in enumerate(items):
            grid.addWidget(
                QPushButton(parent, text=text, command=command, compact=True),
                index // columns,
                index % columns,
            )
        return grid

    # ----- pages -----

    def _build_xyz_run(self, page: QWidget) -> None:
        """创建 XYZ 回零与撞限位运行页。"""
        lay = QVBoxLayout(page)
        home, home_lay = self._card(page, "回零")
        home_lay.addWidget(
            self._tip(home, "上电后分别做 X/Y/Z 原点归附，按固件逻辑与最大加速度运行。")
        )
        home_lay.addLayout(
            self._button_grid(
                home,
                [
                    ("X轴原点复归", lambda: self._send("$HX")),
                    ("Y轴原点复归", lambda: self._send("$HY")),
                    ("Z轴原点复归", lambda: self._send("$HZ")),
                ],
            )
        )
        lay.addWidget(home)

        def limit_move(x: float = 0, y: float = 0, z: float = 0) -> None:
            """按机台坐标发 G53 限位撞击移动。"""
            self._send(f"G53 G90 G1 X{x:g} Y{y:g} Z{z:g} F5000")

        limits, limit_lay = self._card(page, "撞限位")
        limit_lay.addWidget(self._tip(limits, "前后限位各走一个来回，确认触发后能停下。"))
        limit_lay.addLayout(
            self._button_grid(
                limits,
                [
                    ("X撞左限位", lambda: limit_move(x=-300)),
                    ("X撞右限位", lambda: limit_move(x=50)),
                    ("Y撞前限位", lambda: limit_move(y=50)),
                    ("Y撞后限位", lambda: limit_move(y=-300)),
                    ("Z撞上限位", lambda: limit_move(x=-200, z=50)),
                    ("Z撞下限位", lambda: limit_move(x=-200, z=-200)),
                ],
            )
        )
        lay.addWidget(limits)
        lay.addStretch(1)

    def _build_spindle_run(self, page: QWidget) -> None:
        """创建主轴正反转与调速页。"""
        lay = QVBoxLayout(page)
        card, card_lay = self._card(page, "主轴转动")
        card_lay.addWidget(self._tip(card, "开始前请用手拨动主轴，确认能正常转动。", danger=True))
        speed_row = QHBoxLayout()
        speed_row.addWidget(QLabel(page, text="主轴速度"))
        self.spindle_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.spindle_speed_slider.setRange(0, 18000)
        self.spindle_speed_slider.setSingleStep(100)
        self.spindle_speed_slider.setPageStep(1000)
        self.spindle_speed_slider.setValue(18000)
        self.spindle_speed_label = QLabel(page, text="18000")
        self.spindle_speed_slider.valueChanged.connect(
            lambda v: self.spindle_speed_label.setText(str(v))
        )
        speed_row.addWidget(self.spindle_speed_slider, 1)
        speed_row.addWidget(self.spindle_speed_label)
        card_lay.addLayout(speed_row)

        self.spindle_fwd = QRadioButton("正转", page)
        self.spindle_rev = QRadioButton("反转", page)
        self.spindle_fwd.setChecked(True)
        grp = QButtonGroup(page)
        grp.setExclusive(True)
        grp.addButton(self.spindle_fwd)
        grp.addButton(self.spindle_rev)
        btn_row = QHBoxLayout()
        btn_row.addWidget(self.spindle_fwd)
        btn_row.addWidget(self.spindle_rev)
        btn_row.addWidget(
            QPushButton(page, text="启动", command=self._spindle_start, compact=True)
        )
        btn_row.addWidget(
            QPushButton(page, text="停止转动", command=lambda: self._send("M05"), compact=True)
        )
        btn_row.addStretch(1)
        card_lay.addLayout(btn_row)
        lay.addWidget(card)
        lay.addStretch(1)

    def _spindle_start(self) -> None:
        """按滑条转速发送正转或反转。"""
        speed = int(self.spindle_speed_slider.value())
        if self.spindle_fwd.isChecked():
            self._send(f"M03 S{speed}")
        else:
            self._send(f"M04 S{speed}")

    def _build_spindle_probe(self, page: QWidget) -> None:
        """创建探针分中与激光测距页。"""
        lay = QVBoxLayout(page)
        center, center_lay = self._card(page, "分中")
        center_lay.addWidget(
            self._tip(
                center,
                "固定位置极差 < 0.005mm，随机位置极差 < 0.05mm。"
                "次数大于 1 时会重复整轮，并统计 Z 轴误差。",
            )
        )
        center_lay.addWidget(
            self._tip(center, "先把探针移到物体正上方，长和宽填接近实际的值。", danger=True)
        )
        center_lay.addLayout(
            self._button_grid(
                center,
                [
                    ("探针下移", lambda: self._send("M122")),
                    ("探针上移", lambda: self._send("M121")),
                ],
                columns=2,
            )
        )
        dim = QHBoxLayout()
        dim.addWidget(QLabel(page, text="填写物体的长度"))
        self.probe_len_var = QtStringVar(value="50")
        dim.addWidget(QLineEdit(page, textvariable=self.probe_len_var, width=8))
        dim.addWidget(QLabel(page, text="填写物体的宽度"))
        self.probe_wid_var = QtStringVar(value="50")
        dim.addWidget(QLineEdit(page, textvariable=self.probe_wid_var, width=8))
        dim.addWidget(QLabel(page, text="分中次数"))
        self.probe_repeat = QSpinBox(page)
        self.probe_repeat.setRange(1, 50)
        self.probe_repeat.setValue(5)
        dim.addWidget(self.probe_repeat)
        dim.addStretch(1)
        center_lay.addLayout(dim)
        act = QHBoxLayout()
        act.addWidget(
            QPushButton(
                page,
                text="开始随机位置分中",
                command=lambda: self._start_centering("random"),
                compact=True,
            )
        )
        act.addWidget(
            QPushButton(
                page,
                text="开始固定位置分中",
                command=lambda: self._start_centering("fixed"),
                compact=True,
            )
        )
        act.addWidget(
            QPushButton(
                page,
                text="停止",
                command=self._stop_centering,
                compact=True,
            )
        )
        self.centering_export_btn = QPushButton(
            page, text="导出Excel", command=self._export_centering_excel, compact=True
        )
        self.centering_export_btn.setEnabled(False)
        act.addWidget(self.centering_export_btn)
        act.addStretch(1)
        center_lay.addLayout(act)
        self._last_centering_result: dict = {}
        self.centering_status_label = QLabel(center, text="分中状态：尚未开始")
        self.centering_status_label.setWordWrap(True)
        self.centering_status_label.setObjectName("panelHint")
        center_lay.addWidget(self.centering_status_label)
        self.centering_z_stats_label = QLabel(center, text="Z轴误差统计：—")
        self.centering_z_stats_label.setWordWrap(True)
        self.centering_z_stats_label.setObjectName("panelHint")
        center_lay.addWidget(self.centering_z_stats_label)
        lay.addWidget(center)

        laser_card, laser_lay = self._card(page, "激光测距")
        laser = QHBoxLayout()
        laser.addWidget(
            QPushButton(
                page,
                text="打开激光",
                command=lambda: self._send_realtime(LASER_ON_BYTE),
                compact=True,
            )
        )
        laser.addWidget(
            QPushButton(
                page,
                text="关闭激光",
                command=lambda: self._send_realtime(LASER_OFF_BYTE),
                compact=True,
            )
        )
        laser.addWidget(
            QPushButton(page, text="获取平台高度", command=self._get_platform_height, compact=True)
        )
        self.platform_height_label = QLabel(page, text="—")
        laser.addWidget(self.platform_height_label)
        laser.addWidget(
            QPushButton(page, text="获取物体高度", command=self._get_object_height, compact=True)
        )
        self.object_height_label = QLabel(page, text="—")
        laser.addWidget(self.object_height_label)
        laser.addStretch(1)
        laser_lay.addLayout(laser)
        lay.addWidget(laser_card)
        lay.addStretch(1)

    def _start_centering(self, mode: str = "fixed") -> None:
        """按治具尺寸启动随机或固定分中。"""
        ctrl = self.host._controllers.get("centering")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "分中控制器未就绪")
            return
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        try:
            w = float(self.probe_wid_var.get())
            h = float(self.probe_len_var.get())
        except ValueError:
            QMessageBox.warning(self.host.parent, "提示", "长/宽须为数字")
            return
        self.host._start_poll()
        mode_label = "随机位置" if mode == "random" else "固定位置"
        times = int(self.probe_repeat.value())
        status = getattr(self, "centering_status_label", None)
        if status is not None:
            status.setText(f"分中状态：{mode_label}进行中（计划 {times} 次）…")
        zlab = getattr(self, "centering_z_stats_label", None)
        if zlab is not None:
            zlab.setText("Z轴误差统计：测试中…")
        export_btn = getattr(self, "centering_export_btn", None)
        if export_btn is not None:
            export_btn.setEnabled(False)
        self._last_centering_result = {}
        self.host._append_log(
            f"开始{mode_label}分中：治具 {w:g}×{h:g} mm，次数={times}"
        )
        ctrl.start(w, h, repeat_count=times, mode=mode)

    def _stop_centering(self) -> None:
        """中止当前整机随机/固定位置分中。"""
        ctrl = self.host._controllers.get("centering")
        if ctrl is None:
            QMessageBox.warning(self.host.parent, "提示", "分中控制器未就绪")
            return
        if not getattr(ctrl, "running", False):
            status = getattr(self, "centering_status_label", None)
            if status is not None:
                status.setText("分中状态：当前未在运行")
            self.host._append_log("分中未在运行，无需停止")
            return
        self.host._append_log("正在停止分中…")
        status = getattr(self, "centering_status_label", None)
        if status is not None:
            status.setText("分中状态：正在停止…")
        try:
            ctrl.stop()
        except Exception as exc:
            QMessageBox.warning(self.host.parent, "提示", f"停止分中失败：{exc}")
            self.host._append_log(f"停止分中失败：{exc}")

    def show_centering_result(self, result: dict) -> None:
        """把整机分中结束结果刷到探针页状态行（重点展示 Z 轴误差统计）。"""
        from controllers import format_z_centering_report_lines

        self._last_centering_result = dict(result or {})
        status = getattr(self, "centering_status_label", None)
        zlab = getattr(self, "centering_z_stats_label", None)
        export_btn = getattr(self, "centering_export_btn", None)
        if result.get("stopped"):
            if status is not None:
                status.setText("分中状态：已停止")
            if zlab is not None:
                stopped_stats = result.get("z_stats") or {}
                if stopped_stats.get("values"):
                    self.show_centering_z_stats(stopped_stats)
                else:
                    zlab.setText("Z轴误差统计：已停止")
            if export_btn is not None:
                export_btn.setEnabled(bool((result.get("z_stats") or {}).get("values")))
            return
        mode = result.get("mode") or "fixed"
        mode_label = "随机位置" if mode == "random" else "固定位置"
        limit = result.get("range_limit")
        limit_text = f"<{limit}mm" if limit is not None else "—"
        if status is not None:
            status.setText(
                f"分中状态：{mode_label}结束 → {result.get('result', '—')} "
                f"（极差标准 {limit_text}）"
            )
        z_stats = result.get("z_stats") or {}
        has_z = bool(z_stats.get("values") or [])
        if export_btn is not None:
            export_btn.setEnabled(has_z)
        if zlab is None:
            return
        if not has_z:
            zlab.setText("Z轴误差统计：无上表面慢探数据")
            return
        lines = format_z_centering_report_lines(
            z_stats,
            include_samples=True,
            sample_limit=max(20, len(z_stats.get("values") or [])),
        )
        zlab.setText("\n".join(lines))

    def show_centering_z_stats(self, z_stats: dict) -> None:
        """分中进行中：每测完一次上表面，把逐次 Z 误差刷到上方统计区。"""
        from controllers import format_z_centering_report_lines

        zlab = getattr(self, "centering_z_stats_label", None)
        if zlab is None:
            return
        values = z_stats.get("values") or []
        if not values:
            zlab.setText("Z轴误差统计：测试中…")
            return
        lines = format_z_centering_report_lines(
            z_stats,
            include_samples=True,
            sample_limit=max(20, len(values)),
        )
        zlab.setText("\n".join(lines))

    def _export_centering_excel(self) -> None:
        """把最近一次整机分中的 Z 误差与各面极差导出为 Excel。"""
        from datetime import datetime
        from pathlib import Path

        from PySide6.QtWidgets import QApplication, QFileDialog

        from utils.z_centering_excel import write_machine_centering_excel

        result = dict(getattr(self, "_last_centering_result", None) or {})
        z_stats = result.get("z_stats") or {}
        if not (z_stats.get("values") or z_stats.get("samples")):
            QMessageBox.information(
                self.host.parent,
                "提示",
                "暂无分中数据可导出，请先完成一次随机/固定位置分中",
            )
            return
        default_dir = Path(__file__).resolve().parents[2] / "output"
        try:
            default_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            default_dir = Path.home()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        mode = result.get("mode") or "fixed"
        prefix = "centering_random" if mode == "random" else "centering_fixed"
        path, _ = QFileDialog.getSaveFileName(
            self.host.parent,
            "导出整机分中误差",
            str(default_dir / f"{prefix}_{stamp}.xlsx"),
            "Excel (*.xlsx)",
        )
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            written = write_machine_centering_excel(path, result)
        except Exception as exc:
            QMessageBox.critical(self.host.parent, "导出失败", str(exc))
            self.host._append_log(f"整机分中 Excel 导出失败: {exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.host._append_log(f"整机分中误差已导出: {written}")
        QMessageBox.information(self.host.parent, "成功", f"Excel 已导出:\n{written}")

    def _refresh_laser_then(self, callback) -> None:
        """先发 ? 再延时回调当前激光测距。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self.host.send_command_async("?", log_level="INFO", quick_debug_ui=False, clear_result=False)

        def _read() -> None:
            """读取当前激光测距并交给回调。"""
            callback(float(machstate.laser_ranging_value))

        QTimer.singleShot(350, _read)

    def _get_platform_height(self) -> None:
        """读取并记录平台激光高度。"""
        def on_value(ld: float) -> None:
            """保存平台高度并刷新标签。"""
            self._platform_height = ld
            self.platform_height_label.setText(f"{ld:.1f}")
            self.host._append_log(f"平台高度(激光测距): {ld:.3f} mm")

        self._refresh_laser_then(on_value)

    def _get_object_height(self) -> None:
        """用平台高度减去测距得到物体高度。"""
        if self._platform_height is None:
            QMessageBox.warning(self.host.parent, "提示", "请先获取平台高度")
            return

        def on_value(ld: float) -> None:
            """计算物体高度并刷新标签。"""
            height = float(self._platform_height) - ld
            self.object_height_label.setText(f"{height:.1f}")
            self.host._append_log(
                f"物体高度: {height:.3f} mm（平台 {self._platform_height:.3f} − 测距 {ld:.3f}）"
            )

        self._refresh_laser_then(on_value)

    def _build_cameras(self, page: QWidget) -> None:
        """创建分中与监控摄像头预览页。"""
        lay = QHBoxLayout(page)
        left = QWidget(page)
        right = QWidget(page)
        self._build_spindle_camera(left)
        self._build_monitor_camera(right)
        lay.addWidget(left, 1)
        lay.addWidget(right, 1)

    def _build_spindle_camera(self, page: QWidget) -> None:
        """创建分中摄像头预览区。"""
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "分中摄像头（TOPVIEW）：需「小屏连接 (gRPC)」。"
                "打开后本页显示预览；TOPVIEW 画面会旋转 -90° 以匹配安装方向。",
            )
        )
        status = QLabel(page, text="状态：未打开")
        self._camera_status["TOPVIEW"] = status
        lay.addWidget(status)
        preview = QLabel(page)
        preview.setMinimumSize(QSize(480, 300))
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setStyleSheet("background:#1a1a1a; color:#aaa; border:1px solid #444;")
        preview.setText("预览区（打开后显示）")
        self._topview_label = preview
        lay.addWidget(preview, 1)
        lay.addLayout(
            self._btn_row_cmds(
                page,
                [
                    ("打开分中摄像头", lambda: self._open_camera("TOPVIEW")),
                    ("关闭分中摄像头", lambda: self._close_camera("TOPVIEW")),
                ],
            )
        )

    def _build_monitor_camera(self, page: QWidget) -> None:
        """创建监控摄像头预览区。"""
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "监控摄像头（OVERALL）：需「小屏连接 (gRPC)」。打开后本页显示预览。",
            )
        )
        status = QLabel(page, text="状态：未打开")
        self._camera_status["OVERALL"] = status
        lay.addWidget(status)
        preview = QLabel(page)
        preview.setMinimumSize(QSize(480, 300))
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setStyleSheet("background:#1a1a1a; color:#aaa; border:1px solid #444;")
        preview.setText("预览区（打开后显示）")
        self._overall_label = preview
        lay.addWidget(preview, 1)
        lay.addLayout(
            self._btn_row_cmds(
                page,
                [
                    ("打开摄像头", lambda: self._open_camera("OVERALL")),
                    ("关闭摄像头", lambda: self._close_camera("OVERALL")),
                ],
            )
        )

    def _btn_row_cmds(
        self, page: QWidget, items: list[tuple[str, Callable[[], None]]]
    ) -> QHBoxLayout:
        """按文案与回调生成一排按钮。"""
        row = QHBoxLayout()
        for text, cmd in items:
            row.addWidget(QPushButton(page, text=text, command=cmd, compact=True))
        row.addStretch(1)
        return row

    def _serial_comm(self):
        """取主窗口串口通信对象。"""
        parent = getattr(self.host, "parent", None)
        return getattr(parent, "serial_comm", None)

    def _ensure_camera_callback(self) -> None:
        """把 gRPC 图像帧接到 UI 信号。"""
        sc = self._serial_comm()
        if sc is None:
            return
        sc.set_camera_frame_callback(
            lambda kind, jpeg: self._camera_hub.frame.emit(kind, jpeg)
        )
        note_cb = getattr(sc, "set_camera_stream_note_callback", None)
        if callable(note_cb):
            note_cb(lambda text: self._camera_hub.note.emit(text))

    def _set_camera_status(self, kind: str, text: str) -> None:
        """更新指定摄像头状态文本。"""
        lab = self._camera_status.get(kind)
        if lab is not None:
            lab.setText(text)

    def _open_camera(self, kind: str) -> None:
        """后台打开指定摄像头并更新预览。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self._ensure_camera_callback()
        sc = self._serial_comm()
        if sc is None:
            QMessageBox.warning(self.host.parent, "提示", "串口模块不可用")
            return
        if kind in self._camera_busy:
            return
        self._camera_busy.add(kind)
        self._camera_stream_note = ""
        self._set_camera_status(kind, "状态：正在打开…")

        def worker() -> None:
            """在后台线程打开摄像头。"""
            ok, msg = sc.open_camera(kind)

            def finish() -> None:
                """回 UI 线程刷新打开结果与预览。"""
                self._camera_busy.discard(kind)
                self.host._append_log(f"摄像头 {kind}: {msg}")
                label = (
                    self._topview_label
                    if kind == "TOPVIEW"
                    else self._overall_label
                )
                note = self._camera_stream_note
                if note:
                    self._set_camera_status(kind, f"状态：{note}")
                    if label is not None:
                        label.setText(note)
                else:
                    self._set_camera_status(kind, f"状态：{msg}")
                    if ok and label is not None:
                        label.setText("等待图像流…")
                if not ok:
                    QMessageBox.warning(self.host.parent, "提示", msg)
                    return

            self.host.parent.run_on_ui(finish)

        threading.Thread(
            target=worker,
            daemon=True,
            name=f"CameraOpen-{kind}",
        ).start()

    def _close_camera(self, kind: str) -> None:
        """后台关闭指定摄像头。"""
        sc = self._serial_comm()
        if sc is None:
            return
        if kind in self._camera_busy:
            return
        self._camera_busy.add(kind)
        self._set_camera_status(kind, "状态：正在关闭…")

        def worker() -> None:
            """在后台线程关闭摄像头。"""
            ok, msg = sc.close_camera(kind)

            def finish() -> None:
                """回 UI 线程刷新关闭结果并清空预览。"""
                self._camera_busy.discard(kind)
                self._set_camera_status(kind, f"状态：{msg}")
                self.host._append_log(f"摄像头 {kind}: {msg}")
                label = (
                    self._topview_label
                    if kind == "TOPVIEW"
                    else self._overall_label
                )
                if label is not None:
                    label.clear()
                    label.setText("预览区（已关闭）")
                if not ok:
                    QMessageBox.warning(self.host.parent, "提示", msg)

            self.host.parent.run_on_ui(finish)

        threading.Thread(
            target=worker,
            daemon=True,
            name=f"CameraClose-{kind}",
        ).start()

    def _on_camera_stream_note(self, text: str) -> None:
        """图像流中断或解包失败时，改状态行，避免一直停在等待。"""
        self._camera_stream_note = text
        self.host._append_log(f"摄像头: {text}")
        for kind, lab in self._camera_status.items():
            if lab is None:
                continue
            cur = lab.text()
            if not any(
                mark in cur
                for mark in ("等待图像流", "已打开摄像头", "正在打开", "图像流", "解不出")
            ):
                continue
            lab.setText(f"状态：{text}")
            label = self._topview_label if kind == "TOPVIEW" else self._overall_label
            if label is None:
                continue
            pix = label.pixmap()
            if pix is None or pix.isNull():
                label.setText(text)

    def _on_camera_frame(self, kind: str, jpeg: bytes) -> None:
        """把 JPEG 帧显示到对应预览区。"""
        label = self._topview_label if kind == "TOPVIEW" else self._overall_label
        if label is None or not jpeg:
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(jpeg) or pixmap.isNull():
            return
        if kind == "TOPVIEW":
            pixmap = pixmap.transformed(
                QTransform().rotate(-90),
                Qt.TransformationMode.SmoothTransformation,
            )
        scaled = pixmap.scaled(
            label.size() if label.width() > 40 else QSize(580, 350),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        label.setPixmap(scaled)
        self._set_camera_status(kind, f"状态：预览中（{kind}）")
