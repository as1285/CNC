from __future__ import annotations

import threading
import time

from PySide6.QtCore import QTimer

from auto_test.common.state import machstate


class CommandExecutor:
    """G 代码命令队列执行器（基于 machstate 判定完成）。"""

    class State:
        READY = "READY"
        MOVING = "MOVING"
        PAUSE = "PAUSE"
        ALARM = "ALARM"
        HOMING = "HOMING"
        ATC = "ATC"

    _IDLE_STATUS_TO_STATE = {
        "ready": State.READY,
        "moving": State.MOVING,
        "pause": State.PAUSE,
        "alarm": State.ALARM,
        "homing": State.HOMING,
        "atc": State.ATC,
    }
    _BUSY_IDLE_STATUSES = frozenset({"moving", "homing", "atc"})
    _BLOCKED_IDLE_STATUSES = frozenset({"pause", "alarm"})

    def __init__(self, client):
        self.lock = threading.Lock()
        self.client = client
        self.auto_unlock_enabled = False
        self.queue: list[str] = []
        self.current_cmd: str | None = None
        self.state = self.State.READY
        self.waiting = False
        self.last_msg_time = time.time()
        self._last_idle_status = machstate.idle_status.strip()
        self.cmd_timeout = 120.0
        self.idle_threshold = 0.5
        self.post_send_grace = 0.6
        self.cmd_sent_time = 0.0
        self.timer = QTimer()
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    def enqueue(self, cmd: str):
        if self.client is None:
            return
        with self.lock:
            self.queue.append(cmd)
        self._try_send_next()

    def enqueue_list(self, cmds: list[str]):
        if self.client is None:
            return
        cleaned = [str(cmd).strip() for cmd in cmds if str(cmd).strip()]
        numbered = [f"N{index} {cmd}" for index, cmd in enumerate(cleaned, start=1)]
        with self.lock:
            self.queue.extend(numbered)
        self._try_send_next()

    def clear(self):
        self.queue.clear()
        self.waiting = False
        self.current_cmd = None
        self.state = self.State.READY

    def _normalize_idle_status(self, raw: str | None = None) -> str:
        value = machstate.idle_status if raw is None else raw
        return value.strip().lower()

    def _sync_state_from_machstate(self) -> bool:
        state = self._IDLE_STATUS_TO_STATE.get(self._normalize_idle_status())
        if state is None:
            return False
        self.state = state
        return True

    def _is_device_busy(self) -> bool:
        return self._normalize_idle_status() in self._BUSY_IDLE_STATUSES

    def _handle_alarm(self):
        self.state = self.State.ALARM
        if self.auto_unlock_enabled:
            if self.current_cmd != "$X":
                self.current_cmd = "$X"
                self.client.send_text("$X")
                now = time.time()
                self.cmd_sent_time = now
                self.last_msg_time = now
            self.waiting = True
        else:
            self.current_cmd = None
            self.waiting = True

    def _try_send_next(self):
        with self.lock:
            if self.waiting:
                return
            if not self.queue:
                self.state = self.State.READY
                return
            self.current_cmd = self.queue.pop(0)
            self.waiting = True
        self.client.send_text(self.current_cmd)
        self.state = self.State.MOVING
        now = time.time()
        self.cmd_sent_time = now
        self.last_msg_time = now

    def _can_judge_completion(self, now: float) -> bool:
        return now - self.cmd_sent_time >= self.post_send_grace

    def _tick(self):
        now = time.time()
        current_raw = machstate.idle_status.strip()
        prev_idle = self._normalize_idle_status(self._last_idle_status)
        current_idle = self._normalize_idle_status(current_raw)
        if current_raw != self._last_idle_status:
            self._last_idle_status = current_raw
            self.last_msg_time = now
        self._sync_state_from_machstate()
        if current_idle == "alarm" and prev_idle != "alarm":
            self._handle_alarm()
        if not self.waiting:
            return
        if now - self.last_msg_time > self.cmd_timeout:
            self._finish_current()
            return
        if not self._can_judge_completion(now):
            return
        if self._is_device_busy():
            return
        if current_idle in self._BLOCKED_IDLE_STATUSES:
            return
        if current_idle == "ready":
            if now - self.last_msg_time > self.idle_threshold:
                self._finish_current()
            return
        if self.state not in (self.State.MOVING, self.State.HOMING, self.State.ATC):
            if now - self.last_msg_time > self.idle_threshold:
                self._finish_current()

    def _finish_current(self):
        self.waiting = False
        self.current_cmd = None
        self._try_send_next()


def executor_is_connected(executor: CommandExecutor | None) -> bool:
    if executor is None:
        return False
    return getattr(executor, "client", None) is not None
