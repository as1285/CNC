"""XY 软限位持续撞击（从 auto_test3 SoftLimitXYHitController 迁移）。"""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal

from common.executor import CommandExecutor, executor_is_connected
from common.state import machstate


class SoftLimitXYHitController(QObject):
    """
    XY 持续撞击软限位：先查 $$ 取 $130/$131 最大行程，
    撞击目标 = 负向最大行程；再 $H 回零、$20=1 开软限位，在原点与目标之间往返。
    """

    progress = Signal(str)
    finished = Signal()

    FEED = 1500
    POLL_MS = 100
    READY_STABLE_MS = 400
    HOMING_TIMEOUT_MS = 120_000
    PARAM_TIMEOUT_MS = 15_000
    MOVE_TIMEOUT_MS = 120_000
    UNLOCK_TIMEOUT_MS = 15_000
    ENABLE_CMD = "$20=1"
    POS_TARGET = (0.0, 0.0)
    DEFAULT_TRAVEL_X = 180.0
    DEFAULT_TRAVEL_Y = 180.0

    def __init__(self, executor: CommandExecutor):
        """初始化 XY 软限位往返状态与默认行程。"""
        super().__init__()
        self.executor = executor
        self.running = False
        self.phase = "idle"
        self._stage = "idle"
        self._cycle = 0
        self._toward_neg = True
        self._was_alarm = False
        self._wait_ready_since = 0.0
        self._stage_deadline = 0.0
        self._saved_auto_unlock = False
        self._hit_count = 0
        self._max_cycles: int | None = None
        self.last_result: str = "OK"
        self._params: dict[int, float] = {}
        self._neg_target = (
            -self.DEFAULT_TRAVEL_X,
            -self.DEFAULT_TRAVEL_Y,
        )

    def start(self, max_cycles: int | None = None):
        """读 $$ 取行程后回零，再循环撞击软限位。"""
        if self.running:
            self.progress.emit("XY 软限位撞击测试正在进行中")
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("XY 软限位撞击：请先连接设备")
            return

        self.running = True
        self.phase = "query_params"
        self._stage = "send_query"
        self._cycle = 0
        self._toward_neg = True
        self._was_alarm = False
        self._wait_ready_since = 0.0
        self._homing_busy_seen = False
        self._hit_count = 0
        self.last_result = "OK"
        # None = 持续撞击直到手动停止；一键自动化传入有限次数
        try:
            self._max_cycles = None if max_cycles is None else max(1, int(max_cycles))
        except (TypeError, ValueError):
            self._max_cycles = None
        self._params = {}
        self._saved_auto_unlock = bool(self.executor.auto_unlock_enabled)
        self.executor.auto_unlock_enabled = True
        self.executor.clear()

        cycles_tip = (
            f"，计划 {self._max_cycles} 个来回"
            if self._max_cycles is not None
            else "（持续至手动停止）"
        )
        self.progress.emit(
            "开始 XY 持续撞击软限位：先读取 $130/$131，"
            f"撞击目标与最大行程一致{cycles_tip}"
        )
        self._send("$$")
        self._arm_deadline(self.PARAM_TIMEOUT_MS)
        QTimer.singleShot(self.POLL_MS, self._tick)

    def on_machine_params(self, values: dict[int, str | float]):
        """由主窗口/生产测试解析 $$ 回包后注入 $130/$131 等参数。"""
        if not self.running or self.phase != "query_params":
            return
        for key, raw in values.items():
            try:
                self._params[int(key)] = float(raw)
            except (TypeError, ValueError):
                continue
        self._try_apply_travel_params()

    def _try_apply_travel_params(self) -> bool:
        """用 $130/$131 更新负向目标并转入回零。"""
        if self.phase != "query_params":
            return False
        if 130 not in self._params or 131 not in self._params:
            return False
        travel_x = abs(float(self._params[130]))
        travel_y = abs(float(self._params[131]))
        self._neg_target = (-travel_x, -travel_y)
        self.progress.emit(
            f"已读取最大行程：$130={travel_x:g}，$131={travel_y:g}；"
            f"撞击目标 X{self._neg_target[0]:g} Y{self._neg_target[1]:g}"
        )
        self.progress.emit("参数就绪，开始回零")
        self.phase = "homing"
        self._stage = "send_home"
        self._wait_ready_since = 0.0
        self._homing_busy_seen = False
        self._send("$X")
        self._send("$H")
        self._arm_deadline(self.HOMING_TIMEOUT_MS)
        return True

    def stop(self):
        """急停解锁并按已完成来回报停止。"""
        if not self.running:
            return
        self.running = False
        self.phase = "idle"
        self._stage = "idle"
        self.executor.clear()
        self.executor.auto_unlock_enabled = self._saved_auto_unlock
        client = self._client()
        if client is not None:
            client.send_text("0x85")
            client.send_text("$X")
        self.last_result = "STOPPED"
        self.progress.emit(
            f"XY 软限位撞击已停止：共完成 {self._cycle} 个来回，"
            f"报警撞击约 {self._hit_count} 次"
        )
        self.finished.emit()

    def _client(self):
        """取出执行器上的串口客户端，未就绪返回 None。"""
        return None if self.executor is None else self.executor.client

    def _send(self, cmd: str):
        """经客户端下发一条指令；断连则中止测试。"""
        client = self._client()
        if client is None:
            self._abort("连接已断开")
            return
        self.progress.emit(f"发送：{cmd}")
        client.send_text(cmd)

    def _arm_deadline(self, timeout_ms: int):
        """按毫秒超时刷新当前阶段截止时刻。"""
        self._stage_deadline = time.time() + timeout_ms / 1000.0

    def _is_alarm(self) -> bool:
        """设备是否处于 Alarm。"""
        return machstate.idle_status.strip().lower() == "alarm"

    def _is_ready(self) -> bool:
        """设备是否处于 Ready。"""
        return machstate.idle_status.strip().lower() == "ready"

    def _abort(self, reason: str):
        """失败收尾：标 NG 并发出 finished。"""
        self.progress.emit(f"XY 软限位撞击失败：{reason}")
        self.running = False
        self.phase = "idle"
        self._stage = "idle"
        self.last_result = "NG"
        self.executor.auto_unlock_enabled = self._saved_auto_unlock
        self.finished.emit()

    def _complete_ok(self):
        """达到计划来回后正常结束。"""
        self.progress.emit(
            f"XY 软限位撞击完成：共 {self._cycle} 个来回，"
            f"报警撞击约 {self._hit_count} 次"
        )
        self.running = False
        self.phase = "idle"
        self._stage = "done"
        self.last_result = "OK"
        self.executor.auto_unlock_enabled = self._saved_auto_unlock
        self.finished.emit()

    def _tick(self):
        """轮询超时与阶段，缺参数时回退默认行程。"""
        if not self.running:
            return
        if time.time() > self._stage_deadline and self._stage not in (
            "idle",
            "done",
        ):
            if self.phase == "query_params":
                if 130 not in self._params:
                    self._params[130] = self.DEFAULT_TRAVEL_X
                    self.progress.emit(
                        f"未读到 $130，使用默认 {self.DEFAULT_TRAVEL_X:g}"
                    )
                if 131 not in self._params:
                    self._params[131] = self.DEFAULT_TRAVEL_Y
                    self.progress.emit(
                        f"未读到 $131，使用默认 {self.DEFAULT_TRAVEL_Y:g}"
                    )
                if self._try_apply_travel_params():
                    if self.running:
                        QTimer.singleShot(self.POLL_MS, self._tick)
                    return
            self._abort(f"超时（phase={self.phase}, stage={self._stage}）")
            return

        if self.phase == "query_params":
            pass
        elif self.phase == "homing":
            self._tick_homing()
        elif self.phase == "enable":
            self._tick_enable()
        elif self.phase == "move":
            self._tick_move()
        elif self.phase == "unlock":
            self._tick_unlock()

        if self.running:
            QTimer.singleShot(self.POLL_MS, self._tick)

    def _tick_homing(self):
        # $H 已发出即进入等待，避免 gRPC 下状态一直 Ready 时卡在 send_home
        """等待回零完成后再发 $20=1 开软限位。"""
        if self._stage == "send_home":
            if not self._is_ready():
                self._homing_busy_seen = True
            self._stage = "wait_home_done"
            return

        if self._stage == "wait_home_done":
            if not self._is_ready():
                self._homing_busy_seen = True
                self._wait_ready_since = 0.0
                return
            if not self._homing_busy_seen:
                return
            if self._is_ready():
                if self._wait_ready_since <= 0:
                    self._wait_ready_since = time.time()
                elif (
                    time.time() - self._wait_ready_since
                    >= self.READY_STABLE_MS / 1000.0
                ):
                    self._wait_ready_since = 0.0
                    self.progress.emit("回零完成，开启软限位 $20=1")
                    self.phase = "enable"
                    self._stage = "send_enable"
                    self._send(self.ENABLE_CMD)
                    self._arm_deadline(self.UNLOCK_TIMEOUT_MS)
            else:
                self._wait_ready_since = 0.0

    def _tick_enable(self):
        """软限位生效后发出第一段往返。"""
        if self._stage == "send_enable":
            if self._is_ready():
                if self._wait_ready_since <= 0:
                    self._wait_ready_since = time.time()
                elif (
                    time.time() - self._wait_ready_since
                    >= self.READY_STABLE_MS / 1000.0
                ):
                    self._wait_ready_since = 0.0
                    self.progress.emit(
                        f"软限位已开启（$20=1），开始往返撞击："
                        f"X0/Y0 ↔ X{self._neg_target[0]:g}/Y{self._neg_target[1]:g}"
                    )
                    self._send_next_move()
            else:
                self._wait_ready_since = 0.0

    def _move_cmd(self, toward_neg: bool) -> str:
        """生成前往负向软限或原点的 G53 直线指令。"""
        x, y = self._neg_target if toward_neg else self.POS_TARGET
        return f"G53 G90 G1 X{x:g} Y{y:g} F{self.FEED}"

    def _send_next_move(self):
        """发出下一段往返并开始等运动。"""
        self.phase = "move"
        self._stage = "wait_motion_start"
        self._was_alarm = self._is_alarm()
        self._wait_ready_since = 0.0
        direction = "负向软限" if self._toward_neg else "正向原点侧"
        self.progress.emit(
            f"第 {self._cycle + 1} 个来回：前往 {direction}"
        )
        self._send(self._move_cmd(self._toward_neg))
        self._arm_deadline(self.MOVE_TIMEOUT_MS)

    def _tick_move(self):
        """运动中若报警则解锁，到位则记一个来回。"""
        alarm = self._is_alarm()
        if alarm and not self._was_alarm:
            self._hit_count += 1
            self.progress.emit(
                f"软限位报警（第 {self._hit_count} 次），准备解锁后继续"
            )
            self._was_alarm = True
            self.phase = "unlock"
            self._stage = "send_unlock"
            self._wait_ready_since = 0.0
            self._send("$X")
            self._arm_deadline(self.UNLOCK_TIMEOUT_MS)
            return
        self._was_alarm = alarm

        if self._stage == "wait_motion_start":
            if not self._is_ready():
                self._stage = "wait_motion_done"
                self._wait_ready_since = 0.0
            return

        if self._stage == "wait_motion_done":
            if self._is_ready():
                if self._wait_ready_since <= 0:
                    self._wait_ready_since = time.time()
                elif (
                    time.time() - self._wait_ready_since
                    >= self.READY_STABLE_MS / 1000.0
                ):
                    self._wait_ready_since = 0.0
                    self._on_move_done()
            else:
                self._wait_ready_since = 0.0

    def _tick_unlock(self):
        """等 $X 后 Ready 再继续下一段。"""
        if self._is_ready():
            if self._wait_ready_since <= 0:
                self._wait_ready_since = time.time()
            elif (
                time.time() - self._wait_ready_since
                >= self.READY_STABLE_MS / 1000.0
            ):
                self._wait_ready_since = 0.0
                self._on_move_done()
        else:
            self._wait_ready_since = 0.0

    def _on_move_done(self):
        """切换方向并累计来回，达上限则结束。"""
        if self._toward_neg:
            self._toward_neg = False
        else:
            self._toward_neg = True
            self._cycle += 1
            self.progress.emit(f"完成第 {self._cycle} 个 XY 软限位来回")
            if self._max_cycles is not None and self._cycle >= self._max_cycles:
                self._complete_ok()
                return
        self._send_next_move()
