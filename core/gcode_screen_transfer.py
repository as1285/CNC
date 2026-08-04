"""小屏 gRPC 加工程序分片协议（与 auto_test3 / Nest Studio 前端一致）。

载荷经 ``ContentType.Gcode`` 依次发送：
  1. begin  — totalChunks / totalBytes
  2. chunk×N — index 从 1 起，content 为 base64
  3. end

重组字节为 UTF-8 ``文件名\\n`` + 原始文件内容。
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

# 与 auto_test3 GrpcClient.CHUNK_SIZE / 前端保持一致
GCODE_CHUNK_SIZE = 256 * 1024


def build_named_gcode_bytes(path: Path, body: bytes | None = None) -> bytes:
    """构造 ``文件名\\n`` + 正文（正文默认读自文件）。"""
    name = path.name
    if body is None:
        body = path.read_bytes()
    return name.encode("utf-8") + b"\n" + body


def build_gcode_transfer_messages(
    full_bytes: bytes,
    *,
    chunk_size: int = GCODE_CHUNK_SIZE,
) -> list[bytes]:
    """将完整载荷拆成 begin / chunk… / end 的 JSON 字节列表（UTF-8）。"""
    if not full_bytes:
        raise ValueError("G-code 内容为空")
    size = int(chunk_size)
    if size <= 0:
        raise ValueError(f"无效分片大小: {chunk_size}")

    total_bytes = len(full_bytes)
    total_chunks = (total_bytes + size - 1) // size
    messages: list[bytes] = [
        json.dumps(
            {
                "kind": "begin",
                "totalChunks": total_chunks,
                "totalBytes": total_bytes,
            },
            ensure_ascii=False,
        ).encode("utf-8")
    ]
    for i in range(total_chunks):
        start = i * size
        end = min(start + size, total_bytes)
        chunk = full_bytes[start:end]
        messages.append(
            json.dumps(
                {
                    "kind": "chunk",
                    "index": i + 1,
                    "content": base64.b64encode(chunk).decode("ascii"),
                },
                ensure_ascii=False,
            ).encode("utf-8")
        )
    messages.append(json.dumps({"kind": "end"}, ensure_ascii=False).encode("utf-8"))
    return messages
