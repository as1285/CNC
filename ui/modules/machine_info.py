"""主控「获取机器信息」独立页：实时消息 0x3F，展示状态行与 MS 状态位。"""

import tkinter as tk
from tkinter import ttk

from core.cnc4_protocol import (
    decode_ms_status_field_for_ui,
    extract_cnc4_bracket_status_line_from_rx,
    extract_ms_digit_run_from_rx,
    format_cnc4_status_full,
)
from ui.ui_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE, text_frame_vertical_scrollbar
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
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="机器信息")
        tab.grid_rowconfigure(0, weight=1)
        tab.grid_columnconfigure(0, weight=1)

        outer = ttk.Frame(tab)
        outer.pack(fill=tk.BOTH, expand=True, padx=PAD_PAGE[0], pady=PAD_PAGE[1])
        outer.grid_rowconfigure(3, weight=1)
        outer.grid_columnconfigure(0, weight=1)

        btn_row = ttk.Frame(outer)
        btn_row.grid(row=0, column=0, sticky=tk.W, pady=(0, 8))
        ttk.Button(btn_row, text="获取机器信息", command=self._on_get_machine_info).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(btn_row, text="清空结果", command=self._clear_result).pack(side=tk.LEFT)

        st_lf = ttk.LabelFrame(outer, text="状态行字段分解 (Grbl / 协议)")
        st_lf.grid(row=1, column=0, sticky=tk.NSEW, pady=(0, 8))
        st_lf.grid_columnconfigure(0, weight=1)
        st_lf.grid_rowconfigure(0, weight=1)
        st_outer, self._status_fields_text = text_frame_vertical_scrollbar(
            st_lf, height=12, font=FONT_UI_SMALL, wrap=tk.WORD
        )
        st_outer.grid(row=0, column=0, sticky=tk.NSEW, padx=8, pady=8)
        try:
            self._status_fields_text.configure(state=tk.DISABLED)
        except tk.TclError:
            pass

        ms_lf = ttk.LabelFrame(outer, text="机器状态位 (MS)")
        ms_lf.grid(row=2, column=0, sticky=tk.NSEW, pady=(0, 8))
        ms_lf.grid_columnconfigure(0, weight=1)
        ms_lf.grid_rowconfigure(1, weight=1)

        self._ms_raw_label = ttk.Label(ms_lf, text="原始 MS: —", font=FONT_UI_SMALL, anchor=tk.W)
        self._ms_raw_label.grid(row=0, column=0, sticky=tk.W, padx=8, pady=(6, 2))

        tree_wrap = ttk.Frame(ms_lf)
        tree_wrap.grid(row=1, column=0, sticky=tk.NSEW, padx=6, pady=(0, 6))
        tree_wrap.grid_columnconfigure(0, weight=1)
        tree_wrap.grid_rowconfigure(0, weight=1)
        ms_vsb = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL)
        self._ms_tree = ttk.Treeview(
            tree_wrap,
            columns=("name", "val", "mean"),
            show="tree headings",
            height=12,
            yscrollcommand=ms_vsb.set,
        )
        ms_vsb.config(command=self._ms_tree.yview)
        self._ms_tree.grid(row=0, column=0, sticky=tk.NSEW)
        ms_vsb.grid(row=0, column=1, sticky=tk.NS)
        self._ms_tree.heading("#0", text="位")
        self._ms_tree.column("#0", width=52, anchor=tk.CENTER, stretch=False)
        self._ms_tree.heading("name", text="名称")
        self._ms_tree.column("name", width=200, anchor=tk.W)
        self._ms_tree.heading("val", text="值")
        self._ms_tree.column("val", width=48, anchor=tk.CENTER, stretch=False)
        self._ms_tree.heading("mean", text="含义")
        self._ms_tree.column("mean", width=280, anchor=tk.W)

        self._ms_note_label = ttk.Label(ms_lf, text="", font=FONT_UI_SMALL, foreground="#555", anchor=tk.W)
        self._ms_note_label.grid(row=2, column=0, sticky=tk.W, padx=8, pady=(0, 6))

        lf = ttk.LabelFrame(outer, text="协议解析 / 收发")
        lf.grid(row=3, column=0, sticky=tk.NSEW)
        lf.grid_columnconfigure(0, weight=1)
        lf.grid_rowconfigure(0, weight=1)
        rt_outer, self.result_text = text_frame_vertical_scrollbar(lf, font=FONT_MONO)
        rt_outer.grid(row=0, column=0, sticky=tk.NSEW, padx=8, pady=8)

    def schedule_ms_update_from_rx(self, rx: bytes) -> None:
        """可在串口工作线程调用；内部经 after 回主线程刷新状态行文案与 MS 表。"""
        ms = extract_ms_digit_run_from_rx(rx)
        rows, note = decode_ms_status_field_for_ui(ms)
        bracket = extract_cnc4_bracket_status_line_from_rx(rx)
        status_block = (
            format_cnc4_status_full(bracket, omit_ms_bit_decode=True) if bracket else ""
        )

        def apply():
            self._apply_ms_table(ms, rows, note)
            self._apply_status_fields_block(status_block)

        try:
            self.parent.root.after(0, apply)
        except tk.TclError:
            pass

    def _apply_status_fields_block(self, block: str) -> None:
        tw = self._status_fields_text
        if tw is None:
            return
        try:
            tw.configure(state=tk.NORMAL)
            tw.delete(1.0, tk.END)
            if block.strip():
                tw.insert(tk.END, block.rstrip() + "\n")
            else:
                tw.insert(tk.END, "（本批响应中未解析到 <…> 状态行，或内容非 ASCII 尖括号格式）\n")
            tw.configure(state=tk.DISABLED)
        except tk.TclError:
            pass

    def _apply_ms_table(self, ms_raw: str | None, rows, note: str | None) -> None:
        if self._ms_tree is None:
            return
        for iid in self._ms_tree.get_children():
            self._ms_tree.delete(iid)
        if self._ms_raw_label is not None:
            if ms_raw:
                self._ms_raw_label.config(text=f"原始 MS: {ms_raw}")
            elif note:
                self._ms_raw_label.config(text="原始 MS: —")
            else:
                self._ms_raw_label.config(text="原始 MS: （本批响应中未解析到 MS: 数字段）")
        if not rows:
            if self._ms_note_label is not None:
                self._ms_note_label.config(text=note or "")
            return
        for bit_no, name, val, mean in rows:
            self._ms_tree.insert(
                "",
                tk.END,
                text=f"[{bit_no:02d}]",
                values=(name, str(val), mean),
            )
        if self._ms_note_label is not None:
            self._ms_note_label.config(text=note or "")

    def _clear_result(self) -> None:
        if self.result_text is not None:
            try:
                self.result_text.delete(1.0, tk.END)
            except tk.TclError:
                pass
        if self._status_fields_text is not None:
            try:
                self._status_fields_text.configure(state=tk.NORMAL)
                self._status_fields_text.delete(1.0, tk.END)
                self._status_fields_text.configure(state=tk.DISABLED)
            except tk.TclError:
                pass
        if self._ms_tree is not None:
            for iid in self._ms_tree.get_children():
                self._ms_tree.delete(iid)
        if self._ms_raw_label is not None:
            self._ms_raw_label.config(text="原始 MS: —")
        if self._ms_note_label is not None:
            self._ms_note_label.config(text="")

    def _on_get_machine_info(self) -> None:
        try:
            seq = self.parent._get_realtime_sequence_value()
        except Exception as e:
            self.log(f"机器信息页: 读取实时序号失败: {e}", level="ERROR")
            return
        frame = build_get_machine_info_frame(seq)
        hex_cmd = " ".join(f"{b:02X}" for b in frame)
        self.send_command_async(hex_cmd)
