# -*- coding: utf-8 -*-
"""打包前自动递增 ``config/config.py`` 的 ``APP_VERSION``（patch +1）。"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "config.py"
_VERSION_RE = re.compile(
    r'^(?P<prefix>APP_VERSION\s*=\s*["\'])(?P<ver>[^"\']+)(?P<suffix>["\'])',
    re.MULTILINE,
)


def parse_version(ver: str) -> tuple[int, int, int]:
    """把 ``x.y.z`` 解析为三元组；非法段当 0。"""
    parts = ver.strip().lstrip("vV").split(".")
    nums: list[int] = []
    for chunk in parts[:3]:
        digits = "".join(c for c in chunk if c.isdigit())
        nums.append(int(digits) if digits else 0)
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def bump_patch_version(ver: str) -> str:
    """patch 位 +1，如 ``1.1.0`` → ``1.1.1``。"""
    major, minor, patch = parse_version(ver)
    return f"{major}.{minor}.{patch + 1}"


def read_app_version(text: str) -> str:
    m = _VERSION_RE.search(text)
    if not m:
        raise ValueError("APP_VERSION not found in config")
    return m.group("ver")


def replace_app_version(text: str, new_ver: str) -> str:
    if not _VERSION_RE.search(text):
        raise ValueError("APP_VERSION not found in config")
    return _VERSION_RE.sub(rf"\g<prefix>{new_ver}\g<suffix>", text, count=1)


def bump_config_file(path: Path | None = None) -> tuple[str, str]:
    """写入新版本；返回 ``(old, new)``。"""
    cfg = path or DEFAULT_CONFIG
    text = cfg.read_text(encoding="utf-8")
    old = read_app_version(text)
    new = bump_patch_version(old)
    if new == old:
        raise ValueError(f"version unchanged: {old}")
    cfg.write_text(replace_app_version(text, new), encoding="utf-8")
    return old, new


def main() -> int:
    parser = argparse.ArgumentParser(description="Bump APP_VERSION patch in config/config.py")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="config.py path")
    parser.add_argument("--dry-run", action="store_true", help="print only, do not write")
    args = parser.parse_args()
    text = args.config.read_text(encoding="utf-8")
    old = read_app_version(text)
    new = bump_patch_version(old)
    if args.dry_run:
        print(f"{old} -> {new}")
        return 0
    args.config.write_text(replace_app_version(text, new), encoding="utf-8")
    print(new)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
