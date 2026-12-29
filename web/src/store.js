/**
 * 网页记录库存 MySQL。设备、收发、测试结论和参数快照不写在网页进程里。
 */
import mysql from "mysql2/promise";

const EVENT_KEEP = 4000;
const RECORD_KEEP = 2000;
const TEXT_LIMIT = 4000;
const DETAIL_LIMIT = 8000;
const JSON_LIMIT = 200000;
/** 连不上数据库后，这段时间内直接报错，不再每次都等一轮连接超时。 */
const RETRY_AFTER_MS = 5000;

const SCHEMA = `
CREATE TABLE IF NOT EXISTS devices (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  host VARCHAR(128) NOT NULL,
  port INT NOT NULL,
  label VARCHAR(80) NOT NULL DEFAULT '',
  password VARCHAR(200) NOT NULL DEFAULT '',
  sn VARCHAR(64) NOT NULL DEFAULT '',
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

CREATE TABLE IF NOT EXISTS cloud_queries (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  sn VARCHAR(64) NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT '',
  message VARCHAR(500) NOT NULL DEFAULT '',
  versions_json MEDIUMTEXT NOT NULL,
  created_at CHAR(19) NOT NULL,
  KEY idx_cloud_queries_sn (sn, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS page_data (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  page_id VARCHAR(40) NOT NULL,
  host VARCHAR(128) NOT NULL DEFAULT '',
  kind VARCHAR(40) NOT NULL DEFAULT 'note',
  title VARCHAR(120) NOT NULL DEFAULT '',
  body_json MEDIUMTEXT NOT NULL,
  created_at CHAR(19) NOT NULL,
  KEY idx_page_data_page (page_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cloud_compares (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  prefix VARCHAR(32) NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT '',
  total INT NOT NULL DEFAULT 0,
  checked INT NOT NULL DEFAULT 0,
  matched INT NOT NULL DEFAULT 0,
  failed_count INT NOT NULL DEFAULT 0,
  not_found_count INT NOT NULL DEFAULT 0,
  message VARCHAR(500) NOT NULL DEFAULT '',
  mismatched_sns MEDIUMTEXT NOT NULL,
  detail_text MEDIUMTEXT NOT NULL,
  expected_json TEXT NOT NULL,
  created_at CHAR(19) NOT NULL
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

async function endPool(pool) {
  if (!pool) {
    return;
  }
  const force = () => {
    const raw = pool.pool || pool;
    for (const list of [raw._allConnections, raw._freeConnections]) {
      if (!list) {
        continue;
      }
      for (const conn of [...list]) {
        try {
          (conn.connection || conn).destroy();
        } catch {
          /* 连接可能已经断开 */
        }
      }
    }
  };
  const timer = setTimeout(force, 800);
  try {
    await pool.end();
  } catch {
    force();
  } finally {
    clearTimeout(timer);
  }
}

export function openStore(options = {}) {
  const settings = normalizeMysql(options);
  let pool = null;
  let pending = null;
  let writes = 0;
  let sessionId = null;
  let closed = false;
  let failed = null;
  let failedAt = 0;

  async function ready() {
    if (closed) {
      throw new Error("库存已关闭");
    }
    if (!pending) {
      if (failed && Date.now() - failedAt < RETRY_AFTER_MS) {
        throw failed;
      }
      pending = init().catch((err) => {
        pending = null;
        failed = err;
        failedAt = Date.now();
        throw err;
      });
    }
    return pending;
  }

  async function init() {
    if (closed) {
      throw new Error("库存已关闭");
    }
    const created = await openMysqlPool(settings);
    if (closed) {
      await endPool(created);
      throw new Error("库存已关闭");
    }
    pool = created;
    await pool.query("SET NAMES utf8mb4");
    for (const statement of SCHEMA.split(";").map((item) => item.trim()).filter(Boolean)) {
      await pool.query(statement);
    }
    await ensureColumn(pool, "devices", "sn", "ALTER TABLE devices ADD COLUMN sn VARCHAR(64) NOT NULL DEFAULT ''");
    if (closed) {
      const p = pool;
      pool = null;
      await endPool(p);
      throw new Error("库存已关闭");
    }
  }

  async function query(sql, params = []) {
    await ready();
    const [rows] = await pool.query(sql, params);
    return rows;
  }

  async function countOf(sql, args = []) {
    const rows = await query(sql, args);
    return Number(rows[0]?.total || 0);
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
      closed = true;
      pending = null;
      const p = pool;
      pool = null;
      if (p) {
        await endPool(p);
      }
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
    async recordConnection(input) {
      const device = await this.saveDevice(input);
      const sessionId = await this.beginSession(device.host, device.port);
      return connectionView(device, sessionId);
    },
    async listConnections() {
      const rows = await this.listDevices();
      return rows.map((device) => connectionView(device));
    },
    async listDevices({ limit, offset } = {}) {
      const paging = limit != null || offset != null;
      const order = "ORDER BY last_seen_at DESC, id DESC";
      if (!paging) {
        const rows = await query(
          `SELECT id, host, port, label, password, sn, last_seen_at FROM devices ${order}`,
        );
        return rows.map(deviceRow);
      }
      const size = clampLimit(limit, 100);
      const skip = clampOffset(offset);
      const total = await countOf("SELECT COUNT(*) AS total FROM devices");
      const rows = await query(
        `SELECT id, host, port, label, password, sn, last_seen_at FROM devices ${order} LIMIT ? OFFSET ?`,
        [size, skip],
      );
      return { rows: rows.map(deviceRow), total };
    },
    async deleteDevice(id) {
      const info = await query("DELETE FROM devices WHERE id = ?", [Number(id)]);
      return info.affectedRows > 0;
    },
    async bindScreenSn(input) {
      const host = cleanHost(input.host);
      const port = cleanPort(input.port);
      const sn = clip(input.sn, 64).trim();
      if (!sn) {
        throw new Error("SN 为空");
      }
      const seen = nowText();
      await query(
        `INSERT INTO devices (host, port, label, password, sn, last_seen_at)
         VALUES (?, ?, '', '', ?, ?)
         ON DUPLICATE KEY UPDATE sn = VALUES(sn), last_seen_at = VALUES(last_seen_at)`,
        [host, port, sn, seen],
      );
      return deviceByHost(query, host, port);
    },
    async addCloudQuery(input) {
      const sn = clip(input.sn, 64).trim();
      if (!sn) {
        throw new Error("SN 为空");
      }
      const devices = slimCloudDevices(input.devices);
      const info = await query(
        `INSERT INTO cloud_queries (sn, status, message, versions_json, created_at)
         VALUES (?, ?, ?, ?, ?)`,
        [
          sn,
          clip(input.status, 32),
          clip(input.message, 500),
          clip(JSON.stringify(devices), JSON_LIMIT),
          nowText(),
        ],
      );
      return Number(info.insertId);
    },
    async listCloudQueries({ limit = 30, offset = 0 } = {}) {
      const size = clampLimit(limit, 100);
      const skip = clampOffset(offset);
      const total = await countOf("SELECT COUNT(*) AS total FROM cloud_queries");
      const rows = await query(
        "SELECT id, sn, status, message, versions_json, created_at FROM cloud_queries ORDER BY id DESC LIMIT ? OFFSET ?",
        [size, skip],
      );
      return {
        total,
        rows: rows.map((row) => ({
          id: Number(row.id),
          sn: row.sn,
          status: row.status,
          message: row.message,
          devices: asList(parseJson(row.versions_json)),
          created_at: formatTime(row.created_at),
        })),
      };
    },
    async addCloudCompare(input) {
      const prefix = clip(input.prefix, 32).trim();
      if (!prefix) {
        throw new Error("SN 前缀为空");
      }
      const sns = Array.isArray(input.mismatched_sns) ? input.mismatched_sns.map((item) => String(item).trim()).filter(Boolean) : [];
      const info = await query(
        `INSERT INTO cloud_compares (
           prefix, status, total, checked, matched, failed_count, not_found_count,
           message, mismatched_sns, detail_text, expected_json, created_at
         ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
        [
          prefix,
          clip(input.status, 32),
          intOf(input.total),
          intOf(input.checked),
          intOf(input.matched),
          intOf(input.failed_count),
          intOf(input.not_found_count),
          clip(input.message, 500),
          clip(sns.join("\n"), JSON_LIMIT),
          clip(input.detail_text, JSON_LIMIT),
          clip(JSON.stringify(cleanExpected(input.expected)), 8000),
          nowText(),
        ],
      );
      return Number(info.insertId);
    },
    async listCloudCompares({ limit = 30, offset = 0 } = {}) {
      const size = clampLimit(limit, 100);
      const skip = clampOffset(offset);
      const total = await countOf("SELECT COUNT(*) AS total FROM cloud_compares");
      const rows = await query(
        `SELECT id, prefix, status, total, checked, matched, failed_count, not_found_count,
                message, mismatched_sns, detail_text, created_at
         FROM cloud_compares ORDER BY id DESC LIMIT ? OFFSET ?`,
        [size, skip],
      );
      return {
        total,
        rows: rows.map((row) => ({
          id: Number(row.id),
          prefix: row.prefix,
          status: row.status,
          total: Number(row.total),
          checked: Number(row.checked),
          matched: Number(row.matched),
          failed_count: Number(row.failed_count),
          not_found_count: Number(row.not_found_count),
          message: row.message,
          mismatched_sns: String(row.mismatched_sns || "").split("\n").filter(Boolean),
          detail_text: row.detail_text || "",
          created_at: formatTime(row.created_at),
        })),
      };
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
    async listEvents({ host = "", limit = 80, offset = 0 } = {}) {
      const size = clampLimit(limit, 200);
      const skip = clampOffset(offset);
      const filtered = String(host || "").trim();
      const where = filtered ? "WHERE host = ?" : "";
      const args = filtered ? [cleanHost(host)] : [];
      const total = await countOf(`SELECT COUNT(*) AS total FROM events ${where}`, args);
      const rows = await query(
        `SELECT id, host, page_id, kind, level, text, created_at FROM events ${where} ORDER BY id DESC LIMIT ? OFFSET ?`,
        [...args, size, skip],
      );
      return { rows, total };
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
    async listRecords({ host = "", limit = 50, offset = 0 } = {}) {
      const size = clampLimit(limit, 200);
      const skip = clampOffset(offset);
      const filtered = String(host || "").trim();
      const where = filtered ? "WHERE host = ?" : "";
      const args = filtered ? [cleanHost(host)] : [];
      const total = await countOf(`SELECT COUNT(*) AS total FROM records ${where}`, args);
      const rows = await query(
        `SELECT * FROM records ${where} ORDER BY id DESC LIMIT ? OFFSET ?`,
        [...args, size, skip],
      );
      return { rows: rows.map(recordRow), total };
    },
    async savePageData(input) {
      const page = clip(input.page, 40).trim();
      if (!page) {
        throw new Error("页面为空");
      }
      const info = await query(
        `INSERT INTO page_data (page_id, host, kind, title, body_json, created_at)
         VALUES (?, ?, ?, ?, ?, ?)`,
        [
          page,
          clip(input.host, 128),
          clip(input.kind || "note", 40) || "note",
          clip(input.title, 120),
          clip(JSON.stringify(input.body ?? {}), JSON_LIMIT),
          nowText(),
        ],
      );
      return Number(info.insertId);
    },
    async listPageData({ page = "", limit = 20, offset = 0 } = {}) {
      const size = clampLimit(limit, 100);
      const skip = clampOffset(offset);
      const filtered = String(page || "").trim();
      const where = filtered ? "WHERE page_id = ?" : "";
      const args = filtered ? [clip(filtered, 40)] : [];
      const total = await countOf(`SELECT COUNT(*) AS total FROM page_data ${where}`, args);
      const rows = await query(
        `SELECT id, page_id, host, kind, title, body_json, created_at FROM page_data ${where} ORDER BY id DESC LIMIT ? OFFSET ?`,
        [...args, size, skip],
      );
      return {
        total,
        rows: rows.map((row) => ({
          id: Number(row.id),
          page: row.page_id,
          host: row.host,
          kind: row.kind,
          title: row.title,
          body: parseJson(row.body_json),
          created_at: formatTime(row.created_at),
        })),
      };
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
    "SELECT id, host, port, label, password, sn, last_seen_at FROM devices WHERE host = ? AND port = ?",
    [host, port],
  );
  const row = rows[0];
  if (!row) {
    return null;
  }
  return { ...row, id: Number(row.id), port: Number(row.port), sn: row.sn || "", last_seen_at: formatTime(row.last_seen_at) };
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
  if (code === "ER_DBACCESS_DENIED_ERROR") {
    return `MySQL 账号 ${settings.user} 没有库 ${settings.database} 的权限`;
  }
  if (code === "ER_BAD_DB_ERROR") {
    return `MySQL 里没有库 ${settings.database}，当前账号也没有建库权限`;
  }
  return err?.message || "MySQL 连接失败";
}

function mysqlPool(settings) {
  return mysql.createPool({
    host: settings.host,
    port: settings.port,
    user: settings.user,
    password: settings.password,
    database: settings.database,
    waitForConnections: true,
    connectionLimit: 8,
    connectTimeout: 3000,
    enableKeepAlive: false,
    charset: "utf8mb4",
    dateStrings: true,
  });
}

async function openMysqlPool(settings) {
  const existing = mysqlPool(settings);
  try {
    await existing.query("SELECT 1");
    return existing;
  } catch (err) {
    await existing.end().catch(() => {});
    if (err?.code !== "ER_BAD_DB_ERROR") {
      throw new Error(mysqlMessage(err, settings));
    }
  }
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
  const created = mysqlPool(settings);
  try {
    await created.query("SELECT 1");
    return created;
  } catch (err) {
    await created.end().catch(() => {});
    throw new Error(mysqlMessage(err, settings));
  }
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

function asList(value) {
  return Array.isArray(value) ? value : [];
}

export function slimCloudDevices(devices) {
  return asList(devices).slice(0, 20).map((device) => ({
    sn: clip(device.sn, 64),
    thing_name: clip(device.thing_name, 128),
    status: clip(device.shadow_status || device.status, 32),
    status_text: clip(device.status_text, 80),
    reported_at: clip(device.reported_at_text || device.reported_at, 64),
    error_text: clip(device.error_text, 300),
    versions: versionRows(device),
  }));
}

function versionRows(device) {
  const listed = asList(device.versions);
  const source = listed.length
    ? listed
    : [
      ...asList(device.software_rows).map((row) => ({ ...row, hardware: false })),
      ...asList(device.hardware_rows).map((row) => ({ ...row, hardware: true })),
    ];
  return source.slice(0, 40).map((row) => ({
    name: clip(row.name, 64),
    label: clip(row.label, 40),
    value: clip(row.value, 80),
    hardware: Boolean(row.hardware || row.is_hardware),
  }));
}

function cleanExpected(expected) {
  const out = {};
  if (!expected || typeof expected !== "object" || Array.isArray(expected)) {
    return out;
  }
  for (const [key, value] of Object.entries(expected)) {
    const text = String(value || "").trim();
    if (text) {
      out[clip(key, 64)] = clip(text, 80);
    }
  }
  return out;
}

function intOf(value) {
  const number = Number(value || 0);
  if (!Number.isFinite(number) || number < 0) {
    return 0;
  }
  return Math.floor(number);
}

async function ensureColumn(pool, table, column, alterSql) {
  const [rows] = await pool.query(
    `SELECT COUNT(*) AS n FROM information_schema.COLUMNS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? AND COLUMN_NAME = ?`,
    [table, column],
  );
  const count = Number(rows[0]?.n ?? 0);
  if (!count) {
    await pool.query(alterSql);
  }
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

function connectionView(device, sessionId = null) {
  return {
    id: device.id,
    host: device.host,
    port: device.port,
    password: device.password || "",
    sn: device.sn || "",
    label: device.label || "",
    lastSeenAt: device.last_seen_at,
    sessionId,
  };
}

function deviceRow(row) {
  return {
    ...row,
    id: Number(row.id),
    port: Number(row.port),
    sn: row.sn || "",
    last_seen_at: formatTime(row.last_seen_at),
  };
}

function clampLimit(limit, max) {
  const value = Number(limit || 50);
  if (!Number.isFinite(value)) {
    return 50;
  }
  return Math.min(max, Math.max(1, Math.floor(value)));
}

function clampOffset(offset) {
  const value = Number(offset || 0);
  if (!Number.isFinite(value) || value < 0) {
    return 0;
  }
  return Math.min(100000, Math.floor(value));
}

function nowText() {
  return formatTime(new Date());
}
