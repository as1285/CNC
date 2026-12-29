/**
 * 底部日志。回包先攒一小批再画、再存盘，成批到达时不逐条重排页面和逐条发请求。
 */
import { apiFetch } from "./api.js";

const KEEP_LINES = 2000;
const PAINT_MS = 80;
const SAVE_MS = 500;
const SAVE_BATCH = 200;
const LINE_LIMIT = 8000;
const HEIGHT_KEY = "screen-web-log-height";

const node = document.querySelector("#log");
const panel = document.querySelector(".log-panel");
const search = document.querySelector("#log-search");
const type = document.querySelector("#log-type");
const follow = document.querySelector("#log-follow");
const toggle = document.querySelector("#log-toggle");

let unpainted = [];
let unsaved = [];
let paintTimer = 0;
let saveTimer = 0;
let saving = false;
let following = true;
let searchTimer = 0;

function classify(text, level) {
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

function currentFilter() {
  return { kind: type.value, query: search.value.trim().toLowerCase() };
}

function matches(line, { kind, query }) {
  return (!kind || line.dataset.kind === kind)
    && (!query || line.textContent.toLowerCase().includes(query));
}

function applyFilter() {
  const filter = currentFilter();
  for (const line of node.children) {
    line.hidden = !matches(line, filter);
  }
  if (following) {
    node.scrollTop = node.scrollHeight;
  }
}

function setFollowing(on) {
  following = on;
  follow.textContent = on ? "暂停滚动" : "继续滚动";
  follow.classList.toggle("held", !on);
  if (on) {
    node.scrollTop = node.scrollHeight;
  }
}

function paint() {
  paintTimer = 0;
  const batch = unpainted.slice(-KEEP_LINES);
  unpainted = [];
  const filter = currentFilter();
  const part = document.createDocumentFragment();
  for (const { text, kind, warn } of batch) {
    const line = document.createElement("div");
    if (kind) {
      line.dataset.kind = kind;
    }
    if (warn) {
      line.className = "warn";
    }
    line.textContent = text;
    line.hidden = !matches(line, filter);
    part.appendChild(line);
  }
  node.appendChild(part);
  while (node.childElementCount > KEEP_LINES) {
    node.firstElementChild.remove();
  }
  if (following) {
    node.scrollTop = node.scrollHeight;
  }
}

async function save() {
  window.clearTimeout(saveTimer);
  saveTimer = 0;
  if (saving || !unsaved.length) {
    return;
  }
  saving = true;
  const lines = unsaved.splice(0, SAVE_BATCH);
  try {
    // keepalive：关页面前的最后一批也能送到
    const body = JSON.stringify({ lines });
    await apiFetch("/api/log", { method: "POST", body, keepalive: body.length < 20000 });
  } catch {
    /* 存盘失败不影响联调 */
  } finally {
    saving = false;
    if (unsaved.length) {
      scheduleSave();
    }
  }
}

function scheduleSave() {
  if (!saveTimer) {
    saveTimer = window.setTimeout(save, unsaved.length >= SAVE_BATCH ? 0 : SAVE_MS);
  }
}

export function appendLog(text, level) {
  const kind = classify(text, level);
  const stamp = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  const shown = `${stamp}  ${text}`;
  unpainted.push({ text: shown, kind, warn: level === "warning" || kind === "错误" || kind === "警告" });
  if (!paintTimer) {
    paintTimer = window.setTimeout(paint, PAINT_MS);
  }
  if (shown.trim()) {
    unsaved.push(shown.slice(0, LINE_LIMIT));
    scheduleSave();
  }
}

function setCollapsed(collapsed) {
  panel.classList.toggle("collapsed", collapsed);
  toggle.textContent = collapsed ? "展开日志" : "收起日志";
}

const savedHeight = Number(localStorage.getItem(HEIGHT_KEY));
if (savedHeight >= 120) {
  panel.style.height = `${savedHeight}px`;
}

document.querySelector("#log-resize").addEventListener("pointerdown", (event) => {
  event.preventDefault();
  const startY = event.clientY;
  const startHeight = panel.getBoundingClientRect().height;
  const handle = event.currentTarget;
  function move(ev) {
    const next = Math.min(window.innerHeight * 0.72, Math.max(120, startHeight - (ev.clientY - startY)));
    panel.style.height = `${Math.round(next)}px`;
  }
  function up() {
    handle.removeEventListener("pointermove", move);
    handle.removeEventListener("pointerup", up);
    handle.removeEventListener("pointercancel", up);
    localStorage.setItem(HEIGHT_KEY, String(Math.round(panel.getBoundingClientRect().height)));
  }
  handle.setPointerCapture(event.pointerId);
  handle.addEventListener("pointermove", move);
  handle.addEventListener("pointerup", up);
  handle.addEventListener("pointercancel", up);
});

// 往上翻看旧日志时自动停住，翻回底部再跟随
node.addEventListener("wheel", (event) => {
  if (event.deltaY < 0 && node.scrollHeight > node.clientHeight) {
    setFollowing(false);
  }
}, { passive: true });
node.addEventListener("scroll", () => {
  if (!following && node.scrollHeight - node.scrollTop - node.clientHeight < 4) {
    setFollowing(true);
  }
}, { passive: true });
// 面板变高变矮（切页、拖动、展开）后仍停在最新一行
new ResizeObserver(() => {
  if (following) {
    node.scrollTop = node.scrollHeight;
  }
}).observe(node);
follow.addEventListener("click", () => setFollowing(!following));

search.addEventListener("input", () => {
  window.clearTimeout(searchTimer);
  searchTimer = window.setTimeout(applyFilter, 150);
});
search.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && search.value) {
    event.preventDefault();
    search.value = "";
    applyFilter();
  }
});
type.addEventListener("change", applyFilter);
document.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && event.key.toLowerCase() === "f") {
    event.preventDefault();
    setCollapsed(false);
    search.focus();
    search.select();
  }
});
document.querySelector("#log-clear").addEventListener("click", () => {
  unpainted = [];
  node.replaceChildren();
});
toggle.addEventListener("click", () => setCollapsed(!panel.classList.contains("collapsed")));

document.querySelector("#log-export").addEventListener("click", async () => {
  try {
    await save();
    const response = await apiFetch("/api/log/export");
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

window.addEventListener("pagehide", save);

apiFetch("/api/log").then((response) => response.json()).then((data) => {
  if (data.ok && data.hint) {
    const file = document.querySelector("#log-file");
    file.textContent = `实时保存 ${data.hint}`;
    file.title = file.textContent;
  }
}).catch(() => {});
