import assert from "node:assert/strict";
import test from "node:test";

import {
  commandToWifiWire,
  formatGrpcConnectFailure,
  formatRx,
} from "./wire.js";

test("可打印实时指令保持单字节", () => {
  assert.deepEqual(commandToWifiWire("?"), Buffer.from([0x3f]));
  assert.deepEqual(commandToWifiWire("!"), Buffer.from([0x21]));
});

test("急停按小屏 ASCII 十六进制行下发", () => {
  assert.equal(commandToWifiWire("0x18").toString("ascii"), "0x18\n");
});

test("文本指令补换行", () => {
  assert.equal(commandToWifiWire("$X").toString("utf8"), "$X\n");
  assert.equal(commandToWifiWire("$$").toString("utf8"), "$$\n");
  assert.equal(commandToWifiWire("M138").toString("utf8"), "M138\n");
  assert.equal(commandToWifiWire("$X\n").toString("utf8"), "$X\n");
});

test("空指令拒绝下发", () => {
  assert.throws(() => commandToWifiWire("  "), /指令为空/);
});

test("连接阶段 UNIMPLEMENTED 按密码错误提示", () => {
  assert.equal(
    formatGrpcConnectFailure("The method is not implemented", "UNIMPLEMENTED"),
    "小屏 gRPC 连接失败: 密码错误",
  );
});

test("二进制回包按十六进制显示", () => {
  assert.equal(formatRx(Buffer.from([0xfe, 0xfe, 0x01, 0xfa])), "FE FE 01 FA");
});
