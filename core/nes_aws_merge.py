"""「NES 版本」页的合并查询：AWS IoT 设备列表和影子版本，加上 NES 的入库信息。

AWS 的设备最全，NES 只有已入库的设备。两边按 SN 对应，对两个平台都只读。
任何一边失败都不影响另一边的结果，失败原因放在 ``QueryOutcome.warnings``。
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from core.iot_shadow_query import (
    CooldownError,
    DeviceQueryService,
    DeviceRecord,
    GatewayError,
    Thing,
    version_actual,
)
from core.nes_device_query import NesAuthError, NesClient, NesDevice, NesError, SnMatch

# 影子里的版本字段 → NES 的模块键，两边共用同一组表格列。
SHADOW_FIELDS: dict[str, str] = {
    "main-controller": "mainFirmwareVersion",
    "vice-controller": "viceVersion",
    "small-screen": "softwareVersion",
    "forlinx-system": "systemVersion",
    "spindle-end-controller": "spindleEndVersion",
    "tool-lib-controller": "toolLibVersion",
    "fourth-axis-controller": "extendedAxisVersion",
    "vise-controller": "viseVersion",
    "handwheel-controller": "handwheelVersion",
    "三合一": "firmwareVersion",
}


@dataclass(frozen=True)
class MergedDevice:
    """一台设备在两个平台上的信息。``thing`` 和 ``nes`` 至少有一个。"""

    thing: Thing | None
    nes: NesDevice | None
    record: DeviceRecord | None = None
    nes_loaded: bool = True

    @property
    def sn(self) -> str:
        if self.thing is not None:
            return self.thing.sn or self.thing.thing_name
        return self.nes.sn

    @property
    def device_id(self) -> str:
        return self.thing.thing_name if self.thing is not None else ""

    @property
    def source(self) -> str:
        if self.thing is None:
            return "仅 NES"
        if self.nes is not None:
            return "AWS+NES"
        return "仅 AWS" if self.nes_loaded else "AWS"

    @property
    def status(self) -> str:
        if self.nes is not None:
            return self.nes.status
        return "NES 未入库" if self.nes_loaded else "NES 未查询"

    @property
    def versions(self) -> dict[str, str]:
        """AWS 上报的优先；AWS 没有的模块用 NES 的。"""
        result = dict(self.nes.versions) if self.nes is not None else {}
        if self.record is not None:
            for module, name in SHADOW_FIELDS.items():
                value = version_actual(self.record.versions, name)
                if value:
                    result[module] = value
        return result

    @property
    def present(self) -> dict[str, bool]:
        """配件是否接着，只有 NES 提供。"""
        return self.nes.present if self.nes is not None else {}

    def version_text(self, module: str) -> str:
        version = self.versions.get(module, "")
        if version and self.nes is not None and self.nes.present.get(module) is False:
            return f"{version}（未接）"
        return version

    @property
    def aws_time(self) -> str:
        """影子上报时间；读不到影子时写明原因。"""
        if self.thing is None:
            return "不在 AWS"
        if self.record is None:
            return "未读取"
        if self.record.shadow_status != "ok":
            reason = self.record.error_text
            return f"{self.record.status_text}：{reason}" if reason else self.record.status_text
        return self.record.reported_at_text

    @property
    def last_seen_at(self) -> str:
        return self.nes.last_seen_at if self.nes is not None else ""

    @property
    def created_at(self) -> str:
        return self.nes.created_at if self.nes is not None else ""


@dataclass
class QueryOutcome:
    """一次合并查询的结果。"""

    matches: list[SnMatch] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    nes_loaded: bool = False
    aws_loaded: bool = False
    aws_total: int = 0
    unread: int = 0
    read_error: str = ""
    cancelled: bool = False


def merge_devices(things: list[Thing], nes_devices: list[NesDevice], nes_loaded: bool = True) -> list[MergedDevice]:
    """按 SN 合并，按 SN 排序。同一 SN 在 AWS 有多台时每台一行。"""
    by_sn = {device.sn.upper(): device for device in nes_devices}
    used: set[str] = set()
    merged: list[MergedDevice] = []
    for thing in things:
        key = (thing.sn or thing.thing_name).upper()
        if key in by_sn:
            used.add(key)
        merged.append(MergedDevice(thing, by_sn.get(key), nes_loaded=nes_loaded))
    merged.extend(MergedDevice(None, device) for key, device in by_sn.items() if key not in used)
    return sorted(merged, key=lambda device: (device.sn, device.device_id))


def match_merged(sns: list[str], devices: list[MergedDevice]) -> list[SnMatch]:
    """按输入顺序匹配 SN 或设备号，漏写 ``PA`` 也能匹配；查不到时给出尾号相同的 SN。"""
    index: dict[str, list[MergedDevice]] = {}
    for device in devices:
        for key in {device.sn.upper(), device.device_id.upper()} - {""}:
            index.setdefault(key, []).append(device)
    result: list[SnMatch] = []
    seen: set[int] = set()
    for sn in sns:
        found = index.get(sn) or index.get("PA" + sn)
        if not found:
            tail = sn[-5:]
            similar = dict.fromkeys(d.sn for d in devices if len(tail) == 5 and d.sn.upper().endswith(tail))
            result.append(SnMatch(sn, None, tuple(similar)[:3]))
            continue
        for device in found:
            if id(device) not in seen:
                seen.add(id(device))
                result.append(SnMatch(sn, device))
    return result


def query_devices(
    service: DeviceQueryService,
    client: NesClient | None,
    sns: list[str] | None,
    on_text: Callable[[str], None],
    cancel: threading.Event,
) -> QueryOutcome:
    """拉取 AWS 设备列表和 NES 设备，合并后读影子版本。``sns`` 为空表示全部设备。"""
    outcome = QueryOutcome()
    nes_devices: list[NesDevice] = []
    if client is None:
        outcome.warnings.append("没有填写 NES 账号，只查了 AWS。")
    else:
        on_text("正在查询 NES 平台…")
        try:
            nes_devices = client.list_devices()
            outcome.nes_loaded = True
        except NesAuthError as exc:
            outcome.warnings.append(f"NES 登录失败：{exc}")
        except NesError as exc:
            outcome.warnings.append(str(exc))

    things = _load_things(service, on_text, outcome)
    outcome.aws_total = len(things)
    devices = merge_devices(things, nes_devices, outcome.nes_loaded)
    if sns is None:
        outcome.matches = [SnMatch(device.sn, device) for device in devices]
    else:
        outcome.matches = match_merged(sns, devices)

    wanted = [m.device.thing for m in outcome.matches if m.device is not None and m.device.thing is not None]
    records: dict[int, DeviceRecord] = {}
    if wanted:
        try:
            # 凭证或网络有问题时在这里就失败，不必逐台重试。
            service.gateway.warm_up()
            read = service.read_devices(
                wanted, lambda done, total: on_text(f"正在读取 AWS 版本 {done}/{total}…"), cancel
            )
            records = {id(thing): record for thing, record in zip(wanted, read) if record is not None}
        except GatewayError as exc:
            outcome.warnings.append(f"AWS 版本读取失败：{exc.message}")
    outcome.matches = [
        SnMatch(m.query, _with_record(m.device, records), m.similar) if m.device is not None else m
        for m in outcome.matches
    ]
    outcome.unread = sum(
        1 for thing in wanted if id(thing) not in records or records[id(thing)].shadow_status == "error"
    )
    outcome.read_error = next((record.error_text for record in records.values() if record.error_text), "")
    outcome.cancelled = cancel.is_set() and len(records) < len(wanted)
    return outcome


def _with_record(device: MergedDevice, records: dict[int, DeviceRecord]) -> MergedDevice:
    record = records.get(id(device.thing)) if device.thing is not None else None
    return MergedDevice(device.thing, device.nes, record, device.nes_loaded)


def _load_things(service: DeviceQueryService, on_text: Callable[[str], None], outcome: QueryOutcome) -> list[Thing]:
    """先从 AWS 拉最新列表；拉取失败时改用本机已有的列表并提示。"""
    on_text("正在从 AWS 拉取设备列表…")
    problem = ""
    try:
        service.refresh_inventory(lambda p: on_text(f"正在从 AWS 拉取设备列表，已拉取 {p.processed_devices} 台…"))
    except CooldownError:
        pass  # 几秒前刚拉过，本机列表就是最新的。
    except GatewayError as exc:
        problem = exc.message
    except (OSError, ValueError) as exc:
        problem = str(exc)
    try:
        things = service.repository.list_all()
    except (OSError, ValueError) as exc:
        outcome.warnings.append(f"AWS 设备列表拉取失败：{problem or exc}")
        return []
    outcome.aws_loaded = True
    if problem:
        outcome.warnings.append(f"AWS 设备列表拉取失败，用的是本机已有的列表，可能不是最新：{problem}")
    return things
