"""主控「获取机器信息」独立页：实时消息 0x3F，展示状态行与 MS 状态位。"""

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

from core.cnc4_protocol import (
    decode_ms_status_field_for_ui,
    extract_cnc4_bracket_status_line_from_rx,
    extract_ms_digit_run_from_rx,
    format_cnc4_status_full,
)
from ui.qt_style import FONT_UI_SMALL, PAD_PAGE, make_scroll_text
from utils.crc_utils import calculate_crc


def build_get_machine_info_frame(sequence: int) -> bytes:
    """FE FE 04 [seq] 01 3F [CRC16 BE] FA — CRC 自双 FE 起至载荷末（含），与主控 get_machine_info 一致。"""
    seq_b = sequence & 0xFF
    payload = b"\x3F"
    body = bytes([0xFE, 0xFE, 0x04, seq_b, len(payload)]) + payload
    crc = calculate_crc(body)
    return body + crc.to_bytes(2, byteorder="big") + b"\xFA"


class MachineInfoModule:
    def __init__(self, parent, notebook, send_command_async, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.log = log
        self.result_text = None
        self._status_fields_text = None
        self._ms_tree = None
        self._ms_raw_label = None
        self._ms_note_label = None

    def create_tab(self) -> None:
        tab = QWidget()
        self.notebook.addTab(tab, "机器信息")
        tab_layout = QVBoxLayout(tab)
        tab_layout.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])
        tab_layout.setSpacing(4)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        btn_get = QPushButton("获取机器信息")
        btn_get.clicked.connect(self._on_get_machine_info)
        btn_clear = QPushButton("清空结果")
        btn_clear.clicked.connect(self._clear_result)
        btn_row.addWidget(btn_get)
        btn_row.addWidget(btn_clear)
        btn_row.addStretch()
        tab_layout.addLayout(btn_row)

        st_lf = QGroupBox("状态行字段分解 (Grbl / 协议)")
        st_layout = QVBoxLayout(st_lf)
        st_outer, self._status_fields_text = make_scroll_text(st_lf, height_lines=12, read_only=True)
        self._status_fields_text.setFont(QFont(FONT_UI_SMALL, 9))
        st_layout.addWidget(st_outer)
        tab_layout.addWidget(st_lf)

        ms_lf = QGroupBox("机器状态位 (MS)")
        ms_layout = QVBoxLayout(ms_lf)
        self._ms_raw_label = QLabel("原始 MS: —")
        self._ms_raw_label.setFont(QFont(FONT_UI_SMALL, 9))
        ms_layout.addWidget(self._ms_raw_label)

        self._ms_tree = QTreeWidget()
        self._ms_tree.setColumnCount(4)
        self._ms_tree.setHeaderLabels(["位", "名称", "值", "含义"])
        self._ms_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self._ms_tree.setColumnWidth(0, 52)
        self._ms_tree.setColumnWidth(1, 200)
        self._ms_tree.setColumnWidth(2, 48)
        self._ms_tree.setColumnWidth(3, 280)
        self._ms_tree.setMinimumHeight(200)
        ms_layout.addWidget(self._ms_tree)

        self._ms_note_label = QLabel("")
        self._ms_note_label.setFont(QFont(FONT_UI_SMALL, 9))
        self._ms_note_label.setStyleSheet("color: #555555;")
        ms_layout.addWidget(self._ms_note_label)
        tab_layout.addWidget(ms_lf)

        lf = QGroupBox("协议解析 / 收发")
        lf_layout = QVBoxLayout(lf)
        rt_outer, self.result_text = make_scroll_text(lf, read_only=False)
        lf_layout.addWidget(rt_outer)
        tab_layout.addWidget(lf, 1)

    def schedule_ms_update_from_rx(self, rx: bytes) -> None:
        """可在串口工作线程调用；内部经 UI 线程刷新状态行文案与 MS 表。"""
        ms = extract_ms_digit_run_from_rx(rx)
        rows, note = decode_ms_status_field_for_ui(ms)
        bracket = extract_cnc4_bracket_status_line_from_rx(rx)
        status_block = (
            format_cnc4_status_full(bracket, omit_ms_bit_decode=True) if bracket else ""
        )

        def apply():
            self._apply_ms_table(ms, rows, note)
            self._apply_status_fields_block(status_block)

        self.parent.run_on_ui(apply)

    def _apply_status_fields_block(self, block: str) -> None:
        tw = self._status_fields_text
        if tw is None:
            return
        if block.strip():
            tw.setPlainText(block.rstrip() + "\n")
        else:
            tw.setPlainText("（本批响应中未解析到 <…> 状态行，或内容非 ASCII 尖括号格式）\n")
        tw.setReadOnly(True)

    def _apply_ms_table(self, ms_raw: str | None, rows, note: str | None) -> None:
        if self._ms_tree is None:
            return
        self._ms_tree.clear()
        if self._ms_raw_label is not None:
            if ms_raw:
                self._ms_raw_label.setText(f"原始 MS: {ms_raw}")
            elif note:
                self._ms_raw_label.setText("原始 MS: —")
            else:
                self._ms_raw_label.setText("原始 MS: （本批响应中未解析到 MS: 数字段）")
        if not rows:
            if self._ms_note_label is not None:
                self._ms_note_label.setText(note or "")
            return
        for bit_no, name, val, mean in rows:
            QTreeWidgetItem(self._ms_tree, [f"[{bit_no:02d}]", name, str(val), mean])
        if self._ms_note_label is not None:
            self._ms_note_label.setText(note or "")

    def _clear_result(self) -> None:
        if self.result_text is not None:
            self.result_text.clear()
        if self._status_fields_text is not None:
            self._status_fields_text.clear()
            self._status_fields_text.setReadOnly(True)
        if self._ms_tree is not None:
            self._ms_tree.clear()
        if self._ms_raw_label is not None:
            self._ms_raw_label.setText("原始 MS: —")
        if self._ms_note_label is not None:
            self._ms_note_label.setText("")

    def _on_get_machine_info(self) -> None:
        try:
            seq = self.parent._get_realtime_sequence_value()
        except Exception as e:
            self.log(f"机器信息页: 读取实时序号失败: {e}", level="ERROR")
            return
        frame = build_get_machine_info_frame(seq)
        hex_cmd = " ".join(f"{b:02X}" for b in frame)
        self.send_command_async(hex_cmd)
