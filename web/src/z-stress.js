/**
 * 分中 Z 压测。层1 重复慢探极差；层2 固定位置五面分中，Z 中位数写 G54；
 * 层3 换刀后先离开刀库，再还刀下探针复探 ΔZ。
 */
import { alarmCode, nowOf, parseMpos, parseProbe, stopped, waitIdle, waitProbe, waitSec } from "./motion.js";

const FAST = 300;
const SLOW = 30;
const BACKOFF = 1;
const SAFE_Z = 6;
const Z_BELOW = 2;
const MARGIN = 15;
const CLEAR_Z = -10;

function num(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function median(values) {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  if (!sorted.length) {
    return null;
  }
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

async function sendIdle(io, log, command, timeout = 90) {
  log(command);
  await io.send(command);
  const done = await waitIdle(io, timeout, { allowAlarm: null });
  if (alarmCode(done.text) != null && !done.ok) {
    return done;
  }
  return done.ok || done.detail === "Idle/Ready" ? { ok: true, text: done.text } : done;
}

async function doubleProbe(io, log, command, axis) {
  const mark = io.mark?.() ?? 0;
  log(command);
  await io.send(command);
  const fast = await waitProbe({ ...io, mark: () => mark }, 60);
  if (!fast || fast.alarm) {
    return { ok: false, detail: fast?.alarm ? "Alarm:5 探空" : "快探无 [PROBE:]" };
  }
  const slowMatch = command.match(new RegExp(`G91 G38\\.2 ${axis}(-?\\d+)`));
  const dir = Math.sign(Number(slowMatch?.[1]) || (axis === "Z" ? -1 : 1));
  const slowCmd = `G91 G38.2 ${axis}${dir * 20} F${SLOW}`;
  log(`回退再慢探 ${slowCmd}`);
  await io.send(`G91 G0 ${axis}${-dir * BACKOFF}`);
  await waitIdle(io, 20);
  const slowMark = io.mark?.() ?? 0;
  await io.send(slowCmd);
  const slow = await waitProbe({ ...io, mark: () => slowMark }, 40);
  if (!slow || slow.alarm) {
    return { ok: false, detail: slow?.alarm ? "Alarm:5 探空" : "慢探无 [PROBE:]" };
  }
  return { ok: true, probe: slow };
}

export function layer1Verdict(samples, limit) {
  if (!samples.length) {
    return { ok: false, range: null, detail: "没有慢探样本" };
  }
  const range = Math.max(...samples) - Math.min(...samples);
  const ok = range < limit;
  return { ok, range, detail: `极差 ${range.toFixed(4)} mm，标准 <${limit}` };
}

export async function runLayer1(options) {
  const times = Math.max(1, num(options.times, 50));
  const limit = Math.max(0.001, num(options.limit, 0.005));
  const samples = [];
  const log = options.log || (() => {});
  log(`—— 层1 Z重复性 ×${times}，极差 <${limit} ——`);
  for (let index = 1; index <= times; index += 1) {
    if (stopped(options.io)) {
      return { result: "STOPPED", detail: "已停止", samples };
    }
    const probed = await doubleProbe(options.io, log, `G91 G38.2 Z-100 F${FAST}`, "Z");
    if (!probed.ok) {
      return { result: probed.detail === "已停止" ? "STOPPED" : "NG", detail: probed.detail, samples };
    }
    samples.push(probed.probe.z);
    log(`  慢探 ${index}/${times} Z=${probed.probe.z.toFixed(4)}`);
    await options.io.send(`G91 G0 Z${SAFE_Z}`);
    const lifted = await waitIdle(options.io, 30);
    if (!lifted.ok) {
      return { result: lifted.detail === "已停止" ? "STOPPED" : "NG", detail: lifted.detail, samples };
    }
    options.onSample?.({ layer: 1, round: index, z: probed.probe.z });
  }
  const judged = layer1Verdict(samples, limit);
  return { result: judged.ok ? "OK" : "NG", detail: judged.detail, samples, range: judged.range };
}

async function face(io, log, moveCommands, probeCommand, axis) {
  for (const command of moveCommands) {
    const moved = await sendIdle(io, log, command, 60);
    if (!moved.ok) {
      return moved;
    }
  }
  return doubleProbe(io, log, probeCommand, axis);
}

export async function runLayer2(options) {
  const io = options.io;
  const log = options.log || (() => {});
  const times = Math.max(1, num(options.times, 10));
  const width = Math.max(1, num(options.width, 50));
  const height = Math.max(1, num(options.length, 50));
  const zSamples = [];
  const start = parseMpos(await io.query()) || [0, 0, -20];
  log(`—— 层2 固定分中 ×${times}（中位数 Z 写 G54）——`);
  for (let round = 1; round <= times; round += 1) {
    if (stopped(io)) {
      return { result: "STOPPED", detail: "已停止", zSamples };
    }
    log(`第 ${round}/${times} 次分中`);
    const zFace = await face(io, log, [], `G91 G38.2 Z-100 F${FAST}`, "Z");
    if (!zFace.ok) {
      return { result: "NG", detail: zFace.detail, zSamples };
    }
    zSamples.push(zFace.probe.z);
    await io.send(`G91 G0 Z${SAFE_Z}`);
    await waitIdle(io, 30);
    const left = await face(io, log, [`G91 G0 X${-(width / 2 + MARGIN)}`, `G91 G0 Z-${SAFE_Z + Z_BELOW}`], `G91 G38.2 X100 F${FAST}`, "X");
    if (!left.ok) {
      return { result: "NG", detail: left.detail || "左侧失败", zSamples };
    }
    await io.send(`G91 G0 Z${SAFE_Z + Z_BELOW}`);
    const right = await face(io, log, [`G91 G0 X${width + MARGIN * 2}`, `G91 G0 Z-${SAFE_Z + Z_BELOW}`], `G91 G38.2 X-100 F${FAST}`, "X");
    if (!right.ok) {
      return { result: "NG", detail: right.detail || "右侧失败", zSamples };
    }
    await io.send(`G91 G0 Z${SAFE_Z + Z_BELOW}`);
    const up = await face(io, log, [`G91 G0 X${-((width + MARGIN * 2) / 2)} Y${height / 2 + MARGIN}`, `G91 G0 Z-${SAFE_Z + Z_BELOW}`], `G91 G38.2 Y-100 F${FAST}`, "Y");
    if (!up.ok) {
      return { result: "NG", detail: up.detail || "上侧失败", zSamples };
    }
    await io.send(`G91 G0 Z${SAFE_Z + Z_BELOW}`);
    const down = await face(io, log, [`G91 G0 Y${-(height + MARGIN * 2)}`, `G91 G0 Z-${SAFE_Z + Z_BELOW}`], `G91 G38.2 Y100 F${FAST}`, "Y");
    if (!down.ok) {
      return { result: "NG", detail: down.detail || "下侧失败", zSamples };
    }
    const lift = Math.min(0, Math.max(start[2], zFace.probe.z) + SAFE_Z);
    await io.send(`G53 G90 G0 Z${lift.toFixed(4)}`);
    await io.send(`G53 G90 G0 X${start[0].toFixed(4)} Y${start[1].toFixed(4)}`);
    if (start[2] < -0.5) {
      await io.send(`G53 G90 G0 Z${Math.min(start[2], 0).toFixed(4)}`);
    }
    await waitIdle(io, 60);
  }
  const med = median(zSamples);
  const park = Math.min(med + 10, 0);
  const zHere = park - med;
  await io.send("M121");
  await io.send(`G10 L20 P1 X0`);
  await io.send(`G10 L20 P1 Y0`);
  await io.send(`G10 L20 P1 Z${zHere.toFixed(4)}`);
  await io.send("G54");
  log(`上表面 Z 中位数 ${med.toFixed(4)}，G10 L20 P1 Z${zHere.toFixed(4)}`);
  return { result: "OK", detail: `中位数 Z=${med.toFixed(4)}`, zSet: med, zSamples };
}

export function deltaVerdict(reprobe, zSet, limit) {
  const delta = reprobe - zSet;
  return { delta, verdict: Math.abs(delta) < limit ? "OK" : "NG" };
}

export async function runLayer3(options) {
  const io = options.io;
  const log = options.log || (() => {});
  const cycles = Math.max(1, num(options.cycles, 50));
  const limit = Math.max(0.001, num(options.limit, 0.02));
  const tools = (options.tools || [1, 0]).map((item) => Number(item)).filter((item) => item >= 0);
  let zSet = num(options.zSet, NaN);
  const rows = [];
  if (!tools.length) {
    return { result: "NG", detail: "换刀号无效", rows };
  }
  if (!Number.isFinite(zSet)) {
    log("—— 层3 前置：先固定分中 1 次设 G54 ——");
    const preset = await runLayer2({ ...options, times: 1 });
    if (preset.result !== "OK") {
      return { ...preset, rows };
    }
    zSet = preset.zSet;
  }
  log(`—— 层3 换刀复探 ×${cycles}，设零Z=${zSet.toFixed(4)} ——`);
  for (let round = 1; round <= cycles; round += 1) {
    if (stopped(io)) {
      return { result: "STOPPED", detail: "已停止", rows, zSet };
    }
    const tool = tools[(round - 1) % tools.length];
    log(`层3 第 ${round}/${cycles} 轮：M121 后换 T${tool}`);
    await io.send("M121");
    await io.send(`T${tool}`);
    const changed = await waitIdle(io, 90);
    if (!changed.ok) {
      return { result: changed.detail === "已停止" ? "STOPPED" : "NG", detail: `换刀失败: ${changed.detail}`, rows, zSet };
    }
    await io.send(`G53 G90 G0 Z${CLEAR_Z}`);
    await io.send("G54 G90 G0 X0 Y0");
    await waitIdle(io, 120);
    if (tool !== 0) {
      log("还刀 T0 后再下探针");
      await io.send("T0");
      const returned = await waitIdle(io, 90);
      if (!returned.ok) {
        return { result: "NG", detail: `还刀失败: ${returned.detail}`, rows, zSet };
      }
    }
    await io.send(`G53 G90 G0 Z${CLEAR_Z}`);
    await io.send("G54 G90 G0 X0 Y0");
    await io.send("M122");
    await io.send("G54 G90 G0 Z2");
    const ready = await waitIdle(io, 120);
    if (!ready.ok) {
      return { result: ready.detail === "已停止" ? "STOPPED" : "NG", detail: ready.detail, rows, zSet };
    }
    const probed = await doubleProbe(io, log, `G91 G38.2 Z-100 F${FAST}`, "Z");
    if (!probed.ok) {
      return { result: "NG", detail: probed.detail, rows, zSet };
    }
    const judged = deltaVerdict(probed.probe.z, zSet, limit);
    const row = { layer: 3, round, tool, zSet, z: probed.probe.z, delta: judged.delta, verdict: judged.verdict };
    rows.push(row);
    log(`复探Z=${probed.probe.z.toFixed(4)} ΔZ=${judged.delta.toFixed(4)} ${judged.verdict}`);
    options.onRow?.(row);
    await io.send(`G91 G0 Z${SAFE_Z}`);
    await io.send("M121");
    await waitIdle(io, 30);
  }
  const ng = rows.filter((row) => row.verdict === "NG").length;
  return { result: ng ? "NG" : "OK", detail: `ΔZ 超限 ${ng}/${rows.length}`, rows, zSet };
}

export async function runZStress(options) {
  const enabled = options.enabled || { 1: true, 2: true, 3: true };
  const layers = [];
  let zSet = null;
  if (enabled[1]) {
    const layer = await runLayer1(options);
    layers.push({ layer: 1, ...layer });
    if (layer.result !== "OK") {
      return { result: layer.result, detail: layer.detail, layers, zSet };
    }
  }
  if (enabled[2]) {
    const layer = await runLayer2(options);
    layers.push({ layer: 2, ...layer });
    zSet = layer.zSet ?? zSet;
    if (layer.result !== "OK") {
      return { result: layer.result, detail: layer.detail, layers, zSet };
    }
  }
  if (enabled[3]) {
    const layer = await runLayer3({ ...options, zSet: zSet ?? options.zSet });
    layers.push({ layer: 3, ...layer });
    if (layer.result !== "OK") {
      return { result: layer.result, detail: layer.detail, layers, zSet: layer.zSet ?? zSet };
    }
    zSet = layer.zSet ?? zSet;
  }
  if (!layers.length) {
    return { result: "NG", detail: "请至少勾选一层", layers };
  }
  return { result: "OK", detail: layers.map((item) => `层${item.layer} ${item.detail}`).join("；"), layers, zSet };
}

export function parseToolCycle(text) {
  return [...String(text || "").matchAll(/T?\s*(\d+)/gi)].map((match) => Number(match[1]));
}

export { nowOf, parseProbe };
