"""离线自测：第四轴老化场景构建。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    print(f"[PASS] {msg}")


def test_parse_and_run() -> None:
    from utils.fourth_axis_aging import parse_angle_list, run_fourth_axis_aging

    assert parse_angle_list("360") == [360.0]
    assert parse_angle_list("90, 180;360") == [90.0, 180.0, 360.0]
    sent: list[str] = []

    def send(cmd):
        sent.append(str(cmd))

    report = run_fourth_axis_aging(
        angles_deg=[360],
        feed_deg_min=3600,
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        rounds=2,
        dwell_sec=0.01,
        xy_sync=True,
        xy_step_mm=5,
        xy_feed=2000,
    )
    assert report.ok and report.rounds_done == 2
    assert any("G91 G1 A360" in c for c in sent)
    assert any("G91 G1 A-360" in c for c in sent)
    assert any(c.startswith("G91 G1 X") for c in sent)
    _ok("parse + A±360 + XY sync")


def test_ui_wire() -> None:
    peri = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "create_fourth_axis_tab" in peri
    assert "_start_fourth_axis_aging" in peri
    assert 'QLineEdit("360")' in peri or 'setText("360")' in peri or '_fa_aging_step = QLineEdit("360")' in peri
    prod = (ROOT / "ui" / "modules" / "production_test.py").read_text(encoding="utf-8")
    assert "第四轴老化测试" in prod
    util = (ROOT / "utils" / "fourth_axis_aging.py").read_text(encoding="utf-8")
    assert "def run_fourth_axis_aging" in util
    assert "DEFAULT_ANGLES_DEG = (360.0,)" in util
    _ok("peripheral + production + util wire")


def main() -> int:
    test_parse_and_run()
    test_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
