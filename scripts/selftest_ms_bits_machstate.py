"""自测：周期上报 MS 位写入 machstate，供探针等自动测试读取。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from auto_test.common.state import get_ms_bit, machstate, update_machstate_from_parsed
from core.machine_status_parse import parse_machine_status_text


def main() -> int:
    machstate.ms_bits = ""
    # 构造含 MS 的状态行：PM 在 index 29
    ms = ["0"] * 40
    ms[29] = "1"  # 降
    line = "<Ready|MPos:0,0,0,0|WPos:0,0,0,0|MS:" + "".join(ms) + ">"
    parsed = parse_machine_status_text(line)
    assert parsed.get("PM") == 1
    update_machstate_from_parsed(parsed)
    assert machstate.ms_bits[29] == "1"
    assert get_ms_bit(29) == 1
    assert get_ms_bit(28) == 0
    assert get_ms_bit(99) is None

    ms[29] = "3"  # 运动中
    parsed2 = parse_machine_status_text(
        "<Ready|MS:" + "".join(ms) + ">"
    )
    update_machstate_from_parsed(parsed2)
    assert get_ms_bit(29) == 3

    print("selftest_ms_bits_machstate: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
