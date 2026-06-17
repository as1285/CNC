"""
GUI 异常与卡顿诊断：未捕获异常写入本地 SQLite；主线程 Qt 心跳超时则记录疑似卡死及全线程栈快照。

数据库默认路径：当前工作目录下的 gui_diagnostics.db（与 ota_test.db 分开，避免耦合）。
"""
from __future__ import annotations

import io
import sqlite3
import sys
import threading
import time
import traceback
from datetime import datetime
from typing import Any, Callable

DEFAULT_DB_NAME = "gui_diagnostics.db"

_db_path: str | None = None
_prev_excepthook: Callable[..., Any] | None = None
_prev_threading_excepthook: Callable[..., Any] | None = None


def _resolve_db_file(explicit: str | None = None) -> str:
    global _db_path
    import os

    if explicit is not None:
        _db_path = explicit
    if _db_path is None:
        _db_path = os.path.join(os.getcwd(), DEFAULT_DB_NAME)
    return _db_path


def record_gui_incident(kind: str, summary: str, detail: str = "") -> None:
    """写入 gui_incidents 表；失败时静默，避免与异常处理互相递归。"""
    try:
        path = _resolve_db_file()
        conn = sqlite3.connect(path, timeout=10)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS gui_incidents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    summary TEXT,
                    detail TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO gui_incidents (created_at, kind, summary, detail) VALUES (?,?,?,?)",
                (
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    kind,
                    (summary or "")[:4000],
                    (detail or "")[:800_000],
                ),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def _format_unhandled(exc_type, exc, tb) -> tuple[str, str]:
    buf = io.StringIO()
    traceback.print_exception(exc_type, exc, tb, file=buf)
    return f"{getattr(exc_type, '__name__', str(exc_type))}: {exc}", buf.getvalue()


def install_exception_logging(db_path: str | None = None) -> None:
    """安装 sys.excepthook 与 threading.excepthook，记录未捕获异常。"""
    _resolve_db_file(db_path)

    global _prev_excepthook, _prev_threading_excepthook
    _prev_excepthook = sys.excepthook

    def _hook(exc_type, exc, tb):
        try:
            summary, detail = _format_unhandled(exc_type, exc, tb)
            record_gui_incident("unhandled_exception", summary, detail)
        finally:
            if _prev_excepthook is not None:
                _prev_excepthook(exc_type, exc, tb)

    sys.excepthook = _hook

    if hasattr(threading, "excepthook"):
        _prev_threading_excepthook = threading.excepthook

        def _th_hook(args: threading.ExceptHookArgs):
            try:
                summary, detail = _format_unhandled(
                    args.exc_type, args.exc_value, args.exc_traceback
                )
                record_gui_incident("thread_exception", summary, detail)
            finally:
                if _prev_threading_excepthook is not None:
                    _prev_threading_excepthook(args)

        threading.excepthook = _th_hook


def _dump_thread_stacks() -> str:
    chunks: list[str] = []
    for tid, frame in sys._current_frames().items():
        chunks.append(f"\n===== thread id={tid} =====\n")
        chunks.extend(traceback.format_stack(frame))
    return "".join(chunks)


def attach_ui_watchdog(
    widget,
    db_path: str | None = None,
    *,
    pulse_ms: int = 400,
    stall_seconds: float = 18.0,
) -> None:
    """
    主线程通过 Qt ``QTimer`` 周期性 ping；若超过 stall_seconds 未 ping，认为事件循环可能被阻塞，
    写入一条 ui_stall_suspected 记录（含各线程栈）。同一次卡顿只记一条，直到主线程恢复 ping。

    ``widget`` 可为 ``QWidget`` / ``QMainWindow``；仍兼容旧版 Tk ``root``（若传入且含 ``after``）。
    """
    _resolve_db_file(db_path)

    state = {"last": time.monotonic(), "latched": False}
    stop = threading.Event()

    def pulse():
        state["last"] = time.monotonic()
        state["latched"] = False
        try:
            from PySide6.QtCore import QTimer

            QTimer.singleShot(pulse_ms, pulse)
        except Exception:
            # 兼容 Tk root.after
            try:
                widget.after(pulse_ms, pulse)
            except Exception:
                pass

    # 启动心跳
    try:
        from PySide6.QtCore import QTimer

        QTimer.singleShot(pulse_ms, pulse)
    except Exception:
        try:
            widget.after(pulse_ms, pulse)
        except Exception:
            pass

    def on_destroy(event=None):
        if event is not None and getattr(event, "widget", None) not in (widget, getattr(widget, "root", widget)):
            return
        stop.set()

    try:
        widget.bind("<Destroy>", on_destroy, add="+")
    except Exception:
        try:
            widget.destroyed.connect(lambda: stop.set())  # type: ignore[attr-defined]
        except Exception:
            pass

    def worker():
        while not stop.wait(1.0):
            idle = time.monotonic() - state["last"]
            if idle <= stall_seconds or state["latched"]:
                continue
            state["latched"] = True
            try:
                stacks = _dump_thread_stacks()
                summary = (
                    f"主线程逾 {stall_seconds:.1f}s 未执行 UI 心跳（可能卡死在耗时 UI 回调、同步 IO 或死锁）"
                )
                record_gui_incident("ui_stall_suspected", summary, stacks)
                # 同时打印到 stderr，便于实时查看
                import sys
                print(f"\n{'='*60}", file=sys.stderr)
                print(f"[{datetime.now().strftime('%H:%M:%S')}] GUI 疑似卡死: {summary}", file=sys.stderr)
                print(f"{'='*60}", file=sys.stderr)
                print(stacks, file=sys.stderr)
                print(f"{'='*60}\n", file=sys.stderr)
                sys.stderr.flush()
            except Exception:
                pass

    threading.Thread(target=worker, name="gui-ui-watchdog", daemon=True).start()
