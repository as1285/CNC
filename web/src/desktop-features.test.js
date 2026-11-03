import assert from "node:assert/strict";
import test from "node:test";

import { commandToWifiWire } from "./wire.js";
import { applyToolSettingCoords, toolSettingGoZeroCommands, toolSetterWriteParams, toolSlotWriteParams } from "./tool-setting.js";
import { mcuLine, parseReportSn, parseVersionReport } from "./versions.js";
import { feedOverrideCommand, planXMove, runFeedOverrideAuto } from "./feed-override.js";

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
