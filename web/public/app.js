const hostInput = document.querySelector("#host");
const passwordInput = document.querySelector("#password");
const portInput = document.querySelector("#port");
const tokenInput = document.querySelector("#token");
const tokenField = document.querySelector("#token-field");
const linkState = document.querySelector("#link-state");
const nav = document.querySelector("#nav");
const subnav = document.querySelector("#subnav");
const blurb = document.querySelector("#blurb");
const pageNode = document.querySelector("#page");
const statusline = document.querySelector("#statusline");
const showStatus = document.querySelector("#show-status");
const logNode = document.querySelector("#log");

const dollars = new Map();
let pages = [];
let currentPage = null;
let currentSection = 0;

tokenInput.value = sessionStorage.getItem("screen-web-token") || "";

function token() {
  return tokenInput.value.trim();
}

function headers() {
  const value = token();
  sessionStorage.setItem("screen-web-token", value);
  return {
    "Content-Type": "application/json",
    ...(value ? { Authorization: `Bearer ${value}` } : {}),
  };
}

function appendLog(text, level) {
  const line = document.createElement("div");
  if (level === "warning") {
    line.className = "warn";
  }
  const stamp = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  line.textContent = `${stamp}  ${text}`;
  logNode.appendChild(line);
  while (logNode.childNodes.length > 500) {
    logNode.removeChild(logNode.firstChild);
  }
  logNode.scrollTop = logNode.scrollHeight;
}

function renderState(state) {
  linkState.textContent = state.connected ? `已连接 ${state.host}:${state.port}` : "未连接";
}

function rememberDollars(text) {
  for (const line of String(text).split(/\r?\n/)) {
    const matched = line.match(/\$(\d+)\s*=\s*([^\s<]+)/);
    if (matched) {
      dollars.set(Number(matched[1]), matched[2]);
    }
  }
}

function noteRx(text) {
  rememberDollars(text);
  const status = text.match(/<([^>\n]+)>/);
  const periodic = text.includes("MPos:") || /<(Ready|Idle|Moving|Homing|Alarm|Run|Hold)/i.test(text);
  if (status) {
    statusline.textContent = `状态：<${status[1]}>`;
  }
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
  if (!response.ok) {
    throw new Error(data.message || "请求失败");
  }
  return data;
}

async function sendCommand(command) {
  await post("/api/command", { command });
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
  row.className = "row";
  for (const item of buttons || []) {
    row.appendChild(button(item.label, () => sendCommand(item.command).catch((err) => appendLog(err.message, "warning"))));
  }
  return row;
}

function field(labelText, value, width) {
  const label = document.createElement("label");
  label.textContent = labelText;
  const input = document.createElement("input");
  input.value = value;
  if (width) {
    input.style.width = `${width}px`;
  }
  label.appendChild(input);
  return { label, input };
}

function renderSection(section) {
  const box = document.createElement("section");
  box.className = "group";
  const title = document.createElement("h2");
  title.textContent = section.title;
  box.appendChild(title);
  if (section.kind === "note") {
    const note = document.createElement("p");
    note.className = "note";
    note.textContent = section.note;
    box.appendChild(note);
    return box;
  }
  if (section.kind === "log") {
    const note = document.createElement("p");
    note.className = "note";
    note.textContent = "收发记录在页面底部。勾选「记录周期状态」后，Ready 行也会写入日志。";
    box.appendChild(note);
    return box;
  }
  if (section.kind === "checklist") {
    const list = document.createElement("ol");
    list.className = "check-list";
    for (const name of section.items) {
      const item = document.createElement("li");
      item.textContent = name;
      list.appendChild(item);
    }
    box.appendChild(list);
    return box;
  }
  if (section.kind === "chips") {
    const table = document.createElement("table");
    const head = document.createElement("tr");
    for (const name of ["模块", "芯片", "烧录方式", "A/B 地址"]) {
      const cell = document.createElement("th");
      cell.textContent = name;
      head.appendChild(cell);
    }
    table.appendChild(head);
    for (const row of section.rows) {
      const tr = document.createElement("tr");
      for (const value of row) {
        const cell = document.createElement("td");
        cell.textContent = value;
        tr.appendChild(cell);
      }
      table.appendChild(tr);
    }
    box.appendChild(table);
    return box;
  }
  if (section.kind === "jog") {
    const distance = field("距离 mm", "10", 72);
    const feed = field("速度", "1000", 80);
    const row = document.createElement("div");
    row.className = "row";
    row.append(distance.label, feed.label);
    for (const axis of ["X", "Y", "Z", "A"]) {
      row.appendChild(button(`${axis}+`, () => jog(axis, 1, distance.input.value, feed.input.value)));
      row.appendChild(button(`${axis}-`, () => jog(axis, -1, distance.input.value, feed.input.value)));
    }
    box.appendChild(row);
  }
  if (section.kind === "spindle") {
    const speed = field("转速", "1000", 80);
    const row = document.createElement("div");
    row.className = "row";
    row.append(speed.label);
    row.appendChild(button("正转 M03", () => sendCommand(`M03 S${speed.input.value}`).catch(showErr)));
    row.appendChild(button("反转 M04", () => sendCommand(`M04 S${speed.input.value}`).catch(showErr)));
    box.appendChild(row);
  }
  if (section.kind === "astep") {
    const step = field("步长", "5", 72);
    const feed = field("速度", "20000", 80);
    const row = document.createElement("div");
    row.className = "row";
    row.append(step.label, feed.label);
    row.appendChild(button("正转一步", () => sendCommand(`G91 G1 A${step.input.value} F${feed.input.value}`).catch(showErr)));
    row.appendChild(button("反转一步", () => sendCommand(`G91 G1 A-${step.input.value} F${feed.input.value}`).catch(showErr)));
    box.appendChild(row);
  }
  if (section.kind === "gcode") {
    const area = document.createElement("textarea");
    area.placeholder = "一行一条 G 代码";
    const row = document.createElement("div");
    row.className = "row";
    row.appendChild(button("发送", () => sendCommand(area.value).catch(showErr)));
    box.append(area, row);
  }
  if (section.kind === "params") {
    const table = document.createElement("table");
    table.id = "param-table";
    const writeRow = document.createElement("div");
    writeRow.className = "row";
    const num = field("参数号", "27", 72);
    const value = field("数值", "", 120);
    writeRow.append(num.label, value.label);
    writeRow.appendChild(button("写入", () => sendCommand(`$${num.input.value}=${value.input.value}`).catch(showErr)));
    box.append(writeRow, table);
  }
  if (section.kind === "efficiency") {
    box.appendChild(efficiencyForm());
  }
  if (section.buttons) {
    box.appendChild(buttonRow(section.buttons));
  }
  for (const group of section.groups || []) {
    const sub = document.createElement("h2");
    sub.textContent = group.title;
    box.append(sub, buttonRow(group.buttons));
  }
  return box;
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

function refreshParams() {
  const table = document.querySelector("#param-table");
  if (!table) {
    return;
  }
  table.replaceChildren();
  const head = document.createElement("tr");
  for (const name of ["参数", "数值"]) {
    const cell = document.createElement("th");
    cell.textContent = name;
    head.appendChild(cell);
  }
  table.appendChild(head);
  for (const num of [...dollars.keys()].sort((a, b) => a - b)) {
    const row = document.createElement("tr");
    for (const value of [`$${num}`, dollars.get(num)]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    }
    table.appendChild(row);
  }
}

function efficiencyForm() {
  const wrap = document.createElement("div");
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
    input.style.width = "280px";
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
  return wrap;
}

function renderPage() {
  const page = currentPage;
  blurb.textContent = page.blurb || "";
  subnav.replaceChildren();
  page.sections.forEach((section, index) => {
    const node = button(section.title, () => {
      currentSection = index;
      renderPage();
    });
    if (index === currentSection) {
      node.classList.add("active");
    }
    subnav.appendChild(node);
  });
  pageNode.replaceChildren(renderSection(page.sections[currentSection]));
  refreshParams();
}

function selectPage(page) {
  currentPage = page;
  currentSection = 0;
  for (const node of nav.children) {
    node.classList.toggle("active", node.dataset.id === page.id);
  }
  renderPage();
}

document.querySelector("#link").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const data = await post("/api/connect", {
      host: hostInput.value.trim(),
      password: passwordInput.value,
      port: Number(portInput.value || 65002),
    });
    appendLog(data.message, "info");
    renderState({ connected: true, host: hostInput.value.trim(), port: Number(portInput.value || 65002) });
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

document.querySelector("#unlock").addEventListener("click", () => {
  sendCommand("$X").catch(showErr);
});

function openSocket() {
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${protocol}://${location.host}/ws?token=${encodeURIComponent(token())}`);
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

const meta = await fetch("/api/meta").then((response) => response.json());
tokenField.hidden = !meta.needToken;
pages = (await fetch("/api/pages").then((response) => response.json())).pages;
for (const page of pages) {
  const node = button(page.title, () => selectPage(page));
  node.dataset.id = page.id;
  nav.appendChild(node);
}
selectPage(pages[0]);
fetch("/api/session", { headers: headers() }).then(async (response) => {
  if (response.ok) {
    renderState(await response.json());
  }
}).catch(() => {});
openSocket();
