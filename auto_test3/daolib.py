# import struct
# import sys
# from dataclasses import dataclass

# from PySide6.QtWidgets import (
#     QApplication,
#     QComboBox,
#     QFormLayout,
#     QGridLayout,
#     QGroupBox,
#     QHBoxLayout,
#     QLabel,
#     QLineEdit,
#     QMainWindow,
#     QMessageBox,
#     QPushButton,
#     QTextEdit,
#     QVBoxLayout,
#     QWidget,
# )

# from PySide6.QtCore import QByteArray, Qt
# from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo



# @dataclass(frozen=True)
# class Choice:
#     text: str
#     value: int


# LIGHT_CHOICES = [
#     Choice("0 - 不亮", 0),
#     Choice("1 - 绿色", 1),
#     Choice("2 - 红色", 2),
#     Choice("3 - 蓝色", 3),
#     Choice("4 - 白色", 4),
# ]


# TOOL_TYPES = [
#     Choice("1 - 平铣刀", 1),
#     Choice("2 - 圆鼻铣刀", 2),
#     Choice("3 - 球刀", 3),
#     Choice("4 - 圆角倒角刀", 4),
#     Choice("5 - 倒角刀", 5),
#     Choice("6 - 锥形刀", 6),
#     Choice("7 - T型刀", 7),
#     Choice("8 - 钻孔刀", 8),
#     Choice("9 - 螺纹铣刀", 9),
# ]


# class ToolMagazineWindow(QMainWindow):
#     def __init__(self) -> None:
#         super().__init__()
#         self.setWindowTitle("刀库协议控制界面")
#         self.resize(980, 720)
#         self.serial = QSerialPort(self) if QSerialPort is not None else None
#         self.controls: dict[str, QComboBox] = {}

#         root = QWidget()
#         root_layout = QVBoxLayout(root)
#         root_layout.addWidget(self._build_serial_group())
#         root_layout.addLayout(self._build_control_layout())
#         root_layout.addWidget(self._build_preview_group())
#         self.setCentralWidget(root)

#         self.refresh_ports()
#         self.update_preview()

#     def _build_serial_group(self) -> QGroupBox:
#         group = QGroupBox("串口设置（手动发送，无轮询）")
#         layout = QHBoxLayout(group)

#         self.port_box = QComboBox()
#         self.baud_box = QComboBox()
#         self.baud_box.addItems(["115200", "57600", "38400", "19200", "9600"])
#         self.refresh_button = QPushButton("刷新串口")
#         self.connect_button = QPushButton("连接")

#         self.refresh_button.clicked.connect(self.refresh_ports)
#         self.connect_button.clicked.connect(self.toggle_serial)

#         layout.addWidget(QLabel("端口"))
#         layout.addWidget(self.port_box, 2)
#         layout.addWidget(QLabel("波特率"))
#         layout.addWidget(self.baud_box)
#         layout.addWidget(self.refresh_button)
#         layout.addWidget(self.connect_button)

#         if QSerialPort is None:
#             self.connect_button.setEnabled(False)
#             self.refresh_button.setEnabled(False)
#             self.port_box.addItem("当前 PySide6 未包含 QtSerialPort")

#         return group

#     def _build_control_layout(self) -> QGridLayout:
#         layout = QGridLayout()
#         layout.addWidget(self._build_motion_group(), 0, 0)
#         layout.addWidget(self._build_light_group(), 0, 1)
#         layout.addWidget(self._build_rfid_group(), 1, 0, 1, 2)
#         return layout

#     def _build_motion_group(self) -> QGroupBox:
#         group = QGroupBox("刀库动作")
#         form = QFormLayout(group)

#         self.controls["reset_servo"] = self._combo(
#             [
#                 Choice("0 - 不校准", 0),
#                 Choice("1 - 自动校准", 1),
#                 Choice("2 - 设置当前位置为零位", 2),
#             ]
#         )
#         self.controls["door"] = self._combo(
#             [
#                 Choice("0 - 关门", 0),
#                 Choice("1 - 开门", 1),
#                 Choice("2 - 不控制", 2),
#             ]
#         )
#         self.controls["servo_speed"] = self._editable_combo(
#             ["0", "100", "300", "500", "800", "1000", "1500", "2000"],
#             "0",
#         )

#         form.addRow("重置舵机零位 byte5", self.controls["reset_servo"])
#         form.addRow("刀库门开关 byte6", self.controls["door"])
#         form.addRow("舵机速度 byte7-byte8", self.controls["servo_speed"])
#         return group

#     def _build_light_group(self) -> QGroupBox:
#         group = QGroupBox("灯光与功率")
#         form = QFormLayout(group)

#         for index in range(1, 6):
#             key = f"light_{index}"
#             self.controls[key] = self._combo(LIGHT_CHOICES)
#             form.addRow(f"灯{index}颜色 byte{8 + index}", self.controls[key])

#         self.controls["brightness"] = self._editable_combo(
#             ["0", "25", "50", "80", "100", "128", "180", "220", "255"],
#             "128",
#         )
#         self.controls["rfid_power"] = self._editable_combo(
#             [str(value) for value in range(0, 21)],
#             "10",
#         )

#         form.addRow("亮度 byte14", self.controls["brightness"])
#         form.addRow("RFID功率 byte15", self.controls["rfid_power"])
#         return group

#     def _build_rfid_group(self) -> QGroupBox:
#         group = QGroupBox("刀具写入数据")
#         layout = QGridLayout(group)

#         rows = [
#             ("write_tool", "写入刀号 byte16", ["0 - 不写入", "1", "2", "3", "4", "5"], "0 - 不写入"),
#             ("tool_type", "刀类 byte17", [choice.text for choice in TOOL_TYPES], TOOL_TYPES[0].text),
#             ("angle", "角度 byte18", ["0", "30", "45", "60", "90", "120", "180", "255"], "90"),
#             ("diameter", "刀具直径 byte19-byte22", ["0", "1.000", "3.175", "6.000", "6.350"], "3.175"),
#             ("pitch", "刀具螺距 byte23-byte26", ["0", "0.500", "0.750", "1.000", "1.500"], "0.500"),
#             ("flutes", "刀刃数 byte27", [str(value) for value in range(0, 8)], "3"),
#             ("blade_length", "刃长 byte28", ["0", "5", "10", "15", "20", "30", "50", "127"], "10"),
#             ("shank_diameter", "刀柄直径 byte29", ["0", "3", "4", "6", "8", "10", "12", "127"], "6"),
#             ("overall_length", "总长 byte30", ["0", "25", "38", "50", "60", "75", "100", "127"], "50"),
#             ("use_time", "使用时间 byte31-byte32", ["0", "60", "600", "3600", "6000", "65535"], "0"),
#         ]

#         for row, (key, label, items, default) in enumerate(rows):
#             box = self._editable_combo(items, default)
#             if key == "tool_type":
#                 box.setEditable(False)
#             self.controls[key] = box
#             layout.addWidget(QLabel(label), row // 2, (row % 2) * 2)
#             layout.addWidget(box, row // 2, (row % 2) * 2 + 1)

#         return group

#     def _build_preview_group(self) -> QGroupBox:
#         group = QGroupBox("发送帧预览")
#         layout = QVBoxLayout(group)

#         self.hex_preview = QTextEdit()
#         self.hex_preview.setReadOnly(True)
#         self.hex_preview.setMinimumHeight(100)
#         self.status_line = QLineEdit()
#         self.status_line.setReadOnly(True)

#         button_layout = QHBoxLayout()
#         self.preview_button = QPushButton("生成预览")
#         self.copy_button = QPushButton("复制HEX")
#         self.send_button = QPushButton("发送一次")
#         self.preview_button.clicked.connect(self.update_preview)
#         self.copy_button.clicked.connect(self.copy_hex)
#         self.send_button.clicked.connect(self.send_once)

#         button_layout.addWidget(self.preview_button)
#         button_layout.addWidget(self.copy_button)
#         button_layout.addStretch()
#         button_layout.addWidget(self.send_button)

#         layout.addWidget(self.hex_preview)
#         layout.addWidget(self.status_line)
#         layout.addLayout(button_layout)
#         return group

#     def _combo(self, choices: list[Choice]) -> QComboBox:
#         box = QComboBox()
#         for choice in choices:
#             box.addItem(choice.text, choice.value)
#         box.currentIndexChanged.connect(self.update_preview)
#         return box

#     def _editable_combo(self, items: list[str], default: str) -> QComboBox:
#         box = QComboBox()
#         box.setEditable(True)
#         box.addItems(items)
#         index = box.findText(default)
#         if index >= 0:
#             box.setCurrentIndex(index)
#         else:
#             box.setEditText(default)
#         box.currentTextChanged.connect(self.update_preview)
#         return box

#     def refresh_ports(self) -> None:
#         if QSerialPortInfo is None:
#             return
#         current = self.port_box.currentText()
#         self.port_box.clear()
#         for port in QSerialPortInfo.availablePorts():
#             self.port_box.addItem(port.portName())
#         if not self.port_box.count():
#             self.port_box.addItem("无可用串口")
#         index = self.port_box.findText(current)
#         if index >= 0:
#             self.port_box.setCurrentIndex(index)

#     def toggle_serial(self) -> None:
#         if self.serial is None:
#             return
#         if self.serial.isOpen():
#             self.serial.close()
#             self.connect_button.setText("连接")
#             self.status_line.setText("串口已断开")
#             return

#         port = self.port_box.currentText()
#         if not port or port == "无可用串口":
#             QMessageBox.warning(self, "串口不可用", "请先选择可用串口。")
#             return

#         self.serial.setPortName(port)
#         self.serial.setBaudRate(int(self.baud_box.currentText()))
#         if not self.serial.open(QSerialPort.ReadWrite):
#             QMessageBox.critical(self, "连接失败", self.serial.errorString())
#             return

#         self.connect_button.setText("断开")
#         self.status_line.setText(f"已连接 {port}，不会自动轮询发送。")

#     def update_preview(self) -> None:
#         try:
#             frame = self.build_frame()
#         except ValueError as exc:
#             self.hex_preview.setPlainText("")
#             self.status_line.setText(str(exc))
#             return
#         self.hex_preview.setPlainText(frame.hex(" ").upper())
#         self.status_line.setText(f"共 {len(frame)} 字节，点击“发送一次”才会写入串口。")

#     def copy_hex(self) -> None:
#         QApplication.clipboard().setText(self.hex_preview.toPlainText())
#         self.status_line.setText("HEX 已复制到剪贴板。")

#     def send_once(self) -> None:
#         try:
#             frame = self.build_frame()
#         except ValueError as exc:
#             QMessageBox.warning(self, "参数错误", str(exc))
#             return
#         if self.serial is None:
#             QMessageBox.warning(self, "串口模块缺失", "当前 PySide6 未安装 QtSerialPort，无法发送。")
#             return
#         if not self.serial.isOpen():
#             QMessageBox.warning(self, "串口未连接", "请先连接串口。")
#             return
#         written = self.serial.write(QByteArray(frame))
#         self.status_line.setText(f"已发送 {written} 字节：{frame.hex(' ').upper()}")

#     def build_frame(self) -> bytearray:
#         frame = bytearray(36)
#         frame[0:5] = bytes([0xFE, 0xFE, 0x21, 0x01, 0x01])
#         frame[5] = self._combo_value("reset_servo")
#         frame[6] = self._combo_value("door")

#         speed = self._number("servo_speed", 0, 65535)
#         frame[7] = (speed >> 8) & 0xFF
#         frame[8] = speed & 0xFF

#         for index in range(1, 6):
#             frame[8 + index] = self._combo_value(f"light_{index}")

#         frame[14] = self._number("brightness", 0, 255)
#         frame[15] = self._number("rfid_power", 0, 20)
#         frame[16] = self._number("write_tool", 0, 5)
#         frame[17] = self._number("tool_type", 1, 127)
#         frame[18] = self._number("angle", 0, 255)

#         # The protocol table allocates four bytes each for diameter and pitch.
#         frame[19:23] = struct.pack(">f", self._float_number("diameter", 0, 65535))
#         frame[23:27] = struct.pack(">f", self._float_number("pitch", 0, 65535))

#         frame[27] = self._number("flutes", 0, 7)
#         frame[28] = self._number("blade_length", 0, 127)
#         frame[29] = self._number("shank_diameter", 0, 127)
#         frame[30] = self._number("overall_length", 0, 127)
#         use_time = self._number("use_time", 0, 65535)
#         frame[31] = (use_time >> 8) & 0xFF
#         frame[32] = use_time & 0xFF

#         crc = crc_chk_value(frame[2:33])
#         frame[33] = (crc >> 8) & 0xFF
#         frame[34] = crc & 0xFF
#         frame[35] = 0xFA
#         return frame

#     def _combo_value(self, key: str) -> int:
#         value = self.controls[key].currentData()
#         if value is None:
#             return self._number(key, 0, 255)
#         return int(value)

#     def _number(self, key: str, minimum: int, maximum: int) -> int:
#         text = self.controls[key].currentText()
#         if " - " in text:
#             text = text.split(" - ", 1)[0]
#         try:
#             value = int(float(text.strip()))
#         except ValueError as exc:
#             raise ValueError(f"{key} 需要输入数字。") from exc
#         if not minimum <= value <= maximum:
#             raise ValueError(f"{key} 超出范围，应为 {minimum}~{maximum}。")
#         return value

#     def _float_number(self, key: str, minimum: float, maximum: float) -> float:
#         text = self.controls[key].currentText()
#         try:
#             value = float(text.strip())
#         except ValueError as exc:
#             raise ValueError(f"{key} 需要输入数字。") from exc
#         if not minimum <= value <= maximum:
#             raise ValueError(f"{key} 超出范围，应为 {minimum:g}~{maximum:g}。")
#         return value


# def crc_chk_value(data: bytes) -> int:
#     """CRC algorithm matching the device-side crc_chk_value() implementation."""
#     crc = 0xFFFF
#     for byte in data:
#         crc ^= byte
#         for _ in range(8):
#             if crc & 0x0001:
#                 crc = (crc >> 1) ^ 0xA001
#             else:
#                 crc >>= 1
#     return crc & 0xFFFF


# def main() -> None:
#     app = QApplication(sys.argv)
#     app.setStyle("Fusion")
#     window = ToolMagazineWindow()
#     window.show()
#     sys.exit(app.exec())


# if __name__ == "__main__":
#     main()

