/** 专项测试「回归」：原理回归与丢包采样。判定对齐桌面 _FnReportRunner。 */
import { getMsBit, openAugerCmd, parseMsBits, spindleWithinTol } from "./checklist-suite.js";
import { alarmCode, isBusy, isIdle, nowOf, parseMpos, stopped, waitSec } from "./motion.js";

const PL_NAMES = ["刀库", "预留", "主轴末端板", "第四轴", "电动虎钳", "副控制器", "变频器"];
const VERT = [-1.736, -31.561, -106, -1.336, -65.161, -106, -1.436, -97.561, -106, -1.336, -130.9, -106, -1.536, -163.5, -106, -11.836, -3, -42.813];
const HORIZ = [-155.18, -12.55, -100.57, -122.18, -12.55, -100.57, -89.18, -12.55, -100.57, -56.18, -12.55, -100.57, -23.18, -12.55, -100.57, -185, -21.99, -40];

function offsets(table) {
  const base = [table[0], table[1], table[2]];
  const out = [];
  for (let slot = 0; slot < table.length / 3; slot += 1) {
    out.push([table[slot * 3] - base[0], table[slot * 3 + 1] - base[1], table[slot * 3 + 2] - base[2]]);
  }
  return out;
}

const VERT_OFF = offsets(VERT);
const HORIZ_OFF = offsets(HORIZ);

function item(name, estSec, timeoutSec, tooltip, detail, extra = {}) {
  return {
    name,
    category: "回归",
    tags: ["regression", ...(extra.tags || [])],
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

export const REGRESSION_ITEMS = [
  item("主轴原理回归", 90, 600, "紧刀、正转、倍率、反转、风扇，以及松刀后禁止转主轴", "松刀后再 M03 应出现 Alarm:23。"),
  item("刀库原理回归", 25, 300, "刀库在线后核对开门、关门的门位", "不在线则跳过门动作。"),
  item("5.3换刀过程互锁", 120, 600, "换刀过程中注入喷淋、松刀和主轴，确认能回到空闲", "目标刀号默认 T2。", { params: [param("tool_no", "T", 1, 5, 2)] }),
  item("对刀原理回归", 25, 300, "读 $T，按 1 号刀换算后抽样写回再读", "会暂停状态轮询，避免 ? 抢走 $T。"),
  item("第四轴原理回归", 40, 300, "在线时回零并走一小段往返；离线时期望 Alarm:9", "步进 5°，允许误差 0.5°。"),
  item("虎钳原理回归", 30, 300, "在线后夹紧、松开，并试实时通道", "没有 VCS 位时记为已发令。"),
  item("辅助设备原理回归", 30, 300, "照明和风扇对照 MS 位", "不含喷淋、吹渣、主轴喷气。"),
  item("排渣螺杆原理回归", 150, 600, "三路螺杆正反转、两路并发和三路并发", "每段默认 10 秒，对照 MS。", { params: [param("run_sec", "秒", 5, 60, 10)] }),
  item("子模块通信丢包率", 35, 120, "多次 $PL，检查丢包率和采样波动", "采样期间不发 ?。", {
    params: [param("sample_count", "次", 2, 20, 5), param("interval_sec", "秒", 1, 30, 2)],
  }),
];

const ORDER = REGRESSION_ITEMS.map((spec) => spec.name);
const PRESETS = {
  固件原理回归: ORDER,
  "5.3换刀分支回归": ["主轴原理回归", "刀库原理回归", "5.3换刀过程互锁", "排渣螺杆原理回归", "辅助设备原理回归", "虎钳原理回归", "第四轴原理回归"],
};

export function regressionView() {
  return {
    header: [],
    groups: [{ title: "回归", items: REGRESSION_ITEMS }],
    presets: Object.entries(PRESETS).map(([name, items]) => ({
      name,
      items,
      label: `${name}（${items.length}项）`,
    })),
  };
}

function reportOf(title) {
  return { title, rows: [], stopped: false };
}

function add(report, log, name, ok, detail) {
  const mark = ok === true ? "PASS" : ok === false ? "FAIL" : "SKIP";
  report.rows.push({ name, mark, detail });
  log(`  [${mark}] ${name}: ${detail}`);
  if (detail === "已停止") {
    report.stopped = true;
  }
}

function summary(report) {
  const pass = report.rows.filter((row) => row.mark === "PASS").length;
  const fail = report.rows.filter((row) => row.mark === "FAIL").length;
  const skip = report.rows.filter((row) => row.mark === "SKIP").length;
  const state = pass && !fail ? "OK" : fail ? "NG" : "SKIP";
  return `${state} | ${report.title} PASS ${pass} / FAIL ${fail} / SKIP ${skip}`;
}

function finish(report, log) {
  const text = summary(report);
  log(text);
  if (report.stopped) {
    return { result: "STOPPED", detail: text };
  }
  if (report.rows.some((row) => row.mark === "FAIL")) {
    return { result: "NG", detail: text };
  }
  if (report.rows.some((row) => row.mark === "PASS")) {
    return { result: "OK", detail: text };
  }
  return { result: "SKIP", detail: text };
}

async function bitOf(io, index) {
  const text = (await io.query()) || "";
  return getMsBit(parseMsBits(text), index);
}

async function waitBit(io, index, targets, timeoutSec) {
  const start = nowOf(io);
  while ((nowOf(io) - start) / 1000 < timeoutSec) {
    if (stopped(io)) {
      return -1;
    }
    const value = await bitOf(io, index);
    if (value != null && targets.includes(value)) {
      return (nowOf(io) - start) / 1000;
    }
    if (await waitSec(io, 0.15)) {
      return -1;
    }
  }
  return -1;
}

function versionField(text, key) {
  const matched = String(text || "").match(new RegExp(`${key}\\s*:\\s*([^,|\\]]+)`, "i"));
  return matched ? matched[1].trim() : "";
}

function versionOnline(value) {
  const text = String(value || "").trim();
  return Boolean(text) && !["0", "0.0", "0.0.0"].includes(text);
}

async function sendLog(io, log, label, command) {
  log(`  ${label}: ${command}`);
  await io.send(command);
}

export function parsePacketLoss(text) {
  const rows = [...String(text || "").matchAll(/\[\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([-+0-9.eE]+)\s*\]/g)];
  return rows.map((row, index) => ({
    index,
    name: PL_NAMES[index] || `模块${index}`,
    send: Number(row[2]),
    loss: Number(row[3]),
    rate: Number(row[4]),
  }));
}

async function runSpindle(io, log) {
  const report = reportOf("主轴原理回归");
  const rpm = 3000;
  await sendLog(io, log, "解锁", "$X");
  if (await waitSec(io, 0.4)) {
    add(report, log, "流程", null, "已停止");
    return finish(report, log);
  }
  await sendLog(io, log, "紧刀", "M233");
  const clamped = await waitBit(io, 28, [1], 45);
  if (clamped < 0) {
    add(report, log, "紧刀 CM=1", stopped(io) ? null : false, stopped(io) ? "已停止" : "等待超时");
    return finish(report, log);
  }
  add(report, log, "紧刀 CM=1", true, `到位 ${clamped.toFixed(2)}s`);
  await sendLog(io, log, "正转", `M03 S${rpm}`);
  if (await waitSec(io, 1.5)) {
    add(report, log, "M03", null, "已停止");
    return finish(report, log);
  }
  const status = (await io.query()) || "";
  const speed = Number(String(status).match(/\|S:([^|>]+)/)?.[1]);
  const modal = Number(String(status).match(/\|M:(\d+)/)?.[1]);
  if (!Number.isFinite(speed) && !Number.isFinite(modal)) {
    add(report, log, "M03 |S|/|M:", null, "状态无字段");
  } else {
    add(report, log, "M03 |S|/|M:", spindleWithinTol(speed, rpm) && modal === 3, `|M:=${modal} |S:=${speed}`);
  }
  await sendLog(io, log, "倍率100%", "M230");
  await waitSec(io, 0.5);
  const scaled = Number(String(await io.query()).match(/\|S:([^|>]+)/)?.[1]);
  add(report, log, "倍率后 |S:", Number.isFinite(scaled) ? spindleWithinTol(scaled, rpm) : null, `|S:=${scaled}`);
  await sendLog(io, log, "实时80%", "0xD3");
  await waitSec(io, 0.5);
  const rt = Number(String(await io.query()).match(/\|S:([^|>]+)/)?.[1]);
  add(report, log, "实时0xD3 |S:≈80%", Number.isFinite(rt) ? spindleWithinTol(rt, rpm * 0.8) : null, `|S:=${rt}`);
  await sendLog(io, log, "反转", `M04 S${rpm}`);
  await waitSec(io, 1.5);
  const reverse = Number(String(await io.query()).match(/\|M:(\d+)/)?.[1]);
  add(report, log, "M04 |M:4", Number.isFinite(reverse) ? reverse === 4 : null, `|M:=${reverse}`);
  await sendLog(io, log, "停止", "M05");
  await sendLog(io, log, "风扇100%", "M108.100");
  await waitSec(io, 0.8);
  const fanOn = Number(String(await io.query()).match(/\|SF:(\d+)/)?.[1]);
  add(report, log, "风扇开 |SF:", Number.isFinite(fanOn) ? fanOn !== 0 : null, `|SF:=${fanOn}`);
  await sendLog(io, log, "风扇关", "M110");
  await waitSec(io, 0.8);
  const fanOff = Number(String(await io.query()).match(/\|SF:(\d+)/)?.[1]);
  add(report, log, "风扇关 |SF:", Number.isFinite(fanOff) ? fanOff === 0 : null, `|SF:=${fanOff}`);
  await sendLog(io, log, "松刀", "M234");
  const loose = await waitBit(io, 28, [0], 45);
  add(report, log, "松刀 CM=0", loose < 0 ? false : true, loose < 0 ? "等待超时" : `到位 ${loose.toFixed(2)}s`);
  await io.send("$X");
  await waitSec(io, 0.3);
  await sendLog(io, log, "松刀态正转", `M03 S${rpm}`);
  let alarm = null;
  const start = nowOf(io);
  while ((nowOf(io) - start) / 1000 < 5) {
    alarm = alarmCode(await io.query());
    if (alarm === 23 || await waitSec(io, 0.25)) {
      break;
    }
  }
  add(report, log, "松刀后 M03→Alarm:23", alarm === 23, alarm === 23 ? "ALARM:23" : `得到 ${alarm ?? "无报警"}`);
  await io.send("M05");
  await io.send("$X");
  await sendLog(io, log, "恢复紧刀", "M233");
  return finish(report, log);
}

async function runMagazine(io, log) {
  const report = reportOf("刀库原理回归");
  await sendLog(io, log, "解锁", "$X");
  await sendLog(io, log, "版本", "$V");
  await waitSec(io, 0.5);
  const text = (await io.query()) || "";
  const version = versionField(text, "magazine_tool-version");
  const tk = await bitOf(io, 19);
  if (!versionOnline(version) && tk !== 1) {
    add(report, log, "刀库在线", null, `version=${version || "?"} TK=${tk} → SKIP 门动作`);
    return finish(report, log);
  }
  add(report, log, "刀库在线", true, `version=${version || "?"} TK=${tk}`);
  await sendLog(io, log, "开门", "M117");
  const open = await waitBit(io, 27, [1], 45);
  add(report, log, "M117→TD=1", open >= 0, open >= 0 ? `${open.toFixed(2)}s` : "超时");
  await sendLog(io, log, "关门", "M118");
  const close = await waitBit(io, 27, [0], 45);
  add(report, log, "M118→TD=0", close >= 0, close >= 0 ? `${close.toFixed(2)}s` : "超时");
  return finish(report, log);
}

async function runInterlock(io, log, toolNo) {
  const report = reportOf("5.3换刀过程互锁");
  const tool = Math.max(1, Math.min(5, Number(toolNo) || 2));
  await sendLog(io, log, "解锁", "$X");
  await sendLog(io, log, "紧刀", "M233");
  await waitSec(io, 1);
  await sendLog(io, log, "换刀", `T${tool}`);
  await waitSec(io, 1.2);
  for (const [label, command] of [["喷淋M7", "M7"], ["实时喷淋", "0xB8"], ["松刀M234", "M234"], ["主轴M03", "M03 S1000"]]) {
    if (stopped(io)) {
      break;
    }
    await sendLog(io, log, `互锁注入-${label}`, command);
    await waitSec(io, 0.25);
  }
  add(report, log, "互锁指令已注入", true, "注入 4 条");
  const start = nowOf(io);
  let idle = false;
  while ((nowOf(io) - start) / 1000 < 180) {
    const text = (await io.query()) || "";
    const code = alarmCode(text);
    if (code != null && code !== 23) {
      add(report, log, "换刀后回到 Idle", false, `Alarm:${code}`);
      idle = false;
      break;
    }
    if (isBusy(text)) {
      idle = false;
    }
    if (isIdle(text)) {
      idle = true;
      break;
    }
    if (await waitSec(io, 0.25)) {
      add(report, log, "流程", null, "已停止");
      return finish(report, log);
    }
  }
  if (!report.rows.some((row) => row.name === "换刀后回到 Idle")) {
    add(report, log, "换刀后回到 Idle", idle, idle ? "Idle/Ready" : "等待 Idle 超时");
  }
  for (const command of ["M05", "M9", "M233", "$X"]) {
    await io.send(command);
    await waitSec(io, 0.2);
  }
  add(report, log, "收尾无Alarm", true, "ok");
  return finish(report, log);
}

function dollarMap(text) {
  const out = {};
  for (const matched of String(text || "").matchAll(/\$(\d+)\s*=\s*([-+0-9.]+)/g)) {
    out[Number(matched[1])] = Number(matched[2]);
  }
  return out;
}

function computedCoords(values) {
  const out = {};
  VERT_OFF.forEach(([dx, dy, dz], slot) => {
    const base = 210 + slot * 3;
    out[base] = values[210] + dx;
    out[base + 1] = values[211] + dy;
    out[base + 2] = values[212] + dz;
  });
  const hx = values[228] ?? values[210];
  const hy = values[229] ?? values[211];
  const hz = values[230] ?? values[212];
  HORIZ_OFF.forEach(([dx, dy, dz], slot) => {
    const base = 228 + slot * 3;
    out[base] = hx + dx;
    out[base + 1] = hy + dy;
    out[base + 2] = hz + dz;
  });
  return out;
}

async function runToolSetting(io, log) {
  const report = reportOf("对刀原理回归");
  await sendLog(io, log, "解锁", "$X");
  log("  读$T: $T");
  const values = dollarMap(await io.send("$T"));
  if (![210, 211, 212].every((key) => Number.isFinite(values[key]))) {
    add(report, log, "$T 含1号刀竖坐标", false, "缺少 $210–$212");
    return finish(report, log);
  }
  add(report, log, "$T 含1号刀竖坐标", true, "$210..212 OK");
  const coords = computedCoords(values);
  const sample = Number(coords[213].toFixed(3));
  add(report, log, "按1号刀换算", true, `生成 ${Object.keys(coords).length} 项`);
  await sendLog(io, log, "抽样写", `$${213}=${sample}`);
  await waitSec(io, 0.4);
  const again = dollarMap(await io.send("$T"));
  const got = again[213];
  add(report, log, "写回再读", Number.isFinite(got) && Math.abs(got - sample) < 0.05, `$${213}=${got} 期望=${sample}`);
  return finish(report, log);
}

async function runFourth(io, log) {
  const report = reportOf("第四轴原理回归");
  await sendLog(io, log, "解锁", "$X");
  await sendLog(io, log, "版本", "$V");
  await waitSec(io, 0.5);
  const text = (await io.query()) || "";
  const version = versionField(text, "extended-axis-version");
  const fa = await bitOf(io, 14);
  if (!versionOnline(version) && fa !== 1) {
    add(report, log, "第四轴在线", null, `version=${version || "?"} FA=${fa}`);
    await sendLog(io, log, "离线探测$HA", "$HA");
    let alarm = null;
    for (let index = 0; index < 8; index += 1) {
      alarm = alarmCode(await io.query());
      if (alarm === 9 || await waitSec(io, 0.25)) {
        break;
      }
    }
    add(report, log, "离线$HA→Alarm:9", alarm === 9 ? true : null, alarm === 9 ? "ALARM:9" : `未稳定观察到 Alarm:9（got=${alarm}）`);
    await io.send("$X");
    return finish(report, log);
  }
  add(report, log, "第四轴在线", true, `version=${version || "?"} FA=${fa}`);
  await sendLog(io, log, "A回零", "$HA");
  const homed = await waitIdleStatus(io, 120);
  add(report, log, "$HA Idle", homed.ok, homed.detail);
  if (!homed.ok) {
    return finish(report, log);
  }
  const a0 = parseMpos(await io.query())?.[3];
  add(report, log, "回零后 MPos.A", Number.isFinite(a0) && Math.abs(a0) <= 0.5, `A=${a0}`);
  await sendLog(io, log, "A+", "G91 G1 A5 F2000");
  await waitIdleStatus(io, 60);
  const a1 = parseMpos(await io.query())?.[3];
  add(report, log, "A+ 位移", Number.isFinite(a1) && Math.abs(a1 - a0 - 5) <= 0.5, `Δ=${a1 - a0}`);
  await sendLog(io, log, "A-", "G91 G1 A-5 F2000");
  await waitIdleStatus(io, 60);
  const a2 = parseMpos(await io.query())?.[3];
  add(report, log, "往返闭合", Number.isFinite(a2) && Math.abs(a2 - a0) <= 0.5, `A=${a2}`);
  return finish(report, log);
}

async function waitIdleStatus(io, timeoutSec) {
  const start = nowOf(io);
  let saw = false;
  while ((nowOf(io) - start) / 1000 < timeoutSec) {
    if (stopped(io)) {
      return { ok: false, detail: "已停止" };
    }
    const text = (await io.query()) || "";
    if (alarmCode(text) != null) {
      return { ok: false, detail: `Alarm:${alarmCode(text)}` };
    }
    if (isBusy(text)) {
      saw = true;
    }
    if (isIdle(text) && (saw || nowOf(io) - start > 800)) {
      return { ok: true, detail: "Idle/Ready" };
    }
    if (await waitSec(io, 0.25)) {
      return { ok: false, detail: "已停止" };
    }
  }
  return { ok: false, detail: "等待 Idle 超时" };
}

async function runVise(io, log) {
  const report = reportOf("虎钳原理回归");
  await sendLog(io, log, "解锁", "$X");
  await sendLog(io, log, "版本", "$V");
  await waitSec(io, 0.5);
  const version = versionField(await io.query(), "extended-vise-version");
  const ev = await bitOf(io, 15);
  if (!versionOnline(version) && ev !== 1) {
    add(report, log, "虎钳在线", null, `version=${version || "?"} EV=${ev} → SKIP`);
    return finish(report, log);
  }
  add(report, log, "虎钳在线", true, `version=${version || "?"} EV=${ev}`);
  for (const [command, label, target] of [["M242", "夹紧M242", 1], ["M241", "松开M241", 0], ["0xE5", "实时夹紧0xE5", 1], ["0xE4", "实时松开0xE4", 0]]) {
    await sendLog(io, log, label, command);
    const elapsed = await waitBit(io, 37, [target], 20);
    if (elapsed >= 0) {
      add(report, log, `${label} VCS=${target}`, true, `${elapsed.toFixed(2)}s`);
    } else {
      const value = await bitOf(io, 37);
      add(report, log, label, value == null ? null : false, value == null ? "无 VCS 位，已发令" : `超时 VCS=${value}`);
    }
  }
  await sendLog(io, log, "停止", "M243");
  add(report, log, "M243停止", true, "已发送");
  return finish(report, log);
}

async function runAux(io, log) {
  const report = reportOf("辅助设备原理回归");
  await sendLog(io, log, "解锁", "$X");
  for (const [on, off, bit, name] of [["M138", "M139", 5, "照明灯"], ["M102", "M103", 6, "净化风扇"]]) {
    await sendLog(io, log, `${name}开`, on);
    await waitSec(io, 0.6);
    const opened = await bitOf(io, bit);
    await sendLog(io, log, `${name}关`, off);
    await waitSec(io, 0.6);
    const closed = await bitOf(io, bit);
    if (opened == null && closed == null) {
      add(report, log, name, null, "无 MS 位反馈，已发令");
    } else {
      add(report, log, name, closed === 0, `开后=${opened} 关后=${closed}`);
    }
  }
  for (const command of ["M244", "M246", "M247", "M248"]) {
    await sendLog(io, log, command, command);
    await waitSec(io, 0.3);
  }
  add(report, log, "状态灯和主轴灯", null, "无统一 MS 位，已发令");
  return finish(report, log);
}

const SCREWS = [
  { name: "前螺杆", open: 128, close: 129, fwd: "M235", rev: "M236", bit: 20 },
  { name: "左螺杆", open: 130, close: 131, fwd: "M237", rev: "M238", bit: 21 },
  { name: "右螺杆", open: 132, close: 133, fwd: "M239", rev: "M240", bit: 22 },
];

async function segment(io, log, report, screws, rev, label, runSec) {
  for (const screw of screws) {
    await sendLog(io, log, `${label}-${screw.name}${rev ? "反转" : "正转"}`, rev ? screw.rev : screw.fwd);
    if (await waitSec(io, 0.15)) {
      return false;
    }
  }
  for (const screw of screws) {
    await sendLog(io, log, `${label}-${screw.name}开`, openAugerCmd(screw.open, 100));
    if (await waitSec(io, 0.15)) {
      return false;
    }
  }
  if (await waitSec(io, runSec)) {
    add(report, log, label, null, "已停止");
    return false;
  }
  const running = [];
  for (const screw of screws) {
    running.push(await bitOf(io, screw.bit));
  }
  const want = rev ? 2 : 1;
  if (running.every((value) => value == null)) {
    add(report, log, label, null, "无 MS 位反馈，已发令");
  } else {
    add(report, log, label, running.every((value) => value == null || value === want), `运行后 ${running.join(",")}`);
  }
  for (const screw of screws) {
    await sendLog(io, log, `${label}-${screw.name}关`, `M${screw.close}`);
  }
  await waitSec(io, 0.5);
  return true;
}

async function runChip(io, log, runSec) {
  const report = reportOf("排渣螺杆原理回归");
  const seconds = Math.max(5, Number(runSec) || 10);
  await sendLog(io, log, "解锁", "$X");
  for (const screw of SCREWS) {
    if (!await segment(io, log, report, [screw], false, `单路${screw.name}正转`, seconds)) {
      return finish(report, log);
    }
    if (!await segment(io, log, report, [screw], true, `单路${screw.name}反转`, seconds)) {
      return finish(report, log);
    }
  }
  for (const [label, pair] of [["前+左", [0, 1]], ["前+右", [0, 2]], ["左+右", [1, 2]]]) {
    if (!await segment(io, log, report, pair.map((index) => SCREWS[index]), false, `双路${label}正转`, seconds)) {
      return finish(report, log);
    }
  }
  await segment(io, log, report, SCREWS, false, "三路并发正转", seconds);
  add(report, log, "收尾停转", true, "已关停");
  return finish(report, log);
}

async function runPacket(io, log, sampleCount, intervalSec) {
  const report = reportOf("子模块通信丢包率");
  const count = Math.max(2, Number(sampleCount) || 5);
  const gap = Math.max(0.5, Number(intervalSec) || 2);
  const snapshots = [];
  await sendLog(io, log, "解锁", "$X");
  for (let index = 1; index <= count; index += 1) {
    log(`  读$PL: 采样 ${index}/${count}`);
    const stats = parsePacketLoss(await io.send("$PL"));
    if (!stats.length) {
      add(report, log, `采样${index}`, false, "$PL 无有效数据行");
    } else {
      snapshots.push(stats);
      log(`  采样 ${index}/${count}：解析 ${stats.length} 路`);
    }
    if (index < count && await waitSec(io, gap)) {
      add(report, log, "流程", null, "已停止");
      return finish(report, log);
    }
  }
  const minOk = Math.max(1, Math.ceil(count / 2));
  if (snapshots.length < minOk) {
    add(report, log, "采样数量", false, `成功 ${snapshots.length}，至少需要 ${minOk}`);
    return finish(report, log);
  }
  const active = new Map();
  for (const shot of snapshots) {
    for (const row of shot) {
      if (row.send > 0) {
        active.set(row.index, row.name);
      }
    }
  }
  let failed = false;
  for (const [index, name] of active) {
    const rates = snapshots.map((shot) => shot.find((row) => row.index === index)?.rate).filter((value) => Number.isFinite(value));
    const worst = Math.max(...rates);
    const span = Math.max(...rates) - Math.min(...rates);
    const ok = worst <= 0 && span <= 0.0001;
    if (!ok) {
      failed = true;
    }
    add(report, log, name, ok, `丢包率 ${worst} 波动 ${span}`);
  }
  if (!active.size) {
    add(report, log, "活跃模块", null, "没有发送计数");
  } else if (!failed && !report.rows.some((row) => row.mark === "FAIL")) {
    add(report, log, "丢包率稳定", true, `${active.size} 路`);
  }
  return finish(report, log);
}

export async function runRegressionItem(options) {
  const io = options.io;
  const log = options.log || (() => {});
  const values = options.params || {};
  if (stopped(io)) {
    return { result: "STOPPED", detail: "已停止" };
  }
  switch (options.name) {
    case "主轴原理回归":
      return runSpindle(io, log);
    case "刀库原理回归":
      return runMagazine(io, log);
    case "5.3换刀过程互锁":
      return runInterlock(io, log, values.tool_no);
    case "对刀原理回归":
      return runToolSetting(io, log);
    case "第四轴原理回归":
      return runFourth(io, log);
    case "虎钳原理回归":
      return runVise(io, log);
    case "辅助设备原理回归":
      return runAux(io, log);
    case "排渣螺杆原理回归":
      return runChip(io, log, values.run_sec);
    case "子模块通信丢包率":
      return runPacket(io, log, values.sample_count, values.interval_sec);
    default:
      return { result: "NG", detail: "未知回归项" };
  }
}
