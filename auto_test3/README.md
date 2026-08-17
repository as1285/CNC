# CNC 自动测试工具

这是一个基于 PySide6 的 Windows 桌面工具，用于 CNC 设备的联调、状态监控、G-code 指令发送、整机/模块测试、固件烧录和测试结果查询提交。

项目入口是 `auto_test3.py`，主界面和业务代码位于 `auto_test3_app/`。界面使用本项目内置的 `qfluentwidgets/` 组件库，并通过 gRPC 或串口与设备通信。

## 运行方式

推荐在项目根目录运行：

```powershell
py .\auto_test3.py
```

如果系统 `python` 命令可用，也可以运行：

```powershell
python .\auto_test3.py
```

当前环境中 `python` 可能指向 WindowsApps 占位符，无法直接启动；使用 `py` 启动器更稳定。

## 依赖

项目目前没有 `requirements.txt`。按源码导入和实际启动情况，常用依赖包括：

```powershell
py -m pip install PySide6 grpcio protobuf numpy pyqtgraph qframelesswindow requests esptool darkdetect
```

说明：

- `qfluentwidgets/` 已随项目源码放在仓库中，但其运行依赖 `darkdetect`。
- `grpcdata_pb2.py` 和 `grpcdata_pb2_grpc.py` 是已生成的 gRPC/Protobuf 文件，运行时需要 `grpcio` 和 `protobuf`。
- 固件烧录功能会调用 `esptool` 或 J-Link 相关命令，实际使用前需要确认本机驱动和工具链已安装。

## 目录结构

```text
.
├── auto_test3.py                 # 兼容启动入口，动态导入项目模块后启动 GUI
├── auto_test3_app/               # 主应用代码
├── qfluentwidgets/               # 随项目携带的 Fluent UI 组件库
├── grpcdata_pb2.py               # Protobuf 生成代码
├── grpcdata_pb2_grpc.py          # gRPC 生成代码
├── resource.qrc                  # Qt 资源描述文件
├── resource_rc.py                # Qt 资源 Python 文件
├── config.json                   # 用户配置、报警/错误码、老化测试参数
├── hex/                          # 各模块固件文件
├── logs/                         # 运行日志
├── *.txt                         # 老化测试脚本、J-Link 烧录脚本等
└── auto_test3.spec               # PyInstaller 打包配置
```

## 核心模块

`auto_test3_app/app.py`

创建 `QApplication`，实例化并显示 `MainWindow`。

`auto_test3_app/main_window.py`

主窗口。负责连接设备、组织页面、绑定信号、显示日志和状态，并接入整机测试、模块测试、自动烧录、刀库、轨迹预览等功能。

`auto_test3_app/clients.py`

通信层。`GrpcClient` 负责与 CNC 侧 gRPC 服务通信，支持文本/G-code/图片流；`SerialClient` 负责串口协议通信。

`auto_test3_app/protocol.py`

串口协议工具，包括 CRC16、命令帧生成、实时指令判断、返回帧解析、NACK 序号同步和文件命令发送。

`auto_test3_app/executor.py`

G-code 命令队列执行器。负责按顺序下发指令，并根据 `machstate.idle_status` 判断设备是否完成当前动作。

`auto_test3_app/state.py`

定义全局机器状态 `machstate`，保存坐标、主轴状态、倍率、IO、刀库、报警等实时字段。

`auto_test3_app/signals.py`

跨线程 Qt 信号桥，供 gRPC/串口后台线程向 UI 线程发送消息、状态和图片数据。

`auto_test3_app/controllers.py`

自动化测试控制器集合，包括分中、对刀、RFID、换刀、Z 探针压力测试、G53 重复定位、反向间隙、回零精度和默认主控参数写入等流程。

`auto_test3_app/result_windows.py`

结果和状态窗口，包括机器状态、机器参数、测试结果提交和结果查询。

`auto_test3_app/tool_path.py`

G-code 刀路解析和 3D 预览窗口，使用 `pyqtgraph.opengl` 渲染轨迹。

## 页面组件

`auto_test3_app/widgets_complete_machine.py`

整机联调页，包含固件版本、XYZ 运行、主轴、探针、风道、真空吸盘、摄像头、螺杆、刀库、RFID、分中等子项。

`auto_test3_app/widgets_xyz.py`

XYZ 轴测试页，包含限位老化、光栅尺读取、重复定位、回零精度、反向间隙等功能。

`auto_test3_app/widgets_auto_burn.py`

自动烧录页。按主控、刀库、第四轴、虎钳、副控、主轴末端板、手轮等分区读取 `hex/` 固件，并调用对应烧录流程。

`auto_test3_app/widgets_tool_library.py`

刀库测试页，包含对刀、RFID 读取、换刀 RFID 等测试入口。

`auto_test3_app/widgets_spindle_cooling.py`

主轴冷却/风道相关测试页。

`auto_test3_app/widgets_fourth_axis.py`

第四轴测试页。

`auto_test3_app/widgets_z_axis_probe.py`

Z 轴探针压力测试页。

`auto_test3_app/widgets_electric_vise.py`

电动虎钳测试页。

`auto_test3_app/widgets_pivot_tab.py`

通用 Pivot Tab 容器。

`auto_test3_app/widgets_modules.py`

兼容导出模块，用于保留旧的 `auto_test3_app.widgets_modules` 导入方式。

## 配置和资源

- `config.json`：保存设备 IP、访问码、主题色、错误码、报警码、默认主控参数、限位老化循环和脚本文件名。
- `hex/`：保存各控制板固件。自动烧录页会按分区读取这里的文件。
- 根目录 `*.txt`：包含限位老化 G-code 脚本和 J-Link 烧录脚本。
- `logs/` 和 `log.txt`：保存运行日志和历史调试输出。
- `resource.qrc` / `resource_rc.py`：Qt 资源文件，界面图标和图片由此加载。

结果提交和查询接口地址定义在 `auto_test3_app/config.py` 的 `BASE_URL`，当前为 `http://192.168.1.21:8002`。

## 打包

项目包含 PyInstaller 配置：

```powershell
pyinstaller .\auto_test3.spec
```

注意：`auto_test3.spec` 中当前入口路径写为 `e:/auto_test/auto_test3.py`。如果项目放在其他目录，需要先更新 spec 中的路径，或重新生成 spec 文件。

## 开发注意事项

- 运行本工具可能会向真实设备发送 G-code、点动、回零、烧录等指令，连接硬件前请确认急停、限位和运动范围安全。
- `CommandExecutor` 依赖 `machstate.idle_status` 判断队列推进，新增自动化流程时应确保设备状态解析稳定。
- gRPC 和串口后台线程不要直接更新 UI，应通过 `SignalBridge` 发信号到主线程。
- 修改配置结构时同步检查 `auto_test3_app/config.py` 中的默认值和运行时常量刷新逻辑。
- 新增固件分区时同步更新 `widgets_auto_burn.py` 的分区、目录和设备映射。
- 根目录 `jlink_*.txt` 脚本和 `auto_test3.spec` 可能包含 `E:\auto_test` / `e:/auto_test` 这类硬编码路径，迁移目录后需要同步检查。
- `config.json` 包含设备 IP、访问码等运行配置，`auto_test3_app/sn_hwtd.py` 中的飞书会话 Cookie 可能会过期，也不应提交到公开仓库。
