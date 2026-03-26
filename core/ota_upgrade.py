import time
import threading
import logging
from ymodem import Socket
from config.config import SERIAL_TIMEOUT

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] [%(levelname)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)

class OTAUpgrade:
    def __init__(self, serial_comm):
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
        """记录日志"""
        if self.log_callback:
            self.log_callback(message, level)
        else:
            logger.info(message)
    
    def set_transfer_callback(self, callback):
        """设置传输进度回调函数"""
        self.transfer_callback = callback
    
    def get_current_mode(self):
        """获取当前模式"""
        return self.current_mode
    
    def set_mode(self, mode):
        """设置当前模式"""
        self.current_mode = mode
    
    def send_app_command(self, command):
        """发送APP模式指令"""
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
            
            # 序列号自增，0-255循环
            self.sequence = (self.sequence + 1) % 256
            
            success, response_info = self.serial_comm.send_command(frame)
            if success:
                response = response_info.get('raw', b'')
                # 解析响应
                response_str = response.decode('utf-8', errors='ignore')
                
                # 检查是否进入Bootloader
                if "[ENTER_OTA_MODE]" in response_str:
                    self.set_mode("Bootloader")
                    self._log("进入Bootloader模式")
                
                return True, response_str
            return False, "发送失败"
        except Exception as e:
            return False, f"发送指令失败: {str(e)}"
    
    def send_bootloader_command(self, command):
        """发送Bootloader模式指令"""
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
            
            # 序列号自增，0-255循环
            self.sequence = (self.sequence + 1) % 256
            
            success, response_info = self.serial_comm.send_command(frame)
            if success:
                response = response_info.get('raw', b'')
                # 解析响应
                response_str = response.decode('utf-8', errors='ignore')
                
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
                
                # 如果收到了Bootloader相关的响应，更新模式
                if any(msg in response_str for msg in ["[BEGIN_UPDATE]", "[UPDATE_SUCCESS]", "[UPDATE_FAIL]", "[UPDATE_TIMEOUT]"]):
                    if self.current_mode not in ["Bootloader", "Ymodem"]:
                        self.set_mode("Bootloader")
                        self._log("自动切换到Bootloader模式")
                
                return True, response_str
            return False, "发送失败"
        except Exception as e:
            return False, f"发送指令失败: {str(e)}"
    
    def ymodem_send_file(self, file_path):
        """使用Ymodem协议发送文件"""
        if self.current_mode not in ["Ymodem"]:
            return False, "当前不在Ymodem模式"
        
        self.transfer_in_progress = True
        self.transfer_progress = 0
        
        try:
            # 打开文件
            with open(file_path, 'rb') as f:
                # 初始化ModemSocket
                def getc(size, timeout=10):
                    return self.serial_comm.serial_port.read(size) if self.serial_comm.serial_port else b''
                
                def putc(data, timeout=10):
                    return self.serial_comm.serial_port.write(data) if self.serial_comm.serial_port else 0
                
                # 等待设备发送C
                self._log("等待设备发送C...")
                start_time = time.time()
                while time.time() - start_time < 10:  # 10秒超时
                    data = getc(1, 1)
                    if data == b'C':
                        self._log("收到设备的C，开始传输文件")
                        break
                    time.sleep(0.1)
                else:
                    self.transfer_in_progress = False
                    return False, "超时，未收到设备的C"
                
                # 发送文件
                file_size = os.path.getsize(file_path)
                file_name = os.path.basename(file_path)
                
                self._log(f"开始传输文件: {file_name}, 大小: {file_size}字节")
                
                # 模拟Ymodem传输过程
                # 实际项目中需要使用正确的Ymodem库实现
                # 这里我们使用简化的实现
                total_sent = 0
                packet_size = 1024
                packet_num = 1
                
                while total_sent < file_size:
                    # 读取数据包
                    chunk = f.read(packet_size)
                    if not chunk:
                        break
                    
                    # 计算进度
                    total_sent += len(chunk)
                    progress = int((total_sent / file_size) * 100)
                    self.transfer_progress = progress
                    if self.transfer_callback:
                        self.transfer_callback(progress)
                    self._log(f"传输进度: {progress}%")
                    
                    # 模拟发送数据包
                    # 实际项目中需要使用正确的Ymodem协议格式
                    putc(b'SOH' + bytes([packet_num]) + bytes([255 - packet_num]) + chunk.ljust(packet_size, b'\x1a'))
                    # 等待ACK
                    ack = getc(1, 1)
                    if ack != b'\x06':  # ACK
                        self._log("传输失败: 未收到ACK")
                        return False, "传输失败: 未收到ACK"
                    
                    packet_num = (packet_num % 255) + 1
                    time.sleep(0.01)  # 模拟传输延迟
                
                # 发送EOT
                putc(b'\x04')  # EOT
                nak = getc(1, 1)
                if nak != b'\x15':  # NAK
                    self._log("传输失败: 未收到NAK")
                    return False, "传输失败: 未收到NAK"
                
                putc(b'\x04')  # 再次发送EOT
                ack = getc(1, 1)
                if ack != b'\x06':  # ACK
                    self._log("传输失败: 未收到ACK")
                    return False, "传输失败: 未收到ACK"
                
                self._log("文件传输成功")
                
                # 等待升级结果
                start_time = time.time()
                response_str = ""
                while time.time() - start_time < 60:  # 60秒超时
                    data = getc(1024, 1)
                    if data:
                        response_str += data.decode('utf-8', errors='ignore')
                        if "[UPDATE_SUCCESS]" in response_str:
                            self._log("升级成功")
                            self.set_mode("Bootloader")
                            return True, "升级成功"
                        elif "[UPDATE_FAIL]" in response_str:
                            self._log("升级失败")
                            self.set_mode("Bootloader")
                            return False, "升级失败"
                self._log("升级超时")
                return False, "升级超时"
        except Exception as e:
            self._log(f"Ymodem传输失败: {str(e)}")
            return False, f"Ymodem传输失败: {str(e)}"
        finally:
            self.transfer_in_progress = False
    
    def stop_upgrade(self):
        """停止升级"""
        if self.current_mode in ["Bootloader", "Ymodem"]:
            return self.send_bootloader_command(0xFF)
        return False, "当前不在升级模式"
    
    def exit_bootloader(self):
        """退出Bootloader"""
        if self.current_mode in ["Bootloader"]:
            result, response = self.send_bootloader_command(0xEE)
            if result and "[UPDATE_STOP]" in response:
                self.set_mode("APP")
                self._log("退出Bootloader模式")
            return result, response
        return False, "当前不在Bootloader模式"
    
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

import os