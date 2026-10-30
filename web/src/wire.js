/**
 * 小屏 gRPC 文本指令的线上格式。
 * 与桌面程序 core/wifi_wire.py 的 command_to_wifi_wire 对齐，这里不引用桌面代码。
 */

const REALTIME_BYTES = new Set([
  0x85, 0x18, 0x19, 0xe4, 0xe5, 0xe6, 0x21, 0x7e, 0x3f,
]);

function realtimeByte(value) {
  const byte = value & 0xff;
  if (byte >= 32 && byte <= 126) {
    return Buffer.from([byte]);
  }
  const hex = byte.toString(16).toUpperCase().padStart(2, "0");
  return Buffer.from(`0x${hex}\n`, "ascii");
}

export function commandToWifiWire(command) {
  const stripped = String(command ?? "").trim();
  if (!stripped) {
    throw new Error("指令为空");
  }
  const hex = stripped.match(/^0x([0-9a-f]{1,2})$/i);
  if (hex) {
    return realtimeByte(parseInt(hex[1], 16));
  }
  const chars = [...stripped];
  if (chars.length === 1) {
    const code = stripped.codePointAt(0);
    const realtimeRange = (code >= 0xc0 && code <= 0xcf) || (code >= 0xd0 && code <= 0xd7);
    if (REALTIME_BYTES.has(code) || realtimeRange) {
      return realtimeByte(code);
    }
  }
  if (stripped.endsWith("\n") || stripped.endsWith("\r")) {
    return Buffer.from(stripped, "utf8");
  }
  return Buffer.from(`${stripped}\n`, "utf8");
}

export function formatRx(buffer) {
  const buf = Buffer.from(buffer ?? []);
  if (!buf.length) {
    return "";
  }
  if (buf.includes(0xfe)) {
    return hexDump(buf);
  }
  const text = buf.toString("utf8");
  if (text.includes("\uFFFD")) {
    return hexDump(buf);
  }
  return text;
}

function hexDump(buf) {
  return [...buf].map((b) => b.toString(16).toUpperCase().padStart(2, "0")).join(" ");
}

const PASSWORD_HINTS = [
  "password",
  "access code",
  "access_code",
  "unauthenticated",
  "permission denied",
  "unauthorized",
  "密码",
  "鉴权",
  "未授权",
  "认证",
];

export function formatGrpcConnectFailure(detail, codeName = "") {
  const blob = `${codeName}\n${detail || ""}`.toUpperCase();
  if (blob.includes("UNIMPLEMENTED")) {
    return "小屏 gRPC 连接失败: 密码错误";
  }
  return `小屏 gRPC 连接失败: ${formatGrpcStatusZh(detail, codeName)}`;
}

export function formatGrpcStatusZh(detail, codeName = "") {
  const text = String(detail || "").trim();
  const blob = `${codeName}\n${text}`.toUpperCase();
  if (blob.includes("UNIMPLEMENTED")) {
    return "小屏未实现该接口（协议版本不匹配或功能未开通）";
  }
  if (blob.includes("UNAVAILABLE")) {
    return "小屏暂时不可用（服务未就绪或网络不通）";
  }
  if (blob.includes("DEADLINE_EXCEEDED") || blob.includes("DEADLINE EXCEEDED")) {
    return "连接超时（对端无响应）";
  }
  if (blob.includes("UNAUTHENTICATED")) {
    return "鉴权失败（密码错误或未授权）";
  }
  if (blob.includes("PERMISSION_DENIED")) {
    return "权限不足（密码错误或无访问权限）";
  }
  if (blob.includes("NOT_FOUND")) {
    return "小屏未找到对应服务";
  }
  if (blob.includes("RESOURCE_EXHAUSTED")) {
    return "小屏资源不足或连接数已满";
  }
  if (blob.includes("INTERNAL")) {
    return "小屏内部错误";
  }
  if (PASSWORD_HINTS.some((hint) => text.toLowerCase().includes(hint))) {
    return `小屏 gRPC 密码错误: ${text}`;
  }
  if (text && [...text].some((ch) => ch >= "\u4e00" && ch <= "\u9fff")) {
    return text;
  }
  return text || codeName || "未知错误";
}
