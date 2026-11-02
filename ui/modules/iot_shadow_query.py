"""云端版本：按 SN 查询 AWS IoT 默认影子里最近一次上报的版本。

挂在主窗口顶层「云端版本」。不占用串口。查询与刷新都在后台线程执行，
结果经 ``parent.run_on_ui`` 回到主线程。
"""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.iot_shadow_query import (
    AwsIotGateway,
    CooldownError,
    DeviceQueryService,
    DeviceRecord,
    GatewayError,
    QueryResult,
    RefreshProgress,
    ThingRepository,
    load_config,
)
from ui.qt_style import (
    PAD_PAGE,
    apply_compact_layout,
    make_scroll_page,
    mono_font,
    tune_form_control,
    tune_push_button,
)


_INVENTORY_HINT = "CSV 不存在或没有对应 SN 时，可手动刷新设备列表后再查询。"


def inventory_folder(path: Path) -> Path:
    """设备表所在目录。路径指向 csv 文件时，打开它旁边的文件夹。"""
    if path.is_dir():
        return path
    return path.parent


class WrappingLabel(QLabel):
    """换行说明。普通 QLabel 会把整句宽度当成最小宽度，把右侧按钮挤出窗口。"""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setWordWrap(True)
        self.setMinimumWidth(0)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        policy.setVerticalPolicy(QSizePolicy.Policy.Preferred)
        self.setSizePolicy(policy)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.fontMetrics().lineSpacing() + 4)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        if width <= 0:
            return self.fontMetrics().lineSpacing() + 4
        return self.fontMetrics().boundingRect(0, 0, width, 10_000, int(Qt.TextFlag.TextWordWrap), self.text()).height() + 2


def refresh_button_label(busy: bool, remaining: int) -> str:
    """刷新按钮文案：进行中、冷却中、可点击。"""
    if busy:
        return "正在刷新设备列表…"
    if remaining > 0:
        return f"{remaining} 秒后可刷新"
    return "刷新设备列表"


class IotShadowQueryModule:
    """云端版本页：输入 SN 查询，或刷新 SN 与 Thing 名的本地表。"""

    def __init__(self, parent, notebook) -> None:
        self.parent = parent
        self.notebook = notebook
        self._service: DeviceQueryService | None = None
        self._query_busy = False
        self._refresh_busy = False
        self._records: list[DeviceRecord] = []
        self._cooldown_timer: QTimer | None = None
        self._tab: QWidget | None = None
        self._warm_started = False
        self.create_tab()

    def _get_service(self) -> DeviceQueryService:
        if self._service is None:
            config = load_config()
            self._service = DeviceQueryService(
                config,
                ThingRepository(config.csv_path),
                AwsIotGateway(config),
            )
        return self._service

    def create_tab(self) -> None:
        """创建云端版本页。"""
        tab = QWidget()
        self._tab = tab
        self.notebook.addTab(tab, "云端版本")
        layout = QVBoxLayout(tab)
        apply_compact_layout(layout, margins=(PAD_PAGE[0], 2, PAD_PAGE[0], 2), spacing=4)

        scroll, _inner, page = make_scroll_page(tab)
        # 内容比视口宽时仍能滚到按钮，避免关掉横向滚动后点击落在视口外。
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        layout.addWidget(scroll, 1)

        hint = WrappingLabel("通过 SN 查找设备，查看软件与固件的最近上报版本。版本来自 AWS IoT 默认影子。")
        page.addWidget(hint)

        row = QHBoxLayout()
        row.addWidget(QLabel("设备 SN"))
        self.sn_edit = QLineEdit()
        self.sn_edit.setPlaceholderText("输入 SN，例如 PA2610000010207")
        tune_form_control(self.sn_edit, chars=22, max_chars=28)
        self.sn_edit.returnPressed.connect(self.query)
        row.addWidget(self.sn_edit)
        self.query_button = QPushButton("查询设备")
        tune_push_button(self.query_button, role="primary", min_width=88)
        self.query_button.clicked.connect(lambda checked=False: self.query())
        row.addWidget(self.query_button)
        row.addStretch(1)
        page.addLayout(row)

        self.message_label = WrappingLabel("输入 SN 后查询。CSV 不存在或没有该 SN 时，先刷新设备列表。")
        page.addWidget(self.message_label)

        self.result_host = QWidget()
        self.result_layout = QVBoxLayout(self.result_host)
        self.result_layout.setContentsMargins(0, 0, 0, 0)
        self.result_layout.setSpacing(4)
        page.addWidget(self.result_host)

        header = QHBoxLayout()
        title = QLabel("设备列表")
        title.setStyleSheet("font-weight: 700;")
        header.addWidget(title)
        header.addStretch(1)
        self.ready_label = QLabel("待生成")
        header.addWidget(self.ready_label)
        page.addLayout(header)

        desc = WrappingLabel("从 AWS IoT 获取 SN 与设备号的映射。")
        page.addWidget(desc)

        metrics = QHBoxLayout()
        self.device_count_value = self._add_metric(metrics, "已处理设备")
        self.page_count_value = self._add_metric(metrics, "已处理页数")
        page.addLayout(metrics)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        page.addWidget(self.progress)

        status_row = QHBoxLayout()
        self.refresh_status_label = QLabel("等待刷新")
        status_row.addWidget(self.refresh_status_label)
        status_row.addStretch(1)
        self.elapsed_label = QLabel("")
        status_row.addWidget(self.elapsed_label)
        page.addLayout(status_row)

        self.missing_label = QLabel("")
        page.addWidget(self.missing_label)

        self.refresh_button = QPushButton("刷新设备列表")
        tune_push_button(self.refresh_button, role="wide", min_width=160)
        self.refresh_button.clicked.connect(self.refresh_csv)
        page.addWidget(self.refresh_button)

        self.refresh_label = WrappingLabel(_INVENTORY_HINT)
        page.addWidget(self.refresh_label)

        path_row = QHBoxLayout()
        self.path_label = WrappingLabel("")
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path_row.addWidget(self.path_label, 1)
        self.open_folder_button = QPushButton("打开文件夹")
        tune_push_button(self.open_folder_button, role="compact", min_width=88)
        self.open_folder_button.clicked.connect(self._open_csv_folder)
        path_row.addWidget(self.open_folder_button, 0, Qt.AlignmentFlag.AlignVCenter)
        page.addLayout(path_row)
        page.addStretch(1)

        self._cooldown_timer = QTimer(tab)
        self._cooldown_timer.setInterval(1000)
        self._cooldown_timer.timeout.connect(self._tick_cooldown)
        self.notebook.currentChanged.connect(self._on_tab_changed)
        self._show_saved_inventory()
        self._on_tab_changed(self.notebook.currentIndex())

    def query(self) -> None:
        """按当前输入的 SN 查询影子版本。"""
        if self._query_busy:
            return
        sn = self.sn_edit.text().strip()
        if not sn:
            self.message_label.setText("请输入设备 SN。")
            return
        self._query_busy = True
        self.query_button.setEnabled(False)
        self.query_button.setText("查询中…")
        self.message_label.setText("正在读取设备信息，请稍候…")
        threading.Thread(target=self._query_worker, args=(sn,), daemon=True).start()

    def _on_tab_changed(self, index: int) -> None:
        """第一次打开本页时预建 AWS 客户端，避免点查询后长时间没有结果。"""
        if self._warm_started or self._tab is None or index < 0:
            return
        if self.notebook.widget(index) is not self._tab:
            return
        self._warm_started = True
        threading.Thread(target=self._warm_worker, daemon=True, name="IotShadowWarmup").start()

    def _warm_worker(self) -> None:
        try:
            gateway = self._get_service().gateway
            warm = getattr(gateway, "warm_up", None)
            if callable(warm):
                warm()
        except Exception:
            return

    def _set_query_idle(self) -> None:
        self._query_busy = False
        self.query_button.setEnabled(True)
        self.query_button.setText("查询设备")

    def refresh_csv(self) -> None:
        """从 AWS IoT 重新拉取 SN 与 Thing 名。"""
        if self._refresh_busy:
            return
        if self._get_service().refresh_remaining_seconds() > 0:
            self._apply_refresh_button()
            return
        self._refresh_busy = True
        self._apply_refresh_button()
        self.progress.setRange(0, 0)
        self.refresh_status_label.setText("正在刷新")
        self.refresh_label.setText("正在从 AWS IoT 获取 SN 与设备号的映射。")
        threading.Thread(target=self._refresh_worker, daemon=True).start()

    def _query_worker(self, sn: str) -> None:
        try:
            result = self._get_service().query_by_sn(sn)
        except Exception as exc:
            message = exc.message if isinstance(exc, GatewayError) else str(exc)
            self.parent.run_on_ui(self._show_query_error, message)
            return
        self.parent.run_on_ui(self._show_query_result, result)

    def _refresh_worker(self) -> None:
        try:
            result = self._get_service().refresh_inventory(
                on_progress=lambda progress: self.parent.run_on_ui(self._show_refresh_progress, progress)
            )
        except CooldownError as exc:
            self.parent.run_on_ui(self._show_refresh_error, str(exc))
            return
        except GatewayError as exc:
            self.parent.run_on_ui(self._show_refresh_error, exc.message)
            return
        except Exception as exc:
            self.parent.run_on_ui(self._show_refresh_error, str(exc))
            return
        self.parent.run_on_ui(self._show_refresh_done, result)

    def _show_query_result(self, result: QueryResult) -> None:
        self._set_query_idle()
        self.message_label.setText(result.message)
        self._records = list(result.devices)
        self._render_devices(result.devices)

    def _show_query_error(self, message: str) -> None:
        self._set_query_idle()
        self.message_label.setText("设备版本查询失败：" + message)

    def _show_refresh_progress(self, progress: RefreshProgress) -> None:
        self._paint_refresh(progress)

    def _show_refresh_done(self, progress: RefreshProgress) -> None:
        self._refresh_busy = False
        self.ready_label.setText("已就绪")
        self._paint_refresh(progress)
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.refresh_label.setText(_INVENTORY_HINT)
        self._set_path_text()
        self._apply_refresh_button()

    def _show_refresh_error(self, message: str) -> None:
        self._refresh_busy = False
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.refresh_status_label.setText("刷新失败")
        self.refresh_label.setText("刷新失败：" + message)
        self._apply_refresh_button()

    def _paint_refresh(self, progress: RefreshProgress) -> None:
        """把一页刷新进度写到设备列表区。"""
        self.device_count_value.setText(str(progress.processed_devices))
        self.page_count_value.setText(str(progress.processed_pages))
        self.refresh_status_label.setText(progress.status_text)
        self.elapsed_label.setText(f"{progress.elapsed_seconds:.1f} 秒")
        if progress.processed_devices > 0:
            self.missing_label.setText(f"缺少 SN：{progress.missing_sn_count} 台")
        if progress.error_text:
            self.refresh_label.setText(progress.error_text)

    def _show_saved_inventory(self) -> None:
        """打开页面时展示已经落盘的设备表，不必先打 AWS。"""
        try:
            service = self._get_service()
            ready = service.config.csv_path.is_file()
            devices, missing = service.repository.summarize()
        except Exception as exc:
            self.ready_label.setText("待生成")
            self.refresh_label.setText(str(exc))
            self._set_path_text()
            self._apply_refresh_button()
            return
        self.ready_label.setText("已就绪" if ready else "待生成")
        self.device_count_value.setText(str(devices))
        self.page_count_value.setText("—")
        self.progress.setRange(0, 100)
        self.progress.setValue(100 if ready else 0)
        self.refresh_status_label.setText("使用已有设备列表" if ready else "等待刷新")
        self.elapsed_label.setText("")
        self.missing_label.setText(f"缺少 SN：{missing} 台" if devices else "")
        self.refresh_label.setText(_INVENTORY_HINT)
        self._set_path_text()
        self._apply_refresh_button()

    def _tick_cooldown(self) -> None:
        self._apply_refresh_button()

    def _apply_refresh_button(self) -> None:
        remaining = 0
        if self._service is not None:
            remaining = self._service.refresh_remaining_seconds()
        self.refresh_button.setText(refresh_button_label(self._refresh_busy, remaining))
        self.refresh_button.setEnabled(not self._refresh_busy and remaining <= 0)
        timer = self._cooldown_timer
        if timer is None:
            return
        if remaining > 0 and not self._refresh_busy:
            if not timer.isActive():
                timer.start()
        elif timer.isActive():
            timer.stop()

    def _add_metric(self, layout: QHBoxLayout, caption: str) -> QLabel:
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(QLabel(caption))
        value = QLabel("0")
        value.setStyleSheet("font-size: 16pt; font-weight: 700;")
        column.addWidget(value)
        layout.addWidget(box, 1)
        return value

    def _render_devices(self, devices: list[DeviceRecord]) -> None:
        while self.result_layout.count():
            item = self.result_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for index, device in enumerate(devices):
            block = QWidget()
            column = QVBoxLayout(block)
            column.setContentsMargins(0, 8, 0, 0)
            column.setSpacing(2)
            title = QLabel(f"{device.thing_name}    {device.status_text}")
            title.setFont(mono_font())
            column.addWidget(title)
            column.addWidget(QLabel(f"SN  {device.sn}"))
            self._add_rows(column, "硬件版本", device.hardware_rows)
            self._add_rows(column, "版本", device.software_rows)
            if device.missing_version_fields:
                column.addWidget(QLabel("缺少版本字段：" + "、".join(device.missing_version_fields)))
            if device.error_text:
                column.addWidget(QLabel(device.error_text))
            if device.shadow_status == "ok" and not device.hardware_rows and not device.software_rows:
                column.addWidget(QLabel("暂未识别到版本字段，可查看 Shadow 上报数据。"))
            foot = QHBoxLayout()
            foot.addWidget(QLabel(device.reported_at_text))
            foot.addStretch(1)
            shadow_button = QPushButton("查看 Shadow")
            tune_push_button(shadow_button, role="compact")
            shadow_button.setEnabled(device.shadow_status == "ok")
            shadow_button.clicked.connect(lambda _checked=False, row=index: self._show_shadow(row))
            foot.addWidget(shadow_button)
            column.addLayout(foot)
            self.result_layout.addWidget(block)

    @staticmethod
    def _add_rows(layout: QVBoxLayout, title: str, rows) -> None:
        if not rows:
            return
        layout.addWidget(QLabel(title))
        for row in rows:
            line = QLabel(f"{row.label}    {row.value}")
            line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(line)

    def _show_shadow(self, index: int) -> None:
        if index < 0 or index >= len(self._records):
            return
        device = self._records[index]
        dialog = QDialog(self.notebook)
        dialog.setWindowTitle("Shadow 详情 · " + device.thing_name)
        dialog.resize(720, 480)
        column = QVBoxLayout(dialog)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setFont(mono_font())
        text.setPlainText(device.shadow_text)
        column.addWidget(text, 1)
        close_button = QPushButton("关闭")
        tune_push_button(close_button, role="compact")
        close_button.clicked.connect(dialog.accept)
        column.addWidget(close_button)
        dialog.exec()

    def _set_path_text(self) -> None:
        """刷新路径文字。按钮始终跟在这行旁边。"""
        try:
            path = self._get_service().config.csv_path
            region = self._get_service().config.iot_region
        except Exception as exc:
            self.path_label.setText(str(exc))
            self.open_folder_button.setEnabled(False)
            return
        self.path_label.setText(f"设备列表：{path}  ·  {region}")
        self.open_folder_button.setEnabled(True)

    def _open_csv_folder(self) -> None:
        """用系统文件管理器打开设备表所在文件夹。"""
        try:
            folder = inventory_folder(self._get_service().config.csv_path)
        except Exception as exc:
            self.refresh_label.setText(str(exc))
            return
        folder.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            self.refresh_label.setText(f"无法打开文件夹：{folder}")
