"""生产测试 → 自动烧录：用本机 J-Link / esptool 把 ``hex/`` 下固件烧到各模组。

由 ``ProductionTestModule`` 挂「自动烧录」子页（仅烧录操作）。
「芯片类型」一览挂在主窗口顶层页，见 ``build_chip_type_page``。
固件放 ``hex/<分区>/``（不入库）。

- 主控及多数 MCU：``JLinkBurnThread`` 后台跑 J-Link，过程输出写到产测日志
- 手轮：``HandwheelBurnThread`` 后台跑 esptool；缺 flasher stub 时自动加 ``--no-stub``

烧录走 USB/调试器，不走主控串口协议。烧录中勿拔 J-Link 或关页。
依赖本机已装 SEGGER J-Link 或 Python esptool。
"""

from __future__ import annotations

import contextlib
import ctypes
import io
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes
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

from utils.win_software import find_software_install_path, list_installed_software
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


def _format_size(num_bytes: int) -> str:
    """把字节数写成便于阅读的大小。"""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


def _firmware_brief(path: Path) -> str:
    """固件路径加文件大小，读不到大小时只返回路径。"""
    try:
        size = path.stat().st_size
    except OSError:
        return str(path)
    return f"{path}（{_format_size(size)}）"


def _decode_console_bytes(data: bytes) -> str:
    """解码 J-Link 控制台字节；优先 UTF-8，失败再试本机代码页。"""
    for encoding in ("utf-8", "gbk", "mbcs"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _split_console_chunk(buffer: bytearray, chunk: bytes) -> list[str]:
    """把新增字节并入缓冲，按 \\r / \\n 拆出完整行。"""
    buffer.extend(chunk)
    lines: list[str] = []
    while True:
        n_pos = buffer.find(b"\n")
        r_pos = buffer.find(b"\r")
        if n_pos < 0 and r_pos < 0:
            break
        if n_pos < 0:
            cut = r_pos
        elif r_pos < 0:
            cut = n_pos
        else:
            cut = min(n_pos, r_pos)
        raw = bytes(buffer[:cut])
        del buffer[: cut + 1]
        if buffer.startswith(b"\n") and cut == r_pos:
            del buffer[:1]
        text = _decode_console_bytes(raw).strip()
        if text:
            lines.append(text)
    return lines


_JLINK_FAIL_MARKERS = (
    "could not connect",
    "cannot connect to j-link",
    "failed to open",
    "error occurred",
    "****** error",
)


def _jlink_output_failed(lines: list[str]) -> bool:
    """根据 J-Link 输出判断是否烧录失败。"""
    blob = "\n".join(lines).lower()
    return any(marker in blob for marker in _JLINK_FAIL_MARKERS)


def _handle_value(handle) -> int:
    """把 ctypes HANDLE 或整型句柄统一成整数，空句柄为 0。"""
    if handle is None:
        return 0
    if isinstance(handle, int):
        return handle
    value = getattr(handle, "value", handle)
    return int(value or 0)


_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\].*?(?:\x07|\x1b\\)|\x1b.")


def _strip_ansi(text: str) -> str:
    """去掉伪终端输出里的 VT 控制序列。"""
    return _ANSI_RE.sub("", text)


class _ConsoleLineAssembler:
    """把控制台碎片拼成完整行。"""

    def __init__(self) -> None:
        """初始化行缓冲。"""
        self._buf = ""

    def feed(self, text: str) -> list[str]:
        """吃进一段文本，返回已经完整的行。"""
        self._buf += _strip_ansi(text).replace("\r\n", "\n").replace("\r", "\n")
        lines: list[str] = []
        while True:
            pos = self._buf.find("\n")
            if pos < 0:
                break
            line = self._buf[:pos].strip()
            self._buf = self._buf[pos + 1 :]
            if line:
                lines.append(line)
        return lines

    def flush(self) -> list[str]:
        """冲出末尾没有换行的残留文本。"""
        line = self._buf.strip()
        self._buf = ""
        return [line] if line else []


def _iter_pipe_command(command: list[str], cwd: str):
    """普通管道启动进程；输出可能被缓冲到进程结束才出现。"""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        command,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
    )
    assert proc.stdout is not None
    assembler = _ConsoleLineAssembler()
    buffer = bytearray()
    try:
        while True:
            chunk = proc.stdout.read(256)
            if not chunk:
                break
            for line in _split_console_chunk(buffer, chunk):
                yield line
        leftover = _decode_console_bytes(bytes(buffer))
        for line in assembler.feed(leftover):
            yield line
        for line in assembler.flush():
            yield line
        code = proc.wait()
    except Exception:
        proc.kill()
        raise
    yield code


def _iter_conpty_command(command: list[str], cwd: str):
    """用 Windows 伪终端跑控制台程序，避免 J-Link 把输出整段缓冲。"""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    hpcon_type = wintypes.HANDLE
    proc_thread_attribute_pseudoconsole = 0x00020016
    extended_startupinfo_present = 0x00080000
    startf_usestdhandles = 0x00000100

    class COORD(ctypes.Structure):
        """伪终端字符宽高。"""

        _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]

    class STARTUPINFOW(ctypes.Structure):
        """CreateProcess 启动信息。"""

        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.POINTER(wintypes.BYTE)),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class STARTUPINFOEXW(ctypes.Structure):
        """带属性列表的启动信息。"""

        _fields_ = [
            ("StartupInfo", STARTUPINFOW),
            ("lpAttributeList", ctypes.c_void_p),
        ]

    class PROCESS_INFORMATION(ctypes.Structure):
        """CreateProcess 返回的进程句柄。"""

        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    kernel32.CreatePipe.argtypes = [
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.POINTER(wintypes.HANDLE),
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.CreatePipe.restype = wintypes.BOOL
    kernel32.CreatePseudoConsole.argtypes = [
        COORD,
        wintypes.HANDLE,
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(hpcon_type),
    ]
    kernel32.CreatePseudoConsole.restype = ctypes.HRESULT
    kernel32.ClosePseudoConsole.argtypes = [hpcon_type]
    kernel32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    kernel32.UpdateProcThreadAttribute.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL
    kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    kernel32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(STARTUPINFOEXW),
        ctypes.POINTER(PROCESS_INFORMATION),
    ]
    kernel32.CreateProcessW.restype = wintypes.BOOL
    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel32.ReadFile.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    in_r = wintypes.HANDLE()
    in_w = wintypes.HANDLE()
    out_r = wintypes.HANDLE()
    out_w = wintypes.HANDLE()
    hpc = hpcon_type()
    attr = None
    pi = PROCESS_INFORMATION()
    started = False
    try:
        if not kernel32.CreatePipe(ctypes.byref(in_r), ctypes.byref(in_w), None, 0):
            raise OSError(ctypes.get_last_error(), "CreatePipe(in) failed")
        if not kernel32.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), None, 0):
            raise OSError(ctypes.get_last_error(), "CreatePipe(out) failed")
        hr = kernel32.CreatePseudoConsole(
            COORD(200, 50), in_r, out_w, 0, ctypes.byref(hpc)
        )
        if hr:
            raise OSError(hr, "CreatePseudoConsole failed")

        need = ctypes.c_size_t(0)
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(need))
        attr = ctypes.create_string_buffer(need.value)
        if not kernel32.InitializeProcThreadAttributeList(
            attr, 1, 0, ctypes.byref(need)
        ):
            raise OSError(ctypes.get_last_error(), "InitializeProcThreadAttributeList failed")
        if not kernel32.UpdateProcThreadAttribute(
            attr,
            0,
            proc_thread_attribute_pseudoconsole,
            hpc,
            ctypes.sizeof(hpc),
            None,
            None,
        ):
            raise OSError(ctypes.get_last_error(), "UpdateProcThreadAttribute failed")

        startup = STARTUPINFOEXW()
        startup.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        startup.StartupInfo.dwFlags = startf_usestdhandles
        startup.lpAttributeList = ctypes.cast(attr, ctypes.c_void_p)
        cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
        cwd_w = ctypes.c_wchar_p(cwd) if cwd else None
        if not kernel32.CreateProcessW(
            None,
            cmdline,
            None,
            None,
            False,
            extended_startupinfo_present,
            None,
            cwd_w,
            ctypes.byref(startup),
            ctypes.byref(pi),
        ):
            raise OSError(ctypes.get_last_error(), "CreateProcessW failed")
        started = True
        kernel32.CloseHandle(in_r)
        kernel32.CloseHandle(out_w)
        in_r = wintypes.HANDLE()
        out_w = wintypes.HANDLE()

        chunks: list[bytes] = []
        reader_error: list[BaseException] = []

        def _reader() -> None:
            """阻塞读取伪终端输出。"""
            try:
                while True:
                    buf = ctypes.create_string_buffer(4096)
                    read = wintypes.DWORD(0)
                    ok = kernel32.ReadFile(out_r, buf, 4096, ctypes.byref(read), None)
                    if not ok or read.value == 0:
                        break
                    chunks.append(buf.raw[: read.value])
            except BaseException as exc:  # noqa: BLE001
                reader_error.append(exc)

        reader = threading.Thread(target=_reader, daemon=True)
        reader.start()
        assembler = _ConsoleLineAssembler()
        seen = 0

        def _drain_chunks() -> list[str]:
            """把读线程已收到的碎片拼成完整行。"""
            nonlocal seen
            lines: list[str] = []
            while seen < len(chunks):
                text = _decode_console_bytes(chunks[seen])
                seen += 1
                lines.extend(assembler.feed(text))
            return lines

        while True:
            for line in _drain_chunks():
                yield line
            wait = kernel32.WaitForSingleObject(pi.hProcess, 50)
            if wait == 0:
                break
        # 先关伪终端，读线程才能看到管道结束并退出。
        if _handle_value(hpc):
            kernel32.ClosePseudoConsole(hpc)
            hpc = hpcon_type()
        reader.join(timeout=2)
        for line in _drain_chunks():
            yield line
        for line in assembler.flush():
            yield line
        if reader_error:
            raise reader_error[0]
        code = wintypes.DWORD(0)
        kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        yield int(code.value)
    except Exception:
        if started and _handle_value(pi.hProcess):
            kernel32.TerminateProcess(pi.hProcess, 1)
        raise
    finally:
        if _handle_value(hpc):
            kernel32.ClosePseudoConsole(hpc)
        if attr is not None:
            kernel32.DeleteProcThreadAttributeList(attr)
        for handle in (in_r, in_w, out_r, out_w, pi.hProcess, pi.hThread):
            value = _handle_value(handle)
            if value:
                kernel32.CloseHandle(value)


def _iter_console_command(command: list[str], cwd: str):
    """优先用伪终端实时抓输出；失败时退回普通管道。"""
    if sys.platform == "win32" and hasattr(ctypes.WinDLL("kernel32"), "CreatePseudoConsole"):
        produced = False
        try:
            for item in _iter_conpty_command(command, cwd):
                produced = True
                yield item
            return
        except OSError:
            if produced:
                raise
    yield from _iter_pipe_command(command, cwd)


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


class JLinkBurnThread(QThread):
    """后台线程：调用 J-Link Commander，并把过程输出逐行发回界面。"""

    burn_finished = Signal(bool, str)
    burn_output = Signal(str)

    def __init__(
        self,
        command: list[str],
        cwd: str,
        partition: str,
        parent=None,
    ):
        """保存 J-Link 命令、工作目录和分区名。"""
        super().__init__(parent)
        self.command = command
        self.cwd = cwd
        self.partition = partition

    def run(self):
        """执行 J-Link，实时转发输出，结束后发成功或失败。"""
        started = time.monotonic()
        collected: list[str] = []
        self.burn_output.emit(f"启动命令：{subprocess.list2cmdline(self.command)}")
        code = 1
        try:
            for item in _iter_console_command(self.command, self.cwd):
                if isinstance(item, int):
                    code = item
                    break
                collected.append(item)
                self.burn_output.emit(item)
        except Exception as exc:
            self.burn_finished.emit(False, f"{self.partition}烧录失败：{exc}")
            return

        elapsed = time.monotonic() - started
        failed = code != 0 or _jlink_output_failed(collected)
        if failed:
            self.burn_finished.emit(
                False,
                f"{self.partition}烧录失败：退出码 {code}，耗时 {elapsed:.1f}s",
            )
            return
        self.burn_finished.emit(
            True,
            f"{self.partition}烧录完成：退出码 {code}，耗时 {elapsed:.1f}s",
        )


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
        self.burn_buttons: dict[str, QPushButton] = {}
        self.handwheel_port_combobox: QComboBox | None = None
        self.handwheel_burn_btn = None
        self.handwheel_burn_thread: HandwheelBurnThread | None = None
        self.jlink_burn_thread: JLinkBurnThread | None = None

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
            self.burn_buttons[partition] = burn_btn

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
            self._fail_burn(f"未找到{partition}可烧录文件")
            return
        self._burn_partition(partition, file_combobox.currentText())

    def _fail_burn(self, message: str) -> None:
        """把烧录失败原因写入日志并弹窗。"""
        self._append(message)
        QMessageBox.warning(self.host.parent, "提示", message)

    def _set_mcu_burn_enabled(self, enabled: bool) -> None:
        """烧录进行中禁用各 MCU 烧录按钮，避免重复启动 J-Link。"""
        for name, button in self.burn_buttons.items():
            if name == "手轮":
                continue
            button.setEnabled(enabled)

    def _burn_partition(self, partition: str, file_name: str):
        """用 J-Link 先烧 bootloader 再烧 app，过程输出写到产测日志。"""
        if self.jlink_burn_thread is not None and self.jlink_burn_thread.isRunning():
            self._fail_burn("J-Link 正在烧录中，请等待当前任务结束")
            return

        partition_dir = self._partition_dir(partition)
        selected_path = partition_dir / file_name
        self._append(f"======== 开始{partition}烧录 ========")
        self._append(f"下拉选择：{file_name}")
        self._append(f"固件目录：{partition_dir}")
        if not selected_path.is_file():
            self._fail_burn(f"未找到{partition}烧录文件：{selected_path}")
            return

        bootloader_path = self._find_bootloader_file(partition_dir)
        if bootloader_path is None:
            self._fail_burn(
                "未找到"
                f"{partition} bootloader 文件，请放到目录："
                f"{_relative_display(partition_dir, self.project_root)}"
            )
            return

        app_path = self._find_app_file(partition_dir, selected_path)
        if app_path is None:
            self._fail_burn(
                "未找到"
                f"{partition} app 文件，请放到目录："
                f"{_relative_display(partition_dir, self.project_root)}"
            )
            return

        jlink_exe = self._find_jlink_exe()
        if not jlink_exe.is_file():
            self._fail_burn(f"未找到 JLink.exe：{jlink_exe}")
            return

        device = self.PARTITION_DEVICES[partition]
        addr_a, addr_b, addr_note = self.PARTITION_AB_ADDR[partition]
        script_lines = (
            "si SWD",
            "speed 4000",
            f"device {device}",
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
        )
        script_path = (
            self.project_root / f"jlink_{self.PARTITION_DIRS[partition]}_burn.txt"
        )
        script_content = "\n".join((*script_lines, ""))
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(script_content, encoding="utf-8")

        self._append(f"芯片：{device}，接口：SWD，速度：4000 kHz")
        self._append(f"J-Link：{jlink_exe}")
        self._append(f"Bootloader：{_firmware_brief(bootloader_path)}")
        self._append(f"App：{_firmware_brief(app_path)}")
        self._append(f"分区地址：A {addr_a}，B {addr_b}（{addr_note}）")
        self._append(f"烧录脚本：{script_path}")
        self._append("脚本步骤：")
        for index, line in enumerate(script_lines, start=1):
            self._append(f"  {index}. {line}")

        command = [
            str(jlink_exe),
            "-CommanderScript",
            str(script_path),
            "-ExitOnError",
            "1",
            "-NoGui",
            "1",
        ]
        self._set_mcu_burn_enabled(False)
        self.jlink_burn_thread = JLinkBurnThread(
            command, str(script_path.parent), partition, self.host.parent
        )
        self.jlink_burn_thread.burn_output.connect(self._append)
        self.jlink_burn_thread.burn_finished.connect(self._on_jlink_burn_finished)
        self.jlink_burn_thread.finished.connect(
            lambda: setattr(self, "jlink_burn_thread", None)
        )
        self.jlink_burn_thread.start()

    def _on_jlink_burn_finished(self, success: bool, message: str):
        """J-Link 烧录结束时恢复按钮，并把结果写入日志。"""
        self._set_mcu_burn_enabled(True)
        self._append(message)
        self._append("======== 烧录结束 ========")
        if not success:
            QMessageBox.warning(self.host.parent, "提示", message)

    def _burn_handwheel(self):
        """后台启动手轮 esptool 烧录。"""
        if (
            self.handwheel_port_combobox is None
            or not self.handwheel_port_combobox.isEnabled()
        ):
            self._fail_burn("未找到手轮烧录串口")
            return

        firmware_paths = self._find_handwheel_firmware_files()
        missing_files = [
            name for name, path in firmware_paths.items() if not path.is_file()
        ]
        if missing_files:
            self._fail_burn(
                "未找到手轮烧录文件："
                + "、".join(missing_files)
                + "\n请放到目录："
                + _relative_display(self._partition_dir("手轮"), self.project_root)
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
            self._fail_burn("手轮正在烧录中")
            return

        if self.handwheel_burn_btn is not None:
            self.handwheel_burn_btn.setEnabled(False)

        self._append("======== 开始手轮烧录 ========")
        self._append(f"串口：{port}，波特率：921600，芯片：ESP32")
        self._append(f"Bootloader：{_firmware_brief(firmware_paths['bootloader'])} @ 0x1000")
        self._append(f"分区表：{_firmware_brief(firmware_paths['partition'])} @ 0x8000")
        self._append(f"boot_app0：{_firmware_brief(firmware_paths['boot_app0'])} @ 0xe000")
        self._append(f"App：{_firmware_brief(firmware_paths['app'])} @ 0x10000")
        self._append("esptool 参数：" + " ".join(args))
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
        self._append(message)
        self._append("======== 手轮烧录结束 ========")
        if not success:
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
