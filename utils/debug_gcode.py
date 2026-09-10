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
        "id": "extracted",
        "label": "日志完整提取",
        "file": "2026-09-09_18-04_extracted.gcode",
        "desc": "从日志还原 $H / $$ / $参数 与运动行；去掉时间戳与实时字节注释",
    },
]

_RE_LOG_PREFIX = re.compile(r"^\[[^\]]+\]\s*|\([^)]*\)\s*")


def resolve_debug_gcode_path(file_name: str) -> Path:
    path = SAMPLE_DIR / file_name
    if not path.is_file():
        raise FileNotFoundError(f"调试 G-code 不存在: {path}")
    return path


def _command_from_log_comment(body: str) -> str | None:
    """把 `; SYS $H` / `; PARAM $20=1` 还原为可下发指令；实时字节等其它注释丢弃。"""
    rest = body[1:].strip()
    upper = rest.upper()
    if upper.startswith("SYS "):
        cmd = rest[4:].strip()
        return cmd or None
    if upper.startswith("PARAM "):
        cmd = rest[6:].strip()
        return cmd or None
    return None


def normalize_log_extracted_line(line: str) -> str | None:
    """日志提取文件：去时间戳，还原系统/参数指令，返回可下发行。"""
    s = line.strip()
    if not s:
        return None
    body = _RE_LOG_PREFIX.sub("", s, count=1).strip() if s.startswith(("(", "[")) else s
    if not body:
        return None
    if body.startswith(";"):
        return _command_from_log_comment(body)
    if body.startswith("(") and body.endswith(")"):
        return None
    return body if is_executable_gcode_line(body) else None


def prepare_debug_gcode_text(raw: str, *, script_id: str) -> str:
    """按脚本类型规范化内容，供编辑器展示与执行。"""
    if script_id == "extracted":
        out: list[str] = [
            "(调试台：日志完整提取，已还原 $ 指令并去掉时间戳)",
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
