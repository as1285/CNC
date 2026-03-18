class StatusParser:
    @staticmethod
    def parse_status(response):
        """解析状态信息"""
        if isinstance(response, bytes):
            try:
                response_str = response.decode('utf-8')
            except:
                # 解析二进制响应
                return StatusParser.parse_binary_response(response)
        else:
            response_str = str(response)
        
        status_info = {"raw": response_str}
        
        # 解析机器状态信息
        if '<' in response_str and '>' in response_str:
            status_data = response_str.split('<')[1].split('>')[0]
            status_parts = status_data.split('|')
            
            for part in status_parts:
                if ':' in part:
                    key, value = part.split(':', 1)
                    key = key.strip()
                    value = value.strip()
                    
                    # 解析特定字段
                    if key == 'MPos':
                        status_info['机械坐标'] = value
                    elif key == 'WPos':
                        status_info['工件坐标'] = value
                    elif key == 'LD':
                        status_info['激光测距'] = value
                    elif key == 'T':
                        status_info['当前刀号'] = value
                    elif key == 'F':
                        status_info['进给速度'] = value
                    elif key == 'ST':
                        status_info['主轴温度'] = value
                    elif key == 'LFT':
                        status_info['左风扇温度'] = value
                    elif key == 'RFT':
                        status_info['右风扇温度'] = value
                    elif key == 'LW':
                        status_info['左水箱'] = value
                    elif key == 'RW':
                        status_info['右水箱'] = value
                    elif key == 'R':
                        status_info['是否执行Gcode'] = value
                    elif key == 'TD':
                        status_info['刀库门状态'] = value
                    elif key == 'D':
                        status_info['防护门状态'] = value
                    elif key == 'DR':
                        status_info['抽屉状态'] = value
                    elif key == 'C':
                        status_info['喷洒状态'] = value
                    elif key == 'L':
                        status_info['照明灯状态'] = value
                    elif key == 'AF':
                        status_info['空气过滤状态'] = value
                    elif key == 'H':
                        status_info['是否回零'] = value
                    elif key == 'SF':
                        status_info['主轴风扇状态'] = value
                    elif key == 'FB':
                        status_info['吹渣风扇状态'] = value
                    elif key == 'S':
                        status_info['主轴转速'] = value
                    elif key == 'M':
                        status_info['主轴状态'] = value
                    elif key == 'G':
                        status_info['当前坐标系'] = value
                    elif key == 'Bf':
                        status_info['缓冲区剩余'] = value
                    elif key == 'FS':
                        status_info['实际速度'] = value
                    elif key == 'Ln':
                        status_info['当前执行行数'] = value
                else:
                    # 机器状态
                    status_info['机器状态'] = part.strip()
        
        # 解析错误信息
        elif 'error:' in response_str:
            error_code = response_str.split('error:')[1].strip()
            status_info['错误码'] = error_code
            status_info['机器状态'] = 'Error'
        
        # 解析报警信息
        elif 'Alarm:' in response_str:
            alarm_code = response_str.split('Alarm:')[1].strip()
            status_info['报警码'] = alarm_code
            status_info['机器状态'] = 'Alarm'
        
        return status_info
    
    @staticmethod
    def parse_binary_response(data):
        """解析二进制响应"""
        status_info = {"raw": data}
        
        # 尝试分割多个帧
        frames = []
        i = 0
        while i < len(data):
            # 查找帧头
            if i + 1 < len(data) and data[i] == 0xfe and data[i+1] == 0xfe:
                # 帧头找到，开始查找帧尾
                j = i + 2
                while j < len(data):
                    if data[j] == 0xfa:
                        # 找到帧尾
                        frames.append(data[i:j+1])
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
        for i, frame in enumerate(frames):
            if len(frame) < 4:  # 至少需要帧头(2) + 消息类型(1) + 帧尾(1)
                continue
            
            frame_data = {
                "frame_index": i,
                "frame_length": len(frame),
                "message_type": frame[2],
                "hex_representation": ' '.join(f'{b:02X}' for b in frame)
            }
            
            # 根据消息类型解析
            if frame[2] == 0x03:  # 状态消息
                frame_data["message_type_desc"] = "状态消息"
                if len(frame) >= 6:
                    frame_data["status_code"] = frame[3]
                    frame_data["data_length"] = frame[4]
            elif frame[2] == 0x05:  # 事件消息
                frame_data["message_type_desc"] = "事件消息"
            elif frame[2] == 0x06:  # 响应消息
                frame_data["message_type_desc"] = "响应消息"
                # 尝试解析响应内容
                try:
                    content = frame[3:-3]  # 去掉消息类型、CRC和帧尾
                    content_str = content.decode('utf-8', errors='ignore')
                    frame_data["content"] = content_str
                except:
                    pass
            
            frame_info.append(frame_data)
        
        status_info["frames"] = frame_info
        return status_info
