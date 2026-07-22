"""离线自测：G 指令用例覆盖截图模态组清单。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from auto_test.gcode_cmd_cases import (
    ALL_CODES_FROM_SPEC,
    MODAL_GROUPS,
    build_cases,
    codes_covered,
    filter_cases,
    safe_batch_cases,
)


def test_covers_all_spec_codes() -> None:
    cases = build_cases(step_mm=2.0, feed=800.0)
    covered = codes_covered(cases)
    missing = [c for c in ALL_CODES_FROM_SPEC if c not in covered]
    assert not missing, f"missing codes: {missing}"
    print(f"[PASS] covers all {len(ALL_CODES_FROM_SPEC)} spec codes")


def test_modal_groups_present() -> None:
    cases = build_cases()
    groups = {c.group for c in cases}
    missing = [g for g in MODAL_GROUPS if g not in groups]
    assert not missing, missing
    print(f"[PASS] all {len(MODAL_GROUPS)} modal groups present")


def test_dangerous_markers() -> None:
    cases = build_cases()
    by_code = {c.code: c for c in cases}
    for code in ("G38.2", "G38.3", "G38.4", "G38.5", "G20", "G28", "G30", "G92", "G10"):
        assert by_code[code].risk == "dangerous", code
    for code in ("G81", "G82", "G83", "G98", "G99"):
        assert by_code[code].expect == "allow_error", code
        assert by_code[code].risk in ("caution", "dangerous"), code
    print("[PASS] dangerous/unsupported markers")


def test_safe_batch_excludes_danger() -> None:
    cases = build_cases()
    safe = safe_batch_cases(cases)
    bad = [
        c
        for c in safe
        if c.code.startswith("G38")
        or c.code in ("G20", "G28", "G28.1", "G30", "G30.1", "G92", "G10")
    ]
    assert not bad, [c.code for c in bad]
    assert all(c.risk == "safe" for c in safe)
    filtered = filter_cases(cases, allow_caution=False, allow_dangerous=False)
    assert {c.id for c in filtered} == {c.id for c in safe}
    print(f"[PASS] safe batch has {len(safe)} cases, no probe/G28/G20")


def test_effective_safe_and_no_modal_conflict() -> None:
    from auto_test.gcode_cmd_cases import (
        effective_safe_cases,
        validate_cases_no_modal_conflict,
    )

    cases = build_cases()
    eff = effective_safe_cases(cases)
    assert eff, "expected some effective safe cases"
    assert all(c.effective and c.risk == "safe" for c in eff)
    assert all(c.code not in ("G81", "G82", "G83", "G98", "G99") for c in eff)
    bad = validate_cases_no_modal_conflict(cases)
    assert not bad, bad
    print(f"[PASS] effective safe={len(eff)}, no modal conflicts")


def test_case_lines_nonempty() -> None:
    for c in build_cases(step_mm=1.5, feed=500):
        assert c.lines, c.id
        assert c.code in c.lines[0] or any(c.code in ln for ln in c.lines) or c.code in (
            "G90",
            "G91",
        ), (c.id, c.lines)
    print("[PASS] case lines non-empty")


def test_ui_module_import() -> None:
    from ui.modules.gcode_cmd_test import GCodeCmdTestModule

    assert GCodeCmdTestModule is not None
    src = Path(sys.modules["ui.modules.gcode_cmd_test"].__file__).read_text(
        encoding="utf-8"
    )
    assert "发送全部安全项" in src
    assert "发送全部有效项" in src
    assert "允许「危险」指令" in src
    mw = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "_init_gcode_cmd_test_module" in mw
    assert "G指令测试" in mw
    print("[PASS] UI module + main_window wiring")


def main() -> int:
    failed = 0
    for fn in (
        test_covers_all_spec_codes,
        test_modal_groups_present,
        test_dangerous_markers,
        test_safe_batch_excludes_danger,
        test_effective_safe_and_no_modal_conflict,
        test_case_lines_nonempty,
        test_ui_module_import,
    ):
        try:
            fn()
        except Exception as exc:
            failed += 1
            print(f"[FAIL] {fn.__name__}: {exc}")
    if failed:
        print(f"\nSELFTEST FAILED: {failed} case(s)")
        return 1
    print("\nSELFTEST ALL PASSED")
    return 0


if __name__ == "__main__":
    os._exit(main())
