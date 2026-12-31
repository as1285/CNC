# -*- coding: utf-8 -*-
"""增量打包用的缓存判断，由 ``CNC4TestTool.spec`` 调用。只依赖标准库。

PyInstaller 只要发现一个 .py 变了，就会重新扫描全部第三方库，并整份重拷输出目录。
这里判断哪些步骤可以复用上次的结果；有任何拿不准的情况都返回「不能复用」。
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import sys
import zipfile
from importlib import metadata
from pathlib import Path

# 打进 EXE 的项目代码；scripts、web 不参与打包。
SOURCE_DIRS = ("common", "config", "core", "proto", "ui", "utils")
# PyInstaller 会从这些调用里找动态导入的模块和 DLL。
_DYNAMIC_CALLS = {"import_module", "__import__", "CDLL", "WinDLL", "OleDLL", "PyDLL", "LoadLibrary", "find_library"}


def _file_imports(path: Path) -> list[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_bytes(), str(path))):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            found.add(ast.dump(node))
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in _DYNAMIC_CALLS:
                found.add(ast.dump(node))
    return sorted(found)


def analysis_key(root: Path, spec: Path) -> dict:
    """决定依赖扫描结果的全部输入：spec、Python、已装的包、每个项目文件的 import。"""
    root = Path(root)
    files = [root / "main.py"]
    for name in SOURCE_DIRS:
        files.extend((root / name).rglob("*.py"))
    return {
        "root": str(root),
        "spec": hashlib.sha256(Path(spec).read_bytes()).hexdigest(),
        "nes": (root / "config" / "nes.json").is_file(),
        "python": [sys.version, sys.prefix],
        "packages": sorted({f"{d.metadata['Name']}=={d.version}" for d in metadata.distributions()}),
        "imports": {p.relative_to(root).as_posix(): _file_imports(p) for p in sorted(files)},
    }


def _mark(src: str, work: str):
    """文件指纹。build 目录里的文件每次重新生成，比较内容；其余比较修改时间。"""
    if not os.path.abspath(src).startswith(os.path.abspath(work) + os.sep):
        return os.stat(src).st_mtime_ns
    if zipfile.is_zipfile(src):
        # zip 里带生成时间，只比较成员名和校验值。
        with zipfile.ZipFile(src) as archive:
            return sorted([item.filename, item.CRC] for item in archive.infolist())
    return hashlib.sha256(Path(src).read_bytes()).hexdigest()


def signature(toc, work: str) -> list[list]:
    """文件清单：目标、来源、类型、大小和指纹。来源不存在时只有前三项。"""
    rows = []
    for dest, src, kind in sorted(tuple(entry) for entry in toc):
        row = [dest, src, kind]
        if os.path.isfile(src):
            row += [os.path.getsize(src), _mark(src, work)]
        rows.append(row)
    return rows


def _load(path: str):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _save(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle)


def _third_party(tocs: dict, root: str) -> list:
    """扫描结果里项目源码以外的条目；项目源码允许变化，由 PYZ 重新编译。"""
    own = tuple(os.path.join(os.path.abspath(root), name) for name in (*SOURCE_DIRS, "main.py"))
    return [
        entry
        for toc in tocs.values()
        for entry in toc
        if not (entry[2] in ("PYMODULE", "PYSOURCE") and os.path.abspath(entry[1]).startswith(own))
    ]


def load_analysis(path: str, key: dict, work: str) -> dict | None:
    """上次的扫描结果。输入变了，或第三方文件被改过时返回 None。"""
    data = _load(path)
    if not isinstance(data, dict) or data.get("key") != key:
        return None
    try:
        tocs = {name: [tuple(entry) for entry in toc] for name, toc in data["tocs"].items()}
        current = signature(_third_party(tocs, key["root"]), work)
        # 走一遍 JSON，让元组和列表的写法一致。
        return tocs if json.loads(json.dumps(current)) == data["files"] else None
    except (KeyError, OSError, TypeError, ValueError):
        return None


def save_analysis(path: str, key: dict, tocs: dict, work: str) -> None:
    """保存扫描结果，供下次复用。"""
    _save(path, {"key": key, "tocs": tocs, "files": signature(_third_party(tocs, key["root"]), work)})


def output_is_current(path: str, rows: list, internal_dir: str) -> bool:
    """依赖清单与上次复制时一致，并且输出目录里的文件都在、大小没变。"""
    if _load(path) != json.loads(json.dumps(rows)):
        return False
    try:
        return all(
            len(row) > 3 and os.path.getsize(os.path.join(internal_dir, row[0])) == row[3]
            for row in rows
            if row[2] != "SYMLINK"
        )
    except OSError:
        return False


def save_output(path: str, rows: list) -> None:
    """整份复制成功后记下依赖清单。"""
    _save(path, rows)
