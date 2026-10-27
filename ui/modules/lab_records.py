"""产测平台：SN 绑定、绑定查询、测试结果提交。

对应最新产测包里的 SnBindingWindow / SnBindingSearchWindow / SubmitResultwindow。
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ui.qt_style import apply_compact_layout, tune_form_control, tune_push_button
from utils.lab_platform import (
    RESULT_MODULES,
    RESULT_PROJECTS,
    SN_FIELDS,
    rows_from_payload,
    sn_binding_history,
    search_sn_bindings,
    submit_sn_binding,
    submit_test_result,
)


class SnBindingDialog(QDialog):
    """填写整机及部件 SN，提交到 /sn-bindings。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SN绑定")
        self.setModal(True)
        root = QVBoxLayout(self)
        apply_compact_layout(root, margins=(12, 12, 12, 12), spacing=8)
        tip = QLabel("填写整机及部件 SN，并提交到 /sn-bindings。")
        tip.setWordWrap(True)
        root.addWidget(tip)
        form = QFormLayout()
        self._edits: dict[str, QLineEdit] = {}
        for key, label in SN_FIELDS:
            edit = QLineEdit()
            edit.setPlaceholderText(f"请输入{label}" if key != "remark" else "")
            tune_form_control(edit, chars=28)
            self._edits[key] = edit
            form.addRow(label, edit)
        root.addLayout(form)
        row = QHBoxLayout()
        ok = QPushButton("确认")
        tune_push_button(ok, role="primary")
        ok.clicked.connect(self._submit)
        cancel = QPushButton("取消")
        tune_push_button(cancel, role="compact")
        cancel.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(ok)
        row.addWidget(cancel)
        root.addLayout(row)
        self.resize(420, 280)

    def _submit(self) -> None:
        fields = {key: edit.text() for key, edit in self._edits.items()}
        ok, message = submit_sn_binding(fields)
        if ok:
            QMessageBox.information(self, "提示", message)
            self.accept()
            return
        QMessageBox.warning(self, "保存失败" if "失败" in message else "提示", message)


class SnBindingSearchDialog(QDialog):
    """按整机 SN 查当前绑定，并可打开历史。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SN绑定查询")
        self.setModal(True)
        root = QVBoxLayout(self)
        apply_compact_layout(root, margins=(12, 12, 12, 12), spacing=8)
        tip = QLabel("按整机 SN 模糊查询当前绑定，并在表格中显示。")
        tip.setWordWrap(True)
        root.addWidget(tip)
        row = QHBoxLayout()
        self._sn = QLineEdit()
        self._sn.setPlaceholderText("请输入整机 SN")
        tune_form_control(self._sn, chars=24)
        self._sn.returnPressed.connect(self._search)
        search = QPushButton("查询")
        tune_push_button(search, role="primary")
        search.clicked.connect(self._search)
        history = QPushButton("绑定历史")
        tune_push_button(history, role="compact")
        history.clicked.connect(self._open_history)
        row.addWidget(self._sn, 1)
        row.addWidget(search)
        row.addWidget(history)
        root.addLayout(row)
        self._table = _binding_table()
        root.addWidget(self._table, 1)
        self.resize(760, 360)

    def _search(self) -> None:
        ok, payload = search_sn_bindings(self._sn.text())
        if not ok:
            QMessageBox.warning(self, "查询整机 SN 失败", str(payload))
            return
        rows = rows_from_payload(payload)
        if not rows:
            QMessageBox.information(self, "提示", "未查询到数据")
        _fill_binding_table(self._table, rows)

    def _open_history(self) -> None:
        sn = self._sn.text().strip()
        if not sn:
            QMessageBox.warning(self, "提示", "请输入整机 SN")
            return
        ok, payload = sn_binding_history(sn)
        if not ok:
            QMessageBox.warning(self, "查询整机 SN 失败", str(payload))
            return
        rows = rows_from_payload(payload)
        if not rows:
            QMessageBox.information(self, "提示", "未查询到历史记录")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"SN绑定历史 - 整机 SN {sn}")
        lay = QVBoxLayout(dialog)
        table = _binding_table()
        _fill_binding_table(table, rows)
        lay.addWidget(table)
        dialog.resize(760, 360)
        dialog.exec()


class SubmitResultDialog(QDialog):
    """填写 SN / 模组 / 项目并提交测试结果。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("填写测试结果")
        self.setModal(True)
        root = QVBoxLayout(self)
        apply_compact_layout(root, margins=(12, 12, 12, 12), spacing=8)
        form = QFormLayout()
        self._sn = QLineEdit()
        self._sn.setPlaceholderText("请输入整机 SN")
        tune_form_control(self._sn, chars=28)
        form.addRow("SN", self._sn)
        self._module = QComboBox()
        self._module.addItems(RESULT_MODULES)
        tune_form_control(self._module, chars=18)
        form.addRow("模组", self._module)
        self._project = QComboBox()
        self._project.addItems(RESULT_PROJECTS)
        tune_form_control(self._project, chars=28)
        form.addRow("项目", self._project)
        self._result = QComboBox()
        self._result.addItems(["Pass", "Fail"])
        tune_form_control(self._result, chars=8)
        form.addRow("结果", self._result)
        root.addLayout(form)
        root.addWidget(QLabel("备注"))
        self._remark = QPlainTextEdit()
        self._remark.setFixedHeight(72)
        root.addWidget(self._remark)
        row = QHBoxLayout()
        ok = QPushButton("提交")
        tune_push_button(ok, role="primary")
        ok.clicked.connect(self._submit)
        cancel = QPushButton("取消")
        tune_push_button(cancel, role="compact")
        cancel.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(ok)
        row.addWidget(cancel)
        root.addLayout(row)
        self.resize(480, 320)

    def _submit(self) -> None:
        ok, message = submit_test_result(
            {
                "sn": self._sn.text(),
                "module": self._module.currentText(),
                "project": self._project.currentText(),
                "result": self._result.currentText(),
                "remark": self._remark.toPlainText(),
            }
        )
        if ok:
            QMessageBox.information(self, "提示", message)
            self.accept()
            return
        QMessageBox.warning(self, "保存失败" if "失败" in message else "提示", message)


_TABLE_FIELDS = SN_FIELDS + (("created_at", "修改时间"),)


def _binding_table() -> QTableWidget:
    table = QTableWidget(0, len(_TABLE_FIELDS))
    table.setHorizontalHeaderLabels([label for _key, label in _TABLE_FIELDS])
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    return table


def _fill_binding_table(table: QTableWidget, rows: list[dict]) -> None:
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, (key, _label) in enumerate(_TABLE_FIELDS):
            value = row.get(key)
            table.setItem(r, c, QTableWidgetItem("" if value is None else str(value)))
