# -*- coding: utf-8 -*-
"""从「全流程核心测试用例.md」生成 Word 测试用例文档。"""

from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt


def _set_cell_text(cell, text: str, *, bold: bool = False) -> None:
    """设置 Word 表格单元格文本并应用中文字体样式。"""
    cell.text = ""
    p = cell.paragraphs[0]
    run = p.add_run(text.replace("<br>", "\n"))
    run.bold = bold
    run.font.size = Pt(10.5)
    run.font.name = "宋体"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")


def _style_doc(doc: Document) -> None:
    """设置 Word 文档默认中文字体与字号。"""
    normal = doc.styles["Normal"]
    normal.font.name = "宋体"
    normal.font.size = Pt(10.5)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")


def _add_heading(doc: Document, text: str, level: int = 1) -> None:
    """添加带中文字体样式的 Word 标题。"""
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        run.font.name = "黑体"
        run._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")


def _parse_md_cases(md_text: str) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """从 Markdown 文本解析元信息和 E2E 用例列表。"""
    meta_lines = []
    for line in md_text.splitlines()[:12]:
        if line.startswith("> **"):
            meta_lines.append(re.sub(r"^>\s*\*\*([^*]+)\*\*：", r"\1：", line.strip("> ")))

    cases: list[dict[str, str]] = []
    current_phase = ""
    blocks = re.split(r"(?=#### E2E-)", md_text)
    for block in blocks:
        if not block.startswith("#### E2E-"):
            m = re.search(r"### 阶段 (F\d+：[^\n]+)", block)
            if m:
                current_phase = m.group(1)
            continue
        header = re.match(r"#### (E2E-[^\s]+)\s+(.+)", block)
        if not header:
            continue
        case_id, title = header.group(1), header.group(2).strip()
        fields: dict[str, str] = {
            "用例编号": case_id,
            "用例标题": title,
            "流程阶段": current_phase,
        }
        for row in re.finditer(r"\|\s*\*\*([^*|]+)\*\*\s*\|\s*([^|]+)\s*\|", block):
            key = row.group(1).strip()
            val = row.group(2).strip().replace("<br>", "\n")
            fields[key] = val
        fields.setdefault("测试结果", "")
        fields.setdefault("测试人员", "")
        fields.setdefault("测试日期", "")
        fields.setdefault("备注", "")
        cases.append(fields)
    return {"meta": meta_lines, "count": len(cases)}, cases


def _parse_md_table_section(md_text: str, section_title: str) -> list[list[str]]:
    """提取 ## N. title 下第一个 markdown 表格。"""
    pat = rf"## {re.escape(section_title)}[\s\S]*?\n(\|.+\|\n(?:\|.+\|\n)+)"
    m = re.search(pat, md_text)
    if not m:
        return []
    rows = []
    for line in m.group(1).strip().splitlines():
        if re.match(r"^\|\s*-+", line):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        rows.append(cells)
    return rows


def write_e2e_testcase_docx(
    md_path: str,
    output_path: str | None = None,
) -> str:
    """将 E2E Markdown 用例导出为 Word 文档。"""
    with open(md_path, encoding="utf-8") as f:
        md_text = f.read()

    info, cases = _parse_md_cases(md_text)
    if output_path is None:
        output_path = os.path.splitext(md_path)[0] + ".docx"

    doc = Document()
    _style_doc(doc)

    # 页边距
    for section in doc.sections:
        section.top_margin = Cm(2.54)
        section.bottom_margin = Cm(2.54)
        section.left_margin = Cm(2.54)
        section.right_margin = Cm(2.54)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("CNC4.0 全流程核心测试用例")
    run.bold = True
    run.font.size = Pt(18)
    run.font.name = "黑体"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub_run = sub.add_run(f"文档版本 V1.0    生成日期 {datetime.now():%Y-%m-%d}")
    sub_run.font.size = Pt(10.5)

    doc.add_paragraph()
    for line in info.get("meta", []):
        p = doc.add_paragraph(line)
        p.paragraph_format.space_after = Pt(3)

    _add_heading(doc, "1. 测试角色与工具分工", level=1)
    role_rows = _parse_md_table_section(md_text, "1. 测试角色与工具分工")
    if role_rows:
        tbl = doc.add_table(rows=len(role_rows), cols=len(role_rows[0]))
        tbl.style = "Table Grid"
        for r, row in enumerate(role_rows):
            for c, val in enumerate(row):
                _set_cell_text(tbl.rows[r].cells[c], val, bold=(r == 0))

    doc.add_paragraph("联调原则：小屏/PC 软件验证用户体验与业务闭环；CNC4 测试工具验证固件指令执行与回包；两端现象应一致。")

    _add_heading(doc, "2. 全流程阶段总览", level=1)
    phase_rows = _parse_md_table_section(md_text, "2. 全流程总览")
    # 跳过 mermaid 后的第二个表：找含 F1 的行
    phase_data = [r for r in phase_rows if r and r[0].startswith("F") or (len(r) > 0 and "阶段" in r[0])]
    if not phase_data and len(phase_rows) > 1:
        phase_data = [r for r in phase_rows if r[0] != "阶段" or "固件" in "".join(r)]
        if phase_rows[0][0] == "阶段":
            phase_data = phase_rows

    # 更可靠：直接找 F1 开头的行
    phase_data = [r for r in phase_rows if len(r) >= 4 and re.match(r"F\d+", r[0])]
    if phase_data:
        tbl = doc.add_table(rows=len(phase_data) + 1, cols=4)
        tbl.style = "Table Grid"
        headers = ["阶段", "固件能力", "小屏/PC 核心来源", "CNC4 工具页"]
        for c, h in enumerate(headers):
            _set_cell_text(tbl.rows[0].cells[c], h, bold=True)
        for r, row in enumerate(phase_data, start=1):
            for c in range(4):
                _set_cell_text(tbl.rows[r].cells[c], row[c] if c < len(row) else "")

    _add_heading(doc, "3. 推荐执行顺序", level=1)
    order_rows = _parse_md_table_section(md_text, "4. 推荐执行顺序（一次完整回归）")
    if order_rows:
        tbl = doc.add_table(rows=len(order_rows), cols=len(order_rows[0]))
        tbl.style = "Table Grid"
        for r, row in enumerate(order_rows):
            for c, val in enumerate(row):
                _set_cell_text(tbl.rows[r].cells[c], val, bold=(r == 0))

    _add_heading(doc, "4. 核心测试用例明细", level=1)
    doc.add_paragraph(f"共 {len(cases)} 条用例（不含主控协议帧测试）。每条用例含测试结果、测试人员、测试日期栏供现场填写。")

    field_order = [
        ("用例编号", True),
        ("用例标题", True),
        ("流程阶段", False),
        ("优先级", False),
        ("固件功能", False),
        ("来源", False),
        ("前置条件", False),
        ("测试步骤", False),
        ("预期结果", False),
        ("CNC4 验证点", False),
        ("测试结果", False),
        ("测试人员", False),
        ("测试日期", False),
        ("备注", False),
    ]

    for idx, case in enumerate(cases, start=1):
        _add_heading(doc, f"4.{idx} {case.get('用例编号', '')} {case.get('用例标题', '')}", level=2)
        tbl = doc.add_table(rows=len(field_order), cols=2)
        tbl.style = "Table Grid"
        tbl.columns[0].width = Cm(3.2)
        tbl.columns[1].width = Cm(12.5)
        for r, (key, bold_label) in enumerate(field_order):
            _set_cell_text(tbl.rows[r].cells[0], key, bold=bold_label)
            val = case.get(key, "")
            if key == "测试结果" and not val:
                val = "□ PASS    □ FAIL    □ 阻塞    □ 未测"
            _set_cell_text(tbl.rows[r].cells[1], val)
        doc.add_paragraph()

    _add_heading(doc, "5. CNC4 工具页速查", level=1)
    map_rows = _parse_md_table_section(md_text, "5. 用例与 CNC4 工具页速查")
    if map_rows:
        tbl = doc.add_table(rows=len(map_rows), cols=len(map_rows[0]))
        tbl.style = "Table Grid"
        for r, row in enumerate(map_rows):
            for c, val in enumerate(row):
                _set_cell_text(tbl.rows[r].cells[c], val, bold=(r == 0))

    _add_heading(doc, "6. 说明", level=1)
    notes = re.search(r"## 6\. 说明\n([\s\S]*?)\n---", md_text)
    if notes:
        for line in notes.group(1).strip().splitlines():
            line = re.sub(r"^\d+\.\s*", "", line.strip())
            if line:
                doc.add_paragraph(line, style="List Number")

    doc.save(output_path)
    return output_path


if __name__ == "__main__":
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    md = os.path.join(root, "全流程核心测试用例.md")
    out = os.path.join(root, "全流程核心测试用例.docx")
    path = write_e2e_testcase_docx(md, out)
    print(path)
