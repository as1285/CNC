"""测试项的运行时状态（不含控件）。"""
from __future__ import annotations

from utils.suite_registry import SuiteItemSpec, item_est_sec, item_timeout_sec


class SuiteItem:
    """一个测试项：注册表规格 + 当前勾选、参数和最近结果。"""

    def __init__(self, spec: SuiteItemSpec):
        """参数从注册表拷一份，列表另存，避免改到注册表。"""
        self.spec = spec
        self.name = spec.name
        self.enabled = False
        self.start_kw = {
            k: list(v) if isinstance(v, (list, tuple)) else v
            for k, v in spec.start_kw.items()
        }
        # None=本次没参与；"PENDING" / "RUNNING"；其余为结果串
        self.state: str | None = None
        self.elapsed: float | None = None

    def set_param(self, key: str, raw) -> bool:
        """写入一个参数；键未注册或值不合法时不改，返回 False。"""
        fs = next((f for f in self.spec.fields if f.key == key), None)
        value = fs.normalize(raw) if fs is not None else None
        if value is None:
            return False
        self.start_kw[key] = value
        return True

    def params_text(self) -> str:
        """列表「参数」列的短文本。"""
        return " · ".join(fs.describe(self.start_kw[fs.key]) for fs in self.spec.fields)

    @property
    def est_sec(self) -> float:
        """当前参数下的预估耗时。"""
        return item_est_sec(self.name, self.start_kw)

    @property
    def timeout_sec(self) -> float:
        """当前参数下的卡死上限。"""
        return item_timeout_sec(self.name, self.start_kw)

    def matches(self, key: str) -> bool:
        """名称 / 分组 / 标签是否包含筛选词（小写）。"""
        hay = f"{self.name} {self.spec.group} {' '.join(self.spec.tags)}".lower()
        return key in hay
