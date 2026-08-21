"""效率页：十六进制、十进制与 ASCII 互转，以及主控 CRC-16 计算。"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QSizePolicy, QVBoxLayout, QWidget

from ui.qt_style import PAD_PAGE, apply_compact_layout, compact_group_grid, make_scroll_text
from ui.qt_widget_shims import QGroupBox, QLabel, QPushButton, QtStringVar
from utils.crc_utils import calculate_crc


class EfficiencyToolsModule:
    """封装效率页的转换 UI 与转换逻辑，避免主窗口继续膨胀。"""

    def __init__(self, parent, notebook, log) -> None:
        """保存主窗口、标签页容器和日志回调。"""
        self.parent = parent
        self.notebook = notebook
        self.log = log

    def create_tab(self) -> None:
        """创建效率页：格式转换 + 主控 CRC 计算。"""
        tool_tab = QWidget(self.notebook)
        self.notebook.addTab(tool_tab, "效率")
        tab_layout = QVBoxLayout(tool_tab)
        apply_compact_layout(
            tab_layout, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=4
        )
        tab_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        hex_ascii_frame = QGroupBox(tool_tab, text="16进制、10进制与ASCII码转换")
        hex_ascii_frame.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        tab_layout.addWidget(hex_ascii_frame, 0, Qt.AlignmentFlag.AlignTop)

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

        crc_frame = QGroupBox(tool_tab, text="主控 CRC-16（发送组帧算法）")
        crc_frame.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        tab_layout.addWidget(crc_frame, 0, Qt.AlignmentFlag.AlignTop)
        crc_outer = QVBoxLayout(crc_frame)
        apply_compact_layout(crc_outer, margins=(8, 10, 8, 8), spacing=4)
        crc_hint = QLabel(
            crc_frame,
            text="与主控 FE FE 组帧相同（初值 0xFFFF）。粘贴「帧头～载荷」或任意十六进制字节。",
        )
        crc_hint.setWordWrap(True)
        crc_hint.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        crc_outer.addWidget(crc_hint)
        crc_body = QWidget(crc_frame)
        crc_outer.addWidget(crc_body)
        cg = compact_group_grid(QGridLayout(crc_body))
        crc_body._qt_grid = cg
        cg.setVerticalSpacing(6)
        cg.setContentsMargins(0, 0, 0, 0)
        cg.setColumnStretch(1, 1)
        self._conv_row(
            0,
            "16进制输入:",
            "crc_input_var",
            self.calc_main_crc,
            "crc_result_var",
            crc_body,
            button_text="计算CRC",
        )

        send_frame = QGroupBox(tool_tab, text="十六进制载荷 → 主控封装发送")
        send_frame.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        tab_layout.addWidget(send_frame, 0, Qt.AlignmentFlag.AlignTop)
        send_outer = QVBoxLayout(send_frame)
        apply_compact_layout(send_outer, margins=(8, 10, 8, 8), spacing=4)
        send_hint = QLabel(
            send_frame,
            text="粘贴载荷十六进制后封装为队列 FE FE…FA 发送；已是完整帧则原样发送。",
        )
        send_hint.setWordWrap(True)
        send_hint.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        send_outer.addWidget(send_hint)
        send_body = QWidget(send_frame)
        send_outer.addWidget(send_body)
        sg = compact_group_grid(QGridLayout(send_body))
        send_body._qt_grid = sg
        sg.setVerticalSpacing(6)
        sg.setContentsMargins(0, 0, 0, 0)
        sg.setColumnStretch(1, 1)
        QLabel(send_body, text="16进制载荷:").grid(row=0, column=0, padx=2, pady=2, sticky="nw")
        self.hex_send_var = QtStringVar(
            value=(
                "485754443a010801020a000000483031323630363031413030303341"
                "0000000000000000323032363037303999f3"
            )
        )
        send_in_wrap, send_in_edit = make_scroll_text(
            send_body, height_lines=4, read_only=False, mono_size=10
        )
        self.hex_send_var._bind_widget(send_in_edit)
        send_in_wrap.setMinimumWidth(320)
        send_in_wrap.grid(row=0, column=1, padx=2, pady=2, sticky="ew")
        QPushButton(
            send_body, text="封装发送", command=self.send_hex_payload, compact=True
        ).grid(row=0, column=2, padx=4, pady=2, sticky="nw")
        QLabel(send_body, text="结果:").grid(row=1, column=0, padx=2, pady=2, sticky="nw")
        self.hex_send_result_var = QtStringVar()
        send_out_wrap, send_out_edit = make_scroll_text(
            send_body, height_lines=3, read_only=True, mono_size=10
        )
        self.hex_send_result_var._bind_widget(send_out_edit)
        send_out_wrap.setMinimumWidth(320)
        send_out_wrap.grid(row=1, column=1, columnspan=2, padx=2, pady=2, sticky="ew")

    def _conv_row(
        self,
        row,
        label,
        var_attr,
        cmd,
        result_var_attr,
        host,
        *,
        button_text: str = "转换",
    ) -> None:
        """创建一组转换输入、按钮和结果输出控件。"""
        QLabel(host, text=label).grid(row=row, column=0, padx=2, pady=2, sticky="nw")
        var = QtStringVar()
        setattr(self, var_attr, var)
        in_wrap, in_edit = make_scroll_text(host, height_lines=3, read_only=False, mono_size=10)
        var._bind_widget(in_edit)
        in_wrap.setMinimumWidth(320)
        in_wrap.grid(row=row, column=1, padx=2, pady=2, sticky="ew")
        QPushButton(host, text=button_text, command=cmd, compact=True).grid(
            row=row, column=2, padx=4, pady=2, sticky="nw"
        )
        QLabel(host, text="结果:").grid(row=row + 1, column=0, padx=2, pady=2, sticky="nw")
        rvar = QtStringVar()
        setattr(self, result_var_attr, rvar)
        out_wrap, out_edit = make_scroll_text(host, height_lines=2, read_only=True, mono_size=10)
        rvar._bind_widget(out_edit)
        out_wrap.setMinimumWidth(320)
        out_wrap.grid(row=row + 1, column=1, columnspan=2, padx=2, pady=2, sticky="ew")

    @staticmethod
    def _parse_hex_bytes(raw: str) -> bytes:
        """解析空格/连续十六进制为字节；非法时抛 ValueError。"""
        text = " ".join((raw or "").split())
        if not text:
            raise ValueError("请输入16进制数据")
        data = bytearray()
        if " " in text:
            for token in text.split():
                piece = token[2:] if token.lower().startswith("0x") else token
                if not re.fullmatch(r"[0-9A-Fa-f]{1,2}", piece):
                    raise ValueError(f"非法十六进制: {token!r}")
                data.append(int(piece, 16))
        else:
            compact = text[2:] if text.lower().startswith("0x") else text
            if len(compact) % 2 != 0:
                raise ValueError("16进制数据长度必须为偶数")
            if not re.fullmatch(r"[0-9A-Fa-f]+", compact):
                raise ValueError("含非法十六进制字符")
            for i in range(0, len(compact), 2):
                data.append(int(compact[i : i + 2], 16))
        return bytes(data)

    def calc_main_crc(self) -> None:
        """按主控组帧算法计算 CRC-16（大端两字节写入帧内）。"""
        try:
            raw = self.crc_input_var.get()
            data = self._parse_hex_bytes(raw)
            crc = calculate_crc(data)
            hi, lo = (crc >> 8) & 0xFF, crc & 0xFF
            out = (
                f"0x{crc:04X}  |  大端(写入帧): {hi:02X} {lo:02X}  |  "
                f"小端: {lo:02X} {hi:02X}  |  字节数={len(data)}"
            )
            self.crc_result_var.set(out)
            self.log(f"主控CRC计算: 输入={raw.strip()!r}, CRC=0x{crc:04X}")
        except Exception as e:
            self.crc_result_var.set(f"计算失败: {e}")
            self.log(f"主控CRC计算失败: {e}")

    @staticmethod
    def _build_queue_frame(payload: bytes, sequence: int) -> bytes:
        """按主控队列消息组 FE FE 帧（消息 ID 0x01）。"""
        if len(payload) > 255:
            raise ValueError(f"载荷超出255字节({len(payload)})")
        frame = bytearray(b"\xFE\xFE\x01")
        frame.append(sequence & 0xFF)
        frame.append(len(payload) & 0xFF)
        frame.extend(payload)
        crc = calculate_crc(frame)
        frame.extend(crc.to_bytes(2, byteorder="big"))
        frame.append(0xFA)
        return bytes(frame)

    def send_hex_payload(self) -> None:
        """把十六进制载荷封装为队列帧并发送到主控。"""
        try:
            raw = self.hex_send_var.get()
            data = self._parse_hex_bytes(raw)
        except Exception as e:
            self.hex_send_result_var.set(f"解析失败: {e}")
            self.log(f"十六进制封装发送失败: {e}")
            return

        host = self.parent
        serial = getattr(host, "serial_comm", None)
        if serial is None or not serial.is_connected():
            self.hex_send_result_var.set("未连接设备，请先连接串口或小屏")
            return

        # 已是完整协议帧：按十六进制字符串走原样发送路径
        if len(data) >= 9 and data[:2] == b"\xFE\xFE" and data[-1] == 0xFA:
            hex_cmd = " ".join(f"{b:02X}" for b in data)
            try:
                host.send_command(hex_cmd)
            except Exception as e:
                self.hex_send_result_var.set(f"发送失败: {e}")
                self.log(f"十六进制整帧发送失败: {e}")
                return
            self.hex_send_result_var.set(f"已原样发送完整帧（{len(data)} 字节）:\n{hex_cmd}")
            self.log(f"十六进制整帧已发送: {hex_cmd}")
            return

        seq = 0
        get_seq = getattr(host, "_get_queue_sequence_value", None)
        if callable(get_seq):
            try:
                seq = int(get_seq()) & 0xFF
            except Exception:
                seq = 0
        try:
            preview = self._build_queue_frame(data, seq)
        except Exception as e:
            self.hex_send_result_var.set(f"组帧失败: {e}")
            return

        try:
            host.send_command(data)
        except Exception as e:
            self.hex_send_result_var.set(f"发送失败: {e}")
            self.log(f"十六进制载荷发送失败: {e}")
            return

        frame_hex = " ".join(f"{b:02X}" for b in preview)
        payload_hex = " ".join(f"{b:02X}" for b in data)
        self.hex_send_result_var.set(
            f"已封装发送 载荷{len(data)}字节 / 预览帧{len(preview)}字节\n"
            f"载荷: {payload_hex}\n"
            f"预览帧(序号0x{seq:02X}): {frame_hex}"
        )
        self.log(
            f"十六进制载荷已封装发送: payload_len={len(data)} preview={frame_hex}"
        )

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
