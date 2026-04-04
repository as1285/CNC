# CNC4.0 串口 GUI 测试工具

基于 **Python 3**、**Tkinter** 的桌面工具，通过串口与 CNC4.0 主控及外设通信：协议组帧/解析、CRC、日志、Excel 用例、外设专项测试、**OTA（Ymodem）**、长时间稳定性统计等。

---

## 功能概览

### 界面标签页（顺序）

| 标签页 | 说明 |
|--------|------|
| **首页** | 类串口调试助手：收发区、串口设置入口等（部分按钮可能为占位） |
| **串口配置** | 端口、波特率、数据位、停止位、校验、流控、超时；连接/断开 |
| **日志** | 收发与调试日志；搜索、过滤、级别、导出；后台队列批量刷新 UI |
| **主控测试** | 生成/解析协议帧、发送、CRC、批量测试、序列号校验与同步 |
| **导入用例测试** | 从 Excel 加载用例（默认 `主控固件的测试用例.xlsx`）、模糊搜索、执行并解析响应 |
| **外设测试** | 见下表子标签 |
| **OTA 升级** | APP / Bootloader 指令、Ymodem 传固件、自动化用例、历史记录与 SQLite |
| **效率** | 执行记录（`execution_records.db`）、十六进制 ↔ ASCII 转换 |
| **稳定性测试** | 定时/定次数循环发令、成功率与响应时间统计、导出 |

### 外设测试子标签

刀库测试、主轴控制、探针测试、辅助设备、运动控制、**RFID 测试**、**右龙门接口版测试**、**第四轴测试**、**电动虎钳测试**、**手轮测试**。

### 核心能力

- **串口**：`pyserial`；队列/实时两类消息、序号管理与重试（见 `core/serial_communication.py`）。
- **协议**：帧头 `FE FE`、帧尾 `FA`、CRC16；配置见 `config.json` / `config/config.py`。
- **OTA**：`core/ota_upgrade.py` + `ui/modules/ota_upgrade.py`，固件传输使用 **ymodem**；记录写入 **`ota_test.db`**（`core/database.py`）。
- **配置**：`config.json` 由 `config/config_manager.py` 读写；支持浅色/深色主题与窗口几何（见首段 `MainWindow` 初始化）。

---

## 技术栈

| 用途 | 依赖 |
|------|------|
| GUI | Tkinter（标准库） |
| 串口 | pyserial |
| OTA 传输 | ymodem |
| 图表（稳定性等） | matplotlib |
| Excel 用例 | pandas + openpyxl |
| 本地库 | sqlite3（标准库） |

---

## 安装与运行

```bash
cd cnc4_test_tool
pip install -r requirements.txt
python main.py
```

**入口**：`main.py` 创建根窗口并启动 `ui.tkinter_main.MainWindow`。

---

## 项目结构

```
cnc4_test_tool/
├── main.py                 # 应用入口
├── config.json             # 运行时 JSON 配置（串口、协议、UI、主题等）
├── requirements.txt        # Python 依赖
├── README.md
├── docs/
│   └── 项目说明.md         # 架构与数据文件补充说明
├── config/                 # 配置常量与 ConfigManager
│   ├── config.py
│   └── config_manager.py
├── core/
│   ├── serial_communication.py  # 串口与协议收发
│   ├── ota_upgrade.py           # OTA / Ymodem 逻辑
│   └── database.py              # ota_test.db（测试记录与 OTA 界面配置）
├── ui/
│   ├── tkinter_main.py          # 主窗口与大部分标签页
│   └── modules/
│       ├── peripheral_test.py   # 外设测试
│       └── ota_upgrade.py       # OTA 界面
├── utils/
│   └── crc_utils.py             # CRC16
├── add_columns.py              # 数据库表字段维护脚本（可选）
├── check_database.py
├── check_table_structure.py
└── test_*.py                   # 单元/片段测试脚本（按需运行）
```

工作目录下的 **`主控固件的测试用例.xlsx`** 为导入用例默认文件（可改用「导入本地文件」）。

**运行时数据文件**（与代码同级或当前工作目录）：

- `ota_test.db` — OTA 测试记录与 OTA 页保存的串口/固件路径等  
- `execution_records.db` — 「效率」页执行记录  

---

## 通信协议（摘要）

### 帧格式

```
0xFE 0xFE → 消息类型 → 序号 → 载荷长度 → 载荷 → CRC16 → 0xFA
```

### 消息类型

- **0x01**：队列消息（较长载荷等，排队执行）  
- **0x04**：实时消息（短命令，优先）  

具体判定逻辑见 `SerialCommunication.determine_message_type`。

### 常见错误码

| 值 | 含义 |
|----|------|
| 0x00 | 成功 |
| 0x02 | 队列满 |
| 0x03 | 序号错误 |

---

## 快捷键（部分）

- `Ctrl+Q`：退出  
- `Ctrl+T`：切换主题  
- `Ctrl+7`：连接/断开串口  
- `Ctrl+8`：刷新串口列表  

---

## 注意事项

1. 串口参数须与设备一致；升级流程中 OTA 模块会设置串口日志回调，日志会同时出现在主日志与 OTA 区域。  
2. Excel 用例格式须与加载逻辑一致；缺失文件时请先「加载用例」或导入本地 xlsx。  
3. 长时间压测请注意设备负载与散热。  
4. 开发维护：若修改 `ui/tkinter_main.py`，请保持 **`MainWindow` 仅有一个 `__init__`**，避免后定义覆盖前定义导致标签页缺失。

---

## 变更说明（与代码同步）

- 合并 **`MainWindow` 重复 `__init__`**：统一为「首页 + 串口 + 日志 + 主控测试 + 导入用例 + 外设/OTA/效率/稳定性」，并补全统计字段与 `load_config()` 调用。  
- **`requirements.txt`**：补充 `matplotlib`、`pandas`、`openpyxl`；移除未在代码中使用的 `psutil`。  
- README 删除已不存在的独立「自动用例」标签页描述，改为与 **导入用例测试（Excel）** 一致；补充外设子标签、数据库文件与目录说明。
