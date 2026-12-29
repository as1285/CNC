"""效率：离线进制/ASCII 转换，以及主控帧 CRC-16 试算，不访问设备。

挂载：主窗口顶层「效率」。

- 16 进制 ↔ ASCII、10 进制 ↔ 16 进制，方便对照串口日志
- CRC：对输入字节做与主控相同的查表 CRC-16（``utils.crc_utils.calculate_crc``，
  初值 0xFFFF），用于手组 ``FE FE … FA`` 时核对校验
- 变频器屏显频率 ↔ 主轴转速（对齐固件 ``spindle_rpm_to_hz``）

不发串口、不改配置。单板 MODBUS CRC 请用单板测试页或协议模块，勿用本页结果。
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ui.qt_style import apply_compact_layout, compact_group_grid, make_scroll_page, make_scroll_text
from ui.qt_widget_shims import QGroupBox, QLabel, QLineEdit, QPushButton, QtStringVar
from utils.crc_utils import calculate_crc
from utils.vfd_freq_rpm import (
    MOTOR_LABELS,
    MotorKind,
    format_hz,
    format_rpm,
    hz_to_register,
    hz_to_rpm,
    rpm_to_hz,
)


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
        # 窗口矮时整页滚动，不把输入框压扁
        scroll, page, tab_layout = make_scroll_page(tool_tab)
        outer = QVBoxLayout(tool_tab)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        tool_tab = page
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

        self._build_vfd_freq_rpm_group(tool_tab, tab_layout)

    def _build_vfd_freq_rpm_group(self, tool_tab: QWidget, tab_layout: QVBoxLayout) -> None:
        """创建变频器屏显频率与主轴转速双向换算区（单行：输入→按钮→结果）。"""
        vfd_frame = QGroupBox(tool_tab, text="变频器频率 ↔ 主轴转速（对照显示屏）")
        vfd_frame.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )
        tab_layout.addWidget(vfd_frame, 0, Qt.AlignmentFlag.AlignTop)
        outer = QVBoxLayout(vfd_frame)
        apply_compact_layout(outer, margins=(8, 10, 8, 8), spacing=6)

        head = QHBoxLayout()
        apply_compact_layout(head, margins=(0, 0, 0, 0), spacing=8)
        head.addWidget(QLabel(vfd_frame, text="电机类型:"))
        self.vfd_motor_combo = QComboBox(vfd_frame)
        for key, label in MOTOR_LABELS.items():
            self.vfd_motor_combo.addItem(label, key)
        self.vfd_motor_combo.setFixedWidth(160)
        head.addWidget(self.vfd_motor_combo)
        hint = QLabel(
            vfd_frame,
            text="JST/HXL：n=f×60；德磁DC：n=f×30（rpm≥17970 钳位 599.00 Hz）",
        )
        hint.setWordWrap(False)
        hint.setStyleSheet("color: #666;")
        head.addWidget(hint, 1)
        outer.addLayout(head)

        body = QWidget(vfd_frame)
        outer.addWidget(body)
        vg = QGridLayout(body)
        compact_group_grid(vg)
        body._qt_grid = vg
        vg.setHorizontalSpacing(8)
        vg.setVerticalSpacing(8)
        vg.setContentsMargins(0, 0, 0, 0)
        vg.setColumnStretch(3, 1)

        self.vfd_rpm_var = QtStringVar("18000")
        self.vfd_hz_var = QtStringVar("300")
        self.vfd_rpm_to_hz_result_var = QtStringVar("—")
        self.vfd_hz_to_rpm_result_var = QtStringVar("—")

        self._vfd_conv_row(
            body,
            row=0,
            label="转速(rpm)",
            var=self.vfd_rpm_var,
            button_text="→ 频率",
            command=self.vfd_rpm_to_hz,
            result_var=self.vfd_rpm_to_hz_result_var,
        )
        self._vfd_conv_row(
            body,
            row=1,
            label="频率(Hz)",
            var=self.vfd_hz_var,
            button_text="→ 转速",
            command=self.vfd_hz_to_rpm,
            result_var=self.vfd_hz_to_rpm_result_var,
        )

    def _vfd_conv_row(
        self,
        host: QWidget,
        *,
        row: int,
        label: str,
        var: QtStringVar,
        button_text: str,
        command,
        result_var: QtStringVar,
    ) -> None:
        """一行：标签 | 定宽输入 | 换算按钮 | 结果标签。"""
        QLabel(host, text=f"{label}:").grid(row=row, column=0, padx=0, pady=0, sticky="w")
        edit = QLineEdit(host)
        var._bind_widget(edit)
        edit.setFixedWidth(120)
        edit.setClearButtonEnabled(True)
        edit.returnPressed.connect(command)
        edit.grid(row=row, column=1, padx=0, pady=0, sticky="w")
        QPushButton(host, text=button_text, command=command, compact=True).grid(
            row=row, column=2, padx=0, pady=0, sticky="w"
        )
        result = QLabel(host, textvariable=result_var)
        result.setWordWrap(True)
        result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        result.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        result.grid(row=row, column=3, padx=4, pady=0, sticky="ew")

    def _vfd_motor_kind(self) -> MotorKind:
        """读取当前电机类型下拉选项。"""
        data = self.vfd_motor_combo.currentData()
        if data in MOTOR_LABELS:
            return data  # type: ignore[return-value]
        return "jst_hxl"

    @staticmethod
    def _parse_positive_float(raw: str, label: str) -> float:
        """解析非负浮点数；空或非法时抛 ValueError。"""
        text = (raw or "").strip().replace("，", ".")
        if not text:
            raise ValueError(f"请输入{label}")
        try:
            value = float(text)
        except ValueError as exc:
            raise ValueError(f"{label}格式错误: {raw!r}") from exc
        if value < 0:
            raise ValueError(f"{label}不能为负")
        return value

    def vfd_rpm_to_hz(self) -> None:
        """转速 → 屏显频率，并附带 0.01 Hz 寄存器值。"""
        try:
            rpm = self._parse_positive_float(self.vfd_rpm_var.get(), "转速")
            motor = self._vfd_motor_kind()
            hz = rpm_to_hz(rpm, motor)
            reg = hz_to_register(hz)
            out = f"{format_hz(hz)} Hz（寄存器 {reg}）"
            self.vfd_rpm_to_hz_result_var.set(out)
            self.vfd_hz_var.set(format_hz(hz))
            self.log(f"变频器换算 转速→频率: {rpm} rpm → {format_hz(hz)} Hz ({MOTOR_LABELS[motor]})")
        except Exception as e:
            self.vfd_rpm_to_hz_result_var.set(f"换算失败: {e}")
            self.log(f"变频器换算 转速→频率失败: {e}")

    def vfd_hz_to_rpm(self) -> None:
        """屏显频率 → 转速。"""
        try:
            hz = self._parse_positive_float(self.vfd_hz_var.get(), "频率")
            motor = self._vfd_motor_kind()
            rpm = hz_to_rpm(hz, motor)
            out = f"{format_rpm(rpm)} rpm"
            self.vfd_hz_to_rpm_result_var.set(out)
            self.vfd_rpm_var.set(format_rpm(rpm))
            self.log(f"变频器换算 频率→转速: {format_hz(hz)} Hz → {format_rpm(rpm)} rpm ({MOTOR_LABELS[motor]})")
        except Exception as e:
            self.vfd_hz_to_rpm_result_var.set(f"换算失败: {e}")
            self.log(f"变频器换算 频率→转速失败: {e}")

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
        in_wrap, in_edit = make_scroll_text(host, height_lines=2, read_only=False, mono_size=10, fixed=True)
        var._bind_widget(in_edit)
        in_wrap.setMinimumWidth(320)
        in_wrap.grid(row=row, column=1, padx=2, pady=2, sticky="ew")
        QPushButton(host, text=button_text, command=cmd, compact=True).grid(
            row=row, column=2, padx=4, pady=2, sticky="nw"
        )
        QLabel(host, text="结果:").grid(row=row + 1, column=0, padx=2, pady=2, sticky="nw")
        rvar = QtStringVar()
        setattr(self, result_var_attr, rvar)
        out_wrap, out_edit = make_scroll_text(host, height_lines=2, read_only=True, mono_size=10, fixed=True)
        rvar._bind_widget(out_edit)
        out_wrap.setMinimumWidth(320)
        out_wrap.grid(row=row + 1, column=1, columnspan=2, padx=2, pady=2, sticky="ew")
        # grid 兼容层的 ew 只靠左不拉伸，这里让输入框和结果框占满整行
        for wrap in (in_wrap, out_wrap):
            host._qt_grid.setAlignment(wrap, Qt.AlignmentFlag.AlignTop)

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
