# -*- coding: utf-8 -*-
"""离线自测：自动化套件页（真建 Qt 页，控制器换成假的，不接真机）。

覆盖：
- 页面：分组列表、参数区、说明，与注册表一致；点检和回归各只接自己的项
- 选择：分组三态勾选、筛选范围、预设、运行中锁定
- 设置：保存恢复、旧版勾选/参数/轮数迁移
- 调度：顺序执行、失败即停、跳过、超时、启动宽限、停止、断连
- 迟到信号：被跳过的项后来才发 finished，不能算到下一项头上，也不能和下一项同时跑
"""

from __future__ import annotations

import inspect
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtWidgets import QApplication, QMessageBox, QTabWidget

from ui.modules.suite.item_tree import COL_ELAPSED, COL_EST, COL_NAME, COL_PARAMS, COL_RESULT
from ui.modules.suite.results import classify
from ui.modules.auto_test_runner import AutoTestRunner
from utils.suite_registry import (
    PRESETS,
    SCREEN_SN_ITEM_NAME,
    SUITE_BY_NAME,
    VERSION_CHECK_ITEMS,
    items_in,
)

SPOT = ("外设",)
REGRESSION = ("回归",)
RFID = "RFID读写测试"

_warnings: list[str] = []
_tmp = tempfile.TemporaryDirectory()
_store_no = 0


class FakeCtrl(QObject):
    """可控假控制器。"""

    finished = Signal(dict)

    def __init__(self, *, autostart: bool = True, slow_stop: bool = False):
        """``slow_stop``：stop() 之后仍在运行，模拟后台线程还没退出。"""
        super().__init__()
        self.running = False
        self.autostart = autostart
        self.slow_stop = slow_stop
        self.starts: list[dict] = []
        self.stopped = 0

    def start(self, **kw):
        """记录启动参数。"""
        self.starts.append(kw)
        self.running = self.autostart

    def stop(self):
        """记录停止。"""
        self.stopped += 1
        if not self.slow_stop:
            self.running = False

    def done(self, result: str = "OK", **extra):
        """回报结束。"""
        self.running = False
        self.finished.emit({"result": result, **extra})


class FakeParent:
    """替代 MainWindow 的最小宿主。"""

    def __init__(self):
        """记录已发指令。"""
        self.sent: list[str] = []

    def schedule_ui(self, _ms, fn):
        """立即执行。"""
        fn()

    def send_command(self, cmd, **_kw):
        """记录指令。"""
        self.sent.append(str(cmd))


def _store() -> QSettings:
    """每次一个全新的设置文件，不碰本机 QSettings。"""
    global _store_no
    _store_no += 1
    return QSettings(f"{_tmp.name}/s{_store_no}.ini", QSettings.Format.IniFormat)


def _page(categories=SPOT, store: QSettings | None = None) -> AutoTestRunner:
    """建一页。"""
    parent = FakeParent()
    nb = QTabWidget()
    runner = AutoTestRunner(
        parent,
        nb,
        lambda cmd, **_kw: parent.sent.append(str(cmd)),
        lambda: True,
        print,
        categories=categories,
        settings_store=store or _store(),
    )
    runner.create_tab(nb, tab_title="自动化测试")
    runner.keep = nb
    # 缩短等待，自测不用干等
    runner.scheduler.STEP_GAP_MS = 0
    runner.scheduler.RETIRE_POLL_MS = 5
    runner.scheduler.RETIRE_SETTLE_SEC = 0.03
    return runner


def _fake(runner: AutoTestRunner, **overrides: FakeCtrl) -> dict[str, FakeCtrl]:
    """全部换成假控制器。"""
    fakes = {}
    for item in runner.items:
        ctrl = overrides.get(item.name) or FakeCtrl()
        runner.scheduler.register(item.name, ctrl)
        fakes[item.name] = ctrl
    return fakes


def _wait(cond, sec: float = 3.0) -> None:
    """处理事件直到条件成立。"""
    end = time.monotonic() + sec
    while not cond():
        assert time.monotonic() < end, f"等待超时: {inspect.getsource(cond).strip()}"
        QApplication.processEvents()
        time.sleep(0.002)


def _pump(sec: float) -> None:
    """处理一段时间事件。"""
    end = time.monotonic() + sec
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.002)


def _checked(runner) -> set[str]:
    """勾选的项。"""
    return {i.name for i in runner.selected_items()}


def _results(runner) -> list[tuple[str, str]]:
    """(项名, 结果) 历史。"""
    return [(r.name, r.result) for r in runner.scheduler.history]


# ---------------------------------------------------------------- 页面
def test_page_matches_registry() -> None:
    """列表的行、分组、顺序、参数、说明都来自注册表；每页只接自己的项。"""
    for cats in (SPOT, REGRESSION):
        runner = _page(cats)
        specs = items_in(cats)
        assert set(runner.scheduler.controllers) == {s.name for s in specs}
        rows = []
        for g in range(runner.tree.topLevelItemCount()):
            node = runner.tree.topLevelItem(g)
            rows += [node.child(i).text(COL_NAME) for i in range(node.childCount())]
        assert rows == [s.name for s in specs], "从上到下应等于执行顺序"
        for item in runner.items:
            leaf = runner.tree.leaf(item.name)
            runner.tree.setCurrentItem(leaf)
            assert leaf.parent() is runner.tree.group_node(item.spec.group)
            assert set(runner.panel.editors) == {f.key for f in item.spec.fields}, item.name
            assert runner.detail_text.toPlainText().strip() == item.spec.detail
            assert leaf.text(COL_EST)
        assert not _checked(runner), "没有历史时一项都不勾"
    assert _page(SPOT).sn_label is not None
    assert _page(REGRESSION).sn_label is None


def test_controllers_accept_registry_kw() -> None:
    """真控制器必须接受注册表声明的全部参数，否则一启动就失败。"""
    for cats in (SPOT, REGRESSION):
        runner = _page(cats)
        for item in runner.items:
            sig = inspect.signature(runner.scheduler.controllers[item.name].start)
            sig.bind(**item.start_kw)


# ---------------------------------------------------------------- 选择与参数
def test_group_check_and_filter() -> None:
    """分组勾选三态；筛选后只作用于看得见的项。"""
    runner = _page()
    tree = runner.tree
    node = tree.group_node("主轴")
    names = {i.name for i in runner.items if i.spec.group == "主轴"}
    node.setCheckState(COL_NAME, Qt.CheckState.Checked)
    assert _checked(runner) == names
    assert f"（{len(names)}/{len(names)}）" in node.text(COL_NAME)
    tree.leaf("主轴刀柄自动测试").setCheckState(COL_NAME, Qt.CheckState.Unchecked)
    assert node.checkState(COL_NAME) == Qt.CheckState.PartiallyChecked
    node.setCheckState(COL_NAME, Qt.CheckState.Unchecked)
    assert not _checked(runner)

    runner.filter_edit.setText("rfid")
    runner.select_all_btn.click()
    assert _checked(runner) == {RFID}
    assert tree.group_node("主轴").isHidden()
    runner.filter_edit.setText("转速")
    node.setCheckState(COL_NAME, Qt.CheckState.Checked)
    assert _checked(runner) == {RFID, "主轴转速自动测试"}
    runner.clear_btn.click()
    assert _checked(runner) == {RFID}, "清空也只清看得见的"
    runner.filter_edit.clear()
    assert len(tree.visible_items()) == len(runner.items)
    runner.filter_edit.setText("spindle")
    assert [i.name for i in tree.visible_items()] == ["主轴转速自动测试"], "标签也能筛"


def test_presets() -> None:
    """每页只列本页跑得了的预设；选了就勾上，同一个可以再选一次。"""
    for cats in (SPOT, REGRESSION):
        runner = _page(cats)
        combo = runner.preset_combo
        keys = [combo.itemData(i) for i in range(1, combo.count())]
        assert keys == [
            k for k, v in PRESETS.items() if SUITE_BY_NAME[v[0]].category == cats[0]
        ]
        for key in (*keys, keys[-1]):
            runner.clear_btn.click()
            combo.setCurrentIndex(combo.findData(key))
            combo.activated.emit(combo.currentIndex())
            assert _checked(runner) == set(PRESETS[key])
            assert combo.currentIndex() == 0


def test_params_write_back() -> None:
    """参数控件写回测试项，列表和预估跟着变，并传给控制器。"""
    runner = _page()
    fakes = _fake(runner)
    item = runner.by_name[RFID]
    leaf = runner.tree.leaf(RFID)
    runner.tree.setCurrentItem(leaf)
    boxes = runner.panel.editors["tool_numbers"]
    assert [n for n, b in boxes.items() if b.isChecked()] == [1]
    est = item.est_sec
    boxes[3].setChecked(True)
    boxes[1].setChecked(False)
    boxes[3].setChecked(False)
    assert boxes[3].isChecked() and item.start_kw["tool_numbers"] == [3], "至少保留一把刀"
    boxes[2].setChecked(True)
    runner.panel.editors["round_count"].setValue(5)
    assert leaf.text(COL_PARAMS) == "T2、T3 · 5轮 · 读3次"
    assert item.est_sec == est * 10 and item.timeout_sec == 6000
    assert SUITE_BY_NAME[RFID].start_kw["tool_numbers"] == [1], "不能改到注册表"

    speed = "主轴转速自动测试"
    runner.tree.setCurrentItem(runner.tree.leaf(speed))
    combo = runner.panel.editors["scenario"]
    combo.setCurrentIndex(combo.findData("speed_steps"))
    runner.tree.select_only([RFID, speed])
    runner.start()
    assert fakes[RFID].starts == [{"tool_numbers": [2, 3], "round_count": 5, "reads_per_round": 3}]
    assert runner.scheduler.current.timeout_sec == 6000
    fakes[RFID].done()
    _wait(lambda: fakes[speed].starts)
    assert fakes[speed].starts[0]["scenario"] == "speed_steps"
    runner.stop_btn.click()


def test_settings_roundtrip_and_migration() -> None:
    """设置能恢复；旧版的整页勾选、旧项名、旧默认轮数各迁移一次。"""
    store = _store()
    first = _page(store=store)
    first.tree.select_only([RFID, "探针自动测试"])
    first.by_name[RFID].set_param("tool_numbers", [2, 4])
    first.rounds_spin.setValue(3)
    first.fail_fast_cb.setChecked(False)
    again = _page(store=store)
    assert _checked(again) == {RFID, "探针自动测试"}
    assert again.by_name[RFID].start_kw["tool_numbers"] == [2, 4]
    assert again.rounds_spin.value() == 3 and not again.fail_fast_cb.isChecked()

    old = _store()
    old.setValue("selected_items", list(VERSION_CHECK_ITEMS))
    old.setValue(
        "item_params",
        [
            f"{RFID}/tool_no=2",
            "主轴刀柄自动测试/cycles=3",
            "探针自动测试/cycles=5",
            "辅助设备自动测试/cycles=2",
            "虎钳自动测试/cycles=9999",
            "不存在的项/cycles=1",
            "乱写",
        ],
    )
    runner = _page(store=old)
    assert not _checked(runner), "旧版自动写回的整页勾选应清掉"
    got = {n: i.start_kw for n, i in runner.by_name.items()}
    assert got[RFID]["tool_numbers"] == [2]
    assert got["主轴刀柄自动测试"]["cycles"] == 1
    assert got["辅助设备自动测试"]["cycles"] == 1
    assert got["探针自动测试"]["cycles"] == 5, "用户改过的轮数保留"
    assert got["虎钳自动测试"]["cycles"] == 1, "越界值忽略"
    runner.select_all_btn.click()
    runner.by_name["主轴刀柄自动测试"].set_param("cycles", 3)
    runner._save_settings()
    later = _page(store=old)
    assert len(_checked(later)) == len(later.items), "迁移只做一次"
    assert later.by_name["主轴刀柄自动测试"].start_kw["cycles"] == 3

    alias = _store()
    alias.setValue("selected_items", ["RFID读取测试"])
    assert _checked(_page(store=alias)) == {RFID}


# ---------------------------------------------------------------- 调度
def test_run_queue() -> None:
    """按顺序跑完多轮；状态、进度、按钮、报告正确；运行中全部锁住。"""
    runner = _page(REGRESSION)
    fakes = _fake(runner)
    names = ["主轴原理回归", "刀库原理回归"]
    runner.tree.select_only(reversed(names))
    runner.rounds_spin.setValue(2)
    assert runner.start_btn.property("intent") == "primary"
    runner.start_btn.click()
    assert runner.is_suite_running()
    assert runner.start_btn.text() == "运行中" and not runner.start_btn.isEnabled()
    assert runner.skip_btn.isEnabled() and runner.stop_btn.property("intent") == "danger"
    leaf = runner.tree.leaf(names[0])
    assert leaf.text(COL_RESULT) == "运行中"
    assert runner.tree.leaf(names[1]).text(COL_RESULT) == "待测"
    runner.tree.setCurrentItem(runner.tree.leaf("排渣螺杆原理回归"))
    assert not runner.panel.editors["run_sec"].isEnabled(), "运行中参数要锁住"
    for node in (leaf, leaf.parent()):
        assert not node.flags() & Qt.ItemFlag.ItemIsUserCheckable, "运行中勾选要锁住"
    for lap in range(2):
        for name in names:
            _wait(lambda: len(fakes[name].starts) == lap + 1)
            fakes[name].done("OK" if lap == 0 or name == names[0] else "DONE")
    _wait(lambda: not runner.is_suite_running())
    assert [r.name for r in runner.scheduler.history] == names * 2
    assert leaf.text(COL_RESULT) == "通过" and leaf.text(COL_ELAPSED)
    assert leaf.flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert runner.start_btn.text() == "开始测试" and not runner.stop_btn.isEnabled()
    assert "通过 4" in runner.stats_label.text()
    text = "\n".join(runner.last_report.summary_lines())
    assert "全部跑完" in text and "第 2/2 轮" in text
    frozen = runner.scheduler.elapsed_sec
    time.sleep(0.05)
    assert runner.scheduler.elapsed_sec == frozen, "结束后用时冻结"


def test_fail_fast_and_pick_failed() -> None:
    """失败即停只认失败；跳过不会中止。之后能一键勾出没通过的项。"""
    runner = _page(REGRESSION)
    fakes = _fake(runner)
    a, b, c = "主轴原理回归", "刀库原理回归", "对刀原理回归"
    runner.tree.select_only([a, b, c])
    runner.start()
    fakes[a].done("SKIP")
    _wait(lambda: fakes[b].starts)
    fakes[b].done("NG", detail="门没到位")
    _wait(lambda: not runner.is_suite_running())
    assert _results(runner) == [(a, "SKIP"), (b, "NG (门没到位)")]
    assert not fakes[c].starts
    text = "\n".join(runner.last_report.summary_lines())
    assert f"[未执行] {c}" in text and "通过 0，失败 1，跳过 1" in text
    assert runner.pick_failed_btn.isEnabled()
    runner.pick_failed_btn.click()
    assert _checked(runner) == {a, b}


def test_skip_ignores_late_finished() -> None:
    """跳过后线程还没退：等它退了才跑下一项，它迟到的结果不能记给下一项。"""
    a, b = "刀库原理回归", "虎钳原理回归"
    runner = _page(REGRESSION)
    fakes = _fake(runner, **{a: FakeCtrl(slow_stop=True)})
    runner.tree.select_only([a, b])
    runner.start()
    runner.skip_btn.click()
    assert fakes[a].stopped == 1
    _pump(0.1)
    assert not fakes[b].starts, "上一项没停稳不能开始下一项"
    fakes[a].done("STOPPED")
    _wait(lambda: fakes[b].starts)
    _pump(0.05)
    assert _results(runner) == [(a, "SKIP:用户跳过")]
    fakes[b].done("OK")
    _wait(lambda: not runner.is_suite_running())
    assert _results(runner) == [(a, "SKIP:用户跳过"), (b, "OK")]


def test_stuck_controller() -> None:
    """一直停不下来的控制器：到上限就继续；再轮到它时记失败，不重复启动。"""
    a, b = "刀库原理回归", "虎钳原理回归"
    runner = _page(REGRESSION)
    fakes = _fake(runner, **{a: FakeCtrl(slow_stop=True)})
    runner.scheduler.RETIRE_LIMIT_SEC = 0.05
    runner.fail_fast_cb.setChecked(False)
    runner.rounds_spin.setValue(2)
    runner.tree.select_only([a, b])
    runner.start()
    runner.scheduler._timeout.start(1)
    _wait(lambda: len(fakes[b].starts) == 1)
    fakes[b].done()
    _wait(lambda: len(fakes[b].starts) == 2)
    fakes[b].done()
    _wait(lambda: not runner.is_suite_running())
    assert _results(runner)[0] == (a, "TIMEOUT")
    assert _results(runner)[2] == (a, "FAIL: 上一次运行仍未退出")
    assert len(fakes[a].starts) == 1


def test_start_grace() -> None:
    """控制器没进入运行态记为跳过，不用等到超时。"""
    runner = _page()
    _fake(runner, **{RFID: FakeCtrl(autostart=False)})
    runner.scheduler.START_GRACE_MS = 10
    runner.tree.select_only([RFID])
    runner.start()
    _wait(lambda: not runner.is_suite_running())
    assert _results(runner) == [(RFID, "SKIP:未启动")]


def test_stop_and_disconnect() -> None:
    """停止和断连都给当前项记一笔并恢复界面；没在跑时断连不输出任何东西。"""
    a, b = "刀库原理回归", "虎钳原理回归"
    runner = _page(REGRESSION)
    fakes = _fake(runner)
    before = runner.result_text.toPlainText()
    runner.halt_for_serial_disconnect()
    assert runner.result_text.toPlainText() == before and runner.last_report is None
    runner.tree.select_only([a, b])
    runner.start()
    runner.stop_btn.click()
    assert _results(runner) == [(a, "STOPPED")] and fakes[a].stopped == 1
    fakes[a].done("OK")
    _pump(0.05)
    assert _results(runner) == [(a, "STOPPED")], "停止后迟到的结果要丢掉"
    assert runner.tree.leaf(a).text(COL_RESULT) == "已停止"
    assert runner.tree.leaf(b).text(COL_RESULT) == ""
    runner.start()
    _wait(lambda: len(fakes[a].starts) == 2)
    runner.halt_for_serial_disconnect()
    assert _results(runner) == [(a, "FAIL: 连接断开")]
    assert runner.start_btn.isEnabled() and not runner.is_suite_running()


def test_polling_pauses_for_long_reads() -> None:
    """读长回包的项暂停 ? 轮询，换到普通项再恢复，结束后停掉。"""
    runner = _page()
    fakes = _fake(runner)
    probe = "探针自动测试"
    runner.tree.select_only([SCREEN_SN_ITEM_NAME, probe])
    runner.start()
    assert not runner._poll_timer.isActive()
    fakes[SCREEN_SN_ITEM_NAME].done("OK", board_hw="V9", sn="SN123")
    _wait(lambda: fakes[probe].starts)
    assert "V9" in runner.sn_label.text() and "SN123" in runner.sn_label.text()
    assert runner._poll_timer.isActive()
    fakes[probe].done()
    _wait(lambda: not runner.is_suite_running())
    assert not runner._poll_timer.isActive()


def test_start_refused() -> None:
    """没勾选、没连接、另一页在跑时不开始，并说明原因。"""
    spot, reg = _page(SPOT), _page(REGRESSION)
    _fake(spot)
    fakes = _fake(reg)
    spot.start()
    assert "勾选" in _warnings[-1]
    spot.tree.select_only([RFID])
    spot.is_connected = lambda: False
    spot.start()
    assert "连接" in _warnings[-1]
    spot.is_connected = lambda: True
    reg.tree.select_only(["刀库原理回归"])
    reg.start()
    spot.start()
    assert "另一页" in _warnings[-1] and not spot.is_suite_running()
    assert not spot.needs_serial_rx(b"x")
    fakes["刀库原理回归"].done()
    _wait(lambda: not reg.is_suite_running())
    spot.start()
    assert spot.is_suite_running() and spot.needs_serial_rx(b"x")
    spot.shutdown()
    assert not spot.is_suite_running()


def test_report_files() -> None:
    """TXT / CSV / Word 都能写出来，内容是运行当时的参数。"""
    runner = _page(REGRESSION)
    fakes = _fake(runner)
    name = "排渣螺杆原理回归"
    runner.tree.select_only([name])
    runner.start()
    fakes[name].done("FAIL: 位值不对")
    _wait(lambda: not runner.is_suite_running())
    runner.tree.select_only([])
    report = runner.last_report
    base = Path(_tmp.name) / "report"
    report.write_txt(f"{base}.txt")
    report.write_csv(f"{base}.csv")
    report.write_docx(f"{base}.docx")
    assert "位值不对" in Path(f"{base}.txt").read_text(encoding="utf-8")
    csv_text = Path(f"{base}.csv").read_text(encoding="utf-8-sig")
    assert name in csv_text and "失败" in csv_text and "150" in csv_text
    assert Path(f"{base}.docx").stat().st_size > 0


def test_classify() -> None:
    """结果串分类。"""
    for text, kind in (
        ("OK", "pass"),
        ("OK 硬件版本 V1 SN 2", "pass"),
        ("DONE", "pass"),
        ("NG", "fail"),
        ("TIMEOUT", "fail"),
        ("FAIL: OK 没收到", "fail"),
        ("SKIP:用户跳过", "skip"),
        ("STOPPED", "stopped"),
        ("", "fail"),
        ("奇怪的文本", "fail"),
    ):
        assert classify(text) == kind, text


def main() -> int:
    """逐个运行本文件的 test_*。"""
    app = QApplication.instance() or QApplication([])
    QMessageBox.warning = lambda _p, _t, text: _warnings.append(text)
    # 日志和自动汇总写到临时目录
    os.chdir(_tmp.name)
    failed = 0
    for name, fn in list(globals().items()):
        if not name.startswith("test_"):
            continue
        try:
            fn()
            print(f"[PASS] {fn.__doc__.strip()}")
        except Exception as e:
            failed += 1
            line = e.__traceback__
            while line.tb_next:
                line = line.tb_next
            print(f"[FAIL] {name} 第 {line.tb_lineno} 行: {e!r}")
    print(f"\n{failed} 项失败" if failed else "\nAll auto test suite UI selftests passed.")
    # 页内 QTimer 还挂着时销毁 QApplication 会在 Windows 上访问违规，直接退出。
    sys.stdout.flush()
    os.chdir(ROOT)
    _tmp.cleanup()
    os._exit(1 if failed else 0)


if __name__ == "__main__":
    main()
