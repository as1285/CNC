"""小屏 gRPC 透传：与 Nest Studio 一致，经 sendMessage 双向流收发主控协议帧。

另支持 sendImage 双向流接收摄像头 JPEG（TOPVIEW / OVERALL），
以及 ContentType.Gcode 分片（begin/chunk/end）发送加工程序文件。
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
# 连续约 3 个心跳周期无回包，视为心跳丢失，再探一次密码。
_HEARTBEAT_STALE_SEC = 15.0
# 小屏回包是一阵一阵的。空档短于 1 分钟仍保持连接，超过才当对端无响应。
_RX_IDLE_DISCONNECT_SEC = 60.0
_PASSWORD_PROBE_TIMEOUT_SEC = 3.0
# 部分小屏未实现 Heartbeat RPC，会回 UNIMPLEMENTED；不能当断连。
_HEARTBEAT_OPTIONAL_CODES = frozenset(
    {
        grpc.StatusCode.UNIMPLEMENTED,
        grpc.StatusCode.NOT_FOUND,
    }
)
_CONNECT_PROBE_COMMAND = b"?"
_IMAGE_FPS_LIMIT = 12.0
_GRPC_TRANSIENT_MARKERS = (
    "10060",
    "10054",
    "10053",
    "wsaetimedout",
    "wsagetoverlappedresult",
    "connection timed out",
    "connection reset",
    "keepalive ping",
    "deadline exceeded",
    "unavailable",
    "stream removed",
    "network is unreachable",
    "链路超时",
    "心跳超时",
    "连接被重置",
    "连接已中止",
    "流已断开",
    "对端无响应",
)


def format_grpc_status_zh(detail: str, code: grpc.StatusCode | None = None) -> str:
    """把 gRPC 状态码/英文详情收成短中文（连接失败弹窗用）。"""
    name = ""
    if code is not None:
        try:
            name = code.name
        except Exception:
            name = str(code)
    text = (detail or "").strip()
    blob = f"{name}\n{text}".upper()
    # 常见 StatusCode
    if "UNIMPLEMENTED" in blob:
        return "小屏未实现该接口（协议版本不匹配或功能未开通）"
    if "UNAVAILABLE" in blob:
        return "小屏暂时不可用（服务未就绪或网络不通）"
    if "DEADLINE_EXCEEDED" in blob or "DEADLINE EXCEEDED" in blob:
        return "连接超时（对端无响应）"
    if "UNAUTHENTICATED" in blob:
        return "鉴权失败（密码错误或未授权）"
    if "PERMISSION_DENIED" in blob:
        return "权限不足（密码错误或无访问权限）"
    if "NOT_FOUND" in blob:
        return "小屏未找到对应服务"
    if "RESOURCE_EXHAUSTED" in blob:
        return "小屏资源不足或连接数已满"
    if "INTERNAL" in blob:
        return "小屏内部错误"
    if "UNKNOWN" in blob and len(text) <= 20:
        return "未知错误"
    # 已是中文则原样返回
    if text and any("\u4e00" <= ch <= "\u9fff" for ch in text):
        return text
    return text or name or "未知错误"


def format_grpc_connect_failure(detail: str, code: grpc.StatusCode | None = None) -> str:
    """连接失败完整提示：前缀 + 中文原因。

    小屏 Access Code 不对时，sendMessage 常回 UNIMPLEMENTED，而不是 UNAUTHENTICATED。
    连接阶段见到这个状态，按密码错误提示。Heartbeat 未实现仍由心跳线程单独放过。
    """
    name = ""
    if code is not None:
        try:
            name = code.name
        except Exception:
            name = str(code)
    blob = f"{name}\n{detail or ''}".upper()
    if "UNIMPLEMENTED" in blob:
        return "小屏 gRPC 连接失败: 密码错误"
    return f"小屏 gRPC 连接失败: {format_grpc_status_zh(detail, code)}"


def format_grpc_link_lost_reason(reason: str) -> str:
    """把 gRPC/WinSock 断流原文收成短中文，避免整段英文刷日志。"""
    text = (reason or "").strip()
    if not text:
        return "小屏 gRPC 已断开"
    low = text.lower()
    if "10060" in low or "wsaetimedout" in low or "wsagetoverlappedresult" in low:
        return "小屏 gRPC 链路超时（对端无响应，WinSock 10060）"
    if "connection timed out" in low:
        return "小屏 gRPC 链路超时（对端无响应）"
    if "keepalive" in low and "ping" in low:
        return "小屏 gRPC 心跳超时（链路空闲被断开）"
    if "10054" in low or "connection reset" in low:
        return "小屏 gRPC 连接被重置（对端或路由断开）"
    if "10053" in low:
        return "小屏 gRPC 连接已中止"
    if "stream removed" in low or "stream closed" in low:
        return "小屏 gRPC 流已断开"
    if "unimplemented" in low:
        return "小屏 gRPC 已断开: 小屏未实现该接口（协议版本不匹配或功能未开通）"
    # 其它英文状态码尽量中文化
    zh = format_grpc_status_zh(text)
    if zh != text:
        return f"小屏 gRPC 已断开: {zh}"
    return text


def grpc_link_lost_is_transient(reason: str) -> bool:
    """超时/重置类断流可自动重连；密码或鉴权失败不可。"""
    text = (reason or "").strip()
    if not text:
        return False
    if "密码" in text:
        return False
    low = text.lower()
    if "unauthenticated" in low or "permission denied" in low:
        return False
    blob = f"{low}\n{text}"
    return any(marker in blob for marker in _GRPC_TRANSIENT_MARKERS)


class GrpcScreenBridge:
    """经小屏 gRPC 桥接主控，提供 ``write`` / ``read`` / ``in_waiting`` / ``is_open``。"""

    def __init__(self) -> None:
        """初始化通道、收发缓冲、心跳/图像流线程及回调占位。"""
        self._channel: grpc.Channel | None = None
        self._stub: grpcdata_pb2_grpc.GrpcDataStub | None = None
        self._metadata: tuple[tuple[str, str], ...] = ()
        self._request_queue: queue.Queue[Any] = queue.Queue()
        self._rx = bytearray()
        self._rx_lock = threading.Lock()
        self._open = False
        self._closing = False
        self._link_lost_notified = False
        self._on_link_lost: Callable[[str], None] | None = None
        self._stream_ready = threading.Event()
        self._stream_thread: threading.Thread | None = None
        self._heartbeat_thread: threading.Thread | None = None
        self._heartbeat_stream: Any = None
        self._heartbeat_watch_thread: threading.Thread | None = None
        self._heartbeat_stop = threading.Event()
        self._hb_lock = threading.Lock()
        self._last_heartbeat_mono = 0.0
        self._last_rx_mono = 0.0
        self._heartbeat_stale_handled = False
        self._heartbeat_unsupported = False
        self._last_error = ""
        self._last_error_code: grpc.StatusCode | None = None
        self.host = ""
        self.port = 0
        self._image_stream = None
        self._image_thread: threading.Thread | None = None
        self._image_running = False
        self._image_lock = threading.Lock()
        self._on_camera_frame: Callable[[str, bytes], None] | None = None
        self._on_camera_note: Callable[[str], None] | None = None
        self._on_gcode_message: Callable[[bytes], None] | None = None
        self._image_subscribe_kind = ""
        self._image_rx_count = 0
        self._image_frames_ok = 0
        self._image_parse_logged = False

    def set_camera_frame_callback(
        self, callback: Callable[[str, bytes], None] | None
    ) -> None:
        """设置回调 ``(camera_kind, jpeg_bytes)``，camera_kind 为 TOPVIEW / OVERALL。"""
        self._on_camera_frame = callback

    def set_camera_stream_note_callback(
        self, callback: Callable[[str], None] | None
    ) -> None:
        """图像流中断、结束或解不出 JPEG 时回调一句说明。"""
        self._on_camera_note = callback

    def set_gcode_message_callback(
        self, callback: Callable[[bytes], None] | None
    ) -> None:
        """设置小屏 ``ContentType.Gcode`` 回包回调（联调可见）。"""
        self._on_gcode_message = callback

    def set_link_lost_callback(self, callback: Callable[[str], None] | None) -> None:
        """流/心跳意外结束后回调 ``(reason)``；主动 ``close()`` 不触发。"""
        self._on_link_lost = callback

    def _notify_link_lost(self, reason: str) -> None:
        """通知上层 gRPC 已断；主动关闭或已通知过则忽略。"""
        if self._closing or self._link_lost_notified:
            return
        self._link_lost_notified = True
        cb = self._on_link_lost
        if cb is None:
            return
        try:
            cb(format_grpc_link_lost_reason(reason))
        except Exception:
            pass

    @staticmethod
    def _password_error_message(
        details: str,
        code: grpc.StatusCode | None = None,
    ) -> str | None:
        """若错误像 Access Code / 鉴权失败，返回面向用户的密码错误文案。"""
        detail = (details or "").strip()
        if code in (
            grpc.StatusCode.UNAUTHENTICATED,
            grpc.StatusCode.PERMISSION_DENIED,
        ):
            return f"小屏 gRPC 密码错误: {detail or code.name}"
        low = detail.lower()
        keywords = (
            "password",
            "access code",
            "access_code",
            "unauthenticated",
            "permission denied",
            "unauthorized",
            "密码",
            "鉴权",
            "未授权",
            "认证",
        )
        if any(k in low for k in keywords):
            return f"小屏 gRPC 密码错误: {detail}"
        return None

    def connect(
        self,
        host: str,
        password: str = "",
        *,
        port: int = 65002,
        timeout: float = 5.0,
        reconnect: bool = False,
    ) -> tuple[bool, str]:
        """连接小屏 gRPC 并建立 sendMessage 流。

        通过 metadata ``user-password`` 做 Access Code 校验；
        **不**调用 Register（该 RPC 会改写小屏注册密码）。
        成功时会发 ``?`` 探测是否已有主控数据转发。
        ``reconnect=True`` 时带 ``is-reconnect=1``，供小屏识别为断线重连。
        """
        host = (host or "").strip()
        if not host:
            return False, "请填写小屏 IP 地址"
        pwd = (password or "").strip()
        if pwd:
            try:
                pwd.encode("ascii")
            except UnicodeEncodeError:
                return False, "密码须为 ASCII（小屏 Access Code）"
        self.close()
        self.host = host
        self.port = int(port)
        self._last_error = ""
        self._last_error_code = None
        self._closing = False
        self._link_lost_notified = False
        self._metadata = (
            ("user-name", host),
            ("user-password", pwd),
            ("user-from", "PC"),
            ("is-reconnect", "1" if reconnect else "0"),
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
            self._heartbeat_stop.clear()
            self._heartbeat_stale_handled = False
            self._heartbeat_unsupported = False
            self._last_heartbeat_mono = 0.0
            self._last_rx_mono = time.monotonic()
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
            self._heartbeat_watch_thread = threading.Thread(
                target=self._run_heartbeat_watch,
                name="GrpcScreenHbWatch",
                daemon=True,
            )
            self._heartbeat_watch_thread.start()
            if not self._stream_ready.wait(timeout):
                self.close()
                return False, "小屏 gRPC 流建立超时"
            if not self._open:
                err = self._last_error or "流已断开"
                auth = self._password_error_message(err, self._last_error_code)
                self.close()
                return False, auth or format_grpc_connect_failure(
                    err, self._last_error_code
                )
            probe_timeout = min(max(float(timeout), 1.0), 3.0)
            if not self._verify_data_channel(probe_timeout):
                err = self._last_error
                auth = self._password_error_message(err, self._last_error_code)
                self.close()
                if auth:
                    return False, auth
                if err:
                    return False, format_grpc_connect_failure(
                        err, self._last_error_code
                    )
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
            detail = e.details() or e.code().name
            auth = self._password_error_message(detail, e.code())
            return False, auth or format_grpc_connect_failure(detail, e.code())
        except OSError as e:
            self.close()
            return False, format_grpc_connect_failure(str(e))

    def _note_heartbeat_rx(self) -> None:
        """记下最近一次心跳回包时间。"""
        self._last_heartbeat_mono = time.monotonic()

    def _run_heartbeat(self) -> None:
        """后台线程：周期性发送 Heartbeat；鉴权失败或流结束时检查密码。"""
        assert self._stub is not None

        def _iter():
            """生成 HeartbeatRequest，间隔 ``_HEARTBEAT_INTERVAL_SEC``。"""
            while self._open and not self._heartbeat_stop.is_set():
                yield grpcdata_pb2.HeartbeatRequest(
                    client_timestamp_ms=int(time.time() * 1000),
                )
                if self._heartbeat_stop.wait(_HEARTBEAT_INTERVAL_SEC):
                    break

        try:
            stream = self._stub.Heartbeat(_iter(), metadata=self._metadata)
            self._heartbeat_stream = stream
            if self._closing:
                stream.cancel()
            for _resp in stream:
                self._note_heartbeat_rx()
                if self._heartbeat_stop.is_set():
                    break
        except grpc.RpcError as e:
            if self._closing or self._heartbeat_stop.is_set():
                return
            self._last_error_code = e.code()
            self._last_error = e.details() or e.code().name
            if e.code() in _HEARTBEAT_OPTIONAL_CODES:
                self._heartbeat_unsupported = True
                return
            if e.code() in (
                grpc.StatusCode.UNAUTHENTICATED,
                grpc.StatusCode.PERMISSION_DENIED,
            ):
                self._open = False
                auth = self._password_error_message(self._last_error, e.code())
                self._notify_link_lost(auth or "小屏 gRPC 密码已更改，已断开连接")
                return
            self._on_heartbeat_stale()
        else:
            if (
                not self._closing
                and self._open
                and self._last_heartbeat_mono > 0
                and not self._heartbeat_unsupported
            ):
                self._on_heartbeat_stale()

    def _run_heartbeat_watch(self) -> None:
        """心跳丢失时探密码；连续 1 分钟没有任何回包再断开。"""
        while self._open and not self._heartbeat_stop.is_set():
            if self._heartbeat_stop.wait(1.0):
                return
            now = time.monotonic()
            if not self._heartbeat_unsupported:
                last = self._last_heartbeat_mono
                if last > 0 and (now - last) >= _HEARTBEAT_STALE_SEC:
                    self._on_heartbeat_stale()
                    if not self._open:
                        return
            last_rx = self._last_rx_mono
            if last_rx > 0 and (now - last_rx) >= _RX_IDLE_DISCONNECT_SEC:
                self._on_data_silence()
                if not self._open:
                    return

    def _on_data_silence(self) -> None:
        """超过 1 分钟完全无回包，视为对端无响应。"""
        with self._hb_lock:
            if self._closing or not self._open or self._link_lost_notified:
                return
            last_rx = self._last_rx_mono
            if last_rx <= 0 or (time.monotonic() - last_rx) < _RX_IDLE_DISCONNECT_SEC:
                return
            self._open = False
        self._notify_link_lost("小屏 gRPC 长时间无数据（对端无响应）")

    def _query_password_changed(self) -> tuple[bool, str]:
        """另开短连接用当前 Access Code 探一次心跳。

        返回 ``(密码已变, 原因)``。探通说明密码未变；鉴权失败说明已改密。
        """
        host = (self.host or "").strip()
        port = int(self.port or 0)
        if not host or port <= 0:
            return False, "小屏 gRPC 心跳超时（对端无响应）"
        channel = None
        try:
            channel = grpc.insecure_channel(
                f"{host}:{port}",
                options=_CHANNEL_OPTIONS,
            )
            grpc.channel_ready_future(channel).result(
                timeout=_PASSWORD_PROBE_TIMEOUT_SEC
            )
            stub = grpcdata_pb2_grpc.GrpcDataStub(channel)

            def _once():
                yield grpcdata_pb2.HeartbeatRequest(
                    client_timestamp_ms=int(time.time() * 1000),
                )

            stream = stub.Heartbeat(
                _once(),
                metadata=self._metadata,
                timeout=_PASSWORD_PROBE_TIMEOUT_SEC,
            )
            for _resp in stream:
                return False, "小屏 gRPC 心跳超时（链路空闲被断开）"
            return False, "小屏 gRPC 心跳超时（对端无响应）"
        except grpc.FutureTimeoutError:
            return False, "小屏 gRPC 心跳超时（对端无响应）"
        except grpc.RpcError as e:
            detail = e.details() or e.code().name
            if e.code() in _HEARTBEAT_OPTIONAL_CODES:
                self._heartbeat_unsupported = True
                return False, ""
            if e.code() in (
                grpc.StatusCode.UNAUTHENTICATED,
                grpc.StatusCode.PERMISSION_DENIED,
            ):
                auth = self._password_error_message(detail, e.code())
                return True, auth or "小屏 gRPC 密码已更改，已断开连接"
            auth = self._password_error_message(detail, e.code())
            if auth:
                return True, auth
            return False, detail or "小屏 gRPC 心跳超时（对端无响应）"
        except OSError:
            return False, "小屏 gRPC 心跳超时（对端无响应）"
        finally:
            if channel is not None:
                try:
                    channel.close()
                except Exception:
                    pass

    def _on_heartbeat_stale(self) -> None:
        """心跳丢失：先查密码是否已改，再断开并通知上层。"""
        with self._hb_lock:
            if self._closing or self._heartbeat_stale_handled or not self._open:
                return
            if self._heartbeat_unsupported:
                return
            self._heartbeat_stale_handled = True
        changed, detail = self._query_password_changed()
        if self._closing:
            return
        if self._heartbeat_unsupported or (not changed and not detail):
            with self._hb_lock:
                self._heartbeat_stale_handled = False
            return
        self._open = False
        if changed:
            self._last_error = detail
            self._notify_link_lost("小屏 gRPC 密码已更改，已断开连接")
            return
        self._notify_link_lost(detail or "小屏 gRPC 心跳超时（链路空闲被断开）")

    def _run_stream(self) -> None:
        """后台线程：建立 sendMessage 双向流，接收并分发主控/联调回包。"""
        assert self._stub is not None
        try:
            stream = self._stub.sendMessage(self._request_iter(), metadata=self._metadata)
            self._stream_ready.set()
            for resp in stream:
                self._handle_response(resp)
        except grpc.RpcError as e:
            self._last_error_code = e.code()
            self._last_error = e.details() or e.code().name
            self._open = False
        finally:
            unexpected = not self._closing
            err = self._last_error
            self._open = False
            self._stream_ready.set()
            if unexpected:
                self._notify_link_lost(err or "小屏 gRPC 流已断开")

    def _verify_data_channel(self, timeout: float) -> bool:
        """发送 ``?`` 探测，在超时内等待 RX 是否收到主控转发数据。"""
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
        """sendMessage 客户端流迭代器：从队列取请求，``None`` 表示结束。"""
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
        """从原始字节中截取完整 CNC 帧（``FRAME_HEADER``…``FRAME_TAIL``）。"""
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
        """将字节追加到串口风格 RX 缓冲（供 ``read`` / ``in_waiting``）。"""
        if not data:
            return
        self._last_rx_mono = time.monotonic()
        with self._rx_lock:
            self._rx.extend(data)

    def _handle_response(self, resp: grpcdata_pb2.SendMessageResponse) -> None:
        """处理 sendMessage 回包：CNC 帧、Gcode 联调摘要或 Text 行转 RX。"""
        raw = bytes(resp.content or b"")
        if not raw:
            return

        if resp.type == grpcdata_pb2.Image:
            self._dispatch_camera_payload("", raw)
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
        """将一条 SendMessageRequest 放入发送队列（未连接则抛 OSError）。"""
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
        """经 sendMessage 发送一条 Gcode 载荷（ContentType.Gcode）。"""
        payload = bytes(content or b"")
        if not payload:
            raise OSError("G-code 内容为空")
        self._enqueue_message(payload, grpcdata_pb2.Gcode)
        return len(payload)

    def write_gcode_messages(self, messages: list[bytes]) -> int:
        """按序发送多条 Gcode 消息（用于 begin/chunk/end 分片）。"""
        if not messages:
            raise OSError("G-code 消息列表为空")
        total = 0
        for item in messages:
            total += self.write_gcode_content(item)
        return total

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
            self._image_subscribe_kind = kind
            self._image_rx_count = 0
            self._image_frames_ok = 0
            self._image_parse_logged = False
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
        """停止图像收流：cancel 流、等待线程退出并清理状态。"""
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

    def _image_open_request(self) -> grpcdata_pb2.SendImageRequest:
        """发一帧订阅，双向流才会真正建起来。"""
        kind = self._image_subscribe_kind or ""
        return grpcdata_pb2.SendImageRequest(
            timestamp=int(time.time() * 1000),
            cameraType=kind,
            content=b"",
            type=grpcdata_pb2.Image,
            **{"from": f"{self.host}_PC"},
            to=f"{self.host}_CNC",
        )

    def _empty_image_generator(self):
        """先交出一帧订阅，再挂起，等服务端从 sendImage 推帧。"""
        yield self._image_open_request()
        while self._image_running and self._open:
            time.sleep(0.5)

    def _report_image_note(self, text: str) -> None:
        """把图像流说明抛给 UI；没有回调时忽略。"""
        cb = self._on_camera_note
        if cb is None:
            return
        try:
            cb(text)
        except Exception:
            pass

    def _dispatch_camera_payload(self, camera_type: str, content: bytes) -> None:
        """解析一包图像并回调；解不出时只提示一次。"""
        self._image_rx_count += 1
        kind, jpeg = self._parse_camera_payload(camera_type, content)
        if jpeg and not kind:
            kind = self._image_subscribe_kind or ""
        if not kind or not jpeg:
            raw = bytes(content or b"")
            # 开流回执很短，不当成坏帧；只对像样的图像包提示一次
            if not self._image_parse_logged and len(raw) > 64:
                self._image_parse_logged = True
                self._report_image_note(
                    "收到图像包但解不出 JPEG"
                    f"（cameraType={camera_type!r}，{len(raw)} 字节，头 {raw[:16]!r}）"
                )
            return
        self._image_frames_ok += 1
        cb = self._on_camera_frame
        if cb is None:
            return
        try:
            cb(kind, jpeg)
        except Exception:
            pass

    def _run_image_stream(self) -> None:
        """后台线程：订阅 sendImage，限帧率解析 JPEG 并回调。"""
        assert self._stub is not None
        interval = 1.0 / _IMAGE_FPS_LIMIT
        last_time = 0.0
        reported = False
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
                camera = str(getattr(resp, "cameraType", "") or "")
                raw = bytes(getattr(resp, "content", b"") or b"")
                self._dispatch_camera_payload(camera, raw)
        except grpc.RpcError as exc:
            if self._image_running and self._open and not self._closing:
                reported = True
                code = ""
                detail = ""
                try:
                    code = exc.code().name
                except Exception:
                    code = str(exc)
                try:
                    detail = str(exc.details() or "")
                except Exception:
                    detail = ""
                self._report_image_note(f"图像流中断: {code} {detail}".strip())
        except Exception as exc:
            if self._image_running and self._open and not self._closing:
                reported = True
                self._report_image_note(f"图像流异常: {exc}")
        finally:
            frames = self._image_frames_ok
            was_running = self._image_running
            self._image_stream = None
            self._image_running = False
            if (
                was_running
                and frames == 0
                and not reported
                and self._open
                and not self._closing
            ):
                if self._image_rx_count == 0:
                    self._report_image_note("图像流已结束，没有收到画面")

    @staticmethod
    def _normalize_camera_kind(label: str) -> str:
        """从 ``TOPVIEW`` / ``[TOPVIEW]...`` 取出相机名。"""
        text = (label or "").strip()
        if not text:
            return ""
        upper = text.upper()
        for name in ("TOPVIEW", "OVERALL"):
            tag = f"[{name}]"
            if upper == name or upper == tag or upper.startswith(tag):
                return name
        return ""

    @staticmethod
    def _decode_jpeg_payload(raw: bytes) -> bytes:
        """content 可能是 JPEG 原图，或 ``[TOPVIEW]`` 后接 base64。"""
        if not raw:
            return b""
        if raw[:2] == b"\xff\xd8":
            return raw
        text = raw.decode("utf-8", errors="ignore").strip()
        if not text:
            return b""
        upper = text.upper()
        for name in ("TOPVIEW", "OVERALL"):
            tag = f"[{name}]"
            if upper.startswith(tag):
                text = text[len(tag) :].strip()
                break
        if not text:
            return b""
        try:
            decoded = base64.b64decode(text, validate=False)
        except Exception:
            return b""
        return decoded if decoded[:2] == b"\xff\xd8" else b""

    @classmethod
    def _parse_camera_payload(cls, camera_type: str, content: bytes) -> tuple[str, bytes]:
        """从相机名和 content 解出 (TOPVIEW|OVERALL, JPEG)。"""
        raw = bytes(content or b"")
        kind = cls._normalize_camera_kind(camera_type)
        if not kind and raw[:2] != b"\xff\xd8":
            kind = cls._normalize_camera_kind(raw.decode("utf-8", errors="ignore"))
        jpeg = cls._decode_jpeg_payload(raw)
        if not jpeg and camera_type:
            jpeg = cls._decode_jpeg_payload(camera_type.encode("utf-8"))
            if not kind:
                kind = cls._normalize_camera_kind(camera_type)
        if not jpeg:
            return "", b""
        return kind, jpeg

    def link_facts(self) -> dict:
        """给断连诊断用的通道快照：gRPC 状态、业务静默秒数、最近 RpcError。"""
        state_name = ""
        channel = self._channel
        if channel is not None:
            try:
                state = channel.get_state(try_to_connect=False)
                state_name = getattr(state, "name", "") or str(state)
            except Exception:
                state_name = ""
        age = None
        if self._last_rx_mono > 0:
            age = max(0.0, time.monotonic() - self._last_rx_mono)
        return {
            "host": self.host or "",
            "port": int(self.port or 65002),
            "grpc_state": state_name,
            "app_age_sec": age,
            "rpc_error": self._last_error or "",
        }

    @property
    def is_open(self) -> bool:
        """是否已建立可用的小屏 gRPC 连接。"""
        return self._open

    def flush(self) -> None:
        """兼容串口接口的 flush；gRPC 桥接无缓冲可冲刷，空操作。"""
        return

    @property
    def in_waiting(self) -> int:
        """RX 缓冲中可读字节数（串口 ``in_waiting`` 兼容）。"""
        with self._rx_lock:
            return len(self._rx)

    def read(self, size: int = 1) -> bytes:
        """从 RX 缓冲读取最多 ``size`` 字节（串口 ``read`` 兼容）。"""
        with self._rx_lock:
            if not self._rx:
                return b""
            n = max(1, int(size))
            out = bytes(self._rx[:n])
            del self._rx[:n]
            return out

    def write(self, data: bytes) -> int:
        """经 sendMessage 以 Text 类型发送字节（串口 ``write`` 兼容）。"""
        self._enqueue_message(data, grpcdata_pb2.Text)
        return len(data)

    def close(self) -> None:
        """关闭图像流、心跳与 sendMessage，释放 channel 并清空 RX。"""
        self._closing = True
        self._stop_image_stream()
        self._open = False
        self._heartbeat_stop.set()
        self._request_queue.put(None)
        # 心跳流阻塞在等对端回包上，不取消的话每次关闭都要等满 1 秒。
        heartbeat_stream = self._heartbeat_stream
        self._heartbeat_stream = None
        if heartbeat_stream is not None:
            try:
                heartbeat_stream.cancel()
            except Exception:
                pass
        if self._heartbeat_watch_thread and self._heartbeat_watch_thread.is_alive():
            self._heartbeat_watch_thread.join(timeout=1.0)
        self._heartbeat_watch_thread = None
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

