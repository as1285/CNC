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
      { label: "虎钳停止", command: "0xE6" },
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
    id: "peripheral",
    title: "外设测试",
    layout: "tabs",
    blurb: "按部件分页，和桌面外设测试一致。实时指令是其中一页。多步自动套件在点检测试页勾选后串行执行。",
    sections: [
      {
        title: "主轴末端板",
        panels: [
          {
            title: "主轴",
            kind: "spindle",
            buttons: [
              { label: "停止 M05", command: "M05" },
              { label: "风扇开 M108.100", command: "M108.100" },
              { label: "风扇关 M110", command: "M110" },
              { label: "喷气开 M113", command: "M113" },
              { label: "喷气关 M114", command: "M114" },
              { label: "紧刀 M233", command: "M233" },
              { label: "松刀 M234", command: "M234" },
              { label: "紧刀实时", command: "0xD8" },
              { label: "松刀实时", command: "0xD9" },
              { label: "探针上移 M121", command: "M121" },
              { label: "探针下移 M122", command: "M122" },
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
        ],
      },
      {
        title: "刀库测试",
        layout: "tabs",
        panels: [
          {
            title: "刀库控制",
            kind: "magazine-ctrl",
          },
          {
            title: "对刀设置",
            kind: "toolsetting",
            note: "读取 $T 刷新坐标。回零先开门，先抬 Z 到机械零位，再走 XY，最后降 Z（刀位 Z 为零位 +30）。",
          },
          {
            title: "对刀参数",
            kind: "toolparams",
            note: "校准后的刀库坐标按当前小屏 IP 存进数据库，不同设备互不影响。机器恢复出厂默认或清空刀库后，点「一键还原本地备份」写回这台 IP 的校准值。先「从设备读取 ($T)」核对，再「保存到本地」。",
          },
          {
            title: "RFID",
            kind: "rfid-write",
            note: "勾选 T1–T5，写入和校验按刀号依次下发 $200=N 再写指令行。指令行可直接改，点「从参数生成」才用上方参数覆盖。写入读回校验会 $A 读回并比对。",
          },
        ],
      },
      {
        title: "虎钳",
        groups: [
          {
            title: "队列",
            buttons: [
              { label: "松开 M241", command: "M241" },
              { label: "夹紧 M242", command: "M242" },
              { label: "停止 M243", command: "M243" },
            ],
          },
          {
            title: "实时",
            buttons: [
              { label: "松开", command: "0xE4" },
              { label: "加紧", command: "0xE5" },
              { label: "停止", command: "0xE6" },
            ],
          },
        ],
      },
      {
        title: "第四轴",
        kind: "astep",
        buttons: [{ label: "A轴回零 $HA", command: "$HA" }],
      },
      {
        title: "副控制器",
        groups: [
          {
            title: "现有方向",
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
            title: "桌面队列开停",
            buttons: [
              { label: "前开 M128.100", command: "M128.100" },
              { label: "前关 M129", command: "M129" },
              { label: "左开 M130.100", command: "M130.100" },
              { label: "左关 M131", command: "M131" },
              { label: "右开 M132.100", command: "M132.100" },
              { label: "右关 M133", command: "M133" },
            ],
          },
          {
            title: "桌面实时",
            buttons: [
              { label: "前开", command: "0xBB" },
              { label: "前关", command: "0xBC" },
              { label: "左开", command: "0xBD" },
              { label: "左关", command: "0xBE" },
              { label: "右开", command: "0xBF" },
              { label: "右关", command: "0xA0" },
            ],
          },
        ],
      },
      {
        title: "辅助设备",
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
      {
        title: "实时指令",
        groups: REALTIME,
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
        kind: "machine-info",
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
    blurb: "整机、三轴、刀库、探针、第四轴和主轴散热的手动项。",
    sections: [
      {
        title: "整机",
        layout: "tabs",
        panels: [
          {
            title: "XYZ轴触发运行",
            layout: "stack",
            groups: [
              {
                title: "回零",
                note: "上电后分别做 X/Y/Z 原点归附，按固件逻辑与最大加速度运行。",
                buttons: [
                  { label: "整机回零 $H", command: "$H" },
                  { label: "X轴原点复归", command: "$HX" },
                  { label: "Y轴原点复归", command: "$HY" },
                  { label: "Z轴原点复归", command: "$HZ" },
                  { label: "状态 ?", command: "?" },
                ],
              },
              {
                title: "撞限位",
                note: "前后限位各走一个来回，确认触发后能停下。",
                buttons: [
                  { label: "X撞左限位", command: "G53 G90 G1 X-300 Y0 Z0 F5000" },
                  { label: "X撞右限位", command: "G53 G90 G1 X50 Y0 Z0 F5000" },
                  { label: "Y撞前限位", command: "G53 G90 G1 X0 Y50 Z0 F5000" },
                  { label: "Y撞后限位", command: "G53 G90 G1 X0 Y-300 Z0 F5000" },
                  { label: "Z撞上限位", command: "G53 G90 G1 X-200 Y0 Z50 F5000" },
                  { label: "Z撞下限位", command: "G53 G90 G1 X-200 Y0 Z-200 F5000" },
                ],
              },
            ],
          },
          {
            title: "主轴运行",
            kind: "prod-spindle",
          },
          {
            title: "探针/激光",
            layout: "stack",
            groups: [
              {
                title: "探针",
                note: "先把探针移到物体正上方。自动分中见专项测试 → 分中Z压测。",
                buttons: [
                  { label: "探针下移", command: "M122" },
                  { label: "探针上移", command: "M121" },
                ],
              },
              {
                title: "激光测距",
                note: "实时字节开关测距激光，对照状态行 LD。",
                buttons: [
                  { label: "打开激光", command: "0xB4" },
                  { label: "关闭激光", command: "0xB5" },
                  { label: "状态 ?", command: "?" },
                ],
              },
            ],
          },
          {
            title: "摄像头",
            kind: "note",
            note: "分中摄像头（TOPVIEW）与监控摄像头（OVERALL）预览目前仅桌面程序支持，需小屏 gRPC 连接后在桌面「生产测试 → 整机 → 摄像头」打开。",
          },
        ],
      },
      {
        title: "三轴",
        layout: "tabs",
        panels: [
          {
            title: "控制台",
            kind: "jog",
            layout: "xyz",
            buttons: [
              { label: "X回零", command: "$HX" },
              { label: "Y回零", command: "$HY" },
              { label: "Z回零", command: "$HZ" },
              { label: "XYZ三轴原点复归", command: "$H" },
            ],
          },
          {
            title: "三模组测试",
            kind: "note",
            note: "行程摸底、限位与软限位循环需桌面控制器与本地文件，请用桌面「生产测试 → 三轴 → 三模组测试」。",
          },
          {
            title: "光栅尺",
            kind: "note",
            note: "光栅尺经本机串口采集，网页端不支持。请用桌面「生产测试 → 三轴 → 光栅尺」。",
          },
          {
            title: "XYZ精度",
            kind: "note",
            note: "依赖光栅尺对照，请用桌面「生产测试 → 三轴 → XYZ精度」。",
          },
          {
            title: "回程间隙",
            kind: "note",
            note: "依赖光栅尺对照，请用桌面「生产测试 → 三轴 → 回程间隙」。",
          },
          {
            title: "回零精度",
            kind: "note",
            note: "依赖光栅尺对照，请用桌面「生产测试 → 三轴 → 回零精度」。单轴回零可用本页「控制台」。",
          },
        ],
      },
      {
        title: "刀库",
        layout: "tabs",
        panels: [
          {
            title: "对刀开盖组合",
            kind: "note",
            note: "开盖-对刀-关盖重复与 Z 偏差统计需桌面控制器。相近能力见专项测试 → 分中Z压测。",
          },
          {
            title: "RFID写入",
            kind: "rfid-write",
            note: "按勾选刀号写标准刀参。完整擦除/RF200 对照请用桌面。",
          },
          {
            title: "RFID芯片读取",
            layout: "stack",
            groups: [
              {
                title: "手动读取",
                note: "反复装卸与连续 $A 读回请用点检测试 → RFID读写测试，或桌面「生产测试 → 刀库 → RFID芯片读取」。",
                buttons: [{ label: "读刀参 $A", command: "$A" }],
              },
            ],
          },
          {
            title: "刀库灯带",
            kind: "note",
            note: "灯带为目视检查项，无下发指令。请在机床侧确认灯带显示。",
          },
        ],
      },
      {
        title: "Z轴探针",
        layout: "tabs",
        panels: [
          {
            title: "探针XY方向的校准",
            layout: "stack",
            groups: [
              {
                title: "手动移动",
                note: "探针 XY 自动校准与设置 Z 偏差需桌面控制器。可用下方手动指令配合。",
                buttons: [
                  { label: "探针下移", command: "M122" },
                  { label: "探针上移", command: "M121" },
                  { label: "下移4mm", command: "G91 G0 Z-4" },
                  { label: "下移6mm", command: "G21 G91 G1 Z-6 F100" },
                ],
              },
              {
                title: "工件回零",
                buttons: [
                  { label: "抬Z到-10", command: "G53 G90 G0 Z-10" },
                  { label: "到工件XY0", command: "G54 G90 G0 X0 Y0" },
                  { label: "到工件Z10", command: "G54 G90 G0 Z10" },
                ],
              },
            ],
          },
          {
            title: "Z轴分中误差",
            kind: "note",
            note: "完整分中误差统计请用专项测试 → 分中Z压测，或桌面「生产测试 → Z轴探针 → Z轴分中误差」。",
          },
          {
            title: "Z轴探针持续触发",
            layout: "stack",
            groups: [
              {
                title: "手动探针",
                note: "持续升起/降下与快慢探记录请用专项测试 → 分中Z压测，或桌面同名页。",
                buttons: [
                  { label: "探针下移", command: "M122" },
                  { label: "探针上移", command: "M121" },
                ],
              },
            ],
          },
        ],
      },
      {
        title: "第四轴",
        kind: "astep",
        variant: "prod",
        buttons: [{ label: "A轴值回零", command: "$HA" }],
      },
      {
        title: "主轴散热",
        kind: "prod-cooling",
      },
      {
        title: "自动烧录",
        kind: "note",
        note: "J-Link / esptool 烧录仅桌面程序支持。芯片型号见「芯片类型」页；烧录请用桌面「生产测试 → 自动烧录」。",
      },
    ],
  },
  {
    id: "special",
    title: "专项测试",
    layout: "tabs",
    blurb: "回零、换刀场景、WiFi 连断、分中 Z 压测和原理回归。步骤与桌面专项测试一致。",
    sections: [
      { title: "回零测试", kind: "homing" },
      { title: "换刀专项测试", kind: "toolchange" },
      { title: "WiFi连断稳定性", kind: "wifi" },
      { title: "分中Z压测", kind: "zstress" },
      { title: "回归", kind: "regression" },
    ],
  },
  {
    id: "checklist",
    title: "点检测试",
    blurb: "勾选后按外设顺序串行执行：主轴、刀库、虎钳、第四轴、辅助和排渣。判定对照 MS 位、刀号、坐标和读回。",
    sections: [
      { title: "点检套件", kind: "suite" },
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
    id: "efficiency",
    title: "效率",
    blurb: "进制换算、主控 CRC-16，以及变频器频率与主轴转速换算，不访问设备。算法与桌面效率页相同。",
    sections: [{ title: "换算", kind: "efficiency" }],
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
      { title: "分页数据", kind: "archive-page-data" },
    ],
  },
];

export const NAV_GROUPS = [
  { title: "联调", ids: ["log", "console"] },
  { title: "设备", ids: ["machine", "firmware", "cloud"] },
  { title: "外设", ids: ["peripheral"] },
  { title: "测试", ids: ["production", "special", "checklist"] },
  { title: "其他", ids: ["archive", "chips", "efficiency"] },
];

export function walkButtons(pages = PAGES) {
  const found = [];
  function walk(section) {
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
    for (const panel of section.panels || []) {
      walk(panel);
    }
  }
  for (const page of pages) {
    for (const section of page.sections) {
      walk(section);
    }
  }
  return found;
}
