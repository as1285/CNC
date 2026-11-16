"""离线自测：RF200 编解码 / 虎钳老化 Gcode / 拉刀松紧与 Z 偏差控制器。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_rf200_codec_and_frames() -> None:
    """断言 RF200 编解码、EBV 与帧头尾。"""
    from rf200 import (
        CMD_SINGLE_READ_DATA,
        RF200_TOOL_DATA_SIZE,
        UII_PC,
        _decode_ebv,
        _encode_ebv,
        build_frame,
        decode_rf200_tool_data,
        encode_rf200_tool_data,
        parse_frame,
    )

    values = {
        "type": "1 平铣刀",
        "coating": "1 有涂层",
        "angle": "90",
        "flutes": "3",
        "blade_diameter": "3.175",
        "hilt_diameter": "3.175",
        "shoulder_diameter": "3.175",
        "pitch": "0.5",
        "blade_length": "10",
        "use_time": "6000",
    }
    blob = encode_rf200_tool_data(values)
    assert len(blob) == RF200_TOOL_DATA_SIZE
    decoded = decode_rf200_tool_data(blob)
    assert decoded["type"] == "1"
    assert decoded["coating"] == "1"
    assert decoded["angle"] == "90"
    assert decoded["flutes"] == "3"
    assert decoded["blade_diameter"] == "3.175"
    assert decoded["hilt_diameter"] == "3.175"
    assert decoded["pitch"] == "0.5"
    assert decoded["use_time"] == "6000"

    packed = encode_rf200_tool_data({"type": "9", "coating": "0", "angle": "0", "flutes": "1",
                                    "blade_diameter": "0", "hilt_diameter": "0",
                                    "shoulder_diameter": "0", "pitch": "0",
                                    "blade_length": "0", "use_time": "0"})
    assert packed[0] == 9

    try:
        encode_rf200_tool_data({**values, "blade_diameter": "100"})
        raise AssertionError("expected range error")
    except ValueError as exc:
        assert "65535" in str(exc)

    assert _encode_ebv(1) == b"\x01"
    assert _encode_ebv(127) == b"\x7f"
    assert _decode_ebv(_encode_ebv(200), 0)[0] == 200

    frame = build_frame(CMD_SINGLE_READ_DATA, b"\x01\x01\x09")
    assert frame[0] == 0xAA and frame[-1] == 0x55
    cmd, payload = parse_frame(frame)
    assert cmd == CMD_SINGLE_READ_DATA
    assert payload == b"\x01\x01\x09"
    assert UII_PC == 0x4000
    _ok("RF200 encode/decode/EBV/frame")


def test_vise_and_a_axis_gcode() -> None:
    """断言虎钳/A 轴老化 Gcode 与耗时格式。"""
    from limit_aging import (
        estimate_vise_time_seconds,
        format_hms,
        generate_a_axis_gcode,
        generate_vise_gcode,
    )

    lines = generate_vise_gcode(2)
    assert lines.count("M241") == 2
    assert lines.count("M242") == 2
    assert "G4 P24000" in lines
    seconds = estimate_vise_time_seconds(2)
    assert seconds == 96.0
    assert format_hms(seconds) == "00时01分36秒"
    a_lines = generate_a_axis_gcode(1)
    assert a_lines[0] == "G91"
    assert "A3600" in a_lines[1]
    _ok("vise + A-axis gcode")


def test_drawbar_and_z_offset(app) -> None:
    """断言拉刀循环发 M234/M233 且 Z 偏差按 WPos 改写 $35。"""
    from PySide6.QtCore import QCoreApplication

    from common.state import machstate, update_machstate_from_parsed
    from controllers import DrawbarSpindleCycleController, ZProbeOffsetController

    class FakeClient:
        """测试替身：记录 send_text 发出的指令。"""
        def __init__(self) -> None:
            """初始化已发送指令列表。"""
            self.sent: list[str] = []

        def send_text(self, cmd: str) -> None:
            """测试替身：记录文本指令。"""
            self.sent.append(str(cmd))

    class FakeExecutor:
        """测试替身：立即转发 enqueue 到 FakeClient。"""
        class State:
            """伪造执行器状态常量。"""
            READY = "ready"

        def __init__(self, client: FakeClient) -> None:
            """绑定 FakeClient 并初始化空队列。"""
            self.client = client
            self.waiting = False
            self.queue: list[str] = []

        def enqueue(self, cmd: str) -> None:
            """测试替身：立即转发单条指令。"""
            self.client.send_text(cmd)

        def enqueue_list(self, cmds: list[str]) -> None:
            """测试替身：依次转发指令列表。"""
            for cmd in cmds:
                self.enqueue(cmd)

        def clear(self) -> None:
            """测试替身：清空队列。"""
            self.queue.clear()

    import common.executor as ex
    import controllers as ctrl_mod

    ex.executor_is_connected = lambda _e: True  # type: ignore[assignment]
    ctrl_mod.executor_is_connected = lambda _e: True  # type: ignore[assignment]

    ms = ["0"] * 40
    ms[28] = "1"
    update_machstate_from_parsed({"status": "Idle", "MS": "".join(ms), "WPos": "0,0,-2.5,0"})
    assert machstate.drawbar_spindle_status == 1
    assert machstate.wpos_z == -2.5

    client = FakeClient()
    exe = FakeExecutor(client)
    logs: list[str] = []
    drawbar = DrawbarSpindleCycleController(exe)  # type: ignore[arg-type]
    drawbar.progress.connect(logs.append)
    drawbar.start(2)
    assert drawbar.running
    drawbar._timer.stop()
    drawbar._check_status()
    assert "M234" in client.sent
    ms[28] = "0"
    update_machstate_from_parsed({"status": "Idle", "MS": "".join(ms)})
    drawbar._check_status()
    assert drawbar._completed == 1
    drawbar._check_status()
    assert "M233" in client.sent
    drawbar.stop()
    assert drawbar.running is False

    zclient = FakeClient()
    zexe = FakeExecutor(zclient)
    zoff = ZProbeOffsetController(zexe)  # type: ignore[arg-type]
    zlogs: list[str] = []
    zoff.progress.connect(zlogs.append)
    zoff.start()
    assert "$$" in zclient.sent
    zoff.on_response("$33=-55\r\n$34=0\r\n$35=-54.000\r\n")
    assert any(c.startswith("$35=") for c in zclient.sent)
    written = [c for c in zclient.sent if c.startswith("$35=")][-1]
    # new = -54 - (-2.5) = -51.5
    assert written == "$35=-51.5000" or written.startswith("$35=-51.5")
    assert any("探针 Z 偏差设置完成" in m for m in zlogs)
    _ok("drawbar cycle + Z offset")
    assert isinstance(app, QCoreApplication) or app is not None


def test_ui_contains_rf200() -> None:
    """断言 RF200 不再挂在生产测试刀库页，其余产测控制器仍接线。"""
    tool = (ROOT / "ui" / "modules" / "production_test_tool_library.py").read_text(
        encoding="utf-8"
    )
    assert "刀库灯带" in tool
    for needle in (
        "连接RF200",
        "读取RF200",
        "写入RF200",
        "擦除RF200",
        "RF200Client",
        "PC 40 00",
        "对刀开盖组合",
        "RFID写入",
        "RFID芯片读取",
    ):
        assert needle not in tool, needle
    prod = (ROOT / "ui" / "modules" / "production_test.py").read_text(encoding="utf-8")
    assert "DrawbarSpindleCycleController" in prod
    assert "SpindleProbeCalibrationController" in prod
    assert "ZProbeOffsetController" in prod
    assert "ZCenteringRepeatController" in prod
    _ok("RF200 / controller UI wiring")


def main() -> int:
    """运行本文件离线自测。"""
    from PySide6.QtWidgets import QApplication

    test_rf200_codec_and_frames()
    test_vise_and_a_axis_gcode()
    test_ui_contains_rf200()
    app = QApplication.instance() or QApplication(sys.argv)
    test_drawbar_and_z_offset(app)
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
