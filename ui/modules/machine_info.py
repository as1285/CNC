"""机器 → 机器信息：发实时 0x3F 取状态行，拆 MS 位，并可查子模块 ``$PL`` 丢包。

挂载：主窗口「机器」子标签。组帧 ``FE FE 04 [seq] 01 3F [CRC16 BE] FA``，
与主控「获取机器信息」一致。回包抽 ``<Ready|MPos:…|MS:…>``，树表展示
字段/当前值/含义（``cnc4_protocol`` / ``machine_status_parse``）。

另可发 ``$PL``，用 ``packet_loss_pl`` 排各子模块丢包表。
本页只读展示，改参数去「机器参数」页。
"""

import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QSizePolicy,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from ui.qt_widget_shims import QPushButton

from core.cnc4_protocol import (
    decode_ms_status_field_for_ui,
    extract_cnc4_bracket_status_line_from_rx,
    extract_ms_digit_run_from_rx,
    format_cnc4_status_full,
)
from core.machine_status_parse import (
    format_rate_override_banner,
    parse_merged_machine_status_from_rx,
)
from core.packet_loss_pl import format_pl_table, parse_pl_from_response
from ui.qt_style import (
    FONT_UI_SMALL,
    PAD_PAGE,
    WrapLabel,
    apply_compact_layout,
    make_scroll_text,
)
from utils.crc_utils import calculate_crc


def build_get_machine_info_frame(sequence: int) -> bytes:
    """FE FE 04 [seq] 01 3F [CRC16 BE] FA — CRC 自双 FE 起至载荷末（含），与主控 get_machine_info 一致。"""
    seq_b = sequence & 0xFF
    payload = b"\x3F"
    body = bytes([0xFE, 0xFE, 0x04, seq_b, len(payload)]) + payload
    crc = calculate_crc(body)
    return body + crc.to_bytes(2, byteorder="big") + b"\xFA"


class MachineInfoModule:
    """机器信息页：发实时 0x3F 取状态，拆 MS 位，并可查 $PL 丢包。"""

    def __init__(self, parent, notebook, send_command_async, log):
        """初始化机器信息页的依赖、结果区和状态控件引用。"""
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.log = log
        self.result_text = None
        self._status_fields_text = None
        self._rate_label = None
        self._ms_tree = None
        self._ms_raw_label = None
        self._ms_note_label = None
        self._pl_tree = None
        self._pl_note_label = None
        self._body_splitter = None
        self._top_splitter = None

    def create_tab(self, notebook=None) -> None:
        """创建机器信息页；notebook 默认用构造时的主 notebook（可挂到「机器」子页）。"""
        target = notebook if notebook is not None else self.notebook
        tab = QWidget()
        target.addTab(tab, "机器信息")
        tab_layout = QVBoxLayout(tab)
        apply_compact_layout(
            tab_layout, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=4
        )

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_get = QPushButton(tab, text="获取机器信息", command=self._on_get_machine_info, primary=True)
        btn_pl = QPushButton(tab, text="获取丢包率 ($PL)", command=self._on_get_packet_loss, compact=True)
        self._pl_btn = btn_pl
        self._pl_busy = False
        btn_clear = QPushButton(tab, text="清空结果", command=self._clear_result, compact=True)
        btn_row.addWidget(btn_get)
        btn_row.addWidget(btn_pl)
        btn_row.addWidget(btn_clear)
        btn_row.addStretch()
        tab_layout.addLayout(btn_row)

        self._body_splitter = QSplitter(Qt.Orientation.Vertical)
        tab_layout.addWidget(self._body_splitter, 1)

        self._top_splitter = QSplitter(Qt.Orientation.Horizontal)
        self._body_splitter.addWidget(self._top_splitter)

        st_lf = QGroupBox("状态行字段分解 (Grbl / 协议)")
        st_lf.setMinimumWidth(0)
        st_layout = QVBoxLayout(st_lf)
        apply_compact_layout(st_layout, margins=(8, 14, 8, 8), spacing=4)
        self._rate_label = WrapLabel("进给倍率 —\n主轴倍率 —\n实际进给 —\n主轴速度 —")
        rate_font = QFont(FONT_UI_SMALL, 10)
        rate_font.setBold(True)
        self._rate_label.setFont(rate_font)
        self._rate_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._rate_label.setToolTip(
            "来自状态行 FR/FB（进给倍率）、SR/SF（主轴倍率），以及 FS 的实际进给与主轴速度；不随下方列表滚动"
        )
        st_layout.addWidget(self._rate_label)
        st_outer, self._status_fields_text = make_scroll_text(
            st_lf, height_lines=10, read_only=True, mono_size=9
        )
        st_layout.addWidget(st_outer, 1)
        self._top_splitter.addWidget(st_lf)

        ms_lf = QGroupBox("机器状态位 (MS)")
        ms_lf.setMinimumWidth(0)
        ms_layout = QVBoxLayout(ms_lf)
        apply_compact_layout(ms_layout, margins=(8, 14, 8, 8), spacing=4)
        self._ms_raw_label = WrapLabel("原始 MS: —")
        self._ms_raw_label.setFont(QFont(FONT_UI_SMALL, 9))
        ms_layout.addWidget(self._ms_raw_label)

        self._ms_tree = QTreeWidget()
        self._ms_tree.setMinimumWidth(0)
        self._ms_tree.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._ms_tree.setColumnCount(4)
        self._ms_tree.setHeaderLabels(["位", "名称", "值", "含义"])
        self._ms_tree.setAlternatingRowColors(False)
        self._ms_tree.setRootIsDecorated(False)
        hdr = self._ms_tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._ms_tree.setColumnWidth(0, 52)
        self._ms_tree.setColumnWidth(2, 48)
        ms_layout.addWidget(self._ms_tree, 1)

        self._ms_note_label = WrapLabel("")
        self._ms_note_label.setFont(QFont(FONT_UI_SMALL, 9))
        self._ms_note_label.setObjectName("hintMuted")
        ms_layout.addWidget(self._ms_note_label)
        self._top_splitter.addWidget(ms_lf)

        pl_lf = QGroupBox("子模块通信丢包率 ($PL)")
        pl_lf.setMinimumWidth(0)
        pl_layout = QVBoxLayout(pl_lf)
        apply_compact_layout(pl_layout, margins=(8, 14, 8, 8), spacing=4)
        self._pl_tree = QTreeWidget()
        self._pl_tree.setMinimumWidth(0)
        self._pl_tree.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._pl_tree.setColumnCount(6)
        self._pl_tree.setHeaderLabels(
            ["索引", "名称", "统计时长", "发送", "丢失", "丢包率"]
        )
        self._pl_tree.setAlternatingRowColors(False)
        self._pl_tree.setRootIsDecorated(False)
        pl_hdr = self._pl_tree.header()
        pl_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        for col in range(1, 6):
            pl_hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        pl_hdr.setMinimumSectionSize(36)
        pl_layout.addWidget(self._pl_tree, 1)
        self._pl_note_label = WrapLabel(
            "字段：[loss_time, send_count, loss_count, loss_probability]；"
            "与固件 packet_record_obj 下标 0..6 对应。"
        )
        self._pl_note_label.setFont(QFont(FONT_UI_SMALL, 9))
        self._pl_note_label.setObjectName("hintMuted")
        pl_layout.addWidget(self._pl_note_label)
        self._top_splitter.addWidget(pl_lf)

        self._top_splitter.setStretchFactor(0, 2)
        self._top_splitter.setStretchFactor(1, 3)
        self._top_splitter.setStretchFactor(2, 3)

        proto_lf = QGroupBox("协议解析 / 收发")
        proto_layout = QVBoxLayout(proto_lf)
        apply_compact_layout(proto_layout, margins=(8, 14, 8, 8), spacing=4)
        rt_outer, self.result_text = make_scroll_text(
            proto_lf, height_lines=12, read_only=False, mono_size=9, pin_scroll_top=True
        )
        proto_layout.addWidget(rt_outer, 1)
        self._body_splitter.addWidget(proto_lf)

        self._body_splitter.setStretchFactor(0, 3)
        self._body_splitter.setStretchFactor(1, 2)

        self.parent.schedule_ui(200, self._apply_machine_info_splitter_sash)

    def _apply_machine_info_splitter_sash(self, retry: int = 0) -> None:
        """首次显示后设置分隔条比例，避免三块区域留白过多。"""
        body = self._body_splitter
        top = self._top_splitter
        if body is None or body.height() < 120:
            if retry < 8:
                self.parent.schedule_ui(100, lambda: self._apply_machine_info_splitter_sash(retry + 1))
            return
        total_h = body.height()
        body.setSizes([int(total_h * 0.58), int(total_h * 0.42)])
        if top is not None and top.width() > 80:
            total_w = top.width()
            top.setSizes([int(total_w * 0.28), int(total_w * 0.36), int(total_w * 0.36)])

    def schedule_ms_update_from_rx(self, rx: bytes) -> None:
        """可在串口工作线程调用；内部经 UI 线程刷新状态行文案与 MS 表。"""
        ms = extract_ms_digit_run_from_rx(rx)
        rows, note = decode_ms_status_field_for_ui(ms)
        bracket = extract_cnc4_bracket_status_line_from_rx(rx)
        status_block = (
            format_cnc4_status_full(bracket, omit_ms_bit_decode=True) if bracket else ""
        )
        banner = format_rate_override_banner(parse_merged_machine_status_from_rx(rx))

        def apply():
            """在 UI 线程刷新 MS 表和状态字段文本。"""
            self._apply_ms_table(ms, rows, note)
            self._apply_status_fields_block(status_block, banner)

        self.parent.run_on_ui(apply)

    def _apply_status_fields_block(self, block: str, banner: str = "") -> None:
        """将解析出的状态行字段文本写入左侧结果框，倍率固定在列表上方。"""
        if self._rate_label is not None:
            self._rate_label.setText(banner or "进给倍率 —\n主轴倍率 —\n实际进给 —\n主轴速度 —")
        tw = self._status_fields_text
        if tw is None:
            return
        if block.strip():
            tw.setPlainText(block.rstrip() + "\n")
        else:
            tw.setPlainText("（本批响应中未解析到 <…> 状态行，或内容非 ASCII 尖括号格式）\n")
        tw.setReadOnly(True)

    def _apply_ms_table(self, ms_raw: str | None, rows, note: str | None) -> None:
        """刷新 MS 原始值、状态位表格和提示说明。"""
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
        """清空机器信息页的协议结果和状态解析显示。"""
        if self.result_text is not None:
            self.result_text.clear()
        if self._status_fields_text is not None:
            self._status_fields_text.clear()
            self._status_fields_text.setReadOnly(True)
        if self._rate_label is not None:
            self._rate_label.setText("进给倍率 —\n主轴倍率 —\n实际进给 —\n主轴速度 —")
        if self._ms_tree is not None:
            self._ms_tree.clear()
        if self._ms_raw_label is not None:
            self._ms_raw_label.setText("原始 MS: —")
        if self._ms_note_label is not None:
            self._ms_note_label.setText("")
        if self._pl_tree is not None:
            self._pl_tree.clear()
        if self._pl_note_label is not None:
            self._pl_note_label.setText(
                "字段：[loss_time, send_count, loss_count, loss_probability]；"
                "与固件 packet_record_obj 下标 0..6 对应。"
            )

    def _apply_pl_table(self, stats) -> None:
        """把解析后的 $PL 统计填入丢包表，并更新备注。"""
        if self._pl_tree is None:
            return
        self._pl_tree.clear()
        for s in stats:
            QTreeWidgetItem(
                self._pl_tree,
                [
                    str(s.index),
                    s.name,
                    str(s.loss_time),
                    str(s.send_count),
                    str(s.loss_count),
                    f"{s.loss_probability:.6f}",
                ],
            )
        if self._pl_note_label is not None:
            bad = [s for s in stats if s.active and s.loss_probability > 0]
            if not stats:
                self._pl_note_label.setText("未解析到 $PL 数据行")
            elif bad:
                names = ", ".join(f"{s.name}({s.loss_probability:.4f})" for s in bad)
                self._pl_note_label.setText(f"存在丢包：{names}")
            else:
                active = sum(1 for s in stats if s.active)
                self._pl_note_label.setText(
                    f"已读取 {len(stats)} 路，活跃 {active} 路，当前采样无丢包"
                )

    def _on_get_packet_loss(self) -> None:
        """后台发送 $PL。收齐丢包行就填表，不等周期状态把界面拖住。"""
        if getattr(self, "_pl_busy", False):
            return
        send = getattr(self.parent, "send_command", None)
        if not callable(send):
            self.log("机器信息页: 请先连接设备", level="WARNING")
            return
        if getattr(self.parent, "serial_comm", None) is not None and not self.parent.serial_comm.is_connected():
            self.log("机器信息页: 请先连接设备", level="WARNING")
            return
        self._pl_busy = True
        btn = getattr(self, "_pl_btn", None)
        if btn is not None:
            btn.setEnabled(False)
        if self._pl_note_label is not None:
            self._pl_note_label.setText("正在读取 $PL…")

        def _on_chunk(buf: bytes) -> None:
            """读包线程：已有丢包行就回到主线程填表。"""
            stats = parse_pl_from_response(buf)
            if not stats:
                return
            self.parent.run_on_ui(self._apply_pl_table, stats)

        def _worker() -> None:
            """后台读取 $PL，结束后在主线程收尾。"""
            err = None
            resp = None
            try:
                resp = send(
                    "$PL",
                    quick_debug_ui=False,
                    log_level="INFO",
                    on_rx_progress=_on_chunk,
                )
            except Exception as exc:
                err = exc

            def _done() -> None:
                """主线程恢复按钮，并写入最终丢包表。"""
                self._pl_busy = False
                if btn is not None:
                    btn.setEnabled(True)
                if err is not None:
                    self.log(f"机器信息页: $PL 失败: {err}", level="ERROR")
                    if self._pl_note_label is not None:
                        self._pl_note_label.setText(f"$PL 失败: {err}")
                    return
                stats = parse_pl_from_response(resp)
                self._apply_pl_table(stats)
                if self.result_text is not None:
                    self.result_text.appendPlainText(format_pl_table(stats))
                    cursor = self.result_text.textCursor()
                    cursor.movePosition(cursor.MoveOperation.End)
                    self.result_text.setTextCursor(cursor)
                self.log(f"机器信息页: $PL 已解析 {len(stats)} 路子模块统计", level="INFO")

            self.parent.run_on_ui(_done)

        threading.Thread(target=_worker, name="MachineInfoPL", daemon=True).start()

    def _on_get_machine_info(self) -> None:
        """按当前通信模式发送获取机器信息指令。"""
        if getattr(self.parent, "serial_comm", None) is not None and self.parent.serial_comm.is_wifi_mode:
            self.send_command_async("?")
            return
        try:
            seq = self.parent._get_realtime_sequence_value()
        except Exception as e:
            self.log(f"机器信息页: 读取实时序号失败: {e}", level="ERROR")
            return
        frame = build_get_machine_info_frame(seq)
        hex_cmd = " ".join(f"{b:02X}" for b in frame)
        self.send_command_async(hex_cmd)
