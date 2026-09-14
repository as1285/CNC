from __future__ import annotations

import threading
import time

from PySide6.QtCore import QTimer

from common.state import machstate


class CommandExecutor:
    """G 代码命令队列执行器（基于 machstate 判定完成）。"""

    class State:
        """执行器内部状态枚举（与 machstate.idle_status 对应）。"""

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
        """初始化命令队列、状态机和周期判定定时器。"""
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
        """将单条指令加入队列并尝试立即发送。"""
        if self.client is None:
            return
        with self.lock:
            self.queue.append(cmd)
        self._try_send_next()

    def enqueue_list(self, cmds: list[str]):
        """将多条指令编号后入队并尝试发送。"""
        if self.client is None:
            return
        cleaned = [str(cmd).strip() for cmd in cmds if str(cmd).strip()]
        numbered = [f"N{index} {cmd}" for index, cmd in enumerate(cleaned, start=1)]
        with self.lock:
            self.queue.extend(numbered)
        self._try_send_next()

    def clear(self):
        """清空队列并复位为 READY，停止等待当前指令。"""
        self.queue.clear()
        self.waiting = False
        self.current_cmd = None
        self.state = self.State.READY

    def has_pending(self) -> bool:
        """队列未空或正在等当前指令完成。"""
        with self.lock:
            return bool(self.waiting or self.queue)

    def _normalize_idle_status(self, raw: str | None = None) -> str:
        """把 idle_status 规范为小写去空白字符串。"""
        value = machstate.idle_status if raw is None else raw
        return value.strip().lower()

    def _sync_state_from_machstate(self) -> bool:
        """按 machstate 空闲状态同步内部 State，未知则返回 False。"""
        state = self._IDLE_STATUS_TO_STATE.get(self._normalize_idle_status())
        if state is None:
            return False
        self.state = state
        return True

    def _is_device_busy(self) -> bool:
        """设备处于运动/回零/换刀时视为忙。"""
        return self._normalize_idle_status() in self._BUSY_IDLE_STATUSES

    def _handle_alarm(self):
        """进入 ALARM；若开启自动解锁则发 $X，否则停等。"""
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
        """空闲时从队列取出下一条指令并发送。"""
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
        """发送后宽限期已过才允许判定完成。"""
        return now - self.cmd_sent_time >= self.post_send_grace

    def _tick(self):
        """定时根据 machstate 判定当前指令是否完成或超时。"""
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
        """结束当前指令并尝试发送下一条。"""
        self.waiting = False
        self.current_cmd = None
        self._try_send_next()


def executor_is_connected(executor: CommandExecutor | None) -> bool:
    """执行器及其串口客户端均已就绪时返回 True。"""
    if executor is None:
        return False
    return getattr(executor, "client", None) is not None
