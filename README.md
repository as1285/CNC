# CNC4.0 串口 GUI 测试工具

基于 **Python 3**、**PySide6 (Qt)** 的桌面工具，通过**串口**或**小屏 WiFi/gRPC** 与 CNC4.0 主控及外设通信：协议组帧/解析、日志、外设/单板/实时指令、排渣螺杆多场景与堵转保护、生产测试、OTA、GCODE 控制台与稳定性压测等。

---

## 架构概览

应用采用「**界面 → 串口抽象 → 协议/工具库**」分层，主窗口集中调度各功能模块；串口读写统一经 `SerialCommunication` 与 `MainWindow` 内的串口发送**快/慢双车道**工作队列，避免多线程并发访问导致 Windows 上串口异常，并减少 UI 主线程等待串口超时造成的卡顿。主线程 **`UIWatchdog`** 监测 Qt 事件循环心跳，GCODE 大文件导入/写入等合法长耗时操作会临时 `suspend_for` 暂停误报。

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
        PTST[ProductionTestModule]
        MW --> Q
        MW --> PT
        MW --> MI
        MW --> MP
        MW --> SB
        MW --> OTA_UI
        MW --> PTST
        PTST --> AT[auto_test controllers]
    end
    subgraph core [core 层]
        SC[SerialCommunication]
        GSB[grpc_screen_bridge]
        WW[wifi_wire]
        OTA[ota_upgrade Ymodem]
        DB[database ota_test.db]
        SBP[single_board_protocol]
        AU[auto_update 可选]
        WD[ui_watchdog 心跳看门狗]
    end
    subgraph support [配置与工具]
        CM[ConfigManager + config.json]
        CRC[crc_utils 主控 CRC16]
        GCODE[utils: gcode 解析/生成/去换刀等]
    end
    Q --> SC
    MW --> SC
    SC --> GSB
    SC --> WW
    OTA_UI --> OTA
    OTA_UI --> DB
    SB --> SBP
    SC --> CRC
    MW --> CM
    MW --> GCODE
    MW --> WD
```

| 层级 | 职责 |
|------|------|
| **main.py** | 创建 `QApplication`，启动 `MainWindow`。 |
| **ui/main_window.py** | 主窗口、多数标签页（串口/日志/主控/控制台/效率/稳定性等）、`send_command`、串口快/慢发送队列与 GCODE 执行等。 |
| **ui/modules/** | 外设测试、机器信息、机器参数、单板测试、OTA、**生产测试** 等独立模块（与主窗口解耦）。 |
| **auto_test/** | 生产测试逻辑：控制器、光栅尺、限位老化 G-code、软限位撞击、J-Link/软件查找等；配置见 `config.template.json`。固件 `hex/`、`auto_test3.exe` 与 `_internal/` 等为本地资源，**不入库**（见 `.gitignore`）。 |
| **ui/qt_style.py** | Qt 全局 QSS、字体与滚动文本控件工厂。 |
| **ui/qt_widget_shims.py** | 兼容层：`QtStringVar` / `QtBooleanVar`、部分工厂方法与 `pack`/`grid` shim（新页面优先原生 `QVBoxLayout` 等）。 |
| **core/serial_communication.py** | 串口连接、队列/实时双序号、读响应缓冲、发送后静默判帧与超时。 |
| **core/ota_upgrade.py** | OTA 流程与 Ymodem 传输。 |
| **core/database.py** | `ota_test.db`：OTA 测试记录与界面保存的串口/固件路径等。 |
| **core/single_board_protocol.py** | 单板直连外设协议（帧布局与 **MODBUS CRC**，与主控侧 CRC 算法不同）。 |
| **core/cnc4_protocol.py** | 主控状态行 `<...>` 字段分解、MS 位解码等。 |
| **core/cnc4_alarm_status.py** | `Alarm:N`、Hold、锁定/急停等文本释义；稳定性测试安全停机检测。 |
| **core/machine_param_settings.py** | `$$` / `$N=` 机器参数协议表与解析。 |
| **core/tool_data_format.py** | `$A` 载荷 `{toolData:[…]}` 逐槽位释义；支持分条 `{'toolData':[…], 'T':n}` 合并解析。 |
| **core/wifi_wire.py** | 小屏 gRPC 载荷编解码、ASCII-HEX/Base64 多层解码、监控日志格式化。 |
| **core/grpc_screen_bridge.py** | 小屏 gRPC 收发桥接，与 `SerialCommunication` 共用读缓冲；支持摄像头流与 **Gcode 分片文件**（`write_gcode_messages`）。 |
| **core/gcode_screen_transfer.py** | 小屏 Gcode begin/chunk/end 分片载荷构造（与 auto_test3 一致）。 |
| **core/gui_diagnostic_log.py** | 未捕获异常与 GUI 卡死事件写入 `gui_diagnostics.db`。 |
| **core/ui_watchdog.py** | 主线程 QTimer 心跳；超时打印全线程栈；`suspend_for` / `notify_activity`。 |
| **core/auto_update.py** | 可选：从 GitLab Releases 检查/下载更新（依赖 `config` 中版本与项目 ID 等常量）。 |
| **config/** | `ConfigManager` 读写 `config.json`，与 `config.py` 默认值对齐。 |
| **utils/** | CRC、GRBL 错误码、gcode 校验/生成/去换刀等辅助逻辑（见下表）。 |

---

## 功能概览

### 顶部连接条（原「串口配置」页）

菜单下方常驻一行：**串口 / 小屏 gRPC** 切换、端口与波特率（或 IP/密码/端口）、超时、**高级…**（数据位/停止位/校验/流控）、连接/断开。任意标签页均可连接，无需再切到「串口配置」。

### 主界面标签页（代码中的创建顺序）

| 顺序 | 标签页 | 说明 |
|------|--------|------|
| 1 | **日志** | 收发与调试日志；过滤条固定顶栏、日志区自滚动；搜索、过滤、级别、导出；**实时刷新**（默认关）；**实时监控**（连接后默认开启）；**实时日志保存**（勾选后每 50 行追加写入 `log/cnc4_realtime_时间戳.txt`）。 |
| 2 | **主控测试** | 生成/解析主控协议帧、发送、CRC、批量与专项测试；**队列/实时消息序号分离**（选「实时消息」时使用实时序号）；机器参数 `$$` 查询等。 |
| 3 | **外设测试** | 刀库/主轴/**第四轴老化**/辅助/虎钳/副控制器/对刀等；副控制器含排渣螺杆多场景与堵转保护自动测试；嵌套**单板测试**。 |
| 4 | **实时指令测试** | 主控实时消息（0x04）单字节分组按钮；排渣实时指令见外设 → 副控制器。 |
| 5 | **机器** | 子页 **机器信息**（`0x3F`、MS）与 **机器参数**（`$$` / `$N=`）。 |
| 6 | **OTA升级** | APP/Bootloader、Ymodem；记录见 `ota_test.db`。 |
| 7 | **控制台** | 点动 / Gcode / 小屏文件（gRPC）；程序控制含 `$BS`/`$BE` 循环。 |
| 8 | **效率** | 进制/ASCII 互转等。 |
| 9 | **生产测试** | 产线筛测合集（见下表）；子页懒加载；固件放本地 `auto_test/hex/`。 |
| 10 | **专项测试** | 回零、换刀专项、**自动化测试**（场景套件 + 统计/报告）。 |

### 专项测试子页

| 子页 | 说明 |
|------|------|
| **回零测试** | 单轴/全轴 `$H`、反向预移（XYZ 分距）、回零后 MPos≈0 判定、耗时统计、反复测试；**新回零回抽验证(+2mm)**（慢速撞限位用 \|MPos\| 校验，`ui/modules/homing_test.py`）。 |
| **换刀专项测试** | 还刀/拿刀/刀库/末端板场景 + **换刀过程外设互锁**（喷淋/喷气实时指令在 tool_change_active 时应被忽略）；登记与导出。 |
| **自动化测试** | 场景勾选串行执行；预设即选即用（带项数/预估）、筛选、逐项参数与状态徽标、跳过当前/重跑失败、逐项超时与卡死判定、回零优先；底部统计；导出 TXT/CSV/Word（`ui/modules/auto_test_runner.py`）。 |

### 换刀专项测试（`ui/modules/tool_change_special_test.py`）

按产品换刀逻辑做手工联调：顶部常驻快捷发令（`$200=`、`T0`/`Tn`、`$T`/`$A`、开门/关门、暂停/恢复）与「仅未测 / 全部展开折叠」；左侧还刀/拿刀/刀库/末端板场景卡（多指令发令 + `过/败/跳` 快捷判定）；更多探针/紧松刀指令可折叠；右侧汇总含未测缩略，导出可另存为 `.md`。「优化项」分组留空待产品补充。

### 自动化测试（`ui/modules/auto_test_runner.py` + `auto_test/suite_registry.py`）

入口：**专项测试 → 自动化测试**。勾选测试项后点「开始测试」串行执行；「次数」为整轮重复遍数。若勾选全轴回零则自动排到队首。

一键自动测试的最短路径：选预设 **整机全项(除精度)** → 「开始测试」。预设下拉直接显示 *项数 / 预估耗时*，选中即应用（无需再点「应用预设」），并自动展开被勾中的折叠分类。

| 分类 | 典型项 | 说明 |
|------|--------|------|
| 回归 | 回零/主轴/刀库/对刀/第四轴/虎钳/辅助/排渣 原理回归、5.3 换刀互锁 | 预设「固件原理回归」一键全选；主轴 Alarm:23 含在「主轴原理回归」 |
| 运动 | 全轴回零、行程摸底 X/Y/Z、限位触发、XY 软限位 | 回零勾选时优先执行 |
| 精度 | G53 重复精度 X/Y/Z、回程间隙 X/Y/Z | 需先在生产测试「光栅尺」打开串口，否则整类 SKIP（默认折叠） |
| 刀库 | RFID 读/写/擦除/写入读回校验、装取刀、坐标按1号刀换算 | 本页独立 `toolData` 分发；见 `utils/magazine_coords.py` |
| 探针 | Z 轴探针往复、分中 50×50 | 本页独立 PROBE 分发（默认折叠） |
| 外设 | 主轴刀柄/转速/探针/刀库门/虎钳/辅助/排渣/堵转、第四轴往返丢步检查 | 「刀库门自动测试」按 MS.TD 位循环；生产测试页另有开合盖循环 |

交互要点：

- **逐项状态徽标**：待测 / 运行中 / 通过 / 失败 / 跳过，鼠标悬停看完整结果串。
- **逐项参数**由注册表 `ITEM_PARAM_SPECS` / `ITEM_CHOICE_SPECS` 声明并自动生成 SpinBox / 下拉（如刀号、轮数、每轮读数、主轴转速场景、排渣场景），改动即持久化。
- **筛选框**按名称 / 分类 / 标签过滤（如 `rfid`、`grating`、`回归`）；分类标题显示「已选/总数」。
- **跳过当前**放弃当前项继续后续队列，不触发失败即停；**停止**中止整轮并把当前项记为 `STOPPED`。
- **重跑失败项**一键只勾选上次未通过项。
- **每项超时**取自注册表 `ITEM_TIMEOUT_SEC`（如限位触发 30min、原理回归 5min），不再是统一 10min；控制器因前置条件不满足未进入运行态时，宽限期后判 `SKIP:未启动`，队列不再干等。
- 结束自动落盘汇总到 `output/auto_test_suite_autosave_*.txt`；另可手动导出 TXT / CSV（含分类与预估列）/ Word。

离线自测：`py -3 scripts/run_all_selftests.py`（全量），或单跑 `scripts/selftest_auto_test_suite_ui.py`、`scripts/selftest_auto_test_runner.py`。

### 生产测试子标签（`ui/modules/production_test.py`）

| 子标签 | 说明 |
|--------|------|
| **整机** | 固件版本、XYZ 触发运行、主轴/探针、**摄像头预览**（需小屏 gRPC）、排渣、开门霍尔等联调（`production_test_complete_machine.py`） |
| **三模组** | 限位老化 / 急停冲击 G-code 生成与运行；**XY 软限位持续撞击**（读 `$$` 的 `$130/$131` 后往返撞击） |
| **行程摸底** | 回零后以 F50 触发 X/Y/Z 两侧硬限位，多次取平均并判定行程（X≥238、Y>200、Z>123 mm） |
| **限位触发** | 各轴正负向限位触发重复测试，同侧触发坐标极差 ≤0.01 mm 判定 |
| **光栅尺** | Modbus RTU 串口读 XYZ、分轴显示、单轴/全部清零及通信日志（精度测试的前置条件） |
| **XYZ精度** | G53 重复定位精度及正/负向八项统计、回程间隙、回零精度（光栅尺读数 + `$HX/$HY/$HZ`） |
| **刀库** | 对刀设置/开盖组合、RFID 写入/读取/擦除、开合盖循环、刀库灯带；`$T` 坐标回填及装取刀 RFID 稳定性（`production_test_tool_library.py`） |
| **Z轴探针** | 探针升降（M115/M116）与 G38.2 往复疲劳测试 |
| **第四轴** | A 轴按角度/min 或 rpm 旋转与回零；**第四轴老化**（多角度正反循环，可选同步 XY 往返） |
| **电动虎钳** | 松开（M241）、夹紧（M242）、停止（M243）及人工检测说明 |
| **分中** | 自动分中（PROBE 回调驱动），显示上/左/右/前/后各面极差与总判定 |
| **主轴散热** | 空转预热、工件零点、粗/精加工 G-code 生成与运行（`production_test_spindle_cooling.py`） |
| **自动烧录** | 主控/刀库/第四轴/虎钳/副控/主轴末端板 J-Link；手轮 esptool Type-C（`production_test_auto_burn.py`，固件目录 `auto_test/hex/`） |
| **维护** | 批量恢复主控默认 `$` 参数 |

逻辑位于 `auto_test/controllers.py`、`auto_test/soft_limit_xy.py`、`auto_test/common/`、`auto_test/limit_aging.py`、`auto_test/grating.py` 等；离线自测见 `scripts/selftest_new_features.py`、`scripts/selftest_merged_auto_test_pages.py`、`scripts/selftest_auto_test_runner.py`。
### 外设测试子标签

刀库、主轴控制、辅助设备、虎钳、**副控制器**、对刀测试等（单板测试嵌套在外设子页）。

**副控制器 · 排渣螺杆**（`utils/chip_auger_auto_scenarios.py` / `chip_auger_stall_test.py`）：

| 能力 | 说明 |
|------|------|
| 手动 | 前/左/右 队列与实时：开/关、正/反转；开速度 0～100% |
| 多场景自动 | 基础启停、规范换向、速度阶梯、三路并发、实时、队列+实时、压力循环、综合套件 |
| 堵转保护 | 模拟恢复序列，或实机观察（左/右 600/500Hz·20s；前 1300/1000Hz·35s；停→反转3s→正转，周期内最多 3 次） |

自动测试在后台**静默同步发令**，结果框只写起止摘要，避免刷屏卡 UI。用例导出：`py -3 utils/chip_auger_testcase_xlsx.py`。

**虎钳**（主控 M 字 / 实时字节；与单板「电动虎钳」不同）：

| 操作 | 队列（0x01） | 实时（0x04，载荷单字节） |
|------|--------------|---------------------------|
| 松开 | `M241` | `0xE4` |
| 加紧 | `M242` | `0xE5` |

实时松开示例帧：`FE FE 04 seq 01 E4 CRC FA`（`seq` 为当前实时消息序号）。外设页实时按钮使用 `bytes([0xE4])` / `bytes([0xE5])` 发送。

回零、设置工件零点等「其他运动控制」位于 **控制台** 页（不再放在外设·虎钳）。

其中 **主轴控制** 页包含：

- 主轴、风扇、刀柄、探针控制。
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

控制台「程序控制」另有**反复开始/结束加工测试**：按自定义间隔交替发送队列 `$BS` / `$BE`（不走实时 `!`/`~`），次数填 0 为无限循环。

### 小屏文件（控制台子页）

- 入口：**控制台 → 小屏文件**（`ui/modules/screen_file_transfer.py`）。
- 前置：顶部连接条切换到 **小屏 gRPC** 并连接成功；串口模式下发送会被拒绝。
- 发送：选择 `.nc` / `.gcode` / `.txt`，经 `sendMessage` 且 `ContentType=Gcode` 按 **begin → chunk×N → end** 分片下发（与 Nest Studio / auto_test3 一致；分片 256KB，content 为 base64；重组字节为 UTF-8 `文件名\n` + 原文件）。超过 8MB 会二次确认。
- 包装格式：
  - **分片协议 (chunked)**：默认，小屏可识别；
  - **裸文件内容 (raw)** / **文件名头 (name_header)**：仅协议联调，小屏通常忽略。
- 实现：`core/gcode_screen_transfer.py`；真机 Gcode 回包见本页日志。

---

## 主要模块接口

### UI 入口与调度（`ui/`）

| 模块 | 类 / 入口 | 主要职责 |
|------|-----------|----------|
| `main.py` | — | `QApplication`、全局样式、可选 GitLab 更新检查 |
| `ui/main_window.py` | `MainWindow` | 主窗口、标签页调度、`send_command` / `_send_command_async`、串口快慢队列、`run_on_ui`、GCODE、稳定性 |
| `ui/modules/homing_test.py` | `HomingTestModule` | 回零专项：预移、反复、MPos≈0、新回抽+2mm 验证 |
| `ui/modules/tool_change_special_test.py` | `ToolChangeSpecialTestModule` | 换刀专项：还刀/拿刀/刀库/末端板场景登记 |
| `ui/modules/peripheral_test.py` | `PeripheralTestModule` | 外设各子页、`send_command` 封装、RFID/刀库/主轴/虎钳等 |
| `ui/modules/realtime_cmd_test.py` | `RealtimeCmdTestModule` | 实时单字节指令分组按钮 |
| `ui/modules/machine_info.py` | `MachineInfoModule` | 「机器」子页：`0x3F`、状态行与 MS 位 |
| `ui/modules/machine_params.py` | `MachineParamsModule` | 「机器」子页：`$$` 查询、参数表编辑与 `$N=` 写入 |
| `ui/modules/single_board_test.py` | `SingleBoardTestModule` | 单板轮询组帧、自动测试、解析 |
| `ui/modules/ota_upgrade.py` | `OTAUpgradeModule` | OTA 界面、自动化测试、Ymodem 进度 |
| `ui/modules/screen_file_transfer.py` | `ScreenFileTransferModule` | 控制台「小屏文件」：gRPC Gcode 分片发送 |
| `ui/modules/production_test.py` | `ProductionTestModule` | 生产测试各子页调度、光栅尺、RFID/PROBE/`$$` 回调分发 |
| `ui/modules/production_test_complete_machine.py` | `CompleteMachinePanel` | 整机联调子页 |
| `ui/modules/production_test_tool_library.py` | `ToolLibraryPanel` | 生产测试刀库子页 |
| `ui/modules/production_test_spindle_cooling.py` | `SpindleCoolingPanel` | 主轴散热空转与 G-code |
| `ui/modules/production_test_auto_burn.py` | `AutoBurnPanel` | J-Link / 手轮 esptool 烧录 |
| `ui/qt_style.py` | — | 全局 QSS、`make_scroll_text` 等 |
| `ui/qt_widget_shims.py` | — | `QtStringVar`、Tk 布局 shim |

### 串口与主控（`core/serial_communication.py` · `ui/main_window.send_command`）

| 接口 | 说明 |
|------|------|
| `SerialCommunication.connect()` / `disconnect()` / `is_connected()` | 串口连接生命周期 |
| `SerialCommunication.send_command(command, message_type, max_retries)` | 组帧发送；支持 `str` / `bytes` / 完整 `FE FE…FA` 十六进制 |
| `SerialCommunication.write_frame_and_read_raw(frame)` | 已组好帧的原样收发（稳定性/单板 HEX 等） |
| `SerialCommunication.get_available_ports()` / `reset_sequences()` | 枚举 COM 口、重置队列/实时序号 |
| `SerialCommunication.port_lock` | 与 OTA、单板、实时监控共用的 RLock |
| `MainWindow._send_command_async(...)` | UI 按钮类指令入队，后台 `SerialCommandWorker` 串行执行 |
| `MainWindow.run_on_ui(func, *args)` | 后台线程安全回调主线程 |
| `MainWindow.schedule_ui(ms, func, ...)` | 主线程 `QTimer` 延迟/分帧任务 |
| `_serial_command_worker_loop`（线程名 `SerialCommandWorker`） | 串口按钮类指令单工作队列，后台串行调用 `send_command` |

### 看门狗与诊断

| 模块 | 接口 | 说明 |
|------|------|------|
| `ui_watchdog.py` | `UIWatchdog.notify_activity()` / `suspend_for(sec)` / `stop()` | 主线程心跳；GCODE 重操作期间暂停误报 |
| `gui_diagnostic_log.py` | `install_exception_logging()` / `record_gui_incident()` | 未捕获异常与卡死事件写入 `gui_diagnostics.db` |

### OTA（`core/ota_upgrade.py` · `OTAUpgrade`）

| 接口 | 说明 |
|------|------|
| `send_app_command(cmd)` | APP 模式文本指令（如 `$V`、`$REBOOT`） |
| `send_bootloader_command(0x01/0xFF/0xEE/…)` | Bootloader 十六进制子命令 |
| `ymodem_send_file(path)` | Ymodem 文件传输 |
| `exit_bootloader(max_attempts, should_stop)` | 重发 **0xEE** 直至 **G-code lock** / `[UPDATE_STOP]` |
| `detect_mode()` / `stop_upgrade()` | 模式检测与停止升级 |

### 单板协议（`core/single_board_protocol.py`）

| 接口 | 说明 |
|------|------|
| `build_frame()` / `parse_all()` / `iter_frames()` | MODBUS CRC 帧组帧与解析 |
| `build_poll_send_segment()` / `describe_poll_response_payload()` | 刀库/主轴/副控等轮询参数区 |
| `crc16_modbus()` | 单板 CRC（**≠** 主控 `utils/crc_utils.calculate_crc`） |

### 状态、参数与工具数据

| 模块 | 接口 | 说明 |
|------|------|------|
| `cnc4_protocol.py` | `format_cnc4_status_full()`、`decode_ms_status_field_for_ui()` | 主控 `<…>` 状态行 |
| `cnc4_alarm_status.py` | `detect_device_safety_halt_from_log_message()` | 稳定性/GCODE 安全停机 |
| `machine_param_settings.py` | `parse_dollar_settings_from_rx()` | `$$` / `$N=value` 解析 |
| `tool_data_format.py` | `format_tool_data_response()`、`merge_tool_data_messages()` | `$A` 刀库 JSON（含分条合并） |
| `grbl_errors.py` | `response_text_indicates_gcode_lock()` | OTA 退出 Bootloader 成功判定 |
| `database.py` | `DatabaseManager.get_config()` / `save_config()` / `add_test_record()` / `export_to_excel()` | `ota_test.db` 读写与 OTA 历史导出 |

### GCODE 与文档工具（`utils/`）

| 模块 | 接口 | 说明 |
|------|------|------|
| `gcode_third_party.py` | `validate_gcode_text()` / `analyze_gcode_text()` | pygcode 校验与统计 |
| `gcode_strip.py` | `strip_tool_change_from_gcode()` | 删除 M6/T 换刀行 |
| `sample_gcode.py` | `read_sample_gcode()` | 控制台样例加载 |
| `stability_report_docx.py` | Word 报告导出 | 稳定性测试 |
| `firmware_full_testcase_from_lab_xlsx.py` | CLI 生成 | `固件全量测试用例.md/.xlsx` |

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

- 外设测试、单板测试、控制台快捷按钮等交互式发送会提交到 `SerialCommandWorker`：**快车道**（点动、`?`、短实时指令）优先于**慢车道**（`$H`、`$A`、超长行），避免回零等长命令堵死后续点动入队。
- **`?` 状态轮询去重**：生产测试 / 一键自动化 / 机器状态弹窗（约 200ms）等多路订阅者共用 `_status_poll_queued`，队列中未执行的 `?` 合并为一次。
- 所有实际串口写操作共用 `SerialCommunication.port_lock`，防止 Windows 上并发 `WriteFile` 导致拒绝访问；**写后读响应时释放 `port_lock`**，避免主线程与后台工作线程因锁顺序不一致导致死锁。
- 需要更新界面的后台任务统一通过 `run_on_ui`（`Signal` + `QueuedConnection` 投递主线程）或 `schedule_ui` / `QTimer` 回到 Qt 主线程；`insert_test_result_block` 在非主线程调用时会自动回投。**不要在后台线程直接操作** `QPlainTextEdit`、`QtStringVar` 等 UI 对象。
- **主控测试**（发送 / 批量 / `$$` / 机器信息）与稳定性「解锁」、连接断开均在短生命周期后台线程发令；UI 只做合并后的一次文本写入，避免主线程同步串口/gRPC join 卡死。
- **日志 MONITOR**：即使勾选「实时刷新」仍有约 150ms 节流，并按省略次数合并字节摘要；协议热路径 `quiet` 扫描减少逐帧 INFO。
- **GCODE / 稳定性结果区**：进度与逐步 hex 按 N 行或约 250–300ms 批量刷新；稳定性图表在后台降采样并构建 `Figure`，主线程只挂载 canvas。
- 实时控制类单字节命令（如 `0x85`、`0x18`、`0xE4`/`0xE5` 虎钳、**进给倍率 `0xC0`～`0xCF`、主轴倍率 `0xD0`～`0xD7`**、`!`、`~`、`?`）按实时消息封装，避免被队列消息阻塞。
- **GCODE 大文件**：导入/检测分析/换刀清理在后台线程处理；编辑器 ≥50KB 时分帧 `insertText`；解释面板默认最多 **500** 行；重操作期间看门狗 `suspend_for` 避免误报卡死。
- **`UIWatchdog`**：事件循环就绪后启动（默认 18s 无心跳告警）；故意长操作应 `suspend_for`，主控发令不应再因主线程阻塞误报；`core/gui_diagnostic_log.py` 持久化卡死快照。

#### 性能验收要点

| 场景 | 期望 |
|------|------|
| 主控「发送 / 批量 / `$$` / 机器信息」 | 窗口可拖动，Watchdog 不因主线程阻塞报警 |
| 勾选实时刷新 + 高流量 MONITOR | 仍可切换标签，日志批量 flush |
| 长 GCODE 运行 | 进度条/行号平滑更新，不卡死事件循环 |
| `$H` 已入队但未开始 | 后续点动/`?` 可经快车道先执行 |
| WiFi/串口断开 | 不因 gRPC close join 假死 |
| 稳定性导出图 | 大数据集降采样，生成期间 UI 可响应 |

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
| **脚本** | `build_exe.ps1`：使用 `py -3` 调用 pip / PyInstaller；会先清空 `build/` 与 `dist\CNC4TestTool\`，失败时以非零退出码中止 |
| **产物路径** | `dist\CNC4TestTool\CNC4TestTool.exe`（无控制台窗口） |
| **附带复制** | 若存在根目录 `config.json`，会复制到 `dist\CNC4TestTool\`；若存在 `分发说明.txt`，亦会复制到该目录 |

**分发时请整体拷贝 `dist\CNC4TestTool` 文件夹**（内含 `_internal` 及依赖），不要只拷贝单个 `.exe`。

打包耗时会随分析依赖（如 pandas/matplotlib 等）较长，属正常现象。`CNC4TestTool.spec` 已收录生产测试 / `auto_test` 等惰性导入模块。

---

## 项目结构（源码布局）

以下为**版本库内 Python 源码与配置**的组织方式；本地 PyInstaller 构建会产生 `build/`、`dist/`（**已在 `.gitignore` 中忽略**）；`CNC4TestTool.spec` 与 `build_exe.ps1` **保留在仓库中**便于重复打包。

```
cnc4_test_tool/
├── main.py                      # 应用入口
├── config.json                  # 运行时 JSON（串口/WiFi、协议、UI 等；含密钥，勿提交 Git）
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
│   ├── tool_data_format.py      # $A 载荷解析：{toolData:[…]} 与分条 T 格式
│   ├── wifi_wire.py             # 小屏 gRPC 编解码与监控日志
│   ├── grpc_screen_bridge.py    # gRPC 与小屏通信桥
│   ├── gui_diagnostic_log.py    # 未捕获异常 / GUI 卡死事件
│   ├── ui_watchdog.py           # 主线程心跳看门狗
│   ├── auto_update.py           # 可选：GitLab Release 检查/更新
│   └── ymodem_128_filename_socket.py  # Ymodem 首块 128B 修正子类
│
├── ui/                          # 界面层
│   ├── __init__.py
│   ├── main_window.py           # 主窗口与大部分标签页逻辑（PySide6）
│   ├── qt_style.py              # QSS 与文本控件
│   ├── qt_widget_shims.py       # Tk 兼容 shim（遗留 pack/grid 桥接）
│   ├── modules/                 # 大块功能拆出的子模块
│   │   ├── peripheral_test.py   # 外设（含副控排渣多场景/堵转、虎钳、对刀）
│   │   ├── auto_test_runner.py  # 一键自动化
│   │   ├── tool_change_special_test.py
│   │   ├── realtime_cmd_test.py
│   │   ├── machine_info.py / machine_params.py
│   │   ├── ota_upgrade.py / screen_file_transfer.py
│   │   ├── production_test*.py  # 生产测试各子页
│   │   └── single_board_test.py / single_board_fields_qt.py
│
├── auto_test/                   # 生产测试逻辑（源码入库；hex/exe 本地）
│   ├── common/                  # 机器状态、命令队列、串口发送适配
│   ├── controllers.py           # 分中、行程摸底、精度、RFID、Z 探针等
│   ├── soft_limit_xy.py         # XY 软限位持续撞击
│   ├── win_software.py          # Windows 已装软件/J-Link 路径查找
│   ├── config_loader.py         # 读取 config.json / config.template.json
│   ├── config.template.json     # 限位老化 G-code、默认 $ 参数（无密钥）
│   ├── limit_aging.py           # 限位老化 / 急停冲击 G-code 生成
│   ├── limit_trigger_repeat.py  # 限位触发重复测试
│   ├── grating.py               # 光栅尺 Modbus 设备
│   ├── dispatch.py              # PROBE / toolData 串口文本分发
│   ├── tool_library_t_info.py   # $T 刀库/对刀仪坐标解析
│   └── hex/                     # （本地）烧录固件目录，不入库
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
│   ├── firmware_release_checklist_xlsx.py  # 从发版清单 Markdown 生成 Excel
│   ├── chip_auger_auto_scenarios.py / chip_auger_stall_test.py  # 排渣场景与堵转
│   ├── chip_auger_testcase_xlsx.py  # 排渣全量用例导出
│   ├── firmware_full_testcase_from_lab_xlsx.py
│   └── stability_report_docx.py
│
├── scripts/
│   ├── install-git-hooks.ps1 / count_lines.py
│   ├── selftest_new_features.py / selftest_merged_auto_test_pages.py
│   ├── selftest_auto_test_runner.py
│   └── selftest_chip_auger_auto.py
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
| `firmware_release_checklist_xlsx.py` | 从发版前必测清单 Markdown 生成 Excel 表格。 |
| `firmware_full_testcase_from_lab_xlsx.py` | 从小屏用例 Excel 整理固件全量用例。 |
| `chip_auger_auto_scenarios.py` | 排渣螺杆多场景步骤构建。 |
| `chip_auger_stall_test.py` | 堵转保护规格与模拟/观察流程。 |
| `chip_auger_testcase_xlsx.py` | 排渣全量测试用例导出 Excel。 |
| `stability_report_docx.py` | 稳定性测试 Word 报告导出。 |

### 仓库根目录文档与用例（非运行时）

| 路径 | 说明 |
|------|------|
| `分发说明.txt` | EXE 分发说明（打包时复制到 `dist/`） |
| `samples/gcode/` | 内置 G-code 样例与 `manifest.json` |

固件全量测试用例（`固件全量测试用例.md` / `.xlsx`）及小屏原始用例 xlsx **不纳入版本库**；需本地放置 `cnc_lab小屏软件-测试用例*.xlsx` 后运行 `utils/firmware_full_testcase_from_lab_xlsx.py` 生成。

### 数据与本地配置文件（运行时生成或可选）

| 路径 | 说明 |
|------|------|
| **`ota_test.db`** | OTA 测试记录及 OTA 页保存的串口、波特率、固件路径等（工作目录下自动生成）。 |
| **`gui_diagnostics.db`** | GUI 卡死/异常诊断记录（看门狗触发时写入）。 |
| **`config/ota_ui_prefs.json`** | OTA 界面偏好（若存在；默认 **`.gitignore`**）。 |
| **`log/`** | 开启「实时日志保存」后生成的 `cnc4_realtime_*.txt`（默认 **`.gitignore`**）。 |
| **`auto_test/config.template.json`** | 生产测试默认模板（限位老化、默认 `$` 参数）；本地 `auto_test/config.json` 可覆盖且勿提交密钥。 |
| **`auto_test/hex/`** | 自动烧录固件目录（本地放置，默认 **`.gitignore`**）。 |

---

## 代码规模（Python，源码）

统计范围：Git 已跟踪的 `*.py`，不含 `hex/`、`_internal/`、`dist/`、`build/` 等本地/生成目录；有效代码行不含空行和纯 `#` 注释行，**2026-07-28** 快照。

| 区域 | 文件数 | 代码行数 | 说明 |
|------|--------|---------|------|
| `ui/`（含 `modules/`） | 22 | 19,139 | 主窗口及各功能页（含整机/烧录/散热、专项测试等） |
| `core/` | 18 | 5,782 | 串口、WiFi/gRPC、协议及 OTA |
| `utils/` | 17 | 3,796 | G-code、CRC、用例/报告生成脚本 |
| `auto_test/` | 14 | 3,731 | 生产测试控制器、软限位、光栅尺等 |
| `scripts/` | 4 | 784 | 行数统计与离线自测 |
| `config/` | 3 | 196 | 默认常量 + `ConfigManager` |
| `main.py` | 1 | 18 | 应用入口 |
| **合计** | **79** | **33,446** | 源码总行数约 38,544，空行约 4,214 |

### 各文件行数（Top 10）

| 行数 | 文件 |
|------|------|
| 6,216 | `ui/main_window.py` |
| 2,419 | `auto_test/controllers.py` |
| 2,142 | `ui/modules/peripheral_test.py` |
| 1,574 | `core/single_board_protocol.py` |
| 1,563 | `ui/modules/single_board_test.py` |
| 1,183 | `ui/modules/production_test.py` |
| 1,152 | `ui/modules/auto_test_runner.py` |
| 909 | `ui/modules/ota_upgrade.py` |
| 805 | `utils/tool_library_testcase_docx.py` |
| 775 | `ui/modules/homing_test.py` |

重新统计：`py -3 scripts/count_lines.py git-py`。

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
13. **生产测试** 精度类子页需先在「光栅尺」子页打开光栅尺串口；PROBE / `toolData` / `$$` 回调依赖主控应答，且不要求同包带状态括号行。自动烧录需本机安装 J-Link（手轮需 esptool），固件放 `auto_test/hex/<分区>/`。
14. `config.json` 与 `auto_test/config.json` 可能含 WiFi 密码、小屏 access_code 等，**勿提交到 Git**；克隆后复制 `config.template.json` 或自行填写本地配置。
15. 离线自测（无需真机）：**一键跑全部** `py -3 scripts/run_all_selftests.py`（子进程隔离逐个执行 `scripts/selftest_*.py`，按退出码汇总；`-k 关键字` 筛选、`--failfast` 首败即停、`-v` 打印完整输出）。单跑示例：`py -3 scripts/selftest_auto_test_suite_ui.py`（自动化测试页交互与执行链）、`selftest_auto_test_runner.py`（注册表/接线/超时元数据）。新增自测脚本请让 `main()` 返回退出码并 `raise SystemExit(main())`，否则聚合器无法判定。

---

## PySide6 界面说明

- **默认入口**：`main.py` → `ui.main_window.MainWindow`（窗口标题默认「串口工具」，见 `config.json` → `ui.window_title`）。
- **外设测试 / 单板测试 / OTA / 机器信息/参数 / 实时指令 / 生产测试** 等功能位于 `ui/modules/*.py`。
- **控制台、稳定性测试** 等主窗口内标签页已改用 `QHBoxLayout` / `QGridLayout` / `QSplitter`，避免 Tk `pack` shim 导致的控件错位；控制台子页为「点动 / Gcode / 小屏文件」。
- **机器** 页：子页「机器信息」（状态行与 MS 表左右分栏，协议区置底）与「机器参数」（`$$` 读写，可拖分隔条）。
- **顶部连接条**：波特率 / 数据位默认 115200 / 8；串口高级参数在「高级…」对话框；连接按钮靠右。
- **日志**：过滤条固定顶栏，日志区自滚动（无外层双重滚动）；主控测试「协议定义」树关闭交替行色，避免 Fusion 主题下深蓝条纹。
- **单板测试**（外设子页）：左右可拖分隔条；未实现的预留页不展示。
- **生产测试**：子页与底栏日志可拖分栏，减轻空页被固定日志占高的问题。
- **`ui/qt_widget_shims.py`**：修复 `QSplitter(Qt.Orientation)`、`QLabel("文本")`、`QComboBox.get()` 等 shim 兼容问题。
- 遗留 `pack`/`grid` 调用仍可通过 `ui/qt_widget_shims.py` 桥接，新增界面请优先原生 Qt 布局；页边距统一优先 `PAD_PAGE` / `apply_compact_layout`，主操作按钮用 `primary`。

---

## 文档维护

- 本文档与当前仓库目录及标签页顺序对齐；**代码规模**与 **主要模块接口** 节随源码变更需同步更新。  
- 若增加新 `core` 或 `utils` 模块，请同步更新「项目结构」与 `utils/` 表。  
- 若调整打包入口、依赖采集或输出目录，请同步更新「打包为 EXE」与 `build_exe.ps1` / `CNC4TestTool.spec` 注释。
- GitLab 集成：`config/config.py` 中 `GITLAB_PROJECT_ID` / `GITLAB_TOKEN`；`.githooks/post-commit` 可配置提交后 `git push`（见 `scripts/install-git-hooks.ps1`）。仓库内**无** `.gitlab-ci.yml`。
