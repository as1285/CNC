# -*- coding: utf-8 -*-
"""自测：NES 设备详情的解析、版本对比和详情窗口。不访问网络。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SN = "PA2612000B11485"
T = 1798698312000
FAULT = {"code": "Alarm:106", "title": "安全门开启", "message": "关闭安全门恢复运行", "severity": "error"}
TESTS = [
    {"type": "factory.test_attempt", "occurred_at": T + n, "payload": {"name": name, "item_id": name, "status": status, "metrics": metrics, "failure_reason": why}}
    for n, name, status, metrics, why in (
        (1, "喇叭", "NG", {}, "无声"), (2, "喇叭", "OK", {}, ""), (3, "行程", "NG", {"X（mm）": 244.7440001}, "超差"),
    )
]


class _Server:
    """内存里的 NES 只读接口。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []

    def __call__(self, method, url, body, token):
        parts = urlsplit(url)
        path = parts.path.split("/api/nes", 1)[1]
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append((method, path, query))
        if path == "/admin/ota/login":
            return 200, {"code": "0", "data": {"access_token": "t"}}
        data = self.reply(path, query)
        if data is None:
            return 404, {"code": "13000", "message": "设备不存在", "data": {}}
        return 200, {"code": "0", "data": data}

    def reply(self, path, query):
        if path == f"/admin/diagnosis/devices/{SN}":
            return {
                "identity": {"online": True, "last_seen_at": "2026-12-31T06:00:00Z"},
                "live": {
                    "machine_present": True, "machining_present": True,
                    "machine": {"alarm": True, "estop": False, "homed": False, "homing": False, "exceptions": [FAULT], "updated_at": T},
                    "machining": {"run": "idle"},
                },
                "timeline": {"truncated": True, "items": [{"at": "2026-12-31T05:00:00Z", "kind": "disconnect", "text": "设备下线。"}, {"kind": "new_kind"}]},
            }
        if path == f"/admin/devices/{SN}/telemetry":
            return {
                "online": True, "stale": True, "updated_at": T, "pose": {"x": 1.5, "temp_c": 23.799999237060547, "updated_at": T},
                "peripheral": {"coolant": {"mode": "off", "left_level": "low"}, "door": {"closed": False}, "override": {"feed_percent": 0}},
                "tools": {"slots": [{"slot": "T1", "type": "Empty", "size_mm": 0}, {"slot": "T2", "type": "bullnose", "size_mm": 6.35, "durability": 80}]},
            }
        if path in ("/admin/connection-logs", f"/admin/devices/{SN}/mqtt-logs"):
            start = int(query["offset"])
            items = [
                {"created_at": "2026-12-31T05:00:00Z", "event": "disconnected", "reason": "keepalive_timeout", "direction": "down", "payload_summary": {"n": n}}
                for n in range(start, min(start + int(query["limit"]), 70))
            ]
            return {"items": items, "total": 70}
        if path == "/admin/jobs":
            return {"items": [{"status": "cancelled", "error_code": "POWER_LOSS", "percent": 0, "source": "device", "display_name": "某用户"}]}
        if path == "/admin/factory/devices":
            return {"items": [{"device_id": "C500X", "sn": SN, "last_event_at": 2}, {"device_id": "C500Y", "sn": SN + "9", "last_event_at": 3}] if query["q"] == SN else []}
        if path == "/admin/factory/devices/C500X":
            return {"test_attempts": TESTS, "score_history": None}
        return None


def _client(server):
    from core.nes_device_query import NesClient

    return NesClient("u", "p", transport=server)


def test_sections() -> None:
    from core.nes_device_detail import SECTIONS, DeviceRef, load_section

    server = _Server()
    client, device = _client(server), DeviceRef(SN, SN)
    diagnosis, telemetry, links, mqtt, jobs, factory = (
        load_section(loader, client, device, "24h", 0) for _title, loader, _window in SECTIONS
    )
    for text in ("有告警", "未急停", "未回零", "当前故障：安全门开启，关闭安全门恢复运行", "加工：空闲", "只返回了较新的部分"):
        assert text in diagnosis.summary, diagnosis.summary
    assert [row[1:] for row in diagnosis.rows] == [["下线", "设备下线。"], ["new_kind", ""]]

    values = {(row[0], row[1]): row[2] for row in telemetry.rows}
    assert "过期" in telemetry.summary
    assert values[("主轴", "温度")] == "23.8 ℃" and values[("门", "安全门")] == "打开" and values[("倍率", "进给倍率")] == "0%"
    assert values[("刀库", "T1")] == "空" and values[("刀库", "T2")] == "bullnose，6.35 mm，durability 80"
    assert ("倍率", "主轴倍率") not in values, "没上报的不显示"

    assert links.more and len(links.rows) == 50 and links.rows[0][1:3] == ["下线", "心跳超时"]
    last = load_section(SECTIONS[2][1], client, device, "24h", 50)
    assert len(last.rows) == 20 and not last.more
    assert mqtt.rows[0][1] == "下行" and mqtt.rows[0][4] == '{"n":0}'
    assert jobs.rows[0][3] == "已取消" and "某用户" not in jobs.details[0]
    assert "OK 1 项，NG 1 项（行程）" in factory.summary and "C500Y" not in factory.summary, factory.summary
    assert factory.rows[0][5] == "X（mm） 244.744" and len(factory.rows) == 3

    missing = DeviceRef("PA1", "", "C1")
    assert "未入库" in load_section(SECTIONS[0][1], client, missing, "1h", 0).summary
    assert "没有这台设备的产测记录" in load_section(SECTIONS[5][1], client, missing, "1h", 0).summary
    assert all(method == "GET" or path == "/admin/ota/login" for method, path, _query in server.calls), "只允许读取"
    print("  [OK] sections")


def test_compare() -> None:
    from core.nes_device_detail import compare_versions
    from core.nes_device_query import NesDevice

    device = NesDevice(SN, SN, versions={"main-controller": "1.1.66", "vise-controller": "1.0.1"}, present={"vise-controller": False})
    assert compare_versions(device, {}) == "" and compare_versions(device, {"mainHwVersion": "1"}) == ""
    assert compare_versions(device, {"mainFirmwareVersion": "1.1.66", "viseVersion": "9"}) == "一致", "没接的配件不比"
    text = compare_versions(device, {"mainFirmwareVersion": " 1.1.69 ", "toolLibVersion": "2"})
    assert text == "不一致：主控 1.1.66→1.1.69，刀库 未上报→2", text
    assert compare_versions(NesDevice(SN, SN), {"mainFirmwareVersion": "1"}) == "无版本"
    print("  [OK] compare")


def test_window() -> None:
    import tempfile

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QTabWidget, QWidget

    from core.nes_device_query import NesDevice, SnMatch
    from ui.modules.nes_device_query import NesDeviceQueryModule

    app = QApplication.instance() or QApplication([])
    server, queue, expected = _Server(), [], {}

    class _Host:
        def run_on_ui(self, func, *args, **kwargs):
            queue.append(func)

    def settle(page) -> None:
        deadline = time.monotonic() + 10
        while page.busy:
            assert time.monotonic() < deadline, "load timed out"
            while queue:
                queue.pop(0)()
            time.sleep(0.005)

    with tempfile.TemporaryDirectory() as folder:
        settings = QSettings(str(Path(folder) / "s.ini"), QSettings.Format.IniFormat)
        tabs = QTabWidget()
        tabs.addTab(QWidget(), "查询")
        module = NesDeviceQueryModule(
            _Host(), tabs, settings=settings, account=("u", "p"), client_factory=lambda u, p: _client(server),
            expected_versions=lambda: expected,
        )
        old = NesDevice(SN, SN, versions={"main-controller": "1.1.66"})
        new = NesDevice("PA2", "PA2", versions={"main-controller": "1.1.69"})
        module._fill([SnMatch(SN, old), SnMatch("PA2", new), SnMatch("PA3", None)])
        module.open_detail(-1)
        module.open_detail(2)
        assert not module._dialogs and not server.calls

        # 在「查询」页填好对比版本再切回来，要重新核对。
        expected["mainFirmwareVersion"] = "1.1.69"
        tabs.setCurrentIndex(1)
        module.mismatch_check.setChecked(True)
        assert [row[0] for row in module._visible_rows()] == [SN]

        module.open_detail(0)
        dialog = module._dialogs[0]
        settle(dialog.pages[0])
        assert dialog.pages[0].table.rowCount() == 2 and not dialog.pages[1].loaded, "没切到的子页不加载"
        dialog.pages[0].table.setCurrentCell(0, 0)
        assert "disconnect" in dialog.pages[0].detail.toPlainText()
        dialog.tabs.setCurrentIndex(2)
        page = dialog.pages[2]
        settle(page)
        page.load(more=True)
        settle(page)
        assert page.table.rowCount() == 70 and page.more_button.isHidden() and len(page._details) == 70
        # 换时间范围后重新加载；先发出的请求即使后到也不能覆盖。
        page.load()
        dialog.window_combo.setCurrentIndex(0)
        settle(page)
        time.sleep(0.05)
        while queue:
            queue.pop(0)()
        assert page.table.rowCount() == 50 and not dialog.pages[0].loaded
        # 加载途中关窗口，晚到的结果直接丢弃。
        page.load()
        dialog.close()
        time.sleep(0.1)
        app.processEvents()
        app.sendPostedEvents(None, 52)
        while queue:
            queue.pop(0)()
        assert not module._dialogs
        settings.sync()
        del settings
    print("  [OK] window")


def main() -> int:
    test_sections()
    test_compare()
    test_window()
    print("selftest_nes_device_detail: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
