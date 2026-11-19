/** 外设第四轴快速往返。A± 后核对 MPos.A，可选同步走一圈 XY。 */
import { alarmCode, isIdle, parseMpos, stopped, waitSec } from "./motion.js";

export function parseAxisA(text) {
  const parts = parseMpos(text);
  if (!parts || !Number.isFinite(parts[3])) {
    return null;
  }
  return parts[3];
}

function finish(result, done, lost, maxError, extra) {
  const summary = `${result} | 第四轴老化 轮次=${done} 丢步=${lost} 最大误差=${maxError.toFixed(4)}°`;
  return {
    result,
    rounds: done,
    lost,
    maxError,
    detail: extra ? `${summary} ${extra}` : summary,
  };
}

async function waitIdle(io, timeoutSec) {
  const started = Date.now();
  const limit = Math.max(0.3, timeoutSec) * 1000;
  while (Date.now() - started < limit) {
    if (stopped(io)) {
      return "stop";
    }
    const text = await io.query();
    if (alarmCode(text) != null) {
      return "alarm";
    }
    if (isIdle(text)) {
      return "idle";
    }
    if (typeof io.sleep === "function") {
      await io.sleep(40);
    }
  }
  return "timeout";
}

async function moveAndSettle(io, command) {
  await io.send(command);
  return waitIdle(io, 60);
}

export async function runFourthAxisAging(options) {
  const io = options.io || {};
  const log = options.log || (() => {});
  const step = Math.abs(Number(options.step));
  if (!(step > 0)) {
    return finish("NG", 0, 0, 0, "步长无效");
  }
  const feed = Number(options.feed) > 0 ? Number(options.feed) : 20000;
  const requested = Math.floor(Number(options.rounds));
  const rounds = Number.isFinite(requested) && requested > 0 ? requested : 0;
  const dwellMs = Math.min(60000, Math.max(0, Number(options.dwellMs) || 0));
  const tolerance = Number(options.tolerance) > 0 ? Number(options.tolerance) : 0.05;
  const checkLost = options.checkLost !== false;
  const failOnLost = Boolean(options.failOnLost);
  const xy = Boolean(options.xy);
  const xyStep = Math.abs(Number(options.xyStep) || 5);
  const xyFeed = Number(options.xyFeed) > 0 ? Number(options.xyFeed) : 2000;
  let done = 0;
  let lost = 0;
  let maxError = 0;
  log(`第四轴快速往返: 步长 ${step}° F=${feed} 轮次=${rounds === 0 ? "无限" : rounds} 保持 ${dwellMs} ms`);
  const limit = rounds === 0 ? 100000 : rounds;
  for (let index = 0; index < limit; index += 1) {
    if (stopped(io)) {
      return finish("STOPPED", done, lost, maxError);
    }
    const origin = parseAxisA(await io.query());
    if (checkLost && origin == null) {
      log("读不到 MPos.A");
      return finish("NG", done, lost, maxError, "读不到 MPos.A");
    }
    log(`第 ${index + 1} 轮 A+${step}`);
    const forward = await moveAndSettle(io, `G91 G1 A${step} F${feed}`);
    if (forward !== "idle") {
      return finish(forward === "stop" ? "STOPPED" : "NG", done, lost, maxError, `A+ ${forward}`);
    }
    if (dwellMs > 0 && await waitSec(io, dwellMs / 1000)) {
      return finish("STOPPED", done, lost, maxError);
    }
    log(`第 ${index + 1} 轮 A-${step}`);
    const back = await moveAndSettle(io, `G91 G1 A-${step} F${feed}`);
    if (back !== "idle") {
      return finish(back === "stop" ? "STOPPED" : "NG", done, lost, maxError, `A- ${back}`);
    }
    if (dwellMs > 0 && await waitSec(io, dwellMs / 1000)) {
      return finish("STOPPED", done, lost, maxError);
    }
    if (checkLost) {
      const actual = parseAxisA(await io.query());
      if (actual == null) {
        return finish("NG", done, lost, maxError, "读不到 MPos.A");
      }
      const error = Math.abs(actual - origin);
      maxError = Math.max(maxError, error);
      if (error > tolerance) {
        lost += 1;
        log(`第 ${index + 1} 轮丢步 误差 ${error.toFixed(4)}°`);
        if (failOnLost) {
          return finish("NG", done, lost, maxError, `丢步 ${error.toFixed(4)}°`);
        }
      } else {
        log(`第 ${index + 1} 轮回到起点 误差 ${error.toFixed(4)}°`);
      }
    }
    if (xy && xyStep > 0) {
      for (const command of [
        `G91 G1 X${xyStep} F${xyFeed}`,
        `G91 G1 Y${xyStep} F${xyFeed}`,
        `G91 G1 X-${xyStep} F${xyFeed}`,
        `G91 G1 Y-${xyStep} F${xyFeed}`,
      ]) {
        const moved = await moveAndSettle(io, command);
        if (moved !== "idle") {
          return finish(moved === "stop" ? "STOPPED" : "NG", done, lost, maxError, `XY ${moved}`);
        }
      }
    }
    done += 1;
  }
  return finish(lost > 0 ? "NG" : "OK", done, lost, maxError);
}
