from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal, QTimer

from common.executor import CommandExecutor, executor_is_connected
from common.state import get_ms_bit, machstate
import random
import re
import time


# 主轴探针校准换边时的机械间距；工件零点不使用这个常数，而用 $33/$34/$35。
PROBE_LEFT_OFFSET_X = 56.0
# 协议表默认：探针相对主轴的偏移。固件 $$ 读到后以实测值为准。
DEFAULT_PROBE_SPINDLE_OFFSET = (-55.0, 0.0, -54.0)


def remember_probe_spindle_offsets(values: dict | None) -> None:
    """从 $$ 的 $33/$34/$35 记下探针相对主轴的偏移。"""
    if not values:
        return
    for num, attr in (
        (33, "probe_offset_x"),
        (34, "probe_offset_y"),
        (35, "probe_offset_z"),
    ):
        if num not in values:
            continue
        try:
            setattr(machstate, attr, float(values[num]))
        except (TypeError, ValueError):
            continue


def probe_spindle_offsets() -> tuple[float, float, float]:
    """当前探针主轴偏移 ($33, $34, $35)；没读到时用协议表默认。"""
    out: list[float] = []
    for attr, default in zip(
        ("probe_offset_x", "probe_offset_y", "probe_offset_z"),
        DEFAULT_PROBE_SPINDLE_OFFSET,
    ):
        raw = getattr(machstate, attr, None)
        if raw is None:
            out.append(float(default))
            continue
        try:
            out.append(float(raw))
        except (TypeError, ValueError):
            out.append(float(default))
    return out[0], out[1], out[2]


def spindle_mpos_from_probe_center(
    cx: float,
    cy: float,
    cz: float,
    offsets: tuple[float, float, float] | None = None,
) -> tuple[float, float, float]:
    """探针测得的几何中心加上 $33/$34/$35，得到主轴对准该点的机床坐标。"""
    dx, dy, dz = offsets if offsets is not None else probe_spindle_offsets()
    return (float(cx) + float(dx), float(cy) + float(dy), float(cz) + float(dz))


def format_g54_l20_axis_zero(axis: str) -> str:
    """Nestworks / 小屏设当前点为该轴工件零点。"""
    ax = str(axis).strip().upper()[:1]
    return f"G10 L20 P1 {ax}0"


def format_g54_l20_axis_at(axis: str, value: float) -> str:
    """把当前机械位置写成该轴的工件坐标（G10 L20）。"""
    ax = str(axis).strip().upper()[:1]
    return f"G10 L20 P1 {ax}{float(value):.4f}"


def executor_has_pending(executor) -> bool:
    """执行器仍有未发完或未完成的指令。"""
    if executor is None:
        return False
    has_pending = getattr(executor, "has_pending", None)
    if callable(has_pending):
        return bool(has_pending())
    return bool(getattr(executor, "waiting", False) or getattr(executor, "queue", None))


# 机床 Z 回零在 0，再往正方向会撞上极限。未刷到 ? 时 mpos_z 也常是默认 0。
MACHINE_Z_CEILING = 0.0
# 起点相对表面高过这么多，视为 mpos 没刷到（或从顶上开的），改用表面上方。
START_Z_ABOVE_SURFACE_MAX = 40.0


def mpos_z_is_usable(z: float, *, ceiling: float = MACHINE_Z_CEILING) -> bool:
    """真实起点应明显低于上极限；0 既是默认值也是回零点，不能当抬刀基准。"""
    return float(z) < float(ceiling) - 0.5


def adopt_start_z_from_probe(
    start_z: float,
    probe_z: float,
    backoff: float,
    *,
    ceiling: float = MACHINE_Z_CEILING,
    max_above_surface: float = START_Z_ABOVE_SURFACE_MAX,
) -> float:
    """起点未刷新或远高于表面时，改为表面上方 backoff。"""
    pz = float(probe_z)
    sz = float(start_z)
    if pz >= float(ceiling) - 0.5:
        return sz
    if (not mpos_z_is_usable(sz, ceiling=ceiling)) or (
        sz - pz > float(max_above_surface)
    ):
        return pz + max(0.5, float(backoff))
    return sz


def g53_lift_z(
    *refs: float | None,
    extra: float,
    ceiling: float = MACHINE_Z_CEILING,
) -> float | None:
    """有效参考机械 Z 的最高点 + extra，且不超过上极限；没有有效参考则 None。"""
    usable = [
        float(z)
        for z in refs
        if z is not None and mpos_z_is_usable(z, ceiling=ceiling)
    ]
    if not usable:
        return None
    return min(max(usable) + float(extra), float(ceiling))


def g53_z_lift_cmds(
    *,
    start_z: float,
    surface_z: float | None,
    extra: float,
    return_to_start: bool = False,
    start_xy: tuple[float, float] | None = None,
) -> list[str]:
    """抬刀（必要时再回 XY / 起点 Z）。无有效机械 Z 时只发相对上抬，绝不 G53 冲到 +Z。"""
    lift = g53_lift_z(start_z, surface_z, extra=extra)
    if lift is None:
        return [f"G91 G0 Z{float(extra):g}"]
    cmds = [f"G53 G90 G0 Z{lift:.4f}"]
    if start_xy is not None:
        cmds.append(f"G53 G90 G0 X{start_xy[0]:.4f} Y{start_xy[1]:.4f}")
    if return_to_start and mpos_z_is_usable(start_z):
        dest = min(float(start_z), MACHINE_Z_CEILING)
        cmds.append(f"G53 G90 G0 Z{dest:.4f}")
    return cmds


# 快探 [PROBE:] 常会连到两遍；真慢探要先回退再走，会晚于该窗口。
# 不能按坐标去重：慢探碰的是同一面，Z/XY 会几乎一样，会把真慢探丢掉后卡死。
PROBE_ECHO_WINDOW_S = 0.40


def probe_event_is_echo(
    armed_at: float,
    now: float | None = None,
    *,
    window_s: float = PROBE_ECHO_WINDOW_S,
) -> bool:
    """快探刚触发后的重复回包；窗口外的才当慢探。"""
    if armed_at <= 0:
        return False
    t = time.monotonic() if now is None else float(now)
    return (t - float(armed_at)) < float(window_s)


def machstate_is_alarm() -> bool:
    """周期状态为 Alarm。"""
    return str(getattr(machstate, "idle_status", "") or "").strip().lower() == "alarm"


class CenteringController(QObject):
    """
    当前逻辑：

    前提：
    - 人工已经把探针移动到工件中心正上方
    - 当前XY就是工件中心
    - 当前Z经过Z探测后得到工件表面

    运动逻辑：
    - 全程使用 G91 相对运动
    - 不使用 G53
    - 不使用绝对坐标
    - 所有移动围绕“当前中心点”展开

    探测逻辑：
    - 全部使用 双段探测（FAST + SLOW）
    - FAST:
        快探
        回退
        慢探
    - SLOW:
        记录结果
        回退
        抬刀
        进入下一步
    """

    progress = Signal(str)
    finished = Signal(dict)
    z_stats_changed = Signal(dict)

    class State:
        """分中状态机阶段常量。"""
        IDLE = "IDLE"

        Z = "Z"

        LEFT = "LEFT"
        RIGHT = "RIGHT"

        UP = "UP"
        DOWN = "DOWN"

        FINISH = "FINISH"

    class Stage:
        """双段探针快探/慢探阶段常量。"""
        FAST = "FAST"
        SLOW = "SLOW"

    def __init__(self, executor:CommandExecutor):
        """初始化分中控制器与探针参数。"""
        super().__init__()

        # 与界面共用的命令执行器
        self.executor = executor

        # 分中状态机当前阶段（Z/LEFT/…）
        self.state = self.State.IDLE
        # 双段探针：FAST 快探 / SLOW 慢探记录
        self.stage = self.Stage.FAST

        # 是否正在跑分中流程
        self.running = False

        # 各边探测结果 xl/xr/yu/yd 等
        self.data = {}

        # 重复分中：慢探次数与各面慢探读数历史
        self.repeat_count = 1
        self.current_round = 0
        self.slow_probe_history: dict[str, list[float]] = {}
        self.start_x = 0.0
        self.start_y = 0.0
        self.start_z = 0.0

        # =========================
        # 参数
        # =========================

        self.margin = 15

        # 抬刀高度
        self.safe_z = 6

        # 侧边探测深度
        self.z_below = 2

        # 快探速度
        self.fast_feed = 300

        # 慢探速度
        self.slow_feed = 30

        # 回退距离
        self.backoff = 1

        # 主轴探针直径，XY 分中时侧边触发坐标是探针中心坐标。
        self.probe_diameter = 2
        self.probe_radius = self.probe_diameter / 2
        # fixed：每次回到同一起点，极差标准 0.005mm；random：每轮换随机位置，标准 0.05mm
        self.mode = "fixed"
        self.range_limit = 0.005
        self.use_median_z = False
        self._accepting_probe = False
        self._slow_arm_mono = 0.0
        self._alarm_retries = 0
        self._alarm_recovering = False
        self._alarm_watch: QTimer | None = None

    # =========================================================
    # 启动
    # =========================================================
    def start(
        self,
        width,
        height,
        repeat_count: int = 5,
        mode: str = "fixed",
        *,
        use_median_z: bool = False,
    ):
        """开始分中：width/height 为工件名义尺寸；repeat_count 为重复慢探（整轮分中）次数。

        ``use_median_z=True`` 时用多次上表面慢探的中位数写 G54，抗偶发飞点。
        """
        if self.running:
            return

        self.running = True

        self.width = width
        self.height = height
        self.repeat_count = max(1, int(repeat_count))
        self.mode = "random" if str(mode).strip().lower() == "random" else "fixed"
        self.range_limit = 0.05 if self.mode == "random" else 0.005
        self.use_median_z = bool(use_median_z)
        self.current_round = 0
        self._accepting_probe = False
        self._slow_arm_mono = 0.0
        self._alarm_retries = 0
        self._alarm_recovering = False
        self.slow_probe_history = {
            "z": [],
            "xl": [],
            "xr": [],
            "yu": [],
            "yd": [],
        }

        self.start_x = machstate.mpos_x
        self.start_y = machstate.mpos_y
        self.start_z = machstate.mpos_z
        mode_label = "随机位置" if self.mode == "random" else "固定位置"
        if not mpos_z_is_usable(self.start_z):
            self.progress.emit(
                f"开始{mode_label}分中（极差标准<{self.range_limit}mm）："
                f"X{self.start_x:.4f} Y{self.start_y:.4f} "
                f"起点机械Z尚未刷新(记{self.start_z:.4f})，抬刀将按慢探表面计算"
            )
        else:
            self.progress.emit(
                f"开始{mode_label}分中（极差标准<{self.range_limit}mm）："
                f"X{self.start_x:.4f} Y{self.start_y:.4f} Z{self.start_z:.4f}"
            )

        self._begin_round()
        self._start_alarm_watch()

    def _arm_fast_probe(self) -> None:
        """下一发 G38.2 才认 [PROBE:]，避免收尾/回程的迟到回包再入队。"""
        self.stage = self.Stage.FAST
        self._slow_arm_mono = 0.0
        self._accepting_probe = True

    def _start_alarm_watch(self) -> None:
        """分中过程中盯 Alarm，探空后清队列再抬刀续跑。"""
        parent = self.parent() if callable(getattr(self, "parent", None)) else None
        timer = self._alarm_watch
        if timer is None:
            timer = QTimer(parent if parent is not None else self)
            timer.setInterval(200)
            timer.timeout.connect(self._on_alarm_watch)
            self._alarm_watch = timer
        timer.start()

    def _stop_alarm_watch(self) -> None:
        """停止报警监视。"""
        if self._alarm_watch is not None:
            self._alarm_watch.stop()

    def _on_alarm_watch(self) -> None:
        """Alarm 5（探空）时清掉剩余 G38.2，解锁抬刀后重试本轮。"""
        if not self.running or not machstate_is_alarm():
            return
        if self._alarm_recovering:
            return
        self._recover_probe_alarm()

    def _recover_probe_alarm(self) -> None:
        """探空后不要 $X 接着发队列里的慢探；抬回起点再开一轮。"""
        if self._alarm_recovering:
            return
        self._alarm_recovering = True
        self._stop_alarm_watch()
        code = int(getattr(machstate, "alarm_code", 0) or 0)
        self._accepting_probe = False
        self._alarm_retries += 1
        self.progress.emit(
            f"探测报警 {code}（超过探测距离未触发），已清队列；"
            f"抬刀解锁后重试本轮（{self._alarm_retries}/2）"
        )
        if self.executor is not None:
            self.executor.clear()
            try:
                self.executor.client.send_text("$X")
            except Exception:
                pass
        if self._alarm_retries > 2:
            self.running = False
            self.state = self.State.IDLE
            self.progress.emit("探测报警重试次数用尽")
            self.finished.emit(
                {
                    "result": "NG",
                    "center": None,
                    "detail": f"ALARM:{code}",
                    "faces": {},
                }
            )
            return
        self.executor.enqueue_list(
            g53_z_lift_cmds(
                start_z=self.start_z,
                surface_z=self._surface_z(),
                extra=self.safe_z,
                return_to_start=True,
                start_xy=(self.start_x, self.start_y),
            )
        )
        QTimer.singleShot(80, self._wait_and_begin_next_round)

    def _begin_round(self):
        """启动一轮分中：Z → 左 → 右 → 前 → 后。"""
        self.data = {}
        self.state = self.State.Z
        self._arm_fast_probe()

        self.progress.emit(
            f"开始第 {self.current_round + 1}/{self.repeat_count} 次分中 Z探测"
        )

        self.executor.enqueue(
            f"G91 G38.2 Z-100 F{self.fast_feed}"
        )
        self._alarm_recovering = False
        self._start_alarm_watch()

    # =========================================================
    # Probe回调
    # =========================================================
    def on_probe(self, x, y, z):
        """外部在收到探针触发坐标时调用，按 state 分发到 Z 或 XY 处理。"""
        if not self.running or not self._accepting_probe:
            return
        if self.stage == self.Stage.SLOW and probe_event_is_echo(self._slow_arm_mono):
            return
        if self.stage == self.Stage.FAST:
            self._slow_arm_mono = time.monotonic()
        # =========================
        # Z
        # =========================
        if self.state == self.State.Z:
            self._handle_probe_z(z)

        # =========================
        # LEFT
        # =========================
        elif self.state == self.State.LEFT:
            self._handle_probe_xy(
                key="xl",
                value=x,
                axis="X",
                direction=+1
            )

        # =========================
        # RIGHT
        # =========================
        elif self.state == self.State.RIGHT:
            self._handle_probe_xy(
                key="xr",
                value=x,
                axis="X",
                direction=-1
            )

        # =========================
        # UP
        # =========================
        elif self.state == self.State.UP:
            self._handle_probe_xy(
                key="yu",
                value=y,
                axis="Y",
                direction=-1
            )

        # =========================
        # DOWN
        # =========================
        elif self.state == self.State.DOWN:
            self._handle_probe_xy(
                key="yd",
                value=y,
                axis="Y",
                direction=+1
            )

    # =========================================================
    # Z探测
    # =========================================================
    def _handle_probe_z(self, z):
        """Z 向双段探针：快探→慢探记录 zero_z，再切到测左。"""
        # ---------------------------------
        # 快探结束
        # ---------------------------------
        if self.stage == self.Stage.FAST:

            self.executor.enqueue_list([

                # 回退
                f"G91 G0 Z{self.backoff}",

                # 慢探
                f"G91 G38.2 Z-20 F{self.slow_feed}"
            ])

            self.stage = self.Stage.SLOW

        # ---------------------------------
        # 慢探结束
        # ---------------------------------
        elif self.stage == self.Stage.SLOW:

            # 工件表面高度
            self.zero_z = z
            self.slow_probe_history["z"].append(z)
            self._adopt_start_z_from_probe(z)
            self.progress.emit(f"分中测量 上表面Z值：{z}")
            self._emit_z_stats(final=False)
            self._accepting_probe = False

            self.executor.enqueue(
                # 抬高
                f"G91 G0 Z{self.safe_z}",
            )

            self.state = self.State.LEFT
            self._wait_executor_idle(self._move_to_left)

    # =========================================================
    # XY探测统一处理
    # =========================================================
    def _handle_probe_xy(self, key, value, axis, direction):
        """XY 边双段探针；慢探结束写入 self.data[key] 并 _next_step。"""
        # ---------------------------------
        # 快探结束
        # ---------------------------------
        if self.stage == self.Stage.FAST:

            self.executor.enqueue_list([

                # 回退
                f"G91 G0 {axis}{-direction * self.backoff}",

                # 慢探
                f"G91 G38.2 {axis}{direction * 20} F{self.slow_feed}"
            ])

            self.stage = self.Stage.SLOW

        # ---------------------------------
        # 慢探结束
        # ---------------------------------
        elif self.stage == self.Stage.SLOW:

            # 保存边缘位置
            self.data[key] = value
            self.slow_probe_history[key].append(value)
            probe_label = {
                "xl": "左侧X值",
                "xr": "右侧X值",
                "yu": "前侧Y值",
                "yd": "后侧Y值",
            }.get(key, key)
            self.progress.emit(f"分中测量 {probe_label}：{value}")
            self._accepting_probe = False

            self.executor.enqueue_list([

                # 回退
                f"G91 G0 {axis}{-direction * self.backoff}",

                # 抬刀
                f"G91 G0 Z{self.safe_z+self.z_below}"
            ])

            self._wait_executor_idle(self._next_step)

    # =========================================================
    # 下一步
    # =========================================================
    def _next_step(self):
        """LEFT→RIGHT→UP→DOWN→_finish 顺序切换。"""
        # LEFT -> RIGHT
        if self.state == self.State.LEFT:

            self.state = self.State.RIGHT
            self._move_to_right()

        # RIGHT -> UP
        elif self.state == self.State.RIGHT:

            self.state = self.State.UP
            self._move_to_up()

        # UP -> DOWN
        elif self.state == self.State.UP:

            self.state = self.State.DOWN
            self._move_to_down()

        # DOWN -> FINISH
        elif self.state == self.State.DOWN:

            self._finish()

    # =========================================================
    # 移动：LEFT
    # =========================================================
    def _move_to_left(self):
        """相对移动到工件左侧并下刀，发起快探 X。"""
        self.progress.emit("测左边")

        dx = -(self.width / 2 + self.margin)

        self.executor.enqueue_list([
            # 到左侧
            f"G91 G0 X{dx}",
            # 下探
            f"G91 G0 Z-{self.safe_z + self.z_below}"
        ])

        # 快探
        self.executor.enqueue(
            f"G91 G38.2 X100 F{self.fast_feed}"
        )
        self._arm_fast_probe()

    # =========================================================
    # 移动：RIGHT
    # =========================================================
    def _move_to_right(self):
        """移到对侧并下探、快探 X 反向。"""
        self.progress.emit("测右边")

        dx = self.width + self.margin * 2

        self.executor.enqueue_list([

            # 横向移动到右边
            f"G91 G0 X{dx}",

            # 下探
            f"G91 G0 Z-{self.safe_z + self.z_below}"
        ])

        self.executor.enqueue(
            f"G91 G38.2 X-100 F{self.fast_feed}"
        )
        self._arm_fast_probe()

    # =========================================================
    # 移动：UP
    # =========================================================
    def _move_to_up(self):
        """回 X 中点并移到上边，快探 Y。"""
        self.progress.emit("测上边")

        # 回到X中心
        center_offset = -(
            (self.width + self.margin * 2) / 2
        )

        dy = self.height / 2 + self.margin

        self.executor.enqueue_list([

            # 回中心X
            f"G91 G0 X{center_offset} Y{dy}",

            # 下探
            f"G91 G0 Z-{self.safe_z + self.z_below}"
        ])

        self.executor.enqueue(
            f"G91 G38.2 Y-100 F{self.fast_feed}"
        )
        self._arm_fast_probe()

    # =========================================================
    # 移动：DOWN
    # =========================================================
    def _move_to_down(self):
        """移到下边并下探、快探 Y。"""
        self.progress.emit("测下边")

        dy = -(self.height + self.margin * 2)

        self.executor.enqueue_list([

            # 到下边
            f"G91 G0 Y{dy}",

            # 下探
            f"G91 G0 Z-{self.safe_z + self.z_below}"
        ])

        self.executor.enqueue(
            f"G91 G38.2 Y100 F{self.fast_feed}"
        )
        self._arm_fast_probe()

    def _wait_executor_idle(self, callback, timeout_s: float = 90.0) -> None:
        """等队列发完且机床 Ready 再进入下一步，避免边走边探。"""
        self._idle_cb = callback
        self._idle_deadline = time.monotonic() + float(timeout_s)
        QTimer.singleShot(50, self._poll_executor_idle)

    def _poll_executor_idle(self) -> None:
        """空闲轮询；探空则走报警恢复。"""
        if not self.running:
            return
        if machstate_is_alarm():
            self._recover_probe_alarm()
            return
        if executor_has_pending(self.executor):
            if time.monotonic() > getattr(self, "_idle_deadline", 0.0):
                self.progress.emit("等待运动完成超时，按探空恢复")
                self._recover_probe_alarm()
                return
            QTimer.singleShot(50, self._poll_executor_idle)
            return
        idle = str(getattr(machstate, "idle_status", "") or "").strip().lower()
        if idle and idle not in ("ready", ""):
            if time.monotonic() > getattr(self, "_idle_deadline", 0.0):
                self._recover_probe_alarm()
                return
            QTimer.singleShot(50, self._poll_executor_idle)
            return
        cb = getattr(self, "_idle_cb", None)
        self._idle_cb = None
        if cb:
            cb()

    # =========================================================
    # 完成
    # =========================================================
    def _emit_z_stats(self, *, final: bool = False, stopped: bool = False) -> dict:
        """按当前已完成的上表面慢探刷新 Z 误差，并通知界面。"""
        values = [float(v) for v in (self.slow_probe_history.get("z") or [])]
        stats = compute_z_centering_stats(
            values,
            float(getattr(self, "range_limit", 0.005) or 0.005),
            expected_count=int(getattr(self, "repeat_count", 0) or 0) or None,
            stopped=stopped,
            final=final,
            start_z=getattr(self, "start_z", None),
            include_samples=True,
        )
        self.z_stats_changed.emit(stats)
        return stats

    def _surface_z(self) -> float | None:
        """已记下的上表面机械 Z。"""
        if hasattr(self, "zero_z"):
            try:
                return float(self.zero_z)
            except (TypeError, ValueError):
                pass
        hist = (getattr(self, "slow_probe_history", None) or {}).get("z") or []
        if hist:
            return float(hist[-1])
        return None

    def _adopt_start_z_from_probe(self, probe_z: float) -> None:
        """mpos 未刷新时，把抬刀/回起点基准改到表面上方。"""
        adopted = adopt_start_z_from_probe(self.start_z, probe_z, self.backoff)
        if abs(adopted - float(self.start_z)) > 1e-6:
            self.progress.emit(
                f"起点机械Z不可用(曾记{float(self.start_z):.4f})，"
                f"已改为表面上方 Z{adopted:.4f}"
            )
            self.start_z = adopted

    def _return_to_start_position(self):
        """分中一轮结束后：先抬刀，再回到点击开始分中时记录的起点。"""
        cmds = g53_z_lift_cmds(
            start_z=self.start_z,
            surface_z=self._surface_z(),
            extra=self.safe_z,
            return_to_start=True,
            start_xy=(self.start_x, self.start_y),
        )
        self.progress.emit(
            f"回到分中起点：{' '.join(cmds)}"
        )
        self.executor.enqueue_list(cmds)

    def _move_to_random_position(self):
        """随机位置分中：在工件范围内偏移后，从新起点再跑一轮。"""
        max_dx = max(1.0, float(self.width) / 4.0)
        max_dy = max(1.0, float(self.height) / 4.0)
        nx = self.start_x + random.uniform(-max_dx, max_dx)
        ny = self.start_y + random.uniform(-max_dy, max_dy)
        cmds = g53_z_lift_cmds(
            start_z=self.start_z,
            surface_z=self._surface_z(),
            extra=self.safe_z,
            return_to_start=True,
            start_xy=(nx, ny),
        )
        self.progress.emit(f"随机位置分中：{' '.join(cmds)}")
        self.executor.enqueue_list(cmds)
        self.start_x = nx
        self.start_y = ny

    def _compute_detected_center(self) -> tuple[float, float, float] | None:
        """由本轮四边慢探与 Z 慢探结果计算工件中心 XY 与上表面 Z。"""
        required_xy = ("xl", "xr", "yu", "yd")
        if not all(key in self.data for key in required_xy):
            return None
        if not hasattr(self, "zero_z"):
            return None

        center_x = (self.data["xl"] + self.data["xr"]) / 2
        center_y = (self.data["yu"] + self.data["yd"]) / 2
        return center_x, center_y, self.zero_z

    def _apply_detected_center_as_work_zero(
        self, center: tuple[float, float, float]
    ) -> str:
        """收探针 → 安全高度移到主轴 XY 中心 → 停在探针表面上方 10mm，用 G10 L20 把 Z0 写在表面+$35。

        $35 为负时，主轴对准表面的机械 Z 在探针触发点之下。快速降到那个高度会扎进工件，
        所以只在表面上方设坐标，不发 G53 降到表面以下。
        """
        from core.machine_param_settings import probe_spindle_offsets

        cx, cy, cz = center
        dx, dy, dz = probe_spindle_offsets()
        sx, sy, sz = spindle_mpos_from_probe_center(cx, cy, cz, (dx, dy, dz))
        # 抬刀只看起点和探针触发高度。sz 含负的 $35，比表面更低，不能拿来当抬刀基准。
        lift_z = g53_lift_z(self.start_z, cz, extra=self.safe_z)
        if lift_z is None:
            lift_z = min(float(cz) + float(self.safe_z), MACHINE_Z_CEILING)
        # 停在探针触发点上方 10mm（Z 向上为正，加 10 是离开工件）。
        park_z = min(float(cz) + 10.0, MACHINE_Z_CEILING)
        if park_z <= float(cz):
            park_z = lift_z
        z_here = park_z - sz
        cmds = [
            "M121",
            f"G53 G90 G0 Z{lift_z:.4f}",
            f"G53 G90 G0 X{sx:.4f} Y{sy:.4f}",
            f"G53 G90 G0 Z{park_z:.4f}",
            format_g54_l20_axis_zero("X"),
            format_g54_l20_axis_zero("Y"),
            format_g54_l20_axis_at("Z", z_here),
            "G54",
        ]
        self.progress.emit(
            f"设置工件坐标：探针中心 X{cx:.4f} Y{cy:.4f} Z{cz:.4f}，"
            f"$33={dx:.4f} $34={dy:.4f} $35={dz:.4f}，"
            f"主轴 XY 移到 X{sx:.4f} Y{sy:.4f}，停在表面上方 Z{park_z:.4f}，"
            f"工件 Z0 在机械 Z{sz:.4f}（不降到表面以下）"
        )
        for cmd in cmds:
            self.executor.enqueue(cmd)
        return (
            f"G10 L20 P1 X0/Y0/Z{z_here:.4f} @ X{sx:.4f} Y{sy:.4f} "
            f"停在 Z{park_z:.4f}，Z0=机械 Z{sz:.4f}"
        )

    def _finish(self):
        """一轮分中结束；未达重复次数则回位后继续，否则汇总各面慢探极差。"""
        self._accepting_probe = False
        self.current_round += 1
        self.progress.emit(f"第 {self.current_round}/{self.repeat_count} 次分中完成")

        if self.current_round < self.repeat_count:
            if self.mode == "random":
                self._move_to_random_position()
            else:
                self._return_to_start_position()
            QTimer.singleShot(80, self._wait_and_begin_next_round)
            return

        result = self._compute_repeat_errors()
        center = self._compute_detected_center()
        if center is not None and getattr(self, "use_median_z", False):
            zs = list(self.slow_probe_history.get("z") or [])
            if zs:
                med = _median(zs)
                center = (center[0], center[1], med)
                self.progress.emit(
                    f"上表面Z改用中位数 {med:.4f}（{len(zs)} 次）写 G54"
                )
        result["center"] = center
        if center is None:
            self.progress.emit("分中结果不完整，未设置工件坐标")
            if self.repeat_count != 1:
                self._return_to_start_position()
        else:
            result["work_coord_cmd"] = self._apply_detected_center_as_work_zero(center)
        self.finished.emit(result)
        self.progress.emit("分中完成")
        self.running = False
        self.state = self.State.FINISH
        self._stop_alarm_watch()

    def stop(self) -> None:
        """中止分中并急停清空队列。"""
        if not self.running:
            return
        self.running = False
        self.state = self.State.IDLE
        self._accepting_probe = False
        self._stop_alarm_watch()
        if self.executor is not None:
            try:
                self.executor.client.send_text("0x85")
            except Exception:
                pass
            self.executor.clear()
        self.progress.emit("分中已停止")
        stats = self._emit_z_stats(final=False, stopped=True)
        self.finished.emit(
            {"result": "STOPPED", "center": None, "stopped": True, "z_stats": stats}
        )

    def _wait_and_begin_next_round(self):
        """等执行器空闲后再启动下一轮分中。"""
        if not self.running:
            return
        if machstate_is_alarm():
            self._recover_probe_alarm()
            return
        if executor_has_pending(self.executor):
            QTimer.singleShot(80, self._wait_and_begin_next_round)
            return
        self._begin_round()

    def _compute_repeat_errors(self) -> dict:
        """汇总各面慢探读数的最大值与最小值之差（极差）。"""
        face_labels = {
            "z": "上",
            "xl": "左",
            "xr": "右",
            "yu": "前",
            "yd": "后",
        }
        summary: dict[str, dict] = {}
        all_ok = True

        self.progress.emit("—— 重复分中极差统计 ——")
        for key, label in face_labels.items():
            values = self.slow_probe_history.get(key, [])
            if not values:
                summary[key] = {
                    "values": [],
                    "max": None,
                    "min": None,
                    "range_error": None,
                    "result": "NG",
                }
                self.progress.emit(f"{label}面：无慢探数据")
                all_ok = False
                continue

            max_v = max(values)
            min_v = min(values)
            range_error = max_v - min_v
            face_ok = range_error < self.range_limit
            all_ok = all_ok and face_ok
            summary[key] = {
                "values": values,
                "max": max_v,
                "min": min_v,
                "range_error": range_error,
                "result": "OK" if face_ok else "NG",
            }
            values_text = ", ".join(f"{v:.4f}" for v in values)
            self.progress.emit(
                f"{label}面 慢探{len(values)}次 [{values_text}] "
                f"最大={max_v:.4f} 最小={min_v:.4f} 极差={range_error:.4f}mm "
                f"({'OK' if face_ok else 'NG'})"
            )

        overall = "OK" if all_ok else "NG"
        mode_label = "随机位置" if self.mode == "random" else "固定/重复"
        self.progress.emit(
            f"{mode_label}分中极差总判定(标准<{self.range_limit}mm)：{overall}"
        )
        z_values = list(self.slow_probe_history.get("z") or [])
        z_stats = compute_z_centering_stats(
            z_values,
            self.range_limit,
            expected_count=self.repeat_count,
            final=True,
            start_z=getattr(self, "start_z", None),
            include_samples=True,
        )
        if z_values:
            self.progress.emit(
                f"Z轴误差统计：{z_stats.get('detail') or z_stats.get('result', '—')}"
            )
        return {
            "faces": summary,
            "result": overall,
            "mode": self.mode,
            "range_limit": self.range_limit,
            "repeat_count": self.repeat_count,
            "z_stats": z_stats,
        }


#刀库测试控制器：精确取第二次的probe
class ToolProbeTestController(QObject):
    """刀库换刀探针重复性测试：多次循环，只采纳第 2 次 probe 触发的坐标。"""

    progress = Signal(str)
    finished = Signal(dict)

    class State:
        """对刀测试状态常量。"""
        IDLE = "IDLE"
        WAIT_PROBE = "WAIT_PROBE"

    def __init__(self, executor: CommandExecutor):
        """初始化刀库对刀重复性测试控制器。"""
        super().__init__()
        self.executor = executor

        # ===== 状态控制 =====
        self.running = False
        self.total_times = 0
        self.current_index = 0

        self.state = self.State.IDLE

        # ===== 数据 =====
        self.results = []

        # ===== PROBE计数（关键）=====
        self.probe_count = 0

    # =============================
    # 启动测试（非阻塞）
    # =============================
    def start_test(self, times=20):
        """启动指定次数的对刀重复测试。"""
        if self.running:
            return

        self.running = True
        self.total_times = times
        self.current_index = 0
        self.results.clear()

        self.progress.emit("开始对刀重复测试")

        self._run_next()

    # =============================
    # 执行下一次
    # =============================
    def _run_next(self):
        """发送下一轮 M124 对刀指令。"""
        if not self.running:
            return

        if self.current_index >= self.total_times:
            self._finish()
            return

        self.current_index += 1
        self.probe_count = 0   # 👈 每轮重置

        self.progress.emit(f"第 {self.current_index} 次对刀")

        self.state = self.State.WAIT_PROBE

        # 👇 发送 M124（开盖+对刀+关盖）
        self.executor.enqueue("M124")

    # =============================
    # 收到 PROBE
    # =============================
    def on_probe_result(self, z):
        """只采纳每轮第 2 次探针触发的 Z 坐标。"""
        if self.state != self.State.WAIT_PROBE:
            return

        self.probe_count += 1

        print(f"[PROBE RAW] 第{self.current_index}次 第{self.probe_count}个 Z={z}")

        # 👇 只取第2个 PROBE
        if self.probe_count < 2:
            return

        # ===== 防止重复写入 =====
        expected_len = self.current_index - 1
        if len(self.results) != expected_len:
            print("⚠️ 重复或乱序PROBE，已忽略")
            return

        self.progress.emit(f"[PROBE VALID] 第{self.current_index}次 Z={z}")

        self.results.append(z)

        self.state = self.State.IDLE

        # 👇 等待执行器执行完成
        QTimer.singleShot(50, self._wait_executor_idle)

    # =============================
    # 等待执行器空闲
    # =============================
    def _wait_executor_idle(self):
        """轮询执行器空闲后进入下一轮。"""
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_executor_idle)
            return

        self._run_next()

    # =============================
    # 结束
    # =============================
    def _finish(self):
        """结束测试并计算重复误差后发出 finished。"""
        self.running = False

        result = self._calculate()

        self.progress.emit("对刀测试完成")
        self.finished.emit(result)

    # =============================
    # 计算误差
    # =============================
    def _calculate(self):
        """由多次 Z 读数计算极差与判定结果。"""
        if not self.results:
            return {}

        max_v = max(self.results)
        min_v = min(self.results)

        repeat_error = abs(max_v - min_v)

        return {
            "values": self.results,
            "max": max_v,
            "min": min_v,
            "repeat_error": repeat_error,
            "result": "OK" if repeat_error < 0.01 else "NG",
            "stability": "GOOD" if repeat_error < 0.005 else "NORMAL"
        }

#读取RFID控制
class RFIDReadTestController(QObject):
    """固定次数发送读 RFID 指令，统计成功次数并 emit finished。"""

    progress = Signal(str)
    finished = Signal(dict)

    def __init__(self, executor: CommandExecutor):
        """初始化 RFID 读取测试控制器。"""
        super().__init__()
        self.executor = executor

        self.total = 10
        self.current = 0
        self.success_count = 0
        self.tool_numbers: list[int] = [1, 2, 3, 4, 5]

        self.running = False
        self.waiting = False

    # =============================
    # 启动
    # =============================
    def start(self, tool_numbers: list[int] | None = None):
        """按所选刀位启动固定次数的 RFID 读取测试。"""
        if self.running:
            return

        numbers = sorted({int(n) for n in (tool_numbers or [1, 2, 3, 4, 5]) if 1 <= int(n) <= 5})
        if not numbers:
            self.progress.emit("RFID 读取测试：请至少选择一把刀")
            return

        self.tool_numbers = numbers
        self.running = True
        self.current = 0
        self.success_count = 0

        names = ",".join(f"T{n}" for n in self.tool_numbers)
        self.progress.emit(f"开始RFID读取测试，校验刀位：{names}")

        self._next()

    # =============================
    def _next(self):
        """发送下一次 $A 读取指令。"""
        if not self.running:
            return

        if self.current >= self.total:
            self._finish()
            return
        self.current += 1
        self.waiting = True

        self.progress.emit(f"第 {self.current} 次读取")

        self.executor.enqueue("$A")

    # =============================
    # 接收结果
    # =============================
    def on_rfid_result(self, ok: bool, tool_data=None):
        """处理读回结果并统计所选刀位是否有数据。"""
        if not self.running or not self.waiting:
            return

        self.waiting = False

        if tool_data is not None:
            ok, detail = self._slots_ok(tool_data)
            if ok:
                self.success_count += 1
                self.progress.emit(f"读取成功：{detail}")
            else:
                self.progress.emit(f"读取失败：{detail}")
        elif ok:
            self.success_count += 1
            self.progress.emit("读取成功")
        else:
            self.progress.emit("读取失败")

        QTimer.singleShot(200, self._next)

    def _slots_ok(self, tool_data) -> tuple[bool, str]:
        """校验所选刀位均有 RFID 数据。"""
        if not isinstance(tool_data, list) or len(tool_data) < max(self.tool_numbers):
            return False, f"返回刀位数据异常：{tool_data!r}"
        for tool_no in self.tool_numbers:
            item = tool_data[tool_no - 1]
            if item is None or item == [None]:
                return False, f"T{tool_no} 为空"
        names = ",".join(f"T{n}" for n in self.tool_numbers)
        return True, f"{names} 均有数据"

    # =============================
    def _finish(self):
        """汇总读取成功次数并发出 finished。"""
        self.running = False

        result = {
            "total": self.total,
            "success": self.success_count,
            "tool_numbers": list(self.tool_numbers),
            "result": "OK" if self.success_count == self.total else "NG"
        }

        self.progress.emit("RFID测试完成")
        self.finished.emit(result)


def build_rfid_write_command(tool_no: int, profile: dict[str, str]) -> str:
    """按刀号组 RFID 写入指令行。"""
    return (
        f"$|N{tool_no}"
        f"|T{profile['type']}"
        f"|C{profile['coating']}"
        f"|A{profile['angle']}"
        f"|BD{profile['blade_diameter']}"
        f"|HD{profile['hilt_diameter']}"
        f"|SD{profile['shoulder_diameter']}"
        f"|P{profile['pitch']}"
        f"|BL{profile['blade_length']}"
        f"|SL{profile['shoulder_length']}"
        f"|O{profile['overall']}"
        f"|F{profile['flutes']}"
        f"|U{profile['use_time']}|"
    )


def substitute_rfid_write_tool_no(cmd: str, tool_no: int) -> str:
    """把指令行里的 ``|N…|`` 换成指定刀号（1–5）；没有 N 则原样返回。"""
    import re

    tool_no = max(1, min(int(tool_no), 5))
    text = (cmd or "").strip()
    if not text:
        return text
    if re.search(r"\|N\d+", text, re.I):
        return re.sub(r"\|N\d+", f"|N{tool_no}", text, count=1, flags=re.I)
    return text


def parse_rfid_write_command(cmd: str) -> tuple[int | None, dict[str, str]]:
    """解析 ``$|N…|T…|…|`` 指令行，返回 (刀号, profile)；缺字段则省略。"""
    import re

    text = (cmd or "").strip()
    profile: dict[str, str] = {}
    tool_no: int | None = None
    key_map = {
        "T": "type",
        "C": "coating",
        "A": "angle",
        "BD": "blade_diameter",
        "HD": "hilt_diameter",
        "SD": "shoulder_diameter",
        "P": "pitch",
        "BL": "blade_length",
        "SL": "shoulder_length",
        "O": "overall",
        "F": "flutes",
        "U": "use_time",
    }
    # 按标签长度降序匹配，避免 B 误吃 BD
    tags = sorted(list(key_map.keys()) + ["N"], key=len, reverse=True)
    tag_alt = "|".join(re.escape(t) for t in tags)
    for m in re.finditer(rf"\|({tag_alt})([^|]*)", text, re.IGNORECASE):
        tag = m.group(1).upper()
        val = (m.group(2) or "").strip()
        if tag == "N":
            try:
                tool_no = int(float(val))
            except ValueError:
                tool_no = None
            continue
        field = key_map.get(tag)
        if field is not None:
            profile[field] = val
    return tool_no, profile


# 擦除：全字段写 0，读回为空刀或全 0 即视为擦除成功（固件无独立擦除指令时的约定）
RFID_ERASE_PROFILE: dict[str, str] = {
    "type": "0",
    "coating": "0",
    "angle": "0",
    "blade_diameter": "0",
    "hilt_diameter": "0",
    "shoulder_diameter": "0",
    "pitch": "0",
    "blade_length": "0",
    "shoulder_length": "0",
    "overall": "0",
    "flutes": "0",
    "use_time": "0",
}


def build_rfid_erase_command(tool_no: int) -> str:
    """按刀号组全字段写 0 的 RFID 擦除指令。"""
    return build_rfid_write_command(tool_no, RFID_ERASE_PROFILE)


def rfid_slot_is_empty_tool(actual) -> bool:
    """空刀位（无标签或占位）。"""
    if actual is None or actual == [None]:
        return True
    if not isinstance(actual, (list, tuple)) or not actual:
        return True
    if len(actual) == 1 and actual[0] is None:
        return True
    return False


def rfid_slot_has_rfid(actual) -> bool:
    """刀位存在可读 RFID（非空刀占位）。"""
    return not rfid_slot_is_empty_tool(actual)


def discover_rfid_slots(
    snapshots: list[Any],
    candidate_numbers: list[int],
) -> list[int]:
    """合并多次 ``$A`` 读回，取候选刀位中至少一次出现 RFID 的槽位。"""
    found: set[int] = set()
    for tool_data in snapshots:
        if not isinstance(tool_data, list):
            continue
        for tool_no in candidate_numbers:
            idx = tool_no - 1
            if idx < len(tool_data) and rfid_slot_has_rfid(tool_data[idx]):
                found.add(tool_no)
    return sorted(found)


def rfid_slot_is_erased(actual) -> bool:
    """空刀 [None] 或全 0 均视为已擦除。"""
    if rfid_slot_is_empty_tool(actual):
        return True
    if not isinstance(actual, (list, tuple)) or not actual:
        return False
    try:
        return all(abs(float(v)) <= 0.001 for v in actual)
    except (TypeError, ValueError):
        return False


def rfid_profile_to_read_row(profile: dict[str, str]) -> list[float | int]:
    """将写入 profile 转为读回比对用的数值行。"""
    return [
        int(profile["type"]),
        int(profile["coating"]),
        float(profile["angle"]),
        float(profile["blade_diameter"]),
        float(profile["hilt_diameter"]),
        float(profile["shoulder_diameter"]),
        float(profile["pitch"]),
        float(profile["blade_length"]),
        float(profile["shoulder_length"]),
        float(profile["overall"]),
        int(profile["flutes"]),
        int(profile["use_time"]),
    ]


def rfid_rows_match(actual, expected) -> bool:
    """比较读回行与期望行是否在容差内一致。"""
    if actual is None or actual == [None]:
        return False
    if len(actual) != len(expected):
        return False
    for value, target in zip(actual, expected):
        if isinstance(target, float) or isinstance(value, float):
            if abs(float(value) - float(target)) > 0.001:
                return False
        elif int(value) != int(target):
            return False
    return True


class RFIDEraseController(QObject):
    """先 ``$A`` 探测有 RFID 的刀位，再对探测到的刀位写 0 擦除并读回校验。"""

    progress = Signal(str)
    finished = Signal(dict)

    DISCOVERY_READ_COUNT = 3
    DISCOVERY_GAP_MS = 500
    WRITE_GAP_MS = 400
    WRITE_SETTLE_MS = 2000
    READ_TIMEOUT_MS = 10000

    class Phase:
        """RFID 擦除流程阶段常量。"""
        IDLE = "IDLE"
        DISCOVERY = "DISCOVERY"
        WRITING = "WRITING"
        READING = "READING"

    def __init__(self, executor: CommandExecutor):
        """初始化 RFID 擦除控制器。"""
        super().__init__()
        self.executor = executor
        self.phase = self.Phase.IDLE
        self.running = False
        self.waiting = False
        self.write_index = 0
        self.discovery_index = 0
        self.candidate_tool_numbers: list[int] = []
        self.discovery_snapshots: list[Any] = []
        self.tool_numbers: list[int] = []
        self.ok_tools: list[int] = []
        self.fail_tools: list[int] = []
        self._read_timeout_token = 0

    def start(self, tool_numbers: list[int] | None = None):
        """对候选刀位先探测有卡槽再写 0 擦除。"""
        if self.running:
            return
        numbers = sorted(
            {int(n) for n in (tool_numbers or [1, 2, 3, 4, 5]) if 1 <= int(n) <= 5}
        )
        if not numbers:
            self.progress.emit("RFID 擦除：请至少选择一把候选刀位")
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("RFID 擦除：请先连接设备")
            return

        self.candidate_tool_numbers = numbers
        self.tool_numbers = []
        self.discovery_snapshots = []
        self.discovery_index = 0
        self.ok_tools = []
        self.fail_tools = []
        self.write_index = 0
        self.running = True
        self.waiting = False
        self.phase = self.Phase.DISCOVERY
        names = ",".join(f"T{n}" for n in numbers)
        self.progress.emit(
            f"开始 RFID 擦除：候选 {names}；先读取 $A "
            f"{self.DISCOVERY_READ_COUNT} 次探测有卡刀位…"
        )
        self._discovery_read_next()

    def stop(self):
        """停止正在进行的 RFID 擦除流程。"""
        if not self.running:
            return
        self.running = False
        self.waiting = False
        self.phase = self.Phase.IDLE
        self._read_timeout_token += 1
        self.progress.emit("RFID 擦除已停止")

    def _client(self):
        """返回执行器上的通信客户端，未就绪则为 None。"""
        return None if self.executor is None else self.executor.client

    def _arm_read_timeout(self) -> int:
        """武装一次读超时定时器并返回令牌。"""
        token = self._read_timeout_token + 1
        self._read_timeout_token = token
        QTimer.singleShot(
            self.READ_TIMEOUT_MS, lambda: self._on_read_timeout(token)
        )
        return token

    def _discovery_read_next(self):
        """发送下一次探测用 $A 读取。"""
        if not self.running:
            return
        if self.discovery_index >= self.DISCOVERY_READ_COUNT:
            self._finish_discovery()
            return
        self.discovery_index += 1
        self.waiting = True
        self.progress.emit(
            f"探测第 {self.discovery_index}/{self.DISCOVERY_READ_COUNT} 次读取 $A…"
        )
        self.executor.enqueue("$A")
        self._arm_read_timeout()

    def _finish_discovery(self):
        """根据探测快照筛选有卡刀位并开始擦除写入。"""
        self.tool_numbers = discover_rfid_slots(
            self.discovery_snapshots, self.candidate_tool_numbers
        )
        if not self.tool_numbers:
            names = ",".join(f"T{n}" for n in self.candidate_tool_numbers)
            self._finish(
                ok=True,
                detail=f"候选 {names} 在 {self.DISCOVERY_READ_COUNT} 次探测中均未发现 RFID",
                skip=True,
            )
            return
        names = ",".join(f"T{n}" for n in self.tool_numbers)
        skipped = sorted(
            set(self.candidate_tool_numbers) - set(self.tool_numbers)
        )
        skip_msg = ""
        if skipped:
            skip_msg = f"；空刀跳过 {','.join(f'T{n}' for n in skipped)}"
        self.progress.emit(f"探测到有卡刀位：{names}{skip_msg}，开始擦除写入…")
        self.write_index = 0
        self.phase = self.Phase.WRITING
        self._write_next()

    def _write_next(self):
        """写入下一把刀的擦除指令，全部写完后读回校验。"""
        if not self.running:
            return
        if self.write_index >= len(self.tool_numbers):
            self.phase = self.Phase.READING
            self.waiting = True
            self.progress.emit("擦除写入完成，读取 $A 校验…")
            self.executor.enqueue("$A")
            self._arm_read_timeout()
            return

        tool_no = self.tool_numbers[self.write_index]
        cmd = build_rfid_erase_command(tool_no)
        client = self._client()
        if client is None:
            self._finish(ok=False, detail="连接已断开")
            return
        self.progress.emit(f"擦除写入 T{tool_no}：{cmd}")
        client.send_text(cmd)
        self.write_index += 1
        delay = self.WRITE_SETTLE_MS if self.write_index >= len(self.tool_numbers) else self.WRITE_GAP_MS
        QTimer.singleShot(delay, self._write_next)

    def _on_read_timeout(self, token: int):
        """处理探测或校验阶段的读取超时。"""
        if not self.running or token != self._read_timeout_token:
            return
        if not self.waiting:
            return
        if self.phase == self.Phase.DISCOVERY:
            self.waiting = False
            self.progress.emit(
                f"探测第 {self.discovery_index}/{self.DISCOVERY_READ_COUNT} 次超时，继续…"
            )
            QTimer.singleShot(self.DISCOVERY_GAP_MS, self._discovery_read_next)
            return
        if self.phase != self.Phase.READING:
            return
        self.waiting = False
        self._finish(ok=False, detail="擦除后读取超时，未收到 toolData")

    def on_rfid_result(self, ok: bool, tool_data=None):
        """接收探测或擦除校验的 toolData。"""
        if not self.running or not self.waiting:
            return
        if self.phase == self.Phase.DISCOVERY:
            self.waiting = False
            self._read_timeout_token += 1
            if isinstance(tool_data, list):
                self.discovery_snapshots.append(tool_data)
                present = discover_rfid_slots([tool_data], self.candidate_tool_numbers)
                present_msg = (
                    ",".join(f"T{n}" for n in present) if present else "（本次无）"
                )
                self.progress.emit(
                    f"探测第 {self.discovery_index}/{self.DISCOVERY_READ_COUNT} 次："
                    f"有卡 {present_msg}"
                )
            else:
                self.progress.emit(
                    f"探测第 {self.discovery_index}/{self.DISCOVERY_READ_COUNT} 次："
                    "未收到有效 toolData"
                )
            QTimer.singleShot(self.DISCOVERY_GAP_MS, self._discovery_read_next)
            return
        if self.phase != self.Phase.READING:
            return
        self.waiting = False
        self._read_timeout_token += 1
        if tool_data is None or not isinstance(tool_data, list):
            self._finish(ok=False, detail="未收到有效 toolData")
            return
        for tool_no in self.tool_numbers:
            if tool_no - 1 >= len(tool_data):
                self.fail_tools.append(tool_no)
                self.progress.emit(f"T{tool_no} 擦除校验 NG：无数据")
                continue
            actual = tool_data[tool_no - 1]
            if rfid_slot_is_erased(actual):
                self.ok_tools.append(tool_no)
                self.progress.emit(f"T{tool_no} 擦除校验 OK")
            else:
                self.fail_tools.append(tool_no)
                self.progress.emit(f"T{tool_no} 擦除校验 NG：仍有数据 {actual!r}")
        self._finish(ok=not self.fail_tools)

    def _finish(self, ok: bool, detail: str = "", *, skip: bool = False):
        """结束擦除流程并发出判定结果。"""
        self.running = False
        self.waiting = False
        self.phase = self.Phase.IDLE
        if skip:
            result_code = "SKIP:未发现RFID"
        elif ok and not self.fail_tools:
            result_code = "OK"
        else:
            result_code = "NG"
        result = {
            "candidate_tool_numbers": list(self.candidate_tool_numbers),
            "tool_numbers": list(self.tool_numbers),
            "ok_tools": list(self.ok_tools),
            "fail_tools": list(self.fail_tools),
            "result": result_code,
            "detail": detail,
        }
        self.progress.emit(
            f"RFID 擦除完成：{result['result']}"
            + (f"（{detail}）" if detail else "")
        )
        self.finished.emit(result)


class ToolDoorCycleController(QObject):
    """开盖-关盖循环（M117/M118）。无角度工装时仅完成动作循环，虚位/间隙需人工确认。"""

    progress = Signal(str)
    finished = Signal(dict)

    DEFAULT_PAIRS = 10
    OPEN_HOLD_MS = 1500
    CLOSE_HOLD_MS = 1500

    def __init__(self, executor: CommandExecutor):
        """初始化开合盖循环控制器。"""
        super().__init__()
        self.executor = executor
        self.running = False
        self._pair_total = self.DEFAULT_PAIRS
        self._pair_index = 0
        self._step = "idle"

    def start(self, pair_count: int | None = None):
        """启动指定次数的开盖-关盖循环。"""
        if self.running:
            self.progress.emit("开合盖测试正在进行中")
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("开合盖：请先连接设备")
            return
        count = self.DEFAULT_PAIRS if pair_count is None else int(pair_count)
        if count < 1:
            self.progress.emit("开合盖：次数至少为 1")
            return

        self._pair_total = count
        self._pair_index = 0
        self.running = True
        self._step = "open"
        self.progress.emit(
            f"开始开合盖循环：共 {self._pair_total} 次开→关；"
            "请观察有无卡顿/虚位/关盖间隙（工装角度判定待接入）"
        )
        self._do_open()

    def stop(self):
        """停止开合盖循环。"""
        if not self.running:
            return
        self.running = False
        self._step = "idle"
        self.progress.emit("开合盖测试已停止")

    def _client(self):
        """返回执行器上的通信客户端，未就绪则为 None。"""
        return None if self.executor is None else self.executor.client

    def _send(self, cmd: str):
        """向设备发送一条文本指令。"""
        client = self._client()
        if client is None:
            self._finish(ok=False, detail="连接已断开")
            return False
        self.progress.emit(f"发送：{cmd}")
        client.send_text(cmd)
        return True

    def _do_open(self):
        """发送开盖 M117 并预约关盖。"""
        if not self.running:
            return
        self._pair_index += 1
        self._step = "open"
        self.progress.emit(
            f"第 {self._pair_index}/{self._pair_total} 次：开盖 (M117)"
        )
        if not self._send("M117"):
            return
        QTimer.singleShot(self.OPEN_HOLD_MS, self._do_close)

    def _do_close(self):
        """发送关盖 M118 并预约下一轮。"""
        if not self.running:
            return
        self._step = "close"
        self.progress.emit(
            f"第 {self._pair_index}/{self._pair_total} 次：关盖 (M118)"
        )
        if not self._send("M118"):
            return
        QTimer.singleShot(self.CLOSE_HOLD_MS, self._after_close)

    def _after_close(self):
        """一轮开关完成后决定继续或结束。"""
        if not self.running:
            return
        if self._pair_index >= self._pair_total:
            self._finish(ok=True)
            return
        self._do_open()

    def _finish(self, ok: bool, detail: str = ""):
        """结束开合盖循环并发出结果。"""
        self.running = False
        self._step = "idle"
        result = {
            "pair_total": self._pair_total,
            "pair_done": self._pair_index,
            "result": "DONE" if ok else "NG",
            "manual_check": True,
            "detail": detail
            or ("请人工确认虚位/卡顿/关盖间隙；角度工装接入后可自动判定" if ok else detail),
        }
        self.progress.emit(
            f"开合盖循环完成：{result['result']} "
            f"({result['pair_done']}/{result['pair_total']})；{result['detail']}"
        )
        self.finished.emit(result)


class RFIDWriteReadTestController(QObject):
    """写入刀参 → ``$A`` 读回 → 字段比对（写后读校验，与套件/生产测试统一）。"""

    progress = Signal(str)
    finished = Signal(dict)

    WRITE_INTERVAL_MS = 2000
    WRITE_GAP_MS = 400
    READ_INTERVAL_MS = 500
    READ_TIMEOUT_MS = 10000
    DEFAULT_ROUND_COUNT = 10
    READS_PER_ROUND = 10
    BASE_PROFILE = {
        "type": "1",
        "coating": "1",
        "angle": "90",
        "blade_diameter": "3.175",
        "hilt_diameter": "3.175",
        "shoulder_diameter": "3.175",
        "pitch": "0.5",
        "blade_length": "10",
        "shoulder_length": "20",
        "overall": "50",
        "flutes": "3",
    }
    TOOL_USE_TIMES = ("6000", "6100", "6200", "6300", "6400")

    class Phase:
        """RFID 读写测试阶段常量。"""
        IDLE = "IDLE"
        WRITING = "WRITING"
        READING = "READING"

    def __init__(self, executor: CommandExecutor):
        """初始化 RFID 写后读校验控制器。"""
        super().__init__()
        self.executor = executor
        self.phase = self.Phase.IDLE
        self.running = False
        self.waiting = False
        self.write_index = 0
        self.read_index = 0
        self.round_index = 0
        self.round_count = self.DEFAULT_ROUND_COUNT
        self.round_read_success = 0
        self.round_ok_count = 0
        self.read_success_total = 0
        self.write_count_total = 0
        self.tool_check_total = 0
        self.tool_check_success = 0
        self.tool_success_by_no: dict[int, int] = {}
        self.tool_numbers: list[int] = [1, 2, 3, 4, 5]
        self.expected_by_tool: dict[int, list[float | int]] = {}
        self.write_jobs: list[tuple[int, dict[str, str]]] = []
        self.reads_per_round = self.READS_PER_ROUND
        self._read_timeout_token = 0

    @classmethod
    def build_profiles_for_tools(
        cls, tool_numbers: list[int]
    ) -> list[tuple[int, dict[str, str]]]:
        """按刀号生成带不同使用时间的写入 profile。"""
        jobs: list[tuple[int, dict[str, str]]] = []
        for offset, tool_no in enumerate(tool_numbers):
            profile = dict(cls.BASE_PROFILE)
            profile["use_time"] = cls.TOOL_USE_TIMES[offset % len(cls.TOOL_USE_TIMES)]
            jobs.append((tool_no, profile))
        return jobs

    def start(
        self,
        tool_numbers: list[int] | None = None,
        tool_no: int | None = None,
        profiles: list[dict[str, str]] | None = None,
        round_count: int | None = None,
        read_count: int | None = None,
        reads_per_round: int | None = None,
        rounds: int | None = None,
    ):
        """启动多轮写入-读回-字段比对测试。"""
        if self.running:
            return

        if tool_no is not None:
            numbers = [max(1, min(5, int(tool_no)))]
        else:
            numbers = sorted(
                {int(n) for n in (tool_numbers or [1, 2, 3, 4, 5]) if 1 <= int(n) <= 5}
            )
        if not numbers:
            self.progress.emit("RFID 读写测试：请至少选择一把刀")
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("RFID 读写测试：请先连接设备")
            return

        # read_count / rounds 兼容旧参数名，语义为写入轮数
        count = (
            self.DEFAULT_ROUND_COUNT
            if round_count is None and read_count is None and rounds is None
            else int(
                round_count
                if round_count is not None
                else (rounds if rounds is not None else read_count)
            )
        )
        if count < 1:
            self.progress.emit("RFID 读写测试：测试轮数至少为 1")
            return

        if reads_per_round is not None:
            self.reads_per_round = max(1, int(reads_per_round))
        else:
            self.reads_per_round = self.READS_PER_ROUND

        if profiles is not None:
            if len(profiles) != len(numbers):
                self.progress.emit("RFID 读写测试：刀位数量与写入数据不匹配")
                return
            self.write_jobs = list(zip(numbers, profiles))
        else:
            self.write_jobs = self.build_profiles_for_tools(numbers)

        self.tool_numbers = numbers
        self.round_count = count
        self.expected_by_tool = {
            tool_no: rfid_profile_to_read_row(profile)
            for tool_no, profile in self.write_jobs
        }
        self.running = True
        self.waiting = False
        self.round_index = 0
        self.round_ok_count = 0
        self.read_success_total = 0
        self.write_count_total = 0
        self.tool_check_total = 0
        self.tool_check_success = 0
        self.tool_success_by_no = {n: 0 for n in numbers}
        self._read_timeout_token = 0
        self.executor.clear()

        names = ",".join(f"T{n}" for n in self.tool_numbers)
        self.progress.emit(
            f"开始 RFID 读写测试：共 {self.round_count} 轮，"
            f"每轮先写入 {names}，再连续读取 {self.reads_per_round} 次并校验字段"
        )
        self._start_next_round()

    def stop(self):
        """停止 RFID 读写测试并清空队列。"""
        if not self.running:
            return
        self.running = False
        self.phase = self.Phase.IDLE
        self.waiting = False
        self._read_timeout_token += 1
        if self.executor is not None:
            self.executor.clear()
        self.progress.emit("RFID 读写测试已停止")

    def _client(self):
        """返回执行器上的通信客户端，未就绪则为 None。"""
        return None if self.executor is None else self.executor.client

    def _start_next_round(self):
        """开始下一轮写入，全部轮次完成后收尾。"""
        if not self.running:
            return
        if self.round_index >= self.round_count:
            self._finish()
            return

        self.round_index += 1
        self.write_index = 0
        self.read_index = 0
        self.round_read_success = 0
        self.phase = self.Phase.WRITING
        self.waiting = False
        if self.executor is not None:
            self.executor.clear()
        names = ",".join(f"T{n}" for n in self.tool_numbers)
        self.progress.emit(
            f"===== 第 {self.round_index}/{self.round_count} 轮：写入 {names} ====="
        )
        self._send_next_write()

    def _send_next_write(self):
        """发送下一把刀的刀号选择与写入预约。"""
        if not self.running or self.phase != self.Phase.WRITING:
            return

        client = self._client()
        if client is None:
            self.progress.emit("RFID 读写测试：连接已断开")
            self.stop()
            return

        if self.write_index >= len(self.write_jobs):
            names = ",".join(f"T{n}" for n in self.tool_numbers)
            self.progress.emit(
                f"第 {self.round_index} 轮 {names} 写入完成，"
                f"开始连续读取 {self.reads_per_round} 次并校验"
            )
            self.executor.clear()
            QTimer.singleShot(self.WRITE_INTERVAL_MS, self._start_reading)
            return

        tool_no, profile = self.write_jobs[self.write_index]
        write_cmd = build_rfid_write_command(tool_no, profile)
        self.progress.emit(
            f"第 {self.round_index} 轮写入 T{tool_no}："
            f"U={profile['use_time']} -> {write_cmd}"
        )
        client.send_text(f"$200={tool_no}")
        self.write_index += 1
        self.write_count_total += 1
        QTimer.singleShot(
            self.WRITE_GAP_MS,
            lambda cmd=write_cmd: self._send_write_payload(cmd),
        )

    def _send_write_payload(self, write_cmd: str):
        """发送 RFID 写入指令正文。"""
        if not self.running or self.phase != self.Phase.WRITING:
            return
        client = self._client()
        if client is None:
            return
        client.send_text(write_cmd)
        QTimer.singleShot(self.WRITE_INTERVAL_MS, self._send_next_write)

    def _start_reading(self):
        """进入本轮连续 $A 读取阶段。"""
        if not self.running:
            return
        self.phase = self.Phase.READING
        self.read_index = 0
        self.round_read_success = 0
        self.waiting = False
        if self.executor is not None:
            self.executor.clear()
        self._next_read()

    def _next_read(self):
        """发送下一次 $A 读取。"""
        if not self.running or self.phase != self.Phase.READING:
            return

        if self.read_index >= self.reads_per_round:
            self._finish_round()
            return

        client = self._client()
        if client is None:
            self.progress.emit("RFID 读写测试：连接已断开")
            self.stop()
            return

        self.read_index += 1
        self.waiting = True
        self._read_timeout_token += 1
        token = self._read_timeout_token
        self.progress.emit(
            f"第 {self.round_index} 轮读取 "
            f"{self.read_index}/{self.reads_per_round}：发送 $A"
        )
        client.send_text("$A")
        QTimer.singleShot(
            self.READ_TIMEOUT_MS,
            lambda t=token: self._on_read_timeout(t),
        )

    def _on_read_timeout(self, token: int):
        """读取超时则记失败并继续下一次。"""
        if (
            not self.running
            or self.phase != self.Phase.READING
            or not self.waiting
            or token != self._read_timeout_token
        ):
            return
        self.waiting = False
        # 超时：参与测试的每把刀都记一次失败
        self.tool_check_total += len(self.tool_numbers)
        self.progress.emit(
            f"第 {self.round_index} 轮第 {self.read_index} 次读取超时："
            "未收到 toolData，参与刀位全部记失败"
        )
        QTimer.singleShot(self.READ_INTERVAL_MS, self._next_read)

    def on_rfid_result(self, ok: bool, tool_data):
        """校验读回字段并累计成功次数。"""
        if not self.running or self.phase != self.Phase.READING or not self.waiting:
            return

        self.waiting = False
        self._read_timeout_token += 1
        matched, detail, ok_tools, fail_tools = self._validate_tool_data(tool_data)
        self._record_tool_checks(ok_tools, fail_tools)
        if matched:
            self.round_read_success += 1
            self.read_success_total += 1
            self.progress.emit(
                f"第 {self.round_index} 轮第 {self.read_index} 次读取成功：{detail}"
            )
        else:
            self.progress.emit(
                f"第 {self.round_index} 轮第 {self.read_index} 次读取失败："
                f"{detail}；原始={tool_data}"
            )

        QTimer.singleShot(self.READ_INTERVAL_MS, self._next_read)

    def _record_tool_checks(self, ok_tools: list[int], fail_tools: list[int]):
        """按刀累计本次校验成功/失败次数。"""
        for tool_no in ok_tools:
            self.tool_check_total += 1
            self.tool_check_success += 1
            self.tool_success_by_no[tool_no] = self.tool_success_by_no.get(tool_no, 0) + 1
        for _tool_no in fail_tools:
            self.tool_check_total += 1

    def _validate_tool_data(
        self, tool_data
    ) -> tuple[bool, str, list[int], list[int]]:
        """比对各刀读回数据与期望行。"""
        ok_tools: list[int] = []
        fail_tools: list[int] = []
        if not isinstance(tool_data, list) or len(tool_data) < max(self.tool_numbers):
            return (
                False,
                f"返回刀位数量异常：{tool_data!r}",
                [],
                list(self.tool_numbers),
            )

        fail_details: list[str] = []
        for tool_no in self.tool_numbers:
            actual = tool_data[tool_no - 1]
            expected = self.expected_by_tool[tool_no]
            if rfid_rows_match(actual, expected):
                ok_tools.append(tool_no)
            else:
                fail_tools.append(tool_no)
                if actual is None or actual == [None]:
                    fail_details.append(f"T{tool_no} 无数据")
                else:
                    fail_details.append(
                        f"T{tool_no} 不匹配，期望 {expected}，实际 {actual}"
                    )

        all_ok = not fail_tools
        if all_ok:
            names = ",".join(f"T{n}" for n in ok_tools)
            return True, f"{names} 数据全部匹配", ok_tools, fail_tools
        return False, "；".join(fail_details), ok_tools, fail_tools

    def _finish_round(self):
        """汇总本轮读取结果并进入下一轮。"""
        round_ok = self.round_read_success == self.reads_per_round
        if round_ok:
            self.round_ok_count += 1
        self.progress.emit(
            f"第 {self.round_index} 轮完成：读取成功 "
            f"{self.round_read_success}/{self.reads_per_round}，"
            f"{'OK' if round_ok else 'NG'}"
        )
        QTimer.singleShot(self.READ_INTERVAL_MS, self._start_next_round)

    def _finish(self):
        """汇总全部轮次统计并发出 finished。"""
        self.running = False
        self.phase = self.Phase.IDLE
        read_total = self.round_count * self.reads_per_round
        tool_total = max(self.tool_check_total, 1)
        tool_fail = self.tool_check_total - self.tool_check_success
        success_rate = self.tool_check_success / tool_total * 100.0
        failure_rate = tool_fail / tool_total * 100.0
        reads_per_tool = self.round_count * self.reads_per_round
        tool_stats = {
            f"T{n}": f"{self.tool_success_by_no.get(n, 0)}/{reads_per_tool}"
            for n in self.tool_numbers
        }
        result = {
            "write_count": self.write_count_total,
            "tool_numbers": list(self.tool_numbers),
            "round_total": self.round_count,
            "round_success": self.round_ok_count,
            "read_total": read_total,
            "read_success": self.read_success_total,
            "tool_check_total": self.tool_check_total,
            "tool_check_success": self.tool_check_success,
            "tool_check_fail": tool_fail,
            "tool_stats": tool_stats,
            "success_rate": success_rate,
            "failure_rate": failure_rate,
            "result": "OK" if self.round_ok_count == self.round_count else "NG",
        }
        self.progress.emit(
            f"RFID 读写测试完成：刀位成功 {self.tool_check_success}/{self.tool_check_total}，"
            f"成功率 {success_rate:.1f}%，失败率 {failure_rate:.1f}%，"
            f"结果 {result['result']}"
        )
        self.finished.emit(result)


#换刀过程中读取RFID控制 重复换刀过程中 RFID 是否稳定
class ToolChangeRFIDTestController(QObject):

    """
    RFID换刀稳定性测试

    流程：

    Tn
    ↓
    $A
    ↓
    当前刀号等于目标刀，且该刀槽 RFID 为空，才算取到刀

    T0
    ↓
    $A
    ↓
    同一刀槽重新读到 RFID，算还刀成功

    循环 N 次
    """

    progress = Signal(str)
    # 最终结果
    finished = Signal(dict)

    class State:
        """换刀 RFID 测试状态常量。"""
        IDLE = "IDLE"

        RETURN_TOOL = "RETURN_TOOL"

        WAIT_LOAD_RFID = "WAIT_LOAD_RFID"

        WAIT_UNLOAD_RFID = "WAIT_UNLOAD_RFID"

        FINISH = "FINISH"

    def __init__(self, executor:CommandExecutor):
        """初始化换刀过程 RFID 稳定性测试控制器。"""
        super().__init__()

        self.executor = executor

        self.running = False

        self.state = self.State.IDLE

        self.tool_no = 1

        self.total_count = 10

        self.current_count = 0

        self.pass_count = 0
        self.fail_count = 0


    # =========================================================
    # 开始测试
    # =========================================================
    def start(self, tool_no, total_count=10):
        """启动装刀/还刀循环的 RFID 校验。"""
        if self.running:
            return

        self.running = True

        self.tool_no = tool_no

        self.total_count = total_count

        self.current_count = 0

        self.pass_count = 0

        self.fail_count = 0

        self.results = []

        self.progress.emit(
            f"开始 RFID 换刀测试 T{tool_no}"
        )

        from common.state import machstate

        if machstate.tool_number != 0:
            self.state = self.State.RETURN_TOOL
            self.progress.emit(
                f"当前刀号为 {machstate.tool_number}，先还刀至 T0"
            )
            self.executor.enqueue_list(["T0", "$A"])
        else:
            self._load_tool()

    # =========================================================
    # 装刀
    # =========================================================
    def _load_tool(self):
        """装指定刀并读取 RFID。"""
        self.state = self.State.WAIT_LOAD_RFID

        self.progress.emit(
            f"[{self.current_count + 1}/{self.total_count}] 装刀 T{self.tool_no}"
        )

        # $A 会等待并返回 RFID
        self.executor.enqueue_list([
            f"T{self.tool_no}",
            "$A"
        ])

    # =========================================================
    # 还刀
    # =========================================================
    def _unload_tool(self):
        """还刀至 T0 并读取 RFID。"""
        self.state = self.State.WAIT_UNLOAD_RFID

        self.progress.emit(
            f"[{self.current_count + 1}/{self.total_count}] 还刀"
        )

        self.executor.enqueue_list([
            "T0",
            "$A"
        ])

    # =========================================================
    # RFID回调
    # parse_rd_rfid_result -> 调这里
    # =========================================================
    def on_rfid_result(self, rfid_dict:dict):
        """按当前状态校验装刀或还刀 RFID。"""
        if not self.running:
            return

        # =====================================================
        # 前置还刀完成 → 开始装刀
        # =====================================================
        if self.state == self.State.RETURN_TOOL:
            self.progress.emit("还刀完成，开始装刀测试")
            self._load_tool()
            return

        # =====================================================
        # 装刀检测
        # =====================================================
        if self.state == self.State.WAIT_LOAD_RFID:
            success, detail = self._check_load_rfid(rfid_dict)
            self.progress.emit(detail)
            if success:
                self.pass_count += 1
                self.progress.emit(
                    f"第{self.current_count + 1}轮，装刀判断成功"
                )
            else:
                self.fail_count += 1
                self.progress.emit(
                    f"第{self.current_count + 1}轮，装刀判断失败"
                )
            # 开始还刀
            self._unload_tool()

        # =====================================================
        # 还刀检测
        # =====================================================
        elif self.state == self.State.WAIT_UNLOAD_RFID:
            success = self._check_unload_rfid(rfid_dict)
            if success:
                self.pass_count += 1
                self.progress.emit(
                    f"第{self.current_count + 1}轮，还刀判断成功"
                )
            else:
                self.fail_count += 1
                self.progress.emit(
                    f"第{self.current_count + 1}轮，还刀判断失败"
                )

            # 下一轮
            self.current_count += 1

            if self.current_count >= self.total_count:

                self._finish()

            else:

                self._load_tool()

    # =========================================================
    # 判断装刀RFID
    # =========================================================
    def _target_slot(self, rfid_dict):
        """取出目标刀位的 RFID 行；矩阵里没有这一槽时返回 None。"""
        if not isinstance(rfid_dict, (list, tuple)):
            return None
        idx = int(self.tool_no) - 1
        if idx < 0 or idx >= len(rfid_dict):
            return None
        return rfid_dict[idx]

    def _check_load_rfid(self, rfid_dict) -> tuple[bool, str]:
        """取刀成功：主轴当前刀号是目标刀，且该刀槽 RFID 已空。"""
        slot = self._target_slot(rfid_dict)
        slot_empty = slot is not None and rfid_slot_is_empty_tool(slot)
        try:
            current = int(machstate.tool_number)
        except (TypeError, ValueError):
            current = -1
        expect = int(self.tool_no)
        tool_ok = current == expect
        detail = (
            f"取刀核对：当前刀号 T{current}，期望 T{expect}；"
            f"刀槽 RFID {'空' if slot_empty else '仍有数据'}"
        )
        return tool_ok and slot_empty, detail

    # =========================================================
    # 判断还刀RFID
    # =========================================================
    def _check_unload_rfid(self, rfid_dict):
        """判断还刀后目标刀位 RFID 是否符合预期。"""
        if rfid_dict[self.tool_no-1]==[None]:
            return False
        else:
            return True

    # =========================================================
    # 停止
    # =========================================================
    def stop(self):
        """停止换刀 RFID 测试。"""
        self.running = False

        self.state = self.State.IDLE

        self.progress.emit("测试停止")

    # =========================================================
    # 完成
    # =========================================================
    def _finish(self):
        """汇总装还刀判定并发出 finished。"""
        self.running = False

        self.state = self.State.FINISH

        ok = self.fail_count == 0

        result = {
            "tool_no": str(self.tool_no),
            "total_count": str(self.total_count),
            "pass_count": str(self.pass_count),
            "fail_count": str(self.fail_count),
            "result": "PASS" if ok else "FAIL",
        }

        self.progress.emit(
            f"测试结束: {result['result']}"
        )

        self.finished.emit(result)

# Z 轴行程持续触发探针：降下 → 快探 → 慢探记录 → 升起，默认 20 次。
Z_PROBE_STRESS_RANGE_MM = 0.01
Z_PROBE_FAST_FEED = 300
Z_PROBE_SLOW_FEED = 30
# 探针重复伸缩：M121 等到 MS.PM=0（升），M122 等到 MS.PM=1（降），再发下一条。
Z_PROBE_STROKE_PM_TIMEOUT_S = 30.0


class ZProbeStressTestController(QObject):
    """Z 轴探针持续触发：每轮降下探针，快探后再慢探记录触发值，然后升起。

    另支持只做探针重复伸缩（M121/M122），不走 Z 向探测。
    伸缩时查询探针状态：上移等到 MS.PM=0、下移等到 MS.PM=1，再发下一条。
    慢探触发值极差小于 0.01mm 为通过。
    """

    progress = Signal(str)
    finished = Signal(dict)

    class State:
        """往复触发状态。"""
        IDLE = "IDLE"
        LOWER = "LOWER"
        FAST = "FAST"
        BACKOFF = "BACKOFF"
        SLOW = "SLOW"
        RETURN_Z = "RETURN_Z"
        RAISE = "RAISE"
        STROKE_UP = "STROKE_UP"
        STROKE_DOWN = "STROKE_DOWN"

    def __init__(self, executor: CommandExecutor):
        """初始化 Z 轴探针往复控制器。"""
        super().__init__()
        self.executor = executor
        self.state = self.State.IDLE
        self.running = False
        self.mode = "travel"
        self.total = 20
        self.current = 0
        self.last_result = ""
        self.samples: list[float] = []
        self._cycle_start_z = 0.0
        self._slow_arm_mono = 0.0
        self._step_started = 0.0
        self._probe_grace_start = 0.0
        self._wait_gen = 0
        self._probe_query_mono = 0.0
        self._probe_wait_noted = False

    def start(self, times=20):
        """启动 Z 向快探+慢探往复，每轮记录慢探触发值。"""
        self._begin(times, mode="travel")

    def start_stroke(self, times=20):
        """只重复升起/降下探针，不沿 Z 探测。"""
        self._begin(times, mode="stroke")

    def _begin(self, times, *, mode: str) -> None:
        """清空上一轮并进入第一种动作。"""
        if self.running:
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("请先连接设备")
            return
        self.running = True
        self.mode = mode
        self.total = max(1, int(times))
        self.current = 0
        self.last_result = ""
        self.samples = []
        self._slow_arm_mono = 0.0
        if mode == "stroke":
            self.progress.emit(f"开始探针重复伸缩，共 {self.total} 次")
            self._enqueue_step(self.State.STROKE_UP, "M121")
            return
        self.progress.emit(
            f"开始Z轴行程持续触发探针，共 {self.total} 次；"
            f"慢探极差标准 < {Z_PROBE_STRESS_RANGE_MM:g}mm"
        )
        self._lower_probe()

    def on_probe(self, x, y, z) -> None:
        """快探触发后改慢探；慢探触发值记入样本。"""
        if not self.running:
            return
        if self.state == self.State.FAST:
            self._slow_arm_mono = time.monotonic()
            self.progress.emit(f"第 {self.current + 1}/{self.total} 次快探 Z={float(z):.4f}")
            self._enqueue_step(self.State.BACKOFF, "G91 G0 Z1")
            return
        if self.state != self.State.SLOW:
            return
        if probe_event_is_echo(self._slow_arm_mono):
            return
        value = float(z)
        self.samples.append(value)
        self.progress.emit(
            f"第 {self.current + 1}/{self.total} 次慢探触发 Z={value:.4f}"
        )
        lift = self._return_lift(value)
        self._enqueue_step(self.State.RETURN_Z, f"G91 G0 Z{lift:.3f}")

    def _lower_probe(self) -> None:
        """本轮开始：记下机械 Z，再降下探针。"""
        self._cycle_start_z = float(getattr(machstate, "mpos_z", 0.0) or 0.0)
        self.progress.emit(f"第 {self.current + 1}/{self.total} 次：降下探针")
        self._enqueue_step(self.State.LOWER, "M122")

    def _return_lift(self, probe_z: float) -> float:
        """慢探之后抬回本轮起点；没有可靠机械 Z 时固定上抬。"""
        start = self._cycle_start_z
        if mpos_z_is_usable(start):
            lift = float(start) - float(probe_z)
            if lift > 0.5:
                return min(lift, 120.0)
        return 20.0

    def _enqueue_step(self, state: str, cmd: str) -> None:
        """发一条指令并等执行器空闲后推进。"""
        if not self.running:
            return
        self.state = state
        self._step_started = time.monotonic()
        self._probe_grace_start = 0.0
        self._probe_query_mono = 0.0
        self._probe_wait_noted = False
        self._wait_gen += 1
        gen = self._wait_gen
        self.executor.enqueue(cmd)
        QTimer.singleShot(50, lambda g=gen: self._wait_idle(g))

    def _wait_idle(self, gen: int | None = None) -> None:
        """运动未完成则继续等；快/慢探还要等 [PROBE:]。过期的等待直接丢掉。"""
        if not self.running:
            return
        if gen is not None and gen != self._wait_gen:
            return
        if time.monotonic() - self._step_started > 90.0:
            self._finish("NG:等待探针或运动超时")
            return
        if executor_has_pending(self.executor):
            QTimer.singleShot(50, lambda g=gen: self._wait_idle(g))
            return
        if self.state in (self.State.FAST, self.State.SLOW):
            if self._probe_grace_start <= 0.0:
                self._probe_grace_start = time.monotonic()
            if time.monotonic() - self._probe_grace_start > 1.5:
                self._finish("NG:未收到探针触发")
                return
            QTimer.singleShot(50, lambda g=gen: self._wait_idle(g))
            return
        want = self._stroke_pm_target()
        if want is not None:
            self._wait_probe_pm(gen, want)
            return
        self._after_motion()

    def _stroke_pm_target(self) -> int | None:
        """探针重复伸缩时期望的 MS.PM：上移 0，下移 1。"""
        if self.mode != "stroke":
            return None
        if self.state == self.State.STROKE_UP:
            return 0
        if self.state == self.State.STROKE_DOWN:
            return 1
        return None

    def _query_probe_status(self) -> None:
        """发一次 ?，让周期状态里的探针位刷新。"""
        now = time.monotonic()
        if now - self._probe_query_mono < 0.2:
            return
        self._probe_query_mono = now
        client = getattr(self.executor, "client", None)
        send = getattr(client, "send_text", None)
        if not callable(send):
            return
        try:
            send("?")
        except Exception:
            return

    def _wait_probe_pm(self, gen: int | None, want: int) -> None:
        """查询探针状态，升/降到位后再进入下一步。"""
        if not self.running:
            return
        if gen is not None and gen != self._wait_gen:
            return
        from common.ms_verify import MS_PM, is_probe_fault, ms_bit_label
        from common.state import get_ms_bit

        self._query_probe_status()
        val = get_ms_bit(MS_PM)
        cycle = self.current + 1
        label = "上移" if want == 0 else "下移"
        if is_probe_fault(val):
            self._finish(f"NG:探针状态故障 {ms_bit_label(MS_PM, val)}")
            return
        if val == want:
            self.progress.emit(
                f"第 {cycle}/{self.total} 次探针{label}到位 {ms_bit_label(MS_PM, val)}"
            )
            self._after_motion()
            return
        if time.monotonic() - self._step_started > Z_PROBE_STROKE_PM_TIMEOUT_S:
            self._finish(
                f"NG:探针状态超时，当前 {ms_bit_label(MS_PM, val)}，期望 MS.PM={want}"
            )
            return
        if not self._probe_wait_noted:
            self._probe_wait_noted = True
            self.progress.emit(
                f"第 {cycle}/{self.total} 次等待探针{label}，当前 {ms_bit_label(MS_PM, val)}"
            )
        QTimer.singleShot(80, lambda g=gen, w=want: self._wait_probe_pm(g, w))

    def _after_motion(self) -> None:
        """一条非探测指令完成后，进入该轮的下一步。"""
        if not self.running:
            return
        if self.state == self.State.LOWER:
            self._enqueue_step(
                self.State.FAST,
                f"G91 G38.2 Z-100 F{Z_PROBE_FAST_FEED}",
            )
            return
        if self.state == self.State.BACKOFF:
            self._enqueue_step(
                self.State.SLOW,
                f"G91 G38.2 Z-20 F{Z_PROBE_SLOW_FEED}",
            )
            return
        if self.state == self.State.RETURN_Z:
            self._enqueue_step(self.State.RAISE, "M121")
            return
        if self.state == self.State.RAISE:
            self._count_cycle()
            return
        if self.state == self.State.STROKE_UP:
            self._enqueue_step(self.State.STROKE_DOWN, "M122")
            return
        if self.state == self.State.STROKE_DOWN:
            self._count_cycle()

    def _count_cycle(self) -> None:
        """完成一轮后继续，或在次数到达时结束。"""
        self.current += 1
        self.progress.emit(f"第 {self.current}/{self.total} 次完成")
        if self.current >= self.total:
            self._finish()
            return
        if self.mode == "stroke":
            self._enqueue_step(self.State.STROKE_UP, "M121")
            return
        self._lower_probe()

    def _finish(self, result: str | None = None):
        """结束测试。有慢探样本时按极差 0.01mm 判定。"""
        if not self.running and self.last_result:
            return
        self.running = False
        self.state = self.State.IDLE
        done = self.current
        samples = list(self.samples)
        spread = None
        if result is None and samples:
            spread = max(samples) - min(samples)
            if done < self.total:
                result = f"NG:仅完成 {done}/{self.total}"
            elif spread < Z_PROBE_STRESS_RANGE_MM:
                result = "OK"
            else:
                result = f"NG:慢探极差 {spread:.4f}mm >= {Z_PROBE_STRESS_RANGE_MM:g}mm"
        elif result is None:
            result = "OK" if done >= self.total else f"NG:仅完成 {done}/{self.total}"
        detail = f"完成 {done}/{self.total} 次"
        if spread is not None:
            detail += f"，慢探极差 {spread:.4f}mm"
        elif samples:
            detail += f"，慢探 {len(samples)} 点"
        self.last_result = result
        self.progress.emit(f"Z轴探针测试结束: {result}（{detail}）")
        self.finished.emit(
            {
                "result": result,
                "total": self.total,
                "done": done,
                "samples": samples,
                "range_mm": spread,
                "range_limit": Z_PROBE_STRESS_RANGE_MM,
                "detail": detail,
            }
        )

    def stop(self):
        """中止测试并按已停止收尾。"""
        if not self.running:
            return
        self.executor.clear()
        self._finish("STOPPED")


def _median(values: list[float]) -> float:
    """计算中位数；偶数个样本取中间两项均值。"""
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def compute_z_centering_stats(
    values: list[float],
    range_limit: float,
    *,
    expected_count: int | None = None,
    stopped: bool = False,
    final: bool = True,
    start_z: float | None = None,
    include_samples: bool = True,
) -> dict:
    """汇总 Z 慢探读数：逐次偏差、极差/3σ 与 OK/NG。

    总判定仍看极差是否 < ``range_limit``。单次判定看 |Z−均值| 是否落入半带宽
    （标准/2）：全部落入则极差必小于标准，便于逐点说明重复性。
    ``final=False`` 用于测试进行中，次数未满时结果为「进行中」而不是 NG。
    ``include_samples=False`` 时不生成逐次 dict 列表，避免上万次探测卡 UI。
    """
    cleaned = [float(v) for v in values]
    count = len(cleaned)
    limit = float(range_limit)
    half_limit = limit / 2.0
    planned = None if expected_count is None else int(expected_count)
    empty = {
        "result": "STOPPED" if stopped else ("进行中" if not final else "NG"),
        "values": [],
        "samples": [],
        "count": 0,
        "planned_count": planned,
        "min": None,
        "max": None,
        "mean": None,
        "median": None,
        "stdev": None,
        "sigma3": None,
        "max_abs_dev": None,
        "range_error": None,
        "range_limit": limit,
        "half_limit": half_limit,
        "range_ok": False,
        "count_ok": False,
        "within_count": 0,
        "range_ratio": None,
        "first": None,
        "start_z": start_z,
        "detail": "无慢探数据",
    }
    if count == 0:
        return empty

    min_v = min(cleaned)
    max_v = max(cleaned)
    range_error = max_v - min_v
    mean = sum(cleaned) / count
    median = _median(cleaned)
    first = cleaned[0]
    if count > 1:
        stdev = (sum((v - mean) ** 2 for v in cleaned) / (count - 1)) ** 0.5
    else:
        stdev = 0.0
    sigma3 = 3.0 * stdev
    max_abs_dev = max(abs(v - mean) for v in cleaned)
    count_ok = planned is None or count >= planned
    range_ok = range_error < limit
    if stopped:
        result = "STOPPED"
    elif not count_ok and not final:
        result = "进行中"
    elif count_ok and range_ok:
        result = "OK"
    else:
        result = "NG"

    samples: list[dict] = []
    within_count = 0
    for i, z in enumerate(cleaned, start=1):
        abs_delta = abs(z - mean)
        if abs_delta < half_limit:
            within_count += 1
        if not include_samples:
            continue
        marks: list[str] = []
        if z == max_v:
            marks.append("最大")
        if z == min_v:
            marks.append("最小")
        samples.append(
            {
                "index": i,
                "z": z,
                "delta_mean": z - mean,
                "delta_first": z - first,
                "abs_delta_mean": abs_delta,
                "within_half_limit": abs_delta < half_limit,
                "verdict": "OK" if abs_delta < half_limit else "超差",
                "mark": "/".join(marks),
            }
        )

    range_ratio = range_error / limit if limit else None
    detail = (
        f"慢探{count}次 最大={max_v:.4f} 最小={min_v:.4f} "
        f"均值={mean:.4f} 中位数={median:.4f} 极差={range_error:.4f}mm "
        f"标准差={stdev:.4f}mm 3σ={sigma3:.4f}mm 最大|Δ均值|={max_abs_dev:.4f}mm "
        f"半带宽合格{within_count}/{count} (标准<{limit}mm)"
    )
    return {
        "result": result,
        "values": cleaned,
        "samples": samples,
        "count": count,
        "planned_count": planned,
        "min": min_v,
        "max": max_v,
        "mean": mean,
        "median": median,
        "stdev": stdev,
        "sigma3": sigma3,
        "max_abs_dev": max_abs_dev,
        "range_error": range_error,
        "range_limit": limit,
        "half_limit": half_limit,
        "range_ok": range_ok,
        "count_ok": count_ok,
        "within_count": within_count,
        "range_ratio": range_ratio,
        "first": first,
        "start_z": start_z,
        "detail": detail,
    }


def iter_z_centering_sample_rows(result: dict, *, offset: int = 0):
    """按需生成逐次行；优先用现成 samples，否则从 values 现算。"""
    samples = result.get("samples") or []
    if samples:
        for row in samples[max(0, int(offset)) :]:
            yield row
        return
    values = [float(v) for v in (result.get("values") or [])]
    if not values:
        return
    mean = result.get("mean")
    first = result.get("first")
    min_v = result.get("min")
    max_v = result.get("max")
    half = float(result.get("half_limit") or 0.0)
    if mean is None:
        mean = sum(values) / len(values)
    if first is None:
        first = values[0]
    if min_v is None:
        min_v = min(values)
    if max_v is None:
        max_v = max(values)
    mean_f = float(mean)
    first_f = float(first)
    min_f = float(min_v)
    max_f = float(max_v)
    start = max(0, int(offset))
    for i, z in enumerate(values[start:], start=start + 1):
        abs_delta = abs(z - mean_f)
        marks: list[str] = []
        if z == max_f:
            marks.append("最大")
        if z == min_f:
            marks.append("最小")
        yield {
            "index": i,
            "z": z,
            "delta_mean": z - mean_f,
            "delta_first": z - first_f,
            "abs_delta_mean": abs_delta,
            "within_half_limit": abs_delta < half,
            "verdict": "OK" if abs_delta < half else "超差",
            "mark": "/".join(marks),
        }


def format_z_centering_report_lines(
    result: dict, *, include_samples: bool = False, sample_limit: int = 20
) -> list[str]:
    """把 Z 分中统计格式化成日志/页内可读的多行文本。

    默认不含逐次清单，避免上万次探测时卡死主线程。
    """
    values = result.get("values") or []
    verdict = result.get("result", "—")
    if not values:
        return [f"Z轴分中误差总判定：{verdict}", "无慢探数据"]

    count = int(result.get("count") or len(values))
    planned = result.get("planned_count")
    count_text = f"{count}/{planned}" if planned else str(count)
    limit = result.get("range_limit")
    half = result.get("half_limit")
    within = result.get("within_count")
    ratio = result.get("range_ratio")
    lines = [
        f"Z轴分中误差总判定：{verdict}",
        (
            f"样本 {count_text}  半带宽合格 {within}/{count}"
            + (f"（|Δ均值| < {half:.4f}mm）" if half is not None else "")
        ),
        (
            f"均值={result.get('mean'):.4f}  中位数={result.get('median'):.4f}  "
            f"最小={result.get('min'):.4f}  最大={result.get('max'):.4f}"
        ),
        (
            f"极差={result.get('range_error'):.4f}mm  标准差={result.get('stdev'):.4f}mm  "
            f"3σ={result.get('sigma3'):.4f}mm  最大|Δ均值|={result.get('max_abs_dev'):.4f}mm"
        ),
    ]
    extra = ""
    if ratio is not None:
        extra += f"极差/标准={ratio:.2f}  "
    if limit is not None:
        extra += f"(标准<{limit}mm)"
    if extra:
        lines.append(extra.strip())
    start_z = result.get("start_z")
    if start_z is not None:
        lines.append(f"起点机械Z={float(start_z):.4f}")
    if not include_samples:
        return lines
    values = result.get("values") or []
    total = len(values)
    limit_n = max(0, int(sample_limit))
    offset = max(0, total - limit_n) if limit_n else 0
    if offset:
        lines.append(f"—— 逐次慢探（最近{total - offset}次 / 共{total}次）——")
    else:
        lines.append("—— 逐次慢探 ——")
    for row in iter_z_centering_sample_rows(result, offset=offset):
        mark = f"  {row['mark']}" if row.get("mark") else ""
        lines.append(
            f"第{row['index']}次  Z={row['z']:.4f}  "
            f"Δ均值={row['delta_mean']:+.4f}  Δ首次={row['delta_first']:+.4f}  "
            f"{row.get('verdict', '—')}{mark}"
        )
    return lines


class ZCenteringRepeatController(QObject):
    """只做 Z 向双段分中探测，统计多次慢探极差与精度。"""

    progress = Signal(str)
    stats_changed = Signal(dict)
    finished = Signal(dict)

    class Stage:
        """双段探针快探/慢探/回程阶段常量。"""

        FAST = "FAST"
        SLOW = "SLOW"
        RETURN = "RETURN"
        STROKE = "STROKE"

    def __init__(self, executor: CommandExecutor):
        """初始化 Z 轴分中重复性控制器。"""
        super().__init__()
        self.executor = executor
        self.running = False
        self.stage = self.Stage.FAST
        self.total = 10
        self.current = 0
        self.range_limit = 0.005
        self.values: list[float] = []
        self.start_z = 0.0
        self.safe_z = 6
        self.backoff = 1
        self.fast_feed = 300
        self.slow_feed = 30
        self.last_result: dict = {}
        self._slow_arm_mono = 0.0
        # 每次慢探回到起点后，收/放探针的轮数。0 表示不伸缩。
        self.stroke_count = 0
        self._stroke = ""
        self._stroke_t0 = 0.0
        self._stroke_i = 0
        self._after_stroke = "next"

    def start(
        self,
        times: int = 10,
        range_limit: float = 0.005,
        stroke_count: int = 0,
    ) -> None:
        """从当前位置反复做 Z 快探+慢探，times 为慢探次数。"""
        if self.running:
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("请先连接设备")
            return

        self.running = True
        self.total = max(1, int(times))
        self.range_limit = max(1e-6, float(range_limit))
        self.current = 0
        self.values = []
        self.stage = self.Stage.FAST
        self.last_result = {}
        self._slow_arm_mono = 0.0
        self.stroke_count = max(0, int(stroke_count))
        self._stroke = ""
        self._stroke_t0 = 0.0
        self._stroke_i = 0
        self._after_stroke = "next"
        self.start_z = float(getattr(machstate, "mpos_z", 0.0) or 0.0)
        if not mpos_z_is_usable(self.start_z):
            self.progress.emit(
                f"开始Z轴分中误差测试：{self.total}次，极差标准<{self.range_limit}mm，"
                f"起点机械Z尚未刷新(记{self.start_z:.4f})，抬刀将按慢探表面计算"
            )
        else:
            self.progress.emit(
                f"开始Z轴分中误差测试：{self.total}次，极差标准<{self.range_limit}mm，"
                f"起点 Z{self.start_z:.4f}"
            )
        if self.stroke_count > 0:
            self.progress.emit(
                f"每次分中回到起点后伸缩探针 {self.stroke_count} 次（M121 收起 + M122 放下）"
            )
        self._begin_probe()

    def on_probe(self, x, y, z) -> None:
        """收到 [PROBE:] 后按快探/慢探推进；只采用慢探 Z。"""
        if not self.running:
            return
        if self.stage == self.Stage.STROKE:
            return
        if self.stage == self.Stage.FAST:
            self._slow_arm_mono = time.monotonic()
            self.executor.enqueue_list(
                [
                    f"G91 G0 Z{self.backoff}",
                    f"G91 G38.2 Z-20 F{self.slow_feed}",
                ]
            )
            self.stage = self.Stage.SLOW
            return
        if self.stage != self.Stage.SLOW:
            return
        if probe_event_is_echo(self._slow_arm_mono):
            return

        zf = float(z)
        adopted = adopt_start_z_from_probe(self.start_z, zf, self.backoff)
        if abs(adopted - float(self.start_z)) > 1e-6:
            self.progress.emit(
                f"起点机械Z不可用(曾记{float(self.start_z):.4f})，"
                f"已改为表面上方 Z{adopted:.4f}"
            )
            self.start_z = adopted
        self.values.append(zf)
        self.current = len(self.values)
        self.stage = self.Stage.RETURN
        if self.current == 1 or self.current % 10 == 0 or self.current >= self.total:
            self.progress.emit(
                f"Z轴分中 第 {self.current}/{self.total} 次慢探：{float(z):.4f}"
            )
        self.stats_changed.emit(
            compute_z_centering_stats(
                self.values,
                self.range_limit,
                expected_count=self.total,
                final=False,
                start_z=self.start_z,
                include_samples=False,
            )
        )
        self._return_to_start()
        self._after_stroke = "finish" if self.current >= self.total else "next"
        QTimer.singleShot(50, self._wait_and_begin_next)

    def stop(self) -> None:
        """中止测试并按已停止收尾。"""
        if not self.running:
            return
        if self.executor is not None:
            try:
                self.executor.client.send_text("0x85")
            except Exception:
                pass
            self.executor.clear()
        self._finish(stopped=True)

    def _begin_probe(self) -> None:
        """从当前高度发起 Z 快探。伸缩在每次慢探回到起点之后。"""
        if self.current == 0 or (self.current + 1) % 10 == 0:
            self.progress.emit(f"开始第 {self.current + 1}/{self.total} 次 Z 探测")
        self._enqueue_fast_probe()

    def _enqueue_fast_probe(self) -> None:
        """发起 Z 向快探。"""
        self.stage = self.Stage.FAST
        self._stroke = ""
        self.executor.enqueue(f"G91 G38.2 Z-100 F{self.fast_feed}")

    def _start_stroke(self, which: str) -> None:
        """which=up 发 M121，down 发 M122，然后等 MS.PM 到位。"""
        self.stage = self.Stage.STROKE
        self._stroke = which
        cmd = "M121" if which == "up" else "M122"
        label = "收探针" if which == "up" else "下探针"
        self.progress.emit(
            f"第 {self.current}/{self.total} 次分中后伸缩 "
            f"{self._stroke_i + 1}/{self.stroke_count}：{label}({cmd})"
        )
        self.executor.enqueue(cmd)
        self._stroke_t0 = time.monotonic()
        QTimer.singleShot(80, self._wait_stroke)

    def _wait_stroke(self) -> None:
        """等探针升到 MS.PM=0 或降到 MS.PM=1，再进入下一步。"""
        if not self.running or self.stage != self.Stage.STROKE:
            return
        if executor_has_pending(self.executor):
            QTimer.singleShot(80, self._wait_stroke)
            return
        from common.ms_verify import MS_PM, is_probe_fault, ms_bit_label
        from common.state import get_ms_bit

        val = get_ms_bit(MS_PM)
        if is_probe_fault(val):
            self.progress.emit(f"探针伸缩故障：{ms_bit_label(MS_PM, val)}")
            self._finish(stopped=True)
            return
        want = 0 if self._stroke == "up" else 1
        if val == want:
            if self._stroke == "up":
                self._start_stroke("down")
            else:
                self._stroke_i += 1
                if self._stroke_i < self.stroke_count:
                    self._start_stroke("up")
                elif self._after_stroke == "finish":
                    self._finish(stopped=False)
                else:
                    self._enqueue_fast_probe()
            return
        if time.monotonic() - self._stroke_t0 > 20.0:
            self.progress.emit(
                f"探针伸缩超时：当前 {ms_bit_label(MS_PM, val)}，期望 MS.PM={want}"
            )
            self._finish(stopped=True)
            return
        QTimer.singleShot(80, self._wait_stroke)

    def _return_to_start(self) -> None:
        """抬刀后回到点击开始时的机械 Z，保证每轮起点一致。"""
        self.executor.enqueue_list(
            g53_z_lift_cmds(
                start_z=self.start_z,
                surface_z=self.values[-1] if self.values else None,
                extra=self.safe_z,
                return_to_start=True,
            )
        )

    def _wait_and_begin_next(self) -> None:
        """等执行器空闲后再启动下一轮 Z 探测。"""
        if not self.running:
            return
        if executor_has_pending(self.executor):
            QTimer.singleShot(80, self._wait_and_begin_next)
            return
        if self.stroke_count > 0:
            self._stroke_i = 0
            self._start_stroke("up")
            return
        if self._after_stroke == "finish":
            self._finish(stopped=False)
            return
        self._begin_probe()

    def _finish(self, stopped: bool = False) -> None:
        """汇总极差/精度并发出结果。"""
        if not self.running and self.last_result:
            return
        if self.executor is not None and not stopped:
            cmds = g53_z_lift_cmds(
                start_z=self.start_z,
                surface_z=self.values[-1] if self.values else None,
                extra=self.safe_z,
            )
            self.progress.emit(f"抬刀 {' '.join(cmds)}")
            self.executor.enqueue_list(cmds)
        if not stopped and executor_has_pending(self.executor):
            self._pending_finish_stopped = False
            QTimer.singleShot(80, self._wait_then_emit_z_finish)
            return
        self._emit_z_finish(stopped=stopped)

    def _wait_then_emit_z_finish(self) -> None:
        """抬刀完成后再通知套件进下一层。"""
        if not self.running:
            return
        if executor_has_pending(self.executor):
            QTimer.singleShot(80, self._wait_then_emit_z_finish)
            return
        self._emit_z_finish(stopped=False)

    def _emit_z_finish(self, stopped: bool = False) -> None:
        """真正发出层1 finished。"""
        if not self.running and self.last_result:
            return
        result = compute_z_centering_stats(
            self.values,
            self.range_limit,
            expected_count=self.total,
            stopped=stopped,
            start_z=self.start_z,
            include_samples=False,
        )
        self.last_result = result
        self.running = False
        self.stage = self.Stage.FAST
        self.progress.emit("—— Z轴分中误差统计 ——")
        if result.get("detail"):
            self.progress.emit(str(result["detail"]))
        self.progress.emit(f"Z轴分中极差总判定(标准<{self.range_limit}mm)：{result['result']}")
        # 收尾只走 finished，避免与 stats_changed 各刷一遍整表
        self.finished.emit(result)


class ZWorkZeroReprobeController(QObject):
    """层3：换刀 → G53 抬离刀库 → G54 X0 Y0 → 还刀 T0 → 再下探针探 Z。

    取刀后主轴还在刀库，不能发 G54 Z：工件 Z10/Z2 会在刀库里往下扎。
    也不能带着刀走到工件 Z2 再 M122：刀长有误差时刀尖会先碰到工件。
    """

    progress = Signal(str)
    row_ready = Signal(dict)
    finished = Signal(dict)

    class State:
        """层3状态机阶段。"""

        IDLE = "IDLE"
        WAIT_TOOL = "WAIT_TOOL"
        WAIT_XY_SAFE = "WAIT_XY_SAFE"
        WAIT_RETURN = "WAIT_RETURN"
        WAIT_DEPLOY = "WAIT_DEPLOY"
        PROBE_FAST = "PROBE_FAST"
        PROBE_SLOW = "PROBE_SLOW"
        WAIT_LIFT = "WAIT_LIFT"

    def __init__(self, executor: CommandExecutor):
        """初始化换刀复探控制器。"""
        super().__init__()
        self.executor = executor
        self.running = False
        self.state = self.State.IDLE
        self.total = 50
        self.current = 0
        self.tools: list[int] = [1, 0]
        self.z_set = 0.0
        self.delta_limit = 0.02
        self.safe_z = 6.0
        self.backoff = 1
        self.fast_feed = 300
        self.slow_feed = 30
        self.approach_work_z = 2.0
        self.park_work_z = 10.0
        # 换刀后主轴还在刀库：先抬到该机床 Z，再走 XY。与主窗口「工件回零」一致。
        self.machine_clear_z = -10.0
        self.tool_timeout_s = 90.0
        self.rows: list[dict] = []
        self.last_tool_length: float | None = None
        self._target_tool = 0
        self._tool_wait_started = 0.0
        self._idle_started = 0.0
        self._slow_arm_mono = 0.0
        self.last_result: dict = {}

    def start(
        self,
        *,
        cycles: int,
        tools: list[int],
        z_set: float,
        delta_limit: float,
    ) -> None:
        """从已设好的 G54 开始循环：换刀 → 回 XY0（安全高度）→ 还刀 → 下探针复探。"""
        if self.running:
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("请先连接设备")
            return
        nums = [int(n) for n in (tools or []) if 0 <= int(n) <= 99]
        if not nums:
            self.progress.emit("换刀号无效")
            self.finished.emit({"result": "NG", "detail": "换刀号无效", "rows": []})
            return
        self.running = True
        self.total = max(1, int(cycles))
        self.tools = nums
        self.z_set = float(z_set)
        self.delta_limit = max(1e-6, float(delta_limit))
        self.current = 0
        self.rows = []
        self.last_result = {}
        self.last_tool_length = None
        self._slow_arm_mono = 0.0
        self.state = self.State.IDLE
        self.progress.emit(
            f"开始层3闭环：{self.total} 轮，刀号 {','.join(f'T{n}' for n in self.tools)}，"
            f"设零Z={self.z_set:.4f}，ΔZ阈值<{self.delta_limit}mm"
        )
        self._begin_round()

    def on_probe(self, x, y, z) -> None:
        """只处理本控制器处于快探/慢探时的 [PROBE:]。"""
        if not self.running:
            return
        if self.state == self.State.PROBE_FAST:
            self._slow_arm_mono = time.monotonic()
            self.executor.enqueue_list(
                [
                    f"G91 G0 Z{self.backoff}",
                    f"G91 G38.2 Z-20 F{self.slow_feed}",
                ]
            )
            self.state = self.State.PROBE_SLOW
            return
        if self.state != self.State.PROBE_SLOW:
            return
        if probe_event_is_echo(self._slow_arm_mono):
            return
        from common.state import machstate
        from utils.z_centering_stress import build_layer3_row

        z_reprobe = float(z)
        wpos_z = float(getattr(machstate, "wpos_z", 0.0) or 0.0)
        row = build_layer3_row(
            round_no=self.current,
            tool=self._target_tool,
            z_set=self.z_set,
            z_reprobe=z_reprobe,
            delta_limit=self.delta_limit,
            tool_length=self.last_tool_length,
            wpos_z=wpos_z,
        )
        self.rows.append(row)
        self.progress.emit(
            f"层3 第 {self.current}/{self.total} 轮 T{self._target_tool} "
            f"复探Z={z_reprobe:.4f} ΔZ={row['delta_z']:+.4f} {row['verdict']}"
        )
        self.row_ready.emit(row)
        self.executor.enqueue_list(
            [
                f"G91 G0 Z{self.safe_z}",
                "M121",
            ]
        )
        self.state = self.State.WAIT_LIFT
        self._idle_started = time.monotonic()
        QTimer.singleShot(50, self._wait_lift_then_next)

    def on_dollar_params(self, values: dict[int, float]) -> None:
        """从 ``$201`` 回包刷新刀长。"""
        if not values:
            return
        if 201 in values:
            try:
                self.last_tool_length = float(values[201])
            except (TypeError, ValueError):
                pass

    def stop(self) -> None:
        """中止层3并急停。"""
        if not self.running:
            return
        if self.executor is not None:
            try:
                self.executor.client.send_text("0x85")
            except Exception:
                pass
            self.executor.clear()
        self._finish(stopped=True)

    def _begin_round(self) -> None:
        """收探针并换下一把刀。"""
        if not self.running:
            return
        if self.current >= self.total:
            self._finish()
            return
        self.current += 1
        self._target_tool = self.tools[(self.current - 1) % len(self.tools)]
        self.last_tool_length = None
        self.progress.emit(
            f"层3 第 {self.current}/{self.total} 轮：M121 后换 T{self._target_tool}"
        )
        self.executor.enqueue("M121")
        self.executor.enqueue(f"T{self._target_tool}")
        self.state = self.State.WAIT_TOOL
        self._tool_wait_started = time.monotonic()
        QTimer.singleShot(80, self._wait_tool)

    def _wait_tool(self) -> None:
        """等换刀结束且刀号变为目标。"""
        if not self.running or self.state != self.State.WAIT_TOOL:
            return
        if time.monotonic() - self._tool_wait_started > self.tool_timeout_s:
            self._fail(f"换刀超时：期望 T{self._target_tool}")
            return
        from common.state import machstate

        if str(getattr(machstate, "idle_status", "") or "").strip().lower() == "alarm":
            self._fail(f"换刀中报警 {getattr(machstate, 'alarm_code', 0)}")
            return
        if self.executor.waiting:
            QTimer.singleShot(80, self._wait_tool)
            return
        if int(getattr(machstate, "tool_number", -1)) != int(self._target_tool):
            QTimer.singleShot(80, self._wait_tool)
            return
        self.executor.enqueue("$201")
        self.state = self.State.WAIT_XY_SAFE
        self._idle_started = time.monotonic()
        QTimer.singleShot(50, self._wait_xy_then_return)

    def _cmds_leave_magazine(self) -> list[str]:
        """换刀/还刀后先 G53 抬离刀库，再 G54 走 X0 Y0；此时不得降工件 Z。"""
        return [
            f"G53 G90 G0 Z{self.machine_clear_z:.3f}",
            "G54 G90 G0 X0 Y0",
        ]

    def _enqueue_deploy_probe(self) -> None:
        """还刀后离开刀库，再下探针，最后才降到接近高度。"""
        self.progress.emit(
            f"层3 离开刀库后下探针：G53 Z{self.machine_clear_z:g} → G54 X0 Y0，"
            f"M122，再 Z{self.approach_work_z:g} 探 Z"
        )
        cmds = self._cmds_leave_magazine() + [
            "M122",
            f"G54 G90 G0 Z{self.approach_work_z:.3f}",
        ]
        self.executor.enqueue_list(cmds)
        self.state = self.State.WAIT_DEPLOY
        self._idle_started = time.monotonic()
        QTimer.singleShot(50, self._wait_then_probe)

    def _wait_xy_then_return(self) -> None:
        """取刀后先抬离刀库再回 XY0；有刀则还刀，空刀再下探针。"""
        if not self.running or self.state != self.State.WAIT_XY_SAFE:
            return
        if time.monotonic() - self._idle_started > 30.0:
            self._fail("等待 $201 超时")
            return
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_xy_then_return)
            return
        self.progress.emit(
            f"层3 取刀后先 G53 Z{self.machine_clear_z:g} 离开刀库，再 G54 X0 Y0，"
            f"不在刀库位置降工件 Z"
        )
        self.executor.enqueue_list(self._cmds_leave_magazine())
        if int(self._target_tool) != 0:
            self.state = self.State.WAIT_RETURN
            self._idle_started = time.monotonic()
            QTimer.singleShot(50, self._wait_then_return_tool)
            return
        self.state = self.State.WAIT_DEPLOY
        self._idle_started = time.monotonic()
        QTimer.singleShot(50, self._wait_xy_then_deploy)

    def _wait_then_return_tool(self) -> None:
        """安全高度到位后还刀 T0。"""
        if not self.running or self.state != self.State.WAIT_RETURN:
            return
        if time.monotonic() - self._idle_started > 120.0:
            self._fail("回工件零超时")
            return
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_then_return_tool)
            return
        self.progress.emit("层3 先还刀 T0，再下探针探 Z")
        self.executor.enqueue("T0")
        self._tool_wait_started = time.monotonic()
        QTimer.singleShot(80, self._wait_return_tool)

    def _wait_return_tool(self) -> None:
        """等还刀到 T0。"""
        if not self.running or self.state != self.State.WAIT_RETURN:
            return
        if time.monotonic() - self._tool_wait_started > self.tool_timeout_s:
            self._fail("还刀超时：期望 T0")
            return
        from common.state import machstate

        if str(getattr(machstate, "idle_status", "") or "").strip().lower() == "alarm":
            self._fail(f"还刀中报警 {getattr(machstate, 'alarm_code', 0)}")
            return
        if self.executor.waiting:
            QTimer.singleShot(80, self._wait_return_tool)
            return
        if int(getattr(machstate, "tool_number", -1)) != 0:
            QTimer.singleShot(80, self._wait_return_tool)
            return
        self._enqueue_deploy_probe()

    def _wait_xy_then_deploy(self) -> None:
        """本轮已是 T0：安全高度到位后直接下探针。"""
        if not self.running or self.state != self.State.WAIT_DEPLOY:
            return
        if time.monotonic() - self._idle_started > 120.0:
            self._fail("回工件零超时")
            return
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_xy_then_deploy)
            return
        self._enqueue_deploy_probe()

    def _wait_then_probe(self) -> None:
        """探针下到位后再发 Z 快探。"""
        if not self.running or self.state != self.State.WAIT_DEPLOY:
            return
        if time.monotonic() - self._idle_started > 120.0:
            self._fail("下探针超时")
            return
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_then_probe)
            return
        self.state = self.State.PROBE_FAST
        self.executor.enqueue(f"G91 G38.2 Z-100 F{self.fast_feed}")

    def _wait_lift_then_next(self) -> None:
        """抬刀收探针后再开下一轮。"""
        if not self.running or self.state != self.State.WAIT_LIFT:
            return
        if time.monotonic() - self._idle_started > 60.0:
            self._fail("复探后抬刀超时")
            return
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_lift_then_next)
            return
        self._begin_round()

    def _fail(self, detail: str) -> None:
        """记失败并收尾。"""
        self.progress.emit(f"层3 失败：{detail}")
        self._finish(result="NG", detail=detail)

    def _finish(self, stopped: bool = False, result: str | None = None, detail: str = "") -> None:
        """汇总层3并发出 finished。"""
        if not self.running and self.last_result:
            return
        from utils.z_centering_stress import summarize_layer3

        summary = summarize_layer3(self.rows, self.delta_limit)
        if stopped:
            summary["result"] = "STOPPED"
            summary["detail"] = detail or "已停止"
        elif result:
            summary["result"] = result
            summary["detail"] = detail
        else:
            summary["detail"] = detail
        if len(self.rows) < self.total and summary["result"] == "OK" and not stopped:
            summary["result"] = "NG"
            summary["detail"] = f"仅完成 {len(self.rows)}/{self.total}"
        self.last_result = summary
        self.running = False
        self.state = self.State.IDLE
        self.progress.emit(
            f"层3 结束：{summary['result']}（{summary.get('ok_count', 0)}/"
            f"{summary.get('count', 0)} OK，最大|ΔZ|="
            f"{summary['max_abs_delta'] if summary.get('max_abs_delta') is not None else '—'}）"
        )
        self.finished.emit(summary)


_grating_scale_reader = None


def set_grating_scale_reader(reader):
    """由三轴模组页注入光栅尺读取函数：reader(axis) -> mm。"""
    global _grating_scale_reader
    _grating_scale_reader = reader


def grating_scale_is_ready() -> bool:
    """光栅尺读回调已注入且串口已打开（若可读到 is_open）。"""
    if _grating_scale_reader is None:
        return False
    owner = getattr(_grating_scale_reader, "__self__", None)
    is_open = getattr(owner, "is_open", None)
    if callable(is_open):
        try:
            return bool(is_open())
        except Exception:
            return False
    return True


def read_linear_scale_mm(axis: str) -> float:
    """
    光栅尺读数（mm）。axis 为 X / Y / Z，与 G53 机械坐标同向时可与目标点比对。
    需在「光栅尺功能」页打开串口后，由界面注册读取回调。
    """
    a = (axis or "X").strip().upper()
    if a not in ("X", "Y", "Z"):
        raise ValueError(f"无效轴: {a}")
    if _grating_scale_reader is None:
        raise RuntimeError("请先在「光栅尺功能」页打开光栅尺串口")
    return _grating_scale_reader(a)


#三轴精度控制
class XAbsG53RepeatController(QObject):
    """
    G53 行程：X/Y 为 0～−200 mm（步距 25，表头 9 列）；Z 为 0～−100 mm（步距 25，表头 5 列）。
    每个来回：负向从 0 走到最远，**不在 0 读光栅**，在 −25～−200（或 Z 的 −25～−100）各读；
    正向从最远回到 0，**不在最远端读光栅**，在 −175～0（或 Z 的 −75～0）各读，**到 0 读**。
    5 个来回共 10 行原始数据（每行每向少一格：负向缺表头 0 列、正向缺表头最大行程列）。全程 G53 G90 G21 G1。
    """

    # 流程日志文本，供界面追加显示
    progress = Signal(str)
    # 某格刚读到光栅值时发出 (行, 列, 读数 mm)，用于实时刷新表格
    cell_measured = Signal(int, int, float)
    # 全部测完：发出 (轴名, 10×N 原始表；stats 含 minus/plus 各四项指标，单位 mm)
    finished = Signal(str, list, dict)

    # 表格下方 8 行统计标签文案（方向, 指标键, 中文方向, 中文指标名）
    STAT_SUMMARY_SPECS = (
        ("minus", "avg_positioning", "负向", "平均定位精度"),
        ("minus", "max_positioning", "负向", "最大定位精度"),
        ("minus", "avg_repeat", "负向", "平均重复定位精度"),
        ("minus", "max_repeat", "负向", "最大重复定位精度"),
        ("plus", "avg_positioning", "正向", "平均定位精度"),
        ("plus", "max_positioning", "正向", "最大定位精度"),
        ("plus", "avg_repeat", "正向", "平均重复定位精度"),
        ("plus", "max_repeat", "正向", "最大重复定位精度"),
    )

    # X/Y：表头刻度（mm），对应 G53 坐标 0, −25, …, −200
    STEP_MM_XY = (0, 25, 50, 75, 100, 125, 150, 175, 200)
    # Z：表头刻度（mm），对应 G53 0, −25, …, −100
    STEP_MM_Z = (0, 25, 50, 75, 100)
    # 界面表格最大列数（与 XY 列数一致，用于初次建表）
    MAX_NUM_COLS = 9
    # 来回次数（5 个来回 → 5 行负向 + 5 行正向）
    NUM_ROUND_TRIPS = 5
    # G4 停顿（毫秒）：本机 G4 P 为毫秒，如 G4 P800 表示停 800 ms；须与 G1 **分两次入队**，
    # 等 G1 idle 后再发 G4，再等 G4 idle 后采样。若与 G1 同批发送，idle 可能早于真实停稳。
    SETTLE_DWELL_MS = 800
    # 光栅原始数据行数（仅前 10 行）
    RAW_ROWS = 10
    # 表格数据行数（与 ROW_LABELS 一致；统计在表格外标签显示）
    TOTAL_ROWS = 10

    # 表格左侧行标题（与 UI 一致）
    ROW_LABELS = (
        "第1组(－)：",
        "第2组(－)：",
        "第3组(－)：",
        "第4组(－)：",
        "第5组(－)：",
        "第1组（+）：",
        "第2组（+）：",
        "第3组（+）：",
        "第4组（+）：",
        "第5组（+）：",
    )

    def __init__(self, executor: CommandExecutor):
        """初始化 G53 行程重复定位测试控制器。"""
        super().__init__()
        # 下发 G 代码的执行器（与设备队列对接）
        self.executor = executor
        # 测试状态机是否在运行（防重复 start）
        self.running = False
        # 当前阶段："idle" 未测；"g53_zero" 先回 G53 0；"cycle" 负向/正向循环
        self.phase = "idle"
        # 前 RAW_ROWS 行：每格为光栅读数 mm，未测为 None
        self.raw: list[list[float | None]] = []
        # 当前 G1 进给 F（mm/min）
        self._feed_mm_min: float = 1500.0
        # 当前测试轴 "X" / "Y" / "Z"
        self._axis: str = "X"
        # 当前第几来回（0～NUM_ROUND_TRIPS-1）
        self._round: int = 0
        # True=负向腿（0→最远）；False=正向腿（最远→0）
        self._leg_minus: bool = True
        # 当前腿内第几步移动（0～_num_cols-1），与 _current_col 一起定位目标列
        self._step: int = 0
        # 刚执行完移动、即将判定读数的那列表格列索引（0 对应表头 0 mm）
        self._pending_col: int = 0
        # 当前轴表格列数（= len(_step_mm)）
        self._num_cols: int = len(self.STEP_MM_XY)
        # 当前轴各列表头刻度（mm），与列索引一一对应
        self._step_mm: tuple[int, ...] = self.STEP_MM_XY
        # 当前步：先等 G1 完成(await_motion)，再发 G4 等停稳(await_dwell)，最后 None 时采数
        self._settle_phase: str | None = None

    @classmethod
    def steps_for_axis(cls, axis: str) -> tuple[int, ...]:
        """按轴返回表头行程刻度元组：Z 用 STEP_MM_Z，其余用 STEP_MM_XY。"""
        ax = (axis or "X").strip().upper()
        if ax == "Z":
            return cls.STEP_MM_Z
        return cls.STEP_MM_XY

    def _cmd_line_axis(self, coord: float) -> str:
        """拼一条单轴 G53 G90 G21 G1 直线指令（毫米、当前 F）。"""
        return (
            f"G53 G90 G21 G1 {self._axis}{coord:.4f} "
            f"F{self._feed_mm_min:.0f}"
        )

    @staticmethod
    def format_stat_mm(v: float | None) -> str:
        """将统计值格式化为毫米字符串；无有效数据时返回 —。"""
        if v is None:
            return "—"
        return f"{v:.4f}"

    def _metrics_for_row_block(self, r0: int, r1: int) -> dict[str, float | None]:
        """
        同一方向 NUM_ROUND_TRIPS 行；只统计「该列上均有读数」的列 j。
        该列名义值取表头刻度 self._step_mm[j]（与示例 25、50、75 列一致）。

        平均/最大重复定位精度：
        - 每列极差 R_j = max(读数) − min(读数)
        - 平均重复定位精度 = Σ_j R_j / 列数
        - 最大重复定位精度 = max_j R_j

        平均/最大定位精度：
        - 每列 L_j = (Σ_i |读数_ij − 名义_j|) / NUM_ROUND_TRIPS
        - 平均定位精度 = Σ_j L_j / 列数
        - 最大定位精度 = max_j L_j
        （读数需与表头同一数值约定，名义即表头刻度 mm。）
        """
        per_col_repeat: list[float] = []
        per_col_mean_abs_nominal: list[float] = []

        for j in range(self._num_cols):
            vals: list[float] = []
            for r in range(r0, r1):
                x = self.raw[r][j]
                if x is not None:
                    vals.append(float(x))
            if len(vals) != self.NUM_ROUND_TRIPS:
                continue
            nominal = float(self._step_mm[j])
            per_col_repeat.append(max(vals) - min(vals))
            per_col_mean_abs_nominal.append(
                sum(abs(v - nominal) for v in vals) / self.NUM_ROUND_TRIPS
            )

        if not per_col_repeat:
            return {
                "avg_positioning": None,
                "max_positioning": None,
                "avg_repeat": None,
                "max_repeat": None,
            }
        n = len(per_col_repeat)
        return {
            "avg_positioning": sum(per_col_mean_abs_nominal) / n,
            "max_positioning": max(per_col_mean_abs_nominal),
            "avg_repeat": sum(per_col_repeat) / n,
            "max_repeat": max(per_col_repeat),
        }

    def _build_stats_payload(self) -> dict[str, dict[str, float | None]]:
        """负向 5 行 + 正向 5 行各生成一组四项指标。"""
        return {
            "minus": self._metrics_for_row_block(0, self.NUM_ROUND_TRIPS),
            "plus": self._metrics_for_row_block(
                self.NUM_ROUND_TRIPS, self.RAW_ROWS
            ),
        }

    def start(self, axis: str = "X", feed_mm_min: float = 1500.0):
        """启动测试：回 G53 0 后进入多来回负向/正向步进与读数。"""
        if not executor_is_connected(self.executor):
            self.progress.emit("请先连接设备")
            return
        if self.running:
            self.progress.emit("G53 行程重复测试已在运行中")
            return
        if not grating_scale_is_ready():
            self.progress.emit("请先在生产测试「光栅尺」页打开光栅尺串口")
            self.finished.emit((axis or "X").strip().upper() or "X", [], {})
            return
        ax = (axis or "X").strip().upper()
        if ax not in ("X", "Y", "Z"):
            self.progress.emit(f"无效轴 {axis!r}，已使用 X")
            ax = "X"

        try:
            f = float(feed_mm_min)
        except (TypeError, ValueError):
            self.progress.emit("进给速度无效，已使用 1500 mm/min")
            f = 1500.0
        if f <= 0:
            self.progress.emit("进给速度须大于 0，已使用 1500 mm/min")
            f = 1500.0

        self._axis = ax
        self._step_mm = self.steps_for_axis(ax)
        self._num_cols = len(self._step_mm)
        self._feed_mm_min = f
        self.raw = [[None] * self._num_cols for _ in range(self.RAW_ROWS)]
        self._round = 0
        self._leg_minus = True
        self._step = 0
        self._settle_phase = None

        self.running = True
        self.phase = "g53_zero"
        span = self._step_mm[-1]
        self.progress.emit(
            f"开始 {self._axis} 轴 G53 0～−{span} mm（步距 25；负向不读 0、读至末端；"
            f"正向不读末端、读至 0；每向各 {self._num_cols - 1} 次光栅）×5 来回，"
            f"F={self._feed_mm_min:.0f} mm/min"
        )
        self.executor.enqueue(self._cmd_line_axis(0.0))
        QTimer.singleShot(50, self._wait_idle)

    def _wait_idle(self):
        """轮询执行器直到空闲，再进入 _advance（避免移动未完成就读光栅）。"""
        if not self.running:
            return
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_idle)
            return
        self._advance()

    def _current_col(self) -> int:
        """当前腿、当前步对应的表格列索引（负向 0→大，正向 大→0）。"""
        if self._leg_minus:
            return self._step
        return self._num_cols - 1 - self._step

    def _issue_move_to_current_target(self):
        """下发单段 G1；采样在 G1 idle → G4 idle 后由 _advance(cycle) 执行。"""
        col = self._current_col()
        self._pending_col = col
        coord = -float(self._step_mm[col])
        leg_txt = "负向" if self._leg_minus else "正向"
        self.progress.emit(
            f"第 {self._round + 1}/{self.NUM_ROUND_TRIPS} 来回 {leg_txt} "
            f"步 {self._step + 1}/{self._num_cols} → G53 {self._axis}={coord:.2f} mm "
            f"F={self._feed_mm_min:.0f}"
        )
        self._settle_phase = "await_motion"
        self.executor.enqueue(self._cmd_line_axis(coord))
        QTimer.singleShot(50, self._wait_idle)

    def _should_read_at_pending(self) -> bool:
        """负向：不在表头 0 mm 处读；正向：不在表头最大行程列读（负向与正向此前逻辑对调）。"""
        col = self._pending_col
        if self._leg_minus:
            return col > 0
        return col < self._num_cols - 1

    def _abort(self, reason: str) -> None:
        """中止测试并回报失败，避免异常后一直停在「运行中」。"""
        self.progress.emit(reason)
        self.running = False
        self.phase = "idle"
        self._settle_phase = None
        try:
            self.executor.clear()
        except Exception:
            pass
        self.finished.emit(self._axis, [], {})

    def _sample_pending_cell(self, row: int, col: int) -> bool:
        """读光栅写入 raw；失败则 abort 并返回 False。"""
        try:
            v = read_linear_scale_mm(self._axis)
        except Exception as e:
            self._abort(f"光栅尺读取失败: {e}")
            return False
        self.raw[row][col] = v
        self.cell_measured.emit(row, col, v)
        self.progress.emit(
            f"{self.ROW_LABELS[row]} 列 {self._step_mm[col]} mm 光栅: {v:.6f} mm"
        )
        return True

    def _begin_minus_leg(self) -> None:
        """开始负向腿：已在 G53 0，跳过原地空走，直接去 −25。"""
        self._leg_minus = True
        self._step = 0
        self._pending_col = 0
        row = self._round
        self.progress.emit(
            f"{self.ROW_LABELS[row]} 负向起点 "
            f"{self._step_mm[0]} mm（G53 {self._axis}=0）已到位，不读光栅、不重复移动"
        )
        self._step = 1
        self._issue_move_to_current_target()

    def _begin_plus_leg(self) -> None:
        """开始正向腿：已在最远端，跳过原地空走，直接回退一档。"""
        self._leg_minus = False
        self._step = 0
        self._pending_col = self._num_cols - 1
        row = self.NUM_ROUND_TRIPS + self._round
        far = self._step_mm[self._pending_col]
        self.progress.emit(
            f"{self.ROW_LABELS[row]} 正向末端 "
            f"{far} mm（G53 {self._axis}={-float(far):.2f}）已到位，不读光栅、不重复移动"
        )
        self._step = 1
        self._issue_move_to_current_target()

    def _advance(self):
        """状态推进：先完成回零阶段，再在 cycle 里读数、切步、切腿或结束。"""
        if not self.running:
            return

        if self.phase == "g53_zero":
            self.progress.emit(f"已到 G53 {self._axis}0，开始第 1 来回负向逐点定位")
            self.phase = "cycle"
            self._begin_minus_leg()
            return

        if self.phase == "cycle":
            # 严格两拍：G1 完成 → 发 G4 → G4 完成后再读表，避免 idle 早于真实轨迹/停顿结束
            if self._settle_phase == "await_motion":
                self._settle_phase = "await_dwell"
                self.executor.enqueue(f"G4 P{self.SETTLE_DWELL_MS}")
                self.progress.emit(
                    f"G1 到位，G4 P{self.SETTLE_DWELL_MS}（{self.SETTLE_DWELL_MS} ms）后采样 "
                    f"（{self._axis} 列 {self._step_mm[self._pending_col]} mm）"
                )
                QTimer.singleShot(50, self._wait_idle)
                return

            if self._settle_phase != "await_dwell":
                return

            self._settle_phase = None

            col = self._pending_col
            row = self._round if self._leg_minus else self.NUM_ROUND_TRIPS + self._round
            if self._should_read_at_pending():
                if not self._sample_pending_cell(row, col):
                    return
            else:
                if self._leg_minus:
                    self.progress.emit(
                        f"{self.ROW_LABELS[row]} 负向起点 "
                        f"{self._step_mm[col]} mm（G53 {self._axis}=0）不读光栅"
                    )
                else:
                    self.progress.emit(
                        f"{self.ROW_LABELS[row]} 正向末端 "
                        f"{self._step_mm[col]} mm（G53 {self._axis}="
                        f"{-float(self._step_mm[col]):.2f}）不读光栅"
                    )

            if self._leg_minus:
                if self._step < self._num_cols - 1:
                    self._step += 1
                    self._issue_move_to_current_target()
                    return
                self._begin_plus_leg()
                return

            if self._step < self._num_cols - 1:
                self._step += 1
                self._issue_move_to_current_target()
                return

            self._round += 1
            if self._round >= self.NUM_ROUND_TRIPS:
                self._finish()
                return
            self.progress.emit(f"开始第 {self._round + 1}/{self.NUM_ROUND_TRIPS} 来回")
            self._begin_minus_leg()
            return

    def _finish(self):
        """停止运行态，拷贝原始表、计算负/正向四项统计，emit finished。"""
        self.running = False
        self.phase = "idle"
        full: list[list[float | None]] = [
            [self.raw[r][c] for c in range(self._num_cols)]
            for r in range(self.RAW_ROWS)
        ]
        stats = self._build_stats_payload()
        self.progress.emit(
            f"===== {self._axis} 轴 5 来回（负向/正向各 {self._num_cols - 1} 次读数）结束，"
            f"已计算表格外八项统计（mm）====="
        )
        self.finished.emit(self._axis, full, stats)
        self.progress.emit(f"{self._axis} 轴 G53 行程重复测试结束")

#回程间隙测试
class BacklashGapController(QObject):
    """
    回程间隙：表头刻度与 XAbsG53RepeatController 相同（X/Y 0～−200 mm 步距 25，表头 9 列；Z 0～−100，表头 5 列）。
    单轴 **一个来回** 共 2 行：**去程** 先到 G53 0，再逐档走到最大负行程；**回程** 从最大负行程逐档回到 G53 0。
    光栅测量与 G53 行程负向一致：**从表头 25 mm 列起测**，表头 0 mm 列不测（表格该列留空）。
    每测一档：G53 G90 主进给定位到 −表头刻度；再以 F50 做 G91 微动三步（停稳后采样）：
    **第一次步进 1 mm 读 R1** → **第二次步进 1 mm（不读）** → **返回 1 mm 读 R2**；
    去程为 −1、−1、+1 mm，回程为 +1、+1、−1 mm。表格记入 |R1−R2|（mm）。停稳与 XAbs 相同（G1 idle → G4 idle）。
    """

    # 流程日志文本，供界面追加显示
    progress = Signal(str)
    # 某格刚算出回程间隙时发出 (行, 列, |R1−R2| mm)，用于实时刷新表格
    cell_measured = Signal(int, int, float)
    # 全部测完：发出 (轴名, 2×N 原始表；stats 为空 dict，无表格外统计)
    finished = Signal(str, list, dict)

    # 表格数据行数（去程 1 行 + 回程 1 行）
    TOTAL_ROWS = 2
    # 表格左侧行标题（与 UI 一致）
    ROW_LABELS = ("去程（0→最大负行程）", "回程（最大负行程→0）")
    # 首测列索引：0 为表头 0 mm，不测；与 XAbs 负向「不在 0 读光栅」一致，从 25 mm（索引 1）起测
    FIRST_MEASURE_COL_IDX = 1
    # 微动探针进给 F（mm/min），用于 G91 ±1 mm 步进
    MICRO_FEED_MM_MIN = 50.0
    # 界面表格最大列数（与 XAbs XY 列数一致，用于初次建表）
    MAX_NUM_COLS = XAbsG53RepeatController.MAX_NUM_COLS

    def __init__(self, executor: CommandExecutor):
        """初始化回程间隙测试控制器。"""
        super().__init__()
        # 下发 G 代码的执行器（与设备队列对接）
        self.executor = executor
        # 测试状态机是否在运行（防重复 start）
        self.running = False
        # 当前阶段："idle" 未测；"g53_zero" 先回 G53 0；"cycle" 去程/回程逐档微动测间隙
        self.phase = "idle"
        # 2 行×N 列：每格为 |R1−R2| mm，未测为 None（0 mm 列恒为 None）
        self.raw: list[list[float | None]] = []
        # 主定位 G53 G1 进给 F（mm/min），由界面 500/1500/3000 选择
        self._feed_mm_min: float = 1500.0
        # 当前测试轴 "X" / "Y" / "Z"
        self._axis: str = "X"
        # 当前表格行：0=去程，1=回程
        self._row: int = 0
        # 当前表格列索引（0 对应表头 0 mm；实测从 FIRST_MEASURE_COL_IDX 起）
        self._col: int = 0
        # 当前轴表格列数（= len(_step_mm)）
        self._num_cols: int = 9
        # 当前轴各列表头刻度（mm），与列索引一一对应；G53 目标为 −刻度
        self._step_mm: tuple[int, ...] = XAbsG53RepeatController.STEP_MM_XY
        # 停稳节拍：先等 G1 完成(await_motion)，再发 G4 等停稳(await_dwell)，最后 None 时进入微动/读数
        self._settle_phase: str | None = None
        # 单档微动子状态："nominal" → "micro1"/"micro2"/"micro3"（方向见 _micro_probe_moves）
        self._probe_phase: str = "nominal"
        # 第一次步进 1 mm 停稳后的光栅读数 R1，供与返回 1 mm 后 R2 求差
        self._pending_r1: float = 0.0

    @classmethod
    def steps_for_axis(cls, axis: str) -> tuple[int, ...]:
        """按轴返回表头行程刻度元组（复用 XAbsG53RepeatController：Z 用 STEP_MM_Z，其余用 STEP_MM_XY）。"""
        return XAbsG53RepeatController.steps_for_axis(axis)

    @property
    def settle_dwell_ms(self) -> int:
        """G4 P 停顿时长（毫秒），与 XAbsG53RepeatController.SETTLE_DWELL_MS 一致。"""
        return int(XAbsG53RepeatController.SETTLE_DWELL_MS)

    def _cmd_main_axis(self, coord: float) -> str:
        """拼一条单轴 G53 G90 G21 G1 主定位指令（毫米、界面所选 F）。"""
        return (
            f"G53 G90 G21 G1 {self._axis}{coord:.4f} "
            f"F{self._feed_mm_min:.0f}"
        )

    def _cmd_micro_axis(self, delta_mm: float) -> str:
        """拼一条单轴 G91 G21 G1 微动指令（相对位移 mm、固定 F50）。"""
        return (
            f"G91 G21 G1 {self._axis}{delta_mm:+.4f} "
            f"F{self.MICRO_FEED_MM_MIN:.0f}"
        )

    def _micro_probe_moves(self) -> tuple[tuple[float, str], tuple[float, str], tuple[float, str]]:
        """
        单档三步微动 (Δmm, 日志标签)。
        去程（_row==0）：−1、−1、+1；回程（_row==1）：+1、+1、−1。
        第一次步进停稳后读 R1，第二次步进不读，返回 1 mm 停稳后读 R2。
        """
        if self._row == 0:
            return (
                (-1.0, "第 1 次 −1 mm"),
                (-1.0, "第 2 次 −1 mm"),
                (1.0, "反向 +1 mm"),
            )
        return (
            (1.0, "第 1 次 +1 mm"),
            (1.0, "第 2 次 +1 mm"),
            (-1.0, "反向 −1 mm"),
        )

    def start(self, axis: str = "X", feed_mm_min: float = 1500.0):
        """启动测试：回 G53 0 后进入去程/回程逐档主定位与 F50 微动测间隙。"""
        if not executor_is_connected(self.executor):
            self.progress.emit("请先连接设备")
            return
        if self.running:
            self.progress.emit("回程间隙测试已在运行中")
            return
        if not grating_scale_is_ready():
            self.progress.emit("请先在生产测试「光栅尺」页打开光栅尺串口")
            self.finished.emit((axis or "X").strip().upper() or "X", [], {})
            return
        ax = (axis or "X").strip().upper()
        if ax not in ("X", "Y", "Z"):
            self.progress.emit(f"无效轴 {axis!r}，已使用 X")
            ax = "X"
        try:
            f = float(feed_mm_min)
        except (TypeError, ValueError):
            self.progress.emit("进给速度无效，已使用 1500 mm/min")
            f = 1500.0
        if f <= 0:
            self.progress.emit("进给速度须大于 0，已使用 1500 mm/min")
            f = 1500.0

        self._axis = ax
        self._step_mm = self.steps_for_axis(ax)
        self._num_cols = len(self._step_mm)
        self._feed_mm_min = f
        self.raw = [[None] * self._num_cols for _ in range(self.TOTAL_ROWS)]
        self._row = 0
        self._col = self.FIRST_MEASURE_COL_IDX
        self._probe_phase = "nominal"
        self._settle_phase = None

        self.running = True
        self.phase = "g53_zero"
        span = self._step_mm[-1]
        n_meas = max(0, self._num_cols - self.FIRST_MEASURE_COL_IDX)
        self.progress.emit(
            f"开始 {self._axis} 轴回程间隙：表头 0～{span} mm；"
            f"光栅从 **{self._step_mm[self.FIRST_MEASURE_COL_IDX]} mm** 列起测（0 mm 不测），"
            f"主定位 F={self._feed_mm_min:.0f}，微动 F={self.MICRO_FEED_MM_MIN:.0f}；"
            f"去程 −1/−1/+1 mm，回程 +1/+1/−1 mm（第 1 步与返回后各读一次）；"
            f"去程 + 回程各 {n_meas} 档，共 {self.TOTAL_ROWS} 行"
        )
        self.executor.enqueue(self._cmd_main_axis(0.0))
        QTimer.singleShot(50, self._wait_idle)

    def _wait_idle(self):
        """轮询执行器直到空闲，再进入 _advance（避免移动未完成就发 G4 或读光栅）。"""
        if not self.running:
            return
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_idle)
            return
        self._advance()

    def _leg_label(self) -> str:
        """当前去程/回程的中文标签，用于 progress 日志。"""
        return self.ROW_LABELS[self._row] if 0 <= self._row < len(self.ROW_LABELS) else ""

    def _issue_nominal_move(self):
        """下发单段 G53 主定位到当前列表头刻度；微动在 G1 idle → G4 idle 后由 _advance 执行。"""
        coord = -float(self._step_mm[self._col])
        self.progress.emit(
            f"{self._leg_label()} 列 {self._step_mm[self._col]} mm "
            f"→ G53 {self._axis}={coord:.2f} mm F={self._feed_mm_min:.0f}"
        )
        self._settle_phase = "await_motion"
        self.executor.enqueue(self._cmd_main_axis(coord))
        QTimer.singleShot(50, self._wait_idle)

    def _issue_micro_move(self, delta_mm: float, label: str):
        """下发单段 G91 微动；读数在 G1 idle → G4 idle 后由 _advance 按 _probe_phase 执行。"""
        self.progress.emit(
            f"{self._leg_label()} 列 {self._step_mm[self._col]} mm：{label} "
            f"G91 Δ={delta_mm:+.2f} mm F={self.MICRO_FEED_MM_MIN:.0f}"
        )
        self._settle_phase = "await_motion"
        self.executor.enqueue(self._cmd_micro_axis(delta_mm))
        QTimer.singleShot(50, self._wait_idle)

    def _abort(self, reason: str) -> None:
        """中止测试并回报失败，避免异常后一直停在「运行中」。"""
        self.progress.emit(reason)
        self.running = False
        self.phase = "idle"
        self._settle_phase = None
        try:
            self.executor.clear()
        except Exception:
            pass
        self.finished.emit(self._axis, [], {})

    def _read_scale(self, label: str) -> float | None:
        """读取当前轴光栅尺；失败则中止测试。"""
        try:
            return read_linear_scale_mm(self._axis)
        except Exception as e:
            self._abort(f"光栅尺读取失败（{label}）: {e}")
            return None

    def _advance(self):
        """状态推进：先完成回 G53 0，再在 cycle 里主定位→微动→读 R1/R2→填表→切列/切行或结束。"""
        if not self.running:
            return

        if self.phase == "g53_zero":
            self.progress.emit(
                f"已到 G53 {self._axis}0，开始回程间隙："
                f"首测表头 {self._step_mm[self.FIRST_MEASURE_COL_IDX]} mm 列（G53 −{self._step_mm[self.FIRST_MEASURE_COL_IDX]}）"
            )
            self.phase = "cycle"
            self._row = 0
            self._col = self.FIRST_MEASURE_COL_IDX
            self._probe_phase = "nominal"
            self._issue_nominal_move()
            return

        if self.phase == "cycle":
            # 严格两拍：G1 完成 → 发 G4 → G4 完成后再微动/读光栅，避免 idle 早于真实停稳
            if self._settle_phase == "await_motion":
                self._settle_phase = "await_dwell"
                self.executor.enqueue(f"G4 P{self.settle_dwell_ms}")
                self.progress.emit(
                    f"G1 到位，G4 P{self.settle_dwell_ms}（{self.settle_dwell_ms} ms）后继续 "
                    f"（{self._axis} 列 {self._step_mm[self._col]} mm）"
                )
                QTimer.singleShot(50, self._wait_idle)
                return

            if self._settle_phase != "await_dwell":
                return

            self._settle_phase = None

            # 主定位停稳后：第 1 步 1 mm → 读 R1；第 2 步 1 mm（不读）；返回 1 mm → 读 R2
            m1, m2, m3 = self._micro_probe_moves()
            if self._probe_phase == "nominal":
                self._probe_phase = "micro1"
                self._issue_micro_move(m1[0], m1[1])
                return

            if self._probe_phase == "micro1":
                r1 = self._read_scale("R1")
                if r1 is None:
                    return
                self._pending_r1 = r1
                self.progress.emit(
                    f"{self._leg_label()} 列 {self._step_mm[self._col]} mm "
                    f"第一次步进后读数 R1={r1:.6f} mm"
                )
                self._probe_phase = "micro2"
                self._issue_micro_move(m2[0], m2[1])
                return

            if self._probe_phase == "micro2":
                self._probe_phase = "micro3"
                self._issue_micro_move(m3[0], m3[1])
                return

            if self._probe_phase == "micro3":
                r2 = self._read_scale("R2")
                if r2 is None:
                    return
                err = abs(self._pending_r1 - r2)
                self.raw[self._row][self._col] = err
                self.cell_measured.emit(self._row, self._col, err)
                self.progress.emit(
                    f"{self._leg_label()} 列 {self._step_mm[self._col]} mm "
                    f"返回 1 mm 后读数 R2={r2:.6f} mm，|R1−R2|={err:.6f} mm"
                )

                # 去程：列索引递增（25→…→最大行程）；回程：列索引递减（最大行程→…→25，0 不测）
                if self._row == 0:
                    self._col += 1
                    if self._col >= self._num_cols:
                        self.progress.emit(
                            f"{self._axis} 轴去程测完，开始回程（G53 −{self._step_mm[-1]} mm → 0）"
                        )
                        self._row = 1
                        self._col = self._num_cols - 1
                else:
                    self._col -= 1
                    if self._col < self.FIRST_MEASURE_COL_IDX:
                        self._finish()
                        return

                self._probe_phase = "nominal"
                self._issue_nominal_move()
                return

    def _finish(self):
        """停止运行态，拷贝原始表并 emit finished。"""
        self.running = False
        self.phase = "idle"
        full: list[list[float | None]] = [
            [self.raw[r][c] for c in range(self._num_cols)]
            for r in range(self.TOTAL_ROWS)
        ]
        n_meas = max(0, self._num_cols - self.FIRST_MEASURE_COL_IDX)
        self.progress.emit(
            f"===== {self._axis} 轴回程间隙（去程 + 回程，各 {n_meas} 档，0 mm 不测）结束 ====="
        )
        self.finished.emit(self._axis, full, {})
        self.progress.emit(f"{self._axis} 轴回程间隙测试结束")

class HomingAccuracyController(QObject):
    """
    回零精度：表头刻度与 XAbs 相同，**不含 0 mm 列**（X/Y 从 25～200；Z 从 25～100）。
    由界面表格各列按钮 **手动触发** 单刻度流程（光栅尺不参与通信回零）：
    G53 主进给定位到 −表头刻度 → $HX/$HY/$HZ 单轴回零 → G4 停稳 → 读光栅填入结果行。
    """

    progress = Signal(str)
    # (结果行索引, 列, 读数 mm)；结果行为 ROW_VALUE
    cell_measured = Signal(int, int, float)
    running_changed = Signal(bool)

    HOMING_CMD = {"X": "$HX", "Y": "$HY", "Z": "$HZ"}
    ROW_BUTTON = 0
    ROW_VALUE = 1
    TOTAL_ROWS = 2
    ROW_LABELS = ("刻度回零", "光栅读数（mm）")
    # 表头 0 mm 列不测（与回程间隙、G53 负向一致）
    FIRST_MEASURE_COL_IDX = 1
    # 实测列数上限：X/Y 为 8 列（25～200），Z 为 4 列（25～100）
    MAX_MEASURE_COLS = XAbsG53RepeatController.MAX_NUM_COLS - FIRST_MEASURE_COL_IDX

    def __init__(self, executor: CommandExecutor):
        """初始化回零精度测试控制器。"""
        super().__init__()
        self.executor = executor
        self.running = False
        self.phase: str = "idle"
        self._feed_mm_min: float = 1500.0
        self._axis: str = "X"
        self._col: int = 0
        self._step_mm: tuple[int, ...] = XAbsG53RepeatController.STEP_MM_XY
        self._stage: str = "position"
        self._settle_phase: str | None = None

    @classmethod
    def steps_for_axis(cls, axis: str) -> tuple[int, ...]:
        """按轴返回表头行程刻度元组。"""
        return XAbsG53RepeatController.steps_for_axis(axis)

    @classmethod
    def measure_steps_for_axis(cls, axis: str) -> tuple[int, ...]:
        """可测刻度（跳过表头 0 mm 列）。"""
        steps = cls.steps_for_axis(axis)
        return steps[cls.FIRST_MEASURE_COL_IDX :]

    @property
    def settle_dwell_ms(self) -> int:
        """返回 G4 停稳时长（毫秒）。"""
        return int(XAbsG53RepeatController.SETTLE_DWELL_MS)

    def _homing_cmd(self) -> str:
        """返回当前轴的单轴回零指令。"""
        return self.HOMING_CMD.get(self._axis, "$HX")

    def _cmd_g53_axis(self, coord: float) -> str:
        """拼一条单轴 G53 G90 G1 定位指令。"""
        return (
            f"G53 G90 G21 G1 {self._axis}{coord:.4f} "
            f"F{self._feed_mm_min:.0f}"
        )

    def run_point(self, col: int, axis: str, feed_mm_min: float):
        """对指定表头列执行一次：定位 → 单轴回零 → 读光栅。"""
        if not executor_is_connected(self.executor):
            self.progress.emit("请先连接设备")
            return
        if self.running:
            self.progress.emit("上一刻度回零尚未结束，请稍候")
            return
        ax = (axis or "X").strip().upper()
        if ax not in ("X", "Y", "Z"):
            self.progress.emit(f"无效轴 {axis!r}")
            return
        self._step_mm = self.measure_steps_for_axis(ax)
        if col < 0 or col >= len(self._step_mm):
            self.progress.emit(f"无效列索引 {col}")
            return
        try:
            f = float(feed_mm_min)
        except (TypeError, ValueError):
            self.progress.emit("进给速度无效")
            return
        if f <= 0:
            self.progress.emit("进给速度须大于 0")
            return

        self._axis = ax
        self._col = col
        self._feed_mm_min = f
        self._stage = "position"
        self._settle_phase = None
        self.running = True
        self.running_changed.emit(True)
        scale = self._step_mm[col]
        coord = -float(scale)
        self.progress.emit(
            f"{self._axis} 轴 刻度 {scale} mm：G53 定位 {coord:.2f} mm，"
            f"F={self._feed_mm_min:.0f}，随后 {self._homing_cmd()}"
        )
        self._issue_g53_move(coord)

    def _set_running(self, on: bool):
        """更新运行标志并通知界面。"""
        self.running = on
        self.running_changed.emit(on)

    def _wait_idle(self):
        """轮询执行器空闲后推进状态。"""
        if not self.running:
            return
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_idle)
            return
        self._advance()

    def _issue_g53_move(self, coord: float):
        """下发 G53 定位并等待停稳。"""
        self._settle_phase = "await_motion"
        self.executor.enqueue(self._cmd_g53_axis(coord))
        QTimer.singleShot(50, self._wait_idle)

    def _begin_homing(self):
        """发送当前轴单轴回零指令。"""
        self._stage = "homing"
        cmd = self._homing_cmd()
        self.progress.emit(
            f"刻度 {self._step_mm[self._col]} mm：发 {cmd}（{self._axis} 轴回零）"
        )
        self.executor.enqueue(cmd)
        QTimer.singleShot(50, self._wait_idle)

    def _begin_read_dwell(self):
        """回零后发 G4 停稳再读光栅。"""
        self._stage = "read_dwell"
        self._settle_phase = "await_motion"
        self.executor.enqueue(f"G4 P{self.settle_dwell_ms}")
        QTimer.singleShot(50, self._wait_idle)

    def _read_and_finish_point(self):
        """读光栅填入结果行并结束本刻度。"""
        try:
            v = read_linear_scale_mm(self._axis)
        except Exception as e:
            self.progress.emit(f"光栅尺读取失败: {e}")
            self.phase = "idle"
            self._set_running(False)
            return
        self.cell_measured.emit(self.ROW_VALUE, self._col, v)
        self.progress.emit(
            f"刻度 {self._step_mm[self._col]} mm 回零后光栅: {v:.6f} mm"
        )
        self.phase = "idle"
        self._set_running(False)

    def _advance(self):
        """按定位/回零/读数阶段推进单点流程。"""
        if not self.running:
            return

        if self._settle_phase is not None:
            self._handle_settle()
            if self._settle_phase is not None:
                return
            if self._stage == "position":
                self._begin_homing()
                return
            if self._stage == "read_dwell":
                self._read_and_finish_point()
                return

        if self._stage == "homing":
            self._begin_read_dwell()
            return

    def _handle_settle(self):
        """处理 G1 到位后的 G4 停稳节拍。"""
        if self._settle_phase == "await_motion":
            self._settle_phase = "await_dwell"
            self.executor.enqueue(f"G4 P{self.settle_dwell_ms}")
            self.progress.emit(
                f"G1 到位，G4 P{self.settle_dwell_ms}（{self.settle_dwell_ms} ms）后继续"
            )
            QTimer.singleShot(50, self._wait_idle)
            return
        if self._settle_phase == "await_dwell":
            self._settle_phase = None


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
    # gRPC 等链路可能不上报 Homing：发 $H 后若 Ready 且坐标已回零，用此回退判定
    HOMING_READY_FALLBACK_MS = 15_000
    HOMING_MPOS_EPS = 0.5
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

    def __init__(self, executor: CommandExecutor):
        """初始化行程摸底测试控制器。"""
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
        self._homing_busy_seen = False
        self._home_sent_at = 0.0
        self._limits: dict[str, dict[str, float | None]] = {}
        self._travels: dict[str, float | None] = {}
        self._saved_auto_unlock = False
        self._axes: list[str] = list(self.AXIS_ORDER)
        self._repeat_total = 1
        self._repeat_index = 0
        self._samples: dict[str, list[float]] = {}
        self._round_limits: list[dict[str, dict[str, float | None]]] = []

    def start(self, axes: list[str] | None = None, repeat_count: int | None = None):
        """启动所选轴的多次回零-撞限位行程测量。"""
        if self.running:
            self.progress.emit("行程摸底测试正在进行中")
            return
        if not executor_is_connected(self.executor):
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
        """开始下一轮回零与各轴两侧限位测量。"""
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
        self._limits = {
            axis: {"pos": None, "neg": None} for axis in self._axes
        }
        self._travels = {axis: None for axis in self._axes}
        self.phase = "homing"
        self._stage = "send_home"
        self._homing_busy_seen = False
        self._wait_ready_since = 0.0
        self._home_sent_at = time.time()
        self.progress.emit(
            f"===== 第 {self._repeat_index}/{self._repeat_total} 次测试：回零 ====="
        )
        # 先解锁再回零（文本 $X，小屏 gRPC 比 FE FE 解锁帧可靠）
        self._send("$X")
        self._send("$H")
        self._arm_deadline(self.HOMING_TIMEOUT_MS)
        QTimer.singleShot(self.POLL_MS, self._tick)

    def stop(self):
        """停止行程摸底并恢复自动解锁设置。"""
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
        """返回执行器上的通信客户端，未就绪则为 None。"""
        return None if self.executor is None else self.executor.client

    def _send(self, cmd: str):
        """向设备发送一条文本指令。"""
        client = self._client()
        if client is None:
            self._abort("连接已断开")
            return
        self.progress.emit(f"发送：{cmd}")
        client.send_text(cmd)

    def _arm_deadline(self, timeout_ms: int):
        """设置当前阶段超时截止时刻。"""
        self._stage_deadline = time.time() + timeout_ms / 1000.0

    def _mpos(self, axis: str) -> float:
        """读取指定轴当前机械坐标。"""
        return {
            "X": machstate.mpos_x,
            "Y": machstate.mpos_y,
            "Z": machstate.mpos_z,
        }[axis]

    def _is_alarm1(self) -> bool:
        """判断当前是否为硬限位 Alarm 1。"""
        return (
            machstate.idle_status.strip().lower() == "alarm"
            and int(machstate.alarm_code or 0) == 1
        )

    def _is_ready(self) -> bool:
        """判断机床是否处于 Ready。"""
        return machstate.idle_status.strip().lower() == "ready"

    def _is_homing_busy(self) -> bool:
        """回零过程中是否已离开 Ready（Homing/Moving/Alarm 等）。"""
        return machstate.idle_status.strip().lower() != "ready"

    def _mpos_near_home(self) -> bool:
        """判断三轴机械坐标是否已接近零点。"""
        eps = float(self.HOMING_MPOS_EPS)
        return (
            abs(float(machstate.mpos_x)) <= eps
            and abs(float(machstate.mpos_y)) <= eps
            and abs(float(machstate.mpos_z)) <= eps
        )

    def _try_homing_ready_fallback(self) -> bool:
        """状态未上报 Homing 时：Ready + 坐标已回零则视为回零完成。"""
        if self._homing_busy_seen or self._home_sent_at <= 0:
            return False
        if time.time() - self._home_sent_at < self.HOMING_READY_FALLBACK_MS / 1000.0:
            return False
        if not (self._is_ready() and self._mpos_near_home()):
            return False
        self._homing_busy_seen = True
        self.progress.emit(
            "未观察到 Homing 态，但 Ready 且坐标已回零，按回零完成继续"
        )
        return True

    def _abort(self, reason: str):
        """中止测试并按失败发出结果。"""
        self.progress.emit(f"行程摸底失败：{reason}")
        self.running = False
        self.phase = "idle"
        self._stage = "idle"
        self.executor.auto_unlock_enabled = self._saved_auto_unlock
        self.finished.emit(self._build_result(ok=False, detail=reason))

    def _axis(self) -> str:
        """返回当前正在测量的轴名。"""
        return self._axes[self._axis_index]

    def _tick(self):
        """定时轮询推进回零、测轴或收尾。"""
        if not self.running:
            return
        try:
            if time.time() > self._stage_deadline and self._stage not in (
                "idle",
                "done",
            ):
                hint = ""
                if self.phase == "homing" and not self._homing_busy_seen:
                    hint = (
                        "；状态一直为 Ready 且坐标未回零，可能主控未执行 $H/"
                        "状态轮询异常，请确认小屏已转发主控数据"
                    )
                self._abort(
                    f"超时（phase={self.phase}, stage={self._stage}{hint}）"
                )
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
        except Exception as e:
            self._abort(f"异常（phase={self.phase}, stage={self._stage}）: {e}")
            return

        if self.running:
            QTimer.singleShot(self.POLL_MS, self._tick)

    def _tick_homing(self):
        # $H 已发出即进入等待；不再要求先看到非 Ready（gRPC 下状态刷新可能滞后，
        # 旧逻辑会永远卡在 send_home）。
        """处理回零阶段的状态等待与回退判定。"""
        if self._stage == "send_home":
            if self._is_homing_busy():
                self._homing_busy_seen = True
            self._stage = "wait_home_done"
            return

        if self._stage == "wait_home_done":
            if self._is_homing_busy():
                self._homing_busy_seen = True
                self._wait_ready_since = 0.0
                return
            if not self._homing_busy_seen:
                # 尚未观察到离开 Ready：尝试 Ready+坐标回零回退，否则继续等
                if not self._try_homing_ready_fallback():
                    return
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
        """开始测量当前轴两侧行程。"""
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
        """向指定侧软限位接近。"""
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
        """推进单轴接近、超程、解锁与回中。"""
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
        """以低速超程触发硬限位。"""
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
        """记录限位触发时刻的机械坐标并解锁。"""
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
        """解锁后回中等待下一侧或结束本轴。"""
        axis = self._axis()
        mid = self.AXIS_SOFT[axis]["mid"]
        self._stage = "retract"
        self._wait_ready_since = 0.0
        self._send(f"G53 G90 G1 {axis}{mid:g} F{self.RETRACT_FEED}")
        self._arm_deadline(self.APPROACH_TIMEOUT_MS)
        self.progress.emit(f"{axis} 轴回中：G53 {axis}{mid:g}")

    def _finish_axis(self):
        """计算本轴行程并进入下一轴。"""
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
        """保存本轮行程样本并决定是否继续。"""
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
        # 下一轮由 _tick 结束后再启动，避免嵌套 _tick
        self.phase = "between_rounds"
        self._stage = "idle"
        QTimer.singleShot(500, self._start_next_round)

    def _criteria_ok(self, axis: str, travel: float) -> bool:
        """按轴判定行程是否满足门槛。"""
        op, limit = self.CRITERIA[axis]
        if op == "ge":
            return travel >= limit
        return travel > limit

    def _criteria_text(self, axis: str) -> str:
        """返回该轴行程判定门槛的文字描述。"""
        op, limit = self.CRITERIA[axis]
        return f">={limit:g}" if op == "ge" else f">{limit:g}"

    def _average_travels(self) -> dict[str, float | None]:
        """计算各轴多次行程的平均值。"""
        averages: dict[str, float | None] = {}
        for axis in self._axes:
            samples = self._samples.get(axis) or []
            if samples:
                averages[axis] = sum(samples) / len(samples)
            else:
                averages[axis] = None
        return averages

    def _build_result(self, ok: bool, detail: str = "") -> dict:
        """组装行程摸底的汇总结果字典。"""
        averages = self._average_travels()
        axis_ok = {}
        for axis in self._axes:
            travel = averages.get(axis)
            if travel is None:
                axis_ok[axis] = False
            else:
                axis_ok[axis] = self._criteria_ok(axis, float(travel))
        all_ok = ok and bool(self._axes) and all(axis_ok.values())
        # 最后一次限位点，便于对照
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
        """输出各轴平均行程与判定并发出 finished。"""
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


DRAWBAR_MS_BIT_INDEX = 28  # MS 位 29（1-based）：拉刀主轴，见 DRAWBAR_SPINDLE_STATUS


class CalibrationCenteringPass(CenteringController):
    """校准流程中的单次分中：只抬刀，不上移到中心-56，并通过 finished 回传中心点。"""

    def start(self, width, height, repeat_count: int = 1, mode: str = "fixed"):
        """启动单次校准分中（固定位置一轮）。"""
        super().start(width, height, repeat_count=1, mode="fixed")

    def stop(self) -> None:
        """停止校准分中并急停清空队列。"""
        if not self.running:
            return
        self.running = False
        self.state = self.State.IDLE
        self.progress.emit("校准分中阶段已停止")
        if self.executor is not None:
            self.executor.client.send_text("0x85")
            self.executor.clear()

    def _finish(self):
        """一轮分中结束：只抬刀并回传探测中心。"""
        self.current_round += 1
        center = self._compute_detected_center()
        result = self._compute_repeat_errors()
        result["center"] = center
        cmds = g53_z_lift_cmds(
            start_z=self.start_z,
            surface_z=self._surface_z(),
            extra=self.safe_z,
        )
        self.progress.emit(f"回到分中起点：{' '.join(cmds)}（校准分中只抬刀）")
        self.executor.enqueue_list(cmds)
        self.running = False
        self.state = self.State.FINISH
        if center is None:
            self.progress.emit("分中结果不完整，未得到中心点")
        else:
            cx, cy, cz = center
            self.progress.emit(f"分中结果：X{cx:.4f} Y{cy:.4f} Z{cz:.4f}")
        self.finished.emit(result)


class DrawbarSpindleCycleController(QObject):
    """根据拉刀主轴状态交替执行松刀/紧刀动作。"""

    progress = Signal(str)
    finished = Signal(dict)

    TIGHT_COMMAND = "M233"
    LOOSE_COMMAND = "M234"
    TIGHT_STATUS = 1
    LOOSE_STATUS = 0
    SEND_INTERVAL_SEC = 0.4
    DEFAULT_ACTIONS = 50

    def __init__(self, executor: CommandExecutor):
        """初始化拉刀主轴松紧循环控制器。"""
        super().__init__()
        self.executor = executor
        self.running = False
        self._total = self.DEFAULT_ACTIONS
        self._completed = 0
        self._awaiting_target: int | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(int(self.SEND_INTERVAL_SEC * 1000))
        self._timer.timeout.connect(self._check_status)

    def start(self, times: int | None = None) -> None:
        """启动指定次数的松刀/紧刀交替动作。"""
        if self.running:
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("拉刀主轴松紧测试启动失败：设备未连接")
            self.finished.emit(self._result("NG", "未连接"))
            return
        self.running = True
        self._total = max(1, int(times or self.DEFAULT_ACTIONS))
        self._completed = 0
        self._awaiting_target = None
        self.progress.emit(f"开始拉刀主轴松紧测试，共 {self._total} 次动作")
        self._timer.start()
        self._check_status()

    def stop(self) -> None:
        """停止拉刀主轴松紧测试。"""
        if not self.running:
            return
        self._timer.stop()
        self.running = False
        self._awaiting_target = None
        self.progress.emit("拉刀主轴松紧测试已停止")
        self.finished.emit(self._result("STOP", "已停止"))

    def _current_status(self) -> int | None:
        """读取拉刀主轴当前松紧状态位。"""
        bit = get_ms_bit(DRAWBAR_MS_BIT_INDEX)
        if bit is not None:
            return bit
        return int(getattr(machstate, "drawbar_spindle_status", -1))

    def _check_status(self) -> None:
        """轮询状态并在到位后发送下一动作。"""
        if not self.running:
            return
        if self.executor.waiting:
            return
        status = self._current_status()
        if status in (4, 5):
            from common.ms_verify import ms_bit_label

            self.progress.emit(
                f"拉刀主轴故障态 {ms_bit_label(DRAWBAR_MS_BIT_INDEX, status)}"
            )
            return
        if status in (6, 7):
            self.progress.emit(
                f"拉刀主轴过渡态 {status}（{'紧刀中' if status == 6 else '松刀中'}），等待稳态…"
            )
            return
        if status not in (self.TIGHT_STATUS, self.LOOSE_STATUS):
            self.progress.emit(f"等待拉刀主轴进入稳定状态，当前状态：{status}")
            return
        if self._awaiting_target is not None:
            if status != self._awaiting_target:
                return
            self._completed += 1
            self.progress.emit(f"完成 {self._completed}/{self._total} 次")
            self._awaiting_target = None
            if self._completed >= self._total:
                self._finish()
                return
        self._send_next_command(status)

    def _send_next_command(self, current_status: int) -> None:
        """按当前松紧状态发送相反的松/紧指令。"""
        if current_status == self.TIGHT_STATUS:
            cmd = self.LOOSE_COMMAND
            target = self.LOOSE_STATUS
        else:
            cmd = self.TIGHT_COMMAND
            target = self.TIGHT_STATUS
        self.progress.emit(f"发送指令 {cmd}")
        self.executor.enqueue(cmd)
        self._awaiting_target = target

    def _finish(self) -> None:
        """结束循环并按完成发出结果。"""
        self._timer.stop()
        self.running = False
        self._awaiting_target = None
        self.progress.emit(f"拉刀主轴松紧测试完成，完成 {self._completed} 次")
        self.finished.emit(self._result("OK", ""))

    def _result(self, code: str, detail: str) -> dict:
        """组装松紧测试结果字典。"""
        return {
            "result": code,
            "completed": self._completed,
            "total": self._total,
            "detail": detail,
        }


class SpindleProbeCalibrationController(QObject):
    """
    主轴探针校准：
    1) 使用主轴上的探针分中一次，得到中心点 C1
    2) X+56 切换到主轴左侧探针，再分中一次，得到中心点 C2
    3) 误差 = C1.xy - C2.xy
    """

    progress = Signal(str)
    finished = Signal(dict)

    SPINDLE_SPEED = 100
    SPINDLE_SPIN_MS = 2000
    LEFT_OFFSET_X = PROBE_LEFT_OFFSET_X

    def __init__(self, executor: CommandExecutor):
        """初始化主轴探针校准控制器。"""
        super().__init__()
        self.executor = executor
        self.running = False
        self.phase = 0
        self.center_spindle: tuple[float, float, float] | None = None
        self.center_left: tuple[float, float, float] | None = None
        self._pass: CalibrationCenteringPass | None = None
        self._width = 50.0
        self._height = 50.0

    def start(self, width: float, height: float) -> None:
        """启动主轴探针与左侧探针两次分中校准。"""
        if self.running:
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("未连接，无法开始主轴探针校准")
            return
        self.running = True
        self.phase = 1
        self.center_spindle = None
        self.center_left = None
        self._width = float(width)
        self._height = float(height)
        self.progress.emit("主轴探针校准：阶段1/2，使用主轴探针分中")
        self._start_pass()

    def stop(self) -> None:
        """停止校准并急停清空队列。"""
        if not self.running:
            return
        self._disconnect_pass()
        self.running = False
        self.phase = 0
        self.progress.emit("主轴探针校准已停止")
        if self.executor is not None:
            self.executor.client.send_text("0x85")
            self.executor.clear()
        self.finished.emit({"result": "STOP", "dx": None, "dy": None})

    def on_probe(self, x, y, z) -> None:
        """把探针触发坐标转发给当前分中子流程。"""
        if self._pass is not None and self._pass.running:
            self._pass.on_probe(x, y, z)

    def _start_pass(self) -> None:
        """创建并启动一次校准分中。"""
        self._disconnect_pass()
        probe_pass = CalibrationCenteringPass(self.executor)
        probe_pass.setParent(self)
        probe_pass.progress.connect(self.progress.emit)
        probe_pass.finished.connect(self._on_pass_finished)
        self._pass = probe_pass
        probe_pass.start(self._width, self._height, repeat_count=1, mode="fixed")

    def _disconnect_pass(self) -> None:
        """断开并停止当前分中子流程。"""
        probe_pass = self._pass
        self._pass = None
        if probe_pass is None:
            return
        try:
            probe_pass.finished.disconnect(self._on_pass_finished)
        except (TypeError, RuntimeError):
            pass
        if probe_pass.running:
            probe_pass.stop()

    def _on_pass_finished(self, result: dict) -> None:
        """保存本阶段中心点并切换到下一阶段。"""
        if not self.running:
            return
        center = result.get("center")
        if not center:
            self.progress.emit("主轴探针校准失败：分中未得到中心点")
            self.running = False
            self.phase = 0
            self.finished.emit({"result": "NG", "dx": None, "dy": None})
            return
        if self.phase == 1:
            self.center_spindle = tuple(center)
            cx, cy, cz = self.center_spindle
            self.progress.emit(f"主轴探针中心：X{cx:.4f} Y{cy:.4f} Z{cz:.4f}")
            self._switch_to_left_probe()
            return
        self.center_left = tuple(center)
        lx, ly, lz = self.center_left
        self.progress.emit(f"左侧探针中心：X{lx:.4f} Y{ly:.4f} Z{lz:.4f}")
        self._compute_error()

    def _switch_to_left_probe(self) -> None:
        """移动到左侧探针位置并开主轴。"""
        cx, cy, cz = self.center_spindle or (0.0, 0.0, 0.0)
        target_x = cx + self.LEFT_OFFSET_X
        lift_z = cz + 10.0
        self.progress.emit(f"切换左侧探针：X+{self.LEFT_OFFSET_X:g}，移动至 X{target_x:.4f}")
        self.executor.enqueue_list(
            [
                f"G53 G90 G0 Z{lift_z:.4f}",
                f"G53 G90 G0 X{target_x:.4f} Y{cy:.4f}",
                f"M03 S{self.SPINDLE_SPEED}",
            ]
        )
        QTimer.singleShot(self.SPINDLE_SPIN_MS, self._wait_and_start_phase2)

    def _wait_and_start_phase2(self) -> None:
        """等移动完成后关主轴并进入第二阶段。"""
        if not self.running:
            return
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_and_start_phase2)
            return
        self.executor.enqueue("M05")
        self.phase = 2
        self.progress.emit("主轴探针校准：阶段2/2，使用左侧探针分中")
        QTimer.singleShot(50, self._wait_idle_then_phase2)

    def _wait_idle_then_phase2(self) -> None:
        """等停主轴完成后开始左侧探针分中。"""
        if not self.running:
            return
        if self.executor.waiting:
            QTimer.singleShot(50, self._wait_idle_then_phase2)
            return
        self._start_pass()

    def _compute_error(self) -> None:
        """计算两次分中中心的 XY 误差并结束。"""
        c1 = self.center_spindle
        c2 = self.center_left
        if not c1 or not c2:
            self.running = False
            self.finished.emit({"result": "NG", "dx": None, "dy": None})
            return
        dx = c1[0] - c2[0]
        dy = c1[1] - c2[1]
        self.progress.emit("—— 主轴探针校准误差 ——")
        self.progress.emit(f"误差 ΔX={dx:.4f} mm  ΔY={dy:.4f} mm")
        self.running = False
        self.phase = 0
        self.finished.emit(
            {
                "result": "OK",
                "center_spindle": c1,
                "center_left": c2,
                "dx": dx,
                "dy": dy,
            }
        )


class ZProbeOffsetController(QObject):
    """读取 $35，并减去当前工件 Z 坐标后写回新的探针 Z 偏移。"""

    progress = Signal(str)
    finished = Signal(dict)

    PARAM_35_PATTERN = re.compile(
        r"\$35=([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)"
    )
    RESPONSE_TIMEOUT_MS = 4000

    def __init__(self, executor: CommandExecutor):
        """初始化探针 Z 偏移设置控制器。"""
        super().__init__()
        self.executor = executor
        self.running = False
        self.work_z = 0.0
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(self.RESPONSE_TIMEOUT_MS)
        self._timeout.timeout.connect(self._on_timeout)

    def start(self) -> None:
        """读取 $$ 中的 $35 以便按当前工件 Z 改写偏移。"""
        if self.running:
            return
        if not executor_is_connected(self.executor):
            self.progress.emit("未连接，无法设置探针 Z 偏差")
            return
        self.running = True
        self.work_z = float(getattr(machstate, "wpos_z", 0.0) or 0.0)
        self.progress.emit(
            f"正在读取主控探针偏移参数 $35… 当前 WPos Z={self.work_z:.4f}"
        )
        self.executor.client.send_text("$$")
        self._timeout.start()

    def stop(self) -> None:
        """停止等待 $35 响应。"""
        if not self.running:
            return
        self._timeout.stop()
        self.running = False
        self.progress.emit("探针 Z 偏差设置已停止")

    def on_response(self, text: str) -> None:
        """从 $$ 回包解析 $35 并写回减去工件 Z 后的新值。"""
        if not self.running:
            return
        match = self.PARAM_35_PATTERN.search(text or "")
        if not match:
            return
        old_offset = float(match.group(1))
        new_offset = old_offset - self.work_z
        self._timeout.stop()
        self.executor.client.send_text(f"$35={new_offset:.4f}")
        self.progress.emit(
            f"探针 Z 偏差设置完成：原 $35={old_offset:.4f}，新 $35={new_offset:.4f}"
        )
        self.running = False
        self.finished.emit(
            {
                "result": "OK",
                "old": old_offset,
                "new": new_offset,
                "work_z": self.work_z,
            }
        )

    def _on_timeout(self) -> None:
        """读取 $35 超时则按失败结束。"""
        if not self.running:
            return
        self.running = False
        self.progress.emit("读取 $35 超时，未设置探针 Z 偏差")
        self.finished.emit({"result": "NG", "detail": "timeout"})


