"""G 指令测试用例：按 GRBL 官方支持列表与示例生成可下发用例。

参考：
- https://github.com/gnea/grbl/blob/master/doc/markdown/commands.md
- https://github.com/grbl/grbl/wiki/G-Code-Examples
- https://www.sainsmart.com/blogs/news/grbl-v1-1-quick-reference

规则摘要：
- 不同模态组可写在同一行（如 ``G21 G17 G90 G94``）
- 同一模态组不能同行（如不可 ``G0 G1``）
- G53 必须与 G0/G1 同行
- G2/G3 的 IJK 在 GRBL 中为增量（G91.1）
- G81/G82/G83/G98/G99 标准 GRBL 不支持，仅作拒收探测
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Risk = Literal["safe", "caution", "dangerous"]
Expect = Literal["ok", "allow_error"]


@dataclass(frozen=True)
class GCodeCase:
    id: str
    group: str
    code: str
    lines: tuple[str, ...]
    desc: str
    risk: Risk = "safe"
    expect: Expect = "ok"

    @property
    def effective(self) -> bool:
        """标准 GRBL 可解析执行（非拒收探测）。"""
        return self.expect == "ok"


ALL_CODES_FROM_SPEC: tuple[str, ...] = (
    "G0",
    "G1",
    "G2",
    "G3",
    "G38.2",
    "G38.3",
    "G38.4",
    "G38.5",
    "G80",
    "G81",
    "G82",
    "G83",
    "G17",
    "G18",
    "G19",
    "G90",
    "G91",
    "G91.1",
    "G93",
    "G94",
    "G20",
    "G21",
    "G43.1",
    "G49",
    "G40",
    "G54",
    "G55",
    "G56",
    "G57",
    "G58",
    "G59",
    "G4",
    "G10",
    "G28",
    "G28.1",
    "G30",
    "G30.1",
    "G53",
    "G92",
    "G92.1",
    "G98",
    "G99",
)

MODAL_GROUPS: tuple[str, ...] = (
    "基本运动指令",
    "平面选择",
    "距离模式",
    "弧IJK距离模式",
    "进给速率模式",
    "单位选择",
    "长度补偿",
    "半径补偿",
    "坐标系选择",
    "其他运动指令",
    "固定循环返回点平面控制指令",
)


def _fmt(step: float) -> str:
    return f"{step:g}"


def build_cases(step_mm: float = 2.0, feed: float = 800.0) -> list[GCodeCase]:
    """按模态组生成符合 GRBL 语法的用例。"""
    s = max(0.1, float(step_mm))
    f = max(1.0, float(feed))
    sf = _fmt(s)
    ff = _fmt(f)
    # 半圆半径 = 步距/2，终点相对起点 (step, 0)，圆心相对起点 (step/2, 0)
    r = _fmt(s * 0.5)
    # 标准初始化：单位/平面/绝对/分进给（不同模态组，可同行）
    init = f"G21 G17 G90 G94"

    cases: list[GCodeCase] = []

    def add(
        cid: str,
        group: str,
        code: str,
        lines: list[str],
        desc: str,
        *,
        risk: Risk = "safe",
        expect: Expect = "ok",
    ) -> None:
        cases.append(
            GCodeCase(
                id=cid,
                group=group,
                code=code,
                lines=tuple(lines),
                desc=desc,
                risk=risk,
                expect=expect,
            )
        )

    # ----- 基本运动（GRBL Motion Modes）-----
    # 参考 gnea/grbl commands.md：同一模态组不可同行；G1/G2/G3 必须已定义 F（否则 error:22）
    g = "基本运动指令"
    add(
        "motion_g0",
        g,
        "G0",
        [init, "G91", f"G0 X{sf}", f"G0 X-{sf}", "G90"],
        "G0 快速定位（相对小行程后回退）",
    )
    add(
        "motion_g1",
        g,
        "G1",
        [init, "G91", f"G1 X{sf} F{ff}", f"G1 X-{sf}", "G90"],
        "G1 直线插补：首行须带 F（模态），否则 error:22",
    )
    # 半圆：终点相对 (step,0)，圆心相对起点 (step/2,0)；IJK 恒为增量（G91.1）
    add(
        "motion_g2",
        g,
        "G2",
        [
            init,
            "G91",
            f"G2 X{sf} Y0 I{r} J0 F{ff}",
            f"G3 X-{sf} Y0 I-{r} J0",
            "G90",
        ],
        "G2 顺圆弧 + G3 回程（I/J 增量圆心，须带 F）",
    )
    add(
        "motion_g3",
        g,
        "G3",
        [
            init,
            "G91",
            f"G3 X{sf} Y0 I{r} J0 F{ff}",
            f"G2 X-{sf} Y0 I-{r} J0",
            "G90",
        ],
        "G3 逆圆弧 + G2 回程（I/J 增量圆心，须带 F）",
    )
    for code, tip in (
        ("G38.2", "探针靠近，失败报错"),
        ("G38.3", "探针靠近，失败不报错"),
        ("G38.4", "探针远离，断开接触停止"),
        ("G38.5", "探针远离，失败不报错"),
    ):
        add(
            f"motion_{code.replace('.', '_')}",
            g,
            code,
            [init, "G91", f"{code} Z-{sf} F{ff}", "G90"],
            f"{tip}；须带轴字与 F（危险）",
            risk="dangerous",
            expect="allow_error",
        )
    add(
        "motion_g80",
        g,
        "G80",
        ["G80"],
        "G80 取消运动/固定循环模式（GRBL 支持，通常无动作）",
    )
    # 标准 GRBL 不支持固定循环；用完整钻孔行做「拒收」探测，避免裸 G83 语义不清
    for code, tip in (
        ("G81", "钻孔循环 G81"),
        ("G82", "钻孔带停留 G82"),
        ("G83", "深孔啄钻 G83"),
    ):
        add(
            f"motion_{code.lower()}",
            g,
            code,
            [init, f"{code} X0 Y0 Z-{sf} R{sf} F{ff}", "G80"],
            f"{tip}：标准 GRBL 不支持，预期 error:20；完整参数仅作协议探测",
            risk="caution",
            expect="allow_error",
        )

    # ----- 平面 -----
    g = "平面选择"
    add(
        "plane_g17",
        g,
        "G17",
        [init, "$G"],
        "G17 XY 平面（默认）；$G 查看解析器状态",
    )
    add(
        "plane_g18",
        g,
        "G18",
        [init, "G18", "$G", "G17"],
        "G18 ZX 平面后还原 G17",
        risk="caution",
    )
    add(
        "plane_g19",
        g,
        "G19",
        [init, "G19", "$G", "G17"],
        "G19 YZ 平面后还原 G17",
        risk="caution",
    )

    # ----- 距离模式 -----
    g = "距离模式"
    add(
        "dist_g90",
        g,
        "G90",
        [init, "$G"],
        "G90 绝对距离（默认）",
    )
    add(
        "dist_g91",
        g,
        "G91",
        [init, "G91", f"G0 Y{sf}", f"G0 Y-{sf}", "G90"],
        "G91 增量距离后必须切回 G90",
    )

    # ----- 弧 IJK -----
    g = "弧IJK距离模式"
    add(
        "arc_ijk_g91_1",
        g,
        "G91.1",
        [init, "G91.1", "$G"],
        "G91.1 圆弧 IJK 增量（GRBL 仅支持此模式）",
    )

    # ----- 进给 -----
    g = "进给速率模式"
    add(
        "feed_g94",
        g,
        "G94",
        [init, "G91", f"G1 X{sf} F{ff}", f"G1 X-{sf}", "G90"],
        "G94 单位/分钟进给（默认）",
    )
    add(
        "feed_g93",
        g,
        "G93",
        [
            init,
            "G93",
            f"G91 G1 X{sf} F{max(1.0, f / 100.0):g}",
            "G94",
            f"G1 X-{sf} F{ff}",
            "G90",
        ],
        "G93 反比时间进给后切回 G94（部分固件支持有限）",
        risk="caution",
        expect="allow_error",
    )

    # ----- 单位 -----
    g = "单位选择"
    add("units_g21", g, "G21", [init, "$G"], "G21 毫米单位（默认）")
    add(
        "units_g20",
        g,
        "G20",
        ["G20", "$G", "G21"],
        "G20 英制后立即还原 G21（危险：坐标尺度变化）",
        risk="dangerous",
    )

    # ----- 长度补偿 -----
    g = "长度补偿"
    add(
        "tlo_g43_1",
        g,
        "G43.1",
        [init, f"G43.1 Z{_fmt(0.1)}", "$G", "G49"],
        "G43.1 动态刀长偏置后 G49 取消（须指定刀长轴，否则 error:37）",
        risk="caution",
    )
    add("tlo_g49", g, "G49", [init, "G49", "$G"], "G49 取消刀具长度偏置（默认）")

    # ----- 半径补偿 -----
    g = "半径补偿"
    add(
        "comp_g40",
        g,
        "G40",
        [init, "G40", "$G"],
        "G40 取消刀径补偿（GRBL 仅支持关闭，不支持 G41/G42）",
    )

    # ----- 坐标系 -----
    g = "坐标系选择"
    for n in range(54, 60):
        code = f"G{n}"
        add(
            f"wcs_{code.lower()}",
            g,
            code,
            [init, code, "$G", "G54"],
            f"{code} 切换工件坐标系后还原 G54",
            risk="caution" if n > 54 else "safe",
        )

    # ----- 其他（非模态）-----
    g = "其他运动指令"
    add(
        "other_g4",
        g,
        "G4",
        ["G4 P0.2"],
        "G4 暂停：GRBL 的 P 单位为秒（P0.2=0.2s）",
    )
    add(
        "other_g10",
        g,
        "G10",
        ["G10 L20 P1 X0 Y0"],
        "G10 L20 P1：把当前点设为 G54 的 X0 Y0（会改坐标系）",
        risk="dangerous",
    )
    add(
        "other_g28",
        g,
        "G28",
        ["G91", "G28 Z0", "G90"],
        "G28：经中间点回预设机位（常用先 G91 G28 Z0 抬刀）",
        risk="dangerous",
    )
    add(
        "other_g28_1",
        g,
        "G28.1",
        ["G28.1"],
        "G28.1 把当前位置存为 G28 预设（写非易失参数）",
        risk="dangerous",
    )
    add(
        "other_g30",
        g,
        "G30",
        ["G91", "G30 Z0", "G90"],
        "G30 回第二预设点（危险）",
        risk="dangerous",
    )
    add(
        "other_g30_1",
        g,
        "G30.1",
        ["G30.1"],
        "G30.1 存当前位置为 G30 预设（危险）",
        risk="dangerous",
    )
    add(
        "other_g53",
        g,
        "G53",
        [init, "G91", f"G53 G0 Z{sf}", f"G53 G0 Z-{sf}", "G90"],
        "G53 本行用机床坐标，必须与 G0/G1 同行（否则 error:30）",
        risk="caution",
    )
    add(
        "other_g92",
        g,
        "G92",
        ["G92 X0 Y0"],
        "G92 临时偏置（危险：改变后续坐标解释）",
        risk="dangerous",
    )
    add(
        "other_g92_1",
        g,
        "G92.1",
        ["G92.1"],
        "G92.1 清除 G92 偏置",
        risk="caution",
    )

    # ----- 固定循环返回（GRBL 不支持）-----
    g = "固定循环返回点平面控制指令"
    add(
        "cycle_g98",
        g,
        "G98",
        ["G98"],
        "G98：标准 GRBL 不支持，预期 error:20",
        risk="caution",
        expect="allow_error",
    )
    add(
        "cycle_g99",
        g,
        "G99",
        ["G99"],
        "G99：标准 GRBL 不支持，预期 error:20",
        risk="caution",
        expect="allow_error",
    )

    return cases


def codes_covered(cases: list[GCodeCase] | None = None) -> set[str]:
    items = cases if cases is not None else build_cases()
    return {c.code for c in items}


def safe_batch_cases(cases: list[GCodeCase]) -> list[GCodeCase]:
    return [c for c in cases if c.risk == "safe"]


def effective_safe_cases(cases: list[GCodeCase]) -> list[GCodeCase]:
    """可批量下发的有效安全项：GRBL 支持且风险为安全。"""
    return [c for c in cases if c.risk == "safe" and c.effective]


def filter_cases(
    cases: list[GCodeCase],
    *,
    allow_caution: bool = False,
    allow_dangerous: bool = False,
    only_effective: bool = False,
) -> list[GCodeCase]:
    out: list[GCodeCase] = []
    for c in cases:
        if only_effective and not c.effective:
            continue
        if c.risk == "safe":
            out.append(c)
        elif c.risk == "caution" and allow_caution:
            out.append(c)
        elif c.risk == "dangerous" and allow_dangerous:
            out.append(c)
    return out


# 同行互斥检测用：同一模态组的 G 字（简化，覆盖本页用例）
_MODAL_MUTEX_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"G0", "G1", "G2", "G3", "G38.2", "G38.3", "G38.4", "G38.5", "G80"}),
    frozenset({"G17", "G18", "G19"}),
    frozenset({"G90", "G91"}),
    frozenset({"G93", "G94"}),
    frozenset({"G20", "G21"}),
    frozenset({"G43.1", "G49"}),
    frozenset({"G54", "G55", "G56", "G57", "G58", "G59"}),
)


def line_has_modal_conflict(line: str) -> bool:
    """检测一行内是否含同一模态组多个成员（GRBL error:21）。"""
    import re

    tokens = set(re.findall(r"G\d+\.\d+|G\d+", line.upper()))
    for group in _MODAL_MUTEX_GROUPS:
        hit = tokens & group
        if len(hit) > 1:
            return True
    return False


def validate_cases_no_modal_conflict(cases: list[GCodeCase] | None = None) -> list[str]:
    """返回存在模态冲突的用例 id 列表（应为空）。"""
    items = cases if cases is not None else build_cases()
    bad: list[str] = []
    for c in items:
        for ln in c.lines:
            if ln.startswith("$"):
                continue
            if line_has_modal_conflict(ln):
                bad.append(f"{c.id}:{ln}")
                break
    return bad
