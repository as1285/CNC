from __future__ import annotations

import re
import threading
import time

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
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
    RFIDReadTestController,
    RFIDWriteReadTestController,
    ToolChangeRFIDTestController,
    ToolDoorCycleController,
    ToolProbeTestController,
    TravelSurveyController,
    XAbsG53RepeatController,
    ZProbeStressTestController,
)
from auto_test.dispatch import ProductionTestDispatch
from auto_test.limit_trigger_repeat import LimitTriggerRepeatController
from auto_test.soft_limit_xy import SoftLimitXYHitController
from ui.qt_style import PAD_PAGE, apply_compact_layout, make_scroll_text, tune_push_button, tune_spin_box
from ui.qt_widget_shims import QCheckBox, QLabel, QPushButton, QProgressBar


class _TestItem:
    def __init__(self, name: str, category: str, controller_cls: type, start_kw: dict | None = None):
        self.name = name
        self.category = category
        self.controller_cls = controller_cls
        self.start_kw = start_kw or {}
        self.enabled = True
        self.checkbox: QCheckBox | None = None
        self.result: str | None = None
        self.results: list[str] = []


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

    def _rx_text(self, response) -> str:
        if response is None:
            return ""
        if isinstance(response, (bytes, bytearray)):
            return bytes(response).decode("utf-8", errors="replace")
        return str(response)

    def _query_ms_bit(self) -> int | None:
        try:
            resp = self._send_sync("?")
        except Exception:
            return None
        text = self._rx_text(resp)
        m = re.search(r"<[^>]*MS:([0-9]+)", text)
        if not m:
            m = re.search(r"MS:([0-9]+)", text)
        if m and len(m.group(1)) > self._bit_index:
            return int(m.group(1)[self._bit_index])
        return None

    def _wait_bit_in(self, targets: tuple[int, ...], timeout_sec: float | None = None) -> float:
        want = set(targets)
        limit = self._timeout_sec if timeout_sec is None else timeout_sec
        t0 = time.time()
        fail = 0
        while time.time() - t0 < limit:
            if self._stop.is_set():
                return -1.0
            val = self._query_ms_bit()
            if val is not None and val in want:
                return time.time() - t0
            fail = fail + 1 if val is None else 0
            time.sleep(min(0.2 + fail * 0.1, 0.5))
        return -1.0

    def _wait_bit(self, target: int) -> float:
        return self._wait_bit_in((target,))

    def _worker(self) -> None:
        ok_rounds = 0
        try:
            for i in range(self._cycles):
                if self._stop.is_set():
                    break
                if self._settle_values is not None:
                    if self._wait_bit_in(self._settle_values, timeout_sec=15.0) < 0:
                        self._log(f"第 {i + 1} 轮: 等待位稳定超时/停止")
                        if self._stop.is_set():
                            break
                        continue
                cur = self._query_ms_bit()
                if cur is None:
                    cur = 0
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
                    self._log(f"第 {i + 1} 轮: {lbl1}超时/停止")
                    if self._stop.is_set():
                        break
                    continue
                if self._interval_sec > 0 and self._stop.wait(self._interval_sec):
                    break
                self._send_sync(cmd2)
                t2 = self._wait_bit(tgt2)
                if t2 < 0:
                    self._log(f"第 {i + 1} 轮: {lbl1} {t1:.2f}s, {lbl2}超时/停止")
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
    ):
        super().__init__(parent)
        self._send_async = send_async
        self._steps = list(steps)
        self._cycles = max(1, int(cycles))
        self._interval = max(50, int(interval_ms))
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

    def start(self, **_kw):
        if self.running:
            return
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
                "full_suite",
                base_rpm=self._base_rpm,
                speed_steps=DEFAULT_SPEED_STEPS,
                send=lambda cmd: self._send_sync(cmd),
                log=self._log,
                stop_wait=lambda sec: self._stop.wait(sec),
                query_status=query_status,
                rounds=1,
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


class _HomeAllRunner(QObject):
    """一键自动化内嵌全轴回零：$H 后轮询直至 Idle/Ready。"""

    finished = Signal(dict)

    def __init__(self, send_sync, *, timeout_sec: float = 180.0, parent=None, on_log=None):
        super().__init__(parent)
        self._send_sync = send_sync
        self._timeout_sec = timeout_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self._on_log = on_log

    def start(self):
        if self.running:
            return
        self.running = True
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True, name="HomeAll")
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

    def _worker(self) -> None:
        t0 = time.time()
        try:
            self._log("发送回零: $H")
            self._send_sync("$H")
            while time.time() - t0 < self._timeout_sec:
                if self._stop.is_set():
                    self.finished.emit({"result": "STOPPED"})
                    return
                try:
                    resp = self._send_sync("?")
                except Exception as e:
                    self.finished.emit({"result": f"FAIL: {e}"})
                    return
                text = self._rx_text(resp).lower()
                if "<alarm" in text:
                    self.finished.emit({"result": "NG:Alarm"})
                    return
                if "<ready" in text or "<idle" in text:
                    # 简单校验 MPos 接近 0
                    m = re.search(r"mpos:([^|>\r\n]+)", text, re.IGNORECASE)
                    if m:
                        try:
                            coords = [float(p) for p in m.group(1).split(",") if p.strip()]
                            if coords and all(abs(c) <= 0.5 for c in coords[:3]):
                                sec = time.time() - t0
                                self.finished.emit({"result": "OK", "elapsed": sec})
                                return
                        except ValueError:
                            pass
                    elif time.time() - t0 > 2.0:
                        self.finished.emit({"result": "OK", "elapsed": time.time() - t0})
                        return
                time.sleep(0.4)
            self.finished.emit({"result": "TIMEOUT"})
        except Exception as e:
            self.finished.emit({"result": f"FAIL: {e}"})
        finally:
            self.running = False
            self._stop.set()


class _CollapsibleGroupBox(QWidget):
    def __init__(self, title: str, expanded: bool = True, parent=None):
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        self._btn = QPushButton(self, text=title)
        self._btn.setCheckable(True)
        self._btn.setChecked(expanded)
        self._btn.clicked.connect(self._toggle)
        self._apply_button_style(expanded)
        self._layout.addWidget(self._btn)

        self._content = QWidget(self)
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(6, 6, 6, 6)
        self._content.setVisible(expanded)
        self._layout.addWidget(self._content)

    def content_layout(self) -> QVBoxLayout:
        return self._content_layout

    def _apply_button_style(self, checked: bool) -> None:
        radius = "3px 3px 0 0" if checked else "3px"
        bottom = "border-bottom: none; " if checked else ""
        self._btn.setStyleSheet(
            f"QPushButton {{ text-align: left; padding: 4px 8px; "
            f"border: 1px solid #ccc; border-radius: {radius}; "
            f"background: #f0f0f0; font-weight: bold; }}"
            f"QPushButton:checked {{ {bottom}border-radius: 3px 3px 0 0; }}"
        )

    def _toggle(self, checked: bool):
        self._content.setVisible(checked)
        self._apply_button_style(checked)


class AutoTestRunner(QObject):
    _POLL_MS = 200
    _TEST_TIMEOUT_MS = 600000

    def __init__(self, parent, notebook, send_command_async, is_connected, log, serial_comm=None):
        super().__init__()
        self.parent = parent
        self.notebook = notebook
        self.send_command_async = send_command_async
        self.is_connected = is_connected
        self.log = log
        self.serial_comm = serial_comm
        self.result_text: QPlainTextEdit | None = None
        self._client: SerialCommandClient | None = None
        self._executor: CommandExecutor | None = None
        self._poll_timer: QTimer | None = None
        self._controllers: dict = {}
        self._centering_controller: CenteringController | None = None
        self._dispatch = ProductionTestDispatch()
        self._shutdown = False
        self._running_index = -1
        self._test_items: list[_TestItem] = []
        self._root_tab: QWidget | None = None
        self._count_label: QLabel | None = None
        self._timeout_timer: QTimer | None = None
        self._round_history: list[dict] = []
        self._limit_repeat_spin: QSpinBox | None = None

    def _send_sync(self, cmd: str | bytes):
        """同步发令（外设 MS 位轮询 / 回零 / 排渣步骤用）。"""
        send = getattr(self.parent, "send_command", None)
        if callable(send):
            return send(cmd, quick_debug_ui=False, log_level="DEBUG")
        self.send_command_async(cmd, log_level="INFO", quick_debug_ui=False, clear_result=False)
        time.sleep(0.15)
        return None

    def create_tab(self, notebook=None):
        """创建一键自动化页；notebook 可挂到「专项测试」子页。"""
        target = notebook if notebook is not None else self.notebook
        tab = QWidget(target)
        self._root_tab = tab
        target.addTab(tab, "一键自动化")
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
        self._rounds_label = QLabel(tab, text="次数:")
        self._rounds_spin = QSpinBox(tab)
        self._rounds_spin.setRange(1, 9999)
        self._rounds_spin.setValue(1)
        self._rounds_spin.setToolTip("整轮勾选项目重复执行次数")
        tune_spin_box(self._rounds_spin, chars=4)
        self.start_btn = QPushButton(tab, text="开始测试", command=self._start_all, primary=True)
        self.stop_btn = QPushButton(tab, text="停止", command=self._stop_all, compact=True)
        self.stop_btn.setEnabled(False)
        top_row.addWidget(self.select_all_btn)
        top_row.addWidget(self.deselect_all_btn)
        top_row.addWidget(self._count_label)
        top_row.addWidget(self._rounds_label)
        top_row.addWidget(self._rounds_spin)
        top_row.addStretch(1)
        top_row.addWidget(self.start_btn)
        top_row.addWidget(self.stop_btn)
        root.addLayout(top_row)

        self.progress_bar = QProgressBar(tab)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        root.addWidget(self.progress_bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        scroll = QScrollArea(tab)
        scroll.setWidgetResizable(True)
        self._scroll_content = QWidget()
        self._check_layout = QVBoxLayout(self._scroll_content)
        self._check_layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(self._scroll_content)
        split.addWidget(scroll)

        log_wrap, self.result_text = make_scroll_text(tab, height_lines=18, read_only=True)
        self.result_text.setMaximumBlockCount(500)
        split.addWidget(log_wrap)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([520, 520])
        root.addWidget(split, 1)

        self.parent.schedule_ui(0, self._finish_init)

    def _finish_init(self):
        if self._shutdown or self._executor is not None:
            return
        self._setup_executor()
        self._build_test_list(self._scroll_content)

    def _setup_executor(self):
        self._client = SerialCommandClient(
            self.send_command_async,
            on_exchange=lambda cmd: self._append_log(f"发送: {cmd}"),
        )
        self._executor = CommandExecutor(self._client)
        self._executor.auto_unlock_enabled = True
        self._init_controllers()

    def _init_controllers(self):
        self._controllers = {}
        self._test_items = []

        self._test_items.append(_TestItem("行程摸底-X", "行程摸底", None, {"axes": ["X"]}))
        self._test_items.append(_TestItem("行程摸底-Y", "行程摸底", None, {"axes": ["Y"]}))
        self._test_items.append(_TestItem("行程摸底-Z", "行程摸底", None, {"axes": ["Z"]}))
        self._test_items.append(
            _TestItem("限位触发-XYZ", "限位触发", None, {"repeat_count": 10})
        )
        self._test_items.append(_TestItem("G53重复精度-X", "精度测试", None))
        self._test_items.append(_TestItem("回程间隙-X", "精度测试", None))
        self._test_items.append(_TestItem("对刀重复测试", "刀库", None, {"times": 5}))
        self._test_items.append(_TestItem("RFID读取测试", "刀库", None, {"tool_numbers": [1, 2, 3, 4, 5]}))
        self._test_items.append(_TestItem("RFID读写测试", "刀库", None, {}))
        self._test_items.append(_TestItem("RFID擦除测试", "刀库", None, {"tool_numbers": [1, 2]}))
        self._test_items.append(_TestItem("刀库门循环", "刀库", None, {"pair_count": 3}))
        self._test_items.append(_TestItem("装取刀RFID测试", "刀库", None, {"tool_no": 1, "total_count": 5}))
        self._test_items.append(_TestItem("Z轴探针往复", "探针", None, {"times": 10}))
        self._test_items.append(_TestItem("分中测试-50x50", "分中", None, {"width": 50, "height": 50, "repeat_count": 3}))
        self._test_items.append(_TestItem("XY软限位撞击", "软限位", None, {"max_cycles": 3}))
        self._test_items.append(_TestItem("全轴回零($H)", "回零", None, {}))

        self._test_items.append(_TestItem("主轴刀柄自动测试", "外设测试", None, {"cycles": 3}))
        self._test_items.append(_TestItem("主轴转速自动测试", "外设测试", None, {}))
        self._test_items.append(_TestItem("探针自动测试", "外设测试", None, {"cycles": 3}))
        self._test_items.append(_TestItem("刀库门自动测试", "外设测试", None, {"cycles": 3}))
        self._test_items.append(_TestItem("虎钳自动测试", "外设测试", None, {"cycles": 3}))
        self._test_items.append(_TestItem("辅助设备自动测试", "外设测试", None, {"cycles": 2}))
        self._test_items.append(_TestItem("排渣螺杆自动测试", "外设测试", None, {"cycles": 1}))
        self._test_items.append(_TestItem("排渣螺杆堵转保护", "外设测试", None, {}))

        self._init_default_controllers()

    def _init_default_controllers(self):
        ctrl = TravelSurveyController(self._executor)
        ctrl.setParent(self._root_tab or self.parent)
        ctrl.finished.connect(self._on_ctrl_finished)
        for k in ("行程摸底-X", "行程摸底-Y", "行程摸底-Z"):
            self._controllers[k] = ctrl

        ctrl2 = LimitTriggerRepeatController(self._executor)
        ctrl2.setParent(self._root_tab or self.parent)
        ctrl2.finished.connect(self._on_limit_trigger_finished)
        self._controllers["限位触发-XYZ"] = ctrl2

        ctrl3 = XAbsG53RepeatController(self._executor)
        ctrl3.setParent(self._root_tab or self.parent)
        ctrl3.finished.connect(self._on_xabs_finished)
        self._controllers["G53重复精度-X"] = ctrl3

        ctrl4 = BacklashGapController(self._executor)
        ctrl4.setParent(self._root_tab or self.parent)
        ctrl4.finished.connect(self._on_backlash_finished)
        self._controllers["回程间隙-X"] = ctrl4

        ctrl5 = ToolProbeTestController(self._executor)
        ctrl5.setParent(self._root_tab or self.parent)
        ctrl5.progress.connect(lambda msg: self._append_log(f"[对刀重复测试] {msg}"))
        ctrl5.finished.connect(self._on_ctrl_finished)
        self._controllers["对刀重复测试"] = ctrl5

        for name, cls in [
            ("RFID读取测试", RFIDReadTestController),
            ("RFID读写测试", RFIDWriteReadTestController),
            ("RFID擦除测试", RFIDEraseController),
            ("刀库门循环", ToolDoorCycleController),
            ("装取刀RFID测试", ToolChangeRFIDTestController),
            ("Z轴探针往复", ZProbeStressTestController),
            ("分中测试-50x50", CenteringController),
            ("XY软限位撞击", SoftLimitXYHitController),
        ]:
            c = cls(self._executor)
            c.setParent(self._root_tab or self.parent)
            if hasattr(c, "progress"):
                c.progress.connect(lambda msg, n=name: self._append_log(f"[{n}] {msg}"))
            if hasattr(c, "finished"):
                if name == "XY软限位撞击":
                    c.finished.connect(self._on_soft_limit_finished)
                else:
                    c.finished.connect(self._on_ctrl_finished)
            self._controllers[name] = c
            if isinstance(c, CenteringController):
                self._centering_controller = c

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
            parent=parent_w,
            on_log=lambda m: log_fn(m, "主轴刀柄"),
        )
        spindle.finished.connect(self._on_ctrl_finished)
        self._controllers["主轴刀柄自动测试"] = spindle

        spindle_spd = _SpindleSpeedRunner(
            self._send_sync,
            parent=parent_w,
            on_log=lambda m: log_fn(m, "主轴转速"),
            base_rpm=3000,
        )
        spindle_spd.finished.connect(self._on_ctrl_finished)
        self._controllers["主轴转速自动测试"] = spindle_spd

        probe = _MsBitCycleRunner(
            self._send_sync,
            bit_index=29,
            cmd_set_1="M122",
            cmd_set_0="M121",
            label_1="下移",
            label_0="上移",
            cycles=3,
            parent=parent_w,
            on_log=lambda m: log_fn(m, "探针"),
        )
        probe.finished.connect(self._on_ctrl_finished)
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
        door.finished.connect(self._on_ctrl_finished)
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
            parent=parent_w,
            on_log=lambda m: log_fn(m, "虎钳"),
        )
        vise.finished.connect(self._on_ctrl_finished)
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
        ]
        aux = _StepListRunner(
            lambda cmd: self._send_sync(cmd),
            aux_steps,
            cycles=2,
            interval_ms=1200,
            parent=parent_w,
            on_log=lambda m: log_fn(m, "辅助"),
        )
        aux.finished.connect(self._on_ctrl_finished)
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
        )
        chip.finished.connect(self._on_ctrl_finished)
        self._controllers["排渣螺杆自动测试"] = chip

        stall = _ChipStallRunner(
            self._send_sync,
            parent=parent_w,
            on_log=lambda m: log_fn(m, "堵转"),
        )
        stall.finished.connect(self._on_ctrl_finished)
        self._controllers["排渣螺杆堵转保护"] = stall

        home = _HomeAllRunner(
            self._send_sync,
            parent=parent_w,
            on_log=lambda m: self._append_log(f"[回零] {m}"),
        )
        home.finished.connect(self._on_ctrl_finished)
        self._controllers["全轴回零($H)"] = home

    def _wire_dispatch_handlers(self) -> None:
        """注册本页控制器的 PROBE / RFID 回调（独立于生产测试全局 dispatch）。"""
        self._dispatch.clear()
        probe = self._controllers.get("对刀重复测试")
        if probe is not None and hasattr(probe, "on_probe_result"):
            self._dispatch.register_probe_z(probe.on_probe_result)
        centering = self._controllers.get("分中测试-50x50")
        if centering is not None and hasattr(centering, "on_probe"):
            self._dispatch.register_probe_xyz(centering.on_probe)
        for name in ("RFID读取测试", "RFID读写测试", "RFID擦除测试"):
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
            return result.get("result", str(result))
        if isinstance(result, tuple):
            return f"axis={result[0]}"
        return str(result)

    def _on_limit_trigger_finished(self, result: dict):
        self._on_ctrl_finished(result)

    def _on_xabs_finished(self, axis: str, full: list, stats: dict):
        self._on_ctrl_finished({"result": f"{axis} OK" if stats else f"{axis} NG", "axis": axis})

    def _on_backlash_finished(self, axis: str, full: list, stats: dict):
        self._on_ctrl_finished({"result": f"{axis} OK" if full else f"{axis} NG", "axis": axis})

    def _on_ctrl_finished(self, result):
        if self._shutdown:
            return
        self._cancel_timeout()
        elapsed = time.monotonic() - self._test_start_time
        name = self._current_test_name
        item = next((i for i in self._test_items if i.name == name), None)
        res = self._ctrl_result_str(result)
        round_no = getattr(self, "_current_round_no", 1)
        if item:
            item.result = res
            item.results.append(res)
            self._append_log(
                f"<<< [{self._running_index + 1}/{len(self._queued_tests)}] "
                f"完成: {name} -> {res} ({elapsed:.1f}s)"
            )
        self._round_history.append(
            {
                "round": round_no,
                "name": name,
                "result": res,
                "elapsed": elapsed,
            }
        )
        self.progress_bar.setValue(self._running_index + 1)
        QTimer.singleShot(200, self._root_tab or self.parent, self._run_next_test)

    def _build_test_list(self, parent):
        categories = {}
        for item in self._test_items:
            categories.setdefault(item.category, []).append(item)

        for cat, items in categories.items():
            gb = _CollapsibleGroupBox(cat, expanded=True, parent=parent)
            gl = QGridLayout()
            gl.setContentsMargins(0, 4, 0, 4)
            gl.setHorizontalSpacing(12)
            gl.setVerticalSpacing(4)
            for i, item in enumerate(items):
                cb = QCheckBox(gb, text=item.name, command=lambda i=item: self._on_check_toggle(i))
                cb.setChecked(False)
                item.enabled = False
                item.checkbox = cb
                if item.name == "装取刀RFID测试":
                    h = QHBoxLayout()
                    h.setContentsMargins(0, 0, 0, 0)
                    h.addWidget(cb)
                    h.addWidget(QLabel(gb, text="T"))
                    sp = QSpinBox(gb)
                    sp.setRange(1, 5)
                    sp.setValue(item.start_kw.get("tool_no", 1))
                    sp.valueChanged.connect(lambda v, kw=item: kw.start_kw.update({"tool_no": v}))
                    h.addWidget(sp)
                    h.addStretch(1)
                    gl.addLayout(h, i // 3, i % 3)
                elif item.name == "限位触发-XYZ":
                    h = QHBoxLayout()
                    h.setContentsMargins(0, 0, 0, 0)
                    h.addWidget(cb)
                    h.addWidget(QLabel(gb, text="次/侧"))
                    sp = QSpinBox(gb)
                    sp.setRange(1, 500)
                    sp.setValue(int(item.start_kw.get("repeat_count", 10)))
                    sp.setToolTip("每侧限位触发重复次数（默认 10）")
                    sp.valueChanged.connect(
                        lambda v, kw=item: kw.start_kw.update({"repeat_count": int(v)})
                    )
                    self._limit_repeat_spin = sp
                    h.addWidget(sp)
                    h.addStretch(1)
                    gl.addLayout(h, i // 3, i % 3)
                else:
                    gl.addWidget(cb, i // 3, i % 3)
            gb.content_layout().addLayout(gl)
            self._check_layout.addWidget(gb)
        self._check_layout.addStretch(1)
        self._update_count()

    def _on_check_toggle(self, item: _TestItem):
        item.enabled = item.checkbox is not None and item.checkbox.isChecked()
        self._update_count()

    def _update_count(self):
        if self._count_label is None:
            return
        n = sum(1 for i in self._test_items if i.enabled)
        total = len(self._test_items)
        self._count_label.setText(f"已选 {n}/{total} 项")

    def _select_all(self):
        for item in self._test_items:
            if item.checkbox:
                item.checkbox.setChecked(True)
            item.enabled = True
        self._update_count()

    def _deselect_all(self):
        for item in self._test_items:
            if item.checkbox:
                item.checkbox.setChecked(False)
            item.enabled = False
        self._update_count()

    def _append_log(self, message: str):
        if self._shutdown:
            return
        if self.result_text is None:
            self.log(message)
            return
        self.result_text.appendPlainText(message)
        cursor = self.result_text.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.result_text.setTextCursor(cursor)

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
        selected = [item for item in self._test_items if item.enabled]
        if not selected:
            QMessageBox.warning(self.parent, "提示", "请至少勾选一个测试项")
            return
        try:
            rounds = int(self._rounds_spin.value())
        except Exception:
            rounds = 1
        rounds = max(1, min(rounds, 9999))
        for item in self._test_items:
            item.result = None
            item.results = []
        self._suite_rounds = rounds
        self._round_history = []
        self._queued_tests = []
        for r in range(rounds):
            for item in selected:
                self._queued_tests.append((r + 1, item))
        self._running_index = -1
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self._append_log("=" * 60)
        if rounds > 1:
            self._append_log(
                f"开始一键自动化测试，共 {len(selected)} 项 × {rounds} 次"
                f"（合计 {len(self._queued_tests)} 步）"
            )
        else:
            self._append_log(f"开始一键自动化测试，共 {len(selected)} 项")
        self._append_log("=" * 60)
        self.progress_bar.setValue(0)
        self.progress_bar.setMaximum(len(self._queued_tests))
        self._start_poll()
        self._run_next_test()

    def _run_next_test(self):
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
            self._schedule_next(100)
            return
        self._current_ctrl = ctrl
        self._current_test_name = item.name
        self._test_start_time = time.monotonic()
        self._arm_timeout()

        try:
            if item.name in ("G53重复精度-X", "回程间隙-X"):
                import auto_test.controllers as _ac

                if getattr(_ac, "_grating_scale_reader", None) is None:
                    self._cancel_timeout()
                    self._append_log("   跳过: 请先在生产测试「光栅尺」页打开光栅尺串口")
                    item.result = "SKIP:无光栅尺"
                    item.results.append(item.result)
                    self._round_history.append(
                        {
                            "round": round_no,
                            "name": item.name,
                            "result": item.result,
                            "elapsed": 0.0,
                        }
                    )
                    self._schedule_next(100)
                    return
            kw = dict(item.start_kw)
            if hasattr(ctrl, "start_test"):
                ctrl.start_test(**kw)
            elif hasattr(ctrl, "start"):
                ctrl.start(**kw)
            else:
                self._append_log(f"   错误: 控制器无 start/start_test 方法")
                self._cancel_timeout()
                self._schedule_next(100)
                return
            if not hasattr(ctrl, "finished"):
                self._poll_ctrl_running(ctrl, item.name)
        except Exception as e:
            self._cancel_timeout()
            self._append_log(f"   启动失败: {e}")
            self._append_log(f"   参数: {item.start_kw}")
            item.result = f"FAIL: {e}"
            item.results.append(item.result)
            self._round_history.append(
                {
                    "round": round_no,
                    "name": item.name,
                    "result": item.result,
                    "elapsed": 0.0,
                }
            )
            self._schedule_next(100)

    def _arm_timeout(self):
        self._cancel_timeout()
        t = QTimer(self._root_tab or self.parent)
        t.setSingleShot(True)
        t.timeout.connect(self._on_test_timeout)
        t.start(self._TEST_TIMEOUT_MS)
        self._timeout_timer = t

    def _cancel_timeout(self):
        if self._timeout_timer is not None:
            self._timeout_timer.stop()
            self._timeout_timer.deleteLater()
            self._timeout_timer = None

    def _on_test_timeout(self):
        if self._shutdown:
            return
        name = self._current_test_name
        self._append_log(f"!!! 超时: {name}（{self._TEST_TIMEOUT_MS//60000}min）")
        if self._current_ctrl is not None and getattr(self._current_ctrl, "running", False):
            if hasattr(self._current_ctrl, "stop"):
                try:
                    self._current_ctrl.stop()
                except Exception:
                    pass
        self._on_ctrl_finished({"result": "TIMEOUT"})

    def _poll_ctrl_running(self, ctrl, name: str):
        if self._shutdown:
            return
        if not getattr(ctrl, "running", False):
            elapsed = time.monotonic() - self._test_start_time
            self._cancel_timeout()
            self._append_log(f"<<< [{self._running_index + 1}/{len(self._queued_tests)}] 完成: {name} ({elapsed:.1f}s)")
            item = next((i for i in self._test_items if i.name == name), None)
            if item:
                item.result = "OK"
            self.progress_bar.setValue(self._running_index + 1)
            self._schedule_next(200)
            return
        QTimer.singleShot(200, self._root_tab or self.parent, lambda: self._poll_ctrl_running(ctrl, name))

    def _schedule_next(self, ms: int):
        t = QTimer(self._root_tab or self.parent)
        t.setSingleShot(True)
        t.timeout.connect(self._run_next_test)
        t.start(ms)

    def _finish_all(self):
        self._stop_poll()
        self._cancel_timeout()
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.progress_bar.setValue(self.progress_bar.maximum())
        self._append_log("=" * 60)

        def _is_pass(res: str | None) -> bool:
            if not res:
                return False
            u = str(res).upper()
            if u.startswith("SKIP") or u.startswith("FAIL") or "NG" in u or "TIMEOUT" in u or "STOPPED" in u:
                return False
            return "OK" in u or "DONE" in u or "PASS" in u

        rounds = getattr(self, "_suite_rounds", 1) or 1
        history = getattr(self, "_round_history", []) or []

        if rounds > 1 and history:
            for r in range(1, rounds + 1):
                steps = [h for h in history if h.get("round") == r]
                if not steps:
                    continue
                ok_n = sum(1 for h in steps if _is_pass(h.get("result")))
                fail_n = len(steps) - ok_n
                self._append_log(f"—— 第 {r}/{rounds} 轮汇总：通过 {ok_n}，失败 {fail_n} ——")
                for h in steps:
                    st = "PASS" if _is_pass(h.get("result")) else "FAIL"
                    self._append_log(
                        f"  [{st}] {h.get('name')}: {h.get('result')} ({h.get('elapsed', 0):.1f}s)"
                    )

        enabled_items = [i for i in self._test_items if i.enabled]
        total = len(enabled_items)
        # 末轮结果口径（兼容单项勾选摘要）
        passed = sum(1 for i in enabled_items if _is_pass(i.result))
        failed = total - passed
        if rounds > 1:
            step_ok = sum(1 for h in history if _is_pass(h.get("result")))
            step_fail = len(history) - step_ok
            self._append_log(
                f"一键自动化测试完成: {total} 项 × {rounds} 次，"
                f"步骤通过 {step_ok}，步骤失败 {step_fail}；"
                f"末轮项通过 {passed}/{total}"
            )
        else:
            self._append_log(f"一键自动化测试完成: 共 {total} 项, 通过 {passed}, 失败 {failed}")
            for item in enabled_items:
                if item.result:
                    status = "PASS" if _is_pass(item.result) else "FAIL"
                    self._append_log(f"  [{status}] {item.name}: {item.result}")
                else:
                    self._append_log(f"  [SKIP] {item.name}: 未执行")
        # 多轮时再输出各项目历次结果
        if rounds > 1:
            for item in enabled_items:
                if item.results:
                    joined = " | ".join(item.results)
                    self._append_log(f"  [历次] {item.name}: {joined}")
                else:
                    self._append_log(f"  [SKIP] {item.name}: 未执行")
        self._append_log("=" * 60)
        self._current_ctrl = None

    def _any_dispatch_test_running(self) -> bool:
        names = (
            "对刀重复测试",
            "RFID读取测试",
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
        if not self._any_dispatch_test_running():
            return False
        return b"[PROBE:" in rx or b"toolData" in rx

    def handle_serial_rx(self, rx: bytes) -> None:
        if not rx or self._shutdown:
            return
        if self._any_dispatch_test_running() and (b"[PROBE:" in rx or b"toolData" in rx):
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
        self._append_log("\n!!! 用户停止测试 !!!")
        if self._current_ctrl is not None and getattr(self._current_ctrl, "running", False):
            if hasattr(self._current_ctrl, "stop"):
                try:
                    self._current_ctrl.stop()
                except Exception:
                    pass
        self._halt_all_controllers()
        self._queued_tests = []
        self._running_index = 0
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
        self._append_log("\n!!! 连接断开，停止一键自动化 !!!")
        self._halt_all_controllers()
        self._queued_tests = []
        self._running_index = 0
        try:
            self._finish_all()
        except Exception:
            # 断连时 UI 可能已半销毁，至少恢复按钮
            try:
                self.start_btn.setEnabled(True)
                self.stop_btn.setEnabled(False)
            except Exception:
                pass

    def shutdown(self):
        if self._shutdown:
            return
        self._shutdown = True
        self._halt_all_controllers()
        self._dispatch.clear()
