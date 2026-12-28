"""限位触发重复性测试：F50 触发两侧限位，统计坐标极差。"""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal

from common.executor import CommandExecutor, executor_is_connected
from common.state import machstate


class LimitTriggerRepeatController(QObject):
    """
    限位触发测试：先 $H 回零，再以 F50 分别触发各轴两侧硬限位，
    每侧重复 N 次，判定同侧坐标极差 ≤ 0.01mm。
    """

    progress = Signal(str)
    finished = Signal(dict)

    FEED_APPROACH = 1500
    FEED_LIMIT = 50
    HOMING_TIMEOUT_MS = 120_000
    APPROACH_TIMEOUT_MS = 90_000
    UNLOCK_TIMEOUT_MS = 15_000
    READY_STABLE_MS = 400
    POLL_MS = 100
    RETRACT_FEED = 1500

    DEFAULT_REPEAT = 100
    TOLERANCE_MM = 0.01

    AXIS_ORDER = ("X", "Y", "Z")
    AXIS_SOFT = {
        "X": {"pos": 2.0, "neg": -240.0, "mid": -100.0, "overshoot": 20.0},
        "Y": {"pos": 2.0, "neg": -206.0, "mid": -100.0, "overshoot": 20.0},
        "Z": {"pos": 2.0, "neg": -127.0, "mid": -60.0, "overshoot": 20.0},
    }

    def __init__(self, executor: CommandExecutor):
        """初始化限位触发状态机、采样缓冲与超时参数。"""
        super().__init__()
        self.executor = executor
        self.running = False
        self.phase = "idle"
        self._stage = "idle"
        self._axes: list[str] = list(self.AXIS_ORDER)
        self._axis_index = 0
        self._side = "pos"
        self._repeat_total = self.DEFAULT_REPEAT
        self._hit_index = 0
        self._was_alarm1 = False
        self._wait_ready_since = 0.0
        self._stage_deadline = 0.0
        self._homing_busy_seen = False
        self._saved_auto_unlock = False
        self._samples: dict[str, dict[str, list[float]]] = {}
        self._tolerance = self.TOLERANCE_MM

    def start(
        self,
        axes: list[str] | None = None,
        repeat_count: int | None = None,
        tolerance_mm: float | None = None,
    ):
        """校验连接与轴选择后回零，再按轴两侧循环触发限位。"""
        if self.running:
            self.progress.emit("限位触发测试正在进行中")
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("限位触发：请先连接设备")
            return

        selected: list[str] = []
        # None = 默认全轴；显式 [] = 未选（由 UI 拦截），不可当成全轴
        if axes is None:
            wanted = set(self.AXIS_ORDER)
        else:
            wanted = {a.strip().upper() for a in axes}
        for axis in self.AXIS_ORDER:
            if axis in wanted and axis not in selected:
                selected.append(axis)
        if not selected:
            self.progress.emit("限位触发：请至少选择一根轴（X/Y/Z）")
            return

        count = self.DEFAULT_REPEAT if repeat_count is None else int(repeat_count)
        if count < 1:
            self.progress.emit("限位触发：重复次数至少为 1")
            return

        self._axes = selected
        self._repeat_total = count
        self._tolerance = (
            self.TOLERANCE_MM if tolerance_mm is None else float(tolerance_mm)
        )
        self._samples = {
            axis: {"pos": [], "neg": []} for axis in selected
        }
        self._axis_index = 0
        self._side = "pos"
        self._hit_index = 0
        self._was_alarm1 = False
        self._wait_ready_since = 0.0
        self.running = True
        self._saved_auto_unlock = bool(self.executor.auto_unlock_enabled)
        self.executor.auto_unlock_enabled = True
        self.executor.clear()

        names = "/".join(self._axes)
        self.progress.emit(
            f"开始限位触发测试：{names}，每侧 {self._repeat_total} 次，"
            f"F{self.FEED_LIMIT}，极差 ≤ {self._tolerance:.3f} mm"
        )
        self.phase = "homing"
        self._stage = "send_home"
        self._homing_busy_seen = False
        self._wait_ready_since = 0.0
        self._send("$X")
        self._send("$H")
        self._arm_deadline(self.HOMING_TIMEOUT_MS)
        QTimer.singleShot(self.POLL_MS, self._tick)

    def stop(self):
        """停止测试、急停解锁，并向套件回报 STOPPED。"""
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
        self.progress.emit("限位触发测试已停止")
        # 与其它控制器一致：停止也回报结果，否则套件会等到超时
        self.finished.emit(
            {
                "axes": list(self.axes),
                "repeat_total": self.repeat_count,
                "result": "STOPPED",
                "detail": "用户停止",
            }
        )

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

    def _mpos(self, axis: str) -> float:
        """读取指定轴当前机械坐标。"""
        return {
            "X": machstate.mpos_x,
            "Y": machstate.mpos_y,
            "Z": machstate.mpos_z,
        }[axis]

    def _is_alarm1(self) -> bool:
        """当前是否为硬限位 Alarm:1。"""
        return (
            machstate.idle_status.strip().lower() == "alarm"
            and int(machstate.alarm_code or 0) == 1
        )

    def _is_ready(self) -> bool:
        """设备是否处于 Ready。"""
        return machstate.idle_status.strip().lower() == "ready"

    def _abort(self, reason: str):
        """失败收尾：恢复自动解锁并回报 NG 结果。"""
        self.progress.emit(f"限位触发失败：{reason}")
        self.running = False
        self.phase = "idle"
        self._stage = "idle"
        self.executor.auto_unlock_enabled = self._saved_auto_unlock
        self.finished.emit(self._build_result(ok=False, detail=reason))

    def _axis(self) -> str:
        """返回当前正在测试的轴名。"""
        return self._axes[self._axis_index]

    def _tick(self):
        """轮询超时与阶段，分发回零/轴测/收尾。"""
        if not self.running:
            return
        if time.time() > self._stage_deadline and self._stage not in (
            "idle",
            "done",
        ):
            self._abort(f"超时（phase={self.phase}, stage={self._stage}）")
            return

        if self.phase == "homing":
            self._tick_homing()
        elif self.phase == "axis":
            self._tick_axis()
        elif self.phase == "finish":
            self._emit_finish()
            return

        if self.running:
            QTimer.singleShot(self.POLL_MS, self._tick)

    def _tick_homing(self):
        # $H 已发出即进入等待，避免 gRPC 下状态一直 Ready 时卡在 send_home
        """等待 $H 真正忙过再回到 Ready，然后进入轴测。"""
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
            if self._wait_ready_since <= 0:
                self._wait_ready_since = time.time()
            elif (
                time.time() - self._wait_ready_since
                >= self.READY_STABLE_MS / 1000.0
            ):
                self.progress.emit("回零完成，开始限位触发")
                self._wait_ready_since = 0.0
                self.phase = "axis"
                self._axis_index = 0
                self._begin_axis()

    def _begin_axis(self):
        """开始一根轴：Z 先让刀，其余直接测正向。"""
        axis = self._axis()
        self._side = "pos"
        self._hit_index = 0
        self._was_alarm1 = False
        self.progress.emit(f"===== 测试 {axis} 轴 =====")
        if axis == "Z":
            self._stage = "prep_z"
            self._wait_ready_since = 0.0
            self._send("G53 G90 G0 X-200")
            self._arm_deadline(self.APPROACH_TIMEOUT_MS)
            return
        self._start_side("pos")

    def _start_side(self, side: str):
        """重置该侧计数并先逼近软限位附近。"""
        self._side = side
        self._hit_index = 0
        self.progress.emit(
            f"{self._axis()} 轴 {side} 侧：计划触发 {self._repeat_total} 次"
        )
        self._approach_soft()

    def _approach_soft(self):
        """以较快进给走到该侧软限位目标。"""
        axis = self._axis()
        soft = self.AXIS_SOFT[axis]
        target = soft["pos"] if self._side == "pos" else soft["neg"]
        self._stage = "soft_approach"
        self._was_alarm1 = False
        self._wait_ready_since = 0.0
        self._send(f"G53 G90 G1 {axis}{target:g} F{self.FEED_APPROACH}")
        self._arm_deadline(self.APPROACH_TIMEOUT_MS)

    def _tick_axis(self):
        """按阶段处理让刀、逼近、超程、解锁与回退。"""
        stage = self._stage
        if stage == "prep_z":
            if self._is_ready():
                if self._wait_ready_since <= 0:
                    self._wait_ready_since = time.time()
                elif (
                    time.time() - self._wait_ready_since
                    >= self.READY_STABLE_MS / 1000.0
                ):
                    self._wait_ready_since = 0.0
                    self._start_side("pos")
            else:
                self._wait_ready_since = 0.0
            return

        if stage == "soft_approach":
            if self._is_alarm1():
                self._on_limit_hit()
                return
            if self._is_ready():
                if self._wait_ready_since <= 0:
                    self._wait_ready_since = time.time()
                elif (
                    time.time() - self._wait_ready_since
                    >= self.READY_STABLE_MS / 1000.0
                ):
                    self._wait_ready_since = 0.0
                    self._start_overshoot()
            else:
                self._wait_ready_since = 0.0
            return

        if stage == "overshoot":
            alarm1 = self._is_alarm1()
            if alarm1 and not self._was_alarm1:
                self._on_limit_hit()
            self._was_alarm1 = alarm1
            return

        if stage == "unlock_wait":
            if self._is_ready():
                if self._wait_ready_since <= 0:
                    self._wait_ready_since = time.time()
                elif (
                    time.time() - self._wait_ready_since
                    >= self.READY_STABLE_MS / 1000.0
                ):
                    self._wait_ready_since = 0.0
                    self._after_unlock()
            else:
                self._wait_ready_since = 0.0
            return

        if stage == "retract":
            if self._is_ready():
                if self._wait_ready_since <= 0:
                    self._wait_ready_since = time.time()
                elif (
                    time.time() - self._wait_ready_since
                    >= self.READY_STABLE_MS / 1000.0
                ):
                    self._wait_ready_since = 0.0
                    self._after_retract()
            else:
                self._wait_ready_since = 0.0

    def _start_overshoot(self):
        """以 F50 小超程去触发硬限位。"""
        axis = self._axis()
        soft = self.AXIS_SOFT[axis]
        delta = soft["overshoot"] if self._side == "pos" else -soft["overshoot"]
        self._stage = "overshoot"
        self._was_alarm1 = self._is_alarm1()
        self._send(f"G21 G91 G1 {axis}{delta:g} F{self.FEED_LIMIT}")
        self._arm_deadline(self.APPROACH_TIMEOUT_MS)
        self.progress.emit(
            f"{axis} {self._side} 第 {self._hit_index + 1}/{self._repeat_total} "
            f"次：F{self.FEED_LIMIT} 触发限位"
        )

    def _on_limit_hit(self):
        """记录触发坐标后发 $X 等待解锁。"""
        axis = self._axis()
        pos = self._mpos(axis)
        self._samples[axis][self._side].append(pos)
        self._hit_index += 1
        self.progress.emit(
            f"{axis} {self._side} 第 {self._hit_index}/{self._repeat_total} "
            f"次触发：MPos={pos:.4f} mm"
        )
        self._stage = "unlock_wait"
        self._wait_ready_since = 0.0
        self._arm_deadline(self.UNLOCK_TIMEOUT_MS)
        self._send("$X")

    def _after_unlock(self):
        """解锁后回到该轴行程中点。"""
        axis = self._axis()
        mid = self.AXIS_SOFT[axis]["mid"]
        self._stage = "retract"
        self._wait_ready_since = 0.0
        self._send(f"G53 G90 G1 {axis}{mid:g} F{self.RETRACT_FEED}")
        self._arm_deadline(self.APPROACH_TIMEOUT_MS)

    def _after_retract(self):
        """次数未满则再逼近，两侧完成后收轴。"""
        if self._hit_index < self._repeat_total:
            self._approach_soft()
            return
        if self._side == "pos":
            self._start_side("neg")
            return
        self._finish_axis()

    def _finish_axis(self):
        """核算该轴两侧极差，再进入下一轴或收尾。"""
        axis = self._axis()
        for side in ("pos", "neg"):
            samples = self._samples[axis][side]
            if len(samples) < self._repeat_total:
                self._abort(
                    f"{axis} {side} 触发次数不足："
                    f"{len(samples)}/{self._repeat_total}"
                )
                return
            span = max(samples) - min(samples)
            status = "OK" if span <= self._tolerance else "NG"
            self.progress.emit(
                f"{axis} {side} 极差={span:.4f} mm"
                f"（要求 ≤ {self._tolerance:.3f}），{status}"
            )
        self._axis_index += 1
        if self._axis_index >= len(self._axes):
            self.phase = "finish"
            self._stage = "done"
            return
        self._begin_axis()

    def _span(self, samples: list[float]) -> float | None:
        """计算样本极差，空列表返回 None。"""
        if not samples:
            return None
        return max(samples) - min(samples)

    def _build_result(self, ok: bool, detail: str = "") -> dict:
        """汇总各轴样本、极差与 OK/NG。"""
        spans: dict[str, dict[str, float | None]] = {}
        side_ok: dict[str, dict[str, bool]] = {}
        for axis in self._axes:
            spans[axis] = {}
            side_ok[axis] = {}
            for side in ("pos", "neg"):
                samples = self._samples.get(axis, {}).get(side) or []
                span = self._span(samples)
                spans[axis][side] = span
                side_ok[axis][side] = (
                    span is not None
                    and len(samples) >= self._repeat_total
                    and span <= self._tolerance
                )
        all_ok = (
            ok
            and bool(self._axes)
            and all(
                side_ok[a][s]
                for a in self._axes
                for s in ("pos", "neg")
            )
        )
        return {
            "axes": list(self._axes),
            "repeat_total": self._repeat_total,
            "tolerance_mm": self._tolerance,
            "samples": {
                a: {s: list(vals) for s, vals in sides.items()}
                for a, sides in self._samples.items()
            },
            "spans": spans,
            "side_ok": side_ok,
            "result": "OK" if all_ok else "NG",
            "detail": detail,
        }

    def _emit_finish(self):
        """恢复自动解锁并发送完成结果。"""
        self.running = False
        self.phase = "idle"
        self._stage = "idle"
        self.executor.auto_unlock_enabled = self._saved_auto_unlock
        result = self._build_result(ok=True)
        self.progress.emit(
            f"限位触发测试完成：结果 {result['result']}，"
            f"极差要求 ≤ {self._tolerance:.3f} mm"
        )
        for axis in self._axes:
            for side in ("pos", "neg"):
                span = result["spans"][axis][side]
                status = "OK" if result["side_ok"][axis][side] else "NG"
                span_text = "—" if span is None else f"{span:.4f}"
                self.progress.emit(f"{axis} {side} 极差={span_text} mm，{status}")
        self.finished.emit(result)
