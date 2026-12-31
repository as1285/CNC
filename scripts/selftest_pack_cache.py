# -*- coding: utf-8 -*-
"""自测：增量打包什么时候能复用上次结果，什么时候必须重新扫描或重新复制。"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pack_cache as pc


def _touch(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    later = time.time() + 10
    os.utime(path, (later, later))


def test_analysis_cache(folder: Path) -> None:
    work = folder / "build"
    lib = folder / "site" / "lib.py"
    for path in (work, lib.parent, folder / "core", folder / "config"):
        path.mkdir()
    main, module, spec = folder / "main.py", folder / "core" / "a.py", folder / "x.spec"
    main.write_text("import os\n", encoding="utf-8")
    module.write_text("import json\nX = 1\n", encoding="utf-8")
    spec.write_text("1", encoding="utf-8")
    lib.write_text("1", encoding="utf-8")
    cache = str(work / "a.json")
    tocs = {
        "scripts": [("main", str(main), "PYSOURCE")],
        "pure": [("core.a", str(module), "PYMODULE"), ("lib", str(lib), "PYMODULE")],
        "binaries": [],
        "datas": [],
    }

    def load():
        return pc.load_analysis(cache, pc.analysis_key(folder, spec), str(work))

    def save():
        pc.save_analysis(cache, pc.analysis_key(folder, spec), tocs, str(work))

    assert load() is None, "没有缓存"
    save()
    assert load() == tocs
    _touch(module, "import json\nX = 2\n")
    assert load() == tocs, "只改代码应复用"
    for change in (
        lambda: _touch(module, "import json\ndef f():\n    import csv\n"),
        lambda: _touch(module, "import importlib\nimportlib.import_module('csv')\n"),
        lambda: _touch(folder / "core" / "new.py", ""),
        lambda: _touch(spec, "2"),
        lambda: _touch(folder / "config" / "nes.json", "{}"),
        lambda: _touch(lib, "2"),
        lambda: Path(cache).write_text("{broken", encoding="utf-8"),
        lambda: lib.unlink(),
    ):
        save()
        assert load() == tocs
        change()
        assert load() is None, "输入变了必须重新扫描"
    print("  [OK] analysis cache")


def test_output_check(folder: Path) -> None:
    work, out = folder / "w", folder / "out"
    work.mkdir()
    out.mkdir()
    base, dll = work / "base.zip", folder / "a.dll"
    stamp = str(work / "s.json")

    def make_zip(year: int, text: str) -> None:
        with zipfile.ZipFile(base, "w") as archive:
            archive.writestr(zipfile.ZipInfo("m.pyc", (year, 1, 1, 0, 0, 0)), text)

    def current() -> bool:
        rows = pc.signature([("base.zip", str(base), "DATA"), ("a.dll", str(dll), "BINARY")], str(work))
        return pc.output_is_current(stamp, rows, str(out))

    make_zip(2020, "one")
    dll.write_text("dll", encoding="utf-8")
    assert not current()
    pc.save_output(stamp, pc.signature([("base.zip", str(base), "DATA"), ("a.dll", str(dll), "BINARY")], str(work)))
    assert not current(), "输出目录缺文件"
    (out / "base.zip").write_bytes(base.read_bytes())
    (out / "a.dll").write_text("dll", encoding="utf-8")
    assert current()
    make_zip(2021, "one")
    assert current(), "只有 zip 时间戳变了不算变化"
    make_zip(2021, "two")
    assert not current()
    make_zip(2021, "one")
    _touch(dll, "new")
    assert not current()
    print("  [OK] output check")


def main() -> int:
    for test in (test_analysis_cache, test_output_check):
        with tempfile.TemporaryDirectory() as folder:
            test(Path(folder).resolve())
    print("selftest_pack_cache: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
