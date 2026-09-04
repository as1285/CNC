# -*- coding: utf-8 -*-
"""一键跑全部离线自测：逐个以子进程执行 scripts/selftest_*.py 并汇总。

用法::

    py -3 scripts/run_all_selftests.py            # 全跑
    py -3 scripts/run_all_selftests.py -k alarm   # 仅跑名字含 alarm 的
    py -3 scripts/run_all_selftests.py --list     # 只列出

各自测脚本互相独立（部分会起 Qt 主窗口并以 os._exit 退出），故用子进程隔离，
按退出码判定通过与否，避免一个脚本的 SystemExit/os._exit 影响其它脚本。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"

# 起 Qt 主窗口/耗时较久的自测：单独放宽超时
_SLOW_TIMEOUT_SEC = 600.0
_DEFAULT_TIMEOUT_SEC = 180.0
_SLOW_SCRIPTS = {
    "selftest_merged_auto_test_pages.py",
}


def discover(pattern: str | None) -> list[Path]:
    """按文件名收集自测脚本；pattern 为子串筛选。"""
    files = sorted(SCRIPTS.glob("selftest_*.py"))
    if pattern:
        low = pattern.lower()
        files = [f for f in files if low in f.name.lower()]
    return files


def run_one(path: Path, *, verbose: bool) -> tuple[str, bool, float, str]:
    """执行单个自测脚本，返回 (名称, 是否通过, 耗时, 摘要)。"""
    timeout = _SLOW_TIMEOUT_SEC if path.name in _SLOW_SCRIPTS else _DEFAULT_TIMEOUT_SEC
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            [sys.executable, str(path)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return path.name, False, time.monotonic() - t0, f"TIMEOUT >{timeout:g}s"
    except Exception as e:
        return path.name, False, time.monotonic() - t0, f"启动失败: {e}"

    elapsed = time.monotonic() - t0
    out = f"{proc.stdout or ''}{proc.stderr or ''}"
    if verbose and out.strip():
        print(out.rstrip())
    ok = proc.returncode == 0
    if ok:
        n_pass = out.count("[PASS]")
        detail = f"{n_pass} 项断言通过" if n_pass else "通过（无 [PASS] 输出）"
    else:
        detail = _first_error_line(out) or f"exit={proc.returncode}"
    return path.name, ok, elapsed, detail


def _first_error_line(text: str) -> str:
    """从输出中挑一行最能说明失败原因的。"""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for key in ("AssertionError", "Error:", "[FAIL]", "Traceback"):
        for ln in reversed(lines):
            if key in ln:
                return ln[:160]
    return lines[-1][:160] if lines else ""


def main() -> int:
    """按筛选条件逐个运行离线自测并汇总。"""
    ap = argparse.ArgumentParser(description="运行全部离线自测")
    ap.add_argument("-k", "--filter", default=None, help="按文件名子串筛选")
    ap.add_argument("--list", action="store_true", help="只列出将要执行的脚本")
    ap.add_argument("-v", "--verbose", action="store_true", help="打印各脚本完整输出")
    ap.add_argument(
        "--failfast", action="store_true", help="首个失败即停止后续脚本"
    )
    args = ap.parse_args()

    files = discover(args.filter)
    if not files:
        print("未找到匹配的 selftest_*.py")
        return 1

    if args.list:
        for f in files:
            print(f.name)
        return 0

    print(f"共 {len(files)} 个自测脚本，开始执行…\n")
    rows: list[tuple[str, bool, float, str]] = []
    t0 = time.monotonic()
    for i, path in enumerate(files, 1):
        print(f"[{i}/{len(files)}] {path.name} …", flush=True)
        row = run_one(path, verbose=args.verbose)
        rows.append(row)
        mark = "PASS" if row[1] else "FAIL"
        print(f"    {mark}  {row[2]:.1f}s  {row[3]}", flush=True)
        if args.failfast and not row[1]:
            print("\n首个失败即停（--failfast）")
            break

    total = time.monotonic() - t0
    failed = [r for r in rows if not r[1]]
    print("\n" + "=" * 72)
    print(f"汇总: {len(rows) - len(failed)}/{len(rows)} 通过，总耗时 {total:.1f}s")
    if failed:
        print("\n失败项:")
        for name, _ok, elapsed, detail in failed:
            print(f"  - {name}  ({elapsed:.1f}s)  {detail}")
        return 1
    print("全部自测通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
