"""离线自测：小屏 WiFi 连断稳定性核心逻辑与专项页接线。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_parse_and_comm_ok() -> None:
    """断言探测指令拆分与回包判定。"""
    from utils.wifi_connection_stability_auto import (
        comm_response_ok,
        parse_probe_commands,
        preview_comm_response,
    )

    assert parse_probe_commands("?, $I") == ["?", "$I"]
    assert parse_probe_commands("?，$I; $V") == ["?", "$I", "$V"]
    assert parse_probe_commands("") == ["?"]
    assert parse_probe_commands(["  ", "$X"]) == ["$X"]
    ok, preview = comm_response_ok((True, {"payload_text": "<Idle|MPos:0,0,0>"}))
    assert ok and "Idle" in preview
    ok, preview = comm_response_ok((False, "小屏 gRPC 未连接"))
    assert not ok and "未连接" in preview
    ok, preview = comm_response_ok((True, {"payload_text": "error:8"}))
    assert ok and "error:8" in preview
    ok, _ = comm_response_ok((True, {"payload_text": "", "raw": b""}))
    assert not ok
    assert "Idle" in preview_comm_response({"payload_text": "<Idle>\n"})
    _ok("parse probe commands + comm_response_ok")


def test_run_all_pass() -> None:
    """断言 3 轮全成功：先连着 → 每轮断开再连再通信。"""
    from utils.wifi_connection_stability_auto import run_wifi_connection_stability

    state = {"connected": True}
    ops: list[str] = []

    def connect():
        ops.append("C")
        state["connected"] = True
        return True, "ok"

    def disconnect():
        ops.append("D")
        state["connected"] = False
        return True, "closed"

    def send(cmd):
        ops.append(f"S:{cmd}")
        return True, {"payload_text": f"ack {cmd}"}

    report, stats = run_wifi_connection_stability(
        connect=connect,
        disconnect=disconnect,
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        is_connected=lambda: state["connected"],
        cycles=3,
        disconnect_hold_sec=0,
        settle_sec=0,
        interval_sec=0,
        probe_commands="?, $I",
        keep_connected=True,
    )
    assert report.ok, report.summary()
    assert stats.connect_ok == 3 and stats.comm_ok == 3
    assert stats.disconnect_ok == 3
    assert ops == ["D", "C", "S:?", "S:$I"] * 3
    assert state["connected"] is True
    _ok("3 cycles pass and keep connected")


def test_connect_fail_and_fail_fast() -> None:
    """断言连接失败记 FAIL，失败即停不再继续。"""
    from utils.wifi_connection_stability_auto import run_wifi_connection_stability

    n_connect = {"n": 0}

    def connect():
        n_connect["n"] += 1
        return False, "timeout"

    report, stats = run_wifi_connection_stability(
        connect=connect,
        disconnect=lambda: (True, "x"),
        send=lambda _c: (True, {"payload_text": "ok"}),
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        is_connected=lambda: False,
        cycles=5,
        disconnect_hold_sec=0,
        settle_sec=0,
        interval_sec=0,
        fail_fast=True,
        keep_connected=False,
    )
    assert not report.ok
    assert n_connect["n"] == 1
    assert stats.connect_fail == 1 and stats.cycles_done == 1
    _ok("connect fail + fail_fast")


def test_comm_fail_then_continue() -> None:
    """断言单轮通信失败不中止，后续轮仍会跑。"""
    from utils.wifi_connection_stability_auto import run_wifi_connection_stability

    sends = {"n": 0}

    def send(_cmd):
        sends["n"] += 1
        if sends["n"] == 1:
            return False, "empty"
        return True, {"payload_text": "ok"}

    report, stats = run_wifi_connection_stability(
        connect=lambda: (True, "ok"),
        disconnect=lambda: (True, "x"),
        send=send,
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        is_connected=lambda: False,
        cycles=2,
        disconnect_hold_sec=0,
        settle_sec=0,
        interval_sec=0,
        probe_commands="?",
        fail_fast=False,
        keep_connected=False,
    )
    assert not report.ok
    assert stats.cycles_done == 2
    assert stats.comm_fail == 1 and stats.comm_ok == 1
    assert stats.connect_ok == 2
    _ok("comm fail continues next cycle")


def test_stop_before_any_cycle() -> None:
    """断言一开始就停止记 SKIP，不记采样 FAIL。"""
    from utils.wifi_connection_stability_auto import run_wifi_connection_stability

    report, stats = run_wifi_connection_stability(
        connect=lambda: (True, "ok"),
        disconnect=lambda: (True, "x"),
        send=lambda _c: (True, {"payload_text": "ok"}),
        log=lambda _m: None,
        stop_wait=lambda _s: True,
        is_connected=lambda: False,
        cycles=4,
        disconnect_hold_sec=0,
        settle_sec=0,
        interval_sec=0,
    )
    assert stats.cycles_done == 0
    assert any(n == "流程" and m == "SKIP" for n, m, _ in report.rows)
    assert not any(m == "FAIL" for _, m, _ in report.rows)
    _ok("stop before first cycle is SKIP")


def test_keep_connected_false_disconnects() -> None:
    """断言结束后保持连接关闭时会再断一次。"""
    from utils.wifi_connection_stability_auto import run_wifi_connection_stability

    state = {"connected": False}
    discs = {"n": 0}

    def connect():
        state["connected"] = True
        return True, "ok"

    def disconnect():
        discs["n"] += 1
        state["connected"] = False
        return True, "closed"

    run_wifi_connection_stability(
        connect=connect,
        disconnect=disconnect,
        send=lambda _c: (True, {"payload_text": "ok"}),
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        is_connected=lambda: state["connected"],
        cycles=1,
        disconnect_hold_sec=0,
        settle_sec=0,
        interval_sec=0,
        probe_commands="?",
        keep_connected=False,
    )
    assert discs["n"] == 1
    assert state["connected"] is False
    _ok("keep_connected=False disconnects at end")


def test_on_cycle_done_and_exception_safe() -> None:
    """断言每轮回调触发；回调抛错不影响后续。"""
    from utils.wifi_connection_stability_auto import run_wifi_connection_stability

    seen = []

    def boom(stats):
        seen.append(stats.cycles_done)
        raise RuntimeError("ui")

    report, stats = run_wifi_connection_stability(
        connect=lambda: (True, "ok"),
        disconnect=lambda: (True, "x"),
        send=lambda _c: (True, {"payload_text": "ok"}),
        log=lambda _m: None,
        stop_wait=lambda _s: False,
        is_connected=lambda: False,
        cycles=2,
        disconnect_hold_sec=0,
        settle_sec=0,
        interval_sec=0,
        probe_commands="?",
        on_cycle_done=boom,
    )
    assert report.ok
    assert seen == [1, 2]
    assert stats.cycles_done == 2
    _ok("on_cycle_done exception-safe")


def test_ui_module_and_main_window_wiring() -> None:
    """断言专项页可构建，主窗口已挂 hold / 惰性页。"""
    from PySide6.QtWidgets import QApplication, QTabWidget

    from ui.modules.wifi_stability_test import WifiStabilityTestModule

    app = QApplication.instance() or QApplication([])

    class _FakeParent:
        """最小父窗口：只提供 run_on_ui。"""

        def run_on_ui(self, func, *args, **kwargs):
            if kwargs:
                return func(*args, **kwargs)
            return func(*args) if args else func()

        def log(self, message, level="INFO"):
            return None

    nb = QTabWidget()
    mod = WifiStabilityTestModule(_FakeParent(), nb, lambda *_a, **_k: None)
    mod.create_tab(nb)
    assert nb.count() == 1
    assert nb.tabText(0) == "WiFi连断稳定性"
    assert mod.result_text is not None
    assert mod._cycles_spin is not None and mod._cycles_spin.value() >= 1
    assert not mod.running
    _ok("wifi stability tab builds")

    mw = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    for needle in (
        "_ensure_wifi_stability_module",
        "begin_wifi_stability_session",
        "end_wifi_stability_session",
        "_wifi_stability_hold",
        "WiFi连断稳定性",
        "_sync_periodic_badge_for_link",
        "_on_grpc_link_lost",
        "set_link_lost_callback",
        "_maybe_schedule_wifi_auto_reconnect",
        "_cancel_wifi_auto_reconnect",
        "grpc_link_lost_is_transient",
    ):
        assert needle in mw, needle
    spec = (ROOT / "CNC4TestTool.spec").read_text(encoding="utf-8")
    assert "ui.modules.wifi_stability_test" in spec
    _ok("main window + spec wiring")
    app.processEvents()


def test_grpc_timeout_reason_is_transient() -> None:
    """断言 WinSock 10060 收成中文，并判定为可自动重连。"""
    from core.grpc_screen_bridge import (
        format_grpc_link_lost_reason,
        grpc_link_lost_is_transient,
    )

    raw = (
        "Stream removed (WSAGetOverlappedResult: Connection timed out "
        "(A connection attempt failed because the connected party did not "
        "properly respond after a period of time, or established connection "
        "failed because connected host has failed to respond.\n -- 10060))"
    )
    pretty = format_grpc_link_lost_reason(raw)
    assert "超时" in pretty
    assert "10060" in pretty
    assert "WSAGetOverlappedResult" not in pretty
    assert grpc_link_lost_is_transient(raw)
    assert grpc_link_lost_is_transient(pretty)
    assert not grpc_link_lost_is_transient("小屏 gRPC 密码错误: denied")
    assert not grpc_link_lost_is_transient("小屏 gRPC 密码已更改，已断开连接")
    assert not grpc_link_lost_is_transient("UNAUTHENTICATED")
    seen: list[str] = []
    from core.grpc_screen_bridge import GrpcScreenBridge

    bridge = GrpcScreenBridge()
    bridge.set_link_lost_callback(seen.append)
    bridge._notify_link_lost(raw)
    assert seen == [pretty]
    _ok("gRPC 10060 reason classified as transient")


def test_grpc_link_lost_notifies_once() -> None:
    """断言流意外断开通知一次；主动 close 不通知。"""
    from core.grpc_screen_bridge import GrpcScreenBridge

    seen: list[str] = []
    bridge = GrpcScreenBridge()
    bridge.set_link_lost_callback(lambda r: seen.append(r))
    bridge._notify_link_lost("stream gone")
    bridge._notify_link_lost("again")
    assert seen == ["stream gone"]
    bridge._link_lost_notified = False
    bridge._closing = True
    bridge._notify_link_lost("after close")
    assert seen == ["stream gone"]
    _ok("gRPC link-lost debounce + close ignored")


def test_heartbeat_stale_probes_password_then_disconnects() -> None:
    """心跳丢失后先探密码：改密不重连；未改密按心跳超时断开。"""
    from core.grpc_screen_bridge import (
        GrpcScreenBridge,
        grpc_link_lost_is_transient,
    )

    seen: list[str] = []
    changed = GrpcScreenBridge()
    changed._open = True
    changed.set_link_lost_callback(seen.append)
    changed._query_password_changed = lambda: (True, "denied")
    changed._on_heartbeat_stale()
    assert changed._open is False
    assert seen and "密码已更改" in seen[0]
    assert not grpc_link_lost_is_transient(seen[0])
    changed._on_heartbeat_stale()
    assert len(seen) == 1

    seen2: list[str] = []
    alive = GrpcScreenBridge()
    alive._open = True
    alive.set_link_lost_callback(seen2.append)
    alive._query_password_changed = lambda: (
        False,
        "小屏 gRPC 心跳超时（链路空闲被断开）",
    )
    alive._on_heartbeat_stale()
    assert alive._open is False
    assert seen2 and "心跳超时" in seen2[0]
    assert grpc_link_lost_is_transient(seen2[0])
    _ok("heartbeat stale probes password then disconnects")


def test_heartbeat_unimplemented_keeps_connection() -> None:
    """小屏未实现 Heartbeat 时不得把 UNIMPLEMENTED 当成断连。"""
    from core.grpc_screen_bridge import GrpcScreenBridge

    seen: list[str] = []
    skip = GrpcScreenBridge()
    skip._open = True
    skip._heartbeat_unsupported = True
    skip.set_link_lost_callback(seen.append)
    skip._on_heartbeat_stale()
    assert skip._open is True
    assert seen == []

    probe = GrpcScreenBridge()
    probe._open = True
    probe.set_link_lost_callback(seen.append)

    def _unimplemented():
        probe._heartbeat_unsupported = True
        return False, ""

    probe._query_password_changed = _unimplemented
    probe._on_heartbeat_stale()
    assert probe._open is True
    assert seen == []
    assert GrpcScreenBridge._password_error_message("UNIMPLEMENTED") is None
    import grpc

    from core.grpc_screen_bridge import format_grpc_connect_failure, format_grpc_status_zh

    assert "未实现" in format_grpc_status_zh("UNIMPLEMENTED")
    connect_fail = format_grpc_connect_failure("UNIMPLEMENTED")
    assert "UNIMPLEMENTED" not in connect_fail
    assert connect_fail.startswith("小屏 gRPC 连接失败")
    assert "密码错误" in connect_fail
    assert "密码错误" in format_grpc_connect_failure(
        "", grpc.StatusCode.UNIMPLEMENTED
    )
    _ok("Heartbeat UNIMPLEMENTED keeps connection")


def test_rx_silence_waits_one_minute() -> None:
    """间歇回包 30 秒内不断开；满 1 分钟无数据才断开。"""
    import time

    from core.grpc_screen_bridge import GrpcScreenBridge, grpc_link_lost_is_transient

    bridge = GrpcScreenBridge()
    bridge._open = True
    bridge._ingest_bytes(b'[CNC_LAB_INFO]{"dev_name":"Nestworks C5001"}')
    assert time.monotonic() - bridge._last_rx_mono < 1.0
    seen: list[str] = []
    bridge.set_link_lost_callback(seen.append)
    bridge._last_rx_mono = time.monotonic() - 30.0
    bridge._on_data_silence()
    assert bridge._open is True
    assert seen == []
    bridge._last_rx_mono = time.monotonic() - 61.0
    bridge._on_data_silence()
    assert bridge._open is False
    assert seen and "对端无响应" in seen[0]
    assert grpc_link_lost_is_transient(seen[0])
    _ok("RX silence waits one minute")


def test_grpc_disconnect_oserror_is_io_failure() -> None:
    """断言小屏 gRPC 断开文案会走主动断开/同步顶部状态。"""
    from ui.main_window import _exception_indicates_serial_io_failure

    assert _exception_indicates_serial_io_failure(OSError("小屏 gRPC 未连接"))
    assert _exception_indicates_serial_io_failure(OSError("小屏 gRPC 已断开"))
    assert not _exception_indicates_serial_io_failure(OSError("timeout"))
    _ok("gRPC OSError treated as link failure")


def test_status_poll_does_not_interrupt() -> None:
    """``?`` / 0x3F 不得打断正在等的应答；急停仍可打断。"""
    from ui.main_window import (
        _is_status_poll_payload,
        _should_interrupt_pending_response,
    )

    for payload in ("?", "0x3F", "0x3f", "3F", b"?", bytes([0x3F])):
        assert _is_status_poll_payload(payload), payload
        assert not _should_interrupt_pending_response(payload), payload
    assert _should_interrupt_pending_response("!")
    assert _should_interrupt_pending_response(bytes([0x18]))
    assert _should_interrupt_pending_response(chr(0x85))
    _ok("status poll does not interrupt pending response")


def test_camera_frame_payload_parse() -> None:
    """图像包：相机名和 JPEG 分字段，或 [TOPVIEW]+base64 拼在一起，都要能解。"""
    import base64

    from core import grpcdata_pb2
    from core.grpc_screen_bridge import GrpcScreenBridge

    jpeg = b"\xff\xd8\xff\xd9"
    b64 = base64.b64encode(jpeg)
    assert GrpcScreenBridge._parse_camera_payload("TOPVIEW", jpeg) == ("TOPVIEW", jpeg)
    assert GrpcScreenBridge._parse_camera_payload("TOPVIEW", b64) == ("TOPVIEW", jpeg)
    assert GrpcScreenBridge._parse_camera_payload("", b"[TOPVIEW]" + b64) == ("TOPVIEW", jpeg)
    assert GrpcScreenBridge._parse_camera_payload("[OVERALL]" + b64.decode(), b"") == (
        "OVERALL",
        jpeg,
    )
    assert GrpcScreenBridge._parse_camera_payload("", b"[START_TOPVIEW]") == ("", b"")

    notes: list[str] = []
    frames: list[tuple[str, bytes]] = []
    bridge = GrpcScreenBridge()
    bridge.host = "screen"
    bridge._image_subscribe_kind = "TOPVIEW"
    bridge.set_camera_stream_note_callback(notes.append)
    bridge.set_camera_frame_callback(lambda kind, data: frames.append((kind, data)))
    bridge._dispatch_camera_payload("", b"[START_TOPVIEW]")
    assert notes == []
    bridge._dispatch_camera_payload("NOPE", b"x" * 80)
    assert notes and "解不出" in notes[0]
    bridge._dispatch_camera_payload("", jpeg)
    assert frames == [("TOPVIEW", jpeg)]
    req = bridge._image_open_request()
    assert req.cameraType == "TOPVIEW"
    assert req.type == grpcdata_pb2.Image
    _ok("camera frame payload parse")


def test_disconnect_stale_wifi_port() -> None:
    """断言 gRPC 流已死后 disconnect 仍返回成功并清掉残留 port。"""

    class _Dead:
        is_open = False

        def close(self) -> None:
            return None

    from core.serial_communication import SerialCommunication

    comm = SerialCommunication()
    comm.serial_port = _Dead()
    comm.connection_mode = "wifi"
    ok, msg = comm.disconnect()
    assert ok, msg
    assert comm.serial_port is None
    assert comm.connection_mode == "serial"
    _ok("stale wifi port disconnect cleans UI-facing state")


def main() -> int:
    """运行本文件离线自测。"""
    test_parse_and_comm_ok()
    test_run_all_pass()
    test_connect_fail_and_fail_fast()
    test_comm_fail_then_continue()
    test_stop_before_any_cycle()
    test_keep_connected_false_disconnects()
    test_on_cycle_done_and_exception_safe()
    test_ui_module_and_main_window_wiring()
    test_grpc_timeout_reason_is_transient()
    test_grpc_link_lost_notifies_once()
    test_heartbeat_stale_probes_password_then_disconnects()
    test_heartbeat_unimplemented_keeps_connection()
    test_rx_silence_waits_one_minute()
    test_grpc_disconnect_oserror_is_io_failure()
    test_status_poll_does_not_interrupt()
    test_camera_frame_payload_parse()
    test_disconnect_stale_wifi_port()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
