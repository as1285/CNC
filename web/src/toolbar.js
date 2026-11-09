/** 顶部工具栏：软限位 / 安全模式 / 自动解锁判定，对齐桌面 main_window。 */

export const SOFT_ESTOP_ALARM_CODES = new Set([0, 3]);
export const AUTO_UNLOCK_COOLDOWN_SEC = 2;

export function dollarValueAsOn(raw) {
  const text = String(raw ?? "").trim();
  if (!text) {
    return null;
  }
  const number = Number(text);
  if (Number.isFinite(number)) {
    return number !== 0;
  }
  const low = text.toLowerCase();
  if (["on", "true", "yes", "开"].includes(low)) {
    return true;
  }
  if (["off", "false", "no", "关"].includes(low)) {
    return false;
  }
  return null;
}

export function statusWord(status) {
  const raw = String(status || "").trim();
  const idx = raw.indexOf(":");
  return (idx >= 0 ? raw.slice(0, idx) : raw).trim();
}

export function alarmCodeFromStatus(status, code = null) {
  if (code != null && code !== "") {
    const n = Number(code);
    if (Number.isFinite(n)) {
      return n;
    }
  }
  const raw = String(status || "").trim();
  const idx = raw.indexOf(":");
  if (idx < 0) {
    return null;
  }
  const rest = raw.slice(idx + 1).trim();
  const dash = rest.indexOf("-");
  const head = (dash >= 0 ? rest.slice(0, dash) : rest).trim();
  return /^\d+$/.test(head) ? Number(head) : null;
}

export function isSoftEstopAlarm(status, code = null) {
  if (statusWord(status).toLowerCase() !== "alarm") {
    return false;
  }
  let n = alarmCodeFromStatus(status, code);
  if (n == null) {
    n = 0;
  }
  return SOFT_ESTOP_ALARM_CODES.has(n);
}

export function shouldAutoUnlockOnStatus({
  enabled,
  prevStatus,
  status,
  code = null,
  prevCode = null,
  nowMono = 0,
  lastUnlockMono = 0,
  cooldownSec = AUTO_UNLOCK_COOLDOWN_SEC,
  unlockBusy = false,
  connected = true,
} = {}) {
  if (!enabled || unlockBusy || !connected) {
    return false;
  }
  if (!isSoftEstopAlarm(status, code)) {
    return false;
  }
  if (isSoftEstopAlarm(prevStatus, prevCode)) {
    return false;
  }
  if (lastUnlockMono && nowMono && (nowMono - lastUnlockMono) < cooldownSec) {
    return false;
  }
  return true;
}

export function toggleLabel(name, on) {
  if (on == null) {
    return `${name}:—`;
  }
  return `${name}:${on ? "开" : "关"}`;
}

/** 顶部刀号输入：对齐桌面 $200=N，合法范围 0–99。 */
export function parseToolNumber(raw) {
  const text = String(raw ?? "").trim();
  if (!/^-?\d+$/.test(text)) {
    return { ok: false, message: "刀号须为整数" };
  }
  const n = Math.max(0, Math.min(Number(text), 99));
  return { ok: true, value: n, command: `$200=${n}` };
}

export function parseQuickCommand(raw) {
  const command = String(raw ?? "").trim();
  if (!command) {
    return { ok: false, message: "请输入指令" };
  }
  return { ok: true, command };
}
