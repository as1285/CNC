"""分中 Z 压测：ΔZ 判定、层顺序与 Excel（专项测试「分中Z压测」用）。"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from utils.openpyxl_light import load_openpyxl

from core.controllers import format_z_centering_report_lines, iter_z_centering_sample_rows

_MM_FORMAT = "0.0000"
_TOOL_RE = re.compile(r"T?\s*(\d+)", re.IGNORECASE)


def parse_tool_cycle(text: str) -> list[int]:
    """解析换刀循环，如 ``1,0`` / ``T1 T0`` → ``[1, 0]``。"""
    raw = str(text or "").strip()
    if not raw:
        return []
    found = [int(m.group(1)) for m in _TOOL_RE.finditer(raw)]
    return found


def next_enabled_layer(enabled: dict[int, bool], current: int | None) -> int | None:
    """返回 ``current`` 之后下一个勾选层（1/2/3）；``current`` 为 None 时取第一层。"""
    start = 0 if current is None else int(current)
    for layer in (1, 2, 3):
        if layer > start and bool(enabled.get(layer)):
            return layer
    return None


def compute_delta_z(z_reprobe: float, z_set: float) -> float:
    """机床坐标：复探表面 − 设零时认定的表面。"""
    return float(z_reprobe) - float(z_set)


def verdict_delta_z(delta_z: float, limit: float) -> str:
    """|ΔZ| < 阈值则为 OK。"""
    lim = max(1e-9, float(limit))
    return "OK" if abs(float(delta_z)) < lim else "NG"


def build_layer3_row(
    *,
    round_no: int,
    tool: int,
    z_set: float,
    z_reprobe: float,
    delta_limit: float,
    tool_length: float | None = None,
    wpos_z: float | None = None,
    note: str = "",
) -> dict[str, Any]:
    """组装层3一行：设零 Z、复探 Z、ΔZ 与判定。"""
    delta = compute_delta_z(z_reprobe, z_set)
    return {
        "layer": 3,
        "round": int(round_no),
        "tool": int(tool),
        "tool_length": None if tool_length is None else float(tool_length),
        "z_set": float(z_set),
        "z_reprobe": float(z_reprobe),
        "delta_z": delta,
        "wpos_z": None if wpos_z is None else float(wpos_z),
        "verdict": verdict_delta_z(delta, delta_limit),
        "note": str(note or ""),
    }


def summarize_layer3(rows: Iterable[dict[str, Any]], delta_limit: float) -> dict[str, Any]:
    """汇总层3：最大|ΔZ|、NG 数、总判定。"""
    items = [dict(r) for r in rows if r]
    deltas = [float(r["delta_z"]) for r in items if r.get("delta_z") is not None]
    ng = sum(1 for r in items if str(r.get("verdict") or "") == "NG")
    max_abs = max((abs(d) for d in deltas), default=None)
    if not items:
        result = "NG"
    elif ng:
        result = "NG"
    else:
        result = "OK"
    return {
        "count": len(items),
        "ng_count": ng,
        "ok_count": len(items) - ng,
        "max_abs_delta": max_abs,
        "mean_delta": (sum(deltas) / len(deltas)) if deltas else None,
        "delta_limit": float(delta_limit),
        "result": result,
        "rows": items,
    }


def overall_suite_result(*layer_results: str | None) -> str:
    """任一层 NG 则总 NG；全空为 NG；有 STOPPED 且无 NG 则为 STOPPED。"""
    vals = [str(v).strip().upper() for v in layer_results if v]
    if not vals:
        return "NG"
    if any(v == "NG" or v.startswith("NG") or v.startswith("FAIL") for v in vals):
        return "NG"
    if any(v == "STOPPED" for v in vals):
        return "STOPPED"
    if all(v == "OK" for v in vals):
        return "OK"
    return vals[-1]


def write_z_centering_stress_excel(path: str | Path, suite: dict[str, Any]) -> Path:
    """写出层1逐次、层2极差、层3闭环与汇总。返回路径。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb = load_openpyxl().Workbook()

    ws3 = wb.active
    ws3.title = "层3闭环"
    headers3 = (
        "轮次",
        "刀号",
        "$201刀长(mm)",
        "设零Z(mm)",
        "复探Z(mm)",
        "ΔZ(mm)",
        "复探工件Z(mm)",
        "判定",
        "备注",
    )
    ws3.append(headers3)
    for cell in ws3[1]:
        cell.font = load_openpyxl().styles.Font(bold=True)
    layer3 = suite.get("layer3") or {}
    for row in layer3.get("rows") or []:
        ws3.append(
            [
                int(row.get("round") or 0),
                int(row.get("tool") or 0),
                row.get("tool_length"),
                row.get("z_set"),
                row.get("z_reprobe"),
                row.get("delta_z"),
                row.get("wpos_z"),
                str(row.get("verdict") or ""),
                str(row.get("note") or ""),
            ]
        )
        r = ws3.max_row
        for col in (3, 4, 5, 6, 7):
            if ws3.cell(r, col).value is not None:
                ws3.cell(r, col).number_format = _MM_FORMAT
    _autosize(ws3, (8, 8, 16, 14, 14, 12, 16, 10, 28))

    ws1 = wb.create_sheet("层1-Z重复性")
    layer1 = suite.get("layer1") or {}
    ws1.append(
        ("序号", "慢探Z(mm)", "相对均值(mm)", "相对首次(mm)", "绝对偏差(mm)", "标记", "单次判定")
    )
    for cell in ws1[1]:
        cell.font = load_openpyxl().styles.Font(bold=True)
    if layer1:
        for row in iter_z_centering_sample_rows(layer1):
            ws1.append(
                [
                    int(row.get("index") or 0),
                    float(row.get("z") or 0.0),
                    float(row.get("delta_mean") or 0.0),
                    float(row.get("delta_first") or 0.0),
                    float(row.get("abs_delta_mean") or 0.0),
                    str(row.get("mark") or ""),
                    str(row.get("verdict") or ""),
                ]
            )
            r = ws1.max_row
            for col in range(2, 6):
                ws1.cell(r, col).number_format = _MM_FORMAT
    _autosize(ws1, (8, 14, 16, 16, 16, 12, 12))

    ws2 = wb.create_sheet("层2-整机分中")
    ws2.append(("项目", "数值"))
    for cell in ws2[1]:
        cell.font = load_openpyxl().styles.Font(bold=True)
    layer2 = suite.get("layer2") or {}
    faces = layer2.get("faces") or {}
    face_names = {"z": "上", "xl": "左", "xr": "右", "yu": "前", "yd": "后"}
    ws2.append(("层2总判定", layer2.get("result") or "—"))
    ws2.append(("极差标准(mm)", layer2.get("range_limit")))
    center = layer2.get("center")
    if center:
        cx, cy, cz = center
        ws2.append(("探测中心X(mm)", cx))
        ws2.append(("探测中心Y(mm)", cy))
        ws2.append(("探测中心Z(mm)", cz))
        for col_row in range(ws2.max_row - 2, ws2.max_row + 1):
            ws2.cell(col_row, 2).number_format = _MM_FORMAT
    ws2.append(("G54", layer2.get("work_coord_cmd") or "—"))
    for key, label in face_names.items():
        info = faces.get(key) or {}
        ws2.append((f"{label}面极差(mm)", info.get("range_error")))
        if isinstance(info.get("range_error"), float):
            ws2.cell(ws2.max_row, 2).number_format = _MM_FORMAT
        ws2.append((f"{label}面判定", info.get("result") or "—"))
    _autosize(ws2, (22, 28))

    summary = wb.create_sheet("汇总")
    summary.append(("项目", "数值"))
    for cell in summary[1]:
        cell.font = load_openpyxl().styles.Font(bold=True)
    summary.append(("导出时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    summary.append(("总判定", suite.get("result") or "—"))
    summary.append(("层1判定", (layer1.get("result") if layer1 else "未跑")))
    if layer1:
        summary.append(("层1极差(mm)", layer1.get("range_error")))
        if isinstance(layer1.get("range_error"), float):
            summary.cell(summary.max_row, 2).number_format = _MM_FORMAT
        summary.append(("层1中位数(mm)", layer1.get("median")))
        if isinstance(layer1.get("median"), float):
            summary.cell(summary.max_row, 2).number_format = _MM_FORMAT
    summary.append(("层2判定", (layer2.get("result") if layer2 else "未跑")))
    summary.append(("层3判定", (layer3.get("result") if layer3 else "未跑")))
    summary.append(("层3样本数", layer3.get("count") if layer3 else 0))
    summary.append(("层3 NG数", layer3.get("ng_count") if layer3 else 0))
    summary.append(("层3最大|ΔZ|(mm)", layer3.get("max_abs_delta") if layer3 else None))
    if isinstance(layer3.get("max_abs_delta"), float):
        summary.cell(summary.max_row, 2).number_format = _MM_FORMAT
    summary.append(("层3 ΔZ阈值(mm)", layer3.get("delta_limit") if layer3 else None))
    summary.append(("",))
    summary.append(("说明", suite.get("detail") or ""))
    if layer1:
        summary.append(("",))
        summary.append(("层1说明",))
        for line in format_z_centering_report_lines(layer1, include_samples=False):
            summary.append((line,))
    _autosize(summary, (22, 36))
    for cell in summary["B"]:
        cell.alignment = load_openpyxl().styles.Alignment(wrap_text=True)

    wb.save(out)
    return out


def _autosize(ws, widths: tuple[int, ...]) -> None:
    """按预设列宽设置工作表。"""
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[load_openpyxl().utils.get_column_letter(idx)].width = width
