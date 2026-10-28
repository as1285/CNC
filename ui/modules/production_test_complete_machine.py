"""生产测试 → 整机：整机级功能点检（版本、轴运行、主轴、探针/激光、排渣、摄像头等）。

由 ``ProductionTestModule`` 注入发送与日志。子页首次点开才构建。

- 固件版本：发 ``$V``，解析各 MCU 的 ``*-version`` / ``*-hwd``（主控、刀库、副控、
  主轴端板、第四轴、虎钳、手轮）
- XYZ 触发运行 / 主轴运行：点动或循环，看状态是否跟上
- 探针/激光：实时字节 0xB4/0xB5 开关测距激光，对照 LD
- 风扇吹渣喷雾、照明/状态灯、排渣螺杆：对照 MS 位
- 摄像头：仅小屏 gRPC，预览 TOPVIEW / OVERALL JPEG

``handle_rx`` 收版本与 SN 分片。本页是产线整机点检，不是原理回归套件。
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap, QTransform
from PySide6.QtWidgets import (
    QButtonGroup,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton as _QtPushButton,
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
from utils.machine_profile import parse_report_sn_hwversion, parse_version_report

# 与独立产测 auto_test3 一致：实时通道打开/关闭测距激光
LASER_ON_BYTE = 0xB4
LASER_OFF_BYTE = 0xB5

# $V 回包里的模组：固件 *-version + 硬件 *-hwd
_MCU_VERSION_ROWS = (
    ("主控", "main-version", "main-hwd"),
    ("刀库", "magazine_tool-version", "magazine_tool-hwd"),
    ("副控", "vice-version", "vice-hwd"),
    ("主轴端板", "spindle_end-version", "spindle_end-hwd"),
    ("第四轴", "extended-axis-version", "extended-axis-hwd"),
    ("电动虎钳", "extended-vise-version", "extended-vise-hwd"),
    ("手轮", "handwheel-version", "handwheel-hwd"),
)


class _CameraFrameHub(QObject):
    """把后台 gRPC 图像帧抛回 UI 线程。"""

    frame = Signal(str, bytes)  # kind, jpeg
    note = Signal(str)


class CompleteMachinePanel:
    """整机子 Tab：固件/XYZ/主轴/外设开关等，由 ProductionTestModule 注入发送接口。"""

    def __init__(self, host) -> None:
        """保存宿主并初始化整机子页、摄像头与版本等待状态。"""
        self.host = host
        self._tab_builders: dict[int, Callable[[QWidget], None]] = {}
        self._tabs: QTabWidget | None = None
        self._screw_timers: dict[str, QTimer] = {}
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
        self._fan_timer: QTimer | None = None
        self._platform_height: float | None = None
        self._waiting_version = False
        self._waiting_sn = False
        self._version_parts: dict[str, str] = {}
        self._mcu_labels: dict[str, QLabel] = {}
        self._version_settle: QTimer | None = None
        self._ensure_camera_callback()

    def build(self, parent: QWidget) -> QTabWidget:
        """创建整机子 Tab 并延迟构建各页。"""
        tabs = QTabWidget(parent)
        tabs.setUsesScrollButtons(True)
        tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self._tabs = tabs
        for title, builder in (
            ("固件版本", self._build_version),
            ("XYZ轴触发运行", self._build_xyz_run),
            ("主轴运行", self._build_spindle_run),
            ("探针/激光", self._build_spindle_probe),
            ("风扇吹渣喷雾", self._build_fan_slag),
            ("摄像头", self._build_cameras),
            ("照明灯/状态灯", self._build_spindle_light),
            ("排渣系统", self._build_slag_discharge),
        ):
            page = QWidget()
            idx = tabs.addTab(page, title)
            self._tab_builders[idx] = builder
        tabs.currentChanged.connect(self._ensure_built)
        self._ensure_built(tabs.currentIndex())
        return tabs

    def halt(self) -> None:
        """停止风扇/螺杆定时器并取消版本等待。"""
        if self._fan_timer is not None and self._fan_timer.isActive():
            self._fan_timer.stop()
        for timer in self._screw_timers.values():
            if timer.isActive():
                timer.stop()
        self._waiting_version = False
        self._waiting_sn = False
        if self._version_settle is not None:
            self._version_settle.stop()

    def _ensure_built(self, index: int) -> None:
        """首次切换到子页时再构建控件。"""
        builder = self._tab_builders.pop(index, None)
        if builder is None:
            return
        page = self._tabs.widget(index) if self._tabs else None
        if page is None or page.layout() is not None:
            return
        builder(page)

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
        if danger:
            lab.setObjectName("statusDanger")
        return lab

    # ----- pages -----

    def _version_line(self, page: QWidget, text: str) -> QLabel:
        """固件版本页的加粗单行文案，字号与产测软件整机页一致。"""
        lab = QLabel(text, page)
        lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lab.setStyleSheet(
            "QLabel { font-size: 12pt; font-weight: 700; background: transparent; }"
        )
        return lab

    def _version_full_button(self, page: QWidget, text: str, command) -> _QtPushButton:
        """整页宽的查询按钮，贴在版本页底部。"""
        btn = _QtPushButton(text, page)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn.setFixedHeight(36)
        btn.setStyleSheet("QPushButton { min-height: 34px; border-radius: 2px; }")
        btn.clicked.connect(command)
        return btn

    @staticmethod
    def _mcu_line(title: str, fw: str, hw: str) -> str:
        """单行模组版本，对齐产测软件「固件版本 x，硬件版本 y」。"""
        return f"{title}：固件版本 {fw}，硬件版本 {hw}"

    def _build_version(self, page: QWidget) -> None:
        """创建固件版本与 SN 查询页。"""
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 16, 20, 12)
        lay.setSpacing(8)
        self._mcu_labels = {}
        for title, fw_key, hw_key in _MCU_VERSION_ROWS:
            lab = self._version_line(page, self._mcu_line(title, "未读取", "未读取"))
            lay.addWidget(lab)
            self._mcu_labels[fw_key] = lab
            self._mcu_labels[hw_key] = lab

        lay.addSpacing(18)
        self.small_screen_hw_label = self._version_line(page, "小屏硬件版本：未读取")
        self.sn_label = self._version_line(page, "SN：未读取")
        lay.addWidget(self.small_screen_hw_label)
        lay.addWidget(self.sn_label)
        lay.addStretch(1)
        lay.addWidget(self._version_full_button(page, "获取固件版本", self._query_version))
        lay.addWidget(
            self._version_full_button(page, "获取sn和小屏固件版本", self._query_sn_and_screen)
        )

    def needs_rx(self) -> bool:
        """判断是否正在等待版本或 SN 回包。"""
        return self._waiting_version or self._waiting_sn

    def handle_rx(self, rx: bytes | str) -> None:
        """解析版本/$V 与 SN 回包并刷新标签。"""
        if not self.needs_rx():
            return
        text = rx.decode("utf-8", errors="ignore") if isinstance(rx, (bytes, bytearray)) else str(rx)
        if not text.strip():
            return
        if self._waiting_sn:
            parsed = parse_report_sn_hwversion(text)
            if parsed is not None:
                self._on_small_screen_version(*parsed)
        if self._waiting_version and "version:" in text.lower():
            self._on_version_chunk(text)

    def _query_version(self) -> None:
        """发送 $V 并等待各 MCU 版本分段。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self._version_parts.clear()
        self._waiting_version = True
        self.host._append_log("开始读取固件版本，等待返回")
        self.host._append_log("正在读取固件及硬件版本...")
        self._send("$V")
        self._arm_version_settle()

    def _query_sn_and_screen(self) -> None:
        """请求 SN 与小屏硬件版本。"""
        if not self.host.is_connected():
            QMessageBox.warning(self.host.parent, "提示", "请先连接设备")
            return
        self._waiting_sn = True
        self.host._append_log("开始读取 SN 和小屏硬件版本")
        self.host._append_log("正在读取 SN 和小屏硬件版本...")
        self._send("REQUEST_SN_HWVERSION")

    def _arm_version_settle(self) -> None:
        """启动版本回包收齐定时器。"""
        if self._version_settle is None:
            self._version_settle = QTimer(self.host._timer_parent())
            self._version_settle.setSingleShot(True)
            self._version_settle.timeout.connect(self._finish_version_wait)
        self._version_settle.start(1200)

    def _on_version_chunk(self, text: str) -> None:
        """合并一段 $V 回包并刷新 MCU 标签。"""
        parts = parse_version_report(text)
        changed = False
        for key, value in parts.items():
            if key == "raw" or not value:
                continue
            if self._version_parts.get(key) != value:
                self._version_parts[key] = value
                changed = True
        if not changed:
            return
        self.host._append_log(f"固件版本分段数据已收到：{parts.get('raw', text.strip())[:240]}")
        self._refresh_mcu_labels()
        self._arm_version_settle()

    def _refresh_mcu_labels(self) -> None:
        """按已收版本刷新各模组标签。"""
        for title, fw_key, hw_key in _MCU_VERSION_ROWS:
            lab = self._mcu_labels.get(fw_key)
            if lab is None:
                continue
            fw = self._version_parts.get(fw_key) or "未读取"
            hw = self._version_parts.get(hw_key) or "未读取"
            lab.setText(self._mcu_line(title, fw, hw))

    def _finish_version_wait(self) -> None:
        """结束版本等待并汇总日志。"""
        if not self._waiting_version:
            return
        self._waiting_version = False
        bits = [
            f"{title} 固件 {self._version_parts.get(fw, '—')} / 硬件 {self._version_parts.get(hw, '—')}"
            for title, fw, hw in _MCU_VERSION_ROWS
        ]
        self.host._append_log("固件及硬件版本读取完成：" + "；".join(bits))

    def _on_small_screen_version(self, board_hw_version: str, sn: str) -> None:
        """显示小屏硬件版本与 SN。"""
        self._waiting_sn = False
        hw = board_hw_version or "—"
        serial = sn or "—"
        if hasattr(self, "small_screen_hw_label") and self.small_screen_hw_label is not None:
            self.small_screen_hw_label.setText(f"小屏硬件版本：{hw}")
        if hasattr(self, "sn_label") and self.sn_label is not None:
            self.sn_label.setText(f"SN：{serial}")
        self.host._append_log(f"读取到小屏版本：boardHwVersion={hw}, sn={serial}")
        self.host._append_log(f"小屏版本读取完成：硬件版本 {hw}，SN {serial}")

    def _build_xyz_run(self, page: QWidget) -> None:
        """创建 XYZ 回零与撞限位运行页。"""
        lay = QVBoxLayout(page)
        lay.addWidget(
            self._tip(
                page,
                "上电后 X/Y/Z 原点归附，前后限位各触发一个来回；按固件逻辑与最大加速度运行。",
            )
        )
        lay.addLayout(
            self._btn_row(
                page,
                [
                    ("X轴原点复归", "$HX"),
                    ("Y轴原点复归", "$HY"),
                    ("Z轴原点复归", "$HZ"),
                ],
            )
        )

        def limit_move(x: float = 0, y: float = 0, z: float = 0) -> None:
            """按机台坐标发 G53 限位撞击移动。"""
            self._send(f"G53 G90 G1 X{x:g} Y{y:g} Z{z:g} F5000")

        lim = QHBoxLayout()
        for text, kwargs in (
            ("X撞左限位(X-300)", {"x": -300}),
            ("X撞右限位(X50)", {"x": 50}),
            ("Y撞前限位(Y50)", {"y": 50}),
            ("Y撞后限位(Y-300)", {"y": -300}),
            ("Z撞上限位(Z50)", {"x": -200, "z": 50}),
            ("Z撞下限位(Z-200)", {"x": -200, "z": -200}),
        ):
            lim.addWidget(
                QPushButton(
                    page,
                    text=text,
                    command=lambda k=kwargs: limit_move(**k),
                    compact=True,
                )
            )
        lim.addStretch(1)
        lay.addLayout(lim)
        lay.addStretch(1)

    def _build_spindle_run(self, page: QWidget) -> None:
        """创建主轴正反转与调速页。"""
        lay = QVBoxLayout(page)
        lay.addWidget(self._tip(page, "开始前请用手拨动主轴，确认能正常转动。", danger=True))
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
        lay.addLayout(speed_row)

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
        lay.addLayout(btn_row)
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
        lay.addWidget(
            self._tip(
                page,
                "使用定制测试块自动分中。结束后在探针表面上方移到主轴几何中心，"
                "XY = 探针中心 + $33/$34；再用 G10 L20 把工件 Z0 写在表面 + $35，"
                "主轴停在表面上方 10mm，不再快速降到表面以下。"
                "固定位置分中极差标准 < 0.005mm；随机位置分中极差标准 < 0.05mm。"
                "「分中次数」>1 时会重复整轮分中，并统计 Z 轴误差（均值/极差/标准差/3σ/逐次偏差）。",
            )
        )
        lay.addWidget(
            self._tip(
                page,
                "前置：探针下移后移到物体正上方；长/宽须接近实际值。",
                danger=True,
            )
        )
        lay.addLayout(
            self._btn_row(
                page,
                [("探针下移", "M122"), ("探针上移", "M121")],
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
        lay.addLayout(dim)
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
        lay.addLayout(act)
        self._last_centering_result: dict = {}
        self.centering_status_label = QLabel(page, text="分中状态：尚未开始")
        self.centering_status_label.setWordWrap(True)
        lay.addWidget(self.centering_status_label)
        self.centering_z_stats_label = QLabel(page, text="Z轴误差统计：—")
        self.centering_z_stats_label.setWordWrap(True)
        lay.addWidget(self.centering_z_stats_label)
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
        lay.addLayout(laser)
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

    def _build_fan_slag(self, page: QWidget) -> None:
        """创建风扇、吸盘、喷雾与吹渣组合页。"""
        lay = QVBoxLayout(page)
        for title, builder in (
            ("主轴风道", self._build_spindle_fan),
            ("真空吸盘", self._build_vacuum),
            ("主轴喷雾", self._build_spindle_spray),
            ("吹渣", self._build_slag_blow),
            ("净风器风扇", self._build_clean_air),
        ):
            box = QGroupBox(title)
            builder(box)
            lay.addWidget(box)
        lay.addStretch(1)

    def _build_cameras(self, page: QWidget) -> None:
        """创建分中与监控摄像头预览页。"""
        lay = QHBoxLayout(page)
        left = QWidget(page)
        right = QWidget(page)
        self._build_spindle_camera(left)
        self._build_monitor_camera(right)
        lay.addWidget(left, 1)
        lay.addWidget(right, 1)

    def _build_spindle_fan(self, page: QWidget) -> None:
        """创建主轴风扇 30 秒点检区。"""
        lay = QVBoxLayout(page)
        lay.addWidget(self._tip(page, "主轴风扇开后维持 30s 自动关闭（M108.100 / M110）。"))
        row = QHBoxLayout()
        row.addWidget(
            QPushButton(page, text="主轴风扇开（最大转速）维持30s", command=self._fan_on, compact=True)
        )
        row.addWidget(
            QPushButton(page, text="主轴风扇关", command=self._fan_off, compact=True)
        )
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)

    def _fan_on(self) -> None:
        """开主轴风扇并在 30 秒后自动关闭。"""
        self._send("M108.100")
        if self._fan_timer is None:
            self._fan_timer = QTimer(self.host._timer_parent())
            self._fan_timer.setSingleShot(True)
            self._fan_timer.timeout.connect(self._fan_off)
        self._fan_timer.start(30_000)

    def _fan_off(self) -> None:
        """停止风扇定时并发送关闭指令。"""
        if self._fan_timer is not None and self._fan_timer.isActive():
            self._fan_timer.stop()
        self._send("M110")

    def _build_vacuum(self, page: QWidget) -> None:
        """创建真空吸盘开关区。"""
        lay = QVBoxLayout(page)
        lay.addLayout(
            self._btn_row(page, [("开真空吸盘", "M125"), ("关真空吸盘", "M126")])
        )
        lay.addStretch(1)

    def _build_spindle_light(self, page: QWidget) -> None:
        """创建照明灯与状态灯点检页。"""
        lay = QVBoxLayout(page)
        lay.addWidget(self._tip(page, "通过人工观察照明灯是否和上位机按键一致，由人工判定 OK/NG。"))
        lay.addWidget(
            self._tip(
                page,
                "状态指示灯判断：回零（绿）；单轴回零；空闲状态；报警（红，可以撞限位来触发）；"
                "软硬急停（红）；加工状态（绿）。",
            )
        )
        lay.addLayout(
            self._btn_row(
                page,
                [
                    ("照明灯开", "M138"),
                    ("照明灯关", "M139"),
                    ("主轴灯开", "M247"),
                    ("主轴灯关", "M248"),
                ],
            )
        )
        lay.addStretch(1)

    def _build_spindle_spray(self, page: QWidget) -> None:
        """创建主轴喷淋开关区。"""
        lay = QVBoxLayout(page)
        lay.addLayout(
            self._btn_row(
                page,
                [("左喷淋开", "M7"), ("右喷淋开", "M8"), ("喷淋关闭", "M9")],
            )
        )
        lay.addStretch(1)

    def _build_slag_blow(self, page: QWidget) -> None:
        """创建各路吹渣开关区。"""
        lay = QVBoxLayout(page)
        lay.addLayout(
            self._btn_row(
                page,
                [
                    ("左后吹渣开", "M101"),
                    ("右后吹渣开", "M104"),
                    ("左中吹渣开", "M105"),
                    ("右中吹渣开", "M106"),
                    ("摄像头吹渣开", "M109"),
                    ("吹渣关", "M107"),
                ],
            )
        )
        lay.addStretch(1)

    def _build_clean_air(self, page: QWidget) -> None:
        """创建净风器风扇开关区。"""
        lay = QVBoxLayout(page)
        lay.addLayout(
            self._btn_row(page, [("净风器风扇开", "M102"), ("净风器风扇关", "M103")])
        )
        lay.addStretch(1)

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

    def _build_slag_discharge(self, page: QWidget) -> None:
        """创建排渣螺杆正反转点检页。"""
        lay = QVBoxLayout(page)
        lay.addWidget(self._tip(page, "排渣螺杆：先选方向再开；切换正反转前请先停止。", danger=True))

        def add_screw(title: str, key: str, pos_m: str, neg_m: str, stop_m: str, start_m: str) -> None:
            """添加一组螺杆方向与启停控件。"""
            box = QGroupBox(title)
            bl = QVBoxLayout(box)
            dir_row = QHBoxLayout()
            pos = QRadioButton("正转", box)
            neg = QRadioButton("反转", box)
            pos.setChecked(True)
            g = QButtonGroup(box)
            g.addButton(pos)
            g.addButton(neg)
            dir_row.addWidget(pos)
            dir_row.addWidget(neg)
            dir_row.addStretch(1)
            bl.addLayout(dir_row)
            act = QHBoxLayout()

            def run_dir() -> None:
                """按所选方向启动并 60 秒后自动停止。"""
                self._send(pos_m if pos.isChecked() else neg_m)
                timer = self._screw_timers.get(key)
                if timer is None:
                    timer = QTimer(self.host._timer_parent())
                    timer.setSingleShot(True)
                    timer.timeout.connect(lambda m=stop_m: self._send(m))
                    self._screw_timers[key] = timer
                timer.start(60_000)

            def run_on() -> None:
                """按所选方向发送启停码启动。"""
                self._send(pos_m if pos.isChecked() else neg_m)
                self._send(start_m)

            def stop() -> None:
                """停止该螺杆并取消自动停定时器。"""
                t = self._screw_timers.get(key)
                if t is not None and t.isActive():
                    t.stop()
                self._send(stop_m)

            act.addWidget(QPushButton(box, text="开(方向+60s停)", command=run_dir, compact=True))
            act.addWidget(QPushButton(box, text="开(方向+启停码)", command=run_on, compact=True))
            act.addWidget(QPushButton(box, text="停", command=stop, compact=True))
            act.addStretch(1)
            bl.addLayout(act)
            lay.addWidget(box)

        add_screw("前螺杆", "front", "M235", "M236", "M129", "M128.100")
        add_screw("左螺杆", "left", "M237", "M238", "M131", "M130.100")
        add_screw("右螺杆", "right", "M239", "M240", "M133", "M132.100")
        lay.addStretch(1)
