import {
  buildRfidWriteCommand,
  parseRfidWriteCommand,
  rfidWriteLineForTool,
  runMagazineDoorAuto,
  runMagazineToolChangeAuto,
  runRfidWriteVerify,
  checklistView,
  defaultParams,
  estimateTotalSec,
  formatDurationCn,
  resultIsPass,
  runScreenSn,
  runSuite,
  runViseQueueAuto,
  summarizeResults,
} from "/mod/checklist-suite.js";
import { runHomeOnce, runHomeRepeat, runTravelSurvey } from "/mod/homing.js";
import { runFourthAxisAging } from "/mod/fourth-axis.js";
import { regressionView, runRegressionItem } from "/mod/regression.js";
import { TOOL_CATEGORIES, VERDICTS, formatToolReport, parseTriggerCommands, triggerLabel } from "/mod/tool-scenarios.js";
import { parseToolCycle, runZStress } from "/mod/z-stress.js";
import { mergeStatus, overrideCommand, runFeedOverrideAuto } from "/mod/feed-override.js";
import {
  OVERSEAS,
  diffOverseas,
  pullbackNote,
  restorePending,
  shiftMagazineXy,
} from "/mod/params.js";
import {
  applyToolSettingCoords,
  formatToolCoord,
  toolSetterWriteParams,
  toolSettingGoZeroCommands,
  toolSlotWriteParams,
} from "/mod/tool-setting.js";
import {
  BASIC_TOOL_ROWS,
  DEFAULT_MAGAZINE_COORDS_BATCH,
  buildMagazineFromTool1,
  floatsFromAssignments,
  formatMagazineCoordBatch,
  magazineRows,
  mergedMagazineFloats,
  parseDollarLines,
  parseMagazineCoordBatch,
} from "/mod/magazine-coords.js";
import { MCU_ROWS, mcuLine, parseReportSn, parseVersionReport } from "/mod/versions.js";
import {
  decodeMsBits,
  isPacketLossComplete,
  packetLossNote,
  parsePacketLoss,
  parseStatusFields,
} from "/mod/machine-info.js";
import {
  dollarValueAsOn,
  parseQuickCommand,
  parseToolNumber,
  shouldAutoUnlockOnStatus,
  toggleLabel,
} from "/mod/toolbar.js";

const hostInput = document.querySelector("#host");
const savedHost = document.querySelector("#saved-host");
const passwordInput = document.querySelector("#password");
const linkState = document.querySelector("#link-state");
const softLimitBtn = document.querySelector("#soft-limit");
const safetyModeBtn = document.querySelector("#safety-mode");
const packetLossBtn = document.querySelector("#packet-loss");
const autoUnlockBtn = document.querySelector("#auto-unlock");
const toolNoInput = document.querySelector("#tool-no");
const quickCmdInput = document.querySelector("#quick-cmd");
const nav = document.querySelector("#nav");
const blurb = document.querySelector("#blurb");
const pageTitle = document.querySelector("#page-title");
const pageNode = document.querySelector("#page");
const statusline = document.querySelector("#statusline");
const showStatus = document.querySelector("#show-status");
const logSearch = document.querySelector("#log-search");
const logType = document.querySelector("#log-type");
const logNode = document.querySelector("#log");
const logPanel = document.querySelector(".log-panel");
const notice = document.querySelector("#notice");

const AUTO_UNLOCK_KEY = "screen-web-auto-unlock";
const toolbarState = {
  connected: false,
  softLimit: null,
  safetyMode: null,
  packetLossOn: false,
  autoUnlock: localStorage.getItem(AUTO_UNLOCK_KEY) === "1",
  prevStatus: "",
  prevAlarmCode: null,
  lastUnlockAt: 0,
  unlockBusy: false,
  packetLossTimer: 0,
  settingsTimer: 0,
};

const dollars = new Map();
const rxRecent = [];
const toolPositions = {};
const toolLabels = new Map();
const openTabs = new Map();
const versionParts = {};
const verInputs = new Map();
let pages = [];
let groups = [];
let currentPage = null;
let lastMpos = null;
let orientation = 1;
let waitingVersion = false;
let waitingSn = false;
let screenHw = "";
let screenSn = "";
let overseasCheck = false;
let checkTimer = 0;
let checkShownForBurst = false;
let feedRunning = false;
let feedStop = { requested: false };
const suiteState = {
  running: false,
  stop: { requested: false, skip: false, itemAbort: false },
  lines: [],
  badges: {},
  results: [],
  progress: 0,
  progressText: "待命",
  elapsedSec: 0,
  startedAt: 0,
};
let suiteUi = null;
let suiteRows = new Map();
let suiteTick = 0;
const specialRun = { name: "" };
let cloudDevices = [];
let cloudPoll = 0;
let cloudView = 0;
const SCREEN_PORT = 65002;

const LAST_LINK_KEY = "screen-web-link";

function rememberLink() {
  const host = hostInput.value.trim();
  if (!host) {
    return;
  }
  localStorage.setItem(LAST_LINK_KEY, JSON.stringify({
    host,
    password: passwordInput.value,
  }));
}

function restoreLink() {
  try {
    const saved = JSON.parse(localStorage.getItem(LAST_LINK_KEY) || "");
    if (!saved?.host) {
      return false;
    }
    hostInput.value = saved.host;
    passwordInput.value = saved.password || "";
    return true;
  } catch {
    return false;
  }
}

restoreLink();

const WIDE = new Set(["params", "cloud", "push-ota", "firmware", "machine-info", "gcode", "efficiency", "checklist", "chips", "log", "feedauto", "override", "fa-aging", "toolsetting", "note", "archive-devices", "archive-records", "archive-events", "archive-cloud-queries", "archive-cloud-compares", "archive-page-data", "suite", "homing", "toolchange", "zstress", "regression"]);
const SKIP_BUTTONS = new Set(["firmware", "machine-info", "cloud", "toolsetting", "feedauto", "override", "fa-aging", "note", "log", "checklist", "chips", "efficiency", "gcode", "spindle", "magazine-ctrl", "rfid-write", "toolparams", "prod-cooling"]);

function headers() {
  return { "Content-Type": "application/json" };
}

function classifyLog(text, level) {
  const raw = String(text || "");
  if (level === "warning" || /\[ERROR\]|错误|失败|超时|NG\b/.test(raw)) {
    return "错误";
  }
  if (/WARNING|警告/.test(raw)) {
    return "警告";
  }
  if (/完成|通过|成功/.test(raw)) {
    return "成功";
  }
  return "";
}

function lineMatchesLogFilter(line) {
  const kind = logType?.value || "";
  if (kind && line.dataset.kind !== kind) {
    return false;
  }
  const query = (logSearch?.value || "").trim().toLowerCase();
  return !query || line.textContent.toLowerCase().includes(query);
}

function applyLogFilter() {
  if (!logNode) {
    return;
  }
  for (const line of logNode.children) {
    line.hidden = !lineMatchesLogFilter(line);
  }
}

function appendLog(text, level) {
  const line = document.createElement("div");
  const kind = classifyLog(text, level);
  if (kind) {
    line.dataset.kind = kind;
  }
  if (level === "warning" || kind === "错误" || kind === "警告") {
    line.className = "warn";
  }
  const stamp = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  const shown = `${stamp}  ${text}`;
  line.textContent = shown;
  line.hidden = !lineMatchesLogFilter(line);
  logNode.appendChild(line);
  while (logNode.childNodes.length > 500) {
    logNode.removeChild(logNode.firstChild);
  }
  if (!line.hidden) {
    logNode.scrollTop = logNode.scrollHeight;
  }
  fetch("/api/log", {
    method: "POST",
    headers: headers(),
    body: JSON.stringify({ line: shown.slice(0, 8000) }),
  }).catch(() => {});
}

function notify(title, body) {
  document.querySelector("#notice-title").textContent = title;
  document.querySelector("#notice-body").textContent = body;
  notice.showModal();
}

function paintToggle(button, name, on) {
  if (!button) {
    return;
  }
  button.textContent = toggleLabel(name, on);
  button.classList.toggle("on", on === true);
  button.classList.toggle("off", on === false);
}

function paintToolbar() {
  paintToggle(softLimitBtn, "软限位", toolbarState.softLimit);
  paintToggle(safetyModeBtn, "安全模式", toolbarState.safetyMode);
  paintToggle(packetLossBtn, "丢包率", toolbarState.packetLossOn);
  paintToggle(autoUnlockBtn, "自动解锁", toolbarState.autoUnlock);
}

function renderState(state) {
  const connected = Boolean(state.connected);
  linkState.textContent = connected ? `已连接 ${state.host}:${state.port}` : "未连接";
  linkState.classList.toggle("ok", connected);
  const wasConnected = toolbarState.connected;
  toolbarState.connected = connected;
  if (!connected) {
    stopPacketLossMonitor(false);
    toolbarState.softLimit = null;
    toolbarState.safetyMode = null;
    toolbarState.prevStatus = "";
    toolbarState.prevAlarmCode = null;
    paintToolbar();
    return;
  }
  paintToolbar();
  if (!wasConnected) {
    refreshToolbarSettings();
  }
}

function refreshToolbarSettings() {
  if (!toolbarState.connected) {
    return;
  }
  window.clearTimeout(toolbarState.settingsTimer);
  toolbarState.settingsTimer = window.setTimeout(() => {
    sendCommand("$$").catch(() => {});
  }, 200);
}

function applySoftLimit(on) {
  toolbarState.softLimit = Boolean(on);
  paintToggle(softLimitBtn, "软限位", toolbarState.softLimit);
}

function applySafetyMode(on) {
  toolbarState.safetyMode = Boolean(on);
  paintToggle(safetyModeBtn, "安全模式", toolbarState.safetyMode);
}

function syncToolbarFromDollars() {
  const soft = dollarValueAsOn(dollars.get(20));
  if (soft != null) {
    applySoftLimit(soft);
  }
  const safety = dollarValueAsOn(dollars.get(49));
  if (safety != null) {
    applySafetyMode(safety);
  }
}

function statusHead(text) {
  const matched = String(text || "").match(/<([^|>\r\n]+)/);
  return matched ? matched[1].trim() : "";
}

function maybeAutoUnlock(statusText) {
  const data = mergeStatus(statusText);
  const status = statusHead(statusText) || data.status;
  if (!status) {
    return;
  }
  const code = alarmCodeFromStatusText(status);
  const now = Date.now() / 1000;
  if (shouldAutoUnlockOnStatus({
    enabled: toolbarState.autoUnlock,
    prevStatus: toolbarState.prevStatus,
    status,
    code,
    prevCode: toolbarState.prevAlarmCode,
    nowMono: now,
    lastUnlockMono: toolbarState.lastUnlockAt,
    unlockBusy: toolbarState.unlockBusy,
    connected: toolbarState.connected,
  })) {
    toolbarState.lastUnlockAt = now;
    appendLog(`自动解锁：检测到软急停 ${status}`, "warning");
    doUnlock().catch(showErr);
  }
  toolbarState.prevStatus = status;
  toolbarState.prevAlarmCode = code;
  if (data.SA != null && String(data.SA).trim() !== "") {
    const sa = Number(data.SA);
    if (Number.isFinite(sa)) {
      applySafetyMode(sa !== 0);
    }
  }
}

function alarmCodeFromStatusText(status) {
  const matched = String(status || "").match(/^Alarm:(\d+)/i);
  return matched ? Number(matched[1]) : null;
}

async function doUnlock() {
  if (toolbarState.unlockBusy) {
    return;
  }
  toolbarState.unlockBusy = true;
  try {
    await sendCommand("$X");
  } finally {
    toolbarState.unlockBusy = false;
  }
}

function stopPacketLossMonitor(announce = true) {
  if (toolbarState.packetLossTimer) {
    window.clearInterval(toolbarState.packetLossTimer);
    toolbarState.packetLossTimer = 0;
  }
  const wasOn = toolbarState.packetLossOn;
  toolbarState.packetLossOn = false;
  paintToggle(packetLossBtn, "丢包率", false);
  if (announce && wasOn) {
    appendLog("丢包率监控已关闭", "info");
  }
}

function startPacketLossMonitor() {
  if (!toolbarState.connected) {
    notify("提示", "请先连接设备再开启丢包率监控");
    return;
  }
  stopPacketLossMonitor(false);
  toolbarState.packetLossOn = true;
  paintToggle(packetLossBtn, "丢包率", true);
  appendLog("丢包率监控已开启：每 30s 查询 $PL", "info");
  const tick = () => {
    if (!toolbarState.connected || !toolbarState.packetLossOn) {
      return;
    }
    sendCommand("$PL").catch((err) => appendLog(`丢包率查询失败: ${err.message}`, "warning"));
  };
  tick();
  toolbarState.packetLossTimer = window.setInterval(tick, 30000);
}

function notePacketLoss(text) {
  if (!toolbarState.packetLossOn) {
    return;
  }
  const rows = parsePacketLoss(text);
  if (!rows.length) {
    return;
  }
  appendLog(`丢包率采样：${packetLossNote(rows)}`, rows.some((row) => row.loss > 0) ? "warning" : "info");
}

function dollarObject() {
  return Object.fromEntries(dollars);
}

function rememberDollars(text) {
  const incoming = {};
  let found = false;
  for (const line of String(text).split(/\r?\n/)) {
    const matched = line.match(/\$(\d+)\s*=\s*([^\s<]+)/);
    if (matched) {
      const num = Number(matched[1]);
      dollars.set(num, matched[2]);
      incoming[num] = matched[2];
      found = true;
    }
  }
  if (found) {
    toolParamUi?.applyIncoming?.(incoming);
    syncToolbarFromDollars();
    syncToolCoords();
    scheduleParamSnapshot();
    if (overseasCheck) {
      scheduleOverseasCheck();
    }
  }
}

function rememberMotion(text) {
  const data = mergeStatus(text);
  if (data.MPos) {
    const parts = String(data.MPos).split(",").map(Number);
    if (parts.length >= 3 && parts.every((value) => Number.isFinite(value))) {
      lastMpos = { x: parts[0], y: parts[1], z: parts[2] };
    }
  }
  if (data.TP != null && String(data.TP).trim() !== "") {
    const next = Number(data.TP);
    if (Number.isFinite(next) && next !== orientation) {
      orientation = next;
      syncToolCoords();
    }
  }
  if (data.status) {
    const status = text.match(/<([^>\n]+)>/);
    if (status) {
      statusline.textContent = `状态：<${status[1]}>`;
      statusline.title = statusline.textContent;
    }
    maybeAutoUnlock(text);
  }
}

function rememberVersions(text) {
  if (waitingVersion && /version:/i.test(text)) {
    Object.assign(versionParts, parseVersionReport(text));
    paintFirmware();
    window.clearTimeout(rememberVersions.timer);
    rememberVersions.timer = window.setTimeout(() => {
      waitingVersion = false;
      saveSnapshot("firmware", { versions: { ...versionParts }, screenHw, screenSn }).catch(() => {});
    }, 2500);
  }
  if (waitingSn) {
    const parsed = parseReportSn(text);
    if (parsed) {
      screenHw = parsed.hw;
      screenSn = parsed.sn;
      waitingSn = false;
      paintFirmware();
      saveSnapshot("firmware", { versions: { ...versionParts }, screenHw, screenSn }).catch(() => {});
      bindScreenSn(parsed.sn).catch(() => {});
    }
  }
}

function noteRx(text) {
  rxRecent.push(text);
  if (rxRecent.length > 200) {
    rxRecent.shift();
  }
  rememberDollars(text);
  rememberMotion(text);
  rememberVersions(text);
  notePacketLoss(text);
  const periodic = text.includes("MPos:") || /<(Ready|Idle|Moving|Homing|Alarm|Run|Hold)/i.test(text);
  if (periodic && !showStatus.checked) {
    refreshParams();
    return;
  }
  appendLog(text, "info");
  refreshParams();
}

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: headers(),
    body: JSON.stringify(body || {}),
  });
  const data = await response.json();
  if (!response.ok || data.ok === false) {
    throw new Error(data.message || "请求失败");
  }
  return data;
}

async function sendCommand(command) {
  await post("/api/command", { command, page: currentPage?.id || "" });
}

function currentHost() {
  return hostInput.value.trim();
}

async function bindScreenSn(sn) {
  const host = currentHost();
  const value = String(sn || "").trim();
  if (!host || !value) {
    return;
  }
  await post("/api/store/screen-sn", {
    host,
    port: SCREEN_PORT,
    sn: value,
  });
}

async function saveRecord(input) {
  await post("/api/store/records", {
    host: currentHost(),
    sn: screenSn,
    page: currentPage?.id || "",
    ...input,
  });
}

async function saveSnapshot(kind, body) {
  const host = currentHost();
  if (!host) {
    return;
  }
  await post("/api/store/snapshots", { host, kind, body });
}

let paramSaveTimer = 0;
function scheduleParamSnapshot() {
  if (dollars.size < 8 || !currentHost()) {
    return;
  }
  window.clearTimeout(paramSaveTimer);
  paramSaveTimer = window.setTimeout(() => {
    saveSnapshot("params", dollarObject()).catch(() => {});
  }, 1500);
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function sendText(command) {
  const mark = rxRecent.length;
  await sendCommand(command);
  const deadline = Date.now() + 700;
  while (Date.now() < deadline) {
    if (rxRecent.length > mark) {
      await sleep(120);
      break;
    }
    await sleep(40);
  }
  return rxRecent.slice(mark).join("\n");
}

async function queryMachine() {
  const mark = rxRecent.length;
  await sendCommand("?");
  const deadline = Date.now() + 1200;
  while (Date.now() < deadline) {
    const chunk = rxRecent.slice(mark).join("\n");
    if (/<[^>]*MPos:/.test(chunk) || /<Alarm/i.test(chunk)) {
      return chunk;
    }
    await sleep(80);
  }
  return rxRecent.slice(mark).join("\n") || rxRecent.slice(-4).join("\n");
}

function setIntent(node, intent) {
  node.classList.remove("btn-primary", "intent-quiet", "intent-warn", "intent-busy", "stop");
  if (intent === "primary") {
    node.classList.add("btn-primary");
  } else if (intent === "quiet") {
    node.classList.add("intent-quiet");
  } else if (intent === "warn") {
    node.classList.add("intent-warn");
  } else if (intent === "busy") {
    node.classList.add("intent-busy");
  } else if (intent === "danger") {
    node.classList.add("stop");
  }
}

function button(label, onClick, className) {
  const node = document.createElement("button");
  node.type = "button";
  node.textContent = label;
  if (className) {
    node.className = className;
  }
  node.addEventListener("click", onClick);
  return node;
}

function buttonRow(buttons) {
  const row = document.createElement("div");
  row.className = "btn-grid";
  for (const item of buttons || []) {
    row.appendChild(button(item.label, () => {
      if (item.command === "$$") {
        checkShownForBurst = false;
      }
      sendCommand(item.command).catch((err) => appendLog(err.message, "warning"));
    }));
  }
  return row;
}

function field(labelText, value) {
  const label = document.createElement("label");
  label.textContent = labelText;
  const input = document.createElement("input");
  input.value = value;
  label.appendChild(input);
  return { label, input };
}

function showErr(err) {
  appendLog(err.message, "warning");
}

function jog(axis, sign, distance, feed) {
  const dist = Number(distance);
  const rate = Number(feed);
  if (!(dist > 0) || !(rate > 0)) {
    appendLog("距离和速度须大于 0", "warning");
    return;
  }
  const signed = sign < 0 ? `-${dist}` : String(dist);
  sendCommand(`$J=G21G91${axis}${signed}F${rate}`).catch(showErr);
}

function renderSection(section, options = {}) {
  const box = document.createElement("section");
  box.className = "group";
  if (WIDE.has(section.kind) || (section.groups || []).some((group) => (group.buttons || []).length > 6)) {
    box.classList.add("wide");
  }
  if (section.layout === "stack") {
    box.classList.add("stack");
  }
  if (section.title && section.kind !== "cloud" && !options.hideTitle) {
    const title = document.createElement("h2");
    title.textContent = section.title;
    box.appendChild(title);
  }
  if (section.kind === "note") {
    box.appendChild(note(section.note));
  } else if (section.kind === "log") {
    box.appendChild(note("收发记录在页面底部。勾选「记录周期状态」后，Ready 行也会写入日志。"));
  } else if (section.kind === "checklist") {
    const list = document.createElement("ol");
    list.className = "check-list";
    for (const name of section.items) {
      const item = document.createElement("li");
      item.textContent = name;
      list.appendChild(item);
    }
    box.appendChild(list);
  } else if (section.kind === "chips") {
    box.appendChild(chipTable(section.rows));
  } else if (section.kind === "jog") {
    box.appendChild(section.layout === "pad" ? jogPad(section) : section.layout === "xyz" ? xyzPad(section) : jogRow());
  } else if (section.kind === "spindle") {
    box.appendChild(spindleRow(section));
  } else if (section.kind === "prod-cooling") {
    box.appendChild(prodCoolingPanel());
  } else if (section.kind === "magazine-ctrl") {
    box.appendChild(magazineControlPanel());
  } else if (section.kind === "rfid-write") {
    box.appendChild(rfidWritePanel(section.note));
  } else if (section.kind === "toolparams") {
    box.appendChild(toolParamsPanel(section.note));
  } else if (section.kind === "astep") {
    box.appendChild(aStepRow(section));
  } else if (section.kind === "fa-aging") {
    box.appendChild(fourthAxisPanel());
  } else if (section.kind === "override") {
    box.appendChild(overridePanel(section.note));
  } else if (section.kind === "gcode") {
    box.appendChild(gcodeBox());
  } else if (section.kind === "params") {
    box.appendChild(paramsPanel());
  } else if (section.kind === "efficiency") {
    box.appendChild(efficiencyForm());
  } else if (section.kind === "firmware") {
    box.appendChild(firmwarePanel());
  } else if (section.kind === "machine-info") {
    box.appendChild(machineInfoPanel());
  } else if (section.kind === "cloud") {
    box.appendChild(cloudPanel());
  } else if (section.kind === "push-ota") {
    box.appendChild(pushOtaPanel());
  } else if (section.kind === "toolsetting") {
    box.appendChild(toolSettingPanel(section.note));
  } else if (section.kind === "feedauto") {
    box.appendChild(feedPanel(section.note));
  } else if (section.kind === "suite") {
    box.appendChild(suitePanel());
  } else if (section.kind === "homing") {
    box.appendChild(homingPanel());
  } else if (section.kind === "toolchange") {
    box.appendChild(toolChangePanel());
  } else if (section.kind === "zstress") {
    box.appendChild(zStressPanel());
  } else if (section.kind === "regression") {
    box.appendChild(regressionPanel());
  } else if (section.kind === "archive-devices") {
    box.appendChild(archiveDevices());
  } else if (section.kind === "archive-records") {
    box.appendChild(archiveRecords());
  } else if (section.kind === "archive-events") {
    box.appendChild(archiveEvents());
  } else if (section.kind === "archive-cloud-queries") {
    box.appendChild(archiveCloudQueries());
  } else if (section.kind === "archive-cloud-compares") {
    box.appendChild(archiveCloudCompares());
  } else if (section.kind === "archive-page-data") {
    box.appendChild(archivePageData());
  }
  if (section.buttons && section.layout !== "pad" && section.layout !== "xyz" && section.kind !== "astep" && !SKIP_BUTTONS.has(section.kind)) {
    box.appendChild(buttonRow(section.buttons));
  }
  for (const group of section.groups || []) {
    const sub = document.createElement("h3");
    sub.textContent = group.title;
    box.appendChild(sub);
    if (group.note) {
      const hint = document.createElement("p");
      hint.className = "hint";
      hint.textContent = group.note;
      box.appendChild(hint);
    }
    box.appendChild(buttonRow(group.buttons));
  }
  if (section.auto === "vise") {
    box.appendChild(viseAutoPanel());
  }
  return box;
}

function note(text) {
  const node = document.createElement("p");
  node.className = "note";
  node.textContent = text;
  return node;
}

function chipTable(rows) {
  const table = document.createElement("table");
  const head = document.createElement("tr");
  for (const name of ["模块", "芯片", "烧录方式", "A/B 地址"]) {
    const cell = document.createElement("th");
    cell.textContent = name;
    head.appendChild(cell);
  }
  table.appendChild(head);
  for (const row of rows) {
    const tr = document.createElement("tr");
    for (const value of row) {
      const cell = document.createElement("td");
      cell.textContent = value;
      tr.appendChild(cell);
    }
    table.appendChild(tr);
  }
  return table;
}

function xyzPad(section) {
  const distance = field("距离 mm", "10");
  const feed = field("速度", "1000");
  const params = document.createElement("div");
  params.className = "axis-params";
  params.append(distance.label, feed.label);
  const pad = document.createElement("div");
  pad.className = "axis-pad";
  const go = (axis, sign) => () => jog(axis, sign, distance.input.value, feed.input.value);
  const cells = [
    null, ["Y+", go("Y", 1)], ["Z+", go("Z", 1)],
    ["X-", go("X", -1)], null, ["X+", go("X", 1)],
    null, ["Y-", go("Y", -1)], ["Z-", go("Z", -1)],
  ];
  for (const cell of cells) {
    if (!cell) {
      pad.appendChild(document.createElement("span"));
      continue;
    }
    pad.appendChild(jogKey(cell[0], cell[1]));
  }
  const home = document.createElement("div");
  home.className = "axis-home";
  for (const item of section.buttons || []) {
    const node = button(item.label, () => sendCommand(item.command).catch(showErr));
    node.title = item.command;
    home.appendChild(node);
  }
  const wrap = document.createElement("div");
  wrap.className = "axis-board";
  wrap.append(params, pad, home);
  return wrap;
}

function jogRow() {
  const distance = field("距离 mm", "10", 72);
  const feed = field("速度", "1000", 80);
  const row = document.createElement("div");
  row.className = "row";
  row.append(distance.label, feed.label);
  for (const axis of ["X", "Y", "Z", "A"]) {
    row.appendChild(button(`${axis}+`, () => jog(axis, 1, distance.input.value, feed.input.value)));
    row.appendChild(button(`${axis}-`, () => jog(axis, -1, distance.input.value, feed.input.value)));
  }
  return row;
}

function jogKey(label, onClick, className) {
  const node = button(label, onClick, className);
  node.title = label;
  return node;
}

function jogPad(section) {
  const distance = field("距离 mm", "10", 72);
  const feed = field("速度", "1000", 80);
  const params = document.createElement("div");
  params.className = "row";
  params.append(distance.label, feed.label);
  for (const item of section.buttons || []) {
    const node = button(item.label, () => sendCommand(item.command).catch(showErr), item.command === "0x85" ? "stop" : "");
    node.title = item.command === "0x85" ? "点动停止" : item.command;
    params.appendChild(node);
  }

  const pad = document.createElement("div");
  pad.className = "jog-pad";
  const go = (axis, sign) => () => jog(axis, sign, distance.input.value, feed.input.value);
  const cells = [
    ["A+", go("A", 1), ""],
    ["Y-", go("Y", -1), ""],
    ["Z+", go("Z", 1), ""],
    ["X-", go("X", -1), ""],
    null,
    ["X+", go("X", 1), ""],
    ["A-", go("A", -1), ""],
    ["Y+", go("Y", 1), ""],
    ["Z-", go("Z", -1), ""],
  ];
  for (const cell of cells) {
    if (!cell) {
      const center = section.center || { label: "回零", command: "$H" };
      const node = button(center.label, () => sendCommand(center.command).catch(showErr), "jog-home");
      node.title = "回零";
      pad.appendChild(node);
      continue;
    }
    pad.appendChild(jogKey(cell[0], cell[1], cell[2]));
  }
  const wrap = document.createElement("div");
  wrap.className = "jog-board";
  wrap.append(params, pad);
  return wrap;
}

function spindleRow(section) {
  const speed = field("转速", "1000");
  speed.label.classList.add("inline");
  const row = document.createElement("div");
  row.className = "btn-grid spindle-controls";
  row.append(speed.label);
  row.appendChild(button("正转 M03", () => sendCommand(`M03 S${speed.input.value}`).catch(showErr)));
  row.appendChild(button("反转 M04", () => sendCommand(`M04 S${speed.input.value}`).catch(showErr)));
  for (const item of section?.buttons || []) {
    row.appendChild(button(item.label, () => {
      sendCommand(item.command).catch((err) => appendLog(err.message, "warning"));
    }));
  }
  return row;
}

function aStepRow(section) {
  const step = field("步长", "5");
  const feed = field("速度", "20000");
  const params = document.createElement("div");
  params.className = "axis-params";
  params.append(step.label, feed.label);
  const moves = document.createElement("div");
  moves.className = "axis-pair";
  const turn = (sign) => () => {
    const delta = sign < 0 ? `-${step.input.value}` : step.input.value;
    sendCommand(`G91 G1 A${delta} F${feed.input.value}`).catch(showErr);
  };
  moves.append(button("正转一步", turn(1)), button("反转一步", turn(-1)));
  const home = document.createElement("div");
  home.className = "axis-actions";
  for (const item of section.buttons || []) {
    const node = button(item.label, () => sendCommand(item.command).catch(showErr));
    node.title = item.command;
    home.appendChild(node);
  }
  const wrap = document.createElement("div");
  wrap.className = "axis-board";
  wrap.append(params, moves, home);
  if (section.variant === "prod") {
    wrap.appendChild(prodFourthRotatePanel());
  }
  return wrap;
}

function parseAngleExpr(raw) {
  const parts = String(raw || "").trim().split("*").map((part) => part.trim()).filter(Boolean);
  if (!parts.length) {
    throw new Error("请填写有效旋转角度，例如 360 或 360*2");
  }
  return parts.reduce((acc, part) => {
    const value = Number(part);
    if (!Number.isFinite(value)) {
      throw new Error("请填写有效旋转角度，例如 360 或 360*2");
    }
    return acc * value;
  }, 1);
}

function prodFourthRotatePanel() {
  const box = document.createElement("div");
  box.className = "prod-fourth";
  box.appendChild(hintText("测试提示：A轴最大速度 $113=10000，加速度 $123=850，$103=720。"));
  const angle = field("旋转角度 A", "360");
  const degMin = field("角度/min", "3600");
  const rpm = field("rpm", "20");
  const mode = document.createElement("div");
  mode.className = "actions";
  const degRadio = document.createElement("label");
  degRadio.className = "inline";
  const degInput = document.createElement("input");
  degInput.type = "radio";
  degInput.name = "prod-fourth-speed";
  degInput.value = "deg";
  degInput.checked = true;
  degRadio.append(degInput, document.createTextNode("按角度/min"));
  const rpmRadio = document.createElement("label");
  rpmRadio.className = "inline";
  const rpmInput = document.createElement("input");
  rpmInput.type = "radio";
  rpmInput.name = "prod-fourth-speed";
  rpmInput.value = "rpm";
  rpmRadio.append(rpmInput, document.createTextNode("按 rpm"));
  mode.append(angle.label, degRadio, degMin.label, rpmRadio, rpm.label);
  mode.appendChild(button("按所选速度旋转A轴", () => {
    try {
      const degrees = parseAngleExpr(angle.input.value);
      const feed = rpmInput.checked ? Number(rpm.input.value) * 360 : Number(degMin.input.value);
      if (!(feed > 0)) {
        throw new Error("速度须大于 0");
      }
      sendCommand(`G91 G1 A${degrees} F${feed}`).catch(showErr);
    } catch (err) {
      notify("提示", err.message || "参数无效");
    }
  }));
  box.append(mode);
  return box;
}

function magazineControlPanel() {
  const wrap = document.createElement("div");
  wrap.className = "magazine-ctrl";
  const tool = field("刀号", "1");
  tool.input.type = "number";
  tool.input.min = "0";
  tool.input.max = "5";
  const row = document.createElement("div");
  row.className = "actions";
  row.append(
    tool.label,
    button("换刀", () => {
      const n = Number(tool.input.value);
      if (!Number.isInteger(n) || n < 0 || n > 5) {
        notify("提示", "刀号须为 0–5 的整数");
        return;
      }
      sendCommand(`T${n}`).catch(showErr);
    }),
    button("还刀", () => sendCommand("T0").catch(showErr)),
    button("对刀", () => sendCommand("M124").catch(showErr)),
  );
  const cmds = document.createElement("div");
  cmds.className = "btn-grid";
  for (const item of [
    { label: "开门", command: "M117" },
    { label: "关门", command: "M118" },
    { label: "获取刀库信息", command: "$T" },
    { label: "读取全部刀信息", command: "$A" },
    { label: "重置刀库舵机零位", command: "M123" },
    { label: "T0", command: "T0" },
    { label: "T1", command: "T1" },
    { label: "T2", command: "T2" },
    { label: "T3", command: "T3" },
    { label: "T4", command: "T4" },
    { label: "T5", command: "T5" },
  ]) {
    cmds.appendChild(button(item.label, () => sendCommand(item.command).catch(showErr)));
  }
  const auto = document.createElement("section");
  auto.className = "magazine-auto";
  const autoTitle = document.createElement("h3");
  autoTitle.textContent = "自动测";
  const doorCount = document.createElement("input");
  doorCount.type = "number";
  doorCount.min = "0";
  doorCount.value = "10";
  doorCount.setAttribute("aria-label", "开门关门次数");
  const doorRow = document.createElement("div");
  doorRow.className = "magazine-auto-row";
  doorRow.append(
    document.createTextNode("开门关门 次数(0=无限):"),
    doorCount,
    button("开始", () => startMagazineDoor(doorCount.value, doorStatus).catch(showErr)),
    button("停止", () => stopMagazineAuto("刀库门自动测试"), "stop"),
  );
  const toolBoxes = [];
  const toolChecks = document.createElement("span");
  toolChecks.className = "actions";
  for (const n of [0, 1, 2, 3, 4, 5]) {
    const label = document.createElement("label");
    label.className = "inline";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.value = String(n);
    box.checked = n === 1;
    toolBoxes.push(box);
    label.append(box, document.createTextNode(`T${n}`));
    toolChecks.appendChild(label);
  }
  const interval = document.createElement("input");
  interval.type = "number";
  interval.min = "200";
  interval.value = "39000";
  interval.setAttribute("aria-label", "换刀间隔毫秒");
  const repeats = document.createElement("input");
  repeats.type = "number";
  repeats.min = "1";
  repeats.value = "1";
  repeats.setAttribute("aria-label", "换刀次数");
  const toolRow = document.createElement("div");
  toolRow.className = "magazine-auto-row";
  toolRow.append(
    document.createTextNode("反复换刀 刀号:"),
    toolChecks,
    document.createTextNode("间隔(ms):"),
    interval,
    document.createTextNode("次数:"),
    repeats,
    button("开始", () => startMagazineToolChange(toolBoxes, interval.value, repeats.value, tool.input, toolStatus).catch(showErr)),
    button("停止", () => stopMagazineAuto("反复换刀自动测试"), "stop"),
  );
  const doorStatus = document.createElement("p");
  doorStatus.className = "hint";
  const toolStatus = document.createElement("p");
  toolStatus.className = "hint";
  auto.append(autoTitle, doorRow, doorStatus, toolRow, toolStatus);
  wrap.append(row, cmds, auto);
  return wrap;
}

let magazineAutoStop = null;

function stopMagazineAuto(label) {
  if (magazineAutoStop) {
    magazineAutoStop.requested = true;
  }
  appendLog(`${label}: 已请求停止`, "warning");
}

async function startMagazineDoor(rounds, status) {
  if (!beginSpecial("刀库门自动测试")) {
    return;
  }
  const stop = { requested: false };
  magazineAutoStop = stop;
  status.textContent = "刀库门自动测试运行中";
  try {
    const report = await runMagazineDoorAuto({
      io: { ...suiteIo(), stop },
      rounds,
      log: (message) => {
        appendLog(message, message.includes("[ERROR]") ? "warning" : "info");
        status.textContent = message;
      },
    });
    status.textContent = report.detail;
    appendLog(report.detail, report.result === "OK" ? "info" : "warning");
    saveRecord({
      title: "刀库门自动测试",
      result: report.result === "OK" ? "ok" : report.result === "STOPPED" ? "stopped" : "ng",
      detail: report.detail,
    }).catch(() => {});
  } finally {
    magazineAutoStop = null;
    specialRun.name = "";
  }
}

async function startMagazineToolChange(boxes, intervalMs, count, toolInput, status) {
  const tools = boxes.filter((box) => box.checked).map((box) => Number(box.value));
  if (!tools.length) {
    notify("提示", "请至少勾选一把刀（T0–T5）");
    return;
  }
  if (!beginSpecial("反复换刀自动测试")) {
    return;
  }
  const stop = { requested: false };
  magazineAutoStop = stop;
  status.textContent = "反复换刀自动测试运行中";
  try {
    const report = await runMagazineToolChangeAuto({
      io: { ...suiteIo(), stop },
      toolNumbers: tools,
      intervalMs,
      count,
      onTool: (toolNo) => {
        toolInput.value = String(toolNo);
      },
      log: (message) => {
        appendLog(message);
        status.textContent = message;
      },
    });
    status.textContent = report.detail.split("\n")[0];
    appendLog(report.detail, report.result === "OK" ? "info" : "warning");
    saveRecord({
      title: "反复换刀自动测试",
      result: report.result === "OK" ? "ok" : report.result === "STOPPED" ? "stopped" : "ng",
      detail: report.detail,
    }).catch(() => {});
  } finally {
    magazineAutoStop = null;
    specialRun.name = "";
  }
}

let toolParamUi = null;
let toolParamStatusEl = null;
let toolParamStatusSeq = 0;

function toolParamNumber(params, param) {
  if (!params) {
    return "";
  }
  const value = params[param] ?? params[String(param)];
  return value == null ? "" : String(value).trim();
}

function xyzPreview(coords, start, empty) {
  if (coords?.[start] == null) {
    return empty;
  }
  return [0, 1, 2].map((offset) => Number(coords[start + offset]).toFixed(3)).join(", ");
}

async function refreshToolParamStatus() {
  const el = toolParamStatusEl;
  if (!el?.isConnected) {
    return;
  }
  const seq = ++toolParamStatusSeq;
  const host = currentHost();
  if (!host) {
    el.textContent = "请先填写小屏 IP。校准刀库按 IP 分开存放。";
    return;
  }
  try {
    const response = await fetch(`/api/store/snapshots?host=${encodeURIComponent(host)}&kind=tool_coords`, { headers: headers() });
    if (seq !== toolParamStatusSeq || el !== toolParamStatusEl || !el.isConnected) {
      return;
    }
    if (!response.ok) {
      el.textContent = `设备 ${host}：尚无校准刀库。先「从设备读取 ($T)」，再「保存到本地」。`;
      return;
    }
    const data = await response.json();
    const count = Object.keys(data.body || {}).length;
    el.textContent = `设备 ${host}：${data.saved_at || "未知时间"} 已存 ${count} 项校准刀库`;
  } catch {
    if (seq === toolParamStatusSeq && el === toolParamStatusEl && el.isConnected) {
      el.textContent = `设备 ${host}：暂时读不到已保存的校准刀库`;
    }
  }
}

function toolParamsPanel(noteText) {
  const wrap = document.createElement("div");
  wrap.className = "toolparams";
  const inputs = new Map();
  if (noteText) {
    wrap.appendChild(hintText(noteText));
  }
  const status = document.createElement("p");
  status.className = "hint";
  status.textContent = "正在查询这台设备的校准刀库…";
  toolParamStatusEl = status;
  const area = document.createElement("textarea");
  area.className = "toolparams-batch";
  area.placeholder = "发送 $T 后回填，例如：\n$210=-1.736\n$211=-31.561\n…\n$245=-40.000";

  function readEntries() {
    const out = {};
    for (const [param, input] of inputs) {
      const value = input.value.trim();
      if (value) {
        out[param] = value;
      }
    }
    return out;
  }

  function applyParams(params, { paste = false } = {}) {
    for (const [key, value] of Object.entries(params || {})) {
      const param = Number(key);
      const input = inputs.get(param);
      if (input && value != null && String(value).trim()) {
        input.value = String(value).trim();
      }
    }
    if (!paste) {
      return;
    }
    const lines = [];
    for (let param = 210; param <= 245; param += 1) {
      const value = toolParamNumber(params, param);
      if (value) {
        lines.push(`$${param}=${value}`);
      }
    }
    if (lines.length) {
      area.value = `${lines.join("\n")}\n`;
    }
  }

  function applyIncoming(incoming) {
    if (!wrap.isConnected) {
      return;
    }
    const picked = {};
    let magazine = false;
    for (const [key, value] of Object.entries(incoming || {})) {
      const param = Number(key);
      if ((param >= 200 && param <= 202) || (param >= 210 && param <= 245)) {
        picked[param] = value;
        magazine = magazine || param >= 210;
      }
    }
    if (!Object.keys(picked).length) {
      return;
    }
    applyParams(picked, { paste: false });
    if (!magazine) {
      return;
    }
    const known = {};
    for (const [num, value] of dollars) {
      if (num >= 210 && num <= 245) {
        known[num] = value;
      }
    }
    applyParams(known, { paste: true });
  }

  function sortedKeys(map) {
    return Object.keys(map).map(Number).filter((param) => Number.isInteger(param)).sort((a, b) => a - b);
  }

  async function sendAssignments(lines, logText) {
    if (!lines.length) {
      return;
    }
    await sendCommand(lines.join("\n"));
    if (logText) {
      appendLog(logText);
    }
  }

  async function sendOne(param) {
    const value = inputs.get(param)?.value.trim() || "";
    if (!value) {
      notify("提示", `$${param} 还没有数值`);
      return;
    }
    await sendCommand(`$${param}=${value}`);
    appendLog(`对刀参数: 已发送 $${param}=${value}`);
  }

  async function sendGroup(rows) {
    const lines = [];
    for (const row of rows) {
      const value = inputs.get(row.param)?.value.trim() || "";
      if (value) {
        lines.push(`$${row.param}=${value}`);
      }
    }
    if (!lines.length) {
      notify("提示", "本组没有可发送的数值");
      return;
    }
    await sendAssignments(lines, `对刀参数: 已发送本组 ${lines.length} 项（${lines[0].split("=")[0]} 起）`);
  }

  function applyComputed(coords, send) {
    const merged = mergedMagazineFloats(
      floatsFromAssignments(readEntries()),
      parseMagazineCoordBatch(area.value),
      coords,
    );
    area.value = formatMagazineCoordBatch(merged);
    const lines = [];
    for (let param = 210; param <= 245; param += 1) {
      if (coords[param] == null) {
        continue;
      }
      const value = Number(coords[param]).toFixed(3);
      const input = inputs.get(param);
      if (input) {
        input.value = value;
      }
      if (send) {
        lines.push(`$${param}=${value}`);
      }
    }
    return lines;
  }

  function coordsFromTool1() {
    return buildMagazineFromTool1(parseMagazineCoordBatch(area.value), floatsFromAssignments(readEntries()));
  }

  async function calcFromTool1(send) {
    const coords = coordsFromTool1();
    if (!coords) {
      notify("提示", "请先在粘贴框或下方输入框填写竖着 1 号刀 $210–$212 和/或横着 1 号刀 $228–$230（可先 $T 读取）。");
      return;
    }
    const vert1 = xyzPreview(coords, 210, "（无竖 1 号刀，本侧未换算）");
    const vert2 = xyzPreview(coords, 213, "—");
    const horiz1 = xyzPreview(coords, 228, "—");
    const horiz2 = xyzPreview(coords, 231, "—");
    if (send) {
      const preview = `将按 1 号刀换算并写回（共 ${Object.keys(coords).length} 条）。\n竖 T1: ${vert1}\n竖 T2: ${vert2}\n横 T1: ${horiz1}\n横 T2: ${horiz2}\n确定发送？`;
      if (!window.confirm(preview)) {
        return;
      }
    }
    const count = Object.keys(coords).length;
    const lines = applyComputed(coords, send);
    if (send) {
      await sendAssignments(lines, `对刀参数: 已按1号刀换算并发送 ${lines.length} 条刀库坐标 (竖T1=${vert1}; 横T1=${horiz1})`);
      return;
    }
    appendLog(`对刀参数: 已按1号刀换算 ${count} 条刀库坐标（仅填入） 竖T1=${vert1} 竖T2=${vert2}`);
    notify("已按1号刀换算其余", `已填入粘贴框与下方输入框，共 ${Object.keys(coords).length} 条（未发送）。\n竖 T1: ${vert1}\n竖 T2: ${vert2}\n请核对粘贴框；确认后点「按1号刀换算并发送」。`);
  }

  async function sendPaste() {
    const items = parseDollarLines(area.value, 210, 245);
    const keys = sortedKeys(items);
    if (!keys.length) {
      notify("提示", "未解析到有效的 $210–$245 行，请检查格式（如 $210=-1.736）。");
      return;
    }
    for (const param of keys) {
      const input = inputs.get(param);
      if (input) {
        input.value = items[param];
      }
    }
    await sendAssignments(
      keys.map((param) => `$${param}=${items[param]}`),
      `对刀参数: 已一键发送 ${keys.length} 条刀库坐标 ($${keys[0]}–$${keys[keys.length - 1]})`,
    );
  }

  function fillEntriesFromPaste() {
    const items = parseDollarLines(area.value, 210, 245);
    const keys = sortedKeys(items);
    if (!keys.length) {
      notify("提示", "未解析到有效的 $210–$245 行，请检查格式（如 $210=-1.736）。");
      return;
    }
    for (const param of keys) {
      const input = inputs.get(param);
      if (input) {
        input.value = items[param];
      }
    }
    appendLog(`对刀参数: 已从粘贴块填入 ${keys.length} 个刀库坐标输入框`);
  }

  function fillPasteFromEntries() {
    const lines = [];
    for (let param = 210; param <= 245; param += 1) {
      const value = inputs.get(param)?.value.trim() || "";
      if (value) {
        lines.push(`$${param}=${value}`);
      }
    }
    if (!lines.length) {
      notify("提示", "下方尚无 $210–$245 数值可生成。");
      return;
    }
    area.value = `${lines.join("\n")}\n`;
    appendLog(`对刀参数: 已从输入框生成 ${lines.length} 行刀库坐标`);
  }

  async function restoreFactory() {
    if (!window.confirm("将把参考机默认 $210–$245 整表写回设备，会覆盖当前已校准的 1 号刀坐标。\n确定继续？")) {
      return;
    }
    const items = parseDollarLines(DEFAULT_MAGAZINE_COORDS_BATCH, 210, 245);
    const keys = sortedKeys(items);
    if (!keys.length) {
      notify("提示", "内置默认刀库坐标为空，无法发送。");
      return;
    }
    area.value = DEFAULT_MAGAZINE_COORDS_BATCH;
    for (const param of keys) {
      const input = inputs.get(param);
      if (input) {
        input.value = items[param];
      }
    }
    await sendAssignments(
      keys.map((param) => `$${param}=${items[param]}`),
      `对刀参数: 已恢复出厂默认刀库坐标并发送 ${keys.length} 条 ($${keys[0]}–$${keys[keys.length - 1]})`,
    );
  }

  async function saveLocal() {
    const host = currentHost();
    if (!host) {
      notify("提示", "请先在顶部填写小屏 IP，再按设备保存刀库坐标。");
      return;
    }
    const params = readEntries();
    const keys = sortedKeys(params).filter((param) => (param >= 200 && param <= 202) || (param >= 210 && param <= 245));
    if (!keys.length) {
      notify("提示", "当前无可保存数值。请先「从设备读取 ($T)」或填写下方参数后再保存。");
      return;
    }
    const body = Object.fromEntries(keys.map((param) => [param, params[param]]));
    const data = await post("/api/store/snapshots", { host, kind: "tool_coords", body });
    appendLog(`对刀参数: 已保存设备 ${host} 的校准刀库 ${keys.length} 项 (${data.saved_at || ""})`);
    notify("已保存", `已把 ${keys.length} 项校准刀库存到设备 ${host}。\n时间：${data.saved_at || ""}`);
    refreshToolParamStatus();
  }

  async function restoreLocal() {
    const host = currentHost();
    if (!host) {
      notify("提示", "请先在顶部填写小屏 IP，再还原这台设备的刀库坐标。");
      return;
    }
    const response = await fetch(`/api/store/snapshots?host=${encodeURIComponent(host)}&kind=tool_coords`, { headers: headers() });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      notify("提示", `设备 ${host} 还没有校准刀库。\n请先「从设备读取 ($T)」再「保存到本地」。`);
      return;
    }
    const params = data.body || {};
    const keys = sortedKeys(params);
    if (!keys.length) {
      notify("提示", "快照是空的");
      return;
    }
    const when = data.saved_at || "未知时间";
    const preview = `将把设备 ${host} 的校准刀库（${when}，共 ${keys.length} 项）写回当前机器。\n范围：$${keys[0]}–$${keys[keys.length - 1]}\n用于刀库被恢复默认或清空之后复原。\n确定继续？`;
    if (!window.confirm(preview)) {
      return;
    }
    applyParams(params, { paste: true });
    await sendAssignments(
      keys.map((param) => `$${param}=${toolParamNumber(params, param)}`),
      `对刀参数: 已还原设备 ${host} 的校准刀库并发送 ${keys.length} 项 (${when}, $${keys[0]}–$${keys[keys.length - 1]})`,
    );
  }

  function addSection(title, rows) {
    const box = document.createElement("section");
    box.className = "toolparams-section";
    const heading = document.createElement("h3");
    heading.textContent = title;
    const table = document.createElement("div");
    table.className = "toolparam-table";
    const head = document.createElement("div");
    head.className = "toolparam-row toolparam-head";
    for (const text of ["参数", "说明", "数值", ""]) {
      const cell = document.createElement("span");
      cell.textContent = text;
      head.appendChild(cell);
    }
    table.appendChild(head);
    for (const row of rows) {
      const line = document.createElement("div");
      line.className = "toolparam-row";
      const name = document.createElement("span");
      name.className = "mono";
      name.textContent = `$${row.param}`;
      const label = document.createElement("span");
      label.textContent = row.label;
      const input = document.createElement("input");
      input.type = "text";
      input.value = row.value;
      input.setAttribute("aria-label", `$${row.param} ${row.label}`);
      inputs.set(row.param, input);
      line.append(name, label, input, button("发送", () => sendOne(row.param).catch(showErr)));
      table.appendChild(line);
    }
    const rowActions = document.createElement("div");
    rowActions.className = "actions";
    rowActions.appendChild(button("发送本组全部", () => sendGroup(rows).catch(showErr)));
    box.append(heading, table, rowActions);
    return box;
  }

  const top = document.createElement("div");
  top.className = "actions";
  top.append(
    button("从设备读取 ($T)", () => sendCommand("$T").catch(showErr)),
    button("保存到本地", () => saveLocal().catch(showErr)),
    button("一键还原本地备份", () => restoreLocal().catch(showErr)),
  );
  const batch = document.createElement("section");
  batch.className = "toolparams-section";
  const batchTitle = document.createElement("h3");
  batchTitle.textContent = "一键设置刀库坐标 ($210–$245)";
  const batchActions = document.createElement("div");
  batchActions.className = "toolparams-actions";
  batchActions.append(
    button("按1号刀换算其余", () => calcFromTool1(false).catch(showErr)),
    button("按1号刀换算并发送", () => calcFromTool1(true).catch(showErr)),
    button("一键发送粘贴框", () => sendPaste().catch(showErr)),
    button("仅填入下方输入框", fillEntriesFromPaste),
    button("从下方输入框生成", fillPasteFromEntries),
    button("恢复出厂默认坐标", () => restoreFactory().catch(showErr), "btn-danger"),
  );
  batch.append(
    batchTitle,
    hintText("粘贴框默认空；发送 $T 后会把设备回显的 $210–$245 回填到此框与下方输入框。「按1号刀换算其余」优先用本框里的竖 $210–$212、横 $228–$230，其次才读下方输入框。校准流程：先写好竖/横 1 号刀（或 $T 读回）→ 点「按1号刀换算其余」核对 →「按1号刀换算并发送」。勿点「恢复出厂默认坐标」除非要整表恢复参考机默认值。"),
    area,
    batchActions,
  );
  wrap.append(
    top,
    status,
    batch,
    addSection("基本参数 ($200–$202)", BASIC_TOOL_ROWS),
    addSection("刀库竖着 ($210–$227)", magazineRows(210, "竖着")),
    addSection("刀库横着 ($228–$245)", magazineRows(228, "横着")),
    hintText("数据来源：发送 $T 后固件回显的 $200–$202、$210–$245。读回后可点「按1号刀换算其余」核对，再点「按1号刀换算并发送」写回设备。「保存到本地」按当前小屏 IP 写入校准刀库；「一键还原本地备份」把这台设备的校准值写回（不同于出厂默认坐标）。"),
  );
  toolParamUi = { root: wrap, applyIncoming };
  const seeded = {};
  for (const [num, value] of dollars) {
    if ((num >= 200 && num <= 202) || (num >= 210 && num <= 245)) {
      seeded[num] = value;
    }
  }
  if (Object.keys(seeded).length) {
    applyParams(seeded, { paste: Object.keys(seeded).some((num) => Number(num) >= 210) });
  }
  queueMicrotask(() => refreshToolParamStatus());
  return wrap;
}

const RFID_FORM_FIELDS = [
  ["type", "T 刀类", "1"],
  ["coating", "C 涂层", "1"],
  ["angle", "A 角度", "90"],
  ["blade_diameter", "BD 刀刃直径", "3.175"],
  ["hilt_diameter", "HD 刀柄直径", "3.175"],
  ["shoulder_diameter", "SD 刀肩直径", "3.175"],
  ["pitch", "P 螺距", "0.5"],
  ["blade_length", "BL 刃长", "10"],
  ["shoulder_length", "SL 刀肩长", "20"],
  ["overall", "O 总长", "50"],
  ["flutes", "F 刃数", "3"],
  ["use_time", "U 使用时间", "6000"],
];

let rfidVerifyStop = null;

function rfidWritePanel(noteText) {
  const wrap = document.createElement("div");
  wrap.className = "rfid-write";
  const title = document.createElement("h3");
  title.textContent = "RFID 数据写入";
  if (noteText) {
    wrap.appendChild(hintText(noteText));
  }
  const checks = document.createElement("div");
  checks.className = "actions";
  checks.appendChild(document.createTextNode("写入刀号:"));
  const boxes = [];
  for (const n of [1, 2, 3, 4, 5]) {
    const label = document.createElement("label");
    label.className = "inline";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.value = String(n);
    box.checked = n === 1;
    boxes.push(box);
    label.append(box, document.createTextNode(`T${n}`));
    checks.appendChild(label);
  }
  const fields = document.createElement("div");
  fields.className = "rfid-fields";
  const inputs = new Map();
  for (const [key, labelText, value] of RFID_FORM_FIELDS) {
    const row = field(labelText, value);
    inputs.set(key, row.input);
    fields.appendChild(row.label);
  }
  const line = document.createElement("input");
  line.className = "rfid-line";
  line.placeholder = "可直接手动修改；点「从参数生成」才用上方参数覆盖";
  function selectedTools() {
    return boxes.filter((box) => box.checked).map((box) => Number(box.value));
  }
  function readProfile() {
    const profile = {};
    for (const [key, , fallback] of RFID_FORM_FIELDS) {
      profile[key] = inputs.get(key).value.trim() || fallback;
    }
    return profile;
  }
  function commandTemplate() {
    const text = line.value.trim();
    if (text) {
      return text;
    }
    const tools = selectedTools();
    return buildRfidWriteCommand(tools[0] || 1, readProfile());
  }
  function fillLineFromFields() {
    const tools = selectedTools();
    line.value = buildRfidWriteCommand(tools[0] || 1, readProfile());
  }
  fillLineFromFields();
  const rounds = document.createElement("input");
  rounds.type = "number";
  rounds.min = "1";
  rounds.value = "1";
  rounds.setAttribute("aria-label", "校验轮数");
  const reads = document.createElement("input");
  reads.type = "number";
  reads.min = "1";
  reads.value = "3";
  reads.setAttribute("aria-label", "每轮读");
  const status = document.createElement("p");
  status.className = "hint";
  status.textContent = "写入和校验使用当前指令行；改上方参数后要点「从参数生成」。";
  const actions = document.createElement("div");
  actions.className = "rfid-actions";
  actions.append(
    button("从参数生成", fillLineFromFields),
    button("RFID数据写入", () => writeRfid().catch(showErr)),
    document.createTextNode("校验轮数:"),
    rounds,
    document.createTextNode("每轮读:"),
    reads,
    button("写入读回校验", () => verifyRfid().catch(showErr)),
    button("停止校验", stopRfidVerify, "stop"),
    button("读刀参 $A", () => sendCommand("$A").catch(showErr)),
  );
  async function writeRfid() {
    if (specialRun.name) {
      notify("提示", `${specialRun.name}还在运行`);
      return;
    }
    const tools = selectedTools();
    if (!tools.length) {
      notify("提示", "请至少勾选一个刀号 T1–T5");
      return;
    }
    const template = commandTemplate();
    if (!line.value.trim()) {
      line.value = template;
    }
    const profile = readProfile();
    for (const toolNo of tools) {
      await sendCommand(`$200=${toolNo}`);
      await sendCommand(rfidWriteLineForTool(template, toolNo, profile));
    }
    appendLog(`RFID数据写入: ${tools.map((toolNo) => `T${toolNo}`).join(",")} ${template}`);
    status.textContent = `已写入 ${tools.map((toolNo) => `T${toolNo}`).join(",")}`;
  }
  function stopRfidVerify() {
    if (rfidVerifyStop) {
      rfidVerifyStop.requested = true;
    }
    appendLog("RFID写入读回校验: 已请求停止", "warning");
    status.textContent = "已请求停止校验";
  }
  async function verifyRfid() {
    const tools = selectedTools();
    if (!tools.length) {
      notify("提示", "请至少勾选一个刀号 T1–T5");
      return;
    }
    if (!beginSpecial("RFID写入读回校验")) {
      return;
    }
    const template = commandTemplate();
    if (!line.value.trim()) {
      line.value = template;
    }
    const parsed = parseRfidWriteCommand(template);
    const profile = { ...readProfile(), ...parsed.profile };
    const stop = { requested: false };
    rfidVerifyStop = stop;
    status.textContent = "写入读回校验运行中";
    appendLog(`RFID写入读回校验已启动（${tools.map((toolNo) => `T${toolNo}`).join(",")} 轮=${rounds.value || 1} 读=${reads.value || 3}）`);
    try {
      const report = await runRfidWriteVerify({
        io: { ...suiteIo(), stop },
        log: (message) => {
          appendLog(`RFID: ${message}`);
          status.textContent = message;
        },
        toolNumbers: tools,
        rounds: rounds.value,
        readsPerRound: reads.value,
        profile,
        writeCommand: template,
      });
      const level = report.result === "OK" ? "info" : "warning";
      appendLog(`RFID写入读回校验结束: ${report.result} ${report.detail || ""}`, level);
      status.textContent = `校验结束：${report.result}`;
      saveRecord({
        title: "RFID写入读回校验",
        result: report.result === "OK" ? "ok" : report.result === "STOPPED" ? "stopped" : "ng",
        detail: `${report.detail || ""} ${report.result}`,
        payload: { rows: report.rows || [] },
      }).catch(() => {});
    } finally {
      rfidVerifyStop = null;
      specialRun.name = "";
    }
  }
  wrap.append(
    title,
    checks,
    fields,
    hintText("当前指令行:"),
    line,
    actions,
    status,
  );
  return wrap;
}

function prodCoolingPanel() {
  const wrap = document.createElement("div");
  wrap.className = "prod-cooling";
  wrap.appendChild(hintText("空转预热可直接下发主轴转速；粗/精加工 Gcode 生成仍用桌面。散热风扇另见下方开关。"));
  const idle = document.createElement("div");
  idle.className = "btn-grid";
  for (const [label, speed] of [["2000转空转", 2000], ["10000转空转", 10000], ["48000转速空转", 48000]]) {
    idle.appendChild(button(label, () => sendCommand(`M03 S${speed}`).catch(showErr)));
  }
  idle.appendChild(button("停止转动", () => sendCommand("M05").catch(showErr), "stop"));
  const zero = document.createElement("div");
  zero.className = "btn-grid";
  for (const axis of ["X", "Y", "Z"]) {
    zero.appendChild(button(`设置工件坐标${axis}零点`, () => sendCommand(`G10 L20 P1 ${axis}0`).catch(showErr)));
  }
  const fan = document.createElement("div");
  fan.className = "btn-grid";
  fan.append(
    button("风扇开", () => sendCommand("M108.100").catch(showErr)),
    button("风扇关", () => sendCommand("M110").catch(showErr)),
  );
  wrap.append(
    heading("空转"),
    idle,
    heading("工件零点"),
    zero,
    heading("主轴风扇"),
    fan,
  );
  return wrap;
}

function gcodeBox() {
  const wrap = document.createElement("div");
  const area = document.createElement("textarea");
  area.placeholder = "一行一条 G 代码";
  const row = document.createElement("div");
  row.className = "row";
  row.appendChild(button("发送", () => sendCommand(area.value).catch(showErr)));
  wrap.append(area, row);
  return wrap;
}

function paramsPanel() {
  const wrap = document.createElement("div");
  wrap.className = "params-panel";
  const bar = document.createElement("div");
  bar.className = "params-bar";
  const writeRow = document.createElement("div");
  writeRow.className = "row params-write";
  const num = field("参数号", "27");
  const value = field("数值", "");
  writeRow.append(num.label, value.label);
  writeRow.appendChild(button("写入", () => writeParam(num.input.value, value.input.value).catch(showErr)));
  const tools = document.createElement("div");
  tools.className = "params-tools";
  tools.appendChild(button("保存当前参数", () => saveSnapshot("params", dollarObject()).then(() => appendLog("机器参数已写入 MySQL")).catch(showErr), "btn-secondary"));
  const check = document.createElement("label");
  check.className = "params-check";
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = overseasCheck;
  box.addEventListener("change", () => {
    overseasCheck = box.checked;
    refreshParams();
    if (overseasCheck) {
      runOverseasCheck();
    }
  });
  check.append(box, document.createTextNode("核对海外重点参数"));
  tools.append(check, button("一键恢复海外参数", () => restoreOverseas().catch(showErr)));
  bar.append(writeRow, tools);
  const scroller = document.createElement("div");
  scroller.className = "table-scroll params-scroll";
  const table = document.createElement("table");
  table.id = "param-table";
  scroller.appendChild(table);
  wrap.append(bar, note("红字是海外重点参数。恢复时只下发和产测初始化不同的项；$27 变化会同步刀库和对刀仪 X/Y。"), scroller);
  return wrap;
}

async function writeParam(rawNum, rawValue) {
  const num = Number(rawNum);
  const value = String(rawValue || "").trim();
  if (!Number.isInteger(num) || !value) {
    appendLog("请填写参数号和数值", "warning");
    return;
  }
  const values = dollarObject();
  const commands = [`$${num}=${value}`];
  if (num === 27) {
    const shifted = shiftMagazineXy(values, values[27] || "", value);
    const message = pullbackNote(values[27] || "", value, shifted.updates, shifted.missing);
    if (message && !window.confirm(`${message}\n确定写入？`)) {
      return;
    }
    for (const [param, next] of shifted.updates) {
      commands.push(`$${param}=${next}`);
    }
  }
  await sendCommand(commands.join("\n"));
  appendLog(`机器参数写入: ${commands.join("，")}`);
}

function scheduleOverseasCheck() {
  window.clearTimeout(checkTimer);
  checkTimer = window.setTimeout(() => {
    if (!overseasCheck || checkShownForBurst) {
      return;
    }
    checkShownForBurst = true;
    runOverseasCheck();
  }, 900);
}

function runOverseasCheck() {
  const values = dollarObject();
  const read = OVERSEAS.filter((row) => values[row.num]);
  if (!read.length) {
    notify("海外重点参数", "已开启海外重点参数核对：请先查询机器参数，查完后提示核对结果");
    return;
  }
  const diffs = diffOverseas(values);
  if (!diffs.length) {
    notify("海外参数正常", `${OVERSEAS.length} 项重点参数均与产测初始化一致。`);
    appendLog(`海外重点参数核对：${OVERSEAS.length} 项一致`);
    saveRecord({
      title: "海外重点参数核对",
      page: "machine",
      result: "ok",
      detail: `${OVERSEAS.length} 项重点参数均与产测初始化一致`,
      payload: { diffs: [] },
    }).catch(() => {});
    return;
  }
  const lines = diffs.map((row) => `$${row.num}  当前 ${row.actual}  产测 ${row.prod}  ${row.summary}`).join("\n");
  notify("海外重点参数不一致", `以下 ${diffs.length} 项与产测初始化不同：\n\n${lines}`);
  appendLog(`海外重点参数核对：不一致 ${diffs.length} 项`, "warning");
  saveRecord({
    title: "海外重点参数核对",
    page: "machine",
    result: "ng",
    detail: lines,
    payload: { diffs },
  }).catch(() => {});
}

async function restoreOverseas() {
  const values = dollarObject();
  const pending = restorePending(values);
  if (!pending.length) {
    notify("海外参数已一致", "海外重点参数均与产测初始化一致，无需再发送。");
    appendLog("一键恢复海外参数: 当前已与产测初始化一致，未发送");
    return;
  }
  const new27 = pending.find(([num]) => num === 27)?.[1] || "";
  const old27 = values[27] || "";
  const shifted = new27 ? shiftMagazineXy(values, old27, new27) : { updates: [], missing: [] };
  const lines = pending.map(([num, val]) => `$${num}=${val}`).join("\n");
  const extra = new27 ? pullbackNote(old27, new27, shifted.updates, shifted.missing) : "";
  const skipped = OVERSEAS.length - pending.length;
  const skipNote = skipped ? `\n其余 ${skipped} 项已一致，不再发送。` : "";
  if (!window.confirm(`以下参数与当前值不同，将写回产测初始化：\n\n${lines}\n\n${extra}${skipNote}\n会覆盖机台当前值。确定继续？`)) {
    return;
  }
  const commands = [
    ...pending.map(([num, val]) => `$${num}=${val}`),
    ...shifted.updates.map(([num, val]) => `$${num}=${val}`),
    "$$",
  ];
  checkShownForBurst = false;
  await sendCommand(commands.join("\n"));
  appendLog(`一键恢复海外参数: 已发送 ${pending.length} 项重点参数，刀库 X/Y ${shifted.updates.length} 项`);
}

function refreshParams() {
  const table = document.querySelector("#param-table");
  if (!table) {
    return;
  }
  const diffs = new Set(overseasCheck ? diffOverseas(dollarObject()).map((row) => row.num) : []);
  table.replaceChildren();
  const head = document.createElement("tr");
  for (const name of ["参数", "说明", "当前值", "产测初始化"]) {
    const cell = document.createElement("th");
    cell.textContent = name;
    head.appendChild(cell);
  }
  table.appendChild(head);
  const nums = new Set([...OVERSEAS.map((row) => row.num), ...dollars.keys()]);
  for (const num of [...nums].sort((a, b) => a - b)) {
    const spec = OVERSEAS.find((row) => row.num === num);
    const row = document.createElement("tr");
    if (spec) {
      row.classList.add("overseas");
    }
    if (diffs.has(num)) {
      row.classList.add("diff");
    }
    for (const value of [`$${num}`, spec?.summary || "", dollars.get(num) || "—", spec?.prod || ""]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    }
    table.appendChild(row);
  }
}

function rateStrip() {
  const strip = document.createElement("div");
  strip.className = "machine-rates";
  const nodes = [];
  for (const [label, key] of [["进给倍率", "feedPct"], ["主轴倍率", "spindlePct"], ["实际进给", "feedActual"], ["主轴速度", "spindleActual"]]) {
    const cell = document.createElement("div");
    const name = document.createElement("span");
    name.textContent = label;
    const value = document.createElement("strong");
    value.dataset.rate = key;
    value.textContent = "—";
    cell.append(name, value);
    strip.appendChild(cell);
    nodes.push(value);
  }
  return { strip, nodes };
}

function paintRates(nodes, rate) {
  const values = {
    feedPct: rate?.feedPct || "—",
    spindlePct: rate?.spindlePct || "—",
    feedActual: rate?.feedActual || "—",
    spindleActual: rate?.spindleActual || "—",
  };
  for (const node of nodes) {
    node.textContent = values[node.dataset.rate] || "—";
  }
}

function scrollTable(headers, id) {
  const scroller = document.createElement("div");
  scroller.className = "table-scroll";
  const table = emptyTable(headers, id);
  scroller.appendChild(table);
  return { scroller, table };
}

function machineInfoPanel() {
  const wrap = document.createElement("div");
  wrap.className = "machine-info";
  const rates = rateStrip();
  const status = scrollTable(["字段", "含义", "当前值"], "status-fields");
  const statusHost = document.createElement("div");
  statusHost.className = "machine-pane status";
  statusHost.append(heading("状态行字段"), status.scroller);
  const msRaw = document.createElement("p");
  msRaw.className = "hint";
  msRaw.textContent = "原始 MS: —";
  const msNote = document.createElement("p");
  msNote.className = "hint";
  const ms = scrollTable(["位", "名称", "值", "含义"], "ms-bits");
  const msHost = document.createElement("div");
  msHost.className = "machine-pane ms";
  msHost.append(heading("机器状态位 (MS)"), msRaw, ms.scroller, msNote);
  const plNote = document.createElement("p");
  plNote.className = "hint";
  plNote.textContent = "字段：[统计时长, 发送, 丢失, 丢包率]。点「丢包率 $PL」后填表。";
  const pl = scrollTable(["索引", "名称", "统计时长", "发送", "丢失", "丢包率"], "pl-rows");
  const plHost = document.createElement("div");
  plHost.className = "machine-pane pl";
  plHost.append(heading("子模块通信丢包率 ($PL)"), pl.scroller, plNote);
  const grid = document.createElement("div");
  grid.className = "machine-grid";
  grid.append(statusHost, msHost, plHost);
  const actions = document.createElement("div");
  actions.className = "actions";
  const infoBtn = button("获取机器信息 ?", () => readMachineInfo(infoBtn, {
    rates: rates.nodes,
    statusTable: status.table,
    msTable: ms.table,
    msRaw,
    msNote,
  }).catch(showErr));
  const plBtn = button("丢包率 $PL", () => readPacketLoss(plBtn, pl.table, plNote).catch(showErr));
  const clearBtn = button("清空结果", () => {
    paintRates(rates.nodes, null);
    fillSimpleTable(status.table, ["字段", "含义", "当前值"], []);
    msRaw.textContent = "原始 MS: —";
    msNote.textContent = "";
    fillSimpleTable(ms.table, ["位", "名称", "值", "含义"], []);
    fillSimpleTable(pl.table, ["索引", "名称", "统计时长", "发送", "丢失", "丢包率"], []);
    plNote.textContent = "字段：[统计时长, 发送, 丢失, 丢包率]。点「丢包率 $PL」后填表。";
  }, "btn-secondary");
  const versionBtn = button("版本 $V", () => {
    waitingVersion = true;
    for (const key of Object.keys(versionParts)) {
      delete versionParts[key];
    }
    appendLog("开始读取固件版本，等待返回");
    sendCommand("$V").catch(showErr);
  });
  actions.append(infoBtn, plBtn, versionBtn, clearBtn);
  wrap.append(actions, rates.strip, grid);
  return wrap;
}

function emptyTable(headers, id) {
  const table = document.createElement("table");
  if (id) {
    table.id = id;
  }
  fillSimpleTable(table, headers, []);
  return table;
}

function fillSimpleTable(table, headers, rows) {
  table.replaceChildren();
  const head = document.createElement("tr");
  for (const name of headers) {
    const cell = document.createElement("th");
    cell.textContent = name;
    head.appendChild(cell);
  }
  table.appendChild(head);
  if (!rows.length) {
    const empty = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = headers.length;
    cell.textContent = "—";
    empty.appendChild(cell);
    table.appendChild(empty);
    return;
  }
  for (const row of rows) {
    const tr = document.createElement("tr");
    for (const value of row) {
      const cell = document.createElement("td");
      cell.textContent = value;
      tr.appendChild(cell);
    }
    table.appendChild(tr);
  }
}

async function readMachineInfo(buttonNode, views) {
  buttonNode.disabled = true;
  try {
    const text = await collectSpecial("?", (chunk) => /MS:\d|MPos:|\|M:|\|S:|Alarm/i.test(chunk), 2500);
    const parsed = parseStatusFields(text);
    if (!parsed.fields.length) {
      appendLog("未收到状态行", "warning");
      return;
    }
    paintRates(views.rates, parsed.rate);
    fillSimpleTable(
      views.statusTable,
      ["字段", "含义", "当前值"],
      parsed.fields.filter((row) => row.key !== "MS").map((row) => [row.key, row.label, row.value]),
    );
    const ms = decodeMsBits(parsed.ms);
    views.msRaw.textContent = `原始 MS: ${parsed.ms || "—"}`;
    views.msNote.textContent = ms.note || "";
    fillSimpleTable(
      views.msTable,
      ["位", "名称", "值", "含义"],
      ms.rows.map((row) => [String(row.bit), row.name, String(row.value), row.meaning]),
    );
    appendLog(`机器信息已更新：${parsed.fields.length} 个字段，MS ${ms.rows.length} 位`);
  } finally {
    buttonNode.disabled = false;
  }
}

async function readPacketLoss(buttonNode, plTable, plNote) {
  buttonNode.disabled = true;
  try {
    // 固件先输出外层 "["，必须等完整 [t,s,l,p] 行收齐再填表
    const text = await collectSpecial("$PL", isPacketLossComplete, 8000);
    const rows = parsePacketLoss(text);
    fillSimpleTable(
      plTable,
      ["索引", "名称", "统计时长", "发送", "丢失", "丢包率"],
      rows.map((row) => [String(row.index), row.name, String(row.lossTime), String(row.send), String(row.loss), row.percent]),
    );
    plNote.textContent = packetLossNote(rows);
    appendLog(rows.length ? `丢包率已更新：${rows.length} 路` : "未解析到 $PL 数据行", rows.length ? undefined : "warning");
  } finally {
    buttonNode.disabled = false;
  }
}

function firmwarePanel() {
  const wrap = document.createElement("div");
  const list = document.createElement("div");
  list.className = "version-list";
  list.id = "firmware-list";
  for (const [title, fw, hw] of MCU_ROWS) {
    const line = document.createElement("p");
    line.dataset.fw = fw;
    line.dataset.hw = hw;
    list.appendChild(line);
  }
  const hw = document.createElement("p");
  hw.id = "screen-hw";
  const sn = document.createElement("p");
  sn.id = "screen-sn";
  list.append(hw, sn);
  const actions = document.createElement("div");
  actions.className = "actions version-actions";
  actions.append(
    button("获取固件版本", () => {
      waitingVersion = true;
      for (const key of Object.keys(versionParts)) {
        delete versionParts[key];
      }
      paintFirmware();
      appendLog("开始读取固件版本，等待返回");
      sendCommand("$V").catch(showErr);
    }),
    button("获取sn和小屏固件版本", () => {
      waitingSn = true;
      appendLog("开始读取小屏硬件版本和 SN");
      sendCommand("REQUEST_SN_HWVERSION").catch(showErr);
    }),
  );
  wrap.append(list, actions);
  paintFirmware(wrap);
  return wrap;
}

function paintFirmware(root = document) {
  const list = root.querySelector ? root : document;
  for (const line of list.querySelectorAll("[data-fw]")) {
    const title = MCU_ROWS.find((row) => row[1] === line.dataset.fw)?.[0] || "";
    line.textContent = mcuLine(title, versionParts[line.dataset.fw], versionParts[line.dataset.hw]);
  }
  const hw = list.querySelector("#screen-hw");
  const sn = list.querySelector("#screen-sn");
  if (hw) {
    hw.textContent = `小屏硬件版本：${screenHw || "未读取"}`;
  }
  if (sn) {
    sn.textContent = `SN：${screenSn || "未读取"}`;
  }
}

function toolSettingPanel(text) {
  const wrap = document.createElement("div");
  wrap.appendChild(note(text));
  const row = document.createElement("div");
  row.className = "row";
  const select = document.createElement("select");
  for (const name of ["T0", "T1", "T2", "T3", "T4", "T5"]) {
    const option = document.createElement("option");
    option.value = name;
    option.textContent = name;
    select.appendChild(option);
  }
  select.value = "T1";
  row.append(
    button("读取刀库信息", () => sendCommand("$T").catch(showErr)),
    select,
    button("设置刀号", () => sendCommand(`$200=${select.value.slice(1)}`).catch(showErr)),
    button("松刀", () => sendCommand("M234").catch(showErr)),
    button("紧刀", () => sendCommand("M233").catch(showErr)),
    button("保存刀库坐标", () => saveToolCoords().catch(showErr)),
    button("恢复刀库坐标", () => restoreToolCoords().catch(showErr)),
  );
  const grid = document.createElement("div");
  grid.className = "tool-grid";
  addToolRow(grid, "tool_setting");
  for (let slot = 1; slot <= 5; slot += 1) {
    addToolRow(grid, `T${slot}`, slot);
  }
  wrap.append(row, grid);
  paintToolLabels();
  return wrap;
}

function addToolRow(grid, key, slot) {
  const label = document.createElement("span");
  toolLabels.set(key, label);
  grid.append(label);
  grid.appendChild(button("重置零位", () => resetTool(key, slot)));
  grid.appendChild(button("回零", () => goToolZero(key)));
}

function paintToolLabels() {
  for (const [key, label] of toolLabels) {
    label.textContent = formatToolCoord(key, toolPositions[key]);
  }
}

function syncToolCoords() {
  const mapping = {};
  for (const [num, value] of dollars) {
    if (num >= 210 && num <= 245) {
      mapping[num] = value;
    }
  }
  const next = applyToolSettingCoords(mapping, orientation);
  if (Object.keys(next).length) {
    Object.assign(toolPositions, next);
    paintToolLabels();
  }
}

function resetTool(key, slot) {
  if (!lastMpos) {
    appendLog("还没有机械坐标，请先连接并等待状态", "warning");
    return;
  }
  const params = key === "tool_setting" ? toolSetterWriteParams(orientation) : toolSlotWriteParams(orientation, slot);
  const values = [lastMpos.x, lastMpos.y, lastMpos.z];
  toolPositions[key] = { x: values[0], y: values[1], z: values[2] };
  paintToolLabels();
  sendCommand(params.map((name, index) => `${name}=${values[index]}`).join("\n")).catch(showErr);
}

function goToolZero(key) {
  const pos = toolPositions[key];
  if (!pos) {
    appendLog("请先点击读取刀库信息获取坐标", "warning");
    return;
  }
  const commands = toolSettingGoZeroCommands(pos.x, pos.y, pos.z, key);
  appendLog(`对刀设置: 先抬 Z 到机械零位，再 XY，再降 Z 到 ${key}`);
  sendCommand(commands.join("\n")).catch(showErr);
}

function feedPanel(text) {
  const wrap = document.createElement("div");
  const distance = field("距离 mm", "100", 72);
  const feed = field("进给", "300", 80);
  const cycles = field("次数", "1", 56);
  cycles.input.setAttribute("aria-label", "来回次数");
  const status = document.createElement("p");
  status.className = "note";
  status.textContent = feedRunning ? "进给倍率自动测试运行中" : text;
  const row = document.createElement("div");
  row.className = "row";
  row.append(distance.label, feed.label, cycles.label);
  row.appendChild(button("开始", () => startFeedAuto(distance.input.value, feed.input.value, cycles.input.value, status)));
  row.appendChild(button("停止", () => {
    feedStop.requested = true;
    appendLog("进给倍率自动测试: 已请求停止", "warning");
  }, "stop"));
  wrap.append(row, status);
  return wrap;
}

async function startFeedAuto(distance, feed, cycles, status) {
  if (suiteState.running || specialRun.name) {
    appendLog(suiteState.running ? "点检测试还在运行" : `${specialRun.name}还在运行`, "warning");
    return;
  }
  if (feedRunning) {
    appendLog("进给倍率自动测试已在运行中", "warning");
    return;
  }
  feedRunning = true;
  feedStop = { requested: false };
  status.textContent = "运行中";
  appendLog(`进给倍率自动测试: 已启动 距离=${distance} mm F=${feed} 次数=${cycles}`);
  try {
    const report = await runFeedOverrideAuto({
      distanceMm: Number(distance),
      feedMmMin: Number(feed),
      cycles: Number(cycles),
      stop: feedStop,
      send: sendText,
      query: queryMachine,
      log: (line) => {
        appendLog(`进给倍率: ${line}`);
        status.textContent = line;
      },
    });
    status.textContent = report.detail;
    const result = report.detail === "完成" ? "ok" : String(report.detail).startsWith("STOPPED") ? "stopped" : "ng";
    saveRecord({
      title: "进给倍率自动测试",
      result,
      detail: report.detail,
      payload: { direction: report.direction, checksOk: report.checksOk, checksFail: report.checksFail },
    }).catch(() => {});
  } catch (err) {
    status.textContent = err.message;
    appendLog(err.message, "warning");
  } finally {
    feedRunning = false;
  }
}

const SUITE_PREFS_KEY = "screen-web-checklist";

function loadSuitePrefs() {
  try {
    const saved = JSON.parse(localStorage.getItem(SUITE_PREFS_KEY) || "");
    return saved && typeof saved === "object" ? saved : {};
  } catch {
    return {};
  }
}

function saveSuitePrefs(prefs) {
  localStorage.setItem(SUITE_PREFS_KEY, JSON.stringify(prefs));
}

function suitePrefsFromUi() {
  const prefs = loadSuitePrefs();
  const selected = [];
  const params = { ...(prefs.params || {}) };
  for (const [name, row] of suiteRows) {
    if (row.enabled.checked) {
      selected.push(name);
    }
    params[name] = row.readParams();
  }
  return {
    failFast: suiteUi?.failFast?.checked !== false,
    rounds: Math.min(9999, Math.max(1, Number(suiteUi?.rounds?.value) || 1)),
    selected,
    params,
  };
}

function persistSuitePrefs() {
  if (!suiteUi?.root?.isConnected) {
    return;
  }
  saveSuitePrefs(suitePrefsFromUi());
}

function failedSuiteNames() {
  const latest = new Map();
  for (const row of suiteState.results) {
    latest.set(row.name, row.result);
  }
  return [...latest].filter(([, result]) => !resultIsPass(result)).map(([name]) => name);
}

function badgeLabel(text) {
  const value = String(text || "");
  if (!value || value === "—") {
    return "—";
  }
  if (value === "运行中") {
    return "运行中";
  }
  if (resultIsPass(value)) {
    return "通过";
  }
  if (value.toUpperCase().startsWith("SKIP")) {
    return "跳过";
  }
  if (value.includes("TIMEOUT")) {
    return "超时";
  }
  if (value.includes("STOPPED")) {
    return "停止";
  }
  return "失败";
}

function badgeClass(text) {
  const label = badgeLabel(text);
  if (label === "通过") {
    return "ok";
  }
  if (label === "运行中") {
    return "run";
  }
  if (label === "—" || label === "跳过") {
    return "skip";
  }
  return "bad";
}

function suiteLog(line, mirror = false) {
  const stamp = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  const shown = `${stamp}  ${line}`;
  suiteState.lines.push(shown);
  if (suiteState.lines.length > 2000) {
    suiteState.lines.shift();
  }
  paintSuite();
  if (mirror) {
    appendLog(`点检 ${line}`);
  }
}

function paintSuite() {
  const ui = suiteUi;
  if (!ui?.root) {
    return;
  }
  ui.hw.textContent = `小屏硬件版本：${screenHw || "未读取"}`;
  ui.sn.textContent = `SN：${screenSn || "未读取"}`;
  const selected = [...suiteRows].filter(([, row]) => row.enabled.checked);
  ui.count.textContent = `已选 ${selected.length}/${suiteRows.size} 项`;
  const rounds = Math.min(9999, Math.max(1, Number(ui.rounds.value) || 1));
  ui.estimate.textContent = selected.length
    ? `预估: 约 ${formatDurationCn(estimateTotalSec(selected.map(([name]) => name), rounds))}${rounds > 1 ? ` × ${rounds} 次` : ""}`
    : "预估: —";
  ui.progress.value = Math.round(suiteState.progress * 100);
  ui.progressText.textContent = suiteState.progressText;
  const elapsed = suiteState.running ? (Date.now() - suiteState.startedAt) / 1000 : suiteState.elapsedSec;
  const summary = summarizeResults(suiteState.results);
  const judged = summary.pass + summary.fail;
  ui.stats.textContent = `已执行 ${summary.total}　成功 ${summary.pass}　失败 ${summary.fail}　成功率 ${judged ? Math.round(summary.rate * 100) : 0}%　总耗时 ${elapsed.toFixed(1)}s`;
  for (const [name, row] of suiteRows) {
    const text = suiteState.badges[name] || "—";
    row.badge.textContent = badgeLabel(text);
    row.badge.className = `badge ${badgeClass(text)}`;
    row.setDisabled(suiteState.running);
  }
  const visibleGroup = [...suiteRows].filter(([, row]) => row.group && !row.root.hidden);
  const groupOn = visibleGroup.filter(([, row]) => row.enabled.checked).length;
  ui.groupTitle.textContent = `外设（${[...suiteRows].filter(([, row]) => row.group && row.enabled.checked).length}/${[...suiteRows].filter(([, row]) => row.group).length}）`;
  ui.groupCheck.checked = visibleGroup.length > 0 && groupOn === visibleGroup.length;
  ui.groupCheck.indeterminate = groupOn > 0 && groupOn < visibleGroup.length;
  ui.groupCheck.disabled = suiteState.running;
  const picked = selected.length > 0;
  if (suiteState.running) {
    ui.start.textContent = "运行中";
    ui.start.title = "测试进行中，可跳过当前项或停止";
    setIntent(ui.start, "busy");
    ui.start.disabled = true;
    setIntent(ui.skip, "warn");
    ui.skip.disabled = false;
    setIntent(ui.stop, "danger");
    ui.stop.disabled = false;
  } else {
    ui.start.textContent = "开始测试";
    ui.start.title = picked ? "按当前勾选开始串行测试" : "请先勾选至少一个测试项";
    setIntent(ui.start, picked ? "primary" : "quiet");
    ui.start.disabled = false;
    setIntent(ui.skip, "quiet");
    ui.skip.disabled = true;
    setIntent(ui.stop, "quiet");
    ui.stop.disabled = true;
  }
  ui.rerun.disabled = suiteState.running || failedSuiteNames().length === 0;
  ui.readSn.disabled = suiteState.running;
  if (ui.log.dataset.len !== String(suiteState.lines.length)) {
    ui.log.textContent = suiteState.lines.join("\n");
    ui.log.dataset.len = String(suiteState.lines.length);
    ui.log.scrollTop = ui.log.scrollHeight;
  }
}

function rememberSuiteSn(report) {
  if (!report?.hw && !report?.sn) {
    return;
  }
  if (report.hw) {
    screenHw = report.hw;
  }
  if (report.sn) {
    screenSn = report.sn;
    bindScreenSn(report.sn).catch(() => {});
  }
  saveSnapshot("firmware", { versions: { ...versionParts }, screenHw, screenSn }).catch(() => {});
  paintFirmware();
  paintSuite();
}

async function collectAfterSend(command, until, timeoutMs) {
  const mark = rxRecent.length;
  await sendCommand(command);
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if (suiteState.running && (suiteState.stop.requested || suiteState.stop.skip || suiteState.stop.itemAbort)) {
      break;
    }
    const chunk = rxRecent.slice(mark).join("\n");
    if (until(chunk)) {
      return chunk;
    }
    await sleep(40);
  }
  return rxRecent.slice(mark).join("\n");
}

function suiteIo() {
  return {
    async send(command) {
      if (command === "REQUEST_SN_HWVERSION") {
        return collectAfterSend(command, (text) => text.includes("REPORT_SN_HWVERSION"), 8000);
      }
      if (command === "$A") {
        return collectAfterSend(command, (text) => text.includes("toolData"), 10000);
      }
      await sendCommand(command);
      return "";
    },
    query() {
      return collectAfterSend("?", (text) => /MS:\d/.test(text) || /\|[MS]:/.test(text) || /MPos:/.test(text), 1200);
    },
    sleep(ms) {
      return sleep(ms);
    },
    mark: () => rxRecent.length,
    cachedStatus() {
      for (let index = rxRecent.length - 1; index >= 0; index -= 1) {
        if (/MS:\d/.test(rxRecent[index]) || /MPos:/.test(rxRecent[index])) {
          return rxRecent[index];
        }
      }
      return "";
    },
    cachedStatusSince(mark) {
      for (let index = rxRecent.length - 1; index >= mark; index -= 1) {
        if (/MS:\d/.test(rxRecent[index])) {
          return rxRecent[index];
        }
      }
      return "";
    },
    since(mark) {
      return rxRecent.slice(Math.max(0, mark)).join("\n");
    },
  };
}

function machineReady() {
  if (feedRunning) {
    notify("提示", "进给倍率自动测试还在运行");
    return false;
  }
  if (specialRun.name) {
    notify("提示", `${specialRun.name}还在运行`);
    return false;
  }
  if (!linkState.classList.contains("ok")) {
    notify("提示", "请先连接设备");
    return false;
  }
  return true;
}

function beginSpecial(name) {
  if (suiteState.running) {
    notify("提示", "点检测试还在运行");
    return false;
  }
  if (specialRun.name) {
    notify("提示", `${specialRun.name}还在运行`);
    return false;
  }
  if (feedRunning) {
    notify("提示", "进给倍率自动测试还在运行");
    return false;
  }
  if (!linkState.classList.contains("ok")) {
    notify("提示", "请先连接设备");
    return false;
  }
  specialRun.name = name;
  return true;
}

async function readSuiteSn() {
  if (suiteState.running) {
    notify("提示", "点检正在运行，请结束后再单独读取");
    return;
  }
  if (!machineReady()) {
    return;
  }
  suiteState.running = true;
  suiteState.stop = { requested: false, skip: false, itemAbort: false };
  paintSuite();
  suiteLog("开始读取 SN 和小屏硬件版本", true);
  try {
    const report = await runScreenSn({ io: suiteIo(), log: (line) => suiteLog(line) });
    rememberSuiteSn(report);
    suiteLog(report.result, true);
  } finally {
    suiteState.running = false;
    paintSuite();
  }
}

async function startSuite() {
  if (suiteState.running) {
    return;
  }
  if (!machineReady()) {
    return;
  }
  const names = [...suiteRows].filter(([, row]) => row.enabled.checked).map(([name]) => name);
  if (!names.length) {
    notify("提示", "请先勾选测试项");
    return;
  }
  const rounds = Math.min(9999, Math.max(1, Number(suiteUi?.rounds?.value) || 1));
  const failFast = suiteUi?.failFast?.checked !== false;
  suiteState.running = true;
  suiteState.stop = { requested: false, skip: false, itemAbort: false };
  suiteState.results = [];
  suiteState.badges = {};
  suiteState.progress = 0;
  suiteState.progressText = "运行中";
  suiteState.startedAt = Date.now();
  suiteState.elapsedSec = 0;
  window.clearInterval(suiteTick);
  suiteTick = window.setInterval(paintSuite, 1000);
  paintSuite();
  suiteLog(`开始点检：${names.length} 项 × ${rounds} 次，失败即停=${failFast ? "开" : "关"}`, true);
  try {
    await runSuite({
      names,
      rounds,
      failFast,
      stop: suiteState.stop,
      paramsFor: (name) => suiteRows.get(name)?.readParams() || {},
      io: suiteIo(),
      log: (line) => suiteLog(line),
      onStep(step) {
        if (step.phase === "start") {
          suiteState.badges[step.name] = "运行中";
          suiteState.progressText = `${step.index}/${step.total} ${step.name}`;
          suiteState.progress = (step.index - 1) / step.total;
        } else {
          suiteState.badges[step.name] = step.report.result;
          suiteState.results.push({ name: step.name, round: step.round, result: step.report.result });
          suiteState.progress = step.index / step.total;
          suiteState.progressText = `${step.index}/${step.total} ${step.name}`;
          rememberSuiteSn(step.report);
          appendLog(`点检 ${step.name}: ${step.report.result}`);
        }
        paintSuite();
      },
    });
  } catch (err) {
    suiteLog(err.message || "点检失败", true);
  } finally {
    suiteState.running = false;
    suiteState.elapsedSec = (Date.now() - suiteState.startedAt) / 1000;
    suiteState.progressText = "待命";
    window.clearInterval(suiteTick);
    paintSuite();
    const summary = summarizeResults(suiteState.results);
    saveRecord({
      title: "点检测试",
      result: summary.fail ? "ng" : summary.pass ? "ok" : "stopped",
      detail: `成功 ${summary.pass}，失败 ${summary.fail}，跳过 ${summary.skip}`,
      payload: { results: suiteState.results },
    }).catch(() => {});
  }
}

function downloadText(name, text) {
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

function suiteNumber(value, minimum, maximum) {
  const input = document.createElement("input");
  input.type = "number";
  input.className = "suite-num";
  input.min = String(minimum);
  input.max = String(maximum);
  input.step = "any";
  input.value = String(value);
  return input;
}

function suitePanel() {
  const view = checklistView();
  const prefs = loadSuitePrefs();
  const savedParams = prefs.params || {};
  const selected = new Set(prefs.selected || []);
  const rows = new Map();
  const wrap = document.createElement("div");
  wrap.className = "suite";
  const hw = document.createElement("p");
  hw.className = "hint";
  const sn = document.createElement("p");
  sn.className = "hint";
  const readSn = button("获取sn和小屏固件版本", () => {
    readSuiteSn().catch(showErr);
  });
  const bar = document.createElement("div");
  bar.className = "suite-bar";
  const count = document.createElement("span");
  count.className = "hint";
  const preset = document.createElement("select");
  preset.append(new Option("（场景预设）", ""));
  for (const item of view.presets) {
    const option = new Option(item.label, item.name);
    option.title = item.items.join("、");
    preset.append(option);
  }
  const failFast = document.createElement("input");
  failFast.type = "checkbox";
  failFast.checked = prefs.failFast !== false;
  const failLabel = document.createElement("label");
  failLabel.className = "suite-check";
  failLabel.append(failFast, document.createTextNode("失败即停"));
  const roundsLabel = document.createElement("label");
  roundsLabel.className = "suite-check";
  const rounds = suiteNumber(prefs.rounds || 1, 1, 9999);
  roundsLabel.append(document.createTextNode("次数"), rounds);
  const filter = document.createElement("input");
  filter.className = "suite-filter";
  filter.placeholder = "筛选名称";
  const estimate = document.createElement("span");
  estimate.className = "hint";
  const start = button("开始测试", () => {
    startSuite().catch(showErr);
  });
  start.dataset.suiteStart = "1";
  const skip = button("跳过当前", () => {
    if (suiteState.running) {
      suiteState.stop.skip = true;
      suiteLog("用户跳过当前项", true);
    }
  });
  const stop = button("停止", () => {
    if (suiteState.running) {
      suiteState.stop.requested = true;
      suiteLog("用户停止点检", true);
    }
  }, "stop");
  const rerun = button("重跑失败项", () => {
    const names = failedSuiteNames();
    if (!names.length || suiteState.running) {
      notify("提示", "上次运行没有未通过项");
      return;
    }
    const wanted = new Set(names);
    for (const [name, row] of rows) {
      row.enabled.checked = wanted.has(name);
    }
    suiteLog(`已勾选上次未通过的 ${names.length} 项`, true);
    persistSuitePrefs();
    paintSuite();
  });
  bar.append(
    button("全选", () => setVisibleChecks(true)),
    button("全不选", () => setVisibleChecks(false)),
    count,
    preset,
    rerun,
    failLabel,
    roundsLabel,
    filter,
    estimate,
    start,
    skip,
    stop,
  );
  const progress = document.createElement("progress");
  progress.max = 100;
  progress.value = 0;
  const progressText = document.createElement("p");
  progressText.className = "hint";
  const list = document.createElement("div");
  list.className = "suite-list";
  for (const spec of view.header) {
    list.append(suiteRow(spec, false));
  }
  const groupHead = document.createElement("div");
  groupHead.className = "suite-group-head";
  const groupCheck = document.createElement("input");
  groupCheck.type = "checkbox";
  const groupTitle = document.createElement("h3");
  groupTitle.textContent = "外设";
  groupHead.append(groupCheck, groupTitle);
  list.append(groupHead);
  for (const spec of view.groups[0].items) {
    list.append(suiteRow(spec, true));
  }
  const log = document.createElement("pre");
  log.className = "suite-log";
  const foot = document.createElement("div");
  foot.className = "suite-bar";
  const stats = document.createElement("span");
  stats.className = "hint";
  foot.append(
    stats,
    button("导出记录", () => {
      if (!suiteState.lines.length) {
        notify("提示", "还没有点检记录");
        return;
      }
      const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\..+$/, "").replace("T", "_");
      downloadText(`点检测试_${stamp}.txt`, suiteState.lines.join("\n"));
    }),
    button("清空记录", () => {
      suiteState.lines = [];
      paintSuite();
    }),
  );
  wrap.append(hw, sn, readSn, bar, progress, progressText, list, log, foot);
  suiteRows = rows;
  suiteUi = {
    root: wrap,
    hw,
    sn,
    readSn,
    count,
    failFast,
    rounds,
    estimate,
    start,
    skip,
    stop,
    rerun,
    progress,
    progressText,
    groupCheck,
    groupTitle,
    stats,
    log,
  };
  groupCheck.addEventListener("change", () => {
    if (suiteState.running) {
      return;
    }
    for (const [, row] of rows) {
      if (row.group && !row.root.hidden) {
        row.enabled.checked = groupCheck.checked;
      }
    }
    persistSuitePrefs();
    paintSuite();
  });
  preset.addEventListener("change", () => {
    if (suiteState.running || !preset.value) {
      return;
    }
    const found = checklistView().presets.find((item) => item.name === preset.value);
    const wanted = new Set(found?.items || []);
    for (const [name, row] of rows) {
      row.enabled.checked = wanted.has(name);
    }
    suiteLog(`已应用预设「${preset.value}」：勾选 ${wanted.size} 项`, true);
    preset.value = "";
    persistSuitePrefs();
    paintSuite();
  });
  failFast.addEventListener("change", persistSuitePrefs);
  rounds.addEventListener("change", () => {
    persistSuitePrefs();
    paintSuite();
  });
  filter.addEventListener("input", () => {
    const key = filter.value.trim().toLowerCase();
    for (const [, row] of rows) {
      const hay = `${row.spec.name} ${row.spec.tags.join(" ")} ${row.spec.tooltip}`.toLowerCase();
      row.root.hidden = Boolean(key) && !hay.includes(key);
    }
    paintSuite();
  });
  paintSuite();

  function setVisibleChecks(checked) {
    if (suiteState.running) {
      return;
    }
    for (const [, row] of rows) {
      if (!row.root.hidden) {
        row.enabled.checked = checked;
      }
    }
    persistSuitePrefs();
    paintSuite();
  }

  function suiteRow(spec, group) {
    const values = { ...defaultParams(spec), ...(savedParams[spec.name] || {}) };
    const root = document.createElement("div");
    root.className = "suite-item";
    const enabled = document.createElement("input");
    enabled.type = "checkbox";
    enabled.checked = selected.has(spec.name);
    const nameLabel = document.createElement("label");
    nameLabel.className = "suite-name";
    nameLabel.title = spec.tooltip;
    nameLabel.append(enabled, document.createTextNode(` ${spec.name}`));
    const params = document.createElement("div");
    params.className = "suite-params";
    const inputs = [];
    for (const one of spec.params) {
      const input = suiteNumber(values[one.key], one.minimum, one.maximum);
      const label = document.createElement("label");
      label.append(document.createTextNode(one.label), input);
      params.append(label);
      inputs.push(() => {
        values[one.key] = Math.min(one.maximum, Math.max(one.minimum, Number(input.value) || one.value));
      });
      input.addEventListener("change", () => {
        persistSuitePrefs();
      });
    }
    for (const one of spec.choices) {
      const select = document.createElement("select");
      for (const option of one.options) {
        select.append(new Option(option.title, option.id));
      }
      select.value = String(values[one.key] || one.value);
      const label = document.createElement("label");
      label.append(document.createTextNode(one.label), select);
      params.append(label);
      inputs.push(() => {
        values[one.key] = select.value;
      });
      select.addEventListener("change", persistSuitePrefs);
    }
    for (const one of spec.checks) {
      const picked = new Set((values[one.key] || []).map(Number));
      const boxes = [];
      for (const option of one.options) {
        const box = document.createElement("input");
        box.type = "checkbox";
        box.checked = picked.has(option.id);
        box.addEventListener("change", persistSuitePrefs);
        const label = document.createElement("label");
        label.className = "suite-check";
        label.append(box, document.createTextNode(option.title));
        params.append(label);
        boxes.push([option.id, box]);
      }
      inputs.push(() => {
        values[one.key] = boxes.filter(([, box]) => box.checked).map(([id]) => id);
      });
    }
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = "—";
    const detail = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = "说明";
    const text = document.createElement("p");
    text.textContent = `${spec.tooltip}。${spec.detail}`;
    detail.append(summary, text);
    root.append(nameLabel, badge, params, detail);
    enabled.addEventListener("change", () => {
      persistSuitePrefs();
      paintSuite();
    });
    const row = {
      spec,
      root,
      enabled,
      badge,
      group,
      readParams() {
        for (const read of inputs) {
          read();
        }
        return { ...values };
      },
      setDisabled(disabled) {
        enabled.disabled = disabled;
        for (const node of params.querySelectorAll("input, select")) {
          node.disabled = disabled;
        }
      },
    };
    rows.set(spec.name, row);
    return root;
  }

  return wrap;
}

function specialIo(stop) {
  const gate = stop || { requested: false, skip: false, itemAbort: false };
  return {
    stop: gate,
    async send(command) {
      if (command === "$T" || command === "$PL" || command === "$$") {
        const until = command === "$PL"
          ? isPacketLossComplete
          : (text) => /\$\d+\s*=/.test(text);
        return collectSpecial(command, until, 8000, gate);
      }
      await sendCommand(command);
      return "";
    },
    query() {
      return collectSpecial("?", (text) => /MS:\d|MPos:|\|M:|\|S:|PROBE:|Alarm/i.test(text), 1200, gate);
    },
    sleep: (ms) => sleep(ms),
    mark: () => rxRecent.length,
    since: (mark) => rxRecent.slice(mark).join("\n"),
  };
}

async function collectSpecial(command, until, timeoutMs, stop) {
  const mark = rxRecent.length;
  await sendCommand(command);
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if (stop?.requested || stop?.skip || stop?.itemAbort) {
      break;
    }
    const chunk = rxRecent.slice(mark).join("\n");
    if (until(chunk)) {
      return chunk;
    }
    await sleep(40);
  }
  return rxRecent.slice(mark).join("\n");
}

function specialLog(node, line) {
  const stamp = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  node.textContent += `${node.textContent ? "\n" : ""}${stamp}  ${line}`;
  node.scrollTop = node.scrollHeight;
  appendLog(line);
}

function homingPanel() {
  const wrap = document.createElement("div");
  wrap.className = "suite";
  const stop = { requested: false };
  const log = document.createElement("pre");
  log.className = "suite-log";
  const distances = { X: suiteNumber(5, 0, 500), Y: suiteNumber(5, 0, 500), Z: suiteNumber(5, 0, 500) };
  const feed = suiteNumber(1000, 50, 8000);
  const reverse = document.createElement("input");
  reverse.type = "checkbox";
  reverse.checked = true;
  const mode = document.createElement("select");
  mode.append(new Option("短距", "short"), new Option("最远行程", "far"));
  const sign = document.createElement("select");
  sign.append(new Option("负向(-)", "-"), new Option("正向(+)", "+"));
  const repeatMode = document.createElement("select");
  repeatMode.append(new Option("全轴反复($H)", "all"), new Option("分轴轮流", "axes"), new Option("分轴+全轴", "both"));
  const interval = suiteNumber(2000, 0, 60000);
  const count = suiteNumber(10, 1, 999);
  const travelRounds = suiteNumber(1, 1, 20);
  const axes = {};
  const prep = document.createElement("div");
  prep.className = "suite-bar";
  const reverseLabel = document.createElement("label");
  reverseLabel.className = "suite-check";
  reverseLabel.append(reverse, document.createTextNode("回零前反向移动"));
  prep.append(reverseLabel, mode, sign, document.createTextNode("X"), distances.X, document.createTextNode("Y"), distances.Y, document.createTextNode("Z"), distances.Z, document.createTextNode("F"), feed);
  const once = document.createElement("div");
  once.className = "suite-bar";
  for (const [label, axis] of [["X轴回零", "X"], ["Y轴回零", "Y"], ["Z轴回零", "Z"], ["A轴回零", "A"], ["全轴回零", "ALL"]]) {
    once.append(button(label, () => runSpecial("回零测试", (io) => runHomeOnce({
      io, axis, reverse: reverse.checked, mode: mode.value, sign: sign.value, feed: feed.value,
      distances: { X: distances.X.value, Y: distances.Y.value, Z: distances.Z.value },
      log: (line) => specialLog(log, line),
    }))));
  }
  const repeat = document.createElement("div");
  repeat.className = "suite-bar";
  repeat.append(repeatMode, document.createTextNode("间隔ms"), interval, document.createTextNode("次数"), count, button("开始反复", () => runSpecial("回零测试", (io) => runHomeRepeat({
    io, mode: repeatMode.value, count: count.value, intervalMs: interval.value,
    reverse: reverse.checked, sign: sign.value, feed: feed.value,
    distances: { X: distances.X.value, Y: distances.Y.value, Z: distances.Z.value },
    log: (line) => specialLog(log, line),
  }))), button("停止", () => { stop.requested = true; }, "stop"));
  const travel = document.createElement("div");
  travel.className = "suite-bar";
  for (const axis of ["X", "Y", "Z"]) {
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = true;
    axes[axis] = box;
    const label = document.createElement("label");
    label.className = "suite-check";
    label.append(box, document.createTextNode(axis));
    travel.append(label);
  }
  travel.append(document.createTextNode("次数"), travelRounds, button("开始摸底", () => runSpecial("回零测试", (io) => runTravelSurvey({
    io, rounds: travelRounds.value, axes: ["X", "Y", "Z"].filter((axis) => axes[axis].checked),
    log: (line) => specialLog(log, line),
  }))), button("停止", () => { stop.requested = true; }, "stop"));
  wrap.append(prep, once, repeat, travel, log);
  return wrap;

  function runSpecial(name, task) {
    if (!beginSpecial(name)) {
      return;
    }
    stop.requested = false;
    const io = specialIo(stop);
    task(io).then((report) => {
      specialLog(log, report?.detail || report?.result || "完成");
      saveRecord({ title: name, result: report?.result === "OK" ? "ok" : "ng", detail: report?.detail || "" }).catch(() => {});
    }).catch((err) => specialLog(log, err.message)).finally(() => {
      specialRun.name = "";
    });
  }
}

function toolChangePanel() {
  const wrap = document.createElement("div");
  wrap.className = "suite";
  const key = "screen-web-tool-scenarios";
  let verdicts = {};
  try {
    verdicts = JSON.parse(localStorage.getItem(key) || "{}");
  } catch {
    verdicts = {};
  }
  const summary = document.createElement("p");
  summary.className = "hint";
  const list = document.createElement("div");
  function save() {
    localStorage.setItem(key, JSON.stringify(verdicts));
    const counts = { 未测: 0, 通过: 0, 失败: 0, 跳过: 0 };
    for (const [, items] of TOOL_CATEGORIES) {
      for (const item of items) {
        counts[verdicts[item.id] || "未测"] += 1;
      }
    }
    summary.textContent = `通过 ${counts.通过}　失败 ${counts.失败}　跳过 ${counts.跳过}　未测 ${counts.未测}`;
  }
  for (const [title, items] of TOOL_CATEGORIES) {
    const head = document.createElement("h3");
    head.textContent = title;
    list.append(head);
    for (const item of items) {
      const card = document.createElement("article");
      card.className = "suite-item";
      const name = document.createElement("strong");
      name.textContent = `${item.id} ${item.title}`;
      const body = document.createElement("p");
      body.className = "hint";
      body.textContent = `前置：${item.setup}。操作：${item.action}。预期：${item.expect}${item.notes ? `。${item.notes}` : ""}`;
      const actions = document.createElement("div");
      actions.className = "suite-bar";
      for (const command of parseTriggerCommands(item.trigger)) {
        actions.append(button(triggerLabel(command), () => {
          if (!linkState.classList.contains("ok")) {
            notify("提示", "请先连接设备");
            return;
          }
          sendCommand(command).catch(showErr);
        }));
      }
      const select = document.createElement("select");
      for (const verdict of VERDICTS) {
        select.append(new Option(verdict, verdict));
      }
      select.value = verdicts[item.id] || "未测";
      select.addEventListener("change", () => {
        verdicts[item.id] = select.value;
        save();
      });
      actions.append(select);
      card.append(name, body, actions);
      list.append(card);
    }
  }
  const bar = document.createElement("div");
  bar.className = "suite-bar";
  bar.append(button("导出记录", () => {
    const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\..+$/, "").replace("T", "_");
    downloadText(`换刀专项_${stamp}.txt`, formatToolReport(verdicts));
  }));
  save();
  wrap.append(hintText("按前置条件摆好机床，点触发指令，对照预期后登记通过或失败。多数场景需要人工配合。"), summary, bar, list);
  return wrap;
}

function percentRange(from, to, step) {
  const values = [];
  for (let pct = from; pct <= to; pct += step) {
    values.push(pct);
  }
  return values;
}

function overridePanel(text) {
  const wrap = document.createElement("div");
  const queue = document.createElement("input");
  queue.type = "radio";
  queue.name = "override-channel";
  queue.checked = true;
  const realtime = document.createElement("input");
  realtime.type = "radio";
  realtime.name = "override-channel";
  const queueLabel = document.createElement("label");
  queueLabel.className = "suite-check";
  queueLabel.append(queue, document.createTextNode("队列"));
  const realtimeLabel = document.createElement("label");
  realtimeLabel.className = "suite-check";
  realtimeLabel.append(realtime, document.createTextNode("实时"));
  const channel = document.createElement("div");
  channel.className = "suite-bar";
  channel.append(document.createTextNode("发送"), queueLabel, realtimeLabel);
  wrap.append(channel, ...percentGrid(
    "进给倍率    队列 M200–M215 / 实时 0xC0–0xCF",
    percentRange(0, 150, 10),
    "feed",
    realtime,
  ), feedPanel(text || "1 次 = 去程 + 回程。每程从 10% 测到 150%，一段走不完就换向。会移动 X 轴。"), ...percentGrid(
    "主轴转速倍率    队列 M225–M232 / 实时 0xD0–0xD7",
    percentRange(50, 120, 10),
    "spindle",
    realtime,
  ));
  return wrap;
}

function percentGrid(title, percents, kind, realtime) {
  const head = document.createElement("p");
  head.className = "hint";
  head.textContent = title;
  const box = document.createElement("div");
  box.className = "pct-grid";
  for (const pct of percents) {
    const node = button(`${pct}%`, () => {
      sendCommand(overrideCommand(kind, pct, realtime.checked)).catch(showErr);
    });
    node.title = `队列 ${overrideCommand(kind, pct, false)}，实时 ${overrideCommand(kind, pct, true)}`;
    box.appendChild(node);
  }
  return [head, box];
}

function checkLabel(text, checked) {
  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = checked;
  const label = document.createElement("label");
  label.className = "suite-check";
  label.append(input, document.createTextNode(text));
  return { label, input };
}

function fourthAxisPanel() {
  const wrap = document.createElement("div");
  const stop = { requested: false };
  const step = suiteNumber(5, 0.1, 360);
  const feed = suiteNumber(20000, 1, 100000);
  const rounds = suiteNumber(100, 0, 100000);
  const dwell = suiteNumber(300, 0, 60000);
  const tolerance = suiteNumber(0.05, 0.001, 10);
  const xyStep = suiteNumber(5, 0, 200);
  const xyFeed = suiteNumber(2000, 1, 20000);
  const lost = checkLabel("检查丢步", true);
  const fail = checkLabel("丢步即停", false);
  const xy = checkLabel("同步XY往返", false);
  const status = document.createElement("p");
  status.className = "hint";
  const row = document.createElement("div");
  row.className = "suite-bar";
  row.append(
    document.createTextNode("步长°"), step,
    document.createTextNode("F"), feed,
    document.createTextNode("轮次"), rounds,
    document.createTextNode("保持ms"), dwell,
  );
  const row2 = document.createElement("div");
  row2.className = "suite-bar";
  row2.append(lost.label, fail.label, document.createTextNode("容差°"), tolerance);
  const row3 = document.createElement("div");
  row3.className = "suite-bar";
  row3.append(
    xy.label,
    document.createTextNode("ΔXY"), xyStep,
    document.createTextNode("Fxy"), xyFeed,
    button("开始", () => startAxis()),
    button("停止", () => { stop.requested = true; }, "stop"),
  );
  wrap.append(
    hintText("A 轴快速正反往返，到位后读 MPos.A。轮次 0 表示一直跑到停止。默认 100 轮，每步保持 300 ms。"),
    row, row2, row3, status,
  );
  return wrap;

  function startAxis() {
    if (!beginSpecial("第四轴快速往返")) {
      return;
    }
    stop.requested = false;
    status.textContent = "运行中";
    runFourthAxisAging({
      io: specialIo(stop),
      step: step.value,
      feed: feed.value,
      rounds: rounds.value,
      dwellMs: dwell.value,
      tolerance: tolerance.value,
      checkLost: lost.input.checked,
      failOnLost: fail.input.checked,
      xy: xy.input.checked,
      xyStep: xyStep.value,
      xyFeed: xyFeed.value,
      log: (line) => {
        appendLog(line);
        status.textContent = line;
      },
    }).then((report) => {
      status.textContent = report.detail || report.result;
      saveRecord({
        title: "第四轴快速往返",
        result: report.result === "OK" ? "ok" : "ng",
        detail: report.detail || "",
      }).catch(() => {});
    }).catch((err) => {
      status.textContent = err.message;
      appendLog(err.message, "warning");
    }).finally(() => {
      specialRun.name = "";
    });
  }
}

function viseAutoPanel() {
  const wrap = document.createElement("div");
  wrap.className = "auto-box";
  const stop = { requested: false };
  const interval = suiteNumber(3000, 50, 60000);
  const count = suiteNumber(0, 0, 100000);
  const status = document.createElement("p");
  status.className = "hint";
  const title = document.createElement("h3");
  title.textContent = "队列自动测试";
  const bar = document.createElement("div");
  bar.className = "suite-bar";
  bar.append(
    document.createTextNode("间隔ms"), interval,
    document.createTextNode("次数"), count,
    button("开始", () => startVise()),
    button("停止", () => { stop.requested = true; }, "stop"),
  );
  wrap.append(
    title,
    hintText("按 MS.VCS 发反向指令（松开 M241 / 夹紧 M242）。只有 0/1 等到位，其余状态按间隔开环发令。次数 0 表示一直跑到停止。"),
    bar,
    status,
  );
  return wrap;

  function startVise() {
    if (!beginSpecial("虎钳自动测试")) {
      return;
    }
    stop.requested = false;
    status.textContent = "运行中";
    const cycles = Number(count.value);
    appendLog(`虎钳自动测试: 已启动（${cycles > 0 ? `${cycles} 次` : "一直跑到停止"}，间隔 ${interval.value} ms）`);
    runViseQueueAuto({
      io: specialIo(stop),
      cycles,
      intervalMs: interval.value,
      log: (line) => {
        appendLog(line);
        status.textContent = line;
      },
    }).then((report) => {
      const text = `${report.result || "结束"} ${report.okRounds || 0} 轮`;
      status.textContent = text;
      saveRecord({
        title: "虎钳自动测试",
        result: report.result === "OK" ? "ok" : "ng",
        detail: text,
      }).catch(() => {});
    }).catch((err) => {
      status.textContent = err.message;
      appendLog(err.message, "warning");
    }).finally(() => {
      specialRun.name = "";
    });
  }
}

function zStressPanel() {
  const wrap = document.createElement("div");
  wrap.className = "suite";
  const stop = { requested: false };
  const checks = {};
  const length = suiteNumber(50, 1, 300);
  const width = suiteNumber(50, 1, 300);
  const l1Times = suiteNumber(50, 1, 2000);
  const l1Limit = suiteNumber(0.005, 0.001, 1);
  const l2Times = suiteNumber(10, 1, 50);
  const l3Times = suiteNumber(50, 1, 500);
  const l3Limit = suiteNumber(0.02, 0.001, 1);
  const tools = document.createElement("input");
  tools.value = "1,0";
  const rows = document.createElement("div");
  const log = document.createElement("pre");
  log.className = "suite-log";
  const bar = document.createElement("div");
  bar.className = "suite-bar";
  for (const [id, label] of [[1, "层1 Z重复性"], [2, "层2 整机分中"], [3, "层3 换刀复探"]]) {
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = true;
    checks[id] = box;
    const node = document.createElement("label");
    node.className = "suite-check";
    node.append(box, document.createTextNode(label));
    bar.append(node);
  }
  const params = document.createElement("div");
  params.className = "suite-bar";
  params.append(document.createTextNode("长度Y"), length, document.createTextNode("宽度X"), width, document.createTextNode("层1次数"), l1Times, document.createTextNode("极差"), l1Limit, document.createTextNode("层2次数"), l2Times, document.createTextNode("层3轮次"), l3Times, document.createTextNode("ΔZ"), l3Limit, document.createTextNode("刀号"), tools);
  const actions = document.createElement("div");
  actions.className = "suite-bar";
  actions.append(button("开始", () => startZ()), button("停止", () => { stop.requested = true; ioSendStop(); }, "stop"));
  wrap.append(hintText("层1 在当前位置反复快探+慢探，看 Z 极差。层2 按工件长宽做五面分中，用 Z 中位数写 G54。层3 换刀后先抬离刀库，再还刀下探针复探。探针应已在工件正上方。停止会发点动停止。"), bar, params, actions, rows, log);
  return wrap;

  function ioSendStop() {
    sendCommand("0x85").catch(() => {});
  }

  async function startZ() {
    if (!beginSpecial("分中Z压测")) {
      return;
    }
    stop.requested = false;
    rows.replaceChildren();
    try {
      const report = await runZStress({
        io: specialIo(stop),
        enabled: { 1: checks[1].checked, 2: checks[2].checked, 3: checks[3].checked },
        times: l1Times.value,
        limit: l1Limit.value,
        length: length.value,
        width: width.value,
        cycles: l3Times.value,
        tools: parseToolCycle(tools.value),
        log: (line) => specialLog(log, line),
        onSample: (sample) => appendZRow(`层1 第${sample.round}次 Z=${sample.z.toFixed(4)}`),
        onRow: (row) => appendZRow(`层3 第${row.round}轮 T${row.tool} ΔZ=${row.delta.toFixed(4)} ${row.verdict}`),
      });
      specialLog(log, report.detail || report.result);
      saveRecord({ title: "分中Z压测", result: report.result === "OK" ? "ok" : "ng", detail: report.detail || "" }).catch(() => {});
    } catch (err) {
      specialLog(log, err.message);
    } finally {
      specialRun.name = "";
    }
  }

  function appendZRow(text) {
    const line = document.createElement("p");
    line.className = "hint";
    line.textContent = text;
    rows.append(line);
  }
}

function regressionPanel() {
  const view = regressionView();
  const items = view.groups[0].items;
  const key = "screen-web-regression";
  let prefs = {};
  try {
    prefs = JSON.parse(localStorage.getItem(key) || "{}");
  } catch {
    prefs = {};
  }
  const selected = new Set(prefs.selected || []);
  const wrap = document.createElement("div");
  wrap.className = "suite";
  const stop = { requested: false, skip: false, itemAbort: false };
  const rows = new Map();
  const log = document.createElement("pre");
  log.className = "suite-log";
  const preset = document.createElement("select");
  preset.append(new Option("（场景预设）", ""));
  for (const item of view.presets) {
    preset.append(new Option(item.label, item.name));
  }
  const failFast = document.createElement("input");
  failFast.type = "checkbox";
  failFast.checked = prefs.failFast !== false;
  const rounds = suiteNumber(prefs.rounds || 1, 1, 99);
  const bar = document.createElement("div");
  bar.className = "suite-bar";
  const failLabel = document.createElement("label");
  failLabel.className = "suite-check";
  failLabel.append(failFast, document.createTextNode("失败即停"));
  bar.append(
    button("全选", () => setChecks(true)),
    button("全不选", () => setChecks(false)),
    preset,
    failLabel,
    document.createTextNode("次数"), rounds,
    button("开始测试", () => startRegression()),
    button("跳过当前", () => { stop.skip = true; }),
    button("停止", () => { stop.requested = true; }, "stop"),
  );
  const list = document.createElement("div");
  for (const spec of items) {
    const values = { ...defaultParams(spec), ...(prefs.params?.[spec.name] || {}) };
    const root = document.createElement("div");
    root.className = "suite-item";
    const enabled = document.createElement("input");
    enabled.type = "checkbox";
    enabled.checked = selected.has(spec.name);
    const name = document.createElement("label");
    name.className = "suite-name";
    name.title = spec.tooltip;
    name.append(enabled, document.createTextNode(` ${spec.name}`));
    const params = document.createElement("div");
    params.className = "suite-params";
    const readers = [];
    for (const one of spec.params) {
      const input = suiteNumber(values[one.key], one.minimum, one.maximum);
      const label = document.createElement("label");
      label.append(document.createTextNode(one.label), input);
      params.append(label);
      readers.push(() => {
        values[one.key] = Number(input.value);
      });
    }
    const detail = document.createElement("p");
    detail.className = "hint";
    detail.textContent = spec.detail;
    root.append(name, params, detail);
    list.append(root);
    rows.set(spec.name, {
      enabled,
      readParams() {
        for (const read of readers) {
          read();
        }
        return { ...values };
      },
    });
  }
  wrap.append(hintText("勾选原理回归项后串行执行。松刀后转主轴、换刀互锁和排渣都会动到机床。"), bar, list, log);
  preset.addEventListener("change", () => {
    const found = view.presets.find((item) => item.name === preset.value);
    if (!found) {
      return;
    }
    const wanted = new Set(found.items);
    for (const [name, row] of rows) {
      row.enabled.checked = wanted.has(name);
    }
    preset.value = "";
    persist();
  });
  return wrap;

  function setChecks(checked) {
    for (const [, row] of rows) {
      row.enabled.checked = checked;
    }
    persist();
  }

  function persist() {
    const params = {};
    const names = [];
    for (const [name, row] of rows) {
      if (row.enabled.checked) {
        names.push(name);
      }
      params[name] = row.readParams();
    }
    localStorage.setItem(key, JSON.stringify({ selected: names, params, failFast: failFast.checked, rounds: Number(rounds.value) || 1 }));
  }

  async function startRegression() {
    if (!beginSpecial("回归")) {
      return;
    }
    persist();
    stop.requested = false;
    stop.skip = false;
    const names = [...rows].filter(([, row]) => row.enabled.checked).map(([name]) => name);
    if (!names.length) {
      specialRun.name = "";
      notify("提示", "请先勾选测试项");
      return;
    }
    try {
      const outcome = await runSuite({
        names,
        rounds: rounds.value,
        failFast: failFast.checked,
        stop,
        paramsFor: (name) => rows.get(name).readParams(),
        io: specialIo(stop),
        log: (line) => specialLog(log, line),
        runItem: runRegressionItem,
        timeoutMsFor: (name) => (items.find((item) => item.name === name)?.timeoutSec || 600) * 1000,
      });
      saveRecord({
        title: "原理回归",
        result: outcome.summary.fail ? "ng" : outcome.summary.pass ? "ok" : "stopped",
        detail: `成功 ${outcome.summary.pass}，失败 ${outcome.summary.fail}，跳过 ${outcome.summary.skip}`,
        payload: { results: outcome.results },
      }).catch(() => {});
    } catch (err) {
      specialLog(log, err.message);
    } finally {
      specialRun.name = "";
    }
  }
}

function hintText(text) {
  const node = document.createElement("p");
  node.className = "hint";
  node.textContent = text;
  return node;
}

function heading(text) {
  const node = document.createElement("h3");
  node.textContent = text;
  return node;
}

function hint(text) {
  const node = document.createElement("p");
  node.className = "hint";
  node.textContent = text;
  return node;
}

function pushOtaPanel() {
  const wrap = document.createElement("div");
  wrap.className = "push-ota";
  const groupMessage = document.createElement("p");
  groupMessage.className = "hint";
  groupMessage.textContent = "正在查询服务器分组，请稍候…";
  const GROUPS_PER_PAGE = 8;
  const groups = [];
  let groupPage = 1;
  let groupFilter = "";
  let selectedGroup = "";
  const selectedLabel = document.createElement("p");
  selectedLabel.className = "status-line";
  selectedLabel.textContent = "当前分组：请选择分组";
  const groupList = document.createElement("div");
  groupList.className = "group-page";
  const pageLabel = document.createElement("span");
  pageLabel.className = "hint";
  pageLabel.textContent = "第 1 / 1 页";
  const versions = document.createElement("textarea");
  versions.className = "push-versions";
  versions.readOnly = true;
  versions.placeholder = "选择分组后显示软件、固件和配件版本";
  const sns = document.createElement("textarea");
  sns.className = "push-sns";
  sns.placeholder = "每行一个 SN，也可以用逗号或空格分隔";
  const message = document.createElement("textarea");
  message.className = "push-status";
  message.readOnly = true;
  let release = null;
  let checked = null;

  function visibleGroups() {
    const needle = groupFilter.trim().toLowerCase();
    if (!needle) {
      return groups;
    }
    return groups.filter((name) => name.toLowerCase().includes(needle));
  }

  function pageCount() {
    return Math.max(1, Math.ceil(visibleGroups().length / GROUPS_PER_PAGE));
  }

  function renderGroups() {
    const visible = visibleGroups();
    const total = pageCount();
    groupPage = Math.min(Math.max(groupPage, 1), total);
    const start = (groupPage - 1) * GROUPS_PER_PAGE;
    const busy = wrap.dataset.busy === "1";
    groupList.replaceChildren();
    for (const name of visible.slice(start, start + GROUPS_PER_PAGE)) {
      const item = button(name, () => chooseGroup(name));
      item.className = name === selectedGroup ? "picked" : "";
      item.disabled = busy;
      item.title = name;
      groupList.appendChild(item);
    }
    pageLabel.textContent = `第 ${groupPage} / ${total} 页，共 ${visible.length} 个`;
    prevButton.disabled = busy || groupPage <= 1;
    nextButton.disabled = busy || groupPage >= total;
    selectedLabel.textContent = "当前分组：" + (selectedGroup || "请选择分组");
  }

  function chooseGroup(name) {
    if (!name || name === selectedGroup || wrap.dataset.busy === "1") {
      return;
    }
    selectedGroup = name;
    renderGroups();
    loadRelease(false).catch(showErr);
  }

  function setBusy(busy) {
    wrap.dataset.busy = busy ? "1" : "";
    for (const node of wrap.querySelectorAll("button, textarea")) {
      if (node !== message && node !== versions && !node.classList.contains("page-nav") && node.parentElement !== groupList) {
        node.disabled = busy;
      }
    }
    sns.readOnly = busy;
    renderGroups();
  }

  async function loadGroups(force) {
    setBusy(true);
    groupMessage.textContent = "正在查询服务器分组，请稍候…";
    try {
      const data = await post("/api/ota-push", { op: "groups", force });
      groups.splice(0, groups.length, ...(data.groups || []));
      if (!groups.includes(selectedGroup)) {
        selectedGroup = "";
        release = null;
        versions.value = "";
      }
      const selectedIndex = groups.indexOf(selectedGroup);
      groupPage = selectedIndex >= 0 ? Math.floor(selectedIndex / GROUPS_PER_PAGE) + 1 : 1;
      groupMessage.textContent = data.message || `已加载 ${groups.length} 个分组`;
    } catch (err) {
      groupMessage.textContent = "分组查询失败：" + (err.message || "失败");
      throw err;
    } finally {
      setBusy(false);
    }
  }

  async function loadRelease(force) {
    const group = selectedGroup;
    release = null;
    checked = null;
    versions.value = "";
    if (!group) {
      return;
    }
    setBusy(true);
    message.value = "正在加载该分组的软件、固件与配件版本…";
    try {
      const data = await post("/api/ota-push", { op: "release", group, force });
      release = data;
      const lines = [];
      for (const section of data.sections || []) {
        lines.push(section.title);
        for (const row of section.rows || []) {
          lines.push(`${row.label}：${row.value}`);
        }
        lines.push("");
      }
      versions.value = lines.join("\n").trim();
      message.value = `分组版本加载成功：${data.group}`;
    } catch (err) {
      message.value = "分组版本加载失败：" + (err.message || "失败");
      throw err;
    } finally {
      setBusy(false);
    }
  }

  async function checkDevices() {
    if (!release) {
      return;
    }
    setBusy(true);
    checked = null;
    message.value = "正在核对发布内容及所有设备的任务状态…";
    try {
      const data = await post("/api/ota-push", {
        op: "check",
        group: release.group,
        revision: release.revision,
        sns: sns.value,
      });
      checked = data;
      const lines = [data.message];
      for (const thing of data.things || []) {
        lines.push(`${thing.thing_name}  ·  SN ${(thing.sns || []).join("、")}`);
      }
      message.value = lines.join("\n");
    } catch (err) {
      message.value = err.message || "设备检查失败";
      throw err;
    } finally {
      setBusy(false);
    }
  }

  async function pushOta() {
    if (!checked) {
      return;
    }
    const count = (checked.things || []).length;
    const agreed = window.confirm(`将所选发布版本推送至 ${count} 台设备。\n${checked.group}\n提交前将再次核对发布内容与设备任务状态。`);
    if (!agreed) {
      return;
    }
    setBusy(true);
    message.value = "正在复核并创建 OTA 任务，请稍候…";
    try {
      const data = await post("/api/ota-push", {
        op: "push",
        group: checked.group,
        revision: checked.revision,
        sns: checked.sns,
        things: (checked.things || []).map((thing) => thing.thing_name),
      });
      checked = null;
      message.value = `${data.message || "任务已创建。"}\n任务编号：${data.job_id || ""}`;
    } catch (err) {
      checked = null;
      message.value = err.message || "推送失败";
      throw err;
    } finally {
      setBusy(false);
    }
  }

  const prevButton = button("上一页", () => {
    groupPage -= 1;
    renderGroups();
  }, "page-nav");
  const nextButton = button("下一页", () => {
    groupPage += 1;
    renderGroups();
  }, "page-nav");
  const pageRow = document.createElement("div");
  pageRow.className = "pager";
  pageRow.append(prevButton, pageLabel, nextButton);
  const toolRow = document.createElement("div");
  toolRow.className = "actions";
  toolRow.append(
    button("复制名称", () => {
      const prefix = groupMessage.dataset.prefix || "";
      const name = selectedGroup.startsWith(prefix) ? selectedGroup.slice(prefix.length) : selectedGroup;
      if (!name) {
        return;
      }
      navigator.clipboard.writeText(name).catch(showErr);
    }),
    button("刷新分组", () => loadGroups(true).catch(showErr)),
  );
  sns.addEventListener("input", () => {
    checked = null;
  });
  renderGroups();
  const actions = document.createElement("div");
  actions.className = "actions push-actions";
  actions.append(
    button("检查设备", () => checkDevices().catch(showErr)),
    button("推送 OTA", () => pushOta().catch(showErr)),
    button("重新加载版本", () => loadRelease(true).catch(showErr)),
  );
  const filter = document.createElement("input");
  filter.placeholder = "筛选分组，例如 alpha8";
  filter.addEventListener("input", () => {
    groupFilter = filter.value;
    groupPage = 1;
    renderGroups();
  });
  const columns = document.createElement("div");
  columns.className = "push-split";
  const left = document.createElement("div");
  left.className = "push-groups";
  const leftTitle = document.createElement("h3");
  leftTitle.textContent = "发布分组";
  left.append(leftTitle, filter, groupList, pageRow, toolRow, groupMessage);
  const right = document.createElement("div");
  right.className = "push-detail";
  const rightTitle = document.createElement("h3");
  rightTitle.textContent = "版本内容";
  right.append(rightTitle, selectedLabel, versions);
  columns.append(left, right);

  const snBlock = document.createElement("div");
  snBlock.className = "push-sn-block";
  const snTitle = document.createElement("h3");
  snTitle.textContent = "目标设备 SN";
  const snHint = document.createElement("p");
  snHint.className = "hint";
  snHint.textContent = "每行一个 SN，也可以用逗号或空格分隔。";
  snBlock.append(snTitle, snHint, sns);

  const statusBlock = document.createElement("div");
  statusBlock.className = "push-status-block";
  const statusTitle = document.createElement("h3");
  statusTitle.textContent = "执行结果";
  statusBlock.append(statusTitle, message, actions);

  wrap.append(columns, snBlock, statusBlock);
  post("/api/ota-push", { op: "meta" })
    .then((data) => {
      groupMessage.dataset.prefix = data.prefix || "";
      return loadGroups(false);
    })
    .catch((err) => {
      groupMessage.textContent = err.message || "分组查询失败";
    });
  return wrap;
}

function cloudPanel() {
  const wrap = document.createElement("div");
  wrap.className = "cloud";
  const message = document.createElement("p");
  message.className = "hint";
  message.textContent = "正在读取本机配置…";
  const sn = field("设备 SN", "PA2610000010001", 280);
  sn.input.placeholder = "例如 PA2610000010001";
  const queryRow = document.createElement("div");
  queryRow.className = "actions";
  const queryButton = button("查询设备", () => queryCloud(sn.input, queryButton, message, resultHost).catch(showErr));
  queryRow.append(sn.label, queryButton);
  const resultHost = document.createElement("div");
  resultHost.className = "cloud-results";
  const querySection = document.createElement("section");
  querySection.className = "cloud-section";
  querySection.append(
    heading("按 SN 查询"),
    hint("查找这台设备最近上报的软件和固件版本。版本来自 AWS IoT 默认影子。"),
    queryRow,
    message,
    resultHost,
  );

  const prefix = field("SN 前缀", "PA", 120);
  const batchMessage = document.createElement("p");
  batchMessage.className = "status-line";
  const progress = document.createElement("progress");
  progress.max = 100;
  progress.value = 0;
  const mismatch = document.createElement("textarea");
  mismatch.readOnly = true;
  mismatch.placeholder = "版本不同的 SN，每行一个。";
  const detail = document.createElement("textarea");
  detail.readOnly = true;
  detail.placeholder = "每个 SN 哪个版本不同，以及读取失败、无影子的设备。";
  const batchRow = document.createElement("div");
  batchRow.className = "actions";
  batchRow.append(
    prefix.label,
    button("一键查询并对比", () => startCompare(prefix.input, batchMessage, progress, mismatch, detail).catch(showErr)),
    button("停止", () => post("/api/cloud/cancel", {}).catch(showErr), "stop"),
  );
  const actionRow = document.createElement("div");
  actionRow.className = "actions";
  const includeHw = document.createElement("input");
  includeHw.type = "checkbox";
  const includeLabel = document.createElement("label");
  includeLabel.className = "inline";
  includeLabel.append(includeHw, document.createTextNode("设为对比版本时包含硬件版本"));
  actionRow.append(
    button("设为对比版本", () => useCurrentExpected(includeHw.checked, batchMessage).catch(showErr)),
    includeLabel,
  );
  const software = document.createElement("div");
  software.className = "ver-grid";
  const hardware = document.createElement("div");
  hardware.className = "ver-grid";
  const versions = document.createElement("div");
  versions.className = "ver-columns";
  const softwareBox = document.createElement("div");
  softwareBox.append(heading("软件版本"), software);
  const hardwareBox = document.createElement("div");
  hardwareBox.append(heading("硬件版本"), hardware);
  versions.append(softwareBox, hardwareBox);
  const copyRow = document.createElement("div");
  copyRow.className = "actions";
  copyRow.appendChild(button("复制不一致 SN", async () => {
    await navigator.clipboard.writeText(mismatch.value);
    appendLog("已复制不一致 SN");
  }));
  const results = document.createElement("div");
  results.className = "compare-split";
  const mismatchBox = document.createElement("div");
  mismatchBox.append(heading("版本不同的 SN"), copyRow, mismatch);
  const detailBox = document.createElement("div");
  detailBox.append(heading("差异明细"), detail);
  results.append(mismatchBox, detailBox);
  const batchSection = document.createElement("section");
  batchSection.className = "cloud-section span";
  batchSection.append(
    heading("批量核对"),
    hint("只查 SN 以前缀开头的设备。留空的版本不参与对比。"),
    batchRow,
    actionRow,
    versions,
    batchMessage,
    progress,
    results,
  );

  const listMessage = document.createElement("p");
  listMessage.className = "hint";
  const pathLine = document.createElement("p");
  pathLine.className = "hint";
  const listRow = document.createElement("div");
  listRow.className = "actions";
  listRow.append(
    button("刷新设备列表", () => startRefresh(listMessage, progress, pathLine).catch(showErr)),
    button("打开文件夹", () => post("/api/cloud/open-folder", {}).then((data) => appendLog(data.message)).catch(showErr)),
  );
  const listSection = document.createElement("section");
  listSection.className = "cloud-section";
  listSection.append(heading("设备列表"), listMessage, listRow, pathLine);
  wrap.append(querySection, listSection, batchSection);
  loadCloudMeta(prefix.input, message, batchMessage, listMessage, pathLine, software, hardware).catch(showErr);
  return wrap;
}

async function loadCloudMeta(prefixInput, message, batchMessage, listMessage, pathLine, software, hardware) {
  const view = ++cloudView;
  const data = await fetch("/api/cloud/meta", { headers: headers() }).then(async (response) => {
    const body = await response.json();
    if (!response.ok) {
      throw new Error(body.message || "云端配置读取失败");
    }
    return body;
  });
  if (view !== cloudView) {
    return;
  }
  prefixInput.value = data.prefix || "PA";
  fillVersionInputs(software, data.labels?.software || [], data.expected || {});
  fillVersionInputs(hardware, data.labels?.hardware || [], data.expected || {});
  message.textContent = "输入 SN 后查询。CSV 不存在或没有该 SN 时，先刷新设备列表。";
  batchMessage.textContent = Object.keys(data.expected || {}).length ? "已载入上次保存的对比版本。留空项不参与对比。" : "填写对比版本，或先查询一台设备后点「设为对比版本」。";
  listMessage.textContent = data.csv_ready ? "设备列表已生成。" : "从 AWS IoT 获取 SN 与设备号的映射。";
  pathLine.textContent = data.csv_path || "";
}

function fillVersionInputs(grid, rows, expected) {
  grid.replaceChildren();
  for (const row of rows) {
    const label = document.createElement("label");
    label.textContent = row.label;
    const input = document.createElement("input");
    input.placeholder = "不对比";
    input.value = expected[row.name] || "";
    verInputs.set(row.name, input);
    label.appendChild(input);
    grid.appendChild(label);
  }
}

function expectedFromForm() {
  const expected = {};
  for (const [name, input] of verInputs) {
    expected[name] = input.value.trim();
  }
  return expected;
}

async function saveExpected(prefix) {
  await post("/api/cloud/expected", { prefix, expected: expectedFromForm() });
}

async function queryCloud(input, queryButton, message, resultHost) {
  queryButton.disabled = true;
  queryButton.textContent = "查询中";
  message.textContent = "正在查询…";
  try {
    const data = await post("/api/cloud/query", { sn: input.value.trim() });
    cloudDevices = data.devices || [];
    message.textContent = data.message || "查询完成";
    paintCloudDevices(resultHost, cloudDevices);
    saveCloudQuery(data).catch(() => {});
  } finally {
    queryButton.disabled = false;
    queryButton.textContent = "查询设备";
  }
}

function versionResult(title, rows) {
  if (!rows?.length) {
    return null;
  }
  const box = document.createElement("div");
  const head = document.createElement("div");
  head.className = "ver-result-title";
  head.textContent = title;
  const grid = document.createElement("div");
  grid.className = "ver-result-grid";
  for (const row of rows) {
    const line = document.createElement("span");
    line.textContent = `${row.label}  ${row.value}`;
    grid.appendChild(line);
  }
  box.append(head, grid);
  return box;
}

function paintCloudDevices(host, devices) {
  host.replaceChildren();
  if (!devices.length) {
    return;
  }
  for (const device of devices) {
    const block = document.createElement("section");
    const title = document.createElement("h3");
    title.textContent = `${device.thing_name}    ${device.status_text}`;
    block.append(title, note(`SN  ${device.sn}`));
    const hardware = versionResult("硬件版本", device.hardware_rows);
    const software = versionResult("版本", device.software_rows);
    if (hardware) {
      block.appendChild(hardware);
    }
    if (software) {
      block.appendChild(software);
    }
    if (device.error_text) {
      block.appendChild(note(device.error_text));
    }
    if (device.reported_at_text) {
      block.appendChild(note(device.reported_at_text));
    }
    if (device.shadow_text) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = "影子原文";
      const pre = document.createElement("pre");
      pre.textContent = device.shadow_text;
      details.append(summary, pre);
      block.appendChild(details);
    }
    host.appendChild(block);
  }
}

async function useCurrentExpected(includeHardware, batchMessage) {
  const device = cloudDevices.find((item) => item.shadow_status === "ok");
  if (!device) {
    batchMessage.textContent = "请先查询一台设备，再把它的版本设为对比版本。";
    return;
  }
  for (const row of device.software_rows || []) {
    const input = verInputs.get(row.name);
    if (input) {
      input.value = row.value;
    }
  }
  if (includeHardware) {
    for (const row of device.hardware_rows || []) {
      const input = verInputs.get(row.name);
      if (input) {
        input.value = row.value;
      }
    }
  }
  const prefix = document.querySelector(".cloud input") ? findPrefix() : "PA";
  await saveExpected(prefix);
  batchMessage.textContent = "已用这台设备填写对比版本并保存。留空项不参与对比。";
}

function findPrefix() {
  const label = [...document.querySelectorAll(".cloud label")].find((item) => item.textContent.startsWith("SN 前缀"));
  return label?.querySelector("input")?.value.trim() || "PA";
}

async function startCompare(prefixInput, batchMessage, progress, mismatch, detail) {
  const prefix = prefixInput.value.trim() || "PA";
  await saveExpected(prefix);
  batchMessage.textContent = "正在核对…";
  mismatch.value = "";
  detail.value = "";
  const job = await post("/api/cloud/job", { op: "compare", prefix, expected: expectedFromForm() });
  const done = await pollCloud(job.id, (data) => {
    const total = Number(data.progress?.total || 0);
    const finished = Number(data.progress?.done || 0);
    progress.max = total || 100;
    progress.value = finished;
    if (total) {
      batchMessage.textContent = `正在核对 ${finished}/${total}`;
    }
  });
  if (done.error) {
    batchMessage.textContent = done.error;
    return;
  }
  const result = done.result || {};
  batchMessage.textContent = result.message || "核对完成";
  mismatch.value = (result.mismatched_sns || []).join("\n");
  detail.value = result.detail_text || "";
  progress.max = 100;
  progress.value = 100;
  saveCloudCompare(prefix, expectedFromForm(), result).catch(() => {});
}

async function startRefresh(listMessage, progress, pathLine) {
  listMessage.textContent = "正在刷新设备列表…";
  const job = await post("/api/cloud/job", { op: "refresh" });
  const done = await pollCloud(job.id, (data) => {
    const event = data.progress || {};
    if (event.processed_devices != null) {
      listMessage.textContent = `${event.status_text || "正在刷新"}，已处理 ${event.processed_devices} 台，缺 SN ${event.missing_sn_count || 0}`;
    }
    progress.removeAttribute("value");
  });
  if (done.error) {
    listMessage.textContent = done.error;
    return;
  }
  const result = done.result || {};
  listMessage.textContent = result.message || "刷新完成";
  pathLine.textContent = result.csv_path || pathLine.textContent;
  progress.max = 100;
  progress.value = 100;
}

async function pollCloud(id, onTick) {
  const gen = ++cloudPoll;
  while (gen === cloudPoll) {
    const response = await fetch(`/api/cloud/job?id=${encodeURIComponent(id)}`, { headers: headers() });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.message || "任务失败");
    }
    onTick(data);
    if (!data.running) {
      return data;
    }
    await sleep(800);
  }
  return { error: "已离开页面" };
}

async function saveCloudQuery(data) {
  const sn = String(data.sn || "").trim();
  if (!sn) {
    return;
  }
  await post("/api/store/cloud-queries", {
    sn,
    status: data.status || "",
    message: data.message || "",
    devices: data.devices || [],
  });
}

async function saveCloudCompare(prefix, expected, result) {
  await post("/api/store/cloud-compares", {
    prefix,
    expected,
    status: result.status || "",
    total: result.total || 0,
    checked: result.checked || 0,
    matched: result.matched || 0,
    failed_count: result.failed_count || 0,
    not_found_count: result.not_found_count || 0,
    message: result.message || "",
    mismatched_sns: result.mismatched_sns || [],
    detail_text: result.detail_text || "",
  });
}

async function saveToolCoords() {
  const body = {};
  for (const [num, value] of dollars) {
    if ((num >= 200 && num <= 202) || (num >= 210 && num <= 245)) {
      body[num] = value;
    }
  }
  if (!Object.keys(body).length) {
    appendLog("还没有刀库坐标，请先读取 $T 或 $$", "warning");
    return;
  }
  await saveSnapshot("tool_coords", body);
  appendLog(`刀库坐标已写入 MySQL ${currentHost()}`);
}

async function restoreToolCoords() {
  const host = currentHost();
  const response = await fetch(`/api/store/snapshots?host=${encodeURIComponent(host)}&kind=tool_coords`, { headers: headers() });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.message || "没有已保存的刀库坐标");
  }
  const lines = Object.entries(data.body || {}).map(([num, value]) => `$${num}=${value}`);
  if (!lines.length) {
    throw new Error("快照是空的");
  }
  if (!window.confirm(`将把 ${lines.length} 项刀库坐标写回 ${host}，保存于 ${data.saved_at}。确定继续？`)) {
    return;
  }
  await sendCommand(lines.join("\n"));
  appendLog(`已按 MySQL 恢复刀库坐标 ${data.saved_at}`);
}

const ARCHIVE_PAGE_SIZE = 10;

function archiveDevices() {
  const wrap = document.createElement("div");
  wrap.appendChild(note("连接成功后会记住 IP、端口和密码，写在 MySQL，不放进网页仓库。"));
  wrap.appendChild(pagedTable("/api/store/devices", "devices", ["设备", "端口", "SN", "最近连接", ""], (device) => [
    `${device.label ? `${device.label} ` : ""}${device.host}`,
    String(device.port),
    device.sn || "",
    device.last_seen_at,
    button("删除", () => removeSavedDevice(device.id).catch(showErr)),
  ]));
  return wrap;
}

function archiveRecords() {
  return pagedTable("/api/store/records", "records", ["时间", "设备", "SN", "项目", "结果", "说明"], (row) => [
    row.created_at, row.host, row.sn, row.title, row.result, row.detail,
  ]);
}

function archiveEvents() {
  return pagedTable("/api/store/events", "events", ["时间", "设备", "页面", "类型", "内容"], (row) => [
    row.created_at, row.host, row.page_id, row.kind, row.text,
  ]);
}

function archiveCloudQueries() {
  return pagedTable("/api/store/cloud-queries", "queries", ["时间", "SN", "状态", "版本"], (row) => [
    row.created_at,
    row.sn,
    row.message || row.status,
    versionSummary(row.devices),
  ]);
}

function archivePageData() {
  return pagedTable("/api/store/page-data", "rows", ["时间", "页面", "类型", "标题", "内容"], (row) => [
    row.created_at,
    row.page,
    row.kind,
    row.title,
    typeof row.body === "object" ? JSON.stringify(row.body) : String(row.body ?? ""),
  ]);
}

function pageDataPanel(pageId) {
  const box = document.createElement("details");
  box.className = "page-data";
  const title = document.createElement("summary");
  title.textContent = "本页记录";
  const hint = document.createElement("p");
  hint.className = "hint";
  hint.textContent = "这一页发出的指令会自动写入数据库。展开后可以再存一条备注。";
  const name = field("标题", "");
  const area = document.createElement("textarea");
  area.placeholder = "备注";
  const list = document.createElement("div");
  async function load() {
    const response = await fetch(`/api/store/page-data?page=${encodeURIComponent(pageId)}&limit=8`, { headers: headers() });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) {
      list.replaceChildren(note(data.message || "本页记录读取失败"));
      return;
    }
    const rows = data.rows || [];
    list.replaceChildren(rows.length
      ? simpleTable(["时间", "类型", "标题", "内容"], rows.map((row) => [
        row.created_at,
        row.kind,
        row.title,
        typeof row.body === "object" ? JSON.stringify(row.body) : String(row.body ?? ""),
      ]))
      : note("这一页还没有保存过数据"));
  }
  const row = document.createElement("div");
  row.className = "actions";
  row.append(name.label, button("保存备注", async () => {
    await post("/api/store/page-data", {
      page: pageId,
      host: currentHost(),
      kind: "note",
      title: name.input.value.trim() || "备注",
      body: { text: area.value },
    });
    area.value = "";
    appendLog(`${pageId} 备注已写入数据库`);
    await load();
  }));
  box.append(title, hint, row, area, list);
  load().catch(showErr);
  return box;
}

function archiveCloudCompares() {
  return pagedTable("/api/store/cloud-compares", "compares", ["时间", "前缀", "核对", "不一致 SN", "差异"], (row) => [
    row.created_at,
    row.prefix,
    `${row.matched}/${row.checked || row.total}`,
    (row.mismatched_sns || []).join(" "),
    row.detail_text || row.message,
  ]);
}

function versionSummary(devices) {
  const rows = [];
  for (const device of devices || []) {
    for (const item of device.versions || []) {
      if (item.value) {
        rows.push(`${item.label || item.name} ${item.value}`);
      }
    }
  }
  return rows.join("；");
}

function pagedTable(url, key, heads, cells) {
  const wrap = document.createElement("div");
  const body = document.createElement("div");
  const bar = document.createElement("div");
  bar.className = "pager";
  let page = 1;
  let ticket = 0;
  wrap.append(body, bar);

  async function load() {
    const mine = ++ticket;
    const offset = (page - 1) * ARCHIVE_PAGE_SIZE;
    const joiner = url.includes("?") ? "&" : "?";
    const response = await fetch(`${url}${joiner}limit=${ARCHIVE_PAGE_SIZE}&offset=${offset}`, { headers: headers() });
    const data = await response.json();
    if (mine !== ticket) {
      return;
    }
    if (!response.ok) {
      throw new Error(data.message || "读取失败");
    }
    const rows = data[key] || [];
    const total = Number(data.total ?? rows.length);
    const pages = Math.max(1, Math.ceil(total / ARCHIVE_PAGE_SIZE));
    if (page > pages) {
      page = pages;
      return load();
    }
    body.replaceChildren(rows.length ? simpleTable(heads, rows.map(cells)) : note("还没有记录"));
    const prev = button("上一页", () => {
      page -= 1;
      load().catch(showErr);
    });
    const next = button("下一页", () => {
      page += 1;
      load().catch(showErr);
    });
    prev.disabled = page <= 1;
    next.disabled = page >= pages;
    const label = document.createElement("span");
    label.className = "hint";
    label.textContent = total ? `第 ${page} / ${pages} 页，共 ${total} 条` : "共 0 条";
    bar.replaceChildren(prev, label, next);
  }

  load().catch(showErr);
  return wrap;
}

function simpleTable(heads, rows) {
  const table = document.createElement("table");
  const head = document.createElement("tr");
  for (const name of heads) {
    const cell = document.createElement("th");
    cell.textContent = name;
    head.appendChild(cell);
  }
  table.appendChild(head);
  for (const values of rows) {
    const tr = document.createElement("tr");
    for (const value of values) {
      const cell = document.createElement("td");
      if (value instanceof Node) {
        cell.appendChild(value);
      } else {
        cell.textContent = value || "";
      }
      tr.appendChild(cell);
    }
    table.appendChild(tr);
  }
  return table;
}

async function loadSavedDevices() {
  const response = await fetch("/api/connections", { headers: headers() });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.ok === false) {
    appendLog(data.message || "已存连接读取失败", "warning");
    return;
  }
  const current = savedHost.value;
  savedHost.replaceChildren(new Option("未选择", ""));
  for (const device of data.connections || []) {
    const name = device.sn ? `${device.host}:${device.port} ${device.sn}` : `${device.host}:${device.port}`;
    const option = new Option(device.label ? `${device.label} ${name}` : name, String(device.id));
    option.dataset.host = device.host;
    option.dataset.port = String(device.port);
    option.dataset.password = device.password || "";
    savedHost.append(option);
  }
  if (current && [...savedHost.options].some((option) => option.value === current)) {
    savedHost.value = current;
    return;
  }
  const host = hostInput.value.trim();
  const matched = [...savedHost.options].find((option) => option.dataset.host === host);
  if (matched) {
    savedHost.value = matched.value;
    return;
  }
  const latest = savedHost.options[1];
  if (!host && latest?.dataset.host) {
    savedHost.value = latest.value;
    hostInput.value = latest.dataset.host;
    passwordInput.value = latest.dataset.password || "";
    rememberLink();
  }
}

async function removeSavedDevice(id) {
  const response = await fetch(`/api/connections?id=${encodeURIComponent(id)}`, { method: "DELETE", headers: headers() });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.message || "删除失败");
  }
  await loadSavedDevices();
  if (currentPage?.id === "archive") {
    selectPage(currentPage);
  }
}

function efficiencyForm() {
  const wrap = document.createElement("div");
  wrap.className = "calc";
  const ops = [
    ["hex-ascii", "16进制转ASCII"],
    ["ascii-hex", "ASCII转16进制"],
    ["hex-dec", "16进制转10进制"],
    ["dec-hex", "10进制转16进制"],
    ["crc", "主控 CRC-16"],
  ];
  for (const [op, label] of ops) {
    const row = document.createElement("div");
    row.className = "row";
    const input = document.createElement("input");
    input.placeholder = label;
    const out = document.createElement("span");
    row.append(input, button(label, async () => {
      try {
        const data = await post("/api/tools", { op, input: input.value });
        out.textContent = data.result;
      } catch (err) {
        out.textContent = err.message;
      }
    }), out);
    wrap.appendChild(row);
  }
  wrap.appendChild(vfdConvertPanel());
  return wrap;
}

function vfdConvertPanel() {
  const box = document.createElement("div");
  box.className = "vfd-calc";
  box.appendChild(heading("变频器频率 ↔ 主轴转速"));
  const hint = document.createElement("p");
  hint.className = "hint";
  hint.textContent = "JST/HXL：n=f×60；德磁DC：n=f×30（rpm≥17970 钳位 599.00 Hz）。对照显示屏核对。";
  const motorRow = document.createElement("div");
  motorRow.className = "actions";
  const motorLabel = document.createElement("label");
  motorLabel.textContent = "电机类型";
  const motor = document.createElement("select");
  motor.append(
    new Option("JST/HXL（2极）", "jst_hxl"),
    new Option("德磁DC（4极）", "dc"),
  );
  motorLabel.appendChild(motor);
  motorRow.appendChild(motorLabel);
  const rpm = field("转速(rpm)", "18000");
  const hz = field("频率(Hz)", "300");
  const rpmOut = document.createElement("span");
  rpmOut.className = "vfd-result";
  rpmOut.textContent = "—";
  const hzOut = document.createElement("span");
  hzOut.className = "vfd-result";
  hzOut.textContent = "—";
  const rpmRow = document.createElement("div");
  rpmRow.className = "actions";
  rpmRow.append(
    rpm.label,
    button("→ 频率", async () => {
      try {
        const data = await post("/api/tools", { op: "vfd-rpm-hz", input: rpm.input.value, motor: motor.value });
        rpmOut.textContent = data.result;
        const matched = String(data.result).match(/^([\d.]+)\s*Hz/);
        if (matched) {
          hz.input.value = matched[1];
        }
        appendLog(`变频器换算 转速→频率: ${rpm.input.value} → ${data.result}`);
      } catch (err) {
        rpmOut.textContent = err.message;
        showErr(err);
      }
    }),
    rpmOut,
  );
  const hzRow = document.createElement("div");
  hzRow.className = "actions";
  hzRow.append(
    hz.label,
    button("→ 转速", async () => {
      try {
        const data = await post("/api/tools", { op: "vfd-hz-rpm", input: hz.input.value, motor: motor.value });
        hzOut.textContent = data.result;
        const matched = String(data.result).match(/^([\d.]+)\s*rpm/);
        if (matched) {
          rpm.input.value = matched[1];
        }
        appendLog(`变频器换算 频率→转速: ${hz.input.value} → ${data.result}`);
      } catch (err) {
        hzOut.textContent = err.message;
        showErr(err);
      }
    }),
    hzOut,
  );
  box.append(hint, motorRow, rpmRow, hzRow);
  return box;
}

function renderNestedTabs(section, tabKey) {
  const wrap = document.createElement("div");
  wrap.className = "nested-tabs";
  wrap.setAttribute("role", "tabpanel");
  const panels = section.panels || [];
  const tabs = document.createElement("div");
  tabs.className = "page-tabs nested-page-tabs";
  tabs.setAttribute("role", "tablist");
  const panel = document.createElement("div");
  panel.className = "tab-panel";
  let index = openTabs.get(tabKey) ?? 0;
  if (index < 0 || index >= panels.length) {
    index = 0;
  }
  const tabButtons = panels.map((item, itemIndex) => {
    const tab = button(item.title || `子页 ${itemIndex + 1}`, () => showTab(itemIndex), "tab");
    tab.setAttribute("role", "tab");
    tab.dataset.index = String(itemIndex);
    tabs.appendChild(tab);
    return tab;
  });
  function showTab(itemIndex) {
    openTabs.set(tabKey, itemIndex);
    tabButtons.forEach((tab, tabIndex) => {
      const selected = tabIndex === itemIndex;
      tab.setAttribute("aria-selected", selected ? "true" : "false");
      tab.tabIndex = selected ? 0 : -1;
    });
    const item = panels[itemIndex];
    const node = renderSection(item, { hideTitle: true });
    node.setAttribute("role", "tabpanel");
    panel.replaceChildren(node);
  }
  showTab(index);
  wrap.append(tabs, panel);
  return wrap;
}

function renderTabBody(section, tabKey = "") {
  if (section.layout === "tabs" && section.panels?.length) {
    return renderNestedTabs(section, tabKey || `nested:${section.title || "tab"}`);
  }
  if (section.panels?.length) {
    const stack = document.createElement("div");
    stack.className = "tab-stack";
    stack.setAttribute("role", "tabpanel");
    for (const item of section.panels) {
      stack.appendChild(renderSection(item));
    }
    return stack;
  }
  const node = renderSection(section, { hideTitle: true });
  node.setAttribute("role", "tabpanel");
  return node;
}

function usesTabs(page) {
  // 正在跑的旧进程还没带 layout 字段时，生产测试仍按子页分栏。
  return page.layout === "tabs" || page.id === "production" || page.id === "peripheral";
}

function renderTabbedPage(page) {
  const sections = page.sections || [];
  const tabs = document.createElement("div");
  tabs.className = "page-tabs";
  tabs.setAttribute("role", "tablist");
  const panel = document.createElement("div");
  panel.className = "tab-panel";
  let index = openTabs.get(page.id) ?? 0;
  if (index < 0 || index >= sections.length) {
    index = 0;
  }
  const tabButtons = sections.map((section, itemIndex) => {
    const tab = button(section.title || `子页 ${itemIndex + 1}`, () => showTab(itemIndex), "tab");
    tab.setAttribute("role", "tab");
    tab.dataset.index = String(itemIndex);
    tabs.appendChild(tab);
    return tab;
  });
  function showTab(itemIndex) {
    openTabs.set(page.id, itemIndex);
    tabButtons.forEach((tab, tabIndex) => {
      const selected = tabIndex === itemIndex;
      tab.setAttribute("aria-selected", selected ? "true" : "false");
      tab.tabIndex = selected ? 0 : -1;
    });
    const section = sections[itemIndex];
    panel.replaceChildren(renderTabBody(section, `${page.id}:${itemIndex}`));
  }
  showTab(index);
  pageNode.replaceChildren(tabs, panel);
}

function renderPage() {
  const page = currentPage;
  pageTitle.textContent = page.title;
  blurb.textContent = page.blurb || "";
  pageNode.classList.toggle("console-page", page.id === "console");
  pageNode.classList.toggle("special-page", page.id === "special");
  pageNode.classList.toggle("tabbed", usesTabs(page));
  toolLabels.clear();
  if (usesTabs(page)) {
    renderTabbedPage(page);
  } else {
    pageNode.replaceChildren(...page.sections
      .filter((section) => section.kind !== "log")
      .map((section) => renderSection(section)));
  }
  pageNode.appendChild(pageDataPanel(page.id));
  refreshParams();
  paintFirmware();
}

function selectPage(page) {
  currentPage = page;
  cloudPoll += 1;
  cloudView += 1;
  for (const node of nav.querySelectorAll("button")) {
    node.classList.toggle("active", node.dataset.id === page.id);
  }
  renderPage();
}

function renderNav() {
  nav.replaceChildren();
  for (const group of groups) {
    const box = document.createElement("div");
    box.className = "nav-group";
    const title = document.createElement("h2");
    title.textContent = group.title;
    box.appendChild(title);
    for (const id of group.ids) {
      const page = pages.find((item) => item.id === id);
      if (!page) {
        continue;
      }
      const node = button(page.title, () => selectPage(page));
      node.dataset.id = page.id;
      box.appendChild(node);
    }
    nav.appendChild(box);
  }
}

document.querySelector("#link").addEventListener("submit", async (event) => {
  event.preventDefault();
  rememberLink();
  try {
    const data = await post("/api/connect", {
      host: hostInput.value.trim(),
      password: passwordInput.value,
      port: SCREEN_PORT,
    });
    appendLog(data.message, "info");
    if (data.saveError) {
      appendLog(`连接已成功，但未写入数据库: ${data.saveError}`, "warning");
    }
    renderState({ connected: true, host: hostInput.value.trim(), port: SCREEN_PORT });
    loadSavedDevices().catch(() => {});
  } catch (err) {
    appendLog(err.message, "warning");
  }
});

document.querySelector("#disconnect").addEventListener("click", async () => {
  try {
    const data = await post("/api/disconnect");
    appendLog(data.message, "info");
    renderState({ connected: false });
  } catch (err) {
    appendLog(err.message, "warning");
  }
});

document.querySelector("#estop").addEventListener("click", async () => {
  try {
    const data = await post("/api/estop");
    appendLog(data.message, "warning");
  } catch (err) {
    appendLog(err.message, "warning");
  }
});

document.querySelector("#soft-stop").addEventListener("click", async () => {
  try {
    const data = await post("/api/soft-stop");
    appendLog(data.message, "warning");
  } catch (err) {
    appendLog(err.message, "warning");
  }
});

document.querySelector("#unlock").addEventListener("click", () => {
  doUnlock().catch(showErr);
});

document.querySelector("#home").addEventListener("click", () => {
  sendCommand("$H").catch(showErr);
});

function requireConnected(action) {
  if (!toolbarState.connected) {
    notify("提示", `请先连接设备后再${action}`);
    return false;
  }
  return true;
}

function setTopToolNumber() {
  const parsed = parseToolNumber(toolNoInput.value);
  if (!parsed.ok) {
    notify("提示", parsed.message);
    return;
  }
  toolNoInput.value = String(parsed.value);
  if (!requireConnected("设置刀号")) {
    return;
  }
  sendCommand(parsed.command).catch(showErr);
}

function returnTopTool() {
  if (!requireConnected("还刀")) {
    return;
  }
  sendCommand("T0").catch(showErr);
}

function sendQuickCommand() {
  const parsed = parseQuickCommand(quickCmdInput.value);
  if (!parsed.ok) {
    return;
  }
  if (!requireConnected("发送指令")) {
    return;
  }
  sendCommand(parsed.command).catch(showErr);
}

document.querySelector("#set-tool-no").addEventListener("click", setTopToolNumber);
document.querySelector("#return-tool").addEventListener("click", returnTopTool);
document.querySelector("#send-quick-cmd").addEventListener("click", sendQuickCommand);
toolNoInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    setTopToolNumber();
  }
});
quickCmdInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    sendQuickCommand();
  }
});

softLimitBtn.addEventListener("click", () => {
  if (!toolbarState.connected) {
    notify("提示", "请先连接设备后再切换软限位");
    return;
  }
  const next = !(toolbarState.softLimit === true);
  applySoftLimit(next);
  sendCommand(`$20=${next ? "1" : "0"}`)
    .then(() => refreshToolbarSettings())
    .catch(showErr);
});

safetyModeBtn.addEventListener("click", () => {
  if (!toolbarState.connected) {
    notify("提示", "请先连接设备后再切换安全模式");
    return;
  }
  const next = !(toolbarState.safetyMode === true);
  applySafetyMode(next);
  sendCommand(`$49=${next ? "1" : "0"}`)
    .then(() => refreshToolbarSettings())
    .catch(showErr);
});

packetLossBtn.addEventListener("click", () => {
  if (toolbarState.packetLossOn) {
    stopPacketLossMonitor(true);
    return;
  }
  startPacketLossMonitor();
});

autoUnlockBtn.addEventListener("click", () => {
  toolbarState.autoUnlock = !toolbarState.autoUnlock;
  localStorage.setItem(AUTO_UNLOCK_KEY, toolbarState.autoUnlock ? "1" : "0");
  paintToggle(autoUnlockBtn, "自动解锁", toolbarState.autoUnlock);
  appendLog(`自动解锁已${toolbarState.autoUnlock ? "开启" : "关闭"}`, "info");
  if (toolbarState.autoUnlock && toolbarState.prevStatus) {
    maybeAutoUnlock(`<${toolbarState.prevStatus}>`);
  }
});

paintToolbar();

const LOG_HEIGHT_KEY = "screen-web-log-height";
const savedLogHeight = Number(localStorage.getItem(LOG_HEIGHT_KEY));
if (savedLogHeight >= 120) {
  logPanel.style.height = `${savedLogHeight}px`;
}

document.querySelector("#log-resize").addEventListener("pointerdown", (event) => {
  if (logPanel.classList.contains("collapsed")) {
    return;
  }
  event.preventDefault();
  const startY = event.clientY;
  const startHeight = logPanel.getBoundingClientRect().height;
  const handle = event.currentTarget;
  function move(ev) {
    const next = Math.min(window.innerHeight * 0.72, Math.max(120, startHeight - (ev.clientY - startY)));
    logPanel.style.height = `${Math.round(next)}px`;
  }
  function up() {
    handle.removeEventListener("pointermove", move);
    handle.removeEventListener("pointerup", up);
    localStorage.setItem(LOG_HEIGHT_KEY, String(Math.round(logPanel.getBoundingClientRect().height)));
  }
  handle.setPointerCapture(event.pointerId);
  handle.addEventListener("pointermove", move);
  handle.addEventListener("pointerup", up);
});

document.querySelector("#log-clear").addEventListener("click", () => {
  logNode.replaceChildren();
});

document.querySelector("#log-apply").addEventListener("click", applyLogFilter);
document.querySelector("#log-type").addEventListener("change", applyLogFilter);
logSearch.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    applyLogFilter();
  }
});
logSearch.addEventListener("input", applyLogFilter);
document.querySelector("#log-reset").addEventListener("click", () => {
  logSearch.value = "";
  logType.value = "";
  applyLogFilter();
});

document.querySelector("#log-export").addEventListener("click", async () => {
  try {
    const response = await fetch("/api/log/export", { headers: headers() });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.message || "导出失败");
    }
    const blob = await response.blob();
    const name = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") || "")?.[1] || "web-log.txt";
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    link.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    appendLog(err.message, "warning");
  }
});

document.querySelector("#log-toggle").addEventListener("click", () => {
  logPanel.classList.toggle("collapsed");
  document.querySelector("#log-toggle").textContent = logPanel.classList.contains("collapsed") ? "展开日志" : "收起日志";
});

function openSocket() {
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${protocol}://${location.host}/ws`);
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "state") {
      renderState(message);
      return;
    }
    if (message.type === "rx") {
      noteRx(message.text);
      return;
    }
    if (message.type === "log") {
      appendLog(message.text, message.level);
    }
  });
  socket.addEventListener("close", () => setTimeout(openSocket, 1500));
}

fetch("/api/log", { headers: headers() }).then((response) => response.json()).then((data) => {
  if (data.ok && data.hint) {
    document.querySelector("#log-file").textContent = `实时保存 ${data.hint}`;
  }
}).catch(() => {});
const catalog = await fetch("/api/pages").then((response) => response.json());
pages = catalog.pages;
groups = catalog.groups || [{ title: "页面", ids: pages.map((page) => page.id) }];
renderNav();
selectPage(pages[0]);
loadSavedDevices().catch(() => {});
savedHost.addEventListener("change", () => {
  const option = savedHost.selectedOptions[0];
  if (!option?.dataset.host) {
    return;
  }
  hostInput.value = option.dataset.host;
  passwordInput.value = option.dataset.password || "";
  rememberLink();
  refreshToolParamStatus();
});
for (const input of [hostInput, passwordInput]) {
  input.addEventListener("change", rememberLink);
}
hostInput.addEventListener("change", () => refreshToolParamStatus());

fetch("/api/session", { headers: headers() }).then(async (response) => {
  if (!response.ok) {
    return;
  }
  const state = await response.json();
  renderState(state);
  if (!hostInput.value.trim() && state.host) {
    hostInput.value = state.host;
    rememberLink();
    refreshToolParamStatus();
  }
}).catch(() => {});
openSocket();
