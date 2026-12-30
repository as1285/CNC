"""离线自测：5.3 换刀分支回归工具函数与预设注册。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_interlock_simulate() -> None:
    """断言换刀互锁模拟发出 T2/M7/M234 且有 PASS 行。"""
    from utils.branch53_regression_auto import run_toolchange_interlock

    sent: list[str] = []
    state = {"n": 0}

    def query():
        """测试替身：先 Moving 再 Ready。"""
        state["n"] += 1
        if state["n"] < 4:
            return "<Moving|MPos:0,0,0>"
        return "<Ready|MPos:0,0,0>"

    def send(cmd):
        """测试替身：记录发出的指令。"""
        if isinstance(cmd, (bytes, bytearray)):
            sent.append(" ".join(f"0x{b:02X}" for b in cmd))
        else:
            sent.append(str(cmd))

    report = run_toolchange_interlock(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        query_status=query,
        tool_no=2,
    )
    assert "T2 M06" in sent
    assert "M7" in sent and "M234" in sent
    assert any(r[1] == "PASS" for r in report.rows)
    _ok("toolchange interlock simulate")


def test_preset_registered() -> None:
    """断言 5.3 换刀分支回归预设已注册且项可解析。"""
    from utils.suite_registry import PRESETS, SUITE_BY_NAME, validate_registry

    validate_registry()
    assert "5.3换刀分支回归" in PRESETS
    for name in PRESETS["5.3换刀分支回归"]:
        assert name in SUITE_BY_NAME, name
    _ok("5.3 preset registered")


def main() -> int:
    """运行本文件离线自测。"""
    test_interlock_simulate()
    test_preset_registered()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
