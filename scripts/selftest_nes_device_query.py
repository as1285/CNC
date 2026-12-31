# -*- coding: utf-8 -*-
"""自测：NES 设备列表、SN 匹配、登录失效重登和 NES 版本页。不访问网络。"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ITEMS = [
    {
        "device_id": "PA2612000B11270", "sn": "PA2612000B11270", "online": False, "enabled": True,
        "activated_at": "2026-12-29T06:44:00Z", "created_at": "2026-12-28T02:26:00Z",
        "last_seen_at": "2026-12-30T13:51:02.123456789Z",
        "module_versions": {"main-controller": "1.1.69", "vise-controller": "1.0.7", "new-board": "9.1"},
        "modules_present": {"main-controller": True, "vise-controller": False},
    },
    {
        "device_id": "PA2610000010249", "sn": "PA2610000010249", "online": True, "enabled": True,
        "activated_at": "2026-12-23T02:35:00Z", "module_versions": {"main-controller": "1.0.69"},
        "modules_present": {"main-controller": True},
    },
    {"device_id": "PA2610000010011", "sn": "PA2610000010011", "enabled": True, "module_versions": None, "modules_present": None},
    {"device_id": "PA2610000010306", "sn": "PA2610000010306", "enabled": False},
]


def _ok(name: str) -> None:
    print(f"  [OK] {name}")


class _Server:
    """内存里的 NES 接口。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.valid = ""
        self.logins = 0

    def __call__(self, method, url, body, token):
        path = url.split("/api/nes", 1)[1]
        self.calls.append((method, path))
        if path == "/admin/ota/login":
            if body != {"username": "u", "password": "p"}:
                return 401, {"code": "00003", "message": "用户名或密码错误", "data": {}}
            self.logins += 1
            self.valid = f"t{self.logins}"
            return 200, {"code": "0", "data": {"access_token": self.valid}}
        if token != self.valid:
            return 401, {"code": "00008", "message": "invalid token", "data": {}}
        return 200, {"code": 0, "data": {"items": ITEMS}}


def test_parse_and_match() -> None:
    from core.nes_device_query import local_time, match_sns, module_columns, parse_device, parse_sns

    sns = parse_sns(" pa2612000b11270\t2610000010249,2610000011270；PA2612000B11270\n\n999 2612000B11270")
    assert sns == ["PA2612000B11270", "2610000010249", "2610000011270", "999", "2612000B11270"], sns
    devices = [parse_device(item) for item in ITEMS]
    matches = match_sns(sns, devices)
    # 同一台设备补 PA 前后各写一次时只出一行。
    assert [m.device.sn if m.device else None for m in matches] == ["PA2612000B11270", "PA2610000010249", None, None]
    assert matches[2].similar == ("PA2612000B11270",) and matches[3].similar == ()
    first = devices[0]
    assert first.version_text("vise-controller") == "1.0.7（未接）"
    assert first.version_text("main-controller") == "1.1.69" and first.version_text("io-box") == ""
    assert module_columns(devices)[-1] == ("new-board", "new-board")
    assert [d.status for d in devices] == ["离线", "在线", "未激活", "已停用"]
    assert local_time("2026-12-30T13:51:02.123456789Z") == local_time("2026-12-30T21:51:02+08:00")
    assert local_time(None) == "" and local_time("bad") == "bad"
    _ok("parse and match")


def test_default_account() -> None:
    from core.nes_device_query import load_default_account

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "nes.json"
        assert load_default_account(path) == ("", "")
        path.write_text("[1]", encoding="utf-8")
        assert load_default_account(path) == ("", "")
        # 记事本和 PowerShell 可能写入 BOM。
        path.write_text('{"username": "a", "password": "b"}', encoding="utf-8-sig")
        assert load_default_account(path) == ("a", "b")
    _ok("default account")


def test_client() -> None:
    from core.nes_device_query import NesAuthError, NesClient, NesError

    server = _Server()
    client = NesClient("u", "p", transport=server)
    assert len(client.list_devices()) == 4 and len(client.list_devices()) == 4
    assert server.logins == 1, "令牌有效时不应重复登录"
    server.valid = "expired"
    assert len(client.list_devices()) == 4 and server.logins == 2
    assert set(server.calls) == {("POST", "/admin/ota/login"), ("GET", "/admin/ota/devices")}, "只允许登录和读取"
    try:
        NesClient("u", "bad", transport=server).list_devices()
    except NesAuthError as exc:
        assert "密码" in str(exc)
    else:
        raise AssertionError("wrong password should fail")
    for reply in ((502, None), (200, {"code": "1", "message": "x"}), (200, {"code": "0", "data": {"access_token": ""}})):
        try:
            NesClient("u", "p", transport=lambda *args, reply=reply: reply).list_devices()
        except NesError:
            continue
        raise AssertionError(reply)
    _ok("client login and errors")


def test_page() -> None:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QTabWidget

    from core.nes_device_query import NesClient, write_csv
    from ui.modules.nes_device_query import NesDeviceQueryModule

    app = QApplication.instance() or QApplication([])
    server = _Server()
    queue: list = []

    class _Host:
        def run_on_ui(self, func, *args, **kwargs):
            queue.append(func)

    def wait() -> None:
        deadline = time.monotonic() + 5
        while not queue:
            assert time.monotonic() < deadline, "query timed out"
            time.sleep(0.01)
        queue.pop(0)()

    with tempfile.TemporaryDirectory() as folder:
        settings = QSettings(str(Path(folder) / "s.ini"), QSettings.Format.IniFormat)
        tabs = QTabWidget()
        page = NesDeviceQueryModule(
            _Host(), tabs, settings=settings, client_factory=lambda u, p: NesClient(u, p, transport=server), account=("", "")
        )
        assert tabs.tabText(0) == "NES 版本" and not server.calls, "打开页面不应联网"
        page.query_all()
        assert "账号" in page.message_label.text() and not server.calls
        page.user_edit.setText("u")
        page.password_edit.setText("p")
        page.query_all()
        assert not page.all_button.isEnabled()
        wait()
        assert page.all_button.isEnabled() and page.table.rowCount() == 4
        assert "已入库 4 台：在线 1，离线 1，未激活 1，已停用 1" in page.message_label.text(), page.message_label.text()
        assert settings.value("username") == "u" and settings.value("password") is None, "默认不保存密码"

        page.version_edit.setText("1.1.69")
        page.copy_sns()
        assert app.clipboard().text() == "PA2612000B11270"
        page.version_edit.setText("")
        page.sn_edit.setPlainText("2612000B11270\n2610000011270")
        page.remember_check.setChecked(True)
        page.query()
        wait()
        assert page.table.rowCount() == 2 and "未入库 1 个" in page.message_label.text()
        assert "相近：PA2612000B11270" in page.table.item(1, 1).text()
        assert settings.value("password") == "p"
        page.remember_check.setChecked(False)
        assert settings.value("password") is None
        target = Path(folder) / "out.csv"
        write_csv(target, page._header(), page._visible_rows())
        assert target.read_text(encoding="utf-8-sig").splitlines()[0].startswith("SN,状态,主控")

        page.password_edit.setText("bad")
        page.query()
        wait()
        assert "登录失败" in page.message_label.text() and page.table.rowCount() == 0, "失败后不应留着旧结果"

        # 默认账号自动填好；本机保存过别的账号时，不能配上默认密码。
        empty = QSettings(str(Path(folder) / "empty.ini"), QSettings.Format.IniFormat)
        filled = NesDeviceQueryModule(_Host(), tabs, settings=empty, account=("admin", "pw"))
        assert (filled.user_edit.text(), filled.password_edit.text()) == ("admin", "pw")
        assert not filled.remember_check.isChecked()
        other = NesDeviceQueryModule(_Host(), tabs, settings=settings, account=("admin", "pw"))
        assert (other.user_edit.text(), other.password_edit.text()) == ("u", "")
        del empty
        settings.sync()
        del settings
    source = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert source.count("_init_nes_device_query_module") == 2
    _ok("page")


def main() -> int:
    test_parse_and_match()
    test_default_account()
    test_client()
    test_page()
    print("selftest_nes_device_query: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
