import time
import threading
import logging
from ymodem import Socket
from config.config import SERIAL_TIMEOUT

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
            
            # 记录发送的序列号
            sent_sequence = self.sequence
            
            # 转换为十六进制字符串，用于日志显示
            frame_hex = ' '.join(f'{b:02X}' for b in frame)
            self._log(f"发送APP指令: {command}")
            self._log(f"发送数据: {frame_hex}")
            
            # 将bytearray转换为bytes类型，确保send_command方法能正确识别完整帧
            success, response_info = self.serial_comm.send_command(bytes(frame))
            if success:
                response = response_info.get('raw', b'')
                # 转换响应为十六进制字符串，用于日志显示
                response_hex = ' '.join(f'{b:02X}' for b in response)
                self._log(f"接收数据: {response_hex}")
                
                # 解析响应
                response_str = ""
                # 只解析载荷数据，支持多个帧
                index = 0
                while index < len(response):
                    # 寻找帧头
                    if index + 1 < len(response) and response[index] == 0xFE and response[index + 1] == 0xFE:
                        # 检查最小帧长度
                        if index + 8 <= len(response):
                            # 提取载荷长度
                            payload_length = response[index + 4]
                            # 检查响应长度是否足够
                            if index + 5 + payload_length + 3 <= len(response):  # 帧头(2) + 消息类型(1) + 序列号(1) + 载荷长度(1) + 载荷(n) + CRC(2) + 帧尾(1)
                                # 提取载荷部分
                                payload = response[index + 5:index + 5 + payload_length]
                                # 解析载荷为字符串
                                try:
                                    payload_str = payload.decode('utf-8', errors='ignore')
                                    # 过滤掉非可打印字符
                                    payload_str = ''.join(c for c in payload_str if 32 <= ord(c) <= 126 or c in '\r\n\t')
                                    if payload_str:
                                        if response_str:
                                            response_str += " | "
                                        response_str += payload_str
                                except:
                                    # 如果解码失败，显示十六进制
                                    hex_str = ' '.join(f'{b:02X}' for b in payload)
                                    if response_str:
                                        response_str += " | "
                                    response_str += hex_str
                                # 移动到下一个帧
                                index += 5 + payload_length + 3
                            else:
                                # 帧长度不足，跳过
                                index += 2
                        else:
                            # 帧长度不足，跳过
                            index += 2
                    else:
                        # 不是帧头，跳过
                        index += 1
                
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
                        return self.send_app_command(command)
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
                    unlock_success, unlock_response = self.send_app_command("$UNLOCK")
                    if unlock_success:
                        self._log("解锁成功，重新发送原指令")
                        # 重新发送原指令
                        return self.send_app_command(command)
                    else:
                        self._log(f"解锁失败: {unlock_response}", "ERROR")
                        return False, f"解锁失败: {unlock_response}"
                
                self._log(f"指令响应: {response_str}")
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
            
            # 记录发送的序列号
            sent_sequence = self.sequence
            
            # 转换为十六进制字符串，用于日志显示
            frame_hex = ' '.join(f'{b:02X}' for b in frame)
            self._log(f"发送Bootloader指令: 0x{command:02X}")
            self._log(f"发送数据: {frame_hex}")
            
            # 将bytearray转换为bytes类型，确保send_command方法能正确识别完整帧
            success, response_info = self.serial_comm.send_command(bytes(frame))
            if success:
                response = response_info.get('raw', b'')
                # 转换响应为十六进制字符串，用于日志显示
                response_hex = ' '.join(f'{b:02X}' for b in response)
                self._log(f"接收数据: {response_hex}")
                
                # 解析响应
                response_str = ""
                # 只解析载荷数据，支持多个帧
                index = 0
                while index < len(response):
                    # 寻找帧头
                    if index + 1 < len(response) and response[index] == 0xFE and response[index + 1] == 0xFE:
                        # 检查最小帧长度
                        if index + 8 <= len(response):
                            # 提取载荷长度
                            payload_length = response[index + 4]
                            # 检查响应长度是否足够
                            if index + 5 + payload_length + 3 <= len(response):  # 帧头(2) + 消息类型(1) + 序列号(1) + 载荷长度(1) + 载荷(n) + CRC(2) + 帧尾(1)
                                # 提取载荷部分
                                payload = response[index + 5:index + 5 + payload_length]
                                # 解析载荷为字符串
                                try:
                                    payload_str = payload.decode('utf-8', errors='ignore')
                                    # 过滤掉非可打印字符
                                    payload_str = ''.join(c for c in payload_str if 32 <= ord(c) <= 126 or c in '\r\n\t')
                                    if payload_str:
                                        if response_str:
                                            response_str += " | "
                                        response_str += payload_str
                                except:
                                    # 如果解码失败，显示十六进制
                                    hex_str = ' '.join(f'{b:02X}' for b in payload)
                                    if response_str:
                                        response_str += " | "
                                    response_str += hex_str
                                # 移动到下一个帧
                                index += 5 + payload_length + 3
                            else:
                                # 帧长度不足，跳过
                                index += 2
                        else:
                            # 帧长度不足，跳过
                            index += 2
                    else:
                        # 不是帧头，跳过
                        index += 1
                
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
                        return self.send_bootloader_command(command)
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
                
                # 检查是否收到Ymodem模式的特征响应（'C'字符，十六进制43）
                if b'C' in response or 0x43 in response:
                    self.set_mode("Ymodem")
                    self._log("收到Ymodem特征响应，进入Ymodem模式")
                
                # 如果收到了Bootloader相关的响应，更新模式
                if any(msg in response_str for msg in ["[BEGIN_UPDATE]", "[UPDATE_SUCCESS]", "[UPDATE_FAIL]", "[UPDATE_TIMEOUT]"]):
                    if self.current_mode not in ["Bootloader", "Ymodem"]:
                        self.set_mode("Bootloader")
                        self._log("自动切换到Bootloader模式")
                
                # 检查是否需要解锁
                if "MSG:Please unlock" in response_str:
                    self._log("设备需要解锁，发送解锁指令")
                    # 发送解锁指令
                    unlock_success, unlock_response = self.send_app_command("$UNLOCK")
                    if unlock_success:
                        self._log("解锁成功，重新发送原指令")
                        # 重新发送原指令
                        return self.send_bootloader_command(command)
                    else:
                        self._log(f"解锁失败: {unlock_response}", "ERROR")
                        return False, f"解锁失败: {unlock_response}"
                
                self._log(f"指令响应: {response_str}")
                return True, response_str
            return False, "发送失败"
        except Exception as e:
            return False, f"发送指令失败: {str(e)}"
    
    def ymodem_send_file(self, file_path):
        """使用Ymodem协议发送文件"""
        # 去除模式校验，直接开始传输
        self.transfer_in_progress = True
        self.transfer_progress = 0
        
        try:
            # 配置ymodem库的日志，重定向到我们的日志系统
            import logging
            class YmodemLogHandler(logging.Handler):
                def emit(self, record):
                    log_message = record.getMessage()
                    if record.levelno >= logging.ERROR:
                        self.ota_instance._log(log_message, "ERROR")
                    elif record.levelno >= logging.WARNING:
                        self.ota_instance._log(log_message, "WARNING")
                    else:
                        self.ota_instance._log(log_message)
                def _log(self, message, level="INFO"):
                    if hasattr(self, 'ota_instance'):
                        self.ota_instance._log(f"[Ymodem] {message}", level)
            
            # 获取ymodem日志器
            ymodem_logger = logging.getLogger('ModemSocket')
            ymodem_logger.setLevel(logging.DEBUG)
            
            # 清空现有的处理器
            for handler in ymodem_logger.handlers:
                ymodem_logger.removeHandler(handler)
            
            # 添加自定义处理器
            handler = YmodemLogHandler()
            handler.ota_instance = self  # 传递当前实例
            ymodem_logger.addHandler(handler)
            
            # 打开文件
            with open(file_path, 'rb') as f:
                # 初始化Ymodem
                def getc(size, timeout=10):
                    return self.serial_comm.serial_port.read(size) if self.serial_comm.serial_port else b''
                
                def putc(data, timeout=10):
                    return self.serial_comm.serial_port.write(data) if self.serial_comm.serial_port else 0
                
                from ymodem.Socket import ModemSocket, ProtocolType
                
                # 初始化ModemSocket
                modem = ModemSocket(getc, putc, protocol_type=ProtocolType.YMODEM)
                
                # 等待设备发送C
                self._log("等待设备发送C...")
                start_time = time.time()
                buffer = b''
                while time.time() - start_time < 10:  # 10秒超时
                    data = getc(1024, 1)  # 读取更多数据
                    if data:
                        buffer += data
                        self._log(f"收到数据: {data.hex()}")
                        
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
                    return False, f"超时，未收到设备的C，收到的内容: {buffer.hex()}"
                
                # 发送文件
                file_size = os.path.getsize(file_path)
                file_name = os.path.basename(file_path)
                
                self._log(f"开始传输文件: {file_name}, 大小: {file_size}字节")
                
                # 用于跟踪是否已经完成传输
                transfer_completed = False
                
                # 使用ymodem库发送文件，添加超时处理
                def progress_callback(progress, filename, bytes_sent, bytes_total):
                    nonlocal transfer_completed
                    
                    # 记录原始参数值，便于调试
                    self._log(f"进度回调参数: progress={progress}, filename={filename}, bytes_sent={bytes_sent}, bytes_total={bytes_total}")
                    
                    # 如果已经完成传输，不再更新进度
                    if transfer_completed:
                        return
                    
                    # 正确计算进度: progress = bytes_sent / bytes_total * 100%
                    if bytes_total > 0:
                        percent = int((bytes_sent / bytes_total) * 100)
                        # 确保百分比在0-100之间
                        percent = min(100, max(0, percent))
                    else:
                        percent = 0
                    
                    # 更新进度
                    self.transfer_progress = percent
                    if self.transfer_callback:
                        self.transfer_callback(percent)
                    self._log(f"传输进度: {percent}%")
                    
                    # 当进度达到100%时，标记传输完成
                    if percent >= 100:
                        transfer_completed = True
                
                # 添加超时处理
                import threading
                transfer_result = [False]
                
                def transfer_thread():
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
                
                # 等待1秒
                self._log("等待1秒，准备退出Bootloader模式")
                time.sleep(1)
                
                # 退出Bootloader模式
                self._log("退出Bootloader模式")
                exit_success, exit_response = self.exit_bootloader()
                if exit_success:
                    self._log("成功退出Bootloader模式")
                else:
                    self._log(f"退出Bootloader模式失败: {exit_response}")
                
                # 等待2秒，确保设备完全退出Bootloader模式
                self._log("等待2秒，确保设备完全退出Bootloader模式")
                time.sleep(2)
                
                # 发送版本号查询指令
                self._log("发送版本号查询指令")
                
                # 构建版本号查询指令
                frame = bytearray()
                frame.extend(b'\xFE\xFE')  # 帧头
                frame.append(0x01)  # 消息类型
                frame.append(self.sequence)  # 序列号
                frame.append(0x02)  # 载荷长度
                frame.extend(b'$V')  # 版本查询指令
                
                # 计算CRC
                from utils.crc_utils import calculate_crc
                crc = calculate_crc(bytes(frame))
                frame.append((crc >> 8) & 0xFF)
                frame.append(crc & 0xFF)
                frame.append(0xFA)  # 帧尾
                
                # 记录发送的序列号
                sent_sequence = self.sequence
                
                # 转换为十六进制字符串，用于日志显示
                frame_hex = ' '.join(f'{b:02X}' for b in frame)
                self._log(f"发送版本号查询指令: {frame_hex}")
                
                # 发送指令
                success, response_info = self.serial_comm.send_command(bytes(frame))
                if success:
                    response = response_info.get('raw', b'')
                    # 转换响应为十六进制字符串，用于日志显示
                    response_hex = ' '.join(f'{b:02X}' for b in response)
                    self._log(f"接收数据: {response_hex}")
                    
                    # 解析响应
                    response_str = response.decode('utf-8', errors='ignore')
                    self._log(f"解析版本号响应: {response_str}")
                    
                    # 检查是否包含版本号信息
                    if "main-version:" in response_str or "magazine_tool-version:" in response_str:
                        self._log("检测到版本号信息，升级成功")
                        self.set_mode("APP")
                        return True, "升级成功"
                    else:
                        self._log("未检测到版本号信息")
                else:
                    self._log("发送版本号查询指令失败")
                
                # 如果发送版本号查询失败，继续等待升级结果
                start_time = time.time()
                response_str = ""
                while time.time() - start_time < 60:  # 60秒超时
                    data = getc(1024, 1)
                    if data:
                        # 转换为十六进制字符串，用于日志显示
                        data_hex = ' '.join(f'{b:02X}' for b in data)
                        self._log(f"接收升级结果数据: {data_hex}")
                        
                        response_str += data.decode('utf-8', errors='ignore')
                        self._log(f"解析升级结果: {response_str}")
                        
                        # 检查是否是升级结果消息
                        if "[UPDATE_SUCCESS]" in response_str:
                            self._log("升级成功")
                            self.set_mode("APP")
                            return True, "升级成功"
                        elif "[UPDATE_FAIL]" in response_str:
                            self._log("升级失败")
                            self.set_mode("APP")
                            return False, "升级失败"
                        # 检查是否包含版本号信息
                        elif "main-version:" in response_str or "magazine_tool-version:" in response_str:
                            self._log("检测到版本号信息，升级成功")
                            self.set_mode("APP")
                            return True, "升级成功"
                        # 忽略序列号校验相关的响应，继续等待升级结果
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
        if self.current_mode in ["Bootloader", "Ymodem"]:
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