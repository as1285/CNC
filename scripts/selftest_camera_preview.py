"""离线自测：摄像头帧解析（sendImage cameraType）。"""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_parse_camera_frame() -> None:
    from core.grpc_screen_bridge import GrpcScreenBridge

    jpeg = b"\xff\xd8\xff\xd9fakejpeg"
    b64 = base64.b64encode(jpeg).decode("ascii")
    resp = SimpleNamespace(cameraType=f"[TOPVIEW]{b64}", content=b"")
    kind, data = GrpcScreenBridge._parse_camera_frame(resp)
    assert kind == "TOPVIEW", kind
    assert data == jpeg

    resp2 = SimpleNamespace(cameraType=f"[OVERALL]{b64}", content=b"")
    kind2, data2 = GrpcScreenBridge._parse_camera_frame(resp2)
    assert kind2 == "OVERALL" and data2 == jpeg
    print("[PASS] parse TOPVIEW/OVERALL frames")


def test_proto_has_camera_type() -> None:
    from core import grpcdata_pb2 as p

    assert "cameraType" in p.SendImageResponse.DESCRIPTOR.fields_by_name
    assert "cameraType" in p.SendImageRequest.DESCRIPTOR.fields_by_name
    print("[PASS] protobuf cameraType field present")


def test_ui_wiring() -> None:
    from ui.modules.production_test_complete_machine import CompleteMachinePanel

    src = Path(CompleteMachinePanel.__module__.replace(".", "/") + ".py")
    # resolve real path
    import ui.modules.production_test_complete_machine as m

    text = Path(m.__file__).read_text(encoding="utf-8")
    assert "_open_camera" in text and "sendImage" not in text or "TOPVIEW" in text
    assert "_on_camera_frame" in text
    assert "等待图像流" in text or "预览区" in text
    print("[PASS] CompleteMachinePanel camera preview wiring")


def test_serial_comm_api() -> None:
    from core.serial_communication import SerialCommunication

    sc = SerialCommunication()
    ok, msg = sc.open_camera("TOPVIEW")
    assert ok is False
    assert "小屏" in msg or "gRPC" in msg
    print("[PASS] SerialCommunication.open_camera rejects serial mode")


def main() -> int:
    failed = 0
    for fn in (
        test_proto_has_camera_type,
        test_parse_camera_frame,
        test_ui_wiring,
        test_serial_comm_api,
    ):
        try:
            fn()
        except Exception as exc:
            failed += 1
            print(f"[FAIL] {fn.__name__}: {exc}")
    if failed:
        print(f"\nSELFTEST FAILED: {failed}")
        return 1
    print("\nSELFTEST ALL PASSED")
    return 0


if __name__ == "__main__":
    import sys as _sys

    code = main()
    _sys.stdout.flush()
    os._exit(code)
