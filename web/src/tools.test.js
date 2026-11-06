import assert from "node:assert/strict";
import test from "node:test";

import {
  buildAStep,
  buildJog,
  buildSpindle,
  calculateCrc16,
  convertTool,
  isPeriodicStatus,
  parseDollarLine,
  parseStatusLine,
} from "./tools.js";

test("主控 CRC 与桌面效率页示例一致", () => {
  const crc = calculateCrc16(Buffer.from("fefe04000118", "hex"));
  assert.equal(crc, 0x8508);
  assert.match(convertTool("crc", "FE FE 04 00 01 18"), /小端 08 85/);
});

test("进制换算", () => {
  assert.equal(convertTool("ascii-hex", "AB"), "41 42");
  assert.equal(convertTool("hex-ascii", "41 42"), "AB");
  assert.equal(convertTool("hex-dec", "0x10"), "16");
  assert.equal(convertTool("dec-hex", "255"), "FF");
});

test("变频器频率与主轴转速换算", () => {
  assert.equal(convertTool("vfd-rpm-hz", "18000"), "300.00 Hz（寄存器 30000）");
  assert.equal(convertTool("vfd-hz-rpm", "300"), "18000 rpm");
  assert.equal(convertTool("vfd-rpm-hz", "12000", { motor: "dc" }), "400.00 Hz（寄存器 40000）");
  assert.equal(convertTool("vfd-rpm-hz", "18000", { motor: "dc" }), "599.00 Hz（寄存器 59900）");
  assert.equal(convertTool("vfd-hz-rpm", "599", { motor: "dc" }), "17970 rpm");
});

test("点动和第四轴指令", () => {
  assert.equal(buildJog("X", 1, 10, 1000), "$J=G21G91X10F1000");
  assert.equal(buildJog("Y", -1, 2.5, 800), "$J=G21G91Y-2.5F800");
  assert.equal(buildAStep(-1, 5, 20000), "G91 G1 A-5 F20000");
  assert.equal(buildSpindle("cw", 12000), "M03 S12000");
  assert.equal(buildSpindle("stop"), "M05");
  assert.throws(() => buildJog("B", 1, 1, 1), /轴无效/);
});

test("状态行和参数行", () => {
  const text = "<Ready|MPos:1,2,3>";
  assert.equal(parseStatusLine(text), "Ready|MPos:1,2,3");
  assert.equal(isPeriodicStatus(text), true);
  assert.deepEqual(parseDollarLine("$27=3.000"), { num: 27, value: "3.000" });
  assert.equal(parseDollarLine("ok"), null);
});
