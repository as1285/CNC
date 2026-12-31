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
- 自动化：点检测试跑外设套件，原理回归在专项测试 → 回归。两页共用一台机床，同时只能跑一页
- 两套 CRC：主控 `cnc4_protocol` ≠ 单板 `single_board_protocol`，勿混用
- 后台线程不改 Qt 控件，走 `run_on_ui` 或 Signal
- 滚动日志同类只保留最近 3 份（`utils/log_retention.py`）
- 界面控件统一 9pt / 高 24px（`ui/qt_style.py` 的 `FONT_PT_UI`、`CTRL_HEIGHT`）；页边距和分组间距看同文件的 `PAD_PAGE`、`SPACING_*`

---

## 页面

左侧按组排列，顶栏在每一页都能用。

| 组 | 页 | 做什么 |
|----|----|--------|
| 顶栏 | — | 串口 / 小屏 gRPC 连接，选已保存 IP 会自动填密码；指令框、刀号；解锁、回零、缓停、急停；软限位、安全模式、丢包率、自动解锁开关；倍率和转速读数 |
| 常用 | 日志 | 收发记录，按级别着色，可搜索 |
| | 控制台 | 点动；Gcode 校验、分析、生成与发送；小屏文件传输 |
| | 机器 | 机器信息 `?` / `$PL` / `$V`；机器参数 `$$`。海外重点项可核对，一键恢复只写回不一致的值；`$27` 变化会同步刀库和对刀仪的 X/Y |
| 测试 | 主控测试 | 组帧、CRC、序号、急停与解锁 |
| | 外设测试 | 主轴末端板（一套倍率，队列 / 实时切换）、刀库（控制、对刀设置、对刀参数、RFID）、虎钳（含队列自动测）、第四轴往返、副控制器、辅助设备、实时指令（`0x04` 单字节）、单板测试 |
| | 生产测试 | 整机、三轴、Z 轴探针、第四轴、自动烧录 |
| | 专项测试 | 回零（反向预移、反复、行程摸底）、换刀、分中 Z 压测、原理回归 |
| | 点检测试 | 外设套件串行执行：小屏 SN、RFID、主轴刀柄 / 转速 / 探针 / 进给倍率、刀库门、反复换刀、虎钳、第四轴往返、辅助、排渣 |
| 固件 | 固件版本 | `$V` 读各板固件 / 硬件版本，`REQUEST_SN_HWVERSION` 读小屏硬件版本和 SN |
| | OTA升级 | 主控、刀库等模块固件升级，A / B 分区回退 |
| | 云端版本 | 按 SN 查 AWS IoT 影子里最近上报的版本，按前缀批量核对并列出指定版本一致的 SN，推送 OTA；「NES 版本」子页从 AWS 拉取全部设备并合并 NES 入库信息，按 SN 批量查各模块版本，并与「查询」子页填的对比版本核对；双击设备看诊断、实时状态、上下线、MQTT 日志、加工结果和产测记录 |
| | 芯片类型 | 型号一览；烧录在生产测试 → 自动烧录 |
| 工具 | 效率 | 进制、CRC、变频器频率与转速换算 |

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
utils/suite_registry.py      # 自动化测试项：分组、参数、预估、超时、场景预设
utils/suite_item_details.py  # 自动化测试项的说明文字
ui/modules/suite/            # 自动化套件：调度、接线、设置、日志、报告、列表控件
ui/modules/auto_test_runner.py  # 点检测试 / 回归页面
scripts/                     # 离线自测 selftest_*.py、崩溃日志查看、git 钩子安装
samples/                     # G-code 样例与轮巡老化程序
```

新增一个自动化测试项：在 `suite_registry.py` 加一条规格，在 `suite_item_details.py` 写说明，在 `ui/modules/suite/wiring.py` 登记执行它的 Runner。漏了哪一处，`selftest_auto_test_runner.py` 会报错。

产测配套模块（光栅尺、XY 软限位撞击、限位反复触发等）在 `core/` 与 `utils/`。惰性 `import` 的模块要写进 `CNC4TestTool.spec` 的 `hiddenimports`，否则打包后找不到。

以下文件在桌面程序里没有引用，但仍在使用，清理时不要删：

- `core/iot_shadow_bridge.py`、`core/iot_ota_bridge.py`：网页端的云端版本和推送 OTA 用子进程调用
- `utils/fetch_sample_gcode.py`：手动更新 `samples/gcode/`
- `cursor_sand_web.py`：统计 Cursor 用量的独立小工具，随本仓库维护，运行 `python cursor_sand_web.py`

---

## 自测与打包

```powershell
python scripts/run_all_selftests.py            # 全量离线自测
python scripts/run_all_selftests.py -k alarm   # 按文件名筛选
python scripts/run_all_selftests.py --list     # 只列出脚本
.\build_exe.ps1                                # 全量打包：首次、升级依赖后、正式发布前
.\build_exe_fast.ps1                           # 日常增量：import 和依赖没变时只替换 EXE（判断在 scripts/pack_cache.py）
```

「NES 版本」页的默认账号放在 `config/nes.json`（格式见 `config/nes.example.json`）。仓库是公开的，这个文件不入库；打包机上有它时会带进安装包。

分发整个 `dist\CNC4TestTool` 文件夹（含 `_internal`）。快捷键：`Ctrl+Q` 退出，`Ctrl+7` 连接，`Ctrl+8` 刷新串口，`Ctrl+F` 搜索日志。

---

## 小屏网页

浏览器里联调小屏，不参与桌面 EXE 打包。不要和桌面程序同时连接同一台小屏。

```powershell
# 仓库根目录，容器（本机 / 服务器同一套）
copy web\.env.example web\.env
docker compose -f web/docker-compose.yml --env-file web/.env up -d --build
```

打开 `http://127.0.0.1:8787`。也可用本机 `cd web && npm start`。页面、MySQL、环境变量和车间访问见 [web/README.md](web/README.md)。
