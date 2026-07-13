"""从公开仓库拉取真实 G-code 样例，并生成 manifest（供控制台「加载样例」使用）。"""
from __future__ import annotations

import json
import re
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.gcode_third_party import analyze_gcode_text
SAMPLE_DIR = ROOT / "samples" / "gcode"

# 远程样例（Grbl / PCB 等开源仓库）
REMOTE_SOURCES = [
    {
        "url": "https://raw.githubusercontent.com/grbl/grbl-sim/master/test.nc",
        "filename": "grbl-sim-test.nc",
        "title": "grbl-sim 主轴变速测试(英制)",
        "note": "G20 英寸，解析坐标约 X0–20 Y0–25；小行程机请用 grbl-sim-test-mm.gcode",
    },
    {
        "url": "https://raw.githubusercontent.com/seiyable/pcb-gcode-examples/master/pcb-gcode-examples/circle.top.etch.tap",
        "filename": "pcb-circle-top-etch.tap",
        "title": "PCB 圆环蚀刻(英制 Eagle)",
        "note": "G20，约 1.35×1.15 inch；可用 pcb-circle-top-etch-mm.gcode",
    },
]


def _download(url: str, dest: Path) -> bool:
    """下载远程样例文件到指定路径并返回是否成功。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(url, timeout=45, context=ctx) as resp:
            dest.write_bytes(resp.read())
        return True
    except (urllib.error.URLError, OSError, ssl.SSLError) as e:
        print(f"  跳过下载 {dest.name}: {e}")
        return False


def _inch_tap_to_mm_gcode(src: Path, dest: Path) -> None:
    """将 pcbgcode 英制 .tap 转为 G21 mm（坐标 ×25.4）。"""
    text = src.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"^G20\s*$", "G21", text, flags=re.MULTILINE)
    text = re.sub(r"\(Unit of measure: inch\)", "(Unit of measure: mm, converted)", text)
    text = re.sub(r"\(Inch Mode\)", "(Millimeter Mode)", text)

    def _scale(m: re.Match) -> str:
        """将匹配到的英寸坐标值换算为毫米坐标文本。"""
        letter, val = m.group(1), float(m.group(2))
        return f"{letter}{val * 25.4:.4f}"

    text = re.sub(
        r"([XYZ])(-?\d+(?:\.\d+)?)",
        _scale,
        text,
    )
    dest.write_text(text, encoding="utf-8")


def _bounds_summary(path: Path) -> dict:
    """读取 G-code 文件并返回行数与 XYZ 范围摘要。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        a = analyze_gcode_text(text)
        xyz = a.get("xyz_bounds") or {}
        return {
            "lines": a.get("total_lines", 0),
            "x": xyz.get("x"),
            "y": xyz.get("y"),
            "z": xyz.get("z"),
        }
    except Exception:
        return {"lines": 0, "x": None, "y": None, "z": None}


def _fmt_bounds(b: dict) -> str:
    """将 XYZ 范围摘要格式化为界面展示文本。"""
    parts = []
    for axis in "xyz":
        pair = b.get(axis)
        if pair and pair[0] is not None:
            parts.append(f"{axis.upper()} {pair[0]}~{pair[1]}")
    return " | ".join(parts) if parts else "—"


def build_manifest() -> list[dict]:
    """扫描样例目录并生成 manifest 条目列表。"""
    entries: list[dict] = []
    if not SAMPLE_DIR.is_dir():
        return entries
    for path in sorted(SAMPLE_DIR.iterdir()):
        if path.suffix.lower() not in (".gcode", ".nc", ".tap"):
            continue
        b = _bounds_summary(path)
        entries.append(
            {
                "file": path.name,
                "title": path.stem,
                "bounds": _fmt_bounds(b),
                "lines": b.get("lines", 0),
            }
        )
    return entries


def main() -> None:
    """下载远程样例、生成毫米版本并写入 manifest。"""
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    print(f"样例目录: {SAMPLE_DIR}")

    for item in REMOTE_SOURCES:
        dest = SAMPLE_DIR / item["filename"]
        print(f"下载 {item['filename']} …")
        _download(item["url"], dest)

    inch_pcb = SAMPLE_DIR / "pcb-circle-top-etch.tap"
    mm_pcb = SAMPLE_DIR / "pcb-circle-top-etch-mm.gcode"
    if inch_pcb.is_file():
        print("转换 pcb-circle-top-etch-mm.gcode …")
        _inch_tap_to_mm_gcode(inch_pcb, mm_pcb)

    manifest = build_manifest()
    manifest_path = SAMPLE_DIR / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"已写入 {len(manifest)} 条样例到 {manifest_path}")
    for m in manifest:
        print(f"  - {m['file']}: {m['bounds']} ({m['lines']} 行)")


if __name__ == "__main__":
    main()
