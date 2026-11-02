# -*- coding: utf-8 -*-
"""自测：按 SN 查本地 CSV，再从影子 reported 里拆版本。不访问 AWS。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class _Gateway:
    """用内存数据代替 boto3。"""

    def __init__(self, shadows: dict, pages: list) -> None:
        self.shadows = shadows
        self.pages = pages
        self.shadow_calls: list[str] = []

    def read_default_shadow(self, thing_name: str) -> dict:
        self.shadow_calls.append(thing_name)
        shadow = self.shadows.get(thing_name)
        if isinstance(shadow, Exception):
            raise shadow
        return shadow

    def iter_thing_pages(self):
        yield from self.pages


def _service(tmp: Path, shadows: dict, pages: list | None = None):
    from core.iot_shadow_query import AppConfig, DeviceQueryService, ThingRepository

    config = AppConfig(csv_path=tmp / "iot_things.csv", version_fields={})
    gateway = _Gateway(shadows, pages or [])
    return DeviceQueryService(config, ThingRepository(config.csv_path), gateway), gateway


def test_parse_shadow_drops_metadata() -> None:
    """断言影子解析去掉 metadata，并拒绝非对象。"""
    from core.iot_shadow_query import parse_shadow_document

    document = parse_shadow_document(b'{"state":{"reported":{"mainFirmwareVersion":"1.0.61"}},"metadata":{"x":1},"version":9}')
    assert "metadata" not in document
    assert document["version"] == 9
    try:
        parse_shadow_document(b"[1]")
    except ValueError as exc:
        assert "JSON" in str(exc)
    else:
        raise AssertionError("non-object shadow should fail")
    _ok("parse shadow")


def test_query_splits_hardware_and_software() -> None:
    """断言截图里的字段会按硬件/软件分组，并带上报时间。"""
    import tempfile

    from core.iot_shadow_query import Thing

    with tempfile.TemporaryDirectory() as directory:
        service, gateway = _service(
            Path(directory),
            {
                "C500CE84CF767F41": {
                    "state": {
                        "reported": {
                            "viceHwVersion": 11,
                            "viseHwVersion": 0,
                            "extendedAxisVersion": "0.0.0",
                            "firmwareVersion": "0.0.0",
                            "mainFirmwareVersion": "1.0.61",
                            "softwareVersion": "v1.1.0-alpha7",
                            "systemVersion": "v1.0.0-rc17",
                            "unrelated": "skip-me",
                        }
                    },
                    "metadata": {"should": "already be gone"},
                    "timestamp": 1761815291,
                    "version": 40,
                }
            },
        )
        service.repository.replace_all(
            [
                Thing("C500CE84CF767F41", "PA2610000010207"),
                Thing("OTHER", "PA2610000010207"),
            ]
        )
        service.gateway.shadows["OTHER"] = {"state": {"reported": {}}, "timestamp": 1761815291}
        result = service.query_by_sn("  PA2610000010207 ")
        assert result.status == "ok", result.message
        assert result.matched_count == 2
        assert gateway.shadow_calls == ["C500CE84CF767F41", "OTHER"]
        device = result.devices[0]
        hardware = [(row.label, row.value) for row in device.hardware_rows]
        software = [(row.label, row.value) for row in device.software_rows]
        assert hardware == [("副控硬件版本", "11"), ("虎钳硬件版本", "0")], hardware
        assert ("三合一版本", "0.0.0") in software
        assert ("主控版本", "1.0.61") in software
        assert ("小屏版本", "v1.1.0-alpha7") in software
        assert ("系统版本", "v1.0.0-rc17") in software
        assert all("skip-me" not in row.value for row in device.software_rows)
        assert "version" not in device.versions
        assert device.reported_at_text != "未提供上报时间"
        assert "匹配 2 台设备，成功读取 2 台。" in result.message
        assert "部分设备未提供完整版本信息" in result.message
        _ok("query splits versions")


def test_missing_csv_and_sn() -> None:
    """断言没有 CSV、找不到 SN、空 SN 的提示。"""
    import tempfile

    from core.iot_shadow_query import Thing

    with tempfile.TemporaryDirectory() as directory:
        service, _gateway = _service(Path(directory), {})
        missing = service.query_by_sn("PA1")
        assert missing.status == "csv_missing"
        assert "刷新设备列表" in missing.message
        service.repository.replace_all([Thing("THING-1", "PA1")])
        absent = service.query_by_sn("NOPE")
        assert absent.status == "sn_not_found"
        try:
            service.query_by_sn("   ")
        except ValueError as exc:
            assert "不能为空" in str(exc)
        else:
            raise AssertionError("blank sn should fail")
        _ok("missing csv and sn")


def test_shadow_errors() -> None:
    """断言没有影子与其它 AWS 错误会分开。"""
    import tempfile

    from core.iot_shadow_query import GatewayError, Thing

    with tempfile.TemporaryDirectory() as directory:
        service, _gateway = _service(
            Path(directory),
            {
                "MISSING": GatewayError("ResourceNotFoundException", "No shadow"),
                "DENIED": GatewayError("AccessDeniedException", "no"),
            },
        )
        service.repository.replace_all([Thing("MISSING", "SN1"), Thing("DENIED", "SN2")])
        missing = service.query_by_sn("SN1")
        assert missing.devices[0].shadow_status == "not_found"
        assert missing.devices[0].status_text == "无默认影子"
        assert missing.status == "ok"
        denied = service.query_by_sn("SN2")
        assert denied.status == "error"
        assert "AccessDeniedException" in denied.devices[0].error_text
        assert "凭证" in denied.message
        _ok("shadow errors")


def test_configured_version_path_and_refresh() -> None:
    """断言配置路径取值，以及刷新会原子写入 CSV 并统计缺 SN。"""
    import tempfile

    from core.iot_shadow_query import AppConfig, DeviceQueryService, Thing, ThingRepository

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        config = AppConfig(
            csv_path=root / "iot_things.csv",
            version_fields={"mainFirmwareVersion": "board.mainFirmwareVersion"},
        )
        gateway = _Gateway(
            {
                "T1": {
                    "state": {"reported": {"board": {"mainFirmwareVersion": "1.0.61"}}},
                    "timestamp": 1,
                }
            },
            [
                [Thing("T1", "SN1"), Thing("T2", "")],
                [Thing("", "SN3")],
            ],
        )
        service = DeviceQueryService(config, ThingRepository(config.csv_path), gateway)
        service.repository.replace_all([Thing("T1", "SN1")])
        found = service.query_by_sn("SN1")
        assert found.devices[0].software_rows[0].label == "主控版本"
        assert found.devices[0].software_rows[0].value == "1.0.61"
        assert found.devices[0].missing_version_fields == []

        service.config.version_fields = {"handwheelVersion": "handwheelVersion"}
        missing_field = service.query_by_sn("SN1")
        assert missing_field.devices[0].missing_version_fields == ["handwheelVersion"]
        assert missing_field.devices[0].version_status == "partial"

        original = (root / "iot_things.csv").read_text(encoding="utf-8-sig")
        try:
            service.refresh_inventory()
        except ValueError as exc:
            assert "设备名为空" in str(exc)
        else:
            raise AssertionError("empty thing name should abort refresh")
        assert (root / "iot_things.csv").read_text(encoding="utf-8-sig") == original

        gateway.pages = [[Thing("T1", "SN1"), Thing("T2", "")]]
        progress = service.refresh_inventory()
        assert progress.status == "succeeded"
        assert progress.processed_devices == 2
        assert progress.missing_sn_count == 1
        assert progress.written_devices == 2
        text = (root / "iot_things.csv").read_text(encoding="utf-8-sig")
        assert "thing_name" in text and "T2" in text
        _ok("configured path and refresh")


def test_inventory_summary_and_cooldown() -> None:
    """断言本地表能统计缺 SN，刷新成功后 5 秒内不能再刷。"""
    import tempfile
    import time

    from core.iot_shadow_query import CooldownError, Thing
    from ui.modules.iot_shadow_query import refresh_button_label

    assert refresh_button_label(True, 0) == "正在刷新设备列表…"
    assert refresh_button_label(False, 4) == "4 秒后可刷新"
    assert refresh_button_label(False, 0) == "刷新设备列表"

    with tempfile.TemporaryDirectory() as directory:
        service, _gateway = _service(
            Path(directory),
            {},
            [[Thing("T1", "SN1"), Thing("T2", "")]],
        )
        assert service.repository.summarize() == (0, 0)
        progress = service.refresh_inventory()
        assert progress.processed_devices == 2
        assert progress.missing_sn_count == 1
        assert progress.processed_pages == 1
        assert service.repository.summarize() == (2, 1)
        assert service.refresh_remaining_seconds() > 0
        try:
            service.refresh_inventory()
        except CooldownError as exc:
            assert exc.remaining_seconds >= 1
        else:
            raise AssertionError("cooldown should block a second refresh")
        service._last_refresh_at = time.monotonic() - 10
        assert service.refresh_remaining_seconds() == 0
        _ok("inventory summary and cooldown")


def test_inventory_folder_opens_csv_parent() -> None:
    """断言点按钮时打开的是 csv 所在文件夹，不是文件本身。"""
    import tempfile

    from ui.modules.iot_shadow_query import inventory_folder

    missing = Path("does-not-exist-iot") / "iot_things.csv"
    assert inventory_folder(missing) == missing.parent
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        assert inventory_folder(folder) == folder
        assert inventory_folder(folder / "iot_things.csv") == folder
    _ok("inventory folder")


def test_query_button_stays_on_screen_and_clicks() -> None:
    """窄窗口里查询按钮仍在视口内，点击后按钮文案会变成查询中。"""
    import time

    from PySide6.QtWidgets import QApplication, QTabWidget

    from core.iot_shadow_query import QueryResult
    from ui.modules.iot_shadow_query import IotShadowQueryModule

    app = QApplication.instance() or QApplication([])

    class _Host:
        def __init__(self) -> None:
            self.pending: list[tuple] = []

        def run_on_ui(self, func, *args, **kwargs):
            self.pending.append((func, args, kwargs))

    host = _Host()
    tabs = QTabWidget()
    tabs.resize(720, 480)
    mod = IotShadowQueryModule(host, tabs)
    tabs.show()
    app.processEvents()
    button = mod.query_button
    inner = button.parentWidget()
    assert inner is not None
    assert button.geometry().right() <= inner.width(), (button.geometry(), inner.width())
    assert button.geometry().left() < 420, button.geometry()
    assert inner.minimumSizeHint().width() < 720, inner.minimumSizeHint().width()

    class _Service:
        def query_by_sn(self, sn: str) -> QueryResult:
            return QueryResult(
                status="ok",
                message="设备版本查询成功：匹配 1 台。",
                sn=sn,
                devices=[],
                matched_count=1,
            )

    mod._service = _Service()  # type: ignore[assignment]
    mod.sn_edit.setText("PA2610000010207")
    button.click()
    app.processEvents()
    assert mod.query_button.text() == "查询中…", mod.query_button.text()
    assert not mod.query_button.isEnabled()
    for _ in range(40):
        while host.pending:
            func, args, kwargs = host.pending.pop(0)
            func(*args, **kwargs)
        app.processEvents()
        if not mod._query_busy:
            break
        time.sleep(0.05)
    assert mod.message_label.text() == "设备版本查询成功：匹配 1 台。", mod.message_label.text()
    assert mod.query_button.text() == "查询设备"
    assert mod.query_button.isEnabled()
    _ok("query button stays on screen")


def test_page_builds() -> None:
    """断言云端版本页能挂到标签上，且主窗口会初始化它。"""
    from PySide6.QtWidgets import QApplication, QPushButton, QTabWidget

    from ui.modules.iot_shadow_query import IotShadowQueryModule

    QApplication.instance() or QApplication([])

    class _Host:
        def run_on_ui(self, func, *args, **kwargs):
            return func(*args, **kwargs)

    tabs = QTabWidget()
    IotShadowQueryModule(_Host(), tabs)
    titles = [tabs.tabText(i) for i in range(tabs.count())]
    assert "云端版本" in titles, titles
    button_text = [button.text() for button in tabs.findChildren(QPushButton)]
    assert "打开文件夹" in button_text, button_text
    source = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_init_iot_shadow_module" in source
    _ok("page builds")


def _ok(message: str) -> None:
    print(f"[PASS] {message}")


def main() -> int:
    """运行本文件离线自测。"""
    test_parse_shadow_drops_metadata()
    test_query_splits_hardware_and_software()
    test_missing_csv_and_sn()
    test_shadow_errors()
    test_configured_version_path_and_refresh()
    test_inventory_summary_and_cooldown()
    test_inventory_folder_opens_csv_parent()
    test_query_button_stays_on_screen_and_clicks()
    test_page_builds()
    print("selftest_iot_shadow_query: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
