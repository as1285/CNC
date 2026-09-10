"""离线自测：log/ 滚动清理只保留最近 N 份。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_prune_keeps_newest(tmp_path: Path | None = None) -> None:
    """断言滚动清理保留最新 N 份并尊重 protect。"""
    from utils.log_retention import prune_log_files, prune_rotating_logs

    root = tmp_path or (ROOT / "log" / "_selftest_retention")
    if root.exists():
        for p in root.glob("*"):
            p.unlink()
    else:
        root.mkdir(parents=True, exist_ok=True)

    paths: list[Path] = []
    for i in range(5):
        p = root / f"auto_test_suite_2026010{i}_120000.txt"
        p.write_text(f"n={i}\n", encoding="utf-8")
        paths.append(p)
        time.sleep(0.02)

    # 保护最旧一份：删除时跳过，最终可能多于 keep
    protect = {paths[0]}
    deleted = prune_log_files(
        root, pattern="auto_test_suite_*.txt", keep=3, protect=protect
    )
    remain = list(root.glob("auto_test_suite_*.txt"))
    assert paths[0] in remain
    assert paths[-1] in remain
    assert len(remain) == 4  # 3 最新 + 1 保护
    assert paths[1] in deleted
    _ok("prune keeps 3 newest + protect")

    # 多组
    for i in range(4):
        (root / f"packet_loss_monitor_2026010{i}.txt").write_text("x\n", encoding="utf-8")
        time.sleep(0.01)
    (root / "native_crash.log").write_text("keep\n", encoding="utf-8")
    out = prune_rotating_logs(root, keep=3)
    assert len(list(root.glob("packet_loss_monitor_*.txt"))) == 3
    assert (root / "native_crash.log").is_file()
    assert "packet_loss_monitor_*.txt" in out
    _ok("prune_rotating_logs multi pattern")

    for p in root.glob("*"):
        p.unlink()
    try:
        root.rmdir()
    except OSError:
        pass


def test_main_window_wires_prune() -> None:
    """断言主窗口与监控模块已接日志清理。"""
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "prune_rotating_logs" in src
    assert "prune_log_files" in src
    peri = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    assert "auto_test_suite_*.txt" in peri
    mon = (ROOT / "utils" / "packet_loss_monitor.py").read_text(encoding="utf-8")
    assert "packet_loss_monitor_*.txt" in mon
    wifi_mod = (ROOT / "ui" / "modules" / "wifi_stability_test.py").read_text(
        encoding="utf-8"
    )
    assert "wifi_stability_*.txt" in wifi_mod
    ret = (ROOT / "utils" / "log_retention.py").read_text(encoding="utf-8")
    assert "wifi_stability_*.txt" in ret
    _ok("ui + monitor wire")


def main() -> int:
    """运行本文件离线自测。"""
    test_prune_keeps_newest()
    test_main_window_wires_prune()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
