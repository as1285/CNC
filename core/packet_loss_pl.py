"""解析主控 ``$PL`` 回显：各子模块通信丢包统计（固件 ``packet_record_obj``）。"""

from __future__ import annotations

import re
from dataclasses import dataclass

# 与固件 case 'L' 循环 0..6 一致；名称可按现场协议表修订
PL_MODULE_LABELS: tuple[str, ...] = (
    "子模块0",
    "子模块1",
    "子模块2",
    "子模块3",
    "子模块4",
    "子模块5",
    "子模块6",
)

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


def _response_to_text(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, (bytes, bytearray)):
        return bytes(data).decode("utf-8", errors="replace")
    return str(data)


def _response_to_bytes(resp: object) -> bytes:
    if isinstance(resp, (bytes, bytearray)):
        return bytes(resp)
    if resp is None:
        return b""
    text = str(resp)
    try:
        from core.wifi_wire import format_wifi_response_text

        wifi = format_wifi_response_text(text.encode("utf-8", errors="replace"))
        if wifi:
            return wifi.encode("utf-8", errors="replace")
    except Exception:
        pass
    return text.encode("utf-8", errors="replace")


def parse_pl_response(data: bytes | str | None) -> list[PacketLossModuleStat]:
    """从 ``$PL`` 原始回包解析各子模块统计；不足 7 行则按实际行数返回。"""
    text = _response_to_text(data)
    stats: list[PacketLossModuleStat] = []
    for i, m in enumerate(_PL_ROW_RE.finditer(text)):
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


def parse_pl_from_response(resp: object) -> list[PacketLossModuleStat]:
    """从 send_command 返回值解析 $PL。"""
    return parse_pl_response(_response_to_bytes(resp))
