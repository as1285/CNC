"""云端版本：按 SN 查询 AWS IoT 默认影子里最近一次上报的版本。

挂在主窗口顶层「云端版本」，和推送 OTA 共用这一页。不占用串口。查询、批量对比与刷新都在后台线程执行，
结果经 ``parent.run_on_ui`` 回到主线程。
"""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.iot_shadow_query import (
    HARDWARE_VERSION_LABELS,
    SOFTWARE_VERSION_LABELS,
    AwsIotGateway,
    BatchCompareResult,
    CooldownError,
    DeviceQueryService,
    DeviceRecord,
    GatewayError,
    MachineSnLookup,
    QueryResult,
    RefreshProgress,
    ThingRepository,
    expected_versions_path,
    load_config,
    load_expected_versions,
    save_expected_versions,
)
from ui.qt_style import (
    PAD_PAGE,
    apply_compact_layout,
    current_palette,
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


def _row_value(rows: dict[str, str], name: str) -> str:
    """用字段名或最后一段名字，从当前查询结果里取出版本。"""
    if name in rows:
        return rows[name]
    leaf = name.casefold()
    for key, value in rows.items():
        if str(key).rsplit(".", 1)[-1].casefold() == leaf:
            return value
    return ""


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
        self._batch_busy = False
        self._batch_cancel: threading.Event | None = None
        self._expected_edits: dict[str, QLineEdit] = {}
        self._expected_path: Path | None = None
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
        """创建云端版本页。查询和推送 OTA 放在同一顶层标签下。"""
        shell = QWidget()
        self._tab = shell
        self.notebook.addTab(shell, "云端版本")
        shell_layout = QVBoxLayout(shell)
        apply_compact_layout(shell_layout, margins=(0, 0, 0, 0), spacing=0)
        self.sub_notebook = QTabWidget()
        shell_layout.addWidget(self.sub_notebook, 1)

        tab = QWidget()
        self.sub_notebook.addTab(tab, "查询")
        layout = QVBoxLayout(tab)
        apply_compact_layout(layout, margins=(PAD_PAGE[0], 2, PAD_PAGE[0], 2), spacing=4)

        scroll, _inner, page = make_scroll_page(tab)
        # 内容比视口宽时仍能滚到按钮，避免关掉横向滚动后点击落在视口外。
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        page.setContentsMargins(PAD_PAGE[0], 0, PAD_PAGE[0], 2)
        page.setSpacing(2)
        layout.addWidget(scroll, 1)

        hint = WrappingLabel("通过 SN 或设备号查找设备，查看软件与固件的最近上报版本。版本来自 AWS IoT 默认影子。")
        page.addWidget(hint)

        device_row = QHBoxLayout()
        device_row.addWidget(QLabel("设备号"))
        self.device_edit = QLineEdit()
        self.device_edit.setPlaceholderText("输入设备号，例如 C500F2489EA0A632")
        tune_form_control(self.device_edit, chars=22, max_chars=28)
        self.device_edit.returnPressed.connect(self.lookup_machine_sn)
        device_row.addWidget(self.device_edit)
        self.lookup_sn_button = QPushButton("查询机器 SN")
        tune_push_button(self.lookup_sn_button, role="primary", min_width=100)
        self.lookup_sn_button.clicked.connect(lambda checked=False: self.lookup_machine_sn())
        device_row.addWidget(self.lookup_sn_button)
        device_row.addStretch(1)
        page.addLayout(device_row)

        row = QHBoxLayout()
        row.addWidget(QLabel("设备 SN"))
        self.sn_edit = QLineEdit()
        self.sn_edit.setText("PA2610000010207")
        self.sn_edit.setPlaceholderText("输入 SN，例如 PA2610000010207")
        tune_form_control(self.sn_edit, chars=22, max_chars=28)
        self.sn_edit.returnPressed.connect(self.query)
        row.addWidget(self.sn_edit)
        self.query_button = QPushButton("查询设备")
        tune_push_button(self.query_button, role="primary", min_width=88)
        self.query_button.clicked.connect(lambda checked=False: self.query())
        row.addWidget(self.query_button)
        self.refresh_button = QPushButton("刷新设备列表")
        tune_push_button(self.refresh_button, role="compact", min_width=112)
        self.refresh_button.clicked.connect(self.refresh_csv)
        row.addWidget(self.refresh_button)
        self.open_folder_button = QPushButton("打开文件夹")
        tune_push_button(self.open_folder_button, role="compact", min_width=88)
        self.open_folder_button.clicked.connect(self._open_csv_folder)
        row.addWidget(self.open_folder_button)
        row.addStretch(1)
        page.addLayout(row)

        self.message_label = WrappingLabel("输入设备号可查出机器 SN，或输入 SN 后查询版本。CSV 没有对应记录时，先刷新设备列表。")
        self.message_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        page.addWidget(self.message_label)

        self.result_host = QWidget()
        self.result_layout = QVBoxLayout(self.result_host)
        self.result_layout.setContentsMargins(0, 0, 0, 0)
        self.result_layout.setSpacing(2)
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
        metrics.setSpacing(6)
        self.device_count_value = self._add_metric(metrics, "已处理设备")
        metrics.addSpacing(12)
        self.page_count_value = self._add_metric(metrics, "已处理页数")
        metrics.addStretch(1)
        page.addLayout(metrics)

        self.progress = QProgressBar()
        self._thin_progress(self.progress)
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
        self.refresh_label = WrappingLabel(_INVENTORY_HINT)
        page.addWidget(self.refresh_label)
        self.path_label = WrappingLabel("")
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        page.addWidget(self.path_label)

        self._add_batch_section(page)
        page.addStretch(1)

        self._cooldown_timer = QTimer(tab)
        self._cooldown_timer.setInterval(1000)
        self._cooldown_timer.timeout.connect(self._tick_cooldown)
        self.notebook.currentChanged.connect(self._on_tab_changed)
        self._show_saved_inventory()
        self._load_expected_into_form()
        self._on_tab_changed(self.notebook.currentIndex())

    def _add_batch_section(self, page: QVBoxLayout) -> None:
        """PA 前缀批量查询，并和已保存的对比版本核对。"""
        title = QLabel("批量核对")
        title.setStyleSheet("font-weight: 700;")
        page.addWidget(title)
        page.addWidget(
            WrappingLabel(
                "只查询 SN 以前缀开头的设备，并与下面填写的版本逐项对比。"
                "留空的版本不参与对比。填写指定版本后，版本一致和版本不同的 SN 分别列在下方，可直接复制。"
            )
        )

        row = QHBoxLayout()
        row.addWidget(QLabel("SN 前缀"))
        self.prefix_edit = QLineEdit()
        self.prefix_edit.setText("PA")
        self.prefix_edit.setPlaceholderText("PA")
        tune_form_control(self.prefix_edit, chars=8, max_chars=12)
        row.addWidget(self.prefix_edit)
        self.batch_button = QPushButton("一键查询并对比")
        tune_push_button(self.batch_button, role="primary", min_width=120)
        self.batch_button.clicked.connect(lambda checked=False: self.compare_prefix())
        row.addWidget(self.batch_button)
        self.stop_batch_button = QPushButton("停止")
        tune_push_button(self.stop_batch_button, role="compact", min_width=64)
        self.stop_batch_button.setEnabled(False)
        self.stop_batch_button.clicked.connect(self.stop_batch)
        row.addWidget(self.stop_batch_button)
        self.use_current_button = QPushButton("设为对比版本")
        tune_push_button(self.use_current_button, role="compact", min_width=96)
        self.use_current_button.setToolTip("用上面最近一次查询成功的设备，填写软件版本")
        self.use_current_button.clicked.connect(self.use_current_as_expected)
        row.addWidget(self.use_current_button)
        self.include_hardware_check = QCheckBox("包含硬件版本")
        self.include_hardware_check.setToolTip("设为对比版本时，把硬件版本一并写入")
        row.addWidget(self.include_hardware_check)
        row.addStretch(1)
        page.addLayout(row)

        self._add_version_fields(page, "软件版本", SOFTWARE_VERSION_LABELS)
        self._add_version_fields(page, "硬件版本", HARDWARE_VERSION_LABELS)

        self.batch_message = WrappingLabel("填写对比版本，或先查询一台设备后点「设为对比版本」。")
        page.addWidget(self.batch_message)
        self.batch_status = QLabel("")
        page.addWidget(self.batch_status)
        self.batch_progress = QProgressBar()
        self._thin_progress(self.batch_progress)
        self.batch_progress.setRange(0, 100)
        self.batch_progress.setValue(0)
        page.addWidget(self.batch_progress)

        match_head = QHBoxLayout()
        self.match_caption = QLabel("版本一致的 SN")
        self.match_caption.setStyleSheet("font-weight: 700;")
        match_head.addWidget(self.match_caption)
        match_head.addStretch(1)
        self.copy_match_button = QPushButton("复制一致 SN")
        tune_push_button(self.copy_match_button, role="compact", min_width=112)
        self.copy_match_button.clicked.connect(self.copy_matched_sns)
        match_head.addWidget(self.copy_match_button)
        page.addLayout(match_head)

        self.match_edit = QPlainTextEdit()
        self.match_edit.setReadOnly(True)
        self.match_edit.setFont(mono_font())
        self.match_edit.setPlaceholderText("版本和输入一致的机器 SN 会显示在这里，每行一个。")
        self.match_edit.setMinimumHeight(64)
        self.match_edit.setMaximumHeight(120)
        page.addWidget(self.match_edit)

        mismatch_head = QHBoxLayout()
        self.mismatch_caption = QLabel("版本不同的 SN")
        self.mismatch_caption.setStyleSheet("font-weight: 700;")
        mismatch_head.addWidget(self.mismatch_caption)
        mismatch_head.addStretch(1)
        self.copy_mismatch_button = QPushButton("复制不一致 SN")
        tune_push_button(self.copy_mismatch_button, role="compact", min_width=112)
        self.copy_mismatch_button.clicked.connect(self.copy_mismatch_sns)
        mismatch_head.addWidget(self.copy_mismatch_button)
        page.addLayout(mismatch_head)

        self.mismatch_edit = QPlainTextEdit()
        self.mismatch_edit.setReadOnly(True)
        self.mismatch_edit.setFont(mono_font())
        self.mismatch_edit.setPlaceholderText("版本不同的 SN 会显示在这里，每行一个。")
        self.mismatch_edit.setMinimumHeight(64)
        self.mismatch_edit.setMaximumHeight(120)
        page.addWidget(self.mismatch_edit)

        detail_caption = QLabel("差异明细")
        detail_caption.setStyleSheet("font-weight: 700;")
        page.addWidget(detail_caption)
        self.detail_edit = QPlainTextEdit()
        self.detail_edit.setReadOnly(True)
        self.detail_edit.setFont(mono_font())
        self.detail_edit.setPlaceholderText("这里说明每个 SN 哪个版本不同，以及读取失败、无影子的设备。")
        self.detail_edit.setMinimumHeight(64)
        self.detail_edit.setMaximumHeight(120)
        page.addWidget(self.detail_edit)

    def _add_version_fields(self, page: QVBoxLayout, title: str, labels: dict[str, str]) -> None:
        """三列版本输入。每一对标签和输入框单独成组，避免长标签把短标签撑开。"""
        heading = QLabel(title)
        heading.setStyleSheet("font-weight: 700;")
        page.addWidget(heading)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(1)
        columns = 3
        for index, (name, label) in enumerate(labels.items()):
            pair = QWidget()
            pair.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            pair_layout = QHBoxLayout(pair)
            pair_layout.setContentsMargins(0, 0, 0, 0)
            pair_layout.setSpacing(4)
            caption = QLabel(label)
            caption.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            edit = QLineEdit()
            edit.setPlaceholderText("不对比")
            tune_form_control(edit, chars=8, fixed=True)
            pair_layout.addWidget(caption)
            pair_layout.addWidget(edit)
            grid.addWidget(pair, index // columns, index % columns, Qt.AlignmentFlag.AlignLeft)
            self._expected_edits[name] = edit
        grid.setColumnStretch(columns, 1)
        page.addLayout(grid)

    def _versions_path(self) -> Path:
        if self._expected_path is not None:
            return self._expected_path
        return expected_versions_path()

    def _load_expected_into_form(self) -> None:
        """打开页面时恢复上次保存的前缀和对比版本。"""
        try:
            prefix, expected = load_expected_versions(self._versions_path())
        except Exception as exc:
            self.batch_message.setText(str(exc))
            return
        if prefix:
            self.prefix_edit.setText(prefix)
        for name, edit in self._expected_edits.items():
            edit.setText(expected.get(name, ""))
        if expected:
            self.batch_message.setText("已载入上次保存的对比版本。留空项不参与对比。")

    def _collect_expected(self) -> dict[str, str]:
        return {name: edit.text().strip() for name, edit in self._expected_edits.items()}

    def _save_expected_from_form(self) -> None:
        prefix = self.prefix_edit.text().strip() or "PA"
        save_expected_versions(prefix, self._collect_expected(), self._versions_path())

    def use_current_as_expected(self) -> None:
        """用最近一次查询成功的设备填写对比版本，并保存。"""
        device = next((item for item in self._records if item.shadow_status == "ok"), None)
        if device is None:
            self.batch_message.setText("请先查询一台设备，再把它的版本设为对比版本。")
            return
        include_hardware = self.include_hardware_check.isChecked()
        software = {row.name: row.value for row in device.software_rows}
        hardware = {row.name: row.value for row in device.hardware_rows}
        for name, edit in self._expected_edits.items():
            if name in SOFTWARE_VERSION_LABELS:
                edit.setText(_row_value(software, name))
            elif include_hardware:
                edit.setText(_row_value(hardware, name))
            else:
                edit.setText("")
        try:
            self._save_expected_from_form()
        except Exception as exc:
            self.batch_message.setText("对比版本保存失败：" + str(exc))
            return
        scope = "软件和硬件版本" if include_hardware else "软件版本"
        self.batch_message.setText(f"已把 {device.sn} 的{scope}设为对比版本。留空项不参与对比。")

    def compare_prefix(self) -> None:
        """按前缀批量读影子，并与当前填写的对比版本核对。"""
        if self._batch_busy:
            return
        expected = self._collect_expected()
        if not any(expected.values()):
            self.batch_message.setText("请先设置对比版本：查询一台设备后点「设为对比版本」，或直接填写要核对的版本号。")
            return
        prefix = self.prefix_edit.text().strip() or "PA"
        self.prefix_edit.setText(prefix)
        try:
            self._save_expected_from_form()
        except Exception as exc:
            self.batch_message.setText("对比版本保存失败：" + str(exc))
            return
        self._batch_cancel = threading.Event()
        self._batch_busy = True
        self.batch_button.setEnabled(False)
        self.batch_button.setText("查询中…")
        self.stop_batch_button.setEnabled(True)
        self.batch_progress.setRange(0, 0)
        self.batch_status.setText("正在筛选并查询…")
        self.batch_message.setText(f"正在查询 SN 以 {prefix} 开头的设备。")
        self.match_edit.clear()
        self.mismatch_edit.clear()
        self.match_caption.setText("版本一致的 SN")
        self.mismatch_caption.setText("版本不同的 SN")
        threading.Thread(
            target=self._batch_worker,
            args=(prefix, expected),
            daemon=True,
            name="IotShadowBatch",
        ).start()

    def stop_batch(self) -> None:
        """停止尚未开始的查询。已经发出的请求会等它返回。"""
        if self._batch_cancel is not None:
            self._batch_cancel.set()
        self.stop_batch_button.setEnabled(False)
        self.batch_status.setText("正在停止…")

    def copy_matched_sns(self) -> None:
        """把版本一致的 SN 复制到剪贴板，每行一个。"""
        self._copy_sn_list(self.match_edit)

    def copy_mismatch_sns(self) -> None:
        """把版本不同的 SN 复制到剪贴板，每行一个。"""
        self._copy_sn_list(self.mismatch_edit)

    def _copy_sn_list(self, edit: QPlainTextEdit) -> None:
        text = edit.toPlainText().strip()
        if not text:
            self.batch_message.setText("没有可复制的 SN。")
            return
        QGuiApplication.clipboard().setText(text)
        count = len([line for line in text.splitlines() if line.strip()])
        self.batch_message.setText(f"已复制 {count} 个 SN。")

    def _batch_worker(self, prefix: str, expected: dict[str, str]) -> None:
        try:
            result = self._get_service().compare_by_sn_prefix(
                prefix,
                expected,
                on_progress=lambda done, total: self.parent.run_on_ui(self._show_batch_progress, done, total),
                cancel_event=self._batch_cancel,
            )
        except Exception as exc:
            message = exc.message if isinstance(exc, GatewayError) else str(exc)
            self.parent.run_on_ui(self._show_batch_error, message)
            return
        self.parent.run_on_ui(self._show_batch_result, result)

    def _show_batch_progress(self, done: int, total: int) -> None:
        self.batch_progress.setRange(0, max(total, 1))
        self.batch_progress.setValue(min(done, total))
        self.batch_status.setText(f"正在查询 {done} / {total}")

    def _show_batch_result(self, result: BatchCompareResult) -> None:
        self._set_batch_idle()
        self.batch_message.setText(result.message)
        self.match_edit.setPlainText("\n".join(result.matched_sns))
        self.mismatch_edit.setPlainText("\n".join(result.mismatched_sns))
        self.detail_edit.setPlainText(result.detail_text)
        self.match_caption.setText(f"版本一致的 SN（{len(result.matched_sns)}）")
        self.mismatch_caption.setText(f"版本不同的 SN（{len(result.mismatched_sns)}）")
        if result.total:
            self.batch_progress.setRange(0, result.total)
            self.batch_progress.setValue(result.checked)
            self.batch_status.setText(f"已核对 {result.checked} / {result.total}")
        else:
            self.batch_progress.setRange(0, 100)
            self.batch_progress.setValue(0)
            self.batch_status.setText("")

    def _show_batch_error(self, message: str) -> None:
        self._set_batch_idle()
        self.batch_progress.setRange(0, 100)
        self.batch_progress.setValue(0)
        self.batch_status.setText("批量查询失败")
        self.batch_message.setText("批量查询失败：" + message)

    def _set_batch_idle(self) -> None:
        self._batch_busy = False
        self.batch_button.setEnabled(True)
        self.batch_button.setText("一键查询并对比")
        self.stop_batch_button.setEnabled(False)

    def lookup_machine_sn(self) -> None:
        """按设备号在本地设备表里查出机器 SN，并填回 SN 输入框。"""
        if self._query_busy:
            return
        device_id = self.device_edit.text().strip()
        if not device_id:
            self.message_label.setText("请输入设备号。")
            return
        try:
            found = self._get_service().lookup_machine_sn(device_id)
        except Exception as exc:
            self.message_label.setText("查询机器 SN 失败：" + str(exc))
            return
        self._apply_machine_sn(found)

    def _apply_machine_sn(self, found: MachineSnLookup) -> None:
        self.message_label.setText(found.message)
        if found.status != "ok" or not found.sn or "、" in found.sn:
            return
        self.sn_edit.setText(found.sn)
        self.sn_edit.setFocus()
        self.sn_edit.selectAll()

    def query(self) -> None:
        """按当前输入的 SN 查询影子版本。输入设备号时会先换成机器 SN。"""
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
        if result.resolved_device:
            self.device_edit.setText(result.resolved_device)
        if result.resolved_device and result.sn and "、" not in result.sn:
            self.sn_edit.setText(result.sn)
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

    def get_service(self) -> DeviceQueryService:
        """供「NES 版本」页共用同一份设备列表和 AWS 连接。"""
        return self._get_service()

    def expected_versions(self) -> dict[str, str]:
        """当前填写的对比版本，供「NES 版本」页核对。"""
        return self._collect_expected()

    def show_synced_inventory(self) -> None:
        """别的子页拉取过设备列表后，更新这里显示的台数。"""
        if not self._refresh_busy:
            self._show_saved_inventory()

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
        """统计项横排：标题和数字同一行，不占一整块高度。"""
        layout.addWidget(QLabel(caption))
        value = QLabel("0")
        value.setStyleSheet("font-weight: 700;")
        layout.addWidget(value)
        return value

    @staticmethod
    def _thin_progress(bar: QProgressBar) -> None:
        """进度条收成一条细线，避免在列表中间占一整行高度。"""
        mark = current_palette().mark
        bar.setTextVisible(False)
        bar.setFixedHeight(4)
        bar.setStyleSheet(
            "QProgressBar { border: none; min-height: 4px; max-height: 4px; background: transparent; }"
            f"QProgressBar::chunk {{ background: {mark}; }}"
        )

    def _render_devices(self, devices: list[DeviceRecord]) -> None:
        while self.result_layout.count():
            item = self.result_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for index, device in enumerate(devices):
            block = QWidget()
            column = QVBoxLayout(block)
            column.setContentsMargins(0, 2, 0, 0)
            column.setSpacing(1)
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
        """版本结果按三列横排，不再一行只放一个版本。"""
        if not rows:
            return
        layout.addWidget(QLabel(title))
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(0)
        columns = 3
        for index, row in enumerate(rows):
            line = QLabel(f"{row.label}  {row.value}")
            line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            line.setWordWrap(False)
            grid.addWidget(line, index // columns, index % columns, Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(columns, 1)
        layout.addLayout(grid)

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
