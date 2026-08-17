from PySide6.QtCore import QObject, Signal

class SignalBridge(QObject):
    """跨线程安全信号：gRPC/串口线程 emit，主线程 Qt 槽接收。"""
    #消息接收（text, client 层接收时刻 Unix 秒）
    message_received = Signal(str, float)
    # 所有发往设备的文本指令（text, client 层发送时刻 Unix 秒）
    command_sent = Signal(str, float)
    # 连接状态/错误提示
    status = Signal(str)
    # 监控相机 JPEG/原始字节
    monitor_image_received = Signal(bytes)
    # 对刀/分划相机图像
    divide_image_received = Signal(bytes)

