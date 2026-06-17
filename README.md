# CNC4.0 串口 GUI 测试工具

基于 **Python 3**、**PySide6 (Qt)** 的桌面工具，通过串口与 CNC4.0 主控及外设通信：自定义协议组帧/解析、CRC、日志（含实时落盘）、Excel 用例、机器信息/参数、外设与单板专项测试、**OTA（Ymodem）**、GCODE 控制台、快速调试、按固件场景拆分的长时间稳定性统计（含 XYZ 轴移动与安全停机）等。

---

## 架构概览

应用采用「**界面 → 串口抽象 → 协议/工具库**」分层，主窗口集中调度各功能模块；串口读写统一经 `SerialCommunication` 与 `MainWindow` 内的串口发送单工作队列，避免多线程并发访问导致 Windows 上串口异常，并减少 UI 主线程等待串口超时造成的卡顿。

```mermaid
flowchart TB
    subgraph ui [ui 层]
        MW[MainWindow PySide6]
        Q[SerialCommandWorker]
        PT[PeripheralTestModule]
        MI[MachineInfoModule]
        MP[MachineParamsModule]
        SB[SingleBoardTestModule]
        OTA_UI[OTAUpgradeModule]
        MW --> Q
        MW --> PT
        MW --> MI
        MW --> MP
        MW --> SB
        MW --> OTA_UI
    end
    subgraph core [core 层]
        SC[SerialCommunication]
        OTA[ota_upgrade Ymodem]
        DB[database ota_test.db]
        SBP[single_board_protocol]
        AU[auto_update 可选]
    end
    subgraph support [配置与工具]
        CM[ConfigManager + config.json]
        CRC[crc_utils 主控 CRC16]
        GCODE[utils: gcode 解析/生成/去换刀等]
    end
    Q --> SC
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
| **main.py** | 创建 `QApplication`，启动 `MainWindow`。 |
| **ui/main_window.py** | 主窗口、多数标签页（串口/日志/主控/控制台/快速调试/效率/稳定性等）、`send_command`、串口发送单工作队列与 GCODE 执行等。 |
| **ui/modules/** | 外设测试、机器信息、机器参数、单板测试、OTA 界面等独立模块（与主窗口解耦）。 |
| **ui/qt_style.py** | Qt 全局 QSS、字体与滚动文本控件工厂。 |
| **ui/qt_widget_shims.py** | 兼容层：`QtStringVar` / `QtBooleanVar`、部分工厂方法与 `pack`/`grid` shim（新页面优先原生 `QVBoxLayout` 等）。 |
| **ui/tkinter_main.py** | 历史 Tkinter 主窗口（保留对照，**默认入口为 `main.py` → PySide6**）。 |
| **core/serial_communication.py** | 串口连接、队列/实时双序号、读响应缓冲、发送后静默判帧与超时。 |
| **core/ota_upgrade.py** | OTA 流程与 Ymodem 传输。 |
| **core/database.py** | `ota_test.db`：OTA 测试记录与界面保存的串口/固件路径等。 |
| **core/single_board_protocol.py** | 单板直连外设协议（帧布局与 **MODBUS CRC**，与主控侧 CRC 算法不同）。 |
| **core/cnc4_protocol.py** | 主控状态行 `<...>` 字段分解、MS 位解码等。 |
| **core/cnc4_alarm_status.py** | `Alarm:N`、Hold、锁定/急停等文本释义；稳定性测试安全停机检测。 |
| **core/machine_param_settings.py** | `$$` / `$N=` 机器参数协议表与解析。 |
| **core/auto_update.py** | 可选：从 GitLab Releases 检查/下载更新（依赖 `config` 中版本与项目 ID 等常量）。 |
| **config/** | `ConfigManager` 读写 `config.json`，与 `config.py` 默认值对齐。 |
| **utils/** | CRC、GRBL 错误码、gcode 校验/生成/去换刀等辅助逻辑（见下表）。 |

---

## 功能概览

### 主界面标签页（代码中的创建顺序）

| 顺序 | 标签页 | 说明 |
|------|--------|------|
| 1 | **串口配置** | 端口、波特率（默认 **115200**）、数据位（默认 **8**）、停止位、校验、流控、超时；连接/断开；启动时可自动连接首个可用端口。 |
| 2 | **日志** | 收发与调试日志；搜索、过滤、级别、导出；**实时监控**（连接后默认开启，自动轮询上报）；**实时日志保存**（勾选后每 50 行追加写入项目根目录 `log/cnc4_realtime_时间戳.txt`）。 |
| 3 | **主控测试** | 生成/解析主控协议帧、发送、CRC、批量与专项测试；**队列/实时消息序号分离**（选「实时消息」时使用实时序号）；机器参数 `$$` 查询等。 |
| 4 | **外设测试** | 多子标签外设场景（见下表）；含**虎钳**（M241/M242 与 0xE4/0xE5）、对刀测试、`$T` 回显填表、RFID 自动写入解析到测试结果等。 |
| 5 | **实时指令测试** | 按协议表集中测试**主控实时消息（0x04）单字节载荷**；左侧分组按钮、右侧「测试结果」；与队列 M 字（0x01）不同通道，序号使用「实时消息序号」。 |
| 6 | **机器信息** | 独立页发送 `0x3F` 获取机器信息；Grbl 风格状态行分解、**MS 状态位**表格；**左右分栏 + 底部协议区**（`QSplitter` 可调比例）。 |
| 7 | **机器参数** | 独立页 `$$` 查询与协议表（`$0`～`245`）；与机器信息页职责分离。 |
| 8 | **单板测试** | 刀库/主轴末端/副控/第四轴/电动虎钳等子页：轮询组帧、自动测试、解析与右侧「测试结果」（`single_board_protocol.py` + `ui/modules/single_board_fields_qt.py`）。 |
| 9 | **OTA升级** | APP/Bootloader、Ymodem 传固件、自动化与历史记录；Bootloader `0x05` 为**虎钳**升级（非 RFID）；配置与记录见 **`ota_test.db`**。 |
| 10 | **控制台** | 子标签 **控制台**（回零、主轴、`G91 G1` 点动网格等）与 **Gcode**（样例/导入、编辑与解释分栏、校验、执行与右侧进度）；布局为原生 Qt。 |
| 11 | **快速调试** | **核心主控** + **外设辅助** 分组按钮与指示灯、一键自检、右侧「日志结果」；布局为原生 Qt 网格。 |
| 12 | **效率** | 十六进制 / 十进制 / ASCII 互转等辅助工具。 |
| 13 | **稳定性测试** | 定时/定次数循环发令、统计与图表导出；**固件场景**按外设部件拆分（主控 M 字 / 单板 HEX）；预设**追加**到命令列表；可选 **XYZ 轴 G91 移动**；检测到锁定/急停（如 `[MSG:Please unlock]`）或**串口断开**时自动停发；支持**导出 Word 报告**（`.docx`，需 `python-docx`）。 |

### 外设测试子标签

刀库测试、主轴控制、辅助设备、**虎钳**（含回零/设置零点等运动控制）、副控制器、对刀测试等。

**虎钳**（主控 M 字 / 实时字节；与单板测试页「电动虎钳」MODBUS 轮询协议不同）：

| 操作 | 队列（0x01） | 实时（0x04，载荷单字节） |
|------|--------------|---------------------------|
| 松开 | `M241` | `0xE4` |
| 加紧 | `M242` | `0xE5` |

实时松开示例帧：`FE FE 04 seq 01 E4 CRC FA`（`seq` 为当前实时消息序号）。外设页实时按钮使用 `bytes([0xE4])` / `bytes([0xE5])` 发送。

**虎钳**页还包含「其他运动控制」分组：回零 (`$H`)、设置零点 (`G92 X0 Y0 Z0`)、设置 X/Y/Z 零点 (`G10 L20 P1 X/Y/Z0`)。

其中 **主轴控制** 页包含：

- 主轴、风扇、刀柄、探针控制与探针使用。
- **倍率协议**（队列 M 字与实时单字节并列）：

| 功能 | 队列（0x01） | 实时（0x04，载荷单字节） |
|------|--------------|---------------------------|
| 进给倍率 0%～150%（步进 10%） | `M200`～`M215` | `0xC0`～`0xCF` |
| 主轴转速倍率 50%～120%（步进 10%） | `M225`～`M232` | `0xD0`～`0xD7` |

示例：进给 100% 实时指令为 `0xCA`（对应 `M210`），帧形如 `FE FE 04 seq 01 CA CRC FA`。
- 进给倍率区提供 `X/Y/Z/A` 单轴 **`G21 G91 G1 ... F...`** 增量移动，用于验证 Feed Override 对切削进给类运动的实时影响；该区域不使用 `$J` 点动。

**控制台** 页的方向按钮同样使用 `G21 G91 G1` 增量移动，便于测试带 `F` 的进给运动与倍率变化。

### 实时指令测试

独立标签页，覆盖协议表中**实时通道（消息 ID `0x04`，载荷 1 字节）**指令，便于联调时逐条验证设备响应。分组包括：基本控制（暂停/恢复、手轮、描边激光等）、喷淋、吹渣/环境、主轴喷气/真空/照明、风扇、刀柄/虎钳、状态灯。**排渣螺杆**实时指令见外设测试 → **副控制器**（与 M128–M133 / M235–M240 队列左右并列）。**进给/主轴倍率**请在外设测试 → 主轴控制页使用。急停请使用工具栏按钮。

发送方式：`bytes([0xXX])`，走 `_send_command_async` 与串口工作队列；结果写入本页右侧「测试结果」。与外设页中同名 M 字的**队列发送**（消息 ID `0x01`）互为对照。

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

`send_command` 支持两类输入：

- 普通字符串：按主控队列/实时协议封装后发送；队列字符串会自动补行结束符，便于 GRBL 侧按行解析。
- 已封装的 `FE FE ... FA` 十六进制完整帧：识别后原帧直发，不再二次封装（用于单板/稳定性测试等场景）。
- **实时载荷编码**：消息 ID `0x04` 的载荷按 **Latin-1**（或 `bytes`）写入，保证 `0xE4`/`0xE5`/`0x85`/`0xC0`～`0xD7` 等为**单字节**；若用 UTF-8 编码 `chr(0xE4)` 会变成 `C3 A4` 两字节导致设备拒收。实现见 `_encode_main_ctrl_payload_bytes`（`ui/main_window.py`）与 `SerialCommunication.send_command`。

### 串口性能与防卡死

- 外设测试、单板测试、控制台快捷按钮、快速调试按钮等交互式发送会提交到 `SerialCommandWorker` 单工作队列，由后台线程串行执行，避免 UI 主线程等待串口响应或超时。
- 所有实际串口写操作共用 `SerialCommunication.port_lock`，防止 Windows 上并发 `WriteFile` 导致拒绝访问；**写后读响应时释放 `port_lock`**，避免主线程与后台工作线程因锁顺序不一致导致死锁。
- 需要更新界面的后台任务统一通过 `run_on_ui`（`Signal` + `QueuedConnection` 投递主线程）或 `schedule_ui` / `QTimer` 回到 Qt 主线程；**不要在后台线程直接操作** `QPlainTextEdit`、`QtStringVar` 等 UI 对象，也不要在后台线程调用 `QTimer.singleShot` 更新界面（日志页曾因此无输出）。
- 快速调试一键自检与稳定性测试的单轮收发均在后台执行，主线程只负责刷新结果、统计和指示灯。
- 串口发送后的固定等待已压缩为短暂让出后轮询，收到数据后以线路静默时间判断响应结束，以减少快速命令的固定延迟。
- 实时控制类单字节命令（如 `0x85`、`0x18`、`0xE4`/`0xE5` 虎钳、**进给倍率 `0xC0`～`0xCF`、主轴倍率 `0xD0`～`0xD7`**、`!`、`~`、`?`）按实时消息封装，避免被队列消息阻塞。

### 常见错误码

| 值 | 含义 |
|----|------|
| 0x00 | 成功 |
| 0x02 | 队列满 |
| 0x03 | 序号错误 |

单板协议不使用上表帧结构时，请以 `single_board_protocol.py` 内说明为准。

### 序号（队列 / 实时）

- **队列消息（0x01）**：使用界面「队列消息序号」，发送成功后递增并写回 `serial_comm.queue_sequence`。
- **实时消息（0x04）**：使用「实时消息序号」，与队列序号**独立**；主控测试生成/批量发送、外设 `send_command` 组帧均按当前所选消息类型取对应序号。
- 协议解析若收到序号错误（载荷 `0x03`），会按响应帧同步对应序号输入框。

### 单板与稳定性测试

单板直连外设使用 `core/single_board_protocol.py` 中定义的帧布局与 **MODBUS CRC16**，不要与主控 CRC 混用。

**稳定性测试 · 固件场景预设**（`加载预设命令` 为**末尾追加**，不清空已有行）：

| 场景键 | 说明 |
|--------|------|
| `main_queue` | 主控 · 解锁/复位 `$X` |
| `peripheral_tool_door` | 刀库门 M117/M118 |
| `peripheral_probe` | 探针 M122/M121 |
| `peripheral_spindle` | 主轴风扇/刀柄等 |
| `peripheral_spray` / `peripheral_chip_blow` / `peripheral_aux` | 喷淋、吹渣、照明/真空等 |
| `peripheral_sub_screw` / `peripheral_sub_dir` | 排渣螺杆启停/方向 |
| `tool_magazine` | 单板刀库轮询 HEX |
| `spindle_end` / `sub_controller` | 主轴末端板 / 副控板 HEX |

**稳定性测试 · 其它行为**：

- **XYZ 轴移动**：可配置 X/Y/Z 步距与 F，勾选后每条测试命令后轮流插入 `G21 G91 G1` 增量行；也可一键「追加 XYZ 往返到命令列表」。
- **安全停机**：日志/应答中出现设备锁定（`Please unlock`）、Hold/Alarm、硬急停等时停止后续发令；串口断开同样停止。
- **Word 报告**：「导出 Word 报告」将当前间隔/次数/命令列表、固件场景预设目录及主控 M/G 指令汇总写入 `.docx`（依赖 `python-docx`）。
- 单轮收发在后台线程执行，统计与结果区在主线程更新。

---

## 技术栈

| 用途 | 依赖 |
|------|------|
| GUI | PySide6（Qt 6） |
| 串口 | pyserial |
| OTA 传输 | ymodem |
| 图表（稳定性等） | matplotlib |
| OTA 记录导出 | pandas、openpyxl |
| Word 报告（稳定性测试导出） | python-docx |
| GCODE 解析/生成 | pygcode、gscrib、numpy 等（见 `requirements.txt`） |
| 本地数据 | sqlite3（标准库），OTA 使用 **`ota_test.db`** |

---

## 安装与运行

```bash
cd cnc4_test_tool
pip install -r requirements.txt
python main.py
```

在 **Windows** 上若 `python` 指向 Microsoft Store 占位程序或无法启动，请改用 **Python Launcher**：

```powershell
py -3 -m pip install -r requirements.txt
py -3 main.py
```

**入口**：`main.py` 创建 `QApplication` 并启动 `ui.main_window.MainWindow`。

---

## 打包为 EXE（Windows）

使用仓库内的 **PyInstaller** 规格文件与 PowerShell 脚本一键打包（依赖安装 + 生成目录版程序）：

```powershell
cd cnc4_test_tool
.\build_exe.ps1
```

| 项 | 说明 |
|----|------|
| **规格文件** | `CNC4TestTool.spec`（已纳入版本库；其余 `*.spec` 默认仍由 `.gitignore` 忽略） |
| **脚本** | `build_exe.ps1`：使用 `py -3` 调用 pip / PyInstaller，避免 `python` 为商店别名导致失败 |
| **产物路径** | `dist\CNC4TestTool\CNC4TestTool.exe`（无控制台窗口） |
| **附带复制** | 若存在根目录 `config.json`，会复制到 `dist\CNC4TestTool\`；若存在 `分发说明.txt`，亦会复制到该目录 |

**分发时请整体拷贝 `dist\CNC4TestTool` 文件夹**（内含 `_internal` 及依赖），不要只拷贝单个 `.exe`。

本地完整重建可先删除 `build\` 与 `dist\CNC4TestTool\` 后再执行 `.\build_exe.ps1`。打包耗时会随分析依赖（如 pandas/matplotlib 等）较长，属正常现象。

---

## 项目结构（源码布局）

以下为**版本库内 Python 源码与配置**的组织方式；本地 PyInstaller 构建会产生 `build/`、`dist/`（**已在 `.gitignore` 中忽略**）；`CNC4TestTool.spec` 与 `build_exe.ps1` **保留在仓库中**便于重复打包。

```
cnc4_test_tool/
├── main.py                      # 应用入口
├── config.json                  # 运行时 JSON（串口、协议、UI、主题、测试参数等）
├── requirements.txt
├── CNC4TestTool.spec            # PyInstaller 打包规格（目录分发）
├── build_exe.ps1                # Windows：安装依赖并执行打包、复制配置与分发说明
├── README.md
├── .gitignore
│
├── config/                      # 配置层
│   ├── __init__.py
│   ├── config.py                # 默认常量（帧、CRC、版本号、错误码等）
│   └── config_manager.py        # 读写 config.json
│
├── core/                        # 业务与设备侧逻辑（无 GUI）
│   ├── serial_communication.py  # 串口与主控协议收发
│   ├── ota_upgrade.py           # OTA / Ymodem
│   ├── database.py              # SQLite：ota_test.db 访问
│   ├── single_board_protocol.py # 单板协议解析与校验（MODBUS CRC）
│   ├── cnc4_protocol.py         # 主控状态行 / MS 位
│   ├── cnc4_alarm_status.py     # 报警码与安全停机检测
│   ├── machine_param_settings.py# 机器参数 $$ 表与解析
│   ├── tool_data_format.py      # $A 载荷解析：{toolData:[…]} 逐槽位释义
│   ├── gui_diagnostic_log.py    # 未捕获异常日志
│   ├── auto_update.py           # 可选：GitLab Release 检查/更新
│   └── ymodem_128_filename_socket.py  # Ymodem 首块 128B 修正子类
│
├── ui/                          # 界面层
│   ├── __init__.py
│   ├── main_window.py           # 主窗口与大部分标签页逻辑（PySide6）
│   ├── qt_style.py              # QSS 与文本控件
│   ├── qt_widget_shims.py       # Tk 兼容 shim
│   ├── tkinter_main.py          # 历史 Tkinter 主窗口（参考）
│   ├── ui_style.py              # 样式与布局辅助
│   ├── modules/                 # 大块功能拆出的子模块
│   │   ├── peripheral_test.py   # 外设测试各子页（含虎钳、对刀测试）
│   │   ├── _peripheral_business.py  # 外设业务逻辑辅助（$T 回显填表等）
│   │   ├── _peripheral_no_ui.py # 外设非 UI 逻辑（历史参考）
│   │   ├── realtime_cmd_test.py # 实时指令测试（0x04 单字节分组按钮）
│   │   ├── machine_info.py      # 机器信息（0x3F、状态行、MS）
│   │   ├── machine_params.py    # 机器参数（$$）
│   │   ├── ota_upgrade.py       # OTA 界面
│   │   ├── single_board_test.py # 单板测试逻辑与标签页
│   │   └── single_board_fields_qt.py  # 单板各子页表单控件（Qt 布局）
│
├── utils/                       # 与界面弱耦合的工具函数
│   ├── crc_utils.py             # 主控侧 CRC16
│   ├── grbl_errors.py           # GRBL 错误码与响应文本增强
│   ├── gcode_strip.py           # 从 G 代码中剔除换刀相关行
│   ├── gcode_third_party.py     # pygcode 校验 / gscrib 或回退生成简单 G 代码
│   ├── random_gcode_gen.py      # 无 gscrib 时的简易随机测试 G 代码（NumPy）
│   ├── sample_gcode.py          # 内置 G-code 样例库路径与加载
│   ├── fetch_sample_gcode.py    # 从公开仓库拉取真实 G-code 样例并生成 manifest
│   ├── e2e_testcase_xlsx.py     # 从「全流程核心测试用例.md」生成 Excel 表格
│   ├── e2e_testcase_docx.py     # 从「全流程核心测试用例.md」生成 Word 文档
│   └── update_weekly_report.py  # 更新软件部门周报 Excel（按模板格式）
│
├── tools/                       # Tk→Qt 迁移辅助脚本（构建模块、转换等）
│   ├── build_qt_modules.py
│   ├── convert_large_modules.py
│   ├── assemble_peripheral_qt.py
│   ├── assemble_single_board_qt.py
│   ├── _peripheral_qt_ui_snippet.py
│   ├── _single_board_qt_ui_snippet.py
│   ├── _snippet_head.txt
│   ├── build_qt_modules.py
│   ├── convert_large_modules.py
│   ├── finish_qt_modules.py
│   ├── fix_ota_indent.py
│   ├── migrate_main_window.py
│   └── postfix_main_window.py
│
├── scripts/                     # 辅助脚本
│   └── install-git-hooks.ps1    # 安装 Git 钩子
│
└── samples/                     # 示例文件
    └── gcode/                   # G 代码样例
```

### `utils/` 一览

| 文件 | 作用 |
|------|------|
| `crc_utils.py` | 主控协议帧 CRC16 计算与校验。 |
| `grbl_errors.py` | GRBL `error:` 编号解释、日志行增强。 |
| `gcode_strip.py` | 去除 `T`/`M6` 等换刀指令，便于无刀库机床试跑。 |
| `gcode_third_party.py` | G 代码校验（pygcode）；简单 G 代码生成（优先 gscrib，否则 `random_gcode_gen`）。 |
| `random_gcode_gen.py` | 纯 NumPy 随机直线段测试程序，与 `gcode_third_party` 共用行程常量。 |
| `sample_gcode.py` | 内置 G-code 样例库路径与加载，供控制台「加载样例」使用。 |
| `fetch_sample_gcode.py` | 从公开仓库拉取真实 G-code 样例并生成 `manifest.json`。 |
| `e2e_testcase_xlsx.py` | 从「全流程核心测试用例.md」生成 Excel 测试用例表格。 |
| `e2e_testcase_docx.py` | 从「全流程核心测试用例.md」生成 Word 测试用例文档。 |
| `update_weekly_report.py` | 更新软件部门周报 Excel（按模板格式填充）。 |

### 数据与本地配置文件（运行时生成或可选）

| 路径 | 说明 |
|------|------|
| **`ota_test.db`** | OTA 测试记录及 OTA 页保存的串口、波特率、固件路径等（工作目录下自动生成）。 |
| **`config/ota_ui_prefs.json`** | OTA 界面偏好（若存在；默认 **`.gitignore`**）。 |
| **`log/`** | 开启「实时日志保存」后生成的 `cnc4_realtime_*.txt`（默认 **`.gitignore`**）。 |

---

## 代码规模（Python，源码）

| 区域 | 文件数 | 代码行数 |
|------|--------|---------|
| `ui/`（含 `modules/`） | 15 | ~17,100 |
| `core/*.py` | 11 | ~4,100 |
| `tools/*.py` | 11 | ~1,600 |
| `utils/*.py` | 10 | ~1,300 |
| `config/*.py` | 3 | ~260 |
| **合计** | **50** | **~24,400** |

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
4. 维护 `ui/main_window.py` 时，请保持 **`MainWindow` 仅有一个 `__init__`**，避免重复定义导致标签页或逻辑被覆盖。  
5. 主控协议与单板协议 CRC/帧规则不同，请勿混用两套解析函数。  
6. 使用进给倍率测试时，请优先使用 `G1/G2/G3` 等带 `F` 的进给运动；`$J` 点动不作为 Feed Override 验证路径。  
7. UI 按钮类串口发送优先走 `_send_command_async` / `SerialCommandWorker`；只有 GCODE 执行线程、稳定性测试工作线程等明确在后台运行的流程才直接调用同步 `send_command`。  
8. 后台线程不得直接更新 Qt 控件，需用 `run_on_ui(...)` / `schedule_ui(...)` 或现有安全辅助方法回主线程。  
9. 新增界面功能时优先放在 **`ui/modules/`**，避免 `main_window.py` 无限膨胀。
10. 稳定性测试与日志实时监控共用串口锁；长测时建议关注设备锁定/急停提示，必要时在主控或稳定性页 **解锁** 后再继续。
11. 主控虎钳实时指令（`0xE4`/`0xE5`）与队列 M 字（`M241`/`M242`）为不同通道；联调时对照「测试结果」十六进制确认消息 ID 与载荷长度。
12. 进给/主轴倍率同样分队列（`M200`～`M215`、`M225`～`M232`）与实时（`0xC0`～`0xCF`、`0xD0`～`0xD7`）；倍率联调优先用实时单字节，避免长队列延迟。

---

## PySide6 界面迁移说明

- **默认入口**：`main.py` → `ui.main_window.MainWindow`（窗口标题默认「串口工具」，见 `config.json` → `ui.window_title`）。
- **外设测试 / 单板测试 / OTA / 机器信息/参数 / 实时指令** 等已迁至 `ui/modules/*.py` + PySide6；历史 Tk 版见 `ui/tkinter_main.py`。
- **控制台、快速调试、稳定性测试** 等主窗口内标签页已改用 `QHBoxLayout` / `QGridLayout` / `QSplitter`，避免 Tk `pack` shim 导致的控件错位。
- **机器信息** 页：状态行与 MS 表左右分栏，协议解析区置底，分隔条可拖动。
- **串口配置**：波特率 / 数据位默认 115200 / 8；`QComboBox` 设置 `values` 后会恢复当前选中项（修复下拉框空白）。
- **日志**：后台日志线程经 `run_on_ui` 回主线程刷新 `QPlainTextEdit`；主控测试「协议定义」树关闭交替行色，避免 Fusion 主题下深蓝条纹。
- **`ui/qt_widget_shims.py`**：修复 `QSplitter(Qt.Orientation)`、`QLabel("文本")`、`QComboBox.get()` 等 shim 兼容问题。
- 遗留 `pack`/`grid` 调用仍可通过 `ui/qt_widget_shims.py` 桥接，新增界面请优先原生 Qt 布局。

---

## 文档维护

- 本文档与当前仓库目录及标签页顺序对齐；以上表为准。  
- 若增加新 `core` 或 `utils` 模块，请同步更新本文「项目结构」与 `utils/` 表。  
- 若调整打包入口、依赖采集或输出目录，请同步更新「打包为 EXE」与 `build_exe.ps1` / `CNC4TestTool.spec` 注释。
