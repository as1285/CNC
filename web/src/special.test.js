import assert from "node:assert/strict";
import test from "node:test";

import { PAGES } from "./catalog.js";
import { parseMpos } from "./motion.js";
import { runHomeOnce } from "./homing.js";
import { parsePacketLoss, regressionView, runRegressionItem } from "./regression.js";
import { formatToolReport, parseTriggerCommands, triggerLabel } from "./tool-scenarios.js";
import { commResponseOk, parseProbeCommands, runWifiStability } from "./wifi-stability.js";
import { deltaVerdict, layer1Verdict, parseToolCycle, runLayer1 } from "./z-stress.js";

function clocked(extra = {}) {
  let now = 0;
  const stop = { requested: false, skip: false, itemAbort: false };
  return {
    stop,
    now: () => now,
    async sleep(ms) {
      now += ms;
    },
    async send(command) {
      extra.onSend?.(command);
      return extra.reply?.(command) ?? "";
    },
    async query() {
      return extra.status?.() ?? "<Ready|MPos:0,0,0>";
    },
    mark: () => extra.mark?.() ?? 0,
    since: (mark) => extra.since?.(mark) ?? "",
  };
}

test("换刀场景能拆触发指令并汇总人工结论", () => {
  assert.deepEqual(parseTriggerCommands("T0/!/~"), ["T0", "!", "~"]);
  assert.equal(triggerLabel("0xb8"), "左喷淋开 (0xB8)");
  assert.equal(triggerLabel("M117"), "开门 (M117)");
  const text = formatToolReport({ R1: "通过", R2: "失败" });
  assert.match(text, /R1\t通过/);
  assert.match(text, /失败 1/);
});

test("WiFi 连断成功一轮，失败即停不再继续", async () => {
  let connected = true;
  const sent = [];
  const ok = await runWifiStability({
    cycles: 2,
    holdSec: 0,
    settleSec: 0,
    intervalSec: 0,
    probes: "?, $I",
    isConnected: () => connected,
    disconnect: async () => {
      connected = false;
      return { ok: true, message: "已断开" };
    },
    connect: async () => {
      connected = true;
      return { ok: true, message: "已连接" };
    },
    send: async (command) => {
      sent.push(command);
      return "<Ready>";
    },
    sleep: async () => {},
    stop: { requested: false },
    log: () => {},
    now: () => Date.now(),
  });
  assert.equal(ok.result, "OK");
  assert.deepEqual(sent, ["?", "$I", "?", "$I"]);
  assert.deepEqual(parseProbeCommands("?, $I"), ["?", "$I"]);
  assert.equal(commResponseOk("").ok, false);

  let connects = 0;
  const failed = await runWifiStability({
    cycles: 3,
    holdSec: 0,
    settleSec: 0,
    intervalSec: 0,
    failFast: true,
    isConnected: () => false,
    disconnect: async () => ({ ok: true, message: "已断开" }),
    connect: async () => {
      connects += 1;
      return { ok: false, message: "超时" };
    },
    send: async () => "",
    sleep: async () => {},
    stop: { requested: false },
    log: () => {},
  });
  assert.equal(failed.result, "NG");
  assert.equal(connects, 1);
});

test("回零等到空闲且 MPos 接近 0", async () => {
  const sent = [];
  const io = clocked({
    onSend(command) {
      sent.push(command);
    },
    status: () => (sent.length ? "<Idle|MPos:0.000,0,0>" : "<Idle|MPos:1,0,0>"),
  });
  const report = await runHomeOnce({ io, log: () => {}, axis: "X", reverse: true, distances: { X: 5 }, feed: 1000, sign: "-" });
  assert.equal(report.result, "OK");
  assert.equal(sent[0].includes("X-5"), true);
  assert.equal(sent.at(-1), "$HX");
  assert.deepEqual(parseMpos("<Idle|MPos:0,0,0>").slice(0, 3), [0, 0, 0]);
});

test("刀库回归在线时开关门", async () => {
  const bits = Array(40).fill("0");
  bits[19] = "1";
  let td = "0";
  const io = clocked({
    onSend(command) {
      if (command === "M117") {
        td = "1";
      }
      if (command === "M118") {
        td = "0";
      }
    },
    status: () => {
      const row = bits.slice();
      row[27] = td;
      return `<Idle|MS:${row.join("")}|magazine_tool-version:1.0>`;
    },
  });
  const report = await runRegressionItem({ name: "刀库原理回归", io, log: () => {} });
  assert.equal(report.result, "OK");
  assert.match(report.detail, /PASS/);
});

test("丢包行能解析，层1极差和层3 ΔZ 有判定", () => {
  const rows = parsePacketLoss("[0, 10, 0, 0]\n[1, 0, 0, 0]");
  assert.equal(rows[0].name, "刀库");
  assert.equal(rows[0].send, 10);
  assert.equal(layer1Verdict([1, 1.002], 0.005).ok, true);
  assert.equal(layer1Verdict([1, 1.02], 0.005).ok, false);
  assert.equal(deltaVerdict(-10, -10.01, 0.02).verdict, "OK");
  assert.equal(deltaVerdict(-10, -10.05, 0.02).verdict, "NG");
  assert.deepEqual(parseToolCycle("T1, T0"), [1, 0]);
  assert.equal(regressionView().groups[0].items.length, 9);
});

test("专项测试页分成五个子页", () => {
  const page = PAGES.find((item) => item.id === "special");
  assert.equal(page.layout, "tabs");
  assert.deepEqual(page.sections.map((section) => section.title), [
    "回零测试",
    "换刀专项测试",
    "WiFi连断稳定性",
    "分中Z压测",
    "回归",
  ]);
});
