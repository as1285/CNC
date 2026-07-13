"""
从 G 代码文本中移除换刀相关指令，便于在无刀库机床上运行 CAM 导出的大文件。

- 删除行内 **M6 / M06** 及紧随的 **Tn**（不删 M60、M600 等）。
- 可选删除整行仅含 **刀具号 T** 的行（如 ``T1``、``N10 T2``）。
"""
from __future__ import annotations

import re
from typing import Tuple

# M6 / M06，及可选的 T
_RE_M6_T = re.compile(r"\s*\bM0?6(?![0-9])(?:\s+T\d+)?\b", re.IGNORECASE)
_RE_PARENS = re.compile(r"\([^)]*\)")
_RE_TONLY = re.compile(r"^(?:N\d+\s+)?T\d+\s*$", re.IGNORECASE)
_RE_N_ONLY = re.compile(r"^N\d+\s*$", re.IGNORECASE)
_RE_GCODE_WORD = re.compile(r"\b[GMT]\d", re.IGNORECASE)
_RE_JSONISH = re.compile(r"[\{\[]")

# 主控队列 G 代码载荷长度上限（协议 1 字节）
MAX_MAIN_CTRL_GCODE_PAYLOAD = 255


def is_executable_gcode_line(line: str) -> bool:
    """判断一行是否应作为 G 代码下发（跳过 JSON 元数据、纯注释、超长行等）。"""
    s = line.strip()
    if not s or s.startswith(";"):
        return False
    if s.startswith("%"):
        return False
    main = s.split(";", 1)[0].strip()
    if not main:
        return False
    if _RE_JSONISH.search(main):
        return False
    if main.startswith("(") and main.endswith(")"):
        inner = main[1:-1].strip()
        if _RE_JSONISH.search(inner):
            return False
        if not _RE_GCODE_WORD.search(inner):
            return False
    if len(main.encode("utf-8")) > MAX_MAIN_CTRL_GCODE_PAYLOAD:
        return False
    return True


def filter_executable_gcode_lines(lines: list[str]) -> tuple[list[str], int]:
    """从原始行列表筛出可执行 G 代码行。返回 (有效行, 跳过行数)。"""
    valid: list[str] = []
    skipped = 0
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if is_executable_gcode_line(s):
            valid.append(s)
        else:
            skipped += 1
    return valid, skipped


def _bare_code_for_check(code_main: str) -> str:
    """去除括号注释并压缩空白，得到用于规则判断的主代码。"""
    s = _RE_PARENS.sub("", code_main)
    return re.sub(r"\s+", " ", s).strip()


def _process_main(main: str, strip_m6: bool) -> str:
    """按配置移除主代码中的换刀片段并规范空白。"""
    if strip_m6:
        main = _RE_M6_T.sub("", main)
    return re.sub(r"\s+", " ", main).strip()


def strip_tool_change_from_gcode(
    text: str,
    *,
    strip_m6: bool = True,
    strip_standalone_t: bool = True,
) -> Tuple[str, int, int]:
    """
    处理整段 G 代码（可数万行，按行线性扫描）。

    :return: (新文本, 删除的行数, 被改写去除了 M6/T 片段的行数)
    """
    lines_removed = 0
    lines_modified = 0
    out_lines: list[str] = []

    for raw in text.splitlines(True):
        nl = ""
        if raw.endswith("\r\n"):
            body, nl = raw[:-2], "\r\n"
        elif raw.endswith("\n"):
            body, nl = raw[:-1], "\n"
        elif raw.endswith("\r"):
            body, nl = raw[:-1], "\r"
        else:
            body, nl = raw, ""

        if not body.strip():
            out_lines.append(body + nl)
            continue

        main, sep, comment = body.partition(";")
        if sep and not main.strip():
            out_lines.append(body + nl)
            continue

        orig_body = body
        had_m6 = bool(_RE_M6_T.search(main))
        new_main = _process_main(main, strip_m6)
        bare = _bare_code_for_check(new_main)

        if strip_standalone_t and bare and _RE_TONLY.match(bare):
            lines_removed += 1
            continue

        if not bare:
            lines_removed += 1
            continue

        # 原行有换刀指令，去掉后只剩行号（如 N100 M6 T1）→ 整行删除；纯 N 行保留
        if bare and _RE_N_ONLY.match(bare) and had_m6 and strip_m6:
            lines_removed += 1
            continue

        new_body = new_main
        if sep:
            new_body += sep + comment

        if new_body != orig_body:
            lines_modified += 1

        out_lines.append(new_body + nl)

    return ("".join(out_lines), lines_removed, lines_modified)
