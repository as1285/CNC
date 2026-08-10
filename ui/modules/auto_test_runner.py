from __future__ import annotations

import csv
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, QTimer, Qt, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from auto_test.common.executor import CommandExecutor
from auto_test.common.port import SerialCommandClient
from auto_test.controllers import (
    BacklashGapController,
    CenteringController,
    RFIDEraseController,
    RFIDWriteReadTestController,
    ToolChangeRFIDTestController,
    TravelSurveyController,
    XAbsG53RepeatController,
)
from auto_test.dispatch import ProductionTestDispatch
from auto_test.limit_trigger_repeat import LimitTriggerRepeatController
from auto_test.soft_limit_xy import SoftLimitXYHitController
from auto_test.suite_registry import (
    CATEGORY_EXPAND_DEFAULT,
    CATEGORY_ORDER,
    HOME_ITEM_NAME,
    MAGAZINE_SUBGROUPS,
    PRESETS,
    REGRESSION_ORDER,
    SUITE_BY_NAME,
    SUITE_ITEMS,
    default_run_order,
    estimate_total_sec,
    format_duration_cn,
    item_choice_specs,
    item_est_sec,
    item_param_specs,
    item_timeout_sec,
    validate_presets,
)
from utils.magazine_coords import (
    NON_T1_PARAMS,
    compute_magazine_coords_from_tool1,
    parse_magazine_coords_from_rx,
)
from ui.qt_style import PAD_PAGE, apply_compact_layout, make_scroll_text, tune_push_button, tune_spin_box
from ui.qt_widget_shims import QCheckBox, QGroupBox, QLabel, QPushButton, QProgressBar

_SETTINGS_ORG = "CNC4TestTool"
_SETTINGS_APP = "AutoTestRunner"
_QUIET_EXCHANGE_CMDS = frozenset({"?", "$X", "$x"})
# 旧套件项名 → 合并后的 RFID 读写项（写后读回校验）
_SUITE_ITEM_ALIASES: dict[str, str] = {
    "RFID读取测试": "RFID读写测试",
    "RFID写入读回校验": "RFID读写测试",
}
# 这些项用同步 send 读长回包，套件 200ms ? 轮询会抢 gRPC/串口应答
_PAUSE_STATUS_POLL_ITEMS = frozenset(
    {
        "子模块通信丢包率",
        "对刀原理回归",
    }
)


def _suite_result_is_pass(res: str | None) -> bool:
    if not res:
        return False
    u = str(res).upper()
    if u.startswith("SKIP") or u.startswith("FAIL") or "NG" in u or "TIMEOUT" in u or "STOPPED" in u:
        return False
    return "OK" in u or "DONE" in u or "PASS" in u


class _TestItem:
    def __init__(self, name: str, category: str, start_kw: dict | None = None):
        self.name = name
        self.category = category
        self.start_kw = start_kw or {}
        self.enabled = True
        self.checkbox: QCheckBox | None = None
        self.badge: QLabel | None = None
        self.param_spins: dict = {}
        self.param_choices: dict = {}
        self.result: str | None = None
        self.results: list[str] = []
        self.row_widget: QWidget | None = None


class _MsBitCycleRunner(QObject):
    """对齐外设测试：按 MS 位反向发令并等待到位（线程内同步 ? 轮询）。"""

    finished = Signal(dict)

    def __init__(
        self,
        send_sync,
        *,
        bit_index: int,
        cmd_set_1: str,
        cmd_set_0: str,
        label_1: str,
        label_0: str,
        cycles: int = 3,
        interval_ms: int = 0,
        timeout_sec: float = 30.0,
        settle_values: tuple[int, ...] | None = None,
        parent=None,
        on_log=None,
    ):
        super().__init__(parent)
        self._send_sync = send_sync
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
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self._on_log = on_log

    def start(self, cycles: int | None = None):
        if self.running:
            return
        if cycles is not None:
            try:
                self._cycles = max(1, int(cycles))
            except (TypeError, ValueError):
                pass
        self.running = True
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True, name="MsBitCycle")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _log(self, msg: str) -> None:
        if callable(self._on_log):
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _log_error(self, msg: str) -> None:
        self._log(f"[ERROR] {msg}")

    def _query_ms_bit(self) -> int | None:
        from auto_test.common.state import get_ms_bit

        return get_ms_bit(self._bit_index)

    def _wait_bit_in(self, targets: tuple[int, ...], timeout_sec: float | None = None) -> float:
        from auto_test.common.ms_verify import ms_bit_label, verify_ms_bit, wait_ms_bit_in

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
                f"等待 {ms_bit_label(self._bit_index, val)} 超时，目标={targets}"
            )
            return -1.0
        ok, detail = verify_ms_bit(self._bit_index, targets)
        if not ok:
            self._log_error(f"周期 MS 校验失败: {detail}")
            return -1.0
        return elapsed

    def _wait_bit(self, target: int) -> float:
        return self._wait_bit_in((target,))

    def _worker(self) -> None:
        ok_rounds = 0
        try:
            from auto_test.common.ms_verify import seed_ms_bits_from_query

            seed_ms_bits_from_query(self._send_sync)
            for i in range(self._cycles):
                if self._stop.is_set():
                    break
                if self._settle_values is not None:
                    if self._wait_bit_in(self._settle_values, timeout_sec=15.0) < 0:
                        self._log_error(f"第 {i + 1} 轮: 等待位稳定超时/停止")
                        if self._stop.is_set():
                            break
                        continue
                cur = self._query_ms_bit()
                if cur is None:
                    self._log_error(f"第 {i + 1} 轮: 周期 MS 无数据")
                    if self._stop.is_set():
                        break
                    continue
                if cur == 0:
                    cmd1, lbl1, tgt1 = self._cmd_set_1, self._label_1, 1
                    cmd2, lbl2, tgt2 = self._cmd_set_0, self._label_0, 0
                else:
                    cmd1, lbl1, tgt1 = self._cmd_set_0, self._label_0, 0
                    cmd2, lbl2, tgt2 = self._cmd_set_1, self._label_1, 1
                self._log(f"第 {i + 1} 轮: 位={cur} → {lbl1}({cmd1})")
                self._send_sync(cmd1)
                t1 = self._wait_bit(tgt1)
                if t1 < 0:
                    if self._stop.is_set():
                        break
                    continue
                if self._interval_sec > 0 and self._stop.wait(self._interval_sec):
                    break
                self._send_sync(cmd2)
                t2 = self._wait_bit(tgt2)
                if t2 < 0:
                    if self._stop.is_set():
                        break
                    continue
                ok_rounds += 1
                self._log(f"第 {i + 1} 轮: {lbl1} {t1:.2f}s, {lbl2} {t2:.2f}s")
                if self._interval_sec > 0 and i < self._cycles - 1:
                    if self._stop.wait(self._interval_sec):
                        break
            result = "OK" if ok_rounds >= self._cycles else ("STOPPED" if self._stop.is_set() else "NG")
            self.finished.emit({"result": result, "ok_rounds": ok_rounds, "cycles": self._cycles})
        except Exception as e:
            self.finished.emit({"result": f"FAIL: {e}"})
        finally:
            self.running = False
            self._stop.set()


class _StepListRunner(QObject):
    """多步指令序列 × cycles（辅助设备 / 排渣螺杆）。

    步骤指令可为 str（队列）或 bytes（实时单字节）；空指令仅作段落标记不发送。
    """

    finished = Signal(dict)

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
        super().__init__(parent)
        self._send_async = send_async
        self._steps = list(steps)
        # 场景可切换时由 factory(scenario) 重建步骤（排渣螺杆多场景）
        self._steps_factory = steps_factory
        self._cycles = max(1, int(cycles))
        self._interval = max(50, int(interval_ms))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self._on_log = on_log

    def start(self, cycles: int | None = None, *, scenario: str | None = None, **_kw):
        if self.running:
            return
        if cycles is not None:
            try:
                self._cycles = max(1, int(cycles))
            except (TypeError, ValueError):
                pass
        if scenario and callable(self._steps_factory):
            try:
                self._steps = list(self._steps_factory(str(scenario)))
            except Exception as e:
                self._log(f"场景 {scenario} 步骤生成失败，沿用上次: {e}")
        self.running = True
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True, name="StepList")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _log(self, msg: str) -> None:
        if callable(self._on_log):
            try:
                self._on_log(msg)
            except Exception:
                pass

    @staticmethod
    def _fmt_cmd(cmd: str | bytes) -> str:
        if isinstance(cmd, (bytes, bytearray)):
            return " ".join(f"0x{b:02X}" for b in cmd)
        return str(cmd) if cmd else "(标记)"

    def _worker(self) -> None:
        done = 0
        try:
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
                    self._send_async(cmd)
                    is_last = i == self._cycles - 1 and si == len(self._steps) - 1
                    if not is_last and self._stop.wait(self._interval / 1000.0):
                        stopped = True
                        break
                if stopped:
                    break
                done += 1
            result = "OK" if done >= self._cycles else ("STOPPED" if self._stop.is_set() else "NG")
            self.finished.emit({"result": result, "ok_rounds": done, "cycles": self._cycles})
        except Exception as e:
            self.finished.emit({"result": f"FAIL: {e}"})
        finally:
            self.running = False
            self._stop.set()


class _SpindleSpeedRunner(QObject):
    """主轴转速：启停 / 阶梯 / 倍率扫描综合套件。"""

    finished = Signal(dict)

    def __init__(self, send_sync, *, parent=None, on_log=None, base_rpm: int = 3000):
        super().__init__(parent)
        self._send_sync = send_sync
        self._base_rpm = max(0, int(base_rpm))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self._on_log = on_log
        self._scenario = "full_suite"
        self._rounds = 1

    def start(self, *, scenario: str | None = None, rounds: int | None = None, **_kw):
        if self.running:
            return
        if scenario:
            self._scenario = str(scenario)
        if rounds is not None:
            try:
                self._rounds = max(1, int(rounds))
            except (TypeError, ValueError):
                pass
        self.running = True
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._worker, daemon=True, name="SpindleSpeed"
        )
        self._thread.start()

    def stop(self):
        self._stop.set()
        try:
            self._send_sync("M05")
        except Exception:
            pass

    def _log(self, msg: str) -> None:
        if callable(self._on_log):
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _worker(self) -> None:
        from utils.spindle_speed_auto import DEFAULT_SPEED_STEPS, run_spindle_speed_auto

        try:
            def query_status():
                try:
                    resp = self._send_sync("?")
                except Exception:
                    return None
                if isinstance(resp, (bytes, bytearray)):
                    return resp.decode("utf-8", errors="replace")
                return str(resp) if resp is not None else None

            report = run_spindle_speed_auto(
                self._scenario,
                base_rpm=self._base_rpm,
                speed_steps=DEFAULT_SPEED_STEPS,
                send=lambda cmd: self._send_sync(cmd),
                log=self._log,
                stop_wait=lambda sec: self._stop.wait(sec),
                query_status=query_status,
                rounds=self._rounds,
                hold_sec=1.5,
                gap_sec=0.4,
            )
            result = "OK" if report.ok else (
                "STOPPED" if "STOPPED" in report.detail else "NG"
            )
            self.finished.emit(
                {
                    "result": result,
                    "summary": report.summary(),
                    "detail": report.detail,
                }
            )
        except Exception as e:
            try:
                self._send_sync("M05")
            except Exception:
                pass
            self.finished.emit({"result": f"FAIL: {e}"})
        finally:
            self.running = False
            self._stop.set()


class _FnReportRunner(QObject):
    """通用：在后台线程调用返回 PrincipleReport 的函数。"""

    finished = Signal(dict)

    def __init__(self, send_sync, *, run_fn, parent=None, on_log=None, name="Principle"):
        super().__init__(parent)
        self._send_sync = send_sync
        self._run_fn = run_fn
        self._name = name
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self._on_log = on_log
        self._start_kw: dict = {}

    def start(self, **kw):
        if self.running:
            return
        self._start_kw = dict(kw or {})
        self.running = True
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._worker, daemon=True, name=self._name
        )
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _log(self, msg: str) -> None:
        if callable(self._on_log):
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _query_status(self) -> str | None:
        try:
            resp = self._send_sync("?")
        except Exception:
            return None
        if isinstance(resp, (bytes, bytearray)):
            return resp.decode("utf-8", errors="replace")
        return str(resp) if resp is not None else None

    def _query_ms_bit(self, bit_index: int) -> int | None:
        from auto_test.common.state import get_ms_bit

        # 先用 ? 刷新缓存
        text = self._query_status() or ""
        m = re.search(r"<[^>]*MS:([0-9]+)", text) or re.search(r"MS:([0-9]+)", text)
        if m:
            from auto_test.common.state import machstate

            machstate.ms_bits = m.group(1)
        return get_ms_bit(bit_index)

    def _wait_ms_bit(
        self, bit_index: int, targets: tuple[int, ...], timeout: float
    ) -> float:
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

    def _worker(self) -> None:
        import inspect

        try:
            cand = {
                "send": lambda cmd: self._send_sync(cmd),
                "log": self._log,
                "stop_wait": lambda sec: self._stop.wait(sec),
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
            self._log(summary)
            self.finished.emit({"result": result, "summary": summary})
        except Exception as e:
            self.finished.emit({"result": f"FAIL: {e}"})
        finally:
            self.running = False
            self._stop.set()


class _ChipStallRunner(QObject):
    """排渣螺杆堵转保护：模拟「停→反转3s→正转」×3 后停机。"""

    finished = Signal(dict)

    def __init__(self, send_sync, *, parent=None, on_log=None, screw_keys=None):
        super().__init__(parent)
        self._send_sync = send_sync
        self._screw_keys = list(screw_keys or ("front", "left", "right"))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self._on_log = on_log

    def start(self, **_kw):
        if self.running:
            return
        self.running = True
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True, name="ChipStall")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _log(self, msg: str) -> None:
        if callable(self._on_log):
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _query_ms(self) -> dict[str, int] | None:
        from utils.chip_auger_stall_test import parse_ms_fields_from_status

        try:
            resp = self._send_sync("?")
        except Exception:
            return None
        text = (
            resp.decode("utf-8", errors="replace")
            if isinstance(resp, (bytes, bytearray))
            else (str(resp) if resp is not None else "")
        )
        return parse_ms_fields_from_status(text)

    def _worker(self) -> None:
        from utils.chip_auger_stall_test import run_simulate_recover, stall_spec_summary

        try:
            self._log(stall_spec_summary())
            report = run_simulate_recover(
                self._screw_keys,
                send=lambda cmd: self._send_sync(cmd),
                log=self._log,
                stop_wait=lambda sec: self._stop.wait(sec),
                query_ms=self._query_ms,
            )
            result = "OK" if report.ok else (
                "STOPPED" if any(r.verdict == "STOPPED" for r in report.results) else "NG"
            )
            self.finished.emit(
                {
                    "result": result,
                    "summary": report.summary(),
                    "details": [
                        {
                            "name": r.name,
                            "verdict": r.verdict,
                            "recover_count": r.recover_count,
                            "detail": r.detail,
                        }
                        for r in report.results
                    ],
                }
            )
        except Exception as e:
            self.finished.emit({"result": f"FAIL: {e}"})
        finally:
            self.running = False
            self._stop.set()


class _FourthAxisAgingRunner(QObject):
    """第四轴 A± 快速往返 + 回位误差丢步检查（对齐外设第四轴页）。"""

    finished = Signal(dict)

    def __init__(self, send_sync, *, parent=None, on_log=None):
        super().__init__(parent)
        self._send_sync = send_sync
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self._on_log = on_log
        self._rounds = 5
        self._check_lost = True

    def start(self, *, rounds: int | None = None, check_lost_steps: bool | None = None, **_kw):
        if self.running:
            return
        if rounds is not None:
            try:
                self._rounds = max(1, int(rounds))
            except (TypeError, ValueError):
                pass
        if check_lost_steps is not None:
            self._check_lost = bool(check_lost_steps)
        self.running = True
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._worker, daemon=True, name="FourthAxisAging"
        )
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _log(self, msg: str) -> None:
        if callable(self._on_log):
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _query_status(self):
        try:
            resp = self._send_sync("?")
        except Exception:
            return None
        if isinstance(resp, (bytes, bytearray)):
            return resp.decode("utf-8", errors="replace")
        return str(resp) if resp is not None else None

    def _worker(self) -> None:
        from utils.fourth_axis_aging import DEFAULT_ANGLES_DEG, run_fourth_axis_aging

        try:
            report = run_fourth_axis_aging(
                angles_deg=DEFAULT_ANGLES_DEG,
                feed_deg_min=3000.0,
                send=lambda cmd: self._send_sync(cmd),
                log=self._log,
                stop_wait=lambda sec: self._stop.wait(sec),
                rounds=self._rounds,
                check_lost_steps=self._check_lost,
                query_status=self._query_status,
            )
            detail = str(report.detail or "")
            if report.ok:
                result = "OK"
            elif "STOPPED" in detail:
                result = "STOPPED"
            elif detail.startswith("TIMEOUT"):
                result = "TIMEOUT"
            else:
                result = f"NG:丢步 {report.lost_steps} 次"
            self.finished.emit(
                {
                    "result": result,
                    "summary": report.summary(),
                    "detail": detail,
                }
            )
        except Exception as e:
            self.finished.emit({"result": f"FAIL: {e}"})
        finally:
            self.running = False
            self._stop.set()


class _MagazineCoordsFromT1Runner(QObject):
    """读取 $T，按 1 号刀偏置换算并写回其余刀位坐标。"""

    finished = Signal(dict)

    def __init__(self, send_sync, *, parent=None, on_log=None):
        super().__init__(parent)
        self._send_sync = send_sync
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self._on_log = on_log

    def start(self, **_kw):
        if self.running:
            return
        self.running = True
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._worker, daemon=True, name="MagazineCoordsFromT1"
        )
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _log(self, msg: str) -> None:
        if callable(self._on_log):
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _rx_text(self, response) -> str:
        if response is None:
            return ""
        if isinstance(response, (bytes, bytearray)):
            return bytes(response).decode("utf-8", errors="replace")
        return str(response)

    def _read_coords(self) -> dict[int, float]:
        resp = self._send_sync("$T")
        return parse_magazine_coords_from_rx(self._rx_text(resp))

    def _worker(self) -> None:
        try:
            if self._stop.is_set():
                self.finished.emit({"result": "STOPPED"})
                return
            self._log("读取 $T …")
            coords = self._read_coords()
            need = (210, 211, 212, 228, 229, 230)
            if any(p not in coords for p in need):
                self.finished.emit({"result": "NG: $T 缺少 1 号刀坐标"})
                return
            t1_v = (coords[210], coords[211], coords[212])
            t1_h = (coords[228], coords[229], coords[230])
            self._log(
                f"T1 竖={t1_v[0]:.3f},{t1_v[1]:.3f},{t1_v[2]:.3f} "
                f"横={t1_h[0]:.3f},{t1_h[1]:.3f},{t1_h[2]:.3f}"
            )
            computed = compute_magazine_coords_from_tool1(t1_v, t1_h)
            wrote = 0
            for p in NON_T1_PARAMS:
                if self._stop.is_set():
                    self.finished.emit({"result": "STOPPED"})
                    return
                val = f"{computed[p]:.3f}"
                self._send_sync(f"${p}={val}")
                wrote += 1
            self._log(f"已写回 {wrote} 条非 1 号刀坐标，复核 $T …")
            after = self._read_coords()
            bad: list[str] = []
            for p in (213, 214, 215, 231, 232, 233):
                if p not in after or abs(after[p] - computed[p]) > 0.02:
                    bad.append(f"${p}")
            if bad:
                self.finished.emit({"result": f"NG: 复核不符 {','.join(bad)}"})
                return
            self.finished.emit({"result": "OK", "wrote": wrote})
        except Exception as e:
            self.finished.emit({"result": f"FAIL: {e}"})
        finally:
            self.running = False
            self._stop.set()


class _CollapsibleGroupBox(QWidget):
    def __init__(
        self,
        title: str,
        expanded: bool = True,
        parent=None,
        *,
        on_select_all=None,
        on_clear=None,
    ):
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(4)
        self._btn = QPushButton(self, text=title)
        self._btn.setCheckable(True)
        self._btn.setChecked(expanded)
        self._btn.setMinimumHeight(26)
        self._btn.clicked.connect(self._toggle)
        self._apply_button_style(expanded)
        head.addWidget(self._btn, 1)
        # clicked 会带 checked 布尔；回调是带默认参数的 lambda，若直连会被这个
        # 布尔顶掉默认值（分类名变成 False），故统一吞掉信号参数再无参调用。
        if callable(on_select_all):
            all_btn = QPushButton(self, text="全选", compact=True)
            tune_push_button(all_btn, role="compact")
            all_btn.setFixedWidth(44)
            all_btn.clicked.connect(lambda *_a, _f=on_select_all: _f())
            head.addWidget(all_btn)
            self._select_all_btn = all_btn
        if callable(on_clear):
            clr_btn = QPushButton(self, text="清空", compact=True)
            tune_push_button(clr_btn, role="compact")
            clr_btn.setFixedWidth(44)
            clr_btn.clicked.connect(lambda *_a, _f=on_clear: _f())
            head.addWidget(clr_btn)
            self._clear_btn = clr_btn
        self._layout.addLayout(head)

        self._content = QWidget(self)
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(8, 6, 8, 6)
        self._content_layout.setSpacing(4)
        self._content.setVisible(expanded)
        self._content.setObjectName("suiteCatBody")
        self._content.setStyleSheet(
            "QWidget#suiteCatBody {"
            "  border: 1px solid #ccc;"
            "  border-top: none;"
            "  border-radius: 0 0 3px 3px;"
            "  background: #fafafa;"
            "}"
        )
        self._layout.addWidget(self._content)

    def content_layout(self) -> QVBoxLayout:
        return self._content_layout

    def set_expanded(self, expanded: bool) -> None:
        """外部展开/收起（勾选后自动展开、筛选命中时展开）。"""
        self._btn.setChecked(bool(expanded))
        self._toggle(bool(expanded))

    def set_title(self, text: str) -> None:
        self._btn.setText(text)

    def _apply_button_style(self, checked: bool) -> None:
        radius = "3px 3px 0 0" if checked else "3px"
        bottom = "border-bottom: none; " if checked else ""
        self._btn.setStyleSheet(
            f"QPushButton {{ text-align: left; padding: 3px 8px; "
            f"border: 1px solid #ccc; border-radius: {radius}; "
            f"background: #ebebeb; font-weight: bold; }}"
            f"QPushButton:checked {{ {bottom}border-radius: 3px 3px 0 0; "
            f"background: #e2e2e2; }}"
        )

    def _toggle(self, checked: bool):
        self._content.setVisible(checked)
        self._apply_button_style(checked)


class AutoTestRunner(QObject):
    _POLL_MS = 200
    # 兜底超时；实际按 suite_registry.item_timeout_sec(项名) 逐项设定
    _TEST_TIMEOUT_MS = 600000
    # 启动后若控制器既未置 running 也未回报结果，视为前置条件不满足
    _START_GRACE_MS = 2500
    # 后台线程请求刷新结果区日志（QueuedConnection → 主线程）
    _request_log_flush = Signal()

    def __init__(self, parent, notebook, send_command_async, is_connected, log):
        super().__init__()
        self._request_log_flush.connect(
            self._flush_pending_log_ui, Qt.ConnectionType.QueuedConnection
        )
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.result_text: QPlainTextEdit | None = None
        self._client: SerialCommandClient | None = None
        self._executor: CommandExecutor | None = None
        self._poll_timer: QTimer | None = None
        self._controllers: dict = {}
        self._dispatch = ProductionTestDispatch()
        self._shutdown = False
        self._running_index = -1
        self._test_items: list[_TestItem] = []
        self._root_tab: QWidget | None = None
        self._count_label: QLabel | None = None
        self._timeout_timer: QTimer | None = None
        self._round_history: list[dict] = []
        self._fail_fast = True
        self._suite_started_at: float | None = None
        self._suite_elapsed_sec = 0.0
        self._last_summary_lines: list[str] = []
        self._settings = QSettings(_SETTINGS_ORG, _SETTINGS_APP)
        # 运行代号：每次开始 +1；迟到的 finished / 定时器按代号丢弃，避免串轮污染统计
        self._run_gen = 0
        self._suite_active = False
        self._queued_tests: list[tuple[int, _TestItem]] = []
        self._current_ctrl = None
        self._current_test_name = ""
        self._test_start_time = 0.0
        self._current_round_no = 1
        self._suite_rounds = 1
        self._skip_requested = False
        self._filter_edit = None
        self._est_label: QLabel | None = None
        self._suite_log_lock = threading.Lock()
        self._suite_log_path: str | None = None
        self._suite_log_file = None
        self._pending_log_lines: list[str] = []
        self._pending_log_flush_armed = False

    def _send_sync(self, cmd: str | bytes):
        """同步发令（外设 MS 位轮询 / 回零 / 排渣步骤用）。"""
        send = getattr(self.parent, "send_command", None)
        if callable(send):
            return send(cmd, quick_debug_ui=False, log_level="DEBUG")
        self.send_command_async(cmd, log_level="INFO", quick_debug_ui=False, clear_result=False)
        time.sleep(0.15)
        return None

    def _on_client_exchange(self, cmd: str) -> None:
        """过滤状态查询/解锁刷屏，仅记录有意义的发送。"""
        text = str(cmd or "").strip()
        if not text or text in _QUIET_EXCHANGE_CMDS:
            return
        if text.startswith("?") or text.upper() == "$X":
            return
        self._append_log(f"发送: {text}")

    def is_suite_running(self) -> bool:
        """场景套件是否正在执行（以运行标志为准，不看按钮状态）。"""
        return bool(self._suite_active)

    def create_tab(self, notebook=None, *, tab_title: str = "自动化测试"):
        """创建自动化测试（场景套件）页。"""
        target = notebook if notebook is not None else self.notebook
        tab = QWidget(target)
        self._root_tab = tab
        target.addTab(tab, tab_title)
        root = QVBoxLayout(tab)
        apply_compact_layout(
            root, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1]), spacing=4
        )

        top_row = QHBoxLayout()
        self.select_all_btn = QPushButton(tab, text="全选", command=self._select_all, compact=True)
        self.deselect_all_btn = QPushButton(tab, text="全不选", command=self._deselect_all, compact=True)
        tune_push_button(self.select_all_btn, role="compact")
        tune_push_button(self.deselect_all_btn, role="compact")
        self._count_label = QLabel(tab, text="已选 0/0 项")
        self._count_label.setStyleSheet("color: #666;")
        self._preset_combo = QComboBox(tab)
        self._preset_combo.addItem("（场景预设）", "")
        for name, names in PRESETS.items():
            est = format_duration_cn(estimate_total_sec(names))
            self._preset_combo.addItem(f"{name}（{len(names)}项/约{est}）", name)
            self._preset_combo.setItemData(
                self._preset_combo.count() - 1,
                "、".join(names),
                Qt.ItemDataRole.ToolTipRole,
            )
        self._preset_combo.setMinimumWidth(190)
        self._preset_combo.setToolTip("选择后自动勾选对应项目")
        self._preset_combo.currentIndexChanged.connect(self._on_preset_combo_changed)
        self._apply_preset_btn = QPushButton(
            tab, text="应用预设", command=self._apply_selected_preset, compact=True
        )
        tune_push_button(self._apply_preset_btn, role="compact")
        self.rerun_failed_btn = QPushButton(
            tab, text="重跑失败项", command=self._select_failed_only, compact=True
        )
        tune_push_button(self.rerun_failed_btn, role="compact")
        self.rerun_failed_btn.setEnabled(False)
        self.rerun_failed_btn.setToolTip("仅勾选上次未通过的项目，便于复测")
        self._fail_fast_cb = QCheckBox(tab, text="失败即停", command=self._on_fail_fast_toggle)
        self._fail_fast_cb.setChecked(True)
        self._fail_fast_cb.setToolTip("任一项 FAIL/NG/TIMEOUT 后停止后续项")
        self._rounds_label = QLabel(tab, text="次数:")
        self._rounds_spin = QSpinBox(tab)
        self._rounds_spin.setRange(1, 9999)
        self._rounds_spin.setValue(1)
        self._rounds_spin.setToolTip("整轮勾选项目重复执行次数")
        self._rounds_spin.valueChanged.connect(lambda _v: self._on_rounds_changed())
        tune_spin_box(self._rounds_spin, chars=4)
        self.start_btn = QPushButton(tab, text="开始测试", command=self._start_all, primary=True)
        self.skip_btn = QPushButton(
            tab, text="跳过当前", command=self._skip_current_test, compact=True
        )
        tune_push_button(self.skip_btn, role="compact")
        self.skip_btn.setEnabled(False)
        self.skip_btn.setToolTip("放弃当前项并继续后续队列（不中断整轮）")
        self.stop_btn = QPushButton(tab, text="停止", command=self._stop_all, compact=True)
        self.stop_btn.setEnabled(False)
        top_row.addWidget(self.select_all_btn)
        top_row.addWidget(self.deselect_all_btn)
        top_row.addWidget(self._count_label)
        top_row.addWidget(self._preset_combo)
        top_row.addWidget(self._apply_preset_btn)
        top_row.addWidget(self.rerun_failed_btn)
        top_row.addWidget(self._fail_fast_cb)
        top_row.addWidget(self._rounds_label)
        top_row.addWidget(self._rounds_spin)
        top_row.addStretch(1)
        top_row.addWidget(self.start_btn)
        top_row.addWidget(self.skip_btn)
        top_row.addWidget(self.stop_btn)
        root.addLayout(top_row)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        filter_row.addWidget(QLabel(tab, text="筛选:"))
        self._filter_edit = QLineEdit(tab)
        self._filter_edit.setPlaceholderText("按名称或标签过滤，如 rfid / 回归 / 主轴")
        self._filter_edit.setClearButtonEnabled(True)
        self._filter_edit.textChanged.connect(self._apply_item_filter)
        self._filter_edit.setMaximumWidth(280)
        filter_row.addWidget(self._filter_edit)
        self._est_label = QLabel(tab, text="预估耗时: —")
        self._est_label.setStyleSheet("color: #666;")
        filter_row.addWidget(self._est_label)
        filter_row.addStretch(1)
        root.addLayout(filter_row)

        self.progress_bar = QProgressBar(tab)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("待命")
        root.addWidget(self.progress_bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        scroll = QScrollArea(tab)
        scroll.setWidgetResizable(True)
        self._scroll_content = QWidget()
        self._check_layout = QVBoxLayout(self._scroll_content)
        self._check_layout.setContentsMargins(4, 4, 4, 4)
        self._check_layout.setSpacing(6)
        self._check_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self._scroll_content)
        split.addWidget(scroll)

        log_wrap, self.result_text = make_scroll_text(tab, height_lines=18, read_only=True)
        self.result_text.setMaximumBlockCount(2000)
        split.addWidget(log_wrap)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([420, 580])
        root.addWidget(split, 1)

        status_row = QHBoxLayout()
        status_row.addWidget(QLabel(tab, text="运行状态:"))
        self._run_status_label = QLabel(tab, text="未运行")
        self._run_status_label.setWordWrap(True)
        status_row.addWidget(self._run_status_label, 1)
        root.addLayout(status_row)

        stats_group = QGroupBox(tab, text="统计数据")
        stats_grid = QGridLayout(stats_group)
        stats_grid.setContentsMargins(8, 12, 8, 6)
        stats_grid.setHorizontalSpacing(10)
        stats_grid.setVerticalSpacing(2)
        self._stat_total_label = QLabel(stats_group, text="0")
        self._stat_pass_label = QLabel(stats_group, text="0")
        self._stat_fail_label = QLabel(stats_group, text="0")
        self._stat_rate_label = QLabel(stats_group, text="0%")
        self._stat_avg_label = QLabel(stats_group, text="0.00s")
        self._stat_max_name_label = QLabel(stats_group, text="无")
        self._stat_max_time_label = QLabel(stats_group, text="0.00s")
        self._stat_elapsed_label = QLabel(stats_group, text="0.0s")
        for col, (lab, val) in enumerate(
            (
                ("测试次数:", self._stat_total_label),
                ("成功:", self._stat_pass_label),
                ("失败:", self._stat_fail_label),
                ("成功率:", self._stat_rate_label),
            )
        ):
            stats_grid.addWidget(QLabel(stats_group, text=lab), 0, col * 2, Qt.AlignmentFlag.AlignRight)
            stats_grid.addWidget(val, 0, col * 2 + 1, Qt.AlignmentFlag.AlignLeft)
        for col, (lab, val) in enumerate(
            (
                ("平均耗时:", self._stat_avg_label),
                ("最长项目:", self._stat_max_name_label),
                ("最长耗时:", self._stat_max_time_label),
                ("总耗时:", self._stat_elapsed_label),
            )
        ):
            stats_grid.addWidget(QLabel(stats_group, text=lab), 1, col * 2, Qt.AlignmentFlag.AlignRight)
            stats_grid.addWidget(val, 1, col * 2 + 1, Qt.AlignmentFlag.AlignLeft)
        root.addWidget(stats_group)

        report_row = QHBoxLayout()
        self._export_txt_btn = QPushButton(
            tab, text="导出结果", command=self._export_results, compact=True
        )
        self._export_csv_btn = QPushButton(
            tab, text="导出 CSV", command=self._export_csv, compact=True
        )
        self._export_word_btn = QPushButton(
            tab, text="Word 报告", command=self._export_word, compact=True
        )
        self._clear_log_btn = QPushButton(
            tab, text="清空日志", command=self._clear_result_log, compact=True
        )
        for btn in (
            self._export_txt_btn,
            self._export_csv_btn,
            self._export_word_btn,
            self._clear_log_btn,
        ):
            tune_push_button(btn, role="compact")
            report_row.addWidget(btn)
        report_row.addStretch(1)
        root.addLayout(report_row)

        self.parent.schedule_ui(0, self._finish_init)

    def _finish_init(self):
        if self._shutdown or self._executor is not None:
            return
        self._setup_executor()
        self._build_test_list(self._scroll_content)
        self._restore_settings()
        self._validate_registry()

    def _setup_executor(self):
        self._client = SerialCommandClient(
            self.send_command_async,
            on_exchange=self._on_client_exchange,
        )
        self._executor = CommandExecutor(self._client)
        self._executor.auto_unlock_enabled = True
        self._init_controllers()

    def _validate_registry(self) -> None:
        """启动即校验注册表/预设一致性，避免带着坏预设上线。"""
        try:
            validate_presets()
        except Exception as e:
            self._append_log(f"[警告] 测试项注册表校验失败: {e}")

    def _init_controllers(self):
        self._controllers = {}
        self._test_items = []
        for spec in SUITE_ITEMS:
            self._test_items.append(
                _TestItem(spec.name, spec.category, dict(spec.start_kw))
            )
        self._init_default_controllers()

    def _init_default_controllers(self):
        ctrl = TravelSurveyController(self._executor)
        ctrl.setParent(self._root_tab or self.parent)
        ctrl.progress.connect(lambda msg: self._append_log(f"[行程摸底] {msg}"))
        ctrl.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        for k in ("行程摸底-X", "行程摸底-Y", "行程摸底-Z"):
            self._controllers[k] = ctrl

        ctrl2 = LimitTriggerRepeatController(self._executor)
        ctrl2.setParent(self._root_tab or self.parent)
        if hasattr(ctrl2, "progress"):
            ctrl2.progress.connect(lambda msg: self._append_log(f"[限位触发] {msg}"))
        ctrl2.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["限位触发-XYZ"] = ctrl2

        # 精度：X/Y/Z 各轴共用同一控制器，轴向由 start_kw["axis"] 决定
        ctrl3 = XAbsG53RepeatController(self._executor)
        ctrl3.setParent(self._root_tab or self.parent)
        ctrl3.finished.connect(self._on_xabs_finished, Qt.ConnectionType.QueuedConnection)
        for axis in ("X", "Y", "Z"):
            self._controllers[f"G53重复精度-{axis}"] = ctrl3

        ctrl4 = BacklashGapController(self._executor)
        ctrl4.setParent(self._root_tab or self.parent)
        ctrl4.finished.connect(self._on_backlash_finished, Qt.ConnectionType.QueuedConnection)
        for axis in ("X", "Y", "Z"):
            self._controllers[f"回程间隙-{axis}"] = ctrl4

        for name, cls in [
            ("RFID读写测试", RFIDWriteReadTestController),
            ("RFID擦除测试", RFIDEraseController),
            ("装取刀RFID测试", ToolChangeRFIDTestController),
            ("分中测试-50x50", CenteringController),
            ("XY软限位撞击", SoftLimitXYHitController),
        ]:
            c = cls(self._executor)
            c.setParent(self._root_tab or self.parent)
            if hasattr(c, "progress"):
                c.progress.connect(lambda msg, n=name: self._append_log(f"[{n}] {msg}"))
            if hasattr(c, "finished"):
                if name == "XY软限位撞击":
                    c.finished.connect(self._on_soft_limit_finished, Qt.ConnectionType.QueuedConnection)
                else:
                    c.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
            self._controllers[name] = c

        self._wire_dispatch_handlers()

        # 外设：对齐外设测试页（MS 位等待 / 完整步骤序列）
        parent_w = self._root_tab or self.parent
        log_fn = lambda msg, n="外设": self._append_log(f"[{n}] {msg}")

        spindle = _MsBitCycleRunner(
            self._send_sync,
            bit_index=28,
            cmd_set_1="M234",
            cmd_set_0="M233",
            label_1="松刀",
            label_0="紧刀",
            cycles=3,
            settle_values=(0, 1),
            parent=parent_w,
            on_log=lambda m: log_fn(m, "主轴刀柄"),
        )
        spindle.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["主轴刀柄自动测试"] = spindle

        spindle_spd = _SpindleSpeedRunner(
            self._send_sync,
            parent=parent_w,
            on_log=lambda m: log_fn(m, "主轴转速"),
            base_rpm=3000,
        )
        spindle_spd.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["主轴转速自动测试"] = spindle_spd

        probe = _MsBitCycleRunner(
            self._send_sync,
            bit_index=29,
            cmd_set_1="M122",
            cmd_set_0="M121",
            label_1="下移",
            label_0="上移",
            cycles=3,
            settle_values=(0, 1),
            parent=parent_w,
            on_log=lambda m: log_fn(m, "探针"),
        )
        probe.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["探针自动测试"] = probe

        door = _MsBitCycleRunner(
            self._send_sync,
            bit_index=27,
            cmd_set_1="M117",
            cmd_set_0="M118",
            label_1="开门",
            label_0="关门",
            cycles=3,
            timeout_sec=45.0,
            settle_values=(0, 1),
            parent=parent_w,
            on_log=lambda m: log_fn(m, "刀库门"),
        )
        door.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["刀库门自动测试"] = door

        vise = _MsBitCycleRunner(
            self._send_sync,
            bit_index=37,
            cmd_set_1="M242",
            cmd_set_0="M241",
            label_1="夹紧",
            label_0="松开",
            cycles=3,
            interval_ms=3000,
            settle_values=(0, 1),
            parent=parent_w,
            on_log=lambda m: log_fn(m, "虎钳"),
        )
        vise.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["虎钳自动测试"] = vise

        aux_steps = [
            ("左喷淋开", "M7"),
            ("右喷淋开", "M8"),
            ("喷淋关", "M9"),
            ("前吹渣开", "M104"),
            ("中吹渣开", "M105"),
            ("后吹渣开", "M106"),
            ("吹渣关", "M107"),
            ("空气净化风扇开", "M102"),
            ("空气净化风扇关", "M103"),
            ("真空吸盘开", "M125"),
            ("真空吸盘关", "M126"),
            ("照明灯开", "M138"),
            ("照明灯关", "M139"),
            ("状态灯红色", "M244"),
            ("状态灯蓝色", "M245"),
            ("状态灯绿色", "M246"),
            ("主轴灯光开", "M247"),
            ("主轴灯光关", "M248"),
        ]
        aux = _StepListRunner(
            lambda cmd: self._send_sync(cmd),
            aux_steps,
            cycles=2,
            interval_ms=1200,
            parent=parent_w,
            on_log=lambda m: log_fn(m, "辅助"),
        )
        aux.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["辅助设备自动测试"] = aux

        from utils.chip_auger_auto_scenarios import build_chip_auger_steps

        # 综合套件：基础启停/规范换向/速度阶梯/三路并发/实时/队列+实时
        chip_steps = build_chip_auger_steps("full_suite")
        chip = _StepListRunner(
            lambda cmd: self._send_sync(cmd),
            chip_steps,
            cycles=1,
            interval_ms=500,
            parent=parent_w,
            on_log=lambda m: log_fn(m, "排渣"),
            steps_factory=build_chip_auger_steps,
        )
        chip.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["排渣螺杆自动测试"] = chip

        aging = _FourthAxisAgingRunner(
            self._send_sync,
            parent=parent_w,
            on_log=lambda m: log_fn(m, "第四轴往返"),
        )
        aging.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["第四轴往返丢步检查"] = aging

        stall = _ChipStallRunner(
            self._send_sync,
            parent=parent_w,
            on_log=lambda m: log_fn(m, "堵转"),
        )
        stall.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["排渣螺杆堵转保护"] = stall

        from utils.homing_principle_auto import run_homing_suite

        home = _FnReportRunner(
            self._send_sync,
            run_fn=run_homing_suite,
            parent=parent_w,
            on_log=lambda m: self._append_log(f"[回零] {m}"),
            name="HomingSuite",
        )
        home.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers[HOME_ITEM_NAME] = home

        mag = _MagazineCoordsFromT1Runner(
            self._send_sync,
            parent=parent_w,
            on_log=lambda m: self._append_log(f"[刀库坐标] {m}"),
        )
        mag.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
        self._controllers["刀库坐标按1号刀换算"] = mag

        # 回归分类：原理回归 / 5.3 换刀分支
        from utils.branch53_regression_auto import run_toolchange_interlock
        from utils.peripheral_principle_auto import (
            run_aux_principle,
            run_chip_auger_principle,
            run_fourth_axis_principle,
            run_magazine_principle,
            run_tool_setting_principle,
            run_vise_principle,
        )
        from utils.packet_loss_stability_auto import run_packet_loss_stability
        from utils.spindle_principle_auto import run_spindle_principle_auto

        def _wire_fn(name: str, fn, log_tag: str) -> None:
            r = _FnReportRunner(
                self._send_sync,
                run_fn=fn,
                parent=parent_w,
                on_log=lambda m, t=log_tag: self._append_log(f"[{t}] {m}"),
                name=name.replace(" ", ""),
            )
            r.finished.connect(self._on_ctrl_finished, Qt.ConnectionType.QueuedConnection)
            self._controllers[name] = r

        _wire_fn("主轴原理回归", run_spindle_principle_auto, "主轴原理")
        _wire_fn("刀库原理回归", run_magazine_principle, "刀库原理")
        _wire_fn("5.3换刀过程互锁", run_toolchange_interlock, "换刀互锁")
        _wire_fn("对刀原理回归", run_tool_setting_principle, "对刀原理")
        _wire_fn("第四轴原理回归", run_fourth_axis_principle, "第四轴原理")
        _wire_fn("虎钳原理回归", run_vise_principle, "虎钳原理")
        _wire_fn("辅助设备原理回归", run_aux_principle, "辅助原理")
        _wire_fn("排渣螺杆原理回归", run_chip_auger_principle, "排渣原理")
        _wire_fn("子模块通信丢包率", run_packet_loss_stability, "丢包率")

    def _wire_dispatch_handlers(self) -> None:
        """注册本页控制器的 PROBE / RFID 回调（独立于生产测试全局 dispatch）。"""
        self._dispatch.clear()
        centering = self._controllers.get("分中测试-50x50")
        if centering is not None and hasattr(centering, "on_probe"):
            self._dispatch.register_probe_xyz(centering.on_probe)
        for name in ("RFID读写测试", "RFID擦除测试"):
            ctrl = self._controllers.get(name)
            if ctrl is not None and hasattr(ctrl, "on_rfid_result"):
                self._dispatch.register_rfid(ctrl.on_rfid_result)
        tool_chg = self._controllers.get("装取刀RFID测试")
        if tool_chg is not None and hasattr(tool_chg, "on_rfid_result"):
            self._dispatch.register_tool_change(tool_chg.on_rfid_result)

    def _on_soft_limit_finished(self):
        ctrl = self._controllers.get("XY软限位撞击")
        result = getattr(ctrl, "last_result", "OK") if ctrl is not None else "OK"
        hits = getattr(ctrl, "_hit_count", 0) if ctrl is not None else 0
        cycles = getattr(ctrl, "_cycle", 0) if ctrl is not None else 0
        self._on_ctrl_finished(
            {"result": result, "cycles": cycles, "hits": hits}
        )

    def _ctrl_result_str(self, result) -> str:
        if isinstance(result, dict):
            res = str(result.get("result", "OK"))
            detail = str(result.get("detail") or "").strip()
            if detail and not _suite_result_is_pass(res):
                return f"{res} ({detail})"
            return res
        if isinstance(result, tuple):
            return f"axis={result[0]}"
        return str(result)

    def _on_xabs_finished(self, axis: str, full: list, stats: dict):
        self._on_ctrl_finished({"result": f"{axis} OK" if stats else f"{axis} NG", "axis": axis})

    def _on_backlash_finished(self, axis: str, full: list, stats: dict):
        self._on_ctrl_finished({"result": f"{axis} OK" if full else f"{axis} NG", "axis": axis})

    def _on_ctrl_finished(self, result):
        if self._shutdown:
            return
        # 套件已结束（停止/断连/失败即停）后迟到的信号一律丢弃，避免污染统计
        if not self._suite_active:
            return
        self._cancel_timeout()
        elapsed = time.monotonic() - self._test_start_time
        name = self._current_test_name
        item = next((i for i in self._test_items if i.name == name), None)
        res = self._ctrl_result_str(result)
        round_no = getattr(self, "_current_round_no", 1)
        self._current_ctrl = None
        if item is not None:
            self._record_step(round_no, item, res, elapsed)
            self._append_log(
                f"<<< [{self._running_index + 1}/{len(self._queued_tests)}] "
                f"完成: {name} -> {res} ({elapsed:.1f}s)"
            )
        self.progress_bar.setValue(self._running_index + 1)
        self._update_progress_ui()
        if name in _PAUSE_STATUS_POLL_ITEMS and self._suite_active:
            self._start_poll()
        # 用户主动跳过不触发失败即停
        skipped_by_user = self._skip_requested
        self._skip_requested = False
        if self._fail_fast and not skipped_by_user and not _suite_result_is_pass(res):
            self._append_log(f"!!! 失败即停：中止后续项（{name} -> {res}）")
            self._halt_all_controllers()
            self._queued_tests = []
            self._finish_all()
            return
        self._schedule_next(200)

    def _make_suite_item_widget(self, parent, item: _TestItem):
        """构建单项行：勾选框 + 状态徽标 + 注册表声明的参数 SpinBox。"""
        cb = QCheckBox(parent, text=item.name, command=lambda i=item: self._on_check_toggle(i))
        cb.setChecked(False)
        spec = SUITE_BY_NAME.get(item.name)
        est = item_est_sec(item.name)
        tip_parts = []
        if spec is not None and spec.tooltip:
            tip_parts.append(spec.tooltip)
        tip_parts.append(
            f"预估 {format_duration_cn(est)}，超时上限 {item_timeout_sec(item.name):.0f}s"
        )
        cb.setToolTip("\n".join(tip_parts))
        item.enabled = False
        item.checkbox = cb

        wrap = QWidget(parent)
        h = QHBoxLayout(wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        h.addWidget(cb, 0)

        badge = QLabel(wrap, text="")
        badge.setMinimumWidth(34)
        badge.setToolTip("运行状态：待测 / 运行中 / 通过 / 失败 / 跳过")
        item.badge = badge
        h.addWidget(badge, 0)

        for cs in item_choice_specs(item.name):
            h.addWidget(QLabel(wrap, text=cs.label), 0)
            combo = QComboBox(wrap)
            for value, title in cs.options:
                combo.addItem(title, value)
            cur = str(item.start_kw.get(cs.key, cs.default))
            idx = combo.findData(cur)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            if cs.tooltip:
                combo.setToolTip(cs.tooltip)
            combo.currentIndexChanged.connect(
                lambda _i, it=item, key=cs.key, cb=combo: self._on_item_choice_changed(
                    it, key, cb.currentData()
                )
            )
            item.param_choices[cs.key] = combo
            h.addWidget(combo, 0)

        for ps in item_param_specs(item.name):
            h.addWidget(QLabel(wrap, text=ps.label), 0)
            edit = QLineEdit(wrap)
            cur = int(item.start_kw.get(ps.key, ps.default))
            edit.setText(str(cur))
            edit.setValidator(QIntValidator(ps.minimum, ps.maximum, edit))
            edit.setFixedWidth(max(48, 12 + 10 * max(3, len(str(ps.maximum)))))
            edit.setFixedHeight(22)
            edit.setAlignment(Qt.AlignmentFlag.AlignRight)
            tip = ps.tooltip or f"参数 {ps.key}"
            edit.setToolTip(
                f"{tip}（范围 {ps.minimum}–{ps.maximum}，默认 {ps.default}；可直接键盘输入）"
            )
            edit.editingFinished.connect(
                lambda it=item, key=ps.key, ed=edit, spec=ps: self._on_item_param_edited(
                    it, key, ed, spec
                )
            )
            item.param_spins[ps.key] = edit
            h.addWidget(edit, 0)
        h.addStretch(1)
        return wrap

    def _on_item_param_edited(
        self, item: _TestItem, key: str, edit: QLineEdit, spec
    ) -> None:
        """参数输入框失焦后校验并写回 start_kw。"""
        raw = (edit.text() or "").strip()
        try:
            num = int(raw)
        except ValueError:
            num = int(item.start_kw.get(key, spec.default))
        num = max(spec.minimum, min(spec.maximum, num))
        edit.setText(str(num))
        item.start_kw[key] = num
        self._persist_settings()

    def _sync_item_params_from_edits(self) -> None:
        """开始前从输入框同步参数（避免未失焦时仍用旧值）。"""
        for item in self._test_items:
            for ps in item_param_specs(item.name):
                edit = (getattr(item, "param_spins", {}) or {}).get(ps.key)
                if edit is None:
                    continue
                raw = (edit.text() or "").strip()
                try:
                    num = int(raw)
                except ValueError:
                    num = int(item.start_kw.get(ps.key, ps.default))
                num = max(ps.minimum, min(ps.maximum, num))
                edit.setText(str(num))
                item.start_kw[ps.key] = num

    def _on_item_param_changed(self, item: _TestItem, key: str, value) -> None:
        """兼容旧调用：参数改动写回 start_kw 并持久化。"""
        item.start_kw[key] = int(value)
        self._persist_settings()

    def _on_item_choice_changed(self, item: _TestItem, key: str, value) -> None:
        """场景下拉改动写回 start_kw 并持久化。"""
        if value is None:
            return
        item.start_kw[key] = str(value)
        self._persist_settings()

    def _set_item_badge(self, item: _TestItem, state: str | None) -> None:
        """更新逐项状态徽标（PENDING/RUNNING 或结果串）。"""
        badge = getattr(item, "badge", None)
        if badge is None:
            return
        if state is None:
            badge.setText("")
            badge.setStyleSheet("")
            return
        if state == "PENDING":
            badge.setText("待测")
            badge.setStyleSheet("color:#888;")
            return
        if state == "RUNNING":
            badge.setText("运行中")
            badge.setStyleSheet("color:#0b6ebd; font-weight:bold;")
            return
        text = str(state)
        if _suite_result_is_pass(text):
            badge.setText("通过")
            badge.setStyleSheet("color:#1a7f37; font-weight:bold;")
        elif text.upper().startswith("SKIP"):
            badge.setText("跳过")
            badge.setStyleSheet("color:#9a6700;")
        else:
            badge.setText("失败")
            badge.setStyleSheet("color:#c0392b; font-weight:bold;")
        badge.setToolTip(text)

    def _add_items_grid(self, host_layout, parent, items: list[_TestItem], *, cols: int = 2) -> None:
        """统一双列网格：列宽均分、顶对齐，避免附属输入把列撑乱。"""
        gl = QGridLayout()
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setHorizontalSpacing(16)
        gl.setVerticalSpacing(4)
        for c in range(cols):
            gl.setColumnStretch(c, 1)
        for i, item in enumerate(items):
            cell = self._make_suite_item_widget(parent, item)
            item.row_widget = cell
            gl.addWidget(
                cell,
                i // cols,
                i % cols,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            )
        host_layout.addLayout(gl)

    def _ordered_magazine_items(self, items: list[_TestItem]) -> list[_TestItem]:
        """刀库项按 RFID → 门控 → 坐标顺序排列。"""
        by_name = {it.name: it for it in items}
        ordered: list[_TestItem] = []
        seen: set[str] = set()
        for _title, names in MAGAZINE_SUBGROUPS:
            for name in names:
                it = by_name.get(name)
                if it is not None:
                    ordered.append(it)
                    seen.add(name)
        ordered.extend(it for it in items if it.name not in seen)
        return ordered

    def _ordered_regression_items(self, items: list[_TestItem]) -> list[_TestItem]:
        """回归项按 REGRESSION_ORDER 排列。"""
        by_name = {it.name: it for it in items}
        ordered: list[_TestItem] = []
        seen: set[str] = set()
        for name in REGRESSION_ORDER:
            it = by_name.get(name)
            if it is not None:
                ordered.append(it)
                seen.add(name)
        ordered.extend(it for it in items if it.name not in seen)
        return ordered

    def _set_category_checks(self, category: str, checked: bool) -> None:
        """分组全选 / 清空；筛选生效时只作用于可见项。"""
        if self.is_suite_running():
            return
        for item in self._test_items:
            if item.category != category or self._item_filtered_out(item):
                continue
            item.enabled = checked
            if item.checkbox is not None:
                item.checkbox.setChecked(checked)
        self._update_count()
        self._persist_settings()

    def _item_filtered_out(self, item: _TestItem) -> bool:
        """该项是否已被筛选隐藏（未建行控件时视为可见）。"""
        row = getattr(item, "row_widget", None)
        return bool(row is not None and row.isHidden())

    def _build_test_list(self, parent):
        categories: dict[str, list[_TestItem]] = {}
        for item in self._test_items:
            categories.setdefault(item.category, []).append(item)

        self._category_groups = {}
        cat_names = [c for c in CATEGORY_ORDER if c in categories]
        cat_names.extend(c for c in categories if c not in cat_names)
        for cat in cat_names:
            items = categories[cat]
            expanded = CATEGORY_EXPAND_DEFAULT.get(cat, True)
            gb = _CollapsibleGroupBox(
                cat,
                expanded=expanded,
                parent=parent,
                on_select_all=lambda c=cat: self._set_category_checks(c, True),
                on_clear=lambda c=cat: self._set_category_checks(c, False),
            )
            if cat == "刀库":
                items = self._ordered_magazine_items(items)
            elif cat == "回归":
                items = self._ordered_regression_items(items)
            gb.set_title(f"{cat}（0/{len(items)}）")
            self._add_items_grid(gb.content_layout(), gb, items, cols=2)
            self._check_layout.addWidget(gb)
            self._category_groups[cat] = gb
        self._update_count()

    def _clear_result_log(self) -> None:
        """清空右侧运行日志（不影响已缓存的末次汇总，便于再导出）。"""
        if self.result_text is not None:
            self.result_text.clear()
        self._append_log("（日志已清空）")

    def _set_suite_selection_enabled(self, enabled: bool) -> None:
        """运行中锁定勾选/预设，避免误改队列。"""
        for item in self._test_items:
            if item.checkbox is not None:
                item.checkbox.setEnabled(enabled)
        for w in (
            getattr(self, "select_all_btn", None),
            getattr(self, "deselect_all_btn", None),
            getattr(self, "_preset_combo", None),
            getattr(self, "_apply_preset_btn", None),
            getattr(self, "_fail_fast_cb", None),
            getattr(self, "_rounds_spin", None),
            getattr(self, "rerun_failed_btn", None),
        ):
            if w is not None:
                w.setEnabled(enabled)
        for item in self._test_items:
            for sp in (getattr(item, "param_spins", {}) or {}).values():
                sp.setEnabled(enabled)
            for cb in (getattr(item, "param_choices", {}) or {}).values():
                cb.setEnabled(enabled)
        if enabled:
            self._refresh_rerun_button()

    def _update_progress_ui(self, *, finished: bool = False) -> None:
        """同步进度条文案与运行状态。"""
        queued = getattr(self, "_queued_tests", []) or []
        n = len(queued)
        idx = getattr(self, "_running_index", -1) + 1
        cur = getattr(self, "_current_test_name", "") or ""
        if finished:
            self.progress_bar.setFormat(f"完成 {n}/{n}" if n else "完成")
            return
        if n <= 0:
            self.progress_bar.setFormat("待命")
            return
        self.progress_bar.setMaximum(n)
        self.progress_bar.setValue(max(0, min(idx, n)))
        label = f"{idx}/{n}"
        if cur:
            label = f"{label} {cur}"
        self.progress_bar.setFormat(label)
        if getattr(self, "_run_status_label", None) is not None and self.is_suite_running():
            self._run_status_label.setText(f"运行中 {label}")

    def _on_check_toggle(self, item: _TestItem):
        item.enabled = item.checkbox is not None and item.checkbox.isChecked()
        self._update_count()
        self._persist_settings()

    def _on_fail_fast_toggle(self):
        self._fail_fast = bool(self._fail_fast_cb.isChecked())
        self._persist_settings()

    def _on_rounds_changed(self) -> None:
        self._refresh_estimate_label()
        self._persist_settings()

    def _update_count(self):
        if self._count_label is not None:
            n = sum(1 for i in self._test_items if i.enabled)
            total = len(self._test_items)
            self._count_label.setText(f"已选 {n}/{total} 项")
        self._update_category_headers()
        self._refresh_estimate_label()

    def _select_all(self):
        """顶部全选；筛选生效时只勾选可见项。"""
        if self.is_suite_running():
            return
        for item in self._test_items:
            if self._item_filtered_out(item):
                continue
            item.enabled = True
            if item.checkbox:
                item.checkbox.setChecked(True)
        self._update_count()
        self._persist_settings()

    def _deselect_all(self):
        """顶部全不选；筛选生效时只清除可见项。"""
        if self.is_suite_running():
            return
        for item in self._test_items:
            if self._item_filtered_out(item):
                continue
            item.enabled = False
            if item.checkbox:
                item.checkbox.setChecked(False)
        self._update_count()
        self._persist_settings()

    def _on_preset_combo_changed(self, _index: int) -> None:
        """选中预设即应用，省去二次点击（占位项不动作）。"""
        if self.is_suite_running():
            return
        key = self._preset_combo.currentData()
        if key and key in PRESETS:
            self._apply_selected_preset()

    def _apply_selected_preset(self) -> None:
        key = self._preset_combo.currentData()
        if not key or key not in PRESETS:
            QMessageBox.information(self.parent, "提示", "请先选择场景预设")
            return
        wanted = set(PRESETS[key])
        self._set_selection(wanted)
        self._append_log(
            f"已应用预设「{key}」：勾选 {len(wanted)} 项，"
            f"预估 {format_duration_cn(estimate_total_sec(sorted(wanted)))}"
        )

    def _set_selection(self, wanted: set[str]) -> None:
        """按名称集合设置勾选，并展开含勾选项的分类。"""
        for item in self._test_items:
            on = item.name in wanted
            item.enabled = on
            if item.checkbox is not None:
                item.checkbox.setChecked(on)
        self._expand_categories_with_selection()
        self._update_count()
        self._persist_settings()

    def _expand_categories_with_selection(self) -> None:
        """避免「勾了但看不见」：有勾选项的分类自动展开。"""
        groups = getattr(self, "_category_groups", {}) or {}
        for cat, gb in groups.items():
            has_on = any(i.enabled for i in self._test_items if i.category == cat)
            if has_on and hasattr(gb, "set_expanded"):
                try:
                    gb.set_expanded(True)
                except Exception:
                    pass

    def _select_failed_only(self) -> None:
        """仅勾选上次未通过项，便于复测。"""
        names = self._failed_item_names()
        if not names:
            QMessageBox.information(self.parent, "提示", "上次运行没有未通过项")
            return
        self._set_selection(set(names))
        self._append_log(f"已勾选上次未通过的 {len(names)} 项: {', '.join(names)}")

    def _refresh_rerun_button(self) -> None:
        btn = getattr(self, "rerun_failed_btn", None)
        if btn is None:
            return
        btn.setEnabled(bool(self._failed_item_names()) and not self.is_suite_running())

    def _apply_item_filter(self, text: str) -> None:
        """按名称/分类/标签过滤显示，空串还原全部。"""
        key = str(text or "").strip().lower()
        groups = getattr(self, "_category_groups", {}) or {}
        visible_by_cat: dict[str, int] = {}
        for item in self._test_items:
            spec = SUITE_BY_NAME.get(item.name)
            hay = f"{item.name} {item.category} {' '.join(spec.tags) if spec else ''}".lower()
            show = (not key) or (key in hay)
            row = getattr(item, "row_widget", None)
            if row is not None:
                row.setVisible(show)
            if show:
                visible_by_cat[item.category] = visible_by_cat.get(item.category, 0) + 1
        for cat, gb in groups.items():
            n = visible_by_cat.get(cat, 0)
            gb.setVisible(bool(n) or not key)
            if key and n and hasattr(gb, "set_expanded"):
                try:
                    gb.set_expanded(True)
                except Exception:
                    pass
        self._update_category_headers()

    def _update_category_headers(self) -> None:
        """分类标题显示 已选/总数。"""
        groups = getattr(self, "_category_groups", {}) or {}
        for cat, gb in groups.items():
            items = [i for i in self._test_items if i.category == cat]
            on = sum(1 for i in items if i.enabled)
            btn = getattr(gb, "_btn", None)
            if btn is not None:
                btn.setText(f"{cat}（{on}/{len(items)}）")

    def _refresh_estimate_label(self) -> None:
        """刷新预估耗时提示（随勾选与次数变化）。"""
        lab = getattr(self, "_est_label", None)
        if lab is None:
            return
        names = [i.name for i in self._test_items if i.enabled]
        if not names:
            lab.setText("预估耗时: —")
            return
        try:
            rounds = int(self._rounds_spin.value())
        except Exception:
            rounds = 1
        est = estimate_total_sec(names, rounds=rounds)
        suffix = f" × {rounds} 次" if rounds > 1 else ""
        lab.setText(f"预估耗时: 约 {format_duration_cn(est)}{suffix}")

    def _persist_settings(self) -> None:
        try:
            selected = [i.name for i in self._test_items if i.enabled]
            self._settings.setValue("selected_items", selected)
            self._settings.setValue("rounds", int(self._rounds_spin.value()))
            self._settings.setValue("fail_fast", bool(self._fail_fast_cb.isChecked()))
            # 逐项参数：仅存注册表声明过的键，形如 "项名/键=值"
            flat: list[str] = []
            for item in self._test_items:
                for ps in item_param_specs(item.name):
                    val = item.start_kw.get(ps.key, ps.default)
                    flat.append(f"{item.name}/{ps.key}={int(val)}")
                for cs in item_choice_specs(item.name):
                    val = item.start_kw.get(cs.key, cs.default)
                    flat.append(f"{item.name}/{cs.key}={val}")
            self._settings.setValue("item_params", flat)
        except Exception:
            pass

    def _restore_settings(self) -> None:
        try:
            fail_fast = self._settings.value("fail_fast", True)
            if isinstance(fail_fast, str):
                fail_fast = fail_fast.lower() in ("1", "true", "yes")
            self._fail_fast = bool(fail_fast)
            self._fail_fast_cb.setChecked(self._fail_fast)
            rounds = self._settings.value("rounds", 1)
            try:
                self._rounds_spin.setValue(max(1, min(9999, int(rounds))))
            except (TypeError, ValueError):
                pass
            selected = self._settings.value("selected_items", [])
            if isinstance(selected, str):
                selected = [selected] if selected else []
            if not isinstance(selected, (list, tuple)):
                selected = []
            wanted = set(str(x) for x in selected)
            if wanted & set(_SUITE_ITEM_ALIASES):
                wanted = {_SUITE_ITEM_ALIASES.get(n, n) for n in wanted}
            if wanted:
                for item in self._test_items:
                    on = item.name in wanted
                    item.enabled = on
                    if item.checkbox is not None:
                        item.checkbox.setChecked(on)
            self._restore_item_params()
            self._update_count()
        except Exception:
            pass

    def _restore_item_params(self) -> None:
        """恢复逐项参数（越界或未注册的键忽略）。"""
        raw = self._settings.value("item_params", [])
        if isinstance(raw, str):
            raw = [raw] if raw else []
        if not isinstance(raw, (list, tuple)):
            return
        by_name = {i.name: i for i in self._test_items}
        for entry in raw:
            text = str(entry)
            if "/" not in text or "=" not in text:
                continue
            name, rest = text.split("/", 1)
            key, _, val = rest.partition("=")
            name = _SUITE_ITEM_ALIASES.get(name, name)
            if name == "RFID读写测试" and key == "rounds":
                key = "round_count"
            item = by_name.get(name)
            if item is None:
                continue
            choice = next((c for c in item_choice_specs(name) if c.key == key), None)
            if choice is not None:
                if val not in [v for v, _t in choice.options]:
                    continue
                item.start_kw[key] = val
                combo = (getattr(item, "param_choices", {}) or {}).get(key)
                if combo is not None:
                    idx = combo.findData(val)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
                continue
            spec = next((p for p in item_param_specs(name) if p.key == key), None)
            if spec is None:
                continue
            try:
                num = int(val)
            except ValueError:
                continue
            if not (spec.minimum <= num <= spec.maximum):
                continue
            item.start_kw[key] = num
            sp = (getattr(item, "param_spins", {}) or {}).get(key)
            if sp is not None:
                sp.setText(str(num))

    def _reset_stats_ui(self) -> None:
        """开始测试前清空统计显示。"""
        if getattr(self, "_run_status_label", None) is not None:
            self._run_status_label.setText("运行中…")
        for lab, text in (
            (getattr(self, "_stat_total_label", None), "0"),
            (getattr(self, "_stat_pass_label", None), "0"),
            (getattr(self, "_stat_fail_label", None), "0"),
            (getattr(self, "_stat_rate_label", None), "0%"),
            (getattr(self, "_stat_avg_label", None), "0.00s"),
            (getattr(self, "_stat_max_name_label", None), "无"),
            (getattr(self, "_stat_max_time_label", None), "0.00s"),
            (getattr(self, "_stat_elapsed_label", None), "0.0s"),
        ):
            if lab is not None:
                lab.setText(text)

    def _refresh_stats_ui(self, *, finished: bool = False) -> None:
        """按 ``_round_history`` 刷新统计区。"""
        history = list(getattr(self, "_round_history", []) or [])
        total = len(history)
        passed = sum(1 for h in history if _suite_result_is_pass(h.get("result")))
        failed = total - passed
        rate = f"{100.0 * passed / total:.1f}%" if total else "0%"
        avg = (
            sum(float(h.get("elapsed") or 0) for h in history) / total if total else 0.0
        )
        max_h = max(history, key=lambda h: float(h.get("elapsed") or 0), default=None)
        started = getattr(self, "_suite_started_at", None)
        if self._suite_active and started is not None:
            elapsed = time.monotonic() - started
        else:
            elapsed = float(getattr(self, "_suite_elapsed_sec", 0.0) or 0.0)
        if getattr(self, "_stat_total_label", None) is not None:
            self._stat_total_label.setText(str(total))
            self._stat_pass_label.setText(str(passed))
            self._stat_fail_label.setText(str(failed))
            self._stat_rate_label.setText(rate)
            self._stat_avg_label.setText(f"{avg:.2f}s")
            if max_h:
                self._stat_max_name_label.setText(str(max_h.get("name") or "无")[:18])
                self._stat_max_time_label.setText(f"{float(max_h.get('elapsed') or 0):.2f}s")
            else:
                self._stat_max_name_label.setText("无")
                self._stat_max_time_label.setText("0.00s")
            self._stat_elapsed_label.setText(f"{elapsed:.1f}s")
        if getattr(self, "_run_status_label", None) is not None:
            if finished:
                self._run_status_label.setText(
                    f"已结束：通过 {passed}/{total}，成功率 {rate}，总耗时 {elapsed:.1f}s"
                )
            elif self.is_suite_running():
                cur = getattr(self, "_current_test_name", "") or ""
                idx = getattr(self, "_running_index", -1) + 1
                n = len(getattr(self, "_queued_tests", []) or [])
                self._run_status_label.setText(
                    f"运行中 {idx}/{n}" + (f" — {cur}" if cur else "")
                )

    def _export_results(self) -> None:
        lines = list(self._last_summary_lines)
        if not lines and self.result_text is not None:
            lines = [self.result_text.toPlainText()]
        if not lines or not any(str(x).strip() for x in lines):
            QMessageBox.information(self.parent, "提示", "暂无结果可导出，请先运行测试")
            return
        default_dir = Path(__file__).resolve().parents[2] / "output"
        try:
            default_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            default_dir = Path.home()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_path = str(default_dir / f"auto_test_suite_{stamp}.txt")
        path, _ = QFileDialog.getSaveFileName(
            self.parent, "导出场景套件结果", default_path, "Text (*.txt)"
        )
        if not path:
            return
        try:
            Path(path).write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
            self._append_log(f"结果已导出: {path}")
        except Exception as e:
            QMessageBox.warning(self.parent, "导出失败", str(e))

    def _export_csv(self) -> None:
        """导出步骤明细 CSV。"""
        history = list(getattr(self, "_round_history", []) or [])
        if not history:
            QMessageBox.information(self.parent, "提示", "没有测试结果可以导出")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_dir = Path(__file__).resolve().parents[2] / "output"
        try:
            default_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            default_dir = Path.home()
        path, _ = QFileDialog.getSaveFileName(
            self.parent,
            "导出 CSV",
            str(default_dir / f"auto_test_suite_{stamp}.csv"),
            "CSV文件 (*.csv);;所有文件 (*.*)",
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(
                    [
                        f"# 导出时间 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                        f"轮数={getattr(self, '_suite_rounds', 1)}",
                        f"失败即停={'开' if getattr(self, '_fail_fast', True) else '关'}",
                        f"总耗时={float(getattr(self, '_suite_elapsed_sec', 0.0)):.1f}s",
                    ]
                )
                writer.writerow(
                    ["轮次", "分类", "项目", "结果", "是否通过", "耗时(s)", "预估(s)"]
                )
                for h in history:
                    name = str(h.get("name", ""))
                    spec = SUITE_BY_NAME.get(name)
                    writer.writerow(
                        [
                            h.get("round", ""),
                            spec.category if spec else "",
                            name,
                            h.get("result", ""),
                            "是" if _suite_result_is_pass(h.get("result")) else "否",
                            f"{float(h.get('elapsed') or 0):.2f}",
                            f"{item_est_sec(name):.0f}" if spec else "",
                        ]
                    )
            QMessageBox.information(self.parent, "成功", f"CSV 已导出:\n{path}")
            self._append_log(f"CSV 已导出: {path}")
        except Exception as e:
            QMessageBox.critical(self.parent, "错误", f"导出失败: {e}")

    def _export_word(self) -> None:
        """导出场景套件 Word 报告。"""
        history = list(getattr(self, "_round_history", []) or [])
        if not history and not self._last_summary_lines:
            QMessageBox.information(self.parent, "提示", "没有测试结果可以导出")
            return
        from utils.suite_report_docx import write_suite_report_docx

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_dir = Path(__file__).resolve().parents[2]
        path, _ = QFileDialog.getSaveFileName(
            self.parent,
            "导出 Word 报告",
            str(default_dir / f"场景套件测试报告_{stamp}.docx"),
            "Word 文档 (*.docx);;所有文件 (*.*)",
        )
        if not path:
            return
        elapsed = float(getattr(self, "_suite_elapsed_sec", 0.0) or 0.0)
        steps = [
            {
                "round": h.get("round"),
                "name": h.get("name"),
                "result": h.get("result"),
                "elapsed": h.get("elapsed"),
                "pass": _suite_result_is_pass(h.get("result")),
            }
            for h in history
        ]
        config = {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "duration_text": f"{elapsed:.1f}s（{format_duration_cn(elapsed)}）",
            "rounds": getattr(self, "_suite_rounds", 1),
            "fail_fast": bool(getattr(self, "_fail_fast", True)),
            "selected_items": [i.name for i in self._test_items if i.enabled],
            "summary_text": "\n".join(self._last_summary_lines),
        }
        try:
            out = write_suite_report_docx(path, steps=steps, config=config)
            QMessageBox.information(self.parent, "成功", f"Word 报告已保存:\n{out}")
            self._append_log(f"Word 报告已导出: {out}")
        except ImportError as e:
            QMessageBox.critical(
                self.parent,
                "错误",
                f"缺少依赖 python-docx，请执行: pip install python-docx\n{e}",
            )
        except Exception as e:
            QMessageBox.critical(self.parent, "错误", f"导出 Word 报告失败: {e}")

    def _open_suite_log_file(self) -> None:
        """一键自动化开始时创建实时日志文件（逐行 flush，闪退可保留已写内容）。"""
        self._close_suite_log_file()
        try:
            log_dir = Path("log")
            log_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = log_dir / f"auto_test_suite_{stamp}.txt"
            f = open(path, "w", encoding="utf-8", buffering=1)
            f.write(
                f"# 一键自动化实时日志 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            )
            f.flush()
            self._suite_log_file = f
            self._suite_log_path = str(path)
        except OSError:
            self._suite_log_file = None
            self._suite_log_path = None

    def _write_suite_log_line(self, message: str) -> None:
        if self._suite_log_file is None:
            return
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}\n"
        with self._suite_log_lock:
            try:
                self._suite_log_file.write(line)
                self._suite_log_file.flush()
            except OSError:
                self._close_suite_log_file()

    def _close_suite_log_file(self) -> str | None:
        path = self._suite_log_path
        with self._suite_log_lock:
            f = self._suite_log_file
            self._suite_log_file = None
            self._suite_log_path = None
            if f is not None:
                try:
                    f.flush()
                    f.close()
                except OSError:
                    pass
        return path

    def _append_log_ui(self, message: str) -> None:
        """仅主线程：追加右侧结果区文本。"""
        if self._shutdown or self.result_text is None:
            return
        self.result_text.appendPlainText(message)
        cursor = self.result_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.result_text.setTextCursor(cursor)

    def _flush_pending_log_ui(self) -> None:
        """主线程：批量刷新后台线程累积的日志行。"""
        with self._suite_log_lock:
            lines = self._pending_log_lines
            self._pending_log_lines = []
            self._pending_log_flush_armed = False
        if self._shutdown or self.result_text is None:
            return
        if not lines:
            return
        self.result_text.appendPlainText("\n".join(lines))
        cursor = self.result_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.result_text.setTextCursor(cursor)
        with self._suite_log_lock:
            if self._pending_log_lines and not self._pending_log_flush_armed:
                self._pending_log_flush_armed = True
                self._request_log_flush.emit()

    def _append_log(self, message: str):
        if self._shutdown:
            return
        self._write_suite_log_line(message)
        parent = self.parent
        run_on_ui = getattr(parent, "run_on_ui", None)
        if self.result_text is None:
            if callable(run_on_ui):
                run_on_ui(self.log, message)
            else:
                self.log(message)
            return
        if threading.current_thread() is threading.main_thread():
            self._append_log_ui(message)
            return
        schedule = False
        with self._suite_log_lock:
            self._pending_log_lines.append(message)
            if not self._pending_log_flush_armed:
                self._pending_log_flush_armed = True
                schedule = True
        if schedule:
            self._request_log_flush.emit()

    def _connect_finished(self, ctrl, slot) -> None:
        """后台 runner 的 finished 一律 QueuedConnection，避免跨线程直接调 UI。"""
        ctrl.finished.connect(slot, Qt.ConnectionType.QueuedConnection)

    def _start_poll(self):
        if self._shutdown:
            return
        parent = self._root_tab or self.parent
        if self._poll_timer is None:
            timer = QTimer(parent)
            timer.setInterval(self._POLL_MS)
            timer.timeout.connect(self._poll_status)
            self._poll_timer = timer
        if self._client is not None:
            self._client.ui_context = None
        self._poll_timer.start()

    def _stop_poll(self):
        if self._poll_timer is not None:
            self._poll_timer.stop()
        if self._client is not None:
            self._client.ui_context = None

    def _poll_status(self):
        if self._shutdown:
            self._stop_poll()
            return
        self.send_command_async("?", log_level="INFO", quick_debug_ui=False, clear_result=False)

    def _start_all(self):
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        self._sync_item_params_from_edits()
        selected = [item for item in self._test_items if item.enabled]
        if not selected:
            QMessageBox.warning(self.parent, "提示", "请至少勾选一个测试项")
            return
        try:
            rounds = int(self._rounds_spin.value())
        except Exception:
            rounds = 1
        rounds = max(1, min(rounds, 9999))
        self._fail_fast = bool(self._fail_fast_cb.isChecked())
        self._persist_settings()
        order_names = default_run_order([i.name for i in selected])
        by_name = {i.name: i for i in selected}
        ordered = [by_name[n] for n in order_names if n in by_name]
        for item in self._test_items:
            item.result = None
            item.results = []
        self._suite_rounds = rounds
        self._round_history = []
        self._last_summary_lines = []
        self._queued_tests = []
        for r in range(rounds):
            for item in ordered:
                self._queued_tests.append((r + 1, item))
        for item in self._test_items:
            self._set_item_badge(item, "PENDING" if item.enabled else None)
        self._running_index = -1
        self._run_gen += 1
        self._suite_active = True
        self._skip_requested = False
        self._suite_started_at = time.monotonic()
        self._suite_elapsed_sec = 0.0
        self._reset_stats_ui()
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        if getattr(self, "skip_btn", None) is not None:
            self.skip_btn.setEnabled(True)
        self._set_suite_selection_enabled(False)
        self._open_suite_log_file()
        if self._suite_log_path:
            self._append_log(f"实时日志: {self._suite_log_path}")
        self._append_log("=" * 60)
        if rounds > 1:
            self._append_log(
                f"开始一键自动化测试，共 {len(ordered)} 项 × {rounds} 次"
                f"（合计 {len(self._queued_tests)} 步；失败即停={'开' if self._fail_fast else '关'}）"
            )
        else:
            self._append_log(
                f"开始一键自动化测试，共 {len(ordered)} 项"
                f"（失败即停={'开' if self._fail_fast else '关'}）"
            )
        if ordered and ordered[0].name == HOME_ITEM_NAME:
            self._append_log("执行顺序：回零回归优先")
        order_preview = " → ".join(i.name for i in ordered[:8])
        if len(ordered) > 8:
            order_preview += f" → …（共 {len(ordered)} 项）"
        self._append_log(f"队列: {order_preview}")
        est = estimate_total_sec([i.name for i in ordered], rounds=rounds)
        self._append_log(f"预估总耗时: 约 {format_duration_cn(est)}（按经验值估算，实机可能不同）")
        self._append_log("=" * 60)
        self.progress_bar.setValue(0)
        self.progress_bar.setMaximum(len(self._queued_tests))
        self.progress_bar.setFormat("启动中…")
        self._start_poll()
        self._run_next_test()

    def _record_step(
        self, round_no: int, item: _TestItem, result: str, elapsed: float
    ) -> None:
        """统一登记单步结果：项状态 + 历史 + 统计 + 逐项徽标。"""
        item.result = result
        item.results.append(result)
        self._round_history.append(
            {
                "round": round_no,
                "name": item.name,
                "result": result,
                "elapsed": float(elapsed),
            }
        )
        self._refresh_stats_ui()
        self._set_item_badge(item, result)

    def _run_next_test(self, gen: int | None = None):
        if self._shutdown:
            return
        if gen is not None and gen != self._run_gen:
            return
        self._running_index += 1
        if self._running_index >= len(self._queued_tests):
            self._finish_all()
            return
        round_no, item = self._queued_tests[self._running_index]
        self._current_round_no = round_no
        rounds = getattr(self, "_suite_rounds", 1) or 1
        if rounds > 1:
            self._append_log(
                f"\n>>> [{self._running_index + 1}/{len(self._queued_tests)}] "
                f"第 {round_no}/{rounds} 次 — 正在执行: {item.name}"
            )
        else:
            self._append_log(
                f"\n>>> [{self._running_index + 1}/{len(self._queued_tests)}] 正在执行: {item.name}"
            )
        ctrl = self._controllers.get(item.name)
        if ctrl is None:
            self._append_log(f"   跳过: 未找到控制器 {item.name}")
            self._record_step(round_no, item, "SKIP:无控制器", 0.0)
            self._schedule_next(100)
            return
        self._current_ctrl = ctrl
        self._current_test_name = item.name
        self._test_start_time = time.monotonic()
        self._skip_requested = False
        self._set_item_badge(item, "RUNNING")
        self._arm_timeout(item.name)
        self._update_progress_ui()
        if item.name in _PAUSE_STATUS_POLL_ITEMS:
            self._stop_poll()
            self._append_log("   （已暂停状态轮询，避免与 $PL/$T 抢应答）")
        if item.name in (
            "RFID读写测试",
            "RFID擦除测试",
            "装取刀RFID测试",
        ):
            self._dispatch.clear_tool_data_buffer()

        try:
            if item.category == "精度":
                import auto_test.controllers as _ac

                if getattr(_ac, "_grating_scale_reader", None) is None:
                    self._cancel_timeout()
                    self._append_log("   跳过: 请先在生产测试「光栅尺」页打开光栅尺串口")
                    self._record_step(round_no, item, "SKIP:无光栅尺", 0.0)
                    self._schedule_next(100)
                    return
            kw = dict(item.start_kw)
            if hasattr(ctrl, "start_test"):
                ctrl.start_test(**kw)
            elif hasattr(ctrl, "start"):
                ctrl.start(**kw)
            else:
                self._append_log("   错误: 控制器无 start/start_test 方法")
                self._cancel_timeout()
                self._record_step(round_no, item, "FAIL: 控制器无 start", 0.0)
                self._schedule_next(100)
                return
            if not hasattr(ctrl, "finished"):
                self._poll_ctrl_running(ctrl, item.name, self._run_gen)
            else:
                # 控制器可能因前置条件不满足直接 return（不置 running 也不发 finished），
                # 宽限期后仍未启动则判为 SKIP，避免整队卡到超时。
                self._arm_start_grace(self._run_gen, self._running_index)
        except Exception as e:
            self._cancel_timeout()
            self._append_log(f"   启动失败: {e}")
            self._append_log(f"   参数: {item.start_kw}")
            self._record_step(round_no, item, f"FAIL: {e}", 0.0)
            self._schedule_next(100)

    def _arm_start_grace(self, gen: int, index: int) -> None:
        """启动宽限：到点若控制器仍未 running 且未回报，则判 SKIP 并继续。"""
        QTimer.singleShot(
            self._START_GRACE_MS,
            self._root_tab or self.parent,
            lambda: self._check_start_grace(gen, index),
        )

    def _check_start_grace(self, gen: int, index: int) -> None:
        if self._shutdown or gen != self._run_gen:
            return
        if self._running_index != index or not self._suite_active:
            return
        ctrl = self._current_ctrl
        if ctrl is None or getattr(ctrl, "running", False):
            return
        name = self._current_test_name or ""
        self._append_log(
            f"   跳过: {name} 未进入运行态（前置条件不满足，如未选轴/未连接/无该外设）"
        )
        self._cancel_timeout()
        self._on_ctrl_finished({"result": "SKIP:未启动"})

    def _arm_timeout(self, item_name: str | None = None):
        """按项设定卡死超时（注册表 item_timeout_sec，缺省走类常量）。"""
        self._cancel_timeout()
        if item_name:
            ms = int(item_timeout_sec(item_name) * 1000)
        else:
            ms = self._TEST_TIMEOUT_MS
        self._current_timeout_ms = ms
        gen = self._run_gen
        t = QTimer(self._root_tab or self.parent)
        t.setSingleShot(True)
        t.timeout.connect(lambda g=gen: self._on_test_timeout(g))
        t.start(ms)
        self._timeout_timer = t

    def _cancel_timeout(self):
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
            self._timeout_timer.deleteLater()
            self._timeout_timer = None

    def _on_test_timeout(self, gen: int | None = None):
        if self._shutdown:
            return
        if gen is not None and gen != self._run_gen:
            return
        name = self._current_test_name
        limit = getattr(self, "_current_timeout_ms", self._TEST_TIMEOUT_MS)
        self._append_log(f"!!! 超时: {name}（上限 {limit / 1000:.0f}s）")
        if self._current_ctrl is not None and getattr(self._current_ctrl, "running", False):
            if hasattr(self._current_ctrl, "stop"):
                try:
                    self._current_ctrl.stop()
                except Exception:
                    pass
        self._on_ctrl_finished({"result": "TIMEOUT"})

    def _skip_current_test(self):
        """跳过当前项，继续后续队列（不影响其余项）。"""
        if not self._suite_active or self._current_ctrl is None:
            return
        name = self._current_test_name or ""
        self._skip_requested = True
        self._append_log(f"\n>> 用户跳过当前项: {name}")
        if getattr(self._current_ctrl, "running", False) and hasattr(
            self._current_ctrl, "stop"
        ):
            try:
                self._current_ctrl.stop()
            except Exception:
                pass
        self._cancel_timeout()
        self._on_ctrl_finished({"result": "SKIP:用户跳过"})

    def _poll_ctrl_running(self, ctrl, name: str, gen: int):
        """无 finished 信号的控制器：轮询 running，结束后按其自报结果登记。"""
        if self._shutdown or gen != self._run_gen:
            return
        if not getattr(ctrl, "running", False):
            self._cancel_timeout()
            # 无信号控制器不返回结果字典，尽力从常见属性取；取不到则记 DONE（人工确认）
            res = getattr(ctrl, "last_result", None)
            if not res:
                res = "DONE:无结果回报"
            self._on_ctrl_finished({"result": str(res)})
            return
        QTimer.singleShot(
            200,
            self._root_tab or self.parent,
            lambda: self._poll_ctrl_running(ctrl, name, gen),
        )

    def _schedule_next(self, ms: int):
        gen = self._run_gen
        t = QTimer(self._root_tab or self.parent)
        t.setSingleShot(True)
        t.timeout.connect(lambda g=gen: self._run_next_test(g))
        t.start(ms)

    def _finish_all(self):
        self._stop_poll()
        self._cancel_timeout()
        # 冻结总耗时，之后刷新统计/导出都用这个值，避免结束后继续增长
        started = getattr(self, "_suite_started_at", None)
        if started is not None:
            self._suite_elapsed_sec = time.monotonic() - started
        self._suite_active = False
        self._current_ctrl = None
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        if getattr(self, "skip_btn", None) is not None:
            self.skip_btn.setEnabled(False)
        self._set_suite_selection_enabled(True)
        self.progress_bar.setValue(self.progress_bar.maximum())
        self._update_progress_ui(finished=True)
        summary: list[str] = []

        def _out(msg: str) -> None:
            summary.append(msg)
            self._append_log(msg)

        _out("=" * 60)
        rounds = getattr(self, "_suite_rounds", 1) or 1
        history = getattr(self, "_round_history", []) or []
        total_elapsed = float(getattr(self, "_suite_elapsed_sec", 0.0) or 0.0)

        if rounds > 1 and history:
            for r in range(1, rounds + 1):
                steps = [h for h in history if h.get("round") == r]
                if not steps:
                    continue
                ok_n = sum(1 for h in steps if _suite_result_is_pass(h.get("result")))
                fail_n = len(steps) - ok_n
                _out(f"—— 第 {r}/{rounds} 轮汇总：通过 {ok_n}，失败 {fail_n} ——")
                for h in steps:
                    st = "PASS" if _suite_result_is_pass(h.get("result")) else "FAIL"
                    _out(
                        f"  [{st}] {h.get('name')}: {h.get('result')} ({h.get('elapsed', 0):.1f}s)"
                    )

        enabled_items = [i for i in self._test_items if i.enabled]
        total = len(enabled_items)
        passed = sum(1 for i in enabled_items if _suite_result_is_pass(i.result))
        skipped = sum(1 for i in enabled_items if not i.result)
        failed = sum(
            1
            for i in enabled_items
            if i.result and not _suite_result_is_pass(i.result)
        )
        if rounds > 1:
            step_ok = sum(1 for h in history if _suite_result_is_pass(h.get("result")))
            step_fail = len(history) - step_ok
            _out(
                f"一键自动化测试完成: {total} 项 × {rounds} 次，"
                f"步骤通过 {step_ok}，步骤失败 {step_fail}；"
                f"末轮项通过 {passed}/{total}；总耗时 {total_elapsed:.1f}s"
            )
        else:
            _out(
                f"一键自动化测试完成: 共 {total} 项, 通过 {passed}, "
                f"失败 {failed}, 跳过 {skipped}；总耗时 {total_elapsed:.1f}s"
            )
            for item in enabled_items:
                if item.result:
                    status = "PASS" if _suite_result_is_pass(item.result) else "FAIL"
                    _out(f"  [{status}] {item.name}: {item.result}")
                else:
                    _out(f"  [SKIP] {item.name}: 未执行")
        if rounds > 1:
            for item in enabled_items:
                if item.results:
                    joined = " | ".join(item.results)
                    _out(f"  [历次] {item.name}: {joined}")
                else:
                    _out(f"  [SKIP] {item.name}: 未执行")
        failed_names = self._failed_item_names()
        if failed_names:
            _out(f"失败/未通过项（可用「重跑失败项」重选）: {', '.join(failed_names)}")
        _out("=" * 60)
        self._last_summary_lines = summary
        self._refresh_stats_ui(finished=True)
        self._refresh_rerun_button()
        self._persist_settings()
        self._autosave_summary()
        saved_log = self._suite_log_path
        if saved_log:
            _out(f"实时日志已保存: {saved_log}")
        self._close_suite_log_file()

    def _failed_item_names(self) -> list[str]:
        """本次运行中未通过（含 FAIL/NG/TIMEOUT/SKIP）的项名，按队列顺序去重。"""
        names: list[str] = []
        for h in getattr(self, "_round_history", []) or []:
            if _suite_result_is_pass(h.get("result")):
                continue
            name = str(h.get("name") or "")
            if name and name not in names:
                names.append(name)
        return names

    def _autosave_summary(self) -> None:
        """结束时自动落盘一份汇总，避免误清日志后无从追溯。"""
        lines = list(getattr(self, "_last_summary_lines", []) or [])
        if not lines:
            return
        try:
            out_dir = Path("output")
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = out_dir / f"auto_test_suite_autosave_{stamp}.txt"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self._append_log(f"已自动保存汇总: {path}")
        except Exception as e:
            self._append_log(f"自动保存汇总失败: {e}")

    def _any_dispatch_test_running(self) -> bool:
        names = (
            "RFID读写测试",
            "RFID擦除测试",
            "装取刀RFID测试",
            "分中测试-50x50",
        )
        for name in names:
            ctrl = self._controllers.get(name)
            if ctrl is not None and getattr(ctrl, "running", False):
                return True
        return False

    def needs_serial_rx(self, rx: bytes) -> bool:
        if not rx or self._shutdown:
            return False
        soft = self._controllers.get("XY软限位撞击")
        if soft is not None and getattr(soft, "running", False) and b"$" in rx:
            return True
        if self._any_dispatch_test_running():
            return True
        return False

    def handle_serial_rx(self, rx: bytes) -> None:
        if not rx or self._shutdown:
            return
        if self._any_dispatch_test_running():
            self._dispatch.handle_rx(rx)
        soft = self._controllers.get("XY软限位撞击")
        if soft is not None and getattr(soft, "running", False):
            self._inject_machine_params_from_rx(rx, soft)

    def _inject_machine_params_from_rx(self, rx: bytes, soft) -> None:
        text = rx.decode("utf-8", errors="ignore")
        matches = re.findall(r"\$(\d+)=([^\s\r\n'$]+)", text)
        if not matches:
            return
        values = {int(param): value.strip() for param, value in matches}
        soft.on_machine_params(values)

    def _stop_all(self):
        if not self._suite_active:
            return
        self._append_log("\n!!! 用户停止测试 !!!")
        if self._current_ctrl is not None and getattr(self._current_ctrl, "running", False):
            if hasattr(self._current_ctrl, "stop"):
                try:
                    self._current_ctrl.stop()
                except Exception:
                    pass
        # 记下当前项为「已停止」，否则该项在汇总里会显示为未执行
        idx = self._running_index
        if 0 <= idx < len(self._queued_tests):
            round_no, item = self._queued_tests[idx]
            if item.result is None or len(item.results) < round_no:
                elapsed = time.monotonic() - (self._test_start_time or time.monotonic())
                self._record_step(round_no, item, "STOPPED", max(0.0, elapsed))
        self._halt_all_controllers()
        self._queued_tests = []
        self._finish_all()

    def _halt_all_controllers(self):
        self._stop_poll()
        self._cancel_timeout()
        for name, ctrl in self._controllers.items():
            if getattr(ctrl, "running", False) and hasattr(ctrl, "stop"):
                try:
                    ctrl.stop()
                except Exception:
                    pass
            elif getattr(ctrl, "running", False):
                ctrl.running = False
        if self._executor is not None:
            self._executor.clear()

    def halt_for_serial_disconnect(self):
        # 未在跑套件时不要输出汇总，否则每次断开都刷一段假的「完成 0 项」
        if not self._suite_active:
            self._halt_all_controllers()
            return
        self._append_log("\n!!! 连接断开，停止一键自动化 !!!")
        idx = self._running_index
        if 0 <= idx < len(self._queued_tests):
            round_no, item = self._queued_tests[idx]
            if item.result is None or len(item.results) < round_no:
                elapsed = time.monotonic() - (self._test_start_time or time.monotonic())
                self._record_step(round_no, item, "FAIL: 连接断开", max(0.0, elapsed))
        self._halt_all_controllers()
        self._queued_tests = []
        try:
            self._finish_all()
        except Exception:
            # 断连时 UI 可能已半销毁，至少恢复按钮与运行标志
            self._suite_active = False
            try:
                self.start_btn.setEnabled(True)
                self.stop_btn.setEnabled(False)
            except Exception:
                pass

    def _join_worker_threads(self, timeout: float = 5.0) -> None:
        """停止后等待后台 runner 线程退出，避免关闭窗口时仍在写 UI。"""
        seen: set[int] = set()
        threads: list[threading.Thread] = []
        for ctrl in self._controllers.values():
            cid = id(ctrl)
            if cid in seen:
                continue
            seen.add(cid)
            th = getattr(ctrl, "_thread", None)
            if isinstance(th, threading.Thread) and th.is_alive():
                threads.append(th)
        deadline = time.monotonic() + timeout
        for th in threads:
            remain = max(0.0, deadline - time.monotonic())
            if remain <= 0:
                break
            th.join(timeout=remain)

    def shutdown(self):
        if self._shutdown:
            return
        self._shutdown = True
        self._suite_active = False
        self._halt_all_controllers()
        self._join_worker_threads()
        if threading.current_thread() is threading.main_thread():
            self._flush_pending_log_ui()
        with self._suite_log_lock:
            self._pending_log_lines.clear()
            self._pending_log_flush_armed = False
        self._close_suite_log_file()
        self._dispatch.clear()
