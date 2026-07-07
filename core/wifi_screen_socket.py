"""小屏 WiFi 透传：TCP 连接 + Access Code 认证，接口兼容 pyserial 读写。"""
from __future__ import annotations

import socket
import time
import threading


class WifiScreenSocket:
    """经小屏 WiFi 桥接主控，提供 ``write`` / ``read`` / ``in_waiting`` / ``is_open``。"""

    def __init__(self) -> None:
        self._sock: socket.socket | None = None
        self._rx = bytearray()
        self._rx_lock = threading.Lock()
        self._open = False
        self.host = ""
        self.port = 0

    def connect(
        self,
        host: str,
        password: str,
        *,
        port: int = 8080,
        timeout: float = 5.0,
    ) -> tuple[bool, str]:
        host = (host or "").strip()
        if not host:
            return False, "请填写小屏 IP 地址"
        try:
            sock = socket.create_connection((host, int(port)), timeout=timeout)
            sock.settimeout(0.05)
            self._sock = sock
            self.host = host
            self.port = int(port)
            if password:
                sock.sendall((password.strip() + "\n").encode("utf-8"))
                self._drain_auth_response(timeout)
            self._open = True
            return True, f"小屏 WiFi 已连接 {host}:{port}"
        except OSError as e:
            self.close()
            return False, f"小屏 WiFi 连接失败: {e}"

    def _drain_auth_response(self, timeout: float) -> None:
        """读取认证应答（若有），避免与后续 FE FE 协议帧混在一起。"""
        if not self._sock:
            return
        deadline = time.monotonic() + min(max(timeout, 0.5), 3.0)
        while time.monotonic() < deadline:
            try:
                chunk = self._sock.recv(4096)
                if not chunk:
                    break
                with self._rx_lock:
                    self._rx.extend(chunk)
            except TimeoutError:
                break
            except OSError:
                break
            if self.in_waiting:
                time.sleep(0.05)
                if time.monotonic() >= deadline:
                    break

    @property
    def is_open(self) -> bool:
        return self._open and self._sock is not None

    def flush(self) -> None:
        return

    @property
    def in_waiting(self) -> int:
        self._poll_socket()
        with self._rx_lock:
            return len(self._rx)

    def _poll_socket(self) -> None:
        if not self._sock:
            return
        try:
            while True:
                chunk = self._sock.recv(4096)
                if not chunk:
                    self._open = False
                    break
                with self._rx_lock:
                    self._rx.extend(chunk)
        except TimeoutError:
            pass
        except OSError:
            self._open = False

    def read(self, size: int = 1) -> bytes:
        self._poll_socket()
        with self._rx_lock:
            if not self._rx:
                return b""
            n = max(1, int(size))
            out = bytes(self._rx[:n])
            del self._rx[:n]
            return out

    def write(self, data: bytes) -> int:
        if not self._sock or not self._open:
            raise OSError("小屏 WiFi 未连接")
        sent = self._sock.send(data)
        return sent

    def close(self) -> None:
        self._open = False
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        with self._rx_lock:
            self._rx.clear()
