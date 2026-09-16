"""
主线程心跳看门狗：检测 Qt UI 线程卡死，记录并打印全线程栈快照。

用法::

    from core.ui_watchdog import UIWatchdog
    # 须在 Qt 事件循环已运行后创建（如 window.show() 之后 schedule_ui(0, ...)）
    watchdog = UIWatchdog(widget=self, stall_seconds=18.0)

看门狗在后台线程以 1s 间隔轮询心跳。主线程通过绑定到 widget 的 QTimer 每 400ms 发送心跳。
超过 stall_seconds 未收到心跳则判定疑似卡死（启动 grace 与最少脉冲数达标后才开始检测）。
"""
from __future__ import annotations

import io
import sys
import threading
import time
import traceback
from datetime import datetime

from core.gui_diagnostic_log import record_gui_incident


def classify_heartbeat_gap(idle: float, stall_seconds: float) -> str:
    """判断心跳间隙：``ok`` / ``stall`` / ``resume_from_pause``。

    锁屏、休眠或系统暂停 Qt 定时器后，间隙往往远大于 stall（数分钟到数小时）。
    这类恢复不当成卡死，否则终端会刷「GUI 疑似卡死」且主线程栈只有 ``app.exec()``。
    """
    if idle <= stall_seconds:
        return "ok"
    pause_floor = max(60.0, float(stall_seconds) * 3.0)
    if idle >= pause_floor:
        return "resume_from_pause"
    return "stall"


def _dump_thread_stacks() -> str:
    """合并 faulthandler 与 sys._current_frames，并附带主线程/派发队列摘要。"""
    parts: list[str] = []

    try:
        import faulthandler

        buf = io.StringIO()
        faulthandler.dump_traceback(file=buf, all_threads=True)
        fh = buf.getvalue().strip()
        if fh:
            parts.append("--- faulthandler ---\n")
            parts.append(fh)
            parts.append("\n")
    except Exception as exc:
        parts.append(f"--- faulthandler unavailable: {exc} ---\n")

    parts.append("--- sys._current_frames ---\n")
    try:
        main_ident = threading.main_thread().ident
        for tid, frame in sys._current_frames().items():
            mark = " (MAIN)" if tid == main_ident else ""
            parts.append(f"\n===== thread id={tid}{mark} =====\n")
            parts.extend(traceback.format_stack(frame))
    except Exception as exc:
        parts.append(f"(current_frames failed: {exc})\n")

    return "".join(parts)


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
    startup_grace_seconds : float
        首次心跳前及启动后一段时间内不告警，避免误报。
    min_pulses_before_stall_check : int
        至少收到这么多次心跳后才开始检测卡死，避免启动/layout 阶段误报。
    """

    def __init__(
        self,
        widget,
        *,
        pulse_ms: int = 400,
        stall_seconds: float = 18.0,
        startup_grace_seconds: float = 45.0,
        min_pulses_before_stall_check: int = 20,
    ) -> None:
        """?? UI ?????????????"""
        self._widget = widget
        self._pulse_ms = pulse_ms
        self._stall_seconds = stall_seconds
        self._startup_grace_until = time.monotonic() + startup_grace_seconds
        self._min_pulses_before_stall_check = max(1, min_pulses_before_stall_check)
        self._last = time.monotonic()
        self._latched = False
        self._pulse_seen = False
        self._pulse_count = 0
        self._stop = threading.Event()
        self._pulse_timer = None
        self._dispatcher = None
        self._suspend_until = 0.0

        self._bind_destroy()
        self._start_watch_thread()
        self._schedule_pulse_start()

    # ---- public API -------------------------------------------------------

    def stop(self) -> None:
        """停止看门狗（通常由销毁事件自动触发）。"""
        self._stop.set()
        timer = self._pulse_timer
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
            self._pulse_timer = None
        disp = self._dispatcher
        if disp is not None:
            try:
                disp.awake.disconnect(self._on_pulse)
            except Exception:
                pass
            self._dispatcher = None

    def notify_activity(self) -> None:
        """主线程在耗时但合法的 UI 刷新中主动上报心跳，避免误报卡死。"""
        self._last = time.monotonic()
        self._pulse_seen = True
        self._latched = False

    def suspend_for(self, seconds: float) -> None:
        """在一段时间内暂停卡死告警（合法的长耗时 UI 操作，如大 GCODE 写入）。"""
        if seconds <= 0:
            return
        self._suspend_until = max(self._suspend_until, time.monotonic() + seconds)
        self.notify_activity()

    # ---- 心跳 -------------------------------------------------------------

    def _schedule_pulse_start(self) -> None:
        """等事件循环就绪后再启动周期性 QTimer（避免 __init__/show 阶段误报）。"""
        try:
            from PySide6.QtCore import QTimer

            QTimer.singleShot(0, self._start_pulse_timer)
        except Exception:
            try:
                self._widget.after(0, self._start_pulse_timer)
            except Exception:
                self._start_pulse_timer()

    def _start_pulse_timer(self) -> None:
        """????????????????????"""
        if self._stop.is_set():
            return
        try:
            from PySide6.QtCore import QAbstractEventDispatcher, QTimer, Qt

            timer = QTimer(self._widget)
            timer.setInterval(self._pulse_ms)
            timer.setTimerType(Qt.TimerType.PreciseTimer)
            timer.timeout.connect(self._on_pulse)
            timer.start()
            self._pulse_timer = timer
            self._on_pulse()
            disp = QAbstractEventDispatcher.instance()
            if disp is not None:
                disp.awake.connect(self._on_pulse)
                self._dispatcher = disp
        except Exception:
            try:
                self._widget.after(self._pulse_ms, self._pulse_fallback)
            except Exception:
                pass

    def _on_pulse(self) -> None:
        """???? UI ????????????"""
        self._last = time.monotonic()
        self._pulse_seen = True
        self._latched = False
        self._pulse_count += 1

    def _pulse_fallback(self) -> None:
        """???? after ???????????"""
        if self._stop.is_set():
            return
        self._on_pulse()
        try:
            self._widget.after(self._pulse_ms, self._pulse_fallback)
        except Exception:
            pass

    # ---- 销毁绑定 ---------------------------------------------------------

    def _bind_destroy(self) -> None:
        """?????????????????"""
        try:
            self._widget.bind("<Destroy>", self._on_destroy, add="+")
        except Exception:
            try:
                self._widget.destroyed.connect(self.stop)
            except Exception:
                pass

    def _on_destroy(self, event=None) -> None:
        """???????????????"""
        if event is not None and getattr(event, "widget", None) not in (
            self._widget,
            getattr(self._widget, "root", self._widget),
        ):
            return
        self.stop()

    # ---- 监控线程 ---------------------------------------------------------

    def _start_watch_thread(self) -> None:
        """???????? UI ?????"""
        threading.Thread(
            target=self._watch_loop,
            name="gui-ui-watchdog",
            daemon=True,
        ).start()

    def _watch_loop(self) -> None:
        """???? UI ???????????"""
        while not self._stop.wait(1.0):
            if not self._pulse_seen:
                continue
            if time.monotonic() < self._startup_grace_until:
                continue
            if time.monotonic() < self._suspend_until:
                continue
            if self._pulse_count < self._min_pulses_before_stall_check:
                continue
            idle = time.monotonic() - self._last
            gap = classify_heartbeat_gap(idle, self._stall_seconds)
            if gap == "ok" or self._latched:
                continue
            if gap == "resume_from_pause":
                # 休眠/锁屏后定时器被系统挂起，恢复时只重置心跳
                self._last = time.monotonic()
                self._latched = False
                continue
            self._latched = True
            try:
                stacks = _dump_thread_stacks()
                extra = ""
                try:
                    w = self._widget
                    q = getattr(w, "_ui_dispatch_queue", None)
                    lock = getattr(w, "_ui_dispatch_lock", None)
                    if q is not None and lock is not None:
                        with lock:
                            extra = f"；UI派发队列积压={len(q)}"
                    sq = getattr(w, "_serial_cmd_queue", None)
                    fq = getattr(w, "_serial_cmd_queue_fast", None)
                    if sq is not None or fq is not None:
                        extra += (
                            f"；串口队列慢={sq.qsize() if sq else '-'} "
                            f"快={fq.qsize() if fq else '-'}"
                        )
                    running = getattr(w, "_ui_dispatch_running", "") or ""
                    if running:
                        extra += f"；当前UI回调={running}"
                except Exception:
                    pass
                summary = (
                    f"主线程逾 {self._stall_seconds:.1f}s 未执行 UI 心跳"
                    "（可能卡死在耗时 UI 回调、同步 IO 或死锁）"
                    f"{extra}"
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
