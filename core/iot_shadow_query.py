"""按 SN 查询设备最近一次上报的版本。

流程与 NestPad OTA Manager 的「查询设备」相同：

1. 在本地 CSV（``thing_name``, ``sn``）里把 SN 换成 AWS IoT Thing 名。
2. 用 ``iot-data.GetThingShadow`` 读该 Thing 的默认影子。
3. 从 ``state.reported`` 里取出名字带 version 的字段，并翻成中文标签。

右侧「刷新设备列表」走控制面 ``iot.ListThings``，把属性 ``SN`` 写回同一份 CSV。
凭证用 AWS profile（默认 ``nestpad-ota``），不在代码里保存密钥。
"""
from __future__ import annotations

import csv
import json
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# 与 NestPad QmlBridge 的展示顺序一致。名字以 HwVersion 结尾的归硬件版本。
HARDWARE_VERSION_LABELS: dict[str, str] = {
    "boardHwVersion": "小屏硬件版本",
    "extendedAxisHwVersion": "四轴硬件版本",
    "magazineToolHwVersion": "刀库硬件版本",
    "mainHwVersion": "主控硬件版本",
    "spindleEndHwVersion": "主轴末端板硬件版本",
    "viceHwVersion": "副控硬件版本",
    "viseHwVersion": "虎钳硬件版本",
}
SOFTWARE_VERSION_LABELS: dict[str, str] = {
    "extendedAxisVersion": "四轴版本",
    "firmwareVersion": "三合一版本",
    "handwheelVersion": "手轮版本",
    "mainFirmwareVersion": "主控版本",
    "softwareVersion": "小屏版本",
    "spindleEndVersion": "主轴末端板版本",
    "systemVersion": "系统版本",
    "toolLibVersion": "刀库版本",
    "viceVersion": "副控版本",
    "viseVersion": "虎钳版本",
}

LIST_THINGS_PAGE_SIZE = 250
REFRESH_COOLDOWN_SEC = 5
_HARDWARE_SUFFIXES = ("hwversion", "hardwareversion")


class GatewayError(Exception):
    """AWS IoT 调用失败。``code`` 保留 AWS 错误码，便于区分没有影子。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class CooldownError(Exception):
    """刷新设备列表还在冷却时间内。"""

    def __init__(self, remaining_seconds: int) -> None:
        self.remaining_seconds = remaining_seconds
        super().__init__(f"{remaining_seconds} 秒后可刷新")


@dataclass
class AppConfig:
    """查询用到的 AWS 与 CSV 位置。``profile_name`` 为空时走默认凭证链。"""

    iot_region: str = "us-east-1"
    iot_account_id: str = "270484777224"
    profile_name: str = "nestpad-ota"
    sn_attribute: str = "SN"
    csv_path: Path = field(default_factory=Path)
    version_fields: dict[str, str] = field(default_factory=dict)


@dataclass
class Thing:
    """CSV 里的一行：Thing 名和 SN。"""

    thing_name: str
    sn: str


@dataclass
class VersionRow:
    """界面上的一行版本。"""

    name: str
    label: str
    value: str
    is_hardware: bool
    order: int


@dataclass
class DeviceRecord:
    """一台设备的影子读取结果。"""

    thing_name: str
    sn: str
    shadow_status: str
    status_text: str
    version_status: str = ""
    versions: dict[str, Any] = field(default_factory=dict)
    missing_version_fields: list[str] = field(default_factory=list)
    hardware_rows: list[VersionRow] = field(default_factory=list)
    software_rows: list[VersionRow] = field(default_factory=list)
    shadow: dict[str, Any] | None = None
    shadow_text: str = ""
    error_text: str = ""
    reported_at_text: str = "未提供上报时间"


@dataclass
class QueryResult:
    """一次 SN 查询的汇总。"""

    status: str
    message: str
    sn: str
    devices: list[DeviceRecord] = field(default_factory=list)
    matched_count: int = 0


@dataclass
class RefreshProgress:
    """刷新设备列表时的进度。"""

    status: str
    status_text: str
    processed_pages: int = 0
    processed_devices: int = 0
    missing_sn_count: int = 0
    written_devices: int = 0
    elapsed_seconds: float = 0.0
    error_text: str = ""
    csv_path: str = ""


def project_root() -> Path:
    """仓库根目录。"""
    return Path(__file__).resolve().parents[1]


def resolve_csv_path(explicit: str | None = None) -> Path:
    """决定读写哪份 SN 表。

    显式路径优先。否则用已存在的 ``config/iot_things.csv``，
    再否则用本机 NestPad 已经生成的表，最后才落到仓库 ``config/`` 下。
    """
    if explicit:
        path = Path(explicit)
        if not path.is_absolute():
            path = project_root() / path
        return path
    local = project_root() / "config" / "iot_things.csv"
    if local.is_file():
        return local
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        nestpad = Path(local_app) / "NestPadOtaManager" / "iot_things.csv"
        if nestpad.is_file():
            return nestpad
    return local


def load_config(path: Path | None = None) -> AppConfig:
    """读取 ``config/iot_shadow.json``。文件不存在时用 NestPad 同一套默认值。"""
    config_path = path or (project_root() / "config" / "iot_shadow.json")
    data: dict[str, Any] = {}
    if config_path.is_file():
        loaded = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    version_fields = data.get("version_fields") or {}
    if not isinstance(version_fields, dict):
        version_fields = {}
    return AppConfig(
        iot_region=str(data.get("iot_region") or "us-east-1"),
        iot_account_id=str(data.get("iot_account_id") or "270484777224"),
        profile_name=str(data.get("profile_name") or "nestpad-ota"),
        sn_attribute=str(data.get("sn_attribute") or "SN"),
        csv_path=resolve_csv_path(str(data.get("csv_path") or "") or None),
        version_fields={str(key): str(value) for key, value in version_fields.items()},
    )


def parse_shadow_document(raw: bytes | str) -> dict[str, Any]:
    """解析 GetThingShadow 的 payload，并去掉 metadata。"""
    text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    document = json.loads(text)
    if not isinstance(document, dict):
        raise ValueError("Shadow 必须为 JSON 对象")
    document.pop("metadata", None)
    return document


def format_reported_at(shadow: dict[str, Any] | None) -> str:
    """把影子顶层 timestamp 格式化成本地时间。"""
    if not isinstance(shadow, dict):
        return "未提供上报时间"
    timestamp = shadow.get("timestamp")
    if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
        return "未提供上报时间"
    seconds = float(timestamp)
    if seconds > 10_000_000_000:
        seconds /= 1000.0
    try:
        moment = datetime.fromtimestamp(seconds).astimezone()
    except (OverflowError, OSError, ValueError):
        return "未提供上报时间"
    return moment.strftime("%Y-%m-%d %H:%M:%S %Z")


def version_label(field_name: str) -> tuple[str, bool, int]:
    """字段名 → (中文标签, 是否硬件版本, 排序)。未知字段排在已知字段后面。"""
    leaf = field_name.rsplit(".", 1)[-1]
    normalized = leaf.replace("_", "").replace("-", "").casefold()
    is_hardware = normalized.endswith(_HARDWARE_SUFFIXES)
    labels = HARDWARE_VERSION_LABELS if is_hardware else SOFTWARE_VERSION_LABELS
    for order, (name, label) in enumerate(labels.items()):
        name_norm = name.replace("_", "").replace("-", "").casefold()
        if name.casefold() == leaf.casefold() or name_norm == normalized:
            return label, is_hardware, order
    fallback = "其他硬件版本" if is_hardware else "其他版本"
    return fallback, is_hardware, 1000


def _display_value(value: Any) -> str:
    """版本值转成界面文本。"""
    if isinstance(value, str):
        return value
    return str(value)


class ThingRepository:
    """读写 SN 与 Thing 名的 CSV。"""

    def __init__(self, csv_path: Path) -> None:
        self.csv_path = Path(csv_path)

    def find_by_sn(self, sn: str) -> list[Thing]:
        """返回 CSV 里所有匹配该 SN 的设备。同一 SN 可以对应多台。"""
        wanted = sn.strip()
        things: list[Thing] = []
        try:
            handle = self.csv_path.open(encoding="utf-8-sig", newline="")
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise ValueError(f"CSV 格式无法读取：{exc}") from exc
        with handle:
            try:
                reader = csv.DictReader(handle)
                fieldnames = set(reader.fieldnames or [])
                if not {"thing_name", "sn"}.issubset(fieldnames):
                    raise ValueError("CSV 必须包含 thing_name 和 sn 列")
                for row in reader:
                    row_sn = str(row.get("sn") or "").strip()
                    if row_sn != wanted:
                        continue
                    thing_name = str(row.get("thing_name") or "").strip()
                    if not thing_name:
                        raise ValueError(f"CSV 第 {reader.line_num} 行匹配 SN，但设备名为空")
                    things.append(Thing(thing_name=thing_name, sn=row_sn))
            except csv.Error as exc:
                raise ValueError(f"CSV 格式无法读取：{exc}") from exc
        return things

    def summarize(self) -> tuple[int, int]:
        """统计已有 CSV 的设备数和缺少 SN 的行数。文件不存在时返回 (0, 0)。"""
        if not self.csv_path.is_file():
            return 0, 0
        devices = 0
        missing = 0
        with self.csv_path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            fieldnames = set(reader.fieldnames or [])
            if not {"thing_name", "sn"}.issubset(fieldnames):
                raise ValueError("CSV 必须包含 thing_name 和 sn 列")
            for row in reader:
                devices += 1
                if not str(row.get("sn") or "").strip():
                    missing += 1
        return devices, missing

    def replace_all(self, things: Iterable[Thing]) -> int:
        """先写入同目录临时文件，再原子替换 CSV。设备名为空时不替换原文件。"""
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".iot_things.",
            suffix=".tmp",
            dir=self.csv_path.parent,
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        written = 0
        try:
            with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["thing_name", "sn"])
                writer.writeheader()
                for thing in things:
                    thing_name = thing.thing_name.strip()
                    if not thing_name:
                        raise ValueError("AWS 返回的设备名为空，已取消替换 CSV")
                    writer.writerow({"thing_name": thing_name, "sn": thing.sn.strip()})
                    written += 1
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.csv_path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return written


class AwsIotGateway:
    """boto3 封装：默认影子读取，以及分页列出全部 Thing。"""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._lock = threading.RLock()
        self._iot_client: Any = None
        self._iot_data_client: Any = None

    def warm_up(self) -> None:
        """提前建好数据面客户端，免得第一次点查询时才去扫全部服务模型。"""
        self._get_iot_data_client()

    def read_default_shadow(self, thing_name: str) -> dict[str, Any]:
        """调用 ``get_thing_shadow(thingName=...)``，读未命名的默认影子。"""
        try:
            client = self._get_iot_data_client()
            response = client.get_thing_shadow(thingName=thing_name)
            payload = response["payload"]
            try:
                raw = payload.read()
            finally:
                close = getattr(payload, "close", None)
                if callable(close):
                    close()
            return parse_shadow_document(raw)
        except GatewayError:
            raise
        except Exception as exc:
            raise self._translate(exc) from exc

    def iter_thing_pages(self) -> Iterator[list[Thing]]:
        """分页 ``list_things``，从 Thing 属性里取 SN。"""
        try:
            paginator = self._get_iot_client().get_paginator("list_things")
            pages = paginator.paginate(PaginationConfig={"PageSize": LIST_THINGS_PAGE_SIZE})
            for page in pages:
                things: list[Thing] = []
                for item in page.get("things") or []:
                    attributes = item.get("attributes") or {}
                    sn = str(attributes.get(self.config.sn_attribute) or "").strip()
                    things.append(Thing(thing_name=str(item.get("thingName") or ""), sn=sn))
                yield things
        except GatewayError:
            raise
        except Exception as exc:
            raise self._translate(exc) from exc

    def _session(self) -> Any:
        boto3, _config_cls, _boto_error, _client_error = _load_boto()
        profile = self.config.profile_name.strip()
        if profile:
            return boto3.Session(profile_name=profile)
        return boto3.Session()

    def _client_config(self) -> Any:
        _boto3, config_cls, _boto_error, _client_error = _load_boto()
        return config_cls(
            connect_timeout=5,
            read_timeout=5,
            defaults_mode="standard",
            retries={"mode": "standard", "total_max_attempts": 3},
        )

    def _get_iot_client(self) -> Any:
        with self._lock:
            if self._iot_client is None:
                self._iot_client = self._session().client(
                    "iot",
                    region_name=self.config.iot_region,
                    config=self._client_config(),
                )
            return self._iot_client

    def _get_iot_data_client(self) -> Any:
        with self._lock:
            if self._iot_data_client is None:
                endpoint = self._get_iot_client().describe_endpoint(endpointType="iot:Data-ATS")
                address = str(endpoint["endpointAddress"])
                self._iot_data_client = self._session().client(
                    "iot-data",
                    region_name=self.config.iot_region,
                    endpoint_url="https://" + address,
                    config=self._client_config(),
                )
            return self._iot_data_client

    @staticmethod
    def _translate(exc: Exception) -> GatewayError:
        _boto3, _config_cls, boto_error, client_error = _load_boto()
        if isinstance(exc, client_error):
            error = (getattr(exc, "response", None) or {}).get("Error") or {}
            code = str(error.get("Code") or "ClientError")
            message = str(error.get("Message") or exc)
            return GatewayError(code, message)
        if isinstance(exc, (boto_error, OSError, ValueError, KeyError, TypeError)):
            return GatewayError(type(exc).__name__, str(exc))
        return GatewayError(type(exc).__name__, str(exc))


class DeviceQueryService:
    """SN 查询与设备列表刷新。网关可替换，便于离线自测。"""

    def __init__(self, config: AppConfig, repository: ThingRepository, gateway: Any) -> None:
        self.config = config
        self.repository = repository
        self.gateway = gateway
        self._last_refresh_at = 0.0

    def query_by_sn(self, sn: str) -> QueryResult:
        """按 SN 查 CSV，再逐台读默认影子。"""
        wanted = sn.strip()
        if not wanted:
            raise ValueError("SN 不能为空")
        try:
            things = self.repository.find_by_sn(wanted)
        except FileNotFoundError:
            return QueryResult(
                status="csv_missing",
                message="CSV 不存在，请手动刷新设备列表后重新查询。",
                sn=wanted,
            )
        if not things:
            return QueryResult(
                status="sn_not_found",
                message="CSV 中未找到该 SN，请按需手动刷新设备列表后重新查询。",
                sn=wanted,
            )
        devices = [self._query_device(thing) for thing in things]
        error_count = sum(1 for device in devices if device.shadow_status == "error")
        if error_count == len(devices):
            status = "error"
        elif error_count:
            status = "partial_error"
        else:
            status = "ok"
        result = QueryResult(
            status=status,
            message="",
            sn=wanted,
            devices=devices,
            matched_count=len(devices),
        )
        result.message = format_query_message(result)
        return result

    def refresh_inventory(
        self,
        on_progress: Callable[[RefreshProgress], None] | None = None,
    ) -> RefreshProgress:
        """从 AWS IoT 拉全量 Thing，原子替换 CSV。成功后 5 秒内不能再次刷新。"""
        remaining = self.refresh_remaining_seconds()
        if remaining > 0:
            raise CooldownError(remaining)
        started = time.monotonic()
        things: list[Thing] = []
        pages = 0
        missing = 0

        def publish(status: str, status_text: str, *, written: int = 0, error_text: str = "") -> RefreshProgress:
            progress = RefreshProgress(
                status=status,
                status_text=status_text,
                processed_pages=pages,
                processed_devices=len(things),
                missing_sn_count=missing,
                written_devices=written,
                elapsed_seconds=time.monotonic() - started,
                error_text=error_text,
                csv_path=str(self.config.csv_path),
            )
            if on_progress is not None:
                on_progress(progress)
            return progress

        try:
            for page in self.gateway.iter_thing_pages():
                pages += 1
                missing += sum(1 for thing in page if not thing.sn.strip())
                things.extend(page)
                publish("running", "正在刷新")
            if not things:
                raise GatewayError("EmptyInventory", "AWS 未返回设备，已取消替换 CSV")
            written = self.repository.replace_all(things)
        except GatewayError as exc:
            publish("failed", "刷新失败", error_text=exc.message)
            raise
        except Exception as exc:
            publish("failed", "刷新失败", error_text=str(exc))
            raise
        self._last_refresh_at = time.monotonic()
        return publish("succeeded", "刷新完成", written=written)

    def refresh_remaining_seconds(self) -> int:
        """距离下次允许刷新的秒数。"""
        if self._last_refresh_at <= 0:
            return 0
        elapsed = time.monotonic() - self._last_refresh_at
        remaining = REFRESH_COOLDOWN_SEC - elapsed
        if remaining <= 0:
            return 0
        return int(remaining + 0.999)

    def _query_device(self, thing: Thing) -> DeviceRecord:
        try:
            shadow = self.gateway.read_default_shadow(thing.thing_name)
        except GatewayError as exc:
            status = "not_found" if exc.code == "ResourceNotFoundException" else "error"
            status_text = "无默认影子" if status == "not_found" else "读取失败"
            return DeviceRecord(
                thing_name=thing.thing_name,
                sn=thing.sn,
                shadow_status=status,
                status_text=status_text,
                error_text="" if status == "not_found" else f"{exc.code}: {exc.message}",
            )
        state = shadow.get("state") if isinstance(shadow, dict) else None
        reported = state.get("reported") if isinstance(state, dict) else None
        if not isinstance(reported, dict):
            versions: dict[str, Any] = {}
            missing: list[str] = []
            version_status = "not_reported"
        else:
            versions, missing = self._extract_versions(reported)
            if missing:
                version_status = "partial"
            elif versions:
                version_status = "ok"
            else:
                version_status = "not_reported"
        record = DeviceRecord(
            thing_name=thing.thing_name,
            sn=thing.sn,
            shadow_status="ok",
            status_text="读取成功",
            version_status=version_status,
            versions=versions,
            missing_version_fields=missing,
            shadow=shadow if isinstance(shadow, dict) else None,
            shadow_text=json.dumps(shadow, ensure_ascii=False, indent=2),
            reported_at_text=format_reported_at(shadow if isinstance(shadow, dict) else None),
        )
        rows = _version_rows(versions)
        record.hardware_rows = [row for row in rows if row.is_hardware]
        record.software_rows = [row for row in rows if not row.is_hardware]
        return record

    def _extract_versions(self, reported: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """``version_fields`` 有配置时按路径取；否则自动发现名字里带 version 的字段。"""
        versions: dict[str, Any] = {}
        missing: list[str] = []
        if self.config.version_fields:
            for name, path in self.config.version_fields.items():
                value: Any = reported
                found = True
                for part in str(path).split("."):
                    if not part:
                        continue
                    if not isinstance(value, dict) or part not in value:
                        found = False
                        break
                    value = value[part]
                if found and value is not None and value != "":
                    versions[name] = value
                else:
                    missing.append(name)
            return versions, missing
        _collect_version_fields(reported, "", False, versions)
        return versions, missing


def format_query_message(result: QueryResult) -> str:
    """拼出查询结果那一行说明。CSV 缺失和找不到 SN 沿用服务里已经写好的句子。"""
    if result.status in ("csv_missing", "sn_not_found"):
        return result.message
    success_count = sum(1 for device in result.devices if device.shadow_status == "ok")
    summary = f"匹配 {result.matched_count} 台设备，成功读取 {success_count} 台。"
    if result.status == "error":
        return "设备版本查询失败：" + summary + " 请查看设备错误信息，检查 AWS 凭证及访问权限。"
    if result.status == "partial_error":
        return "设备版本查询部分成功：" + summary
    incomplete = any(
        device.shadow_status == "ok" and device.version_status != "ok" for device in result.devices
    )
    if incomplete:
        return "设备版本查询完成，部分设备未提供完整版本信息。" + summary
    return "设备版本查询成功：" + summary


def _version_rows(versions: dict[str, Any]) -> list[VersionRow]:
    rows: list[VersionRow] = []
    for name, value in versions.items():
        label, is_hardware, order = version_label(str(name))
        rows.append(
            VersionRow(
                name=str(name),
                label=label,
                value=_display_value(value),
                is_hardware=is_hardware,
                order=order,
            )
        )
    rows.sort(key=lambda row: (row.order, row.name))
    return rows


def _collect_version_fields(
    value: Any,
    path: str,
    version_context: bool,
    versions: dict[str, Any],
) -> None:
    """只收集 reported 里的版本字段，不使用影子文档顶层的 version 修订号。"""
    if isinstance(value, dict):
        for key, child in value.items():
            key_text = str(key)
            child_path = f"{path}.{key_text}" if path else key_text
            in_version = version_context or ("version" in key_text.casefold())
            _collect_version_fields(child, child_path, in_version, versions)
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            child_path = f"{path}.{index}" if path else str(index)
            _collect_version_fields(child, child_path, version_context, versions)
        return
    if not version_context or not path:
        return
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return
    if isinstance(value, str) and value == "":
        return
    versions[path] = value


def _load_boto() -> tuple[Any, Any, Any, Any]:
    # 桌面工具只用命名 profile。关掉实例元数据探测，避免后台线程在无 IMDS 时一直卡住。
    os.environ.setdefault("AWS_EC2_METADATA_DISABLED", "true")
    os.environ.setdefault("AWS_DEFAULTS_MODE", "standard")
    try:
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError as exc:
        raise GatewayError(
            "MissingDependency",
            f"未安装 boto3，请先执行 pip install boto3（{exc}）",
        ) from exc
    return boto3, Config, BotoCoreError, ClientError
