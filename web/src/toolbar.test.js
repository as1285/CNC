import assert from "node:assert/strict";
import test from "node:test";

import {
  alarmCodeFromStatus,
  dollarValueAsOn,
  isSoftEstopAlarm,
  parseQuickCommand,
  parseToolNumber,
  shouldAutoUnlockOnStatus,
  statusWord,
  toggleLabel,
} from "./toolbar.js";

test("dollar 开关解析", () => {
  assert.equal(dollarValueAsOn("1"), true);
  assert.equal(dollarValueAsOn("0.0"), false);
  assert.equal(dollarValueAsOn("开"), true);
  assert.equal(dollarValueAsOn(""), null);
});

test("软急停 Alarm:0/3 可自动解锁", () => {
  assert.equal(statusWord("Alarm:0"), "Alarm");
  assert.equal(alarmCodeFromStatus("Alarm:24-01-02"), 24);
  assert.equal(isSoftEstopAlarm("Alarm", 0), true);
  assert.equal(isSoftEstopAlarm("Alarm:3"), true);
  assert.equal(isSoftEstopAlarm("Alarm:10"), false);
  assert.equal(isSoftEstopAlarm("Ready", 0), false);
});

test("进入软急停沿才自动解锁", () => {
  assert.equal(shouldAutoUnlockOnStatus({
    enabled: true,
    prevStatus: "Ready",
    status: "Alarm:0",
    connected: true,
  }), true);
  assert.equal(shouldAutoUnlockOnStatus({
    enabled: true,
    prevStatus: "Alarm:0",
    status: "Alarm:0",
    connected: true,
  }), false);
  assert.equal(shouldAutoUnlockOnStatus({
    enabled: false,
    prevStatus: "Ready",
    status: "Alarm:0",
    connected: true,
  }), false);
});

test("开关文案", () => {
  assert.equal(toggleLabel("软限位", null), "软限位:—");
  assert.equal(toggleLabel("丢包率", false), "丢包率:关");
  assert.equal(toggleLabel("自动解锁", true), "自动解锁:开");
});

test("顶部刀号与快捷指令", () => {
  assert.deepEqual(parseToolNumber("3"), { ok: true, value: 3, command: "$200=3" });
  assert.equal(parseToolNumber("x").ok, false);
  assert.equal(parseToolNumber("120").command, "$200=99");
  assert.deepEqual(parseQuickCommand("  T0 "), { ok: true, command: "T0" });
  assert.equal(parseQuickCommand("").ok, false);
});
