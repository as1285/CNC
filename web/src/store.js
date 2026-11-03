/**
 * 网页记录库存 MySQL。设备、收发、测试结论和参数快照不写在网页进程里。
 */
import mysql from "mysql2/promise";

const EVENT_KEEP = 4000;
const RECORD_KEEP = 2000;
const TEXT_LIMIT = 4000;
const DETAIL_LIMIT = 8000;
const JSON_LIMIT = 200000;

const SCHEMA = `
CREATE TABLE IF NOT EXISTS devices (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  host VARCHAR(128) NOT NULL,
  port INT NOT NULL,
  label VARCHAR(80) NOT NULL DEFAULT '',
  password VARCHAR(200) NOT NULL DEFAULT '',
  last_seen_at CHAR(19) NOT NULL,
  UNIQUE KEY uk_devices_host_port (host, port)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sessions (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  device_id BIGINT NULL,
  host VARCHAR(128) NOT NULL,
  port INT NOT NULL,
  started_at CHAR(19) NOT NULL,
  ended_at CHAR(19) NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS events (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  session_id BIGINT NULL,
  host VARCHAR(128) NOT NULL DEFAULT '',
  page_id VARCHAR(40) NOT NULL DEFAULT '',
  kind VARCHAR(20) NOT NULL,
  level VARCHAR(20) NOT NULL DEFAULT 'info',
  text VARCHAR(4000) NOT NULL,
  created_at CHAR(19) NOT NULL,
  KEY idx_events_host (host, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS records (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  host VARCHAR(128) NOT NULL DEFAULT '',
  sn VARCHAR(64) NOT NULL DEFAULT '',
  page_id VARCHAR(40) NOT NULL DEFAULT '',
  title VARCHAR(120) NOT NULL,
  result VARCHAR(32) NOT NULL DEFAULT '',
  detail TEXT NOT NULL,
  payload_json MEDIUMTEXT NOT NULL,
  created_at CHAR(19) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS snapshots (
  host VARCHAR(128) NOT NULL,
  kind VARCHAR(32) NOT NULL,
  body_json MEDIUMTEXT NOT NULL,
  saved_at CHAR(19) NOT NULL,
  PRIMARY KEY (host, kind)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
`;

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

export function openStore(options = {}) {
  const settings = normalizeMysql(options);
  let pool = null;
  let pending = null;
  let writes = 0;
  let sessionId = null;

  async function ready() {
    if (!pending) {
      pending = init().catch((err) => {
        pending = null;
        throw err;
      });
    }
    return pending;
  }

  async function init() {
    let admin;
    try {
      admin = await mysql.createConnection({
        host: settings.host,
        port: settings.port,
        user: settings.user,
        password: settings.password,
      });
      await admin.query(
        `CREATE DATABASE IF NOT EXISTS \`${settings.database}\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci`,
      );
    } catch (err) {
      throw new Error(mysqlMessage(err, settings));
    } finally {
      if (admin) {
        await admin.end().catch(() => {});
      }
    }
    pool = mysql.createPool({
      host: settings.host,
      port: settings.port,
      user: settings.user,
      password: settings.password,
      database: settings.database,
      waitForConnections: true,
      connectionLimit: 8,
      charset: "utf8mb4",
      dateStrings: true,
    });
    await pool.query("SET NAMES utf8mb4");
    for (const statement of SCHEMA.split(";").map((item) => item.trim()).filter(Boolean)) {
      await pool.query(statement);
    }
  }

  async function query(sql, params = []) {
    await ready();
    const [rows] = await pool.query(sql, params);
    return rows;
  }

  function touch() {
    writes += 1;
    if (writes % 100 !== 0) {
      return;
    }
    query(
      "DELETE FROM events WHERE id < IFNULL((SELECT id FROM (SELECT id FROM events ORDER BY id DESC LIMIT 1 OFFSET ?) AS kept), 0)",
      [EVENT_KEEP - 1],
    ).catch(() => {});
    query(
      "DELETE FROM records WHERE id < IFNULL((SELECT id FROM (SELECT id FROM records ORDER BY id DESC LIMIT 1 OFFSET ?) AS kept), 0)",
      [RECORD_KEEP - 1],
    ).catch(() => {});
  }

  return {
    settings,
    ready,
    async close() {
      if (pool) {
        await pool.end();
        pool = null;
      }
      pending = null;
    },
    async saveDevice(input) {
      const host = cleanHost(input.host);
      const port = cleanPort(input.port);
      const label = clip(input.label, 80);
      const password = clip(input.password, 200);
      const seen = nowText();
      await query(
        `INSERT INTO devices (host, port, label, password, last_seen_at)
         VALUES (?, ?, ?, ?, ?)
         ON DUPLICATE KEY UPDATE
           label = IF(VALUES(label) != '', VALUES(label), label),
           password = IF(VALUES(password) != '', VALUES(password), password),
           last_seen_at = VALUES(last_seen_at)`,
        [host, port, label, password, seen],
      );
      return deviceByHost(query, host, port);
    },
    async listDevices() {
      const rows = await query(
        "SELECT id, host, port, label, password, last_seen_at FROM devices ORDER BY last_seen_at DESC, id DESC",
      );
      return rows.map((row) => ({
        ...row,
        id: Number(row.id),
        port: Number(row.port),
        last_seen_at: formatTime(row.last_seen_at),
      }));
    },
    async deleteDevice(id) {
      const info = await query("DELETE FROM devices WHERE id = ?", [Number(id)]);
      return info.affectedRows > 0;
    },
    async beginSession(host, port) {
      const keyHost = cleanHost(host);
      const keyPort = cleanPort(port);
      await this.endSession();
      const device = await deviceByHost(query, keyHost, keyPort);
      const info = await query(
        "INSERT INTO sessions (device_id, host, port, started_at) VALUES (?, ?, ?, ?)",
        [device?.id ?? null, keyHost, keyPort, nowText()],
      );
      sessionId = Number(info.insertId);
      await this.addEvent({ host: keyHost, kind: "session", level: "info", text: `连接 ${keyHost}:${keyPort}` });
      return sessionId;
    },
    async endSession() {
      if (!sessionId) {
        return;
      }
      const rows = await query("SELECT host, port FROM sessions WHERE id = ?", [sessionId]);
      await query("UPDATE sessions SET ended_at = ? WHERE id = ? AND ended_at IS NULL", [nowText(), sessionId]);
      const row = rows[0];
      const closing = sessionId;
      sessionId = null;
      if (row) {
        await this.addEvent({ host: row.host, kind: "session", level: "info", text: `断开 ${row.host}:${row.port}`, session: closing });
      }
    },
    async addEvent(input) {
      const text = clip(input.text, TEXT_LIMIT);
      if (!text) {
        return null;
      }
      const info = await query(
        `INSERT INTO events (session_id, host, page_id, kind, level, text, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?)`,
        [
          input.session ?? sessionId,
          clip(input.host, 128),
          clip(input.page, 40),
          clip(input.kind || "log", 20),
          clip(input.level || "info", 20),
          text,
          nowText(),
        ],
      );
      touch();
      return Number(info.insertId);
    },
    async listEvents({ host = "", limit = 80 } = {}) {
      const size = clampLimit(limit, 200);
      if (String(host || "").trim()) {
        return query(
          "SELECT id, host, page_id, kind, level, text, created_at FROM events WHERE host = ? ORDER BY id DESC LIMIT ?",
          [cleanHost(host), size],
        );
      }
      return query(
        "SELECT id, host, page_id, kind, level, text, created_at FROM events ORDER BY id DESC LIMIT ?",
        [size],
      );
    },
    async addRecord(input) {
      const title = clip(input.title, 120);
      if (!title) {
        throw new Error("记录标题为空");
      }
      const info = await query(
        `INSERT INTO records (host, sn, page_id, title, result, detail, payload_json, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
        [
          clip(input.host, 128),
          clip(input.sn, 64),
          clip(input.page, 40),
          title,
          clip(input.result, 32),
          clip(input.detail, DETAIL_LIMIT),
          clip(JSON.stringify(input.payload ?? {}), JSON_LIMIT),
          nowText(),
        ],
      );
      touch();
      return Number(info.insertId);
    },
    async listRecords({ host = "", limit = 50 } = {}) {
      const size = clampLimit(limit, 200);
      const rows = String(host || "").trim()
        ? await query("SELECT * FROM records WHERE host = ? ORDER BY id DESC LIMIT ?", [cleanHost(host), size])
        : await query("SELECT * FROM records ORDER BY id DESC LIMIT ?", [size]);
      return rows.map(recordRow);
    },
    async saveSnapshot(input) {
      const host = cleanHost(input.host);
      const kind = cleanKind(input.kind);
      const saved = nowText();
      await query(
        `INSERT INTO snapshots (host, kind, body_json, saved_at)
         VALUES (?, ?, ?, ?)
         ON DUPLICATE KEY UPDATE body_json = VALUES(body_json), saved_at = VALUES(saved_at)`,
        [host, kind, clip(JSON.stringify(input.body ?? {}), JSON_LIMIT), saved],
      );
      return { host, kind, saved_at: saved };
    },
    async readSnapshot(host, kind) {
      const rows = await query(
        "SELECT host, kind, body_json, saved_at FROM snapshots WHERE host = ? AND kind = ?",
        [cleanHost(host), cleanKind(kind)],
      );
      const row = rows[0];
      if (!row) {
        return null;
      }
      return {
        host: row.host,
        kind: row.kind,
        saved_at: formatTime(row.saved_at),
        body: parseJson(row.body_json),
      };
    },
  };
}

async function deviceByHost(query, host, port) {
  const rows = await query(
    "SELECT id, host, port, label, password, last_seen_at FROM devices WHERE host = ? AND port = ?",
    [host, port],
  );
  const row = rows[0];
  if (!row) {
    return null;
  }
  return { ...row, id: Number(row.id), port: Number(row.port), last_seen_at: formatTime(row.last_seen_at) };
}

function recordRow(row) {
  return {
    id: Number(row.id),
    host: row.host,
    sn: row.sn,
    page: row.page_id,
    title: row.title,
    result: row.result,
    detail: row.detail,
    payload: parseJson(row.payload_json),
    created_at: formatTime(row.created_at),
  };
}

export function normalizeMysql(options = {}) {
  const database = String(options.database || "cnc_screen").trim();
  if (!/^[A-Za-z0-9_]+$/.test(database)) {
    throw new Error("MySQL 库名只能包含字母、数字和下划线");
  }
  const port = Number(options.port || 3306);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error("MySQL 端口无效");
  }
  return {
    host: String(options.host || "127.0.0.1").trim() || "127.0.0.1",
    port,
    user: String(options.user || "root").trim() || "root",
    password: String(options.password ?? ""),
    database,
  };
}

function mysqlMessage(err, settings) {
  const code = err?.code || "";
  if (code === "ECONNREFUSED" || code === "ENOTFOUND" || code === "ETIMEDOUT") {
    return `连不上 MySQL ${settings.host}:${settings.port}。请先启动数据库，并在 web/config.json 填写 mysql 账号`;
  }
  if (code === "ER_ACCESS_DENIED_ERROR") {
    return `MySQL 拒绝了 ${settings.user}@${settings.host}。请检查 web/config.json 里的 mysql 密码`;
  }
  return err?.message || "MySQL 连接失败";
}

function parseJson(value) {
  try {
    return JSON.parse(String(value || "{}"));
  } catch {
    return {};
  }
}

function formatTime(value) {
  if (value instanceof Date) {
    const pad = (part) => String(part).padStart(2, "0");
    return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())} ${pad(value.getHours())}:${pad(value.getMinutes())}:${pad(value.getSeconds())}`;
  }
  return String(value ?? "");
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
  return formatTime(new Date());
}
