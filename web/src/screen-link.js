/**
 * 小屏 gRPC 会话。只使用 web/proto，不调用 Register，不引用桌面程序。
 */
import path from "node:path";
import { fileURLToPath } from "node:url";

import grpc from "@grpc/grpc-js";
import protoLoader from "@grpc/proto-loader";

import { commandToWifiWire, formatGrpcConnectFailure, formatRx } from "./wire.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const PROTO = path.join(ROOT, "proto", "grpcdata.proto");
const HEARTBEAT_MS = 5000;
const RX_IDLE_MS = 60000;
const TEXT = 1;

const CHANNEL_OPTIONS = {
  "grpc.max_receive_message_length": 104857600,
  "grpc.max_send_message_length": 104857600,
  "grpc.keepalive_time_ms": 10000,
  "grpc.keepalive_timeout_ms": 5000,
  "grpc.keepalive_permit_without_calls": 1,
  "grpc.http2.max_pings_without_data": 0,
};

let cachedService = null;

export function loadGrpcService() {
  if (cachedService) {
    return cachedService;
  }
  const definition = protoLoader.loadSync(PROTO, {
    keepCase: true,
    longs: Number,
    enums: Number,
    defaults: true,
    oneofs: true,
    bytes: Buffer,
  });
  const pkg = grpc.loadPackageDefinition(definition);
  cachedService = pkg.elephant.cnc.net.v1.GrpcData;
  return cachedService;
}

function codeName(err) {
  const code = err && err.code;
  if (typeof code !== "number") {
    return "";
  }
  return Object.keys(grpc.status).find((name) => grpc.status[name] === code) || String(code);
}

function metadataFor(host, password, reconnect) {
  const md = new grpc.Metadata();
  md.set("user-name", host);
  md.set("user-password", password);
  md.set("user-from", "PC");
  md.set("is-reconnect", reconnect ? "1" : "0");
  return md;
}

export class ScreenLink {
  constructor() {
    this.connected = false;
    this.host = "";
    this.port = 65002;
    this.onRx = () => {};
    this.onLost = () => {};
    this._client = null;
    this._messageCall = null;
    this._heartbeatCall = null;
    this._heartbeatTimer = null;
    this._silenceTimer = null;
    this._metadata = null;
    this._generation = 0;
    this._closing = false;
    this._lost = false;
    this._lastRxAt = 0;
    this._lastError = "";
    this._probeHit = false;
  }

  snapshot() {
    return {
      connected: this.connected,
      host: this.host,
      port: this.port,
    };
  }

  async connect({ host, password = "", port = 65002, timeoutMs = 8000, reconnect = false }) {
    const target = String(host || "").trim();
    if (!target) {
      return { ok: false, message: "请填写小屏 IP 地址" };
    }
    const pwd = String(password || "").trim();
    if (pwd && !/^[\x00-\x7f]*$/.test(pwd)) {
      return { ok: false, message: "密码须为 ASCII（小屏 Access Code）" };
    }
    const screenPort = Number(port);
    if (!Number.isInteger(screenPort) || screenPort < 1 || screenPort > 65535) {
      return { ok: false, message: "端口无效" };
    }
    await this.close();
    const generation = this._generation;
    this._closing = false;
    this._lost = false;
    this._probeHit = false;
    this._lastError = "";
    this.host = target;
    this.port = screenPort;
    this._metadata = metadataFor(target, pwd, reconnect);
    const Service = loadGrpcService();
    const client = new Service(
      `${target}:${screenPort}`,
      grpc.credentials.createInsecure(),
      CHANNEL_OPTIONS,
    );
    this._client = client;
    try {
      await waitForReady(client, timeoutMs);
    } catch {
      await this.close();
      return { ok: false, message: "小屏 gRPC 连接超时" };
    }
    const streamError = await this._openMessageStream(generation);
    if (streamError) {
      const message = formatGrpcConnectFailure(streamError.details || streamError.message, codeName(streamError));
      await this.close();
      return { ok: false, message };
    }
    this._startHeartbeat(generation);
    this.connected = true;
    this._lastRxAt = Date.now();
    this._startSilenceWatch(generation);
    try {
      this._writeBytes(commandToWifiWire("?"));
    } catch (err) {
      await this.close();
      return { ok: false, message: err.message || "探测指令发送失败" };
    }
    const seen = await this._waitForProbe(Math.min(Math.max(timeoutMs, 1000), 3000));
    if (!this.connected) {
      const message = this._lastError || "小屏 gRPC 流已断开";
      await this.close();
      return { ok: false, message };
    }
    if (!seen) {
      await this.close();
      return {
        ok: false,
        message: "小屏 gRPC 已连通，但未收到主控数据；可能小屏已被其他设备连接或未转发数据",
      };
    }
    return { ok: true, message: `小屏 gRPC 已连接 ${target}:${screenPort}` };
  }

  sendText(command) {
    if (!this.connected) {
      throw new Error("小屏 gRPC 未连接");
    }
    const wire = commandToWifiWire(command);
    this._writeBytes(wire);
    return formatRx(wire);
  }

  async close() {
    this._generation += 1;
    this._closing = true;
    this.connected = false;
    if (this._silenceTimer) {
      clearInterval(this._silenceTimer);
      this._silenceTimer = null;
    }
    if (this._heartbeatTimer) {
      clearInterval(this._heartbeatTimer);
      this._heartbeatTimer = null;
    }
    cancelCall(this._heartbeatCall);
    cancelCall(this._messageCall);
    this._heartbeatCall = null;
    this._messageCall = null;
    const client = this._client;
    this._client = null;
    if (client) {
      client.close();
    }
    this._metadata = null;
  }

  _writeBytes(wire) {
    const call = this._messageCall;
    if (!call) {
      throw new Error("小屏 gRPC 未连接");
    }
    call.write({
      timestamp: Date.now(),
      content: wire,
      type: TEXT,
      from: `${this.host}_PC`,
      to: `${this.host}_CNC`,
    });
  }

  _openMessageStream(generation) {
    return new Promise((resolve) => {
      const call = this._client.sendMessage(this._metadata);
      this._messageCall = call;
      let settled = false;
      const finish = (err) => {
        if (settled) {
          return;
        }
        settled = true;
        resolve(err || null);
      };
      call.on("data", (resp) => {
        if (generation !== this._generation) {
          return;
        }
        this._noteRx(resp && resp.content);
        finish(null);
      });
      call.on("error", (err) => {
        if (generation !== this._generation) {
          return;
        }
        this._lastError = formatGrpcConnectFailure(err.details || err.message, codeName(err));
        if (this.connected) {
          this._dropLink(this._lastError);
        }
        finish(err);
      });
      call.on("end", () => {
        if (generation !== this._generation) {
          return;
        }
        if (this.connected) {
          this._dropLink("小屏 gRPC 流已断开");
        }
        finish(null);
      });
      setTimeout(() => finish(null), 200);
    });
  }

  _startHeartbeat(generation) {
    const call = this._client.Heartbeat(this._metadata);
    this._heartbeatCall = call;
    const send = () => {
      if (generation !== this._generation || !this._heartbeatCall) {
        return;
      }
      call.write({ client_timestamp_ms: Date.now() });
    };
    send();
    this._heartbeatTimer = setInterval(send, HEARTBEAT_MS);
    call.on("data", () => {
      if (generation !== this._generation) {
        return;
      }
      this._lastRxAt = Date.now();
    });
    call.on("error", (err) => {
      if (generation !== this._generation) {
        return;
      }
      if (err.code === grpc.status.UNIMPLEMENTED || err.code === grpc.status.NOT_FOUND) {
        if (this._heartbeatTimer) {
          clearInterval(this._heartbeatTimer);
          this._heartbeatTimer = null;
        }
        return;
      }
      this._dropLink(formatGrpcConnectFailure(err.details || err.message, codeName(err)));
    });
  }

  _startSilenceWatch(generation) {
    this._silenceTimer = setInterval(() => {
      if (generation !== this._generation || !this.connected || !this._lastRxAt) {
        return;
      }
      if (Date.now() - this._lastRxAt >= RX_IDLE_MS) {
        this._dropLink("小屏 gRPC 长时间无数据（对端无响应）");
      }
    }, 5000);
  }

  _waitForProbe(timeoutMs) {
    const started = Date.now();
    return new Promise((resolve) => {
      const timer = setInterval(() => {
        if (this._probeHit) {
          clearInterval(timer);
          resolve(true);
          return;
        }
        if (!this.connected || Date.now() - started >= timeoutMs) {
          clearInterval(timer);
          resolve(this._probeHit);
        }
      }, 50);
    });
  }

  _noteRx(content) {
    const buf = Buffer.from(content || []);
    if (!buf.length) {
      return;
    }
    this._lastRxAt = Date.now();
    this._probeHit = true;
    const text = formatRx(buf);
    if (text) {
      this.onRx(text);
    }
  }

  _dropLink(message) {
    if (this._closing || this._lost) {
      return;
    }
    this._lost = true;
    this.connected = false;
    const reason = message || "小屏 gRPC 已断开";
    this.close().finally(() => this.onLost(reason));
  }
}

function waitForReady(client, timeoutMs) {
  return new Promise((resolve, reject) => {
    client.waitForReady(Date.now() + timeoutMs, (err) => {
      if (err) {
        reject(err);
      } else {
        resolve();
      }
    });
  });
}

function cancelCall(call) {
  if (!call) {
    return;
  }
  try {
    call.cancel();
  } catch {
    /* 关闭中的流可以忽略 */
  }
}
