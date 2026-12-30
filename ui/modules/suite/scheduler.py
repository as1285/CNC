"""套件队列调度：一次跑一项，管超时、启动宽限、跳过、失败即停和停止。

不碰任何界面控件，通过信号把进展交给页面。控制器遵守 ``suite_runners`` 的协议：
``start(**kw)`` / ``stop()`` / ``running`` / ``finished(dict)``。

跳过或超时的控制器不会马上退出：后台线程可能还在收尾，之后才发出 finished。
所以被放弃的控制器先记进 ``_retiring``，等它停稳了才跑下一项。这段时间里它发来的
finished 会被丢掉，不会算到下一项头上，两项也不会同时给机床发指令。
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from ui.modules.suite.results import FAIL, STOPPED, StepRecord, classify, result_text

# 结束原因
END_DONE = "done"
END_FAIL_FAST = "fail_fast"
END_STOPPED = "stopped"
END_DISCONNECTED = "disconnected"


@dataclass(frozen=True)
class SuiteStep:
    """队列里的一步。开始时就定好参数，运行中改界面不影响它。"""

    round: int
    name: str
    kw: dict = field(default_factory=dict)
    timeout_sec: float = 600.0
    pause_poll: bool = False


@dataclass
class _Retiring:
    """已放弃、还没停稳的控制器。"""

    ctrl: object
    since: float
    idle_since: float | None = None


class SuiteScheduler(QObject):
    """按队列串行驱动控制器。"""

    # 启动后若控制器既未置 running 也未回报结果，视为前置条件不满足
    START_GRACE_MS = 2500
    STEP_GAP_MS = 200
    RETIRE_POLL_MS = 100
    # 停稳判定：running 清掉之后再等一会儿，让迟到的 finished 先到
    RETIRE_SETTLE_SEC = 0.5
    # 一直停不下来时的等待上限
    RETIRE_LIMIT_SEC = 15.0

    step_started = Signal(object)  # SuiteStep
    step_finished = Signal(object, object)  # StepRecord, 控制器原始载荷
    finished = Signal(str)  # 结束原因 END_*

    def __init__(self, *, log: Callable[[str], None], set_polling: Callable[[bool], None], parent=None):
        """``log`` 写一行日志；``set_polling`` 开关页面的 ? 状态轮询。"""
        super().__init__(parent)
        self._log = log
        self._set_polling = set_polling
        self.controllers: dict[str, object] = {}
        self.active = False
        self.steps: list[SuiteStep] = []
        self.index = -1
        self.rounds = 1
        self.fail_fast = True
        self.history: list[StepRecord] = []
        # 每次开始 +1，旧的定时器按代号作废
        self._gen = 0
        self._ctrl = None
        self._step_started_at = 0.0
        self._started_at = 0.0
        self._elapsed = 0.0
        self._retiring: dict[str, _Retiring] = {}
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(self._on_timeout)

    # ---- 接线 ----
    def register(self, name: str, ctrl) -> None:
        """登记控制器。finished 一律排队回主线程，并带上项名。"""
        self.controllers[name] = ctrl
        relay = _FinishedRelay(self, name)
        ctrl.finished.connect(relay.deliver, Qt.ConnectionType.QueuedConnection)

    # ---- 状态 ----
    @property
    def current(self) -> SuiteStep | None:
        """正在跑（或刚跑完、下一项还没开始）的一步。"""
        return self.steps[self.index] if 0 <= self.index < len(self.steps) else None

    @property
    def elapsed_sec(self) -> float:
        """本次运行总耗时；结束后冻结。"""
        return time.monotonic() - self._started_at if self.active else self._elapsed

    def running_controllers(self) -> list[str]:
        """仍在运行态的控制器名。"""
        return [n for n, c in self.controllers.items() if getattr(c, "running", False)]

    # ---- 操作 ----
    def start(self, steps: list[SuiteStep], *, rounds: int = 1, fail_fast: bool = True) -> None:
        """开始一轮队列。"""
        if self.active or not steps:
            return
        self._gen += 1
        self.steps = list(steps)
        self.rounds = rounds
        self.fail_fast = fail_fast
        self.history = []
        self.index = -1
        self._ctrl = None
        self._started_at = time.monotonic()
        self.active = True
        self._begin_next()

    def skip_current(self) -> None:
        """放弃当前项，接着跑后面的；不触发失败即停。"""
        if not self.active or self._ctrl is None:
            return
        self._log(f"\n>> 用户跳过当前项: {self.current.name}")
        self._abandon_current()
        self._complete({"result": "SKIP:用户跳过"})

    def stop(self) -> None:
        """用户停止整轮。"""
        self._abort("\n!!! 用户停止测试 !!!", "STOPPED", END_STOPPED)

    def disconnect_stop(self) -> None:
        """连接断开：没在跑也要停掉残留控制器，但不产生汇总。"""
        if not self.active:
            self.halt_controllers()
            return
        self._abort("\n!!! 连接断开，停止一键自动化 !!!", "FAIL: 连接断开", END_DISCONNECTED)

    def shutdown(self) -> None:
        """页面关闭：不发任何信号，直接停。"""
        self.active = False
        self._gen += 1
        self._timeout.stop()
        self.halt_controllers()

    def halt_controllers(self) -> None:
        """停轮询，并停掉所有还在跑的控制器。"""
        self._set_polling(False)
        for name in self.running_controllers():
            self._retire(name)

    # ---- 内部 ----
    def _later(self, ms: int, fn: Callable[[], None]) -> None:
        """延迟执行；期间套件结束或重开则作废。"""
        gen = self._gen

        def run() -> None:
            """代号没变才执行。"""
            if self.active and gen == self._gen:
                fn()

        QTimer.singleShot(ms, self, run)

    def _retire(self, name: str) -> None:
        """停掉控制器并记为待停稳。"""
        ctrl = self.controllers[name]
        self._retiring[name] = _Retiring(ctrl, time.monotonic())
        try:
            ctrl.stop()
        except Exception as e:
            self._log(f"   停止 {name} 出错: {e}")

    def _abandon_current(self) -> None:
        """停掉当前控制器。"""
        if getattr(self._ctrl, "running", False):
            self._retire(self.current.name)

    def _still_retiring(self) -> bool:
        """是否还有控制器没停稳；超过上限的不再等。"""
        now = time.monotonic()
        for name, item in list(self._retiring.items()):
            if getattr(item.ctrl, "running", False):
                item.idle_since = None
                if now - item.since < self.RETIRE_LIMIT_SEC:
                    continue
                self._log(f"   [警告] {name} 超过 {self.RETIRE_LIMIT_SEC:.0f}s 仍未停下，不再等待")
            else:
                if item.idle_since is None:
                    item.idle_since = now
                if now - item.idle_since < self.RETIRE_SETTLE_SEC:
                    continue
            del self._retiring[name]
        return bool(self._retiring)

    def _begin_next(self) -> None:
        """上一项停稳后，取下一步启动。"""
        if not self.active or self._ctrl is not None:
            return
        if self._still_retiring():
            self._later(self.RETIRE_POLL_MS, self._begin_next)
            return
        self.index += 1
        step = self.current
        if step is None:
            self._end(END_DONE)
            return
        lap = f"第 {step.round}/{self.rounds} 次 — " if self.rounds > 1 else ""
        self._log(f"\n>>> [{self.index + 1}/{len(self.steps)}] {lap}正在执行: {step.name}")
        self._step_started_at = time.monotonic()
        ctrl = self.controllers.get(step.name)
        self._ctrl = ctrl
        self.step_started.emit(step)
        if ctrl is None:
            self._complete({"result": "FAIL: 未接线，找不到控制器"})
            return
        if getattr(ctrl, "running", False):
            # 上次的线程一直没退出，再 start 会被忽略，结果也不可信
            self._complete({"result": "FAIL: 上一次运行仍未退出"})
            return
        self._timeout.start(int(step.timeout_sec * 1000))
        self._set_polling(not step.pause_poll)
        if step.pause_poll:
            self._log("   （已暂停状态轮询，避免抢长回包）")
        try:
            ctrl.start(**step.kw)
        except Exception as e:
            self._log(f"   启动失败: {e}，参数: {step.kw}")
            self._abandon_current()
            self._complete({"result": f"FAIL: {e}"})
            return
        index = self.index
        self._later(self.START_GRACE_MS, lambda: self._check_started(index))

    def _check_started(self, index: int) -> None:
        """宽限期后控制器仍没进入运行态，也没回报结果，记为跳过。"""
        if self.index != index or self._ctrl is None or getattr(self._ctrl, "running", False):
            return
        self._log(
            f"   跳过: {self.current.name} 未进入运行态（前置条件不满足，如未选轴/未连接/无该外设）"
        )
        self._complete({"result": "SKIP:未启动"})

    def _on_timeout(self) -> None:
        """当前项超过卡死上限。"""
        if not self.active or self._ctrl is None:
            return
        step = self.current
        self._log(f"!!! 超时: {step.name}（上限 {step.timeout_sec:.0f}s）")
        self._abandon_current()
        self._complete({"result": "TIMEOUT"})

    def on_controller_finished(self, name: str, payload) -> None:
        """控制器回报结束。只认当前项；已放弃的、已结束的一律丢掉。"""
        if name in self._retiring:
            return
        if not self.active or self._ctrl is None or self.current.name != name:
            return
        self._complete(payload)

    def _record(self, payload) -> StepRecord:
        """登记当前步的结果并通知页面。"""
        step = self.current
        self._timeout.stop()
        self._ctrl = None
        record = StepRecord(
            step.round, step.name, result_text(payload), time.monotonic() - self._step_started_at
        )
        self.history.append(record)
        self._log(
            f"<<< [{self.index + 1}/{len(self.steps)}] 完成: {record.name}"
            f" -> {record.result} ({record.elapsed:.1f}s)"
        )
        self.step_finished.emit(record, payload)
        return record

    def _complete(self, payload) -> None:
        """当前步结束：失败即停，否则排下一步。"""
        record = self._record(payload)
        # 跳过（用户跳过、没有该外设）不算失败；没人要求却自己停下的按失败处理
        if self.fail_fast and classify(record.result) in (FAIL, STOPPED):
            self._log(f"!!! 失败即停：中止后续项（{record.name} -> {record.result}）")
            self.halt_controllers()
            self._end(END_FAIL_FAST)
            return
        self._later(self.STEP_GAP_MS, self._begin_next)

    def _abort(self, message: str, result: str, reason: str) -> None:
        """中途结束：给当前项记一笔，再停掉全部控制器。"""
        if not self.active:
            return
        self._log(message)
        self.halt_controllers()
        if self._ctrl is not None:
            self._record({"result": result})
        self._end(reason)

    def _end(self, reason: str) -> None:
        """收尾并通知页面。"""
        self._elapsed = time.monotonic() - self._started_at
        self.active = False
        self._ctrl = None
        self._timeout.stop()
        self._set_polling(False)
        self.finished.emit(reason)


class _FinishedRelay(QObject):
    """给 finished 信号补上项名。做成 QObject 才能排队回到主线程。"""

    def __init__(self, scheduler: SuiteScheduler, name: str):
        """归调度器所有。"""
        super().__init__(scheduler)
        self._scheduler = scheduler
        self._name = name

    def deliver(self, payload) -> None:
        """转给调度器。"""
        self._scheduler.on_controller_finished(self._name, payload)
