# -*- coding: utf-8 -*-
"""从「全流程核心测试用例.md」生成 Excel 测试用例表格。"""

from __future__ import annotations

import os
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


def _load_cases(md_path: str):
    """加载 Markdown 用例并复用 Word 导出解析器。"""
    from utils.e2e_testcase_docx import _parse_md_cases

    with open(md_path, encoding="utf-8") as f:
        return _parse_md_cases(f.read())

COLUMNS = [
    "序号",
    "用例编号",
    "用例标题",
    "流程阶段",
    "优先级",
    "固件功能",
    "来源",
    "前置条件",
    "测试步骤",
    "预期结果",
    "CNC4 验证点",
    "测试结果",
    "测试人员",
    "测试日期",
    "备注",
]

# 列宽（字符约估）
COL_WIDTHS = [6, 14, 22, 18, 8, 24, 20, 22, 36, 28, 18, 12, 10, 12, 16]

HEADER_FILL = PatternFill("solid", fgColor="4472C4")
HEADER_FONT = Font(name="微软雅黑", bold=True, color="FFFFFF", size=11)
BODY_FONT = Font(name="微软雅黑", size=10)
THIN = Side(style="thin", color="B4B4B4")
CELL_BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


def write_e2e_testcase_xlsx(
    md_path: str,
    output_path: str | None = None,
) -> str:
    """将 E2E Markdown 用例导出为 Excel 表格。"""
    _, cases = _load_cases(md_path)
    if output_path is None:
        output_path = os.path.splitext(md_path)[0] + ".xlsx"

    wb = Workbook()
    ws = wb.active
    ws.title = "全流程核心测试用例"

    # 说明行
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(COLUMNS))
    info = ws.cell(row=1, column=1)
    info.value = (
        f"CNC4.0 全流程核心测试用例（共 {len(cases)} 条，不含主控协议帧测试）"
        f"    生成日期：{datetime.now():%Y-%m-%d}"
    )
    info.font = Font(name="微软雅黑", bold=True, size=12)
    info.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 28

    header_row = 2
    for col, name in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=header_row, column=col, value=name)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = CELL_BORDER

    for idx, case in enumerate(cases, start=1):
        row = header_row + idx
        values = [
            idx,
            case.get("用例编号", ""),
            case.get("用例标题", ""),
            case.get("流程阶段", ""),
            case.get("优先级", ""),
            case.get("固件功能", ""),
            case.get("来源", ""),
            case.get("前置条件", ""),
            case.get("测试步骤", ""),
            case.get("预期结果", ""),
            case.get("CNC4 验证点", ""),
            case.get("测试结果", ""),
            case.get("测试人员", ""),
            case.get("测试日期", ""),
            case.get("备注", ""),
        ]
        for col, val in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col, value=val)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            if col in (1, 5, 12, 13, 14):
                cell.alignment = CENTER
            else:
                cell.alignment = WRAP
        ws.row_dimensions[row].height = 72

    for i, w in enumerate(COL_WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    ws.freeze_panes = "A3"
    ws.auto_filter.ref = f"A2:{get_column_letter(len(COLUMNS))}{header_row + len(cases)}"

    wb.save(output_path)
    return output_path


if __name__ == "__main__":
    import sys

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)

    md = os.path.join(root, "全流程核心测试用例.md")
    out = os.path.join(root, "全流程核心测试用例.xlsx")
    path = write_e2e_testcase_xlsx(md, out)
    print(path)
