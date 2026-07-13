"""内置 G-code 样例库路径与加载。"""
from __future__ import annotations

import json
from pathlib import Path

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "samples" / "gcode"


def list_sample_gcode() -> list[dict]:
    """返回 manifest 列表；无 manifest 时扫描目录。"""
    manifest = SAMPLE_DIR / "manifest.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    out = []
    if not SAMPLE_DIR.is_dir():
        return out
    for p in sorted(SAMPLE_DIR.glob("*")):
        if p.suffix.lower() in (".gcode", ".nc", ".tap"):
            out.append({"file": p.name, "title": p.stem, "bounds": "", "lines": 0})
    return out


def sample_display_names() -> list[str]:
    """返回带范围信息的样例下拉显示名列表。"""
    items = list_sample_gcode()
    names = []
    for it in items:
        b = it.get("bounds") or ""
        label = it.get("title") or it.get("file", "")
        if b:
            names.append(f"{label} ({b})")
        else:
            names.append(label)
    return names


def resolve_sample_path(display_or_file: str) -> Path | None:
    """按下拉显示名或文件名解析路径。"""
    raw = (display_or_file or "").strip()
    if not raw:
        return None
    items = list_sample_gcode()
    for it in items:
        file_name = it.get("file", "")
        title = it.get("title", "")
        bounds = it.get("bounds") or ""
        disp = f"{title} ({bounds})" if bounds else title
        if raw in (file_name, title, disp):
            path = SAMPLE_DIR / file_name
            return path if path.is_file() else None
    path = SAMPLE_DIR / raw
    return path if path.is_file() else None


def read_sample_gcode(display_or_file: str) -> tuple[str, Path]:
    """按显示名或文件名读取样例 G-code 文本和路径。"""
    path = resolve_sample_path(display_or_file)
    if path is None:
        raise FileNotFoundError(f"未找到样例: {display_or_file}")
    return path.read_text(encoding="utf-8", errors="replace"), path
