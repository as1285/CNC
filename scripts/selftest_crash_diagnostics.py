# -*- coding: utf-8 -*-
"""离线自测：崩溃诊断链路（C 层崩溃落盘 + 非 0 退出码入库 + 查看脚本）。

背景：曾出现「GUI 闪退、终端零输出、gui_diagnostics.db 无任何记录」——
Qt/C++ 层崩溃不经过 sys.excepthook，正常退出码也没人记，导致现场全丢。
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 失败信息里可能含子进程原始字节，GBK 控制台直接 print 会二次抛 UnicodeEncodeError
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

_FAILS: list[str] = []


def _say(msg: str) -> None:
    """打印且不因控制台编码失败（诊断脚本自己不能再崩）。"""
    try:
        print(msg)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        print(msg.encode(enc, errors="replace").decode(enc, errors="replace"))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    _say(f"[PASS] {msg}")


def _check(cond: bool, msg: str) -> None:
    """条件不成立则记录失败并打印 [FAIL]。"""
    if not cond:
        _FAILS.append(msg)
        _say(f"[FAIL] {msg}")


def test_native_crash_log_enables_faulthandler() -> None:
    """断言 native 崩溃日志落盘并启用 faulthandler。"""
    import faulthandler

    from core.gui_diagnostic_log import (
        _close_native_crash_file,
        install_native_crash_log,
    )

    with tempfile.TemporaryDirectory() as td:
        try:
            path = install_native_crash_log(log_dir=td)
            _check(bool(path), "install_native_crash_log 应返回日志路径")
            _check(Path(path).exists(), f"日志文件应已创建: {path}")
            _check(faulthandler.is_enabled(), "faulthandler 应已启用")
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            _check("进程启动" in text, "应写入进程启动标记（便于对齐时间线）")
            # 重复安装不得泄漏句柄（Windows 下会占用文件、阻止清理）
            install_native_crash_log(log_dir=td)
        finally:
            _close_native_crash_file()
    _ok("install_native_crash_log 落盘、启用 faulthandler、重复安装不泄漏句柄")


def test_native_crash_actually_captured() -> None:
    """真触发一次段错误，确认栈被写进文件（子进程隔离）。"""
    with tempfile.TemporaryDirectory() as td:
        log_dir = Path(td) / "log"
        code = (
            "import sys; sys.path.insert(0, r'%s');"
            "from core.gui_diagnostic_log import install_native_crash_log;"
            "install_native_crash_log(log_dir=r'%s');"
            "import ctypes; ctypes.string_at(0)"
        ) % (str(ROOT), str(log_dir))
        proc = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, timeout=90
        )
        _check(proc.returncode != 0, "段错误进程应以非 0 退出")
        log = log_dir / "native_crash.log"
        _check(log.exists(), "崩溃后应存在 native_crash.log")
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        low = text.lower()
        _check(
            "fatal" in low or "access violation" in low or "segmentation" in low,
            f"应记录致命异常字样，实际: {text[:200]!r}",
        )
        _check("ctypes" in text or "string_at" in text, "应含崩溃点调用栈")
    _ok("C 层崩溃栈确实被捕获落盘")


def test_record_process_exit() -> None:
    """断言仅非 0 退出码入库。"""
    from core.gui_diagnostic_log import _resolve_db_file, record_process_exit

    with tempfile.TemporaryDirectory() as td:
        db = os.path.join(td, "diag.db")
        _resolve_db_file(db)
        record_process_exit(0)
        record_process_exit(1)
        conn = sqlite3.connect(db)
        try:
            rows = conn.execute(
                "SELECT kind, summary FROM gui_incidents ORDER BY id"
            ).fetchall()
        finally:
            conn.close()
    _check(len(rows) == 1, f"退出码 0 不应入库，仅 1 应入库，实际 {rows}")
    if rows:
        _check(rows[0][0] == "process_exit_nonzero", f"kind 应为退出码类型: {rows[0]}")
        _check("1" in rows[0][1], f"摘要应含退出码: {rows[0][1]}")
    _ok("非 0 退出码入库、正常退出不噪音")


def test_main_wires_exit_recording() -> None:
    """断言 main.py / 诊断模块已接退出码与 C 层落盘。"""
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    _check("record_process_exit" in src, "main.py 应记录退出码")
    _check("code = app.exec()" in src, "应先取 exec() 返回值再记录")
    diag = (ROOT / "core" / "gui_diagnostic_log.py").read_text(encoding="utf-8")
    _check("install_native_crash_log" in diag, "应提供 C 层崩溃落盘")
    _check(
        "install_native_crash_log()" in diag,
        "install_exception_logging 应自动启用 C 层崩溃落盘",
    )
    # 常驻句柄不能被 with 关闭，否则崩溃时写入已关闭 fd
    _check("_native_crash_file" in diag, "应持有常驻文件句柄")
    _ok("main.py / 诊断模块接线正确")


def test_viewer_script_runs() -> None:
    """断言 show_crash_diagnostics.py 可直接运行。"""
    script = ROOT / "scripts" / "show_crash_diagnostics.py"
    _check(script.exists(), "查看脚本应存在")
    env = dict(os.environ)
    # 固定子进程输出编码，避免受控制台代码页（GBK）影响导致误判
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, str(script), "-n", "2"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        env=env,
    )
    _check(proc.returncode == 0, f"查看脚本应正常退出，实际 {proc.returncode}")
    out = proc.stdout or ""
    _check("崩溃日志" in out, f"应输出 native 段，实际: {out[:200]!r}")
    _ok("show_crash_diagnostics.py 可直接运行")


def main() -> int:
    """运行本文件离线自测。"""
    for fn in (
        test_native_crash_log_enables_faulthandler,
        test_native_crash_actually_captured,
        test_record_process_exit,
        test_main_wires_exit_recording,
        test_viewer_script_runs,
    ):
        try:
            fn()
        except Exception as e:
            _FAILS.append(f"{fn.__name__}: {e!r}")
            _say(f"[FAIL] {fn.__name__}: {e!r}")
    if _FAILS:
        _say(f"\n{len(_FAILS)} 项失败:")
        for f in _FAILS:
            _say(f"  - {f}")
        return 1
    _say("\nAll crash diagnostics selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
