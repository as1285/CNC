import assert from "node:assert/strict";
import test from "node:test";

import { commandToWifiWire } from "./wire.js";
import { applyToolSettingCoords, toolSettingGoZeroCommands, toolSetterWriteParams, toolSlotWriteParams } from "./tool-setting.js";
import { mcuLine, parseReportSn, parseVersionReport } from "./versions.js";
import { feedOverrideCommand, overrideCommand, planXMove, runFeedOverrideAuto } from "./feed-override.js";

test("固件版本和 SN 回包", () => {
  const versions = parseVersionReport("[main-version:1.2.3, main-hwd:A1, vice-version:9]");
  assert.equal(versions["main-version"], "1.2.3");
  assert.equal(versions["main-hwd"], "A1");
  assert.equal(versions["vice-version"], "9");
  const sn = parseReportSn('REPORT_SN_HWVERSION{"boardHwVersion":"HW1","sn":"PA2610000010207"}');
  assert.deepEqual(sn, { hw: "HW1", sn: "PA2610000010207" });
  assert.match(mcuLine("主控", "1.2.3", "A1"), /固件版本 1\.2\.3/);
});

test("对刀回零先抬 Z 再走 XY", () => {
  const cmds = toolSettingGoZeroCommands(1.5, -2, -10, "T1");
  assert.deepEqual(cmds[0], "M117");
  assert.match(cmds[1], /Z0 /);
  assert.match(cmds[2], /X1\.5000 Y-2\.0000/);
  assert.match(cmds[3], /Z20\.0000/);
  const setter = toolSettingGoZeroCommands(1, 2, -8, "tool_setting");
  assert.match(setter[3], /Z-8\.0000/);
  for (const cmd of cmds) {
    assert.ok(commandToWifiWire(cmd).length > 0);
  }
  assert.deepEqual(toolSlotWriteParams(0, 1), ["$228", "$229", "$230"]);
  assert.deepEqual(toolSlotWriteParams(1, 1), ["$210", "$211", "$212"]);
  assert.deepEqual(toolSetterWriteParams(0), ["$243", "$244", "$245"]);
  const positions = applyToolSettingCoords({ 210: "1", 211: "2", 212: "3", 228: "9", 229: "8", 230: "7" }, 1);
  assert.deepEqual(positions.T1, { x: 1, y: 2, z: 3 });
});

test("进给倍率按剩余行程向右", () => {
  const plan = planXMove(-150, 100, 200);
  assert.equal(plan.ok, true);
  assert.equal(plan.direction, "向右");
  assert.equal(plan.target, -50);
  assert.equal(feedOverrideCommand(50), "0xC5");
  assert.equal(feedOverrideCommand(100), "0xCA");
  assert.equal(overrideCommand("feed", 50, false), "M205");
  assert.equal(overrideCommand("feed", 50, true), "0xC5");
  assert.equal(overrideCommand("spindle", 100, false), "M230");
  assert.equal(overrideCommand("spindle", 100, true), "0xD5");
});

test("进给倍率来回一次会去再回", async () => {
  const sent = [];
  let x = 0;
  let target = 0;
  let moving = false;
  let polls = 0;
  let fr = 100;
  const report = await runFeedOverrideAuto({
    distanceMm: 100,
    feedMmMin: 300,
    cycles: 1,
    sleep: async () => {},
    send: async (cmd) => {
      sent.push(String(cmd));
      const text = String(cmd);
      const byte = /^0x([0-9A-Fa-f]+)$/.exec(text);
      if (byte) {
        const value = Number.parseInt(byte[1], 16);
        if (value >= 0xc0 && value <= 0xcf) {
          fr = (value - 0xc0) * 10;
        }
        return "ok";
      }
      if (text === "$130") {
        return "$130=300";
      }
      const matched = /X([-+]?\d+(?:\.\d+)?)/.exec(text);
      if (matched && text.includes("G53")) {
        target = Number(matched[1]);
        moving = true;
        polls = 0;
      }
      return "ok";
    },
    query: async () => {
      if (moving) {
        polls += 1;
        if (polls > 80) {
          moving = false;
          x = target;
        } else {
          const fs = (300 * fr) / 100;
          return `<Moving|MPos:${x.toFixed(4)},0,0,0|FR:${fr}|FS:${fs.toFixed(1)},0>`;
        }
      }
      return `<Ready|MPos:${x.toFixed(4)},0,0,0|FR:${fr}|FS:0,0>`;
    },
    log: () => {},
  });
  assert.equal(report.detail, "完成", report.detail);
  const moves = sent.filter((cmd) => cmd.includes("G53"));
  assert.equal(moves.length, 2);
  assert.match(moves[0], /X-100\.0000/);
  assert.match(moves[1], /X0\.0000/);
});

test("报警时进给倍率自动测试不发移动", async () => {
  const sent = [];
  const report = await runFeedOverrideAuto({
    distanceMm: 100,
    feedMmMin: 300,
    sleep: async () => {},
    send: async (cmd) => {
      sent.push(cmd);
      return "";
    },
    query: async () => "<Alarm:1|MPos:-10,0,0>",
    log: () => {},
  });
  assert.match(report.detail, /报警/);
  assert.deepEqual(sent, []);
});

test("停止进给倍率自动测试时发缓停", async () => {
  const sent = [];
  const stop = { requested: false };
  let reads = 0;
  const report = await runFeedOverrideAuto({
    distanceMm: 100,
    feedMmMin: 300,
    sleep: async () => {},
    stop,
    send: async (cmd) => {
      sent.push(cmd);
      return cmd === "$130" ? "$130=200" : "";
    },
    query: async () => {
      reads += 1;
      if (reads >= 2) {
        stop.requested = true;
      }
      return "<Ready|MPos:-50,0,0>";
    },
    log: () => {},
  });
  assert.match(report.detail, /STOPPED/);
  assert.ok(sent.includes("0x19"));
  assert.equal(sent.some((cmd) => String(cmd).startsWith("G53")), true);
});
