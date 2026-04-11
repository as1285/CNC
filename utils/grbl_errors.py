"""
Grbl 文本载荷中 error:N 的中文说明（与主窗口帧解析、OTA 串口解析共用）。
参见 Grbl 文档及常见 error 列表。
"""
from __future__ import annotations

import re

GRBL_ERROR_CODE_EXPLANATIONS = {
    "1": "没有找到预期的命令字母。G代码字由一个字母和一个值组成。",
    "2": "数字格式错误，缺少预期的G代码字值或数值格式无效。",
    "3": "Invalid statement，Grbl ‘$’ 系统命令未被识别或支持。",
    "8": "Not idle，Grbl ‘$’ 命令不能使用，除非 Grbl 是 IDLE。确保工作期间的平稳运行。",
    "9": "G-code lock，G-code指令在报警或点动状态下被锁定。",
    "20": "不支持的命令，在块中发现不支持或无效的g代码命令。",
}


def response_hex_contains_grbl_error(response_hex: str | None, error_num: int) -> bool:
    """判断串口返回的原始十六进制串（如 send_command 的返回值）中是否含 Grbl ``error:N``（在原始字节中匹配，避免二进制帧破坏解码）。"""
    if not response_hex:
        return False
    try:
        data = bytes.fromhex(response_hex.replace(" ", ""))
    except ValueError:
        return False
    # 大小写不敏感：在 bytes 上匹配 ASCII 子串
    pat = re.compile(rf"(?i)error:\s*{error_num}(?![0-9])".encode("ascii"))
    return pat.search(data) is not None


def enrich_grbl_error_lines(text: str) -> str:
    """在含 error:N 的行末追加中文说明（大小写不敏感）；单行内多段 `a | b | error:1` 同样会匹配到 error:1。"""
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
            num = m.group(1)
            expl = GRBL_ERROR_CODE_EXPLANATIONS.get(num)
            if expl:
                out_lines.append(f"{line.rstrip()}    — {expl}")
                continue
        out_lines.append(line)
    result = "\n".join(out_lines)
    if had_trailing_nl:
        result += "\n"
    return result
