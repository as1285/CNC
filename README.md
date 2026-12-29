# CNC4.0 串口 GUI 测试工具

Python 3 + PySide6 桌面工具，经**串口**或**小屏 gRPC** 联调 CNC4.0 主控与外设：协议、外设、产测、OTA、GCODE、一键自动化。

```powershell
python -m pip install -r requirements.txt
python main.py
```

根目录 `config.json` 填串口 / 小屏 IP 与密码（**勿提交**）。产测现场参数可复制 `config/auto_test.template.json` → `config/auto_test.json`。

浏览器联调同一台小屏时用 `web/`（推荐 Docker Compose，见 [web/README.md](web/README.md)）。网页和桌面程序不要同时连同一台小屏。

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
- 导航：左侧分组侧栏（`ui/nav_sidebar.py`）；新加的页按标题归组，没归到组的落在「其他」
- 未连接时发令按钮置灰，急停始终可点；连接后参数锁定（`_sync_connection_ui`）
- 完成判定：看 `machstate`（Ready / Moving / Homing），不是「有回包就算成功」
- 自动化：点检测试跑外设与刀库套件，原理回归在专项测试 → 回归（项表在 `utils/suite_registry.py`）
- 两套 CRC：主控 `cnc4_protocol` ≠ 单板 `single_board_protocol`，勿混用
- 后台线程不改 Qt 控件，走 `run_on_ui` 或 Signal
- 滚动日志同类只保留最近 3 份（`utils/log_retention.py`）
- 界面控件统一 9pt / 高 24px（`ui/qt_style.py` 的 `FONT_PT_UI`、`CTRL_HEIGHT`）；页边距和分组间距看同文件的 `PAD_PAGE`、`SPACING_*`

---

## 页面

| 页 | 做什么 |
|----|--------|
| 连接栏 | 串口 / 小屏 gRPC；选已保存 IP 会自动填密码；解锁、急停、缓停、回零 |
| 日志 / 主控测试 | 收发、组帧、CRC |
| 外设测试 | 主轴（一套倍率，队列/实时切换）、刀库（控制/对刀设置/RFID）、对刀参数、虎钳（含队列自动测）、第四轴往返、副控、辅助、实时指令（`0x04` 单字节）、单板 |
| 机器 | 机器信息 `?` / `$PL` / `$V`；机器参数 `$$`。海外重点项可核对，一键恢复只写回不一致的值；`$27` 变化会同步刀库和对刀仪的 X/Y |
| 固件版本 | `$V` 读各板固件/硬件版本，`REQUEST_SN_HWVERSION` 读小屏硬件版本和 SN |
| 云端版本 | 按 SN 查 AWS IoT 影子里最近上报的版本，也可按前缀批量核对 |
| OTA / 控制台 / 效率 | 升级、点动与 Gcode、进制转换 |
| 生产测试 | 整机、三轴、探针、第四轴、烧录 |
| 芯片类型 | 型号一览；烧录仍在生产测试 → 自动烧录 |
| 专项测试 | 回零（反向预移、反复、行程摸底）、换刀、分中 Z 压测、原理回归 |
| 点检测试 | 外设功能串行套件：小屏 SN、RFID、主轴刀柄/转速/探针/进给倍率、刀库门、反复换刀、虎钳、第四轴往返、辅助、排渣（项表在 `utils/suite_registry.py`） |

外设测试 → 刀库测试 → **对刀设置**（内层页）：读取 `$T`、设当前刀号、松/紧刀、对刀仪与 T1～T5 重置零位 / 回零。回零先开门，先抬 Z 到机械零位，再走 XY，最后降 Z（刀位 Z 在零位上方 +30mm），避免带刀横移或斜插撞刀库。

XYZ 精度先开光栅尺；烧录固件放 `hex/<分区>/`。崩溃看 `log/native_crash.log`、`gui_diagnostics.db`。

---

## 目录

```
main.py                      # 桌面入口
web/                         # 小屏网页（Node）。用法见 web/README.md
config/                      # ConfigManager、常量、模板、产测运行时配置
core/                        # 串口/gRPC、协议、OTA、Alarm、云端影子
core/controllers.py          # 产测/套件状态机
core/dispatch.py             # 产测回包分发
ui/                          # MainWindow + modules/ 各功能页
common/                      # machstate、发令执行器
utils/                       # 自动化场景、解析辅助、日志保留等
utils/suite_registry.py      # 一键自动化项表
scripts/                     # 离线自测 selftest_*.py、发布脚本
samples/                     # G-code 样例与轮巡老化程序
```

产测配套模块（光栅尺、软限位撞击、限位反复触发等）在 `core/` 与 `utils/`，由 UI / `hiddenimports` 引用。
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

分发整个 `dist\CNC4TestTool` 文件夹（含 `_internal`）。快捷键：`Ctrl+Q` 退出，`Ctrl+T` 主题，`Ctrl+7` 连接，`Ctrl+8` 刷新串口，`Ctrl+F` 搜索日志。

---

## 小屏网页

浏览器里联调小屏，不参与桌面 EXE 打包。不要和桌面程序同时连接同一台小屏。

```powershell
# 仓库根目录，容器（本机 / 服务器同一套）
copy web\.env.example web\.env
docker compose -f web/docker-compose.yml --env-file web/.env up -d --build
```

打开 `http://127.0.0.1:8787`。也可用本机 `cd web && npm start`。页面、MySQL、环境变量和车间访问见 [web/README.md](web/README.md)。
