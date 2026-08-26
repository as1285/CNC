"""自测：周期上报 MS 位写入 machstate，供探针等自动测试读取。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common.state import get_ms_bit, machstate, update_machstate_from_parsed
from core.cnc4_protocol import decode_ms_status_field_for_ui
from core.machine_status_parse import format_periodic_status_badge, parse_machine_status_text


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
    assert machstate.drawbar_spindle_status == 0
    assert machstate.wpos_z == 0.0

    ms[29] = "3"  # 运动中
    parsed2 = parse_machine_status_text(
        "<Ready|MS:" + "".join(ms) + ">"
    )
    update_machstate_from_parsed(parsed2)
    assert get_ms_bit(29) == 3

    # 位37：主轴灯光状态（非旧版「激光器是否接入」）
    ms37 = ["0"] * 40
    ms37[36] = "1"
    rows, _note = decode_ms_status_field_for_ui("".join(ms37))
    bit37 = next(r for r in rows if r[0] == 37)
    assert bit37[1] == "主轴灯光状态"
    assert bit37[3] == "开"
    parsed37 = parse_machine_status_text("<Ready|MS:" + "".join(ms37) + ">")
    assert parsed37.get("LA2") == 1

    # 位41/42：主轴喷气、刀库舵机校准
    ms42 = ["0"] * 42
    ms42[40] = "1"
    ms42[41] = "2"
    rows42, note42 = decode_ms_status_field_for_ui("".join(ms42))
    bit41 = next(r for r in rows42 if r[0] == 41)
    bit42 = next(r for r in rows42 if r[0] == 42)
    assert bit41[1] == "主轴喷气状态" and bit41[3] == "开启"
    assert bit42[1] == "刀库舵机校准状态" and bit42[3] == "未知"
    assert note42 is None
    parsed42 = parse_machine_status_text("<Ready|MS:" + "".join(ms42) + ">")
    assert parsed42.get("SJ") == 1
    assert parsed42.get("TDC") == 2

    # ms_verify：等待/校验周期 MS
    from common.ms_verify import (
        ingest_ms_bits_from_text,
        ms_bit_label,
        verify_ms_bit,
        wait_ms_bit_in,
    )

    machstate.ms_bits = ""
    ms_chk = ["0"] * 40
    ms_chk[29] = "1"
    ingest_ms_bits_from_text("<Ready|MS:" + "".join(ms_chk) + ">")
    assert verify_ms_bit(29, 1)[0]
    assert ms_bit_label(28, 1) == "MS.CM=1(紧)"
    elapsed, val = wait_ms_bit_in(29, (1,), None, timeout_sec=0.2)
    assert elapsed >= 0 and val == 1
    assert not verify_ms_bit(29, 0)[0]

    text, kind = format_periodic_status_badge({"status": "Idle", "T": 3, "S": "0"})
    assert "空闲" in text and kind == "ok"
    text, kind = format_periodic_status_badge({"status": "Alarm:23"})
    assert kind == "alarm"
    text, kind = format_periodic_status_badge({"status": "Pause"})
    assert "暂停" in text and kind == "hold"

    from core.cnc4_protocol import format_non_fefe_as_ascii, is_cnc_status_report_text
    from core.machine_status_parse import build_machine_status_table_rows

    assert is_cnc_status_report_text("<Pause|MPos:0,0,0,0>")
    assert is_cnc_status_report_text("<Moving|MPos:0,0,0,0>")
    parsed_curr = parse_machine_status_text(
        "<Ready|MPos:0,0,0,0|TM:0|CM:1|PM:2|Pc:12|Cc:34|MS:" + ("0" * 42) + ">"
    )
    assert parsed_curr.get("Pc") == 12
    assert parsed_curr.get("Cc") == 34
    assert parsed_curr.get("TM") == 0
    assert parsed_curr.get("CMc") == 1
    assert parsed_curr.get("PMc") == 2
    labels = {row[0] for row in build_machine_status_table_rows(parsed_curr)}
    assert "探针电机电流" in labels
    assert "夹紧电机电流" in labels
    assert "夹紧电机状态码" in labels

    parsed_screw = parse_machine_status_text(
        "<Ready|MPos:0,0,0,0|WPos:0,0,0,0|LD:0|FP:0|BS:50|LS:30|RS:100|MS:" + ("0" * 42) + ">"
    )
    screw_labels = {row[0] for row in build_machine_status_table_rows(parsed_screw)}
    assert "前螺杆速度" in screw_labels
    assert "左螺杆速度" in screw_labels
    assert "右螺杆速度" in screw_labels

    from core.cnc4_protocol import extract_cnc4_bracket_status_line_from_rx

    old_line = b"<Ready|MPos:0,0,0,0|ST:11.6|LD:0|SR:100|FR:100|Pc:0|Cc:0|MS:" + b"0" * 42 + b">\n"
    new_line = (
        b"<Ready|MPos:0,0,0,0|WPos:0,0,0,0|LD:0.00|FP:0|BS:0|LS:0|RS:0|TM:0|Pc:0|Cc:1399|MS:"
        + b"0" * 42
        + b">\n"
    )
    picked = extract_cnc4_bracket_status_line_from_rx(old_line + new_line)
    assert picked is not None and "BS:" in picked and "LS:" in picked

    raw = b"<Ready|MPos:1,2,3,0|Pc:0|Cc:0|MS:01>\n"
    ascii_block = format_non_fefe_as_ascii(raw, omit_ms_bit_decode=True)
    assert ascii_block is not None
    assert "按 ASCII 解释" in ascii_block
    assert "ASCII: <Ready|MPos:1,2,3,0|Pc:0|Cc:0|MS:01>" in ascii_block
    assert "探针电机电流" in ascii_block
    assert format_non_fefe_as_ascii(b"\xFE\xFE\x01\x00") is None
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "format_non_fefe_as_ascii" in src
    print("selftest_ms_bits_machstate: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
