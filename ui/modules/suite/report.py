"""一次运行的汇总文本和导出（TXT / CSV / Word），不碰界面。"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ui.modules.suite.results import LABELS, PASS, StepRecord, Tally
from ui.modules.suite.scheduler import (
    END_DISCONNECTED,
    END_DONE,
    END_FAIL_FAST,
    END_STOPPED,
)
from utils.suite_registry import SUITE_BY_NAME, format_duration_cn

_END_TEXT = {
    END_DONE: "全部跑完",
    END_FAIL_FAST: "失败即停，后面的没跑",
    END_STOPPED: "用户停止",
    END_DISCONNECTED: "连接断开",
}


@dataclass(frozen=True)
class RunReport:
    """一次运行的结果快照。之后再改勾选或参数都不影响它。"""

    names: tuple[str, ...]
    rounds: int
    fail_fast: bool
    records: tuple[StepRecord, ...]
    elapsed_sec: float
    reason: str
    # 每项的预估耗时（按当时的参数）
    est_sec: dict[str, float]

    @property
    def tally(self) -> Tally:
        """计数。"""
        return Tally.of(self.records)

    def not_passed(self) -> list[str]:
        """出现过没通过结果的项，按执行先后去重。"""
        return list(dict.fromkeys(r.name for r in self.records if r.kind != PASS))

    def summary_lines(self) -> list[str]:
        """汇总文本。"""
        lines = ["=" * 60]
        count = f"{len(self.names)} 项" + (f" × {self.rounds} 次" if self.rounds > 1 else "")
        lines.append(
            f"一键自动化测试结束（{_END_TEXT.get(self.reason, self.reason)}）: {count}，"
            f"{self.tally.text()}；总耗时 {self.elapsed_sec:.1f}s"
        )
        for lap in range(1, self.rounds + 1):
            records = [r for r in self.records if r.round == lap]
            if self.rounds > 1:
                if not records:
                    lines.append(f"—— 第 {lap} 轮起未执行 ——")
                    break
                lines.append(f"—— 第 {lap}/{self.rounds} 轮：{Tally.of(records).text()} ——")
            lines += [
                f"  [{LABELS[r.kind]}] {r.name}: {r.result} ({r.elapsed:.1f}s)" for r in records
            ]
            done = {r.name for r in records}
            lines += [f"  [未执行] {n}" for n in self.names if n not in done]
        bad = self.not_passed()
        if bad:
            lines.append(f"未通过的项（可点「勾选未通过项」复测）: {', '.join(bad)}")
        lines.append("=" * 60)
        return lines

    def write_txt(self, path: str | Path) -> None:
        """写汇总文本。"""
        Path(path).write_text("\n".join(self.summary_lines()) + "\n", encoding="utf-8")

    def write_csv(self, path: str | Path) -> None:
        """写步骤明细。"""
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    f"# 导出时间 {datetime.now():%Y-%m-%d %H:%M:%S}",
                    f"轮数={self.rounds}",
                    f"失败即停={'开' if self.fail_fast else '关'}",
                    f"总耗时={self.elapsed_sec:.1f}s",
                ]
            )
            writer.writerow(["轮次", "分组", "项目", "结果", "判定", "耗时(s)", "预估(s)"])
            for r in self.records:
                writer.writerow(
                    [
                        r.round,
                        SUITE_BY_NAME[r.name].group,
                        r.name,
                        r.result,
                        LABELS[r.kind],
                        f"{r.elapsed:.2f}",
                        f"{self.est_sec.get(r.name, 0):.0f}",
                    ]
                )

    def write_docx(self, path: str | Path) -> None:
        """写 Word 报告；缺 python-docx 时抛 ImportError。"""
        from utils.suite_report_docx import write_suite_report_docx

        write_suite_report_docx(
            str(path),
            steps=[
                {
                    "round": r.round,
                    "name": r.name,
                    "result": r.result,
                    "elapsed": r.elapsed,
                    "pass": r.kind == PASS,
                }
                for r in self.records
            ],
            config={
                "generated_at": f"{datetime.now():%Y-%m-%d %H:%M:%S}",
                "duration_text": f"{self.elapsed_sec:.1f}s（{format_duration_cn(self.elapsed_sec)}）",
                "rounds": self.rounds,
                "fail_fast": self.fail_fast,
                "selected_items": list(self.names),
                "summary_text": "\n".join(self.summary_lines()),
            },
        )
