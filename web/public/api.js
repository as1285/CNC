/** 接口请求：统一带访问口令；口令不对时弹框重填，不让页面静默失灵。 */

const TOKEN_KEY = "screen-web-token";
const dialog = document.querySelector("#token-dialog");
const tokenInput = document.querySelector("#access-token");
const tokenHint = document.querySelector("#token-hint");

export function accessToken() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function headers() {
  const token = accessToken();
  return {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Bearer ${encodeURIComponent(token)}` } : {}),
  };
}

export function askToken() {
  if (dialog.open) {
    return;
  }
  tokenHint.textContent = accessToken()
    ? "口令不正确，请重新填写。"
    : "这台服务设置了访问口令，填写后才能联调。";
  dialog.showModal();
}

// 不填口令什么也做不了，Esc 关掉只会留下一个失灵的页面
dialog.addEventListener("cancel", (event) => event.preventDefault());
document.querySelector("#token-form").addEventListener("submit", (event) => {
  event.preventDefault();
  localStorage.setItem(TOKEN_KEY, tokenInput.value.trim());
  location.reload();
});

export async function apiFetch(url, options = {}) {
  let response;
  try {
    response = await fetch(url, { ...options, headers: { ...headers(), ...options.headers } });
  } catch {
    throw new Error("网页服务没有响应，请确认服务在运行、网络已连通");
  }
  if (response.status === 401) {
    askToken();
  }
  return response;
}

export async function post(url, body) {
  const response = await apiFetch(url, { method: "POST", body: JSON.stringify(body || {}) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.ok === false) {
    throw new Error(data.message || "请求失败");
  }
  return data;
}
