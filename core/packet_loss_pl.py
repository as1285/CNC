"""解析主控 ``$PL`` 回显：各子模块通信丢包统计（固件 ``packet_record_obj``）。

固件结构（``poll_deal.h`` / ``packetRecord``）每路 4 个字段::

    [loss_time, send_count, loss_count, loss_probability]

- ``loss_time``：最近一次丢包时刻相对统计起点的 tick（ms）
- ``send_count``：发送次数（含重发计数）
- ``loss_count``：丢包/超时次数
- ``loss_probability``：``loss_count / send_count``（固件 float，6 位小数）

查询：串口发送 ``$PL``；固件 ``system.c`` case ``'L'`` 按数组下标 0..6 逐行输出。

数组下标与通信对象（与固件 ``poll_deal.c`` / ``poll_deal_vice.c`` / ``spindle_control.c`` 一致）::

    下标  RS485 ID   对象
    ----  ---------  ------------------
    0     1          刀库
    1     2          预留（未使用）
    2     3          主轴末端板
    3     4          第四轴
    4     5          电动虎钳
    5     —          副控制器（USART 虎钳/副控通道，``VICE_PKT_STAT_IDX``）
    6     —          变频器（UART4 Modbus，英威腾/汇腾主轴）

说明：RS485 统计下标 = 从机 ID − 1（ID 仅 1..5）；下标 5、6 非 RS485 总线。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# $PL 回包行序 = packet_record_obj 数组下标 0..6
PL_MODULE_LABELS: tuple[str, ...] = (
    "刀库",           # 0  RS485 id=1
    "预留",           # 1  RS485 id=2（固件未接）
    "主轴末端板",     # 2  RS485 id=3
    "第四轴",         # 3  RS485 id=4
    "电动虎钳",       # 4  RS485 id=5
    "副控制器",       # 5  vice USART
    "变频器",         # 6  主轴变频器 UART4
)

# RS485 从机 ID → $PL 数组下标（与固件 rs485_stat_index 一致）
PL_RS485_ID_TO_INDEX: dict[int, int] = {i: i - 1 for i in range(1, 6)}

PL_EXPECTED_MODULES = 7

_PL_ROW_RE = re.compile(
    r"\[\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*\]"
)


@dataclass(frozen=True)
class PacketLossModuleStat:
    """单行 ``[loss_time, send_count, loss_count, loss_probability]``。"""

    index: int
    name: str
    loss_time: int
    send_count: int
    loss_count: int
    loss_probability: float

    @property
    def computed_probability(self) -> float:
        """按发送/丢失次数重算丢包率。"""
        if self.send_count <= 0:
            return 0.0 if self.loss_count <= 0 else 1.0
        return self.loss_count / self.send_count

    @property
    def active(self) -> bool:
        """有发送计数视为该通道在统计周期内有过通信。"""
        return self.send_count > 0

    def probability_ok(self, *, epsilon: float = 1e-4) -> bool:
        """固件上报概率与 send/loss 是否一致。"""
        return abs(self.loss_probability - self.computed_probability) <= epsilon


def _response_to_bytes(resp: object) -> bytes:
    """把各类 send_command 返回值压成原始字节。"""
    if isinstance(resp, (bytes, bytearray)):
        return bytes(resp)
    if resp is None:
        return b""
    if isinstance(resp, tuple) and len(resp) >= 2:
        # serial_comm.send_command 风格 (ok, info)
        return _response_to_bytes(resp[1])
    if isinstance(resp, dict):
        for key in ("raw", "response", "payload", "data", "text"):
            if key in resp and resp[key] is not None:
                return _response_to_bytes(resp[key])
        return str(resp).encode("utf-8", errors="replace")
    return str(resp).encode("utf-8", errors="replace")


def _candidate_texts(data: bytes) -> list[str]:
    """多层解码：明文 / FE FE 载荷 / ASCII-HEX / WiFi 展示文本。"""
    texts: list[str] = []
    if not data:
        return texts

    def _add(s: str) -> None:
        """去空白后把非空候选文本加入列表（去重）。"""
        s = (s or "").strip()
        if s and s not in texts:
            texts.append(s)

    try:
        _add(data.decode("utf-8", errors="replace"))
    except Exception:
        pass

    try:
        from core.machine_param_settings import _iter_candidate_text_lines

        joined = "\n".join(_iter_candidate_text_lines(data))
        _add(joined)
    except Exception:
        pass

    try:
        from core.wifi_wire import format_wifi_response_text

        _add(format_wifi_response_text(data, max_chars=8000))
    except Exception:
        pass

    return texts


def _parse_stats_from_text(text: str) -> list[PacketLossModuleStat]:
    """从文本中按行正则解析各子模块丢包统计。"""
    stats: list[PacketLossModuleStat] = []
    for i, m in enumerate(_PL_ROW_RE.finditer(text or "")):
        name = (
            PL_MODULE_LABELS[i]
            if i < len(PL_MODULE_LABELS)
            else f"子模块{i}"
        )
        stats.append(
            PacketLossModuleStat(
                index=i,
                name=name,
                loss_time=int(m.group(1)),
                send_count=int(m.group(2)),
                loss_count=int(m.group(3)),
                loss_probability=float(m.group(4)),
            )
        )
    return stats


def parse_pl_response(data: bytes | str | None) -> list[PacketLossModuleStat]:
    """从 ``$PL`` 原始回包解析各子模块统计；不足 7 行则按实际行数返回。"""
    if data is None:
        return []
    if isinstance(data, str):
        stats = _parse_stats_from_text(data)
        if stats:
            return stats
        data = data.encode("utf-8", errors="replace")
    raw = bytes(data) if isinstance(data, (bytes, bytearray)) else _response_to_bytes(data)
    best: list[PacketLossModuleStat] = []
    for text in _candidate_texts(raw):
        stats = _parse_stats_from_text(text)
        if len(stats) > len(best):
            best = stats
        if len(best) >= PL_EXPECTED_MODULES:
            break
    return best


def format_pl_table(stats: list[PacketLossModuleStat]) -> str:
    """人类可读表格文本。"""
    if not stats:
        return "（未解析到 $PL 数据行）\n"
    lines = [
        "子模块通信丢包率 ($PL)",
        f"{'索引':<4} {'名称':<10} {'统计时长':>12} {'发送':>10} {'丢失':>8} {'丢包率':>10}",
        "-" * 62,
    ]
    for s in stats:
        lines.append(
            f"{s.index:<4} {s.name:<10} {s.loss_time:>12} "
            f"{s.send_count:>10} {s.loss_count:>8} {s.loss_probability:>10.6f}"
        )
    return "\n".join(lines) + "\n"


def preview_pl_raw(resp: object, *, max_chars: int = 240) -> str:
    """失败诊断：截取回包预览。"""
    raw = _response_to_bytes(resp)
    if not raw:
        return "(空响应)"
    texts = _candidate_texts(raw)
    text = texts[0] if texts else raw.decode("utf-8", errors="replace")
    text = text.replace("\r", "\\r").replace("\n", "\\n")
    if len(text) > max_chars:
        return text[:max_chars] + "…"
    return text


def parse_pl_from_response(resp: object) -> list[PacketLossModuleStat]:
    """从 send_command 返回值解析 $PL。"""
    return parse_pl_response(_response_to_bytes(resp))
