/**
 * 机器信息页：解析状态行、MS 位和 $PL 丢包，供网页展示。
 * 字段含义对齐桌面 machine_info / cnc4_protocol。
 */

export const STATUS_FIELD_LABELS = {
  Ready: "设备状态 Ready",
  Idle: "设备状态 Idle",
  Alarm: "设备状态 Alarm",
  Hold: "设备状态 Hold",
  Pause: "设备状态 Pause",
  Moving: "设备状态 Moving",
  Homing: "设备状态 Homing",
  Run: "设备状态 Run",
  MPos: "机械坐标 MPos",
  WPos: "工件坐标 WPos",
  T: "当前刀号 T",
  F: "进给速度 F",
  S: "主轴转速 S",
  M: "主轴状态 M (3正转/4反转/5停)",
  G: "工件坐标系 G",
  ST: "主轴温度 ST",
  LD: "激光测距 LD",
  SR: "主轴倍率 SR (%)",
  FR: "进给倍率 FR (%)",
  SF: "主轴倍率 SF (%)",
  FB: "加工速率倍率 FB (%)",
  FP: "风扇速度百分比 FP (%)",
  BS: "前螺杆百分比 BS (%)",
  LS: "左螺杆百分比 LS (%)",
  RS: "右螺杆百分比 RS (%)",
  TM: "刀库舵机状态码 TM",
  CM: "夹紧电机状态码 CM",
  PM: "探针电机状态码 PM",
  Bf: "缓存区剩余 Bf",
  FS: "实际进给与主轴速度 FS",
  Ln: "当前执行行数 Ln",
  Pc: "探针电机电流 Pc",
  Cc: "夹紧电机电流 Cc",
  Ic: "变频器工作电流 Ic",
  MS: "机器状态位 MS",
};

export const MS_SPEC = [
  ["左水箱状态", { 1: "有", 0: "无" }],
  ["右水箱状态", { 1: "有", 0: "无" }],
  ["执行Gcode", { 1: "是", 0: "否" }],
  ["激光测距", { 1: "开", 0: "关" }],
  ["防护门", { 1: "开", 0: "关" }],
  ["照明灯", { 1: "开", 0: "关" }],
  ["空气过滤", { 1: "开", 0: "关" }],
  ["回过零点", { 1: "是", 0: "否" }],
  ["主轴风扇", { 1: "开", 0: "关" }],
  ["真空吸盘", { 1: "开", 0: "关" }],
  ["刀库安装位置", { 1: "竖", 0: "横" }],
  ["毛刷状态", { 1: "有", 0: "无" }],
  ["手轮", { 1: "有", 0: "无" }],
  ["副控制器", { 1: "有", 0: "无" }],
  ["第四轴", { 1: "有", 0: "无" }],
  ["电动虎钳", { 1: "有", 0: "无" }],
  ["主轴末端板", { 1: "有", 0: "无" }],
  ["RFID通信", { 1: "有", 0: "无" }],
  ["激光器", { 1: "有", 0: "无" }],
  ["刀库", { 1: "有", 0: "无" }],
  ["前螺杆电机开关", { 2: "反转", 1: "正转", 0: "关" }],
  ["左螺杆电机开关", { 2: "反转", 1: "正转", 0: "关" }],
  ["右螺杆电机开关", { 2: "反转", 1: "正转", 0: "关" }],
  ["前螺杆电机状态", { 0: "正常", 1: "异常" }],
  ["左螺杆电机状态", { 0: "正常", 1: "异常" }],
  ["右螺杆电机状态", { 0: "正常", 1: "异常" }],
  ["通信状态重置", { 0: "无需", 1: "需要" }],
  ["刀库舵机状态", { 1: "开", 0: "关", 2: "中间", 3: "正在运动" }],
  ["拉刀主轴状态", { 0: "松", 1: "紧", 2: "中间", 3: "正在运动", 4: "限位异常", 5: "急停态未知", 6: "紧刀中", 7: "松刀中" }],
  ["探针升缩状态", { 0: "升", 1: "降", 2: "中间", 3: "正在运动", 4: "限位异常", 5: "急停态未知", 6: "下降中", 7: "上升中" }],
  ["冷却喷出", { 0: "关", 1: "左", 2: "右" }],
  ["吹渣气嘴", { 0: "关", 1: "左后", 2: "右后", 3: "左中", 4: "右中", 5: "摄像头吹渣" }],
  ["安全模式", { 0: "关闭", 1: "打开" }],
  ["排渣门传感器", { 0: "关闭", 1: "打开" }],
  ["排渣管道传感器", { 0: "断开", 1: "连接" }],
  ["外部EEPROM存在", { 0: "无", 1: "有" }],
  ["主轴灯光状态", { 0: "关", 1: "开" }],
  ["虎钳加紧状态", {
    0: "松开",
    1: "夹紧",
    2: "从松开到静止",
    3: "从夹紧到静止",
    4: "从松开到堵转",
    5: "从夹紧到堵转",
    6: "启动时初始静止",
    7: "从夹紧到堵转后仍持续堵转",
  }],
  ["虎钳电机报警", { 0: "未报警", 1: "报警" }],
  ["变频器通信正常", { 0: "正常", 1: "异常" }],
  ["主轴喷气状态", { 0: "未开启", 1: "开启" }],
  ["刀库舵机校准状态", { 0: "未校准", 1: "已校准", 2: "校准失败", 3: "校准中" }],
  ["拉刀松刀补偿后堵转", { 1: "堵转", 0: "不堵转" }],
  ["拉刀松刀补偿前堵转", { 1: "堵转", 0: "不堵转" }],
  ["毛刷头需要装卸", { 0: "无需装卸", 1: "需要装上毛刷", 2: "需要卸载毛刷" }],
  ["一段毛刷接入", { 0: "未接入", 1: "接入" }],
  ["二段毛刷接入", { 0: "未接入", 1: "接入" }],
];

export const PL_NAMES = ["刀库", "预留", "主轴末端板", "第四轴", "电动虎钳", "副控制器", "变频器"];

/** 固件 packet_record_obj 固定 7 路；与桌面 PL_EXPECTED_MODULES 对齐。 */
export const PL_EXPECTED_MODULES = PL_NAMES.length;

export function extractStatusLine(text) {
  const matched = String(text || "").match(/<([^>\r\n]+)>/);
  return matched ? matched[1].trim() : "";
}

export function parseStatusFields(text) {
  const body = extractStatusLine(text);
  if (!body) {
    return { fields: [], ms: "", rate: null };
  }
  const fields = [];
  let ms = "";
  const parts = body.split("|");
  for (const part of parts) {
    const item = part.trim();
    if (!item) {
      continue;
    }
    const index = item.indexOf(":");
    if (index < 0) {
      fields.push({
        key: item,
        label: STATUS_FIELD_LABELS[item] || `状态 ${item}`,
        value: item,
      });
      continue;
    }
    const key = item.slice(0, index).trim();
    const value = item.slice(index + 1).trim();
    if (key === "MS") {
      ms = value;
    }
    fields.push({
      key,
      label: STATUS_FIELD_LABELS[key] || `字段 ${key}`,
      value,
    });
  }
  return { fields, ms, rate: rateBanner(Object.fromEntries(fields.map((row) => [row.key, row.value]))) };
}

export function rateBanner(map) {
  const feedPct = map.FR || map.FB || "—";
  const spindlePct = map.SR || map.SF || "—";
  const fs = String(map.FS || "");
  const [feedActual, spindleActual] = fs.split(",").map((item) => item.trim());
  return {
    feedPct,
    spindlePct,
    feedActual: feedActual || "—",
    spindleActual: spindleActual || "—",
  };
}

export function decodeMsBits(msRaw) {
  const compact = String(msRaw || "").replace(/\s+/g, "");
  if (!compact) {
    return { rows: [], note: "" };
  }
  if (!/^[0-9]+$/.test(compact)) {
    return { rows: [], note: "MS 含非数字字符，无法按状态位表解码" };
  }
  const rows = [];
  const count = Math.min(compact.length, MS_SPEC.length);
  for (let index = 0; index < count; index += 1) {
    const [name, meanings] = MS_SPEC[index];
    const value = Number(compact[index]);
    rows.push({
      bit: index + 1,
      name,
      value,
      meaning: meanings[value] ?? `未定义值${value}`,
    });
  }
  let note = "";
  if (compact.length < MS_SPEC.length) {
    note = `MS 长度不足：当前 ${compact.length} 位，协议定义 ${MS_SPEC.length} 位`;
  } else if (compact.length > MS_SPEC.length) {
    note = `MS 长度超出：额外位 ${compact.slice(MS_SPEC.length)}`;
  }
  return { rows, note };
}

export function parsePacketLoss(text) {
  const rows = [...String(text || "").matchAll(/\[\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([-+0-9.eE]+)\s*\]/g)];
  return rows.map((row, index) => {
    const send = Number(row[2]);
    const loss = Number(row[3]);
    const rate = Number(row[4]);
    return {
      index,
      name: PL_NAMES[index] || `模块${index}`,
      lossTime: Number(row[1]),
      send,
      loss,
      rate,
      active: send > 0,
      percent: Number.isFinite(rate) ? `${(rate * 100).toFixed(2)}%` : "—",
    };
  });
}

/**
 * $PL 回包是否收齐。固件先打外层 `[` 再逐行 `[t,s,l,p]`，
 * 不能仅凭出现 `[` 就结束采集，否则表格会空、日志里却能看到后续行。
 */
export function isPacketLossComplete(text) {
  const raw = String(text || "");
  const rows = parsePacketLoss(raw);
  if (rows.length >= PL_EXPECTED_MODULES) {
    return true;
  }
  // 已有完整行且外层 ] 闭合（兼容不足 7 路的旧回包）
  return rows.length > 0 && /\]\s*\]\s*$/.test(raw.trim());
}

export function packetLossNote(rows) {
  if (!rows.length) {
    return "未解析到 $PL 数据行";
  }
  const lost = rows.filter((row) => row.loss > 0).map((row) => row.name);
  const active = rows.filter((row) => row.active).length;
  if (lost.length) {
    return `存在丢包：${lost.join("、")}`;
  }
  return `已读取 ${rows.length} 路，活跃 ${active} 路，当前采样无丢包`;
}
