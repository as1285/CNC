"""离线自测：小屏 gRPC 断连、心跳与自动重连。"""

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
