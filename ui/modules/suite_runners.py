# -*- coding: utf-8 -*-
"""一键自动化后台 Runner：单个套件项的线程执行骨架与各外设实现。

配套 ``ui/modules/auto_test_runner.py``（套件页 / 队列调度）使用；本文件不建 Qt
控件，只依赖 QObject/Signal，可离线自测。

与 ``core/controllers.py`` 中的控制器遵守同一调度协议（AutoTestRunner 按此驱动）：

- ``start(**kw)``：接收注册表 ``start_kw``，未知键忽略；重复 start 直接返回
- ``running``：执行中标志；``stop()``：置停止事件，线程尽快收尾
- ``finished = Signal(dict)``：结束回报 ``{"result": "OK|NG|STOPPED|SKIP|FAIL:…", …}``

基类 ``_SuiteRunnerBase`` 统一线程、停止事件、异常兜底与日志；子类只实现
``_run() -> dict``，并按需覆写 ``_configure(**kw)`` 解析启动参数：

- ``_MsBitCycleRunner``：按 MS 位反向发令并等待到位（主轴刀柄/探针/刀库门/虎钳）
- ``_StepListRunner``：多步指令序列 × cycles（辅助设备 / 排渣螺杆多场景）
- ``_SpindleSpeedRunner``：主轴转速 启停/阶梯/倍率（utils.spindle_speed_auto）
- ``_ToolChangeCycleRunner``：按刀号发 T，等到状态刀号一致
- ``_FeedOverrideRunner``：进给倍率自动测；停止时缓停
- ``_FnReportRunner``：通用回报，调用返回带 ok/summary 的函数（原理回归、第四轴往返）
"""
from __future__ import annotations

import inspect
import re
import threading
import time

from PySide6.QtCore import QObject, Signal


class _SuiteRunnerBase(QObject):
    """套件 runner 公共骨架：线程 / 停止 / 日志 / finished 汇报。"""

    finished = Signal(dict)

    def __init__(
        self,
        send_sync,
        *,
        parent=None,
        on_log=None,
        thread_name: str = "SuiteRunner",
    ):
        """初始化发送回调、停止事件与后台线程槽位。"""
        super().__init__(parent)
        self._send_sync = send_sync
        self._on_log = on_log
        self._thread_name = thread_name
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False

    # ---- 生命周期 ----
    def start(self, **kw):
        """解析参数并启动后台线程；已在跑则忽略。"""
        if self.running:
            return
        self._configure(**kw)
        self.running = True
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run_and_report, daemon=True, name=self._thread_name
        )
        self._thread.start()

    def stop(self):
        """置停止事件，让后台线程尽快收尾。"""
        self._stop.set()

    def _configure(self, **_kw) -> None:
        """解析 start(**kw) 参数；默认忽略全部键，子类按需覆写。"""

    def _run(self) -> dict:
        """子类实现具体测试，返回 finished 载荷。"""
        raise NotImplementedError

    def _run_and_report(self) -> None:
        """执行 _run 并以 finished 信号回报结果。"""
        try:
            payload = self._run()
        except Exception as e:
            payload = {"result": f"FAIL: {e}"}
        finally:
            self.running = False
            self._stop.set()
        self.finished.emit(payload)

    # ---- 公共工具 ----
    @staticmethod
    def _coerce_int(value, fallback: int, minimum: int = 1) -> int:
        """把启动参数转成不小于 minimum 的整数。"""
        try:
            return max(minimum, int(value))
        except (TypeError, ValueError):
            return fallback

    def _log(self, msg: str) -> None:
        """把一行进度交给套件页日志回调。"""
        if callable(self._on_log):
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _query_status(self) -> str | None:
        """发 ``?`` 并解码回包文本；失败返回 None。"""
        try:
            resp = self._send_sync("?")
        except Exception:
            return None
        if isinstance(resp, (bytes, bytearray)):
            return resp.decode("utf-8", errors="replace")
        return str(resp) if resp is not None else None


class _MsBitCycleRunner(_SuiteRunnerBase):
    """对齐外设测试：按 MS 位反向发令并等待到位（线程内同步 ? 轮询）。"""

    def __init__(
        self,
        send_sync,
        *,
        bit_index: int,
        cmd_set_1: str,
        cmd_set_0: str,
        label_1: str,
        label_0: str,
        cycles: int = 1,
        interval_ms: int = 0,
        timeout_sec: float = 30.0,
        settle_values: tuple[int, ...] | None = None,
        allow_missing_bit: bool = False,
        parent=None,
        on_log=None,
    ):
        """保存 MS 位、正反指令与循环参数。"""
        super().__init__(send_sync, parent=parent, on_log=on_log, thread_name="MsBitCycle")
        self._bit_index = bit_index
        self._cmd_set_1 = cmd_set_1
        self._cmd_set_0 = cmd_set_0
        self._label_1 = label_1
        self._label_0 = label_0
        self._cycles = max(1, int(cycles))
        self._interval_sec = max(0.0, interval_ms / 1000.0)
        self._timeout_sec = timeout_sec
        # 多值位（如 TD=2中间/3运动中）决策前需先等到稳定态
        self._settle_values = settle_values
        # 虎钳等：固件 MS 可能尚无该位，仍发令并按间隔开环
        self._allow_missing_bit = bool(allow_missing_bit)

    def _configure(self, cycles=None, **_kw) -> None:
        """按 start_kw 更新循环次数。"""
        if cycles is not None:
            self._cycles = self._coerce_int(cycles, self._cycles)

    def _log_error(self, msg: str) -> None:
        """写带 [ERROR] 前缀的失败日志。"""
        self._log(f"[ERROR] {msg}")

    def _query_ms_bit(self) -> int | None:
        """读取本 runner 对应的当前 MS 位。"""
        from common.state import get_ms_bit

        return get_ms_bit(self._bit_index)

    def _wait_bit_in(
        self, targets: tuple[int, ...], timeout_sec: float | None = None
    ) -> float:
        """等到 MS 位落入目标集合，超时返回 -1。"""
        from common.ms_verify import ms_bit_label, verify_ms_bit, wait_ms_bit_in

        limit = self._timeout_sec if timeout_sec is None else timeout_sec
        elapsed, val = wait_ms_bit_in(
            self._bit_index,
            targets,
            self._stop,
            timeout_sec=limit,
            send_fn=self._send_sync,
        )
        if elapsed < 0:
            self._log_error(
                f"等待到位超时：当前 {ms_bit_label(self._bit_index, val)}，目标={targets}"
            )
            return -1.0
        ok, detail = verify_ms_bit(self._bit_index, targets)
        if not ok:
            self._log_error(f"周期 MS 校验失败: {detail}")
            return -1.0
        return elapsed

    def _wait_bit(self, target: int) -> float:
        """等到 MS 位等于单个目标值。"""
        return self._wait_bit_in((target,))

    def _open_loop_pause(self) -> float:
        """缺位/非 0·1 稳态：按间隔开环，不再空等到位。"""
        pause = self._interval_sec if self._interval_sec > 0 else 0.5
        if self._stop.wait(pause):
            return -1.0
        return pause

    def _wait_action(self, target: int, *, closed_loop: bool) -> float:
        """闭环等到位，开环则按间隔暂停。"""
        if closed_loop:
            return self._wait_bit(target)
        return self._open_loop_pause()

    def _run(self) -> dict:
        """按当前位反向发令，循环完成正反各一次。"""
        from common.ms_verify import seed_ms_bits_from_query

        ok_rounds = 0
        seed_ms_bits_from_query(self._send_sync)
        for i in range(self._cycles):
            if self._stop.is_set():
                break
            cur = self._query_ms_bit()
            # 虎钳 allow_missing_bit：0/1 才确认稳态；2/3 运动态、6、缺位立刻发令。
            skip_settle = self._allow_missing_bit and cur not in (0, 1)
            if cur is None and self._allow_missing_bit:
                pass
            elif self._settle_values is not None and not skip_settle:
                if self._wait_bit_in(self._settle_values, timeout_sec=15.0) < 0:
                    self._log_error(f"第 {i + 1} 轮: 等待位稳定超时/停止")
                    if self._stop.is_set():
                        break
                    continue
                cur = self._query_ms_bit()
            if cur is None and not self._allow_missing_bit:
                self._log_error(f"第 {i + 1} 轮: 周期 MS 无数据")
                if self._stop.is_set():
                    break
                continue
            # 仅 1 视为「置位」侧；0 / 6 初始静止 / 缺位都先发 set_1（虎钳=夹紧）
            if cur == 1:
                cmd1, lbl1, tgt1 = self._cmd_set_0, self._label_0, 0
                cmd2, lbl2, tgt2 = self._cmd_set_1, self._label_1, 1
            else:
                cmd1, lbl1, tgt1 = self._cmd_set_1, self._label_1, 1
                cmd2, lbl2, tgt2 = self._cmd_set_0, self._label_0, 0
            closed_loop = cur in (0, 1)
            self._log(f"第 {i + 1} 轮: 位={cur} → {lbl1}({cmd1})")
            self._send_sync(cmd1)
            t1 = self._wait_action(tgt1, closed_loop=closed_loop)
            if t1 < 0:
                if self._stop.is_set():
                    break
                continue
            if closed_loop and self._interval_sec > 0 and self._stop.wait(
                self._interval_sec
            ):
                break
            self._send_sync(cmd2)
            t2 = self._wait_action(tgt2, closed_loop=closed_loop)
            if t2 < 0:
                if self._stop.is_set():
                    break
                continue
            ok_rounds += 1
            self._log(f"第 {i + 1} 轮: {lbl1} {t1:.2f}s, {lbl2} {t2:.2f}s")
            if closed_loop and self._interval_sec > 0 and i < self._cycles - 1:
                if self._stop.wait(self._interval_sec):
                    break
        result = "OK" if ok_rounds >= self._cycles else (
            "STOPPED" if self._stop.is_set() else "NG"
        )
        return {"result": result, "ok_rounds": ok_rounds, "cycles": self._cycles}


class _StepListRunner(_SuiteRunnerBase):
    """多步指令序列 × cycles（辅助设备 / 排渣螺杆）。

    步骤指令可为 str（队列）或 bytes（实时单字节）；空指令仅作段落标记不发送。
    """

    def __init__(
        self,
        send_async,
        steps: list[tuple[str, str | bytes]],
        *,
        cycles: int = 2,
        interval_ms: int = 1200,
        parent=None,
        on_log=None,
        steps_factory=None,
    ):
        """保存步骤序列、轮次与可选场景工厂。"""
        super().__init__(send_async, parent=parent, on_log=on_log, thread_name="StepList")
        self._steps = list(steps)
        # 场景可切换时由 factory(scenario) 重建步骤（排渣螺杆多场景）
        self._steps_factory = steps_factory
        self._cycles = max(1, int(cycles))
        self._interval = max(50, int(interval_ms))

    def _configure(self, cycles=None, scenario=None, **_kw) -> None:
        """更新轮次，必要时按场景重建步骤。"""
        if cycles is not None:
            self._cycles = self._coerce_int(cycles, self._cycles)
        if scenario and callable(self._steps_factory):
            try:
                self._steps = list(self._steps_factory(str(scenario)))
            except Exception as e:
                self._log(f"场景 {scenario} 步骤生成失败，沿用上次: {e}")

    @staticmethod
    def _fmt_cmd(cmd: str | bytes) -> str:
        """把步骤指令格式化为日志可读文本。"""
        if isinstance(cmd, (bytes, bytearray)):
            return " ".join(f"0x{b:02X}" for b in cmd)
        return str(cmd) if cmd else "(标记)"

    def _run(self) -> dict:
        """按轮发送步骤序列，空指令仅作段落标记。"""
        done = 0
        for i in range(self._cycles):
            if self._stop.is_set():
                break
            self._log(f"第 {i + 1}/{self._cycles} 轮开始")
            stopped = False
            for si, (label, cmd) in enumerate(self._steps):
                if self._stop.is_set():
                    stopped = True
                    break
                if cmd == "" or cmd is None:
                    self._log(f"  {label}")
                    continue
                self._log(f"  {label}: {self._fmt_cmd(cmd)}")
                self._send_sync(cmd)
                is_last = i == self._cycles - 1 and si == len(self._steps) - 1
                if not is_last and self._stop.wait(self._interval / 1000.0):
                    stopped = True
                    break
            if stopped:
                break
            done += 1
        result = "OK" if done >= self._cycles else (
            "STOPPED" if self._stop.is_set() else "NG"
        )
        return {"result": result, "ok_rounds": done, "cycles": self._cycles}


class _SpindleSpeedRunner(_SuiteRunnerBase):
    """主轴转速：启停 / 阶梯 / 倍率扫描综合套件。"""

    def __init__(self, send_sync, *, parent=None, on_log=None, base_rpm: int = 3000):
        """初始化主轴转速套件的基准转速与场景。"""
        super().__init__(send_sync, parent=parent, on_log=on_log, thread_name="SpindleSpeed")
        self._base_rpm = max(0, int(base_rpm))
        self._scenario = "full_suite"
        self._rounds = 1

    def _configure(self, scenario=None, rounds=None, **_kw) -> None:
        """更新转速场景与轮次。"""
        if scenario:
            self._scenario = str(scenario)
        if rounds is not None:
            self._rounds = self._coerce_int(rounds, self._rounds)

    def stop(self):
        """停止测试并立刻发 M05 停主轴。"""
        super().stop()
        try:
            self._send_sync("M05")
        except Exception:
            pass

    def _run(self) -> dict:
        """调用主轴转速综合套件并回报 OK/NG/STOPPED。"""
        from utils.spindle_speed_auto import DEFAULT_SPEED_STEPS, run_spindle_speed_auto

        try:
            report = run_spindle_speed_auto(
                self._scenario,
                base_rpm=self._base_rpm,
                speed_steps=DEFAULT_SPEED_STEPS,
                send=self._send_sync,
                log=self._log,
                stop_wait=self._stop.wait,
                query_status=self._query_status,
                rounds=self._rounds,
                hold_sec=1.5,
                gap_sec=0.4,
            )
        except Exception:
            try:
                self._send_sync("M05")
            except Exception:
                pass
            raise
        result = "OK" if report.ok else (
            "STOPPED" if "STOPPED" in report.detail else "NG"
        )
        return {"result": result, "summary": report.summary(), "detail": report.detail}


class _FnReportRunner(_SuiteRunnerBase):
    """通用：在后台线程调用返回 PrincipleReport 的函数。

    按 run_fn 签名自动挑选注入 send/log/stop_wait/query_status/query_ms_bit/
    wait_ms_bit 及注册表 start_kw，避免每个原理回归再写一层壳。
    """

    def __init__(self, send_sync, *, run_fn, parent=None, on_log=None, name="Principle"):
        """绑定返回 PrincipleReport 的回归函数。"""
        super().__init__(send_sync, parent=parent, on_log=on_log, thread_name=name)
        self._run_fn = run_fn
        self._start_kw: dict = {}

    def _configure(self, **kw) -> None:
        """缓存注册表 start_kw，供 _run 注入。"""
        self._start_kw = dict(kw or {})

    def _query_ms_bit(self, bit_index: int) -> int | None:
        """先用 ? 刷新 MS 缓存再读指定位。"""
        from common.state import get_ms_bit

        # 先用 ? 刷新缓存
        text = self._query_status() or ""
        m = re.search(r"<[^>]*MS:([0-9]+)", text) or re.search(r"MS:([0-9]+)", text)
        if m:
            from common.state import machstate

            machstate.ms_bits = m.group(1)
        return get_ms_bit(bit_index)

    def _wait_ms_bit(
        self, bit_index: int, targets: tuple[int, ...], timeout: float
    ) -> float:
        """轮询直至指定 MS 位落入目标集合。"""
        want = set(targets)
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self._stop.is_set():
                return -1.0
            val = self._query_ms_bit(bit_index)
            if val is not None and val in want:
                return time.time() - t0
            if self._stop.wait(0.15):
                return -1.0
        return -1.0

    def _run(self) -> dict:
        """按 run_fn 签名注入回调并执行原理回归。"""
        cand = {
            "send": self._send_sync,
            "log": self._log,
            "stop_wait": self._stop.wait,
            "query_status": self._query_status,
            "query_ms_bit": self._query_ms_bit,
            "wait_ms_bit": self._wait_ms_bit,
            **self._start_kw,
        }
        try:
            sig = inspect.signature(self._run_fn)
            params = {
                k: v
                for k, v in cand.items()
                if k in sig.parameters
                or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD
                    for p in sig.parameters.values()
                )
            }
        except (TypeError, ValueError):
            params = cand
        report = self._run_fn(**params)
        rows = getattr(report, "rows", [])
        result = "OK" if getattr(report, "ok", False) else "NG"
        if (
            rows
            and any(m == "SKIP" for _, m, _ in rows)
            and not any(m == "FAIL" for _, m, _ in rows)
            and not any(m == "PASS" for _, m, _ in rows)
        ):
            result = "SKIP"
        summary = report.summary() if hasattr(report, "summary") else str(report)
        detail = str(getattr(report, "detail", "") or "")
        if detail.startswith("STOPPED") or str(summary).startswith("STOPPED"):
            result = "STOPPED"
        self._log(summary)
        return {"result": result, "summary": summary}


class _ScreenSnHwRunner(_SuiteRunnerBase):
    """读取小屏硬件版本和 SN：``REQUEST_SN_HWVERSION`` → ``REPORT_SN_HWVERSION``。"""

    def __init__(self, send_sync, *, parent=None, on_log=None):
        """保存同步发送回调。"""
        super().__init__(send_sync, parent=parent, on_log=on_log, thread_name="ScreenSnHw")

    def _run(self) -> dict:
        """发读取指令并解析硬件版本与 SN。"""
        from utils.sn_entry import parse_screen_sn_hw_result

        self._log("开始读取 SN 和小屏硬件版本")
        self._log("发送: REQUEST_SN_HWVERSION")
        try:
            resp = self._send_sync("REQUEST_SN_HWVERSION")
        except Exception as e:
            return {"result": f"FAIL: {e}", "detail": str(e)}
        if self._stop.is_set():
            return {"result": "STOPPED"}
        parsed = parse_screen_sn_hw_result(resp)
        if not parsed:
            self._log("未读到 REPORT_SN_HWVERSION")
            return {"result": "NG", "detail": "未读到小屏硬件版本和 SN"}
        hw, sn = parsed
        self._log(f"小屏硬件版本：{hw or '—'}")
        self._log(f"SN：{sn or '—'}")
        if not hw or not sn:
            return {
                "result": "NG",
                "detail": f"硬件版本 {hw or '—'}，SN {sn or '—'}",
                "board_hw": hw,
                "sn": sn,
            }
        return {
            "result": f"OK 硬件版本 {hw} SN {sn}",
            "board_hw": hw,
            "sn": sn,
        }


def run_fourth_axis_spot_check(
    *,
    send,
    log,
    stop_wait,
    query_status,
    rounds: int = 1,
):
    """点检用的第四轴往返：±5°、F=20000，默认 1 轮，丢步即停。"""
    from common.state import machstate
    from utils.fourth_axis_aging import run_fourth_axis_aging

    def get_a() -> float | None:
        """读当前 A 轴机械坐标。"""
        try:
            return float(machstate.mpos_a)
        except (TypeError, ValueError):
            return None

    try:
        round_count = max(1, int(rounds))
    except (TypeError, ValueError):
        round_count = 1
    return run_fourth_axis_aging(
        angles_deg=(5.0,),
        feed_deg_min=20000.0,
        send=send,
        log=log,
        stop_wait=stop_wait,
        rounds=round_count,
        dwell_sec=0.05,
        xy_sync=False,
        check_lost_steps=True,
        lost_tol_deg=0.05,
        fail_on_lost=True,
        query_status=query_status,
        get_a=get_a,
    )


class _FeedOverrideRunner(_FnReportRunner):
    """进给倍率自动测。停止时立刻缓停，避免 X 还在走。"""

    def stop(self):
        """置停止事件并发送实时缓停。"""
        super().stop()
        try:
            self._send_sync(bytes([0x19]))
        except Exception:
            pass


class _ToolChangeCycleRunner(_SuiteRunnerBase):
    """按勾选刀号发 T，等到状态刀号一致。"""

    _TOOL_RE = re.compile(r"(?:^|[|<])T:(\d+)")

    def __init__(
        self,
        send_sync,
        *,
        tool_numbers=None,
        cycles: int = 1,
        interval_ms: int = 500,
        timeout_sec: float = 120.0,
        parent=None,
        on_log=None,
    ):
        """保存刀号、次数和单次等待上限。"""
        super().__init__(
            send_sync, parent=parent, on_log=on_log, thread_name="ToolChangeCycle"
        )
        self._tools = self._normalize_tools(tool_numbers or [1])
        self._cycles = max(1, int(cycles))
        self._interval_sec = self._interval_from_ms(interval_ms)
        self._timeout_sec = max(5.0, float(timeout_sec))

    def _configure(self, tool_numbers=None, cycles=None, interval_ms=None, **_kw) -> None:
        """按套件页的刀号、次数更新本轮参数。"""
        if tool_numbers is not None:
            self._tools = self._normalize_tools(tool_numbers)
        if cycles is not None:
            self._cycles = self._coerce_int(cycles, self._cycles)
        if interval_ms is not None:
            self._interval_sec = self._interval_from_ms(interval_ms)

    @staticmethod
    def _normalize_tools(raw) -> list[int]:
        """收成 0–5 的刀号，保持传入顺序；空则回退 T1。"""
        tools: list[int] = []
        for item in list(raw or []):
            try:
                num = int(item)
            except (TypeError, ValueError):
                continue
            if 0 <= num <= 5 and num not in tools:
                tools.append(num)
        return tools or [1]

    @staticmethod
    def _interval_from_ms(value) -> float:
        """间隔毫秒转秒，限制在 0.2–60 秒。"""
        try:
            ms = int(value)
        except (TypeError, ValueError):
            ms = 500
        return max(0.2, min(ms, 60_000)) / 1000.0

    @staticmethod
    def _text(resp) -> str:
        """把回包转成文本。"""
        if isinstance(resp, (bytes, bytearray)):
            return bytes(resp).decode("utf-8", errors="replace")
        return "" if resp is None else str(resp)

    def _tool_in(self, text: str) -> int | None:
        """从状态或回包里取 |T:|。"""
        match = self._TOOL_RE.search(text or "")
        if not match:
            return None
        return int(match.group(1))

    def _wait_tool(self, tool: int) -> float:
        """轮询状态直到刀号一致。停止、报警或超时返回 -1。"""
        started = time.monotonic()
        while time.monotonic() - started < self._timeout_sec:
            if self._stop.is_set():
                return -1.0
            text = self._query_status() or ""
            if re.search(r"<(?:Alarm|ALARM)\b", text):
                self._log(f"[ERROR] 换刀过程报警: {text.strip()[:160]}")
                return -1.0
            if self._tool_in(text) == tool:
                return time.monotonic() - started
            if self._stop.wait(0.2):
                return -1.0
        return -1.0

    def _run(self) -> dict:
        """按刀号循环换刀，全部到位才算通过。"""
        ok = 0
        for index in range(self._cycles):
            if self._stop.is_set():
                break
            tool = self._tools[index % len(self._tools)]
            from utils.tool_change_cmd import tool_change_command

            cmd = tool_change_command(tool)
            self._log(f"第 {index + 1}/{self._cycles} 次 {cmd}")
            try:
                resp = self._send_sync(cmd)
            except Exception as exc:
                return {
                    "result": f"FAIL: {exc}",
                    "ok_rounds": ok,
                    "cycles": self._cycles,
                }
            text = self._text(resp)
            if re.search(r"error\s*:", text, re.I):
                self._log(f"[ERROR] {cmd} 被拒绝: {text.strip()[:160]}")
                break
            if self._tool_in(text) == tool:
                elapsed = 0.0
            else:
                elapsed = self._wait_tool(tool)
            if elapsed < 0:
                if self._stop.is_set():
                    break
                self._log(f"[ERROR] {cmd} 在 {self._timeout_sec:.0f}s 内刀号未变成 {tool}")
                break
            ok += 1
            self._log(f"第 {index + 1} 次 {cmd} 到位 {elapsed:.2f}s")
            if index < self._cycles - 1 and self._stop.wait(self._interval_sec):
                break
        if ok >= self._cycles:
            result = "OK"
        elif self._stop.is_set():
            result = "STOPPED"
        else:
            result = "NG"
        return {"result": result, "ok_rounds": ok, "cycles": self._cycles}
