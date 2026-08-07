# -*- coding: utf-8 -*-
"""离线自测：RFID 写入读回校验。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    print(f"[PASS] {name}")


def test_parse_tool_data_matrix() -> None:
    from core.tool_data_format import parse_tool_data_matrix

    legacy = (
        "{toolData:[[1,1,90.0,3.175,3.175,3.175,0.5,10.0,20.0,50.0,3,6000],"
        "[null],[null],[null],[null]]}"
    )
    m = parse_tool_data_matrix(legacy)
    assert m is not None and len(m) >= 1
    assert m[0][0] == 1 and m[0][-1] == 6000
    _ok("parse_tool_data_matrix legacy")


def test_run_rfid_write_verify_match() -> None:
    from utils.rfid_write_verify_auto import run_rfid_write_verify

    sent: list[str] = []
    payload = (
        "{'toolData':[[1,1,90.0,3.175,3.175,3.175,0.5,10.0,20.0,50.0,3,6000],"
        "[null],[null],[null],[null]]}"
    )

    def send(cmd):
        sent.append(str(cmd))
        if str(cmd).strip().upper() == "$A":
            return payload
        return "ok"

    report = run_rfid_write_verify(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        tool_no=1,
        rounds=1,
        reads_per_round=2,
        write_settle_sec=0.0,
        read_gap_sec=0.0,
    )
    assert any("$200=1" in s for s in sent), sent
    assert any(s.startswith("$|N1|") for s in sent), sent
    assert sent.count("$A") == 2
    assert report.ok, report.rows
    _ok("run_rfid_write_verify match")


def test_wires() -> None:
    from auto_test.suite_registry import SUITE_BY_NAME

    spec = SUITE_BY_NAME["RFID读写测试"]
    assert spec.category == "刀库"
    assert "tool_no" in spec.start_kw and "reads_per_round" in spec.start_kw
    src = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "写入读回校验" in src
    assert "_start_rfid_write_verify" in src
    runner = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    assert "RFIDWriteReadTestController" in runner
    assert "RFID写入读回校验" not in runner or "_SUITE_ITEM_ALIASES" in runner
    _ok("UI + suite wiring")


def main() -> int:
    test_parse_tool_data_matrix()
    test_run_rfid_write_verify_match()
    test_wires()
    print("\nAll rfid_write_verify selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
