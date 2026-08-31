# -*- coding: utf-8 -*-
"""离线自测：GitLab Release 自动更新辅助逻辑。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    print(f"[PASS] {name}")


def test_version_compare() -> None:
    from core.auto_update import is_newer_version, normalize_version

    assert normalize_version("v1.2.3") == "1.2.3"
    assert is_newer_version("1.1.0", "1.0.0")
    assert is_newer_version("v1.1.1", "1.1.0")
    assert not is_newer_version("1.0.9", "1.1.0")
    assert not is_newer_version("1.1.0", "1.1.0")
    _ok("version compare")


def test_pick_asset() -> None:
    from core.auto_update import pick_release_asset_url

    release = {
        "assets": {
            "links": [
                {"name": "notes.txt", "url": "http://x/notes.txt"},
                {"name": "other.zip", "url": "http://x/other.zip"},
                {
                    "name": "CNC4TestTool-1.1.0.zip",
                    "url": "http://x/CNC4TestTool-1.1.0.zip",
                },
            ]
        }
    }
    url, name = pick_release_asset_url(release)
    assert name == "CNC4TestTool-1.1.0.zip"
    assert url.endswith(".zip")
    _ok("pick release asset")


def test_encode_and_settings() -> None:
    from core.auto_update import encode_project_id, resolve_update_settings

    assert encode_project_id("dong.tang/cnc4_test_tool") == "dong.tang%2Fcnc4_test_tool"
    assert encode_project_id(42) == "42"
    s = resolve_update_settings(
        config={
            "update": {
                "enabled": True,
                "gitlab_base_url": "http://192.168.1.10",
                "gitlab_project_id": "dong.tang/cnc4_test_tool",
                "gitlab_token": "t",
            }
        }
    )
    assert s["base_url"].startswith("http://192.168.1.10")
    assert s["token"] == "t"
    blank = resolve_update_settings(config={"update": {"gitlab_token": "  "}})
    assert blank["token"] is None
    _ok("encode + settings")


def test_write_apply_script() -> None:
    from core.auto_update import write_apply_script

    z = Path(tempfile.gettempdir()) / "cnc4_dummy_update.zip"
    z.write_bytes(b"PK\x05\x06" + b"\x00" * 18)  # minimal empty zip-ish; script only embeds path
    install = Path(tempfile.gettempdir()) / "cnc4_dummy_install"
    install.mkdir(exist_ok=True)
    ps1 = write_apply_script(zip_path=z, install_dir=install, pid=12345)
    text = ps1.read_text(encoding="utf-8")
    assert "Expand-Archive" in text
    assert "CNC4TestTool.exe" in text
    assert str(install) in text or "cnc4_dummy_install" in text
    ps1.unlink(missing_ok=True)
    _ok("write apply script")


def test_wiring() -> None:
    from config.config import APP_VERSION, GITLAB_BASE_URL, GITLAB_PROJECT_ID

    assert APP_VERSION
    assert "192.168.1.10" in GITLAB_BASE_URL
    assert GITLAB_PROJECT_ID
    main_src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "check_and_prompt_update" in main_src
    mw = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_check_app_update" in mw
    assert "检查更新" in mw
    assert (ROOT / "scripts" / "publish_gitlab_release.ps1").is_file()
    _ok("wiring")


def main() -> int:
    test_version_compare()
    test_pick_asset()
    test_encode_and_settings()
    test_write_apply_script()
    test_wiring()
    print("\nAll auto_update selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
