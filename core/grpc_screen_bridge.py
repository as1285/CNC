"""小屏 gRPC 透传：与 Nest Studio 一致，经 sendMessage 双向流收发主控协议帧。

另支持 sendImage 双向流接收摄像头 JPEG（TOPVIEW / OVERALL），
以及 ContentType.Gcode 整包发送加工程序文件。
"""
from __future__ import annotations

import base64
import queue
import re
import threading
import time
from collections.abc import Callable
from typing import Any

import grpc

from config.config import FRAME_HEADER, FRAME_TAIL
from core import grpcdata_pb2, grpcdata_pb2_grpc

_HEX_CHARS = re.compile(r"[0-9A-Fa-f]")
_CHANNEL_OPTIONS = (
    ("grpc.max_receive_message_length", 104857600),
    ("grpc.max_send_message_length", 104857600),
    ("grpc.keepalive_time_ms", 10000),
    ("grpc.keepalive_timeout_ms", 5000),
    ("grpc.keepalive_permit_without_calls", 1),
    ("grpc.http2.max_pings_without_data", 0),
)
_HEARTBEAT_INTERVAL_SEC = 5.0
_CONNECT_PROBE_COMMAND = b"?"
_IMAGE_FPS_LIMIT = 12.0


class GrpcScreenBridge:
    """经小屏 gRPC 桥接主控，提供 ``write`` / ``read`` / ``in_waiting`` / ``is_open``。"""

    def __init__(self) -> None:
        self._channel: grpc.Channel | None = None
        self._stub: grpcdata_pb2_grpc.GrpcDataStub | None = None
        self._metadata: tuple[tuple[str, str], ...] = ()
        self._request_queue: queue.Queue[Any] = queue.Queue()
        self._rx = bytearray()
        self._rx_lock = threading.Lock()
        self._open = False
        self._stream_ready = threading.Event()
        self._stream_thread: threading.Thread | None = None
        self._heartbeat_thread: threading.Thread | None = None
        self._heartbeat_stop = threading.Event()
        self._last_error = ""
        self.host = ""
        self.port = 0
        self._image_stream = None
        self._image_thread: threading.Thread | None = None
        self._image_running = False
        self._image_lock = threading.Lock()
        self._on_camera_frame: Callable[[str, bytes], None] | None = None
        self._on_gcode_message: Callable[[bytes], None] | None = None

    def set_camera_frame_callback(
        self, callback: Callable[[str, bytes], None] | None
    ) -> None:
        """设置回调 ``(camera_kind, jpeg_bytes)``，camera_kind 为 TOPVIEW / OVERALL。"""
        self._on_camera_frame = callback

    def set_gcode_message_callback(
        self, callback: Callable[[bytes], None] | None
    ) -> None:
        """设置小屏 ``ContentType.Gcode`` 回包回调（联调可见）。"""
        self._on_gcode_message = callback

    def connect(
        self,
        host: str,
        password: str,
        *,
        port: int = 65002,
        timeout: float = 5.0,
    ) -> tuple[bool, str]:
        """连接小屏 gRPC 并建立 sendMessage 流。"""
        host = (host or "").strip()
        if not host:
            return False, "请填写小屏 IP 地址"
        pwd = (password or "").strip()
        self.close()
        self.host = host
        self.port = int(port)
        self._metadata = (
            ("user-name", host),
            ("user-password", pwd),
            ("user-from", "PC"),
            ("is-reconnect", "0"),
        )
        try:
            self._channel = grpc.insecure_channel(
                f"{host}:{self.port}",
                options=_CHANNEL_OPTIONS,
            )
            grpc.channel_ready_future(self._channel).result(timeout=timeout)
            self._stub = grpcdata_pb2_grpc.GrpcDataStub(self._channel)
            try:
                reg = self._stub.Register(
                    grpcdata_pb2.User(name=host, password=pwd, **{"from": "PC"}),
                    metadata=self._metadata,
                    timeout=timeout,
                )
                if not reg.success:
                    self.close()
                    return False, f"小屏 gRPC 认证失败: {reg.message or '未知原因'}"
            except grpc.RpcError as e:
                code = e.code()
                if code in (
                    grpc.StatusCode.UNAUTHENTICATED,
                    grpc.StatusCode.PERMISSION_DENIED,
                    grpc.StatusCode.INVALID_ARGUMENT,
                ):
                    self.close()
                    return False, f"小屏 gRPC 认证失败: {e.details() or code.name}"
            self._open = True
            self._stream_ready.clear()
            self._heartbeat_stop.clear()
            self._stream_thread = threading.Thread(
                target=self._run_stream,
                name="GrpcScreenStream",
                daemon=True,
            )
            self._stream_thread.start()
            self._heartbeat_thread = threading.Thread(
                target=self._run_heartbeat,
                name="GrpcScreenHeartbeat",
                daemon=True,
            )
            self._heartbeat_thread.start()
            if not self._stream_ready.wait(timeout):
                self.close()
                return False, "小屏 gRPC 流建立超时"
            if not self._open:
                err = self._last_error or "流已断开"
                self.close()
                return False, f"小屏 gRPC 连接失败: {err}"
            probe_timeout = min(max(float(timeout), 1.0), 3.0)
            if not self._verify_data_channel(probe_timeout):
                self.close()
                return (
                    False,
                    "小屏 gRPC 已连通，但未收到主控数据；可能小屏已被其他设备连接或未转发数据",
                )
            return True, f"小屏 gRPC 已连接 {host}:{self.port}"
        except grpc.FutureTimeoutError:
            self.close()
            return False, "小屏 gRPC 连接超时"
        except grpc.RpcError as e:
            self.close()
            return False, f"小屏 gRPC 连接失败: {e.details() or e.code().name}"
        except OSError as e:
            self.close()
            return False, f"小屏 gRPC 连接失败: {e}"

    def _run_heartbeat(self) -> None:
        assert self._stub is not None

        def _iter():
            while self._open and not self._heartbeat_stop.is_set():
                yield grpcdata_pb2.HeartbeatRequest(
                    client_timestamp_ms=int(time.time() * 1000),
                )
                if self._heartbeat_stop.wait(_HEARTBEAT_INTERVAL_SEC):
                    break

        try:
            stream = self._stub.Heartbeat(_iter(), metadata=self._metadata)
            for _resp in stream:
                if self._heartbeat_stop.is_set():
                    break
        except grpc.RpcError:
            pass

    def _run_stream(self) -> None:
        assert self._stub is not None
        try:
            stream = self._stub.sendMessage(self._request_iter(), metadata=self._metadata)
            self._stream_ready.set()
            for resp in stream:
                self._handle_response(resp)
        except grpc.RpcError as e:
            self._last_error = e.details() or e.code().name
            self._open = False
        finally:
            self._open = False
            self._stream_ready.set()

    def _verify_data_channel(self, timeout: float) -> bool:
        try:
            self.write(_CONNECT_PROBE_COMMAND)
        except OSError:
            return False

        deadline = time.monotonic() + max(0.1, timeout)
        while time.monotonic() < deadline:
            if not self._open:
                return False
            with self._rx_lock:
                if self._rx:
                    return True
            time.sleep(0.05)
        return False

    def _request_iter(self):
        while self._open or not self._request_queue.empty():
            try:
                req = self._request_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if req is None:
                break
            yield req

    @staticmethod
    def _frame_bytes_from_raw(raw: bytes) -> bytes:
        if not raw:
            return b""
        if raw[:2] == FRAME_HEADER:
            end = raw.rfind(FRAME_TAIL)
            if end >= 0:
                return raw[: end + 1]
            return raw
        out = bytearray()
        i = 0
        while i < len(raw) - 1:
            if raw[i : i + 2] != FRAME_HEADER:
                i += 1
                continue
            end = raw.find(FRAME_TAIL, i + 2)
            if end < 0:
                out.extend(raw[i:])
                break
            out.extend(raw[i : end + 1])
            i = end + 1
        return bytes(out)

    def _ingest_bytes(self, data: bytes) -> None:
        if not data:
            return
        with self._rx_lock:
            self._rx.extend(data)

    def _handle_response(self, resp: grpcdata_pb2.SendMessageResponse) -> None:
        raw = bytes(resp.content or b"")
        if not raw:
            return

        if b"\xfe\xfe" in raw:
            frame = self._frame_bytes_from_raw(raw)
            if frame:
                self._ingest_bytes(frame)
                return

        if resp.type == grpcdata_pb2.Gcode:
            cb = self._on_gcode_message
            if cb is not None:
                try:
                    cb(raw)
                except Exception:
                    pass
            # 联调：注入可读摘要到 RX，便于日志 MONITOR 看到回包（非 CNC 帧）
            preview = raw[:240].decode("utf-8", errors="replace").replace("\r", "\\r").replace("\n", "\\n")
            note = f"[小屏Gcode回包 {len(raw)}B] {preview}\n".encode("utf-8")
            self._ingest_bytes(note)
            return

        if resp.type != grpcdata_pb2.Text:
            return

        text = raw.decode("utf-8", errors="ignore")
        if not text.strip():
            self._ingest_bytes(raw)
            return

        from core.wifi_wire import grpc_text_lines_to_rx_chunks

        for chunk in grpc_text_lines_to_rx_chunks(text):
            self._ingest_bytes(chunk)

    def _enqueue_message(self, content: bytes, content_type: int) -> None:
        if not self._open:
            raise OSError("小屏 gRPC 未连接")
        req = grpcdata_pb2.SendMessageRequest(
            timestamp=int(time.time() * 1000),
            content=content,
            type=content_type,
            **{"from": f"{self.host}_PC"},
            to=f"{self.host}_CNC",
        )
        self._request_queue.put(req)

    def write_image_control(self, text: str) -> int:
        """经 sendMessage 发送摄像头控制文本（ContentType.Image）。"""
        payload = text.encode("utf-8") if isinstance(text, str) else bytes(text)
        self._enqueue_message(payload, grpcdata_pb2.Image)
        return len(payload)

    def write_gcode_content(self, content: bytes) -> int:
        """经 sendMessage 发送 G-code 文件内容（ContentType.Gcode）。"""
        payload = bytes(content or b"")
        if not payload:
            raise OSError("G-code 内容为空")
        self._enqueue_message(payload, grpcdata_pb2.Gcode)
        return len(payload)

    def open_camera(self, camera_type: str = "TOPVIEW") -> tuple[bool, str]:
        """发送 START 并启动 sendImage 收流线程。"""
        kind = (camera_type or "TOPVIEW").strip().upper()
        if kind not in ("TOPVIEW", "OVERALL"):
            return False, f"未知摄像头类型: {camera_type}"
        if not self._open or self._stub is None:
            return False, "小屏 gRPC 未连接"
        try:
            self.write_image_control(f"[START_{kind}]")
        except OSError as exc:
            return False, str(exc)

        # 给设备一点启动时间再挂收流（与 auto_test3 一致）
        time.sleep(0.8)

        with self._image_lock:
            if self._image_running and self._image_thread and self._image_thread.is_alive():
                return True, f"已发送 [START_{kind}]（图像流已在运行）"
            self._image_running = True
            self._image_thread = threading.Thread(
                target=self._run_image_stream,
                name="GrpcScreenImage",
                daemon=True,
            )
            self._image_thread.start()
        return True, f"已打开摄像头 {kind}，等待图像流…"

    def close_camera(self, camera_type: str = "TOPVIEW") -> tuple[bool, str]:
        """发送 END 并取消 sendImage 流。"""
        kind = (camera_type or "TOPVIEW").strip().upper()
        if kind not in ("TOPVIEW", "OVERALL"):
            return False, f"未知摄像头类型: {camera_type}"
        try:
            if self._open:
                self.write_image_control(f"[END_{kind}]")
        except OSError:
            pass
        self._stop_image_stream()
        return True, f"已关闭摄像头 {kind}"

    def _stop_image_stream(self) -> None:
        self._image_running = False
        stream = self._image_stream
        self._image_stream = None
        if stream is not None:
            try:
                stream.cancel()
            except Exception:
                pass
        thread = self._image_thread
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=1.0)
        self._image_thread = None

    def _empty_image_generator(self):
        while self._image_running and self._open:
            time.sleep(3600)
            if False:  # pragma: no cover
                yield grpcdata_pb2.SendImageRequest()

    def _run_image_stream(self) -> None:
        assert self._stub is not None
        interval = 1.0 / _IMAGE_FPS_LIMIT
        last_time = 0.0
        try:
            self._image_stream = self._stub.sendImage(
                self._empty_image_generator(),
                metadata=self._metadata,
            )
            for resp in self._image_stream:
                if not self._image_running or not self._open:
                    break
                now = time.time()
                if now - last_time < interval:
                    continue
                last_time = now
                kind, jpeg = self._parse_camera_frame(resp)
                if not kind or not jpeg:
                    continue
                cb = self._on_camera_frame
                if cb is not None:
                    try:
                        cb(kind, jpeg)
                    except Exception:
                        pass
        except grpc.RpcError:
            pass
        except Exception:
            pass
        finally:
            self._image_stream = None
            self._image_running = False

    @staticmethod
    def _parse_camera_frame(resp) -> tuple[str, bytes]:
        """从 SendImageResponse 解析相机类型与 JPEG bytes。"""
        image_str = ""
        if hasattr(resp, "cameraType") and resp.cameraType:
            image_str = str(resp.cameraType)
        elif resp.content:
            raw = bytes(resp.content)
            try:
                image_str = raw.decode("utf-8", errors="ignore")
            except Exception:
                return "", raw if raw[:2] == b"\xff\xd8" else b""

        if not image_str:
            return "", b""

        kind = ""
        payload = image_str
        for tag in ("[TOPVIEW]", "[OVERALL]"):
            if image_str.startswith(tag):
                kind = tag[1:-1]
                payload = image_str[len(tag) :].strip()
                break
        if not kind:
            return "", b""
        try:
            return kind, base64.b64decode(payload)
        except Exception:
            return "", b""

    @property
    def is_open(self) -> bool:
        return self._open

    def flush(self) -> None:
        return

    @property
    def in_waiting(self) -> int:
        with self._rx_lock:
            return len(self._rx)

    def read(self, size: int = 1) -> bytes:
        with self._rx_lock:
            if not self._rx:
                return b""
            n = max(1, int(size))
            out = bytes(self._rx[:n])
            del self._rx[:n]
            return out

    def write(self, data: bytes) -> int:
        self._enqueue_message(data, grpcdata_pb2.Text)
        return len(data)

    def close(self) -> None:
        self._stop_image_stream()
        self._open = False
        self._heartbeat_stop.set()
        self._request_queue.put(None)
        if self._heartbeat_thread and self._heartbeat_thread.is_alive():
            self._heartbeat_thread.join(timeout=1.0)
        self._heartbeat_thread = None
        if self._stream_thread and self._stream_thread.is_alive():
            self._stream_thread.join(timeout=1.0)
        self._stream_thread = None
        if self._channel is not None:
            try:
                self._channel.close()
            except Exception:
                pass
        self._channel = None
        self._stub = None
        with self._rx_lock:
            self._rx.clear()
        while not self._request_queue.empty():
            try:
                self._request_queue.get_nowait()
            except queue.Empty:
                break
