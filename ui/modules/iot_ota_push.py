"""推送 OTA：选择已发布分组，核对版本后推到指定 SN。

挂在「云端版本」里的「推送 OTA」子页。不占用串口。查询和创建作业都在后台线程，
结果经 ``parent.run_on_ui`` 回到主线程。凭证与查询页相同。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.iot_ota_push import (
    GROUP_PAGE_SIZE,
    OtaPreflight,
    OtaPushError,
    OtaPushService,
    build_service,
    copy_group_name,
    explain_error,
    group_page,
    parse_sns,
    version_sections,
)
from ui.modules.iot_shadow_query import WrappingLabel
from ui.qt_style import (
    PAD_PAGE,
    apply_compact_layout,
    mono_font,
    tune_push_button,
)


class IotOtaPushModule:
    """推送 OTA 页：刷新分组、核对版本、检查设备、确认后创建作业。"""

    def __init__(self, parent, notebook) -> None:
        self.parent = parent
        self.notebook = notebook
        self._service: OtaPushService | None = None
        self._busy = False
        self._started = False
        self._groups: list[str] = []
        self._selected = ""
        self._filter = ""
        self._page = 1
        self._revision = ""
        self._preflight: OtaPreflight | None = None
        self._prefix = "cnc-lab/"
        self._remaining = 0
        self._timer: QTimer | None = None
        self.create_tab()

    def _get_service(self) -> OtaPushService:
        if self._service is None:
            self._service = build_service()
            self._prefix = self._service.config.release_prefix
        return self._service

    def create_tab(self) -> None:
        """创建推送 OTA 子页。分组在主窗口调用 ``start`` 后再向服务器要。"""
        tab = QWidget()
        self._tab = tab
        self.notebook.addTab(tab, "推送 OTA")
        self._timer = QTimer(tab)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        layout = QVBoxLayout(tab)
        apply_compact_layout(layout, margins=(PAD_PAGE[0], 2, PAD_PAGE[0], 2), spacing=4)

        body = QHBoxLayout()
        body.setSpacing(8)
        layout.addLayout(body, 1)

        left = QVBoxLayout()
        left.setSpacing(4)
        left.addWidget(self._title("发布分组"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("筛选分组，例如 alpha8")
        self.filter_edit.textChanged.connect(self._filter_changed)
        left.addWidget(self.filter_edit)
        self.group_list = QListWidget()
        self.group_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.group_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.group_list.itemClicked.connect(self._group_clicked)
        left.addWidget(self.group_list, 1)
        pager = QHBoxLayout()
        self.prev_button = QPushButton("上一页")
        tune_push_button(self.prev_button, min_width=64)
        self.prev_button.clicked.connect(lambda checked=False: self._show_page(self._page - 1))
        pager.addWidget(self.prev_button)
        self.page_label = QLabel("第 1 / 1 页")
        pager.addWidget(self.page_label, 1)
        self.next_button = QPushButton("下一页")
        tune_push_button(self.next_button, min_width=64)
        self.next_button.clicked.connect(lambda checked=False: self._show_page(self._page + 1))
        pager.addWidget(self.next_button)
        left.addLayout(pager)
        self.groups_message = WrappingLabel("正在准备分组列表。")
        left.addWidget(self.groups_message)
        body.addLayout(left, 2)

        right = QVBoxLayout()
        right.setSpacing(4)
        head = QHBoxLayout()
        self.selected_label = WrappingLabel("当前分组：请选择分组")
        head.addWidget(self.selected_label, 1)
        self.copy_button = QPushButton("复制名称")
        tune_push_button(self.copy_button, min_width=72)
        self.copy_button.clicked.connect(self.copy_group_name)
        head.addWidget(self.copy_button)
        self.reload_button = QPushButton("重新加载版本")
        tune_push_button(self.reload_button, min_width=96)
        self.reload_button.clicked.connect(lambda checked=False: self.load_release(True))
        head.addWidget(self.reload_button)
        self.refresh_button = QPushButton("刷新分组")
        tune_push_button(self.refresh_button, min_width=88)
        self.refresh_button.clicked.connect(lambda checked=False: self.load_groups(True))
        head.addWidget(self.refresh_button)
        right.addLayout(head)
        self.detail_message = WrappingLabel("选择左侧分组后，这里显示软件、固件和配件版本。")
        right.addWidget(self.detail_message)
        self.version_text = QPlainTextEdit()
        self.version_text.setReadOnly(True)
        self.version_text.setFont(mono_font())
        self.version_text.setPlaceholderText("版本信息")
        right.addWidget(self.version_text, 1)
        body.addLayout(right, 3)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        sn_col = QVBoxLayout()
        sn_col.setSpacing(2)
        sn_col.addWidget(QLabel("目标设备 SN"))
        self.sn_edit = QPlainTextEdit()
        self.sn_edit.setFont(mono_font())
        self.sn_edit.setPlaceholderText("每行一个 SN，也可以用逗号或空格分隔")
        self.sn_edit.setFixedHeight(64)
        self.sn_edit.textChanged.connect(self._sns_changed)
        sn_col.addWidget(self.sn_edit)
        bottom.addLayout(sn_col, 2)
        msg_col = QVBoxLayout()
        msg_col.setSpacing(2)
        msg_col.addWidget(QLabel("结果"))
        self.message_text = QPlainTextEdit()
        self.message_text.setReadOnly(True)
        self.message_text.setFont(mono_font())
        self.message_text.setFixedHeight(64)
        msg_col.addWidget(self.message_text)
        bottom.addLayout(msg_col, 3)
        actions = QVBoxLayout()
        actions.setSpacing(4)
        actions.addStretch(1)
        self.check_button = QPushButton("检查设备")
        tune_push_button(self.check_button, min_width=88)
        self.check_button.clicked.connect(lambda checked=False: self.check_devices())
        actions.addWidget(self.check_button)
        self.push_button = QPushButton("推送 OTA")
        tune_push_button(self.push_button, role="primary", min_width=88)
        self.push_button.clicked.connect(lambda checked=False: self.push())
        actions.addWidget(self.push_button)
        bottom.addLayout(actions)
        layout.addLayout(bottom)
        self._sync_buttons()

    def start_when_opened(self) -> None:
        """第一次切到本页时才执行 ``start``，不打开就不访问 AWS。"""
        self.notebook.currentChanged.connect(self._on_tab_changed)

    def _on_tab_changed(self, index: int) -> None:
        if self._started or index < 0 or self.notebook.widget(index) is not self._tab:
            return
        self._started = True
        self.start()

    def start(self) -> None:
        """页面挂上之后再去列分组，避免建页时访问 AWS。"""
        self.load_groups(False)

    def load_groups(self, force: bool) -> None:
        """后台读取发布分组。强制刷新受 60 秒冷却限制。"""
        if self._busy:
            return
        self._set_busy(True)
        self.groups_message.setText("正在查询服务器分组，请稍候…")

        def work():
            return self._get_service().list_groups(force)

        self._run(work, self._groups_loaded)

    def load_release(self, force: bool) -> None:
        """后台读取当前分组的软件、固件和配件版本。"""
        group = self._selected_group()
        if not group or self._busy:
            return
        self._set_busy(True)
        self._clear_check()
        self.detail_message.setText("正在加载该分组的软件、固件与配件版本…")

        def work():
            return self._get_service().get_release(group, force)

        self._run(work, self._release_loaded)

    def check_devices(self) -> None:
        """后台核对 SN、发布内容和设备上未完成的作业。"""
        group = self._selected_group()
        if not group or not self._revision or self._busy:
            return
        try:
            sns = parse_sns(self.sn_edit.toPlainText())
        except OtaPushError as exc:
            self._show_message(explain_error(exc))
            return
        self._set_busy(True)
        self._clear_check()
        self._show_message("正在核对发布内容及所有设备的任务状态…")

        def work():
            return self._get_service().preflight(sns, group, self._revision)

        self._run(work, self._check_loaded)

    def push(self) -> None:
        """确认后再次核对，然后创建 IoT 作业。"""
        preflight = self._preflight
        if preflight is None or self._busy:
            return
        text = (
            f"将所选发布版本推送至 {len(preflight.things)} 台设备。\n"
            f"{preflight.group}\n"
            "提交前将再次核对发布内容与设备任务状态。"
        )
        answer = QMessageBox.question(
            self._tab,
            "确认推送 OTA",
            text,
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Ok:
            return
        self._set_busy(True)
        self._show_message("正在复核并创建 OTA 任务，请稍候…")
        sns = list(preflight.sns)
        group = preflight.group
        revision = preflight.revision
        things = [str(item["thing_name"]) for item in preflight.things]

        def work():
            return self._get_service().push(sns, group, revision, things)

        self._run(work, self._push_loaded)

    def copy_group_name(self) -> None:
        """复制去掉发布目录前缀后的分组名。"""
        group = self._selected_group()
        if not group:
            return
        QGuiApplication.clipboard().setText(copy_group_name(group, self._prefix))

    def _run(self, work, done) -> None:
        def task() -> None:
            try:
                result = work()
                error = None
            except Exception as exc:
                result = None
                error = exc
            self.parent.run_on_ui(lambda: self._finish(done, result, error))

        threading.Thread(target=task, daemon=True).start()

    def _finish(self, done, result, error) -> None:
        self._set_busy(False)
        if error is not None:
            self._show_failure(error)
            return
        done(result)

    def _groups_loaded(self, result) -> None:
        self._groups = list(result["groups"])
        self._remaining = int(result.get("remaining_seconds") or 0)
        self._prefix = self._get_service().config.release_prefix
        if self._selected not in self._groups:
            self._selected = ""
            self._revision = ""
            self.version_text.clear()
            self.detail_message.setText("")
        visible = self._visible_groups()
        if self._selected in visible:
            self._page = visible.index(self._selected) // GROUP_PAGE_SIZE + 1
        else:
            self._page = 1
        self._render_groups()
        self.groups_message.setText(result.get("message") or "")
        self._arm_timer()
        self._sync_buttons()

    def _visible_groups(self) -> list[str]:
        needle = self._filter.strip().casefold()
        if not needle:
            return list(self._groups)
        return [name for name in self._groups if needle in name.casefold()]

    def _filter_changed(self, text: str) -> None:
        self._filter = text
        self._page = 1
        if hasattr(self, "group_list"):
            self._render_groups()
            self._sync_buttons()

    def _show_page(self, page: int) -> None:
        _rows, current, _total = group_page(self._visible_groups(), page)
        self._page = current
        self._render_groups()
        self._sync_buttons()

    def _render_groups(self) -> None:
        visible = self._visible_groups()
        rows, current, total = group_page(visible, self._page)
        self._page = current
        self.group_list.blockSignals(True)
        self.group_list.clear()
        for name in rows:
            item = QListWidgetItem(name)
            item.setToolTip(name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.group_list.addItem(item)
            if name == self._selected:
                self.group_list.setCurrentItem(item)
        self.group_list.blockSignals(False)
        self.page_label.setText(f"第 {current} / {total} 页，共 {len(visible)} 个")
        shown = self._selected or "请选择分组"
        self.selected_label.setText("当前分组：" + shown)

    def _release_loaded(self, release) -> None:
        self._revision = release.revision
        self._prefix = self._get_service().config.release_prefix
        lines = []
        for section in version_sections(release.versions):
            lines.append(section["title"])
            for row in section["rows"]:
                lines.append(f"{row['label']}：{row['value']}")
            lines.append("")
        self.version_text.setPlainText("\n".join(lines).strip())
        self.detail_message.setText(f"分组版本加载成功：{release.group}")
        self._sync_buttons()

    def _check_loaded(self, result: OtaPreflight) -> None:
        try:
            current_sns = parse_sns(self.sn_edit.toPlainText())
        except OtaPushError:
            current_sns = []
        if current_sns != result.sns or self._selected_group() != result.group:
            self._clear_check()
            self._show_message("输入已变更，请重新检查设备")
            return
        self._preflight = result
        lines = [f"已检查 {len(result.sns)} 个 SN，对应 {len(result.things)} 台设备，可以推送。"]
        for thing in result.things:
            lines.append(f"{thing['thing_name']}  ·  SN " + "、".join(thing["sns"]))
        self._show_message("\n".join(lines))
        self._sync_buttons()

    def _push_loaded(self, result) -> None:
        self._preflight = None
        self._show_message(f"任务已创建，目标设备 {len(result.thing_names)} 台。\n任务编号：{result.job_id}")
        self._sync_buttons()

    def _show_failure(self, exc: Exception) -> None:
        text = explain_error(exc)
        if isinstance(exc, OtaPushError) and exc.code == "ReleaseChanged":
            self._revision = ""
            self.version_text.clear()
            self.detail_message.setText(text)
        elif isinstance(exc, OtaPushError) and exc.code == "RefreshCooldown":
            self._remaining = int(getattr(exc, "remaining_seconds", 0) or 0)
            self.groups_message.setText("分组查询失败：" + text)
            self._arm_timer()
        elif isinstance(exc, OtaPushError) and exc.code == "JobCreationUncertain":
            self._show_message("OTA 创建结果未确认：" + text)
        else:
            if self.groups_message.text().startswith("正在查询"):
                self.groups_message.setText("分组查询失败：" + text)
            elif self.detail_message.text().startswith("正在加载"):
                self.detail_message.setText("分组版本加载失败：" + text)
            else:
                self._show_message(text)
        self._clear_check()
        self._sync_buttons()

    def _group_clicked(self, item: QListWidgetItem) -> None:
        group = str(item.data(Qt.ItemDataRole.UserRole) or item.text())
        if group == self._selected:
            return
        self._selected = group
        self.selected_label.setText("当前分组：" + group)
        self._clear_check()
        self._sync_buttons()
        self.load_release(False)

    def _sns_changed(self) -> None:
        if self._preflight is not None:
            self._clear_check()
            self._show_message("输入已变更，请重新检查设备")
        self._sync_buttons()

    def _tick(self) -> None:
        if self._remaining > 0:
            self._remaining -= 1
        if self._remaining <= 0 and self._timer is not None:
            self._timer.stop()
        self._sync_buttons()

    def _arm_timer(self) -> None:
        if self._timer is None:
            return
        if self._remaining > 0:
            self._timer.start()
        else:
            self._timer.stop()
        self._sync_buttons()

    def _selected_group(self) -> str:
        return self._selected.strip()

    def _clear_check(self) -> None:
        self._preflight = None

    def _show_message(self, text: str) -> None:
        self.message_text.setPlainText(text)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        has_group = bool(self._selected_group())
        has_sns = bool(self.sn_edit.toPlainText().strip()) if hasattr(self, "sn_edit") else False
        self.copy_button.setEnabled(has_group and not self._busy)
        self.refresh_button.setEnabled(not self._busy and self._remaining <= 0)
        self.refresh_button.setText(f"{self._remaining} 秒后可刷新" if self._remaining > 0 else "刷新分组")
        self.reload_button.setEnabled(has_group and not self._busy)
        self.group_list.setEnabled(not self._busy)
        self.filter_edit.setReadOnly(self._busy)
        _rows, current, total = group_page(self._visible_groups(), self._page)
        self.prev_button.setEnabled(not self._busy and current > 1)
        self.next_button.setEnabled(not self._busy and current < total)
        self.sn_edit.setReadOnly(self._busy)
        self.check_button.setEnabled(bool(self._revision) and has_sns and not self._busy)
        self.check_button.setText("正在处理…" if self._busy else "检查设备")
        self.push_button.setEnabled(self._preflight is not None and not self._busy)

    def _title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("font-weight: 700;")
        return label
