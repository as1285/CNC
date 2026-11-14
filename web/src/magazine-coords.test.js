import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULT_MAGAZINE_COORDS,
  MAGAZINE_OFFSETS_HORIZ,
  MAGAZINE_OFFSETS_VERT,
  buildMagazineFromTool1,
  computeMagazineCoordsFromTool1,
  formatMagazineCoordBatch,
  magazineRows,
  parseDollarLines,
  pickTool1Xyz,
} from "./magazine-coords.js";

test("默认刀库按 1 号刀换算后与出厂表一致", () => {
  const t1v = [DEFAULT_MAGAZINE_COORDS[210], DEFAULT_MAGAZINE_COORDS[211], DEFAULT_MAGAZINE_COORDS[212]];
  const t1h = [DEFAULT_MAGAZINE_COORDS[228], DEFAULT_MAGAZINE_COORDS[229], DEFAULT_MAGAZINE_COORDS[230]];
  const got = computeMagazineCoordsFromTool1(t1v, t1h);
  for (let param = 210; param <= 245; param += 1) {
    assert.ok(Math.abs(got[param] - DEFAULT_MAGAZINE_COORDS[param]) < 1e-9, String(param));
  }
  assert.deepEqual(MAGAZINE_OFFSETS_VERT[0], [0, 0, 0]);
  assert.deepEqual(MAGAZINE_OFFSETS_HORIZ[0], [0, 0, 0]);
  for (const [index, expectDx] of [0, 33, 66, 99, 132].entries()) {
    assert.ok(Math.abs(MAGAZINE_OFFSETS_HORIZ[index][0] - expectDx) < 1e-9);
  }
  const shifted = computeMagazineCoordsFromTool1(
    [t1v[0] + 1, t1v[1] - 2, t1v[2] + 3],
    [t1h[0] + 1, t1h[1] - 2, t1h[2] + 3],
  );
  assert.ok(Math.abs(shifted[213] - (DEFAULT_MAGAZINE_COORDS[213] + 1)) < 1e-9);
  assert.ok(Math.abs(shifted[231] - (DEFAULT_MAGAZINE_COORDS[231] + 1)) < 1e-9);
  const text = formatMagazineCoordBatch(got);
  assert.match(text, /\$210=-1\.736/);
  assert.match(text, /\$245=-40\.000/);
});

test("粘贴框里的 1 号刀优先于输入框，缺的朝向不生成", () => {
  const paste = { 210: -2.23366, 211: -31.55671, 212: -99.33 };
  const factory = {
    210: DEFAULT_MAGAZINE_COORDS[210],
    211: DEFAULT_MAGAZINE_COORDS[211],
    212: DEFAULT_MAGAZINE_COORDS[212],
  };
  assert.deepEqual(pickTool1Xyz([paste, factory], 210), [-2.23366, -31.55671, -99.33]);
  assert.deepEqual(pickTool1Xyz([{}, factory], 210), [
    DEFAULT_MAGAZINE_COORDS[210],
    DEFAULT_MAGAZINE_COORDS[211],
    DEFAULT_MAGAZINE_COORDS[212],
  ]);
  assert.equal(pickTool1Xyz([{}, {}], 210), null);
  const vertOnly = buildMagazineFromTool1(paste, {});
  assert.ok(vertOnly[210] != null && vertOnly[213] != null);
  assert.equal(vertOnly[228], undefined);
  assert.ok(Math.abs(vertOnly[213] - (-1.83366)) < 1e-5);
  assert.deepEqual(Object.keys(parseDollarLines("$209=1\n$210=-1.736\n$246=9\n", 210, 245)).map(Number), [210]);
  assert.equal(magazineRows(210, "竖着").length, 18);
  assert.equal(magazineRows(228, "横着")[0].param, 228);
});
