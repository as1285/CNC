import assert from "node:assert/strict";
import test from "node:test";

import { PAGES } from "./catalog.js";
import {
  SCREEN_SN_NAME,
  buildChipAugerSteps,
  buildRfidWriteCommand,
  parseRfidWriteCommand,
  rfidWriteLineForTool,
  runRfidWriteVerify,
  substituteRfidWriteToolNo,
  checklistItems,
  checklistPresets,
  defaultRunOrder,
  estimateTotalSec,
  formatDurationCn,
  msBitLabel,
  parseMsBits,
  parseToolDataMatrix,
  resultIsPass,
  rfidProfiles,
  rfidRowsMatch,
  doorDurationStatsLine,
  runMagazineDoorAuto,
  runMagazineToolChangeAuto,
  runChecklistItem,
  runSuite,
  spindleStopped,
  spindleWithinTol,
  summarizeResults,
} from "./checklist-suite.js";
import { commandToWifiWire } from "./wire.js";

function msText(bitIndex, value) {
  const chars = Array(bitIndex + 1).fill("0");
  chars[bitIndex] = String(value);
  return `<Ready|MS:${chars.join("")}|MPos:0,0,0>`;
}

function clockedIo(extra = {}) {
  let now = 0;
  const stop = { requested: false, skip: false, itemAbort: false };
  return {
    stop,
    now: () => now,
    async sleep(ms) {
      now += ms;
      extra.onSleep?.(ms);
    },
    async send(command) {
      extra.onSend?.(command);
      return extra.reply?.(command) ?? "";
    },
    async query() {
      return extra.status?.() ?? "";
    },
    mark: () => extra.mark?.() ?? 0,
    cachedStatus: () => extra.cached?.() ?? "",
    cachedStatusSince: (mark) => extra.cachedSince?.(mark) ?? extra.since?.(mark) ?? "",
    since: (mark) => extra.since?.(mark) ?? "",
    log: () => {},
  };
}

test("点检预设只保留外设项，并按注册表顺序跑", () => {
  const names = checklistItems().map((spec) => spec.name);
  assert.equal(names[0], SCREEN_SN_NAME);
  assert.equal(names.length, 12);
  assert.deepEqual(defaultRunOrder(["探针自动测试", "主轴刀柄自动测试"]), ["主轴刀柄自动测试", "探针自动测试"]);
  const presets = checklistPresets();
  assert.equal(presets.some((preset) => preset.name === "固件原理回归"), false);
  const branch = presets.find((preset) => preset.name === "5.3换刀分支回归");
  assert.deepEqual(branch.items, ["RFID读写测试", "探针自动测试"]);
  const smoke = presets.find((preset) => preset.name === "外设冒烟");
  assert.equal(smoke.items.length, 4);
  assert.match(smoke.label, /4项/);
  assert.equal(formatDurationCn(42), "42秒");
  assert.equal(formatDurationCn(90), "1分30秒");
  assert.equal(formatDurationCn(3660), "1小时1分");
  assert.equal(estimateTotalSec(["探针自动测试"], 2), 30);
  assert.equal(resultIsPass("OK 硬件版本 A SN B"), true);
  assert.equal(resultIsPass("SKIP:用户跳过"), false);
  assert.equal(resultIsPass("TIMEOUT"), false);
  assert.equal(summarizeResults([{ result: "OK" }, { result: "NG" }, { result: "SKIP" }]).fail, 1);
});

test("刀库门按 MS.TD 反向开关", async () => {
  let generation = 0;
  let status = msText(27, 0);
  const sent = [];
  const io = clockedIo({
    onSend(command) {
      sent.push(command);
      if (command === "M117") {
        status = msText(27, 1);
      }
      if (command === "M118") {
        status = msText(27, 0);
      }
      generation += 1;
    },
    status: () => status,
    mark: () => generation,
    since: (mark) => (generation > mark ? status : ""),
  });
  const report = await runChecklistItem({
    name: "刀库门自动测试",
    params: { cycles: 1 },
    io,
    log: () => {},
  });
  assert.equal(report.result, "OK");
  assert.deepEqual(sent, ["M117", "M118"]);
  assert.match(msBitLabel(27, 1), /开/);
  assert.equal(parseMsBits(msText(27, 1)).at(27), "1");
});

test("刀库控制自动测按当前门位反向开关，并统计耗时", async () => {
  assert.match(doorDurationStatsLine("开门", []), /无成功样本/);
  assert.match(doorDurationStatsLine("开门", [1, 3]), /中位数 2\.00s/);
  let status = msText(27, 0);
  const sent = [];
  const io = clockedIo({
    onSend(command) {
      sent.push(command);
      if (command === "M117") {
        status = msText(27, 1);
      }
      if (command === "M118") {
        status = msText(27, 0);
      }
    },
    status: () => status,
  });
  const report = await runMagazineDoorAuto({ io, rounds: 1, log: () => {} });
  assert.equal(report.result, "OK");
  assert.equal(report.okRounds, 1);
  assert.deepEqual(sent, ["M117", "M118"]);
  assert.match(report.openLine, /开门（1 次）/);
});

test("换刀到位认最近一帧的刀号，进给 F 不会被当成刀号", async () => {
  const sent = [];
  const io = clockedIo({
    onSend(command) {
      sent.push(command);
    },
    status: () => "<Ready|MPos:0,0,0|LD:0.00|MS:000>",
    since: () => "<Ready|MPos:0,0,0|T:4|F:1000|S:0|M:5>",
  });
  const report = await runMagazineToolChangeAuto({
    io,
    toolNumbers: [4, 5],
    intervalMs: 200,
    count: 1,
    log: () => {},
  });
  assert.equal(report.result, "OK");
  assert.equal(report.durations[0].matched, true);
  assert.ok(report.durations[0].elapsed < 1);
  assert.deepEqual(sent, ["T4"]);
});

test("反复换刀按勾选刀号循环并保留间隔", async () => {
  let tool = 0;
  const sent = [];
  const slept = [];
  const io = clockedIo({
    onSend(command) {
      sent.push(command);
      const matched = String(command).match(/^T(\d)$/);
      if (matched) {
        tool = Number(matched[1]);
      }
    },
    onSleep(ms) {
      slept.push(ms);
    },
    status: () => `<Idle|T:${tool}>`,
  });
  const report = await runMagazineToolChangeAuto({
    io,
    toolNumbers: [2, 1],
    intervalMs: 200,
    count: 2,
    log: () => {},
  });
  assert.equal(report.result, "OK");
  assert.deepEqual(sent, ["T1", "T2"]);
  assert.equal(report.cycleDurations.length, 1);
  assert.ok(slept.reduce((sum, ms) => sum + ms, 0) >= 200);
});

test("刀库门不到位记 NG", async () => {
  const io = clockedIo({ status: () => msText(27, 0) });
  const report = await runChecklistItem({
    name: "刀库门自动测试",
    params: { cycles: 1 },
    io,
    log: () => {},
  });
  assert.equal(report.result, "NG");
  assert.equal(report.okRounds, 0);
});

test("主轴转速启停核对 S 和 M，失败时停主轴", async () => {
  const sent = [];
  let mode = "run";
  let rpm = 0;
  const io = clockedIo({
    onSend(command) {
      sent.push(command);
      if (command === "M05") {
        mode = "stop";
      }
      const started = /^M03 S(\d+)/.exec(command);
      if (started) {
        mode = "run";
        rpm = Number(started[1]);
      }
    },
    status: () => (mode === "stop" ? "<Idle|M:5|S:0>" : `<Idle|M:3|S:${rpm}>`),
  });
  const report = await runChecklistItem({
    name: "主轴转速自动测试",
    params: { scenario: "start_stop", rounds: 1 },
    randomInt: () => 3000,
    io,
    log: () => {},
  });
  assert.equal(report.result, "OK");
  assert.deepEqual(sent, ["M03 S3000", "M05"]);

  const badSent = [];
  const bad = clockedIo({
    onSend(command) {
      badSent.push(command);
    },
    status: () => "<Idle|M:3|S:1>",
  });
  const failed = await runChecklistItem({
    name: "主轴转速自动测试",
    params: { scenario: "start_stop", rounds: 1 },
    randomInt: () => 3000,
    io: bad,
    log: () => {},
  });
  assert.equal(failed.result, "NG");
  assert.equal(badSent.at(-1), "M05");
  assert.equal(spindleWithinTol(3080, 3000), true);
  assert.equal(spindleWithinTol(4000, 3000), false);
  assert.equal(spindleStopped("<Idle|M:5|S:1000|SP:0>"), true);
  assert.equal(spindleStopped("<Idle|M:3|SP:100>"), false);
});

test("主轴实时倍率会走 XYZ", async () => {
  const sent = [];
  let mode = "run";
  let rpm = 3000;
  const io = clockedIo({
    onSend(command) {
      sent.push(command);
      if (command === "M05") {
        mode = "stop";
      }
      const started = /^M03 S(\d+)/.exec(command);
      if (started) {
        mode = "run";
        rpm = Number(started[1]);
      }
      const realtime = /^0xD([0-7])$/i.exec(command);
      if (realtime) {
        mode = "run";
        rpm = 3000 * (50 + Number(realtime[1]) * 10) / 100;
      }
    },
    status: () => (mode === "stop" ? "<Idle|M:5|S:0>" : `<Idle|M:3|S:${rpm}>`),
  });
  const report = await runChecklistItem({
    name: "主轴转速自动测试",
    params: { scenario: "override_realtime", rounds: 1 },
    io,
    log: () => {},
  });
  assert.equal(report.result, "OK");
  assert.ok(sent.includes("0xD0"));
  assert.ok(sent.includes("0xD7"));
  assert.ok(sent.includes("G91 G1 X5 F2000"));
  for (const command of sent) {
    assert.ok(commandToWifiWire(command).length > 0, command);
  }
});

test("停止主轴转速测试时发 M05", async () => {
  const sent = [];
  const io = clockedIo({
    onSend(command) {
      sent.push(command);
    },
    onSleep() {
      io.stop.requested = true;
    },
    status: () => "<Idle|M:3|S:3000>",
  });
  const report = await runChecklistItem({
    name: "主轴转速自动测试",
    params: { scenario: "speed_steps", rounds: 1 },
    io,
    log: () => {},
  });
  assert.equal(report.result, "STOPPED");
  assert.ok(sent.includes("M05"));
});

test("RFID 写后读回，刀号使用时间按勾选顺序区分", async () => {
  const jobs = rfidProfiles([1, 3]);
  assert.equal(jobs[0].profile.use_time, "6000");
  assert.equal(jobs[1].profile.use_time, "6100");
  assert.match(buildRfidWriteCommand(1, jobs[0].profile), /\|N1\|/);
  assert.equal(rfidRowsMatch(jobs[0].expected, jobs[0].expected), true);
  const sent = [];
  const io = clockedIo({
    onSend(command) {
      sent.push(command);
    },
    reply(command) {
      if (command !== "$A") {
        return "";
      }
      return `{'toolData':[${JSON.stringify(jobs[0].expected)},null,${JSON.stringify(jobs[1].expected)}],'T':1}`;
    },
  });
  const report = await runChecklistItem({
    name: "RFID读写测试",
    params: { tool_numbers: [3, 1], round_count: 1, reads_per_round: 2 },
    io,
    log: () => {},
  });
  assert.equal(report.result, "OK");
  assert.ok(sent.includes("$200=1"));
  assert.ok(sent.includes(jobs[1].command));
  assert.equal(sent.filter((command) => command === "$A").length, 2);

  const parsed = parseRfidWriteCommand("$|N2|T1|C1|A90|BD3.175|HD3.175|SD3.175|P0.5|BL10|SL20|O50|F3|U6000|");
  assert.equal(parsed.toolNo, 2);
  assert.equal(parsed.profile.blade_diameter, "3.175");
  assert.equal(parsed.profile.use_time, "6000");
  assert.equal(
    substituteRfidWriteToolNo(buildRfidWriteCommand(1, jobs[0].profile), 4),
    buildRfidWriteCommand(4, jobs[0].profile),
  );
  assert.equal(rfidWriteLineForTool("$|N1|T1|C1|A90|BD3.175|U7000|", 3, jobs[0].profile), "$|N3|T1|C1|A90|BD3.175|U7000|");

  const mismatch = clockedIo({
    reply: () => "{'toolData':[[0]],'T':1}",
  });
  const failed = await runChecklistItem({
    name: "RFID读写测试",
    params: { tool_numbers: [1], round_count: 1, reads_per_round: 1 },
    io: mismatch,
    log: () => {},
  });
  assert.equal(failed.result, "NG");
});

test("RFID 写入读回校验沿用指令行刀参并替换刀号", async () => {
  const profile = { ...jobsProfile() };
  const command = buildRfidWriteCommand(1, profile);
  const expected = [
    1, 1, 90, 3.175, 3.175, 3.175, 0.5, 10, 20, 50, 3, 6000,
  ];
  const sent = [];
  const io = clockedIo({
    onSend(commandText) {
      sent.push(commandText);
    },
    reply(commandText) {
      if (commandText !== "$A") {
        return "";
      }
      return `{'toolData':[${JSON.stringify(expected)}],'T':1}`;
    },
  });
  const report = await runRfidWriteVerify({
    io,
    log: () => {},
    toolNumbers: [1],
    rounds: 1,
    readsPerRound: 1,
    profile,
    writeCommand: buildRfidWriteCommand(4, profile),
  });
  assert.equal(report.result, "OK");
  assert.deepEqual(sent.filter((item) => item.startsWith("$|")), [command]);
  assert.ok(sent.includes("$X"));
  assert.ok(sent.includes("$200=1"));
});

function jobsProfile() {
  return {
    type: "1",
    coating: "1",
    angle: "90",
    blade_diameter: "3.175",
    hilt_diameter: "3.175",
    shoulder_diameter: "3.175",
    pitch: "0.5",
    blade_length: "10",
    shoulder_length: "20",
    overall: "50",
    flutes: "3",
    use_time: "6000",
  };
}

test("分条 toolData 能合并成刀位矩阵", () => {
  const text = [
    "{'toolData':[1,1,90,3.175,3.175,3.175,0.5,10,20,50,3,6000],'T':1}",
    "{'toolData':[null],'T':2}",
  ].join("\n");
  const matrix = parseToolDataMatrix(text);
  assert.equal(matrix.length, 2);
  assert.equal(matrix[0][11], 6000);
  assert.equal(matrix[1], null);
  assert.equal(rfidRowsMatch(matrix[1], [1]), false);
});

test("小屏 SN 两项都要读到", async () => {
  const ok = clockedIo({
    reply: () => 'REPORT_SN_HWVERSION{"boardHwVersion":"HW1","sn":"PA2610000010207"}',
  });
  const report = await runChecklistItem({ name: SCREEN_SN_NAME, io: ok, log: () => {} });
  assert.match(report.result, /^OK /);
  assert.equal(report.sn, "PA2610000010207");
  const missing = clockedIo({ reply: () => "ready" });
  const failed = await runChecklistItem({ name: SCREEN_SN_NAME, io: missing, log: () => {} });
  assert.equal(failed.result, "NG");
});

test("辅助设备和排渣步骤能编成线上指令", async () => {
  const sent = [];
  const io = clockedIo({
    onSend(command) {
      sent.push(command);
    },
  });
  const report = await runChecklistItem({
    name: "辅助设备自动测试",
    params: { cycles: 1 },
    io,
    log: () => {},
  });
  assert.equal(report.result, "OK");
  assert.equal(sent[0], "M102");
  assert.equal(sent.at(-1), "M248");

  const basic = buildChipAugerSteps("basic_on_off");
  assert.equal(basic[0].command, "M128.100");
  assert.equal(basic.at(-1).command, "M133");
  const realtime = buildChipAugerSteps("realtime");
  assert.equal(realtime[0].command, "0xDC");
  const full = buildChipAugerSteps("full_suite");
  assert.equal(full[0].command, "");
  assert.match(full[0].label, /基础启停/);
  assert.equal(buildChipAugerSteps("missing").some((step) => step.label.includes("正转")), true);
  for (const scenario of ["basic_on_off", "dir_switch_safe", "speed_steps", "triple_concurrent", "realtime", "mixed_queue_rt", "stress_cycle", "full_suite"]) {
    for (const step of buildChipAugerSteps(scenario)) {
      if (step.command) {
        assert.ok(commandToWifiWire(step.command).length > 0, step.command);
      }
    }
  }
});

test("失败即停不再跑下一项，跳过和超时不靠桌面", async () => {
  const ran = [];
  const stop = { requested: false, skip: false, itemAbort: false };
  const stopped = await runSuite({
    names: ["探针自动测试", "刀库门自动测试"],
    rounds: 1,
    failFast: true,
    stop,
    io: {},
    log: () => {},
    runItem: async ({ name }) => {
      ran.push(name);
      return { result: "NG" };
    },
  });
  assert.deepEqual(ran, ["探针自动测试"]);
  assert.equal(stopped.results[0].result, "NG");
  assert.equal(stopped.stopped, true);

  const skipped = [];
  const skipStop = { requested: false, skip: true, itemAbort: false };
  const skippedRun = await runSuite({
    names: ["探针自动测试", "刀库门自动测试"],
    failFast: true,
    stop: skipStop,
    io: {},
    log: () => {},
    runItem: async ({ name }) => {
      skipped.push(name);
      return { result: "OK" };
    },
  });
  assert.deepEqual(skipped, ["探针自动测试", "刀库门自动测试"]);
  assert.equal(skippedRun.results[0].result, "SKIP:用户跳过");
  assert.equal(skippedRun.results[1].result, "OK");

  const timeoutStop = { requested: false, skip: false, itemAbort: false };
  const timed = await runSuite({
    names: ["探针自动测试"],
    timeoutMsFor: () => 30,
    stop: timeoutStop,
    io: {},
    log: () => {},
    runItem: ({ io }) => new Promise((resolve) => {
      const timer = setInterval(() => {
        if (io.stop.itemAbort || io.stop.requested) {
          clearInterval(timer);
          resolve({ result: "TIMEOUT" });
        }
      }, 5);
    }),
  });
  assert.equal(timed.results[0].result, "TIMEOUT");
});

test("点检串上虎钳、换刀、第四轴和进给倍率", async () => {
  const names = checklistItems().map((spec) => spec.name);
  assert.ok(names.indexOf("探针自动测试") < names.indexOf("进给倍率自动测试"));
  assert.ok(names.indexOf("刀库门自动测试") < names.indexOf("反复换刀自动测试"));
  assert.ok(names.indexOf("虎钳自动测试") < names.indexOf("第四轴往返丢步检查"));
  assert.ok(names.indexOf("第四轴往返丢步检查") < names.indexOf("辅助设备自动测试"));

  const viseSent = [];
  const viseIo = clockedIo({
    onSend(command) {
      viseSent.push(command);
    },
    status: () => msText(37, 6),
  });
  const vise = await runChecklistItem({
    name: "虎钳自动测试",
    params: { cycles: 1 },
    io: viseIo,
    log: () => {},
  });
  assert.equal(vise.result, "OK");
  assert.deepEqual(viseSent.filter((item) => item === "M242" || item === "M241"), ["M242", "M241"]);
  assert.ok(viseIo.now() < 12000, String(viseIo.now()));

  const tools = [];
  let tool = 0;
  const changed = await runChecklistItem({
    name: "反复换刀自动测试",
    params: { cycles: 2, tool_numbers: [1, 2] },
    io: clockedIo({
      onSend(command) {
        tools.push(String(command));
        if (String(command).startsWith("T")) {
          tool = Number(String(command).slice(1));
        }
      },
      status: () => `<Idle|T:${tool}>`,
    }),
    log: () => {},
  });
  assert.equal(changed.result, "OK");
  assert.deepEqual(tools.filter((item) => item.startsWith("T")), ["T1", "T2"]);

  let axis = 10;
  const axisSent = [];
  const axisReport = await runChecklistItem({
    name: "第四轴往返丢步检查",
    params: { rounds: 1 },
    io: clockedIo({
      onSend(command) {
        axisSent.push(String(command));
        const matched = String(command).match(/A(-?\d+(?:\.\d+)?)/);
        if (matched) {
          axis += Number(matched[1]);
        }
      },
      status: () => `<Idle|MPos:0,0,0,${axis}>`,
    }),
    log: () => {},
  });
  assert.equal(axisReport.result, "OK", axisReport.detail);
  assert.equal(axis, 10);
  assert.ok(axisSent.some((item) => item.includes("A5")));
  assert.ok(axisSent.some((item) => item.includes("A-5")));

  const feed = await runChecklistItem({
    name: "进给倍率自动测试",
    params: { distance_mm: 100, feed_mm_min: 300 },
    io: clockedIo({ status: () => "<Alarm:1>" }),
    log: () => {},
  });
  assert.equal(feed.result, "NG");
  assert.notEqual(feed.detail, "这项还不能在网页执行");
});

test("点检页改成套件，不再只放单条指令", () => {
  const page = PAGES.find((item) => item.id === "checklist");
  assert.equal(page.sections[0].kind, "suite");
  assert.equal(page.sections.some((section) => section.buttons), false);
});
