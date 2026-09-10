# CNC4.0 串口 GUI 测试工具

Python 3 + PySide6 桌面工具，经**串口**或**小屏 gRPC** 联调 CNC4.0 主控与外设：协议、外设、产测、OTA、GCODE、一键自动化。

```powershell
python -m pip install -r requirements.txt
python main.py
```

根目录 `config.json` 填串口 / 小屏 IP 与密码（**勿提交**）。产测现场参数可复制 `config/auto_test.template.json` → `config/auto_test.json`。

---

## 怎么跑起来

一条总线、多页共用状态：页面不直接占串口，发令进后台队列，状态行解析进 `machstate`，再分给产测 / 自动化。机器状态以主控主动上报为主（不再靠界面狂轮询 `?`）。

```
main.py → MainWindow
  ├─ SerialCommunication    串口组帧 / 小屏裸载荷透传
  ├─ 快/慢发送队列          急停、? 走快车道
  ├─ 状态行 → machstate     <Ready|MPos:…|MS:…>
  └─ ui/modules/            功能页分帧创建
```

- 发令：`_send_command_async`（后台线程写端口，勿在 UI 线程直接发）
- 启动：首屏只建日志/主控；其余页分帧创建并让出绘制。`pyserial`、产测控制器、自动化 Runner、OTA 库在用到时再加载
- 完成判定：看 `machstate`（Ready / Moving / Homing），不是「有回包就算成功」
- 自动化：专项测试 → 自动化测试（项表在 `suite_registry.py`）；小屏 WiFi 反复连断见专项测试 → WiFi连断稳定性
- 两套 CRC：主控 `cnc4_protocol` ≠ 单板 `single_board_protocol`，勿混用
- 后台线程不改 Qt 控件，走 `run_on_ui` 或 Signal
- 滚动日志同类只保留最近 3 份（`utils/log_retention.py`）
- 界面控件统一 9pt / 高 24px（`ui/qt_style.py` 的 `FONT_PT_UI`、`CTRL_HEIGHT`）

---

## 页面

| 页 | 做什么 |
|----|--------|
| 连接栏 | 串口 / 小屏 gRPC；选已保存 IP 会自动填密码；解锁、急停、缓停、回零 |
| 日志 / 主控测试 | 收发、组帧、CRC |
| 外设测试 | 主轴、刀库（控制/对刀设置/RFID）、对刀参数、虎钳、第四轴、副控、辅助、单板 |
| 实时指令 | `0x04` 单字节实时指令 |
| 机器 | `0x3F` / MS / `$$`（被动刷新状态） |
| OTA / 控制台 / 效率 | 升级、点动与 Gcode、进制转换 |
| 生产测试 | 整机、三轴、刀库（RFID/开盖组合/灯带）、探针、第四轴、虎钳、散热、烧录、维护 |
| 芯片类型 | 型号一览；烧录仍在生产测试 → 自动烧录 |
| 专项测试 | 回零、换刀、自动化测试套件、WiFi 连断稳定性 |

外设测试 → 刀库测试 → **对刀设置**（内层页）：读取 `$T`、设当前刀号、松/紧刀、对刀仪与 T1～T5 重置零位 / 回零。回零顺序为 **先 XY、再 Z**（刀位 Z 在零位上方 +30mm），避免斜插撞刀库。

XYZ 精度先开光栅尺；烧录固件放 `hex/<分区>/`。崩溃看 `log/native_crash.log`、`gui_diagnostics.db`。

---

## 目录

```
main.py                 # 入口
config/                 # ConfigManager、常量、模板
core/                   # 串口/gRPC、协议、OTA、Alarm
ui/                     # MainWindow + modules/ 各功能页
common/                 # machstate、发令执行器
utils/                  # 自动化场景、解析辅助、日志保留等
scripts/                # 离线自测 selftest_*.py、发布脚本
controllers.py          # 产测/套件状态机
dispatch.py             # 产测回包分发
suite_registry.py       # 一键自动化项表
```

根目录另有产测配套模块（`soft_limit_xy.py`、`grating.py`、`rf200.py` 等），由 UI / `hiddenimports` 引用，勿随意挪路径。
历史 `auto_test3/` 发布包不在本仓库源码树内。

---

## 自测与打包

```powershell
python scripts/run_all_selftests.py            # 全量离线自测
python scripts/run_all_selftests.py -k alarm   # 按文件名筛选
python scripts/run_all_selftests.py --list     # 只列出脚本
.\build_exe.ps1                                # 全量打包
.\build_exe_fast.ps1                           # 日常增量
```

分发整个 `dist\CNC4TestTool` 文件夹（含 `_internal`）。快捷键：`Ctrl+Q` 退出，`Ctrl+T` 主题，`Ctrl+7` 连接，`Ctrl+8` 刷新串口。
