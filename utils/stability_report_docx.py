# -*- coding: utf-8 -*-
"""主控稳定性测试 Word 报告导出。"""

from __future__ import annotations

import os
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt


def _style_doc(doc: Document) -> None:
    """设置稳定性报告 Word 文档的默认中文字体。"""
    normal = doc.styles["Normal"]
    normal.font.name = "宋体"
    normal.font.size = Pt(10.5)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")


def _heading(doc: Document, text: str, level: int = 1) -> None:
    """添加使用黑体样式的报告标题。"""
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        run.font.name = "黑体"
        run._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")


def _kv_table(doc: Document, rows: list[tuple[str, str]]) -> None:
    """向报告写入键值信息表格。"""
    if not rows:
        return
    table = doc.add_table(rows=len(rows), cols=2)
    table.style = "Table Grid"
    for i, (k, v) in enumerate(rows):
        table.rows[i].cells[0].text = k
        table.rows[i].cells[1].text = v or "—"


def write_stability_report_docx(
    output_path: str,
    *,
    results: list[dict[str, Any]],
    config: dict[str, Any],
    halt_reason: str | None = None,
) -> str:
    """写入稳定性测试 Word 报告，返回保存路径。"""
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
    run = title.add_run("CNC4.0 主控稳定性测试报告")
    run.bold = True
    run.font.size = Pt(18)
    run.font.name = "黑体"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")

    _heading(doc, "1. 测试概要", level=1)
    total = len(results)
    success = sum(1 for r in results if r.get("success"))
    fail = total - success
    rate = f"{100.0 * success / total:.1f}%" if total else "—"
    avg_rt = (
        sum(float(r.get("response_time") or 0) for r in results) / total if total else 0.0
    )
    _kv_table(
        doc,
        [
            ("报告生成时间", str(config.get("generated_at", ""))),
            ("测试时长", str(config.get("duration_text", "—"))),
            ("固件场景", str(config.get("firmware_label", ""))),
            ("串口", f"{config.get('port', '')} @ {config.get('baudrate', '')}"),
            ("计划时长", f"{config.get('test_hours', '')}h {config.get('test_minutes', '')}min"),
            ("最大次数", str(config.get("max_count", ""))),
            ("发送间隔(s)", str(config.get("interval_sec", ""))),
            ("XYZ 轴移动", "是" if config.get("axis_enabled") else "否"),
            ("总轮次", str(total)),
            ("成功 / 失败", f"{success} / {fail}"),
            ("成功率", rate),
            ("平均响应(ms)", f"{avg_rt:.2f}"),
            ("安全停机原因", halt_reason or "—"),
        ],
    )

    _heading(doc, "2. 命令列表", level=1)
    cmd_text = str(config.get("commands_text", "")).strip()
    p = doc.add_paragraph(cmd_text or "（无）")
    p.paragraph_format.left_indent = Cm(0.5)

    presets = config.get("preset_catalog") or []
    if presets:
        _heading(doc, "3. 固件场景预设目录", level=1)
        for item in presets:
            label = item.get("label", "")
            cmds = item.get("commands") or []
            doc.add_paragraph(f"{label}：{', '.join(str(c) for c in cmds[:12])}")

    _heading(doc, "4. 明细记录", level=1)
    if not results:
        doc.add_paragraph("（无测试记录）")
    else:
        show = results[:500]
        table = doc.add_table(rows=1 + len(show), cols=5)
        table.style = "Table Grid"
        headers = ["序号", "命令", "结果", "响应(ms)", "备注"]
        for j, h in enumerate(headers):
            table.rows[0].cells[j].text = h
        for i, r in enumerate(show, start=1):
            row = table.rows[i].cells
            row[0].text = str(i)
            row[1].text = str(r.get("command", ""))[:80]
            row[2].text = "P" if r.get("success") else "F"
            row[3].text = f"{float(r.get('response_time') or 0):.2f}"
            err = r.get("error") or ""
            row[4].text = str(err)[:120]
        if len(results) > len(show):
            doc.add_paragraph(f"（仅展示前 {len(show)} 条，共 {len(results)} 条）")

    doc.save(output_path)
    return output_path
