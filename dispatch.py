"""生产测试串口文本回调分发（PROBE / toolData）。"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from core.tool_data_format import parse_tool_data_matrix

_TOOL_DATA_BUF_MAX = 131072


def parse_probe_z(text: str) -> float | None:
    """从 [PROBE:] 块解析 Z 坐标，失败返回 None。"""
    if "[PROBE:" not in text:
        return None
    try:
        raw = text.split("[PROBE:")[1].split("]")[0]
        part1 = raw.split(":")[0]
        values = part1.split(",")
        return float(values[2])
    except (IndexError, ValueError):
        return None


def parse_probe_xyz(text: str) -> tuple[float, float, float] | None:
    """从 [PROBE:] 块解析 XYZ 坐标，失败返回 None。"""
    if "[PROBE:" not in text:
        return None
    try:
        raw = text.split("[PROBE:")[1].split("]")[0]
        part1 = raw.split(":")[0]
        x, y, z, _a = map(float, part1.split(","))
        return x, y, z
    except (IndexError, ValueError):
        return None


def parse_tool_data_payload(text: str) -> tuple[bool, Any]:
    """从 JSON 文本解析 toolData 列表，返回 (完整, 数据)。"""
    tool_data = None
    try:
        cleaned = text.strip().strip("'").replace("'", '"')
        data = json.loads(cleaned)
        tool_data = data.get("toolData")
        if not isinstance(tool_data, list):
            return False, tool_data
        for item in tool_data:
            if item == [None]:
                return False, tool_data
        return True, tool_data
    except Exception:
        return False, tool_data


class ProductionTestDispatch:
    """将串口/gRPC 文本分发给各测试控制器。"""

    def __init__(self):
        """初始化探针/RFID/换刀回调列表与刀数据缓冲。"""
        self._probe_z_handlers: list[Callable[[float], None]] = []
        self._probe_xyz_handlers: list[Callable[[float, float, float], None]] = []
        self._rfid_handlers: list[Callable[[bool, Any], None]] = []
        self._tool_change_handlers: list[Callable[[Any], None]] = []
        self._tool_data_buf = bytearray()

    def register_probe_z(self, handler: Callable[[float], None]) -> None:
        """注册仅关心探针 Z 的回调。"""
        self._probe_z_handlers.append(handler)

    def register_probe_xyz(self, handler: Callable[[float, float, float], None]) -> None:
        """注册关心探针 XYZ 的回调。"""
        self._probe_xyz_handlers.append(handler)

    def register_rfid(self, handler: Callable[[bool, Any], None]) -> None:
        """注册 RFID/刀数据解析回调。"""
        self._rfid_handlers.append(handler)

    def register_tool_change(self, handler: Callable[[Any], None]) -> None:
        """注册换刀相关刀数据回调。"""
        self._tool_change_handlers.append(handler)

    def clear(self) -> None:
        """清空全部回调并丢弃刀数据缓冲。"""
        self._probe_z_handlers.clear()
        self._probe_xyz_handlers.clear()
        self._rfid_handlers.clear()
        self._tool_change_handlers.clear()
        self.clear_tool_data_buffer()

    def clear_tool_data_buffer(self) -> None:
        """清空未拼完的刀数据字节缓冲。"""
        self._tool_data_buf.clear()

    def _emit_tool_data(self, tool_data: Any, *, ok: bool = True) -> None:
        """把刀数据同时发给 RFID 与换刀回调。"""
        for handler in self._rfid_handlers:
            handler(ok, tool_data)
        for handler in self._tool_change_handlers:
            handler(tool_data)

    def _try_emit_tool_data_matrix(self, data: bytes | str) -> bool:
        """尝试按矩阵格式解析并分发刀数据。"""
        matrix = parse_tool_data_matrix(data)
        if matrix is None:
            return False
        self._emit_tool_data(matrix, ok=True)
        return True

    def _ingest_tool_data_bytes(self, rx: bytes) -> None:
        """累积原始字节直至能解析出刀数据矩阵。"""
        if self._try_emit_tool_data_matrix(rx):
            self._tool_data_buf.clear()
            return
        self._tool_data_buf.extend(rx)
        if len(self._tool_data_buf) > _TOOL_DATA_BUF_MAX:
            self._tool_data_buf = self._tool_data_buf[-_TOOL_DATA_BUF_MAX // 2 :]
        if self._try_emit_tool_data_matrix(bytes(self._tool_data_buf)):
            self._tool_data_buf.clear()

    def _handle_probe_block(self, text: str) -> None:
        """解析文本中的 PROBE 块并通知已注册回调。"""
        if "[PROBE:" not in text:
            return
        z = parse_probe_z(text)
        if z is not None:
            for handler in self._probe_z_handlers:
                handler(z)
        xyz = parse_probe_xyz(text)
        if xyz is not None:
            for handler in self._probe_xyz_handlers:
                handler(*xyz)

    def handle_text(self, text: str) -> None:
        """处理一行文本：探针块与 toolData JSON。"""
        if not text:
            return
        self._handle_probe_block(text)
        if "toolData" not in text:
            return
        if self._try_emit_tool_data_matrix(text):
            return
        ok, tool_data = parse_tool_data_payload(text)
        self._emit_tool_data(tool_data, ok=ok)

    def handle_rx(self, rx: bytes) -> None:
        """处理原始回包：拼刀数据并按行分发探针。"""
        if not rx:
            return
        if self._rfid_handlers or self._tool_change_handlers:
            self._ingest_tool_data_bytes(rx)
        try:
            text = rx.decode("utf-8", errors="ignore")
        except Exception:
            return
        for block in re.split(r"[\r\n]+", text):
            block = block.strip()
            if block:
                self._handle_probe_block(block)


production_test_dispatch = ProductionTestDispatch()
