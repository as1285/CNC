"""单台设备的 NES 详情：诊断、实时状态、上下线、MQTT 日志、加工结果和产测记录。

全部是 GET 请求，不修改平台数据。每个 ``load_*`` 返回一个 ``Section``，界面按同一种
表格显示；``Section.details`` 与行一一对应，是平台返回的原始内容。
"""
from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from core.nes_aws_merge import SHADOW_FIELDS
from core.nes_device_query import MODULE_LABELS, NesClient, NesNotFoundError, local_time

PAGE_SIZE = 50
WINDOWS: dict[str, timedelta] = {"1h": timedelta(hours=1), "24h": timedelta(hours=24), "7d": timedelta(days=7)}

_TIMELINE_KINDS = {
    "machine_edge": "机床变化", "machining_edge": "加工变化", "message_appear": "消息出现",
    "message_clear": "消息消除", "alert_open": "平台告警", "alert_ack": "告警确认", "alert_close": "告警关闭",
    "job_created": "作业创建", "job_finished": "作业结束", "ota_event": "OTA", "connect": "上线",
    "disconnect": "下线", "mqtt_error": "平台处理失败",
}
_JOB_STATUS = {
    "setup": "准备中", "preparing": "准备中", "running": "加工中", "paused": "已暂停", "succeeded": "成功",
    "failed": "失败", "scrapped": "报废", "cancelled": "已取消", "terminated": "已中止",
}
_RUN = {"idle": "空闲", "running": "加工中", "paused": "已暂停", "alarm": "告警", "preparing": "准备中"}
_LEVEL = {"low": "低", "normal": "正常", "high": "高", "full": "满", "empty": "空"}
_FACTORY_TYPES = {
    "factory.test_attempt": "测试", "factory.sn_binding": "槽位绑定", "factory.device_seen": "报到",
    "factory.firmware_check": "固件检查", "factory.test_score": "评分",
}


@dataclass(frozen=True)
class DeviceRef:
    """要查看的设备。``nes_id`` 是 NES 设备 ID，``thing_name`` 是 AWS 设备号。"""

    sn: str
    nes_id: str = ""
    thing_name: str = ""


@dataclass
class Section:
    """一个子页的内容。``more`` 表示还能继续加载更早的记录。"""

    summary: str
    header: list[str]
    rows: list[list[str]] = field(default_factory=list)
    details: list[str] = field(default_factory=list)
    more: bool = False

    def add(self, cells: Iterable[Any], raw: Any) -> None:
        self.rows.append(["" if cell is None else str(cell) for cell in cells])
        self.details.append(json.dumps(raw, ensure_ascii=False, indent=2))


Loader = Callable[[NesClient, DeviceRef, str, int], Section]


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _items(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def ms_time(value: Any) -> str:
    """毫秒时间戳转本机时间。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return ""
    try:
        return datetime.fromtimestamp(value / 1000).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError, OSError):
        return ""


def _yes(value: Any, yes: str, no: str) -> str:
    """布尔值转文字；平台没给时写未上报，不当成否。"""
    return "未上报" if value is None else (yes if value else no)


def _number(value: Any) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".") if isinstance(value, float) else ("" if value is None else str(value))


def _id(device: DeviceRef) -> str:
    return quote(device.nes_id or device.sn, safe="")


def _span(window: str) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    return {"from": (now - WINDOWS[window]).strftime("%Y-%m-%dT%H:%M:%SZ"), "to": now.strftime("%Y-%m-%dT%H:%M:%SZ")}


def load_diagnosis(client: NesClient, device: DeviceRef, window: str, offset: int) -> Section:
    """当前故障和时间线。平台一次返回整个时间段，最多 500 条。"""
    data = client.get(f"/admin/diagnosis/devices/{_id(device)}", {"window": window})
    identity, live, timeline = _dict(data.get("identity")), _dict(data.get("live")), _dict(data.get("timeline"))
    machine, machining = _dict(live.get("machine")), _dict(live.get("machining"))
    lines = [("在线" if identity.get("online") else "离线") + f"，最后心跳 {local_time(identity.get('last_seen_at')) or '无'}"]
    if live.get("machine_present"):
        lines[0] += "。" + "，".join(
            [
                _yes(machine.get("alarm"), "有告警", "无告警"),
                _yes(machine.get("estop"), "急停中", "未急停"),
                "正在回零" if machine.get("homing") else _yes(machine.get("homed"), "已回零", "未回零"),
            ]
        ) + f"（{ms_time(machine.get('updated_at')) or '时间未知'} 上报）"
        for fault in _items(machine.get("exceptions")):
            lines.append("当前故障：" + "，".join(str(fault[k]) for k in ("title", "message") if fault.get(k)))
    else:
        lines[0] += "。平台没有当前机床状态"
    if live.get("machining_present"):
        run = str(machining.get("run") or "")
        text = f"加工：{_RUN.get(run, run or '未知')}"
        if machining.get("work_title"):
            text += f"，{machining['work_title']}，{_number(machining.get('percent'))}%"
        lines.append(text)
    events = _items(timeline.get("items"))
    lines.append(f"时间线 {len(events)} 条" + ("，记录过多，平台只返回了较新的部分。" if timeline.get("truncated") else "。"))
    section = Section("\n".join(lines), ["时间", "类型", "内容"])
    for item in events:
        kind = str(item.get("kind") or "")
        section.add([local_time(item.get("at")), _TIMELINE_KINDS.get(kind, kind), item.get("text")], item)
    return section


def load_telemetry(client: NesClient, device: DeviceRef, window: str, offset: int) -> Section:
    """最近一次上报的坐标、外设、刀库和加工状态。"""
    data = client.get(f"/admin/devices/{_id(device)}/telemetry")
    note = "在线" if data.get("online") else "离线"
    note += f"，更新于 {ms_time(data.get('updated_at')) or '未知'}。"
    if data.get("stale") or not data.get("online"):
        note += "平台标记数据已过期或设备离线，下面不一定是当前状态。"
    section = Section(note, ["分组", "项目", "值", "上报时间"])

    def put(group: str, name: str, value: Any, source: dict[str, Any]) -> None:
        if value not in (None, ""):
            section.add([group, name, value, ms_time(source.get("updated_at"))], source)

    pose, machine_pose, machining = (_dict(data.get(k)) for k in ("pose", "machine_pose", "machining"))
    put("主轴", "温度", f"{_number(pose['temp_c'])} ℃" if pose.get("temp_c") is not None else None, pose)
    for title, source in (("工件坐标", pose), ("机械坐标", machine_pose)):
        axes = [f"{axis.upper()} {_number(source[axis])}" for axis in "xyza" if source.get(axis) is not None]
        put("坐标", title, "  ".join(axes), source)
    if machining:
        run = str(machining.get("run") or "")
        put("加工", "状态", _RUN.get(run, run), machining)
        put("加工", "文件", machining.get("work_title"), machining)
        put("加工", "进度", f"{_number(machining.get('percent') or 0)}%", machining)
        put("加工", "错误码", machining.get("error_code"), machining)

    outer = _dict(data.get("peripheral"))
    override, coolant, light, air, auger, door = (
        _dict(outer.get(k)) for k in ("override", "coolant", "light", "air", "chip_auger", "door")
    )
    for key, name in (("spindle_percent", "主轴倍率"), ("feed_percent", "进给倍率")):
        put("倍率", name, f"{_number(override[key])}%" if override.get(key) is not None else None, outer)
    put("冷却", "模式", {"off": "关"}.get(coolant.get("mode"), coolant.get("mode")), outer)
    for key, name in (("left_level", "左液位"), ("right_level", "右液位")):
        put("冷却", name, _LEVEL.get(coolant.get(key), coolant.get(key)), outer)
    switches = (
        ("灯", light, (("top", "顶灯"), ("spindle", "主轴灯"))),
        ("风", air, (("recycle", "循环风"), ("table", "台面风"), ("spindle", "主轴风"))),
        ("排渣螺杆", auger, (("running", "运行"), ("reverse", "反转"), ("left", "左"), ("front", "前"), ("right", "右"))),
    )
    for group, source, names in switches:
        for key, name in names:
            if source.get(key) is not None:
                put(group, name, "开" if source[key] else "关", outer)
    if door.get("closed") is not None:
        put("门", "安全门", "关闭" if door["closed"] else "打开", outer)

    tools = _dict(data.get("tools"))
    for slot in _items(tools.get("slots")):
        kind = str(slot.get("type") or "")
        parts = ["空" if kind.casefold() == "empty" else kind]
        if slot.get("name"):
            parts.append(str(slot["name"]))
        if slot.get("size_mm"):
            parts.append(f"{_number(slot['size_mm'])} mm")
        known = {"slot", "type", "name", "size_mm"}
        parts += [f"{k} {_number(v)}" for k, v in slot.items() if k not in known and isinstance(v, (int, float, str)) and v != ""]
        section.add(["刀库", slot.get("slot"), "，".join(p for p in parts if p), ms_time(tools.get("updated_at"))], slot)
    return section


def load_connections(client: NesClient, device: DeviceRef, window: str, offset: int) -> Section:
    """设备与平台的连接记录。"""
    data = client.get(
        "/admin/connection-logs", {"device_id": device.nes_id or device.sn, "limit": PAGE_SIZE, "offset": offset, **_span(window)}
    )
    section = _paged(data, offset, ["时间", "事件", "原因", "地址"])
    for item in _items(data.get("items")):
        event = str(item.get("event") or "")
        reason = str(item.get("reason") or "")
        section.add(
            [
                local_time(item.get("created_at")),
                {"connected": "上线", "disconnected": "下线"}.get(event, event),
                "" if reason == "undefined" else {"keepalive_timeout": "心跳超时"}.get(reason, reason),
                item.get("peerhost"),
            ],
            item,
        )
    return section


def load_mqtt(client: NesClient, device: DeviceRef, window: str, offset: int) -> Section:
    """平台收发的 MQTT 消息，内容是平台脱敏后的摘要。"""
    data = client.get(f"/admin/devices/{_id(device)}/mqtt-logs", {"limit": PAGE_SIZE, "offset": offset, **_span(window)})
    section = _paged(data, offset, ["时间", "方向", "类型", "结果", "内容摘要"])
    for item in _items(data.get("items")):
        payload = json.dumps(item.get("payload_summary"), ensure_ascii=False, separators=(",", ":"))
        section.add(
            [
                local_time(item.get("created_at")),
                {"up": "上行", "down": "下行"}.get(str(item.get("direction")), item.get("direction")),
                item.get("msg_type"),
                item.get("result"),
                payload if len(payload) <= 200 else payload[:200] + "…",
            ],
            item,
        )
    return section


def _paged(data: dict[str, Any], offset: int, header: list[str]) -> Section:
    total = data.get("total")
    total = total if isinstance(total, int) else 0
    loaded = offset + len(_items(data.get("items")))
    return Section(f"共 {total} 条，已加载 {loaded} 条。", header, more=bool(data.get("items")) and loaded < total)


def load_jobs(client: NesClient, device: DeviceRef, window: str, offset: int) -> Section:
    """加工历史，从新到旧。平台不给总数，满一页就认为可能还有。"""
    data = client.get("/admin/jobs", {"device_id": device.nes_id or device.sn, "limit": PAGE_SIZE, "offset": offset})
    items = _items(data.get("items"))
    counts = Counter(_JOB_STATUS.get(str(item.get("status")), str(item.get("status"))) for item in items)
    summary = f"第 {offset + 1}～{offset + len(items)} 条：" if items else "没有更多加工记录。" if offset else "没有加工记录。"
    summary += "，".join(f"{name} {count}" for name, count in counts.most_common())
    section = Section(summary, ["创建时间", "完成时间", "文件", "结果", "进度", "错误码", "说明", "来源"], more=len(items) >= PAGE_SIZE)
    for item in items:
        status, source = str(item.get("status") or ""), str(item.get("source") or "")
        section.add(
            [
                local_time(item.get("created_at")), local_time(item.get("finished_at")), item.get("work_title"),
                _JOB_STATUS.get(status, status), f"{_number(item.get('percent') or 0)}%", item.get("error_code"),
                item.get("error_message"), {"app": "App", "device": "设备"}.get(source, source),
            ],
            # 原始内容里的终端用户信息与测试无关，不显示。
            {k: v for k, v in item.items() if k not in ("user_id", "display_name")},
        )
    return section


def load_factory(client: NesClient, device: DeviceRef, window: str, offset: int) -> Section:
    """产测记录。产测按硬件设备号归档，先用 SN 找到设备号。"""
    header = ["时间", "类型", "项目", "结果", "失败原因", "测量值", "工号"]
    found: list[dict[str, Any]] = []
    for query in dict.fromkeys(key for key in (device.sn, device.thing_name) if key):
        items = _items(client.get("/admin/factory/devices", {"q": query, "page": 1, "page_size": PAGE_SIZE}).get("items"))
        found = [i for i in items if query.upper() in (str(i.get("sn")).upper(), str(i.get("device_id")).upper())]
        if found:
            break
    if not found:
        return Section("没有这台设备的产测记录。", header)
    found.sort(key=lambda item: item.get("last_event_at") or 0, reverse=True)
    hardware_id = str(found[0].get("device_id") or "")
    data = client.get(f"/admin/factory/devices/{quote(hardware_id, safe='')}")
    events = [
        event
        for key in ("test_attempts", "machine_sn_changes", "score_history", "binding_history", "firmware_check_history")
        for event in _items(data.get(key))
    ]
    events.sort(key=lambda event: event.get("occurred_at") or 0, reverse=True)
    latest: dict[str, tuple[str, str]] = {}
    section = Section("", header)
    for event in events:
        payload, kind = _dict(event.get("payload")), str(event.get("type") or "")
        name, status = str(payload.get("name") or payload.get("item_id") or ""), str(payload.get("status") or "")
        if kind == "factory.test_attempt":
            latest.setdefault(str(payload.get("item_id") or name), (name, status))
        metrics = "，".join(f"{k} {_number(v)}" for k, v in _dict(payload.get("metrics")).items())
        section.add(
            [
                ms_time(event.get("occurred_at")), _FACTORY_TYPES.get(kind, kind), name, status,
                payload.get("failure_reason"), metrics, payload.get("operator_id"),
            ],
            event,
        )
    failed = [name for name, status in latest.values() if status == "NG"]
    passed = sum(1 for _name, status in latest.values() if status == "OK")
    section.summary = f"产测设备号 {hardware_id}。按每项最近一次结果：OK {passed} 项，NG {len(failed)} 项"
    section.summary += f"（{'、'.join(failed)}）。" if failed else "。"
    section.summary += "只统计已上报的项目，不代表整机合格。"
    if len(found) > 1:
        section.summary += f"\n这个 SN 还有其他产测设备号：{'、'.join(str(i.get('device_id')) for i in found[1:])}，这里只显示最近的一台。"
    return section


# 子页标题、加载函数、是否受时间范围影响。
SECTIONS: list[tuple[str, Loader, bool]] = [
    ("设备诊断", load_diagnosis, True),
    ("实时状态", load_telemetry, False),
    ("上下线", load_connections, True),
    ("MQTT 日志", load_mqtt, True),
    ("加工结果", load_jobs, False),
    ("产测记录", load_factory, False),
]


def load_section(loader: Loader, client: NesClient, device: DeviceRef, window: str, offset: int) -> Section:
    """加载一个子页。设备没有入库时返回说明，不当成错误。"""
    try:
        return loader(client, device, window, offset)
    except NesNotFoundError:
        return Section("NES 平台没有这台设备（未入库），没有这类记录。", [])


def compare_versions(device: Any, expected: dict[str, str]) -> str:
    """与「查询」页填写的对比版本核对。没接的配件不参与；硬件版本不在这里比较。"""
    targets = {module: expected[name].strip() for module, name in SHADOW_FIELDS.items() if expected.get(name, "").strip()}
    if not targets:
        return ""
    versions = device.versions
    if not versions:
        return "无版本"
    present = device.present
    problems = []
    for module, wanted in targets.items():
        if present.get(module) is False:
            continue
        actual = versions.get(module, "")
        if actual != wanted:
            problems.append(f"{MODULE_LABELS.get(module, module)} {actual or '未上报'}→{wanted}")
    return "不一致：" + "，".join(problems) if problems else "一致"
