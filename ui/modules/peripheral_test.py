"""外设测试：经主控发 M 码 / 实时字节，联调各外设，右侧显示解析后的测试结果。

挂载：主窗口顶层「外设测试」。左侧子页，右侧共用「测试结果」框。
发令走 ``_send_command_async``，与主控队列/实时协议同一条总线（不是单板直连）。

子页（左栏顺序）：
- 主轴：紧松刀、启停、转速阶梯/倍率自动、主轴原理回归
- 刀库：内层「刀库控制 / 对刀设置 / RFID」；控制页含刀库原理回归
- 对刀参数：``$T`` 解析、刀库坐标粘贴/快照还原（``utils.tool_setting_snapshot``）
- 虎钳：松紧、虎钳原理回归
- 第四轴：使能、点动、往返丢步、第四轴原理回归
- 副控：排渣螺杆多场景（启停/换向/阶梯/并发/堵转）与原理回归
- 辅助：喷淋、吹渣、照明、风扇等，对照 MS 位

「单板测试」由 ``single_board_test.py`` 挂在本页 notebook 下，走另一套 CRC/帧格式。
切走外设页时会停自动循环，避免后台继续发令。
"""
import re
import threading
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.qt_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE, make_scroll_page, make_scroll_text, tune_push_button

# 从 $T 等回包原始字节中抓取 Grbl 风格 $N=value。
# 值必须严格匹配数值 token，避免把同一缓冲里紧挨着的其它帧（如 0x06 载荷「R」、CRC、FA）吃进「数值」导致 0.153R 类乱码。
_TOOL_SETTING_DOLLAR_LINE_RE = re.compile(
    rb"\$([0-9]{1,4})\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
)
# 对刀页粘贴块行：与 utils.magazine_coords 一致
_TOOL_SETTING_BATCH_LINE_RE = re.compile(
    r"(?m)^\s*\$([0-9]{1,4})\s*=\s*([^\r\n#]+?)\s*$"
)

def parse_dollar_param_lines_from_controller_rx(rx: bytes) -> dict[int, str]:
    """解析固件回显中的 ``$200=…``、``$210=…`` 等行，返回参号→字符串值（后者覆盖前者）。"""
    out: dict[int, str] = {}
    if not rx:
        return out

    def _ascii_hex_to_bytes(data: bytes) -> bytes | None:
        """将整段 ASCII 十六进制文本解码为原始字节。"""
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        compact = "".join(text.split())
        if not compact or len(compact) % 2 != 0:
            return None
        if not all(c in "0123456789ABCDEFabcdef" for c in compact):
            return None
        try:
            decoded = bytes.fromhex(compact)
        except ValueError:
            return None
        return decoded if decoded and decoded != data else None

    def _embedded_ascii_hex_blobs(data: bytes) -> list[bytes]:
        """从混合文本中提取连续 ASCII 十六进制字节块。"""
        try:
            text = data.decode("utf-8", errors="ignore")
        except Exception:
            return []
        blobs: list[bytes] = []
        # gRPC 测试结果里可能是「响应(ASCII):」等文字 + 大段 "3C 52 ..."
        # 不能要求整段文本都是 HEX，只抽取足够长的连续十六进制字节串。
        for m in re.finditer(
            r"(?:(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?![0-9A-Fa-f])[\s\r\n]+){8,}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])",
            text,
        ):
            compact = "".join(m.group(0).split())
            if len(compact) % 2 != 0:
                continue
            try:
                decoded = bytes.fromhex(compact)
            except ValueError:
                continue
            if decoded and decoded != data and decoded not in blobs:
                blobs.append(decoded)
        return blobs

    candidates: list[bytes] = []
    queue = [rx]
    while queue:
        candidate = queue.pop(0)
        if not candidate or candidate in candidates:
            continue
        candidates.append(candidate)
        decoded = _ascii_hex_to_bytes(candidate)
        if decoded and decoded not in candidates:
            queue.append(decoded)
        for decoded_blob in _embedded_ascii_hex_blobs(candidate):
            if decoded_blob and decoded_blob not in candidates:
                queue.append(decoded_blob)
        for payload in _rfid_frame_payloads(candidate):
            if payload and payload not in candidates:
                queue.append(payload)

    for candidate in candidates:
        for m in _TOOL_SETTING_DOLLAR_LINE_RE.finditer(candidate):
            try:
                n = int(m.group(1))
            except ValueError:
                continue
            val = m.group(2).decode("utf-8", errors="replace").strip()
            out[n] = val
    return out


def _rfid_frame_payloads(data: bytes) -> list[bytes]:
    """从 FE FE...FA 帧提取载荷（供 $ 参数回显解析）。"""
    payloads: list[bytes] = []
    i = 0
    while i + 8 <= len(data):
        start = data.find(b"\xFE\xFE", i)
        if start < 0:
            break
        if start + 8 > len(data):
            break
        length = data[start + 4]
        payload_start = start + 5
        frame_end = payload_start + length + 3
        if frame_end > len(data):
            break
        if data[frame_end - 1] == 0xFA:
            payloads.append(data[payload_start : payload_start + length])
        i = frame_end
    return payloads


def _tool_setting_magazine_rows(start_param: int, orientation: str) -> list[tuple[int, str, str]]:
    """对刀仪参数：$210–$227（竖）、$228–$245（横），默认值取自内置刀库坐标表。"""
    from utils.magazine_coords import DEFAULT_MAGAZINE_COORDS, magazine_slot_xyz

    names = ("1号刀", "2号刀", "3号刀", "4号刀", "5号刀", "对刀仪")
    rows: list[tuple[int, str, str]] = []
    for slot, name in enumerate(names):
        xyz = magazine_slot_xyz(DEFAULT_MAGAZINE_COORDS, start_param, slot)
        p = start_param + slot * 3
        for axis, v in zip("XYZ", xyz):
            rows.append((p, f"刀库{orientation}·{name}{axis}坐标", f"{v:.3f}"))
            p += 1
    return rows


class PeripheralTestModule:
    """外设测试页：主轴、刀库、虎钳、第四轴、副控与辅助设备联调。"""

    def __init__(self, parent, notebook, send_command, log):
        """初始化外设测试页的依赖、控件引用和自动测试状态。"""
        self.parent = parent
        self.notebook = notebook
        self.send_command = send_command
        self.log = log
        self.peripheral_notebook = None
        self.result_text = None
        self._door_auto_stop = threading.Event()
        self._door_auto_stop.set()
        self._door_auto_thread = None
        self._probe_auto_stop = threading.Event()
        self._probe_auto_stop.set()
        self._probe_auto_thread = None
        self._tool_change_auto_stop = threading.Event()
        self._tool_change_auto_stop.set()
        self._tool_change_auto_thread = None
        self._tool_setting_entries: dict[int, QLineEdit] = {}
        # 对刀设置（由生产测试迁入）：刀位 XYZ 标签 + 重置/回零
        self._ts_zero_positions: dict[str, tuple[float, float, float]] = {}
        self._ts_coord_labels: dict[str, QLabel] = {}
        self._ts_current_tool_combo: QComboBox | None = None
        self._peripheral_tab = None
        self._peripheral_splitter = None
        self._magazine_inner_tabs = None
        self._rfid_write_tool_checks: list[QCheckBox] = []
        for i in range(1, 6):
            cb = QCheckBox(f"T{i}")
            cb.setChecked(i == 1)
            self._rfid_write_tool_checks.append(cb)
        self._rfid_t = QLineEdit("1")
        self._rfid_c = QLineEdit("1")
        self._rfid_a = QLineEdit("90")
        self._rfid_bd = QLineEdit("3.175")
        self._rfid_hd = QLineEdit("3.175")
        self._rfid_sd = QLineEdit("3.175")
        self._rfid_p = QLineEdit("0.5")
        self._rfid_bl = QLineEdit("10")
        self._rfid_sl = QLineEdit("20")
        self._rfid_o = QLineEdit("50")
        self._rfid_f = QLineEdit("3")
        self._rfid_u = QLineEdit("6000")
        self._rfid_write_line_edit = QLineEdit()
        self._rfid_verify_rounds = QLineEdit("1")
        self._rfid_verify_reads = QLineEdit("3")
        self._rfid_verify_stop = threading.Event()
        self._rfid_verify_stop.set()
        self._rfid_verify_thread = None
        self._probe_auto_repeat_count = QLineEdit("0")
        self._spindle_auto_stop = threading.Event()
        self._spindle_auto_stop.set()
        self._spindle_auto_thread = None
        self._spindle_auto_repeat_count = QLineEdit("0")
        self._spindle_speed_auto_stop = threading.Event()
        self._spindle_speed_auto_stop.set()
        self._spindle_speed_auto_thread = None
        self._unclamp_pulse_auto_stop = threading.Event()
        self._unclamp_pulse_auto_stop.set()
        self._unclamp_pulse_auto_thread = None
        self._unclamp_pulse_timeout_sec = QLineEdit("120")
        self._unclamp_pulse_timeout_label = QLabel("松刀超时(s):")
        # 主轴页统一自动测试：原理回归 / 刀柄 / 探针 / 转速场景
        self._spindle_page_auto_kind = QComboBox()
        self._spindle_page_auto_kind.addItem("原理回归", "principle")
        self._spindle_page_auto_kind.addItem("刀柄紧松刀", "holder")
        self._spindle_page_auto_kind.addItem("松刀26000上限", "unclamp26000")
        self._spindle_page_auto_kind.addItem("探针升降", "probe")
        self._spindle_speed_list_edit = QLineEdit("1000,3000,6000,10000")
        self._spindle_speed_hold_ms = QLineEdit("2000")
        self._spindle_speed_gap_ms = QLineEdit("500")
        self._spindle_speed_rounds = QLineEdit("1")
        self._spindle_speed_xy_enable = QCheckBox("同步XYZ往返")
        self._spindle_speed_xy_enable.setChecked(True)
        self._spindle_speed_xy_enable.setToolTip(
            "倍率扫描(队列/实时)：每档倍率后走 XYZ 相对路径，"
            "运动中可观测主轴倍率与加工速率(FS)"
        )
        self._spindle_speed_xy_step = QLineEdit("5")
        self._spindle_speed_xy_feed = QLineEdit("2000")
        self._chip_screw_auto_stop = threading.Event()
        self._chip_screw_auto_stop.set()
        self._chip_screw_auto_thread = None
        self._chip_screw_auto_interval_ms = QLineEdit("500")
        self._chip_screw_auto_repeat_count = QLineEdit("2")
        self._chip_screw_auto_scenario = QComboBox()
        self._chip_screw_auto_checks: dict[str, QCheckBox] = {
            "front": QCheckBox("前"),
            "left": QCheckBox("左"),
            "right": QCheckBox("右"),
        }
        for cb in self._chip_screw_auto_checks.values():
            cb.setChecked(True)
        self._chip_stall_auto_stop = threading.Event()
        self._chip_stall_auto_stop.set()
        self._chip_stall_auto_thread = None
        self._chip_stall_mode = QComboBox()
        self._chip_stall_checks: dict[str, QCheckBox] = {
            "front": QCheckBox("前"),
            "left": QCheckBox("左"),
            "right": QCheckBox("右"),
        }
        for cb in self._chip_stall_checks.values():
            cb.setChecked(True)
        self._aux_auto_stop = threading.Event()
        self._aux_auto_stop.set()
        self._aux_auto_thread = None
        self._aux_auto_interval_ms = QLineEdit("2000")
        self._aux_auto_repeat_count = QLineEdit("10")
        self._vise_auto_stop = threading.Event()
        self._vise_auto_stop.set()
        self._vise_auto_thread = None
        self._vise_auto_interval_ms = QLineEdit("3000")
        self._vise_auto_repeat_count = QLineEdit("0")
        self._fa_aging_stop = threading.Event()
        self._fa_aging_stop.set()
        self._peri_principle_stop = threading.Event()
        self._peri_principle_stop.set()
        self._peri_principle_thread = None
        self._fa_aging_thread = None
        self._fa_aging_step = QLineEdit("5")
        self._fa_aging_feed = QLineEdit("20000")
        self._fa_aging_rounds = QLineEdit("1000")
        self._fa_aging_dwell_ms = QLineEdit("50")
        self._fa_aging_lost_tol = QLineEdit("0.05")
        self._fa_aging_check_lost = QCheckBox("检查丢步")
        self._fa_aging_check_lost.setChecked(True)
        self._fa_aging_check_lost.setToolTip(
            "每轮 A+/A- 到位后读 MPos.A 比对；超差记入丢步统计，默认继续运动"
        )
        self._fa_aging_fail_on_lost = QCheckBox("丢步即停")
        self._fa_aging_fail_on_lost.setChecked(False)
        self._fa_aging_fail_on_lost.setToolTip("勾选后首次超差立即停止；默认不勾选，记数后继续")
        self._fa_aging_xy_enable = QCheckBox("同步XY往返")
        self._fa_aging_xy_enable.setChecked(False)
        self._fa_aging_xy_step = QLineEdit("5")
        self._fa_aging_xy_feed = QLineEdit("2000")
        self._tool_change_auto_checks: list[QCheckBox] = []
        for i in range(0, 6):
            cb = QCheckBox(f"T{i}")
            cb.setChecked(i == 1)
            self._tool_change_auto_checks.append(cb)
        self._tool_change_auto_interval_ms = QLineEdit("39000")
        self._tool_change_auto_repeat_count = QLineEdit("1")

    def _apply_peripheral_result_sash(self, retry: int = 0) -> None:
        """首次显示后调整外设测试左右分隔条比例。"""
        splitter = getattr(self, "_peripheral_splitter", None)
        if splitter is None:
            return
        tw = splitter.width()
        if tw <= 1 and retry < 30:
            self.parent.schedule_ui(100, lambda: self._apply_peripheral_result_sash(retry + 1))
            return
        if tw <= 1:
            return
        min_right = 520
        right_w = max(min_right, int(tw * 0.55))
        left_w = max(int(tw * 0.38), tw - right_w)
        splitter.setSizes([left_w, right_w])

    def _on_main_tab_changed(self, _index: int) -> None:
        """切换到外设测试页时重新应用结果区分隔比例，并按需空闲预取子页。"""
        if self._peripheral_tab is None:
            return
        if self.notebook.currentWidget() is self._peripheral_tab:
            self._apply_peripheral_result_sash()
            sched = getattr(self.parent, "schedule_ui", None)
            if callable(sched) and not getattr(self, "_peripheral_prefetch_started", False):
                self._peripheral_prefetch_started = True
                sched(200, self._prefetch_next_peripheral_sub_tab)

    def _send_show_result(self, cmd: str) -> None:
        """按钮发令：右侧测试结果写出「发送了什么 / 返回了什么」。"""
        rt = getattr(self, "result_text", None)
        ui_ctx = (rt, False) if rt is not None else None
        self.send_command(
            cmd, quick_debug_ui=True, ui_context=ui_ctx, clear_result=True
        )

    def _pbtn(self, text, slot, small=True, max_width=0, min_width=0):
        """创建外设页统一样式按钮并绑定回调。"""
        b = QPushButton(text)
        if small:
            tune_push_button(b, role="compact")
        else:
            tune_push_button(b, role="default")
        if min_width > 0:
            b.setMinimumWidth(int(min_width))
        if max_width > 0:
            b.setMaximumWidth(int(max_width))
        b.clicked.connect(lambda checked=False: slot())
        return b

    def _scroll_tab(self, title, page=None):
        """创建带滚动区域的外设子标签页；page 已存在时填入占位页。"""
        tab = page if page is not None else QWidget()
        if page is None:
            self.peripheral_notebook.addTab(tab, title)
        scroll, inner, lay = make_scroll_page(tab)
        tab_layout = QVBoxLayout(tab)
        tab_layout.setContentsMargins(0, 0, 0, 0)
        tab_layout.addWidget(scroll)
        return inner, lay

    def _scroll_into(self, page: QWidget):
        """给已有页套滚动区，供刀库等内层子页使用。"""
        scroll, inner, lay = make_scroll_page(page)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(scroll)
        return inner, lay

    def create_peripheral_tab(self):
        """创建外设测试标签页"""
        self._peripheral_tab = QWidget()
        self.notebook.addTab(self._peripheral_tab, "外设测试")
        outer = QHBoxLayout(self._peripheral_tab)
        outer.setContentsMargins(PAD_PAGE[0], PAD_PAGE[1], PAD_PAGE[0], PAD_PAGE[1])

        self._peripheral_splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(self._peripheral_splitter)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(2, 2, 2, 2)
        left_layout.setSpacing(4)
        self.peripheral_notebook = QTabWidget()
        self.peripheral_notebook.setDocumentMode(True)
        left_layout.addWidget(self.peripheral_notebook)
        self._peripheral_splitter.addWidget(left)

        right = QGroupBox("测试结果")
        right_layout = QVBoxLayout(right)
        rt_outer, self.result_text = make_scroll_text(
            right, height_lines=30, read_only=False, pin_scroll_top=True
        )
        right_layout.addWidget(rt_outer)
        self._peripheral_splitter.addWidget(right)
        self._peripheral_splitter.setStretchFactor(0, 3)
        self._peripheral_splitter.setStretchFactor(1, 5)

        self.notebook.currentChanged.connect(self._on_main_tab_changed)
        self.parent.schedule_ui(200, self._apply_peripheral_result_sash)

        self._peripheral_sub_builders = [
            ("主轴控制", self.create_spindle_tab),
            ("刀库测试", self.create_tool_changer_tab),
            ("对刀参数", self.create_tool_setting_tab),
            ("虎钳", self.create_vise_tab),
            ("第四轴", self.create_fourth_axis_tab),
            ("副控制器", self.create_subcontroller_tab),
            ("辅助设备", self.create_auxiliary_tab),
        ]
        self._peripheral_sub_built: set[int] = set()
        for title, _builder in self._peripheral_sub_builders:
            self.peripheral_notebook.addTab(QWidget(), title)
        self.peripheral_notebook.currentChanged.connect(
            self._ensure_peripheral_sub_tab_built
        )
        self._ensure_peripheral_sub_tab_built(self.peripheral_notebook.currentIndex())

    def _ensure_peripheral_sub_tab_built(self, index: int) -> None:
        """首次切换到外设子页时再构建控件。"""
        builders = getattr(self, "_peripheral_sub_builders", None)
        if not builders or index < 0 or index >= len(builders):
            return
        built = getattr(self, "_peripheral_sub_built", None)
        if built is None:
            self._peripheral_sub_built = built = set()
        if index in built:
            return
        page = self.peripheral_notebook.widget(index)
        if page is None:
            return
        built.add(index)
        _title, builder = builders[index]
        builder(page)

    def _prefetch_next_peripheral_sub_tab(self) -> None:
        """空闲时构建下一个外设子页，避免只在点击时才建导致首点卡顿。"""
        builders = getattr(self, "_peripheral_sub_builders", None)
        if not builders:
            return
        built = getattr(self, "_peripheral_sub_built", set())
        for index in range(len(builders)):
            if index not in built:
                self._ensure_peripheral_sub_tab_built(index)
                sched = getattr(self.parent, "schedule_ui", None)
                if callable(sched) and index + 1 < len(builders):
                    sched(16, self._prefetch_next_peripheral_sub_tab)
                return

    def _fill_spindle_speed_combo(self) -> None:
        """主轴页首次构建时再填转速场景项。"""
        if self._spindle_page_auto_kind.count() > 3:
            return
        from utils.spindle_speed_auto import SCENARIO_META as SPINDLE_SPEED_META

        for sid, title, _h in SPINDLE_SPEED_META:
            self._spindle_page_auto_kind.addItem(f"转速·{title}", f"speed:{sid}")
        idx = self._spindle_page_auto_kind.findData("principle")
        if idx >= 0:
            self._spindle_page_auto_kind.setCurrentIndex(idx)

    def _fill_chip_auger_combos(self) -> None:
        """副控页首次构建时再填排渣场景与堵转模式。"""
        from utils.chip_auger_auto_scenarios import SCENARIO_META
        from utils.chip_auger_stall_test import STALL_MODE_META

        if self._chip_screw_auto_scenario.count() == 0:
            for sid, title, _hint in SCENARIO_META:
                self._chip_screw_auto_scenario.addItem(title, sid)
            idx = self._chip_screw_auto_scenario.findData("full_suite")
            if idx >= 0:
                self._chip_screw_auto_scenario.setCurrentIndex(idx)
        if self._chip_stall_mode.count() == 0:
            for mid, title, _hint in STALL_MODE_META:
                self._chip_stall_mode.addItem(title, mid)

    def _btn_grid(
        self,
        items,
        *,
        cols: int = 3,
        max_width: int = 88,
        byte_payload: bool = False,
    ) -> QGridLayout:
        """按按钮配置生成外设指令网格。"""
        grid = QGridLayout()
        grid.setHorizontalSpacing(3)
        grid.setVerticalSpacing(3)
        for i, (text, cmd) in enumerate(items):
            r, c = divmod(i, cols)
            if byte_payload:
                slot = lambda b=cmd: self.send_command(bytes([b]))
            else:
                slot = lambda cmd=cmd: self.send_command(cmd)
            grid.addWidget(self._pbtn(text, slot, max_width=max_width), r, c)
        return grid

    def create_auxiliary_tab(self, page=None):
        """创建喷淋、吹渣和其他辅助设备控制页。"""
        _inner, tab_layout = self._scroll_tab("辅助设备", page)
        tab_layout.setSpacing(4)
        tab_layout.setContentsMargins(4, 4, 4, 4)

        def _compact_group(title: str, items, cols: int, max_width: int) -> QGroupBox:
            """按列数铺按钮网格，做成紧凑分组框。"""
            group = QGroupBox(title)
            group.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum
            )
            group_l = QVBoxLayout(group)
            group_l.setContentsMargins(4, 8, 4, 4)
            group_l.setSpacing(2)
            group_l.addLayout(self._btn_grid(items, cols=cols, max_width=max_width))
            return group

        # 第一行：喷淋 / 吹渣 / 其它；第二行：状态灯 / 主轴灯，避免挤进右侧结果区
        row = QHBoxLayout()
        row.setSpacing(4)
        row.setAlignment(Qt.AlignmentFlag.AlignTop)
        row.addWidget(
            _compact_group(
                "喷淋",
                (("左喷淋开", "M7"), ("右喷淋开", "M8"), ("喷淋关", "M9")),
                3,
                72,
            )
        )
        row.addWidget(
            _compact_group(
                "吹渣",
                (
                    ("前吹渣开", "M104"),
                    ("中吹渣开", "M105"),
                    ("后吹渣开", "M106"),
                    ("吹渣关", "M107"),
                ),
                4,
                72,
            )
        )
        row.addWidget(
            _compact_group(
                "其他",
                (
                    ("风扇开", "M102"),
                    ("风扇关", "M103"),
                    ("吸盘开", "M125"),
                    ("吸盘关", "M126"),
                    ("照明开", "M138"),
                    ("照明关", "M139"),
                ),
                3,
                64,
            )
        )
        row.addStretch(1)
        tab_layout.addLayout(row)

        light_row = QHBoxLayout()
        light_row.setSpacing(4)
        light_row.setAlignment(Qt.AlignmentFlag.AlignTop)
        light_row.addWidget(
            _compact_group(
                "状态灯",
                (
                    ("红 M244", "M244"),
                    ("蓝 M245", "M245"),
                    ("绿 M246", "M246"),
                ),
                3,
                72,
            )
        )
        light_row.addWidget(
            _compact_group(
                "主轴灯",
                (("开 M247", "M247"), ("关 M248", "M248")),
                2,
                72,
            )
        )
        light_row.addStretch(1)
        tab_layout.addLayout(light_row)

        auto_gb = QGroupBox("自动测试")
        auto_gb.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        auto_l = QVBoxLayout(auto_gb)
        auto_l.setContentsMargins(4, 8, 4, 4)
        auto_l.setSpacing(2)
        auto_hint = QLabel(
            "每轮：喷淋开→关、吹渣开→关、风扇/吸盘/照明开→关、状态灯红→蓝→绿、主轴灯开→关。"
        )
        auto_hint.setWordWrap(True)
        auto_l.addWidget(auto_hint)
        auto_row = QHBoxLayout()
        auto_row.setSpacing(4)
        auto_row.addWidget(QLabel("间隔(ms):"))
        self._aux_auto_interval_ms.setMaximumWidth(72)
        auto_row.addWidget(self._aux_auto_interval_ms)
        auto_row.addWidget(QLabel("次数:"))
        self._aux_auto_repeat_count.setMaximumWidth(72)
        auto_row.addWidget(self._aux_auto_repeat_count)
        auto_row.addWidget(self._pbtn("开始", self._start_aux_auto_test, max_width=52))
        auto_row.addWidget(self._pbtn("停止", self._stop_aux_auto_test, max_width=52))
        auto_row.addStretch(1)
        auto_l.addLayout(auto_row)
        tab_layout.addWidget(auto_gb)
        self._add_principle_bar(tab_layout, "aux", compact=True)
        tab_layout.addStretch(1)

    def create_vise_tab(self, page=None):
        """创建虎钳队列指令和实时指令测试页。"""
        _inner, layout = self._scroll_tab("虎钳", page)
        tip = QLabel("左侧队列为 M 字（0x01）；右侧实时为单字节（0x04），使用「实时消息序号」。")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        row = QHBoxLayout()
        row.setSpacing(8)
        qf = QGroupBox("队列指令（消息 ID 0x01）")
        ql = QVBoxLayout(qf)
        ql.setContentsMargins(6, 10, 6, 6)
        ql.addLayout(
            self._btn_grid(
                (
                    ("虎钳松开 (M241)", "M241"),
                    ("虎钳加紧 (M242)", "M242"),
                    ("虎钳停止 (M243)", "M243"),
                ),
                cols=2,
                max_width=96,
            )
        )
        rf = QGroupBox("实时指令（消息 ID 0x04，载荷单字节）")
        rl = QVBoxLayout(rf)
        rl.setContentsMargins(6, 10, 6, 6)
        rl.addLayout(
            self._btn_grid(
                (("虎钳松开", 0xE4), ("虎钳加紧", 0xE5), ("虎钳停止", 0xE6)),
                cols=2,
                max_width=72,
                byte_payload=True,
            )
        )
        row.addWidget(qf)
        row.addWidget(rf)
        layout.addLayout(row)

        auto_gb = QGroupBox("队列自动测试")
        auto_l = QVBoxLayout(auto_gb)
        auto_l.setContentsMargins(6, 10, 6, 6)
        auto_l.setSpacing(4)
        auto_hint = QLabel(
            "按 MS.VCS 发反向指令（松开M241 / 夹紧M242）并计时；"
            "VCS=6 初始静止或固件无该位时直接发令，不等待 0/1。"
            "指令交替间隔可手动设置（默认 3 秒）。"
        )
        auto_hint.setFont(QFont(FONT_UI_SMALL, 9))
        auto_hint.setWordWrap(True)
        auto_l.addWidget(auto_hint)
        auto_row = QHBoxLayout()
        auto_row.setSpacing(6)
        auto_row.addWidget(QLabel("间隔(ms):"))
        self._vise_auto_interval_ms.setMaximumWidth(72)
        auto_row.addWidget(self._vise_auto_interval_ms)
        auto_row.addWidget(QLabel("次数(0=无限):"))
        self._vise_auto_repeat_count.setMaximumWidth(72)
        auto_row.addWidget(self._vise_auto_repeat_count)
        auto_row.addWidget(self._pbtn("开始", self._start_vise_auto_test, max_width=52))
        auto_row.addWidget(self._pbtn("停止", self._stop_vise_auto_test, max_width=52))
        auto_row.addStretch(1)
        auto_l.addLayout(auto_row)
        layout.addWidget(auto_gb)
        self._add_principle_bar(layout, "vise")

    def create_tool_changer_tab(self, page=None):
        """刀库测试：内层「刀库控制 / 对刀设置 / RFID」。"""
        tab = page if page is not None else QWidget()
        if page is None:
            self.peripheral_notebook.addTab(tab, "刀库测试")
        shell = QVBoxLayout(tab)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        inner_nb = QTabWidget()
        inner_nb.setDocumentMode(True)
        self._magazine_inner_tabs = inner_nb
        shell.addWidget(inner_nb)

        ctrl_page = QWidget()
        inner_nb.addTab(ctrl_page, "刀库控制")
        _inner, lay = self._scroll_into(ctrl_page)
        self._fill_magazine_control_page(lay)
        self._add_principle_bar(lay, "magazine")
        lay.addStretch()

        ts_page = QWidget()
        inner_nb.addTab(ts_page, "对刀设置")
        _i2, lay2 = self._scroll_into(ts_page)
        lay2.addWidget(self._build_tool_setting_group())
        lay2.addStretch()

        rfid_page = QWidget()
        inner_nb.addTab(rfid_page, "RFID")
        _i3, lay3 = self._scroll_into(rfid_page)
        lay3.addWidget(self._build_rfid_write_group())
        lay3.addStretch()
        self._sync_rfid_write_line_from_fields()

    def _fill_magazine_control_page(self, lay: QVBoxLayout) -> None:
        """刀库控制：换刀/门控/读信息 + 开门关门与反复换刀自动测。"""
        tc = QGroupBox("刀库控制")
        tc_l = QVBoxLayout(tc)
        tc_l.setContentsMargins(8, 12, 8, 8)
        tc_l.setSpacing(4)
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        row1.addWidget(QLabel("刀号:"))
        self.tool_number_entry = QLineEdit("1")
        self.tool_number_entry.setMaximumWidth(56)
        row1.addWidget(self.tool_number_entry)
        row1.addWidget(self._pbtn("换刀", self.change_tool, max_width=52))
        row1.addWidget(self._pbtn("还刀", self.return_tool, max_width=52))
        row1.addWidget(self._pbtn("对刀", lambda: self.send_command("M124"), max_width=52))
        row1.addStretch()
        tc_l.addLayout(row1)
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        for t, c in (
            ("开门", "M117"),
            ("关门", "M118"),
            ("获取刀库信息", "$T"),
            ("读取全部刀信息", "$A"),
            ("重置刀库舵机零位", "M123"),
        ):
            row2.addWidget(self._pbtn(t, lambda cmd=c: self.send_command(cmd)))
        row2.addStretch()
        tc_l.addLayout(row2)
        lay.addWidget(tc)

        auto = QGroupBox("自动测")
        auto_l = QVBoxLayout(auto)
        auto_l.setContentsMargins(8, 12, 8, 8)
        auto_l.setSpacing(4)
        door = QHBoxLayout()
        door.setSpacing(6)
        self._door_auto_repeat_count = QLineEdit("0")
        self._door_auto_repeat_count.setMaximumWidth(56)
        door.addWidget(QLabel("开门关门 次数(0=无限):"))
        door.addWidget(self._door_auto_repeat_count)
        door.addWidget(self._pbtn("开始", self._start_door_open_close_auto_test, max_width=52))
        door.addWidget(self._pbtn("停止", self._stop_door_open_close_auto_test, max_width=52))
        door.addStretch(1)
        auto_l.addLayout(door)

        tool_chg = QHBoxLayout()
        tool_chg.setSpacing(6)
        tool_chg.addWidget(QLabel("反复换刀"))
        tool_chg.addWidget(QLabel("刀号:"))
        for cb in self._tool_change_auto_checks:
            tool_chg.addWidget(cb)
        tool_chg.addWidget(QLabel("间隔(ms):"))
        self._tool_change_auto_interval_ms.setMinimumWidth(72)
        self._tool_change_auto_interval_ms.setMaximumWidth(88)
        tool_chg.addWidget(self._tool_change_auto_interval_ms)
        tool_chg.addWidget(QLabel("次数:"))
        self._tool_change_auto_repeat_count.setMinimumWidth(40)
        self._tool_change_auto_repeat_count.setMaximumWidth(56)
        tool_chg.addWidget(self._tool_change_auto_repeat_count)
        tool_chg.addWidget(self._pbtn("开始", self._start_tool_change_auto_test, max_width=52))
        tool_chg.addWidget(self._pbtn("停止", self._stop_tool_change_auto_test, max_width=52))
        tool_chg.addStretch(1)
        auto_l.addLayout(tool_chg)
        lay.addWidget(auto)

    def _build_rfid_write_group(self) -> QGroupBox:
        """RFID：按刀号写指令行，并可写入读回校验。"""
        rfid_frame = QGroupBox("RFID 数据写入")
        rfid_l = QVBoxLayout(rfid_frame)
        rfid_l.setContentsMargins(8, 12, 8, 8)
        rfid_l.setSpacing(4)

        rfid_tools = QHBoxLayout()
        rfid_tools.setSpacing(6)
        rfid_tools.addWidget(QLabel("写入刀号:"))
        for cb in self._rfid_write_tool_checks:
            rfid_tools.addWidget(cb)
        rfid_tools.addStretch(1)
        rfid_l.addLayout(rfid_tools)

        param_grid = QGridLayout()
        param_grid.setHorizontalSpacing(6)
        param_grid.setVerticalSpacing(4)
        param_specs = (
            (0, 0, "T 刀类", self._rfid_t, 64),
            (0, 1, "C 涂层", self._rfid_c, 64),
            (0, 2, "A 角度", self._rfid_a, 64),
            (0, 3, "BD 刀刃直径", self._rfid_bd, 72),
            (0, 4, "HD 刀柄直径", self._rfid_hd, 72),
            (0, 5, "SD 刀肩直径", self._rfid_sd, 72),
            (1, 0, "P 螺距", self._rfid_p, 64),
            (1, 1, "BL 刃长", self._rfid_bl, 64),
            (1, 2, "SL 刀肩长", self._rfid_sl, 64),
            (1, 3, "O 总长", self._rfid_o, 64),
            (1, 4, "F 刃数", self._rfid_f, 64),
            (1, 5, "U 使用时间", self._rfid_u, 72),
        )
        for r, c, lab, edit, w in param_specs:
            cell = QWidget()
            cell_l = QVBoxLayout(cell)
            cell_l.setContentsMargins(0, 0, 0, 0)
            cell_l.setSpacing(2)
            lbl = QLabel(lab)
            lbl.setFont(QFont(FONT_UI_SMALL, 9))
            edit.setMaximumWidth(w)
            cell_l.addWidget(lbl)
            cell_l.addWidget(edit)
            param_grid.addWidget(cell, r, c)
        rfid_l.addLayout(param_grid)

        rfid_l.addWidget(QLabel("当前指令行:"))
        self._rfid_write_line_edit.setFont(QFont(FONT_MONO, 9))
        self._rfid_write_line_edit.setReadOnly(False)
        self._rfid_write_line_edit.setPlaceholderText(
            "可直接手动修改；点「从参数生成」才用上方参数覆盖"
        )
        self._rfid_write_line_edit.setToolTip(
            "写入/校验默认使用本行原文；仅点「从参数生成」时才会用上方参数重写。"
        )
        rfid_l.addWidget(self._rfid_write_line_edit)

        rfid_btn_row = QHBoxLayout()
        rfid_btn_row.setSpacing(4)
        rfid_btn_row.addWidget(self._pbtn("从参数生成", self._sync_rfid_write_line_from_fields))
        rfid_btn_row.addWidget(self._pbtn("RFID数据写入", self._send_rfid_data_write))
        rfid_btn_row.addSpacing(8)
        rfid_btn_row.addWidget(QLabel("校验轮数:"))
        self._rfid_verify_rounds.setMaximumWidth(40)
        rfid_btn_row.addWidget(self._rfid_verify_rounds)
        rfid_btn_row.addWidget(QLabel("每轮读:"))
        self._rfid_verify_reads.setMaximumWidth(40)
        rfid_btn_row.addWidget(self._rfid_verify_reads)
        rfid_btn_row.addWidget(
            self._pbtn("写入读回校验", self._start_rfid_write_verify, max_width=88)
        )
        rfid_btn_row.addWidget(
            self._pbtn("停止校验", self._stop_rfid_write_verify, max_width=64)
        )
        rfid_btn_row.addStretch(1)
        rfid_l.addLayout(rfid_btn_row)
        tip_v = QLabel(
            "勾选 T1–T5，写入/校验按刀号依次 $200=N 后写指令行。"
            "当前指令行可直接改（N 会按勾选刀号替换）；"
            "「从参数生成」才会用上方参数覆盖。"
            "写入读回校验：$200=N → 写指令行 → $A 读回比对。"
        )
        tip_v.setFont(QFont(FONT_UI_SMALL, 9))
        tip_v.setWordWrap(True)
        rfid_l.addWidget(tip_v)
        return rfid_frame

    # ----- 对刀设置（由生产测试 → 刀库迁入）-----
    def _build_tool_setting_group(self) -> QWidget:
        """对刀设置：读取 $T、设刀号、松紧刀、对刀仪与 T1–T5 重置/回零。"""
        gb = QWidget()
        gl = QVBoxLayout(gb)
        gl.setContentsMargins(4, 4, 4, 4)
        gl.setSpacing(4)

        tip = QLabel("读取 $T 刷新坐标；回零先开门，再 XY、后 Z（刀位 Z 为零位+30）。")
        tip.setWordWrap(True)
        tip.setFont(QFont(FONT_UI_SMALL, 9))
        gl.addWidget(tip)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        bar.addWidget(self._pbtn("读取刀库信息", self._ts_read_knife))
        bar.addWidget(QLabel("当前刀号:"))
        self._ts_current_tool_combo = QComboBox()
        self._ts_current_tool_combo.addItems(["T0", "T1", "T2", "T3", "T4", "T5"])
        self._ts_current_tool_combo.setCurrentText("T1")
        self._ts_current_tool_combo.setMaximumWidth(72)
        bar.addWidget(self._ts_current_tool_combo)
        bar.addWidget(self._pbtn("设置", self._ts_set_current_tool, max_width=52))
        bar.addWidget(self._pbtn("松刀", lambda: self.send_command("M234"), max_width=52))
        bar.addWidget(self._pbtn("紧刀", lambda: self.send_command("M233"), max_width=52))
        bar.addStretch()
        gl.addLayout(bar)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        self._ts_coord_labels["tool_setting"] = QLabel("对刀仪 X: Y: Z:")
        self._ts_coord_labels["tool_setting"].setFont(QFont(FONT_MONO, 9))
        grid.addWidget(self._ts_coord_labels["tool_setting"], 0, 0)
        grid.addWidget(self._pbtn("重置零位", self._ts_reset_tool_setting), 0, 1)
        grid.addWidget(
            self._pbtn("回零", lambda: self._ts_go_zero("tool_setting"), max_width=52),
            0,
            2,
        )

        slot_params = {
            1: (("$228", "$229", "$230"), ("$210", "$211", "$212")),
            2: (("$231", "$232", "$233"), ("$213", "$214", "$215")),
            3: (("$234", "$235", "$236"), ("$216", "$217", "$218")),
            4: (("$237", "$238", "$239"), ("$219", "$220", "$221")),
            5: (("$240", "$241", "$242"), ("$222", "$223", "$224")),
        }
        for slot in range(1, 6):
            key = f"T{slot}"
            self._ts_coord_labels[key] = QLabel(f"{key} X: Y: Z:")
            self._ts_coord_labels[key].setFont(QFont(FONT_MONO, 9))
            horiz, vert = slot_params[slot]
            row = slot
            grid.addWidget(self._ts_coord_labels[key], row, 0)
            grid.addWidget(
                self._pbtn(
                    "重置零位",
                    lambda s=slot, h=horiz, v=vert: self._ts_reset_t_slot(s, h, v),
                ),
                row,
                1,
            )
            grid.addWidget(
                self._pbtn("回零", lambda k=key: self._ts_go_zero(k), max_width=52),
                row,
                2,
            )
        grid.setColumnStretch(0, 1)
        gl.addLayout(grid)
        return gb

    def _ts_read_knife(self) -> None:
        """请求 $T 回包；解析在 schedule_tool_setting_from_t_response 中回填坐标。"""
        self.send_command("$T")

    def _ts_set_current_tool(self) -> None:
        """把下拉框选中的刀号写成 $200。"""
        if self._ts_current_tool_combo is None:
            return
        try:
            n = int(self._ts_current_tool_combo.currentText().strip("T"))
        except ValueError:
            return
        self.send_command(f"$200={n}")
        self.log(f"对刀设置: 已发送当前刀号 $200={n}", "INFO")

    def _ts_reset_tool_setting(self) -> None:
        """用当前机械坐标覆写对刀仪零点参数。"""
        from common.state import machstate
        x, y, z = machstate.mpos_x, machstate.mpos_y, machstate.mpos_z
        self._ts_zero_positions["tool_setting"] = (x, y, z)
        self._ts_coord_labels["tool_setting"].setText(f"对刀仪 X:{x} Y:{y} Z:{z}")
        params = ("$243", "$244", "$245") if machstate.knife_magazine_orientation == 0 else ("$225", "$226", "$227")
        for p, v in zip(params, (x, y, z)):
            self.send_command(f"{p}={v}")

    def _ts_reset_t_slot(self, slot: int, horiz: tuple[str, str, str], vert: tuple[str, str, str]) -> None:
        """用当前机械坐标覆写指定刀位的刀库坐标参数。"""
        from common.state import machstate
        x, y, z = machstate.mpos_x, machstate.mpos_y, machstate.mpos_z
        key = f"T{slot}"
        self._ts_zero_positions[key] = (x, y, z)
        self._ts_coord_labels[key].setText(f"{key} X:{x} Y:{y} Z:{z}")
        params = horiz if machstate.knife_magazine_orientation == 0 else vert
        for p, v in zip(params, (x, y, z)):
            self.send_command(f"{p}={v}")

    def _ts_go_zero(self, key: str) -> None:
        """先开门，再按已缓存坐标走到对刀仪或刀位上方。"""
        pos = self._ts_zero_positions.get(key)
        if pos is None:
            QMessageBox.warning(self.parent, "提示", "请先点击读取刀库信息获取坐标")
            return
        x, y, z = pos
        move_z = z if key == "tool_setting" else z + 30
        self.send_command("M117")
        # 先 XY 到位，再降 Z，避免斜插撞刀库
        self.send_command(f"G53 G90 G1 X{x:.4f} Y{y:.4f} F1000")
        self.send_command(f"G53 G90 G1 Z{move_z:.4f} F1000")
        self.log(
            f"对刀设置: 先 XY 再 Z 到 {key} 零位上方 "
            f"X{x:.4f} Y{y:.4f} → Z{move_z:.4f}",
            "INFO",
        )

    def _ts_apply_coords_from_mapping(self, mapping: dict[int, str]) -> None:
        """从 $T 回显的 $210–$245 计算各槽 XYZ，更新对刀设置坐标标签与缓存。"""
        try:
            coords = {p: float(v) for p, v in mapping.items() if 210 <= p <= 245}
        except ValueError:
            return
        if not coords:
            return
        from common.state import machstate
        start = 228 if machstate.knife_magazine_orientation == 0 else 210
        keys = ("T1", "T2", "T3", "T4", "T5", "tool_setting")
        for slot, key in enumerate(keys):
            p = start + slot * 3
            if p not in coords or p + 1 not in coords or p + 2 not in coords:
                continue
            x, y, z = coords[p], coords[p + 1], coords[p + 2]
            self._ts_zero_positions[key] = (x, y, z)
            label = self._ts_coord_labels.get(key)
            if label is not None:
                label.setText(f"{key.replace('tool_setting', '对刀仪')} X:{x} Y:{y} Z:{z}")

    def create_spindle_tab(self, page=None):
        """创建主轴、刀柄、探针和倍率控制测试页。"""
        self._fill_spindle_speed_combo()
        _inner, lay = self._scroll_tab("主轴控制", page)

        sc = QGroupBox("主轴控制")
        sc_l = QVBoxLayout(sc)
        sc_l.setContentsMargins(8, 14, 8, 8)
        sc_l.setSpacing(6)

        speed_row = QHBoxLayout()
        speed_row.setSpacing(6)
        self.spindle_speed_entry = QLineEdit("100")
        self.spindle_speed_entry.setMaximumWidth(80)
        speed_row.addWidget(QLabel("转速:"))
        speed_row.addWidget(self.spindle_speed_entry)
        speed_row.addSpacing(8)
        speed_row.addWidget(self._pbtn("正转", self.spindle_forward, max_width=52))
        speed_row.addWidget(self._pbtn("反转", self.spindle_reverse, max_width=52))
        speed_row.addWidget(self._pbtn("停止", lambda: self.send_command("M05"), max_width=52))
        speed_row.addStretch(1)
        sc_l.addLayout(speed_row)

        fan_row = QHBoxLayout()
        fan_row.setSpacing(6)
        self._spindle_fan_pct = QLineEdit("100")
        self._spindle_fan_pct.setMaximumWidth(56)
        fan_row.addWidget(QLabel("风扇转速(%):"))
        fan_row.addWidget(self._spindle_fan_pct)
        fan_row.addSpacing(8)
        fan_row.addWidget(
            self._pbtn(
                "主轴风扇开",
                lambda: self._chip_screw_speed_open(108, self._spindle_fan_pct),
                max_width=72,
            )
        )
        fan_row.addWidget(self._pbtn("风扇关", lambda: self.send_command("M110"), max_width=52))
        fan_row.addStretch(1)
        sc_l.addLayout(fan_row)

        holder_gb = QGroupBox("刀柄")
        holder_g = QGridLayout(holder_gb)
        holder_g.setContentsMargins(8, 14, 8, 8)
        holder_g.setHorizontalSpacing(10)
        holder_g.setVerticalSpacing(6)
        holder_g.addWidget(QLabel("队列 (0x01)"), 0, 0)
        holder_g.addWidget(
            self._pbtn("紧刀 (M233)", lambda: self.send_command("M233"), small=False, min_width=108),
            0,
            1,
        )
        holder_g.addWidget(
            self._pbtn("松刀 (M234)", lambda: self.send_command("M234"), small=False, min_width=108),
            0,
            2,
        )
        holder_g.addWidget(QLabel("实时 (0x04)"), 1, 0)
        holder_g.addWidget(
            self._pbtn("紧刀", lambda: self.send_command(bytes([0xD8])), small=False, min_width=80),
            1,
            1,
        )
        holder_g.addWidget(
            self._pbtn("松刀", lambda: self.send_command(bytes([0xD9])), small=False, min_width=80),
            1,
            2,
        )
        holder_g.setColumnStretch(3, 1)
        sc_l.addWidget(holder_gb, alignment=Qt.AlignmentFlag.AlignLeft)
        sc_l.addStretch(1)
        lay.addWidget(sc)

        probe_ctrl = QGroupBox("探针控制")
        probe_ctrl_l = QVBoxLayout(probe_ctrl)
        probe_ctrl_l.setContentsMargins(8, 14, 8, 8)
        probe_ctrl_l.setSpacing(6)
        pc_row = QHBoxLayout()
        pc_row.setSpacing(6)
        pc_row.addWidget(self._pbtn("探针上移", lambda: self.send_command("M121"), max_width=64))
        pc_row.addWidget(self._pbtn("探针下移", lambda: self.send_command("M122"), max_width=64))
        pc_row.addStretch(1)
        probe_ctrl_l.addLayout(pc_row)
        lay.addWidget(probe_ctrl)

        auto_gb = QGroupBox("自动测试（原理回归 / 刀柄 / 探针 / 主轴转速）")
        auto_l = QVBoxLayout(auto_gb)
        auto_l.setContentsMargins(8, 14, 8, 8)
        auto_l.setSpacing(4)
        self._spindle_page_auto_hint = QLabel("")
        self._spindle_page_auto_hint.setFont(QFont(FONT_UI_SMALL, 9))
        self._spindle_page_auto_hint.setWordWrap(True)
        auto_l.addWidget(self._spindle_page_auto_hint)

        kind_row = QHBoxLayout()
        kind_row.setSpacing(6)
        kind_row.addWidget(QLabel("类型:"))
        self._spindle_page_auto_kind.setMinimumWidth(160)
        kind_row.addWidget(self._spindle_page_auto_kind)
        kind_row.addWidget(QLabel("次数/轮次(刀柄探针0=无限):"))
        self._spindle_auto_repeat_count.setMaximumWidth(56)
        self._probe_auto_repeat_count.setMaximumWidth(56)
        self._spindle_speed_rounds.setMaximumWidth(56)
        # 三个编辑框叠在同一位置语义：按类型切换可见；共用布局用容器
        self._spindle_page_count_stack_host = QWidget()
        count_h = QHBoxLayout(self._spindle_page_count_stack_host)
        count_h.setContentsMargins(0, 0, 0, 0)
        count_h.setSpacing(0)
        count_h.addWidget(self._spindle_auto_repeat_count)
        count_h.addWidget(self._probe_auto_repeat_count)
        count_h.addWidget(self._spindle_speed_rounds)
        kind_row.addWidget(self._spindle_page_count_stack_host)
        kind_row.addWidget(self._unclamp_pulse_timeout_label)
        self._unclamp_pulse_timeout_sec.setMaximumWidth(52)
        self._unclamp_pulse_timeout_sec.setToolTip(
            "「松刀26000上限」专项：等待 MS.CM=0 的最长时间；"
            "脉冲路径需台架屏蔽松刀限位"
        )
        kind_row.addWidget(self._unclamp_pulse_timeout_sec)
        kind_row.addWidget(self._pbtn("开始", self._start_spindle_page_auto_test, max_width=52))
        kind_row.addWidget(self._pbtn("停止", self._stop_spindle_page_auto_test, max_width=52))
        kind_row.addStretch(1)
        auto_l.addLayout(kind_row)

        self._spindle_speed_params_host = QWidget()
        ss_l = QVBoxLayout(self._spindle_speed_params_host)
        ss_l.setContentsMargins(0, 0, 0, 0)
        ss_l.setSpacing(4)
        ss_row1 = QHBoxLayout()
        ss_row1.setSpacing(6)
        ss_row1.addWidget(QLabel("转速列表:"))
        self._spindle_speed_list_edit.setMinimumWidth(180)
        self._spindle_speed_list_edit.setToolTip("转速阶梯用，逗号分隔")
        ss_row1.addWidget(self._spindle_speed_list_edit)
        ss_row1.addWidget(QLabel("保持(ms):"))
        self._spindle_speed_hold_ms.setMaximumWidth(64)
        ss_row1.addWidget(self._spindle_speed_hold_ms)
        ss_row1.addWidget(QLabel("间隔(ms):"))
        self._spindle_speed_gap_ms.setMaximumWidth(64)
        ss_row1.addWidget(self._spindle_speed_gap_ms)
        ss_row1.addStretch(1)
        ss_l.addLayout(ss_row1)
        self._spindle_speed_xy_row_host = QWidget()
        ss_row_xy = QHBoxLayout(self._spindle_speed_xy_row_host)
        ss_row_xy.setContentsMargins(0, 0, 0, 0)
        ss_row_xy.setSpacing(6)
        ss_row_xy.addWidget(self._spindle_speed_xy_enable)
        ss_row_xy.addWidget(QLabel("ΔXY(mm):"))
        self._spindle_speed_xy_step.setMaximumWidth(48)
        self._spindle_speed_xy_step.setToolTip("每档倍率后 XYZ 路径的 XY 步长")
        ss_row_xy.addWidget(self._spindle_speed_xy_step)
        ss_row_xy.addWidget(QLabel("ΔZ:"))
        self._spindle_speed_z_step = QLineEdit("5")
        self._spindle_speed_z_step.setMaximumWidth(48)
        self._spindle_speed_z_step.setToolTip("每档倍率后 Z 相对步长；留空或与 XY 相同")
        ss_row_xy.addWidget(self._spindle_speed_z_step)
        ss_row_xy.addWidget(QLabel("F:"))
        self._spindle_speed_xy_feed.setMaximumWidth(64)
        self._spindle_speed_xy_feed.setToolTip("XYZ 往返进给 mm/min")
        ss_row_xy.addWidget(self._spindle_speed_xy_feed)
        ss_row_xy.addStretch(1)
        ss_l.addWidget(self._spindle_speed_xy_row_host)
        tip_ss = QLabel(
            "转速类：发令后校验状态 |M:|/|S:|（指令值，非实测转速）；"
            "启停随机 100～18000；阶梯用转速列表；"
            "倍率用 M225–232 / 0xD0–D7，每档后 XYZ 往返（观测倍率/进给）；结束后 M05。"
        )
        tip_ss.setFont(QFont(FONT_UI_SMALL, 9))
        tip_ss.setWordWrap(True)
        ss_l.addWidget(tip_ss)
        auto_l.addWidget(self._spindle_speed_params_host)

        self._spindle_page_auto_kind.currentIndexChanged.connect(
            self._on_spindle_page_auto_kind_changed
        )
        self._on_spindle_page_auto_kind_changed()
        lay.addWidget(auto_gb)

        ov = QGroupBox("倍率协议")
        ov_l = QVBoxLayout(ov)
        ov_l.setContentsMargins(8, 14, 8, 8)
        ov_l.setSpacing(4)
        ov_l.addWidget(QLabel("进给倍率 (M200–M215 / 0xC0–0xCF):"))

        feed_hdr = QHBoxLayout()
        feed_hdr.setSpacing(8)
        feed_hdr.addWidget(QLabel("队列 (0x01)"))
        feed_hdr.addWidget(QLabel("实时 (0x04，单字节)"))
        feed_hdr.addStretch(1)
        ov_l.addLayout(feed_hdr)

        feed_row = QHBoxLayout()
        feed_row.setSpacing(8)
        feed_q = QGridLayout()
        feed_q.setContentsMargins(0, 0, 0, 0)
        feed_q.setSpacing(2)
        feed_rt = QGridLayout()
        feed_rt.setContentsMargins(0, 0, 0, 0)
        feed_rt.setSpacing(2)
        for i, pct in enumerate(range(0, 151, 10)):
            mc = 200 + pct // 10
            r, c = divmod(i, 8)
            b = QPushButton(f"{pct}%")
            tune_push_button(b, role="compact")
            b.setMaximumWidth(52)
            b.clicked.connect(lambda checked=False, m=mc: self.send_command(f"M{m}"))
            feed_q.addWidget(b, r, c)
            hx = 0xC0 + pct // 10
            br = QPushButton(f"{pct}%")
            tune_push_button(br, role="compact")
            br.setMaximumWidth(52)
            br.clicked.connect(lambda checked=False, byte=hx: self.send_command(bytes([byte])))
            feed_rt.addWidget(br, r, c)
        feed_q_host = QWidget()
        feed_q_host.setLayout(feed_q)
        feed_rt_host = QWidget()
        feed_rt_host.setLayout(feed_rt)
        feed_row.addWidget(feed_q_host, alignment=Qt.AlignmentFlag.AlignLeft)
        feed_row.addWidget(feed_rt_host, alignment=Qt.AlignmentFlag.AlignLeft)
        feed_row.addStretch(1)
        ov_l.addLayout(feed_row)

        ov_l.addWidget(QLabel("主轴转速倍率 (M225–M232 / 0xD0–0xD7):"))
        spin_hdr = QHBoxLayout()
        spin_hdr.setSpacing(8)
        spin_hdr.addWidget(QLabel("队列 (0x01)"))
        spin_hdr.addWidget(QLabel("实时 (0x04，单字节)"))
        spin_hdr.addStretch(1)
        ov_l.addLayout(spin_hdr)

        spin_row = QHBoxLayout()
        spin_row.setSpacing(8)
        spin_q = QHBoxLayout()
        spin_q.setContentsMargins(0, 0, 0, 0)
        spin_q.setSpacing(2)
        spin_rt = QHBoxLayout()
        spin_rt.setContentsMargins(0, 0, 0, 0)
        spin_rt.setSpacing(2)
        for pct in range(50, 121, 10):
            mc = 225 + (pct - 50) // 10
            bq = QPushButton(f"{pct}%")
            tune_push_button(bq, role="compact")
            bq.setMaximumWidth(52)
            bq.clicked.connect(lambda checked=False, m=mc: self.send_command(f"M{m}"))
            spin_q.addWidget(bq)
            hx = 0xD0 + (pct - 50) // 10
            br = QPushButton(f"{pct}%")
            tune_push_button(br, role="compact")
            br.setMaximumWidth(52)
            br.clicked.connect(lambda checked=False, byte=hx: self.send_command(bytes([byte])))
            spin_rt.addWidget(br)
        spin_q_host = QWidget()
        spin_q_host.setLayout(spin_q)
        spin_rt_host = QWidget()
        spin_rt_host.setLayout(spin_rt)
        spin_row.addWidget(spin_q_host, alignment=Qt.AlignmentFlag.AlignLeft)
        spin_row.addWidget(spin_rt_host, alignment=Qt.AlignmentFlag.AlignLeft)
        spin_row.addStretch(1)
        ov_l.addLayout(spin_row)
        lay.addWidget(ov)
        lay.addStretch()

    def create_fourth_axis_tab(self, page=None):
        """外设：第四轴快速正反往返，核对 MPos.A 检查丢步。"""
        _inner, lay = self._scroll_tab("第四轴", page)

        tip = QLabel(
            "A 轴一圈 = 360°。快速 A±步长往返；开启「检查丢步」时等 Idle 且位置稳定后"
            "再读 MPos.A，超差记入统计并默认继续（可勾选「丢步即停」）。轮次 0=无限。"
        )
        tip.setFont(QFont(FONT_UI_SMALL, 9))
        tip.setWordWrap(True)
        lay.addWidget(tip)

        manual = QGroupBox("第四轴控制")
        ml = QVBoxLayout(manual)
        ml.setContentsMargins(8, 14, 8, 8)
        row = QHBoxLayout()
        row.addWidget(self._pbtn("A轴回零($HA)", lambda: self._send_show_result("$HA"), max_width=110))
        row.addWidget(
            self._pbtn(
                "正转一步",
                lambda: self._send_show_result(
                    f"G91 G1 A{(self._fa_aging_step.text() or '5').strip() or '5'} "
                    f"F{(self._fa_aging_feed.text() or '20000').strip() or '20000'}"
                ),
                max_width=80,
            )
        )
        row.addWidget(
            self._pbtn(
                "反转一步",
                lambda: self._send_show_result(
                    f"G91 G1 A-{(self._fa_aging_step.text() or '5').strip() or '5'} "
                    f"F{(self._fa_aging_feed.text() or '20000').strip() or '20000'}"
                ),
                max_width=80,
            )
        )
        row.addStretch(1)
        ml.addLayout(row)
        lay.addWidget(manual)

        aging = QGroupBox("第四轴快速往返 / 丢步检查")
        al = QVBoxLayout(aging)
        al.setContentsMargins(8, 14, 8, 8)
        al.setSpacing(6)
        r1 = QHBoxLayout()
        r1.addWidget(QLabel("步长(°):"))
        self._fa_aging_step.setMaximumWidth(64)
        self._fa_aging_step.setToolTip("小步长+高 F 更易暴露丢步；一圈=360")
        r1.addWidget(self._fa_aging_step)
        r1.addWidget(QLabel("F(°/min):"))
        self._fa_aging_feed.setMaximumWidth(72)
        r1.addWidget(self._fa_aging_feed)
        r1.addWidget(QLabel("轮次:"))
        self._fa_aging_rounds.setMaximumWidth(56)
        r1.addWidget(self._fa_aging_rounds)
        r1.addWidget(QLabel("保持(ms):"))
        self._fa_aging_dwell_ms.setMaximumWidth(56)
        r1.addWidget(self._fa_aging_dwell_ms)
        r1.addStretch(1)
        al.addLayout(r1)
        r_tol = QHBoxLayout()
        r_tol.addWidget(self._fa_aging_check_lost)
        r_tol.addWidget(self._fa_aging_fail_on_lost)
        r_tol.addWidget(QLabel("容差(°):"))
        self._fa_aging_lost_tol.setMaximumWidth(56)
        self._fa_aging_lost_tol.setToolTip("往返回到起点允许误差，默认 0.05°")
        r_tol.addWidget(self._fa_aging_lost_tol)
        r_tol.addStretch(1)
        al.addLayout(r_tol)
        r2 = QHBoxLayout()
        r2.addWidget(self._fa_aging_xy_enable)
        r2.addWidget(QLabel("ΔXY(mm):"))
        self._fa_aging_xy_step.setMaximumWidth(48)
        r2.addWidget(self._fa_aging_xy_step)
        r2.addWidget(QLabel("Fxy:"))
        self._fa_aging_xy_feed.setMaximumWidth(64)
        r2.addWidget(self._fa_aging_xy_feed)
        r2.addWidget(self._pbtn("开始", self._start_fourth_axis_aging, max_width=52))
        r2.addWidget(self._pbtn("停止", self._stop_fourth_axis_aging, max_width=52))
        r2.addStretch(1)
        al.addLayout(r2)
        lay.addWidget(aging)
        self._add_principle_bar(lay, "fourth_axis")
        lay.addStretch(1)

    def _add_principle_bar(
        self, lay: QVBoxLayout, module_id: str, *, compact: bool = False
    ) -> None:
        """各外设子页统一「原理回归」条。"""
        from utils.peripheral_principle_auto import MODULE_META as PERI_PRINCIPLE_META

        title, hint = PERI_PRINCIPLE_META.get(
            module_id, (f"{module_id}原理回归", "对照固件关键路径做 PASS/FAIL 汇总。")
        )
        gb = QGroupBox(title)
        gb.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        gl = QVBoxLayout(gb)
        if compact:
            gl.setContentsMargins(4, 8, 4, 4)
            gl.setSpacing(2)
        else:
            gl.setContentsMargins(8, 14, 8, 8)
            gl.setSpacing(4)
        tip = QLabel(hint)
        tip.setWordWrap(True)
        gl.addWidget(tip)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(
            self._pbtn(
                "开始回归",
                lambda mid=module_id: self._start_peripheral_principle(mid),
                max_width=72,
            )
        )
        row.addWidget(
            self._pbtn("停止", self._stop_peripheral_principle, max_width=52)
        )
        row.addStretch(1)
        gl.addLayout(row)
        lay.addWidget(gb)

    def _stop_peripheral_principle(self) -> None:
        """停止外设原理回归。"""
        self._peri_principle_stop.set()
        self.log("外设原理回归: 已请求停止", "INFO")

    def _start_peripheral_principle(self, module_id: str) -> None:
        """启动指定外设模块的原理回归。"""
        from utils.peripheral_principle_auto import MODULE_META as PERI_PRINCIPLE_META
        from utils.peripheral_principle_auto import run_peripheral_principle

        mid = (module_id or "").strip()
        if mid not in PERI_PRINCIPLE_META:
            self.log(f"未知原理回归模块: {mid}", "WARNING")
            return
        if (
            self._peri_principle_thread is not None
            and self._peri_principle_thread.is_alive()
        ):
            self.log("外设原理回归已在运行中", "WARNING")
            return
        title, _h = PERI_PRINCIPLE_META[mid]
        ui_ctx = self._peripheral_result_ui_context()
        tw = ui_ctx[0] if ui_ctx else None
        if tw is not None:
            self.parent._clear_text_widget_safe(tw)
            self.parent.insert_test_result_block(
                tw, f"=== {title}（对照 stm32Grbl）===\n\n"
            )

        self._peri_principle_stop.clear()
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=4)

        def stop_wait(sec: float) -> bool:
            """等待停止事件或超时，供原理回归中断。"""
            return self._peri_principle_stop.wait(sec)

        def send(cmd: str | bytes) -> object:
            """同步下发原理回归指令。"""
            return self.parent.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

        def query_status() -> str | None:
            """查询实时状态并解码为文本。"""
            try:
                resp = self.parent.send_command(
                    "?", quick_debug_ui=False, log_level="DEBUG"
                )
            except Exception:
                return None
            if isinstance(resp, (bytes, bytearray)):
                from core.wifi_wire import format_wifi_response_text

                text = format_wifi_response_text(bytes(resp))
                return text or bytes(resp).decode("utf-8", errors="replace")
            return str(resp) if resp is not None else None

        def wait_ms(bit: int, targets: tuple[int, ...], timeout: float) -> float:
            """轮询直至指定 MS 位落到目标值。"""
            return self._wait_for_ms_bit_in(
                bit, targets, self._peri_principle_stop, timeout_sec=timeout
            )

        def fetch_dollar_map() -> dict[int, float]:
            """从设备或对刀输入框收集 $T 参数映射。"""
            from utils.peripheral_principle_auto import fetch_t_dollar_map_from_device

            out = fetch_t_dollar_map_from_device(
                lambda cmd: self.parent.send_command(
                    cmd, quick_debug_ui=False, log_level="INFO"
                ),
                stop_wait,
                retries=3,
                interval_sec=1.2,
            )
            # 回退：已填在对刀输入框的值
            if len(out) < 3:
                for p, entry in self._tool_setting_entries.items():
                    try:
                        out[int(p)] = float((entry.text() or "").strip())
                    except (TypeError, ValueError):
                        continue
            return out

        def log_line(msg: str) -> None:
            """把原理回归日志写入主日志和结果区。"""
            text = str(msg or "").rstrip()
            if not text:
                return
            self.log(f"{title}: {text}", "INFO")
            append_line(f"{text}\n")
            if text.startswith("──") or text.startswith("开始") or text.startswith("OK") or text.startswith("NG"):
                flush_lines()

        kwargs: dict = {
            "send": send,
            "log": log_line,
            "stop_wait": stop_wait,
            "query_status": query_status,
            "query_ms_bit": self._query_ms_bit,
            "wait_ms_bit": wait_ms,
        }
        if mid == "tool_setting":
            kwargs["fetch_dollar_map"] = fetch_dollar_map
            kwargs.pop("query_ms_bit", None)
            kwargs.pop("wait_ms_bit", None)
        elif mid == "fourth_axis":
            try:
                kwargs["step_deg"] = float(
                    (self._fa_aging_step.text() or "5").strip()
                )
            except ValueError:
                kwargs["step_deg"] = 5.0
            try:
                kwargs["feed"] = float(
                    (self._fa_aging_feed.text() or "2000").strip()
                )
            except ValueError:
                kwargs["feed"] = 2000.0
            kwargs.pop("wait_ms_bit", None)
        elif mid in ("aux", "chip_auger"):
            kwargs.pop("wait_ms_bit", None)

        def worker() -> None:
            """后台执行外设原理回归并回写汇总。"""
            try:
                report = run_peripheral_principle(mid, **kwargs)
                flush_lines()
                level = "INFO" if report.ok else "WARNING"
                self.log(f"{title}结束: {report.summary()}", level)
                if tw is not None:
                    lines = "\n".join(
                        f"  {m:4}  {n}: {d}" for n, m, d in report.rows
                    )
                    self.parent.insert_test_result_block(
                        tw,
                        f"\n=== {title}结束: {report.summary()} ===\n{lines}\n",
                    )
            except Exception as e:
                self.log(f"{title}异常: {e}", "ERROR")
            finally:
                self._peri_principle_stop.set()
                if self._peri_principle_thread is threading.current_thread():
                    self._peri_principle_thread = None

        self._peri_principle_thread = threading.Thread(
            target=worker, daemon=True, name=f"PeriPrinciple-{mid}"
        )
        self._peri_principle_thread.start()
        self.log(f"{title}已启动", "INFO")

    def _stop_fourth_axis_aging(self) -> None:
        """停止外设页第四轴老化。"""
        self._fa_aging_stop.set()
        self.log("第四轴老化: 已请求停止", "INFO")

    def _start_fourth_axis_aging(self) -> None:
        """外设页启动第四轴快速往返，并按 MPos.A 检查丢步。"""
        from utils.fourth_axis_aging import run_fourth_axis_aging

        if (
            self._fa_aging_thread is not None
            and self._fa_aging_thread.is_alive()
        ):
            self.log("第四轴老化已在运行中", "WARNING")
            return
        try:
            step = float((self._fa_aging_step.text() or "5").strip())
        except ValueError:
            self.log("第四轴老化: 步长无效，须为数字", "WARNING")
            return
        if abs(step) < 1e-6:
            self.log("第四轴老化: 步长不能为 0", "WARNING")
            return
        step = abs(step)
        try:
            feed = float((self._fa_aging_feed.text() or "20000").strip())
        except ValueError:
            feed = 20000.0
        try:
            rounds = int(float((self._fa_aging_rounds.text() or "1000").strip()))
        except ValueError:
            rounds = 1000
        try:
            dwell_ms = int(float((self._fa_aging_dwell_ms.text() or "50").strip()))
        except ValueError:
            dwell_ms = 50
        try:
            lost_tol = float((self._fa_aging_lost_tol.text() or "0.05").strip())
        except ValueError:
            lost_tol = 0.05
        try:
            xy_step = float((self._fa_aging_xy_step.text() or "5").strip())
        except ValueError:
            xy_step = 5.0
        try:
            xy_feed = float((self._fa_aging_xy_feed.text() or "2000").strip())
        except ValueError:
            xy_feed = 2000.0
        xy_sync = bool(self._fa_aging_xy_enable.isChecked())
        check_lost = bool(self._fa_aging_check_lost.isChecked())
        fail_on_lost = bool(self._fa_aging_fail_on_lost.isChecked())
        dwell_ms = max(0, min(dwell_ms, 60_000))

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            self.parent.insert_test_result_block(
                ui_ctx[0],
                f"=== 第四轴快速往返/丢步（步长 {step:g}°，F={feed:g}°/min，"
                f"轮次={'∞' if rounds <= 0 else rounds}，"
                f"丢步检查={'开' if check_lost else '关'} 容差={lost_tol:g}°，"
                f"丢步即停={'是' if fail_on_lost else '否'}，"
                f"XY={'开' if xy_sync else '关'}）===\n\n",
            )

        self._fa_aging_stop.clear()
        tw = ui_ctx[0] if ui_ctx else None
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=4)

        def stop_wait(sec: float) -> bool:
            """等待停止事件或超时，供第四轴老化中断。"""
            return self._fa_aging_stop.wait(sec)

        def send(cmd: str | bytes) -> object:
            """同步下发第四轴老化指令。"""
            return self.parent.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

        def query_status() -> str | None:
            """查询实时状态并解码为文本。"""
            try:
                resp = self.parent.send_command("?", quick_debug_ui=False, log_level="DEBUG")
            except Exception:
                return None
            if isinstance(resp, (bytes, bytearray)):
                return resp.decode("utf-8", errors="replace")
            return str(resp) if resp is not None else None

        def get_a() -> float | None:
            """读取当前 A 轴机械坐标。"""
            try:
                from common.state import machstate

                return float(machstate.mpos_a)
            except Exception:
                return None

        def log_line(msg: str) -> None:
            """把第四轴老化日志写入主日志和结果区。"""
            text = str(msg or "").rstrip()
            if not text:
                return
            self.log(f"第四轴老化: {text}", "INFO")
            append_line(f"{text}\n")
            if text.startswith("第 ") or "丢步" in text:
                flush_lines()

        def worker() -> None:
            """后台执行第四轴往返老化并回写结果。"""
            try:
                report = run_fourth_axis_aging(
                    angles_deg=[step],
                    feed_deg_min=feed,
                    send=send,
                    log=log_line,
                    stop_wait=stop_wait,
                    rounds=rounds,
                    dwell_sec=dwell_ms / 1000.0,
                    xy_sync=xy_sync,
                    xy_step_mm=xy_step,
                    xy_feed=xy_feed,
                    check_lost_steps=check_lost,
                    lost_tol_deg=lost_tol,
                    fail_on_lost=fail_on_lost,
                    query_status=query_status,
                    get_a=get_a,
                )
                flush_lines()
                level = "INFO" if report.ok else "WARNING"
                self.log(f"第四轴老化结束: {report.summary()}", level)
                if tw is not None:
                    self.parent.insert_test_result_block(
                        tw,
                        f"\n=== 第四轴老化结束: {report.summary()} ===\n"
                        f"{report.detail}\n",
                    )
            except Exception as e:
                self.log(f"第四轴老化异常: {e}", "ERROR")
            finally:
                flush_lines()
                self._fa_aging_stop.set()

        self._fa_aging_thread = threading.Thread(
            target=worker, daemon=True, name="PeripheralFourthAxisAging"
        )
        self._fa_aging_thread.start()
        self.log(
            f"第四轴快速往返: 已启动 步长={step:g}° F={feed:g} "
            f"轮次={'∞' if rounds <= 0 else rounds} 丢步检查={'开' if check_lost else '关'}",
            "INFO",
        )

    def create_subcontroller_tab(self, page=None):
        """副控制器：排渣螺杆启停与方向（队列 + 实时）。"""
        from utils.chip_auger_auto_scenarios import SCENARIO_HINT
        from utils.chip_auger_stall_test import STALL_MODE_META, stall_spec_summary

        self._fill_chip_auger_combos()
        _inner, lay = self._scroll_tab("副控制器", page)

        run_frame = QGroupBox("排渣 · 螺杆启停（M128–M133 / 0xBB–0xA0）")
        run_l = QVBoxLayout(run_frame)
        run_l.setContentsMargins(8, 14, 8, 8)
        run_l.setSpacing(4)
        hint = QLabel(
            "队列开：M128/M130/M132.xxx（xxx=000~100 速度%）；关：M129/M131/M133；"
            "实时：单字节 0x04。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        run_l.addWidget(hint)

        run_grid = QGridLayout()
        run_grid.setHorizontalSpacing(16)
        run_grid.setVerticalSpacing(4)
        run_grid.addWidget(QLabel("队列 (0x01)"), 0, 0, Qt.AlignmentFlag.AlignLeft)
        run_grid.addWidget(QLabel("实时 (0x04，单字节)"), 0, 1, Qt.AlignmentFlag.AlignLeft)

        screws = (
            ("前螺杆", 128, 129, 0xBB, 0xBC),
            ("左螺杆", 130, 131, 0xBD, 0xBE),
            ("右螺杆", 132, 133, 0xBF, 0xA0),
        )
        self._chip_screw_speed_edits: dict[int, QLineEdit] = {}
        for row_idx, (name, m_on, m_off, hx_on, hx_off) in enumerate(screws, start=1):
            q_part = QWidget()
            q_layout = QHBoxLayout(q_part)
            q_layout.setContentsMargins(0, 0, 0, 0)
            q_layout.setSpacing(4)
            q_layout.addWidget(QLabel(f"{name}:"))
            speed_edit = QLineEdit("100")
            speed_edit.setMaximumWidth(48)
            speed_edit.setToolTip("速度 0~100%")
            self._chip_screw_speed_edits[m_on] = speed_edit
            q_layout.addWidget(QLabel("速度%:"))
            q_layout.addWidget(speed_edit)
            q_layout.addWidget(
                self._pbtn(
                    "开",
                    lambda c=m_on: self._chip_screw_speed_open(
                        c, self._chip_screw_speed_edits[c]
                    ),
                )
            )
            q_layout.addWidget(self._pbtn("关", lambda c=m_off: self.send_command(f"M{c}")))
            run_grid.addWidget(q_part, row_idx, 0, Qt.AlignmentFlag.AlignLeft)

            rt_part = QWidget()
            rt_layout = QHBoxLayout(rt_part)
            rt_layout.setContentsMargins(0, 0, 0, 0)
            rt_layout.setSpacing(4)
            rt_layout.addWidget(
                self._pbtn(f"{name}开", lambda b=hx_on: self.send_command(bytes([b])))
            )
            rt_layout.addWidget(
                self._pbtn(f"{name}关", lambda b=hx_off: self.send_command(bytes([b])))
            )
            run_grid.addWidget(rt_part, row_idx, 1, Qt.AlignmentFlag.AlignLeft)

        run_grid.setColumnStretch(2, 1)
        run_l.addLayout(run_grid)
        lay.addWidget(run_frame)

        dir_frame = QGroupBox("排渣 · 螺杆方向（M235–M240 / 0xDC–0xE3）")
        dir_l = QHBoxLayout(dir_frame)
        dir_l.setContentsMargins(8, 14, 8, 8)
        dir_l.setSpacing(12)

        q_dir = QGroupBox("队列 (0x01)")
        q_dir_g = QGridLayout(q_dir)
        q_dir_g.setContentsMargins(6, 12, 6, 6)
        q_dir_g.setSpacing(4)
        rt_dir = QGroupBox("实时 (0x04，单字节)")
        rt_dir_g = QGridLayout(rt_dir)
        rt_dir_g.setContentsMargins(6, 12, 6, 6)
        rt_dir_g.setSpacing(4)

        dirs = (
            ("前螺杆正转", "M235", 0xDC),
            ("前螺杆反转", "M236", 0xDD),
            ("左螺杆正转", "M237", 0xDE),
            ("左螺杆反转", "M238", 0xDF),
            ("右螺杆正转", "M239", 0xE0),
            ("右螺杆反转", "M240", 0xE3),
        )
        for i, (txt, m_cmd, hx) in enumerate(dirs):
            r, c = divmod(i, 3)
            q_dir_g.addWidget(self._pbtn(txt, lambda cmd=m_cmd: self.send_command(cmd)), r, c)
            rt_dir_g.addWidget(self._pbtn(txt, lambda b=hx: self.send_command(bytes([b]))), r, c)

        dir_l.addWidget(q_dir)
        dir_l.addWidget(rt_dir)
        dir_l.addStretch(1)
        lay.addWidget(dir_frame)

        auto_gb = QGroupBox("螺杆自动测试（多场景）")
        auto_l = QVBoxLayout(auto_gb)
        auto_l.setContentsMargins(8, 14, 8, 8)
        auto_l.setSpacing(4)
        self._chip_screw_auto_hint = QLabel(SCENARIO_HINT.get("full_suite", ""))
        self._chip_screw_auto_hint.setFont(QFont(FONT_UI_SMALL, 9))
        self._chip_screw_auto_hint.setWordWrap(True)
        auto_l.addWidget(self._chip_screw_auto_hint)
        self._chip_screw_auto_scenario.currentIndexChanged.connect(
            self._on_chip_screw_auto_scenario_changed
        )

        scen_row = QHBoxLayout()
        scen_row.setSpacing(6)
        scen_row.addWidget(QLabel("场景:"))
        self._chip_screw_auto_scenario.setMinimumWidth(160)
        scen_row.addWidget(self._chip_screw_auto_scenario)
        scen_row.addWidget(QLabel("螺杆:"))
        for cb in self._chip_screw_auto_checks.values():
            scen_row.addWidget(cb)
        scen_row.addStretch(1)
        auto_l.addLayout(scen_row)

        auto_row = QHBoxLayout()
        auto_row.setSpacing(6)
        auto_row.addWidget(QLabel("间隔(ms):"))
        self._chip_screw_auto_interval_ms.setMaximumWidth(72)
        auto_row.addWidget(self._chip_screw_auto_interval_ms)
        auto_row.addWidget(QLabel("次数:"))
        self._chip_screw_auto_repeat_count.setMaximumWidth(72)
        auto_row.addWidget(self._chip_screw_auto_repeat_count)
        auto_row.addWidget(self._pbtn("开始", self._start_chip_screw_auto_test, max_width=52))
        auto_row.addWidget(self._pbtn("停止", self._stop_chip_screw_auto_test, max_width=52))
        auto_row.addStretch(1)
        auto_l.addLayout(auto_row)
        self._chip_screw_auto_param_tip = QLabel("")
        self._chip_screw_auto_param_tip.setFont(QFont(FONT_UI_SMALL, 9))
        self._chip_screw_auto_param_tip.setWordWrap(True)
        auto_l.addWidget(self._chip_screw_auto_param_tip)
        self._on_chip_screw_auto_scenario_changed()
        lay.addWidget(auto_gb)

        stall_gb = QGroupBox("堵转保护自动测试")
        stall_l = QVBoxLayout(stall_gb)
        stall_l.setContentsMargins(8, 14, 8, 8)
        stall_l.setSpacing(4)
        stall_spec = QLabel(stall_spec_summary())
        stall_spec.setFont(QFont(FONT_UI_SMALL, 9))
        stall_spec.setWordWrap(True)
        stall_l.addWidget(stall_spec)
        self._chip_stall_hint = QLabel(STALL_MODE_META[0][2])
        self._chip_stall_hint.setFont(QFont(FONT_UI_SMALL, 9))
        self._chip_stall_hint.setWordWrap(True)
        stall_l.addWidget(self._chip_stall_hint)
        self._chip_stall_mode.currentIndexChanged.connect(self._on_chip_stall_mode_changed)

        stall_row1 = QHBoxLayout()
        stall_row1.setSpacing(6)
        stall_row1.addWidget(QLabel("模式:"))
        self._chip_stall_mode.setMinimumWidth(140)
        stall_row1.addWidget(self._chip_stall_mode)
        stall_row1.addWidget(QLabel("螺杆:"))
        for cb in self._chip_stall_checks.values():
            stall_row1.addWidget(cb)
        stall_row1.addStretch(1)
        stall_l.addLayout(stall_row1)

        stall_row2 = QHBoxLayout()
        stall_row2.setSpacing(6)
        stall_row2.addWidget(self._pbtn("开始", self._start_chip_stall_auto_test, max_width=52))
        stall_row2.addWidget(self._pbtn("停止", self._stop_chip_stall_auto_test, max_width=52))
        stall_row2.addStretch(1)
        stall_l.addLayout(stall_row2)
        stall_tip = QLabel(
            "速度%取上方各螺杆设定（对应小屏控制速度）。"
            "实机观察模式需人工制造堵转；工具通过开关状态识别「反转3s→再正转」。"
        )
        stall_tip.setFont(QFont(FONT_UI_SMALL, 9))
        stall_tip.setWordWrap(True)
        stall_l.addWidget(stall_tip)
        lay.addWidget(stall_gb)
        self._add_principle_bar(lay, "chip_auger")
        lay.addStretch()

    def create_tool_setting_tab(self, page=None):
        """创建对刀参数读取、编辑和写回测试页。"""
        _inner, lay = self._scroll_tab("对刀参数", page)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self._pbtn("从设备读取 ($T)", self._request_tool_setting_from_device))
        top.addWidget(self._pbtn("保存到本地", self._save_tool_setting_snapshot))
        top.addWidget(self._pbtn("一键还原本地备份", self._restore_tool_setting_snapshot))
        top.addStretch(1)
        lay.addLayout(top)
        hint = QLabel(
            "校准后的刀库坐标按当前小屏 IP 存进本地数据库，不同设备互不影响。"
            "机器恢复出厂默认或清空刀库后，点「一键还原本地备份」写回这台 IP 的校准值。"
            "先「从设备读取 ($T)」核对，再「保存到本地」。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self._tool_setting_snapshot_label = QLabel("")
        self._tool_setting_snapshot_label.setFont(QFont(FONT_UI_SMALL, 9))
        self._tool_setting_snapshot_label.setWordWrap(True)
        lay.addWidget(self._tool_setting_snapshot_label)
        self._refresh_tool_setting_snapshot_label()
        combo = getattr(self.parent, "wifi_ip_combo", None)
        if combo is not None:
            combo.currentTextChanged.connect(lambda _t: self._refresh_tool_setting_snapshot_label())

        batch_gb = QGroupBox("一键设置刀库坐标 ($210–$245)")
        batch_l = QVBoxLayout(batch_gb)
        batch_l.setContentsMargins(8, 14, 8, 8)
        batch_l.setSpacing(4)
        batch_hint = QLabel(
            "粘贴框默认空；发送 $T 后会把设备回显的 $210–$245 回填到此框与下方输入框。"
            "「按1号刀换算其余」优先用本框里的竖 $210–$212、横 $228–$230，其次才读下方输入框。"
            "校准流程：先写好竖/横 1 号刀（或 $T 读回）→ 点「按1号刀换算其余」核对 →「按1号刀换算并发送」。"
            "勿点「恢复出厂默认坐标」除非要整表恢复参考机默认值。"
        )
        batch_hint.setFont(QFont(FONT_UI_SMALL, 9))
        batch_hint.setWordWrap(True)
        batch_l.addWidget(batch_hint)
        self._tool_setting_batch_edit = QPlainTextEdit()
        self._tool_setting_batch_edit.clear()
        self._tool_setting_batch_edit.setFont(QFont(FONT_MONO, 9))
        self._tool_setting_batch_edit.setPlaceholderText(
            "发送 $T 后回填，例如：\n$210=-1.736\n$211=-31.561\n…\n$245=-40.000"
        )
        self._tool_setting_batch_edit.setMinimumHeight(140)
        self._tool_setting_batch_edit.setMaximumHeight(240)
        batch_l.addWidget(self._tool_setting_batch_edit)
        batch_btns = QGridLayout()
        batch_btns.setHorizontalSpacing(6)
        batch_btns.setVerticalSpacing(4)
        batch_btn_specs = (
            ("按1号刀换算其余", self._calc_magazine_from_tool1),
            ("按1号刀换算并发送", self._calc_magazine_from_tool1_and_send),
            ("一键发送粘贴框", self._send_tool_setting_batch_coords),
            ("仅填入下方输入框", self._apply_tool_setting_batch_to_entries),
            ("从下方输入框生成", self._fill_tool_setting_batch_from_entries),
            ("恢复出厂默认坐标", self._set_default_magazine_coords),
        )
        for i, (text, slot) in enumerate(batch_btn_specs):
            r, c = divmod(i, 3)
            batch_btns.addWidget(self._pbtn(text, slot), r, c)
        batch_l.addLayout(batch_btns)
        lay.addWidget(batch_gb)

        def add_section(title: str, rows: list[tuple[int, str, str]]) -> None:
            """创建一组对刀参数输入行和批量发送按钮。"""
            gf = QGroupBox(title)
            gl = QVBoxLayout(gf)
            gl.setContentsMargins(8, 14, 8, 8)
            gl.setSpacing(2)
            head = QHBoxLayout()
            head.addWidget(QLabel("参数"))
            head.addWidget(QLabel("说明"), 1)
            head.addWidget(QLabel("数值"))
            head.addSpacing(48)
            gl.addLayout(head)
            for param, label, default in rows:
                r = QHBoxLayout()
                r.setSpacing(6)
                entry = QLineEdit(default)
                entry.setMaximumWidth(100)
                self._tool_setting_entries[param] = entry
                lbl_p = QLabel(f"${param}")
                lbl_p.setFont(QFont(FONT_MONO, 9))
                r.addWidget(lbl_p)
                lbl_d = QLabel(label)
                lbl_d.setFont(QFont(FONT_UI_SMALL, 9))
                r.addWidget(lbl_d, 1)
                r.addWidget(entry)
                r.addWidget(
                    self._pbtn("发送", lambda p=param, e=entry: self._send_dollar_param(str(p), e))
                )
                gl.addLayout(r)

            def send_group() -> None:
                """发送当前对刀参数分组中的全部参数。"""
                for p, _, _ in rows:
                    ent = self._tool_setting_entries.get(p)
                    if ent is not None:
                        self._send_dollar_param(str(p), ent)

            btn_row = QHBoxLayout()
            btn_row.addWidget(self._pbtn("发送本组全部", send_group))
            btn_row.addStretch(1)
            gl.addLayout(btn_row)
            lay.addWidget(gf)

        add_section(
            "基本参数 ($200–$202)",
            [
                (200, "当前刀号", "0"),
                (201, "刀长", "0"),
                (202, "对刀时Z值", "0"),
            ],
        )
        add_section("刀库竖着 ($210–$227)", _tool_setting_magazine_rows(210, "竖着"))
        add_section("刀库横着 ($228–$245)", _tool_setting_magazine_rows(228, "横着"))

        tip = QLabel(
            "数据来源：发送 $T 后固件回显的 $200–$202、$210–$245。"
            "读回后会按 1 号刀自动换算其余并填入；确认无误后点「按1号刀换算并发送」写回设备。"
            "「保存到本地」按当前小屏 IP 写入校准刀库；「一键还原本地备份」把这台设备的校准值写回（不同于出厂默认坐标）。"
        )
        tip.setFont(QFont(FONT_UI_SMALL, 9))
        tip.setWordWrap(True)
        lay.addWidget(tip)
        self._add_principle_bar(lay, "tool_setting")
        lay.addStretch()

    def _parse_tool_setting_batch_coords(self, text: str) -> list[tuple[int, str]]:
        """解析粘贴文本中的 ``$210=…``～``$245=…``，同参号后者覆盖前者，按参号排序。"""
        found: dict[int, str] = {}
        for m in _TOOL_SETTING_BATCH_LINE_RE.finditer(text or ""):
            try:
                param = int(m.group(1))
            except ValueError:
                continue
            if param < 210 or param > 245:
                continue
            val = (m.group(2) or "").strip()
            if not val:
                continue
            found[param] = val
        return sorted(found.items(), key=lambda kv: kv[0])

    def _apply_tool_setting_batch_to_entries(self) -> None:
        """把粘贴块中的 $210–$245 填入下方对应输入框（不发送）。"""
        edit = getattr(self, "_tool_setting_batch_edit", None)
        if edit is None:
            return
        items = self._parse_tool_setting_batch_coords(edit.toPlainText())
        if not items:
            QMessageBox.warning(
                self.parent,
                "提示",
                "未解析到有效的 $210–$245 行，请检查格式（如 $210=-1.736）。",
            )
            return
        n = 0
        for param, val in items:
            entry = self._tool_setting_entries.get(param)
            if entry is None:
                continue
            entry.setText(val)
            n += 1
        self.log(f"对刀测试: 已从粘贴块填入 {n} 个刀库坐标输入框", "INFO")

    def _fill_tool_setting_batch_from_entries(self) -> None:
        """用下方 $210–$245 输入框当前值生成粘贴块文本。"""
        edit = getattr(self, "_tool_setting_batch_edit", None)
        if edit is None:
            return
        lines: list[str] = []
        for param in range(210, 246):
            entry = self._tool_setting_entries.get(param)
            if entry is None:
                continue
            val = (entry.text() or "").strip()
            if not val:
                continue
            lines.append(f"${param}={val}")
        if not lines:
            QMessageBox.warning(self.parent, "提示", "下方尚无 $210–$245 数值可生成。")
            return
        edit.setPlainText("\n".join(lines) + "\n")
        self.log(f"对刀测试: 已从输入框生成 {len(lines)} 行刀库坐标", "INFO")

    def _set_default_magazine_coords(self) -> None:
        """恢复内置默认刀库坐标（$210–$245），填入粘贴框/输入框并依次发送到设备。"""
        from utils.magazine_coords import DEFAULT_MAGAZINE_COORDS_BATCH

        reply = QMessageBox.question(
            self.parent,
            "确认恢复出厂默认坐标",
            "将把参考机默认 $210–$245 整表写回设备，会覆盖当前已校准的 1 号刀坐标。\n确定继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        edit = getattr(self, "_tool_setting_batch_edit", None)
        if edit is not None:
            edit.setPlainText(DEFAULT_MAGAZINE_COORDS_BATCH)
        items = self._parse_tool_setting_batch_coords(DEFAULT_MAGAZINE_COORDS_BATCH)
        if not items:
            QMessageBox.warning(self.parent, "提示", "内置默认刀库坐标为空，无法发送。")
            return
        for param, val in items:
            entry = self._tool_setting_entries.get(param)
            if entry is not None:
                entry.setText(val)
            self.parent.send_command(f"${param}={val}", quick_debug_ui=False, log_level="DEBUG")
        self.log(
            f"对刀测试: 已恢复出厂默认刀库坐标并发送 {len(items)} 条 "
            f"(${items[0][0]}–${items[-1][0]})",
            "INFO",
        )

    def _magazine_floats_from_paste(self) -> dict[int, float]:
        """解析粘贴框中的 $210–$245 为浮点表。"""
        edit = getattr(self, "_tool_setting_batch_edit", None)
        if edit is None:
            return {}
        out: dict[int, float] = {}
        for param, raw in self._parse_tool_setting_batch_coords(edit.toPlainText()):
            try:
                out[int(param)] = float(raw)
            except (TypeError, ValueError):
                continue
        return out

    def _magazine_floats_from_entries(self) -> dict[int, float]:
        """解析下方 $210–$245 输入框为浮点表（空/非法则跳过）。"""
        out: dict[int, float] = {}
        for param in range(210, 246):
            entry = self._tool_setting_entries.get(param)
            text = (entry.text() if entry is not None else "").strip()
            if not text:
                continue
            try:
                out[param] = float(text)
            except ValueError:
                continue
        return out

    def _read_tool1_xyz(self, start: int) -> tuple[float, float, float] | None:
        """读取某朝向 1 号刀 XYZ：先粘贴框，再下方输入框（start=210 竖 / 228 横）。"""
        from utils.magazine_coords import pick_tool1_xyz

        return pick_tool1_xyz(
            self._magazine_floats_from_paste(),
            self._magazine_floats_from_entries(),
            start=start,
        )

    def _apply_magazine_coords_dict(self, coords: dict[int, float], *, send: bool) -> int:
        """把换算结果写入粘贴框/输入框，可选同步发送；返回写入条数。

        只生成一侧（竖或横）时，另一侧沿用粘贴框/输入框已有值，避免整表被擦掉。
        """
        from utils.magazine_coords import format_magazine_coord_batch

        merged = dict(self._magazine_floats_from_entries())
        merged.update(self._magazine_floats_from_paste())
        merged.update(coords)
        text = format_magazine_coord_batch(merged)
        edit = getattr(self, "_tool_setting_batch_edit", None)
        if edit is not None:
            edit.setPlainText(text)
        n = 0
        for param in range(210, 246):
            if param not in coords:
                continue
            val = f"{coords[param]:.3f}"
            entry = self._tool_setting_entries.get(param)
            if entry is not None:
                entry.setText(val)
            if send:
                self.parent.send_command(
                    f"${param}={val}", quick_debug_ui=False, log_level="DEBUG"
                )
            n += 1
        return n

    def _build_magazine_coords_from_tool1_entries(self) -> dict[int, float] | None:
        """按粘贴框优先、输入框其次的 1 号刀生成刀库表；缺的朝向不生成。"""
        from utils.magazine_coords import compute_magazine_coords_from_tool1, pick_tool1_xyz

        paste = self._magazine_floats_from_paste()
        entries = self._magazine_floats_from_entries()
        t1_v = pick_tool1_xyz(paste, entries, start=210)
        t1_h = pick_tool1_xyz(paste, entries, start=228)
        if t1_v is None and t1_h is None:
            return None
        coords = compute_magazine_coords_from_tool1(t1_v, t1_h)
        return coords or None

    def _calc_magazine_from_tool1(self) -> None:
        """用当前 1 号刀（竖 $210–212、横 $228–230）按结构偏置换算其余刀位。"""
        coords = self._build_magazine_coords_from_tool1_entries()
        if coords is None:
            QMessageBox.warning(
                self.parent,
                "提示",
                "请先在粘贴框或下方输入框填写竖着 1 号刀 $210–$212 和/或横着 1 号刀 $228–$230（可先 $T 读取）。",
            )
            return
        n = self._apply_magazine_coords_dict(coords, send=False)
        t1_txt = (
            f"{coords[210]:.3f}, {coords[211]:.3f}, {coords[212]:.3f}"
            if 210 in coords
            else "（无竖 1 号刀，本侧未换算）"
        )
        t2_txt = (
            f"{coords[213]:.3f}, {coords[214]:.3f}, {coords[215]:.3f}"
            if 213 in coords
            else "—"
        )
        self.log(
            f"对刀测试: 已按1号刀换算 {n} 条刀库坐标（仅填入） 竖T1={t1_txt} 竖T2={t2_txt}",
            "INFO",
        )
        QMessageBox.information(
            self.parent,
            "已按1号刀换算其余",
            f"已填入粘贴框与下方输入框，共 {n} 条（未发送）。\n"
            f"竖 T1: {t1_txt}\n"
            f"竖 T2: {t2_txt}\n"
            "请核对粘贴框；确认后点「按1号刀换算并发送」。",
        )

    def _calc_magazine_from_tool1_and_send(self) -> None:
        """按1号刀换算其余刀位并同步发送到设备。"""
        coords = self._build_magazine_coords_from_tool1_entries()
        if coords is None:
            QMessageBox.warning(
                self.parent,
                "提示",
                "请先在粘贴框或下方输入框填写竖着 1 号刀 $210–$212 和/或横着 1 号刀 $228–$230。",
            )
            return
        def _xyz(a: int) -> str:
            if a not in coords:
                return "—"
            return f"{coords[a]:.3f}, {coords[a + 1]:.3f}, {coords[a + 2]:.3f}"

        preview = (
            f"将按 1 号刀换算并写回（共 {len(coords)} 条）。\n"
            f"竖 T1: {_xyz(210)}\n"
            f"竖 T2: {_xyz(213)}\n"
            f"横 T1: {_xyz(228)}\n"
            f"横 T2: {_xyz(231)}\n"
            "确定发送？"
        )
        reply = QMessageBox.question(
            self.parent,
            "确认换算并发送",
            preview,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        n = self._apply_magazine_coords_dict(coords, send=True)
        self.log(
            f"对刀测试: 已按1号刀换算并发送 {n} 条刀库坐标 "
            f"(竖T1={_xyz(210)}; 横T1={_xyz(228)})",
            "INFO",
        )

    def _send_tool_setting_batch_coords(self) -> None:
        """解析粘贴块并依次同步发送 $210–$245，同时同步下方输入框。"""
        edit = getattr(self, "_tool_setting_batch_edit", None)
        if edit is None:
            return
        items = self._parse_tool_setting_batch_coords(edit.toPlainText())
        if not items:
            QMessageBox.warning(
                self.parent,
                "提示",
                "未解析到有效的 $210–$245 行，请检查格式（如 $210=-1.736）。",
            )
            return
        for param, val in items:
            entry = self._tool_setting_entries.get(param)
            if entry is not None:
                entry.setText(val)
            self.parent.send_command(
                f"${param}={val}", quick_debug_ui=False, log_level="DEBUG"
            )
        self.log(
            f"对刀测试: 已一键发送 {len(items)} 条刀库坐标 "
            f"(${items[0][0]}–${items[-1][0]})",
            "INFO",
        )

    def _request_tool_setting_from_device(self) -> None:
        """发送 ``$T``；回包经主窗口转发后在本页填入 ``$N=value``。"""
        self.send_command("$T")

    def _collect_tool_setting_params_from_ui(self) -> dict[int, str]:
        """从下方输入框收集 $200–$202、$210–$245 当前值。"""
        from utils.tool_setting_snapshot import TOOL_SETTING_PARAM_IDS

        out: dict[int, str] = {}
        for pid in TOOL_SETTING_PARAM_IDS:
            entry = self._tool_setting_entries.get(pid)
            if entry is None:
                continue
            val = (entry.text() or "").strip()
            if val:
                out[pid] = val
        return out

    def _apply_tool_setting_params_to_ui(self, params: dict[int, str]) -> int:
        """把快照参数填入输入框与粘贴框；返回写入条数。"""
        from utils.tool_setting_snapshot import format_params_as_dollar_lines

        n = 0
        for pid, val in params.items():
            entry = self._tool_setting_entries.get(pid)
            if entry is None:
                continue
            entry.setText(val)
            n += 1
        edit = getattr(self, "_tool_setting_batch_edit", None)
        if edit is not None:
            mag = format_params_as_dollar_lines(params, only_magazine=True)
            if mag.strip():
                edit.setPlainText(mag)
        return n

    def _current_device_ip(self) -> str:
        """当前小屏 IP，刀库校准按这个地址分开存放。"""
        var = getattr(self.parent, "wifi_ip_var", None)
        if var is None:
            return ""
        try:
            return str(var.get() or "").strip()
        except Exception:
            return ""

    def _refresh_tool_setting_snapshot_label(self) -> None:
        """刷新当前 IP 在本地库中的校准刀库状态。"""
        from utils.tool_setting_snapshot import load_device_tool_coords, tool_coords_db_path

        label = getattr(self, "_tool_setting_snapshot_label", None)
        if label is None:
            return
        ip = self._current_device_ip()
        path = tool_coords_db_path()
        if not ip:
            label.setText(f"本地刀库库：请先填写小屏 IP。数据库 {path}")
            return
        try:
            params, saved_at = load_device_tool_coords(ip)
        except FileNotFoundError:
            label.setText(f"设备 {ip}：尚无校准刀库（保存后写入 {path}）")
            return
        except ValueError as exc:
            label.setText(f"设备 {ip}：记录异常（{exc}）")
            return
        when = saved_at or "未知时间"
        label.setText(f"设备 {ip}：{when} 已存 {len(params)} 项校准刀库 → {path}")

    def _save_tool_setting_snapshot(self) -> None:
        """把当前界面上的刀具/刀库参数按 IP 写入本地数据库。"""
        from utils.tool_setting_snapshot import save_device_tool_coords, tool_coords_db_path

        ip = self._current_device_ip()
        if not ip:
            QMessageBox.warning(self.parent, "提示", "请先在顶部填写小屏 IP，再按设备保存刀库坐标。")
            return
        params = self._collect_tool_setting_params_from_ui()
        if not params:
            QMessageBox.warning(
                self.parent,
                "提示",
                "当前无可保存数值。请先「从设备读取 ($T)」或填写下方参数后再保存。",
            )
            return
        path = tool_coords_db_path()
        try:
            snapshot = save_device_tool_coords(ip, params)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self.parent, "保存失败", f"无法写入本地数据库：\n{path}\n{exc}")
            return
        self._refresh_tool_setting_snapshot_label()
        self.log(
            f"对刀测试: 已保存设备 {ip} 的校准刀库 {len(params)} 项 "
            f"({snapshot.get('saved_at', '')}) → {path}",
            "INFO",
        )
        QMessageBox.information(
            self.parent,
            "已保存",
            f"已把 {len(params)} 项校准刀库存到设备 {ip}：\n{path}\n"
            f"时间：{snapshot.get('saved_at', '')}",
        )

    def _restore_tool_setting_snapshot(self) -> None:
        """一键还原当前 IP 的校准刀库：填入界面并写回设备。"""
        from utils.tool_setting_snapshot import load_device_tool_coords, tool_coords_db_path

        ip = self._current_device_ip()
        path = tool_coords_db_path()
        if not ip:
            QMessageBox.warning(self.parent, "提示", "请先在顶部填写小屏 IP，再还原这台设备的刀库坐标。")
            return
        try:
            params, saved_at = load_device_tool_coords(ip)
        except FileNotFoundError:
            QMessageBox.warning(
                self.parent,
                "提示",
                f"设备 {ip} 还没有校准刀库。\n"
                f"请先「从设备读取 ($T)」再「保存到本地」。\n数据库：{path}",
            )
            return
        except ValueError as exc:
            QMessageBox.warning(self.parent, "还原失败", f"设备 {ip} 的刀库记录无效：\n{exc}")
            return

        when = saved_at or "未知时间"
        preview_keys = sorted(params)
        preview = (
            f"将把设备 {ip} 的校准刀库（{when}，共 {len(params)} 项）写回当前机器。\n"
            f"范围：${preview_keys[0]}–${preview_keys[-1]}\n"
            f"用于刀库被恢复默认或清空之后复原。\n确定继续？"
        )
        reply = QMessageBox.question(
            self.parent,
            "确认一键还原",
            preview,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        n = self._apply_tool_setting_params_to_ui(params)
        for pid in sorted(params):
            self.parent.send_command(
                f"${pid}={params[pid]}", quick_debug_ui=False, log_level="DEBUG"
            )
        self._refresh_tool_setting_snapshot_label()
        self.log(
            f"对刀测试: 已还原设备 {ip} 的校准刀库并发送 {n} 项 "
            f"({when}, ${preview_keys[0]}–${preview_keys[-1]})",
            "INFO",
        )

    def schedule_tool_setting_from_t_response(self, rx: bytes) -> None:
        """串口线程可调用：从原始回包解析 ``$N=value`` 并更新对刀测试输入框。"""
        from utils.tool_setting_snapshot import format_params_as_dollar_lines

        if not rx:
            return
        mapping = parse_dollar_param_lines_from_controller_rx(rx)
        if not mapping:
            self.log("对刀测试: $T 回显未解析到刀库参数字段", "WARNING")
            return

        def apply():
            """在 UI 线程把 $T 回显参数填入对刀输入框/粘贴框，并按 1 号刀自动换算其余（仅填入）。"""
            n = 0
            for param, val in mapping.items():
                entry = self._tool_setting_entries.get(param)
                if entry is None:
                    continue
                entry.setText(val)
                n += 1
            # 粘贴框回填设备 $210–$245（默认空，仅 $T 后写入）
            edit = getattr(self, "_tool_setting_batch_edit", None)
            if edit is not None:
                mag_text = format_params_as_dollar_lines(mapping, only_magazine=True)
                if mag_text.strip():
                    edit.setPlainText(mag_text)
                else:
                    edit.clear()
            if n:
                self.log(f"对刀测试: 已从 $T 回显更新 {n} 个参数字段", "INFO")
            # 同步「对刀设置」坐标标签（由生产测试迁入的刀位显示）
            self._ts_apply_coords_from_mapping(mapping)
            # 设备上常出现「只改了1号刀、其余仍是旧绝对值」；读回后自动换算填入，避免结构不一致
            coords = self._build_magazine_coords_from_tool1_entries()
            if coords is None:
                return
            changed = False
            for param, num in coords.items():
                entry = self._tool_setting_entries.get(param)
                if entry is None:
                    continue
                new_s = f"{num:.3f}"
                old_s = (entry.text() or "").strip()
                try:
                    if old_s and abs(float(old_s) - num) < 5e-4:
                        continue
                except ValueError:
                    pass
                if param in (210, 211, 212, 228, 229, 230):
                    # 1 号刀以设备回显为准，不覆盖
                    continue
                if old_s != new_s:
                    changed = True
            if changed:
                self._apply_magazine_coords_dict(coords, send=False)
                # 恢复 1 号刀为设备原值（防止换算路径改写格式）
                for param in (210, 211, 212, 228, 229, 230):
                    if param in mapping:
                        entry = self._tool_setting_entries.get(param)
                        if entry is not None:
                            entry.setText(mapping[param])
                self.log(
                    "对刀测试: 已按1号刀自动换算其余刀位并填入（未发送；"
                    "确认后点「按1号刀换算并发送」）",
                    "INFO",
                )

        try:
            self.parent.run_on_ui(apply)
        except RuntimeError:
            pass

    def _chip_screw_speed_open(self, base_m: int, pct_edit: QLineEdit) -> None:
        """发送 M<base>.xxx：xxx 为 000~100，表示 0%~100%（排渣螺杆启停、主轴风扇 M108 等）。"""
        try:
            p = float((pct_edit.text() or "").strip())
        except ValueError:
            p = 100.0
        p = max(0.0, min(100.0, p))
        milli = int(round(p / 100.0 * 100))
        self.send_command(f"M{base_m}.{milli:03d}")

    def _selected_rfid_write_tools(self) -> tuple[int, ...]:
        """返回勾选的 RFID 写入刀号（1–5），按刀号升序。"""
        return tuple(
            i
            for i, cb in enumerate(self._rfid_write_tool_checks, start=1)
            if cb.isChecked()
        )

    def _rfid_profile_from_fields(self) -> tuple[int, dict[str, str]]:
        """从刀库页 RFID 勾选与参数框得到预览刀号与写入 profile。"""
        g = lambda v, d: (v or "").strip() or d
        tools = self._selected_rfid_write_tools()
        tool_no = tools[0] if tools else 1
        profile = {
            "type": g(self._rfid_t.text(), "1"),
            "coating": g(self._rfid_c.text(), "1"),
            "angle": g(self._rfid_a.text(), "90"),
            "blade_diameter": g(self._rfid_bd.text(), "3.175"),
            "hilt_diameter": g(self._rfid_hd.text(), "3.175"),
            "shoulder_diameter": g(self._rfid_sd.text(), "3.175"),
            "pitch": g(self._rfid_p.text(), "0.5"),
            "blade_length": g(self._rfid_bl.text(), "10"),
            "shoulder_length": g(self._rfid_sl.text(), "20"),
            "overall": g(self._rfid_o.text(), "50"),
            "flutes": g(self._rfid_f.text(), "3"),
            "use_time": g(self._rfid_u.text(), "6000"),
        }
        return tool_no, profile

    def _build_rfid_write_line(self) -> str:
        """组 RFID 数据写入行：$|N|…|T|…| 与协议表一致。"""
        from controllers import build_rfid_write_command

        tool_no, profile = self._rfid_profile_from_fields()
        return build_rfid_write_command(tool_no, profile)

    def _rfid_write_line_text(self) -> str:
        """当前指令行原文（手动修改优先，空则按参数生成）。"""
        text = (self._rfid_write_line_edit.text() or "").strip()
        if text:
            return text
        return self._build_rfid_write_line()

    def _rfid_write_line_for_tool(self, tool_no: int, template: str | None = None) -> str:
        """按指定刀号替换指令行中的 N；无 N 则按参数生成。"""
        from controllers import build_rfid_write_command, substitute_rfid_write_tool_no

        raw = (template if template is not None else self._rfid_write_line_text()).strip()
        tool_no = max(1, min(int(tool_no), 5))
        if raw:
            replaced = substitute_rfid_write_tool_no(raw, tool_no)
            if replaced != raw or re.search(r"\|N\d+", raw, re.I):
                return replaced
        _preview_no, profile = self._rfid_profile_from_fields()
        return build_rfid_write_command(tool_no, profile)

    def _rfid_tool_and_profile_for_write(self) -> tuple[int, dict[str, str], str]:
        """结合指令行与参数框，得到预览刀号、校验用 profile、指令行模板。"""
        from controllers import parse_rfid_write_command

        line = self._rfid_write_line_text()
        parsed_no, parsed_prof = parse_rfid_write_command(line)
        field_no, field_prof = self._rfid_profile_from_fields()
        tool_no = parsed_no if parsed_no is not None else field_no
        profile = dict(field_prof)
        profile.update(parsed_prof)
        return tool_no, profile, line

    def _sync_rfid_write_line_from_fields(self) -> None:
        """根据 RFID 字段输入同步生成写入命令行。"""
        self._rfid_write_line_edit.setText(self._build_rfid_write_line())

    def _send_rfid_data_write(self) -> None:
        """按勾选刀号依次 $200=N 并发送指令行（N 按刀号替换；不自动从参数覆盖）。"""
        tools = self._selected_rfid_write_tools()
        if not tools:
            self.log("RFID数据写入: 请至少勾选一个刀号 T1–T5", "WARNING")
            return
        _preview_no, _profile, template = self._rfid_tool_and_profile_for_write()
        if not template:
            self.log("RFID数据写入: 指令行为空", "WARNING")
            return
        for tool_no in tools:
            write_cmd = self._rfid_write_line_for_tool(tool_no, template)
            self.send_command(f"$200={tool_no}")
            self.send_command(write_cmd)

    def _stop_rfid_write_verify(self) -> None:
        """停止 RFID 写入读回校验。"""
        self._rfid_verify_stop.set()
        self.log("RFID写入读回校验: 已请求停止", "INFO")

    def _start_rfid_write_verify(self) -> None:
        """按勾选刀号依次写入后 $A 读回并校验字段。"""
        if (
            self._rfid_verify_thread is not None
            and self._rfid_verify_thread.is_alive()
        ):
            self.log("RFID写入读回校验已在运行中", "WARNING")
            return
        tools = self._selected_rfid_write_tools()
        if not tools:
            self.log("RFID写入读回校验: 请至少勾选一个刀号 T1–T5", "WARNING")
            return
        try:
            rounds = max(1, int((self._rfid_verify_rounds.text() or "1").strip()))
        except ValueError:
            rounds = 1
        try:
            reads = max(1, int((self._rfid_verify_reads.text() or "3").strip()))
        except ValueError:
            reads = 3
        _preview_no, profile, template = self._rfid_tool_and_profile_for_write()
        if template != (self._rfid_write_line_edit.text() or "").strip():
            self._rfid_write_line_edit.setText(template)
        items = [(n, self._rfid_write_line_for_tool(n, template)) for n in tools]
        tools_label = ",".join(f"T{n}" for n in tools)

        ui_ctx = self._peripheral_result_ui_context()
        tw = ui_ctx[0] if ui_ctx else None
        if tw is not None:
            self.parent._clear_text_widget_safe(tw)
            preview_cmds = " ; ".join(cmd for _n, cmd in items)
            self.parent.insert_test_result_block(
                tw,
                f"=== RFID写入读回校验 {tools_label} "
                f"轮数={rounds} 每轮读={reads} ===\n"
                f"指令: {preview_cmds}\n\n",
            )

        self._rfid_verify_stop.clear()
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=3)

        def stop_wait(sec: float) -> bool:
            """等待停止事件或超时，供 RFID 校验中断。"""
            return self._rfid_verify_stop.wait(sec)

        def send(cmd: str | bytes) -> object:
            """同步下发 RFID 写入读回指令。"""
            return self.parent.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

        def log_fn(msg: str) -> None:
            """把 RFID 校验日志写入主日志和结果区。"""
            self.log(msg, "INFO")
            append_line(msg if msg.endswith("\n") else f"{msg}\n")

        def worker() -> None:
            """后台逐刀执行 RFID 写入读回校验。"""
            from utils.rfid_write_verify_auto import run_rfid_write_verify

            try:
                last = None
                all_ok = True
                all_rows: list[tuple[str, str, str]] = []
                for tool_no, write_cmd in items:
                    if self._rfid_verify_stop.is_set():
                        break
                    report = run_rfid_write_verify(
                        send=send,
                        log=log_fn,
                        stop_wait=stop_wait,
                        tool_no=tool_no,
                        profile=profile,
                        write_command=write_cmd,
                        rounds=rounds,
                        reads_per_round=reads,
                    )
                    last = report
                    all_ok = all_ok and report.ok
                    all_rows.extend(report.rows)
                flush_lines()
                if last is None:
                    self.log("RFID写入读回校验结束: 已停止", "INFO")
                    return
                summary = (
                    last.summary()
                    if len(items) == 1
                    else f"{'OK' if all_ok else 'NG'} | RFID写入读回校验 {tools_label}"
                )
                level = "INFO" if all_ok else "WARNING"
                self.log(f"RFID写入读回校验结束: {summary}", level)
                if tw is not None:
                    lines = "\n".join(
                        f"  {m:4}  {n}: {d}" for n, m, d in all_rows
                    )
                    self.parent.insert_test_result_block(
                        tw, f"\n=== 结束: {summary} ===\n{lines}\n"
                    )
            except Exception as e:
                flush_lines()
                self.log(f"RFID写入读回校验异常: {e}", "ERROR")
                if tw is not None:
                    self.parent.insert_test_result_block(tw, f"异常: {e}\n")
            finally:
                self._rfid_verify_stop.set()
                self._rfid_verify_thread = None

        self._rfid_verify_thread = threading.Thread(
            target=worker, daemon=True, name="RfidWriteVerify"
        )
        self._rfid_verify_thread.start()
        self.log(
            f"RFID写入读回校验已启动（{tools_label} 轮={rounds} 读={reads}）",
            "INFO",
        )

    def _peripheral_result_ui_context(self):
        """外设测试右侧「测试结果」控件上下文（供后台自动测试固定写入）。"""
        rt = self.result_text
        return (rt, False) if rt is not None else None

    def _make_result_line_batcher(self, text_widget, *, every_n: int = 5):
        """工作线程：按轮次合并结果行，经 insert_test_result_block（内部 run_on_ui）回写。"""
        buf: list[str] = []

        def append_line(line: str) -> None:
            """缓存一行结果，满 every_n 行再刷出。"""
            if not text_widget or not line:
                return
            buf.append(line)
            if len(buf) >= every_n:
                flush()

        def flush() -> None:
            """把缓存结果行一次性写入测试结果框。"""
            if not text_widget or not buf:
                return
            chunk = "".join(buf)
            buf.clear()
            self.parent.insert_test_result_block(text_widget, chunk)

        return append_line, flush

    def _send_dollar_param(self, key: str, entry: QLineEdit) -> None:
        """发送 $key=value 形式的 RFID/刀库参数字符串（如 $43=50）。"""
        v = (entry.text() or "").strip()
        if not v:
            return
        self.send_command(f"${key}={v}")
    
    def change_tool(self):
        """换刀"""
        tool_number = self.tool_number_entry.text()
        if tool_number:
            self.send_command(f"T{tool_number}")

    def return_tool(self):
        """还刀：发送 T0（主轴刀具归还刀库）。"""
        self.send_command("T0")

    def _stop_door_open_close_auto_test(self) -> None:
        """停止开门关门自动测试（后台线程内会尽快退出）。"""
        self._door_auto_stop.set()
        self.log("刀库门自动测试: 已请求停止", "INFO")

    def _start_door_open_close_auto_test(self) -> None:
        """按 MS.TD 校验开关门是否到位（M117/M118）；失败写日志并继续下一轮；次数=0 无限。"""
        if self._door_auto_thread is not None and self._door_auto_thread.is_alive():
            self.log("刀库门自动测试已在运行中", "WARNING")
            return
        try:
            n = int(float((self._door_auto_repeat_count.text() or "0").strip()))
        except ValueError:
            n = 0
        if n < 0:
            n = 0

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            label = (
                f"=== 刀库门自动测试（MS.TD 校验开/关；失败记日志并继续；"
                f"{'无限' if n == 0 else str(n) + ' 轮'}）===\n\n"
            )
            self.parent.insert_test_result_block(ui_ctx[0], label)

        self._door_auto_stop.clear()
        total_a = total_b = 0.0
        ok_rounds = 0
        fail_rounds = 0
        tw = ui_ctx[0] if ui_ctx else None
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=5)

        def worker() -> None:
            """后台循环执行刀库门开关自动测试。"""
            nonlocal total_a, total_b, ok_rounds, fail_rounds
            from common.ms_verify import ms_bit_label

            def _fail_round(round_no: int, reason: str) -> None:
                """记录本轮失败原因并计入失败次数。"""
                nonlocal fail_rounds
                fail_rounds += 1
                self._log_ms_auto_fault(
                    "刀库门自动测试",
                    f"第 {round_no} 轮失败 — {reason}（继续下一轮）",
                    append_line=append_line,
                    flush_lines=flush_lines,
                )

            def _door_action_ok(
                round_no: int, cmd: str, label: str, expect_td: int
            ) -> float:
                """发开关门指令，等待并复核 MS.TD；成功返回耗时，失败返回 -1。"""
                self.log(
                    f"刀库门自动测试: 第 {round_no} 轮 {label}({cmd}) 期望TD={expect_td}",
                    "INFO",
                )
                self._send_sync_quiet(cmd)
                elapsed = self._wait_for_ms_bit(
                    27, expect_td, self._door_auto_stop, timeout_sec=45.0
                )
                got = self._query_ms_bit(27)
                if elapsed < 0:
                    if self._door_auto_stop.is_set():
                        return -1.0
                    _fail_round(
                        round_no,
                        f"{label}超时未到位 {ms_bit_label(27, got)} 期望={expect_td}",
                    )
                    return -1.0
                if not self._confirm_ms_bit(
                    27,
                    expect_td,
                    tag="刀库门自动测试",
                    context=f"第{round_no}轮 {label}后",
                    append_line=append_line,
                    flush_lines=flush_lines,
                ):
                    # _confirm_ms_bit 已写 ERROR；计数后由外层 continue 下一轮
                    fail_rounds += 1
                    return -1.0
                append_line(
                    f"第 {round_no} 轮: {label}成功 {elapsed:.2f}s "
                    f"{ms_bit_label(27, got)}\n"
                )
                flush_lines()
                return elapsed

            try:
                self._seed_ms_bits_if_empty()
                counter = 0
                while True:
                    if self._door_auto_stop.is_set():
                        break
                    if n > 0 and counter >= n:
                        break
                    round_no = counter + 1
                    # TD: 0关 1开 2中间 3运动中 — 先等到非运动态再决策
                    if self._wait_for_ms_bit_in(
                        27, (0, 1), self._door_auto_stop, timeout_sec=15.0
                    ) < 0:
                        if self._door_auto_stop.is_set():
                            break
                        _fail_round(
                            round_no,
                            f"等待门状态稳定超时 {ms_bit_label(27, self._query_ms_bit(27))}",
                        )
                        counter += 1
                        continue
                    cur = self._query_ms_bit(27)
                    if cur is None:
                        _fail_round(round_no, "读 MS.TD 失败（周期报文无 MS）")
                        if self._door_auto_stop.wait(0.5):
                            break
                        counter += 1
                        continue
                    if cur == 0:
                        # 当前关 → 先开再关
                        cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = (
                            "M117",
                            "开门",
                            1,
                            "M118",
                            "关门",
                            0,
                        )
                    else:
                        # 当前开/中间 → 先关再开
                        cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = (
                            "M118",
                            "关门",
                            0,
                            "M117",
                            "开门",
                            1,
                        )
                    self.log(
                        f"刀库门自动测试: 第 {round_no} 轮 当前{ms_bit_label(27, cur)} → 先{lbl1}",
                        "INFO",
                    )
                    t1 = _door_action_ok(round_no, cmd1, lbl1, tgt1)
                    if t1 < 0:
                        if self._door_auto_stop.is_set():
                            break
                        counter += 1
                        continue
                    t2 = _door_action_ok(round_no, cmd2, lbl2, tgt2)
                    if t2 < 0:
                        if self._door_auto_stop.is_set():
                            break
                        counter += 1
                        continue
                    total_a += t1
                    total_b += t2
                    ok_rounds += 1
                    line = (
                        f"第 {round_no} 轮通过: {lbl1} {t1:.2f}s, {lbl2} {t2:.2f}s "
                        f"（门状态校验 OK）\n"
                    )
                    append_line(line)
                    flush_lines()
                    self.log(f"刀库门自动测试: {line.strip()}", "INFO")
                    counter += 1
                flush_lines()
                avg_a = total_a / ok_rounds if ok_rounds else 0
                avg_b = total_b / ok_rounds if ok_rounds else 0
                n_str = "∞ 无限" if n == 0 else str(n)
                self.parent.insert_test_result_block(
                    tw,
                    f"\n=== 刀库门自动测试结束：通过 {ok_rounds}/{counter} 轮"
                    f"（失败 {fail_rounds}，目标 {n_str}）===\n"
                    f"平均开门: {avg_a:.2f}s | 平均关门: {avg_b:.2f}s\n",
                )
                self.log(
                    f"刀库门自动测试结束: 通过 {ok_rounds}/{counter}，失败 {fail_rounds}，"
                    f"均值 {avg_a:.2f}s / {avg_b:.2f}s",
                    "INFO",
                )
            except Exception as e:
                self.log(f"刀库门自动测试异常: {e}", "ERROR")
            finally:
                flush_lines()
                self._door_auto_stop.set()

        self._door_auto_thread = threading.Thread(
            target=worker, daemon=True, name="DoorOpenCloseAutoTest"
        )
        self._door_auto_thread.start()
        self.log(
            f"刀库门自动测试: 已启动（{'无限' if n == 0 else str(n) + ' 轮'}，"
            f"MS.TD 校验开/关，失败记日志并继续）",
            "INFO",
        )

    def _selected_tool_change_auto_tools(self) -> tuple[str, ...]:
        """返回勾选的刀号列表（0–5，含还刀 T0），按刀号升序。"""
        return tuple(
            str(i)
            for i, cb in enumerate(self._tool_change_auto_checks, start=0)
            if cb.isChecked()
        )

    def _stop_tool_change_auto_test(self) -> None:
        """停止反复换刀自动测试。"""
        self._tool_change_auto_stop.set()
        self.log("反复换刀自动测试: 已请求停止", "INFO")

    def _start_tool_change_auto_test(self) -> None:
        """按勾选刀号循环换刀（每次换一把），统计间隔与次数。"""
        if self._tool_change_auto_thread is not None and self._tool_change_auto_thread.is_alive():
            self.log("反复换刀自动测试已在运行中", "WARNING")
            return
        tools = self._selected_tool_change_auto_tools()
        if not tools:
            self.log("反复换刀自动测试: 请至少勾选一把刀（T0–T5）", "WARNING")
            return
        tools_text = ",".join(tools)
        try:
            interval_ms = int(float((self._tool_change_auto_interval_ms.text() or "39000").strip()))
        except ValueError:
            interval_ms = 39000
        interval_ms = max(200, min(interval_ms, 600_000))
        try:
            n = int(float((self._tool_change_auto_repeat_count.text() or "1").strip()))
        except ValueError:
            n = 1
        n = max(1, min(n, 100_000))
        interval_sec = interval_ms / 1000.0

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            self.parent.insert_test_result_block(
                ui_ctx[0],
                f"=== 反复换刀自动测试（刀号 {tools_text} 循环，共 {n} 次，间隔 {interval_ms} ms）===\n\n",
            )

        self._tool_change_auto_stop.clear()

        def worker() -> None:
            """后台循环执行反复换刀自动测试并统计耗时。"""
            durations: list[tuple[int, str, float]] = []
            cycle_durations: list[tuple[int, float]] = []
            cycle_start_ts: float | None = None
            try:
                for i in range(n):
                    if self._tool_change_auto_stop.is_set():
                        self.log(f"反复换刀自动测试: 在第 {i + 1}/{n} 次前已停止", "INFO")
                        break
                    tool = tools[i % len(tools)]
                    cmd = f"T{tool}"
                    self.log(f"反复换刀自动测试: 第 {i + 1}/{n} 次 — {cmd}", "INFO")
                    if i % len(tools) == 0:
                        cycle_start_ts = time.perf_counter()

                    def _sync_tool_field(t: str = tool) -> None:
                        """在 UI 线程同步当前换刀刀号输入框。"""
                        try:
                            self.tool_number_entry.setText(t)
                        except RuntimeError:
                            pass

                    try:
                        self.parent.run_on_ui(_sync_tool_field)
                    except Exception:
                        pass

                    from common.state import machstate

                    target_tool = int(tool)
                    response = self.parent.send_command(
                        cmd,
                        quick_debug_ui=False,
                        _ui_context=ui_ctx,
                        _clear_result_widget=False,
                    )
                    # 换刀耗时 = 从发出指令到 machstate.tool_number 变为目标刀号
                    elapsed = 0.0
                    poll_start = time.perf_counter()
                    while not self._tool_change_auto_stop.is_set():
                        if machstate.tool_number == target_tool:
                            elapsed = time.perf_counter() - poll_start
                            break
                        if time.perf_counter() - poll_start > 120.0:
                            elapsed = time.perf_counter() - poll_start
                            break
                        self._tool_change_auto_stop.wait(0.1)
                    durations.append((i + 1, cmd, elapsed))
                    msg = f"第 {i + 1}/{n} 次 {cmd} 换刀耗时: {elapsed:.2f} 秒"
                    self.log(f"反复换刀自动测试: {msg}", "INFO")
                    if ui_ctx and ui_ctx[0] is not None:
                        self.parent.insert_test_result_block(
                            ui_ctx[0],
                            f"{msg}\n响应: {response or '无响应'}\n",
                        )
                    if (i + 1) % len(tools) == 0 and cycle_start_ts is not None:
                        cycle_no = (i + 1) // len(tools)
                        cycle_elapsed = time.perf_counter() - cycle_start_ts
                        cycle_durations.append((cycle_no, cycle_elapsed))
                        cycle_msg = (
                            f"第 {cycle_no} 轮（刀号 {tools_text}）换刀总耗时: "
                            f"{cycle_elapsed:.2f} 秒"
                        )
                        self.log(f"反复换刀自动测试: {cycle_msg}", "INFO")
                        if ui_ctx and ui_ctx[0] is not None:
                            self.parent.insert_test_result_block(ui_ctx[0], f"{cycle_msg}\n")
                        cycle_start_ts = None
                    if i < n - 1 and self._tool_change_auto_stop.wait(interval_sec):
                        break
                else:
                    self.log("反复换刀自动测试: 全部次数已完成", "INFO")
                    if ui_ctx and ui_ctx[0] is not None:
                        avg = sum(v for _, _, v in durations) / len(durations) if durations else 0.0
                        fastest = min(durations, key=lambda item: item[2]) if durations else None
                        slowest = max(durations, key=lambda item: item[2]) if durations else None
                        stats = (
                            f"平均耗时: {avg:.2f} 秒\n"
                            f"最快: 第 {fastest[0]} 次 {fastest[1]} {fastest[2]:.2f} 秒\n"
                            f"最慢: 第 {slowest[0]} 次 {slowest[1]} {slowest[2]:.2f} 秒\n"
                            if fastest and slowest
                            else "平均耗时: -- 秒\n"
                        )
                        if cycle_durations:
                            cycle_avg = sum(v for _, v in cycle_durations) / len(cycle_durations)
                            cycle_fastest = min(cycle_durations, key=lambda item: item[1])
                            cycle_slowest = max(cycle_durations, key=lambda item: item[1])
                            stats += (
                                f"完整轮数: {len(cycle_durations)} 轮\n"
                                f"每轮平均耗时: {cycle_avg:.2f} 秒\n"
                                f"最快一轮: 第 {cycle_fastest[0]} 轮 {cycle_fastest[1]:.2f} 秒\n"
                                f"最慢一轮: 第 {cycle_slowest[0]} 轮 {cycle_slowest[1]:.2f} 秒\n"
                            )
                        else:
                            stats += f"完整轮数: 0 轮（刀号 {tools_text} 未完成一整轮）\n"
                        self.parent.insert_test_result_block(
                            ui_ctx[0],
                            f"\n=== 反复换刀自动测试结束：共完成 {len(durations)} 次（刀号 {tools_text} 循环）===\n{stats}",
                        )
            except Exception as e:
                self.log(f"反复换刀自动测试异常: {e}", "ERROR")
            finally:
                self._tool_change_auto_stop.set()

        self._tool_change_auto_thread = threading.Thread(
            target=worker, daemon=True, name="ToolChangeAutoTest"
        )
        self._tool_change_auto_thread.start()
        self.log(
            f"反复换刀自动测试: 已启动（刀号 {tools_text} 循环，间隔 {interval_ms} ms，共 {n} 次）",
            "INFO",
        )

    def _stop_vise_auto_test(self) -> None:
        """停止虎钳自动循环。"""
        self._vise_auto_stop.set()
        self.log("虎钳自动测试: 已请求停止", "INFO")

    def _vise_wait_after_cmd(
        self,
        target: int,
        stop: threading.Event,
        interval_sec: float,
        *,
        closed_loop: bool,
    ) -> float:
        """闭环等到 VCS 到位；开环（VCS=6/缺位）按间隔视为已发令。"""
        if not closed_loop:
            pause = max(0.3, interval_sec)
            if stop.wait(pause):
                return -1.0
            return pause
        return self._wait_for_ms_bit(37, target, stop)

    def _start_vise_auto_test(self) -> None:
        """按 MS.VCS 发反向指令并计时（M241 松开/M242 夹紧）；次数=0 为无限循环。

        VCS=6（上电初始静止）或固件无该位时立即发令，不再空等 0/1。
        """
        if self._vise_auto_thread is not None and self._vise_auto_thread.is_alive():
            self.log("虎钳自动测试已在运行中", "WARNING")
            return
        try:
            interval_ms = int(float((self._vise_auto_interval_ms.text() or "3000").strip()))
        except ValueError:
            interval_ms = 3000
        interval_ms = max(50, min(interval_ms, 600_000))
        interval_sec = interval_ms / 1000.0
        try:
            n = int(float((self._vise_auto_repeat_count.text() or "0").strip()))
        except ValueError:
            n = 0
        if n < 0:
            n = 0

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            label = (
                f"=== 虎钳自动测试（按 MS.VCS 位反向"
                f"{'无限' if n == 0 else str(n) + ' 轮'}，间隔 {interval_ms} ms）===\n\n"
            )
            self.parent.insert_test_result_block(ui_ctx[0], label)

        self._vise_auto_stop.clear()
        total_a = total_b = 0.0
        ok_rounds = 0
        tw = ui_ctx[0] if ui_ctx else None
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=1)
        vcs_bit = 37

        def worker() -> None:
            """后台循环执行虎钳松紧自动测试。"""
            nonlocal total_a, total_b, ok_rounds
            from common.ms_verify import (
                MS_VCS_SETTLED,
                ms_bit_label,
                vise_closed_loop,
                vise_cycle_cmds,
            )

            try:
                self._seed_ms_bits_if_empty()
                counter = 0
                while True:
                    if self._vise_auto_stop.is_set():
                        break
                    if n > 0 and counter >= n:
                        break
                    cur = self._query_ms_bit(vcs_bit)
                    # 仅运动中 (2/3) 需要等到稳态；6 初始静止 / 缺位直接发令
                    if cur in (2, 3):
                        if (
                            self._wait_for_ms_bit_in(
                                vcs_bit,
                                MS_VCS_SETTLED,
                                self._vise_auto_stop,
                                timeout_sec=30.0,
                            )
                            < 0
                        ):
                            self._log_ms_auto_fault(
                                "虎钳自动测试",
                                f"第 {counter + 1} 轮等待 VCS 离开运动态超时 "
                                f"{ms_bit_label(vcs_bit, self._query_ms_bit(vcs_bit))}",
                                append_line=append_line,
                                flush_lines=flush_lines,
                            )
                            if self._vise_auto_stop.is_set():
                                break
                            continue
                        cur = self._query_ms_bit(vcs_bit)
                    cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = vise_cycle_cmds(cur)
                    closed_loop = vise_closed_loop(cur)
                    send_msg = (
                        f"第 {counter + 1} 轮: {ms_bit_label(vcs_bit, cur)} "
                        f"→ 发送{lbl1}({cmd1})"
                        + ("" if closed_loop else "（开环按间隔发令）")
                    )
                    append_line(send_msg + "\n")
                    flush_lines()
                    self.log(f"虎钳自动测试: {send_msg}", "INFO")
                    self._send_sync_quiet(cmd1)
                    t1 = self._vise_wait_after_cmd(
                        tgt1,
                        self._vise_auto_stop,
                        interval_sec,
                        closed_loop=closed_loop,
                    )
                    if t1 < 0:
                        if self._vise_auto_stop.is_set():
                            break
                        self._log_ms_auto_fault(
                            "虎钳自动测试",
                            f"第 {counter + 1} 轮: {lbl1}超时/停止 "
                            f"{ms_bit_label(vcs_bit, self._query_ms_bit(vcs_bit))}",
                            append_line=append_line,
                            flush_lines=flush_lines,
                        )
                        continue
                    if closed_loop and not self._confirm_ms_bit(
                        vcs_bit,
                        tgt1,
                        tag="虎钳自动测试",
                        context=f"第{counter + 1}轮 {lbl1}后",
                        append_line=append_line,
                        flush_lines=flush_lines,
                    ):
                        continue
                    if closed_loop and self._vise_auto_stop.wait(interval_sec):
                        break
                    send_msg2 = (
                        f"第 {counter + 1} 轮: 发送{lbl2}({cmd2})"
                        + ("" if closed_loop else "（开环按间隔发令）")
                    )
                    append_line(send_msg2 + "\n")
                    flush_lines()
                    self.log(f"虎钳自动测试: {send_msg2}", "INFO")
                    self._send_sync_quiet(cmd2)
                    t2 = self._vise_wait_after_cmd(
                        tgt2,
                        self._vise_auto_stop,
                        interval_sec,
                        closed_loop=closed_loop,
                    )
                    if t2 < 0:
                        if self._vise_auto_stop.is_set():
                            break
                        self._log_ms_auto_fault(
                            "虎钳自动测试",
                            f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2}超时/停止 "
                            f"{ms_bit_label(vcs_bit, self._query_ms_bit(vcs_bit))}",
                            append_line=append_line,
                            flush_lines=flush_lines,
                        )
                        continue
                    if closed_loop and not self._confirm_ms_bit(
                        vcs_bit,
                        tgt2,
                        tag="虎钳自动测试",
                        context=f"第{counter + 1}轮 {lbl2}后",
                        append_line=append_line,
                        flush_lines=flush_lines,
                    ):
                        continue
                    total_a += t1
                    total_b += t2
                    ok_rounds += 1
                    line = f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2} {t2:.2f}s\n"
                    append_line(line)
                    flush_lines()
                    self.log(f"虎钳自动测试: {line.strip()}", "INFO")
                    counter += 1
                    if closed_loop and (n == 0 or counter < n):
                        if self._vise_auto_stop.wait(interval_sec):
                            break
                flush_lines()
                avg_a = total_a / ok_rounds if ok_rounds else 0
                avg_b = total_b / ok_rounds if ok_rounds else 0
                n_str = f"{'∞ 无限' if n == 0 else str(n)}"
                self.parent.insert_test_result_block(
                    tw,
                    f"\n=== 虎钳自动测试结束：完成 {ok_rounds}/{n_str} 轮 ===\n"
                    f"平均松开: {avg_a:.2f}s | 平均夹紧: {avg_b:.2f}s\n",
                )
                self.log(
                    f"虎钳自动测试结束: {ok_rounds}/{n_str} 轮, 均值 {avg_a:.2f}s / {avg_b:.2f}s",
                    "INFO",
                )
            except Exception as e:
                self.log(f"虎钳自动测试异常: {e}", "ERROR")
            finally:
                self._vise_auto_stop.set()

        self._vise_auto_thread = threading.Thread(target=worker, daemon=True, name="ViseAutoTest")
        self._vise_auto_thread.start()
        self.log(
            f"虎钳自动测试: 已启动（{'无限' if n == 0 else str(n) + ' 轮'}，"
            f"间隔 {interval_ms} ms，MS.VCS 位反向）",
            "INFO",
        )

    def _stop_aux_auto_test(self) -> None:
        """停止辅助设备自动测试。"""
        self._aux_auto_stop.set()
        self.log("辅助设备自动测试: 已请求停止", "INFO")

    def _start_aux_auto_test(self) -> None:
        """按间隔与次数循环喷淋/吹渣/风扇/吸盘/照明/状态灯。"""
        from utils.chip_auger_auto_scenarios import format_cmd_for_log

        if self._aux_auto_thread is not None and self._aux_auto_thread.is_alive():
            self.log("辅助设备自动测试已在运行中", "WARNING")
            return
        try:
            interval_ms = int(float((self._aux_auto_interval_ms.text() or "2000").strip()))
        except ValueError:
            interval_ms = 2000
        interval_ms = max(50, min(interval_ms, 600_000))
        try:
            n = int(float((self._aux_auto_repeat_count.text() or "10").strip()))
        except ValueError:
            n = 10
        n = max(1, min(n, 100_000))
        interval_sec = interval_ms / 1000.0

        steps = (
            ("左喷淋开", "M7"),
            ("右喷淋开", "M8"),
            ("喷淋关", "M9"),
            ("前吹渣开", "M104"),
            ("中吹渣开", "M105"),
            ("后吹渣开", "M106"),
            ("吹渣关", "M107"),
            ("空气净化风扇开", "M102"),
            ("空气净化风扇关", "M103"),
            ("真空吸盘开", "M125"),
            ("真空吸盘关", "M126"),
            ("照明灯开", "M138"),
            ("照明灯关", "M139"),
            ("状态灯红色", "M244"),
            ("状态灯蓝色", "M245"),
            ("状态灯绿色", "M246"),
            ("主轴灯光开", "M247"),
            ("主轴灯光关", "M248"),
        )

        ui_ctx = self._peripheral_result_ui_context()
        tw = ui_ctx[0] if ui_ctx else None
        total_steps = len(steps)
        if tw is not None:
            self.parent._clear_text_widget_safe(tw)
            self.parent.insert_test_result_block(
                tw,
                f"=== 辅助设备自动测试（共 {n} 轮，间隔 {interval_ms} ms，"
                f"每轮 {total_steps} 步）===\n\n",
            )

        self._aux_auto_stop.clear()
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=4)

        def result_log(msg: str, *, flush: bool = False) -> None:
            """把辅助设备自动测试日志写入主日志和结果区。"""
            text = str(msg or "").rstrip()
            if not text:
                return
            self.log(f"辅助设备自动测试: {text}", "INFO")
            append_line(f"{text}\n")
            if flush:
                flush_lines()

        def worker() -> None:
            """后台循环执行辅助设备开/关自动测试。"""
            rounds_done = 0
            steps_done = 0
            try:
                for i in range(n):
                    if self._aux_auto_stop.is_set():
                        result_log(f"在第 {i + 1}/{n} 轮前已停止", flush=True)
                        break
                    result_log(f"—— 第 {i + 1}/{n} 轮开始 ——", flush=True)
                    stopped = False
                    for step_idx, (label, cmd) in enumerate(steps):
                        if self._aux_auto_stop.is_set():
                            stopped = True
                            break
                        step_no = step_idx + 1
                        result_log(
                            f"第 {i + 1}/{n} 轮 步骤 {step_no}/{total_steps}: "
                            f"{label} → {format_cmd_for_log(cmd)}"
                        )
                        # 同步静默发令：步骤详情由 result_log 写入测试结果
                        self.parent.send_command(
                            cmd, quick_debug_ui=False, log_level="DEBUG"
                        )
                        steps_done += 1
                        is_last = i == n - 1 and step_idx == len(steps) - 1
                        if not is_last and self._aux_auto_stop.wait(interval_sec):
                            stopped = True
                            break
                    if stopped:
                        result_log(
                            f"在第 {i + 1}/{n} 轮中已停止"
                            f"（本轮已执行到步骤 {step_idx + 1}/{total_steps}）",
                            flush=True,
                        )
                        break
                    rounds_done += 1
                    result_log(
                        f"第 {i + 1}/{n} 轮完成（{total_steps} 步）",
                        flush=True,
                    )
                else:
                    result_log(
                        f"全部轮次已完成：{rounds_done} 轮 / 共执行 {steps_done} 步",
                        flush=True,
                    )
                flush_lines()
                if tw is not None:
                    self.parent.insert_test_result_block(
                        tw,
                        f"\n=== 辅助设备自动测试结束：完成 {rounds_done}/{n} 轮，"
                        f"步骤累计 {steps_done} ===\n",
                    )
            except Exception as e:
                self.log(f"辅助设备自动测试异常: {e}", "ERROR")
                append_line(f"异常: {e}\n")
                flush_lines()
            finally:
                flush_lines()
                self._aux_auto_stop.set()

        self._aux_auto_thread = threading.Thread(
            target=worker, daemon=True, name="AuxAutoTest"
        )
        self._aux_auto_thread.start()
        self.log(
            f"辅助设备自动测试: 已启动（间隔 {interval_ms} ms，共 {n} 轮）",
            "INFO",
        )

    def _stop_chip_screw_auto_test(self) -> None:
        """停止排渣螺杆自动测试。"""
        self._chip_screw_auto_stop.set()
        self.log("排渣螺杆自动测试: 已请求停止", "INFO")

    def _on_chip_screw_auto_scenario_changed(self, *_args) -> None:
        """切换场景时更新说明与参数提示（实时相关场景不使用速度%）。"""
        from utils.chip_auger_auto_scenarios import SCENARIO_HINT

        sid = str(self._chip_screw_auto_scenario.currentData() or "")
        hint = SCENARIO_HINT.get(sid, "")
        if hasattr(self, "_chip_screw_auto_hint"):
            self._chip_screw_auto_hint.setText(hint)
        if hasattr(self, "_chip_screw_auto_param_tip"):
            if sid in ("realtime", "mixed_queue_rt"):
                tip = (
                    "本场景不使用上方「速度%」（实时指令为单字节、无速度参数；"
                    "队列+实时对照的队列开固定 100%）。综合套件/压力循环建议次数 1～2。中途可停止。"
                )
            elif sid == "speed_steps":
                tip = (
                    "本场景开速度固定 0/50/100%，不取上方「速度%」。"
                    "综合套件/压力循环建议次数 1～2。中途可停止。"
                )
            else:
                tip = (
                    "开速度取上方各螺杆「速度%」（速度阶梯场景固定 0/50/100）。"
                    "综合套件/压力循环建议次数 1～2。中途可停止。"
                )
            self._chip_screw_auto_param_tip.setText(tip)

    def _chip_screw_open_cmd(self, m_on: int) -> str:
        """按当前速度%生成队列开指令（Mxxx.000~100）。"""
        edit = (getattr(self, "_chip_screw_speed_edits", {}) or {}).get(m_on)
        try:
            p = float((edit.text() if edit is not None else "100") or "100")
        except ValueError:
            p = 100.0
        p = max(0.0, min(100.0, p))
        milli = int(round(p / 100.0 * 100))
        return f"M{m_on}.{milli:03d}"

    def _chip_screw_selected_keys(self) -> list[str]:
        """返回勾选的螺杆 key；若全未勾选则默认三路。"""
        keys = [k for k, cb in self._chip_screw_auto_checks.items() if cb.isChecked()]
        return keys or ["front", "left", "right"]

    def _start_chip_screw_auto_test(self) -> None:
        """按所选场景、间隔与次数循环执行螺杆自动测试。"""
        from utils.chip_auger_auto_scenarios import (
            SCENARIO_TITLE,
            build_chip_auger_steps,
            format_cmd_for_log,
        )

        if self._chip_screw_auto_thread is not None and self._chip_screw_auto_thread.is_alive():
            self.log("排渣螺杆自动测试已在运行中", "WARNING")
            return
        try:
            interval_ms = int(float((self._chip_screw_auto_interval_ms.text() or "500").strip()))
        except ValueError:
            interval_ms = 500
        interval_ms = max(50, min(interval_ms, 600_000))
        try:
            n = int(float((self._chip_screw_auto_repeat_count.text() or "1").strip()))
        except ValueError:
            n = 1
        n = max(1, min(n, 100_000))
        interval_sec = interval_ms / 1000.0

        scenario_id = str(self._chip_screw_auto_scenario.currentData() or "full_suite")
        scenario_title = SCENARIO_TITLE.get(scenario_id, scenario_id)
        screw_keys = self._chip_screw_selected_keys()
        steps = build_chip_auger_steps(
            scenario_id,
            speed_fn=self._chip_screw_open_cmd,
            screw_keys=screw_keys,
        )
        if not steps:
            self.log("排渣螺杆自动测试: 场景无步骤", "WARNING")
            return

        ui_ctx = self._peripheral_result_ui_context()
        tw = ui_ctx[0] if ui_ctx else None
        total_steps = len(steps)
        if tw is not None:
            self.parent._clear_text_widget_safe(tw)
            self.parent.insert_test_result_block(
                tw,
                f"=== 排渣螺杆自动测试 · {scenario_title}（共 {n} 轮，间隔 {interval_ms} ms，"
                f"螺杆={','.join(screw_keys)}，每轮 {total_steps} 步）===\n\n",
            )

        self._chip_screw_auto_stop.clear()
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=6)

        def result_log(msg: str, *, flush: bool = False) -> None:
            """把排渣螺杆自动测试日志写入主日志和结果区。"""
            text = str(msg or "").rstrip()
            if not text:
                return
            self.log(f"排渣螺杆自动测试: {text}", "INFO")
            append_line(f"{text}\n")
            if flush:
                flush_lines()

        def worker() -> None:
            """后台循环执行排渣螺杆多场景自动测试。"""
            rounds_done = 0
            steps_done = 0
            try:
                for i in range(n):
                    if self._chip_screw_auto_stop.is_set():
                        result_log(f"在第 {i + 1}/{n} 轮前已停止", flush=True)
                        break
                    result_log(
                        f"—— 第 {i + 1}/{n} 轮开始 [{scenario_title}] ——",
                        flush=True,
                    )
                    stopped = False
                    for step_idx, (label, cmd) in enumerate(steps):
                        if self._chip_screw_auto_stop.is_set():
                            stopped = True
                            break
                        step_no = step_idx + 1
                        if cmd == "" or cmd is None:
                            result_log(
                                f"第 {i + 1}/{n} 轮 步骤 {step_no}/{total_steps}: "
                                f"{label}（无指令/标记）"
                            )
                            steps_done += 1
                            continue
                        cmd_txt = format_cmd_for_log(cmd)
                        result_log(
                            f"第 {i + 1}/{n} 轮 步骤 {step_no}/{total_steps}: "
                            f"{label} → {cmd_txt}"
                        )
                        # 同步静默发令：步骤详情由 result_log 批量写入测试结果
                        self.parent.send_command(
                            cmd, quick_debug_ui=False, log_level="DEBUG"
                        )
                        steps_done += 1
                        is_last = i == n - 1 and step_idx == len(steps) - 1
                        if not is_last and self._chip_screw_auto_stop.wait(interval_sec):
                            stopped = True
                            break
                    if stopped:
                        result_log(
                            f"在第 {i + 1}/{n} 轮中已停止"
                            f"（本轮已执行到步骤 {step_idx + 1}/{total_steps}）",
                            flush=True,
                        )
                        break
                    rounds_done += 1
                    result_log(
                        f"第 {i + 1}/{n} 轮完成（{total_steps} 步）",
                        flush=True,
                    )
                else:
                    result_log(
                        f"全部轮次已完成：{rounds_done} 轮 / 共执行 {steps_done} 步",
                        flush=True,
                    )
                flush_lines()
                if tw is not None:
                    self.parent.insert_test_result_block(
                        tw,
                        f"\n=== 排渣螺杆自动测试结束：{scenario_title} · "
                        f"完成 {rounds_done}/{n} 轮，步骤累计 {steps_done} ===\n",
                    )
            except Exception as e:
                self.log(f"排渣螺杆自动测试异常: {e}", "ERROR")
                append_line(f"异常: {e}\n")
                flush_lines()
            finally:
                flush_lines()
                self._chip_screw_auto_stop.set()

        self._chip_screw_auto_thread = threading.Thread(
            target=worker, daemon=True, name="ChipScrewAutoTest"
        )
        self._chip_screw_auto_thread.start()
        self.log(
            f"排渣螺杆自动测试: 已启动 [{scenario_title}] "
            f"（间隔 {interval_ms} ms，共 {n} 轮，每轮 {total_steps} 步）",
            "INFO",
        )

    def _on_chip_stall_mode_changed(self, *_args) -> None:
        """切换堵转测试模式时更新说明。"""
        from utils.chip_auger_stall_test import STALL_MODE_META

        mid = str(self._chip_stall_mode.currentData() or "")
        for mode_id, _title, hint in STALL_MODE_META:
            if mode_id == mid:
                if hasattr(self, "_chip_stall_hint"):
                    self._chip_stall_hint.setText(hint)
                return

    def _chip_stall_selected_keys(self) -> list[str]:
        """返回堵转测试勾选的螺杆；全未勾选则默认三路。"""
        keys = [k for k, cb in self._chip_stall_checks.items() if cb.isChecked()]
        return keys or ["front", "left", "right"]

    def _stop_chip_stall_auto_test(self) -> None:
        """停止堵转保护自动测试。"""
        self._chip_stall_auto_stop.set()
        self.log("堵转保护自动测试: 已请求停止", "INFO")

    def _query_ms_fields(self) -> dict[str, int] | None:
        """同步发送 ? 并解析 MS 各字段（支持 0/1/2 等多值位）。"""
        from utils.chip_auger_stall_test import parse_ms_fields_from_status

        try:
            # 必须用 parent.send_command（同步）；self.send_command 是 async 队列，无回包
            resp = self.parent.send_command("?", quick_debug_ui=False, log_level="DEBUG")
        except Exception:
            return None
        text = (
            resp.decode("utf-8", errors="replace")
            if isinstance(resp, (bytes, bytearray))
            else (str(resp) if resp is not None else "")
        )
        return parse_ms_fields_from_status(text)

    def _start_chip_stall_auto_test(self) -> None:
        """启动堵转保护自动测试（模拟恢复序列 / 实机观察）。"""
        from utils.chip_auger_stall_test import (
            run_observe_protect,
            run_simulate_recover,
            stall_spec_summary,
        )

        if self._chip_stall_auto_thread is not None and self._chip_stall_auto_thread.is_alive():
            self.log("堵转保护自动测试已在运行中", "WARNING")
            return
        if self._chip_screw_auto_thread is not None and self._chip_screw_auto_thread.is_alive():
            self.log("请先停止「螺杆自动测试」再跑堵转保护", "WARNING")
            return

        mode = str(self._chip_stall_mode.currentData() or "simulate_recover")
        keys = self._chip_stall_selected_keys()
        mode_title = self._chip_stall_mode.currentText()
        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            self.parent.insert_test_result_block(
                ui_ctx[0],
                f"=== 堵转保护自动测试 · {mode_title}（螺杆={','.join(keys)}）===\n"
                f"{stall_spec_summary()}\n\n",
            )

        self._chip_stall_auto_stop.clear()

        def stop_wait(sec: float) -> bool:
            """等待停止事件或超时，供堵转测试中断。"""
            return self._chip_stall_auto_stop.wait(sec)

        def send(cmd: str | bytes) -> object:
            """同步静默下发堵转测试指令。"""
            # 工作线程同步静默发令，避免每步刷结果框导致 UI 心跳中断
            return self.parent.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

        def log_line(msg: str) -> None:
            """把堵转保护日志写入主日志。"""
            self.log(f"堵转保护: {msg}", "INFO")

        def worker() -> None:
            """后台执行堵转观察或模拟恢复流程。"""
            try:
                if mode == "observe_protect":
                    report = run_observe_protect(
                        keys,
                        send=send,
                        log=log_line,
                        stop_wait=stop_wait,
                        query_ms=self._query_ms_fields,
                        speed_fn=self._chip_screw_open_cmd,
                    )
                else:
                    report = run_simulate_recover(
                        keys,
                        send=send,
                        log=log_line,
                        stop_wait=stop_wait,
                        query_ms=self._query_ms_fields,
                        speed_fn=self._chip_screw_open_cmd,
                    )
                summary = report.summary()
                level = "INFO" if report.ok else "WARNING"
                self.log(f"堵转保护自动测试结束: {summary}", level)
                if ui_ctx and ui_ctx[0] is not None:
                    lines = [f"\n=== 堵转保护结束: {summary} ===\n"]
                    for r in report.results:
                        lines.append(
                            f"  {r.name}: {r.verdict} 恢复次数={r.recover_count} {r.detail}\n"
                        )
                    self.parent.insert_test_result_block(ui_ctx[0], "".join(lines))
            except Exception as e:
                self.log(f"堵转保护自动测试异常: {e}", "ERROR")
            finally:
                self._chip_stall_auto_stop.set()

        self._chip_stall_auto_thread = threading.Thread(
            target=worker, daemon=True, name="ChipStallAutoTest"
        )
        self._chip_stall_auto_thread.start()
        self.log(
            f"堵转保护自动测试: 已启动 [{mode_title}] 螺杆={','.join(keys)}",
            "INFO",
        )

    def _spindle_page_auto_busy(self) -> bool:
        """刀柄 / 探针 / 转速任一自动测试在跑则为 True。"""
        for th in (
            self._spindle_auto_thread,
            self._probe_auto_thread,
            self._spindle_speed_auto_thread,
            self._unclamp_pulse_auto_thread,
        ):
            if th is not None and th.is_alive():
                return True
        return False

    def _on_spindle_page_auto_kind_changed(self, *_args) -> None:
        """统一自动测试：按类型切换说明与参数可见性。"""
        from utils.spindle_speed_auto import (
            SCENARIO_HINT as SPINDLE_SPEED_HINT,
            SCENARIO_TITLE as SPINDLE_SPEED_TITLE,
        )

        kind = str(self._spindle_page_auto_kind.currentData() or "holder")
        is_speed = kind.startswith("speed:")
        is_probe = kind == "probe"
        is_holder = kind == "holder"
        is_principle = kind == "principle"
        is_unclamp26000 = kind == "unclamp26000"
        if hasattr(self, "_spindle_speed_params_host"):
            # 原理回归复用保持/基准转速；隐藏 XY 行
            self._spindle_speed_params_host.setVisible(is_speed or is_principle)
        self._spindle_auto_repeat_count.setVisible(is_holder)
        self._probe_auto_repeat_count.setVisible(is_probe)
        self._spindle_speed_rounds.setVisible(is_speed)
        if hasattr(self, "_unclamp_pulse_timeout_sec"):
            self._unclamp_pulse_timeout_sec.setVisible(is_unclamp26000)
            if hasattr(self, "_unclamp_pulse_timeout_label"):
                self._unclamp_pulse_timeout_label.setVisible(is_unclamp26000)
        sid = kind.split(":", 1)[-1] if is_speed else ""
        show_xy = sid in ("override_queue", "override_realtime", "full_suite")
        if hasattr(self, "_spindle_speed_xy_row_host"):
            self._spindle_speed_xy_row_host.setVisible(is_speed and show_xy)
        if hasattr(self, "_spindle_speed_xy_enable"):
            # 倍率扫描强制 XYZ，勾选框仅作说明
            self._spindle_speed_xy_enable.setEnabled(not show_xy)
            if show_xy:
                self._spindle_speed_xy_enable.setChecked(True)
        if hasattr(self, "_spindle_speed_list_edit"):
            self._spindle_speed_list_edit.setVisible(is_speed)
        if is_holder:
            hint = (
                "按周期上报 MS.CM（0松/1紧/6紧刀中/7松刀中→稳态）稳定后再反向发紧/松；"
                "4限位异常/5急停未知会立即报错；次数 0=无限。"
            )
        elif is_probe:
            hint = (
                "按周期上报 MS.PM（0升/1降/6下降中/7上升中→稳态）稳定后再反向发上/下；"
                "4限位异常/5急停未知会立即报错；次数 0=无限。"
            )
        elif is_principle:
            hint = (
                "对照固件：紧刀→M03 校验 |S|/|M|→绝对倍率→M04→风扇→"
                "松刀后 M03 应 Alarm:23（非 22）；基准转速取上方「转速」，保持取保持(ms)。"
            )
        elif is_unclamp26000:
            hint = (
                "主轴末端板 V1.0.50：M233 紧刀 → M234 松刀等 MS.CM=0 → 再 M233；"
                "全程不应 Alarm 23/29。限位路径正常机即可；"
                "脉冲上限路径需屏蔽松刀限位，超时见「松刀超时(s)」。"
            )
        else:
            hint = SPINDLE_SPEED_HINT.get(sid, SPINDLE_SPEED_TITLE.get(sid, ""))
        if hasattr(self, "_spindle_page_auto_hint"):
            self._spindle_page_auto_hint.setText(hint)

    def _stop_spindle_page_auto_test(self) -> None:
        """停止主轴页任一自动测试（刀柄/探针/转速）。"""
        self._spindle_auto_stop.set()
        self._probe_auto_stop.set()
        self._spindle_speed_auto_stop.set()
        self._unclamp_pulse_auto_stop.set()
        self.log("自动测试: 已请求停止", "INFO")
        try:
            self.parent.send_command("M05", quick_debug_ui=False, log_level="DEBUG")
        except Exception:
            pass

    def _start_spindle_page_auto_test(self) -> None:
        """按所选类型启动刀柄 / 探针 / 主轴转速自动测试。"""
        if self._spindle_page_auto_busy():
            self.log("自动测试已在运行中", "WARNING")
            return
        kind = str(self._spindle_page_auto_kind.currentData() or "holder")
        if kind == "principle":
            self._start_spindle_principle_auto_test()
        elif kind == "holder":
            self._start_spindle_auto_test()
        elif kind == "unclamp26000":
            self._start_unclamp_pulse_limit_auto_test()
        elif kind == "probe":
            self._start_probe_auto_test()
        elif kind.startswith("speed:"):
            self._start_spindle_speed_auto_test(kind.split(":", 1)[-1])
        else:
            self.log(f"未知自动测试类型: {kind}", "WARNING")

    def _start_spindle_principle_auto_test(self) -> None:
        """主轴原理回归：紧刀门控 / 指令转速 / 倍率 / 风扇 / Alarm:23。"""
        from utils.spindle_principle_auto import run_spindle_principle_auto

        if self._spindle_page_auto_busy():
            self.log("自动测试已在运行中", "WARNING")
            return
        try:
            base = int(float((self.spindle_speed_entry.text() or "3000").strip()))
        except ValueError:
            base = 3000
        base = max(100, min(base, 18000))
        try:
            hold_ms = int(float((self._spindle_speed_hold_ms.text() or "1500").strip()))
        except ValueError:
            hold_ms = 1500
        hold_ms = max(300, min(hold_ms, 30_000))

        ui_ctx = self._peripheral_result_ui_context()
        tw = ui_ctx[0] if ui_ctx else None
        if tw is not None:
            self.parent._clear_text_widget_safe(tw)
            self.parent.insert_test_result_block(
                tw,
                f"=== 主轴原理回归（基准S={base}，保持{hold_ms}ms）===\n"
                "对照 spindle_control / spindle_end：Alarm:23、|S:|/|M:|、"
                "M225–232/0xD0–D7、M108/M110\n\n",
            )

        self._spindle_speed_auto_stop.clear()
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=4)

        def stop_wait(sec: float) -> bool:
            """等待停止事件或超时，供主轴原理回归中断。"""
            return self._spindle_speed_auto_stop.wait(sec)

        def send(cmd: str | bytes) -> object:
            """同步下发主轴原理回归指令。"""
            return self.parent.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

        def query_status() -> str | None:
            """查询实时状态并解码为文本。"""
            try:
                resp = self.parent.send_command(
                    "?", quick_debug_ui=False, log_level="DEBUG"
                )
            except Exception:
                return None
            if isinstance(resp, (bytes, bytearray)):
                from core.wifi_wire import format_wifi_response_text

                text = format_wifi_response_text(bytes(resp))
                return text or bytes(resp).decode("utf-8", errors="replace")
            return str(resp) if resp is not None else None

        def wait_ms(bit: int, targets: tuple[int, ...], timeout: float) -> float:
            """轮询直至指定 MS 位落到目标值。"""
            return self._wait_for_ms_bit_in(
                bit, targets, self._spindle_speed_auto_stop, timeout_sec=timeout
            )

        def log_line(msg: str) -> None:
            """把主轴原理回归日志写入主日志和结果区。"""
            text = str(msg or "").rstrip()
            if not text:
                return
            self.log(f"主轴原理: {text}", "INFO")
            append_line(f"{text}\n")
            if text.startswith("──") or text.startswith("开始"):
                flush_lines()

        def worker() -> None:
            """后台执行主轴原理回归并回写汇总。"""
            try:
                report = run_spindle_principle_auto(
                    send=send,
                    log=log_line,
                    stop_wait=stop_wait,
                    query_status=query_status,
                    query_ms_bit=self._query_ms_bit,
                    wait_ms_bit=wait_ms,
                    base_rpm=base,
                    hold_sec=hold_ms / 1000.0,
                )
                flush_lines()
                level = "INFO" if report.ok else "WARNING"
                self.log(f"主轴原理回归结束: {report.summary()}", level)
                if tw is not None:
                    lines = "\n".join(
                        f"  {m:4}  {n}: {d}" for n, m, d in report.rows
                    )
                    self.parent.insert_test_result_block(
                        tw,
                        f"\n=== 主轴原理回归结束: {report.summary()} ===\n{lines}\n",
                    )
            except Exception as e:
                self.log(f"主轴原理回归异常: {e}", "ERROR")
                try:
                    send("M05")
                except Exception:
                    pass
            finally:
                self._spindle_speed_auto_stop.set()
                if self._spindle_speed_auto_thread is threading.current_thread():
                    self._spindle_speed_auto_thread = None

        self._spindle_speed_auto_thread = threading.Thread(
            target=worker, daemon=True, name="SpindlePrincipleAuto"
        )
        self._spindle_speed_auto_thread.start()
        self.log(f"主轴原理回归已启动（S={base}）", "INFO")

    def _start_unclamp_pulse_limit_auto_test(self) -> None:
        """主轴末端 V1.0.50：松刀 26000 脉冲上限专项（M233→M234→M233）。"""
        from utils.unclamp_pulse_limit_auto import (
            UNCLAMP_PULSE_LIMIT,
            run_unclamp_pulse_limit_auto,
        )

        if self._spindle_page_auto_busy():
            self.log("自动测试已在运行中", "WARNING")
            return
        try:
            timeout_sec = float((self._unclamp_pulse_timeout_sec.text() or "120").strip())
        except ValueError:
            timeout_sec = 120.0
        timeout_sec = max(30.0, min(timeout_sec, 300.0))

        ui_ctx = self._peripheral_result_ui_context()
        tw = ui_ctx[0] if ui_ctx else None
        if tw is not None:
            self.parent._clear_text_widget_safe(tw)
            self.parent.insert_test_result_block(
                tw,
                f"=== 松刀 {UNCLAMP_PULSE_LIMIT} 脉冲上限自检（V1.0.50）===\n"
                f"超时 {timeout_sec:.0f}s；脉冲路径需台架屏蔽松刀限位\n\n",
            )

        self._unclamp_pulse_auto_stop.clear()
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=3)

        def stop_wait(sec: float) -> bool:
            """等待停止事件或超时。"""
            return self._unclamp_pulse_auto_stop.wait(sec)

        def send(cmd: str | bytes) -> object:
            """同步下发松紧刀指令。"""
            return self.parent.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

        def query_status() -> str | None:
            """查询实时状态并解码为文本。"""
            try:
                resp = self.parent.send_command(
                    "?", quick_debug_ui=False, log_level="DEBUG"
                )
            except Exception:
                return None
            if isinstance(resp, (bytes, bytearray)):
                from core.wifi_wire import format_wifi_response_text

                text = format_wifi_response_text(bytes(resp))
                return text or bytes(resp).decode("utf-8", errors="replace")
            return str(resp) if resp is not None else None

        def wait_ms(bit: int, targets: tuple[int, ...], timeout: float) -> float:
            """轮询直至指定 MS 位落到目标值。"""
            return self._wait_for_ms_bit_in(
                bit, targets, self._unclamp_pulse_auto_stop, timeout_sec=timeout
            )

        def log_line(msg: str) -> None:
            """写入主日志与结果区。"""
            text = str(msg or "").rstrip()
            if not text:
                return
            self.log(f"松刀26000: {text}", "INFO")
            append_line(f"{text}\n")
            if text.startswith("──") or text.startswith("开始"):
                flush_lines()

        def worker() -> None:
            """后台执行松刀脉冲上限自检。"""
            try:
                report = run_unclamp_pulse_limit_auto(
                    send=send,
                    log=log_line,
                    stop_wait=stop_wait,
                    query_status=query_status,
                    query_ms_bit=self._query_ms_bit,
                    wait_ms_bit=wait_ms,
                    timeout_sec=timeout_sec,
                )
                flush_lines()
                level = "INFO" if report.ok else "WARNING"
                self.log(f"松刀26000上限自检结束: {report.summary()}", level)
                if tw is not None:
                    lines = "\n".join(
                        f"  {m:4}  {n}: {d}" for n, m, d in report.rows
                    )
                    self.parent.insert_test_result_block(
                        tw,
                        f"\n=== 松刀26000上限自检结束: {report.summary()} ===\n{lines}\n",
                    )
            except Exception as e:
                self.log(f"松刀26000上限自检异常: {e}", "ERROR")
            finally:
                self._unclamp_pulse_auto_stop.set()
                if self._unclamp_pulse_auto_thread is threading.current_thread():
                    self._unclamp_pulse_auto_thread = None

        self._unclamp_pulse_auto_thread = threading.Thread(
            target=worker, daemon=True, name="UnclampPulse26000Auto"
        )
        self._unclamp_pulse_auto_thread.start()
        self.log(
            f"松刀26000上限自检已启动（超时 {timeout_sec:.0f}s，"
            f"固件上限 {UNCLAMP_PULSE_LIMIT} 脉冲）",
            "INFO",
        )

    def _start_spindle_speed_auto_test(self, scenario: str | None = None) -> None:
        """启动主轴转速多场景自动测试。"""
        from utils.spindle_speed_auto import (
            SCENARIO_TITLE as SPINDLE_SPEED_TITLE,
            parse_speed_list,
            run_spindle_speed_auto,
        )

        if (
            self._spindle_speed_auto_thread is not None
            and self._spindle_speed_auto_thread.is_alive()
        ):
            self.log("主轴转速自动测试已在运行中", "WARNING")
            return
        if self._spindle_page_auto_busy():
            self.log("请先停止当前自动测试再切换类型", "WARNING")
            return

        if not scenario:
            kind = str(self._spindle_page_auto_kind.currentData() or "speed:full_suite")
            scenario = kind.split(":", 1)[-1] if kind.startswith("speed:") else "full_suite"
        scenario = str(scenario or "full_suite")
        title = SPINDLE_SPEED_TITLE.get(scenario, scenario)
        try:
            base = int(float((self.spindle_speed_entry.text() or "1000").strip()))
        except ValueError:
            base = 1000
        base = max(0, min(base, 100_000))
        speeds = parse_speed_list(self._spindle_speed_list_edit.text())
        try:
            hold_ms = int(float((self._spindle_speed_hold_ms.text() or "2000").strip()))
        except ValueError:
            hold_ms = 2000
        try:
            gap_ms = int(float((self._spindle_speed_gap_ms.text() or "500").strip()))
        except ValueError:
            gap_ms = 500
        try:
            rounds = int(float((self._spindle_speed_rounds.text() or "1").strip()))
        except ValueError:
            rounds = 1
        hold_ms = max(200, min(hold_ms, 600_000))
        gap_ms = max(50, min(gap_ms, 60_000))
        rounds = max(1, min(rounds, 100_000))
        try:
            xy_step = float((self._spindle_speed_xy_step.text() or "5").strip())
        except ValueError:
            xy_step = 5.0
        try:
            xy_feed = float((self._spindle_speed_xy_feed.text() or "2000").strip())
        except ValueError:
            xy_feed = 2000.0
        xy_step = max(0.1, min(xy_step, 50.0))
        xy_feed = max(50.0, min(xy_feed, 10000.0))
        try:
            z_step = float((self._spindle_speed_z_step.text() or self._spindle_speed_xy_step.text() or "5").strip())
        except ValueError:
            z_step = xy_step
        z_step = max(0.1, min(z_step, 50.0))
        # 倍率扫描强制 XYZ 联动（倍率/速率须运动中观测）
        if scenario in ("override_queue", "override_realtime", "full_suite"):
            xy_sync = True
        else:
            xy_sync = False

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            if scenario == "start_stop":
                head = (
                    f"=== 主轴转速自动测试 · {title}（S=100～18000 随机，"
                    f"保持{hold_ms}ms，间隔{gap_ms}ms，{rounds}轮）===\n\n"
                )
            elif xy_sync:
                head = (
                    f"=== 主轴转速自动测试 · {title}（基准S={base}，"
                    f"保持{hold_ms}ms，间隔{gap_ms}ms，{rounds}轮，"
                    f"XYZ同步 ΔXY={xy_step:g} ΔZ={z_step:g}mm F={xy_feed:g}）===\n\n"
                )
            else:
                head = (
                    f"=== 主轴转速自动测试 · {title}（基准S={base}，"
                    f"保持{hold_ms}ms，间隔{gap_ms}ms，{rounds}轮）===\n\n"
                )
            self.parent.insert_test_result_block(ui_ctx[0], head)

        self._spindle_speed_auto_stop.clear()
        tw = ui_ctx[0] if ui_ctx else None
        # 步骤日志同步写入右侧「测试结果」；批量刷新避免每步拖死 UI
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=5)

        def stop_wait(sec: float) -> bool:
            """等待停止事件或超时，供主轴转速测试中断。"""
            return self._spindle_speed_auto_stop.wait(sec)

        def send(cmd: str | bytes) -> object:
            """同步下发主轴转速测试指令。"""
            return self.parent.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

        def query_status() -> str | None:
            """查询实时状态并解码为文本。"""
            try:
                resp = self.parent.send_command("?", quick_debug_ui=False, log_level="DEBUG")
            except Exception:
                return None
            if isinstance(resp, (bytes, bytearray)):
                return resp.decode("utf-8", errors="replace")
            return str(resp) if resp is not None else None

        def log_line(msg: str) -> None:
            """把主轴转速测试日志写入主日志和结果区。"""
            text = str(msg or "").rstrip()
            if not text:
                return
            self.log(f"主轴转速: {text}", "INFO")
            append_line(f"{text}\n")
            # 轮次/分段标题立即刷出，便于右侧及时看到进度
            if text.startswith("第 ") or text.startswith("──"):
                flush_lines()

        def worker() -> None:
            """后台执行主轴转速阶梯/倍率扫描。"""
            try:
                report = run_spindle_speed_auto(
                    scenario,
                    base_rpm=base,
                    speed_steps=speeds,
                    send=send,
                    log=log_line,
                    stop_wait=stop_wait,
                    query_status=query_status,
                    rounds=rounds,
                    hold_sec=hold_ms / 1000.0,
                    gap_sec=gap_ms / 1000.0,
                    xy_sync=xy_sync,
                    xy_step_mm=xy_step,
                    z_step_mm=z_step,
                    xy_feed=xy_feed,
                )
                flush_lines()
                level = "INFO" if report.ok else "WARNING"
                self.log(f"主轴转速自动测试结束: {report.summary()}", level)
                if tw is not None:
                    self.parent.insert_test_result_block(
                        tw,
                        f"\n=== 主轴转速自动测试结束: {report.summary()} ===\n"
                        f"{report.detail}\n",
                    )
            except Exception as e:
                self.log(f"主轴转速自动测试异常: {e}", "ERROR")
                try:
                    send("M05")
                except Exception:
                    pass
            finally:
                flush_lines()
                self._spindle_speed_auto_stop.set()

        self._spindle_speed_auto_thread = threading.Thread(
            target=worker, daemon=True, name="SpindleSpeedAutoTest"
        )
        self._spindle_speed_auto_thread.start()
        if scenario == "start_stop":
            self.log(
                f"主轴转速自动测试: 已启动 [{title}] S=100～18000 {rounds}轮",
                "INFO",
            )
        else:
            self.log(
                f"主轴转速自动测试: 已启动 [{title}] 基准S={base} {rounds}轮",
                "INFO",
            )

    def _seed_ms_bits_if_empty(self) -> None:
        """周期 MS 缓存为空时补一次 ?，把结果写入 machstate（仅唤醒用）。"""
        from common.ms_verify import seed_ms_bits_from_query

        seed_ms_bits_from_query(
            lambda cmd="?": self.parent.send_command(
                cmd, quick_debug_ui=False, log_level="DEBUG"
            )
        )

    @staticmethod
    def _ms_wait_fail_reason(elapsed: float) -> str:
        """MS 等待失败原因（-2=故障态，-1=超时/停止）。"""
        return "故障态" if elapsed == -2.0 else "超时/停止"

    def _log_ms_auto_fault(
        self,
        tag: str,
        msg: str,
        *,
        append_line=None,
        flush_lines=None,
    ) -> None:
        """MS 状态异常：写 ERROR 日志与测试结果。"""
        line = f"[ERROR] {tag}: MS状态异常 — {msg}"
        self.log(line, "ERROR")
        if append_line is not None:
            append_line(f"{line}\n")
            if flush_lines is not None:
                flush_lines()

    def _confirm_ms_bit(
        self,
        bit_index: int,
        expected: int,
        *,
        tag: str,
        context: str,
        append_line=None,
        flush_lines=None,
    ) -> bool:
        """动作完成后再次核对周期 MS；不符则 ERROR。"""
        from common.ms_verify import verify_ms_bit

        ok, detail = verify_ms_bit(bit_index, expected, context=context)
        if not ok:
            self._log_ms_auto_fault(
                tag, detail, append_line=append_line, flush_lines=flush_lines
            )
        return ok

    def _query_ms_bit(self, bit_index: int) -> int | None:
        """读取周期上报缓存的 MS 指定位（支持 0～9 多值位，如 TD/CM/PM）。"""
        from common.state import get_ms_bit

        return get_ms_bit(bit_index)

    def _wait_for_ms_bit(self, bit_index: int, target: int, stop: threading.Event, timeout_sec: float = 30.0) -> float:
        """等待周期上报 MS 指定位达到目标值；返回耗时秒数，超时/停止返回 -1。"""
        return self._wait_for_ms_bit_in(bit_index, (target,), stop, timeout_sec=timeout_sec)

    def _wait_for_ms_bit_in(
        self,
        bit_index: int,
        targets: tuple[int, ...],
        stop: threading.Event,
        timeout_sec: float = 30.0,
    ) -> float:
        """根据自动上报的周期报文等待 MS 位落入 targets；超时/停止 -1，故障态 -2。"""
        from common.ms_verify import (
            DRAWBAR_FAULT_VALUES,
            PROBE_FAULT_VALUES,
            wait_ms_bit_in,
        )

        fault_values = None
        if bit_index == 28:
            fault_values = DRAWBAR_FAULT_VALUES
        elif bit_index == 29:
            fault_values = PROBE_FAULT_VALUES

        elapsed, _val = wait_ms_bit_in(
            bit_index,
            targets,
            stop,
            timeout_sec=timeout_sec,
            send_fn=lambda cmd="?": self.parent.send_command(
                cmd, quick_debug_ui=False, log_level="DEBUG"
            ),
            fault_values=fault_values,
        )
        return elapsed

    def _send_sync_quiet(self, cmd: str | bytes) -> object:
        """工作线程同步静默发令（不刷测试结果框）。"""
        return self.parent.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

    def _start_spindle_auto_test(self) -> None:
        """按周期上报 MS.CM 稳定后再反向发令并计时（M233 紧刀/M234 松刀）；次数=0 无限。"""
        if self._spindle_page_auto_busy():
            self.log("自动测试已在运行中", "WARNING")
            return
        try:
            n = int(float((self._spindle_auto_repeat_count.text() or "0").strip()))
        except ValueError:
            n = 0
        if n < 0:
            n = 0

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            label = (
                f"=== 刀柄紧松刀自动测试（周期 MS.CM 到位后再反向"
                f"{'无限' if n == 0 else str(n) + ' 轮'}）===\n\n"
            )
            self.parent.insert_test_result_block(ui_ctx[0], label)

        self._spindle_auto_stop.clear()
        total_a = total_b = 0.0
        ok_rounds = 0
        tw = ui_ctx[0] if ui_ctx else None
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=5)
        # CM: 0松 1紧 2中间 3运动(旧) 4限位异常 5急停未知 6紧刀中 7松刀中
        cm_bit = 28

        def worker() -> None:
            nonlocal total_a, total_b, ok_rounds
            try:
                self._seed_ms_bits_if_empty()
                counter = 0
                while True:
                    if self._spindle_auto_stop.is_set():
                        break
                    if n > 0 and counter >= n:
                        break
                    # 先等到松/紧稳态，再决定下一步；6/7 过渡态会继续等待
                    w_stable = self._wait_for_ms_bit_in(
                        cm_bit, (0, 1), self._spindle_auto_stop, timeout_sec=30.0
                    )
                    if w_stable < 0:
                        from common.ms_verify import ms_bit_label

                        self._log_ms_auto_fault(
                            "刀柄紧松刀自动测试",
                            f"第 {counter + 1} 轮等待 CM 稳定{self._ms_wait_fail_reason(w_stable)} "
                            f"{ms_bit_label(cm_bit, self._query_ms_bit(cm_bit))}",
                            append_line=append_line,
                            flush_lines=flush_lines,
                        )
                        if self._spindle_auto_stop.is_set():
                            break
                        continue
                    cur = self._query_ms_bit(cm_bit)
                    if cur is None:
                        self._log_ms_auto_fault(
                            "刀柄紧松刀自动测试",
                            f"第 {counter + 1} 轮读 MS.CM 失败（周期报文无 MS）",
                            append_line=append_line,
                            flush_lines=flush_lines,
                        )
                        if self._spindle_auto_stop.wait(0.5):
                            break
                        continue
                    if cur == 0:
                        # 当前松 → 先紧再松
                        cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = (
                            "M233",
                            "紧刀",
                            1,
                            "M234",
                            "松刀",
                            0,
                        )
                    else:
                        # 当前紧 → 先松再紧
                        cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = (
                            "M234",
                            "松刀",
                            0,
                            "M233",
                            "紧刀",
                            1,
                        )
                    self.log(
                        f"刀柄紧松刀自动测试: 第 {counter + 1} 轮 CM={cur} → {lbl1}({cmd1})",
                        "INFO",
                    )
                    self._send_sync_quiet(cmd1)
                    t1 = self._wait_for_ms_bit(
                        cm_bit, tgt1, self._spindle_auto_stop, timeout_sec=45.0
                    )
                    if t1 < 0:
                        from common.ms_verify import ms_bit_label

                        self._log_ms_auto_fault(
                            "刀柄紧松刀自动测试",
                            f"第 {counter + 1} 轮: {lbl1}{self._ms_wait_fail_reason(t1)} "
                            f"{ms_bit_label(cm_bit, self._query_ms_bit(cm_bit))}",
                            append_line=append_line,
                            flush_lines=flush_lines,
                        )
                        if self._spindle_auto_stop.is_set():
                            break
                        continue
                    if not self._confirm_ms_bit(
                        cm_bit,
                        tgt1,
                        tag="刀柄紧松刀自动测试",
                        context=f"第{counter + 1}轮 {lbl1}后",
                        append_line=append_line,
                        flush_lines=flush_lines,
                    ):
                        continue
                    self._send_sync_quiet(cmd2)
                    t2 = self._wait_for_ms_bit(
                        cm_bit, tgt2, self._spindle_auto_stop, timeout_sec=45.0
                    )
                    if t2 < 0:
                        from common.ms_verify import ms_bit_label

                        self._log_ms_auto_fault(
                            "刀柄紧松刀自动测试",
                            f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2}{self._ms_wait_fail_reason(t2)} "
                            f"{ms_bit_label(cm_bit, self._query_ms_bit(cm_bit))}",
                            append_line=append_line,
                            flush_lines=flush_lines,
                        )
                        if self._spindle_auto_stop.is_set():
                            break
                        continue
                    if not self._confirm_ms_bit(
                        cm_bit,
                        tgt2,
                        tag="刀柄紧松刀自动测试",
                        context=f"第{counter + 1}轮 {lbl2}后",
                        append_line=append_line,
                        flush_lines=flush_lines,
                    ):
                        continue
                    total_a += t1
                    total_b += t2
                    ok_rounds += 1
                    line = f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2} {t2:.2f}s\n"
                    append_line(line)
                    flush_lines()
                    self.log(f"刀柄紧松刀自动测试: {line.strip()}", "INFO")
                    counter += 1
                flush_lines()
                avg_a = total_a / ok_rounds if ok_rounds else 0
                avg_b = total_b / ok_rounds if ok_rounds else 0
                n_str = f"{'∞ 无限' if n == 0 else str(n)}"
                self.parent.insert_test_result_block(
                    tw,
                    f"\n=== 刀柄紧松刀自动测试结束：完成 {ok_rounds}/{n_str} 轮 ===\n"
                    f"平均: {avg_a:.2f}s / {avg_b:.2f}s\n",
                )
                self.log(
                    f"刀柄紧松刀自动测试结束: {ok_rounds}/{n_str} 轮, "
                    f"均值 {avg_a:.2f}s / {avg_b:.2f}s",
                    "INFO",
                )
            except Exception as e:
                self.log(f"刀柄紧松刀自动测试异常: {e}", "ERROR")
            finally:
                flush_lines()
                self._spindle_auto_stop.set()

        self._spindle_auto_thread = threading.Thread(
            target=worker, daemon=True, name="SpindleAutoTest"
        )
        self._spindle_auto_thread.start()
        self.log(
            f"刀柄紧松刀自动测试: 已启动（{'无限' if n == 0 else str(n) + ' 轮'}，"
            f"周期 MS.CM 到位后反向）",
            "INFO",
        )

    def _start_probe_auto_test(self) -> None:
        """按周期上报 MS.PM 稳定后再反向发令并计时（M121 上移/M122 下移）；次数=0 无限。"""
        if self._spindle_page_auto_busy():
            self.log("自动测试已在运行中", "WARNING")
            return
        try:
            n = int(float((self._probe_auto_repeat_count.text() or "0").strip()))
        except ValueError:
            n = 0
        if n < 0:
            n = 0

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            label = (
                f"=== 探针自动测试（周期 MS.PM 到位后再反向"
                f"{'无限' if n == 0 else str(n) + ' 轮'}）===\n\n"
            )
            self.parent.insert_test_result_block(ui_ctx[0], label)

        self._probe_auto_stop.clear()
        total_a = total_b = 0.0
        ok_rounds = 0
        tw = ui_ctx[0] if ui_ctx else None
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=5)
        # PM: 0升 1降 2中间 3运动(旧) 4限位异常 5急停未知 6下降中 7上升中
        pm_bit = 29

        def worker() -> None:
            """后台循环执行探针升降自动测试。"""
            nonlocal total_a, total_b, ok_rounds
            try:
                self._seed_ms_bits_if_empty()
                counter = 0
                while True:
                    if self._probe_auto_stop.is_set():
                        break
                    if n > 0 and counter >= n:
                        break
                    # 先等到升/降稳态，再决定下一步；中间/运动中不发令
                    w_stable = self._wait_for_ms_bit_in(
                        pm_bit, (0, 1), self._probe_auto_stop, timeout_sec=30.0
                    )
                    if w_stable < 0:
                        from common.ms_verify import ms_bit_label

                        self._log_ms_auto_fault(
                            "探针自动测试",
                            f"第 {counter + 1} 轮等待 PM 稳定{self._ms_wait_fail_reason(w_stable)} "
                            f"{ms_bit_label(pm_bit, self._query_ms_bit(pm_bit))}",
                            append_line=append_line,
                            flush_lines=flush_lines,
                        )
                        if self._probe_auto_stop.is_set():
                            break
                        continue
                    cur = self._query_ms_bit(pm_bit)
                    if cur is None:
                        self._log_ms_auto_fault(
                            "探针自动测试",
                            f"第 {counter + 1} 轮读 MS.PM 失败（周期报文无 MS）",
                            append_line=append_line,
                            flush_lines=flush_lines,
                        )
                        if self._probe_auto_stop.wait(0.5):
                            break
                        continue
                    if cur == 0:
                        cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = (
                            "M122",
                            "下移",
                            1,
                            "M121",
                            "上移",
                            0,
                        )
                    else:
                        cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = (
                            "M121",
                            "上移",
                            0,
                            "M122",
                            "下移",
                            1,
                        )
                    self.log(
                        f"探针自动测试: 第 {counter + 1} 轮 PM={cur} → {lbl1}({cmd1})",
                        "INFO",
                    )
                    self._send_sync_quiet(cmd1)
                    t1 = self._wait_for_ms_bit(
                        pm_bit, tgt1, self._probe_auto_stop, timeout_sec=45.0
                    )
                    if t1 < 0:
                        from common.ms_verify import ms_bit_label

                        self._log_ms_auto_fault(
                            "探针自动测试",
                            f"第 {counter + 1} 轮: {lbl1}{self._ms_wait_fail_reason(t1)} "
                            f"{ms_bit_label(pm_bit, self._query_ms_bit(pm_bit))}",
                            append_line=append_line,
                            flush_lines=flush_lines,
                        )
                        if self._probe_auto_stop.is_set():
                            break
                        continue
                    if not self._confirm_ms_bit(
                        pm_bit,
                        tgt1,
                        tag="探针自动测试",
                        context=f"第{counter + 1}轮 {lbl1}后",
                        append_line=append_line,
                        flush_lines=flush_lines,
                    ):
                        continue
                    self._send_sync_quiet(cmd2)
                    t2 = self._wait_for_ms_bit(
                        pm_bit, tgt2, self._probe_auto_stop, timeout_sec=45.0
                    )
                    if t2 < 0:
                        from common.ms_verify import ms_bit_label

                        self._log_ms_auto_fault(
                            "探针自动测试",
                            f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2}{self._ms_wait_fail_reason(t2)} "
                            f"{ms_bit_label(pm_bit, self._query_ms_bit(pm_bit))}",
                            append_line=append_line,
                            flush_lines=flush_lines,
                        )
                        if self._probe_auto_stop.is_set():
                            break
                        continue
                    if not self._confirm_ms_bit(
                        pm_bit,
                        tgt2,
                        tag="探针自动测试",
                        context=f"第{counter + 1}轮 {lbl2}后",
                        append_line=append_line,
                        flush_lines=flush_lines,
                    ):
                        continue
                    total_a += t1
                    total_b += t2
                    ok_rounds += 1
                    line = f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2} {t2:.2f}s\n"
                    append_line(line)
                    flush_lines()
                    self.log(f"探针自动测试: {line.strip()}", "INFO")
                    counter += 1
                flush_lines()
                avg_a = total_a / ok_rounds if ok_rounds else 0
                avg_b = total_b / ok_rounds if ok_rounds else 0
                n_str = f"{'∞ 无限' if n == 0 else str(n)}"
                self.parent.insert_test_result_block(
                    tw,
                    f"\n=== 探针自动测试结束：完成 {ok_rounds}/{n_str} 轮 ===\n"
                    f"平均: {avg_a:.2f}s / {avg_b:.2f}s\n",
                )
                self.log(
                    f"探针自动测试结束: {ok_rounds}/{n_str} 轮, "
                    f"均值 {avg_a:.2f}s / {avg_b:.2f}s",
                    "INFO",
                )
            except Exception as e:
                self.log(f"探针自动测试异常: {e}", "ERROR")
            finally:
                flush_lines()
                self._probe_auto_stop.set()

        self._probe_auto_thread = threading.Thread(
            target=worker, daemon=True, name="ProbeAutoTest"
        )
        self._probe_auto_thread.start()
        self.log(
            f"探针自动测试: 已启动（{'无限' if n == 0 else str(n) + ' 轮'}，"
            f"周期 MS.PM 到位后反向）",
            "INFO",
        )
    
    def spindle_forward(self):
        """主轴正转"""
        speed = self.spindle_speed_entry.text()
        if speed:
            self.send_command(f"M03 S{speed}")

    def spindle_reverse(self):
        """主轴反转（M04）；需已紧刀，否则固件 Alarm:23。"""
        speed = self.spindle_speed_entry.text()
        if speed:
            self.send_command(f"M04 S{speed}")
