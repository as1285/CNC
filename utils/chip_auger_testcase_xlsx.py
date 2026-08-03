# -*- coding: utf-8 -*-
"""整理排渣螺杆（Chip Auger）全量测试用例并导出 Excel。

指令对照（CNC4TestTool）：
- 队列启停：前 M128.xxx/M129；左 M130.xxx/M131；右 M132.xxx/M133（xxx=000~100 速度%）
- 队列方向：前 M235/M236；左 M237/M238；右 M239/M240（正/反）
- 实时启停：前 0xBB/0xBC；左 0xBD/0xBE；右 0xBF/0xA0
- 实时方向：前 0xDC/0xDD；左 0xDE/0xDF；右 0xE0/0xE3
- 状态反馈（用例中写通俗文案，不写 MS 代号）：
  前/左/右螺杆开关状态（关 / 正转 / 反转）；电机是否异常；排渣门开闭；排渣管道是否接好
- 工具入口：外设测试→副控制器；生产测试→整机→排渣系统；一键自动化→排渣螺杆自动测试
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

COL_WIDTHS = [6, 12, 14, 28, 8, 24, 36, 36, 28, 22, 10, 10, 12, 16]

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

# (name, open_m, close_m, fwd_m, rev_m, rt_on, rt_off, rt_fwd, rt_rev, sw_bit, st_bit)
SCREWS = (
    ("前螺杆", "M128", "M129", "M235", "M236", "0xBB", "0xBC", "0xDC", "0xDD", "FSW", "FSS"),
    ("左螺杆", "M130", "M131", "M237", "M238", "0xBD", "0xBE", "0xDE", "0xDF", "LSW", "LSS"),
    ("右螺杆", "M132", "M133", "M239", "M240", "0xBF", "0xA0", "0xE0", "0xE3", "RSW", "RSS"),
)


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


def build_chip_auger_cases() -> list[dict[str, str]]:
    """构建全量排渣螺杆用例（含既有急停/安全模式用例 + 工具指令覆盖）。"""
    cases: list[dict[str, str]] = []
    peri = "外设测试 → 副控制器"
    slag = "生产测试 → 整机 → 排渣系统"
    auto = "专项测试 → 一键自动化 → 排渣螺杆自动测试"
    status_ui = "机器 → 机器信息 / 机器状态弹窗（看螺杆开关与异常提示）"

    # —— 用户给定用例（保留原结果）——
    cases.extend(
        [
            _case(
                "排渣螺杆 Chip Auger",
                "反向旋转开启时触发急停，螺杆立即停止",
                "P1",
                "机器正常待机；螺杆已设为反转并开启",
                "1. 点击软件/物理急停按钮\n2. 观察螺杆动作与界面状态",
                "1. 螺杆立即停止反向旋转\n"
                "2. “Reverse Rotation”/反转状态自动切换为 Off/关\n"
                "3. 遵循急停逻辑，解除后需手动恢复",
                "急停；反转相关指令；界面显示螺杆开关为「关」",
                "工具栏急停 + 外设/整机排渣页",
                "fail",
                "来源：既有用例；需复测确认",
            ),
            _case(
                "排渣螺杆 Chip Auger",
                "急停触发时，螺杆立即停止",
                "P1",
                "螺杆开启后（正转或反转运行中）",
                "1. 点击软件急停按钮",
                "1. 螺杆立即停止转动\n2. 按钮/开关状态更新为 Off\n3. 设备进入锁定状态",
                "急停；关闭指令；锁定后需手动解锁",
                "工具栏急停",
                "pass",
                "来源：既有用例",
            ),
            _case(
                "排渣螺杆 Chip Auger",
                "触发急停的警报，自动停止螺杆并弹窗警示",
                "P1",
                "可自动触发急停的报警场景",
                "1. 制造/等待自动急停报警\n2. 观察螺杆动作与界面弹窗",
                "1. 系统自动触发急停，螺杆立即停止\n"
                "2. 弹出警示窗口，提示具体警报信息\n"
                "3. 用户确认后方可关闭弹窗",
                "急停报警链路；界面显示螺杆已关闭；弹窗文案正确",
                "主界面弹窗 / 日志",
                "pass",
                "来源：既有用例",
            ),
            _case(
                "排渣螺杆 Chip Auger",
                "解除急停后，可手动重新操控螺杆",
                "P1",
                "机器解锁后，待机状态",
                "1. 解除急停并解锁\n2. 手动点击开启螺杆",
                "1. 解除急停后螺杆不会自动重启\n2. 需手动点击开启，螺杆才恢复运行",
                "解锁后手动开：M128.100/M130.100/M132.100（或先选方向再开）",
                "工具栏解锁 + 排渣页",
                "pass",
                "来源：既有用例",
            ),
            _case(
                "安全模式",
                "加工中开门-螺杆控制（安全模式OFF）",
                "P1",
                "安全模式关闭，加工中，防护门开启",
                "1. 尝试停止螺杆\n2. 尝试开启螺杆",
                "1. 可手动停止螺杆\n2. 停止后，需长按才能再次开启螺杆",
                "安全模式关；防护门开；螺杆启停可操作",
                "工具栏安全模式 + 排渣页",
                "pass",
                "来源：既有用例；长按策略以小屏/上位机为准",
            ),
            _case(
                "安全模式",
                "待机关门-螺杆控制单次开关（安全模式ON）",
                "P1",
                "安全模式开启，防护门关闭",
                "1. 点击螺杆开关（开/关）",
                "1. 螺杆可正常单次点击开启和关闭",
                "安全模式开；防护门关；启停指令正常",
                "工具栏安全模式 + 排渣页",
                "pass",
                "来源：既有用例",
            ),
            _case(
                "安全模式",
                "待机开门-螺杆控制禁用（安全模式ON）",
                "P1",
                "安全模式开启，防护门开启",
                "1. 尝试点击螺杆开关",
                "1. 螺杆控制按钮禁用，无法开启螺杆",
                "安全模式开；防护门开；开指令应被拒或按钮灰显",
                "小屏/上位机界面 + 本工具发令对照",
                "pass",
                "来源：既有用例",
            ),
        ]
    )

    # —— 基础指令：三路 × 队列启停/速度/方向/实时 ——
    for name, open_m, close_m, fwd_m, rev_m, rt_on, rt_off, rt_fwd, rt_rev, sw, st in SCREWS:
        cases.extend(
            [
                _case(
                    "基础功能-队列启停",
                    f"{name}队列开启（速度100%）",
                    "P0",
                    "机器解锁待机；建议先设方向为正转",
                    f"1. 发送正转指令 {fwd_m}\n2. 发送开启指令 {open_m}.100\n"
                    f"3. 看螺杆是否正转，并在机器状态里看「{name}开关」",
                    f"1. {name}启动并正向旋转\n"
                    f"2. 界面显示{name}为「正转」\n"
                    f"3. 界面显示{name}电机状态为「正常」",
                    f"{fwd_m} → {open_m}.100；界面：{name}正转且无异常",
                    peri,
                ),
                _case(
                    "基础功能-队列启停",
                    f"{name}队列关闭",
                    "P0",
                    f"{name}已开启运行",
                    f"1. 发送关闭指令 {close_m}\n2. 看螺杆是否停下，界面「{name}开关」是否为关",
                    f"1. {name}立即停止\n2. 界面显示{name}为「关」",
                    f"{close_m}；界面：{name}关闭",
                    peri,
                ),
                _case(
                    "基础功能-速度",
                    f"{name}速度档位 0/50/100%",
                    "P1",
                    "机器解锁待机；已设正转",
                    f"1. 依次发送 {open_m}.000 / {open_m}.050 / {open_m}.100\n"
                    f"2. 每档听转速、看排渣效果后发送 {close_m} 关闭",
                    "1. 速度随设定变化（0% 几乎不转或微动）\n"
                    "2. 无异常报警；界面显示的开关方向与实际一致",
                    f"{open_m}.xxx（000~100）；{close_m}",
                    peri,
                    remark="速度观感依赖机械负载，以现场判定为准",
                ),
                _case(
                    "基础功能-方向",
                    f"{name}正转/反转切换（先停后切）",
                    "P0",
                    f"{name}已停止",
                    f"1. {fwd_m} → {open_m}.100，确认正转\n"
                    f"2. {close_m} 停止\n"
                    f"3. {rev_m} → {open_m}.100，确认反转\n"
                    f"4. {close_m}",
                    f"1. 正转时界面显示{name}为「正转」\n"
                    f"2. 反转时界面显示{name}为「反转」\n"
                    f"3. 切换前必须先停止，无堵转/报警",
                    f"{fwd_m}/{rev_m}/{open_m}.100/{close_m}；界面方向显示",
                    f"{peri}；{slag}",
                    remark="整机页提示：切换正反转前请先停止",
                ),
                _case(
                    "基础功能-实时指令",
                    f"{name}实时通道启停与方向",
                    "P1",
                    "机器解锁待机",
                    f"1. 用实时按钮发正转/反转\n"
                    f"2. 用实时按钮开、关\n"
                    f"3. 与队列指令对照，看动作和界面显示是否一致",
                    "1. 实时指令立即生效\n2. 启停/方向与队列指令效果一致\n"
                    "3. 界面开关状态显示正确",
                    f"实时开/关/正/反（{rt_on}/{rt_off}/{rt_fwd}/{rt_rev}）",
                    peri,
                ),
                _case(
                    "状态反馈",
                    f"{name}电机异常提示",
                    "P1",
                    "可制造/模拟螺杆电机异常（或查历史报警机）",
                    f"1. 诱发 {name} 异常或等待异常出现\n"
                    f"2. 在机器状态/界面查看{name}电机是否报异常",
                    f"1. 界面显示{name}电机「异常」\n"
                    f"2. 有对应提示；螺杆应停转或无法再开启",
                    f"界面：{name}电机异常；开关状态联动",
                    status_ui,
                ),
            ]
        )

    # —— 操作规范 / 整机页 ——
    cases.extend(
        [
            _case(
                "操作规范",
                "运行中直接改方向应先停止（防堵转）",
                "P0",
                "任一路螺杆正转运行中",
                "1. 不发送关码，直接发反转方向码并继续开\n2. 对比：先关再反转再开",
                "1. 推荐流程：先停→改方向→再开\n2. 违规操作不应损坏设备；若固件拒收应有提示",
                "M235~M240 + M128/M130/M132；整机页危险提示",
                slag,
            ),
            _case(
                "操作规范",
                "整机页「开(方向+60s停)」超时自动停",
                "P1",
                "生产测试→整机→排渣系统",
                "1. 选择正转，点「开(方向+60s停)」\n2. 等待约 60s，不手动点停",
                "1. 螺杆按所选方向启动\n2. 约 60s 后自动发送关码停止",
                "方向码 + 开码；定时器后发 M129/M131/M133",
                slag,
            ),
            _case(
                "操作规范",
                "整机页「开(方向+启停码)」与手动停",
                "P1",
                "生产测试→整机→排渣系统",
                "1. 点「开(方向+启停码)」\n2. 点「停」",
                "1. 方向码与开码依次下发，螺杆运行\n2. 点停后立即停止",
                "前：M235/M236+M128.100/M129；左/右类推",
                slag,
            ),
            _case(
                "组合测试",
                "三路螺杆同时开启与关闭",
                "P1",
                "机器解锁待机",
                "1. 三路均设正转后依次/同时开\n2. 观察电流/噪音/排渣\n3. 全部关闭",
                "1. 三路可同时运行且互不抢占错误状态\n2. 关闭后界面显示三路螺杆均为「关」",
                "M128.100/M130.100/M132.100 与对应关码",
                peri,
            ),
            _case(
                "组合测试",
                "一键自动化「排渣螺杆自动测试」序列",
                "P1",
                "已连接；专项测试→一键自动化",
                "1. 勾选「排渣螺杆自动测试」并开始\n2. 观察日志中的场景段落",
                "1. 按综合套件执行：基础启停→规范换向→速度阶梯→三路并发→实时→队列+实时\n"
                "2. 每段末三路关停；默认 1 轮，无通信失败；结束有完成日志",
                "build_chip_auger_steps(full_suite)",
                auto,
            ),
            _case(
                "组合测试",
                "外设页螺杆多场景自动测试",
                "P2",
                "外设测试→副控制器→螺杆自动测试",
                "1. 分别选场景：规范换向 / 速度阶梯 / 三路并发 / 实时 / 综合套件\n"
                "2. 勾选螺杆、设间隔与次数后开始；中途停止一次",
                "1. 各场景按说明发令，界面与动作一致\n2. 停止后不再继续发令",
                "副控制器多场景；开速度取页面速度%（速度阶梯为 0/50/100）",
                peri,
            ),
            _case(
                "堵转保护",
                "模拟恢复序列（停→反转3s→正转×3→停机）",
                "P0",
                "机器解锁待机；外设测试→副控制器→堵转保护自动测试",
                "1. 模式选「模拟恢复序列」，勾选前/左/右\n2. 开始并观察日志时序",
                "1. 每路按：停止→反转约3s→再正转，循环3次后关停\n"
                "2. 结束判定 PASS；界面开关为「关」",
                "左/右：600/500Hz·20s；前：1300/1000Hz·35s（规格对照）",
                peri,
            ),
            _case(
                "堵转保护",
                "实机观察：周期内恢复后排屑或三次后堵转停机",
                "P0",
                "机器解锁；可人为制造堵转（降频至阈值以下）",
                "1. 模式选「实机观察保护」，勾选待测螺杆\n"
                "2. 开始后人为堵转；观察是否自动反转再正转\n"
                "3. 对照检测周期（左/右20s，前35s）",
                "1. 触发后：停止→反转约3s→正转；周期内最多3次\n"
                "2. 仍低速则停机判定堵转；否则恢复正转排屑\n"
                "3. 工具统计恢复次数并给出 PASS_STALL / PASS_RECOVERED",
                "实机观察；MS 开关正转/反转/关",
                peri,
            ),
            _case(
                "堵转保护",
                "一键自动化「排渣螺杆堵转保护」",
                "P1",
                "专项测试→一键自动化",
                "1. 勾选「排渣螺杆堵转保护」并开始\n2. 查看堵转日志与结果",
                "1. 三路依次跑模拟恢复序列\n2. 结果为 OK（或中途 STOPPED）",
                "排渣螺杆堵转保护 / _ChipStallRunner",
                auto,
            ),
        ]
    )

    # —— 急停补充 ——
    cases.extend(
        [
            _case(
                "急停与锁定",
                "正转运行中物理急停",
                "P0",
                "任一螺杆正转运行",
                "1. 按下物理急停\n2. 观察螺杆与锁定状态",
                "1. 螺杆立即停\n2. 设备锁定；界面急停/锁定指示正确\n3. 恢复后需解锁且螺杆不自动重启",
                "物理急停；界面显示螺杆关闭；手动解锁",
                "机床急停钮 + 工具栏状态",
            ),
            _case(
                "急停与锁定",
                "三路同时运行时软件急停",
                "P0",
                "前/左/右螺杆均已开启",
                "1. 点击工具栏软件急停",
                "1. 三路同时立即停止\n2. 全部开关状态为 Off/关\n3. 进入锁定",
                "软件急停；界面显示前/左/右螺杆均为关",
                "工具栏急停",
            ),
            _case(
                "急停与锁定",
                "锁定状态下发螺杆开指令应无效/拒收",
                "P1",
                "急停后未解锁",
                "1. 在锁定态发送开启指令（或页面点开）\n2. 观察是否运转",
                "1. 螺杆不得启动\n2. 有锁定/需解锁类提示，或无任何动作",
                "开启指令；锁定提示",
                peri,
            ),
        ]
    )

    # —— 安全模式补充 ——
    cases.extend(
        [
            _case(
                "安全模式",
                "安全模式ON+关门：反转可开可停",
                "P1",
                "安全模式开启，防护门关闭",
                "1. 设反转并开启螺杆\n2. 再关闭",
                "1. 反转可正常启停\n2. 开启时界面显示「反转」，关闭后显示「关」",
                "安全模式开；防护门关；反转+开/关",
                "工具栏安全模式 + 排渣页",
            ),
            _case(
                "安全模式",
                "安全模式ON+开门：实时开指令亦应禁用",
                "P1",
                "安全模式开启，防护门开启",
                "1. 尝试用实时按钮开启螺杆\n2. 尝试用队列/页面开启螺杆",
                "1. 实时与队列均无法使螺杆启动\n2. 按钮灰显禁用，或设备拒绝执行",
                "实时开/队列开均不可用",
                peri,
            ),
            _case(
                "安全模式",
                "安全模式OFF+待机开门：螺杆可控制",
                "P2",
                "安全模式关闭，待机，防护门开启",
                "1. 开启/关闭螺杆",
                "1. 可正常控制（若产品另有门联锁则以规格为准）",
                "安全模式关；防护门开",
                "工具栏安全模式 + 排渣页",
                remark="与「加工中开门」策略可能不同，按产品规格判定",
            ),
            _case(
                "安全模式",
                "加工中关门-安全模式ON 螺杆策略",
                "P1",
                "安全模式开启，加工中，防护门关闭",
                "1. 开启螺杆并观察是否影响加工\n2. 停止螺杆",
                "1. 符合产品对加工态螺杆允许策略\n2. 停止可靠，无异常报警",
                "安全模式开；加工中；螺杆启停",
                "小屏加工 + 本工具对照",
            ),
        ]
    )

    # —— 传感器 / 排渣系统 ——
    cases.extend(
        [
            _case(
                "排渣传感器",
                "排渣门开闭状态显示",
                "P2",
                "已连接并可查看机器状态",
                "1. 打开/关闭排渣门\n2. 在机器状态界面查看「排渣门」显示",
                "1. 关门显示「关闭」，开门显示「打开」（与机械一致）\n2. 状态刷新及时",
                "界面：排渣门开/关",
                status_ui,
            ),
            _case(
                "排渣传感器",
                "排渣管道连接状态显示",
                "P2",
                "已连接并可查看机器状态",
                "1. 插拔/触发排渣管道传感器\n2. 在机器状态界面查看「排渣管道」显示",
                "1. 断开显示「断开」，接好显示「连接」（与机械一致）",
                "界面：排渣管道连接/断开",
                status_ui,
            ),
            _case(
                "排渣传感器",
                "管道断开时开螺杆的保护策略",
                "P1",
                "排渣管道显示为断开",
                "1. 尝试开启螺杆",
                "1. 按产品规格：禁止开启或可开但告警\n2. 行为与文档一致",
                "排渣管道断开；开启螺杆指令",
                f"{status_ui}；{peri}",
                remark="保护策略以产品规格书为准",
            ),
        ]
    )

    # —— 通信 / 工具 ——
    cases.extend(
        [
            _case(
                "通信与工具",
                "串口模式下排渣指令收发",
                "P0",
                "顶部连接为串口且已连接",
                "1. 在副控制器页发送开/关/方向\n2. 查看发送与响应日志",
                "1. 队列帧/实时帧正确发出\n2. 有响应或状态位变化",
                "串口 FE FE 队列/实时封装",
                peri,
            ),
            _case(
                "通信与工具",
                "小屏 gRPC 模式下排渣指令透传",
                "P0",
                "顶部连接为小屏 gRPC 且已连通主控数据",
                "1. 发送 M128.100 / M129 等\n2. 确认主控执行与状态上报",
                "1. 指令经小屏到达主控\n2. 机器状态/界面刷新正常；解锁/急停可用",
                "小屏 gRPC 透传；密码/Access Code",
                peri,
            ),
            _case(
                "通信与工具",
                "副控制器单板轮询螺杆字段",
                "P2",
                "单板测试→副控制器板",
                "1. 设置前/左/右螺杆为停/正转/反转，转速 0~100\n2. 发送轮询并读回",
                "1. 读回的螺杆模式正确（停/正转/反转）\n2. 转速在 0~100 范围内",
                "单板副控：螺杆模式 + 转速",
                "主控测试/单板 → 副控制器",
            ),
            _case(
                "通信与工具",
                "指令幂等：重复关闭",
                "P2",
                "螺杆已关闭",
                "1. 连续多次发送关闭指令",
                "1. 保持停止\n2. 无异常报警、界面状态不来回跳",
                "重复关闭指令",
                peri,
            ),
            _case(
                "通信与工具",
                "掉电/重连后螺杆默认关闭",
                "P1",
                "螺杆曾开启",
                "1. 断主电或断连后重新上电连接\n2. 查看界面前/左/右螺杆开关状态",
                "1. 螺杆物理停止\n2. 上电后默认显示「关」，不会自动恢复旋转",
                "界面：三路螺杆默认关",
                status_ui,
            ),
        ]
    )

    return cases


def write_chip_auger_testcase_xlsx(output_path: str | None = None) -> str:
    """导出排渣螺杆全量测试用例 Excel，返回文件路径。"""
    cases = build_chip_auger_cases()
    if output_path is None:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        output_path = os.path.join(
            root, f"排渣螺杆全量测试用例_{datetime.now():%Y%m%d}.xlsx"
        )

    wb = Workbook()
    ws = wb.active
    ws.title = "排渣螺杆全量用例"

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(COLUMNS))
    title = ws.cell(row=1, column=1)
    title.value = (
        f"CNC4 排渣螺杆（Chip Auger）全量测试用例（共 {len(cases)} 条）"
        f"    生成：{datetime.now():%Y-%m-%d %H:%M}"
        "    依据：工具副控制器/整机排渣指令 + 既有急停/安全模式用例"
    )
    title.font = TITLE_FONT
    title.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 36

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(COLUMNS))
    note = ws.cell(row=2, column=1)
    note.value = (
        "指令摘要：开 M128/M130/M132.xxx（速度%）｜关 M129/M131/M133｜"
        "正转 M235/M237/M239｜反转 M236/M238/M240｜"
        "实时开 0xBB/BD/BF 关 0xBC/BE/A0｜正 0xDC/DE/E0 反 0xDD/DF/E3｜"
        "状态核对看小屏/工具界面：开/关、正转/反转、门开关、电机是否异常。"
        "P0 失败阻塞；已填 fail 项请优先复测。"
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

    # 指令对照表 sheet
    ref = wb.create_sheet("指令对照表", 1)
    ref_headers = [
        "螺杆",
        "队列开",
        "队列关",
        "队列正转",
        "队列反转",
        "实时开",
        "实时关",
        "实时正转",
        "实时反转",
        "开关反馈代号",
        "转向反馈代号",
    ]
    for col, name in enumerate(ref_headers, start=1):
        cell = ref.cell(row=1, column=col, value=name)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = CELL_BORDER
    for r, row in enumerate(SCREWS, start=2):
        for c, val in enumerate(row, start=1):
            if c == 2:
                val = f"{val}.xxx"
            cell = ref.cell(row=r, column=c, value=val)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            cell.alignment = CENTER
    for i, w in enumerate([10, 12, 10, 10, 10, 10, 10, 10, 10, 12, 12], start=1):
        ref.column_dimensions[get_column_letter(i)].width = w
    ref.cell(row=6, column=1, value="说明").font = Font(name="微软雅黑", bold=True)
    ref.merge_cells("A7:K10")
    ref["A7"] = (
        "xxx=000~100 表示速度百分比。整机排渣页：先选方向再开；切换正反转前先停。"
        "一键自动化「排渣螺杆自动测试」顺序：三路开→关，再三路正→反（默认 2 轮）。"
        "安全模式/防护门联锁以小屏与固件规格为准。"
        "用例预期结果一律用通俗说法（界面开/关、正转/反转、门开闭、电机异常），"
        "对照表末两列代号仅供开发联调，测试执行不必记忆。"
    )
    ref["A7"].alignment = WRAP
    ref["A7"].font = BODY_FONT

    for idx, case in enumerate(cases, start=1):
        row = header_row + idx
        cid = f"CA-{idx:03d}"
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
        ws.row_dimensions[row].height = 78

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
        ("既有用例", "急停×4 + 安全模式×3（保留原 pass/fail）", "见结果列已填项"),
        ("三路基础", "每路：队列开/关、速度、方向、实时、电机异常提示", "每螺杆 6 条 ×3"),
        ("操作规范", "先停再换向、60s 自动停、整机开停组合", "操作规范模块"),
        ("组合", "三路并发、一键自动化、外设自动测试", "组合测试模块"),
        ("急停补充", "物理急停、三路急停、锁定拒开", "急停与锁定模块"),
        ("安全补充", "反转+安全模式、实时禁用、关安全模式开门、加工态", "安全模式模块"),
        ("传感器", "排渣门开闭显示与管道是否接好", "排渣传感器模块"),
        ("通信工具", "串口/gRPC/单板轮询/幂等/掉电默认", "通信与工具模块"),
    ]
    for r, row in enumerate(matrix, start=2):
        for c, val in enumerate(row, start=1):
            cell = cov.cell(row=r, column=c, value=val)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            cell.alignment = WRAP
    cov.column_dimensions["A"].width = 14
    cov.column_dimensions["B"].width = 48
    cov.column_dimensions["C"].width = 28

    wb.save(output_path)
    return output_path


if __name__ == "__main__":
    path = write_chip_auger_testcase_xlsx()
    print(path)
    print(f"cases={len(build_chip_auger_cases())}")
