# -*- coding: utf-8 -*-
"""离线自测：回零原理回归 runner。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {name}")


def test_run_homing_principle_smoke() -> None:
    """断言回零原理模拟发出 $H 且有 PASS 行。"""
    from utils.homing_principle_auto import run_homing_principle_auto

    sent: list[str] = []
    phase = {"n": 0}

    def send(cmd):
        """测试替身：记录发出的指令。"""
        sent.append(str(cmd) if not isinstance(cmd, (bytes, bytearray)) else cmd.hex())
        return "ok"

    def query_status():
        """测试替身：依次返回 Idle/Home/已回零状态。"""
        phase["n"] += 1
        n = phase["n"]
        if n < 3:
            return "<Idle|MPos:1.0,2.0,3.0|H:0>"
        if n < 8:
            return "<Home|MPos:0.1,0.1,0.1|H:0>"
        return "<Idle|MPos:0.0,0.0,0.0|H:1>"

    report = run_homing_principle_auto(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=query_status,
        do_h=True,
        do_axes=False,
        do_a=False,
    )
    assert any("$H" in s for s in sent), sent
    assert any(m == "PASS" for _, m, _ in report.rows), report.rows
    _ok("run_homing_principle_auto smoke ($H+|H)")


def test_suite_wires_homing_suite() -> None:
    """断言套件不再注册回零回归项。"""
    from suite_registry import HOME_ITEM_NAME, SUITE_BY_NAME

    assert HOME_ITEM_NAME not in SUITE_BY_NAME
    src = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    assert "run_homing_suite" not in src
    _ok("suite no longer wires 回零回归")


def test_run_homing_suite_smoke() -> None:
    """断言 run_homing_suite 标题与 PASS 行。"""
    from utils.homing_principle_auto import run_homing_suite

    phase = {"n": 0}

    def query_status():
        """测试替身：返回已回零 Idle 状态。"""
        phase["n"] += 1
        n = phase["n"]
        if n < 5:
            return "<Idle|MPos:0.0,0.0,0.0|H:1>"
        return "<Idle|MPos:0.0,0.0,0.0|H:1>"

    report = run_homing_suite(
        send=lambda _c: "ok",
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=query_status,
        do_h=True,
        do_axes=False,
        do_a=False,
        do_pulloff=False,
    )
    assert report.title == "回零回归"
    assert any(m == "PASS" for _, m, _ in report.rows), report.rows
    _ok("run_homing_suite smoke")


def main() -> int:
    """运行本文件离线自测。"""
    test_run_homing_principle_smoke()
    test_run_homing_suite_smoke()
    test_suite_wires_homing_suite()
    print("\nAll homing_principle_auto selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
