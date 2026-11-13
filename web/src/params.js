/**
 * 海外重点参数核对、一键恢复，以及 $27 变化时同步刀库 X/Y。
 * 数值规则与 core/machine_param_settings.py 一致。
 */

export const OVERSEAS = [
  { num: 27, prod: "3", summary: "复位返回行程" },
  { num: 36, prod: "60", summary: "探针下移补充步数" },
  { num: 51, prod: "0", summary: "启用换刀前吹渣" },
  { num: 53, prod: "0", summary: "换刀 RFID 检查" },
  { num: 54, prod: "0", summary: "启用加工时对对刀仪吹渣" },
  { num: 56, prod: "4000", summary: "紧刀补偿" },
  { num: 57, prod: "0", summary: "启用加工时对刀检查" },
  { num: 59, prod: "1", summary: "启用还刀去对刀仪检查" },
  { num: 61, prod: "1", summary: "螺杆电机类型" },
  { num: 64, prod: "6000", summary: "松刀补偿" },
  { num: 255, prod: "2", summary: "主轴电机厂商" },
];

export const HOMING_PULLBACK_PARAM = 27;

export function magazineXyParamNums() {
  const nums = [];
  for (const start of [210, 228]) {
    for (let slot = 0; slot < 6; slot += 1) {
      const base = start + slot * 3;
      nums.push(base, base + 1);
    }
  }
  return nums;
}

export function valuesEqual(actual, expected) {
  const left = settingValue(actual);
  const right = settingValue(expected);
  if (!left || !right || left === "—" || right === "—") {
    return false;
  }
  if (left === right) {
    return true;
  }
  const a = Number(left);
  const b = Number(right);
  return Number.isFinite(a) && Number.isFinite(b) && a === b;
}

export function diffOverseas(values) {
  const diffs = [];
  for (const row of OVERSEAS) {
    const raw = values?.[row.num];
    const actual = settingValue(raw);
    if (!actual || actual === "—") {
      diffs.push({ ...row, actual: "未读到" });
      continue;
    }
    if (!valuesEqual(actual, row.prod)) {
      diffs.push({ ...row, actual });
    }
  }
  return diffs;
}

export function restorePending(values) {
  const pending = [];
  for (const row of OVERSEAS) {
    const actual = settingValue(values?.[row.num]);
    if (actual && actual !== "—" && valuesEqual(actual, row.prod)) {
      continue;
    }
    pending.push([row.num, row.prod]);
  }
  return pending;
}

export function homingPullbackDelta(oldPullback, newPullback) {
  const oldText = settingValue(oldPullback);
  const newText = settingValue(newPullback);
  if (!oldText || !newText || oldText === "—" || newText === "—") {
    return null;
  }
  const oldValue = Number(oldText);
  const newValue = Number(newText);
  if (!Number.isFinite(oldValue) || !Number.isFinite(newValue) || oldValue === newValue) {
    return null;
  }
  return newValue - oldValue;
}

export function shiftMagazineXy(values, oldPullback, newPullback) {
  const delta = homingPullbackDelta(oldPullback, newPullback);
  if (delta == null) {
    return { updates: [], missing: [] };
  }
  const updates = [];
  const missing = [];
  for (const num of magazineXyParamNums()) {
    const actual = settingValue(values?.[num]);
    if (!actual || actual === "—") {
      missing.push(num);
      continue;
    }
    const formatted = formatShifted(actual, delta);
    if (formatted == null) {
      missing.push(num);
      continue;
    }
    updates.push([num, formatted]);
  }
  return { updates, missing };
}

export function pullbackNote(oldPullback, newPullback, updates, missing) {
  const delta = homingPullbackDelta(oldPullback, newPullback);
  if (delta == null) {
    if (newPullback && !settingValue(oldPullback)) {
      return "未读到当前 $27，刀库坐标不会跟随调整。请先查询机器参数。";
    }
    return "";
  }
  const amount = trimNumber(Math.abs(delta));
  const verb = delta < 0 ? "减" : "加";
  let note = `$27 由 ${oldPullback} 改为 ${newPullback}，刀库竖着和横着的 1–5 号刀、对刀仪 X/Y 将各${verb} ${amount}（${updates.length} 项）。`;
  if (missing.length) {
    note += ` 有 ${missing.length} 项坐标未读到，这些不会改。`;
  }
  return note;
}

function settingValue(value) {
  return String(value ?? "").trim();
}

function formatShifted(original, delta) {
  const oldValue = Number(settingValue(original));
  if (!Number.isFinite(oldValue)) {
    return null;
  }
  const text = settingValue(original);
  const dot = text.indexOf(".");
  const fraction = dot >= 0 ? text.length - dot - 1 : 0;
  const places = Math.max(fraction, 3);
  return (oldValue + delta).toFixed(places);
}

function trimNumber(value) {
  return String(value).replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, "");
}
