"""
主线程心跳看门狗：检测 Qt UI 线程卡死，记录并打印全线程栈快照。

用法::

    from core.ui_watchdog import UIWatchdog
    watchdog = UIWatchdog(widget=self, stall_seconds=8.0)

看门狗在后台线程以 1s 间隔轮询心跳。主线程通过 QTimer 每 400ms 发送心跳。
超过 stall_seconds 未收到心跳则判定疑似卡死，写入 ``gui_diagnostics.db``
并打印全线程调用栈到 stderr。
"""
from __future__ import annotations

import sys
import threading
import time
import traceback
from datetime import datetime

from core.gui_diagnostic_log import record_gui_incident


def _dump_thread_stacks() -> str:
    chunks: list[str] = []
    for tid, frame in sys._current_frames().items():
        chunks.append(f"\n===== thread id={tid} =====\n")
        chunks.extend(traceback.format_stack(frame))
    return "".join(chunks)


class UIWatchdog:
    """主线程心跳看门狗。

    Parameters
    ----------
    widget : QWidget | QMainWindow
        用于绑定销毁事件和启动 QTimer 的 Qt 控件。
    pulse_ms : int
        心跳间隔（毫秒），默认 400ms。
    stall_seconds : float
        超过此秒数未收到心跳则判定卡死，默认 18.0s。
    """

    def __init__(
        self,
        widget,
        *,
        pulse_ms: int = 400,
        stall_seconds: float = 18.0,
    ) -> None:
        self._widget = widget
        self._pulse_ms = pulse_ms
        self._stall_seconds = stall_seconds
        self._last = time.monotonic()
        self._latched = False
        self._stop = threading.Event()

        self._start_pulse()
        self._bind_destroy()
        self._start_watch_thread()

    # ---- public API -------------------------------------------------------

    def stop(self) -> None:
        """停止看门狗（通常由销毁事件自动触发）。"""
        self._stop.set()

    # ---- 心跳 -------------------------------------------------------------

    def _pulse(self) -> None:
        self._last = time.monotonic()
        self._latched = False
        try:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(self._pulse_ms, self._pulse)
        except Exception:
            try:
                self._widget.after(self._pulse_ms, self._pulse)
            except Exception:
                pass

    def _start_pulse(self) -> None:
        try:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(self._pulse_ms, self._pulse)
        except Exception:
            try:
                self._widget.after(self._pulse_ms, self._pulse)
            except Exception:
                pass

    # ---- 销毁绑定 ---------------------------------------------------------

    def _bind_destroy(self) -> None:
        try:
            self._widget.bind("<Destroy>", self._on_destroy, add="+")
        except Exception:
            try:
                self._widget.destroyed.connect(self.stop)
            except Exception:
                pass

    def _on_destroy(self, event=None) -> None:
        if event is not None and getattr(event, "widget", None) not in (
            self._widget,
            getattr(self._widget, "root", self._widget),
        ):
            return
        self.stop()

    # ---- 监控线程 ---------------------------------------------------------

    def _start_watch_thread(self) -> None:
        threading.Thread(
            target=self._watch_loop,
            name="gui-ui-watchdog",
            daemon=True,
        ).start()

    def _watch_loop(self) -> None:
        while not self._stop.wait(1.0):
            idle = time.monotonic() - self._last
            if idle <= self._stall_seconds or self._latched:
                continue
            self._latched = True
            try:
                stacks = _dump_thread_stacks()
                summary = (
                    f"主线程逾 {self._stall_seconds:.1f}s 未执行 UI 心跳"
                    "（可能卡死在耗时 UI 回调、同步 IO 或死锁）"
                )
                record_gui_incident("ui_stall_suspected", summary, stacks)
                print(f"\n{'='*60}", file=sys.stderr)
                print(
                    f"[{datetime.now().strftime('%H:%M:%S')}] GUI 疑似卡死: {summary}",
                    file=sys.stderr,
                )
                print(f"{'='*60}", file=sys.stderr)
                print(stacks, file=sys.stderr)
                print(f"{'='*60}\n", file=sys.stderr)
                sys.stderr.flush()
            except Exception:
                pass
