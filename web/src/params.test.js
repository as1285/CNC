import assert from "node:assert/strict";
import test from "node:test";

import {
  diffOverseas,
  homingPullbackDelta,
  pullbackNote,
  restorePending,
  shiftMagazineXy,
  valuesEqual,
} from "./params.js";

test("海外重点参数忽略小数尾零", () => {
  assert.equal(valuesEqual("10.000", "10"), true);
  assert.equal(valuesEqual("3", "5"), false);
  const diffs = diffOverseas({ 27: "5", 36: "60", 51: "0", 53: "0", 54: "0", 56: "4000", 57: "0", 59: "1", 61: "1" });
  assert.equal(diffs.find((row) => row.num === 27).actual, "5");
  assert.equal(diffs.find((row) => row.num === 64).actual, "未读到");
  assert.equal(diffs.find((row) => row.num === 255).actual, "未读到");
  assert.equal(diffs.some((row) => row.num === 36), false);
});

test("已一致的海外参数不再下发", () => {
  const values = { 27: "3", 36: "60", 51: "0", 53: "0", 54: "0", 56: "4000", 57: "0", 59: "1", 61: "1", 64: "6000", 255: "2" };
  assert.deepEqual(restorePending(values), []);
  assert.deepEqual(restorePending({ ...values, 27: "5" }), [[27, "3"]]);
  assert.deepEqual(restorePending({ ...values, 255: "0" }), [[255, "2"]]);
});

test("$27 从 5 改到 3 时刀库 X/Y 各减 2", () => {
  assert.equal(homingPullbackDelta("5", "3"), -2);
  const values = { 210: "10", 211: "-4.5", 212: "1" };
  const { updates, missing } = shiftMagazineXy(values, "5", "3");
  assert.deepEqual(updates, [[210, "8.000"], [211, "-6.500"]]);
  assert.equal(missing.includes(212), false);
  assert.ok(missing.includes(213));
  assert.match(pullbackNote("5", "3", updates, missing), /各减 2/);
});
