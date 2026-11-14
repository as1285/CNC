import assert from "node:assert/strict";
import test from "node:test";

import { NAV_GROUPS, PAGES, walkButtons } from "./catalog.js";
import { commandToWifiWire } from "./wire.js";

const REQUIRED = [
  "日志",
  "外设测试",
  "机器",
  "控制台",
  "生产测试",
  "专项测试",
  "点检测试",
  "芯片类型",
  "固件版本",
  "云端版本",
  "效率",
  "记录",
];

test("桌面顶层页面都有对应网页", () => {
  const titles = PAGES.map((page) => page.title);
  for (const title of REQUIRED) {
    assert.ok(titles.includes(title), `缺少页面 ${title}`);
  }
  assert.equal(new Set(PAGES.map((page) => page.id)).size, PAGES.length);
  const grouped = NAV_GROUPS.flatMap((group) => group.ids);
  assert.deepEqual(new Set(grouped), new Set(PAGES.map((page) => page.id)));
});

test("每个按钮指令都能编成小屏线上格式", () => {
  const buttons = walkButtons();
  assert.ok(buttons.length > 40);
  for (const button of buttons) {
    const wire = commandToWifiWire(button.command);
    assert.ok(wire.length > 0, button.label);
  }
});

test("点检页跑外设套件，外设页保留手动项", () => {
  const page = PAGES.find((item) => item.id === "checklist");
  assert.equal(page.sections.some((item) => item.kind === "suite"), true);
  assert.equal(page.sections.some((item) => item.buttons), false);
  const peripheral = PAGES.find((item) => item.id === "peripheral");
  const panels = peripheral.sections.flatMap((item) => item.panels || []);
  assert.equal(peripheral.layout, "tabs");
  assert.deepEqual(peripheral.sections.map((item) => item.title), [
    "主轴末端板",
    "刀库测试",
    "虎钳",
    "第四轴",
    "副控制器",
    "辅助设备",
    "实时指令",
  ]);
  assert.equal(panels.some((item) => item.kind === "feedauto"), true);
  assert.equal(panels.some((item) => item.kind === "toolsetting"), true);
  assert.equal(PAGES.some((item) => item.id === "board" || item.id === "ota"), false);
});

test("控制台点动和运动指令分开排", () => {
  const page = PAGES.find((item) => item.id === "console");
  const jog = page.sections.find((item) => item.kind === "jog");
  assert.equal(jog.layout, "pad");
  assert.equal(jog.center.command, "$H");
  assert.deepEqual(jog.buttons.map((item) => item.command), ["0x85"]);
  const motion = page.sections.find((item) => item.layout === "stack");
  assert.deepEqual(motion.groups.map((group) => group.title), ["零点", "到位", "工件回零"]);
  const labels = motion.groups.flatMap((group) => group.buttons.map((item) => item.label));
  assert.deepEqual(labels, ["设置零点", "X工件零点", "Y工件零点", "Z工件零点", "检查工件零位", "分中", "1 抬刀", "2 走到 XY", "3 落下"]);
});

test("生产测试子页用标签分开", () => {
  const page = PAGES.find((item) => item.id === "production");
  assert.equal(page.layout, "tabs");
  assert.deepEqual(page.sections.map((item) => item.title), [
    "整机",
    "三轴",
    "刀库",
    "Z轴探针",
    "第四轴",
    "主轴散热",
    "自动烧录",
  ]);
  const machine = page.sections.find((item) => item.title === "整机");
  assert.equal(machine.layout, "tabs");
  assert.deepEqual((machine.panels || []).map((item) => item.title), [
    "XYZ轴触发运行",
    "主轴运行",
    "探针/激光",
    "摄像头",
  ]);
  const xyz = (machine.panels || []).find((item) => item.title === "XYZ轴触发运行");
  const labels = (xyz.groups || []).flatMap((group) => group.buttons.map((item) => item.label));
  assert.ok(labels.includes("X轴原点复归"));
  assert.ok(labels.includes("X撞左限位"));
  const axes = page.sections.find((item) => item.title === "三轴");
  assert.equal(axes.layout, "tabs");
  assert.deepEqual((axes.panels || []).map((item) => item.title), [
    "控制台",
    "三模组测试",
    "光栅尺",
    "XYZ精度",
    "回程间隙",
    "回零精度",
  ]);
  const tools = page.sections.find((item) => item.title === "刀库");
  assert.deepEqual((tools.panels || []).map((item) => item.title), [
    "对刀开盖组合",
    "RFID写入",
    "RFID芯片读取",
    "刀库灯带",
  ]);
  const probe = page.sections.find((item) => item.title === "Z轴探针");
  assert.deepEqual((probe.panels || []).map((item) => item.title), [
    "探针XY方向的校准",
    "Z轴分中误差",
    "Z轴探针持续触发",
  ]);
  assert.equal(page.sections.find((item) => item.title === "第四轴").variant, "prod");
  assert.equal(page.sections.find((item) => item.title === "主轴散热").kind, "prod-cooling");
});

test("外设刀库测试有二级标签", () => {
  const page = PAGES.find((item) => item.id === "peripheral");
  const magazine = page.sections.find((item) => item.title === "刀库测试");
  assert.equal(magazine.layout, "tabs");
  assert.deepEqual((magazine.panels || []).map((item) => item.title), [
    "刀库控制",
    "对刀设置",
    "对刀参数",
    "RFID",
  ]);
  assert.equal(magazine.panels[0].kind, "magazine-ctrl");
  assert.equal(magazine.panels[2].kind, "toolparams");
  assert.equal(magazine.panels[3].kind, "rfid-write");
});

test("实时指令含点动停止和急停", () => {
  const page = PAGES.find((item) => item.id === "peripheral");
  const section = page.sections.find((item) => item.title === "实时指令");
  const commands = walkButtons([{ ...page, sections: [section] }]).map((button) => button.command);
  assert.ok(commands.includes("0x85"));
  assert.ok(commands.includes("0x18"));
});
