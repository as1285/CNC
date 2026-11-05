/** 网页分页。指令与桌面程序经小屏下发的手动按钮对齐，不引用界面代码。 */

function percentButtons(from, to, step, codeAt) {
  const buttons = [];
  for (let pct = from; pct <= to; pct += step) {
    buttons.push({ label: `${pct}%`, command: codeAt(pct) });
  }
  return buttons;
}

function hexByte(value) {
  return `0x${value.toString(16).toUpperCase()}`;
}

const REALTIME = [
  {
    title: "基本控制",
    buttons: [
      { label: "点动停止", command: "0x85" },
      { label: "缓停", command: "0x19" },
      { label: "急停", command: "0x18" },
      { label: "描边激光开", command: "0xB4" },
      { label: "描边激光关", command: "0xB5" },
    ],
  },
  {
    title: "喷淋",
    buttons: [
      { label: "左喷淋开 M7", command: "0xB8" },
      { label: "右喷淋开 M8", command: "0xB9" },
      { label: "喷淋关 M9", command: "0xBA" },
    ],
  },
  {
    title: "吹渣 / 环境",
    buttons: [
      { label: "左后吹渣开", command: "0xDB" },
      { label: "右后吹渣开", command: "0xB0" },
      { label: "左中吹渣开", command: "0xB1" },
      { label: "右中吹渣开", command: "0xB2" },
      { label: "吹渣关", command: "0xB3" },
      { label: "摄像头吹渣开", command: "0xDA" },
      { label: "空气净化风扇开", command: "0xA2" },
      { label: "空气净化风扇关", command: "0xA3" },
    ],
  },
  {
    title: "主轴喷气 / 真空 / 照明",
    buttons: [
      { label: "主轴喷气开", command: "0xE1" },
      { label: "主轴喷气关", command: "0xE2" },
      { label: "真空吸盘开", command: "0xAB" },
      { label: "真空吸盘关", command: "0xAC" },
      { label: "照明灯开", command: "0xA4" },
      { label: "照明灯关", command: "0xA5" },
    ],
  },
  {
    title: "主轴风扇",
    buttons: [
      { label: "风扇开", command: "0xA8" },
      { label: "风扇关", command: "0xA9" },
    ],
  },
  {
    title: "刀柄 / 虎钳",
    buttons: [
      { label: "紧刀", command: "0xD8" },
      { label: "松刀", command: "0xD9" },
      { label: "虎钳松开", command: "0xE4" },
      { label: "虎钳加紧", command: "0xE5" },
    ],
  },
  {
    title: "状态灯",
    buttons: [
      { label: "红灯", command: "0xE7" },
      { label: "蓝灯", command: "0xE8" },
      { label: "绿灯", command: "0xE9" },
    ],
  },
  {
    title: "主轴灯光",
    buttons: [
      { label: "主轴灯光开", command: "0xEA" },
      { label: "主轴灯光关", command: "0xEB" },
    ],
  },
];

const TOOLS = [0, 1, 2, 3, 4, 5].map((n) => ({ label: `T${n}`, command: `T${n}` }));

export const PAGES = [
  {
    id: "log",
    title: "日志",
    blurb: "连接后的收发记录在页面底部。周期状态默认不刷进日志，只更新状态条。",
    sections: [{ title: "日志", kind: "log" }],
  },
  {
    id: "realtime",
    title: "实时指令测试",
    blurb: "单字节实时指令，经小屏写成 0xNN 文本行。可打断正在等待的慢指令。",
    sections: REALTIME,
  },
  {
    id: "peripheral",
    title: "外设测试",
    blurb: "手动按钮与桌面外设页一致。自动套件的多步判定在点检测试里说明。",
    sections: [
      {
        title: "主轴",
        kind: "spindle",
        buttons: [
          { label: "停止 M05", command: "M05" },
          { label: "风扇开 M108.100", command: "M108.100" },
          { label: "风扇关 M110", command: "M110" },
          { label: "喷气开 M113", command: "M113" },
          { label: "喷气关 M114", command: "M114" },
        ],
      },
      {
        title: "进给倍率",
        groups: [
          {
            title: "队列 M200–M215",
            buttons: percentButtons(0, 150, 10, (pct) => `M${200 + pct / 10}`),
          },
          {
            title: "实时 0xC0–0xCF",
            buttons: percentButtons(0, 150, 10, (pct) => hexByte(0xc0 + pct / 10)),
          },
        ],
      },
      {
        title: "进给倍率自动测试",
        kind: "feedauto",
        note: "按当前机械坐标 X 选向，运动中把实时进给倍率从 10% 打到 150%，每档保持 1 秒。会移动 X 轴。",
      },
      {
        title: "主轴倍率",
        groups: [
          {
            title: "队列 M225–M232",
            buttons: percentButtons(50, 120, 10, (pct) => `M${225 + (pct - 50) / 10}`),
          },
          {
            title: "实时 0xD0–0xD7",
            buttons: percentButtons(50, 120, 10, (pct) => hexByte(0xd0 + (pct - 50) / 10)),
          },
        ],
      },
      {
        title: "刀库",
        buttons: [
          { label: "读刀参 $A", command: "$A" },
          { label: "读刀号 $T", command: "$T" },
          { label: "开门 M117", command: "M117" },
          { label: "关门 M118", command: "M118" },
          ...TOOLS,
        ],
      },
      {
        title: "对刀设置",
        kind: "toolsetting",
        note: "读取 $T 刷新坐标。回零先开门，先抬 Z 到机械零位，再走 XY，最后降 Z（刀位 Z 为零位 +30）。",
      },
      {
        title: "虎钳",
        buttons: [
          { label: "松开 M241", command: "M241" },
          { label: "夹紧 M242", command: "M242" },
          { label: "停止 M243", command: "M243" },
        ],
      },
      {
        title: "第四轴",
        kind: "astep",
        buttons: [{ label: "A轴回零 $HA", command: "$HA" }],
      },
      {
        title: "排渣",
        buttons: [
          { label: "前正转 M235", command: "M235" },
          { label: "前反转 M236", command: "M236" },
          { label: "前停 M129", command: "M129" },
          { label: "左正转 M237", command: "M237" },
          { label: "左反转 M238", command: "M238" },
          { label: "左停 M131", command: "M131" },
          { label: "右正转 M239", command: "M239" },
          { label: "右反转 M240", command: "M240" },
          { label: "右停 M133", command: "M133" },
        ],
      },
      {
        title: "辅助",
        buttons: [
          { label: "左喷淋 M7", command: "M7" },
          { label: "右喷淋 M8", command: "M8" },
          { label: "喷淋关 M9", command: "M9" },
          { label: "照明开 M138", command: "M138" },
          { label: "照明关 M139", command: "M139" },
          { label: "净风开 M102", command: "M102" },
          { label: "净风关 M103", command: "M103" },
          { label: "真空开 M125", command: "M125" },
          { label: "真空关 M126", command: "M126" },
        ],
      },
    ],
  },
  {
    id: "machine",
    title: "机器",
    blurb: "小屏模式下机器信息用 ? 刷新状态。机器参数可核对海外重点项，一键写回时只下发不一致的值；$27 变化会同步刀库和对刀仪的 X/Y。",
    sections: [
      {
        title: "机器信息",
        buttons: [
          { label: "获取机器信息 ?", command: "?" },
          { label: "丢包率 $PL", command: "$PL" },
          { label: "版本 $V", command: "$V" },
        ],
      },
      {
        title: "机器参数",
        kind: "params",
        buttons: [
          { label: "查询 $$", command: "$$" },
          { label: "解锁 $X", command: "$X" },
        ],
      },
    ],
  },
  {
    id: "firmware",
    title: "固件版本",
    blurb: "发 $V 读各板固件和硬件版本，发 REQUEST_SN_HWVERSION 读小屏硬件版本和 SN。",
    sections: [
      {
        title: "版本",
        kind: "firmware",
        buttons: [
          { label: "获取固件版本", command: "$V" },
          { label: "获取sn和小屏固件版本", command: "REQUEST_SN_HWVERSION" },
        ],
      },
    ],
  },
  {
    id: "cloud",
    title: "云端版本",
    blurb: "按 SN 查询 AWS IoT 影子，或选择已发布分组把 OTA 推到指定设备。凭证用本机 AWS profile，不在页面里填写。",
    sections: [
      { title: "查询", kind: "cloud" },
      { title: "推送 OTA", kind: "push-ota" },
    ],
  },
  {
    id: "console",
    title: "控制台",
    blurb: "点动使用 $J，由固件在软限位处停下。G 代码按行发送。",
    sections: [
      {
        title: "点动",
        kind: "jog",
        layout: "pad",
        center: { label: "回零", command: "$H" },
        buttons: [{ label: "停止", command: "0x85" }],
      },
      {
        title: "运动",
        layout: "stack",
        groups: [
          {
            title: "零点",
            buttons: [
              { label: "设置零点", command: "G92 X0 Y0 Z0" },
              { label: "X工件零点", command: "G10 L20 P1 X0" },
              { label: "Y工件零点", command: "G10 L20 P1 Y0" },
              { label: "Z工件零点", command: "G10 L20 P1 Z0" },
            ],
          },
          {
            title: "到位",
            buttons: [
              { label: "检查工件零位", command: "G54 G90 G0 X0 Y0 Z10" },
              { label: "分中", command: "G53 G90 G0 X-115 Y-70" },
            ],
          },
          {
            title: "工件回零",
            note: "按顺序发：先抬刀，再走到 XY，最后落下。",
            buttons: [
              { label: "1 抬刀", command: "G53 G90 G0 Z-10" },
              { label: "2 走到 XY", command: "G54 G90 G0 X0 Y0" },
              { label: "3 落下", command: "G54 G90 G0 Z10" },
            ],
          },
        ],
      },
      { title: "Gcode", kind: "gcode" },
    ],
  },
  {
    id: "production",
    title: "生产测试",
    layout: "tabs",
    blurb: "整机、轴、刀库、探针、虎钳和散热的手动项。自动烧录使用本机 J-Link，留在桌面程序。",
    sections: [
      {
        title: "整机",
        buttons: [
          { label: "整机回零 $H", command: "$H" },
          { label: "X回零", command: "$HX" },
          { label: "Y回零", command: "$HY" },
          { label: "Z回零", command: "$HZ" },
          { label: "状态 ?", command: "?" },
        ],
      },
      {
        title: "三轴",
        kind: "jog",
        layout: "xyz",
        buttons: [
          { label: "X回零", command: "$HX" },
          { label: "Y回零", command: "$HY" },
          { label: "Z回零", command: "$HZ" },
        ],
      },
      {
        title: "刀库",
        buttons: [{ label: "读刀参 $A", command: "$A" }, ...TOOLS],
      },
      {
        title: "Z轴探针",
        buttons: [
          { label: "探针上移", command: "M121" },
          { label: "探针下移", command: "M122" },
        ],
      },
      {
        title: "第四轴",
        kind: "astep",
        buttons: [{ label: "A回零", command: "$HA" }],
      },
      {
        title: "电动虎钳",
        buttons: [
          { label: "松开", command: "M241" },
          { label: "夹紧", command: "M242" },
          { label: "停止", command: "M243" },
        ],
      },
      {
        title: "主轴散热",
        buttons: [
          { label: "风扇开", command: "M108.100" },
          { label: "风扇关", command: "M110" },
        ],
      },
      {
        title: "自动烧录",
        kind: "note",
        note: "主控和各模组烧录走本机 J-Link 或 Type-C 串口，网页发不了这些 USB 设备。请继续用桌面程序的自动烧录页。",
      },
    ],
  },
  {
    id: "special",
    title: "专项测试",
    blurb: "回零和换刀可以在这里发指令。WiFi 连断会拆掉当前这条 gRPC，请用桌面程序做该专项。",
    sections: [
      {
        title: "回零",
        buttons: [
          { label: "全轴 $H", command: "$H" },
          { label: "X", command: "$HX" },
          { label: "Y", command: "$HY" },
          { label: "Z", command: "$HZ" },
          { label: "A", command: "$HA" },
        ],
      },
      { title: "换刀", buttons: TOOLS },
      {
        title: "WiFi连断",
        kind: "note",
        note: "这项要反复断开小屏连接。网页正在占用这条 gRPC，断开后页面自己也会掉线。连断稳定性请用桌面程序。",
      },
      {
        title: "分中Z",
        buttons: [
          { label: "探针下移", command: "M122" },
          { label: "探针上移", command: "M121" },
          { label: "状态 ?", command: "?" },
        ],
      },
      {
        title: "回归",
        buttons: [
          { label: "版本 $V", command: "$V" },
          { label: "丢包 $PL", command: "$PL" },
          { label: "读刀号 $T", command: "$T" },
          { label: "A回零", command: "$HA" },
          { label: "虎钳停止", command: "M243" },
        ],
      },
    ],
  },
  {
    id: "checklist",
    title: "点检测试",
    blurb: "下面是桌面点检套件的项。单条指令可以直接发。需要对照 MS、计时和多步判定的套件，仍由桌面状态机执行。",
    sections: [
      {
        title: "可直接发",
        buttons: [
          { label: "获取 SN 和硬件版本", command: "REQUEST_SN_HWVERSION" },
          { label: "读刀参 $A", command: "$A" },
          { label: "回零回归 $H", command: "$H" },
          { label: "丢包率 $PL", command: "$PL" },
          { label: "主轴停 M05", command: "M05" },
          { label: "刀库门 M117", command: "M117" },
          { label: "虎钳停止 M243", command: "M243" },
        ],
      },
      {
        title: "套件项",
        kind: "checklist",
        items: [
          "获取sn和小屏固件版本",
          "RFID读写测试",
          "主轴刀柄自动测试",
          "主轴转速自动测试",
          "探针自动测试",
          "刀库门自动测试",
          "辅助设备自动测试",
          "排渣螺杆自动测试",
          "主轴原理回归",
          "刀库原理回归",
          "5.3换刀过程互锁",
          "对刀原理回归",
          "第四轴原理回归",
          "虎钳原理回归",
          "辅助设备原理回归",
          "排渣螺杆原理回归",
          "子模块通信丢包率",
        ],
      },
    ],
  },
  {
    id: "chips",
    title: "芯片类型",
    blurb: "型号和烧录方式一览。真正烧录不经过小屏 gRPC。",
    sections: [
      {
        title: "芯片",
        kind: "chips",
        rows: [
          ["主控", "STM32F407VE", "J-Link · SWD", "0x08010000 / 0x08040000"],
          ["刀库", "STM32F103C8", "J-Link · SWD", "0x08003800 / 0x08009400"],
          ["第四轴", "STM32F103C8", "J-Link · SWD", "0x08003800 / 0x08009800"],
          ["虎钳", "STM32F103C8", "J-Link · SWD", "0x08003800 / 0x08009800"],
          ["副控", "STM32F103RC", "J-Link · SWD", "0x08008000 / 0x08020000"],
          ["主轴末端板", "STM32F103RC", "J-Link · SWD", "0x08008000 / 0x08020000"],
          ["手轮", "ESP32", "esptool · Type-C 串口", "0x20000 / 0x200000"],
        ],
      },
    ],
  },
  {
    id: "ota",
    title: "OTA升级",
    blurb: "Ymodem 升级文件仍走桌面程序。这里可以先读版本和状态。",
    sections: [
      {
        title: "版本",
        kind: "note",
        note: "固件文件的 Ymodem 传输绑定桌面程序的串口时序。网页不代发升级包。",
      },
      {
        title: "查询",
        buttons: [
          { label: "版本 $V", command: "$V" },
          { label: "状态 ?", command: "?" },
          { label: "参数 $$", command: "$$" },
        ],
      },
    ],
  },
  {
    id: "efficiency",
    title: "效率",
    blurb: "进制换算和主控 CRC-16，不访问设备。算法与桌面效率页相同，初值 0xFFFF。",
    sections: [{ title: "换算", kind: "efficiency" }],
  },
  {
    id: "board",
    title: "单板测试",
    blurb: "单板是另一套协议和串口，不经小屏 gRPC。",
    sections: [
      {
        title: "单板",
        kind: "note",
        note: "单板 CRC 与主控不同，调试器也在本机串口上。请用桌面程序的单板测试页。",
      },
    ],
  },
  {
    id: "archive",
    title: "记录",
    blurb: "连接过的小屏、发出的指令、测试结论和参数快照写在 MySQL 库 cnc_screen。账号在 web/config.json，不入库。",
    sections: [
      { title: "已存设备", kind: "archive-devices" },
      { title: "测试记录", kind: "archive-records" },
      { title: "云端查询", kind: "archive-cloud-queries" },
      { title: "批量核对", kind: "archive-cloud-compares" },
      { title: "收发", kind: "archive-events" },
    ],
  },
];

export const NAV_GROUPS = [
  { title: "联调", ids: ["log", "realtime", "console"] },
  { title: "设备", ids: ["machine", "firmware", "cloud", "ota"] },
  { title: "外设", ids: ["peripheral"] },
  { title: "测试", ids: ["production", "special", "checklist"] },
  { title: "其他", ids: ["archive", "chips", "efficiency", "board"] },
];

export function walkButtons(pages = PAGES) {
  const found = [];
  for (const page of pages) {
    for (const section of page.sections) {
      if (section.center) {
        found.push(section.center);
      }
      for (const button of section.buttons || []) {
        found.push(button);
      }
      for (const group of section.groups || []) {
        for (const button of group.buttons || []) {
          found.push(button);
        }
      }
    }
  }
  return found;
}
