"""主窗口：整机测试工具的壳——连接、发令队列、收包分发，并装配各功能页。

本文件是最大的 UI 模块，负责总线而不是单个测试项：

- 顶部：串口 / 小屏 gRPC 连接栏，解锁、急停、缓停、回零，软限位、安全模式、丢包监控、自动解锁
- 日志页、主控测试页（组帧/CRC/批量发送）在 __init__ 立刻创建
- 其余页经 ``init_test_modules`` 分帧惰性创建（外设、单板、实时指令、机器、
  OTA、控制台、效率、生产测试、芯片类型、专项测试、点检测试）；步骤之间让出约一帧
- 「换刀专项测试」「WiFi连断稳定性」「分中Z压测」以及顶层「点检测试」首次切换时再构建（启动时不预加载）
- 发令：``_send_command_async`` → 快/慢双队列 → ``send_command`` →
  ``SerialCommunication``；急停/``?`` 走快车道
- 收包：实时读线程抽 ``<Ready|…>`` 写入 ``machstate``，再转给产测 / 自动化
- 后台改 UI 必须 ``run_on_ui`` 或 Signal；看门狗检测主线程卡死

点动、Gcode 逐行在本文件控制台子页。
各专项业务页见 ``ui/modules/``。
"""
from __future__ import annotations

import os
import queue
import re
import threading
import time
from collections import deque

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox as QtComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLayout,
    QLineEdit as QtLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from ui.qt_widget_shims import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QProgressBar,
    QSplitter,
    QtBooleanVar,
    QtDoubleVar,
    QtStringVar,
)

from utils.crc_utils import calculate_crc
from utils.grbl_errors import (
    enrich_grbl_error_lines,
    format_grbl_error_table_text,
    get_grbl_error_explanation,
    iter_grbl_error_table,
    response_hex_contains_grbl_error,
)

from core.serial_communication import SerialCommunication
from core.grpc_screen_bridge import grpc_link_lost_is_transient
from core.cnc4_protocol import (
    main_ctrl_message_id_brief,
    main_ctrl_frame_error_string_for_test_result,
    format_cnc4_status_full,
    format_non_fefe_as_ascii,
    format_hex_payload_as_section34,
    strip_cnc_status_reports_from_rx,
)
from core.cnc4_alarm_status import (
    alarm_code_display,
    alarm_code_from_status,
    enrich_cnc4_alarm_lines,
    explain_cnc4_alarm_status_payload,
    format_alarm_code_table_text,
    is_soft_estop_alarm,
    iter_alarm_code_table,
    iter_status_word_table,
    should_auto_unlock_on_status,
)
from core.tool_data_format import format_tool_data_from_rx, format_tool_data_response
from core.ota_upgrade import serial_data_is_ota_active_report
from core.ui_watchdog import UIWatchdog
from config.config import (
    COMMON_COMMANDS,
    DEFAULT_BAUDRATE,
    DEFAULT_DATA_BITS,
    DEFAULT_WIFI_SCREEN_PORT,
    MESSAGE_TYPE_QUEUE,
    MESSAGE_TYPE_REALTIME,
)
from config.config_manager import ConfigManager
from core.wifi_wire import (
    command_to_wifi_wire,
    format_wifi_monitor_log,
    format_wifi_response_text,
    format_wifi_wire_log,
    wifi_response_decode_candidates,
)
from ui.qt_style import (
    FONT_STATUS,
    PAD_PAGE,
    ElideLabel,
    apply_theme,
    status_badge_qss,
    apply_compact_layout,
    compact_group_grid,
    make_scroll_text,
    mono_font,
    scroll_text_to_end,
    scroll_text_view,
    test_result_timestamp_line,
    tune_form_control,
    tune_push_button,
    ui_font,
)
from utils.gcode_explanation import (
    GCODE_EDITOR_CHUNK_LINES,
    GCODE_EDITOR_LARGE_THRESHOLD,
    build_gcode_explanation_text,
    gcode_format_hms,
)
def _widget_alive(w) -> bool:
    """检查 Qt 控件对象是否仍有效，避免已销毁控件被后台回调访问。"""
    if w is None:
        return False
    try:
        from shiboken6 import isValid

        return isValid(w)
    except RuntimeError:
        return False


WIFI_IP_HISTORY_MAX = 20

# 未 show 时 frameGeometry 往往等于客户区，用 Windows 典型边框兜底（与 Qt 警告里的 9+9 / 38+9 一致）
_WINDOW_FRAME_W = 18
_WINDOW_FRAME_H = 47
_WINDOW_MIN_W = 640
_WINDOW_MIN_H = 480


def parse_window_geometry(geo, default: tuple[int, int] = (1200, 800)) -> tuple[int, int]:
    """解析 ``1200x800`` 这类窗口尺寸，失败时返回 default。"""
    try:
        w_s, h_s = str(geo).lower().split("x", 1)
        w, h = int(w_s), int(h_s)
        if w > 0 and h > 0:
            return w, h
    except (ValueError, AttributeError, TypeError):
        pass
    return default


def logical_available_size(
    avail_w: int,
    avail_h: int,
    *,
    physical_w: int,
    physical_h: int,
    dpr: float,
) -> tuple[int, int]:
    """把屏幕可用区换算成 QWidget 用的逻辑像素。

    Qt6 的 ``QScreen.availableGeometry()`` 在 Windows 上常是物理像素，
    而 ``QWidget.resize()`` 用逻辑像素；直接混用会把窗口设得比屏幕还高。
    """
    del physical_h
    dpr = float(dpr or 1.0)
    if dpr > 1.01 and abs(int(avail_w) - int(physical_w)) <= 32:
        return int(round(avail_w / dpr)), int(round(avail_h / dpr))
    return int(avail_w), int(avail_h)


def clamp_window_client_size(
    width: int,
    height: int,
    avail_w: int,
    avail_h: int,
    *,
    frame_w: int = _WINDOW_FRAME_W,
    frame_h: int = _WINDOW_FRAME_H,
    min_w: int = _WINDOW_MIN_W,
    min_h: int = _WINDOW_MIN_H,
) -> tuple[int, int]:
    """把客户区限制在「可用工作区减去窗口边框」内，避免 Win32 setGeometry 失败。"""
    max_w = max(1, int(avail_w) - int(frame_w))
    max_h = max(1, int(avail_h) - int(frame_h))
    min_w = min(max(1, int(min_w)), max_w)
    min_h = min(max(1, int(min_h)), max_h)
    w = min(max(int(width), min_w), max_w)
    h = min(max(int(height), min_h), max_h)
    return w, h


def merge_wifi_ip_history(
    history,
    current: str,
    *,
    max_items: int = WIFI_IP_HISTORY_MAX,
) -> list[str]:
    """把当前 IP 放到最前，去重并限制条数，供下拉选择。"""
    seen: set[str] = set()
    out: list[str] = []
    for item in (current, *(history or ())):
        ip = str(item or "").strip()
        if not ip or ip in seen:
            continue
        seen.add(ip)
        out.append(ip)
        if len(out) >= max_items:
            break
    return out


def _plain_text_line_count(text_widget: QPlainTextEdit) -> int:
    """安全读取多行文本控件的行数，控件已销毁时返回 0。"""
    try:
        return text_widget.document().blockCount()
    except RuntimeError:
        return 0


def _unlock_frame_bytes() -> bytes:
    """从通用命令配置中解析固定解锁帧字节。"""
    return bytes(int(b, 16) for b in COMMON_COMMANDS["解锁"].split())


def _payload_is_printable_ascii(payload: bytes) -> bool:
    """状态上报等文本流载荷：可打印 ASCII 时不应按队列协议解释首字节为错误码。"""
    if not payload:
        return False
    try:
        s = payload.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return bool(s) and all(32 <= ord(c) <= 126 or c in "\r\n\t" for c in s)


def _try_parse_raw_hex_protocol_frame(command) -> bytes | None:
    """若整段为已封装的 FE FE … FA 十六进制帧，返回原始字节；否则 None（交给 send_command 按载荷再封装）。"""
    if not isinstance(command, str):
        return None
    compact = "".join(command.strip().split())
    if len(compact) < 18 or len(compact) % 2:  # 至少 9 字节 = 18 个 hex 字符
        return None
    if not re.fullmatch(r"[0-9A-Fa-f]+", compact):
        return None
    try:
        raw = bytes.fromhex(compact)
    except ValueError:
        return None
    if len(raw) < 9 or raw[0:2] != b"\xFE\xFE" or raw[-1] != 0xFA:
        return None
    return raw


def _raw_frame_with_sequence_byte(frame: bytes, seq: int) -> bytes:
    """将 FE FE … FA 完整帧的第 4 字节（序号）改为 seq，并按协议重算 CRC（与主控组帧一致）。"""
    if len(frame) < 9 or frame[0:2] != b"\xFE\xFE" or frame[-1] != 0xFA:
        return frame
    plen = frame[4]
    if len(frame) != 8 + plen:
        return frame
    buf = bytearray(frame)
    buf[3] = seq & 0xFF
    prefix = bytes(buf[: 5 + plen])
    crc = calculate_crc(prefix)
    buf[5 + plen] = (crc >> 8) & 0xFF
    buf[5 + plen + 1] = crc & 0xFF
    return bytes(buf)


# 控制台「执行GCODE」：行间发送间隔；全部行发出后再等待一段时间再置「完成」（设备运动常滞后于上位机）
GCODE_EXEC_LINE_DELAY_SEC = 0.5
GCODE_EXEC_FINISH_SETTLE_SEC = 3.0
# error:9（小屏急停/未解锁）不中止发送，按该间隔重试当前行
GCODE_LOCK_RETRY_SEC = 0.3


def _append_grbl_line_terminator_if_needed(line: str) -> str:
    """Grbl 侧常按「一行」解析；队列载荷末尾若无 \\n/\\r，部分固件会误解析并报 error:1（Letter expected）。"""
    if not line:
        return line
    if line.endswith("\n") or line.endswith("\r"):
        return line
    return line + "\n"


def _encode_main_ctrl_payload_bytes(payload: str | bytes, message_type: str) -> bytes:
    """主控载荷字节：实时消息须 Latin-1（0xE4/0xE5/0x85 等），否则 UTF-8 会编成多字节（如 C3 A4）。"""
    if isinstance(payload, bytes):
        return payload
    if message_type == "实时消息":
        return payload.encode("latin-1")
    return payload.encode("utf-8")


def _is_status_poll_payload(command) -> bool:
    """``?`` / ``0x3F`` 状态查询：响应本身就是尖括号状态行。"""
    if isinstance(command, (bytes, bytearray)):
        return bytes(command).strip(b"\r\n") in (b"?", b"\x3f")
    if isinstance(command, str):
        return command.strip() in ("?", "0x3F", "0x3f", "3F", "3f")
    return False


def _is_realtime_control_command(command) -> bool:
    """单字节实时控制（0x04 消息），不进队列。"""
    if isinstance(command, bytes):
        return len(command) == 1
    if isinstance(command, str):
        if command in (chr(0x85), chr(0x18), chr(0x19), chr(0xE4), chr(0xE5), chr(0xE6), "!", "~", "?"):
            return True
        if len(command) == 1:
            o = ord(command)
            return 0xC0 <= o <= 0xCF or 0xD0 <= o <= 0xD7
    return False


def _should_interrupt_pending_response(command) -> bool:
    """急停/暂停等可打断慢命令；``?`` 互抢只会取消自己的应答。"""
    return _is_realtime_control_command(command) and not _is_status_poll_payload(command)


def _exception_indicates_serial_write_access_denied(exc: BaseException) -> bool:
    """串口 WriteFile 拒绝访问：PermissionError、含「拒绝访问」的 SerialException 等。"""
    if isinstance(exc, PermissionError):
        return True
    s = str(exc)
    if "拒绝访问" in s or "Access is denied" in s:
        return True
    low = s.lower()
    if "access is denied" in low:
        return True
    if "writefile" in low and "permission" in low:
        return True
    for attr in ("__cause__", "__context__"):
        c = getattr(exc, attr, None)
        if c is not None and c is not exc:
            if _exception_indicates_serial_write_access_denied(c):
                return True
    return False


def _exception_indicates_serial_io_failure(exc: BaseException) -> bool:
    """串口读写不可恢复：拒绝访问、ClearCommError、句柄无效等（宜主动断开）。"""
    if _exception_indicates_serial_write_access_denied(exc):
        return True
    s = str(exc)
    low = s.lower()
    if "clearcommerror" in low:
        return True
    if "小屏 gRPC" in s:
        return True
    if isinstance(exc, OSError):
        winerr = getattr(exc, "winerror", None)
        if winerr in (5, 13, 22, 995):
            return True
    try:
        import serial
        if isinstance(exc, serial.SerialException):
            return True
    except ImportError:
        pass
    for attr in ("__cause__", "__context__"):
        c = getattr(exc, attr, None)
        if c is not None and c is not exc and _exception_indicates_serial_io_failure(c):
            return True
    return False


class MainWindow(QMainWindow):
    """PySide6 主窗口。"""

    _ui_dispatch = Signal()

    def _report_ui_callback_error(self, func, exc: BaseException) -> None:
        """记录 UI 回调异常，避免异常穿透 Qt 事件循环造成后续更新不稳定。"""
        if getattr(self, "_closing", False):
            return
        name = getattr(func, "__qualname__", getattr(func, "__name__", repr(func)))
        try:
            self.log(
                f"UI 回调异常 ({name}): {type(exc).__name__}: {exc}",
                level="ERROR",
            )
        except Exception:
            pass

    def _execute_ui_call(self, func, args, kwargs) -> None:
        """主线程安全执行已派发的 UI 回调，忽略控件销毁导致的 RuntimeError。"""
        label = getattr(func, "__qualname__", getattr(func, "__name__", repr(func)))
        self._ui_dispatch_running = str(label)
        try:
            if kwargs:
                func(*args, **kwargs)
            elif args:
                func(*args)
            else:
                func()
        except Exception as exc:
            self._report_ui_callback_error(func, exc)
        finally:
            self._ui_dispatch_running = ""

    def _drain_ui_dispatch_queue(self) -> None:
        """主线程：按时间片处理积压的 run_on_ui，避免一批回调堵死心跳。"""
        max_per_tick = 16
        budget_sec = 0.012
        started = time.monotonic()
        processed = 0
        wd = getattr(self, "_ui_watchdog", None)
        while processed < max_per_tick:
            with self._ui_dispatch_lock:
                if self._closing or not self._ui_dispatch_queue:
                    break
                func, args, kwargs = self._ui_dispatch_queue.popleft()
            if wd is not None:
                wd.notify_activity()
            self._execute_ui_call(func, args, kwargs)
            processed += 1
            if time.monotonic() - started >= budget_sec:
                break

        reschedule = False
        with self._ui_dispatch_lock:
            if self._closing:
                self._ui_dispatch_queue.clear()
                self._ui_dispatch_armed = False
            elif self._ui_dispatch_queue:
                # 当前批次只处理固定数量/时限；显式再次唤醒，否则后续
                # 回调会一直留在队列里，表现为界面“突然不再更新”。
                reschedule = True
            else:
                self._ui_dispatch_armed = False
        if reschedule:
            try:
                self._ui_dispatch.emit()
            except RuntimeError:
                with self._ui_dispatch_lock:
                    self._ui_dispatch_armed = False
                    self._ui_dispatch_queue.clear()

    def run_on_ui(self, func, *args, **kwargs):
        """在主线程立即执行回调，或从后台线程排队回到 UI 线程执行。"""
        if getattr(self, "_closing", False):
            return None
        if threading.current_thread() is threading.main_thread():
            try:
                if kwargs:
                    return func(*args, **kwargs)
                return func(*args) if args else func()
            except Exception as exc:
                self._report_ui_callback_error(func, exc)
                return None
        with self._ui_dispatch_lock:
            self._ui_dispatch_queue.append((func, args, kwargs))
            if not self._ui_dispatch_armed:
                self._ui_dispatch_armed = True
                try:
                    self._ui_dispatch.emit()
                except RuntimeError:
                    # 窗口已销毁时后台线程仍可能回调（如 WifiConnect 收尾）
                    self._ui_dispatch_armed = False
                    self._ui_dispatch_queue.clear()
        return None

    def schedule_ui(self, ms, func, *args, **kwargs):
        """在主线程注册 QTimer；后台线程调用时经 QueuedConnection 转发。"""
        def _install():
            """主线程创建并启动一次性 QTimer，供后台线程安全调度 UI 回调。"""
            timer = QTimer(self)
            timer.setSingleShot(True)
            tid = id(timer)
            self._ui_timers = getattr(self, "_ui_timers", {})
            self._ui_timers[tid] = timer

            def wrapped():
                """执行定时回调并释放对应 QTimer 引用。"""
                self._ui_timers.pop(tid, None)
                try:
                    if kwargs:
                        func(*args, **kwargs)
                    elif args:
                        func(*args)
                    else:
                        func()
                except Exception as exc:
                    self._report_ui_callback_error(func, exc)

            timer.timeout.connect(wrapped)
            timer.start(int(ms))
            return tid

        if threading.current_thread() is threading.main_thread():
            return _install()
        self.run_on_ui(_install)
        return None

    def cancel_scheduled_ui(self, timer_id) -> None:
        """取消通过 schedule_ui 注册的定时器，后台线程会转回 UI 线程处理。"""
        def _cancel() -> None:
            """主线程停止并删除指定 UI 定时器。"""
            t = getattr(self, "_ui_timers", {}).pop(timer_id, None)
            if t:
                t.stop()
                t.deleteLater()

        if threading.current_thread() is threading.main_thread():
            _cancel()
        else:
            self.run_on_ui(_cancel)

    def after(self, ms, func, *args):
        """兼容原 Tk ``after`` 调用。"""
        return self.schedule_ui(ms, func, *args)

    def closeEvent(self, event: QCloseEvent) -> None:
        """处理 Qt 窗口关闭事件并触发统一清理。"""
        self.on_close()
        event.accept()

    def __init__(self):
        """初始化主窗口、配置、串口通信、后台队列和各功能标签页。"""
        super().__init__()
        self._ui_dispatch_queue: deque[tuple] = deque()
        self._ui_dispatch_lock = threading.Lock()
        self._ui_dispatch_armed = False
        self._ui_dispatch_running = ""
        self._closing = False
        self._ui_dispatch.connect(self._drain_ui_dispatch_queue, Qt.ConnectionType.QueuedConnection)
        # 初始化配置管理器
        self.config_manager = ConfigManager()
        
        # 获取UI配置
        ui_config = self.config_manager.get_ui_config()
        self.setWindowTitle(ui_config.get("window_title", "串口工具"))
        self._startup_client_size = parse_window_geometry(
            ui_config.get("window_geometry", "1200x800")
        )
        
        # 设置窗口图标（如果有）
        try:
            icon_path = os.path.join(os.path.dirname(__file__), "..", "icon.ico")
            if os.path.exists(icon_path):
                self.setWindowIcon(QIcon(icon_path))
        except Exception:
            pass
        
                
        # 主题相关
        self.current_theme = ui_config.get("theme", "light")
        self.theme_config = self.config_manager.get_theme_config(self.current_theme)
        self.setup_theme()
        
        # 绑定窗口大小变化事件
                
        # 绑定窗口关闭事件
                
        # 绑定快捷键
        self.bind_shortcuts()
        
        # 初始化串口通信
        self.serial_comm = SerialCommunication()
        # 设置日志回调函数
        self.serial_comm.set_log_callback(self.log)
        self.serial_comm.set_periodic_status_filter_callback(
            lambda: self._periodic_status_filter_enabled_cached
        )
        self.serial_comm.set_io_failure_callback(self._on_serial_comm_io_failure)
        self.serial_comm.set_link_lost_callback(self._on_grpc_link_lost)
        self._serial_io_disconnect_pending = False
        
        # 日志队列，用于异步处理日志更新
        self.log_queue = queue.Queue(maxsize=8000)
        self.log_max_length = 1000
        self.original_log_content: list[tuple[str, str]] = []
        self._log_content_lock = threading.Lock()
        self._log_thread_stop = threading.Event()
        self._log_ui_lock = threading.Lock()
        self._log_ui_pending: list[tuple[str, str]] = []
        self._log_ui_flush_scheduled = False
        self._log_ui_max_pending = 500
        # 后台线程只能读取这些普通 Python 缓存，不能直接读取 Qt 变量。
        self._log_realtime_refresh_cached = False
        self._log_realtime_save_enabled_cached = False
        # 周期性上报日志策略：后台线程仅读取这些普通 Python 缓存，避免跨线程访问 Qt 控件。
        self._periodic_report_filter_enabled_cached = True
        self._periodic_report_interval_cached = 1.0
        self._periodic_status_filter_enabled_cached = True
        # 日志批处理参数
        self.log_batch_size = 20  # 每批处理的日志数量
        self.log_batch_interval = 0.05  # 批处理间隔（秒）
        # 启动日志处理线程
        self.log_thread = threading.Thread(
            target=self._process_log_queue,
            daemon=True,
            name="GuiLogWorker",
        )
        self.log_thread.start()

        # 日志页「实时监控」后台读串口（与 send_command 共用 port_lock）
        self._serial_realtime_stop = threading.Event()
        self._serial_realtime_stop.set()
        self._serial_realtime_thread = None
        self._serial_realtime_thread_lock = threading.Lock()
        self._serial_realtime_restart_requested = False
        # gRPC/串口自发上报门控：无主动发令时只排空缓冲，不写 MONITOR / 重解析
        self._rx_interest_lock = threading.Lock()
        self._rx_interest = 0
        self._rx_interest_until = 0.0
        self._RX_INTEREST_GRACE_SEC = 1.75
        self._RX_MONITOR_POLL_BUSY_SEC = 0.05
        self._RX_MONITOR_POLL_IDLE_SEC = 0.25
        self.serial_comm.set_rx_interest_callbacks(
            self.acquire_rx_interest, self.release_rx_interest
        )

        # 实时日志保存：项目根目录 log/，每满 50 行追加写入 txt
        self._project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        self._log_realtime_save_dir = os.path.join(self._project_root, "log")
        self._log_realtime_save_lock = threading.Lock()
        self._log_realtime_save_pending: list[str] = []
        self._log_realtime_save_path: str | None = None
        self._log_realtime_save_batch = 50
        # 滚动日志清理放到首屏之后，避免启动时扫盘阻塞
        self.schedule_ui(1500, self._prune_startup_logs)

        self._gcode_stop_event = threading.Event()
        # send_command 含串口读写在 GCODE 工作线程与 UI 线程均可能调用，必须互斥；RLock 允许序号错误时递归重发
        self._send_command_lock = threading.RLock()
        # 串口快/慢车道：点动/?/实时优先，避免 $H 等长命令堵住快路径
        self._serial_cmd_queue: queue.Queue = queue.Queue(maxsize=200)  # 慢车道
        self._serial_cmd_queue_fast: queue.Queue = queue.Queue(maxsize=100)  # 快车道
        self._serial_cmd_stop = threading.Event()
        self._status_poll_queued = False
        self._status_poll_lock = threading.Lock()
        self._serial_cmd_thread = threading.Thread(
            target=self._serial_command_worker_loop,
            daemon=True,
            name="SerialCommandWorker",
        )
        self._serial_cmd_thread.start()
        self._serial_connect_in_progress = False
        self._port_refresh_in_progress = False
        self._wifi_connect_in_progress = False
        self._wifi_stability_hold = False
        self._wifi_auto_reconnect_tries = 0
        self._wifi_auto_reconnect_gen = 0
        self._wifi_reconnect_after_disconnect = False
        # send_command 失败时写入说明字符串，成功则为 None（供 GCODE 等中止判断）
        self._last_send_command_failure = None
        # 最近一次已通过协议封装、即将写入串口的完整帧（供稳定性测试日志等）
        self._last_send_command_frame_bytes: bytes | None = None
        # 中央布局
        self._central = QWidget()
        self.setCentralWidget(self._central)
        self._central_layout = QVBoxLayout(self._central)
        self._central_layout.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])
        self._central_layout.setSpacing(4)
        # 主控页等会把 minimumSizeHint 顶到约 989，125% 缩放下连标题栏会超出工作区
        self._central_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        mw_layout = self.layout()
        if mw_layout is not None:
            mw_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

        top_frame = QWidget(self._central)
        self._top_toolbar_frame = top_frame
        top_col = QVBoxLayout(top_frame)
        # 左右边距由中央布局统一提供，避免与连接条双重缩进
        top_col.setContentsMargins(0, 2, 0, 2)
        top_col.setSpacing(4)
        top_row = QHBoxLayout()
        top_row.setSpacing(4)
        top_col.addLayout(top_row)

        top_row.addWidget(QLabel(top_frame, text="设置刀号"))
        top_row.addWidget(QLabel(top_frame, text="$200="))
        self._top_tool_no_var = QtStringVar(value="0")
        self._top_tool_no_edit = QLineEdit(
            top_frame, textvariable=self._top_tool_no_var, width=4
        )
        tune_form_control(self._top_tool_no_edit, chars=3, fixed=True)
        self._top_tool_no_edit.setToolTip("设置当前刀号（发送 $200=N）")
        self._top_tool_no_edit.returnPressed.connect(self._set_top_tool_number)
        top_row.addWidget(self._top_tool_no_edit)
        top_row.addWidget(
            QPushButton(top_frame, text="设置", command=self._set_top_tool_number, toolbar=True)
        )
        top_row.addWidget(
            QPushButton(top_frame, text="还刀 T0", command=self._return_top_tool, toolbar=True)
        )
        top_row.addSpacing(12)

        self._top_cmd_var = QtStringVar(value="")
        self._top_cmd_edit = QLineEdit(top_frame, textvariable=self._top_cmd_var, width=28)
        self._top_cmd_edit.setPlaceholderText("输入指令")
        tune_form_control(self._top_cmd_edit, chars=12, max_chars=64)
        self._top_cmd_edit.returnPressed.connect(self._send_top_toolbar_command)
        top_row.addWidget(self._top_cmd_edit)
        top_row.addWidget(
            QPushButton(top_frame, text="发送", command=self._send_top_toolbar_command, toolbar=True)
        )
        top_row.addSpacing(12)
        top_row.addStretch(1)

        self.unlock_status_var = QtStringVar("")
        self.estop_status_var = QtStringVar("")
        _unlock_lbl = QLabel(top_frame, textvariable=self.unlock_status_var, font=FONT_STATUS)
        _unlock_lbl.setWordWrap(False)
        _unlock_lbl.setObjectName("statusOk")
        top_row.addWidget(_unlock_lbl)
        _estop_lbl = QLabel(top_frame, textvariable=self.estop_status_var, font=FONT_STATUS)
        _estop_lbl.setWordWrap(False)
        _estop_lbl.setObjectName("statusDanger")
        top_row.addWidget(_estop_lbl)
        top_row.addSpacing(8)

        for label, handler in (
            ("解锁", self.unlock_machine),
            ("急停", self.send_main_control_emergency_stop),
            ("缓停", self.send_main_control_soft_stop),
            ("回零", lambda: self._send_command_async("$H")),
        ):
            btn = QPushButton(top_frame, text=label, command=handler, toolbar=True)
            if label == "缓停":
                btn.setToolTip("实时 0x19：缓停，不报警")
            top_row.addWidget(btn)

        # 开关和实时倍率单独一行，避免和急停挤在同一行里把文字裁掉。
        status_row = QHBoxLayout()
        status_row.setSpacing(4)
        self._toolbar_status_row = status_row
        top_col.addLayout(status_row)

        self._soft_limit_on = False
        self._soft_limit_btn = QPushButton(
            top_frame, text="软限位:—", command=self._toggle_soft_limit, toolbar=True
        )
        self._soft_limit_btn.setToolTip(
            "显示固件 $20（启用软限位）真实状态；点击切换并下发 $20=0/1"
        )
        status_row.addWidget(self._soft_limit_btn)

        self._safety_mode_on = False
        self._safety_btn = QPushButton(
            top_frame, text="安全模式:—", command=self._toggle_safety_mode, toolbar=True
        )
        self._safety_btn.setToolTip(
            "显示固件 $49（$$ 安全门防护）真实状态；点击切换并下发 $49=0/1"
        )
        status_row.addWidget(self._safety_btn)

        self._pl_monitor = None
        self._pl_monitor_btn = QPushButton(
            top_frame, text="丢包率:关", command=self._toggle_packet_loss_monitor, toolbar=True
        )
        self._pl_monitor_btn.setToolTip(
            "开启后每 30 秒查询 $PL 并写入主日志；关闭时生成汇总文件到 log/"
        )
        status_row.addWidget(self._pl_monitor_btn)

        self._auto_unlock_enabled = bool(self.config_manager.get("ui.auto_unlock", True))
        self._auto_unlock_last_mono = 0.0
        self._auto_unlock_btn = QPushButton(
            top_frame,
            text=self._auto_unlock_toggle_label(),
            command=self._toggle_auto_unlock,
            toolbar=True,
        )
        self._auto_unlock_btn.setToolTip(
            "开启后，小屏软急停锁存（Alarm:0/3，含硬急停松开后的 10→0）时自动发送解锁"
        )
        status_row.addWidget(self._auto_unlock_btn)
        status_row.addStretch(1)

        # 连接配置常驻顶部（原「串口配置」页），置于指令栏之上
        self.create_connection_bar()

        self._central_layout.addWidget(top_frame)

        self.notebook = QTabWidget(self._central)
        self.notebook.setDocumentMode(True)
        self.notebook.setMovable(False)
        self.notebook.setElideMode(Qt.TextElideMode.ElideRight)
        self._active_main_tab_name = ""
        self.notebook.currentChanged.connect(self._on_main_tab_changed)
        self._central_layout.addWidget(self.notebook, 1)
        
        # 创建日志标签页
        self.create_log_tab()
        
        self.create_main_control_test_tab()
        
        # 外设/OTA/生产测试等：等首帧绘出后再分帧构建，避免窗口出现后立刻卡死
        self.schedule_ui(50, self.init_test_modules)
        
        self.load_config()
        
        # 创建菜单栏
        menubar = self.menuBar()
        tool_menu = menubar.addMenu("工具")
        self._populate_tool_shortcut_menu(tool_menu)
        tool_menu.addSeparator()
        tool_menu.addAction("退出", self.close)

        self._setup_tool_context_menu()
        
        # 创建状态栏
        self.status_var = QtStringVar("未连接")
        self.status_bar = self.statusBar()
        self.status_bar.showMessage("未连接")
        try:
            self.status_bar.setSizeGripEnabled(False)
        except Exception:
            pass
        
        # 主线程心跳：须在事件循环运行后启动；延后 + 加长 grace，避免首屏 layout 误报
        self.schedule_ui(3000, self._start_ui_watchdog)

        # 自动连接串口（延后，避免阻塞 __init__ 导致首帧前长时间无心跳）
        self.schedule_ui(500, self.auto_connect_serial)

        # 控件都建完后再套尺寸：此时才知道 sizeHint，也能压住布局把窗口顶出屏幕
        self._apply_startup_geometry(*self._startup_client_size)

    def _window_frame_extra(self) -> tuple[int, int]:
        """客户区外的边框宽高；show 前 frameGeometry 不可靠时用典型值。"""
        extra_w = self.frameGeometry().width() - self.width()
        extra_h = self.frameGeometry().height() - self.height()
        if extra_w <= 0:
            extra_w = _WINDOW_FRAME_W
        if extra_h <= 0:
            extra_h = _WINDOW_FRAME_H
        return extra_w, extra_h

    def _screen_logical_available(self) -> tuple[int, int]:
        """当前屏可用工作区（逻辑像素），供 resize / setMinimumSize 使用。"""
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return 1200, 800
        avail = screen.availableGeometry()
        phys = screen.size()
        return logical_available_size(
            avail.width(),
            avail.height(),
            physical_w=phys.width(),
            physical_h=phys.height(),
            dpr=float(screen.devicePixelRatio() or 1.0),
        )

    def _cap_window_minimum_to_screen(self) -> None:
        """把窗口最小尺寸压在可用工作区内，避免 Win32 mintrack 高于屏幕。"""
        avail_w, avail_h = self._screen_logical_available()
        frame_w, frame_h = self._window_frame_extra()
        max_w = max(1, avail_w - frame_w)
        max_h = max(1, avail_h - frame_h)
        min_w = min(_WINDOW_MIN_W, max_w)
        min_h = min(_WINDOW_MIN_H, max_h)
        current = self.minimumSize()
        if current.width() != min_w or current.height() != min_h:
            self.setMinimumSize(min_w, min_h)

    def _apply_startup_geometry(self, width: int, height: int) -> None:
        """按配置设置窗口大小，并限制在当前屏可用工作区内。"""
        self._cap_window_minimum_to_screen()
        avail_w, avail_h = self._screen_logical_available()
        frame_w, frame_h = self._window_frame_extra()
        w, h = clamp_window_client_size(
            width,
            height,
            avail_w,
            avail_h,
            frame_w=frame_w,
            frame_h=frame_h,
        )
        self.resize(w, h)

    def show(self):
        """首次显示前再裁一次：布局可能在 show 时把最小高度顶回 989。"""
        if not getattr(self, "_startup_geometry_on_show", False):
            self._startup_geometry_on_show = True
            desired = getattr(self, "_startup_client_size", None)
            if desired is None:
                desired = (self.width(), self.height())
            self._apply_startup_geometry(*desired)
        else:
            self._cap_window_minimum_to_screen()
        super().show()

    def _prune_startup_logs(self) -> None:
        """启动后清理过多滚动日志（同类只留最近 3 份）。"""
        try:
            from utils.log_retention import prune_rotating_logs

            prune_rotating_logs(self._log_realtime_save_dir, keep=3)
        except Exception:
            pass

    def _start_ui_watchdog(self) -> None:
        """在 UI 事件循环稳定后启动主线程看门狗。"""
        if getattr(self, "_ui_watchdog", None) is not None:
            return
        self._ui_watchdog = UIWatchdog(
            widget=self,
            stall_seconds=18.0,
            startup_grace_seconds=60.0,
            min_pulses_before_stall_check=25,
        )

    def _apply_serial_disconnected_ui(self, log_message: str) -> None:
        """主线程：串口断开后的统一 UI 与伴生逻辑。"""
        self._stop_serial_realtime_log()
        if hasattr(self, "connect_button"):
            self.connect_button.setText("连接")
        if hasattr(self, "status_var"):
            self.status_bar.showMessage("未连接")
        self.log(log_message)
        self._last_machine_status_rows_key = None
        self._last_machine_status_parsed = None
        self._last_status_rx_line = None
        self._last_status_rx_mono = 0.0
        self._last_periodic_status_badge = None
        self._apply_periodic_status_badge("周期: —", "off")
        self._reset_rate_override_toolbar()
        if not getattr(self, "_wifi_stability_hold", False):
            self._halt_production_test_for_serial_disconnect()
            self._halt_auto_test_runner_for_serial_disconnect()
            self._halt_z_centering_stress_for_serial_disconnect()
            self._stop_console_pause_resume_cycle()
        self._refresh_screen_file_transfer_state()
        self._maybe_schedule_wifi_auto_reconnect()

    def _cancel_wifi_auto_reconnect(self) -> None:
        """取消待执行的 gRPC 自动重连（用户手动断开或关窗）。"""
        self._wifi_reconnect_after_disconnect = False
        self._wifi_auto_reconnect_gen = int(
            getattr(self, "_wifi_auto_reconnect_gen", 0) or 0
        ) + 1
        self._wifi_auto_reconnect_tries = 0

    def _maybe_schedule_wifi_auto_reconnect(self) -> None:
        """链路超时类断流后，安排最多两次自动重连。"""
        if not getattr(self, "_wifi_reconnect_after_disconnect", False):
            return
        self._wifi_reconnect_after_disconnect = False
        self._schedule_wifi_auto_reconnect(from_failure=False)

    def _schedule_wifi_auto_reconnect(self, *, from_failure: bool) -> None:
        """10 秒后后台重连小屏；超过 2 次则停止。"""
        if getattr(self, "_closing", False):
            return
        if getattr(self, "_wifi_stability_hold", False):
            return
        if not self._connection_mode_is_wifi():
            return
        tries = int(getattr(self, "_wifi_auto_reconnect_tries", 0) or 0)
        if tries >= 2:
            if from_failure:
                self.log("小屏 gRPC 自动重连已达上限，请手动连接", level="WARNING")
            return
        self._wifi_auto_reconnect_tries = tries + 1
        n = self._wifi_auto_reconnect_tries
        gen = int(getattr(self, "_wifi_auto_reconnect_gen", 0) or 0) + 1
        self._wifi_auto_reconnect_gen = gen
        self.log(f"小屏 gRPC 将在 10 秒后自动重连（第 {n}/2 次）")

        def _fire() -> None:
            if gen != getattr(self, "_wifi_auto_reconnect_gen", 0):
                return
            self._run_scheduled_wifi_auto_reconnect()

        self.schedule_ui(10000, _fire)

    def _run_scheduled_wifi_auto_reconnect(self) -> None:
        """定时器到期后发起一次断线重连。"""
        if getattr(self, "_closing", False):
            return
        if getattr(self, "_wifi_stability_hold", False):
            return
        if self.serial_comm.is_connected():
            return
        self._begin_wifi_connect(auto=True, reconnect=True)

    def _refresh_screen_file_transfer_state(self) -> None:
        """刷新控制台「小屏文件」页的连接态提示。"""
        module = getattr(self, "screen_file_transfer_module", None)
        if module is not None:
            try:
                module.refresh_connection_state()
                module._bind_gcode_rx_callback()
            except Exception:
                pass

    def _halt_production_test_for_serial_disconnect(self) -> None:
        """串口断开时停止生产测试并恢复状态。"""
        module = getattr(self, "production_test_module", None)
        if module is not None:
            module.halt_for_serial_disconnect()

    def _halt_auto_test_runner_for_serial_disconnect(self) -> None:
        """串口断开时停止一键自动化测试并恢复状态。"""
        for attr in ("auto_test_runner_module", "regression_test_module"):
            module = getattr(self, attr, None)
            if module is not None:
                module.halt_for_serial_disconnect()

    def _halt_z_centering_stress_for_serial_disconnect(self) -> None:
        """串口断开时停止分中Z压测。"""
        module = getattr(self, "z_centering_stress_module", None)
        if module is not None:
            module.halt_for_serial_disconnect()

    def begin_wifi_stability_session(self) -> None:
        """WiFi 连断专项开始：停实时监控、锁定连接栏，避免全局 halt 打断循环。"""
        self._cancel_wifi_auto_reconnect()
        self._wifi_stability_hold = True
        self._stop_serial_realtime_log()
        btn = getattr(self, "connect_button", None)
        if btn is not None:
            btn.setEnabled(False)
        for w in (
            getattr(self, "_conn_serial_radio", None),
            getattr(self, "_conn_wifi_radio", None),
            getattr(self, "wifi_ip_combo", None),
            getattr(self, "wifi_password_edit", None),
            getattr(self, "wifi_port_edit", None),
        ):
            if w is not None:
                w.setEnabled(False)
        if hasattr(self, "status_bar"):
            self.status_bar.showMessage("WiFi 连断稳定性测试进行中")

    def sync_wifi_stability_conn_bar(self, *, connected: bool, message: str) -> None:
        """测试循环中刷新连接按钮、状态栏和周期徽章，按钮保持禁用。"""
        if not getattr(self, "_wifi_stability_hold", False):
            return
        btn = getattr(self, "connect_button", None)
        if btn is not None:
            btn.setText("断开" if connected else "连接")
            btn.setEnabled(False)
        if hasattr(self, "status_bar"):
            self.status_bar.showMessage(message or "WiFi 连断稳定性测试进行中")
        self._sync_periodic_badge_for_link(connected)

    def end_wifi_stability_session(self, *, connected: bool) -> None:
        """WiFi 连断专项结束：解锁连接栏，按最终连接态恢复监控或断开 UI。"""
        self._wifi_stability_hold = False
        for w in (
            getattr(self, "_conn_serial_radio", None),
            getattr(self, "_conn_wifi_radio", None),
            getattr(self, "wifi_ip_combo", None),
            getattr(self, "wifi_password_edit", None),
            getattr(self, "wifi_port_edit", None),
        ):
            if w is not None:
                w.setEnabled(True)
        btn = getattr(self, "connect_button", None)
        if btn is not None:
            btn.setEnabled(True)
        if connected:
            if btn is not None:
                btn.setText("断开")
            ip = ""
            port = str(DEFAULT_WIFI_SCREEN_PORT)
            if hasattr(self, "wifi_ip_var"):
                ip = str(self.wifi_ip_var.get() or "").strip()
            if hasattr(self, "wifi_port_var"):
                port = str(self.wifi_port_var.get() or port)
            if hasattr(self, "status_bar"):
                self.status_bar.showMessage(f"已连接小屏 {ip}:{port}")
            self._save_connection_prefs()
            self._try_start_log_realtime_monitor_if_enabled()
            self._apply_periodic_status_badge("周期: 等待上报…", "off")
            self._refresh_screen_file_transfer_state()
            try:
                self._refresh_safety_mode_from_device()
            except Exception:
                pass
        else:
            self._apply_serial_disconnected_ui("WiFi 连断稳定性测试结束，当前未连接")

    def _sync_periodic_badge_for_link(self, connected: bool) -> None:
        """按实际连接态刷新右上角周期徽章；断开时清掉就绪(Ready)。"""
        if connected:
            if not getattr(self, "_last_periodic_status_badge", None):
                self._apply_periodic_status_badge("周期: 等待上报…", "off")
            return
        self._last_periodic_status_badge = None
        self._pending_periodic_status_badge = None
        self._last_machine_status_rows_key = None
        self._last_machine_status_parsed = None
        self._last_status_rx_line = None
        self._last_status_rx_mono = 0.0
        self._apply_periodic_status_badge("周期: —", "off")
        self._reset_rate_override_toolbar()

    def _on_grpc_link_lost(self, reason: str) -> None:
        """小屏 gRPC 流意外结束后，同步顶部连接栏；超时类断流稍后再连。"""
        hold = bool(getattr(self, "_wifi_stability_hold", False))
        self._wifi_reconnect_after_disconnect = (
            (not hold) and grpc_link_lost_is_transient(reason)
        )
        self._request_serial_disconnect_on_io_error(
            reason or "小屏 gRPC 已断开", "gRPC"
        )

    def _request_serial_disconnect_on_io_error(self, reason: str, source: str = "") -> None:
        """后台/串口层检测到读写失败时，回主线程主动断开（防重复触发）。"""
        if getattr(self, "_serial_io_disconnect_pending", False):
            return
        self._serial_io_disconnect_pending = True
        detail = reason if not source else f"{reason} ({source})"

        def _do() -> None:
            """主线程安排后台断开，完成后更新 UI。"""
            self._serial_io_disconnect_pending = False
            if getattr(self, "_wifi_stability_hold", False):
                connected = bool(self.serial_comm.is_connected())
                self.sync_wifi_stability_conn_bar(
                    connected=connected,
                    message=(
                        detail if connected else f"小屏 gRPC 已断开: {detail}"
                    ),
                )
                return
            if not self.serial_comm.is_connected():
                try:
                    self.serial_comm.disconnect()
                except Exception:
                    pass
                self._apply_serial_disconnected_ui(f"连接已断开: {detail}")
                return

            def on_done(success, message, _was_wifi):
                """串口异常断开完成后更新 UI 或记录失败。"""
                if success:
                    self._apply_serial_disconnected_ui(
                        f"串口异常，主动断开: {detail} — {message}"
                    )
                else:
                    self.log(f"主动断开串口失败: {message}", "ERROR")

            if not self._disconnect_serial_async(on_done, source="io-error"):
                # 已有断开进行中：仍刷新一次断开态 UI
                self._apply_serial_disconnected_ui(
                    f"串口异常，主动断开: {detail} — 断开进行中"
                )

        if threading.current_thread() is threading.main_thread():
            _do()
        else:
            self.run_on_ui(_do)

    def _on_serial_comm_io_failure(self, exc: BaseException, source: str) -> None:
        """串口通信层读写失败回调，必要时转到主线程断开连接。"""
        if _exception_indicates_serial_io_failure(exc):
            self._request_serial_disconnect_on_io_error(str(exc), source)

    def auto_connect_serial(self):
        """自动搜索并连接（串口或小屏 gRPC，取决于连接方式）。"""
        if self._connection_mode_is_wifi():
            self.auto_connect_wifi()
            return
        self._begin_serial_connect(auto=True)

    def _begin_serial_connect(
        self, *, auto: bool = False, preferred_port: str = ""
    ) -> None:
        """后台刷新串口列表并打开连接，避免启动和点击连接时阻塞 Qt 事件循环。"""
        if self._serial_connect_in_progress or self._closing:
            return
        if getattr(self, "_wifi_stability_hold", False):
            return
        if self.serial_comm.is_connected():
            return

        try:
            baudrate = int(self.baudrate_var.get())
            data_bits = int(self.data_bits_var.get())
            stop_bits = float(self.stop_bits_var.get())
            parity = self.parity_var.get()[0]
            flow_control = self.flow_control_var.get()
            timeout = float(self.timeout_var.get())
        except (TypeError, ValueError) as exc:
            if auto:
                self.log(f"自动连接串口参数无效: {exc}", level="ERROR")
            else:
                QMessageBox.critical(self, "错误", f"串口参数无效: {exc}")
            return

        self._serial_connect_in_progress = True
        button = getattr(self, "connect_button", None)
        if button is not None:
            button.setEnabled(False)
            button.setText("连接中…")

        def worker() -> None:
            """后台枚举串口并尝试打开连接。"""
            ports: list[str] = []
            port = ""
            try:
                # 点击连接 / 自动连接都先枚举刷新，再选口打开
                ports = [
                    str(p) for p in (self.serial_comm.get_available_ports() or [])
                ]
                want = (preferred_port or "").strip()
                if want and want in ports:
                    port = want
                elif ports:
                    port = ports[0]
                if not port:
                    success, message = False, "未找到可用串口"
                else:
                    success, message = self.serial_comm.connect(
                        port,
                        baudrate,
                        data_bits,
                        stop_bits,
                        parity,
                        flow_control,
                        timeout,
                    )
            except Exception as exc:
                port = (preferred_port or "").strip()
                success, message = False, str(exc)

            def finish() -> None:
                """主线程回填串口列表并更新连接结果 UI。"""
                self._serial_connect_in_progress = False
                if button is not None:
                    button.setEnabled(True)
                selected = self._apply_port_list_to_combo(ports, preferred=port)
                if ports:
                    self.log(
                        f"连接前已刷新串口：共 {len(ports)} 个 "
                        f"[{', '.join(ports)}]，选用 {selected or port or '（无）'}"
                    )
                if success:
                    self.connect_button.setText("断开")
                    self.status_bar.showMessage(f"已连接到 {port}")
                    prefix = "自动连接串口" if auto else "串口连接"
                    self.log(f"{prefix}: {message}")
                    self._save_connection_prefs()
                    self._try_start_log_realtime_monitor_if_enabled()
                    self._apply_periodic_status_badge("周期: 等待上报…", "off")
                    self._refresh_screen_file_transfer_state()
                    self._refresh_safety_mode_from_device()
                else:
                    if button is not None:
                        button.setText("连接")
                    if auto:
                        self.log(f"自动连接串口失败: {message}", level="WARNING")
                    else:
                        QMessageBox.critical(self, "错误", message)

            self.run_on_ui(finish)

        threading.Thread(
            target=worker,
            daemon=True,
            name="SerialConnect",
        ).start()

    def auto_connect_wifi(self):
        """自动连接小屏 gRPC（后台线程，不阻塞 UI）。"""
        ip = self.wifi_ip_var.get().strip()
        if not ip:
            self.log("小屏 gRPC：未填写 IP，跳过自动连接")
            return
        self._begin_wifi_connect(auto=True)

    def _begin_wifi_connect(self, *, auto: bool = False, reconnect: bool = False) -> None:
        """后台建立小屏 gRPC 连接，避免主线程阻塞触发看门狗。"""
        if self._wifi_connect_in_progress:
            return
        if getattr(self, "_wifi_stability_hold", False):
            return
        if self.serial_comm.is_connected():
            return
        ip = self.wifi_ip_var.get().strip()
        if not ip:
            if not auto:
                QMessageBox.critical(self, "错误", "请填写小屏 IP 地址")
            return
        password = self.wifi_password_var.get()
        try:
            port = int(self.wifi_port_var.get() or DEFAULT_WIFI_SCREEN_PORT)
        except ValueError:
            if not auto:
                QMessageBox.critical(self, "错误", "端口请输入有效数字")
            return
        try:
            timeout = float(self.timeout_var.get())
        except ValueError:
            timeout = 3.0

        self._wifi_connect_in_progress = True
        if hasattr(self, "connect_button") and self.connect_button is not None:
            self.connect_button.setEnabled(False)
            self.connect_button.setText("连接中…")
        wd = getattr(self, "_ui_watchdog", None)
        if wd is not None:
            wd.suspend_for(timeout + 6.0)

        def worker() -> None:
            """后台建立小屏 gRPC 连接，完成后回到 UI 线程收尾。"""
            try:
                success, message = self.serial_comm.connect_wifi(
                    ip, password, port=port, timeout=timeout, reconnect=reconnect
                )
            except Exception as e:
                success, message = False, str(e)

            def finish() -> None:
                """主线程收尾小屏 gRPC 连接结果并恢复按钮状态。"""
                self._wifi_connect_in_progress = False
                if hasattr(self, "connect_button") and self.connect_button is not None:
                    self.connect_button.setEnabled(True)
                if success:
                    self._wifi_auto_reconnect_tries = 0
                    self._wifi_reconnect_after_disconnect = False
                    self.connect_button.setText("断开")
                    self.status_bar.showMessage(f"已连接小屏 {ip}:{port}")
                    prefix = "自动重连" if reconnect else ("自动连接" if auto else "小屏 gRPC 连接")
                    self.log(f"{prefix}: {message}")
                    self._save_connection_prefs()
                    self._try_start_log_realtime_monitor_if_enabled()
                    self._apply_periodic_status_badge("周期: 等待上报…", "off")
                    self._refresh_screen_file_transfer_state()
                    self._refresh_safety_mode_from_device()
                else:
                    if hasattr(self, "connect_button"):
                        self.connect_button.setText("连接")
                    if auto:
                        self.log(f"自动连接小屏 gRPC 失败: {message}")
                    else:
                        QMessageBox.critical(self, "错误", message)
                    if reconnect:
                        self._schedule_wifi_auto_reconnect(from_failure=True)

            self.run_on_ui(finish)

        threading.Thread(target=worker, daemon=True, name="WifiConnect").start()

    def create_main_control_test_tab(self):
        """创建主控测试标签页：左操作列 / 中测试结果 / 右协议定义 三栏可拖分。"""
        main_control_tab = QWidget(self.notebook)
        self.notebook.add(main_control_tab, text="主控测试")

        root = QVBoxLayout(main_control_tab)
        apply_compact_layout(root)

        paned = QSplitter(main_control_tab, orient="horizontal")
        root.addWidget(paned, 1)

        left_pane = QWidget()
        left_pane.setMinimumWidth(340)
        left_l = QVBoxLayout(left_pane)
        apply_compact_layout(left_l, margins=(0, 0, 0, 0), spacing=4)

        config_frame = QGroupBox(left_pane, text="测试配置")
        cg = compact_group_grid(QGridLayout(config_frame))
        cg.setHorizontalSpacing(4)
        cg.setVerticalSpacing(2)
        align_l = Qt.AlignmentFlag.AlignLeft
        align_label = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        align_label_top = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop

        self.main_control_message_type_var = QtStringVar(value="队列消息")
        msg_host = QWidget(config_frame)
        msg_row = QHBoxLayout(msg_host)
        msg_row.setContentsMargins(0, 0, 0, 0)
        msg_row.setSpacing(8)
        msg_row.addWidget(
            QRadioButton(msg_host, text="队列消息", variable=self.main_control_message_type_var, value="队列消息")
        )
        msg_row.addWidget(
            QRadioButton(msg_host, text="实时消息", variable=self.main_control_message_type_var, value="实时消息")
        )

        payload_wrap, payload_text = make_scroll_text(
            config_frame, height_lines=2, mono_size=9, read_only=False
        )
        payload_text.appendPlainText("$X")
        self.main_control_payload_text = payload_text

        self.main_control_sequence_var = QtStringVar(value="0")
        queue_seq_edit = QLineEdit(config_frame, textvariable=self.main_control_sequence_var, width=3)
        tune_form_control(queue_seq_edit, chars=3, fixed=True)

        self.real_time_sequence_var = QtStringVar(value="0")
        rt_seq_edit = QLineEdit(config_frame, textvariable=self.real_time_sequence_var, width=3)
        tune_form_control(rt_seq_edit, chars=3, fixed=True)

        self.main_control_input_var = QtStringVar(value="FE FE 01 00 02 24 58 28 2F FA")
        input_entry = QLineEdit(config_frame, textvariable=self.main_control_input_var, mono_size=9)
        tune_form_control(input_entry, chars=28, max_chars=36)

        btn_send = QPushButton(config_frame, text="发送指令", command=self.send_main_control_input_command, primary=True)
        btn_crc = QPushButton(config_frame, text="CRC校验", command=self.check_input_crc, compact=True)
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(6)
        btn_row.addWidget(btn_send)
        btn_row.addWidget(btn_crc)
        btn_host = QWidget(config_frame)
        btn_host.setLayout(btn_row)

        self.main_control_send_raw_var = QtBooleanVar(value=True)
        raw_cb = QCheckBox(
            config_frame,
            text="原样发送（不自动改序号/CRC，发送后不自增序号）",
            variable=self.main_control_send_raw_var,
        )

        cg.addWidget(QLabel(config_frame, text="消息类型:"), 0, 0, align_label)
        cg.addWidget(msg_host, 0, 1, 1, 3, align_l)
        cg.addWidget(QLabel(config_frame, text="载荷数据:"), 1, 0, align_label_top)
        cg.addWidget(payload_wrap, 1, 1, 1, 3)
        cg.addWidget(QLabel(config_frame, text="队列序号:"), 2, 0, align_label)
        cg.addWidget(queue_seq_edit, 2, 1, align_l)
        cg.addWidget(QLabel(config_frame, text="实时序号:"), 2, 2, align_label)
        cg.addWidget(rt_seq_edit, 2, 3, align_l)
        cg.addWidget(QLabel(config_frame, text="输入指令:"), 3, 0, align_label)
        cg.addWidget(input_entry, 3, 1, 1, 2, align_l)
        cg.addWidget(btn_host, 3, 3, align_l)
        cg.addWidget(raw_cb, 4, 0, 1, 4, align_l)
        cg.setColumnStretch(1, 0)
        cg.setColumnStretch(2, 0)
        cg.setColumnStretch(3, 1)

        hex_send_frame = QGroupBox(left_pane, text="十六进制载荷 → 封装发送")
        hex_send_frame.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum
        )
        hex_send_outer = QVBoxLayout(hex_send_frame)
        apply_compact_layout(hex_send_outer, margins=(6, 10, 6, 6), spacing=4)
        hex_send_hint = QLabel(
            hex_send_frame,
            text="粘贴载荷十六进制后按队列消息封装 FE FE…FA；已是完整帧则原样发送。",
        )
        hex_send_hint.setWordWrap(True)
        hex_send_hint.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )
        hex_send_outer.addWidget(hex_send_hint)
        hex_send_body = QWidget(hex_send_frame)
        hex_send_outer.addWidget(hex_send_body)
        hg_send = compact_group_grid(QGridLayout(hex_send_body))
        hg_send.setVerticalSpacing(4)
        hg_send.setContentsMargins(0, 0, 0, 0)
        hg_send.setColumnStretch(1, 1)
        hg_send.addWidget(QLabel(hex_send_body, text="16进制载荷:"), 0, 0, align_label_top)
        self.main_control_hex_payload_var = QtStringVar(
            value=(
                "485754443a010801020a000000483031323630363031413030303341"
                "0000000000000000323032363037303999f3"
            )
        )
        hex_in_wrap, hex_in_edit = make_scroll_text(
            hex_send_body, height_lines=2, mono_size=9, read_only=False, fixed=True
        )
        self.main_control_hex_payload_var._bind_widget(hex_in_edit)
        hg_send.addWidget(hex_in_wrap, 0, 1)
        hg_send.addWidget(
            QPushButton(
                hex_send_body,
                text="封装发送",
                command=self.send_main_control_hex_payload,
                primary=True,
                compact=True,
            ),
            0,
            2,
            align_l,
        )
        hg_send.addWidget(QLabel(hex_send_body, text="结果:"), 1, 0, align_label_top)
        self.main_control_hex_send_result_var = QtStringVar()
        hex_out_wrap, hex_out_edit = make_scroll_text(
            hex_send_body, height_lines=2, mono_size=9, read_only=True, fixed=True
        )
        self.main_control_hex_send_result_var._bind_widget(hex_out_edit)
        hg_send.addWidget(hex_out_wrap, 1, 1, 1, 2)

        actions_frame = QGroupBox(left_pane, text="常用操作")
        ag = compact_group_grid(QGridLayout(actions_frame))
        ag.setHorizontalSpacing(6)
        ag.setVerticalSpacing(4)
        ag.setContentsMargins(6, 10, 6, 6)
        action_specs = [
            ("批量发送", self.batch_send_payloads, True),
            ("解析输入指令", self.parse_main_control_input, False),
            ("测试CRC校验", self.test_main_control_crc, False),
            ("获取机器信息", self.get_machine_info, False),
            ("机器参数查询", self.query_machine_parameters, False),
        ]
        for i, (label, handler, accent) in enumerate(action_specs):
            style = "Accent.TButton" if accent else ""
            btn = QPushButton(actions_frame, text=label, command=handler, style=style, compact=True)
            ag.addWidget(btn, i // 3, i % 3)
        ag.setColumnStretch(0, 1)
        ag.setColumnStretch(1, 1)
        ag.setColumnStretch(2, 1)

        # 操作列：分组横向填满列宽，底部留白吸收多余高度
        left_l.addWidget(config_frame)
        left_l.addWidget(hex_send_frame)
        left_l.addWidget(actions_frame)
        left_l.addStretch(1)

        # 中栏：测试结果占满整列高度（发令解析块的主要输出区）
        result_frame = QGroupBox(paned, text="测试结果")
        result_frame.setMinimumWidth(260)
        result_l = QVBoxLayout(result_frame)
        apply_compact_layout(result_l, margins=(4, 8, 4, 4), spacing=2)
        _mr, self.main_control_result_text = make_scroll_text(
            result_frame, height_lines=10, mono_size=9, pin_scroll_top=True
        )
        result_l.addWidget(_mr, 1)

        right_pane = QGroupBox(paned, text="协议定义")
        right_pane.setMinimumWidth(280)
        right_l = QVBoxLayout(right_pane)
        apply_compact_layout(right_l, margins=(4, 8, 4, 4), spacing=2)

        tree = QTreeWidget()
        tree.setHeaderLabels(["发送指令", "功能"])
        tree.setAlternatingRowColors(False)
        tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True)
        hdr = tree.header()
        hdr.setStretchLastSection(True)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setMinimumSectionSize(56)
        # 指令列太宽时，右侧「功能」在窄栏里会被截成看不懂的半句。
        tree.setColumnWidth(0, 148)
        tree.setMinimumWidth(0)
        tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        right_l.addWidget(tree, 1)

        paned.addWidget(left_pane)
        paned.addWidget(result_frame)
        paned.addWidget(right_pane)
        paned.setStretchFactor(0, 0)
        paned.setStretchFactor(1, 1)
        paned.setStretchFactor(2, 0)

        def _init_main_control_sash(retry: int = 0) -> None:
            """延迟初始化三栏宽度（操作/结果/协议），等待布局尺寸稳定。"""
            if paned.width() < 300:
                if retry < 8:
                    self.schedule_ui(100, lambda: _init_main_control_sash(retry + 1))
                return
            total = paned.width()
            left_w = min(440, max(340, int(total * 0.32)))
            right_w = min(420, max(280, int(total * 0.27)))
            paned.setSizes([left_w, max(260, total - left_w - right_w), right_w])

        self.schedule_ui(200, _init_main_control_sash)
        
        # 协议定义数据
        protocol_data = [
            ("G1 X10", "移动", ""),
            ("T+刀号", "换刀", ""),
            ("M124", "对刀", "beforeTool:换刀前刀号    nowTool：换刀后刀号"),
            ("(0x18)", "急停", "[MSG:Please unlock]"),
            ("(0x19)", "缓停，不报警", ""),
            ("$X", "解锁", "[MSG:Caution: Unlocked]"),
            ("$H", "全轴回零", ""),
            ("$HX", "X轴回零", ""),
            ("$HY", "Y轴回零", ""),
            ("$HZ", "Z轴回零", ""),
            ("$HA", "A轴回零", ""),
            ("M03 S+转速", "主轴旋转+转速", ""),
            ("M05", "主轴停止转动", ""),
            ("$J=G21G91X{移动位置}Y{移动位置}Z{移动位置}F{移动速度}", "点动(增量，单位mm)", ""),
            ("G21 G91 G1 X{增量} F{进给}", "增量直线切削 G1(受进给倍率影响)", ""),
            ("(0x85)", "点动停止", ""),
            ("G10 L20 P1 X0", "设置工件坐标x零点", "0"),
            ("G10 L20 P1 Y0", "设置工件坐标y零点", ""),
            ("G10 L20 P1 Z0", "设置工件坐标z零点", ""),
            ("G10 L2 P1 X0", "手轮x分中", ""),
            ("G10 L2 P1 Y0", "手轮y分中", ""),
            ("G10 L2 P1 Z0", "手轮z分中", ""),
            ("!(0x21)", "加工中暂停", ""),
            ("~(0x7E)", "加工暂停后开始", ""),
            ("?(0x3F)", "获取机器信息", "<Ready|MPos:-162.000,-109.500,-95.000,0.000|WPos:0.000,0.000,0.000,0.000|LD:12.22|T:1|F:30|ST:0|LFT:0|RFT:0|LW:0|RW:0|R:0|TD:0|D:0|DR:0|C:0|L:0|AF:0|H:1|SF:0|FB:0|S:3000|M:5|G:54|Bf:35,255|FS:0,0| Ln: 111>"),
            ("G53 G90 G0 Z-10\nG54 G90 G0 X0 Y0\nG54 G90 G0 Z10", "工件回零", ""),
            ("$T", "获取刀库信息", "[14:12:21.073]收←◆$210=2.000\n$211=0.000\n$212=0.000\n$213=-1.000\n$214=10.000\n$215=10.000\n$216=-1.000\n$217=20.000\n$218=20.000\n$219=-1.000\n$220=30.000\n$221=30.000\n$222=-1.000\n$223=40.000\n$224=40.000\n$225=-1.000\n$226=50.000\n$227=50.000\n$228=-1.000\n$229=60.000\n$230=60.000\n$231=-1.000\n$232=70.000\n$233=70.000\n$234=-1.000\n$235=80.000\n$236=80.000\nok"),
            ("（案例，210对应获取刀库信息的数值）$210=新坐标", "更新刀具坐标", ""),
            ("G38.2 G91 Z-50 F100", "探针使用", "[探针:x值,y值,z值,A值:是否探测成功,对刀高度]"),
            ("$200=1", "更改刀号", ""),
            ("M102(0xA2)", "空气净化风扇开启", ""),
            ("M103(0xA3)", "空气净化风扇关闭", ""),
            ("M138(0xA4)", "照明灯开启", ""),
            ("M139(0xA5)", "照明灯关闭", ""),
            ("M244(0xE7)", "修改状态灯为红色", ""),
            ("M245(0xE8)", "修改状态灯为蓝色", ""),
            ("M246(0xE9)", "修改状态灯为绿色", ""),
            ("M247(0xEA)", "主轴灯光开", ""),
            ("M248(0xEB)", "主轴灯光关", ""),
            ("M117", "刀库门开启", ""),
            ("M118", "刀库门开启关", ""),
            ("M7(0xB8)", "左喷洒1开", ""),
            ("M8(0xB9)", "右喷洒2开", ""),
            ("M9(0xBA)", "喷洒关", ""),
            ("$BS", "gcode开始", ""),
            ("$BE", "gcode结束", ""),
            ("$LE", "激光扫描结束", ""),
            (
                "$A",
                "读取全部刀信息",
                "格式：{toolData:[[刀类型,涂层,角度,刀刃直径,刀柄直径,刀肩直径,螺距,刃长,刀肩长度,刀具总长,刀刃数,刀具使用时间(min)]，…]}",
            ),
            ("$V", "获取版本号", "[version:1.0.1]"),
            (
                "$REV=id=A",
                "OTA回退到A/B分区",
                "id=0主控 1刀库 3主轴末端 4第四轴 5虎钳 6副控；例 $REV=0=A / $REV=5=B",
            ),
            (
                "$PL",
                "子模块通信丢包率",
                "[[loss_time,send,loss,prob],…] 共7路",
            ),
            ("M108(0xA8)", "主轴左风扇开启", ""),
            ("M109(0xAA)", "主轴右风扇开启", ""),
            ("M110(0xA9)", "主轴风扇关闭", ""),
            ("M200–M215", "进给倍率0%–150%步进10%", "协议载荷字节约0xC0–0xCF"),
            ("M225–M232", "主轴转速倍率50%–120%步进10%", "协议载荷字节约0xD0–0xD7"),
            ("M104(0xB0)", "前吹渣开", ""),
            ("M105(0xB1)", "中吹渣开", ""),
            ("M106(0xB2)", "后吹渣开", ""),
            ("M107(0xB3)", "吹渣关", ""),
            ("M125(0xAB)", "真空吸盘开启", ""),
            ("M126(0xAC)", "真空吸盘关闭", ""),
            ("M241(0xE4)", "虎钳松开", ""),
            ("M242(0xE5)", "虎钳加紧", ""),
            ("0xB6", "开始手轮", ""),
            ("0xB7", "关闭手轮", ""),
            ("M121", "探针上移", ""),
            ("M122", "探针下移", ""),
            ("$#", "获取工件坐标系和刀具偏移参数、探针参数", ""),
            ("$W", "重置对刀零点", ""),
            ("$RST=*", "系统参数重置", ""),
            ("M123", "重置刀库舵机零位", ""),
            ("$$", "机器参数", ""),
            ("$DBG=(ST|A|MS位)=(值)", "DEBUG：主轴温度/报警/MS位", ""),
        ]
        
        # 填充数据
        for item in protocol_data:
            node = QTreeWidgetItem(tree, [item[0], item[1]])
            tip = item[0]
            if item[1]:
                tip += "\n" + item[1]
            if len(item) > 2 and item[2]:
                tip += "\n" + item[2]
            node.setToolTip(0, tip)
            node.setToolTip(1, tip)

        def copy_selected():
            """复制协议树当前选中指令到剪贴板。"""
            try:
                items = tree.selectedItems()
                if not items:
                    return
                text = items[0].text(0) or ""
                QApplication.clipboard().setText(text)
                self.log("已复制选中的指令到剪贴板")
            except Exception as e:
                self.log(f"复制失败: {str(e)}", "ERROR")

        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        def show_menu(pos):
            """在协议树选中项上弹出右键菜单。"""
            item = tree.itemAt(pos)
            if item:
                tree.setCurrentItem(item)
                menu = QMenu(tree)
                menu.addAction("复制指令", copy_selected)
                menu.exec(tree.mapToGlobal(pos))

        tree.customContextMenuRequested.connect(show_menu)
    
    def create_connection_bar(self):
        """顶部常驻连接条：串口 / 小屏 gRPC + 连接按钮（替代原「串口配置」页）。"""
        bar = QWidget(self._central)
        self._connection_bar = bar
        root = QVBoxLayout(bar)
        root.setContentsMargins(0, 0, 0, 4)
        root.setSpacing(2)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        self.connection_mode_var = QtStringVar(value="serial")
        self._conn_serial_radio = QRadioButton(
            bar,
            text="串口",
            variable=self.connection_mode_var,
            value="serial",
            command=self._on_connection_mode_changed,
        )
        self._conn_wifi_radio = QRadioButton(
            bar,
            text="小屏 gRPC",
            variable=self.connection_mode_var,
            value="wifi",
            command=self._on_connection_mode_changed,
        )
        row.addWidget(self._conn_serial_radio)
        row.addWidget(self._conn_wifi_radio)
        row.addSpacing(8)

        # —— 小屏 gRPC ——
        wifi_host = QWidget(bar)
        self._wifi_settings_frame = wifi_host
        wifi_row = QHBoxLayout(wifi_host)
        wifi_row.setContentsMargins(0, 0, 0, 0)
        wifi_row.setSpacing(4)
        self.wifi_ip_var = QtStringVar(value="192.168.7.183")
        self.wifi_password_var = QtStringVar(value="")
        self.wifi_port_var = QtStringVar(value=str(DEFAULT_WIFI_SCREEN_PORT))
        self.wifi_ip_combo = QComboBox(
            wifi_host, textvariable=self.wifi_ip_var, width=15, editable=True
        )
        self.wifi_ip_combo.setInsertPolicy(QtComboBox.InsertPolicy.NoInsert)
        self.wifi_ip_combo.setToolTip("可输入新 IP，连接成功后会记住，下次下拉选择并自动带出密码")
        tune_form_control(self.wifi_ip_combo, chars=14, max_chars=18)
        self.wifi_ip_combo.activated.connect(self._on_wifi_ip_picked)
        self._wifi_ip_editing = False
        self.wifi_ip_edit = self.wifi_ip_combo
        self.wifi_password_edit = QLineEdit(wifi_host, textvariable=self.wifi_password_var, width=10)
        self.wifi_password_edit.setEchoMode(QtLineEdit.EchoMode.Normal)
        self.wifi_password_edit.setPlaceholderText("Access Code")
        tune_form_control(self.wifi_password_edit, chars=8, max_chars=16)
        self.wifi_port_edit = QLineEdit(wifi_host, textvariable=self.wifi_port_var, width=6)
        tune_form_control(self.wifi_port_edit, chars=5, fixed=True)
        wifi_row.addWidget(QLabel(wifi_host, text="IP"))
        wifi_row.addWidget(self.wifi_ip_combo)
        wifi_row.addWidget(QLabel(wifi_host, text="密码"))
        wifi_row.addWidget(self.wifi_password_edit)
        wifi_row.addWidget(QLabel(wifi_host, text="端口"))
        wifi_row.addWidget(self.wifi_port_edit)
        row.addWidget(wifi_host)

        # —— 串口 ——
        serial_host = QWidget(bar)
        self._serial_settings_frame = serial_host
        serial_row = QHBoxLayout(serial_host)
        serial_row.setContentsMargins(0, 0, 0, 0)
        serial_row.setSpacing(4)
        self.port_var = QtStringVar()
        self.port_combo = QComboBox(serial_host, textvariable=self.port_var)
        # Windows 枚举串口偶尔会阻塞；下拉前只触发后台刷新，不在 UI 回调里扫描设备。
        self.port_combo._before_show_popup = self.refresh_ports
        self.port_combo["values"] = []
        tune_form_control(self.port_combo, chars=8, max_chars=14)
        self.baudrate_var = QtStringVar(value=str(DEFAULT_BAUDRATE))
        self.baudrate_combo = QComboBox(serial_host, textvariable=self.baudrate_var)
        self.baudrate_combo["values"] = ["9600", "19200", "38400", "57600", "115200"]
        tune_form_control(self.baudrate_combo, chars=8, fixed=True)
        self.refresh_button = QPushButton(
            serial_host, text="刷新", command=self.refresh_ports, compact=True
        )
        serial_row.addWidget(QLabel(serial_host, text="端口"))
        serial_row.addWidget(self.port_combo)
        serial_row.addWidget(QLabel(serial_host, text="波特率"))
        serial_row.addWidget(self.baudrate_combo)
        serial_row.addWidget(self.refresh_button)
        row.addWidget(serial_host)

        # 高级串口参数（对话框编辑；默认值仍挂在本窗口上）
        self.data_bits_var = QtStringVar(value=str(DEFAULT_DATA_BITS))
        self.stop_bits_var = QtStringVar(value="1")
        self.parity_var = QtStringVar(value="None")
        self.flow_control_var = QtStringVar(value="None")

        self.timeout_var = QtStringVar(value="3")
        timeout_entry = QLineEdit(bar, textvariable=self.timeout_var)
        tune_form_control(timeout_entry, chars=3, fixed=True)
        row.addWidget(QLabel(bar, text="超时"))
        row.addWidget(timeout_entry)

        self._serial_advanced_btn = QPushButton(
            bar, text="高级…", command=self._open_serial_advanced_dialog, compact=True
        )
        row.addWidget(self._serial_advanced_btn)
        row.addStretch(1)
        self._rate_override_label = QLabel(
            bar, text="进给倍率 —   主轴倍率 —   实际进给 —   主轴速度 —", font=FONT_STATUS
        )
        self._rate_override_label.setWordWrap(False)
        self._rate_override_label.setToolTip(
            "周期上报里的进给倍率（FR/FB）、主轴倍率（SR/SF），"
            "以及 FS 的实际进给与主轴速度，随状态实时刷新"
        )
        self._periodic_status_label = ElideLabel("周期: —", bar)
        self._periodic_status_label.setFont(ui_font())
        self._periodic_status_label.setToolTip(
            "周期上报设备状态（<Idle|Moving|Alarm:…>），随 gRPC/串口实时刷新"
        )
        self._apply_periodic_status_badge("周期: —", "off")
        # 倍率和周期状态放到开关行右侧，连接行只留连接参数，避免把「连接」挤出窗口。
        status_row = getattr(self, "_toolbar_status_row", None)
        if status_row is not None:
            status_row.addWidget(self._rate_override_label)
            status_row.addWidget(self._periodic_status_label)
        else:
            row.addWidget(self._rate_override_label)
            row.addWidget(self._periodic_status_label)
        self.connect_button = QPushButton(
            bar, text="连接", command=self.toggle_connection, primary=True, width=8
        )
        row.addWidget(self.connect_button)
        root.addLayout(row)
        self._central_layout.addWidget(bar)
        self._on_connection_mode_changed()

    def _open_serial_advanced_dialog(self) -> None:
        """编辑串口高级参数（数据位/停止位/校验/流控）。"""
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout

        dlg = QDialog(self)
        dlg.setWindowTitle("串口高级设置")
        form = QFormLayout(dlg)
        data_bits = QComboBox(dlg)
        data_bits.addItems(["5", "6", "7", "8"])
        data_bits.setCurrentText(self.data_bits_var.get() or "8")
        stop_bits = QComboBox(dlg)
        stop_bits.addItems(["1", "1.5", "2"])
        stop_bits.setCurrentText(self.stop_bits_var.get() or "1")
        parity = QComboBox(dlg)
        parity.addItems(["None", "Even", "Odd", "Mark", "Space"])
        parity.setCurrentText(self.parity_var.get() or "None")
        flow = QComboBox(dlg)
        flow.addItems(["None", "XON/XOFF", "RTS/CTS", "DSR/DTR"])
        flow.setCurrentText(self.flow_control_var.get() or "None")
        form.addRow("数据位", data_bits)
        form.addRow("停止位", stop_bits)
        form.addRow("校验位", parity)
        form.addRow("流控制", flow)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.data_bits_var.set(data_bits.currentText())
        self.stop_bits_var.set(stop_bits.currentText())
        self.parity_var.set(parity.currentText())
        self.flow_control_var.set(flow.currentText())
        self.log(
            f"串口高级设置已更新: 数据位={self.data_bits_var.get()} "
            f"停止位={self.stop_bits_var.get()} 校验={self.parity_var.get()} "
            f"流控={self.flow_control_var.get()}"
        )

    def create_log_tab(self):
        """创建日志标签页（过滤条固定顶栏，日志区自滚动，避免双重滚动）。"""
        log_tab = QWidget()
        self.notebook.add(log_tab, text="日志")
        tab_layout = QVBoxLayout(log_tab)
        apply_compact_layout(tab_layout, spacing=4)

        search_frame = QGroupBox(log_tab, text="搜索和过滤")
        search_col = QVBoxLayout(search_frame)
        apply_compact_layout(search_col, margins=(8, 14, 8, 8), spacing=4)
        search_row = QHBoxLayout()
        search_row.setSpacing(4)
        search_row2 = QHBoxLayout()
        search_row2.setSpacing(4)
        search_col.addLayout(search_row)
        search_col.addLayout(search_row2)

        self.search_var = QtStringVar()
        search_row.addWidget(QLabel(search_frame, text="搜索:"))
        search_edit = QLineEdit(search_frame, textvariable=self.search_var)
        tune_form_control(search_edit, chars=14, max_chars=28)
        search_row.addWidget(search_edit)
        search_row.addWidget(QPushButton(search_frame, text="搜索", command=self.search_log, compact=True))

        self.filter_var = QtStringVar(value="全部")
        search_row.addWidget(QLabel(search_frame, text="过滤:"))
        self.log_filter_combo = QComboBox(
            search_frame, textvariable=self.filter_var, values=["全部", "错误", "成功", "警告"]
        )
        tune_form_control(self.log_filter_combo, chars=6, fixed=True)
        search_row.addWidget(self.log_filter_combo)
        search_row.addWidget(QPushButton(search_frame, text="应用过滤", command=self.apply_filter, compact=True))

        self.log_realtime_save_var = QtBooleanVar(value=False)
        search_row.addWidget(
            QCheckBox(
                search_frame,
                text="实时日志保存",
                variable=self.log_realtime_save_var,
                command=self._on_log_realtime_save_toggle,
            )
        )

        self.log_realtime_refresh_var = QtBooleanVar(value=False)
        self.log_realtime_refresh_checkbox = QCheckBox(
            search_frame,
            text="实时刷新",
            variable=self.log_realtime_refresh_var,
            command=self._on_log_realtime_refresh_toggle,
        )
        self.log_realtime_refresh_checkbox.setToolTip(
            "关闭（默认）：不刷新下方日志区；开启：按当前搜索/过滤/级别实时刷界面，"
            "并持续记录 gRPC/串口上报（空闲也不丢弃）"
        )
        search_row.addWidget(self.log_realtime_refresh_checkbox)
        search_row.addStretch(1)
        self.log_periodic_filter_button = QPushButton(
            search_frame, text="周期报文设置", command=self._show_periodic_log_filter_settings, compact=True
        )
        self.log_periodic_filter_button.setToolTip(
            "自定义重复上报的最短保留间隔，以及是否过滤 CNC 状态/心跳报文"
        )
        search_row2.addWidget(self.log_periodic_filter_button)

        self.log_level_var = QtStringVar(value="全部")
        search_row2.addWidget(QLabel(search_frame, text="日志级别:"))
        self.log_level_combo = QComboBox(
            search_frame,
            textvariable=self.log_level_var,
            values=["全部", "INFO", "ERROR", "WARNING", "DEBUG", "GCODE", "MONITOR"],
            width=10,
        )
        tune_form_control(self.log_level_combo, chars=8, fixed=True)
        search_row2.addWidget(self.log_level_combo)
        search_row2.addWidget(
            QPushButton(search_frame, text="应用级别过滤", command=self.apply_level_filter, compact=True)
        )
        search_row2.addWidget(QPushButton(search_frame, text="重置", command=self.reset_log_filters, compact=True))
        search_row2.addStretch(1)

        # 下拉变更时自动按当前条件刷新（需已勾选实时刷新）
        try:
            self.log_filter_combo.currentTextChanged.connect(
                lambda _t: self._refresh_log_display_if_enabled()
            )
            self.log_level_combo.currentTextChanged.connect(
                lambda _t: self._refresh_log_display_if_enabled()
            )
        except Exception:
            pass

        log_frame = QGroupBox(log_tab, text="日志内容")
        log_frame_l = QVBoxLayout(log_frame)
        apply_compact_layout(log_frame_l, margins=(8, 14, 8, 8), spacing=4)
        _lg, self.log_text = make_scroll_text(log_frame, mono_size=9, height_lines=18)
        log_frame_l.addWidget(_lg, 1)
        self.log_text.setReadOnly(True)
        # 由控件自身限制文本块数量，避免每批日志都从文档头逐行删除。
        self.log_text.setMaximumBlockCount(self.log_max_length)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self._log_refresh_paused = False
        self.clear_log_button = QPushButton(log_tab, text="清空日志", command=self.clear_log, compact=True)
        self.export_log_button = QPushButton(log_tab, text="导出日志", command=self.export_log, compact=True)
        self.toggle_log_refresh_button = QPushButton(
            log_tab, text="停止刷新", command=self.toggle_log_refresh, compact=True
        )
        btn_row.addWidget(self.toggle_log_refresh_button)
        btn_row.addWidget(self.clear_log_button)
        btn_row.addWidget(self.export_log_button)
        btn_row.addStretch(1)

        tab_layout.addWidget(search_frame)
        tab_layout.addWidget(log_frame, 1)
        tab_layout.addLayout(btn_row)

    def _transport_label(self) -> str:
        """返回当前连接通道的显示名称。"""
        return "gRPC" if self.serial_comm.is_wifi_mode else "串口"

    def _on_main_tab_changed(self, index: int) -> None:
        """在主线程缓存当前页名称，供后台线程安全判断，避免跨线程读取 QTabWidget。"""
        try:
            self._active_main_tab_name = self.notebook.tabText(index)
        except RuntimeError:
            self._active_main_tab_name = ""
        if self._active_main_tab_name == "点检测试":
            self._ensure_auto_test_runner_module()

    def acquire_rx_interest(self) -> None:
        """标记需要处理自发上报（发令/读应答期间）。"""
        with self._rx_interest_lock:
            self._rx_interest += 1

    def release_rx_interest(self) -> None:
        """结束一次上报兴趣；计数归零后进入宽限期。"""
        with self._rx_interest_lock:
            self._rx_interest = max(0, self._rx_interest - 1)
            if self._rx_interest == 0:
                self._rx_interest_until = time.monotonic() + self._RX_INTEREST_GRACE_SEC

    def _rx_interest_active(self) -> bool:
        """是否处于发令窗口或宽限期内（应完整处理上报）。"""
        with self._rx_interest_lock:
            if self._rx_interest > 0:
                return True
            return time.monotonic() < self._rx_interest_until

    def _try_start_log_realtime_monitor_if_enabled(self) -> None:
        """连接已建立时默认启动实时监控。"""
        if not self.serial_comm.is_connected():
            return
        self._start_serial_realtime_log()

    def _append_ota_monitor_log(self, message, level="INFO") -> None:
        """将串口监控中的 OTA/版本相关上报镜像到 OTA 升级页日志区。"""
        mod = getattr(self, "ota_upgrade_module", None)
        if mod is not None:
            mod.append_log_panel(message, level)

    def _should_mirror_serial_to_ota(self, data: bytes) -> bool:
        """OTA 页需看到完整 $V/升级应答时：关键字匹配或当前在 OTA 标签页。"""
        if serial_data_is_ota_active_report(data):
            return True
        if self.serial_comm.is_wifi_mode:
            return False
        return self._active_main_tab_name == "OTA升级"

    def _start_serial_realtime_log(self) -> None:
        """启动实时监控后台线程，串口读取不直接阻塞 UI。"""
        with self._serial_realtime_thread_lock:
            current = self._serial_realtime_thread
            if current is not None and current.is_alive():
                if self._serial_realtime_stop.is_set():
                    self._serial_realtime_restart_requested = True
                return
            stop_event = threading.Event()
            self._serial_realtime_stop = stop_event
            self._serial_realtime_restart_requested = False
            thread = threading.Thread(
                target=self._serial_realtime_log_loop,
                args=(stop_event,),
                daemon=True,
                name="SerialRealtimeLog",
            )
            self._serial_realtime_thread = thread
        thread.start()
        label = self._transport_label()
        lock_hint = "gRPC 通道锁" if self.serial_comm.is_wifi_mode else "串口锁"
        self.log(
            f"实时监控: 已开启（与指令收发共用{lock_hint}；"
            f"空闲丢弃自发上报，发令时再处理）",
            "INFO",
        )

    def _stop_serial_realtime_log(self) -> None:
        """请求停止实时监控；不在 UI 线程 join，避免等待端口锁时卡住窗口。"""
        with self._serial_realtime_thread_lock:
            t = self._serial_realtime_thread
            was_running = t is not None and t.is_alive()
            self._serial_realtime_stop.set()
            self._serial_realtime_restart_requested = False
            if t is not None and not t.is_alive():
                self._serial_realtime_thread = None
        if was_running:
            self.log("实时监控: 已关闭", "INFO")

    def _serial_realtime_log_loop(self, stop_event: threading.Event) -> None:
        """后台线程：短周期读连接缓冲区；空闲只排空并丢弃，发令窗口才写 MONITOR。"""
        try:
            while not stop_event.is_set():
                busy = self._rx_interest_active() or self._is_log_realtime_refresh_enabled()
                wait_sec = (
                    self._RX_MONITOR_POLL_BUSY_SEC
                    if busy
                    else self._RX_MONITOR_POLL_IDLE_SEC
                )
                if stop_event.wait(wait_sec):
                    break
                if not self.serial_comm.is_connected():
                    stale = (
                        getattr(self.serial_comm, "connection_mode", "") == "wifi"
                        or getattr(self.serial_comm, "serial_port", None) is not None
                    )
                    if stale:
                        self._request_serial_disconnect_on_io_error(
                            "连接已关闭", "实时监控"
                        )
                        break
                    continue
                data = b""
                transport = self._transport_label()
                try:
                    with self.serial_comm.port_lock:
                        sp = self.serial_comm.serial_port
                        if not (sp and sp.is_open):
                            if getattr(self.serial_comm, "connection_mode", "") == "wifi":
                                self._request_serial_disconnect_on_io_error(
                                    "gRPC 通道已关闭", "实时监控"
                                )
                                break
                            continue
                        n = sp.in_waiting
                        if n > 0:
                            n = min(n, 4096)
                            data = sp.read(n)
                except Exception as e:
                    if stop_event.is_set():
                        break
                    if _exception_indicates_serial_io_failure(e):
                        self._request_serial_disconnect_on_io_error(str(e), "实时监控")
                        break
                    self.log(f"[实时监控] 读取{transport}失败: {e}", "WARNING")
                    continue
                if not data:
                    continue
                # 安全急停始终检测，即使空闲丢弃上报
                # 空闲也必须更新坐标/machstate：小屏 gRPC 会持续推送 <Ready|MPos...>，
                # 控制台与生产测试状态机都依赖周期上报，不能因 MONITOR 丢弃而跳过。
                self._maybe_refresh_machine_status_popup(data)
                idle = not self._rx_interest_active()
                # 「实时刷新」开启时：空闲也写 MONITOR（不过滤 gRPC/串口上报）；仍跳过重解析
                log_idle_monitor = idle and self._is_log_realtime_refresh_enabled()
                if idle and not log_idle_monitor:
                    # 空闲且未开实时刷新：已排空缓冲并更新坐标，跳过 MONITOR / 重协议扫描
                    continue
                # 日志/OTA 使用过滤后的副本；机器状态弹窗与协议解析仍使用原始 data，避免影响业务处理。
                filtered_report_data = self._filter_periodic_status_reports_from_rx(data)
                ota_data = filtered_report_data
                ota_mirror = self._should_mirror_serial_to_ota(ota_data) if not idle else False
                report_label = f"{transport}上报"
                if self.serial_comm.is_wifi_mode:
                    monitor_text = format_wifi_monitor_log(filtered_report_data)
                    ota_monitor_text = (
                        format_wifi_monitor_log(ota_data) if ota_data and ota_mirror else ""
                    )
                else:
                    max_chars = 4000
                    monitor_text = " ".join(f"{b:02X}" for b in filtered_report_data)
                    if len(monitor_text) > max_chars:
                        monitor_text = (
                            monitor_text[:max_chars]
                            + f" …(共 {len(filtered_report_data)} 字节，已截断显示)"
                        )
                    ota_monitor_text = (
                        " ".join(f"{b:02X}" for b in ota_data)
                        if ota_data and ota_mirror
                        else ""
                    )
                    if len(ota_monitor_text) > max_chars:
                        ota_monitor_text = (
                            ota_monitor_text[:max_chars]
                            + f" …(共 {len(ota_data)} 字节，已截断显示)"
                        )
                # 始终节流 MONITOR；「实时刷新」开启时用更短间隔（~150ms），并合并省略计数
                emit_monitor, monitor_out = self._should_emit_monitor_log(
                    monitor_text, byte_len=len(filtered_report_data)
                )
                if emit_monitor and monitor_text:
                    suffix = "(解析)" if self.serial_comm.is_wifi_mode else ""
                    self.log(f"{report_label}{suffix}: {monitor_out}", "MONITOR")
                if ota_mirror and ota_monitor_text:
                    self._append_ota_monitor_log(
                        f"{report_label}: {ota_monitor_text}", "MONITOR"
                    )
                if idle:
                    # 空闲跳过重协议扫描；坐标已更新，MONITOR 已在上方按需写出
                    continue
                # 协议帧解析较重：仅 OTA 镜像或日志页需要时才跑，避免空闲刷屏卡 UI
                if b"\xfe\xfe" in data and (
                    ota_mirror or self._is_log_tab_active()
                ):
                    # 热路径不逐帧刷 INFO，仅汇总帧数；细节错误仍由 scan 内 quiet 模式上报
                    _, monitor_fc = self._scan_fe_fe_buffer(
                        data, ota_mirror=ota_mirror, quiet=True
                    )
                    if monitor_fc > 0 and self._should_emit_protocol_scan_summary():
                        done_msg = f"协议解析: 完成解析，共找到{monitor_fc}个帧"
                        self.log(done_msg, "INFO")
                        if ota_mirror:
                            self._append_ota_monitor_log(done_msg, "INFO")
        finally:
            restart = False
            with self._serial_realtime_thread_lock:
                if self._serial_realtime_thread is threading.current_thread():
                    self._serial_realtime_thread = None
                    restart = self._serial_realtime_restart_requested
                    self._serial_realtime_restart_requested = False
            if restart and not self._closing:
                self.run_on_ui(self._try_start_log_realtime_monitor_if_enabled)

    def _apply_port_list_to_combo(
        self, ports: list[str], *, preferred: str | None = None
    ) -> str:
        """主线程刷新顶部串口下拉，返回最终选中的端口。"""
        combo = self.port_combo
        current = (
            preferred
            or self.port_var.get()
            or combo.currentText()
            or ""
        ).strip()

        combo.blockSignals(True)
        try:
            combo.clear()
            if ports:
                combo.addItems(ports)
                if current and current in ports:
                    combo.setCurrentIndex(combo.findText(current))
                else:
                    combo.setCurrentIndex(0)
                selected = combo.currentText()
            else:
                selected = ""
        finally:
            combo.blockSignals(False)

        # 经变量同步显示文本；勿把已消失的旧端口写回列表
        self.port_var.set(selected)
        return selected

    def refresh_ports(self):
        """后台刷新串口列表（按钮 / Ctrl+8 / 下拉展开），避免设备枚举阻塞 UI。"""
        if self._port_refresh_in_progress or self._closing:
            return
        self._port_refresh_in_progress = True
        button = getattr(self, "refresh_button", None)
        if button is not None:
            button.setEnabled(False)

        def worker() -> None:
            """后台枚举可用串口。"""
            try:
                ports = [
                    str(p) for p in (self.serial_comm.get_available_ports() or [])
                ]
                error = ""
            except Exception as exc:
                ports = []
                error = str(exc)

            def finish() -> None:
                """主线程回填串口下拉并记录刷新结果。"""
                self._port_refresh_in_progress = False
                if button is not None:
                    button.setEnabled(True)
                selected = self._apply_port_list_to_combo(ports)
                if error:
                    self.log(f"刷新串口列表失败: {error}", level="ERROR")
                elif ports:
                    self.log(
                        f"已刷新串口列表：共 {len(ports)} 个 "
                        f"[{', '.join(ports)}]，当前 {selected or '（无）'}"
                    )
                else:
                    self.log("已刷新串口列表：未检测到可用端口", level="WARNING")

            self.run_on_ui(finish)

        threading.Thread(
            target=worker,
            daemon=True,
            name="SerialPortRefresh",
        ).start()
    
    def _connection_mode_is_wifi(self) -> bool:
        """判断当前连接方式是否为小屏 gRPC。"""
        try:
            return self.connection_mode_var.get() == "wifi"
        except Exception:
            return False

    def _on_connection_mode_changed(self, *_args) -> None:
        """连接方式切换时只显示对应配置区（串口 / 小屏 gRPC）。"""
        wifi = self._connection_mode_is_wifi()
        wifi_frame = getattr(self, "_wifi_settings_frame", None)
        serial_frame = getattr(self, "_serial_settings_frame", None)
        if wifi_frame is not None:
            wifi_frame.setVisible(wifi)
        if serial_frame is not None:
            serial_frame.setVisible(not wifi)
        adv_btn = getattr(self, "_serial_advanced_btn", None)
        if adv_btn is not None:
            adv_btn.setVisible(not wifi)
        for w in (
            getattr(self, "wifi_ip_combo", None),
            getattr(self, "wifi_password_edit", None),
            getattr(self, "wifi_port_edit", None),
        ):
            if w is not None:
                w.setEnabled(True)
                if hasattr(w, "setReadOnly"):
                    w.setReadOnly(False)

    def _remember_wifi_ip(self, ip: str) -> list[str]:
        """把刚连上的小屏 IP 记入下拉历史并写回配置。"""
        history = merge_wifi_ip_history(
            self.config_manager.get("connection.wifi_ip_history", []) or [],
            ip,
        )
        combo = getattr(self, "wifi_ip_combo", None)
        if combo is not None:
            combo["values"] = history
            if ip:
                combo.setCurrentText(ip)
        return history

    def _on_wifi_ip_picked(self, _index: int) -> None:
        """下拉选 IP 时自动带出对应密码（从 wifi_password_history 查）。"""
        if getattr(self, "_wifi_ip_editing", False):
            return
        ip = self.wifi_ip_var.get().strip()
        if not ip:
            return
        pw_map = self.config_manager.get("connection.wifi_password_history", {}) or {}
        pw = pw_map.get(ip, "")
        if pw:
            self.wifi_password_var.set(pw)

    def _save_wifi_password_history(self, ip: str, password: str) -> None:
        """保存 IP → 密码 映射，供下次选 IP 时自动带出。"""
        if not ip:
            return
        pw_map = dict(self.config_manager.get("connection.wifi_password_history", {}) or {})
        pw_map[ip] = password or ""
        # 只保留历史 IP 列表里有的，避免无限增长
        history = self.config_manager.get("connection.wifi_ip_history", []) or []
        keep = {h for h in history if h}
        pw_map = {k: v for k, v in pw_map.items() if k in keep}
        self.config_manager.set("connection.wifi_password_history", pw_map)

    def _save_connection_prefs(self) -> None:
        """保存当前串口或小屏 gRPC 连接偏好。"""
        cm = self.config_manager
        cm.set("connection.mode", self.connection_mode_var.get())
        ip = self.wifi_ip_var.get().strip()
        cm.set("connection.wifi_ip", ip)
        if self._connection_mode_is_wifi() and ip:
            cm.set("connection.wifi_ip_history", self._remember_wifi_ip(ip))
            self._save_wifi_password_history(ip, self.wifi_password_var.get())
        cm.set("connection.wifi_password", self.wifi_password_var.get())
        try:
            cm.set("connection.wifi_port", int(self.wifi_port_var.get()))
        except ValueError:
            pass
        cm.set("serial.baudrate", int(self.baudrate_var.get()))
        cm.set("serial.data_bits", int(self.data_bits_var.get()))
        cm.set("serial.stop_bits", float(self.stop_bits_var.get()))
        cm.set("serial.timeout", float(self.timeout_var.get()))
        cm.save_if_modified()

    def _disconnect_serial_async(self, on_done=None, *, source: str = "manual") -> bool:
        """在短生命周期线程中执行 disconnect，完成后回主线程回调。

        Returns:
            False 若已有断开进行中（忽略本次请求）；True 表示已启动后台断开。
        """
        if getattr(self, "_disconnect_busy", False):
            return False
        self._disconnect_busy = True
        was_wifi = bool(getattr(self.serial_comm, "is_wifi_mode", False))

        def worker():
            """后台执行串口/gRPC 断开，避免主线程 join 卡顿。"""
            success, message = False, "未连接"
            try:
                success, message = self.serial_comm.disconnect()
            except Exception as e:
                success, message = False, str(e)

            def done():
                """断开完成后回到主线程回调或刷新断开态 UI。"""
                self._disconnect_busy = False
                if on_done is not None:
                    on_done(success, message, was_wifi)
                elif success:
                    kind = "小屏 gRPC" if was_wifi else "串口"
                    self._apply_serial_disconnected_ui(f"{kind}断开: {message}")
                else:
                    self.log(f"断开失败 ({source}): {message}", level="ERROR")

            if getattr(self, "_closing", False):
                self._disconnect_busy = False
                return
            self.run_on_ui(done)

        threading.Thread(
            target=worker, daemon=True, name=f"SerialDisconnect-{source}"
        ).start()
        return True

    def toggle_connection(self):
        """切换连接状态（串口或小屏 gRPC）"""
        if getattr(self, "_wifi_stability_hold", False):
            self.log("WiFi 连断稳定性测试进行中，请先停止测试", level="WARNING")
            return
        if self.serial_comm.is_connected():
            self._cancel_wifi_auto_reconnect()
            if getattr(self, "_disconnect_busy", False):
                self.log("正在断开连接，请稍候", level="WARNING")
                return
            btn = getattr(self, "connect_button", None)
            if btn is not None:
                btn.setEnabled(False)

            def on_done(success, message, was_wifi):
                """恢复连接按钮并按断开结果更新 UI。"""
                if btn is not None:
                    btn.setEnabled(True)
                if success:
                    kind = "小屏 gRPC" if was_wifi else "串口"
                    self._apply_serial_disconnected_ui(f"{kind}断开: {message}")
                else:
                    QMessageBox.critical(self, "错误", message)

            self._disconnect_serial_async(on_done, source="toggle")
            return

        if self._connection_mode_is_wifi():
            self._begin_wifi_connect(auto=False)
            return

        # 串口：先刷新端口列表，再按当前选择（或刷新后的首个可用口）主动连接
        preferred = (self.port_var.get() or "").strip()
        self._begin_serial_connect(auto=False, preferred_port=preferred)
    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    

    
    def bind_shortcuts(self):
        """绑定快捷键"""
        shortcuts = (
            ("Ctrl+Q", self.close),
            ("Ctrl+7", self.toggle_connection),
            ("Ctrl+8", self.refresh_ports),
        )
        self._shortcuts = []
        for key, handler in shortcuts:
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(handler)
            self._shortcuts.append(sc)

    
    def load_config(self):
        """加载配置"""
        try:
            conn = self.config_manager.get("connection", {}) or {}
            mode = conn.get("mode", "serial")
            if hasattr(self, "connection_mode_var"):
                self.connection_mode_var.set(mode)
            if hasattr(self, "wifi_ip_var"):
                current_ip = str(conn.get("wifi_ip", "192.168.7.183") or "").strip()
                history = merge_wifi_ip_history(
                    conn.get("wifi_ip_history", []) or [],
                    current_ip,
                )
                combo = getattr(self, "wifi_ip_combo", None)
                if combo is not None and history:
                    combo["values"] = history
                self.wifi_ip_var.set(current_ip or (history[0] if history else "192.168.7.183"))
            if hasattr(self, "wifi_password_var"):
                self.wifi_password_var.set(conn.get("wifi_password", ""))
            if hasattr(self, "wifi_port_var"):
                self.wifi_port_var.set(str(conn.get("wifi_port", DEFAULT_WIFI_SCREEN_PORT)))
            serial = self.config_manager.get_serial_config() or {}
            if hasattr(self, "baudrate_var") and serial.get("baudrate") is not None:
                self.baudrate_var.set(str(serial["baudrate"]))
            if hasattr(self, "timeout_var") and serial.get("timeout") is not None:
                self.timeout_var.set(str(serial["timeout"]))
            log_config = self.config_manager.get("log", {}) or {}
            self._apply_periodic_log_filter_settings(
                enabled=log_config.get("periodic_report_filter_enabled", True),
                interval_seconds=log_config.get("periodic_report_interval_seconds", 1.0),
                filter_status_reports=log_config.get("periodic_status_filter_enabled", True),
                persist=False,
                announce=False,
            )
            if hasattr(self, "_on_connection_mode_changed"):
                self._on_connection_mode_changed()
        except Exception as e:
            self.log(f"加载配置失败: {str(e)}", "ERROR")
    
    def log(self, message, level="INFO"):
        """记录日志"""
        from datetime import datetime
        if self._closing:
            return
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:23]
        log_message = f"[{timestamp}] [{level}] {message}\n"
        
        # 添加到日志队列（队列满时丢弃，避免频繁点击时内存与 UI 回调堆积）
        try:
            self.log_queue.put_nowait((log_message, level))
        except queue.Full:
            pass
    
    def _process_log_queue(self):
        """后台聚合日志与批量落盘；不读取或修改任何 Qt 控件。"""
        while not self._log_thread_stop.is_set():
            batch_logs: list[tuple[str, str]] = []
            try:
                first = self.log_queue.get(timeout=self.log_batch_interval)
                if first is None:
                    self.log_queue.task_done()
                    break
                batch_logs.append(first)
                deadline = time.monotonic() + self.log_batch_interval
                while (
                    len(batch_logs) < self.log_batch_size
                    and time.monotonic() < deadline
                ):
                    try:
                        item = self.log_queue.get_nowait()
                    except queue.Empty:
                        break
                    if item is None:
                        self.log_queue.task_done()
                        self._log_thread_stop.set()
                        break
                    batch_logs.append(item)

                if batch_logs:
                    with self._log_content_lock:
                        # 保存到原始日志内容，包含级别信息
                        self.original_log_content.extend(batch_logs)
                        if len(self.original_log_content) > self.log_max_length:
                            del self.original_log_content[
                                : len(self.original_log_content) - self.log_max_length
                            ]

                    # 磁盘写入仍在日志线程，避免 UI 卡顿。
                    self._accumulate_log_realtime_save(batch_logs)
                    self._queue_log_ui_batch(batch_logs)

                for _ in batch_logs:
                    self.log_queue.task_done()
            except queue.Empty:
                continue
            except Exception:
                # 日志线程不能因单条异常退出；已取出的任务仍需完成计数。
                for _ in batch_logs:
                    try:
                        self.log_queue.task_done()
                    except ValueError:
                        break

    def _queue_log_ui_batch(self, batch_logs: list[tuple[str, str]]) -> None:
        """合并日志 UI 刷新请求，避免高流量时向主线程排入大量小回调。"""
        if (
            not batch_logs
            or not self._log_realtime_refresh_cached
            or getattr(self, "_log_refresh_paused", False)
            or self._closing
        ):
            return
        should_schedule = False
        with self._log_ui_lock:
            self._log_ui_pending.extend(batch_logs)
            overflow = len(self._log_ui_pending) - self._log_ui_max_pending
            if overflow > 0:
                del self._log_ui_pending[:overflow]
            if not self._log_ui_flush_scheduled:
                self._log_ui_flush_scheduled = True
                should_schedule = True
        if should_schedule:
            self.run_on_ui(self._flush_log_ui_pending)

    def _flush_log_ui_pending(self) -> None:
        """主线程分片追加已合并的日志，避免一次写入过多卡住心跳。"""
        max_chunk = 80
        with self._log_ui_lock:
            batch_logs = self._log_ui_pending[:max_chunk]
            del self._log_ui_pending[:max_chunk]
            more = bool(self._log_ui_pending)
            self._log_ui_flush_scheduled = more
        if (
            not batch_logs
            or self._closing
            or self._log_refresh_paused
            or not self._is_log_realtime_refresh_enabled()
            or not hasattr(self, "log_text")
            or not _widget_alive(self.log_text)
        ):
            if more and not self._closing:
                self.schedule_ui(0, self._flush_log_ui_pending)
            return
        visible = [
            (msg, level)
            for msg, level in batch_logs
            if self._log_entry_matches_filters(msg, level)
        ]
        if visible:
            try:
                chunk = "\n".join(message.rstrip("\n") for message, _level in visible)
                self.log_text.appendPlainText(chunk)
                scroll_text_to_end(self.log_text)
            except RuntimeError:
                pass
        if more:
            self.schedule_ui(0, self._flush_log_ui_pending)
    
    def _is_log_realtime_refresh_enabled(self) -> bool:
        """日志页「实时刷新」开关；默认关，开启后才刷新下方日志区并记录空闲上报。"""
        if threading.current_thread() is not threading.main_thread():
            return self._log_realtime_refresh_cached
        var = getattr(self, "log_realtime_refresh_var", None)
        if var is None:
            return False
        try:
            enabled = bool(var.get())
            self._log_realtime_refresh_cached = enabled
            return enabled
        except Exception:
            return self._log_realtime_refresh_cached

    def _on_log_realtime_refresh_toggle(self) -> None:
        """开启：按当前过滤条件刷缓存到界面；关闭：清空可见区。"""
        if not (hasattr(self, "log_text") and _widget_alive(self.log_text)):
            return
        enabled = self._is_log_realtime_refresh_enabled()
        self._log_realtime_refresh_cached = enabled
        if enabled:
            self._log_refresh_paused = False
            btn = getattr(self, "toggle_log_refresh_button", None)
            if btn is not None:
                btn.setText("停止刷新")
            filtered = self._filter_logs() or []
            count = self._update_log_display(filtered)
            self.log(f"实时刷新已开启，按当前过滤显示 {count} 条（后台仍缓存全部）")
        else:
            with self._log_ui_lock:
                self._log_ui_pending.clear()
            try:
                self.log_text.clear()
            except Exception:
                pass

    def _on_log_realtime_save_toggle(self) -> None:
        """开启/关闭实时日志保存（每 50 行写入项目 log/ 目录）。"""
        enabled = bool(self.log_realtime_save_var.get())
        self._log_realtime_save_enabled_cached = enabled
        if enabled:
            try:
                os.makedirs(self._log_realtime_save_dir, exist_ok=True)
                fname = f"cnc4_realtime_{self.get_current_time()}.txt"
                path = os.path.join(self._log_realtime_save_dir, fname)
                with self._log_realtime_save_lock:
                    self._log_realtime_save_pending.clear()
                    self._log_realtime_save_path = path
                from datetime import datetime

                with open(path, "w", encoding="utf-8") as f:
                    f.write(
                        f"# CNC4.0 实时日志 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                    )
                try:
                    from pathlib import Path

                    from utils.log_retention import prune_log_files

                    prune_log_files(
                        self._log_realtime_save_dir,
                        pattern="cnc4_realtime_*.txt",
                        keep=3,
                        protect={Path(path)},
                    )
                except Exception:
                    pass
                self.log(f"实时日志保存已开启，文件: log/{fname}")
            except OSError as e:
                self._log_realtime_save_enabled_cached = False
                self.log_realtime_save_var.set(False)
                self._log_realtime_save_path = None
                QMessageBox.critical(self, "错误", f"无法创建日志目录或文件: {e}")
        else:
            self._log_realtime_save_enabled_cached = False
            saved = self._flush_log_realtime_save(force=True)
            path = self._log_realtime_save_path
            self._log_realtime_save_path = None
            if path:
                hint = f"log/{os.path.basename(path)}"
                if saved:
                    self.log(f"实时日志保存已关闭，剩余已写入: {hint}")
                else:
                    self.log(f"实时日志保存已关闭: {hint}")

    def _write_log_realtime_save_chunk(self, lines: list[str]) -> None:
        """将一批实时日志行追加写入当前日志文件。"""
        path = self._log_realtime_save_path
        if not path or not lines:
            return
        with open(path, "a", encoding="utf-8") as f:
            f.writelines(lines)

    def _accumulate_log_realtime_save(self, batch_logs: list) -> None:
        """累积实时日志并按批次写盘，避免每条日志都同步写文件。"""
        if (
            not self._log_realtime_save_enabled_cached
            or not self._log_realtime_save_path
        ):
            return
        try:
            with self._log_realtime_save_lock:
                for log_message, _level in batch_logs:
                    self._log_realtime_save_pending.append(log_message)
                while len(self._log_realtime_save_pending) >= self._log_realtime_save_batch:
                    chunk = self._log_realtime_save_pending[: self._log_realtime_save_batch]
                    del self._log_realtime_save_pending[: self._log_realtime_save_batch]
                    self._write_log_realtime_save_chunk(chunk)
        except OSError as e:
            self._log_realtime_save_enabled_cached = False
            self._log_realtime_save_path = None
            with self._log_realtime_save_lock:
                self._log_realtime_save_pending.clear()
            error_text = str(e)

            def show_error(message: str = error_text) -> None:
                """主线程提示实时日志写入失败并关闭保存。"""
                var = getattr(self, "log_realtime_save_var", None)
                if var is not None:
                    var.set(False)
                QMessageBox.critical(
                    self, "错误", f"实时日志写入失败，已关闭保存: {message}"
                )

            self.run_on_ui(show_error)

    def _flush_log_realtime_save(self, *, force: bool = False) -> bool:
        """将未满 50 行的剩余日志写入文件；force 为 True 时关闭保存也会刷盘。"""
        if not self._log_realtime_save_path:
            return False
        wrote = False
        try:
            with self._log_realtime_save_lock:
                if self._log_realtime_save_pending:
                    self._write_log_realtime_save_chunk(self._log_realtime_save_pending)
                    self._log_realtime_save_pending.clear()
                    wrote = True
        except OSError:
            if force:
                raise
        return wrote

    def clear_log(self):
        """清空日志"""
        # 添加安全检查，确保log_text组件仍然存在
        if hasattr(self, 'log_text') and _widget_alive(self.log_text):
            try:
                self.log_text.clear()
                with self._log_content_lock:
                    self.original_log_content.clear()
                with self._log_ui_lock:
                    self._log_ui_pending.clear()
            except Exception:
                pass

    def toggle_log_refresh(self):
        """暂停/恢复日志文本框自动刷新；后台日志缓存与实时保存不受影响。"""
        self._log_refresh_paused = not getattr(self, "_log_refresh_paused", False)
        btn = getattr(self, "toggle_log_refresh_button", None)
        if btn is not None:
            btn.setText("继续刷新" if self._log_refresh_paused else "停止刷新")
        if not self._log_refresh_paused and self._is_log_realtime_refresh_enabled():
            self._update_log_display(self._filter_logs() or [])

    def _log_entry_matches_filters(self, log_message: str, level: str) -> bool:
        """判断单条日志是否匹配当前搜索/类型/级别过滤条件。"""
        try:
            search_text = (self.search_var.get() or "").lower()
            filter_type = self.filter_var.get() or "全部"
            log_level = self.log_level_var.get() or "全部"
        except Exception:
            return True

        if search_text and search_text not in (log_message or "").lower():
            return False

        if filter_type != "全部":
            msg = log_message or ""
            msg_l = msg.lower()
            lvl = (level or "").upper()
            if filter_type == "错误":
                if (
                    "错误" not in msg
                    and "[error]" not in msg_l
                    and lvl != "ERROR"
                ):
                    return False
            elif filter_type == "成功":
                if "成功" not in msg and "success" not in msg_l:
                    return False
            elif filter_type == "警告":
                if (
                    "警告" not in msg
                    and "[warning]" not in msg_l
                    and lvl not in ("WARNING", "WARN")
                ):
                    return False

        if log_level != "全部" and (level or "") != log_level:
            return False
        return True

    def _filter_logs(self):
        """按当前搜索/类型/级别过滤缓存日志。"""
        if not (
            hasattr(self, "search_var")
            and hasattr(self, "filter_var")
            and hasattr(self, "log_level_var")
            and hasattr(self, "original_log_content")
        ):
            return []

        with self._log_content_lock:
            snapshot = list(self.original_log_content)
        return [
            (log_message, level)
            for log_message, level in snapshot
            if self._log_entry_matches_filters(log_message, level)
        ]

    def _update_log_display(self, filtered_logs):
        """更新日志显示（「实时刷新」关闭时不刷新可见区）。"""
        if not self._is_log_realtime_refresh_enabled():
            return 0
        # 添加安全检查，确保log_text组件仍然存在
        if not (hasattr(self, "log_text") and _widget_alive(self.log_text)):
            return 0

        try:
            text = "\n".join(
                log_message.rstrip("\n")
                for log_message, _level in (filtered_logs or [])
            )
            self.log_text.setPlainText(text)
            if text:
                scroll_text_to_end(self.log_text)
            return len(filtered_logs or [])
        except Exception:
            return 0

    def search_log(self):
        """按搜索框内容过滤并刷新显示。"""
        if not self._is_log_realtime_refresh_enabled():
            QMessageBox.information(self, "提示", "请先勾选「实时刷新」")
            return
        if not (hasattr(self, "search_var") and hasattr(self, "log_text") and _widget_alive(self.log_text)):
            return

        search_text = (self.search_var.get() or "").strip()
        if not search_text:
            QMessageBox.information(self, "提示", "请输入搜索内容")
            return

        filtered = self._filter_logs()
        count = self._update_log_display(filtered)
        self.log(f"搜索「{search_text}」显示 {count} 条（后台仍缓存全部）")

    def _refresh_log_display_if_enabled(self) -> None:
        """实时刷新开启且未暂停时，按当前过滤条件重刷可见区。"""
        if not self._is_log_realtime_refresh_enabled():
            return
        if getattr(self, "_log_refresh_paused", False):
            return
        self._update_log_display(self._filter_logs() or [])

    def apply_filter(self):
        """应用类型过滤（错误/成功/警告）并刷新显示。"""
        if not self._is_log_realtime_refresh_enabled():
            QMessageBox.information(self, "提示", "请先勾选「实时刷新」")
            return
        filtered = self._filter_logs()
        count = self._update_log_display(filtered)
        self.log(f"应用过滤「{self.filter_var.get()}」完成，显示 {count} 条")

    def apply_level_filter(self):
        """应用日志级别过滤并刷新显示。"""
        if not self._is_log_realtime_refresh_enabled():
            QMessageBox.information(self, "提示", "请先勾选「实时刷新」")
            return
        filtered = self._filter_logs()
        count = self._update_log_display(filtered)
        self.log(f"应用级别「{self.log_level_var.get()}」完成，显示 {count} 条")

    def reset_log_filters(self):
        """重置日志过滤"""
        self.search_var.set("")
        self.filter_var.set("全部")
        self.log_level_var.set("全部")

        if self._is_log_realtime_refresh_enabled():
            with self._log_content_lock:
                snapshot = list(self.original_log_content)
            filtered_count = self._update_log_display(snapshot)
            self.log(f"日志过滤已重置，显示全部 {filtered_count} 条")
        else:
            self.log("日志过滤已重置（实时刷新未开启，界面不刷新）")

    def export_log(self):
        """导出日志"""
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "导出日志",
            f"cnc4_test_log_{self.get_current_time()}.txt",
            "文本文件 (*.txt);;所有文件 (*)",
        )

        if file_path:
            try:
                log_content = self.log_text.toPlainText()
                
                # 写入文件
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(log_content)
                
                self.log(f"日志已导出到: {os.path.basename(file_path)}")
            except Exception as e:
                self.log(f"导出日志失败: {str(e)}")
    


    def get_current_time(self):
        """获取当前时间字符串"""
        from datetime import datetime
        return datetime.now().strftime("%Y%m%d_%H%M%S")
    
    def setup_theme(self):
        """按当前模式应用完整的明/暗主题 QSS（token 化，全局生效）。"""
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, self.current_theme)

    def _populate_tool_shortcut_menu(self, menu: QMenu) -> None:
        """工具栏/右键共用的快捷功能菜单项。"""
        menu.addAction("控制台", self._ctx_open_console)
        menu.addAction("sn录入小屏", self._ctx_sn_entry_placeholder)
        menu.addSeparator()
        menu.addAction("填写测试结果", lambda: self._switch_main_tab("自动化测试"))
        menu.addAction("WiFi连断稳定性", lambda: self._switch_main_tab("WiFi连断稳定性"))
        menu.addAction("查看测试结果", self._ctx_view_test_results)
        menu.addSeparator()
        menu.addAction("查看机器状态", self._ctx_view_machine_status)
        menu.addAction("查看/修改 主控机器参数", self._ctx_open_machine_params)
        menu.addAction("查看/播放 gcode刀路", self._ctx_open_gcode)
        menu.addAction("Alarm 故障码表", self._show_alarm_code_table)
        menu.addSeparator()
        menu.addAction("清空错误弹窗和报警弹窗", self._ctx_clear_error_alarm_popups)

    def _setup_tool_context_menu(self) -> None:
        """主区域与顶部工具栏右键弹出快捷菜单。"""
        def attach(widget: QWidget) -> None:
            """为指定控件绑定工具右键菜单入口。"""
            widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            widget.customContextMenuRequested.connect(
                lambda pos, w=widget: self._show_tool_context_menu(w.mapToGlobal(pos))
            )

        attach(self._central)
        attach(self.notebook)
        attach(self._top_toolbar_frame)

    def _show_tool_context_menu(self, global_pos) -> None:
        """显示主区域或工具栏的快捷功能右键菜单。"""
        menu = QMenu(self)
        self._populate_tool_shortcut_menu(menu)
        menu.exec(global_pos)

    def _switch_main_tab(self, tab_name: str) -> bool:
        """按标签名切换主功能页（含「机器」「专项测试」子页）并返回是否成功。"""
        # 旧入口别名 → 顶层「点检测试」（原专项测试里的自动化测试）
        if tab_name in (
            "稳定性测试",
            "一键自动化",
            "指令浸泡",
            "场景套件",
            "自动化测试",
        ):
            tab_name = "点检测试"
        for i in range(self.notebook.count()):
            if self.notebook.tabText(i) == tab_name:
                if tab_name == "点检测试":
                    self._ensure_auto_test_runner_module()
                self.notebook.setCurrentIndex(i)
                return True
        # 「专项测试」内子页：回零 / 换刀专项 / WiFi 连断 / 分中Z压测
        sub = getattr(self, "_special_test_sub_notebook", None)
        if sub is not None:
            for i in range(sub.count()):
                if sub.tabText(i) == tab_name:
                    if tab_name == "换刀专项测试":
                        self._ensure_tool_change_special_module()
                    elif tab_name == "回归":
                        self._ensure_regression_module()
                    elif tab_name == "WiFi连断稳定性":
                        self._ensure_wifi_stability_module()
                    elif tab_name == "分中Z压测":
                        self._ensure_z_centering_stress_module()
                    if self._switch_main_tab("专项测试"):
                        sub.setCurrentIndex(i)
                        return True
                    break
        return False

    def _ctx_open_machine_params(self) -> None:
        """右键菜单：打开「机器」页并切到机器参数子页。"""
        if not self._switch_main_tab("机器"):
            return
        sub = getattr(self, "_machine_sub_notebook", None)
        if sub is None:
            return
        for i in range(sub.count()):
            if sub.tabText(i) == "机器参数":
                sub.setCurrentIndex(i)
                return

    def _ctx_open_console(self) -> None:
        """处理工具菜单的控制台入口。"""
        self._show_console_popup()

    def _show_alarm_code_table(self) -> None:
        """工具菜单：Alarm、error 与状态字对照表。"""
        from PySide6.QtWidgets import (
            QDialog,
            QDialogButtonBox,
            QHBoxLayout,
            QHeaderView,
            QLabel,
            QPushButton,
            QTabWidget,
            QTableWidget,
            QTableWidgetItem,
            QVBoxLayout,
        )

        dlg = QDialog(self)
        dlg.setWindowTitle("Alarm 故障码表")
        dlg.resize(980, 620)
        root = QVBoxLayout(dlg)

        tabs = QTabWidget(dlg)

        alarm_table = QTableWidget(dlg)
        alarm_table.setColumnCount(3)
        alarm_table.setHorizontalHeaderLabels(["码", "说明", "固件触发原因"])
        alarm_table.setRowCount(0)
        alarm_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        alarm_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        alarm_table.setAlternatingRowColors(True)
        alarm_hdr = alarm_table.horizontalHeader()
        alarm_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        alarm_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        alarm_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        alarm_table.verticalHeader().setVisible(False)
        for code, desc, trig in iter_alarm_code_table():
            row = alarm_table.rowCount()
            alarm_table.insertRow(row)
            alarm_table.setItem(row, 0, QTableWidgetItem(alarm_code_display(code)))
            alarm_table.setItem(row, 1, QTableWidgetItem(desc))
            alarm_table.setItem(row, 2, QTableWidgetItem(trig))
        tabs.addTab(alarm_table, "Alarm")

        error_table = QTableWidget(dlg)
        error_table.setColumnCount(2)
        error_table.setHorizontalHeaderLabels(["码", "说明"])
        error_table.setRowCount(0)
        error_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        error_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        error_table.setAlternatingRowColors(True)
        error_hdr = error_table.horizontalHeader()
        error_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        error_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        error_table.verticalHeader().setVisible(False)
        for code, desc in iter_grbl_error_table():
            row = error_table.rowCount()
            error_table.insertRow(row)
            error_table.setItem(row, 0, QTableWidgetItem(f"error:{code}"))
            error_table.setItem(row, 1, QTableWidgetItem(desc))
        tabs.addTab(error_table, "error")

        status_table = QTableWidget(dlg)
        status_table.setColumnCount(2)
        status_table.setHorizontalHeaderLabels(["状态", "说明"])
        status_table.setRowCount(0)
        status_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        status_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        status_table.setAlternatingRowColors(True)
        status_hdr = status_table.horizontalHeader()
        status_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        status_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        status_table.verticalHeader().setVisible(False)
        for word, desc in iter_status_word_table():
            row = status_table.rowCount()
            status_table.insertRow(row)
            status_table.setItem(row, 0, QTableWidgetItem(word))
            status_table.setItem(row, 1, QTableWidgetItem(desc))
        tabs.addTab(status_table, "状态")
        root.addWidget(tabs)

        link = QLabel(
            '<a href="https://www.grbl.cc/1-5">详细报警信息查看 https://www.grbl.cc/1-5</a>',
            dlg,
        )
        link.setOpenExternalLinks(True)
        root.addWidget(link)

        btn_row = QHBoxLayout()
        copy_btn = QPushButton("复制全文", dlg)

        def _copy_tables() -> None:
            """把报警码与 GRBL 错误表复制到剪贴板。"""
            text = format_alarm_code_table_text() + "\n" + format_grbl_error_table_text()
            QApplication.clipboard().setText(text)

        copy_btn.clicked.connect(_copy_tables)
        btn_row.addWidget(copy_btn)
        btn_row.addStretch(1)
        root.addLayout(btn_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=dlg)
        buttons.rejected.connect(dlg.reject)
        root.addWidget(buttons)
        dlg.exec()

    def _show_console_popup(self) -> None:
        """显示控制台悬浮窗；坐标直接取周期上报的 MPos/WPos，不主动轮询 ?。"""
        popup = getattr(self, "_console_popup", None)
        if popup is not None and popup.isVisible():
            cached = getattr(self, "_last_machine_status_rows", None)
            if cached and hasattr(popup, "set_status_rows"):
                popup.set_status_rows(cached)
            popup.show_at_cursor()
            return
        from ui.console_popup import ConsolePopup

        popup = ConsolePopup(
            self,
            on_jog=self._console_popup_jog,
            on_home=lambda: self._send_command_async("$H"),
            on_work_home=self._console_work_home,
            on_set_work_zero=self._console_set_work_zero,
            on_unlock=self.unlock_machine,
            on_estop=self.send_main_control_emergency_stop,
        )
        self._console_popup = popup
        cached = getattr(self, "_last_machine_status_rows", None)
        if cached and hasattr(popup, "set_status_rows"):
            popup.set_status_rows(cached)
        popup.show_at_cursor()

    def _console_popup_jog(self, delta: str, rate: str) -> None:
        """浮动控制台点动。

        用 ``$J`` 而不是 ``G1``：点动由固件在软限位处截断并停下。
        ``G21 G91 G1`` 会把整段距离规划完，F 较高时减速距离会冲过软限位打到硬开关。
        """
        self._send_command_async(f"$J=G21G91{delta}F{rate}")

    def _console_work_home(self) -> None:
        """控制台「工件回零」：抬刀后回到 G54 工件零点附近。"""
        for cmd in (
            "G53 G90 G0 Z-10",
            "G54 G90 G0 X0 Y0",
            "G54 G90 G0 Z10",
        ):
            self._send_command_async(cmd)

    def _console_set_work_zero(self, axis: str) -> None:
        """控制台双击工作坐标：将该轴当前位置设为工件零点。"""
        ax = (axis or "").strip().upper()
        if ax not in ("X", "Y", "Z", "A"):
            return
        cmd = f"G10 L20 P1 {ax}0"
        self.log(f"控制台: 设置{ax}轴工件零点 → {cmd}", "INFO")
        self._send_command_async(cmd)

    def _ctx_open_gcode(self) -> None:
        """切换到控制台页中的 Gcode 子页。"""
        self._switch_main_tab("控制台")
        sub = getattr(self, "_console_sub_notebook", None)
        if sub is None:
            return
        for i in range(sub.count()):
            if sub.tabText(i).casefold() == "gcode":
                sub.setCurrentIndex(i)
                break

    def _ctx_sn_entry_placeholder(self) -> None:
        """弹出 SN 写入对话框：同步发送 HWTD，按小屏响应码判定；必要时再回读 SN。"""
        if not self.serial_comm.is_connected():
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        default_sn_commands = "\n".join(
            [
                "HWTD:1|8|0|5|4|0|H01260601A0051A|0|20260709",
                "HWTD:1|16|0|5|3|0|H01260601A0051A|0|20260709",
            ]
        )
        is_wifi = bool(getattr(self.serial_comm, "is_wifi_mode", False))
        mode_hint = (
            "当前为小屏 WiFi：按文本逐行发送。"
            if is_wifi
            else "当前为串口：按 NestPad 协议把 HWTD 编成二进制载荷后封装 FE FE 发送。"
        )
        text, ok = QInputDialog.getMultiLineText(
            self,
            "SN录入小屏",
            f"{mode_hint}\n请输入 SN 写入指令（每行一条 HWTD，确认后分开发送，按小屏响应码判定；有回读则再比对 SN）：",
            getattr(self, "_last_sn_entry_value", default_sn_commands),
        )
        if not ok:
            return
        commands = [line.strip() for line in (text or "").splitlines() if line.strip()]
        if not commands:
            QMessageBox.warning(self, "提示", "SN号不能为空")
            return
        self._last_sn_entry_value = "\n".join(commands)

        # 预解析串口模式 payload，提前报错
        payloads: list[bytes] | None = None
        if not is_wifi:
            from send_serial_payload import parse_hwtd

            payloads = []
            for cmd in commands:
                try:
                    payloads.append(parse_hwtd(cmd))
                except ValueError as exc:
                    QMessageBox.warning(self, "提示", f"HWTD 解析失败：\n{cmd}\n{exc}")
                    return

        threading.Thread(
            target=self._sn_entry_worker,
            args=(commands, payloads, is_wifi),
            daemon=True,
            name="SnEntry",
        ).start()

    @staticmethod
    def _extract_sn_from_hwtd(cmd: str) -> str | None:
        """从 ``HWTD:...|SN|...`` 文本取第 7 个字段（SN）。"""
        from utils.sn_entry import extract_sn_from_hwtd

        return extract_sn_from_hwtd(cmd)

    def _maybe_capture_sn_entry_response(self, response: bytes) -> None:
        """串口回包里若含 REPORT_SN_HWVERSION，唤醒等待中的 SN 录入线程。"""
        state = getattr(self, "_sn_entry_pending", None)
        if not state:
            return
        from utils.sn_entry import parse_report_sn_from_response

        parsed = parse_report_sn_from_response(response)
        if parsed is None:
            return
        _hw, sn = parsed
        with state["lock"]:
            state["response_sn"] = sn
            state["event"].set()

    @staticmethod
    def _is_sn_entry_exchange_command(command) -> bool:
        """HWTD 写入或 REQUEST_SN 回读需要更长的收包窗口。"""
        from utils.sn_entry import is_sn_entry_exchange_command

        return is_sn_entry_exchange_command(command)

    def _sn_entry_wait_monitor_sn(self, expected_sn: str, timeout: float) -> tuple[bool, str] | None:
        """send_command 返回后，再等监控通道上的 REPORT_SN_HWVERSION。"""
        state = getattr(self, "_sn_entry_pending", None)
        if not state:
            return None
        if not state["event"].wait(timeout):
            return None
        with state["lock"]:
            sn = state["response_sn"]
        if not sn:
            return None
        if expected_sn and sn != expected_sn:
            return False, f"写入失败：期望 SN={expected_sn}，回读 SN={sn}"
        return True, f"写入成功（回读 SN={sn}）"

    def _sn_entry_worker(
        self,
        commands: list[str],
        payloads: list[bytes] | None,
        is_wifi: bool,
    ) -> None:
        """后台逐条同步发送 HWTD，按响应码（必要时再回读 SN）判定成功/失败。"""
        import time

        from utils.sn_entry import (
            coerce_send_command_response,
            extract_sn_from_hwtd,
            judge_hwtd_write_response,
            should_fallback_sn_readback,
        )

        results: list[tuple[str, bool, str]] = []
        for idx, cmd in enumerate(commands, 1):
            expected_sn = extract_sn_from_hwtd(cmd) or ""
            self.log(f"SN录入小屏: [{idx}/{len(commands)}] 发送 {cmd}", "INFO")
            to_send: str | bytes = cmd if is_wifi else (payloads[idx - 1] if payloads else b"")
            self._sn_entry_pending = {
                "expected_sn": expected_sn,
                "event": threading.Event(),
                "lock": threading.Lock(),
                "response_sn": None,
            }
            try:
                try:
                    response = self.send_command(to_send, quick_debug_ui=False)
                except Exception as e:
                    self.log(f"SN录入小屏: [{idx}] 发送失败: {e}", "ERROR")
                    results.append((cmd, False, f"发送失败: {e}"))
                    continue

                raw = coerce_send_command_response(response)
                ok, msg = judge_hwtd_write_response(raw, expected_sn)
                if not ok:
                    delayed = self._sn_entry_wait_monitor_sn(expected_sn, 3.0)
                    if delayed is not None:
                        ok, msg = delayed
                if not ok and should_fallback_sn_readback(msg):
                    self.log(
                        f"SN录入小屏: [{idx}] {msg}，改发 REQUEST_SN_HWVERSION 回读",
                        "WARNING",
                    )
                    self._sn_entry_pending["event"].clear()
                    self._sn_entry_pending["response_sn"] = None
                    try:
                        readback = self.send_command(
                            "REQUEST_SN_HWVERSION", quick_debug_ui=False
                        )
                    except Exception as e:
                        msg = f"{msg}；回读发送失败: {e}"
                    else:
                        rb = coerce_send_command_response(readback)
                        ok2, msg2 = judge_hwtd_write_response(rb, expected_sn)
                        if ok2:
                            ok, msg = True, msg2
                        else:
                            delayed = self._sn_entry_wait_monitor_sn(expected_sn, 3.0)
                            if delayed is not None:
                                ok, msg = delayed
                            elif rb:
                                msg = f"{msg}；回读：{msg2}"
                if not ok and raw:
                    preview = raw[:96]
                    self.log(
                        f"SN录入小屏: [{idx}] 未识别回包 {preview!r}",
                        "WARNING",
                    )
            finally:
                self._sn_entry_pending = None
            level = "INFO" if ok else "ERROR"
            self.log(f"SN录入小屏: [{idx}] {msg}", level)
            results.append((cmd, ok, msg))
            if idx < len(commands):
                time.sleep(0.3)

        lines = []
        ok_count = sum(1 for _, ok, _ in results if ok)
        lines.append(f"共 {len(results)} 条，成功 {ok_count}，失败 {len(results) - ok_count}\n")
        for cmd, ok, msg in results:
            mark = "OK" if ok else "NG"
            lines.append(f"[{mark}] {cmd}  →  {msg}")
        summary = "\n".join(lines)

        def show() -> None:
            """主线程弹出 SN 录入小屏结果。"""
            QMessageBox.information(self, "SN录入小屏 结果", summary)

        run_on_ui = getattr(self, "run_on_ui", None)
        if callable(run_on_ui):
            run_on_ui(show)
        else:
            show()

    def _ctx_view_test_results(self) -> None:
        """弹窗展示当前页面的测试结果文本。"""
        widget = self._resolve_test_result_widget_for_send_command()
        if widget is None:
            widget = getattr(self, "main_control_result_text", None)
        text = widget.toPlainText() if widget is not None and _widget_alive(widget) else ""
        dlg = QDialog(self)
        dlg.setWindowTitle("查看测试结果")
        dlg.resize(720, 480)
        lay = QVBoxLayout(dlg)
        edit = QPlainTextEdit(dlg)
        edit.setReadOnly(True)
        edit.setPlainText(text.strip() or "（当前页暂无测试结果）")
        edit.setFont(mono_font(9))
        lay.addWidget(edit, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dlg.reject)
        buttons.accepted.connect(dlg.accept)
        close_btn = buttons.button(QDialogButtonBox.StandardButton.Close)
        if close_btn is not None:
            close_btn.setText("关闭")
        lay.addWidget(buttons)
        dlg.exec()

    def _ctx_view_machine_status(self) -> None:
        """处理工具菜单中的机器状态查看入口。"""
        self._show_machine_status_popup()

    def _show_machine_status_popup(self) -> None:
        """显示机器状态悬浮窗；打开时发一次 ? 取初始值，之后靠被动上报刷新。"""
        popup = getattr(self, "_machine_status_popup", None)
        if popup is not None and popup.isVisible():
            popup.show_at_cursor()
            self._request_machine_status_refresh(silent=True)
            return
        from ui.machine_status_popup import MachineStatusPopup

        popup = MachineStatusPopup(self)
        self._machine_status_popup = popup
        cached = getattr(self, "_last_machine_status_rows", None)
        if cached:
            popup.set_rows(cached)
        else:
            popup.set_rows([("—", "等待机器上报…", "")])
        popup.show_at_cursor()
        self._request_machine_status_refresh(silent=True)

    def _on_machine_status_popup_closed(self) -> None:
        """机器状态弹窗关闭时清理。"""
        pass

    def _on_machine_status_popup_polling_changed(self, enabled: bool) -> None:
        """轮询按钮改为手动刷新：点击即发一次 ?。"""
        if enabled:
            self._request_machine_status_refresh(silent=True)

    def _request_machine_status_refresh(self, *, silent: bool = False) -> None:
        """请求刷新机器状态，必要时通过串口队列异步发送查询。"""
        mi = getattr(self, "machine_info_module", None)
        if mi is not None and not silent:
            mi._on_get_machine_info()
            return
        if self.serial_comm.is_wifi_mode:
            self._send_command_async("?", quick_debug_ui=not silent)
            return
        try:
            seq = self._get_realtime_sequence_value()
        except Exception:
            seq = 0
        from ui.modules.machine_info import build_get_machine_info_frame

        frame = build_get_machine_info_frame(seq)
        hex_cmd = " ".join(f"{b:02X}" for b in frame)
        self._send_command_async(hex_cmd, quick_debug_ui=not silent)

    def _is_log_tab_active(self) -> bool:
        """当前主标签是否为日志页；后台线程只读主线程维护的名称缓存。"""
        return self._active_main_tab_name == "日志"

    def _should_emit_monitor_log(
        self, monitor_text: str, *, byte_len: int = 0
    ) -> tuple[bool, str]:
        """串口/gRPC 上报限流，避免 MONITOR 刷屏拖垮 UI。

        「实时刷新」开启时仍保留最小间隔（约 150ms）；节流期间累计字节，
        下次写出时附带合并摘要，避免每帧全量 hex。
        """
        import time

        now = time.monotonic()
        last_text = getattr(self, "_monitor_log_last_text", "")
        last_emit = getattr(self, "_monitor_log_last_emit", 0.0)
        suppressed_bytes = getattr(self, "_monitor_log_suppressed_bytes", 0)
        suppressed_count = getattr(self, "_monitor_log_suppressed_count", 0)
        if not self._periodic_report_filter_enabled_cached:
            out = monitor_text
            max_chars = 800 if self._is_log_realtime_refresh_enabled() else 4000
            if len(out) > max_chars:
                out = out[:max_chars] + f" …(共 {byte_len or '?'} 字节，已截断显示)"
            self._monitor_log_last_text = monitor_text
            self._monitor_log_last_emit = now
            self._monitor_log_suppressed_bytes = 0
            self._monitor_log_suppressed_count = 0
            return True, out

        # 实时刷新时沿用较短的默认间隔；用户设置作为上限配置覆盖默认值。
        default_interval = 0.15 if self._is_log_realtime_refresh_enabled() else 0.4
        min_interval = max(0.0, float(self._periodic_report_interval_cached))
        if min_interval <= 0:
            min_interval = default_interval

        if monitor_text == last_text or (now - last_emit) < min_interval:
            self._monitor_log_suppressed_bytes = suppressed_bytes + max(0, byte_len)
            self._monitor_log_suppressed_count = suppressed_count + 1
            return False, ""

        out = monitor_text
        # 高流量：用摘要代替过长 hex（实时刷新时更激进）
        max_chars = 800 if self._is_log_realtime_refresh_enabled() else 4000
        if len(out) > max_chars:
            out = out[:max_chars] + f" …(共 {byte_len or '?'} 字节，已截断显示)"
        if suppressed_count > 0:
            out = (
                f"(已合并省略 {suppressed_count} 次上报"
                f"共 {suppressed_bytes} 字节) {out}"
            )
        self._monitor_log_last_text = monitor_text
        self._monitor_log_last_emit = now
        self._monitor_log_suppressed_bytes = 0
        self._monitor_log_suppressed_count = 0
        return True, out

    def _apply_periodic_log_filter_settings(
        self,
        *,
        enabled: bool,
        interval_seconds: float,
        filter_status_reports: bool,
        persist: bool,
        announce: bool = True,
    ) -> None:
        """应用周期性上报策略，并同步缓存；后台线程不直接读取 Qt 控件。"""
        try:
            interval = min(3600.0, max(0.1, float(interval_seconds)))
        except (TypeError, ValueError):
            interval = 1.0
        self._periodic_report_filter_enabled_cached = bool(enabled)
        self._periodic_report_interval_cached = interval
        self._periodic_status_filter_enabled_cached = bool(filter_status_reports)
        # 变更策略后清掉旧的节流状态，避免新设置继承旧的省略计数。
        self._monitor_log_last_text = ""
        self._monitor_log_last_emit = 0.0
        self._monitor_log_suppressed_bytes = 0
        self._monitor_log_suppressed_count = 0

        if persist:
            cm = self.config_manager
            cm.set("log.periodic_report_filter_enabled", bool(enabled))
            cm.set("log.periodic_report_interval_seconds", interval)
            cm.set("log.periodic_status_filter_enabled", bool(filter_status_reports))
            cm.save_if_modified()
        if announce:
            status = "开启" if enabled else "关闭"
            status_filter = "开启" if filter_status_reports else "关闭"
            self.log(
                f"周期报文策略已更新：重复上报过滤={status}，最短间隔={interval:g}秒，"
                f"CNC状态/心跳过滤={status_filter}"
            )

    def _show_periodic_log_filter_settings(self) -> None:
        """打开周期性上报报文过滤设置对话框。"""
        dlg = QDialog(self)
        dlg.setWindowTitle("周期报文过滤设置")
        dlg.setMinimumWidth(430)
        layout = QVBoxLayout(dlg)
        form = QFormLayout()

        enable_cb = QCheckBox(dlg, text="启用重复周期报文过滤")
        enable_cb.setChecked(self._periodic_report_filter_enabled_cached)
        enable_cb.setToolTip("相同/高频上报在间隔内合并，减少 MONITOR 刷屏")
        form.addRow(enable_cb)

        interval = QDoubleSpinBox(dlg)
        interval.setRange(0.1, 3600.0)
        interval.setDecimals(1)
        interval.setSingleStep(0.1)
        interval.setSuffix(" 秒")
        interval.setValue(self._periodic_report_interval_cached)
        interval.setFixedWidth(120)
        interval.setToolTip("两次 MONITOR 上报之间允许保留的最短间隔")
        form.addRow("最短上报间隔:", interval)

        status_cb = QCheckBox(dlg, text="过滤 CNC 状态/心跳报文")
        status_cb.setChecked(self._periodic_status_filter_enabled_cached)
        status_cb.setToolTip("过滤 <Ready|MPos...> 等周期状态行；关闭后业务结果和 OTA 日志保留原文")
        form.addRow(status_cb)
        layout.addLayout(form)

        hint = QLabel(
            "说明：关闭重复过滤会保留每次实时上报；关闭状态过滤后，状态行仍会参与日志显示。",
            dlg,
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        self._apply_periodic_log_filter_settings(
            enabled=enable_cb.isChecked(),
            interval_seconds=interval.value(),
            filter_status_reports=status_cb.isChecked(),
            persist=True,
        )
        self._refresh_log_display_if_enabled()

    def _should_emit_protocol_scan_summary(self) -> bool:
        """协议扫描完成摘要限流（热路径避免每包 INFO）。"""
        import time

        now = time.monotonic()
        last = getattr(self, "_protocol_scan_summary_last", 0.0)
        if now - last < 0.5:
            return False
        self._protocol_scan_summary_last = now
        return True

    def _test_modules_need_serial_rx(self, response: bytes) -> bool:
        """工作线程可调用：是否有测试页要处理该 RX（无需回主线程）。"""
        if not response:
            return False
        for attr in (
            "production_test_module",
            "auto_test_runner_module",
            "regression_test_module",
            "z_centering_stress_module",
        ):
            module = getattr(self, attr, None)
            if module is None:
                continue
            try:
                if module.needs_serial_rx(response):
                    return True
            except Exception:
                return True
        return False

    def _maybe_refresh_machine_status_popup(self, response: bytes) -> None:
        """从串口响应中提取状态行并调度机器状态弹窗刷新。"""
        if not response:
            return

        # SN 录入：捕获小屏回读的 REPORT_SN_HWVERSION，供写入后比对 SN
        self._maybe_capture_sn_entry_response(response)

        def deliver_to_test_modules() -> None:
            """主线程分发测试数据，控制器回调可能更新 Qt 控件或启动 QTimer。"""
            # 生产测试需独立转发：PROBE / toolData / $$ 等常不带状态括号行
            module = getattr(self, "production_test_module", None)
            if module is not None and module.needs_serial_rx(response):
                try:
                    module.handle_serial_rx(response)
                except Exception:
                    pass
            # 一键自动化：PROBE / toolData / $$（软限位）需独立转发
            for attr in ("auto_test_runner_module", "regression_test_module"):
                runner = getattr(self, attr, None)
                if runner is not None and runner.needs_serial_rx(response):
                    try:
                        runner.handle_serial_rx(response)
                    except Exception:
                        pass
            # 分中Z压测：PROBE / $201 需独立转发（不走产测全局 dispatch）
            stress = getattr(self, "z_centering_stress_module", None)
            if stress is not None and stress.needs_serial_rx(response):
                try:
                    stress.handle_serial_rx(response)
                except Exception:
                    pass

        # 空闲周期上报不要每包都占 UI 派发；只有测试页声明需要时才回主线程。
        if self._test_modules_need_serial_rx(response):
            if threading.current_thread() is threading.main_thread():
                deliver_to_test_modules()
            else:
                self.run_on_ui(deliver_to_test_modules)

        from core.cnc4_protocol import extract_cnc4_bracket_status_line_from_rx
        from core.machine_status_parse import (
            build_machine_status_table_rows,
            merge_machine_status_snapshots,
            parse_machine_status_text,
            parse_merged_machine_status_from_rx,
        )

        bracket = extract_cnc4_bracket_status_line_from_rx(response)
        if not bracket:
            return
        self._last_status_rx_line = bracket.encode("utf-8")
        self._last_status_rx_mono = time.monotonic()
        parsed = parse_merged_machine_status_from_rx(response) or parse_machine_status_text(
            bracket
        )
        prev_status = ""
        prev_code = None
        try:
            from common.state import machstate, update_machstate_from_parsed

            prev_status = machstate.idle_status
            prev_code = machstate.alarm_code
            update_machstate_from_parsed(parsed)
        except Exception:
            pass
        self._maybe_auto_unlock_from_status(prev_status, parsed, prev_code=prev_code)
        self._queue_periodic_status_badge(parsed)
        self._sync_safety_mode_from_status_parsed(parsed)
        # 缺字段时沿用上一帧，避免主轴温度/倍率等行闪烁
        merged = merge_machine_status_snapshots(
            getattr(self, "_last_machine_status_parsed", None),
            parsed,
        )
        self._last_machine_status_parsed = merged
        self._queue_rate_override_toolbar(merged)
        rows = build_machine_status_table_rows(merged)
        if not rows:
            return
        rows_key = tuple(tuple(row) for row in rows)
        if rows_key == getattr(self, "_last_machine_status_rows_key", None):
            return
        self._last_machine_status_rows = rows
        self._last_machine_status_rows_key = rows_key
        self._pending_machine_status_rows = rows
        self._schedule_machine_status_popup_ui_refresh()

    def _queue_periodic_status_badge(self, parsed: dict) -> None:
        """周期上报有变化时排队刷新连接栏徽章。"""
        from core.machine_status_parse import format_periodic_status_badge

        badge = format_periodic_status_badge(parsed)
        if badge == getattr(self, "_last_periodic_status_badge", None):
            return
        if badge == getattr(self, "_pending_periodic_status_badge", None):
            return
        self._pending_periodic_status_badge = badge
        self._schedule_machine_status_popup_ui_refresh()

    def _apply_periodic_status_badge(self, text: str, kind: str) -> None:
        """更新连接栏周期状态文案与配色。"""
        label = getattr(self, "_periodic_status_label", None)
        if label is None:
            return
        label.setText(text)
        label.setToolTip(f"{text}\n周期上报设备状态，随 gRPC/串口实时刷新")
        label.setStyleSheet(status_badge_qss(kind))

    def _reset_rate_override_toolbar(self) -> None:
        """断开后清掉右上角进给/主轴倍率。"""
        self._last_rate_override_toolbar = None
        self._pending_rate_override_toolbar = None
        self._apply_rate_override_toolbar("进给倍率 —   主轴倍率 —   实际进给 —   主轴速度 —")

    def _queue_rate_override_toolbar(self, parsed: dict | None) -> None:
        """周期上报里的进给/主轴倍率有变化时，排队刷新右上角。"""
        from core.machine_status_parse import format_rate_override_toolbar

        text = format_rate_override_toolbar(parsed)
        if text == getattr(self, "_last_rate_override_toolbar", None):
            return
        if text == getattr(self, "_pending_rate_override_toolbar", None):
            return
        self._pending_rate_override_toolbar = text
        self._schedule_machine_status_popup_ui_refresh()

    def _apply_rate_override_toolbar(self, text: str) -> None:
        """更新连接栏右上角进给倍率、主轴倍率，以及 FS 的两个实际速度。"""
        label = getattr(self, "_rate_override_label", None)
        if label is None:
            return
        label.setText(text)

    def _schedule_machine_status_popup_ui_refresh(self) -> None:
        """合并机器状态/控制台坐标刷新请求，延迟回到 UI 线程更新。"""
        if getattr(self, "_machine_status_popup_ui_scheduled", False):
            return
        self._machine_status_popup_ui_scheduled = True

        def _flush() -> None:
            """主线程刷新已合并的机器状态弹窗、控制台坐标与右上角周期状态。"""
            self._machine_status_popup_ui_scheduled = False
            badge = getattr(self, "_pending_periodic_status_badge", None)
            if badge is not None:
                self._apply_periodic_status_badge(*badge)
                self._last_periodic_status_badge = badge
                self._pending_periodic_status_badge = None
            rate = getattr(self, "_pending_rate_override_toolbar", None)
            if rate is not None:
                self._apply_rate_override_toolbar(rate)
                self._last_rate_override_toolbar = rate
                self._pending_rate_override_toolbar = None
            popup = getattr(self, "_machine_status_popup", None)
            rows = getattr(self, "_pending_machine_status_rows", None)
            if popup is not None and popup.isVisible() and rows:
                popup.set_rows(rows)
                wd = getattr(self, "_ui_watchdog", None)
                if wd is not None:
                    wd.notify_activity()
            console = getattr(self, "_console_popup", None)
            if (
                console is not None
                and console.isVisible()
                and rows
                and hasattr(console, "set_status_rows")
            ):
                console.set_status_rows(rows)

        # 控制台坐标跟周期上报走：值变化时合并刷新，约 100ms 刷到 UI
        self.schedule_ui(100, _flush)

    def _ctx_clear_error_alarm_popups(self) -> None:
        """清空工具栏报警状态并关闭当前可见的错误/报警弹窗。"""
        self.unlock_status_var.set("")
        self.estop_status_var.set("")
        app = QApplication.instance()
        if app is not None:
            for w in app.topLevelWidgets():
                if isinstance(w, QMessageBox) and w.isVisible():
                    w.close()
        self.log("已清空工具栏报警状态并关闭错误/报警弹窗", level="INFO")

    def batch_send_payloads(self):
        """批量发送载荷数据（后台线程发令，避免阻塞 UI）。"""
        try:
            ch = self._main_control_sequence_channel_label()
            seq_var = self._get_main_control_sequence_var()
            current_seq = self.get_current_sequence()
            if current_seq is None:
                try:
                    current_seq = int(seq_var.get(), 16) % 256
                except ValueError:
                    try:
                        current_seq = int(seq_var.get()) % 256
                    except ValueError:
                        current_seq = 0
                        seq_var.set(f"{current_seq:X}")
                seq_note = f"从{ch}序号输入框获取: 0x{current_seq:02X}\n\n"
            else:
                seq_note = f"当前{ch}消息序列号: 0x{current_seq:02X} ({current_seq})\n\n"
            message_type = self.main_control_message_type_var.get()
            message_id = 0x01 if message_type == "队列消息" else 0x04
            payloads = [
                p.strip()
                for p in self.main_control_payload_text.toPlainText().strip().split("\n")
                if p.strip()
            ]
            if not payloads:
                self.main_control_result_text.clear()
                self.main_control_result_text.appendPlainText("没有有效的载荷数据\n")
                return

            def worker():
                """后台组帧并发送批量载荷。"""
                try:
                    parts: list[str] = [seq_note]
                    frame_header = b"\xFE\xFE"
                    frame_tail = b"\xFA"
                    combined_frame = b""
                    sequence = current_seq
                    for i, payload in enumerate(payloads):
                        if message_type == "队列消息":
                            payload = _append_grbl_line_terminator_if_needed(payload)
                        payload_bytes = payload.encode("utf-8")
                        frame = (
                            frame_header
                            + message_id.to_bytes(1, "big")
                            + sequence.to_bytes(1, "big")
                            + len(payload_bytes).to_bytes(1, "big")
                            + payload_bytes
                        )
                        crc = calculate_crc(frame)
                        frame = frame + crc.to_bytes(2, "big") + frame_tail
                        combined_frame += frame
                        hex_frame = " ".join(f"{b:02X}" for b in frame)
                        parts.append(
                            f"帧 {i + 1} (十六进制):\n{hex_frame}\n"
                            f"  消息序号: 0x{sequence:02X}\n"
                            f"  载荷: {payload!r}\n\n"
                        )
                        sequence = (sequence + 1) % 256
                    hex_combined = " ".join(f"{b:02X}" for b in combined_frame)
                    parts.append(f"组合帧 (十六进制):\n{hex_combined}\n\n")
                    success, response_info = self.serial_comm.send_command(combined_frame)
                    response = response_info.get("raw", b"") if success else b""
                    if response:
                        self.log(f"从send_command读取到批量发送响应数据: {response.hex().upper()}")
                        hex_response = " ".join(f"{b:02X}" for b in response)
                        parts.append(f"\n接收数据 (十六进制):\n{hex_response}\n\n")
                        self._parse_frame(response, "批量发送响应")
                    else:
                        self.log("未接收到批量发送响应数据")
                        parts.append("\n未收到响应\n")
                    parts.append(f"\n下次使用的{ch}序号: 0x{sequence:02X}\n")

                    def apply_ui():
                        """主线程刷新批量发送结果并更新序号。"""
                        self.main_control_result_text.clear()
                        self.main_control_result_text.appendPlainText("".join(parts))
                        self._set_main_control_sequence_value(sequence)

                    self._mc_ui(apply_ui)
                except Exception as e:
                    self.log(f"批量发送失败: {str(e)}")

                    def show_err():
                        """主线程弹出批量发送失败对话框。"""
                        QMessageBox.critical(self, "错误", f"批量发送失败: {str(e)}")

                    self._mc_ui(show_err)

            if not self._start_mainctl_io_worker("MainCtrlBatchSend", worker):
                return
        except Exception as e:
            self.log(f"批量发送失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"批量发送失败: {str(e)}")

    @staticmethod
    def _build_queue_frame_from_payload(payload: bytes, sequence: int) -> bytes:
        """按主控队列消息组 FE FE 帧（消息 ID 0x01）。"""
        if len(payload) > 255:
            raise ValueError(f"载荷超出255字节({len(payload)})")
        frame = bytearray(b"\xFE\xFE\x01")
        frame.append(sequence & 0xFF)
        frame.append(len(payload) & 0xFF)
        frame.extend(payload)
        crc = calculate_crc(frame)
        frame.extend(crc.to_bytes(2, byteorder="big"))
        frame.append(0xFA)
        return bytes(frame)

    def send_main_control_hex_payload(self) -> None:
        """主控测试：十六进制载荷封装为队列帧并发送。"""
        from ui.modules.efficiency_tools import EfficiencyToolsModule

        result_var = getattr(self, "main_control_hex_send_result_var", None)
        payload_var = getattr(self, "main_control_hex_payload_var", None)
        if result_var is None or payload_var is None:
            return
        try:
            data = EfficiencyToolsModule._parse_hex_bytes(payload_var.get())
        except Exception as e:
            result_var.set(f"解析失败: {e}")
            self.log(f"十六进制封装发送失败: {e}")
            return
        if not self.serial_comm.is_connected():
            result_var.set("未连接设备，请先连接串口或小屏")
            return
        if len(data) >= 9 and data[:2] == b"\xFE\xFE" and data[-1] == 0xFA:
            hex_cmd = " ".join(f"{b:02X}" for b in data)
            try:
                self.send_command(hex_cmd)
            except Exception as e:
                result_var.set(f"发送失败: {e}")
                self.log(f"十六进制整帧发送失败: {e}")
                return
            result_var.set(f"已原样发送完整帧（{len(data)} 字节）:\n{hex_cmd}")
            self.log(f"十六进制整帧已发送: {hex_cmd}")
            return
        try:
            seq = self._get_queue_sequence_value() & 0xFF
        except Exception:
            seq = 0
        try:
            preview = self._build_queue_frame_from_payload(data, seq)
        except Exception as e:
            result_var.set(f"组帧失败: {e}")
            return
        try:
            self.send_command(data)
        except Exception as e:
            result_var.set(f"发送失败: {e}")
            self.log(f"十六进制载荷发送失败: {e}")
            return
        frame_hex = " ".join(f"{b:02X}" for b in preview)
        payload_hex = " ".join(f"{b:02X}" for b in data)
        result_var.set(
            f"已封装发送 载荷{len(data)}字节 / 预览帧{len(preview)}字节\n"
            f"载荷: {payload_hex}\n"
            f"预览帧(序号0x{seq:02X}): {frame_hex}"
        )
        self.log(f"十六进制载荷已封装发送: payload_len={len(data)} preview={frame_hex}")
    
    def test_main_control_crc(self):
        """测试CRC校验"""
        try:
            # 获取测试配置
            message_type = self.main_control_message_type_var.get()
            # 从多行文本框获取第一行作为载荷
            payload = self.main_control_payload_text.toPlainText().strip().split('\n')[0].strip()
            sequence = self._get_main_control_sequence_value()
            
            # 确定消息ID
            if message_type == "队列消息":
                message_id = 0x01
            else:
                message_id = 0x04
            
            # 构建帧
            frame_header = b'\xFE\xFE'
            frame_tail = b'\xFA'
            
            # 处理载荷（队列消息：缺换行则补 \\n）
            if message_type == "队列消息":
                payload = _append_grbl_line_terminator_if_needed(payload)
            payload_bytes = payload.encode('utf-8')
            payload_length = len(payload_bytes)
            
            # 构建帧内容
            frame = frame_header
            frame += message_id.to_bytes(1, byteorder='big')
            frame += sequence.to_bytes(1, byteorder='big')
            frame += payload_length.to_bytes(1, byteorder='big')
            frame += payload_bytes
            
            # 计算正确CRC
            correct_crc = calculate_crc(frame)
            
            # 构建正确帧
            correct_frame = frame + correct_crc.to_bytes(2, byteorder='big') + frame_tail
            
            # 构建错误CRC帧
            wrong_crc = (correct_crc + 1) % 0xFFFF
            wrong_frame = frame + wrong_crc.to_bytes(2, byteorder='big') + frame_tail
            
            # 显示测试结果

            self.main_control_result_text.clear()
            
            # 显示正确帧
            correct_hex = ' '.join(f'{b:02X}' for b in correct_frame)
            self.main_control_result_text.appendPlainText( f"正确CRC帧 (十六进制):\n{correct_hex}\n\n")
            
            # 显示错误帧
            wrong_hex = ' '.join(f'{b:02X}' for b in wrong_frame)
            self.main_control_result_text.appendPlainText( f"错误CRC帧 (十六进制):\n{wrong_hex}\n\n")
            
            # 显示CRC信息
            self.main_control_result_text.appendPlainText( f"正确CRC: 0x{correct_crc:04X}\n")
            self.main_control_result_text.appendPlainText( f"错误CRC: 0x{wrong_crc:04X}\n")
            

            
        except Exception as e:
            self.log(f"测试CRC校验失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"测试CRC校验失败: {str(e)}")
    
    def parse_main_control_input(self):
        """解析输入指令"""
        try:
            # 获取输入的十六进制字符串
            input_hex = self.main_control_input_var.get().strip()
            
            # 转换为字节数据
            hex_bytes = input_hex.split()
            try:
                if len(hex_bytes) == 1 and len(hex_bytes[0]) % 2 == 0:
                    # 处理连续的十六进制字符串
                    hex_str = hex_bytes[0]
                    frame_data = bytes.fromhex(hex_str)
                else:
                    # 处理空格分隔的十六进制字符串
                    frame_data = bytes([int(b, 16) for b in hex_bytes])
            except ValueError:

                self.main_control_result_text.clear()
                self.main_control_result_text.appendPlainText( "解析失败: 输入的十六进制格式错误\n")

                return
            
            # 显示原始输入数据

            self.main_control_result_text.clear()
            
            hex_frame = ' '.join(f'{b:02X}' for b in frame_data)
            self.main_control_result_text.appendPlainText( f"输入指令 (十六进制):\n{hex_frame}\n\n")
            
            # 解析帧
            self._parse_frame(frame_data, "输入指令")
            

            
        except Exception as e:
            self.log(f"解析输入指令失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"解析输入指令失败: {str(e)}")
    
    def send_main_control_input_command(self):
        """发送输入指令（后台线程发令，避免阻塞 UI）。"""
        try:
            raw_send = bool(self.main_control_send_raw_var.get())
            input_hex = self.main_control_input_var.get().strip()
            import re

            frame_pattern = re.compile(r"(FE\s+FE.*?\s+FA)", re.DOTALL)
            frames = frame_pattern.findall(input_hex)
            if not frames:
                hex_bytes = input_hex.split()
                try:
                    bytes([int(b, 16) for b in hex_bytes])
                    frames = [input_hex]
                except ValueError:
                    self.main_control_result_text.clear()
                    self.main_control_result_text.appendPlainText(
                        "发送失败: 输入的十六进制格式错误\n"
                    )
                    return

            preamble = (
                "原样发送：按输入框十六进制直接下发，不修改序号与CRC，发送后不自增界面序号。\n\n"
                if raw_send
                else "自动模式：保留输入帧内序号字节，仅按载荷重算 CRC（错误则修正）；发送后按本帧序号自增界面序号。\n\n"
            )

            def worker():
                """后台解析并逐帧发送主控输入指令。"""
                try:
                    parts: list[str] = [preamble]
                    processed_frames = []
                    responses = []
                    last_next_seq = None
                    self._flush_serial_rx_buffer()

                    for i, frame_str in enumerate(frames):
                        hex_bytes = frame_str.split()
                        try:
                            frame_data = bytes([int(b, 16) for b in hex_bytes])
                        except ValueError:
                            parts.append(f"第 {i + 1} 条指令格式错误，跳过\n")
                            continue
                        if not (
                            len(frame_data) >= 9
                            and frame_data[0] == 0xFE
                            and frame_data[1] == 0xFE
                            and frame_data[-1] == 0xFA
                        ):
                            parts.append(f"第 {i + 1} 条指令格式错误，跳过\n")
                            continue
                        payload_length = frame_data[4]
                        expected_length = 8 + payload_length
                        if len(frame_data) != expected_length:
                            parts.append(f"第 {i + 1} 条指令长度错误，跳过\n")
                            continue

                        if raw_send:
                            parts.append(f"第 {i + 1} 条指令（原样发送）:\n")
                            if len(frame_data) > 3:
                                parts.append(f"帧内序号字节: 0x{frame_data[3]:02X}\n")
                            hex_frame = " ".join(f"{b:02X}" for b in frame_data)
                            parts.append(f"已发送指令: {hex_frame}\n")
                            success, response_info = self.serial_comm.send_command(frame_data)
                            response = response_info.get("raw", b"") if success else b""
                            if response:
                                hex_response = " ".join(f"{b:02X}" for b in response)
                                parts.append(f"收到响应: {hex_response}\n")
                                self._parse_frame(response, f"第 {i + 1} 条指令的响应")
                                responses.append(response)
                            else:
                                parts.append("未收到响应\n")
                            processed_frames.append(frame_data)
                            continue

                        seq_in_frame = frame_data[3]
                        frame_to_crc = frame_data[0:-3]
                        crc_calculated = calculate_crc(frame_to_crc)
                        crc_received = (frame_data[-3] << 8) | frame_data[-2]
                        parts.append(f"第 {i + 1} 条指令:\n")
                        parts.append(f"帧内序号字节: 0x{seq_in_frame:02X} ({seq_in_frame})\n")
                        if crc_received != crc_calculated:
                            frame_data = (
                                frame_data[0:-3]
                                + crc_calculated.to_bytes(2, byteorder="big")
                                + frame_data[-1:]
                            )
                            parts.append(
                                f"CRC已修正: 0x{crc_received:04X} → 0x{crc_calculated:04X}\n"
                            )
                        else:
                            parts.append(f"CRC与载荷一致: 0x{crc_calculated:04X}\n")
                        hex_frame = " ".join(f"{b:02X}" for b in frame_data)
                        parts.append(f"已发送指令: {hex_frame}\n")
                        if len(frame_data) >= 9:
                            success, response_info = self.serial_comm.send_command(frame_data)
                            response = response_info.get("raw", b"") if success else b""
                            if response:
                                hex_response = " ".join(f"{b:02X}" for b in response)
                                parts.append(f"收到响应: {hex_response}\n")
                                self._parse_frame(response, f"第 {i + 1} 条指令的响应")
                                responses.append(response)
                            else:
                                parts.append("未收到响应\n")
                        processed_frames.append(frame_data)
                        last_next_seq = (frame_data[3] + 1) % 256

                    if not processed_frames:
                        parts.append("没有有效的指令可以发送\n")
                    else:
                        parts.append(f"\n共发送 {len(processed_frames)} 条指令\n")
                        if responses:
                            parts.append(f"收到 {len(responses)} 条响应\n")

                    def apply_ui():
                        """主线程刷新输入指令发送结果并同步序号。"""
                        self.main_control_result_text.clear()
                        self.main_control_result_text.appendPlainText("".join(parts))
                        if (
                            not raw_send
                            and processed_frames
                            and last_next_seq is not None
                        ):
                            last_mid = processed_frames[-1][2]
                            ch = self._update_main_control_sequence_after_send(
                                last_next_seq, message_id=last_mid
                            )
                            self.main_control_result_text.appendPlainText(
                                f"\n界面{ch}序号已更新为下一序号: 0x{last_next_seq:02X}\n"
                            )

                    self._mc_ui(apply_ui)
                except Exception as e:
                    self.log(f"发送输入指令失败: {str(e)}")

                    def show_err():
                        """主线程弹出输入指令发送失败对话框。"""
                        QMessageBox.critical(self, "错误", f"发送输入指令失败: {str(e)}")

                    self._mc_ui(show_err)

            if not self._start_mainctl_io_worker("MainCtrlInputSend", worker):
                return
        except Exception as e:
            self.log(f"发送输入指令失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"发送输入指令失败: {str(e)}")

    def _is_main_control_realtime_message(self) -> bool:
        """判断主控测试当前选择的消息类型是否为实时消息。"""
        return (self.main_control_message_type_var.get() or "").strip() == "实时消息"

    def _main_control_sequence_channel_label(self) -> str:
        """返回当前主控消息序号通道的中文标签。"""
        return "实时" if self._is_main_control_realtime_message() else "队列"

    def _get_main_control_sequence_var(self) -> QtStringVar:
        """返回当前主控消息类型对应的序号变量。"""
        if self._is_main_control_realtime_message():
            return self.real_time_sequence_var
        return self.main_control_sequence_var

    def _get_main_control_sequence_value(self) -> int:
        """读取当前主控消息类型对应的序号值。"""
        if self._is_main_control_realtime_message():
            return self._get_realtime_sequence_value()
        return self._get_queue_sequence_value()

    def _set_main_control_sequence_value(self, seq: int) -> None:
        """写回当前主控消息类型对应的序号值。"""
        if self._is_main_control_realtime_message():
            self._set_realtime_sequence_value(seq)
        else:
            self._set_queue_sequence_value(seq)

    def _update_main_control_sequence_after_send(
        self, next_seq: int, *, message_id: int | None = None
    ) -> str:
        """按消息 ID 或当前单选类型，将「下一序号」写回对应输入框与 serial_comm。"""
        use_realtime = (
            (int(message_id) & 0xFF) in (0x04, 0x05)
            if message_id is not None
            else self._is_main_control_realtime_message()
        )
        if use_realtime:
            self._set_realtime_sequence_value(next_seq)
            return "实时"
        self._set_queue_sequence_value(next_seq)
        return "队列"

    def get_current_sequence(self):
        """获取当前消息类型对应的序列号（队列 / 实时）。"""
        try:
            return self._get_main_control_sequence_value()
        except Exception as e:
            self.log(f"获取序列号失败: {str(e)}")
            return None
    
    def _extract_sequence_error_expected_seq(self, response_data):
        """若响应中含「消息序号错误」(载荷首字节 0x03)，返回设备帧中的期望序号（帧内序号字节）。
        队列响应 0x02/0x03 与实时响应 0x05 均可能携带协议错误码 0x03。"""
        if not response_data:
            return None
        index = 0
        while index < len(response_data):
            if index + 1 < len(response_data) and response_data[index] == 0xFE and response_data[index + 1] == 0xFE:
                if index + 8 > len(response_data):
                    index += 2
                    continue
                payload_length = response_data[index + 4]
                expected_length = 8 + payload_length
                if index + expected_length > len(response_data):
                    index += 2
                    continue
                frame = response_data[index : index + expected_length]
                if frame[-1] != 0xFA:
                    index += 2
                    continue
                payload = frame[5 : 5 + payload_length]
                msg_id = frame[2]
                if payload_length > 0 and payload[0] == 0x03 and msg_id in (0x02, 0x03, 0x05):
                    return frame[3]
                index += expected_length
            else:
                index += 1
        return None

    def _mc_ui(self, fn) -> None:
        """主控测试结果/工具栏状态：后台线程安全更新 UI。"""
        if threading.current_thread() is threading.main_thread():
            try:
                fn()
            except RuntimeError:
                pass
        else:
            self.run_on_ui(fn)

    def _flush_serial_rx_buffer(self) -> None:
        """在 port_lock 下清空串口读缓冲（供后台主控发令前调用）。"""
        try:
            with self.serial_comm.port_lock:
                sp = getattr(self.serial_comm, "serial_port", None)
                if sp is None or not getattr(sp, "is_open", False):
                    return
                while getattr(sp, "in_waiting", 0) > 0:
                    sp.read(sp.in_waiting)
        except Exception:
            pass

    def _start_mainctl_io_worker(self, name: str, worker_fn) -> bool:
        """启动主控 IO 后台线程；已有任务时拒绝并发。"""
        if getattr(self, "_mainctl_io_busy", False):
            self.log("主控测试忙，请等待当前发送完成", level="WARNING")
            return False
        self._mainctl_io_busy = True

        def runner():
            """执行主控 IO 任务并在结束时清除忙标志。"""
            try:
                worker_fn()
            finally:
                self._mainctl_io_busy = False

        threading.Thread(target=runner, daemon=True, name=name).start()
        return True

    def _mc_append(self, text: str) -> None:
        """线程安全地向主控测试结果框追加文本。"""
        def apply():
            """主线程追加主控测试结果文本。"""
            if _widget_alive(self.main_control_result_text):
                self.main_control_result_text.appendPlainText(text)

        self._mc_ui(apply)

    def _mc_clear(self) -> None:
        """线程安全地清空主控测试结果框。"""
        def apply():
            """主线程清空主控测试结果文本。"""
            if _widget_alive(self.main_control_result_text):
                self.main_control_result_text.clear()

        self._mc_ui(apply)

    def _mc_set_var(self, var, value: str) -> None:
        """线程安全地更新主控相关 Qt 变量。"""
        def apply():
            """主线程写入 Qt 变量值。"""
            try:
                var.set(value)
            except RuntimeError:
                pass

        self._mc_ui(apply)

    def _toggle_safety_mode(self):
        """切换安全门防护（$49），按钮文案以固件回读为准。"""
        if not self.serial_comm.is_connected():
            QMessageBox.warning(self, "提示", "请先连接设备后再切换安全模式")
            return
        new_on = not bool(self._safety_mode_on)
        val = "1" if new_on else "0"
        # 先乐观刷新，随后用 $$ / 周期 MS.SA 纠正
        self._apply_safety_mode_ui(new_on)
        self._send_command_async(f"$49={val}")
        self.schedule_ui(600, self._refresh_safety_mode_from_device)

    def _apply_safety_mode_ui(self, on: bool) -> None:
        """更新顶部安全模式按钮文案（开/关）。"""
        self._safety_mode_on = bool(on)
        btn = getattr(self, "_safety_btn", None)
        if btn is None:
            return
        btn.setText(f"安全模式:{'开' if self._safety_mode_on else '关'}")

    @staticmethod
    def _dollar_value_as_on(raw: str | None) -> bool | None:
        """把 ``$49`` 字符串值解析为开/关；无法识别则 None。"""
        text = (raw or "").strip()
        if not text:
            return None
        try:
            return float(text) != 0.0
        except ValueError:
            low = text.lower()
            if low in ("on", "true", "yes", "开"):
                return True
            if low in ("off", "false", "no", "关"):
                return False
            return None

    def _sync_safety_mode_from_dollar_settings(self, values: dict[int, str] | None) -> None:
        """从 ``$$`` / ``$N=`` 解析结果同步顶部安全模式（$49）。"""
        if not values or 49 not in values:
            return
        on = self._dollar_value_as_on(values.get(49))
        if on is None:
            return

        def apply() -> None:
            """主线程按 $49 同步安全模式按钮。"""
            self._apply_safety_mode_ui(on)

        if threading.current_thread() is threading.main_thread():
            apply()
        else:
            self.run_on_ui(apply)

    def _sync_safety_mode_from_status_parsed(self, parsed: dict | None) -> None:
        """周期状态含 MS.SA 时同步安全模式按钮。"""
        if not isinstance(parsed, dict) or "SA" not in parsed:
            return
        try:
            on = int(parsed.get("SA")) != 0
        except (TypeError, ValueError):
            return
        expected = f"安全模式:{'开' if on else '关'}"
        btn = getattr(self, "_safety_btn", None)
        if btn is not None and (btn.text() or "") == expected:
            self._safety_mode_on = on
            return

        def apply() -> None:
            """主线程按状态 SA 位同步安全模式按钮。"""
            self._apply_safety_mode_ui(on)

        if threading.current_thread() is threading.main_thread():
            apply()
        else:
            self.run_on_ui(apply)

    def _refresh_safety_mode_from_device(self) -> None:
        """向设备查 ``$$``，用其中的 ``$49`` / ``$20`` 刷新安全模式与软限位按钮。"""
        if not self.serial_comm.is_connected():
            return

        def worker() -> None:
            """后台发送 $$ 并用 $49 / $20 刷新安全模式与软限位。"""
            try:
                resp = self.send_command(
                    "$$", quick_debug_ui=False, log_level="DEBUG"
                )
            except Exception as e:
                self.log(f"安全模式同步($$)失败: {e}", level="WARNING")
                return
            raw = resp if isinstance(resp, (bytes, bytearray)) else None
            if raw is None and isinstance(resp, str):
                raw = resp.encode("utf-8", errors="replace")
            if not raw:
                return
            from core.machine_param_settings import parse_dollar_settings_from_rx

            values = parse_dollar_settings_from_rx(bytes(raw))
            from core.machine_param_settings import remember_probe_spindle_offsets

            remember_probe_spindle_offsets(values)
            self._sync_safety_mode_from_dollar_settings(values)
            self._sync_soft_limit_from_dollar_settings(values)

        threading.Thread(
            target=worker, daemon=True, name="SafetyModeSync"
        ).start()

    def _toggle_soft_limit(self) -> None:
        """切换软限位（$20），按钮文案以固件回读为准。"""
        if not self.serial_comm.is_connected():
            QMessageBox.warning(self, "提示", "请先连接设备后再切换软限位")
            return
        new_on = not bool(self._soft_limit_on)
        val = "1" if new_on else "0"
        # 先乐观刷新，随后用 $$ 纠正
        self._apply_soft_limit_ui(new_on)
        self._send_command_async(f"$20={val}")
        self.schedule_ui(600, self._refresh_safety_mode_from_device)

    def _apply_soft_limit_ui(self, on: bool) -> None:
        """更新顶部软限位按钮文案（开/关）。"""
        self._soft_limit_on = bool(on)
        btn = getattr(self, "_soft_limit_btn", None)
        if btn is None:
            return
        btn.setText(f"软限位:{'开' if self._soft_limit_on else '关'}")

    def _sync_soft_limit_from_dollar_settings(self, values: dict[int, str] | None) -> None:
        """从 ``$$`` / ``$N=`` 解析结果同步顶部软限位（$20）。"""
        if not values or 20 not in values:
            return
        on = self._dollar_value_as_on(values.get(20))
        if on is None:
            return

        def apply() -> None:
            """主线程按 $20 同步软限位按钮。"""
            self._apply_soft_limit_ui(on)

        if threading.current_thread() is threading.main_thread():
            apply()
        else:
            self.run_on_ui(apply)

    def _auto_unlock_toggle_label(self) -> str:
        """顶部自动解锁开关文案。"""
        return f"自动解锁:{'开' if getattr(self, '_auto_unlock_enabled', False) else '关'}"

    def _apply_auto_unlock_ui(self, on: bool) -> None:
        """更新顶部自动解锁按钮文案。"""
        self._auto_unlock_enabled = bool(on)
        btn = getattr(self, "_auto_unlock_btn", None)
        if btn is None:
            return
        btn.setText(self._auto_unlock_toggle_label())

    def _toggle_auto_unlock(self) -> None:
        """顶部「自动解锁」开关：开=小屏软急停后自动发解锁。"""
        on = not bool(getattr(self, "_auto_unlock_enabled", False))
        self._apply_auto_unlock_ui(on)
        self.config_manager.set("ui.auto_unlock", on)
        self.config_manager.save_if_modified()
        self._sync_auto_unlock_executors()
        self.log(f"自动解锁已{'开启' if on else '关闭'}")
        if on:
            self._maybe_auto_unlock_if_currently_soft_estop()

    def _sync_auto_unlock_executors(self) -> None:
        """把顶部开关同步到会在报警沿上自动发 ``$X`` 的执行器。"""
        on = bool(getattr(self, "_auto_unlock_enabled", False))
        modules = (
            getattr(self, "production_test_module", None),
            getattr(self, "auto_test_runner_module", None),
            getattr(self, "regression_test_module", None),
        )
        for module in modules:
            executor = getattr(module, "_executor", None) if module is not None else None
            if executor is not None:
                executor.auto_unlock_enabled = on
        homing = getattr(self, "homing_test_module", None)
        travel = getattr(homing, "_travel_ctrl", None) if homing is not None else None
        executor = getattr(travel, "executor", None) if travel is not None else None
        if executor is not None:
            executor.auto_unlock_enabled = on

    def _maybe_auto_unlock_if_currently_soft_estop(self) -> None:
        """开关刚打开时，若当前已是软急停锁存则补发一次解锁。"""
        try:
            from common.state import machstate
        except Exception:
            return
        if not is_soft_estop_alarm(machstate.idle_status, machstate.alarm_code):
            return
        self._maybe_auto_unlock_from_status(
            "Ready",
            {
                "status": machstate.idle_status,
                "codeStatus": machstate.alarm_code,
            },
            prev_code=None,
        )

    def _maybe_auto_unlock_from_status(
        self,
        prev_status: str,
        parsed: dict | None,
        *,
        prev_code: int | None = None,
    ) -> None:
        """周期状态进入软急停锁存且开关开启时，异步发送解锁。"""
        if not getattr(self, "_auto_unlock_enabled", False):
            return
        if not isinstance(parsed, dict):
            return
        connected = False
        try:
            connected = bool(self.serial_comm.is_connected())
        except Exception:
            connected = False
        now = time.monotonic()
        if not should_auto_unlock_on_status(
            enabled=True,
            prev_status=prev_status,
            status=parsed.get("status"),
            code=parsed.get("codeStatus"),
            prev_code=prev_code,
            now_mono=now,
            last_unlock_mono=float(getattr(self, "_auto_unlock_last_mono", 0.0) or 0.0),
            unlock_busy=bool(getattr(self, "_unlock_busy", False)),
            connected=connected,
        ):
            return
        self._auto_unlock_last_mono = now
        code = parsed.get("codeStatus")
        if code is None:
            code = alarm_code_from_status(parsed.get("status"))
        self.log(f"自动解锁：检测到软急停 Alarm:{code if code is not None else 0}，发送解锁")
        self.run_on_ui(self.unlock_machine)

    def _toggle_packet_loss_monitor(self) -> None:
        """顶部「丢包率」开关：开=每30s查$PL写日志；关=停监控并写汇总。"""
        from utils.packet_loss_monitor import PacketLossMonitor

        mon = getattr(self, "_pl_monitor", None)
        if mon is not None and mon.running:
            path = mon.stop()
            self._pl_monitor = None
            self._pl_monitor_btn.setText("丢包率:关")
            if path:
                QMessageBox.information(
                    self,
                    "丢包率监控",
                    f"监控已关闭，汇总已保存：\n{path}",
                )
            return
        if not self.serial_comm.is_connected():
            QMessageBox.warning(self, "提示", "请先连接设备再开启丢包率监控")
            return

        def _send_pl(cmd: str):
            """丢包监控回调：发 $PL 且不刷快捷调试 UI。"""
            return self.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

        self._pl_monitor = PacketLossMonitor(
            send=_send_pl,
            log=self.log,
            log_dir=self._log_realtime_save_dir,
            interval_sec=30.0,
        )
        self._pl_monitor.start()
        self._pl_monitor_btn.setText("丢包率:开")

    def send_main_control_emergency_stop(self):
        """急停：实时消息 0x04，载荷 0x18（后台线程发令，避免阻塞 UI）。"""
        self._send_main_control_realtime_stop_async(
            0x18, title="急停", busy_attr="_estop_busy", thread_name="MainCtrlEstop"
        )

    def send_main_control_soft_stop(self):
        """缓停：实时消息 0x04，载荷 0x19（不报警；后台线程发令）。"""
        self._send_main_control_realtime_stop_async(
            0x19, title="缓停", busy_attr="_soft_stop_busy", thread_name="MainCtrlSoftStop"
        )

    def _send_main_control_realtime_stop_async(
        self, payload: int, *, title: str, busy_attr: str, thread_name: str
    ) -> None:
        """后台发送单字节实时停机类指令（急停 0x18 / 缓停 0x19）。"""
        if getattr(self, busy_attr, False):
            return
        if threading.current_thread() is not threading.main_thread():
            self._send_main_control_realtime_stop_worker(payload, title=title)
            return
        setattr(self, busy_attr, True)

        def worker():
            """后台发送实时停机指令并清除忙标志。"""
            try:
                self._send_main_control_realtime_stop_worker(payload, title=title)
            finally:
                setattr(self, busy_attr, False)

        threading.Thread(target=worker, daemon=True, name=thread_name).start()

    def _send_main_control_emergency_stop_worker(self):
        """兼容旧调用：急停 0x18。"""
        self._send_main_control_realtime_stop_worker(0x18, title="急停")

    def _send_main_control_realtime_stop_worker(self, payload: int, *, title: str):
        """实时停机工作线程：序号与「实时消息序号」一致，CRC 按帧重算。"""
        payload = int(payload) & 0xFF
        try:
            # 停机类指令不能排在 $H/$A 等长响应等待之后。
            self.serial_comm.interrupt_pending_response()
            self._mc_set_var(self.estop_status_var, "")
            self._mc_set_var(self.unlock_status_var, "")

            def build_frame(seq_byte):
                """按实时序号构建停机协议帧并重算 CRC。"""
                seq_byte &= 0xFF
                head = bytes([0xFE, 0xFE, 0x04, seq_byte, 0x01, payload])
                crc = calculate_crc(head)
                return head + bytes([(crc >> 8) & 0xFF, crc & 0xFF, 0xFA])

            self._mc_clear()
            try:
                seq = int(self.real_time_sequence_var.get(), 16) & 0xFF
            except ValueError:
                seq = 0
            self.serial_comm.realtime_sequence = seq
            self._mc_append(
                f"{title}：实时消息，载荷 0x{payload:02X}；当前实时序号 0x{seq:02X}\n\n"
            )
            max_attempts = 5

            for attempt in range(1, max_attempts + 1):
                frame = build_frame(seq)
                hex_frame = " ".join(f"{b:02X}" for b in frame)
                self._mc_append(f"第 {attempt} 次发送: {hex_frame}\n")

                success, response_info = self.serial_comm.send_command(frame)
                response = response_info.get("raw", b"") if success else b""
                err = (
                    response_info.get("error_code")
                    if success and isinstance(response_info, dict)
                    else None
                )

                if not response:
                    self._mc_append("未收到响应\n")
                    self._mc_set_var(self.estop_status_var, f"{title}失败（无响应）")
                    break

                hex_response = " ".join(f"{b:02X}" for b in response)
                self._mc_append(f"收到响应: {hex_response}\n")

                expected_seq = self._extract_sequence_error_expected_seq(response)
                if expected_seq is not None:
                    self._mc_append(
                        f"消息序号错误，已按设备提示将序号改为 0x{expected_seq:02X} 并重发\n\n"
                    )
                    self._mc_set_var(self.real_time_sequence_var, f"{expected_seq:X}")
                    self.serial_comm.realtime_sequence = expected_seq
                    seq = expected_seq
                    continue

                if err == 0x03:
                    self._mc_append("设备仍报告消息序号错误，无法解析期望序号\n")
                    self._mc_set_var(self.estop_status_var, f"{title}失败（序号错误）")
                    break

                self._mc_append("\n")
                self._parse_frame(response, f"{title}响应")
                next_seq = (seq + 1) % 256
                self._mc_set_var(self.real_time_sequence_var, f"{next_seq:X}")
                self.serial_comm.realtime_sequence = next_seq
                self._mc_set_var(self.estop_status_var, f"{title}成功")
                break
            else:
                self._mc_append(
                    f"\n已达最大重试次数 ({max_attempts})，请检查设备或先「校验序列号」\n"
                )
                self._mc_set_var(self.estop_status_var, f"{title}失败（重试超限）")

        except Exception as e:
            self.log(f"{title}发送失败: {str(e)}")

            def show_err():
                """主线程弹出停机发送失败提示。"""
                QMessageBox.critical(self, "错误", f"{title}发送失败: {str(e)}")

            self._mc_ui(show_err)

    def get_machine_info(self):
        """获取机器信息（后台线程发令，避免阻塞 UI）。"""
        try:
            try:
                sequence = int(self.real_time_sequence_var.get(), 16)
            except ValueError:
                sequence = 0
            from ui.modules.machine_info import build_get_machine_info_frame

            def worker():
                """后台发送获取机器信息并处理序号纠错重发。"""
                try:
                    parts: list[str] = []
                    frame = build_get_machine_info_frame(sequence)
                    command_hex = " ".join(f"{b:02X}" for b in frame)
                    parts.append(f"发送获取机器信息指令: {command_hex}\n")
                    success, response_info = self.serial_comm.send_command(frame)
                    response = response_info.get("raw", b"") if success else b""
                    if not response:
                        parts.append("未收到响应\n")

                        def apply_empty():
                            """主线程显示未收到机器信息响应。"""
                            self.main_control_result_text.clear()
                            self.main_control_result_text.appendPlainText("".join(parts))

                        self._mc_ui(apply_empty)
                        return

                    hex_response = " ".join(f"{b:02X}" for b in response)
                    parts.append(f"收到响应: {hex_response}\n")
                    self._parse_frame(response, "获取机器信息响应")
                    index = 0
                    while index < len(response):
                        if (
                            index + 1 < len(response)
                            and response[index] == 0xFE
                            and response[index + 1] == 0xFE
                        ):
                            if index + 8 >= len(response):
                                index += 2
                                continue
                            response_sequence = response[index + 3]
                            payload_length = response[index + 4]
                            expected_length = 8 + payload_length
                            if index + expected_length > len(response):
                                index += 2
                                continue
                            payload = response[index + 5 : index + 5 + payload_length]
                            frame_tail = response[index + 7 + payload_length]
                            if frame_tail != 0xFA:
                                index += 2
                                continue
                            if payload_length > 0 and payload[0] == 0x03:
                                correct_sequence = response_sequence
                                self._mc_set_var(
                                    self.real_time_sequence_var, f"{correct_sequence:X}"
                                )
                                parts.append(
                                    f"序列号错误，已自动更正为: 0x{correct_sequence:02X}\n"
                                )
                                frame2 = build_get_machine_info_frame(correct_sequence)
                                corrected_command_hex = " ".join(
                                    f"{b:02X}" for b in frame2
                                )
                                parts.append(f"重新发送指令: {corrected_command_hex}\n")
                                success2, response_info2 = self.serial_comm.send_command(
                                    frame2
                                )
                                response2 = (
                                    response_info2.get("raw", b"") if success2 else b""
                                )
                                if response2:
                                    hex_response2 = " ".join(
                                        f"{b:02X}" for b in response2
                                    )
                                    parts.append(f"收到响应: {hex_response2}\n")
                                    self._parse_frame(
                                        response2, "获取机器信息响应(重发后)"
                                    )
                            index += expected_length
                        else:
                            index += 1

                    def apply_ui():
                        """主线程刷新获取机器信息结果。"""
                        self.main_control_result_text.clear()
                        self.main_control_result_text.appendPlainText("".join(parts))

                    self._mc_ui(apply_ui)
                except Exception as e:
                    self.log(f"获取机器信息失败: {str(e)}")

                    def show_err():
                        """主线程弹出获取机器信息失败对话框。"""
                        QMessageBox.critical(self, "错误", f"获取机器信息失败: {str(e)}")

                    self._mc_ui(show_err)

            if not self._start_mainctl_io_worker("MainCtrlGetMachineInfo", worker):
                return
        except Exception as e:
            self.log(f"获取机器信息失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"获取机器信息失败: {str(e)}")

    def query_machine_parameters(self):
        """发送 ``$$`` 查询机器参数（后台线程发令，避免阻塞 UI）。"""
        from core.machine_param_settings import (
            format_machine_param_lines,
            iter_fe_fe_payload_text_lines,
        )

        try:
            msg_name = (self.main_control_message_type_var.get() or "").strip()
            if msg_name == "实时消息":
                mid = MESSAGE_TYPE_REALTIME
                seq_var = self.real_time_sequence_var
            else:
                mid = MESSAGE_TYPE_QUEUE
                seq_var = self.main_control_sequence_var
            try:
                initial_seq = int(seq_var.get(), 16) & 0xFF
            except ValueError:
                initial_seq = 0

            def worker():
                """后台发送 $$ 并解析机器参数表。"""
                try:
                    parts: list[str] = []
                    payload = b"$$"
                    self._flush_serial_rx_buffer()
                    max_attempts = 6
                    seq = initial_seq
                    for attempt in range(1, max_attempts + 1):
                        if mid == MESSAGE_TYPE_QUEUE:
                            self.serial_comm.queue_sequence = seq
                        else:
                            self.serial_comm.realtime_sequence = seq
                        frame = bytearray([0xFE, 0xFE, mid & 0xFF, seq & 0xFF, len(payload)])
                        frame.extend(payload)
                        crc = calculate_crc(bytes(frame))
                        frame.extend(crc.to_bytes(2, "big"))
                        frame.append(0xFA)
                        frame_b = bytes(frame)
                        hx = " ".join(f"{b:02X}" for b in frame_b)
                        parts.append(
                            f"机器参数查询（消息类型：{msg_name}，载荷 $$）\n"
                            f"第 {attempt} 次发送: {hx}\n\n"
                        )
                        success, response_info = self.serial_comm.send_command(frame_b)
                        response = response_info.get("raw", b"") if success else b""
                        if not response:
                            parts.append("未收到响应\n")

                            def apply_no_resp():
                                """主线程显示机器参数查询无响应。"""
                                self.main_control_result_text.clear()
                                self.main_control_result_text.appendPlainText("".join(parts))

                            self._mc_ui(apply_no_resp)
                            return
                        exp = self._extract_sequence_error_expected_seq(response)
                        if exp is not None:
                            parts.append(
                                f"消息序号错误，按设备期望将序号改为 0x{exp:02X} 后重试\n\n"
                            )
                            seq = exp
                            self._mc_set_var(seq_var, f"{exp:X}")
                            if mid == MESSAGE_TYPE_QUEUE:
                                self.serial_comm.queue_sequence = exp
                            else:
                                self.serial_comm.realtime_sequence = exp
                            continue
                        hex_resp = " ".join(f"{b:02X}" for b in response)
                        parts.append(f"收到响应: {hex_resp}\n\n")
                        self._parse_frame(response, "机器参数($$)响应")
                        parts.append("\n")
                        text_lines = iter_fe_fe_payload_text_lines(response)
                        parts.append(format_machine_param_lines(text_lines))
                        if mid == MESSAGE_TYPE_QUEUE:
                            if self.serial_comm.queue_sequence == seq:
                                self.serial_comm.queue_sequence = (seq + 1) % 256
                            next_s = self.serial_comm.queue_sequence
                            self._mc_set_var(self.main_control_sequence_var, f"{next_s:X}")
                        else:
                            if self.serial_comm.realtime_sequence == seq:
                                self.serial_comm.realtime_sequence = (seq + 1) % 256
                            next_s = self.serial_comm.realtime_sequence
                            self._mc_set_var(self.real_time_sequence_var, f"{next_s:X}")

                        def apply_ok():
                            """主线程刷新机器参数查询成功结果。"""
                            self.main_control_result_text.clear()
                            self.main_control_result_text.appendPlainText("".join(parts))
                            scroll_text_view(self.main_control_result_text)

                        self._mc_ui(apply_ok)
                        return
                    parts.append(
                        f"\n已达最大重试次数 ({max_attempts})，请检查「队列/实时消息序号」或串口。\n"
                    )

                    def apply_fail():
                        """主线程显示机器参数查询重试耗尽。"""
                        self.main_control_result_text.clear()
                        self.main_control_result_text.appendPlainText("".join(parts))
                        scroll_text_view(self.main_control_result_text)

                    self._mc_ui(apply_fail)
                except Exception as e:
                    self.log(f"机器参数查询失败: {str(e)}")

                    def show_err():
                        """主线程弹出机器参数查询失败对话框。"""
                        QMessageBox.critical(
                            self, "错误", f"机器参数查询失败: {str(e)}"
                        )

                    self._mc_ui(show_err)

            if not self._start_mainctl_io_worker("MainCtrlQueryParams", worker):
                return
        except Exception as e:
            self.log(f"机器参数查询失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"机器参数查询失败: {str(e)}")

    def _set_top_tool_number(self) -> None:
        """顶部「设置刀号」：发送 $200=N。"""
        raw = (self._top_tool_no_var.get() or "").strip()
        try:
            n = int(raw)
        except ValueError:
            QMessageBox.warning(self, "提示", "刀号须为整数")
            return
        n = max(0, min(n, 99))
        self._top_tool_no_var.set(str(n))
        if not self.serial_comm.is_connected():
            QMessageBox.warning(self, "提示", "请先连接串口或小屏 gRPC")
            return
        self._send_command_async(f"$200={n}")

    def _return_top_tool(self) -> None:
        """顶部「还刀」：发送 T0。"""
        if not self.serial_comm.is_connected():
            QMessageBox.warning(self, "提示", "请先连接串口或小屏 gRPC")
            return
        self._send_command_async("T0")

    def _send_top_toolbar_command(self) -> None:
        """顶部指令框：直接发送 M/$/G 等指令（小屏 gRPC 模式不经 FE FE 封装）。"""
        cmd = self._top_cmd_var.get().strip()
        if not cmd:
            return
        if not self.serial_comm.is_connected():
            QMessageBox.warning(self, "提示", "请先连接串口或小屏 gRPC")
            return
        self._send_command_async(cmd)

    def unlock_machine(self):
        """发送固定解锁帧（后台线程发令，避免阻塞 UI）。"""
        if getattr(self, "_unlock_busy", False):
            return
        if threading.current_thread() is not threading.main_thread():
            self._unlock_machine_worker()
            return
        self._unlock_busy = True

        def worker():
            """后台发送解锁指令，避免主线程等待串口响应。"""
            try:
                self._unlock_machine_worker()
            finally:
                self._unlock_busy = False

        threading.Thread(target=worker, daemon=True, name="MainCtrlUnlock").start()

    def _unlock_machine_worker(self):
        """解锁工作线程（与 config 中 COMMON_COMMANDS['解锁'] 一致）。"""
        try:
            self._mc_set_var(self.estop_status_var, "")
            self._mc_set_var(self.unlock_status_var, "")

            frame = _unlock_frame_bytes()
            fixed_command = " ".join(f"{b:02X}" for b in frame)

            self._mc_clear()
            retried_after_estop = False
            while True:
                self._mc_set_var(self.main_control_sequence_var, "0")
                self.serial_comm.queue_sequence = 0
                self._mc_append(f"解锁：固定帧\n发送: {fixed_command}\n\n")
                success, response_info = self.serial_comm.send_command(frame)
                response = response_info.get("raw", b"") if success else b""
                err = (
                    response_info.get("error_code")
                    if success and isinstance(response_info, dict)
                    else None
                )

                if not response:
                    self._mc_append("未收到响应\n")
                    self._mc_set_var(self.unlock_status_var, "解锁失败（无响应）")
                    self.log("发送解锁指令失败，未收到响应")
                    return

                hex_response = " ".join(f"{b:02X}" for b in response)
                self._mc_append(f"收到响应: {hex_response}\n")
                if err == 0x03:
                    if not retried_after_estop:
                        retried_after_estop = True
                        self._mc_append("设备报告消息序号错误，先发送急停，再重发解锁\n")
                        self.log("解锁失败：序号错误，执行「急停 -> 解锁」自动恢复")
                        self._send_main_control_emergency_stop_worker()
                        self._mc_append("\n急停已发送，开始重发解锁...\n\n")
                        continue
                    self._mc_append("设备仍报告消息序号错误\n")
                    self._mc_set_var(self.unlock_status_var, "解锁失败（序号错误）")
                    self.log("解锁失败：序号错误（急停后重试仍失败）")
                    return

                self._parse_frame(response, "解锁响应")
                self._mc_set_var(self.main_control_sequence_var, "1")
                self.serial_comm.queue_sequence = 1
                self._mc_set_var(self.unlock_status_var, "解锁成功")
                self.log("发送解锁指令成功")
                return

        except Exception as e:
            self.log(f"发送解锁指令失败: {str(e)}")

            def show_err():
                """主线程弹出解锁发送失败提示。"""
                QMessageBox.critical(self, "错误", f"发送解锁指令失败: {str(e)}")

            self._mc_ui(show_err)
    
    def check_input_crc(self):
        """校验输入指令的CRC值"""
        try:
            # 获取输入的十六进制字符串
            input_hex = self.main_control_input_var.get().strip()
            
            # 转换为字节数据
            hex_bytes = input_hex.split()
            try:
                frame_data = bytes([int(b, 16) for b in hex_bytes])
            except ValueError:
                self.main_control_result_text.clear()
                self.main_control_result_text.appendPlainText( "CRC校验失败: 输入的十六进制格式错误\n")
                return
            
            # 检查帧头和帧尾
            if not (len(frame_data) >= 9 and frame_data[0] == 0xFE and frame_data[1] == 0xFE and frame_data[-1] == 0xFA):
                self.main_control_result_text.clear()
                self.main_control_result_text.appendPlainText( "CRC校验失败: 帧格式错误，需要FE FE开头和FA结尾\n")
                return
            
            # 提取载荷长度
            payload_length = frame_data[4]
            
            # 计算期望的帧长度
            expected_length = 8 + payload_length
            
            # 检查帧长度
            if len(frame_data) != expected_length:
                self.main_control_result_text.clear()
                self.main_control_result_text.appendPlainText( f"CRC校验失败: 帧长度错误，期望 {expected_length} 字节，实际 {len(frame_data)} 字节\n")
                return
            
            # 提取CRC值（大端字节序）
            crc_received = (frame_data[-3] << 8) | frame_data[-2]
            
            # 计算CRC
            frame_to_crc = frame_data[0:-3]  # 不包括CRC和帧尾
            crc_calculated = calculate_crc(frame_to_crc)
            
            # 显示校验结果
            self.main_control_result_text.clear()
            self.main_control_result_text.appendPlainText( f"输入指令 (十六进制):\n{input_hex}\n\n")
            self.main_control_result_text.appendPlainText( f"CRC接收值: 0x{crc_received:04X}\n")
            self.main_control_result_text.appendPlainText( f"CRC计算值: 0x{crc_calculated:04X}\n")
            
            if crc_received == crc_calculated:
                self.main_control_result_text.appendPlainText( "CRC校验: 通过\n")
                self.main_control_result_text.appendPlainText( "\nCRC校验成功！\n")
            else:
                self.main_control_result_text.appendPlainText( "CRC校验: 失败\n")
                self.main_control_result_text.appendPlainText( "\nCRC校验失败，计算值与接收值不匹配\n")
                
                # 使用正确的CRC值重新构建帧
                corrected_frame = frame_data[:-3] + crc_calculated.to_bytes(2, byteorder='big') + frame_data[-1:]
                # 转换为十六进制字符串，每个字节之间有空格
                corrected_hex = ' '.join(f'{b:02X}' for b in corrected_frame)
                # 更新输入指令输入框
                self.main_control_input_var.set(corrected_hex)
                self.main_control_result_text.appendPlainText( f"\n已更新输入指令为正确的CRC值: {corrected_hex}\n")
                
            # 记录日志
            self.log(f"CRC校验输入指令: {input_hex}, 接收值: 0x{crc_received:04X}, 计算值: 0x{crc_calculated:04X}, 结果: {'通过' if crc_received == crc_calculated else '失败'}")
        except Exception as e:
            self.log(f"CRC校验失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"CRC校验失败: {str(e)}")
    

    def _trim_result_text_widget(self, text_widget, max_lines=1000):
        """限制多行 Text 行数，一次删掉溢出块，避免逐行 remove 卡死 UI。"""
        try:
            if not text_widget or not _widget_alive(text_widget):
                return
            overflow = _plain_text_line_count(text_widget) - max_lines
            if overflow <= 0:
                return
            cursor = text_widget.textCursor()
            cursor.beginEditBlock()
            try:
                cursor.movePosition(cursor.MoveOperation.Start)
                cursor.movePosition(
                    cursor.MoveOperation.NextBlock,
                    cursor.MoveMode.KeepAnchor,
                    overflow,
                )
                cursor.removeSelectedText()
            finally:
                cursor.endEditBlock()
        except RuntimeError:
            pass

    def insert_test_result_block(self, text_widget, body: str) -> None:
        """向「测试结果」类 ``QPlainTextEdit`` 追加一块正文，块首自动加毫秒时间戳。

        工作线程调用时经 ``run_on_ui`` 回主线程，避免跨线程直接写控件。
        """
        if not body:
            return
        if threading.current_thread() is not threading.main_thread():
            self.run_on_ui(self.insert_test_result_block, text_widget, body)
            return
        try:
            if not text_widget or not _widget_alive(text_widget):
                return
            # 非机器信息页：按统一策略剥离周期性 <Ready|MPos:...>，避免各业务模块刷屏
            if (
                not self._is_machine_info_result_widget(text_widget)
                and self._periodic_status_filter_enabled_cached
            ):
                body = self._strip_cnc_status_report_lines(body)
                if not body:
                    return
                # 去掉仅含「状态上报解析」标题的空块
                cleaned_lines = []
                skip_status_section = False
                for line in body.splitlines():
                    s = line.strip()
                    if s.startswith("状态上报解析"):
                        skip_status_section = True
                        continue
                    if skip_status_section:
                        if not s or s.startswith("===") or s.endswith(":") or s.startswith("已发送"):
                            skip_status_section = False
                            if s:
                                cleaned_lines.append(line)
                        continue
                    cleaned_lines.append(line)
                body = "\n".join(cleaned_lines).strip()
                if not body:
                    return
            text_widget.appendPlainText(test_result_timestamp_line() + body)
            scroll_text_view(text_widget)
        except RuntimeError:
            pass

    def _sent_sequence_for_response(self, p_frames: list | None, response_message_id: int):
        """根据响应消息类型，在已发送帧中查找与本次响应配对的序号（队列 0x02/0x03→已发 0x01，实时 0x05→已发 0x04）。"""
        if not p_frames:
            return None
        if response_message_id in (0x02, 0x03):
            want = 0x01
        elif response_message_id == 0x05:
            want = 0x04
        else:
            return None
        for pf in reversed(p_frames):
            if pf.get("message_id") == want:
                return pf.get("sequence")
        return None

    def _compose_sequence_error_notice(self, r_frames: list, p_frames: list | None) -> str | None:
        """接收帧含「消息序号错误」(载荷首字节 0x03) 时，生成测试结果说明：本次发送序号与设备期望序号。"""
        if not r_frames:
            return None
        blocks: list[str] = []
        pf = p_frames or []
        for fi in r_frames:
            mid = fi.get("message_id")
            plen = fi.get("payload_length", 0)
            payload = fi.get("payload") or b""
            if plen <= 0 or len(payload) < 1 or payload[0] != 0x03:
                continue
            if mid not in (0x02, 0x03, 0x05):
                continue
            correct = fi.get("sequence", 0) & 0xFF
            wrong = self._sent_sequence_for_response(pf, mid)
            if wrong is not None:
                wrong &= 0xFF
                self.log(
                    f"协议解析: 消息序号错误 — 本次发送序号 0x{wrong:02X}，设备期望序号 0x{correct:02X}"
                )
                blocks.append(
                    f"\n【序列号】消息序号错误：本次发送序号 0x{wrong:02X}，设备期望序号 0x{correct:02X}。"
                    f"已将对应「队列消息序号」或「实时消息序号」同步为设备期望值。"
                    f"若下一条仍失败，请确认固件期望的是「下一包序号」还是「本包重试同一序号」。\n"
                )
            else:
                self.log(
                    f"协议解析: 消息序号错误 — 设备期望序号 0x{correct:02X}（解析结果中无已发送帧对照）"
                )
                blocks.append(
                    f"\n【序列号】消息序号错误：设备期望序号 0x{correct:02X}。"
                    f"（当前解析批次未包含「已发送指令」，无法对照本次发送序号；若界面有单独展示已发帧，请与之核对。）"
                    f"若下一条仍失败，请确认固件期望的是「下一包序号」还是「本包重试同一序号」。\n"
                )
        return "".join(blocks) if blocks else None

    def _scan_fe_fe_buffer(self, data: bytes, *, ota_mirror: bool = False, quiet: bool = False):
        """从缓冲区解析所有 FE FE…FA 帧，返回 (frames_info, frame_count)。

        quiet=True 时热路径少打 log：仅保留 CRC/帧结构错误与序号纠错。
        """

        def _emit(msg, level="INFO"):
            """按普通日志或 OTA 镜像日志输出协议解析消息。"""
            if quiet and level == "INFO":
                return
            self.log(msg, level)
            if ota_mirror:
                self._append_ota_monitor_log(msg, level)

        frames_info = []
        index = 0
        frame_count = 0
        while index < len(data):
            # 寻找FE FE帧头
            if index + 1 < len(data) and data[index] == 0xFE and data[index + 1] == 0xFE:
                frame_count += 1
                
                # 检查最小帧长度
                if index + 8 >= len(data):
                    _emit(f"协议解析: 帧长度不足，当前位置: {index}, 剩余数据长度: {len(data) - index}")
                    index += 2  # 跳过当前FE FE
                    continue
                
                # 提取各个字段
                message_id = data[index + 2]
                sequence = data[index + 3]
                payload_length = data[index + 4]
                
                # 计算期望的帧长度
                expected_length = 8 + payload_length
                
                # 检查帧长度
                if index + expected_length > len(data):
                    _emit(f"协议解析: 帧长度不足，期望长度: {expected_length}, 剩余数据长度: {len(data) - index}")
                    index += 2  # 跳过当前FE FE
                    continue
                
                # 提取完整帧
                frame = data[index:index+expected_length]
                payload = frame[5:5+payload_length]
                # 大端字节序处理CRC（与发送时保持一致）
                crc_received = (frame[5+payload_length] << 8) | frame[5+payload_length+1]
                frame_tail = frame[5+payload_length+2]
                
                # 验证帧尾
                if frame_tail == 0xFA:
                    # 计算CRC
                    frame_to_crc = frame[0:5+payload_length]
                    crc_calculated = calculate_crc(frame_to_crc)
                    
                    # 验证CRC
                    crc_valid = (crc_received == crc_calculated)
                    
                    # 消息ID 与 节3.4 错码：与《CNC4.0 主控协议》3.2~3.4 一致（非单板外设协议）
                    message_type = main_ctrl_message_id_brief(message_id)
                    error_code = ""
                    if payload_length > 0:
                        pl_is_print = _payload_is_printable_ascii(payload)
                        el = main_ctrl_frame_error_string_for_test_result(
                            message_id, payload, pl_is_print
                        )
                        if el:
                            error_code = el
                    
                    # 解析载荷内容
                    payload_info = {}
                    payload_content = ""
                    if payload_length > 0:
                        try:
                            payload_str = payload.decode('utf-8')
                            # 检查是否为可打印字符
                            if all(32 <= ord(c) <= 126 or c in '\r\n\t' for c in payload_str):
                                payload_info['type'] = 'text'
                                payload_info['content'] = payload_str
                                payload_info['message_type'] = message_type
                                payload_content = payload_str
                                # 解析错误码、报警码、状态信息等...
                            else:
                                # 不可打印字符，显示为十六进制
                                hex_str = ' '.join(f'{b:02X}' for b in payload)
                                payload_info['type'] = 'hex'
                                payload_info['content'] = hex_str
                                payload_info['message_type'] = message_type
                                payload_content = f"[十六进制] {hex_str}"
                        except:
                            # 解码失败，显示为十六进制
                            hex_str = ' '.join(f'{b:02X}' for b in payload)
                            payload_info['type'] = 'hex'
                            payload_info['content'] = hex_str
                            payload_info['message_type'] = message_type
                            payload_content = f"[十六进制] {hex_str}"
                    
                    # 存储帧信息
                    frames_info.append({
                        'frame_count': frame_count,
                        'raw_frame': frame,
                        'message_id': message_id,
                        'message_type': message_type,
                        'sequence': sequence,
                        'payload_length': payload_length,
                        'payload': payload,
                        'payload_info': payload_info,
                        'crc_received': crc_received,
                        'crc_calculated': crc_calculated,
                        'crc_valid': crc_valid,
                        'frame_tail': frame_tail,
                        'error_code': error_code
                    })
                    
                    # 记录详细的解析结果到日志（quiet 热路径跳过 INFO）
                    if payload_content:
                        _emit(f"协议解析: 帧 {frame_count} - 载荷内容: {payload_content}")
                    if (
                        payload_info.get("type") == "text"
                        and payload_info.get("content")
                    ):
                        _aex = explain_cnc4_alarm_status_payload(
                            payload_info["content"]
                        )
                        if _aex:
                            _emit(
                                f"协议解析: 帧 {frame_count} - 报警/状态: {_aex}"
                            )
                    if not crc_valid:
                        _emit(f"协议解析: 帧 {frame_count} - CRC验证: 失败", "WARNING")
                    if error_code and "一切正常" not in error_code:
                        _emit(
                            f"协议解析: 帧 {frame_count} - 错误码: {error_code}",
                            "WARNING",
                        )
                    
                    # 消息序号错误（载荷首字节 0x03）：响应帧序号字节为设备期望序号；同步对应输入框（队列 0x02/0x03，实时 0x05）
                    if (
                        payload_length > 0
                        and payload[0] == 0x03
                        and message_id in (0x02, 0x03, 0x05)
                    ):
                        correct_sequence = sequence & 0xFF

                        def update_sequence(seq=correct_sequence, mid=message_id):
                            """主线程同步设备期望的队列或实时消息序号。"""
                            if mid == 0x05:
                                self.real_time_sequence_var.set(f"{seq:X}")
                                self.serial_comm.realtime_sequence = seq
                            else:
                                self.main_control_sequence_var.set(f"{seq:X}")
                                self.serial_comm.queue_sequence = seq

                        self.run_on_ui(update_sequence)
                    
                    # 移动到下一个帧
                    index += expected_length
                else:
                    _emit(f"协议解析: 帧尾错误，期望0xFA，实际0x{frame_tail:02X}")
                    index += 2  # 跳过当前FE FE
            else:
                index += 1  # 移动到下一个字节
        return frames_info, frame_count

    def _joined_payload_text_from_frames(self, frames_info: list) -> str:
        """拼接多帧载荷文本。`$A` 的 toolData 常超过单帧 255 字节，需拼接后再解析。"""
        parts: list[str] = []
        for frame_info in frames_info or []:
            pl_raw = frame_info.get("payload") or b""
            if not pl_raw:
                continue
            payload_info = frame_info.get("payload_info") or {}
            if payload_info.get("type") == "text" and payload_info.get("content"):
                parts.append(str(payload_info["content"]))
                continue
            try:
                parts.append(pl_raw.decode("utf-8", errors="replace"))
            except Exception:
                parts.append(pl_raw.decode("latin-1", errors="replace"))
        return "".join(parts)

    def _build_payload_summary_ui_block(
        self, *sections: tuple[str, list], omit_status_reports: bool = False
    ) -> str | None:
        """从多段帧列表抽取可展示载荷，生成顶部「载荷汇总」文本；无载荷时返回 None。

        sections: (区域标签, frames_info)，如 (\"已发送\", p_frames), (\"接收\", r_frames)。
        omit_status_reports: 为 True 时跳过周期性 <Ready|MPos:...> 状态行，避免业务结果框刷屏。
        """
        lines: list[str] = []
        for label, frames_info in sections:
            if not frames_info:
                continue
            saw_tool_data = False
            for i, frame_info in enumerate(frames_info):
                if frame_info.get("payload_length", 0) <= 0:
                    continue
                mid = int(frame_info.get("message_id", 0)) & 0xFF
                pl_raw = frame_info.get("payload") or b""
                payload_info = frame_info.get("payload_info") or {}
                typ = payload_info.get("type")
                if typ == "text":
                    raw = payload_info.get("content", "")
                    pl_disp = enrich_cnc4_alarm_lines(
                        enrich_grbl_error_lines(raw)
                    ).rstrip("\n")
                    if raw.strip().startswith("<") and raw.strip().endswith(">"):
                        if omit_status_reports:
                            continue
                        # 0x06 等状态行：协议表扩展字段
                        decomp = format_cnc4_status_full(raw)
                        if decomp:
                            lines.append(
                                f"【{label}·帧{i + 1}】 消息ID 0x{mid:02X} 状态上报(尖括号行)\n{decomp.rstrip()}"
                            )
                        else:
                            lines.append(f"【{label}·帧{i + 1}】 {pl_disp}")
                    else:
                        _aex = explain_cnc4_alarm_status_payload(raw)
                        if _aex:
                            lines.append(
                                f"【{label}·帧{i + 1}】 {pl_disp}\n  说明: {_aex}"
                            )
                        else:
                            lines.append(f"【{label}·帧{i + 1}】 {pl_disp}")
                    _tdd = format_tool_data_response(raw)
                    if _tdd:
                        saw_tool_data = True
                        lines.append(_tdd.rstrip("\n"))
                elif typ == "hex":
                    s34 = (
                        format_hex_payload_as_section34(mid, pl_raw)
                        if pl_raw
                        else None
                    )
                    if s34:
                        _tip = "应答载荷首字节(与整帧CRC行不同层)"
                        lines.append(
                            f"【{label}·帧{i + 1}】 {_tip}: {s34}  (原HEX: {payload_info.get('content', '')})"
                        )
                    else:
                        lines.append(
                            f"【{label}·帧{i + 1}】 [十六进制] {payload_info.get('content', '')}"
                        )
            # `$A` 读取全部刀信息：多帧拼接后再解析 toolData
            if not saw_tool_data:
                joined = self._joined_payload_text_from_frames(frames_info)
                _td_joined = format_tool_data_response(joined)
                if _td_joined:
                    lines.append(f"【{label}·拼接载荷】\n{_td_joined.rstrip()}")
        if not lines:
            return None
        return "=== 载荷汇总 ===\n" + "\n".join(lines) + "\n\n"

    def _append_frame_infos_to_ui(
        self,
        ui_updates,
        frames_info,
        sequence_error_notice,
        section_title,
        *,
        omit_payload_inline: bool = False,
        omit_status_reports: bool = False,
    ):
        """将解析后的帧列表格式化为「测试结果」文本并追加到 ui_updates。

        omit_payload_inline: 为 True 时表示已有顶部「载荷汇总」，不再输出本节逐帧明细
        （含「帧 N …」「CRC验证」「载荷/错误码」等），仅在有需要时追加序列号异常说明。
        omit_status_reports: 跳过周期性状态尖括号行展开，避免业务结果框刷屏。
        """
        if not frames_info:
            return
        if omit_payload_inline:
            if sequence_error_notice:
                ui_updates.append(sequence_error_notice)
            return
        # 显示帧的详细信息
        ui_updates.append(section_title)
        for i, frame_info in enumerate(frames_info):
            mid = frame_info.get("message_id", 0) & 0xFF
            plen = frame_info.get("payload_length", 0)
            seq = frame_info.get("sequence", 0) & 0xFF
            raw = frame_info.get("raw_frame")
            if raw is not None:
                _hex = " ".join(f"{b:02X}" for b in raw)
                ui_updates.append(
                    f"帧 {i + 1}  消息ID: 0x{mid:02X}  说明: {frame_info['message_type']}"
                    f"  序号: 0x{seq:02X}  载荷长: {plen}  帧尾: 0x{frame_info.get('frame_tail', 0):02X}\n"
                )
                ui_updates.append(f"  完整帧(HEX): {_hex}\n")
            else:
                ui_updates.append(
                    f"帧 {i + 1} (消息类型: {frame_info['message_type']}, 序列号: 0x{seq:02X})\n"
                )
            cr = int(frame_info.get("crc_received", 0)) & 0xFFFF
            cc = int(frame_info.get("crc_calculated", 0)) & 0xFFFF
            ui_updates.append(
                f"  CRC(收到): 0x{cr:04X}  CRC(本工具计算): 0x{cc:04X}  "
                f"验证: {'通过' if frame_info.get('crc_valid') else '失败'}\n"
            )
            
            # 显示载荷内容
            if frame_info['payload_length'] > 0:
                payload_info = frame_info['payload_info']
                ptype = payload_info.get('type')
                if ptype == 'text':
                    payload_str = payload_info['content']
                    is_status = (
                        payload_str.startswith('<')
                        and payload_str.endswith('>')
                        and self._is_cnc_status_report_line(payload_str)
                    )
                    if omit_status_reports and is_status:
                        ui_updates.append("  载荷: （已省略周期性状态上报）\n")
                    else:
                        pl_disp = enrich_cnc4_alarm_lines(
                            enrich_grbl_error_lines(payload_str)
                        ).rstrip("\n")
                        ui_updates.append(f"  载荷: {pl_disp}\n")
                else:
                    ui_updates.append(f"  载荷: {payload_info['content']}\n")
                # 文本载荷：报警 / Grbl error / 状态行（载荷正文在汇总时仍可在此显示解释）
                if ptype == 'text' and payload_info.get('content'):
                    payload_str = payload_info['content']
                    aex = explain_cnc4_alarm_status_payload(payload_str)
                    if aex:
                        ui_updates.append(f"  报警/状态说明: {aex}\n")
                    elif re.search(r"(?i)error:\s*\d+", payload_str):
                        # Grbl 文本 error:N，勿与队列协议首字节错误码(0x00–0x07)混用
                        m_err = re.search(r"(?i)error:\s*(\d+)", payload_str)
                        if m_err:
                            error_num = m_err.group(1)
                            error_explanation = get_grbl_error_explanation(error_num)
                            if error_explanation:
                                ui_updates.append(f"  错误解释: {error_explanation}\n")
                                self.log(f"协议解析: 帧 {i+1} - 错误解释: {error_explanation}")
                    elif payload_str.startswith('<') and payload_str.endswith('>'):
                        if not omit_status_reports:
                            status_decomp = format_cnc4_status_full(payload_str)
                            if status_decomp:
                                ui_updates.append("  载荷(0x06 等): 设备状态/心跳报告(尖括号格式)\n")
                                ui_updates.append(status_decomp)
                            else:
                                status_info = payload_str.strip("<>")
                                ui_updates.append(f"  状态信息: {status_info}\n")
                    _td = format_tool_data_response(payload_str)
                    if _td:
                        ui_updates.append(_td)
            else:
                ui_updates.append(f"  无载荷\n")
            
            # 节3.4：队列 0x02/0x03、实时 0x05 的载荷首字节为错码；0x06 可打印状态行不按此解释
            if frame_info.get("error_code"):
                ui_updates.append(f"  节3.4(应答载荷第1字节, 与「整帧CRC行」是两层): {frame_info['error_code']}\n")
            
            # 空行
            ui_updates.append("\n")

            # `$A` 等长 toolData：逐帧无法解析时，尝试拼接载荷；原始缓冲解析已在外层补充
            joined = self._joined_payload_text_from_frames(frames_info)
            _td_joined = format_tool_data_response(joined)
            if _td_joined and not any("toolData 解析" in (x or "") for x in ui_updates):
                ui_updates.append(_td_joined)
        
        if sequence_error_notice:
            ui_updates.append(sequence_error_notice)

    def _parse_frame(
        self,
        frame_data,
        frame_type,
        result_widget=None,
        *,
        prepend_frame_data=None,
        outer_preamble=None,
        between_prepend_and_response=None,
        tail_after_response=None,
    ):
        """主控 / 外设 / 单板等共用的 FE FE…FA 协议解析与「测试结果」展示（后台线程解析，主线程写控件）。

        帧含义与节3.4 错码见 `core.cnc4_protocol`（CNC4.0 主控协议测试文档 3.2~3.4，与单板外设 `single_board_protocol` 独立）。

        `result_widget` 为 None 时写入主控「测试结果」；否则写入传入的 Text（如外设右侧栏）。
        外设发送时可传 `prepend_frame_data` 为已发送完整帧字节，并配合 `outer_preamble` / `between_prepend_and_response`
        在响应解析前展示「=== 已发送指令 ===」载荷分解。"""
        out = result_widget if result_widget is not None else self.main_control_result_text
        fd = frame_data if frame_data else b""
        prep = prepend_frame_data if prepend_frame_data else b""
        if not fd and not prep:
            self.log("协议解析: 数据为空")

            def _empty_msg():
                """主线程显示协议解析空数据提示。"""
                try:
                    if out and _widget_alive(out):
                        self.insert_test_result_block(out, "解析失败: 数据为空\n")
                except RuntimeError:
                    pass

            self.run_on_ui(_empty_msg)
            return

        def parse_task():
            """后台解析协议帧，完成后通过 UI 线程写入结果框。"""
            parts = []
            if prep:
                parts.append(" ".join(f"{b:02X}" for b in prep))
            if fd:
                parts.append(" ".join(f"{b:02X}" for b in fd))
            raw_data_hex = " | ".join(parts) if parts else ""
            self.log(f"协议解析: 开始解析{frame_type}，原始数据: {raw_data_hex}")

            p_frames: list = []
            p_fc = 0
            r_frames: list = []
            r_fc = 0
            if prep:
                p_frames, p_fc = self._scan_fe_fe_buffer(prep)
            if fd:
                r_frames, r_fc = self._scan_fe_fe_buffer(fd)

            r_seq = self._compose_sequence_error_notice(r_frames, p_frames)

            omit_status = (
                self._periodic_status_filter_enabled_cached
                and not self._is_machine_info_result_widget(out)
            )
            payload_summary = self._build_payload_summary_ui_block(
                ("已发送", p_frames),
                ("接收", r_frames),
                omit_status_reports=omit_status,
            )
            # `$A`：协议逐帧常会因长度/帧尾误判丢掉 toolData；按效率页算法从原始缓冲再解析一次
            tool_data_from_rx = format_tool_data_from_rx(fd) if fd else None
            # 须保留「=== 所有帧 ===」逐帧字段（含 CRC、完整 HEX 等）；
            # 勿因有「载荷汇总」就省略，否则仅见简短一行易误以为未解析
            omit_inline = False

            ui_updates = []
            if payload_summary:
                ui_updates.append(payload_summary)
            if tool_data_from_rx and "toolData 解析" not in (payload_summary or ""):
                ui_updates.append(
                    "=== 读取全部刀信息 · 原始缓冲解析 ===\n"
                    + tool_data_from_rx.rstrip()
                    + "\n\n"
                )

            if outer_preamble:
                ui_updates.append(outer_preamble)

            total_fc = p_fc + r_fc
            if prep:
                self._append_frame_infos_to_ui(
                    ui_updates,
                    p_frames,
                    None,
                    "=== 已发送指令 ===\n",
                    omit_payload_inline=omit_inline,
                    omit_status_reports=omit_status,
                )

            if between_prepend_and_response:
                ui_updates.append(between_prepend_and_response)

            if fd:
                self._append_frame_infos_to_ui(
                    ui_updates,
                    r_frames,
                    r_seq,
                    "=== 所有帧 ===\n",
                    omit_payload_inline=omit_inline,
                    omit_status_reports=omit_status,
                )

            if tail_after_response:
                ui_updates.append(tail_after_response)

            if total_fc == 0:
                ascii_block = format_non_fefe_as_ascii(
                    fd, omit_ms_bit_decode=True
                ) or format_non_fefe_as_ascii(prep, omit_ms_bit_decode=True)
                if ascii_block:
                    preview = " ".join(
                        line[8:].strip()
                        for line in ascii_block.splitlines()
                        if line.startswith("  ASCII:")
                    )
                    if len(preview) > 800:
                        preview = preview[:800] + "…"
                    self.log(f"协议解析: 未找到FE FE帧头，按ASCII解释: {preview}")
                    ui_updates.append("=== ASCII 解释（无 FE FE 帧头）===\n" + ascii_block)
                else:
                    self.log("协议解析: 未找到FE FE开头的指令")
            else:
                self.log(f"协议解析: 完成解析，共找到{total_fc}个帧")

            if ui_updates:
                def update_ui():
                    """主线程追加协议解析结果并限制结果框长度。"""
                    try:
                        if not out or not _widget_alive(out):
                            return
                        self.insert_test_result_block(out, "".join(ui_updates))
                        self._trim_result_text_widget(out, 1000)
                    except RuntimeError:
                        pass

                self.run_on_ui(update_ui)

        import threading

        if threading.current_thread() is threading.main_thread():
            threading.Thread(target=parse_task, daemon=True).start()
        else:
            parse_task()

    def init_test_modules(self):
        """分帧初始化测试模块，避免首 tick 长时间占满主线程。"""
        self._deferred_module_steps = [
            self._init_peripheral_module,
            self._init_single_board_module,
            self._init_realtime_cmd_module,
            self._init_machine_modules,
            self._init_machine_params_module,
            self._init_ota_module,
            self._init_console_module,
            self._init_efficiency_module,
            self._init_production_module,
            self._init_chip_type_page,
            self._init_special_test_shell,
        ]
        self._run_next_deferred_module_step()

    def ensure_all_test_modules_ready(self) -> None:
        """自测/脚本用：等待分帧初始化完成并构建全部惰性子页。"""
        app = QApplication.instance()
        for _ in range(400):
            if app is not None:
                app.processEvents()
            steps = getattr(self, "_deferred_module_steps", None)
            if not steps:
                break
            time.sleep(0.01)
        self._ensure_tool_change_special_module()
        self._ensure_auto_test_runner_module()
        self._ensure_regression_module()
        self._ensure_wifi_stability_module()
        self._ensure_z_centering_stress_module()
        peri = getattr(self, "peripheral_test_module", None)
        if peri is not None:
            nb = getattr(peri, "peripheral_notebook", None)
            ensure = getattr(peri, "_ensure_peripheral_sub_tab_built", None)
            if nb is not None and callable(ensure):
                for i in range(nb.count()):
                    ensure(i)
                    if app is not None:
                        app.processEvents()
        prod = getattr(self, "production_test_module", None)
        if prod is not None:
            sub = getattr(prod, "_sub_tabs", None)
            ensure_sub = getattr(prod, "_ensure_sub_tab_built", None)
            if sub is not None and callable(ensure_sub):
                for i in range(sub.count()):
                    ensure_sub(i)
                    if app is not None:
                        app.processEvents()

    def _run_next_deferred_module_step(self) -> None:
        """弹出并执行下一步延迟模块初始化，余下步骤让出事件循环以免首屏卡顿。"""
        steps = getattr(self, "_deferred_module_steps", None)
        if not steps:
            return
        step = steps.pop(0)
        try:
            step()
        except Exception as exc:
            self.log(f"初始化测试模块失败 ({step.__name__}): {exc}", "ERROR")
        self._cap_window_minimum_to_screen()
        if steps:
            # 约一帧间隔，让出绘制与输入，窗口不会在加载期假死
            self.schedule_ui(16, self._run_next_deferred_module_step)

    def _init_special_test_shell(self) -> None:
        """专项测试外壳 + 回零页，以及顶层点检测试占位（换刀/WiFi/分中Z/点检首次进入再构建）。"""
        from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

        from ui.modules.homing_test import HomingTestModule

        shell = QWidget()
        self.notebook.addTab(shell, "专项测试")
        shell_l = QVBoxLayout(shell)
        shell_l.setContentsMargins(0, 0, 0, 0)
        shell_l.setSpacing(0)
        sub = QTabWidget()
        self._special_test_sub_notebook = sub
        shell_l.addWidget(sub)

        self.homing_test_module = HomingTestModule(
            self,
            self.notebook,
            self.send_command,
            self.serial_comm.is_connected,
            self.log,
        )
        self.homing_test_module.create_tab(sub)

        self._tool_change_special_placeholder = QWidget()
        sub.addTab(self._tool_change_special_placeholder, "换刀专项测试")
        self._wifi_stability_placeholder = QWidget()
        sub.addTab(self._wifi_stability_placeholder, "WiFi连断稳定性")
        self._z_centering_stress_placeholder = QWidget()
        sub.addTab(self._z_centering_stress_placeholder, "分中Z压测")
        self._regression_placeholder = QWidget()
        sub.addTab(self._regression_placeholder, "回归")
        sub.currentChanged.connect(self._on_special_test_sub_tab_changed)

        self._auto_test_runner_placeholder = QWidget()
        self.notebook.addTab(self._auto_test_runner_placeholder, "点检测试")

    def _on_special_test_sub_tab_changed(self, index: int) -> None:
        """专项测试子页切换时按需构建换刀/WiFi/分中Z压测页。"""
        sub = getattr(self, "_special_test_sub_notebook", None)
        if sub is None or index < 0:
            return
        try:
            name = sub.tabText(index)
        except RuntimeError:
            return
        if name == "换刀专项测试":
            self._ensure_tool_change_special_module()
        elif name == "回归":
            self._ensure_regression_module()
        elif name == "WiFi连断稳定性":
            self._ensure_wifi_stability_module()
        elif name == "分中Z压测":
            self._ensure_z_centering_stress_module()

    def _ensure_tool_change_special_module(self) -> None:
        """首次进入换刀专项页时再导入并构建 UI。"""
        placeholder = getattr(self, "_tool_change_special_placeholder", None)
        if placeholder is not None and placeholder.layout() is not None:
            return
        from ui.modules.tool_change_special_test import ToolChangeSpecialTestModule

        sub = getattr(self, "_special_test_sub_notebook", None)
        if sub is None:
            return
        if getattr(self, "tool_change_special_module", None) is None:
            self.tool_change_special_module = ToolChangeSpecialTestModule(
                self,
                self.notebook,
                self._send_command_async,
                self.serial_comm.is_connected,
                self.log,
            )
        self.tool_change_special_module.create_tab(sub, page=placeholder)

    def _ensure_auto_test_runner_module(self) -> None:
        """首次进入点检测试页时再导入并构建原自动化测试 UI。"""
        placeholder = getattr(self, "_auto_test_runner_placeholder", None)
        if placeholder is not None and placeholder.layout() is not None:
            return
        from ui.modules.auto_test_runner import AutoTestRunner

        if placeholder is None:
            return
        if getattr(self, "auto_test_runner_module", None) is None:
            self.auto_test_runner_module = AutoTestRunner(
                self,
                self.notebook,
                self._send_command_async,
                self.serial_comm.is_connected,
                self.log,
                categories=("刀库", "外设"),
            )
        self.auto_test_runner_module.create_tab(page=placeholder)

    def _ensure_regression_module(self) -> None:
        """首次进入专项测试「回归」页时再构建原理回归套件。"""
        placeholder = getattr(self, "_regression_placeholder", None)
        if placeholder is not None and placeholder.layout() is not None:
            return
        from ui.modules.auto_test_runner import AutoTestRunner

        sub = getattr(self, "_special_test_sub_notebook", None)
        if placeholder is None or sub is None:
            return
        if getattr(self, "regression_test_module", None) is None:
            self.regression_test_module = AutoTestRunner(
                self,
                self.notebook,
                self._send_command_async,
                self.serial_comm.is_connected,
                self.log,
                categories=("回归",),
                settings_group="regression",
            )
        self.regression_test_module.create_tab(page=placeholder)

    def _ensure_wifi_stability_module(self) -> None:
        """首次进入 WiFi 连断稳定性页时再导入并构建 UI。"""
        placeholder = getattr(self, "_wifi_stability_placeholder", None)
        if placeholder is not None and placeholder.layout() is not None:
            return
        from ui.modules.wifi_stability_test import WifiStabilityTestModule

        sub = getattr(self, "_special_test_sub_notebook", None)
        if sub is None:
            return
        if getattr(self, "wifi_stability_module", None) is None:
            self.wifi_stability_module = WifiStabilityTestModule(
                self,
                self.notebook,
                self.log,
            )
        self.wifi_stability_module.create_tab(sub, page=placeholder)

    def _ensure_z_centering_stress_module(self) -> None:
        """首次进入分中Z压测页时再导入并构建 UI。"""
        placeholder = getattr(self, "_z_centering_stress_placeholder", None)
        if placeholder is not None and placeholder.layout() is not None:
            return
        from ui.modules.z_centering_stress_test import ZCenteringStressTestModule

        sub = getattr(self, "_special_test_sub_notebook", None)
        if sub is None:
            return
        if getattr(self, "z_centering_stress_module", None) is None:
            self.z_centering_stress_module = ZCenteringStressTestModule(
                self,
                self.notebook,
                self._send_command_async,
                self.serial_comm.is_connected,
                self.log,
            )
        self.z_centering_stress_module.create_tab(sub, page=placeholder)

    def _init_peripheral_module(self) -> None:
        """延迟初始化外设测试页并挂到顶层标签。"""
        from ui.modules.peripheral_test import PeripheralTestModule

        self.peripheral_test_module = PeripheralTestModule(
            self, self.notebook, self._send_command_async, self.log
        )
        self.peripheral_test_module.create_peripheral_tab()

    def _init_realtime_cmd_module(self) -> None:
        """延迟初始化实时指令测试页并挂到顶层标签。"""
        from ui.modules.realtime_cmd_test import RealtimeCmdTestModule

        self.realtime_cmd_test_module = RealtimeCmdTestModule(
            self,
            self.notebook,
            self._send_command_async,
            self.log,
            is_connected=self.serial_comm.is_connected,
        )
        self.realtime_cmd_test_module.create_tab()

    def _init_machine_modules(self) -> None:
        """机器信息挂到顶层「机器」页（参数页下一帧再挂）。"""
        from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

        from ui.modules.machine_info import MachineInfoModule

        shell = QWidget()
        self.notebook.addTab(shell, "机器")
        shell_l = QVBoxLayout(shell)
        shell_l.setContentsMargins(0, 0, 0, 0)
        shell_l.setSpacing(0)
        sub = QTabWidget()
        self._machine_sub_notebook = sub
        shell_l.addWidget(sub)

        self.machine_info_module = MachineInfoModule(
            self, self.notebook, self._send_command_async, self.log
        )
        self.machine_info_module.create_tab(sub)

    def _init_machine_params_module(self) -> None:
        """挂载机器参数子页。"""
        from ui.modules.machine_params import MachineParamsModule

        sub = getattr(self, "_machine_sub_notebook", None)
        if sub is None:
            return
        self.machine_params_module = MachineParamsModule(
            self, self.notebook, self._send_command_async, self.log
        )
        self.machine_params_module.create_tab(sub)

    def _init_single_board_module(self) -> None:
        """延迟初始化单板测试页并挂到外设子标签。"""
        from ui.modules.single_board_test import SingleBoardTestModule

        self.single_board_module = SingleBoardTestModule(
            self, self.peripheral_test_module.peripheral_notebook, self._send_command_async, self.log
        )
        self.single_board_module.create_tab()

    def _init_ota_module(self) -> None:
        """延迟初始化 OTA 升级页并挂到顶层标签。"""
        from ui.modules.ota_upgrade import OTAUpgradeModule

        self.ota_upgrade_module = OTAUpgradeModule(
            self, self.notebook, self.serial_comm, self.log
        )

    def _init_console_module(self) -> None:
        """延迟创建控制台页（点动 / GCODE / 日志）。"""
        self.create_console_tab()

    def _init_efficiency_module(self) -> None:
        """延迟初始化效率工具页并挂到顶层标签。"""
        from ui.modules.efficiency_tools import EfficiencyToolsModule

        self.efficiency_tools_module = EfficiencyToolsModule(
            self, self.notebook, self.log
        )
        self.efficiency_tools_module.create_tab()

    def _init_production_module(self) -> None:
        """延迟初始化生产测试页（芯片类型页下一帧再挂）。"""
        from ui.modules.production_test import ProductionTestModule

        self.production_test_module = ProductionTestModule(
            self,
            self.notebook,
            self._send_command_async,
            self.serial_comm.is_connected,
            self.log,
        )
        self.production_test_module.create_tab()

    def _init_chip_type_page(self) -> None:
        """芯片类型一级页：复用产测烧录面板，避免再实例化一份。"""
        from ui.qt_style import PAD_PAGE, apply_compact_layout

        prod = getattr(self, "production_test_module", None)
        if prod is None:
            return
        chip_tab = QWidget(self.notebook)
        chip_lay = QVBoxLayout(chip_tab)
        apply_compact_layout(
            chip_lay, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])
        )
        self._chip_type_panel = prod._ensure_auto_burn()
        chip_lay.addWidget(self._chip_type_panel.build_chip_type_page(chip_tab), 1)
        self.notebook.addTab(chip_tab, "芯片类型")

    def create_console_tab(self):
        """创建控制台标签页"""
        from PySide6.QtWidgets import QSizePolicy

        from utils.sample_gcode import sample_display_names

        console_tab = QWidget()
        self.notebook.addTab(console_tab, "控制台")
        root = QVBoxLayout(console_tab)
        apply_compact_layout(root)

        main_row = QHBoxLayout()
        root.addLayout(main_row, stretch=1)

        # 左侧：控制台 / Gcode 子页
        left = QWidget()
        left_l = QVBoxLayout(left)
        left_l.setContentsMargins(0, 0, 0, 0)
        sub_notebook = QTabWidget()
        self._console_sub_notebook = sub_notebook
        left_l.addWidget(sub_notebook)
        left.setMinimumWidth(520)
        main_row.addWidget(left, stretch=3)

        # —— 点动子页：快捷指令 / 运动 ——
        control_tab = QWidget()
        sub_notebook.addTab(control_tab, "点动")
        control_l = QVBoxLayout(control_tab)
        apply_compact_layout(control_l, spacing=6)

        quick_gb = QGroupBox(control_tab, text="快捷指令")
        quick_row = QHBoxLayout(quick_gb)
        quick_row.setContentsMargins(8, 14, 8, 8)
        quick_row.setSpacing(6)
        quick_row.addWidget(
            QPushButton(
                control_tab,
                text="检查工件零位",
                command=lambda: self._send_command_async("G54 G90 G0 X0 Y0 Z10"),
                compact=True,
            )
        )
        quick_row.addWidget(
            QPushButton(
                control_tab,
                text="分中指令",
                command=lambda: self._send_command_async("G53 G90 G0 X-115 Y-70"),
                compact=True,
            )
        )
        quick_row.addStretch(1)
        control_l.addWidget(quick_gb)

        motion_gb = QGroupBox(control_tab, text="其他运动控制")
        motion_row = QHBoxLayout(motion_gb)
        motion_row.setContentsMargins(8, 14, 8, 8)
        motion_row.setSpacing(6)
        for label, cmd in (
            ("回零", "$H"),
            ("设置零点", "G92 X0 Y0 Z0"),
            ("设置X零点", "G10 L20 P1 X0"),
            ("设置Y零点", "G10 L20 P1 Y0"),
            ("设置Z零点", "G10 L20 P1 Z0"),
        ):
            motion_row.addWidget(
                QPushButton(
                    control_tab,
                    text=label,
                    command=lambda c=cmd: self._send_command_async(c),
                    compact=True,
                )
            )
        motion_row.addStretch(1)
        control_l.addWidget(motion_gb)
        control_l.addStretch(1)

        # —— Gcode 子页 ——
        gcode_tab = QWidget()
        sub_notebook.addTab(gcode_tab, "Gcode")
        gcode_l = QVBoxLayout(gcode_tab)
        apply_compact_layout(gcode_l, spacing=6)

        file_gb = QGroupBox(gcode_tab, text="文件与样例")
        file_g = compact_group_grid(QGridLayout(file_gb))
        file_g.addWidget(
            QPushButton(gcode_tab, text="导入GCODE文件", command=self.import_gcode_file, compact=True),
            0,
            0,
        )
        file_g.addWidget(
            QPushButton(gcode_tab, text="加载样例", command=self.load_sample_gcode, compact=True),
            0,
            1,
        )
        file_g.addWidget(
            QPushButton(gcode_tab, text="校验GCODE", command=self.validate_gcode_in_editor, compact=True),
            0,
            2,
        )
        self.analyze_gcode_btn = QPushButton(
            gcode_tab, text="检测分析", command=self.analyze_gcode_in_editor, compact=True
        )
        file_g.addWidget(self.analyze_gcode_btn, 0, 3)
        self.sample_gcode_combo = QComboBox(
            gcode_tab,
            values=sample_display_names(),
            width=28,
            state="readonly",
        )
        if self.sample_gcode_combo["values"]:
            self.sample_gcode_combo.current(0)
        file_g.addWidget(self.sample_gcode_combo, 1, 0, 1, 2)
        sample_tail = QHBoxLayout()
        sample_tail.setSpacing(6)
        sample_tail.addWidget(QLabel("行数"))
        self.simple_gcode_lines_var = QtStringVar(value="200")
        lines_edit = QLineEdit(gcode_tab, textvariable=self.simple_gcode_lines_var, width=7)
        tune_form_control(lines_edit, chars=5, fixed=True)
        sample_tail.addWidget(lines_edit)
        self.generate_simple_gcode_btn = QPushButton(
            gcode_tab, text="生成简单GCODE", command=self.generate_simple_gcode, compact=True
        )
        sample_tail.addWidget(self.generate_simple_gcode_btn)
        sample_tail.addStretch(1)
        sample_host = QWidget()
        sample_host.setLayout(sample_tail)
        file_g.addWidget(sample_host, 1, 2, 1, 2)

        debug_gb = QGroupBox(gcode_tab, text="调试台")
        debug_gb_l = QVBoxLayout(debug_gb)
        debug_gb_l.setContentsMargins(8, 14, 8, 8)
        debug_gb_l.setSpacing(6)
        from utils.debug_gcode import DEBUG_GCODE_SCRIPTS

        for spec in DEBUG_GCODE_SCRIPTS:
            row = QHBoxLayout()
            row.setSpacing(6)
            lbl = QLabel(spec.get("label", spec["id"]))
            lbl.setToolTip(spec.get("desc", ""))
            row.addWidget(lbl, stretch=1)
            row.addWidget(
                QPushButton(
                    gcode_tab,
                    text="测试",
                    command=lambda sid=spec["id"]: self._debug_gcode_test(sid),
                    primary=True,
                    compact=True,
                )
            )
            debug_gb_l.addLayout(row)
        debug_row = QHBoxLayout()
        self.debug_input_var = QtStringVar()
        debug_edit = QLineEdit(gcode_tab, textvariable=self.debug_input_var)
        debug_edit.setMinimumWidth(160)
        debug_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        debug_edit.setPlaceholderText("单行指令…")
        debug_row.addWidget(debug_edit, stretch=1)
        debug_row.addWidget(
            QPushButton(
                gcode_tab,
                text="发送",
                command=lambda: self._send_command_async(self.debug_input_var.get()),
                compact=True,
            )
        )
        debug_row.addWidget(
            QPushButton(
                gcode_tab,
                text="清除",
                command=lambda: self.debug_input_var.set(""),
                compact=True,
            )
        )
        debug_gb_l.addLayout(debug_row)

        file_debug_row = QHBoxLayout()
        file_debug_row.setSpacing(6)
        file_debug_row.addWidget(file_gb, stretch=3)
        file_debug_row.addWidget(debug_gb, stretch=2)
        gcode_l.addLayout(file_debug_row)

        # 换刀清理：仅保留实际生效的选项（去掉未接线的拟合/补偿勾选）
        strip_gb = QGroupBox(gcode_tab, text="换刀清理")
        strip_l = QHBoxLayout(strip_gb)
        strip_l.setContentsMargins(8, 14, 8, 8)
        strip_l.setSpacing(8)
        self.gcode_strip_m6_var = QtBooleanVar(value=True)
        strip_l.addWidget(
            QCheckBox(
                gcode_tab,
                text="删除 M6/M06",
                variable=self.gcode_strip_m6_var,
            )
        )
        self.gcode_strip_tonly_var = QtBooleanVar(value=True)
        strip_l.addWidget(
            QCheckBox(
                gcode_tab,
                text="删除仅 T 刀号行",
                variable=self.gcode_strip_tonly_var,
            )
        )
        self.gcode_strip_after_import_var = QtBooleanVar(value=False)
        strip_l.addWidget(
            QCheckBox(
                gcode_tab,
                text="导入后自动清理",
                variable=self.gcode_strip_after_import_var,
            )
        )
        self.strip_tool_change_btn = QPushButton(
            gcode_tab,
            text="立即清理",
            command=self.strip_tool_change_in_editor,
            compact=True,
        )
        strip_l.addWidget(self.strip_tool_change_btn)
        strip_l.addStretch(1)
        gcode_l.addWidget(strip_gb)

        gcode_content = QGroupBox(gcode_tab, text="GCODE内容")
        gcode_content_l = QVBoxLayout(gcode_content)
        apply_compact_layout(gcode_content_l, margins=(6, 12, 6, 6), spacing=4)
        gcode_split = QSplitter(Qt.Orientation.Horizontal)
        gcode_left = QWidget()
        gcode_left_l = QVBoxLayout(gcode_left)
        gcode_left_l.setContentsMargins(0, 0, 0, 0)
        gcode_left_l.addWidget(QLabel("源码", font=ui_font(9, bold=True)))
        gt_wrap, self.gcode_text = make_scroll_text(gcode_left, height_lines=18, mono_size=10)
        gcode_left_l.addWidget(gt_wrap, 1)
        gcode_right = QWidget()
        gcode_right_l = QVBoxLayout(gcode_right)
        gcode_right_l.setContentsMargins(0, 0, 0, 0)
        gcode_right_l.addWidget(QLabel("解释", font=ui_font(9, bold=True)))
        ge_wrap, self.gcode_explanation_text = make_scroll_text(
            gcode_right, height_lines=18, mono_size=10
        )
        gcode_right_l.addWidget(ge_wrap, 1)
        gcode_split.addWidget(gcode_left)
        gcode_split.addWidget(gcode_right)
        gcode_split.setStretchFactor(0, 1)
        gcode_split.setStretchFactor(1, 1)
        gcode_content_l.addWidget(gcode_split, 1)
        gcode_l.addWidget(gcode_content, stretch=1)

        self.gcode_text.textChanged.connect(self.update_gcode_explanation)
        self._gcode_explanation_version = 0
        self._gcode_explanation_debounce_id = None
        self._gcode_heavy_op_busy = False
        self._gcode_content_cache: str | None = None
        self._gcode_chunk_write_active = False

        # 右侧：进度日志 | 程序控制 | 反复测试（纵向分隔，避免挤成一团）
        right = QWidget()
        right_l = QVBoxLayout(right)
        right_l.setContentsMargins(0, 0, 0, 0)
        right_l.setSpacing(6)
        main_row.addWidget(right, stretch=2)

        right_split = QSplitter(Qt.Orientation.Vertical)
        right_l.addWidget(right_split, 1)

        progress_group = QGroupBox(right, text="加工进度 / 执行日志")
        progress_l = QVBoxLayout(progress_group)
        apply_compact_layout(progress_l, margins=(8, 14, 8, 8), spacing=4)
        self.progress_var = QtDoubleVar(value=0)
        self.progress_bar = QProgressBar(progress_group, variable=self.progress_var, maximum=100)
        self.progress_bar.setFixedHeight(14)
        self.progress_bar.setMinimumWidth(160)
        self.progress_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        progress_bar_row = QHBoxLayout()
        progress_bar_row.setContentsMargins(0, 0, 0, 0)
        progress_bar_row.setSpacing(8)
        self.progress_percent_var = QtStringVar(value="0%")
        progress_bar_row.addWidget(self.progress_bar, 1)
        progress_bar_row.addWidget(QLabel(progress_group, textvariable=self.progress_percent_var))
        progress_l.addLayout(progress_bar_row)

        progress_info = QHBoxLayout()
        self.gcode_estimated_time_var = QtStringVar(value="预计: 00:00:00")
        self.gcode_remaining_time_var = QtStringVar(value="剩余: 00:00:00")
        progress_info.addWidget(QLabel(progress_group, textvariable=self.gcode_remaining_time_var))
        progress_info.addWidget(QLabel(progress_group, textvariable=self.gcode_estimated_time_var))
        progress_info.addStretch(1)
        self.gcode_stop_reason_var = QtStringVar(value="停止原因: —")
        _stop_reason_lbl = QLabel(
            progress_group,
            textvariable=self.gcode_stop_reason_var,
        )
        _stop_reason_lbl.setObjectName("hintMuted")
        progress_info.addWidget(_stop_reason_lbl)
        progress_l.addLayout(progress_info)

        gx_wrap, self.gcode_execution_text = make_scroll_text(
            progress_group, height_lines=8, mono_size=10
        )
        progress_l.addWidget(gx_wrap, stretch=1)
        right_split.addWidget(progress_group)

        ctrl_host = QWidget()
        ctrl_l = QVBoxLayout(ctrl_host)
        ctrl_l.setContentsMargins(0, 0, 0, 0)
        ctrl_l.setSpacing(6)

        run_gb = QGroupBox(ctrl_host, text="程序控制")
        run_l = QVBoxLayout(run_gb)
        run_l.setContentsMargins(8, 14, 8, 8)
        run_l.setSpacing(6)
        run_specs = (
            ("运行程序", lambda: self._send_command_async("$BS"), False),
            ("执行GCODE", self.execute_gcode, True),
            ("停止GCODE", self.stop_gcode_execution, False),
            ("加工中暂停", self.on_gcode_pause_during_machining, False),
            ("加工暂停后开始", lambda: self._send_command_async("~"), False),
            ("gcode结束", self.on_gcode_end_button, False),
        )
        run_grid = QGridLayout()
        run_grid.setHorizontalSpacing(8)
        run_grid.setVerticalSpacing(6)
        for i, (label, handler, is_primary) in enumerate(run_specs):
            btn = QPushButton(
                run_gb,
                text=label,
                command=handler,
                primary=is_primary,
                compact=not is_primary,
            )
            if not is_primary:
                tune_push_button(btn, role="compact")
            run_grid.addWidget(btn, i // 3, i % 3)
        run_l.addLayout(run_grid)
        ctrl_l.addWidget(run_gb)

        # 反复开始/结束：独立区块，不嵌套在程序控制里
        self._console_cycle_stop = threading.Event()
        self._console_cycle_stop.set()
        self._console_cycle_gen = 0
        self._console_cycle_thread = None
        cycle_gb = QGroupBox(ctrl_host, text="反复开始/结束加工（$BS / $BE）")
        cycle_l = QVBoxLayout(cycle_gb)
        cycle_l.setContentsMargins(8, 14, 8, 8)
        cycle_l.setSpacing(4)
        cycle_row = QHBoxLayout()
        cycle_row.setSpacing(6)
        cycle_row.addWidget(QLabel(cycle_gb, text="间隔(ms)"))
        self.console_pause_resume_interval_var = QtStringVar(value="2000")
        cycle_interval_edit = QLineEdit(
            cycle_gb, textvariable=self.console_pause_resume_interval_var, width=8
        )
        tune_form_control(cycle_interval_edit, chars=6, fixed=True)
        cycle_interval_edit.setToolTip("交替发送队列 $BS / $BE 的间隔，最小 100ms；不发实时指令")
        cycle_row.addWidget(cycle_interval_edit)
        cycle_row.addWidget(QLabel(cycle_gb, text="次数"))
        self.console_pause_resume_count_var = QtStringVar(value="0")
        cycle_count_edit = QLineEdit(
            cycle_gb, textvariable=self.console_pause_resume_count_var, width=6
        )
        tune_form_control(cycle_count_edit, chars=5, fixed=True)
        cycle_count_edit.setToolTip("完整「$BS→$BE」轮数；0=无限直到停止")
        cycle_row.addWidget(cycle_count_edit)
        self._console_cycle_start_btn = QPushButton(
            cycle_gb,
            text="开始测试",
            command=self._start_console_pause_resume_cycle,
            primary=True,
        )
        self._console_cycle_stop_btn = QPushButton(
            cycle_gb,
            text="停止",
            command=self._stop_console_pause_resume_cycle,
            compact=True,
        )
        self._console_cycle_stop_btn.setEnabled(False)
        cycle_row.addWidget(self._console_cycle_start_btn)
        cycle_row.addWidget(self._console_cycle_stop_btn)
        cycle_row.addStretch(1)
        cycle_l.addLayout(cycle_row)
        self.console_pause_resume_status_var = QtStringVar(value="状态: 空闲")
        cycle_l.addWidget(QLabel(cycle_gb, textvariable=self.console_pause_resume_status_var))
        ctrl_l.addWidget(cycle_gb)
        ctrl_l.addStretch(1)
        right_split.addWidget(ctrl_host)
        right_split.setStretchFactor(0, 3)
        right_split.setStretchFactor(1, 2)
        right_split.setSizes([360, 240])

        from ui.modules.screen_file_transfer import ScreenFileTransferModule

        self.screen_file_transfer_module = ScreenFileTransferModule(
            self, self.serial_comm, self.log
        )
        self.screen_file_transfer_module.create_tab(sub_notebook)

    def _debug_gcode_test(self, script_id: str) -> None:
        """调试台：加载预置 G-code 并逐行执行（等同点「执行GCODE」）。"""
        from utils.debug_gcode import load_debug_gcode

        try:
            content, path, spec = load_debug_gcode(script_id)
        except (FileNotFoundError, ValueError) as e:
            QMessageBox.critical(self, "调试台", str(e))
            self.log(f"调试台加载失败: {e}", level="ERROR")
            return
        self._set_gcode_editor_content(content)
        self.log(
            f"调试台已加载「{spec.get('label', script_id)}」: {path.name}，开始发送 GCODE",
            level="GCODE",
        )
        self.execute_gcode()

    def load_sample_gcode(self):
        """从 samples/gcode 加载内置真实 G-code 样例。"""
        combo = getattr(self, "sample_gcode_combo", None)
        if combo is None:
            QMessageBox.information(self, "提示", "无可用样例")
            return
        choice = combo.get().strip()
        if not choice:
            QMessageBox.warning(self, "提示", "请先选择样例")
            return
        try:
            from utils.sample_gcode import read_sample_gcode

            content, path = read_sample_gcode(choice)
            if self.gcode_strip_after_import_var.get():
                from utils.gcode_strip import strip_tool_change_from_gcode

                content, n_rem, n_mod = strip_tool_change_from_gcode(
                    content,
                    strip_m6=self.gcode_strip_m6_var.get(),
                    strip_standalone_t=self.gcode_strip_tonly_var.get(),
                )
                if n_rem or n_mod:
                    self.log(
                        f"样例已清理换刀相关：删除 {n_rem} 行，改写 {n_mod} 行",
                        level="GCODE",
                    )
            self._set_gcode_editor_content(content)
            self.log(f"已加载 GCODE 样例: {path.name}", level="GCODE")
        except FileNotFoundError as e:
            QMessageBox.critical(self, "错误", str(e))
        except Exception as e:
            QMessageBox.critical(self, "错误", str(e))
            self.log(f"加载 GCODE 样例失败: {e}", level="ERROR")

    def import_gcode_file(self):
        """导入 GCODE 文件（后台读盘与换刀清理，主线程分块写入编辑器）。"""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择GCODE文件",
            "",
            "GCODE文件 (*.nc *.gcode *.txt);;所有文件 (*.*)",
        )
        if not file_path:
            return
        if not self._begin_gcode_heavy_op():
            return
        strip_after = self.gcode_strip_after_import_var.get()
        strip_m6 = self.gcode_strip_m6_var.get()
        strip_tonly = self.gcode_strip_tonly_var.get()
        self.log("导入GCODE：后台读取文件…", level="GCODE")

        def worker() -> None:
            """后台读取并可选清理 GCODE 文件内容。"""
            err: BaseException | None = None
            content = ""
            strip_msg = ""
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read()
                if strip_after:
                    from utils.gcode_strip import strip_tool_change_from_gcode

                    content, n_rem, n_mod = strip_tool_change_from_gcode(
                        content,
                        strip_m6=strip_m6,
                        strip_standalone_t=strip_tonly,
                    )
                    strip_msg = (
                        f"导入后已清理换刀相关：删除 {n_rem} 行，改写 {n_mod} 行"
                    )
            except BaseException as e:
                err = e

            def apply() -> None:
                """主线程写入导入后的 GCODE 内容并收尾状态。"""
                if err is not None:
                    self._finish_gcode_heavy_op()
                    self.log(f"导入GCODE文件失败: {err}", level="ERROR")
                    return
                try:
                    pending = self._set_gcode_editor_content(content)
                except RuntimeError:
                    self._finish_gcode_heavy_op()
                    return

                def _done() -> None:
                    """导入写入完成后记录清理和导入结果。"""
                    if strip_msg:
                        self.log(strip_msg, level="GCODE")
                    self.log(f"导入GCODE文件成功: {file_path}", level="GCODE")

                if pending:
                    self._gcode_post_write_callback = _done
                else:
                    self._finish_gcode_heavy_op()
                    _done()

            self.run_on_ui(apply)

        threading.Thread(target=worker, daemon=True, name="GcodeImport").start()

    def strip_tool_change_in_editor(self):
        """按当前勾选项从编辑器中移除换刀指令（后台执行，适合大文件）。"""
        if not self._begin_gcode_heavy_op():
            return
        self.log("换刀清理：准备数据…", level="GCODE")
        self.schedule_ui(0, self._strip_tool_change_start)

    def _strip_tool_change_start(self) -> None:
        """主线程读取编辑器内容并启动后台换刀清理。"""
        try:
            text = self._get_gcode_text_for_processing()
        except Exception as e:
            self._finish_gcode_heavy_op()
            QMessageBox.critical(self, "错误", str(e))
            self.log(f"换刀清理失败: {e}", level="ERROR")
            return

        strip_m6 = self.gcode_strip_m6_var.get()
        strip_tonly = self.gcode_strip_tonly_var.get()
        self.log("换刀清理：后台处理中…", level="GCODE")

        def worker() -> None:
            """后台执行换刀清理，避免大文件处理阻塞 UI。"""
            err: BaseException | None = None
            new_t = ""
            n_rem = n_mod = 0
            try:
                from utils.gcode_strip import strip_tool_change_from_gcode

                src = text[:-1] if text.endswith("\n") else text
                new_t, n_rem, n_mod = strip_tool_change_from_gcode(
                    src,
                    strip_m6=strip_m6,
                    strip_standalone_t=strip_tonly,
                )
            except BaseException as e:
                err = e

            def apply() -> None:
                """主线程写回换刀清理结果并恢复重操作状态。"""
                if err is not None:
                    self._finish_gcode_heavy_op()
                    QMessageBox.critical(self, "错误", str(err))
                    self.log(f"换刀清理失败: {err}", level="ERROR")
                    return
                try:
                    pending = self._set_gcode_editor_content(new_t)
                except RuntimeError:
                    self._finish_gcode_heavy_op()
                    return

                def _done() -> None:
                    """换刀清理写入完成后记录结果并提示用户。"""
                    self.log(
                        f"换刀相关清理完成：删除 {n_rem} 行，改写 {n_mod} 行",
                        level="GCODE",
                    )
                    QMessageBox.information(
                        self,
                        "清理完成",
                        f"已删除 {n_rem} 行，改写 {n_mod} 行。",
                    )

                if pending:
                    self._gcode_post_write_callback = _done
                else:
                    self._finish_gcode_heavy_op()
                    _done()

            self.run_on_ui(apply)

        threading.Thread(target=worker, daemon=True, name="GcodeStrip").start()

    def generate_simple_gcode(self):
        """使用 gscrib/标准库 random 生成简单 G 代码（不显式 G90，运动为 G91 无 G0；XY 见 utils.random_gcode_gen）；行数由输入框指定。

        生成在后台线程执行，避免 gscrib 循环阻塞 Tk 主线程导致界面「未响应」。"""
        if getattr(self, "_simple_gcode_gen_busy", False):
            self.log("生成简单GCODE 正在进行，请稍候", level="GCODE")
            return
        raw = (self.simple_gcode_lines_var.get() or "200").strip()
        try:
            n_lines = int(raw)
        except ValueError:
            QMessageBox.critical(self, "错误", "行数请输入整数")
            return
        if n_lines < 1:
            QMessageBox.critical(self, "错误", "行数至少为 1")
            return
        if n_lines > 100_000:
            QMessageBox.critical(self, "错误", "行数过大（最大 100000）")
            return

        self._simple_gcode_gen_busy = True
        btn = getattr(self, "generate_simple_gcode_btn", None)
        if btn is not None:
            btn.setEnabled(False)
        self.log("生成简单GCODE：后台计算中…", level="GCODE")

        def worker():
            """后台生成简单 GCODE，避免生成过程阻塞 UI。"""
            err: BaseException | None = None
            gcode: str | None = None
            count = 0
            try:
                from utils.gcode_third_party import generate_gcode_program

                gcode = generate_gcode_program(n_lines, seed=None)
                count = len(gcode.splitlines())
            except BaseException as e:
                err = e

            def apply():
                """主线程写入生成的 GCODE 并恢复生成按钮。"""
                self._simple_gcode_gen_busy = False
                if btn is not None:
                    btn.setEnabled(True)
                if err is not None:
                    self.log(f"生成简单GCODE失败: {err!s}", level="ERROR")
                    return
                try:
                    self._set_gcode_editor_content(gcode or "")
                except RuntimeError:
                    return
                self.log(
                    f"生成简单GCODE成功（gscrib 优先，否则标准库 random；共 {count} 行）",
                    level="GCODE",
                )

            self.run_on_ui(apply)

        threading.Thread(target=worker, daemon=True, name="SimpleGcodeGen").start()

    def validate_gcode_in_editor(self):
        """使用 pygcode 校验当前编辑器中的 G 代码（后台执行，不阻塞 UI）。"""
        import threading

        text = self.gcode_text.toPlainText()
        self.log("GCODE 校验：后台计算中…", level="GCODE")

        def worker():
            """后台校验编辑器中的 GCODE 文本。"""
            try:
                from utils.gcode_third_party import validate_gcode_text

                r = validate_gcode_text(text)

                def apply():
                    """主线程展示 GCODE 校验结果。"""
                    if r.ok:
                        QMessageBox.information(
                            self,
                            "GCODE 校验",
                            f"校验通过。已检查 {r.lines_checked} 条非空指令行。",
                        )
                        self.log(f"GCODE 校验通过，已检查 {r.lines_checked} 行", level="GCODE")
                    else:
                        detail = "\n".join(r.errors[:40])
                        if len(r.errors) > 40:
                            detail += f"\n… 共 {len(r.errors)} 处错误"
                        QMessageBox.critical(self, "GCODE 校验失败", detail)
                        self.log(f"GCODE 校验失败: {len(r.errors)} 处", level="ERROR")

                self._run_on_ui_thread(apply)
            except Exception as e:
                def on_err():
                    """主线程展示 GCODE 校验异常。"""
                    QMessageBox.critical(self, "错误", str(e))
                    self.log(f"GCODE 校验异常: {e}", level="ERROR")

                self._run_on_ui_thread(on_err)

        threading.Thread(target=worker, daemon=True).start()

    def analyze_gcode_in_editor(self):
        """使用 pygcode 检测分析：统计与 XYZ 范围（后台执行，不阻塞 UI）。"""
        if not self._begin_gcode_heavy_op():
            return
        self.log("GCODE 检测分析：准备数据…", level="GCODE")
        self.schedule_ui(0, self._analyze_gcode_start)

    def _analyze_gcode_start(self) -> None:
        """主线程读取编辑器内容并启动后台 GCODE 检测分析。"""
        try:
            text = self._get_gcode_text_for_processing()
        except Exception as e:
            self._finish_gcode_heavy_op()
            QMessageBox.critical(self, "错误", str(e))
            self.log(f"GCODE 检测分析异常: {e}", level="ERROR")
            return

        self.log("GCODE 检测分析：后台计算中…", level="GCODE")

        def worker() -> None:
            """后台分析 GCODE 文本并生成中文报告。"""
            err: BaseException | None = None
            msg = ""
            try:
                from utils.gcode_third_party import analyze_gcode_text, format_analyze_report_zh

                a = analyze_gcode_text(text)
                if a.get("error"):
                    msg = a["error"]
                    is_error = True
                else:
                    msg = format_analyze_report_zh(a)
                    is_error = False
            except BaseException as e:
                err = e
                is_error = True

            def apply() -> None:
                """主线程展示 GCODE 检测分析结果并恢复状态。"""
                self._finish_gcode_heavy_op()
                if err is not None:
                    QMessageBox.critical(self, "错误", str(err))
                    self.log(f"GCODE 检测分析异常: {err}", level="ERROR")
                    return
                if is_error:
                    QMessageBox.warning(self, "检测分析", msg)
                    return
                if _widget_alive(getattr(self, "gcode_explanation_text", None)):
                    self.gcode_explanation_text.setPlainText(msg)
                self.log("GCODE 检测分析已写入右侧「GCODE解释」", level="GCODE")

            self.run_on_ui(apply)

        threading.Thread(target=worker, daemon=True, name="GcodeAnalyze").start()
    
    def _gcode_ui_set_eta(self, remaining_sec: float, estimated_total_sec: float):
        """主线程安全更新加工进度区预计/剩余时间。"""
        self.gcode_estimated_time_var.set(f"预计时间: {gcode_format_hms(estimated_total_sec)}")
        self.gcode_remaining_time_var.set(f"剩余: {gcode_format_hms(remaining_sec)}")

    def _gcode_ui_set_stop_reason(self, text: str):
        """主线程更新 GCODE 停止原因显示。"""
        self.gcode_stop_reason_var.set(f"停止原因: {text}")

    def _gcode_ui_begin_execution(self, total_lines: int, estimated_total_sec: float) -> None:
        """主线程：GCODE 执行开始时的 UI 初始化。"""
        self.progress_bar.setValue(0)
        self.progress_percent_var.set("0%")
        self._gcode_ui_set_eta(estimated_total_sec, estimated_total_sec)
        self._gcode_ui_set_stop_reason("执行中…")
        self.gcode_execution_text.clear()
        self.gcode_execution_text.appendPlainText(f"开始执行，总计 {total_lines} 行\n")

    def _gcode_ui_update_line_progress(
        self, line_text: str, progress_int: int, rem_sec: float, estimated_total_sec: float
    ) -> None:
        """主线程：批量更新 GCODE 进度与执行文本（可含多行）。"""
        if line_text:
            self.gcode_execution_text.appendPlainText(line_text.rstrip("\n") + "\n")
            scroll_text_to_end(self.gcode_execution_text)
        self.progress_bar.setValue(progress_int)
        self.progress_percent_var.set(f"{progress_int}%")
        self._gcode_ui_set_eta(rem_sec, estimated_total_sec)

    def _gcode_ui_finish(self, message: str, progress_int: int, estimated_total_sec: float, stop_reason: str) -> None:
        """主线程：GCODE 结束或停止时的 UI 收尾。"""
        self.progress_bar.setValue(progress_int)
        self.progress_percent_var.set(f"{progress_int}%")
        self._gcode_ui_set_eta(0, estimated_total_sec)
        self._gcode_ui_set_stop_reason(stop_reason)
        self.gcode_execution_text.appendPlainText(message)
        scroll_text_to_end(self.gcode_execution_text)

    def execute_gcode(self):
        """在独立线程中执行GCODE列表里面的指令"""
        self._gcode_stop_event.clear()
        threading.Thread(target=self._execute_gcode_worker, daemon=True).start()

    def stop_gcode_execution(self):
        """请求停止正在执行的 GCODE（工作线程在行间检测后退出，不发急停）。"""
        self._gcode_stop_event.set()
        self.log("已请求停止 GCODE 执行", level="GCODE")

    def _set_console_cycle_ui_running(self, running: bool) -> None:
        """更新控制台反复开始/结束测试的按钮与状态。"""

        def _ui() -> None:
            """主线程切换反复开始/结束测试按钮与空闲状态。"""
            btn_start = getattr(self, "_console_cycle_start_btn", None)
            btn_stop = getattr(self, "_console_cycle_stop_btn", None)
            if btn_start is not None:
                btn_start.setEnabled(not running)
            if btn_stop is not None:
                btn_stop.setEnabled(running)
            status = getattr(self, "console_pause_resume_status_var", None)
            if status is not None and not running:
                status.set("状态: 空闲")

        self.run_on_ui(_ui)

    def _start_console_pause_resume_cycle(self) -> None:
        """控制台：按间隔交替发送队列 $BS / $BE（非实时指令）。"""
        stop_ev = getattr(self, "_console_cycle_stop", None)
        thread = getattr(self, "_console_cycle_thread", None)
        if stop_ev is not None and not stop_ev.is_set() and thread is not None and thread.is_alive():
            QMessageBox.information(self, "提示", "反复开始/结束加工测试已在进行中")
            return
        if not self.serial_comm.is_connected():
            QMessageBox.warning(self, "提示", "请先连接串口或小屏 gRPC")
            return

        try:
            interval_ms = int(
                float((self.console_pause_resume_interval_var.get() or "2000").strip())
            )
        except ValueError:
            interval_ms = 2000
        interval_ms = max(100, min(interval_ms, 600_000))
        try:
            count = int(float((self.console_pause_resume_count_var.get() or "0").strip()))
        except ValueError:
            count = 0
        count = max(0, min(count, 100_000))
        infinite = count == 0
        interval_sec = interval_ms / 1000.0

        if stop_ev is None:
            self._console_cycle_stop = threading.Event()
        self._console_cycle_stop.clear()
        self._console_cycle_gen = getattr(self, "_console_cycle_gen", 0) + 1
        gen = self._console_cycle_gen
        self._set_console_cycle_ui_running(True)
        rounds_desc = "无限" if infinite else str(count)
        self.log(
            f"反复开始/结束加工：间隔 {interval_ms} ms，轮数 {rounds_desc}（$BS/$BE 队列）",
            "INFO",
        )
        self.console_pause_resume_status_var.set(f"状态: 运行中（间隔 {interval_ms} ms）")

        def worker() -> None:
            """后台按间隔交替发送队列 $BS / $BE。"""
            round_i = 0
            stopped_early = False
            try:
                while True:
                    if self._console_cycle_stop.is_set() or gen != self._console_cycle_gen:
                        stopped_early = True
                        break
                    if not self.serial_comm.is_connected():
                        self.log("连接已断开，停止反复开始/结束加工测试", "WARNING")
                        stopped_early = True
                        break
                    if not infinite and round_i >= count:
                        break
                    round_i += 1
                    label = f"{round_i}" if infinite else f"{round_i}/{count}"
                    self.run_on_ui(
                        lambda l=label: self.console_pause_resume_status_var.set(
                            f"状态: 第 {l} 轮 — 发送 $BS"
                        )
                    )
                    self.log(f"[{label}] 开始加工 $BS", "INFO")
                    self._send_command_async("$BS")
                    if self._console_cycle_stop.wait(interval_sec) or gen != self._console_cycle_gen:
                        stopped_early = True
                        break
                    if not self.serial_comm.is_connected():
                        self.log("连接已断开，停止反复开始/结束加工测试", "WARNING")
                        stopped_early = True
                        break
                    self.run_on_ui(
                        lambda l=label: self.console_pause_resume_status_var.set(
                            f"状态: 第 {l} 轮 — 发送 $BE"
                        )
                    )
                    self.log(f"[{label}] 结束加工 $BE", "INFO")
                    self._send_command_async("$BE")
                    if self._console_cycle_stop.wait(interval_sec) or gen != self._console_cycle_gen:
                        stopped_early = True
                        break
                if stopped_early:
                    self.log(f"反复开始/结束加工已停止（完成 {round_i} 轮）", "INFO")
                else:
                    self.log(f"反复开始/结束加工完成，共 {round_i} 轮", "INFO")
            except Exception as e:
                self.log(f"反复开始/结束加工异常: {e}", "ERROR")
            finally:
                if gen == self._console_cycle_gen:
                    self._console_cycle_stop.set()
                    self._set_console_cycle_ui_running(False)

        self._console_cycle_thread = threading.Thread(
            target=worker, daemon=True, name="ConsoleBsBeCycle"
        )
        self._console_cycle_thread.start()

    def _stop_console_pause_resume_cycle(self) -> None:
        """控制台：停止反复开始/结束加工（$BS/$BE）。"""
        stop_ev = getattr(self, "_console_cycle_stop", None)
        if stop_ev is None or stop_ev.is_set():
            return
        stop_ev.set()

    def on_gcode_pause_during_machining(self):
        """加工中暂停：先停止继续下发 GCODE，再发设备暂停帧（与控制台方向区「||」同一逻辑）。"""
        self.stop_gcode_execution()
        self._send_command_async("FE FE 04 00 01 21 22 72 FA")

    def on_gcode_end_button(self):
        """gcode结束：先停止继续下发 GCODE，再发 $BE。"""
        self.stop_gcode_execution()
        self._send_command_async("$BE")

    def _execute_gcode_worker(self):
        """GCODE执行的工作线程"""
        try:
            # 从GCODE编辑器中获取内容
            gcode_content = self.gcode_text.toPlainText()
            # 按行分割GCODE指令，跳过 JSON 元数据/注释/超长行
            from utils.gcode_strip import filter_executable_gcode_lines

            gcode_lines = gcode_content.strip().split("\n")
            valid_lines, skipped_meta = filter_executable_gcode_lines(gcode_lines)
            
            if not valid_lines:
                self.log("GCODE列表为空，无法执行")
                return
            
            total_lines = len(valid_lines)
            if skipped_meta:
                self.log(
                    f"GCODE 执行跳过 {skipped_meta} 行（JSON 元数据/注释/超长行）",
                    level="GCODE",
                )
            self.log(f"开始执行GCODE，共{total_lines}行有效指令", level="GCODE")

            estimated_total_sec = total_lines * GCODE_EXEC_LINE_DELAY_SEC
            gcode_stop_reason_detail = None

            self.run_on_ui(
                lambda t=total_lines, e=estimated_total_sec: self._gcode_ui_begin_execution(t, e)
            )
            
            # 逐行执行GCODE指令
            executed_count = 0
            pending_lines: list[str] = []
            last_ui_flush = 0.0
            ui_interval_sec = 0.25
            ui_every_n = 20
            for i, line in enumerate(valid_lines, 1):
                if self._gcode_stop_event.is_set():
                    gcode_stop_reason_detail = gcode_stop_reason_detail or "用户请求停止"
                    break
                # 发送GCODE指令。小屏急停导致 error:9 锁定时不中止，重试当前行。
                lock_retries = 0
                send_failed = False
                while True:
                    if self._gcode_stop_event.is_set():
                        break
                    ret = self.send_command(line, log_level="GCODE")
                    fail = getattr(self, "_last_send_command_failure", None)
                    if fail:
                        self._gcode_stop_event.set()
                        gcode_stop_reason_detail = f"{fail} | 行 {i}/{total_lines}: {line[:100]}"
                        self.log(
                            f"GCODE 因发送失败已中止: {fail} — {line[:160]}",
                            level="ERROR",
                        )
                        send_failed = True
                        break
                    if not response_hex_contains_grbl_error(ret, 9):
                        break
                    lock_retries += 1
                    if lock_retries == 1 or lock_retries % 10 == 0:
                        self.log(
                            f"GCODE 收到 error:9（锁定/小屏急停），继续发送第 {i}/{total_lines} 行"
                            f"（重试 {lock_retries}）: {line}",
                            level="GCODE",
                        )
                    t_lock = time.time() + GCODE_LOCK_RETRY_SEC
                    while time.time() < t_lock:
                        if self._gcode_stop_event.is_set():
                            break
                        time.sleep(0.05)
                if send_failed:
                    break
                if self._gcode_stop_event.is_set():
                    gcode_stop_reason_detail = gcode_stop_reason_detail or "用户请求停止"
                    break
                executed_count += 1

                # 进度/结果文本批量化：每 N 行或每 ~250ms 合并一次 UI，降低重绘与日志刷屏
                progress = int((i / total_lines) * 100)
                rem_sec = (total_lines - i) * GCODE_EXEC_LINE_DELAY_SEC
                line_text = f"[{i}/{total_lines}] {line}\n"
                pending_lines.append(line_text)
                now_ui = time.time()
                flush_ui = (
                    i == total_lines
                    or len(pending_lines) >= ui_every_n
                    or (now_ui - last_ui_flush) >= ui_interval_sec
                )
                if flush_ui:
                    chunk = "".join(pending_lines)
                    pending_lines.clear()
                    last_ui_flush = now_ui
                    self.log(
                        f"GCODE进度: [{i}/{total_lines}] 执行指令: {line}",
                        level="GCODE",
                    )
                    self.run_on_ui(
                        lambda lt=chunk, p=progress, r=rem_sec, e=estimated_total_sec: self._gcode_ui_update_line_progress(
                            lt, p, r, e
                        )
                    )
                
                # 行间间隔，给控制器/队列消化时间（可调 GCODE_EXEC_LINE_DELAY_SEC）
                t_end = time.time() + GCODE_EXEC_LINE_DELAY_SEC
                while time.time() < t_end:
                    if self._gcode_stop_event.is_set():
                        break
                    time.sleep(0.05)
                if self._gcode_stop_event.is_set():
                    gcode_stop_reason_detail = gcode_stop_reason_detail or "用户请求停止"
                    break

            if pending_lines:
                chunk = "".join(pending_lines)
                pending_lines.clear()
                progress = int((executed_count / total_lines) * 100) if total_lines else 0
                rem_sec = (total_lines - executed_count) * GCODE_EXEC_LINE_DELAY_SEC
                self.run_on_ui(
                    lambda lt=chunk, p=progress, r=rem_sec, e=estimated_total_sec: self._gcode_ui_update_line_progress(
                        lt, p, r, e
                    )
                )

            if self._gcode_stop_event.is_set():
                done = executed_count
                reason = gcode_stop_reason_detail or "用户请求停止"
                self.log(f"GCODE已停止（已执行约 {done}/{total_lines} 行）原因: {reason}", level="GCODE")
                stop_msg = f"GCODE已停止（已执行 {done}/{total_lines} 行）\n停止原因: {reason}\n"
                self.run_on_ui(
                    lambda m=stop_msg, e=estimated_total_sec, r=reason: self._gcode_ui_finish(
                        m, int((done / total_lines) * 100) if total_lines else 0, e, r
                    )
                )
                return
            
            # 末行已发出后设备仍可能运动数秒；再置 100% 与「完成」避免界面早于实际停稳
            if GCODE_EXEC_FINISH_SETTLE_SEC > 0:
                self.log(
                    f"已发送全部 GCODE，等待设备运动结束（{GCODE_EXEC_FINISH_SETTLE_SEC:.1f}s）…",
                    level="GCODE",
                )
                settle_end = time.time() + GCODE_EXEC_FINISH_SETTLE_SEC
                while time.time() < settle_end:
                    if self._gcode_stop_event.is_set():
                        self.log("GCODE：收尾等待被停止请求打断", level="GCODE")
                        return
                    time.sleep(0.05)
            
            # 完成后设置进度为100%
            self.run_on_ui(
                lambda e=estimated_total_sec: self._gcode_ui_finish(
                    "GCODE执行完成\n", 100, e, "—（全部发送完成）"
                )
            )
            
            self.log("GCODE执行完成", level="GCODE")
        except Exception as e:
            error_msg = f"执行GCODE失败: {str(e)}"
            self.log(error_msg, level="ERROR")
            self.run_on_ui(
                lambda m=error_msg, em=str(e)[:120]: self._gcode_ui_finish(
                    f"错误: {m}\n", 0, 0.0, f"异常: {em}"
                )
            )
            
    
    def _begin_gcode_heavy_op(self) -> bool:
        """标记 GCODE 重操作开始并临时禁用相关按钮。"""
        if self._gcode_heavy_op_busy:
            self.log("GCODE 操作进行中，请稍候", level="GCODE")
            return False
        self._gcode_heavy_op_busy = True
        self._set_gcode_heavy_buttons_enabled(False)
        wd = getattr(self, "_ui_watchdog", None)
        if wd is not None:
            wd.suspend_for(600.0)
        return True

    def _finish_gcode_heavy_op(self) -> None:
        """结束 GCODE 重操作并恢复相关按钮状态。"""
        if getattr(self, "_gcode_chunk_write_active", False):
            return
        self._gcode_heavy_op_busy = False
        self._set_gcode_heavy_buttons_enabled(True)

    def _pump_ui_responsive(self) -> None:
        """处理 UI 事件并喂狗，避免大文件操作期间界面假死。"""
        QApplication.processEvents()
        wd = getattr(self, "_ui_watchdog", None)
        if wd is not None:
            wd.notify_activity()

    def _set_gcode_heavy_buttons_enabled(self, enabled: bool) -> None:
        """统一启用或禁用 GCODE 重操作相关按钮。"""
        for btn in (
            getattr(self, "analyze_gcode_btn", None),
            getattr(self, "strip_tool_change_btn", None),
            getattr(self, "generate_simple_gcode_btn", None),
        ):
            if btn is not None:
                btn.setEnabled(enabled)

    def _get_gcode_text_for_processing(self) -> str:
        """读取待处理 GCODE 文本，优先使用缓存避免重复扫编辑器。"""
        cached = self._gcode_content_cache
        if cached is not None:
            return cached
        return self._read_gcode_editor_text_responsive()

    def _read_gcode_editor_text_responsive(self, *, yield_every: int = 400) -> str:
        """大文件分块读取编辑器，其间 processEvents 避免长时间未响应。"""
        doc = self.gcode_text.document()
        block = doc.begin()
        parts: list[str] = []
        i = 0
        while block.isValid():
            parts.append(block.text())
            i += 1
            if i % yield_every == 0:
                self._pump_ui_responsive()
            block = block.next()
        if not parts:
            return ""
        if len(parts) == 1:
            return parts[0]
        self._pump_ui_responsive()
        return "\n".join(parts)

    def _set_gcode_editor_content(self, content: str) -> bool:
        """批量写入编辑器。返回 True 表示分帧写入尚未完成（勿结束 heavy op）。"""
        self._gcode_content_cache = content
        if len(content) >= GCODE_EDITOR_LARGE_THRESHOLD:
            self._begin_gcode_editor_chunked_write(content)
            return True
        self.gcode_text.blockSignals(True)
        try:
            self.gcode_text.setPlainText(content)
        finally:
            self.gcode_text.blockSignals(False)
        self._schedule_gcode_explanation_update(force=True, source_text=content)
        return False

    def _begin_gcode_editor_chunked_write(self, content: str) -> None:
        """超大 GCODE 分帧插入（每帧一批，不长时间占用主线程）。"""
        self._gcode_chunk_lines = content.splitlines(keepends=True)
        if not self._gcode_chunk_lines:
            self._gcode_chunk_lines = [content]
        self._gcode_chunk_index = 0
        self._gcode_chunk_source = content
        self._gcode_chunk_write_active = True
        wd = getattr(self, "_ui_watchdog", None)
        if wd is not None:
            wd.suspend_for(max(120.0, len(content) / 40_000.0))
        self.gcode_text.blockSignals(True)
        self.gcode_text.clear()
        self.schedule_ui(0, self._write_next_gcode_chunk)

    def _write_next_gcode_chunk(self) -> None:
        """分帧写入下一批 GCODE 文本，保持 UI 响应。"""
        if not self._gcode_chunk_write_active:
            return
        lines = self._gcode_chunk_lines
        idx = self._gcode_chunk_index
        batch = GCODE_EDITOR_CHUNK_LINES
        end = min(idx + batch, len(lines))
        self.gcode_text.textCursor().insertText("".join(lines[idx:end]))
        self._gcode_chunk_index = end
        self._pump_ui_responsive()
        if end < len(lines):
            self.schedule_ui(0, self._write_next_gcode_chunk)
        else:
            self._finish_gcode_editor_chunked_write()

    def _finish_gcode_editor_chunked_write(self) -> None:
        """完成 GCODE 分块写入并恢复信号、按钮和回调。"""
        self._gcode_chunk_write_active = False
        content = self._gcode_chunk_source
        self.gcode_text.blockSignals(False)
        self._schedule_gcode_explanation_update(force=True, source_text=content)
        cb = getattr(self, "_gcode_post_write_callback", None)
        self._gcode_post_write_callback = None
        if self._gcode_heavy_op_busy:
            self._gcode_heavy_op_busy = False
            self._set_gcode_heavy_buttons_enabled(True)
        if cb is not None:
            cb()

    def _schedule_gcode_explanation_update(
        self, *, force: bool = False, source_text: str | None = None
    ) -> None:
        """防抖安排 GCODE 解释刷新，避免频繁编辑触发重算。"""
        delay_ms = 0 if force else 300
        tid = getattr(self, "_gcode_explanation_debounce_id", None)
        if tid is not None:
            self.cancel_scheduled_ui(tid)
        self._gcode_explanation_pending_text = source_text

        def _fire() -> None:
            """触发已防抖的 GCODE 解释后台刷新。"""
            self._gcode_explanation_debounce_id = None
            pending = getattr(self, "_gcode_explanation_pending_text", None)
            self._gcode_explanation_pending_text = None
            self._refresh_gcode_explanation_async(source_text=pending)

        self._gcode_explanation_debounce_id = self.schedule_ui(delay_ms, _fire)

    def _refresh_gcode_explanation_async(self, source_text: str | None = None) -> None:
        """后台生成 GCODE 解释并回到 UI 线程写入结果。"""
        if source_text is not None:
            content = source_text
        else:
            try:
                content = self._read_gcode_editor_text_responsive()
            except RuntimeError:
                return
        version = self._gcode_explanation_version + 1
        self._gcode_explanation_version = version

        def worker() -> None:
            """后台生成 GCODE 解释文本，避免大文件解析阻塞 UI。"""
            try:
                text = build_gcode_explanation_text(content)
            except Exception as e:
                text = f"更新GCODE解释失败: {e}"

            def apply() -> None:
                """主线程写入最新版本的 GCODE 解释文本。"""
                if version != self._gcode_explanation_version:
                    return
                if not _widget_alive(getattr(self, "gcode_explanation_text", None)):
                    return
                self.gcode_explanation_text.setPlainText(text)

            self.run_on_ui(apply)

        threading.Thread(
            target=worker, daemon=True, name="GcodeExplanation"
        ).start()

    def update_gcode_explanation(self, event=None):
        """textChanged 回调：防抖后在后台线程生成解释，避免大文件卡死 UI。"""
        self._gcode_content_cache = None
        self._schedule_gcode_explanation_update()
    
    def _serial_cmd_is_slow_lane(self, command) -> bool:
        """长阻塞命令走慢车道（$H/$A/超长行），其余走快车道。"""
        if isinstance(command, str):
            u = command.strip().upper()
            if u == "$H" or u.startswith("$H"):
                return True
            if u == "$A" or u.startswith("$A"):
                return True
            if len(command) > 200:
                return True
            return False
        if isinstance(command, (bytes, bytearray)):
            return len(command) > 200
        return False

    def _send_command_async(
        self,
        command,
        log_level="INFO",
        quick_debug_ui=True,
        ui_context=None,
        clear_result=True,
    ):
        """提交到串口快/慢工作队列，避免 UI 线程等待串口超时或频繁创建线程。

        ``ui_context`` 为 ``(result_text, is_single_board)`` 时可在后台线程固定写入指定「测试结果」框；
        ``clear_result=False`` 时追加解析块而不先清空（如连续自动测试多条结果）。
        ``?`` 状态轮询去重：队列中已有未执行的 ? 时合并为一次。
        """
        if ui_context is None and quick_debug_ui:
            if threading.current_thread() is threading.main_thread():
                ui_context = (
                    self._resolve_test_result_widget_for_send_command(),
                    self._active_tab_is_single_board_test(),
                )
            else:
                # 非 UI 线程不能读取当前选中标签页；须由调用方传入 ui_context 才能写入测试结果。
                quick_debug_ui = False
        # 注意：有 ui_context 时不再强制 quick_debug_ui=True，
        # 以便批量自动测试可传 quick_debug_ui=False 避免每步刷结果框卡死 UI。

        is_status_poll = self._is_status_poll_command(command)
        if _should_interrupt_pending_response(command):
            # 急停/缓停等打断长等待；? / 0x3F 不得互抢，否则等应答会被自己取消。
            self.serial_comm.interrupt_pending_response()
        if is_status_poll:
            with self._status_poll_lock:
                if self._status_poll_queued:
                    return True
                self._status_poll_queued = True

        item = (command, log_level, quick_debug_ui, ui_context, clear_result, is_status_poll)
        target = (
            self._serial_cmd_queue
            if self._serial_cmd_is_slow_lane(command)
            else self._serial_cmd_queue_fast
        )
        try:
            target.put_nowait(item)
            return True
        except queue.Full:
            if is_status_poll:
                with self._status_poll_lock:
                    self._status_poll_queued = False
            self.log("串口发送队列已满，本次指令已丢弃，请稍后再试", level="WARNING")
            return False

    def _serial_command_worker_loop(self):
        """后台串口发送工作线程：优先消费快车道，再处理慢车道。"""
        while not self._serial_cmd_stop.is_set():
            item = None
            try:
                item = self._serial_cmd_queue_fast.get_nowait()
                from_fast = True
            except queue.Empty:
                from_fast = False
                try:
                    item = self._serial_cmd_queue.get(timeout=0.05)
                except queue.Empty:
                    continue
            if item is None:
                if from_fast:
                    self._serial_cmd_queue_fast.task_done()
                else:
                    self._serial_cmd_queue.task_done()
                break
            # 兼容旧 5 元组与新 6 元组
            if len(item) == 6:
                command, log_level, quick_debug_ui, ui_context, clear_result, is_status_poll = item
            else:
                command, log_level, quick_debug_ui, ui_context, clear_result = item
                is_status_poll = self._is_status_poll_command(command)
            try:
                self.send_command(
                    command,
                    log_level=log_level,
                    quick_debug_ui=quick_debug_ui,
                    _ui_context=ui_context,
                    _clear_result_widget=clear_result,
                )
            except Exception as e:
                self.log(f"异步发送外设指令失败: {e}", level="ERROR")
                if _exception_indicates_serial_write_access_denied(e):
                    self._notify_serial_access_denied()
            finally:
                if is_status_poll:
                    with self._status_poll_lock:
                        self._status_poll_queued = False
                if from_fast:
                    self._serial_cmd_queue_fast.task_done()
                else:
                    self._serial_cmd_queue.task_done()

    def _run_on_ui_thread(self, func, *args, **kwargs):
        """Tk 控件只能在主线程访问；后台串口线程统一经 after 回 UI。"""
        if threading.current_thread() is threading.main_thread():
            try:
                return func(*args, **kwargs)
            except RuntimeError:
                return None

        def apply():
            """主线程安全执行后台传入的 UI 回调。"""
            try:
                func(*args, **kwargs)
            except RuntimeError:
                pass

        try:
            self.run_on_ui(apply)
        except RuntimeError:
            pass
        return None

    def _set_queue_sequence_value(self, seq: int) -> None:
        """更新队列消息序号并同步到 UI 输入框。"""
        seq &= 0xFF
        self.serial_comm.queue_sequence = seq
        self._run_on_ui_thread(self.main_control_sequence_var.set, f"{seq:X}")

    def _set_realtime_sequence_value(self, seq: int) -> None:
        """更新实时消息序号并同步到 UI 输入框。"""
        seq &= 0xFF
        self.serial_comm.realtime_sequence = seq
        self._run_on_ui_thread(self.real_time_sequence_var.set, f"{seq:X}")

    def _get_queue_sequence_value(self) -> int:
        """读取队列消息序号，后台线程使用 serial_comm 缓存值。"""
        if threading.current_thread() is not threading.main_thread():
            return int(getattr(self.serial_comm, "queue_sequence", 0)) & 0xFF
        try:
            return int(self.main_control_sequence_var.get(), 16) & 0xFF
        except ValueError:
            try:
                return int(self.main_control_sequence_var.get()) & 0xFF
            except ValueError:
                return int(getattr(self.serial_comm, "queue_sequence", 0)) & 0xFF

    def _get_realtime_sequence_value(self) -> int:
        """读取实时消息序号，后台线程使用 serial_comm 缓存值。"""
        if threading.current_thread() is not threading.main_thread():
            return int(getattr(self.serial_comm, "realtime_sequence", 0)) & 0xFF
        try:
            return int(self.real_time_sequence_var.get(), 16) & 0xFF
        except ValueError:
            try:
                return int(self.real_time_sequence_var.get()) & 0xFF
            except ValueError:
                return int(getattr(self.serial_comm, "realtime_sequence", 0)) & 0xFF

    def _clear_text_widget_safe(self, text_widget) -> None:
        """线程安全地清空指定文本控件。"""
        if text_widget is None:
            return

        def clear():
            """主线程清空仍然有效的文本控件。"""
            if _widget_alive(text_widget):
                text_widget.clear()

        self._run_on_ui_thread(clear)

    def _is_production_test_result_widget(self, result_widget) -> bool:
        """判断写入目标是否为「生产测试」页底部日志框。"""
        module = getattr(self, "production_test_module", None)
        if module is None or result_widget is None:
            return False
        return result_widget is getattr(module, "result_text", None)

    def _is_machine_info_result_widget(self, result_widget) -> bool:
        """判断写入目标是否为「机器信息」页结果框（该页需要展示 ? 状态）。"""
        module = getattr(self, "machine_info_module", None)
        if module is None or result_widget is None:
            return False
        return result_widget is getattr(module, "result_text", None)

    def _is_status_poll_command(self, command) -> bool:
        """状态查询指令（? / 0x3F），用于刷新 machstate，默认不写入业务测试结果。"""
        return _is_status_poll_payload(command)

    def _fresh_status_rx(self, max_age: float = 8.0) -> bytes | None:
        """返回最近一次解析到的 <状态行>，过期则无。"""
        line = getattr(self, "_last_status_rx_line", None)
        ts = float(getattr(self, "_last_status_rx_mono", 0.0) or 0.0)
        if not line or ts <= 0:
            return None
        if (time.monotonic() - ts) > max(0.2, float(max_age)):
            return None
        return bytes(line)

    def _recover_status_poll_response(
        self, command, response: bytes, *, wifi: bool
    ) -> bytes:
        """``?`` 点名无回包时，沿用监控刚解析过的周期状态行。"""
        if response or not self._is_status_poll_command(command):
            return response
        if self.serial_comm.response_wait_was_cancelled():
            return b""
        cached = self._fresh_status_rx(8.0)
        if not cached:
            return b""
        age = time.monotonic() - float(getattr(self, "_last_status_rx_mono", 0.0) or 0.0)
        tag = "gRPC" if wifi else "串口"
        self.log(f"状态查询({tag})点名无回包，沿用 {age:.1f}s 内周期状态行")
        return cached

    def _filter_periodic_status_reports_from_rx(self, data: bytes) -> bytes:
        """按当前日志策略处理接收缓冲中的 CNC 周期状态行。"""
        if not self._periodic_status_filter_enabled_cached:
            return data
        return strip_cnc_status_reports_from_rx(data)

    @staticmethod
    def _is_cnc_status_report_line(line: str) -> bool:
        """是否为 Grbl/主控周期性状态行（如 <Ready|MPos:...>）。"""
        from core.cnc4_protocol import is_cnc_status_report_text

        return is_cnc_status_report_text(line)

    def _strip_cnc_status_report_lines(self, text: str) -> str:
        """去掉周期性状态行，保留业务响应。"""
        from core.cnc4_protocol import strip_cnc_status_report_lines

        return strip_cnc_status_report_lines(text)

    def _should_skip_status_poll_exchange_log(self, command, result_widget) -> bool:
        """状态轮询类交换不写入各业务测试结果框（机器信息页除外）。"""
        if result_widget is None or not self._is_status_poll_command(command):
            return False
        if self._is_machine_info_result_widget(result_widget):
            return False
        return True

    @staticmethod
    def _command_omits_periodic_status(command) -> bool:
        """读刀回包里不展示周期状态。$A / $T 的有效内容是刀数据，不是 <Ready|...>。"""
        if not isinstance(command, str):
            return False
        cmd = command.strip().upper()
        return cmd in {"$A", "$T"}

    def _filter_test_result_response_text(
        self, text: str, result_widget, command=None
    ) -> str:
        """写入测试结果前过滤周期性状态报文；机器信息页保留。读刀指令始终过滤。"""
        if self._is_machine_info_result_widget(result_widget):
            return text or ""
        if (
            not self._periodic_status_filter_enabled_cached
            and not self._command_omits_periodic_status(command)
        ):
            return text or ""
        return self._strip_cnc_status_report_lines(text)

    @staticmethod
    def _annotate_machine_param_response(command, text: str) -> str:
        """``$$`` / ``$C`` / ``$DBG`` / ``$257`` 回包行后补上协议说明。"""
        if not text or not isinstance(command, str):
            return text or ""
        cmd = command.strip().upper()
        if cmd != "$$" and not cmd.startswith(("$C", "$DBG", "$257")):
            return text
        from core.machine_param_settings import annotate_machine_param_text

        return annotate_machine_param_text(text)

    @staticmethod
    def _format_clicked_command_result_block(sent: str, raw_text: str, filtered_text: str) -> str:
        """按钮发令后写入测试结果：始终带上发送内容和回包。"""
        shown = (filtered_text or "").strip() or (raw_text or "").strip() or "（无回包）"
        return f"已发送: {sent}\n\n响应:\n{shown}\n"

    def _resolve_test_result_widget_for_send_command(self):
        """按当前选中的顶层标签页，选择「测试结果」框（外设 / 实时指令 / 机器信息 / 单板测试）。"""
        try:
            tab_text = self.notebook.tabText(self.notebook.currentIndex())
        except RuntimeError:
            return None
        if tab_text == "外设测试" and getattr(self, "peripheral_test_module", None):
            pm = self.peripheral_test_module
            pn = getattr(pm, "peripheral_notebook", None)
            if pn is not None and pn.tabText(pn.currentIndex()) == "单板测试" and getattr(self, "single_board_module", None):
                rt = getattr(self.single_board_module, "result_text", None)
                if rt is not None:
                    return rt
            rt = getattr(pm, "result_text", None)
            if rt is not None:
                return rt
        if tab_text == "实时指令测试" and getattr(self, "realtime_cmd_test_module", None):
            rt = getattr(self.realtime_cmd_test_module, "result_text", None)
            if rt is not None:
                return rt
        if tab_text == "专项测试":
            sub = getattr(self, "_special_test_sub_notebook", None)
            sub_name = ""
            if sub is not None:
                try:
                    sub_name = sub.tabText(sub.currentIndex())
                except RuntimeError:
                    sub_name = ""
            if sub_name == "换刀专项测试" and getattr(self, "tool_change_special_module", None):
                rt = getattr(self.tool_change_special_module, "result_text", None)
                if rt is not None:
                    return rt
            if sub_name == "回零测试" and getattr(self, "homing_test_module", None):
                rt = getattr(self.homing_test_module, "result_text", None)
                if rt is not None:
                    return rt
            if sub_name == "WiFi连断稳定性" and getattr(self, "wifi_stability_module", None):
                rt = getattr(self.wifi_stability_module, "result_text", None)
                if rt is not None:
                    return rt
            if sub_name == "分中Z压测" and getattr(self, "z_centering_stress_module", None):
                rt = getattr(self.z_centering_stress_module, "result_text", None)
                if rt is not None:
                    return rt
        if tab_text == "机器":
            sub = getattr(self, "_machine_sub_notebook", None)
            sub_name = ""
            if sub is not None:
                try:
                    sub_name = sub.tabText(sub.currentIndex())
                except RuntimeError:
                    sub_name = ""
            if sub_name == "机器参数" and getattr(self, "machine_params_module", None):
                rt = getattr(self.machine_params_module, "result_text", None)
                if rt is not None:
                    return rt
            if getattr(self, "machine_info_module", None):
                rt = getattr(self.machine_info_module, "result_text", None)
                if rt is not None:
                    return rt
        if tab_text == "生产测试" and getattr(self, "production_test_module", None):
            rt = getattr(self.production_test_module, "result_text", None)
            if rt is not None:
                return rt
        return None

    def _maybe_refresh_machine_info_from_rx(
        self, command, result_widget, response: bytes
    ) -> None:
        """串口线程：结果写入「机器信息」或「机器参数」页时刷新对应结构化展示。"""
        mi = getattr(self, "machine_info_module", None)
        mp = getattr(self, "machine_params_module", None)
        if mi is not None and result_widget is getattr(mi, "result_text", None):
            mi.schedule_ms_update_from_rx(response)
        self._maybe_refresh_machine_status_popup(response)
        if (
            mp is not None
            and result_widget is getattr(mp, "result_text", None)
            and isinstance(command, str)
            and command.strip().startswith("$")
        ):
            mp.schedule_params_update_from_rx(response)
        # 任意 $$ / $49 / $20 回包都同步顶部安全模式与软限位（不依赖当前是否在机器参数页）
        if isinstance(command, str) and response:
            cmd = command.strip()
            if cmd == "$$" or cmd.startswith("$49") or cmd.startswith("$20"):
                try:
                    from core.machine_param_settings import parse_dollar_settings_from_rx

                    raw = response if isinstance(response, (bytes, bytearray)) else str(response).encode(
                        "utf-8", errors="replace"
                    )
                    values = parse_dollar_settings_from_rx(bytes(raw))
                    from core.machine_param_settings import remember_probe_spindle_offsets

                    remember_probe_spindle_offsets(values)
                    self._sync_safety_mode_from_dollar_settings(values)
                    self._sync_soft_limit_from_dollar_settings(values)
                except Exception:
                    pass

    def _maybe_apply_peripheral_tool_setting_from_t_response(
        self, command, result_widget, response: bytes
    ) -> None:
        """串口线程：发送 ``$T`` 且结果写外设栏时，把回显 ``$N=value`` 填回对刀测试页（若该子页为当前选中）。"""
        if not isinstance(command, str) or not response:
            return
        if command.strip() != "$T":
            return
        pe = getattr(self, "peripheral_test_module", None)
        if pe is None or result_widget is not getattr(pe, "result_text", None):
            return
        pe.schedule_tool_setting_from_t_response(response)

    def _append_wifi_peripheral_response_parse(
        self, command, result_widget, wire: bytes, wire_log: str, response: bytes
    ) -> None:
        """WiFi/gRPC 外设响应：在结果框追加可读解析，覆盖刀库 $A/$T/$SA 和 FE FE 帧。"""
        if result_widget is None or not response:
            return
        keep_status = (
            self._is_machine_info_result_widget(result_widget)
            or (
                not self._periodic_status_filter_enabled_cached
                and not self._command_omits_periodic_status(command)
            )
        )
        candidates = wifi_response_decode_candidates(response)
        parsed_text_blocks: list[str] = []
        seen_text: set[str] = set()
        for candidate in candidates:
            if b"\xFE\xFE" in candidate:
                self._parse_frame(
                    candidate,
                    "gRPC响应解析",
                    result_widget=result_widget,
                    prepend_frame_data=None,
                    outer_preamble="=== WiFi/gRPC 响应协议解析 ===\n",
                )
                return
            try:
                text = candidate.decode("utf-8", errors="replace").strip()
            except Exception:
                continue
            if not keep_status:
                text = self._strip_cnc_status_report_lines(text)
            if not text or text in seen_text:
                continue
            seen_text.add(text)
            lines: list[str] = []
            # 周期性 <Ready|MPos:...> 仅在机器信息页展示，其它业务页不刷屏
            if keep_status and text.startswith("<") and text.endswith(">"):
                status = format_cnc4_status_full(text)
                if status:
                    lines.append("状态上报解析:")
                    lines.append(status.rstrip())
            tool_data = format_tool_data_response(text)
            if tool_data:
                lines.append(tool_data.rstrip())
            dollar_params = re.findall(
                r"(?m)^\s*\$([0-9]{1,4})\s*=\s*([^\r\n]+?)\s*$",
                text,
            )
            dbg_params = re.findall(
                r"(?mi)^\s*\$DBG\s*=\s*([A-Za-z]+|\d+)\s*=\s*([^\r\n]+?)\s*$",
                text,
            )
            if dollar_params and not (
                isinstance(command, str) and command.strip() == "$$"
            ):
                from core.machine_param_settings import format_machine_param_value_note

                title = "参数回显解析"
                if isinstance(command, str) and command.strip() == "$T":
                    title = "刀库信息参数解析（$T）"
                elif isinstance(command, str) and command.strip() == "$SA":
                    title = "RFID 参数解析（$SA）"
                elif isinstance(command, str) and command.strip() == "$$":
                    title = "机器参数解析（$$）"
                lines.append(title + ":")
                for key, value in dollar_params:
                    num = int(key, 10)
                    note = format_machine_param_value_note(num)
                    if note:
                        lines.append(f"  ${key} = {value.strip()}  {note}")
                    else:
                        lines.append(f"  ${key} = {value.strip()}")
            if dbg_params:
                from core.machine_param_settings import format_dbg_explain

                lines.append("MS模式 DEBUG（$DBG）:")
                for key_s, value in dbg_params:
                    key = int(key_s, 10) if key_s.isdigit() else key_s.upper()
                    val = value.strip()
                    lines.append(f"  $DBG={key}={val}  {format_dbg_explain(key, val)}")
            if lines:
                parsed_text_blocks.append("\n".join(lines))

        if not parsed_text_blocks:
            return
        body = "=== WiFi/gRPC 响应解析 ===\n" + "\n\n".join(parsed_text_blocks) + "\n"
        self._run_on_ui_thread(self.insert_test_result_block, result_widget, body)

    def _active_tab_is_single_board_test(self) -> bool:
        """判断当前是否在 外设测试→单板测试 子页。"""
        try:
            if self.notebook.tabText(self.notebook.currentIndex()) != "外设测试":
                return False
            pm = getattr(self, "peripheral_test_module", None)
            if pm is None or not getattr(pm, "peripheral_notebook", None):
                return False
            return pm.peripheral_notebook.tabText(pm.peripheral_notebook.currentIndex()) == "单板测试"
        except RuntimeError:
            return False

    def _send_command_ui_context(self, quick_debug_ui: bool, ui_context=None):
        """返回 send_command 本次应写入的结果控件与是否单板页；后台线程不直接读 Tk 状态。"""
        if not quick_debug_ui:
            return None, False
        if ui_context is not None:
            return ui_context
        if threading.current_thread() is threading.main_thread():
            return self._resolve_test_result_widget_for_send_command(), self._active_tab_is_single_board_test()
        return None, False

    def _append_single_board_exchange_to_result(
        self,
        out,
        sent: bytes,
        recv: bytes,
        *,
        sent_hex_pretty: str,
        recv_hex_pretty: str,
        no_recv: bool = False,
        outer_preamble: str | None = None,
        between_prepend_and_response: str | None = None,
        tail_after_response: str | None = None,
        log_level: str = "INFO",
    ) -> None:
        """单板页：用 ``single_board_protocol`` 解析收发，不写主控「协议解析」日志。"""

        def task() -> None:
            """后台按单板协议解析收发数据，再调度 UI 写入结果。"""
            from core.single_board_protocol import (
                format_single_board_peripheral_exchange,
                summarize_spindle_end_poll_response_for_log,
            )

            body = format_single_board_peripheral_exchange(
                sent,
                recv,
                sent_hex_line=sent_hex_pretty,
                recv_hex_line=recv_hex_pretty,
                no_recv=no_recv,
            )
            if recv and not no_recv:
                sum_line = summarize_spindle_end_poll_response_for_log(recv)
                if sum_line:
                    self.log(f"单板协议·{sum_line}", level=log_level)
            chunks: list[str] = []
            if outer_preamble:
                chunks.append(outer_preamble)
            if between_prepend_and_response:
                chunks.append(between_prepend_and_response)
            chunks.append(body)
            if tail_after_response:
                chunks.append(tail_after_response)
            text = "".join(chunks)

            def apply_ui() -> None:
                """主线程写入单板协议解析结果并限制结果框长度。"""
                try:
                    if out is not None and _widget_alive(out):
                        self.insert_test_result_block(out, text)
                        self._trim_result_text_widget(out, 1000)
                except RuntimeError:
                    pass

            self.run_on_ui(apply_ui)

        self.log("单板协议: 已按 MODBUS/CRC 解析并写入「测试结果」", level=log_level)
        if threading.current_thread() is threading.main_thread():
            threading.Thread(target=task, daemon=True).start()
        else:
            task()

    def _notify_serial_access_denied(self) -> None:
        """在主线程弹出提示：串口拒绝访问 / 未连接 / 被占用（可从任意线程经 after 调度）。"""
        def box():
            """主线程显示串口拒绝访问或端口占用提示。"""
            try:
                QMessageBox.warning(
                    self,
                    "串口写入失败",
                    "检测到「拒绝访问」或端口无写权限。串口可能未连接、已被其他程序占用或连接已失效。\n\n"
                    "请检查线缆与端口，在顶部连接条重新连接，或关闭占用该串口的程序后重试。",
                )
            except RuntimeError:
                pass

        try:
            self.run_on_ui(box)
        except RuntimeError:
            pass

    def _append_peripheral_send_failure_to_test_result(
        self, quick_debug_ui: bool, command, exc: BaseException, ui_context=None
    ) -> None:
        """WriteFile/串口异常时，把与日志一致的发送说明与失败原因写入「测试结果」（外设/单板测试页）。"""
        if not quick_debug_ui:
            return
        rt, _is_single_board = self._send_command_ui_context(quick_debug_ui, ui_context)
        if rt is None:
            return
        ctx = getattr(self, "_last_peripheral_send_attempt", None)
        self._clear_text_widget_safe(rt)
        parts: list[str] = []
        if isinstance(ctx, dict):
            hx = ctx.get("hex", "")
            cmd = ctx.get("cmd", command)
            parts.append(f"发送外设指令: {cmd} -> {hx}\n")
        parts.append(f"发送外设指令失败: {type(exc).__name__}: {exc}\n")
        if isinstance(ctx, dict):
            parts.append(
                "\n请检查串口是否已连接、是否被其他程序占用，或重新在顶部连接条连接。\n"
            )
        else:
            parts.append(f"\n指令: {command!r}\n")
        self._run_on_ui_thread(self.insert_test_result_block, rt, "".join(parts))

    @staticmethod
    def _command_streams_long_settings(command) -> bool:
        """``$$`` / ``$A`` / ``$PL`` 会持续回多行，需要边收边刷结果区。"""
        if not isinstance(command, str):
            return False
        return command.strip().upper() in {"$$", "$A", "$PL"}

    def _start_long_rx_preview(self, command, result_widget):
        """长回包预览：业务字节增加时合并成一次 UI 刷新，不占用端口锁。"""
        state = {
            "lock": threading.Lock(),
            "latest": None,
            "scheduled": False,
            "closed": False,
            "stamp": None,
            "command": command,
            "widget": result_widget,
        }

        def callback(buf: bytes, holder=state) -> None:
            """读包线程：记下最新缓冲，并保证主线程只有一次刷新在排队。"""
            with holder["lock"]:
                if holder["closed"]:
                    return
                holder["latest"] = buf
                if holder["scheduled"]:
                    return
                holder["scheduled"] = True
            self.run_on_ui(self._flush_long_rx_preview, holder)

        state["callback"] = callback
        return state

    def _close_long_rx_preview(self, state) -> None:
        """读包结束后关掉预览，避免迟到的刷新盖住最终结果。"""
        if not state:
            return
        with state["lock"]:
            state["closed"] = True
            state["latest"] = None

    def _flush_long_rx_preview(self, state) -> None:
        """主线程：用当前已收到的业务数据刷新协议区和机器参数树。"""
        with state["lock"]:
            if state["closed"]:
                state["scheduled"] = False
                return
            data = state["latest"]
            state["latest"] = None
            state["scheduled"] = False
        if not data:
            return
        widget = state["widget"]
        try:
            if widget is None or not _widget_alive(widget):
                return
        except RuntimeError:
            return
        response_text = self._filter_test_result_response_text(
            format_wifi_response_text(data, max_chars=20000),
            widget,
            state.get("command"),
        )
        shown = (response_text or "").strip()
        if not shown:
            return
        command = state["command"]
        sent = command.strip() if isinstance(command, str) else ""
        shown = self._annotate_machine_param_response(command, shown)
        block = self._format_clicked_command_result_block(sent, shown, shown)
        if state["stamp"] is None:
            state["stamp"] = test_result_timestamp_line()
        try:
            widget.setPlainText(state["stamp"] + block)
            scroll_text_view(widget)
        except RuntimeError:
            return
        mp = getattr(self, "machine_params_module", None)
        if (
            mp is not None
            and widget is getattr(mp, "result_text", None)
            and isinstance(command, str)
            and command.strip().startswith("$")
        ):
            from core.machine_param_settings import parse_dollar_settings_from_rx

            values = parse_dollar_settings_from_rx(data)
            if values:
                mp._apply_machine_param_values(values)

    def send_command(
        self,
        command,
        log_level="INFO",
        quick_debug_ui=True,
        _seq_retries_remaining=3,
        _ui_context=None,
        _clear_result_widget=True,
        on_rx_progress=None,
    ):
        """发送外设指令（与主控测试模块协议同步）。
        quick_debug_ui=False 时不更新当前测试结果框、不调用解析（供批量场景）。

        发送失败（异常等）时设置 ``self._last_send_command_failure``；
        成功则保持为 ``None``。GCODE 等可根据此字段立即中止。"""
        self._last_send_command_failure = None
        self.acquire_rx_interest()
        try:
            with self._send_command_lock:
                return self._send_command_impl(
                    command,
                    log_level=log_level,
                    quick_debug_ui=quick_debug_ui,
                    _seq_retries_remaining=_seq_retries_remaining,
                    _ui_context=_ui_context,
                    _clear_result_widget=_clear_result_widget,
                    on_rx_progress=on_rx_progress,
                )
        except PermissionError as e:
            self._last_send_command_failure = (
                f"串口写入被拒绝（PermissionError）: {e}"
            )
            self.log(
                f"发送外设指令失败: 串口写入被拒绝（可能被其他线程占用或端口异常），请重连串口或关闭其他占用该端口的程序。{e} — {command}",
                level="ERROR",
            )
            self._append_peripheral_send_failure_to_test_result(quick_debug_ui, command, e, _ui_context)
            self._notify_serial_access_denied()
            self._last_peripheral_send_attempt = None
            return None
        except Exception as e:
            self._last_send_command_failure = f"{type(e).__name__}: {e}"
            self.log(f"发送外设指令失败: {str(e)} - {command}")
            self._append_peripheral_send_failure_to_test_result(quick_debug_ui, command, e, _ui_context)
            if _exception_indicates_serial_write_access_denied(e):
                self._notify_serial_access_denied()
            self._last_peripheral_send_attempt = None
            return None
        finally:
            self.release_rx_interest()

    def _send_command_impl(
        self,
        command,
        log_level="INFO",
        quick_debug_ui=True,
        _seq_retries_remaining=3,
        _ui_context=None,
        _clear_result_widget=True,
        on_rx_progress=None,
    ):
        """send_command 的实际逻辑（须在 _send_command_lock 内调用）。"""
        from core.serial_communication import (
            RESPONSE_LONG_RX_IDLE_SEC,
            RESPONSE_LONG_TOTAL_TIMEOUT_SEC,
        )

        read_kw: dict = {}
        if self._is_status_poll_command(command):
            # 点名 ? 的首包可能晚于 1.5s，总超时仍留 3s；
            # 一旦收齐 <Ready|...> 就返回，避免后面的周期上报把每次点名拖满 3s。
            read_kw = {
                "total_timeout": 3.0,
                "idle_sec": 0.05,
                "stop_on_status_line": True,
            }
        elif self._is_sn_entry_exchange_command(command):
            # HWTD / REQUEST_SN：第二条写硬件版本往往不再主动推 REPORT_SN，回包也比 80ms 静默窗口晚
            read_kw = {
                "total_timeout": 5.0,
                "idle_sec": 0.5,
            }
        elif isinstance(command, str):
            cmd_u = command.strip().upper()
            if cmd_u == "$A" or cmd_u == "$PL" or cmd_u == "$$":
                # `$A` toolData / `$PL` 多路丢包 / `$$` 全表参数：多帧、间歇较长
                # `$PL` / `$$` 期间周期状态不停，不能拿最后一次收包计静默，否则会拖满总超时。
                read_kw = {
                    "total_timeout": max(RESPONSE_LONG_TOTAL_TIMEOUT_SEC, 8.0),
                    "idle_sec": 0.25 if cmd_u == "$PL" else max(RESPONSE_LONG_RX_IDLE_SEC, 0.8),
                    "idle_ignores_status": cmd_u in {"$PL", "$$"},
                }
            elif cmd_u == "$H" or cmd_u.startswith("$H"):
                if self.serial_comm.is_wifi_mode:
                    # 小屏 gRPC：回零完成靠 ? 状态轮询判定；长阻塞会饿死快车道，
                    # 导致行程摸底等状态机一直看不到 Homing/Ready 变化。
                    read_kw = {
                        "total_timeout": 2.0,
                        "idle_sec": 0.3,
                    }
                else:
                    # 串口：回零可能阻塞至完成，总超时拉长，静默判定完成
                    read_kw = {
                        "total_timeout": 180.0,
                        "idle_sec": 1.5,
                    }
            elif cmd_u[:1] in ("G", "M"):
                # 运动行的有效应答是 ok。周期 <Ready|...> 若刷新静默计时，
                # 每次 G1 都会被拖到总超时，第四轴小步往返会被网络延时放大。
                read_kw = {
                    "total_timeout": 2.5,
                    "idle_sec": 0.05,
                    "idle_ignores_status": True,
                }

        rx_preview = None
        if read_kw and self._command_streams_long_settings(command):
            preview_rt, _preview_board = self._send_command_ui_context(
                quick_debug_ui, _ui_context
            )
            if (
                quick_debug_ui
                and preview_rt is not None
                and not self._should_skip_status_poll_exchange_log(command, preview_rt)
            ):
                rx_preview = self._start_long_rx_preview(command, preview_rt)
                read_kw = {
                    **read_kw,
                    "on_progress": rx_preview["callback"],
                }
        if isinstance(command, str) and read_kw:
            cmd_u = command.strip().upper()
            preview_cb = (rx_preview or {}).get("callback") if rx_preview else None
            user_cb = on_rx_progress

            def _rx_progress(buf: bytes, _preview=preview_cb, _user=user_cb, _cmd=cmd_u) -> None:
                """预览、调用方刷新，以及 $PL 收齐后立刻结束等待。"""
                if _preview is not None:
                    _preview(buf)
                if _user is not None:
                    _user(buf)
                if _cmd != "$PL":
                    return
                from core.packet_loss_pl import PL_EXPECTED_MODULES, parse_pl_response

                if len(parse_pl_response(buf)) >= PL_EXPECTED_MODULES:
                    self.serial_comm.interrupt_pending_response()

            if preview_cb is not None or user_cb is not None or cmd_u == "$PL":
                read_kw["on_progress"] = _rx_progress

        if self.serial_comm.is_wifi_mode:
            wire = command_to_wifi_wire(command)
            wire_log = format_wifi_wire_log(wire)
            self.log(f"发送外设指令(gRPC): {wire_log}", level=log_level)
            self._last_send_command_frame_bytes = wire
            self._last_peripheral_send_attempt = {"hex": wire_log, "cmd": command}
            try:
                response = self.serial_comm.write_frame_and_read_raw(wire, **read_kw)
            except BaseException:
                raise
            else:
                self._last_peripheral_send_attempt = None
            finally:
                self._close_long_rx_preview(rx_preview)

            response = self._recover_status_poll_response(
                command, response or b"", wifi=True
            )
            rt, is_single_board = self._send_command_ui_context(quick_debug_ui, _ui_context)
            if response:
                response_text = format_wifi_response_text(response)
                self.log(f"直接读取到外设响应数据(gRPC ASCII): {response_text}")
            else:
                cancelled = self.serial_comm.response_wait_was_cancelled()
                if not cancelled:
                    self.log(f"未接收到外设响应数据(gRPC): {wire_log}")
                if (
                    not cancelled
                    and quick_debug_ui
                    and rt is not None
                    and not self._should_skip_status_poll_exchange_log(command, rt)
                ):
                    if _clear_result_widget:
                        self._clear_text_widget_safe(rt)
                    sent = command.strip() if isinstance(command, str) else wire_log
                    block = self._format_clicked_command_result_block(sent, "", "")
                    self._run_on_ui_thread(self.insert_test_result_block, rt, block)
                return None

            self._maybe_refresh_machine_status_popup(response)
            if (
                quick_debug_ui
                and rt is not None
                and not self._should_skip_status_poll_exchange_log(command, rt)
            ):
                raw_response_text = response_text
                response_text = self._filter_test_result_response_text(
                    response_text, rt, command
                )
                response_text = self._annotate_machine_param_response(command, response_text)
                sent = command.strip() if isinstance(command, str) else wire_log
                block = self._format_clicked_command_result_block(
                    sent, raw_response_text, response_text
                )
                if _clear_result_widget:
                    self._clear_text_widget_safe(rt)
                self._run_on_ui_thread(self.insert_test_result_block, rt, block)
                if (
                    response_text
                    and not is_single_board
                    and not self._is_production_test_result_widget(rt)
                ):
                    self._append_wifi_peripheral_response_parse(command, rt, wire, wire_log, response)
                self._maybe_refresh_machine_info_from_rx(command, rt, response)
                self._maybe_refresh_machine_info_from_rx(
                    command,
                    rt,
                    response_text.encode("utf-8", errors="replace"),
                )
                self._maybe_apply_peripheral_tool_setting_from_t_response(command, rt, response)
                self._maybe_apply_peripheral_tool_setting_from_t_response(
                    command,
                    rt,
                    response_text.encode("utf-8", errors="replace"),
                )
            return response

        raw_frame = _try_parse_raw_hex_protocol_frame(command)
        if raw_frame is not None:
            frame = bytearray(raw_frame)
            mid = frame[2]
            message_type = "实时消息" if mid in (0x04, 0x05) else "队列消息"
            sequence = frame[3]
        else:
            # 构建协议帧
            # 单字节实时控制类指令不进队列，避免被长队列阻塞。
            if _is_realtime_control_command(command):
                message_type = "实时消息"
            else:
                message_type = "队列消息"
            payload = command
            if message_type == "队列消息" and isinstance(payload, str):
                payload = _append_grbl_line_terminator_if_needed(payload)

            # 确定消息ID
            message_id = 0x01 if message_type == "队列消息" else 0x04

            # 构建帧
            frame_header = b'\xFE\xFE'
            frame_tail = b'\xFA'

            # 处理载荷
            payload_bytes = _encode_main_ctrl_payload_bytes(payload, message_type)
            payload_length = len(payload_bytes)
            if payload_length > 255:
                raise ValueError(f"载荷超出255字节({payload_length})")

            # 使用当前消息序号
            if message_type == "实时消息":
                sequence = self._get_realtime_sequence_value()
            else:
                sequence = self._get_queue_sequence_value()

            # 构建帧内容
            frame = bytearray(frame_header)
            frame.extend(message_id.to_bytes(1, byteorder='big'))
            frame.extend(sequence.to_bytes(1, byteorder='big'))
            frame.extend(payload_length.to_bytes(1, byteorder='big'))
            frame.extend(payload_bytes)

            # 计算CRC（与主控测试模块一致）
            crc = calculate_crc(frame)
            frame.extend(crc.to_bytes(2, byteorder='big'))
            frame.extend(frame_tail)

        sent_mid = frame[2]
        self._last_send_command_frame_bytes = bytes(frame)

        # 记录日志（完整十六进制帧直发，不再二次封装）
        hex_frame = " ".join(f"{b:02X}" for b in frame)
        if raw_frame is not None:
            self.log(f"发送外设指令: {hex_frame}", level=log_level)
        else:
            self.log(f"发送外设指令: {command} -> {hex_frame}", level=log_level)

        # 与 SerialCommunication.send_command 共用同一端口锁，避免多线程 WriteFile 冲突 (PermissionError)
        self._last_peripheral_send_attempt = {"hex": hex_frame, "cmd": command}
        try:
            response = self.serial_comm.write_frame_and_read_raw(bytes(frame), **read_kw)
        except BaseException:
            raise
        else:
            self._last_peripheral_send_attempt = None
        finally:
            self._close_long_rx_preview(rx_preview)

        response = self._recover_status_poll_response(
            command, response or b"", wifi=False
        )
        # 记录接收到的响应数据
        if response:
            self.log(f"直接读取到外设响应数据: {response.hex().upper()}")
        else:
            cancelled = self.serial_comm.response_wait_was_cancelled()
            if not cancelled:
                self.log(f"未接收到外设响应数据: {command}")
            if not cancelled and quick_debug_ui:
                rt, is_single_board = self._send_command_ui_context(quick_debug_ui, _ui_context)
                if rt is not None:
                    if _clear_result_widget:
                        self._clear_text_widget_safe(rt)
                    if is_single_board:
                        self._append_single_board_exchange_to_result(
                            rt,
                            bytes(frame),
                            b"",
                            sent_hex_pretty=hex_frame,
                            recv_hex_pretty="",
                            no_recv=True,
                            outer_preamble=f"已发送指令: {hex_frame}\n\n",
                            tail_after_response="未收到响应\n",
                            log_level=log_level,
                        )
                    else:
                        self._parse_frame(
                            b"",
                            "指令响应",
                            result_widget=rt,
                            prepend_frame_data=bytes(frame),
                            outer_preamble=f"已发送指令: {hex_frame}\n\n",
                            tail_after_response="未收到响应\n",
                        )

        if response:
            hex_response = " ".join(f"{b:02X}" for b in response)

            # 检查是否是消息序号错误
            # 解析响应帧，检查是否有错误码0x03
            index = 0
            response_data = response
            while index < len(response_data):
                # 寻找帧头 FE FE
                if response_data[index : index + 2] == b"\xFE\xFE":
                    # 至少要有 FE FE + 消息ID + 序号 + 载荷长度 共 5 字节，否则与噪声对齐误判会在 index+4 处 IndexError
                    if index + 5 > len(response_data):
                        index += 1
                        continue
                    # 提取消息ID
                    message_id = response_data[index + 2]
                    # 提取序列号
                    response_sequence = response_data[index + 3]
                    # 提取载荷长度
                    payload_length = response_data[index + 4]
                    # 计算帧长度
                    frame_length = 2 + 1 + 1 + 1 + payload_length + 2 + 1  # FE FE + 消息ID + 序列号 + 载荷长度 + 载荷 + CRC + FA

                    if index + frame_length <= len(response_data):
                        # 提取载荷
                        payload = response_data[index + 5 : index + 5 + payload_length]
                        # 提取帧尾
                        frame_tail = response_data[index + 5 + payload_length + 2]

                        if frame_tail == 0xFA and payload_length > 0:
                            # 0x06 状态上报为可打印文本时，首字节不是「序号错误」码，勿逐字节扫描（否则会在载荷内误判 0x03 并递归重发导致 return None）
                            if message_id == 0x06 and _payload_is_printable_ascii(payload):
                                index += frame_length
                                continue
                            error_code = payload[0]
                            resp_mid = message_id
                            if error_code != 0x03:
                                index += frame_length
                                continue
                            if _seq_retries_remaining <= 0:
                                self.log("消息序号错误：已达自动重试上限，请检查「队列/实时消息序号」或设备状态")
                                break

                            correct_sequence = response_sequence

                            # 队列成功/失败响应 0x02、0x03：更新界面序号后按原 command 重发（封装路径会重算帧）
                            if resp_mid in (0x02, 0x03):
                                self.log(f"消息序号错误，调整序列号为: {correct_sequence}")
                                if message_type == "实时消息":
                                    self._set_realtime_sequence_value(correct_sequence)
                                else:
                                    self._set_queue_sequence_value(correct_sequence)
                                self.log(f"重新发送外设指令: {command}")
                                self.send_command(
                                    command,
                                    log_level=log_level,
                                    quick_debug_ui=quick_debug_ui,
                                    _seq_retries_remaining=_seq_retries_remaining - 1,
                                    _ui_context=_ui_context,
                                    _clear_result_widget=_clear_result_widget,
                                )
                                return None

                            # 实时响应 0x05 且载荷 0x03：设备提示序号错误；原始十六进制帧需改第 4 字节并重算 CRC
                            if resp_mid == 0x05:
                                self.log(f"消息序号错误(实时响应 0x05)，设备期望序号: 0x{correct_sequence:02X}")
                                if raw_frame is not None:
                                    patched = _raw_frame_with_sequence_byte(bytes(frame), correct_sequence)
                                    if len(patched) != len(frame) or patched == bytes(frame):
                                        self.log("无法修补原始帧序号，放弃自动重发", level="ERROR")
                                        break
                                    new_cmd = " ".join(f"{b:02X}" for b in patched)
                                    if sent_mid in (0x04, 0x05):
                                        self._set_realtime_sequence_value(correct_sequence)
                                    else:
                                        self._set_queue_sequence_value(correct_sequence)
                                    self.log(f"已更正序号并重发: {new_cmd}")
                                    self.send_command(
                                        new_cmd,
                                        log_level=log_level,
                                        quick_debug_ui=quick_debug_ui,
                                        _seq_retries_remaining=_seq_retries_remaining - 1,
                                        _ui_context=_ui_context,
                                        _clear_result_widget=_clear_result_widget,
                                    )
                                    return None
                                if message_type == "实时消息":
                                    self._set_realtime_sequence_value(correct_sequence)
                                else:
                                    self._set_queue_sequence_value(correct_sequence)
                                self.log(f"重新发送外设指令: {command}")
                                self.send_command(
                                    command,
                                    log_level=log_level,
                                    quick_debug_ui=quick_debug_ui,
                                    _seq_retries_remaining=_seq_retries_remaining - 1,
                                    _ui_context=_ui_context,
                                    _clear_result_widget=_clear_result_widget,
                                )
                                return None
                index += 1

            self._maybe_refresh_machine_status_popup(response)

            # 单板测试页：仅用 single_board_protocol；其它页用主控 _parse_frame
            if quick_debug_ui:
                rt, is_single_board = self._send_command_ui_context(quick_debug_ui, _ui_context)
                if rt is not None and not self._should_skip_status_poll_exchange_log(command, rt):
                    if _clear_result_widget:
                        self._clear_text_widget_safe(rt)
                    if is_single_board:
                        self._append_single_board_exchange_to_result(
                            rt,
                            bytes(frame),
                            response,
                            sent_hex_pretty=hex_frame,
                            recv_hex_pretty=hex_response,
                            no_recv=False,
                            outer_preamble=f"已发送指令: {hex_frame}\n\n",
                            between_prepend_and_response=f"收到响应: {hex_response}\n\n",
                            log_level=log_level,
                        )
                    else:
                        self._parse_frame(
                            response,
                            "指令响应",
                            result_widget=rt,
                            prepend_frame_data=bytes(frame),
                            outer_preamble=f"已发送指令: {hex_frame}\n\n",
                            between_prepend_and_response=f"收到响应: {hex_response}\n\n",
                        )
                        self._maybe_refresh_machine_info_from_rx(command, rt, response)
                        self._maybe_apply_peripheral_tool_setting_from_t_response(command, rt, response)
                elif rt is None and not is_single_board:
                    self._parse_frame(response, "外设响应数据")
            self.log(f"接收外设响应: {hex_response}")

        # 更新序列号，与主控测试一致
        sequence = (sequence + 1) % 256
        if message_type == "实时消息":
            self._set_realtime_sequence_value(sequence)
        else:
            self._set_queue_sequence_value(sequence)

        # 返回响应内容
        return response.hex().upper() if response else None

    def on_close(self):
        """窗口关闭处理"""
        if self._closing:
            return
        self._closing = True
        self._cancel_wifi_auto_reconnect()
        mon = getattr(self, "_pl_monitor", None)
        if mon is not None and mon.running:
            try:
                mon.stop()
            except Exception:
                pass
            self._pl_monitor = None
        wifi_mod = getattr(self, "wifi_stability_module", None)
        if wifi_mod is not None:
            try:
                wifi_mod.stop()
            except Exception:
                pass
        stress_mod = getattr(self, "z_centering_stress_module", None)
        if stress_mod is not None:
            try:
                stress_mod.shutdown()
            except Exception:
                pass
        watchdog = getattr(self, "_ui_watchdog", None)
        if watchdog is not None:
            watchdog.stop()
        self._log_thread_stop.set()
        try:
            self.log_queue.put_nowait(None)
        except queue.Full:
            pass
        if getattr(self, "log_realtime_save_var", None) and self.log_realtime_save_var.get():
            try:
                self._flush_log_realtime_save(force=True)
            except OSError:
                pass
            self._log_realtime_save_enabled_cached = False
            self.log_realtime_save_var.set(False)
        self._stop_serial_realtime_log()
        if getattr(self, "_serial_cmd_stop", None):
            self._serial_cmd_stop.set()
            try:
                self._serial_cmd_queue_fast.put_nowait(None)
            except Exception:
                pass
            try:
                self._serial_cmd_queue.put_nowait(None)
            except Exception:
                pass
        # 断开串口连接
        module = getattr(self, "production_test_module", None)
        if module is not None:
            try:
                module.shutdown()
            except Exception:
                pass
        # gRPC close 可能 join 约 2s：放到后台，避免关闭窗口时主线程卡死
        if hasattr(self, "serial_comm") and self.serial_comm.is_connected():
            def _disconnect_on_close():
                """关窗时后台断开串口/gRPC，避免主线程 join 卡死。"""
                try:
                    self.serial_comm.disconnect()
                except Exception:
                    pass

            threading.Thread(
                target=_disconnect_on_close, daemon=True, name="SerialDisconnectClose"
            ).start()

        with self._ui_dispatch_lock:
            self._ui_dispatch_queue.clear()
            self._ui_dispatch_armed = False
        with self._log_ui_lock:
            self._log_ui_pending.clear()
            self._log_ui_flush_scheduled = False

        # 关闭窗口
        self.destroy()
