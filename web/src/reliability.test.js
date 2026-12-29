/** 联调可靠性：长时间收包、数据库不可用、访问口令、静态资源缓存。 */
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { createBackgroundWrites } from "./background-writes.js";
import { RxBuffer } from "./rx-buffer.js";
import { createApp } from "./server.js";
import { openWebLog } from "./web-log.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const JSON_TYPE = { "Content-Type": "application/json" };

async function withApp(config, run) {
  const app = createApp({
    accessToken: "",
    logDir: fs.mkdtempSync(path.join(os.tmpdir(), "cnc-web-log-")),
    ...config,
  });
  await new Promise((resolve) => app.server.listen(0, "127.0.0.1", resolve));
  try {
    await run(app, `http://127.0.0.1:${app.server.address().port}`);
  } finally {
    await app.link.close();
    app.server.closeAllConnections();
    await new Promise((resolve) => app.server.close(resolve));
    await app.store.close();
  }
}

test("回包存满后仍能取到新回包", () => {
  const rx = new RxBuffer(10);
  for (let index = 0; index < 500; index += 1) {
    const mark = rx.mark();
    assert.equal(rx.since(mark), "");
    rx.push(`line ${index}`);
    assert.equal(rx.mark(), mark + 1);
    assert.equal(rx.since(mark), `line ${index}`);
  }
  assert.ok(rx.items.length <= 13);
  assert.equal(rx.findLast((text) => text.endsWith("8")), "line 498");
  assert.equal(rx.findLast((text) => text.endsWith("8"), rx.mark() - 1), "");
  assert.equal(rx.last(2), "line 498\nline 499");
});

test("数据库没有响应时，急停和指令照样立即回应", async () => {
  await withApp({}, async (app, base) => {
    const wires = [];
    const never = () => new Promise(() => {});
    app.link.sendText = (command) => {
      wires.push(command);
      return `${command}\n`;
    };
    app.store.addEvent = never;
    app.store.savePageData = never;
    for (const [url, body] of [["/api/command", { command: "$X" }], ["/api/estop", {}], ["/api/soft-stop", {}]]) {
      const response = await fetch(base + url, {
        method: "POST",
        headers: JSON_TYPE,
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(1000),
      });
      assert.equal(response.status, 200, url);
    }
    assert.deepEqual(wires, ["$X", "0x18", "0x19"]);
  });
});

test("正在连接别的小屏时，急停不排队", async () => {
  await withApp({}, async (app, base) => {
    let finish;
    app.link.connect = () => new Promise((resolve) => {
      finish = resolve;
    });
    app.link.sendText = (command) => `${command}\n`;
    const connecting = fetch(`${base}/api/connect`, { method: "POST", headers: JSON_TYPE, body: "{}" });
    while (!finish) {
      await new Promise((resolve) => setTimeout(resolve, 5));
    }
    const estop = await fetch(`${base}/api/estop`, {
      method: "POST",
      headers: JSON_TYPE,
      body: "{}",
      signal: AbortSignal.timeout(1000),
    });
    assert.equal(estop.status, 200);
    finish({ ok: false, message: "测试结束" });
    await connecting;
  });
});

test("后台记账按顺序执行，出错不中断，积压有上限", async () => {
  const done = [];
  const errors = [];
  const writes = createBackgroundWrites({ limit: 3, onError: (err) => errors.push(err.message) });
  assert.equal(writes.add(async () => done.push(1)), true);
  assert.equal(writes.add(async () => {
    throw new Error("写失败");
  }), true);
  assert.equal(writes.add(async () => done.push(3)), true);
  assert.equal(writes.add(async () => done.push(4)), false);
  await writes.idle();
  assert.deepEqual(done, [1, 3]);
  assert.deepEqual(errors, ["写失败"]);
  assert.equal(writes.add(async () => done.push(5)), true);
  await writes.idle();
  assert.deepEqual(done, [1, 3, 5]);
});

test("日志并发写入不丢行、不乱序", async () => {
  const log = openWebLog(fs.mkdtempSync(path.join(os.tmpdir(), "cnc-web-log-")));
  const expected = Array.from({ length: 300 }, (_, index) => `第 ${index} 行`);
  await Promise.all(expected.map((line) => log.append(line)));
  await log.flush();
  const saved = fs.readFileSync(log.file, "utf8").trim().split("\n").slice(1);
  assert.deepEqual(saved, expected);
});

test("静态资源压缩，没变时不重复下载", async () => {
  await withApp({}, async (_app, base) => {
    const first = await fetch(`${base}/app.js`);
    assert.equal(first.headers.get("content-encoding"), "gzip");
    assert.equal(await first.text(), fs.readFileSync(path.join(ROOT, "public", "app.js"), "utf8"));
    const again = await fetch(`${base}/app.js`, { headers: { "If-None-Match": first.headers.get("etag") } });
    assert.equal(again.status, 304);
  });
});

test("网页引用的模块服务端都放行", async () => {
  await withApp({}, async (_app, base) => {
    const urls = new Set();
    for (const name of ["index.html", "app.js", "api.js", "log-view.js"]) {
      const text = fs.readFileSync(path.join(ROOT, "public", name), "utf8");
      for (const match of text.matchAll(/(?:from |href=|src=)"\.?(\/[\w/-]+\.(?:js|css))"/g)) {
        urls.add(match[1]);
      }
    }
    assert.ok(urls.size >= 18);
    for (const url of urls) {
      assert.equal((await fetch(base + url)).status, 200, url);
    }
  });
});

test("别的网站发来的跨站表单请求不受理", async () => {
  await withApp({}, async (_app, base) => {
    const response = await fetch(`${base}/api/command`, { method: "POST", body: JSON.stringify({ command: "$H" }) });
    assert.equal(response.status, 415);
  });
});

test("中文访问口令可用", async () => {
  await withApp({ accessToken: "车间1%" }, async (_app, base) => {
    const ask = (token) => fetch(`${base}/api/session`, { headers: { Authorization: `Bearer ${token}` } });
    assert.equal((await ask(encodeURIComponent("车间1%"))).status, 200);
    assert.equal((await ask("wrong")).status, 401);
    assert.equal((await ask("")).status, 401);
  });
});
