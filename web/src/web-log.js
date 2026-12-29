import fs from "node:fs";
import path from "node:path";

const KEEP = 30;

function stamp(date) {
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}_${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`;
}

function prune(dir, current) {
  const files = fs.readdirSync(dir)
    .filter((name) => /^web_\d{8}_\d{6}.*\.txt$/.test(name))
    .map((name) => path.join(dir, name))
    .filter((file) => file !== current);
  files.sort((left, right) => fs.statSync(right).mtimeMs - fs.statSync(left).mtimeMs);
  for (const file of files.slice(KEEP - 1)) {
    try {
      fs.unlinkSync(file);
    } catch {
      /* 正在被其他进程写入时跳过 */
    }
  }
}

export function openWebLog(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const now = new Date();
  const name = `web_${stamp(now)}_${process.pid}.txt`;
  const file = path.join(dir, name);
  const header = `# 小屏网页日志 ${now.toLocaleString("zh-CN", { hour12: false })}\n`;
  fs.writeFileSync(file, header, "utf8");
  prune(dir, file);
  let waiting = "";
  let writing = Promise.resolve();
  let queued = null;
  return {
    file,
    name,
    hint: `log/${name}`,
    /** 异步追加；写完才 resolve。写盘期间新来的行合并成一次写入。 */
    append(lines) {
      waiting += [].concat(lines).map((line) => `${line}\n`).join("");
      if (!queued) {
        queued = writing.catch(() => {}).then(() => {
          const text = waiting;
          waiting = "";
          queued = null;
          return fs.promises.appendFile(file, text, "utf8");
        });
        writing = queued;
      }
      return queued;
    },
    /** 等已提交的行全部落盘。 */
    async flush() {
      await writing.catch(() => {});
    },
  };
}
