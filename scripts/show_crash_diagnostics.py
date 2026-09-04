# -*- coding: utf-8 -*-
"""查看 GUI 崩溃/卡死诊断记录：闪退后第一时间跑这个。

用法::

    py -3 scripts/show_crash_diagnostics.py          # 最近 5 条 + native 崩溃尾部
    py -3 scripts/show_crash_diagnostics.py -n 20    # 更多条
    py -3 scripts/show_crash_diagnostics.py --full    # 打印完整栈

数据来源：
- ``gui_diagnostics.db`` → 未捕获异常 / 线程异常 / UI 卡死 / 非 0 退出码
- ``log/native_crash.log`` → Qt/C++ 层致命信号（段错误等，不经过 Python）
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "gui_diagnostics.db"
NATIVE_LOG = ROOT / "log" / "native_crash.log"

_KIND_CN = {
    "unhandled_exception": "未捕获异常（主线程）",
    "thread_exception": "未捕获异常（后台线程）",
    "ui_stall_suspected": "UI 疑似卡死",
    "process_exit_nonzero": "非 0 退出码",
}


def show_db(limit: int, full: bool) -> None:
    """打印 gui_diagnostics.db 中最近的诊断记录。"""
    if not DB.exists():
        print(f"（无 {DB.name}，说明从未记录过异常）")
        return
    conn = sqlite3.connect(str(DB))
    try:
        rows = conn.execute(
            "SELECT id, created_at, kind, summary, detail FROM gui_incidents"
            " ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    except sqlite3.DatabaseError as e:
        print(f"读取失败: {e}")
        return
    finally:
        conn.close()

    if not rows:
        print("gui_incidents 表为空。")
        return

    print(f"最近 {len(rows)} 条诊断记录（新→旧）:\n")
    for rid, ts, kind, summary, detail in rows:
        label = _KIND_CN.get(kind, kind)
        print("=" * 72)
        print(f"#{rid}  {ts}  [{label}]")
        print(f"  {summary}")
        text = (detail or "").strip()
        if text:
            print("-" * 72)
            print(text if full else text[:1200])
            if not full and len(text) > 1200:
                print(f"…（还有 {len(text) - 1200} 字符，加 --full 看全部）")
    print("=" * 72)


def show_native(full: bool) -> None:
    """打印 C 层 native_crash.log 尾部。"""
    print("\n【C 层崩溃日志】", NATIVE_LOG)
    if not NATIVE_LOG.exists():
        print("（不存在：说明没发生过 C 层崩溃，或本版本尚未启动过）")
        return
    text = NATIVE_LOG.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        print("（空）")
        return
    lines = text.splitlines()
    tail = lines if full else lines[-40:]
    if not full and len(lines) > 40:
        print(f"…（共 {len(lines)} 行，仅显示末 40 行；加 --full 看全部）")
    for ln in tail:
        print(ln)
    # 「进程启动」后紧跟 fatal 字样才说明真崩过
    if "fatal" in text.lower() or "Traceback" in text:
        print("\n>>> 检出 C 层致命错误，以上栈即崩溃现场。")
    else:
        print("\n>>> 仅有启动标记，未见崩溃栈。")


def main() -> int:
    """查看并打印崩溃诊断记录。"""
    ap = argparse.ArgumentParser(description="查看 GUI 崩溃诊断")
    ap.add_argument("-n", "--limit", type=int, default=5, help="显示条数")
    ap.add_argument("--full", action="store_true", help="打印完整内容")
    args = ap.parse_args()
    show_db(max(1, args.limit), args.full)
    show_native(args.full)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
