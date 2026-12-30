"""测试项列表：分组 + 对齐的「测试项 / 参数 / 预估 / 结果 / 用时」列。

从上到下就是执行顺序。分组前的勾选框是三态的，点它只作用于当前筛选出来的项。
"""
from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTreeWidget, QTreeWidgetItem

from ui.modules.suite.model import SuiteItem
from ui.modules.suite.results import FAIL, LABELS, PASS, SKIP, STOPPED, classify
from ui.qt_style import current_palette
from utils.suite_registry import format_duration_cn

COL_NAME, COL_PARAMS, COL_EST, COL_RESULT, COL_ELAPSED = range(5)
_HEADERS = ("测试项", "参数", "预估", "结果", "用时")
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
_LEAF_FLAGS = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable


class ItemTree(QTreeWidget):
    """测试项列表。勾选状态写回 ``SuiteItem.enabled``。"""

    selection_changed = Signal()  # 勾选变化（批量操作只发一次）
    current_item_changed = Signal(object)  # SuiteItem | None

    def __init__(self, parent=None):
        """建列和表头。"""
        super().__init__(parent)
        self.setObjectName("suiteTree")
        self.setColumnCount(len(_HEADERS))
        self.setHeaderLabels(_HEADERS)
        self.headerItem().setTextAlignment(COL_EST, _RIGHT)
        self.headerItem().setTextAlignment(COL_ELAPSED, _RIGHT)
        self.setUniformRowHeights(True)
        self.setAllColumnsShowFocus(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setExpandsOnDoubleClick(False)
        head = self.header()
        head.setStretchLastSection(False)
        head.setSectionsMovable(False)
        head.setSectionResizeMode(COL_PARAMS, QHeaderView.ResizeMode.Stretch)
        self._items: list[SuiteItem] = []
        self._leaves: dict[str, QTreeWidgetItem] = {}
        self._groups: dict[str, QTreeWidgetItem] = {}
        self._locked = False
        self._syncing = False
        self.itemChanged.connect(self._on_item_changed)
        self.currentItemChanged.connect(
            lambda cur, _prev: self.current_item_changed.emit(self._model_of(cur))
        )
        self.itemDoubleClicked.connect(self._on_double_clicked)

    # ---- 内容 ----
    def set_items(self, items: list[SuiteItem]) -> None:
        """按执行顺序铺出全部测试项。"""
        self._items = items
        self._syncing = True
        try:
            self.clear()
            self._leaves.clear()
            self._groups.clear()
            for item in items:
                group = item.spec.group
                node = self._groups.get(group)
                if node is None:
                    node = QTreeWidgetItem(self, [group])
                    font = node.font(COL_NAME)
                    font.setBold(True)
                    node.setFont(COL_NAME, font)
                    self._groups[group] = node
                leaf = QTreeWidgetItem(node, [item.name])
                leaf.setData(COL_NAME, Qt.ItemDataRole.UserRole, item.name)
                leaf.setToolTip(COL_NAME, item.spec.tooltip)
                leaf.setTextAlignment(COL_EST, _RIGHT)
                leaf.setTextAlignment(COL_ELAPSED, _RIGHT)
                self._leaves[item.name] = leaf
            for node in self._groups.values():
                node.setFirstColumnSpanned(True)
            self.expandAll()
        finally:
            self._syncing = False
        self._fit_columns()
        self._apply_flags()
        self.refresh()
        if items:
            self.setCurrentItem(self._leaves[items[0].name])

    def _fit_columns(self) -> None:
        """按最长文字定列宽。列宽固定，跑起来结果变化时不会左右跳。"""
        fm = self.fontMetrics()
        pad = 24
        names = max((fm.horizontalAdvance(i.name) for i in self._items), default=80)
        # 两级缩进 + 勾选框
        self.setColumnWidth(COL_NAME, names + 2 * self.indentation() + 24 + pad)
        for col, sample in (
            (COL_EST, "10小时59分"), (COL_RESULT, "已停止"), (COL_ELAPSED, "9999.9s"),
        ):
            self.setColumnWidth(col, fm.horizontalAdvance(sample) + pad)

    def leaf(self, name: str) -> QTreeWidgetItem:
        """某个测试项所在的行。"""
        return self._leaves[name]

    def group_node(self, group: str) -> QTreeWidgetItem:
        """某个分组所在的行。"""
        return self._groups[group]

    def current_model(self) -> SuiteItem | None:
        """当前选中的测试项；选中的是分组时为 None。"""
        return self._model_of(self.currentItem())

    def visible_items(self) -> list[SuiteItem]:
        """没被筛掉的项。"""
        return [i for i in self._items if not self._leaves[i.name].isHidden()]

    def _model_of(self, node: QTreeWidgetItem | None) -> SuiteItem | None:
        """行 → 测试项。"""
        name = node.data(COL_NAME, Qt.ItemDataRole.UserRole) if node is not None else None
        return next((i for i in self._items if i.name == name), None)

    # ---- 刷新 ----
    def changeEvent(self, event) -> None:
        """切换明暗主题后，按新配色重画结果颜色。"""
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange and getattr(self, "_items", None):
            self._fit_columns()
            self.refresh()

    def refresh(self) -> None:
        """全部行按数据重画。"""
        for item in self._items:
            self.refresh_item(item)
        self._refresh_groups()

    def refresh_item(self, item: SuiteItem) -> None:
        """重画一行。"""
        leaf = self._leaves[item.name]
        pal = current_palette()
        self._syncing = True
        try:
            leaf.setCheckState(
                COL_NAME, Qt.CheckState.Checked if item.enabled else Qt.CheckState.Unchecked
            )
            params = item.params_text() or "—"
            leaf.setText(COL_PARAMS, params)
            leaf.setToolTip(COL_PARAMS, params)
            leaf.setForeground(COL_PARAMS, QBrush(QColor(pal.muted_fg)))
            leaf.setText(COL_EST, format_duration_cn(item.est_sec))
            leaf.setForeground(COL_EST, QBrush(QColor(pal.muted_fg)))
            leaf.setToolTip(COL_EST, f"超过 {format_duration_cn(item.timeout_sec)} 判为超时")
            text, color, tip = self._state_view(item.state)
            leaf.setText(COL_RESULT, text)
            leaf.setToolTip(COL_RESULT, tip)
            leaf.setForeground(COL_RESULT, QBrush(QColor(color)))
            font = leaf.font(COL_RESULT)
            font.setBold(item.state not in (None, "PENDING"))
            leaf.setFont(COL_RESULT, font)
            leaf.setText(COL_ELAPSED, "" if item.elapsed is None else f"{item.elapsed:.1f}s")
        finally:
            self._syncing = False

    @staticmethod
    def _state_view(state: str | None) -> tuple[str, str, str]:
        """状态 → (文字, 颜色, 提示)。"""
        pal = current_palette()
        if state is None:
            return "", pal.muted_fg, ""
        if state == "PENDING":
            return "待测", pal.muted_fg, ""
        if state == "RUNNING":
            return "运行中", pal.mark, ""
        kind = classify(state)
        color = {
            PASS: pal.success, FAIL: pal.danger, SKIP: pal.warning, STOPPED: pal.warning,
        }[kind]
        return LABELS[kind], color, state

    def _refresh_groups(self) -> None:
        """分组标题显示 已选/总数，勾选框显示全选 / 部分 / 不选。"""
        self._syncing = True
        try:
            for group, node in self._groups.items():
                items = [i for i in self._items if i.spec.group == group]
                on = sum(i.enabled for i in items)
                state = Qt.CheckState.PartiallyChecked
                if on in (0, len(items)):
                    state = Qt.CheckState.Checked if on else Qt.CheckState.Unchecked
                node.setCheckState(COL_NAME, state)
                node.setText(COL_NAME, f"{group}（{on}/{len(items)}）")
        finally:
            self._syncing = False

    # ---- 勾选 ----
    def set_checked(self, names: Iterable[str], checked: bool) -> None:
        """批量勾选 / 取消，只发一次变化信号。"""
        names = set(names)
        for item in self._items:
            if item.name in names and item.enabled != checked:
                item.enabled = checked
                self.refresh_item(item)
        self._refresh_groups()
        self.selection_changed.emit()

    def select_only(self, names: Iterable[str]) -> None:
        """只勾选给定的项。"""
        wanted = set(names)
        for item in self._items:
            if item.enabled != (item.name in wanted):
                item.enabled = item.name in wanted
                self.refresh_item(item)
        self._refresh_groups()
        self.selection_changed.emit()

    def set_locked(self, locked: bool) -> None:
        """运行中锁住勾选；仍可点行查看说明。"""
        self._locked = locked
        self._apply_flags()

    def _apply_flags(self) -> None:
        """按锁定状态设置能否勾选。"""
        flags = _LEAF_FLAGS
        if not self._locked:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        self._syncing = True
        try:
            for node in (*self._groups.values(), *self._leaves.values()):
                node.setFlags(flags)
        finally:
            self._syncing = False

    def _on_item_changed(self, node: QTreeWidgetItem, column: int) -> None:
        """用户点了勾选框。"""
        if self._syncing or column != COL_NAME:
            return
        checked = node.checkState(COL_NAME) == Qt.CheckState.Checked
        item = self._model_of(node)
        if item is not None:
            self.set_checked([item.name], checked)
            return
        group = next(g for g, n in self._groups.items() if n is node)
        self.set_checked([i.name for i in self.visible_items() if i.spec.group == group], checked)

    def _on_double_clicked(self, node: QTreeWidgetItem, _column: int) -> None:
        """双击一行也能切换勾选，不用对准小方框。"""
        item = self._model_of(node)
        if item is not None and not self._locked:
            self.set_checked([item.name], not item.enabled)

    # ---- 筛选 / 定位 ----
    def apply_filter(self, text: str) -> None:
        """按名称 / 分组 / 标签筛选，空串显示全部。"""
        key = str(text or "").strip().lower()
        for item in self._items:
            self._leaves[item.name].setHidden(bool(key) and not item.matches(key))
        for node in self._groups.values():
            rows = [node.child(i) for i in range(node.childCount())]
            node.setHidden(all(r.isHidden() for r in rows))
            if key:
                node.setExpanded(True)

    def reveal(self, name: str) -> None:
        """滚动到某项（不改当前选中行）。"""
        leaf = self._leaves[name]
        leaf.parent().setExpanded(True)
        self.scrollToItem(leaf)
