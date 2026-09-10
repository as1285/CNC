"""``log/`` 目录滚动清理：同类日志只保留最近 N 份，超出自动删除。

不触碰 ``native_crash.log``、数据库等非滚动文件。
"""

from __future__ import annotations

from pathlib import Path

# 默认各类滚动日志各保留份数
DEFAULT_KEEP = 3

# 按 glob 分组清理（每组独立保留 keep 份最新）
ROTATING_LOG_GLOBS: tuple[str, ...] = (
    "auto_test_suite_*.txt",
    "packet_loss_monitor_*.txt",
    "cnc4_realtime_*.txt",
    "wifi_stability_*.txt",
)


def prune_log_files(
    log_dir: str | Path,
    *,
    pattern: str,
    keep: int = DEFAULT_KEEP,
    protect: set[Path] | None = None,
) -> list[Path]:
    """删除 ``log_dir`` 下匹配 ``pattern`` 的旧文件，只保留按 mtime 最新的 ``keep`` 份。

    返回已删除路径列表；删除失败（占用中等）则跳过。
    """
    root = Path(log_dir)
    if not root.is_dir():
        return []
    keep_n = max(0, int(keep))
    protected = {p.resolve() for p in (protect or set())}
    files = [p for p in root.glob(pattern) if p.is_file()]
    if len(files) <= keep_n:
        return []
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    deleted: list[Path] = []
    for path in files[keep_n:]:
        try:
            if path.resolve() in protected:
                continue
            path.unlink()
            deleted.append(path)
        except OSError:
            continue
    return deleted


def prune_rotating_logs(
    log_dir: str | Path,
    *,
    keep: int = DEFAULT_KEEP,
    patterns: tuple[str, ...] = ROTATING_LOG_GLOBS,
    protect: set[Path] | None = None,
) -> dict[str, list[Path]]:
    """对多组滚动日志分别执行 ``prune_log_files``。返回 pattern → 已删列表。"""
    out: dict[str, list[Path]] = {}
    for pat in patterns:
        removed = prune_log_files(log_dir, pattern=pat, keep=keep, protect=protect)
        if removed:
            out[pat] = removed
    return out
