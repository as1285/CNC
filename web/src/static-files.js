/**
 * 静态资源：读进内存并压缩，靠 ETag 判断有没有变。
 * 浏览器每次只问一句“变了没”，没变就不重复下载；改了文件刷新即生效，不用重启服务。
 */
import crypto from "node:crypto";
import fs from "node:fs";
import zlib from "node:zlib";

const TYPES = {
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".html": "text/html; charset=utf-8",
};

const cache = new Map();

function extensionOf(file) {
  return file.slice(file.lastIndexOf("."));
}

function load(file) {
  let stat;
  try {
    stat = fs.statSync(file);
  } catch {
    cache.delete(file);
    return null;
  }
  if (!stat.isFile()) {
    return null;
  }
  const cached = cache.get(file);
  if (cached && cached.mtimeMs === stat.mtimeMs && cached.size === stat.size) {
    return cached;
  }
  const raw = fs.readFileSync(file);
  const entry = {
    mtimeMs: stat.mtimeMs,
    size: stat.size,
    raw,
    gzip: zlib.gzipSync(raw),
    etag: `"${crypto.createHash("sha1").update(raw).digest("base64url")}"`,
    type: TYPES[extensionOf(file)] || "application/octet-stream",
  };
  cache.set(file, entry);
  return entry;
}

/** 发送文件；文件不存在时返回 false，由调用方回 404。 */
export function sendFile(req, res, file) {
  const entry = load(file);
  if (!entry) {
    return false;
  }
  const head = {
    "Content-Type": entry.type,
    "Cache-Control": "no-cache",
    "X-Content-Type-Options": "nosniff",
    ETag: entry.etag,
    Vary: "Accept-Encoding",
  };
  const known = String(req.headers["if-none-match"] || "").split(",").map((item) => item.trim().replace(/^W\//, ""));
  if (known.includes(entry.etag)) {
    res.writeHead(304, head);
    res.end();
    return true;
  }
  const zipped = /\bgzip\b/.test(String(req.headers["accept-encoding"] || ""));
  const body = zipped ? entry.gzip : entry.raw;
  if (zipped) {
    head["Content-Encoding"] = "gzip";
  }
  head["Content-Length"] = body.length;
  res.writeHead(200, head);
  res.end(body);
  return true;
}
