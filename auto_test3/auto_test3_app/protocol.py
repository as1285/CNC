import os
import re
import time
from datetime import datetime

CRC16_TABLE = [
    0x0000, 0x1021, 0x2042, 0x3063, 0x4084, 0x50A5, 0x60C6, 0x70E7,
    0x8108, 0x9129, 0xA14A, 0xB16B, 0xC18C, 0xD1AD, 0xE1CE, 0xF1EF,
    0x1231, 0x0210, 0x3273, 0x2252, 0x52B5, 0x4294, 0x72F7, 0x62D6,
    0x9339, 0x8318, 0xB37B, 0xA35A, 0xD3BD, 0xC39C, 0xF3FF, 0xE3DE,
    0x2462, 0x3443, 0x0420, 0x1401, 0x64E6, 0x74C7, 0x44A4, 0x5485,
    0xA56A, 0xB54B, 0x8528, 0x9509, 0xE5EE, 0xF5CF, 0xC5AC, 0xD58D,
    0x3653, 0x2672, 0x1611, 0x0630, 0x76D7, 0x66F6, 0x5695, 0x46B4,
    0xB75B, 0xA77A, 0x9719, 0x8738, 0xF7DF, 0xE7FE, 0xD79D, 0xC7BC,
    0x48C4, 0x58E5, 0x6886, 0x78A7, 0x0840, 0x1861, 0x2802, 0x3823,
    0xC9CC, 0xD9ED, 0xE98E, 0xF9AF, 0x8948, 0x9969, 0xA90A, 0xB92B,
    0x5AF5, 0x4AD4, 0x7AB7, 0x6A96, 0x1A71, 0x0A50, 0x3A33, 0x2A12,
    0xDBFD, 0xCBDC, 0xFBBF, 0xEB9E, 0x9B79, 0x8B58, 0xBB3B, 0xAB1A,
    0x6CA6, 0x7C87, 0x4CE4, 0x5CC5, 0x2C22, 0x3C03, 0x0C60, 0x1C41,
    0xEDAE, 0xFD8F, 0xCDEC, 0xDDCD, 0xAD2A, 0xBD0B, 0x8D68, 0x9D49,
    0x7E97, 0x6EB6, 0x5ED5, 0x4EF4, 0x3E13, 0x2E32, 0x1E51, 0x0E70,
    0xFF9F, 0xEFBE, 0xDFDD, 0xCFFC, 0xBF1B, 0xAF3A, 0x9F59, 0x8F78,
    0x9188, 0x81A9, 0xB1CA, 0xA1EB, 0xD10C, 0xC12D, 0xF14E, 0xE16F,
    0x1080, 0x00A1, 0x30C2, 0x20E3, 0x5004, 0x4025, 0x7046, 0x6067,
    0x83B9, 0x9398, 0xA3FB, 0xB3DA, 0xC33D, 0xD31C, 0xE37F, 0xF35E,
    0x02B1, 0x1290, 0x22F3, 0x32D2, 0x4235, 0x5214, 0x6277, 0x7256,
    0xB5EA, 0xA5CB, 0x95A8, 0x8589, 0xF56E, 0xE54F, 0xD52C, 0xC50D,
    0x34E2, 0x24C3, 0x14A0, 0x0481, 0x7466, 0x6447, 0x5424, 0x4405,
    0xA7DB, 0xB7FA, 0x8799, 0x97B8, 0xE75F, 0xF77E, 0xC71D, 0xD73C,
    0x26D3, 0x36F2, 0x0691, 0x16B0, 0x6657, 0x7676, 0x4615, 0x5634,
    0xD94C, 0xC96D, 0xF90E, 0xE92F, 0x99C8, 0x89E9, 0xB98A, 0xA9AB,
    0x5844, 0x4865, 0x7806, 0x6827, 0x18C0, 0x08E1, 0x3882, 0x28A3,
    0xCB7D, 0xDB5C, 0xEB3F, 0xFB1E, 0x8BF9, 0x9BD8, 0xABBB, 0xBB9A,
    0x4A75, 0x5A54, 0x6A37, 0x7A16, 0x0AF1, 0x1AD0, 0x2AB3, 0x3A92,
    0xFD2E, 0xED0F, 0xDD6C, 0xCD4D, 0xBDAA, 0xAD8B, 0x9DE8, 0x8DC9,
    0x7C26, 0x6C07, 0x5C64, 0x4C45, 0x3CA2, 0x2C83, 0x1CE0, 0x0CC1,
    0xEF1F, 0xFF3E, 0xCF5D, 0xDF7C, 0xAF9B, 0xBFBA, 0x8FD9, 0x9FF8,
    0x6E17, 0x7E36, 0x4E55, 0x5E74, 0x2E93, 0x3EB2, 0x0ED1, 0x1EF0
]

# ===== 双序列号管理 =====
_control_index = 0   # 用于消息ID=0x01 (控制指令)
_realtime_index = 0  # 用于消息ID=0x04 (实时指令)


def crc16_calculate(data):
    """计算 CRC-16/CCITT-FALSE 校验值（初始值 0xFFFF）"""
    crc = 0xFFFF
    for byte in data:
        idx = ((crc >> 8) ^ byte) & 0xFF
        crc = ((crc << 8) ^ CRC16_TABLE[idx]) & 0xFFFF
    return crc

def get_timestamp():
    """获取当前时间戳字符串 (HH:MM:SS.sss)"""
    return datetime.now().strftime('%H:%M:%S.%f')[:-3]

def resync_on_nack_index(frame_data, log_fn=print):
    """收到 NACK(0x03) 且错误码为序号错误(0x03) 时，用响应中的索引同步本地序号"""
    global _control_index, _realtime_index
    if len(frame_data) < 7:
        return
    msg_id = frame_data[2]
    if msg_id != 0x03:  # 非 NACK
        return
    payload_len = frame_data[4]
    if payload_len < 1:
        return
    err_code = frame_data[5]
    if err_code != 0x03:  # 非序号错误
        return
    expect_index = frame_data[3]  # 设备期望的序号
    _control_index = expect_index
    log_fn(f"   ⚠️ 序号不同步，已根据设备期望重置控制序号为 0x{expect_index:02X}，请重试")

def is_realtime_command(cmd_str):
    """
    严格判断实时指令（仅限单字节）
    规则:
      1. 以 '$' 开头 → 控制指令（Grbl系统命令，如 $X）
      2. 单个ASCII字符（可打印）→ 实时指令
      3. 十六进制单字节（0x00~0xFF）→ 实时指令
    """
    cmd = cmd_str.strip()
    
    # 规则1: $开头强制为控制指令（避免$X误判）
    if cmd.startswith('$'):
        return False
    
    # 规则2: 严格单字节（可打印ASCII）
    if len(cmd) == 1 and 32 <= ord(cmd) <= 126:
        return True
    
    # 规则3: 十六进制单字节
    hex_pattern = r'^(0x)?[0-9a-fA-F]{1,2}$'
    if re.fullmatch(hex_pattern, cmd):
        try:
            value = int(cmd, 16)
            return 0 <= value <= 255
        except:
            pass
    
    return False

def parse_payload(cmd_str, is_realtime):
    """将输入转换为字节载荷"""
    cmd = cmd_str.strip()
    
    if is_realtime:
        # 处理十六进制
        if cmd.lower().startswith('0x'):
            hex_str = cmd[2:]
        else:
            hex_str = cmd
        
        try:
            value = int(hex_str, 16)
            if 0 <= value <= 255:
                return bytes([value])
            else:
                raise ValueError("超出字节范围(0-255)")
        except:
            # 作为单字符ASCII处理
            if len(cmd) == 1:
                return cmd.encode('ascii')
            else:
                raise ValueError(f"无效实时指令: '{cmd}' (需为单字节)")
    else:
        # 控制指令：标准ASCII字符串
        return cmd.encode('ascii')

def generate_command(gcode_str):
    """
    生成完整协议帧（异常安全：失败时不递增序列号）
    """
    global _control_index, _realtime_index
    
    # 1. 判断指令类型
    is_realtime = is_realtime_command(gcode_str)
    msg_id = 0x04 if is_realtime else 0x01
    
    # 2. 解析载荷（可能失败，放在递增前）
    try:
        payload = parse_payload(gcode_str, is_realtime)
    except Exception as e:
        raise ValueError(f"载荷解析失败: {e}")
    
    payload_len = len(payload)
    
    # 3. 选择当前序列号（注意：此时还未递增）
    if is_realtime:
        msg_index = _realtime_index
    else:
        msg_index = _control_index

    # 4. 构造CRC数据
    if payload == b'\x18' or payload == b'\x85':
        msg_id = 0x08
        msg_index = 0x00
    elif payload == b'\x3f':
        msg_id = 0x07
        msg_index = 0x00
        pass

    crc_data = bytes([0xFE, 0xFE, msg_id, msg_index, payload_len]) + payload
    crc = crc16_calculate(crc_data)
    crc_high = (crc >> 8) & 0xFF
    crc_low = crc & 0xFF
    
    # 5. 组装完整帧
    frame = bytes([
        0xFE, 0xFE,
        msg_id,
        msg_index,
        payload_len
    ]) + payload + bytes([
        crc_high,
        crc_low,
        0xFA
    ])

    # 6. ✅ 仅在所有操作成功后才递增序列号（特殊帧不递增）
    if payload not in (b'\x18', b'\x85', b'\x3f'):
        if is_realtime:
            _realtime_index = (_realtime_index + 1) % 256
        else:
            _control_index = (_control_index + 1) % 256

    return frame, msg_id, msg_index, payload


# ===== 协议解析器：从串口缓冲中拆出一帧 FE FE … FA 并校验 CRC =====
def parse_received_frame(data):
    """解析一帧设备返回数据；成功时返回 (True, msg_id, 载荷展示串, 说明串)。"""
    if len(data) < 8:
        return False, None, None, "帧长度不足"
    
    start = 0
    while start < len(data) - 1:
        if data[start] == 0xFE and data[start + 1] == 0xFE:
            break
        start += 1
    else:
        return False, None, None, "未找到帧头 FE FE"
    
    end = data.find(0xFA, start + 2)
    if end == -1:
        return False, None, None, "未找到帧尾 FA"
    
    frame = data[start:end + 1]
    if len(frame) < 8:
        return False, None, None, f"帧长度异常 ({len(frame)} bytes)"
    
    msg_id = frame[2]
    msg_index = frame[3]
    payload_len = frame[4]
    
    expected_len = 5 + payload_len + 3
    if len(frame) != expected_len:
        return False, None, None, f"长度不匹配: 期望{expected_len}字节, 实际{len(frame)}字节"
    
    payload = frame[5:5 + payload_len]
    crc_received = (frame[5 + payload_len] << 8) | frame[5 + payload_len + 1]
    tail = frame[-1]
    
    if tail != 0xFA:
        return False, None, None, "帧尾校验失败"
    
    crc_data = frame[:5 + payload_len]
    crc_calculated = crc16_calculate(crc_data)
    
    if crc_calculated != crc_received:
        hex_str = ' '.join(f'{b:02X}' for b in frame)
        return False, msg_id, payload, \
               f"CRC校验失败: 0x{crc_calculated:04X} != 0x{crc_received:04X} | 原始数据: {hex_str}"
    
    try:
        payload_str = payload.decode('ascii')
    except UnicodeDecodeError:
        payload_str = ' '.join(f'0x{b:02X}' for b in payload)
    
    cmd_type = "实时指令" if msg_id == 0x04 else "控制指令"
    return True, msg_id, payload_str, f"{cmd_type} | ID=0x{msg_id:02X} | 索引=0x{msg_index:02X} | 内容={payload_str!r}"

# ===== 核心功能：文件指令下发 =====
def send_file_commands(ser, filepath, log_fn=print):
    """
    从文件读取指令并下发（10ms发5条 = 2ms/条）
    支持绝对/相对路径，跳过空行和#注释
    """
    global _control_index, _realtime_index
    
    # 解析路径（支持~和相对路径）
    filepath = os.path.expanduser(filepath)
    if not os.path.isabs(filepath):
        filepath = os.path.join(os.getcwd(), filepath)
    
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            lines = [line.strip() for line in f.readlines()]
        
        # 过滤空行和注释
        commands = [line for line in lines if line and not line.startswith('#')]
        total = len(commands)
        
        if total == 0:
            log_fn(f"⚠️  文件无有效指令: {filepath}")
            return
        
        log_fn(f"\n📁 开始下发文件: {filepath}")
        log_fn(f"   有效指令数: {total} 条 | 速率: 5条/10ms (2ms/条)")
        log_fn("-" * 70)
        
        sent_count = 0
        reset_triggered = False
        
        for i, cmd in enumerate(commands, 1):
            if not cmd:
                continue
            
            try:
                # 生成帧（失败不递增序列号）
                frame, msg_id, msg_index, payload = generate_command(cmd)
                
                # 发送
                ser.write(frame)
                sent_count += 1
                
                # 检查是否为复位指令 (0x18 或 0x85)
                if msg_id == 0x08 and len(payload) == 1 and payload[0] in (0x18, 0x85):
                    _control_index = 0
                    _realtime_index = 0
                    reset_triggered = True
                    reset_info = f" 💡 序列号已重置! (检测到 0x{payload[0]:02X})"
                else:
                    reset_info = ""
                
                # 显示发送信息
                timestamp = get_timestamp()
                cmd_type = "🔴实时" if msg_id == 0x04 else  "🔵控制"
                frame_repr = repr(frame)
                log_fn(f"[{timestamp}] [{i:3d}/{total}] {cmd_type} ID=0x{msg_id:02X} 索引=0x{msg_index:02X} "
                      f"| '{cmd:20s}' | {len(frame):2d}字节{reset_info}")
                log_fn(f"   发送内容: {frame_repr}")


                # 2ms间隔（10ms发5条）
                if i < total:  # 最后一条不sleep
                    time.sleep(0.002)
                    
            except Exception as e:
                log_fn(f"[{i:3d}/{total}] ❌ 失败: '{cmd}' -> {e}")
                continue
        
        log_fn("-" * 70)
        log_fn(f"✅ 文件下发完成: 成功 {sent_count}/{total} 条")
        if reset_triggered:
            log_fn(f"   💡 序列号状态: 控制=0x{_control_index:02X} | 实时=0x{_realtime_index:02X}")
        
    except FileNotFoundError:
        log_fn(f"❌ 文件未找到: {filepath}")
    except PermissionError:
        log_fn(f"❌ 无权限访问文件: {filepath}")
    except Exception as e:
        log_fn(f"❌ 文件处理错误: {e}")
