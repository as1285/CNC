# -*- coding: utf-8 -*-
"""自测：推送 OTA 的分组、版本核对和作业文档。不访问 AWS。"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SHA = "a" * 64
BASE = "https://test-platform.worksbase.com/cnc-lab/factory"


def _ok(message: str) -> None:
    print(f"[PASS] {message}")


def _url(name: str) -> str:
    return f"{BASE}/{name}"


def _package(name: str, version: str, filename: str) -> dict:
    return {"package-name": name, "version": version, "url": _url(filename), "sha256": SHA}


def _documents() -> tuple[dict, dict]:
    software = {
        "updates": {
            "download": [
                _package("small-screen", "v1.1.0", "app.tar.gz"),
                _package("forlinx-system", "v1.0.0", "system.img"),
            ]
        }
    }
    firmware_files = [
        _package("main-controller", "1.0.58", "main.hex"),
        _package("vice-controller", "1.0.20", "vice.hex"),
        _package("spindle-end-controller", "1.0.11", "spindle.hex"),
        _package("tool-lib-controller", "1.0.3", "tool.hex"),
        _package("fourth-axis-controller", "1.0.4", "axis.hex"),
        _package("vise-controller", "1.0.5", "vise.hex"),
        _package("handwheel-controller", "1.0.6", "handwheel.bin"),
    ]
    firmware = {"updates": {"latest-version": "1.0.49", "download": firmware_files}}
    history = {
        "1.0.49": {
            "main-controller": "1.0.58",
            "vice-controller": "1.0.20",
            "spindle-end-controller": "1.0.11",
        }
    }
    manifest = {
        "softwareJsonUrl": _url("software.json"),
        "firmwareJsonUrl": _url("firmware.json"),
        "historyVersionJsonUrl": _url("history.json"),
        "extra": "ignore-me",
    }
    documents = {
        "softwareJsonUrl": software,
        "firmwareJsonUrl": firmware,
        "historyVersionJsonUrl": history,
    }
    return manifest, documents


class _Gateway:
    def __init__(self) -> None:
        manifest, documents = _documents()
        self.manifest = manifest
        self.documents = documents
        self.groups = ["cnc-lab/factory", "cnc-lab/older", "other/skip"]
        self.jobs: dict[str, list[dict]] = {}
        self.statuses: dict[tuple[str, str], str] = {}
        self.created: list[dict] = []
        self.fail_create = None

    def list_group_names(self):
        return list(self.groups)

    def read_manifest(self, group):
        if group != "cnc-lab/factory":
            raise ValueError("missing")
        return json.loads(json.dumps(self.manifest))

    def read_url(self, url):
        for key, value in self.documents.items():
            if self.manifest[key] == url:
                return json.loads(json.dumps(value))
        raise ValueError(url)

    def inspect_url(self, url):
        if "missing" in url:
            from core.iot_shadow_query import GatewayError

            raise GatewayError("ReleaseFileReadFailed", "检查安装包失败：HTTP 404")

    def list_active_jobs(self, thing_name):
        return list(self.jobs.get(thing_name, []))

    def job_status(self, job_id, thing_name):
        return self.statuses.get((job_id, thing_name), "SUCCEEDED")

    def create_ota_job(self, job_id, thing_names, document, group):
        if self.fail_create is not None:
            raise self.fail_create
        record = {"job_id": job_id, "thing_names": list(thing_names), "document": document, "group": group}
        self.created.append(record)
        return {"jobId": job_id, "jobArn": f"arn:aws:iot:::job/{job_id}"}


def _service(tmp: Path, gateway: _Gateway | None = None):
    from core.iot_ota_push import OtaConfig, OtaPushService
    from core.iot_shadow_query import ThingRepository

    csv_path = tmp / "iot_things.csv"
    csv_path.write_text("thing_name,sn\nTHING-A,PA001\nTHING-B,PA002\n", encoding="utf-8")
    config = OtaConfig(csv_path=csv_path, release_prefix="cnc-lab/", job_id_prefix="nestpad-manager")
    clock = {"now": 1_000.0}

    def tick() -> float:
        return clock["now"]

    service = OtaPushService(config, ThingRepository(csv_path), gateway or _Gateway(), tmp / "cache.json", tick)
    return service, clock


def test_group_page_slices_long_lists() -> None:
    from core.iot_ota_push import group_page

    groups = [f"cnc-lab/g{index}" for index in range(20)]
    rows, page, total = group_page(groups, 1)
    assert rows == groups[:8], rows
    assert (page, total) == (1, 3)
    rows, page, total = group_page(groups, 9)
    assert page == 3
    assert rows == groups[16:]
    empty, page, total = group_page([], 4)
    assert empty == []
    assert (page, total) == (1, 1)
    _ok("group page")


def test_parse_sns_and_group_name() -> None:
    from core.iot_ota_push import OtaPushError, copy_group_name, parse_sns, validate_group

    assert parse_sns("PA001, PA002，PA001\nPA003") == ["PA001", "PA002", "PA003"]
    try:
        parse_sns("   ")
        raise AssertionError("empty sns should fail")
    except OtaPushError as exc:
        assert "1 至 1000" in exc.message
    validate_group("cnc-lab/factory", "cnc-lab/")
    try:
        validate_group("cnc-lab/../factory", "cnc-lab/")
        raise AssertionError("parent segment should fail")
    except ValueError:
        pass
    assert copy_group_name("cnc-lab/factory", "cnc-lab/") == "factory"
    _ok("parse sns")


def test_release_versions_and_mismatch() -> None:
    from core.iot_ota_push import build_release, version_sections

    manifest, documents = _documents()
    release = build_release("cnc-lab/factory", manifest, documents)
    assert release.versions["firmwareVersion"] == "1.0.49"
    assert release.versions["small-screen"] == "v1.1.0"
    assert len(release.revision) == 64
    assert "extra" not in release.manifest
    titles = [section["title"] for section in version_sections(release.versions)]
    assert titles == ["软件", "固件", "配件"]
    documents["historyVersionJsonUrl"]["1.0.49"]["main-controller"] = "9.9.9"
    try:
        build_release("cnc-lab/factory", manifest, documents)
        raise AssertionError("history mismatch should fail")
    except ValueError as exc:
        assert "三合一" in str(exc)
    _ok("release versions")


def test_groups_cache_and_cooldown() -> None:
    with tempfile.TemporaryDirectory() as directory:
        service, clock = _service(Path(directory))
        first = service.list_groups(False)
        assert first["groups"] == ["cnc-lab/older", "cnc-lab/factory"]
        assert first["cached"] is False
        assert first["remaining_seconds"] == 60
        second = service.list_groups(False)
        assert second["cached"] is True
        try:
            service.list_groups(True)
            raise AssertionError("refresh should cool down")
        except Exception as exc:
            assert getattr(exc, "remaining_seconds", 0) == 60
        clock["now"] += 60
        refreshed = service.list_groups(True)
        assert refreshed["cached"] is False
    _ok("group cooldown")


def test_preflight_and_push_document() -> None:
    from core.iot_ota_push import OtaPushError

    with tempfile.TemporaryDirectory() as directory:
        service, _clock = _service(Path(directory))
        release = service.get_release("cnc-lab/factory", False)
        try:
            service.preflight(["PA001", "PA404"], "cnc-lab/factory", release.revision)
            raise AssertionError("missing sn should stop the batch")
        except OtaPushError as exc:
            assert exc.code == "SnNotFound"
            assert exc.details["sns"] == ["PA404"]
        checked = service.preflight(["PA002", "PA001"], "cnc-lab/factory", release.revision)
        assert [item["thing_name"] for item in checked.things] == ["THING-B", "THING-A"]
        service.gateway.jobs["THING-A"] = [{"job_id": "old-job", "status": "IN_PROGRESS"}]
        try:
            service.preflight(["PA001"], "cnc-lab/factory", release.revision)
            raise AssertionError("active job should block")
        except OtaPushError as exc:
            assert exc.code == "DevicesUnavailable"
            assert "正在进行中" in __import__("core.iot_ota_push", fromlist=["explain_error"]).explain_error(exc)
        service.gateway.jobs.clear()
        result = service.push(
            ["PA001", "PA002"],
            "cnc-lab/factory",
            release.revision,
            ["THING-A", "THING-B"],
            now=datetime(2026, 11, 4, 11, 50, 0),
        )
        assert result.job_id == "nestpad-manager-2026-11-04-11-50-00"
        created = service.gateway.created[-1]
        assert created["document"] == {
            "softwareJsonUrl": service.gateway.manifest["softwareJsonUrl"],
            "firmwareJsonUrl": service.gateway.manifest["firmwareJsonUrl"],
            "historyVersionJsonUrl": service.gateway.manifest["historyVersionJsonUrl"],
        }
        assert created["thing_names"] == ["THING-A", "THING-B"]
        try:
            service.push(["PA001"], "cnc-lab/factory", release.revision, ["THING-B"], now=datetime(2026, 11, 4, 11, 50, 1))
            raise AssertionError("changed targets should not create a job")
        except OtaPushError as exc:
            assert exc.code == "TargetsChanged"
            assert len(service.gateway.created) == 1
    _ok("preflight and push")


def test_uncertain_create_keeps_device_blocked() -> None:
    from core.iot_shadow_query import GatewayError
    from core.iot_ota_push import OtaPushError

    with tempfile.TemporaryDirectory() as directory:
        service, _clock = _service(Path(directory))
        release = service.get_release("cnc-lab/factory", False)
        service.gateway.fail_create = GatewayError("ReadTimeoutError", "timed out")
        try:
            service.push(["PA001"], "cnc-lab/factory", release.revision, ["THING-A"], now=datetime(2026, 11, 4, 12, 0, 0))
            raise AssertionError("timeout should be uncertain")
        except OtaPushError as exc:
            assert exc.code == "JobCreationUncertain"
        service.gateway.fail_create = None
        service.gateway.statuses[("nestpad-manager-2026-11-04-12-00-00", "THING-A")] = "PENDING_VISIBILITY"
        try:
            service.preflight(["PA001"], "cnc-lab/factory", release.revision)
            raise AssertionError("unconfirmed job should block the device")
        except OtaPushError as exc:
            assert exc.code == "DevicesUnavailable"
    _ok("uncertain create")


def test_page_builds() -> None:
    from PySide6.QtWidgets import QApplication, QPushButton, QTabWidget

    from ui.modules.iot_ota_push import IotOtaPushModule

    QApplication.instance() or QApplication([])

    class _Host:
        def run_on_ui(self, func, *args, **kwargs):
            return func(*args, **kwargs)

    tabs = QTabWidget()
    module = IotOtaPushModule(_Host(), tabs)
    titles = [tabs.tabText(index) for index in range(tabs.count())]
    assert "推送 OTA" in titles, titles
    labels = [button.text() for button in tabs.findChildren(QPushButton)]
    assert "检查设备" in labels, labels
    assert "推送 OTA" in labels, labels
    assert "刷新分组" in labels, labels
    assert "上一页" in labels and "下一页" in labels, labels
    module._groups = [f"cnc-lab/g{index}" for index in range(20)]
    module._show_page(2)
    assert module.page_label.text().startswith("第 2 / 3 页"), module.page_label.text()
    shown = [module.group_list.item(row).text() for row in range(module.group_list.count())]
    assert shown[0] == "cnc-lab/g8", shown
    assert module.next_button.isEnabled() is True
    module._show_page(3)
    assert module.next_button.isEnabled() is False
    assert module.push_button.isEnabled() is False
    source = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_init_iot_ota_push_module" in source
    assert "self.iot_ota_push_module.start_when_opened()" in source
    assert "schedule_ui(5000" not in source
    _ok("page builds")


def main() -> int:
    test_group_page_slices_long_lists()
    test_parse_sns_and_group_name()
    test_release_versions_and_mismatch()
    test_groups_cache_and_cooldown()
    test_preflight_and_push_document()
    test_uncertain_create_keeps_device_blocked()
    test_page_builds()
    print("selftest_iot_ota_push: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
