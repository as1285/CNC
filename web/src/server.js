/**
 * 小屏网页服务。只监听本目录配置，不导入桌面程序。
 * 同一进程同时只保持一条小屏 gRPC。
 */
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

import { WebSocketServer } from "ws";

import { createBackgroundWrites } from "./background-writes.js";
import { NAV_GROUPS, PAGES } from "./catalog.js";
import { createCloudJobs } from "./cloud.js";
import { createOtaPush } from "./ota-push.js";
import { ScreenLink } from "./screen-link.js";
import { sendFile } from "./static-files.js";
import { openStore, shouldStoreRx } from "./store.js";
import { convertTool } from "./tools.js";
import { openWebLog } from "./web-log.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const PUBLIC = path.join(ROOT, "public");
const CLIENT_MODULES = new Set([
  "params.js",
  "versions.js",
  "tool-setting.js",
  "magazine-coords.js",
  "feed-override.js",
  "checklist-suite.js",
  "motion.js",
  "tool-scenarios.js",
  "wifi-stability.js",
  "homing.js",
  "fourth-axis.js",
  "z-stress.js",
  "regression.js",
  "machine-info.js",
  "toolbar.js",
  "rx-buffer.js",
]);
const LOG_LINES_PER_POST = 1000;
const LOG_LINE_LIMIT = 8000;
const SOCKET_PING_MS = 30000;
/** 某个浏览器收不动时，积压超过这个量就断开它，由页面自己重连。 */
const SOCKET_BACKLOG_LIMIT = 8 * 1024 * 1024;

export function loadConfig() {
  const example = JSON.parse(fs.readFileSync(path.join(ROOT, "config.example.json"), "utf8"));
  const localPath = path.join(ROOT, "config.json");
  const local = fs.existsSync(localPath)
    ? JSON.parse(fs.readFileSync(localPath, "utf8"))
    : {};
  const config = {
    ...example,
    ...local,
    mysql: { ...(example.mysql || {}), ...(local.mysql || {}) },
  };
  if (process.env.LISTEN_HOST) {
    config.listenHost = process.env.LISTEN_HOST;
  }
  if (process.env.LISTEN_PORT) {
    config.listenPort = Number(process.env.LISTEN_PORT);
  }
  if (process.env.ACCESS_TOKEN != null && process.env.ACCESS_TOKEN !== "") {
    config.accessToken = process.env.ACCESS_TOKEN;
  }
  if (process.env.LOG_DIR) {
    config.logDir = process.env.LOG_DIR;
  }
  config.mysql = {
    ...config.mysql,
    ...(process.env.MYSQL_HOST ? { host: process.env.MYSQL_HOST } : {}),
    ...(process.env.MYSQL_PORT ? { port: Number(process.env.MYSQL_PORT) } : {}),
    ...(process.env.MYSQL_USER ? { user: process.env.MYSQL_USER } : {}),
    ...(process.env.MYSQL_PASSWORD != null ? { password: process.env.MYSQL_PASSWORD } : {}),
    ...(process.env.MYSQL_DATABASE ? { database: process.env.MYSQL_DATABASE } : {}),
  };
  return config;
}

function tokenOf(req) {
  const header = req.headers.authorization || "";
  if (header.startsWith("Bearer ")) {
    return header.slice(7).trim();
  }
  const url = new URL(req.url, "http://127.0.0.1");
  return url.searchParams.get("token") || "";
}

function sendJson(res, status, body) {
  const raw = JSON.stringify(body);
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": Buffer.byteLength(raw),
  });
  res.end(raw);
}

function readJson(req, max = 65536) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on("data", (chunk) => {
      size += chunk.length;
      if (size > max) {
        reject(new Error("请求体过大"));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      if (!chunks.length) {
        resolve({});
        return;
      }
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString("utf8")));
      } catch {
        reject(new Error("请求体不是 JSON"));
      }
    });
    req.on("error", reject);
  });
}

function openFolder(folder) {
  const target = String(folder || "").trim();
  if (!target) {
    throw new Error("设备列表路径为空");
  }
  if (process.platform === "win32") {
    spawn("explorer", [target], { windowsHide: true, detached: true, stdio: "ignore" }).unref();
    return;
  }
  const command = process.platform === "darwin" ? "open" : "xdg-open";
  spawn(command, [target], { detached: true, stdio: "ignore" }).unref();
}

function serveModule(req, res) {
  const url = new URL(req.url, "http://127.0.0.1");
  const name = path.basename(url.pathname);
  if (!CLIENT_MODULES.has(name) || !sendFile(req, res, path.join(ROOT, "src", name))) {
    sendJson(res, 404, { ok: false, message: "模块不存在" });
  }
}

function serveStatic(req, res) {
  const url = new URL(req.url, "http://127.0.0.1");
  const name = url.pathname === "/" ? "index.html" : path.basename(url.pathname);
  if (!sendFile(req, res, path.join(PUBLIC, name))) {
    sendJson(res, 404, { ok: false, message: "页面不存在" });
  }
}

/** 请求头只能放 ASCII，网页把口令编码后再发。 */
function decoded(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

/** 比较口令；耗时不随猜中的位数变化。 */
function sameToken(given, expected) {
  const digest = (text) => crypto.createHash("sha256").update(String(text)).digest();
  return crypto.timingSafeEqual(digest(given), digest(expected));
}

/**
 * 急停和缓停：不进指令队列，立即写给小屏。
 * 记账放到后台，数据库没起来也不影响回应速度。
 */
function sendStop(res, ctx, command, name) {
  let wire;
  try {
    wire = ctx.link.sendText(command);
  } catch (err) {
    sendJson(res, 400, { ok: false, message: err.message || `${name}发送失败` });
    return;
  }
  sendJson(res, 200, { ok: true, message: `已发送${name}` });
  ctx.broadcast({ type: "log", level: "warning", text: `已发送${name} ${wire.replace(/\n/g, "\\n")}` });
  const { host } = ctx.link.snapshot();
  ctx.writes.add(() => ctx.store.addEvent({ host, page: "header", kind: "tx", level: "warning", text: command }));
}

async function handleApi(req, res, ctx) {
  const url = new URL(req.url, "http://127.0.0.1");
  if (req.method === "GET" && url.pathname === "/api/meta") {
    sendJson(res, 200, { needToken: Boolean(ctx.config.accessToken) });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/pages") {
    sendJson(res, 200, { pages: PAGES, groups: NAV_GROUPS });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/tools") {
    const body = await readJson(req);
    try {
      sendJson(res, 200, { ok: true, result: convertTool(body.op, body.input, { motor: body.motor }) });
    } catch (err) {
      sendJson(res, 400, { ok: false, message: err.message || "换算失败" });
    }
    return;
  }
  if (!ctx.authorized(req)) {
    sendJson(res, 401, { ok: false, message: "访问口令不正确" });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/log") {
    sendJson(res, 200, { ok: true, name: ctx.webLog.name, hint: ctx.webLog.hint });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/log") {
    const body = await readJson(req, 4 * 1024 * 1024);
    const source = Array.isArray(body.lines) ? body.lines : [body.line];
    const lines = source.map((line) => String(line || "").replace(/\s+/g, " ").trim()).filter(Boolean);
    if (!lines.length) {
      sendJson(res, 400, { ok: false, message: "日志为空" });
      return;
    }
    if (lines.length > LOG_LINES_PER_POST || lines.some((line) => line.length > LOG_LINE_LIMIT)) {
      sendJson(res, 400, { ok: false, message: "日志过长" });
      return;
    }
    await ctx.webLog.append(lines);
    sendJson(res, 200, { ok: true });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/log/export") {
    await ctx.webLog.flush();
    res.writeHead(200, {
      "Content-Type": "text/plain; charset=utf-8",
      "Content-Disposition": `attachment; filename="${ctx.webLog.name}"`,
    });
    fs.createReadStream(ctx.webLog.file).on("error", () => res.destroy()).pipe(res);
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/cloud/meta") {
    try {
      sendJson(res, 200, { ok: true, ...(await ctx.cloud.meta()) });
    } catch (err) {
      sendJson(res, 400, { ok: false, message: err.message || "云端配置读取失败" });
    }
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/cloud/expected") {
    const body = await readJson(req);
    try {
      await ctx.cloud.saveExpected(body.prefix, body.expected);
      sendJson(res, 200, { ok: true, message: "对比版本已保存" });
    } catch (err) {
      sendJson(res, 400, { ok: false, message: err.message || "保存失败" });
    }
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/cloud/query") {
    const body = await readJson(req);
    try {
      sendJson(res, 200, { ok: true, ...(await ctx.cloud.query(body.sn)) });
    } catch (err) {
      sendJson(res, 400, { ok: false, message: err.message || "查询失败" });
    }
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/cloud/job") {
    const body = await readJson(req);
    try {
      sendJson(res, 200, { ok: true, ...(await ctx.cloud.start(body.op, body)) });
    } catch (err) {
      sendJson(res, 400, { ok: false, message: err.message || "任务启动失败" });
    }
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/cloud/job") {
    const job = ctx.cloud.get(url.searchParams.get("id") || "");
    if (!job) {
      sendJson(res, 404, { ok: false, message: "任务不存在" });
      return;
    }
    sendJson(res, 200, { ok: true, ...job });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/cloud/cancel") {
    ctx.cloud.cancel();
    sendJson(res, 200, { ok: true, message: "已停止" });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/ota-push") {
    const body = await readJson(req);
    try {
      const result = await ctx.otaPush.call(String(body.op || ""), body);
      sendJson(res, 200, { ok: true, ...(result || {}) });
    } catch (err) {
      sendJson(res, 400, { ok: false, message: err.message || "推送失败" });
    }
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/cloud/open-folder") {
    try {
      const meta = await ctx.cloud.meta();
      openFolder(path.dirname(meta.csv_path || ""));
      sendJson(res, 200, { ok: true, message: "已打开设备列表所在文件夹" });
    } catch (err) {
      sendJson(res, 400, { ok: false, message: err.message || "无法打开文件夹" });
    }
    return;
  }
  if (url.pathname.startsWith("/api/store")) {
    await handleStore(req, res, url, ctx);
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/session") {
    sendJson(res, 200, { ok: true, ...ctx.publicState() });
    return;
  }
  if (req.method === "GET" && url.pathname === "/api/connections") {
    try {
      sendJson(res, 200, { ok: true, connections: await ctx.store.listConnections() });
    } catch (err) {
      sendJson(res, 400, { ok: false, message: err.message || "连接记录读取失败" });
    }
    return;
  }
  if (req.method === "DELETE" && url.pathname === "/api/connections") {
    try {
      sendJson(res, 200, { ok: await ctx.store.deleteDevice(url.searchParams.get("id")) });
    } catch (err) {
      sendJson(res, 400, { ok: false, message: err.message || "连接记录删除失败" });
    }
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/connect") {
    const body = await readJson(req);
    const result = await ctx.enqueue(() => ctx.link.connect({
      host: body.host,
      password: body.password,
      port: body.port || 65002,
    }));
    ctx.broadcast({ type: "log", level: result.ok ? "info" : "warning", text: result.message });
    // 先让所有页面看到连接结果，再写数据库
    ctx.broadcastState();
    if (result.ok) {
      try {
        result.connection = await ctx.store.recordConnection({
          host: body.host,
          port: body.port || 65002,
          password: body.password,
          label: body.label,
        });
      } catch (err) {
        result.saved = false;
        result.saveError = err.message || "连接记录写入失败";
        ctx.broadcast({ type: "log", level: "warning", text: `连接已成功，但未写入数据库: ${result.saveError}` });
      }
    }
    sendJson(res, result.ok ? 200 : 400, result);
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/disconnect") {
    await ctx.enqueue(() => ctx.link.close());
    ctx.writes.add(() => ctx.store.endSession());
    ctx.broadcast({ type: "log", level: "info", text: "小屏 gRPC 已断开" });
    ctx.broadcastState();
    sendJson(res, 200, { ok: true, message: "小屏 gRPC 已断开" });
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/command") {
    const body = await readJson(req);
    const lines = String(body.command || "").split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    if (!lines.length) {
      sendJson(res, 400, { ok: false, message: "指令为空" });
      return;
    }
    const sent = [];
    try {
      await ctx.enqueue(async () => {
        for (const line of lines) {
          sent.push(ctx.link.sendText(line));
        }
      });
    } catch (err) {
      sendJson(res, 400, { ok: false, message: err.message || "发送失败" });
      return;
    }
    for (const wire of sent) {
      ctx.broadcast({ type: "log", level: "info", text: `已发送 ${wire.replace(/\n/g, "\\n")}` });
    }
    sendJson(res, 200, { ok: true, sent });
    const { host } = ctx.link.snapshot();
    // 状态查询 ? 由自动测试成批发出，和周期状态一样不入库
    for (const line of lines.filter((item) => item !== "?")) {
      ctx.writes.add(() => ctx.store.addEvent({ host, page: body.page, kind: "tx", text: line }));
      ctx.writes.add(() => ctx.store.savePageData({
        page: body.page || "command",
        host,
        kind: "command",
        title: line.slice(0, 120),
        body: { command: line },
      }));
    }
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/estop") {
    sendStop(res, ctx, "0x18", "急停");
    return;
  }
  if (req.method === "POST" && url.pathname === "/api/soft-stop") {
    sendStop(res, ctx, "0x19", "缓停");
    return;
  }
  sendJson(res, 404, { ok: false, message: "接口不存在" });
}

async function handleStore(req, res, url, ctx) {
  const store = ctx.store;
  try {
    if (req.method === "GET" && url.pathname === "/api/store/devices") {
      const paging = url.searchParams.has("limit") || url.searchParams.has("offset");
      if (!paging) {
        sendJson(res, 200, { ok: true, devices: await store.listDevices() });
        return;
      }
      const page = await store.listDevices({
        limit: url.searchParams.get("limit"),
        offset: url.searchParams.get("offset"),
      });
      sendJson(res, 200, { ok: true, devices: page.rows, total: page.total });
      return;
    }
    if (req.method === "POST" && url.pathname === "/api/store/devices") {
      const body = await readJson(req);
      sendJson(res, 200, { ok: true, device: await store.saveDevice(body) });
      return;
    }
    if (req.method === "DELETE" && url.pathname === "/api/store/devices") {
      sendJson(res, 200, { ok: await store.deleteDevice(url.searchParams.get("id")) });
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/store/events") {
      const page = await store.listEvents({
        host: url.searchParams.get("host") || "",
        limit: url.searchParams.get("limit"),
        offset: url.searchParams.get("offset"),
      });
      sendJson(res, 200, { ok: true, events: page.rows, total: page.total });
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/store/records") {
      const page = await store.listRecords({
        host: url.searchParams.get("host") || "",
        limit: url.searchParams.get("limit"),
        offset: url.searchParams.get("offset"),
      });
      sendJson(res, 200, { ok: true, records: page.rows, total: page.total });
      return;
    }
    if (req.method === "POST" && url.pathname === "/api/store/records") {
      const body = await readJson(req);
      sendJson(res, 200, { ok: true, id: await store.addRecord(body) });
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/store/snapshots") {
      const row = await store.readSnapshot(url.searchParams.get("host") || "", url.searchParams.get("kind") || "");
      sendJson(res, row ? 200 : 404, row ? { ok: true, ...row } : { ok: false, message: "还没有这份快照" });
      return;
    }
    if (req.method === "POST" && url.pathname === "/api/store/snapshots") {
      const body = await readJson(req, 262144);
      sendJson(res, 200, { ok: true, ...(await store.saveSnapshot(body)) });
      return;
    }
    if (req.method === "POST" && url.pathname === "/api/store/screen-sn") {
      const body = await readJson(req);
      sendJson(res, 200, { ok: true, device: await store.bindScreenSn(body) });
      return;
    }
    if (req.method === "POST" && url.pathname === "/api/store/cloud-queries") {
      const body = await readJson(req, 262144);
      sendJson(res, 200, { ok: true, id: await store.addCloudQuery(body) });
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/store/cloud-queries") {
      const page = await store.listCloudQueries({
        limit: url.searchParams.get("limit"),
        offset: url.searchParams.get("offset"),
      });
      sendJson(res, 200, { ok: true, queries: page.rows, total: page.total });
      return;
    }
    if (req.method === "POST" && url.pathname === "/api/store/cloud-compares") {
      const body = await readJson(req, 262144);
      sendJson(res, 200, { ok: true, id: await store.addCloudCompare(body) });
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/store/cloud-compares") {
      const page = await store.listCloudCompares({
        limit: url.searchParams.get("limit"),
        offset: url.searchParams.get("offset"),
      });
      sendJson(res, 200, { ok: true, compares: page.rows, total: page.total });
      return;
    }
    if (req.method === "GET" && url.pathname === "/api/store/page-data") {
      const page = await store.listPageData({
        page: url.searchParams.get("page") || "",
        limit: url.searchParams.get("limit"),
        offset: url.searchParams.get("offset"),
      });
      sendJson(res, 200, { ok: true, rows: page.rows, total: page.total });
      return;
    }
    if (req.method === "POST" && url.pathname === "/api/store/page-data") {
      const body = await readJson(req, 262144);
      sendJson(res, 200, { ok: true, id: await store.savePageData(body) });
      return;
    }
    sendJson(res, 404, { ok: false, message: "接口不存在" });
  } catch (err) {
    if (!res.headersSent) {
      sendJson(res, 400, { ok: false, message: err.message || "保存失败" });
    }
  }
}

export function createApp(config) {
  const link = new ScreenLink();
  const store = openStore(config.mysql || {});
  const webLog = openWebLog(config.logDir || path.resolve(ROOT, "..", "log"));
  const writes = createBackgroundWrites();
  const sockets = new Set();
  let chain = Promise.resolve();

  function enqueue(task) {
    const run = chain.then(task, task);
    chain = run.then(() => {}, () => {});
    return run;
  }

  function broadcast(message) {
    const raw = JSON.stringify(message);
    for (const socket of sockets) {
      if (socket.readyState !== 1) {
        continue;
      }
      if (socket.bufferedAmount > SOCKET_BACKLOG_LIMIT) {
        socket.terminate();
        continue;
      }
      socket.send(raw);
    }
  }

  function publicState() {
    return { ...link.snapshot(), needToken: Boolean(config.accessToken) };
  }

  function broadcastState() {
    broadcast({ type: "state", ...publicState() });
  }

  function authorized(req) {
    if (!config.accessToken) {
      return true;
    }
    const given = tokenOf(req);
    return sameToken(given, config.accessToken) || sameToken(decoded(given), config.accessToken);
  }

  link.onRx = (text) => {
    broadcast({ type: "rx", text });
    if (shouldStoreRx(text)) {
      const { host } = link.snapshot();
      writes.add(() => store.addEvent({ host, kind: "rx", text }));
    }
  };
  link.onLost = (message) => {
    writes.add(() => store.endSession());
    broadcast({ type: "log", level: "warning", text: message });
    broadcastState();
  };

  const ctx = {
    config,
    link,
    enqueue,
    broadcast,
    broadcastState,
    authorized,
    publicState,
    cloud: createCloudJobs(),
    otaPush: createOtaPush(),
    store,
    webLog,
    writes,
  };
  const server = http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, "http://127.0.0.1");
      if (url.pathname.startsWith("/mod/")) {
        serveModule(req, res);
        return;
      }
      if (url.pathname.startsWith("/api/")) {
        // 只收 JSON：别的网站借操作员浏览器发来的跨站请求带不了这个类型
        if (req.method === "POST" && !/^application\/json\b/i.test(req.headers["content-type"] || "")) {
          sendJson(res, 415, { ok: false, message: "请求类型须为 application/json" });
          return;
        }
        await handleApi(req, res, ctx);
        return;
      }
      if (req.method === "GET") {
        serveStatic(req, res);
        return;
      }
      sendJson(res, 405, { ok: false, message: "方法不允许" });
    } catch (err) {
      if (!res.headersSent) {
        sendJson(res, 400, { ok: false, message: err.message || "请求失败" });
      }
    }
  });

  const wss = new WebSocketServer({ noServer: true });
  server.on("upgrade", (req, socket, head) => {
    if (!req.url.startsWith("/ws")) {
      socket.destroy();
      return;
    }
    if (!authorized(req)) {
      socket.write("HTTP/1.1 401 Unauthorized\r\n\r\n");
      socket.destroy();
      return;
    }
    wss.handleUpgrade(req, socket, head, (ws) => {
      sockets.add(ws);
      ws.alive = true;
      ws.on("pong", () => {
        ws.alive = true;
      });
      ws.on("error", () => ws.terminate());
      ws.send(JSON.stringify({ type: "state", ...publicState() }));
      ws.on("close", () => sockets.delete(ws));
    });
  });
  // 断网或合盖的浏览器不会正常关闭，靠心跳清掉
  const pingTimer = setInterval(() => {
    for (const ws of sockets) {
      if (!ws.alive) {
        ws.terminate();
        continue;
      }
      ws.alive = false;
      ws.ping();
    }
  }, SOCKET_PING_MS);
  pingTimer.unref();
  server.on("close", () => clearInterval(pingTimer));
  return { server, link, store, webLog, wss, sockets, writes };
}

function isMainModule() {
  const entry = process.argv[1];
  if (!entry) {
    return false;
  }
  return import.meta.url === pathToFileURL(path.resolve(entry)).href;
}

if (isMainModule()) {
  const config = loadConfig();
  const { server, link, store, webLog, writes } = createApp(config);
  server.listen(config.listenPort, config.listenHost, () => {
    const where = `http://${config.listenHost}:${config.listenPort}`;
    console.log(`小屏网页服务已启动 ${where}`);
    store.ready().then(() => {
      const mysqlConfig = config.mysql || {};
      console.log(`MySQL 已连接 ${mysqlConfig.host || "127.0.0.1"}:${mysqlConfig.port || 3306}/${mysqlConfig.database || "cnc_screen"}`);
    }).catch((err) => {
      console.error(`MySQL 不可用: ${err.message}`);
    });
    if (config.listenHost !== "127.0.0.1" && !config.accessToken) {
      console.warn("当前监听非本机且未设置 accessToken，车间网内可直接下发指令");
    }
  });
  let stopping = false;
  async function shutdown() {
    if (stopping) {
      return;
    }
    stopping = true;
    // 数据库没响应时也要按时退出
    setTimeout(() => process.exit(0), 3000).unref();
    await link.close();
    writes.add(() => store.endSession());
    await Promise.allSettled([writes.idle(), webLog.flush()]);
    await store.close().catch(() => {});
    process.exit(0);
  }
  // docker compose down 发的是 SIGTERM
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}
