"""
G-code 第三方库封装：

- **校验**：`pygcode.Line` 按行解析，语法错误收集为列表。
- **检测/分析**：统计行数、可解析行、指令类型分布、粗略行程范围（从解析成功的 G1/G0 中取 XYZ）。
- **生成**：`gscrib.GCodeBuilder` + 标准库 random；若未安装 gscrib 则回退到 `random_gcode_gen`；输出行首直线 `G1` 会统一替换为 `G91` 以与简单生成约定一致。
"""
from __future__ import annotations

import io
import random
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

# ---- pygcode：校验 / 分析 ----
try:
    from pygcode import Line
    from pygcode.exceptions import (
        GCodeBlockFormatError,
        GCodeParameterError,
        GCodeWordStrError,
    )

    _PYGCODE_EXC = (GCodeWordStrError, GCodeBlockFormatError, GCodeParameterError, ValueError, TypeError)
except ImportError:
    Line = None  # type: ignore[misc, assignment]
    _PYGCODE_EXC = (Exception,)


# ---- gscrib：生成 ----
try:
    from gscrib import GCodeBuilder
    from gscrib.enums.units.length_units import LengthUnits

    _HAS_GSCRIB = True
except ImportError:
    GCodeBuilder = None  # type: ignore[misc, assignment]
    LengthUnits = None  # type: ignore[misc, assignment]
    _HAS_GSCRIB = False


# pygcode 解析出的指令类名 → 界面展示用中文（与 pygcode.gcodes 中 GCode* 类对应）
_PYGCODE_CLASS_ZH: dict[str, str] = {
    "GCodeAbsoluteArcDistanceMode": "圆弧绝对距离模式",
    "GCodeAbsoluteDistanceMode": "绝对坐标模式(G90)",
    "GCodeAdaptiveFeed": "自适应进给",
    "GCodeAddToolLengthOffset": "增加刀具长度补偿",
    "GCodeAnalogOutput": "模拟量输出",
    "GCodeAnalogOutputImmediate": "模拟量输出(立即)",
    "GCodeAnalogOutputSyncd": "模拟量输出(同步)",
    "GCodeArcMove": "圆弧插补",
    "GCodeArcMoveCCW": "圆弧插补(逆时针)",
    "GCodeArcMoveCW": "圆弧插补(顺时针)",
    "GCodeBoringCycleDwellFeedOut": "镗孔循环(停留后退刀)",
    "GCodeBoringCycleFeedOut": "镗孔循环(退刀)",
    "GCodeCancelCannedCycle": "取消固定循环(G80)",
    "GCodeCancelToolLengthOffset": "取消刀具长度补偿",
    "GCodeCannedCycle": "固定循环",
    "GCodeCannedCycleReturnPrevLevel": "固定循环返回上一高度",
    "GCodeCannedCycleReturnToR": "固定循环返回R面",
    "GCodeCannedReturnMode": "固定循环返回方式",
    "GCodeCoolant": "冷却液",
    "GCodeCoolantFloodOn": "冷却液(大流量开)",
    "GCodeCoolantMistOn": "冷却液(雾冷开)",
    "GCodeCoolantOff": "冷却液关",
    "GCodeCoordSystemOffset": "坐标系偏置",
    "GCodeCublcSpline": "三次B样条",
    "GCodeCutterCompLeft": "刀具半径补偿(左)",
    "GCodeCutterCompRight": "刀具半径补偿(右)",
    "GCodeCutterRadiusComp": "刀具半径补偿",
    "GCodeCutterRadiusCompOff": "取消刀具半径补偿",
    "GCodeDigitalOutput": "数字量输出",
    "GCodeDigitalOutputOff": "数字量输出关",
    "GCodeDigitalOutputOffSyncd": "数字量输出关(同步)",
    "GCodeDigitalOutputOn": "数字量输出开",
    "GCodeDigitalOutputOnSyncd": "数字量输出开(同步)",
    "GCodeDistanceMode": "距离模式",
    "GCodeDrillingCycle": "钻孔循环",
    "GCodeDrillingCycleChipBreaking": "断屑钻孔循环",
    "GCodeDrillingCycleDwell": "钻孔循环(停留)",
    "GCodeDrillingCyclePeck": "啄钻循环",
    "GCodeDwell": "暂停/停留(G4)",
    "GCodeDynamicCutterCompLeft": "动态刀具补偿(左)",
    "GCodeDynamicCutterCompRight": "动态刀具补偿(右)",
    "GCodeDynamicToolLengthOffset": "动态刀具长度补偿",
    "GCodeEndProgram": "程序结束(M2/M30)",
    "GCodeEndProgramPalletShuttle": "程序结束/托盘交换",
    "GCodeExactPathMode": "精确路径模式",
    "GCodeExactStopMode": "精确停止模式",
    "GCodeFeedOverride": "进给倍率",
    "GCodeFeedRate": "进给速度(F)",
    "GCodeFeedRateMode": "进给速度模式",
    "GCodeFeedStop": "进给停止",
    "GCodeGotoPredefinedPosition": "移动到预定义位置",
    "GCodeIO": "输入输出",
    "GCodeIncrementalArcDistanceMode": "圆弧增量距离模式",
    "GCodeIncrementalDistanceMode": "增量坐标模式(G91)",
    "GCodeInverseTimeMode": "逆时模式",
    "GCodeLatheDiameterMode": "车床直径模式",
    "GCodeLatheRadiusMode": "车床半径模式",
    "GCodeLineNumber": "行号(N)",
    "GCodeLinearMove": "直线插补(G1)",
    "GCodeMotion": "运动指令",
    "GCodeMoveInMachineCoords": "机床坐标系运动(G53)",
    "GCodeNURBS": "NURBS 曲线",
    "GCodeNURBSEnd": "NURBS 结束",
    "GCodeNonModal": "非模态指令",
    "GCodeOrientSpindle": "主轴定向",
    "GCodeOtherModal": "其它模态",
    "GCodePalletChangePause": "托盘更换暂停",
    "GCodePathBlendingMode": "路径混合模式",
    "GCodePathControlMode": "路径控制模式",
    "GCodePauseProgram": "程序暂停(M0)",
    "GCodePauseProgramOptional": "可选暂停(M1)",
    "GCodePlaneSelect": "平面选择",
    "GCodeProgramControl": "程序控制",
    "GCodeProgramName": "程序名",
    "GCodeQuadraticSpline": "二次样条",
    "GCodeRapidMove": "快速定位(G0)",
    "GCodeResetCoordSystemOffset": "复位坐标系偏置",
    "GCodeRestoreCoordSystemOffset": "恢复坐标系偏置",
    "GCodeRigidTapping": "刚性攻丝",
    "GCodeSelectCoordinateSystem": "选择坐标系",
    "GCodeSelectCoordinateSystem1": "工件坐标系1(G54)",
    "GCodeSelectCoordinateSystem2": "工件坐标系2(G55)",
    "GCodeSelectCoordinateSystem3": "工件坐标系3(G56)",
    "GCodeSelectCoordinateSystem4": "工件坐标系4(G57)",
    "GCodeSelectCoordinateSystem5": "工件坐标系5(G58)",
    "GCodeSelectCoordinateSystem6": "工件坐标系6(G59)",
    "GCodeSelectCoordinateSystem7": "工件坐标系7",
    "GCodeSelectCoordinateSystem8": "工件坐标系8",
    "GCodeSelectCoordinateSystem9": "工件坐标系9",
    "GCodeSelectTool": "选刀(T)",
    "GCodeSelectUVPlane": "UV 平面",
    "GCodeSelectVWPlane": "VW 平面",
    "GCodeSelectWUPlane": "WU 平面",
    "GCodeSelectXYPlane": "XY 平面(G17)",
    "GCodeSelectYZPlane": "YZ 平面(G19)",
    "GCodeSelectZXPlane": "ZX 平面(G18)",
    "GCodeSet": "设定",
    "GCodeSetPredefinedPosition": "设定预定义位置",
    "GCodeSpeedAndFeedOverrideOff": "主轴/进给倍率关",
    "GCodeSpeedAndFeedOverrideOn": "主轴/进给倍率开",
    "GCodeSpindle": "主轴相关",
    "GCodeSpindleConstantSurfaceSpeedMode": "恒线速模式",
    "GCodeSpindleRPMMode": "主轴转速模式(RPM)",
    "GCodeSpindleSpeed": "主轴转速(S)",
    "GCodeSpindleSpeedMode": "主轴转速模式",
    "GCodeSpindleSpeedOverride": "主轴转速倍率",
    "GCodeSpindleSyncMotion": "主轴同步运动",
    "GCodeStartSpindle": "主轴启动",
    "GCodeStartSpindleCCW": "主轴反转",
    "GCodeStartSpindleCW": "主轴正转",
    "GCodeStopSpindle": "主轴停止",
    "GCodeStraightProbe": "直线探测",
    "GCodeThreadingCycle": "螺纹循环",
    "GCodeToolChange": "换刀(M6)",
    "GCodeToolLength": "刀具长度",
    "GCodeToolLengthOffset": "刀具长度补偿",
    "GCodeToolSetCurrent": "刀具电流设定",
    "GCodeUnit": "单位",
    "GCodeUnitsPerMinuteMode": "每分钟进给",
    "GCodeUnitsPerRevolution": "每转进给",
    "GCodeUseInches": "英制单位(G20)",
    "GCodeUseMillimeters": "公制单位(G21)",
    "GCodeUserDefined": "用户自定义",
    "GCodeWaitOnInput": "等待输入",
}


def pygcode_gcode_class_name_zh(class_name: str) -> str:
    """将 pygcode 指令类名转为中文说明；未知类型则附原类名便于排查。"""
    if class_name in _PYGCODE_CLASS_ZH:
        return _PYGCODE_CLASS_ZH[class_name]
    return f"其它指令({class_name})"


def format_analyze_report_zh(a: dict[str, Any]) -> str:
    """将 ``analyze_gcode_text`` 的返回格式化为中文报告文本。"""
    xyz = a.get("xyz_bounds") or {}
    bx, by, bz = xyz.get("x"), xyz.get("y"), xyz.get("z")

    def _fmt_axis(tag: str, pair: tuple | None) -> str:
        """格式化单个坐标轴的最小值和最大值。"""
        if not pair or pair[0] is None:
            return f"{tag}: 无"
        return f"{tag}: 最小 {pair[0]}  最大 {pair[1]}"

    lines = [
        "=== GCODE 检测分析 ===",
        f"总行数: {a['total_lines']}",
        f"非空行: {a['non_empty_lines']}（纯注释行 {a['comment_only_lines']}）",
        f"成功解析: {a['parsed_lines']}  解析失败: {a['parse_failures']}",
        f"行程范围（解析到的 X/Y/Z 词）: {_fmt_axis('X', bx)}  |  {_fmt_axis('Y', by)}  |  {_fmt_axis('Z', bz)}",
        "",
        "指令类型（出现次数居前若干类）:",
    ]
    gc = a.get("gcode_counts") or {}
    for k, v in sorted(gc.items(), key=lambda x: -x[1])[:25]:
        lines.append(f"  {pygcode_gcode_class_name_zh(k)}: {v}")
    if a.get("failure_messages"):
        lines.extend(["", "解析失败的行:"])
        lines.extend((a["failure_messages"])[:15])
    return "\n".join(lines)


@dataclass
class GCodeValidationResult:
    """pygcode 逐行校验的通过与否及错误列表。"""
    ok: bool
    errors: list[str] = field(default_factory=list)
    lines_checked: int = 0


def validate_gcode_text(text: str) -> GCodeValidationResult:
    """
    使用 **pygcode** 对非空、非注释行逐行解析；任一行失败则 ``ok=False``。
    额外执行刀具半径补偿（G40/G41/G42）模态语法校验（见 ``utils.trc_gcode_check``）。
    """
    if Line is None:
        return GCodeValidationResult(
            False,
            errors=["未安装 pygcode，请执行: pip install pygcode"],
            lines_checked=0,
        )

    errors: list[str] = []
    checked = 0
    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for i, line in enumerate(raw_lines, 1):
        s = line.strip()
        if not s or s.startswith(";"):
            continue
        checked += 1
        try:
            Line(s)
        except _PYGCODE_EXC as e:
            msg = str(e).strip() or type(e).__name__
            errors.append(f"第 {i} 行: {s[:100]}{'…' if len(s) > 100 else ''}  →  {msg}")

    try:
        from utils.trc_gcode_check import validate_trc_gcode

        trc = validate_trc_gcode(text)
        errors.extend(trc.error_strings())
        checked = max(checked, trc.lines_checked)
    except Exception as e:
        errors.append(f"TRC 语法校验异常: {e}")

    return GCodeValidationResult(ok=(len(errors) == 0), errors=errors, lines_checked=checked)


def analyze_gcode_text(text: str) -> dict[str, Any]:
    """
    使用 **pygcode** 做结构化检测：可解析行数、G/M 指令计数、XYZ 大致范围。
    """
    out: dict[str, Any] = {
        "total_lines": 0,
        "non_empty_lines": 0,
        "comment_only_lines": 0,
        "parsed_lines": 0,
        "parse_failures": 0,
        "gcode_counts": Counter(),
        "xyz_bounds": {"x": (None, None), "y": (None, None), "z": (None, None)},
        "failure_messages": [],
    }
    if Line is None:
        out["error"] = "未安装 pygcode"
        return out

    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []

    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out["total_lines"] = len(raw_lines)

    for i, line in enumerate(raw_lines, 1):
        s = line.strip()
        if not s:
            continue
        out["non_empty_lines"] += 1
        if s.startswith(";"):
            out["comment_only_lines"] += 1
            continue
        try:
            pline = Line(s)
        except _PYGCODE_EXC as e:
            out["parse_failures"] += 1
            out["failure_messages"].append(f"第{i}行: {e!s}")
            continue

        out["parsed_lines"] += 1
        for g in pline.gcodes:
            name = type(g).__name__
            out["gcode_counts"][name] += 1
            pd = {}
            try:
                pd = g.get_param_dict() if hasattr(g, "get_param_dict") else {}
            except Exception:
                pass
            for axis, arr in (("X", xs), ("Y", ys), ("Z", zs)):
                if axis in pd and pd[axis] is not None:
                    try:
                        arr.append(float(pd[axis]))
                    except (TypeError, ValueError):
                        pass

    def _bounds(arr: list[float]) -> tuple[float | None, float | None]:
        """计算坐标数组的最小值和最大值。"""
        if not arr:
            return (None, None)
        return (min(arr), max(arr))

    out["xyz_bounds"] = {
        "x": _bounds(xs),
        "y": _bounds(ys),
        "z": _bounds(zs),
    }
    out["gcode_counts"] = dict(out["gcode_counts"])
    return out


def _normalize_newlines(s: str) -> str:
    """将文本换行统一规范为 LF。"""
    return s.replace("\r\n", "\n").replace("\r", "\n")


def _simple_linear_g1_to_g91(s: str) -> str:
    """简单 G 代码生成：将行首直线运动字 G1 替换为 G91（与 random_gcode_gen 一致）。"""
    return re.sub(r"^G1(\s)", r"G91\1", _normalize_newlines(s), flags=re.MULTILINE)


def _generate_with_gscrib(total_lines: int, rng: random.Random) -> str:
    """使用 gscrib 按目标行数生成简易 G-code 程序。"""
    from utils.random_gcode_gen import (
        FEED_BODY_MAX,
        FEED_BODY_MIN,
        HEADER_FEED_1,
        XY_HI,
        XY_LO,
        Z_CLEARANCE,
        Z_MAX,
        Z_MIN,
    )

    assert GCodeBuilder is not None and LengthUnits is not None
    buf = io.StringIO()
    g = GCodeBuilder(output=buf)
    g.set_length_units(LengthUnits.MILLIMETERS)
    # 不显式 set_distance_mode，避免输出 G90；与 random_gcode_gen 一致不用 G0

    footer = [f"G1 Z{Z_CLEARANCE} F{HEADER_FEED_1}", "M05", "M30"]
    footer_n = len(footer)
    target_main = max(0, total_lines - footer_n)

    safety = 0
    max_iter = max(target_main * 4, 500_000)
    # 每批多次 move 再统计行数，减少 StringIO.getvalue() 全量扫描次数（大行数时避免近似 O(n²)）
    batch_moves = 32
    while safety < max_iter:
        for _ in range(batch_moves):
            if safety >= max_iter:
                break
            safety += 1
            mode = rng.randrange(8)
            f = float(rng.randint(FEED_BODY_MIN, FEED_BODY_MAX))
            if mode <= 2:
                g.move(x=float(rng.uniform(XY_LO, XY_HI)), f=f)
            elif mode <= 4:
                g.move(y=float(rng.uniform(XY_LO, XY_HI)), f=f)
            elif mode <= 5:
                g.move(z=float(rng.uniform(Z_MIN, Z_MAX)), f=f)
            elif mode <= 6:
                g.move(
                    x=float(rng.uniform(XY_LO, XY_HI)),
                    y=float(rng.uniform(XY_LO, XY_HI)),
                    f=f,
                )
            else:
                g.move(
                    x=float(rng.uniform(XY_LO, XY_HI)),
                    y=float(rng.uniform(XY_LO, XY_HI)),
                    z=float(rng.uniform(Z_MIN, Z_MAX)),
                    f=f,
                )
        s = _normalize_newlines(buf.getvalue())
        cur = len(s.strip().splitlines()) if s.strip() else 0
        if cur >= target_main:
            break

    main = _normalize_newlines(buf.getvalue()).strip()
    lines = main.splitlines() if main else []
    lines.extend(footer)
    if len(lines) > total_lines:
        lines = lines[:total_lines]
    return _simple_linear_g1_to_g91("\n".join(lines) + "\n")


def generate_gcode_program(total_lines: int, seed: int | None = None) -> str:
    """
    优先用 **gscrib** 生成；否则回退 **utils.random_gcode_gen**（标准库 random）。
    """
    n = int(total_lines)
    if n < 1:
        n = 1
    if n > 100_000:
        n = 100_000

    if seed is None:
        seed = time.time_ns()
    rng = random.Random(seed)

    if _HAS_GSCRIB:
        return _generate_with_gscrib(n, rng)

    from utils.random_gcode_gen import generate_random_gcode_program as _fallback

    return _fallback(n, seed)
