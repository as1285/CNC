"""套件页设置的保存、恢复和旧版迁移（QSettings）。

键名沿用旧版：``selected_items`` / ``rounds`` / ``fail_fast`` / ``item_params``，
升级后用户原来的勾选和参数都还在。
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from PySide6.QtCore import QSettings

from ui.modules.suite.model import SuiteItem
from utils.suite_registry import RFID_ITEM_NAME, VERSION_CHECK_ITEMS, CheckGroupSpec

SETTINGS_ORG = "CNC4TestTool"
SETTINGS_APP = "AutoTestRunner"
MAX_ROUNDS = 9999

# 旧项名 → 现项名
_ITEM_ALIASES = {
    "RFID读取测试": RFID_ITEM_NAME,
    "RFID写入读回校验": RFID_ITEM_NAME,
}
# 旧参数键 → 现参数键
_PARAM_ALIASES = {
    (RFID_ITEM_NAME, "rounds"): "round_count",
    (RFID_ITEM_NAME, "tool_no"): "tool_numbers",
}
# 旧版没有记录时会整页勾上并写回。升级后默认全不选，这种整页勾选只清一次。
_BLANK_SELECTION_REV = "1"
# 外设轮数默认从 3/2 改为 1，只迁移仍停在旧默认值的保存项，用户改过的轮数保留。
_ROUND_DEFAULT_REV = "1"
_OLD_ROUND_DEFAULTS = {
    "主轴刀柄自动测试": 3,
    "探针自动测试": 3,
    "刀库门自动测试": 3,
    "辅助设备自动测试": 2,
}


@dataclass
class RunOptions:
    """整轮选项。"""

    rounds: int = 1
    fail_fast: bool = True


def _as_list(raw) -> list[str]:
    """QSettings 里单元素列表会变成字符串，空列表会变成 None。"""
    if isinstance(raw, str):
        return [raw] if raw else []
    return [str(x) for x in raw] if isinstance(raw, (list, tuple)) else []


class SuiteSettings:
    """一页套件的设置。``group`` 让点检和回归分开保存。"""

    def __init__(self, group: str = "", *, store: QSettings | None = None):
        """默认写到用户的 QSettings，自测可传入自己的。"""
        self.store = store or QSettings(SETTINGS_ORG, SETTINGS_APP)
        if group:
            self.store.beginGroup(group)

    def save(self, items: Iterable[SuiteItem], options: RunOptions) -> None:
        """写入勾选、参数和整轮选项。"""
        items = list(items)
        self.store.setValue("selected_items", [i.name for i in items if i.enabled])
        self.store.setValue("rounds", int(options.rounds))
        self.store.setValue("fail_fast", bool(options.fail_fast))
        flat: list[str] = []
        for item in items:
            for fs in item.spec.fields:
                value = item.start_kw[fs.key]
                if isinstance(fs, CheckGroupSpec):
                    value = ",".join(str(v) for v in value)
                flat.append(f"{item.name}/{fs.key}={value}")
        self.store.setValue("item_params", flat)

    def load(self, items: Iterable[SuiteItem]) -> RunOptions:
        """把保存的勾选和参数写回测试项，返回整轮选项。没有历史时一项都不勾。"""
        items = list(items)
        by_name = {i.name: i for i in items}
        wanted = self._load_selection(set(by_name))
        for item in items:
            item.enabled = item.name in wanted
        self._load_params(by_name)
        self._migrate_round_defaults(by_name)
        options = self._load_options()
        self.save(items, options)
        return options

    def _load_options(self) -> RunOptions:
        """整轮次数和失败即停。"""
        fail_fast = self.store.value("fail_fast", True)
        if isinstance(fail_fast, str):
            fail_fast = fail_fast.lower() in ("1", "true", "yes")
        try:
            rounds = int(self.store.value("rounds", 1))
        except (TypeError, ValueError):
            rounds = 1
        return RunOptions(max(1, min(MAX_ROUNDS, rounds)), bool(fail_fast))

    def _load_selection(self, page_names: set[str]) -> set[str]:
        """保存的勾选，换成现项名。"""
        saved = _as_list(self.store.value("selected_items", []))
        wanted = {_ITEM_ALIASES.get(n, n) for n in saved} & page_names
        if str(self.store.value("blank_selection_rev", "") or "") != _BLANK_SELECTION_REV:
            self.store.setValue("blank_selection_rev", _BLANK_SELECTION_REV)
            if wanted == set(VERSION_CHECK_ITEMS) & page_names:
                return set()
        return wanted

    def _load_params(self, by_name: dict[str, SuiteItem]) -> None:
        """逐项参数，形如 ``项名/键=值``；未注册的键和越界值忽略。"""
        for entry in _as_list(self.store.value("item_params", [])):
            path, eq, value = entry.partition("=")
            name, slash, key = path.partition("/")
            if not eq or not slash:
                continue
            name = _ITEM_ALIASES.get(name, name)
            item = by_name.get(name)
            if item is not None:
                item.set_param(_PARAM_ALIASES.get((name, key), key), value)

    def _migrate_round_defaults(self, by_name: dict[str, SuiteItem]) -> None:
        """旧默认轮数收成 1 轮，只做一次。"""
        if str(self.store.value("peripheral_round_default_rev", "")) == _ROUND_DEFAULT_REV:
            return
        for name, old in _OLD_ROUND_DEFAULTS.items():
            item = by_name.get(name)
            if item is not None and item.start_kw["cycles"] == old:
                item.start_kw["cycles"] = 1
        self.store.setValue("peripheral_round_default_rev", _ROUND_DEFAULT_REV)
