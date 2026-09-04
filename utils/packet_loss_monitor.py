"""顶部工具栏「丢包率」监控：定时 ``$PL`` 查询、实时日志与关闭时汇总落盘。"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from core.packet_loss_pl import (
    PL_EXPECTED_MODULES,
    PacketLossModuleStat,
    format_pl_table,
    parse_pl_from_response,
    preview_pl_raw,
)

SendFn = Callable[[str], object]
LogFn = Callable[..., None]


@dataclass
class PacketLossSample:
    """单次监控采样。"""

    at: datetime
    ok: bool
    stats: list[PacketLossModuleStat] = field(default_factory=list)
    detail: str = ""


class PacketLossMonitor:
    """后台每隔 ``interval_sec`` 秒读一次 ``$PL``，结果写主日志；停止时生成汇总文件。"""

    DEFAULT_INTERVAL_SEC = 30.0

    def __init__(
        self,
        *,
        send: SendFn,
        log: LogFn,
        log_dir: str | Path,
        interval_sec: float = DEFAULT_INTERVAL_SEC,
    ) -> None:
        """保存发令/日志回调、间隔与采样缓冲。"""
        self._send = send
        self._log = log
        self._log_dir = Path(log_dir)
        self._interval = max(5.0, float(interval_sec))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._samples: list[PacketLossSample] = []
        self._started_at: datetime | None = None
        self._running = False

    @property
    def running(self) -> bool:
        """监控线程是否仍在运行。"""
        return self._running

    def start(self) -> None:
        """清空采样并启动后台 $PL 轮询线程。"""
        if self._running:
            return
        self._stop.clear()
        with self._lock:
            self._samples = []
            self._started_at = datetime.now()
        self._running = True
        self._thread = threading.Thread(
            target=self._worker, daemon=True, name="PacketLossMonitor"
        )
        self._thread.start()
        self._log(
            f"丢包率监控已开启：每 {self._interval:g}s 查询 $PL，结果写入主日志",
            "INFO",
        )

    def stop(self) -> str | None:
        """停止监控并写汇总文件；返回文件路径（无采样则仍写简要说明）。"""
        if not self._running and self._thread is None:
            return None
        self._stop.set()
        th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=self._interval + 5.0)
        self._thread = None
        self._running = False
        path = self._write_summary_file()
        self._log(
            f"丢包率监控已关闭：共采样 {len(self._samples)} 次"
            + (f"，汇总已保存 {path}" if path else ""),
            "INFO",
        )
        return path

    def _worker(self) -> None:
        # 启动后先采一次，再按间隔循环
        """启动后先采一次，再按间隔循环采样。"""
        while not self._stop.is_set():
            self._sample_once()
            if self._stop.wait(self._interval):
                break
        self._running = False

    def _sample_once(self) -> None:
        """发送 $PL，解析统计并写入主日志。"""
        at = datetime.now()
        try:
            raw = self._send("$PL")
            stats = parse_pl_from_response(raw)
        except Exception as e:
            sample = PacketLossSample(at=at, ok=False, detail=str(e))
            self._append_sample(sample)
            self._log(f"[丢包率监控] {at.strftime('%H:%M:%S')} FAIL: {e}", "WARNING")
            return
        if not stats:
            detail = f"无有效数据行；预览={preview_pl_raw(raw)}"
            sample = PacketLossSample(at=at, ok=False, detail=detail)
            self._append_sample(sample)
            self._log(f"[丢包率监控] {at.strftime('%H:%M:%S')} FAIL: {detail}", "WARNING")
            return
        sample = PacketLossSample(at=at, ok=True, stats=stats)
        self._append_sample(sample)
        active = [s for s in stats if s.active]
        lossy = [s for s in active if s.loss_probability > 0]
        summary = (
            f"解析 {len(stats)} 路，活跃 {len(active)}，有丢包 {len(lossy)}"
        )
        if lossy:
            bits = ", ".join(
                f"{s.name}={s.loss_probability:.6f}" for s in lossy[:4]
            )
            summary += f"（{bits}{'…' if len(lossy) > 4 else ''}）"
        self._log(f"[丢包率监控] {at.strftime('%H:%M:%S')} OK: {summary}", "INFO")
        # 明细压成一行，避免刷屏
        compact = " | ".join(
            f"[{s.index}]send={s.send_count} loss={s.loss_count} p={s.loss_probability:.6f}"
            for s in stats
        )
        self._log(f"[丢包率监控]   {compact}", "DEBUG")

    def _append_sample(self, sample: PacketLossSample) -> None:
        """加锁追加一次采样记录。"""
        with self._lock:
            self._samples.append(sample)

    def _write_summary_file(self) -> str | None:
        """把全程采样写成汇总文本并裁剪旧文件。"""
        with self._lock:
            samples = list(self._samples)
            started = self._started_at
        self._log_dir.mkdir(parents=True, exist_ok=True)
        stamp = (started or datetime.now()).strftime("%Y%m%d_%H%M%S")
        path = self._log_dir / f"packet_loss_monitor_{stamp}.txt"
        ended = datetime.now()
        ok_n = sum(1 for s in samples if s.ok)
        fail_n = len(samples) - ok_n
        lines: list[str] = [
            "子模块通信丢包率监控汇总",
            f"开始: {(started or ended).strftime('%Y-%m-%d %H:%M:%S')}",
            f"结束: {ended.strftime('%Y-%m-%d %H:%M:%S')}",
            f"间隔: {self._interval:g}s",
            f"采样: 共 {len(samples)} 次，成功 {ok_n}，失败 {fail_n}",
            "",
            "—— 总结 ——",
        ]
        lines.extend(self._build_summary_bullets(samples, ok_n, fail_n))
        lines.append("")
        lines.append("—— 各次采样 ——")
        for i, s in enumerate(samples, 1):
            mark = "OK" if s.ok else "FAIL"
            lines.append(f"[{i}] {s.at.strftime('%H:%M:%S')} {mark}")
            if s.ok and s.stats:
                lines.append(format_pl_table(s.stats).rstrip())
            elif s.detail:
                lines.append(f"  {s.detail}")
            lines.append("")
        try:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as e:
            self._log(f"丢包率监控汇总写入失败: {e}", "ERROR")
            return None
        try:
            from utils.log_retention import prune_log_files

            prune_log_files(
                self._log_dir,
                pattern="packet_loss_monitor_*.txt",
                keep=3,
                protect={path},
            )
        except Exception:
            pass
        # 主日志也贴一段总结
        self._log("—— 丢包率监控总结 ——", "INFO")
        for bullet in self._build_summary_bullets(samples, ok_n, fail_n):
            self._log(bullet, "INFO")
        return str(path)

    def _build_summary_bullets(
        self, samples: list[PacketLossSample], ok_n: int, fail_n: int
    ) -> list[str]:
        """按模块汇总成功率与最大丢包率要点。"""
        bullets: list[str] = []
        if not samples:
            bullets.append("未采到任何样本（开启后很快关闭或通信异常）。")
            return bullets
        bullets.append(f"采样成功率 {ok_n}/{len(samples)}" + (f"，失败 {fail_n} 次" if fail_n else "。"))
        # 按模块汇总末次成功样本与全程最大丢包率
        by_idx: dict[int, list[float]] = {}
        names: dict[int, str] = {}
        for s in samples:
            if not s.ok:
                continue
            for st in s.stats:
                by_idx.setdefault(st.index, []).append(st.loss_probability)
                names[st.index] = st.name
        if not by_idx:
            bullets.append("无成功解析的 $PL 数据，无法评估子模块丢包率。")
            return bullets
        lossy_names: list[str] = []
        for idx in sorted(by_idx):
            rates = by_idx[idx]
            r_max = max(rates)
            r_last = rates[-1]
            name = names.get(idx, f"子模块{idx}")
            if r_max > 0:
                lossy_names.append(f"{name}(最大{r_max:.6f}/末次{r_last:.6f})")
        if lossy_names:
            bullets.append("存在丢包的通道: " + "；".join(lossy_names))
            bullets.append("建议检查对应子模块供电、线缆与固件通信链路。")
        else:
            bullets.append(
                f"活跃采样中 {len(by_idx)} 路子模块丢包率均为 0（期望约 {PL_EXPECTED_MODULES} 路）。"
            )
            bullets.append("通信丢包表现稳定，未见异常。")
        if fail_n:
            bullets.append(
                f"有 {fail_n} 次查询失败（空应答或解析失败），可能与总线忙/轮询冲突有关，可对照实时日志。"
            )
        return bullets
