import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { loadGrpcService } from "./screen-link.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

test("proto 能加载 GrpcData", () => {
  assert.equal(typeof loadGrpcService(), "function");
});

test("网页源码不引用桌面程序", () => {
  const files = [
    ...walk(path.join(ROOT, "src")),
    ...walk(path.join(ROOT, "public")),
  ];
  const banned = ["PySide6", "ui/modules", "main.py", "CNC4TestTool"];
  for (const file of files) {
    const text = fs.readFileSync(file, "utf8");
    for (const word of banned) {
      assert.equal(text.includes(word), false, `${path.basename(file)} 含有 ${word}`);
    }
  }
});

function walk(dir) {
  const found = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      found.push(...walk(full));
    } else if (entry.name.endsWith(".js") && !entry.name.endsWith(".test.js")) {
      found.push(full);
    }
  }
  return found;
}
