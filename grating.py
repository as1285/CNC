from __future__ import annotations

from PySide6.QtSerialPort import QSerialPort

GRATING_DEVICE_ID = 0


def grating_bytes_hex(data: bytes) -> str:
    return " ".join(f"{x:02X}" for x in data)


def grating_crc_rtu(data: bytes) -> bytes:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return bytes([(crc >> 8) & 0xFF, crc & 0xFF])


class GratingScaleDevice:
    """光栅尺 Modbus RTU 串口设备。"""

    def __init__(self):
        self.ser = None

    def open(self, port: str) -> None:
        self.close()
        self.ser = QSerialPort()
        self.ser.setPortName(port)
        self.ser.setBaudRate(57600)
        self.ser.setDataBits(QSerialPort.DataBits.Data8)
        self.ser.setParity(QSerialPort.Parity.NoParity)
        self.ser.setStopBits(QSerialPort.StopBits.OneStop)
        self.ser.setFlowControl(QSerialPort.FlowControl.NoFlowControl)
        if not self.ser.open(QSerialPort.OpenModeFlag.ReadWrite):
            error = self.ser.errorString()
            self.ser.deleteLater()
            self.ser = None
            raise RuntimeError(f"串口打开失败：{error}")

    def close(self) -> None:
        if self.ser:
            if self.ser.isOpen():
                self.ser.close()
            self.ser.deleteLater()
            self.ser = None

    def _ensure_open(self) -> None:
        if not self.ser or not self.ser.isOpen():
            raise RuntimeError("光栅尺串口未连接")

    def _read_exactly(self, size: int, timeout_ms: int = 500) -> bytes:
        data = bytearray()
        while len(data) < size:
            chunk = bytes(self.ser.read(size - len(data)))
            if chunk:
                data.extend(chunk)
                continue
            if not self.ser.waitForReadyRead(timeout_ms):
                break
        return bytes(data)

    def send(self, payload: bytes):
        self._ensure_open()
        frame = payload + grating_crc_rtu(payload)
        self.ser.clear(QSerialPort.Direction.Input)
        self.ser.write(frame)
        self.ser.flush()
        header = self._read_exactly(4)
        if len(header) < 4:
            raise RuntimeError(f"头长度不足 recv={len(header)}")
        remain = header[3] + 2
        body = self._read_exactly(remain)
        rx = header + body
        return frame, rx

    def read_xyz(self):
        payload = bytes([GRATING_DEVICE_ID, 0x41, 0x64, 0x00])
        tx, rx = self.send(payload)
        if len(rx) < 22:
            raise RuntimeError(f"返回异常 {grating_bytes_hex(rx)}")
        x_raw = int.from_bytes(rx[8:12], byteorder="big", signed=True)
        y_raw = int.from_bytes(rx[12:16], byteorder="big", signed=True)
        z_raw = int.from_bytes(rx[16:20], byteorder="big", signed=True)
        return tx, rx, x_raw / 1000.0, y_raw / 1000.0, z_raw / 1000.0

    def zero_axis(self, axis: str) -> bytes:
        self._ensure_open()
        payload = bytes([GRATING_DEVICE_ID, 0x42, ord(axis), 0x00])
        frame = payload + grating_crc_rtu(payload)
        self.ser.clear(QSerialPort.Direction.Input)
        self.ser.write(frame)
        self.ser.flush()
        return frame

    def is_open(self) -> bool:
        return self.ser is not None and self.ser.isOpen()

    def read_axis(self, axis: str) -> float:
        axis = axis.strip().upper()
        if axis not in ("X", "Y", "Z"):
            raise ValueError(f"无效轴: {axis}")
        _tx, _rx, x, y, z = self.read_xyz()
        return {"X": x, "Y": y, "Z": z}[axis]
