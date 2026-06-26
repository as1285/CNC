"""主控机器参数 ``$$`` 独立页：协议表展示、查询与写入。"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.machine_param_settings import (
    iter_machine_param_spec_rows,
    parse_dollar_settings_from_rx,
)
from ui.qt_style import PAD_PAGE, make_scroll_text


class MachineParamsModule:
    def __init__(self, parent, notebook, send_command_async, log):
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
        rt = self.result_text
        return (rt, False) if rt is not None else None

    def create_tab(self) -> None:
        tab = QWidget()
        self.notebook.addTab(tab, "机器参数")
        tab_layout = QVBoxLayout(tab)
        tab_layout.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])
        tab_layout.setSpacing(4)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        btn_query = QPushButton("查询机器参数 ($$)")
        btn_query.clicked.connect(self._on_query)
        btn_write = QPushButton("写入选中项")
        btn_write.clicked.connect(self._on_write_selected)
        btn_clear = QPushButton("清空")
        btn_clear.clicked.connect(self._clear_result)
        btn_row.addWidget(btn_query)
        btn_row.addWidget(btn_write)
        btn_row.addWidget(btn_clear)
        btn_row.addStretch()
        tab_layout.addLayout(btn_row)

        outer = QHBoxLayout()
        tab_layout.addLayout(outer, 1)

        left = QGroupBox("机器参数 ($$ · 协议表)")
        left_layout = QVBoxLayout(left)
        self._param_status_label = QLabel(
            "点击「查询机器参数」从固件读取；双击「数值」列可编辑，修改完成后自动发送 $N=值"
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
        outer.addWidget(left, 3)

        right = QGroupBox("协议解析 / 收发")
        right_layout = QVBoxLayout(right)
        rt_outer, self.result_text = make_scroll_text(
            right, read_only=False, pin_scroll_top=True
        )
        right_layout.addWidget(rt_outer)
        outer.addWidget(right, 2)

    def _init_machine_param_tree(self) -> None:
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
        if item is None:
            return None
        raw = (item.text(0) or "").strip().lstrip("$")
        try:
            return int(raw, 10)
        except ValueError:
            return None

    def _on_param_item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if self._param_tree is None or item is None or column != 1:
            return
        self._param_tree.editItem(item, 1)

    def _on_param_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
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

    def _reset_machine_param_values(self) -> None:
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
                "点击「查询机器参数」从固件读取；双击「数值」列可编辑，修改完成后自动发送 $N=值"
            )

    def schedule_params_update_from_rx(self, rx: bytes) -> None:
        values = parse_dollar_settings_from_rx(rx)

        def apply():
            self._apply_machine_param_values(values)

        self.parent.run_on_ui(apply)

    def _apply_machine_param_values(self, values: dict[int, str]) -> None:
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
        if self.result_text is not None:
            self.result_text.clear()
        self._reset_machine_param_values()

    def _on_query(self) -> None:
        self.send_command_async("$$", ui_context=self.get_ui_context())
