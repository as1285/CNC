"""专项测试 → WiFi 连断稳定性：反复断开/重连小屏 gRPC，再发探测指令核对数据通道。

挂载：主窗口「专项测试」子标签，首次切入时构建。
测试期间接管顶部连接栏，停实时监控，并抑制 IO 异常触发的全局断连 halt。
"""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from config.config import DEFAULT_WIFI_SCREEN_PORT
from ui.qt_style import (
    CTRL_HEIGHT,
    FONT_UI_SMALL,
    apply_compact_layout,
    make_scroll_text,
    tune_form_control,
    tune_push_button,
    tune_spin_box,
)
from utils.wifi_connection_stability_auto import (
    DEFAULT_PROBE_COMMANDS,
    run_wifi_connection_stability,
)

_SETTINGS_ORG = "CNC4TestTool"
_SETTINGS_APP = "WifiStabilityTest"
_TAB_TITLE = "WiFi连断稳定性"


class WifiStabilityTestModule:
    """小屏 WiFi 反复连断 + 通信探测专项页。"""

    def __init__(self, parent, notebook, log):
        """保存主窗口回调；后台线程与停止事件在首次开始时使用。"""
        self.parent = parent
        self.notebook = notebook
        self.log = log
        self.result_text = None
        self._stop = threading.Event()
        self._stop.set()
        self._thread: threading.Thread | None = None
        self._run_gen = 0
        self._settings = QSettings(_SETTINGS_ORG, _SETTINGS_APP)
        self._log_file = None
        self._log_path: str | None = None
        self._cycles_spin: QSpinBox | None = None
        self._hold_spin: QDoubleSpinBox | None = None
        self._settle_spin: QDoubleSpinBox | None = None
        self._interval_spin: QDoubleSpinBox | None = None
        self._cmd_edit: QLineEdit | None = None
        self._fail_fast: QCheckBox | None = None
        self._keep_conn: QCheckBox | None = None
        self._start_btn: QPushButton | None = None
        self._stop_btn: QPushButton | None = None
        self._stats_label: QLabel | None = None
        self._progress: QProgressBar | None = None

    @property
    def running(self) -> bool:
        """后台连断循环是否仍在跑。"""
        t = self._thread
        return t is not None and t.is_alive()

    def create_tab(self, notebook=None, *, page: QWidget | None = None) -> None:
        """创建 WiFi 连断页；page 为占位页时填入而不 addTab。"""
        if page is not None:
            tab = page
        else:
            target = notebook if notebook is not None else self.notebook
            tab = QWidget()
            target.addTab(tab, _TAB_TITLE)
        if tab.layout() is not None:
            return

        root = QVBoxLayout(tab)
        apply_compact_layout(root, spacing=6)

        hint = QLabel(
            "反复断开并重连顶部「小屏 gRPC」，每次连通后发探测指令（默认 ? 与 $I）核对数据通道。"
            "用于摸底工具与小屏的 WiFi 连接稳定性。测试期间会接管连接栏，请勿同时跑产测/自动化。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        hint.setToolTip(
            "每轮：断开（若已连接）→ 等待释放会话 → 重新 connect_wifi → "
            "短稳定 → 同步发探测指令并检查非空回包。连接参数用顶部栏的 IP/密码/端口。"
        )
        root.addWidget(hint)

        box = QGroupBox("参数")
        box_l = QVBoxLayout(box)
        apply_compact_layout(box_l, spacing=4)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(6)
        row1.addWidget(QLabel("轮次"))
        self._cycles_spin = QSpinBox()
        self._cycles_spin.setRange(1, 10000)
        self._cycles_spin.setValue(20)
        tune_spin_box(self._cycles_spin, chars=5)
        self._cycles_spin.setToolTip("完整「断开→连接→通信」循环次数")
        row1.addWidget(self._cycles_spin)
        row1.addWidget(QLabel("断开保持"))
        self._hold_spin = self._make_sec_spin(2.0, "断开后等待小屏释放 gRPC 会话再重连")
        row1.addWidget(self._hold_spin)
        row1.addWidget(QLabel("秒"))
        row1.addWidget(QLabel("连接后稳定"))
        self._settle_spin = self._make_sec_spin(0.5, "连上后稍等再发探测，避开刚建流的空窗")
        row1.addWidget(self._settle_spin)
        row1.addWidget(QLabel("秒"))
        row1.addWidget(QLabel("轮间隔"))
        self._interval_spin = self._make_sec_spin(1.0, "一轮通信结束后到下一轮断开前的间隔")
        row1.addWidget(self._interval_spin)
        row1.addWidget(QLabel("秒"))
        row1.addStretch(1)
        box_l.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(6)
        row2.addWidget(QLabel("探测指令"))
        self._cmd_edit = QLineEdit()
        self._cmd_edit.setText(DEFAULT_PROBE_COMMANDS)
        self._cmd_edit.setPlaceholderText("?, $I")
        self._cmd_edit.setToolTip("逗号或空格分隔；有非空回包即视为该指令通信成功")
        tune_form_control(self._cmd_edit, chars=16, max_chars=40)
        row2.addWidget(self._cmd_edit)
        self._fail_fast = QCheckBox("失败即停")
        self._fail_fast.setToolTip("任一轮断开/连接/通信失败则中止后续轮次")
        row2.addWidget(self._fail_fast)
        self._keep_conn = QCheckBox("结束后保持连接")
        self._keep_conn.setChecked(True)
        self._keep_conn.setToolTip("整轮结束后不断开，方便接着用工具")
        row2.addWidget(self._keep_conn)
        row2.addStretch(1)
        box_l.addLayout(row2)
        root.addWidget(box)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(6)
        self._start_btn = QPushButton("开始")
        tune_push_button(self._start_btn)
        self._start_btn.clicked.connect(self.start)
        self._stop_btn = QPushButton("停止")
        tune_push_button(self._stop_btn)
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self.stop)
        clear_btn = QPushButton("清空日志")
        tune_push_button(clear_btn)
        clear_btn.clicked.connect(self._clear)
        btn_row.addWidget(self._start_btn)
        btn_row.addWidget(self._stop_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch(1)
        root.addLayout(btn_row)

        self._stats_label = QLabel("尚未开始")
        self._stats_label.setWordWrap(True)
        root.addWidget(self._stats_label)

        self._progress = QProgressBar()
        self._progress.setRange(0, 1)
        self._progress.setValue(0)
        self._progress.setFixedHeight(CTRL_HEIGHT)
        self._progress.setTextVisible(True)
        root.addWidget(self._progress)

        _wrap, self.result_text = make_scroll_text(
            tab, height_lines=16, mono_size=9, pin_scroll_top=True
        )
        root.addWidget(_wrap, 1)
        self._load_settings()

    @staticmethod
    def _make_sec_spin(default: float, tip: str) -> QDoubleSpinBox:
        """秒级参数：0.0～60.0，步进 0.5。"""
        spin = QDoubleSpinBox()
        spin.setDecimals(1)
        spin.setRange(0.0, 60.0)
        spin.setSingleStep(0.5)
        spin.setValue(default)
        spin.setToolTip(tip)
        spin.setFixedHeight(CTRL_HEIGHT)
        spin.setFixedWidth(72)
        return spin

    def _append(self, text: str) -> None:
        """线程安全追加结果，并写入滚动日志文件。"""
        line = text.rstrip("\n")

        def apply() -> None:
            if self.result_text is not None:
                self.result_text.appendPlainText(line)

        try:
            self.parent.run_on_ui(apply)
        except Exception:
            pass
        self._write_log_line(line)

    def _clear(self) -> None:
        """清空本页结果区。"""
        if self.result_text is not None:
            self.result_text.clear()
        if self._stats_label is not None:
            self._stats_label.setText("尚未开始")
        if self._progress is not None:
            self._progress.setValue(0)

    def _set_running_ui(self, running: bool) -> None:
        """切换开始/停止按钮。"""
        if self._start_btn is not None:
            self._start_btn.setEnabled(not running)
        if self._stop_btn is not None:
            self._stop_btn.setEnabled(running)
        for w in (
            self._cycles_spin,
            self._hold_spin,
            self._settle_spin,
            self._interval_spin,
            self._cmd_edit,
            self._fail_fast,
            self._keep_conn,
        ):
            if w is not None:
                w.setEnabled(not running)

    def _update_stats(self, text: str, *, current: int = 0, total: int = 0) -> None:
        """刷新统计行与进度条。"""

        def apply() -> None:
            if self._stats_label is not None:
                self._stats_label.setText(text)
            if self._progress is not None and total > 0:
                self._progress.setRange(0, total)
                self._progress.setValue(min(total, max(0, current)))

        try:
            self.parent.run_on_ui(apply)
        except Exception:
            pass

    def _open_log_file(self) -> None:
        """开始时创建实时日志；闪退也能留下已写内容。"""
        self._close_log_file()
        try:
            log_dir = Path("log")
            log_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = log_dir / f"wifi_stability_{stamp}.txt"
            handle = open(path, "w", encoding="utf-8", buffering=1)
            handle.write(
                f"# WiFi 连断稳定性 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            )
            handle.flush()
            self._log_file = handle
            self._log_path = str(path)
            try:
                from utils.log_retention import prune_log_files

                prune_log_files(
                    log_dir,
                    pattern="wifi_stability_*.txt",
                    keep=3,
                    protect={path},
                )
            except Exception:
                pass
        except OSError:
            self._log_file = None
            self._log_path = None

    def _write_log_line(self, message: str) -> None:
        """向实时日志追加一行。"""
        handle = self._log_file
        if handle is None:
            return
        try:
            handle.write(f"[{datetime.now().strftime('%H:%M:%S')}] {message}\n")
            handle.flush()
        except OSError:
            pass

    def _close_log_file(self) -> None:
        """关闭实时日志句柄。"""
        handle = self._log_file
        self._log_file = None
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass

    def _load_settings(self) -> None:
        """恢复上次参数。"""
        s = self._settings
        if self._cycles_spin is not None:
            self._cycles_spin.setValue(int(s.value("cycles", 20)))
        if self._hold_spin is not None:
            self._hold_spin.setValue(float(s.value("disconnect_hold_sec", 2.0)))
        if self._settle_spin is not None:
            self._settle_spin.setValue(float(s.value("settle_sec", 0.5)))
        if self._interval_spin is not None:
            self._interval_spin.setValue(float(s.value("interval_sec", 1.0)))
        if self._cmd_edit is not None:
            self._cmd_edit.setText(
                str(s.value("probe_commands", DEFAULT_PROBE_COMMANDS))
            )
        if self._fail_fast is not None:
            self._fail_fast.setChecked(s.value("fail_fast", False, type=bool))
        if self._keep_conn is not None:
            self._keep_conn.setChecked(s.value("keep_connected", True, type=bool))

    def _save_settings(self) -> None:
        """记住当前参数。"""
        if self._cycles_spin is not None:
            self._settings.setValue("cycles", int(self._cycles_spin.value()))
        if self._hold_spin is not None:
            self._settings.setValue("disconnect_hold_sec", float(self._hold_spin.value()))
        if self._settle_spin is not None:
            self._settings.setValue("settle_sec", float(self._settle_spin.value()))
        if self._interval_spin is not None:
            self._settings.setValue("interval_sec", float(self._interval_spin.value()))
        if self._cmd_edit is not None:
            self._settings.setValue("probe_commands", self._cmd_edit.text())
        if self._fail_fast is not None:
            self._settings.setValue("fail_fast", bool(self._fail_fast.isChecked()))
        if self._keep_conn is not None:
            self._settings.setValue("keep_connected", bool(self._keep_conn.isChecked()))

    def _busy_elsewhere(self) -> str:
        """若产测/自动化正在跑，返回提示；否则空串。"""
        for attr, label in (
            ("auto_test_runner_module", "点检测试"),
            ("regression_test_module", "回归"),
        ):
            runner = getattr(self.parent, attr, None)
            if runner is not None and getattr(runner, "_suite_active", False):
                return f"请先停止「{label}」再跑 WiFi 连断"
        prod = getattr(self.parent, "production_test_module", None)
        if prod is not None and hasattr(prod, "_any_test_running"):
            try:
                if prod._any_test_running():
                    return "请先停止生产测试再跑 WiFi 连断"
            except Exception:
                pass
        return ""

    def _read_wifi_params(self) -> tuple[str, str, int, float] | None:
        """从顶部连接栏读取 IP/密码/端口/超时；无效时弹窗并返回 None。"""
        parent = self.parent
        if not getattr(parent, "_connection_mode_is_wifi", lambda: False)():
            QMessageBox.warning(
                parent,
                "WiFi 连断稳定性",
                "请先在顶部选择「小屏 gRPC」并填写 IP / 密码。",
            )
            return None
        ip = ""
        if hasattr(parent, "wifi_ip_var"):
            ip = str(parent.wifi_ip_var.get() or "").strip()
        if not ip:
            QMessageBox.warning(parent, "WiFi 连断稳定性", "请填写小屏 IP 地址")
            return None
        password = ""
        if hasattr(parent, "wifi_password_var"):
            password = str(parent.wifi_password_var.get() or "")
        try:
            port = int(parent.wifi_port_var.get() or DEFAULT_WIFI_SCREEN_PORT)
        except (TypeError, ValueError):
            QMessageBox.warning(parent, "WiFi 连断稳定性", "端口请输入有效数字")
            return None
        try:
            timeout = float(parent.timeout_var.get())
        except (TypeError, ValueError, AttributeError):
            timeout = 3.0
        return ip, password, port, timeout

    def start(self) -> None:
        """校验参数后在后台线程跑连断循环。"""
        if self.running:
            return
        t = self._thread
        if t is not None and t.is_alive():
            return
        busy = self._busy_elsewhere()
        if busy:
            QMessageBox.warning(self.parent, "WiFi 连断稳定性", busy)
            return
        params = self._read_wifi_params()
        if params is None:
            return
        ip, password, port, timeout = params
        cycles = int(self._cycles_spin.value()) if self._cycles_spin else 20
        hold = float(self._hold_spin.value()) if self._hold_spin else 2.0
        settle = float(self._settle_spin.value()) if self._settle_spin else 0.5
        interval = float(self._interval_spin.value()) if self._interval_spin else 1.0
        probes = (
            self._cmd_edit.text() if self._cmd_edit is not None else DEFAULT_PROBE_COMMANDS
        )
        fail_fast = bool(self._fail_fast.isChecked()) if self._fail_fast else False
        keep_conn = bool(self._keep_conn.isChecked()) if self._keep_conn else True
        self._save_settings()
        self._run_gen += 1
        gen = self._run_gen
        self._stop.clear()
        self._set_running_ui(True)
        if self._progress is not None:
            self._progress.setRange(0, cycles)
            self._progress.setValue(0)
        self._open_log_file()
        begin = getattr(self.parent, "begin_wifi_stability_session", None)
        if callable(begin):
            begin()
        if self._log_path:
            self._append(f"日志: {self._log_path}")
        self.log(
            f"WiFi 连断稳定性: 开始 {cycles} 轮 → {ip}:{port}",
            "INFO",
        )
        self._update_stats("准备中…", current=0, total=cycles)

        def worker() -> None:
            """后台执行反复连断与探测。"""
            report = None
            stats = None
            try:
                report, stats = run_wifi_connection_stability(
                    connect=lambda: self._do_connect(ip, password, port, timeout),
                    disconnect=self._do_disconnect,
                    send=self._do_send,
                    log=self._append,
                    stop_wait=self._stop.wait,
                    is_connected=self._is_connected,
                    cycles=cycles,
                    disconnect_hold_sec=hold,
                    settle_sec=settle,
                    interval_sec=interval,
                    probe_commands=probes,
                    fail_fast=fail_fast,
                    keep_connected=keep_conn,
                    on_cycle_done=self._on_cycle_done,
                )
            except Exception as exc:
                self._append(f"异常: {exc}")
                self.log(f"WiFi 连断稳定性异常: {exc}", "ERROR")
            finally:
                connected = self._is_connected()
                headline = stats.headline() if stats is not None else "未产生统计"
                summary = report.summary() if report is not None else "异常结束"
                done = stats.cycles_done if stats is not None else 0
                planned = stats.cycles_planned if stats is not None else cycles
                self._update_stats(headline, current=done, total=planned)
                self.log(f"WiFi 连断稳定性: {summary}", "INFO")

                def finish() -> None:
                    if gen != self._run_gen:
                        return
                    self._close_log_file()
                    self._stop.set()
                    self._thread = None
                    self._set_running_ui(False)
                    end = getattr(self.parent, "end_wifi_stability_session", None)
                    if callable(end):
                        end(connected=connected)

                try:
                    self.parent.run_on_ui(finish)
                except Exception:
                    finish()

        self._thread = threading.Thread(
            target=worker, daemon=True, name="WifiStabilityTest"
        )
        self._thread.start()

    def _on_cycle_done(self, stats) -> None:
        """每轮结束刷新进度（由核心逻辑回调）。"""
        self._update_stats(
            stats.headline(),
            current=stats.cycles_done,
            total=stats.cycles_planned,
        )
        self._sync_conn_bar(self._is_connected(), stats.headline())

    def stop(self) -> None:
        """请求停止；后台当前 connect/disconnect 返回后才会退出。"""
        if not self.running and self._stop.is_set():
            return
        self._stop.set()
        self._append("已请求停止，等待当前轮结束…")
        self.log("WiFi 连断稳定性: 已请求停止", "INFO")

    def _is_connected(self) -> bool:
        """当前小屏/串口是否仍打开。"""
        comm = getattr(self.parent, "serial_comm", None)
        if comm is None:
            return False
        try:
            return bool(comm.is_connected())
        except Exception:
            return False

    def _do_connect(
        self, ip: str, password: str, port: int, timeout: float
    ) -> tuple[bool, str]:
        """后台：connect_wifi，并挂起 UI 看门狗。"""
        parent = self.parent
        self._sync_conn_bar(False, f"连接中… {ip}:{port}")
        wd = getattr(parent, "_ui_watchdog", None)
        if wd is not None:
            try:
                parent.run_on_ui(lambda: wd.suspend_for(float(timeout) + 6.0))
            except Exception:
                pass
        comm = parent.serial_comm
        ok, msg = comm.connect_wifi(ip, password, port=port, timeout=timeout)
        self._sync_conn_bar(bool(ok), msg if ok else f"连接失败: {msg}")
        return ok, msg

    def _do_disconnect(self) -> tuple[bool, str]:
        """后台：直接 disconnect，不走顶部「断开」按钮。"""
        self._sync_conn_bar(False, "断开中…（WiFi 连断测试）")
        comm = self.parent.serial_comm
        ok, msg = comm.disconnect()
        self._sync_conn_bar(False, f"已断开: {msg}" if ok else f"断开: {msg}")
        return ok, msg

    def _do_send(self, cmd):
        """同步发探测指令，避开 UI 发令队列。"""
        comm = self.parent.serial_comm
        return comm.send_command(cmd, max_retries=2)

    def _sync_conn_bar(self, connected: bool, message: str) -> None:
        """测试中刷新连接栏文案，按钮保持禁用。"""
        sync = getattr(self.parent, "sync_wifi_stability_conn_bar", None)
        if not callable(sync):
            return

        def apply() -> None:
            sync(connected=connected, message=message)

        try:
            self.parent.run_on_ui(apply)
        except Exception:
            pass
