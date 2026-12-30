"""套件实时日志：逐行写文件（闪退也留得住），并把后台线程的日志批量送到界面。"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QPlainTextEdit

from ui.qt_style import scroll_text_to_end

LOG_PATTERN = "auto_test_suite_*.txt"
KEEP_FILES = 3


class SuiteLog(QObject):
    """线程安全的日志出口。任何线程都可以调 ``write``。"""

    _flush_requested = Signal()

    def __init__(self, view: QPlainTextEdit, *, log_dir: Path | None = None, parent=None):
        """``view`` 是右侧日志框。"""
        super().__init__(parent)
        self._view = view
        self._dir = log_dir or Path("log")
        self._lock = threading.Lock()
        self._file = None
        self.path: Path | None = None
        self._pending: list[str] = []
        self._closed = False
        self._flush_requested.connect(self.flush, Qt.ConnectionType.QueuedConnection)

    def open_file(self) -> Path | None:
        """开始一轮时新建日志文件；建不了就只写界面。"""
        self.close_file()
        now = datetime.now()
        path = self._dir / f"auto_test_suite_{now:%Y%m%d_%H%M%S}.txt"
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            handle = open(path, "w", encoding="utf-8", buffering=1)
            handle.write(f"# 一键自动化实时日志 {now:%Y-%m-%d %H:%M:%S}\n")
        except OSError:
            return None
        with self._lock:
            self._file, self.path = handle, path
        try:
            from utils.log_retention import prune_log_files

            prune_log_files(self._dir, pattern=LOG_PATTERN, keep=KEEP_FILES, protect={path})
        except Exception:
            pass
        return path

    def close_file(self) -> None:
        """关闭当前日志文件。"""
        with self._lock:
            handle, self._file, self.path = self._file, None, None
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass

    def write(self, message: str) -> None:
        """追加一条日志。主线程直接显示，后台线程攒着一起刷。"""
        if self._closed:
            return
        with self._lock:
            if self._file is not None:
                try:
                    self._file.write(f"[{datetime.now():%H:%M:%S}] {message}\n")
                except OSError:
                    self._file = None
            self._pending.append(message)
            first = len(self._pending) == 1
        if threading.current_thread() is threading.main_thread():
            self.flush()
        elif first:
            self._flush_requested.emit()

    def flush(self) -> None:
        """主线程：把攒下的日志写到界面。"""
        with self._lock:
            lines, self._pending = self._pending, []
        if lines and not self._closed:
            self._view.appendPlainText("\n".join(lines))
            scroll_text_to_end(self._view)

    def clear_view(self) -> None:
        """清空界面日志，不影响文件。"""
        self._view.clear()

    def shutdown(self) -> None:
        """页面关闭：刷完最后一批再关。"""
        self.flush()
        self._closed = True
        self.close_file()
