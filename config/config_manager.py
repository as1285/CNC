import json
import os
from .config import (
    DEFAULT_BAUDRATE, DEFAULT_DATA_BITS, DEFAULT_STOP_BITS, DEFAULT_PARITY,
    DEFAULT_WIFI_SCREEN_PORT, DEFAULT_CONNECTION_MODE,
    FRAME_HEADER, FRAME_TAIL, MESSAGE_TYPE_QUEUE, MESSAGE_TYPE_REALTIME,
    ERROR_CODE_SUCCESS, ERROR_CODE_QUEUE_FULL, ERROR_CODE_SEQUENCE_ERROR,
    CRC_POLY, CRC_INIT, SERIAL_TIMEOUT, LOG_LEVEL, LOG_FORMAT, LOG_DATEFMT,
    SEQUENCE_MIN, SEQUENCE_MAX, COMMON_COMMANDS
)

class ConfigManager:
    def __init__(self, config_file="config.json"):
        """初始化配置管理器并加载当前配置。"""
        self.config_file = config_file
        self.config = self.load_config()
        self._modified = False
    
    def load_config(self):
        """加载配置文件"""
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                print(f"加载配置文件失败: {str(e)}")
                return self.get_default_config()
        else:
            return self.get_default_config()
    
    def get_default_config(self):
        """获取默认配置"""
        return {
            "serial": {
                "baudrate": DEFAULT_BAUDRATE,
                "data_bits": DEFAULT_DATA_BITS,
                "stop_bits": DEFAULT_STOP_BITS,
                "parity": DEFAULT_PARITY,
                "timeout": SERIAL_TIMEOUT
            },
            "connection": {
                "mode": DEFAULT_CONNECTION_MODE,
                "wifi_ip": "",
                "wifi_password": "",
                "wifi_port": DEFAULT_WIFI_SCREEN_PORT,
            },
            "protocol": {
                "frame_header": list(FRAME_HEADER),
                "frame_tail": list(FRAME_TAIL),
                "message_type_queue": MESSAGE_TYPE_QUEUE,
                "message_type_realtime": MESSAGE_TYPE_REALTIME,
                "crc_poly": CRC_POLY,
                "crc_init": CRC_INIT,
                "sequence_min": SEQUENCE_MIN,
                "sequence_max": SEQUENCE_MAX
            },
            "error_codes": {
                "success": ERROR_CODE_SUCCESS,
                "queue_full": ERROR_CODE_QUEUE_FULL,
                "sequence_error": ERROR_CODE_SEQUENCE_ERROR
            },
            "log": {
                "level": LOG_LEVEL,
                "format": LOG_FORMAT,
                "datefmt": LOG_DATEFMT
            },
            "common_commands": COMMON_COMMANDS,
            "ui": {
                "window_title": "串口工具",
                "window_geometry": "1200x800",
                "log_height": 20,
                "theme": "light"
            },
            "themes": {
                "light": {
                    "bg": "#f0f0f0",
                    "fg": "#000000",
                    "button_bg": "#e0e0e0",
                    "button_fg": "#000000",
                    "frame_bg": "#ffffff",
                    "frame_fg": "#000000",
                    "text_bg": "#ffffff",
                    "text_fg": "#000000",
                    "accent": "#0066cc"
                },
                "dark": {
                    "bg": "#2d2d2d",
                    "fg": "#e0e0e0",
                    "button_bg": "#404040",
                    "button_fg": "#e0e0e0",
                    "frame_bg": "#3a3a3a",
                    "frame_fg": "#e0e0e0",
                    "text_bg": "#2d2d2d",
                    "text_fg": "#e0e0e0",
                    "accent": "#4da6ff"
                }
            },
            "test": {
                "high_freq_count": 100,
                "high_freq_interval": 100,
                "realtime_duration": 10,
                "mixed_count": 10,
                "send_count": 1000,
                "interval": 10,
                "run_hours": 72,
                "device_count": 3,
                "tool_change_count": 100
            }
        }
    
    def save_config(self):
        """保存配置文件"""
        try:
            with open(self.config_file, "w", encoding="utf-8") as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            print(f"保存配置文件失败: {str(e)}")
            return False
    
    def get(self, key, default=None):
        """获取配置项"""
        keys = key.split(".")
        value = self.config
        for k in keys:
            if isinstance(value, dict) and k in value:
                value = value[k]
            else:
                return default
        return value
    
    def set(self, key, value):
        """设置配置项"""
        keys = key.split(".")
        config = self.config
        for k in keys[:-1]:
            if k not in config:
                config[k] = {}
            config = config[k]
        # 检查值是否有变化
        if config.get(keys[-1]) != value:
            config[keys[-1]] = value
            self._modified = True
        return True
    
    def get_serial_config(self):
        """获取串口配置"""
        return self.config.get("serial", {})
    
    def get_protocol_config(self):
        """获取协议配置"""
        return self.config.get("protocol", {})
    
    def get_error_codes(self):
        """获取错误码配置"""
        return self.config.get("error_codes", {})
    
    def get_log_config(self):
        """获取日志配置"""
        return self.config.get("log", {})
    
    def get_common_commands(self):
        """获取常用指令"""
        return self.config.get("common_commands", {})
    
    def get_ui_config(self):
        """获取UI配置"""
        return self.config.get("ui", {})
    
    def get_test_config(self):
        """获取测试配置"""
        return self.config.get("test", {})
    
    def get_theme_config(self, theme=None):
        """获取主题配置"""
        if theme is None:
            theme = self.config.get("ui", {}).get("theme", "light")
        return self.config.get("themes", {}).get(theme, self.config.get("themes", {}).get("light", {}))
    
    def set_theme(self, theme):
        """设置主题"""
        return self.set("ui.theme", theme)
    
    def save_if_modified(self):
        """当配置被修改时保存"""
        if self._modified:
            result = self.save_config()
            if result:
                self._modified = False
            return result
        return True
