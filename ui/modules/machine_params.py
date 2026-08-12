"""主控机器参数 ``$$`` 独立页：协议表展示、查询与写入。"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.machine_param_settings import (
    DEFAULT_MACHINE_PARAM_VALUES,
    iter_default_machine_param_commands,
    iter_machine_param_spec_rows,
    parse_dollar_settings_from_rx,
)
from ui.qt_style import PAD_PAGE, apply_compact_layout, make_scroll_text
from ui.qt_widget_shims import QPushButton


class MachineParamsModule:
    def __init__(self, parent, notebook, send_command_async, log):
        """初始化机器参数页的依赖、结果区和参数缓存。"""
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.log = log
        self.result_text = None
        self._param_tree = None
        self._param_status_label = None
        self._param_tree_items: dict[int, QTreeWidgetItem] = {}
        self._param_values: dict[int, str] = {}
        self._applying_params = False

    def get_ui_context(self):
        """返回机器参数页的测试结果写入上下文。"""
        rt = self.result_text
        return (rt, False) if rt is not None else None

    def create_tab(self, notebook=None) -> None:
        """创建机器参数页；notebook 默认用构造时的主 notebook（可挂到「机器」子页）。"""
        target = notebook if notebook is not None else self.notebook
        tab = QWidget()
        target.addTab(tab, "机器参数")
        tab_layout = QVBoxLayout(tab)
        apply_compact_layout(
            tab_layout, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=4
        )

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_query = QPushButton(tab, text="查询机器参数 ($$)", command=self._on_query, primary=True)
        btn_write = QPushButton(tab, text="写入选中项", command=self._on_write_selected, compact=True)
        btn_fill_def = QPushButton(
            tab, text="填入默认值", command=self._on_fill_defaults, compact=True
        )
        btn_fill_def.setToolTip("仅填充表格为出厂默认值，不发送到固件")
        btn_write_def = QPushButton(
            tab, text="写入全部默认值", command=self._on_write_defaults, compact=True
        )
        btn_write_def.setToolTip("确认后按顺序发送全部默认 $N=值（含刀库坐标模板）")
        btn_clear = QPushButton(tab, text="清空", command=self._clear_result, compact=True)
        btn_row.addWidget(btn_query)
        btn_row.addWidget(btn_write)
        btn_row.addWidget(btn_fill_def)
        btn_row.addWidget(btn_write_def)
        btn_row.addWidget(btn_clear)
        btn_row.addStretch()
        tab_layout.addLayout(btn_row)

        split = QSplitter(Qt.Orientation.Horizontal)
        tab_layout.addWidget(split, 1)

        left = QGroupBox("机器参数 ($$ · 协议表)")
        left_layout = QVBoxLayout(left)
        apply_compact_layout(left_layout, margins=(8, 14, 8, 8), spacing=4)
        self._param_status_label = QLabel(
            "点击「查询机器参数」从固件读取；双击「数值」列可编辑，修改完成后自动发送 $N=值；"
            "「填入默认值」只改表格，「写入全部默认值」会下发固件。"
        )
        self._param_status_label.setFont(QFont("", 9))
        self._param_status_label.setWordWrap(True)
        left_layout.addWidget(self._param_status_label)

        self._param_tree = QTreeWidget()
        self._param_tree.setColumnCount(3)
        self._param_tree.setHeaderLabels(["参数", "数值", "说明"])
        self._param_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self._param_tree.setColumnWidth(0, 56)
        self._param_tree.setColumnWidth(1, 120)
        self._param_tree.setColumnWidth(2, 360)
        self._param_tree.itemChanged.connect(self._on_param_item_changed)
        self._param_tree.itemDoubleClicked.connect(self._on_param_item_double_clicked)
        left_layout.addWidget(self._param_tree, 1)
        self._init_machine_param_tree()
        split.addWidget(left)

        right = QGroupBox("协议解析 / 收发")
        right_layout = QVBoxLayout(right)
        apply_compact_layout(right_layout, margins=(8, 14, 8, 8), spacing=4)
        rt_outer, self.result_text = make_scroll_text(
            right, read_only=False, pin_scroll_top=True
        )
        right_layout.addWidget(rt_outer, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([720, 480])

    def _init_machine_param_tree(self) -> None:
        """按协议表初始化机器参数树和默认显示值。"""
        if self._param_tree is None:
            return
        self._param_tree.clear()
        self._param_tree_items.clear()
        self._param_values.clear()
        self._applying_params = True
        try:
            for num, desc in iter_machine_param_spec_rows():
                item = QTreeWidgetItem(self._param_tree, [f"${num}", "—", desc])
                item.setFlags(
                    item.flags()
                    | Qt.ItemFlag.ItemIsEditable
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEnabled
                )
                self._param_tree_items[num] = item
        finally:
            self._applying_params = False

    def _param_num_from_item(self, item: QTreeWidgetItem) -> int | None:
        """从参数树行中解析机器参数编号。"""
        if item is None:
            return None
        raw = (item.text(0) or "").strip().lstrip("$")
        try:
            return int(raw, 10)
        except ValueError:
            return None

    def _on_param_item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        """双击数值列时进入参数编辑状态。"""
        if self._param_tree is None or item is None or column != 1:
            return
        self._param_tree.editItem(item, 1)

    def _on_param_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """参数数值变更后自动发送对应的 $N=值 指令。"""
        if self._applying_params or item is None:
            return
        num = self._param_num_from_item(item)
        if num is None:
            return
        if column != 1:
            desc = item.text(2)
            self._applying_params = True
            try:
                item.setText(0, f"${num}")
                item.setText(2, desc)
            finally:
                self._applying_params = False
            return
        val = (item.text(1) or "").strip()
        if not val or val == "—":
            return
        prev = self._param_values.get(num)
        if prev == val:
            return
        self._param_values[num] = val
        cmd = f"${num}={val}"
        self.log(f"机器参数写入: {cmd}")
        if self._param_status_label is not None:
            self._param_status_label.setText(f"已发送 {cmd}，请查看右侧协议解析确认")
        self.send_command_async(cmd, ui_context=self.get_ui_context())

    def _on_write_selected(self) -> None:
        """手动发送当前选中参数行的 $N=值 指令。"""
        if self._param_tree is None:
            return
        item = self._param_tree.currentItem()
        if item is None:
            self.log("请先选中要写入的参数行", level="WARNING")
            return
        num = self._param_num_from_item(item)
        if num is None:
            return
        val = (item.text(1) or "").strip()
        if not val or val == "—":
            self.log("数值为空，无法写入", level="WARNING")
            return
        self._param_values[num] = val
        cmd = f"${num}={val}"
        self.log(f"机器参数写入: {cmd}")
        if self._param_status_label is not None:
            self._param_status_label.setText(f"已发送 {cmd}，请查看右侧协议解析确认")
        self.send_command_async(cmd, ui_context=self.get_ui_context())

    def _fill_defaults_into_tree(self) -> int:
        """将默认参数填入表格（不发送）。返回填入项数。"""
        if self._param_tree is None:
            return 0
        n = 0
        self._applying_params = True
        try:
            for num, val in DEFAULT_MACHINE_PARAM_VALUES.items():
                item = self._param_tree_items.get(num)
                if item is None:
                    continue
                desc = item.text(2)
                item.setText(1, val)
                item.setText(2, desc)
                self._param_values[num] = val
                n += 1
        finally:
            self._applying_params = False
        return n

    def _on_fill_defaults(self) -> None:
        """仅把出厂默认值填入表格，不下发固件。"""
        n = self._fill_defaults_into_tree()
        msg = f"已填入默认值 {n} 项（未发送）；可逐项双击修改，或点「写入全部默认值」下发"
        if self._param_status_label is not None:
            self._param_status_label.setText(msg)
        self.log(f"机器参数: {msg}")

    def _on_write_defaults(self) -> None:
        """确认后依次下发全部默认 $N=值。"""
        cmds = iter_default_machine_param_commands()
        reply = QMessageBox.question(
            self.parent,
            "写入全部默认值",
            f"将向固件依次发送 {len(cmds)} 条默认参数（含刀库坐标模板，$49/$50=0 等）。\n"
            "会覆盖机台上当前对应参数，是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        n = self._fill_defaults_into_tree()
        ctx = self.get_ui_context()
        for cmd in cmds:
            self.send_command_async(cmd, ui_context=ctx)
        msg = f"已排队发送默认参数 {len(cmds)} 条（表格已同步 {n} 项），请查看右侧协议解析"
        if self._param_status_label is not None:
            self._param_status_label.setText(msg)
        self.log(f"机器参数: {msg}")

    def _reset_machine_param_values(self) -> None:
        """重置参数树中的已读数值和提示文案。"""
        if self._param_tree is None:
            return
        self._applying_params = True
        try:
            self._param_values.clear()
            for num, item in self._param_tree_items.items():
                if item is None:
                    continue
                desc = item.text(2)
                item.setText(1, "—")
                item.setText(2, desc)
        finally:
            self._applying_params = False
        if self._param_status_label is not None:
            self._param_status_label.setText(
                "点击「查询机器参数」从固件读取；双击「数值」列可编辑，修改完成后自动发送 $N=值；"
                "「填入默认值」只改表格，「写入全部默认值」会下发固件。"
            )

    def schedule_params_update_from_rx(self, rx: bytes) -> None:
        """从串口回包解析机器参数并调度到 UI 线程刷新。"""
        values = parse_dollar_settings_from_rx(rx)

        def apply():
            """在 UI 线程应用解析出的机器参数值。"""
            self._apply_machine_param_values(values)

        self.parent.run_on_ui(apply)

    def _apply_machine_param_values(self, values: dict[int, str]) -> None:
        """将解析出的机器参数值写入参数树。"""
        if self._param_tree is None:
            return
        matched = 0
        self._applying_params = True
        try:
            for num, item in self._param_tree_items.items():
                if item is None:
                    continue
                desc = item.text(2)
                if num in values:
                    matched += 1
                    val = values[num]
                    self._param_values[num] = val
                else:
                    val = "—"
                item.setText(1, val)
                item.setText(2, desc)
        finally:
            self._applying_params = False
        if self._param_status_label is not None:
            if values:
                self._param_status_label.setText(
                    f"已从固件更新 {matched}/{len(self._param_tree_items)} 项（协议表共 {len(self._param_tree_items)} 项）；双击「数值」可编辑并写入"
                )
            else:
                self._param_status_label.setText(
                    "本批响应中未解析到 $N=值 行，请查看右侧协议解析"
                )

    def _clear_result(self) -> None:
        """清空协议结果并恢复参数树默认状态。"""
        if self.result_text is not None:
            self.result_text.clear()
        self._reset_machine_param_values()

    def _on_query(self) -> None:
        """发送 $$ 查询机器参数并固定写入本页结果区。"""
        self.send_command_async("$$", ui_context=self.get_ui_context())
