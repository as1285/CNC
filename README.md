# CNC4.0 串口 GUI 测试工具

Python 3 + PySide6 桌面工具，经**串口**或**小屏 gRPC** 联调 CNC4.0 主控与外设：协议、外设、产测、OTA、GCODE、一键自动化。

```powershell
py -3 -m pip install -r requirements.txt
py -3 main.py
```

根目录 `config.json` 填串口 / 小屏 IP 与密码（**勿提交**）。产测现场参数可复制 `config/auto_test.template.json` → `config/auto_test.json`。

---

## 怎么跑起来

一条总线、多页共用状态：页面不直接占串口，发令进后台队列，回包解析进 `machstate`，再分给产测 / 自动化。

```
main.py → MainWindow
  ├─ SerialCommunication    串口组帧 / 小屏裸载荷透传
  ├─ 快/慢发送队列          急停、? 走快车道
  ├─ 状态行 → machstate     <Ready|MPos:…|MS:…>
  └─ ui/modules/            功能页分帧创建
```

- 发令：`_send_command_async`（后台线程写端口，勿在 UI 线程直接发）
- 完成判定：看 `machstate`（Ready / Moving / Homing），不是「有回包就算成功」
- 自动化：专项测试 → 自动化测试（项表在 `suite_registry.py`）
- 两套 CRC：主控 `cnc4_protocol` ≠ 单板 `single_board_protocol`，勿混用
- 后台线程不改 Qt 控件，走 `run_on_ui` 或 Signal

---

## 页面

| 页 | 做什么 |
|----|--------|
| 连接栏 | 串口 / 小屏 gRPC；解锁、急停、缓停、回零 |
| 日志 / 主控测试 | 收发、组帧、CRC |
| 外设 / 实时指令 / 单板 | 主轴、刀库、副控、虎钳、`0x04` 单字节 |
| 机器 | `0x3F` / MS / `$$` |
| OTA / 控制台 / 效率 | 升级、点动与 Gcode、进制转换 |
| 生产测试 | 整机、三轴、刀库、探针、烧录等 |
| 专项测试 | 回零、换刀、一键自动化 |

XYZ 精度先开光栅尺；烧录固件放 `hex/<分区>/`。崩溃看 `log/native_crash.log`、`gui_diagnostics.db`。

---

## 目录

```
main.py                 # 入口
config/                 # ConfigManager、常量、模板
core/                   # 串口/gRPC、协议、OTA、Alarm、自动更新
ui/                     # MainWindow + modules/ 各功能页
common/                 # machstate、发令执行器
utils/                  # 自动化场景、解析辅助、样例刷新等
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
py -3 scripts/run_all_selftests.py
.\build_exe.ps1          # 全量
.\build_exe_fast.ps1     # 日常增量
```

分发整个 `dist\CNC4TestTool` 文件夹。快捷键：`Ctrl+Q` 退出，`Ctrl+T` 主题，`Ctrl+7` 连接，`Ctrl+8` 刷新串口。

### GitLab Release 自动更新

客户端启动（或菜单「工具 → 检查更新」）会对照内网 GitLab Release：

**维护者打包发布（推荐一条命令）：**

```powershell
# 任选其一配置 Token（api 权限），勿提交 config.json
$env:GITLAB_TOKEN = "<你的 Private-Token>"
# 或在 config.json → update.gitlab_token 填写

.\build_exe.ps1
```

默认流程：**patch 递增 `APP_VERSION` → 打 EXE → 上传 zip 并创建/更新 GitLab Release**。  
其他用户下次打开旧版 EXE 会提示更新。

可选参数：

```powershell
.\build_exe.ps1 -NoPublish   # 只升版本+打包，不上传
.\build_exe.ps1 -NoBump       # 不升版本，只打包（可配合 -NoPublish）
```

仅上传、不重新打包时：

```powershell
.\scripts\publish_gitlab_release.ps1 -SkipBuild
```

可选：在用户本机 `config.json` 写 `update.gitlab_token`（私有项目下载更新用，勿提交）。
