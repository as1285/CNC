"""OTA 升级：向主控推送 APP / Bootloader 固件，记录升级前后版本与耗时。

挂载：主窗口顶层「OTA升级」。底层 ``core.ota_upgrade.OTAUpgrade`` 走 Ymodem
（``ymodem_128_filename_socket``）；串口监控里带 ENTER_OTA_MODE / UPDATE_* 的
上报会镜像到本页日志。

操作：选本地固件、选 APP 或 Bootloader、进入 OTA、看进度条与版本回读；
也可按 ``$REV=id=A|B`` 把主控/刀库/主轴末端/第四轴/虎钳/副控回退到 A 或 B 分区。
历史写入 SQLite ``ota_test.db``（``core.database.DatabaseManager``）。
日志批量刷到本页文本框，避免每行一次 ``run_on_ui`` 卡主线程。

OTA 期间占用串口锁，其它页发令可能等待或失败；升级中途不要断开连接。
"""
import json
import os
import re
import threading
import time
from datetime import datetime

from PySide6.QtCore import Qt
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

from core.ota_rollback import (
    OTA_ROLLBACK_AUTO_ITEMS,
    OTA_ROLLBACK_BAD_COMMANDS,
    OTA_ROLLBACK_LOWERCASE_COMMANDS,
    OTA_ROLLBACK_TARGETS,
    UPGRADE_KEY_TO_ROLLBACK_KEY,
    build_rev_command,
    clamp_loop_count,
    format_zones_brief,
    opposite_zone,
    read_all_module_zones,
    read_target_zone,
    response_looks_rejected,
    rollback_auto_item_by_key,
    rollback_target_by_key,
    unexpected_zone_changes,
)
from core.ota_upgrade import OTAUpgrade
from ui.qt_style import (
    PAD_PAGE,
    apply_compact_layout,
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
    """OTA 升级页：选本地固件、进入 OTA，并展示进度与版本回读。"""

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
        self._db_manager = None
        # 停止测试标志
        self.stop_test_flag = False
        self._last_progress_ui = -1
        self._ota_log_pending: list[str] = []
        self._ota_log_lock = threading.Lock()
        self._ota_log_flush_armed = False
        self._ota_log_max_lines = 1000
        self._ota_log_flush_ms = 50
        self._ota_log_batch_max = 40
        self._rollback_busy = False
        self._reconnect_request_mono = 0.0
        self.create_ota_tab()

    @property
    def db_manager(self):
        """首次读写历史/配置时再打开 SQLite，避免建页时扫盘。"""
        if self._db_manager is None:
            from core.database import DatabaseManager

            self._db_manager = DatabaseManager()
        return self._db_manager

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
                chunk = "\n".join(log_message.rstrip("\n") for log_message in batch)
                self.log_text.appendPlainText(chunk)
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
            """在主线程调用传入的 UI 更新函数。"""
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
        """更新当前 OTA 模式标签。"""
        def apply():
            """在 UI 线程更新当前模式标签。"""
            if hasattr(self, "mode_label") and self.mode_label is not None:
                self.mode_label.setText(text)

        self._run_ui(apply)

    def _set_stats_text(self, text: str) -> None:
        """更新 OTA 统计标签。"""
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
        """保存当前 AB 升级目标与回退模块偏好。"""
        try:
            merged = self._load_ota_ui_prefs()
            merged["ab_upgrade_target"] = self._current_ab_upgrade_target()["key"]
            combo = getattr(self, "rollback_target_combo", None)
            if combo is not None:
                key = combo.currentData()
                if key:
                    merged["rollback_target"] = str(key)
            self._save_ota_ui_prefs(merged)
        except Exception:
            pass

    def _restore_ota_target_pref(self, prefs: dict) -> None:
        """从偏好配置恢复 AB 升级目标与回退模块下拉框。"""
        combo = getattr(self, "ab_upgrade_target_combo", None)
        if combo is not None:
            target = _target_by_key(prefs.get("ab_upgrade_target"))
            for i in range(combo.count()):
                if combo.itemData(i) == target["key"]:
                    combo.setCurrentIndex(i)
                    break
        rev_combo = getattr(self, "rollback_target_combo", None)
        if rev_combo is not None:
            rev = rollback_target_by_key(prefs.get("rollback_target"))
            for i in range(rev_combo.count()):
                if rev_combo.itemData(i) == rev["key"]:
                    rev_combo.setCurrentIndex(i)
                    break
            self._refresh_rollback_cmd_label()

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
            min_u, min_l, margin = 140, 100, 20
            if h < min_u + min_l + margin:
                if attempt < 30:
                    self.parent.schedule_ui(100, lambda: self._restore_ota_sash(pos, attempt + 1))
                return
            # 默认上区约 32%：控件贴顶后不再撑出大块空白
            default_p = max(min_u, min(int(h * 0.32), h - min_l))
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
        """创建 OTA 升级标签页（上区控件紧凑，下区日志可拖分栏）。"""
        ota_tab = QWidget()
        self.notebook.addTab(ota_tab, "OTA升级")
        tab_layout = QVBoxLayout(ota_tab)
        apply_compact_layout(tab_layout, margins=(PAD_PAGE[0], 2, PAD_PAGE[0], 2), spacing=2)

        prefs = self._load_ota_ui_prefs()
        fs = int(prefs.get("log_font_size", 8))
        fs = max(8, min(20, fs))

        self.ota_splitter = QSplitter(Qt.Orientation.Vertical)
        tab_layout.addWidget(self.ota_splitter, 1)

        scroll, inner, inner_layout = make_scroll_page(self.ota_splitter)
        self.ota_splitter.addWidget(scroll)
        apply_compact_layout(inner_layout, margins=(2, 2, 2, 2), spacing=2)
        inner_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        def _ota_btn(text, slot, *, role="compact", tip: str | None = None):
            """创建 OTA 页按钮；可选 tooltip 承载完整说明。"""
            b = QPushButton(text)
            tune_push_button(b, role=role)
            if tip:
                b.setToolTip(tip)
            b.clicked.connect(lambda checked=False: slot())
            return b

        align_l = Qt.AlignmentFlag.AlignLeft
        _tight = (0, 0, 0, 0)

        # --- 版本入口 + Bootloader 目标：同一网格，减少纵向空洞 ---
        boot_frame = QWidget()
        boot_layout = QGridLayout(boot_frame)
        boot_layout.setContentsMargins(0, 0, 0, 0)
        boot_layout.setHorizontalSpacing(3)
        boot_layout.setVerticalSpacing(2)
        boot_btns: list[tuple[str, object, str | None]] = [
            (
                "$V 查询版本",
                lambda: self.send_app_command("$V"),
                None,
            ),
            (
                "$REBOOT 进入 Bootloader",
                lambda: self.send_app_command("$REBOOT"),
                "应用模式下发送 $REBOOT，设备进入 Bootloader 后可执行下方升级命令",
            ),
        ]
        for target in OTA_UPGRADE_TARGETS:
            cmd = target["command"]
            boot_btns.append(
                (
                    f"0x{cmd:02X} {target['label']}",
                    (lambda c=cmd: self.send_bootloader_command(c)),
                    f"Bootloader 目标 0x{cmd:02X}：{target['label']}",
                )
            )
        boot_btns.append(("0xFF 停止升级", lambda: self.send_bootloader_command(0xFF), None))
        boot_btns.append(("0xEE 退出 Bootloader", lambda: self.send_bootloader_command(0xEE), None))
        cols = 5
        for i, (text, slot, tip) in enumerate(boot_btns):
            kwargs = {"tip": tip} if tip else {}
            boot_layout.addWidget(_ota_btn(text, slot, **kwargs), i // cols, i % cols, align_l)
        inner_layout.addWidget(boot_frame)

        # --- Ymodem 固件传输 ---
        ymodem_frame = QWidget()
        ymodem_layout = QVBoxLayout(ymodem_frame)
        apply_compact_layout(ymodem_layout, margins=_tight, spacing=2)

        bins_row = QHBoxLayout()
        bins_row.setContentsMargins(0, 0, 0, 0)
        bins_row.setSpacing(3)
        lbl_a = QLabel("固件 A:")
        bins_row.addWidget(lbl_a)
        self.bin_path_edit = QLineEdit()
        tune_form_control(self.bin_path_edit, chars=14, max_chars=36)
        bins_row.addWidget(self.bin_path_edit, 1)
        bins_row.addWidget(_ota_btn("浏览…", self.select_bin_file))

        lbl_b = QLabel("固件 B:")
        bins_row.addWidget(lbl_b)
        self.bin_path_edit_b = QLineEdit()
        tune_form_control(self.bin_path_edit_b, chars=14, max_chars=36)
        bins_row.addWidget(self.bin_path_edit_b, 1)
        bins_row.addWidget(_ota_btn("浏览…", lambda: self.select_bin_file(bin_type="b")))
        ymodem_layout.addLayout(bins_row)

        transfer_row = QHBoxLayout()
        transfer_row.setContentsMargins(0, 0, 0, 0)
        transfer_row.setSpacing(3)
        self.start_transfer_btn = _ota_btn("开始传输", self.start_ymodem_transfer, role="primary")
        transfer_row.addWidget(self.start_transfer_btn)
        prog_lbl = QLabel("传输进度:")
        transfer_row.addWidget(prog_lbl)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFixedHeight(14)
        self.progress_bar.setMinimumWidth(160)
        transfer_row.addWidget(self.progress_bar, 1)
        self.transfer_percent_label = QLabel("0.0%")
        self.transfer_percent_label.setMinimumWidth(40)
        self.transfer_percent_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        transfer_row.addWidget(self.transfer_percent_label)
        ymodem_layout.addLayout(transfer_row)
        inner_layout.addWidget(ymodem_frame)

        # --- OTA 回退 $REV=id=A|B ---
        rev_frame = QWidget()
        rev_row = QHBoxLayout(rev_frame)
        rev_row.setContentsMargins(0, 0, 0, 0)
        rev_row.setSpacing(3)
        rev_row.addWidget(QLabel("OTA回退:"))
        self.rollback_target_combo = QComboBox()
        for target in OTA_ROLLBACK_TARGETS:
            self.rollback_target_combo.addItem(
                f"{target['label']} (id={target['rev_id']})",
                target["key"],
            )
        tune_form_control(self.rollback_target_combo, chars=16, fixed=True)
        self.rollback_target_combo.setToolTip(
            "协议：$REV=id=A|B。id=0 主控、1 刀库、3 主轴末端、4 第四轴、5 虎钳、6 副控。"
            "与上方升级命令码不是同一套编号（升级 0x06 是刀库，这里 6 是副控）。"
        )
        self.rollback_target_combo.currentIndexChanged.connect(self._on_rollback_target_changed)
        rev_row.addWidget(self.rollback_target_combo)
        self.rollback_cmd_label = QLabel("$REV=0=A / $REV=0=B")
        self.rollback_cmd_label.setToolTip("当前模块将发送的两条回退命令")
        rev_row.addWidget(self.rollback_cmd_label)
        self.rollback_btn_a = _ota_btn("回退到 A", lambda: self.start_rollback("A"), role="primary")
        self.rollback_btn_b = _ota_btn("回退到 B", lambda: self.start_rollback("B"), role="primary")
        self.rollback_btn_other = _ota_btn(
            "回退到另一套",
            self.start_rollback_opposite,
            tip="先 $V 看当前分区，再切到另一套",
        )
        self.rollback_btn_query = _ota_btn("查当前分区", self.query_rollback_zone)
        self.rollback_btn_repeat = _ota_btn(
            "反复回退",
            self.start_repeat_rollback,
            role="primary",
            tip="按下方「循环次数」，把当前模块一次次切到另一套（主控可能反复重启）",
        )
        rev_row.addWidget(self.rollback_btn_a)
        rev_row.addWidget(self.rollback_btn_b)
        rev_row.addWidget(self.rollback_btn_other)
        rev_row.addWidget(self.rollback_btn_query)
        rev_row.addWidget(self.rollback_btn_repeat)
        rev_row.addStretch(1)
        inner_layout.addWidget(rev_frame)
        self._refresh_rollback_cmd_label()

        # --- 自动化测试 + 状态同一行区 ---
        test_frame = QWidget()
        test_grid = QGridLayout(test_frame)
        test_grid.setContentsMargins(0, 0, 0, 0)
        test_grid.setHorizontalSpacing(4)
        test_grid.setVerticalSpacing(2)
        test_grid.addWidget(QLabel("测试项:"), 0, 0)
        self.test_item_combo = QComboBox()
        self.test_item_combo.addItem("2. AB区反复升级", "ab_upgrade")
        for item in OTA_ROLLBACK_AUTO_ITEMS:
            self.test_item_combo.addItem(item["title"], item["key"])
        tune_form_control(self.test_item_combo, chars=24, fixed=True)
        self.test_item_combo.setToolTip(
            "回退项按下方循环次数反复执行。"
            "「当前模块」看上面 OTA回退下拉；「先升级再回滚」看升级目标并需要 A/B 固件。"
        )
        test_grid.addWidget(self.test_item_combo, 0, 1, align_l)
        test_grid.addWidget(QLabel("升级目标:"), 0, 2)
        self.ab_upgrade_target_combo = QComboBox()
        for target in OTA_UPGRADE_TARGETS:
            self.ab_upgrade_target_combo.addItem(target["label"], target["key"])
        tune_form_control(self.ab_upgrade_target_combo, chars=12, fixed=True)
        self.ab_upgrade_target_combo.currentIndexChanged.connect(lambda *_: self._save_ota_target_pref())
        test_grid.addWidget(self.ab_upgrade_target_combo, 0, 3, align_l)
        test_grid.addWidget(QLabel("循环次数:"), 0, 4)
        self.loop_count_edit = QLineEdit("1")
        tune_form_control(self.loop_count_edit, chars=4, fixed=True)
        test_grid.addWidget(self.loop_count_edit, 0, 5, align_l)

        self.stop_test_btn = _ota_btn("停止测试", self.stop_test)
        self.stop_test_btn.setEnabled(False)
        test_grid.addWidget(_ota_btn("执行测试", self.execute_test, role="primary"), 1, 0, align_l)
        test_grid.addWidget(self.stop_test_btn, 1, 1, align_l)
        test_grid.addWidget(_ota_btn("历史记录", self.show_history), 1, 2, align_l)
        self.mode_label = QLabel("当前模式: APP")
        test_grid.addWidget(self.mode_label, 1, 3, align_l)
        self.stats_label = QLabel("平均时间: --秒 | 成功次数: 0")
        self.stats_label.setFont(ui_font(bold=True))
        test_grid.addWidget(self.stats_label, 1, 4, 1, 2, align_l)
        test_grid.setColumnStretch(7, 1)
        inner_layout.addWidget(test_frame)

        # --- 日志区 ---
        log_frame = QGroupBox("日志显示")
        log_layout = QVBoxLayout(log_frame)
        apply_compact_layout(log_layout, margins=(6, 10, 6, 4), spacing=2)
        log_toolbar = QHBoxLayout()
        log_toolbar.setContentsMargins(0, 0, 0, 0)
        log_toolbar.setSpacing(4)
        log_toolbar.addStretch()
        font_lbl = QLabel("字体:")
        self.ota_log_font_spin = QSpinBox()
        self.ota_log_font_spin.setRange(8, 20)
        self.ota_log_font_spin.setValue(fs)
        tune_spin_box(self.ota_log_font_spin, chars=3)
        self.ota_log_font_spin.valueChanged.connect(self._apply_ota_log_font)
        log_toolbar.addWidget(font_lbl)
        log_toolbar.addWidget(self.ota_log_font_spin)
        log_layout.addLayout(log_toolbar)
        log_outer, self.log_text = make_scroll_text(log_frame, read_only=False, mono_size=fs)
        self.log_text.setMaximumBlockCount(self._ota_log_max_lines)
        log_layout.addWidget(log_outer, 1)
        self.ota_splitter.addWidget(log_frame)
        self.ota_splitter.setStretchFactor(0, 1)
        self.ota_splitter.setStretchFactor(1, 3)
        self.ota_splitter.splitterMoved.connect(self._on_ota_splitter_moved)

        # --- 开发板进入升级模式（底栏一行六键）---
        dev_boot_frame = QGroupBox("开发板进入升级模式")
        dev_grid = QGridLayout(dev_boot_frame)
        dev_grid.setContentsMargins(6, 10, 6, 4)
        dev_grid.setHorizontalSpacing(4)
        dev_grid.setVerticalSpacing(2)
        dev_entries = (
            ("刀库", "刀库进入升级模式", b"\xFE\xFE\x06\x01\x0A\xAA\xB3\xD7\xFA", "刀库"),
            ("右龙门", "右龙门接口板进入升级模式", b"\xFE\xFE\x06\x02\x0B\xBB\x2F\xE6\xFA", "右龙门接口板"),
            ("主轴末端", "主轴末端板进入升级模式", b"\xFE\xFE\x06\x03\x0C\xCC\xF9\xF5\xFA", "主轴末端板"),
            ("第四轴", "第四轴进入升级模式", b"\xFE\xFE\x06\x04\x0D\xDD\xA4\x85\xFA", "第四轴"),
            ("电动虎钳", "电动虎钳进入升级模式", b"\xFE\xFE\x06\x05\x0E\xEE\x81\x94\xFA", "电动虎钳"),
            ("副控制器", "副控制器进入升级模式", b"\xFE\xFE\x06\x06\xAB\xCD\x08\x5E\xFA", "副控制器"),
        )
        for idx, (short, full, cmd, name) in enumerate(dev_entries):
            dev_grid.addWidget(
                _ota_btn(
                    short,
                    lambda c=cmd, n=name: self.send_dev_boot_command(c, n),
                    tip=full,
                ),
                0,
                idx,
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
        self.parent.schedule_ui(16, self.load_config)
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
    
    def _current_rollback_target(self) -> dict:
        """当前 OTA 回退下拉框对应的协议目标。"""
        combo = getattr(self, "rollback_target_combo", None)
        key = combo.currentData() if combo is not None else None
        return rollback_target_by_key(str(key) if key else None)

    def _refresh_rollback_cmd_label(self) -> None:
        """刷新回退命令预览。"""
        label = getattr(self, "rollback_cmd_label", None)
        if label is None:
            return
        target = self._current_rollback_target()
        rid = target["rev_id"]
        label.setText(f"$REV={rid}=A / $REV={rid}=B")

    def _on_rollback_target_changed(self, *_args) -> None:
        """回退模块变更时更新命令预览并记住选择。"""
        self._refresh_rollback_cmd_label()
        self._save_ota_target_pref()

    def _set_rollback_busy(self, busy: bool) -> None:
        """回退进行中禁用按钮，避免连点。"""
        self._rollback_busy = bool(busy)
        enabled = not self._rollback_busy
        for name in (
            "rollback_btn_a",
            "rollback_btn_b",
            "rollback_btn_other",
            "rollback_btn_query",
            "rollback_btn_repeat",
            "rollback_target_combo",
        ):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setEnabled(enabled)

    def query_rollback_zone(self) -> None:
        """发 $V 并在日志里标出当前模块分区。"""
        if not self.serial_comm.is_connected():
            self.log_callback("未连接，无法查询版本分区", "ERROR")
            return
        if self._rollback_busy:
            return
        target = self._current_rollback_target()
        threading.Thread(
            target=self._query_rollback_zone,
            args=(target,),
            daemon=True,
            name="OtaRollbackQuery",
        ).start()

    def _query_rollback_zone(self, target: dict) -> None:
        """后台查询 $V 并解析当前模块 A/B。"""
        self._run_ui(self._set_rollback_busy, True)
        try:
            self.log_callback(f"查询{target['label']}当前分区…")
            success, response = self.ota_upgrade.send_app_command("$V")
            if not success:
                self.log_callback(f"查询版本失败: {response}", "ERROR")
                return
            zone, text = read_target_zone(response or "", target)
            if zone:
                self.log_callback(
                    f"{target['label']}当前在 {zone.upper()} 套（{text or '已识别分区'}）"
                )
            elif text:
                self.log_callback(
                    f"{target['label']}版本={text}，未能从版本号看出 A/B",
                    "WARNING",
                )
            else:
                self.log_callback(
                    f"{target['label']}的 $V 字段未找到，请看完整回包",
                    "WARNING",
                )
        finally:
            self._run_ui(self._set_rollback_busy, False)

    def start_rollback_opposite(self) -> None:
        """先查当前分区，再回退到另一套。"""
        if not self.serial_comm.is_connected():
            self.log_callback("未连接，无法回退", "ERROR")
            return
        if self._rollback_busy:
            return
        target = self._current_rollback_target()
        if not self._confirm_main_rollback(target, "另一套"):
            return
        threading.Thread(
            target=self._rollback_opposite_worker,
            args=(target,),
            daemon=True,
            name="OtaRollbackOpposite",
        ).start()

    def start_rollback(self, zone: str) -> None:
        """回退当前模块到指定 A/B 分区。"""
        if not self.serial_comm.is_connected():
            self.log_callback("未连接，无法回退", "ERROR")
            return
        if self._rollback_busy:
            return
        target = self._current_rollback_target()
        try:
            cmd = build_rev_command(target["rev_id"], zone)
        except ValueError as exc:
            self.log_callback(str(exc), "ERROR")
            return
        if not self._confirm_main_rollback(target, str(zone).upper()):
            return
        threading.Thread(
            target=self._rollback_worker,
            args=(target, str(zone).upper(), cmd),
            daemon=True,
            name="OtaRollback",
        ).start()

    def _confirm_main_rollback(self, target: dict, zone_label: str) -> bool:
        """主控回退可能重启，先确认。"""
        if not target.get("may_reboot"):
            return True
        rid = target["rev_id"]
        box = QMessageBox.question(
            self.parent,
            "确认主控回退",
            f"将让主控切到「{zone_label}」套（编号 {rid}）。\n"
            "主控可能重启，连接会断开，需要重新连上再查版本。\n确定继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return box == QMessageBox.StandardButton.Yes

    def _rollback_opposite_worker(self, target: dict) -> None:
        """查当前分区后回退到另一套。"""
        self._run_ui(self._set_rollback_busy, True)
        try:
            self.log_callback(f"回退到另一套：先查{target['label']}当前分区…")
            success, response = self.ota_upgrade.send_app_command("$V")
            if not success:
                self.log_callback(f"查询版本失败: {response}", "ERROR")
                return
            zone, text = read_target_zone(response or "", target)
            if not zone:
                self.log_callback(
                    f"看不出{target['label']}当前是 A 还是 B（{text or '无版本字段'}），"
                    "请手动点「回退到 A」或「回退到 B」",
                    "ERROR",
                )
                return
            dest = opposite_zone(zone)
            cmd = build_rev_command(target["rev_id"], dest)
            self.log_callback(f"{target['label']}当前 {zone.upper()} 套（{text}），准备发 {cmd}")
            self._rollback_once(target, dest, cmd, version_before=text)
        finally:
            self._run_ui(self._set_rollback_busy, False)

    def _rollback_worker(self, target: dict, zone: str, cmd: str) -> None:
        """后台执行指定分区回退。"""
        self._run_ui(self._set_rollback_busy, True)
        try:
            success, response = self.ota_upgrade.send_app_command("$V")
            before = ""
            if success:
                _zone, before = read_target_zone(response or "", target)
                if _zone:
                    self.log_callback(f"{target['label']}回退前在 {_zone.upper()} 套（{before}）")
            self._rollback_once(target, zone, cmd, version_before=before)
        finally:
            self._run_ui(self._set_rollback_busy, False)

    def _rollback_once(
        self,
        target: dict,
        zone: str,
        cmd: str,
        *,
        version_before: str,
        record: bool = True,
        expect_switch: bool = True,
    ) -> dict:
        """发送 $REV 并复查 $V。返回 ok/result/zone/text/detail。"""
        start = time.time()
        result = {
            "ok": False,
            "result": "FAIL",
            "zone": None,
            "text": "",
            "detail": cmd,
            "all_zones": {},
        }
        self.log_callback(f"发送回退: {cmd}（{target['label']} → {zone} 套）")
        success, response = self.ota_upgrade.send_app_command(cmd)
        resp_text = str(response or "")
        disconnected = (not success) and any(
            key in resp_text for key in ("未连接", "断开", "关闭", "closed", "UNAVAILABLE")
        )
        if success and response_looks_rejected(resp_text):
            if expect_switch:
                self.log_callback(f"回退被拒绝: {resp_text}", "ERROR")
                result["detail"] = resp_text
                if record:
                    self._record_rollback(target, version_before, "", "FAIL", resp_text, start)
                return result
            self.log_callback(f"命令被拒，分区应保持原套: {resp_text}")
        elif not success and not (target.get("may_reboot") and disconnected):
            self.log_callback(f"回退发送失败: {resp_text}", "ERROR")
            result["detail"] = resp_text
            if record:
                self._record_rollback(target, version_before, "", "FAIL", resp_text, start)
            return result
        if target.get("may_reboot"):
            self.log_callback("主控可能正在重启，等待后复查版本…")
            time.sleep(3)
            self._wait_link_ready(45.0)

        after_zone, after_text, query_ok, all_zones = self._poll_rollback_zone(target, zone)
        result["zone"] = after_zone
        result["text"] = after_text
        result["all_zones"] = all_zones
        result["detail"] = after_text or resp_text or cmd
        if after_zone == zone.lower():
            self.log_callback(f"回退成功：{target['label']} 已在 {zone} 套（{after_text}）")
            result["ok"] = True
            result["result"] = "PASS"
            if record:
                self._record_rollback(target, version_before, after_text, "PASS", cmd, start)
            return result
        if not expect_switch and after_zone and after_zone != zone.lower():
            self.log_callback(
                f"同区回退后却切到了 {after_zone.upper()}（{after_text}）",
                "ERROR",
            )
            if record:
                self._record_rollback(target, version_before, after_text, "FAIL", cmd, start)
            return result
        if not expect_switch and (after_zone == zone.lower() or not after_zone):
            self.log_callback(f"{target['label']}仍在原来的 {zone} 套")
            result["ok"] = True
            result["result"] = "PASS"
            if record:
                self._record_rollback(target, version_before, after_text, "PASS", cmd, start)
            return result
        if query_ok and after_zone and after_zone != zone.lower():
            self.log_callback(
                f"回退后分区不符：期望 {zone}，实际 {after_zone.upper()}（{after_text}）",
                "ERROR",
            )
            if record:
                self._record_rollback(target, version_before, after_text, "FAIL", cmd, start)
            return result
        if target.get("may_reboot") and not self.serial_comm.is_connected():
            self.log_callback("仍未连上，本轮记为待确认", "WARNING")
            result["result"] = "待确认"
            if record:
                self._record_rollback(target, version_before, after_text, "待确认", cmd, start)
            return result
        self.log_callback(
            f"回退后未能确认分区（{after_text or resp_text or '无回包'}）",
            "WARNING",
        )
        result["result"] = "待确认"
        if record:
            self._record_rollback(
                target, version_before, after_text, "待确认", resp_text or cmd, start
            )
        return result

    def _poll_rollback_zone(
        self, target: dict, expected_zone: str
    ) -> tuple[str | None, str, bool, dict]:
        """回退后多次 $V，直到读到目标分区或次数用尽。"""
        last_text = ""
        last_zone = None
        last_all: dict = {}
        want = expected_zone.lower()
        attempts = 8 if target.get("may_reboot") else 4
        for attempt in range(1, attempts + 1):
            if self.stop_test_flag:
                return last_zone, last_text, False, last_all
            if not self.serial_comm.is_connected():
                if not self._wait_link_ready(12.0):
                    return last_zone, last_text, False, last_all
            self.log_callback(f"回退后查询版本（第 {attempt}/{attempts} 次）…")
            success, response = self.ota_upgrade.send_app_command("$V")
            if success:
                last_all = read_all_module_zones(response or "")
                zone, text = read_target_zone(response or "", target)
                last_text = text or last_text
                if zone:
                    last_zone = zone
                if zone == want:
                    return zone, text, True, last_all
                if zone:
                    self.log_callback(
                        f"{target['label']}暂为 {zone.upper()} 套，继续等待切到 {expected_zone}…"
                    )
            else:
                self.log_callback(f"查询版本失败: {response}", "WARNING")
            if attempt < attempts:
                time.sleep(2)
        return last_zone, last_text, last_zone is not None, last_all

    def _record_rollback(
        self,
        target: dict,
        version_before: str,
        version_after: str,
        result: str,
        detail: str,
        start: float,
    ) -> None:
        """写入 OTA 历史记录。"""
        try:
            self.db_manager.add_test_record(
                f"OTA回退 {target['label']}",
                target["label"],
                version_before or "",
                version_after or "",
                result,
                detail or "",
                upgrade_time=time.time() - start,
            )
        except Exception as exc:
            self.log_callback(f"回退记录未写入: {exc}", "WARNING")

    def _wait_link_ready(self, timeout_sec: float = 45.0) -> bool:
        """主控重启后等连接恢复；小屏会请求自动重连。"""
        if self.serial_comm.is_connected():
            return True
        self.log_callback("连接已断开，等待重连…")
        self._request_parent_reconnect()
        deadline = time.monotonic() + max(2.0, float(timeout_sec))
        while time.monotonic() < deadline:
            if self.stop_test_flag:
                return False
            if self.serial_comm.is_connected():
                self.log_callback("已重新连上")
                time.sleep(1.2)
                return True
            time.sleep(1.0)
            if time.monotonic() + 0.5 < deadline:
                self._request_parent_reconnect()
        return self.serial_comm.is_connected()

    def _request_parent_reconnect(self) -> None:
        """在 UI 线程请求小屏重连（串口需人工插线）。"""
        now = time.monotonic()
        last = float(getattr(self, "_reconnect_request_mono", 0.0) or 0.0)
        if last and now - last < 3.0:
            return
        self._reconnect_request_mono = now
        parent = self.parent

        def _go() -> None:
            try:
                if parent.serial_comm.is_connected():
                    return
                is_wifi = False
                if hasattr(parent, "_connection_mode_is_wifi"):
                    is_wifi = bool(parent._connection_mode_is_wifi())
                if is_wifi and hasattr(parent, "_begin_wifi_connect"):
                    parent._begin_wifi_connect(auto=True, reconnect=True)
            except Exception:
                pass

        try:
            parent.run_on_ui(_go)
        except Exception:
            pass

    def _query_all_zones(self) -> tuple[bool, str, dict]:
        """发 $V，返回是否成功、原文、各模块分区。"""
        if not self.serial_comm.is_connected() and not self._wait_link_ready(20.0):
            return False, "未连接", {}
        success, response = self.ota_upgrade.send_app_command("$V")
        text = str(response or "")
        if not success:
            return False, text, {}
        return True, text, read_all_module_zones(text)

    def _flip_target_once(self, target: dict, *, check_others: bool = True) -> dict:
        """把模块切到另一套，可选核对其它模块没变。"""
        ok, raw, before = self._query_all_zones()
        if not ok:
            return {"ok": False, "result": "FAIL", "detail": f"查询版本失败: {raw}"}
        zone, text = before.get(target["key"], (None, ""))
        if not zone:
            self.log_callback(
                f"看不出{target['label']}当前分区（{text or '无字段'}）",
                "ERROR",
            )
            return {"ok": False, "result": "FAIL", "detail": "无法识别当前分区", "before": before}
        dest = opposite_zone(zone)
        cmd = build_rev_command(target["rev_id"], dest)
        self.log_callback(
            f"{target['label']}当前 {zone.upper()} 套，切到 {dest}。全表：{format_zones_brief(before)}"
        )
        out = self._rollback_once(target, dest, cmd, version_before=text, record=True)
        after = out.get("all_zones") or {}
        if check_others and after:
            bad = unexpected_zone_changes(before, after, target["key"])
            if bad:
                names = "、".join(
                    rollback_target_by_key(k)["label"] for k in bad
                )
                self.log_callback(f"其它模块不该变：{names}", "ERROR")
                out["ok"] = False
                out["result"] = "FAIL"
                out["detail"] = f"其它模块变了: {names}"
        return out

    def _same_zone_once(self, target: dict) -> dict:
        """已经在这套再发一次同区回退。"""
        ok, raw, before = self._query_all_zones()
        if not ok:
            return {"ok": False, "result": "FAIL", "detail": f"查询版本失败: {raw}"}
        zone, text = before.get(target["key"], (None, ""))
        if not zone:
            return {"ok": False, "result": "FAIL", "detail": "无法识别当前分区"}
        dest = zone.upper()
        cmd = build_rev_command(target["rev_id"], dest)
        self.log_callback(f"{target['label']}已在 {dest} 套，再发 {cmd}")
        out = self._rollback_once(
            target, dest, cmd, version_before=text, record=True, expect_switch=False
        )
        after = out.get("all_zones") or {}
        if after:
            bad = unexpected_zone_changes(before, after, None)
            if bad:
                names = "、".join(rollback_target_by_key(k)["label"] for k in bad)
                self.log_callback(f"同区回退却改了分区：{names}", "ERROR")
                out["ok"] = False
                out["result"] = "FAIL"
        return out

    def start_repeat_rollback(self) -> None:
        """按循环次数把当前模块反复切到另一套。"""
        if not self.serial_comm.is_connected():
            self.log_callback("未连接，无法回退", "ERROR")
            return
        if self._rollback_busy:
            return
        loops = clamp_loop_count(self.loop_count_edit.text() if hasattr(self, "loop_count_edit") else 1)
        target = self._current_rollback_target()
        if not self._confirm_auto_rollback(bool(target.get("may_reboot")), loops):
            return
        self.stop_test_flag = False
        if hasattr(self, "stop_test_btn"):
            self.stop_test_btn.setEnabled(True)
        threading.Thread(
            target=self._run_repeat_flip,
            args=(target, loops, f"反复回退 {target['label']}"),
            daemon=True,
            name="OtaRollbackRepeat",
        ).start()

    def _confirm_auto_rollback(self, touches_main: bool, loops: int) -> bool:
        """自动回退若含主控，先确认可能反复重启。"""
        if not touches_main:
            return True
        box = QMessageBox.question(
            self.parent,
            "确认自动回退",
            f"将自动回退主控，共 {loops} 轮，机器可能反复重启、连接会断开。\n确定开始？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return box == QMessageBox.StandardButton.Yes

    def _run_repeat_flip(self, target: dict, loops: int, title: str) -> None:
        """反复把一个模块切到另一套。"""
        self._run_ui(self._set_rollback_busy, True)
        ok_n = 0
        times: list[float] = []
        try:
            self.log_callback(f"开始{title}，共 {loops} 轮")
            for i in range(1, loops + 1):
                if self.stop_test_flag:
                    self.log_callback("测试已停止")
                    break
                t0 = time.time()
                self.log_callback(f"—— 第 {i}/{loops} 轮 {target['label']} ——")
                out = self._flip_target_once(target, check_others=True)
                dt = time.time() - t0
                if out.get("ok"):
                    ok_n += 1
                    times.append(dt)
                    self.log_callback(f"第 {i} 轮通过，耗时 {dt:.1f}s")
                else:
                    self.log_callback(
                        f"第 {i} 轮失败: {out.get('detail') or out.get('result')}",
                        "ERROR",
                    )
            self._finish_auto_stats(title, loops, ok_n, times)
        finally:
            self._run_ui(self._set_rollback_busy, False)
            if hasattr(self, "stop_test_btn"):
                self._run_ui(self.stop_test_btn.setEnabled, False)

    def _finish_auto_stats(self, title: str, loops: int, ok_n: int, times: list[float]) -> None:
        """汇总自动回退统计并写一条历史。"""
        fail_n = max(0, loops - ok_n)
        avg = sum(times) / len(times) if times else 0.0
        self.log_callback(f"{title}结束：成功 {ok_n}/{loops}，失败 {fail_n}，平均 {avg:.1f}s")
        self._set_stats_text(f"平均时间: {avg:.1f}秒 | 成功次数: {ok_n}")
        try:
            self.db_manager.add_test_record(
                title,
                "OTA回退",
                "",
                "",
                "PASS" if ok_n == loops and ok_n > 0 else "FAIL",
                f"成功{ok_n}/{loops}，平均{avg:.1f}s",
                average_time=avg if times else None,
            )
        except Exception as exc:
            self.log_callback(f"回退汇总未写入: {exc}", "WARNING")

    def _run_periph_each(self, loops: int) -> None:
        """刀库、主轴末端、第四轴、虎钳、副控各切一次，可多轮。"""
        self._run_ui(self._set_rollback_busy, True)
        ok_n = 0
        times: list[float] = []
        periphs = [t for t in OTA_ROLLBACK_TARGETS if not t.get("may_reboot")]
        try:
            self.log_callback(
                f"开始外设各切一次，共 {loops} 轮（每轮 {len(periphs)} 个板子）"
            )
            for i in range(1, loops + 1):
                if self.stop_test_flag:
                    self.log_callback("测试已停止")
                    break
                self.log_callback(f"—— 第 {i}/{loops} 轮 外设 ——")
                t0 = time.time()
                round_ok = True
                for target in periphs:
                    if self.stop_test_flag:
                        round_ok = False
                        break
                    out = self._flip_target_once(target, check_others=True)
                    if not out.get("ok"):
                        round_ok = False
                        self.log_callback(
                            f"{target['label']}失败: {out.get('detail')}",
                            "ERROR",
                        )
                dt = time.time() - t0
                if round_ok:
                    ok_n += 1
                    times.append(dt)
                    self.log_callback(f"第 {i} 轮外设全部通过，耗时 {dt:.1f}s")
            self._finish_auto_stats("回退-外设各切一次", loops, ok_n, times)
        finally:
            self._run_ui(self._set_rollback_busy, False)
            if hasattr(self, "stop_test_btn"):
                self._run_ui(self.stop_test_btn.setEnabled, False)

    def _run_same_zone(self, loops: int) -> None:
        """主控 + 刀库：已经在这套再切一次。"""
        self._run_ui(self._set_rollback_busy, True)
        ok_n = 0
        times: list[float] = []
        main = rollback_target_by_key("main")
        mag = rollback_target_by_key("magazine_tool")
        try:
            self.log_callback(f"开始同区再切，共 {loops} 轮（主控 + 刀库）")
            for i in range(1, loops + 1):
                if self.stop_test_flag:
                    self.log_callback("测试已停止")
                    break
                t0 = time.time()
                self.log_callback(f"—— 第 {i}/{loops} 轮 同区 ——")
                a = self._same_zone_once(main)
                b = self._same_zone_once(mag)
                dt = time.time() - t0
                if a.get("ok") and b.get("ok"):
                    ok_n += 1
                    times.append(dt)
                else:
                    self.log_callback("本轮同区回退未全部通过", "ERROR")
            self._finish_auto_stats("回退-已经在这套再切一次", loops, ok_n, times)
        finally:
            self._run_ui(self._set_rollback_busy, False)
            if hasattr(self, "stop_test_btn"):
                self._run_ui(self.stop_test_btn.setEnabled, False)

    def _run_bad_commands(self) -> None:
        """扫描非法 $REV，分区应不变。"""
        self._run_ui(self._set_rollback_busy, True)
        try:
            ok, raw, before = self._query_all_zones()
            if not ok:
                self.log_callback(f"错误命令扫描前 $V 失败: {raw}", "ERROR")
                self._finish_auto_stats("回退-错误命令扫描", 1, 0, [])
                return
            self.log_callback(f"扫描前: {format_zones_brief(before)}")
            rejected = 0
            accepted_lower: list[str] = []
            for cmd in OTA_ROLLBACK_BAD_COMMANDS:
                if self.stop_test_flag:
                    break
                self.log_callback(f"发非法命令: {cmd!r}")
                success, response = self.ota_upgrade.send_app_command(cmd)
                text = str(response or "")
                if (success and response_looks_rejected(text)) or not success:
                    rejected += 1
                    self.log_callback(f"  已拒绝: {text or '无回包'}")
                else:
                    self.log_callback(f"  未拒绝（记下）: {text}", "WARNING")
            for cmd in OTA_ROLLBACK_LOWERCASE_COMMANDS:
                if self.stop_test_flag:
                    break
                self.log_callback(f"发小写分区: {cmd}")
                success, response = self.ota_upgrade.send_app_command(cmd)
                text = str(response or "")
                if success and not response_looks_rejected(text):
                    accepted_lower.append(cmd)
                    self.log_callback(f"  小写被接受: {text}", "WARNING")
                else:
                    rejected += 1
                    self.log_callback(f"  小写被拒绝: {text or '无回包'}")
            if self.serial_comm.is_connected() or self._wait_link_ready(20.0):
                ok2, raw2, after = self._query_all_zones()
            else:
                ok2, after = False, {}
            if not ok2:
                self.log_callback("扫描后无法 $V，主控可能被非法命令搞挂", "ERROR")
                self._finish_auto_stats("回退-错误命令扫描", 1, 0, [])
                return
            bad = unexpected_zone_changes(before, after, None)
            self.log_callback(f"扫描后: {format_zones_brief(after)}")
            if accepted_lower:
                self.log_callback(
                    "小写 A/B 被固件接受，请记入实测（须与大写等价）: "
                    + "、".join(accepted_lower),
                    "WARNING",
                )
            if bad:
                names = "、".join(rollback_target_by_key(k)["label"] for k in bad)
                self.log_callback(f"非法命令后分区变了: {names}", "ERROR")
                self._finish_auto_stats("回退-错误命令扫描", 1, 0, [])
                return
            self.log_callback(
                f"错误命令扫描通过：{rejected} 条被拒绝，各模块分区未变"
            )
            self._finish_auto_stats("回退-错误命令扫描", 1, 1, [0.0])
        finally:
            self._run_ui(self._set_rollback_busy, False)
            if hasattr(self, "stop_test_btn"):
                self._run_ui(self.stop_test_btn.setEnabled, False)

    def _run_after_upgrade(
        self,
        loops: int,
        upgrade_key: str,
        bin_path_a: str,
        bin_path_b: str,
    ) -> None:
        """先 AB 升级一轮再到回退目标的另一套。"""
        rev_key = UPGRADE_KEY_TO_ROLLBACK_KEY.get(upgrade_key)
        if not rev_key:
            self.log_callback(
                "当前升级目标没有对应的 $REV 编号，请换一个模块",
                "ERROR",
            )
            return
        if not bin_path_a or not bin_path_b:
            self.log_callback("先升级再回滚需要先选固件 A 和 B", "ERROR")
            return
        target = rollback_target_by_key(rev_key)
        self._run_ui(self._set_rollback_busy, True)
        ok_n = 0
        times: list[float] = []
        try:
            for i in range(1, loops + 1):
                if self.stop_test_flag:
                    self.log_callback("测试已停止")
                    break
                t0 = time.time()
                self.log_callback(f"—— 第 {i}/{loops} 轮 先升级再回滚（{target['label']}）——")
                ok, _raw, before = self._query_all_zones()
                zone0, _ = (before.get(target["key"], (None, "")) if ok else (None, ""))
                self._test_ab_area_repeated_upgrade(
                    1,
                    target_key=upgrade_key,
                    bin_path_a=bin_path_a,
                    bin_path_b=bin_path_b,
                )
                if self.stop_test_flag:
                    break
                out = self._flip_target_once(target, check_others=False)
                dt = time.time() - t0
                if out.get("ok"):
                    if zone0 and out.get("zone") == zone0:
                        ok_n += 1
                        times.append(dt)
                        self.log_callback(f"已回到升级前的 {zone0.upper()} 套")
                    elif not zone0 and out.get("ok"):
                        ok_n += 1
                        times.append(dt)
                    else:
                        self.log_callback(
                            f"回滚后分区 {out.get('zone')}，升级前是 {zone0}",
                            "WARNING",
                        )
                        ok_n += 1
                        times.append(dt)
                else:
                    self.log_callback(f"升级后回滚失败: {out.get('detail')}", "ERROR")
            self._finish_auto_stats("回退-先升级再回滚", loops, ok_n, times)
        finally:
            self._run_ui(self._set_rollback_busy, False)
            if hasattr(self, "stop_test_btn"):
                self._run_ui(self.stop_test_btn.setEnabled, False)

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
        threading.Thread(
            target=self._send_dev_boot_command,
            args=(command, dev_name),
            daemon=True,
            name="OtaDevBootCommand",
        ).start()
    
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
    
        threading.Thread(
            target=self._ymodem_transfer,
            args=(bin_path,),
            daemon=True,
            name="OtaYmodemTransfer",
        ).start()
    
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
        threading.Thread(
            target=self._detect_mode,
            daemon=True,
            name="OtaDetectMode",
        ).start()
    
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
        test_key = self.test_item_combo.currentData() or test_item
        rollback_key = self._current_rollback_target()["key"]
        auto_item = rollback_auto_item_by_key(str(test_key))
        touches_main = False
        if auto_item:
            touches_main = bool(auto_item.get("touches_main"))
            if test_key == "rev_current_flip":
                touches_main = bool(self._current_rollback_target().get("may_reboot"))
            if test_key == "rev_after_upgrade":
                touches_main = UPGRADE_KEY_TO_ROLLBACK_KEY.get(target_key) == "main"
        loops = clamp_loop_count(loop_count)
        if auto_item and not self._confirm_auto_rollback(touches_main, loops):
            self.stop_test_btn.setEnabled(False)
            return
        self._save_ota_target_pref()
        # 所有 Qt 控件值在主线程先快照；工作线程只处理普通 Python 数据。
        bin_path_a = self.bin_path_edit.text()
        bin_path_b = self.bin_path_edit_b.text()
        threading.Thread(
            target=self._execute_test,
            args=(
                test_item,
                test_key,
                loops,
                target_key,
                rollback_key,
                bin_path_a,
                bin_path_b,
            ),
            daemon=True,
            name="OtaRepeatedUpgrade",
        ).start()
    
    def _execute_test(
        self,
        test_item,
        test_key,
        loop_count,
        target_key,
        rollback_key,
        bin_path_a: str,
        bin_path_b: str,
    ):
        """执行测试的线程函数"""
        if test_key == "ab_upgrade" or test_item == "2. AB区反复升级":
            self._test_ab_area_repeated_upgrade(
                loop_count,
                target_key=target_key,
                bin_path_a=bin_path_a,
                bin_path_b=bin_path_b,
            )
            self._run_ui(self.stop_test_btn.setEnabled, False)
            return
        if test_key == "rev_current_flip":
            self._run_repeat_flip(
                rollback_target_by_key(rollback_key),
                loop_count,
                "回退-当前模块切到另一套",
            )
            return
        if test_key == "rev_main_flip":
            self._run_repeat_flip(
                rollback_target_by_key("main"),
                loop_count,
                "回退-主控切到另一套",
            )
            return
        if test_key == "rev_periph_each":
            self._run_periph_each(loop_count)
            return
        if test_key == "rev_same_zone":
            self._run_same_zone(loop_count)
            return
        if test_key == "rev_main_pingpong":
            self._run_repeat_flip(
                rollback_target_by_key("main"),
                loop_count,
                "回退-主控两套来回切",
            )
            return
        if test_key == "rev_bad_cmd":
            self._run_bad_commands()
            return
        if test_key == "rev_after_upgrade":
            self._run_after_upgrade(loop_count, target_key, bin_path_a, bin_path_b)
            return
        self.log_callback(f"未知或不支持的测试项: {test_item}", "ERROR")
        self._run_ui(self.stop_test_btn.setEnabled, False)
    
    def _test_ab_area_repeated_upgrade(
        self,
        loop_count,
        *,
        target_key=None,
        bin_path_a: str,
        bin_path_b: str,
    ):
        """测试AB区反复升级（loop_count：本次执行的 AB 切换次数）"""
        target = _target_by_key(target_key)
        target_label = target["label"]
        target_command = target["command"]
        version_field = target["version_field"]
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
