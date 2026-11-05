/**
 * 点检测试套件。对齐桌面顶层「点检测试」的外设项：
 * 勾选后按注册表顺序串行执行，对照 MS 位、计时和读回。
 * 原理回归仍在桌面「专项测试 → 回归」，这里不跑。
 */
import { parseReportSn } from "./versions.js";

export const SCREEN_SN_NAME = "获取sn和小屏固件版本";

const USE_TIMES = ["6000", "6100", "6200", "6300", "6400"];
const RFID_BASE = {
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
};

const MS_NAMES = { 27: "TD", 28: "CM", 29: "PM" };
const MS_HINTS = {
  27: { 0: "关", 1: "开", 2: "中间", 3: "运动中" },
  28: { 0: "松", 1: "紧", 2: "中间", 3: "正在运动", 4: "限位异常", 5: "急停态未知", 6: "紧刀中", 7: "松刀中" },
  29: { 0: "升", 1: "降", 2: "中间", 3: "正在运动", 4: "限位异常", 5: "急停态未知", 6: "下降中", 7: "上升中" },
};

const MS_SPECS = {
  主轴刀柄自动测试: {
    bitIndex: 28,
    cmdSet1: "M233",
    cmdSet0: "M234",
    label1: "紧刀",
    label0: "松刀",
    timeoutSec: 30,
    settleValues: [0, 1],
  },
  探针自动测试: {
    bitIndex: 29,
    cmdSet1: "M122",
    cmdSet0: "M121",
    label1: "下移",
    label0: "上移",
    timeoutSec: 30,
    settleValues: [0, 1],
  },
  刀库门自动测试: {
    bitIndex: 27,
    cmdSet1: "M117",
    cmdSet0: "M118",
    label1: "开门",
    label0: "关门",
    timeoutSec: 45,
    settleValues: [0, 1],
  },
};

const AUX_STEPS = [
  ["空气净化风扇开", "M102"],
  ["空气净化风扇关", "M103"],
  ["真空吸盘开", "M125"],
  ["真空吸盘关", "M126"],
  ["照明灯开", "M138"],
  ["照明灯关", "M139"],
  ["状态灯红色", "M244"],
  ["状态灯蓝色", "M245"],
  ["状态灯绿色", "M246"],
  ["主轴灯光开", "M247"],
  ["主轴灯光关", "M248"],
];

const SCREWS = [
  { key: "front", name: "前螺杆", open: 128, close: 129, fwd: "M235", rev: "M236", rtOn: 0xbb, rtOff: 0xbc, rtFwd: 0xdc, rtRev: 0xdd },
  { key: "left", name: "左螺杆", open: 130, close: 131, fwd: "M237", rev: "M238", rtOn: 0xbd, rtOff: 0xbe, rtFwd: 0xde, rtRev: 0xdf },
  { key: "right", name: "右螺杆", open: 132, close: 133, fwd: "M239", rev: "M240", rtOn: 0xbf, rtOff: 0xa0, rtFwd: 0xe0, rtRev: 0xe3 },
];

export const CHIP_SCENARIOS = [
  ["basic_on_off", "基础启停"],
  ["dir_switch_safe", "规范换向"],
  ["speed_steps", "速度阶梯"],
  ["triple_concurrent", "三路并发"],
  ["realtime", "实时通道"],
  ["mixed_queue_rt", "队列+实时对照"],
  ["stress_cycle", "压力循环"],
  ["full_suite", "综合套件"],
];

export const SPINDLE_SCENARIOS = [
  ["start_stop", "启停循环"],
  ["speed_steps", "转速阶梯"],
  ["override_queue", "倍率扫描(队列)"],
  ["override_realtime", "倍率扫描(实时)"],
  ["full_suite", "综合套件"],
];

const SPEED_STEPS = [1000, 3000, 6000, 10000];
const OVERRIDE_PCTS = [50, 60, 70, 80, 90, 100, 110, 120];
const START_STOP_MIN = 100;
const START_STOP_MAX = 18000;
const S_TOL_ABS = 80;
const S_TOL_RATIO = 0.08;
const SPINDLE_STOP_SETTLE_SEC = 3;
const SPINDLE_STOP_TIMEOUT_SEC = 90;

const PRESET_DEFS = {
  新版本点检: null,
  固件原理回归: [
    "主轴原理回归", "刀库原理回归", "5.3换刀过程互锁", "对刀原理回归", "第四轴原理回归",
    "虎钳原理回归", "辅助设备原理回归", "排渣螺杆原理回归", "子模块通信丢包率",
  ],
  "5.3换刀分支回归": [
    "主轴原理回归", "刀库原理回归", "5.3换刀过程互锁", "RFID读写测试", "探针自动测试",
    "排渣螺杆原理回归", "辅助设备原理回归", "虎钳原理回归", "第四轴原理回归",
  ],
  外设冒烟: ["主轴刀柄自动测试", "探针自动测试", "刀库门自动测试", "辅助设备自动测试"],
  刀库全套: ["RFID读写测试"],
  整机全项: null,
};

export const SUITE_ITEMS = [
  item(SCREEN_SN_NAME, "外设", ["peripheral", "sn", "screen"], 8, 30, "发 REQUEST_SN_HWVERSION，读回小屏硬件版本和 SN", "硬件版本和 SN 都要读到。读取时不发 ?，避免把回包抢走。"),
  item("RFID读写测试", "外设", ["magazine", "rfid"], 40, 600, "按勾选刀号写入标准刀参，再 $A 读回比对", "先 $200 选刀，再写刀参。每轮按「读」次数发 $A，勾选刀位都要和写入一致。", {
    params: [
      param("round_count", "轮", 1, 100, 1),
      param("reads_per_round", "读", 1, 20, 3),
    ],
    checks: [check("tool_numbers", [[1, "T1"], [2, "T2"], [3, "T3"], [4, "T4"], [5, "T5"]], [1])],
  }),
  item("主轴刀柄自动测试", "外设", ["peripheral"], 15, 300, "反复紧刀、松刀，看拉刀位 CM 是否到位", "紧刀 M233（CM=1），松刀 M234（CM=0）。按当前位先发相反一侧。", {
    params: [param("cycles", "轮", 1, 200, 1)],
  }),
  item("主轴转速自动测试", "外设", ["peripheral", "spindle"], 180, 900, "按场景转主轴，核对 |S:| 和 |M:|", "综合套件：启停 1 轮、转速阶梯、实时倍率。倍率扫描会做一小段 XYZ 往返。结束或停止时发 M05。", {
    params: [param("rounds", "轮", 1, 100, 1)],
    choices: [choice("scenario", "场景", SPINDLE_SCENARIOS, "full_suite")],
  }),
  item("探针自动测试", "外设", ["peripheral"], 15, 300, "反复降下、升起探针，看探针位是否到位", "下移 M122（位=1），上移 M121（位=0）。", {
    params: [param("cycles", "轮", 1, 200, 1)],
  }),
  item("刀库门自动测试", "外设", ["peripheral", "door"], 15, 300, "反复开关刀库门，看门位 TD 是否到位", "开门 M117（TD=1），关门 M118（TD=0）。单侧等待上限 45 秒。", {
    params: [param("cycles", "轮", 1, 200, 1)],
  }),
  item("辅助设备自动测试", "外设", ["peripheral"], 30, 300, "风扇、吸盘和灯光各开一次再关一次", "不含喷淋、吹渣、主轴喷气。每条指令间隔约 1.2 秒。", {
    params: [param("cycles", "轮", 1, 100, 1)],
  }),
  item("排渣螺杆自动测试", "外设", ["peripheral", "chip"], 150, 900, "按场景运转前、左、右三路排渣螺杆", "综合套件依次跑基础启停、规范换向、速度阶梯、三路并发、实时和队列+实时，每段结束关停。", {
    params: [param("cycles", "轮", 1, 50, 1)],
    choices: [choice("scenario", "场景", CHIP_SCENARIOS, "full_suite")],
  }),
];

const BY_NAME = new Map(SUITE_ITEMS.map((spec) => [spec.name, spec]));
const ITEM_ORDER = SUITE_ITEMS.map((spec) => spec.name);

function item(name, category, tags, estSec, timeoutSec, tooltip, detail, extra = {}) {
  return {
    name,
    category,
    tags,
    estSec,
    timeoutSec,
    tooltip,
    detail,
    params: extra.params || [],
    choices: extra.choices || [],
    checks: extra.checks || [],
  };
}

function param(key, label, minimum, maximum, value) {
  return { key, label, minimum, maximum, value };
}

function choice(key, label, options, value) {
  return { key, label, options: options.map(([id, title]) => ({ id, title })), value };
}

function check(key, options, value) {
  return { key, options: options.map(([id, title]) => ({ id, title })), value: [...value] };
}

export function suiteItem(name) {
  return BY_NAME.get(name) || null;
}

export function checklistItems() {
  return SUITE_ITEMS.filter((spec) => spec.category === "外设" || spec.category === "刀库");
}

export function checklistView() {
  const items = checklistItems();
  return {
    header: items.filter((spec) => spec.name === SCREEN_SN_NAME),
    groups: [{ title: "外设", items: items.filter((spec) => spec.name !== SCREEN_SN_NAME) }],
    presets: checklistPresets(),
  };
}

export function checklistPresets() {
  const present = new Set(checklistItems().map((spec) => spec.name));
  const all = checklistItems().map((spec) => spec.name);
  return Object.entries(PRESET_DEFS).map(([name, listed]) => {
    const source = listed || (name === "新版本点检" || name === "整机全项" ? all : []);
    return { name, items: source.filter((itemName) => present.has(itemName)) };
  }).filter((preset) => preset.items.length).map((preset) => ({
    ...preset,
    label: `${preset.name}（${preset.items.length}项/约${formatDurationCn(estimateTotalSec(preset.items))}）`,
  }));
}

export function defaultRunOrder(names) {
  const selected = new Set(names);
  const ordered = ITEM_ORDER.filter((name) => selected.has(name));
  const extras = [...names].filter((name) => !BY_NAME.has(name) && !ordered.includes(name));
  return ordered.concat(extras);
}

export function estimateTotalSec(names, rounds = 1) {
  const perRound = [...names].reduce((sum, name) => sum + (BY_NAME.get(name)?.estSec || 60), 0);
  return perRound * Math.max(1, Number(rounds) || 1);
}

export function formatDurationCn(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remain = total % 60;
  if (hours) {
    return minutes ? `${hours}小时${minutes}分` : `${hours}小时`;
  }
  if (minutes) {
    return remain ? `${minutes}分${remain}秒` : `${minutes}分`;
  }
  return `${remain}秒`;
}

export function resultIsPass(result) {
  const text = String(result || "");
  if (!text) {
    return false;
  }
  const upper = text.toUpperCase();
  if (upper.startsWith("SKIP") || upper.startsWith("FAIL") || upper.includes("NG") || upper.includes("TIMEOUT") || upper.includes("STOPPED")) {
    return false;
  }
  return upper.includes("OK") || upper.includes("DONE") || upper.includes("PASS");
}

export function summarizeResults(results) {
  let pass = 0;
  let fail = 0;
  let skip = 0;
  for (const row of results || []) {
    const text = String(row.result || "");
    if (text.toUpperCase().startsWith("SKIP")) {
      skip += 1;
    } else if (resultIsPass(text)) {
      pass += 1;
    } else {
      fail += 1;
    }
  }
  const judged = pass + fail;
  return {
    total: pass + fail + skip,
    pass,
    fail,
    skip,
    rate: judged ? pass / judged : 0,
  };
}

export function formatSuiteReport(results, elapsedSec = 0) {
  const summary = summarizeResults(results);
  const lines = [
    "点检测试报告",
    `成功 ${summary.pass}，失败 ${summary.fail}，跳过 ${summary.skip}，耗时 ${Number(elapsedSec).toFixed(1)} 秒`,
  ];
  for (const row of results || []) {
    lines.push(`第${row.round}轮\t${row.name}\t${row.result}`);
  }
  return lines.join("\n");
}

export function defaultParams(spec) {
  const values = {};
  for (const one of spec?.params || []) {
    values[one.key] = one.value;
  }
  for (const one of spec?.choices || []) {
    values[one.key] = one.value;
  }
  for (const one of spec?.checks || []) {
    values[one.key] = [...one.value];
  }
  return values;
}

export function parseMsBits(text) {
  const matched = String(text || "").match(/<[^>]*MS:([0-9]+)/) || String(text || "").match(/MS:([0-9]+)/);
  return matched ? matched[1] : null;
}

export function getMsBit(bits, bitIndex) {
  const text = String(bits || "");
  if (bitIndex < 0 || bitIndex >= text.length) {
    return null;
  }
  const ch = text[bitIndex];
  return ch >= "0" && ch <= "9" ? Number(ch) : null;
}

export function msBitLabel(bitIndex, value) {
  const name = MS_NAMES[bitIndex] || `bit${bitIndex}`;
  if (value == null) {
    return `MS.${name}=?`;
  }
  const hint = MS_HINTS[bitIndex]?.[value] ?? String(value);
  return `MS.${name}=${value}(${hint})`;
}

function nowMs(io) {
  return typeof io.now === "function" ? io.now() : Date.now();
}

function aborted(stop) {
  return Boolean(stop?.requested || stop?.skip || stop?.itemAbort);
}

function haltResult(stop) {
  if (stop?.skip) {
    return { result: "SKIP:用户跳过" };
  }
  if (stop?.requested) {
    return { result: "STOPPED" };
  }
  if (stop?.itemAbort) {
    return { result: "TIMEOUT" };
  }
  return null;
}

async function waitSec(stop, sleep, seconds) {
  if (aborted(stop)) {
    return true;
  }
  let left = Math.max(0, Number(seconds) || 0);
  while (left > 0) {
    const slice = Math.min(0.05, left);
    await sleep(slice * 1000);
    left -= slice;
    if (aborted(stop)) {
      return true;
    }
  }
  return false;
}

function clampInt(value, fallback, minimum, maximum) {
  const parsed = Number.parseInt(value, 10);
  if (!Number.isFinite(parsed)) {
    return fallback;
  }
  return Math.min(maximum, Math.max(minimum, parsed));
}

async function waitBitIn(bitIndex, targets, timeoutSec, io) {
  const want = new Set(targets);
  const origin = io.mark?.() ?? 0;
  const started = nowMs(io);
  let last = null;
  let lastQuery = 0;
  while ((nowMs(io) - started) / 1000 < timeoutSec) {
    if (aborted(io.stop)) {
      return { elapsed: -1, value: last };
    }
    let text = io.cachedStatusSince?.(origin) || "";
    last = getMsBit(parseMsBits(text), bitIndex);
    if ((last == null || !want.has(last)) && nowMs(io) - lastQuery >= 1000) {
      const fresh = await io.query();
      lastQuery = nowMs(io);
      text = parseMsBits(fresh) ? fresh : (io.cachedStatusSince?.(origin) || "");
      last = getMsBit(parseMsBits(text), bitIndex);
    }
    if (last != null && want.has(last)) {
      return { elapsed: (nowMs(io) - started) / 1000, value: last };
    }
    if (await waitSec(io.stop, io.sleep, 0.15)) {
      return { elapsed: -1, value: last };
    }
  }
  return { elapsed: -1, value: last };
}

export async function runMsBitCycle(options) {
  const spec = options.spec;
  const io = options.io;
  const log = options.log || (() => {});
  const cycles = clampInt(options.cycles, 1, 1, 100000);
  let okRounds = 0;
  for (let index = 0; index < cycles; index += 1) {
    if (aborted(io.stop)) {
      break;
    }
    const settled = await waitBitIn(spec.bitIndex, spec.settleValues, 15, io);
    if (settled.elapsed < 0) {
      log(`[ERROR] 第 ${index + 1} 轮: 等待位稳定超时/停止`);
      if (aborted(io.stop)) {
        break;
      }
      continue;
    }
    const current = settled.value;
    if (current == null) {
      log(`[ERROR] 第 ${index + 1} 轮: 周期 MS 无数据`);
      if (aborted(io.stop)) {
        break;
      }
      continue;
    }
    const first = current === 1
      ? [spec.cmdSet0, spec.label0, 0]
      : [spec.cmdSet1, spec.label1, 1];
    const second = current === 1
      ? [spec.cmdSet1, spec.label1, 1]
      : [spec.cmdSet0, spec.label0, 0];
    log(`第 ${index + 1} 轮: 位=${current} → ${first[1]}(${first[0]})`);
    await io.send(first[0]);
    const side1 = await waitBitIn(spec.bitIndex, [first[2]], spec.timeoutSec, io);
    if (side1.elapsed < 0) {
      log(`[ERROR] 等待到位超时：当前 ${msBitLabel(spec.bitIndex, side1.value)}，目标=${first[2]}`);
      if (aborted(io.stop)) {
        break;
      }
      continue;
    }
    await io.send(second[0]);
    const side2 = await waitBitIn(spec.bitIndex, [second[2]], spec.timeoutSec, io);
    if (side2.elapsed < 0) {
      log(`[ERROR] 等待到位超时：当前 ${msBitLabel(spec.bitIndex, side2.value)}，目标=${second[2]}`);
      if (aborted(io.stop)) {
        break;
      }
      continue;
    }
    okRounds += 1;
    log(`第 ${index + 1} 轮: ${first[1]} ${side1.elapsed.toFixed(2)}s, ${second[1]} ${side2.elapsed.toFixed(2)}s`);
  }
  if (okRounds >= cycles) {
    return { result: "OK", okRounds, cycles };
  }
  return { ...(haltResult(io.stop) || { result: "NG" }), okRounds, cycles };
}

export async function runStepList(options) {
  const steps = options.steps || [];
  const io = options.io;
  const log = options.log || (() => {});
  const cycles = clampInt(options.cycles, 1, 1, 100000);
  const intervalMs = Math.max(50, Number(options.intervalMs) || 1200);
  let done = 0;
  for (let index = 0; index < cycles; index += 1) {
    if (aborted(io.stop)) {
      break;
    }
    log(`第 ${index + 1}/${cycles} 轮开始`);
    let stopped = false;
    for (let stepIndex = 0; stepIndex < steps.length; stepIndex += 1) {
      if (aborted(io.stop)) {
        stopped = true;
        break;
      }
      const step = steps[stepIndex];
      if (!step.command) {
        log(`  ${step.label}`);
        continue;
      }
      log(`  ${step.label}: ${step.command}`);
      await io.send(step.command);
      const last = index === cycles - 1 && stepIndex === steps.length - 1;
      if (!last && await waitSec(io.stop, io.sleep, intervalMs / 1000)) {
        stopped = true;
        break;
      }
    }
    if (stopped) {
      break;
    }
    done += 1;
  }
  if (done >= cycles) {
    return { result: "OK", okRounds: done, cycles };
  }
  return { ...(haltResult(io.stop) || { result: "NG" }), okRounds: done, cycles };
}

function hexByte(value) {
  return `0x${(value & 0xff).toString(16).toUpperCase().padStart(2, "0")}`;
}

export function openAugerCmd(mOn, percent = 100) {
  const limited = Math.max(0, Math.min(100, Number(percent) || 0));
  const milli = Math.round(limited);
  return `M${mOn}.${String(milli).padStart(3, "0")}`;
}

function closeAll(screws, tag = "收尾关停") {
  return screws.map((screw) => ({ label: `${tag}-${screw.name}关`, command: `M${screw.close}` }));
}

function basicSteps(screws) {
  const steps = [];
  for (const screw of screws) {
    steps.push({ label: `${screw.name}开`, command: openAugerCmd(screw.open, 100) });
    steps.push({ label: `${screw.name}关`, command: `M${screw.close}` });
  }
  return steps;
}

function directionSteps(screws) {
  const steps = [];
  for (const screw of screws) {
    steps.push(
      { label: `${screw.name}正转`, command: screw.fwd },
      { label: `${screw.name}开(正转)`, command: openAugerCmd(screw.open, 100) },
      { label: `${screw.name}关`, command: `M${screw.close}` },
      { label: `${screw.name}反转`, command: screw.rev },
      { label: `${screw.name}开(反转)`, command: openAugerCmd(screw.open, 100) },
      { label: `${screw.name}关`, command: `M${screw.close}` },
    );
  }
  return steps;
}

function speedSteps(screws) {
  const steps = [];
  for (const screw of screws) {
    steps.push({ label: `${screw.name}正转`, command: screw.fwd });
    for (const pct of [0, 50, 100]) {
      steps.push({ label: `${screw.name}开(${pct}%)`, command: openAugerCmd(screw.open, pct) });
      steps.push({ label: `${screw.name}关`, command: `M${screw.close}` });
    }
  }
  return steps;
}

function concurrentSteps(screws) {
  return [
    ...screws.map((screw) => ({ label: `${screw.name}正转`, command: screw.fwd })),
    ...screws.map((screw) => ({ label: `${screw.name}开(并发)`, command: openAugerCmd(screw.open, 100) })),
    ...screws.map((screw) => ({ label: `${screw.name}关(并发)`, command: `M${screw.close}` })),
  ];
}

function realtimeSteps(screws) {
  const steps = [];
  for (const screw of screws) {
    steps.push(
      { label: `${screw.name}实时正转`, command: hexByte(screw.rtFwd) },
      { label: `${screw.name}实时开`, command: hexByte(screw.rtOn) },
      { label: `${screw.name}实时关`, command: hexByte(screw.rtOff) },
      { label: `${screw.name}实时反转`, command: hexByte(screw.rtRev) },
      { label: `${screw.name}实时开`, command: hexByte(screw.rtOn) },
      { label: `${screw.name}实时关`, command: hexByte(screw.rtOff) },
    );
  }
  return steps;
}

function mixedSteps(screws) {
  const steps = [];
  for (const screw of screws) {
    steps.push(
      { label: `${screw.name}队列正转`, command: screw.fwd },
      { label: `${screw.name}队列开`, command: openAugerCmd(screw.open, 100) },
      { label: `${screw.name}队列关`, command: `M${screw.close}` },
      { label: `${screw.name}实时正转`, command: hexByte(screw.rtFwd) },
      { label: `${screw.name}实时开`, command: hexByte(screw.rtOn) },
      { label: `${screw.name}实时关`, command: hexByte(screw.rtOff) },
    );
  }
  return steps;
}

export function buildChipAugerSteps(scenarioId) {
  const known = new Set(CHIP_SCENARIOS.map(([id]) => id));
  const scenario = known.has(scenarioId) ? scenarioId : "dir_switch_safe";
  const screws = SCREWS;
  let steps = [];
  let appendClose = true;
  if (scenario === "basic_on_off") {
    steps = basicSteps(screws);
  } else if (scenario === "dir_switch_safe") {
    steps = directionSteps(screws);
  } else if (scenario === "speed_steps") {
    steps = speedSteps(screws);
  } else if (scenario === "triple_concurrent") {
    steps = concurrentSteps(screws);
  } else if (scenario === "realtime") {
    steps = realtimeSteps(screws);
  } else if (scenario === "mixed_queue_rt") {
    steps = mixedSteps(screws);
  } else if (scenario === "stress_cycle") {
    steps = [
      ...directionSteps(screws),
      ...closeAll(screws, "换向后关停"),
      ...speedSteps(screws),
      ...closeAll(screws, "速度后关停"),
      ...concurrentSteps(screws),
    ];
  } else if (scenario === "full_suite") {
    const parts = [
      ["基础启停", basicSteps(screws)],
      ["规范换向", directionSteps(screws)],
      ["速度阶梯", speedSteps(screws)],
      ["三路并发", concurrentSteps(screws)],
      ["实时通道", realtimeSteps(screws)],
      ["队列+实时", mixedSteps(screws)],
    ];
    steps = [];
    for (const [title, part] of parts) {
      steps.push({ label: `── ${title} ──`, command: "" });
      steps.push(...part, ...closeAll(screws, `${title}收尾`));
    }
    appendClose = false;
  }
  if (appendClose) {
    steps.push(...closeAll(screws));
  }
  return steps;
}

function parseModal(text, key) {
  const matched = String(text || "").match(new RegExp(`\\|${key}:(\\d+)`));
  return matched ? Number(matched[1]) : null;
}

function parseSpindleRpm(text) {
  const matched = String(text || "").match(/\|S:([^|>]+)/);
  if (!matched) {
    return null;
  }
  const value = Number(matched[1].trim());
  return Number.isFinite(value) ? value : null;
}

function parseMeasuredRpm(text) {
  const matched = String(text || "").match(/\|SP:([^|>]+)/);
  if (!matched) {
    return null;
  }
  const value = Number(matched[1].trim());
  return Number.isFinite(value) ? value : null;
}

function statusLine(text) {
  const lines = String(text || "").match(/<[^>]*>/g) || [];
  if (!lines.length) {
    return String(text || "");
  }
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    if (["|M:", "|SS:", "|SP:", "|FS:"].some((key) => lines[index].includes(key))) {
      return lines[index];
    }
  }
  return lines[lines.length - 1];
}

export function spindleStopped(text) {
  const line = statusLine(text);
  if (!line) {
    return false;
  }
  const measured = parseMeasuredRpm(line);
  if (measured != null && Math.abs(measured) > 1) {
    return false;
  }
  if (parseModal(line, "SS") === 5 || parseModal(line, "M") === 5) {
    return true;
  }
  return measured != null && Math.abs(measured) <= 1;
}

export function spindleWithinTol(got, expect) {
  const band = Math.max(S_TOL_ABS, Math.abs(expect) * S_TOL_RATIO);
  return Math.abs(got - expect) <= band;
}

function compactNum(value) {
  return String(Number(Number(value).toFixed(6)));
}

export async function runSpindleSpeed(options) {
  const io = options.io;
  const log = options.log || (() => {});
  const known = new Set(SPINDLE_SCENARIOS.map(([id]) => id));
  const scenario = known.has(options.scenario) ? options.scenario : "start_stop";
  const rounds = clampInt(options.rounds, 1, 1, 100000);
  const holdSec = 1.5;
  const gapSec = 0.4;
  const rpmHi = START_STOP_MAX;
  const baseRpm = Math.max(0, Math.min(rpmHi, clampInt(options.baseRpm, 3000, 0, rpmHi)));
  const randomInt = options.randomInt || ((min, max) => min + Math.floor(Math.random() * (max - min + 1)));
  const report = {
    scenario,
    roundsDone: 0,
    stepsOk: 0,
    checksOk: 0,
    checksFail: 0,
    detail: "",
  };
  const titles = Object.fromEntries(SPINDLE_SCENARIOS);
  log(`开始 [${titles[scenario] || scenario}] 基准S=${baseRpm} 轮次=${rounds}`);

  async function check(tag, expectS, expectM) {
    let text = "";
    try {
      text = await io.query() || "";
    } catch (err) {
      report.checksFail += 1;
      log(`  [${tag}] 状态查询失败: ${err.message || err}`);
      return false;
    }
    if (!String(text).trim()) {
      report.checksFail += 1;
      log(`  [${tag}] 状态空，无法校验`);
      return false;
    }
    let ok = true;
    if (expectM != null) {
      const got = parseModal(text, "M");
      if (got == null) {
        log(`  [${tag}] 无 |M: 字段（跳过模态校验）`);
      } else if (got !== expectM) {
        ok = false;
        log(`  [${tag}] |M:=${got} 期望 ${expectM} → NG`);
      } else {
        log(`  [${tag}] |M:=${got} OK`);
      }
    }
    if (expectS != null) {
      const got = parseSpindleRpm(text);
      if (got == null) {
        log(`  [${tag}] 无 |S: 字段（跳过转速校验）`);
      } else if (!spindleWithinTol(got, expectS)) {
        ok = false;
        log(`  [${tag}] |S:=${got} 期望≈${expectS} → NG`);
      } else {
        log(`  [${tag}] |S:=${got}≈${expectS} OK`);
      }
    }
    if (ok) {
      report.checksOk += 1;
    } else {
      report.checksFail += 1;
    }
    return ok;
  }

  async function xyzPath() {
    const distance = 5;
    const feed = 2000;
    const wait = Math.max(0.25, distance / feed * 60 + 0.2);
    const segs = [
      ["XYZ+X", `G91 G1 X${compactNum(distance)} F${compactNum(feed)}`],
      ["XYZ+Y", `G91 G1 Y${compactNum(distance)} F${compactNum(feed)}`],
      ["XYZ+Z", `G91 G1 Z${compactNum(distance)} F${compactNum(feed)}`],
      ["XYZ-X", `G91 G1 X${compactNum(-distance)} F${compactNum(feed)}`],
      ["XYZ-Y", `G91 G1 Y${compactNum(-distance)} F${compactNum(feed)}`],
      ["XYZ-Z", `G91 G1 Z${compactNum(-distance)} F${compactNum(feed)}`],
    ];
    log("  XYZ往返：ΔXY=5 ΔZ=5mm F=2000（观测倍率/进给）");
    for (const [label, command] of segs) {
      log(`  ${label}: ${command}`);
      await io.send(command);
      report.stepsOk += 1;
      if (await waitSec(io.stop, io.sleep, wait)) {
        return false;
      }
    }
    return true;
  }

  async function stopAndSettle() {
    log("  停止: M05");
    await io.send("M05");
    log("  等待主轴停稳");
    const started = nowMs(io);
    while ((nowMs(io) - started) / 1000 < SPINDLE_STOP_TIMEOUT_SEC) {
      if (aborted(io.stop)) {
        return false;
      }
      const text = await io.query();
      if (spindleStopped(text)) {
        log(`  主轴已停稳，再等待 ${SPINDLE_STOP_SETTLE_SEC}s`);
        return !(await waitSec(io.stop, io.sleep, SPINDLE_STOP_SETTLE_SEC));
      }
      if (await waitSec(io.stop, io.sleep, 0.25)) {
        return false;
      }
    }
    report.checksFail += 1;
    report.detail = `FAIL: 主轴停稳超时 ${SPINDLE_STOP_TIMEOUT_SEC}s`;
    log(report.detail);
    return false;
  }

  async function oneStartStop() {
    const rpm = randomInt(START_STOP_MIN, rpmHi);
    log(`  正转 S${rpm}: M03 S${rpm}`);
    await io.send(`M03 S${rpm}`);
    if (await waitSec(io.stop, io.sleep, holdSec)) {
      return false;
    }
    if (!(await check(`S${rpm}`, rpm, 3))) {
      return false;
    }
    report.stepsOk += 1;
    if (!(await stopAndSettle())) {
      return false;
    }
    if (!(await check("M05", null, 5))) {
      return false;
    }
    report.stepsOk += 1;
    return true;
  }

  async function oneSpeedSteps() {
    for (const rpm of SPEED_STEPS) {
      log(`  正转 S${rpm}: M03 S${rpm}`);
      await io.send(`M03 S${rpm}`);
      if (await waitSec(io.stop, io.sleep, holdSec)) {
        return false;
      }
      if (!(await check(`S${rpm}`, rpm, 3))) {
        return false;
      }
      report.stepsOk += 1;
      if (!(await stopAndSettle())) {
        return false;
      }
      report.stepsOk += 1;
    }
    return true;
  }

  async function oneOverride(realtime) {
    log(`  正转(基准): M03 S${baseRpm}`);
    await io.send(`M03 S${baseRpm}`);
    if (await waitSec(io.stop, io.sleep, holdSec)) {
      return false;
    }
    if (!(await check("基准", baseRpm, 3))) {
      return false;
    }
    report.stepsOk += 1;
    for (let index = 0; index < OVERRIDE_PCTS.length; index += 1) {
      const pct = OVERRIDE_PCTS[index];
      const command = realtime ? hexByte(0xd0 + index) : `M${225 + index}`;
      const expect = baseRpm * (pct / 100);
      log(`  ${realtime ? "实时" : ""}倍率${pct}%: ${command}`);
      await io.send(command);
      if (await waitSec(io.stop, io.sleep, Math.max(0.15, Math.min(holdSec, 0.5)))) {
        return false;
      }
      if (!(await xyzPath())) {
        return false;
      }
      if (!(await check(`倍率${pct}%`, expect, 3))) {
        return false;
      }
      report.stepsOk += 1;
    }
    if (!(await stopAndSettle())) {
      return false;
    }
    report.stepsOk += 1;
    return true;
  }

  const runners = {
    start_stop: oneStartStop,
    speed_steps: oneSpeedSteps,
    override_queue: () => oneOverride(false),
    override_realtime: () => oneOverride(true),
    full_suite: async () => {
      log("── 启停 ──");
      if (!(await oneStartStop())) {
        return false;
      }
      log("── 转速阶梯 ──");
      if (!(await oneSpeedSteps())) {
        return false;
      }
      log("── 实时倍率 ──");
      return oneOverride(true);
    },
  };

  try {
    for (let index = 0; index < rounds; index += 1) {
      if (aborted(io.stop)) {
        report.detail = haltResult(io.stop)?.result || "STOPPED";
        break;
      }
      log(`第 ${index + 1}/${rounds} 轮`);
      if (!(await runners[scenario]())) {
        if (!report.detail) {
          report.detail = report.checksFail > 0 && !aborted(io.stop)
            ? `FAIL: 状态校验失败 ${report.checksFail} 项`
            : (haltResult(io.stop)?.result || "STOPPED");
        }
        try {
          await io.send("M05");
        } catch {
          /* 停主轴失败不再覆盖原结果 */
        }
        break;
      }
      if (await waitSec(io.stop, io.sleep, index === rounds - 1 ? 0 : gapSec)) {
        report.detail = haltResult(io.stop)?.result || "STOPPED";
        break;
      }
      report.roundsDone += 1;
    }
    if (!report.detail) {
      report.detail = report.checksFail > 0 ? `FAIL: 状态校验失败 ${report.checksFail} 项` : "完成";
    }
  } catch (err) {
    report.detail = `FAIL: ${err.message || err}`;
    try {
      await io.send("M05");
    } catch {
      /* 同上 */
    }
  }
  const result = report.roundsDone > 0 && report.checksFail === 0 && !/^(STOPPED|FAIL|TIMEOUT|SKIP)/.test(report.detail)
    ? "OK"
    : (report.detail.startsWith("FAIL") || report.detail === "NG" ? "NG" : report.detail);
  const summary = `${result === "OK" ? "OK" : result.startsWith("SKIP") ? "SKIP" : result.includes("STOPPED") ? "STOPPED" : result.includes("TIMEOUT") ? "TIMEOUT" : "NG"} | ${titles[scenario] || scenario} 轮次=${report.roundsDone} 步骤=${report.stepsOk} 校验=${report.checksOk}/${report.checksOk + report.checksFail}`;
  log(summary);
  return { result: result === "完成" ? "OK" : result, detail: report.detail, summary };
}

function parseJsObject(blob) {
  try {
    return JSON.parse(blob);
  } catch {
    /* 设备常回单引号字面量 */
  }
  try {
    const quoted = blob.replace(/'([^'\\]*)'/g, (_, inner) => JSON.stringify(inner));
    const keyed = quoted.replace(/([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:/g, '$1"$2":');
    return JSON.parse(keyed);
  } catch {
    return null;
  }
}

function extractToolObjects(text) {
  const source = String(text || "");
  const objects = [];
  let cursor = 0;
  while (cursor < source.length) {
    const key = source.indexOf("toolData", cursor);
    if (key < 0) {
      break;
    }
    const brace = source.lastIndexOf("{", key);
    if (brace < 0) {
      cursor = key + 8;
      continue;
    }
    let depth = 0;
    let end = -1;
    for (let index = brace; index < source.length; index += 1) {
      if (source[index] === "{") {
        depth += 1;
      } else if (source[index] === "}") {
        depth -= 1;
        if (depth === 0) {
          end = index;
          break;
        }
      }
    }
    if (end < 0) {
      break;
    }
    const parsed = parseJsObject(source.slice(brace, end + 1));
    if (parsed && typeof parsed === "object") {
      objects.push(parsed);
    }
    cursor = end + 1;
  }
  return objects;
}

export function parseToolDataMatrix(text) {
  const objects = extractToolObjects(text);
  const slots = new Map();
  let legacy = null;
  for (const obj of objects) {
    const rows = obj.toolData;
    if (!Array.isArray(rows)) {
      continue;
    }
    if (rows.length && Array.isArray(rows[0])) {
      legacy = rows;
      continue;
    }
    if (obj.T == null) {
      continue;
    }
    const index = Number(obj.T) - 1;
    if (!Number.isInteger(index) || index < 0) {
      continue;
    }
    slots.set(index, rows.length === 1 && rows[0] == null ? null : rows.slice());
  }
  if (legacy) {
    return legacy;
  }
  if (!slots.size) {
    return null;
  }
  const merged = Array(Math.max(...slots.keys()) + 1).fill(null);
  for (const [index, row] of slots) {
    merged[index] = row;
  }
  return merged;
}

export function buildRfidWriteCommand(toolNo, profile) {
  return `$|N${toolNo}|T${profile.type}|C${profile.coating}|A${profile.angle}|BD${profile.blade_diameter}|HD${profile.hilt_diameter}|SD${profile.shoulder_diameter}|P${profile.pitch}|BL${profile.blade_length}|SL${profile.shoulder_length}|O${profile.overall}|F${profile.flutes}|U${profile.use_time}|`;
}

export function rfidProfiles(toolNumbers) {
  return toolNumbers.map((toolNo, offset) => {
    const profile = { ...RFID_BASE, use_time: USE_TIMES[offset % USE_TIMES.length] };
    return { toolNo, profile, expected: profileToRow(profile), command: buildRfidWriteCommand(toolNo, profile) };
  });
}

function profileToRow(profile) {
  return [
    "type", "coating", "angle", "blade_diameter", "hilt_diameter", "shoulder_diameter",
    "pitch", "blade_length", "shoulder_length", "overall", "flutes", "use_time",
  ].map((key) => Number(profile[key]));
}

export function rfidRowsMatch(actual, expected) {
  if (!Array.isArray(actual) || actual.length !== expected.length) {
    return false;
  }
  if (actual.length === 1 && actual[0] == null) {
    return false;
  }
  return expected.every((target, index) => {
    const value = Number(actual[index]);
    return Number.isFinite(value) && Math.abs(value - Number(target)) <= 0.001;
  });
}

export async function runRfid(options) {
  const io = options.io;
  const log = options.log || (() => {});
  const tools = [...new Set((options.toolNumbers || []).map((value) => clampInt(value, 0, 1, 5)))].filter((value) => value >= 1).sort((a, b) => a - b);
  const rounds = clampInt(options.roundCount, 1, 1, 100000);
  const reads = clampInt(options.readsPerRound, 3, 1, 1000);
  if (!tools.length) {
    return { result: "NG", detail: "请至少选择一把刀" };
  }
  const jobs = rfidProfiles(tools);
  const names = tools.map((toolNo) => `T${toolNo}`).join(",");
  log(`开始 RFID 读写测试：共 ${rounds} 轮，每轮先写入 ${names}，再连续读取 ${reads} 次`);
  let roundOk = 0;
  for (let round = 1; round <= rounds; round += 1) {
    if (aborted(io.stop)) {
      return haltResult(io.stop);
    }
    log(`===== 第 ${round}/${rounds} 轮：写入 ${names} =====`);
    for (const job of jobs) {
      if (aborted(io.stop)) {
        return haltResult(io.stop);
      }
      log(`第 ${round} 轮写入 T${job.toolNo}：U=${job.profile.use_time} -> ${job.command}`);
      await io.send(`$200=${job.toolNo}`);
      if (await waitSec(io.stop, io.sleep, 0.4)) {
        return haltResult(io.stop);
      }
      await io.send(job.command);
      if (await waitSec(io.stop, io.sleep, 2)) {
        return haltResult(io.stop);
      }
    }
    if (await waitSec(io.stop, io.sleep, 2)) {
      return haltResult(io.stop);
    }
    let readOk = 0;
    for (let read = 1; read <= reads; read += 1) {
      if (aborted(io.stop)) {
        return haltResult(io.stop);
      }
      log(`第 ${round} 轮读取 ${read}/${reads}：发送 $A`);
      const text = await io.send("$A");
      const matrix = parseToolDataMatrix(text);
      const failed = [];
      if (!matrix || matrix.length < Math.max(...tools)) {
        failed.push(...tools);
        log(`第 ${round} 轮第 ${read} 次读取失败：未解析到 toolData`);
      } else {
        for (const job of jobs) {
          if (!rfidRowsMatch(matrix[job.toolNo - 1], job.expected)) {
            failed.push(job.toolNo);
          }
        }
        if (failed.length) {
          log(`第 ${round} 轮第 ${read} 次读取失败：${failed.map((toolNo) => `T${toolNo}`).join(",")}`);
        } else {
          readOk += 1;
          log(`第 ${round} 轮第 ${read} 次读取成功：${names} 数据全部匹配`);
        }
      }
      if (read < reads && await waitSec(io.stop, io.sleep, 0.5)) {
        return haltResult(io.stop);
      }
    }
    const ok = readOk === reads;
    if (ok) {
      roundOk += 1;
    }
    log(`第 ${round} 轮完成：读取成功 ${readOk}/${reads}，${ok ? "OK" : "NG"}`);
  }
  const result = roundOk === rounds ? "OK" : "NG";
  log(`RFID 读写测试完成：结果 ${result}`);
  return { result, detail: `${roundOk}/${rounds}` };
}

export async function runScreenSn(options) {
  const io = options.io;
  const log = options.log || (() => {});
  log("开始读取 SN 和小屏硬件版本");
  log("发送: REQUEST_SN_HWVERSION");
  let text = "";
  try {
    text = await io.send("REQUEST_SN_HWVERSION");
  } catch (err) {
    return { result: `FAIL: ${err.message || err}` };
  }
  if (aborted(io.stop) && !parseReportSn(text)) {
    return haltResult(io.stop);
  }
  const parsed = parseReportSn(text);
  if (!parsed) {
    log("未读到 REPORT_SN_HWVERSION");
    return { result: "NG", detail: "未读到小屏硬件版本和 SN" };
  }
  log(`小屏硬件版本：${parsed.hw || "—"}`);
  log(`SN：${parsed.sn || "—"}`);
  if (!parsed.hw || !parsed.sn) {
    return { result: "NG", detail: `硬件版本 ${parsed.hw || "—"}，SN ${parsed.sn || "—"}`, hw: parsed.hw, sn: parsed.sn };
  }
  return { result: `OK 硬件版本 ${parsed.hw} SN ${parsed.sn}`, hw: parsed.hw, sn: parsed.sn };
}

export async function runChecklistItem(options) {
  const spec = suiteItem(options.name);
  const io = options.io;
  const log = options.log || (() => {});
  const values = { ...defaultParams(spec), ...(options.params || {}) };
  if (!spec) {
    return { result: "NG", detail: "未知套件项" };
  }
  if (aborted(io.stop)) {
    return haltResult(io.stop);
  }
  if (spec.name === SCREEN_SN_NAME) {
    return runScreenSn({ io, log });
  }
  if (spec.name === "RFID读写测试") {
    return runRfid({
      io,
      log,
      toolNumbers: values.tool_numbers,
      roundCount: values.round_count,
      readsPerRound: values.reads_per_round,
    });
  }
  if (MS_SPECS[spec.name]) {
    return runMsBitCycle({
      io,
      log,
      spec: MS_SPECS[spec.name],
      cycles: values.cycles,
    });
  }
  if (spec.name === "主轴转速自动测试") {
    return runSpindleSpeed({
      io,
      log,
      scenario: values.scenario,
      rounds: values.rounds,
      baseRpm: 3000,
      randomInt: options.randomInt,
    });
  }
  if (spec.name === "辅助设备自动测试") {
    return runStepList({
      io,
      log,
      cycles: values.cycles,
      intervalMs: 1200,
      steps: AUX_STEPS.map(([label, command]) => ({ label, command })),
    });
  }
  if (spec.name === "排渣螺杆自动测试") {
    return runStepList({
      io,
      log,
      cycles: values.cycles,
      intervalMs: 500,
      steps: buildChipAugerSteps(values.scenario),
    });
  }
  return { result: "NG", detail: "这项还不能在网页执行" };
}

function delay(ms) {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

export async function runSuite(options) {
  const names = defaultRunOrder(options.names || []);
  const rounds = clampInt(options.rounds, 1, 1, 9999);
  const failFast = options.failFast !== false;
  const stop = options.stop || { requested: false, skip: false, itemAbort: false };
  const log = options.log || (() => {});
  const results = [];
  const total = names.length * rounds;
  let index = 0;
  let stopped = false;
  for (let round = 1; round <= rounds && !stopped; round += 1) {
    for (const name of names) {
      index += 1;
      if (stop.requested) {
        stopped = true;
        break;
      }
      stop.itemAbort = false;
      options.onStep?.({ phase: "start", name, round, index, total });
      log(`—— ${name} 第 ${round}/${rounds} 轮 ——`);
      const limit = options.timeoutMsFor?.(name) ?? (suiteItem(name)?.timeoutSec || 600) * 1000;
      let settled = false;
      let timer = null;
      const done = (options.runItem || runChecklistItem)({
        name,
        params: options.paramsFor?.(name) || {},
        io: { ...options.io, stop },
        log,
        randomInt: options.randomInt,
      });
      const report = await new Promise((resolve) => {
        timer = setTimeout(() => {
          if (settled) {
            return;
          }
          settled = true;
          stop.itemAbort = true;
          log(`!!! 超时: ${name}（上限 ${Math.round(limit / 1000)}s）`);
          resolve({ result: "TIMEOUT" });
        }, limit);
        Promise.resolve(done).then(
          (value) => {
            if (settled) {
              return;
            }
            settled = true;
            clearTimeout(timer);
            resolve(value || { result: "NG" });
          },
          (err) => {
            if (settled) {
              return;
            }
            settled = true;
            clearTimeout(timer);
            resolve({ result: `FAIL: ${err.message || err}` });
          },
        );
      });
      if (String(report.result || "").startsWith("TIMEOUT") || stop.itemAbort) {
        await Promise.race([Promise.resolve(done).catch(() => {}), delay(2000)]);
      }
      clearTimeout(timer);
      if (stop.skip) {
        report.result = "SKIP:用户跳过";
        stop.skip = false;
      }
      stop.itemAbort = false;
      results.push({ name, round, result: report.result, detail: report.detail || "" });
      log(`${name}: ${report.result}`);
      options.onStep?.({ phase: "end", name, round, index, total, report });
      if (stop.requested) {
        stopped = true;
        break;
      }
      if (failFast && !String(report.result).toUpperCase().startsWith("SKIP") && !resultIsPass(report.result)) {
        log("失败即停");
        stopped = true;
        break;
      }
    }
  }
  return { results, stopped, summary: summarizeResults(results) };
}
