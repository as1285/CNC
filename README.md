# CNC4.0 串口 GUI 测试工具

基于 **Python 3 + PySide6** 的桌面工具，通过**串口**或**小屏 WiFi/gRPC** 与 CNC4.0 主控及外设通信，覆盖协议调试、外设联调、生产测试、OTA、GCODE 控制台与稳定性压测等场景。

---

## 快速开始

```powershell
cd cnc4_test_tool
py -3 -m pip install -r requirements.txt
py -3 main.py
```

首次使用：复制 `config/config.template.json` 或参考已有 `config.json` 填写串口 / 小屏参数（**含密码，勿提交 Git**）。

---

## 主要功能

| 区域 | 说明 |
|------|------|
| **连接** | 顶部常驻：串口或小屏 gRPC，任意页可连接 |
| **日志** | 收发调试；可选实时刷新、实时监控、落盘 `log/cnc4_realtime_*.txt` |
| **主控测试** | 组帧/CRC、批量发送、机器参数 `$$` |
| **外设测试** | 刀库、主轴、虎钳、副控（排渣多场景/堵转）、对刀等；含单板测试 |
| **实时指令** | 主控 `0x04` 单字节指令分组联调 |
| **机器** | 机器信息（`0x3F`/MS）、机器参数（`$$` / `$N=`） |
| **OTA** | APP/Bootloader、Ymodem；记录 `ota_test.db` |
| **控制台** | 点动、Gcode、小屏文件分片下发 |
| **生产测试** | 整机/三模组/行程/限位/光栅尺/精度/刀库/烧录等产线项 |
| **专项测试** | 回零、换刀专项、**一键自动化**（场景套件 + 报告导出） |

### 一键自动化（专项测试 → 自动化测试）

- 勾选测试项后串行执行；支持预设、筛选、逐项参数、失败即停、跳过当前、重跑失败项。
- 典型分类：**回归**（主轴/刀库/对刀等原理）、**外设**、**刀库**（RFID 读写等）、**探针**。回零/限位/精度项在专项测试或生产测试页。
- 运行日志实时写入 `log/auto_test_suite_*.txt`；汇总可导出 TXT/CSV/Word。
- 离线自测：`py -3 scripts/run_all_selftests.py`

---

## 目录结构（简）

```
cnc4_test_tool/
├── main.py                 # 入口
├── config/                 # 默认常量 + ConfigManager
├── core/                   # 串口、协议、OTA、gRPC、看门狗
├── ui/                     # 主窗口 + modules/ 各功能页
├── common/                 # 产测共用（执行器、状态、串口）
├── controllers.py 等       # 产测/自动化测试逻辑（原 auto_test/）
├── utils/                  # Gcode、CRC、用例导出等
├── scripts/                # 自测脚本
├── hex/                    # 本地固件（不入库）
└── log/                    # 运行时日志（不入库）
```

---

## 打包 EXE（Windows）

**全量干净构建**（改依赖 / 首次 / spec 大改后）：

```powershell
.\build_exe.ps1
```

**快速增量打包**（日常改代码后，约 3~6 分钟；保留 `build/` 缓存、不跑 pip）：

```powershell
.\build_exe_fast.ps1
```

**开发调试**（秒级启动，不必每次打 EXE）：

```powershell
py -3 main.py
```

产物：`dist\CNC4TestTool\CNC4TestTool.exe`（请整体拷贝 `dist\CNC4TestTool` 文件夹分发）。

慢在哪：PySide6 + matplotlib + grpc 体积大；旧版 spec 曾 `collect_all` 扫入全套测试包（已优化）。定时任务请用 `build_exe_fast.ps1`。

---

## 开发注意

1. **主控协议**（`core/serial_communication.py`）与**单板协议**（`single_board_protocol.py`）CRC/帧格式不同，勿混用。
2. **后台线程不得直接操作 Qt 控件**；日志/UI 更新走 `run_on_ui` 或 Signal + `QueuedConnection`。
3. 交互发令优先 `_send_command_async` / `SerialCommandWorker`（快/慢双车道 + 串口锁）。
4. 生产测试「三轴 → XYZ精度」需先打开光栅尺串口；固件烧录放本地 `hex/<分区>/`。
5. 崩溃/卡死诊断：`log/native_crash.log`、`gui_diagnostics.db`。

---

## 快捷键

| 快捷键 | 功能 |
|--------|------|
| `Ctrl+Q` | 退出 |
| `Ctrl+T` | 切换主题 |
| `Ctrl+7` | 连接/断开 |
| `Ctrl+8` | 刷新串口列表 |
