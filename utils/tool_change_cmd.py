"""换刀/还刀指令：与小屏一致，下发 ``Tn M06``。"""

from __future__ import annotations

import re

# 换刀在固件里同步跑完才回 ok，现场一次大约二十秒；留足余量。
TOOL_CHANGE_RESPONSE_TIMEOUT_SEC = 180.0

_TOOL_CHANGE_CMD_RE = re.compile(
    r"^(?:N\d+\s+)?T\d+\s+M0?6$",
    re.IGNORECASE,
)
_TOOL_CHANGE_DONE_RE = re.compile(
    rb"(?:^|[^0-9A-Za-z])ok(?:[^0-9A-Za-z]|$)|error\s*:",
    re.IGNORECASE,
)
_BARE_TOOL_RE = re.compile(r"^T(\d+)$", re.IGNORECASE)


def tool_change_command(tool_number: int | str) -> str:
    """返回换刀或还刀指令。``T0`` / ``0`` 都是还刀。"""
    text = str(tool_number).strip().upper()
    if text.startswith("T"):
        text = text[1:].strip()
    if not text.isdigit():
        raise ValueError(f"刀号无效: {tool_number}")
    return f"T{int(text)} M06"


def is_tool_change_command(command) -> bool:
    """判断是否为换刀/还刀行，含执行器加上的 ``N`` 行号。"""
    if not isinstance(command, str):
        return False
    return bool(_TOOL_CHANGE_CMD_RE.fullmatch(command.strip()))


def ensure_tool_change_command(command: str) -> str:
    """裸 ``Tn`` 补成 ``Tn M06``；其它指令原样返回。"""
    text = str(command or "").strip()
    match = _BARE_TOOL_RE.fullmatch(text)
    if match:
        return tool_change_command(match.group(1))
    return text


def tool_change_response_complete(buf: bytes | bytearray | None) -> bool:
    """换刀应答是否已经收到 ``ok`` 或 ``error:``。"""
    if not buf:
        return False
    return bool(_TOOL_CHANGE_DONE_RE.search(bytes(buf)))
