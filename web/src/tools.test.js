import assert from "node:assert/strict";
import test from "node:test";

import {
  calculateCrc16,
  convertTool,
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
