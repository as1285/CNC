"""机器 → 机器参数：读 ``$$`` 全表、写 ``$N=value``，对照协议表展示。

挂载：主窗口「机器」子标签。规格来自 ``core.machine_param_settings``
（编号、协议默认、产测初始化、说明）。``$$`` 回包按 ``$N=`` 行解析后填树；选中项可改值下发。

表里海外重点参数整行红字显示（$27/$36/$51/$53/$54/$56/$57/$59/$61/$64/$255）。
「核对海外重点参数」打开后，``$$`` 查完只对比这 11 项。
一致弹框「海外参数正常」，不同则该行浅红底并列出差异。
「一键恢复海外参数」只把与当前值不同的重点项写回产测初始化，已一致的不再下发。
$27 复位返回行程若有变化，刀库竖着和横着的 1–5 号刀、对刀仪 X/Y
按同样的增减量改写（5 改到 3 则各减 2），Z 不动。

DBG 位有单独编辑。写参数会改机台行为（行程、速度、回零方向等），
产线改参请先备份。``$$`` 多帧、间隔长，走慢车道加长超时。
"""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QGroupBox,
    QMessageBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.machine_param_settings import (
    MACHINE_PARAM_DBG_HELP,
    MACHINE_PARAM_DOLLAR_DESC,
    HOMING_PULLBACK_PARAM,
    OVERSEAS_PROD_CHECK_NUMS,
    diff_overseas_prod_check,
    homing_pullback_delta,
    overseas_prod_restore_assignments,
    overseas_prod_restore_pending,
    shift_magazine_xy_for_pullback,
    format_prod_init_diff_report,
    iter_machine_param_spec_rows,
    machine_param_default,
    machine_param_prod_init,
    parse_dollar_settings_from_rx,
)
from ui.qt_style import PAD_PAGE, WrapLabel, apply_compact_layout, current_palette, make_scroll_text
from ui.qt_widget_shims import QCheckBox, QLineEdit, QPushButton

_OVERSEAS_NUMS = set(OVERSEAS_PROD_CHECK_NUMS)


def _role_color(value):
    """单元格前景/背景里的有效颜色。没设或空刷时返回 None。"""
    if isinstance(value, QBrush):
        if value.style() == Qt.BrushStyle.NoBrush:
            return None
        color = value.color()
        return color if color.isValid() else None
    if isinstance(value, QColor):
        return value if value.isValid() else None
    return None


def _danger_brush() -> QBrush:
    """海外重点参数红字。"""
    return QBrush(QColor(current_palette().danger))


def _danger_tint_brush() -> QBrush:
    """不一致行的浅红底，跟当前主题底色混合。"""
    danger = QColor(current_palette().danger)
    surface = QColor(current_palette().surface)
    return QBrush(
        QColor(
            (surface.red() * 3 + danger.red()) // 4,
            (surface.green() * 3 + danger.green()) // 4,
            (surface.blue() * 3 + danger.blue()) // 4,
        )
    )


class _OverseasParamColorDelegate(QStyledItemDelegate):
    """全局样式把条目文字颜色写死了，自定义前景/背景要自己画才看得见。"""

    def paint(self, painter, option, index) -> None:
        """有红字或浅红底时盖住样式表的默认字色。"""
        fg = _role_color(index.data(Qt.ItemDataRole.ForegroundRole))
        bg = _role_color(index.data(Qt.ItemDataRole.BackgroundRole))
        if fg is None and bg is None:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        text = opt.text
        text_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, widget)
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        painter.save()
        try:
            if bg is not None:
                painter.fillRect(option.rect, bg)
            if fg is None:
                selected = bool(opt.state & QStyle.StateFlag.State_Selected)
                role = (
                    QPalette.ColorRole.HighlightedText
                    if selected
                    else QPalette.ColorRole.Text
                )
                fg = opt.palette.color(role)
            if text and text_rect.width() > 0:
                painter.setPen(fg)
                painter.setFont(opt.font)
                shown = painter.fontMetrics().elidedText(
                    text, opt.textElideMode, text_rect.width()
                )
                painter.drawText(
                    text_rect,
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                    shown,
                )
        finally:
            painter.restore()


class MachineParamsModule:
    """机器参数页：读 $$ 全表、写 $N=value，对照协议表展示。"""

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
        self._dbg_bit_edit = None
        self._dbg_val_edit = None
        self._prod_check_box = None
        self._prod_check_timer: QTimer | None = None
        self._prod_diff_highlighted: set[int] = set()
        self._prod_diff_dialog_open = False
        self._prod_check_pending = False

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
        btn_clear = QPushButton(tab, text="清空", command=self._clear_result, compact=True)
        btn_row.addWidget(btn_query)
        btn_row.addWidget(btn_write)
        btn_row.addWidget(btn_clear)
        self._prod_check_box = QCheckBox(
            tab,
            text="核对海外重点参数",
            command=self._on_prod_check_toggled,
        )
        self._prod_check_box.setToolTip(
            "开启后只核对海外机重点参数是否与产测初始化一致：\n"
            "$27=3，$36=60，$51=0，$53=0，$54=0，"
            "$56=4000，$57=0，$59=1，$61=1，$64=6000，$255=2。\n"
            "这 11 项在左侧表里以红字显示；不一致时整行浅红底。\n"
            "产测初始化为空的参数不对比。\n"
            "其他参数即使和产测初始化不同也不弹框。"
        )
        btn_row.addWidget(self._prod_check_box)
        btn_restore = QPushButton(
            tab,
            text="一键恢复海外参数",
            command=self._on_restore_overseas_params,
            compact=True,
        )
        btn_restore.setToolTip(
            "把与当前值不同的海外重点参数写回产测初始化：\n"
            "$27=3，$36=60，$51=0，$53=0，$54=0，\n"
            "$56=4000，$57=0，$59=1，$61=1，$64=6000，$255=2。\n"
            "已与产测初始化一致的不再下发。\n"
            "$27 相对当前值有变化时，刀库 1–5 号刀和对刀仪的 X/Y\n"
            "加减同样的量（5 改到 3 则减 2）。"
        )
        btn_row.addWidget(btn_restore)
        btn_row.addStretch()
        tab_layout.addLayout(btn_row)
        self._prod_check_timer = QTimer(tab)
        self._prod_check_timer.setSingleShot(True)
        self._prod_check_timer.timeout.connect(self._run_prod_init_check)

        dbg_row = QHBoxLayout()
        dbg_row.setSpacing(6)
        dbg_row.addWidget(QLabel("$DBG"))
        self._dbg_bit_edit = QLineEdit(tab)
        self._dbg_bit_edit.setPlaceholderText("ST/A/MS位")
        self._dbg_bit_edit.setMaximumWidth(72)
        dbg_row.addWidget(self._dbg_bit_edit)
        dbg_row.addWidget(QLabel("="))
        self._dbg_val_edit = QLineEdit(tab)
        self._dbg_val_edit.setPlaceholderText("值")
        self._dbg_val_edit.setMaximumWidth(72)
        dbg_row.addWidget(self._dbg_val_edit)
        btn_dbg = QPushButton(tab, text="发送 $DBG", command=self._on_send_dbg, compact=True)
        dbg_row.addWidget(btn_dbg)
        dbg_row.addStretch(1)
        tab_layout.addLayout(dbg_row)
        dbg_hint = WrapLabel(MACHINE_PARAM_DBG_HELP)
        dbg_hint.setFont(QFont("", 9))
        dbg_hint.setObjectName("hintMuted")
        tab_layout.addWidget(dbg_hint)

        split = QSplitter(Qt.Orientation.Horizontal)
        tab_layout.addWidget(split, 1)

        left = QGroupBox("机器参数 ($$ · 协议表)")
        left_layout = QVBoxLayout(left)
        apply_compact_layout(left_layout, margins=(8, 14, 8, 8), spacing=4)
        self._param_status_label = WrapLabel(
            "点击「查询机器参数」从固件读取；双击「数值」列可编辑，修改完成后自动发送 $N=值"
        )
        self._param_status_label.setFont(QFont("", 9))
        left_layout.addWidget(self._param_status_label)

        self._param_tree = QTreeWidget()
        self._param_tree.setMinimumWidth(0)
        self._param_tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._param_tree.setColumnCount(5)
        self._param_tree.setHeaderLabels(["参数", "数值", "默认", "产测初始化", "说明"])
        hdr = self._param_tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self._param_tree.setColumnWidth(0, 56)
        self._param_tree.setColumnWidth(1, 100)
        self._param_tree.setColumnWidth(2, 72)
        self._param_tree.setColumnWidth(3, 88)
        self._param_tree.setItemDelegate(_OverseasParamColorDelegate(self._param_tree))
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
        self._prod_diff_highlighted.clear()
        self._applying_params = True
        try:
            for num, desc in iter_machine_param_spec_rows():
                item = QTreeWidgetItem(
                    self._param_tree,
                    [
                        f"${num}",
                        "—",
                        machine_param_default(num),
                        machine_param_prod_init(num),
                        desc,
                    ],
                )
                item.setFlags(
                    item.flags()
                    | Qt.ItemFlag.ItemIsEditable
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEnabled
                )
                item.setToolTip(4, desc)
                self._param_tree_items[num] = item
        finally:
            self._applying_params = False
        self._apply_overseas_row_colors(set())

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
            self._applying_params = True
            try:
                item.setText(0, f"${num}")
                item.setText(2, machine_param_default(num))
                item.setText(3, machine_param_prod_init(num))
                item.setText(4, MACHINE_PARAM_DOLLAR_DESC.get(num, item.text(4)))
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
        if num == HOMING_PULLBACK_PARAM:
            self._queue_magazine_xy_for_pullback(prev, val)
        self._refresh_prod_diff_marks()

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
        prev = self._param_values.get(num)
        self._param_values[num] = val
        cmd = f"${num}={val}"
        self.log(f"机器参数写入: {cmd}")
        if self._param_status_label is not None:
            self._param_status_label.setText(f"已发送 {cmd}，请查看右侧协议解析确认")
        self.send_command_async(cmd, ui_context=self.get_ui_context())
        if num == HOMING_PULLBACK_PARAM and prev != val:
            self._queue_magazine_xy_for_pullback(prev, val)
        self._refresh_prod_diff_marks()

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
                item.setText(1, "—")
                item.setText(2, machine_param_default(num))
                item.setText(3, machine_param_prod_init(num))
                item.setText(4, MACHINE_PARAM_DOLLAR_DESC.get(num, item.text(4)))
        finally:
            self._applying_params = False
        self._clear_prod_diff_highlights()
        if self._param_status_label is not None:
            self._param_status_label.setText(
                "点击「查询机器参数」从固件读取；双击「数值」列可编辑，修改完成后自动发送 $N=值"
            )

    def schedule_params_update_from_rx(self, rx: bytes, source_command: str = "") -> None:
        """从串口回包解析机器参数并调度到 UI 线程刷新。

        ``$$`` 整表查完后，若「核对海外重点参数」开着，再对比这 11 项。
        边收边刷的预览不走这里，避免半表弹框。同一次回包可能刷新两次，定时器合并成一次核对。
        """
        values = parse_dollar_settings_from_rx(rx)
        check_prod = (source_command or "").strip() == "$$"

        def apply():
            """在 UI 线程应用解析出的机器参数值。"""
            self._apply_machine_param_values(values)
            if check_prod and values:
                self._schedule_prod_init_check()

        self.parent.run_on_ui(apply)

    def _prod_check_enabled(self) -> bool:
        """「核对海外重点参数」开关是否打开。"""
        box = self._prod_check_box
        return box is not None and box.isChecked()

    def _on_prod_check_toggled(self) -> None:
        """开关变化：打开则立刻核对本页已读数值，关闭则去掉不一致行的浅红底。"""
        if self._prod_check_timer is not None:
            self._prod_check_timer.stop()
        if self._prod_check_enabled():
            self._run_prod_init_check()
            return
        self._prod_check_pending = False
        self._clear_prod_diff_highlights()

    def _schedule_prod_init_check(self) -> None:
        """合并同一次 $$ 的重复刷新，稍后再核对。"""
        if not self._prod_check_enabled():
            return
        timer = self._prod_check_timer
        if timer is None:
            timer = QTimer(self.parent)
            timer.setSingleShot(True)
            timer.timeout.connect(self._run_prod_init_check)
            self._prod_check_timer = timer
        timer.start(300)

    def _overseas_prod_diffs(self) -> list:
        """已读到至少一项重点参数时，返回不一致和未读到的重点项。"""
        shown = self._shown_param_values()
        if not any(num in shown for num in OVERSEAS_PROD_CHECK_NUMS):
            return []
        return diff_overseas_prod_check(shown)

    def _refresh_prod_diff_marks(self) -> None:
        """开关开着时，按当前表格重画海外重点差异标色，不弹框。"""
        if not self._prod_check_enabled():
            return
        diffs = self._overseas_prod_diffs()
        self._highlight_prod_diffs({row.num for row in diffs}, focus=False)

    def _shown_param_values(self) -> dict[int, str]:
        """参数树「数值」列里已经读到的项。"""
        shown: dict[int, str] = {}
        for num, item in self._param_tree_items.items():
            if item is None:
                continue
            val = (item.text(1) or "").strip()
            if val and val != "—":
                shown[num] = val
        return shown

    def _run_prod_init_check(self) -> None:
        """对比海外重点参数和产测初始化。一致弹「海外参数正常」，有差异则标色并列出。"""
        if not self._prod_check_enabled():
            self._clear_prod_diff_highlights()
            return
        if self._prod_diff_dialog_open:
            self._prod_check_pending = True
            return
        shown = self._shown_param_values()
        read = sum(1 for num in OVERSEAS_PROD_CHECK_NUMS if num in shown)
        total = len(OVERSEAS_PROD_CHECK_NUMS)
        diffs = diff_overseas_prod_check(shown) if read else []
        self._highlight_prod_diffs({row.num for row in diffs}, focus=True)
        if read == 0:
            if self._param_status_label is not None:
                self._param_status_label.setText(
                    "已开启海外重点参数核对：请先查询机器参数，查完后弹框提示核对结果"
                )
            return
        if not diffs:
            if self._param_status_label is not None:
                self._param_status_label.setText(
                    f"海外重点参数核对通过：{total} 项均与产测初始化一致"
                )
            self.log(f"海外重点参数核对：{total} 项一致")
            self._show_prod_init_ok_dialog(total)
            return
        report = format_prod_init_diff_report(diffs)
        if self._param_status_label is not None:
            self._param_status_label.setText(
                f"海外重点参数不一致 {len(diffs)} 项（已读 {read}/{total}），已弹框列出"
            )
        self.log(f"海外重点参数核对：不一致 {len(diffs)} 项\n{report}", level="WARNING")
        self._show_prod_init_diff_dialog(diffs)

    def _apply_overseas_row_colors(self, diff_nums: set[int]) -> None:
        """海外重点行整行红字。diff_nums 里的行再铺浅红底。改颜色会触发 itemChanged，这里挡住以免误下发。"""
        if self._param_tree is None:
            return
        prev = self._applying_params
        self._applying_params = True
        try:
            fg = _danger_brush()
            bg = _danger_tint_brush()
            marked = {num for num in diff_nums if num in _OVERSEAS_NUMS}
            for num in OVERSEAS_PROD_CHECK_NUMS:
                item = self._param_tree_items.get(num)
                if item is None:
                    continue
                mismatch = num in marked
                for col in range(item.columnCount()):
                    item.setForeground(col, fg)
                    if mismatch:
                        item.setBackground(col, bg)
                    else:
                        item.setData(col, Qt.ItemDataRole.BackgroundRole, None)
            self._prod_diff_highlighted = marked
        finally:
            self._applying_params = prev

    def _highlight_prod_diffs(self, nums: set[int], *, focus: bool) -> None:
        """按当前差异重画红字和浅红底。focus 时滚到第一项不一致。"""
        self._apply_overseas_row_colors(nums)
        if not focus or not nums or self._param_tree is None:
            return
        first = None
        for num in sorted(nums):
            first = self._param_tree_items.get(num)
            if first is not None:
                break
        if first is not None:
            self._param_tree.scrollToItem(first)
            self._param_tree.setCurrentItem(first)

    def _clear_prod_diff_highlights(self) -> None:
        """去掉不一致行的浅红底。海外重点行仍保持红字。"""
        self._apply_overseas_row_colors(set())

    def _show_prod_init_diff_dialog(self, diffs) -> None:
        """弹框列出与产测初始化不同的参数。"""
        dlg = QDialog(self.parent)
        dlg.setWindowTitle("海外重点参数不一致")
        dlg.resize(640, 420)
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        layout.addWidget(QLabel(f"以下 {len(diffs)} 项海外重点参数与产测初始化不同："))
        tree = QTreeWidget(dlg)
        tree.setRootIsDecorated(False)
        tree.setColumnCount(4)
        tree.setHeaderLabels(["参数", "当前数值", "产测初始化", "说明"])
        hdr = tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        tree.setColumnWidth(0, 64)
        tree.setItemDelegate(_OverseasParamColorDelegate(tree))
        fg = _danger_brush()
        bg = _danger_tint_brush()
        for row in diffs:
            item = QTreeWidgetItem(tree, [f"${row.num}", row.actual, row.expected, row.summary])
            for col in range(item.columnCount()):
                item.setForeground(col, fg)
                item.setBackground(col, bg)
        layout.addWidget(tree, 1)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(QPushButton(dlg, text="确定", command=dlg.accept, primary=True))
        layout.addLayout(btn_row)
        self._exec_check_dialog(dlg)

    def _show_prod_init_ok_dialog(self, total: int) -> None:
        """核对通过时弹框提示海外参数正常。"""
        box = QMessageBox(self.parent)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("海外参数正常")
        box.setText("海外参数正常")
        box.setInformativeText(f"{total} 项重点参数均与产测初始化一致。")
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        ok_btn = box.button(QMessageBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("确定")
        self._exec_check_dialog(box)

    def _exec_check_dialog(self, dlg) -> None:
        """弹出核对结果。弹框期间若又查完一次，关掉后再核一次。"""
        self._prod_diff_dialog_open = True
        try:
            dlg.exec()
        finally:
            self._prod_diff_dialog_open = False
            pending = self._prod_check_pending
            self._prod_check_pending = False
        if pending and self._prod_check_enabled():
            self._schedule_prod_init_check()

    def _apply_machine_param_values(self, values: dict[int, str]) -> None:
        """将解析出的机器参数值写入参数树。"""
        if self._param_tree is None:
            return
        matched = 0
        tree = self._param_tree
        tree.setUpdatesEnabled(False)
        self._applying_params = True
        try:
            for num, item in self._param_tree_items.items():
                if item is None:
                    continue
                item.setText(2, machine_param_default(num))
                item.setText(3, machine_param_prod_init(num))
                item.setText(4, MACHINE_PARAM_DOLLAR_DESC.get(num, item.text(4)))
                if num not in values:
                    continue
                matched += 1
                val = values[num]
                self._param_values[num] = val
                item.setText(1, val)
        finally:
            self._applying_params = False
            tree.setUpdatesEnabled(True)
        from core.machine_param_settings import remember_probe_spindle_offsets

        remember_probe_spindle_offsets(values)
        if self._param_status_label is not None:
            if values:
                self._param_status_label.setText(
                    f"已从固件更新 {matched}/{len(self._param_tree_items)} 项（协议表共 {len(self._param_tree_items)} 项）；双击「数值」可编辑并写入"
                )
            else:
                self._param_status_label.setText(
                    "本批响应中未解析到 $N=值 行，请查看右侧协议解析"
                )
        sync = getattr(self.parent, "_sync_safety_mode_from_dollar_settings", None)
        if callable(sync):
            sync(values)
        sync_soft = getattr(self.parent, "_sync_soft_limit_from_dollar_settings", None)
        if callable(sync_soft):
            sync_soft(values)

    def _clear_result(self) -> None:
        """清空协议结果并恢复参数树默认状态。"""
        if self.result_text is not None:
            self.result_text.clear()
        self._reset_machine_param_values()

    def _on_query(self) -> None:
        """发送 $$ 查询机器参数并固定写入本页结果区。"""
        self.send_command_async("$$", ui_context=self.get_ui_context())

    def _write_param_values(self, rows: list[tuple[int, str]]) -> None:
        """把参数值写入表格，不因此再触发自动下发。"""
        self._applying_params = True
        try:
            for num, val in rows:
                self._param_values[num] = val
                item = self._param_tree_items.get(num)
                if item is not None:
                    item.setText(1, val)
        finally:
            self._applying_params = False

    def _pullback_xy_shift_note(
        self,
        old_pullback: str,
        new_pullback: str,
        updates: list[tuple[int, str]],
        missing: list[int],
    ) -> str:
        """恢复确认框里说明刀库 X/Y 会跟着 $27 增减。"""
        delta = homing_pullback_delta(old_pullback, new_pullback)
        if delta is None:
            if new_pullback and not str(old_pullback or "").strip():
                return "未读到当前 $27，刀库坐标不会跟随调整。请先查询机器参数。\n\n"
            return ""
        amount = format(abs(delta), "f").rstrip("0").rstrip(".")
        verb = "减" if delta < 0 else "加"
        note = (
            f"$27 由 {old_pullback} 改为 {new_pullback}，"
            f"刀库竖着和横着的 1–5 号刀、对刀仪 X/Y 将各{verb} {amount}"
            f"（{len(updates)} 项）。\n"
        )
        if missing:
            note += f"有 {len(missing)} 项坐标未读到，这些不会改。\n"
        return note + "\n"

    def _queue_magazine_xy_for_pullback(self, old_pullback: str | None, new_pullback: str) -> None:
        """$27 已改时，按变化量改写已读到的刀库 X/Y。"""
        old_text = str(old_pullback or "")
        updates, missing = shift_magazine_xy_for_pullback(
            self._shown_param_values(), old_text, new_pullback
        )
        if homing_pullback_delta(old_text, new_pullback) is None:
            if not old_text.strip() or old_text.strip() == "—":
                self.log("未读到原 $27，刀库 X/Y 未跟随调整", level="WARNING")
            return
        self._write_param_values(updates)
        self._send_magazine_xy_updates(updates, missing, old_text, new_pullback)

    def _send_magazine_xy_updates(
        self,
        updates: list[tuple[int, str]],
        missing: list[int],
        old_pullback: str,
        new_pullback: str,
    ) -> None:
        """下发跟随 $27 的刀库 X/Y，并记一条汇总日志。"""
        ui = self.get_ui_context()
        for num, val in updates:
            cmd = f"${num}={val}"
            self.log(f"机器参数写入: {cmd}（跟随 $27）")
            self.send_command_async(cmd, ui_context=ui, clear_result=False)
        delta = homing_pullback_delta(old_pullback, new_pullback)
        if delta is None:
            return
        amount = format(abs(delta), "f").rstrip("0").rstrip(".")
        verb = "减" if delta < 0 else "加"
        if missing:
            self.log(
                f"$27 变化后刀库 X/Y 各{verb} {amount}，"
                f"已写 {len(updates)} 项，{len(missing)} 项未读到未改",
                level="WARNING",
            )
            return
        if updates:
            self.log(
                f"$27 变化后刀库 1–5 号刀和对刀仪 X/Y 已各{verb} {amount}，共 {len(updates)} 项"
            )

    def _on_restore_overseas_params(self) -> None:
        """只把与当前值不同的海外重点参数写回产测初始化。已一致的不下发。

        $27 有变化时同步改刀库 X/Y，再查一次 $$。
        """
        catalog = overseas_prod_restore_assignments()
        if not catalog:
            self.log("海外重点参数没有可写的产测初始化值", level="WARNING")
            return
        shown = self._shown_param_values()
        rows = overseas_prod_restore_pending(shown)
        if not rows:
            self._show_overseas_restore_noop()
            return
        skipped = len(catalog) - len(rows)
        new27 = next((val for num, val in rows if num == HOMING_PULLBACK_PARAM), "")
        old27 = shown.get(HOMING_PULLBACK_PARAM, "")
        xy_updates, xy_missing = shift_magazine_xy_for_pullback(shown, old27, new27)
        lines = "\n".join(f"${num}={val}" for num, val in rows)
        if skipped:
            intro = "以下参数与当前值不同，将写回产测初始化：\n\n"
            skip_note = f"其余 {skipped} 项已一致，不再发送。\n\n"
        else:
            intro = "将把以下海外重点参数写回产测初始化默认值：\n\n"
            skip_note = ""
        reply = QMessageBox.question(
            self.parent,
            "确认恢复海外参数",
            f"{intro}"
            f"{lines}\n\n"
            f"{self._pullback_xy_shift_note(old27, new27, xy_updates, xy_missing)}"
            f"{skip_note}"
            "会覆盖机台当前值。确定继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        ui = self.get_ui_context()
        self._write_param_values(rows + xy_updates)
        for index, (num, val) in enumerate(rows):
            cmd = f"${num}={val}"
            self.log(f"机器参数写入: {cmd}")
            self.send_command_async(
                cmd,
                ui_context=ui,
                clear_result=(index == 0),
            )
        self._send_magazine_xy_updates(xy_updates, xy_missing, old27, new27)
        if self._param_status_label is not None:
            if xy_updates:
                self._param_status_label.setText(
                    f"已发送 {len(rows) + len(xy_updates)} 条参数"
                    "（含刀库 X/Y 跟随 $27），正在重新查询"
                )
            else:
                self._param_status_label.setText(
                    f"已发送 {len(rows)} 条海外默认参数，正在重新查询"
                )
        if skipped:
            self.log(
                f"一键恢复海外参数: 已发送 {len(rows)} 项不同参数，"
                f"{skipped} 项已一致未发送"
            )
        else:
            self.log(f"一键恢复海外参数: 已发送 {len(rows)} 项重点参数")
        self._refresh_prod_diff_marks()
        self.send_command_async("$$", ui_context=ui, clear_result=False)

    def _show_overseas_restore_noop(self) -> None:
        """当前重点参数已与产测初始化一致时，提示并不下发。"""
        box = QMessageBox(self.parent)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("海外参数已一致")
        box.setText("海外重点参数均与产测初始化一致，无需再发送。")
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        ok_btn = box.button(QMessageBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("确定")
        box.exec()
        self.log("一键恢复海外参数: 当前已与产测初始化一致，未发送")
        if self._param_status_label is not None:
            self._param_status_label.setText("海外重点参数已与产测初始化一致，未发送")

    def _on_send_dbg(self) -> None:
        """发送 ``$DBG=目标=值``（MS 位 / ST 温度 / A 报警）。"""
        bit = ""
        val = ""
        if self._dbg_bit_edit is not None:
            bit = (self._dbg_bit_edit.text() or "").strip()
        if self._dbg_val_edit is not None:
            val = (self._dbg_val_edit.text() or "").strip()
        if not bit or not val:
            self.log("请填写 $DBG 的目标和值，例如 ST=20 或 A=1 或 1=1", level="WARNING")
            return
        if bit.isdigit():
            target = str(int(bit, 10))
        elif bit.upper() in {"ST", "A"}:
            target = bit.upper()
        else:
            self.log("$DBG 目标须为 ST、A 或 MS 位整数", level="WARNING")
            return
        cmd = f"$DBG={target}={val}"
        self.log(f"机器参数写入: {cmd}")
        if self._param_status_label is not None:
            self._param_status_label.setText(f"已发送 {cmd}，请查看右侧协议解析确认")
        self.send_command_async(cmd, ui_context=self.get_ui_context())
