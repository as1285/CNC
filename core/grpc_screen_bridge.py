"""小屏 gRPC 透传：与 Nest Studio 一致，经 sendMessage 双向流收发主控协议帧。"""
from __future__ import annotations

import queue
import re
import threading
import time

import grpc

from core import grpcdata_pb2, grpcdata_pb2_grpc

_HEX_LINE = re.compile(r"^[0-9A-Fa-f]+$")
_CHANNEL_OPTIONS = (
    ("grpc.max_receive_message_length", 104857600),
    ("grpc.max_send_message_length", 104857600),
    ("grpc.keepalive_time_ms", 10000),
    ("grpc.keepalive_timeout_ms", 5000),
    ("grpc.keepalive_permit_without_calls", 1),
    ("grpc.http2.max_pings_without_data", 0),
)


class GrpcScreenBridge:
    """经小屏 gRPC 桥接主控，提供 ``write`` / ``read`` / ``in_waiting`` / ``is_open``。"""

    def __init__(self) -> None:
        self._channel: grpc.Channel | None = None
        self._stub: grpcdata_pb2_grpc.GrpcDataStub | None = None
        self._metadata: tuple[tuple[str, str], ...] = ()
        self._request_queue: queue.Queue = queue.Queue()
        self._rx = bytearray()
        self._rx_lock = threading.Lock()
        self._open = False
        self._stream_ready = threading.Event()
        self._stream_thread: threading.Thread | None = None
        self._last_error = ""
        self.host = ""
        self.port = 0

    def connect(
        self,
        host: str,
        password: str,
        *,
        port: int = 65002,
        timeout: float = 5.0,
    ) -> tuple[bool, str]:
        host = (host or "").strip()
        if not host:
            return False, "请填写小屏 IP 地址"
        self.close()
        self.host = host
        self.port = int(port)
        self._metadata = (
            ("user-name", host),
            ("user-password", (password or "").strip()),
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
            self._open = True
            self._stream_ready.clear()
            self._stream_thread = threading.Thread(
                target=self._run_stream,
                name="GrpcScreenStream",
                daemon=True,
            )
            self._stream_thread.start()
            if not self._stream_ready.wait(timeout):
                self.close()
                return False, "小屏 gRPC 流建立超时"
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

    def _request_iter(self):
        while self._open or not self._request_queue.empty():
            try:
                req = self._request_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if req is None:
                break
            yield req

    def _handle_response(self, resp: grpcdata_pb2.SendMessageResponse) -> None:
        if resp.type != grpcdata_pb2.Text:
            return
        text = resp.content.decode("utf-8", errors="ignore")
        for line in text.replace("\r\n", "\n").split("\n"):
            line = line.strip()
            if not line or line.startswith("[") or line.startswith("<"):
                continue
            clean = "".join(line.split())
            if len(clean) < 4 or len(clean) % 2 != 0 or not _HEX_LINE.match(clean):
                continue
            try:
                data = bytes.fromhex(clean)
            except ValueError:
                continue
            if data:
                with self._rx_lock:
                    self._rx.extend(data)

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
        if not self._open:
            raise OSError("小屏 gRPC 未连接")
        req = grpcdata_pb2.SendMessageRequest(
            timestamp=int(time.time() * 1000),
            content=(data.hex().upper() + "\n").encode("ascii"),
            type=grpcdata_pb2.Text,
            **{"from": f"{self.host}_PC"},
            to=f"{self.host}_CNC",
        )
        self._request_queue.put(req)
        return len(data)

    def close(self) -> None:
        self._open = False
        self._request_queue.put(None)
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
