/**
 * 网页本机库。设备、收发、测试结论和参数快照写在 SQLite，不上传。
 */
import fs from "node:fs";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";

const EVENT_KEEP = 4000;
const RECORD_KEEP = 2000;
const TEXT_LIMIT = 4000;
const DETAIL_LIMIT = 8000;
const JSON_LIMIT = 200000;

export function shouldStoreRx(text) {
  const value = String(text || "").trim();
  if (!value) {
    return false;
  }
  if (/<Alarm\b/i.test(value)) {
    return true;
  }
  if (value.includes("MPos:") || /<(Ready|Idle|Moving|Homing|Run|Hold)\b/i.test(value)) {
    return false;
  }
  return true;
}

export function openStore(dbPath) {
  if (dbPath !== ":memory:") {
    fs.mkdirSync(path.dirname(dbPath), { recursive: true });
  }
  const db = new DatabaseSync(dbPath);
  db.exec(`
    CREATE TABLE IF NOT EXISTS devices (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      host TEXT NOT NULL,
      port INTEGER NOT NULL,
      label TEXT NOT NULL DEFAULT '',
      password TEXT NOT NULL DEFAULT '',
      last_seen_at TEXT NOT NULL,
      UNIQUE(host, port)
    );
    CREATE TABLE IF NOT EXISTS sessions (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      device_id INTEGER,
      host TEXT NOT NULL,
      port INTEGER NOT NULL,
      started_at TEXT NOT NULL,
      ended_at TEXT
    );
    CREATE TABLE IF NOT EXISTS events (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      session_id INTEGER,
      host TEXT NOT NULL DEFAULT '',
      page_id TEXT NOT NULL DEFAULT '',
      kind TEXT NOT NULL,
      level TEXT NOT NULL DEFAULT 'info',
      text TEXT NOT NULL,
      created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS records (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      host TEXT NOT NULL DEFAULT '',
      sn TEXT NOT NULL DEFAULT '',
      page_id TEXT NOT NULL DEFAULT '',
      title TEXT NOT NULL,
      result TEXT NOT NULL DEFAULT '',
      detail TEXT NOT NULL DEFAULT '',
      payload_json TEXT NOT NULL DEFAULT '{}',
      created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS snapshots (
      host TEXT NOT NULL,
      kind TEXT NOT NULL,
      body_json TEXT NOT NULL,
      saved_at TEXT NOT NULL,
      PRIMARY KEY (host, kind)
    );
  `);
  let writes = 0;
  let sessionId = null;

  function touch() {
    writes += 1;
    if (writes % 100 !== 0) {
      return;
    }
    db.prepare("DELETE FROM events WHERE id < COALESCE((SELECT id FROM events ORDER BY id DESC LIMIT 1 OFFSET ?), 0)").run(EVENT_KEEP - 1);
    db.prepare("DELETE FROM records WHERE id < COALESCE((SELECT id FROM records ORDER BY id DESC LIMIT 1 OFFSET ?), 0)").run(RECORD_KEEP - 1);
  }

  return {
    path: dbPath,
    saveDevice(input) {
      const host = cleanHost(input.host);
      const port = cleanPort(input.port);
      const label = clip(input.label, 80);
      const password = clip(input.password, 200);
      const seen = nowText();
      db.prepare(`
        INSERT INTO devices (host, port, label, password, last_seen_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(host, port) DO UPDATE SET
          label = CASE WHEN excluded.label != '' THEN excluded.label ELSE devices.label END,
          password = CASE WHEN excluded.password != '' THEN excluded.password ELSE devices.password END,
          last_seen_at = excluded.last_seen_at
      `).run(host, port, label, password, seen);
      return deviceByHost(db, host, port);
    },
    listDevices() {
      return db.prepare("SELECT id, host, port, label, password, last_seen_at FROM devices ORDER BY last_seen_at DESC, id DESC").all();
    },
    deleteDevice(id) {
      const info = db.prepare("DELETE FROM devices WHERE id = ?").run(Number(id));
      return info.changes > 0;
    },
    beginSession(host, port) {
      const keyHost = cleanHost(host);
      const keyPort = cleanPort(port);
      this.endSession();
      const device = deviceByHost(db, keyHost, keyPort);
      const started = nowText();
      const info = db.prepare(
        "INSERT INTO sessions (device_id, host, port, started_at) VALUES (?, ?, ?, ?)",
      ).run(device?.id ?? null, keyHost, keyPort, started);
      sessionId = Number(info.lastInsertRowid);
      this.addEvent({ host: keyHost, kind: "session", level: "info", text: `连接 ${keyHost}:${keyPort}` });
      return sessionId;
    },
    endSession() {
      if (!sessionId) {
        return;
      }
      const row = db.prepare("SELECT host, port FROM sessions WHERE id = ?").get(sessionId);
      db.prepare("UPDATE sessions SET ended_at = ? WHERE id = ? AND ended_at IS NULL").run(nowText(), sessionId);
      if (row) {
        this.addEvent({ host: row.host, kind: "session", level: "info", text: `断开 ${row.host}:${row.port}` });
      }
      sessionId = null;
    },
    addEvent(input) {
      const text = clip(input.text, TEXT_LIMIT);
      if (!text) {
        return null;
      }
      const info = db.prepare(`
        INSERT INTO events (session_id, host, page_id, kind, level, text, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
      `).run(
        sessionId,
        clip(input.host, 128),
        clip(input.page, 40),
        clip(input.kind || "log", 20),
        clip(input.level || "info", 20),
        text,
        nowText(),
      );
      touch();
      return Number(info.lastInsertRowid);
    },
    listEvents({ host = "", limit = 80 } = {}) {
      const size = clampLimit(limit, 200);
      if (host) {
        return db.prepare(
          "SELECT id, host, page_id, kind, level, text, created_at FROM events WHERE host = ? ORDER BY id DESC LIMIT ?",
        ).all(cleanHost(host), size);
      }
      return db.prepare(
        "SELECT id, host, page_id, kind, level, text, created_at FROM events ORDER BY id DESC LIMIT ?",
      ).all(size);
    },
    addRecord(input) {
      const title = clip(input.title, 120);
      if (!title) {
        throw new Error("记录标题为空");
      }
      const payload = clip(JSON.stringify(input.payload ?? {}), JSON_LIMIT);
      const info = db.prepare(`
        INSERT INTO records (host, sn, page_id, title, result, detail, payload_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
      `).run(
        clip(input.host, 128),
        clip(input.sn, 64),
        clip(input.page, 40),
        title,
        clip(input.result, 32),
        clip(input.detail, DETAIL_LIMIT),
        payload,
        nowText(),
      );
      touch();
      return Number(info.lastInsertRowid);
    },
    listRecords({ host = "", limit = 50 } = {}) {
      const size = clampLimit(limit, 200);
      const rows = host
        ? db.prepare("SELECT * FROM records WHERE host = ? ORDER BY id DESC LIMIT ?").all(cleanHost(host), size)
        : db.prepare("SELECT * FROM records ORDER BY id DESC LIMIT ?").all(size);
      return rows.map(recordRow);
    },
    saveSnapshot(input) {
      const host = cleanHost(input.host);
      const kind = cleanKind(input.kind);
      const body = clip(JSON.stringify(input.body ?? {}), JSON_LIMIT);
      const saved = nowText();
      db.prepare(`
        INSERT INTO snapshots (host, kind, body_json, saved_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(host, kind) DO UPDATE SET
          body_json = excluded.body_json,
          saved_at = excluded.saved_at
      `).run(host, kind, body, saved);
      return { host, kind, saved_at: saved };
    },
    readSnapshot(host, kind) {
      const row = db.prepare(
        "SELECT host, kind, body_json, saved_at FROM snapshots WHERE host = ? AND kind = ?",
      ).get(cleanHost(host), cleanKind(kind));
      if (!row) {
        return null;
      }
      return {
        host: row.host,
        kind: row.kind,
        saved_at: row.saved_at,
        body: JSON.parse(row.body_json),
      };
    },
  };
}

function deviceByHost(db, host, port) {
  return db.prepare(
    "SELECT id, host, port, label, password, last_seen_at FROM devices WHERE host = ? AND port = ?",
  ).get(host, port) || null;
}

function recordRow(row) {
  let payload = {};
  try {
    payload = JSON.parse(row.payload_json || "{}");
  } catch {
    payload = {};
  }
  return {
    id: row.id,
    host: row.host,
    sn: row.sn,
    page: row.page_id,
    title: row.title,
    result: row.result,
    detail: row.detail,
    payload,
    created_at: row.created_at,
  };
}

function cleanHost(host) {
  const value = String(host || "").trim();
  if (!value || value.length > 128) {
    throw new Error("设备地址无效");
  }
  return value;
}

function cleanPort(port) {
  const value = Number(port || 65002);
  if (!Number.isInteger(value) || value < 1 || value > 65535) {
    throw new Error("端口无效");
  }
  return value;
}

function cleanKind(kind) {
  const value = String(kind || "").trim();
  if (!["params", "firmware", "tool_coords"].includes(value)) {
    throw new Error("快照类型无效");
  }
  return value;
}

function clip(value, max) {
  return String(value ?? "").slice(0, max);
}

function clampLimit(limit, max) {
  const value = Number(limit || 50);
  if (!Number.isFinite(value)) {
    return 50;
  }
  return Math.min(max, Math.max(1, Math.floor(value)));
}

function nowText() {
  const date = new Date();
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}
