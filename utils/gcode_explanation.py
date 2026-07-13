"""G-code 解释文本生成工具，供控制台页后台解析使用。"""
from __future__ import annotations

GCODE_EXPLANATION_MAX_LINES = 500
GCODE_EDITOR_LARGE_THRESHOLD = 50_000
GCODE_EDITOR_CHUNK_LINES = 120

_GCODE_KNOWN_COMMANDS = {
    "G21": "设置单位为毫米",
    "G54": "使用工件坐标系1",
    "G90": "使用绝对坐标",
    "M06": "换刀",
    "T1": "选择刀具1",
    "M03": "主轴正转",
    "S1000": "主轴转速设置为1000rpm",
    "M09": "冷却液关闭",
    "G0": "快速移动",
    "G1": "线性进给",
    "G91": "增量/简单生成中替代直线的运动字",
    "F100": "进给速度设置为100mm/min",
    "F400": "进给速度设置为400mm/min",
    "M05": "主轴停止",
    "M30": "程序结束并复位",
}


def build_gcode_explanation_text(
    gcode_content: str,
    *,
    max_lines: int = GCODE_EXPLANATION_MAX_LINES,
) -> str:
    """由 G-code 文本生成简要逐行解释，可在后台线程调用。"""
    explanation: list[str] = []
    shown = 0
    total_nonempty = 0
    for i, raw in enumerate(gcode_content.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        total_nonempty += 1
        if shown >= max_lines:
            continue
        shown += 1
        commands = line.split()
        line_explanation = f"第{i}行: {line}\n"
        for cmd in commands:
            if cmd in _GCODE_KNOWN_COMMANDS:
                line_explanation += f"  - {cmd}: {_GCODE_KNOWN_COMMANDS[cmd]}\n"
            elif cmd.startswith("X"):
                line_explanation += f"  - X坐标: {cmd[1:]}\n"
            elif cmd.startswith("Y"):
                line_explanation += f"  - Y坐标: {cmd[1:]}\n"
            elif cmd.startswith("Z"):
                line_explanation += f"  - Z坐标: {cmd[1:]}\n"
            elif cmd.startswith("A"):
                line_explanation += f"  - A轴: {cmd[1:]}\n"
            elif cmd.startswith("F"):
                line_explanation += f"  - 进给速度: {cmd[1:]}mm/min\n"
            elif cmd.startswith("S"):
                line_explanation += f"  - 主轴转速: {cmd[1:]}rpm\n"
            elif cmd.startswith("T"):
                line_explanation += f"  - 刀具号: {cmd[1:]}\n"
        explanation.append(line_explanation)

    if not explanation:
        return "请输入GCODE代码以查看解释"
    text = "\n".join(explanation)
    if total_nonempty > shown:
        text += (
            f"\n… 共 {total_nonempty} 行有效指令，"
            f"仅显示前 {shown} 行解释（大文件请用「校验GCODE」或「检测分析」）。"
        )
    return text


def gcode_format_hms(total_seconds: float) -> str:
    """将秒数格式化为控制台进度显示使用的 HH:MM:SS。"""
    s = max(0, int(round(total_seconds)))
    h, r = divmod(s, 3600)
    m, sec = divmod(r, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}"
