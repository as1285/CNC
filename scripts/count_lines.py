"""Count lines of code in the project."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXCLUDE_DIRS = {
    "auto_test3_app",
    "qfluentwidgets",
    "build",
    "dist",
    "__pycache__",
    ".git",
    "hex",
    "logs",
    "image",
    "log",
}

CODE_EXTS = {".py", ".json", ".md", ".txt", ".bat", ".sh"}
PY_ONLY = False


def count_file(path: Path) -> tuple[int, int, int]:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    blank = sum(1 for ln in lines if not ln.strip())
    code = sum(1 for ln in lines if ln.strip() and not ln.strip().startswith("#"))
    return len(lines), code, blank


def should_skip(path: Path) -> bool:
    return any(part in EXCLUDE_DIRS for part in path.parts)


def area_of(rel: Path) -> str:
    if len(rel.parts) == 1:
        return "(root)"
    top = rel.parts[0]
    if top == "auto_test" and len(rel.parts) > 1:
        return f"auto_test/{rel.parts[1]}"
    return top


def collect(files: list[Path]) -> None:
    by_area: dict[str, list[int]] = {}
    rows: list[tuple[int, int, int, Path]] = []

    for p in files:
        if not p.exists() or should_skip(p):
            continue
        if PY_ONLY:
            if p.suffix != ".py":
                continue
        elif p.suffix not in CODE_EXTS:
            continue
        total, code, blank = count_file(p)
        rel = p.relative_to(ROOT)
        rows.append((code, total, blank, rel))
        a = area_of(rel)
        bucket = by_area.setdefault(a, [0, 0, 0, 0])
        bucket[0] += 1
        bucket[1] += total
        bucket[2] += code
        bucket[3] += blank

    print(f"{'area':<24} {'files':>5} {'lines':>8} {'code':>8} {'blank':>8}")
    print("-" * 58)
    gt = [0, 0, 0, 0]
    for area in sorted(by_area, key=lambda k: -by_area[k][2]):
        f, t, c, b = by_area[area]
        gt = [gt[i] + v for i, v in enumerate([f, t, c, b])]
        print(f"{area:<24} {f:>5} {t:>8} {c:>8} {b:>8}")
    print("-" * 58)
    print(f"{'TOTAL':<24} {gt[0]:>5} {gt[1]:>8} {gt[2]:>8} {gt[3]:>8}")

    print("\nTop 15 by code lines:")
    for code, total, blank, rel in sorted(rows, key=lambda x: -x[0])[:15]:
        print(f"  {code:>6}  {rel}")


def main() -> None:
    global PY_ONLY
    mode = sys.argv[1] if len(sys.argv) > 1 else "project"
    PY_ONLY = mode.endswith("-py") or mode == "py"

    if mode.startswith("git"):
        import subprocess

        out = subprocess.check_output(
            ["git", "ls-files"], cwd=ROOT, text=True, encoding="utf-8"
        )
        files = [ROOT / line.strip().replace("/", "\\") for line in out.splitlines() if line.strip()]
        label = "Git tracked Python" if PY_ONLY else "Git tracked files"
        print(f"=== {label} ===\n")
    else:
        files = [p for p in ROOT.rglob("*") if p.is_file()]
        label = "Project Python (excl. legacy dirs)" if PY_ONLY else "Project files (excl. legacy dirs)"
        print(f"=== {label} ===\n")

    collect(files)


if __name__ == "__main__":
    main()
