"""自测：周期上报 MS 位写入 machstate，供探针等自动测试读取。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common.state import get_ms_bit, machstate, update_machstate_from_parsed
from core.cnc4_protocol import decode_ms_status_field_for_ui
from core.machine_status_parse import (
    build_machine_status_table_rows,
    format_periodic_status_badge,
    format_rate_override_banner,
    format_rate_override_toolbar,
    merge_machine_status_snapshots,
    parse_machine_status_text,
)


def main() -> int:
    """运行本文件离线自测。"""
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
    assert bit42[1] == "刀库舵机校准状态" and bit42[3] == "校准失败"
    assert note42 is not None and "长度不足" in note42
    parsed42 = parse_machine_status_text("<Ready|MS:" + "".join(ms42) + ">")
    assert parsed42.get("SJ") == 1
    assert parsed42.get("TDC") == 2

    # 位43–47：松刀补偿堵转、毛刷装卸与分段接入（1.0.53 起）
    ms47 = ["0"] * 47
    ms47[42] = "1"
    ms47[43] = "1"
    ms47[44] = "2"
    ms47[45] = "1"
    ms47[46] = "1"
    rows47, note47 = decode_ms_status_field_for_ui("".join(ms47))
    assert note47 is None
    by_bit = {r[0]: r for r in rows47}
    assert by_bit[43][1:] == ("拉刀松刀补偿后堵转", 1, "堵转")
    assert by_bit[44][1:] == ("拉刀松刀补偿前堵转", 1, "堵转")
    assert by_bit[45][1:] == ("毛刷头需要装卸", 2, "需要卸载毛刷")
    assert by_bit[46][1:] == ("一段毛刷接入", 1, "接入")
    assert by_bit[47][1:] == ("二段毛刷接入", 1, "接入")
    assert by_bit[21][3] == "关"
    parsed47 = parse_machine_status_text("<Ready|MS:" + "".join(ms47) + ">")
    assert parsed47.get("CSA") == 1
    assert parsed47.get("CSB") == 1
    assert parsed47.get("BRN") == 2
    assert parsed47.get("BR1") == 1
    assert parsed47.get("BR2") == 1
    labels47 = {r[0]: r[2] for r in build_machine_status_table_rows(parsed47)}
    assert labels47["拉刀松刀补偿后堵转"] == "堵转"
    assert labels47["毛刷头需要装卸"] == "需要卸载毛刷"
    assert labels47["二段毛刷接入"] == "接入"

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
    ms_draw = ["0"] * 42
    ms_draw[28] = "4"
    rows_d, _ = decode_ms_status_field_for_ui("".join(ms_draw))
    bit29 = next(r for r in rows_d if r[0] == 29)
    assert bit29[3] == "限位异常"

    assert ms_bit_label(28, 1) == "MS.CM=1(紧)"
    assert ms_bit_label(37, 6) == "MS.VCS=6(启动时初始静止)"
    from common.ms_verify import vise_closed_loop, vise_cycle_cmds

    assert vise_cycle_cmds(1)[0] == "M241"
    assert vise_cycle_cmds(0)[0] == "M242"
    assert vise_cycle_cmds(6)[0] == "M242"
    assert vise_cycle_cmds(None)[0] == "M242"
    assert vise_closed_loop(0) and vise_closed_loop(1)
    assert not vise_closed_loop(6) and not vise_closed_loop(None)
    elapsed, val = wait_ms_bit_in(29, (1,), None, timeout_sec=0.2)
    assert elapsed >= 0 and val == 1
    assert not verify_ms_bit(29, 0)[0]

    machstate.ms_bits = ""
    ms_fault = ["0"] * 40
    ms_fault[28] = "4"
    ingest_ms_bits_from_text("<Ready|MS:" + "".join(ms_fault) + ">")
    elapsed_f, val_f = wait_ms_bit_in(
        28, (0, 1), None, timeout_sec=0.2, fault_values=(4, 5)
    )
    assert elapsed_f == -2.0 and val_f == 4

    text, kind = format_periodic_status_badge({"status": "Idle", "T": 3, "S": "0"})
    assert "空闲" in text and kind == "ok"
    text, kind = format_periodic_status_badge({"status": "Alarm:23"})
    assert kind == "alarm"

    # 状态行 CM: → CMc「夹紧电机状态码」含义
    def _cm_meaning(code: int) -> str:
        """根据 CM 状态码查表返回夹紧电机含义。"""
        rows = {
            r[0]: r[2]
            for r in build_machine_status_table_rows(
                parse_machine_status_text(f"<Idle|CM:{code}>")
            )
        }
        return rows["夹紧电机状态码"]

    assert _cm_meaning(0) == "松"
    assert _cm_meaning(1) == "紧"
    assert _cm_meaning(2) == "中间"
    assert _cm_meaning(3) == "正在运动"
    assert _cm_meaning(4) == "限位异常"
    assert _cm_meaning(6) == "紧刀中"
    assert _cm_meaning(7) == "松刀中"
    cm0 = {
        r[0]: r
        for r in build_machine_status_table_rows(
            parse_machine_status_text("<Idle|CM:0|Cc:1042>")
        )
    }
    assert cm0["夹紧电机状态码"][1:] == ("0", "松")
    text, kind = format_periodic_status_badge({"status": "Pause"})
    assert "暂停" in text and kind == "hold"

    from core.cnc4_protocol import (
        format_non_fefe_as_ascii,
        is_cnc_status_report_text,
        strip_cnc_status_report_lines,
    )

    assert is_cnc_status_report_text("<Pause|MPos:0,0,0,0>")
    assert is_cnc_status_report_text("<Moving|MPos:0,0,0,0>")
    status = "<Ready|MPos:-1,0,0,0|WPos:0,0,0,0|T:1|PADS:[0,0]>"
    mixed = status + "\n{'toolData':[null],'T':1}\n" + status
    kept = strip_cnc_status_report_lines(mixed)
    assert "toolData" in kept and "Ready" not in kept
    inline = strip_cnc_status_report_lines(status + "{'toolData':[[1]],'T':2}")
    assert inline == "{'toolData':[[1]],'T':2}"
    parsed_curr = parse_machine_status_text(
        "<Ready|MPos:0,0,0,0|TM:0|CM:1|PM:2|Pc:12|Cc:34|Ic:660|MS:" + ("0" * 42) + ">"
    )
    assert parsed_curr.get("Pc") == 12
    assert parsed_curr.get("Cc") == 34
    assert parsed_curr.get("Ic") == 660
    assert parsed_curr.get("TM") == 0
    assert parsed_curr.get("CMc") == 1
    assert parsed_curr.get("PMc") == 2
    labels = {row[0] for row in build_machine_status_table_rows(parsed_curr)}
    assert "探针电机电流" in labels
    assert "夹紧电机电流" in labels
    ic_row = next(r for r in build_machine_status_table_rows(parsed_curr) if r[0] == "变频器工作电流")
    assert ic_row[1:] == ("660", "mA")
    assert "夹紧电机状态码" in labels

    parsed_screw = parse_machine_status_text(
        "<Ready|MPos:0,0,0,0|WPos:0,0,0,0|LD:0|FP:0|BS:50|LS:30|RS:100|MS:" + ("0" * 42) + ">"
    )
    screw_labels = {row[0] for row in build_machine_status_table_rows(parsed_screw)}
    assert "前螺杆速度" in screw_labels
    assert "左螺杆速度" in screw_labels
    assert "右螺杆速度" in screw_labels

    # status 行与 MS 行交替出现时，合并快照避免表格字段闪烁；SF:% 与 MS.SF 风扇共存
    status_line = (
        "<Idle|MPos:0.000,0.000,0.000,0.000|FS:0,0|Ov:100,100,100|A:S|"
        "Pn:|WCO:0.000,0.000,0.000,0.000|Bf:15,128|Ln:0|SS:5|ST:30.3|SF:100|SP:0>"
    )
    ms_line = "<Idle|MPos:0.000,0.000,0.000,0.000|MS:" + ("0" * 42) + ">"
    snap_status = parse_machine_status_text(status_line)
    assert snap_status.get("SFpct") == "100"
    assert "SS" in snap_status and "ST" in snap_status and "SP" in snap_status
    snap_ms = parse_machine_status_text(ms_line)
    assert "SF" in snap_ms  # MS 风扇位
    merged = merge_machine_status_snapshots(snap_status, snap_ms)
    assert merged.get("SFpct") == "100"
    assert merged.get("SS") == "5"
    assert merged.get("ST") == "30.3"
    assert merged.get("SP") == "0"
    assert "SF" in merged
    labels_ms = {r[0] for r in build_machine_status_table_rows(merged)}
    assert "主轴状态" in labels_ms
    assert "主轴温度" in labels_ms
    assert "主轴倍率" in labels_ms
    assert "主轴转速" in labels_ms
    assert "实际进给与主轴速度" in labels_ms
    assert "主轴风扇" in labels_ms
    for r in build_machine_status_table_rows(merged):
        if r[0] == "主轴倍率":
            assert r[1] == "100" and r[2] == "%"
            break
    else:
        raise AssertionError("missing 主轴倍率")

    from core.cnc4_protocol import extract_cnc4_bracket_status_line_from_rx

    old_line = b"<Ready|MPos:0,0,0,0|ST:11.6|LD:0|SR:100|FR:100|Pc:0|Cc:0|MS:" + b"0" * 42 + b">\n"
    new_line = (
        b"<Ready|MPos:0,0,0,0|WPos:0,0,0,0|LD:0.00|FP:0|BS:0|LS:0|RS:0|TM:0|Pc:0|Cc:1399|MS:"
        + b"0" * 42
        + b">\n"
    )
    live = parse_machine_status_text(
        "<Ready|WPos:0,0,0,0|MPos:0,0,0,0|F:0|SR:100|FR:150|FS:0,0|MS:" + ("0" * 42) + ">"
    )
    mixed = (
        b"<Ready|MPos:0,0,0,0|WPos:1,2,3,0|LD:0|FP:0|BS:0|LS:0|RS:0|TM:0|MS:"
        + b"0" * 42
        + b">\n"
        b"<Ready|MPos:0,0,0,0|WPos:1,2,3,0|T:0|F:0|S:0|G:54|SR:100|FR:100|Pc:0|Cc:0>\n"
    )
    from core.machine_status_parse import parse_merged_machine_status_from_rx

    mixed_banner = format_rate_override_banner(parse_merged_machine_status_from_rx(mixed))
    assert mixed_banner == (
        "进给倍率 FR: 100%\n主轴倍率 SR: 100%\n实际进给 —\n主轴速度 —"
    ), mixed_banner
    banner = format_rate_override_banner(live)
    assert banner == (
        "进给倍率 FR: 150%\n主轴倍率 SR: 100%\n实际进给 0\n主轴速度 0"
    ), banner
    toolbar = format_rate_override_toolbar(live)
    assert toolbar == (
        "进给倍率 FR: 150%   主轴倍率 SR: 100%   实际进给 0   主轴速度 0"
    ), toolbar
    both = parse_machine_status_text(
        "<Ready|FR:100|SR:100|FS:0,16384|MS:" + ("0" * 42) + ">"
    )
    both_bar = format_rate_override_toolbar(both)
    assert "实际进给 0" in both_bar and "主轴速度 16384" in both_bar, both_bar
    assert "加工速率倍率" in {r[0] for r in build_machine_status_table_rows(live)}

    picked = extract_cnc4_bracket_status_line_from_rx(old_line + new_line)
    assert picked is not None and "BS:" in picked and "LS:" in picked

    raw = b"<Ready|MPos:1,2,3,0|Pc:0|Cc:0|Ic:0|MS:01>\n"
    ascii_block = format_non_fefe_as_ascii(raw, omit_ms_bit_decode=True)
    assert ascii_block is not None
    assert "按 ASCII 解释" in ascii_block
    assert "ASCII: <Ready|MPos:1,2,3,0|Pc:0|Cc:0|Ic:0|MS:01>" in ascii_block
    assert "探针电机电流" in ascii_block
    assert "变频器工作电流 Ic (mA)" in ascii_block
    assert "[Ic] = 0" in ascii_block
    assert format_non_fefe_as_ascii(b"\xFE\xFE\x01\x00") is None
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "format_non_fefe_as_ascii" in src
    print("selftest_ms_bits_machstate: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
