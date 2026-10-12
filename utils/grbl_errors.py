"""
Grbl 文本载荷中 error:N 的中文说明（与主窗口帧解析、OTA 串口解析共用）。

映射依据：常见 Grbl v1.1+ 错误代码表；对应 v1.0 时期英文简述与中文释义合并为一行便于日志展示。
"""
from __future__ import annotations

import re

# 键为 error: 后的十进制编号字符串；1–38 对照产品故障码表，其余保留 Grbl 常见释义
GRBL_ERROR_CODE_EXPLANATIONS: dict[str, str] = {
    "1": "没有找到预期的命令字母，G代码字由一个字母和一个值组成。",
    "2": "数字格式错误，缺少预期的G代码字值或数值格式无效。",
    "3": "Invalid statement，Grbl ‘$’ 系统命令未被识别或支持。",
    "4": "参数值不能为负数，如 $48=-1 就会报错。",
    "5": "设置项被禁用。",
    "6": "步进脉冲宽度低于最小限制，设置 $0 太小会触发。",
    "7": "设置读取失败，通常是 EEPROM/配置读取异常。",
    "8": "Not idle，Grbl ‘$’ 命令不能使用，除非 Grbl 是 IDLE。确保工作期间的平稳运行。",
    "9": "G-code lock，G-code指令在报警或点动状态下被锁定。",
    "10": "软限位相关错误，开启软限位 $20=1 但是没有开启回零 $22，就会触发。",
    "11": "数据溢出。",
    "12": "超过最大步进频率。",
    "13": "安全门/门控状态不允许执行。",
    "14": "命令行长度超出限制。",
    "15": "运动行程超出限制。",
    "16": "Jog 点动命令无效。",
    "17": "激光模式设置被禁用或未编译支持。",
    "18": (
        "复位断言（Reset asserted）；详见固件说明（v1.0-：Reset asserted）。"
    ),
    "19": (
        "非正值（Non-positive value）；此处需要正值（v1.0-：Non-positive）。"
    ),
    "20": "不支持的命令，在块中发现不支持或无效的g代码命令。",
    "21": "G-code 模态组冲突，如 G0 G1 X10 就会报错。",
    "22": "未定义进给速度。",
    "23": "命令值必须是整数。",
    "24": "轴命令冲突。",
    "25": "G-code 字重复，例如给 G91 X-20 X-10 F100 就会报错。",
    "26": "缺少轴参数，例如 G91 F100。",
    "27": "行号无效。",
    "28": "缺少必要的数值参数。",
    "29": "不支持的坐标系。",
    "30": "G53 搭配了无效运动模式。",
    "31": "当前命令不应包含轴参数。",
    "32": "当前平面内缺少轴参数。",
    "33": "目标位置无效。",
    "34": "圆弧半径错误。",
    "35": "当前平面缺少偏移参数。",
    "36": "存在未使用/多余的 G-code 字。",
    "37": "G43 动态刀长补偿轴错误。",
    "38": "G-code 参数值超出最大允许值。",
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


def iter_grbl_error_table() -> list[tuple[str, str]]:
    """错误码表行：(编号, 说明)，按数字编号排序。"""

    def _key(item: tuple[str, str]) -> tuple[int, str]:
        """把错误码编成数字优先的排序键。"""
        num, _desc = item
        return (int(num), num) if num.isdigit() else (10**9, num)

    return sorted(GRBL_ERROR_CODE_EXPLANATIONS.items(), key=_key)


def format_grbl_error_table_text() -> str:
    """纯文本 error 错误码表（菜单导出/复制用）。"""
    lines = ["error 错误码表（对照产品故障码表 / Grbl）", ""]
    lines.append(f"{'码':>8}  说明")
    lines.append("-" * 80)
    for code, desc in iter_grbl_error_table():
        lines.append(f"error:{code:<4}  {desc}")
    lines.append("")
    lines.append("详细报警信息：https://www.grbl.cc/1-5")
    return "\n".join(lines) + "\n"
