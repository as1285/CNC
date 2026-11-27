import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn, spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import test from "node:test";

import { WebSocket } from "ws";

import { NAV_GROUPS, PAGES, walkButtons } from "./catalog.js";
import { createApp } from "./server.js";
import { commandToWifiWire } from "./wire.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const HOME_IDS = [
  "host",
  "saved-host",
  "password",
  "connect",
  "disconnect",
  "toolbar",
  "soft-limit",
  "safety-mode",
  "packet-loss",
  "auto-unlock",
  "estop",
  "unlock",
  "soft-stop",
  "home",
  "link-state",
  "nav",
  "page-title",
  "blurb",
  "page",
  "statusline",
  "show-status",
  "log",
  "log-resize",
  "log-file",
  "log-export",
  "log-clear",
  "log-toggle",
  "notice",
  "notice-title",
  "notice-body",
];

function listen(config) {
  const logDir = config.logDir || fs.mkdtempSync(path.join(os.tmpdir(), "cnc-web-log-"));
  const app = createApp({ ...config, logDir });
  return new Promise((resolve) => {
    app.server.listen(0, "127.0.0.1", () => {
      resolve({ ...app, base: `http://127.0.0.1:${app.server.address().port}` });
    });
  });
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function closeQuietly(task, ms) {
  try {
    await Promise.race([Promise.resolve().then(task), delay(ms)]);
  } catch {
    /* 关闭失败不挡住测试进程退出 */
  }
}

async function closeApp(app) {
  if (!app) {
    return;
  }
  for (const socket of [...(app.sockets || [])]) {
    try {
      socket.terminate();
    } catch {
      try {
        socket.close();
      } catch {
        /* 套接字可能已经关掉 */
      }
    }
  }
  try {
    app.wss?.close();
  } catch {
    /* WebSocket 服务可能尚未启动 */
  }
  await closeQuietly(() => app.link?.close?.(), 1000);
  try {
    app.server?.closeAllConnections?.();
  } catch {
    /* 旧运行时可能没有 closeAllConnections */
  }
  await new Promise((resolve) => {
    const timer = setTimeout(resolve, 1000);
    try {
      if (!app.server) {
        clearTimeout(timer);
        resolve();
        return;
      }
      app.server.close(() => {
        clearTimeout(timer);
        resolve();
      });
    } catch {
      clearTimeout(timer);
      resolve();
    }
  });
  await closeQuietly(() => app.store?.close?.(), 2000);
}

async function request(base, pathname, { method = "GET", body, token } = {}) {
  const response = await fetch(base + pathname, {
    method,
    headers: {
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let json = null;
  if (text) {
    try {
      json = JSON.parse(text);
    } catch {
      json = null;
    }
  }
  return { status: response.status, text, json };
}

test("首页包含脚本绑定的节点", () => {
  const html = fs.readFileSync(path.join(ROOT, "public", "index.html"), "utf8");
  for (const id of HOME_IDS) {
    assert.match(html, new RegExp(`id="${id}"`), `首页缺少 #${id}`);
  }
  assert.match(html, /app\.js/);
  assert.match(html, /app\.css/);
});

test("每个分页的区块都能渲染，按钮都能下发", () => {
  const script = fs.readFileSync(path.join(ROOT, "public", "app.js"), "utf8");
  const rendered = new Set([...script.matchAll(/section\.kind === "([^"]+)"/g)].map((match) => match[1]));
  const grouped = new Set(NAV_GROUPS.flatMap((group) => group.ids));
  assert.ok(PAGES.length >= 12);
  for (const page of PAGES) {
    assert.ok(grouped.has(page.id), `${page.title} 不在导航里`);
    assert.ok(page.sections.length > 0, `${page.title} 没有区块`);
    function assertKinds(section, where) {
      if (section.kind) {
        assert.ok(rendered.has(section.kind), `${where} 的 ${section.kind} 没有渲染`);
      }
      assert.ok(section.title, `${page.id} 有未命名区块`);
      for (const panel of section.panels || []) {
        assertKinds(panel, `${where}/${panel.title || "panel"}`);
      }
    }
    for (const section of page.sections) {
      assertKinds(section, page.title);
    }
  }
  const production = PAGES.find((page) => page.id === "production");
  assert.equal(production.layout, "tabs");
  assert.ok(production.sections.length >= 5);
  let buttons = 0;
  for (const button of walkButtons()) {
    buttons += 1;
    assert.ok(commandToWifiWire(button.command).length > 0, button.label);
  }
  assert.ok(buttons > 40);
});

test("服务能打开全部分页并走通页面接口", async () => {
  const app = await listen({
    listenHost: "127.0.0.1",
    listenPort: 0,
    accessToken: "",
    mysql: {
      host: process.env.CNC_MYSQL_HOST || "127.0.0.1",
      port: Number(process.env.CNC_MYSQL_PORT || 3306),
      user: process.env.CNC_MYSQL_USER || "root",
      password: process.env.CNC_MYSQL_PASSWORD || "",
      database: "cnc_screen_test",
    },
  });
  const host = `selftest-${process.pid}.local`;
  try {
    const home = await request(app.base, "/");
    assert.equal(home.status, 200);
    assert.match(home.text, /id="page"/);

    const css = await request(app.base, "/app.css");
    assert.equal(css.status, 200);
    assert.match(css.text, /\.page-tabs\s*\{[^}]*display:\s*flex/);
    assert.match(css.text, /\.page-tabs\s*\{[^}]*flex-wrap:\s*wrap/);
    assert.match(css.text, /\.row,\s*\.actions\s*\{[^}]*display:\s*flex/);
    assert.match(css.text, /\.btn-grid\s*\{[^}]*display:\s*flex/);
    assert.match(css.text, /button\s*\{[^}]*min-height:\s*26px/);
    assert.match(css.text, /\.jog-pad\s*\{[^}]*minmax\(0,\s*1fr\)/);
    assert.doesNotMatch(css.text, /max-width:\s*760px/);

    const script = await request(app.base, "/app.js");
    assert.equal(script.status, 200);
    for (const name of ["params.js", "versions.js", "tool-setting.js", "magazine-coords.js", "feed-override.js", "toolbar.js"]) {
      const mod = await request(app.base, `/mod/${name}`);
      assert.equal(mod.status, 200, name);
      assert.match(mod.text, /export /);
    }
    assert.equal((await request(app.base, "/mod/missing.js")).status, 404);
    assert.equal((await request(app.base, "/no-such-page")).status, 404);

    const meta = await request(app.base, "/api/meta");
    assert.equal(meta.json.needToken, false);
    const session = await request(app.base, "/api/session");
    assert.equal(session.json.ok, true);
    assert.equal(session.json.connected, false);

    const pages = await request(app.base, "/api/pages");
    assert.deepEqual(pages.json.pages.map((page) => page.id), PAGES.map((page) => page.id));
    for (const page of pages.json.pages) {
      assert.equal(typeof page.title, "string");
      assert.ok(page.sections.length > 0, page.id);
    }

    const empty = await request(app.base, "/api/command", { method: "POST", body: { command: "  " } });
    assert.equal(empty.status, 400);
    const offline = await request(app.base, "/api/command", { method: "POST", body: { command: "?", page: "console" } });
    assert.equal(offline.status, 400);
    assert.match(offline.json.message, /未连接/);
    const estop = await request(app.base, "/api/estop", { method: "POST", body: {} });
    assert.equal(estop.status, 400);
    const disconnect = await request(app.base, "/api/disconnect", { method: "POST", body: {} });
    assert.equal(disconnect.json.ok, true);
    assert.equal((await request(app.base, "/api/missing")).status, 404);

    for (const [op, input, expect] of [
      ["crc", "FE FE 04 00 01 18", "08 85"],
      ["hex-ascii", "41 42", "AB"],
      ["ascii-hex", "AB", "41 42"],
      ["hex-dec", "10", "16"],
      ["dec-hex", "16", "10"],
    ]) {
      const tool = await request(app.base, "/api/tools", { method: "POST", body: { op, input } });
      assert.equal(tool.json.ok, true, op);
      assert.match(tool.json.result, new RegExp(expect));
    }
    const badTool = await request(app.base, "/api/tools", { method: "POST", body: { op: "nope", input: "1" } });
    assert.equal(badTool.status, 400);

    const cloud = await request(app.base, "/api/cloud/meta");
    assert.ok(cloud.status === 200 || cloud.status === 400, cloud.text);
    if (cloud.status === 200) {
      assert.equal(cloud.json.ok, true);
      assert.ok(cloud.json.labels);
    }
    const missingJob = await request(app.base, "/api/cloud/job?id=missing");
    assert.equal(missingJob.status, 404);
    const badJob = await request(app.base, "/api/cloud/job", { method: "POST", body: { op: "nope" } });
    assert.equal(badJob.status, 400);
    const cancel = await request(app.base, "/api/cloud/cancel", { method: "POST", body: {} });
    assert.equal(cancel.json.ok, true);
    const ota = await request(app.base, "/api/ota-push", { method: "POST", body: { op: "meta" } });
    assert.ok(ota.status === 200 || ota.status === 400, ota.text);

    const devices = await request(app.base, "/api/store/devices");
    assert.equal(devices.json.ok, true, devices.json?.message || devices.text);
    const saved = await request(app.base, "/api/store/devices", {
      method: "POST",
      body: { host, port: 65002, password: "selftest", label: "全量自测" },
    });
    assert.equal(saved.json.device.host, host);
    const sn = await request(app.base, "/api/store/screen-sn", {
      method: "POST",
      body: { host, port: 65002, sn: "PA-SELFTEST" },
    });
    assert.equal(sn.json.device.sn, "PA-SELFTEST");
    const record = await request(app.base, "/api/store/records", {
      method: "POST",
      body: { host, sn: "PA-SELFTEST", page: "production", title: "全量自测", result: "ok", detail: "通过", payload: { n: 1 } },
    });
    assert.ok(record.json.id > 0);
    const records = await request(app.base, `/api/store/records?host=${encodeURIComponent(host)}&limit=5&offset=0`);
    assert.equal(records.json.records[0].title, "全量自测");
    assert.equal(records.json.records[0].payload.n, 1);
    const snapshot = await request(app.base, "/api/store/snapshots", {
      method: "POST",
      body: { host, kind: "params", body: { 27: "5" } },
    });
    assert.equal(snapshot.json.ok, true);
    const readSnapshot = await request(app.base, `/api/store/snapshots?host=${encodeURIComponent(host)}&kind=params`);
    assert.equal(readSnapshot.json.body["27"], "5");
    const query = await request(app.base, "/api/store/cloud-queries", {
      method: "POST",
      body: { sn: "PA-SELFTEST", status: "ok", message: "自测", devices: [] },
    });
    assert.ok(query.json.id > 0);
    const queries = await request(app.base, "/api/store/cloud-queries?limit=5&offset=0");
    assert.ok(queries.json.queries.some((row) => row.sn === "PA-SELFTEST"));
    const compare = await request(app.base, "/api/store/cloud-compares", {
      method: "POST",
      body: { prefix: "PA-SELF", status: "ok", total: 1, checked: 1, matched: 1, mismatched_sns: [], detail_text: "", expected: {} },
    });
    assert.ok(compare.json.id > 0);
    const compares = await request(app.base, "/api/store/cloud-compares?limit=5&offset=0");
    assert.ok(compares.json.compares.some((row) => row.prefix === "PA-SELF"));
    const events = await request(app.base, `/api/store/events?host=${encodeURIComponent(host)}&limit=5&offset=0`);
    assert.equal(events.json.ok, true);
    const removed = await request(app.base, `/api/store/devices?id=${saved.json.device.id}`, { method: "DELETE" });
    assert.equal(removed.json.ok, true);

    const state = await new Promise((resolve, reject) => {
      const socket = new WebSocket(app.base.replace("http", "ws") + "/ws");
      const timer = setTimeout(() => {
        socket.close();
        reject(new Error("WebSocket 没有初始状态"));
      }, 3000);
      socket.on("message", (data) => {
        clearTimeout(timer);
        socket.close();
        resolve(JSON.parse(String(data)));
      });
      socket.on("error", (err) => {
        clearTimeout(timer);
        reject(err);
      });
    });
    assert.equal(state.type, "state");
    assert.equal(state.connected, false);
  } finally {
    await closeApp(app);
  }
});

test("日志实时写入并可导出 txt", async () => {
  const app = await listen({ listenHost: "127.0.0.1", listenPort: 0, accessToken: "" });
  try {
    const info = await request(app.base, "/api/log");
    assert.equal(info.json.ok, true);
    assert.match(info.json.name, /^web_\d{8}_\d{6}_\d+\.txt$/);
    const empty = await request(app.base, "/api/log", { method: "POST", body: { line: "   " } });
    assert.equal(empty.status, 400);
    const saved = await request(app.base, "/api/log", { method: "POST", body: { line: "14:10:00  自测一行" } });
    assert.equal(saved.json.ok, true);
    const exported = await request(app.base, "/api/log/export");
    assert.equal(exported.status, 200);
    assert.match(exported.text, /小屏网页日志/);
    assert.match(exported.text, /自测一行/);
    assert.match(fs.readFileSync(app.webLog.file, "utf8"), /自测一行/);
  } finally {
    await closeApp(app);
  }
});

test("连接成功记录可列出并删除", async () => {
  const app = await listen({ listenHost: "127.0.0.1", listenPort: 0, accessToken: "" });
  const host = `conn-${process.pid}.local`;
  try {
    const saved = await app.store.recordConnection({ host, port: 65002, password: "abc", label: "顶栏" });
    assert.equal(saved.host, host);
    assert.equal(saved.password, "abc");
    assert.ok(saved.sessionId > 0);
    const listed = await request(app.base, "/api/connections");
    assert.equal(listed.json.ok, true, listed.text);
    const row = listed.json.connections.find((item) => item.host === host);
    assert.equal(row.port, 65002);
    assert.equal(row.label, "顶栏");
    assert.equal(row.lastSeenAt.length > 0, true);
    const removed = await request(app.base, `/api/connections?id=${saved.id}`, { method: "DELETE" });
    assert.equal(removed.json.ok, true);
    const again = await request(app.base, "/api/connections");
    assert.equal(again.json.connections.some((item) => item.host === host), false);
  } finally {
    await closeApp(app);
  }
});

test("每个页面都能把数据写入后端", async () => {
  const app = await listen({ listenHost: "127.0.0.1", listenPort: 0, accessToken: "" });
  try {
    for (const page of PAGES) {
      const saved = await request(app.base, "/api/store/page-data", {
        method: "POST",
        body: { page: page.id, host: "selftest.local", kind: "note", title: page.title, body: { ready: true } },
      });
      assert.equal(saved.json.ok, true, page.id);
      assert.ok(saved.json.id > 0, page.id);
    }
    const listed = await request(app.base, "/api/store/page-data?page=peripheral&limit=5");
    assert.equal(listed.json.ok, true, listed.text);
    assert.equal(listed.json.rows[0].page, "peripheral");
    assert.equal(listed.json.rows[0].body.ready, true);
    const all = await request(app.base, "/api/store/page-data?limit=50");
    assert.ok(all.json.total >= PAGES.length);
  } finally {
    await closeApp(app);
  }
});

test("错误口令不能下发指令或订阅状态", async () => {
  const app = await listen({ listenHost: "127.0.0.1", listenPort: 0, accessToken: "shop-token", mysql: { database: "cnc_screen_test" } });
  try {
    const meta = await request(app.base, "/api/meta");
    assert.equal(meta.json.needToken, true);
    const pages = await request(app.base, "/api/pages");
    assert.equal(pages.status, 200);
    const denied = await request(app.base, "/api/session");
    assert.equal(denied.status, 401);
    const command = await request(app.base, "/api/command", { method: "POST", body: { command: "?" } });
    assert.equal(command.status, 401);
    const logDenied = await request(app.base, "/api/log", { method: "POST", body: { line: "不应写入" } });
    assert.equal(logDenied.status, 401);
    const connectionsDenied = await request(app.base, "/api/connections");
    assert.equal(connectionsDenied.status, 401);
    const allowed = await request(app.base, "/api/session", { token: "shop-token" });
    assert.equal(allowed.json.ok, true);
    const state = await new Promise((resolve, reject) => {
      const socket = new WebSocket(`${app.base.replace("http", "ws")}/ws?token=shop-token`);
      const timer = setTimeout(() => {
        socket.close();
        reject(new Error("带口令的 WebSocket 没有初始状态"));
      }, 3000);
      socket.on("message", (data) => {
        clearTimeout(timer);
        socket.close();
        resolve(JSON.parse(String(data)));
      });
      socket.on("error", (err) => {
        clearTimeout(timer);
        reject(err);
      });
    });
    assert.equal(state.type, "state");
  } finally {
    await closeApp(app);
  }
});

function openBrowser(browser, url) {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "cnc-web-selftest-"));
  const child = spawn(browser, [
    `--user-data-dir=${profile}`,
    "--headless",
    "--disable-gpu",
    "--no-first-run",
    "--disable-extensions",
    "--remote-debugging-port=0",
    url,
  ], { windowsHide: true });
  const ready = new Promise((resolve, reject) => {
    let buffer = "";
    const timer = setTimeout(() => reject(new Error("浏览器没有打开调试端口")), 12000);
    const take = (chunk) => {
      buffer += chunk.toString();
      const match = buffer.match(/127\.0\.0\.1:(\d+)/);
      if (match) {
        clearTimeout(timer);
        resolve(Number(match[1]));
      }
    };
    child.stdout.on("data", take);
    child.stderr.on("data", take);
    child.on("error", (err) => {
      clearTimeout(timer);
      reject(err);
    });
  });
  return { child, profile, ready };
}

function cdpCall(socket) {
  let seq = 0;
  const pending = new Map();
  socket.on("message", (raw) => {
    const message = JSON.parse(String(raw));
    const done = pending.get(message.id);
    if (done) {
      pending.delete(message.id);
      done(message);
    }
  });
  return (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    const timer = setTimeout(() => reject(new Error(`调试指令超时 ${method}`)), 5000);
    pending.set(id, (message) => {
      clearTimeout(timer);
      resolve(message);
    });
    socket.send(JSON.stringify({ id, method, params }));
  });
}

test("无头浏览器能画出全部分页", async (t) => {
  const browser = [
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
    "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  ].find((file) => fs.existsSync(file));
  if (!browser) {
    t.skip("本机没有 Edge 或 Chrome，跳过页面绘制");
    return;
  }
  const app = await listen({
    listenHost: "127.0.0.1",
    listenPort: 0,
    accessToken: "",
    mysql: { database: "cnc_screen_test" },
  });
  const launched = openBrowser(browser, app.base);
  let failure = null;
  try {
    const port = await launched.ready;
    let page = null;
    for (let attempt = 0; attempt < 20 && !page; attempt += 1) {
      const tabs = await fetch(`http://127.0.0.1:${port}/json/list`).then((response) => response.json());
      page = tabs.find((item) => item.type === "page" && item.webSocketDebuggerUrl);
      if (!page) {
        await new Promise((resolve) => setTimeout(resolve, 200));
      }
    }
    assert.ok(page, "浏览器没有打开页面");
    const socket = new WebSocket(page.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      socket.once("open", resolve);
      socket.once("error", reject);
    });
    const call = cdpCall(socket);
    await call("Runtime.enable");
    let painted = [];
    for (let attempt = 0; attempt < 20; attempt += 1) {
      const evaluated = await call("Runtime.evaluate", {
        expression: `[...document.querySelectorAll("#nav button[data-id]")].map((node) => node.dataset.id).join(",")`,
        returnByValue: true,
      });
      const ids = String(evaluated.result?.result?.value || "");
      if (ids.split(",").filter(Boolean).length >= PAGES.length) {
        break;
      }
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    const evaluated = await call("Runtime.evaluate", {
      expression: `(() => {
        const out = [];
        for (const button of document.querySelectorAll("#nav button[data-id]")) {
          button.click();
          const page = document.querySelector("#page");
          out.push({
            id: button.dataset.id,
            title: document.querySelector("#page-title").textContent,
            children: page.children.length,
            tabbed: page.classList.contains("tabbed"),
            tabs: page.querySelectorAll(".page-tabs [role=tab]").length,
            jog: Boolean(page.querySelector(".jog-pad")),
            suite: page.querySelector("[data-suite-start]")?.textContent || "",
            items: [...page.querySelectorAll(".suite-name")].map((node) => node.textContent.trim()).join("|"),
            text: page.innerText.replace(/\\s+/g, " ").trim().slice(0, 180),
          });
        }
        return out;
      })()`,
      returnByValue: true,
    });
    assert.equal(evaluated.result?.exceptionDetails, undefined, JSON.stringify(evaluated.result?.exceptionDetails || {}));
    painted = evaluated.result?.result?.value || [];
    socket.close();
    assert.equal(painted.length, PAGES.length);
    for (const page of PAGES) {
      const drawn = painted.find((item) => item.id === page.id);
      assert.ok(drawn, `没有画出 ${page.title}`);
      assert.equal(drawn.title, page.title, page.id);
      assert.ok(drawn.children > 0, `${page.title} 内容是空的`);
      if (page.layout === "tabs" || page.id === "production") {
        assert.equal(drawn.tabbed, true, page.title);
        assert.ok(drawn.tabs >= page.sections.length, `${page.title} 标签数量不对`);
      }
      if (page.id === "console") {
        assert.equal(drawn.jog, true);
      }
      if (page.id === "checklist") {
        assert.equal(drawn.suite, "开始测试");
        assert.match(drawn.items, /获取sn和小屏固件版本/);
        assert.match(drawn.items, /主轴刀柄自动测试/);
        assert.match(drawn.items, /RFID读写测试/);
        assert.match(drawn.items, /排渣螺杆自动测试/);
      }
    }
  } catch (err) {
    failure = err;
  } finally {
    try {
      launched.child.kill();
      launched.child.unref();
    } catch {
      /* 浏览器可能已经退出 */
    }
    spawnSync("taskkill", ["/PID", String(launched.child.pid), "/T", "/F"], { windowsHide: true, stdio: "ignore" });
    app.server.closeAllConnections?.();
    await Promise.race([
      closeApp(app),
      new Promise((resolve) => setTimeout(resolve, 2000)),
    ]);
    try {
      fs.rmSync(launched.profile, { recursive: true, force: true });
    } catch {
      /* Edge 还占着临时目录时不让清理失败掩盖页面结果 */
    }
  }
  if (failure) {
    throw failure;
  }
});
