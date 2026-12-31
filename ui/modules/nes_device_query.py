"""NES 版本：列出 NES 平台已入库的设备，或按 SN 批量查各模块版本。

挂在「云端版本」里的「NES 版本」子页，不占用串口，对平台只读。请求在后台线程执行，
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
from ui.qt_style import (
    PAD_PAGE,
    apply_compact_layout,
    mono_font,
    tune_form_control,
    tune_push_button,
)


class NesDeviceQueryModule:
    """NES 版本页：账号、SN 输入、筛选和结果表。"""

    def __init__(self, parent, notebook, *, settings: QSettings | None = None, client_factory=NesClient, account=None) -> None:
        self.parent = parent
        self.notebook = notebook
        self._settings = settings if settings is not None else QSettings("CNC4TestTool", "NesDeviceQuery")
        self._client_factory = client_factory
        self._account = account if account is not None else load_default_account()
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
            WrappingLabel("从 NES 平台查设备入库情况和各模块版本。版本是设备最后一次上报的值，离线设备不代表当前实际版本。")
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
        login.addStretch(1)
        layout.addLayout(login)

        query = QHBoxLayout()
        self.sn_edit = QPlainTextEdit()
        self.sn_edit.setFont(mono_font())
        self.sn_edit.setPlaceholderText("粘贴设备 SN，每行一个，也可以用逗号或空格分隔。漏写 PA 前缀也能查到。")
        self.sn_edit.setFixedHeight(72)
        query.addWidget(self.sn_edit, 1)
        buttons = QVBoxLayout()
        buttons.setSpacing(4)
        self.query_button = QPushButton("查询这些 SN")
        tune_push_button(self.query_button, role="primary", min_width=120)
        self.query_button.clicked.connect(lambda checked=False: self.query())
        buttons.addWidget(self.query_button)
        self.all_button = QPushButton("全部已入库设备")
        tune_push_button(self.all_button, role="primary", min_width=120)
        self.all_button.clicked.connect(lambda checked=False: self.query_all())
        buttons.addWidget(self.all_button)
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
        tools.addStretch(1)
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

        self.message_label = WrappingLabel("填写 NES 账号后，粘贴 SN 查询，或列出全部已入库设备。")
        self.message_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.message_label)

        self.table = QTableWidget(0, 0)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table, 1)
        self._fill([])

    # ---- 查询 ----

    def query(self) -> None:
        """查询输入框里的 SN。"""
        sns = parse_sns(self.sn_edit.toPlainText())
        if not sns:
            self.message_label.setText("请先粘贴要查询的 SN。")
            return
        self._load(lambda devices: self._show_matches(match_sns(sns, devices)))

    def query_all(self) -> None:
        """列出全部已入库设备。"""
        self._load(self._show_all)

    def _load(self, done) -> None:
        if self._busy:
            return
        username = self.user_edit.text().strip()
        password = self.password_edit.text()
        if not username or not password:
            self.message_label.setText("请先填写 NES 账号和密码。")
            return
        client = self._client
        if client is None or (client.username, client.password) != (username, password):
            client = self._client = self._client_factory(username, password)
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

    def _fill(self, matches: list[SnMatch]) -> None:
        columns = module_columns(match.device for match in matches if match.device)
        self._module_keys = [key for key, _label in columns]
        header = ["SN", "状态", *(label for _key, label in columns), "最后在线", "入库时间"]
        self.table.setColumnCount(len(header))
        self.table.setHorizontalHeaderLabels(header)
        self.table.setRowCount(len(matches))
        for row, match in enumerate(matches):
            device = match.device
            if device is None:
                note = "未入库"
                if match.similar:
                    note += "，相近：" + "、".join(match.similar)
                cells = [match.query, note] + [""] * (len(header) - 2)
            else:
                cells = [
                    device.sn,
                    device.status,
                    *(device.version_text(key) for key in self._module_keys),
                    device.last_seen_at,
                    device.created_at,
                ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        self._apply_filter()

    def _apply_filter(self) -> None:
        """只显示所选模块版本包含输入内容的行。"""
        wanted = self.version_edit.text().strip().casefold()
        column = 2 + self._module_keys.index(self.module_combo.currentData())
        for row in range(self.table.rowCount()):
            text = self.table.item(row, column).text().casefold()
            self.table.setRowHidden(row, bool(wanted) and wanted not in text)
        if self._summary:
            shown = f" 筛选后显示 {len(self._visible_rows())} 行。" if wanted else ""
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
        path, _filter = QFileDialog.getSaveFileName(self._tab, "导出 CSV", "NES设备版本.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            write_csv(path, self._header(), rows)
        except OSError as exc:
            self.message_label.setText(f"导出失败：{exc}")
            return
        self.message_label.setText(f"已导出 {len(rows)} 行：{path}")
