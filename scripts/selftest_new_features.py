"""离线自测：限位触发判定 / RFID 擦除（无需真机）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QTabWidget, QWidget

from common.executor import CommandExecutor
from core.limit_trigger_repeat import LimitTriggerRepeatController


class FakeClient:
    """测试替身：记录 send_text 发出的指令。"""
    def __init__(self) -> None:
        """初始化已发送指令列表。"""
        self.sent: list[str] = []

    def send_text(self, cmd: str) -> None:
        """测试替身：记录文本指令。"""
        self.sent.append(cmd)


class FakeConnectedExecutor(CommandExecutor):
    """绕过真机连接检查；不启动常驻定时器，避免自测进程挂起。"""

    def __init__(self, client: FakeClient):
        """绕过真机连接检查，不启动常驻定时器。"""
        self.lock = __import__("threading").Lock()
        self.client = client
        self.auto_unlock_enabled = False
        self.queue: list[str] = []
        self.current_cmd: str | None = None
        self.state = self.State.READY
        self.waiting = False
        self.last_msg_time = 0.0
        self._last_idle_status = "Ready"
        self.cmd_timeout = 120.0
        self.idle_threshold = 0.5
        self.post_send_grace = 0.6
        self.cmd_sent_time = 0.0
        self.timer = QTimer()
        # 不 start timer

    def enqueue(self, cmd: str):
        """测试替身：立即发出指令以便断言。"""
        if self.client is None:
            return
        with self.lock:
            self.queue.append(cmd)
        # 立即发出，便于自测断言
        self.client.send_text(cmd)
        with self.lock:
            if self.queue and self.queue[0] == cmd:
                self.queue.pop(0)
        self.current_cmd = cmd
        self.waiting = False
        self.state = self.State.READY

    def clear(self):
        """测试替身：清空队列并回到就绪。"""
        self.queue.clear()
        self.waiting = False
        self.current_cmd = None
        self.state = self.State.READY



def _patch_connected() -> None:
    """把各模块 executor_is_connected 打成恒真。"""
    import common.executor as ex
    import core.controllers as ctrl
    import core.limit_trigger_repeat as lim

    def _yes(_executor) -> bool:
        """测试替身：恒返回已连接。"""
        return True

    ex.executor_is_connected = _yes  # type: ignore[assignment]
    ctrl.executor_is_connected = _yes  # type: ignore[assignment]
    lim.executor_is_connected = _yes  # type: ignore[assignment]


def test_limit_trigger_result_ok_ng() -> None:
    """断言限位触发采样跨度在容差内为 OK、超差为 NG。"""
    client = FakeClient()
    exe = FakeConnectedExecutor(client)
    ctrl = LimitTriggerRepeatController(exe)
    ctrl._axes = ["X"]
    ctrl._repeat_total = 3
    ctrl._tolerance = 0.01
    ctrl._samples = {
        "X": {
            "pos": [1.0000, 1.0050, 1.0090],
            "neg": [-240.0000, -240.0040, -240.0080],
        }
    }
    ok = ctrl._build_result(ok=True)
    assert ok["result"] == "OK", ok
    assert abs(ok["spans"]["X"]["pos"] - 0.009) < 1e-9
    assert ok["side_ok"]["X"]["pos"] is True

    ctrl._samples["X"]["pos"] = [1.0, 1.0, 1.02]
    ng = ctrl._build_result(ok=True)
    assert ng["result"] == "NG", ng
    assert ng["side_ok"]["X"]["pos"] is False
    print("[PASS] LimitTriggerRepeatController._build_result OK/NG")


def test_limit_trigger_reject_no_axis() -> None:
    """断言未选轴时拒启限位触发。"""
    logs: list[str] = []
    client = FakeClient()
    exe = FakeConnectedExecutor(client)
    ctrl = LimitTriggerRepeatController(exe)
    ctrl.progress.connect(logs.append)
    ctrl.start(axes=[], repeat_count=2)
    assert ctrl.running is False
    assert any("至少选择" in m for m in logs), logs
    print("[PASS] LimitTriggerRepeatController rejects empty axes")


def test_window_geometry_helpers() -> None:
    """断言启动几何换算：高 DPI 物理像素会先换成逻辑像素再裁到工作区。"""
    from ui.main_window import (
        clamp_window_client_size,
        logical_available_size,
        parse_window_geometry,
    )

    assert parse_window_geometry("1536x773") == (1536, 773)
    assert parse_window_geometry("bad") == (1200, 800)
    assert parse_window_geometry(None) == (1200, 800)

    # 1920x1200 @ 125%：可用区若是物理像素，应先除 DPR
    assert logical_available_size(
        1920, 1111, physical_w=1920, physical_h=1200, dpr=1.25
    ) == (1536, 889)
    # 可用区已是逻辑像素时不要再除
    assert logical_available_size(
        1536, 889, physical_w=1920, physical_h=1200, dpr=1.25
    ) == (1536, 889)

    # 布局最小高度 989 在 889 工作区里必须被裁掉，否则加标题栏会超出屏幕
    w, h = clamp_window_client_size(1536, 989, 1536, 889, frame_w=18, frame_h=47)
    assert w <= 1518
    assert h <= 842
    assert h < 989

    w, h = clamp_window_client_size(1200, 800, 2560, 1400)
    assert (w, h) == (1200, 800)
    print("[PASS] window geometry clamp / DPI helpers")


def test_wifi_ip_history() -> None:
    """断言 WiFi IP 历史去重置顶及连接栏接线。"""
    from ui.main_window import merge_wifi_ip_history

    assert merge_wifi_ip_history(["192.168.1.2", "10.0.0.1"], "10.0.0.1") == [
        "10.0.0.1",
        "192.168.1.2",
    ]
    assert merge_wifi_ip_history(["  ", "a", "a"], " b ") == ["b", "a"]
    assert merge_wifi_ip_history(["1", "2", "3"], "9", max_items=2) == ["9", "1"]
    src = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "wifi_ip_combo" in src
    assert "wifi_ip_history" in src
    assert "_on_wifi_ip_picked" in src
    assert "_save_wifi_password_history" in src
    assert "wifi_password_history" in src
    print("[PASS] wifi IP history helper + connection bar combo + password auto-fill")


def test_ui_wiring_imports() -> None:
    """断言产测不再挂刀库灯带页，对刀设置在外设。"""
    from ui.modules import production_test

    assert not (ROOT / "ui" / "modules" / "production_test_tool_library.py").exists()
    assert not (ROOT / "ui" / "modules" / "production_test_spindle_cooling.py").exists()

    pt_file = Path(production_test.__file__)
    text = pt_file.read_text(encoding="utf-8")
    assert "ToolLibraryPanel" not in text
    assert "SpindleCoolingPanel" not in text
    assert "LimitTriggerRepeatController" in text
    assert "RFIDEraseController" not in text
    assert "ToolDoorCycleController" not in text
    assert "tool_library_t_info" not in text
    assert '["limit_trigger"]' in text or "['limit_trigger']" in text
    xyz_file = ROOT / "ui" / "modules" / "production_test_xyz.py"
    assert "限位触发" in xyz_file.read_text(encoding="utf-8")

    # 对刀设置现位于外设测试 → 刀库测试 → 对刀设置 内层页
    peri_file = ROOT / "ui" / "modules" / "peripheral_test.py"
    peri_src = peri_file.read_text(encoding="utf-8")
    assert "_build_tool_setting_group" in peri_src
    assert "_ts_go_zero" in peri_src
    assert "_ts_reset_tool_setting" in peri_src
    assert "_ts_apply_coords_from_mapping" in peri_src
    assert "_magazine_inner_tabs" in peri_src
    assert '"刀库控制"' in peri_src
    assert '"对刀设置"' in peri_src
    print("[PASS] UI wiring present (对刀设置 migrated to peripheral)")


def test_peripheral_magazine_inner_tabs() -> None:
    """构建外设页，核对左栏顺序与刀库内层子页。"""
    from ui.modules.peripheral_test import PeripheralTestModule

    class Parent(QWidget):
        """测试替身：最小 QWidget 宿主。"""
        def schedule_ui(self, _ms, _fn):
            """测试替身：忽略延迟调度。"""
            return None

        def send_command(self, *_a, **_k):
            """测试替身：忽略指令。"""
            return None

    nb = QTabWidget()
    parent = Parent()
    module = PeripheralTestModule(parent, nb, parent.send_command, lambda *_a, **_k: None)
    module.create_peripheral_tab()
    outer = [
        module.peripheral_notebook.tabText(i)
        for i in range(module.peripheral_notebook.count())
    ]
    assert outer == [
        "主轴末端板",
        "刀库测试",
        "虎钳",
        "第四轴",
        "副控制器",
        "辅助设备",
        "实时指令",
    ], outer
    mag_idx = outer.index("刀库测试")
    module._ensure_peripheral_sub_tab_built(mag_idx)
    inner = module._magazine_inner_tabs
    mag = [inner.tabText(i) for i in range(inner.count())]
    assert mag == ["刀库控制", "对刀设置", "对刀参数", "RFID"], mag
    rt_idx = outer.index("实时指令")
    module._ensure_peripheral_sub_tab_built(rt_idx)
    assert module.peripheral_notebook.widget(rt_idx).layout() is not None
    assert parent.realtime_cmd_test_module.result_text is module.result_text
    assert module.tool_number_entry is not None
    assert module._ts_current_tool_combo is not None
    assert "tool_setting" in module._ts_coord_labels
    print("[PASS] peripheral magazine inner tabs + outer order")


def test_format_clicked_command_result_block() -> None:
    """按钮发令结果框：过滤后为空时仍展示原始回包。"""
    from ui.main_window import MainWindow

    block = MainWindow._format_clicked_command_result_block(
        "$HA", "<Ready|MPos:0.000,0.000,0.000,1.000>", ""
    )
    assert "已发送: $HA" in block
    assert "<Ready|MPos:" in block
    block = MainWindow._format_clicked_command_result_block(
        "G91 G1 A5 F20000", "", "$210=1.554474"
    )
    assert "已发送: G91 G1 A5 F20000" in block
    assert "$210=1.554474" in block
    block = MainWindow._format_clicked_command_result_block("$HA", "", "")
    assert "（无回包）" in block
    print("[PASS] clicked command result block")


def main() -> int:
    """运行本文件离线自测。"""
    _patch_connected()
    failed = 0
    app = QApplication.instance() or QApplication(sys.argv)

    sync_tests = [
        test_limit_trigger_result_ok_ng,
        test_limit_trigger_reject_no_axis,
        test_ui_wiring_imports,
        test_wifi_ip_history,
        test_window_geometry_helpers,
        test_peripheral_magazine_inner_tabs,
        test_format_clicked_command_result_block,
    ]
    for fn in sync_tests:
        try:
            fn()
        except Exception as exc:
            failed += 1
            print(f"[FAIL] {fn.__name__}: {exc}")

    if failed:
        print(f"\nSELFTEST FAILED: {failed} case(s)")
        return 1
    print("\nSELFTEST ALL PASSED")
    return 0


if __name__ == "__main__":
    code = main()
    # QTimer.singleShot 可能让进程不退出；自测脚本强制结束
    import os

    os._exit(code)
