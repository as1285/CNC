# -*- coding: utf-8 -*-
"""整理 485 串口/子模块通信丢包率测试用例并导出 Excel。

背景（CNC4TestTool）：
- 固件按"请求-应答计数"统计丢包：每路记 [loss_time, send_count, loss_count,
  loss_probability]，串口发 ``$PL`` 查询，共 7 路（poll_deal.h packetRecord）。
- 485 从机统计下标 = 从机 ID − 1（ID 仅 1..5）；下标 5/6 为副控 USART 与变频器
  UART4 Modbus，非 485 总线，用例中一并覆盖。
- 工具入口：
  * 手动查询：主界面指令区发送 $PL（快捷指令列表有模板）
  * 长时监控：主界面顶部工具栏「丢包率」开关（30s 轮询，关闭时写 log/ 汇总）
  * 自动判定：专项测试 → 一键自动化 →「子模块通信丢包率」
    （默认采样 5 次、间隔 2s；判定丢包率 ≤ 0 且采样极差 ≤ 0.01%）
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

COLUMNS = [
    "序号",
    "用例编号",
    "模块",
    "用例标题",
    "优先级",
    "前置条件",
    "测试步骤",
    "预期结果",
    "关联指令/验证点",
    "工具入口",
    "测试结果",
    "测试人员",
    "测试日期",
    "备注",
]

COL_WIDTHS = [6, 12, 16, 30, 8, 26, 38, 38, 28, 24, 10, 10, 12, 18]

HEADER_FILL = PatternFill("solid", fgColor="4472C4")
HEADER_FONT = Font(name="微软雅黑", bold=True, color="FFFFFF", size=11)
BODY_FONT = Font(name="微软雅黑", size=10)
TITLE_FONT = Font(name="微软雅黑", bold=True, size=12)
FAIL_FILL = PatternFill("solid", fgColor="FCE4D6")
PASS_FILL = PatternFill("solid", fgColor="C6EFCE")
P0_FILL = PatternFill("solid", fgColor="FFF2CC")
THIN = Side(style="thin", color="B4B4B4")
CELL_BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)

# ($PL 下标, RS485 ID, 通道对象, 通信链路)
PL_CHANNELS = (
    (0, "1", "刀库", "RS485"),
    (1, "2", "预留（固件未接）", "RS485"),
    (2, "3", "主轴末端板", "RS485"),
    (3, "4", "第四轴", "RS485"),
    (4, "5", "电动虎钳", "RS485"),
    (5, "—", "副控制器", "USART（副控通道）"),
    (6, "—", "变频器", "UART4 Modbus"),
)

# 工具入口简称
ENTRY_MANUAL = "主界面指令区手动发送 $PL（快捷指令有模板）"
ENTRY_MONITOR = "主界面顶部工具栏 →「丢包率」开关"
ENTRY_AUTO = "专项测试 → 一键自动化 →「子模块通信丢包率」"


def _case(
    module: str,
    title: str,
    priority: str,
    pre: str,
    steps: str,
    expect: str,
    cmd: str,
    entry: str,
    result: str = "",
    remark: str = "",
) -> dict[str, str]:
    return {
        "模块": module,
        "用例标题": title,
        "优先级": priority,
        "前置条件": pre,
        "测试步骤": steps,
        "预期结果": expect,
        "关联指令/验证点": cmd,
        "工具入口": entry,
        "测试结果": result,
        "备注": remark,
    }


def build_packet_loss_cases() -> list[dict[str, str]]:
    """构建 485/子模块通信丢包率全量用例。"""
    cases: list[dict[str, str]] = []

    # —— 基础查询（$PL 指令与数据格式）——
    cases.extend(
        [
            _case(
                "基础查询",
                "$PL 查询返回 7 路统计数据",
                "P0",
                "串口（或小屏 gRPC）已连接主控，设备待机",
                "1. 在指令区发送 $PL\n"
                "2. 查看回包行数与格式",
                "1. 回包共 7 行，每行为 [loss_time,send_count,loss_count,loss_probability]\n"
                "2. 行序对应下标 0..6（刀库/预留/主轴末端板/第四轴/电动虎钳/副控制器/变频器）\n"
                "3. 工具能解析并展示 7 路数据",
                "$PL；parse_pl_response 解析 7 路",
                ENTRY_MANUAL,
            ),
            _case(
                "基础查询",
                "$PL 上报丢包率与计数自洽",
                "P0",
                "已连接；任意通道有过通信（send_count>0）",
                "1. 发送 $PL 记录各行\n"
                "2. 对每行手工核算 loss_count / send_count\n"
                "3. 与上报的 loss_probability 比对",
                "1. 每路 loss_probability ≈ loss_count/send_count（固件 6 位小数，误差 ≤ 1e-4）\n"
                "2. 无 send=0 却 prob>0 的矛盾行",
                "loss_probability 与计数一致性（probability_ok）",
                ENTRY_MANUAL,
            ),
            _case(
                "基础查询",
                "485 通道映射验证（统计下标 = 从机 ID − 1）",
                "P1",
                "已连接；可单独驱动某一 485 从机（如刀库或第四轴）",
                "1. 记录 $PL 基线\n"
                "2. 仅执行换刀（或仅动第四轴）若干次\n"
                "3. 再查 $PL 对比各行 send_count 增量",
                "1. 仅对应下标行 send_count 明显增长（刀库=下标0，末端板=2，第四轴=3，虎钳=4）\n"
                "2. 其余通道增量符合其常规轮询节奏，无串行错位",
                "下标↔ID 映射与固件 rs485_stat_index 一致",
                ENTRY_MANUAL,
            ),
            _case(
                "基础查询",
                "连续查询计数单调不回退",
                "P1",
                "已连接，设备待机或轻载",
                "1. 间隔 2s 连续发送 $PL 共 5 次\n"
                "2. 逐路比较相邻两次 send_count / loss_count",
                "1. 各路 send_count 单调递增或持平，不出现回退\n"
                "2. loss_count 不减少；loss_time 仅在新增丢包时更新",
                "$PL 多次采样计数单调性",
                ENTRY_MANUAL,
            ),
        ]
    )

    # —— 空闲基线 ——
    cases.extend(
        [
            _case(
                "空闲基线",
                "待机空闲态基线丢包率为 0",
                "P0",
                "整机上电解锁后待机，无任何加工/手动动作",
                "1. 记录 $PL 基线\n"
                "2. 保持待机 10 分钟\n"
                "3. 再查 $PL，逐路对比",
                "1. 各活跃通道（send_count 有增长）loss_count 增量为 0\n"
                "2. 丢包率保持 0.000000\n"
                "3. 期间无通信类报警",
                "空闲基线：丢包率 = 0",
                ENTRY_MANUAL,
                remark="基线不为 0 时先排查线缆/终端电阻/从机供电，再测负载场景",
            ),
            _case(
                "空闲基线",
                "预留通道（ID=2）无通信计数",
                "P2",
                "整机未接 ID=2 从机（固件预留位）",
                "1. 待机与负载各查一次 $PL\n"
                "2. 查看下标 1（预留）行",
                "1. send_count 恒为 0，loss_count 为 0\n"
                "2. 不因其他通道通信而误计数",
                "预留位无发送计数",
                ENTRY_MANUAL,
            ),
        ]
    )

    # —— 负载场景 ——
    cases.extend(
        [
            _case(
                "负载场景",
                "主轴额定转速运行中丢包率",
                "P0",
                "已连接并解锁；主轴可运行",
                "1. 记录 $PL 基线\n"
                "2. 主轴升至额定转速运行 ≥5 分钟（含 2~3 次升降速）\n"
                "3. 停主轴后查 $PL 对比增量",
                "1. 变频器（下标6）与主轴末端板（下标2）send_count 明显增长\n"
                "2. 各路 loss_count 增量为 0，丢包率不上升\n"
                "3. 主轴动作正常无通信报警",
                "主轴负载下 $PL 增量比对",
                ENTRY_MANUAL,
                remark="变频干扰是 485 丢包高发源，重点观察升降速瞬间",
            ),
            _case(
                "负载场景",
                "三轴 G-code 加工中丢包率",
                "P0",
                "已连接并解锁；可跑三轴联动 G-code",
                "1. 记录基线并开启工具栏丢包率监控\n"
                "2. 运行三轴联动程序 ≥10 分钟\n"
                "3. 结束后关监控看汇总",
                "1. 运行全程各路丢包率保持 0\n"
                "2. 监控日志每 30s 一条且无 FAIL 采样异常增多\n"
                "3. 汇总文件判定「通信丢包表现稳定」",
                "运动负载 + 丢包率监控汇总",
                ENTRY_MONITOR,
            ),
            _case(
                "负载场景",
                "连续换刀中刀库通道丢包率",
                "P0",
                "已连接并解锁；刀库可用，刀具就位",
                "1. 记录 $PL 基线\n"
                "2. 连续执行 ≥10 次换刀（T1~T5 轮换）\n"
                "3. 查 $PL 对比刀库通道（下标0）",
                "1. 刀库 send_count 显著增长\n"
                "2. loss_count 增量为 0；换刀动作全部成功\n"
                "3. 换刀电机启停瞬间无丢包突增",
                "换刀高频通信下刀库通道稳定",
                ENTRY_MANUAL,
                remark="刀库是 485 通信最频繁的从机，本用例为 485 丢包核心场景",
            ),
            _case(
                "负载场景",
                "第四轴联动中丢包率",
                "P1",
                "已连接并解锁；第四轴已接入",
                "1. 记录基线\n"
                "2. 第四轴连续正反转/分度运动 ≥5 分钟\n"
                "3. 查 $PL 对比第四轴通道（下标3）",
                "1. 第四轴 send_count 增长、loss_count 增量为 0\n"
                "2. 运动过程无报警，位置正确",
                "第四轴通道负载稳定",
                ENTRY_MANUAL,
            ),
            _case(
                "负载场景",
                "电动虎钳反复夹松中丢包率",
                "P1",
                "已连接并解锁；电动虎钳已接入",
                "1. 记录基线\n"
                "2. 虎钳连续夹紧/松开 ≥20 次\n"
                "3. 查 $PL 对比虎钳通道（下标4）与副控通道（下标5）",
                "1. 对应通道 send_count 增长、loss_count 增量为 0\n"
                "2. 夹松动作到位，无超时重试类报警",
                "虎钳/副控通道负载稳定",
                ENTRY_MANUAL,
            ),
            _case(
                "负载场景",
                "全负载组合场景丢包率",
                "P1",
                "已连接并解锁；主轴/三轴/刀库/第四轴/虎钳/排渣均可用",
                "1. 开启丢包率监控\n"
                "2. 主轴运行 + G-code 联动 + 周期换刀 + 螺杆排渣同时进行 ≥15 分钟\n"
                "3. 结束后关监控看汇总",
                "1. 总线满负荷下各路丢包率仍为 0（或 ≤ 产品规格阈值）\n"
                "2. 无因总线拥塞导致的从机失联/报警",
                "多从机并发通信压力",
                ENTRY_MONITOR,
                remark="该场景最接近真实加工工况，建议纳入版本回归必测",
            ),
        ]
    )

    # —— 干扰与异常 ——
    cases.extend(
        [
            _case(
                "干扰与异常",
                "大功率电机反复启停瞬态干扰",
                "P1",
                "已连接并解锁；主轴与排渣螺杆可用",
                "1. 记录 $PL 基线\n"
                "2. 主轴/螺杆各反复启停 ≥20 次（间隔 3~5s）\n"
                "3. 每 5 次查一次 $PL 观察 loss_count",
                "1. 启停瞬间各路 loss_count 无突增\n"
                "2. 若出现个别丢包，固件重发后功能不受影响，且丢包率远低于规格阈值\n"
                "3. loss_time 可用于定位丢包发生时刻",
                "瞬态干扰下 loss_count/loss_time",
                ENTRY_MANUAL,
                remark="丢包多发于电机启停瞬间；有条件可加示波器观察总线波形",
            ),
            _case(
                "干扰与异常",
                "断开单路 485 从机后计数隔离性",
                "P0",
                "已连接；选一路从机（建议刀库）可安全断开通信线",
                "1. 记录 $PL 基线\n"
                "2. 断开刀库 485 通信线，触发对其轮询/动作 ≥1 分钟\n"
                "3. 查 $PL 对比各路",
                "1. 刀库通道 loss_count/丢包率明显增长，loss_time 更新\n"
                "2. 其余通道丢包率不受影响（故障隔离）\n"
                "3. 界面/固件有对应从机失联提示",
                "单路断线仅本通道计损",
                ENTRY_MANUAL,
                result="",
                remark="断线操作需断电或确保安全后进行",
            ),
            _case(
                "干扰与异常",
                "恢复接线后丢包停止增长",
                "P1",
                "紧接上一用例，从机线缆已恢复",
                "1. 恢复接线并确认从机上电\n"
                "2. 正常轮询/动作 ≥2 分钟\n"
                "3. 连续查 $PL 观察该通道",
                "1. loss_count 不再增长，send_count 持续增长\n"
                "2. 丢包率随发送数增加而稀释下降\n"
                "3. 从机功能恢复正常",
                "恢复后计数收敛",
                ENTRY_MANUAL,
            ),
            _case(
                "干扰与异常",
                "线缆质量对照实验（终端电阻/长线/干扰源）",
                "P2",
                "具备可替换的 485 线缆与实验环境",
                "1. 分别在：正常线缆 / 去掉终端电阻 / 加长线缆 / 贴近变频器走线 条件下\n"
                "2. 各跑相同负载脚本 ≥10 分钟并记录 $PL",
                "1. 正常条件丢包率为 0 作为对照\n"
                "2. 劣化条件若丢包率上升，可定位敏感环节并归档数据\n"
                "3. 为布线/接地规范提供依据",
                "环境变量对照下的丢包率数据",
                ENTRY_MANUAL,
                remark="实验性用例，不作为版本判定项",
            ),
        ]
    )

    # —— 长时间稳定性 ——
    cases.extend(
        [
            _case(
                "长时稳定",
                "工具栏丢包率监控 ≥2h 老化",
                "P0",
                "已连接；可长时间运行老化脚本（限位老化/G-code 循环等）",
                "1. 点工具栏「丢包率:关」开启监控（变为 丢包率:开）\n"
                "2. 跑老化脚本 ≥2 小时\n"
                "3. 结束后再点一次关闭监控，查看 log/packet_loss_monitor_*.txt",
                "1. 监控期间每 30s 一条日志，采样成功率正常（少量 FAIL 可接受）\n"
                "2. 汇总中各路「最大丢包率」为 0（或 ≤ 产品规格阈值）\n"
                "3. 汇总判定无「存在丢包的通道」告警",
                "$PL 30s 轮询 + 汇总文件判定",
                ENTRY_MONITOR,
                remark="老化时长可按版本要求扩展到 8h/24h",
            ),
            _case(
                "长时稳定",
                "一键自动化「子模块通信丢包率」判定 PASS",
                "P0",
                "已连接；专项测试 → 一键自动化页可用",
                "1. 勾选「子模块通信丢包率」（默认采样 5 次、间隔 2s）\n"
                "2. 开始执行并查看日志",
                "1. 每次采样解析 7 路（不足自动重试）\n"
                "2. 活跃通道丢包率 ≤ 0，多次采样极差 ≤ 0.01%\n"
                "3. 用例整体判定 PASS，报告含各路数据",
                "run_packet_loss_stability(sample_count=5, interval=2)",
                ENTRY_AUTO,
            ),
            _case(
                "长时稳定",
                "断电重启后统计计数复位",
                "P1",
                "设备已有历史 $PL 计数（send_count>0）",
                "1. 记录当前 $PL\n"
                "2. 主控断电重启并重新连接\n"
                "3. 立即查 $PL",
                "1. 各路 send_count/loss_count 从 0 重新累计\n"
                "2. loss_time 相对新统计起点计时\n"
                "3. 重启后短时间内计数随轮询恢复增长",
                "重启后 packet_record_obj 复位",
                ENTRY_MANUAL,
            ),
        ]
    )

    # —— 工具功能 ——
    cases.extend(
        [
            _case(
                "工具功能",
                "未连接设备时开启监控给出提示",
                "P2",
                "工具已启动但未连接任何设备",
                "1. 直接点击工具栏「丢包率:关」",
                "1. 弹出「请先连接设备再开启丢包率监控」提示\n"
                "2. 按钮保持「丢包率:关」，不启动后台线程",
                "未连接防护",
                ENTRY_MONITOR,
            ),
            _case(
                "工具功能",
                "监控开关状态与日志/汇总文件生成",
                "P1",
                "已连接设备",
                "1. 开启监控，等待 ≥2 个采样周期（约 1 分钟）\n"
                "2. 关闭监控\n"
                "3. 检查主日志与 log/ 目录",
                "1. 开启后按钮变「丢包率:开」，主日志每 30s 出现 [丢包率监控] OK/FAIL 行\n"
                "2. 关闭后生成 packet_loss_monitor_时间戳.txt，弹窗提示保存路径\n"
                "3. 汇总含采样次数、各路最大/末次丢包率与结论",
                "PacketLossMonitor start/stop 与落盘",
                ENTRY_MONITOR,
            ),
            _case(
                "工具功能",
                "$PL 回包与状态轮询冲突时自动重试",
                "P2",
                "已连接；后台状态轮询（?）正常运行",
                "1. 在自动化页执行「子模块通信丢包率」\n"
                "2. 观察日志中是否出现「仅解析到 N 路…重试」字样",
                "1. 单次读不全时自动重试（最多 5 次），最终解析满 7 路\n"
                "2. 执行该项时状态轮询自动暂停，结束后恢复\n"
                "3. 不因偶发冲突误判 FAIL",
                "_fetch_pl 重试 + _PAUSE_STATUS_POLL_ITEMS",
                ENTRY_AUTO,
            ),
        ]
    )

    return cases


def write_packet_loss_testcase_xlsx(output_path: str | None = None) -> str:
    """导出 485/子模块通信丢包率测试用例 Excel，返回文件路径。"""
    cases = build_packet_loss_cases()
    if output_path is None:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        output_path = os.path.join(
            root, f"485丢包率测试用例_{datetime.now():%Y%m%d}.xlsx"
        )

    wb = Workbook()
    ws = wb.active
    ws.title = "丢包率测试用例"

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(COLUMNS))
    title = ws.cell(row=1, column=1)
    title.value = (
        f"CNC4 485串口/子模块通信丢包率测试用例（共 {len(cases)} 条）"
        f"    生成：{datetime.now():%Y-%m-%d %H:%M}"
        "    依据：固件 $PL 统计 + 工具丢包率监控/自动化用例"
    )
    title.font = TITLE_FONT
    title.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 36

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(COLUMNS))
    note = ws.cell(row=2, column=1)
    note.value = (
        "原理：485 主从半双工，丢包率 = loss_count/send_count（请求超时或校验失败计损）。"
        "查询指令 $PL 返回 7 路 [loss_time,send,loss,prob]；485 统计下标 = 从机 ID−1。"
        "默认判定：活跃通道丢包率 ≤ 0，采样极差 ≤ 0.01%（自动化用例默认阈值）；"
        "产品规格另有阈值时以规格为准。P0 失败阻塞版本。"
    )
    note.font = Font(name="微软雅黑", size=9)
    note.alignment = WRAP
    ws.row_dimensions[2].height = 48

    header_row = 3
    for col, name in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=header_row, column=col, value=name)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = CELL_BORDER

    # 通道对照表 sheet
    ref = wb.create_sheet("通道对照表", 1)
    ref_headers = ["$PL 下标", "RS485 ID", "通道对象", "通信链路"]
    for col, name in enumerate(ref_headers, start=1):
        cell = ref.cell(row=1, column=col, value=name)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = CELL_BORDER
    for r, row in enumerate(PL_CHANNELS, start=2):
        for c, val in enumerate(row, start=1):
            cell = ref.cell(row=r, column=c, value=val)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            cell.alignment = CENTER
    for i, w in enumerate([10, 10, 20, 20], start=1):
        ref.column_dimensions[get_column_letter(i)].width = w
    ref.cell(row=10, column=1, value="说明").font = Font(name="微软雅黑", bold=True)
    ref.merge_cells("A11:D15")
    ref["A11"] = (
        "每行字段：[loss_time, send_count, loss_count, loss_probability]。"
        "loss_time=最近一次丢包相对统计起点的 tick(ms)；send_count 含重发计数；"
        "loss_probability=loss/send（固件 6 位小数）。"
        "下标 1（ID=2）为固件预留位，正常整机 send_count 恒 0。"
        "下标 5/6 非 485 总线，但同属 $PL 统计，测试时一并核对。"
    )
    ref["A11"].alignment = WRAP
    ref["A11"].font = BODY_FONT

    for idx, case in enumerate(cases, start=1):
        row = header_row + idx
        cid = f"PL-{idx:03d}"
        values: list[Any] = [
            idx,
            cid,
            case["模块"],
            case["用例标题"],
            case["优先级"],
            case["前置条件"],
            case["测试步骤"],
            case["预期结果"],
            case["关联指令/验证点"],
            case["工具入口"],
            case.get("测试结果", ""),
            "",
            "",
            case.get("备注", ""),
        ]
        for col, val in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col, value=val)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            if col in (1, 2, 5, 11, 12, 13):
                cell.alignment = CENTER
            else:
                cell.alignment = WRAP
            if col == 5 and str(val).upper() == "P0":
                cell.fill = P0_FILL
            if col == 11:
                low = str(val).strip().lower()
                if low == "fail":
                    cell.fill = FAIL_FILL
                elif low == "pass":
                    cell.fill = PASS_FILL
        ws.row_dimensions[row].height = 84

    for i, w in enumerate(COL_WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    ws.freeze_panes = "A4"
    last = header_row + len(cases)
    ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(COLUMNS))}{last}"

    # 覆盖矩阵 sheet
    cov = wb.create_sheet("覆盖矩阵", 2)
    cov_headers = ["覆盖维度", "覆盖内容", "用例编号范围/说明"]
    for col, name in enumerate(cov_headers, start=1):
        cell = cov.cell(row=1, column=col, value=name)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.border = CELL_BORDER
    matrix = [
        ("基础查询", "$PL 格式、计数自洽、通道映射、单调性", "PL-001 ~ PL-004"),
        ("空闲基线", "待机零丢包基线、预留通道无计数", "PL-005 ~ PL-006"),
        (
            "负载场景",
            "主轴/三轴/换刀/第四轴/虎钳/全负载组合下丢包率",
            "PL-007 ~ PL-012",
        ),
        (
            "干扰与异常",
            "电机启停瞬态、断线隔离、恢复收敛、线缆对照实验",
            "PL-013 ~ PL-016",
        ),
        ("长时稳定", "监控老化 ≥2h、自动化判定、重启复位", "PL-017 ~ PL-019"),
        ("工具功能", "未连接防护、监控开关落盘、$PL 冲突重试", "PL-020 ~ PL-022"),
    ]
    for r, row in enumerate(matrix, start=2):
        for c, val in enumerate(row, start=1):
            cell = cov.cell(row=r, column=c, value=val)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            cell.alignment = WRAP
    cov.column_dimensions["A"].width = 14
    cov.column_dimensions["B"].width = 52
    cov.column_dimensions["C"].width = 24

    wb.save(output_path)
    return output_path


if __name__ == "__main__":
    path = write_packet_loss_testcase_xlsx()
    print(path)
    print(f"cases={len(build_packet_loss_cases())}")
