/** 网页侧的换算、状态行和点动指令。不引用桌面程序。 */

const CRC16_TABLE = [
  0x0000, 0x1021, 0x2042, 0x3063, 0x4084, 0x50a5, 0x60c6, 0x70e7,
  0x8108, 0x9129, 0xa14a, 0xb16b, 0xc18c, 0xd1ad, 0xe1ce, 0xf1ef,
  0x1231, 0x0210, 0x3273, 0x2252, 0x52b5, 0x4294, 0x72f7, 0x62d6,
  0x9339, 0x8318, 0xb37b, 0xa35a, 0xd3bd, 0xc39c, 0xf3ff, 0xe3de,
  0x2462, 0x3443, 0x0420, 0x1401, 0x64e6, 0x74c7, 0x44a4, 0x5485,
  0xa56a, 0xb54b, 0x8528, 0x9509, 0xe5ee, 0xf5cf, 0xc5ac, 0xd58d,
  0x3653, 0x2672, 0x1611, 0x0630, 0x76d7, 0x66f6, 0x5695, 0x46b4,
  0xb75b, 0xa77a, 0x9719, 0x8738, 0xf7df, 0xe7fe, 0xd79d, 0xc7bc,
  0x48c4, 0x58e5, 0x6886, 0x78a7, 0x0840, 0x1861, 0x2802, 0x3823,
  0xc9cc, 0xd9ed, 0xe98e, 0xf9af, 0x8948, 0x9969, 0xa90a, 0xb92b,
  0x5af5, 0x4ad4, 0x7ab7, 0x6a96, 0x1a71, 0x0a50, 0x3a33, 0x2a12,
  0xdbfd, 0xcbdc, 0xfbbf, 0xeb9e, 0x9b79, 0x8b58, 0xbb3b, 0xab1a,
  0x6ca6, 0x7c87, 0x4ce4, 0x5cc5, 0x2c22, 0x3c03, 0x0c60, 0x1c41,
  0xedae, 0xfd8f, 0xcdec, 0xddcd, 0xad2a, 0xbd0b, 0x8d68, 0x9d49,
  0x7e97, 0x6eb6, 0x5ed5, 0x4ef4, 0x3e13, 0x2e32, 0x1e51, 0x0e70,
  0xff9f, 0xefbe, 0xdfdd, 0xcffc, 0xbf1b, 0xaf3a, 0x9f59, 0x8f78,
  0x9188, 0x81a9, 0xb1ca, 0xa1eb, 0xd10c, 0xc12d, 0xf14e, 0xe16f,
  0x1080, 0x00a1, 0x30c2, 0x20e3, 0x5004, 0x4025, 0x7046, 0x6067,
  0x83b9, 0x9398, 0xa3fb, 0xb3da, 0xc33d, 0xd31c, 0xe37f, 0xf35e,
  0x02b1, 0x1290, 0x22f3, 0x32d2, 0x4235, 0x5214, 0x6277, 0x7256,
  0xb5ea, 0xa5cb, 0x95a8, 0x8589, 0xf56e, 0xe54f, 0xd52c, 0xc50d,
  0x34e2, 0x24c3, 0x14a0, 0x0481, 0x7466, 0x6447, 0x5424, 0x4405,
  0xa7db, 0xb7fa, 0x8799, 0x97b8, 0xe75f, 0xf77e, 0xc71d, 0xd73c,
  0x26d3, 0x36f2, 0x0691, 0x16b0, 0x6657, 0x7676, 0x4615, 0x5634,
  0xd94c, 0xc96d, 0xf90e, 0xe92f, 0x99c8, 0x89e9, 0xb98a, 0xa9ab,
  0x5844, 0x4865, 0x7806, 0x6827, 0x18c0, 0x08e1, 0x3882, 0x28a3,
  0xcb7d, 0xdb5c, 0xeb3f, 0xfb1e, 0x8bf9, 0x9bd8, 0xabbb, 0xbb9a,
  0x4a75, 0x5a54, 0x6a37, 0x7a16, 0x0af1, 0x1ad0, 0x2ab3, 0x3a92,
  0xfd2e, 0xed0f, 0xdd6c, 0xcd4d, 0xbdaa, 0xad8b, 0x9de8, 0x8dc9,
  0x7c26, 0x6c07, 0x5c64, 0x4c45, 0x3ca2, 0x2c83, 0x1ce0, 0x0cc1,
  0xef1f, 0xff3e, 0xcf5d, 0xdf7c, 0xaf9b, 0xbfba, 0x8fd9, 0x9ff8,
  0x6e17, 0x7e36, 0x4e55, 0x5e74, 0x2e93, 0x3eb2, 0x0ed1, 0x1ef0,
];

export function calculateCrc16(bytes) {
  let crc = 0xffff;
  for (const byte of bytes) {
    crc = ((crc << 8) ^ CRC16_TABLE[((crc >> 8) ^ byte) & 0xff]) & 0xffff;
  }
  return crc;
}

export function parseHexBytes(text) {
  const compact = String(text || "").replace(/0x/gi, "").replace(/[^0-9a-f]/gi, "");
  if (!compact || compact.length % 2) {
    throw new Error("十六进制字节数须成对");
  }
  return Buffer.from(compact, "hex");
}

export const MOTOR_LABELS = {
  jst_hxl: "JST/HXL（2极）",
  dc: "德磁DC（4极）",
};

const DC_HZ_CLAMP = 599.0;
const DC_RPM_CLAMP_FROM = 17970.0;

export function rpmPerHz(motor = "jst_hxl") {
  return motor === "dc" ? 30.0 : 60.0;
}

export function rpmToHz(rpm, motor = "jst_hxl") {
  const value = Number(rpm);
  if (!Number.isFinite(value) || value < 0) {
    throw new Error("转速不能为负");
  }
  const hz = value / rpmPerHz(motor);
  if (motor === "dc" && value >= DC_RPM_CLAMP_FROM && hz > 0) {
    return DC_HZ_CLAMP;
  }
  return hz;
}

export function hzToRpm(hz, motor = "jst_hxl") {
  const value = Number(hz);
  if (!Number.isFinite(value) || value < 0) {
    throw new Error("频率不能为负");
  }
  return value * rpmPerHz(motor);
}

export function hzToRegister(hz) {
  const value = Number(hz);
  if (!Number.isFinite(value) || value < 0) {
    throw new Error("频率不能为负");
  }
  return Math.round(value * 100);
}

export function formatHz(hz) {
  return Number(hz).toFixed(2);
}

export function formatRpm(rpm) {
  const value = Number(rpm);
  if (Math.abs(value - Math.round(value)) < 1e-6) {
    return String(Math.round(value));
  }
  return value.toFixed(2);
}

export function convertTool(op, input, options = {}) {
  const text = String(input ?? "").trim();
  if (op === "crc") {
    const bytes = parseHexBytes(text);
    const crc = calculateCrc16(bytes);
    const low = crc & 0xff;
    const high = (crc >> 8) & 0xff;
    return `CRC ${crc.toString(16).toUpperCase().padStart(4, "0")}，小端 ${hexByte(low)} ${hexByte(high)}`;
  }
  if (op === "hex-ascii") {
    return parseHexBytes(text).toString("utf8");
  }
  if (op === "ascii-hex") {
    return Buffer.from(text, "utf8").toString("hex").toUpperCase().replace(/(..)/g, "$1 ").trim();
  }
  if (op === "hex-dec") {
    return String(parseInt(text.replace(/^0x/i, ""), 16));
  }
  if (op === "dec-hex") {
    const value = Number(text);
    if (!Number.isFinite(value)) {
      throw new Error("不是十进制数字");
    }
    return Math.trunc(value).toString(16).toUpperCase();
  }
  if (op === "vfd-rpm-hz" || op === "vfd-hz-rpm") {
    const motor = options.motor === "dc" ? "dc" : "jst_hxl";
    const number = Number(String(text).replace("，", "."));
    if (!Number.isFinite(number)) {
      throw new Error(op === "vfd-rpm-hz" ? "转速格式错误" : "频率格式错误");
    }
    if (op === "vfd-rpm-hz") {
      const hz = rpmToHz(number, motor);
      return `${formatHz(hz)} Hz（寄存器 ${hzToRegister(hz)}）`;
    }
    return `${formatRpm(hzToRpm(number, motor))} rpm`;
  }
  throw new Error("未知换算");
}

export function buildJog(axis, sign, distance, feed) {
  const name = String(axis || "").toUpperCase();
  if (!["X", "Y", "Z", "A"].includes(name)) {
    throw new Error("轴无效");
  }
  const dist = Number(distance);
  const rate = Number(feed);
  if (!(dist > 0) || !(rate > 0)) {
    throw new Error("距离和速度须大于 0");
  }
  const signed = sign < 0 ? `-${dist}` : String(dist);
  return `$J=G21G91${name}${signed}F${rate}`;
}

export function buildAStep(sign, step, feed) {
  const amount = Number(step);
  const rate = Number(feed);
  if (!(amount > 0) || !(rate > 0)) {
    throw new Error("步长和速度须大于 0");
  }
  const signed = sign < 0 ? `-${amount}` : String(amount);
  return `G91 G1 A${signed} F${rate}`;
}

export function buildSpindle(direction, speed) {
  if (direction === "stop") {
    return "M05";
  }
  const value = Number(speed);
  if (!(value >= 0)) {
    throw new Error("转速无效");
  }
  if (direction === "ccw") {
    return `M04 S${value}`;
  }
  return `M03 S${value}`;
}

export function parseStatusLine(text) {
  const matched = String(text || "").match(/<([^>\n]+)>/);
  return matched ? matched[1] : "";
}

export function isPeriodicStatus(text) {
  return /MPos:/.test(text) || /<(Ready|Idle|Moving|Homing|Alarm|Run|Hold)/i.test(text);
}

export function parseDollarLine(text) {
  const matched = String(text || "").match(/\$(\d+)\s*=\s*([^\s<]+)/);
  if (!matched) {
    return null;
  }
  return { num: Number(matched[1]), value: matched[2] };
}

function hexByte(value) {
  return value.toString(16).toUpperCase().padStart(2, "0");
}
