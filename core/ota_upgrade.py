import os
import re
import time
import threading
import logging
from utils.grbl_errors import (
    enrich_grbl_error_lines,
    response_text_indicates_gcode_lock,
    response_text_indicates_letter_expected,
)
from core.cnc4_protocol import (
    strip_cnc_status_report_lines,
    strip_cnc_status_reports_from_rx,
)

logger = logging.getLogger(__name__)

# 串口监控主动上报中识别 OTA/Bootloader 相关载荷（用于镜像到 OTA 页日志）
OTA_ACTIVE_REPORT_MARKERS = (
    b"ENTER_OTA_MODE",
    b"BEGIN_UPDATE",
    b"UPDATE_SUCCESS",
    b"UPDATE_FAIL",
    b"UPDATE_TIMEOUT",
    b"[UPDATE_STOP]",
    b"main-version",
    b"-version:",
    b"[version",
    b"MSG:",
    b"G-code lock",
    b"Please unlock",
    b"$REV=",
    b"[REV",
)


def serial_data_is_ota_active_report(data: bytes) -> bool:
    """判断串口缓冲片段是否含 OTA/版本/升级相关关键字（镜像到 OTA 页日志）。

    先去掉周期性 ``<Ready|...>``，避免状态报文误触发镜像刷屏。
    """
    if not data:
        return False
    cleaned = strip_cnc_status_reports_from_rx(data)
    if not cleaned:
        return False
    return any(marker in cleaned for marker in OTA_ACTIVE_REPORT_MARKERS)


def _hex_spaced(raw: bytes) -> str:
    """??????????????????????"""
    return " ".join(f"{b:02X}" for b in raw)


def _ymodem_serial_hex_preview(data: bytes, max_bytes: int = 48) -> str:
    """串口 Ymodem 调试：长度 + 前若干字节的十六进制。"""
    if not data:
        return "0字节"
    n = len(data)
    chunk = data[:max_bytes]
    hx = _hex_spaced(chunk)
    if n > max_bytes:
        return f"{n}字节, 前{max_bytes}字节: {hx} …"
    return f"{n}字节: {hx}"


def parse_fe_fe_payload_strings(raw: bytes) -> str:
    """从串口原始字节中提取 FE FE 协议帧内的可打印载荷；多帧以 | 连接。"""
    response_str = ""
    index = 0
    while index < len(raw):
        if index + 1 < len(raw) and raw[index] == 0xFE and raw[index + 1] == 0xFE:
            if index + 8 <= len(raw):
                payload_length = raw[index + 4]
                if index + 5 + payload_length + 3 <= len(raw):
                    payload = raw[index + 5 : index + 5 + payload_length]
                    try:
                        payload_str = payload.decode("utf-8", errors="ignore")
                        payload_str = "".join(
                            c for c in payload_str if 32 <= ord(c) <= 126 or c in "\r\n\t"
                        )
                        if payload_str:
                            if response_str:
                                response_str += " | "
                            response_str += payload_str
                    except Exception:
                        hex_str = " ".join(f"{b:02X}" for b in payload)
                        if response_str:
                            response_str += " | "
                        response_str += hex_str
                    index += 5 + payload_length + 3
                    continue
                index += 2
            else:
                index += 2
        else:
            index += 1
    if not response_str:
        return response_str
    return enrich_grbl_error_lines(response_str)


def format_serial_chunk_with_parse(label: str, raw: bytes, *, max_hex_chars: int = 1200) -> str:
    """日志一行：十六进制 + 自动协议载荷解析（若有）；过长时分行便于 OTA 日志区阅读。"""
    if not raw:
        return f"{label}: (空)"
    parsed = parse_fe_fe_payload_strings(raw)
    if not parsed:
        try:
            plain = raw.decode("utf-8", errors="ignore").strip()
        except Exception:
            plain = ""
        if plain and re.search(r"(?i)error:\s*\d+", plain):
            parsed = enrich_grbl_error_lines(plain)
    hx = _hex_spaced(raw)
    if len(hx) > max_hex_chars:
        hx = hx[:max_hex_chars] + f" …(共 {len(raw)} 字节，已截断显示)"
    if parsed:
        lines = [f"{label}: {hx}", f"  解析: {parsed}"]
        return "\n".join(lines)
    return f"{label}: {hx}"


class OTAUpgrade:
    """经串口进入 Bootloader/Ymodem 完成固件升级。"""
    def __init__(self, serial_comm):
        """???????????? OTA ???"""
        self.serial_comm = serial_comm
        self.current_mode = "APP"  # APP, Bootloader, Ymodem
        self.ymodem = None
        self.transfer_in_progress = False
        self.transfer_progress = 0
        self.transfer_callback = None
        self.log_callback = None
        self.sequence = 0  # 序列号，0-255循环
    
    def set_log_callback(self, callback):
        """设置日志回调函数"""
        self.log_callback = callback
    
    def _log(self, message, level="INFO"):
        """记录日志（支持多行 message）。"""
        if not self.log_callback:
            logger.info(message)
            return
        text = str(message)
        if "\n" in text:
            for line in text.splitlines():
                if line.strip():
                    self.log_callback(line, level)
        else:
            self.log_callback(text, level)
    
    def set_transfer_callback(self, callback):
        """设置传输进度回调函数"""
        self.transfer_callback = callback
    
    def get_current_mode(self):
        """获取当前模式"""
        return self.current_mode
    
    def set_mode(self, mode):
        """设置当前模式"""
        self.current_mode = mode
    
    def send_app_command(self, command, _retry_depth: int = 0):
        """发送APP模式指令。``_retry_depth`` 限制序号校正/解锁后的递归重发次数。"""
        if not self.serial_comm.is_connected():
            return False, "串口未连接"
        if _retry_depth > 3:
            return False, "指令重发次数过多（序号校正/解锁）"
        try:
            # 构建并发送指令
            # APP模式指令是字符串指令，需要转换为帧格式
            frame = bytearray()
            frame.extend(b'\xFE\xFE')  # 帧头
            frame.append(0x01)  # 消息类型
            frame.append(self.sequence)  # 序列号
            frame.append(len(command))  # 载荷长度
            frame.extend(command.encode('utf-8'))  # 指令
            
            # 计算CRC
            from utils.crc_utils import calculate_crc
            crc = calculate_crc(bytes(frame))
            frame.append((crc >> 8) & 0xFF)
            frame.append(crc & 0xFF)
            frame.append(0xFA)  # 帧尾
            
            # 记录发送的序列号
            sent_sequence = self.sequence
            
            # 转换为十六进制字符串，用于日志显示
            self._log(f"发送APP指令: {command}")
            # 完整帧十六进制由 serial_comm.send_command 统一记录为「发送数据」，此处不再重复打印
            
            # 将bytearray转换为bytes类型，确保send_command方法能正确识别完整帧
            success, response_info = self.serial_comm.send_command(bytes(frame))
            if not success:
                err = response_info if isinstance(response_info, str) else str(response_info)
                return False, err
            raw = response_info.get("raw", b"") or b""
            response = strip_cnc_status_reports_from_rx(raw)
            if response:
                self._log(format_serial_chunk_with_parse("接收数据", response))
            response_str = parse_fe_fe_payload_strings(response)
            if not response_str:
                plain = (response_info.get("payload_text") or "").strip()
                if not plain and response:
                    plain = response.decode("utf-8", errors="ignore")
                response_str = strip_cnc_status_report_lines(plain)
            else:
                response_str = strip_cnc_status_report_lines(response_str)
            response_str = enrich_grbl_error_lines(response_str)

            # 检查响应中的序列号是否与发送的序列号匹配
            if 'sequence' in response_info:
                response_sequence = response_info['sequence']
                error_code = response_info.get('error_code', 0)
                
                # 检查是否是消息序号错误
                if error_code == 0x03:  # 消息序号错误
                    self._log(f"消息序号错误，调整序列号为: {response_sequence}")
                    # 调整序列号为设备期望的值
                    self.sequence = response_sequence
                    # 重新发送指令
                    return self.send_app_command(command, _retry_depth=_retry_depth + 1)
                elif response_sequence == sent_sequence:
                    self._log(f"序列号校验通过: 发送={sent_sequence}, 接收={response_sequence}")
                    # 序列号自增，0-255循环
                    self.sequence = (self.sequence + 1) % 256
                else:
                    self._log(f"序列号校验失败: 发送={sent_sequence}, 接收={response_sequence}")
                    # 调整序列号为设备返回的值
                    self.sequence = response_sequence
            else:
                # 序列号自增，0-255循环
                self.sequence = (self.sequence + 1) % 256
            
            # 检查是否进入Bootloader
            if "[ENTER_OTA_MODE]" in response_str:
                self.set_mode("Bootloader")
                self._log("进入Bootloader模式")
            
            # 检查是否收到Ymodem模式的特征响应（'C'字符，十六进制43）
            if b'C' in response or 0x43 in response:
                self.set_mode("Ymodem")
                self._log("收到Ymodem特征响应，进入Ymodem模式")
            
            # 检查是否需要解锁
            if "MSG:Please unlock" in response_str:
                self._log("设备需要解锁，发送解锁指令")
                # 发送解锁指令
                unlock_success, unlock_response = self.send_app_command("$X")
                if unlock_success:
                    self._log("解锁成功，重新发送原指令")
                    # 重新发送原指令
                    return self.send_app_command(command, _retry_depth=_retry_depth + 1)
                else:
                    self._log(f"解锁失败: {unlock_response}", "ERROR")
                    return False, f"解锁失败: {unlock_response}"
            
            self._log(f"指令响应: {response_str}")
            return True, response_str
        except Exception as e:
            return False, f"发送指令失败: {str(e)}"
    
    def send_bootloader_command(self, command, _retry_depth: int = 0):
        """发送Bootloader模式指令。"""
        if not self.serial_comm.is_connected():
            return False, "串口未连接"
        if _retry_depth > 3:
            return False, "指令重发次数过多（序号校正）"
        try:
            # 构建并发送指令
            # Bootloader指令是十六进制指令
            frame = bytearray()
            frame.extend(b'\xFE\xFE')  # 帧头
            frame.append(0x01)  # 消息类型
            frame.append(self.sequence)  # 序列号
            frame.append(0x01)  # 载荷长度
            frame.append(command)  # 指令
            
            # 计算CRC
            from utils.crc_utils import calculate_crc
            crc = calculate_crc(bytes(frame))
            frame.append((crc >> 8) & 0xFF)
            frame.append(crc & 0xFF)
            frame.append(0xFA)  # 帧尾
            
            # 记录发送的序列号
            sent_sequence = self.sequence
            
            # 转换为十六进制字符串，用于日志显示
            self._log(f"发送Bootloader指令: 0x{command:02X}")
            # 完整帧十六进制由 serial_comm.send_command 统一记录，此处不再重复
            
            # 将bytearray转换为bytes类型，确保send_command方法能正确识别完整帧
            success, response_info = self.serial_comm.send_command(bytes(frame))
            if not success:
                err = response_info if isinstance(response_info, str) else str(response_info)
                return False, err
            response = strip_cnc_status_reports_from_rx(response_info.get("raw", b"") or b"")
            if response:
                self._log(format_serial_chunk_with_parse("接收数据", response))
            response_str = strip_cnc_status_report_lines(parse_fe_fe_payload_strings(response))
            if not response_str:
                plain = (response_info.get("payload_text") or "").strip()
                if not plain and response:
                    plain = response.decode("utf-8", errors="ignore")
                response_str = strip_cnc_status_report_lines(plain)
            response_str = enrich_grbl_error_lines(response_str)
            
            # 检查响应中的序列号是否与发送的序列号匹配
            if 'sequence' in response_info:
                response_sequence = response_info['sequence']
                error_code = response_info.get('error_code', 0)
                
                # 检查是否是消息序号错误
                if error_code == 0x03:  # 消息序号错误
                    self._log(f"消息序号错误，调整序列号为: {response_sequence}")
                    # 调整序列号为设备期望的值
                    self.sequence = response_sequence
                    # 重新发送指令
                    return self.send_bootloader_command(command, _retry_depth=_retry_depth + 1)
                elif response_sequence == sent_sequence:
                    self._log(f"序列号校验通过: 发送={sent_sequence}, 接收={response_sequence}")
                    # 序列号自增，0-255循环
                    self.sequence = (self.sequence + 1) % 256
                else:
                    self._log(f"序列号校验失败: 发送={sent_sequence}, 接收={response_sequence}")
                    # 调整序列号为设备返回的值
                    self.sequence = response_sequence
            else:
                # 序列号自增，0-255循环
                self.sequence = (self.sequence + 1) % 256
            
            # 检查响应
            if "[BEGIN_UPDATE]" in response_str:
                self.set_mode("Ymodem")
                self._log("进入Ymodem模式")
            elif "[UPDATE_SUCCESS]" in response_str:
                self._log("升级成功")
            elif "[UPDATE_FAIL]" in response_str:
                self._log("升级失败")
            elif "[UPDATE_TIMEOUT]" in response_str:
                self._log("升级超时")
            elif "[UPDATE_STOP]" in response_str:
                self.set_mode("Bootloader")
                self._log("停止升级，保持 Bootloader 模式等待退出")
            
            # 检查是否收到Ymodem模式的特征响应（'C'字符，十六进制43）
            if b'C' in response or 0x43 in response:
                self.set_mode("Ymodem")
                self._log("收到Ymodem特征响应，进入Ymodem模式")
            
            # 如果收到了Bootloader相关的响应，更新模式
            if any(msg in response_str for msg in ["[BEGIN_UPDATE]", "[UPDATE_SUCCESS]", "[UPDATE_FAIL]", "[UPDATE_TIMEOUT]", "[UPDATE_STOP]"]):
                if self.current_mode not in ["Bootloader", "Ymodem"]:
                    self.set_mode("Bootloader")
                    self._log("自动切换到Bootloader模式")
            
            # 检查是否需要解锁
            if "MSG:Please unlock" in response_str:
                self._log("设备需要解锁，发送解锁指令")
                # 发送解锁指令
                unlock_success, unlock_response = self.send_app_command("$X")
                if unlock_success:
                    self._log("解锁成功，重新发送原指令")
                    # 重新发送原指令
                    return self.send_bootloader_command(command, _retry_depth=_retry_depth + 1)
                else:
                    self._log(f"解锁失败: {unlock_response}", "ERROR")
                    return False, f"解锁失败: {unlock_response}"
            
            self._log(f"指令响应: {response_str}")
            return True, response_str
        except Exception as e:
            return False, f"发送指令失败: {str(e)}"
    
    def ymodem_send_file(self, file_path):
        """使用Ymodem协议发送文件"""
        # 去除模式校验，直接开始传输
        self.transfer_in_progress = True
        self.transfer_progress = 0
        ymodem_log_handler = None

        try:
            # 配置 ymodem 库（ModemSocket）的 logging，重定向到 OTA 日志
            class YmodemLogHandler(logging.Handler):
                """将库内 ModemSocket logger 的 DEBUG/INFO 等转发到 _log，并带上级别与源码位置。"""

                def emit(self, record: logging.LogRecord) -> None:
                    """? ymodem ?????? OTA ?????"""
                    try:
                        ota = self.ota_instance
                        if ota is None:
                            return
                        lvl = record.levelno
                        name = logging.getLevelName(lvl)
                        if isinstance(name, str) and name.startswith("Level "):
                            name = str(lvl)
                        loc = ""
                        if getattr(record, "pathname", None) and getattr(
                            record, "lineno", None
                        ):
                            loc = f" {os.path.basename(record.pathname)}:{record.lineno}"
                        msg = record.getMessage()
                        line = f"[Ymodem][{name}]{loc} {msg}"
                        if lvl >= logging.ERROR:
                            ota._log(line, "ERROR")
                        elif lvl >= logging.WARNING:
                            ota._log(line, "WARNING")
                        elif lvl >= logging.INFO:
                            ota._log(line, "INFO")
                        else:
                            ota._log(line, "DEBUG")
                    except Exception:
                        self.handleError(record)

            ymodem_logger = logging.getLogger("ModemSocket")
            ymodem_logger.setLevel(logging.DEBUG)
            ymodem_logger.propagate = False
            for h in list(ymodem_logger.handlers):
                ymodem_logger.removeHandler(h)

            ymodem_log_handler = YmodemLogHandler()
            ymodem_log_handler.ota_instance = self
            ymodem_logger.addHandler(ymodem_log_handler)

            _rx_calls = [0]
            _tx_calls = [0]
            _rx_bytes = [0]
            _tx_bytes = [0]

            # 打开文件
            with open(file_path, "rb") as f:

                def getc(size, timeout=10):
                    """????? ymodem ??????????"""
                    if not self.serial_comm.serial_port:
                        return b""
                    with self.serial_comm.port_lock:
                        chunk = self.serial_comm.serial_port.read(size)
                    _rx_calls[0] += 1
                    _rx_bytes[0] += len(chunk)
                    if chunk:
                        self._log(
                            "[Ymodem][串口RX] "
                            f"第{_rx_calls[0]}次 read(size={size}) "
                            f"累计收{_rx_bytes[0]}B → {_ymodem_serial_hex_preview(chunk)}",
                            "DEBUG",
                        )
                    return chunk

                def putc(data, timeout=10):
                    """????? ymodem ??????????"""
                    if not self.serial_comm.serial_port:
                        return 0
                    n = len(data)
                    _tx_calls[0] += 1
                    _tx_bytes[0] += n
                    self._log(
                        "[Ymodem][串口TX] "
                        f"第{_tx_calls[0]}次 write 本次{n}B 累计{_tx_bytes[0]}B → "
                        f"{_ymodem_serial_hex_preview(data)}",
                        "DEBUG",
                    )
                    with self.serial_comm.port_lock:
                        return self.serial_comm.serial_port.write(data)

                from ymodem.Socket import ProtocolType

                from core.ymodem_128_filename_socket import ModemSocket128FilenameHeader

                modem = ModemSocket128FilenameHeader(
                    getc, putc, protocol_type=ProtocolType.YMODEM
                )
                try:
                    pkt = getattr(modem, "_packet_size", "?")
                    st = getattr(modem, "protocol_subtype", "?")
                except Exception:
                    pkt, st = "?", "?"
                self._log(
                    f"[Ymodem] ModemSocket 已创建: ProtocolType.YMODEM, "
                    f"packet_size={pkt}, protocol_subtype={st}",
                    "DEBUG",
                )
                
                # 等待设备发送C
                self._log("等待设备发送C...")
                start_time = time.time()
                buffer = b''
                while time.time() - start_time < 10:  # 10秒超时
                    data = getc(1024, 1)  # 读取更多数据
                    if data:
                        buffer += data
                        self._log(format_serial_chunk_with_parse("收到数据", data))
                        
                        # 检查是否需要解锁
                        response_str = buffer.decode('utf-8', errors='ignore')
                        if "MSG:Please unlock" in response_str:
                            self._log("设备需要解锁，发送解锁指令")
                            # 发送解锁指令
                            unlock_success, unlock_response = self.send_app_command("$UNLOCK")
                            if unlock_success:
                                self._log("解锁成功，重新开始传输")
                                # 清空 buffer，重新等待设备发送C
                                buffer = b''
                                start_time = time.time()  # 重置超时计时器
                            else:
                                self._log(f"解锁失败: {unlock_response}", "ERROR")
                                self.transfer_in_progress = False
                                return False, f"解锁失败: {unlock_response}"
                        
                        if b'C' in buffer:
                            self._log("收到设备的C，开始传输文件")
                            break
                    time.sleep(0.1)
                else:
                    self.transfer_in_progress = False
                    buf_parsed = parse_fe_fe_payload_strings(buffer)
                    suffix = f"  |  解析: {buf_parsed}" if buf_parsed else ""
                    return False, (
                        f"超时，未收到设备的C，收到的内容: {_hex_spaced(buffer)}{suffix}"
                    )
                
                # 发送文件
                file_size = os.path.getsize(file_path)
                file_name = os.path.basename(file_path)
                
                self._log(f"开始传输文件: {file_name}, 大小: {file_size}字节")
                
                # 用于跟踪是否已经完成传输
                transfer_completed = False
                last_reported_pct = [-1]
                
                # 使用ymodem库发送文件，添加超时处理
                # ymodem.Socket.ModemSocket.send 回调签名为:
                #   callback(task_index, task.name, task.total, task.sent)
                # 第1个是文件序号(非百分比)，第3个为总字节数，第4个为已发送字节数 —— 勿与参数名 bytes_sent/total 顺序混淆
                def progress_callback(task_index, filename, bytes_total, bytes_sent):
                    """?? ymodem ????????????"""
                    nonlocal transfer_completed
                    
                    pct_f = (
                        (bytes_sent / bytes_total) * 100.0
                        if bytes_total > 0
                        else 0.0
                    )

                    # 如果已经完成传输，不再更新进度
                    if transfer_completed:
                        return

                    if bytes_total > 0:
                        percent = int(min(100, max(0, pct_f)))
                    else:
                        percent = 0

                    if percent == last_reported_pct[0] and percent not in (0, 100):
                        return
                    last_reported_pct[0] = percent

                    # 更新进度
                    self.transfer_progress = percent
                    if self.transfer_callback:
                        self.transfer_callback(percent)
                    if percent == 0 or percent == 100 or percent % 10 == 0:
                        self._log(
                            f"传输进度: {percent}%（{bytes_sent}/{bytes_total} 字节）"
                        )
                    
                    # 当进度达到100%时，标记传输完成
                    if percent >= 100:
                        transfer_completed = True
                
                transfer_result = [False]
                
                def transfer_thread():
                    """?????? ymodem ??????????"""
                    nonlocal transfer_result
                    try:
                        transfer_result[0] = modem.send([file_path], callback=progress_callback)
                    except Exception as e:
                        self._log(f"传输线程异常: {str(e)}", "ERROR")
                        transfer_result[0] = False
                
                # 启动传输线程
                thread = threading.Thread(target=transfer_thread)
                thread.daemon = True
                thread.start()
                
                # 等待传输完成，最多等待300秒（5分钟）
                thread.join(timeout=300)
                
                if thread.is_alive():
                    self._log("传输超时，设备无响应", "ERROR")
                    success = False
                else:
                    success = transfer_result[0]
                
                if not success:
                    self._log("Ymodem传输失败")
                    return False, "Ymodem传输失败"
                
                self._log("文件传输成功")
                self._log(
                    f"[Ymodem] 串口统计: RX {_rx_calls[0]}次/{_rx_bytes[0]}B, "
                    f"TX {_tx_calls[0]}次/{_tx_bytes[0]}B",
                    "DEBUG",
                )
                # 传输结束后不再自动发送任何指令（如 $V）；退出 Bootloader 等请使用界面按钮手动操作
                return True, "文件传输成功"
        except Exception as e:
            self._log(f"Ymodem传输失败: {str(e)}")
            return False, f"Ymodem传输失败: {str(e)}"
        finally:
            self.transfer_in_progress = False
            if ymodem_log_handler is not None:
                try:
                    lg = logging.getLogger("ModemSocket")
                    if ymodem_log_handler in lg.handlers:
                        lg.removeHandler(ymodem_log_handler)
                    lg.propagate = True
                except Exception:
                    pass
    
    def exit_bootloader(self, max_attempts=10, interval_sec=2.0, should_stop=None):
        """退出 Bootloader，重发 0xEE 直到收到 APP 侧响应（Lock、Letter expected 或 UPDATE_STOP）。"""
        if self.current_mode not in ["Bootloader", "Ymodem"]:
            self._log(
                f"当前模式标记为 {self.current_mode}，仍尝试发送 0xEE 确认退出 Bootloader",
                "WARNING",
            )

        last_response = ""
        for attempt in range(1, max_attempts + 1):
            if should_stop and should_stop():
                return False, "已取消"

            if attempt == 1:
                self._log("发送退出 Bootloader 0xEE…")
            else:
                self._log(f"重试退出 Bootloader 0xEE（第 {attempt}/{max_attempts} 次）…")

            result, response = self.send_bootloader_command(0xEE)
            last_response = response or ""

            got_app_response = (
                response_text_indicates_gcode_lock(response)
                or response_text_indicates_letter_expected(response)
                or "[UPDATE_STOP]" in response
            )
            if result and got_app_response:
                self.set_mode("APP")
                self._log("已收到 APP 侧响应，退出 Bootloader 成功")
                return True, response

            if result:
                self._log(f"尚未收到 APP 侧退出确认，响应: {response or '(空)'}")
            else:
                self._log(f"退出 Bootloader 发送失败: {last_response}", "WARNING")

            if attempt < max_attempts:
                self._log(f"等待 {interval_sec}s 后重试…")
                elapsed = 0.0
                while elapsed < interval_sec:
                    if should_stop and should_stop():
                        return False, "已取消"
                    step = min(0.5, interval_sec - elapsed)
                    time.sleep(step)
                    elapsed += step

        self._log("退出 Bootloader 失败：超时未收到 APP 侧退出确认", "ERROR")
        return False, last_response or "超时：未收到 APP 侧退出确认"
    
    def detect_mode(self):
        """自动检测模式"""
        try:
            # 发送$V查询版本
            success, response = self.send_app_command("$V")
            if success:
                if "[ENTER_OTA_MODE]" in response:
                    self.set_mode("Bootloader")
                else:
                    self.set_mode("APP")
                return True, self.current_mode
            
            # 尝试发送Bootloader指令
            success, response = self.send_bootloader_command(0x01)
            if success:
                if "[BEGIN_UPDATE]" in response:
                    self.set_mode("Ymodem")
                else:
                    self.set_mode("Bootloader")
                return True, self.current_mode
            
            return False, "无法检测模式"
        except Exception as e:
            return False, f"检测模式失败: {str(e)}"