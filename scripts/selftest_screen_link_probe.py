"""离线自测：小屏断连四层诊断的结论。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.screen_link_probe import LinkSample, describe_verdict


def _ok(msg: str) -> None:
    print(f"[PASS] {msg}")


def _sample(**kwargs) -> LinkSample:
    base = dict(
        timestamp="12:00:00",
        ping_ok=True,
        ping_ms=8.0,
        tcp_ok=True,
        tcp_ms=3.0,
        grpc_state="READY",
        app_age_sec=0.2,
        rpc_error="",
    )
    base.update(kwargs)
    return LinkSample(**base)


def test_verdicts() -> None:
    """断言四层采样对应产测包里的结论。"""
    code, text = describe_verdict(_sample(rpc_error="CANCELLED"))
    assert code == "CANCELLED" and "不是网络层先断" in text
    code, text = describe_verdict(_sample(ping_ok=False, tcp_ok=False))
    assert code == "L3_DOWN" and "Ping 不通" in text
    code, text = describe_verdict(_sample(tcp_ok=False))
    assert code == "TCP_DOWN" and "65002" in text
    code, text = describe_verdict(_sample(grpc_state="TRANSIENT_FAILURE"))
    assert code == "GRPC_CHANNEL_DEAD" and "READY" in text
    code, text = describe_verdict(_sample(app_age_sec=9.0))
    assert code == "APP_SILENT" and "停发" in text
    code, text = describe_verdict(_sample())
    assert code == "RESET" and "重置" in text
    _ok("link probe verdicts")


def test_wired() -> None:
    """断言断连回调会取诊断报告，重连上限为 3 次。"""
    text = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "take_link_probe_report" in text
    assert "第 {n}/3 次" in text
    serial = (ROOT / "core" / "serial_communication.py").read_text(encoding="utf-8")
    assert "_start_link_probe" in serial
    _ok("link probe wired")


def main() -> int:
    test_verdicts()
    test_wired()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
