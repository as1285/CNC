# -*- coding: utf-8 -*-
"""控制台调试台：预置 G-code 脚本加载与规范化。"""
from __future__ import annotations

import re
from pathlib import Path

from utils.gcode_strip import is_executable_gcode_line

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "samples" / "gcode"

# 调试台预置脚本（文件位于 samples/gcode/）
DEBUG_GCODE_SCRIPTS: list[dict[str, str]] = [
    {
        "id": "motion",
        "label": "日志运动回放",
        "file": "2026-09-09_18-04_motion.gcode",
        "desc": "从 2026-09-09_18-04.txt 提取的 $J 点动，仅 G21 G91 X 增量",
    },
    {
        "id": "extracted",
        "label": "日志完整提取",
        "file": "2026-09-09_18-04_extracted.gcode",
        "desc": "含时间戳注释与参数/系统指令；测试时只下发可执行 G 代码行",
    },
]

_RE_LOG_PREFIX = re.compile(r"^\[[^\]]+\]\s*|\([^)]*\)\s*")


def resolve_debug_gcode_path(file_name: str) -> Path:
    path = SAMPLE_DIR / file_name
    if not path.is_file():
        raise FileNotFoundError(f"调试 G-code 不存在: {path}")
    return path


def normalize_log_extracted_line(line: str) -> str | None:
    """日志提取文件：去时间戳前缀，跳过纯注释行，返回可下发 G 代码。"""
    s = line.strip()
    if not s:
        return None
    if s.startswith("(") and ") ;" in s:
        return None
    if s.startswith("(") and ") ;" not in s:
        # (timestamp) ; COMMENT
        if re.match(r"^\([^)]*\)\s*;", s):
            return None
    body = _RE_LOG_PREFIX.sub("", s, count=1).strip()
    if not body or body.startswith(";"):
        return None
    if body.startswith("(") and body.endswith(")"):
        return None
    return body if is_executable_gcode_line(body) else None


def prepare_debug_gcode_text(raw: str, *, script_id: str) -> str:
    """按脚本类型规范化内容，供编辑器展示与执行。"""
    if script_id == "extracted":
        out: list[str] = [
            "(调试台：由日志完整提取，已去掉时间戳与 ; 注释行)",
            "",
        ]
        for ln in raw.splitlines():
            code = normalize_log_extracted_line(ln)
            if code:
                out.append(code)
        out.append("")
        out.append("G90")
        out.append("M2")
        return "\n".join(out)
    return raw


def load_debug_gcode(script_id: str) -> tuple[str, Path, dict[str, str]]:
    """加载调试脚本，返回 (规范化文本, 路径, 脚本元数据)。"""
    spec = next((s for s in DEBUG_GCODE_SCRIPTS if s["id"] == script_id), None)
    if spec is None:
        raise ValueError(f"未知调试脚本: {script_id}")
    path = resolve_debug_gcode_path(spec["file"])
    raw = path.read_text(encoding="utf-8", errors="replace")
    text = prepare_debug_gcode_text(raw, script_id=script_id)
    return text, path, spec
