"""生产测试串口文本回调分发（PROBE / toolData）。"""

from __future__ import annotations

import json
import re
from typing import Any, Callable


def parse_probe_z(text: str) -> float | None:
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
        self._probe_z_handlers: list[Callable[[float], None]] = []
        self._probe_xyz_handlers: list[Callable[[float, float, float], None]] = []
        self._rfid_handlers: list[Callable[[bool, Any], None]] = []
        self._tool_change_handlers: list[Callable[[Any], None]] = []

    def register_probe_z(self, handler: Callable[[float], None]) -> None:
        self._probe_z_handlers.append(handler)

    def register_probe_xyz(self, handler: Callable[[float, float, float], None]) -> None:
        self._probe_xyz_handlers.append(handler)

    def register_rfid(self, handler: Callable[[bool, Any], None]) -> None:
        self._rfid_handlers.append(handler)

    def register_tool_change(self, handler: Callable[[Any], None]) -> None:
        self._tool_change_handlers.append(handler)

    def clear(self) -> None:
        self._probe_z_handlers.clear()
        self._probe_xyz_handlers.clear()
        self._rfid_handlers.clear()
        self._tool_change_handlers.clear()

    def handle_text(self, text: str) -> None:
        if not text:
            return
        if "[PROBE:" in text:
            z = parse_probe_z(text)
            if z is not None:
                for handler in self._probe_z_handlers:
                    handler(z)
            xyz = parse_probe_xyz(text)
            if xyz is not None:
                for handler in self._probe_xyz_handlers:
                    handler(*xyz)
        if "toolData" in text:
            ok, tool_data = parse_tool_data_payload(text)
            for handler in self._rfid_handlers:
                handler(ok, tool_data)
            for handler in self._tool_change_handlers:
                handler(tool_data)

    def handle_rx(self, rx: bytes) -> None:
        if not rx:
            return
        try:
            text = rx.decode("utf-8", errors="ignore")
        except Exception:
            return
        for block in re.split(r"[\r\n]+", text):
            block = block.strip()
            if block:
                self.handle_text(block)


production_test_dispatch = ProductionTestDispatch()
