/** 小屏 WiFi 连断：断开、重连，再发探测指令核对回包。 */

export const DEFAULT_PROBES = "?, $I";

export function parseProbeCommands(text) {
  if (Array.isArray(text)) {
    return text.map((item) => String(item).trim()).filter(Boolean);
  }
  const parts = [];
  for (const chunk of String(text || "").replace(/，/g, ",").replace(/;/g, ",").split(",")) {
    for (const token of chunk.split(/\s+/)) {
      if (token.trim()) {
        parts.push(token.trim());
      }
    }
  }
  return parts.length ? parts : ["?"];
}

export function commResponseOk(raw) {
  const text = String(raw ?? "").trim();
  if (!text) {
    return { ok: false, preview: "无回包" };
  }
  return { ok: true, preview: text.replace(/\s+/g, " ").slice(0, 80) };
}

function span(values) {
  if (!values.length) {
    return "—";
  }
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const avg = values.reduce((sum, value) => sum + value, 0) / values.length;
  return `${lo.toFixed(0)}~${hi.toFixed(0)}ms (均 ${avg.toFixed(0)})`;
}

export function wifiHeadline(stats) {
  const done = stats.cyclesDone;
  return `完成 ${done}/${stats.cyclesPlanned}  连接 ${stats.connectOk}/${done}  通信 ${stats.commOk}/${done}  断开 ${stats.disconnectOk}  连接耗时 ${span(stats.connectMs)}  通信 ${span(stats.commMs)}`;
}

export async function runWifiStability(options) {
  const log = options.log || (() => {});
  const stop = options.stop || { requested: false };
  const planned = Math.max(1, Number(options.cycles) || 20);
  const hold = Math.max(0, Number(options.holdSec) || 0);
  const settle = Math.max(0, Number(options.settleSec) || 0);
  const gap = Math.max(0, Number(options.intervalSec) || 0);
  const probes = parseProbeCommands(options.probes ?? DEFAULT_PROBES);
  const failFast = Boolean(options.failFast);
  const stats = {
    cyclesPlanned: planned,
    cyclesDone: 0,
    connectOk: 0,
    connectFail: 0,
    commOk: 0,
    commFail: 0,
    disconnectOk: 0,
    disconnectFail: 0,
    connectMs: [],
    commMs: [],
    rows: [],
  };
  log(`开始 [小屏 WiFi 连断稳定性] ${planned} 轮：断开保持 ${hold}s，连接后稳定 ${settle}s，轮间隔 ${gap}s，探测 ${probes.join(" ")}${failFast ? "，失败即停" : ""}`);
  const clock = () => (typeof options.now === "function" ? options.now() : Date.now());
  const sleep = options.sleep || (async () => {});
  let halted = false;

  async function pause(seconds) {
    let left = seconds;
    while (left > 0) {
      if (stop.requested) {
        return true;
      }
      const slice = Math.min(0.05, left);
      await sleep(slice * 1000);
      left -= slice;
    }
    return Boolean(stop.requested);
  }

  for (let cycle = 1; cycle <= planned; cycle += 1) {
    if (stop.requested) {
      halted = true;
      log("已停止");
      break;
    }
    log(`—— 第 ${cycle}/${planned} 轮 ——`);
    let disconnectOk = null;
    let disconnectMs = 0;
    let disconnectDetail = "已断开，跳过";
    if (options.isConnected?.()) {
      const started = clock();
      try {
        const result = await options.disconnect();
        disconnectOk = Boolean(result?.ok);
        disconnectDetail = result?.message || (disconnectOk ? "已断开" : "断开失败");
      } catch (err) {
        disconnectOk = false;
        disconnectDetail = err.message || "断开失败";
      }
      disconnectMs = Math.max(0, clock() - started);
      disconnectDetail = `${disconnectDetail} (${disconnectMs.toFixed(0)}ms)`;
      log(`  断开: ${disconnectDetail}`);
      if (disconnectOk && hold > 0 && await pause(hold)) {
        halted = true;
        break;
      }
    } else {
      log(`  断开: ${disconnectDetail}`);
    }
    if (disconnectOk === false) {
      stats.disconnectFail += 1;
      stats.connectFail += 1;
      stats.commFail += 1;
      stats.cyclesDone += 1;
      stats.rows.push({ cycle, ok: false });
      log(`  [FAIL] 第${cycle}轮断开: ${disconnectDetail}`);
      if (failFast) {
        log("失败即停");
        break;
      }
      if (cycle < planned && await pause(gap)) {
        halted = true;
        break;
      }
      continue;
    }
    if (disconnectOk === true) {
      stats.disconnectOk += 1;
    }
    const connectStarted = clock();
    let connectOk = false;
    let connectDetail = "";
    try {
      const result = await options.connect();
      connectOk = Boolean(result?.ok);
      connectDetail = result?.message || (connectOk ? "已连接" : "连接失败");
    } catch (err) {
      connectDetail = err.message || "连接失败";
    }
    const connectMs = Math.max(0, clock() - connectStarted);
    connectDetail = `${connectDetail} (${connectMs.toFixed(0)}ms)`;
    log(`  连接: ${connectDetail}`);
    if (!connectOk) {
      stats.connectFail += 1;
      stats.commFail += 1;
      stats.cyclesDone += 1;
      stats.rows.push({ cycle, ok: false });
      log(`  [FAIL] 第${cycle}轮连接: ${connectDetail}`);
      if (failFast) {
        log("失败即停");
        break;
      }
      if (cycle < planned && await pause(gap)) {
        halted = true;
        break;
      }
      continue;
    }
    stats.connectOk += 1;
    stats.connectMs.push(connectMs);
    if (settle > 0 && await pause(settle)) {
      halted = true;
      break;
    }
    let commOk = true;
    const parts = [];
    const commStarted = clock();
    for (const command of probes) {
      if (stop.requested) {
        halted = true;
        break;
      }
      try {
        const raw = await options.send(command);
        const judged = commResponseOk(raw);
        parts.push(`${command}→${judged.preview}`);
        if (!judged.ok) {
          commOk = false;
          break;
        }
      } catch (err) {
        commOk = false;
        parts.push(`${command}: ${err.message || err}`);
        break;
      }
    }
    if (halted) {
      break;
    }
    const commMs = Math.max(0, clock() - commStarted);
    if (commOk) {
      stats.commOk += 1;
      stats.commMs.push(commMs);
    } else {
      stats.commFail += 1;
    }
    stats.cyclesDone += 1;
    const rowOk = commOk;
    stats.rows.push({ cycle, ok: rowOk });
    log(`  [${rowOk ? "PASS" : "FAIL"}] 第${cycle}轮: 连${connectMs.toFixed(0)}ms 通${commMs.toFixed(0)}ms ${parts.join("; ")}`);
    if (!rowOk && failFast) {
      log("失败即停");
      break;
    }
    if (cycle < planned && await pause(gap)) {
      halted = true;
      break;
    }
  }
  if (options.keepConnected === false && options.isConnected?.()) {
    try {
      await options.disconnect();
      log("结束后断开");
    } catch (err) {
      log(`结束后断开失败: ${err.message || err}`);
    }
  }
  const headline = wifiHeadline(stats);
  log(headline);
  const result = halted && !stats.cyclesDone
    ? "STOPPED"
    : stats.cyclesDone && stats.connectFail === 0 && stats.commFail === 0 && stats.disconnectFail === 0
      ? "OK"
      : halted && stats.connectFail === 0 && stats.commFail === 0
        ? "STOPPED"
        : "NG";
  return { result, detail: headline, stats };
}
