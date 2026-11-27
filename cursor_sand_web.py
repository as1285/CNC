# -*- coding: utf-8 -*-
"""
Cursor 用量汇总 — 读取本机 Cursor 登录态，拉取使用量与金额并汇总展示。
accessToken 若是 cursor-safe-storage:v1 封装，会用本机 DPAPI 密钥解开后再当 JWT 用。
运行：python cursor_sand_web.py
"""

from __future__ import annotations

import base64
import ctypes
import gzip
import http.client
import json
import os
import socket
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from ctypes import wintypes
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_TITLE = "Cursor 用量汇总"
CURSOR_STATE_DB = os.path.join(
    os.environ.get("APPDATA", ""), "Cursor", "User", "globalStorage", "state.vscdb"
)
NET_TIMEOUT = 25
# 明细接口页大小上限 1000。同一条连接顺序翻页；并发会把后面的请求拖到几十秒。
USAGE_PAGE_SIZE = 1000
USAGE_PAGE_TIMEOUT = 45
USAGE_MAX_EVENTS = 50000
# 页面可选范围。默认当前订阅周期；当月 / 近 30 / 90 天会拉更长的明细。
USAGE_RANGES = {
    "cycle": "当前周期",
    "month": "当月",
    "30d": "近30天",
    "90d": "近90天",
}


def resolve_usage_since(preset: str, now: datetime | None = None) -> tuple[str, str, datetime | None]:
    """返回 (范围键, 展示名, 起始时刻)。当前周期的起止要等订阅接口，这里先返回空。"""
    now = now or datetime.now()
    key = preset if preset in USAGE_RANGES else "cycle"
    if key == "cycle":
        return key, USAGE_RANGES[key], None
    today = datetime(now.year, now.month, now.day)
    if key == "30d":
        since = today - timedelta(days=30)
    elif key == "90d":
        since = today - timedelta(days=90)
    else:
        since = datetime(now.year, now.month, 1)
    return key, USAGE_RANGES[key], since


def _event_timestamp_ms(event: dict) -> int | None:
    ts = event.get("timestamp")
    if ts is None:
        return None
    try:
        n = int(ts)
    except (TypeError, ValueError):
        try:
            return int(datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp() * 1000)
        except Exception:
            return None
    # 秒级时间戳兜底
    if n < 10_000_000_000:
        n *= 1000
    return n


def filter_events_since(events: list, since: datetime) -> list:
    """去掉起始时刻之前的数据。"""
    return filter_events_between(events, since, None)


def _parse_api_datetime(value) -> datetime | None:
    """把接口里的 ISO 或时间戳转成本机时区。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        n = float(value)
        if n > 10_000_000_000:
            n /= 1000.0
        return datetime.fromtimestamp(n).astimezone()
    text = str(value).strip()
    if text.isdigit():
        return _parse_api_datetime(int(text))
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        return None
    if dt.tzinfo is None:
        return dt.astimezone()
    return dt.astimezone()


def billing_cycle_window(sand: dict) -> tuple[datetime | None, datetime | None]:
    """订阅周期 [开始, 重置)。对应页面上的「周期开始 / 重置」。"""
    sand = sand or {}
    start = _parse_api_datetime(sand.get("currentPeriodStart"))
    end = _parse_api_datetime(sand.get("nextResetTimestampUtc") or sand.get("nextReset"))
    return start, end


def filter_events_between(events: list, start: datetime, end: datetime | None) -> list:
    """保留 [start, end) 内的明细。end 为空则不设上界。"""
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000) if end is not None else None
    kept = []
    for e in events:
        ms = _event_timestamp_ms(e)
        if ms is None or ms < start_ms:
            continue
        if end_ms is not None and ms >= end_ms:
            continue
        kept.append(e)
    return kept


def _local_stamp(dt: datetime) -> str:
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.strftime("%Y-%m-%d %H:%M:%S")

_logs: list[dict] = []
_logs_lock = threading.Lock()


def add_log(msg: str, level: str = "info", progress: dict | None = None) -> None:
    with _logs_lock:
        item = {
            "time": datetime.now().strftime("%H:%M:%S"),
            "msg": msg,
            "level": level,
        }
        if progress:
            item["progress"] = {
                "page": int(progress["page"]),
                "pages": int(progress["pages"]),
                "count": int(progress.get("count") or 0),
            }
        _logs.append(item)
        if len(_logs) > 200:
            _logs.pop(0)


def get_logs() -> list[dict]:
    with _logs_lock:
        return list(_logs)


def clear_logs() -> None:
    with _logs_lock:
        _logs.clear()


# 新版 Cursor 把 accessToken / refreshToken 封成 cursor-safe-storage:v1。
# 密文是 Chromium os_crypt 的 v10（AES-GCM），密钥在 Local State 里再用 DPAPI 保护。
_SAFE_STORAGE_PREFIX = "cursor-safe-storage:v1:"
_os_crypt_key_cache: bytes | None = None


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


class _BCRYPT_AUTH_INFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.ULONG),
        ("dwInfoVersion", wintypes.ULONG),
        ("pbNonce", ctypes.POINTER(ctypes.c_byte)),
        ("cbNonce", wintypes.ULONG),
        ("pbAuthData", ctypes.POINTER(ctypes.c_byte)),
        ("cbAuthData", wintypes.ULONG),
        ("pbTag", ctypes.POINTER(ctypes.c_byte)),
        ("cbTag", wintypes.ULONG),
        ("pbMacContext", ctypes.POINTER(ctypes.c_byte)),
        ("cbMacContext", wintypes.ULONG),
        ("cbAAD", wintypes.ULONG),
        ("cbData", ctypes.c_ulonglong),
        ("dwFlags", wintypes.ULONG),
    ]


def _dpapi_unprotect(data: bytes) -> bytes:
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
    blob_out = _DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
    ):
        raise OSError(ctypes.GetLastError(), "CryptUnprotectData 失败")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def _aes_gcm_decrypt(key: bytes, nonce: bytes, packed: bytes) -> bytes:
    """packed = ciphertext + 16 字节 GCM tag。nonce 走 AUTH_INFO，不走 pbIV。"""
    if len(packed) < 16:
        raise ValueError("密文过短")
    ciphertext, tag = packed[:-16], packed[-16:]
    bcrypt = ctypes.windll.bcrypt
    alg = ctypes.c_void_p()
    status = bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(alg), "AES", None, 0)
    if status != 0:
        raise OSError(f"BCryptOpenAlgorithmProvider {status & 0xFFFFFFFF:#x}")
    try:
        mode = ctypes.create_unicode_buffer("ChainingModeGCM")
        status = bcrypt.BCryptSetProperty(alg, "ChainingMode", mode, ctypes.sizeof(mode), 0)
        if status != 0:
            raise OSError(f"BCryptSetProperty {status & 0xFFFFFFFF:#x}")
        obj_len = wintypes.DWORD()
        cb = wintypes.DWORD()
        status = bcrypt.BCryptGetProperty(
            alg, "ObjectLength", ctypes.byref(obj_len), 4, ctypes.byref(cb), 0
        )
        if status != 0:
            raise OSError(f"BCryptGetProperty {status & 0xFFFFFFFF:#x}")
        key_obj = ctypes.create_string_buffer(obj_len.value)
        key_handle = ctypes.c_void_p()
        key_buf = ctypes.create_string_buffer(key, len(key))
        status = bcrypt.BCryptGenerateSymmetricKey(
            alg,
            ctypes.byref(key_handle),
            key_obj,
            obj_len.value,
            key_buf,
            len(key),
            0,
        )
        if status != 0:
            raise OSError(f"BCryptGenerateSymmetricKey {status & 0xFFFFFFFF:#x}")
        try:
            nonce_buf = ctypes.create_string_buffer(nonce, len(nonce))
            tag_buf = ctypes.create_string_buffer(tag, len(tag))
            info = _BCRYPT_AUTH_INFO()
            info.cbSize = ctypes.sizeof(_BCRYPT_AUTH_INFO)
            info.dwInfoVersion = 1
            info.pbNonce = ctypes.cast(nonce_buf, ctypes.POINTER(ctypes.c_byte))
            info.cbNonce = len(nonce)
            info.pbTag = ctypes.cast(tag_buf, ctypes.POINTER(ctypes.c_byte))
            info.cbTag = len(tag)
            ct_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
            out = ctypes.create_string_buffer(len(ciphertext))
            result = wintypes.DWORD()
            status = bcrypt.BCryptDecrypt(
                key_handle,
                ct_buf,
                len(ciphertext),
                ctypes.byref(info),
                None,
                0,
                out,
                len(ciphertext),
                ctypes.byref(result),
                0,
            )
            if status != 0:
                raise OSError(f"BCryptDecrypt {status & 0xFFFFFFFF:#x}")
            return out.raw[: result.value]
        finally:
            bcrypt.BCryptDestroyKey(key_handle)
    finally:
        bcrypt.BCryptCloseAlgorithmProvider(alg, 0)


def _cursor_os_crypt_key() -> bytes:
    global _os_crypt_key_cache
    if _os_crypt_key_cache is not None:
        return _os_crypt_key_cache
    path = os.path.join(os.environ.get("APPDATA", ""), "Cursor", "Local State")
    if not os.path.isfile(path):
        raise ValueError("未找到 Cursor\\Local State")
    with open(path, encoding="utf-8") as f:
        state = json.load(f)
    raw_b64 = ((state.get("os_crypt") or {}).get("encrypted_key")) or ""
    if not raw_b64:
        raise ValueError("Local State 里没有 os_crypt.encrypted_key")
    raw = base64.b64decode(raw_b64)
    if raw.startswith(b"DPAPI"):
        raw = raw[5:]
    key = _dpapi_unprotect(raw)
    if len(key) != 32:
        raise ValueError("os_crypt 密钥长度异常")
    _os_crypt_key_cache = key
    return key


def unwrap_cursor_secret(value: str) -> str:
    """明文 JWT 原样返回；safeStorage 封装则解成 JWT。"""
    if not value.startswith(_SAFE_STORAGE_PREFIX):
        return value
    blob = base64.b64decode(value[len(_SAFE_STORAGE_PREFIX) :])
    if blob.startswith(b"v10"):
        plain = _aes_gcm_decrypt(_cursor_os_crypt_key(), blob[3:15], blob[15:])
        return plain.decode("utf-8")
    if blob.startswith(b"v20"):
        raise ValueError("登录态使用了 v20 应用绑定加密，当前工具无法解开")
    return _dpapi_unprotect(blob).decode("utf-8")


def read_cursor_auth() -> dict:
    info: dict = {}
    if not os.path.exists(CURSOR_STATE_DB):
        info["_error"] = f"未找到 Cursor 状态库：{CURSOR_STATE_DB}"
        return info
    try:
        uri = "file:" + urllib.parse.quote(CURSOR_STATE_DB) + "?mode=ro&immutable=1"
        con = sqlite3.connect(uri, uri=True)
        try:
            for k, v in con.execute(
                "SELECT key,value FROM ItemTable WHERE key LIKE 'cursorAuth/%'"
            ):
                sv = (
                    v.decode("utf-8", "replace")
                    if isinstance(v, (bytes, bytearray))
                    else str(v)
                )
                name = k.split("/", 1)[1]
                if sv.startswith(_SAFE_STORAGE_PREFIX):
                    try:
                        sv = unwrap_cursor_secret(sv)
                    except Exception as e:
                        if name == "accessToken":
                            detail = str(e).strip() or type(e).__name__
                            info["_error"] = f"accessToken 解密失败：{detail}"
                        continue
                info[name] = sv
        finally:
            con.close()
    except Exception as e:
        info["_error"] = repr(e)
    return info


def _jwt_sub(token: str):
    try:
        seg = token.split(".")[1]
        seg += "=" * (-len(seg) % 4)
        return json.loads(base64.urlsafe_b64decode(seg)).get("sub")
    except Exception:
        return None


def _api(url: str, cookie: str, method: str = "GET", body=None, timeout: int = NET_TIMEOUT):
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
        "Origin": "https://cursor.com",
        "Referer": "https://cursor.com/dashboard",
        "Cookie": "WorkosCursorSessionToken=" + cookie,
    }
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            detail = ""
        return e.code, {"_httperror": detail}


def _cents_to_usd(cents) -> float:
    try:
        return float(cents or 0) / 100.0
    except (TypeError, ValueError):
        return 0.0


def _fmt_usd(cents_or_dollars, *, is_cents: bool = True) -> str:
    v = _cents_to_usd(cents_or_dollars) if is_cents else float(cents_or_dollars or 0)
    return f"${v:,.2f}"


def _as_float(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _fmt_tokens(count: float) -> str:
    """和官网一样，过万用「万」，过亿用「亿」。"""
    n = int(count or 0)
    if n >= 100_000_000:
        text = f"{n / 100_000_000:.2f}".rstrip("0").rstrip(".")
        return text + "亿"
    if n < 10000:
        return f"{n:,}"
    text = f"{n / 10000.0:.1f}"
    if text.endswith(".0"):
        text = text[:-2]
    return text + "万"


def _fmt_pct(value: float) -> str:
    return f"{value:.1f}%"


def estimate_cap(spent_cents: float, percent) -> dict:
    """总额度 = 已用金额 / 已用比例。用满时只能知道下限，没有占比时推不出。"""
    spent_usd = _fmt_usd(spent_cents)
    if percent is None or percent == "":
        return {
            "spent_usd": spent_usd,
            "percent": None,
            "percent_text": "",
            "cap_usd": "",
            "kind": "unknown",
        }
    pct = _as_float(percent)
    if 0 < pct < 100:
        kind = "estimated"
        cap_usd = _fmt_usd(float(spent_cents) * 100.0 / pct)
    elif pct >= 100:
        kind = "at_least"
        cap_usd = spent_usd
    else:
        kind = "unknown"
        cap_usd = ""
    return {
        "spent_usd": spent_usd,
        "percent": pct,
        "percent_text": _fmt_pct(pct),
        "cap_usd": cap_usd,
        "kind": kind,
    }


def _cycle_date(iso: str) -> str:
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
    except Exception:
        return str(iso)[:10]


def build_included_quota(summary: dict, aggregated: dict) -> dict:
    """账单周期内的套餐额度：Cursor 模型池、其他模型池、按量。

    行上的百分比 = 该模型金额 / 本池金额 × 本池已用百分比，和官网 Usage 表一致。
    """
    summary = summary or {}
    individual = summary.get("individualUsage") or {}
    plan = individual.get("plan") or {}
    on_demand = individual.get("onDemand") or {}
    auto_pct = _as_float(plan.get("autoPercentUsed"))
    api_pct = _as_float(plan.get("apiPercentUsed"))

    def pack(tier: int, pool_pct: float, *, non_bot_basis: bool = False) -> dict:
        items = []
        for raw in (aggregated or {}).get("aggregations") or []:
            if not isinstance(raw, dict) or int(raw.get("tier") or 0) != tier:
                continue
            tok = sum(
                _as_float(raw.get(key))
                for key in ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens")
            )
            items.append(
                {
                    "model": raw.get("modelIntent") or "unknown",
                    "tokens": int(tok),
                    "cents": _as_float(raw.get("totalCents")),
                }
            )
        pool_cents = sum(item["cents"] for item in items)
        pool_tokens = sum(item["tokens"] for item in items)
        if non_bot_basis:
            basis_cents = sum(item["cents"] for item in items if not _is_bot_model(item["model"]))
            basis_pct = pool_pct
            basis_label = "非 BOT"
        else:
            basis_cents = pool_cents
            basis_pct = pool_pct
            basis_label = ""
        # 总额度 = 非 BOT（或本池）已用金额 / 对应占比。用满时只能知道下限。
        if 0 < basis_pct < 100:
            cap_usd = _fmt_usd(basis_cents * 100.0 / basis_pct)
        else:
            cap_usd = ""
        items.sort(key=lambda item: (-item["cents"], item["model"]))
        models = []
        for item in items:
            pct = (item["cents"] / pool_cents * pool_pct) if pool_cents else 0.0
            models.append(
                {
                    "model": item["model"],
                    "tokens_text": _fmt_tokens(item["tokens"]),
                    "percent_text": _fmt_pct(pct),
                }
            )
        return {
            "percent_text": _fmt_pct(pool_pct),
            "percent": pool_pct,
            "tokens_text": _fmt_tokens(pool_tokens),
            "spent_usd": _fmt_usd(pool_cents),
            "basis_label": basis_label,
            "basis_spent_usd": _fmt_usd(basis_cents),
            "basis_percent": basis_pct,
            "basis_percent_text": _fmt_pct(basis_pct),
            "cap_usd": cap_usd,
            "models": models,
        }

    used_cents = _as_float(on_demand.get("used"))
    return {
        "cycle_start": _cycle_date(summary.get("billingCycleStart") or ""),
        "cycle_end": _cycle_date(summary.get("billingCycleEnd") or ""),
        "cursor_models": pack(2, auto_pct, non_bot_basis=True),
        "other_models": pack(1, api_pct),
        "on_demand": {
            "enabled": bool(on_demand.get("enabled")),
            "used_usd": _fmt_usd(used_cents),
        },
    }


def _kind_raw(kind: str) -> str:
    return (kind or "").replace("USAGE_EVENT_KIND_", "").upper()


def _kind_label(kind: str) -> str:
    k = _kind_raw(kind)
    mapping = {
        "USAGE_BASED": "按量计费",
        "INCLUDED": "套餐内置池",
        "INCLUDED_IN_ULTRA": "Ultra 内置池",
        "INCLUDED_IN_PRO": "Pro 内置池",
        "INCLUDED_IN_PRO_PLUS": "Pro+ 内置池",
        "ERRORED": "失败",
        "ERRORED_NOT_CHARGED": "失败未计费",
        "ABORTED": "中止",
        "ABORTED_NOT_CHARGED": "中止未计费",
        "CUSTOM": "自定义",
    }
    return mapping.get(k, k or "未知")


def _model_parts(model: str) -> list[str]:
    """按非字母数字切开，cursor-grok-4.5-high-fast → cursor, grok, 4, 5, high, fast。"""
    parts: list[str] = []
    token: list[str] = []
    for ch in (model or "").strip().lower():
        if ch.isalnum():
            token.append(ch)
        elif token:
            parts.append("".join(token))
            token = []
    if token:
        parts.append("".join(token))
    return parts


def _is_builtin_pool_model(model: str) -> bool:
    """内置池认 default / grok / composer / auto，以及 cursor-grok-4.5-high/low-fast。"""
    m = (model or "").strip().lower()
    if not m:
        return False
    if m in {"default", "auto", "composer", "grok"}:
        return True
    if m.startswith(("composer", "grok", "default", "auto", "cursor-grok")):
        return True
    return "grok" in _model_parts(m)


def _is_bot_model(model: str) -> bool:
    """模型名按分隔符切开后含独立的 bot，如 grok-bot-default。"""
    return "bot" in _model_parts(model)


def _event_bucket(event: dict) -> str:
    """pool=非 BOT 内置路由；bot=模型名含 bot；advanced=其余计费模型；other=未计费杂项。"""
    kind = _kind_raw(event.get("kind") or "")
    model = (event.get("model") or "").strip()
    if "NOT_CHARGED" in kind or kind in ("ERRORED", "ABORTED"):
        return "other"
    if _is_bot_model(model):
        return "bot"
    if _is_builtin_pool_model(model):
        return "pool"
    return "advanced"


def _summarize_events(events: list) -> dict:
    by_model: dict[str, dict] = defaultdict(lambda: {"count": 0, "cost_cents": 0})
    by_kind: dict[str, dict] = defaultdict(lambda: {"count": 0, "cost_cents": 0})
    details = []
    cost_cents = 0
    for e in events:
        model = (e.get("model") or "unknown").strip() or "unknown"
        kind = _kind_label(e.get("kind") or "")
        cents = _as_float(e.get("chargedCents"))
        cost_cents += cents
        by_model[model]["count"] += 1
        by_model[model]["cost_cents"] += cents
        by_kind[kind]["count"] += 1
        by_kind[kind]["cost_cents"] += cents
        details.append(
            {
                "time": e.get("timestamp"),
                "model": model,
                "kind": kind,
                "cost_cents": cents,
                "cost_usd": _fmt_usd(cents),
                "bucket": _event_bucket(e),
            }
        )
    model_rows = sorted(
        (
            {
                "model": m,
                "count": d["count"],
                "cost_cents": d["cost_cents"],
                "cost_usd": _fmt_usd(d["cost_cents"]),
            }
            for m, d in by_model.items()
        ),
        key=lambda x: (-x["cost_cents"], -x["count"], x["model"]),
    )
    kind_rows = sorted(
        (
            {
                "kind": k,
                "count": d["count"],
                "cost_cents": d["cost_cents"],
                "cost_usd": _fmt_usd(d["cost_cents"]),
            }
            for k, d in by_kind.items()
        ),
        key=lambda x: (-x["cost_cents"], -x["count"], x["kind"]),
    )
    return {
        "event_count": len(events),
        "cost_cents": cost_cents,
        "cost_usd": _fmt_usd(cost_cents),
        "by_model": model_rows,
        "by_kind": kind_rows,
        "details": details,
    }


def _bot_quota(bot: dict, percent) -> dict:
    """Grok Bot 计划只给已用比例。总额度 = 本周期 BOT 已用金额 / 该比例。"""
    quota = estimate_cap((bot or {}).get("cost_cents") or 0, percent)
    if not (bot or {}).get("event_count") or _as_float((bot or {}).get("cost_cents")) <= 0:
        quota["kind"] = "unknown"
        quota["cap_usd"] = ""
    return quota


def summarize_usage(
    raw: dict,
    since: datetime,
    range_key: str = "cycle",
    range_label: str = "当前周期",
    until: datetime | None = None,
    bot_start: datetime | None = None,
    bot_end: datetime | None = None,
    bot_cycle_direct: bool = False,
) -> dict:
    """拆成：非 BOT 内置池 / BOT / 高级模型额度。

    明细已按 startDate/endDate 向接口要过。选更长范围时，BOT 仍只留当前订阅周期。
    """
    agg = raw.get("aggregated") or {}
    flt = raw.get("filtered") or {}
    sand = raw.get("sand") or {}
    raw_events = list(flt.get("usageEventsDisplay") or [])
    events = filter_events_between(raw_events, since, until)
    dropped = len(raw_events) - len(events)
    since_text = _local_stamp(since)
    if dropped:
        add_log(f"已去掉请求范围外的明细 {dropped} 条，保留 {len(events)} 条")

    pool_events = [e for e in events if _event_bucket(e) == "pool"]
    advanced_events = [e for e in events if _event_bucket(e) == "advanced"]
    other_events = [e for e in events if _event_bucket(e) == "other"]
    if bot_start is not None and not bot_cycle_direct:
        window = filter_events_between(events, bot_start, bot_end)
        outside = len(events) - len(window)
        if outside:
            add_log(f"BOT 只保留当前周期，去掉周期外 {outside} 条")
        bot_events = [e for e in window if _event_bucket(e) == "bot"]
    else:
        bot_events = [e for e in events if _event_bucket(e) == "bot"]

    pool = _summarize_events(pool_events)
    bot = _summarize_events(bot_events)
    advanced = _summarize_events(advanced_events)
    other = _summarize_events(other_events)

    # 过滤后的按量/高级金额；接口全周期 totalCostCents 仅作参考字段
    billed_cents = advanced["cost_cents"]
    api_period_billed = agg.get("totalCostCents")

    period = {
        "start": sand.get("currentPeriodStart") or agg.get("periodStart") or "",
        "reset": sand.get("nextResetTimestampUtc") or sand.get("nextReset") or "",
        "usage_percent": sand.get("usagePercent"),
        "sand_used": sand.get("used") or sand.get("sandUsed"),
        "sand_limit": sand.get("limit") or sand.get("sandLimit"),
    }

    return {
        "email": raw.get("email") or "",
        "membership": raw.get("membership") or "",
        "subscription": raw.get("subscription") or "",
        "user_id": raw.get("user_id"),
        "event_count": len(events),
        "fetched_events": len(events),
        "raw_fetched_events": len(raw_events),
        "dropped_before_cutoff": dropped,
        "range": range_key,
        "range_label": range_label,
        "data_since": since_text,
        "data_until": _local_stamp(until) if until is not None else "",
        "billed_cost_cents": int(round(billed_cents or 0)),
        "bot_quota": _bot_quota(bot, period.get("usage_percent")),
        "billed_cost_usd": _fmt_usd(billed_cents),
        "api_period_billed_usd": _fmt_usd(api_period_billed) if api_period_billed is not None else "",
        "period": period,
        "bot_cycle_direct": bot_cycle_direct,
        "pool": pool,
        "bot": bot,
        "advanced": advanced,
        "other": other,
        "errors": {
            k: raw[k]
            for k in ("me_error", "agg_error", "flt_error", "sand_error", "summary_error")
            if raw.get(k)
        },
    }


def _plan_usage_pages(
    total: int,
    first_len: int,
    requested_page_size: int,
    max_events: int = USAGE_MAX_EVENTS,
) -> tuple[int, int]:
    """返回 (实际页大小, 页数)。页数为 0 表示没有明细。

    服务端若把 pageSize 截短，首页条数会小于请求值且总数更大，后面的页必须沿用这个大小。
    """
    if first_len <= 0:
        return requested_page_size, 0
    effective = requested_page_size
    if first_len < requested_page_size and total > first_len:
        effective = first_len
    if total <= first_len:
        return effective, 1
    pages = (total + effective - 1) // effective
    max_pages = max(1, max_events // max(effective, 1))
    return effective, min(pages, max_pages)


def _usage_page_body(page: int, page_size: int, since_ms: int, until_ms: int) -> dict:
    return {
        "teamId": 0,
        "page": page,
        "pageSize": page_size,
        "startDate": str(since_ms),
        "endDate": str(until_ms),
    }


def _open_usage_conn() -> http.client.HTTPSConnection:
    return http.client.HTTPSConnection("cursor.com", timeout=USAGE_PAGE_TIMEOUT)


def _post_usage_page(
    conn: http.client.HTTPSConnection,
    cookie: str,
    page: int,
    page_size: int,
    since_ms: int,
    until_ms: int,
) -> tuple[int, dict]:
    payload = json.dumps(_usage_page_body(page, page_size, since_ms, until_ms)).encode("utf-8")
    conn.request(
        "POST",
        "/api/dashboard/get-filtered-usage-events",
        body=payload,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "Content-Type": "application/json",
            "Origin": "https://cursor.com",
            "Referer": "https://cursor.com/dashboard",
            "Cookie": "WorkosCursorSessionToken=" + cookie,
            "Connection": "keep-alive",
        },
    )
    resp = conn.getresponse()
    raw = resp.read()
    if (resp.getheader("Content-Encoding") or "").lower() == "gzip":
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8", "replace")
    if resp.status != 200:
        return resp.status, {"_httperror": text[:300]}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return resp.status, {"_httperror": text[:300]}
    if not isinstance(data, dict):
        return resp.status, {"_httperror": "响应不是对象"}
    return resp.status, data


def _event_head(event: dict) -> tuple:
    return (
        str(event.get("timestamp")),
        str(event.get("model")),
        str(event.get("chargedCents")),
        str(event.get("kind")),
    )


def _fetch_filtered_usage_events(
    cookie: str,
    since: datetime,
    label: str = "用量",
    until: datetime | None = None,
) -> tuple[list, int | None, str]:
    """按 startDate/endDate 拉明细。复用一条连接顺序翻页。"""
    page_size = USAGE_PAGE_SIZE
    if since.tzinfo is None:
        since = since.astimezone()
    if until is None:
        until = datetime.now().astimezone()
    elif until.tzinfo is None:
        until = until.astimezone()
    since_ms = int(since.timestamp() * 1000)
    until_ms = int(until.timestamp() * 1000)
    since_text = _local_stamp(since)
    until_text = _local_stamp(until)
    add_log(f"正在拉取{label}：{since_text} 至 {until_text}")
    conn = _open_usage_conn()

    def load(page: int, size: int) -> tuple[int, dict]:
        nonlocal conn
        last_status = 0
        last_body: dict = {}
        for attempt in range(2):
            try:
                return _post_usage_page(conn, cookie, page, size, since_ms, until_ms)
            except Exception as e:
                last_status = 0
                last_body = {"_httperror": repr(e)}
                try:
                    conn.close()
                except Exception:
                    pass
                conn = _open_usage_conn()
                if attempt == 0:
                    time.sleep(0.4)
        return last_status, last_body

    try:
        status, body = load(1, page_size)
        if status != 200:
            detail = body.get("_httperror", "")
            return [], None, f"HTTP {status} {detail}".strip()
        total = int(body.get("totalUsageEventsCount") or 0)
        first = list(body.get("usageEventsDisplay") or [])
        needed_size, pages = _plan_usage_pages(total, len(first), page_size)
        cap_error = ""
        if total <= 0 and len(first) >= page_size:
            cap_error = "接口未返回总条数，仅保留首页"
        elif pages and total > pages * needed_size:
            cap_error = f"明细超过 {USAGE_MAX_EVENTS} 条上限，已拉取前 {pages * needed_size} 条"
        if pages == 0:
            add_log("用量明细为空")
            return [], total, ""
        add_log(
            f"{label} {since_text} 至 {until_text} 共 {total or len(first)} 条，"
            f"每页 {needed_size} 条，共 {pages} 页"
        )
        batches: dict[int, list | None] = {1: first}
        add_log(
            f"{label} 明细进度 1/{pages} 页，本页 {len(first)} 条",
            progress={"page": 1, "pages": pages, "count": len(first)},
        )
        for page in range(2, pages + 1):
            st, pg = load(page, needed_size)
            if st == 200:
                batches[page] = list(pg.get("usageEventsDisplay") or [])
                add_log(
                    f"{label} 明细进度 {page}/{pages} 页，本页 {len(batches[page])} 条",
                    progress={"page": page, "pages": pages, "count": len(batches[page])},
                )
            else:
                batches[page] = None
                detail = pg.get("_httperror", "") if isinstance(pg, dict) else ""
                add_log(f"第 {page} 页失败 HTTP {st} {detail}".strip(), "error")

        head = _event_head(first[0]) if first else None
        all_events: list = []
        missing: list[int] = []
        overlap = False
        for p in range(1, pages + 1):
            batch = batches.get(p) if p in batches else None
            if batch is None:
                missing.append(p)
                continue
            if p > 1 and batch and head is not None and _event_head(batch[0]) == head:
                overlap = True
                break
            all_events.extend(batch)

        error = ""
        if missing:
            error = f"第 {', '.join(str(p) for p in missing)} 页失败，已保留 {len(all_events)} 条"
        elif overlap:
            error = "分页结果与首页重复，已停止以免金额算重"
        elif cap_error:
            error = cap_error
        return all_events, total, error
    finally:
        try:
            conn.close()
        except Exception:
            pass


def fetch_account_usage(
    auth: dict,
    since: datetime | None,
    range_key: str = "cycle",
    range_label: str = "当前周期",
) -> dict:
    if auth.get("_error"):
        return {"ok": False, "error": auth["_error"]}
    tok = auth.get("accessToken")
    if not tok:
        return {"ok": False, "error": "未找到 Cursor 登录 token，请先在 Cursor 客户端登录账号"}
    sub = _jwt_sub(tok)
    if not sub:
        return {"ok": False, "error": "accessToken 解析失败"}
    cookie = sub + "%3A%3A" + tok

    raw: dict = {
        "ok": True,
        "email": auth.get("cachedEmail", ""),
        "membership": auth.get("stripeMembershipType", ""),
        "subscription": auth.get("stripeSubscriptionStatus", ""),
    }
    def _safe_api(url: str, method: str = "GET", body=None):
        try:
            return _api(url, cookie, method, body)
        except Exception as e:
            return 0, {"_httperror": repr(e)}

    with ThreadPoolExecutor(max_workers=4) as pool:
        fut_me = pool.submit(_safe_api, "https://cursor.com/api/auth/me")
        fut_agg = pool.submit(
            _safe_api,
            "https://cursor.com/api/dashboard/get-aggregated-usage-events",
            "POST",
            {"teamId": 0},
        )
        fut_sand = pool.submit(
            _safe_api,
            "https://cursor.com/api/dashboard/get-sand-usage-status",
            "POST",
            {},
        )
        fut_sum = pool.submit(_safe_api, "https://cursor.com/api/usage-summary")
        s_sand, sand = fut_sand.result()
        sand_ok = s_sand == 200 and isinstance(sand, dict)
        cycle_start, cycle_end = billing_cycle_window(sand if sand_ok else {})
        now = datetime.now().astimezone()
        bot_cycle_direct = False
        if range_key == "cycle" and cycle_start is not None:
            since = cycle_start
            until = cycle_end or now
            bot_cycle_direct = True
            add_log(f"按当前周期传 startDate/endDate：{_local_stamp(since)} 至 {_local_stamp(until)}")
        elif range_key == "cycle":
            since = datetime(now.year, now.month, 1).astimezone()
            until = now
            range_key, range_label = "month", USAGE_RANGES["month"]
            add_log("未读到订阅周期，改为拉取当月", "error")
        else:
            if since is None:
                since = datetime(now.year, now.month, 1)
            if since.tzinfo is None:
                since = since.astimezone()
            until = now
            if cycle_start is None:
                add_log("未读到订阅周期，BOT 与所选范围相同", "error")
        try:
            events, total, flt_error = _fetch_filtered_usage_events(
                cookie, since, range_label, until
            )
        except Exception as e:
            events, total, flt_error = [], None, repr(e)
        s, me = fut_me.result()
        s_agg, agg = fut_agg.result()
        s_sum, usage_summary = fut_sum.result()

    if s == 200 and isinstance(me, dict) and me.get("email"):
        raw["email"] = me.get("email", raw["email"])
        raw["user_id"] = me.get("id")
    elif s == 0 and isinstance(me, dict) and me.get("_httperror"):
        raw["me_error"] = me["_httperror"]

    raw["aggregated"] = agg if s_agg == 200 and isinstance(agg, dict) else {}
    if s_agg != 200:
        detail = agg.get("_httperror", "") if isinstance(agg, dict) else ""
        raw["agg_error"] = (detail or f"HTTP {s_agg}").strip()

    raw["sand"] = sand if s_sand == 200 and isinstance(sand, dict) else {}
    if s_sand == 0 and isinstance(sand, dict) and sand.get("_httperror"):
        raw["sand_error"] = sand["_httperror"]
    elif s_sand != 200:
        raw["sand_error"] = f"HTTP {s_sand}"

    raw["usage_summary"] = usage_summary if s_sum == 200 and isinstance(usage_summary, dict) else {}
    if s_sum != 200:
        detail = usage_summary.get("_httperror", "") if isinstance(usage_summary, dict) else ""
        raw["summary_error"] = (detail or f"HTTP {s_sum}").strip()

    raw["filtered"] = {
        "usageEventsDisplay": events,
        "totalUsageEventsCount": total if total is not None else len(events),
    }
    if flt_error:
        raw["flt_error"] = flt_error

    summary = summarize_usage(
        raw,
        since,
        range_key,
        range_label,
        until=until,
        bot_start=cycle_start,
        bot_end=cycle_end,
        bot_cycle_direct=bot_cycle_direct,
    )
    summary["quota"] = build_included_quota(raw.get("usage_summary") or {}, raw.get("aggregated") or {})
    summary["ok"] = True
    return summary


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Cursor 用量汇总</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
:root {
  --bg0: #e8f1f0;
  --bg1: #f3f6f8;
  --ink: #14201e;
  --ink2: #3d4f4b;
  --muted: #6b7c78;
  --line: #d5e0dd;
  --card: rgba(255,255,255,.82);
  --card-solid: #ffffff;
  --accent: #0f766e;
  --accent-2: #0d9488;
  --accent-soft: #ccfbf1;
  --money: #0b5f58;
  --warn: #b45309;
  --danger: #c2410c;
  --radius: 14px;
  --shadow: 0 10px 30px rgba(20, 40, 36, .06);
  --font: "Plus Jakarta Sans", "Segoe UI", sans-serif;
  --mono: "IBM Plex Mono", Consolas, monospace;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: var(--font);
  color: var(--ink);
  min-height: 100vh;
  background:
    radial-gradient(1200px 520px at 8% -10%, #b8e4d8 0%, transparent 55%),
    radial-gradient(900px 480px at 100% 0%, #cde4f2 0%, transparent 50%),
    linear-gradient(180deg, var(--bg0), var(--bg1) 40%, #eef2f4);
}
.wrap { max-width: 1160px; margin: 0 auto; padding: 28px 20px 64px; }

.topbar {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 18px;
  margin-bottom: 18px; animation: rise .45s ease both;
}
.brand-mark {
  width: 42px; height: 42px; border-radius: 12px; flex: 0 0 auto;
  background: linear-gradient(145deg, #14b8a6, #0f766e);
  box-shadow: 0 8px 18px rgba(15,118,110,.28);
  display: grid; place-items: center; color: #fff; font-weight: 800; font-size: 15px;
  letter-spacing: -.02em;
}
.brand { display: flex; gap: 14px; align-items: center; min-width: 0; }
.brand h1 { font-size: 26px; font-weight: 800; letter-spacing: -.03em; line-height: 1.15; }
.sub { color: var(--muted); font-size: 13px; margin-top: 5px; line-height: 1.45; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.range {
  display: inline-flex; gap: 2px; padding: 3px;
  background: rgba(255,255,255,.75); border: 1px solid var(--line); border-radius: 10px;
}
.range-btn {
  border: none; background: transparent; color: var(--ink2);
  border-radius: 8px; padding: 7px 12px; font-size: 13px; cursor: pointer;
  font-weight: 700; font-family: inherit;
}
.range-btn:hover { background: #fff; color: var(--ink); }
.range-btn.active { background: var(--accent-soft); color: var(--accent); }
.range-btn:disabled { opacity: .55; cursor: not-allowed; }

.btn {
  border: none; border-radius: 10px; padding: 10px 16px; font-size: 13px;
  cursor: pointer; background: linear-gradient(180deg, #129687, var(--accent));
  color: #fff; font-weight: 700; font-family: inherit;
  box-shadow: 0 6px 14px rgba(15,118,110,.22);
  transition: transform .15s ease, box-shadow .15s ease, filter .15s ease;
}
.btn:hover { filter: brightness(1.04); transform: translateY(-1px); }
.btn:active { transform: translateY(0); }
.btn:disabled { opacity: .55; cursor: not-allowed; transform: none; filter: none; box-shadow: none; }
.btn-ghost {
  background: rgba(255,255,255,.75); color: var(--ink2);
  border: 1px solid var(--line); box-shadow: none; font-weight: 600;
}
.btn-ghost:hover { background: #fff; filter: none; }

.status-bar {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  padding: 12px 14px; margin-bottom: 14px;
  background: rgba(255,255,255,.7); border: 1px solid var(--line);
  border-radius: 12px; backdrop-filter: blur(8px);
  color: var(--ink2); font-size: 12.5px; line-height: 1.55;
  animation: rise .5s ease .04s both;
}
.status-dot {
  width: 8px; height: 8px; border-radius: 50%; background: #94a3b8; flex: 0 0 auto;
  box-shadow: 0 0 0 4px rgba(148,163,184,.18);
}
.status-bar.ready .status-dot { background: var(--accent-2); box-shadow: 0 0 0 4px rgba(13,148,136,.16); }
.status-body { flex: 1 1 280px; min-width: 0; }
.status-line { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
#account-meta { min-width: 0; }
.fetch-pct {
  flex: 0 0 auto; font-family: var(--mono); font-weight: 600; font-size: 12.5px;
  color: var(--accent); font-variant-numeric: tabular-nums; letter-spacing: -.02em;
  background: var(--accent-soft); border-radius: 999px; padding: 2px 9px; line-height: 1.45;
}
.fetch-pct[hidden] { display: none; }
.fetch-track { margin-top: 8px; height: 8px; }
.fetch-track[hidden] { display: none; }
.fetch-track .bar-fill { position: relative; overflow: hidden; }
.fetch-track .bar-fill::after {
  content: ""; position: absolute; inset: 0;
  background: linear-gradient(90deg, transparent, rgba(255,255,255,.5), transparent);
  transform: translateX(-120%);
}
.fetch-track:not(.indeterminate) .bar-fill::after { animation: fetch-sheen 1.5s ease-in-out infinite; }
.fetch-track.indeterminate .bar-fill {
  width: 100%;
  background-image: linear-gradient(90deg, #d7ebe6 0%, #5eead4 42%, #0f766e 50%, #5eead4 58%, #d7ebe6 100%);
  background-size: 220% 100%;
  animation: fetch-indet 1.15s linear infinite;
}
.fetch-track.indeterminate .bar-fill::after { animation: none; opacity: 0; }
.status-bar.loading .status-dot {
  background: var(--accent-2); box-shadow: 0 0 0 4px rgba(13,148,136,.16);
  animation: fetch-pulse 1.2s ease-in-out infinite;
}
@keyframes fetch-indet {
  0% { background-position: 100% 0; }
  100% { background-position: -120% 0; }
}
@keyframes fetch-sheen {
  0% { transform: translateX(-130%); }
  100% { transform: translateX(220%); }
}
@keyframes fetch-pulse {
  0%, 100% { transform: scale(1); opacity: 1; }
  50% { transform: scale(.82); opacity: .65; }
}
.err {
  display: none; margin: 0 0 14px; padding: 12px 14px; border-radius: 12px;
  background: #fff7ed; border: 1px solid #fdba74; color: var(--danger);
  font-size: 13px; white-space: pre-wrap; line-height: 1.5;
}
.err:not(:empty) { display: block; }

.tabs {
  display: inline-flex; gap: 4px; padding: 4px; margin-bottom: 16px;
  background: rgba(255,255,255,.65); border: 1px solid var(--line);
  border-radius: 12px; backdrop-filter: blur(8px);
  animation: rise .55s ease .08s both;
}
.tab {
  border: none; background: transparent; color: var(--muted);
  border-radius: 9px; padding: 9px 16px; font-size: 13px; cursor: pointer;
  font-weight: 700; font-family: inherit; transition: background .15s, color .15s;
}
.tab:hover { color: var(--ink); background: rgba(255,255,255,.7); }
.tab.active { background: var(--card-solid); color: var(--accent); box-shadow: 0 2px 8px rgba(20,40,36,.08); }

.page { display: none; }
.page.active { display: block; animation: rise .35s ease both; }

.stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 14px; }
.stats.cols2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.stat {
  position: relative; overflow: hidden;
  background: var(--card); border: 1px solid var(--line); border-radius: var(--radius);
  padding: 16px 16px 14px; box-shadow: var(--shadow); backdrop-filter: blur(10px);
}
.stat::before {
  content: ""; position: absolute; left: 0; top: 14px; bottom: 14px; width: 3px;
  border-radius: 99px; background: linear-gradient(180deg, #2dd4bf, var(--accent));
}
.stat .label { font-size: 12px; color: var(--muted); margin-bottom: 8px; font-weight: 600; }
.stat .value {
  font-size: 24px; font-weight: 800; letter-spacing: -.03em;
  word-break: break-all; font-variant-numeric: tabular-nums;
}
.stat .value.money { color: var(--money); font-family: var(--mono); font-size: 22px; font-weight: 600; }
.stat .value.sm { font-size: 18px; font-weight: 700; text-transform: lowercase; }

.grid2 { display: grid; grid-template-columns: 1.35fr .9fr; gap: 12px; margin-bottom: 14px; }
.card {
  background: var(--card); border: 1px solid var(--line); border-radius: var(--radius);
  box-shadow: var(--shadow); overflow: hidden; margin-bottom: 14px; backdrop-filter: blur(10px);
}
.card.tight { margin-bottom: 0; }
.card-hd {
  display: flex; align-items: baseline; justify-content: space-between; gap: 10px;
  padding: 13px 16px; border-bottom: 1px solid var(--line); background: rgba(255,255,255,.55);
}
.card-hd h2 { font-size: 14px; font-weight: 750; letter-spacing: -.01em; }
.card-hd .count { color: var(--muted); font-size: 12px; font-weight: 600; }
.detail-ft {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 10px 16px; border-top: 1px solid var(--line);
  background: rgba(255,255,255,.55);
  font-size: 12.5px; color: var(--muted); font-weight: 600;
}
.card-bd { padding: 16px; }
.scroll { max-height: 420px; overflow: auto; }

table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 11px 14px; border-bottom: 1px solid #e8efed; text-align: left; vertical-align: middle; }
th {
  color: var(--muted); font-weight: 700; font-size: 11px; letter-spacing: .04em;
  text-transform: uppercase; background: rgba(248,251,250,.95); position: sticky; top: 0; z-index: 1;
}
tbody tr { transition: background .12s ease; }
tbody tr:hover { background: rgba(204,251,241,.28); }
tbody tr:last-child td { border-bottom: none; }
td.num, th.num { text-align: right; font-family: var(--mono); font-variant-numeric: tabular-nums; white-space: nowrap; }
th.plain { text-transform: none; letter-spacing: 0; font-size: 12px; }
.money-cell { color: var(--money); font-weight: 600; }
.model-chip, .kind-chip {
  display: inline-flex; align-items: center; max-width: 100%;
  padding: 3px 8px; border-radius: 7px; font-size: 12px; line-height: 1.35;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.model-chip {
  background: #f0f7f5; color: #19433d; border: 1px solid #d7e8e3;
  font-family: var(--mono); font-size: 11.5px; font-weight: 500;
}
.kind-chip { background: #eef6ff; color: #1e4b7a; border: 1px solid #d7e7f8; font-weight: 600; }
tr.row-total td { font-weight: 750; background: rgba(204,251,241,.35); }
tr.row-child td:first-child { padding-left: 28px; }

.period-row {
  display: flex; justify-content: space-between; gap: 12px; align-items: baseline;
  font-size: 13px; margin-bottom: 10px; color: var(--ink2);
}
.period-row strong { color: var(--accent); font-family: var(--mono); font-weight: 600; }
.bar-track {
  height: 10px; background: #e7efed; border-radius: 99px; overflow: hidden;
  box-shadow: inset 0 1px 2px rgba(20,40,36,.06);
}
.bar-fill {
  height: 100%; width: 0%;
  background: linear-gradient(90deg, #2dd4bf, var(--accent));
  border-radius: inherit; transition: width .45s cubic-bezier(.2,.8,.2,1);
}
.hint { font-size: 12px; color: var(--muted); line-height: 1.55; margin-top: 10px; }
.note {
  padding: 12px 16px; font-size: 12.5px; color: var(--ink2); line-height: 1.55;
  background: linear-gradient(90deg, rgba(204,251,241,.55), rgba(255,255,255,.35));
  border-bottom: 1px solid var(--line);
}
.empty { text-align: center; color: var(--muted); padding: 34px 16px; font-weight: 500; }

.btn-sm {
  border: 1px solid #b7ddd6; background: #fff; color: var(--accent);
  border-radius: 8px; padding: 5px 11px; font-size: 12px; cursor: pointer;
  font-weight: 700; font-family: inherit; transition: background .12s, border-color .12s;
}
.btn-sm:hover { background: var(--accent-soft); border-color: #5eead4; }
.btn-sm:disabled { opacity: .4; cursor: not-allowed; }

.modal-mask {
  display: none; position: fixed; inset: 0; z-index: 50; padding: 20px;
  align-items: center; justify-content: center;
  background: rgba(15, 28, 26, .42); backdrop-filter: blur(4px);
}
.modal-mask.open { display: flex; animation: fade .18s ease; }
.modal {
  background: #fff; border-radius: 16px; width: min(760px, 100%); max-height: 85vh;
  border: 1px solid var(--line); box-shadow: 0 24px 60px rgba(10, 30, 26, .22);
  display: flex; flex-direction: column; overflow: hidden; animation: pop .22s ease;
}
.modal-hd {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 14px 16px; border-bottom: 1px solid var(--line);
  background: linear-gradient(180deg, #f7fbfa, #fff);
}
.modal-hd h3 { font-size: 15px; margin: 0; font-weight: 750; letter-spacing: -.01em; }
.modal-bd { overflow: auto; }
.modal-ft {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 12px 16px; border-top: 1px solid var(--line); background: #f8fbfa;
  font-size: 12.5px; color: var(--muted); font-weight: 600;
}
.pager { display: flex; align-items: center; gap: 8px; color: var(--ink2); }
.pager #model-modal-page { font-family: var(--mono); min-width: 56px; text-align: center; }

@keyframes rise {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: none; }
}
@keyframes fade { from { opacity: 0; } to { opacity: 1; } }
@keyframes pop {
  from { opacity: 0; transform: translateY(10px) scale(.98); }
  to { opacity: 1; transform: none; }
}

@media (max-width: 900px) {
  .stats { grid-template-columns: 1fr 1fr; }
  .grid2 { grid-template-columns: 1fr; }
}
@media (max-width: 560px) {
  .topbar { flex-direction: column; }
  .stats, .stats.cols2 { grid-template-columns: 1fr; }
  .brand h1 { font-size: 22px; }
}
</style>
</head>
<body>
<div class="wrap">
  <header class="topbar">
    <div class="brand">
      <div class="brand-mark" aria-hidden="true">Cu</div>
      <div>
        <h1>Cursor 用量汇总</h1>
        <div class="sub">默认只拉当前订阅周期 · 当月 / 近 30 天 / 近 90 天会拉更长的明细 · 非 BOT 与 BOT 分开</div>
      </div>
    </div>
    <div class="actions">
      <div class="range" id="range" role="radiogroup" aria-label="统计范围">
        <button class="range-btn active" type="button" data-range="cycle" aria-pressed="true">当前周期</button>
        <button class="range-btn" type="button" data-range="month" aria-pressed="false">当月</button>
        <button class="range-btn" type="button" data-range="30d" aria-pressed="false">近30天</button>
        <button class="range-btn" type="button" data-range="90d" aria-pressed="false">近90天</button>
      </div>
      <button class="btn btn-ghost" type="button" onclick="location.reload()">刷新页</button>
      <button class="btn" id="btn" type="button" onclick="loadUsage()">拉取并汇总</button>
    </div>
  </header>

  <div class="status-bar" id="status-bar">
    <span class="status-dot" aria-hidden="true"></span>
    <div class="status-body">
      <div class="status-line">
        <div id="account-meta">尚未拉取。请先在 Cursor 客户端登录，再点「拉取并汇总」。</div>
        <div class="fetch-pct" id="fetch-pct" hidden>0%</div>
      </div>
      <div class="bar-track fetch-track" id="fetch-track" hidden role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-label="明细拉取进度">
        <div class="bar-fill" id="fetch-bar"></div>
      </div>
    </div>
  </div>
  <div class="err" id="err"></div>

  <div class="tabs" role="tablist">
    <button class="tab active" id="tab-pool" type="button" onclick="switchPage('pool')">非 BOT 内置池</button>
    <button class="tab" id="tab-bot" type="button" onclick="switchPage('bot')">BOT</button>
    <button class="tab" id="tab-advanced" type="button" onclick="switchPage('advanced')">高级模型额度</button>
    <button class="tab" id="tab-quota" type="button" onclick="switchPage('quota')">套餐额度</button>
  </div>

  <div class="page active" id="page-pool">
    <div class="stats">
      <div class="stat"><div class="label">非 BOT 消耗金额</div><div class="value money" id="pool-cost">—</div></div>
      <div class="stat"><div class="label">非 BOT 事件数</div><div class="value" id="pool-events">—</div></div>
      <div class="stat"><div class="label">会员类型</div><div class="value sm" id="s-member">—</div></div>
      <div class="stat"><div class="label">订阅状态</div><div class="value sm" id="s-sub">—</div></div>
    </div>
    <div class="card">
      <div class="card-hd"><h2>额度 / 周期</h2></div>
      <div class="card-bd">
        <div class="period-row">
          <span id="period-text">—</span>
          <strong id="pct-text">—</strong>
        </div>
        <div class="bar-track"><div class="bar-fill" id="pct-bar"></div></div>
        <div class="hint" id="bot-cap">拉取后按本周期 BOT 已用金额 ÷ 上面的已用比例，推算 BOT 总额度。</div>
        <div class="hint">默认把订阅周期的开始和重置时间传给接口，只拉这一段。选当月或近 30/90 天才拉更长明细。模型名带 bot 的在 BOT 页，Claude / GPT 等进高级页。</div>
      </div>
    </div>
    <div class="grid2">
      <div class="card tight">
        <div class="card-hd"><h2>非 BOT · 按模型</h2></div>
        <div class="scroll">
          <table>
            <thead><tr><th>模型</th><th class="num">次数</th><th class="num">金额</th><th>操作</th></tr></thead>
            <tbody id="pool-model"><tr><td class="empty" colspan="4">暂无数据</td></tr></tbody>
          </table>
        </div>
      </div>
      <div class="card tight">
        <div class="card-hd"><h2>非 BOT · 按类型</h2></div>
        <div class="scroll">
          <table>
            <thead><tr><th>类型</th><th class="num">次数</th><th class="num">金额</th></tr></thead>
            <tbody id="pool-kind"><tr><td class="empty" colspan="3">暂无数据</td></tr></tbody>
          </table>
        </div>
      </div>
    </div>
    <div class="card">
      <div class="card-hd">
        <h2>非 BOT 明细</h2>
        <span class="count" id="pool-detail-count"></span>
      </div>
      <div class="scroll">
        <table>
          <thead><tr><th>时间</th><th>模型</th><th>类型</th><th class="num">金额</th></tr></thead>
          <tbody id="pool-details"><tr><td class="empty" colspan="4">暂无数据</td></tr></tbody>
        </table>
      </div>
      <div class="detail-ft">
        <span id="pool-detail-meta"></span>
        <div class="pager">
          <button class="btn-sm" type="button" id="pool-detail-prev" disabled onclick="renderDetailPage('pool', -1)">上一页</button>
          <span id="pool-detail-page">—</span>
          <button class="btn-sm" type="button" id="pool-detail-next" disabled onclick="renderDetailPage('pool', 1)">下一页</button>
        </div>
      </div>
    </div>
  </div>

  <div class="page" id="page-bot">
    <div class="stats cols2">
      <div class="stat"><div class="label">BOT 消耗金额</div><div class="value money" id="bot-cost">—</div></div>
      <div class="stat"><div class="label">BOT 事件数</div><div class="value" id="bot-events">—</div></div>
    </div>
    <div class="card">
      <div class="note" id="bot-note">BOT 按订阅周期直接拉取当前周期，不跟当月 / 近 30 天 / 近 90 天走。模型名里有独立的 bot，例如 grok-bot-default、grok-bot-automation。这些不计入非 BOT 内置池。</div>
    </div>
    <div class="grid2">
      <div class="card tight">
        <div class="card-hd"><h2>BOT · 按模型</h2></div>
        <div class="scroll">
          <table>
            <thead><tr><th>模型</th><th class="num">次数</th><th class="num">金额</th><th>操作</th></tr></thead>
            <tbody id="bot-model"><tr><td class="empty" colspan="4">暂无数据</td></tr></tbody>
          </table>
        </div>
      </div>
      <div class="card tight">
        <div class="card-hd"><h2>BOT · 按类型</h2></div>
        <div class="scroll">
          <table>
            <thead><tr><th>类型</th><th class="num">次数</th><th class="num">金额</th></tr></thead>
            <tbody id="bot-kind"><tr><td class="empty" colspan="3">暂无数据</td></tr></tbody>
          </table>
        </div>
      </div>
    </div>
    <div class="card">
      <div class="card-hd">
        <h2>BOT 明细</h2>
        <span class="count" id="bot-detail-count"></span>
      </div>
      <div class="scroll">
        <table>
          <thead><tr><th>时间</th><th>模型</th><th>类型</th><th class="num">金额</th></tr></thead>
          <tbody id="bot-details"><tr><td class="empty" colspan="4">暂无数据</td></tr></tbody>
        </table>
      </div>
      <div class="detail-ft">
        <span id="bot-detail-meta"></span>
        <div class="pager">
          <button class="btn-sm" type="button" id="bot-detail-prev" disabled onclick="renderDetailPage('bot', -1)">上一页</button>
          <span id="bot-detail-page">—</span>
          <button class="btn-sm" type="button" id="bot-detail-next" disabled onclick="renderDetailPage('bot', 1)">下一页</button>
        </div>
      </div>
    </div>
  </div>

  <div class="page" id="page-quota">
    <div class="card">
      <div class="card-hd"><h2>账单周期</h2><span class="count" id="quota-cycle">—</span></div>
      <div class="card-bd">
        <div class="period-row">
          <span id="quota-range">—</span>
          <strong id="quota-demand">—</strong>
        </div>
        <div class="hint">Cursor 模型的总额度用非 BOT 已用金额 ÷ 非 BOT 占本池的比例推算，不含 grok-bot。其他模型按本池全部金额推算。</div>
      </div>
    </div>
    <div class="card">
      <div class="card-hd"><h2>Cursor 模型</h2><span class="count" id="quota-auto-pct">—</span></div>
      <div class="card-bd" style="padding-top:12px;padding-bottom:8px">
        <div class="bar-track"><div class="bar-fill" id="quota-auto-bar"></div></div>
        <div class="hint" id="quota-auto-cap" style="margin-top:10px">—</div>
      </div>
      <div class="scroll">
        <table>
          <thead><tr><th>模型</th><th class="num plain">万 tokens</th><th class="num plain">占本池</th></tr></thead>
          <tbody id="quota-cursor"><tr><td class="empty" colspan="3">暂无数据</td></tr></tbody>
        </table>
      </div>
    </div>
    <div class="card">
      <div class="card-hd"><h2>其他模型</h2><span class="count" id="quota-api-pct">—</span></div>
      <div class="card-bd" style="padding-top:12px;padding-bottom:8px">
        <div class="bar-track"><div class="bar-fill" id="quota-api-bar"></div></div>
        <div class="hint" id="quota-api-cap" style="margin-top:10px">—</div>
      </div>
      <div class="scroll">
        <table>
          <thead><tr><th>模型</th><th class="num plain">万 tokens</th><th class="num plain">占本池</th></tr></thead>
          <tbody id="quota-other"><tr><td class="empty" colspan="3">暂无数据</td></tr></tbody>
        </table>
      </div>
    </div>
  </div>

  <div class="page" id="page-advanced">
    <div class="stats">
      <div class="stat"><div class="label">高级 / 按量金额</div><div class="value money" id="adv-cost">—</div></div>
      <div class="stat"><div class="label">高级事件数</div><div class="value" id="adv-events">—</div></div>
      <div class="stat"><div class="label">账单口径总费用</div><div class="value money" id="adv-billed">—</div></div>
      <div class="stat"><div class="label">未计费杂项</div><div class="value sm" id="adv-other">—</div></div>
    </div>
    <div class="card">
      <div class="note">本页为非内置模型（如 claude-opus、gpt、sonnet）。cursor-grok-4.5-high-fast 和 cursor-grok-4.5-low-fast 算内置池。账单口径总费用来自 totalCostCents（实付参考）。</div>
    </div>
    <div class="grid2">
      <div class="card tight">
        <div class="card-hd"><h2>高级模型 · 按模型</h2></div>
        <div class="scroll">
          <table>
            <thead><tr><th>模型</th><th class="num">次数</th><th class="num">金额</th><th>操作</th></tr></thead>
            <tbody id="adv-model"><tr><td class="empty" colspan="4">暂无数据</td></tr></tbody>
          </table>
        </div>
      </div>
      <div class="card tight">
        <div class="card-hd"><h2>高级模型 · 按类型</h2></div>
        <div class="scroll">
          <table>
            <thead><tr><th>类型</th><th class="num">次数</th><th class="num">金额</th></tr></thead>
            <tbody id="adv-kind"><tr><td class="empty" colspan="3">暂无数据</td></tr></tbody>
          </table>
        </div>
      </div>
    </div>
    <div class="card">
      <div class="card-hd">
        <h2>高级模型明细</h2>
        <span class="count" id="adv-detail-count"></span>
      </div>
      <div class="scroll">
        <table>
          <thead><tr><th>时间</th><th>模型</th><th>类型</th><th class="num">金额</th></tr></thead>
          <tbody id="adv-details"><tr><td class="empty" colspan="4">暂无数据</td></tr></tbody>
        </table>
      </div>
      <div class="detail-ft">
        <span id="adv-detail-meta"></span>
        <div class="pager">
          <button class="btn-sm" type="button" id="adv-detail-prev" disabled onclick="renderDetailPage('adv', -1)">上一页</button>
          <span id="adv-detail-page">—</span>
          <button class="btn-sm" type="button" id="adv-detail-next" disabled onclick="renderDetailPage('adv', 1)">下一页</button>
        </div>
      </div>
    </div>
  </div>
</div>

<div class="modal-mask" id="model-modal" onclick="if(event.target===this)closeModelDetail()">
  <div class="modal" role="dialog" aria-modal="true">
    <div class="modal-hd">
      <h3 id="model-modal-title">模型明细</h3>
      <button class="btn btn-ghost" type="button" onclick="closeModelDetail()">关闭</button>
    </div>
    <div class="modal-bd">
      <table>
        <thead><tr><th>时间</th><th>模型</th><th>类型</th><th class="num">金额</th></tr></thead>
        <tbody id="model-modal-body"><tr><td class="empty" colspan="4">暂无明细</td></tr></tbody>
      </table>
    </div>
    <div class="modal-ft">
      <span id="model-modal-meta">—</span>
      <div class="pager">
        <button class="btn-sm" type="button" id="model-modal-prev" onclick="modelDetailPage(-1)">上一页</button>
        <span id="model-modal-page">1 / 1</span>
        <button class="btn-sm" type="button" id="model-modal-next" onclick="modelDetailPage(1)">下一页</button>
      </div>
    </div>
  </div>
</div>

<script>
let USAGE = null;
const PAGE_SIZE = 10;
const LIST_PAGE_SIZE = 30;
const LIST_PAGE = { pool: 1, adv: 1, bot: 1 };
let MODEL_DETAIL = { rows: [], page: 1, model: '', bucket: '' };
function switchPage(name) {
  document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  document.getElementById('page-' + name).classList.add('active');
  document.getElementById('tab-' + name).classList.add('active');
}
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function fmtTs(ms) {
  if (!ms) return '—';
  const d = new Date(parseInt(ms));
  if (isNaN(d)) return String(ms);
  const p = n => String(n).padStart(2,'0');
  return d.getFullYear() + '-' + p(d.getMonth()+1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}
function fmtIso(s) {
  if (!s) return '—';
  try { const d = new Date(s); if (isNaN(d)) return s; return fmtTs(d.getTime()); } catch(e) { return s; }
}
function chipModel(m) { return `<span class="model-chip" title="${esc(m)}">${esc(m)}</span>`; }
function chipKind(k) { return `<span class="kind-chip">${esc(k||'')}</span>`; }
function rowMoney(rows, a, b, c) {
  if (!rows || !rows.length) return '<tr><td class="empty" colspan="3">暂无数据</td></tr>';
  return rows.map(r => {
    const name = a === 'kind' ? chipKind(r[a]||'') : chipModel(r[a]||'');
    return `<tr><td>${name}</td><td class="num">${r[b]??'—'}</td><td class="num money-cell">${esc(r[c]||'')}</td></tr>`;
  }).join('');
}
function rowModel(rows, bucket) {
  if (!rows || !rows.length) return '<tr><td class="empty" colspan="4">暂无数据</td></tr>';
  return rows.map(r => {
    const m = r.model || '';
    return `<tr><td>${chipModel(m)}</td><td class="num">${r.count??'—'}</td><td class="num money-cell">${esc(r.cost_usd||'')}</td>`
      + `<td><button class="btn-sm js-model-detail" type="button" data-bucket="${esc(bucket)}" data-model="${esc(m)}">详情</button></td></tr>`;
  }).join('');
}
function rowDetails(rows) {
  if (!rows || !rows.length) return '<tr><td class="empty" colspan="4">暂无明细</td></tr>';
  return rows.map(e => `<tr><td>${fmtTs(e.time)}</td><td>${chipModel(e.model||'')}</td><td>${chipKind(e.kind||'')}</td><td class="num money-cell">${esc(e.cost_usd||'—')}</td></tr>`).join('');
}
function fillBucket(prefix, bucket) {
  bucket = bucket || {};
  document.getElementById(prefix + '-cost').textContent = bucket.cost_usd || '$0.00';
  document.getElementById(prefix + '-events').textContent = bucket.event_count ?? 0;
  document.getElementById(prefix + '-model').innerHTML = rowModel(bucket.by_model, prefix);
  document.getElementById(prefix + '-kind').innerHTML = rowMoney(bucket.by_kind, 'kind', 'count', 'cost_usd');
  LIST_PAGE[prefix] = 1;
  renderDetailPage(prefix);
}
function quotaRows(rows, parent) {
  const body = (rows || []).map(r =>
    `<tr class="row-child"><td>${chipModel(r.model)}</td><td class="num">${esc(r.tokens_text||'—')}</td><td class="num">${esc(r.percent_text||'—')}</td></tr>`
  ).join('');
  if (!parent) return body || '<tr><td class="empty" colspan="3">暂无数据</td></tr>';
  const head = `<tr class="row-total"><td>${esc(parent.label)}</td><td class="num">${esc(parent.tokens_text||'—')}</td><td class="num">${esc(parent.percent_text||'—')}</td></tr>`;
  return head + (body || '');
}
function botCapLine(quota) {
  quota = quota || {};
  const spent = quota.spent_usd || '$0.00';
  const pctText = quota.percent_text || '';
  if (quota.kind === 'estimated' && quota.cap_usd) {
    return 'BOT 已用 ' + spent + '　·　按 ' + pctText + ' 推算总额度 ' + quota.cap_usd;
  }
  if (quota.kind === 'at_least') {
    return 'BOT 已用 ' + spent + '　·　已用满，总额度至少 ' + spent;
  }
  if (!pctText) return '没有已用比例，推不出 BOT 总额度';
  return '本周期没有 BOT 金额，推不出总额度';
}
function capLine(pool) {
  pool = pool || {};
  const spent = pool.basis_spent_usd || pool.spent_usd || '$0.00';
  const pctText = pool.basis_percent_text || pool.percent_text || '';
  const pct = pool.basis_percent != null ? pool.basis_percent : (pool.percent || 0);
  const who = pool.basis_label ? (pool.basis_label + ' ') : '';
  if (pool.cap_usd) return who + '已用 ' + spent + '　·　按 ' + pctText + ' 推算总额度 ' + pool.cap_usd;
  if (pct >= 100) return who + '已用 ' + spent + '　·　已用满，总额度至少 ' + spent;
  return who + '已用 ' + spent + '　·　占比为 0，推不出总额度';
}
function fillQuota(quota) {
  quota = quota || {};
  const cursor = quota.cursor_models || {};
  const other = quota.other_models || {};
  const demand = quota.on_demand || {};
  const start = quota.cycle_start || '—';
  const end = quota.cycle_end || '—';
  document.getElementById('quota-cycle').textContent = start + ' 开始';
  document.getElementById('quota-range').textContent = '周期 ' + start + ' 至 ' + end + '　·　统计到今天';
  document.getElementById('quota-demand').textContent = demand.enabled
    ? ('按量已用 ' + (demand.used_usd || '$0.00'))
    : ('按量未开启　' + (demand.used_usd || '$0.00'));
  document.getElementById('quota-auto-pct').textContent = '已用 ' + (cursor.percent_text || '—');
  document.getElementById('quota-api-pct').textContent = '已用 ' + (other.percent_text || '—');
  document.getElementById('quota-auto-bar').style.width = Math.min(100, cursor.percent || 0) + '%';
  document.getElementById('quota-api-bar').style.width = Math.min(100, other.percent || 0) + '%';
  document.getElementById('quota-auto-cap').textContent = capLine(cursor);
  document.getElementById('quota-api-cap').textContent = capLine(other);
  document.getElementById('quota-cursor').innerHTML = quotaRows(cursor.models);
  document.getElementById('quota-other').innerHTML = quotaRows(other.models, {
    label: '其他模型',
    tokens_text: other.tokens_text,
    percent_text: other.percent_text
  });
}
function usageKey(prefix) {
  if (prefix === 'adv') return 'advanced';
  if (prefix === 'bot') return 'bot';
  return 'pool';
}
function renderDetailPage(prefix, delta) {
  const rows = (((USAGE || {})[usageKey(prefix)] || {}).details) || [];
  const totalPages = Math.max(1, Math.ceil(rows.length / LIST_PAGE_SIZE) || 1);
  let page = LIST_PAGE[prefix] || 1;
  if (delta) page += delta;
  page = Math.min(totalPages, Math.max(1, page));
  LIST_PAGE[prefix] = page;
  const start = (page - 1) * LIST_PAGE_SIZE;
  document.getElementById(prefix + '-details').innerHTML = rowDetails(rows.slice(start, start + LIST_PAGE_SIZE));
  document.getElementById(prefix + '-detail-count').textContent = rows.length ? (rows.length + ' 条') : '';
  const meta = document.getElementById(prefix + '-detail-meta');
  const pageEl = document.getElementById(prefix + '-detail-page');
  const prev = document.getElementById(prefix + '-detail-prev');
  const next = document.getElementById(prefix + '-detail-next');
  if (meta) meta.textContent = rows.length ? ('每页 ' + LIST_PAGE_SIZE + ' 条') : '';
  if (pageEl) pageEl.textContent = rows.length ? (page + ' / ' + totalPages) : '—';
  if (prev) prev.disabled = page <= 1 || !rows.length;
  if (next) next.disabled = page >= totalPages || !rows.length;
}
function openModelDetail(bucket, model) {
  const src = ((USAGE || {})[usageKey(bucket)] || {}).details || [];
  const rows = src.filter(e => (e.model || '') === model);
  MODEL_DETAIL = { rows, page: 1, model, bucket };
  document.getElementById('model-modal-title').textContent = '模型明细 · ' + model;
  document.getElementById('model-modal').classList.add('open');
  renderModelDetail();
}
function closeModelDetail() {
  document.getElementById('model-modal').classList.remove('open');
}
function modelDetailPage(delta) {
  const total = Math.max(1, Math.ceil(MODEL_DETAIL.rows.length / PAGE_SIZE));
  MODEL_DETAIL.page = Math.min(total, Math.max(1, MODEL_DETAIL.page + delta));
  renderModelDetail();
}
function renderModelDetail() {
  const rows = MODEL_DETAIL.rows;
  const total = Math.max(1, Math.ceil(rows.length / PAGE_SIZE) || 1);
  const page = Math.min(MODEL_DETAIL.page, total);
  MODEL_DETAIL.page = page;
  const start = (page - 1) * PAGE_SIZE;
  const slice = rows.slice(start, start + PAGE_SIZE);
  document.getElementById('model-modal-body').innerHTML = rowDetails(slice);
  document.getElementById('model-modal-meta').textContent =
    rows.length ? ('共 ' + rows.length + ' 条 · 每页 ' + PAGE_SIZE + ' 条') : '暂无明细';
  document.getElementById('model-modal-page').textContent = page + ' / ' + total;
  document.getElementById('model-modal-prev').disabled = page <= 1;
  document.getElementById('model-modal-next').disabled = page >= total || !rows.length;
}
document.addEventListener('click', e => {
  const btn = e.target.closest && e.target.closest('.js-model-detail');
  if (!btn) return;
  e.preventDefault();
  openModelDetail(btn.getAttribute('data-bucket') || 'pool', btn.getAttribute('data-model') || '');
});
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeModelDetail(); });

let RANGE = 'cycle';
document.getElementById('range').addEventListener('click', e => {
  const btn = e.target.closest && e.target.closest('.range-btn');
  if (!btn || btn.disabled) return;
  RANGE = btn.getAttribute('data-range') || 'cycle';
  document.querySelectorAll('.range-btn').forEach(b => {
    const on = b === btn;
    b.classList.toggle('active', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
});

function readProgress(log) {
  if (!log) return null;
  const p = log.progress;
  if (p && Number(p.pages) > 0) {
    return { page: Number(p.page) || 0, pages: Number(p.pages), count: Number(p.count) || 0 };
  }
  const m = String(log.msg || '').match(/明细进度\s+(\d+)\s*\/\s*(\d+)\s*页(?:，本页\s+(\d+)\s*条)?/);
  if (!m) return null;
  return { page: Number(m[1]), pages: Number(m[2]), count: m[3] != null ? Number(m[3]) : 0 };
}
function paintFetch(logs, fallbackText) {
  const list = Array.isArray(logs) ? logs : [];
  const barWrap = document.getElementById('status-bar');
  const meta = document.getElementById('account-meta');
  const track = document.getElementById('fetch-track');
  const fill = document.getElementById('fetch-bar');
  const pctEl = document.getElementById('fetch-pct');
  let prog = null;
  for (let i = list.length - 1; i >= 0; i--) {
    prog = readProgress(list[i]);
    if (prog) break;
  }
  const last = list.length ? list[list.length - 1] : null;
  barWrap.classList.add('loading');
  barWrap.classList.remove('ready');
  track.hidden = false;
  if (prog && prog.pages > 0) {
    const ratio = Math.max(0, Math.min(1, prog.page / prog.pages));
    const pct = Math.round(ratio * 100);
    const detail = [prog.page + ' / ' + prog.pages + ' 页'];
    if (prog.count) detail.push('本页 ' + prog.count + ' 条');
    meta.textContent = (last && last.level === 'error' && last.msg)
      ? last.msg
      : ('正在拉取明细 · ' + detail.join(' · '));
    pctEl.hidden = false;
    pctEl.textContent = pct + '%';
    track.classList.remove('indeterminate');
    track.setAttribute('aria-valuenow', String(pct));
    fill.style.width = (ratio * 100) + '%';
    return;
  }
  meta.textContent = (last && last.msg) || fallbackText || '正在拉取用量明细…';
  pctEl.hidden = true;
  track.classList.add('indeterminate');
  track.removeAttribute('aria-valuenow');
  fill.style.width = '';
}
function clearFetch() {
  const barWrap = document.getElementById('status-bar');
  const track = document.getElementById('fetch-track');
  const fill = document.getElementById('fetch-bar');
  const pctEl = document.getElementById('fetch-pct');
  barWrap.classList.remove('loading');
  track.hidden = true;
  track.classList.remove('indeterminate');
  track.removeAttribute('aria-valuenow');
  pctEl.hidden = true;
  fill.style.width = '0%';
}

async function loadUsage() {
  const btn = document.getElementById('btn');
  const err = document.getElementById('err');
  const rangeBtns = document.querySelectorAll('.range-btn');
  const token = {};
  let fetchToken = token;
  err.textContent = '';
  btn.disabled = true; btn.textContent = '拉取中…';
  rangeBtns.forEach(b => b.disabled = true);
  paintFetch([], '正在拉取用量明细…');
  const progressTimer = setInterval(async () => {
    try {
      const lr = await fetch('/api/logs');
      const lj = await lr.json();
      if (fetchToken !== token) return;
      const logs = lj.logs || [];
      if (!logs.length) return;
      paintFetch(logs);
    } catch (e) {}
  }, 700);
  try {
    const r = await fetch('/api/usage', {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({ range: RANGE })
    });
    const data = await r.json();
    fetchToken = null;
    if (!data.ok) {
      err.textContent = data.error || '拉取失败';
      clearFetch();
      document.getElementById('account-meta').textContent = data.error || '拉取失败';
      return;
    }
    USAGE = data;
    document.getElementById('s-member').textContent = data.membership || '—';
    document.getElementById('s-sub').textContent = data.subscription || '—';
    const p = data.period || {};
    document.getElementById('period-text').textContent = '周期开始 ' + fmtIso(p.start) + '　·　重置 ' + fmtIso(p.reset);
    const botNote = document.getElementById('bot-note');
    if (p.start && data.bot_cycle_direct) {
      botNote.textContent = '本次把周期 ' + fmtIso(p.start) + ' 至 ' + fmtIso(p.reset) + ' 传给接口，只拉这一段。模型名里有独立的 bot，例如 grok-bot-default、grok-bot-automation。这些不计入非 BOT 内置池。';
    } else if (p.start) {
      botNote.textContent = '本次拉的是' + (data.range_label || '更长范围') + '。BOT 仍只计 ' + fmtIso(p.start) + ' 至 ' + fmtIso(p.reset) + '。模型名里有独立的 bot，例如 grok-bot-default。';
    } else {
      botNote.textContent = '未读到订阅周期，BOT 与上方所选范围相同。模型名里有独立的 bot，例如 grok-bot-default、grok-bot-automation。';
    }
    if (p.usage_percent != null && p.usage_percent !== '') {
      const pct = parseFloat(p.usage_percent);
      document.getElementById('pct-text').textContent = '已用 ' + pct.toFixed(1) + '%';
      document.getElementById('pct-bar').style.width = Math.min(100, pct) + '%';
    } else {
      document.getElementById('pct-text').textContent = '额度占比 —';
      document.getElementById('pct-bar').style.width = '0%';
    }
    document.getElementById('bot-cap').textContent = botCapLine(data.bot_quota);
    fillBucket('pool', data.pool);
    fillBucket('bot', data.bot);
    fillBucket('adv', data.advanced);
    fillQuota(data.quota);
    document.getElementById('adv-billed').textContent = data.billed_cost_usd || '—';
    const ot = data.other || {};
    document.getElementById('adv-other').textContent = (ot.event_count || 0) + ' 条 / ' + (ot.cost_usd || '$0.00');
    clearFetch();
    document.getElementById('account-meta').textContent =
      '账号：' + (data.email || '—') +
      '　·　' + (data.range_label || '当前周期') + ' ' + (data.data_since || '—') +
      (data.data_until ? (' 至 ' + data.data_until) : '') +
      '　·　保留 ' + (data.fetched_events ?? 0) + ' 条' +
      '　·　已去掉更早 ' + (data.dropped_before_cutoff ?? 0) + ' 条' +
      '　·　非BOT ' + ((data.pool||{}).event_count ?? 0) +
      (data.bot_cycle_direct && p.start ? ('　·　BOT周期 ' + fmtIso(p.start) + ' 起') : '') +
      '　·　BOT ' + ((data.bot||{}).event_count ?? 0) +
      '　·　高级 ' + ((data.advanced||{}).event_count ?? 0) +
      '　·　更新于 ' + new Date().toLocaleString();
    document.getElementById('status-bar').classList.add('ready');
    if (data.errors && Object.keys(data.errors).length) {
      err.textContent = '部分接口异常：' + JSON.stringify(data.errors);
    }
    switchPage('pool');
  } catch (e) {
    err.textContent = String(e);
    clearFetch();
    document.getElementById('account-meta').textContent = '拉取失败';
  } finally {
    fetchToken = null;
    clearInterval(progressTimer);
    btn.disabled = false; btn.textContent = '拉取并汇总';
    rangeBtns.forEach(b => b.disabled = false);
  }
}
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_html(self, html: str):
        data = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send_html(HTML_PAGE)
        elif self.path == "/api/logs":
            self._send_json({"logs": get_logs()})
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/api/usage":
            self._handle_usage()
        elif self.path == "/api/logs/clear":
            clear_logs()
            self._send_json({"ok": True})
        else:
            self.send_error(404)

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if length <= 0 or length > 8192:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def _handle_usage(self):
        try:
            body = self._read_json_body()
            range_key, range_label, since = resolve_usage_since(str(body.get("range") or "month"))
            clear_logs()
            if since is None:
                add_log(f"开始拉取 Cursor 用量 · {range_label}（startDate/endDate 用订阅周期）")
            else:
                add_log(f"开始拉取 Cursor 用量 · {range_label}（{since.strftime('%Y-%m-%d')} 起）")
            auth = read_cursor_auth()
            result = fetch_account_usage(auth, since, range_key, range_label)
            if result.get("ok"):
                pool = result.get("pool") or {}
                bot = result.get("bot") or {}
                adv = result.get("advanced") or {}
                add_log(
                    f"汇总完成：非BOT {pool.get('cost_usd')}（{pool.get('event_count')}）"
                    f" / BOT {bot.get('cost_usd')}（{bot.get('event_count')}）"
                    f" / 高级 {adv.get('cost_usd')}（{adv.get('event_count')}）",
                    "ok",
                )
            else:
                add_log(result.get("error") or "拉取失败", "error")
            self._send_json(result)
        except Exception as e:
            add_log(repr(e), "error")
            self._send_json({"ok": False, "error": repr(e)})


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> None:
    port = find_free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    url = f"http://127.0.0.1:{port}"
    add_log(f"{APP_TITLE} 启动 {url}", "ok")
    print("=" * 48)
    print(f"  {APP_TITLE}")
    print(f"  {url}")
    print("=" * 48)
    print("请先在 Cursor 登录账号，再在页面点「拉取并汇总」")
    print("按 Ctrl+C 退出")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出。")
        server.shutdown()


if __name__ == "__main__":
    main()
