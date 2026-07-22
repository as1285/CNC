"""回零测试独立页：单轴/全轴回零、反向预移、反复测试与报错检测。"""

from __future__ import annotations

import re
import threading
import time

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import (
    FONT_UI_SMALL,
    PAD_PAGE,
    apply_compact_layout,
    make_scroll_text,
    tune_form_control,
    tune_push_button,
)
from core.machine_status_parse import parse_machine_status_text
from core.wifi_wire import format_wifi_response_text
from utils.grbl_errors import get_grbl_error_explanation

_HOMING_CMDS = {
    "X": "$HX",
    "Y": "$HY",
    "Z": "$HZ",
    "A": "$HA",
    "ALL": "$H",
}
_XYZ = ("X", "Y", "Z")
_XYZA = ("X", "Y", "Z", "A")


class HomingTestModule:
    """回零专项测试：可先反向移动一小段再执行 $H / $HX…$HA。"""

    def __init__(self, parent, notebook, send_command, is_connected, log):
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.is_connected = is_connected
        self.log = log
        self.result_text = None
        self._stop = threading.Event()
        self._stop.set()
        self._thread: threading.Thread | None = None
        self._has_a_axis: bool | None = None

    def create_tab(self) -> None:
        tab = QWidget()
        self.notebook.addTab(tab, "回零测试")
        root = QVBoxLayout(tab)
        root.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])
        apply_compact_layout(root, spacing=6)

        hint = QLabel(
            "单轴：$HX/$HY/$HZ/$HA；全轴：$H。"
            "勾选「回零前反向移动」时，先按设定方向增量移动一小段（离开限位），再回零；"
            "开始测试前会探测主控是否接受 A 轴指令，无则预移与回零都不发 A/$HA。"
            "反复测试会等待结束并检测 error/Alarm。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        root.addWidget(hint)

        prep = QGroupBox("回零前反向移动")
        prep_l = QHBoxLayout(prep)
        apply_compact_layout(prep_l, margins=(8, 14, 8, 8), spacing=6)
        self._rev_enable = QCheckBox("启用（推荐）")
        self._rev_enable.setChecked(True)
        self._rev_enable.setToolTip("回零前先沿反向移动，避免限位上直接 $H 失败")
        prep_l.addWidget(self._rev_enable)
        prep_l.addWidget(QLabel("方向:"))
        self._rev_dir = QComboBox()
        self._rev_dir.addItems(["正向(+)", "负向(-)"])
        tune_form_control(self._rev_dir, chars=10, fixed=True)
        prep_l.addWidget(self._rev_dir)
        prep_l.addWidget(QLabel("距离mm:"))
        self._rev_dist = QLineEdit("5")
        tune_form_control(self._rev_dist, chars=5, fixed=True)
        prep_l.addWidget(self._rev_dist)
        prep_l.addWidget(QLabel("进给F:"))
        self._rev_feed = QLineEdit("1000")
        tune_form_control(self._rev_feed, chars=6, fixed=True)
        prep_l.addWidget(self._rev_feed)
        prep_l.addStretch(1)
        root.addWidget(prep)

        oneshot = QGroupBox("单次回零")
        oneshot_l = QHBoxLayout(oneshot)
        apply_compact_layout(oneshot_l, margins=(8, 14, 8, 8), spacing=6)
        for label, key in (
            ("X轴回零", "X"),
            ("Y轴回零", "Y"),
            ("Z轴回零", "Z"),
            ("A轴回零", "A"),
            ("全轴回零", "ALL"),
        ):
            btn = QPushButton(label)
            tune_push_button(btn, role="default")
            btn.clicked.connect(lambda _=False, k=key: self._start_oneshot(k))
            oneshot_l.addWidget(btn)
        oneshot_l.addStretch(1)
        root.addWidget(oneshot)

        auto = QGroupBox("反复测试")
        auto_l = QVBoxLayout(auto)
        apply_compact_layout(auto_l, margins=(8, 14, 8, 8), spacing=4)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("模式:"))
        self._mode_combo = QComboBox()
        self._mode_combo.addItems(["全轴反复($H)", "分轴轮流($HX…$HA)", "分轴+全轴"])
        tune_form_control(self._mode_combo, chars=16, max_chars=18)
        row.addWidget(self._mode_combo)
        row.addWidget(QLabel("间隔(ms):"))
        self._interval_ms = QLineEdit("2000")
        tune_form_control(self._interval_ms, chars=6, fixed=True)
        row.addWidget(self._interval_ms)
        row.addWidget(QLabel("次数:"))
        self._repeat_count = QLineEdit("10")
        tune_form_control(self._repeat_count, chars=5, fixed=True)
        row.addWidget(self._repeat_count)
        btn_start = QPushButton("开始反复")
        tune_push_button(btn_start, role="primary")
        btn_start.clicked.connect(self._start_auto)
        row.addWidget(btn_start)
        btn_stop = QPushButton("停止")
        tune_push_button(btn_stop, role="compact")
        btn_stop.clicked.connect(self._stop_auto)
        row.addWidget(btn_stop)
        row.addStretch(1)
        auto_l.addLayout(row)
        root.addWidget(auto)

        result = QGroupBox("测试结果")
        result_l = QVBoxLayout(result)
        apply_compact_layout(result_l, margins=(6, 12, 6, 6), spacing=2)
        _wrap, self.result_text = make_scroll_text(
            result, height_lines=18, mono_size=9, pin_scroll_top=True
        )
        result_l.addWidget(_wrap, 1)
        root.addWidget(result, 1)

    def get_ui_context(self):
        return (self.result_text, False)

    def _append(self, text: str) -> None:
        """线程安全追加结果。"""
        def apply() -> None:
            if self.result_text is not None:
                self.result_text.appendPlainText(text)

        try:
            self.parent.run_on_ui(apply)
        except Exception:
            self.log(text)

    def _clear(self) -> None:
        def apply() -> None:
            if self.result_text is not None:
                self.result_text.clear()

        try:
            self.parent.run_on_ui(apply)
        except Exception:
            pass

    def _rx_text(self, response) -> str:
        if response is None:
            return ""
        if isinstance(response, (bytes, bytearray)):
            text = format_wifi_response_text(bytes(response))
            if text:
                return text
            return bytes(response).decode("utf-8", errors="replace")
        return str(response)

    def _fault_from_text(self, text: str) -> str | None:
        if not text:
            return None
        m = re.search(r"(?i)error:\s*(\d+)", text)
        if m:
            code = m.group(1)
            return f"error:{code} — {get_grbl_error_explanation(code)}"
        m = re.search(r"(?i)alarm:\s*(\d+)", text)
        if m:
            return f"alarm:{m.group(1)}"
        low = text.lower()
        if "<alarm" in low:
            snippet = text.strip().replace("\n", " ")
            if len(snippet) > 160:
                snippet = snippet[:160] + "…"
            return f"状态 Alarm（{snippet}）"
        return None

    def _wait_idle(self, *, timeout_sec: float = 60.0, label: str = "运动") -> tuple[bool, str]:
        """轮询 ? 直至 Idle/Ready 或报错。"""
        t0 = time.time()
        saw_busy = False
        while time.time() - t0 < timeout_sec:
            if self._stop.is_set():
                return False, "已停止"
            try:
                st = self.send_command("?", quick_debug_ui=False, log_level="DEBUG")
            except Exception as e:
                return False, f"状态查询失败: {e}"
            st_text = self._rx_text(st)
            fault = self._fault_from_text(st_text)
            if fault:
                return False, fault
            low = st_text.lower()
            if "<homing" in low or "<home" in low or "<run" in low or "<jog" in low:
                saw_busy = True
                time.sleep(0.35)
                continue
            if "<ready" in low or "<idle" in low:
                if saw_busy or (time.time() - t0) > 0.8:
                    return True, f"{label}完成（Idle/Ready）"
            time.sleep(0.35)
        return False, f"{label}超时 {timeout_sec:.0f}s"

    def _rev_params(self) -> tuple[bool, str, float, float]:
        """返回 (启用, 符号+/- , 距离mm, 进给)。"""
        enabled = bool(self._rev_enable.isChecked())
        sign = "+"
        try:
            if "负" in (self._rev_dir.currentText() or ""):
                sign = "-"
        except Exception:
            pass
        try:
            dist = float((self._rev_dist.text() or "5").strip())
        except ValueError:
            dist = 5.0
        dist = max(0.1, min(dist, 50.0))
        try:
            feed = float((self._rev_feed.text() or "1000").strip())
        except ValueError:
            feed = 1000.0
        feed = max(1.0, min(feed, 10000.0))
        return enabled, sign, dist, feed

    def _status_fa_hint(self) -> bool | None:
        """从 ? 的 MS.FA 读第四轴有无；读不到返回 None。"""
        try:
            st = self.send_command("?", quick_debug_ui=False, log_level="DEBUG")
        except Exception:
            return None
        text = self._rx_text(st)
        m = re.search(r"<[^>]+>", text)
        data = parse_machine_status_text(m.group(0) if m else text)
        if "FA" not in data:
            return None
        try:
            return int(data["FA"]) == 1
        except (TypeError, ValueError):
            return bool(data["FA"])

    def _probe_has_a_axis(self) -> bool:
        """探测主控是否接受 A 轴 G 代码（以 G1 A0 实测为准，FA 仅作提示）。"""
        fa = self._status_fa_hint()
        # 零位移探测：不移动，只看是否 error:1（Letter expected）
        probe_cmd = "G21 G91 G1 A0 F1000"
        self._append(f"A轴检测: 发送 {probe_cmd}\n")
        try:
            resp = self.send_command(probe_cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            self._append(f"A轴检测失败（按无A处理）: {e}\n")
            self._has_a_axis = False
            return False
        text = self._rx_text(resp)
        fault = self._fault_from_text(text)
        try:
            self.send_command("G90", quick_debug_ui=False, log_level="DEBUG")
        except Exception:
            pass
        if fault:
            # error:1 / 不识别 A → 无 A 轴；清掉可能的报警再继续
            has_a = False
            self._append(f"A轴检测: 主控拒绝 A（{fault}）→ 跳过 A/$HA\n")
            try:
                self.send_command("$X", quick_debug_ui=False, log_level="INFO")
            except Exception:
                pass
        else:
            has_a = True
            fa_note = ""
            if fa is False:
                fa_note = "（注意：MS.FA=无，但 A0 已接受）"
            elif fa is True:
                fa_note = "（MS.FA=有）"
            self._append(f"A轴检测: 主控接受 A → 含 A{fa_note}\n")
        self._has_a_axis = has_a
        return has_a

    def _motion_axes(self, key: str) -> tuple[str, ...]:
        """反向预移/分轴用到的轴列表（无 A 时不含 A）。"""
        has_a = self._has_a_axis
        if has_a is None:
            has_a = self._probe_has_a_axis()
        if key == "ALL":
            return _XYZA if has_a else _XYZ
        if key == "A" and not has_a:
            return ()
        return (key,)

    def _reverse_move_before_home(self, key: str) -> tuple[bool, str]:
        """回零前反向小段移动；未启用则直接成功。"""
        enabled, sign, dist, feed = self._rev_params()
        if not enabled:
            return True, "未启用反向移动"
        axes = self._motion_axes(key)
        if not axes:
            return False, "无 A 轴，跳过 A 向预移"
        d = f"{dist:g}"
        f = f"{feed:g}"
        words = " ".join(f"{ax}{sign}{d}" for ax in axes)
        cmd = f"G21 G91 G1 {words} F{f}"
        self._append(f"反向预移: {cmd}\n")
        try:
            resp = self.send_command(cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            return False, f"反向移动发送失败: {e}"
        text = self._rx_text(resp)
        fault = self._fault_from_text(text)
        if fault:
            if "error:1" in fault:
                self._append(f"  反向预移被主控拒绝（{fault}），跳过预移直接回零\n")
                return True, "已跳过（主控拒绝预移指令）"
            return False, fault
        ok, detail = self._wait_idle(timeout_sec=60.0, label="反向移动")
        if not ok:
            if "error:1" in detail:
                self._append(f"  反向预移被主控拒绝（{detail}），跳过预移直接回零\n")
                return True, "已跳过（主控拒绝预移指令）"
            return False, detail
        # 切回绝对，避免后续模态残留
        try:
            self.send_command("G90", quick_debug_ui=False, log_level="INFO")
        except Exception:
            pass
        return True, detail

    def _execute_homing_once(self, key: str, cmd: str, *, timeout_sec: float = 180.0) -> tuple[bool, str]:
        """可选反向移动后发送回零并等待结束。"""
        if not self.is_connected():
            return False, "未连接"
        if key == "A" and not (self._has_a_axis if self._has_a_axis is not None else self._probe_has_a_axis()):
            return False, "无 A 轴，已跳过 $HA"
        ok, detail = self._reverse_move_before_home(key)
        if not ok:
            return False, f"反向预移失败: {detail}"
        if detail and "未启用" not in detail:
            self._append(f"  {detail}\n")

        self._append(f"发送回零: {cmd}\n")
        t0 = time.time()
        try:
            resp = self.send_command(cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            return False, f"发送失败: {e}"
        text = self._rx_text(resp)
        if text.strip():
            self._append(f"  即时应答: {text.strip()[:300]}\n")
        fault = self._fault_from_text(text)
        if fault:
            return False, fault

        saw_busy = False
        while time.time() - t0 < timeout_sec:
            if self._stop.is_set():
                return False, "已停止"
            try:
                st = self.send_command("?", quick_debug_ui=False, log_level="DEBUG")
            except Exception as e:
                return False, f"状态查询失败: {e}"
            st_text = self._rx_text(st)
            fault = self._fault_from_text(st_text)
            if fault:
                return False, fault
            low = st_text.lower()
            if "<homing" in low or "<home" in low or "<run" in low:
                saw_busy = True
                time.sleep(0.4)
                continue
            if "<ready" in low or "<idle" in low:
                if saw_busy or "ok" in text.lower() or (time.time() - t0) > 1.0:
                    return True, "回零完成（Idle/Ready）"
            time.sleep(0.4)
        return False, f"超时 {timeout_sec:.0f}s 未回到 Idle/Ready"

    def _round_steps(self, *, has_a: bool) -> list[tuple[str, str, str]]:
        """(显示标签, 轴键, 指令)。"""
        mode = ""
        try:
            mode = self._mode_combo.currentText()
        except Exception:
            mode = "全轴反复($H)"
        axis_steps = [
            ("X", "X", "$HX"),
            ("Y", "Y", "$HY"),
            ("Z", "Z", "$HZ"),
        ]
        if has_a:
            axis_steps.append(("A", "A", "$HA"))
        if "分轴+全轴" in mode:
            return axis_steps + [("全轴", "ALL", "$H")]
        if "分轴" in mode:
            return axis_steps
        return [("全轴", "ALL", "$H")]

    def _busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _start_oneshot(self, key: str) -> None:
        if self._busy():
            QMessageBox.warning(self.parent, "提示", "回零测试正在进行中，请先停止")
            return
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        cmd = _HOMING_CMDS.get(key, "$H")
        self._stop.clear()
        self._has_a_axis = None
        self._clear()
        self._append(f"=== 单次回零: {key} → {cmd} ===\n")

        def worker() -> None:
            try:
                self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                has_a = self._probe_has_a_axis()
                if key == "A" and not has_a:
                    self._append("结果: 跳过 — 无 A 轴，不发送 $HA\n")
                    self.log("回零测试跳过: 无 A 轴", "INFO")
                    return
                ok, detail = self._execute_homing_once(key, cmd)
                if ok:
                    self._append(f"结果: 通过 — {detail}\n")
                    self.log(f"回零测试通过: {cmd} — {detail}", "INFO")
                else:
                    self._append(f"结果: 失败 — {detail}\n")
                    self.log(f"回零测试失败: {cmd} — {detail}", "ERROR")
            except Exception as e:
                self._append(f"回零异常: {e}\n")
                self.log(f"回零测试异常: {e}", "ERROR")
            finally:
                self._stop.set()

        self._thread = threading.Thread(target=worker, daemon=True, name="HomingOneShot")
        self._thread.start()

    def _stop_auto(self) -> None:
        self._stop.set()
        self._append("回零测试: 已请求停止\n")
        self.log("回零测试: 已请求停止", "INFO")

    def _start_auto(self) -> None:
        if self._busy():
            QMessageBox.warning(self.parent, "提示", "回零测试正在进行中")
            return
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        try:
            interval_ms = int(float((self._interval_ms.text() or "2000").strip()))
        except ValueError:
            interval_ms = 2000
        interval_ms = max(200, min(interval_ms, 600_000))
        try:
            n = int(float((self._repeat_count.text() or "1").strip()))
        except ValueError:
            n = 1
        n = max(1, min(n, 10_000))
        interval_sec = interval_ms / 1000.0
        enabled, sign, dist, feed = self._rev_params()

        self._stop.clear()
        self._has_a_axis = None
        self._clear()
        self._append(
            f"=== 回零反复测试（共 {n} 轮，间隔 {interval_ms} ms）===\n"
        )
        if enabled:
            self._append(f"反向预移: 方向{sign} 距离{dist:g}mm F{feed:g}\n")
        else:
            self._append("反向预移: 关闭\n")

        def worker() -> None:
            ok_n = 0
            fail_n = 0
            try:
                self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                has_a = self._probe_has_a_axis()
                steps = self._round_steps(has_a=has_a)
                self._append(f"每轮指令: {[c for _, _, c in steps]}\n\n")
                for i in range(n):
                    if self._stop.is_set():
                        self._append(f"在第 {i + 1}/{n} 轮前已停止\n")
                        break
                    self._append(f"—— 第 {i + 1}/{n} 轮 ——\n")
                    self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                    round_ok = True
                    for label, key, cmd in steps:
                        if self._stop.is_set():
                            round_ok = False
                            self._append("已停止\n")
                            break
                        ok, detail = self._execute_homing_once(key, cmd)
                        if ok:
                            self._append(f"  [{label}] 通过 — {detail}\n")
                        else:
                            round_ok = False
                            fail_n += 1
                            self._append(f"  [{label}] 失败 — {detail}\n")
                            self.log(
                                f"回零反复失败 第{i + 1}轮 {label} {cmd}: {detail}",
                                "ERROR",
                            )
                            self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                    else:
                        if round_ok:
                            ok_n += 1
                        if i < n - 1 and self._stop.wait(interval_sec):
                            self._append(f"在第 {i + 1}/{n} 轮后已停止\n")
                            break
                        continue
                    break
                else:
                    self._append(
                        f"\n=== 回零反复结束：成功轮次 {ok_n}/{n}，失败指令次数 {fail_n} ===\n"
                    )
                    self.log(
                        f"回零反复结束: 成功轮次 {ok_n}/{n}，失败指令 {fail_n}",
                        "INFO",
                    )
            except Exception as e:
                self._append(f"回零反复异常: {e}\n")
                self.log(f"回零反复异常: {e}", "ERROR")
            finally:
                self._stop.set()

        self._thread = threading.Thread(target=worker, daemon=True, name="HomingAutoTest")
        self._thread.start()
        self.log(f"回零反复测试已启动（{n} 轮，间隔 {interval_ms} ms）", "INFO")
