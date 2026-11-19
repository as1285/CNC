/**
 * 进给倍率自动测试。按次数沿 X 来回，每程把实时倍率从 10% 打到 150%。
 * 1 次 = 去程 + 回程。判定与 utils/feed_override_auto.py 一致。0% 会停住进给，不测。
 */

const DEFAULT_PCTS = Array.from({ length: 15 }, (_, index) => (index + 1) * 10);
const IDLE = new Set(["idle", "ready"]);
const MOVING = new Set(["run", "jog", "moving", "home", "homing"]);
const HOLD = new Set(["hold", "pause"]);

export function feedOverrideCommand(pct) {
  if (pct % 10 !== 0 || pct < 0 || pct > 150) {
    throw new Error(`进给倍率须为 0～150 且为 10 的倍数，收到 ${pct}`);
  }
  return `0x${(0xc0 + pct / 10).toString(16).toUpperCase()}`;
}

/** 一套百分比。realtime 为真时发单字节，否则发队列 M 指令。 */
export function overrideCommand(kind, pct, realtime) {
  const value = Number(pct);
  if (kind === "spindle") {
    if (value % 10 !== 0 || value < 50 || value > 120) {
      throw new Error(`主轴倍率须为 50～120 且为 10 的倍数，收到 ${pct}`);
    }
    const slot = (value - 50) / 10;
    return realtime ? `0x${(0xd0 + slot).toString(16).toUpperCase()}` : `M${225 + slot}`;
  }
  if (value % 10 !== 0 || value < 0 || value > 150) {
    throw new Error(`进给倍率须为 0～150 且为 10 的倍数，收到 ${pct}`);
  }
  const slot = value / 10;
  return realtime ? `0x${(0xc0 + slot).toString(16).toUpperCase()}` : `M${200 + slot}`;
}

export function parseXMaxTravel(text) {
  const match = String(text || "").match(/\$130\s*=\s*([-+]?\d+(?:\.\d+)?)/);
  if (!match) {
    return null;
  }
  const value = Math.abs(Number(match[1]));
  return value > 1 ? value : null;
}

export function parseStatusText(statusText) {
  let cleaned = String(statusText || "").trim();
  if (cleaned.startsWith("<")) {
    cleaned = cleaned.slice(1);
  }
  if (cleaned.endsWith(">")) {
    cleaned = cleaned.slice(0, -1);
  }
  if (!cleaned) {
    return {};
  }
  const parts = cleaned.split("|");
  const data = {};
  const first = parts[0].trim();
  const colon = first.indexOf(":");
  data.status = colon >= 0 ? first.slice(0, colon).trim() : first;
  for (const item of parts.slice(1)) {
    const idx = item.indexOf(":");
    if (idx <= 0) {
      continue;
    }
    const name = item.slice(0, idx).trim();
    if (name) {
      data[name] = item.slice(idx + 1).trim();
    }
  }
  return data;
}

export function mergeStatus(text) {
  const merged = {};
  for (const line of String(text || "").match(/<[^<>]*>/g) || []) {
    Object.assign(merged, parseStatusText(line));
  }
  return merged;
}

export function planXMove(mposX, distanceMm, xMaxTravel, prefer) {
  const distance = Math.abs(Number(distanceMm));
  if (!(distance > 0)) {
    return { ok: false, delta: 0, direction: "", target: mposX, detail: "移动距离须大于 0" };
  }
  const rightRoom = -mposX;
  const travel = xMaxTravel && xMaxTravel > 1 ? xMaxTravel : null;
  const leftRoom = travel == null ? null : mposX - -travel;
  const finish = (delta, direction, detail) => {
    const target = mposX + delta;
    if (travel != null && (target < -travel - 1e-6 || target > 1e-6)) {
      return {
        ok: false,
        delta: 0,
        direction: "",
        target: mposX,
        detail: `目标 X${target.toFixed(3)} 超出机械行程 [${(-travel).toFixed(3)}, 0.000]`,
      };
    }
    return { ok: true, delta, direction, target, detail };
  };
  const rightOk = rightRoom + 1e-6 >= distance;
  const leftOk = leftRoom != null && leftRoom + 1e-6 >= distance;
  const want = prefer === "向右" || prefer === "向左" ? prefer : null;
  const auto = () => {
    if (travel == null) {
      if (rightOk) {
        return finish(distance, "向右", `未读到 $130，向右到机械 0 还有 ${rightRoom.toFixed(1)} mm，向右 ${trim(distance)} mm`);
      }
      return finish(-distance, "向左", `未读到 $130，向右剩余 ${Math.max(0, rightRoom).toFixed(1)} mm 不足 ${trim(distance)}，向左 ${trim(distance)} mm`);
    }
    if (rightOk && leftOk) {
      if (rightRoom >= leftRoom) {
        return finish(distance, "向右", `X=${mposX.toFixed(3)} $130=${trim(travel)} 向右剩余 ${rightRoom.toFixed(1)} mm、向左剩余 ${leftRoom.toFixed(1)} mm，向右 ${trim(distance)} mm`);
      }
      return finish(-distance, "向左", `X=${mposX.toFixed(3)} $130=${trim(travel)} 向右剩余 ${rightRoom.toFixed(1)} mm、向左剩余 ${leftRoom.toFixed(1)} mm，向左 ${trim(distance)} mm`);
    }
    if (rightOk) {
      return finish(distance, "向右", `X=${mposX.toFixed(3)} $130=${trim(travel)} 仅向右剩余 ${rightRoom.toFixed(1)} mm 够 ${trim(distance)} mm`);
    }
    if (leftOk) {
      return finish(-distance, "向左", `X=${mposX.toFixed(3)} $130=${trim(travel)} 仅向左剩余 ${leftRoom.toFixed(1)} mm 够 ${trim(distance)} mm`);
    }
    const leftText = leftRoom == null ? "—" : leftRoom.toFixed(1);
    return {
      ok: false,
      delta: 0,
      direction: "",
      target: mposX,
      detail: `X=${mposX.toFixed(3)} $130=${trim(travel)} 向右剩余 ${Math.max(0, rightRoom).toFixed(1)} mm、向左剩余 ${leftText} mm，都不够 ${trim(distance)} mm`,
    };
  };
  if (want === "向右" && rightOk) {
    return finish(distance, "向右", `按来回向右 ${trim(distance)} mm（向右剩余 ${rightRoom.toFixed(1)} mm）`);
  }
  if (want === "向左" && (leftOk || travel == null)) {
    if (travel == null) {
      return finish(-distance, "向左", `未读到 $130，按来回向左 ${trim(distance)} mm`);
    }
    return finish(-distance, "向左", `按来回向左 ${trim(distance)} mm（向左剩余 ${leftRoom.toFixed(1)} mm）`);
  }
  const chosen = auto();
  if (want && chosen.ok) {
    return { ...chosen, detail: `指定${want}剩余不够 ${trim(distance)} mm，${chosen.detail}` };
  }
  return chosen;
}

export async function runFeedOverrideAuto(options) {
  const send = options.send;
  const query = options.query;
  const stop = options.stop || { requested: false };
  const log = options.log || (() => {});
  const sleepFn = options.sleep || ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
  const distance = clamp(Math.abs(Number(options.distanceMm ?? 100)), 10, 200);
  const feed = clamp(Number(options.feedMmMin ?? 300), 50, 8000);
  const pcts = DEFAULT_PCTS;
  const cycleCount = coerceCycles(options.cycles ?? 1);
  const clock = createClock(sleepFn);
  const report = { direction: "", targetX: null, checksOk: 0, checksFail: 0, detail: "", cycles: cycleCount };
  let travel = null;
  let changed = false;
  let moved = false;

  const halted = () => Boolean(stop.requested);
  const stopWait = async (ms) => {
    if (halted()) {
      return true;
    }
    if (ms > 0) {
      await clock.wait(ms);
    }
    return halted();
  };
  const softStop = async () => {
    try {
      await send("0x19");
      log("缓停 0x19");
    } catch (err) {
      log(`缓停失败: ${err.message || err}`);
    }
  };

  try {
    if (await stopWait(0)) {
      report.detail = "STOPPED";
      return report;
    }
    const status = await query();
    const data = mergeStatus(status);
    if (isAlarm(status, data)) {
      report.detail = "FAIL: 当前为报警状态，请先解锁";
      log(report.detail);
      return report;
    }
    const mposX = parseMposX(data);
    if (mposX == null) {
      report.detail = "FAIL: 状态行没有机械坐标 X";
      log(report.detail);
      return report;
    }
    if (!isIdle(data)) {
      const name = String(data.status || "").trim() || "非空闲";
      report.detail = `FAIL: 机床不在空闲（${name}），请等运动结束再测`;
      log(report.detail);
      return report;
    }
    const travelResp = await send("$130");
    travel = parseXMaxTravel(travelResp) ?? parseXMaxTravel(await query());
    log(`来回 ${cycleCount} 次，每程 ${trim(distance)} mm，F=${trim(feed)}`);
    let outbound = "";
    let reuse = { text: status, data };

    const runLeg = async (prefer, title, preset) => {
      log(title);
      if (halted()) {
        report.detail = "STOPPED";
        if (moved) {
          await softStop();
        }
        return false;
      }
      const text = preset ? preset.text : await query();
      const legData = preset ? preset.data : mergeStatus(text);
      if (isAlarm(text, legData)) {
        report.detail = `FAIL: ${alarmDetail(text)}`;
        log(report.detail);
        return false;
      }
      const originX = parseMposX(legData);
      if (originX == null) {
        report.detail = "FAIL: 状态行没有机械坐标 X";
        log(report.detail);
        return false;
      }
      if (!isIdle(legData)) {
        const name = String(legData.status || "").trim() || "非空闲";
        report.detail = `FAIL: 机床不在空闲（${name}），请等运动结束再测`;
        log(report.detail);
        return false;
      }
      let plan = planXMove(originX, distance, travel, prefer);
      log(plan.detail);
      if (!plan.ok) {
        report.detail = `FAIL: ${plan.detail}`;
        return false;
      }
      if (!outbound) {
        outbound = plan.direction;
      }
      report.direction = "来回";
      report.targetX = plan.target;
      let legDir = plan.direction;
      const firstTarget = plan.target;
      let segments = 1;
      log(`机械坐标 X=${originX.toFixed(4)} → ${plan.direction} 目标 X=${plan.target.toFixed(4)} F=${trim(feed)}`);
      if (!moved) {
        await send("G21 G94");
      }
      const move = `G53 G90 G1 X${plan.target.toFixed(4)} F${trim(feed)}`;
      const moveResp = String(await send(move) || "").toLowerCase();
      moved = true;
      log(`移动: ${move}`);
      if (moveResp.includes("error:")) {
        report.detail = `FAIL: 移动被拒绝 ${moveResp.trim().slice(0, 120)}`;
        log(report.detail);
        return false;
      }
      if (!(await waitUntil(query, stopWait, isMovingText, 8000))) {
        if (halted()) {
          report.detail = "STOPPED";
          await softStop();
          return false;
        }
        const fresh = await query();
        report.detail = isAlarm(fresh) ? `FAIL: ${alarmDetail(fresh)}` : "FAIL: 发出移动后未进入运动";
        log(report.detail);
        return false;
      }

      const startAnother = async (origin) => {
        const opposite = legDir === "向右" ? "向左" : "向右";
        const next = planXMove(origin, distance, travel, opposite);
        log(next.detail);
        if (!next.ok) {
          report.detail = `FAIL: ${next.detail}`;
          log(report.detail);
          return false;
        }
        legDir = next.direction;
        report.targetX = next.target;
        plan = next;
        const cmd = `G53 G90 G1 X${next.target.toFixed(4)} F${trim(feed)}`;
        const resp = String(await send(cmd) || "").toLowerCase();
        log(`移动: ${cmd}`);
        segments += 1;
        if (resp.includes("error:")) {
          report.detail = `FAIL: 移动被拒绝 ${resp.trim().slice(0, 120)}`;
          log(report.detail);
          return false;
        }
        if (!(await waitUntil(query, stopWait, isMovingText, 8000))) {
          if (halted()) {
            report.detail = "STOPPED";
            await softStop();
            return false;
          }
          const fresh = await query();
          report.detail = isAlarm(fresh) ? `FAIL: ${alarmDetail(fresh)}` : "FAIL: 发出移动后未进入运动";
          log(report.detail);
          return false;
        }
        return true;
      };

      const ensureMoving = async () => {
        if (halted()) {
          report.detail = "STOPPED";
          await softStop();
          return false;
        }
        const fresh = await query();
        if (isAlarm(fresh)) {
          report.detail = `FAIL: ${alarmDetail(fresh)}`;
          log(report.detail);
          return false;
        }
        if (isMovingText(fresh)) {
          return true;
        }
        const here = parseMposX(mergeStatus(fresh));
        if (here == null) {
          report.detail = "FAIL: 续走时读不到机械坐标 X";
          log(report.detail);
          return false;
        }
        log("本段已走完，换向继续");
        return startAnother(here);
      };

      for (const pct of pcts) {
        if (!(await ensureMoving())) {
          return false;
        }
        const expectFeed = feed * (pct / 100);
        const payload = feedOverrideCommand(pct);
        changed = true;
        const started = clock.now();
        await send(payload);
        log(`实时进给倍率 ${pct}% (${payload})`);
        let [ok, reason] = await waitOverride(query, stopWait, pct, expectFeed);
        if (reason === "STOPPED") {
          report.detail = "STOPPED";
          await softStop();
          return false;
        }
        if (!ok && reason.includes("运动已结束")) {
          if (!(await ensureMoving())) {
            return false;
          }
          await send(payload);
          [ok, reason] = await waitOverride(query, stopWait, pct, expectFeed);
          if (reason === "STOPPED") {
            report.detail = "STOPPED";
            await softStop();
            return false;
          }
        }
        if (!ok) {
          report.checksFail += 1;
          report.detail = `FAIL: ${pct}% ${reason}`;
          log(report.detail);
          await softStop();
          return false;
        }
        report.checksOk += 1;
        log(`  通过 ${reason}`);
        const remain = 1000 - (clock.now() - started);
        if (remain > 0 && (await stopWait(remain))) {
          report.detail = "STOPPED";
          await softStop();
          return false;
        }
      }

      const timeout = motionTimeout(distance, feed, pcts);
      const [reached, endText] = await waitIdle(query, stopWait, timeout);
      if (halted() || endText === "STOPPED") {
        report.detail = "STOPPED";
        await softStop();
        return false;
      }
      if (!reached) {
        report.checksFail += 1;
        report.detail = isAlarm(endText) ? `FAIL: ${alarmDetail(endText)}` : `FAIL: 等待到位超时 ${endText}`;
        log(report.detail);
        await softStop();
        return false;
      }
      const endData = mergeStatus(endText);
      const endX = parseMposX(endData);
      if (endX == null) {
        report.checksFail += 1;
        report.detail = "FAIL: 到位后读不到机械坐标 X";
        log(report.detail);
        return false;
      }
      if (segments === 1) {
        const err = Math.abs(endX - firstTarget);
        if (err > 2) {
          report.checksFail += 1;
          report.detail = `FAIL: 到位 X=${endX.toFixed(4)} 目标 ${firstTarget.toFixed(4)} 误差 ${err.toFixed(3)} mm`;
          log(report.detail);
          return false;
        }
        report.checksOk += 1;
        log(`  到位 X=${endX.toFixed(4)} 误差 ${err.toFixed(3)} mm`);
      } else {
        log(`  换向后续走结束 X=${endX.toFixed(4)}`);
      }
      return true;
    };

    for (let index = 1; index <= cycleCount; index += 1) {
      if (!(await runLeg(outbound || null, `第 ${index}/${cycleCount} 次来回 · 去程`, reuse))) {
        return report;
      }
      reuse = null;
      const back = outbound === "向右" ? "向左" : "向右";
      if (!(await runLeg(back, `第 ${index}/${cycleCount} 次来回 · 回程`, null))) {
        return report;
      }
    }
    report.detail = "完成";
    return report;
  } catch (err) {
    report.detail = `FAIL: ${err.message || err}`;
    log(report.detail);
    if (!halted()) {
      await softStop();
    }
    return report;
  } finally {
    if (changed) {
      try {
        await send(feedOverrideCommand(100));
        log("恢复进给倍率 100%");
      } catch {
        /* 恢复失败仍给出结论 */
      }
    }
    log(summary(report));
  }
}

function summary(report) {
  let state = "NG";
  if (String(report.detail).startsWith("STOPPED")) {
    state = "STOPPED";
  } else if (report.checksFail === 0 && report.checksOk > 0 && report.detail === "完成") {
    state = "OK";
  }
  const where = report.direction || "未移动";
  const times = report.cycles && report.direction === "来回" ? ` ${report.cycles}次` : "";
  return `${state} | 进给倍率自动测试 ${where}${times} 校验=${report.checksOk}/${report.checksOk + report.checksFail}`;
}

function coerceCycles(value) {
  const cycles = Math.trunc(Number(value));
  if (!Number.isFinite(cycles) || cycles < 1) {
    return 1;
  }
  return Math.min(999, cycles);
}

async function waitUntil(query, stopWait, predicate, timeoutMs) {
  let elapsed = 0;
  while (elapsed <= timeoutMs) {
    if (await stopWait(0)) {
      return false;
    }
    const text = await query();
    if (isAlarm(text)) {
      return false;
    }
    if (predicate(text)) {
      return true;
    }
    if (await stopWait(200)) {
      return false;
    }
    elapsed += 200;
  }
  return false;
}

async function waitOverride(query, stopWait, pct, expectFeed) {
  let elapsed = 0;
  let last = "没有状态";
  const tol = Math.max(15, Math.abs(expectFeed) * 0.2);
  while (elapsed <= 2000) {
    if (await stopWait(0)) {
      return [false, "STOPPED"];
    }
    const text = await query();
    const data = mergeStatus(text);
    if (isAlarm(text, data)) {
      return [false, alarmDetail(text)];
    }
    if (isIdle(data)) {
      return [false, "运动已结束，来不及核对这一档倍率"];
    }
    const name = statusName(data);
    if (HOLD.has(name)) {
      return [false, "运动被暂停"];
    }
    const gotPct = parseFeedPct(data);
    const gotFs = parseFs(data);
    const pctOk = gotPct != null && Math.abs(gotPct - pct) <= 1;
    const fsOk = gotFs != null && Math.abs(gotFs - expectFeed) <= tol;
    last = `FR/FB=${gotPct ?? "—"} FS=${gotFs ?? "—"} 期望 ${trim(pct)}% / ${expectFeed.toFixed(0)} mm/min（±${tol.toFixed(0)}）`;
    if (pctOk && fsOk && isMovingText(text)) {
      return [true, last];
    }
    if (await stopWait(200)) {
      return [false, "STOPPED"];
    }
    elapsed += 200;
  }
  return [false, `超时 ${last}`];
}

async function waitIdle(query, stopWait, timeoutMs) {
  let elapsed = 0;
  let last = "";
  while (elapsed <= timeoutMs) {
    if (await stopWait(0)) {
      return [false, "STOPPED"];
    }
    last = await query();
    const data = mergeStatus(last);
    if (isAlarm(last, data)) {
      return [false, last];
    }
    if (isIdle(data)) {
      return [true, last];
    }
    if (await stopWait(250)) {
      return [false, "STOPPED"];
    }
    elapsed += 250;
  }
  return [false, String(last || "无状态").replace(/\n/g, " ").slice(0, 120)];
}

function motionTimeout(distance, feed, pcts) {
  const slow = Math.max((Math.min(...pcts) || 50) / 100, 0.2);
  const seconds = (Math.abs(distance) / (Math.max(feed, 1) * slow)) * 60;
  return Math.min(300, Math.max(30, seconds * 2 + 10)) * 1000;
}

function parseMposX(data) {
  const raw = data?.MPos;
  if (raw == null || String(raw).trim() === "") {
    return null;
  }
  const value = Number(String(raw).split(",")[0]);
  return Number.isFinite(value) ? value : null;
}

function parseFeedPct(data) {
  for (const key of ["FB", "FR"]) {
    if (data?.[key]) {
      return parseNum(data[key]);
    }
  }
  if (data?.Ov) {
    return parseNum(data.Ov);
  }
  return null;
}

function parseFs(data) {
  const raw = String(data?.FS || "").trim();
  return raw ? parseNum(raw.split(",")[0]) : null;
}

function parseNum(raw) {
  const text = String(raw || "").trim().replace(/%$/, "");
  const value = Number(text.split(",")[0]);
  return Number.isFinite(value) ? value : null;
}

function statusName(data) {
  return String(data?.status || "").trim().toLowerCase();
}

function isIdle(data) {
  return IDLE.has(statusName(data));
}

function isMovingText(text) {
  return MOVING.has(statusName(mergeStatus(text)));
}

function isAlarm(text, data) {
  const name = statusName(data || mergeStatus(text));
  return name.startsWith("alarm") || /<(?:Alarm|ALARM)\b/.test(String(text || ""));
}

function alarmDetail(text) {
  const match = String(text || "").match(/<Alarm[^>]*>/i);
  return match ? match[0].slice(0, 160) : "报警";
}

function clamp(value, min, max) {
  if (!Number.isFinite(value)) {
    return min;
  }
  return Math.min(max, Math.max(min, value));
}

function trim(value) {
  return String(value).replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, "");
}

function createClock(sleepFn) {
  let now = 0;
  return {
    now: () => now,
    async wait(ms) {
      if (ms > 0) {
        await sleepFn(ms);
        now += ms;
      }
    },
  };
}
