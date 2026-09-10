"""Z 轴分中误差：把逐次慢探与汇总统计写成 Excel。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from controllers import format_z_centering_report_lines, iter_z_centering_sample_rows


_MM_FORMAT = "0.0000"


def write_z_centering_excel(path: str | Path, result: dict) -> Path:
    """写出两个工作表：逐次数据、汇总统计。返回写出路径。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    ws = wb.active
    ws.title = "逐次数据"
    headers = (
        "序号",
        "慢探Z(mm)",
        "相对均值(mm)",
        "相对首次(mm)",
        "绝对偏差(mm)",
        "标记",
        "单次判定",
    )
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    count = int(result.get("count") or len(result.get("values") or []))
    format_cells = count <= 2000
    for row in iter_z_centering_sample_rows(result):
        ws.append(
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
        if format_cells:
            r = ws.max_row
            for col in range(2, 6):
                ws.cell(r, col).number_format = _MM_FORMAT
    _autosize(ws, (8, 14, 16, 16, 16, 12, 12))

    summary = wb.create_sheet("汇总统计")
    summary.append(("项目", "数值"))
    summary["A1"].font = Font(bold=True)
    summary["B1"].font = Font(bold=True)
    planned = result.get("planned_count")
    count = result.get("count") or 0
    rows = [
        ("导出时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("总判定", result.get("result", "—")),
        ("样本数", f"{count}/{planned}" if planned else str(count)),
        ("极差标准(mm)", result.get("range_limit")),
        ("半带宽(mm)", result.get("half_limit")),
        ("半带宽合格数", f"{result.get('within_count') or 0}/{count}"),
        ("均值(mm)", result.get("mean")),
        ("中位数(mm)", result.get("median")),
        ("最小(mm)", result.get("min")),
        ("最大(mm)", result.get("max")),
        ("极差(mm)", result.get("range_error")),
        ("样本标准差(mm)", result.get("stdev")),
        ("3σ(mm)", result.get("sigma3")),
        ("最大|Δ均值|(mm)", result.get("max_abs_dev")),
        ("极差/标准", result.get("range_ratio")),
        ("首次慢探Z(mm)", result.get("first")),
        ("起点机械Z(mm)", result.get("start_z")),
        ("说明", "总判定看极差是否小于标准；单次判定看 |Z−均值| 是否 < 标准/2"),
    ]
    for key, value in rows:
        if isinstance(value, float):
            summary.append((key, value))
            summary.cell(summary.max_row, 2).number_format = (
                "0.00" if key == "极差/标准" else _MM_FORMAT
            )
        elif value is None:
            summary.append((key, ""))
        else:
            summary.append((key, value))
    summary.append(("",))
    summary.append(("汇总说明",))
    for line in format_z_centering_report_lines(result, include_samples=False):
        summary.append((line,))
    _autosize(summary, (22, 28))
    for cell in summary["B"]:
        cell.alignment = Alignment(wrap_text=True)

    wb.save(out)
    return out


def _autosize(ws, widths: tuple[int, ...]) -> None:
    """按预设列宽设置工作表。"""
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
