"""启动后分步建页：一次只建一页，页与页之间把主线程让给绘制和输入。

主窗口只声明「建哪些页、按什么顺序」，排队、让出时间、出错跳过和耗时记录都在这里。
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterable

# 页与页之间至少让出约一帧；上一页越慢，让出越久，慢电脑上仍能响应点击。
MIN_GAP_MS = 16
MAX_GAP_MS = 120
# 单页超过这个耗时就写进日志，方便从现场日志里找出拖慢启动的页。
SLOW_STEP_MS = 300.0


def next_gap_ms(elapsed_ms: float) -> int:
    """按上一页耗时算出让给界面的间隔。"""
    return int(min(MAX_GAP_MS, max(MIN_GAP_MS, elapsed_ms / 4)))


class PageLoader:
    """按顺序执行建页步骤，单步失败不影响后面的页。"""

    def __init__(
        self,
        steps: Iterable[Callable[[], None]],
        *,
        schedule: Callable[[int, Callable[[], None]], object],
        log: Callable[[str, str], None],
        after_step: Callable[[], None] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        self.pending = list(steps)
        self._schedule = schedule
        self._log = log
        self._after_step = after_step
        self._on_done = on_done
        self._total_ms = 0.0
        self._count = 0

    def run_next(self) -> None:
        """建下一页，还有剩余时再排一次。"""
        if not self.pending:
            return
        step = self.pending.pop(0)
        started = time.perf_counter()
        try:
            step()
        except Exception as exc:
            self._log(f"初始化测试模块失败 ({step.__name__}): {exc}", "ERROR")
        if self._after_step is not None:
            self._after_step()
        elapsed = (time.perf_counter() - started) * 1000.0
        self._total_ms += elapsed
        self._count += 1
        if elapsed >= SLOW_STEP_MS:
            self._log(f"建页较慢 ({step.__name__}): {elapsed:.0f} ms", "WARNING")
        if self.pending:
            self._schedule(next_gap_ms(elapsed), self.run_next)
        else:
            self._log(f"页面加载完成：{self._count} 步，共 {self._total_ms:.0f} ms", "INFO")
            if self._on_done is not None:
                self._on_done()
