import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { PAGES } from "./catalog.js";
import { createApp } from "./server.js";

test("页面接口和首页能打开全部分页", async () => {
  const { server, link } = createApp({
    listenHost: "127.0.0.1",
    listenPort: 0,
    accessToken: "",
    logDir: fs.mkdtempSync(path.join(os.tmpdir(), "cnc-web-log-")),
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  try {
    const base = `http://127.0.0.1:${port}`;
    const html = await fetch(`${base}/`).then((response) => response.text());
    assert.match(html, /id="nav"/);
    assert.match(html, /id="toolbar"/);
    assert.match(html, /id="soft-limit"/);
    assert.match(html, /id="tool-no"/);
    assert.match(html, /id="return-tool"/);
    assert.match(html, /id="quick-cmd"/);
    assert.match(html, /app\.js/);
    const listed = await fetch(`${base}/api/pages`).then((response) => response.json());
    assert.deepEqual(listed.pages.map((page) => page.id), PAGES.map((page) => page.id));
    const script = await fetch(`${base}/app.js`).then((response) => response.text());
    for (const title of ["外设测试", "机器参数", "点检测试", "芯片类型"]) {
      assert.match(JSON.stringify(listed.pages), new RegExp(title));
    }
    assert.match(script, /selectPage/);
    const mod = await fetch(`${base}/mod/params.js`);
    assert.equal(mod.status, 200);
    const crc = await fetch(`${base}/api/tools`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ op: "crc", input: "FE FE 04 00 01 18" }),
    }).then((response) => response.json());
    assert.match(crc.result, /08 85/);
    const css = await fetch(`${base}/app.css`);
    assert.equal(css.status, 200);
  } finally {
    await link.close();
    await new Promise((resolve) => server.close(resolve));
  }
});
