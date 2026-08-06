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


def _parse_tool_data_dict(text: str) -> dict[str, Any] | None:
    """从含 toolData 的单条文本解析 dict（支持 JS 单引号 / null）。"""
    blob = _extract_braced_blob(text)
    if not blob:
        return None
    try:
        obj = ast.literal_eval(_jsish_literals_to_python(blob))
    except (ValueError, SyntaxError, MemoryError):
        return None
    return obj if isinstance(obj, dict) else None


def _is_flat_tool_row(td: list[Any]) -> bool:
    """单槽分条格式：toolData 为字段数组，而非 [[...],[...]] 矩阵。"""
    if not td:
        return True
    first = td[0]
    if first is None:
        return True
    return not isinstance(first, (list, tuple))


def merge_tool_data_messages(objects: list[dict[str, Any]]) -> list[Any] | None:
    """合并多条 ``{'toolData':[...], 'T':n}`` 为旧版槽位矩阵；或返回 legacy 整包矩阵。"""
    slots: dict[int, Any] = {}
    legacy: list[Any] | None = None
    for obj in objects:
        td = obj.get("toolData")
        if not isinstance(td, list):
            continue
        t_raw = obj.get("T")
        if t_raw is not None and _is_flat_tool_row(td):
            try:
                slot_idx = int(t_raw) - 1
            except (TypeError, ValueError):
                continue
            if len(td) == 1 and td[0] is None:
                slots[slot_idx] = None
            elif td == [None]:
                slots[slot_idx] = None
            else:
                slots[slot_idx] = list(td)
            continue
        if td and isinstance(td[0], (list, tuple)):
            legacy = td
    if legacy is not None:
        return legacy
    if not slots:
        return None
    max_idx = max(slots.keys())
    if max_idx < 0:
        return None
    merged: list[Any] = [None] * (max_idx + 1)
    for idx, row in slots.items():
        if 0 <= idx < len(merged):
            merged[idx] = row
    return merged


def _format_tool_row_lines(slot_label: str, row: Any) -> list[str]:
    """格式化单个槽位的 toolData 行列表。"""
    lines: list[str] = []
    if row is None:
        lines.append(f"  · {slot_label}: （无）")
        return lines
    if not isinstance(row, (list, tuple)):
        lines.append(f"  · {slot_label}: 非列表数据 {row!r}")
        return lines
    if len(row) == 0:
        lines.append(f"  · {slot_label}: （空列表）")
        return lines
    if len(row) == 1 and row[0] is None:
        lines.append(f"  · {slot_label}: （占位，无刀具数据）")
        return lines
    if all(x is None for x in row):
        lines.append(f"  · {slot_label}: （占位，无刀具数据）")
        return lines
    nlabels = len(_TOOL_DATA_FIELD_LABELS)
    lines.append(f"  · {slot_label}:")
    for j, label in enumerate(_TOOL_DATA_FIELD_LABELS):
        if j < len(row):
            lines.append(f"      {label}: {_format_cell(row[j])}")
        else:
            lines.append(f"      {label}: —（载荷缺列）")
    if len(row) > nlabels:
        lines.append(f"      （额外字段 {len(row) - nlabels} 列: {row[nlabels:]!r}）")
    return lines


def parse_tool_data_matrix(data: bytes | str | None) -> list[Any] | None:
    """从 ``$A`` 原始响应解析刀位矩阵 ``[row0, row1, ...]``；失败返回 None。"""
    if data is None:
        return None
    texts: list[str] = []
    if isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
        texts.append(extract_ascii_via_fe_fe_payloads(raw))
        try:
            texts.append(raw.decode("utf-8", errors="replace"))
        except Exception:
            pass
        try:
            texts.append(raw.decode("latin-1", errors="replace"))
        except Exception:
            pass
    else:
        texts.append(str(data))
    for text in texts:
        if not text or "toolData" not in text:
            continue
        objects = _iter_tool_data_objects(text)
        if not objects:
            continue
        merged = merge_tool_data_messages(objects)
        if merged is not None:
            return merged
    return None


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


def _iter_tool_data_objects(text: str) -> list[dict[str, Any]]:
    """从文本中提取全部 toolData 对象（支持分 5 条发送）。"""
    objects: list[dict[str, Any]] = []
    seen: set[str] = set()
    start = 0
    while start < len(text):
        key = text.find("toolData", start)
        if key < 0:
            break
        i = text.rfind("{", 0, key + 1)
        if i < 0:
            start = key + 8
            continue
        depth = 0
        blob = None
        for j in range(i, len(text)):
            ch = text[j]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    blob = text[i : j + 1]
                    break
        if not blob or blob in seen:
            start = key + 8
            continue
        seen.add(blob)
        obj = _parse_tool_data_dict(blob)
        if obj is not None:
            objects.append(obj)
        start = i + len(blob)
    return objects


def format_tool_data_response(text: str) -> str | None:
    """
    若 ``text`` 中含 ``toolData``，返回多行中文说明；否则 ``None``。
    支持 legacy 矩阵 ``toolData:[[...],...]`` 与分条 ``toolData:[...], T:n``。
    """
    if not text or "toolData" not in text:
        return None

    objects = _iter_tool_data_objects(text)
    if not objects:
        return None

    lines: list[str] = ["  —— 读取全部刀信息 · toolData 解析 ——"]

    if len(objects) == 1:
        obj = objects[0]
        td = obj.get("toolData")
        t_raw = obj.get("T")
        if isinstance(td, list) and t_raw is not None and _is_flat_tool_row(td):
            try:
                slot_no = int(t_raw)
            except (TypeError, ValueError):
                slot_no = 0
            row = None if (td == [None] or (len(td) == 1 and td[0] is None)) else list(td)
            lines.extend(_format_tool_row_lines(f"刀位 T{slot_no}", row))
            return "\n".join(lines) + "\n"

    merged = merge_tool_data_messages(objects)
    if merged is None:
        return None
    for idx, row in enumerate(merged):
        lines.extend(_format_tool_row_lines(f"槽位 {idx}", row))
    return "\n".join(lines) + "\n"
