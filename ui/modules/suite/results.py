"""测试结果串的分类与计数。

控制器回报的是自由文本（``OK``、``NG``、``FAIL: …``、``SKIP:未启动`` 等），
界面、统计、报告都用这里的同一套判断。
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

PASS = "pass"
FAIL = "fail"
SKIP = "skip"
STOPPED = "stopped"

LABELS = {PASS: "通过", FAIL: "失败", SKIP: "跳过", STOPPED: "已停止"}


def classify(result: str | None) -> str:
    """把结果串归为 pass / fail / skip / stopped。认不出的按失败算。"""
    text = str(result or "").upper()
    if text.startswith("SKIP"):
        return SKIP
    if text.startswith("STOPPED"):
        return STOPPED
    if text.startswith("FAIL") or "NG" in text or "TIMEOUT" in text or "STOPPED" in text:
        return FAIL
    return PASS if ("OK" in text or "DONE" in text or "PASS" in text) else FAIL


def result_is_pass(result: str | None) -> bool:
    """是否通过。"""
    return classify(result) == PASS


def result_text(payload) -> str:
    """把控制器 finished 的载荷压成一行结果串；没通过时带上原因。"""
    if not isinstance(payload, dict):
        return str(payload)
    text = str(payload.get("result", "OK"))
    detail = str(payload.get("detail") or "").strip()
    if detail and not result_is_pass(text):
        return f"{text} ({detail})"
    return text


@dataclass(frozen=True)
class StepRecord:
    """一步的执行结果。"""

    round: int
    name: str
    result: str
    elapsed: float

    @property
    def kind(self) -> str:
        """pass / fail / skip / stopped。"""
        return classify(self.result)


@dataclass(frozen=True)
class Tally:
    """一批结果的计数。"""

    total: int = 0
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    stopped: int = 0

    @classmethod
    def of(cls, records: Iterable[StepRecord]) -> Tally:
        """统计各类数量。"""
        kinds = [r.kind for r in records]
        return cls(
            len(kinds),
            kinds.count(PASS),
            kinds.count(FAIL),
            kinds.count(SKIP),
            kinds.count(STOPPED),
        )

    def text(self) -> str:
        """如「通过 3，失败 1，跳过 2」；没有的跳过/停止不写。"""
        parts = [f"通过 {self.passed}", f"失败 {self.failed}"]
        if self.skipped:
            parts.append(f"跳过 {self.skipped}")
        if self.stopped:
            parts.append(f"已停止 {self.stopped}")
        return "，".join(parts)
