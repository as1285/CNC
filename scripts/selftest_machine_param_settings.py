"""离线自测：机器参数协议表、$50、$DBG 与 $$ 解析。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.machine_param_settings import (
    MACHINE_PARAM_DEFAULTS,
    MACHINE_PARAM_DOLLAR_DESC,
    OVERSEAS_PROD_CHECK_NUMS,
    annotate_machine_param_text,
    diff_overseas_prod_check,
    explain_spindle_thermal_comp,
    format_dbg_explain,
    format_machine_param_value_note,
    format_prod_init_diff_report,
    homing_pullback_delta,
    iter_machine_param_spec_rows,
    MAGAZINE_XY_PARAM_NUMS,
    machine_param_default,
    machine_param_prod_init,
    machine_param_values_equal,
    overseas_prod_restore_assignments,
    overseas_prod_restore_pending,
    prod_init_is_set,
    shift_magazine_xy_for_pullback,
    parse_dbg_setting,
    parse_dollar_settings_from_lines,
)


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def test_spec_has_50_and_defaults() -> None:
    """断言协议表含 $50 且默认值与编号一一对应。"""
    rows = dict(iter_machine_param_spec_rows())
    assert 50 in rows, "协议表缺少 $50"
    assert "A轴" in rows[50] and "360" in rows[50]
    assert machine_param_default(50) == "1"
    assert machine_param_default(0) == "10"
    assert machine_param_default(30) == "18000"
    assert machine_param_default(36) == "60"
    assert machine_param_default(49) == "1"
    assert machine_param_default(103) == "720"
    assert machine_param_default(150) == "0"
    assert machine_param_default(161) == "0"
    assert machine_param_default(245) == "50.000"
    assert machine_param_default(51) == "1"
    assert machine_param_default(52) == "3000"
    assert machine_param_default(53) == "1"
    assert machine_param_default(54) == "1"
    assert machine_param_default(56) == "200"
    assert machine_param_default(246) == "0.000"
    assert machine_param_default(255) == "0"
    assert machine_param_default(58) == "10"
    assert machine_param_default(59) == "1"
    assert machine_param_default(60) == "500"
    assert machine_param_default(61) == "0"
    assert machine_param_default(62) == "200"
    assert machine_param_default(63) == "20"
    assert machine_param_default(64) == "200"
    assert machine_param_default(65) == "0"
    assert machine_param_default(48) == "200"
    assert machine_param_default(123) == "100"
    assert machine_param_default(256) == "0"
    assert machine_param_default(257) == "0,0,0,0"
    assert len(iter_machine_param_spec_rows()) == 134
    missing = [n for n, _ in iter_machine_param_spec_rows() if n not in MACHINE_PARAM_DEFAULTS]
    assert not missing, f"缺默认值: {missing}"
    extra = set(MACHINE_PARAM_DEFAULTS) - set(rows)
    assert not extra, f"默认值多出协议表编号: {extra}"
    _ok("spec $50 + defaults")


def test_parse_dollar_including_50() -> None:
    """断言 $$ 文本解析包含 $50。"""
    text = "$0=20\n$13=0\n$20=0\n$50=1\n$100=640\nok\n"
    d = parse_dollar_settings_from_lines(text.splitlines())
    assert d[0] == "20"
    annotated = parse_dollar_settings_from_lines(
        ["$0=20.000    — $0 步进脉冲时间（默认 10）", "$27=5    — 复位返回行程"]
    )
    assert annotated[0] == "20.000"
    assert annotated[27] == "5"
    assert d[20] == "0"
    assert d[50] == "1"
    assert d[100] == "640"
    _ok("parse $50")


def test_format_includes_desc_and_default() -> None:
    """断言 $$ 回包注释含 $50 说明与默认值。"""
    body = annotate_machine_param_text("$50=0\nok\n")
    assert "$50=0" in body
    assert "A轴" in body
    assert "默认 1" in body
    assert "ok" in body
    _ok("format $50 desc")


def test_dbg_parse_and_format() -> None:
    """断言 $DBG 解析与释义格式。"""
    parsed = parse_dbg_setting("$DBG=41=1")
    assert parsed == (41, "1")
    assert parse_dbg_setting("$0=20") is None
    explain = format_dbg_explain(41, "1")
    assert "41" in explain
    assert "主轴喷气" in explain
    body = annotate_machine_param_text("$DBG=42=2\n")
    assert "$DBG=42=2" in body
    assert "刀库舵机校准" in body
    assert parse_dbg_setting("$DBG=ST=20") == ("ST", "20")
    assert parse_dbg_setting("$DBG=A=24-1-1") == ("A", "24-1-1")
    assert "主轴温度" in format_dbg_explain("ST", "20")
    assert "Alarm:24-1-1" in format_dbg_explain("A", "24-1-1")
    body_c = annotate_machine_param_text(
        "$257=0,0,0,0\n$62=200\n$64=200\n$C=0,0,0,0\n$C=3,1,40.5,0.02\n"
    )
    assert "清除或无已存参数" in body_c
    assert "对刀探测" in body_c and "默认 200" in body_c
    assert "松刀补偿" in body_c
    assert "共 3 组，第 1 组，温度 40.5，延伸量 0.02" in body_c
    assert "组数 0" in explain_spindle_thermal_comp("0,0,0,0", write=False)
    _ok("$DBG parse/format")


def test_desc_covers_user_table() -> None:
    """断言用户可见参数号均有中文说明。"""
    assert 49 in MACHINE_PARAM_DOLLAR_DESC
    assert 50 in MACHINE_PARAM_DOLLAR_DESC
    assert 51 in MACHINE_PARAM_DOLLAR_DESC
    assert 57 in MACHINE_PARAM_DOLLAR_DESC
    assert 245 in MACHINE_PARAM_DOLLAR_DESC
    assert 246 in MACHINE_PARAM_DOLLAR_DESC
    assert 255 in MACHINE_PARAM_DOLLAR_DESC
    assert 58 in MACHINE_PARAM_DOLLAR_DESC
    assert 59 in MACHINE_PARAM_DOLLAR_DESC
    assert 60 in MACHINE_PARAM_DOLLAR_DESC
    assert 61 in MACHINE_PARAM_DOLLAR_DESC
    assert 256 in MACHINE_PARAM_DOLLAR_DESC
    assert 150 in MACHINE_PARAM_DOLLAR_DESC
    assert 161 in MACHINE_PARAM_DOLLAR_DESC
    assert "节距补偿" in MACHINE_PARAM_DOLLAR_DESC[150]
    assert "RS485" in MACHINE_PARAM_DOLLAR_DESC[60]
    assert "螺杆" in MACHINE_PARAM_DOLLAR_DESC[61]
    assert "博力" in MACHINE_PARAM_DOLLAR_DESC[61] and "科力尔" in MACHINE_PARAM_DOLLAR_DESC[61]
    assert "对刀探测" in MACHINE_PARAM_DOLLAR_DESC[62]
    assert "松刀补偿" in MACHINE_PARAM_DOLLAR_DESC[64]
    assert "热延伸" in MACHINE_PARAM_DOLLAR_DESC[257]
    assert "$C=" in MACHINE_PARAM_DOLLAR_DESC[257]
    assert "软限位" in MACHINE_PARAM_DOLLAR_DESC[20]
    assert "杰斯特" in MACHINE_PARAM_DOLLAR_DESC[255]
    assert "特调" in MACHINE_PARAM_DOLLAR_DESC[256]
    assert MACHINE_PARAM_DOLLAR_DESC[3] == ""
    assert format_machine_param_value_note(3) == ""
    assert "方向颠倒" not in annotate_machine_param_text("$3=0\n")
    assert "废弃" in MACHINE_PARAM_DOLLAR_DESC[0]
    assert "祥龙" in MACHINE_PARAM_DOLLAR_DESC[63]
    assert "Alarm:42" in MACHINE_PARAM_DOLLAR_DESC[65]
    assert machine_param_prod_init(0) == ""
    assert machine_param_prod_init(27) == "3"
    assert machine_param_prod_init(36) == "60"
    assert machine_param_prod_init(51) == "0"
    assert machine_param_prod_init(53) == "0"
    assert machine_param_prod_init(54) == "0"
    assert machine_param_prod_init(56) == "4000"
    assert machine_param_prod_init(61) == "1"
    assert machine_param_prod_init(64) == "6000"
    assert machine_param_prod_init(123) == "400"
    assert machine_param_prod_init(255) == "2"
    note = format_machine_param_value_note(27)
    assert "默认 5" in note and "产测初始化 3" in note
    annotated = annotate_machine_param_text("$0=25.000\n$27=5\n$65=0\n$C=0,0,0,0\n")
    assert "废弃" in annotated and "默认 10" in annotated
    assert "产测初始化 3" in annotated
    assert "Alarm:42" in annotated
    assert "组数 0" in annotated
    ui = (ROOT / "ui" / "modules" / "machine_params.py").read_text(encoding="utf-8")
    mw = (ROOT / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert "产测初始化" in ui
    assert "核对海外重点参数" in ui
    assert "一键恢复海外参数" in ui
    assert "overseas_prod_restore_assignments" in ui
    assert "overseas_prod_restore_pending" in ui
    assert "已一致，不再发送" in ui
    assert "shift_magazine_xy_for_pullback" in ui
    assert "海外参数正常" in ui
    assert "diff_overseas_prod_check" in ui
    assert "_OverseasParamColorDelegate" in ui
    assert "current_palette().danger" in ui
    assert "红字" in ui
    assert "_run_prod_init_check" in ui
    assert "_annotate_machine_param_response" in mw
    assert "source_command=command" in mw
    _ok("desc coverage")


def test_prod_init_diff_ignores_decimal_tail_and_unlisted() -> None:
    """已读值与产测初始化按数值比较；非海外项不报差异。"""
    assert machine_param_values_equal("10.000", "10")
    assert machine_param_values_equal("0.010", "0.01")
    assert machine_param_values_equal("200.000", "200")
    assert not machine_param_values_equal("5", "3")
    shown = {num: machine_param_prod_init(num) for num in OVERSEAS_PROD_CHECK_NUMS}
    shown[27] = "3.000"
    shown[56] = "4000.000"
    shown[100] = "999"
    shown[0] = "99"
    assert diff_overseas_prod_check(shown) == []
    shown[27] = "5.000"
    shown[51] = "1"
    diffs = diff_overseas_prod_check(shown)
    assert [row.num for row in diffs] == [27, 51]
    assert diffs[0].actual == "5.000" and diffs[0].expected == "3"
    assert "复位返回行程" in diffs[0].summary
    assert diffs[1].expected == "0"
    report = format_prod_init_diff_report(diffs)
    assert "$27" in report and "产测初始化：3" in report
    assert "$51" in report and "$0" not in report and "$100" not in report
    dash = {num: machine_param_prod_init(num) for num in OVERSEAS_PROD_CHECK_NUMS}
    dash[27] = "—"
    unread = diff_overseas_prod_check(dash)
    assert any(row.num == 27 and row.actual == "未读到" for row in unread)
    _ok("prod init diff")


def test_overseas_key_params_only() -> None:
    """海外核对只盯指定 11 项，行程脉冲等差异不报。"""
    expected = {
        27: "3",
        36: "60",
        51: "0",
        53: "0",
        54: "0",
        56: "4000",
        57: "0",
        59: "1",
        61: "1",
        64: "6000",
        255: "2",
    }
    assert tuple(sorted(expected)) == OVERSEAS_PROD_CHECK_NUMS
    assert {n: machine_param_prod_init(n) for n in OVERSEAS_PROD_CHECK_NUMS} == expected
    shown = {n: expected[n] for n in expected}
    shown[56] = "4000.000"
    shown[100] = "1"
    shown[130] = "180"
    assert diff_overseas_prod_check(shown) == []
    shown[27] = "5"
    del shown[54]
    diffs = diff_overseas_prod_check(shown)
    assert [row.num for row in diffs] == [27, 54]
    assert diffs[0].actual == "5" and diffs[0].expected == "3"
    assert diffs[1].actual == "未读到" and diffs[1].expected == "0"
    assert all(row.num != 100 for row in diffs)
    assert overseas_prod_restore_assignments() == list(expected.items())
    assert overseas_prod_restore_pending({}) == list(expected.items())
    assert overseas_prod_restore_pending(expected) == []
    matched = dict(expected)
    matched[27] = "3.000"
    matched[56] = "4000.000"
    assert overseas_prod_restore_pending(matched) == []
    changed = dict(expected)
    changed[27] = "5"
    changed[56] = "100"
    del changed[61]
    assert overseas_prod_restore_pending(changed) == [(27, "3"), (56, "4000"), (61, "1")]
    _ok("overseas key params")


def test_pullback_shifts_magazine_xy() -> None:
    """$27 变化量同步到刀库 5 把刀和对刀仪的 X/Y，Z 不动。"""
    assert len(MAGAZINE_XY_PARAM_NUMS) == 24
    assert homing_pullback_delta("5.000", "3") == homing_pullback_delta("5", "3")
    assert homing_pullback_delta("5", "3") == -2
    assert homing_pullback_delta("3", "5") == 2
    assert homing_pullback_delta("5", "5.000") is None
    values = {
        210: "-1.736",
        211: "-31.561",
        212: "-106.000",
        225: "-11.836",
        226: "-3.000",
        228: "-155.180",
        229: "-12.550",
        243: "-185.000",
        244: "-21.990",
        245: "-40.000",
    }
    updates, missing = shift_magazine_xy_for_pullback(values, "5.000", "3")
    got = dict(updates)
    assert got[210] == "-3.736"
    assert got[211] == "-33.561"
    assert 212 not in got and 212 not in missing
    assert got[225] == "-13.836"
    assert got[226] == "-5.000"
    assert got[228] == "-157.180"
    assert got[229] == "-14.550"
    assert got[243] == "-187.000"
    assert got[244] == "-23.990"
    assert 245 not in got
    assert 213 in missing
    plus, _missing_plus = shift_magazine_xy_for_pullback(values, "3", "4.5")
    assert dict(plus)[210] == "-0.236"
    assert shift_magazine_xy_for_pullback(values, "5", "5") == ([], [])
    _ok("pullback shifts magazine xy")


def test_blank_prod_init_is_not_compared() -> None:
    """产测初始化列为空时，即使已读到数值也不对比。"""
    assert not prod_init_is_set(238)
    assert not prod_init_is_set(245)
    assert not prod_init_is_set(246)
    assert not prod_init_is_set(254)
    assert not prod_init_is_set(256)
    assert prod_init_is_set(255)
    assert machine_param_prod_init(238) == ""
    shown = {
        238: "-12.550",
        245: "-40.000",
        246: "0.000000",
        254: "0.000000",
        255: "9",
        256: "1",
    }
    assert machine_param_prod_init(255) == "2"
    assert not machine_param_values_equal(shown[255], "2")
    overseas = {n: machine_param_prod_init(n) for n in OVERSEAS_PROD_CHECK_NUMS}
    overseas.update(shown)
    diffs = diff_overseas_prod_check(overseas)
    assert [row.num for row in diffs] == [255]
    assert diffs[0].actual == "9" and diffs[0].expected == "2"
    assert "主轴电机厂商" in diffs[0].summary
    _ok("blank prod init skipped")


def _red_pixels(image, rect) -> int:
    """统计矩形里偏红的像素，用来确认红字没有被样式表盖住。"""
    count = 0
    right = min(rect.right(), rect.left() + 140)
    bottom = rect.bottom()
    for y in range(max(0, rect.top()), max(0, bottom)):
        for x in range(max(0, rect.left()), max(0, right)):
            color = image.pixelColor(x, y)
            if color.red() > 140 and color.red() > color.green() + 40 and color.red() > color.blue() + 40:
                count += 1
    return count


def test_overseas_rows_paint_red() -> None:
    """样式表写死条目字色时，海外行仍要画出红字；选中后也不能变回黑字。"""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication, QTreeWidget, QTreeWidgetItem

    from ui.modules.machine_params import (
        _OVERSEAS_NUMS,
        _OverseasParamColorDelegate,
        _danger_brush,
        _danger_tint_brush,
    )
    from ui.qt_style import FONT_MONO, apply_theme

    app = QApplication.instance() or QApplication(sys.argv)
    apply_theme(app, "light")
    tree = QTreeWidget()
    tree.setFont(QFont(FONT_MONO, 12))
    tree.setColumnCount(2)
    tree.setHeaderLabels(["参数", "数值"])
    tree.setItemDelegate(_OverseasParamColorDelegate(tree))
    tree.setColumnWidth(0, 80)
    tree.setColumnWidth(1, 80)
    normal = QTreeWidgetItem(tree, ["$1", "10"])
    hot = QTreeWidgetItem(tree, ["$54", "1"])
    assert 54 in _OVERSEAS_NUMS and 1 not in _OVERSEAS_NUMS
    fg = _danger_brush()
    bg = _danger_tint_brush()
    for col in range(hot.columnCount()):
        hot.setForeground(col, fg)
        hot.setBackground(col, bg)
    tree.resize(360, 140)
    tree.show()
    app.processEvents()

    def grab_red(item) -> int:
        image = tree.viewport().grab().toImage()
        return _red_pixels(image, tree.visualItemRect(item))

    hot_red = grab_red(hot)
    normal_red = grab_red(normal)
    tree.setCurrentItem(hot)
    app.processEvents()
    selected_red = grab_red(hot)
    if hot_red < 8 or selected_red < 8 or normal_red > hot_red // 4:
        image = tree.viewport().grab().toImage()
        fail_path = ROOT / "scripts" / "_overseas_color_fail.png"
        image.save(str(fail_path))
        raise AssertionError(
            f"overseas red paint failed: hot={hot_red} selected={selected_red} "
            f"normal={normal_red} saved={fail_path}"
        )
    _ok("overseas rows paint red")


def main() -> int:
    """运行本文件离线自测。"""
    test_overseas_rows_paint_red()
    test_spec_has_50_and_defaults()
    test_parse_dollar_including_50()
    test_format_includes_desc_and_default()
    test_dbg_parse_and_format()
    test_desc_covers_user_table()
    test_prod_init_diff_ignores_decimal_tail_and_unlisted()
    test_overseas_key_params_only()
    test_pullback_shifts_magazine_xy()
    test_blank_prod_init_is_not_compared()
    print("all ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
