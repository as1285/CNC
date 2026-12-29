"""Z 轴分中误差：把逐次慢探与汇总统计写成 Excel。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from utils.openpyxl_light import load_openpyxl

from core.controllers import format_z_centering_report_lines, iter_z_centering_sample_rows


_MM_FORMAT = "0.0000"


def write_z_centering_excel(path: str | Path, result: dict) -> Path:
    """写出两个工作表：逐次数据、汇总统计。返回写出路径。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb = load_openpyxl().Workbook()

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
        cell.font = load_openpyxl().styles.Font(bold=True)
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
    summary["A1"].font = load_openpyxl().styles.Font(bold=True)
    summary["B1"].font = load_openpyxl().styles.Font(bold=True)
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
        cell.alignment = load_openpyxl().styles.Alignment(wrap_text=True)

    wb.save(out)
    return out


def write_machine_centering_excel(path: str | Path, result: dict) -> Path:
    """整机多次分中导出：Z 逐次/汇总 + 各面极差。

    ``result`` 为 ``CenteringController`` 结束结果（含 ``z_stats`` / ``faces``）。
    """
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    z_stats = dict(result.get("z_stats") or {})
    if not (z_stats.get("values") or z_stats.get("samples")):
        raise ValueError("无 Z 轴慢探数据可导出")

    # 先写 Z 两表，再追加「各面极差」「分中信息」
    write_z_centering_excel(out, z_stats)
    wb = load_openpyxl().load_workbook(out)
    faces = result.get("faces") or {}
    face_labels = {"z": "上", "xl": "左", "xr": "右", "yu": "前", "yd": "后"}
    face_ws = wb.create_sheet("各面极差")
    face_ws.append(("面", "次数", "最小(mm)", "最大(mm)", "极差(mm)", "判定", "逐次慢探(mm)"))
    for cell in face_ws[1]:
        cell.font = load_openpyxl().styles.Font(bold=True)
    for key, label in face_labels.items():
        info = faces.get(key) or {}
        values = list(info.get("values") or [])
        face_ws.append(
            [
                label,
                len(values),
                info.get("min"),
                info.get("max"),
                info.get("range_error"),
                info.get("result", "—"),
                ", ".join(f"{v:.4f}" for v in values),
            ]
        )
        r = face_ws.max_row
        for col in (3, 4, 5):
            cell = face_ws.cell(r, col)
            if isinstance(cell.value, float):
                cell.number_format = _MM_FORMAT
    _autosize(face_ws, (8, 8, 12, 12, 12, 8, 48))

    info_ws = wb.create_sheet("分中信息")
    info_ws.append(("项目", "数值"))
    info_ws["A1"].font = load_openpyxl().styles.Font(bold=True)
    info_ws["B1"].font = load_openpyxl().styles.Font(bold=True)
    mode = result.get("mode") or "fixed"
    mode_label = "随机位置" if mode == "random" else "固定位置"
    center = result.get("center")
    center_text = ""
    if center and len(center) >= 3:
        center_text = f"X{center[0]:.4f} Y{center[1]:.4f} Z{center[2]:.4f}"
    meta_rows = [
        ("导出时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("分中模式", mode_label),
        ("总判定", result.get("result", "—")),
        ("分中次数", result.get("repeat_count")),
        ("极差标准(mm)", result.get("range_limit")),
        ("探测中心", center_text),
        ("工件零点命令", result.get("work_coord_cmd") or ""),
    ]
    for key, value in meta_rows:
        if isinstance(value, float):
            info_ws.append((key, value))
            info_ws.cell(info_ws.max_row, 2).number_format = _MM_FORMAT
        elif value is None:
            info_ws.append((key, ""))
        else:
            info_ws.append((key, value))
    _autosize(info_ws, (18, 40))
    wb.save(out)
    return out


def _autosize(ws, widths: tuple[int, ...]) -> None:
    """按预设列宽设置工作表。"""
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[load_openpyxl().utils.get_column_letter(idx)].width = width
