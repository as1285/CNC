"""G 指令测试用例：按 GRBL/CNC4 模态组生成安全参数化用例。

参考：https://github.com/gnea/grbl/blob/master/doc/markdown/commands.md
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


# 截图中的全部指令码（用于自测覆盖断言）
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
    """按模态组生成可下发用例；步距/进给可调。"""
    s = max(0.1, float(step_mm))
    f = max(1.0, float(feed))
    sf = _fmt(s)
    ff = _fmt(f)
    half = _fmt(s * 0.5)
    prefix = ("G21", "G90", "G94", "G17")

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

    # ----- 基本运动 -----
    g = "基本运动指令"
    add(
        "motion_g0",
        g,
        "G0",
        [*prefix, "G91", f"G0 X{sf}", f"G0 X-{sf}", "G90"],
        "快速定位：相对小位移后回退",
    )
    add(
        "motion_g1",
        g,
        "G1",
        [*prefix, "G91", f"G1 X{sf} F{ff}", f"G1 X-{sf} F{ff}", "G90"],
        "直线插补：相对小位移后回退",
    )
    add(
        "motion_g2",
        g,
        "G2",
        [
            *prefix,
            "G91",
            f"G2 X{sf} Y0 I{half} J0 F{ff}",
            f"G2 X-{sf} Y0 I-{half} J0 F{ff}",
            "G90",
        ],
        "顺时针圆弧（XY 平面小弧）",
    )
    add(
        "motion_g3",
        g,
        "G3",
        [
            *prefix,
            "G91",
            f"G3 X{sf} Y0 I{half} J0 F{ff}",
            f"G3 X-{sf} Y0 I-{half} J0 F{ff}",
            "G90",
        ],
        "逆时针圆弧（XY 平面小弧）",
    )
    for code, tip in (
        ("G38.2", "探针靠近工件，失败报错"),
        ("G38.3", "探针靠近，失败不报错"),
        ("G38.4", "探针远离，断开接触停止"),
        ("G38.5", "探针远离，失败不报错"),
    ):
        add(
            f"motion_{code.replace('.', '_')}",
            g,
            code,
            [*prefix, "G91", f"{code} Z-{sf} F{ff}", "G90"],
            f"{tip}（危险：需探针/工件准备）",
            risk="dangerous",
            expect="allow_error",
        )
    add("motion_g80", g, "G80", ["G80"], "取消固定循环/运动模式（GRBL 常为空操作）")
    for code, tip in (
        ("G81", "钻孔循环（标准 GRBL 通常不支持）"),
        ("G82", "钻孔带停留（标准 GRBL 通常不支持）"),
        ("G83", "深孔啄钻（标准 GRBL 通常不支持）"),
    ):
        add(
            f"motion_{code.lower()}",
            g,
            code,
            [code],
            f"{tip}；仅验证固件是否接受",
            risk="caution",
            expect="allow_error",
        )

    # ----- 平面 -----
    g = "平面选择"
    add("plane_g17", g, "G17", ["G17", "$G"], "选择 XY 平面（默认）后查询解析器状态")
    add(
        "plane_g18",
        g,
        "G18",
        ["G18", "$G", "G17"],
        "选择 ZX 平面后查状态并还原 G17",
        risk="caution",
    )
    add(
        "plane_g19",
        g,
        "G19",
        ["G19", "$G", "G17"],
        "选择 YZ 平面后查状态并还原 G17",
        risk="caution",
    )

    # ----- 距离模式 -----
    g = "距离模式"
    add(
        "dist_g90",
        g,
        "G90",
        [*prefix, "G90", f"G91", f"G0 X{sf}", f"G0 X-{sf}", "G90"],
        "绝对距离模式：先相对走动再切回绝对",
    )
    add(
        "dist_g91",
        g,
        "G91",
        [*prefix, "G91", f"G0 Y{sf}", f"G0 Y-{sf}", "G90"],
        "增量距离模式：相对小位移后还原 G90",
    )

    # ----- 弧 IJK -----
    g = "弧IJK距离模式"
    add(
        "arc_ijk_g91_1",
        g,
        "G91.1",
        ["G91.1", "$G"],
        "圆弧 IJK 增量模式（GRBL 仅支持此默认）",
    )

    # ----- 进给 -----
    g = "进给速率模式"
    add(
        "feed_g94",
        g,
        "G94",
        [*prefix, "G91", f"G1 X{sf} F{ff}", f"G1 X-{sf} F{ff}", "G90"],
        "每分钟进给（默认）",
    )
    add(
        "feed_g93",
        g,
        "G93",
        ["G93", f"G1 X{sf} F2", "G94", f"G1 X-{sf} F{ff}"],
        "反比时间进给后切回 G94（固件可能拒收）",
        risk="caution",
        expect="allow_error",
    )

    # ----- 单位 -----
    g = "单位选择"
    add("units_g21", g, "G21", ["G21", "$G"], "毫米单位（默认）")
    add(
        "units_g20",
        g,
        "G20",
        ["G20", "$G", "G21"],
        "英制单位后还原 G21（危险：坐标尺度变化）",
        risk="dangerous",
    )

    # ----- 长度补偿 -----
    g = "长度补偿"
    add(
        "tlo_g43_1",
        g,
        "G43.1",
        ["G43.1 Z0.1", "$G", "G49"],
        "动态刀具长度偏置后取消",
        risk="caution",
    )
    add("tlo_g49", g, "G49", ["G49", "$G"], "取消刀具长度偏置（默认）")

    # ----- 半径补偿 -----
    g = "半径补偿"
    add("comp_g40", g, "G40", ["G40", "$G"], "取消刀径补偿（GRBL 仅支持关闭）")

    # ----- 坐标系 -----
    g = "坐标系选择"
    for n in range(54, 60):
        code = f"G{n}"
        add(
            f"wcs_{code.lower()}",
            g,
            code,
            [code, "$G", "G54"],
            f"切换工件坐标系 {code} 后还原 G54",
            risk="caution" if n > 54 else "safe",
        )

    # ----- 其他 -----
    g = "其他运动指令"
    add("other_g4", g, "G4", ["G4 P0.2"], "暂停 0.2 秒")
    add(
        "other_g10",
        g,
        "G10",
        ["G10 L20 P1 X0 Y0"],
        "G10 设置工件零点（会改坐标系，危险）",
        risk="dangerous",
    )
    add(
        "other_g28",
        g,
        "G28",
        ["G28"],
        "回到 G28 预设机位（危险：路径取决于已存位置）",
        risk="dangerous",
    )
    add(
        "other_g28_1",
        g,
        "G28.1",
        ["G28.1"],
        "将当前位置存为 G28 预设（危险：改非易失参数）",
        risk="dangerous",
    )
    add(
        "other_g30",
        g,
        "G30",
        ["G30"],
        "回到 G30 第二预设点（危险）",
        risk="dangerous",
    )
    add(
        "other_g30_1",
        g,
        "G30.1",
        ["G30.1"],
        "将当前位置存为 G30 预设（危险）",
        risk="dangerous",
    )
    add(
        "other_g53",
        g,
        "G53",
        ["G21", "G90", f"G53 G0 Z{sf}", "G53 G0 Z0"],
        "本行使用机床坐标系（小行程 Z，需确认安全高度）",
        risk="caution",
    )
    add(
        "other_g92",
        g,
        "G92",
        ["G92 X0 Y0"],
        "临时坐标偏置（危险：改变后续坐标解释）",
        risk="dangerous",
    )
    add(
        "other_g92_1",
        g,
        "G92.1",
        ["G92.1"],
        "清除 G92 偏置",
        risk="caution",
    )

    # ----- 固定循环返回 -----
    g = "固定循环返回点平面控制指令"
    add(
        "cycle_g98",
        g,
        "G98",
        ["G98"],
        "固定循环返回初始平面（标准 GRBL 常不支持）",
        risk="caution",
        expect="allow_error",
    )
    add(
        "cycle_g99",
        g,
        "G99",
        ["G99"],
        "固定循环返回 R 平面（标准 GRBL 常不支持）",
        risk="caution",
        expect="allow_error",
    )

    return cases


def codes_covered(cases: list[GCodeCase] | None = None) -> set[str]:
    items = cases if cases is not None else build_cases()
    return {c.code for c in items}


def safe_batch_cases(cases: list[GCodeCase]) -> list[GCodeCase]:
    return [c for c in cases if c.risk == "safe"]


def filter_cases(
    cases: list[GCodeCase],
    *,
    allow_caution: bool = False,
    allow_dangerous: bool = False,
) -> list[GCodeCase]:
    out: list[GCodeCase] = []
    for c in cases:
        if c.risk == "safe":
            out.append(c)
        elif c.risk == "caution" and allow_caution:
            out.append(c)
        elif c.risk == "dangerous" and allow_dangerous:
            out.append(c)
    return out
