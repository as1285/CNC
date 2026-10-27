"""小屏断连旁路诊断：Ping / TCP:65002 / gRPC 通道 / 业务流静默。

后台按固定间隔采样，不往 sendMessage 里插业务指令。
断连时由主窗口取最近若干条拼成报告。
"""

from __future__ import annotations

import re
import socket
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

SAMPLE_INTERVAL_SEC = 2.0
SNAPSHOT_COUNT = 8
PING_TIMEOUT_MS = 1000
TCP_TIMEOUT_SEC = 1.5
APP_SILENT_SEC = 5.0

_PING_TIME_RE = re.compile(r"(?:时间|time)\s*[=<]\s*(\d+)\s*ms", re.IGNORECASE)
_CREATE_NO_WINDOW = 0x08000000


@dataclass(frozen=True)
class LinkSample:
    """一次四层对照采样。"""

    timestamp: str
    ping_ok: bool | None
    ping_ms: float | None
    tcp_ok: bool | None
    tcp_ms: float | None
    grpc_state: str
    app_age_sec: float | None
    rpc_error: str

    def format_line(self) -> str:
        """压成一行，便于断连报告往上翻。"""
        ping = "N/A" if self.ping_ok is None else ("OK" if self.ping_ok else "FAIL")
        if self.ping_ms is not None:
            ping = f"{ping} {self.ping_ms:.0f}ms"
        tcp = "N/A" if self.tcp_ok is None else ("OK" if self.tcp_ok else "FAIL")
        if self.tcp_ms is not None:
            tcp = f"{tcp} {self.tcp_ms:.0f}ms"
        grpc = self.grpc_state or "N/A"
        if self.app_age_sec is None:
            app = "N/A"
        else:
            app = f"{self.app_age_sec:.1f}s"
        return (
            f"{self.timestamp}  ping={ping}  tcp={tcp}  "
            f"grpc={grpc}  业务静默={app}"
        )


def describe_verdict(sample: LinkSample) -> tuple[str, str]:
    """根据最近一次采样给出断连结论。"""
    err = (sample.rpc_error or "").upper()
    if "CANCELLED" in err:
        return "CANCELLED", "本机主动取消流（CANCELLED），不是网络层先断"
    if sample.ping_ok is False:
        return "L3_DOWN", "Ping 不通：网线/WiFi/小屏掉电或 ICMP 被拦"
    if sample.ping_ok is True and sample.tcp_ok is False:
        return "TCP_DOWN", "Ping 通但 TCP 65002 不通：小屏进程或端口没开"
    grpc = (sample.grpc_state or "").upper()
    if sample.tcp_ok is True and grpc and grpc != "READY":
        return "GRPC_CHANNEL_DEAD", "端口能连，但 gRPC 通道已不是 READY：协议层僵死或半开"
    if grpc == "READY" and sample.app_age_sec is not None and sample.app_age_sec >= APP_SILENT_SEC:
        return (
            "APP_SILENT",
            "通道还在，但业务 Text 已停发：固件停推或被大包占住",
        )
    return "RESET", "四层当时仍通，更像对端重置了 sendMessage 流"


def _probe_ping(host: str) -> tuple[bool | None, float | None]:
    """发一次 ICMP。超时或命令失败记为不通。"""
    if not host:
        return None, None
    try:
        proc = subprocess.run(
            ["ping", "-n", "1", "-w", str(PING_TIMEOUT_MS), host],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PING_TIMEOUT_MS / 1000.0 + 1.0,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, None
    text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    matched = _PING_TIME_RE.search(text)
    ms = float(matched.group(1)) if matched else None
    if proc.returncode != 0:
        return False, ms
    return True, ms


def _probe_tcp(host: str, port: int) -> tuple[bool | None, float | None]:
    """连一次小屏 gRPC 端口，测握手耗时。"""
    if not host:
        return None, None
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=TCP_TIMEOUT_SEC):
            return True, (time.perf_counter() - t0) * 1000.0
    except OSError:
        return False, (time.perf_counter() - t0) * 1000.0


class ScreenLinkProbe:
    """固定间隔采样，断连时交出最近若干条。"""

    def __init__(
        self,
        host: str,
        port: int,
        facts: Callable[[], dict],
    ) -> None:
        self._host = (host or "").strip()
        self._port = int(port or 65002)
        self._facts = facts
        self._history: deque[LinkSample] = deque(maxlen=SNAPSHOT_COUNT)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """启动后台采样；已经在跑则忽略。"""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="ScreenLinkProbe", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """停止采样线程。"""
        self._stop.set()

    def capture_now(self) -> LinkSample:
        """立刻采一条并写入历史。"""
        sample = self._collect()
        with self._lock:
            self._history.append(sample)
        return sample

    def format_disconnect_report(self, trigger: str) -> str:
        """用最近采样拼断连诊断，不再临时打一轮 Ping。"""
        with self._lock:
            rows = list(self._history)
        if not rows:
            return (
                "===== 小屏断连诊断 =====\n"
                f"触发：{trigger or '小屏连接断开'}\n"
                "结论：尚无采样"
            )
        latest = rows[-1]
        code, text = describe_verdict(latest)
        lines = [
            "===== 小屏断连诊断 =====",
            f"触发：{trigger or '小屏连接断开'}",
            f"结论：{text}",
            "最近采样（Ping / TCP:65002 / gRPC通道 / 业务流静默）：",
        ]
        lines.extend(row.format_line() for row in rows)
        lines.append(f"判定码：{code}")
        return "\n".join(lines)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.capture_now()
            except Exception:
                pass
            if self._stop.wait(SAMPLE_INTERVAL_SEC):
                return

    def _collect(self) -> LinkSample:
        facts = {}
        try:
            facts = self._facts() or {}
        except Exception:
            facts = {}
        host = str(facts.get("host") or self._host)
        port = int(facts.get("port") or self._port)
        ping_ok, ping_ms = _probe_ping(host)
        tcp_ok, tcp_ms = _probe_tcp(host, port)
        age = facts.get("app_age_sec")
        try:
            age_f = None if age is None else float(age)
        except (TypeError, ValueError):
            age_f = None
        return LinkSample(
            timestamp=time.strftime("%H:%M:%S"),
            ping_ok=ping_ok,
            ping_ms=ping_ms,
            tcp_ok=tcp_ok,
            tcp_ms=tcp_ms,
            grpc_state=str(facts.get("grpc_state") or ""),
            app_age_sec=age_f,
            rpc_error=str(facts.get("rpc_error") or ""),
        )
