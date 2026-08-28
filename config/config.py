# 配置文件

# 串口配置默认值
DEFAULT_BAUDRATE = 115200
DEFAULT_DATA_BITS = 8
DEFAULT_STOP_BITS = 1
DEFAULT_PARITY = 'N'

# 通信协议配置
FRAME_HEADER = b'\xFE\xFE'
FRAME_TAIL = b'\xFA'

# 消息类型
MESSAGE_TYPE_QUEUE = 0x01  # 队列消息
MESSAGE_TYPE_REALTIME = 0x04  # 实时消息

# 错误码
ERROR_CODE_SUCCESS = 0x00
ERROR_CODE_QUEUE_FULL = 0x02
ERROR_CODE_SEQUENCE_ERROR = 0x03

# CRC配置
CRC_POLY = 0x8102
CRC_INIT = 0xFFFF

# 超时设置
SERIAL_TIMEOUT = 3  # 3秒

# 小屏 gRPC 透传（Nest Studio 协议，默认端口 65002）
DEFAULT_WIFI_SCREEN_PORT = 65002
DEFAULT_CONNECTION_MODE = "serial"  # serial | wifi

# 日志配置
LOG_LEVEL = 'INFO'
LOG_FORMAT = '%(asctime)s - %(levelname)s - %(message)s'
LOG_DATEFMT = '%Y-%m-%d %H:%M:%S.%f'

# 消息序号范围
SEQUENCE_MIN = 0
SEQUENCE_MAX = 255

# GitLab Release 自动更新（内网）
GITLAB_BASE_URL = "http://192.168.1.10"
GITLAB_PROJECT_ID = "dong.tang/cnc4_test_tool"
GITLAB_TOKEN = None  # 私有项目可在 config.json → update.gitlab_token 填写
APP_VERSION = "1.1.0"

# 常用指令
COMMON_COMMANDS = {
    '急停': '18',
    '缓停': '19',
    '解锁': 'FE FE 01 00 02 24 58 28 2F FA',
    '回零': 'FE FE 01',
    '获取机器信息': '3F',
    '获取版本号': '24 56',
    '获取刀库信息': '24 54',
    '读取全部刀信息': '24 41',
    '开始手轮': 'B6',
    '关闭手轮': 'B7',
    'gcode开始': '24 42 53',
    'gcode结束': '24 42 45',
}
