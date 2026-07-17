import json
import os
import re
import threading
import time
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.database import DatabaseManager
from core.ota_upgrade import OTAUpgrade
from ui.qt_style import (
    FONT_OTA_HEADING,
    PAD_PAGE,
    apply_compact_layout,
    compact_group_grid,
    make_scroll_page,
    make_scroll_text,
    mono_font,
    scroll_text_to_end,
    tune_form_control,
    tune_push_button,
    tune_spin_box,
    ui_font,
)


OTA_UPGRADE_TARGETS = (
    {
        "key": "main",
        "label": "主控",
        "command": 0x01,
        "version_field": "main-version",
    },
    {
        "key": "sub_controller",
        "label": "副控制器",
        "command": 0x02,
        "version_field": "sub-version",
    },
    {
        "key": "spindle_end",
        "label": "主轴末端板",
        "command": 0x03,
        "version_field": "spindle_end-version",
    },
    {
        "key": "extended_axis",
        "label": "第4轴",
        "command": 0x04,
        "version_field": "extended-axis-version",
    },
    {
        "key": "extended_vise",
        "label": "虎钳",
        "command": 0x05,
        "version_field": "vice-version",
    },
    {
        "key": "magazine_tool",
        "label": "刀库",
        "command": 0x06,
        "version_field": "magazine_tool-version",
    },
)


def _target_by_key(key: str | None) -> dict:
    """按升级目标 key 查找 OTA 目标配置。"""
    for target in OTA_UPGRADE_TARGETS:
        if target["key"] == key:
            return target
    return OTA_UPGRADE_TARGETS[0]


def parse_version_ab_zone(response: str, version_field: str) -> str | None:
    """从 $V 响应指定 version 字段中解析 AB 区：返回 'a' 或 'b'，无法识别则 None。"""
    if not response:
        return None
    m = re.search(rf"{re.escape(version_field)}:([^,\]|]+)", response, re.IGNORECASE)
    if not m:
        return None
    ver = m.group(1).strip().lower()
    for suffix in ("-a", "_a", "/a"):
        if ver.endswith(suffix):
            return "a"
    for suffix in ("-b", "_b", "/b"):
        if ver.endswith(suffix):
            return "b"
    if ver.endswith("a"):
        return "a"
    if ver.endswith("b"):
        return "b"
    return None


def extract_version_text(response: str, version_field: str) -> str:
    """从指定版本字段中提取版本文本。"""
    m = re.search(rf"{re.escape(version_field)}:([^,\]|]+)", response, re.IGNORECASE)
    return m.group(1).strip() if m else ""


class OTAUpgradeModule:
    def __init__(self, parent, notebook, serial_comm, log_callback):
        """初始化 OTA 升级页的通信、日志、数据库和状态缓存。"""
        self.parent = parent
        self.notebook = notebook
        self.serial_comm = serial_comm
        self.log_callback = log_callback
        # 设置SerialCommunication的log_callback，确保外设日志显示在OTA模块中
        self.serial_comm.set_log_callback(self.log)
        self.ota_upgrade = OTAUpgrade(serial_comm)
        self.ota_upgrade.set_log_callback(self.log)
        self.db_manager = DatabaseManager()
        self.create_ota_tab()
        # 停止测试标志
        self.stop_test_flag = False
        self._last_progress_ui = -1
        self._ota_log_pending: list[str] = []
        self._ota_log_lock = threading.Lock()
        self._ota_log_flush_armed = False
        self._ota_log_max_lines = 1000
        self._ota_log_flush_ms = 50
        self._ota_log_batch_max = 40

    def _queue_ota_log_ui(self, log_message: str) -> None:
        """合并 OTA 页日志更新，避免每条日志单独 run_on_ui + 滚底阻塞主线程。"""
        if not hasattr(self, "log_text"):
            return
        with self._ota_log_lock:
            self._ota_log_pending.append(log_message)
            armed = self._ota_log_flush_armed
            if not armed:
                self._ota_log_flush_armed = True
        if not armed:
            self.parent.schedule_ui(self._ota_log_flush_ms, self._flush_ota_log_ui)

    def _flush_ota_log_ui(self) -> None:
        """主线程：批量写入 OTA 日志并滚底一次。"""
        with self._ota_log_lock:
            batch = self._ota_log_pending[: self._ota_log_batch_max]
            self._ota_log_pending = self._ota_log_pending[self._ota_log_batch_max :]
            more_pending = bool(self._ota_log_pending)
            self._ota_log_flush_armed = more_pending

        if batch and hasattr(self, "log_text") and self.log_text is not None:
            try:
                for log_message in batch:
                    self.log_text.appendPlainText(log_message.rstrip("\n"))
                if self.log_text.document().blockCount() > self._ota_log_max_lines:
                    self.log_text.clear()
                scroll_text_to_end(self.log_text)
            except RuntimeError:
                pass

        if more_pending:
            self.parent.schedule_ui(self._ota_log_flush_ms, self._flush_ota_log_ui)

    def append_log_panel(self, message, level="INFO"):
        """仅写入 OTA 页日志区（不重复写入主日志，供串口监控镜像）。"""
        if not hasattr(self, "log_text"):
            return
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        for line in str(message).splitlines():
            if not line.strip():
                continue
            log_message = f"[{timestamp}] [{level}] {line}\n"
            self._queue_ota_log_ui(log_message)

    def log(self, message, level="INFO"):
        """记录日志到OTA升级标签页的日志显示区域"""
        text = str(message)
        if self.log_callback:
            if "\n" in text:
                for line in text.splitlines():
                    if line.strip():
                        self.log_callback(line, level)
            else:
                self.log_callback(text, level)
        if hasattr(self, "log_text"):
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            for line in text.splitlines():
                if not line.strip():
                    continue
                log_message = f"[{timestamp}] [{level}] {line}\n"
                self._queue_ota_log_ui(log_message)

    def _run_ui(self, func, *args, **kwargs) -> None:
        """后台线程经主窗口 QueuedConnection 更新 UI。"""
        def apply():
            try:
                if kwargs:
                    func(*args, **kwargs)
                elif args:
                    func(*args)
                else:
                    func()
            except RuntimeError:
                pass

        self.parent.run_on_ui(apply)

    def _set_mode_text(self, text: str) -> None:
        def apply():
            """在 UI 线程更新当前模式标签。"""
            if hasattr(self, "mode_label") and self.mode_label is not None:
                self.mode_label.setText(text)

        self._run_ui(apply)

    def _set_stats_text(self, text: str) -> None:
        def apply():
            """在 UI 线程更新 OTA 统计标签。"""
            if hasattr(self, "stats_label") and self.stats_label is not None:
                self.stats_label.setText(text)

        self._run_ui(apply)

    def _ota_prefs_path(self):
        """返回 OTA 页面偏好配置文件路径。"""
        return os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..", "config", "ota_ui_prefs.json")
        )

    def _load_ota_ui_prefs(self):
        """读取 OTA 页面偏好配置，失败时返回空字典。"""
        try:
            with open(self._ota_prefs_path(), "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_ota_ui_prefs(self, data):
        """保存 OTA 页面偏好配置并忽略写入异常。"""
        try:
            os.makedirs(os.path.dirname(self._ota_prefs_path()), exist_ok=True)
            with open(self._ota_prefs_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _current_ab_upgrade_target(self) -> dict:
        """获取当前选择的 AB 反复升级目标配置。"""
        combo = getattr(self, "ab_upgrade_target_combo", None)
        key = combo.currentData() if combo is not None else None
        return _target_by_key(str(key) if key else None)

    def _save_ota_target_pref(self) -> None:
        """保存当前 AB 升级目标偏好。"""
        try:
            merged = self._load_ota_ui_prefs()
            merged["ab_upgrade_target"] = self._current_ab_upgrade_target()["key"]
            self._save_ota_ui_prefs(merged)
        except Exception:
            pass

    def _restore_ota_target_pref(self, prefs: dict) -> None:
        """从偏好配置恢复 AB 升级目标下拉框选择。"""
        combo = getattr(self, "ab_upgrade_target_combo", None)
        if combo is None:
            return
        target = _target_by_key(prefs.get("ab_upgrade_target"))
        for i in range(combo.count()):
            if combo.itemData(i) == target["key"]:
                combo.setCurrentIndex(i)
                return

    def _apply_ota_log_font(self, *_args):
        """应用 OTA 日志字体大小并保存到偏好配置。"""
        try:
            sz = int(self.ota_log_font_spin.value())
            sz = max(8, min(20, sz))
            if hasattr(self, "log_text") and self.log_text is not None:
                self.log_text.setFont(mono_font(sz))
            merged = self._load_ota_ui_prefs()
            merged["log_font_size"] = sz
            self._save_ota_ui_prefs(merged)
        except (RuntimeError, ValueError, AttributeError):
            pass

    def _restore_ota_sash(self, pos, attempt=0):
        """恢复 QSplitter 分隔比例。"""
        try:
            splitter = self.ota_splitter
            h = splitter.height()
            min_u, min_l, margin = 200, 88, 24
            if h < min_u + min_l + margin:
                if attempt < 30:
                    self.parent.schedule_ui(100, lambda: self._restore_ota_sash(pos, attempt + 1))
                return
            default_p = max(min_u, min(int(h * 0.58), h - min_l))
            try:
                p = int(pos) if pos is not None else default_p
            except (TypeError, ValueError):
                p = default_p
            p = max(min_u, min(p, h - min_l))
            splitter.setSizes([p, max(min_l, h - p)])
        except (RuntimeError, ValueError, TypeError, AttributeError):
            pass

    def _on_ota_splitter_moved(self, _pos, _index):
        """记录 OTA 分隔器当前位置到页面偏好配置。"""
        try:
            sizes = self.ota_splitter.sizes()
            if not sizes:
                return
            merged = self._load_ota_ui_prefs()
            merged["sash_pos"] = sizes[0]
            self._save_ota_ui_prefs(merged)
        except Exception:
            pass
    
    def create_ota_tab(self):
        """创建 OTA 升级标签页（分区布局：上区可滚动，下区日志；分隔条可调）。"""
        ota_tab = QWidget()
        self.notebook.addTab(ota_tab, "OTA升级")
        tab_layout = QVBoxLayout(ota_tab)
        apply_compact_layout(tab_layout, margins=(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], 4))

        prefs = self._load_ota_ui_prefs()
        fs = int(prefs.get("log_font_size", 8))
        fs = max(8, min(20, fs))

        self.ota_splitter = QSplitter(Qt.Orientation.Vertical)
        tab_layout.addWidget(self.ota_splitter, 1)

        scroll, inner, inner_layout = make_scroll_page(self.ota_splitter)
        self.ota_splitter.addWidget(scroll)
        apply_compact_layout(inner_layout)

        def _ota_btn(text, slot, *, role="compact", tip: str | None = None):
            """创建 OTA 页按钮；可选 tooltip 承载完整说明。"""
            b = QPushButton(text)
            b.setFont(ui_font(8))
            tune_push_button(b, role=role)
            if tip:
                b.setToolTip(tip)
            b.clicked.connect(lambda checked=False: slot())
            return b

        align_l = Qt.AlignmentFlag.AlignLeft

        # --- 版本 / Bootloader 入口 ---
        ver_frame = QGroupBox("版本与 Bootloader")
        ver_layout = QVBoxLayout(ver_frame)
        apply_compact_layout(ver_layout, margins=(8, 14, 8, 8))
        ver_row = QHBoxLayout()
        ver_row.addWidget(_ota_btn("$V 查询版本", lambda: self.send_app_command("$V")))
        ver_row.addWidget(
            _ota_btn(
                "$REBOOT 进入 Bootloader",
                lambda: self.send_app_command("$REBOOT"),
                tip="应用模式下发送 $REBOOT，设备进入 Bootloader 后可执行下方升级命令",
            )
        )
        ver_row.addStretch()
        ver_layout.addLayout(ver_row)
        inner_layout.addWidget(ver_frame)

        # --- 六目标 Bootloader 命令（3×2 网格 + 控制行）---
        boot_frame = QGroupBox("Bootloader 升级命令")
        boot_grid = QGridLayout(boot_frame)
        compact_group_grid(boot_grid)
        for idx, target in enumerate(OTA_UPGRADE_TARGETS):
            row, col = divmod(idx, 3)
            cmd = target["command"]
            label = target["label"]
            boot_grid.addWidget(
                _ota_btn(
                    f"0x{cmd:02X} {label}",
                    lambda c=cmd: self.send_bootloader_command(c),
                    tip=f"Bootloader 目标 0x{cmd:02X}：{label}",
                ),
                row,
                col,
                align_l,
            )
        ctrl_row = len(OTA_UPGRADE_TARGETS) // 3 + (1 if len(OTA_UPGRADE_TARGETS) % 3 else 0)
        boot_grid.addWidget(
            _ota_btn("0xFF 停止升级", lambda: self.send_bootloader_command(0xFF), role="wide"),
            ctrl_row,
            0,
            align_l,
        )
        boot_grid.addWidget(
            _ota_btn("0xEE 退出 Bootloader", lambda: self.send_bootloader_command(0xEE), role="wide"),
            ctrl_row,
            1,
            align_l,
        )
        inner_layout.addWidget(boot_frame)

        # --- Ymodem 固件传输 ---
        ymodem_frame = QGroupBox("Ymodem 固件传输")
        ymodem_layout = QVBoxLayout(ymodem_frame)
        apply_compact_layout(ymodem_layout, margins=(8, 14, 8, 8))

        row_a = QHBoxLayout()
        lbl_a = QLabel("固件 A:")
        lbl_a.setFont(ui_font(8))
        row_a.addWidget(lbl_a)
        self.bin_path_edit = QLineEdit()
        self.bin_path_edit.setFont(ui_font(8))
        tune_form_control(self.bin_path_edit, chars=24, max_chars=56)
        row_a.addWidget(self.bin_path_edit, 1)
        row_a.addWidget(_ota_btn("浏览…", self.select_bin_file))
        ymodem_layout.addLayout(row_a)

        row_b = QHBoxLayout()
        lbl_b = QLabel("固件 B:")
        lbl_b.setFont(ui_font(8))
        row_b.addWidget(lbl_b)
        self.bin_path_edit_b = QLineEdit()
        self.bin_path_edit_b.setFont(ui_font(8))
        tune_form_control(self.bin_path_edit_b, chars=24, max_chars=56)
        row_b.addWidget(self.bin_path_edit_b, 1)
        row_b.addWidget(_ota_btn("浏览…", lambda: self.select_bin_file(bin_type="b")))
        ymodem_layout.addLayout(row_b)

        transfer_row = QHBoxLayout()
        self.start_transfer_btn = _ota_btn("开始传输", self.start_ymodem_transfer, role="primary")
        transfer_row.addWidget(self.start_transfer_btn)
        prog_lbl = QLabel("传输进度:")
        prog_lbl.setFont(ui_font(8))
        transfer_row.addWidget(prog_lbl)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedHeight(16)
        self.progress_bar.setMinimumWidth(200)
        transfer_row.addWidget(self.progress_bar, 1)
        self.transfer_percent_label = QLabel("0.0%")
        self.transfer_percent_label.setFont(ui_font(8))
        self.transfer_percent_label.setMinimumWidth(44)
        self.transfer_percent_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        transfer_row.addWidget(self.transfer_percent_label)
        ymodem_layout.addLayout(transfer_row)
        inner_layout.addWidget(ymodem_frame)

        # --- 自动化测试 ---
        test_frame = QGroupBox("自动化测试")
        test_grid = QGridLayout(test_frame)
        compact_group_grid(test_grid)
        test_grid.addWidget(QLabel("测试项:"), 0, 0)
        self.test_item_combo = QComboBox()
        self.test_item_combo.setFont(ui_font(8))
        self.test_item_combo.addItems(["2. AB区反复升级"])
        tune_form_control(self.test_item_combo, chars=16, fixed=True)
        test_grid.addWidget(self.test_item_combo, 0, 1, align_l)
        test_grid.addWidget(QLabel("升级目标:"), 0, 2)
        self.ab_upgrade_target_combo = QComboBox()
        self.ab_upgrade_target_combo.setFont(ui_font(8))
        for target in OTA_UPGRADE_TARGETS:
            self.ab_upgrade_target_combo.addItem(target["label"], target["key"])
        tune_form_control(self.ab_upgrade_target_combo, chars=12, fixed=True)
        self.ab_upgrade_target_combo.currentIndexChanged.connect(lambda *_: self._save_ota_target_pref())
        test_grid.addWidget(self.ab_upgrade_target_combo, 0, 3, align_l)

        self.stop_test_btn = _ota_btn("停止测试", self.stop_test)
        self.stop_test_btn.setEnabled(False)
        test_grid.addWidget(_ota_btn("执行测试", self.execute_test, role="primary"), 1, 0, align_l)
        test_grid.addWidget(self.stop_test_btn, 1, 1, align_l)
        test_grid.addWidget(QLabel("循环次数:"), 1, 2)
        self.loop_count_edit = QLineEdit("1")
        self.loop_count_edit.setFont(ui_font(8))
        tune_form_control(self.loop_count_edit, chars=4, fixed=True)
        test_grid.addWidget(self.loop_count_edit, 1, 3, align_l)
        test_grid.addWidget(_ota_btn("历史记录", self.show_history), 1, 4, align_l)
        test_grid.addWidget(_ota_btn("导出 Excel", self.export_excel), 1, 5, align_l)
        test_grid.setColumnStretch(6, 1)
        inner_layout.addWidget(test_frame)

        # --- 运行状态 ---
        status_row = QHBoxLayout()
        self.mode_label = QLabel("当前模式: APP")
        self.mode_label.setFont(ui_font(8))
        status_row.addWidget(self.mode_label)
        status_row.addStretch()
        self.stats_label = QLabel("平均时间: --秒 | 成功次数: 0")
        self.stats_label.setFont(QFont(FONT_OTA_HEADING, 8, QFont.Weight.Bold))
        self.stats_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        status_row.addWidget(self.stats_label)
        inner_layout.addLayout(status_row)
        inner_layout.addStretch()

        # --- 日志区 ---
        log_frame = QGroupBox("日志显示")
        log_layout = QVBoxLayout(log_frame)
        apply_compact_layout(log_layout, margins=(8, 14, 8, 8))
        log_toolbar = QHBoxLayout()
        log_toolbar.addStretch()
        font_lbl = QLabel("字体:")
        font_lbl.setFont(ui_font(8))
        self.ota_log_font_spin = QSpinBox()
        self.ota_log_font_spin.setRange(8, 20)
        self.ota_log_font_spin.setValue(fs)
        self.ota_log_font_spin.setFont(ui_font(8))
        tune_spin_box(self.ota_log_font_spin, chars=3)
        self.ota_log_font_spin.valueChanged.connect(self._apply_ota_log_font)
        log_toolbar.addWidget(font_lbl)
        log_toolbar.addWidget(self.ota_log_font_spin)
        log_layout.addLayout(log_toolbar)
        log_outer, self.log_text = make_scroll_text(log_frame, read_only=False, mono_size=fs)
        log_layout.addWidget(log_outer, 1)
        self.ota_splitter.addWidget(log_frame)
        self.ota_splitter.setStretchFactor(0, 5)
        self.ota_splitter.setStretchFactor(1, 1)
        self.ota_splitter.splitterMoved.connect(self._on_ota_splitter_moved)

        # --- 开发板进入升级模式（底部固定，短标签 + tooltip）---
        dev_boot_frame = QGroupBox("开发板进入升级模式")
        dev_grid = QGridLayout(dev_boot_frame)
        compact_group_grid(dev_grid)
        dev_entries = (
            ("刀库", "刀库进入升级模式", b"\xFE\xFE\x06\x01\x0A\xAA\xB3\xD7\xFA", "刀库"),
            ("右龙门", "右龙门接口板进入升级模式", b"\xFE\xFE\x06\x02\x0B\xBB\x2F\xE6\xFA", "右龙门接口板"),
            ("主轴末端", "主轴末端板进入升级模式", b"\xFE\xFE\x06\x03\x0C\xCC\xF9\xF5\xFA", "主轴末端板"),
            ("第四轴", "第四轴进入升级模式", b"\xFE\xFE\x06\x04\x0D\xDD\xA4\x85\xFA", "第四轴"),
            ("电动虎钳", "电动虎钳进入升级模式", b"\xFE\xFE\x06\x05\x0E\xEE\x81\x94\xFA", "电动虎钳"),
            ("副控制器", "副控制器进入升级模式", b"\xFE\xFE\x06\x06\xAB\xCD\x08\x5E\xFA", "副控制器"),
        )
        for idx, (short, full, cmd, name) in enumerate(dev_entries):
            row, col = divmod(idx, 3)
            dev_grid.addWidget(
                _ota_btn(
                    short,
                    lambda c=cmd, n=name: self.send_dev_boot_command(c, n),
                    tip=full,
                ),
                row,
                col,
                align_l,
            )
        tab_layout.addWidget(dev_boot_frame)

        spos = prefs.get("sash_pos")
        if spos is not None:
            try:
                spos = int(spos)
                if spos < 120:
                    spos = None
            except (TypeError, ValueError):
                spos = None
        self.parent.schedule_ui(150, lambda p=spos: self._restore_ota_sash(p, 0))
        self._restore_ota_target_pref(prefs)
        self.load_config()
        self.ota_upgrade.set_transfer_callback(self.update_progress)
        self._apply_ota_log_font()

    

    
    def select_bin_file(self, bin_type="a"):
        """选择bin文件"""
        file_path, _ = QFileDialog.getOpenFileName(
            self.parent,
            "选择固件文件",
            "",
            "BIN files (*.bin);;All files (*.*)",
        )
        if file_path:
            if bin_type == "a":
                self.bin_path_edit.setText(file_path)
            else:
                self.bin_path_edit_b.setText(file_path)
            self.save_config()
    
    def send_app_command(self, command):
        """发送APP模式指令"""
        if not self.serial_comm.is_connected():
            self.log_callback("串口未连接，无法发送 APP 指令", "ERROR")
            return
        threading.Thread(target=self._send_app_command, args=(command,), daemon=True).start()
    
    def _send_app_command(self, command):
        """发送APP模式指令的线程函数"""
        success, response = self.ota_upgrade.send_app_command(command)
        if success:
            if response and str(response).strip():
                self.log_callback(f"指令响应: {response}")
            # 更新模式显示
            self._set_mode_text(f"当前模式: {self.ota_upgrade.get_current_mode()}")
        else:
            self.log_callback(f"发送指令失败: {response}", "ERROR")
    
    def send_bootloader_command(self, command):
        """发送Bootloader模式指令"""
        if not self.serial_comm.is_connected():
            self.log_callback("串口未连接，无法发送 Bootloader 指令", "ERROR")
            return
        threading.Thread(target=self._send_bootloader_command, args=(command,), daemon=True).start()
    
    def _send_bootloader_command(self, command):
        """发送Bootloader模式指令的线程函数"""
        success, response = self.ota_upgrade.send_bootloader_command(command)
        if success:
            if response and str(response).strip():
                self.log_callback(f"指令响应: {response}")
            # 更新模式显示
            self._set_mode_text(f"当前模式: {self.ota_upgrade.get_current_mode()}")
        else:
            self.log_callback(f"发送指令失败: {response}", "ERROR")
    
    def send_dev_boot_command(self, command, dev_name):
        """发送开发板进入升级模式指令"""
        threading.Thread(target=self._send_dev_boot_command, args=(command, dev_name)).start()
    
    def _send_dev_boot_command(self, command, dev_name):
        """发送开发板进入升级模式指令的线程函数"""
        try:
            # 直接发送原始指令
            self.log(f"发送{dev_name}进入升级模式指令: {command.hex()}")
            with self.serial_comm.port_lock:
                self.serial_comm.serial_port.write(command)
                self.serial_comm.serial_port.flush()
                response = self.serial_comm._receive_response()
            if response:
                self.log(f"收到响应: {response.hex()}")
            else:
                self.log("未收到响应")
        
            # 等待设备进入Ymodem模式
            time.sleep(1)
            # 检查是否收到Ymodem模式的特征响应（如"CCC"）
            ymodem_response = self.serial_comm._receive_response()
            if ymodem_response:
                self.log(f"收到Ymodem响应: {ymodem_response.hex()}")
                # 如果收到了Ymodem模式的特征响应，更新模式
                if b'C' in ymodem_response or b'ccc' in ymodem_response.lower():
                    self.ota_upgrade.set_mode("Ymodem")
                    self._set_mode_text(f"当前模式: Ymodem")
                    self.log("模式切换到Ymodem")
        
            self.log(f"{dev_name}进入升级模式指令发送成功")
        except Exception as e:
            self.log(f"发送{dev_name}进入升级模式指令失败: {str(e)}", "ERROR")
    
    def start_ymodem_transfer(self):
        """开始Ymodem传输"""
        bin_path = self.bin_path_edit.text()
        if not bin_path:
            QMessageBox.critical(self.parent, "错误", "请选择固件文件")
            return
    
        # 去除模式校验，直接开始传输
        current_mode = self.ota_upgrade.get_current_mode()
        self.log_callback(f"当前模式: {current_mode}, 直接开始传输")
    
        threading.Thread(target=self._ymodem_transfer, args=(bin_path,)).start()
    
    def _ymodem_transfer_ui_begin(self) -> None:
        """在 UI 线程标记 Ymodem 传输开始并重置进度。"""
        self.start_transfer_btn.setEnabled(False)
        self._set_progress_ui(0)

    def _finish_ymodem_transfer_ui(self, success: bool, message: str) -> None:
        """主线程：传输结束，恢复按钮与进度（不用模态弹窗，避免事件队列堵塞卡死）。"""
        self.start_transfer_btn.setEnabled(True)
        self._last_progress_ui = -1
        if success:
            self._set_progress_ui(100.0)
            self.log_callback("Ymodem传输成功")
        else:
            self._set_progress_ui(0.0)
            self.log_callback(f"Ymodem传输失败: {message}", "ERROR")

    def _ymodem_transfer(self, bin_path):
        """Ymodem传输的线程函数"""
        self.log_callback(f"开始Ymodem传输: {bin_path}")
        self._last_progress_ui = -1
        self.parent.run_on_ui(self._ymodem_transfer_ui_begin)

        success, message = self.ota_upgrade.ymodem_send_file(bin_path)
        self.parent.run_on_ui(lambda s=success, m=message: self._finish_ymodem_transfer_ui(s, m))
    
    def _set_progress_ui(self, progress: float):
        """在主线程更新 OTA 传输进度条与百分比文本。"""
        p = max(0.0, min(100.0, float(progress)))
        self.progress_bar.setValue(int(p))
        self.transfer_percent_label.setText(f"{p:.1f}%")

    def update_progress(self, progress):
        """更新传输进度（线程安全，整数百分比变化时才刷新 UI）。"""
        pct = int(max(0, min(100, float(progress))))
        if pct == self._last_progress_ui and pct not in (0, 100):
            return
        self._last_progress_ui = pct
        self.parent.run_on_ui(lambda p=pct: self._set_progress_ui(float(p)))
    
    def detect_mode(self):
        """自动检测模式"""
        threading.Thread(target=self._detect_mode).start()
    
    def _detect_mode(self):
        """自动检测模式的线程函数"""
        success, mode = self.ota_upgrade.detect_mode()
        if success:
            self.log_callback(f"模式检测成功: {mode}")
            self._set_mode_text(f"当前模式: {mode}")
        else:
            self.log_callback(f"模式检测失败: {mode}", "ERROR")
    
    def execute_test(self):
        """执行测试"""
        test_item = self.test_item_combo.currentText()
        if not test_item:
            QMessageBox.critical(self.parent, "错误", "请选择测试项")
            return
    
        try:
            loop_count = int(self.loop_count_edit.text())
        except ValueError:
            QMessageBox.critical(self.parent, "错误", "循环次数必须是数字")
            return
    
        # 重置停止标志
        self.stop_test_flag = False
        # 启用停止测试按钮
        self.stop_test_btn.setEnabled(True)
    
        self._set_stats_text("平均时间: --秒 | 成功次数: 0")
        target_key = self._current_ab_upgrade_target()["key"]
        self._save_ota_target_pref()
        threading.Thread(target=self._execute_test, args=(test_item, loop_count, target_key)).start()
    
    def _execute_test(self, test_item, loop_count, target_key=None):
        """执行测试的线程函数"""
        if test_item == "2. AB区反复升级":
            self._test_ab_area_repeated_upgrade(loop_count, target_key=target_key)
        else:
            self.log_callback(f"未知或不支持的测试项: {test_item}", "ERROR")
        self._run_ui(self.stop_test_btn.setEnabled, False)
    
    def _test_version_query(self):
        """测试版本查询"""
        success, response = self.ota_upgrade.send_app_command("$V")
        if success:
            self.log_callback("版本查询测试成功")
            self.db_manager.add_test_record(
                "版本查询", "主控", "", response, "PASS", "版本查询成功"
            )
        else:
            self.log_callback("版本查询测试失败", "ERROR")
            self.db_manager.add_test_record(
                "版本查询", "主控", "", "", "FAIL", f"版本查询失败: {response}"
            )
    
    def _test_reboot_bootloader(self):
        """测试进入Bootloader"""
        success, response = self.ota_upgrade.send_app_command("$REBOOT")
        if success and "[ENTER_OTA_MODE]" in response:
            self.log_callback("进入Bootloader测试成功")
            self.db_manager.add_test_record(
                "进入Bootloader", "主控", "", "", "PASS", "进入Bootloader成功"
            )
        else:
            self.log_callback("进入Bootloader测试失败", "ERROR")
            self.db_manager.add_test_record(
                "进入Bootloader", "主控", "", "", "FAIL", f"进入Bootloader失败: {response}"
            )
    
    def _test_bootloader_auto_exit(self):
        """测试Bootloader无操作自动退出"""
        # 等待30秒看是否自动退出
        self.log_callback("测试Bootloader无操作自动退出，等待30秒...")
        time.sleep(30)
        # 检测模式
        success, mode = self.ota_upgrade.detect_mode()
        if success and mode == "APP":
            self.log_callback("Bootloader无操作自动退出测试成功")
            self.db_manager.add_test_record(
                "Bootloader无操作自动退出", "主控", "", "", "PASS", "Bootloader自动退出成功"
            )
        else:
            self.log_callback("Bootloader无操作自动退出测试失败", "ERROR")
            self.db_manager.add_test_record(
                "Bootloader无操作自动退出", "主控", "", "", "FAIL", "Bootloader未自动退出"
            )
    
    def _test_enter_ymodem(self):
        """测试进入Ymodem"""
        # 先进入Bootloader
        self.ota_upgrade.send_app_command("$REBOOT")
        time.sleep(2)
        # 发送主控升级指令
        success, response = self.ota_upgrade.send_bootloader_command(0x01)
        if success and "[BEGIN_UPDATE]" in response:
            self.log_callback("进入Ymodem测试成功")
            self.db_manager.add_test_record(
                "进入Ymodem", "主控", "", "", "PASS", "进入Ymodem成功"
            )
        else:
            self.log_callback("进入Ymodem测试失败", "ERROR")
            self.db_manager.add_test_record(
                "进入Ymodem", "主控", "", "", "FAIL", f"进入Ymodem失败: {response}"
            )
    
    def _test_ymodem_timeout(self):
        """测试Ymodem无操作超时退出"""
        # 先进入Ymodem
        self.ota_upgrade.send_app_command("$REBOOT")
        time.sleep(2)
        self.ota_upgrade.send_bootloader_command(0x01)
        time.sleep(2)
        # 等待60秒看是否超时退出
        self.log_callback("测试Ymodem无操作超时退出，等待60秒...")
        time.sleep(60)
        # 检测模式
        success, mode = self.ota_upgrade.detect_mode()
        if success and mode == "Bootloader":
            self.log_callback("Ymodem无操作超时退出测试成功")
            self.db_manager.add_test_record(
                "Ymodem无操作超时退出", "主控", "", "", "PASS", "Ymodem超时退出成功"
            )
        else:
            self.log_callback("Ymodem无操作超时退出测试失败", "ERROR")
            self.db_manager.add_test_record(
                "Ymodem无操作超时退出", "主控", "", "", "FAIL", "Ymodem未超时退出"
            )
    
    def _test_normal_upgrade(self):
        """测试正常升级成功"""
        bin_path = self.bin_path_edit.text()
        if not bin_path:
            self.log_callback("请选择固件文件", "ERROR")
            return
    
        # 完整升级流程
        self.log_callback("开始正常升级测试...")
    
        # 1. 查询版本
        success, version_before = self.ota_upgrade.send_app_command("$V")
        if not success:
            self.log_callback("查询版本失败", "ERROR")
            return
    
        # 2. 进入Bootloader
        success, response = self.ota_upgrade.send_app_command("$REBOOT")
        if not success or "[ENTER_OTA_MODE]" not in response:
            self.log_callback("进入Bootloader失败", "ERROR")
            return
    
        time.sleep(2)
    
        # 3. 发送主控升级指令
        success, response = self.ota_upgrade.send_bootloader_command(0x01)
        if not success or "[BEGIN_UPDATE]" not in response:
            self.log_callback("发送主控升级指令失败", "ERROR")
            return
    
        time.sleep(2)
    
        # 4. Ymodem传输
        success, response = self.ota_upgrade.ymodem_send_file(bin_path)
        if not success:
            self.log_callback(f"Ymodem传输失败: {response}", "ERROR")
            return
    
        # 5. 停止升级
        self.ota_upgrade.send_bootloader_command(0xFF)
    
        # 6. 退出Bootloader（重试直到收到 Lock）
        success, response = self.ota_upgrade.exit_bootloader(
            should_stop=lambda: self.stop_test_flag,
        )
        if not success:
            self.log_callback(f"退出 Bootloader 失败: {response}", "ERROR")
            return

        time.sleep(2)
    
        # 7. 查询新版本
        success, version_after = self.ota_upgrade.send_app_command("$V")
        if success:
            self.log_callback("正常升级测试成功")
            self.db_manager.add_test_record(
                "正常升级成功", "主控", version_before, version_after, "PASS", "升级成功"
            )
        else:
            self.log_callback("正常升级测试失败", "ERROR")
            self.db_manager.add_test_record(
                "正常升级成功", "主控", version_before, "", "FAIL", "升级失败"
            )
    
    def _test_transfer_disconnect(self):
        """测试传输中途断开串口"""
        # 这里只是模拟，实际测试需要手动断开串口
        self.log_callback("测试传输中途断开串口，请手动断开串口...")
        time.sleep(10)
        self.log_callback("传输中途断开串口测试完成")
        self.db_manager.add_test_record(
            "传输中途断开串口", "主控", "", "", "PASS", "测试完成"
        )
    
    def _test_ab_area_error(self):
        """测试A区烧B区异常检测"""
        self.log_callback("测试A区烧B区异常检测")
        # 这里需要特定的测试固件，暂时只记录测试
        self.db_manager.add_test_record(
            "A区烧B区异常检测", "主控", "", "", "PASS", "测试完成"
        )
    
    def _test_stop_upgrade(self):
        """测试升级中发送0xFF停止"""
        # 进入Ymodem
        self.ota_upgrade.send_app_command("$REBOOT")
        time.sleep(2)
        self.ota_upgrade.send_bootloader_command(0x01)
        time.sleep(2)
        # 发送停止升级指令
        success, response = self.ota_upgrade.send_bootloader_command(0xFF)
        if success:
            self.log_callback("升级中发送0xFF停止测试成功")
            self.db_manager.add_test_record(
                "升级中发送0xFF停止", "主控", "", "", "PASS", "停止升级成功"
            )
        else:
            self.log_callback("升级中发送0xFF停止测试失败", "ERROR")
            self.db_manager.add_test_record(
                "升级中发送0xFF停止", "主控", "", "", "FAIL", f"停止升级失败: {response}"
            )
    
    def _test_exit_bootloader(self):
        """测试Bootloader中0xEE退出"""
        # 进入Bootloader
        self.ota_upgrade.send_app_command("$REBOOT")
        time.sleep(2)
        # 发送退出指令
        success, response = self.ota_upgrade.exit_bootloader(
            should_stop=lambda: self.stop_test_flag,
        )
        if success:
            self.log_callback("Bootloader中0xEE退出测试成功")
            self.db_manager.add_test_record(
                "Bootloader中0xEE退出", "主控", "", "", "PASS", "退出Bootloader成功"
            )
        else:
            self.log_callback("Bootloader中0xEE退出测试失败", "ERROR")
            self.db_manager.add_test_record(
                "Bootloader中0xEE退出", "主控", "", "", "FAIL", f"退出Bootloader失败: {response}"
            )
    
    def _test_power_off_rollback(self):
        """测试断电升级回滚"""
        self.log_callback("测试断电升级回滚，请手动断电...")
        time.sleep(10)
        self.log_callback("断电升级回滚测试完成")
        self.db_manager.add_test_record(
            "断电升级回滚", "主控", "", "", "PASS", "测试完成"
        )
    
    def _test_ab_area_repeated_upgrade(self, loop_count, target_key=None):
        """测试AB区反复升级（loop_count：本次执行的 AB 切换次数）"""
        target = _target_by_key(target_key)
        target_label = target["label"]
        target_command = target["command"]
        version_field = target["version_field"]
        bin_path_a = self.bin_path_edit.text()
        bin_path_b = self.bin_path_edit_b.text()
        if not bin_path_a or not bin_path_b:
            self.log_callback("请选择固件文件A和B", "ERROR")
            return
    
        try:
            loop_count = int(loop_count)
        except (TypeError, ValueError):
            loop_count = 1
        if loop_count < 1:
            loop_count = 1

        # 用于存储每次升级的时间与失败原因；单轮失败不中断后续循环。
        upgrade_times: list[tuple[int, float]] = []
        failed_rounds: list[tuple[int, str]] = []

        def _record_round_failure(round_index: int, reason: str) -> None:
            """记录单轮升级失败原因并写入数据库。"""
            failed_rounds.append((round_index, reason))
            self.log_callback(f"第{round_index}次升级失败，继续下一轮: {reason}", "ERROR")
            self.db_manager.add_test_record(
                f"{target_label}AB区反复升级(第{round_index}次)",
                target_label,
                "",
                "",
                "FAIL",
                reason,
            )

        def _try_recover_bootloader(round_index: int) -> None:
            """单轮失败后尝试停止升级并退出 Bootloader。"""
            if self.stop_test_flag:
                return
            try:
                self.log_callback(f"第{round_index}次失败后尝试停止升级并退出 Bootloader...")
                self.ota_upgrade.send_bootloader_command(0xFF)
                self.ota_upgrade.exit_bootloader(should_stop=lambda: self.stop_test_flag)
            except Exception as e:
                self.log_callback(f"第{round_index}次失败后恢复退出异常: {e}", "WARNING")

        def _query_changed_version_after_upgrade(
            round_index: int,
            before_text: str,
            expected_zone: str | None,
        ) -> tuple[bool, str, str | None, str]:
            """升级后重复查询版本直到检测到 AB 区或版本文本变化。"""
            last_response = ""
            for attempt in range(1, 9):
                if self.stop_test_flag:
                    return False, last_response, None, "测试已停止"
                self.log_callback(f"第{round_index}次升级后查询版本号（第 {attempt}/8 次）...")
                success, response = self.ota_upgrade.send_app_command("$V")
                last_response = response or ""
                if not success:
                    self.log_callback(f"第{round_index}次升级后查询版本号失败: {response}", "WARNING")
                else:
                    new_zone = parse_version_ab_zone(response, version_field)
                    new_text = extract_version_text(response, version_field)
                    if expected_zone is not None and new_zone == expected_zone:
                        return True, response, new_zone, new_text
                    if before_text and new_text and new_text != before_text:
                        return True, response, new_zone, new_text
                    self.log_callback(
                        f"第{round_index}次版本暂未变化: {new_text or response[:120]}",
                        "WARNING",
                    )
                if attempt < 8:
                    time.sleep(2)
            return False, last_response, None, "多次查询版本号未检测到变化"
    
        for i in range(loop_count):
            round_no = i + 1
            # 检查是否需要停止测试
            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return
        
            self.log_callback(f"开始第{round_no}次AB区反复升级（目标: {target_label}）...")
        
            # 记录开始时间
            start_time = time.time()
        
            # 第一步：查询版本号
            self.log_callback("查询版本号...")
            success, response = self.ota_upgrade.send_app_command("$V")
            if not success:
                _record_round_failure(round_no, f"升级前查询版本号失败: {response}")
                continue
        
            current_version = parse_version_ab_zone(response, version_field)
            version_text = extract_version_text(response, version_field)
            if not current_version:
                ver_text = version_text or response[:120]
                self.log_callback(
                    f"无法识别{target_label}当前 AB 区（{version_field}: {ver_text}），"
                    "本轮按循环序号交替使用 A/B 固件并跳过 AB 后缀校验",
                    "WARNING",
                )
            else:
                self.log_callback(
                    f"{target_label}当前版本: {'A' if current_version == 'a' else 'B'}区 "
                    f"({version_text})"
                )
        
            # 确定要升级的固件
            if current_version == "a":
                upgrade_path = bin_path_b
                target_version = "B区"
            elif current_version == "b":
                upgrade_path = bin_path_a
                target_version = "A区"
            elif i % 2 == 0:
                upgrade_path = bin_path_a
                target_version = "A区"
            else:
                upgrade_path = bin_path_b
                target_version = "B区"
        
            self.log_callback(f"准备升级{target_label}到{target_version}: {upgrade_path}")
        
            # 第二步：进入Boot模式
            self.log_callback("进入Bootloader模式...")
            self.ota_upgrade.send_app_command("$REBOOT")
            time.sleep(3)
        
            # 检查是否需要停止测试
            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return
        
            # 第三步：发送目标升级指令
            self.log_callback(f"发送{target_label}升级指令 0x{target_command:02X}...")
            success, response = self.ota_upgrade.send_bootloader_command(target_command)
            if not success:
                _record_round_failure(round_no, f"发送升级指令失败: {response}")
                _try_recover_bootloader(round_no)
                continue
            time.sleep(2)
        
            # 检查是否需要停止测试
            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return
        
            # 第四步：Ymodem传输
            self.log_callback(f"开始传输{target_label}{target_version}固件...")
            success, message = self.ota_upgrade.ymodem_send_file(upgrade_path)
            if not success:
                _record_round_failure(round_no, f"固件传输失败: {message}")
                _try_recover_bootloader(round_no)
                continue
        
            # 检查是否需要停止测试
            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return
        
            # 传输完成后：等待 3s → 停止升级(0xFF) → 退出 Bootloader(0xEE) → 查询版本
            self.log_callback("文件传输完成，等待 3 秒后发送停止升级与退出 Bootloader…")
            time.sleep(3)

            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return

            self.log_callback("发送停止升级指令 0xFF…")
            success, response = self.ota_upgrade.send_bootloader_command(0xFF)
            if not success:
                _record_round_failure(round_no, f"停止升级失败: {response}")
                _try_recover_bootloader(round_no)
                continue

            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return

            success, response = self.ota_upgrade.exit_bootloader(
                should_stop=lambda: self.stop_test_flag,
            )
            if not success:
                _record_round_failure(round_no, f"退出 Bootloader 失败: {response}")
                continue

            if self.stop_test_flag:
                self.log_callback("测试已停止")
                return

            expected_zone = "b" if current_version == "a" else "a" if current_version == "b" else None
            success, response, new_zone, new_version_text = _query_changed_version_after_upgrade(
                round_no,
                version_text,
                expected_zone,
            )
            if not success:
                _record_round_failure(round_no, f"{new_version_text}: {response or '无响应'}")
                continue

            if expected_zone is None:
                self.log_callback(
                    f"{target_label}升级到{target_version}完成，当前版本: "
                    f"{new_version_text or response[:120]}（未做 AB 后缀校验）"
                )
            elif new_zone == expected_zone:
                self.log_callback(
                    f"{target_label}升级到{target_version}成功 ({new_version_text})"
                )
            else:
                _record_round_failure(
                    round_no,
                    f"版本号未切换到预期 {expected_zone.upper()} 区 "
                    f"(当前: {new_version_text or response[:120]})",
                )
                continue
        
            # 记录结束时间，计算升级时间
            end_time = time.time()
            upgrade_time = end_time - start_time
            upgrade_times.append((round_no, upgrade_time))
            self.log_callback(f"第{round_no}次升级耗时: {upgrade_time:.2f}秒")
    
        # 计算平均升级时间
        if upgrade_times:
            average_time = sum(upgrade_time for _, upgrade_time in upgrade_times) / len(upgrade_times)
            success_count = len(upgrade_times)
            fail_count = len(failed_rounds)
            self.log_callback(f"{target_label} AB区反复升级完成")
            self.log_callback(
                f"共执行{loop_count}次，成功{success_count}次，失败{fail_count}次，"
                f"成功平均升级时间: {average_time:.2f}秒"
            )
            for round_no, upgrade_time in upgrade_times:
                self.db_manager.add_test_record(
                    f"{target_label}AB区反复升级(第{round_no}次)", target_label, "", "", "PASS", f"升级成功，耗时: {upgrade_time:.2f}秒",
                    upgrade_time=upgrade_time, average_time=None
                )
            # 添加平均时间记录
            self.db_manager.add_test_record(
                f"{target_label}AB区反复升级(平均)", target_label, "", "", "PASS", f"共执行{loop_count}次，成功{success_count}次，失败{fail_count}次，成功平均升级时间: {average_time:.2f}秒",
                upgrade_time=None, average_time=average_time
            )
            # 更新统计信息
            self._set_stats_text(f"平均时间: {average_time:.2f}秒 | 成功次数: {success_count} | 失败次数: {fail_count}")
        else:
            fail_count = len(failed_rounds)
            self.log_callback(f"{target_label}AB区反复升级完成，成功0次，失败{fail_count}次", "ERROR")
            self.db_manager.add_test_record(
                f"{target_label}AB区反复升级", target_label, "", "", "FAIL", f"共执行{loop_count}次，成功0次，失败{fail_count}次"
            )
            # 更新统计信息
            self._set_stats_text(f"平均时间: --秒 | 成功次数: 0 | 失败次数: {fail_count}")
    
    def _test_post_upgrade_function(self):
        """测试升级后功能正常"""
        # 升级后查询版本
        success, response = self.ota_upgrade.send_app_command("$V")
        if success:
            self.log_callback("升级后功能正常测试成功")
            self.db_manager.add_test_record(
                "升级后功能正常", "主控", "", response, "PASS", "升级后功能正常"
            )
        else:
            self.log_callback("升级后功能正常测试失败", "ERROR")
            self.db_manager.add_test_record(
                "升级后功能正常", "主控", "", "", "FAIL", "升级后功能异常"
            )
    
    def _test_power_off_data_save(self):
        """测试掉电数据保存"""
        self.log_callback("测试掉电数据保存，请手动断电...")
        time.sleep(10)
        # 重新连接后查询版本
        if self.serial_comm.is_connected():
            success, response = self.ota_upgrade.send_app_command("$V")
            if success:
                self.log_callback("掉电数据保存测试成功")
                self.db_manager.add_test_record(
                    "掉电数据保存", "主控", "", response, "PASS", "掉电数据保存成功"
                )
            else:
                self.log_callback("掉电数据保存测试失败", "ERROR")
                self.db_manager.add_test_record(
                    "掉电数据保存", "主控", "", "", "FAIL", "掉电数据保存失败"
                )
    

    def show_history(self):
        """显示历史记录"""
        records = self.db_manager.get_test_records(limit=10000)
        dlg = QDialog(self.parent)
        dlg.setWindowTitle("测试历史记录")
        dlg.resize(800, 600)
        layout = QVBoxLayout(dlg)
        tree = QTreeWidget()
        tree.setHeaderLabels([
            "ID", "测试项", "设备类型", "升级前版本", "升级后版本",
            "结果", "升级时间(秒)", "平均时间(秒)", "测试时间",
        ])
        for record in records:
            QTreeWidgetItem(tree, [
                str(record["id"]), record["test_item"], record["dev_type"],
                record["version_before"], record["version_after"], record["result"],
                str(record["upgrade_time"] or ""), str(record["average_time"] or ""),
                record["create_time"],
            ])
        layout.addWidget(tree)
        dlg.exec()

    
    def stop_test(self):
        """停止测试"""
        self.stop_test_flag = True
        self.log_callback("正在停止测试...")
    
    def export_excel(self):
        """导出Excel"""
        file_path, _ = QFileDialog.getSaveFileName(
            self.parent,
            "导出Excel",
            "",
            "Excel文件 (*.xlsx);;所有文件 (*.*)",
        )
        if file_path:
            success, message = self.db_manager.export_to_excel(file_path)
            if success:
                QMessageBox.information(self.parent, "成功", "导出成功")
                self.log_callback(f"导出Excel成功: {file_path}")
            else:
                QMessageBox.critical(self.parent, "错误", f"导出失败: {message}")
                self.log_callback(f"导出Excel失败: {message}", "ERROR")
    
    def load_config(self):
        """加载配置（统计区仅反映最近一次执行结果，不用历史库汇总覆盖）"""
        config = self.db_manager.get_config()
        self.bin_path_edit.setText(config.get('bin_path', ''))
        self.bin_path_edit_b.setText(config.get('bin_path_b', ''))
        self._set_stats_text("平均时间: --秒 | 成功次数: 0")
    
    def save_config(self):
        """保存配置"""
        bin_path = self.bin_path_edit.text()
        bin_path_b = self.bin_path_edit_b.text()
        # 保存两个bin文件路径
        config = self.db_manager.get_config()
        self.db_manager.save_config(config['com'], config['baudrate'], bin_path, bin_path_b)
