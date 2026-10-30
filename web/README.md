# 小屏网页

独立于桌面 EXE。页面在浏览器里操作，本目录的 Node 服务去连小屏 gRPC。不要和桌面程序同时连接同一台小屏。

```powershell
cd web
npm install
npm test
npm start
```

浏览器打开 `http://127.0.0.1:8787`。顶栏切换日志、实时指令、外设、机器、控制台、生产测试、专项、点检、芯片、OTA、效率和单板。烧录、单板和 WiFi 连断仍用桌面程序。

要给车间访问时，复制 `config.example.json` 为 `config.json`，把 `listenHost` 改成 `0.0.0.0`，并填写 `accessToken`。`config.json` 不要提交。SSH 同步时只传 `web/`，不要覆盖服务器上的 `config.json`。
