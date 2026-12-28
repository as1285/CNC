# -*- coding: utf-8 -*-
"""离线自测：自动化测试页交互与执行链（真建 Qt 页，不接真机）。

覆盖：
- 页面构建：分类分组、逐项徽标、注册表驱动的参数 SpinBox
- 交互：预设即选即用（含计数/预估）、筛选、重跑失败项、分类标题 已选/总数
- 执行：假控制器跑完整队列、失败即停、跳过当前项、启动宽限判 SKIP
- 健壮性：迟到 finished 不污染统计、停止/断连记账、总耗时冻结
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QApplication, QTabWidget

from utils.suite_registry import (
    HEADER_ITEMS,
    PRESETS,
    SCREEN_SN_ITEM_NAME,
    SUITE_ITEMS,
    VERSION_CHECK_ITEMS,
    item_param_specs,
    item_timeout_sec,
)

_FAILS: list[str] = []


def _ok(msg: str) -> None:
    """打印 [PASS] 标记。"""
    print(f"[PASS] {msg}")


def _check(cond: bool, msg: str) -> None:
    """条件不成立则记录失败并打印 [FAIL]。"""
    if not cond:
        _FAILS.append(msg)
        print(f"[FAIL] {msg}")


class FakeCtrl(QObject):
    """可控假控制器：立即或延迟回报指定结果。"""

    progress = Signal(str)
    finished = Signal(dict)

    def __init__(self, result: str = "OK", *, autostart: bool = True):
        """记录预期结果与是否自动进入运行态。"""
        super().__init__()
        self.result = result
        self.running = False
        self.autostart = autostart
        self.started_kw: dict = {}
        self.stopped = False

    def start(self, **kw):
        """记录启动参数；autostart 时进入运行态。"""
        self.started_kw = dict(kw)
        if not self.autostart:
            # 模拟「前置条件不满足直接 return」的控制器
            return
        self.running = True

    def emit_done(self, result: str | None = None):
        """模拟控制器结束并发射 finished。"""
        self.running = False
        self.finished.emit({"result": result or self.result})

    def stop(self):
        """标记已停止并退出运行态。"""
        self.stopped = True
        self.running = False


class FakeParent:
    """替代 MainWindow 的最小宿主。"""

    def __init__(self):
        """初始化日志与已发指令列表。"""
        self.logs: list[str] = []
        self.sent: list[str] = []

    def schedule_ui(self, _ms, fn):
        """测试替身：立即执行 UI 回调。"""
        fn()

    def send_command(self, cmd, **_kw):
        """测试替身：记录发出的指令。"""
        self.sent.append(str(cmd))
        return None

    def log(self, *_a, **_k):
        """测试替身：忽略日志。"""
        pass


def _build_page():
    """构建隔离 QSettings 的自动化测试页。"""
    from ui.modules.auto_test_runner import AutoTestRunner

    # 不让本地 QSettings 影响断言
    QSettings("CNC4TestTool", "AutoTestRunnerSelftest").clear()
    parent = FakeParent()
    nb = QTabWidget()
    runner = AutoTestRunner(
        parent,
        nb,
        lambda cmd, **kw: parent.sent.append(str(cmd)),
        lambda: True,
        parent.log,
    )
    runner._settings = QSettings("CNC4TestTool", "AutoTestRunnerSelftest")
    runner.create_tab(nb, tab_title="自动化测试")
    return runner, parent, nb


def _replace_controllers(runner, result_map: dict[str, str] | None = None):
    """把全部真控制器换成假控制器，便于离线跑队列。"""
    result_map = result_map or {}
    fakes: dict[str, FakeCtrl] = {}
    for name in list(runner._controllers):
        c = FakeCtrl(result_map.get(name, "OK"))
        c.progress.connect(lambda msg, n=name: None)
        c.finished.connect(runner._on_ctrl_finished)
        runner._controllers[name] = c
        fakes[name] = c
    return fakes


def _select(runner, names: list[str]) -> None:
    """按名称勾选测试项并刷新计数。"""
    for item in runner._test_items:
        on = item.name in names
        item.enabled = on
        if item.checkbox is not None:
            item.checkbox.setChecked(on)
    runner._update_count()


def test_page_build() -> None:
    """断言页面项数、徽标与参数 SpinBox 对齐注册表。"""
    runner, _parent, _nb = _build_page()
    _check(len(runner._test_items) == len(SUITE_ITEMS), "测试项数量应与注册表一致")
    _check(len(runner._controllers) == len(SUITE_ITEMS), "每项都应有控制器")
    _check(bool(getattr(runner, "_category_groups", None)), "应建立分类分组映射")
    from utils.suite_registry import item_detail

    for item in runner._test_items:
        _check(item.badge is not None, f"{item.name} 应有状态徽标")
        want = {p.key for p in item_param_specs(item.name)}
        got = set((item.param_spins or {}).keys())
        _check(want == got, f"{item.name} 参数 SpinBox 应与注册表一致: {want} vs {got}")
        btn = getattr(item, "detail_button", None)
        _check(btn is not None and btn.text() == "详情", f"{item.name} 右侧应有详情按钮")
        detail = item_detail(item.name)
        _check(bool(detail.strip()), f"{item.name} 应有实现说明")
    _check("装取刀RFID测试" not in {i.name for i in runner._test_items}, "装取刀RFID不应再出现在点检")
    _check(runner._screen_sn_btn is not None and runner._screen_sn_btn.text() == SCREEN_SN_ITEM_NAME, "应有获取 SN 按钮")
    _check("未读取" in runner._screen_hw_label.text() and "未读取" in runner._screen_sn_label.text(), "顶部应显示未读取")
    sn_item = next(i for i in runner._test_items if i.name == SCREEN_SN_ITEM_NAME)
    _check(sn_item.row_widget.parent() is runner._header_host, "SN 项应在列表顶部")
    _check(not any(i.enabled for i in runner._test_items), "无历史时默认应一项都不勾选")
    _check(runner._preset_combo.currentIndex() == 0, "场景预设应停在占位项")
    _check("已选 0/" in runner._count_label.text(), runner._count_label.text())
    for gb in runner._category_groups.values():
        _check(not gb._cat_check.isChecked(), f"{gb._btn.text()} 的分类全选默认不应勾上")
    _ok("页面构建：分类/徽标/参数 SpinBox/详情 与注册表一致")


def _build_spot_page(selected: list[str] | None = None):
    """构建点检测试页（刀库 + 外设），可预置已保存的勾选。"""
    from ui.modules.auto_test_runner import AutoTestRunner

    QSettings("CNC4TestTool", "AutoTestRunnerSelftest").clear()
    settings = QSettings("CNC4TestTool", "AutoTestRunnerSelftest")
    if selected is not None:
        settings.setValue("selected_items", selected)
    parent = FakeParent()
    nb = QTabWidget()
    runner = AutoTestRunner(
        parent,
        nb,
        lambda cmd, **kw: parent.sent.append(str(cmd)),
        lambda: True,
        parent.log,
        categories=("刀库", "外设"),
    )
    runner._settings = settings
    runner.create_tab(nb, tab_title="点检测试")
    return runner, settings


def test_spot_check_defaults_to_none_selected() -> None:
    """点检测试默认一项都不勾；旧版自动写回的整页点检只清一次。"""
    runner, _settings = _build_spot_page()
    _check(not any(i.enabled for i in runner._test_items), "点检页无历史时应全不选")
    _check(runner._preset_combo.currentData() in ("", None), "不应自动选中新版本点检")
    _check(runner.start_btn.isEnabled(), "未勾选时开始仍可点，用来提示先勾选")
    _check(runner.start_btn.property("intent") == "quiet", "未勾选时开始按钮不强调")
    _check(not runner.stop_btn.isEnabled(), "未运行时停止不可点")
    _check(runner.stop_btn.property("intent") == "quiet", "未运行时停止按钮弱化")

    runner, settings = _build_spot_page(["RFID读写测试"])
    on = {i.name for i in runner._test_items if i.enabled}
    _check(on == {"RFID读写测试"}, f"用户自己的部分勾选应保留，实际 {on}")
    _check(runner.start_btn.property("intent") == "primary", "有勾选时开始按钮是主操作")

    runner, settings = _build_spot_page(list(VERSION_CHECK_ITEMS))
    _check(not any(i.enabled for i in runner._test_items), "旧的整页点检勾选应清掉")
    settings.setValue("selected_items", list(VERSION_CHECK_ITEMS))
    runner._restore_settings()
    on = {i.name for i in runner._test_items if i.enabled}
    _check(on == set(VERSION_CHECK_ITEMS), f"迁移之后用户再全选应保留，实际 {on}")
    _ok("点检默认全不选，旧整页勾选只清一次")


def test_outside_items_leave_peripheral_group() -> None:
    """分中已从点检移除；RFID 读写并进外设组，排在第一行。"""
    runner, _p, _nb = _build_page()
    _check("分中测试-50x50" not in {i.name for i in runner._test_items}, "分中测试不应再出现在点检")
    _check(getattr(runner, "_outside_host", None) is None, "不应再有组外容器")
    _check("刀库" not in runner._category_groups, "刀库折叠组应已并进外设")
    peri = runner._category_groups["外设"]

    widgets = []
    layout = runner._check_layout
    for i in range(layout.count()):
        w = layout.itemAt(i).widget()
        if w is not None:
            widgets.append(w)
    header = getattr(runner, "_header_host", None)
    _check(header is not None and widgets.index(header) + 1 == widgets.index(peri), "小屏 SN 应直接接到外设")
    for item in runner._test_items:
        parent = item.row_widget.parent()
        if item.name in HEADER_ITEMS:
            _check(parent is header, f"{item.name} 应在顶部")
        elif item.category == "外设":
            _check(parent is peri._content, f"{item.name} 应留在外设分组内")
    inside = [
        i
        for i in runner._test_items
        if i.category == "外设" and i.name not in HEADER_ITEMS
    ]
    grid = peri.content_layout().itemAt(0).layout()
    first = grid.itemAtPosition(0, 0).widget()
    rfid = next(i for i in inside if i.name == "RFID读写测试")
    _check(first is rfid.row_widget, "RFID读写测试应排在外设组第一行")
    _check(f"/{len(inside)}" in peri._btn.text(), f"外设标题计数不符: {peri._btn.text()}")

    runner.deselect_all_btn.click()
    runner._set_category_checks("外设", True)
    _check(all(i.enabled for i in inside), "外设全选应勾满组内项")
    _check(rfid.enabled, "外设全选应包含 RFID读写测试")
    sn_item = next(i for i in runner._test_items if i.name == SCREEN_SN_ITEM_NAME)
    _check(not sn_item.enabled, "外设全选不应勾上顶部的小屏 SN 项")
    _ok("RFID读写测试已并进外设组")


def test_category_and_global_buttons_click() -> None:
    """点真按钮（而非直接调槽）：clicked 的 checked 参数不得顶掉分类名。"""
    runner, _p, _nb = _build_page()
    gb = runner._category_groups["回归"]
    reg_items = [i for i in runner._test_items if i.category == "回归"]
    other = [i for i in runner._test_items if i.category != "回归"]

    runner.deselect_all_btn.click()
    runner._set_category_checks("回归", True)
    _check(
        all(i.enabled for i in reg_items),
        f"分类全选应勾满该类，实际 {sum(1 for i in reg_items if i.enabled)}/{len(reg_items)}",
    )
    _check(not any(i.enabled for i in other), "分类全选不应影响其它分类")
    n = len(reg_items)
    _check(
        f"{n}/{n}" in gb._btn.text(),
        f"标题应更新为已选/总数，实际 {gb._btn.text()}",
    )

    runner._set_category_checks("回归", False)
    _check(not any(i.enabled for i in reg_items), "分类清空应清掉该类全部勾选")

    runner.select_all_btn.click()
    _check(all(i.enabled for i in runner._test_items), "顶部全选应勾满全部项")
    _check(runner.start_btn.property("intent") == "primary", "全选后开始按钮应强调")
    runner.deselect_all_btn.click()
    _check(not any(i.enabled for i in runner._test_items), "顶部全不选应清空全部勾选")
    _check(runner.start_btn.property("intent") == "quiet", "全不选后开始按钮应收回强调")
    _ok("分类/顶部 全选·清空 按钮点击生效")


def test_select_all_respects_filter() -> None:
    """筛选生效时，全选/清空只作用于可见项。"""
    runner, _p, _nb = _build_page()
    runner.deselect_all_btn.click()
    runner._apply_item_filter("rfid")
    visible = [i for i in runner._test_items if not i.row_widget.isHidden()]
    hidden = [i for i in runner._test_items if i.row_widget.isHidden()]
    _check(bool(visible) and bool(hidden), "筛选应同时留下可见项与隐藏项")

    runner.select_all_btn.click()
    _check(all(i.enabled for i in visible), "全选应勾满可见项")
    _check(not any(i.enabled for i in hidden), "全选不应勾选被筛掉的项")

    runner._apply_item_filter("")
    _ok("全选/清空 遵循筛选范围")


def test_new_coverage_items_wired() -> None:
    """精度项不再接线；点检外设链上的自动项都有控制器。"""
    runner, _p, _nb = _build_page()
    for name in (
        "G53重复精度-Y",
        "G53重复精度-Z",
        "回程间隙-Y",
        "回程间隙-Z",
    ):
        _check(name not in runner._controllers, f"{name} 应从套件移除")
    for name in (
        "虎钳自动测试",
        "第四轴往返丢步检查",
        "反复换刀自动测试",
        "进给倍率自动测试",
    ):
        _check(name in runner._controllers, f"{name} 应接入点检链")
    fakes = _replace_controllers(runner)
    _select(runner, ["刀库门自动测试"])
    runner._fail_fast_cb.setChecked(False)
    runner._fail_fast = False
    runner._start_all()
    got = fakes["刀库门自动测试"].started_kw
    _check(
        got.get("cycles") == 1,
        f"刀库门应传注册表默认参数，实际 {got}",
    )
    runner._stop_all()
    _ok("精度项已下线；点检外设链已接线，刀库门仍传注册表默认参数")


def test_peripheral_rounds_default_to_one() -> None:
    """外设循环项默认 1 轮；保存里的旧默认 3/2 会迁成 1，手改过的轮数保留。"""
    runner, _p, _nb = _build_page()
    names = (
        "主轴刀柄自动测试",
        "主轴转速自动测试",
        "探针自动测试",
        "刀库门自动测试",
        "辅助设备自动测试",
        "排渣螺杆自动测试",
    )
    for name in names:
        item = next(i for i in runner._test_items if i.name == name)
        key = "rounds" if name == "主轴转速自动测试" else "cycles"
        _check(int(item.start_kw.get(key, 0)) == 1, f"{name} 默认应为 1 轮，实际 {item.start_kw}")
        edit = item.param_spins[key]
        _check(edit.text() == "1", f"{name} 输入框应显示 1，实际 {edit.text()!r}")

    runner._settings.setValue("peripheral_round_default_rev", "")
    runner._settings.setValue(
        "item_params",
        [
            "主轴刀柄自动测试/cycles=3",
            "探针自动测试/cycles=5",
            "刀库门自动测试/cycles=3",
            "辅助设备自动测试/cycles=2",
        ],
    )
    runner._restore_item_params()
    runner._migrate_peripheral_round_defaults()
    by_name = {i.name: i for i in runner._test_items}
    _check(by_name["主轴刀柄自动测试"].start_kw["cycles"] == 1, "旧默认 3 轮应迁成 1")
    _check(by_name["刀库门自动测试"].start_kw["cycles"] == 1, "刀库门旧默认应迁成 1")
    _check(by_name["辅助设备自动测试"].start_kw["cycles"] == 1, "辅助设备旧默认 2 轮应迁成 1")
    _check(by_name["探针自动测试"].start_kw["cycles"] == 5, "手改过的 5 轮应保留")
    _check(by_name["主轴刀柄自动测试"].param_spins["cycles"].text() == "1", "迁移后输入框应显示 1")

    by_name["主轴刀柄自动测试"].start_kw["cycles"] = 3
    runner._migrate_peripheral_round_defaults()
    _check(by_name["主轴刀柄自动测试"].start_kw["cycles"] == 3, "迁移只做一次，之后改回 3 轮应保留")
    _ok("外设项默认 1 轮，旧默认值会迁移")


def test_choice_param_scenario() -> None:
    """场景下拉：写回 start_kw 且随启动参数下传。"""
    from utils.suite_registry import item_choice_specs

    runner, _p, _nb = _build_page()
    for name in ("主轴转速自动测试", "排渣螺杆自动测试"):
        item = next(i for i in runner._test_items if i.name == name)
        keys = {c.key for c in item_choice_specs(name)}
        _check(
            set(item.param_choices.keys()) == keys,
            f"{name} 场景下拉应与注册表一致: {keys} vs {set(item.param_choices)}",
        )
    item = next(i for i in runner._test_items if i.name == "主轴转速自动测试")
    combo = item.param_choices["scenario"]
    idx = combo.findData("speed_steps")
    _check(idx >= 0, "主轴转速应有 speed_steps 场景")
    combo.setCurrentIndex(idx)
    _check(
        item.start_kw.get("scenario") == "speed_steps",
        f"场景下拉应写回 start_kw，实际 {item.start_kw}",
    )
    fakes = _replace_controllers(runner)
    _select(runner, ["主轴转速自动测试"])
    runner._start_all()
    _check(
        fakes["主轴转速自动测试"].started_kw.get("scenario") == "speed_steps",
        f"场景应下传控制器，实际 {fakes['主轴转速自动测试'].started_kw}",
    )
    runner._stop_all()
    _ok("场景下拉写回并下传")


def test_real_runners_accept_registry_kw() -> None:
    """真控制器/Runner 必须接受注册表声明的全部 start_kw，避免启动即 FAIL。"""
    import inspect

    runner, _p, _nb = _build_page()
    for item in runner._test_items:
        ctrl = runner._controllers.get(item.name)
        if ctrl is None:
            _FAILS.append(f"{item.name} 无控制器")
            continue
        fn = getattr(ctrl, "start", None)
        if fn is None:
            _FAILS.append(f"{item.name} 控制器无 start")
            continue
        sig = inspect.signature(fn)
        has_var_kw = any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if has_var_kw:
            continue
        for key in item.start_kw:
            _check(
                key in sig.parameters,
                f"{item.name}: start() 不接受注册表参数 {key}（{list(sig.parameters)}）",
            )
    _ok("全部项的 start_kw 均可被控制器接受")


def test_param_spin_writes_start_kw() -> None:
    """断言参数框改动写回 start_kw 并传入控制器。"""
    from utils.suite_registry import item_param_specs

    runner, _p, _nb = _build_page()
    item = next(i for i in runner._test_items if i.name == "RFID读写测试")
    sp = item.param_spins["reads_per_round"]
    sp.setText("7")
    spec = next(p for p in item_param_specs("RFID读写测试") if p.key == "reads_per_round")
    runner._on_item_param_edited(item, "reads_per_round", sp, spec)
    _check(item.start_kw.get("reads_per_round") == 7, "输入框改动应写回 start_kw")
    # 参数应真正传给控制器
    fakes = _replace_controllers(runner)
    _select(runner, ["RFID读写测试"])
    runner._start_all()
    got = fakes["RFID读写测试"].started_kw
    _check(got.get("reads_per_round") == 7, f"启动参数应含 reads_per_round=7，实际 {got}")
    runner._stop_all()
    _ok("逐项参数写回 start_kw 并传入控制器")


def test_rfid_tool_checks() -> None:
    """RFID 读写测试用刀号复选框多选，并随启动参数下传。"""
    runner, _p, _nb = _build_page()
    item = next(i for i in runner._test_items if i.name == "RFID读写测试")
    boxes = item.param_checks["tool_numbers"]
    _check(set(boxes) == {1, 2, 3, 4, 5}, f"应有 T1–T5 复选框，实际 {set(boxes)}")
    _check(boxes[1].isChecked() and not any(boxes[n].isChecked() for n in (2, 3, 4, 5)), "默认只勾 T1")
    _check("tool_no" not in item.param_spins, "不应再保留单刀号输入框")

    boxes[2].setChecked(True)
    boxes[4].setChecked(True)
    _check(item.start_kw.get("tool_numbers") == [1, 2, 4], f"勾选应写回刀号，实际 {item.start_kw}")

    boxes[1].setChecked(False)
    boxes[2].setChecked(False)
    boxes[4].setChecked(False)
    _check(boxes[4].isChecked(), "至少保留最后一把刀")
    _check(item.start_kw.get("tool_numbers") == [4], f"清空时应留住最后一把，实际 {item.start_kw}")

    runner._settings.setValue("item_params", ["RFID读写测试/tool_no=2"])
    runner._restore_item_params()
    _check(item.start_kw.get("tool_numbers") == [2], "旧的单刀号应恢复成勾选")
    _check(boxes[2].isChecked() and not boxes[1].isChecked(), "恢复后界面应只勾 T2")

    boxes[1].setChecked(True)
    boxes[3].setChecked(True)
    fakes = _replace_controllers(runner)
    _select(runner, ["RFID读写测试"])
    runner._start_all()
    got = fakes["RFID读写测试"].started_kw
    _check(got.get("tool_numbers") == [1, 2, 3], f"启动应下传勾选刀号，实际 {got}")
    _check("tool_no" not in got, f"不应再传单刀号，实际 {got}")
    runner._stop_all()
    _ok("RFID 读写测试可勾选多把刀号")


def test_preset_and_filter_and_headers() -> None:
    """断言预设即选、筛选与分类标题计数。"""
    runner, _p, _nb = _build_page()
    # 预设条目应带项数与预估
    labels = [runner._preset_combo.itemText(i) for i in range(runner._preset_combo.count())]
    _check(any("项/约" in t for t in labels), f"预设条目应显示项数与预估: {labels[:3]}")
    # 即选即用
    idx = next(
        i
        for i in range(runner._preset_combo.count())
        if runner._preset_combo.itemData(i) == "刀库全套"
    )
    runner._preset_combo.setCurrentIndex(idx)
    on = {i.name for i in runner._test_items if i.enabled}
    _check(on == set(PRESETS["刀库全套"]), f"选中预设应立即勾选，实际 {len(on)} 项")
    # 分类标题显示 已选/总数；RFID 已并进外设，只勾这一项
    gb = runner._category_groups["外设"]
    peri_n = sum(
        1
        for i in runner._test_items
        if i.category == "外设" and i.name not in HEADER_ITEMS
    )
    _check(
        f"（1/{peri_n}）" in gb._btn.text(),
        f"分类标题应显示已选/总数，实际 {gb._btn.text()}",
    )
    # 预估标签
    _check("预估: 约" in runner._est_label.text(), "应显示预估耗时")
    # 筛选（用 isHidden 判断本体显隐，避免受折叠中的父容器影响）
    runner._apply_item_filter("rfid")
    shown = [i.name for i in runner._test_items if not i.row_widget.isHidden()]
    _check(
        shown and all("RFID" in n for n in shown),
        f"筛选 rfid 后应只剩 RFID 项: {shown}",
    )
    runner._apply_item_filter("")
    shown2 = [i for i in runner._test_items if not i.row_widget.isHidden()]
    _check(len(shown2) == len(SUITE_ITEMS), f"清空筛选应还原全部项，实际 {len(shown2)}")
    # 按标签筛选也应生效
    runner._apply_item_filter("spindle")
    tagged = {i.name for i in runner._test_items if not i.row_widget.isHidden()}
    want_tagged = {i.name for i in SUITE_ITEMS if "spindle" in i.tags}
    _check(
        tagged == want_tagged and len(tagged) >= 1,
        f"按标签 spindle 筛选应命中主轴相关项，实际 {sorted(tagged)}",
    )
    runner._apply_item_filter("")
    _ok("预设即选即用 + 筛选 + 分类标题计数")


def test_queue_run_and_badges() -> None:
    """断言假控制器队列跑完后徽标与统计正确。"""
    runner, _p, _nb = _build_page()
    fakes = _replace_controllers(runner)
    names = ["刀库原理回归", "虎钳原理回归", "对刀原理回归"]
    _select(runner, names)
    runner._fail_fast_cb.setChecked(False)
    runner._start_all()
    _check(runner.is_suite_running(), "开始后应处于运行态")
    _check(runner.skip_btn.isEnabled(), "运行中应可跳过当前项")
    _check(runner.start_btn.text() == "运行中", "运行中开始按钮应显示状态")
    _check(not runner.start_btn.isEnabled(), "运行中不可再次开始")
    _check(runner.start_btn.property("intent") == "busy", "运行中开始按钮应为进行中样式")
    _check(runner.stop_btn.isEnabled() and runner.stop_btn.property("intent") == "danger", "运行中停止应为危险操作")
    _check(runner.skip_btn.property("intent") == "warn", "运行中跳过应为警示操作")
    done = []
    for _ in range(len(names)):
        cur = runner._current_test_name
        item = next(i for i in runner._test_items if i.name == cur)
        _check(item.badge.text() == "运行中", f"{cur} 运行中徽标")
        done.append(cur)
        fakes[cur].emit_done("OK")
        runner._run_next_test(runner._run_gen)
    _check(sorted(done) == sorted(names), f"应逐项执行完，实际 {done}")
    _check(not runner.is_suite_running(), "跑完应退出运行态")
    _check(len(runner._round_history) == 3, f"历史应 3 条，实际 {runner._round_history}")
    for n in names:
        item = next(i for i in runner._test_items if i.name == n)
        _check(item.badge.text() == "通过", f"{n} 应显示通过徽标")
    _check(runner._stat_pass_label.text() == "3", "统计通过数应为 3")
    _check(runner.start_btn.text() == "开始测试" and runner.start_btn.isEnabled(), "结束后恢复开始")
    _check(runner.start_btn.property("intent") == "primary", "结束后仍有勾选，开始保持主操作")
    _check(not runner.stop_btn.isEnabled() and runner.stop_btn.property("intent") == "quiet", "结束后停止不可点")
    _ok("队列执行 + 逐项徽标 + 统计")


def test_fail_fast_and_rerun_failed() -> None:
    """断言失败即停截断队列且可只重跑失败项。"""
    runner, _p, _nb = _build_page()
    fakes = _replace_controllers(runner, {"虎钳原理回归": "NG"})
    names = ["刀库原理回归", "虎钳原理回归", "对刀原理回归"]
    _select(runner, names)
    runner._fail_fast_cb.setChecked(True)
    runner._fail_fast = True
    runner._start_all()
    first = runner._current_test_name
    fakes[first].emit_done("OK")
    runner._run_next_test(runner._run_gen)
    second = runner._current_test_name
    fakes[second].emit_done("NG")
    _check(not runner.is_suite_running(), "失败即停后应结束")
    _check(len(runner._round_history) == 2, f"失败即停应只 2 条历史: {runner._round_history}")
    failed = runner._failed_item_names()
    _check(failed == [second], f"未通过项应为 {second}，实际 {failed}")
    _check(runner.rerun_failed_btn.isEnabled(), "应可重跑失败项")
    _check(runner.rerun_failed_btn.property("intent") == "warn", "有失败项时重跑按钮应亮起")
    runner._select_failed_only()
    on = {i.name for i in runner._test_items if i.enabled}
    _check(on == {second}, f"重跑失败项应只勾选 {second}，实际 {on}")
    _ok("失败即停 + 重跑失败项")


def test_skip_current_item() -> None:
    """断言跳过当前项记账且不触发失败即停。"""
    runner, _p, _nb = _build_page()
    fakes = _replace_controllers(runner)
    names = ["刀库原理回归", "虎钳原理回归"]
    _select(runner, names)
    runner._fail_fast_cb.setChecked(True)
    runner._fail_fast = True
    runner._start_all()
    cur = runner._current_test_name
    runner._skip_current_test()
    _check(fakes[cur].stopped, "跳过应停止当前控制器")
    hist = runner._round_history
    _check(hist and hist[-1]["result"] == "SKIP:用户跳过", f"应记跳过，实际 {hist}")
    # 跳过不应触发失败即停
    _check(runner.is_suite_running(), "用户跳过不应中止整轮")
    item = next(i for i in runner._test_items if i.name == cur)
    _check(item.badge.text() == "跳过", "应显示跳过徽标")
    runner._stop_all()
    _ok("跳过当前项不触发失败即停")


def test_start_grace_marks_skip() -> None:
    """控制器未进入运行态（前置条件不满足）应判 SKIP，而非干等超时。"""
    runner, _p, _nb = _build_page()
    fakes = _replace_controllers(runner)
    target = "RFID读写测试"
    fakes[target].autostart = False
    _select(runner, [target])
    runner._fail_fast_cb.setChecked(False)
    runner._fail_fast = False
    runner._start_all()
    gen, idx = runner._run_gen, runner._running_index
    runner._check_start_grace(gen, idx)
    hist = runner._round_history
    _check(hist and hist[-1]["result"] == "SKIP:未启动", f"应判 SKIP:未启动，实际 {hist}")
    _ok("启动宽限：未进入运行态判 SKIP")


def test_per_item_timeout_from_registry() -> None:
    """断言逐项超时应取自注册表而非默认值。"""
    runner, _p, _nb = _build_page()
    _replace_controllers(runner)
    _select(runner, ["排渣螺杆自动测试"])
    runner._start_all()
    want = int(item_timeout_sec("排渣螺杆自动测试") * 1000)
    _check(
        runner._current_timeout_ms == want,
        f"超时应取注册表值 {want}，实际 {runner._current_timeout_ms}",
    )
    _check(want != runner._TEST_TIMEOUT_MS, "排渣螺杆超时应不同于默认值（证明逐项生效）")
    runner._stop_all()
    _ok("逐项超时取自注册表")


def test_late_finished_ignored() -> None:
    """停止后迟到的 finished 不应污染统计。"""
    runner, _p, _nb = _build_page()
    fakes = _replace_controllers(runner)
    _select(runner, ["刀库原理回归"])
    runner._start_all()
    cur = runner._current_test_name
    runner._stop_all()
    n_before = len(runner._round_history)
    elapsed_before = runner._suite_elapsed_sec
    fakes[cur].emit_done("OK")
    _check(len(runner._round_history) == n_before, "迟到 finished 不应新增历史")
    _check(runner._suite_elapsed_sec == elapsed_before, "结束后总耗时应冻结")
    hist = runner._round_history
    _check(hist and hist[-1]["result"] == "STOPPED", f"停止应记 STOPPED，实际 {hist}")
    _ok("迟到 finished 丢弃 + 总耗时冻结")


def test_elapsed_frozen_after_finish() -> None:
    """断言套件结束后刷新统计不再累加耗时。"""
    runner, _p, _nb = _build_page()
    fakes = _replace_controllers(runner)
    _select(runner, ["刀库原理回归"])
    runner._fail_fast_cb.setChecked(False)
    runner._fail_fast = False
    runner._start_all()
    fakes[runner._current_test_name].emit_done("OK")
    runner._run_next_test(runner._run_gen)
    frozen = runner._suite_elapsed_sec
    time.sleep(0.35)
    runner._refresh_stats_ui()
    _check(
        abs(runner._suite_elapsed_sec - frozen) < 1e-6,
        "结束后刷新统计不应让总耗时继续增长",
    )
    _ok("结束后统计刷新不再累加耗时")


def test_disconnect_without_run_is_quiet() -> None:
    """断言未跑套件时断连不刷假汇总。"""
    runner, _p, _nb = _build_page()
    _replace_controllers(runner)
    before = runner.result_text.toPlainText()
    runner.halt_for_serial_disconnect()
    after = runner.result_text.toPlainText()
    _check(before == after, "未跑套件时断连不应输出汇总")
    _check(not runner._last_summary_lines, "未跑套件时断连不应写入汇总缓存")
    _ok("未运行时断连不刷假汇总")


def test_disconnect_during_run_records_fail() -> None:
    """断言运行中断连记账失败并恢复 UI。"""
    runner, _p, _nb = _build_page()
    _replace_controllers(runner)
    _select(runner, ["刀库原理回归", "虎钳原理回归"])
    runner._start_all()
    runner.halt_for_serial_disconnect()
    hist = runner._round_history
    _check(
        hist and "连接断开" in str(hist[-1]["result"]),
        f"运行中断连应记失败，实际 {hist}",
    )
    _check(not runner.is_suite_running(), "断连后应退出运行态")
    _check(runner.start_btn.isEnabled(), "断连后应恢复开始按钮")
    _ok("运行中断连记账并恢复 UI")


def main() -> int:
    """运行本文件离线自测。"""
    app = QApplication.instance() or QApplication([])
    tests = (
        test_page_build,
        test_spot_check_defaults_to_none_selected,
        test_outside_items_leave_peripheral_group,
        test_category_and_global_buttons_click,
        test_select_all_respects_filter,
        test_new_coverage_items_wired,
        test_peripheral_rounds_default_to_one,
        test_choice_param_scenario,
        test_real_runners_accept_registry_kw,
        test_param_spin_writes_start_kw,
        test_rfid_tool_checks,
        test_preset_and_filter_and_headers,
        test_queue_run_and_badges,
        test_fail_fast_and_rerun_failed,
        test_skip_current_item,
        test_start_grace_marks_skip,
        test_per_item_timeout_from_registry,
        test_late_finished_ignored,
        test_elapsed_frozen_after_finish,
        test_disconnect_without_run_is_quiet,
        test_disconnect_during_run_records_fail,
    )
    for fn in tests:
        try:
            fn()
        except Exception as e:
            _FAILS.append(f"{fn.__name__}: {e!r}")
            print(f"[FAIL] {fn.__name__}: {e!r}")
    QSettings("CNC4TestTool", "AutoTestRunnerSelftest").clear()
    if _FAILS:
        print(f"\n{len(_FAILS)} 项失败:")
        for f in _FAILS:
            print(f"  - {f}")
        code = 1
    else:
        print("\nAll auto test suite UI selftests passed.")
        code = 0
    # 页内 QTimer 还挂着时销毁 QApplication 会在 Windows 上访问违规。
    # 在局部对象还活着时直接退出，跳过 Qt 析构。
    sys.stdout.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
