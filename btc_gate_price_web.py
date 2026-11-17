# -*- coding: utf-8 -*-
"""
Gate.io BTC 现货 + ETH/USDT 永续 — 本地网页，价格跟最新成交。
运行：python btc_gate_price_web.py
"""

from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_orig_getaddrinfo = socket.getaddrinfo


def _ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    return _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)


socket.getaddrinfo = _ipv4_getaddrinfo

BTC_TICKER_URL = "https://api.gateio.ws/api/v4/spot/tickers?currency_pair=BTC_USDT"
ETH_TICKER_URL = "https://api.gateio.ws/api/v4/futures/usdt/tickers?contract=ETH_USDT"
BTC_HOUR_URL = "https://api.gateio.ws/api/v4/spot/candlesticks?currency_pair=BTC_USDT&interval=1h&limit=30"
ETH_HOUR_URL = "https://api.gateio.ws/api/v4/futures/usdt/candlesticks?contract=ETH_USDT&interval=1h&limit=30"
TZ8 = timezone(timedelta(hours=8))
DEFAULT_PORT = 8765
REFRESH_MS = 250
_session_cache = {"at": 0.0, "btc": None, "eth": None}
_quote_lock = threading.Lock()
_quote_cache = {"at": 0.0, "data": None}
_trade_px = {"btc": None, "eth": None}
_trade_at = {"btc": 0.0, "eth": 0.0}
_pool = ThreadPoolExecutor(max_workers=4)

INDEX_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>— · Gate BTC / ETH</title>
  <style>
    * { box-sizing: border-box; }
    .top-bar {
      position: fixed; top: 0; left: 0; right: 0; z-index: 10;
      display: flex; justify-content: center; gap: 1.5rem; flex-wrap: wrap;
      padding: 0.65rem 1.25rem; text-align: center;
      background: rgba(15, 20, 25, 0.92); border-bottom: 1px solid rgba(255,255,255,0.08);
      font-variant-numeric: tabular-nums;
    }
    .top-item { font-size: 1.15rem; font-weight: 700; color: #e8eef5; }
    .top-item.up { color: #3dd68c; }
    .top-item.down { color: #f07178; }
    .top-item .top-label { font-size: 0.75rem; font-weight: 500; color: #8b9cb3; margin-left: 0.35rem; }
    .top-age { font-size: 0.7rem; color: #6b7c94; align-self: center; }
    .top-bar.stale .top-item { opacity: 0.55; }
    .top-bar.stale .top-age { color: #f07178; }
    body {
      margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
      padding: 4.5rem 1rem 2rem;
      font-family: "Segoe UI", system-ui, sans-serif;
      background: linear-gradient(145deg, #0f1419 0%, #1a2332 100%);
      color: #e8eef5;
    }
    .board { display: flex; gap: 1rem; flex-wrap: wrap; justify-content: center; }
    .card {
      text-align: center; padding: 2rem 2.25rem; border-radius: 16px;
      background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.1);
      min-width: 280px; max-width: 90vw;
    }
    h1 { font-size: 1rem; font-weight: 500; color: #8b9cb3; margin: 0.45rem 0 0; }
    .price {
      font-size: 2.4rem; font-weight: 700; letter-spacing: -0.02em;
      font-variant-numeric: tabular-nums;
    }
    .price.up, .top-item.up { color: #3dd68c; }
    .price.down, .top-item.down { color: #f07178; }
    .meta { margin-top: 1rem; font-size: 0.875rem; color: #8b9cb3; line-height: 1.6; }
    .ratio {
      margin: 0 auto 1.25rem; text-align: center; font-variant-numeric: tabular-nums;
      font-size: 2rem; font-weight: 700; color: #e8eef5;
    }
    .ratio .ratio-label { color: #8b9cb3; font-size: 1.15rem; font-weight: 500; margin-right: 0.6rem; }
    .ratio .ratio-value { margin-right: 0.75rem; }
    .ratio .ratio-change { color: #f07178; }
    .err { color: #f07178; font-size: 0.9rem; margin-top: 0.75rem; text-align: center; }
    .dot { display: inline-block; width: 6px; height: 6px; border-radius: 50%;
      background: #3dd68c; margin-right: 6px; animation: pulse 2s infinite; }
    @keyframes pulse { 50% { opacity: 0.4; } }
  </style>
</head>
<body>
  <header class="top-bar" id="top-bar">
    <span class="top-item" id="top-btc">—<span class="top-label">BTC</span></span>
    <span class="top-item" id="top-eth">—<span class="top-label">ETH</span></span>
    <span id="top-age" class="top-age"></span>
  </header>
  <div>
    <div class="ratio">
      <span class="ratio-label">ETH/BTC</span>
      <span id="ratio" class="ratio-value">—</span>
      <span id="ratio-change">0点起 —</span>
    </div>
    <div class="board">
      <div class="card">
        <div id="btc-price" class="price">—</div>
        <h1>Gate · BTC/USDT 现货</h1>
        <div class="meta">
          <div id="btc-change">24h —</div>
          <div id="btc-range">高低 —</div>
        </div>
      </div>
      <div class="card">
        <div id="eth-price" class="price">—</div>
        <h1>Gate · ETH/USDT 永续</h1>
        <div class="meta">
          <div id="eth-change">24h —</div>
          <div id="eth-range">高低 —</div>
        </div>
      </div>
    </div>
    <div class="meta" style="text-align:center">
      <div><span class="dot"></span>跟最新成交更新</div>
      <div id="updated">—</div>
      <div>5分钟跌≥1% 弹窗提醒</div>
      <div id="err" class="err" hidden></div>
    </div>
  </div>
  <script>
    const els = {
      btc: {
        price: document.getElementById("btc-price"),
        top: document.getElementById("top-btc"),
        change: document.getElementById("btc-change"),
        range: document.getElementById("btc-range"),
        digits: 1,
        name: "BTC 现货",
      },
      eth: {
        price: document.getElementById("eth-price"),
        top: document.getElementById("top-eth"),
        change: document.getElementById("eth-change"),
        range: document.getElementById("eth-range"),
        digits: 2,
        name: "ETH 永续",
      },
    };
    const ratioEl = document.getElementById("ratio");
    const ratioChangeEl = document.getElementById("ratio-change");
    const updatedEl = document.getElementById("updated");
    const errEl = document.getElementById("err");
    const topBarEl = document.getElementById("top-bar");
    const topAgeEl = document.getElementById("top-age");
    const last = { btc: null, eth: null };
    const samples = { btc: [], eth: [] };
    const dropLatch = { btc: false, eth: false };
    let lastOkAt = 0;
    let reqSeq = 0;
    let abortCtl = null;
    const STALE_MS = 8000;
    const DROP_WINDOW_MS = 5 * 60 * 1000;
    const DROP_PCT = 1;
    const DROP_RESET_PCT = 0.5;

    function fmt(n, digits) {
      const x = Number(n);
      if (!Number.isFinite(x)) return "—";
      return x.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
    }

    function paint(key, quote) {
      const el = els[key];
      const p = Number(quote.last);
      const priceStr = fmt(quote.last, el.digits);
      el.price.textContent = priceStr;
      el.top.childNodes[0].textContent = priceStr + " ";
      const dir = last[key] !== null && p !== last[key] ? (p > last[key] ? "up" : "down") : null;
      el.price.classList.remove("up", "down");
      el.top.classList.remove("up", "down");
      if (dir) {
        el.price.classList.add(dir);
        el.top.classList.add(dir);
      }
      last[key] = p;
      const ch = Number(quote.session_change != null ? quote.session_change : quote.change_percentage);
      const label = quote.session_change != null ? "0点起 " : "24h ";
      el.change.textContent = label + (ch >= 0 ? "+" : "") + ch.toFixed(2) + "%";
      const lo = quote.session_low != null ? quote.session_low : quote.low_24h;
      const hi = quote.session_high != null ? quote.session_high : quote.high_24h;
      el.range.textContent = label + fmt(lo, el.digits) + " – " + fmt(hi, el.digits);
      checkDrop(key, p, Date.now());
    }

    function paintRatio(btc, eth) {
      const btcPx = Number(btc.last);
      const ethPx = Number(eth.last);
      if (!(btcPx > 0) || !(ethPx > 0)) return;
      const ratio = ethPx / btcPx;
      ratioEl.textContent = ratio.toFixed(5);
      const openBtc = Number(btc.session_open);
      const openEth = Number(eth.session_open);
      if (!(openBtc > 0) || !(openEth > 0)) {
        ratioChangeEl.textContent = "0点起 —";
        return;
      }
      const change = (ratio / (openEth / openBtc) - 1) * 100;
      ratioChangeEl.textContent = "0点起 " + (change >= 0 ? "+" : "") + change.toFixed(2) + "%";
    }

    function checkDrop(key, p, now) {
      const buf = samples[key];
      buf.push({ t: now, p });
      while (buf.length && buf[0].t < now - DROP_WINDOW_MS) buf.shift();
      if (buf.length < 2) return;
      let peak = buf[0].p;
      for (const s of buf) if (s.p > peak) peak = s.p;
      const dropPct = ((peak - p) / peak) * 100;
      if (dropPct >= DROP_PCT && !dropLatch[key]) {
        dropLatch[key] = true;
        alert(
          "Gate " + els[key].name +
          "\\n5分钟内最高 " + fmt(peak, els[key].digits) +
          "\\n现价 " + fmt(p, els[key].digits) +
          "\\n回落 " + dropPct.toFixed(2) + "%"
        );
      } else if (dropPct < DROP_RESET_PCT) {
        dropLatch[key] = false;
      }
    }

    function refreshAge() {
      if (!lastOkAt) {
        topAgeEl.textContent = "";
        return;
      }
      const sec = Math.max(0, Math.floor((Date.now() - lastOkAt) / 1000));
      topAgeEl.textContent = sec < 2 ? "刚刚" : sec + "秒前";
      topBarEl.classList.toggle("stale", Date.now() - lastOkAt > STALE_MS);
    }

    async function tick() {
      const mySeq = ++reqSeq;
      if (abortCtl) abortCtl.abort();
      abortCtl = new AbortController();
      const signal = abortCtl.signal;
      try {
        const r = await fetch("/api/ticker?_=" + Date.now(), {
          cache: "no-store",
          signal,
          headers: { "Cache-Control": "no-cache" },
        });
        const data = await r.json();
        if (!r.ok) throw new Error(data.error || r.statusText);
        if (mySeq !== reqSeq) return;
        errEl.hidden = true;
        paint("btc", data.btc);
        paint("eth", data.eth);
        paintRatio(data.btc, data.eth);
        document.title = fmt(data.btc.last, 1) + " · " + fmt(data.eth.last, 2);
        const t = new Date();
        updatedEl.textContent = "更新于 " + t.toLocaleTimeString("zh-CN");
        lastOkAt = data.updated_at ? data.updated_at * 1000 : t.getTime();
        topBarEl.classList.remove("stale");
        refreshAge();
      } catch (e) {
        if (e && e.name === "AbortError") return;
        if (mySeq !== reqSeq) return;
        errEl.hidden = false;
        errEl.textContent = String(e.message || e);
        refreshAge();
      }
    }

    function loop() {
      tick().finally(() => setTimeout(loop, """ + str(REFRESH_MS) + """));
    }

    loop();
    setInterval(refreshAge, 1000);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") tick();
    });
    window.addEventListener("focus", () => tick());
  </script>
</body>
</html>
"""


def _get_json(url: str, timeout: float = 6, retries: int = 2):
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "btc_gate_price_web/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if not data:
                raise ValueError("empty response")
            return data
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, OSError) as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(0.2)
    assert last_err is not None
    raise last_err


def _midnight_ts() -> int:
    now = datetime.now(TZ8)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp())


def _session_stats(rows: list[tuple[int, float, float, float]]) -> dict:
    if not rows:
        raise ValueError("no candles since midnight")
    rows.sort()
    open_px = rows[0][3]
    return {
        "open": open_px,
        "high": max(item[1] for item in rows),
        "low": min(item[2] for item in rows),
    }


def _btc_session(candles, midnight: int) -> dict:
    rows = []
    for candle in candles:
        ts = int(candle[0])
        if ts >= midnight:
            rows.append((ts, float(candle[3]), float(candle[4]), float(candle[5])))
    return _session_stats(rows)


def _eth_session(candles, midnight: int) -> dict:
    rows = []
    for candle in candles:
        ts = int(candle["t"])
        if ts >= midnight:
            rows.append((ts, float(candle["h"]), float(candle["l"]), float(candle["o"])))
    return _session_stats(rows)


def _refresh_sessions() -> None:
    midnight = _midnight_ts()
    btc_f = _pool.submit(_get_json, BTC_HOUR_URL, 8, 2)
    eth_f = _pool.submit(_get_json, ETH_HOUR_URL, 8, 2)
    _session_cache["btc"] = _btc_session(btc_f.result(), midnight)
    _session_cache["eth"] = _eth_session(eth_f.result(), midnight)
    _session_cache["at"] = time.monotonic()


def _session_loop() -> None:
    while True:
        try:
            _refresh_sessions()
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, OSError, KeyError):
            pass
        time.sleep(60)


def _apply_session(quote: dict, session: dict) -> None:
    last = float(quote["last"])
    open_px = session["open"]
    quote["session_open"] = open_px
    quote["session_high"] = max(session["high"], last)
    quote["session_low"] = min(session["low"], last)
    quote["session_change"] = (last - open_px) / open_px * 100 if open_px else 0


def fetch_quotes() -> dict:
    btc_f = _pool.submit(_get_json, BTC_TICKER_URL, 4, 1)
    eth_f = _pool.submit(_get_json, ETH_TICKER_URL, 4, 1)
    btc = btc_f.result()[0]
    eth = eth_f.result()[0]
    if _session_cache["btc"]:
        _apply_session(btc, _session_cache["btc"])
    if _session_cache["eth"]:
        _apply_session(eth, _session_cache["eth"])
    return {"btc": btc, "eth": eth}


def _overlay_trade(key: str, quote: dict) -> None:
    price = _trade_px[key]
    if price and time.time() - _trade_at[key] < 5:
        quote["last"] = price
        session = _session_cache.get(key)
        if session:
            _apply_session(quote, session)


def _store_quotes(data: dict) -> None:
    with _quote_lock:
        _overlay_trade("btc", data["btc"])
        _overlay_trade("eth", data["eth"])
        _quote_cache["data"] = data
        _quote_cache["at"] = time.time()


def _apply_trade(key: str, price: str) -> None:
    with _quote_lock:
        _trade_px[key] = price
        _trade_at[key] = time.time()
        data = _quote_cache["data"]
        base = {"btc": {}, "eth": {}} if not data else data
        quote = dict(base.get(key) or {})
        quote["last"] = price
        session = _session_cache.get(key)
        if session:
            try:
                _apply_session(quote, session)
            except (TypeError, ValueError, KeyError):
                pass
        updated = {
            "btc": dict(base.get("btc") or {}),
            "eth": dict(base.get("eth") or {}),
        }
        updated[key] = quote
        if not updated["btc"].get("last") or not updated["eth"].get("last"):
            return
        _quote_cache["data"] = updated
        _quote_cache["at"] = time.time()


def _quote_loop() -> None:
    while True:
        started = time.monotonic()
        try:
            _store_quotes(fetch_quotes())
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, OSError, KeyError):
            pass
        time.sleep(max(0.2, 3 - (time.monotonic() - started)))


def _ws_send(sock, opcode: int, payload: bytes = b"") -> None:
    mask = os.urandom(4)
    header = bytearray([0x80 | opcode])
    size = len(payload)
    if size < 126:
        header.append(0x80 | size)
    elif size < 65536:
        header.append(0x80 | 126)
        header += struct.pack("!H", size)
    else:
        header.append(0x80 | 127)
        header += struct.pack("!Q", size)
    header += mask
    sock.sendall(bytes(header) + bytes(b ^ mask[i & 3] for i, b in enumerate(payload)))


def _ws_connect(host: str, path: str):
    raw = socket.create_connection((host, 443), timeout=10)
    sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall(
        (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode()
    )
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("websocket handshake closed")
        data += chunk
    status = data.split(b"\r\n", 1)[0]
    if b" 101 " not in status:
        raise ConnectionError(status.decode("ascii", "replace"))
    return sock, bytearray(data.split(b"\r\n\r\n", 1)[1])


def _ws_recv(sock, buf: bytearray):
    while True:
        if len(buf) >= 2:
            first = buf[1] & 0x7F
            offset = 2
            ready = True
            if first == 126:
                if len(buf) < 4:
                    ready = False
                else:
                    first = struct.unpack("!H", buf[2:4])[0]
                    offset = 4
            elif first == 127:
                if len(buf) < 10:
                    ready = False
                else:
                    first = struct.unpack("!Q", buf[2:10])[0]
                    offset = 10
            if ready and len(buf) >= offset + first:
                payload = bytes(buf[offset:offset + first])
                opcode = buf[0] & 0x0F
                del buf[:offset + first]
                return opcode, payload
        chunk = sock.recv(65536)
        if not chunk:
            raise ConnectionError("websocket closed")
        buf += chunk


def _on_spot_trade(message: dict) -> None:
    if message.get("channel") != "spot.trades" or message.get("event") != "update":
        return
    price = (message.get("result") or {}).get("price")
    if price:
        _apply_trade("btc", price)


def _on_eth_trade(message: dict) -> None:
    if message.get("channel") != "futures.trades" or message.get("event") != "update":
        return
    result = message.get("result") or []
    if isinstance(result, dict):
        result = [result]
    price = None
    for item in result:
        if item.get("price"):
            price = item["price"]
    if price:
        _apply_trade("eth", price)


def _ws_loop(host: str, path: str, subscribe: dict, ping_channel: str, on_message) -> None:
    while True:
        try:
            sock, buf = _ws_connect(host, path)
            sock.settimeout(20)
            _ws_send(sock, 1, json.dumps(subscribe).encode())
            last_ping = time.monotonic()
            while True:
                if time.monotonic() - last_ping > 15:
                    _ws_send(
                        sock,
                        1,
                        json.dumps({"time": int(time.time()), "channel": ping_channel}).encode(),
                    )
                    last_ping = time.monotonic()
                try:
                    opcode, payload = _ws_recv(sock, buf)
                except socket.timeout:
                    continue
                if opcode == 0x9:
                    _ws_send(sock, 0xA, payload)
                    continue
                if opcode == 0x8:
                    break
                if opcode == 0x1 and payload:
                    on_message(json.loads(payload.decode()))
            sock.close()
        except (OSError, ConnectionError, json.JSONDecodeError, ValueError, TimeoutError, KeyError):
            time.sleep(1)


def _spot_trade_loop() -> None:
    _ws_loop(
        "api.gateio.ws",
        "/ws/v4/",
        {
            "time": int(time.time()),
            "channel": "spot.trades",
            "event": "subscribe",
            "payload": ["BTC_USDT"],
        },
        "spot.ping",
        _on_spot_trade,
    )


def _eth_trade_loop() -> None:
    _ws_loop(
        "fx-ws.gateio.ws",
        "/v4/ws/usdt",
        {
            "time": int(time.time()),
            "channel": "futures.trades",
            "event": "subscribe",
            "payload": ["ETH_USDT"],
        },
        "futures.ping",
        _on_eth_trade,
    )


def pick_port(start: int = DEFAULT_PORT) -> int:
    for port in range(start, start + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        return

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return

    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if not path.startswith("/api/"):
            self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/ticker":
            with _quote_lock:
                data = _quote_cache["data"]
                updated_at = _quote_cache["at"]
            if not data:
                msg = json.dumps({"error": "行情加载中"}).encode("utf-8")
                self._send(503, msg, "application/json; charset=utf-8")
                return
            payload = {"btc": data["btc"], "eth": data["eth"], "updated_at": updated_at}
            self._send(200, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")
            return
        self._send(404, b"not found", "text/plain")


def main() -> None:
    port = pick_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"Gate BTC 现货 + ETH 永续: {url}")
    threading.Thread(target=_session_loop, daemon=True).start()
    threading.Thread(target=_quote_loop, daemon=True).start()
    threading.Thread(target=_spot_trade_loop, daemon=True).start()
    threading.Thread(target=_eth_trade_loop, daemon=True).start()
    threading.Thread(target=lambda: webbrowser.open(url), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
        server.shutdown()


if __name__ == "__main__":
    main()
