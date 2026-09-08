# -*- coding: utf-8 -*-
"""生成《刀具半径补偿》测试用例 Excel（按功能模块/测试项/优先级模板）。"""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "刀具半径补偿_测试用例.xlsx"

# (功能模块, 测试项, 优先级, 前置条件, 测试步骤, 预期结果)
ROWS: list[tuple[str, str, str, str, str, str]] = [
    (
        "刀具半径补偿-基础逻辑",
        "G41 左补偿外轮廓顺铣建立",
        "P0",
        "已连接；G17/G90；刀号 D1 对应磨损/半径参数已配置（如 $246）；机床 Idle",
        "1. 发 G00 到进刀起点；\n2. 发 G41 G01 X_ Y_ D1 F_（直线段建立左补偿）；\n3. 沿外轮廓继续直线/圆弧加工；\n4. 观察刀心相对编程轮廓是否偏在前进方向左侧",
        "补偿在直线段成功建立；刀心轨迹相对名义轮廓左偏；无 Alarm；MS/日志无刀补相关错误",
    ),
    (
        "刀具半径补偿-基础逻辑",
        "G42 右补偿建立",
        "P1",
        "同左；平面 G17",
        "1. 直线段发 G42 G01 … D1；\n2. 走一段外/内轮廓；\n3. 对比同轨迹 G41 时刀心偏置方向",
        "刀心偏在前进方向右侧；与 G41 呈镜像关系；无报警",
    ),
    (
        "刀具半径补偿-基础逻辑",
        "G40 直线段取消补偿",
        "P0",
        "已处于 G41 或 G42 补偿中",
        "1. 在直线 G01 上发 G40 X_ Y_（或先 G01 再 G40）；\n2. 继续空走到安全点",
        "补偿取消；刀心回到编程轨迹；后续运动按名义坐标执行",
    ),
    (
        "刀具半径补偿-基础逻辑",
        "D 寄存器语义（本机：刀号→磨损量取负作半径）",
        "P0",
        "已知 1 号刀磨损量 W（$246）；CAM 已按名义半径编程",
        "1. 设置 $246=W；\n2. 执行 G41 … D1 外轮廓；\n3. 测量/对比刀心偏置量与方向",
        "固件读取 D1 对应磨损量，传入 TRC 的半径为 −W；偏置量级与方向符合「磨损取负」语义；改 $246 后无需改 G 代码即可改变偏置",
    ),
    (
        "刀具半径补偿-基础逻辑",
        "改刀只改参数不改 G 代码",
        "P1",
        "同一段外轮廓程序；先后两次不同磨损/半径参数",
        "1. $246=0.05 跑一遍并记录刀心/轮廓效果；\n2. 改为 $246=0.10 再跑同一 G 代码",
        "G 代码不变；偏置随参数变化；程序轮廓坐标无需重算",
    ),
    (
        "刀具半径补偿-语法校验(PC/小屏)",
        "开启补偿后第一运动为圆弧应拒绝",
        "P0",
        "控制台或小屏 G 代码校验入口可用",
        "1. 输入：G17 / G0 X0 Y0 / G41 D1 / G2 X10 Y0 I5 J0；\n2. 点「校验GCODE」或下发",
        "校验失败；提示开启补偿后的第一个运动不能是 G02/G03；不得建立补偿",
    ),
    (
        "刀具半径补偿-语法校验(PC/小屏)",
        "取消补偿后第一运动为圆弧应拒绝",
        "P0",
        "程序中已有合法 G41 直线建立与加工段",
        "1. 在 G40 后紧跟 G02/G03；\n2. 校验或下发",
        "校验/执行失败；提示取消补偿后的第一个运动不能是圆弧",
    ),
    (
        "刀具半径补偿-语法校验(PC/小屏)",
        "刀补中修改平面 G18/G19 应拒绝",
        "P0",
        "已 G41/G42 开启（仅支持 G17）",
        "1. 补偿中发 G18 或 G19；\n2. 校验",
        "报错：G41/G42 开启期间不能修改平面（当前仅支持 G17）",
    ),
    (
        "刀具半径补偿-语法校验(PC/小屏)",
        "G41/G42 开启必须带有效刀号 D",
        "P0",
        "无",
        "1. 输入 G41 X10 Y0（无 D）；\n2. 再测 G41 D6（超本机 1–5）",
        "无 D → 提示必须带有效刀号；D6 → 提示刀号无效（有效 D1–D5，对应 $246–$250）",
    ),
    (
        "刀具半径补偿-语法校验(PC/小屏)",
        "补偿中禁止直接切换左右刀补",
        "P0",
        "已 G41 开启并完成直线建立",
        "1. 直接发 G42 … D1；\n2. 对比：先 G40 再 G42",
        "直接 G41→G42 被拒；G41→G40→G42 合法通过",
    ),
    (
        "刀具半径补偿-语法校验(PC/小屏)",
        "合法程序：直线建立→轮廓→直线取消",
        "P0",
        "控制台校验可用",
        "1. 输入示例：G17 G90 / G0 X0 Y0 / G41 D1 X20 Y0 F1000 / Y50 / X50 / Y0 / X20 / G40 G01 X0 Y0；\n2. 校验",
        "校验通过；无 TRC 语法错误",
    ),
    (
        "刀具半径补偿-进退刀与安全",
        "建立补偿移动距离过小",
        "P1",
        "刀具有效补偿半径 |R| 已知；可构造建立段长度 < |R|",
        "1. 设置较大 |R|（或磨损参数）；\n2. 建立段位移故意小于 |R|；\n3. 执行",
        "固件报警或返回 TRC/业务错误；不允许带病进入轮廓切削",
    ),
    (
        "刀具半径补偿-进退刀与安全",
        "补偿中禁止大段 G00 跳跃",
        "P2",
        "已处于刀补模态",
        "1. 补偿中发大距离 G00 跨越工件；\n2. 观察轨迹与安全提示/互锁（若有）",
        "按产品定义：应告警/禁止或文档明确风险；不得静默导致撞料（以固件规格为准记录实测）",
    ),
    (
        "刀具半径补偿-进退刀与安全",
        "内轮廓补偿半径过大无法偏移",
        "P1",
        "内腔特征尺寸 < 2×|R|（或几何上无法求交）",
        "1. 对小内腔使用过大 |R| 的 G41/G42；\n2. 执行至内侧拐角",
        "报内侧无交点类错误（如 TRC_ERR_INSIDE_* 3110/3111/3112）；不产生过切轨迹",
    ),
    (
        "刀具半径补偿-外侧process_xyz",
        "预读齐全时 PROCESS_OK",
        "P0",
        "固件/单测可调 process_xyz；点序含前后点，n≤3 预读满足",
        "1. 构造直线折线点序，中间点 G41/G42；\n2. 调用 process_xyz",
        "返回 0（PROCESS_OK）；各点 done=1；输出 out_xy / path 有效",
    ),
    (
        "刀具半径补偿-外侧process_xyz",
        "刀补首点缺前点 PROCESS_ERR_NO_PREV",
        "P0",
        "可注入仅首点且为 G41/G42 的点序",
        "1. k==0 且 comp=G41/G42，无前一编程点；\n2. 调用 process_xyz",
        "返回 2001；process_err_string 可识别；不写错误刀心路径",
    ),
    (
        "刀具半径补偿-外侧process_xyz",
        "刀补末点缺后点 PROCESS_ERR_NO_NEXT",
        "P0",
        "末点仍为刀补模态且无后点",
        "1. k==n-1 且 G41/G42；\n2. 调用",
        "返回 2002",
    ),
    (
        "刀具半径补偿-外侧process_xyz",
        "非法入参 PROCESS_ERR_BAD_ARGUMENT",
        "P1",
        "可传空指针或 count≤0",
        "1. 空指针或 count≤0 调用 process_xyz",
        "返回 3302",
    ),
    (
        "刀具半径补偿-TRC核",
        "trc_step 成功 TRC_OK",
        "P0",
        "合法 LINE-LINE 钝角外侧；trc_params 缺省",
        "1. trc_params_init_default；\n2. 构造两段名义直线；\n3. trc_step",
        "返回 0；输出刀心段 path_count≥1；无错误码",
    ),
    (
        "刀具半径补偿-TRC核",
        "不支持段类型组合 TRC_ERR_INVALID_SEG_TYPE",
        "P1",
        "可构造非法 motion_type 组合",
        "1. 对 apply_obtuse_extend / corner_acute 传入不支持类型",
        "返回 3001",
    ),
    (
        "刀具半径补偿-TRC核",
        "内侧偏置线平行 TRC_ERR_INSIDE_PARALLEL",
        "P1",
        "内侧拐角使偏置线平行",
        "1. 构造内侧平行无交场景；\n2. trc_step",
        "返回 3110",
    ),
    (
        "刀具半径补偿-TRC核",
        "内侧线圆无交 TRC_ERR_INSIDE_LINE_CIRCLE",
        "P1",
        "LINE→ARC 内侧无有效交点",
        "1. 构造线圆内侧失效几何；\n2. trc_step",
        "返回 3111",
    ),
    (
        "刀具半径补偿-TRC核",
        "内侧圆圆无交 TRC_ERR_INSIDE_CIRCLE_CIRCLE",
        "P1",
        "ARC→ARC 内侧无有效交点",
        "1. 构造圆圆内侧失效；\n2. trc_step",
        "返回 3112",
    ),
    (
        "刀具半径补偿-TRC核",
        "钝角支撑线平行 TRC_ERR_OBTUSE_PARALLEL",
        "P2",
        "钝角延长/支撑线平行",
        "1. corner_obtuse 平行场景",
        "返回 3210",
    ),
    (
        "刀具半径补偿-TRC核",
        "钝角延长线无交 TRC_ERR_OBTUSE_NO_HIT",
        "P2",
        "钝角延长无线交",
        "1. corner_obtuse 无交场景",
        "返回 3211",
    ),
    (
        "刀具半径补偿-TRC核",
        "输出缓冲不足 TRC_ERR_OUTPUT_FULL",
        "P2",
        "可缩小 TRC_MAX_OUTPUT_SEGS 或构造超多输出段",
        "1. 使 path 写满缓冲",
        "返回 3301",
    ),
    (
        "刀具半径补偿-TRC核",
        "trc_step 非法入参 TRC_ERR_BAD_ARGUMENT",
        "P1",
        "空指针或容量非法",
        "1. 非法参数调用 trc_step",
        "返回 3302",
    ),
    (
        "刀具半径补偿-几何联调",
        "G41 直线折线钝角外侧延伸交接",
        "P0",
        "transition_mode=LINE；已知 R",
        "1. 直角/钝角外轮廓 G41；\n2. 对比刀心路径拐角为外侧延伸求交",
        "拐角外侧交接正确；不过切；path 连续",
    ),
    (
        "刀具半径补偿-几何联调",
        "锐角拐角 acute_factor×|R| 延伸",
        "P1",
        "锐角外轮廓；acute_factor 已知",
        "1. 锐角折线 G41；\n2. 量延伸长度与段数",
        "锐折行为符合 acute_factor×|R|；无自交过切",
    ),
    (
        "刀具半径补偿-几何联调",
        "钝角 ARC 过渡弧模式",
        "P1",
        "transition_mode=ARC",
        "1. 钝角外轮廓；\n2. 查输出 path 含 TRC_SEG_ARC 过渡",
        "过渡弧生成；刀心光滑过渡；半径与侧向一致",
    ),
    (
        "刀具半径补偿-几何联调",
        "同轨迹 G41/G42 镜像对称",
        "P1",
        "同一名义折线；|R| 相同",
        "1. 分别跑 G41、G42；\n2. 对比刀心相对名义中线",
        "左右偏置对称（镜像）；段结构一致",
    ),
    (
        "刀具半径补偿-几何联调",
        "直线→圆弧 / 圆弧→圆弧交接",
        "P1",
        "含 G01+G02/G03 的轮廓（建立/取消仍在直线）",
        "1. 合法进退后加工线弧交接；\n2. 记录成功或 3111/3112",
        "合法几何 path 连续；非法几何返回对应 INSIDE 错误码",
    ),
    (
        "刀具半径补偿-与长度补偿区分",
        "G43 长度补偿不影响 XY 半径偏置",
        "P2",
        "同时支持 G43 Hxx（若固件已实现）",
        "1. 设长度补偿后跑 G41 外轮廓；\n2. 对比仅改 H、不改 D 时 XY 刀心",
        "G43 只影响 Z；XY 半径偏置仍仅由 G41/G42+D/磨损参数决定",
    ),
    (
        "刀具半径补偿-工具侧回归",
        "控制台校验GCODE 接入 TRC 规则",
        "P0",
        "测试工具已编译运行；打开控制台",
        "1. 粘贴非法圆弧建立程序 → 校验；\n2. 粘贴合法直线建立程序 → 校验；\n3. 跑 scripts/selftest_trc_gcode_check.py",
        "非法失败并含 TRC_* 提示；合法通过；自测全部 PASS",
    ),
    (
        "刀具半径补偿-工具侧回归",
        "机器参数表含 $246–$250",
        "P1",
        "机器参数页可打开",
        "1. 打开机器参数；\n2. 确认 $246–$250 描述为 1–5 号刀半径/磨损补偿",
        "五项参数存在且文案正确；可读写下发",
    ),
]


def main() -> None:
    """写 Excel 并打印路径。"""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "刀具半径补偿测试用例"

    headers = ["功能模块", "测试项", "优先级", "前置条件", "测试步骤", "预期结果"]
    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(color="FFFFFF", bold=True, name="微软雅黑", size=11)
    thin = Border(
        left=Side(style="thin", color="B0B0B0"),
        right=Side(style="thin", color="B0B0B0"),
        top=Side(style="thin", color="B0B0B0"),
        bottom=Side(style="thin", color="B0B0B0"),
    )
    wrap = Alignment(wrap_text=True, vertical="top")
    p0_fill = PatternFill("solid", fgColor="FCE4D6")
    p1_fill = PatternFill("solid", fgColor="FFF2CC")
    p2_fill = PatternFill("solid", fgColor="E2EFDA")

    for col, h in enumerate(headers, 1):
        cell = ws.cell(1, col, h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = thin

    for r_i, row in enumerate(ROWS, 2):
        for c_i, val in enumerate(row, 1):
            cell = ws.cell(r_i, c_i, val)
            cell.alignment = wrap
            cell.border = thin
            cell.font = Font(name="微软雅黑", size=10)
        pri = row[2]
        fill = p0_fill if pri == "P0" else p1_fill if pri == "P1" else p2_fill
        ws.cell(r_i, 3).fill = fill
        ws.cell(r_i, 3).alignment = Alignment(horizontal="center", vertical="center")

    widths = [28, 36, 8, 36, 48, 42]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[1].height = 24
    for r in range(2, len(ROWS) + 2):
        ws.row_dimensions[r].height = 72
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:F{len(ROWS) + 1}"

    # 汇总 sheet
    ws2 = wb.create_sheet("用例统计")
    from collections import Counter

    by_mod = Counter(r[0] for r in ROWS)
    by_pri = Counter(r[2] for r in ROWS)
    ws2["A1"] = "统计项"
    ws2["B1"] = "数量"
    ws2["A1"].font = header_font
    ws2["A1"].fill = header_fill
    ws2["B1"].font = header_font
    ws2["B1"].fill = header_fill
    row = 2
    ws2.cell(row, 1, "用例总数")
    ws2.cell(row, 2, len(ROWS))
    row += 1
    for k in ("P0", "P1", "P2"):
        ws2.cell(row, 1, f"优先级 {k}")
        ws2.cell(row, 2, by_pri.get(k, 0))
        row += 1
    row += 1
    ws2.cell(row, 1, "按功能模块")
    ws2.cell(row, 1).font = Font(bold=True)
    row += 1
    for mod, n in by_mod.items():
        ws2.cell(row, 1, mod)
        ws2.cell(row, 2, n)
        row += 1
    ws2.column_dimensions["A"].width = 40
    ws2.column_dimensions["B"].width = 12

    # 示例对照（用户给的模板样例，便于格式对齐）
    ws3 = wb.create_sheet("模板样例对照")
    for col, h in enumerate(headers, 1):
        cell = ws3.cell(1, col, h)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = thin
    sample = (
        "急停+异常处理机制",
        "多异常共存处理顺序",
        "P1",
        "同时存在：主轴通信异常 + 零位偏差",
        "1. 查看日志；2. 尝试直接回零",
        "提示先处理主轴通信异常；无法直接回零",
    )
    for c_i, val in enumerate(sample, 1):
        cell = ws3.cell(2, c_i, val)
        cell.alignment = wrap
        cell.border = thin
    for i, w in enumerate(widths, 1):
        ws3.column_dimensions[get_column_letter(i)].width = w

    wb.save(OUT)
    print(f"wrote {OUT} ({len(ROWS)} cases)")


if __name__ == "__main__":
    main()
