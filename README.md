# CNC4.0 串口 GUI 测试工具

基于 **Python 3**、**Tkinter** 的桌面工具，通过串口与 CNC4.0 主控及外设通信：自定义协议组帧/解析、CRC、日志、Excel 用例、外设与单板专项测试、**OTA（Ymodem）**、GCODE 控制台、快速调试与长时间稳定性统计等。

---

## 架构概览

应用采用「**界面 → 串口抽象 → 协议/工具库**」分层，主窗口集中调度各功能模块；串口读写统一经 `SerialCommunication`，避免多线程并发访问导致 Windows 上串口异常。

```mermaid
flowchart TB
    subgraph ui [ui 层]
        MW[MainWindow / tkinter_main]
        PT[PeripheralTestModule]
        SB[SingleBoardTestModule]
        OTA_UI[OTAUpgradeModule]
        MW --> PT
        MW --> SB
        MW --> OTA_UI
    end
    subgraph core [core 层]
        SC[SerialCommunication]
        OTA[ota_upgrade Ymodem]
        DB[database ota_test.db]
        SBP[single_board_protocol]
    end
    subgraph support [配置与工具]
        CM[ConfigManager + config.json]
        CRC[crc_utils 主控 CRC16]
        GCODE[utils: gcode 解析/生成/去换刀等]
    end
    MW --> SC
    OTA_UI --> OTA
    OTA_UI --> DB
    SB --> SBP
    SC --> CRC
    MW --> CM
    MW --> GCODE
```

| 层级 | 职责 |
|------|------|
| **main.py** | 创建根窗口，启动 `MainWindow`。 |
| **ui/tkinter_main.py** | 主窗口、多数标签页（串口/日志/主控/导入用例/控制台/快速调试/效率/稳定性）、`send_command` 与 GCODE 执行等。 |
| **ui/modules/** | 外设测试、单板测试、OTA 界面等独立模块。 |
| **ui/ui_style.py** | 布局与控件样式（主题、字体、间距等）。 |
| **core/serial_communication.py** | 串口连接、队列/实时双序号、`send_command`、读响应缓冲与超时。 |
| **core/ota_upgrade.py** | OTA 流程与 Ymodem 传输。 |
| **core/database.py** | `ota_test.db`：OTA 测试记录与界面保存的串口/固件路径等。 |
| **core/single_board_protocol.py** | 单板直连外设协议（帧布局与 **MODBUS CRC**，与主控侧 CRC 算法不同）。 |
| **config/** | `ConfigManager` 读写 `config.json`，与 `config.py` 默认值对齐。 |
| **utils/** | CRC、GRBL 错误码、gcode 处理与随机生成等辅助逻辑。 |

---

## 功能概览

### 主界面标签页（代码中的创建顺序）

| 顺序 | 标签页 | 说明 |
|------|--------|------|
| 1 | **串口配置** | 端口、波特率、数据位、停止位、校验、流控、超时；连接/断开；启动时可自动连接首个可用端口。 |
| 2 | **日志** | 收发与调试日志；搜索、过滤、级别、导出；后台队列批量刷新 UI。 |
| 3 | **主控测试** | 生成/解析主控协议帧、发送、CRC、批量与专项测试、序号校验与常用机台指令。 |
| 4 | **导入用例测试** | 从 Excel 加载用例（默认当前目录下 `主控固件的测试用例.xlsx`）、搜索、执行并解析响应。 |
| 5 | **外设测试** | 多子标签外设场景（见下表）。 |
| 6 | **单板测试** | 外设固件直连协议（字段顺序与 CRC 规则与主控不同，见 `core/single_board_protocol.py`）。 |
| 7 | **OTA升级** | APP/Bootloader、Ymodem 传固件、自动化与历史记录；配置与记录见 **`ota_test.db`**。 |
| 8 | **控制台** | 子标签 **控制台**（Jog、主轴、回零等快捷指令）与 **Gcode**（文件导入、编辑、校验、执行与进度）。 |
| 9 | **快速调试** | 常用控制按钮矩阵、一键自检、指示灯与日志区。 |
| 10 | **效率** | 十六进制 / 十进制 / ASCII 互转等辅助工具。 |
| 11 | **稳定性测试** | 定时或定次数循环发令、成功率与响应时间、图表与导出。 |

### 外设测试子标签

刀库测试、主轴控制、探针测试、辅助设备、运动控制、RFID测试、右龙门接口版测试、第四轴测试、电动虎钳测试、手轮测试。

---

## 通信协议（主控侧摘要）

### 帧格式

```
0xFE 0xFE → 消息类型 → 序号 → 载荷长度 → 载荷 → CRC16 → 0xFA
```

### 消息类型

- **0x01**：队列消息（较长载荷等，排队执行）。  
- **0x04**：实时消息（短命令，优先）。  

判定与收发细节见 `SerialCommunication`（如 `determine_message_type`、发送后读超时与静默判帧）。

### 常见错误码

| 值 | 含义 |
|----|------|
| 0x00 | 成功 |
| 0x02 | 队列满 |
| 0x03 | 序号错误 |

单板协议不使用上表帧结构时，请以 `single_board_protocol.py` 内说明为准。

---

## 技术栈

| 用途 | 依赖 |
|------|------|
| GUI | Tkinter（标准库） |
| 串口 | pyserial |
| OTA 传输 | ymodem |
| 图表（稳定性等） | matplotlib |
| Excel 用例 | pandas、openpyxl |
| GCODE 解析/生成 | pygcode、gscrib、numpy 等（见 `requirements.txt`） |
| 本地数据 | sqlite3（标准库），OTA 使用 **`ota_test.db`** |

---

## 安装与运行

```bash
cd cnc4_test_tool
pip install -r requirements.txt
python main.py
```

**入口**：`main.py` 创建根窗口并启动 `ui.tkinter_main.MainWindow`。

---

## 项目结构（与仓库一致）

```
cnc4_test_tool/
├── main.py                      # 应用入口
├── config.json                  # 运行时 JSON（串口、协议、UI、主题、测试参数等）
├── requirements.txt
├── README.md
├── .gitignore
├── config/
│   ├── config.py                # 默认常量（帧、CRC、错误码等）
│   └── config_manager.py        # 读写 config.json
├── core/
│   ├── serial_communication.py  # 串口与主控协议收发
│   ├── ota_upgrade.py           # OTA / Ymodem
│   ├── database.py              # ota_test.db
│   └── single_board_protocol.py # 单板协议解析与校验
├── ui/
│   ├── tkinter_main.py          # 主窗口与大部分标签页
│   ├── ui_style.py              # 样式与布局辅助
│   └── modules/
│       ├── peripheral_test.py   # 外设测试
│       ├── ota_upgrade.py       # OTA 界面
│       └── single_board_test.py # 单板测试界面
└── utils/
    ├── crc_utils.py             # 主控侧 CRC16
    ├── grbl_errors.py
    ├── gcode_strip.py
    ├── gcode_third_party.py
    └── random_gcode_gen.py
```

**数据与配置文件**

- **`主控固件的测试用例.xlsx`**：导入用例默认路径（可改用「导入本地文件」）。  
- **`ota_test.db`**：OTA 测试记录及 OTA 页保存的串口、波特率、固件路径等（工作目录下自动生成）。  
- **`config/ota_ui_prefs.json`**（若存在）：OTA 相关界面偏好，默认已列入 `.gitignore`。

---

## 代码规模（约数，Python）

| 模块 | 说明 |
|------|------|
| `ui/tkinter_main.py` | ~5200 行，主界面与业务编排 |
| `ui/modules/*.py` | 外设 / OTA / 单板界面 |
| `core/*.py` | 串口、OTA、数据库、单板协议 |
| `config/`、`utils/` | 配置与工具函数 |
| **合计** | 约 **1.0 万+** 行 |

---

## 快捷键（部分）

- `Ctrl+Q`：退出  
- `Ctrl+T`：切换主题  
- `Ctrl+7`：连接/断开串口  
- `Ctrl+8`：刷新串口列表  

---

## 注意事项

1. 串口参数须与设备一致；OTA 流程中会设置串口日志回调，日志可能同时出现在主日志与 OTA 区域。  
2. Excel 用例格式须与加载逻辑一致；缺失文件时请「加载用例」或导入本地 xlsx。  
3. 长时间压测请注意设备负载与散热。  
4. 维护 `ui/tkinter_main.py` 时，请保持 **`MainWindow` 仅有一个 `__init__`**，避免重复定义导致标签页或逻辑被覆盖。  
5. 主控协议与单板协议 CRC/帧规则不同，请勿混用两套解析函数。

---

## 变更说明（文档同步）

- README 与当前代码对齐：**标签页顺序**、**单板测试 / 控制台 / 快速调试**、**项目目录**（无独立 `docs/`、`scripts/` 目录）。  
- **效率**页描述与实现一致：以进制与 ASCII 转换为主（不再表述未在代码中使用的 `execution_records.db`）。  
- 架构小节补充 **mermaid 示意图**与分层说明，便于快速理解模块边界。
