"""自测：小屏 Gcode begin/chunk/end 分片协议构造。"""
from __future__ import annotations

import base64
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.gcode_screen_transfer import (  # noqa: E402
    GCODE_CHUNK_SIZE,
    build_gcode_transfer_messages,
    build_named_gcode_bytes,
)


def main() -> int:
    """运行本文件离线自测。"""
    body = b"G0 X0\nG1 Y10 F100\n"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "demo.nc"
        path.write_bytes(body)
        full = build_named_gcode_bytes(path)
        assert full.startswith(b"demo.nc\n")
        assert full.endswith(body)

        msgs = build_gcode_transfer_messages(full, chunk_size=8)
        assert len(msgs) >= 3
        begin = json.loads(msgs[0].decode("utf-8"))
        assert begin["kind"] == "begin"
        assert begin["totalBytes"] == len(full)
        assert begin["totalChunks"] == (len(full) + 7) // 8

        end = json.loads(msgs[-1].decode("utf-8"))
        assert end == {"kind": "end"}

        reconstituted = b""
        for raw in msgs[1:-1]:
            chunk = json.loads(raw.decode("utf-8"))
            assert chunk["kind"] == "chunk"
            reconstituted += base64.b64decode(chunk["content"])
        assert reconstituted == full

        # 默认分片大小下小文件只有 1 个 chunk
        one = build_gcode_transfer_messages(full)
        assert len(one) == 3
        assert json.loads(one[0])["totalChunks"] == 1
        assert GCODE_CHUNK_SIZE == 256 * 1024

    print("selftest_gcode_screen_transfer: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
