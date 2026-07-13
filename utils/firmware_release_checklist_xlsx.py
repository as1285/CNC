# -*- coding: utf-8 -*-
"""从「固件发版前必测清单.md」生成 Excel 表格。"""

from __future__ import annotations

import os
import re
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

COLUMNS = ["模块", "序号", "测试项", "测试说明/判定标准", "优先级", "结果(P/F)"]
COL_WIDTHS = [16, 6, 22, 58, 8, 10]

HEADER_FILL = PatternFill("solid", fgColor="4472C4")
P0_FILL = PatternFill("solid", fgColor="FCE4D6")
HEADER_FONT = Font(name="微软雅黑", bold=True, color="FFFFFF", size=11)
TITLE_FONT = Font(name="微软雅黑", bold=True, size=12)
BODY_FONT = Font(name="微软雅黑", size=10)
THIN = Side(style="thin", color="B4B4B4")
CELL_BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _parse_md_table(md_text: str) -> list[list[str]]:
    """从 Markdown 文本中解析固件发版清单表格行。"""
    rows: list[list[str]] = []
    in_table = False
    for line in md_text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            if in_table and rows:
                break
            continue
        if re.match(r"^\|\s*-+", line):
            in_table = True
            continue
        parts = [p.strip() for p in line.strip("|").split("|")]
        if parts[0] == "模块":
            in_table = True
            continue
        if in_table and len(parts) >= 6:
            rows.append(parts[:6])
    return rows


def write_firmware_release_checklist_xlsx(
    md_path: str,
    output_path: str | None = None,
) -> str:
    """将固件发版前必测清单 Markdown 导出为 Excel 表格。"""
    if output_path is None:
        output_path = os.path.splitext(md_path)[0] + ".xlsx"

    with open(md_path, encoding="utf-8") as f:
        md_text = f.read()

    cases = _parse_md_table(md_text)

    wb = Workbook()
    ws = wb.active
    ws.title = "固件发版必测清单"

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(COLUMNS))
    title = ws.cell(row=1, column=1)
    title.value = (
        f"CNC4.0 固件发版前必测清单（共 {len(cases)} 项）"
        f"    生成日期：{datetime.now():%Y-%m-%d}"
    )
    title.font = TITLE_FONT
    title.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 28

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(COLUMNS))
    note = ws.cell(row=2, column=1)
    note.value = (
        "P0 任一项 F 阻塞发版；P1 失败需评审豁免。"
        " 测试前：串口 115200/8N1、日志实时监控、建议实时日志保存。"
        " 发版信息：固件版本____  机台编号____  测试人____  日期____"
    )
    note.font = Font(name="微软雅黑", size=9, color="444444")
    note.alignment = WRAP
    ws.row_dimensions[2].height = 36

    header_row = 3
    for col, name in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=header_row, column=col, value=name)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = CELL_BORDER

    last_module = ""
    for idx, row_data in enumerate(cases, start=1):
        row = header_row + idx
        module, seq, name, desc, priority, result = row_data
        if module:
            last_module = module
        else:
            module = last_module
        values = [module, int(seq) if str(seq).isdigit() else seq, name, desc, priority, result]
        for col, val in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col, value=val)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            if col in (2, 5, 6):
                cell.alignment = CENTER
            else:
                cell.alignment = WRAP
            if priority == "P0" and col != 6:
                cell.fill = P0_FILL
        ws.row_dimensions[row].height = 48

    ws.freeze_panes = "A4"
    last_row = header_row + len(cases)
    ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(COLUMNS))}{last_row}"

    for i, w in enumerate(COL_WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    _add_meta_sheet(wb, md_text)
    wb.save(output_path)
    return output_path


def _add_meta_sheet(wb: Workbook, md_text: str) -> None:
    """向发版清单工作簿追加判定与签字信息 sheet。"""
    ws = wb.create_sheet("发版判定与签字")
    rows = [
        ["发版判定", ""],
        ["允许发版", "全部 P0 为 P；P1 无未豁免 F；含 OTA 包时序号 50～53、54～55 均为 P"],
        ["有条件发版", "仅非关键 P1 为 F，有 workaround，项目负责人签字"],
        ["禁止发版", "任一 P0 为 F；AB 区升级失败；72h/8h 稳定性未达标"],
        ["", ""],
        ["测试产物归档", "路径"],
        ["实时日志", "log/cnc4_realtime_*.txt"],
        ["稳定性 Word 报告", "主控稳定性测试报告_*.docx"],
        ["稳定性导出 / OTA Excel", "对应标签页导出文件"],
        ["本清单填写版", "带 P/F 与测试人签字"],
        ["", ""],
        ["签字", "姓名", "日期", "结论"],
        ["测试", "", "", "☐通过 ☐有条件通过 ☐不通过"],
        ["固件开发", "", "", ""],
        ["项目负责人", "", "", ""],
    ]
    for r, row in enumerate(rows, start=1):
        for c, val in enumerate(row, start=1):
            cell = ws.cell(row=r, column=c, value=val)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            cell.alignment = WRAP
    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 70
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 28


if __name__ == "__main__":
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    md = os.path.join(root, "固件发版前必测清单.md")
    out = write_firmware_release_checklist_xlsx(md)
    print(out)
