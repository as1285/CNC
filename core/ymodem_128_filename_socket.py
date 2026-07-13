"""
Ymodem 发送修正：第三方 ``ymodem`` 库对「文件名块」与「数据块」共用 ``_packet_size``，
默认 1024 时首块也发 STX+1024（约 1029 字节整帧）。常见设备/协议要求首块为 SOH+128 字节数据区，
后续块为 STX+1024。

本模块子类仅在 ``_packet_size == 1024`` 时把首块与批结束空包的数据区改为 128 字节；其余逻辑与库一致。

依据：与 ``site-packages/ymodem/Socket.py`` 的 ``ModemSocket.send`` 同步维护（升级 ymodem 时请对照合并）。
"""

from __future__ import annotations

import os
from typing import Callable, List, Optional

import ymodem.Socket as _ys
from ymodem.Platform import Platform
from ymodem.Protocol import (
    ProtocolSubType,
    ProtocolType,
    XMODEM,
    YMODEM,
)

from ymodem.Socket import ModemSocket

ACK = _ys.ACK
CAN = _ys.CAN
CRC = _ys.CRC
EOT = _ys.EOT
G = _ys.G
NAK = _ys.NAK
SOH = _ys.SOH
STX = _ys.STX

_TransmissionTask = _ys._TransmissionTask


class ModemSocket128FilenameHeader(ModemSocket):
    """
    YMODEM：首块（序号 0）SOH + 128 字节数据区；数据块 STX + ``_packet_size``（默认 1024）。
    批结束空包：SOH + 128 字节全 0（当 ``_packet_size`` 为 1024 时）。
    """

    def send(
        self,
        paths: List[str],
        callback: Optional[Callable[[int, str, int, int], None]] = None,
    ) -> bool:
        """??? 128 ?????????? YMODEM ???"""
        if (
            self.protocol_type == ProtocolType.XMODEM
            or self.protocol_type == ProtocolType.YMODEM
        ):
            tasks: List[_TransmissionTask] = []
            stream = None

            if self.protocol_type == ProtocolType.XMODEM:
                if len(paths) > 0:
                    paths = paths[:1]

            for path in paths:
                if os.path.isfile(path):
                    tasks.append(_TransmissionTask(path))

            if len(tasks) == 0:
                self.logger.warning(
                    "[Sender]: No valid files found in paths. Cancelling transfer."
                )
                return False

            for task_index, task in enumerate(tasks):
                try:
                    stream = open(task.path, "rb")
                except OSError:
                    self.logger.error(
                        f"[Sender]: Cannot open the file: {task.path}, skip."
                    )
                    continue

                if self.protocol_type == ProtocolType.YMODEM:
                    c = self._read_and_wait([NAK, CRC, G, CAN], 60)

                    if c:
                        if c == CAN:
                            self.logger.debug("[Sender]: <- CAN")
                            self.logger.warning(
                                "[Sender]: Received a request from the Receiver to cancel the transmission, exit."
                            )
                            if stream:
                                stream.close()
                            return True
                    else:
                        self.logger.error(
                            "[Sender]: Waiting for command from Receiver has timed out, abort and exit!"
                        )
                        self._abort()
                        self.logger.debug("[Sender]: CAN ->")
                        if stream:
                            stream.close()
                        return False

                    if c == NAK:
                        self.logger.debug("[Sender]: <- NAK")
                        crc = 0
                    else:
                        self.logger.debug("[Sender]: <- CRC / G")
                        crc = 1

                    # 首块：1K 模式时用 SOH+128；与库「全用 _packet_size」区分
                    fname_block = (
                        128 if self._packet_size == 1024 else self._packet_size
                    )
                    header = self._make_send_header(fname_block, 0)
                    self.logger.debug(
                        f"[Sender]: {'SOH' if fname_block == 128 else 'STX'} -> (filename block, {fname_block}B data)"
                    )

                    data = task.name.encode("utf-8")

                    if self._protocol_features & YMODEM.USE_LENGTH_FIELD:
                        data += bytes(1)
                        data += str(task.total).encode("utf-8")

                    if self._protocol_features & YMODEM.USE_DATE_FIELD:
                        mtime = oct(int(task.mtime))
                        if mtime.startswith("0o"):
                            data += (" " + mtime[2:]).encode("utf-8")
                        else:
                            data += (" " + mtime[1:]).encode("utf-8")

                    if self._protocol_features & YMODEM.USE_MODE_FIELD:
                        if Platform.is_Linux():
                            data += (" " + oct(0x8000)).encode("utf-8")
                        else:
                            data += (" 0").encode("utf-8")

                    if self._protocol_features & YMODEM.USE_SN_FIELD:
                        data += (" 0").encode("utf-8")

                    if len(data) > fname_block:
                        self.logger.warning(
                            "[Sender]: Filename metadata length %s > %s, truncating",
                            len(data),
                            fname_block,
                        )
                        data = data[:fname_block]
                    else:
                        data = data.ljust(fname_block, b"\x00")
                    checksum = self._make_send_checksum(crc, data)

                    retries = 0
                    while True:
                        if (
                            self.protocol_subtype
                            == ProtocolSubType.YMODEM_BATCH_FILE_TRANSMISSION
                        ):
                            if retries < 10:
                                self.write(header + data + checksum)
                                self.logger.debug("[Sender]: Filename packet ->")

                                c = self._read_and_wait([ACK])
                                if c:
                                    self.logger.debug("[Sender]: <- ACK")
                                    break
                                else:
                                    self.logger.warning(
                                        "[Sender]: No ACK from Receiver, preparing to retransmit."
                                    )
                                    retries += 1
                            else:
                                self.logger.error(
                                    "[Sender]: The number of retransmissions has reached the maximum limit, abort and exit!"
                                )
                                self._abort()
                                self.logger.debug("[Sender]: CAN ->")
                                if stream:
                                    stream.close()
                                return False
                        else:
                            self.write(header + data + checksum)
                            self.logger.debug("[Sender]: Filename packet ->")
                            break

                c = self._read_and_wait([NAK, CRC, G, CAN], 60)

                if c:
                    if c == CAN:
                        self.logger.debug("[Sender]: <- CAN")
                        self.logger.warning(
                            "[Sender]: Received a request from the Receiver to cancel the transmission, exit."
                        )
                        if stream:
                            stream.close()
                        return True
                else:
                    self.logger.error(
                        "[Sender]: Waiting for command from Receiver has timed out, abort and exit!"
                    )
                    self._abort()
                    self.logger.debug("[Sender]: CAN ->")
                    if stream:
                        stream.close()
                    return True

                if c == NAK:
                    self.logger.debug("[Sender]: <- NAK")
                    crc = 0
                else:
                    self.logger.debug("[Sender]: <- CRC / G")
                    crc = 1

                sequence = 1
                task.success_packet_count = 0
                while True:
                    try:
                        data = stream.read(self._packet_size)
                    except Exception:
                        self.logger.error(
                            "[Sender]: Failed to read file, abort and exit!"
                        )
                        self._abort()
                        self.logger.debug("[Sender]: CAN ->")
                        if stream:
                            stream.close()
                        return False

                    if not data:
                        self.logger.debug("[Sender]: Reached EOF")
                        if stream:
                            stream.close()
                        break

                    header = self._make_send_header(self._packet_size, sequence)
                    self.logger.debug(
                        f"[Sender]: {'SOH' if self._packet_size == 128 else 'STX'} ->"
                    )
                    data_length = len(data)
                    data = data.ljust(self._packet_size, b"\0")
                    checksum = self._make_send_checksum(crc, data)

                    retries = 0
                    while True:
                        if (
                            self.protocol_type == ProtocolType.XMODEM
                            or self.protocol_subtype
                            == ProtocolSubType.YMODEM_BATCH_FILE_TRANSMISSION
                        ):
                            if retries < 10:
                                self.write(header + data + checksum)
                                self.logger.debug(
                                    f"[Sender]: Data packet {sequence} ->"
                                )

                                c = self._read_and_wait([ACK])
                                if c:
                                    self.logger.debug("[Sender]: <- ACK")
                                    task.sent += data_length
                                    task.success_packet_count += 1
                                    if callable(callback):
                                        callback(
                                            task_index, task.name, task.total, task.sent
                                        )

                                    # c = self._read_and_wait([CRC])
                                    # if c:
                                    #     self.logger.debug("[Sender]: <- c")
                                    break
                                else:
                                    self.logger.warning(
                                        "[Sender]: No ACK from Receiver, preparing to retransmit."
                                    )
                                    retries += 1
                            else:
                                self.logger.error(
                                    "[Sender]: The number of retransmissions has reached the maximum limit, abort and exit!"
                                )
                                self._abort()
                                self.logger.debug("[Sender]: CAN ->")
                                if stream:
                                    stream.close()
                                return False
                        else:
                            self.write(header + data + checksum)
                            self.logger.debug(f"[Sender]: Data packet {sequence} ->")
                            task.sent += self._packet_size
                            task.success_packet_count += 1
                            if callable(callback):
                                callback(task_index, task.name, task.total, task.sent)
                            break

                    sequence = (sequence + 1) % 256

                retries = 0
                while True:
                    if retries < 10:
                        c = self._write_and_wait(EOT, [ACK])
                        self.logger.debug("[Sender]: EOT ->")

                        if c:
                            self.logger.debug("[Sender]: <- ACK")
                            break
                        else:
                            self.logger.warning(
                                "[Sender]: No ACK from Receiver, preparing to retransmit."
                            )
                            retries += 1
                    else:
                        self.logger.error(
                            "[Sender]: The number of retransmissions has reached the maximum limit, abort and exit!"
                        )
                        self._abort()
                        return False

            c = self._read_and_wait([CRC])
            if c:
                self.logger.debug("[Sender]: <- c")

            if self.protocol_type == ProtocolType.YMODEM:
                _bytes = []
                _bytes.append(ord(SOH))
                _bytes.extend([0, 0xFF])
                header = bytearray(_bytes)
                end_pad = (
                    128 if self._packet_size == 1024 else self._packet_size
                )
                data = bytearray().ljust(end_pad, b"\x00")
                checksum = self._make_send_checksum(crc, data)
                self.write(header + data + checksum)
                c = self._read_and_wait([ACK])
                if c:
                    self.logger.debug("[Sender]: <- ack")
                self.logger.debug("[Sender]: Batch end packet ->")

            return True

        return False
