import assert from "node:assert/strict";
import test from "node:test";

import {
  decodeMsBits,
  isPacketLossComplete,
  packetLossNote,
  parsePacketLoss,
  parseStatusFields,
} from "./machine-info.js";

test("状态行拆成字段并抽出倍率", () => {
  const text = "<Ready|MPos:1,2,3|FR:100|SR:100|FS:1200,3000|MS:010>";
  const parsed = parseStatusFields(text);
  assert.equal(parsed.fields.some((row) => row.key === "MPos" && row.value === "1,2,3"), true);
  assert.equal(parsed.ms, "010");
  assert.equal(parsed.rate.feedPct, "100");
  assert.equal(parsed.rate.spindleActual, "3000");
});

test("MS 位按协议表解码", () => {
  const bits = "0".repeat(27) + "1" + "0".repeat(14);
  const decoded = decodeMsBits(bits);
  assert.equal(decoded.rows[27].name, "刀库舵机状态");
  assert.equal(decoded.rows[27].value, 1);
  assert.match(decoded.rows[27].meaning, /开/);
});

test("丢包行按模块顺序填表", () => {
  const rows = parsePacketLoss("[10, 100, 1, 0.01]\n[0, 0, 0, 0]\n[0, 20, 0, 0]");
  assert.equal(rows[0].name, "刀库");
  assert.equal(rows[0].loss, 1);
  assert.equal(rows[0].percent, "1.00%");
  assert.equal(rows[2].name, "主轴末端板");
  assert.match(packetLossNote(rows), /刀库/);
});

test("$PL 外层 [ 不算收齐，要等完整数据行", () => {
  assert.equal(isPacketLossComplete("["), false);
  assert.equal(isPacketLossComplete("[[1022343, 803, 803, 1.000000]"), false);
  const seven = Array.from({ length: 7 }, (_, i) => `[${i},10,0,0.000000]`).join("\n");
  assert.equal(isPacketLossComplete(`[\n${seven}\n]`), true);
  assert.equal(isPacketLossComplete("[[1,2,0,0.000000]\n]"), true);
});
