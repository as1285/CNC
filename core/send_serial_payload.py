#!/usr/bin/env python3
"""解析 HWTD 文本，按 NestPad 串口协议封装并发送。"""

from __future__ import annotations

import argparse
import binascii
import re
import sys
from typing import Final

try:
  import serial
  from serial.tools import list_ports
except ImportError:  # pragma: no cover - 仅在运行环境缺少依赖时触发
  serial = None
  list_ports = None


HWTD_PREFIX: Final = "HWTD:"
HWTD_EXAMPLE: Final = "HWTD:1|8|1|2|3|0|H01260601A0003A|0|20260709"
DEFAULT_CHANNEL: Final = 0x01
FRAME_HEADER: Final = b"\xfe\xfe"
FRAME_END: Final = 0xFA


def parse_uint8(value: str, field_name: str) -> int:
  """解析 HWTD 中的一个十进制 uint8 字段。"""
  try:
    parsed = int(value, 10)
  except ValueError as exc:
    raise ValueError(f"{field_name} 必须是十进制整数，当前值：{value!r}") from exc
  if not 0 <= parsed <= 0xFF:
    raise ValueError(f"{field_name} 必须在 0~255 之间，当前值：{parsed}")
  return parsed


def encode_fixed_string(value: str, size: int) -> bytes:
  """仿照 QByteArray::left/resize，把 UTF-8 文本截断或补零到固定长度。"""
  return value.encode("utf-8")[:size].ljust(size, b"\x00")


def parse_hwtd(command: str) -> bytes:
  """解析 HWTD 文本，生成包含内部 CRC16 的二进制 payload。"""
  command = command.strip()
  if not command.startswith(HWTD_PREFIX):
    raise ValueError(f"输入必须以 {HWTD_PREFIX} 开头")

  fields = [field.strip() for field in command[len(HWTD_PREFIX):].split("|")]
  if len(fields) != 9:
    raise ValueError(f"HWTD 必须包含 9 个字段，当前为 {len(fields)} 个")

  names = ("version", "module_type", "hw_version_major", "hw_version_minor", "hw_version_patch")
  numeric_values = [parse_uint8(fields[index], name) for index, name in enumerate(names)]
  reserved = parse_uint8(fields[5], "reserved")

  serial_number = fields[6]
  if not serial_number:
    raise ValueError("serial_number 不能为空")

  factory_code = fields[7]
  manufacture_date = fields[8]
  if len(manufacture_date) != 8 or not manufacture_date.isascii() or not manufacture_date.isdigit():
    raise ValueError("manufacture_date 必须是 8 位数字，格式为 YYYYMMDD")

  structure = bytes((*numeric_values, reserved, 0, 0))
  structure += encode_fixed_string(serial_number, 15)
  structure += b"\x00" * 8 if not factory_code or factory_code == "0" else encode_fixed_string(factory_code, 8)
  structure += encode_fixed_string(manufacture_date, 8)

  payload_without_crc = HWTD_PREFIX.encode("ascii") + structure
  inner_crc = binascii.crc_hqx(payload_without_crc, 0xFFFF)
  return payload_without_crc + inner_crc.to_bytes(2, byteorder="big")


def parse_byte(value: str) -> int:
  """解析一个 0~255 的十进制或 0x 前缀整数。"""
  try:
    parsed = int(value, 16 if value.lower().startswith("0x") else 10)
  except ValueError as exc:
    raise argparse.ArgumentTypeError(f"无效整数：{value}") from exc
  if not 0 <= parsed <= 0xFF:
    raise argparse.ArgumentTypeError("数值必须在 0~255 之间")
  return parsed


def build_frame(payload: bytes, channel: int = DEFAULT_CHANNEL, sequence: int = 0) -> bytes:
  """构造 FE FE | 通道 | 序号 | 长度 | payload | CRC16 | FA 协议帧。"""
  if len(payload) > 0xFF:
    raise ValueError("payload 长度不能超过 255 字节")
  if not 0 <= channel <= 0xFF:
    raise ValueError("通道必须在 0~255 之间")
  if not 0 <= sequence <= 0xFF:
    raise ValueError("序号必须在 0~255 之间")

  crc_data = FRAME_HEADER + bytes((channel, sequence, len(payload))) + payload
  crc = binascii.crc_hqx(crc_data, 0xFFFF)
  return crc_data + crc.to_bytes(2, byteorder="big") + bytes((FRAME_END,))


def format_hex(data: bytes) -> str:
  """把字节格式化为空格分隔的大写十六进制。"""
  return data.hex(" ").upper()


def choose_port() -> str:
  """列出当前串口并让用户选择，也允许手动输入设备路径。"""
  if list_ports is None:
    raise RuntimeError("缺少 pyserial，请先执行：python3 -m pip install pyserial")

  def natural_key(device: str) -> list[object]:
    """按数字片段自然排序串口设备名。"""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", device)]

  ports = sorted(list_ports.comports(), key=lambda port: natural_key(port.device))
  if ports:
    print("可用串口：")
    for index, port in enumerate(ports, start=1):
      description = port.description or "未知设备"
      print(f"  {index}. {port.device} ({description})")
    print(f"  {len(ports) + 1}. 手动输入设备路径")

    while True:
      choice = input(f"请选择串口 [1-{len(ports) + 1}]：").strip()
      try:
        selected = int(choice)
      except ValueError:
        print("请输入列表中的数字。")
        continue
      if 1 <= selected <= len(ports):
        return ports[selected - 1].device
      if selected == len(ports) + 1:
        break
      print("选择超出范围，请重新输入。")
  else:
    print("未自动检测到串口。")

  while True:
    device = input("请输入串口设备路径（例如 /dev/ttyS3）：").strip()
    if device:
      return device
    print("设备路径不能为空。")


def prompt_hwtd() -> tuple[str, bytes]:
  """循环读取 HWTD 文本，直到输入通过字段校验。"""
  print(f"输入示例：{HWTD_EXAMPLE}")
  while True:
    command = input("请输入 HWTD 信息：").strip()
    try:
      return command, parse_hwtd(command)
    except ValueError as exc:
      print(f"输入无效：{exc}")


def create_parser() -> argparse.ArgumentParser:
  """构建 HWTD 串口发送命令行参数解析器。"""
  parser = argparse.ArgumentParser(description="解析 HWTD 信息并通过串口发送 NestPad 协议帧")
  parser.add_argument("port", nargs="?", help="串口设备；省略时进入交互选择")
  parser.add_argument("--baud", type=int, default=115200, help="波特率，默认：115200")
  parser.add_argument(
    "--hwtd",
    help="HWTD 文本；省略时在选择串口后交互输入",
  )
  parser.add_argument(
    "--channel",
    type=parse_byte,
    default=DEFAULT_CHANNEL,
    help="消息通道/消息 ID，默认：0x01",
  )
  parser.add_argument("--sequence", type=parse_byte, default=0, help="帧序号，默认：0")
  parser.add_argument("--timeout", type=float, default=1.0, help="读取响应的超时秒数，默认：1.0")
  parser.add_argument("--no-read", action="store_true", help="发送后不等待串口响应")
  parser.add_argument("--dry-run", action="store_true", help="只打印完整帧，不打开串口")
  return parser


def main() -> int:
  """解析参数、组帧并发送（或仅打印）NestPad 协议帧。"""
  args = create_parser().parse_args()
  if not args.dry_run and serial is None:
    print("错误：缺少 pyserial，请先执行：python3 -m pip install pyserial", file=sys.stderr)
    return 2
  if args.baud <= 0:
    print("错误：波特率必须大于 0", file=sys.stderr)
    return 2
  if args.timeout < 0:
    print("错误：超时时间不能小于 0", file=sys.stderr)
    return 2

  try:
    port = args.port or (None if args.dry_run else choose_port())
    if args.hwtd is None:
      command, payload = prompt_hwtd()
    else:
      command = args.hwtd
      payload = parse_hwtd(command)
  except (EOFError, KeyboardInterrupt):
    print("\n已取消操作", file=sys.stderr)
    return 130
  except (RuntimeError, ValueError) as exc:
    print(f"错误：{exc}", file=sys.stderr)
    return 2

  frame = build_frame(payload, args.channel, args.sequence)
  print(f"HWTD:   {command}")
  print(f"payload ({len(payload)} bytes): {format_hex(payload)}")
  print(f"frame   ({len(frame)} bytes): {format_hex(frame)}")
  if args.dry_run:
    return 0

  try:
    with serial.Serial(
      port=port,
      baudrate=args.baud,
      bytesize=serial.EIGHTBITS,
      parity=serial.PARITY_NONE,
      stopbits=serial.STOPBITS_ONE,
      timeout=args.timeout,
      write_timeout=args.timeout,
      xonxoff=False,
      rtscts=False,
      dsrdtr=False,
    ) as serial_port:
      serial_port.dtr = False
      serial_port.reset_input_buffer()
      written = serial_port.write(frame)
      serial_port.flush()
      if written != len(frame):
        print(f"串口写入不完整：应发送 {len(frame)} 字节，实际发送 {written} 字节", file=sys.stderr)
        return 1
      print(f"已通过 {port} @ {args.baud} 8N1 发送 {written} 字节")

      if not args.no_read:
        response = serial_port.read_until(expected=bytes((FRAME_END,)), size=263)
        if response:
          print(f"response ({len(response)} bytes): {format_hex(response)}")
        else:
          print(f"等待 {args.timeout:g} 秒，未收到响应")
  except (OSError, serial.SerialException) as exc:
    print(f"串口操作失败：{exc}", file=sys.stderr)
    return 1

  return 0


if __name__ == "__main__":
  raise SystemExit(main())
