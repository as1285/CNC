/** $V 与小屏 REPORT_SN_HWVERSION 解析。字段名与桌面固件版本页一致。 */

export const MCU_ROWS = [
  ["主控", "main-version", "main-hwd"],
  ["刀库", "magazine_tool-version", "magazine_tool-hwd"],
  ["副控", "vice-version", "vice-hwd"],
  ["主轴端板", "spindle_end-version", "spindle_end-hwd"],
  ["第四轴", "extended-axis-version", "extended-axis-hwd"],
  ["电动虎钳", "extended-vise-version", "extended-vise-hwd"],
  ["手轮", "handwheel-version", "handwheel-hwd"],
];

export function parseVersionReport(text) {
  const source = String(text || "");
  const out = {};
  const pattern = /([A-Za-z0-9_-]+-(?:version|hwd))\s*:\s*([^,\]|]+)/gi;
  for (const match of source.matchAll(pattern)) {
    out[match[1].toLowerCase()] = match[2].trim();
  }
  if (!out["main-version"]) {
    const plain = source.match(/(?<![A-Za-z0-9_-])version\s*:\s*([^,\]|]+)/i);
    if (plain) {
      out["main-version"] = plain[1].trim();
    }
  }
  return out;
}

export function parseReportSn(text) {
  const source = String(text || "");
  if (!source.includes("REPORT_SN_HWVERSION")) {
    return null;
  }
  const start = source.indexOf("{");
  const end = source.lastIndexOf("}");
  if (start < 0 || end <= start) {
    return null;
  }
  let data;
  try {
    data = JSON.parse(source.slice(start, end + 1));
  } catch {
    return null;
  }
  if (!data || typeof data !== "object") {
    return null;
  }
  const hw = String(data.boardHwVersion || data.board_hw_version || "").trim();
  const sn = String(data.sn || data.SN || "").trim();
  if (!hw && !sn) {
    return null;
  }
  return { hw, sn };
}

export function mcuLine(title, fw, hw) {
  return `${title}：固件版本 ${fw || "未读取"}，硬件版本 ${hw || "未读取"}`;
}
