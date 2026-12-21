"""生产测试 → 自动烧录：用本机 J-Link / esptool 把 ``hex/`` 下固件烧到各模组。

由 ``ProductionTestModule`` 挂「自动烧录」子页（仅烧录操作）。
「芯片类型」一览挂在主窗口顶层页，见 ``build_chip_type_page``。
固件放 ``hex/<分区>/``（不入库）。

- 主控及多数 MCU：查本机 J-Link，生成临时烧录脚本后 ``subprocess`` 调用
- 手轮：``HandwheelBurnThread`` 后台跑 esptool；缺 flasher stub 时自动加 ``--no-stub``

烧录走 USB/调试器，不走主控串口协议。烧录中勿拔 J-Link 或关页。
依赖本机已装 SEGGER J-Link 或 Python esptool。
"""

from __future__ import annotations

import contextlib
import io
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtSerialPort import QSerialPortInfo
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from win_software import find_software_install_path, list_installed_software
from ui.qt_widget_shims import QPushButton


def _app_root() -> Path:
    """源码运行用仓库根；打包 EXE 用可执行文件所在目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def _hex_root(app_root: Path) -> Path:
    """固件目录优先 ``<应用根>/hex``；打包后若仅有 ``_internal/hex`` 则回退到那里。"""
    preferred = app_root / "hex"
    if preferred.is_dir():
        return preferred
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", app_root / "_internal"))
        fallback = meipass / "hex"
        if fallback.is_dir():
            return fallback
    return preferred


def _relative_display(path: Path, base: Path) -> str:
    """相对 ``base`` 显示路径；无法相对化时退回 ``hex``。"""
    try:
        return str(path.resolve().relative_to(base.resolve()))
    except ValueError:
        return "hex"


class HandwheelBurnThread(QThread):
    """后台线程：用 esptool 烧录手轮 ESP32 固件。"""
    burn_finished = Signal(bool, str)
    burn_output = Signal(str)

    def __init__(self, args: list[str], port: str, parent=None):
        """保存 esptool 参数与目标串口。"""
        super().__init__(parent)
        self.args = args
        self.port = port

    def run(self):
        """在后台执行 esptool，缺 stub 时自动加 --no-stub。"""
        try:
            import esptool

            self.burn_output.emit(f"手轮烧录参数：port={self.port}，baud=921600，目标=ESP32")
            self._run_esptool(esptool, self.args)
        except SystemExit as exc:
            if exc.code not in (0, None):
                self.burn_finished.emit(False, f"手轮烧录失败：{exc}")
                return
        except Exception as exc:
            if self._is_missing_stub_error(exc):
                try:
                    import esptool

                    self._run_esptool(esptool, self._args_with_no_stub(self.args))
                    self.burn_finished.emit(
                        True,
                        f"手轮烧录完成：port={self.port}（已使用 --no-stub 模式）",
                    )
                    return
                except SystemExit as retry_exc:
                    if retry_exc.code in (0, None):
                        self.burn_finished.emit(
                            True,
                            f"手轮烧录完成：port={self.port}（已使用 --no-stub 模式）",
                        )
                        return
                    exc = retry_exc
                except Exception as retry_exc:
                    exc = retry_exc

            self.burn_finished.emit(False, f"手轮烧录失败：{exc}")
            return

        self.burn_finished.emit(True, f"手轮烧录完成：port={self.port}")

    def _run_esptool(self, esptool, args: list[str]):
        """调用 esptool.main 执行烧录参数。"""
        class _Output(io.TextIOBase):
            def __init__(self, emit):
                self.emit = emit

            def write(self, value):
                text = str(value)
                for line in text.splitlines():
                    line = line.strip()
                    if line:
                        self.emit(line)
                return len(text)

            def flush(self):
                return None

        output = _Output(self.burn_output.emit)
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            esptool.main(args)

    def _is_missing_stub_error(self, exc: Exception) -> bool:
        """判断异常是否为缺少 flasher stub。"""
        return "flasher stub data is missing" in str(exc).lower()

    def _args_with_no_stub(self, args: list[str]) -> list[str]:
        """在 write-flash 前插入 --no-stub 参数。"""
        if "--no-stub" in args:
            return args
        updated_args = list(args)
        try:
            write_flash_index = updated_args.index("write-flash")
        except ValueError:
            updated_args.append("--no-stub")
            return updated_args
        updated_args.insert(write_flash_index, "--no-stub")
        return updated_args


class AutoBurnPanel:
    """自动烧录页：按分区列出 hex/bin 并调用 J-Link / esptool。"""

    PARTITIONS = ("主控", "刀库", "第四轴", "虎钳", "副控", "主轴末端板", "手轮")
    PARTITION_DIRS = {
        "主控": "main_control",
        "刀库": "tool_magazine",
        "第四轴": "A_axis",
        "虎钳": "vise",
        "副控": "sub_control",
        "主轴末端板": "spindle_end_plate",
        "手轮": "handwheel",
    }
    PARTITION_DEVICES = {
        "主控": "STM32F407VE",
        "刀库": "STM32F103C8",
        "第四轴": "STM32F103C8",
        "虎钳": "STM32F103C8",
        "副控": "STM32F103RC",
        "主轴末端板": "STM32F103RC",
    }
    # 界面展示：芯片型号 + 烧录方式（与 J-Link 脚本 / esptool 一致）
    PARTITION_CHIP_UI: dict[str, tuple[str, str]] = {
        "主控": ("STM32F407VE", "J-Link · SWD"),
        "刀库": ("STM32F103C8", "J-Link · SWD"),
        "第四轴": ("STM32F103C8", "J-Link · SWD"),
        "虎钳": ("STM32F103C8", "J-Link · SWD"),
        "副控": ("STM32F103RC", "J-Link · SWD"),
        "主轴末端板": ("STM32F103RC", "J-Link · SWD"),
        "手轮": ("ESP32", "esptool · Type-C 串口"),
    }
    # 烧录加载地址：STM32 为 Flash 绝对地址，手轮为 esptool 偏移。
    # 主控 bootloader.h；刀库 / 末端 / 副控 / 虎钳 OTA_INFO.h；手轮 partitions.csv。
    # 第四轴与虎钳同一仓库，地址相同。
    PARTITION_AB_ADDR: dict[str, tuple[str, str, str]] = {
        "主控": ("0x08010000", "0x08040000", "A 192KB，B 128KB；Boot 0x08000000"),
        "刀库": ("0x08003800", "0x08009400", "各 23KB；Boot 0x08000000"),
        "第四轴": ("0x08003800", "0x08009800", "各 24KB；Boot 0x08000000"),
        "虎钳": ("0x08003800", "0x08009800", "各 24KB；Boot 0x08000000"),
        "副控": ("0x08008000", "0x08020000", "各 96KB；Boot 0x08000000"),
        "主轴末端板": ("0x08008000", "0x08020000", "各 96KB；Boot 0x08000000"),
        "手轮": ("0x20000", "0x200000", "ota_0 / ota_1 各 1920KB"),
    }

    def __init__(self, host) -> None:
        """保存宿主并定位应用根目录下的 hex 固件。"""
        self.host = host
        self.project_root = _app_root()
        # 固件目录：相对应用根的 hex/（界面只显示相对路径）
        self.bin_root = _hex_root(self.project_root)
        self.file_comboboxes: dict[str, QComboBox] = {}
        self.handwheel_port_combobox: QComboBox | None = None
        self.handwheel_burn_btn = None
        self.handwheel_burn_thread: HandwheelBurnThread | None = None

    def build(self, parent: QWidget) -> QWidget:
        """构建「烧录」操作页（芯片一览已挪到主窗口顶层「芯片类型」）。"""
        return self._build_burn_page(parent)

    def build_chip_type_page(self, parent: QWidget | None = None) -> QWidget:
        """各模组芯片型号与烧录方式一览；型号可复制。

        矮窗口不压缩卡片，放不下就滚动，避免地址行叠到输入框上。
        """
        page = QWidget(parent)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        scroll.setMinimumHeight(0)

        inner = QWidget()
        layout_v = QVBoxLayout(inner)
        layout_v.setContentsMargins(2, 2, 2, 2)
        layout_v.setSpacing(6)

        tip = QLabel(
            "各模组芯片型号、烧录方式，以及源码里的 A/B 分区加载地址。"
            "地址可点选后 Ctrl+C，或点「复制」。J-Link 烧 App 时用对应分区起始地址。"
            "实际烧录请到「生产测试 → 自动烧录」。"
        )
        tip.setWordWrap(True)
        tip.setObjectName("hintMuted")
        layout_v.addWidget(tip)

        grid = QGridLayout()
        for index, partition in enumerate(self.PARTITIONS):
            chip, tool = self.PARTITION_CHIP_UI[partition]
            groupbox = QGroupBox(partition)
            groupbox.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
            )
            group_layout = QVBoxLayout(groupbox)
            group_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

            chip_row = QHBoxLayout()
            chip_row.addWidget(QLabel("芯片："))
            chip_edit = QLineEdit(chip)
            chip_edit.setReadOnly(True)
            chip_edit.setCursorPosition(0)
            chip_edit.setToolTip("选中后 Ctrl+C 复制")
            chip_row.addWidget(chip_edit, 1)
            copy_btn = QPushButton(groupbox, text="复制", compact=True)
            copy_btn.setMaximumWidth(48)
            copy_btn.setToolTip(f"复制 {chip}")
            copy_btn.clicked.connect(
                lambda _checked=False, text=chip: self._copy_chip_text(text)
            )
            chip_row.addWidget(copy_btn)
            group_layout.addLayout(chip_row)

            tool_lbl = QLabel(f"方式：{tool}")
            tool_lbl.setObjectName("hintMuted")
            tool_lbl.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            group_layout.addWidget(tool_lbl)

            addr_a, addr_b, addr_note = self.PARTITION_AB_ADDR[partition]
            group_layout.addLayout(
                self._addr_row(groupbox, "A区", addr_a)
            )
            group_layout.addLayout(
                self._addr_row(groupbox, "B区", addr_b)
            )
            note = QLabel(addr_note)
            note.setObjectName("hintMuted")
            note.setWordWrap(True)
            group_layout.addWidget(note)
            grid.addWidget(groupbox, index // 2, index % 2)

        layout_v.addLayout(grid)
        layout_v.addStretch()
        layout_v.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return page

    def _addr_row(self, parent: QWidget, title: str, addr: str) -> QHBoxLayout:
        """分区起始地址一行：只读文本加复制。"""
        row = QHBoxLayout()
        row.addWidget(QLabel(f"{title}："))
        edit = QLineEdit(addr)
        edit.setReadOnly(True)
        edit.setCursorPosition(0)
        edit.setToolTip("烧录加载地址，选中后 Ctrl+C 复制")
        row.addWidget(edit, 1)
        copy_btn = QPushButton(parent, text="复制", compact=True)
        copy_btn.setMaximumWidth(48)
        copy_btn.setToolTip(f"复制 {addr}")
        copy_btn.clicked.connect(
            lambda _checked=False, text=addr: self._copy_chip_text(text)
        )
        row.addWidget(copy_btn)
        return row

    @staticmethod
    def _copy_chip_text(text: str) -> None:
        """把芯片型号写入系统剪贴板。"""
        QGuiApplication.clipboard().setText(text)

    def _build_burn_page(self, parent: QWidget) -> QWidget:
        """创建各分区固件选择与烧录操作页。"""
        root = QWidget(parent)
        layout_v = QVBoxLayout(root)

        tip1 = QLabel(
            "1. 如电脑上没有安装 J-Link，请先安装驱动；"
            "下拉框仅提示文件，点击烧录会先烧 bootloader 再烧 app。\n"
            f"固件目录：{_relative_display(self.bin_root, self.project_root)}"
        )
        tip1.setWordWrap(True)
        tip1.setObjectName("statusDanger")
        layout_v.addWidget(tip1)

        tip2 = QLabel(
            "2. 手轮为 ESP32，烧录无需 J-Link，使用 Type-C 连接电脑与手轮即可。"
        )
        tip2.setWordWrap(True)
        tip2.setObjectName("statusWarn")
        layout_v.addWidget(tip2)

        partitions_layout = QGridLayout()
        for index, partition in enumerate(self.PARTITIONS):
            groupbox = QGroupBox(partition)
            group_outer = QVBoxLayout(groupbox)

            group_layout = QHBoxLayout()
            burn_btn = QPushButton(groupbox, text="烧录", primary=True)

            if partition == "手轮":
                file_combobox = QComboBox()
                self._load_partition_files(partition, file_combobox)
                self.file_comboboxes[partition] = file_combobox
                port_combobox = QComboBox()
                refresh_port_btn = QPushButton(
                    groupbox, text="刷新串口", command=self.refresh_handwheel_ports
                )
                self.handwheel_port_combobox = port_combobox
                self.handwheel_burn_btn = burn_btn
                self._load_handwheel_ports(port_combobox)
                group_layout.addWidget(QLabel("文件："))
                group_layout.addWidget(file_combobox, 1)
                group_layout.addWidget(QLabel("串口："))
                group_layout.addWidget(port_combobox, 1)
                group_layout.addWidget(refresh_port_btn)
            else:
                file_combobox = QComboBox()
                self._load_partition_files(partition, file_combobox)
                self.file_comboboxes[partition] = file_combobox
                group_layout.addWidget(QLabel("文件："))
                group_layout.addWidget(file_combobox, 1)

            burn_btn.clicked.connect(
                lambda checked=False, name=partition: self._on_burn_clicked(name)
            )
            group_layout.addWidget(burn_btn)
            group_outer.addLayout(group_layout)
            partitions_layout.addWidget(groupbox, index // 2, index % 2)

        layout_v.addLayout(partitions_layout)
        layout_v.addStretch()
        return root

    def _append(self, message: str) -> None:
        """把烧录日志追加到生产测试结果区。"""
        self.host._append_log(message)

    def _load_partition_files(self, partition: str, file_combobox: QComboBox):
        """把分区目录下的固件文件填入下拉框。"""
        partition_dir = self._partition_dir(partition)
        if not partition_dir.is_dir():
            file_combobox.addItem("未找到文件")
            file_combobox.setEnabled(False)
            return

        file_names = sorted(
            path.name for path in partition_dir.iterdir() if path.is_file()
        )
        if not file_names:
            file_combobox.addItem("未找到文件")
            file_combobox.setEnabled(False)
            return

        file_combobox.addItems(file_names)
        file_combobox.setCurrentIndex(0)

    def _load_handwheel_ports(self, port_combobox: QComboBox):
        """扫描本机串口并填入手轮端口下拉框。"""
        port_combobox.clear()
        port_combobox.setEnabled(True)
        ports = [port.portName() for port in QSerialPortInfo.availablePorts()]
        if not ports:
            port_combobox.addItem("未找到串口")
            port_combobox.setEnabled(False)
            return
        port_combobox.addItems(ports)
        port_combobox.setCurrentIndex(0)

    def refresh_handwheel_ports(self):
        """刷新手轮烧录串口列表。"""
        if self.handwheel_port_combobox is not None:
            self._load_handwheel_ports(self.handwheel_port_combobox)

    def _on_burn_clicked(self, partition: str):
        """按分区分发到手轮或 J-Link 烧录。"""
        if partition == "手轮":
            self._burn_handwheel()
            return
        file_combobox = self.file_comboboxes.get(partition)
        if file_combobox is None or not file_combobox.isEnabled():
            QMessageBox.warning(self.host.parent, "提示", f"未找到{partition}可烧录文件")
            return
        self._burn_partition(partition, file_combobox.currentText())

    def _burn_partition(self, partition: str, file_name: str):
        """用 J-Link 先烧 bootloader 再烧 app。"""
        partition_dir = self._partition_dir(partition)
        selected_path = partition_dir / file_name
        if not selected_path.is_file():
            QMessageBox.warning(
                self.host.parent, "提示", f"未找到{partition}烧录文件：{selected_path}"
            )
            return

        bootloader_path = self._find_bootloader_file(partition_dir)
        if bootloader_path is None:
            QMessageBox.warning(
                self.host.parent,
                "提示",
                "未找到"
                f"{partition} bootloader 文件，请放到目录："
                f"{_relative_display(partition_dir, self.project_root)}",
            )
            return

        app_path = self._find_app_file(partition_dir, selected_path)
        if app_path is None:
            QMessageBox.warning(
                self.host.parent,
                "提示",
                "未找到"
                f"{partition} app 文件，请放到目录："
                f"{_relative_display(partition_dir, self.project_root)}",
            )
            return

        jlink_exe = self._find_jlink_exe()
        if not jlink_exe.is_file():
            QMessageBox.warning(self.host.parent, "提示", f"未找到 JLink.exe：{jlink_exe}")
            return

        script_path = (
            self.project_root / f"jlink_{self.PARTITION_DIRS[partition]}_burn.txt"
        )
        script_content = "\n".join(
            (
                "si SWD",
                "speed 4000",
                f"device {self.PARTITION_DEVICES[partition]}",
                "connect",
                "r",
                "h",
                "erase",
                f"loadfile {bootloader_path}",
                "verify",
                f"loadfile {app_path}",
                "verify",
                "r",
                "g",
                "q",
                "",
            )
        )
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(script_content, encoding="utf-8")

        command = [str(jlink_exe), "-CommanderScript", str(script_path)]
        creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        try:
            subprocess.Popen(
                command,
                cwd=str(script_path.parent),
                creationflags=creationflags,
            )
        except Exception as exc:
            QMessageBox.warning(self.host.parent, "提示", f"启动 JLink 烧录失败：{exc}")
            return

        self._append(
            f"已启动{partition}烧录：bootloader={bootloader_path}，"
            f"app={app_path}，脚本：{script_path}"
        )

    def _burn_handwheel(self):
        """后台启动手轮 esptool 烧录。"""
        if (
            self.handwheel_port_combobox is None
            or not self.handwheel_port_combobox.isEnabled()
        ):
            QMessageBox.warning(self.host.parent, "提示", "未找到手轮烧录串口")
            return

        firmware_paths = self._find_handwheel_firmware_files()
        missing_files = [
            name for name, path in firmware_paths.items() if not path.is_file()
        ]
        if missing_files:
            QMessageBox.warning(
                self.host.parent,
                "提示",
                "未找到手轮烧录文件："
                + "、".join(missing_files)
                + "\n请放到目录："
                + _relative_display(self._partition_dir("手轮"), self.project_root),
            )
            return

        port = self.handwheel_port_combobox.currentText()
        args = [
            "--chip",
            "esp32",
            "--port",
            port,
            "--baud",
            "921600",
            "write-flash",
            "0x1000",
            str(firmware_paths["bootloader"]),
            "0x8000",
            str(firmware_paths["partition"]),
            "0xe000",
            str(firmware_paths["boot_app0"]),
            "0x10000",
            str(firmware_paths["app"]),
        ]

        if self.handwheel_burn_thread is not None and self.handwheel_burn_thread.isRunning():
            QMessageBox.warning(self.host.parent, "提示", "手轮正在烧录中")
            return

        if self.handwheel_burn_btn is not None:
            self.handwheel_burn_btn.setEnabled(False)

        self._append(f"开始手轮烧录：port={port}")
        self.handwheel_burn_thread = HandwheelBurnThread(args, port, self.host.parent)
        self.handwheel_burn_thread.burn_output.connect(self._append)
        self.handwheel_burn_thread.burn_finished.connect(self._on_handwheel_burn_finished)
        self.handwheel_burn_thread.finished.connect(
            lambda: setattr(self, "handwheel_burn_thread", None)
        )
        self.handwheel_burn_thread.start()

    def _on_handwheel_burn_finished(self, success: bool, message: str):
        """手轮烧录结束时恢复按钮并提示结果。"""
        if self.handwheel_burn_btn is not None:
            self.handwheel_burn_btn.setEnabled(True)
        if success:
            self._append(message)
        else:
            QMessageBox.warning(self.host.parent, "提示", message)

    def _find_handwheel_firmware_files(self) -> dict[str, Path]:
        """定位手轮 bootloader/分区表/app 等 bin。"""
        directory = self._partition_dir("手轮")
        return {
            "bootloader": self._find_named_bin_file(directory, "bootloader"),
            "partition": self._find_named_bin_file(directory, "partition"),
            "boot_app0": self._find_named_bin_file(directory, "boot-app0"),
            "app": self._find_handwheel_app_bin_file(directory),
        }

    def _find_handwheel_app_bin_file(self, directory: Path) -> Path:
        """在目录中查找手轮 app.bin。"""
        if not directory.is_dir():
            return directory / "app.bin"
        candidates = [
            path
            for path in directory.iterdir()
            if path.is_file()
            and path.suffix.lower() == ".bin"
            and "app" in self._normalized_stem(path)
            and "bootapp0" not in self._normalized_stem(path)
        ]
        if candidates:
            return sorted(candidates, key=lambda path: path.name.lower())[0]
        return directory / "app.bin"

    def _find_named_bin_file(self, directory: Path, keyword: str) -> Path:
        """按关键字在目录中查找对应 bin。"""
        if not directory.is_dir():
            return directory / f"{keyword}.bin"
        normalized_keyword = keyword.replace("-", "").replace("_", "").lower()
        candidates = [
            path
            for path in directory.iterdir()
            if path.is_file()
            and path.suffix.lower() == ".bin"
            and normalized_keyword in self._normalized_stem(path)
        ]
        if candidates:
            return sorted(candidates, key=lambda path: path.name.lower())[0]
        return directory / f"{keyword}.bin"

    def _find_jlink_exe(self) -> Path:
        """查找本机已安装的 JLink.exe。"""
        jlink_name = self._find_jlink_software_name()
        if not jlink_name:
            return Path("JLink.exe")
        install_path = find_software_install_path(jlink_name)
        if install_path == "未找到":
            return Path("JLink.exe")
        return Path(install_path) / "JLink.exe"

    def _find_jlink_software_name(self) -> str:
        """从已装软件列表中匹配 J-Link 名称。"""
        for name in list_installed_software():
            if "j-link" in name.lower() or "jlink" in name.lower():
                return name
        return ""

    def _find_bootloader_file(self, directory: Path) -> Path | None:
        """在分区目录中查找 bootloader hex。"""
        if not directory.is_dir():
            return None
        candidates = [
            path
            for path in directory.iterdir()
            if path.is_file()
            and path.suffix.lower() == ".hex"
            and path.stem.lower().replace(" ", "").replace("_", "").replace("-", "")
            == "bootloader"
        ]
        if candidates:
            return sorted(candidates, key=lambda path: path.name.lower())[0]
        candidates = [
            path
            for path in directory.iterdir()
            if path.is_file()
            and path.suffix.lower() == ".hex"
            and "bootloader" in path.name.lower().replace(" ", "")
        ]
        return (
            sorted(candidates, key=lambda path: path.name.lower())[0]
            if candidates
            else None
        )

    def _find_app_file(self, directory: Path, selected_path: Path) -> Path | None:
        """在分区目录中查找 app hex。"""
        if (
            selected_path.is_file()
            and selected_path.suffix.lower() == ".hex"
            and not self._is_bootloader_file(selected_path)
        ):
            return selected_path
        candidates = [
            path
            for path in directory.iterdir()
            if path.is_file()
            and path.suffix.lower() == ".hex"
            and self._normalized_stem(path) == "app"
        ]
        if candidates:
            return sorted(candidates, key=lambda path: path.name.lower())[0]
        candidates = [
            path
            for path in directory.iterdir()
            if path.is_file()
            and path.suffix.lower() == ".hex"
            and "app" in self._normalized_stem(path)
        ]
        if candidates:
            return sorted(candidates, key=lambda path: path.name.lower())[0]
        candidates = [
            path
            for path in directory.iterdir()
            if path.is_file()
            and path.suffix.lower() == ".hex"
            and not self._is_bootloader_file(path)
        ]
        return (
            sorted(candidates, key=lambda path: path.name.lower())[0]
            if candidates
            else None
        )

    def _is_bootloader_file(self, path: Path) -> bool:
        """判断文件名是否为 bootloader。"""
        return "bootloader" in self._normalized_stem(path)

    def _normalized_stem(self, path: Path) -> str:
        """规范化文件主名以便匹配。"""
        return path.stem.lower().replace(" ", "").replace("_", "").replace("-", "")

    def _partition_dir(self, partition: str) -> Path:
        """返回分区对应的 hex 子目录。"""
        return self.bin_root / self.PARTITION_DIRS.get(partition, partition)
