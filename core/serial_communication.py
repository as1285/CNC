import time
import threading
import logging
from config.config import (
    SERIAL_TIMEOUT, FRAME_HEADER, FRAME_TAIL,
    MESSAGE_TYPE_QUEUE, MESSAGE_TYPE_REALTIME,
    DEFAULT_WIFI_SCREEN_PORT,
)
from core.wifi_wire import command_to_wifi_wire, format_wifi_wire_log, wifi_response_decode_candidates
from utils.crc_utils import calculate_crc
from core.cnc4_protocol import (
    MAIN_CTRL_ERROR_CODE,
    extract_cnc4_bracket_status_line_from_rx,
    serial_parse_payload_error,
    strip_cnc_status_reports_from_rx,
)

logger = logging.getLogger(__name__)


def _pyserial():
    """首次连串口时再加载 pyserial，避免拖慢启动。"""
    import serial

    return serial

# 发送后读响应的时序（与设备缓冲匹配，勿随意改小）
# 以前固定等待 200ms 再读，会让每条快速命令都产生额外延迟；改为短暂让出后立即轮询。
POST_SEND_SETTLE_SEC = 0.02
RESPONSE_TOTAL_TIMEOUT_SEC = 1.5
# 收到数据后若一段时间内无新字节则认为一帧/多帧已发完（避免仅读到首帧 FA 就 break 丢后续 FE FE…FA）
RESPONSE_RX_IDLE_SEC = 0.08
# `$A` 读取全部刀信息：toolData 多帧、帧间间隔较长，需更长静默与总超时
RESPONSE_LONG_TOTAL_TIMEOUT_SEC = 5.0
RESPONSE_LONG_RX_IDLE_SEC = 0.4
SERIAL_POLL_INTERVAL_SEC = 0.01


def _business_rx_for_idle(data: bytes | bytearray) -> bytes:
    """去掉周期状态后的业务字节，供「静默结束」判断。

    ``<Ready|MPos:...>`` 和 ``MS:...|BP:...`` 会在整段 ``$$`` 期间持续到达。
    若把它们算进最后一次收包时间，静默窗口永远到不了，读取会一直耗到总超时，
    机器参数页也要等超时才显示。未收齐的 ``<`` 状态尾巴同样不计入。
    """
    if not data:
        return b""
    stripped = strip_cnc_status_reports_from_rx(bytes(data))
    kept: list[bytes] = []
    for line in stripped.splitlines(keepends=True):
        body = line.strip()
        if body.startswith(b"MS:") and b"|" in body and b"$" not in body:
            continue
        kept.append(line)
    stripped = b"".join(kept)
    lt = stripped.rfind(b"<")
    if lt >= 0 and b">" not in stripped[lt:]:
        tail = stripped[lt:]
        if b"$" not in tail and b"\xfe" not in tail and b"\xFE" not in tail:
            stripped = stripped[:lt]
    return stripped


def _response_buffer_has_incomplete_fe_fe(data: bytes) -> bool:
    """缓冲区末尾是否仍有未收齐的 FE FE…FA 帧（按载荷长度推算）。"""
    if not data or len(data) < 2:
        return False
    index = 0
    last_incomplete = False
    while index + 1 < len(data):
        if data[index] != 0xFE or data[index + 1] != 0xFE:
            index += 1
            last_incomplete = False
            continue
        if index + 5 > len(data):
            return True
        payload_length = data[index + 4]
        expected_length = 8 + payload_length
        if index + expected_length > len(data):
            return True
        frame_tail = data[index + expected_length - 1]
        last_incomplete = frame_tail != 0xFA
        index += expected_length if frame_tail == 0xFA else 2
    return last_incomplete


class SerialCommunication:
    """串口/WiFi 双通道命令发送与响应读取。"""
    def __init__(self):
        """???????????????????"""
        self.serial_port = None
        self.queue_sequence = 0
        self.realtime_sequence = 0
        self._response_data = None
        self.log_callback = None
        self._buffer_lock = threading.Lock()
        self._response_buffer = bytearray()
        self._response_event = threading.Event()
        self._io_failure_callback = None
        self._link_lost_callback = None
        # 周期状态过滤由 UI 日志策略提供；未设置时保持原有默认行为。
        self._periodic_status_filter_callback = None
        # 所有串口 write/read 必须经此锁；否则 Windows 上多线程并发 WriteFile 易报 PermissionError(13)
        self._port_lock = threading.RLock()
        # 断开连接时先置位，使持锁等待响应的长命令尽快退出，再由断开线程取得端口锁。
        self._io_cancel = threading.Event()
        self._io_cancel.set()
        # 实时控制指令可仅中断当前响应等待，释放端口锁，但不关闭连接。
        self._response_wait_cancel = threading.Event()
        self.connection_mode = "serial"  # serial | wifi
        self._link_probe = None
        self._rx_interest_acquire = None
        self._rx_interest_release = None

    def set_rx_interest_callbacks(self, acquire, release) -> None:
        """UI 层上报门控：发令期间打开 MONITOR 处理窗口。"""
        self._rx_interest_acquire = acquire
        self._rx_interest_release = release

    def _begin_rx_interest(self) -> None:
        """发令前通知 UI 打开 MONITOR 处理窗口。"""
        cb = self._rx_interest_acquire
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _end_rx_interest(self) -> None:
        """发令后通知 UI 关闭 MONITOR 处理窗口。"""
        cb = self._rx_interest_release
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    @property
    def is_wifi_mode(self) -> bool:
        """??????????? gRPC ?????"""
        return self.connection_mode == "wifi"

    def _not_connected_message(self) -> str:
        """????????????????"""
        return "小屏 gRPC 未连接" if self.is_wifi_mode else "串口未连接"

    @property
    def port_lock(self):
        """供单板/OTA 等与 send_command 共享同一互斥，避免并发访问串口。"""
        return self._port_lock

    def interrupt_pending_response(self) -> None:
        """中断当前命令的响应等待，使急停/暂停可尽快取得端口锁。"""
        self._response_wait_cancel.set()

    def response_wait_was_cancelled(self) -> bool:
        """最近一次读应答是否被 interrupt_pending_response 打断。"""
        return self._response_wait_cancel.is_set()

    def write_frame_and_read_raw(
        self,
        frame: bytes,
        *,
        total_timeout: float | None = None,
        idle_sec: float | None = None,
        on_progress=None,
        idle_ignores_status: bool = False,
        stop_on_status_line: bool = False,
    ) -> bytes:
        """发送载荷并读取响应（与 send_command 共用 _port_lock）。

        串口模式发送完整 FE FE … FA 帧；小屏 gRPC 模式仅发送裸载荷（如 ``M138``、``0x18``）。
        ``total_timeout`` / ``idle_sec`` 可覆盖默认读包时序（如 ``$A`` 长响应）。
        ``on_progress`` 在业务字节增加时回调当前缓冲（持有端口锁，回调内不可再抢锁）。
        ``stop_on_status_line`` 时，收齐一条 ``<Ready|...>`` 后短静默即返回，避免周期上报把 ``?`` 拖满总超时。
        """
        self._begin_rx_interest()
        try:
            with self._port_lock:
                if self._io_cancel.is_set() or not (
                    self.serial_port and self.serial_port.is_open
                ):
                    return b""
                self._response_wait_cancel.clear()
                wire = command_to_wifi_wire(frame) if self.is_wifi_mode else frame
                try:
                    self.serial_port.write(wire)
                except Exception as e:
                    self._notify_io_failure(e, "write_frame")
                    return b""
                return self._read_raw_response_after_send(
                    port_lock_held=True,
                    total_timeout=total_timeout,
                    idle_sec=idle_sec,
                    on_progress=on_progress,
                    idle_ignores_status=idle_ignores_status,
                    stop_on_status_line=stop_on_status_line,
                )
        finally:
            self._end_rx_interest()
    
    def set_log_callback(self, callback):
        """设置日志回调函数"""
        self.log_callback = callback

    def set_io_failure_callback(self, callback):
        """串口读写不可恢复异常时回调 (exc, source)，由 UI 层决定是否主动断开。"""
        self._io_failure_callback = callback

    def set_link_lost_callback(self, callback):
        """小屏 gRPC 流意外结束后回调 (reason)，由 UI 同步顶部连接态。"""
        self._link_lost_callback = callback

    def _on_bridge_link_lost(self, reason: str) -> None:
        """gRPC 桥报告链路断开后转给 UI。"""
        cb = self._link_lost_callback
        if cb is None:
            return
        try:
            cb(reason or "小屏 gRPC 已断开")
        except Exception:
            pass

    def set_periodic_status_filter_callback(self, callback) -> None:
        """设置周期状态报文过滤策略回调，返回 True 时剥离状态行。"""
        self._periodic_status_filter_callback = callback

    def _should_filter_periodic_status_reports(self) -> bool:
        """读取 UI 提供的周期状态过滤开关；异常时保留默认过滤行为。"""
        callback = self._periodic_status_filter_callback
        if callback is None:
            return True
        try:
            return bool(callback())
        except Exception:
            return True

    def _notify_io_failure(self, exc: BaseException, source: str) -> None:
        """?? UI ??????????????"""
        cb = self._io_failure_callback
        if cb is None:
            return
        try:
            cb(exc, source)
        except Exception:
            pass
    
    def _log(self, message, level="INFO"):
        """记录日志"""
        if self.log_callback:
            self.log_callback(message, level)
        else:
            logger.info(message)
    
    def connect_wifi(
        self,
        host: str,
        password: str,
        port: int | None = None,
        timeout: float | None = None,
        reconnect: bool = False,
    ):
        """经小屏 gRPC（sendMessage 双向流）连接主控透传通道。

        密码走 metadata Access Code 校验，不调用 Register（避免改写小屏注册密码）。
        """
        try:
            if self.is_connected() or self.serial_port is not None:
                self.disconnect()
            sock_timeout = min(float(timeout if timeout is not None else SERIAL_TIMEOUT), 15.0)
            wifi_port = int(port if port is not None else DEFAULT_WIFI_SCREEN_PORT)
            from core.grpc_screen_bridge import GrpcScreenBridge

            bridge = GrpcScreenBridge()
            ok, msg = bridge.connect(
                host,
                password,
                port=wifi_port,
                timeout=sock_timeout,
                reconnect=reconnect,
            )
            if not ok:
                return False, msg
            bridge.set_link_lost_callback(self._on_bridge_link_lost)
            self._start_link_probe(bridge)
            with self._port_lock:
                self.serial_port = bridge
                self.connection_mode = "wifi"
                self._io_cancel.clear()
                self._response_wait_cancel.clear()
            return True, msg
        except Exception as e:
            from core.grpc_screen_bridge import format_grpc_connect_failure

            return False, format_grpc_connect_failure(str(e))

    def connect(self, port, baudrate, data_bits, stop_bits, parity, flow_control="None", timeout=None):
        """连接串口"""
        try:
            if self.is_connected() or self.serial_port is not None:
                self.disconnect()
            # 使用传入的超时或默认超时
            serial_timeout = timeout if timeout is not None else SERIAL_TIMEOUT
            serial = _pyserial()

            opened = serial.Serial(
                port=port,
                baudrate=baudrate,
                bytesize=data_bits,
                stopbits=stop_bits,
                parity=parity,
                timeout=serial_timeout,
                xonxoff=(flow_control == "XON/XOFF"),
                rtscts=(flow_control == "RTS/CTS"),
                dsrdtr=(flow_control == "DSR/DTR")
            )
            with self._port_lock:
                self.serial_port = opened
                self.connection_mode = "serial"
                self._io_cancel.clear()
                self._response_wait_cancel.clear()
            return True, "连接成功"
        except Exception as e:
            return False, f"连接失败: {str(e)}"
    
    def _start_link_probe(self, bridge) -> None:
        """小屏连上后开始旁路采样，断连报告不占用业务流。"""
        self._stop_link_probe()
        from core.screen_link_probe import ScreenLinkProbe

        probe = ScreenLinkProbe(bridge.host, bridge.port, bridge.link_facts)
        probe.start()
        self._link_probe = probe

    def _stop_link_probe(self) -> None:
        probe = self._link_probe
        self._link_probe = None
        if probe is not None:
            probe.stop()

    def take_link_probe_report(self, trigger: str) -> str:
        """取出当前采样拼成的断连诊断；没有探针时返回空串。"""
        probe = self._link_probe
        if probe is None:
            return ""
        try:
            return probe.format_disconnect_report(trigger)
        except Exception as exc:
            return f"小屏断连诊断失败：{exc}"

    def disconnect(self):
        """断开串口或小屏 gRPC"""
        self._stop_link_probe()
        self._io_cancel.set()
        self._response_wait_cancel.set()
        with self._port_lock:
            port = self.serial_port
            mode = self.connection_mode
            if port is None:
                self.connection_mode = "serial"
                return False, "未连接"
            was_open = bool(getattr(port, "is_open", False))
            try:
                port.close()
            except Exception:
                pass
            finally:
                self.serial_port = None
                self.connection_mode = "serial"
            if mode == "wifi":
                return True, "小屏 gRPC 已断开"
            if not was_open:
                return False, "未连接"
            return True, "断开成功"
    
    def is_connected(self):
        """检查串口是否连接"""
        return self.serial_port and self.serial_port.is_open

    def set_camera_frame_callback(self, callback) -> None:
        """WiFi 模式下注册摄像头帧回调；串口模式忽略。"""
        port = self.serial_port
        if port is not None and hasattr(port, "set_camera_frame_callback"):
            port.set_camera_frame_callback(callback)

    def set_camera_stream_note_callback(self, callback) -> None:
        """WiFi 模式下注册图像流说明回调；串口模式忽略。"""
        port = self.serial_port
        if port is not None and hasattr(port, "set_camera_stream_note_callback"):
            port.set_camera_stream_note_callback(callback)

    def open_camera(self, camera_type: str = "TOPVIEW") -> tuple[bool, str]:
        """打开小屏摄像头图像流（需 WiFi/gRPC）。"""
        if not self.is_wifi_mode:
            return False, "摄像头预览需要「小屏连接 (gRPC)」，当前为串口模式"
        port = self.serial_port
        if port is None or not hasattr(port, "open_camera"):
            return False, "小屏 gRPC 未连接"
        return port.open_camera(camera_type)

    def close_camera(self, camera_type: str = "TOPVIEW") -> tuple[bool, str]:
        """关闭小屏摄像头图像流。"""
        port = self.serial_port
        if port is None or not hasattr(port, "close_camera"):
            return False, "小屏 gRPC 未连接或非 WiFi 模式"
        return port.close_camera(camera_type)

    def set_gcode_message_callback(self, callback) -> None:
        """WiFi 模式下注册小屏 Gcode 回包回调；串口模式忽略。"""
        port = self.serial_port
        if port is not None and hasattr(port, "set_gcode_message_callback"):
            port.set_gcode_message_callback(callback)

    def send_gcode_file_to_screen(
        self,
        path: str,
        *,
        encoding: str = "utf-8",
        wrap_mode: str = "chunked",
    ) -> tuple[bool, str]:
        """向小屏发送 G-code 文件（ContentType.Gcode）。仅 WiFi/gRPC 模式。

        wrap_mode:
          - ``chunked``: begin/chunk/end 分片（与 auto_test3 一致，默认）
          - ``raw``: 单条裸正文（联调用）
          - ``name_header``: 单条 UTF-8 ``文件名\\n`` + 正文（联调用）
        """
        from pathlib import Path

        from core.gcode_screen_transfer import (
            build_gcode_transfer_messages,
            build_named_gcode_bytes,
        )

        if not self.is_wifi_mode:
            return False, "向小屏传文件需要「小屏连接 (gRPC)」，当前为串口模式"
        port = self.serial_port
        if port is None or not getattr(port, "is_open", False):
            return False, "小屏 gRPC 未连接"
        if not hasattr(port, "write_gcode_content"):
            return False, "当前连接不支持 Gcode 文件发送"

        file_path = Path(path)
        if not file_path.is_file():
            return False, f"文件不存在: {path}"
        suffix = file_path.suffix.lower()
        if suffix not in (".nc", ".gcode", ".txt", ".cnc", ".ngc"):
            return False, f"不支持的扩展名: {suffix or '(无)'}（请使用 .nc / .gcode / .txt）"

        enc = (encoding or "utf-8").strip().lower() or "utf-8"
        mode = (wrap_mode or "chunked").strip().lower() or "chunked"
        if mode not in ("chunked", "raw", "name_header"):
            return False, f"未知包装格式: {wrap_mode}"

        try:
            raw = file_path.read_bytes()
        except OSError as e:
            return False, f"读取文件失败: {e}"

        name = file_path.name
        try:
            if mode == "chunked":
                # 与 auto_test3 一致：文件名头 + 原始文件字节，再分片
                full_bytes = build_named_gcode_bytes(file_path, body=raw)
                messages = build_gcode_transfer_messages(full_bytes)
                if hasattr(port, "write_gcode_messages"):
                    n = port.write_gcode_messages(messages)
                else:
                    n = 0
                    for msg in messages:
                        n += port.write_gcode_content(msg)
                return (
                    True,
                    f"已发送 {name}（{len(full_bytes)} 字节载荷，"
                    f"{len(messages)} 条消息，wrap=chunked）",
                )

            text = raw.decode(enc, errors="replace")
            body = text.encode(enc, errors="replace")
            if mode == "name_header":
                payload = name.encode("utf-8") + b"\n" + body
            else:
                payload = body
            n = port.write_gcode_content(payload)
        except LookupError:
            return False, f"不支持的编码: {encoding}"
        except OSError as e:
            return False, str(e)
        except Exception as e:
            return False, f"发送失败: {e}"

        return (
            True,
            f"已发送 {name}（{n} 字节，encoding={enc}，wrap={mode}）",
        )

    @staticmethod
    def _command_is_status_poll(command) -> bool:
        """``?`` / 0x3F 状态查询：响应本身就是尖括号状态行，不可剥离。"""
        if isinstance(command, bytes):
            if len(command) >= 9 and command[:2] == FRAME_HEADER and command[-1:] == FRAME_TAIL:
                plen = command[4]
                payload = command[5 : 5 + plen]
            else:
                payload = command
            return payload.strip(b"\r\n") in (b"?", b"\x3f")
        if isinstance(command, str):
            text = command.strip()
            return text in ("?", "0x3F", "0x3f", "3F", "3f")
        return False

    def _log_rx_after_send(self, command, response: bytes) -> None:
        """记录发送后原始响应；非状态查询时去掉周期性 <Ready|...>，避免 OTA/$V 等刷屏。"""
        if not response:
            self._log("未接收到响应数据")
            return
        show = response
        if (
            not self._command_is_status_poll(command)
            and self._should_filter_periodic_status_reports()
        ):
            show = strip_cnc_status_reports_from_rx(response)
            if not show:
                self._log("直接读取到响应数据: (仅含周期性状态上报，已省略)")
                return
        if self.is_wifi_mode:
            self._log(f"直接读取到响应数据: {format_wifi_wire_log(show)}")
        else:
            self._log(f"直接读取到响应数据: {show.hex().upper()}")

    def _read_raw_response_after_send(
        self,
        *,
        port_lock_held: bool = False,
        total_timeout: float | None = None,
        idle_sec: float | None = None,
        on_progress=None,
        idle_ignores_status: bool = False,
        stop_on_status_line: bool = False,
    ):
        """发送后读取响应：总超时内读满缓冲区，静默 idle_sec 则结束。

        ``port_lock_held=True`` 时调用方已持有 ``port_lock``，避免实时监控线程抢读应答。
        ``idle_ignores_status=True`` 时，周期状态（``<Ready|...>`` / ``MS:...``）不刷新静默计时，
        避免 ``$$`` 被心跳拖到总超时。``$A`` 等多帧长间隔不要开，以免半包返回。
        ``stop_on_status_line=True`` 时，缓冲里已有完整状态行则再等约 40ms 就返回。
        若缓冲区末尾仍有未收齐的 FE FE 帧，即使短暂静默也会继续等。
        ``on_progress`` 仅在业务字节变长时调用，且至少间隔 120ms。
        """
        if self._io_cancel.wait(POST_SEND_SETTLE_SEC):
            return b""
        if self._response_wait_cancel.is_set():
            return b""
        response = bytearray()
        start = time.monotonic()
        last_rx = start
        last_business_rx = start
        business_len = 0
        last_progress = 0.0
        status_ready_at = 0.0
        total = float(total_timeout) if total_timeout is not None else RESPONSE_TOTAL_TIMEOUT_SEC
        idle = float(idle_sec) if idle_sec is not None else RESPONSE_RX_IDLE_SEC

        def _read_available() -> bytes:
            """读取串口当前可读缓冲。"""
            if not (self.serial_port and self.serial_port.is_open):
                return b""
            n = self.serial_port.in_waiting
            if n > 0:
                return self.serial_port.read(n)
            return b""

        while (
            not self._io_cancel.is_set()
            and not self._response_wait_cancel.is_set()
            and time.monotonic() - start < total
        ):
            try:
                if port_lock_held:
                    chunk = _read_available()
                else:
                    with self._port_lock:
                        chunk = _read_available()
                now = time.monotonic()
                if chunk:
                    response.extend(chunk)
                    last_rx = now
                    business_len_now = len(_business_rx_for_idle(response))
                    if business_len_now > business_len:
                        business_len = business_len_now
                        last_business_rx = now
                        if on_progress is not None and (
                            last_progress <= 0.0 or (now - last_progress) >= 0.12
                        ):
                            last_progress = now
                            try:
                                on_progress(bytes(response))
                            except Exception:
                                pass
                silent = bool(response) and not chunk and (now - last_rx) >= idle
                business_idle = (
                    idle_ignores_status
                    and business_len > 0
                    and (now - last_business_rx) >= idle
                )
                status_ready = False
                if stop_on_status_line and response:
                    if extract_cnc4_bracket_status_line_from_rx(response):
                        if status_ready_at <= 0.0:
                            status_ready_at = now
                        elif (now - status_ready_at) >= 0.04:
                            status_ready = True
                if (
                    silent or business_idle or status_ready
                ) and not _response_buffer_has_incomplete_fe_fe(response):
                    break
            except Exception as e:
                self._notify_io_failure(e, "read_response")
                break
            if self._io_cancel.wait(SERIAL_POLL_INTERVAL_SEC):
                break
            if self._response_wait_cancel.is_set():
                break
        return bytes(response)
    
    def determine_message_type(self, command):
        """根据命令长度确定消息类型"""
        if isinstance(command, str):
            # 两个字节内的命令为实时消息
            if len(command) <= 2:
                return MESSAGE_TYPE_REALTIME
            else:
                return MESSAGE_TYPE_QUEUE
        elif isinstance(command, bytes):
            # 两个字节内的命令为实时消息
            if len(command) <= 2:
                return MESSAGE_TYPE_REALTIME
            else:
                return MESSAGE_TYPE_QUEUE
        return MESSAGE_TYPE_QUEUE
    
    def _parse_wifi_response(self, response: bytes) -> dict:
        """小屏 gRPC 应答：多层解码后优先解析 FE FE 帧，否则按明文/二进制载荷处理。"""
        if not response:
            return {"raw": response, "error_code": None, "error_message": "无响应", "frames": []}
        for candidate in wifi_response_decode_candidates(response):
            if len(candidate) >= 2 and candidate[:2] == FRAME_HEADER:
                return self._parse_response(candidate, MESSAGE_TYPE_REALTIME, 0)
        if len(response) >= 2 and response[:2] == FRAME_HEADER:
            return self._parse_response(response, MESSAGE_TYPE_REALTIME, 0)
        text = response.decode("utf-8", errors="replace")
        err_code = 0x00
        err_msg = ""
        low = text.lower()
        if "error:" in low:
            err_code = None
            err_msg = text.strip()
        return {
            "raw": response,
            "error_code": err_code,
            "error_message": err_msg,
            "payload_text": text,
            "frames": [
                {
                    "message_id": 0x06,
                    "sequence": 0,
                    "payload_length": len(response),
                    "payload": response,
                    "crc_valid": True,
                    "error_code": err_code,
                    "error_message": err_msg,
                }
            ],
        }

    def send_command(self, command, message_type=None, max_retries=3):
        """发送命令。未连接时立即返回失败，避免空转循环刷日志。"""
        if not self.is_connected():
            return False, self._not_connected_message()
        self._begin_rx_interest()
        try:
            return self._send_command_body(command, message_type=message_type, max_retries=max_retries)
        finally:
            self._end_rx_interest()

    def _send_command_body(self, command, message_type=None, max_retries=3):
        """send_command 实际发送/重试逻辑（须已 begin RX interest）。"""
        retries = 0
        while retries < max_retries:
            if self._io_cancel.is_set():
                return False, self._not_connected_message()
            try:
                if self.is_wifi_mode:
                    wire = command_to_wifi_wire(command)
                    self._log(f"发送数据(gRPC): {format_wifi_wire_log(wire)}")
                    with self._port_lock:
                        if not self.is_connected():
                            return False, self._not_connected_message()
                        self._response_wait_cancel.clear()
                        self.serial_port.write(wire)
                        response = self._read_raw_response_after_send(port_lock_held=True)
                    self._log_rx_after_send(command, response)
                    response_info = self._parse_wifi_response(response)
                    response_info["frame_info"] = {
                        "wire": wire,
                        "payload": wire,
                        "wifi_mode": True,
                    }
                    return True, response_info

                # 检查是否已经是完整的帧（以FE FE开头，以FA结尾）
                if isinstance(command, bytes) and len(command) >= 9 and command[:2] == FRAME_HEADER and command[-1:] == FRAME_TAIL:
                    # 已经是完整的帧，直接发送
                    frame = command
                    
                    # 解析帧信息
                    message_type = frame[2]
                    sequence = frame[3]
                    payload_length = frame[4]
                    payload = frame[5:5+payload_length]
                    
                    # 发送数据
                    hex_str = ' '.join(f'{b:02X}' for b in frame)
                    self._log(f"发送数据: {hex_str}")
                    response = b""
                    with self._port_lock:
                        if not self.is_connected():
                            return False, self._not_connected_message()
                        self._response_wait_cancel.clear()
                        self.serial_port.write(frame)
                        response = self._read_raw_response_after_send(port_lock_held=True)

                    self._log_rx_after_send(command, response)

                    # 解析响应
                    response_info = self._parse_response(response, message_type, sequence)

                    # 添加帧信息到响应
                    frame_info = {
                        'frame': bytes(frame),
                        'frame_header': FRAME_HEADER,
                        'message_type': message_type,
                        'sequence': sequence,
                        'payload_length': payload_length,
                        'payload': payload,
                        'crc': (frame[-3] << 8) | frame[-2],
                        'crc_bytes': frame[-3:-1],
                        'frame_tail': FRAME_TAIL
                    }
                    response_info['frame_info'] = frame_info

                else:
                    # 不是完整的帧，需要构建帧
                    # 自动确定消息类型
                    if message_type is None:
                        message_type = self.determine_message_type(command)
                    
                    # 构建帧（实时载荷按 Latin-1，避免 0xE4 等被 UTF-8 编成 C3 A4）
                    if isinstance(command, bytes):
                        payload = command
                    elif message_type == MESSAGE_TYPE_REALTIME:
                        payload = command.encode("latin-1")
                    else:
                        payload = command.encode("utf-8")
                    
                    # 检查载荷长度
                    payload_length = len(payload)
                    if payload_length > 255:
                        return False, "载荷超出255字节"
                    
                    # 根据消息类型获取序号
                    if message_type == MESSAGE_TYPE_QUEUE:
                        sequence = self.queue_sequence
                    else:
                        sequence = self.realtime_sequence
                    
                    # 构建帧 - 使用bytearray提高性能
                    frame = bytearray()
                    frame.extend(FRAME_HEADER)
                    frame.append(message_type)
                    frame.append(sequence)
                    frame.append(payload_length)  # 1字节载荷长度
                    frame.extend(payload)
                    
                    # 计算CRC（从帧头开始到载荷数据结束）
                    crc = calculate_crc(bytes(frame))  # 从帧头开始计算
                    
                    # CRC使用大端序
                    frame.append((crc >> 8) & 0xFF)
                    frame.append(crc & 0xFF)
                    frame.extend(FRAME_TAIL)
                    
                    # 发送数据
                    hex_str = ' '.join(f'{b:02X}' for b in frame)
                    self._log(f"发送数据: {hex_str}")
                    response = b""
                    with self._port_lock:
                        if not self.is_connected():
                            return False, self._not_connected_message()
                        self._response_wait_cancel.clear()
                        self.serial_port.write(frame)
                        response = self._read_raw_response_after_send(port_lock_held=True)

                    self._log_rx_after_send(command, response)

                    # 解析响应
                    response_info = self._parse_response(response, message_type, sequence)

                    # 添加帧信息到响应
                    frame_info = {
                        'frame': bytes(frame),
                        'frame_header': FRAME_HEADER,
                        'message_type': message_type,
                        'sequence': sequence,
                        'payload_length': payload_length,
                        'payload': payload,
                        'crc': crc,
                        'crc_bytes': bytes(frame[-3:-1]),
                        'frame_tail': FRAME_TAIL
                    }
                    response_info['frame_info'] = frame_info

                    # 如果响应成功，更新序号
                    if response_info.get('error_code') == 0x00:
                        if message_type == MESSAGE_TYPE_QUEUE:
                            self.queue_sequence = (self.queue_sequence + 1) % 256
                        else:
                            self.realtime_sequence = (self.realtime_sequence + 1) % 256
                
                return True, response_info
            except Exception as e:
                retries += 1
                if retries >= max_retries:
                    return False, f"发送失败: {str(e)}"
                # 短暂延迟后重试
                if self._io_cancel.wait(0.1):
                    return False, self._not_connected_message()
    
    def _receive_response(self):
        """接收响应"""
        try:
            start_time = time.monotonic()
            response_data = bytearray()
            last_receive_time = start_time
            
            # 循环检查缓冲区和串口，直到超时
            while (
                not self._io_cancel.is_set()
                and time.monotonic() - start_time < RESPONSE_TOTAL_TIMEOUT_SEC
            ):
                # 检查缓冲区
                with self._buffer_lock:
                    if self._response_buffer:
                        response_data.extend(self._response_buffer)
                        self._response_buffer.clear()
                        self._response_event.clear()
                        last_receive_time = time.monotonic()
                
                # 直接检查串口是否有数据可读
                if self.serial_port and self.serial_port.is_open:
                    if self.serial_port.in_waiting > 0:
                        try:
                            data = self.serial_port.read(self.serial_port.in_waiting)
                            if data:
                                self._log(f"直接读取数据: {data.hex().upper()}")
                                response_data.extend(data)
                                last_receive_time = time.monotonic()
                        except Exception as e:
                            self._notify_io_failure(e, "read_buffer")
                            self._log(f"直接读取数据失败: {str(e)}", "WARNING")
                            break
                
                if self._io_cancel.wait(SERIAL_POLL_INTERVAL_SEC):
                    break
            
            # 最后再检查一次缓冲区
            with self._buffer_lock:
                if self._response_buffer:
                    response_data.extend(self._response_buffer)
                    self._response_buffer.clear()
                self._response_event.clear()
            
            # 记录接收到的响应数据
            if response_data:
                self._log(f"接收到响应数据: {response_data.hex().upper()}")
            else:
                self._log("未接收到响应数据")
            
            return bytes(response_data)
        except Exception as e:
            self._log(f"接收响应失败: {str(e)}", "WARNING")
            return f"接收失败: {str(e)}"
    
    def _parse_response(self, response, expected_message_type, expected_sequence):
        """解析响应"""
        if isinstance(response, str):
            return {"error": response}
        
        response_info = {"raw": response}
        
        # 尝试分割多个帧
        frame_header = FRAME_HEADER
        frame_tail = FRAME_TAIL
        header_len = len(frame_header)
        tail_len = len(frame_tail)
        response_len = len(response)
        
        # 预分配帧列表
        frames = []
        i = 0
        
        while i < response_len:
            # 查找帧头
            if i + header_len <= response_len and response[i:i+header_len] == frame_header:
                # 帧头找到，开始查找帧尾
                # 优化：根据最小帧长度计算搜索范围
                min_frame_len = 8  # 最小帧长度
                max_search = min(i + 264, response_len)  # 最大帧长度（255字节载荷）
                
                # 快速查找帧尾
                tail_pos = response.find(FRAME_TAIL, i + min_frame_len - 1, max_search)
                if tail_pos != -1:
                    # 找到帧尾
                    frames.append(response[i:tail_pos+tail_len])
                    i = tail_pos + tail_len
                else:
                    # 没有找到帧尾
                    break
            else:
                i += 1
        
        # 预分配帧信息列表（主控 节3.4 错码，非单板外设协议）
        frame_info = []
        for frame in frames:
            if len(frame) < 9:  # 至少需要帧头(2) + 消息ID(1) + 消息索引(1) + 载荷长度(1) + 载荷(至少1) + CRC(2) + 帧尾(1)
                continue
            
            message_id = frame[2]
            sequence = frame[3]
            payload_length = frame[4]
            
            # 检查载荷长度是否合理
            if payload_length > 255 or len(frame) < 8 + payload_length:
                continue
            
            payload = frame[5:5+payload_length]  # 精确提取载荷
            
            # 验证CRC
            crc_calculated = calculate_crc(frame[:5+payload_length])  # 从帧头开始到载荷数据结束
            crc_received = (frame[5+payload_length] << 8) | frame[5+payload_length+1]
            crc_valid = (crc_calculated == crc_received)
            
            frame_data = {
                "message_id": message_id,
                "sequence": sequence,
                "payload_length": payload_length,
                "payload": payload,
                "crc_valid": crc_valid
            }
            
            if payload_length > 0:
                err_code, err_msg = serial_parse_payload_error(
                    message_id, payload, payload_length
                )
                if err_code is not None:
                    frame_data["error_code"] = err_code
                    frame_data["error_message"] = MAIN_CTRL_ERROR_CODE.get(
                        int(err_code) & 0xFF, f"0x{int(err_code) & 0xFF:02X} 表外(节3.4)"
                    )
                elif err_msg:
                    frame_data["error_code"] = None
                    frame_data["error_message"] = err_msg
                else:
                    frame_data["error_code"] = None
                    frame_data["error_message"] = ""
            
            # 验证消息类型和序号
            if expected_message_type == MESSAGE_TYPE_QUEUE:
                # 队列消息的成功响应是0x02，失败响应是0x03
                if message_id == 0x02 or message_id == 0x03:
                    frame_data["response_type"] = "队列消息响应"
            elif expected_message_type == MESSAGE_TYPE_REALTIME:
                # 实时消息的响应是0x05
                if message_id == 0x05:
                    frame_data["response_type"] = "实时消息响应"
            
            # 验证序号
            frame_data["sequence_valid"] = (sequence == expected_sequence)
            
            frame_info.append(frame_data)
        
        response_info["frames"] = frame_info
        
        # 提取有效响应的错误码和序列号
        if frame_info:
            # 寻找与预期消息类型匹配的响应帧
            matched_frame = None
            for frame in frame_info:
                # 检查是否是对队列消息的响应（0x02 或 0x03）
                if frame.get("message_id") in [0x02, 0x03, 0x05]:
                    matched_frame = frame
                    break
            
            # 如果没有找到匹配的帧，使用第一个帧
            if not matched_frame:
                matched_frame = frame_info[0]
            
            if matched_frame.get("error_code") is not None:
                response_info["error_code"] = matched_frame["error_code"]
                response_info["error_message"] = matched_frame.get("error_message", "未知")
            else:
                response_info["error_code"] = None
                em = matched_frame.get("error_message") or ""
                response_info["error_message"] = em or "无节3.4错码(非0x02/0x03/0x05或0x06为文本时)"
            
            # 添加序列号信息
            response_info["sequence"] = matched_frame.get("sequence", 0)
            response_info["sequence_valid"] = matched_frame.get("sequence_valid", False)
        else:
            response_info["error_code"] = None
            response_info["error_message"] = "无响应帧"
            response_info["sequence"] = 0
            response_info["sequence_valid"] = False
        
        return response_info
    
    def get_available_ports(self):
        """获取可用串口列表"""
        import serial.tools.list_ports
        ports = serial.tools.list_ports.comports()
        return [port.device for port in ports]
