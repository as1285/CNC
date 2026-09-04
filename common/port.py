from __future__ import annotations

from typing import Callable


class SerialCommandClient:
    """向主控发送 G 代码 / 实时指令。"""

    def __init__(
        self,
        send_command_async: Callable[..., bool],
        on_exchange: Callable[[str], None] | None = None,
    ):
        """保存异步发送函数与可选的交换回调。"""
        self._send_command_async = send_command_async
        self._on_exchange = on_exchange
        self.ui_context = None

    def send_text(self, text: str) -> None:
        """规范化文本后经异步通道发出；? 不写产测日志。"""
        cmd = str(text or "").strip()
        if cmd == "0x85":
            cmd = chr(0x85)
        # 状态查询 ? 仅更新机器状态，不写入生产测试日志，也不触发交换回调
        if cmd == "?":
            self._send_command_async(
                cmd,
                log_level="INFO",
                quick_debug_ui=False,
                clear_result=False,
            )
            return
        if self._on_exchange is not None:
            try:
                self._on_exchange(cmd)
            except Exception:
                pass
        # 生产测试页不把原始 WiFi/串口交换刷进底部日志（避免周期性状态报文干扰）
        self._send_command_async(
            cmd,
            log_level="INFO",
            quick_debug_ui=False,
            clear_result=False,
        )
