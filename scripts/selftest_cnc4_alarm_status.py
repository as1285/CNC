# -*- coding: utf-8 -*-
"""离线自测：Alarm 故障码释义与日志 enrich。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {name}")


def test_alarm_table_complete() -> None:
    """断言 Alarm 0–46 释义表完整且关键码文案正确。"""
    from core.cnc4_alarm_status import (
        ALARM_CODE_DESCRIPTION,
        ALARM_CODE_TRIGGER,
        format_alarm_code_table_text,
        iter_alarm_code_table,
    )

    assert len(ALARM_CODE_DESCRIPTION) == 46
    assert 40 not in ALARM_CODE_DESCRIPTION
    assert ALARM_CODE_DESCRIPTION[11].startswith("电机报警")
    assert "11-x" in ALARM_CODE_DESCRIPTION[11]
    assert ALARM_CODE_DESCRIPTION[23].startswith("松刀")
    assert "加紧电机" in ALARM_CODE_DESCRIPTION[23]
    assert ALARM_CODE_DESCRIPTION[24].startswith("主轴变频器故障")
    assert "换刀/还刀时" in ALARM_CODE_DESCRIPTION[26]
    assert "换刀/还刀时" in ALARM_CODE_DESCRIPTION[34]
    assert "变频器参数" in ALARM_CODE_DESCRIPTION[35]
    assert "$53" in ALARM_CODE_DESCRIPTION[39]
    assert "没读到刀" in ALARM_CODE_DESCRIPTION[41]
    assert "$65" in ALARM_CODE_DESCRIPTION[42]
    assert "占位" in ALARM_CODE_DESCRIPTION[43]
    assert "上下限位" in ALARM_CODE_DESCRIPTION[44]
    assert "紧刀未到限位" in ALARM_CODE_DESCRIPTION[45]
    assert "松刀未到限位" in ALARM_CODE_DESCRIPTION[46]
    assert "$65" in ALARM_CODE_TRIGGER[42]
    assert "Alarm:24-xx-yy" in ALARM_CODE_TRIGGER[24] or "24-xx-yy" in ALARM_CODE_TRIGGER[24]
    assert "11-x" in ALARM_CODE_TRIGGER[11]
    rows = iter_alarm_code_table()
    assert rows[0][0] == 0 and rows[-1][0] == 46
    text = format_alarm_code_table_text()
    assert "11-x" in text and "24-xx-yy" in text and "没读到刀" in text
    assert "松刀补偿" in text and "松刀未到限位" in text
    assert "Ready" in text and "换刀中" in text
    _ok("alarm table 0-46")


def test_enrich_and_explain() -> None:
    """断言日志 enrich 与 Alarm:24 子码解释。"""
    from core.cnc4_alarm_status import (
        describe_alarm_24_subcodes,
        enrich_cnc4_alarm_lines,
        explain_cnc4_alarm_status_payload,
        format_alarm_code_line,
    )

    raw = "<Alarm:23|MPos:0,0,0>"
    enriched = enrich_cnc4_alarm_lines(raw)
    assert "—" in enriched and "紧刀" in enriched
    expl = explain_cnc4_alarm_status_payload("Alarm:10")
    assert expl and "急停" in expl and "触发:" in expl
    assert "Alarm:10" in format_alarm_code_line(10)
    sub = enrich_cnc4_alarm_lines("Alarm:24-1-8")
    assert "变频器" in sub and "1" in sub and "8" in sub
    detail = explain_cnc4_alarm_status_payload("Alarm:24-1-8")
    assert detail and "变频器" in detail and "触发:" in detail
    assert "一级子码 1" in describe_alarm_24_subcodes(1, 8)
    motor = enrich_cnc4_alarm_lines("Alarm:11-2")
    assert "电机报警-2" in motor
    motor_expl = explain_cnc4_alarm_status_payload("Alarm:11-4")
    assert motor_expl and "电机报警-4" in motor_expl and "触发:" in motor_expl
    assert "没读到刀" in (explain_cnc4_alarm_status_payload("Alarm:41") or "")
    assert "堵转" in (explain_cnc4_alarm_status_payload("Alarm:42") or "")
    assert "上下限位" in (explain_cnc4_alarm_status_payload("Alarm:44") or "")
    assert "松刀未到限位" in (explain_cnc4_alarm_status_payload("Alarm:46") or "")
    assert explain_cnc4_alarm_status_payload("ATC") == "换刀中"
    _ok("enrich + explain + Alarm:24-xx-yy")


def test_soft_estop_auto_unlock() -> None:
    """断言软急停锁存判定与自动解锁上升沿。"""
    from core.cnc4_alarm_status import (
        is_soft_estop_alarm,
        should_auto_unlock_on_status,
    )

    assert is_soft_estop_alarm("Alarm", 0) is True
    assert is_soft_estop_alarm("Alarm:0") is True
    assert is_soft_estop_alarm("Alarm:3") is True
    assert is_soft_estop_alarm("Alarm", 3) is True
    assert is_soft_estop_alarm("Ready", 0) is False
    assert is_soft_estop_alarm("Alarm", 10) is False
    assert is_soft_estop_alarm("Alarm:1") is False
    assert is_soft_estop_alarm("Alarm:2") is False
    assert should_auto_unlock_on_status(
        enabled=True, prev_status="Ready", status="Alarm", code=0
    )
    assert should_auto_unlock_on_status(
        enabled=True, prev_status="Moving", status="Alarm:3", code=3
    )
    assert should_auto_unlock_on_status(
        enabled=True,
        prev_status="Alarm",
        prev_code=10,
        status="Alarm",
        code=0,
    )
    assert not should_auto_unlock_on_status(
        enabled=False, prev_status="Ready", status="Alarm", code=0
    )
    assert not should_auto_unlock_on_status(
        enabled=True, prev_status="Ready", status="Alarm", code=10
    )
    assert not should_auto_unlock_on_status(
        enabled=True, prev_status="Alarm", prev_code=0, status="Alarm", code=0
    )
    assert not should_auto_unlock_on_status(
        enabled=True,
        prev_status="Ready",
        status="Alarm",
        code=0,
        connected=False,
    )
    assert not should_auto_unlock_on_status(
        enabled=True,
        prev_status="Ready",
        status="Alarm",
        code=0,
        unlock_busy=True,
    )
    assert not should_auto_unlock_on_status(
        enabled=True,
        prev_status="Ready",
        status="Alarm",
        code=0,
        now_mono=3.0,
        last_unlock_mono=2.5,
        cooldown_sec=2.0,
    )
    _ok("soft estop auto unlock policy")


def test_menu_wiring() -> None:
    """断言主窗口故障码表菜单与 enrich 接线。"""
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_show_alarm_code_table" in src
    assert "Alarm 故障码表" in src
    assert "enrich_cnc4_alarm_lines" in src
    assert "iter_grbl_error_table" in src
    assert "addTab(error_table, \"error\")" in src
    assert "addTab(status_table, \"状态\")" in src
    assert "iter_status_word_table" in src
    assert "height_lines=2" in src and "fixed=True" in src
    _ok("main_window alarm table menu")


def test_grbl_error_product_table() -> None:
    """断言 GRBL error 产品表与链接格式。"""
    from utils.grbl_errors import (
        format_grbl_error_table_text,
        get_grbl_error_explanation,
        iter_grbl_error_table,
    )

    assert "Not Ready" in (get_grbl_error_explanation(8) or "")
    assert "负数" in (get_grbl_error_explanation(4) or "")
    assert "模态组" in (get_grbl_error_explanation(21) or "")
    assert "最大允许值" in (get_grbl_error_explanation(38) or "")
    assert "系统命令" in (get_grbl_error_explanation(3) or "")
    from utils.grbl_errors import enrich_grbl_error_lines

    assert "系统命令" in enrich_grbl_error_lines("error:3")
    from core.ota_upgrade import format_serial_chunk_with_parse

    parsed = format_serial_chunk_with_parse("接收数据", b"error:3\n")
    assert "解析" in parsed and "系统命令" in parsed
    codes = [c for c, _d in iter_grbl_error_table()]
    assert "1" in codes and "38" in codes
    text = format_grbl_error_table_text()
    assert "error:1" in text and "https://www.grbl.cc/1-5" in text
    _ok("grbl error product table")


def main() -> int:
    """运行本文件离线自测。"""
    test_alarm_table_complete()
    test_enrich_and_explain()
    test_soft_estop_auto_unlock()
    test_menu_wiring()
    test_grbl_error_product_table()
    print("\nAll cnc4_alarm_status selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
