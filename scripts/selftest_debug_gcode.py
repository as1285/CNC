"""离线自测：调试台 G-code 加载与过滤。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.debug_gcode import (
    DEBUG_GCODE_SCRIPTS,
    load_debug_gcode,
    normalize_log_extracted_line,
)


def main() -> int:
    assert len(DEBUG_GCODE_SCRIPTS) == 1
    assert DEBUG_GCODE_SCRIPTS[0]["id"] == "extracted"
    assert normalize_log_extracted_line("(t) ; SYS $H") == "$H"
    assert normalize_log_extracted_line("(t) ; SYS $$") == "$$"
    assert normalize_log_extracted_line("(t) ; PARAM $20=1") == "$20=1"
    assert normalize_log_extracted_line("(t) ; REALTIME 0x85  (jog cancel)") is None
    assert normalize_log_extracted_line("(t) G21 G91 X-5 F1000") == "G21 G91 X-5 F1000"

    extracted, path_e, _ = load_debug_gcode("extracted")
    assert path_e.name.endswith("_extracted.gcode")
    assert "; SYS" not in extracted
    assert extracted.splitlines()[0].startswith("(调试台：日志完整提取")
    assert "$H" in extracted
    assert "$$" in extracted
    assert "$20=1" in extracted
    assert "$130=50" in extracted
    assert "G21 G91 X-220.0 F4000" in extracted
    assert "M2" in extracted

    print("[PASS] debug_gcode")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
