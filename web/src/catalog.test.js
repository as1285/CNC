import assert from "node:assert/strict";
import test from "node:test";

import { PAGES, walkButtons } from "./catalog.js";
import { commandToWifiWire } from "./wire.js";

const REQUIRED = [
  "日志",
  "实时指令测试",
  "外设测试",
  "机器",
  "控制台",
  "生产测试",
  "专项测试",
  "点检测试",
  "芯片类型",
  "OTA升级",
  "效率",
  "单板测试",
];

test("桌面顶层页面都有对应网页", () => {
  const titles = PAGES.map((page) => page.title);
  for (const title of REQUIRED) {
    assert.ok(titles.includes(title), `缺少页面 ${title}`);
  }
  assert.equal(new Set(PAGES.map((page) => page.id)).size, PAGES.length);
});

test("每个按钮指令都能编成小屏线上格式", () => {
  const buttons = walkButtons();
  assert.ok(buttons.length > 40);
  for (const button of buttons) {
    const wire = commandToWifiWire(button.command);
    assert.ok(wire.length > 0, button.label);
  }
});

test("点检套件项都列在页面上", () => {
  const page = PAGES.find((item) => item.id === "checklist");
  const section = page.sections.find((item) => item.kind === "checklist");
  assert.equal(section.items.length, 17);
  assert.ok(section.items.includes("5.3换刀过程互锁"));
  assert.ok(section.items.includes("子模块通信丢包率"));
});

test("实时指令含点动停止和急停", () => {
  const commands = walkButtons(PAGES.filter((page) => page.id === "realtime")).map((button) => button.command);
  assert.ok(commands.includes("0x85"));
  assert.ok(commands.includes("0x18"));
});
