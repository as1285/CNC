# -*- coding: utf-8 -*-
"""界面不卡死自测：断线、十六进制发送不在主线程等待，建页会让出时间，配置写入是原子的。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SLOW_SEC = 0.6
STALL_LIMIT_SEC = 0.35


def _ok(name: str) -> None:
    print(f"[PASS] {name}", flush=True)


def test_page_loader() -> None:
    from ui.page_loader import MAX_GAP_MS, MIN_GAP_MS, PageLoader, next_gap_ms

    assert next_gap_ms(0) == MIN_GAP_MS
    assert next_gap_ms(200) == 50
    assert next_gap_ms(5000) == MAX_GAP_MS
    done: list[str] = []
    logs: list[str] = []
    scheduled: list = []

    def good_a() -> None:
        done.append("a")

    def broken() -> None:
        raise ValueError("boom")

    def good_b() -> None:
        done.append("b")

    loader = PageLoader(
        [good_a, broken, good_b],
        schedule=lambda ms, fn: scheduled.append(fn),
        log=lambda text, level: logs.append(f"{level}:{text}"),
    )
    loader.run_next()
    assert done == ["a"], "一次只能建一页"
    while scheduled:
        scheduled.pop(0)()
    assert done == ["a", "b"], done
    assert any(line.startswith("ERROR:") and "broken" in line for line in logs), logs
    assert not loader.pending
    _ok("page loader")


def test_config_atomic() -> None:
    from config.config_manager import ConfigManager

    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "config.json")
        manager = ConfigManager(path)
        assert manager.save_config()
        before = Path(path).read_text(encoding="utf-8")
        manager.config["bad"] = object()  # 序列化到一半失败
        assert not manager.save_config()
        assert Path(path).read_text(encoding="utf-8") == before
        json.loads(before)
    _ok("config write keeps old file on failure")


def test_first_import_is_light() -> None:
    code = "import sys; import ui.main_window; print([m for m in ('grpc','boto3') if m in sys.modules])"
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith("[]"), out.stdout
    _ok("grpc and boto3 are not loaded for first screen")


def test_excel_does_not_pull_numpy() -> None:
    code = (
        "import sys, tempfile, os\n"
        "import ui.modules.production_test_z_probe, utils.z_centering_stress\n"
        "assert 'openpyxl' not in sys.modules, 'openpyxl 在建页时就被加载'\n"
        "from utils.openpyxl_light import load_openpyxl\n"
        "load_openpyxl().Workbook().save(os.path.join(tempfile.mkdtemp(), 'a.xlsx'))\n"
        "assert 'numpy' not in sys.modules\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    _ok("excel support is lazy and skips numpy")


def test_main_thread_never_waits() -> None:
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    MainWindow.auto_connect_serial = lambda self: None
    MainWindow.init_test_modules = lambda self: None
    window = MainWindow()
    window.show()
    app.processEvents()
    threads: list[threading.Thread] = []

    def slow_disconnect():
        threads.append(threading.current_thread())
        time.sleep(SLOW_SEC)
        return False, "未连接"

    def slow_send(*_args, **_kwargs):
        threads.append(threading.current_thread())
        time.sleep(SLOW_SEC)
        return b"ok"

    def pump_until(ready) -> float:
        worst = 0.0
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not ready():
            started = time.monotonic()
            app.processEvents()
            worst = max(worst, time.monotonic() - started)
            time.sleep(0.002)
        assert ready(), "等待超时"
        return worst

    window.serial_comm.is_connected = lambda: False
    window.serial_comm.disconnect = slow_disconnect
    window.connect_button.setText("断开")
    started = time.monotonic()
    window._request_serial_disconnect_on_io_error("对端断开", "gRPC")
    assert time.monotonic() - started < STALL_LIMIT_SEC
    assert pump_until(lambda: window.connect_button.text() == "连接") < STALL_LIMIT_SEC
    assert threads and threads[-1] is not threading.main_thread()
    _ok("link lost does not block UI")

    window.serial_comm.is_connected = lambda: True
    window.send_command = slow_send
    window.main_control_hex_payload_var.set("3F")
    started = time.monotonic()
    window.send_main_control_hex_payload()
    assert time.monotonic() - started < STALL_LIMIT_SEC
    result = window.main_control_hex_send_result_var
    assert pump_until(lambda: result.get().startswith("已封装发送")) < STALL_LIMIT_SEC
    assert threads[-1] is not threading.main_thread()
    _ok("hex send does not block UI")


def main() -> int:
    test_page_loader()
    test_config_atomic()
    test_first_import_is_light()
    test_excel_does_not_pull_numpy()
    test_main_thread_never_waits()
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)
