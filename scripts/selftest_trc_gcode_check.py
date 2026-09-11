# -*- coding: utf-8 -*-
"""离线自测：刀具半径补偿（TRC）G 代码语法校验与用例目录。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.trc_gcode_check import (
    iter_syntax_selftest_cases,
    trc_test_catalog,
    validate_trc_gcode,
)


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_catalog_coverage() -> None:
    """断言用例目录覆盖文档要求的类别与错误码。"""
    cases = trc_test_catalog()
    ids = {c.id for c in cases}
    assert "SYN-10" in ids and "SYN-16" in ids
    cats = {c.category for c in cases}
    for need in ("语法", "磨损参数", "外侧错误码", "核错误码", "几何"):
        assert need in cats, need
    fw = {c.firmware_err for c in cases if c.firmware_err is not None}
    for code in (0, 2001, 2002, 3001, 3110, 3111, 3112, 3210, 3211, 3301, 3302):
        assert code in fw, f"missing firmware_err {code}"
    _ok(f"catalog coverage ({len(cases)} cases)")


def test_syntax_cases() -> None:
    """逐条跑可自动执行的语法用例。"""
    n = 0
    for case in iter_syntax_selftest_cases():
        n += 1
        assert case.gcode is not None and case.expect_ok is not None
        r = validate_trc_gcode(case.gcode)
        codes = {i.code for i in r.issues}
        if case.expect_ok:
            assert r.ok, f"{case.id} expected OK, got {r.error_strings()}"
        else:
            assert not r.ok, f"{case.id} expected FAIL"
            for need in case.expect_codes:
                assert need in codes, f"{case.id} missing {need}, got {codes}"
        print(f"  [{case.id}] {'OK' if case.expect_ok else 'FAIL@' + ','.join(case.expect_codes)}")
    assert n >= 10
    _ok(f"syntax cases ({n})")


def test_validate_gcode_text_includes_trc() -> None:
    """控制台「校验GCODE」应带上 TRC 规则。"""
    from utils.gcode_third_party import validate_gcode_text

    bad = "G17\nG0 X0 Y0\nG41 D1\nG2 X10 Y0 I5 J0\n"
    r = validate_gcode_text(bad)
    assert not r.ok
    assert any("TRC_FIRST_MOTION_ARC" in e or "圆弧" in e for e in r.errors), r.errors
    good = "G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0\nG40 X30 Y0\n"
    r2 = validate_gcode_text(good)
    assert r2.ok, r2.errors
    _ok("validate_gcode_text includes TRC")


def test_wear_param_ids_in_machine_table() -> None:
    """$246–$250 为 1–5 号刀半径/磨损补偿参数。"""
    from core.machine_param_settings import MACHINE_PARAM_DOLLAR_DESC

    for i, p in enumerate(range(246, 251), start=1):
        desc = MACHINE_PARAM_DOLLAR_DESC.get(p, "")
        assert str(i) in desc or "刀" in desc, (p, desc)
        assert "半径" in desc or "补偿" in desc, (p, desc)
    _ok("$246-$250 wear/radius params")


def main() -> None:
    """跑全部 TRC 自测。"""
    test_catalog_coverage()
    test_syntax_cases()
    test_validate_gcode_text_includes_trc()
    test_wear_param_ids_in_machine_table()
    print("\nAll TRC gcode check selftests passed.")


if __name__ == "__main__":
    raise SystemExit(main())
