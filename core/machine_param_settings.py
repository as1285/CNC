# -*- coding: utf-8 -*-
"""
主控 ``$$`` 机器参数响应：从 FE FE…FA 载荷中提取 ``$N=值`` 行并按协议表释义。
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Iterable, NamedTuple

from utils.crc_utils import calculate_crc

# $编号 → 说明（与 CNC4.0 工具侧协议表一致；固件未返回的编号不展示释义）
_MACHINE_PARAM_ROWS: list[tuple[int, str]] = [
    (0, "$0 步进脉冲时间(us，不得低于3微秒，推荐10微秒)。此参数已废弃，改为高低脉宽相同"),
    (
        1,
        "$1 步进空闲延时(毫秒)：运动停止后延时该时间使步进脉冲无效；255 始终有效",
    ),
    (2, "$2 步进脉冲颠倒(颠倒脉冲)"),
    (3, ""),
    (4, "$4 步进使能翻转"),
    (5, "$5 限位引脚翻转"),
    (6, "$6 探测引脚翻转"),
    (10, "$10 状态报告"),
    (11, "$11 节点偏差"),
    (12, "$12 圆弧公差"),
    (13, "$13 位置坐标单位设置"),
    (20, "$20 启用软限位，超出限制后报警"),
    (21, "$21 启用硬限位，触发后停止运动并报警"),
    (22, "$22 归为使能位"),
    (23, "$23 复位方向翻转"),
    (24, "$24 复位寻找速度(高速寻限位后，以此慢速移到零点；本参数即慢速度)"),
    (25, "$25 复位进给速度"),
    (26, "$26 复位消抖(毫秒，5-25毫秒最好)"),
    (27, "$27 复位返回行程"),
    (30, "$30 最大主轴转速(rpm)"),
    (31, "$31 最小主轴转速(rpm)"),
    (32, "$32 激光模式"),
    (33, "$33 探针主轴X偏移"),
    (34, "$34 探针主轴Y偏移"),
    (35, "$35 探针主轴Z偏移"),
    (36, "$36 探针下移补充步数(机器默认60)"),
    (37, "$37 RFID与刀具Y轴偏移距离(调读头位置)"),
    (38, "$38 是否自动开启风扇"),
    (39, "$39 是否自动开启吹渣"),
    (40, "$40 RFID摆臂摆入补偿步数"),
    (41, "$41 RFID摆臂摆出补偿步数"),
    (42, "$42 自动老化开启(硬测版本才有)"),
    (43, "$43 RFID读取次数"),
    (44, "$44 RFID读取阈值"),
    (45, "$45 RFID左右读取距离"),
    (46, "$46 RFID功率(调功率)"),
    (47, "$47 是否打开log输出"),
    (48, "$48 指示灯亮度"),
    (49, "$49 启用安全门防护模式(0不启用 1启用)"),
    (50, "$50 启用A轴显示限制在[360-0](0不启用 1启用)"),
    (51, "$51 启用换刀前吹渣(0不启用 1启用，默认打开)"),
    (52, "$52 换刀喷气等待残余液体时间(ms，uint16，默认3秒)"),
    (53, "$53 换刀 RFID 检查(0不启用 1启用)"),
    (54, "$54 启用加工时对对刀仪吹渣(0不启用 1启用)"),
    (55, "$55 加工吹渣时间(ms，uint16，默认3秒)"),
    (56, "$56 紧刀补偿"),
    (57, "$57 启用加工时对刀检查(仅开始加工第一次；0不启用 1启用)"),
    (58, "$58 硬限位消抖时间(ms，默认10，范围0-1000)"),
    (59, "$59 启用还刀去对刀仪检查(0不启用 1默认启用)"),
    (60, "$60 RS485/外设单帧超时(ms，1-65535)"),
    (61, "$61 螺杆电机类型(0-255，默认0；0博力 1科力尔)"),
    (62, "$62 对刀探测2段速度(mm/min，默认200，最大5000)"),
    (63, "$63 还刀/换刀二段距离(仅祥龙客户，其他版本占位无实际意义；mm，默认20)"),
    (64, "$64 松刀补偿"),
    (65, "$65 松刀补偿到一半后报警 Alarm:42（1开启 0不开启，默认不开启）"),
    (100, "$100 X轴多少脉冲一毫米"),
    (101, "$101 Y轴多少脉冲一毫米"),
    (102, "$102 Z轴多少脉冲一毫米"),
    (103, "$103 A轴多少脉冲一度"),
    (110, "$110 X轴最大速度(mm/分钟，亦为G0进给速度)"),
    (111, "$111 Y轴最大速度(mm/分钟)"),
    (112, "$112 Z轴最大速度(mm/分钟)"),
    (113, "$113 A轴最大速度"),
    (120, "$120 X轴加速度(mm/平方秒)"),
    (121, "$121 Y轴加速度"),
    (122, "$122 Z轴加速度"),
    (123, "$123 A轴加速度"),
    (130, "$130 X轴最大行程"),
    (131, "$131 Y轴最大行程"),
    (132, "$132 Z轴最大行程"),
    (133, "$133 A轴最大行程"),
    (150, "$150 X轴正向节距补偿K值"),
    (151, "$151 X轴正向节距补偿B值"),
    (152, "$152 X轴反向节距补偿K值"),
    (153, "$153 X轴反向节距补偿B值"),
    (154, "$154 Y轴正向节距补偿K值"),
    (155, "$155 Y轴正向节距补偿B值"),
    (156, "$156 Y轴反向节距补偿K值"),
    (157, "$157 Y轴反向节距补偿B值"),
    (158, "$158 Z轴正向节距补偿K值"),
    (159, "$159 Z轴正向节距补偿B值"),
    (160, "$160 Z轴反向节距补偿K值"),
    (161, "$161 Z轴反向节距补偿B值"),
    (200, "$200 当前刀号"),
    (201, "$201 刀长"),
    (202, "$202 对刀时Z值"),
    (210, "$210 刀库竖着：1号刀X坐标"),
    (211, "$211 刀库竖着：1号刀Y坐标"),
    (212, "$212 刀库竖着：1号刀Z坐标"),
    (213, "$213 刀库竖着：2号刀X坐标"),
    (214, "$214 刀库竖着：2号刀Y坐标"),
    (215, "$215 刀库竖着：2号刀Z坐标"),
    (216, "$216 刀库竖着：3号刀X坐标"),
    (217, "$217 刀库竖着：3号刀Y坐标"),
    (218, "$218 刀库竖着：3号刀Z坐标"),
    (219, "$219 刀库竖着：4号刀X坐标"),
    (220, "$220 刀库竖着：4号刀Y坐标"),
    (221, "$221 刀库竖着：4号刀Z坐标"),
    (222, "$222 刀库竖着：5号刀X坐标"),
    (223, "$223 刀库竖着：5号刀Y坐标"),
    (224, "$224 刀库竖着：5号刀Z坐标"),
    (225, "$225 刀库竖着：对刀仪X坐标"),
    (226, "$226 刀库竖着：对刀仪Y坐标"),
    (227, "$227 刀库竖着：对刀仪Z坐标"),
    (228, "$228 刀库横着：1号刀X坐标"),
    (229, "$229 刀库横着：1号刀Y坐标"),
    (230, "$230 刀库横着：1号刀Z坐标"),
    (231, "$231 刀库横着：2号刀X坐标"),
    (232, "$232 刀库横着：2号刀Y坐标"),
    (233, "$233 刀库横着：2号刀Z坐标"),
    (234, "$234 刀库横着：3号刀X坐标"),
    (235, "$235 刀库横着：3号刀Y坐标"),
    (236, "$236 刀库横着：3号刀Z坐标"),
    (237, "$237 刀库横着：4号刀X坐标"),
    (238, "$238 刀库横着：4号刀Y坐标"),
    (239, "$239 刀库横着：4号刀Z坐标"),
    (240, "$240 刀库横着：5号刀X坐标"),
    (241, "$241 刀库横着：5号刀Y坐标"),
    (242, "$242 刀库横着：5号刀Z坐标"),
    (243, "$243 刀库横着：对刀仪X坐标"),
    (244, "$244 刀库横着：对刀仪Y坐标"),
    (245, "$245 刀库横着：对刀仪Z坐标"),
    (246, "$246 1号刀刀具半径补偿(有符号浮点，mm)"),
    (247, "$247 2号刀刀具半径补偿(有符号浮点，mm)"),
    (248, "$248 3号刀刀具半径补偿(有符号浮点，mm)"),
    (249, "$249 4号刀刀具半径补偿(有符号浮点，mm)"),
    (250, "$250 5号刀刀具半径补偿(有符号浮点，mm)"),
    (251, "$251 X轴反向间隙补偿(有符号浮点，mm)"),
    (252, "$252 Y轴反向间隙补偿(有符号浮点，mm)"),
    (253, "$253 Z轴反向间隙补偿(有符号浮点，mm)"),
    (254, "$254 A轴反向间隙补偿(有符号浮点，mm)"),
    (255, "$255 主轴电机厂商(无符号；0未知则报错 1杰斯特 2德磁 3恒兴隆，按实装写入)"),
    (256, "$256 特调编号(有符号整数)"),
    (
        257,
        "$257 写主轴热延伸补偿 $257=xx,yy,zz,ii"
        "（xx组数整数最多100，0清除；yy索引1-100；zz温度浮点；ii延伸量浮点）。"
        "读应答 $C=xx,yy,zz,ii",
    ),
]

MACHINE_PARAM_DOLLAR_DESC: dict[int, str] = dict(_MACHINE_PARAM_ROWS)

# 协议表默认值（出厂/文档约定；界面「默认」列展示，不以之覆盖固件回读）
MACHINE_PARAM_DEFAULTS: dict[int, str] = {
    0: "10",
    1: "25",
    2: "0",
    3: "0",
    4: "0",
    5: "0",
    6: "0",
    10: "2",
    11: "0.010",
    12: "0.002",
    13: "0",
    20: "0",
    21: "1",
    22: "1",
    23: "0",
    24: "50",
    25: "500",
    26: "250",
    27: "5",
    30: "18000",
    31: "0",
    32: "0",
    33: "-55",
    34: "0",
    35: "-54",
    36: "60",
    37: "38",
    38: "0",
    39: "0",
    40: "0",
    41: "0",
    42: "0",
    43: "50",
    44: "20",
    45: "1.5",
    46: "20",
    47: "0",
    48: "200",
    49: "1",
    50: "1",
    51: "1",
    52: "3000",
    53: "1",
    54: "1",
    55: "3000",
    56: "200",
    57: "0",
    58: "10",
    59: "1",
    60: "500",
    61: "0",
    62: "200",
    63: "20",
    64: "200",
    65: "0",
    100: "640",
    101: "640",
    102: "640",
    103: "720",
    110: "5000",
    111: "5000",
    112: "3500",
    113: "5000",
    120: "400",
    121: "400",
    122: "280",
    123: "100",
    130: "200.000",
    131: "200.000",
    132: "200.000",
    133: "200.000",
    150: "0",
    151: "0",
    152: "0",
    153: "0",
    154: "0",
    155: "0",
    156: "0",
    157: "0",
    158: "0",
    159: "0",
    160: "0",
    161: "0",
    200: "0",
    201: "0",
    202: "0",
    210: "2.000",
    211: "0.000",
    212: "0.000",
    213: "-1.000",
    214: "10.000",
    215: "10.000",
    216: "-1.000",
    217: "20.000",
    218: "20.000",
    219: "-1.000",
    220: "30.000",
    221: "30.000",
    222: "-1.000",
    223: "40.000",
    224: "40.000",
    225: "-1.000",
    226: "50.000",
    227: "50.000",
    228: "2.000",
    229: "0.000",
    230: "0.000",
    231: "-1.000",
    232: "10.000",
    233: "10.000",
    234: "-1.000",
    235: "20.000",
    236: "20.000",
    237: "-1.000",
    238: "30.000",
    239: "30.000",
    240: "-1.000",
    241: "40.000",
    242: "40.000",
    243: "-1.000",
    244: "50.000",
    245: "50.000",
    246: "0.000",
    247: "0.000",
    248: "0.000",
    249: "0.000",
    250: "0.000",
    251: "0.000",
    252: "0.000",
    253: "0.000",
    254: "0.000",
    255: "0",
    256: "0",
    257: "0,0,0,0",
}

# 产测工具初始化时写入的值。未列出的编号产测不改，界面该列留空。
MACHINE_PARAM_PROD_INIT: dict[int, str] = {
    1: "25",
    2: "0",
    3: "0",
    4: "0",
    5: "0",
    6: "0",
    10: "2",
    11: "0.010",
    12: "0.002",
    13: "0",
    20: "0",
    21: "1",
    22: "1",
    23: "0",
    24: "50",
    25: "500",
    26: "250",
    27: "3",
    30: "18000",
    31: "0",
    32: "0",
    36: "60",
    46: "20",
    47: "0",
    48: "200",
    49: "1",
    50: "1",
    51: "0",
    52: "3000",
    53: "0",
    54: "0",
    55: "3000",
    56: "4000",
    57: "0",
    58: "10",
    59: "1",
    60: "500",
    61: "1",
    62: "200",
    64: "6000",
    100: "640",
    101: "640",
    102: "640",
    103: "720",
    110: "5000",
    111: "5000",
    112: "3500",
    113: "5000",
    120: "400",
    121: "400",
    122: "280",
    123: "400",
    130: "200.000",
    131: "200.000",
    132: "200.000",
    133: "200.000",
    255: "2",
}

# 海外机必须与产测初始化一致的参数。核对开关只报这些，其余产测初值仍在表里展示。
OVERSEAS_PROD_CHECK_NUMS: tuple[int, ...] = (
    27,  # 3
    36,  # 60
    51,  # 0
    53,  # 0
    54,  # 0
    56,  # 4000
    57,  # 0
    59,  # 1
    61,  # 1
    64,  # 6000
)

MACHINE_PARAM_DBG_HELP = (
    "DEBUG：$DBG=目标=值（正式版未加此功能，特调联系固件）。"
    "例：$DBG=ST=20 主轴温度，"
    "$DBG=A=1 报警(不含特殊24)，"
    "$DBG=A=24-1-1 英威腾，$DBG=A=24-0-1 惠腾，"
    "$DBG=1=1 改 MS 位"
)

_RE_DOLLAR_SETTING = re.compile(r"^\s*\$([0-9]+)\s*=\s*(.*)\s*$")
_RE_DBG_SETTING = re.compile(
    r"^\s*\$DBG\s*=\s*([A-Za-z]+|\d+)\s*=\s*(.*)\s*$", re.IGNORECASE
)
_RE_C_THERMAL = re.compile(r"^\s*\$C\s*=\s*(.*)\s*$")


def iter_machine_param_spec_rows() -> list[tuple[int, str]]:
    """协议表全部 ``$N`` 项：(参号, 说明文案)，供界面预填列表。"""
    return list(_MACHINE_PARAM_ROWS)


def machine_param_default(num: int) -> str:
    """协议表默认值；未列出则空串。"""
    return MACHINE_PARAM_DEFAULTS.get(int(num), "")


def machine_param_prod_init(num: int) -> str:
    """产测工具初始化默认值；该编号不初始化则空串。"""
    return MACHINE_PARAM_PROD_INIT.get(int(num), "")


def overseas_prod_restore_assignments() -> list[tuple[int, str]]:
    """海外重点参数要写回的产测初始化值。空值不写。"""
    rows: list[tuple[int, str]] = []
    for num in OVERSEAS_PROD_CHECK_NUMS:
        val = machine_param_prod_init(num).strip()
        if val:
            rows.append((int(num), val))
    return rows


def overseas_prod_restore_pending(values: dict[int, str]) -> list[tuple[int, str]]:
    """只保留当前值与产测初始化不同、或还没读到的项。已一致的不再下发。"""
    pending: list[tuple[int, str]] = []
    for num, val in overseas_prod_restore_assignments():
        raw = values.get(num)
        actual = "" if raw is None else _setting_value_only(str(raw))
        if actual and actual != "—" and machine_param_values_equal(actual, val):
            continue
        pending.append((num, val))
    return pending


# 复位返回行程。变化量要同步到刀库坐标的 X/Y。
HOMING_PULLBACK_PARAM = 27


def magazine_xy_param_nums() -> tuple[int, ...]:
    """刀库竖着、横着各 5 把刀和对刀仪的 X、Y 参号。Z 不在其中。"""
    nums: list[int] = []
    for start in (210, 228):
        for slot in range(6):
            base = start + slot * 3
            nums.append(base)
            nums.append(base + 1)
    return tuple(nums)


MAGAZINE_XY_PARAM_NUMS: tuple[int, ...] = magazine_xy_param_nums()


def homing_pullback_delta(old_pullback: str, new_pullback: str) -> Decimal | None:
    """$27 新值减旧值。5 改到 3 得到 -2。不是数字或没有变化时返回 None。"""
    old_text = _setting_value_only(old_pullback)
    new_text = _setting_value_only(new_pullback)
    if not old_text or not new_text or old_text == "—" or new_text == "—":
        return None
    try:
        old_d = Decimal(old_text)
        new_d = Decimal(new_text)
    except InvalidOperation:
        return None
    if old_d == new_d:
        return None
    return new_d - old_d


def _format_shifted_coord(original: str, delta: Decimal) -> str | None:
    """坐标加上变化量，至少保留 3 位小数。"""
    try:
        old = Decimal(_setting_value_only(original))
    except InvalidOperation:
        return None
    exp = old.as_tuple().exponent
    places = -exp if isinstance(exp, int) and exp < 0 else 0
    places = max(places, 3)
    new = (old + delta).quantize(Decimal(1).scaleb(-places))
    return format(new, "f")


def shift_magazine_xy_for_pullback(
    values: dict[int, str],
    old_pullback: str,
    new_pullback: str,
) -> tuple[list[tuple[int, str]], list[int]]:
    """按 $27 的变化量改刀库 X/Y。

    竖着 $210–$226、横着 $228–$244：1–5 号刀和对刀仪的 X、Y 都加上
    （新行程 − 旧行程）。5 改到 3 时各减 2，Z 不动。
    返回（要写入的参号和值，未读到或无法解析的参号）。
    """
    delta = homing_pullback_delta(old_pullback, new_pullback)
    if delta is None:
        return [], []
    updates: list[tuple[int, str]] = []
    missing: list[int] = []
    for num in MAGAZINE_XY_PARAM_NUMS:
        raw = values.get(num)
        actual = "" if raw is None else _setting_value_only(str(raw))
        if not actual or actual == "—":
            missing.append(num)
            continue
        formatted = _format_shifted_coord(actual, delta)
        if formatted is None:
            missing.append(num)
            continue
        updates.append((num, formatted))
    return updates, missing


def prod_init_is_set(num: int) -> bool:
    """产测初始化有值才参与核对。空列不对比。"""
    return bool(str(machine_param_prod_init(num)).strip())


class MachineParamProdDiff(NamedTuple):
    """一条当前值与产测初始化不一致的参数。"""

    num: int
    actual: str
    expected: str
    summary: str


def machine_param_values_equal(actual: str, expected: str) -> bool:
    """两边数值相同则真。都能按十进制解析时忽略小数尾零（10.000 与 10）。"""
    left = _setting_value_only(actual)
    right = _setting_value_only(expected)
    if left == right:
        return True
    try:
        return Decimal(left) == Decimal(right)
    except InvalidOperation:
        return False


def _machine_param_short_summary(num: int) -> str:
    """参数说明的短标题，供差异弹框使用。"""
    desc = MACHINE_PARAM_DOLLAR_DESC.get(int(num), "")
    desc = re.sub(r"^\$\d+\s*", "", desc).strip()
    for sep in ("。", "；", "（"):
        idx = desc.find(sep)
        if idx > 0:
            desc = desc[:idx].strip()
            break
    return desc


def diff_machine_params_vs_prod_init(values: dict[int, str]) -> list[MachineParamProdDiff]:
    """对比已读数值与产测初始化。产测初始化为空、或本次没读到的编号不计入。"""
    diffs: list[MachineParamProdDiff] = []
    for num in sorted(MACHINE_PARAM_PROD_INIT):
        if not prod_init_is_set(num) or num not in values:
            continue
        actual = _setting_value_only(str(values[num]))
        if not actual or actual == "—":
            continue
        expected = MACHINE_PARAM_PROD_INIT[num]
        if machine_param_values_equal(actual, expected):
            continue
        diffs.append(
            MachineParamProdDiff(
                num=num,
                actual=actual,
                expected=expected,
                summary=_machine_param_short_summary(num),
            )
        )
    return diffs


def diff_overseas_prod_check(values: dict[int, str]) -> list[MachineParamProdDiff]:
    """海外重点参数与产测初始化的差异。产测初始化为空的不对比；没读到的记为「未读到」。"""
    diffs: list[MachineParamProdDiff] = []
    for num in OVERSEAS_PROD_CHECK_NUMS:
        if not prod_init_is_set(num):
            continue
        expected = machine_param_prod_init(num)
        summary = _machine_param_short_summary(num)
        raw = values.get(num)
        actual = "" if raw is None else _setting_value_only(str(raw))
        if not actual or actual == "—":
            diffs.append(MachineParamProdDiff(num, "未读到", expected, summary))
            continue
        if machine_param_values_equal(actual, expected):
            continue
        diffs.append(MachineParamProdDiff(num, actual, expected, summary))
    return diffs


def format_prod_init_diff_report(diffs: Iterable[MachineParamProdDiff]) -> str:
    """把产测初始化差异格式化成多行文本。"""
    rows = list(diffs)
    lines = [f"与产测初始化不一致，共 {len(rows)} 项：", ""]
    for row in rows:
        title = f"${row.num}"
        if row.summary:
            title += f"  {row.summary}"
        lines.append(title)
        lines.append(f"    当前：{row.actual}")
        lines.append(f"    产测初始化：{row.expected}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def format_machine_param_value_note(num: int) -> str:
    """说明，并附协议默认；产测初始值与默认不同时一并写出。"""
    # $3 不附协议说明，回包保持 $3=值 本身。
    if int(num) == 3:
        return ""
    desc = MACHINE_PARAM_DOLLAR_DESC.get(int(num), "")
    bits: list[str] = []
    default = machine_param_default(num)
    prod = machine_param_prod_init(num)
    if default:
        bits.append(f"默认 {default}")
    if prod and prod != default:
        bits.append(f"产测初始化 {prod}")
    suffix = f"（{'；'.join(bits)}）" if bits else ""
    if desc:
        return f"{desc}{suffix}"
    return suffix


def annotate_machine_param_text(text: str) -> str:
    """给 ``$$`` 回包里的 ``$N=值`` / ``$C=`` / ``$DBG=`` 行补上协议说明。"""
    if not text:
        return text
    had_trailing_nl = text.endswith("\n")
    out_lines: list[str] = []
    for line in text.splitlines():
        note = _note_for_param_line(line.strip())
        if note and "—" not in line and note not in line:
            out_lines.append(f"{line.rstrip()}    — {note}")
        else:
            out_lines.append(line)
    result = "\n".join(out_lines)
    if had_trailing_nl:
        result += "\n"
    return result


def _note_for_param_line(line: str) -> str:
    """单行参数回包的协议说明；不是参数行则空串。"""
    if not line:
        return ""
    dbg = parse_dbg_setting(line)
    if dbg is not None:
        return format_dbg_explain(dbg[0], dbg[1])
    matched = _RE_DOLLAR_SETTING.match(line)
    if matched:
        num = int(matched.group(1), 10)
        val = (matched.group(2) or "").strip()
        note = format_machine_param_value_note(num)
        if num == 257:
            thermal = explain_spindle_thermal_comp(val, write=True)
            return f"{note}；{thermal}" if note else thermal
        return note
    thermal_read = _RE_C_THERMAL.match(line)
    if thermal_read:
        return explain_spindle_thermal_comp((thermal_read.group(1) or "").strip(), write=False)
    return ""


def explain_spindle_thermal_comp(value: str, *, write: bool) -> str:
    """解释 ``$257`` / ``$C`` 的 ``xx,yy,zz,ii``（组数、索引、温度、延伸量）。"""
    verb = "写" if write else "读"
    parts = [p.strip() for p in (value or "").split(",")]
    hint = "格式 xx,yy,zz,ii：组数0-100（0清除），索引1-100，温度，延伸量"
    if len(parts) != 4 or any(p == "" for p in parts):
        return f"{verb}主轴热延伸补偿：{hint}"
    xx, yy, zz, ii = parts
    if xx == "0":
        return f"{verb}主轴热延伸补偿：组数 0，清除或无已存参数（{xx},{yy},{zz},{ii}）"
    return f"{verb}主轴热延伸补偿：共 {xx} 组，第 {yy} 组，温度 {zz}，延伸量 {ii}"


def parse_dbg_setting(line: str) -> tuple[int | str, str] | None:
    """解析 ``$DBG=目标=值``（MS 位 / ST / A）；不符则 None。"""
    m = _RE_DBG_SETTING.match(line or "")
    if not m:
        return None
    key = (m.group(1) or "").strip()
    val = (m.group(2) or "").strip()
    if key.isdigit():
        return int(key, 10), val
    return key.upper(), val


def format_dbg_explain(target: int | str, value: str) -> str:
    """``$DBG`` 一行释义：MS 位、主轴温度或 Alarm。"""
    key = str(target).strip()
    key_u = key.upper()
    if key_u == "ST":
        return f"MS模式 DEBUG：将主轴温度改为 {value}°"
    if key_u == "A":
        if str(value).startswith("24"):
            return f"MS模式 DEBUG：设置变频器 Alarm:{value}"
        return f"MS模式 DEBUG：设置 Alarm:{value}"
    if key.isdigit():
        bit = int(key, 10)
        from core.cnc4_protocol import ms_status_bit_label

        name = ms_status_bit_label(bit)
        if name:
            return f"MS模式 DEBUG：将 MS 位 {bit}（{name}）改为 {value}"
        return f"MS模式 DEBUG：将 MS 位 {bit} 改为 {value}"
    return f"MS模式 DEBUG：将 {key} 改为 {value}"


def _setting_value_only(value: str) -> str:
    """去掉行尾协议说明，只留 ``$N=`` 后的数值。"""
    text = (value or "").strip()
    if "—" in text:
        text = text.split("—", 1)[0].strip()
    return text


def parse_dollar_settings_from_lines(lines: Iterable[str]) -> dict[int, str]:
    """从 ``$N=值`` 文本行解析参号→值。"""
    out: dict[int, str] = {}
    for raw in lines:
        line = (raw or "").strip()
        if not line:
            continue
        m = _RE_DOLLAR_SETTING.match(line)
        if m:
            out[int(m.group(1), 10)] = _setting_value_only(m.group(2) or "")
    return out


def parse_dollar_settings_from_rx(data: bytes) -> dict[int, str]:
    """从原始串口缓冲（FE FE…FA）、WiFi ASCII HEX 或混合显示文本中提取 ``$N=值``。"""
    return parse_dollar_settings_from_lines(_iter_candidate_text_lines(data))


# 协议表默认：$33=-55，$34=0，$35=-54。还没读到 $$ 时分中用这组。
DEFAULT_PROBE_SPINDLE_OFFSET = (-55.0, 0.0, -54.0)


def remember_probe_spindle_offsets(values: dict | None) -> None:
    """把 $$ 里的 $33/$34/$35 记到 machstate，供分中设工件零点。"""
    if not values:
        return
    from common.state import machstate

    for num, attr in (
        (33, "probe_offset_x"),
        (34, "probe_offset_y"),
        (35, "probe_offset_z"),
    ):
        if num not in values:
            continue
        try:
            setattr(machstate, attr, float(values[num]))
        except (TypeError, ValueError):
            continue


def probe_spindle_offsets() -> tuple[float, float, float]:
    """当前探针主轴偏移 ($33, $34, $35)；没读到的轴用协议表默认。"""
    from common.state import machstate

    out: list[float] = []
    for attr, default in zip(
        ("probe_offset_x", "probe_offset_y", "probe_offset_z"),
        DEFAULT_PROBE_SPINDLE_OFFSET,
    ):
        raw = getattr(machstate, attr, None)
        if raw is None:
            out.append(float(default))
            continue
        try:
            out.append(float(raw))
        except (TypeError, ValueError):
            out.append(float(default))
    return out[0], out[1], out[2]


def _ascii_hex_to_bytes(data: bytes) -> bytes | None:
    """????? ASCII ????????????"""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    compact = "".join(text.split())
    if not compact or len(compact) % 2 != 0:
        return None
    if not all(c in "0123456789ABCDEFabcdef" for c in compact):
        return None
    try:
        decoded = bytes.fromhex(compact)
    except ValueError:
        return None
    return decoded if decoded and decoded != data else None


def _embedded_ascii_hex_blobs(data: bytes) -> list[bytes]:
    """??????????? ASCII ??????"""
    try:
        text = data.decode("utf-8", errors="ignore")
    except Exception:
        return []
    blobs: list[bytes] = []
    for m in re.finditer(
        r"(?:(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?![0-9A-Fa-f])[\s\r\n]+){8,}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])",
        text,
    ):
        compact = "".join(m.group(0).split())
        if len(compact) % 2 != 0:
            continue
        try:
            decoded = bytes.fromhex(compact)
        except ValueError:
            continue
        if decoded and decoded != data and decoded not in blobs:
            blobs.append(decoded)
    return blobs


def _iter_fe_fe_payload_bytes(data: bytes) -> list[bytes]:
    """????????? CRC ??? FE FE ????"""
    payloads: list[bytes] = []
    index = 0
    n = len(data)
    while index < n:
        if index + 1 < n and data[index] == 0xFE and data[index + 1] == 0xFE:
            if index + 5 > n:
                index += 1
                continue
            payload_length = data[index + 4]
            expected_length = 8 + payload_length
            if index + expected_length > n:
                index += 1
                continue
            frame = data[index : index + expected_length]
            if frame[-1] != 0xFA:
                index += 1
                continue
            crc_calc = calculate_crc(frame[: 5 + payload_length])
            crc_recv = (frame[5 + payload_length] << 8) | frame[5 + payload_length + 1]
            if crc_calc != crc_recv:
                index += 1
                continue
            payloads.append(frame[5 : 5 + payload_length])
            index += expected_length
        else:
            index += 1
    return payloads


def _iter_candidate_text_lines(data: bytes) -> list[str]:
    """?????HEX ???????????????"""
    lines: list[str] = []
    candidates: list[bytes] = []
    queue = [data]
    while queue:
        candidate = queue.pop(0)
        if not candidate or candidate in candidates:
            continue
        candidates.append(candidate)

        try:
            text = candidate.decode("utf-8", errors="replace")
        except Exception:
            text = ""
        for ln in text.replace("\r\n", "\n").split("\n"):
            t = ln.strip()
            if t:
                lines.append(t)

        decoded = _ascii_hex_to_bytes(candidate)
        if decoded and decoded not in candidates:
            queue.append(decoded)
        for decoded_blob in _embedded_ascii_hex_blobs(candidate):
            if decoded_blob and decoded_blob not in candidates:
                queue.append(decoded_blob)
        for payload in _iter_fe_fe_payload_bytes(candidate):
            if payload and payload not in candidates:
                queue.append(payload)
    return lines


def iter_fe_fe_payload_text_lines(data: bytes) -> list[str]:
    """
    从原始字节中扫描 FE FE…FA 帧，将各帧 UTF-8 载荷按行拆出（去空行），顺序与线上帧一致。
    仅 CRC 校验通过的帧参与输出。
    """
    lines: list[str] = []
    index = 0
    n = len(data)
    while index < n:
        if index + 1 < n and data[index] == 0xFE and data[index + 1] == 0xFE:
            if index + 5 > n:
                index += 1
                continue
            payload_length = data[index + 4]
            expected_length = 8 + payload_length
            if index + expected_length > n:
                index += 1
                continue
            frame = data[index : index + expected_length]
            if frame[-1] != 0xFA:
                index += 1
                continue
            crc_calc = calculate_crc(frame[: 5 + payload_length])
            crc_recv = (frame[5 + payload_length] << 8) | frame[5 + payload_length + 1]
            if crc_calc != crc_recv:
                index += 1
                continue
            payload = frame[5 : 5 + payload_length]
            try:
                s = payload.decode("utf-8")
            except UnicodeDecodeError:
                s = payload.decode("utf-8", errors="replace")
            for ln in s.replace("\r\n", "\n").split("\n"):
                t = ln.strip()
                if t:
                    lines.append(t)
            index += expected_length
        else:
            index += 1
    return lines


def format_machine_param_lines(lines: Iterable[str]) -> str:
    """
    将 ``$N=值`` / ``ok`` 等行格式化为「测试结果」追加块。
    """
    out: list[str] = []
    out.append("=== 机器参数($$)逐项说明 ===\n")
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if low == "ok":
            out.append("  ok\n")
            out.append("      （参数列表结束；固件约定）\n")
            continue
        dbg = parse_dbg_setting(line)
        if dbg is not None:
            bit, val = dbg
            out.append(f"  $DBG={bit}={val}\n")
            out.append(f"      {format_dbg_explain(bit, val)}\n")
            continue
        m = _RE_DOLLAR_SETTING.match(line)
        if m:
            num = int(m.group(1), 10)
            val = (m.group(2) or "").strip()
            note = format_machine_param_value_note(num)
            out.append(f"  ${num} = {val}\n")
            if note:
                out.append(f"      {note}\n")
            else:
                out.append("      （当前协议表未列出该项说明）\n")
            if num == 257:
                out.append(f"      {explain_spindle_thermal_comp(val, write=True)}\n")
            continue
        c_m = _RE_C_THERMAL.match(line)
        if c_m:
            val = (c_m.group(1) or "").strip()
            out.append(f"  $C = {val}\n")
            out.append(f"      {explain_spindle_thermal_comp(val, write=False)}\n")
            continue
        out.append(f"  {line}\n")
    return "".join(out)
