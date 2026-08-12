# -*- coding: utf-8 -*-
"""离线自测：Alarm 故障码释义与日志 enrich。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    print(f"[PASS] {name}")


def test_alarm_table_complete() -> None:
    from core.cnc4_alarm_status import (
        ALARM_CODE_DESCRIPTION,
        ALARM_CODE_TRIGGER,
        iter_alarm_code_table,
    )

    assert len(ALARM_CODE_DESCRIPTION) == 35
    assert ALARM_CODE_DESCRIPTION[23].startswith("松刀")
    assert "加紧电机" in ALARM_CODE_DESCRIPTION[23]
    assert ALARM_CODE_DESCRIPTION[24].startswith("主轴变频器故障")
    assert "换刀/还刀时" in ALARM_CODE_DESCRIPTION[26]
    assert "换刀/还刀时" in ALARM_CODE_DESCRIPTION[34]
    assert "Alarm:24-xx-yy" in ALARM_CODE_TRIGGER[24] or "24-xx-yy" in ALARM_CODE_TRIGGER[24]
    rows = iter_alarm_code_table()
    assert rows[0][0] == 0 and rows[-1][0] == 34
    _ok("alarm table 0-34")


def test_enrich_and_explain() -> None:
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
    _ok("enrich + explain + Alarm:24-xx-yy")


def test_menu_wiring() -> None:
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_show_alarm_code_table" in src
    assert "Alarm 故障码表" in src
    assert "enrich_cnc4_alarm_lines" in src
    _ok("main_window alarm table menu")


def main() -> int:
    test_alarm_table_complete()
    test_enrich_and_explain()
    test_menu_wiring()
    print("\nAll cnc4_alarm_status selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
