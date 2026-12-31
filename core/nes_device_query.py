"""NES 平台设备查询：列出已入库设备，按 SN 查各模块最近上报的版本。

除登录外只发 GET 请求，不修改平台数据；单台详情见 ``core/nes_device_detail.py``。版本是设备最后一次上报的值，
设备离线时不代表当前实际版本。默认账号读自不入库的
``config/nes.json``，不写在代码里。
"""
from __future__ import annotations

import csv
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

BASE_URL = "https://nes.worksbase.com/api/nes"
TIMEOUT_SEC = 20.0

# 表格列顺序；平台以后新增的模块排在后面，用原始键名显示。
MODULE_LABELS: dict[str, str] = {
    "main-controller": "主控",
    "vice-controller": "副控",
    "small-screen": "小屏",
    "forlinx-system": "系统",
    "spindle-end-controller": "主轴末端板",
    "tool-lib-controller": "刀库",
    "fourth-axis-controller": "四轴",
    "vise-controller": "虎钳",
    "handwheel-controller": "手轮",
    "io-box": "IO 盒子",
}


class NesError(Exception):
    """可直接显示给用户的查询错误。"""


class NesAuthError(NesError):
    """账号密码错误，或登录已失效。"""


class NesNotFoundError(NesError):
    """平台上没有这台设备。"""


@dataclass(frozen=True)
class NesDevice:
    """一台已入库设备。"""

    sn: str
    device_id: str
    model: str = ""
    online: bool = False
    enabled: bool = True
    activated: bool = False
    created_at: str = ""
    last_seen_at: str = ""
    versions: dict[str, str] = field(default_factory=dict)
    present: dict[str, bool] = field(default_factory=dict)

    @property
    def status(self) -> str:
        if not self.enabled:
            return "已停用"
        if not self.activated:
            return "未激活"
        return "在线" if self.online else "离线"

    def version_text(self, module: str) -> str:
        """模块版本。配件已拔下时保留旧版本并注明。"""
        version = self.versions.get(module, "")
        if version and self.present.get(module) is False:
            return f"{version}（未接）"
        return version


@dataclass(frozen=True)
class SnMatch:
    """一个输入 SN 的查询结果。``device`` 为空表示没有入库。"""

    query: str
    device: NesDevice | None
    similar: tuple[str, ...] = ()


def load_default_account(path: Path | None = None) -> tuple[str, str]:
    """默认账号和密码，来自本机 ``config/nes.json``。文件不存在或格式不对时返回空。"""
    config_path = path or (Path(__file__).resolve().parents[1] / "config" / "nes.json")
    try:
        data = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    return str(data.get("username") or ""), str(data.get("password") or "")


def parse_sns(text: str) -> list[str]:
    """拆分粘贴的 SN：支持换行、空格、制表符、逗号、分号和顿号，去重并保持顺序。"""
    parts = re.split(r"[\s,，;；、]+", text.replace("\ufeff", "").replace("\u200b", ""))
    return list(dict.fromkeys(part.upper() for part in parts if part))


def local_time(value: Any) -> str:
    """平台的 UTC 时间转成本机时间。小数秒位数不固定，只取到秒。"""
    text = str(value or "")
    match = re.match(r"(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:?\d\d)?$", text)
    if not match:
        return text
    offset = match.group(3) or "Z"
    offset = "+0000" if offset == "Z" else offset.replace(":", "")
    try:
        moment = datetime.strptime(f"{match.group(1)} {match.group(2)}{offset}", "%Y-%m-%d %H:%M:%S%z")
        return moment.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError, OSError):
        return text


def parse_device(item: dict[str, Any]) -> NesDevice:
    """把接口里的一条设备记录转成 ``NesDevice``。"""
    versions = item.get("module_versions")
    present = item.get("modules_present")
    device_id = str(item.get("device_id") or "")
    return NesDevice(
        sn=str(item.get("sn") or device_id),
        device_id=device_id,
        model=str(item.get("model") or ""),
        online=bool(item.get("online")),
        enabled=item.get("enabled") is not False,
        activated=bool(item.get("activated_at")),
        created_at=local_time(item.get("created_at")),
        last_seen_at=local_time(item.get("last_seen_at")),
        versions={str(k): str(v) for k, v in versions.items() if v} if isinstance(versions, dict) else {},
        present={str(k): bool(v) for k, v in present.items()} if isinstance(present, dict) else {},
    )


def match_sns(sns: Iterable[str], devices: Iterable[NesDevice]) -> list[SnMatch]:
    """按输入顺序匹配设备。漏写 ``PA`` 前缀也能匹配；查不到时给出尾号相同的 SN。"""
    devices = list(devices)
    index: dict[str, NesDevice] = {}
    for device in devices:
        for key in (device.sn, device.device_id):
            if key:
                index.setdefault(key.upper(), device)
    result: list[SnMatch] = []
    seen: set[int] = set()
    for sn in sns:
        device = index.get(sn) or index.get("PA" + sn)
        if device is None:
            tail = sn[-5:]
            similar = [d.sn for d in devices if len(tail) == 5 and d.sn.upper().endswith(tail)]
            result.append(SnMatch(sn, None, tuple(similar[:3])))
        elif id(device) not in seen:
            seen.add(id(device))
            result.append(SnMatch(sn, device))
    return result


def module_columns(devices: Iterable[NesDevice]) -> list[tuple[str, str]]:
    """表格的模块列：已知模块固定顺序，平台新增的模块追加在后面。"""
    extra = sorted({key for device in devices for key in device.versions} - set(MODULE_LABELS))
    return [*MODULE_LABELS.items(), *((key, key) for key in extra)]


def write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    """导出 CSV，带 BOM，Excel 直接打开不乱码。"""
    with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def _http_json(method: str, url: str, body: dict | None, token: str) -> tuple[int, Any]:
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SEC) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except OSError as exc:  # URLError、超时、连接重置都属于 OSError
        raise NesError(f"连不上 NES 平台，请检查网络：{getattr(exc, 'reason', None) or exc}") from exc
    try:
        return status, json.loads(raw.decode("utf-8"))
    except ValueError:
        return status, None


class NesClient:
    """NES 管理接口客户端。令牌只放在内存里，失效时自动重新登录一次。"""

    def __init__(
        self,
        username: str,
        password: str,
        *,
        base_url: str = BASE_URL,
        transport: Callable[[str, str, dict | None, str], tuple[int, Any]] = _http_json,
    ) -> None:
        self.username = username
        self.password = password
        self._base = base_url.rstrip("/")
        self._transport = transport
        self._token = ""
        self._lock = threading.Lock()

    def _call(self, method: str, path: str, body: dict | None = None) -> dict[str, Any]:
        status, payload = self._transport(method, self._base + path, body, self._token)
        if not isinstance(payload, dict):
            raise NesError(f"NES 平台返回了无法识别的内容（HTTP {status}）。")
        message = str(payload.get("message") or f"HTTP {status}")
        if status == 401:
            raise NesAuthError(message)
        if status == 404:
            raise NesNotFoundError(message)
        if status >= 400 or str(payload.get("code")) != "0":
            raise NesError(f"NES 平台返回错误：{message}")
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    def _login(self) -> None:
        self._token = ""
        data = self._call("POST", "/admin/ota/login", {"username": self.username, "password": self.password})
        self._token = str(data.get("access_token") or "")
        if not self._token:
            raise NesError("NES 平台登录成功，但没有返回令牌。")

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """只读请求。令牌失效时重新登录一次。"""
        if params:
            path += "?" + urllib.parse.urlencode(params)
        with self._lock:
            fresh = not self._token
            if fresh:
                self._login()
            try:
                return self._call("GET", path)
            except NesAuthError:
                if fresh:
                    raise
                self._login()
                return self._call("GET", path)

    def list_devices(self) -> list[NesDevice]:
        """全部已入库设备，按 SN 排序。"""
        items = self.get("/admin/ota/devices").get("items")
        if not isinstance(items, list):
            raise NesError("NES 平台返回的设备列表格式不对。")
        return sorted((parse_device(item) for item in items if isinstance(item, dict)), key=lambda d: d.sn)
