"""NES 版本：合并 AWS 和 NES 的设备，列出全部，或按 SN 批量查各模块版本。

挂在「云端版本」里的「NES 版本」子页，不占用串口，对两个平台都只读。请求在后台线程执行，
结果经 ``parent.run_on_ui`` 回到主线程。
"""
from __future__ import annotations

import threading
from collections import Counter

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.nes_aws_merge import QueryOutcome, query_devices
from core.nes_device_detail import DeviceRef, compare_versions
from core.nes_device_query import (
    MODULE_LABELS,
    NesAuthError,
    NesClient,
    NesDevice,
    NesError,
    SnMatch,
    load_default_account,
    match_sns,
    module_columns,
    parse_sns,
    write_csv,
)
from ui.modules.iot_shadow_query import WrappingLabel
from ui.modules.nes_device_dialog import NesDeviceDialog
from ui.qt_style import (
    PAD_PAGE,
    apply_compact_layout,
    mono_font,
    tune_form_control,
    tune_push_button,
)


class NesDeviceQueryModule:
    """NES 版本页：账号、SN 输入、筛选和结果表。"""

    def __init__(self, parent, notebook, *, settings: QSettings | None = None, client_factory=NesClient, account=None, aws_service=None, on_aws_synced=None, expected_versions=dict) -> None:
        self.parent = parent
        self.notebook = notebook
        self._settings = settings if settings is not None else QSettings("CNC4TestTool", "NesDeviceQuery")
        self._client_factory = client_factory
        self._account = account if account is not None else load_default_account()
        # 返回 DeviceQueryService 的函数，与「查询」子页共用；为空时只查 NES。
        self._aws_service = aws_service
        self._on_aws_synced = on_aws_synced
        # 返回对比版本（影子字段名 → 版本）的函数。
        self._expected_versions = expected_versions
        self._matches: list[SnMatch] = []
        self._dialogs: list[NesDeviceDialog] = []
        self._cancel = threading.Event()
        self._client: NesClient | None = None
        self._busy = False
        self._summary = ""
        self.create_tab()

    def create_tab(self) -> None:
        """创建 NES 版本子页。打开页面不会联网，点查询才登录。"""
        tab = QWidget()
        self._tab = tab
        self.notebook.addTab(tab, "NES 版本")
        layout = QVBoxLayout(tab)
        apply_compact_layout(layout, margins=(PAD_PAGE[0], 2, PAD_PAGE[0], 2), spacing=4)
        layout.addWidget(
            WrappingLabel("查询时先从 AWS 拉取最新设备列表（最全），再读各模块版本，并合并 NES 的入库和在线状态。版本以 AWS 为准，AWS 没有的用 NES 的；都是设备最后一次上报的值，不代表当前实际版本。")
        )

        login = QHBoxLayout()
        login.addWidget(QLabel("NES 账号"))
        # 本机保存过的优先，否则用默认账号；默认密码只配默认账号。
        default_user, default_password = self._account
        username = str(self._settings.value("username", "") or "") or default_user
        saved_password = str(self._settings.value("password", "") or "")
        password = saved_password or (default_password if username == default_user else "")
        self.user_edit = QLineEdit(username)
        tune_form_control(self.user_edit, chars=12, max_chars=18)
        login.addWidget(self.user_edit)
        login.addWidget(QLabel("密码"))
        self.password_edit = QLineEdit(password)
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        tune_form_control(self.password_edit, chars=12, max_chars=18)
        login.addWidget(self.password_edit)
        self.remember_check = QCheckBox("记住密码")
        self.remember_check.setToolTip("密码以明文保存在本机当前用户的设置里，公用电脑不要勾选")
        self.remember_check.setChecked(bool(saved_password))
        self.remember_check.toggled.connect(self._remember_toggled)
        login.addWidget(self.remember_check)
        self.aws_check = QCheckBox("同时查 AWS（设备最全）")
        self.aws_check.setToolTip("取消勾选后只查 NES 已入库的设备，速度更快")
        self.aws_check.setChecked(self._aws_service is not None)
        self.aws_check.setVisible(self._aws_service is not None)
        login.addWidget(self.aws_check)
        login.addStretch(1)
        layout.addLayout(login)

        query = QHBoxLayout()
        self.sn_edit = QPlainTextEdit()
        self.sn_edit.setFont(mono_font())
        self.sn_edit.setPlaceholderText("粘贴设备 SN，每行一个，也可以用逗号或空格分隔。漏写 PA 前缀也能查到。")
        self.sn_edit.setFixedHeight(104)
        query.addWidget(self.sn_edit, 1)
        buttons = QVBoxLayout()
        buttons.setSpacing(4)
        self.query_button = QPushButton("查询这些 SN")
        tune_push_button(self.query_button, role="primary", min_width=120)
        self.query_button.clicked.connect(lambda checked=False: self.query())
        buttons.addWidget(self.query_button)
        self.all_button = QPushButton("全部设备")
        tune_push_button(self.all_button, role="primary", min_width=120)
        self.all_button.clicked.connect(lambda checked=False: self.query_all())
        buttons.addWidget(self.all_button)
        self.stop_button = QPushButton("停止")
        tune_push_button(self.stop_button, role="compact", min_width=120)
        self.stop_button.setEnabled(False)
        self.stop_button.setVisible(self._aws_service is not None)
        self.stop_button.clicked.connect(lambda checked=False: self.stop())
        buttons.addWidget(self.stop_button)
        buttons.addStretch(1)
        query.addLayout(buttons)
        layout.addLayout(query)

        tools = QHBoxLayout()
        tools.addWidget(QLabel("筛选"))
        self.module_combo = QComboBox()
        for key, label in MODULE_LABELS.items():
            self.module_combo.addItem(label, key)
        self.module_combo.currentIndexChanged.connect(lambda index: self._apply_filter())
        tools.addWidget(self.module_combo)
        self.version_edit = QLineEdit()
        self.version_edit.setPlaceholderText("版本包含，例如 1.1.69")
        tune_form_control(self.version_edit, chars=20, max_chars=26)
        self.version_edit.textChanged.connect(lambda text: self._apply_filter())
        tools.addWidget(self.version_edit)
        self.mismatch_check = QCheckBox("只看版本不一致")
        self.mismatch_check.setToolTip("对比版本在「查询」子页的「批量核对」里填写，留空的不对比；硬件版本不在这里核对")
        self.mismatch_check.toggled.connect(lambda checked: self._apply_filter())
        tools.addWidget(self.mismatch_check)
        tools.addStretch(1)
        self.detail_button = QPushButton("设备详情")
        self.detail_button.setToolTip("也可以直接双击表格里的设备")
        tune_push_button(self.detail_button, role="compact", min_width=72)
        self.detail_button.clicked.connect(lambda checked=False: self.open_detail(self.table.currentRow()))
        tools.addWidget(self.detail_button)
        self.copy_sn_button = QPushButton("复制 SN")
        tune_push_button(self.copy_sn_button, role="compact", min_width=72)
        self.copy_sn_button.clicked.connect(lambda checked=False: self.copy_sns())
        tools.addWidget(self.copy_sn_button)
        self.copy_button = QPushButton("复制表格")
        tune_push_button(self.copy_button, role="compact", min_width=72)
        self.copy_button.clicked.connect(lambda checked=False: self.copy_table())
        tools.addWidget(self.copy_button)
        self.export_button = QPushButton("导出 CSV")
        tune_push_button(self.export_button, role="compact", min_width=72)
        self.export_button.clicked.connect(lambda checked=False: self.export_csv())
        tools.addWidget(self.export_button)
        layout.addLayout(tools)

        self.message_label = WrappingLabel("粘贴 SN 查询，或列出全部设备。")
        self.message_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.message_label)

        self.table = QTableWidget(0, 0)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.cellDoubleClicked.connect(lambda row, column: self.open_detail(row))
        layout.addWidget(self.table, 1)
        self.notebook.currentChanged.connect(self._tab_changed)
        self._fill([])

    # ---- 查询 ----

    def query(self) -> None:
        """查询输入框里的 SN。"""
        sns = parse_sns(self.sn_edit.toPlainText())
        if not sns:
            self.message_label.setText("请先粘贴要查询的 SN。")
            return
        if self.aws_check.isChecked():
            self._load_merged(sns)
        else:
            self._load(lambda devices: self._show_matches(match_sns(sns, devices)))

    def query_all(self) -> None:
        """列出全部设备。勾选 AWS 时要逐台读版本，约两千台，可以中途停止。"""
        if self.aws_check.isChecked():
            self._load_merged(None)
        else:
            self._load(self._show_all)

    def stop(self) -> None:
        """停止逐台读取 AWS 版本，已读到的照常显示。"""
        self._cancel.set()
        self.stop_button.setEnabled(False)

    def _load_merged(self, sns: list[str] | None) -> None:
        if self._busy:
            return
        client = self._current_client()
        try:
            service = self._aws_service()
        except Exception as exc:
            self.message_label.setText(f"AWS 配置读取失败：{exc}")
            return
        cancel = self._cancel = threading.Event()
        self._set_busy(True)
        self.stop_button.setEnabled(True)

        def show(text: str) -> None:
            self.parent.run_on_ui(lambda: self.message_label.setText(text))

        def task() -> None:
            outcome: QueryOutcome | None = None
            error: Exception | None = None
            try:
                outcome = query_devices(service, client, sns, show, cancel)
            except Exception as exc:
                error = exc
            self.parent.run_on_ui(lambda: self._finish_merged(client, outcome, error))

        threading.Thread(target=task, daemon=True).start()

    def _finish_merged(self, client, outcome: QueryOutcome | None, error: Exception | None) -> None:
        self._set_busy(False)
        self._summary = ""
        if outcome is None or not (outcome.nes_loaded or outcome.aws_loaded):
            self._fill([])
            self.message_label.setText(f"查询失败：{error}" if outcome is None else " ".join(outcome.warnings))
            return
        if outcome.nes_loaded:
            self._save_account(client.username, client.password)
        if outcome.aws_loaded and self._on_aws_synced is not None:
            self._on_aws_synced()
        found = [match.device for match in outcome.matches if match.device is not None]
        missing = len(outcome.matches) - len(found)
        text = f"AWS 共 {outcome.aws_total} 台。" if outcome.aws_loaded else ""
        text += f"查到 {len(found)} 台"
        if outcome.nes_loaded:
            text += f"，其中 NES 已入库 {sum(1 for device in found if device.nes is not None)} 台"
        text += f"，未找到 {missing} 个。" if missing else "。"
        if outcome.cancelled:
            text += f"已停止，{outcome.unread} 台没有读到 AWS 版本。"
        elif outcome.unread:
            text += f"{outcome.unread} 台 AWS 版本读取失败"
            text += f"（{outcome.read_error}）。" if outcome.read_error else "。"
        self._summary = " ".join([text, *outcome.warnings])
        self._fill(outcome.matches, merged=True)

    def _current_client(self) -> NesClient | None:
        """按输入框里的账号取客户端，账号没变时沿用已有登录。没填全时返回 None。"""
        username = self.user_edit.text().strip()
        password = self.password_edit.text()
        if not username or not password:
            return None
        client = self._client
        if client is None or (client.username, client.password) != (username, password):
            client = self._client = self._client_factory(username, password)
        return client

    def _load(self, done) -> None:
        if self._busy:
            return
        client = self._current_client()
        if client is None:
            self.message_label.setText("请先填写 NES 账号和密码。")
            return
        self._set_busy(True)
        self.message_label.setText("正在查询 NES 平台…")

        def task() -> None:
            devices: list[NesDevice] = []
            error: Exception | None = None
            try:
                devices = client.list_devices()
            except Exception as exc:
                error = exc
            self.parent.run_on_ui(lambda: self._finish(done, client, devices, error))

        threading.Thread(target=task, daemon=True).start()

    def _finish(self, done, client, devices, error) -> None:
        self._set_busy(False)
        if error is not None:
            # 清掉上一次的结果，避免把旧数据当成这次查到的。
            self._fill([])
            if isinstance(error, NesAuthError):
                text = f"NES 登录失败：{error}"
            elif isinstance(error, NesError):
                text = str(error)
            else:
                text = f"查询失败：{error}"
            self._summary = ""
            self.message_label.setText(text)
            return
        self._save_account(client.username, client.password)
        done(devices)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.query_button.setEnabled(not busy)
        self.all_button.setEnabled(not busy)
        if not busy:
            self.stop_button.setEnabled(False)

    def _save_account(self, username: str, password: str) -> None:
        self._settings.setValue("username", username)
        if self.remember_check.isChecked():
            self._settings.setValue("password", password)
        else:
            self._settings.remove("password")

    def _remember_toggled(self, checked: bool) -> None:
        if not checked:
            self._settings.remove("password")

    # ---- 显示 ----

    def _show_all(self, devices: list[NesDevice]) -> None:
        counts = Counter(device.status for device in devices)
        detail = "，".join(f"{name} {counts[name]}" for name in ("在线", "离线", "未激活", "已停用") if counts[name])
        self._summary = f"已入库 {len(devices)} 台" + (f"：{detail}。" if detail else "。")
        self._fill([SnMatch(device.sn, device) for device in devices])

    def _show_matches(self, matches: list[SnMatch]) -> None:
        missing = sum(1 for match in matches if match.device is None)
        self._summary = f"查到 {len(matches) - missing} 台" + (f"，未入库 {missing} 个。" if missing else "。")
        self._fill(matches)

    def _fill(self, matches: list[SnMatch], *, merged: bool = False) -> None:
        """填表。``merged`` 时设备是 MergedDevice，多出来源、设备号和 AWS 上报时间三列。"""
        self._matches = matches
        columns = module_columns(match.device for match in matches if match.device)
        self._module_keys = [key for key, _label in columns]
        lead = ["SN", "状态", "来源", "设备号", "版本对比"] if merged else ["SN", "状态", "版本对比"]
        self._module_offset = len(lead)
        header = [*lead, *(label for _key, label in columns)]
        header += ["AWS 上报时间", "NES 最后在线", "NES 入库时间"] if merged else ["最后在线", "入库时间"]
        self.table.setColumnCount(len(header))
        self.table.setHorizontalHeaderLabels(header)
        self.table.setRowCount(len(matches))
        for row, match in enumerate(matches):
            device = match.device
            if device is None:
                note = "未找到" if merged else "未入库"
                if match.similar:
                    note += "，相近：" + "、".join(match.similar)
                cells = [match.query, note] + [""] * (len(header) - 2)
            else:
                cells = [
                    device.sn,
                    device.status,
                    *((device.source, device.device_id) if merged else ()),
                    "",
                    *(device.version_text(key) for key in self._module_keys),
                    *((device.aws_time,) if merged else ()),
                    device.last_seen_at,
                    device.created_at,
                ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, column, item)
        self._update_compare()
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(self._module_offset - 1, min(self.table.columnWidth(self._module_offset - 1), 360))
        self._apply_filter()

    def _update_compare(self) -> None:
        """按当前填写的对比版本重算「版本对比」列。"""
        expected = self._expected_versions()
        for row, match in enumerate(self._matches):
            text = compare_versions(match.device, expected) if match.device is not None else ""
            item = self.table.item(row, self._module_offset - 1)
            item.setText(text)
            item.setToolTip(text)

    def _tab_changed(self, index: int) -> None:
        # 对比版本在「查询」子页填写，切回来时重新核对。
        if self.notebook.widget(index) is self._tab and self._matches:
            self._update_compare()
            self._apply_filter()

    def open_detail(self, row: int) -> None:
        """打开一台设备的详情窗口。"""
        if not 0 <= row < len(self._matches):
            self.message_label.setText("请先在表格里选一台设备。")
            return
        match = self._matches[row]
        if match.device is None:
            self.message_label.setText(f"{match.query} 没有找到对应的设备。")
            return
        client = self._current_client()
        if client is None:
            self.message_label.setText("设备详情来自 NES，请先填写 NES 账号和密码。")
            return
        device = match.device
        if isinstance(device, NesDevice):
            ref = DeviceRef(device.sn, device.device_id)
        else:
            ref = DeviceRef(device.sn, device.nes.device_id if device.nes is not None else "", device.device_id)
        dialog = NesDeviceDialog(self.parent, client, ref, self._tab)
        self._dialogs.append(dialog)
        dialog.finished.connect(lambda result: self._dialogs.remove(dialog))
        dialog.show()

    def _apply_filter(self) -> None:
        """只显示所选模块版本包含输入内容的行，可再限定为版本不一致的。"""
        only_mismatch = self.mismatch_check.isChecked()
        wanted = self.version_edit.text().strip().casefold()
        column = self._module_offset + self._module_keys.index(self.module_combo.currentData())
        for row in range(self.table.rowCount()):
            text = self.table.item(row, column).text().casefold()
            hidden = bool(wanted) and wanted not in text
            if only_mismatch and not self.table.item(row, self._module_offset - 1).text().startswith("不一致"):
                hidden = True
            self.table.setRowHidden(row, hidden)
        if self._summary:
            shown = f" 筛选后显示 {len(self._visible_rows())} 行。" if wanted or only_mismatch else ""
            if only_mismatch and not any(self._expected_versions().values()):
                shown += "还没有填写对比版本，请在「查询」子页的「批量核对」里填写。"
            self.message_label.setText(self._summary + shown)

    def _visible_rows(self) -> list[list[str]]:
        return [
            [self.table.item(row, column).text() for column in range(self.table.columnCount())]
            for row in range(self.table.rowCount())
            if not self.table.isRowHidden(row)
        ]

    def _header(self) -> list[str]:
        return [self.table.horizontalHeaderItem(column).text() for column in range(self.table.columnCount())]

    # ---- 复制与导出（只包含当前显示的行） ----

    def _rows_or_hint(self) -> list[list[str]]:
        rows = self._visible_rows()
        if not rows:
            self.message_label.setText("表格里没有可复制或导出的内容。")
        return rows

    def copy_sns(self) -> None:
        rows = self._rows_or_hint()
        if rows:
            QGuiApplication.clipboard().setText("\n".join(row[0] for row in rows))
            self.message_label.setText(f"已复制 {len(rows)} 个 SN。")

    def copy_table(self) -> None:
        rows = self._rows_or_hint()
        if rows:
            QGuiApplication.clipboard().setText("\n".join("\t".join(row) for row in [self._header(), *rows]))
            self.message_label.setText(f"已复制 {len(rows)} 行，可直接粘贴到 Excel。")

    def export_csv(self) -> None:
        rows = self._rows_or_hint()
        if not rows:
            return
        path, _filter = QFileDialog.getSaveFileName(self._tab, "导出 CSV", "设备版本.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            write_csv(path, self._header(), rows)
        except OSError as exc:
            self.message_label.setText(f"导出失败：{exc}")
            return
        self.message_label.setText(f"已导出 {len(rows)} 行：{path}")
