"""小屏 gRPC 透传：与 Nest Studio 一致，经 sendMessage 双向流收发主控协议帧。"""
from __future__ import annotations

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


class GrpcScreenBridge:
    """经小屏 gRPC 桥接主控，提供 ``write`` / ``read`` / ``in_waiting`` / ``is_open``。"""

    def __init__(self) -> None:
        """????? gRPC ??????????????"""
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
        self._rx_callback: Callable[[bytes], None] | None = None
        self.host = ""
        self.port = 0

    def set_rx_callback(self, callback: Callable[[bytes], None] | None) -> None:
        """可选：收到主控字节流时回调（用于日志监控）。"""
        self._rx_callback = callback

    def connect(
        self,
        host: str,
        password: str,
        *,
        port: int = 65002,
        timeout: float = 5.0,
    ) -> tuple[bool, str]:
        """???? gRPC ?????????????"""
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
                # 部分固件未实现 Register，仅依赖 sendMessage 元数据认证。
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
        """??????? gRPC ????"""
        assert self._stub is not None

        def _iter():
            """????????????"""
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
        """?? sendMessage ???????????"""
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
        """连接后轻量探测：发送 ``?``，确认小屏确实把主控数据转发回来。"""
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
        """????????? gRPC ???"""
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
        """从二进制或混杂缓冲中提取 FE FE … FA 帧。"""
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

    @classmethod
    def _bytes_from_hex_text(cls, text: str) -> bytes:
        """??????????????????"""
        if not text:
            return b""
        text = text.strip()
        if text.startswith("[") and text.endswith("]"):
            text = text[1:-1].strip()
        if text.startswith("<") and text.endswith(">"):
            return b""
        clean = "".join(_HEX_CHARS.findall(text))
        if len(clean) < 4 or len(clean) % 2 != 0:
            return b""
        try:
            return bytes.fromhex(clean)
        except ValueError:
            return b""

    def _ingest_bytes(self, data: bytes) -> None:
        """????????????????????"""
        if not data:
            return
        with self._rx_lock:
            self._rx.extend(data)
        cb = self._rx_callback
        if cb is not None:
            try:
                cb(bytes(data))
            except Exception:
                pass

    def _handle_response(self, resp: grpcdata_pb2.SendMessageResponse) -> None:
        """?? sendMessage ????????????"""
        raw = bytes(resp.content or b"")
        if not raw:
            return

        if b"\xfe\xfe" in raw:
            frame = self._frame_bytes_from_raw(raw)
            if frame:
                self._ingest_bytes(frame)
                return

        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            self._ingest_bytes(raw)
            return

        for line in text.replace("\r\n", "\n").split("\n"):
            line = line.strip()
            if not line:
                continue
            if line.startswith("<"):
                self._ingest_bytes(line.encode("utf-8") + b"\n")
                continue
            parsed = self._bytes_from_hex_text(line)
            if parsed:
                self._ingest_bytes(parsed)
            else:
                self._ingest_bytes((line + "\n").encode("utf-8"))

    @property
    def is_open(self) -> bool:
        """???? gRPC ?????????"""
        return self._open

    def flush(self) -> None:
        """????????? flush ???"""
        return

    @property
    def in_waiting(self) -> int:
        """????????????????"""
        with self._rx_lock:
            return len(self._rx)

    def read(self, size: int = 1) -> bytes:
        """????????????????"""
        with self._rx_lock:
            if not self._rx:
                return b""
            n = max(1, int(size))
            out = bytes(self._rx[:n])
            del self._rx[:n]
            return out

    def write(self, data: bytes) -> int:
        """????????? sendMessage ??????"""
        if not self._open:
            raise OSError("小屏 gRPC 未连接")
        req = grpcdata_pb2.SendMessageRequest(
            timestamp=int(time.time() * 1000),
            content=data,
            type=grpcdata_pb2.Text,
            **{"from": f"{self.host}_PC"},
            to=f"{self.host}_CNC",
        )
        self._request_queue.put(req)
        return len(data)

    def close(self) -> None:
        """?? gRPC ?????????????"""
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
