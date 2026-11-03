# 小屏网页

独立于桌面 EXE。页面在浏览器里操作，本目录的 Node 服务去连小屏 gRPC。不要和桌面程序同时连接同一台小屏。

```powershell
cd web
npm install
npm test
npm start
```

浏览器打开 `http://127.0.0.1:8787`。左侧按联调、设备、外设、测试分组。设备里有固件版本和云端版本；外设里有对刀设置和进给倍率自动测试；机器参数可核对并恢复海外重点项。记录页查看 MySQL 里的设备、收发和测试结论。连接信息写在 `web/config.json` 的 `mysql`，默认库名 `cnc_screen`。烧录、单板和 WiFi 连断仍用桌面程序。云端版本使用本机 AWS profile，不在网页里填密钥。

要给车间访问时，复制 `config.example.json` 为 `config.json`，把 `listenHost` 改成 `0.0.0.0`，并填写 `accessToken`。`config.json` 不要提交。SSH 同步时只传 `web/`，不要覆盖服务器上的 `config.json`。
