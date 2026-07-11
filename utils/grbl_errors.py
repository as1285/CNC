"""
Grbl 文本载荷中 error:N 的中文说明（与主窗口帧解析、OTA 串口解析共用）。

映射依据：常见 Grbl v1.1+ 错误代码表；对应 v1.0 时期英文简述与中文释义合并为一行便于日志展示。
"""
from __future__ import annotations

import re

# 键为 error: 后的十进制编号字符串；值为「错误描述」（含常见英文别名便于对照文档）
GRBL_ERROR_CODE_EXPLANATIONS: dict[str, str] = {
    "1": (
        "预期的命令字母；G 代码字由字母与数值组成（v1.0-：Letter expected）。未找到预期字符。"
    ),
    "2": (
        "数字格式错误：缺少预期的 G 代码字值或数值格式无效（v1.0-：Bad number format）。"
    ),
    "3": (
        "Invalid statement：Grbl「$」系统命令未被识别或不支持。"
    ),
    "4": (
        "Value < 0：负值，但此处需要正值（v1.0-：Negative value）。"
    ),
    "5": (
        "设置无效：无法执行回零循环，因未在设置中启用回零（v1.0-：Homing disabled）。"
    ),
    "6": (
        "Value < 3µs：最小步进脉冲宽度须大于 3µs（v1.0-：Step pulse < 3µs）。"
    ),
    "7": (
        "EEPROM 读取失败，使用默认值；已将受影响 EEPROM 项恢复为默认值（v1.0-：EEPROM read fail）。"
    ),
    "8": (
        "Not idle：仅在 Grbl 处于 IDLE 时可用「$」命令；运动中不可用（v1.0-：Not idle）。"
    ),
    "9": (
        "G-code lock：报警或点动状态下 G 代码被锁定（v1.0-：Lock）。"
    ),
    "10": (
        "Homing not enabled：未启用回零则无法启用软限位（v1.0-：Homing not enabled）。"
    ),
    "11": (
        "行溢出：超过单行最大字符数，该行未执行（v1.0-：Line overflow）。"
    ),
    "12": (
        "Step rate > 30kHz：当前「$」设置会使步频超过支持上限（v1.0-：Step rate exceeded）。"
    ),
    "13": (
        "Check Door：检测到安全门打开并进入门打开状态（v1.0-：Check Door）。"
    ),
    "14": (
        "Line length exceeded：Build info 或 startup line 超出 EEPROM 行长度，未写入（v1.0-：Line length）。"
    ),
    "15": (
        "行程超出：点动目标超出机床行程，点动命令已忽略（v1.0-：Travel exceeded）。"
    ),
    "16": (
        "无效点动指令：缺少「=」或含有不允许的 G 代码（v1.0-：Invalid jog）。"
    ),
    "17": (
        "设置禁用：激光模式需要 PWM 主轴输出（v1.0-：Laser requires PWM）。"
    ),
    "18": (
        "复位断言（Reset asserted）；详见固件说明（v1.0-：Reset asserted）。"
    ),
    "19": (
        "非正值（Non-positive value）；此处需要正值（v1.0-：Non-positive）。"
    ),
    "20": (
        "不支持的命令：程序段中含有不支持或无效的 G 代码（v1.0-：Unsupported command）。"
    ),
    "21": (
        "模态组违规：同一段中出现同一模态组内的多个 G 代码（v1.0-：Modal group violation）。"
    ),
    "22": (
        "未定义进给率：进给率尚未设置或未定义（v1.0-：Undefined feed rate）。"
    ),
    "23": (
        "Invalid gcode ID:23：该 G 代码需要整型参数（v1.0-：Gcode command requires integer）。"
    ),
    "24": (
        "Invalid gcode ID:24：多个 G 代码要求本段含轴字（v1.0-：Axis words missing）。"
    ),
    "25": (
        "Invalid gcode ID:25：程序段中发现重复的 G 代码字（v1.0-：Duplicate gcode word）。"
    ),
    "26": (
        "Invalid gcode ID:26：当前模态或命令要求轴字但未找到（v1.0-：Axis words missing）。"
    ),
    "27": (
        "Invalid gcode ID:27：行号字数值无效（v1.0-：Invalid line number）。"
    ),
    "28": (
        "Invalid gcode ID:28：G 代码缺少必需的参数字（v1.0-：Missing required value）。"
    ),
    "29": (
        "Invalid gcode ID:29：不支持 G59.x 工件坐标系（v1.0-：Unsupported coord system）。"
    ),
    "30": (
        "Invalid gcode ID:30：G53 仅可与 G0/G1 运动模式使用（v1.0-：G53 allowed G0/G1）。"
    ),
    "31": (
        "Invalid gcode ID:31：在无对应命令或模态时出现了轴字（v1.0-：Axis words not allowed）。"
    ),
    "32": (
        "Invalid gcode ID:32：G2/G3 圆弧至少需当前平面内的一个轴字（v1.0-：Arc needs axis words）。"
    ),
    "33": (
        "Invalid gcode ID:33：运动指令目标无效（v1.0-：Invalid motion target）。"
    ),
    "34": (
        "Invalid gcode ID:34：圆弧半径无效（v1.0-：Invalid arc radius）。"
    ),
    "35": (
        "Invalid gcode ID:35：G2/G3 至少需平面内偏移字（I/J/K）（v1.0-：Arc offset missing）。"
    ),
    "36": (
        "Invalid gcode ID:36：程序段中存在未使用的数值字（v1.0-：Unused words）。"
    ),
    "37": (
        "Invalid gcode ID:37：G43.1 动态刀长补偿未指派到已配置的刀长轴（v1.0-：Tool length axis）。"
    ),
    "38": (
        "Invalid gcode ID:38：刀具号超过上限或未定义（v1.0-：Invalid tool number）。"
    ),
    "39": (
        "Invalid gcode ID:39：数值超出允许范围（v1.0-：Value out of range）。"
    ),
    "40": (
        "Invalid gcode ID:40：换刀流程中不允许该 G 代码（v1.0-：Gcode during tool change）。"
    ),
    "41": (
        "Invalid gcode ID:41：CSS/主轴同步模式下运动时主轴未运行（v1.0-：Spindle not running）。"
    ),
    "42": (
        "Invalid gcode ID:42：螺纹加工须选用 ZX 平面（v1.0-：Plane must be ZX）。"
    ),
    "43": (
        "Invalid gcode ID:43：进给速度超过最大值（v1.0-：Max feed exceeded）。"
    ),
    "44": (
        "Invalid gcode ID:44：主轴转速 RPM 超出范围（v1.0-：RPM out of range）。"
    ),
    "45": (
        "限位已触发：限位接通时仅允许回零运动（v1.0-：Limit engaged）。"
    ),
    "46": (
        "需要先完成回零方可继续（v1.0-：Homing required）。"
    ),
    "47": (
        "Invalid gcode ID:47：ATC 当前刀具未设定，请用 M61 设定（v1.0-：Tool not set）。"
    ),
    "48": (
        "Invalid gcode ID:48：数值字冲突（v1.0-：Word conflict）。"
    ),
    "49": (
        "扩展或未文档化的错误码 49；请以具体固件版本说明为准。"
    ),
    "50": (
        "E-stop：急停已激活（v1.0-：E-stop）。"
    ),
    "60": (
        "SD 卡：挂载失败（v1.0-：SD failed to mount）。"
    ),
    "61": (
        "SD 卡：文件打开或读取失败（v1.0-：SD read failed）。"
    ),
    "62": (
        "SD 卡：目录列表失败（v1.0-：SD dir list failed）。"
    ),
    "63": (
        "SD 卡：目录未找到（v1.0-：SD dir not found）。"
    ),
    "64": (
        "SD 卡：文件为空（v1.0-：SD file empty）。"
    ),
    "70": (
        "蓝牙：初始化失败（v1.0-：Bluetooth init failed）。"
    ),
}


def get_grbl_error_explanation(error_num: str | int) -> str | None:
    """返回 error:N 对应说明；未知编号返回通用提示。"""
    key = str(int(error_num)) if str(error_num).isdigit() else str(error_num)
    if key in GRBL_ERROR_CODE_EXPLANATIONS:
        return GRBL_ERROR_CODE_EXPLANATIONS[key]
    if key.isdigit():
        return f"Grbl error:{key}（未收录编号，请参阅固件或 Grbl 文档）。"
    return None


def response_text_indicates_gcode_lock(text: str) -> bool:
    """解析后的串口文本是否含 G-code lock（error:9），表示设备已回到 APP 且代码锁定。"""
    if not text:
        return False
    sl = text.lower()
    return (
        "error:9" in sl
        or "g-code lock" in sl
        or "gcode lock" in sl
        or "msg:please unlock" in sl
        or "(v1.0-: lock)" in sl
    )


def response_text_indicates_letter_expected(text: str) -> bool:
    """解析后的串口文本是否含 error:1 / Letter expected，表示 Boot 指令已被 APP 侧 G-code 解析器接收。"""
    if not text:
        return False
    sl = text.lower()
    return (
        "error:1" in sl
        or "letter expected" in sl
        or "预期的命令字母" in text
    )


def response_hex_contains_grbl_error(response_hex: str | bytes | None, error_num: int) -> bool:
    """判断 send_command 返回内容中是否含 Grbl ``error:N``。

    串口模式返回原始十六进制字符串；WiFi/gRPC 模式返回 bytes，二者都按原始字节匹配。
    """
    if not response_hex:
        return False
    if isinstance(response_hex, bytes):
        data = response_hex
    else:
        try:
            data = bytes.fromhex(response_hex.replace(" ", ""))
        except ValueError:
            data = response_hex.encode("utf-8", errors="replace")
    # 大小写不敏感：在 bytes 上匹配 ASCII 子串
    pat = re.compile(rf"(?i)error:\s*{error_num}(?![0-9])".encode("ascii"))
    return pat.search(data) is not None


def enrich_grbl_error_lines(text: str) -> str:
    """在含 error:N 的行末追加中文说明（大小写不敏感）；单行内多段同样匹配首个 error:N。"""
    if not text:
        return text
    had_trailing_nl = text.endswith("\n") or text.endswith("\r\n")
    norm = text.replace("\r\n", "\n").rstrip("\n")
    if not norm:
        return "\n" if had_trailing_nl else text
    out_lines = []
    for line in norm.split("\n"):
        m = re.search(r"(?i)error:\s*(\d+)", line)
        if m:
            expl = get_grbl_error_explanation(m.group(1))
            if expl:
                out_lines.append(f"{line.rstrip()}    — {expl}")
                continue
        out_lines.append(line)
    result = "\n".join(out_lines)
    if had_trailing_nl:
        result += "\n"
    return result
