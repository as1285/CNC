"""Patch ota_upgrade.py business logic and replace create_ota_tab with Qt version."""
from __future__ import annotations

import pathlib
import re
import textwrap

ROOT = pathlib.Path(__file__).resolve().parents[1]
OTA = ROOT / "ui" / "modules" / "ota_upgrade.py"

CREATE_OTA_TAB = textwrap.dedent('''
    def create_ota_tab(self):
        """创建OTA升级标签页（上区可滚动，下区日志；分隔条可调）"""
        ota_tab = QWidget()
        self.notebook.addTab(ota_tab, "OTA升级")
        tab_layout = QVBoxLayout(ota_tab)
        tab_layout.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], 0)

        prefs = self._load_ota_ui_prefs()
        fs = int(prefs.get("log_font_size", 8))
        fs = max(8, min(20, fs))

        self.ota_splitter = QSplitter(Qt.Orientation.Vertical)
        tab_layout.addWidget(self.ota_splitter, 1)

        scroll, inner, inner_layout = make_scroll_page(self.ota_splitter)
        self.ota_splitter.addWidget(scroll)

        font_bar = QHBoxLayout()
        font_lbl = QLabel("日志字体:")
        font_lbl.setFont(ui_font(8))
        self.ota_log_font_spin = QSpinBox()
        self.ota_log_font_spin.setRange(8, 20)
        self.ota_log_font_spin.setValue(fs)
        self.ota_log_font_spin.setFont(ui_font(8))
        self.ota_log_font_spin.valueChanged.connect(self._apply_ota_log_font)
        font_bar.addWidget(font_lbl)
        font_bar.addWidget(self.ota_log_font_spin)
        font_bar.addStretch()
        inner_layout.addLayout(font_bar)

        def _ota_btn(text, slot):
            b = QPushButton(text)
            b.setFont(ui_font(8))
            b.clicked.connect(slot)
            return b

        command_frame = QVBoxLayout()
        app_row = QHBoxLayout()
        app_row.addWidget(_ota_btn("$V 查询版本", lambda: self.send_app_command("$V")))
        app_row.addWidget(_ota_btn("$REBOOT 进入Bootloader", lambda: self.send_app_command("$REBOOT")))
        app_row.addStretch()
        command_frame.addLayout(app_row)
        boot_row = QHBoxLayout()
        for txt, cmd in (
            ("0x01 主控升级", 0x01), ("0x02 副控升级", 0x02),
            ("0x03 主轴末端板升级", 0x03), ("0x04 第4轴升级", 0x04),
            ("0x05 虎钳升级", 0x05), ("0x06 刀库升级", 0x06),
            ("0xFF 停止升级", 0xFF), ("0xEE 退出Bootloader", 0xEE),
        ):
            boot_row.addWidget(_ota_btn(txt, lambda c=cmd: self.send_bootloader_command(c)))
        boot_row.addStretch()
        command_frame.addLayout(boot_row)
        inner_layout.addLayout(command_frame)

        ymodem_frame = QGridLayout()
        ymodem_frame.addWidget(QLabel("固件文件A:"), 0, 0)
        self.bin_path_edit = QLineEdit()
        self.bin_path_edit.setFont(ui_font(8))
        ymodem_frame.addWidget(self.bin_path_edit, 0, 1)
        ymodem_frame.addWidget(_ota_btn("浏览", self.select_bin_file), 0, 2)
        ymodem_frame.addWidget(QLabel("固件文件B:"), 1, 0)
        self.bin_path_edit_b = QLineEdit()
        self.bin_path_edit_b.setFont(ui_font(8))
        ymodem_frame.addWidget(self.bin_path_edit_b, 1, 1)
        ymodem_frame.addWidget(_ota_btn("浏览", lambda: self.select_bin_file(bin_type="b")), 1, 2)
        transfer_ctrl = QHBoxLayout()
        self.start_transfer_btn = _ota_btn("开始传输", self.start_ymodem_transfer)
        transfer_ctrl.addWidget(self.start_transfer_btn)
        self.transfer_percent_label = QLabel("0.0%")
        self.transfer_percent_label.setFont(ui_font(8))
        transfer_ctrl.addWidget(self.transfer_percent_label)
        transfer_ctrl.addStretch()
        ymodem_w = QWidget()
        ymodem_w.setLayout(transfer_ctrl)
        ymodem_frame.addWidget(ymodem_w, 2, 0)
        ymodem_frame.addWidget(QLabel("传输进度:"), 2, 1)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        ymodem_frame.addWidget(self.progress_bar, 2, 2)
        ymodem_frame.setColumnStretch(1, 1)
        ymodem_frame.setColumnStretch(2, 1)
        inner_layout.addLayout(ymodem_frame)

        test_frame = QGroupBox("自动化测试")
        test_grid = QGridLayout(test_frame)
        test_grid.addWidget(QLabel("测试项:"), 0, 0)
        self.test_item_combo = QComboBox()
        self.test_item_combo.setFont(ui_font(8))
        self.test_item_combo.addItems(["2. AB区反复升级"])
        test_grid.addWidget(self.test_item_combo, 0, 1)
        test_grid.addWidget(_ota_btn("执行测试", self.execute_test), 0, 2)
        self.stop_test_btn = _ota_btn("停止测试", self.stop_test)
        self.stop_test_btn.setEnabled(False)
        test_grid.addWidget(self.stop_test_btn, 0, 3)
        test_grid.addWidget(QLabel("循环次数:"), 0, 4)
        self.loop_count_edit = QLineEdit("1")
        self.loop_count_edit.setFont(ui_font(8))
        self.loop_count_edit.setMaximumWidth(60)
        test_grid.addWidget(self.loop_count_edit, 0, 5)
        test_grid.addWidget(_ota_btn("历史记录", self.show_history), 0, 6)
        test_grid.addWidget(_ota_btn("导出Excel", self.export_excel), 0, 7)
        inner_layout.addWidget(test_frame)

        self.mode_label = QLabel("当前模式: APP")
        self.mode_label.setFont(ui_font(8))
        inner_layout.addWidget(self.mode_label)
        self.stats_label = QLabel("平均时间: --秒 | 成功次数: 0")
        self.stats_label.setFont(QFont(FONT_OTA_HEADING, 8, QFont.Weight.Bold))
        self.stats_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        inner_layout.addWidget(self.stats_label)
        inner_layout.addStretch()

        log_frame = QGroupBox("日志显示")
        log_layout = QVBoxLayout(log_frame)
        log_outer, self.log_text = make_scroll_text(log_frame, read_only=False, mono_size=fs)
        log_layout.addWidget(log_outer)
        self.ota_splitter.addWidget(log_frame)
        self.ota_splitter.setStretchFactor(0, 5)
        self.ota_splitter.setStretchFactor(1, 1)
        self.ota_splitter.splitterMoved.connect(self._on_ota_splitter_moved)

        dev_boot_frame = QGroupBox("开发板进入升级模式指令")
        dev_row = QHBoxLayout(dev_boot_frame)
        for txt, cmd, name in (
            ("刀库进入升级模式", b'\\xFE\\xFE\\x06\\x01\\x0A\\xAA\\xB3\\xD7\\xFA', "刀库"),
            ("右龙门接口板进入升级模式", b'\\xFE\\xFE\\x06\\x02\\x0B\\xBB\\x2F\\xE6\\xFA', "右龙门接口板"),
            ("主轴末端板进入升级模式", b'\\xFE\\xFE\\x06\\x03\\x0C\\xCC\\xF9\\xF5\\xFA', "主轴末端板"),
            ("第四轴进入升级模式", b'\\xFE\\xFE\\x06\\x04\\x0D\\xDD\\xA4\\x85\\xFA', "第四轴"),
            ("电动虎钳进入升级模式", b'\\xFE\\xFE\\x06\\x05\\x0E\\xEE\\x81\\x94\\xFA', "电动虎钳"),
            ("副控制器进入升级模式", b'\\xFE\\xFE\\x06\\x06\\xAB\\xCD\\x08\\x5E\\xFA', "副控制器"),
        ):
            dev_row.addWidget(_ota_btn(txt, lambda c=cmd, n=name: self.send_dev_boot_command(c, n)))
        dev_row.addStretch()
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
        self.load_config()
        self.ota_upgrade.set_transfer_callback(self.update_progress)
        self._apply_ota_log_font()
''')


def patch_ota():
    text = OTA.read_text(encoding="utf-8")
    m = re.search(
        r"    def create_ota_tab\(self\):[\s\S]*?        self\._apply_ota_log_font\(\)\n",
        text,
    )
    if not m:
        raise SystemExit("create_ota_tab block not found")
    text = text[: m.start()] + CREATE_OTA_TAB.lstrip() + "\n" + text[m.end() :]
    reps = [
        ("filedialog.askopenfilename", "QFileDialog.getOpenFileName(self.parent, \"选择固件文件\", \"\", \"BIN files (*.bin);;All files (*.*)\")[0]"),
        ("filedialog.asksaveasfilename", "QFileDialog.getSaveFileName(self.parent, \"导出Excel\", \"\", \"Excel文件 (*.xlsx);;所有文件 (*.*)\")[0]"),
        ("messagebox.showerror", "QMessageBox.critical(self.parent, \"错误\","),
        ("messagebox.showinfo", "QMessageBox.information(self.parent, \"成功\","),
        ("self.bin_path_var.get()", "self.bin_path_edit.text()"),
        ("self.bin_path_var_b.get()", "self.bin_path_edit_b.text()"),
        ("self.bin_path_var.set(", "self.bin_path_edit.setText("),
        ("self.bin_path_var_b.set(", "self.bin_path_edit_b.setText("),
        ("self.mode_var.set(", "self._set_mode_text("),
        ("self.stats_var.set(", "self._set_stats_text("),
        ("self.test_item_var.get()", "self.test_item_combo.currentText()"),
        ("self.loop_count_var.get()", "self.loop_count_edit.text()"),
        ("self.start_transfer_btn.config(state=tk.DISABLED)", "self.start_transfer_btn.setEnabled(False)"),
        ("self.start_transfer_btn.config(state=tk.NORMAL)", "self.start_transfer_btn.setEnabled(True)"),
        ("self.stop_test_btn.config(state=tk.NORMAL)", "self.stop_test_btn.setEnabled(True)"),
        ("self.stop_test_btn.config(state=tk.DISABLED)", "self.stop_test_btn.setEnabled(False)"),
        ("self.progress_var.set(p)", "self.progress_bar.setValue(int(p))"),
        ("self.transfer_percent_var.set(", "self.transfer_percent_label.setText("),
        ("self.parent.run_on_ui(lambda p=progress: self._set_progress_ui(p))", "self.parent.run_on_ui(lambda p=progress: self._set_progress_ui(p))"),
    ]
    for a, b in reps:
        text = text.replace(a, b)
    show_hist = '''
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

'''
    m2 = re.search(
        r"    def show_history\(self\):[\s\S]*?tree_frame\.grid_columnconfigure\(0, weight=1\)\n",
        text,
    )
    if m2:
        text = text[: m2.start()] + show_hist + text[m2.end() :]
    OTA.write_text(text, encoding="utf-8")
    print("patched ota_upgrade.py")


if __name__ == "__main__":
    patch_ota()
