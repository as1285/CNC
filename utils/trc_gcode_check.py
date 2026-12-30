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
