# -*- coding: utf-8 -*-
"""场景套件（一键自动化）Word 报告导出。"""

from __future__ import annotations

import os
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt


def _style_doc(doc: Document) -> None:
    """设置报告默认中文字体。"""
    normal = doc.styles["Normal"]
    normal.font.name = "宋体"
    normal.font.size = Pt(10.5)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")


def _heading(doc: Document, text: str, level: int = 1) -> None:
    """添加黑体标题。"""
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        run.font.name = "黑体"
        run._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")


def _kv_table(doc: Document, rows: list[tuple[str, str]]) -> None:
    """写入键值表。"""
    if not rows:
        return
    table = doc.add_table(rows=len(rows), cols=2)
    table.style = "Table Grid"
    for i, (k, v) in enumerate(rows):
        table.rows[i].cells[0].text = k
        table.rows[i].cells[1].text = v or "—"


def write_suite_report_docx(
    output_path: str,
    *,
    steps: list[dict[str, Any]],
    config: dict[str, Any],
) -> str:
    """写入场景套件 Word 报告，返回保存路径。"""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)

    doc = Document()
    _style_doc(doc)
    for section in doc.sections:
        section.top_margin = Cm(2.54)
        section.bottom_margin = Cm(2.54)
        section.left_margin = Cm(2.54)
        section.right_margin = Cm(2.54)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("CNC4.0 场景套件测试报告")
    run.bold = True
    run.font.size = Pt(18)
    run.font.name = "黑体"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")

    total = len(steps)
    passed = sum(1 for s in steps if s.get("pass"))
    failed = total - passed
    rate = f"{100.0 * passed / total:.1f}%" if total else "—"
    avg_s = (
        sum(float(s.get("elapsed") or 0) for s in steps) / total if total else 0.0
    )
    max_step = max(steps, key=lambda s: float(s.get("elapsed") or 0), default=None)

    _heading(doc, "1. 测试概要", level=1)
    _kv_table(
        doc,
        [
            ("报告生成时间", str(config.get("generated_at", ""))),
            ("总耗时", str(config.get("duration_text", "—"))),
            ("轮次", str(config.get("rounds", "1"))),
            ("失败即停", "是" if config.get("fail_fast") else "否"),
            ("步骤总数", str(total)),
            ("通过 / 失败", f"{passed} / {failed}"),
            ("成功率", rate),
            ("平均耗时(s)", f"{avg_s:.2f}"),
            (
                "最长步骤",
                (
                    f"{max_step.get('name')} ({float(max_step.get('elapsed') or 0):.2f}s)"
                    if max_step
                    else "—"
                ),
            ),
        ],
    )

    selected = config.get("selected_items") or []
    if selected:
        _heading(doc, "2. 勾选项", level=1)
        doc.add_paragraph("、".join(str(x) for x in selected))

    _heading(doc, "3. 步骤明细", level=1)
    if not steps:
        doc.add_paragraph("（无测试记录）")
    else:
        show = steps[:500]
        table = doc.add_table(rows=1 + len(show), cols=5)
        table.style = "Table Grid"
        for j, h in enumerate(["序号", "轮次", "项目", "结果", "耗时(s)"]):
            table.rows[0].cells[j].text = h
        for i, s in enumerate(show, start=1):
            row = table.rows[i].cells
            row[0].text = str(i)
            row[1].text = str(s.get("round", ""))
            row[2].text = str(s.get("name", ""))[:80]
            row[3].text = "PASS" if s.get("pass") else str(s.get("result", "FAIL"))[:40]
            row[4].text = f"{float(s.get('elapsed') or 0):.2f}"
        if len(steps) > len(show):
            doc.add_paragraph(f"（仅展示前 {len(show)} 条，共 {len(steps)} 条）")

    summary = config.get("summary_text") or ""
    if summary.strip():
        _heading(doc, "4. 日志摘要", level=1)
        doc.add_paragraph(summary.strip()[:8000])

    doc.save(output_path)
    return output_path
