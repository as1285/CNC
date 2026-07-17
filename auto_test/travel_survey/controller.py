from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal

from auto_test.common.port import CommandExecutorPort as TravelSurveyPort
from auto_test.common.state import machstate
from auto_test.travel_survey.port import port_is_connected


class TravelSurveyController(QObject):
    """
    行程摸底：先 $H 回零，再以 F50 分别触发各轴两侧硬限位，
    用 alarm:1 时刻 MPos 计算最大行程并判定。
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

    AXIS_ORDER = ("X", "Y", "Z")
    AXIS_SOFT = {
        "X": {"pos": 2.0, "neg": -240.0, "mid": -100.0, "overshoot": 20.0},
        "Y": {"pos": 2.0, "neg": -206.0, "mid": -100.0, "overshoot": 20.0},
        "Z": {"pos": 2.0, "neg": -127.0, "mid": -60.0, "overshoot": 20.0},
    }
    # X ≥ 238；Y > 200；Z > 123
    CRITERIA = {
        "X": ("ge", 238.0),
        "Y": ("gt", 200.0),
        "Z": ("gt", 123.0),
    }

    def __init__(self, executor: TravelSurveyPort):
        super().__init__()
        self.executor = executor
        self.running = False
        self.phase = "idle"
        self._axis_index = 0
        self._side = "pos"
        self._stage = "idle"
        self._was_alarm1 = False
        self._wait_ready_since = 0.0
        self._stage_deadline = 0.0
        self._limits: dict[str, dict[str, float | None]] = {}
        self._travels: dict[str, float | None] = {}
        self._saved_auto_unlock = False
        self._axes: list[str] = list(self.AXIS_ORDER)
        self._repeat_total = 1
        self._repeat_index = 0
        self._samples: dict[str, list[float]] = {}
        self._round_limits: list[dict[str, dict[str, float | None]]] = []

    def start(self, axes: list[str] | None = None, repeat_count: int | None = None):
        if self.running:
            self.progress.emit("行程摸底测试正在进行中")
            return
        if not port_is_connected(self.executor):
            self.progress.emit("行程摸底：请先连接设备")
            return

        selected: list[str] = []
        for axis in self.AXIS_ORDER:
            name = (axis or "").strip().upper()
            if name in self.AXIS_ORDER and name in {
                a.strip().upper() for a in (axes or self.AXIS_ORDER)
            }:
                if name not in selected:
                    selected.append(name)
        if not selected:
            self.progress.emit("行程摸底：请至少选择一根轴（X/Y/Z）")
            return

        count = 1 if repeat_count is None else int(repeat_count)
        if count < 1:
            self.progress.emit("行程摸底：测试次数至少为 1")
            return

        self._axes = selected
        self._repeat_total = count
        self._repeat_index = 0
        self._samples = {axis: [] for axis in selected}
        self._round_limits = []
        self.running = True
        self._saved_auto_unlock = bool(self.executor.auto_unlock_enabled)
        self.executor.auto_unlock_enabled = True
        self.executor.clear()

        names = "/".join(self._axes)
        self.progress.emit(
            f"开始行程摸底：共 {self._repeat_total} 次，"
            f"每次先回零，再以 F50 分别触发 {names} 两侧限位，最后取平均值"
        )
        self._start_next_round()

    def _start_next_round(self):
        if not self.running:
            return
        if self._repeat_index >= self._repeat_total:
            self.phase = "finish"
            self._stage = "done"
            QTimer.singleShot(self.POLL_MS, self._tick)
            return

        self._repeat_index += 1
        self._axis_index = 0
        self._side = "pos"
        self._was_alarm1 = False
        self._wait_ready_since = 0.0
        self._limits = {axis: {"pos": None, "neg": None} for axis in self._axes}
        self._travels = {axis: None for axis in self._axes}
        self.phase = "homing"
        self._stage = "send_home"
        self.progress.emit(
            f"===== 第 {self._repeat_index}/{self._repeat_total} 次测试：回零 ====="
        )
        self._send("$H")
        self._arm_deadline(self.HOMING_TIMEOUT_MS)
        QTimer.singleShot(self.POLL_MS, self._tick)

    def stop(self):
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
        self.progress.emit("行程摸底测试已停止")

    def _client(self):
        return None if self.executor is None else self.executor.client

    def _send(self, cmd: str):
        client = self._client()
        if client is None:
            self._abort("连接已断开")
            return
        self.progress.emit(f"发送：{cmd}")
        client.send_text(cmd)

    def _arm_deadline(self, timeout_ms: int):
        self._stage_deadline = time.time() + timeout_ms / 1000.0

    def _mpos(self, axis: str) -> float:
        return {
            "X": machstate.mpos_x,
            "Y": machstate.mpos_y,
            "Z": machstate.mpos_z,
        }[axis]

    def _is_alarm1(self) -> bool:
        return (
            machstate.idle_status.strip().lower() == "alarm"
            and int(machstate.alarm_code or 0) == 1
        )

    def _is_ready(self) -> bool:
        return machstate.idle_status.strip().lower() == "ready"

    def _abort(self, reason: str):
        self.progress.emit(f"行程摸底失败：{reason}")
        self.running = False
        self.phase = "idle"
        self._stage = "idle"
        self.executor.auto_unlock_enabled = self._saved_auto_unlock
        self.finished.emit(self._build_result(ok=False, detail=reason))

    def _axis(self) -> str:
        return self._axes[self._axis_index]

    def _tick(self):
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
        elif self.phase == "between_rounds":
            return

        if self.running:
            QTimer.singleShot(self.POLL_MS, self._tick)

    def _tick_homing(self):
        if self._stage == "send_home":
            if not self._is_ready():
                self._stage = "wait_home_done"
            return

        if self._stage == "wait_home_done":
            if self._is_ready():
                if self._wait_ready_since <= 0:
                    self._wait_ready_since = time.time()
                elif (
                    time.time() - self._wait_ready_since
                    >= self.READY_STABLE_MS / 1000.0
                ):
                    self.progress.emit(
                        f"第 {self._repeat_index}/{self._repeat_total} 次回零完成，开始测行程"
                    )
                    self._wait_ready_since = 0.0
                    self.phase = "axis"
                    self._axis_index = 0
                    self._begin_axis()
            else:
                self._wait_ready_since = 0.0

    def _begin_axis(self):
        axis = self._axis()
        self._side = "pos"
        self._was_alarm1 = False
        self.progress.emit(f"===== 测量 {axis} 轴行程 =====")
        if axis == "Z":
            self._stage = "prep_z"
            self._wait_ready_since = 0.0
            self._send("G53 G90 G0 X-200")
            self._arm_deadline(self.APPROACH_TIMEOUT_MS)
            return
        self._start_side("pos")

    def _start_side(self, side: str):
        axis = self._axis()
        soft = self.AXIS_SOFT[axis]
        self._side = side
        self._was_alarm1 = False
        target = soft["pos"] if side == "pos" else soft["neg"]
        self._stage = "soft_approach"
        self._send(f"G53 G90 G1 {axis}{target:g} F{self.FEED_APPROACH}")
        self._arm_deadline(self.APPROACH_TIMEOUT_MS)
        self._wait_ready_since = 0.0

    def _tick_axis(self):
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
                    if self._side == "pos":
                        self._start_side("neg")
                    else:
                        self._finish_axis()
            else:
                self._wait_ready_since = 0.0

    def _start_overshoot(self):
        axis = self._axis()
        soft = self.AXIS_SOFT[axis]
        delta = soft["overshoot"] if self._side == "pos" else -soft["overshoot"]
        self._stage = "overshoot"
        self._was_alarm1 = self._is_alarm1()
        self._send(f"G21 G91 G1 {axis}{delta:g} F{self.FEED_LIMIT}")
        self._arm_deadline(self.APPROACH_TIMEOUT_MS)
        self.progress.emit(
            f"{axis} 轴 {self._side} 侧以 F{self.FEED_LIMIT} 触发限位"
        )

    def _on_limit_hit(self):
        axis = self._axis()
        pos = self._mpos(axis)
        self._limits[axis][self._side] = pos
        self.progress.emit(
            f"{axis} 轴 {self._side} 侧限位触发：MPos={pos:.4f} mm"
        )
        self._stage = "unlock_wait"
        self._wait_ready_since = 0.0
        self._arm_deadline(self.UNLOCK_TIMEOUT_MS)
        self._send("$X")

    def _after_unlock(self):
        axis = self._axis()
        mid = self.AXIS_SOFT[axis]["mid"]
        self._stage = "retract"
        self._wait_ready_since = 0.0
        self._send(f"G53 G90 G1 {axis}{mid:g} F{self.RETRACT_FEED}")
        self._arm_deadline(self.APPROACH_TIMEOUT_MS)
        self.progress.emit(f"{axis} 轴回中：G53 {axis}{mid:g}")

    def _finish_axis(self):
        axis = self._axis()
        pos = self._limits[axis]["pos"]
        neg = self._limits[axis]["neg"]
        if pos is None or neg is None:
            self._abort(f"{axis} 轴两侧限位未齐全：pos={pos}, neg={neg}")
            return
        travel = abs(float(pos) - float(neg))
        self._travels[axis] = travel
        self.progress.emit(
            f"第 {self._repeat_index}/{self._repeat_total} 次 "
            f"{axis} 轴最大行程 = |{pos:.4f} - {neg:.4f}| = {travel:.4f} mm"
        )
        self._axis_index += 1
        if self._axis_index >= len(self._axes):
            self._finish_round()
            return
        self._begin_axis()

    def _finish_round(self):
        for axis in self._axes:
            travel = self._travels.get(axis)
            if travel is not None:
                self._samples[axis].append(float(travel))
        self._round_limits.append(
            {axis: dict(sides) for axis, sides in self._limits.items()}
        )
        self.progress.emit(
            f"第 {self._repeat_index}/{self._repeat_total} 次测试完成"
        )
        if self._repeat_index >= self._repeat_total:
            self.phase = "finish"
            self._stage = "done"
            return
        self.phase = "between_rounds"
        self._stage = "idle"
        QTimer.singleShot(500, self._start_next_round)

    def _criteria_ok(self, axis: str, travel: float) -> bool:
        op, limit = self.CRITERIA[axis]
        if op == "ge":
            return travel >= limit
        return travel > limit

    def _criteria_text(self, axis: str) -> str:
        op, limit = self.CRITERIA[axis]
        return f">={limit:g}" if op == "ge" else f">{limit:g}"

    def _average_travels(self) -> dict[str, float | None]:
        averages: dict[str, float | None] = {}
        for axis in self._axes:
            samples = self._samples.get(axis) or []
            if samples:
                averages[axis] = sum(samples) / len(samples)
            else:
                averages[axis] = None
        return averages

    def _build_result(self, ok: bool, detail: str = "") -> dict:
        averages = self._average_travels()
        axis_ok = {}
        for axis in self._axes:
            travel = averages.get(axis)
            if travel is None:
                axis_ok[axis] = False
            else:
                axis_ok[axis] = self._criteria_ok(axis, float(travel))
        all_ok = ok and bool(self._axes) and all(axis_ok.values())
        last_limits = self._round_limits[-1] if self._round_limits else {
            axis: dict(sides) for axis, sides in self._limits.items()
        }
        return {
            "axes": list(self._axes),
            "repeat_total": self._repeat_total,
            "repeat_done": self._repeat_index,
            "samples": {a: list(vals) for a, vals in self._samples.items()},
            "travels": averages,
            "limits": last_limits,
            "axis_ok": axis_ok,
            "criteria": {a: self._criteria_text(a) for a in self._axes},
            "result": "OK" if all_ok else "NG",
            "detail": detail,
        }

    def _emit_finish(self):
        self.running = False
        self.phase = "idle"
        self._stage = "idle"
        self.executor.auto_unlock_enabled = self._saved_auto_unlock
        result = self._build_result(ok=True)
        self.progress.emit(
            f"行程摸底完成：共 {result['repeat_done']}/{result['repeat_total']} 次，取平均值"
        )
        for axis in self._axes:
            samples = result["samples"].get(axis) or []
            travel = result["travels"].get(axis)
            need = self._criteria_text(axis)
            status = "OK" if result["axis_ok"].get(axis) else "NG"
            sample_text = ",".join(f"{v:.4f}" for v in samples) if samples else "—"
            avg_text = "—" if travel is None else f"{float(travel):.4f}"
            self.progress.emit(
                f"{axis} 各次={sample_text}；平均={avg_text} mm，要求 {need}，{status}"
            )
        self.progress.emit(f"行程摸底结果：{result['result']}")
        self.finished.emit(result)
