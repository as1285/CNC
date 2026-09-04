"""离线自测：$PL 丢包率解析与稳定性检测。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SAMPLE = """[[4,498053,0,0.000000]
[4,0,0,0.000000]
[4,498042,0,0.000000]
[5063728,3986,3986,1.000000]
[5051681,3985,3984,1.000000]
[4,910437,0,0.000000]
[4,6703,0,0.000000]"""


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_parse_sample() -> None:
    """断言 $PL 样例解析条数、计数与概率。"""
    from core.packet_loss_pl import parse_pl_response

    stats = parse_pl_response(_SAMPLE)
    assert len(stats) == 7
    assert stats[0].send_count == 498053
    assert stats[0].loss_count == 0
    assert stats[3].loss_probability == 1.0
    assert stats[3].computed_probability == 1.0
    assert stats[0].probability_ok()
    _ok("parse $PL sample")


def test_parse_fe_fe_payload() -> None:
    """断言从 FE FE 分帧重组后仍能解析 $PL。"""
    from core.packet_loss_pl import parse_pl_response
    from utils.crc_utils import calculate_crc

    payload = _SAMPLE.encode("utf-8")
    # 拆成两帧：前 3 行 + 后 4 行
    lines = _SAMPLE.strip().splitlines()
    p1 = ("\n".join(lines[:3]) + "\n").encode("utf-8")
    p2 = ("\n".join(lines[3:]) + "\n").encode("utf-8")

    def _frame(pl: bytes) -> bytes:
        """测试替身：给载荷加上 FE FE 帧头与 CRC。"""
        body = bytes([0xFE, 0xFE, 0x01, 0x01, len(pl)]) + pl
        crc = calculate_crc(body)
        return body + crc.to_bytes(2, "big") + b"\xFA"

    raw = _frame(p1) + _frame(p2)
    stats = parse_pl_response(raw)
    assert len(stats) == 7, stats
    assert stats[3].loss_count == 3986
    _ok("parse $PL from FE FE frames")


def test_stability_pass() -> None:
    """断言稳定性检测对样例给出 PASS 与 FAIL 行。"""
    from utils.packet_loss_stability_auto import run_packet_loss_stability

    calls = 0

    def send(cmd):
        """测试替身：$PL 返回样例，其余返回 ok。"""
        nonlocal calls
        if str(cmd) == "$PL":
            calls += 1
            return _SAMPLE.encode()
        return b"ok"

    report = run_packet_loss_stability(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        sample_count=3,
        interval_sec=0.01,
    )
    assert calls == 3
    assert any(r[1] == "PASS" for r in report.rows), report.rows
    assert any(r[1] == "FAIL" for r in report.rows), report.rows
    _ok("stability mixed pass/fail")


def test_stability_continues_after_empty_sample() -> None:
    """断言空采样失败后仍凑满采样次数。"""
    from utils.packet_loss_stability_auto import run_packet_loss_stability

    calls = {"n": 0}

    def send(cmd):
        """测试替身：中间几次 $PL 返回空。"""
        if str(cmd) != "$PL":
            return b"ok"
        calls["n"] += 1
        # 第 2 次采样整段重试都返回空（约 5 次），其余返回完整样例
        if 2 <= calls["n"] <= 6:
            return b""
        return _SAMPLE.encode()

    report = run_packet_loss_stability(
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        sample_count=3,
        interval_sec=0.01,
    )
    assert calls["n"] >= 7, calls["n"]
    assert any(n == "采样完成度" and m == "PASS" for n, m, _ in report.rows), report.rows
    assert any(n.startswith("采样2") and m == "FAIL" for n, m, _ in report.rows), report.rows
    _ok("empty sample continues to finish count")


def test_suite_registered() -> None:
    """断言子模块通信丢包率已注册。"""
    from suite_registry import SUITE_BY_NAME, validate_presets

    validate_presets()
    assert "子模块通信丢包率" in SUITE_BY_NAME
    _ok("suite item registered")


def test_packet_loss_monitor_summary(tmp_path: Path | None = None) -> None:
    """断言监控启停写总结文件。"""
    from utils.packet_loss_monitor import PacketLossMonitor

    root = tmp_path if tmp_path is not None else ROOT / "log"
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    logs: list[str] = []

    def send(cmd):
        """测试替身：$PL 返回样例。"""
        assert str(cmd) == "$PL"
        return _SAMPLE.encode()

    mon = PacketLossMonitor(
        send=send,
        log=lambda m, *a, **k: logs.append(str(m)),
        log_dir=root,
        interval_sec=5.0,
    )
    mon.start()
    time.sleep(0.3)
    path = mon.stop()
    assert path and Path(path).is_file(), path
    text = Path(path).read_text(encoding="utf-8")
    assert "总结" in text
    assert "采样" in text
    assert any("丢包率监控已开启" in x for x in logs)
    assert any("丢包率监控已关闭" in x for x in logs)
    _ok("packet loss monitor summary file")


def test_main_window_has_pl_button() -> None:
    """断言主窗口已接丢包率开关。"""
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_toggle_packet_loss_monitor" in src
    assert "丢包率:关" in src
    _ok("main_window packet-loss toggle wired")


def test_module_labels() -> None:
    """断言 $PL 模块序号中文标签。"""
    from core.packet_loss_pl import PL_MODULE_LABELS

    assert PL_MODULE_LABELS[0] == "刀库"
    assert PL_MODULE_LABELS[2] == "主轴末端板"
    assert PL_MODULE_LABELS[3] == "第四轴"
    assert PL_MODULE_LABELS[5] == "副控制器"
    assert PL_MODULE_LABELS[6] == "变频器"
    _ok("PL module index labels")


def main() -> int:
    """运行本文件离线自测。"""
    import time as _time

    global time
    time = _time
    test_parse_sample()
    test_parse_fe_fe_payload()
    test_stability_pass()
    test_stability_continues_after_empty_sample()
    test_suite_registered()
    test_module_labels()
    test_packet_loss_monitor_summary()
    test_main_window_has_pl_button()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
