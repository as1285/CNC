"""效率页：十六进制、十进制与 ASCII 互转工具。"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QSizePolicy, QVBoxLayout, QWidget

from ui.qt_style import compact_group_grid, make_scroll_page, make_scroll_text
from ui.qt_widget_shims import QGroupBox, QLabel, QPushButton, QtStringVar


class EfficiencyToolsModule:
    """封装效率页的转换 UI 与转换逻辑，避免主窗口继续膨胀。"""

    def __init__(self, parent, notebook, log) -> None:
        """保存主窗口、标签页容器和日志回调。"""
        self.parent = parent
        self.notebook = notebook
        self.log = log

    def create_tab(self) -> None:
        """创建效率页及四组格式转换控件。"""
        tool_tab = QWidget(self.notebook)
        self.notebook.addTab(tool_tab, "效率")
        tab_layout = QVBoxLayout(tool_tab)
        tab_layout.setContentsMargins(0, 0, 0, 0)
        scroll, scrollable_frame, inner_layout = make_scroll_page(tool_tab)
        tab_layout.addWidget(scroll)
        inner_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        hex_ascii_frame = QGroupBox(scrollable_frame, text="16进制、10进制与ASCII码转换")
        hex_ascii_frame.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        inner_layout.addWidget(hex_ascii_frame, 1, Qt.AlignmentFlag.AlignTop)

        hg = compact_group_grid(QGridLayout(hex_ascii_frame))
        hex_ascii_frame._qt_grid = hg
        hg.setVerticalSpacing(6)
        hg.setContentsMargins(8, 10, 8, 8)
        hg.setColumnStretch(1, 1)

        self._conv_row(
            0, "16进制转ASCII:", "hex_to_ascii_var", self.hex_to_ascii, "hex_to_ascii_result_var", hex_ascii_frame
        )
        self._conv_row(
            2, "ASCII转16进制:", "ascii_to_hex_var", self.ascii_to_hex, "ascii_to_hex_result_var", hex_ascii_frame
        )
        self._conv_row(
            4, "16进制转10进制:", "hex_to_dec_var", self.hex_to_decimal, "hex_to_dec_result_var", hex_ascii_frame
        )
        self._conv_row(
            6, "10进制转16进制:", "dec_to_hex_var", self.decimal_to_hex, "dec_to_hex_result_var", hex_ascii_frame
        )
        hg.setRowStretch(8, 1)
        inner_layout.addStretch(1)

    def _conv_row(self, row, label, var_attr, cmd, result_var_attr, host) -> None:
        """创建一组转换输入、按钮和结果输出控件。"""
        QLabel(host, text=label).grid(row=row, column=0, padx=2, pady=2, sticky="nw")
        var = QtStringVar()
        setattr(self, var_attr, var)
        in_wrap, in_edit = make_scroll_text(host, height_lines=5, read_only=False, mono_size=10)
        var._bind_widget(in_edit)
        in_wrap.setMinimumWidth(420)
        in_wrap.grid(row=row, column=1, padx=2, pady=2, sticky="ew")
        QPushButton(host, text="转换", command=cmd, compact=True).grid(
            row=row, column=2, padx=4, pady=2, sticky="nw"
        )
        QLabel(host, text="结果:").grid(row=row + 1, column=0, padx=2, pady=2, sticky="nw")
        rvar = QtStringVar()
        setattr(self, result_var_attr, rvar)
        out_wrap, out_edit = make_scroll_text(host, height_lines=4, read_only=True, mono_size=10)
        rvar._bind_widget(out_edit)
        out_wrap.setMinimumWidth(420)
        out_wrap.grid(row=row + 1, column=1, columnspan=2, padx=2, pady=2, sticky="ew")

    def hex_to_ascii(self) -> None:
        """将十六进制文本转换为 ASCII/UTF-8 字符串。"""
        try:
            input_data = " ".join(self.hex_to_ascii_var.get().split())
            if not input_data:
                self.hex_to_ascii_result_var.set("请输入16进制数据")
                return

            data = bytearray()
            if " " in input_data:
                for hex_byte in input_data.split():
                    data.append(int(hex_byte, 16))
            else:
                if len(input_data) % 2 != 0:
                    self.hex_to_ascii_result_var.set("16进制数据长度必须为偶数")
                    return
                for i in range(0, len(input_data), 2):
                    data.append(int(input_data[i : i + 2], 16))

            processed_data = bytearray()
            index = 0
            while index < len(data):
                if index + 1 < len(data) and data[index] == 0xFE and data[index + 1] == 0xFE:
                    if index + 8 >= len(data):
                        index += 2
                        continue
                    payload_length = data[index + 4]
                    expected_length = 8 + payload_length
                    if index + expected_length > len(data):
                        index += 2
                        continue
                    payload = data[index + 5 : index + 5 + payload_length]
                    frame_tail = data[index + 5 + payload_length + 2]
                    if frame_tail == 0xFA:
                        processed_data.extend(payload)
                        index += expected_length
                    else:
                        index += 2
                else:
                    processed_data.append(data[index])
                    index += 1

            if not processed_data:
                processed_data = data
            ascii_str = processed_data.decode("utf-8", errors="replace")
            self.hex_to_ascii_result_var.set(ascii_str)
            self.log(f"16进制转ASCII成功: 输入={input_data}, 结果={ascii_str}")
        except Exception as e:
            self.hex_to_ascii_result_var.set(f"转换失败: {str(e)}")
            self.log(f"16进制转ASCII失败: {str(e)}")

    def ascii_to_hex(self) -> None:
        """将 ASCII 字符串转换为空格分隔的十六进制。"""
        try:
            input_data = self.ascii_to_hex_var.get().strip()
            if not input_data:
                self.ascii_to_hex_result_var.set("请输入ASCII数据")
                return
            hex_str = " ".join(f"{ord(c):02X}" for c in input_data)
            self.ascii_to_hex_result_var.set(hex_str)
            self.log(f"ASCII转16进制成功: 输入={input_data}, 结果={hex_str}")
        except Exception as e:
            self.ascii_to_hex_result_var.set(f"转换失败: {str(e)}")
            self.log(f"ASCII转16进制失败: {str(e)}")

    def hex_to_decimal(self) -> None:
        """将空格或逗号分隔的十六进制转换为十进制。"""
        try:
            raw = self.hex_to_dec_var.get().strip()
            if not raw:
                self.hex_to_dec_result_var.set("请输入16进制")
                return
            parts = [p for p in re.split(r"[\s,]+", raw.replace("，", ",")) if p.strip()]
            if not parts:
                self.hex_to_dec_result_var.set("请输入16进制")
                return
            decimals = []
            for p in parts:
                token = p.strip()
                if token.lower().startswith("0x"):
                    token = token[2:]
                if not re.fullmatch(r"[0-9A-Fa-f]+", token):
                    self.hex_to_dec_result_var.set(f"非法十六进制: {p!r}")
                    return
                decimals.append(str(int(token, 16)))
            out = " ".join(decimals)
            self.hex_to_dec_result_var.set(out)
            self.log(f"16进制转10进制: 输入={raw}, 结果={out}")
        except Exception as e:
            self.hex_to_dec_result_var.set(f"转换失败: {str(e)}")
            self.log(f"16进制转10进制失败: {str(e)}")

    def decimal_to_hex(self) -> None:
        """将空格或逗号分隔的十进制转换为十六进制。"""
        try:
            raw = self.dec_to_hex_var.get().strip()
            if not raw:
                self.dec_to_hex_result_var.set("请输入10进制")
                return
            parts = [p for p in re.split(r"[\s,]+", raw.replace("，", ",")) if p.strip()]
            if not parts:
                self.dec_to_hex_result_var.set("请输入10进制")
                return
            hex_values = []
            for p in parts:
                token = p.strip()
                if not re.fullmatch(r"[0-9]+", token):
                    self.dec_to_hex_result_var.set(f"非法十进制: {p!r}")
                    return
                hex_values.append(f"{int(token):02X}")
            out = " ".join(hex_values)
            self.dec_to_hex_result_var.set(out)
            self.log(f"10进制转16进制: 输入={raw}, 结果={out}")
        except Exception as e:
            self.dec_to_hex_result_var.set(f"转换失败: {str(e)}")
            self.log(f"10进制转16进制失败: {str(e)}")
