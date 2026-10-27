"""产测平台 HTTP：SN 绑定与测试结果。

地址与路径来自最新产测包 ``auto_test3``（``config.py`` / ``sn_binding_window`` /
``result_windows``）。本机 ``config/auto_test.json`` 的 ``lab_base_urls`` 可覆盖。
"""

from __future__ import annotations

import json
from urllib import error, request

DEFAULT_LAB_BASE_URLS = (
    "http://192.168.1.21:8002",
    "http://113.105.108.239:18002",
)

SN_FIELDS = (
    ("machine_sn", "整机 SN"),
    ("screen_sn", "小屏 SN"),
    ("spindle_sn", "主轴 SN"),
    ("tool_magazine_sn", "刀库 SN"),
    ("probe_sn", "探针 SN"),
    ("remark", "备注"),
)

RESULT_MODULES = (
    "整机",
    "三轴模组",
    "刀库模组",
    "手轮模组",
    "电动虎钳",
    "打刀组件",
    "水箱组件",
)

RESULT_PROJECTS = (
    "整机固件版本检测",
    "核心板固件版本检测",
    "屏幕触屏操控测试",
    "急停测试",
    "状态指示灯检测",
    "灯带状态检测",
    "按钮检测",
    "主轴运行测试",
    "主轴探针测试",
    "主轴风道测试",
    "主轴摄像头测试",
    "主轴位移传感器测试",
    "主轴夹刀摩擦力测试",
    "主轴照明灯测试",
    "主轴喷雾测试",
    "排渣系统功能检测",
    "刀库灯带状态检测",
    "上电循环测试",
    "净化器风扇",
    "监控摄像头测试",
    "开门检测霍尔测试",
    "水位检测",
    "水箱开关门测试",
    "虎钳气密测试",
    "第四轴链路测试",
    "电动虎钳链路测试",
    "手轮链路测试",
    "整机老化测试",
    "激光器雕刻测试",
    "第四轴标准件切削精度测试",
    "对刀/开合盖组合测试",
    "刀库刀/开合盖组合测试",
    "RFID芯片读取测试",
    "刀库RFID芯片读取测试",
    "WiFi连接测试",
    "XYZ轴触发运行测试",
    "Z轴探针组件",
    "接口检测：USB/网线/C口/D口/FPC接口",
)


def lab_base_urls(config: dict | None = None) -> tuple[str, ...]:
    """优先用配置里的地址，否则用产测包里的两台服务器。"""
    raw = None if config is None else config.get("lab_base_urls")
    if isinstance(raw, str) and raw.strip():
        raw = [raw]
    if isinstance(raw, list):
        urls = tuple(str(item).strip().rstrip("/") for item in raw if str(item).strip())
        if urls:
            return urls
    return DEFAULT_LAB_BASE_URLS


def _unwrap_rows(payload) -> list[dict]:
    """把列表或包在 data/rows/items 里的记录收成 dict 列表。"""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("data", "rows", "items", "list", "result"):
            value = payload.get(key)
            if isinstance(value, list):
                return [row for row in value if isinstance(row, dict)]
            if isinstance(value, dict):
                return [value]
        if any(key in payload for key, _label in SN_FIELDS):
            return [payload]
    return []


def api_request(
    method: str,
    path: str,
    *,
    body: dict | None = None,
    params: dict | None = None,
    timeout: float = 8.0,
    bases: tuple[str, ...] | None = None,
) -> tuple[bool, object]:
    """依次请求产测平台。成功返回 ``(True, JSON)``，全部失败返回 ``(False, 说明)``。"""
    query = ""
    if params:
        from urllib.parse import urlencode

        query = "?" + urlencode({k: v for k, v in params.items() if v not in (None, "")})
    payload = None
    headers = {"Accept": "application/json"}
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    last = "没有可用的服务器地址"
    if bases is None:
        try:
            from config_loader import load_config

            bases = lab_base_urls(load_config())
        except Exception:
            bases = DEFAULT_LAB_BASE_URLS
    for base in bases:
        url = f"{base.rstrip('/')}{path}{query}"
        req = request.Request(url, data=payload, headers=headers, method=method.upper())
        try:
            with request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            last = f"HTTP {exc.code} {detail[:300]}"
            continue
        except error.URLError as exc:
            last = str(getattr(exc, "reason", exc))
            continue
        except OSError as exc:
            last = str(exc)
            continue
        if not raw.strip():
            return True, {}
        try:
            return True, json.loads(raw)
        except json.JSONDecodeError:
            return True, {"raw": raw}
    return False, last


def search_sn_bindings(machine_sn: str, *, bases: tuple[str, ...] | None = None) -> tuple[bool, object]:
    """按整机 SN 模糊查询当前绑定。"""
    sn = (machine_sn or "").strip()
    if not sn:
        return False, "请输入整机 SN"
    return api_request(
        "GET",
        "/sn-bindings/current",
        params={"machine_sn": sn},
        bases=bases,
    )


def sn_binding_history(machine_sn: str, *, bases: tuple[str, ...] | None = None) -> tuple[bool, object]:
    """读取某一整机 SN 的全部绑定历史。"""
    sn = (machine_sn or "").strip()
    if not sn:
        return False, "请输入整机 SN"
    return api_request(
        "GET",
        "/sn-bindings/history",
        params={"machine_sn": sn},
        bases=bases,
    )


def machine_sn_exists(machine_sn: str, *, bases: tuple[str, ...] | None = None) -> bool:
    """当前绑定里是否已有完全相同的整机 SN。"""
    ok, payload = search_sn_bindings(machine_sn, bases=bases)
    if not ok:
        return False
    wanted = (machine_sn or "").strip()
    for row in _unwrap_rows(payload):
        if str(row.get("machine_sn") or "").strip() == wanted:
            return True
    return False


def submit_sn_binding(fields: dict, *, bases: tuple[str, ...] | None = None) -> tuple[bool, str]:
    """提交整机及部件 SN。整机 SN 已存在则拒绝。"""
    body = {key: str(fields.get(key) or "").strip() for key, _label in SN_FIELDS}
    if not body["machine_sn"]:
        return False, "整机 SN 不能为空"
    if machine_sn_exists(body["machine_sn"], bases=bases):
        return False, "整机 SN 已存在，不能重复提交"
    ok, payload = api_request("POST", "/sn-bindings", body=body, bases=bases)
    if not ok:
        return False, f"保存失败 {payload}"
    return True, "保存成功"


def submit_test_result(fields: dict, *, bases: tuple[str, ...] | None = None) -> tuple[bool, str]:
    """提交一条产测结果到 ``/save.state``。"""
    body = {
        "sn": str(fields.get("sn") or "").strip(),
        "module": str(fields.get("module") or "").strip(),
        "project": str(fields.get("project") or "").strip(),
        "result": str(fields.get("result") or "").strip(),
        "remark": str(fields.get("remark") or "").strip(),
    }
    if not body["sn"]:
        return False, "sn不能为空"
    if not body["module"] or not body["project"] or not body["result"]:
        return False, "模组、项目、结果不能为空"
    ok, payload = api_request("POST", "/save.state", body=body, bases=bases)
    if not ok:
        return False, f"保存失败 {payload}"
    return True, "保存成功"


def rows_from_payload(payload) -> list[dict]:
    """给查询窗口用的记录列表。"""
    return _unwrap_rows(payload)
