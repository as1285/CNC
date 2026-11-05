/**
 * 云端版本：本机 Python 调 AWS IoT 影子。凭证仍走桌面同一套 profile，不经过浏览器。
 */
import { spawn, spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DEFAULT_REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const CANDIDATES = [
  ["py", "-3"],
  ["python3.11"],
  ["python3"],
  ["python"],
];

let pythonArgs = undefined;

export function repoRoot() {
  const custom = String(process.env.CNC_REPO_ROOT || "").trim();
  return custom || DEFAULT_REPO;
}

export function pythonInvocation() {
  if (pythonArgs !== undefined) {
    return pythonArgs;
  }
  const custom = String(process.env.CNC_PYTHON || "").trim();
  const list = custom ? [custom.split(/\s+/)] : CANDIDATES;
  for (const args of list) {
    const probe = spawnSync(
      args[0],
      [...args.slice(1), "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"],
      { windowsHide: true },
    );
    if (probe.status === 0) {
      pythonArgs = args;
      return pythonArgs;
    }
  }
  pythonArgs = null;
  return null;
}

export function runBridge(payload, onEvent, hooks = {}, bridgeModule = "core.iot_shadow_bridge") {
  const args = pythonInvocation();
  if (!args) {
    return Promise.reject(new Error("本机没有 Python 3.11，云端版本无法查询"));
  }
  return new Promise((resolve, reject) => {
    const child = spawn(args[0], [...args.slice(1), "-m", bridgeModule], {
      cwd: repoRoot(),
      windowsHide: true,
      env: { ...process.env, PYTHONIOENCODING: "utf-8", PYTHONUTF8: "1" },
    });
    hooks.onChild?.(child);
    let buffer = "";
    let stderr = "";
    let result = null;
    child.stdout.on("data", (chunk) => {
      buffer += chunk.toString("utf8");
      let index = buffer.indexOf("\n");
      while (index >= 0) {
        const line = buffer.slice(0, index).trim();
        buffer = buffer.slice(index + 1);
        index = buffer.indexOf("\n");
        if (!line) {
          continue;
        }
        let event;
        try {
          event = JSON.parse(line);
        } catch {
          continue;
        }
        if (event.event === "progress") {
          onEvent?.(event);
        } else if (event.event === "result" || typeof event.ok === "boolean") {
          result = event;
        }
      }
    });
    child.stderr.on("data", (chunk) => {
      stderr += chunk.toString("utf8");
    });
    child.on("error", (err) => reject(err));
    child.on("close", (code) => {
      if (result?.ok) {
        resolve(result);
        return;
      }
      const message = result?.message || stderr.trim() || `云端查询失败（${code ?? "无退出码"}）`;
      reject(new Error(message));
    });
    child.stdin.end(JSON.stringify(payload ?? {}));
  });
}

export function createCloudJobs() {
  let current = null;
  let seq = 0;
  let refreshedAt = 0;

  function snapshot(job) {
    if (!job) {
      return { running: false };
    }
    return {
      id: job.id,
      op: job.op,
      running: job.running,
      progress: job.progress,
      result: job.result,
      error: job.error,
    };
  }

  async function start(op, payload) {
    if (op !== "compare" && op !== "refresh") {
      throw new Error("未知云端操作");
    }
    if (current?.running) {
      throw new Error("已有云端任务在进行");
    }
    if (op === "refresh" && refreshedAt > 0) {
      const remain = 5 - (Date.now() - refreshedAt) / 1000;
      if (remain > 0) {
        throw new Error(`${Math.ceil(remain)} 秒后可刷新`);
      }
    }
    const job = {
      id: String(++seq),
      op,
      running: true,
      progress: null,
      result: null,
      error: "",
      child: null,
    };
    current = job;
    runBridge({ op, ...payload }, (event) => {
      job.progress = event;
    }, {
      onChild(child) {
        job.child = child;
      },
    }).then((event) => {
      job.result = event.result ?? event;
      job.running = false;
      if (op === "refresh") {
        refreshedAt = Date.now();
      }
    }).catch((err) => {
      job.error = err.message || "云端任务失败";
      job.running = false;
    });
    return snapshot(job);
  }

  return {
    meta: () => runBridge({ op: "meta" }).then((event) => event.result),
    saveExpected: (prefix, expected) => runBridge({ op: "save-expected", prefix, expected }).then((event) => event.result),
    query: (sn) => runBridge({ op: "query", sn }).then((event) => event.result),
    start,
    get: (id) => (current && current.id === id ? snapshot(current) : null),
    current: () => snapshot(current),
    cancel() {
      if (current?.child && current.running) {
        current.child.kill();
        current.error = "已停止";
        current.running = false;
      }
    },
  };
}
