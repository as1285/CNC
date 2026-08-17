import base64
import json
import os
import queue
import threading
import time
import traceback

import grpc
import grpcdata_pb2
import grpcdata_pb2_grpc
from PySide6.QtCore import QIODeviceBase,Signal
from PySide6.QtSerialPort import QSerialPort



from .protocol import generate_command, get_timestamp, parse_received_frame, resync_on_nack_index, send_file_commands
from .signals import SignalBridge


def _client_now() -> float:
    """Client 层打时间戳：send/receive 在通信线程中的 PC 时刻（Unix 秒）。"""
    return time.time()


class GrpcClient:
    """
    与 CNC 侧 gRPC 服务通信：双工 sendMessage 流发文本/G 代码分片，
    另可拉取监控/对刀相机图片流；通过 SignalBridge 把状态与文本推到 UI。
    """

    CHUNK_SIZE = 256 * 1024  # 与前端保持一致：256KB

    def __init__(self, ip, password, signal_bridge:SignalBridge):
        # 设备 IP（同时用作 metadata 中的 user-name）
        self.ip = ip
        # 连接密码
        self.password = password
        # 回 UI 的信号桥
        self.signal = signal_bridge

        self.channel = None
        self.stub = None

        # 主循环与流是否活跃
        self.running = False

        # ===== 主消息流 =====
        self.message_stream = None

        # ===== 图片流 =====
        self.image_stream = None

        # ===== 发送队列 =====
        self.request_queue = queue.Queue()

    def _safe_emit(self, signal:SignalBridge, *args):
        try:
            signal.emit(*args)
            return True
        except RuntimeError as exc:
            if "Signal source has been deleted" in str(exc):
                self.running = False
                return False
            raise


    # =========================================================
    # 生命周期
    # =========================================================
    def start(self):
        """建立 gRPC 通道并启动 sendMessage 后台线程。"""
        if self.running:
            print("GrpcClient 已在运行")
            return

        self.running = True

        threading.Thread(
            target=self._run_message_stream,
            daemon=True
        ).start()

    def stop(self):
        """结束发送、取消流、关闭 channel。"""
        self.running = False
        self.request_queue.put(None)

        try:
            if self.message_stream:
                self.message_stream.cancel()
        except:
            pass

        try:
            if self.image_stream:
                self.image_stream.cancel()
        except:
            pass

        try:
            if self.channel:
                self.channel.close()
        except:
            pass

        print("GrpcClient stopped")

    # =========================================================
    # 对外发送接口
    # =========================================================

    def send_text(self, text):
        """
        自动补 \n
        """
        sent_at = _client_now()
        self._safe_emit(self.signal.command_sent, str(text).strip(), sent_at)
        if not text.endswith("\n"):
            text += "\n"

        self.send_message(
            text,
            grpcdata_pb2.ContentType.Text
        )

    def send_image(self, image_bytes):
        self.send_message(
            image_bytes,
            grpcdata_pb2.ContentType.Image
        )

    def send_gcode_file(self, filepath):
        """
        begin
        chunk x N
        end
        """
        sent_at = _client_now()
        self._safe_emit(self.signal.command_sent, f"发送G-code文件: {filepath}", sent_at)

        filename = os.path.basename(filepath)
        header = f"{filename}\n".encode("utf-8")
        with open(filepath, "rb") as f:
            full_bytes = header + f.read()

        total_bytes = len(full_bytes)
        total_chunks = (
            total_bytes + self.CHUNK_SIZE - 1
        ) // self.CHUNK_SIZE

        # =========================
        # 1. begin
        # =========================

        begin_payload = json.dumps({
            "kind": "begin",
            "totalChunks": total_chunks,
            "totalBytes": total_bytes,
        })

        self.send_message(
            begin_payload,
            grpcdata_pb2.ContentType.Gcode
        )

        print("sendChunkedGcode-begin")

        # =========================
        # 2. chunk
        # =========================

        for i in range(total_chunks):
            start = i * self.CHUNK_SIZE
            end = min(
                start + self.CHUNK_SIZE,
                total_bytes
            )

            chunk = full_bytes[start:end]

            chunk_payload = json.dumps({
                "kind": "chunk",
                "index": i + 1,
                "content": base64.b64encode(chunk).decode("utf-8"),
            })

            self.send_message(
                chunk_payload,
                grpcdata_pb2.ContentType.Gcode
            )

            if (i + 1) % 50 == 0 or (i + 1) == total_chunks:
                print(
                    f"sent chunk {i + 1}/{total_chunks}"
                )

        # =========================
        # 3. end
        # =========================

        end_payload = json.dumps({
            "kind": "end"
        })

        self.send_message(
            end_payload,
            grpcdata_pb2.ContentType.Gcode
        )

        print("sendChunkedGcode-end")

    def send_message(
        self,
        content,
        content_type=grpcdata_pb2.ContentType.Text
    ):
        """
        放入队列，由 stream generator 顺序发送
        """

        req = grpcdata_pb2.SendMessageRequest()

        req.timestamp = int(time.time() * 1000 )

        req.type = content_type

        setattr(req, "from", f"{self.ip}_PC")
        req.to = f"{self.ip}_CNC"

        # ===================================
        # 按类型编码
        # ===================================

        if content_type in (
            grpcdata_pb2.ContentType.Text,
            grpcdata_pb2.ContentType.Gcode,
        ):
            req.content = content.encode("utf-8")

        elif content_type == grpcdata_pb2.ContentType.Image:
            if isinstance(content, str):
                req.content = content.encode("utf-8")
            elif isinstance(content, (bytes, bytearray)):
                req.content = content
            else:
                raise TypeError(
                    "Image content must be bytes or str"
                )

        else:
            raise ValueError(
                f"Unsupported content type: {content_type}"
            )

        self.request_queue.put(req)

    # =========================================================
    # 主消息流（sendMessage）
    # =========================================================

    def _request_generator(self):
        """
        使用阻塞队列，避免 busy wait
        """
        while self.running:
            try:
                # 阻塞等待消息（最多等1秒，避免 stop 卡死）
                req = self.request_queue.get()
                if req is None:
                    break

                yield req
            except queue.Empty:
                continue

    def _run_message_stream(self):
        """
        主控制流：
            Text / Gcode
        """

        try:
            print(
                f"Connecting to gRPC server: "
                f"{self.ip}:65002"
            )

            self.channel = grpc.insecure_channel(
                f"{self.ip}:65002",
                options=[
                    (
                        'grpc.max_receive_message_length',
                        100 * 1024 * 1024
                    ),
                    (
                        'grpc.max_send_message_length',
                        100 * 1024 * 1024
                    ),
                ]
            )

            self.stub = grpcdata_pb2_grpc.GrpcDataStub(
                self.channel
            )

            metadata = (
                ("user-from", "PC"),
                ("user-name", self.ip),
                ("user-password", self.password),
            )

            print("Opening sendMessage stream...")

            self.message_stream = self.stub.sendMessage(
                self._request_generator(),
                metadata=metadata
            )

            # ===================================
            # 连接成功后：
            # 自动启动图片流（关键）
            # ===================================
            if not self._safe_emit(self.signal.status, "已连接"):
                return

            for resp in self.message_stream:
                if not self.running:
                    break

                self._handle_message_response(resp)

        except grpc.RpcError as e:
            self._safe_emit(self.signal.status, f"连接错误: {e.code()} {e.details()}")

        except Exception as e:
            print("Runtime error:", e)

            self._safe_emit(self.signal.status, f"运行错误: {str(e)}")

        finally:
            self._safe_emit(self.signal.status, "连接关闭")
            self.running = False

    def _handle_message_response(self, resp):
        """
        处理 sendMessage() 返回数据
        """

        if resp.type != grpcdata_pb2.ContentType.Text:
            return

        text = resp.content.decode(
            "utf-8",
            errors="ignore"
        )
        recv_at = _client_now()
        self._safe_emit(self.signal.message_received, text, recv_at)

    # =========================================================
    # 图片流（sendImage）
    # =========================================================

    def _empty_image_generator(self):
        """
        sendImage 是 stream-stream RPC
        客户端无需主动 write
        服务端主动推图
        所以这里只保持连接
        """

        while self.running:
            time.sleep(3600)

            if False:
                yield grpcdata_pb2.SendImageRequest()

    def _run_image_stream(self):
        """
        图片流：
            服务端持续推 JPEG bytes
        """

        try:
            print("Opening sendImage stream...")

            metadata = (
                ("user-from", "PC"),
            )

            self.image_stream = self.stub.sendImage(
                self._empty_image_generator(),
                metadata=metadata
            )

            print(
                "sendImage established, "
                "waiting for images..."
            )
            FPS_LIMIT = 12  # 你可以改成 10~15 比较合理
            interval = 1.0 / FPS_LIMIT
            last_time = 0.0
            for resp in self.image_stream:
                if not self.running:
                    break

                now = time.time()
                # =========================
                # 节流：太快就丢帧
                # =========================
                if now - last_time < interval:
                    continue

                last_time = now
                try:
                    # 服务端返回的是：
                    # cameraType: "[OVERALL]/9j/4AAQ..."
                    image_str:str = resp.cameraType
                    if not image_str:
                        continue


                    # 去掉前缀 [OVERALL]
                    if image_str.startswith("[OVERALL]"):
                        image_str = image_str.replace(f"[OVERALL]", "", 1).strip()
                        if not image_str:
                            continue
                        # base64 解码
                        image_bytes = base64.b64decode(image_str)
                        if not self._safe_emit(self.signal.monitor_image_received, image_bytes):
                            break
                    elif image_str.startswith("[TOPVIEW]"):
                        image_str = image_str.replace(f"[TOPVIEW]", "", 1).strip()
                        if not image_str:
                            continue
                        # base64 解码
                        image_bytes = base64.b64decode(image_str)
                        if not self._safe_emit(self.signal.divide_image_received, image_bytes):
                            break
    

                except Exception as e:
                    print("图片处理失败：", e)
        except Exception as e:
            print(605,e)
    

    def open_camera(self,camare_type:str="OVERALL"):
        """
        打开摄像头（启动图片流）

        实际上：
            就是启动 sendImage()

        """
        if not self.running:
            print("GrpcClient 未启动，无法打开摄像头")
            return
        self.send_image(f"[START_{camare_type}]".encode("utf-8"))

        # 已经打开
        if self.image_stream:
            print("Camera already opened")
            return


        # 给设备一点启动时间（非常重要）
        time.sleep(1)

        threading.Thread(
            target=self._run_image_stream,
            daemon=True
        ).start()


    def close_camera(self,camera_type):
        """
        关闭摄像头（关闭图片流）

        实际上：
            cancel sendImage stream
        """

        print("Closing camera stream...")
        self.send_image(f"[END_{camera_type}]".encode("utf-8"))

        try:
            if self.image_stream:
                self.image_stream.cancel()
        except Exception as e:
            print("cancel image_stream error:", e)

        try:
            if self.image_stream:
                self.image_stream = None
        except Exception as e:
            print("reset image_stream error:", e)

        print("Camera stream closed")

# =======串口通信模块==========
class SerialClient:
    """用 QSerialPort 经串口与设备对话；readyRead 信号里按协议拆帧。"""

    def __init__(self, port, baudrate, signal_bridge:SignalBridge):
        # 串口号，如 COM3
        self.port = port
        self.baudrate = baudrate
        # 与 MainWindow 共用的跨线程信号
        self.signal = signal_bridge

        self.ser = None
        self.rx_buffer = bytearray()
        # 串口是否已打开并成功起接收线程
        self.running = False

    def _safe_emit(self, signal:Signal, *args):
        try:
            signal.emit(*args)
            return True
        except RuntimeError as exc:
            if "Signal source has been deleted" in str(exc):
                self.running = False
                return False
            raise
    
    def start(self):
        """打开 Qt 串口并连接 readyRead 回调。"""
        if self.running:
            return

        self.ser = QSerialPort()
        self.ser.setPortName(self.port)
        self.ser.setBaudRate(int(self.baudrate))
        self.ser.setDataBits(QSerialPort.DataBits.Data8)
        self.ser.setParity(QSerialPort.Parity.NoParity)
        self.ser.setStopBits(QSerialPort.StopBits.OneStop)
        self.ser.setFlowControl(QSerialPort.FlowControl.NoFlowControl)
        self.ser.readyRead.connect(self._on_ready_read)

        if not self.ser.open(QIODeviceBase.OpenModeFlag.ReadWrite):
            error = self.ser.errorString()
            self.ser.deleteLater()
            self.ser = None
            raise RuntimeError(f"打开串口失败：{error}")

        self.running = True
        self._safe_emit(self.signal.status, "已连接")
    
    def stop(self):
        """断开 readyRead 并关闭 Qt 串口。"""
        self.running = False
        self.rx_buffer.clear()
        if self.ser is None:
            return

        try:
            self.ser.readyRead.disconnect(self._on_ready_read)
        except Exception:
            pass

        if self.ser.isOpen():
            self.ser.close()
        self.ser.deleteLater()
        self.ser = None

    def send_text(self, text):
        """组一帧控制/实时指令并写入串口。"""
        if self.ser is None or not self.ser.isOpen():
            return
        sent_at = _client_now()
        self._safe_emit(self.signal.command_sent, str(text).strip(), sent_at)
        frame, msg_id, msg_index, payload = generate_command(text)
        self.ser.write(frame)
        self.ser.flush()
    
    def _on_ready_read(self):
        """Qt 串口收到数据后累积到缓冲区，并按 FE FE ... FA 拆完整帧。"""
        if self.ser is None:
            return

        try:
            data = bytes(self.ser.readAll())
            if not data:
                return
            self.rx_buffer.extend(data)
            self._drain_rx_buffer()
        except Exception as exc:
            if self.running:
                recv_at = _client_now()
                self._safe_emit(
                    self.signal.message_received,
                    f"\n❌ 接收串口数据异常: {exc}",
                    recv_at,
                )

    def _drain_rx_buffer(self):
        while len(self.rx_buffer) >= 8:
            if self.rx_buffer[0] == 0xFE and self.rx_buffer[1] == 0xFE:
                fa_pos = self.rx_buffer.find(0xFA, 2)
                if fa_pos == -1:
                    break

                frame_data = bytes(self.rx_buffer[:fa_pos + 1])
                success, msg_id, payload_text, info = parse_received_frame(frame_data)
                if success and payload_text:
                    recv_at = _client_now()
                    self._safe_emit(self.signal.message_received, payload_text, recv_at)
                elif info:
                    recv_at = _client_now()
                    self._safe_emit(self.signal.message_received, info, recv_at)
                resync_on_nack_index(frame_data, log_fn=self._on_receive_log)
                del self.rx_buffer[:fa_pos + 1]
            else:
                idx = 0
                while idx < len(self.rx_buffer) - 1:
                    if self.rx_buffer[idx] == 0xFE and self.rx_buffer[idx + 1] == 0xFE:
                        del self.rx_buffer[:idx]
                        break
                    idx += 1
                else:
                    self.rx_buffer.clear()

    def _on_receive_log(self, msg):
        recv_at = _client_now()
        self._safe_emit(self.signal.message_received, msg, recv_at)
    
    def send_gcode_file(self, filepath):
        """按固定节拍从文件逐条 generate_command 下发（不走 CommandExecutor 队列）。"""
        if self.ser is None or not self.ser.isOpen():
            return
        sent_at = _client_now()
        self._safe_emit(self.signal.command_sent, f"发送G-code文件: {filepath}", sent_at)
        send_file_commands(self.ser, filepath)
