import assert from "node:assert/strict";
import test from "node:test";

import { parseAxisA, runFourthAxisAging } from "./fourth-axis.js";

test("从状态行读取 A", () => {
  assert.equal(parseAxisA("<Idle|MPos:1,2,3,4.5>"), 4.5);
  assert.equal(parseAxisA("<Idle|MPos:1,2,3>"), null);
});

test("第四轴往返一轮回到起点", async () => {
  const sent = [];
  let position = 0;
  const report = await runFourthAxisAging({
    step: 5,
    feed: 20000,
    rounds: 1,
    dwellMs: 0,
    io: {
      stop: {},
      async send(command) {
        sent.push(command);
        const matched = /A([-+]?\d+(?:\.\d+)?)/.exec(command);
        if (matched) {
          position += Number(matched[1]);
        }
      },
      async query() {
        return `<Idle|MPos:0,0,0,${position}>`;
      },
      async sleep() {},
    },
    log() {},
  });
  assert.equal(report.result, "OK");
  assert.equal(report.lost, 0);
  assert.deepEqual(sent, ["G91 G1 A5 F20000", "G91 G1 A-5 F20000"]);
});

test("丢步即停不再继续", async () => {
  const sent = [];
  let reads = 0;
  const report = await runFourthAxisAging({
    step: 5,
    feed: 20000,
    rounds: 3,
    dwellMs: 0,
    failOnLost: true,
    io: {
      stop: {},
      async send(command) {
        sent.push(command);
      },
      async query() {
        reads += 1;
        return `<Idle|MPos:0,0,0,${reads < 4 ? 0 : 1}>`;
      },
      async sleep() {},
    },
    log() {},
  });
  assert.equal(report.result, "NG");
  assert.equal(report.lost, 1);
  assert.equal(sent.length, 2);
});
