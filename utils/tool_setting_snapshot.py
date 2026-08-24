"""对刀测试：本地保存 / 还原 $200–$202、$210–$245 快照。"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

SNAPSHOT_VERSION = 1
TOOL_SETTING_PARAM_IDS: tuple[int, ...] = tuple(list(range(200, 203)) + list(range(210, 246)))


def app_data_root() -> Path:
    """源码运行用仓库根；打包 EXE 用可执行文件所在目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def tool_setting_snapshot_path(root: Path | None = None) -> Path:
    """本地快照文件路径：``config/tool_setting_snapshot.json``。"""
    base = root if root is not None else app_data_root()
    return base / "config" / "tool_setting_snapshot.json"


def build_snapshot(params: dict[int, str], *, saved_at: str | None = None) -> dict[str, Any]:
    """把参号→字符串整理为可写盘的快照字典。"""
    cleaned: dict[str, str] = {}
    for pid in TOOL_SETTING_PARAM_IDS:
        if pid not in params:
            continue
        val = (params[pid] or "").strip()
        if not val:
            continue
        cleaned[str(pid)] = val
    return {
        "version": SNAPSHOT_VERSION,
        "saved_at": saved_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "params": cleaned,
    }


def parse_snapshot(data: Any) -> tuple[dict[int, str], str]:
    """解析快照，返回 (参号→值, saved_at)。无效结构抛 ValueError。"""
    if not isinstance(data, dict):
        raise ValueError("快照根节点必须是对象")
    raw = data.get("params")
    if not isinstance(raw, dict) or not raw:
        raise ValueError("快照缺少 params")
    out: dict[int, str] = {}
    for key, val in raw.items():
        try:
            pid = int(str(key).lstrip("$"))
        except ValueError as exc:
            raise ValueError(f"无效参号：{key!r}") from exc
        if pid not in TOOL_SETTING_PARAM_IDS:
            continue
        text = str(val).strip()
        if text:
            out[pid] = text
    if not out:
        raise ValueError("快照中没有可用的 $200–$202 / $210–$245 参数")
    saved_at = str(data.get("saved_at") or "").strip()
    return out, saved_at


def save_snapshot_file(path: Path, params: dict[int, str]) -> dict[str, Any]:
    """写入快照文件；返回写入内容。"""
    snapshot = build_snapshot(params)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return snapshot


def load_snapshot_file(path: Path) -> tuple[dict[int, str], str]:
    """从文件加载快照。"""
    if not path.is_file():
        raise FileNotFoundError(f"未找到本地刀具快照：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"快照文件损坏：{exc}") from exc
    return parse_snapshot(data)


def format_params_as_dollar_lines(params: dict[int, str], *, only_magazine: bool = False) -> str:
    """生成 ``$N=value`` 文本块（按参号排序）。"""
    lines: list[str] = []
    for pid in sorted(params):
        if only_magazine and not (210 <= pid <= 245):
            continue
        lines.append(f"${pid}={params[pid]}")
    return "\n".join(lines) + ("\n" if lines else "")
