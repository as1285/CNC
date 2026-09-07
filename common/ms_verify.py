# -*- coding: utf-8 -*-
"""周期上报 MS 位读取、等待与校验（外设自动测试 / 套件共用）。"""

from __future__ import annotations

import re
import threading
import time
from typing import Callable

from common.state import get_ms_bit, machstate

from core.cnc4_protocol import DRAWBAR_SPINDLE_STATUS, PROBE_LIFT_STATUS

# 与 utils.peripheral_principle_common 中 MS_* 一致
MS_TD = 27
MS_CM = 28
MS_PM = 29
MS_VCS = 37

_MS_NAMES: dict[int, str] = {
    27: "TD",
    28: "CM",
    29: "PM",
    37: "VCS",
}

_MS_VALUE_HINTS: dict[int, dict[int, str]] = {
    27: {0: "关", 1: "开", 2: "中间", 3: "运动中"},
    28: dict(DRAWBAR_SPINDLE_STATUS),
    29: dict(PROBE_LIFT_STATUS),
    # 与 core.cnc4_protocol._MS_STATUS_DECODE_SPEC 位38「虎钳加紧状态」一致
    37: {
        0: "松开",
        1: "夹紧",
        2: "从松开到静止",
        3: "从夹紧到静止",
        4: "从松开到堵转",
        5: "从夹紧到堵转",
        6: "启动时初始静止",
        7: "夹紧堵转持续",
    },
}

# 可发令的稳态：0松开 / 1夹紧 / 6上电初始静止（2/3 为运动中，不可作为决策态）
MS_VCS_SETTLED = (0, 1, 6)


# 拉刀/探针 MS 位：4/5 为故障态，6/7 为过渡态（等 0/1 稳态）
DRAWBAR_FAULT_VALUES = (4, 5)
PROBE_FAULT_VALUES = (4, 5)
DRAWBAR_SETTLED_VALUES = (0, 1)
PROBE_SETTLED_VALUES = (0, 1)


def is_drawbar_fault(val: int | None) -> bool:
    """拉刀主轴 MS 位是否为限位异常/急停未知。"""
    return val in DRAWBAR_FAULT_VALUES


def is_probe_fault(val: int | None) -> bool:
    """探针升缩 MS 位是否为限位异常/急停未知。"""
    return val in PROBE_FAULT_VALUES


def vise_cycle_cmds(cur: int | None) -> tuple[str, str, int, str, str, int]:
    """按当前 VCS 选正反指令：已夹紧(1)先松开，其余（含 6 初始静止、缺位）先夹紧。"""
    if cur == 1:
        return "M241", "松开", 0, "M242", "夹紧", 1
    return "M242", "夹紧", 1, "M241", "松开", 0


def vise_closed_loop(cur: int | None) -> bool:
    """仅松开/夹紧(0/1)可闭环等到位；6/缺位/堵转按间隔开环发令。"""
    return cur in (0, 1)


def ms_bit_label(bit_index: int, value: int | None) -> str:
    """人类可读的 MS 位说明，如 MS.CM=1(紧)。"""
    name = _MS_NAMES.get(bit_index, f"bit{bit_index}")
    if value is None:
        return f"MS.{name}=?"
    hint = _MS_VALUE_HINTS.get(bit_index, {}).get(value, str(value))
    return f"MS.{name}={value}({hint})"


def parse_ms_bits_from_text(text: str) -> str | None:
    """从 ? 或周期上报文本解析 MS 位串。"""
    m = re.search(r"<[^>]*MS:([0-9]+)", text or "") or re.search(
        r"MS:([0-9]+)", text or ""
    )
    return m.group(1) if m else None


def ingest_ms_bits_from_text(text: str) -> bool:
    """把文本中的 MS 写入 machstate 缓存；成功返回 True。"""
    bits = parse_ms_bits_from_text(text)
    if not bits:
        return False
    machstate.ms_bits = bits
    return True


def _rx_to_text(response: object) -> str:
    """把发送回包统一转成文本，供 MS 位解析。"""
    if response is None:
        return ""
    if isinstance(response, (bytes, bytearray)):
        return bytes(response).decode("utf-8", errors="replace")
    return str(response)


def seed_ms_bits_from_query(send_fn: Callable[[str | bytes], object]) -> None:
    """周期 MS 缓存为空时补一次 ?，写入 machstate。"""
    if machstate.ms_bits:
        return
    try:
        resp = send_fn("?")
    except Exception:
        return
    ingest_ms_bits_from_text(_rx_to_text(resp))


def verify_ms_bit(
    bit_index: int,
    expected: int | tuple[int, ...],
    *,
    context: str = "",
) -> tuple[bool, str]:
    """读周期缓存校验 MS；返回 (通过, 说明)。"""
    val = get_ms_bit(bit_index)
    want = (expected,) if isinstance(expected, int) else tuple(expected)
    ok = val is not None and val in want
    detail = ms_bit_label(bit_index, val)
    expect_txt = "/".join(str(t) for t in want)
    prefix = f"{context} " if context else ""
    return ok, f"{prefix}{detail} 期望={expect_txt}"


def wait_ms_bit_in(
    bit_index: int,
    targets: tuple[int, ...],
    stop: threading.Event | None = None,
    *,
    timeout_sec: float = 30.0,
    send_fn: Callable[[str | bytes], object] | None = None,
    poll_sec: float = 0.05,
    fault_values: tuple[int, ...] | None = None,
) -> tuple[float, int | None]:
    """等周期 MS 落入 targets；返回 (耗时秒, 当前值)。

    超时/停止返回 (-1, last_val)；命中 fault_values 返回 (-2, last_val)。
    """
    want = set(targets)
    faults = set(fault_values or ())
    t0 = time.time()
    last_seed = 0.0
    last_val: int | None = None
    while time.time() - t0 < timeout_sec:
        if stop is not None and stop.is_set():
            return -1.0, last_val
        last_val = get_ms_bit(bit_index)
        if last_val is not None and last_val in faults:
            return -2.0, last_val
        if last_val is not None and last_val in want:
            return time.time() - t0, last_val
        now = time.time()
        if last_val is None and send_fn is not None and now - last_seed >= 1.0:
            seed_ms_bits_from_query(send_fn)
            last_seed = now
            last_val = get_ms_bit(bit_index)
            if last_val is not None and last_val in faults:
                return -2.0, last_val
            if last_val is not None and last_val in want:
                return time.time() - t0, last_val
        if stop is not None and stop.wait(poll_sec):
            return -1.0, last_val
        elif stop is None:
            time.sleep(poll_sec)
    return -1.0, last_val
