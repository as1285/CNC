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

    assert parse_angle_list("90, 180;360") == [90.0, 180.0, 360.0]
    sent: list[str] = []

    def send(cmd):
        sent.append(str(cmd))

    report = run_fourth_axis_aging(
        angles_deg=[90],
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
    assert any("G91 G1 A90" in c for c in sent)
    assert any("G91 G1 A-90" in c for c in sent)
    assert any(c.startswith("G91 G1 X") for c in sent)
    _ok("parse + A± + XY sync")


def test_ui_wire() -> None:
    src = (ROOT / "ui" / "modules" / "production_test.py").read_text(encoding="utf-8")
    assert "第四轴老化测试" in src
    assert "_start_fourth_axis_aging" in src
    assert "run_fourth_axis_aging" in src
    util = (ROOT / "utils" / "fourth_axis_aging.py").read_text(encoding="utf-8")
    assert "def run_fourth_axis_aging" in util
    _ok("ui + util wire")


def main() -> int:
    test_parse_and_run()
    test_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
