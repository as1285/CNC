# CNC4.0 串口 GUI 测试工具

基于 **Python 3 + PySide6** 的桌面工具，通过**串口**或**小屏 WiFi/gRPC** 与 CNC4.0 主控及外设通信。覆盖协议调试、外设联调、生产测试、OTA、GCODE 控制台、一键自动化与稳定性压测。

---

## 快速开始

```powershell
cd cnc4_test_tool
py -3 -m pip install -r requirements.txt
py -3 main.py
```

首次使用：在仓库根目录填写 `config.json`（串口 / 小屏 IP 与 Access Code）。该文件含密码，**不要提交 Git**。产测限位老化等可复制 `config/auto_test.template.json` 为 `config/auto_test.json` 后按现场改写。

开发调试直接跑 `main.py`，不必每次打 EXE。

---

## 实现逻辑

整体是「**一条通信总线 + 多页订阅状态**」：UI 不直接占串口，发令进后台队列，回包先解析成机器状态，再分发给生产测试 / 自动化套件。

```
main.py
  └─ MainWindow（ui/main_window.py）
        ├─ 顶部：连接栏 + 解锁/急停/缓停/回零 + 安全模式/丢包监控/主题
        ├─ SerialCommunication（core/serial_communication.py）
        │     ├─ 串口：FE FE … FA 组帧 + CRC
        │     └─ 小屏：GrpcScreenBridge 透传裸载荷（默认端口 65002）
        ├─ 快/慢双车道发送队列 → send_command
        ├─ 实时读线程 → 状态行 <Ready|MPos:…|MS:…>
        │     ├─ common.state.machstate（全局缓存）
        │     ├─ 生产测试 dispatch（PROBE / toolData）
        │     └─ 自动化套件 dispatch
        └─ 功能页（ui/modules/，分帧惰性创建）
```

### 1. 启动

`main.py` 安装异常落盘、套主题、创建 `MainWindow`，可选 GitLab 自动更新，退出时写诊断记录。

`MainWindow.__init__` 只搭骨架：配置、通信对象、顶部栏、日志页、主控测试页。外设 / 机器 / OTA / 控制台 / 生产测试 / 专项测试等在 `init_test_modules` 里**分帧创建**，避免首屏卡死。约 3 秒后启动 UI 看门狗；约 0.5 秒后按当前模式自动连串口或小屏。

### 2. 连接

顶部常驻连接栏，两种模式共用同一套 `SerialCommunication` 接口（`write` / `read` / `is_open`）：

| 模式 | 实现 | 线上形态 |
|------|------|----------|
| 串口 | `pyserial` | 完整主控帧 `FE FE [类型] [序号] [长度] [载荷] [CRC16 BE] FA` |
| 小屏 gRPC | `core/grpc_screen_bridge.py` | 与 Nest Studio 一致：`sendMessage` 双向流透传；密码走 metadata Access Code，**不调用 Register** |

小屏侧只发裸载荷（如 `$H`、`0x18`），组帧由 `core/wifi_wire.py` 处理。gRPC 另支持摄像头 JPEG 流（TOPVIEW / OVERALL）和 Gcode 分片下发（`core/gcode_screen_transfer.py`：begin / chunk / end）。

读写都走 `_port_lock`。Windows 上多线程并发 `WriteFile` 会触发拒绝访问，因此交互发令必须进队列，不能在 UI 线程直接写端口。IO 失败（拒绝访问、句柄无效等）会回主线程主动断开，并停掉产测 / 自动化 / 稳定性压测。

### 3. 发令

功能页统一走 `MainWindow._send_command_async` → 后台工作线程 → `send_command` → `SerialCommunication.write_frame_and_read_raw`。

- **快车道**：实时单字节（急停 `0x18`、缓停 `0x19`、暂停 `!`、状态 `?` 等），可打断慢命令的响应等待。
- **慢车道**：G 代码、`$H` / `$A` / `$$` / `$PL` 等长回包。`$A` / `$PL` / `$$` 使用更长总超时与静默判定，避免多帧被截断。
- **`?` 去重**：队列里已有未执行的状态查询时合并为一次，避免产测 200ms 轮询把发送队列打满。
- 主控测试页可组帧、改序号、CRC 校验、原样发送完整 hex 帧。

实时控制判定见 `ui/main_window.py` 的 `_is_realtime_control_command`（`0x85` / `0x18` / `0x19` / `0xE4–0xE6` / `!` / `~` / `?` 及 `0xC0–0xCF`、`0xD0–0xD7`）。

### 4. 收包与机器状态

后台实时读线程轮询接收缓冲：

- 空闲且未开「实时刷新」：只排空缓冲并更新坐标，不刷 MONITOR，减轻 UI 压力。
- 发令窗口或已开实时刷新：写 MONITOR（节流合并），并做协议扫描。
- 无论是否写日志，周期状态行都会解析，供产测状态机使用。

状态行形如 `<Ready|MPos:…|WPos:…|T:…|MS:0101…>`，由 `core/cnc4_protocol.py` 抽括号行，`core/machine_status_parse.py` 拆字段，写入全局 `common.state.machstate`（坐标、刀号、MS 位、拉刀状态等）。连接栏徽章、机器信息弹窗、`CommandExecutor` 完成判定都读这份缓存。

主控帧消息 ID：

| ID | 含义 |
|----|------|
| `0x01` / `0x04` | 发送：队列 / 实时 |
| `0x02` / `0x03` | 队列成功 / 失败响应（载荷首字节为节 3.4 错码） |
| `0x05` | 实时响应 |
| `0x06` | 状态 / 扩展上报（多为 `<>` 文本，不按首字节错码解释） |

**主控 CRC**（`utils/crc_utils.py`，查表，初值 `0xFFFF`）与**单板协议 CRC**（`core/single_board_protocol.py`，CRC-16/MODBUS）不同，禁止混用。

### 5. 生产测试

`ui/modules/production_test.py` 整合原独立产测：子页懒构建（整机 / 三轴 / 刀库 / Z 探针 / 第四轴 / 电动虎钳 / 主轴散热 / 自动烧录 / 维护）。

运动类流程不靠「发完即成功」，而是：

1. `SerialCommandClient` 把文本交给 `_send_command_async`
2. `CommandExecutor`（`common/executor.py`）按 `machstate.idle_status`（Ready / Moving / Homing / ATC / Pause / Alarm）判定上一条是否完成再发下一条
3. `dispatch.ProductionTestDispatch` 把 `[PROBE:…]`、`toolData` 分给各控制器
4. 控制器在 `controllers.py`（分中、RFID、行程摸底、回零精度、软限位、拉刀循环等）用 Qt Signal 回报进度

三轴精度依赖光栅尺串口（`grating.py`），须先打开光栅尺再跑 XYZ 精度。固件烧录读本地 `hex/<分区>/`（不入库）。

### 6. 一键自动化

入口：**专项测试 → 自动化测试**（`ui/modules/auto_test_runner.py`）。

- 测试项与预设是纯数据：`suite_registry.py`（`SUITE_ITEMS` / `PRESETS` / 超时与预估）
- 启动时为每项绑定控制器：RFID / 分中走 `controllers.py`；外设循环走 `_MsBitCycleRunner`（按 MS 位反向发令并等待到位）；原理回归走 `utils/*_principle_auto.py` 等
- 勾选项按 `default_run_order` 串行入队，支持多轮、失败即停、跳过当前、重跑失败、逐项参数
- 运行中 200ms 轮询 `?`；`$PL` / `$T` 等长回包项会暂停轮询，避免抢应答
- 实时日志：`log/auto_test_suite_*.txt`；汇总可导出 TXT / CSV / Word

当前分类与预设：

| 分类 | 代表项 |
|------|--------|
| 回归 | 主轴 / 刀库 / 对刀 / 第四轴 / 虎钳 / 辅助 / 排渣原理；5.3 换刀互锁；子模块 `$PL` |
| 刀库 | RFID 读写、擦除、装取刀 RFID |
| 外设 | 分中、主轴刀柄/转速、探针、刀库门、虎钳、辅助、排渣（含堵转）、第四轴往返丢步 |

预设：`固件原理回归`、`5.3换刀分支回归`、`外设冒烟`、`刀库全套`、`整机全项`。回零 / 限位 / 精度仍在专项测试或生产测试页，不在该套件内。

### 7. 线程与 UI

后台线程**不得直接改 Qt 控件**。统一经：

- `run_on_ui`：排队回主线程，每 tick 最多处理 48 个回调，避免事件风暴
- Signal + `QueuedConnection`：控制器 `finished` / `progress`
- `UIWatchdog`：主线程心跳，卡死写入诊断库

日志、周期徽章、测试结果框都走上述路径。关闭窗口时置 `_closing`，丢弃积压回调。

---

## 界面与功能

顶层标签页（创建顺序）：

| 区域 | 说明 |
|------|------|
| **连接栏** | 串口或小屏 gRPC，任意页可连接；周期状态徽章 |
| **日志** | 收发调试；可选实时刷新、级别过滤、落盘 `log/cnc4_realtime_*.txt` |
| **主控测试** | 队列/实时组帧、CRC、批量发送、原样 hex |
| **外设测试** | 主轴、第四轴、刀库、副控（排渣多场景/堵转）、辅助、虎钳、对刀；内嵌**单板测试** |
| **实时指令** | 主控 `0x04` 单字节分组联调 |
| **机器** | 机器信息（`0x3F` / MS / `$PL`）；机器参数（`$$` / `$N=`） |
| **OTA** | APP / Bootloader、Ymodem；记录 `ota_test.db` |
| **控制台** | 点动、Gcode 逐行发送、稳定性压测、小屏文件分片 |
| **效率** | 十六进制 / 十进制 / ASCII 互转，主控 CRC |
| **生产测试** | 整机 / 三轴 / 刀库 / 探针 / 第四轴 / 虎钳 / 散热 / 烧录 / 维护 |
| **专项测试** | 回零、换刀专项、一键自动化 |

顶部工具：解锁、急停、缓停（实时 `0x19`）、回零、安全模式、`$PL` 丢包监控。

---

## 目录结构

```
cnc4_test_tool/
├── main.py                      # 入口
├── config.json                  # 本地连接配置（勿提交）
├── config/                      # 默认常量、ConfigManager、产测模板
├── core/                        # 通信与协议
│   ├── serial_communication.py  # 串口 / gRPC 统一端口
│   ├── cnc4_protocol.py         # 主控帧、错码、状态字段
│   ├── machine_status_parse.py  # <Ready|…> / MS 位表
│   ├── single_board_protocol.py # 刀库/主轴末端/副控/四轴/虎钳单板帧
│   ├── grpc_screen_bridge.py    # 小屏 gRPC
│   ├── wifi_wire.py             # 小屏裸载荷编解码
│   ├── ota_upgrade.py           # OTA / Ymodem
│   ├── gcode_screen_transfer.py # 小屏 Gcode 分片
│   ├── ui_watchdog.py           # 主线程卡死检测
│   └── gui_diagnostic_log.py    # 异常 / 退出诊断
├── ui/
│   ├── main_window.py           # 主窗：连接、队列、日志、控制台
│   └── modules/                 # 各功能页
├── common/                      # CommandExecutor、machstate、SerialCommandClient
├── suite_registry.py            # 自动化测试项 / 预设（无 Qt）
├── dispatch.py                  # PROBE / toolData 分发
├── controllers.py               # 产测 / 套件状态机
├── config_loader.py             # 产测 auto_test.json
├── grating.py / soft_limit_xy.py / limit_*.py / rf200.py …
├── utils/                       # CRC、原理回归脚本、Gcode、报告导出
├── scripts/                     # 离线自测
├── samples/gcode/               # 样例加工程序
├── hex/                         # 本地固件（不入库）
└── log/                         # 运行时日志（不入库）
```

独立产测 **auto_test3** 的 Python 源码已扁平合并进本仓库根目录（`ui/modules/production_test*.py`、`controllers.py`、`dispatch.py`、`config/auto_test.json` 等）。**勿再保留** 历史打包目录 `auto_test3/`、`auto_test3(3)/`（仅含 exe、`_internal`、`.pyd` 与日志，不是可维护源码）。

---

## 开发注意

1. **两套协议**：主控（`serial_communication` + `cnc4_protocol`）与单板（`single_board_protocol`）CRC / 长度字节语义不同。
2. **后台不碰控件**：用 `run_on_ui` 或 Signal；不要在工作线程读当前标签页。
3. **发令走队列**：`_send_command_async`；需要写入指定结果框时传 `ui_context`。
4. **完成判定看状态**：产测 / 套件依赖 `machstate`，不要只看串口「有回包」。
5. **长回包让路**：`$A` / `$PL` / `$$` / `$H` 有单独超时；自动化里部分项会暂停 `?` 轮询。
6. **XYZ 精度**先开光栅尺串口；烧录固件放 `hex/<分区>/`。
7. 崩溃 / 卡死：`log/native_crash.log`、`gui_diagnostics.db`；可用 `scripts/show_crash_diagnostics.py`。

---

## 离线自测

```powershell
py -3 scripts/run_all_selftests.py            # 全部
py -3 scripts/run_all_selftests.py -k alarm   # 文件名含 alarm
py -3 scripts/run_all_selftests.py --list     # 只列出
```

各自测以子进程隔离（部分会起 Qt 窗口并以 `os._exit` 退出），按退出码汇总。覆盖协议解析、套件注册表、原理回归、RFID、看门狗等，不代替实机联调。

---

## 打包 EXE（Windows）

**全量干净构建**（改依赖 / 首次 / spec 大改）：

```powershell
.\build_exe.ps1
```

**快速增量打包**（日常改代码，约 3～6 分钟；保留 `build/` 缓存、不跑 pip）：

```powershell
.\build_exe_fast.ps1
```

产物：`dist\CNC4TestTool\CNC4TestTool.exe`。分发时请整体拷贝 `dist\CNC4TestTool` 文件夹（含 `_internal`）。

体积主要来自 PySide6 + matplotlib + grpc；定时任务用 `build_exe_fast.ps1`。

---

## 快捷键

| 快捷键 | 功能 |
|--------|------|
| `Ctrl+Q` | 退出 |
| `Ctrl+T` | 切换浅色 / 深色主题 |
| `Ctrl+7` | 连接 / 断开 |
| `Ctrl+8` | 刷新串口列表 |
