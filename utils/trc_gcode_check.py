# -*- coding: utf-8 -*-
"""刀具半径补偿（TRC / G40·G41·G42）G 代码语法校验。

对齐《刀具磨损补偿（半径补偿）几何算法交付文档》§3 小屏/PC 侧规则：

1. 开启补偿（G41/G42）或取消补偿（G40）的**第一个运动**不能是 G02/G03。
2. G41/G42 开启期间不能修改平面（当前仅支持 G17；禁止 G18/G19）。
3. G41/G42 开启必须带有效刀号（``D``，本机 1–5，对应 ``$246``–``$250`` 磨损量）。
4. 补偿开启期间不能切换左右刀补（不可直接 G41↔G42，须先 G40）。

磨损量语义（文档需求）：``G41 X_ Y_ D1`` 读 1 号刀磨损量，取负作为半径传入 TRC。
本模块只做语法/模态校验，不调用固件 ``trc_step``。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

# 本机刀号范围（与 $246–$250 对应）
VALID_TOOL_D_MIN = 1
VALID_TOOL_D_MAX = 5

_COMMENT_RE = re.compile(r"\([^)]*\)|;.*$")
_WORD_RE = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")


@dataclass
class TrcCheckIssue:
    """单条 TRC 语法问题。"""

    line_no: int
    code: str
    message: str
    line_text: str = ""

    def format(self) -> str:
        """格式化为「第 N 行: …」文案。"""
        snippet = (self.line_text or "").strip()
        if len(snippet) > 80:
            snippet = snippet[:80] + "…"
        head = f"第 {self.line_no} 行"
        if snippet:
            head = f"{head}: {snippet}"
        return f"{head}  →  [{self.code}] {self.message}"


@dataclass
class TrcCheckResult:
    """TRC 语法校验结果。"""

    ok: bool
    issues: list[TrcCheckIssue] = field(default_factory=list)
    lines_checked: int = 0

    def error_strings(self) -> list[str]:
        """问题列表转字符串。"""
        return [i.format() for i in self.issues]


@dataclass
class _LineWords:
    """一行解析出的 G/D 字与运动类型标记。"""

    g_codes: list[int] = field(default_factory=list)
    d_values: list[float] = field(default_factory=list)
    has_xyza: bool = False
    raw: str = ""


def _strip_comments(line: str) -> str:
    """去掉括号注释与分号注释。"""
    return _COMMENT_RE.sub(" ", line).strip()


def _parse_line_words(line: str) -> _LineWords | None:
    """解析一行 G 代码字；空行返回 None。"""
    s = _strip_comments(line)
    if not s:
        return None
    out = _LineWords(raw=line.rstrip("\n"))
    for letter, num_s in _WORD_RE.findall(s):
        L = letter.upper()
        try:
            val = float(num_s)
        except ValueError:
            continue
        if L == "G":
            # G02.1 等：取整数部分作模态粗分
            out.g_codes.append(int(val))
        elif L == "D":
            out.d_values.append(val)
        elif L in ("X", "Y", "Z", "A", "I", "J", "K", "R"):
            out.has_xyza = True
    return out


def _is_arc_motion(g_modal: int | None, line_gs: list[int]) -> bool:
    """本行是否为圆弧运动（本行显式 G2/G3，或模态保持且本行有轴字）。"""
    if any(g in (2, 3) for g in line_gs):
        return True
    if g_modal in (2, 3) and not any(g in (0, 1, 2, 3) for g in line_gs):
        # 模态圆弧下带轴字的后续行也算圆弧运动
        return True
    return False


def _is_linear_or_rapid(g_modal: int | None, line_gs: list[int]) -> bool:
    """本行是否为直线/快速运动。"""
    if any(g in (0, 1) for g in line_gs):
        return True
    if g_modal in (0, 1) and not any(g in (0, 1, 2, 3) for g in line_gs):
        return True
    return False


def _has_motion(words: _LineWords, motion_modal: int | None) -> bool:
    """本行是否产生实际运动（含模态延续）。"""
    line_gs = words.g_codes
    if any(g in (0, 1, 2, 3) for g in line_gs):
        return words.has_xyza or any(g in (2, 3) for g in line_gs)
    if motion_modal in (0, 1, 2, 3) and words.has_xyza:
        return True
    return False


def validate_trc_gcode(
    text: str,
    *,
    valid_d_min: int = VALID_TOOL_D_MIN,
    valid_d_max: int = VALID_TOOL_D_MAX,
) -> TrcCheckResult:
    """按文档 §3 对 G40/G41/G42 做模态语法校验。"""
    issues: list[TrcCheckIssue] = []
    checked = 0

    # 补偿模态：None=未知/关，40=关，41=左，42=右
    comp_modal: int | None = 40
    plane_modal: int | None = 17  # 默认 G17
    motion_modal: int | None = None
    # 开启或取消后，等待「第一个运动」必须是直线/快速
    pending_first_motion: str | None = None  # "on" | "off" | None

    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for line_no, raw in enumerate(raw_lines, 1):
        words = _parse_line_words(raw)
        if words is None:
            continue
        checked += 1
        gs = words.g_codes

        # —— 平面 ——
        if any(g in (17, 18, 19) for g in gs):
            new_plane = next(g for g in gs if g in (17, 18, 19))
            if comp_modal in (41, 42) and new_plane != 17:
                issues.append(
                    TrcCheckIssue(
                        line_no,
                        "TRC_PLANE",
                        "G41/G42 开启期间不能修改平面（当前仅支持 G17）",
                        words.raw,
                    )
                )
            elif comp_modal in (41, 42) and new_plane != plane_modal and new_plane != 17:
                issues.append(
                    TrcCheckIssue(
                        line_no,
                        "TRC_PLANE",
                        "G41/G42 开启期间不能修改平面（当前仅支持 G17）",
                        words.raw,
                    )
                )
            plane_modal = new_plane
            if plane_modal in (18, 19) and comp_modal in (41, 42):
                # 已在上面报过错；保持状态
                pass

        # —— 补偿模态字 ——
        comp_in_line = [g for g in gs if g in (40, 41, 42)]
        if len(comp_in_line) > 1:
            issues.append(
                TrcCheckIssue(
                    line_no,
                    "TRC_COMP_MULTI",
                    "同一行不能同时出现多个 G40/G41/G42",
                    words.raw,
                )
            )

        for cg in comp_in_line:
            if cg in (41, 42):
                if comp_modal in (41, 42) and cg != comp_modal:
                    issues.append(
                        TrcCheckIssue(
                            line_no,
                            "TRC_SIDE_SWITCH",
                            "补偿开启期间不能切换左右刀补（须先 G40 再开另一侧）",
                            words.raw,
                        )
                    )
                # 有效刀号 D
                if not words.d_values:
                    # 允许沿用上一刀号？文档要求「开启必须带有效刀号」——开启行必须带 D
                    issues.append(
                        TrcCheckIssue(
                            line_no,
                            "TRC_NO_D",
                            "G41/G42 开启必须带有效刀号 D（本机 D1–D5，对应 $246–$250）",
                            words.raw,
                        )
                    )
                else:
                    d = words.d_values[-1]
                    d_i = int(d) if float(d).is_integer() else None
                    if d_i is None or d_i < valid_d_min or d_i > valid_d_max:
                        issues.append(
                            TrcCheckIssue(
                                line_no,
                                "TRC_BAD_D",
                                f"刀号 D={d} 无效（有效范围 {valid_d_min}–{valid_d_max}）",
                                words.raw,
                            )
                        )
                if plane_modal not in (None, 17):
                    issues.append(
                        TrcCheckIssue(
                            line_no,
                            "TRC_PLANE",
                            "开启刀补时平面须为 G17（当前仅支持 G17）",
                            words.raw,
                        )
                    )
                pending_first_motion = "on"
                comp_modal = cg
            elif cg == 40:
                if comp_modal in (41, 42):
                    pending_first_motion = "off"
                comp_modal = 40

        # —— 运动模态更新 ——
        motion_in_line = [g for g in gs if g in (0, 1, 2, 3)]
        if motion_in_line:
            motion_modal = motion_in_line[-1]

        # —— 第一个运动限制 ——
        if pending_first_motion and _has_motion(words, motion_modal):
            is_arc = _is_arc_motion(motion_modal, gs)
            if is_arc:
                what = (
                    "开启补偿"
                    if pending_first_motion == "on"
                    else "取消补偿"
                )
                issues.append(
                    TrcCheckIssue(
                        line_no,
                        "TRC_FIRST_MOTION_ARC",
                        f"{what}后的第一个运动不能是 G02/G03 圆弧插补",
                        words.raw,
                    )
                )
            pending_first_motion = None

        # 补偿中又改平面（本行同时有 G18 且无在前面处理到的边界）
        if comp_modal in (41, 42) and any(g in (18, 19) for g in gs):
            # 已在平面段处理
            pass

    return TrcCheckResult(ok=(len(issues) == 0), issues=issues, lines_checked=checked)


# ---------------------------------------------------------------------------
# 测试用例目录（文档对齐）：供自测与人工联调用例清单
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TrcTestCase:
    """一条可执行/可核对的测试用例描述。"""

    id: str
    category: str
    title: str
    gcode: str | None = None
    expect_ok: bool | None = None
    expect_codes: tuple[str, ...] = ()
    firmware_err: int | None = None
    notes: str = ""


def trc_test_catalog() -> list[TrcTestCase]:
    """交付文档对齐的测试用例全集（语法 + 外侧/核错误码 + 几何场景提纲）。"""
    cases: list[TrcTestCase] = [
        # —— §3 语法：通过 ——
        TrcTestCase(
            "SYN-01",
            "语法",
            "G41+D 后直线开启，再直线，G40 后直线取消",
            gcode="G17 G90\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0 F500\nG40 X30 Y0\n",
            expect_ok=True,
        ),
        TrcTestCase(
            "SYN-02",
            "语法",
            "G42+D 开启合法",
            gcode="G17\nG0 X0 Y0\nG42 D2 X5 Y0\nG1 X15 Y0\nG40 X20 Y0\n",
            expect_ok=True,
        ),
        TrcTestCase(
            "SYN-03",
            "语法",
            "刀补中允许直线后接圆弧（非开启/取消的第一运动）",
            gcode="G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0\nG2 X30 Y10 I0 J10\nG1 X35 Y10\nG40 X40 Y10\n",
            expect_ok=True,
        ),
        # —— §3 语法：失败 ——
        TrcTestCase(
            "SYN-10",
            "语法",
            "开启后第一运动为 G02 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 D1\nG2 X10 Y10 I5 J0\n",
            expect_ok=False,
            expect_codes=("TRC_FIRST_MOTION_ARC",),
        ),
        TrcTestCase(
            "SYN-11",
            "语法",
            "开启后第一运动为 G03 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 D1\nG3 X10 Y0 I5 J0\n",
            expect_ok=False,
            expect_codes=("TRC_FIRST_MOTION_ARC",),
        ),
        TrcTestCase(
            "SYN-12",
            "语法",
            "取消后第一运动为圆弧 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0\nG40\nG2 X30 Y10 I0 J10\n",
            expect_ok=False,
            expect_codes=("TRC_FIRST_MOTION_ARC",),
        ),
        TrcTestCase(
            "SYN-13",
            "语法",
            "刀补中切 G18 平面 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG18\nG1 X20 Y0\n",
            expect_ok=False,
            expect_codes=("TRC_PLANE",),
        ),
        TrcTestCase(
            "SYN-14",
            "语法",
            "G41 无 D 字 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 X10 Y0\n",
            expect_ok=False,
            expect_codes=("TRC_NO_D",),
        ),
        TrcTestCase(
            "SYN-15",
            "语法",
            "D 超范围（D6）→ 拒",
            gcode="G17\nG0 X0 Y0\nG41 D6 X10 Y0\n",
            expect_ok=False,
            expect_codes=("TRC_BAD_D",),
        ),
        TrcTestCase(
            "SYN-16",
            "语法",
            "G41 开启后直接 G42 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0\nG42 D1 X30 Y0\n",
            expect_ok=False,
            expect_codes=("TRC_SIDE_SWITCH",),
        ),
        TrcTestCase(
            "SYN-17",
            "语法",
            "G41→G40→G42 合法切换",
            gcode="G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0\nG40 X25 Y0\nG42 D2 X30 Y0\nG1 X40 Y0\nG40 X50 Y0\n",
            expect_ok=True,
        ),
        # —— 磨损量 / 参数 ——
        TrcTestCase(
            "WEAR-01",
            "磨损参数",
            "D1 对应 $246，磨损量取负作半径（联机核对）",
            notes="写 $246=0.05 后 G41…D1，固件应把 R=-0.05 传入 trc；观察刀心偏置方向与量级",
        ),
        TrcTestCase(
            "WEAR-02",
            "磨损参数",
            "D5 对应 $250",
            notes="写 $250 后 G42…D5，核对刀号与偏置半径映射",
        ),
        # —— process_xyz 外侧错误码（文档 §5.1）——
        TrcTestCase(
            "PROC-OK",
            "外侧错误码",
            "PROCESS_OK=0 全点处理完成",
            firmware_err=0,
            notes="预读前后点齐全的直线折线，process_xyz 返回 0",
        ),
        TrcTestCase(
            "PROC-2001",
            "外侧错误码",
            "PROCESS_ERR_NO_PREV=2001 刀补首点缺前一编程点",
            firmware_err=2001,
            notes="仅 1 点且 G41/G42，无前点",
        ),
        TrcTestCase(
            "PROC-2002",
            "外侧错误码",
            "PROCESS_ERR_NO_NEXT=2002 刀补末点缺后一编程点",
            firmware_err=2002,
            notes="末点仍为 G41/G42 且无后点（n<=3 预读边界）",
        ),
        TrcTestCase(
            "PROC-3302",
            "外侧错误码",
            "PROCESS_ERR_BAD_ARGUMENT=3302 空指针或 count≤0",
            firmware_err=3302,
        ),
        # —— TRC 核错误码（文档 §5.2）——
        TrcTestCase(
            "TRC-OK",
            "核错误码",
            "TRC_OK=0",
            firmware_err=0,
        ),
        TrcTestCase(
            "TRC-3001",
            "核错误码",
            "TRC_ERR_INVALID_SEG_TYPE=3001 不支持的段类型组合",
            firmware_err=3001,
            notes="apply_obtuse_extend / corner_acute 非法 type",
        ),
        TrcTestCase(
            "TRC-3110",
            "核错误码",
            "TRC_ERR_INSIDE_PARALLEL=3110 内侧偏置线平行无交点",
            firmware_err=3110,
        ),
        TrcTestCase(
            "TRC-3111",
            "核错误码",
            "TRC_ERR_INSIDE_LINE_CIRCLE=3111 内侧线圆无有效交点",
            firmware_err=3111,
        ),
        TrcTestCase(
            "TRC-3112",
            "核错误码",
            "TRC_ERR_INSIDE_CIRCLE_CIRCLE=3112 内侧圆圆无有效交点",
            firmware_err=3112,
        ),
        TrcTestCase(
            "TRC-3210",
            "核错误码",
            "TRC_ERR_OBTUSE_PARALLEL=3210 钝角切向支撑线平行",
            firmware_err=3210,
        ),
        TrcTestCase(
            "TRC-3211",
            "核错误码",
            "TRC_ERR_OBTUSE_NO_HIT=3211 钝角延长线无交点",
            firmware_err=3211,
        ),
        TrcTestCase(
            "TRC-3301",
            "核错误码",
            "TRC_ERR_OUTPUT_FULL=3301 输出缓冲不足",
            firmware_err=3301,
            notes="path 超过 TRC_MAX_OUTPUT_SEGS",
        ),
        TrcTestCase(
            "TRC-3302",
            "核错误码",
            "TRC_ERR_BAD_ARGUMENT=3302 空指针或容量非法",
            firmware_err=3302,
        ),
        # —— 几何场景提纲（固件联调）——
        TrcTestCase(
            "GEO-L-LINE",
            "几何",
            "G41 直线折线钝角：刀心外侧延伸交接",
            notes="transition_mode=LINE；两侧偏置直线求交；核对 out_xy / path",
        ),
        TrcTestCase(
            "GEO-L-ACUTE",
            "几何",
            "G41 锐角：锐折 + acute_factor×|R| 延伸",
            notes="锐角拐角段数与延伸长度",
        ),
        TrcTestCase(
            "GEO-L-ARC-TRANS",
            "几何",
            "G41 钝角 + transition_mode=ARC：过渡弧",
            notes="刀心路径含 TRC_SEG_ARC 过渡",
        ),
        TrcTestCase(
            "GEO-R-MIRROR",
            "几何",
            "同轨迹 G42 与 G41 刀心相对名义路径镜像",
            notes="左右刀补对称性",
        ),
        TrcTestCase(
            "GEO-ARC-ARC",
            "几何",
            "圆弧→圆弧内侧/外侧交接",
            notes="触发 3112 或成功交接，依半径与夹角",
        ),
        TrcTestCase(
            "GEO-LINE-ARC",
            "几何",
            "直线→圆弧交接",
            notes="可能 3111；合法时 path 连续",
        ),
        TrcTestCase(
            "GEO-R-NEG",
            "几何",
            "磨损量为正时半径取负：偏置方向与「加大刀具」相反",
            notes="文档：磨损量取负作为传入半径",
        ),
    ]
    return cases


def iter_syntax_selftest_cases() -> Iterable[TrcTestCase]:
    """仅含可自动跑的语法用例。"""
    for c in trc_test_catalog():
        if c.gcode is not None and c.expect_ok is not None:
            yield c
