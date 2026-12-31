# 小屏网页

独立于桌面 EXE。页面在浏览器里操作，本目录的 Node 服务去连小屏 gRPC，记录写入 MySQL。不要和桌面程序同时连接同一台小屏。

本机开发和服务器部署都推荐 **Docker Compose**（网页 + MySQL）。开发调试也可以继续用本机 `npm start`。

### 容器（本机 / 服务器同一套）

先安装 [Docker Desktop](https://www.docker.com/products/docker-desktop/)（Windows）或 Docker Engine + Compose（Linux）。访问不了 Docker Hub 时，在 `web/.env` 里按 `.env.example` 填写 `MYSQL_IMAGE` 和 `NODE_IMAGE`。

```powershell
# 在仓库根目录
copy web\.env.example web\.env
docker compose -f web/docker-compose.yml --env-file web/.env up -d --build
```

浏览器打开 `http://127.0.0.1:8787`。停掉：

```powershell
docker compose -f web/docker-compose.yml --env-file web/.env down
```

迁到服务器时：把仓库（或至少能构建的 `web/` + `core/__init__.py` 与 `core/iot_*.py`）拷上去，同样执行上面的 `up -d --build`。车间外网访问时在 `web/.env` 填 `ACCESS_TOKEN`，浏览器第一次打开会弹框要「访问口令」，填同一个值，之后记在本机浏览器里。容器已监听 `0.0.0.0:8787`。

网页账号只使用 `MYSQL_DATABASE` 里已建好的库。云端版本的 SN 表和对比版本写在卷 `cnc_screen_web_config`，重建容器后还在。

云端版本 / 推送 OTA 需要 AWS 凭证：在 `docker-compose.yml` 里取消 AWS 卷注释，并把 `AWS_DIR` 指到宿主机的 `.aws` 目录。

### 本机直接跑 Node（可选）

```powershell
cd web
npm install
npm test
npm start
```

浏览器打开 `http://127.0.0.1:8787`。

## 页面

左侧分组：

| 组 | 页 |
|----|----|
| 联调 | 日志、控制台 |
| 设备 | 机器、固件版本、云端版本 |
| 外设 | 外设测试 |
| 测试 | 生产测试、专项测试、点检测试 |
| 其他 | 记录、芯片类型、效率 |

操作约定：

- 未连接时发令按钮置灰，急停始终可点；急停和缓停不排队，直接写给小屏。
- 日志输入即过滤，`Ctrl+F` 聚焦搜索；往上翻会停住滚动，翻回底部继续跟随。
- 指令框按 ↑↓ 翻历史；刷新页面后停在原来那页。

和桌面程序对齐、可以在网页里做的：

- **机器参数**：核对海外重点项；一键恢复只下发和产测初始化不同的值。改 `$27` 时，刀库和对刀仪的 X/Y 跟着增减。
- **固件版本**：`$V` 读各板版本，`REQUEST_SN_HWVERSION` 读小屏硬件版本和 SN。
- **云端版本**：按 SN 查 AWS IoT 影子，或按 SN 前缀批量核对。填写指定版本后，列出和输入一致的机器 SN。同一页可以选已发布分组，核对版本后按 SN 创建 AWS IoT 作业。凭证用本机 AWS profile（默认 `nestpad-ota`），不在页面里填密钥。刷新分组有 60 秒冷却。
- **对刀设置**：读 `$T`、设刀号、松紧刀、重置零位。回零先抬到机械 Z0，再走 XY，最后降 Z（刀位在零位上方 30 mm）。
- **倍率**：进给和主轴各一套百分比，用队列或实时开关决定怎么发。进给自动来回按次数走 X，运动中把实时倍率从 10% 打到 150%。
- **虎钳 / 第四轴**：虎钳保留松紧按钮，并按 MS.VCS 做队列自动测。第四轴页是快速往返和丢步检查，默认 100 轮、每步保持 300 ms。
- **点检测试**：勾选外设套件后串行执行，可多轮、失败即停、跳过当前项，并导出本次记录。没勾选时「开始测试」是次按钮；跑起来后开始键变成「运行中」，跳过和停止才高亮。
- **专项测试**：回零（反向预移、反复、行程摸底）、换刀场景登记、分中 Z 三层压测、原理回归。

烧录、单板、光栅尺和 Ymodem 升级包仍用桌面程序。云端 OTA 作业在云端版本页创建。

## MySQL

复制 `config.example.json` 为 `config.json`，填写 `mysql`。`config.json` 不要提交。

```json
"mysql": {
  "host": "127.0.0.1",
  "port": 3306,
  "user": "root",
  "password": "",
  "database": "cnc_screen"
}
```

服务能连上数据库后，第一次写入会自动建立库 `cnc_screen` 和表。库没起来时，网页仍可联调，记录页会提示连不上。写库在后台排队，数据库慢不影响指令和急停。

| 表 | 内容 |
|----|------|
| `devices` | 连接成功的小屏 IP、端口、密码，以及固件页读到的 SN |
| `sessions` | 一次连接的起止时间 |
| `events` | 发出的指令，以及报警等非周期回包。Ready 这类周期状态和状态查询 `?` 不入库 |
| `records` | 测试结论，例如进给倍率自动测试、海外重点参数核对 |
| `snapshots` | 机器参数、固件版本、刀库坐标。按小屏 IP 各留最新一份 |
| `cloud_queries` | 按 SN 查到的版本。不存影子原文 |
| `cloud_compares` | 批量核对的前缀、台数、不一致 SN 和差异明细 |

顶栏「已存设备」用 `devices` 里的记录填回 IP 和密码。对刀页可以把刀库坐标快照写回当前机器。

## 车间访问

容器部署时已默认 `LISTEN_HOST=0.0.0.0`，在 `web/.env` 设 `ACCESS_TOKEN` 即可。本机直接跑 Node 时，把 `config.json` 的 `listenHost` 改成 `0.0.0.0` 并填写 `accessToken`。不要把含密码的 `config.json` / `.env` 提交进仓库。

配置也可用环境变量覆盖（容器优先）：`LISTEN_HOST`、`LISTEN_PORT`、`ACCESS_TOKEN`、`LOG_DIR`、`MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_USER`、`MYSQL_PASSWORD`、`MYSQL_DATABASE`、`CNC_REPO_ROOT`、`CNC_PYTHON`。
