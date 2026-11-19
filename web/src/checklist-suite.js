/**
 * 点检测试套件。对齐桌面顶层「点检测试」的外设项：
 * 勾选后按注册表顺序串行执行，对照 MS 位、计时和读回。
 * 原理回归在专项测试的「回归」页，不在这里。
 */
import { parseStatusText, runFeedOverrideAuto } from "./feed-override.js";
import { isIdle, parseMpos } from "./motion.js";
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

const MS_NAMES = { 27: "TD", 28: "CM", 29: "PM", 37: "VCS" };
const MS_HINTS = {
  27: { 0: "关", 1: "开", 2: "中间", 3: "正在运动" },
  28: { 0: "松", 1: "紧", 2: "中间", 3: "正在运动", 4: "限位异常", 5: "急停态未知", 6: "紧刀中", 7: "松刀中" },
  29: { 0: "升", 1: "降", 2: "中间", 3: "正在运动", 4: "限位异常", 5: "急停态未知", 6: "下降中", 7: "上升中" },
  37: { 0: "松开", 1: "夹紧", 6: "初始静止" },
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
  虎钳自动测试: {
    bitIndex: 37,
    cmdSet1: "M242",
    cmdSet0: "M241",
    label1: "夹紧",
    label0: "松开",
    timeoutSec: 30,
    settleValues: [0, 1, 6],
    allowMissingBit: true,
    intervalMs: 3000,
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
  ["full_suite", "综合套件"],
];
const SPINDLE_RUNNABLE = new Set([
  ...SPINDLE_SCENARIOS.map(([id]) => id),
  "override_queue",
  "override_realtime",
]);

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
  item("主轴转速自动测试", "外设", ["peripheral", "spindle"], 180, 900, "按场景转主轴，核对 |S:| 和 |M:|", "可选启停、转速阶梯或综合套件。综合套件末段做实时倍率，每档后 XYZ 往返。结束或停止时发 M05。", {
    params: [param("rounds", "轮", 1, 100, 1)],
    choices: [choice("scenario", "场景", SPINDLE_SCENARIOS, "full_suite")],
  }),
  item("探针自动测试", "外设", ["peripheral"], 15, 300, "反复降下、升起探针，看探针位是否到位", "下移 M122（位=1），上移 M121（位=0）。", {
    params: [param("cycles", "轮", 1, 200, 1)],
  }),
  item("进给倍率自动测试", "外设", ["peripheral", "feed"], 120, 3600, "沿 X 来回，每程把实时进给倍率从 10% 打到 150%", "次数是来回。1 次 = 去程 + 回程。先读机械坐标 X 和 $130 决定去程方向。不含 0%。停止时缓停。", {
    params: [
      param("distance_mm", "距离", 10, 200, 100),
      param("feed_mm_min", "F", 50, 3000, 300),
      param("cycles", "次", 1, 50, 1),
    ],
  }),
  item("刀库门自动测试", "外设", ["peripheral", "door"], 15, 300, "反复开关刀库门，看门位 TD 是否到位", "开门 M117（TD=1），关门 M118（TD=0）。单侧等待上限 45 秒。", {
    params: [param("cycles", "轮", 1, 200, 1)],
  }),
  item("反复换刀自动测试", "外设", ["peripheral", "magazine", "toolchange"], 90, 600, "按勾选刀号发 T，等到状态刀号一致", "含 T0 还刀。单次等待上限 120 秒，到位后再等 0.5 秒。", {
    params: [param("cycles", "次", 1, 20, 1)],
    checks: [check("tool_numbers", [[0, "T0"], [1, "T1"], [2, "T2"], [3, "T3"], [4, "T4"], [5, "T5"]], [1])],
  }),
  item("虎钳自动测试", "外设", ["peripheral", "vise"], 12, 180, "按虎钳位反向夹紧、松开", "夹紧 M242，松开 M241。只有 0/1 等到位；运动中、初始静止或缺位按约 3 秒间隔发令。", {
    params: [param("cycles", "轮", 1, 50, 1)],
  }),
  item("第四轴往返丢步检查", "外设", ["peripheral", "aaxis"], 20, 300, "A 轴 ±5° 往返，核对是否回到起点", "进给 20000°/min，容差 0.05°。点检默认 1 轮。", {
    params: [param("rounds", "轮", 1, 20, 1)],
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

async function readMsBit(bitIndex, io) {
  const fresh = await io.query();
  const fromFresh = getMsBit(parseMsBits(fresh), bitIndex);
  if (fromFresh != null) {
    return fromFresh;
  }
  return getMsBit(parseMsBits(io.cachedStatus?.() || ""), bitIndex);
}

async function waitAction(spec, target, closedLoop, intervalSec, io) {
  if (!closedLoop) {
    const halted = await waitSec(io.stop, io.sleep, intervalSec);
    return halted ? -1 : intervalSec;
  }
  const waited = await waitBitIn(spec.bitIndex, [target], spec.timeoutSec || 30, io);
  return waited.elapsed;
}

async function runOpenMsBitCycle(options) {
  const spec = options.spec;
  const io = options.io;
  const log = options.log || (() => {});
  const cycles = clampInt(options.cycles, 1, 1, 100000);
  const intervalSec = Math.max(0.05, Number(spec.intervalMs || 500) / 1000);
  let okRounds = 0;
  for (let index = 0; index < cycles; index += 1) {
    if (aborted(io.stop)) {
      break;
    }
    let current = await readMsBit(spec.bitIndex, io);
    if (current === 0 || current === 1) {
      const settled = await waitBitIn(spec.bitIndex, spec.settleValues || [0, 1], 15, io);
      if (settled.elapsed < 0) {
        log(`[ERROR] 第 ${index + 1} 轮: 等待位稳定超时/停止`);
        if (aborted(io.stop)) {
          break;
        }
        continue;
      }
      current = settled.value;
    }
    const first = current === 1
      ? [spec.cmdSet0, spec.label0, 0]
      : [spec.cmdSet1, spec.label1, 1];
    const second = current === 1
      ? [spec.cmdSet1, spec.label1, 1]
      : [spec.cmdSet0, spec.label0, 0];
    const closedLoop = current === 0 || current === 1;
    log(`第 ${index + 1} 轮: 位=${current} → ${first[1]}(${first[0]})`);
    await io.send(first[0]);
    const side1 = await waitAction(spec, first[2], closedLoop, intervalSec, io);
    if (side1 < 0) {
      if (aborted(io.stop)) {
        break;
      }
      log(`[ERROR] 等待到位超时：目标=${first[2]}`);
      continue;
    }
    if (closedLoop && await waitSec(io.stop, io.sleep, intervalSec)) {
      break;
    }
    await io.send(second[0]);
    const side2 = await waitAction(spec, second[2], closedLoop, intervalSec, io);
    if (side2 < 0) {
      if (aborted(io.stop)) {
        break;
      }
      log(`[ERROR] 等待到位超时：目标=${second[2]}`);
      continue;
    }
    okRounds += 1;
    log(`第 ${index + 1} 轮: ${first[1]} ${side1.toFixed(2)}s, ${second[1]} ${side2.toFixed(2)}s`);
    if (closedLoop && index < cycles - 1 && await waitSec(io.stop, io.sleep, intervalSec)) {
      break;
    }
  }
  if (okRounds >= cycles) {
    return { result: "OK", okRounds, cycles };
  }
  return { ...(haltResult(io.stop) || { result: "NG" }), okRounds, cycles };
}

export function doorDurationStatsLine(label, samples) {
  if (!samples?.length) {
    return `${label}: 无成功样本`;
  }
  const ordered = [...samples].sort((left, right) => left - right);
  const count = ordered.length;
  const avg = ordered.reduce((sum, value) => sum + value, 0) / count;
  const mid = Math.floor(count / 2);
  const median = count % 2 ? ordered[mid] : (ordered[mid - 1] + ordered[mid]) / 2;
  return `${label}（${count} 次）: 平均 ${avg.toFixed(2)}s | 最小 ${ordered[0].toFixed(2)}s | 最大 ${ordered[count - 1].toFixed(2)}s | 中位数 ${median.toFixed(2)}s`;
}

function magazineRoundCount(value, fallback, minimum, maximum) {
  const text = String(value ?? "").trim();
  if (!text) {
    return fallback;
  }
  const parsed = Number.parseInt(text, 10);
  if (!Number.isFinite(parsed)) {
    return fallback;
  }
  return Math.min(maximum, Math.max(minimum, parsed));
}

export async function runMagazineDoorAuto(options) {
  const io = options.io;
  const log = options.log || (() => {});
  const rounds = magazineRoundCount(options.rounds, 0, 0, 100000);
  const openTimes = [];
  const closeTimes = [];
  let okRounds = 0;
  let failRounds = 0;
  let counter = 0;
  log(`刀库门自动测试: 已启动（${rounds === 0 ? "无限" : `${rounds} 轮`}，MS.TD 校验开/关，失败记日志并继续）`);
  while (!aborted(io.stop) && (rounds === 0 || counter < rounds)) {
    const roundNo = counter + 1;
    const settled = await waitBitIn(27, [0, 1], 15, io);
    if (settled.elapsed < 0) {
      if (aborted(io.stop)) {
        break;
      }
      failRounds += 1;
      log(`[ERROR] 第 ${roundNo} 轮失败 — 等待门状态稳定超时 ${msBitLabel(27, settled.value)}（继续下一轮）`);
      counter += 1;
      continue;
    }
    const current = await readMsBit(27, io);
    if (current == null) {
      failRounds += 1;
      log(`[ERROR] 第 ${roundNo} 轮失败 — 读 MS.TD 失败（周期报文无 MS）`);
      if (await waitSec(io.stop, io.sleep, 0.5)) {
        break;
      }
      counter += 1;
      continue;
    }
    const plan = current === 0
      ? [["M117", "开门", 1], ["M118", "关门", 0]]
      : [["M118", "关门", 0], ["M117", "开门", 1]];
    log(`刀库门自动测试: 第 ${roundNo} 轮 当前${msBitLabel(27, current)} → 先${plan[0][1]}`);
    const times = [];
    let failed = false;
    for (const [command, label, target] of plan) {
      log(`刀库门自动测试: 第 ${roundNo} 轮 ${label}(${command}) 期望TD=${target}`);
      await io.send(command);
      const waited = await waitBitIn(27, [target], 45, io);
      if (waited.elapsed < 0) {
        if (!aborted(io.stop)) {
          failRounds += 1;
          log(`[ERROR] 第 ${roundNo} 轮失败 — ${label}超时未到位 ${msBitLabel(27, waited.value)} 期望=${target}（继续下一轮）`);
        }
        failed = true;
        break;
      }
      const got = waited.value;
      log(`第 ${roundNo} 轮: ${label}成功 ${waited.elapsed.toFixed(2)}s ${msBitLabel(27, got)}`);
      if (label === "开门") {
        openTimes.push(waited.elapsed);
      } else {
        closeTimes.push(waited.elapsed);
      }
      times.push([label, waited.elapsed]);
    }
    if (aborted(io.stop)) {
      break;
    }
    if (failed) {
      counter += 1;
      continue;
    }
    okRounds += 1;
    log(`刀库门自动测试: 第 ${roundNo} 轮通过: ${times.map(([label, elapsed]) => `${label} ${elapsed.toFixed(2)}s`).join(", ")}`);
    counter += 1;
  }
  const openLine = doorDurationStatsLine("开门", openTimes);
  const closeLine = doorDurationStatsLine("关门", closeTimes);
  const targetText = rounds === 0 ? "∞ 无限" : String(rounds);
  const summary = `通过 ${okRounds}/${counter} 轮（失败 ${failRounds}，目标 ${targetText}）；${openLine}；${closeLine}`;
  log(`刀库门自动测试结束: ${summary}`);
  const stopped = aborted(io.stop);
  return {
    result: stopped ? "STOPPED" : okRounds > 0 && failRounds === 0 ? "OK" : "NG",
    okRounds,
    failRounds,
    counter,
    openLine,
    closeLine,
    detail: summary,
  };
}

export async function runMagazineToolChangeAuto(options) {
  const io = options.io;
  const log = options.log || (() => {});
  const tools = [...new Set((options.toolNumbers || []).map((value) => Number(value)))]
    .filter((value) => Number.isInteger(value) && value >= 0 && value <= 5)
    .sort((left, right) => left - right);
  if (!tools.length) {
    return { result: "NG", detail: "请至少勾选一把刀（T0–T5）", durations: [], cycleDurations: [] };
  }
  const intervalMs = magazineRoundCount(options.intervalMs, 39000, 200, 600000);
  const count = magazineRoundCount(options.count, 1, 1, 100000);
  const names = tools.join(",");
  const durations = [];
  const cycleDurations = [];
  let cycleStart = null;
  log(`反复换刀自动测试: 已启动（刀号 ${names} 循环，间隔 ${intervalMs} ms，共 ${count} 次）`);
  let stoppedEarly = false;
  for (let index = 0; index < count; index += 1) {
    if (aborted(io.stop)) {
      log(`反复换刀自动测试: 在第 ${index + 1}/${count} 次前已停止`);
      stoppedEarly = true;
      break;
    }
    const tool = tools[index % tools.length];
    const command = `T${tool}`;
    log(`反复换刀自动测试: 第 ${index + 1}/${count} 次 — ${command}`);
    if (index % tools.length === 0) {
      cycleStart = nowMs(io);
    }
    options.onTool?.(tool);
    const origin = io.mark?.() ?? 0;
    const response = String(await io.send(command) || "");
    const waited = await waitForReportedTool(io, tool, 120, `${response}\n${io.since?.(origin) || ""}`);
    const elapsed = waited.elapsed;
    const matched = waited.matched;
    durations.push({ index: index + 1, command, elapsed, matched });
    const seen = waited.tool == null ? "无" : String(waited.tool);
    log(`反复换刀自动测试: 第 ${index + 1}/${count} 次 ${command} 换刀耗时: ${elapsed.toFixed(2)} 秒${matched ? "" : `（未到位，最近刀号 ${seen}）`}`);
    if (waited.stopped) {
      stoppedEarly = true;
      break;
    }
    if ((index + 1) % tools.length === 0 && cycleStart != null) {
      const cycleNo = (index + 1) / tools.length;
      const cycleElapsed = (nowMs(io) - cycleStart) / 1000;
      cycleDurations.push({ cycle: cycleNo, elapsed: cycleElapsed });
      log(`反复换刀自动测试: 第 ${cycleNo} 轮（刀号 ${names}）换刀总耗时: ${cycleElapsed.toFixed(2)} 秒`);
      cycleStart = null;
    }
    if (index < count - 1 && await waitSec(io.stop, io.sleep, intervalMs / 1000)) {
      stoppedEarly = true;
      break;
    }
  }
  if (!stoppedEarly && !aborted(io.stop)) {
    log("反复换刀自动测试: 全部次数已完成");
  }
  const detail = magazineToolChangeSummary(names, durations, cycleDurations);
  if (durations.length && !stoppedEarly) {
    log(detail);
  }
  return {
    result: aborted(io.stop) || stoppedEarly ? "STOPPED" : durations.every((row) => row.matched) ? "OK" : "NG",
    detail,
    durations,
    cycleDurations,
  };
}

function magazineToolChangeSummary(names, durations, cycleDurations) {
  if (!durations.length) {
    return `反复换刀自动测试结束：未完成换刀（刀号 ${names}）`;
  }
  const values = durations.map((row) => row.elapsed);
  const avg = values.reduce((sum, value) => sum + value, 0) / values.length;
  const fastest = durations.reduce((best, row) => (row.elapsed < best.elapsed ? row : best));
  const slowest = durations.reduce((best, row) => (row.elapsed > best.elapsed ? row : best));
  const lines = [
    `反复换刀自动测试结束：共完成 ${durations.length} 次（刀号 ${names} 循环）`,
    `平均耗时: ${avg.toFixed(2)} 秒`,
    `最快: 第 ${fastest.index} 次 ${fastest.command} ${fastest.elapsed.toFixed(2)} 秒`,
    `最慢: 第 ${slowest.index} 次 ${slowest.command} ${slowest.elapsed.toFixed(2)} 秒`,
  ];
  if (cycleDurations.length) {
    const cycleAvg = cycleDurations.reduce((sum, row) => sum + row.elapsed, 0) / cycleDurations.length;
    const cycleFast = cycleDurations.reduce((best, row) => (row.elapsed < best.elapsed ? row : best));
    const cycleSlow = cycleDurations.reduce((best, row) => (row.elapsed > best.elapsed ? row : best));
    lines.push(
      `完整轮数: ${cycleDurations.length} 轮`,
      `每轮平均耗时: ${cycleAvg.toFixed(2)} 秒`,
      `最快一轮: 第 ${cycleFast.cycle} 轮 ${cycleFast.elapsed.toFixed(2)} 秒`,
      `最慢一轮: 第 ${cycleSlow.cycle} 轮 ${cycleSlow.elapsed.toFixed(2)} 秒`,
    );
  } else {
    lines.push(`完整轮数: 0 轮（刀号 ${names} 未完成一整轮）`);
  }
  return lines.join("\n");
}

export async function runViseQueueAuto(options) {
  const count = Number(options.cycles);
  const cycles = Number.isFinite(count) && count > 0 ? Math.min(100000, Math.floor(count)) : 100000;
  const interval = Number(options.intervalMs);
  return runMsBitCycle({
    io: options.io,
    log: options.log,
    cycles,
    spec: {
      ...MS_SPECS["虎钳自动测试"],
      intervalMs: Number.isFinite(interval) && interval >= 50 ? interval : 3000,
    },
  });
}

export async function runMsBitCycle(options) {
  if (options.spec?.allowMissingBit) {
    return runOpenMsBitCycle(options);
  }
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
  const scenario = SPINDLE_RUNNABLE.has(options.scenario) ? options.scenario : "start_stop";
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

export const RFID_FORM_DEFAULTS = { ...RFID_BASE, use_time: "6000" };

const RFID_TAG_FIELDS = [
  ["BD", "blade_diameter"],
  ["HD", "hilt_diameter"],
  ["SD", "shoulder_diameter"],
  ["BL", "blade_length"],
  ["SL", "shoulder_length"],
  ["T", "type"],
  ["C", "coating"],
  ["A", "angle"],
  ["P", "pitch"],
  ["O", "overall"],
  ["F", "flutes"],
  ["U", "use_time"],
  ["N", "tool"],
];

export function buildRfidWriteCommand(toolNo, profile) {
  return `$|N${toolNo}|T${profile.type}|C${profile.coating}|A${profile.angle}|BD${profile.blade_diameter}|HD${profile.hilt_diameter}|SD${profile.shoulder_diameter}|P${profile.pitch}|BL${profile.blade_length}|SL${profile.shoulder_length}|O${profile.overall}|F${profile.flutes}|U${profile.use_time}|`;
}

export function substituteRfidWriteToolNo(cmd, toolNo) {
  const text = String(cmd || "").trim();
  const number = Math.max(1, Math.min(5, Number(toolNo) || 1));
  if (!text || !/\|N\d+/i.test(text)) {
    return text;
  }
  return text.replace(/\|N\d+/i, `|N${number}`);
}

export function parseRfidWriteCommand(cmd) {
  const text = String(cmd || "").trim();
  const profile = {};
  let toolNo = null;
  const tagAlt = RFID_TAG_FIELDS.map(([tag]) => tag).join("|");
  const pattern = new RegExp(`\\|(${tagAlt})([^|]*)`, "gi");
  for (const match of text.matchAll(pattern)) {
    const tag = match[1].toUpperCase();
    const value = match[2].trim();
    if (tag === "N") {
      const number = Number(value);
      toolNo = Number.isFinite(number) ? Math.trunc(number) : null;
      continue;
    }
    const field = RFID_TAG_FIELDS.find(([name]) => name === tag)?.[1];
    if (field && field !== "tool") {
      profile[field] = value;
    }
  }
  return { toolNo, profile };
}

export function rfidWriteLineForTool(template, toolNo, profile) {
  const number = Math.max(1, Math.min(5, Number(toolNo) || 1));
  const raw = String(template || "").trim();
  if (raw) {
    const replaced = substituteRfidWriteToolNo(raw, number);
    if (replaced !== raw || /\|N\d+/i.test(raw)) {
      return replaced;
    }
  }
  return buildRfidWriteCommand(number, profile);
}

export async function runRfidWriteVerify(options) {
  const io = options.io;
  const log = options.log || (() => {});
  const stop = io.stop;
  const tools = [...new Set((options.toolNumbers || []).map((value) => clampInt(value, 0, 1, 5)))].filter((value) => value >= 1).sort((a, b) => a - b);
  const rounds = clampInt(options.rounds, 1, 1, 100000);
  const reads = clampInt(options.readsPerRound, 3, 1, 1000);
  const profile = { ...RFID_FORM_DEFAULTS, ...(options.profile || {}) };
  const expected = profileToRow(profile);
  if (!tools.length) {
    return { result: "NG", detail: "请至少选择一把刀", rows: [] };
  }
  const items = tools.map((toolNo) => ({
    toolNo,
    command: rfidWriteLineForTool(options.writeCommand, toolNo, profile),
  }));
  const names = items.map((item) => `T${item.toolNo}`).join(",");
  log(`开始 RFID写入读回校验 ${names} 轮数=${rounds} 每轮读=${reads}`);
  await io.send("$X");
  if (await waitSec(stop, io.sleep, 0.3)) {
    return { ...haltResult(stop), rows: [] };
  }
  const rows = [];
  let allOk = true;
  for (const item of items) {
    if (aborted(stop)) {
      break;
    }
    log(`开始 T${item.toolNo} 指令=${item.command}`);
    for (let round = 1; round <= rounds; round += 1) {
      if (aborted(stop)) {
        allOk = false;
        break;
      }
      log(`—— T${item.toolNo} 第 ${round}/${rounds} 轮 ——`);
      await io.send(`$200=${item.toolNo}`);
      if (await waitSec(stop, io.sleep, 0.35)) {
        return { ...haltResult(stop), rows };
      }
      await io.send(item.command);
      if (await waitSec(stop, io.sleep, 2)) {
        return { ...haltResult(stop), rows };
      }
      let okReads = 0;
      for (let read = 1; read <= reads; read += 1) {
        if (aborted(stop)) {
          return { ...haltResult(stop), rows };
        }
        const text = await io.send("$A");
        const matrix = parseToolDataMatrix(text);
        let matched = false;
        let detail = "未解析到 toolData";
        if (matrix && matrix.length >= item.toolNo) {
          const actual = matrix[item.toolNo - 1];
          matched = rfidRowsMatch(actual, expected);
          detail = `期望=${JSON.stringify(expected)} 实际=${JSON.stringify(actual)}`;
        }
        if (matched) {
          okReads += 1;
        }
        const mark = matched ? "OK" : "NG";
        rows.push([mark, `R${round} 读${read} T${item.toolNo}`, detail]);
        log(`${mark} R${round} 读${read} T${item.toolNo}: ${detail}`);
        if (read < reads && await waitSec(stop, io.sleep, 0.4)) {
          return { ...haltResult(stop), rows };
        }
      }
      const roundOk = okReads === reads;
      allOk = allOk && roundOk;
      log(`T${item.toolNo} 第 ${round} 轮读回 ${okReads}/${reads}，${roundOk ? "OK" : "NG"}`);
    }
  }
  if (aborted(stop)) {
    return { result: "STOPPED", detail: names, rows };
  }
  return { result: allOk ? "OK" : "NG", detail: names, rows };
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
  if (spec.name === "进给倍率自动测试") {
    return runChecklistFeedOverride({ io, log, values });
  }
  if (spec.name === "反复换刀自动测试") {
    return runChecklistToolChange({ io, log, values });
  }
  if (spec.name === "第四轴往返丢步检查") {
    return runChecklistFourthAxis({ io, log, values });
  }
  return { result: "NG", detail: "这项还不能在网页执行" };
}

function feedSuiteResult(report) {
  const detail = String(report?.detail || "");
  if (detail.startsWith("STOPPED")) {
    return { result: "STOPPED", detail };
  }
  if (report?.checksFail === 0 && report?.checksOk > 0 && detail === "完成") {
    return { result: "OK", detail };
  }
  return { result: "NG", detail: detail || "进给倍率未通过" };
}

async function runChecklistFeedOverride(options) {
  const { io, log, values } = options;
  const stop = io.stop || {};
  const report = await runFeedOverrideAuto({
    send: (command) => io.send(command),
    query: () => io.query(),
    stop: {
      get requested() {
        return Boolean(stop.requested || stop.skip || stop.itemAbort);
      },
    },
    sleep: (ms) => io.sleep(ms),
    log,
    distanceMm: values.distance_mm,
    feedMmMin: values.feed_mm_min,
    cycles: values.cycles,
  });
  return feedSuiteResult(report);
}

function toolFieldValue(raw) {
  const value = Number(String(raw ?? "").split(",")[0]);
  return Number.isInteger(value) && value >= 0 && value <= 5 ? value : null;
}

function parseToolNumber(text) {
  let found = null;
  const blocks = String(text || "").match(/<[^>\n]*>/g);
  for (const block of blocks || []) {
    const value = toolFieldValue(parseStatusText(block).T);
    if (value != null) {
      found = value;
    }
  }
  if (found != null) {
    return found;
  }
  const matches = [...String(text || "").matchAll(/(?:^|[|<])T:(\d+)/g)];
  for (let index = matches.length - 1; index >= 0; index -= 1) {
    const value = toolFieldValue(matches[index][1]);
    if (value != null) {
      return value;
    }
  }
  return null;
}

async function waitForReportedTool(io, tool, timeoutSec, seedText) {
  const started = nowMs(io);
  const origin = io.mark?.() ?? 0;
  let lastQuery = 0;
  let seen = parseToolNumber(seedText);
  while ((nowMs(io) - started) / 1000 <= timeoutSec) {
    if (aborted(io.stop)) {
      return { matched: false, stopped: true, tool: seen, elapsed: (nowMs(io) - started) / 1000 };
    }
    const cached = `${seedText || ""}\n${io.since?.(origin) || ""}\n${io.cachedStatus?.() || ""}`;
    seen = parseToolNumber(cached) ?? seen;
    if (seen === tool) {
      return { matched: true, stopped: false, tool: seen, elapsed: (nowMs(io) - started) / 1000 };
    }
    if (nowMs(io) - lastQuery >= 1000) {
      lastQuery = nowMs(io);
      const fresh = String(await io.query() || "");
      seen = parseToolNumber(`${cached}\n${fresh}`) ?? seen;
      if (seen === tool) {
        return { matched: true, stopped: false, tool: seen, elapsed: (nowMs(io) - started) / 1000 };
      }
    }
    if (await waitSec(io.stop, io.sleep, 0.15)) {
      return { matched: false, stopped: true, tool: seen, elapsed: (nowMs(io) - started) / 1000 };
    }
  }
  return { matched: false, stopped: aborted(io.stop), tool: seen, elapsed: (nowMs(io) - started) / 1000 };
}

async function runChecklistToolChange(options) {
  const { io, log, values } = options;
  const tools = (values.tool_numbers || [1])
    .map((item) => Number(item))
    .filter((item, index, all) => item >= 0 && item <= 5 && all.indexOf(item) === index);
  const cycles = clampInt(values.cycles, 1, 1, 20);
  const selected = tools.length ? tools : [1];
  let okRounds = 0;
  for (let index = 0; index < cycles; index += 1) {
    if (aborted(io.stop)) {
      break;
    }
    const tool = selected[index % selected.length];
    const command = `T${tool}`;
    log(`第 ${index + 1}/${cycles} 次 ${command}`);
    const response = String(await io.send(command) || "");
    if (/error\s*:/i.test(response)) {
      log(`[ERROR] ${command} 被拒绝`);
      break;
    }
    let matched = parseToolNumber(response) === tool;
    const started = nowMs(io);
    while (!matched && (nowMs(io) - started) / 1000 < 120) {
      if (aborted(io.stop)) {
        break;
      }
      const text = await io.query();
      if (/<(?:Alarm|ALARM)\b/.test(String(text || ""))) {
        log("[ERROR] 换刀过程报警");
        return { result: "NG", okRounds, cycles, detail: "换刀过程报警" };
      }
      matched = parseToolNumber(text) === tool;
      if (matched) {
        break;
      }
      if (await waitSec(io.stop, io.sleep, 0.2)) {
        break;
      }
    }
    if (!matched) {
      if (aborted(io.stop)) {
        break;
      }
      log(`[ERROR] ${command} 120s 内刀号未变成 ${tool}`);
      break;
    }
    okRounds += 1;
    log(`第 ${index + 1} 次 ${command} 到位`);
    if (index < cycles - 1 && await waitSec(io.stop, io.sleep, 0.5)) {
      break;
    }
  }
  if (okRounds >= cycles) {
    return { result: "OK", okRounds, cycles };
  }
  return { ...(haltResult(io.stop) || { result: "NG" }), okRounds, cycles };
}

function parseAxisA(text) {
  const parts = parseMpos(text);
  if (!parts || parts.length < 4 || !Number.isFinite(parts[3])) {
    return null;
  }
  return parts[3];
}

async function waitMachineIdle(io, timeoutSec) {
  const started = nowMs(io);
  while ((nowMs(io) - started) / 1000 < timeoutSec) {
    if (aborted(io.stop)) {
      return "stop";
    }
    const text = await io.query();
    if (/<(?:Alarm|ALARM)\b/.test(String(text || ""))) {
      return "alarm";
    }
    if (isIdle(text)) {
      return "idle";
    }
    if (await waitSec(io.stop, io.sleep, 0.15)) {
      return "stop";
    }
  }
  return "timeout";
}

async function runChecklistFourthAxis(options) {
  const { io, log, values } = options;
  const rounds = clampInt(values.rounds, 1, 1, 20);
  const step = 5;
  const tolerance = 0.05;
  let okRounds = 0;
  for (let index = 0; index < rounds; index += 1) {
    if (aborted(io.stop)) {
      break;
    }
    const origin = parseAxisA(await io.query());
    if (origin == null) {
      log("[ERROR] 读不到 MPos.A");
      return { result: "NG", okRounds, cycles: rounds, detail: "读不到 MPos.A" };
    }
    log(`第 ${index + 1} 轮 A+${step}`);
    await io.send(`G91 G1 A${step} F20000`);
    const forward = await waitMachineIdle(io, 30);
    if (forward !== "idle") {
      if (forward === "stop") {
        break;
      }
      log(`[ERROR] A+ 未回到空闲（${forward}）`);
      return { result: "NG", okRounds, cycles: rounds, detail: `A+ ${forward}` };
    }
    log(`第 ${index + 1} 轮 A-${step}`);
    await io.send(`G91 G1 A-${step} F20000`);
    const back = await waitMachineIdle(io, 30);
    if (back !== "idle") {
      if (back === "stop") {
        break;
      }
      log(`[ERROR] A- 未回到空闲（${back}）`);
      return { result: "NG", okRounds, cycles: rounds, detail: `A- ${back}` };
    }
    const actual = parseAxisA(await io.query());
    if (actual == null) {
      log("[ERROR] 回程后读不到 MPos.A");
      return { result: "NG", okRounds, cycles: rounds, detail: "读不到 MPos.A" };
    }
    const error = Math.abs(actual - origin);
    if (error > tolerance) {
      log(`[ERROR] 丢步 误差 ${error.toFixed(4)}°`);
      return { result: "NG", okRounds, cycles: rounds, detail: `丢步 ${error.toFixed(4)}°` };
    }
    okRounds += 1;
    log(`第 ${index + 1} 轮回到起点 误差 ${error.toFixed(4)}°`);
  }
  if (okRounds >= rounds) {
    return { result: "OK", okRounds, cycles: rounds };
  }
  return { ...(haltResult(io.stop) || { result: "NG" }), okRounds, cycles: rounds };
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
