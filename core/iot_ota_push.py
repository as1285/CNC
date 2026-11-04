"""按已发布分组，把 OTA 推到指定 SN 对应的设备。

流程与 NestPad「推送 OTA」相同，凭证用云端版本那套 AWS profile：

1. 列出 S3 发布目录里带 ``manifest.json`` 的分组。
2. 读取清单和软件、固件、历史版本，核对三合一与主控、副控、主轴末端板。
3. 用本地 CSV 把 SN 换成 Thing，并确认没有排队或进行中的 IoT Job。
4. 检查安装包还能访问，再创建快照作业。作业文档只带三个清单地址。

刷新分组有 60 秒冷却，记录在 ``config/ota_group_refresh.json``，不入库。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

from core.iot_shadow_query import (
    GatewayError,
    ThingRepository,
    _load_boto,
    load_config,
    project_root,
)

MANIFEST_KEYS = ("softwareJsonUrl", "firmwareJsonUrl", "historyVersionJsonUrl")
SOFTWARE_PACKAGES = ("small-screen", "forlinx-system")
FIRMWARE_PACKAGES = (
    "main-controller",
    "vice-controller",
    "spindle-end-controller",
    "tool-lib-controller",
    "fourth-axis-controller",
    "vise-controller",
    "handwheel-controller",
)
HISTORY_PACKAGES = ("main-controller", "vice-controller", "spindle-end-controller")
VERSION_GROUPS = (
    ("软件", (("small-screen", "小屏版本"), ("forlinx-system", "系统版本"))),
    (
        "固件",
        (
            ("firmwareVersion", "三合一版本"),
            ("main-controller", "主控版本"),
            ("vice-controller", "副控版本"),
            ("spindle-end-controller", "主轴末端板版本"),
        ),
    ),
    (
        "配件",
        (
            ("tool-lib-controller", "刀库版本"),
            ("fourth-axis-controller", "四轴版本"),
            ("vise-controller", "虎钳版本"),
            ("handwheel-controller", "手轮版本"),
        ),
    ),
)
TERMINAL_JOB_STATUSES = {"SUCCEEDED", "FAILED", "TIMED_OUT", "REJECTED", "REMOVED", "CANCELED"}
ACTIVE_JOB_STATUSES = ("QUEUED", "IN_PROGRESS")
GROUP_REFRESH_COOLDOWN_SEC = 60
MAX_JSON_BYTES = 4 * 1024 * 1024
JOB_ID_TIME_FORMAT = "%Y-%m-%d-%H-%M-%S"
_CERTAIN_CREATE_CODES = {
    "AccessDeniedException",
    "UnauthorizedException",
    "AccessDenied",
    "InvalidRequestException",
    "NoCredentialsError",
    "PartialCredentialsError",
    "ProfileNotFound",
    "ParamValidationError",
}
_UNCERTAIN_CREATE_CODES = {
    "RequestTimeout",
    "RequestTimeoutException",
    "ConnectTimeoutError",
    "ReadTimeoutError",
    "EndpointConnectionError",
    "ConnectionClosedError",
}


class OtaPushError(Exception):
    """推送前检查或创建作业失败。``code`` 给界面区分要不要重新加载分组。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class CooldownError(OtaPushError):
    """刷新分组还在冷却时间内。"""

    def __init__(self, remaining_seconds: int) -> None:
        self.remaining_seconds = remaining_seconds
        super().__init__("RefreshCooldown", f"{remaining_seconds} 秒后可刷新")


@dataclass
class OtaConfig:
    """推送用到的 AWS、发布目录和作业名前缀。"""

    iot_region: str = "us-east-1"
    iot_account_id: str = "270484777224"
    profile_name: str = "nestpad-ota"
    csv_path: Path = field(default_factory=Path)
    s3_region: str = "us-east-1"
    s3_bucket: str = "cnc-lab"
    release_prefix: str = "cnc-lab/"
    download_base_url: str = "https://test-platform.worksbase.com"
    job_id_prefix: str = "nestpad-manager"
    job_retry_times: int = 5


@dataclass
class ReleaseInfo:
    """一次发布的清单、版本和内容指纹。指纹变了就不能沿用上次的确认。"""

    group: str
    revision: str
    manifest: dict[str, str]
    versions: dict[str, str]
    documents: dict[str, Any]


@dataclass
class OtaPreflight:
    """检查通过后的设备和发布指纹。推送时必须原样带回。"""

    sns: list[str]
    things: list[dict[str, Any]]
    group: str
    revision: str
    versions: dict[str, str]


@dataclass
class OtaResult:
    """AWS 返回的作业编号。"""

    job_id: str
    job_arn: str
    thing_names: list[str]
    group: str
    revision: str


def group_cache_path() -> Path:
    """分组列表和刷新时间。不入库。"""
    return project_root() / "config" / "ota_group_refresh.json"


def load_ota_config(path: Path | None = None) -> OtaConfig:
    """读取 ``config/iot_shadow.json`` 里多出来的发布字段。缺了就用 NestPad 的默认值。"""
    shadow = load_config(path)
    config_path = path or (project_root() / "config" / "iot_shadow.json")
    data: dict[str, Any] = {}
    if config_path.is_file():
        loaded = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    prefix = str(data.get("release_prefix") or "cnc-lab/").strip()
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    retry = data.get("job_retry_times", 5)
    if isinstance(retry, bool) or not isinstance(retry, int) or not 0 <= retry <= 10:
        raise ValueError("aws_iot_job.job_retry_times 必须为 0 至 10 的整数")
    job_id = str(data.get("job_id_prefix") or data.get("job_id") or "nestpad-manager").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,44}", job_id):
        raise ValueError("aws_iot_job.job_id 必须为 1 至 44 位英文字母、数字、下划线或连字符")
    download = str(data.get("download_base_url") or "https://test-platform.worksbase.com").strip().rstrip("/")
    _require_http_base(download)
    account = shadow.iot_account_id.strip()
    if not re.fullmatch(r"\d{12}", account):
        raise ValueError("iot_account_id 必须为 12 位数字字符串")
    return OtaConfig(
        iot_region=shadow.iot_region,
        iot_account_id=account,
        profile_name=shadow.profile_name,
        csv_path=shadow.csv_path,
        s3_region=str(data.get("s3_region") or shadow.iot_region or "us-east-1").strip(),
        s3_bucket=str(data.get("s3_bucket") or "cnc-lab").strip(),
        release_prefix=prefix,
        download_base_url=download,
        job_id_prefix=job_id,
        job_retry_times=retry,
    )


def parse_sns(text: str) -> list[str]:
    """按换行、逗号或空格拆 SN，去掉空项并保持顺序去重。"""
    parts = [item.strip() for item in re.split(r"[\s,，;；]+", str(text or "")) if item.strip()]
    sns = list(dict.fromkeys(parts))
    if not sns or len(sns) > 1000:
        raise OtaPushError("InvalidSns", "请输入 1 至 1000 个 SN")
    if any(len(sn) > 256 for sn in sns):
        raise OtaPushError("InvalidSns", "SN 必须为 1 至 256 个字符的字符串")
    return sns


def validate_group(group: str, release_prefix: str) -> None:
    """分组必须落在配置的发布目录下，不能带 ``.``、``..`` 或空段。"""
    if not isinstance(group, str) or not group.startswith(release_prefix) or group.endswith("/"):
        raise ValueError("发布分组不在配置的发布目录中")
    if any(part in ("", ".", "..") for part in group.split("/")):
        raise ValueError("发布分组不在配置的发布目录中")


def copy_group_name(group: str, release_prefix: str) -> str:
    """复制给发布页用的短名称，去掉发布目录前缀。"""
    if group.startswith(release_prefix):
        return group[len(release_prefix) :]
    return group


GROUP_PAGE_SIZE = 8


def group_page(groups: list[str], page: int, page_size: int = GROUP_PAGE_SIZE) -> tuple[list[str], int, int]:
    """切出一页分组。页码从 1 开始，空列表也算 1 页。"""
    size = page_size if page_size > 0 else GROUP_PAGE_SIZE
    total_pages = max(1, (len(groups) + size - 1) // size)
    current = min(max(int(page), 1), total_pages)
    start = (current - 1) * size
    return groups[start : start + size], current, total_pages


def validate_url(url: Any) -> str:
    """清单里的地址只能是 HTTP、HTTPS 或 S3，不能带账号。"""
    if not isinstance(url, str) or not url or any(ord(char) < 33 for char in url):
        raise ValueError("发布清单 URL 无效")
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https", "s3"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("发布清单 URL 必须为 HTTP、HTTPS 或 S3 地址")
    return url


def version_sections(versions: dict[str, str]) -> list[dict[str, Any]]:
    """按软件、固件、配件排好界面上的版本行。没有的显示「未提供」。"""
    sections = []
    for title, rows in VERSION_GROUPS:
        sections.append(
            {
                "title": title,
                "rows": [
                    {"name": name, "label": label, "value": versions.get(name) or "未提供"}
                    for name, label in rows
                ],
            }
        )
    return sections


def explain_error(exc: BaseException) -> str:
    """把检查失败整理成可以贴到页面上的几行字。"""
    if not isinstance(exc, OtaPushError):
        if isinstance(exc, GatewayError):
            return exc.message
        return str(exc)
    lines = [exc.message]
    details = exc.details
    missing = details.get("sns") or []
    if missing:
        lines.append("未匹配 SN：" + "、".join(str(item) for item in missing))
    blocked_lines = []
    for item in details.get("blocked") or []:
        if not isinstance(item, dict):
            continue
        jobs = []
        for job in item.get("jobs") or []:
            if not isinstance(job, dict):
                continue
            status = str(job.get("status") or "")
            label = {"QUEUED": "加入队列", "IN_PROGRESS": "正在进行中"}.get(status, "等待任务状态确认")
            jobs.append(f"{job.get('job_id') or '未知任务'}（{label}）")
        blocked_lines.append(f"{item.get('thing_name')}：" + "、".join(jobs))
    if blocked_lines:
        lines.extend(blocked_lines)
    for item in details.get("errors") or []:
        if isinstance(item, dict):
            lines.append(f"{item.get('thing_name')}：{item.get('message')}")
    for item in details.get("asset_errors") or []:
        if isinstance(item, dict):
            lines.append(f"{item.get('url')}：{item.get('message')}")
    return "\n".join(line for line in lines if line)


def build_release(group: str, manifest: dict[str, Any], documents: dict[str, Any]) -> ReleaseInfo:
    """校验清单和三个 JSON，抽出界面要显示的版本。"""
    public_manifest = _validate_manifest(manifest)
    versions: dict[str, str] = {}
    for key, expected in (
        ("softwareJsonUrl", SOFTWARE_PACKAGES),
        ("firmwareJsonUrl", FIRMWARE_PACKAGES),
    ):
        versions.update(_package_versions(documents.get(key), expected))
    latest = _latest_version(documents.get("firmwareJsonUrl"))
    history = documents.get("historyVersionJsonUrl")
    entry = history.get(latest) if isinstance(history, dict) else None
    if not isinstance(entry, dict) or any(
        str(versions.get(name) or "").strip() != str(entry.get(name) or "").strip() for name in HISTORY_PACKAGES
    ):
        raise ValueError("三合一版本与历史版本表中的主控、副控、主轴末端板版本不一致")
    versions["firmwareVersion"] = latest
    return ReleaseInfo(
        group=group,
        revision=_revision(public_manifest, documents),
        manifest=public_manifest,
        versions=versions,
        documents=documents,
    )


def package_urls(documents: dict[str, Any]) -> list[str]:
    """软件和固件清单里实际要下载的地址。"""
    found: list[str] = []
    seen: set[str] = set()
    for key in ("softwareJsonUrl", "firmwareJsonUrl"):
        for url in _urls_in_document(documents.get(key)):
            if url not in seen:
                seen.add(url)
                found.append(url)
    return found


class OtaPushService:
    """分组、检查和创建作业。同一时刻只允许一次检查或推送。"""

    def __init__(
        self,
        config: OtaConfig,
        repository: ThingRepository,
        gateway: Any,
        cache_path: Path | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        self.repository = repository
        self.gateway = gateway
        self.cache_path = cache_path or group_cache_path()
        self.clock = clock or time.time
        self._lock = threading.RLock()
        self._push_lock = threading.Lock()
        self._releases: dict[str, ReleaseInfo] = {}
        self._reservations: dict[str, str] = {}
        self._last_job_id = ""

    def list_groups(self, force: bool = False) -> dict[str, Any]:
        """返回分组名。``force`` 时忽略本地缓存，并遵守 60 秒冷却。"""
        with self._lock:
            cached = self._read_cache()
            remaining = self.remaining_seconds()
            if not force and cached is not None:
                groups = cached
                from_cache = True
            else:
                if force and remaining > 0:
                    raise CooldownError(remaining)
                groups = self._fetch_groups()
                self._write_cache(groups)
                from_cache = False
                remaining = self.remaining_seconds()
        source = "缓存" if from_cache else "服务器"
        state = "已加载缓存分组" if from_cache else "服务器分组已更新"
        return {
            "groups": groups,
            "cached": from_cache,
            "remaining_seconds": remaining,
            "message": f"{state}。分组查询完成：已从{source}加载 {len(groups)} 个分组。",
        }

    def remaining_seconds(self) -> int:
        """距离下次允许强制刷新还有几秒。"""
        payload = self._read_payload()
        timestamp = payload.get("succeeded_at") if payload else None
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
            return 0
        elapsed = self.clock() - float(timestamp)
        remaining = GROUP_REFRESH_COOLDOWN_SEC - elapsed
        if remaining <= 0:
            return 0
        return min(GROUP_REFRESH_COOLDOWN_SEC, int(remaining + 0.999))

    def get_release(self, group: str, force: bool = False) -> ReleaseInfo:
        """读取并校验一个分组。``force`` 时不使用刚才的内存结果。"""
        validate_group(group, self.config.release_prefix)
        with self._lock:
            cached = self._releases.get(group)
            if cached is not None and not force:
                return cached
            manifest = self.gateway.read_manifest(group)
            public = _validate_manifest(manifest)
            documents = {key: self.gateway.read_url(public[key]) for key in MANIFEST_KEYS}
            release = build_release(group, public, documents)
            self._releases[group] = release
            return release

    def revalidate(self, group: str, revision: str) -> ReleaseInfo:
        """推送前重新读服务器。内容和确认时不一致就停止。"""
        if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{64}", revision):
            raise OtaPushError("ReleaseChanged", "请选择已加载完成的发布版本")
        release = self.get_release(group, force=True)
        if release.revision != revision:
            raise OtaPushError("ReleaseChanged", "发布内容已变更，请点击重新加载版本")
        return release

    def preflight(self, sns: list[str], group: str, revision: str) -> OtaPreflight:
        """解析 SN、重读发布内容，并确认设备当前没有未完成的作业。"""
        if not self._push_lock.acquire(blocking=False):
            raise OtaPushError("PushInProgress", "已有 OTA 检查或推送正在执行，请稍候")
        try:
            things = self._resolve(sns)
            release = self.revalidate(group, revision)
            self._check_jobs(things)
            self._check_files(release)
            return OtaPreflight(
                sns=list(sns),
                things=things,
                group=release.group,
                revision=release.revision,
                versions=dict(release.versions),
            )
        finally:
            self._push_lock.release()

    def push(
        self,
        sns: list[str],
        group: str,
        revision: str,
        expected_things: list[str],
        now: datetime | None = None,
    ) -> OtaResult:
        """再次检查后创建作业。设备名单和确认时不一致就不会创建。"""
        if not self._push_lock.acquire(blocking=False):
            raise OtaPushError("PushInProgress", "已有 OTA 检查或推送正在执行，请稍候")
        names: list[str] = []
        job_id = ""
        try:
            things = self._resolve(sns)
            names = [str(item["thing_name"]) for item in things]
            if sorted(names) != sorted(str(item) for item in expected_things):
                raise OtaPushError("TargetsChanged", "CSV 对应设备已变更，请重新检查并确认")
            release = self.revalidate(group, revision)
            self._check_jobs(things)
            self._check_files(release)
            job_id = f"{self.config.job_id_prefix}-{(now or datetime.now()).strftime(JOB_ID_TIME_FORMAT)}"
            if job_id == self._last_job_id:
                raise OtaPushError("JobNameConflict", f"任务名称 {job_id} 已使用，请稍后重试", {"job_id": job_id})
            self._last_job_id = job_id
            for name in names:
                self._reservations[name] = job_id
            document = {key: release.manifest[key] for key in MANIFEST_KEYS}
            try:
                result = self.gateway.create_ota_job(job_id, names, document, release.group)
            except Exception as exc:
                self._raise_create_failure(exc, names, job_id)
                raise
            return OtaResult(
                job_id=str(result.get("jobId") or job_id),
                job_arn=str(result.get("jobArn") or ""),
                thing_names=names,
                group=release.group,
                revision=release.revision,
            )
        finally:
            self._push_lock.release()

    def _fetch_groups(self) -> list[str]:
        groups = []
        for name in self.gateway.list_group_names():
            try:
                validate_group(str(name), self.config.release_prefix)
            except ValueError:
                continue
            groups.append(str(name))
        return sorted(set(groups), reverse=True)

    def _resolve(self, sns: list[str]) -> list[dict[str, Any]]:
        if not isinstance(sns, list) or not sns or len(sns) > 1000:
            raise OtaPushError("InvalidSns", "请输入 1 至 1000 个 SN")
        if any(not isinstance(sn, str) or not sn.strip() or len(sn.strip()) > 256 for sn in sns):
            raise OtaPushError("InvalidSns", "SN 必须为 1 至 256 个字符的字符串")
        wanted = list(dict.fromkeys(sn.strip() for sn in sns))
        wanted_set = set(wanted)
        try:
            rows = list(self.repository._iter_things())
        except FileNotFoundError as exc:
            raise OtaPushError("CsvMissing", "设备列表不存在，请先刷新设备列表") from exc
        by_sn: dict[str, list[str]] = {}
        for line_num, thing in rows:
            if not thing.sn:
                continue
            if not thing.thing_name:
                if thing.sn in wanted_set:
                    raise ValueError(f"CSV 第 {line_num} 行匹配 SN，但设备名为空")
                continue
            names = by_sn.setdefault(thing.sn, [])
            if thing.thing_name not in names:
                names.append(thing.thing_name)
        missing = [sn for sn in wanted if sn not in by_sn]
        if missing:
            raise OtaPushError("SnNotFound", "部分 SN 未匹配到设备，已取消整批推送", {"sns": missing})
        grouped: dict[str, list[str]] = {}
        order: list[str] = []
        for sn in wanted:
            for name in by_sn[sn]:
                if name not in grouped:
                    grouped[name] = []
                    order.append(name)
                if sn not in grouped[name]:
                    grouped[name].append(sn)
        return [{"thing_name": name, "sns": grouped[name]} for name in order]

    def _check_jobs(self, things: list[dict[str, Any]]) -> None:
        blocked = []
        errors = []
        for thing in things:
            name = str(thing["thing_name"])
            try:
                jobs = []
                seen: set[str] = set()
                for job in self.gateway.list_active_jobs(name):
                    job_id = str(job.get("job_id") or "")
                    if not job_id or job_id in seen:
                        continue
                    seen.add(job_id)
                    jobs.append({"job_id": job_id, "status": str(job.get("status") or "QUEUED")})
                reserved = self._reservations.get(name)
                if reserved and reserved not in seen:
                    status = str(self.gateway.job_status(reserved, name) or "PENDING_VISIBILITY")
                    if status in TERMINAL_JOB_STATUSES:
                        self._reservations.pop(name, None)
                    else:
                        jobs.append({"job_id": reserved, "status": status})
                if jobs:
                    blocked.append({"thing_name": name, "jobs": jobs})
            except Exception as exc:
                errors.append({"thing_name": name, "message": explain_error(exc)})
        if blocked or errors:
            raise OtaPushError(
                "DevicesUnavailable",
                "设备存在排队、运行中的任务，或任务状态无法确认，已取消整批推送",
                {"blocked": blocked, "errors": errors},
            )

    def _check_files(self, release: ReleaseInfo) -> None:
        urls = package_urls(release.documents)
        errors: list[dict[str, str]] = []
        if not urls:
            return

        def probe(url: str) -> dict[str, str] | None:
            try:
                self.gateway.inspect_url(url)
            except Exception as exc:
                return {"url": url, "message": explain_error(exc)}
            return None

        workers = min(8, len(urls))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for item in pool.map(probe, urls):
                if item:
                    errors.append(item)
        if errors:
            raise OtaPushError(
                "ReleaseFilesUnavailable",
                "发布引用的安装包缺失或无法确认，已停止操作",
                {"asset_errors": errors},
            )

    def _raise_create_failure(self, exc: Exception, names: list[str], job_id: str) -> None:
        code = exc.code if isinstance(exc, GatewayError) else type(exc).__name__
        status = getattr(exc, "status_code", None)
        message = explain_error(exc)
        if code == "ResourceAlreadyExistsException":
            self._clear_reservation(names, job_id)
            raise OtaPushError("JobNameConflict", f"服务器已存在任务 {job_id}，请稍后重试", {"job_id": job_id}) from exc
        definite = code in _CERTAIN_CREATE_CODES or (
            isinstance(status, int) and status < 500 and code not in _UNCERTAIN_CREATE_CODES
        )
        if definite:
            self._clear_reservation(names, job_id)
            raise OtaPushError(code or "CreateFailed", message, {"job_id": job_id}) from exc
        raise OtaPushError(
            "JobCreationUncertain",
            f"创建结果未确认，请核查任务 {job_id}：{message}",
            {"job_id": job_id},
        ) from exc

    def _clear_reservation(self, names: list[str], job_id: str) -> None:
        for name in names:
            if self._reservations.get(name) == job_id:
                self._reservations.pop(name, None)

    def _read_payload(self) -> dict[str, Any] | None:
        if not self.cache_path.is_file():
            return None
        try:
            loaded = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return loaded if isinstance(loaded, dict) else None

    def _read_cache(self) -> list[str] | None:
        payload = self._read_payload()
        groups = payload.get("groups") if payload else None
        if not isinstance(groups, list) or not all(isinstance(item, str) for item in groups):
            return None
        return list(groups)

    def _write_cache(self, groups: list[str]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"succeeded_at": self.clock(), "groups": groups}
        temporary = self.cache_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.cache_path)


class AwsOtaGateway:
    """S3 发布目录和 AWS IoT Jobs。"""

    def __init__(self, config: OtaConfig) -> None:
        self.config = config
        self._lock = threading.RLock()
        self._s3: Any = None
        self._iot: Any = None

    def list_group_names(self) -> list[str]:
        names = []
        try:
            paginator = self._s3_client().get_paginator("list_objects_v2")
            pages = paginator.paginate(Bucket=self.config.s3_bucket, Prefix=self.config.release_prefix)
            for page in pages:
                for item in page.get("Contents") or []:
                    key = str(item.get("Key") or "")
                    if key.endswith("/manifest.json"):
                        names.append(key[: -len("/manifest.json")])
        except GatewayError:
            raise
        except Exception as exc:
            raise _translate_aws(exc) from exc
        return names

    def read_manifest(self, group: str) -> dict[str, Any]:
        validate_group(group, self.config.release_prefix)
        return self._read_s3_json(f"{group}/manifest.json")

    def read_url(self, url: str) -> dict[str, Any]:
        key = source_key(url, self.config)
        if key:
            return self._read_s3_json(key)
        return _read_http_json(url)

    def inspect_url(self, url: str) -> None:
        """只确认安装包还在，不下载文件本体。"""
        key = source_key(url, self.config)
        if key:
            try:
                self._s3_client().head_object(Bucket=self.config.s3_bucket, Key=key)
            except GatewayError:
                raise
            except Exception as exc:
                raise GatewayError("ReleaseFileReadFailed", f"检查安装包失败：{exc}") from exc
            return
        request = Request(url, method="HEAD", headers={"Cache-Control": "no-cache"})
        try:
            with urlopen(request, timeout=20) as response:
                status = getattr(response, "status", 200)
                if status >= 400:
                    raise GatewayError("ReleaseFileReadFailed", f"检查安装包失败：HTTP {status}")
        except GatewayError:
            raise
        except HTTPError as exc:
            raise GatewayError("ReleaseFileReadFailed", f"检查安装包失败：HTTP {exc.code}") from exc
        except (URLError, OSError, TimeoutError) as exc:
            raise GatewayError("ReleaseFileReadFailed", f"检查安装包失败：{exc}") from exc

    def list_active_jobs(self, thing_name: str) -> list[dict[str, str]]:
        active: list[dict[str, str]] = []
        try:
            client = self._iot_client()
            for status in ACTIVE_JOB_STATUSES:
                token = None
                seen_tokens: set[str] = set()
                while True:
                    params: dict[str, Any] = {"thingName": thing_name, "status": status, "maxResults": 250}
                    if token:
                        params["nextToken"] = token
                    response = client.list_job_executions_for_thing(**params)
                    for item in response.get("executionSummaries") or []:
                        summary = item.get("jobExecutionSummary") or {}
                        actual = str(summary.get("status") or status)
                        if actual not in ACTIVE_JOB_STATUSES:
                            continue
                        job_id = str(item.get("jobId") or "")
                        if job_id:
                            active.append({"job_id": job_id, "status": actual})
                    token = response.get("nextToken")
                    if not token:
                        break
                    if token in seen_tokens:
                        raise ValueError("AWS Jobs 返回重复分页标记，无法确认设备任务状态")
                    seen_tokens.add(token)
        except GatewayError:
            raise
        except Exception as exc:
            raise _translate_aws(exc) from exc
        return active

    def job_status(self, job_id: str, thing_name: str) -> str:
        try:
            response = self._iot_client().describe_job_execution(jobId=job_id, thingName=thing_name)
            execution = response.get("execution") or {}
            return str(execution.get("status") or "PENDING_VISIBILITY")
        except Exception as exc:
            translated = exc if isinstance(exc, GatewayError) else _translate_aws(exc)
            if translated.code == "ResourceNotFoundException":
                return "PENDING_VISIBILITY"
            raise translated from exc

    def create_ota_job(self, job_id: str, thing_names: list[str], document: dict[str, str], group: str) -> dict[str, Any]:
        targets = [
            f"arn:aws:iot:{self.config.iot_region}:{self.config.iot_account_id}:thing/{name}"
            for name in thing_names
        ]
        payload = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
        try:
            return self._iot_client().create_job(
                jobId=job_id,
                targets=targets,
                document=payload,
                targetSelection="SNAPSHOT",
                description=f"OTA update for {group}",
                jobExecutionsRolloutConfig={"maximumPerMinute": 1000},
                jobExecutionsRetryConfig={
                    "criteriaList": [
                        {"failureType": "ALL", "numberOfRetries": self.config.job_retry_times}
                    ]
                },
            )
        except GatewayError:
            raise
        except Exception as exc:
            raise _translate_aws(exc) from exc

    def _s3_client(self) -> Any:
        with self._lock:
            if self._s3 is None:
                self._s3 = self._session().client("s3", region_name=self.config.s3_region, config=_client_config())
            return self._s3

    def _iot_client(self) -> Any:
        with self._lock:
            if self._iot is None:
                self._iot = self._session().client("iot", region_name=self.config.iot_region, config=_client_config())
            return self._iot

    def _session(self) -> Any:
        boto3, _config_cls, _boto_error, _client_error = _load_boto()
        profile = self.config.profile_name.strip()
        if profile:
            return boto3.Session(profile_name=profile)
        return boto3.Session()

    def _read_s3_json(self, key: str) -> dict[str, Any]:
        try:
            response = self._s3_client().get_object(Bucket=self.config.s3_bucket, Key=key)
            body = response["Body"]
            try:
                raw = body.read(MAX_JSON_BYTES + 1)
            finally:
                close = getattr(body, "close", None)
                if callable(close):
                    close()
            return _decode_json(raw)
        except GatewayError:
            raise
        except Exception as exc:
            raise GatewayError("ReleaseReadFailed", f"读取发布清单失败：{exc}") from exc


def build_service(config: OtaConfig | None = None) -> OtaPushService:
    """给桌面和网页用的默认服务。"""
    ota = config or load_ota_config()
    return OtaPushService(ota, ThingRepository(ota.csv_path), AwsOtaGateway(ota))


def source_key(url: str, config: OtaConfig) -> str:
    """能映射到当前发布桶时返回对象键，否则返回空串，改走 HTTP。"""
    validate_url(url)
    parts = urlsplit(url)
    if parts.query or parts.fragment:
        raise ValueError("发布文件地址不能包含临时查询参数或锚点")
    host = parts.hostname or ""
    if parts.scheme == "s3":
        if host != config.s3_bucket:
            raise ValueError("S3 清单不在配置的发布桶")
        key = unquote(parts.path).lstrip("/")
    else:
        virtual = {
            f"{config.s3_bucket}.s3.{config.s3_region}.amazonaws.com",
            f"{config.s3_bucket}.s3.amazonaws.com",
        }
        if host in virtual:
            key = unquote(parts.path).lstrip("/")
        elif url.startswith(config.download_base_url.rstrip("/") + "/"):
            key = unquote(url[len(config.download_base_url.rstrip("/")) + 1 :])
        else:
            return ""
    if not key.startswith(config.release_prefix) or any(part in ("", ".", "..") for part in key.split("/")):
        raise ValueError("发布文件不在配置的 S3 发布目录内")
    return key


def _require_http_base(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("download_base_url 必须为 HTTP 或 HTTPS 地址前缀，不能包含账户、查询参数或锚点")


def _validate_manifest(manifest: Any) -> dict[str, str]:
    if not isinstance(manifest, dict):
        raise ValueError("manifest 必须为 JSON 对象")
    public = {}
    for key in MANIFEST_KEYS:
        public[key] = validate_url(manifest.get(key))
    return public


def _package_versions(document: Any, expected: tuple[str, ...]) -> dict[str, str]:
    packages = _download_list(document)
    found: set[str] = set()
    versions: dict[str, str] = {}
    for item in packages:
        _validate_package(item)
        name = item.get("package-name")
        if not isinstance(name, str) or not name or name in found:
            raise ValueError("发布清单包名称为空或重复")
        found.add(name)
        versions[name] = str(item.get("version") or "").strip()
    if not set(expected).issubset(found):
        raise ValueError("发布清单缺少软件、固件或配件版本")
    return versions


def _download_list(document: Any) -> list[dict[str, Any]]:
    updates = document.get("updates") if isinstance(document, dict) else None
    packages = updates.get("download") if isinstance(updates, dict) else None
    if not isinstance(packages, list) or not packages:
        raise ValueError("发布清单缺少下载列表")
    return packages


def _latest_version(document: Any) -> str:
    updates = document.get("updates") if isinstance(document, dict) else None
    latest = updates.get("latest-version") if isinstance(updates, dict) else None
    if not isinstance(latest, str) or not latest.strip():
        raise ValueError("发布清单缺少三合一版本")
    return latest.strip()


def _validate_package(item: Any) -> None:
    if not isinstance(item, dict):
        raise ValueError("发布包缺少版本信息")
    version = item.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("发布包缺少版本信息")
    files = item.get("flash-files")
    if files is not None:
        if not isinstance(files, list) or not files:
            raise ValueError("手轮刷写文件列表为空")
        for file in files:
            if not isinstance(file, dict) or not re.fullmatch(r"0x[0-9a-fA-F]+", str(file.get("address") or "")):
                raise ValueError("手轮刷写地址无效")
            validate_url(file.get("url"))
            _validate_sha256(file.get("sha256"))
        return
    pairs = []
    if "url" in item or "sha256" in item:
        pairs.append((item.get("url"), item.get("sha256")))
    for side in ("A", "B"):
        if f"url-{side}" in item or f"sha256-{side}" in item:
            pairs.append((item.get(f"url-{side}"), item.get(f"sha256-{side}")))
    if not pairs:
        raise ValueError("发布包 SHA256 无效")
    for url, digest in pairs:
        validate_url(url)
        _validate_sha256(digest)


def _validate_sha256(value: Any) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise ValueError("发布包 SHA256 无效")


def _urls_in_document(document: Any) -> list[str]:
    urls = []
    try:
        packages = _download_list(document)
    except ValueError:
        return urls
    for item in packages:
        if not isinstance(item, dict):
            continue
        files = item.get("flash-files")
        if isinstance(files, list):
            for file in files:
                if isinstance(file, dict) and isinstance(file.get("url"), str):
                    urls.append(file["url"])
            continue
        for field_name in ("url", "url-A", "url-B"):
            value = item.get(field_name)
            if isinstance(value, str) and value:
                urls.append(value)
    return urls


def _revision(manifest: dict[str, str], documents: dict[str, Any]) -> str:
    payload = json.dumps(
        {"documents": documents, "manifest": manifest},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _decode_json(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("发布 JSON 超过 4 MiB")
    try:
        loaded = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("发布清单必须为 JSON 对象") from exc
    if not isinstance(loaded, dict):
        raise ValueError("发布清单必须为 JSON 对象")
    return loaded


def _read_http_json(url: str) -> dict[str, Any]:
    validate_url(url)
    request = Request(url, headers={"Cache-Control": "no-cache", "Accept": "application/json"})
    try:
        with urlopen(request, timeout=20) as response:
            raw = response.read(MAX_JSON_BYTES + 1)
    except (URLError, OSError, TimeoutError) as exc:
        raise GatewayError("ReleaseReadFailed", f"读取发布清单失败：{exc}") from exc
    try:
        return _decode_json(raw)
    except ValueError as exc:
        raise GatewayError("ReleaseReadFailed", f"读取发布清单失败：{exc}") from exc


def _client_config() -> Any:
    _boto3, config_cls, _boto_error, _client_error = _load_boto()
    return config_cls(connect_timeout=10, read_timeout=30, retries={"mode": "standard", "total_max_attempts": 3})


def _translate_aws(exc: Exception) -> GatewayError:
    _boto3, _config_cls, boto_error, client_error = _load_boto()
    if isinstance(exc, client_error):
        error = exc.response.get("Error") or {}
        translated = GatewayError(str(error.get("Code") or "ClientError"), str(error.get("Message") or exc))
        translated.status_code = (exc.response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
        return translated
    if isinstance(exc, boto_error):
        return GatewayError(type(exc).__name__, str(exc))
    return GatewayError(type(exc).__name__, str(exc))
