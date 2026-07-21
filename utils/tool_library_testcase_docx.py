# -*- coding: utf-8 -*-
"""生成《CNC4.0 刀库换刀/对刀全流程测试用例》Word 文档。

用例表头：功能模块 / 测试项 / 优先级 / 前置条件 / 测试步骤 / 预期结果 / 结果(P/F) / 备注
依据刀库功能需求文档（卸取刀、RFID、G37.3、空跑、坐标、AB区、指示灯等）。
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Iterable, Sequence

from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor


TITLE = "CNC4.0 刀库换刀/对刀全流程测试用例"
VERSION = "V1.6"
DOC_STATUS = "依据功能需求；用例颗粒度细化；标准 8 列表头"

# 编号, 功能模块, 测试项, 优先级, 前置条件, 测试步骤, 预期结果
CaseRow = tuple[str, str, str, str, str, str, str]

CASE_HEADERS = (
    "功能模块",
    "测试项",
    "优先级",
    "前置条件",
    "测试步骤",
    "预期结果",
    "结果(P/F)",
    "备注",
)

COMMON_PRECHECK = (
    "1. 设备已连接；刀库在线；急停可用；"
    "2. Z 可到安全高度；探针可收回；刀库门可联动；"
    "3. 可读取主轴刀号/RFID/日志"
)

CASES: list[CaseRow] = [
    # ---------- 安全联动（拆细） ----------
    (
        "TL-001",
        "安全联动",
        "换刀/对刀前探针必须收回",
        "P0",
        COMMON_PRECHECK + "；4. 探针当前外露",
        "1. 保持探针外露，分别发起换刀、对刀；\n"
        "2. 观察是否先收回探针再继续；\n"
        "3. 探针收回后确认流程可继续",
        "1. 探针未收回时不得执行换/对刀正式动作；\n"
        "2. 外露状态下发生换/对刀动作即失败",
    ),
    (
        "TL-002",
        "安全联动",
        "换刀/对刀前刀库门自动打开",
        "P0",
        COMMON_PRECHECK,
        "1. 确认刀库门初始为关闭；\n"
        "2. 分别发起换刀、对刀；\n"
        "3. 观察动作开始前刀库门是否自动打开",
        "1. 换刀、对刀前刀库门自动打开；\n"
        "2. 门未开仍继续动作即失败",
    ),
    (
        "TL-003",
        "安全联动",
        "换刀/对刀后刀库门自动关闭",
        "P0",
        COMMON_PRECHECK,
        "1. 执行完整换刀或对刀流程；\n"
        "2. 全部动作完成后观察刀库门状态；\n"
        "3. 多次循环确认无漏关",
        "1. 换刀、对刀全部完成后刀库门自动关闭；\n"
        "2. 漏关或未到位即失败",
    ),
    (
        "TL-004",
        "安全联动",
        "换刀/对刀时 Z 轴抬升至机械坐标 0",
        "P0",
        COMMON_PRECHECK + "；4. Z 初始不在机械坐标 0",
        "1. 将 Z 置于非 0 高度；\n"
        "2. 分别发起换刀、对刀；\n"
        "3. 观察正式动作前 Z 是否先抬至机械坐标 0",
        "1. 换刀、对刀时 Z 抬到机械坐标 0；\n"
        "2. 未抬到安全高度即执行动作即失败",
    ),
    (
        "TL-005",
        "安全联动",
        "刀库不存在时换刀报警并终止",
        "P0",
        "1. 制造刀库不存在/不在线",
        "1. 刀库不存在时发起换刀；\n"
        "2. 观察报警与流程终止；\n"
        "3. 恢复刀库后重试",
        "1. 触发换刀报警并终止；\n"
        "2. 恢复后可正常换刀；未报警仍继续即失败",
    ),
    # ---------- 空跑 ----------
    (
        "TL-101",
        "空跑换刀",
        "换刀空跑走位使用 G0",
        "P0",
        COMMON_PRECHECK,
        "1. 执行换刀空跑；\n"
        "2. 抓取运动指令/日志；\n"
        "3. 核对空跑阶段指令类型",
        "1. 空跑阶段统一使用 G0；\n"
        "2. 空跑使用切削进给等非 G0 指令即失败",
    ),
    (
        "TL-102",
        "空跑换刀",
        "空跑终点为目标刀具正上方 20mm",
        "P0",
        COMMON_PRECHECK + "；4. 已知目标刀具坐标",
        "1. 选择目标刀号执行空跑；\n"
        "2. 记录终点机械坐标；\n"
        "3. 与目标刀 XY 及 Z=刀位 Z+20mm 对比；\n"
        "4. 观察过冲、偏移",
        "1. 终点位于目标刀正上方 20mm；\n"
        "2. 无过冲、无明显偏移；偏差超标即失败",
    ),
    # ---------- 坐标 ----------
    (
        "TL-111",
        "刀库坐标",
        "获取刀库安装位置后自动切换当前刀库坐标系",
        "P0",
        COMMON_PRECHECK + "；4. 可切换刀库安装位置",
        "1. 记录位置 A 下坐标系；\n"
        "2. 变更到安装位置 B；\n"
        "3. 查询当前刀库坐标系是否自动切换",
        "1. 安装位置变更后自动切换刀库坐标系；\n"
        "2. 需手改参数才正确，或切换错误，即失败",
    ),
    (
        "TL-112",
        "刀库坐标",
        "上位机查询按当前安装位置返回对应刀具坐标",
        "P0",
        COMMON_PRECHECK + "；4. 已知各安装位置期望刀具坐标",
        "1. 上位机发起刀具坐标查询；\n"
        "2. 与当前安装位置期望坐标比对；\n"
        "3. 切换安装位置后再查询一次",
        "1. 返回坐标与当前安装位置匹配；\n"
        "2. 坐标错乱、张冠李戴即失败",
    ),
    (
        "TL-113",
        "刀库坐标",
        "刀库安装位置变更后对刀位置同步更新",
        "P0",
        COMMON_PRECHECK + "；4. 可切换安装位置",
        "1. 记录变更前对刀位置；\n"
        "2. 变更安装位置；\n"
        "3. 再次查询/实测对刀位置",
        "1. 对刀位置随安装位置同步更新；\n"
        "2. 未更新或偏差超标即失败",
    ),
    (
        "TL-114",
        "刀库坐标",
        "刀库安装位置变更后换刀位置同步更新",
        "P0",
        COMMON_PRECHECK + "；4. 可切换安装位置",
        "1. 记录变更前换刀位置；\n"
        "2. 变更安装位置；\n"
        "3. 再次查询/空跑验证换刀位置",
        "1. 换刀位置随安装位置同步更新；\n"
        "2. 未更新或走位偏差超标即失败",
    ),
    # ---------- 取刀 ----------
    (
        "TL-201",
        "取刀",
        "取刀前执行对刀仪换刀保护逻辑",
        "P0",
        COMMON_PRECHECK + "；4. 对照《换刀保护逻辑优化需求说明书》",
        "1. 发起取刀；\n"
        "2. 观察取刀前是否先走对刀仪换刀保护；\n"
        "3. 对照说明书核对保护条件",
        "1. 取刀前保护逻辑生效，与说明书一致；\n"
        "2. 未执行保护逻辑即失败",
    ),
    (
        "TL-202",
        "取刀",
        "换刀保护失败时不得继续取刀",
        "P0",
        COMMON_PRECHECK + "；4. 可制造保护失败条件",
        "1. 制造换刀保护失败条件；\n"
        "2. 发起取刀；\n"
        "3. 观察是否拦截后续取刀动作",
        "1. 保护失败时禁止继续取刀；\n"
        "2. 仍继续取刀即失败",
    ),
    (
        "TL-211",
        "取刀 - RFID",
        "取刀前刀库可读到 X 号刀 RFID（正常初始）",
        "P0",
        COMMON_PRECHECK + "；4. 刀库已放置 X 号刀",
        "1. 读取刀库 X 号刀 RFID；\n"
        "2. 发起取 X 号刀；\n"
        "3. 确认初始校验通过",
        "1. 取刀前可正常读到 X 号 RFID，允许进入取刀；\n"
        "2. 可读到却被误判无刀并报警即失败",
    ),
    (
        "TL-212",
        "取刀 - RFID",
        "取刀成功：取刀后对刀前读不到 X 号 RFID",
        "P0",
        COMMON_PRECHECK + "；4. 刀库初始有 X 号刀",
        "1. 执行取刀；\n"
        "2. 取刀完成、对刀前读刀库 X 号 RFID",
        "1. 读不到 X 号 RFID，判定取刀成功；\n"
        "2. 仍可读到却判成功即失败",
    ),
    (
        "TL-213",
        "取刀 - RFID",
        "取刀成功后刷新当前刀号与目标刀号",
        "P0",
        COMMON_PRECHECK + "；4. 刚完成一次判定成功的取刀",
        "1. 取刀成功判定后查询当前刀号；\n"
        "2. 查询目标刀号；\n"
        "3. 与预期刀号比对",
        "1. 当前刀号与目标刀号均已正确刷新；\n"
        "2. 任一侧未更新或不一致即失败",
    ),
    (
        "TL-214",
        "取刀 - RFID",
        "RFID 串读：对刀后仍可读到目标刀 RFID 则报警（标志位开）",
        "P0",
        COMMON_PRECHECK + "；4. 串读报警标志位启用；可复现串读",
        "1. 完成取刀并对刀结束；\n"
        "2. 读刀库目标刀 RFID；\n"
        "3. 观察是否串读报警",
        "1. 对刀后仍读到目标刀 RFID → 触发 RFID 串读报警；\n"
        "2. 应报未报即失败",
    ),
    (
        "TL-215",
        "取刀 - RFID",
        "RFID 串读报警标志位关闭时不触发该报警",
        "P1",
        COMMON_PRECHECK + "；4. 串读报警标志位关闭；可复现串读",
        "1. 关闭串读报警标志位；\n"
        "2. 复现对刀后仍可读到目标刀 RFID；\n"
        "3. 观察是否抑制串读报警",
        "1. 标志位关闭时串读报警不触发；\n"
        "2. 硬安全不受影响；关闭后仍报该告警即失败",
    ),
    (
        "TL-216",
        "取刀 - RFID",
        "取刀前读不到目标刀 RFID：刀库无刀报警（标志位开）",
        "P0",
        COMMON_PRECHECK + "；4. 刀库无 X 号刀；无刀报警标志位启用",
        "1. 确认读不到 X 号 RFID；\n"
        "2. 发起取 X 号刀；\n"
        "3. 观察刀库无目标刀报警",
        "1. 标志位启用时触发刀库无目标刀报警；\n"
        "2. 未报警或仍继续取刀即失败",
    ),
    (
        "TL-217",
        "取刀 - RFID",
        "刀库无刀报警标志位关闭时不触发该报警",
        "P1",
        COMMON_PRECHECK + "；4. 刀库无 X 号刀；无刀报警标志位关闭",
        "1. 关闭无刀报警标志位；\n"
        "2. 在无 X 号 RFID 时发起取刀；\n"
        "3. 观察是否抑制该报警",
        "1. 对应无刀报警不触发；\n"
        "2. 硬安全仍生效；关闭后仍报该告警即失败",
    ),
    (
        "TL-221",
        "取刀",
        "取刀后对刀仪判定取刀成功",
        "P0",
        COMMON_PRECHECK + "；4. 正常取刀条件",
        "1. 完成取刀动作；\n"
        "2. 进入对刀仪判定；\n"
        "3. 观察判定结果与后续流程",
        "1. 对刀仪判定取刀成功；\n"
        "2. 允许进入后续流程；成功被误判失败即失败",
    ),
    (
        "TL-222",
        "取刀",
        "取刀后对刀仪判定取刀失败则报警",
        "P0",
        COMMON_PRECHECK + "；4. 可制造取刀失败",
        "1. 制造取刀失败条件并完成取刀动作；\n"
        "2. 对刀仪判定失败；\n"
        "3. 观察报警与流程终止",
        "1. 触发取刀失败报警；\n"
        "2. 终止后续流程；未报警或仍继续即失败",
    ),
    # ---------- 卸刀 ----------
    (
        "TL-311",
        "卸刀 - RFID",
        "卸刀前刀库读不到 X 号 RFID（正常空位初始）",
        "P0",
        COMMON_PRECHECK + "；4. 目标刀位为空；主轴持 X 号刀",
        "1. 卸刀前读刀库 X 号 RFID；\n"
        "2. 确认读不到；\n"
        "3. 发起卸刀，确认初始校验通过",
        "1. 初始读不到 RFID 为正常空位，允许卸刀；\n"
        "2. 误报「本来就有刀」即失败",
    ),
    (
        "TL-312",
        "卸刀 - RFID",
        "卸刀成功：卸刀后对刀前可读到 X 号 RFID",
        "P0",
        COMMON_PRECHECK + "；4. 主轴持 X 号刀；刀位初始为空",
        "1. 执行卸刀；\n"
        "2. 卸刀完成、对刀前读刀库 X 号 RFID",
        "1. 读到 X 号 RFID，判定卸刀成功；\n"
        "2. 读不到却判成功即失败",
    ),
    (
        "TL-313",
        "卸刀 - RFID",
        "卸刀成功后刷新当前刀号与目标刀号",
        "P0",
        COMMON_PRECHECK + "；4. 刚完成一次判定成功的卸刀",
        "1. 卸刀成功判定后查询当前刀号；\n"
        "2. 查询目标刀号；\n"
        "3. 与预期比对",
        "1. 当前刀号与目标刀号均已正确刷新；\n"
        "2. 任一侧未更新或不一致即失败",
    ),
    (
        "TL-314",
        "卸刀 - RFID",
        "卸刀失败：对刀前仍读不到 X 号 RFID（标志位开）",
        "P0",
        COMMON_PRECHECK + "；4. 卸刀失败报警标志位启用；可制造卸刀失败",
        "1. 执行卸刀；\n"
        "2. 对刀前读 RFID 仍读不到 X 号；\n"
        "3. 观察卸刀失败报警",
        "1. 判定卸刀失败并报警；\n"
        "2. 应报未报即失败",
    ),
    (
        "TL-315",
        "卸刀 - RFID",
        "卸刀失败报警标志位关闭时不触发该报警",
        "P1",
        COMMON_PRECHECK + "；4. 卸刀失败报警标志位关闭；可制造卸刀失败",
        "1. 关闭标志位；\n"
        "2. 复现卸刀后对刀前仍读不到 RFID；\n"
        "3. 观察是否抑制该报警",
        "1. 标志位关闭时卸刀失败（RFID）报警不触发；\n"
        "2. 硬安全不受影响",
    ),
    (
        "TL-316",
        "卸刀 - RFID",
        "卸刀前刀库已可读到 X 号 RFID：本来就有刀报警（标志位开）",
        "P0",
        COMMON_PRECHECK + "；4. 卸刀前刀库已能读到 X 号 RFID；有刀报警标志位启用",
        "1. 确认卸刀前可读到 X 号 RFID；\n"
        "2. 发起卸 X 号刀；\n"
        "3. 观察刀库本来就有刀报警",
        "1. 标志位启用时触发本来就有刀报警；\n"
        "2. 未报警即失败",
    ),
    (
        "TL-317",
        "卸刀 - RFID",
        "本来就有刀报警标志位关闭时不触发该报警",
        "P1",
        COMMON_PRECHECK + "；4. 卸刀前可读到 X 号 RFID；有刀报警标志位关闭",
        "1. 关闭标志位；\n"
        "2. 在刀库已有 X 号 RFID 时发起卸刀；\n"
        "3. 观察是否抑制该报警",
        "1. 对应有刀报警不触发；\n"
        "2. 硬安全仍生效",
    ),
    (
        "TL-321",
        "卸刀",
        "卸刀后对刀仪判定卸刀成功",
        "P0",
        COMMON_PRECHECK + "；4. 正常卸刀条件",
        "1. 完成卸刀动作；\n"
        "2. 进入对刀仪判定；\n"
        "3. 观察判定结果",
        "1. 对刀仪判定卸刀成功；\n"
        "2. 成功被误判失败即失败",
    ),
    (
        "TL-322",
        "卸刀",
        "卸刀后对刀仪判定卸刀失败则报警",
        "P0",
        COMMON_PRECHECK + "；4. 可制造卸刀失败",
        "1. 制造卸刀失败并完成卸刀动作；\n"
        "2. 对刀仪判定失败；\n"
        "3. 观察报警与故障锁定",
        "1. 触发卸刀失败报警；\n"
        "2. 可锁定故障状态；未报警即失败",
    ),
    # ---------- 对刀 / 刀补 ----------
    (
        "TL-401",
        "对刀刀补",
        "自动对刀使用 G37.3 指令",
        "P0",
        COMMON_PRECHECK,
        "1. 启动自动对刀；\n"
        "2. 抓取指令日志；\n"
        "3. 确认使用 G37.3",
        "1. 对刀统一使用 G37.3；\n"
        "2. 未使用 G37.3 即失败",
    ),
    (
        "TL-402",
        "对刀刀补",
        "对刀不得走易造成校准位置不准而损害对刀仪的路径",
        "P0",
        COMMON_PRECHECK,
        "1. 监控对刀全过程走位与指令；\n"
        "2. 评估是否存在非常规高风险校准路径；\n"
        "3. 必要时监护下抽检",
        "1. 无易损害对刀仪的非常规路径；\n"
        "2. 存在高风险路径且无保护即失败",
    ),
    (
        "TL-403",
        "对刀刀补",
        "对刀完成后刀补计算正确",
        "P0",
        COMMON_PRECHECK + "；4. 有基准刀长参考",
        "1. 完成自动对刀；\n"
        "2. 读取刀补计算结果；\n"
        "3. 与基准比对",
        "1. 刀补计算准确、无错乱；\n"
        "2. 偏差超产品公差即失败",
    ),
    (
        "TL-404",
        "对刀刀补",
        "刀补参数可下发并生效",
        "P0",
        COMMON_PRECHECK + "；4. 刚完成对刀并得到刀补",
        "1. 确认刀补已下发；\n"
        "2. 点动或加工验证刀补生效",
        "1. 刀补可正常下发生效；\n"
        "2. 未生效即失败",
    ),
    (
        "TL-405",
        "对刀刀补",
        "多刀对刀刀补互不串扰",
        "P1",
        COMMON_PRECHECK,
        "1. 对多把刀依次对刀；\n"
        "2. 核对各刀刀补独立正确；\n"
        "3. 切换刀号复查",
        "1. 各刀刀补独立，无串刀、覆盖错误；\n"
        "2. 出现串刀即失败",
    ),
    # ---------- AB / 指示灯 ----------
    (
        "TL-501",
        "换刀 AB 区",
        "开始换刀时 A 区为当前刀号",
        "P0",
        COMMON_PRECHECK,
        "1. 设定当前刀号与目标刀号；\n"
        "2. 启动换刀；\n"
        "3. 读取 A 区绑定",
        "1. A 区=当前刀号；\n"
        "2. 映射错误即失败",
    ),
    (
        "TL-502",
        "换刀 AB 区",
        "开始换刀时 B 区为目标刀号",
        "P0",
        COMMON_PRECHECK,
        "1. 设定当前刀号与目标刀号；\n"
        "2. 启动换刀；\n"
        "3. 读取 B 区绑定",
        "1. B 区=目标刀号；\n"
        "2. 映射错误即失败",
    ),
    (
        "TL-503",
        "换刀 AB 区",
        "心跳中返回当前换刀目标刀号",
        "P0",
        COMMON_PRECHECK,
        "1. 换刀过程中持续抓取心跳；\n"
        "2. 核对目标刀号字段；\n"
        "3. 评估错值/长时间不更新",
        "1. 心跳稳定返回目标刀号；\n"
        "2. 目标刀号错误或不更新即失败",
    ),
    (
        "TL-504",
        "换刀 AB 区",
        "$200 修改刀号时当前刀号与目标刀号同时更改",
        "P0",
        COMMON_PRECHECK,
        "1. 使用 $200 修改刀具号；\n"
        "2. 查询当前刀号；\n"
        "3. 查询目标刀号",
        "1. 当前刀号与目标刀号同时更改；\n"
        "2. 仅单侧更新或数据冲突即失败",
    ),
    (
        "TL-511",
        "换刀指示灯",
        "换刀过程中目标刀具指示灯为蓝色",
        "P0",
        COMMON_PRECHECK,
        "1. 启动换刀；\n"
        "2. 换刀动作期间观察目标刀具指示灯颜色",
        "1. 换刀中目标灯固定为蓝色；\n"
        "2. 颜色不符即失败",
    ),
    (
        "TL-512",
        "换刀指示灯",
        "换刀结束后无刀位指示灯恢复白色",
        "P0",
        COMMON_PRECHECK + "；4. 目标刀位换刀后为无刀",
        "1. 完成换刀使目标位无刀；\n"
        "2. 观察结束后指示灯颜色",
        "1. 没刀显示白色；\n"
        "2. 颜色不符即失败",
    ),
    (
        "TL-513",
        "换刀指示灯",
        "换刀结束后有刀位指示灯恢复绿色",
        "P0",
        COMMON_PRECHECK + "；4. 目标刀位换刀后为有刀",
        "1. 完成换刀使目标位有刀；\n"
        "2. 观察结束后指示灯颜色",
        "1. 有刀显示绿色；\n"
        "2. 颜色不符即失败",
    ),
    # ---------- 综合 ----------
    (
        "TL-601",
        "综合验收",
        "卸刀→对刀仪→取刀→对刀仪→对刀刀补一次贯通",
        "P0",
        COMMON_PRECHECK,
        "1. 完整执行：卸刀→对刀仪判定→取刀→对刀仪判定→对刀/刀补；\n"
        "2. 核对 RFID 刀号刷新与安全联动；\n"
        "3. 记录异常",
        "1. 全流程顺畅；\n"
        "2. 对刀仪成败与 RFID 刷新正确；无故报警即失败",
    ),
]


def _font(run, size: float = 10.5, *, bold: bool = False, name: str = "宋体") -> None:
    run.font.size = Pt(size)
    run.bold = bold
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)


def _set_run_east_asia(run, name: str = "宋体") -> None:
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)


def _heading(doc: Document, text: str, level: int = 1) -> None:
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        _set_run_east_asia(run, "黑体")


def _bullet(doc: Document, text: str) -> None:
    p = doc.add_paragraph(text, style="List Bullet")
    for run in p.runs:
        _font(run, 10.5)


def _set_cell(cell, text: str, *, bold: bool = False, size: float = 8) -> None:
    cell.text = ""
    p = cell.paragraphs[0]
    run = p.add_run(text)
    _font(run, size, bold=bold)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def _shade_header(cell) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), "D6E3F0")
    shd.set(qn("w:val"), "clear")


def _set_landscape(section) -> None:
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = section.page_height, section.page_width
    section.top_margin = Cm(1.2)
    section.bottom_margin = Cm(1.2)
    section.left_margin = Cm(1.2)
    section.right_margin = Cm(1.2)


def _add_table(
    doc: Document,
    headers: Sequence[str],
    rows: Iterable[Sequence[str]],
    widths: Sequence[float],
    *,
    font_size: float = 8,
) -> None:
    data = list(rows)
    table = doc.add_table(rows=1 + len(data), cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    for i, w in enumerate(widths):
        for cell in table.columns[i].cells:
            cell.width = Cm(w)
    for c, h in enumerate(headers):
        cell = table.rows[0].cells[c]
        _set_cell(cell, h, bold=True, size=font_size)
        _shade_header(cell)
    for r, row in enumerate(data, start=1):
        for c, val in enumerate(row):
            _set_cell(table.rows[r].cells[c], str(val), size=font_size)
    doc.add_paragraph()


def _case_table_rows() -> list[tuple[str, ...]]:
    rows: list[tuple[str, ...]] = []
    for cid, module, title, priority, pre, steps, expected in CASES:
        rows.append((module, title, priority, pre, steps, expected, "", cid))
    return rows


def build_document(output_path: str | None = None) -> str:
    if output_path is None:
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        output_path = os.path.join(
            root, f"CNC4.0_刀库换刀对刀全流程测试用例_{VERSION}.docx"
        )

    doc = Document()
    cover = doc.sections[0]
    cover.top_margin = Cm(1.8)
    cover.bottom_margin = Cm(1.8)
    cover.left_margin = Cm(1.6)
    cover.right_margin = Cm(1.6)
    normal = doc.styles["Normal"]
    normal.font.name = "宋体"
    normal.font.size = Pt(10.5)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(60)
    r = p.add_run(TITLE)
    _font(r, 20, bold=True, name="黑体")
    r.font.color.rgb = RGBColor(31, 78, 121)

    p2 = doc.add_paragraph()
    p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _font(p2.add_run(f"{VERSION} · 依据功能需求文档"), 12, name="黑体")

    _add_table(
        doc,
        ["文档属性", "内容"],
        [
            ("文档版本", VERSION),
            ("文档状态", DOC_STATUS),
            ("适用产品", "CNC4.0 刀库及换刀/对刀相关固件功能"),
            ("适用工具", "CNC4 Test Tool"),
            ("生成日期", datetime.now().strftime("%Y-%m-%d")),
            ("用例总数", str(len(CASES))),
            ("结果填写", "结果(P/F) 填 pass 或 fail；备注填 BUG 号或说明"),
            ("优先级", "P0 阻塞发版；P1 须评审"),
        ],
        [4.0, 13.2],
        font_size=9,
    )

    _heading(doc, "1. 功能覆盖（需求对照）", 1)
    doc.add_paragraph(
        "本表用例严格对照刀库功能需求：卸刀/取刀及对刀仪成败判定、RFID 取卸刀判定与刀号刷新、"
        "取刀前换刀保护、G37.3 对刀与刀补、G0 空跑至刀上 20mm、刀库安装位置坐标自适应与上位机查询、"
        "探针/刀库门/Z0 安全联动、刀库存在性、AB 区与心跳/$200、换刀指示灯。"
    )
    for item in [
        "换刀/对刀前：探针收回、刀库门打开、Z 抬到机械坐标 0；结束后关门。",
        "对刀使用 G37.3；空跑使用 G0 到刀具上方 20mm。",
        "RFID 取/卸刀成败判定及串读/无刀/本来有刀报警均受标志位控制。",
        "卸刀后、取刀后均须对刀仪判定成败，失败报警。",
    ]:
        _bullet(doc, item)

    case_section = doc.add_section(WD_SECTION.NEW_PAGE)
    _set_landscape(case_section)

    _heading(doc, "2. 测试用例表", 1)
    p0 = sum(1 for c in CASES if c[3] == "P0")
    p1 = sum(1 for c in CASES if c[3] == "P1")
    doc.add_paragraph(
        f"合计 {len(CASES)} 条（P0={p0}，P1={p1}）。"
        "结果列填写 pass/fail；备注列默认为用例编号，失败时可改为 BUG 号。"
    )
    _add_table(
        doc,
        CASE_HEADERS,
        _case_table_rows(),
        [2.4, 3.6, 1.2, 4.2, 5.0, 5.0, 1.5, 1.8],
        font_size=7.5,
    )

    _heading(doc, "3. 验收门禁", 1)
    _add_table(
        doc,
        ["门禁项", "要求"],
        [
            ("P0", "100% pass，任一 fail 禁止发版"),
            ("P1", "fail 须评审豁免"),
            ("必测", "安全联动、刀库存在、RFID 取卸刀、对刀仪成败、G37.3、空跑 G0、坐标、AB区、指示灯"),
            ("证据", "日志、报警、RFID 读值、刀号变化、指令抓取（G37.3/G0）"),
        ],
        [3.0, 24.0],
        font_size=9,
    )

    _heading(doc, "4. 修订记录", 1)
    _add_table(
        doc,
        ["版本", "日期", "说明"],
        [
            ("V1.0~V1.4", "2026-07-21", "初版至标准表头"),
            ("V1.5", "2026-07-21", "按功能需求文档对齐（G37.3/RFID/安全等）"),
            (
                VERSION,
                datetime.now().strftime("%Y-%m-%d"),
                "用例颗粒度拆细：安全/RFID/坐标/AB/指示灯等拆为单测点用例",
            ),
        ],
        [3.0, 3.5, 20.5],
        font_size=9,
    )

    doc.save(output_path)
    return output_path


def build_excel(output_path: str | None = None) -> str:
    """导出与 Word 相同的 8 列表用例到 Excel。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    if output_path is None:
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        output_path = os.path.join(
            root, f"CNC4.0_刀库换刀对刀全流程测试用例_{VERSION}.xlsx"
        )

    wb = Workbook()
    ws = wb.active
    ws.title = "刀库测试用例"

    header_fill = PatternFill("solid", fgColor="2F4E79")
    header_font = Font(name="微软雅黑", bold=True, color="FFFFFF", size=11)
    body_font = Font(name="微软雅黑", size=10)
    thin = Side(style="thin", color="B4B4B4")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap = Alignment(wrap_text=True, vertical="top")
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(CASE_HEADERS))
    info = ws.cell(row=1, column=1)
    info.value = (
        f"{TITLE} {VERSION}（共 {len(CASES)} 条）"
        f"    生成日期：{datetime.now():%Y-%m-%d}"
        "    结果(P/F) 填 pass/fail；备注默认用例编号，失败可改 BUG 号"
    )
    info.font = Font(name="微软雅黑", bold=True, size=12)
    info.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 32

    header_row = 2
    for col, name in enumerate(CASE_HEADERS, start=1):
        cell = ws.cell(row=header_row, column=col, value=name)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center
        cell.border = border

    # 列宽：功能模块 / 测试项 / 优先级 / 前置 / 步骤 / 预期 / 结果 / 备注
    col_widths = [14, 36, 8, 28, 40, 36, 10, 12]
    for i, w in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    for idx, row_vals in enumerate(_case_table_rows(), start=1):
        excel_row = header_row + idx
        for col, val in enumerate(row_vals, start=1):
            cell = ws.cell(row=excel_row, column=col, value=val)
            cell.font = body_font
            cell.border = border
            if col in (3, 7, 8):
                cell.alignment = center
            else:
                cell.alignment = wrap
        ws.row_dimensions[excel_row].height = 68

    last_row = header_row + len(CASES)
    ws.freeze_panes = "A3"
    ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(CASE_HEADERS))}{last_row}"

    # 覆盖说明页
    ws2 = wb.create_sheet("需求覆盖说明", 0)
    ws2["A1"] = TITLE
    ws2["A1"].font = Font(name="微软雅黑", bold=True, size=14)
    ws2["A2"] = f"版本 {VERSION}    {DOC_STATUS}"
    ws2["A2"].font = Font(name="微软雅黑", size=10)
    cover_lines = [
        "换刀/对刀前：探针收回、刀库门打开、Z 抬到机械坐标 0；结束后关门。",
        "对刀使用 G37.3；空跑使用 G0 到刀具上方 20mm。",
        "RFID 取/卸刀成败判定及串读/无刀/本来有刀报警均受标志位控制。",
        "卸刀后、取刀后均须对刀仪判定成败，失败报警。",
        "刀库安装位置自动切换坐标；上位机按安装位置返回刀具坐标；对刀/换刀点随动。",
        "AB 区：A=当前刀、B=目标刀；心跳返回目标刀号；$200 同时改当前与目标刀号。",
        "换刀时目标灯蓝色；换刀后无刀白色、有刀绿色。",
    ]
    for i, line in enumerate(cover_lines, start=4):
        ws2.cell(row=i, column=1, value=f"{i - 3}. {line}").font = Font(name="微软雅黑", size=10)
    ws2.column_dimensions["A"].width = 100

    # 把用例表移到前面（说明页在前更符合阅读；保持说明在 0，用例为 active 可选）
    # 当前：sheet0=说明，sheet1=用例；打开时定位到用例表
    wb.active = wb["刀库测试用例"]

    wb.save(output_path)
    return output_path


if __name__ == "__main__":
    docx_path = build_document()
    xlsx_path = build_excel()
    print(docx_path)
    print(xlsx_path)