# -*- coding: utf-8 -*-
"""一键自动化（AutoTestRunner）离线自测：注册表、预设、软限位、dispatch、外设 Runner。"""

from __future__ import annotations

import inspect
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {name}")


def test_soft_limit_max_cycles_api() -> None:
    """断言 SoftLimitXYHitController.start 接受 max_cycles。"""
    from core.soft_limit_xy import SoftLimitXYHitController

    sig = inspect.signature(SoftLimitXYHitController.start)
    assert "max_cycles" in sig.parameters, sig
    _ok("SoftLimitXYHitController.start(max_cycles=...)")


def test_dispatch_rfid_and_probe() -> None:
    """断言 PROBE / toolData 分发到探针与 RFID 回调。"""
    from core.dispatch import ProductionTestDispatch

    d = ProductionTestDispatch()
    seen: dict[str, object] = {}

    def on_z(z: float) -> None:
        """测试回调：记录探针 Z。"""
        seen["z"] = z

    def on_xyz(x: float, y: float, z: float) -> None:
        """测试回调：记录探针 XYZ。"""
        seen["xyz"] = (x, y, z)

    def on_rfid(ok: bool, data) -> None:
        """测试回调：记录 RFID 结果。"""
        seen["rfid"] = (ok, data)

    def on_tool(data) -> None:
        """测试回调：记录换刀数据。"""
        seen["tool"] = data

    d.register_probe_z(on_z)
    d.register_probe_xyz(on_xyz)
    d.register_rfid(on_rfid)
    d.register_tool_change(on_tool)

    d.handle_text("[PROBE:1.0,2.0,3.0,0.0:1]")
    assert seen.get("z") == 3.0
    assert seen.get("xyz") == (1.0, 2.0, 3.0)

    payload = '{"toolData":[[1,2,3]]}'
    d.handle_text(payload)
    assert "rfid" in seen and "tool" in seen

    seen.clear()
    js = (
        "{'toolData':[[1,1,90.0,3.175,3.175,3.175,0.5,10.0,20.0,50.0,3,6000],"
        "[null],[null],[null],[null]]}"
    )
    d.handle_text(js)
    assert seen.get("rfid", (None, None))[1] is not None
    assert seen["rfid"][1][0][0] == 1

    seen.clear()
    d.clear_tool_data_buffer()
    d.handle_rx(js.encode("utf-8"))
    assert seen.get("rfid", (None, None))[1] is not None
    _ok("ProductionTestDispatch PROBE/toolData")


def test_suite_registry() -> None:
    """断言套件注册表项、分类、预设与去重规则。"""
    from utils.suite_registry import (
        CATEGORY_EXPAND_DEFAULT,
        CATEGORY_ORDER,
        HEADER_ITEMS,
        HOME_ITEM_NAME,
        MAGAZINE_SUBGROUPS,
        OUTSIDE_GROUP_ITEMS,
        PRESETS,
        REGRESSION_ORDER,
        SCREEN_SN_ITEM_NAME,
        SUITE_BY_NAME,
        SUITE_ITEM_NAMES,
        SUITE_ITEMS,
        default_run_order,
        validate_presets,
    )

    validate_presets()
    # 不写死总数，只保证下限与关键项存在
    assert len(SUITE_ITEMS) >= 17, len(SUITE_ITEMS)
    assert "RFID读写测试" in SUITE_BY_NAME
    assert "RFID读取测试" not in SUITE_BY_NAME
    assert "RFID写入读回校验" not in SUITE_BY_NAME
    # 真子集/弱双胞胎已从套件移除（逻辑仍保留在工具函数 / 生产测试）
    assert "松刀门控Alarm23" not in SUITE_BY_NAME
    assert "刀库门循环" not in SUITE_BY_NAME
    # 精度模块已从自动化套件移除（仍保留在生产测试「XYZ精度」）
    for _n in (
        "G53重复精度-X",
        "G53重复精度-Y",
        "G53重复精度-Z",
        "回程间隙-X",
        "回程间隙-Y",
        "回程间隙-Z",
    ):
        assert _n not in SUITE_BY_NAME, _n
    assert "第四轴往返丢步检查" in SUITE_BY_NAME
    assert "虎钳自动测试" in SUITE_BY_NAME
    assert "反复换刀自动测试" in SUITE_BY_NAME
    assert "进给倍率自动测试" in SUITE_BY_NAME
    assert SUITE_BY_NAME["第四轴往返丢步检查"].category == "外设"
    assert SUITE_BY_NAME["虎钳自动测试"].category == "外设"
    assert "对刀重复测试" not in SUITE_BY_NAME
    assert "刀库坐标按1号刀换算" not in SUITE_BY_NAME
    assert HOME_ITEM_NAME not in SUITE_BY_NAME
    assert "限位触发-XYZ" not in SUITE_BY_NAME
    assert "XY软限位撞击" not in SUITE_BY_NAME
    assert "运动安全" not in PRESETS
    assert set(PRESETS) >= {
        "新版本点检",
        "外设冒烟",
        "刀库全套",
        "5.3换刀分支回归",
        "固件原理回归",
        "整机全项",
    }
    version_check = PRESETS["新版本点检"]
    assert version_check == tuple(
        s.name for s in SUITE_ITEMS if s.category in ("刀库", "外设")
    )
    assert SCREEN_SN_ITEM_NAME in version_check
    assert HEADER_ITEMS == (SCREEN_SN_ITEM_NAME,)
    assert "主轴原理回归" not in version_check
    assert "精度相关" not in PRESETS
    assert "整机全项(除精度)" not in PRESETS
    assert "主轴原理回归" in SUITE_BY_NAME
    assert "5.3换刀过程互锁" in SUITE_BY_NAME
    assert "新回零回抽验证" not in SUITE_BY_NAME
    assert "回零原理回归" not in SUITE_BY_NAME
    assert "对刀原理回归" in SUITE_BY_NAME
    assert "虎钳原理回归" in SUITE_BY_NAME
    cats = {s.category for s in SUITE_ITEMS}
    assert cats == {"回归", "外设"}, cats
    assert set(CATEGORY_EXPAND_DEFAULT) == cats
    assert CATEGORY_ORDER[0] == "外设"
    assert CATEGORY_ORDER[-1] == "回归"
    assert OUTSIDE_GROUP_ITEMS == ()
    assert "分中测试-50x50" not in SUITE_BY_NAME
    assert CATEGORY_EXPAND_DEFAULT["回归"] is False
    assert "精度" not in CATEGORY_ORDER
    assert set(REGRESSION_ORDER) == {s.name for s in SUITE_ITEMS if s.category == "回归"}
    assert SUITE_BY_NAME["主轴原理回归"].category == "回归"
    mag_names = [s.name for s in SUITE_ITEMS if s.category == "刀库"]
    flat = [n for _, names in MAGAZINE_SUBGROUPS for n in names]
    assert set(flat) == set(mag_names)
    assert mag_names == []
    assert SUITE_BY_NAME["RFID读写测试"].category == "外设"
    peri_names = [
        s.name
        for s in SUITE_ITEMS
        if s.category == "外设" and s.name not in HEADER_ITEMS
    ]
    assert peri_names == [
        "RFID读写测试",
        "主轴刀柄自动测试",
        "主轴转速自动测试",
        "探针自动测试",
        "进给倍率自动测试",
        "刀库门自动测试",
        "反复换刀自动测试",
        "虎钳自动测试",
        "第四轴往返丢步检查",
        "辅助设备自动测试",
        "排渣螺杆自动测试",
    ]
    ordered = default_run_order(
        ["探针自动测试", "RFID读写测试"]
    )
    assert ordered == ["RFID读写测试", "探针自动测试"]
    assert len(SUITE_ITEM_NAMES) == len(set(SUITE_ITEM_NAMES))
    branch = PRESETS["5.3换刀分支回归"]
    assert branch[0] == "主轴原理回归"
    assert "5.3换刀过程互锁" in branch
    assert HOME_ITEM_NAME not in branch
    assert "XY软限位撞击" not in branch
    assert "新回零回抽验证" not in branch
    assert "回零原理回归" not in branch
    # 5.3 预设去重：原理已覆盖则不再叠同子系统自动项 / 对刀抽样
    for redundant in (
        "松刀门控Alarm23",
        "主轴刀柄自动测试",
        "刀库门自动测试",
        "对刀原理回归",
        "排渣螺杆自动测试",
        "辅助设备自动测试",
    ):
        assert redundant not in branch, redundant
    assert "刀库门循环" not in PRESETS["刀库全套"]
    assert PRESETS["固件原理回归"] == REGRESSION_ORDER
    # 整机一键预设：覆盖全部套件项
    whole = PRESETS["整机全项"]
    assert set(whole) == {s.name for s in SUITE_ITEMS}
    _ok(f"suite_registry {len(SUITE_ITEMS)} items + 回归 category + RFID verify")


def test_registry_wiring_in_runner() -> None:
    """断言 runner / 外设页按注册表接线。"""
    src = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    runners_src = (ROOT / "ui" / "modules" / "suite_runners.py").read_text(
        encoding="utf-8"
    )
    # Runner 线程骨架独立成模块：基类统一 start/stop/finished/异常兜底
    assert "_SuiteRunnerBase" in runners_src
    assert "from ui.modules.suite_runners import" in src
    # 外设接线表驱动（位号/指令与外设测试页一致）
    assert "_MS_CYCLE_SPECS" in src and "_AUX_DEVICE_STEPS" in src
    assert "左喷淋开" not in src and "前吹渣开" not in src
    assert "from utils.suite_registry import" in src
    assert "SUITE_ITEMS" in src
    assert "MAGAZINE_SUBGROUPS" in src
    assert "CATEGORY_EXPAND_DEFAULT" in src
    assert "CATEGORY_ORDER" in src
    assert "REGRESSION_ORDER" in src
    assert "_ordered_magazine_items" in src
    assert "_ordered_regression_items" in src
    assert "_set_category_checks" in src
    assert "_clear_result_log" in src
    assert "_set_suite_selection_enabled" in src
    assert "_FnReportRunner" in src
    assert "run_toolchange_interlock" in src
    assert "run_homing_suite" not in src
    assert "run_vise_principle" in src
    assert "run_tool_setting_principle" in src
    assert "_SUITE_ITEM_ALIASES" in src
    assert "RFID读写测试" in src
    assert "ToolProbeTestController" not in src
    assert "_MagazineCoordsFromT1Runner" not in src
    assert "刀库坐标按1号刀换算" not in src
    assert "_fail_fast" in src
    assert "_apply_selected_preset" in src
    assert "_export_results" in src
    assert "_export_report_menu" in src
    assert "_export_btn" in src
    assert "_export_txt_btn" not in src
    assert "category_toggled" in src
    assert "set_category_check_state" in src
    assert "_append_log_ui" in src
    assert "run_on_ui" in src and "_flush_pending_log_ui" in src
    assert "_persist_settings" in src
    assert "default_run_order" in src
    assert '"tool_no": 2' in (ROOT / "utils" / "suite_registry.py").read_text(
        encoding="utf-8"
    )
    # 逐项参数改为注册表驱动（item_param_specs），不再逐项硬编码
    assert "item_param_specs" in src
    assert "_on_item_param_edited" in src
    assert "M233" in src and "M234" in src
    assert "ms_verify" in runners_src
    peri = (ROOT / "ui" / "modules" / "peripheral_test.py").read_text(encoding="utf-8")
    assert "_log_ms_auto_fault" in peri and "_confirm_ms_bit" in peri
    assert 'build_chip_auger_steps("full_suite")' in src
    _ok("runner wiring: registry/presets/fail-fast/export/regression")


def test_registry_timeout_est_params() -> None:
    """每项超时/预估/参数元数据完整且自洽。"""
    from utils.suite_registry import (
        ITEM_PARAM_SPECS,
        SUITE_ITEM_NAMES,
        estimate_total_sec,
        format_duration_cn,
        item_est_sec,
        item_param_specs,
        item_timeout_sec,
        validate_presets,
    )

    validate_presets()
    for name in SUITE_ITEM_NAMES:
        assert item_timeout_sec(name) > item_est_sec(name), name
        assert item_timeout_sec(name) > 0
    # 参数元数据必须指向已注册项，默认值在区间内
    for name, specs in ITEM_PARAM_SPECS.items():
        assert name in SUITE_ITEM_NAMES, name
        for ps in specs:
            assert ps.minimum <= ps.default <= ps.maximum
    keys = [p.key for p in item_param_specs("RFID读写测试")]
    assert keys == ["round_count", "reads_per_round"]
    from utils.suite_registry import SUITE_BY_NAME, item_check_specs

    checks = item_check_specs("RFID读写测试")
    assert [c.key for c in checks] == ["tool_numbers"]
    assert [v for v, _t in checks[0].options] == [1, 2, 3, 4, 5]
    assert checks[0].default == (1,)
    assert SUITE_BY_NAME["RFID读写测试"].start_kw["tool_numbers"] == [1]
    assert "装取刀RFID测试" not in SUITE_BY_NAME
    assert item_param_specs("刀库原理回归") == ()
    # 参数键必须是该项 start_kw 认识的（或本就用于该 runner）
    est_one = estimate_total_sec(["刀库原理回归"])
    assert est_one == item_est_sec("刀库原理回归")
    assert estimate_total_sec(["刀库原理回归"], rounds=3) == est_one * 3
    assert format_duration_cn(45) == "45秒"
    assert format_duration_cn(330) == "5分30秒"
    assert format_duration_cn(3600) == "1小时"
    assert format_duration_cn(5000) == "1小时23分"
    _ok("registry timeout/est/param specs consistent")


def test_runner_execution_hardening() -> None:
    """执行层健壮性：运行代号、启动宽限、逐项超时、跳过、假 PASS 修复。"""
    src = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    # 运行代号防止迟到信号污染统计
    assert "_run_gen" in src and "_suite_active" in src
    assert "if not self._suite_active:" in src
    # 逐项超时来自注册表
    assert "item_timeout_sec(item_name)" in src
    # 启动宽限：控制器未进入运行态判 SKIP，不再干等到超时
    assert "_arm_start_grace" in src and "_check_start_grace" in src
    assert "SKIP:未启动" in src
    # 跳过当前项
    assert "_skip_current_test" in src and "SKIP:用户跳过" in src
    # 无信号控制器不再无条件记 OK
    assert 'item.result = "OK"' not in src
    # 总耗时冻结
    assert "_suite_elapsed_sec" in src
    # 重跑失败项 / 筛选 / 预估
    assert "_select_failed_only" in src and "_failed_item_names" in src
    assert "_apply_item_filter" in src
    assert "_refresh_estimate_label" in src
    # 断连未跑套件时不刷假汇总
    assert "if not self._suite_active:\n            self._halt_all_controllers()" in src
    _ok("execution hardening: run-gen / grace / per-item timeout / skip")


def test_centering_g54_from_probe_center() -> None:
    """断言主轴 XY 按 $33/$34 移到中心，Z0 按 $35 写入且不降到探针表面以下。"""
    from core.controllers import (
        CenteringController,
        PROBE_LEFT_OFFSET_X,
        format_g54_l20_axis_zero,
        spindle_mpos_from_probe_center,
    )

    assert PROBE_LEFT_OFFSET_X == 56.0
    assert format_g54_l20_axis_zero("X") == "G10 L20 P1 X0"
    assert spindle_mpos_from_probe_center(
        -5.0, 2.0, -49.5, (-55.0, 0.0, -51.437)
    ) == (-60.0, 2.0, -100.937)

    class _Client:
        def __init__(self) -> None:
            self.sent: list[str] = []

        def send_text(self, cmd: str) -> None:
            self.sent.append(cmd)

    class _Ex:
        def __init__(self) -> None:
            self.cmds: list[str] = []
            self.client = _Client()
            self.waiting = False

        def enqueue(self, cmd: str) -> None:
            self.cmds.append(cmd)

    from common.state import machstate

    machstate.probe_offset_x = -55.0
    machstate.probe_offset_y = 0.0
    machstate.probe_offset_z = -51.437
    ctrl = CenteringController(_Ex())
    ctrl.start_z = -40.0
    ctrl.data = {"xl": -20.0, "xr": 10.0, "yu": 8.0, "yd": -4.0}
    ctrl.zero_z = -49.5
    center = ctrl._compute_detected_center()
    assert center == (-5.0, 2.0, -49.5)
    summary = ctrl._apply_detected_center_as_work_zero(center)
    assert "G10 L20" in summary
    assert "X-60.0000" in summary
    assert "Z-100.9370" in summary
    assert ctrl.executor.client.sent == []
    assert ctrl.executor.cmds[0] == "M121"
    assert "G10 L20 P1 X0" in ctrl.executor.cmds
    assert "G10 L20 P1 Y0" in ctrl.executor.cmds
    # 停在表面 -49.5 上方 10mm（-39.5），当前工件 Z = -39.5 - (-100.937)
    assert "G10 L20 P1 Z61.4370" in ctrl.executor.cmds
    assert "G53 G90 G0 Z-39.5000" in ctrl.executor.cmds
    assert not any("Z-100.9370" in c for c in ctrl.executor.cmds)
    for cmd in ctrl.executor.cmds:
        if cmd.startswith("G53 G90 G0 Z"):
            assert float(cmd.split("Z", 1)[1]) > -49.5
    assert any(c.startswith("G53 G90 G0 X-60.0000 Y2.0000") for c in ctrl.executor.cmds)
    x0_at = ctrl.executor.cmds.index("G10 L20 P1 X0")
    xy_at = next(
        i for i, c in enumerate(ctrl.executor.cmds) if c.startswith("G53 G90 G0 X-60.0000")
    )
    assert xy_at < x0_at
    src = (ROOT / "core" / "controllers.py").read_text(encoding="utf-8")
    assert "work_coord_cmd" in src and "G10 L20 P1" in src
    ctrl.use_median_z = True
    ctrl.slow_probe_history = {"z": [-49.40, -49.50, -49.60]}
    from core.controllers import _median

    med = _median(ctrl.slow_probe_history["z"])
    assert abs(med + 49.50) < 1e-9
    src2 = (ROOT / "core" / "controllers.py").read_text(encoding="utf-8")
    assert "use_median_z" in src2
    _ok("centering sets work zero via G10 L20 at spindle center")


def test_centering_z_error_stats() -> None:
    """断言多次分中汇总时附带 Z 轴误差统计（均值/极差/3σ）。"""
    from core.controllers import CenteringController

    class _Ex:
        def __init__(self) -> None:
            self.cmds: list[str] = []
            self.client = type("C", (), {"send_text": lambda self, cmd: None})()
            self.waiting = False

        def enqueue(self, cmd: str) -> None:
            self.cmds.append(cmd)

        def clear(self) -> None:
            self.cmds.clear()

    ctrl = CenteringController(_Ex())
    ctrl.repeat_count = 3
    ctrl.range_limit = 0.005
    ctrl.mode = "fixed"
    ctrl.start_z = -40.0
    ctrl.slow_probe_history = {
        "z": [-49.500, -49.501, -49.502],
        "xl": [-20.0, -20.001, -20.0],
        "xr": [10.0, 10.0, 10.001],
        "yu": [8.0, 8.0, 8.0],
        "yd": [-4.0, -4.0, -4.0],
    }
    result = ctrl._compute_repeat_errors()
    assert result["result"] == "OK"
    z_stats = result.get("z_stats") or {}
    assert z_stats.get("count") == 3
    assert abs(z_stats.get("range_error", 9) - 0.002) < 1e-9
    assert z_stats.get("mean") is not None
    assert z_stats.get("stdev") is not None
    assert z_stats.get("sigma3") is not None
    assert len(z_stats.get("samples") or []) == 3
    assert result["faces"]["z"]["range_error"] is not None

    cm = (ROOT / "ui" / "modules" / "production_test_complete_machine.py").read_text(
        encoding="utf-8"
    )
    assert "show_centering_result" in cm
    assert "show_centering_z_stats" in cm
    assert "Z轴误差统计" in cm
    assert hasattr(CenteringController, "z_stats_changed")
    pt = (ROOT / "ui" / "modules" / "production_test.py").read_text(encoding="utf-8")
    assert "z_stats" in pt
    assert "format_z_centering_report_lines" in pt
    _ok("centering multi-round Z error stats")


def test_z_centering_repeat_stats() -> None:
    """断言 Z 轴分中误差：极差/均值判定与停止收尾。"""
    from core.controllers import ZCenteringRepeatController, compute_z_centering_stats

    ok = compute_z_centering_stats([-10.001, -10.003, -10.002], 0.005, expected_count=3)
    assert ok["result"] == "OK"
    assert abs(ok["range_error"] - 0.002) < 1e-9
    assert ok["count"] == 3
    assert len(ok["samples"]) == 3
    assert ok["within_count"] == 3
    assert ok["samples"][0]["verdict"] == "OK"
    assert abs(ok["median"] + 10.002) < 1e-9
    assert ok["sigma3"] is not None

    mid = compute_z_centering_stats([-10.001], 0.005, expected_count=3, final=False)
    assert mid["result"] == "进行中"
    assert mid["count"] == 1

    ng = compute_z_centering_stats([-10.0, -10.02], 0.005, expected_count=2)
    assert ng["result"] == "NG"
    assert ng["range_error"] >= 0.005
    assert ng["within_count"] < 2

    stopped = compute_z_centering_stats([-10.0], 0.005, expected_count=5, stopped=True)
    assert stopped["result"] == "STOPPED"

    empty = compute_z_centering_stats([], 0.005, expected_count=5)
    assert empty["result"] == "NG"
    assert empty["samples"] == []

    lean = compute_z_centering_stats(
        [-10.001, -10.003, -10.002], 0.005, expected_count=3, include_samples=False
    )
    assert lean["result"] == "OK"
    assert lean["samples"] == []
    assert lean["values"] == [-10.001, -10.003, -10.002]

    from core.controllers import format_z_centering_report_lines, iter_z_centering_sample_rows

    summary = format_z_centering_report_lines(lean, include_samples=False)
    assert all(not ln.startswith("第") for ln in summary)
    derived = list(iter_z_centering_sample_rows(lean))
    assert len(derived) == 3
    assert derived[0]["index"] == 1
    many = {"values": [float(i) for i in range(350)], "mean": 174.5, "first": 0.0, "min": 0.0, "max": 349.0, "half_limit": 200.0}
    tail = list(iter_z_centering_sample_rows(many, offset=150))
    assert len(tail) == 200
    assert tail[0]["index"] == 151

    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])

    class _Ex:
        """测试替身：空执行器，供 Z 分中控制器构造。"""

        client = object()
        waiting = False

        def enqueue(self, *_a, **_k):
            """测试替身：忽略入队。"""
            pass

        def enqueue_list(self, *_a, **_k):
            """测试替身：忽略批量入队。"""
            pass

        def clear(self):
            """测试替身：忽略清空。"""
            pass

    c = ZCenteringRepeatController(_Ex())
    got: list[dict] = []
    c.finished.connect(got.append)
    c.running = True
    c.total = 2
    c.on_probe(0.0, 0.0, -9.0)
    assert c.values == []
    assert c.stage == c.Stage.SLOW
    c._slow_arm_mono = time.monotonic() - 1.0
    c.on_probe(0.0, 0.0, -10.001)
    assert c.values == [-10.001]
    assert c.stage == c.Stage.RETURN
    c.on_probe(0.0, 0.0, -8.5)
    assert c.values == [-10.001]
    c.stage = c.Stage.FAST
    c.on_probe(0.0, 0.0, -9.1)
    c._slow_arm_mono = time.monotonic() - 1.0
    c.on_probe(0.0, 0.0, -10.002)
    app = QApplication.instance()
    assert app is not None
    for _ in range(40):
        app.processEvents()
        if got:
            break
        time.sleep(0.02)
    assert got and got[0]["result"] == "OK"
    assert got[0]["count"] == 2
    assert hasattr(ZCenteringRepeatController, "stats_changed")
    _ok("ZCenteringRepeatController stats/finished")


def test_z_centering_excel_export() -> None:
    """断言逐次数据可写成 Excel，且含汇总表。"""
    import tempfile
    from pathlib import Path

    from openpyxl import load_workbook

    from core.controllers import compute_z_centering_stats
    from utils.z_centering_excel import (
        write_machine_centering_excel,
        write_z_centering_excel,
    )

    result = compute_z_centering_stats(
        [-70.1660, -70.1690, -70.1780],
        0.005,
        expected_count=3,
        start_z=-64.0,
        include_samples=False,
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "z_centering.xlsx"
        written = write_z_centering_excel(path, result)
        wb = load_workbook(written)
        assert wb.sheetnames == ["逐次数据", "汇总统计"]
        ws = wb["逐次数据"]
        assert ws.cell(1, 1).value == "序号"
        assert ws.cell(2, 1).value == 1
        assert abs(float(ws.cell(2, 2).value) + 70.1660) < 1e-6
        assert ws.max_row == 4
        summary = wb["汇总统计"]
        keys = [summary.cell(r, 1).value for r in range(1, summary.max_row + 1)]
        assert "总判定" in keys
        assert "极差(mm)" in keys
        assert "3σ(mm)" in keys

        machine = {
            "result": "NG",
            "mode": "fixed",
            "range_limit": 0.005,
            "repeat_count": 3,
            "z_stats": result,
            "faces": {
                "z": {
                    "values": result["values"],
                    "min": result["min"],
                    "max": result["max"],
                    "range_error": result["range_error"],
                    "result": "NG",
                },
                "xl": {"values": [-20.0], "min": -20.0, "max": -20.0, "range_error": 0.0, "result": "OK"},
            },
            "center": (-5.0, 2.0, -70.17),
            "work_coord_cmd": "G10 L20 P1 X0/Y0/Z0",
        }
        mpath = Path(tmp) / "machine_centering.xlsx"
        mwritten = write_machine_centering_excel(mpath, machine)
        mwb = load_workbook(mwritten)
        assert "逐次数据" in mwb.sheetnames
        assert "汇总统计" in mwb.sheetnames
        assert "各面极差" in mwb.sheetnames
        assert "分中信息" in mwb.sheetnames
        face = mwb["各面极差"]
        assert face.cell(1, 1).value == "面"
        assert face.cell(2, 1).value == "上"
        info = mwb["分中信息"]
        info_keys = [info.cell(r, 1).value for r in range(1, info.max_row + 1)]
        assert "分中模式" in info_keys
        assert "探测中心" in info_keys
    cm = (ROOT / "ui" / "modules" / "production_test_complete_machine.py").read_text(
        encoding="utf-8"
    )
    assert "_export_centering_excel" in cm
    assert "导出Excel" in cm
    _ok("z centering excel export")


def test_zprobe_controller_reports_result() -> None:
    """Z 轴探针往复补 finished，避免假 PASS 且缺席统计。"""
    from core.controllers import ZProbeStressTestController

    assert hasattr(ZProbeStressTestController, "finished")
    assert hasattr(ZProbeStressTestController, "stop")

    class _Ex:
        """测试替身：记录入队指令。"""
        client = object()
        waiting = False
        sent: list[str] = []

        def enqueue(self, cmd, *_a, **_k):
            """测试替身：记下指令。"""
            self.sent.append(str(cmd))

        def clear(self):
            """测试替身：忽略清空。"""
            pass

    ex = _Ex()
    c = ZProbeStressTestController(ex)
    c.running = True
    c.total = 2
    c.current = 0
    c.state = c.State.SLOW
    c._cycle_start_z = -8.0
    c._slow_arm_mono = 0.0
    c.on_probe(0, 0, -33.645)
    assert c.samples == [-33.645]
    assert c.state == c.State.RETURN_Z
    assert any(cmd.startswith("G91 G0 Z") for cmd in ex.sent)
    got: list[dict] = []
    c.finished.connect(got.append)
    c.running = True
    c.total = 5
    c.current = 5
    c._finish()
    assert got and got[0]["result"] == "OK"
    assert got[0]["done"] == 5
    got.clear()
    c.running = True
    c.last_result = ""
    c.current = 2
    c._finish()
    assert got and got[0]["result"].startswith("NG")
    got.clear()
    c.running = True
    c.last_result = ""
    c.total = 2
    c.current = 2
    c.samples = [-33.640, -33.645]
    c._finish()
    assert got and got[0]["result"] == "OK"
    assert got[0]["range_mm"] < 0.01
    got.clear()
    c.running = True
    c.last_result = ""
    c.samples = [-33.600, -33.620]
    c._finish()
    assert got and str(got[0]["result"]).startswith("NG")
    page = (ROOT / "ui" / "modules" / "production_test_z_probe.py").read_text(
        encoding="utf-8"
    )
    assert "Z轴行程持续触发探针" in page
    assert "探针重复伸缩" in page
    assert "慢探触发值误差小于0.01mm" in page
    assert "查询探针状态" in page
    _ok("ZProbeStressTestController finished/stop result")


def test_stroke_waits_for_probe_status() -> None:
    """探针重复伸缩：MS.PM 未到位不发下一条，到位或故障才推进。"""
    from PySide6.QtWidgets import QApplication

    from common.state import machstate
    from core.controllers import ZProbeStressTestController

    QApplication.instance() or QApplication([])
    saved = machstate.ms_bits

    class _Client:
        """测试替身：记录状态查询。"""

        def __init__(self) -> None:
            self.sent: list[str] = []

        def send_text(self, text: str) -> None:
            """测试替身：记下 ?。"""
            self.sent.append(str(text))

    class _Ex:
        """测试替身：记录动作指令。"""

        def __init__(self) -> None:
            self.client = _Client()
            self.waiting = False
            self.sent: list[str] = []

        def enqueue(self, cmd, *_a, **_k) -> None:
            """测试替身：记下指令。"""
            self.sent.append(str(cmd))

        def clear(self) -> None:
            """测试替身：忽略清空。"""
            pass

    def set_pm(val: int) -> None:
        """把 MS.PM 写成指定值。"""
        bits = ["0"] * 40
        bits[29] = str(val)
        machstate.ms_bits = "".join(bits)

    try:
        ex = _Ex()
        ctrl = ZProbeStressTestController(ex)
        ctrl.running = True
        ctrl.mode = "stroke"
        ctrl.total = 2
        ctrl.current = 0
        ctrl.state = ctrl.State.STROKE_UP
        ctrl._step_started = time.monotonic()
        ctrl._wait_gen = 3
        set_pm(1)
        ctrl._wait_probe_pm(3, 0)
        assert ex.sent == [], ex.sent
        assert "?" in ex.client.sent
        set_pm(7)
        ctrl._probe_query_mono = 0.0
        ctrl._wait_probe_pm(3, 0)
        assert ex.sent == [], ex.sent
        set_pm(0)
        ctrl._wait_probe_pm(3, 0)
        assert ex.sent == ["M122"], ex.sent

        ex.sent.clear()
        ctrl.running = True
        ctrl.last_result = ""
        ctrl.state = ctrl.State.STROKE_UP
        ctrl._wait_gen = 4
        ctrl._step_started = time.monotonic()
        set_pm(4)
        got: list[dict] = []
        ctrl.finished.connect(got.append)
        ctrl._wait_probe_pm(4, 0)
        assert ex.sent == []
        assert got and str(got[0]["result"]).startswith("NG")
        assert "故障" in got[0]["result"]
    finally:
        machstate.ms_bits = saved
    _ok("stroke waits for probe MS.PM before next command")


def test_limit_trigger_stop_emits_finished() -> None:
    """限位触发停止也回报 finished，套件不再等到超时。"""
    src = (ROOT / "core" / "limit_trigger_repeat.py").read_text(encoding="utf-8")
    stop_body = src.split("def stop(self):", 1)[1].split("def _client", 1)[0]
    assert "finished.emit" in stop_body
    assert '"STOPPED"' in stop_body
    _ok("LimitTriggerRepeatController.stop emits finished")


def test_aggregate_selftest_runner_exists() -> None:
    """聚合入口存在，且每个 selftest 都能被发现。"""
    agg = ROOT / "scripts" / "run_all_selftests.py"
    assert agg.exists()
    src = agg.read_text(encoding="utf-8")
    assert "selftest_*.py" in src
    assert "subprocess" in src
    found = sorted(p.name for p in (ROOT / "scripts").glob("selftest_*.py"))
    assert len(found) >= 17
    # 所有自测都应返回退出码，聚合器才能判定
    for name in found:
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert "SystemExit(main())" in text or "os._exit(" in text, name
    _ok(f"run_all_selftests discovers {len(found)} scripts, all exit-coded")


def test_precision_module_removed_from_runner() -> None:
    """断言精度控制器已从自动化套件移除。"""
    src = (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(encoding="utf-8")
    assert "XAbsG53RepeatController" not in src
    assert "BacklashGapController" not in src
    assert 'item.category == "精度"' not in src
    assert "[G53精度]" not in src
    assert "[回程间隙]" not in src
    _ok("精度模块已从自动化套件 runner 移除")


def test_ms_bit_runner_api() -> None:
    """断言 MS 循环 / 步进 / 主轴堵转 Runner 的构造参数。"""
    from ui.modules.auto_test_runner import _suite_result_is_pass
    from ui.modules.suite_runners import (
        _MsBitCycleRunner,
        _SpindleSpeedRunner,
        _StepListRunner,
    )

    assert "bit_index" in inspect.signature(_MsBitCycleRunner.__init__).parameters
    assert "allow_missing_bit" in inspect.signature(_MsBitCycleRunner.__init__).parameters
    assert "steps" in inspect.signature(_StepListRunner.__init__).parameters
    assert "_HomeAllRunner" not in (ROOT / "ui" / "modules" / "auto_test_runner.py").read_text(
        encoding="utf-8"
    )
    assert hasattr(_SpindleSpeedRunner, "start")
    assert "排渣螺杆堵转保护" not in (
        ROOT / "ui" / "modules" / "auto_test_runner.py"
    ).read_text(encoding="utf-8")
    assert "排渣螺杆堵转保护" not in (ROOT / "utils" / "suite_registry.py").read_text(encoding="utf-8")
    assert _suite_result_is_pass("OK")
    assert not _suite_result_is_pass("NG")
    assert not _suite_result_is_pass("TIMEOUT")
    _ok("_MsBitCycleRunner / _StepListRunner / spindle-stall runners API")


def test_drawbar_cycle_loosens_when_already_clamped() -> None:
    """已紧刀(CM=1)时先发 M234 松刀；不能再发 M233 然后空等 CM=0。"""
    from common.state import machstate
    from ui.modules.auto_test_runner import _MS_CYCLE_SPECS
    from ui.modules.suite_runners import _MsBitCycleRunner

    spec = next(item[2] for item in _MS_CYCLE_SPECS if item[0] == "主轴刀柄自动测试")
    assert spec["cmd_set_1"] == "M233" and spec["label_1"] == "紧刀"
    assert spec["cmd_set_0"] == "M234" and spec["label_0"] == "松刀"

    bits = ["0"] * 40
    bits[28] = "1"
    sent: list[str] = []

    def send(cmd):
        """测试替身：M234 把 CM 置松，M233 把 CM 置紧。"""
        command = str(cmd)
        sent.append(command)
        if command == "M234":
            bits[28] = "0"
        elif command == "M233":
            bits[28] = "1"
        machstate.ms_bits = "".join(bits)
        return "<Ready|MS:" + machstate.ms_bits + ">"

    machstate.ms_bits = "".join(bits)
    runner = _MsBitCycleRunner(
        send,
        cycles=1,
        timeout_sec=2.0,
        **spec,
    )
    out = runner._run()
    assert sent[0] == "M234", sent
    assert "M233" in sent[1:], sent
    assert out.get("ok_rounds") == 1, out
    _ok("drawbar cycle loosens first when CM=1")


def test_vise_ms_cycle_sends_when_vcs6_or_missing() -> None:
    """VCS=6 初始静止或 MS 无该位时，虎钳循环必须立刻发 M242/M241，不能空等 0/1。"""
    from common.state import machstate
    from ui.modules.suite_runners import _MsBitCycleRunner

    def _run(ms: str) -> list[str]:
        """在给定 MS 串下跑一轮虎钳循环并收集发出指令。"""
        machstate.ms_bits = ms
        sent: list[str] = []

        def send(cmd):
            """测试替身：记录指令并回放固定 MS 状态。"""
            sent.append(str(cmd))
            return "<Ready|MS:" + ms + ">"

        runner = _MsBitCycleRunner(
            send,
            bit_index=37,
            cmd_set_1="M242",
            cmd_set_0="M241",
            label_1="夹紧",
            label_0="松开",
            cycles=1,
            interval_ms=50,
            settle_values=(0, 1, 6),
            allow_missing_bit=True,
            timeout_sec=2.0,
        )
        out = runner._run()
        assert out.get("ok_rounds") == 1, out
        return sent

    sent6 = _run("0" * 37 + "6")
    assert sent6[0] == "M242" and "M241" in sent6, sent6
    sent_miss = _run("0" * 37)
    assert sent_miss[0] == "M242" and "M241" in sent_miss, sent_miss
    # 运动态 2/3 也不能空等离开稳态，否则 Ready 下 VCS 停在 2/3 时一条指令都不发
    sent_moving = _run("0" * 37 + "2")
    assert sent_moving[0] == "M242" and "M241" in sent_moving, sent_moving
    assert "?" not in sent_moving
    _ok("vise cycle sends M242/M241 when VCS=6, missing, or moving")


def test_ms_cycle_specs_construct() -> None:
    """_MS_CYCLE_SPECS 可覆盖默认 settle_values，不得与公共 kwargs 冲突。"""
    from ui.modules.auto_test_runner import _MS_CYCLE_SPECS
    from ui.modules.suite_runners import _MsBitCycleRunner

    def send(_cmd):
        """测试替身：忽略指令并返回空响应。"""
        return ""

    for name, _tag, spec in _MS_CYCLE_SPECS:
        kw = dict(cycles=1, settle_values=(0, 1), timeout_sec=0.1)
        kw.update(spec)
        runner = _MsBitCycleRunner(send, **kw)
        expect_settle = spec.get("settle_values", (0, 1))
        assert runner._settle_values == expect_settle, (name, runner._settle_values)
        assert runner._allow_missing_bit is bool(spec.get("allow_missing_bit", False))
    vise = next(item[2] for item in _MS_CYCLE_SPECS if item[0] == "虎钳自动测试")
    assert vise["cmd_set_1"] == "M242" and vise["cmd_set_0"] == "M241"
    assert vise["allow_missing_bit"] is True
    _ok("_MS_CYCLE_SPECS construct with overridden settle_values")


def test_fail_fast_logic() -> None:
    """失败即停：模拟队列截断判定（不启完整 Qt 页）。"""
    from ui.modules.auto_test_runner import _suite_result_is_pass

    history = [
        {"round": 1, "name": "A", "result": "OK"},
        {"round": 1, "name": "B", "result": "NG"},
    ]
    # 若失败即停，后续 C 不应入 history
    assert _suite_result_is_pass(history[0]["result"])
    assert not _suite_result_is_pass(history[1]["result"])
    remaining = ["C", "D"]
    if not _suite_result_is_pass(history[-1]["result"]):
        remaining = []
    assert remaining == []
    _ok("fail-fast queue truncation logic")


def test_screen_sn_hw_parse_and_runner() -> None:
    """REQUEST_SN 回包能解析出小屏硬件版本和 SN。"""
    from ui.modules.suite_runners import _ScreenSnHwRunner
    from utils.sn_entry import parse_screen_sn_hw_result

    raw = b'REPORT_SN_HWVERSION{"boardHwVersion":"0.5.9","sn":"PA2610000010029"}'
    assert parse_screen_sn_hw_result(raw.hex().upper()) == ("0.5.9", "PA2610000010029")
    seen: list[str] = []

    def send(cmd):
        """测试替身：记录指令并回固定 REPORT。"""
        seen.append(str(cmd))
        return raw

    out = _ScreenSnHwRunner(send)._run()
    assert seen == ["REQUEST_SN_HWVERSION"], seen
    assert out["board_hw"] == "0.5.9"
    assert out["sn"] == "PA2610000010029"
    assert str(out["result"]).startswith("OK")
    _ok("screen sn / hw version parse")


def test_tool_change_cycle_follows_selected_tools() -> None:
    """反复换刀按勾选顺序发 T，回包刀号一致即通过；拒绝指令则失败。"""
    from ui.modules.suite_runners import _ToolChangeCycleRunner

    sent: list[str] = []

    def send(cmd):
        """测试替身：T 指令回显目标刀号。"""
        text = str(cmd)
        sent.append(text)
        match = re.match(r"T(\d+)", text)
        if match:
            return f"<Idle|T:{match.group(1)}>"
        return "<Idle|T:0>"

    runner = _ToolChangeCycleRunner(
        send, tool_numbers=[2, 0, 2], cycles=3, interval_ms=200
    )
    out = runner._run()
    assert [item for item in sent if item.startswith("T")] == ["T2 M06", "T0 M06", "T2 M06"], sent
    assert out["result"] == "OK", out
    assert out["ok_rounds"] == 3

    rejected: list[str] = []

    def reject(cmd):
        """测试替身：换刀被固件拒绝。"""
        rejected.append(str(cmd))
        return "error:20"

    bad = _ToolChangeCycleRunner(reject, tool_numbers=[1], cycles=1, interval_ms=200)
    failed = bad._run()
    assert failed["result"] == "NG", failed
    assert rejected == ["T1 M06"], rejected
    _ok("tool change cycle follows selected tools")


def test_tool_change_command_uses_m06() -> None:
    """换刀指令补上 M06，执行器行号和完成应答也能识别。"""
    from ui.modules.tool_change_special_test import _parse_trigger_cmds
    from utils.tool_change_cmd import (
        ensure_tool_change_command,
        is_tool_change_command,
        tool_change_command,
        tool_change_response_complete,
    )

    assert tool_change_command(1) == "T1 M06"
    assert tool_change_command("T0") == "T0 M06"
    assert ensure_tool_change_command("T2") == "T2 M06"
    assert is_tool_change_command("T0 M06")
    assert is_tool_change_command("N1 T1 M06")
    assert not is_tool_change_command("T1")
    assert _parse_trigger_cmds("T0/!/~") == ["T0 M06", "!", "~"]
    assert _parse_trigger_cmds("M122/T1") == ["M122", "T1 M06"]
    assert tool_change_response_complete(b"ok\r\n")
    assert tool_change_response_complete(b"error:20")
    assert not tool_change_response_complete(b"<ATC|MPos:0,0,0>")
    _ok("tool change command uses M06")


def main() -> int:
    """运行本文件离线自测。"""
    test_soft_limit_max_cycles_api()
    test_dispatch_rfid_and_probe()
    test_suite_registry()
    test_registry_wiring_in_runner()
    test_registry_timeout_est_params()
    test_runner_execution_hardening()
    test_centering_g54_from_probe_center()
    test_centering_z_error_stats()
    test_z_centering_repeat_stats()
    test_z_centering_excel_export()
    test_zprobe_controller_reports_result()
    test_stroke_waits_for_probe_status()
    test_limit_trigger_stop_emits_finished()
    test_aggregate_selftest_runner_exists()
    test_precision_module_removed_from_runner()
    test_ms_bit_runner_api()
    test_drawbar_cycle_loosens_when_already_clamped()
    test_vise_ms_cycle_sends_when_vcs6_or_missing()
    test_ms_cycle_specs_construct()
    test_fail_fast_logic()
    test_screen_sn_hw_parse_and_runner()
    test_tool_change_cycle_follows_selected_tools()
    test_tool_change_command_uses_m06()
    print("\nAll auto_test_runner selftests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
