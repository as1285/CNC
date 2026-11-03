/** 对刀设置：读 $T 填坐标，回零先抬到机械 Z0，再走 XY，最后降 Z。 */

const SLOT_PARAMS = {
  1: [["$228", "$229", "$230"], ["$210", "$211", "$212"]],
  2: [["$231", "$232", "$233"], ["$213", "$214", "$215"]],
  3: [["$234", "$235", "$236"], ["$216", "$217", "$218"]],
  4: [["$237", "$238", "$239"], ["$219", "$220", "$221"]],
  5: [["$240", "$241", "$242"], ["$222", "$223", "$224"]],
};

const KEYS = ["T1", "T2", "T3", "T4", "T5", "tool_setting"];

export function toolSlotWriteParams(orientation, slot) {
  const pair = SLOT_PARAMS[slot];
  if (!pair) {
    return [];
  }
  return orientation === 0 ? pair[0] : pair[1];
}

export function toolSetterWriteParams(orientation) {
  return orientation === 0 ? ["$243", "$244", "$245"] : ["$225", "$226", "$227"];
}

export function applyToolSettingCoords(mapping, orientation) {
  const coords = {};
  for (const [rawNum, rawValue] of Object.entries(mapping || {})) {
    const num = Number(rawNum);
    const value = Number(rawValue);
    if (num >= 210 && num <= 245 && Number.isFinite(value)) {
      coords[num] = value;
    }
  }
  const start = orientation === 0 ? 228 : 210;
  const positions = {};
  KEYS.forEach((key, index) => {
    const base = start + index * 3;
    if (coords[base] == null || coords[base + 1] == null || coords[base + 2] == null) {
      return;
    }
    positions[key] = { x: coords[base], y: coords[base + 1], z: coords[base + 2] };
  });
  return positions;
}

export function toolSettingGoZeroCommands(x, y, z, key) {
  const moveZ = key === "tool_setting" ? Number(z) : Number(z) + 30;
  return [
    "M117",
    "G53 G90 G1 Z0 F1000",
    `G53 G90 G1 X${Number(x).toFixed(4)} Y${Number(y).toFixed(4)} F1000`,
    `G53 G90 G1 Z${moveZ.toFixed(4)} F1000`,
  ];
}

export function formatToolCoord(key, pos) {
  const name = key === "tool_setting" ? "对刀仪" : key;
  if (!pos) {
    return `${name} X: Y: Z:`;
  }
  return `${name} X:${pos.x} Y:${pos.y} Z:${pos.z}`;
}
