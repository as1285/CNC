/** 状态行、探针点和等待。供回零、分中和原理回归共用。 */

export function nowOf(io) {
  return typeof io.now === "function" ? io.now() : Date.now();
}

export function stopped(io) {
  return Boolean(io.stop?.requested || io.stop?.skip || io.stop?.itemAbort);
}

export async function waitSec(io, seconds) {
  if (stopped(io)) {
    return true;
  }
  let left = Math.max(0, Number(seconds) || 0);
  while (left > 0) {
    await io.sleep(Math.min(0.05, left) * 1000);
    left -= Math.min(0.05, left);
    if (stopped(io)) {
      return true;
    }
  }
  return false;
}

export function statusName(text) {
  const matched = String(text || "").match(/<([^>|]+)/);
  if (!matched) {
    return "";
  }
  return matched[1].split(":")[0].trim();
}

export function isIdle(text) {
  const name = statusName(text).toLowerCase();
  return name === "idle" || name === "ready";
}

export function isBusy(text) {
  const name = statusName(text).toLowerCase();
  return ["run", "jog", "homing", "home", "moving", "hold", "check"].includes(name);
}

export function alarmCode(text) {
  const matched = String(text || "").match(/alarm:\s*(\d+)/i);
  return matched ? Number(matched[1]) : null;
}

export function parseMpos(text) {
  const matched = String(text || "").match(/MPos:([^|>\r\n]+)/i);
  if (!matched) {
    return null;
  }
  const parts = matched[1].split(",").map((item) => Number(item.trim()));
  if (parts.length < 3 || parts.slice(0, 3).some((value) => !Number.isFinite(value))) {
    return null;
  }
  return parts;
}

export function parseProbe(text) {
  const found = [...String(text || "").matchAll(/\[PROBE:([^\]]+)\]/gi)];
  if (!found.length) {
    return null;
  }
  const nums = found[found.length - 1][1].split(",").map((part) => Number(part.trim().split(":")[0]));
  if (nums.length < 3 || nums.slice(0, 3).some((value) => !Number.isFinite(value))) {
    return null;
  }
  return { x: nums[0], y: nums[1], z: nums[2] };
}

export function parseDollars(text) {
  const out = {};
  for (const line of String(text || "").split(/\r?\n/)) {
    const matched = line.match(/\$(\d+)\s*=\s*([^\s<]+)/);
    if (matched) {
      out[Number(matched[1])] = Number(matched[2]);
    }
  }
  return out;
}

export async function waitIdle(io, timeoutSec, { allowAlarm = null } = {}) {
  const start = nowOf(io);
  let sawBusy = false;
  let last = "";
  while ((nowOf(io) - start) / 1000 < timeoutSec) {
    if (stopped(io)) {
      return { ok: false, detail: "已停止", text: last };
    }
    last = (await io.query()) || "";
    const code = alarmCode(last);
    if (code != null && code !== allowAlarm) {
      return { ok: false, detail: `Alarm:${code}`, text: last, alarm: code };
    }
    if (isBusy(last)) {
      sawBusy = true;
    }
    if (isIdle(last) && (sawBusy || nowOf(io) - start > 800)) {
      return { ok: true, detail: "Idle/Ready", text: last };
    }
    if (await waitSec(io, 0.2)) {
      return { ok: false, detail: "已停止", text: last };
    }
  }
  return { ok: false, detail: "等待空闲超时", text: last };
}

export async function waitProbe(io, timeoutSec) {
  const origin = io.mark?.() ?? 0;
  const start = nowOf(io);
  while ((nowOf(io) - start) / 1000 < timeoutSec) {
    if (stopped(io)) {
      return null;
    }
    const cached = io.since?.(origin) || "";
    const probed = parseProbe(cached);
    if (probed) {
      return probed;
    }
    const text = (await io.query()) || "";
    const fresh = parseProbe(text);
    if (fresh) {
      return fresh;
    }
    if (alarmCode(text) === 5 || alarmCode(cached) === 5) {
      return { alarm: 5 };
    }
    if (await waitSec(io, 0.15)) {
      return null;
    }
  }
  return null;
}
