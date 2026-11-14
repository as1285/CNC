/** 刀库坐标：$210–$245 默认表、相对 1 号刀偏置与换算。与 utils/magazine_coords.py 一致。 */

export const DEFAULT_MAGAZINE_COORDS_BATCH = `$210=-1.736
$211=-31.561
$212=-106.000
$213=-1.336
$214=-65.161
$215=-106.000
$216=-1.436
$217=-97.561
$218=-106.000
$219=-1.336
$220=-130.900
$221=-106.000
$222=-1.536
$223=-163.500
$224=-106.000
$225=-11.836
$226=-3.000
$227=-42.813
$228=-155.180
$229=-12.550
$230=-100.570
$231=-122.180
$232=-12.550
$233=-100.570
$234=-89.180
$235=-12.550
$236=-100.570
$237=-56.180
$238=-12.550
$239=-100.570
$240=-23.180
$241=-12.550
$242=-100.570
$243=-185.000
$244=-21.990
$245=-40.000
`;

const SLOT_NAMES = ["1号刀", "2号刀", "3号刀", "4号刀", "5号刀", "对刀仪"];

export const BASIC_TOOL_ROWS = [
  { param: 200, label: "当前刀号", value: "0" },
  { param: 201, label: "刀长", value: "0" },
  { param: 202, label: "对刀时Z值", value: "0" },
];

const LINE_RE = /^\s*\$(\d{1,4})\s*=\s*([^\r\n#]+?)\s*$/gm;

export function parseDollarLines(text, min, max) {
  const out = {};
  for (const match of String(text || "").matchAll(LINE_RE)) {
    const param = Number(match[1]);
    const raw = match[2].trim();
    if (param < min || param > max || !raw) {
      continue;
    }
    out[param] = raw;
  }
  return out;
}

export function parseMagazineCoordBatch(text) {
  const out = {};
  for (const [param, raw] of Object.entries(parseDollarLines(text, 210, 245))) {
    const value = Number(raw);
    if (Number.isFinite(value)) {
      out[Number(param)] = value;
    }
  }
  return out;
}

function magazineSlotXyz(coords, start, slot) {
  const base = start + slot * 3;
  return [coords[base], coords[base + 1], coords[base + 2]];
}

function magazineOffsetsFromTool1(coords, start) {
  const base = magazineSlotXyz(coords, start, 0);
  const offsets = [];
  for (let slot = 0; slot < 6; slot += 1) {
    const xyz = magazineSlotXyz(coords, start, slot);
    offsets.push([xyz[0] - base[0], xyz[1] - base[1], xyz[2] - base[2]]);
  }
  return offsets;
}

export const DEFAULT_MAGAZINE_COORDS = parseMagazineCoordBatch(DEFAULT_MAGAZINE_COORDS_BATCH);
export const MAGAZINE_OFFSETS_VERT = magazineOffsetsFromTool1(DEFAULT_MAGAZINE_COORDS, 210);
export const MAGAZINE_OFFSETS_HORIZ = magazineOffsetsFromTool1(DEFAULT_MAGAZINE_COORDS, 228);

export function pickTool1Xyz(sources, start) {
  const need = [start, start + 1, start + 2];
  for (const src of sources || []) {
    if (!src) {
      continue;
    }
    if (!need.every((param) => src[param] != null && src[param] !== "")) {
      continue;
    }
    const xyz = need.map((param) => Number(src[param]));
    if (xyz.every((value) => Number.isFinite(value))) {
      return xyz;
    }
  }
  return null;
}

export function computeMagazineCoordsFromTool1(t1Vert, t1Horiz, offsetsVert = MAGAZINE_OFFSETS_VERT, offsetsHoriz = MAGAZINE_OFFSETS_HORIZ) {
  const out = {};
  if (t1Vert) {
    offsetsVert.forEach(([dx, dy, dz], slot) => {
      const base = 210 + slot * 3;
      out[base] = t1Vert[0] + dx;
      out[base + 1] = t1Vert[1] + dy;
      out[base + 2] = t1Vert[2] + dz;
    });
  }
  if (t1Horiz) {
    offsetsHoriz.forEach(([dx, dy, dz], slot) => {
      const base = 228 + slot * 3;
      out[base] = t1Horiz[0] + dx;
      out[base + 1] = t1Horiz[1] + dy;
      out[base + 2] = t1Horiz[2] + dz;
    });
  }
  return out;
}

export function buildMagazineFromTool1(paste, entries) {
  const t1Vert = pickTool1Xyz([paste, entries], 210);
  const t1Horiz = pickTool1Xyz([paste, entries], 228);
  if (!t1Vert && !t1Horiz) {
    return null;
  }
  const coords = computeMagazineCoordsFromTool1(t1Vert, t1Horiz);
  return Object.keys(coords).length ? coords : null;
}

export function formatMagazineCoordBatch(coords) {
  const lines = [];
  for (let param = 210; param <= 245; param += 1) {
    const value = Number(coords?.[param]);
    if (!Number.isFinite(value)) {
      continue;
    }
    lines.push(`$${param}=${value.toFixed(3)}`);
  }
  return lines.length ? `${lines.join("\n")}\n` : "";
}

export function mergedMagazineFloats(entries, paste, computed) {
  return { ...(entries || {}), ...(paste || {}), ...(computed || {}) };
}

export function floatsFromAssignments(map) {
  const out = {};
  for (const [key, raw] of Object.entries(map || {})) {
    const value = Number(raw);
    if (Number.isFinite(value)) {
      out[Number(key)] = value;
    }
  }
  return out;
}

export function magazineRows(start, orientation) {
  const rows = [];
  for (let slot = 0; slot < SLOT_NAMES.length; slot += 1) {
    const xyz = magazineSlotXyz(DEFAULT_MAGAZINE_COORDS, start, slot);
    let param = start + slot * 3;
    for (let axis = 0; axis < 3; axis += 1) {
      rows.push({
        param,
        label: `刀库${orientation}·${SLOT_NAMES[slot]}${"XYZ"[axis]}坐标`,
        value: Number(xyz[axis]).toFixed(3),
      });
      param += 1;
    }
  }
  return rows;
}
