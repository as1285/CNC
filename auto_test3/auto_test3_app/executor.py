from __future__ import annotations

import threading
import time

from PySide6.QtCore import QTimer
from .clients import GrpcClient, SerialClient
from qfluentwidgets import (InfoLevel, InfoFilledPushButton)

from .state import machstate


class CommandExecutor:
    """
    G 代码命令执行器：在 UI 线程中维护发送队列，逐条下发到设备。

    工作流程：
    1. 外部通过 enqueue / enqueue_list 将指令放入队列；
    2. 若当前无等待中的指令，立即取出队首并通过 client.send_text 发送；
    3. QTimer 每 100ms 调用 _tick，读取 machstate.idle_status 判断设备是否完成当前指令；
    4. 判定完成后自动发送下一条，直到队列为空。

    状态来源：
    - 主窗口 parse_machine_info() 解析 ? 轮询回报，写入 machstate.idle_status；

    关键时序参数：
    - post_send_grace：发送后静默期，防止设备尚未切换状态时误判完成；
    - idle_threshold：设备回到 Ready 后需稳定等待的时间；
    - cmd_timeout：单条指令最大等待时间，超时强制推进队列。
    """

    class State:
        """执行器内部状态枚举，与 machstate.idle_status 映射后的归类一致。"""

        READY = "READY"    # 空闲，可接收新指令
        MOVING = "MOVING"  # 运动中
        PAUSE = "PAUSE"    # 暂停
        ALARM = "ALARM"    # 报警
        HOMING = "HOMING"  # 回零中
        ATC = "ATC"        # 换刀中

    # 设备 idle_status 文本（小写）→ 执行器 State 的映射表
    _IDLE_STATUS_TO_STATE = {
        "ready": State.READY,
        "moving": State.MOVING,
        "pause": State.PAUSE,
        "alarm": State.ALARM,
        "homing": State.HOMING,
        "atc": State.ATC,
    }
    # 设备处于这些状态时，认为仍在执行，不做完成判定
    _BUSY_IDLE_STATUSES = frozenset({"moving", "homing", "atc"})
    # 设备处于这些状态时，阻塞队列推进，等待人工处理或状态恢复
    _BLOCKED_IDLE_STATUSES = frozenset({"pause", "alarm"})

    def __init__(self, client: GrpcClient | SerialClient):
        """
        初始化执行器并启动 100ms 定时器。

        Args:
            client: 底层通信客户端（gRPC 小屏或串口），负责实际 send_text。
        """
        # 保护 queue / waiting 等标志，避免多线程入队与定时器 tick 竞争
        self.lock = threading.Lock()
        self.client = client
        # 是否开启报警自动解锁（由主窗口 auto_unlock_btn 同步）
        self.auto_unlock_enabled = False
        # 主窗口注入的解锁按钮，用于根据状态更新文案和颜色
        self.unlock_btn: InfoFilledPushButton | None = None

        self.queue: list[str] = []       # 待发送指令队列（FIFO）
        self.current_cmd: str | None = None  # 当前已发出、等待完成的指令
        self.state = self.State.READY    # 执行器内部状态
        self.waiting = False             # True 表示已发出一条，等设备完成
        self.last_msg_time = time.time() # 最近一次 idle_status 变化的时间戳
        self._last_idle_status = machstate.idle_status.strip()  # 上次 tick 读到的状态

        self.cmd_timeout = 10.0       # 单条指令超时（秒）
        self.idle_threshold = 0.5     # Ready 稳定判定阈值（秒）
        self.post_send_grace = 0.6    # 发送后禁止完成判定的保护期（秒）
        self.cmd_sent_time = 0.0      # 当前指令的发送时刻

        self.timer = QTimer()
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    def set_unlock_btn(self, unlock_btn: InfoFilledPushButton | None):
        """
        注入主窗口解锁按钮引用，供 _update_unlock_btn 刷新 UI。

        Args:
            unlock_btn: 主窗口的 InfoFilledPushButton；断开连接时传 None。
        """
        self.unlock_btn = unlock_btn

    def enqueue(self, cmd: str):
        """
        将单条指令追加到队尾，并尝试立即发送。

        若当前已有指令在等待设备完成（waiting=True），新指令仅入队，
        待前序指令完成后由 _finish_current → _try_send_next 自动推进。

        Args:
            cmd: G 代码或系统指令字符串（如 "G0 X10"、"$H"）。
        """
        if self.client is None:
            return
        with self.lock:
            self.queue.append(cmd)
        self._try_send_next()

    def enqueue_list(self, cmds: list[str]):
        """
        批量入队多条指令，并为每条自动添加 N 行号前缀。

        行号从 1 开始，仅对本次入队的列表编号（不与历史队列连续）。
        入队完成后尝试发送队首。

        Args:
            cmds: 原始 G 代码行列表（不含 N 前缀）。
        """
        if self.client is None:
            return
        cleaned = [str(cmd).strip() for cmd in cmds if str(cmd).strip()]
        cmds = [f"N{index} {cmd}" for index, cmd in enumerate(cleaned, start=1)]
        with self.lock:
            self.queue.extend(cmds)
        self._try_send_next()

    def clear(self):
        """
        清空待发队列并重置等待状态。

        注意：不会撤回已发到设备但尚未完成的指令；
        常用于用户主动取消后续动作或测试流程被中断时。
        """
        self.queue.clear()
        self.waiting = False
        self.current_cmd = None
        self.state = self.State.READY

    def _normalize_idle_status(self, raw: str | None = None) -> str:
        """
        将 idle_status 规范为小写字符串，便于比较和查表。

        Args:
            raw: 指定原始字符串；为 None 时读取 machstate.idle_status。

        Returns:
            去首尾空格并转小写后的状态文本，如 "ready"、"moving"。
        """
        value = machstate.idle_status if raw is None else raw
        return value.strip().lower()

    def _sync_state_from_machstate(self) -> bool:
        """
        根据 machstate.idle_status 同步执行器内部 state。

        Returns:
            成功映射并更新 self.state 时返回 True；未知状态返回 False。
        """
        state = self._IDLE_STATUS_TO_STATE.get(self._normalize_idle_status())
        if state is None:
            return False
        self.state = state
        return True

    def _is_device_ready(self) -> bool:
        """
        判断设备当前是否处于 Ready 空闲状态。

        Returns:
            idle_status 为 "ready"（不区分大小写）时返回 True。
        """
        return self._normalize_idle_status() == "ready"

    def _is_device_busy(self) -> bool:
        """
        判断设备是否仍在执行动作（运动/回零/换刀）。

        Returns:
            idle_status 属于 _BUSY_IDLE_STATUSES 时返回 True。
        """
        return self._normalize_idle_status() in self._BUSY_IDLE_STATUSES

    def _update_unlock_btn(self):
        """
        根据当前 self.state 刷新主窗口解锁按钮的文案和 InfoLevel 颜色。

        无 unlock_btn 引用时直接返回，不抛异常。
        """
        unlock_btn = self.unlock_btn
        if unlock_btn is None:
            return

        if self.state == self.State.READY:
            unlock_btn.setLevel(InfoLevel.SUCCESS)
            unlock_btn.setText("ready状态")
        elif self.state == self.State.MOVING:
            unlock_btn.setLevel(InfoLevel.ATTENTION)
            unlock_btn.setText("运动中...")
        elif self.state == self.State.PAUSE:
            unlock_btn.setText("暂停中...")
        elif self.state == self.State.HOMING:
            unlock_btn.setLevel(InfoLevel.WARNING)
            unlock_btn.setText("回零中...")
        elif self.state == self.State.ATC:
            unlock_btn.setLevel(InfoLevel.WARNING)
            unlock_btn.setText("换刀中...")
        elif self.state == self.State.ALARM:
            unlock_btn.setLevel(InfoLevel.ERROR)
            unlock_btn.setText("解锁")

    def _handle_alarm(self):
        """
        处理设备进入 Alarm 状态（仅在状态从非 Alarm 变为 Alarm 时触发一次）。

        - 更新内部状态与解锁按钮 UI；
        - 若 auto_unlock_enabled 为 True，自动发送 "$X" 解锁指令；
        - 若未开启自动解锁，清空 current_cmd 并保持 waiting=True 阻塞队列，
          直到设备恢复到 Ready 后由 _tick 推进。
        """
        self._safe_print(f"[ALARM] detected, cmd={self.current_cmd}")
        self.state = self.State.ALARM
        self._update_unlock_btn()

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

    @staticmethod
    def _safe_print(message: str):
        """Windows GBK 控制台无法打印部分 Unicode 时避免中断 tick。"""
        try:
            print(message)
        except UnicodeEncodeError:
            print(message.encode("ascii", "replace").decode("ascii"))

    def _try_send_next(self):
        """
        若当前无等待中的指令且队列非空，弹出队首并发送。

        发送后：
        - 设置 waiting=True，阻止并发发送；
        - 记录 cmd_sent_time / last_msg_time，启动 post_send_grace 保护期；
        - 临时将 state 设为 MOVING（后续由 _sync_state_from_machstate 覆盖）。
        """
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
        """
        判断是否已过发送后的保护期，可以开始做完成判定。

        设备收到指令后，状态报文可能短暂仍为 Ready（旧缓存），
        需等待 post_send_grace 毫秒后再根据 idle_status 判断是否完成。

        Args:
            now: 当前时间戳（time.time()）。

        Returns:
            距 cmd_sent_time 已超过 post_send_grace 时返回 True。
        """
        return now - self.cmd_sent_time >= self.post_send_grace

    def _tick(self):
        """
        定时器回调（100ms）：驱动状态同步、报警检测与指令完成判定。

        处理顺序：
        1. 检测 idle_status 变化，更新 last_msg_time；
        2. 同步 state、刷新解锁按钮 UI；
        3. 检测 Alarm 边沿（非 Alarm → Alarm），触发 _handle_alarm；
        4. 若 waiting=False，本轮结束；
        5. 超时保护：超过 cmd_timeout 强制完成当前指令；
        6. 发送保护期内（post_send_grace）不做完成判定；
        7. 设备仍 Busy（Moving/Homing/Atc）则继续等待；
        8. Pause/Alarm 阻塞，不自动推进；
        9. Ready 且稳定超过 idle_threshold → 完成；
        10. 兜底：非 Busy 内部状态且静默超过 idle_threshold → 完成。
        """
        now = time.time()
        current_raw = machstate.idle_status.strip()
        prev_idle = self._normalize_idle_status(self._last_idle_status)
        current_idle = self._normalize_idle_status(current_raw)

        if current_raw != self._last_idle_status:
            self._last_idle_status = current_raw
            self.last_msg_time = now

        self._sync_state_from_machstate()
        self._update_unlock_btn()

        if current_idle == "alarm" and prev_idle != "alarm":
            self._handle_alarm()

        if not self.waiting:
            return

        if now - self.last_msg_time > self.cmd_timeout:
            self._safe_print(f"[TIMEOUT] {self.current_cmd}")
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
                self._safe_print(f"[READY] {self.current_cmd}")
                self._finish_current()
            return

        if self.state not in (self.State.MOVING, self.State.HOMING, self.State.ATC):
            if now - self.last_msg_time > self.idle_threshold:
                self._safe_print(f"[IDLE] {self.current_cmd}")
                self._finish_current()

    def _finish_current(self):
        """
        标记当前指令完成，并尝试发送队列中的下一条。

        - 清除 waiting 与 current_cmd；
        - 调用 _try_send_next 推进队列；
        - 若刚完成的是 "$X" 解锁指令，将解锁按钮文案改为「解锁成功」。
        """
        was_unlock = self.current_cmd == "$X"
        self._safe_print(f"[DONE] {self.current_cmd}")

        self.waiting = False
        self.current_cmd = None
        self._try_send_next()

        if was_unlock and self.unlock_btn is not None:
            self.unlock_btn.setLevel(InfoLevel.SUCCESS)
            self.unlock_btn.setText("解锁成功")


def executor_is_connected(executor: CommandExecutor | None) -> bool:
    """
    判断执行器是否可用（已创建且底层 client 仍存在）。

    各功能页在发送指令前应调用此函数，避免断开连接后空指针。

    Args:
        executor: 主窗口注入的 CommandExecutor 实例，未连接时为 None。

    Returns:
        executor 非 None 且其 client 属性存在时返回 True。
    """
    if executor is None:
        return False
    return getattr(executor, "client", None) is not None
