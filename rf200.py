"""RF200 独立串口 UHF 读写器（从打包版 auto_test3 ``rf200.pyd`` 还原）。

帧格式：``AA`` + EBV(len) + CMD + payload + ``55``；payload 内 ``AA``/``55`` 做字节填充。
串口 **57600 8N1**，无 CRC16，应答超时 1500ms。
标签 UII/EPC：PC 必须为 ``40 00``，其后固定 16 字节刀具数据。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QIODevice, QObject, QTimer, Signal
from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo

SOF = 0xAA
EOF = 0x55

CMD_GET_STATUS = 0x01
CMD_SINGLE_READ_DATA = 0x02
CMD_SINGLE_BLOCK_WRITE_DATA = 0x03
BANK_UII = 0x01
UII_PC = 0x4000
UII_START_WORD = 1  # EPC bank：word0=CRC，word1=PC
UII_WORD_COUNT = 9  # PC + 8 word / 16 字节刀具数据
UII_DATA_SIZE = 16
RF200_TOOL_DATA_SIZE = 16
RESPONSE_TIMEOUT_MS = 1500
BAUD_RATE = 57600

_U8_FIELDS = ("type", "coating", "angle", "flutes")
_U16_X1000_FIELDS = (
    "blade_diameter",
    "hilt_diameter",
    "shoulder_diameter",
    "pitch",
    "blade_length",
)
_U16_INT_FIELDS = ("use_time",)


def _encode_ebv(value: int) -> bytes:
    if value < 0 or value > 0x0FFFFFFF:
        raise ValueError("RF200 帧长度超出 EBV 范围")
    if value < 0x80:
        return bytes([value])
    chunks: list[int] = []
    n = value
    while True:
        chunks.append(n & 0x7F)
        n >>= 7
        if n == 0:
            break
    chunks.reverse()
    for i in range(len(chunks) - 1):
        chunks[i] |= 0x80
    return bytes(chunks)


def _decode_ebv(data: bytes, offset: int = 0) -> tuple[int, int]:
    if offset >= len(data):
        raise ValueError("RF200 LEN 字段不完整")
    value = 0
    size = 0
    while True:
        if offset + size >= len(data):
            raise ValueError("RF200 LEN 字段不完整")
        block = data[offset + size]
        size += 1
        value = (value << 7) | (block & 0x7F)
        if block & 0x80 == 0:
            break
        if size > 4:
            raise ValueError("RF200 LEN 字段无效")
    return value, size


def _stuff(data: bytes) -> bytes:
    out = bytearray()
    for byte in data:
        if byte in (SOF, EOF):
            out.append(SOF)
            out.append(byte ^ 0x20)
        else:
            out.append(byte)
    return bytes(out)


def _unstuff(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        if data[i] == SOF:
            if i + 1 >= n:
                raise ValueError("RF200 响应解析失败：转义不完整")
            out.append(data[i + 1] ^ 0x20)
            i += 2
            continue
        out.append(data[i])
        i += 1
    return bytes(out)


def build_frame(command: int, payload: bytes = b"") -> bytes:
    body = bytes([command & 0xFF]) + payload
    inner = _encode_ebv(len(body)) + body
    return bytes([SOF]) + _stuff(inner) + bytes([EOF])


def parse_frame(frame: bytes) -> tuple[int, bytes]:
    if len(frame) < 4 or frame[0] != SOF or frame[-1] != EOF:
        raise ValueError("RF200 响应解析失败：帧头尾无效")
    inner = _unstuff(frame[1:-1])
    length, size = _decode_ebv(inner, 0)
    body = inner[size:]
    if length != len(body):
        raise ValueError(
            f"RF200 长度不匹配：LEN={length}，实际帧长={len(body)}"
        )
    if not body:
        raise ValueError("RF200 LEN 字段无效")
    return body[0], body[1:]


def _integer(values: dict[str, Any], name: str, minimum: int, maximum: int) -> int:
    raw = values.get(name, 0)
    try:
        number = int(float(str(raw).strip().split()[0]))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"RF200 参数错误：{name} 必须是整数") from exc
    if number < minimum or number > maximum:
        raise ValueError(f"{name} 必须在 {minimum}～{maximum} 范围内")
    return number


def _fixed_1000(values: dict[str, Any], name: str) -> int:
    raw = values.get(name, 0)
    try:
        scaled = int(round(float(str(raw).strip().split()[0]) * 1000.0))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"RF200 参数错误：{name} 必须是数字") from exc
    if scaled < 0 or scaled > 65535:
        raise ValueError(f"{name} 乘以1000后必须在 0～65535 范围内")
    return scaled


def encode_rf200_tool_data(values: dict[str, Any]) -> bytes:
    """把表单字段打成 16 字节：4×uint8 + 5×uint16×1000 + use_time uint16。"""
    parts = bytearray()
    for name in _U8_FIELDS:
        parts.append(_integer(values, name, 0, 255) & 0xFF)
    for name in _U16_X1000_FIELDS:
        parts.extend(_fixed_1000(values, name).to_bytes(2, "big"))
    parts.extend(_integer(values, "use_time", 0, 65535).to_bytes(2, "big"))
    if len(parts) != RF200_TOOL_DATA_SIZE:
        raise ValueError(f"RF200 刀具数据不足：需要{RF200_TOOL_DATA_SIZE}字节")
    return bytes(parts)


def decode_rf200_tool_data(data: bytes) -> dict[str, str]:
    if len(data) < RF200_TOOL_DATA_SIZE:
        raise ValueError(f"RF200 刀具数据不足：需要{RF200_TOOL_DATA_SIZE}字节")
    blob = data[:RF200_TOOL_DATA_SIZE]
    values: dict[str, str] = {}
    for index, name in enumerate(_U8_FIELDS):
        values[name] = str(blob[index])
    offset = 4
    for name in _U16_X1000_FIELDS:
        raw = int.from_bytes(blob[offset : offset + 2], "big")
        values[name] = f"{raw / 1000.0:.3f}".rstrip("0").rstrip(".")
        offset += 2
    values["use_time"] = str(int.from_bytes(blob[offset : offset + 2], "big"))
    return values


def _pc_bytes() -> bytes:
    return UII_PC.to_bytes(2, "big")


def _format_pc(raw: bytes) -> str:
    return " ".join(f"{byte:02X}" for byte in raw[:2])


class RF200Client(QObject):
    """RF200 UART 客户端（AA…55 协议，57600/8N1，无 CRC16）。"""

    connected_changed = Signal(bool)
    tool_data_read = Signal(dict)
    log = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._serial: QSerialPort | None = None
        self._rx = bytearray()
        self._pending: str | None = None
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(RESPONSE_TIMEOUT_MS)
        self._timeout.timeout.connect(self._on_timeout)
        self._write_payload: bytes | None = None

    @staticmethod
    def available_ports() -> list[str]:
        return [info.portName() for info in QSerialPortInfo.availablePorts()]

    def is_open(self) -> bool:
        return self._serial is not None and self._serial.isOpen()

    def open(self, port_name: str) -> None:
        self.close()
        serial = QSerialPort(self)
        serial.setPortName(port_name)
        serial.setBaudRate(BAUD_RATE)
        serial.setDataBits(QSerialPort.DataBits.Data8)
        serial.setParity(QSerialPort.Parity.NoParity)
        serial.setStopBits(QSerialPort.StopBits.OneStop)
        serial.setFlowControl(QSerialPort.FlowControl.NoFlowControl)
        if not serial.open(QIODevice.OpenModeFlag.ReadWrite):
            error = serial.errorString()
            serial.deleteLater()
            raise RuntimeError(f"RF200 串口打开失败：{error}")
        serial.readyRead.connect(self._on_ready_read)
        serial.errorOccurred.connect(self._on_serial_error)
        self._serial = serial
        self._rx.clear()
        self.connected_changed.emit(True)
        self.log.emit(f"RF200 已连接：{port_name}（57600, 8N1）")
        try:
            self._send_command(CMD_GET_STATUS, b"", "status")
        except RuntimeError as exc:
            self.log.emit(str(exc))

    def close(self) -> None:
        self._timeout.stop()
        self._pending = None
        serial = self._serial
        self._serial = None
        if serial is not None:
            if serial.isOpen():
                serial.close()
            serial.deleteLater()
            self.log.emit("RF200 已断开")
            self.connected_changed.emit(False)

    def read_tool_data(self) -> None:
        self._ensure_open()
        payload = bytes([BANK_UII, UII_START_WORD, UII_WORD_COUNT])
        self._send_command(CMD_SINGLE_READ_DATA, payload, "read")

    def write_tool_data(self, values: dict[str, Any]) -> None:
        data = encode_rf200_tool_data(values)
        if len(data) != RF200_TOOL_DATA_SIZE:
            raise ValueError(f"RF200 写入数据必须为{RF200_TOOL_DATA_SIZE}字节")
        self._ensure_open()
        payload = bytes([BANK_UII, UII_START_WORD, UII_WORD_COUNT]) + _pc_bytes() + data
        self._write_payload = data
        self._send_command(CMD_SINGLE_BLOCK_WRITE_DATA, payload, "write")

    def erase_tool_data(self) -> None:
        zeros = {
            "type": "0",
            "coating": "0",
            "angle": "0",
            "flutes": "0",
            "blade_diameter": "0",
            "hilt_diameter": "0",
            "shoulder_diameter": "0",
            "pitch": "0",
            "blade_length": "0",
            "use_time": "0",
        }
        self.write_tool_data(zeros)

    def _ensure_open(self) -> None:
        if not self.is_open():
            raise RuntimeError("RF200 未连接")

    def _send_command(self, command: int, payload: bytes, operation: str) -> None:
        self._ensure_open()
        if self._pending is not None:
            raise RuntimeError("RF200 正在等待应答")
        frame = build_frame(command, payload)
        written = self._serial.write(frame)
        if written != len(frame) and not self._serial.waitForBytesWritten(200):
            raise RuntimeError("RF200 发送失败")
        self._serial.flush()
        self._pending = operation
        self._timeout.start()
        self.log.emit(f"RF200 指令已发送：命令0x{command:02X}")

    def _on_timeout(self) -> None:
        op = self._pending
        self._pending = None
        self._write_payload = None
        self.log.emit(f"RF200 超时（未在{RESPONSE_TIMEOUT_MS}ms内收到响应）")
        if op == "read":
            self.log.emit("RF200 读取失败：超时")

    def _on_serial_error(self, error) -> None:
        if error == QSerialPort.SerialPortError.NoError:
            return
        serial = self._serial
        detail = serial.errorString() if serial is not None else str(error)
        self.log.emit(f"RF200 串口异常：{detail}")

    def _on_ready_read(self) -> None:
        if self._serial is None:
            return
        self._rx.extend(bytes(self._serial.readAll()))
        self._extract_frames()

    def _extract_frames(self) -> None:
        while True:
            start = self._rx.find(SOF)
            if start < 0:
                self._rx.clear()
                return
            if start > 0:
                del self._rx[:start]
            end = self._rx.find(bytes([EOF]), 1)
            if end < 0:
                if len(self._rx) > 512:
                    del self._rx[0]
                return
            raw = bytes(self._rx[: end + 1])
            del self._rx[: end + 1]
            try:
                command, payload = parse_frame(raw)
            except ValueError as exc:
                self.log.emit(str(exc))
                continue
            self._handle_frame(command, payload)

    def _handle_frame(self, command: int, payload: bytes) -> None:
        op = self._pending
        self._timeout.stop()
        self._pending = None
        if not payload:
            self.log.emit(f"RF200 响应解析失败：命令0x{command:02X} 空载荷")
            return
        status = payload[0]
        data = payload[1:]
        if status != 0:
            self.log.emit(f"RF200 失败：STATUS=0x{status:02X}")
            self._write_payload = None
            return
        if op == "status" or command == CMD_GET_STATUS:
            self.log.emit("RF200 连接检测成功")
            return
        if op == "write" or command == CMD_SINGLE_BLOCK_WRITE_DATA:
            self.log.emit("RF200 写入刀具信息成功")
            self._write_payload = None
            return
        if op == "read" or command == CMD_SINGLE_READ_DATA:
            self._on_read_payload(data)
            return
        self.log.emit(f"RF200 响应解析失败：未预期命令0x{command:02X}")

    def _on_read_payload(self, data: bytes) -> None:
        if len(data) < 2 + RF200_TOOL_DATA_SIZE:
            self.log.emit(
                f"RF200 读取失败：需要{2 + RF200_TOOL_DATA_SIZE}字节，收到{len(data)}字节"
            )
            return
        pc = data[:2]
        tool = data[2 : 2 + RF200_TOOL_DATA_SIZE]
        pc_value = int.from_bytes(pc, "big")
        if pc_value != UII_PC:
            self.log.emit(
                f"RF200 提示：标签PC不是40 00，实际为{_format_pc(pc)}"
            )
        try:
            values = decode_rf200_tool_data(tool)
        except ValueError as exc:
            self.log.emit(str(exc))
            return
        values["pc"] = _format_pc(pc)
        self.log.emit(f"RF200 读取刀具信息成功（PC {_format_pc(pc)}）")
        self.tool_data_read.emit(values)
