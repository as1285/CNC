const hostInput = document.querySelector("#host");
const passwordInput = document.querySelector("#password");
const portInput = document.querySelector("#port");
const tokenInput = document.querySelector("#token");
const tokenField = document.querySelector("#token-field");
const statusNode = document.querySelector("#status");
const logNode = document.querySelector("#log");
const commandInput = document.querySelector("#command");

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
  if (state.connected) {
    statusNode.textContent = `已连接 ${state.host}:${state.port}`;
  } else {
    statusNode.textContent = "未连接";
  }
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

async function refreshSession() {
  const response = await fetch("/api/session", { headers: headers() });
  if (!response.ok) {
    return;
  }
  renderState(await response.json());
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
  commandInput.value = "$X";
  document.querySelector("#send").click();
});

document.querySelector("#query").addEventListener("click", () => {
  commandInput.value = "?";
  document.querySelector("#send").click();
});

document.querySelector("#send").addEventListener("click", async () => {
  try {
    await post("/api/command", { command: commandInput.value });
  } catch (err) {
    appendLog(err.message, "warning");
  }
});

function openSocket() {
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  const value = encodeURIComponent(token());
  const socket = new WebSocket(`${protocol}://${location.host}/ws?token=${value}`);
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "state") {
      renderState(message);
      return;
    }
    if (message.type === "rx") {
      appendLog(message.text, "info");
      return;
    }
    if (message.type === "log") {
      appendLog(message.text, message.level);
    }
  });
  socket.addEventListener("close", () => {
    setTimeout(openSocket, 1500);
  });
}

fetch("/api/meta")
  .then((response) => response.json())
  .then((meta) => {
    tokenField.hidden = !meta.needToken;
    refreshSession().catch(() => {});
    openSocket();
  })
  .catch((err) => appendLog(err.message, "warning"));
