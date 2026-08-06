"""
GUI 异常诊断：未捕获异常写入本地 SQLite。

数据库默认路径：当前工作目录下的 gui_diagnostics.db（与 ota_test.db 分开，避免耦合）。

看门狗监控（UI 卡死检测）已迁移至 core/ui_watchdog.py → UIWatchdog。
"""
from __future__ import annotations

import io
import sqlite3
import sys
import threading
import traceback
from datetime import datetime
from typing import Any, Callable

DEFAULT_DB_NAME = "gui_diagnostics.db"

_db_path: str | None = None
_prev_excepthook: Callable[..., Any] | None = None
_prev_threading_excepthook: Callable[..., Any] | None = None


def _resolve_db_file(explicit: str | None = None) -> str:
    """????? GUI ??????????"""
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
    """??????????????????"""
    buf = io.StringIO()
    traceback.print_exception(exc_type, exc, tb, file=buf)
    return f"{getattr(exc_type, '__name__', str(exc_type))}: {exc}", buf.getvalue()


def install_native_crash_log(log_dir: str | None = None) -> str | None:
    """把 C 层致命信号（段错误等）栈写入文件。

    Qt/C++ 侧崩溃不经过 ``sys.excepthook``，只靠 SQLite 记录会完全丢失现场
    （表现为「进程直接消失、终端无输出、库里无记录」）。faulthandler 需要一个
    常驻的真实文件句柄，故单独落盘而不复用 SQLite。
    """
    import os

    try:
        import faulthandler

        target_dir = log_dir or os.path.join(os.getcwd(), "log")
        os.makedirs(target_dir, exist_ok=True)
        path = os.path.join(target_dir, "native_crash.log")
        # 常驻句柄：不能用 with，否则 faulthandler 在崩溃时写入已关闭的 fd
        fh = open(path, "a", encoding="utf-8", errors="replace")
        fh.write(
            f"\n===== 进程启动 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            f" pid={os.getpid()} =====\n"
        )
        fh.flush()
        faulthandler.enable(file=fh, all_threads=True)
        global _native_crash_file
        # 重复安装时释放上一个句柄，避免占用文件（Windows 下会阻止删除/轮转）
        _close_native_crash_file()
        _native_crash_file = fh
        return path
    except Exception:
        return None


def _close_native_crash_file() -> None:
    """释放 C 层崩溃日志句柄（仅重复安装/测试清理用）。"""
    global _native_crash_file
    fh, _native_crash_file = _native_crash_file, None
    if fh is None:
        return
    try:
        import faulthandler

        faulthandler.disable()
    except Exception:
        pass
    try:
        fh.close()
    except Exception:
        pass


def record_process_exit(exit_code: int) -> None:
    """记录进程退出码，便于区分「正常关窗」与「异常退出」。"""
    if exit_code == 0:
        return
    record_gui_incident(
        "process_exit_nonzero",
        f"app.exec() 返回 {exit_code}（非 0 退出，可能为异常退出或被中断）",
        "若同时存在 unhandled_exception / ui_stall_suspected 记录，请优先看那条；"
        "若 log/native_crash.log 有新内容，则为 C 层崩溃。",
    )


_native_crash_file = None


def install_exception_logging(db_path: str | None = None) -> None:
    """安装 sys.excepthook 与 threading.excepthook，记录未捕获异常。"""
    _resolve_db_file(db_path)
    install_native_crash_log()

    global _prev_excepthook, _prev_threading_excepthook
    _prev_excepthook = sys.excepthook

    def _hook(exc_type, exc, tb):
        """?????????????? excepthook?"""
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
            """?????????????? threading hook?"""
            try:
                summary, detail = _format_unhandled(
                    args.exc_type, args.exc_value, args.exc_traceback
                )
                record_gui_incident("thread_exception", summary, detail)
            finally:
                if _prev_threading_excepthook is not None:
                    _prev_threading_excepthook(args)

        threading.excepthook = _th_hook
