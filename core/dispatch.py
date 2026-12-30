"""生产测试串口文本回调分发（PROBE / toolData）。"""

from __future__ import annotations

import re
from typing import Any, Callable

from core.tool_data_format import parse_tool_data_matrix

_TOOL_DATA_BUF_MAX = 131072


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


class ProductionTestDispatch:
    """将串口/gRPC 文本分发给各测试控制器。"""

    def __init__(self):
        """初始化探针/RFID 回调列表与刀数据缓冲。"""
        self._probe_xyz_handlers: list[Callable[[float, float, float], None]] = []
        self._rfid_handlers: list[Callable[[bool, Any], None]] = []
        self._tool_data_buf = bytearray()

    def register_probe_xyz(self, handler: Callable[[float, float, float], None]) -> None:
        """注册关心探针 XYZ 的回调。"""
        self._probe_xyz_handlers.append(handler)

    def register_rfid(self, handler: Callable[[bool, Any], None]) -> None:
        """注册 RFID/刀数据解析回调。"""
        self._rfid_handlers.append(handler)

    def clear(self) -> None:
        """清空全部回调并丢弃刀数据缓冲。"""
        self._probe_xyz_handlers.clear()
        self._rfid_handlers.clear()
        self.clear_tool_data_buffer()

    def clear_tool_data_buffer(self) -> None:
        """清空未拼完的刀数据字节缓冲。"""
        self._tool_data_buf.clear()

    def _emit_tool_data(self, tool_data: Any, *, ok: bool = True) -> None:
        """把刀数据发给 RFID 回调。"""
        for handler in self._rfid_handlers:
            handler(ok, tool_data)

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
        xyz = parse_probe_xyz(text)
        if xyz is not None:
            for handler in self._probe_xyz_handlers:
                handler(*xyz)

    def handle_rx(self, rx: bytes) -> None:
        """处理原始回包：拼刀数据并按行分发探针。"""
        if not rx:
            return
        if self._rfid_handlers:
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
