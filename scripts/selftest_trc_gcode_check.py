# -*- coding: utf-8 -*-
"""离线自测：刀具半径补偿（TRC）G 代码语法校验与用例目录。"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.trc_gcode_check import validate_trc_gcode


@dataclass(frozen=True)
class TrcTestCase:
    """一条可执行/可核对的测试用例描述。"""

    id: str
    category: str
    title: str
    gcode: str | None = None
    expect_ok: bool | None = None
    expect_codes: tuple[str, ...] = ()
    firmware_err: int | None = None
    notes: str = ""


def trc_test_catalog() -> list[TrcTestCase]:
    """交付文档对齐的测试用例全集（语法 + 外侧/核错误码 + 几何场景提纲）。"""
    cases: list[TrcTestCase] = [
        # —— §3 语法：通过 ——
        TrcTestCase(
            "SYN-01",
            "语法",
            "G41+D 后直线开启，再直线，G40 后直线取消",
            gcode="G17 G90\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0 F500\nG40 X30 Y0\n",
            expect_ok=True,
        ),
        TrcTestCase(
            "SYN-02",
            "语法",
            "G42+D 开启合法",
            gcode="G17\nG0 X0 Y0\nG42 D2 X5 Y0\nG1 X15 Y0\nG40 X20 Y0\n",
            expect_ok=True,
        ),
        TrcTestCase(
            "SYN-03",
            "语法",
            "刀补中允许直线后接圆弧（非开启/取消的第一运动）",
            gcode="G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0\nG2 X30 Y10 I0 J10\nG1 X35 Y10\nG40 X40 Y10\n",
            expect_ok=True,
        ),
        # —— §3 语法：失败 ——
        TrcTestCase(
            "SYN-10",
            "语法",
            "开启后第一运动为 G02 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 D1\nG2 X10 Y10 I5 J0\n",
            expect_ok=False,
            expect_codes=("TRC_FIRST_MOTION_ARC",),
        ),
        TrcTestCase(
            "SYN-11",
            "语法",
            "开启后第一运动为 G03 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 D1\nG3 X10 Y0 I5 J0\n",
            expect_ok=False,
            expect_codes=("TRC_FIRST_MOTION_ARC",),
        ),
        TrcTestCase(
            "SYN-12",
            "语法",
            "取消后第一运动为圆弧 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0\nG40\nG2 X30 Y10 I0 J10\n",
            expect_ok=False,
            expect_codes=("TRC_FIRST_MOTION_ARC",),
        ),
        TrcTestCase(
            "SYN-13",
            "语法",
            "刀补中切 G18 平面 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG18\nG1 X20 Y0\n",
            expect_ok=False,
            expect_codes=("TRC_PLANE",),
        ),
        TrcTestCase(
            "SYN-14",
            "语法",
            "G41 无 D 字 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 X10 Y0\n",
            expect_ok=False,
            expect_codes=("TRC_NO_D",),
        ),
        TrcTestCase(
            "SYN-15",
            "语法",
            "D 超范围（D6）→ 拒",
            gcode="G17\nG0 X0 Y0\nG41 D6 X10 Y0\n",
            expect_ok=False,
            expect_codes=("TRC_BAD_D",),
        ),
        TrcTestCase(
            "SYN-16",
            "语法",
            "G41 开启后直接 G42 → 拒",
            gcode="G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0\nG42 D1 X30 Y0\n",
            expect_ok=False,
            expect_codes=("TRC_SIDE_SWITCH",),
        ),
        TrcTestCase(
            "SYN-17",
            "语法",
            "G41→G40→G42 合法切换",
            gcode="G17\nG0 X0 Y0\nG41 D1 X10 Y0\nG1 X20 Y0\nG40 X25 Y0\nG42 D2 X30 Y0\nG1 X40 Y0\nG40 X50 Y0\n",
            expect_ok=True,
        ),
        # —— 磨损量 / 参数 ——
        TrcTestCase(
            "WEAR-01",
            "磨损参数",
            "D1 对应 $246，磨损量取负作半径（联机核对）",
            notes="写 $246=0.05 后 G41…D1，固件应把 R=-0.05 传入 trc；观察刀心偏置方向与量级",
        ),
        TrcTestCase(
            "WEAR-02",
            "磨损参数",
            "D5 对应 $250",
            notes="写 $250 后 G42…D5，核对刀号与偏置半径映射",
        ),
        # —— process_xyz 外侧错误码（文档 §5.1）——
        TrcTestCase(
            "PROC-OK",
            "外侧错误码",
            "PROCESS_OK=0 全点处理完成",
            firmware_err=0,
            notes="预读前后点齐全的直线折线，process_xyz 返回 0",
        ),
        TrcTestCase(
            "PROC-2001",
            "外侧错误码",
            "PROCESS_ERR_NO_PREV=2001 刀补首点缺前一编程点",
            firmware_err=2001,
            notes="仅 1 点且 G41/G42，无前点",
        ),
        TrcTestCase(
            "PROC-2002",
            "外侧错误码",
            "PROCESS_ERR_NO_NEXT=2002 刀补末点缺后一编程点",
            firmware_err=2002,
            notes="末点仍为 G41/G42 且无后点（n<=3 预读边界）",
        ),
        TrcTestCase(
            "PROC-3302",
            "外侧错误码",
            "PROCESS_ERR_BAD_ARGUMENT=3302 空指针或 count≤0",
            firmware_err=3302,
        ),
        # —— TRC 核错误码（文档 §5.2）——
        TrcTestCase(
            "TRC-OK",
            "核错误码",
            "TRC_OK=0",
            firmware_err=0,
        ),
        TrcTestCase(
            "TRC-3001",
            "核错误码",
            "TRC_ERR_INVALID_SEG_TYPE=3001 不支持的段类型组合",
            firmware_err=3001,
            notes="apply_obtuse_extend / corner_acute 非法 type",
        ),
        TrcTestCase(
            "TRC-3110",
            "核错误码",
            "TRC_ERR_INSIDE_PARALLEL=3110 内侧偏置线平行无交点",
            firmware_err=3110,
        ),
        TrcTestCase(
            "TRC-3111",
            "核错误码",
            "TRC_ERR_INSIDE_LINE_CIRCLE=3111 内侧线圆无有效交点",
            firmware_err=3111,
        ),
        TrcTestCase(
            "TRC-3112",
            "核错误码",
            "TRC_ERR_INSIDE_CIRCLE_CIRCLE=3112 内侧圆圆无有效交点",
            firmware_err=3112,
        ),
        TrcTestCase(
            "TRC-3210",
            "核错误码",
            "TRC_ERR_OBTUSE_PARALLEL=3210 钝角切向支撑线平行",
            firmware_err=3210,
        ),
        TrcTestCase(
            "TRC-3211",
            "核错误码",
            "TRC_ERR_OBTUSE_NO_HIT=3211 钝角延长线无交点",
            firmware_err=3211,
        ),
        TrcTestCase(
            "TRC-3301",
            "核错误码",
            "TRC_ERR_OUTPUT_FULL=3301 输出缓冲不足",
            firmware_err=3301,
            notes="path 超过 TRC_MAX_OUTPUT_SEGS",
        ),
        TrcTestCase(
            "TRC-3302",
            "核错误码",
            "TRC_ERR_BAD_ARGUMENT=3302 空指针或容量非法",
            firmware_err=3302,
        ),
        # —— 几何场景提纲（固件联调）——
        TrcTestCase(
            "GEO-L-LINE",
            "几何",
            "G41 直线折线钝角：刀心外侧延伸交接",
            notes="transition_mode=LINE；两侧偏置直线求交；核对 out_xy / path",
        ),
        TrcTestCase(
            "GEO-L-ACUTE",
            "几何",
            "G41 锐角：锐折 + acute_factor×|R| 延伸",
            notes="锐角拐角段数与延伸长度",
        ),
        TrcTestCase(
            "GEO-L-ARC-TRANS",
            "几何",
            "G41 钝角 + transition_mode=ARC：过渡弧",
            notes="刀心路径含 TRC_SEG_ARC 过渡",
        ),
        TrcTestCase(
            "GEO-R-MIRROR",
            "几何",
            "同轨迹 G42 与 G41 刀心相对名义路径镜像",
            notes="左右刀补对称性",
        ),
        TrcTestCase(
            "GEO-ARC-ARC",
            "几何",
            "圆弧→圆弧内侧/外侧交接",
            notes="触发 3112 或成功交接，依半径与夹角",
        ),
        TrcTestCase(
            "GEO-LINE-ARC",
            "几何",
            "直线→圆弧交接",
            notes="可能 3111；合法时 path 连续",
        ),
        TrcTestCase(
            "GEO-R-NEG",
            "几何",
            "磨损量为正时半径取负：偏置方向与「加大刀具」相反",
            notes="文档：磨损量取负作为传入半径",
        ),
    ]
    return cases


def iter_syntax_selftest_cases() -> Iterable[TrcTestCase]:
    """仅含可自动跑的语法用例。"""
    for c in trc_test_catalog():
        if c.gcode is not None and c.expect_ok is not None:
            yield c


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
