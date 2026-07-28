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
        self._run_gen = 0
        self._has_a_axis: bool | None = None
        self._home_times: list[float] = []
        self._stats_label: QLabel | None = None

    def create_tab(self, notebook=None) -> None:
        """创建回零测试页；notebook 可挂到「专项测试」子页。"""
        target = notebook if notebook is not None else self.notebook
        tab = QWidget()
        target.addTab(tab, "回零测试")
        root = QVBoxLayout(tab)
        root.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])
        apply_compact_layout(root, spacing=6)

        hint = QLabel(
            "单轴：$HX/$HY/$HZ/$HA；全轴：$H。"
            "勾选「回零前反向移动」时，先确认 MPos 是否在零位（不在则先回零），再按各轴距离离开限位，最后正式回零；"
            "开始测试前会探测主控是否接受 A 轴指令，无则预移与回零都不发 A/$HA。"
            "回零完成后查询坐标，MPos≈0 才算成功；反复测试会等待结束并检测 Alarm。"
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
        self._rev_dir.addItems(["负向(-)", "正向(+)"])
        self._rev_dir.setCurrentText("负向(-)")
        tune_form_control(self._rev_dir, chars=10, fixed=True)
        prep_l.addWidget(self._rev_dir)
        prep_l.addWidget(QLabel("距离mm:"))
        self._rev_dist_x = QLineEdit("5")
        self._rev_dist_y = QLineEdit("5")
        self._rev_dist_z = QLineEdit("5")
        for ax, edit in (("X", self._rev_dist_x), ("Y", self._rev_dist_y), ("Z", self._rev_dist_z)):
            prep_l.addWidget(QLabel(f"{ax}:"))
            tune_form_control(edit, chars=5, fixed=True)
            edit.setToolTip(f"{ax} 轴反向预移距离(mm)，填 0 则该轴不预移")
            prep_l.addWidget(edit)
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
        self._stats_label = QLabel("回零耗时: 暂无")
        self._stats_label.setFont(QFont(FONT_UI_SMALL, 9))
        self._stats_label.setToolTip("统计正式回零（离开零位后再 $H）的耗时")
        result_l.addWidget(self._stats_label)
        _wrap, self.result_text = make_scroll_text(
            result, height_lines=18, mono_size=9, pin_scroll_top=True
        )
        result_l.addWidget(_wrap, 1)
        root.addWidget(result, 1)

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

    def _reset_home_stats(self) -> None:
        self._home_times = []
        self._set_stats_text("回零耗时: 暂无")

    def _set_stats_text(self, text: str) -> None:
        def apply() -> None:
            if self._stats_label is not None:
                self._stats_label.setText(text)

        try:
            self.parent.run_on_ui(apply)
        except Exception:
            pass

    def _record_home_time(self, elapsed_sec: float | None) -> None:
        """记录一次正式回零耗时并刷新统计条。"""
        if elapsed_sec is None or elapsed_sec < 0:
            return
        self._home_times.append(float(elapsed_sec))
        times = self._home_times
        avg = sum(times) / len(times)
        self._set_stats_text(
            f"回零耗时: 最近 {times[-1]:.2f}s | 平均 {avg:.2f}s | "
            f"最小 {min(times):.2f}s | 最大 {max(times):.2f}s | 次数 {len(times)}"
        )

    def _fmt_sec(self, elapsed_sec: float | None) -> str:
        if elapsed_sec is None:
            return ""
        return f" 耗时 {elapsed_sec:.2f}s"

    def _rx_text(self, response) -> str:
        if response is None:
            return ""
        if isinstance(response, (bytes, bytearray)):
            text = format_wifi_response_text(bytes(response))
            if text:
                return text
            return bytes(response).decode("utf-8", errors="replace")
        return str(response)

    def _status_name(self, text: str) -> str:
        """从状态行提取状态名，如 Ready / Moving / Homing。"""
        m = re.search(r"<([A-Za-z]+)", text or "")
        return m.group(1) if m else ""

    def _is_busy_status(self, text: str) -> bool:
        low = (text or "").lower()
        return any(
            s in low
            for s in ("<homing", "<home", "<run", "<jog", "<moving", "<hold", "<check")
        )

    def _is_idle_status(self, text: str) -> bool:
        low = (text or "").lower()
        return "<ready" in low or "<idle" in low

    def _fault_from_text(self, text: str, *, status_poll: bool = False) -> str | None:
        if not text:
            return None
        low = text.lower()
        if "<alarm" in low:
            snippet = text.strip().replace("\n", " ")
            if len(snippet) > 160:
                snippet = snippet[:160] + "…"
            return f"状态 Alarm（{snippet}）"
        m = re.search(r"(?i)alarm:\s*(\d+)", text)
        if m:
            return f"alarm:{m.group(1)}"
        # 状态轮询时常夹带 [error: ?]/error:1 等噪声；有状态行则忽略全部 error
        if status_poll and self._status_name(text):
            return None
        m = re.search(r"(?i)error:\s*(\d+)", text)
        if m:
            code = m.group(1)
            # 仅 error:1（Letter expected）在 ? 轮询中多为噪声，不当作失败
            if status_poll and code == "1":
                return None
            return f"error:{code} — {get_grbl_error_explanation(code)}"
        return None

    def _hold_rx_interest(self):
        """整段回零流程保持上报处理窗口，避免等待期间日志静默。"""
        acquire = getattr(self.parent, "acquire_rx_interest", None)
        release = getattr(self.parent, "release_rx_interest", None)
        if callable(acquire):
            acquire()
        return release if callable(release) else None

    def _wait_idle(self, *, timeout_sec: float = 60.0, label: str = "运动") -> tuple[bool, str]:
        """轮询 ? 直至 Idle/Ready 或报错；周期性写进度。"""
        t0 = time.time()
        saw_busy = False
        last_progress = 0.0
        while time.time() - t0 < timeout_sec:
            if self._stop.is_set():
                return False, "已停止"
            try:
                st = self.send_command("?", quick_debug_ui=False, log_level="DEBUG")
            except Exception as e:
                return False, f"状态查询失败: {e}"
            st_text = self._rx_text(st)
            fault = self._fault_from_text(st_text, status_poll=True)
            if fault:
                return False, fault
            status = self._status_name(st_text) or "?"
            now = time.time()
            if now - last_progress >= 2.0:
                elapsed = now - t0
                self._append(f"  {label}中… {elapsed:.0f}s 状态={status}\n")
                self.log(f"回零测试: {label}中 {elapsed:.0f}s 状态={status}", "INFO")
                last_progress = now
            if self._is_busy_status(st_text):
                saw_busy = True
                time.sleep(0.35)
                continue
            if self._is_idle_status(st_text):
                if saw_busy or (now - t0) > 0.8:
                    return True, f"{label}完成（{status or 'Idle/Ready'}）"
            time.sleep(0.35)
        return False, f"{label}超时 {timeout_sec:.0f}s"

    def _parse_axis_dist(self, edit: QLineEdit, *, default: float = 5.0) -> float:
        """解析单轴距离；0 表示该轴不预移，上限 50mm。"""
        try:
            dist = float((edit.text() or str(default)).strip())
        except ValueError:
            dist = default
        return max(0.0, min(dist, 50.0))

    def _rev_params(self) -> tuple[bool, str, dict[str, float], float]:
        """返回 (启用, 符号+/- , 各轴距离mm, 进给)。A 轴无单独框时沿用 Z 距离。"""
        enabled = bool(self._rev_enable.isChecked())
        sign = "+"
        try:
            if "负" in (self._rev_dir.currentText() or ""):
                sign = "-"
        except Exception:
            pass
        dx = self._parse_axis_dist(self._rev_dist_x)
        dy = self._parse_axis_dist(self._rev_dist_y)
        dz = self._parse_axis_dist(self._rev_dist_z)
        dists = {"X": dx, "Y": dy, "Z": dz, "A": dz}
        try:
            feed = float((self._rev_feed.text() or "1000").strip())
        except ValueError:
            feed = 1000.0
        feed = max(1.0, min(feed, 10000.0))
        return enabled, sign, dists, feed

    def _probe_has_a_axis(self) -> bool:
        """通过 $V 中 extended-axis-version 字段检测是否有第四轴。"""
        self._append("A轴检测: 发送 $V 查询第四轴版本\n")
        try:
            resp = self.send_command("$V", quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            self._append(f"A轴检测失败（按无A处理）: {e}\n")
            self._has_a_axis = False
            return False
        text = self._rx_text(resp)
        m = re.search(r"extended-axis-version\s*:\s*([^,\]\|]+)", text, re.IGNORECASE)
        ver = m.group(1).strip() if m else ""
        has_a = bool(ver and ver != "0.0.0")
        if has_a:
            self._append(f"A轴检测: 检测到第四轴（extended-axis-version: {ver}）\n")
        else:
            self._append(f"A轴检测: 未检测到第四轴（extended-axis-version: {ver or '无'}）→ 跳过 A/$HA\n")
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

    def _parse_mpos(self, text: str) -> list[float] | None:
        """从状态文本解析 MPos 坐标列表。"""
        m = re.search(r"MPos:([^|>\r\n]+)", text or "", re.IGNORECASE)
        if not m:
            return None
        parts = [p.strip() for p in m.group(1).split(",") if p.strip() != ""]
        try:
            return [float(p) for p in parts]
        except ValueError:
            return None

    def _axes_to_verify(self, key: str) -> tuple[str, ...]:
        """回零成功后需校验为 0 的轴。"""
        has_a = bool(self._has_a_axis)
        if key == "ALL":
            return _XYZA if has_a else _XYZ
        if key == "A":
            return ("A",) if has_a else ()
        return (key,)

    def _verify_home_mpos(self, key: str, text: str, *, tol: float = 0.05) -> tuple[bool, str]:
        """回零完成后以 MPos≈0 判定成功。"""
        coords = self._parse_mpos(text)
        if not coords:
            return False, "未解析到 MPos，无法判定回零"
        axis_index = {"X": 0, "Y": 1, "Z": 2, "A": 3}
        axes = self._axes_to_verify(key)
        if not axes:
            return False, "无待校验轴"
        bad: list[str] = []
        for ax in axes:
            i = axis_index[ax]
            if i >= len(coords):
                bad.append(f"{ax}=缺失")
                continue
            if abs(coords[i]) > tol:
                bad.append(f"{ax}={coords[i]:.3f}")
        shown = ",".join(f"{c:.3f}" for c in coords[: max(3, len(axes))])
        if bad:
            return False, f"MPos:[{shown}] 未回零（{', '.join(bad)}）"
        return True, f"MPos:[{shown}] 已回零"

    def _query_status_text(self) -> str:
        """发送 ? 并返回可读文本。"""
        try:
            st = self.send_command("?", quick_debug_ui=False, log_level="DEBUG")
        except Exception as e:
            return f"__query_fail__:{e}"
        return self._rx_text(st)

    def _run_home_command(
        self,
        key: str,
        cmd: str,
        *,
        timeout_sec: float = 180.0,
        label: str = "回零",
    ) -> tuple[bool, str, float]:
        """发送回零指令，等待结束并以 MPos≈0 判定。返回 (成功, 说明, 耗时秒)。"""
        self._append(f"发送{label}: {cmd}\n")
        self.log(f"回零测试: 发送 {cmd}（{label}），等待完成…", "INFO")
        t0 = time.time()

        def _elapsed() -> float:
            return max(0.0, time.time() - t0)

        try:
            resp = self.send_command(cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            return False, f"发送失败: {e}", _elapsed()
        text = self._rx_text(resp)
        if text.strip():
            self._append(f"  即时应答: {text.strip()[:300]}\n")
        # 即时应答常夹带 [error: $H]/error:1，有状态行则不据此失败
        fault = self._fault_from_text(text, status_poll=bool(self._status_name(text)))
        if fault:
            return False, fault, _elapsed()

        saw_busy = self._is_busy_status(text)
        last_progress = 0.0
        while time.time() - t0 < timeout_sec:
            if self._stop.is_set():
                return False, "已停止", _elapsed()
            st_text = self._query_status_text()
            if st_text.startswith("__query_fail__:"):
                return False, f"状态查询失败: {st_text.split(':', 1)[-1]}", _elapsed()
            fault = self._fault_from_text(st_text, status_poll=True)
            if fault:
                return False, fault, _elapsed()
            if not self._status_name(st_text):
                time.sleep(0.4)
                continue
            status = self._status_name(st_text) or "?"
            now = time.time()
            if now - last_progress >= 2.0:
                elapsed = now - t0
                self._append(f"  {label}中… {elapsed:.0f}s 状态={status}\n")
                self.log(f"回零测试: {label}中 {elapsed:.0f}s 状态={status}", "INFO")
                last_progress = now
            if self._is_busy_status(st_text):
                saw_busy = True
                time.sleep(0.4)
                continue
            if self._is_idle_status(st_text):
                if saw_busy or (now - t0) > 1.5:
                    time.sleep(0.3)
                    verify_text = self._query_status_text()
                    if verify_text.startswith("__query_fail__:"):
                        return (
                            False,
                            f"{label}后坐标查询失败: {verify_text.split(':', 1)[-1]}",
                            _elapsed(),
                        )
                    if not self._parse_mpos(verify_text):
                        verify_text = st_text
                    ok_m, detail_m = self._verify_home_mpos(key, verify_text)
                    sec = _elapsed()
                    self._append(f"  {label}后校验: {detail_m}（{sec:.2f}s）\n")
                    self.log(
                        f"回零测试: {detail_m}（{sec:.2f}s）",
                        "INFO" if ok_m else "ERROR",
                    )
                    if ok_m:
                        return True, detail_m, sec
                    if (now - t0) < timeout_sec - 2.0:
                        time.sleep(0.6)
                        continue
                    return False, detail_m, sec
            time.sleep(0.4)
        return False, f"超时 {timeout_sec:.0f}s 未回到 Idle/Ready 或坐标未归零", _elapsed()

    def _ensure_at_zero(
        self, key: str, cmd: str, *, timeout_sec: float = 180.0
    ) -> tuple[bool, str, float | None]:
        """查询当前坐标；若不在零位则先回零。返回 (ok, 说明, 预回零耗时或 None)。"""
        st_text = self._query_status_text()
        if st_text.startswith("__query_fail__:"):
            return False, f"坐标查询失败: {st_text.split(':', 1)[-1]}", None
        if self._parse_mpos(st_text):
            ok_m, detail_m = self._verify_home_mpos(key, st_text)
            if ok_m:
                self._append(f"当前已在零位: {detail_m}\n")
                return True, detail_m, None
            self._append(f"当前不在零位: {detail_m} → 先回零\n")
            self.log(f"回零测试: 当前不在零位，先执行 {cmd}", "INFO")
        else:
            self._append("当前坐标未知 → 先回零\n")
            self.log(f"回零测试: 坐标未知，先执行 {cmd}", "INFO")
        ok, detail, sec = self._run_home_command(
            key, cmd, timeout_sec=timeout_sec, label="预回零"
        )
        return ok, detail, sec

    def _reverse_move_before_home(self, key: str) -> tuple[bool, str]:
        """回零前反向小段移动；未启用则直接成功。"""
        enabled, sign, dists, feed = self._rev_params()
        if not enabled:
            return True, "未启用反向移动"
        axes = self._motion_axes(key)
        if not axes:
            return False, "无 A 轴，跳过 A 向预移"
        words: list[str] = []
        for ax in axes:
            d = float(dists.get(ax, 0.0) or 0.0)
            if d <= 0:
                continue
            words.append(f"{ax}{sign}{d:g}")
        if not words:
            return True, "各轴距离为 0，跳过反向预移"
        f = f"{feed:g}"
        cmd = f"G21 G91 G1 {' '.join(words)} F{f}"
        self._append(f"反向预移: {cmd}\n")
        try:
            resp = self.send_command(cmd, quick_debug_ui=False, log_level="INFO")
        except Exception as e:
            return False, f"反向移动发送失败: {e}"
        text = self._rx_text(resp)
        # 有状态行时忽略夹杂的 error:1 噪声
        fault = self._fault_from_text(text, status_poll=bool(self._status_name(text)))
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
        try:
            self.send_command("G90", quick_debug_ui=False, log_level="INFO")
        except Exception:
            pass
        return True, detail

    def _execute_homing_once(
        self, key: str, cmd: str, *, timeout_sec: float = 180.0
    ) -> tuple[bool, str, float | None]:
        """先确认零位→可选反向预移→再回零。返回 (成功, 说明, 正式回零耗时秒)。"""
        if not self.is_connected():
            return False, "未连接", None
        if key == "A" and not (
            self._has_a_axis if self._has_a_axis is not None else self._probe_has_a_axis()
        ):
            return False, "无 A 轴，已跳过 $HA", None

        # 1) 当前不在零位则先回零
        ok, detail, pre_sec = self._ensure_at_zero(key, cmd, timeout_sec=timeout_sec)
        if not ok:
            return False, f"预回零失败: {detail}", pre_sec

        enabled, _, _, _ = self._rev_params()
        # 未启用反向预移：已在零位即可（若刚做了预回零，记入耗时）
        if not enabled:
            return True, detail, pre_sec

        # 2) 从零位反向离开
        ok, detail = self._reverse_move_before_home(key)
        if not ok:
            return False, f"反向预移失败: {detail}", None
        if detail and "未启用" not in detail:
            self._append(f"  {detail}\n")
        if "跳过反向预移" in detail or "已跳过" in detail:
            return True, detail if "MPos" in detail else "已在零位（预移跳过）", None

        # 3) 正式回零并校验（此项计入统计）
        return self._run_home_command(key, cmd, timeout_sec=timeout_sec, label="回零")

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
        """仅在「线程仍活着且未请求停止」时视为占用，避免停止后仍弹「正在进行中」。"""
        t = self._thread
        return t is not None and t.is_alive() and not self._stop.is_set()

    def _prepare_start(self) -> bool:
        """开始前清理上一轮；若仍在跑则提示。成功返回 True。"""
        if self._busy():
            QMessageBox.warning(self.parent, "提示", "回零测试正在进行中，请先停止")
            return False
        t = self._thread
        if t is not None and t.is_alive():
            # 已点过停止，后台尚未退出：等一会
            t.join(timeout=2.0)
            if t.is_alive():
                self._run_gen += 1
                self._append("上一轮后台尚未退出，已强制结束占用，可重新开始\n")
            self._thread = None
        return True

    def _stop_auto(self) -> None:
        self._stop.set()
        self._run_gen += 1
        self._append("回零测试: 已请求停止\n")
        self.log("回零测试: 已请求停止", "INFO")
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=1.5)
        # 无论是否已退出，都释放占用，避免再点开始时误弹框
        if t is None or not t.is_alive():
            self._thread = None
        else:
            self._thread = None
            self._append("回零测试: 停止已生效（后台通信若未返回会自行结束）\n")

    def _start_oneshot(self, key: str) -> None:
        if not self._prepare_start():
            return
        if not self.is_connected():
            QMessageBox.warning(self.parent, "提示", "请先连接设备")
            return
        cmd = _HOMING_CMDS.get(key, "$H")
        self._stop.clear()
        self._run_gen += 1
        gen = self._run_gen
        self._has_a_axis = None
        self._clear()
        self._reset_home_stats()
        self._append(f"=== 单次回零: {key} → {cmd} ===\n")

        def worker() -> None:
            release_rx = self._hold_rx_interest()
            try:
                if gen != self._run_gen or self._stop.is_set():
                    return
                self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                has_a = self._probe_has_a_axis()
                if key == "A" and not has_a:
                    self._append("结果: 跳过 — 无 A 轴，不发送 $HA\n")
                    self.log("回零测试跳过: 无 A 轴", "INFO")
                    return
                if gen != self._run_gen or self._stop.is_set():
                    self._append("已停止\n")
                    return
                ok, detail, home_sec = self._execute_homing_once(key, cmd)
                if gen != self._run_gen:
                    return
                if ok:
                    if home_sec is not None:
                        self._record_home_time(home_sec)
                    self._append(f"结果: 通过 — {detail}{self._fmt_sec(home_sec)}\n")
                    self.log(
                        f"回零测试通过: {cmd} — {detail}{self._fmt_sec(home_sec)}",
                        "INFO",
                    )
                else:
                    self._append(f"结果: 失败 — {detail}{self._fmt_sec(home_sec)}\n")
                    self.log(
                        f"回零测试失败: {cmd} — {detail}{self._fmt_sec(home_sec)}",
                        "ERROR",
                    )
            except Exception as e:
                self._append(f"回零异常: {e}\n")
                self.log(f"回零测试异常: {e}", "ERROR")
            finally:
                if release_rx is not None:
                    try:
                        release_rx()
                    except Exception:
                        pass
                if gen == self._run_gen:
                    self._stop.set()

        self._thread = threading.Thread(target=worker, daemon=True, name="HomingOneShot")
        self._thread.start()

    def _start_auto(self) -> None:
        if not self._prepare_start():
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
        enabled, sign, dists, feed = self._rev_params()

        self._stop.clear()
        self._run_gen += 1
        gen = self._run_gen
        self._has_a_axis = None
        self._clear()
        self._reset_home_stats()
        self._append(
            f"=== 回零反复测试（共 {n} 轮，间隔 {interval_ms} ms）===\n"
        )
        if enabled:
            self._append(
                f"反向预移: 方向{sign} "
                f"X={dists['X']:g} Y={dists['Y']:g} Z={dists['Z']:g}mm F{feed:g}\n"
            )
        else:
            self._append("反向预移: 关闭\n")

        def worker() -> None:
            ok_n = 0
            fail_n = 0
            release_rx = self._hold_rx_interest()
            try:
                if gen != self._run_gen or self._stop.is_set():
                    return
                self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                has_a = self._probe_has_a_axis()
                steps = self._round_steps(has_a=has_a)
                self._append(f"每轮指令: {[c for _, _, c in steps]}\n\n")
                for i in range(n):
                    if gen != self._run_gen or self._stop.is_set():
                        self._append(f"在第 {i + 1}/{n} 轮前已停止\n")
                        break
                    self._append(f"—— 第 {i + 1}/{n} 轮 ——\n")
                    self.log(f"回零反复: 第 {i + 1}/{n} 轮开始", "INFO")
                    self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                    round_ok = True
                    for label, key, cmd in steps:
                        if gen != self._run_gen or self._stop.is_set():
                            round_ok = False
                            self._append("已停止\n")
                            break
                        ok, detail, home_sec = self._execute_homing_once(key, cmd)
                        if gen != self._run_gen:
                            round_ok = False
                            self._append("已停止\n")
                            break
                        if ok:
                            if home_sec is not None:
                                self._record_home_time(home_sec)
                            self._append(
                                f"  [{label}] 通过 — {detail}{self._fmt_sec(home_sec)}\n"
                            )
                        else:
                            round_ok = False
                            fail_n += 1
                            self._append(
                                f"  [{label}] 失败 — {detail}{self._fmt_sec(home_sec)}\n"
                            )
                            self.log(
                                f"回零反复失败 第{i + 1}轮 {label} {cmd}: {detail}",
                                "ERROR",
                            )
                            self.send_command("$X", quick_debug_ui=False, log_level="INFO")
                    else:
                        if round_ok:
                            ok_n += 1
                        if i < n - 1:
                            self._append(f"等待间隔 {interval_ms} ms…\n")
                            self.log(
                                f"回零反复: 第 {i + 1} 轮结束，等待 {interval_ms} ms",
                                "INFO",
                            )
                            if self._stop.wait(interval_sec) or gen != self._run_gen:
                                self._append(f"在第 {i + 1}/{n} 轮后已停止\n")
                                break
                        continue
                    break
                else:
                    times = self._home_times
                    if times:
                        avg = sum(times) / len(times)
                        time_summary = (
                            f"，回零耗时 平均 {avg:.2f}s / "
                            f"最小 {min(times):.2f}s / 最大 {max(times):.2f}s "
                            f"（{len(times)} 次）"
                        )
                    else:
                        time_summary = ""
                    self._append(
                        f"\n=== 回零反复结束：成功轮次 {ok_n}/{n}，失败指令次数 {fail_n}"
                        f"{time_summary} ===\n"
                    )
                    self.log(
                        f"回零反复结束: 成功轮次 {ok_n}/{n}，失败指令 {fail_n}{time_summary}",
                        "INFO",
                    )
            except Exception as e:
                self._append(f"回零反复异常: {e}\n")
                self.log(f"回零反复异常: {e}", "ERROR")
            finally:
                if release_rx is not None:
                    try:
                        release_rx()
                    except Exception:
                        pass
                if gen == self._run_gen:
                    self._stop.set()

        self._thread = threading.Thread(target=worker, daemon=True, name="HomingAutoTest")
        self._thread.start()
        self.log(f"回零反复测试已启动（{n} 轮，间隔 {interval_ms} ms）", "INFO")
