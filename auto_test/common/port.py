from __future__ import annotations

from typing import Callable


class SerialCommandClient:
    """向主控发送 G 代码 / 实时指令。"""

    def __init__(self, send_command_async: Callable[..., bool]):
        self._send_command_async = send_command_async
        self.ui_context = None

    def send_text(self, text: str) -> None:
        cmd = str(text or "").strip()
        if cmd == "0x85":
            cmd = chr(0x85)
        kwargs = {
            "log_level": "INFO",
            "quick_debug_ui": True,
            "clear_result": False,
        }
        if self.ui_context is not None:
            kwargs["ui_context"] = self.ui_context
        self._send_command_async(cmd, **kwargs)
