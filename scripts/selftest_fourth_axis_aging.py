"""离线自测：第四轴快速往返 / 丢步检查。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    print(f"[PASS] {msg}")


def test_parse_and_run() -> None:
    from utils.fourth_axis_aging import (
        parse_a_from_status,
        parse_angle_list,
        run_fourth_axis_aging,
    )

    assert parse_angle_list("360") == [360.0]
    assert parse_angle_list("90, 180;360") == [90.0, 180.0, 360.0]
    assert parse_a_from_status("<Idle|MPos:0.000,0.000,0.000,12.500|FS:0,0>") == 12.5

    sent: list[str] = []
    a_pos = {"v": 0.0}

    def send(cmd):
        c = str(cmd)
        sent.append(c)
        if "G91 G1 A" in c and "X" not in c and "Y" not in c:
            # 解析 A± 更新假位置
            import re

            m = re.search(r"A(-?\d+(?:\.\d+)?)", c)
            if m:
                a_pos["v"] += float(m.group(1))

    def query_status():
        return f"<Idle|MPos:0.000,0.000,0.000,{a_pos['v']:.4f}|FS:0,0>"

    report = run_fourth_axis_aging(
        angles_deg=[5],
        feed_deg_min=20000,
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        rounds=2,
        dwell_sec=0.0,
        xy_sync=True,
        xy_step_mm=5,
        xy_feed=2000,
        check_lost_steps=True,
        lost_tol_deg=0.05,
        query_status=query_status,
        get_a=lambda: a_pos["v"],
    )
    assert report.ok and report.rounds_done == 2
    assert report.lost_steps == 0
    assert any("G91 G1 A5" in c for c in sent)
    assert any("G91 G1 A-5" in c for c in sent)
    assert any(c.startswith("G91 G1 X") for c in sent)
    _ok("parse + A±5 + XY sync + no lost")


def test_detect_lost_steps() -> None:
    from utils.fourth_axis_aging import run_fourth_axis_aging

    a_pos = {"v": 0.0}

    def send(cmd):
        c = str(cmd)
        if "G91 G1 A" in c and "X" not in c and "Y" not in c:
            import re

            m = re.search(r"A(-?\d+(?:\.\d+)?)", c)
            if m:
                delta = float(m.group(1))
                # 模拟回程少走 0.2°（丢步）
                if delta < 0:
                    a_pos["v"] += delta + 0.2
                else:
                    a_pos["v"] += delta

    def query_status():
        return f"<Idle|MPos:0,0,0,{a_pos['v']:.4f}|FS:0,0>"

    report = run_fourth_axis_aging(
        angles_deg=[5],
        feed_deg_min=20000,
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        rounds=5,
        dwell_sec=0.0,
        check_lost_steps=True,
        lost_tol_deg=0.05,
        fail_on_lost=True,
        query_status=query_status,
    )
    assert not report.ok
    assert report.lost_steps >= 1
    assert "丢步" in report.detail or report.lost_steps > 0
    _ok("lost-step detection stops")


def test_ui_wire() -> None:
    peri = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "create_fourth_axis_tab" in peri
    assert "_start_fourth_axis_aging" in peri
    assert "检查丢步" in peri
    assert "check_lost_steps" in peri
    assert '_fa_aging_step = QLineEdit("5")' in peri
    prod = (ROOT / "ui" / "modules" / "production_test.py").read_text(encoding="utf-8")
    assert "检查丢步" in prod
    assert "check_lost_steps" in prod
    util = (ROOT / "utils" / "fourth_axis_aging.py").read_text(encoding="utf-8")
    assert "def run_fourth_axis_aging" in util
    assert "check_lost_steps" in util
    assert "DEFAULT_LOST_TOL_DEG" in util
    _ok("peripheral + production + util wire")


def main() -> int:
    test_parse_and_run()
    test_detect_lost_steps()
    test_ui_wire()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
