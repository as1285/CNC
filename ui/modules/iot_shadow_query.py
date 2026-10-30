"""云端版本：按 SN 查询 AWS IoT 默认影子里最近一次上报的版本。

挂在主窗口顶层「云端版本」。不占用串口。查询与刷新都在后台线程执行，
结果经 ``parent.run_on_ui`` 回到主线程。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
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


class IotShadowQueryModule:
    """云端版本页：输入 SN 查询，或刷新 SN 与 Thing 名的本地表。"""

    def __init__(self, parent, notebook) -> None:
        self.parent = parent
        self.notebook = notebook
        self._service: DeviceQueryService | None = None
        self._query_busy = False
        self._refresh_busy = False
        self._records: list[DeviceRecord] = []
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
        self.notebook.addTab(tab, "云端版本")
        layout = QVBoxLayout(tab)
        apply_compact_layout(layout, margins=(PAD_PAGE[0], 2, PAD_PAGE[0], 2), spacing=4)

        scroll, _inner, page = make_scroll_page(tab)
        layout.addWidget(scroll, 1)

        hint = QLabel("通过 SN 查找设备，查看软件与固件的最近上报版本。版本来自 AWS IoT 默认影子。")
        hint.setWordWrap(True)
        page.addWidget(hint)

        row = QHBoxLayout()
        row.addWidget(QLabel("设备 SN"))
        self.sn_edit = QLineEdit()
        self.sn_edit.setPlaceholderText("输入 SN，例如 PA2610000010207")
        tune_form_control(self.sn_edit, chars=28)
        self.sn_edit.returnPressed.connect(self.query)
        row.addWidget(self.sn_edit, 1)
        self.query_button = QPushButton("查询设备")
        tune_push_button(self.query_button, role="primary", min_width=88)
        self.query_button.clicked.connect(self.query)
        row.addWidget(self.query_button)
        page.addLayout(row)

        self.message_label = QLabel("输入 SN 后查询。CSV 不存在或没有该 SN 时，先刷新设备列表。")
        self.message_label.setWordWrap(True)
        page.addWidget(self.message_label)

        self.result_host = QWidget()
        self.result_layout = QVBoxLayout(self.result_host)
        self.result_layout.setContentsMargins(0, 0, 0, 0)
        self.result_layout.setSpacing(4)
        page.addWidget(self.result_host)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setVisible(False)
        page.addWidget(self.progress)

        self.refresh_label = QLabel(self._csv_hint())
        self.refresh_label.setWordWrap(True)
        page.addWidget(self.refresh_label)

        refresh_row = QHBoxLayout()
        self.refresh_button = QPushButton("刷新设备列表")
        tune_push_button(self.refresh_button, role="wide")
        self.refresh_button.clicked.connect(self.refresh_csv)
        refresh_row.addWidget(self.refresh_button)
        refresh_row.addStretch(1)
        page.addLayout(refresh_row)
        page.addStretch(1)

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
        self.message_label.setText("正在读取设备信息，请稍候…")
        threading.Thread(target=self._query_worker, args=(sn,), daemon=True).start()

    def refresh_csv(self) -> None:
        """从 AWS IoT 重新拉取 SN 与 Thing 名。"""
        if self._refresh_busy:
            return
        self._refresh_busy = True
        self.refresh_button.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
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
        self._query_busy = False
        self.query_button.setEnabled(True)
        self.message_label.setText(result.message)
        self._records = list(result.devices)
        self._render_devices(result.devices)

    def _show_query_error(self, message: str) -> None:
        self._query_busy = False
        self.query_button.setEnabled(True)
        self.message_label.setText("设备版本查询失败：" + message)

    def _show_refresh_progress(self, progress: RefreshProgress) -> None:
        self.refresh_label.setText(
            f"{progress.status_text}  ·  已处理设备 {progress.processed_devices}"
            f"  ·  已处理页数 {progress.processed_pages}"
            f"  ·  缺少 SN：{progress.missing_sn_count} 台"
            f"  ·  {progress.elapsed_seconds:.1f} 秒"
        )

    def _show_refresh_done(self, progress: RefreshProgress) -> None:
        self._refresh_busy = False
        self.progress.setVisible(False)
        self.refresh_button.setEnabled(True)
        self.refresh_label.setText(
            f"刷新完成，写入 {progress.written_devices} 台。"
            f"缺少 SN：{progress.missing_sn_count} 台。{self._csv_hint()}"
        )

    def _show_refresh_error(self, message: str) -> None:
        self._refresh_busy = False
        self.progress.setVisible(False)
        self.refresh_button.setEnabled(True)
        self.refresh_label.setText("刷新失败：" + message)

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

    def _csv_hint(self) -> str:
        try:
            path = self._get_service().config.csv_path
        except Exception as exc:
            return str(exc)
        region = self._get_service().config.iot_region
        return f"设备列表：{path}  ·  {region}"
