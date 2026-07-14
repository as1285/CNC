# -*- coding: utf-8 -*-
"""
读取全部刀信息（``$A``）等返回的 ``{ toolData: [...] }`` 载荷：按协议表逐槽位释义。
设备侧常为类 JavaScript 字面量（单引号、``null``），用 ``ast.literal_eval`` 在规范化后解析。
"""
from __future__ import annotations

import ast
import re
from typing import Any

_TOOL_DATA_FIELD_LABELS: list[str] = [
    "刀类型",
    "涂层",
    "角度",
    "刀刃直径",
    "刀柄直径",
    "刀肩直径",
    "螺距",
    "刃长",
    "刀肩长度",
    "刀具总长",
    "刀刃数",
    "刀具使用时间(min)",
]


def _extract_braced_blob(s: str) -> str | None:
    """提取包含 toolData 的花括号对象；优先从 toolData 附近配对括号。"""
    key = s.find("toolData")
    if key >= 0:
        i = s.rfind("{", 0, key + 1)
        if i >= 0:
            depth = 0
            for j in range(i, len(s)):
                ch = s[j]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return s[i : j + 1]
    i = s.find("{")
    j = s.rfind("}")
    if i == -1 or j <= i:
        return None
    return s[i : j + 1]


def _jsish_literals_to_python(blob: str) -> str:
    """?? JavaScript ??????? Python ??????"""
    out = re.sub(r"\bnull\b", "None", blob, flags=re.IGNORECASE)
    out = re.sub(r"\btrue\b", "True", out, flags=re.IGNORECASE)
    out = re.sub(r"\bfalse\b", "False", out, flags=re.IGNORECASE)
    out = re.sub(r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:", r"\1'\2':", out)
    return out


def _format_cell(v: Any) -> str:
    """?????????????????"""
    if v is None:
        return "—"
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return repr(v)
    return str(v)


def extract_ascii_via_fe_fe_payloads(data: bytes) -> str:
    """按效率页「16进制转ASCII」同算法：有效 FE FE…FA 取载荷，其余按字节透传。

    帧长误判/帧尾失败时，后续非帧头字节会进入结果，从而还原被拆碎的 ``toolData`` 文本。
    """
    if not data:
        return ""
    out = bytearray()
    index = 0
    while index < len(data):
        if index + 1 < len(data) and data[index] == 0xFE and data[index + 1] == 0xFE:
            if index + 8 >= len(data):
                index += 2
                continue
            payload_length = data[index + 4]
            expected_length = 8 + payload_length
            if index + expected_length > len(data):
                index += 2
                continue
            payload = data[index + 5 : index + 5 + payload_length]
            frame_tail = data[index + 5 + payload_length + 2]
            if frame_tail == 0xFA:
                out.extend(payload)
                index += expected_length
            else:
                index += 2
        else:
            out.append(data[index])
            index += 1
    if not out:
        out = bytearray(data)
    return out.decode("utf-8", errors="replace")


def format_tool_data_from_rx(data: bytes | str | None) -> str | None:
    """从原始串口/WiFi 响应力求提取并释义 toolData（含 FE FE 拆帧拼接）。"""
    if data is None:
        return None
    if isinstance(data, bytes):
        text = extract_ascii_via_fe_fe_payloads(data)
        formatted = format_tool_data_response(text)
        if formatted:
            return formatted
        # 再试整段 latin-1（极少数载荷无 FE FE 包装）
        try:
            return format_tool_data_response(data.decode("latin-1", errors="replace"))
        except Exception:
            return None
    return format_tool_data_response(str(data))


def format_tool_data_response(text: str) -> str | None:
    """
    若 ``text`` 中含 ``toolData`` 列表结构，返回多行中文说明；否则 ``None``。
    """
    if not text or "toolData" not in text:
        return None
    blob = _extract_braced_blob(text)
    if not blob:
        return None
    try:
        obj = ast.literal_eval(_jsish_literals_to_python(blob))
    except (ValueError, SyntaxError, MemoryError):
        return None
    if not isinstance(obj, dict):
        return None
    td = obj.get("toolData")
    if not isinstance(td, list):
        return None

    lines: list[str] = []
    lines.append("  —— 读取全部刀信息 · toolData 解析 ——")
    nlabels = len(_TOOL_DATA_FIELD_LABELS)
    for idx, row in enumerate(td):
        slot = f"槽位 {idx}"
        if row is None:
            lines.append(f"  · {slot}: （无）")
            continue
        if not isinstance(row, (list, tuple)):
            lines.append(f"  · {slot}: 非列表数据 {row!r}")
            continue
        if len(row) == 0:
            lines.append(f"  · {slot}: （空列表）")
            continue
        if len(row) == 1 and row[0] is None:
            lines.append(f"  · {slot}: （占位，无刀具数据）")
            continue
        if all(x is None for x in row):
            lines.append(f"  · {slot}: （占位，无刀具数据）")
            continue

        lines.append(f"  · {slot}:")
        for j, label in enumerate(_TOOL_DATA_FIELD_LABELS):
            if j < len(row):
                lines.append(f"      {label}: {_format_cell(row[j])}")
            else:
                lines.append(f"      {label}: —（载荷缺列）")
        if len(row) > nlabels:
            lines.append(f"      （额外字段 {len(row) - nlabels} 列: {row[nlabels:]!r}）")
    return "\n".join(lines) + "\n"
