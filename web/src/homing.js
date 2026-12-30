/** 回零测试：单次/反复回零、行程摸底。 */
import { alarmCode, isIdle, parseMpos, stopped, waitIdle, waitSec } from "./motion.js";

const HOME = { X: "$HX", Y: "$HY", Z: "$HZ", A: "$HA", ALL: "$H" };
const FAR_SEEK_MM = 3000;
const FAR_FEED = 50;
const BACKOFF_MM = 5;

export function homeCommand(axis) {
  return HOME[axis] || "$H";
}

function axesOf(axis) {
  if (axis === "ALL") {
    return ["X", "Y", "Z"];
  }
  return [axis];
}

function mposIndex(axis) {
  return { X: 0, Y: 1, Z: 2, A: 3 }[axis];
}

function nearZero(pos, axis) {
  if (!pos) {
    return false;
  }
  const axes = axis === "ALL" ? ["X", "Y", "Z"] : [axis];
  return axes.every((name) => {
    const value = pos[mposIndex(name)];
    return Number.isFinite(value) && Math.abs(value) <= 0.05;
  });
}

async function moveRelative(io, log, axis, signed, feed) {
  const command = `G21 G91 G1 ${axis}${signed} F${feed}`;
  log(`  预移: ${command}`);
  await io.send(command);
  const done = await waitIdle(io, 120);
  await io.send("G90");
  return done;
}

export async function runHomeOnce(options) {
  const io = options.io;
  const log = options.log || (() => {});
  const axis = options.axis || "ALL";
  const command = homeCommand(axis);
  if (stopped(io)) {
    return { result: "STOPPED", detail: "已停止" };
  }
  if (options.reverse && axis !== "A") {
    const sign = options.sign === "+" ? "+" : "-";
    if (options.mode === "far") {
      for (const name of axesOf(axis)) {
        const sought = await seekHardLimit(io, log, name, sign);
        if (!sought.ok) {
          return { result: sought.detail === "已停止" ? "STOPPED" : "NG", detail: sought.detail };
        }
        log(`  ${name} 该方向行程约 ${sought.travel.toFixed(2)} mm`);
      }
    } else {
      const feed = Math.max(50, Number(options.feed) || 1000);
      for (const name of axesOf(axis)) {
        const distance = Math.max(0, Math.min(500, Number(options.distances?.[name]) || 0));
        if (!(distance > 0)) {
          continue;
        }
        const signed = sign === "+" ? String(distance) : `-${distance}`;
        const moved = await moveRelative(io, log, name, signed, feed);
        if (!moved.ok) {
          return { result: moved.detail === "已停止" ? "STOPPED" : "NG", detail: `反向预移失败: ${moved.detail}` };
        }
      }
    }
  }
  log(`回零 ${command}`);
  const started = typeof io.now === "function" ? io.now() : Date.now();
  await io.send(command);
  const done = await waitIdle(io, options.mode === "far" ? 300 : 180);
  const elapsed = ((typeof io.now === "function" ? io.now() : Date.now()) - started) / 1000;
  if (!done.ok) {
    return { result: done.detail === "已停止" ? "STOPPED" : "NG", detail: done.detail, elapsed };
  }
  const pos = parseMpos(done.text) || parseMpos(await io.query());
  const ok = nearZero(pos, axis);
  const detail = ok ? `MPos≈0（${elapsed.toFixed(2)}s）` : `回零后坐标偏离 ${JSON.stringify(pos)}`;
  log(detail);
  return { result: ok ? "OK" : "NG", detail, elapsed };
}

async function seekHardLimit(io, log, axis, sign) {
  const before = parseMpos(await io.query());
  const step = sign === "+" ? "+" : "-";
  const command = `G21 G91 G1 ${axis}${step}${FAR_SEEK_MM} F${FAR_FEED}`;
  log(`  摸硬限位: ${command}`);
  await io.send(command);
  const start = typeof io.now === "function" ? io.now() : Date.now();
  let last = "";
  while (((typeof io.now === "function" ? io.now() : Date.now()) - start) / 1000 < 90) {
    if (stopped(io)) {
      return { ok: false, detail: "已停止", travel: 0 };
    }
    last = (await io.query()) || "";
    if (alarmCode(last) === 1 || isIdle(last)) {
      break;
    }
    if (await waitSec(io, 0.25)) {
      return { ok: false, detail: "已停止", travel: 0 };
    }
  }
  if (alarmCode(last) !== 1 && !isIdle(last)) {
    return { ok: false, detail: `${axis} 未触发硬限位`, travel: 0 };
  }
  const hit = parseMpos(last) || parseMpos(await io.query());
  const index = mposIndex(axis);
  const travel = before && hit ? Math.abs(hit[index] - before[index]) : 0;
  await io.send("$X");
  await waitSec(io, 0.3);
  const back = sign === "+" ? "-" : "+";
  await io.send(`G21 G91 G1 ${axis}${back}${BACKOFF_MM} F300`);
  await waitIdle(io, 30, { allowAlarm: 1 });
  await io.send("G90");
  return { ok: true, detail: "已退离限位", travel };
}

export async function runHomeRepeat(options) {
  const count = Math.max(1, Number(options.count) || 1);
  const gap = Math.max(0, Number(options.intervalMs) || 0) / 1000;
  const steps = options.mode === "axes"
    ? ["X", "Y", "Z"]
    : options.mode === "both"
      ? ["X", "Y", "Z", "ALL"]
      : ["ALL"];
  let passed = 0;
  const times = [];
  for (let round = 1; round <= count; round += 1) {
    for (const axis of steps) {
      options.log?.(`—— 第 ${round}/${count} 轮 ${homeCommand(axis)} ——`);
      const one = await runHomeOnce({ ...options, axis });
      if (one.result !== "OK") {
        return { ...one, passed, times };
      }
      passed += 1;
      if (Number.isFinite(one.elapsed)) {
        times.push(one.elapsed);
      }
      if ((round < count || axis !== steps[steps.length - 1]) && await waitSec(options.io, gap)) {
        return { result: "STOPPED", detail: "已停止", passed, times };
      }
    }
  }
  const avg = times.length ? times.reduce((sum, value) => sum + value, 0) / times.length : 0;
  return { result: "OK", detail: `完成 ${passed} 次，平均 ${avg.toFixed(2)}s`, passed, times };
}

export async function runTravelSurvey(options) {
  const axes = (options.axes || ["X", "Y", "Z"]).filter((axis) => ["X", "Y", "Z"].includes(axis));
  const rounds = Math.max(1, Number(options.rounds) || 1);
  const travels = [];
  if (!axes.length) {
    return { result: "NG", detail: "请至少选一个轴", travels };
  }
  for (let round = 1; round <= rounds; round += 1) {
    options.log?.(`—— 行程摸底 ${round}/${rounds}：先回零 ——`);
    const homed = await runHomeOnce({ ...options, axis: "ALL", reverse: false });
    if (homed.result !== "OK") {
      return { ...homed, travels };
    }
    for (const axis of axes) {
      for (const sign of ["-", "+"]) {
        const sought = await seekHardLimit(options.io, options.log || (() => {}), axis, sign);
        if (!sought.ok) {
          return { result: sought.detail === "已停止" ? "STOPPED" : "NG", detail: sought.detail, travels };
        }
        travels.push({ axis, sign, travel: sought.travel });
        options.log?.(`${axis}${sign} 行程 ${sought.travel.toFixed(2)} mm`);
      }
    }
  }
  return { result: "OK", detail: travels.map((item) => `${item.axis}${item.sign}=${item.travel.toFixed(2)}`).join(" "), travels };
}
