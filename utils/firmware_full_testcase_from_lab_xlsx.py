# -*- coding: utf-8 -*-
"""从 cnc_lab 小屏测试用例 Excel 整理固件全量测试用例（Markdown + Excel）。"""

from __future__ import annotations

import os
import re
from collections import defaultdict
from datetime import datetime
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# 参与整理的 sheet（按优先级；bug 记录单独作为回归附录）
CASE_SHEETS = [
    "小屏测试用例",
    "3月新增测试用例",
    "4月新增需求用例",
    "5月新增需求用例",
    "全流程用例",
    "6.13用例",
]

BUG_SHEET_KEYWORDS = ("bug记录", "问题记录")

# 小屏模块 → 固件责任域
MODULE_DOMAIN: dict[str, str] = {
    "首页": "A.开机与回零",
    "加工页": "C.程序执行",
    "断点续跑": "D.断点续跑",
    "操控-坐标页": "B.运动控制",
    "操控-参数页": "B.运动控制",
    "刀库页": "L.刀库与RFID",
    "刀具页面": "L.刀库与RFID",
    "设置页": "J.机器参数与状态",
    "设置页-网络设置": "K.通信与协议",
    "设备信息": "J.机器参数与状态",
    "OTA固件更新": "I.OTA固件升级",
    "OTA软件更新": "I.OTA固件升级",
    "ota更新后参数继承": "I.OTA固件升级",
    "开机自检": "G.外设与自检",
    "安全模式": "F.安全模式与防护门",
    "M99循环指令程序": "C.程序执行",
    "老化测试": "N.稳定性与压力",
    "混合场景测试": "M.加工流程(E2E)",
    "重连机制": "K.通信与协议",
    "文件页-本地文件": "C.程序执行",
    "文件页-usb页面": "C.程序执行",
    "文件页-摄影": "M.加工流程(E2E)",
    "ui测试": "—",
    "语言": "—",
    "全流程加工测试": "M.加工流程(E2E)",
    "安全模式开——全流程加工测试（空刀）": "M.加工流程(E2E)",
    "安全模式关闭——全流程加工": "M.加工流程(E2E)",
    "真实加工": "M.加工流程(E2E)",
}

# 关键词兜底分类（按顺序匹配）
KEYWORD_DOMAINS: list[tuple[list[str], str]] = [
    (["OTA", "固件更新", "Ymodem", "Bootloader"], "I.OTA固件升级"),
    (["断点续跑", "断点恢复", "Resume", "Pause", "Stop", "暂停", "停止", "程序运行"], "C.程序执行"),
    (["回零", "$H", "Homing"], "A.开机与回零"),
    (["急停", "解锁", "$X", "E-Stop"], "E.急停与解锁"),
    (["安全模式", "防护门", "开门", "关门"], "F.安全模式与防护门"),
    (["刀库", "换刀", "RFID", "刀具", "$T", "T1", "T2"], "L.刀库与RFID"),
    (["探针", "M122", "M121", "对刀"], "G.外设与自检"),
    (["虎钳", "M241", "M242"], "G.外设与自检"),
    (["主轴", "M03", "M05", "转速", "夹头"], "G.外设与自检"),
    (["喷淋", "M7", "M8", "M9", "风扇", "照明", "真空", "吹渣", "排渣", "螺杆"], "G.外设与自检"),
    (["Alarm", "报警", "异常告警"], "H.报警与异常"),
    (["自检", "手轮", "变频器", "eeprom"], "G.外设与自检"),
    (["Gcode", "G-code", "加工", "分中", "Machining"], "M.加工流程(E2E)"),
    (["WiFi", "Access Code", "上位机", "PC", "Nestworks"], "K.通信与协议"),
    (["$$", "机器参数", "$N"], "J.机器参数与状态"),
    (["M99"], "C.程序执行"),
    (["老化", "72h", "12h", "稳定性"], "N.稳定性与压力"),
]

# 固件域 → CNC4 测试工具验证入口
DOMAIN_CNC4: dict[str, str] = {
    "A.开机与回零": "控制台/工具条：机械回零($H)；日志监控状态行",
    "B.运动控制": "控制台：G91点动；机器信息：坐标/状态行",
    "C.程序执行": "控制台/Gcode：导入校验、运行/暂停($BS)；日志",
    "D.断点续跑": "控制台：暂停/恢复；加工中断后 Resume 流程（配合小屏/PC）",
    "E.急停与解锁": "工具条：急停/解锁($X)；主控测试",
    "F.安全模式与防护门": "外设测试+稳定性；安全模式联调（小屏+固件）",
    "G.外设与自检": "外设测试/实时指令/单板测试/快速调试",
    "H.报警与异常": "日志+机器信息(MS/Alarm)；稳定性安全停机检测",
    "I.OTA固件升级": "OTA升级页；ota_test.db 记录",
    "J.机器参数与状态": "机器信息(0x3F)；机器参数($$)读写",
    "K.通信与协议": "主控测试：协议帧/CRC；日志实时监控",
    "L.刀库与RFID": "外设测试→刀库；$T/$A 回显；单板刀库轮询",
    "M.加工流程(E2E)": "PC+小屏联调；CNC4 辅助校验 Gcode/日志/外设",
    "N.稳定性与压力": "稳定性测试：预设场景+XYZ移动+Word导出",
    "O.主控协议专项": "主控测试：队列/实时序号、CRC、批量测试",
    "P.单板外设协议": "单板测试：MODBUS CRC 轮询帧",
    "—": "小屏 UI 专项（固件侧无直接项，可跳过或日志旁证）",
}

# 补充：CNC4 工具独有的固件专项（小屏用例未覆盖）
SUPPLEMENTAL_CASES: list[dict[str, str]] = [
    {
        "固件域": "O.主控协议专项",
        "功能模块": "主控协议帧",
        "测试项": "队列消息(0x01)组帧/CRC/收发",
        "优先级": "P0",
        "前置条件": "串口 115200/8N1 已连接",
        "测试步骤": "主控测试页生成帧→发送→解析响应；核对 CRC 与序号",
        "预期结果": "收发成功，CRC 正确，错误码有释义",
        "CNC4验证点": "主控测试",
        "来源": "CNC4工具专项",
    },
    {
        "固件域": "O.主控协议专项",
        "功能模块": "实时消息(0x04)",
        "测试项": "单字节实时指令逐条验证",
        "优先级": "P0",
        "前置条件": "已连接，实时消息序号正确",
        "测试步骤": "实时指令测试页按分组发送 0x04 载荷；对照外设响应",
        "预期结果": "各实时字节对应外设动作/状态与协议表一致",
        "CNC4验证点": "实时指令测试",
        "来源": "CNC4工具专项",
    },
    {
        "固件域": "J.机器参数与状态",
        "功能模块": "机器参数",
        "测试项": "$$ 查询与 $N= 写入",
        "优先级": "P0",
        "前置条件": "主控已连接且未 Alarm",
        "测试步骤": "机器参数页查询 $$；修改数值列写入；再次查询确认",
        "预期结果": "参数读写成功，与固件 echo 一致",
        "CNC4验证点": "机器参数",
        "来源": "CNC4工具专项",
    },
    {
        "固件域": "J.机器参数与状态",
        "功能模块": "机器信息",
        "测试项": "0x3F 与状态行/MS 位",
        "优先级": "P0",
        "前置条件": "已连接",
        "测试步骤": "机器信息页发送 0x3F；观察状态行分解与 MS 表",
        "预期结果": "字段解析正确，MS 位与设备状态一致",
        "CNC4验证点": "机器信息",
        "来源": "CNC4工具专项",
    },
    {
        "固件域": "G.外设与自检",
        "功能模块": "进给/主轴倍率",
        "测试项": "实时倍率 0xC0–0xCF / 0xD0–0xD7",
        "优先级": "P1",
        "前置条件": "加工或 G1 进给运动可用",
        "测试步骤": "外设→主轴控制：实时倍率按钮；G91 点动验证 F 变化",
        "预期结果": "倍率变化实时生效",
        "CNC4验证点": "外设测试→主轴控制",
        "来源": "CNC4工具专项",
    },
    {
        "固件域": "G.外设与自检",
        "功能模块": "虎钳",
        "测试项": "M241/M242 与 0xE4/0xE5",
        "优先级": "P1",
        "前置条件": "虎钳硬件就绪",
        "测试步骤": "外设→虎钳：队列 M 字与实时字节各测一遍",
        "预期结果": "夹紧/松开动作正确",
        "CNC4验证点": "外设测试→虎钳",
        "来源": "CNC4工具专项",
    },
    {
        "固件域": "P.单板外设协议",
        "功能模块": "单板直连",
        "测试项": "刀库/主轴末端/副控 MODBUS 轮询",
        "优先级": "P1",
        "前置条件": "单板测试串口/路由正确",
        "测试步骤": "单板测试各子页：组帧→自动轮询→解析",
        "预期结果": "CRC 正确，字段与硬件一致",
        "CNC4验证点": "单板测试",
        "来源": "CNC4工具专项",
    },
    {
        "固件域": "I.OTA固件升级",
        "功能模块": "Ymodem",
        "测试项": "APP/Bootloader 分区升级",
        "优先级": "P0",
        "前置条件": "OTA 流程文档与固件包就绪",
        "测试步骤": "OTA 页选择分区与 bin→传输→重启验证版本",
        "预期结果": "升级成功，版本号正确，参数继承（若适用）",
        "CNC4验证点": "OTA升级",
        "来源": "CNC4工具专项",
    },
    {
        "固件域": "N.稳定性与压力",
        "功能模块": "长时间压测",
        "测试项": "外设场景循环 + 安全停机",
        "优先级": "P1",
        "前置条件": "稳定性页配置命令列表",
        "测试步骤": "加载固件场景预设→定次数/定时运行→导出报告",
        "预期结果": "无异常停发；锁定/急停/断连时自动停止",
        "CNC4验证点": "稳定性测试",
        "来源": "CNC4工具专项",
    },
    {
        "固件域": "G.外设与自检",
        "功能模块": "快速调试",
        "测试项": "外设一键自检开/关序列",
        "优先级": "P2",
        "前置条件": "外设空闲",
        "测试步骤": "快速调试→一键自检；观察日志与外设状态",
        "预期结果": "开类指令后关类指令成对执行，无卡死",
        "CNC4验证点": "快速调试",
        "来源": "CNC4工具专项",
    },
]

XLSX_COLUMNS = [
    "序号",
    "用例编号",
    "固件域",
    "功能模块",
    "测试项",
    "优先级",
    "前置条件",
    "测试步骤",
    "预期结果",
    "CNC4验证点",
    "来源",
    "结果(P/F)",
    "测试人",
    "日期",
    "备注",
]
COL_WIDTHS = [6, 16, 14, 18, 24, 8, 22, 36, 28, 22, 16, 10, 10, 12, 16]

HEADER_FILL = PatternFill("solid", fgColor="4472C4")
P0_FILL = PatternFill("solid", fgColor="FCE4D6")
HEADER_FONT = Font(name="微软雅黑", bold=True, color="FFFFFF", size=11)
TITLE_FONT = Font(name="微软雅黑", bold=True, size=12)
BODY_FONT = Font(name="微软雅黑", size=10)
THIN = Side(style="thin", color="B4B4B4")
CELL_BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _cell_str(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    return re.sub(r"\s+\n", "\n", s)


def _first_line(s: str, n: int = 48) -> str:
    line = (s.split("\n")[0] if s else "").strip()
    return line[:n] + ("…" if len(line) > n else "")


def _classify_domain(module: str, test_item: str, steps: str) -> str:
    mod = module.strip()
    if mod in MODULE_DOMAIN:
        d = MODULE_DOMAIN[mod]
        if d != "—":
            return d
    blob = f"{mod} {test_item} {steps}"
    for keys, domain in KEYWORD_DOMAINS:
        if any(k in blob for k in keys):
            return domain
    if mod:
        return "M.加工流程(E2E)"
    return "—"


def _cnc4_for_domain(domain: str, module: str) -> str:
    base = DOMAIN_CNC4.get(domain, "日志/主控测试")
    if domain == "—":
        return "小屏 UI 为主；固件侧可用日志旁证"
    if "刀库" in module or "RFID" in module:
        return DOMAIN_CNC4["L.刀库与RFID"]
    return base


def _parse_case_rows(ws, source: str) -> list[dict[str, str]]:
    rows_iter = ws.iter_rows(values_only=True)
    header = [_cell_str(c) for c in next(rows_iter)]
    col = {name: i for i, name in enumerate(header) if name}

    def idx(*names: str) -> int | None:
        for n in names:
            if n in col:
                return col[n]
        return None

    i_id = idx("用例编号")
    i_mod = idx("功能/模块")
    i_item = idx("测试项")
    i_pri = idx("优先级")
    i_pre = idx("前置条件")
    i_step = idx("测试步骤")
    i_type = idx("测试类型/方法/维度")
    i_exp = idx("预期结果")
    if i_step is None or i_exp is None:
        return []

    cases: list[dict[str, str]] = []
    cur_mod = ""
    cur_item = ""
    for row in rows_iter:
        if not row or not any(row):
            continue
        cells = list(row)

        def get(i: int | None) -> str:
            if i is None or i >= len(cells):
                return ""
            return _cell_str(cells[i])

        raw_mod = get(i_mod)
        raw_item = get(i_item)
        if raw_mod:
            cur_mod = raw_mod.split("\n")[0].strip()
        if raw_item:
            cur_item = raw_item.strip()
        steps = get(i_step)
        expected = get(i_exp)
        if not steps and not expected and not cur_item:
            continue
        # 跳过说明行
        if "暂不测试" in (raw_item or "") or "alpha6功能未实现" in (raw_item or ""):
            continue
        if len(cur_mod) > 80 and not cur_item:
            cur_item = _first_line(cur_mod, 60)

        test_item = cur_item or _first_line(steps, 40) or "（见步骤）"
        domain = _classify_domain(cur_mod, test_item, steps)
        case_id = get(i_id) if i_id is not None else ""
        pri = get(i_pri) or "P2"
        if pri not in ("P0", "P1", "P2"):
            pri = "P2"

        cases.append(
            {
                "用例编号": case_id,
                "固件域": domain,
                "功能模块": cur_mod or "—",
                "测试项": test_item,
                "优先级": pri,
                "前置条件": get(i_pre),
                "测试步骤": steps,
                "预期结果": expected,
                "测试类型": get(i_type),
                "CNC4验证点": _cnc4_for_domain(domain, cur_mod),
                "来源": source,
            }
        )
    return cases


def _parse_bug_sheets(wb) -> list[dict[str, str]]:
    bugs: list[dict[str, str]] = []
    for name in wb.sheetnames:
        if not any(k in name for k in BUG_SHEET_KEYWORDS):
            continue
        ws = wb[name]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue
        header = [_cell_str(c) for c in rows[0]]
        try:
            i_desc = header.index("问题/复现步骤")
        except ValueError:
            for i, h in enumerate(header):
                if "复现" in h or h == "问题/复现步骤（固件1.1.8）":
                    i_desc = i
                    break
            else:
                continue
        i_sev = header.index("严重程度") if "严重程度" in header else None
        for row in rows[1:]:
            if not row or not row[i_desc]:
                continue
            desc = _cell_str(row[i_desc])
            if len(desc) < 4:
                continue
            sev = _cell_str(row[i_sev]) if i_sev is not None and i_sev < len(row) else ""
            pri = "P0" if sev in ("致命", "严重") else "P1" if sev == "一般" else "P2"
            domain = _classify_domain("", desc, desc)
            bugs.append(
                {
                    "用例编号": "",
                    "固件域": domain if domain != "—" else "H.报警与异常",
                    "功能模块": "历史缺陷回归",
                    "测试项": _first_line(desc, 50),
                    "优先级": pri,
                    "前置条件": f"参考 {name} 原场景",
                    "测试步骤": desc,
                    "预期结果": "问题已修复，不再复现",
                    "测试类型": "回归",
                    "CNC4验证点": _cnc4_for_domain(domain, desc),
                    "来源": f"回归·{name}",
                }
            )
    return bugs


def _dedupe_key(c: dict[str, str]) -> str:
    return "|".join(
        [
            c["固件域"],
            _first_line(c["功能模块"], 30),
            _first_line(c["测试项"], 40),
            _first_line(c["测试步骤"], 60),
        ]
    )


def build_firmware_full_cases(xlsx_path: str) -> list[dict[str, str]]:
    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    all_cases: list[dict[str, str]] = []

    for sheet in CASE_SHEETS:
        if sheet not in wb.sheetnames:
            continue
        all_cases.extend(_parse_case_rows(wb[sheet], sheet))

    all_cases.extend(_parse_bug_sheets(wb))
    wb.close()

    for s in SUPPLEMENTAL_CASES:
        all_cases.append({**s, "测试类型": "专项"})

    seen: set[str] = set()
    unique: list[dict[str, str]] = []
    for c in all_cases:
        if c["固件域"] == "—" and c["来源"] not in ("CNC4工具专项",):
            continue  # 纯 UI 小屏项不入固件全量表
        k = _dedupe_key(c)
        if k in seen:
            continue
        seen.add(k)
        unique.append(c)

    domain_order = list(DOMAIN_CNC4.keys())
    pri_order = {"P0": 0, "P1": 1, "P2": 2}

    def sort_key(c: dict[str, str]) -> tuple:
        d = c["固件域"]
        di = domain_order.index(d) if d in domain_order else 99
        return (di, pri_order.get(c["优先级"], 9), c["功能模块"], c["测试项"])

    unique.sort(key=sort_key)
    for i, c in enumerate(unique, start=1):
        c["序号"] = str(i)
        if not c.get("用例编号"):
            c["用例编号"] = f"FW-{i:04d}"
    return unique


def write_firmware_full_testcase_md(cases: list[dict[str, str]], output_path: str) -> str:
    by_domain: dict[str, list[dict[str, str]]] = defaultdict(list)
    for c in cases:
        by_domain[c["固件域"]].append(c)

    lines = [
        "# CNC4.0 固件全量测试用例",
        "",
        f"> **整理来源**：`cnc_lab小屏软件-测试用例20260601.xlsx`（小屏/全流程/6.13 等 sheet）+ CNC4 串口工具专项",
        f"> **生成日期**：{datetime.now():%Y-%m-%d}",
        f"> **用例总数**：{len(cases)} 条（已去重，已排除纯小屏 UI 项）",
        "",
        "## 1. 适用范围",
        "",
        "本文档面向 **主控及外设固件** 全量验证，由小屏软件测试用例按固件责任域重新归类，并补充 CNC4 串口测试工具可执行的协议/OTA/稳定性专项。",
        "",
        "**建议环境**：串口 115200/8N1；CNC4 测试工具连接主控；小屏/PC 联调项按 E2E 流程执行。",
        "",
        "## 2. 固件域说明",
        "",
        "| 固件域 | 说明 | CNC4 工具入口 |",
        "|--------|------|---------------|",
    ]
    for domain, hint in DOMAIN_CNC4.items():
        if domain == "—":
            continue
        desc = domain.split(".", 1)[-1] if "." in domain else domain
        lines.append(f"| {domain} | {desc} | {hint} |")

    lines.extend(["", "## 3. 统计", ""])
    lines.append("| 固件域 | P0 | P1 | P2 | 合计 |")
    lines.append("|--------|----|----|----|----|")
    for domain in sorted(by_domain.keys()):
        items = by_domain[domain]
        p0 = sum(1 for x in items if x["优先级"] == "P0")
        p1 = sum(1 for x in items if x["优先级"] == "P1")
        p2 = sum(1 for x in items if x["优先级"] == "P2")
        lines.append(f"| {domain} | {p0} | {p1} | {p2} | {len(items)} |")

    lines.extend(["", "## 4. 测试用例明细", ""])
    current_domain = ""
    for c in cases:
        if c["固件域"] != current_domain:
            current_domain = c["固件域"]
            lines.append(f"### {current_domain}")
            lines.append("")
        lines.append(f"#### {c['用例编号']} {c['测试项']}")
        lines.append("")
        lines.append("| 字段 | 内容 |")
        lines.append("|------|------|")
        for key in (
            "功能模块",
            "优先级",
            "前置条件",
            "测试步骤",
            "预期结果",
            "CNC4验证点",
            "来源",
        ):
            val = c.get(key, "").replace("\n", "<br>")
            lines.append(f"| **{key}** | {val} |")
        lines.append("")
        lines.append("---")
        lines.append("")

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return output_path


def write_firmware_full_testcase_xlsx(
    cases: list[dict[str, str]],
    output_path: str,
) -> str:
    wb = Workbook()
    ws = wb.active
    ws.title = "固件全量测试用例"

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(XLSX_COLUMNS))
    t = ws.cell(row=1, column=1)
    t.value = (
        f"CNC4.0 固件全量测试用例（共 {len(cases)} 条）"
        f"    生成：{datetime.now():%Y-%m-%d %H:%M}"
    )
    t.font = TITLE_FONT
    ws.row_dimensions[1].height = 28

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(XLSX_COLUMNS))
    n = ws.cell(row=2, column=1)
    n.value = (
        "来源：cnc_lab 小屏用例整理 + CNC4 工具专项。"
        " P0 阻塞发版。发版信息：固件版本____ 机台____ 测试人____ 日期____"
    )
    n.font = Font(name="微软雅黑", size=9, color="444444")
    n.alignment = WRAP
    ws.row_dimensions[2].height = 32

    hr = 3
    for col, name in enumerate(XLSX_COLUMNS, start=1):
        cell = ws.cell(row=hr, column=col, value=name)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = CELL_BORDER

    for idx, c in enumerate(cases, start=1):
        row = hr + idx
        values = [
            c.get("序号", idx),
            c.get("用例编号", ""),
            c.get("固件域", ""),
            c.get("功能模块", ""),
            c.get("测试项", ""),
            c.get("优先级", ""),
            c.get("前置条件", ""),
            c.get("测试步骤", ""),
            c.get("预期结果", ""),
            c.get("CNC4验证点", ""),
            c.get("来源", ""),
            "",
            "",
            "",
            c.get("测试类型", ""),
        ]
        for col, val in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col, value=val)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            cell.alignment = CENTER if col in (1, 2, 6, 12, 13, 14) else WRAP
            if c.get("优先级") == "P0" and col != 12:
                cell.fill = P0_FILL
        ws.row_dimensions[row].height = 52

    ws.freeze_panes = "A4"
    last = hr + len(cases)
    ws.auto_filter.ref = f"A{hr}:{get_column_letter(len(XLSX_COLUMNS))}{last}"
    for i, w in enumerate(COL_WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    _add_summary_sheet(wb, cases)
    wb.save(output_path)
    return output_path


def _add_summary_sheet(wb: Workbook, cases: list[dict[str, str]]) -> None:
    ws = wb.create_sheet("域统计")
    ws.append(["固件域", "P0", "P1", "P2", "合计"])
    by: dict[str, list] = defaultdict(list)
    for c in cases:
        by[c["固件域"]].append(c)
    for domain in sorted(by.keys()):
        items = by[domain]
        ws.append(
            [
                domain,
                sum(1 for x in items if x["优先级"] == "P0"),
                sum(1 for x in items if x["优先级"] == "P1"),
                sum(1 for x in items if x["优先级"] == "P2"),
                len(items),
            ]
        )
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, min_col=1, max_col=5):
        for cell in row:
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
    ws.column_dimensions["A"].width = 22
    for col in "BCDE":
        ws.column_dimensions[col].width = 8


def generate_firmware_full_testcases(
    lab_xlsx: str | None = None,
    md_out: str | None = None,
    xlsx_out: str | None = None,
) -> tuple[str, str, list[dict[str, str]]]:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    lab_xlsx = lab_xlsx or os.path.join(root, "cnc_lab小屏软件-测试用例20260601.xlsx")
    md_out = md_out or os.path.join(root, "固件全量测试用例.md")
    xlsx_out = xlsx_out or os.path.join(root, "固件全量测试用例.xlsx")

    if not os.path.isfile(lab_xlsx):
        raise FileNotFoundError(lab_xlsx)

    cases = build_firmware_full_cases(lab_xlsx)
    write_firmware_full_testcase_md(cases, md_out)
    write_firmware_full_testcase_xlsx(cases, xlsx_out)
    return md_out, xlsx_out, cases


if __name__ == "__main__":
    md, xlsx, cases = generate_firmware_full_testcases()
    print(md)
    print(xlsx)
    print(f"cases: {len(cases)}")
