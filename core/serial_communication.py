import serial
import time
import threading
import logging
from config.config import (
    SERIAL_TIMEOUT, FRAME_HEADER, FRAME_TAIL, 
    MESSAGE_TYPE_QUEUE, MESSAGE_TYPE_REALTIME,
    CRC_POLY, CRC_INIT
)
from utils.crc_utils import calculate_crc

# 配置日志
class MillisecondFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        import datetime
        dt = datetime.datetime.fromtimestamp(record.created)
        if datefmt:
            return dt.strftime(datefmt)
        else:
            return dt.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]

# 创建处理器
handler = logging.StreamHandler()
handler.setFormatter(MillisecondFormatter('[%(asctime)s] [%(levelname)s] %(message)s'))

# 配置根日志记录器
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
root_logger.addHandler(handler)
logger = logging.getLogger(__name__)

class SerialCommunication:
    def __init__(self):
        self.serial_port = None
        self.queue_sequence = 0
        self.realtime_sequence = 0
        self._response_buffer = bytearray()
        self._buffer_lock = threading.Lock()
        self._response_event = threading.Event()
        self._response_data = None
        self.log_callback = None
    
    def set_log_callback(self, callback):
        """设置日志回调函数"""
        self.log_callback = callback
    
    def _log(self, message, level="INFO"):
        """记录日志"""
        if self.log_callback:
            self.log_callback(message, level)
        else:
            logger.info(message)
    
    def connect(self, port, baudrate, data_bits, stop_bits, parity, flow_control="None", timeout=None):
        """连接串口"""
        try:
            # 使用传入的超时或默认超时
            serial_timeout = timeout if timeout is not None else SERIAL_TIMEOUT
            
            self.serial_port = serial.Serial(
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
            # 启动接收线程
            self._start_receive_thread()
            return True, "连接成功"
        except Exception as e:
            return False, f"连接失败: {str(e)}"
    
    def _start_receive_thread(self):
        """启动接收线程"""
        self._stop_event = threading.Event()
        self._receive_thread = threading.Thread(target=self._receive_loop, daemon=True)
        self._receive_thread.start()
    
    def _receive_loop(self):
        """接收循环"""
        while not self._stop_event.is_set():
            try:
                # 检查串口是否存在且打开
                if not self.serial_port or not self.serial_port.is_open:
                    time.sleep(0.1)
                    continue
                
                # 检查是否有数据可读
                if self.serial_port.in_waiting > 0:
                    try:
                        data = self.serial_port.read(self.serial_port.in_waiting)
                        self._log(f"接收数据: {data.hex().upper()}")
                        with self._buffer_lock:
                            self._response_buffer.extend(data)
                            # 检查是否有完整的帧
                            if self._has_complete_frame():
                                self._response_event.set()
                    except PermissionError:
                        # 处理权限错误，通常是因为串口被关闭
                        self._log("接收线程: 串口权限错误，可能已被关闭", "WARNING")
                        # 自动断开连接
                        try:
                            self.disconnect()
                        except:
                            pass
                        time.sleep(0.1)

                time.sleep(0.001)
            except Exception as e:
                # 避免记录重复的权限错误
                if not isinstance(e, PermissionError):
                    self._log(f"接收线程异常: {str(e)}", "ERROR")
                # 自动断开连接
                try:
                    self.disconnect()
                except:
                    pass
                time.sleep(0.1)
    
    def _has_complete_frame(self):
        """检查缓冲区是否有完整的帧"""
        if len(self._response_buffer) < 8:
            return False
        tail_pos = self._response_buffer.rfind(FRAME_TAIL)
        if tail_pos != -1 and tail_pos >= 7:
            header_pos = self._response_buffer.rfind(FRAME_HEADER, 0, tail_pos)
            return header_pos != -1
        return False
    
    def _extract_frame(self):
        """从缓冲区提取完整的帧"""
        with self._buffer_lock:
            if len(self._response_buffer) < 8:
                return None
            tail_pos = self._response_buffer.rfind(FRAME_TAIL)
            if tail_pos != -1 and tail_pos >= 7:
                header_pos = self._response_buffer.rfind(FRAME_HEADER, 0, tail_pos)
                if header_pos != -1:
                    frame = bytes(self._response_buffer[header_pos:tail_pos + len(FRAME_TAIL)])
                    # 移除已处理的部分
                    del self._response_buffer[:tail_pos + len(FRAME_TAIL)]
                    return frame
            return None
    
    def disconnect(self):
        """断开串口"""
        if self.serial_port and self.serial_port.is_open:
            # 停止接收线程
            if hasattr(self, '_stop_event'):
                self._stop_event.set()
                if hasattr(self, '_receive_thread'):
                    self._receive_thread.join(timeout=1.0)
            self.serial_port.close()
            return True, "断开成功"
        return False, "串口未打开"
    
    def is_connected(self):
        """检查串口是否连接"""
        return self.serial_port and self.serial_port.is_open
    
    def clear_buffer(self):
        """清空响应缓冲区"""
        with self._buffer_lock:
            self._response_buffer.clear()
            self._response_event.clear()
    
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
    
    def send_command(self, command, message_type=None, max_retries=3):
        """发送命令"""
        if not self.is_connected():
            return False, "串口未连接"
        
        retries = 0
        while retries < max_retries:
            try:
                # 检查是否已经是完整的帧（以FE FE开头，以FA结尾）
                if isinstance(command, bytes) and len(command) >= 9 and command[:2] == FRAME_HEADER and command[-1:] == FRAME_TAIL:
                    # 已经是完整的帧，直接发送
                    frame = command
                    
                    # 解析帧信息
                    message_type = frame[2]
                    sequence = frame[3]
                    payload_length = frame[4]
                    payload = frame[5:5+payload_length]
                    
                    # 清空响应事件、数据和缓冲区
                    self._response_event.clear()
                    self._response_data = None
                    with self._buffer_lock:
                        self._response_buffer.clear()
                    
                    # 发送数据
                    hex_str = ' '.join(f'{b:02X}' for b in frame)
                    self._log(f"发送数据: {hex_str}")
                    self.serial_port.write(frame)
                    
                    # 短暂延迟，确保接收线程有足够的时间将数据添加到缓冲区
                    import time
                    time.sleep(0.2)
                    
                    # 不需要清空缓冲区，接收线程会自动添加数据
                    
                    # 等待接收线程将数据添加到缓冲区
                    import time
                    response = b''
                    start_time = time.time()
                    # 等待响应数据，最多等待3秒
                    while time.time() - start_time < 3:
                        # 检查缓冲区中是否已有数据
                        with self._buffer_lock:
                            if self._response_buffer:
                                # 复制缓冲区数据，避免在处理过程中被接收线程修改
                                buffer_data = bytes(self._response_buffer)
                                # 清空缓冲区，准备接收新的数据
                                self._response_buffer.clear()
                                # 重置响应事件
                                self._response_event.clear()
                                # 将缓冲区数据添加到响应中
                                response += buffer_data
                                # 记录从缓冲区读取到的数据
                                self._log(f"从缓冲区读取到响应数据: {buffer_data.hex().upper()}")
                                # 检查是否收到完整的帧（以FA结尾）
                                if b'\xFA' in response:
                                    break
                        # 短暂延迟，避免CPU占用过高
                        time.sleep(0.01)
                    
                    # 如果缓冲区中没有数据，直接从串口读取响应数据作为备用
                    if not response:
                        while time.time() - start_time < 3:
                            if self.serial_port.in_waiting > 0:
                                data = self.serial_port.read(self.serial_port.in_waiting)
                                response += data
                                # 检查是否收到完整的帧（以FA结尾）
                                if b'\xFA' in response:
                                    # 等待一小段时间，确保所有数据都已接收
                                    time.sleep(0.1)
                                    # 读取剩余数据
                                    if self.serial_port.in_waiting > 0:
                                        data = self.serial_port.read(self.serial_port.in_waiting)
                                        response += data
                                    break
                            time.sleep(0.01)
                        
                        # 记录接收到的响应数据
                        if response:
                            self._log(f"直接读取到响应数据: {response.hex().upper()}")
                        else:
                            self._log("未接收到响应数据")
                    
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
                    
                    # 构建帧
                    if isinstance(command, str):
                        payload = command.encode('utf-8')
                    else:
                        payload = command
                    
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
                    
                    # 清空响应事件、数据和缓冲区
                    self._response_event.clear()
                    self._response_data = None
                    with self._buffer_lock:
                        self._response_buffer.clear()
                    
                    # 发送数据
                    hex_str = ' '.join(f'{b:02X}' for b in frame)
                    self._log(f"发送数据: {hex_str}")
                    self.serial_port.write(frame)
                    
                    # 短暂延迟，确保接收线程有足够的时间将数据添加到缓冲区
                    import time
                    time.sleep(0.2)
                    
                    # 不需要清空缓冲区，接收线程会自动添加数据
                    
                    # 等待接收线程将数据添加到缓冲区
                    import time
                    response = b''
                    start_time = time.time()
                    # 等待响应数据，最多等待3秒
                    while time.time() - start_time < 3:
                        # 检查缓冲区中是否已有数据
                        with self._buffer_lock:
                            if self._response_buffer:
                                # 复制缓冲区数据，避免在处理过程中被接收线程修改
                                buffer_data = bytes(self._response_buffer)
                                # 清空缓冲区，准备接收新的数据
                                self._response_buffer.clear()
                                # 重置响应事件
                                self._response_event.clear()
                                # 将缓冲区数据添加到响应中
                                response += buffer_data
                                # 记录从缓冲区读取到的数据
                                self._log(f"从缓冲区读取到响应数据: {buffer_data.hex().upper()}")
                                # 检查是否收到完整的帧（以FA结尾）
                                if b'\xFA' in response:
                                    break
                        # 短暂延迟，避免CPU占用过高
                        time.sleep(0.01)
                    
                    # 如果缓冲区中没有数据，直接从串口读取响应数据作为备用
                    if not response:
                        while time.time() - start_time < 3:
                            if self.serial_port.in_waiting > 0:
                                data = self.serial_port.read(self.serial_port.in_waiting)
                                response += data
                                # 检查是否收到完整的帧（以FA结尾）
                                if b'\xFA' in response:
                                    # 等待一小段时间，确保所有数据都已接收
                                    time.sleep(0.1)
                                    # 读取剩余数据
                                    if self.serial_port.in_waiting > 0:
                                        data = self.serial_port.read(self.serial_port.in_waiting)
                                        response += data
                                    break
                            time.sleep(0.01)
                        
                        # 记录接收到的响应数据
                        if response:
                            self._log(f"直接读取到响应数据: {response.hex().upper()}")
                        else:
                            self._log("未接收到响应数据")
                    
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
                time.sleep(0.1)  # 减少重试延迟
    
    def _receive_response(self):
        """接收响应"""
        try:
            start_time = time.time()
            response_data = bytearray()
            last_receive_time = start_time
            
            # 循环检查缓冲区和串口，直到超时
            while time.time() - start_time < 3:  # 总共等待3秒，增加等待时间
                # 检查缓冲区
                with self._buffer_lock:
                    if self._response_buffer:
                        response_data.extend(self._response_buffer)
                        self._response_buffer.clear()
                        self._response_event.clear()
                        last_receive_time = time.time()
                
                # 直接检查串口是否有数据可读
                if self.serial_port and self.serial_port.is_open:
                    if self.serial_port.in_waiting > 0:
                        try:
                            data = self.serial_port.read(self.serial_port.in_waiting)
                            if data:
                                self._log(f"直接读取数据: {data.hex().upper()}")
                                response_data.extend(data)
                                last_receive_time = time.time()
                        except Exception as e:
                            self._log(f"直接读取数据失败: {str(e)}", "WARNING")
                
                # 短暂延迟，避免CPU占用过高
                time.sleep(0.01)
            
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
        
        # 解析每个帧
        # 预定义错误消息字典，避免每次解析都创建
        error_messages = {
            0x00: "一切正常",
            0x01: "CRC校验失败",
            0x02: "队列缓冲区满",
            0x03: "消息序号错误",
            0x04: "载荷超出255字节",
            0x05: "帧尾丢失",
            0x06: "载荷长度错误",
            0x07: "消息类型错误"
        }
        
        # 预分配帧信息列表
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
            
            # 解析错误码
            if payload_length > 0:
                error_code = payload[0]
                frame_data["error_code"] = error_code
                frame_data["error_message"] = error_messages.get(error_code, f"未知错误: {error_code}")
            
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
            
            if "error_code" in matched_frame:
                response_info["error_code"] = matched_frame["error_code"]
                response_info["error_message"] = matched_frame.get("error_message", "未知错误")
            else:
                response_info["error_code"] = None
                response_info["error_message"] = "无错误码"
            
            # 添加序列号信息
            response_info["sequence"] = matched_frame.get("sequence", 0)
            response_info["sequence_valid"] = matched_frame.get("sequence_valid", False)
        else:
            response_info["error_code"] = None
            response_info["error_message"] = "无响应帧"
            response_info["sequence"] = 0
            response_info["sequence_valid"] = False
        
        return response_info
    
    def reset_sequences(self):
        """重置消息序号（急停后调用）"""
        self.queue_sequence = 0
        self.realtime_sequence = 0
        return True, "序号已重置"
    
    def get_available_ports(self):
        """获取可用串口列表"""
        import serial.tools.list_ports
        ports = serial.tools.list_ports.comports()
        return [port.device for port in ports]
    
    def clear_buffer(self):
        """清空响应缓冲区"""
        with self._buffer_lock:
            self._response_buffer.clear()
        return True, "缓冲区已清空"
