import serial
import time
from config.config import (
    SERIAL_TIMEOUT, FRAME_HEADER, FRAME_TAIL, 
    MESSAGE_TYPE_QUEUE, MESSAGE_TYPE_REALTIME,
    CRC_POLY, CRC_INIT
)
from utils.crc_utils import calculate_crc

class SerialCommunication:
    def __init__(self):
        self.serial_port = None
        self.queue_sequence = 0
        self.realtime_sequence = 0
    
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
            return True, "连接成功"
        except Exception as e:
            return False, f"连接失败: {str(e)}"
    
    def disconnect(self):
        """断开串口"""
        if self.serial_port and self.serial_port.is_open:
            self.serial_port.close()
            return True, "断开成功"
        return False, "串口未打开"
    
    def is_connected(self):
        """检查串口是否连接"""
        return self.serial_port and self.serial_port.is_open
    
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
        
        # 自动确定消息类型
        if message_type is None:
            message_type = self.determine_message_type(command)
        
        retries = 0
        while retries < max_retries:
            try:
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
                
                # 构建帧
                frame = FRAME_HEADER
                frame += message_type.to_bytes(1, byteorder='big')
                frame += sequence.to_bytes(1, byteorder='big')
                frame += payload_length.to_bytes(1, byteorder='big')  # 1字节载荷长度
                frame += payload
                
                # 计算CRC（从帧头开始到载荷数据结束）
                # 注意：根据文档，CRC计算范围是从帧头开始到载荷数据结束
                crc = calculate_crc(frame)  # 从帧头开始计算
                print(f"发送命令: {command}")
                print(f"载荷: {payload}")
                print(f"载荷长度: {payload_length}")
                print(f"帧数据: {frame.hex().upper()}")
                print(f"计算CRC: {crc:04X}")
                
                # CRC使用大端序
                crc_bytes = crc.to_bytes(2, byteorder='big')
                print(f"CRC字节 (大端): {crc_bytes.hex().upper()}")
                
                frame += crc_bytes
                frame += FRAME_TAIL
                print(f"完整帧: {frame.hex().upper()}")
                
                # 发送数据
                self.serial_port.write(frame)
                
                # 等待响应
                response = self._receive_response()
                
                # 解析响应
                response_info = self._parse_response(response, message_type, sequence)
                
                # 添加帧信息到响应
                frame_info = {
                    'frame': frame,
                    'frame_header': FRAME_HEADER,
                    'message_type': message_type,
                    'sequence': sequence,
                    'payload_length': payload_length,
                    'payload': payload,
                    'crc': crc,
                    'crc_bytes': crc_bytes,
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
                time.sleep(0.5)
    
    def _receive_response(self):
        """接收响应"""
        try:
            response = b''
            start_time = time.time()
            
            while time.time() - start_time < SERIAL_TIMEOUT:
                if self.serial_port.in_waiting > 0:
                    data = self.serial_port.read(self.serial_port.in_waiting)
                    response += data
                    
                    # 检查是否完整的帧
                    if FRAME_TAIL in response:
                        break
                time.sleep(0.01)
            
            return response
        except Exception as e:
            return f"接收失败: {str(e)}"
    
    def _parse_response(self, response, expected_message_type, expected_sequence):
        """解析响应"""
        if isinstance(response, str):
            return {"error": response}
        
        response_info = {"raw": response}
        
        # 尝试分割多个帧
        frames = []
        i = 0
        while i < len(response):
            # 查找帧头
            if i + 1 < len(response) and response[i] == 0xfe and response[i+1] == 0xfe:
                # 帧头找到，开始查找帧尾
                j = i + 2
                while j < len(response):
                    if response[j] == 0xfa:
                        # 找到帧尾
                        frames.append(response[i:j+1])
                        i = j + 1
                        break
                    j += 1
                else:
                    # 没有找到帧尾
                    break
            else:
                i += 1
        
        # 解析每个帧
        frame_info = []
        for frame in frames:
            if len(frame) < 9:  # 至少需要帧头(2) + 消息ID(1) + 消息索引(1) + 载荷长度(1) + 载荷(至少1) + CRC(2) + 帧尾(1)
                continue
            
            message_id = frame[2]
            sequence = frame[3]
            payload_length = frame[4]
            payload = frame[5:-3]  # 去掉CRC和帧尾
            
            # 验证CRC
            crc_calculated = calculate_crc(frame[:-3])  # 从帧头开始到载荷数据结束
            crc_received = int.from_bytes(frame[-3:-1], byteorder='big')
            crc_valid = (crc_calculated == crc_received)
            
            frame_data = {
                "message_id": message_id,
                "sequence": sequence,
                "payload_length": payload_length,
                "payload": payload,
                "crc_valid": crc_valid,
                "hex_representation": ' '.join(f'{b:02X}' for b in frame)
            }
            
            # 解析错误码
            if len(payload) > 0:
                error_code = payload[0]
                frame_data["error_code"] = error_code
                
                # 错误码描述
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
            if sequence == expected_sequence:
                frame_data["sequence_valid"] = True
            else:
                frame_data["sequence_valid"] = False
            
            frame_info.append(frame_data)
        
        response_info["frames"] = frame_info
        
        # 提取第一个有效响应的错误码
        if frame_info:
            first_frame = frame_info[0]
            if "error_code" in first_frame:
                response_info["error_code"] = first_frame["error_code"]
                response_info["error_message"] = first_frame.get("error_message", "未知错误")
            else:
                response_info["error_code"] = None
                response_info["error_message"] = "无错误码"
        else:
            response_info["error_code"] = None
            response_info["error_message"] = "无响应帧"
        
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
