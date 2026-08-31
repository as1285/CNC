# -*- coding: utf-8 -*-
"""自测：APP_VERSION patch 递增脚本。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.bump_app_version import (
    bump_config_file,
    bump_patch_version,
    read_app_version,
    replace_app_version,
)


def main() -> int:
    assert bump_patch_version("1.1.0") == "1.1.1"
    assert bump_patch_version("v2.0.9") == "2.0.10"
    assert bump_patch_version("1.0") == "1.0.1"

    sample = 'APP_VERSION = "1.2.3"\n'
    assert read_app_version(sample) == "1.2.3"
    assert replace_app_version(sample, "1.2.4") == 'APP_VERSION = "1.2.4"\n'

    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "config.py"
        cfg.write_text('APP_VERSION = "9.9.0"\n', encoding="utf-8")
        old, new = bump_config_file(cfg)
        assert old == "9.9.0" and new == "9.9.1"
        assert read_app_version(cfg.read_text(encoding="utf-8")) == "9.9.1"

    build_src = (ROOT / "build_exe.ps1").read_text(encoding="utf-8")
    assert "bump_app_version.py" in build_src
    assert "publish_gitlab_release.ps1" in build_src
    print("selftest_bump_app_version: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
