import random
import re
import threading
import time
from typing import Any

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
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from utils.chip_auger_auto_scenarios import (
    SCENARIO_HINT,
    SCENARIO_META,
    SCENARIO_TITLE,
    build_chip_auger_steps,
    format_cmd_for_log,
)
from utils.chip_auger_stall_test import (
    STALL_MODE_META,
    parse_ms_fields_from_status,
    run_observe_protect,
    run_simulate_recover,
    stall_spec_summary,
)
from utils.magazine_coords import (
    DEFAULT_MAGAZINE_COORDS,
    DEFAULT_MAGAZINE_COORDS_BATCH,
    MAGAZINE_OFFSETS_HORIZ,
    MAGAZINE_OFFSETS_VERT,
    compute_magazine_coords_from_tool1,
    format_magazine_coord_batch,
    magazine_slot_xyz,
)
from utils.spindle_speed_auto import (
    SCENARIO_HINT as SPINDLE_SPEED_HINT,
    SCENARIO_META as SPINDLE_SPEED_META,
    SCENARIO_TITLE as SPINDLE_SPEED_TITLE,
    parse_speed_list,
    run_spindle_speed_auto,
)

from ui.qt_style import FONT_MONO, FONT_UI_SMALL, PAD_PAGE, make_scroll_page, make_scroll_text, tune_push_button, ui_font

# 从 $T 等回包原始字节中抓取 Grbl 风格 $N=value。
# 值必须严格匹配数值 token，避免把同一缓冲里紧挨着的其它帧（如 0x06 载荷「R」、CRC、FA）吃进「数值」导致 0.153R 类乱码。
_TOOL_SETTING_DOLLAR_LINE_RE = re.compile(
    rb"\$([0-9]{1,4})\s*=\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
)
# 对刀页粘贴块行：与 utils.magazine_coords 一致
_TOOL_SETTING_BATCH_LINE_RE = re.compile(
    r"(?m)^\s*\$([0-9]{1,4})\s*=\s*([^\r\n#]+?)\s*$"
)
# 兼容旧名（自测 / 对刀页内部）
_DEFAULT_MAGAZINE_COORDS_BATCH = DEFAULT_MAGAZINE_COORDS_BATCH
_DEFAULT_MAGAZINE_COORDS = DEFAULT_MAGAZINE_COORDS
_MAGAZINE_OFFSETS_VERT = MAGAZINE_OFFSETS_VERT
_MAGAZINE_OFFSETS_HORIZ = MAGAZINE_OFFSETS_HORIZ

_RFID_TOOL_DATA_FIELD_KEYS = ("T", "C", "A", "BD", "HD", "SD", "P", "BL", "SL", "O", "F", "U")
_RFID_TOOL_DATA_FIELD_LABELS = {
    "T": "刀类",
    "C": "涂层",
    "A": "角度",
    "BD": "刀刃直径",
    "HD": "刀柄直径",
    "SD": "刀肩直径",
    "P": "螺距",
    "BL": "刃长",
    "SL": "刀肩长",
    "O": "总长",
    "F": "刃数",
    "U": "使用时间",
}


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


def _decode_ascii_hex_dump(data: bytes) -> bytes | None:
    """将 ASCII 十六进制转储解码为字节串。"""
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        return None
    compact = "".join(text.split())
    if not compact or len(compact) % 2 != 0:
        return None
    if not all(c in "0123456789abcdefABCDEF" for c in compact):
        return None
    try:
        decoded = bytes.fromhex(compact)
    except ValueError:
        return None
    return decoded if decoded and decoded != data else None


def _rfid_response_candidates(response: Any) -> list[bytes]:
    """将 RFID 响应整理为可继续解析的字节候选列表。"""
    if response is None:
        return []
    if isinstance(response, bytes):
        raw = response
    else:
        text = str(response).strip()
        try:
            raw = bytes.fromhex("".join(text.split()))
        except ValueError:
            raw = text.encode("utf-8", errors="replace")

    candidates: list[bytes] = []
    for item in (raw, _decode_ascii_hex_dump(raw)):
        if item and item not in candidates:
            candidates.append(item)
    return candidates


def _rfid_frame_payloads(data: bytes) -> list[bytes]:
    """从 RFID 响应中的 FE FE...FA 帧提取载荷。"""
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


def _rfid_response_byte_blobs(response: Any) -> list[bytes]:
    """递归展开 RFID 响应中的原始字节、十六进制和帧载荷。"""
    byte_blobs: list[bytes] = []
    for candidate in _rfid_response_candidates(response):
        queue = [candidate]
        while queue:
            blob = queue.pop(0)
            if not blob or blob in byte_blobs:
                continue
            byte_blobs.append(blob)
            decoded = _decode_ascii_hex_dump(blob)
            if decoded and decoded not in byte_blobs:
                queue.append(decoded)
            for payload in _rfid_frame_payloads(blob):
                if payload and payload not in byte_blobs:
                    queue.append(payload)
    return byte_blobs


def _extract_rfid_tool_data(response: Any) -> list[Any] | None:
    """从 RFID 读取响应中提取 toolData 列表（含分条 T 格式合并）。"""
    from core.tool_data_format import (
        extract_ascii_via_fe_fe_payloads,
        merge_tool_data_messages,
        _iter_tool_data_objects,
    )

    all_objects: list[dict] = []
    for candidate in _rfid_response_candidates(response):
        byte_blobs = _rfid_response_byte_blobs(candidate)
        text_blobs: list[str] = []
        for blob in byte_blobs:
            try:
                text_blobs.append(extract_ascii_via_fe_fe_payloads(blob))
            except Exception:
                pass
            try:
                text_blobs.append(blob.decode("utf-8", errors="replace"))
            except Exception:
                pass
        for text in text_blobs:
            if "toolData" not in text:
                continue
            all_objects.extend(_iter_tool_data_objects(text))
    if not all_objects:
        return None
    return merge_tool_data_messages(all_objects)


def _format_rfid_tool_slot(tool_data: list[Any] | None, tool_no: int) -> str | None:
    """格式化指定刀号对应的 RFID toolData 槽位内容。"""
    if not tool_data:
        return None
    slot_idx = tool_no - 1
    if slot_idx < 0 or slot_idx >= len(tool_data):
        return f"刀号 {tool_no} 对应槽位 {slot_idx}，但读回 toolData 只有 {len(tool_data)} 个槽位\n"
    row = tool_data[slot_idx]
    if not isinstance(row, (list, tuple)):
        return f"刀号 {tool_no} 对应槽位 {slot_idx}: 非列表数据 {row!r}\n"
    lines = [f"  —— 刀号 {tool_no} / 槽位 {slot_idx} · toolData 解析 ——"]
    for pos, key in enumerate(_RFID_TOOL_DATA_FIELD_KEYS):
        label = _RFID_TOOL_DATA_FIELD_LABELS.get(key, key)
        value = row[pos] if pos < len(row) else "—（载荷缺列）"
        lines.append(f"      {label}({key}): {value}")
    if len(row) > len(_RFID_TOOL_DATA_FIELD_KEYS):
        lines.append(f"      （额外字段 {len(row) - len(_RFID_TOOL_DATA_FIELD_KEYS)} 列: {row[len(_RFID_TOOL_DATA_FIELD_KEYS):]!r}）")
    return "\n".join(lines) + "\n"


def _parse_rfid_write_fields(cmd: str) -> dict[str, str]:
    """解析 RFID 写入命令中的字段键值。"""
    fields: dict[str, str] = {}
    for token in (cmd or "").split("|"):
        token = token.strip()
        if not token or token == "$":
            continue
        m = re.match(r"([A-Z]+)(.*)", token, flags=re.IGNORECASE)
        if m:
            fields[m.group(1).upper()] = m.group(2).strip()
    return fields


def _rfid_values_equal(expected: str, actual: Any) -> bool:
    """按数值容差或文本相等比较 RFID 字段值。"""
    if actual is None:
        return False
    exp_text = str(expected).strip()
    act_text = str(actual).strip()
    try:
        return abs(float(exp_text) - float(act_text)) <= 0.001
    except (TypeError, ValueError):
        return exp_text == act_text


def _compare_rfid_tool_data(cmd: str, tool_data: list[Any] | None) -> tuple[bool, str]:
    """比较 RFID 写入命令与读回 toolData 是否一致。"""
    expected = _parse_rfid_write_fields(cmd)
    try:
        tool_no = int(float(expected.get("N", "0")))
    except ValueError:
        return False, "写入命令中刀号 N 无效"
    if not tool_data:
        return False, "读回数据中没有 toolData"

    expected_values = [expected.get(key, "") for key in _RFID_TOOL_DATA_FIELD_KEYS]
    slot_idx = tool_no - 1
    if slot_idx < 0:
        return False, f"写入命令中刀号 N 无效: {tool_no}"
    if slot_idx >= len(tool_data):
        return False, f"刀号 {tool_no} 对应槽位 {slot_idx}，但读回 toolData 只有 {len(tool_data)} 个槽位"

    row = tool_data[slot_idx]
    if not isinstance(row, (list, tuple)):
        return False, f"刀号 {tool_no} 对应槽位 {slot_idx} 不是列表数据: {row!r}"
    if len(row) < len(_RFID_TOOL_DATA_FIELD_KEYS):
        return False, f"刀号 {tool_no} 对应槽位 {slot_idx} 数据列不足: 期望 {len(_RFID_TOOL_DATA_FIELD_KEYS)} 列，实际 {len(row)} 列"

    mismatches = []
    for pos, key in enumerate(_RFID_TOOL_DATA_FIELD_KEYS):
        exp_val = expected_values[pos]
        act_val = row[pos]
        if not _rfid_values_equal(exp_val, act_val):
            label = _RFID_TOOL_DATA_FIELD_LABELS.get(key, key)
            mismatches.append(f"{label}({key}) 期望 {exp_val}，实际 {act_val}")
    if not mismatches:
        return True, f"刀号 {tool_no} 校验通过（刀位 {tool_no} 对应槽位 {slot_idx}）"

    details = "\n".join(f"    - {item}" for item in mismatches)
    actual = list(row[: len(_RFID_TOOL_DATA_FIELD_KEYS)])
    return (
        False,
        f"刀号 {tool_no} 校验失败（刀位 {tool_no} 对应槽位 {slot_idx}）\n"
        f"    期望: {expected_values}\n"
        f"    实际: {actual}\n"
        f"{details}",
    )


def _tool_setting_magazine_rows(start_param: int, orientation: str) -> list[tuple[int, str, str]]:
    """对刀仪参数：$210–$227（竖）、$228–$245（横），默认值取自内置刀库坐标表。"""
    names = ("1号刀", "2号刀", "3号刀", "4号刀", "5号刀", "对刀仪")
    rows: list[tuple[int, str, str]] = []
    for slot, name in enumerate(names):
        xyz = magazine_slot_xyz(_DEFAULT_MAGAZINE_COORDS, start_param, slot)
        p = start_param + slot * 3
        for axis, v in zip("XYZ", xyz):
            rows.append((p, f"刀库{orientation}·{name}{axis}坐标", f"{v:.3f}"))
            p += 1
    return rows


class PeripheralTestModule:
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
        self._rfid_auto_stop = threading.Event()
        self._rfid_auto_stop.set()
        self._rfid_auto_thread = None
        self._rfid_auto_result_lock = threading.Lock()
        self._rfid_auto_result_pending: list[str] = []
        self._rfid_auto_result_flush_scheduled = False
        self._tool_setting_entries: dict[int, QLineEdit] = {}
        self._peripheral_tab = None
        self._peripheral_splitter = None
        self._rfid_n = QLineEdit("1")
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
        self._rfid_auto_interval_ms = QLineEdit("1500")
        self._rfid_auto_tools_edit = QLineEdit("1-5")
        self._rfid_auto_round_count = QLineEdit("1")
        self._rfid_p43 = QLineEdit("50")
        self._rfid_p46 = QLineEdit("20")
        self._probe_auto_repeat_count = QLineEdit("0")
        self._spindle_auto_stop = threading.Event()
        self._spindle_auto_stop.set()
        self._spindle_auto_thread = None
        self._spindle_auto_repeat_count = QLineEdit("0")
        self._spindle_speed_auto_stop = threading.Event()
        self._spindle_speed_auto_stop.set()
        self._spindle_speed_auto_thread = None
        # 主轴页统一自动测试：刀柄 / 探针 / 转速场景
        self._spindle_page_auto_kind = QComboBox()
        self._spindle_page_auto_kind.addItem("刀柄紧松刀", "holder")
        self._spindle_page_auto_kind.addItem("探针升降", "probe")
        for sid, title, _h in SPINDLE_SPEED_META:
            self._spindle_page_auto_kind.addItem(f"转速·{title}", f"speed:{sid}")
        idx = self._spindle_page_auto_kind.findData("speed:full_suite")
        if idx >= 0:
            self._spindle_page_auto_kind.setCurrentIndex(idx)
        self._spindle_speed_list_edit = QLineEdit("1000,3000,6000,10000")
        self._spindle_speed_hold_ms = QLineEdit("2000")
        self._spindle_speed_gap_ms = QLineEdit("500")
        self._spindle_speed_rounds = QLineEdit("1")
        self._chip_screw_auto_stop = threading.Event()
        self._chip_screw_auto_stop.set()
        self._chip_screw_auto_thread = None
        self._chip_screw_auto_interval_ms = QLineEdit("500")
        self._chip_screw_auto_repeat_count = QLineEdit("2")
        self._chip_screw_auto_scenario = QComboBox()
        for sid, title, _hint in SCENARIO_META:
            self._chip_screw_auto_scenario.addItem(title, sid)
        # 默认综合套件，覆盖多场景
        idx = self._chip_screw_auto_scenario.findData("full_suite")
        if idx >= 0:
            self._chip_screw_auto_scenario.setCurrentIndex(idx)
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
        for mid, title, _hint in STALL_MODE_META:
            self._chip_stall_mode.addItem(title, mid)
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
        self._tool_change_auto_checks: list[QCheckBox] = []
        for i in range(1, 6):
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
        """切换到外设测试页时重新应用结果区分隔比例。"""
        if self._peripheral_tab is None:
            return
        if self.notebook.currentWidget() is self._peripheral_tab:
            self._apply_peripheral_result_sash()

    def _pbtn(self, text, slot, small=True, max_width=0, min_width=0):
        """创建外设页统一样式按钮并绑定回调。"""
        b = QPushButton(text)
        if small:
            b.setFont(ui_font(8))
            tune_push_button(b, role="compact")
        else:
            tune_push_button(b, role="default")
        if min_width > 0:
            b.setMinimumWidth(int(min_width))
        if max_width > 0:
            b.setMaximumWidth(int(max_width))
        b.clicked.connect(lambda checked=False: slot())
        return b

    def _scroll_tab(self, title):
        """创建带滚动区域的外设子标签页。"""
        tab = QWidget()
        self.peripheral_notebook.addTab(tab, title)
        scroll, inner, lay = make_scroll_page(tab)
        tab_layout = QVBoxLayout(tab)
        tab_layout.setContentsMargins(0, 0, 0, 0)
        tab_layout.addWidget(scroll)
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

        self.create_spindle_tab()
        self.create_tool_changer_tab()
        self.create_subcontroller_tab()
        self.create_auxiliary_tab()
        self.create_vise_tab()
        self.create_tool_setting_tab()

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

    def create_auxiliary_tab(self):
        """创建喷淋、吹渣和其他辅助设备控制页。"""
        _inner, tab_layout = self._scroll_tab("辅助设备")

        sections = (
            (
                "喷淋控制",
                (("左喷淋开", "M7"), ("右喷淋开", "M8"), ("喷淋关", "M9")),
                2,
                72,
            ),
            (
                "吹渣控制",
                (
                    ("前吹渣开", "M104"),
                    ("中吹渣开", "M105"),
                    ("后吹渣开", "M106"),
                    ("吹渣关", "M107"),
                ),
                2,
                72,
            ),
            (
                "其他设备",
                (
                    ("空气净化风扇开", "M102"),
                    ("空气净化风扇关", "M103"),
                    ("真空吸盘开", "M125"),
                    ("真空吸盘关", "M126"),
                    ("照明灯开", "M138"),
                    ("照明灯关", "M139"),
                ),
                2,
                96,
            ),
        )

        row = QHBoxLayout()
        row.setSpacing(8)
        for title, items, cols, max_width in sections:
            group = QGroupBox(title)
            group_l = QVBoxLayout(group)
            group_l.setContentsMargins(6, 10, 6, 6)
            group_l.addLayout(self._btn_grid(items, cols=cols, max_width=max_width))
            row.addWidget(group)
        tab_layout.addLayout(row)

        auto_gb = QGroupBox("自动测试")
        auto_l = QVBoxLayout(auto_gb)
        auto_l.setContentsMargins(6, 10, 6, 6)
        auto_l.setSpacing(4)
        auto_hint = QLabel(
            "每轮依次：喷淋开→关、吹渣开→关、空气净化风扇开→关、真空吸盘开→关、照明灯开→关。"
        )
        auto_hint.setFont(QFont(FONT_UI_SMALL, 9))
        auto_hint.setWordWrap(True)
        auto_l.addWidget(auto_hint)
        auto_row = QHBoxLayout()
        auto_row.setSpacing(6)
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

    def create_vise_tab(self):
        """创建虎钳队列指令和实时指令测试页。"""
        _inner, layout = self._scroll_tab("虎钳")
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
            "按 MS.VCS 位状态发反向指令（松开M241 / 夹紧M242）并计时；"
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

    def create_tool_changer_tab(self):
        """刀库测试（简化 Qt 布局，保留核心业务控件）"""
        _inner, lay = self._scroll_tab("刀库测试")
        tc = QGroupBox("刀库控制")
        tc_l = QVBoxLayout(tc)
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("刀号:"))
        self.tool_number_entry = QLineEdit("1")
        self.tool_number_entry.setMaximumWidth(80)
        row1.addWidget(self.tool_number_entry)
        row1.addWidget(self._pbtn("换刀", self.change_tool))
        row1.addWidget(self._pbtn("对刀", lambda: self.send_command("M124")))
        row1.addStretch()
        tc_l.addLayout(row1)
        row2 = QHBoxLayout()
        for t, c in (
            ("开门", "M117"), ("关门", "M118"), ("获取刀库信息", "$T"),
            ("读取全部刀信息", "$A"), ("重置刀库舵机零位", "M123"),
        ):
            row2.addWidget(self._pbtn(t, lambda cmd=c: self.send_command(cmd)))
        tc_l.addLayout(row2)
        door = QHBoxLayout()
        self._door_auto_repeat_count = QLineEdit("0")
        door.addWidget(QLabel("开门关门自动测 次数(0=无限):"))
        door.addWidget(self._door_auto_repeat_count)
        door.addWidget(self._pbtn("开始", self._start_door_open_close_auto_test))
        door.addWidget(self._pbtn("停止", self._stop_door_open_close_auto_test))
        tc_l.addLayout(door)

        tool_chg = QHBoxLayout()
        tool_chg.setSpacing(6)
        tool_chg.addWidget(QLabel("反复换刀自动测"))
        tool_chg.addWidget(QLabel("刀号:"))
        for cb in self._tool_change_auto_checks:
            tool_chg.addWidget(cb)
        tool_chg.addWidget(QLabel("间隔(ms):"))
        self._tool_change_auto_interval_ms.setMaximumWidth(72)
        tool_chg.addWidget(self._tool_change_auto_interval_ms)
        tool_chg.addWidget(QLabel("次数:"))
        self._tool_change_auto_repeat_count.setMaximumWidth(72)
        tool_chg.addWidget(self._tool_change_auto_repeat_count)
        tool_chg.addWidget(self._pbtn("开始", self._start_tool_change_auto_test, max_width=52))
        tool_chg.addWidget(self._pbtn("停止", self._stop_tool_change_auto_test, max_width=52))
        tool_chg.addStretch(1)
        tc_l.addLayout(tool_chg)
        lay.addWidget(tc)

        rfid_frame = QGroupBox("RFID 数据写入")
        rfid_l = QVBoxLayout(rfid_frame)
        rfid_l.setContentsMargins(8, 14, 8, 8)
        rfid_l.setSpacing(4)

        param_grid = QGridLayout()
        param_grid.setHorizontalSpacing(6)
        param_grid.setVerticalSpacing(4)
        param_specs = (
            (0, 0, "N 刀号", self._rfid_n, 64),
            (0, 1, "T 刀类", self._rfid_t, 64),
            (0, 2, "C 涂层", self._rfid_c, 64),
            (0, 3, "A 角度", self._rfid_a, 64),
            (0, 4, "BD 刀刃直径", self._rfid_bd, 72),
            (0, 5, "HD 刀柄直径", self._rfid_hd, 72),
            (0, 6, "SD 刀肩直径", self._rfid_sd, 72),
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
        rfid_l.addWidget(self._rfid_write_line_edit)

        rfid_btn_row = QHBoxLayout()
        rfid_btn_row.setSpacing(4)
        rfid_btn_row.addWidget(self._pbtn("从参数生成", self._sync_rfid_write_line_from_fields))
        rfid_btn_row.addWidget(self._pbtn("RFID数据写入", self._send_rfid_data_write))
        rfid_btn_row.addStretch(1)
        rfid_l.addLayout(rfid_btn_row)

        rfid_auto_row = QHBoxLayout()
        rfid_auto_row.setSpacing(4)
        rfid_auto_row.addWidget(QLabel("RFID自动写入"))
        rfid_auto_row.addWidget(QLabel("(仅U使用时间随机)"))
        rfid_auto_row.addWidget(QLabel("刀号:"))
        self._rfid_auto_tools_edit.setMaximumWidth(72)
        self._rfid_auto_tools_edit.setToolTip("支持 1-5、1,3,5、2-4；仅允许 1 到 5 号刀")
        rfid_auto_row.addWidget(self._rfid_auto_tools_edit)
        rfid_auto_row.addWidget(QLabel("间隔(ms):"))
        self._rfid_auto_interval_ms.setMaximumWidth(72)
        rfid_auto_row.addWidget(self._rfid_auto_interval_ms)
        rfid_auto_row.addWidget(QLabel("轮数:"))
        self._rfid_auto_round_count.setMaximumWidth(60)
        rfid_auto_row.addWidget(self._rfid_auto_round_count)
        rfid_auto_row.addWidget(self._pbtn("开始", self._start_rfid_auto_write_test))
        rfid_auto_row.addWidget(self._pbtn("停止", self._stop_rfid_auto_write_test))
        rfid_auto_row.addStretch(1)
        rfid_l.addLayout(rfid_auto_row)
        lay.addWidget(rfid_frame)

        rfid_cmd_frame = QGroupBox("RFID 参数指令")
        cmd_l = QVBoxLayout(rfid_cmd_frame)
        cmd_l.setContentsMargins(8, 14, 8, 8)
        cmd_l.setSpacing(4)
        sa_row = QHBoxLayout()
        sa_row.addWidget(self._pbtn("读RFID功率 ($SA)", lambda: self.send_command("$SA")))
        sa_row.addStretch(1)
        cmd_l.addLayout(sa_row)

        pgrid = QGridLayout()
        pgrid.setHorizontalSpacing(8)
        pgrid.setVerticalSpacing(4)
        for r, c, label, edit, key in (
            (0, 0, "$43 读取次数", self._rfid_p43, "43"),
            (0, 1, "$46 RFID功率", self._rfid_p46, "46"),
        ):
            cell = QWidget()
            cell_g = QGridLayout(cell)
            cell_g.setContentsMargins(0, 0, 0, 0)
            cell_g.setHorizontalSpacing(4)
            lbl = QLabel(label)
            lbl.setFont(QFont(FONT_UI_SMALL, 9))
            edit.setMaximumWidth(80)
            cell_g.addWidget(lbl, 0, 0, 1, 2)
            cell_g.addWidget(edit, 1, 0)
            cell_g.addWidget(
                self._pbtn("发送", lambda k=key, e=edit: self._send_dollar_param(k, e)),
                1,
                1,
            )
            pgrid.addWidget(cell, r, c)
        cmd_l.addLayout(pgrid)
        lay.addWidget(rfid_cmd_frame)
        lay.addStretch()
        self._sync_rfid_write_line_from_fields()

    def create_spindle_tab(self):
        """创建主轴、刀柄、探针和倍率控制测试页。"""
        _inner, lay = self._scroll_tab("主轴控制")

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
        pc_row.addWidget(self._pbtn("对刀", lambda: self.send_command("M124"), max_width=52))
        pc_row.addStretch(1)
        probe_ctrl_l.addLayout(pc_row)
        lay.addWidget(probe_ctrl)

        auto_gb = QGroupBox("自动测试（刀柄 / 探针 / 主轴转速）")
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
        tip_ss = QLabel(
            "转速类：基准取上方「转速」发 M03；结束后 M05。"
            "刀柄/探针：按 MS 位反向发令并计时。"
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

        probe = QGroupBox("探针使用")
        probe_row = QHBoxLayout(probe)
        probe_row.setContentsMargins(8, 14, 8, 8)
        probe_row.setSpacing(6)
        self.probe_distance_entry = QLineEdit("50")
        self.probe_distance_entry.setMaximumWidth(56)
        self.probe_feed_entry = QLineEdit("100")
        self.probe_feed_entry.setMaximumWidth(56)
        probe_row.addWidget(QLabel("探测距离:"))
        probe_row.addWidget(self.probe_distance_entry)
        probe_row.addSpacing(8)
        probe_row.addWidget(QLabel("进给速度:"))
        probe_row.addWidget(self.probe_feed_entry)
        probe_row.addSpacing(8)
        probe_row.addWidget(self._pbtn("开始探测", self.start_probe, max_width=72))
        probe_row.addStretch(1)
        lay.addWidget(probe)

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
            b.setFont(ui_font(8))
            tune_push_button(b, role="compact")
            b.setMaximumWidth(44)
            b.clicked.connect(lambda checked=False, m=mc: self.send_command(f"M{m}"))
            feed_q.addWidget(b, r, c)
            hx = 0xC0 + pct // 10
            br = QPushButton(f"{pct}%")
            br.setFont(ui_font(8))
            tune_push_button(br, role="compact")
            br.setMaximumWidth(44)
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
            bq.setFont(ui_font(8))
            tune_push_button(bq, role="compact")
            bq.setMaximumWidth(44)
            bq.clicked.connect(lambda checked=False, m=mc: self.send_command(f"M{m}"))
            spin_q.addWidget(bq)
            hx = 0xD0 + (pct - 50) // 10
            br = QPushButton(f"{pct}%")
            br.setFont(ui_font(8))
            tune_push_button(br, role="compact")
            br.setMaximumWidth(44)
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

    def create_subcontroller_tab(self):
        """副控制器：排渣螺杆启停与方向（队列 + 实时）。"""
        _inner, lay = self._scroll_tab("副控制器")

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
        tip2 = QLabel(
            "开速度取上方各螺杆「速度%」（速度阶梯场景固定 0/50/100）。"
            "综合套件/压力循环建议次数 1～2。中途可停止。"
        )
        tip2.setFont(QFont(FONT_UI_SMALL, 9))
        tip2.setWordWrap(True)
        auto_l.addWidget(tip2)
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
        lay.addStretch()

    def create_tool_setting_tab(self):
        """创建对刀参数读取、编辑和写回测试页。"""
        _inner, lay = self._scroll_tab("对刀测试")
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self._pbtn("从设备读取 ($T)", self._request_tool_setting_from_device))
        hint = QLabel(
            "下方数值应与固件 $T 回显一致；其它页发送 $T 时，若当前子页为「对刀测试」也会同步更新。"
        )
        hint.setFont(QFont(FONT_UI_SMALL, 9))
        hint.setWordWrap(True)
        top.addWidget(hint, 1)
        lay.addLayout(top)

        batch_gb = QGroupBox("一键设置刀库坐标 ($210–$245)")
        batch_l = QVBoxLayout(batch_gb)
        batch_l.setContentsMargins(8, 14, 8, 8)
        batch_l.setSpacing(4)
        batch_hint = QLabel(
            "校准流程：先写好竖/横 1 号刀（或 $T 读回）→ 点「按1号刀换算并发送」。"
            "读取 $T 后会自动按 1 号刀换算 2–5 号与对刀仪并填入（不自动写设备，需点发送确认）。"
            "勿点「恢复出厂默认坐标」除非要整表恢复参考机默认值。"
        )
        batch_hint.setFont(QFont(FONT_UI_SMALL, 9))
        batch_hint.setWordWrap(True)
        batch_l.addWidget(batch_hint)
        self._tool_setting_batch_edit = QPlainTextEdit()
        self._tool_setting_batch_edit.setPlainText(_DEFAULT_MAGAZINE_COORDS_BATCH)
        self._tool_setting_batch_edit.setFont(QFont(FONT_MONO, 9))
        self._tool_setting_batch_edit.setPlaceholderText(
            "$210=-1.736\n$211=-31.561\n…\n$245=-40.000"
        )
        self._tool_setting_batch_edit.setMinimumHeight(140)
        self._tool_setting_batch_edit.setMaximumHeight(240)
        batch_l.addWidget(self._tool_setting_batch_edit)
        batch_btns = QHBoxLayout()
        batch_btns.setSpacing(6)
        batch_btns.addWidget(
            self._pbtn("按1号刀换算其余", self._calc_magazine_from_tool1)
        )
        batch_btns.addWidget(
            self._pbtn("按1号刀换算并发送", self._calc_magazine_from_tool1_and_send)
        )
        batch_btns.addWidget(
            self._pbtn("一键发送粘贴框", self._send_tool_setting_batch_coords)
        )
        batch_btns.addWidget(
            self._pbtn("仅填入下方输入框", self._apply_tool_setting_batch_to_entries)
        )
        batch_btns.addWidget(
            self._pbtn("从下方输入框生成", self._fill_tool_setting_batch_from_entries)
        )
        batch_btns.addWidget(
            self._pbtn("恢复出厂默认坐标", self._set_default_magazine_coords)
        )
        batch_btns.addStretch(1)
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
        )
        tip.setFont(QFont(FONT_UI_SMALL, 9))
        tip.setWordWrap(True)
        lay.addWidget(tip)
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
            edit.setPlainText(_DEFAULT_MAGAZINE_COORDS_BATCH)
        items = self._parse_tool_setting_batch_coords(_DEFAULT_MAGAZINE_COORDS_BATCH)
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

    def _read_tool1_xyz(self, start: int) -> tuple[float, float, float] | None:
        """从下方输入框读取某朝向 1 号刀 XYZ（start=210 竖 / 228 横）。"""
        vals: list[float] = []
        for p in (start, start + 1, start + 2):
            entry = self._tool_setting_entries.get(p)
            text = (entry.text() if entry is not None else "").strip()
            if not text:
                return None
            try:
                vals.append(float(text))
            except ValueError:
                return None
        return (vals[0], vals[1], vals[2])

    def _apply_magazine_coords_dict(self, coords: dict[int, float], *, send: bool) -> int:
        """把换算结果写入粘贴框/输入框，可选同步发送；返回写入条数。"""
        text = format_magazine_coord_batch(coords)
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
        """根据输入框中的 1 号刀生成整表；竖/横可缺一（缺的一侧沿用默认表 1 号刀）。"""
        t1_v = self._read_tool1_xyz(210)
        t1_h = self._read_tool1_xyz(228)
        if t1_v is None and t1_h is None:
            return None
        if t1_v is None:
            t1_v = (
                _DEFAULT_MAGAZINE_COORDS[210],
                _DEFAULT_MAGAZINE_COORDS[211],
                _DEFAULT_MAGAZINE_COORDS[212],
            )
        if t1_h is None:
            t1_h = (
                _DEFAULT_MAGAZINE_COORDS[228],
                _DEFAULT_MAGAZINE_COORDS[229],
                _DEFAULT_MAGAZINE_COORDS[230],
            )
        return compute_magazine_coords_from_tool1(t1_v, t1_h)

    def _calc_magazine_from_tool1(self) -> None:
        """用当前 1 号刀（竖 $210–212、横 $228–230）按结构偏置换算其余刀位。"""
        coords = self._build_magazine_coords_from_tool1_entries()
        if coords is None:
            QMessageBox.warning(
                self.parent,
                "提示",
                "请先填写竖着 1 号刀 $210–$212 和/或横着 1 号刀 $228–$230（可先 $T 读取）。",
            )
            return
        n = self._apply_magazine_coords_dict(coords, send=False)
        self.log(
            f"对刀测试: 已按1号刀换算 {n} 条刀库坐标（仅填入） "
            f"(竖T1={coords[210]:.3f},{coords[211]:.3f},{coords[212]:.3f}; "
            f"横T1={coords[228]:.3f},{coords[229]:.3f},{coords[230]:.3f})",
            "INFO",
        )

    def _calc_magazine_from_tool1_and_send(self) -> None:
        """按1号刀换算其余刀位并同步发送到设备。"""
        coords = self._build_magazine_coords_from_tool1_entries()
        if coords is None:
            QMessageBox.warning(
                self.parent,
                "提示",
                "请先填写竖着 1 号刀 $210–$212 和/或横着 1 号刀 $228–$230。",
            )
            return
        preview = (
            f"将按 1 号刀换算并写回 $210–$245（共 {len(coords)} 条）。\n"
            f"竖 T1: {coords[210]:.3f}, {coords[211]:.3f}, {coords[212]:.3f}\n"
            f"竖 T2: {coords[213]:.3f}, {coords[214]:.3f}, {coords[215]:.3f}\n"
            f"横 T1: {coords[228]:.3f}, {coords[229]:.3f}, {coords[230]:.3f}\n"
            f"横 T2: {coords[231]:.3f}, {coords[232]:.3f}, {coords[233]:.3f}\n"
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
            f"(竖T1={coords[210]:.3f},{coords[211]:.3f},{coords[212]:.3f}; "
            f"横T1={coords[228]:.3f},{coords[229]:.3f},{coords[230]:.3f})",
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

    def schedule_tool_setting_from_t_response(self, rx: bytes) -> None:
        """串口线程可调用：从原始回包解析 ``$N=value`` 并更新对刀测试输入框。"""
        if not rx:
            return
        mapping = parse_dollar_param_lines_from_controller_rx(rx)
        if not mapping:
            self.log("对刀测试: $T 回显未解析到刀库参数字段", "WARNING")
            return

        def apply():
            """在 UI 线程把 $T 回显参数填入对刀输入框，并按 1 号刀自动换算其余（仅填入）。"""
            n = 0
            for param, val in mapping.items():
                entry = self._tool_setting_entries.get(param)
                if entry is None:
                    continue
                entry.setText(val)
                n += 1
            if n:
                self.log(f"对刀测试: 已从 $T 回显更新 {n} 个参数字段", "INFO")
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

    def schedule_rfid_params_from_sa_response(self, rx: bytes) -> None:
        """从 ``$SA`` 回显解析 RFID 参数（$43/$46）并更新 RFID 参数输入框。"""
        if not rx:
            return
        mapping = parse_dollar_param_lines_from_controller_rx(rx)
        fields = {
            43: self._rfid_p43,
            46: self._rfid_p46,
        }
        parsed = {key: mapping[key] for key in fields if key in mapping}
        if not parsed:
            self.log("RFID参数: $SA 回显未解析到 $43/$46", "WARNING")
            return

        def apply():
            """在 UI 线程把 $SA 回显参数填入 RFID 输入框。"""
            for param, val in parsed.items():
                fields[param].setText(val)
            if self.result_text is not None:
                lines = ["RFID 参数解析（$SA）:"]
                for param in (43, 46):
                    if param in parsed:
                        lines.append(f"  ${param} = {parsed[param]}")
                self.parent.insert_test_result_block(self.result_text, "\n".join(lines) + "\n")
            self.log(f"RFID参数: 已从 $SA 回显更新 {len(parsed)} 个参数字段", "INFO")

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

    def _build_rfid_write_line(self) -> str:
        """组 RFID 数据写入行：$|N|…|T|…| 与协议表一致。"""
        g = lambda v, d: (v or "").strip() or d
        n = g(self._rfid_n.text(), "1")
        t = g(self._rfid_t.text(), "1")
        c = g(self._rfid_c.text(), "1")
        a = g(self._rfid_a.text(), "90")
        bd = g(self._rfid_bd.text(), "3.175")
        hd = g(self._rfid_hd.text(), "3.175")
        sd = g(self._rfid_sd.text(), "3.175")
        p = g(self._rfid_p.text(), "0.5")
        bl = g(self._rfid_bl.text(), "10")
        sl = g(self._rfid_sl.text(), "20")
        o = g(self._rfid_o.text(), "50")
        f = g(self._rfid_f.text(), "3")
        u = g(self._rfid_u.text(), "6000")
        return f"$|N{n}|T{t}|C{c}|A{a}|BD{bd}|HD{hd}|SD{sd}|P{p}|BL{bl}|SL{sl}|O{o}|F{f}|U{u}|"
    
    def _sync_rfid_write_line_from_fields(self) -> None:
        """根据 RFID 字段输入同步生成写入命令行。"""
        self._rfid_write_line_edit.setText(self._build_rfid_write_line())
    
    def _send_rfid_data_write(self) -> None:
        """生成并发送当前 RFID 数据写入命令。"""
        self._sync_rfid_write_line_from_fields()
        self.send_command(self._rfid_write_line_edit.text().strip())

    def _peripheral_result_ui_context(self):
        """外设测试右侧「测试结果」控件上下文（供后台 RFID 自动写入等固定写入）。"""
        rt = self.result_text
        return (rt, False) if rt is not None else None

    def _make_result_line_batcher(self, text_widget, *, every_n: int = 5):
        """工作线程：按轮次合并结果行，经 insert_test_result_block（内部 run_on_ui）回写。"""
        buf: list[str] = []

        def append_line(line: str) -> None:
            if not text_widget or not line:
                return
            buf.append(line)
            if len(buf) >= every_n:
                flush()

        def flush() -> None:
            if not text_widget or not buf:
                return
            chunk = "".join(buf)
            buf.clear()
            self.parent.insert_test_result_block(text_widget, chunk)

        return append_line, flush

    def _append_rfid_auto_result(self, ui_ctx, body: str) -> None:
        """缓存 RFID 自动写入结果并安排批量刷新。"""
        if not ui_ctx or ui_ctx[0] is None:
            return
        if not body:
            return
        schedule_flush = False
        try:
            with self._rfid_auto_result_lock:
                self._rfid_auto_result_pending.append(body)
                if not self._rfid_auto_result_flush_scheduled:
                    self._rfid_auto_result_flush_scheduled = True
                    schedule_flush = True
        except RuntimeError:
            return

        if schedule_flush:
            try:
                self.parent.schedule_ui(120, self._flush_rfid_auto_results, ui_ctx)
            except Exception:
                pass

    def _flush_rfid_auto_results(self, ui_ctx) -> None:
        """在 UI 线程批量写入 RFID 自动测试结果。"""
        if not ui_ctx or ui_ctx[0] is None:
            with self._rfid_auto_result_lock:
                self._rfid_auto_result_pending.clear()
                self._rfid_auto_result_flush_scheduled = False
            return

        with self._rfid_auto_result_lock:
            pending = self._rfid_auto_result_pending
            self._rfid_auto_result_pending = []
            self._rfid_auto_result_flush_scheduled = False
        if not pending:
            return

        try:
            self.parent.insert_test_result_block(ui_ctx[0], "".join(pending))
            self.parent._trim_result_text_widget(ui_ctx[0], 1000)
            wd = getattr(self.parent, "_ui_watchdog", None)
            if wd is not None:
                wd.notify_activity()
        except Exception:
            pass

    def _stop_rfid_auto_write_test(self) -> None:
        """停止 RFID 自动写入测试。"""
        self._rfid_auto_stop.set()
        self.log("RFID自动写入: 已请求停止", "INFO")

    def _rfid_write_field_snapshot(self) -> dict[str, str]:
        """UI 线程：快照 RFID 自动写入所需字段，后台线程不得直接访问 Qt 控件。"""
        g = lambda edit, d: (edit.text() or "").strip() or d
        return {
            "T": g(self._rfid_t, "1"),
            "C": g(self._rfid_c, "1"),
            "A": g(self._rfid_a, "90"),
            "BD": g(self._rfid_bd, "3.175"),
            "HD": g(self._rfid_hd, "3.175"),
            "SD": g(self._rfid_sd, "3.175"),
            "P": g(self._rfid_p, "0.5"),
            "BL": g(self._rfid_bl, "10"),
            "SL": g(self._rfid_sl, "20"),
            "O": g(self._rfid_o, "50"),
            "F": g(self._rfid_f, "3"),
        }

    def _random_rfid_write_line(self, n: int, fields: dict[str, str]) -> str:
        """生成刀号 n、仅 U 使用时间随机，其余字段使用开始测试时的快照。"""
        t = fields.get("T", "1")
        c = fields.get("C", "1")
        a = fields.get("A", "90")
        bd = fields.get("BD", "3.175")
        hd = fields.get("HD", "3.175")
        sd = fields.get("SD", "3.175")
        p = fields.get("P", "0.5")
        bl = fields.get("BL", "10")
        sl = fields.get("SL", "20")
        o = fields.get("O", "50")
        f = fields.get("F", "3")
        u = str(random.randint(0, 9999))
        return (
            f"$|N{n}|T{t}|C{c}|A{a}|BD{bd}|HD{hd}|SD{sd}|"
            f"P{p}|BL{bl}|SL{sl}|O{o}|F{f}|U{u}|"
        )

    def _parse_tool_selection(self, raw: str) -> tuple[int, ...]:
        """解析刀号选择文本并限制到 1 到 5 号刀。"""
        raw = (raw or "1-5").strip()
        tools: list[int] = []
        for part in re.split(r"[,，\s]+", raw):
            part = part.strip()
            if not part:
                continue
            m = re.fullmatch(r"(\d+)\s*[-~至]\s*(\d+)", part)
            if m:
                start, end = int(m.group(1)), int(m.group(2))
                if start > end:
                    start, end = end, start
                values = range(start, end + 1)
            else:
                try:
                    values = (int(part),)
                except ValueError:
                    continue
            for value in values:
                if 1 <= value <= 5 and value not in tools:
                    tools.append(value)
        return tuple(tools) or (1, 2, 3, 4, 5)

    def _parse_rfid_auto_tools(self) -> tuple[int, ...]:
        """读取 RFID 自动写入刀号选择。"""
        return self._parse_tool_selection(self._rfid_auto_tools_edit.text())

    def _start_rfid_auto_write_test(self) -> None:
        """依次对指定刀号发送 RFID 写入（仅 U 使用时间随机）。"""
        if self._rfid_auto_thread is not None and self._rfid_auto_thread.is_alive():
            self.log("RFID自动写入已在运行中", "WARNING")
            return
        try:
            interval_ms = int(float((self._rfid_auto_interval_ms.text() or "1500").strip()))
        except ValueError:
            interval_ms = 1500
        interval_ms = max(100, min(interval_ms, 600_000))
        interval_sec = interval_ms / 1000.0
        tools = self._parse_rfid_auto_tools()
        tools_text = ",".join(str(t) for t in tools)
        try:
            round_count = int(float((self._rfid_auto_round_count.text() or "1").strip()))
        except ValueError:
            round_count = 1
        round_count = max(1, min(round_count, 100_000))
        rfid_fields = self._rfid_write_field_snapshot()

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            self.parent.insert_test_result_block(
                ui_ctx[0],
                f"=== RFID 自动写入（刀号 {tools_text}，轮数 {round_count}，仅 U 使用时间随机，其余沿用界面输入）===\n\n",
            )

        self._rfid_auto_stop.clear()

        def worker() -> None:
            """后台执行 RFID 自动写入与读回校验循环。"""
            pass_count = 0
            fail_count = 0
            try:
                total = len(tools)
                completed = True
                for round_no in range(1, round_count + 1):
                    if self._rfid_auto_stop.is_set():
                        completed = False
                        break
                    self._append_rfid_auto_result(ui_ctx, f"--- 第 {round_no}/{round_count} 轮开始 ---\n")
                    for idx, n in enumerate(tools, start=1):
                        if self._rfid_auto_stop.is_set():
                            self.log(f"RFID自动写入: 第 {round_no} 轮刀号 {n} 前已停止", "INFO")
                            completed = False
                            break
                        cmd = self._random_rfid_write_line(n, rfid_fields)
                        prefix = f"第 {round_no}/{round_count} 轮 刀号 {n}（{idx}/{total}）"
                        self.log(f"RFID自动写入: {prefix} → {cmd}", "INFO")
                        self._append_rfid_auto_result(ui_ctx, f"{prefix} 开始写入\n发送: {cmd}\n")

                        def _show_line(c: str = cmd, tool_no: int = n) -> None:
                            """在 UI 线程显示当前自动写入命令和刀号。"""
                            try:
                                self._rfid_write_line_edit.setText(c)
                                self._rfid_n.setText(str(tool_no))
                            except RuntimeError:
                                pass

                        try:
                            self.parent.run_on_ui(_show_line)
                        except Exception:
                            pass

                        write_response = self.parent.send_command(
                            cmd,
                            quick_debug_ui=False,
                            _ui_context=ui_ctx,
                            _clear_result_widget=False,
                        )
                        if self._rfid_auto_stop.is_set():
                            completed = False
                            break
                        self._append_rfid_auto_result(ui_ctx, f"{prefix} 写入完成，等待 1 秒后查询校验\n")
                        if self._rfid_auto_stop.wait(1.0):
                            completed = False
                            break
                        ok = False
                        reason = ""
                        read_response = None
                        tool_data = None
                        max_query_attempts = 3  # 首次查询 + 失败后再重试 2 次
                        for attempt in range(1, max_query_attempts + 1):
                            if self._rfid_auto_stop.is_set():
                                completed = False
                                break
                            if attempt > 1:
                                self._append_rfid_auto_result(
                                    ui_ctx,
                                    f"{prefix} 校验失败，第 {attempt}/{max_query_attempts} 次重试查询 $A\n",
                                )
                                if self._rfid_auto_stop.wait(1.0):
                                    completed = False
                                    break
                            read_response = self.parent.send_command(
                                "$A",
                                quick_debug_ui=False,
                                _ui_context=ui_ctx,
                                _clear_result_widget=False,
                            )
                            tool_data = _extract_rfid_tool_data(read_response)
                            parsed_readback = _format_rfid_tool_slot(tool_data, n)
                            if parsed_readback:
                                self._append_rfid_auto_result(
                                    ui_ctx,
                                    f"{prefix} 第 {attempt}/{max_query_attempts} 次读回响应解析:\n{parsed_readback}",
                                )
                            ok, reason = _compare_rfid_tool_data(cmd, tool_data)
                            if ok:
                                if attempt > 1:
                                    reason = f"{reason}（第 {attempt} 次查询通过）"
                                break
                            if attempt < max_query_attempts:
                                self._append_rfid_auto_result(
                                    ui_ctx,
                                    f"{prefix} 第 {attempt}/{max_query_attempts} 次校验失败，将重试查询\n{reason}\n",
                                )
                        if not completed:
                            break
                        if ok:
                            pass_count += 1
                            status = "通过"
                            body = f"{prefix} 写入校验{status}\n{reason}\n"
                        else:
                            fail_count += 1
                            status = "失败"
                            body = (
                                f"{prefix} 写入校验{status}（已查询 {max_query_attempts} 次）\n"
                                f"写入响应: {write_response or '无响应'}\n"
                                f"读取响应: {read_response or '无响应'}\n"
                                f"{reason}\n"
                            )
                        self._append_rfid_auto_result(ui_ctx, body)
                        self.log(f"RFID自动写入: {prefix} 校验{status} - {reason}", "INFO" if ok else "ERROR")
                        if (idx < total or round_no < round_count) and self._rfid_auto_stop.wait(interval_sec):
                            completed = False
                            break
                    if not completed:
                        break
                    self._append_rfid_auto_result(ui_ctx, f"--- 第 {round_no}/{round_count} 轮完成 ---\n")
                checked = pass_count + fail_count
                rate = (pass_count / checked * 100.0) if checked else 0.0
                summary = (
                    f"RFID 自动写入统计: 刀号 {tools_text}，计划 {round_count} 轮，"
                    f"已校验 {checked} 次，通过 {pass_count}，失败 {fail_count}，"
                    f"成功率 {rate:.1f}%"
                )
                if completed:
                    summary = (
                        f"RFID 自动写入: 刀号 {tools_text} 共 {round_count} 轮已全部写入并校验\n"
                        f"{summary}"
                    )
                else:
                    summary = f"RFID 自动写入已停止\n{summary}"
                self.log(summary.replace("\n", " | "), "INFO")
                self._append_rfid_auto_result(ui_ctx, f"{summary}\n")
            except Exception as e:
                self.log(f"RFID自动写入异常: {e}", "ERROR")
                self._append_rfid_auto_result(ui_ctx, f"RFID 自动写入异常: {e}\n")
            finally:
                self._rfid_auto_stop.set()

        self._rfid_auto_thread = threading.Thread(
            target=worker, daemon=True, name="RfidAutoWriteTest"
        )
        self._rfid_auto_thread.start()
        self.log(
            f"RFID自动写入: 已启动（间隔 {interval_ms} ms，刀号 {tools_text}，轮数 {round_count}，仅 U 使用时间随机）",
            "INFO",
        )
    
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

    def _stop_door_open_close_auto_test(self) -> None:
        """停止开门关门自动测试（后台线程内会尽快退出）。"""
        self._door_auto_stop.set()
        self.log("刀库门自动测试: 已请求停止", "INFO")

    def _start_door_open_close_auto_test(self) -> None:
        """按 MS.TD 位状态发反向指令并计时（M117 开门/M118 关门）；次数=0 为无限循环。"""
        if self._door_auto_thread is not None and self._door_auto_thread.is_alive():
            self.log("刀库门自动测试已在运行中", "WARNING")
            return
        try:
            n = int(float((self._door_auto_repeat_count.text() or "0").strip()))
        except ValueError:
            n = 0
        if n < 0: n = 0

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            label = f"=== 刀库门自动测试（按 MS.TD 位反向{'无限' if n==0 else str(n)+' 轮'}）===\n\n"
            self.parent.insert_test_result_block(ui_ctx[0], label)

        self._door_auto_stop.clear()
        total_a = total_b = 0.0; ok_rounds = 0
        tw = ui_ctx[0] if ui_ctx else None
        append_line, flush_lines = self._make_result_line_batcher(tw, every_n=5)

        def worker() -> None:
            nonlocal total_a, total_b, ok_rounds
            try:
                counter = 0
                while True:
                    if self._door_auto_stop.is_set():
                        break
                    if n > 0 and counter >= n:
                        break
                    # TD: 0关 1开 2中间 3运动中 — 先等到非运动态再决策
                    if self._wait_for_ms_bit_in(
                        27, (0, 1), self._door_auto_stop, timeout_sec=15.0
                    ) < 0:
                        self.log(
                            f"刀库门自动测试: 第 {counter + 1} 轮等待 TD 稳定超时 "
                            f"(TD={self._query_ms_bit(27)})",
                            "WARNING",
                        )
                        if self._door_auto_stop.is_set():
                            break
                        continue
                    cur = self._query_ms_bit(27)
                    if cur is None:
                        self.log(
                            f"刀库门自动测试: 第 {counter + 1} 轮读 MS.TD 失败，重试",
                            "WARNING",
                        )
                        if self._door_auto_stop.wait(0.5):
                            break
                        continue
                    if cur == 0:
                        cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = (
                            "M117",
                            "开门",
                            1,
                            "M118",
                            "关门",
                            0,
                        )
                    else:
                        # 开/中间：先关门再开门
                        cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = (
                            "M118",
                            "关门",
                            0,
                            "M117",
                            "开门",
                            1,
                        )
                    self.log(
                        f"刀库门自动测试: 第 {counter + 1} 轮 TD={cur} → {lbl1}({cmd1})",
                        "INFO",
                    )
                    self._send_sync_quiet(cmd1)
                    t1 = self._wait_for_ms_bit(27, tgt1, self._door_auto_stop, timeout_sec=45.0)
                    if t1 < 0:
                        line = f"第 {counter + 1} 轮: {lbl1}超时/停止（TD={self._query_ms_bit(27)}）\n"
                        append_line(line)
                        flush_lines()
                        self.log(f"刀库门自动测试: {line.strip()}", "WARNING")
                        if self._door_auto_stop.is_set():
                            break
                        continue
                    self._send_sync_quiet(cmd2)
                    t2 = self._wait_for_ms_bit(27, tgt2, self._door_auto_stop, timeout_sec=45.0)
                    if t2 < 0:
                        line = (
                            f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, "
                            f"{lbl2}超时/停止（TD={self._query_ms_bit(27)}）\n"
                        )
                        append_line(line)
                        flush_lines()
                        self.log(f"刀库门自动测试: {line.strip()}", "WARNING")
                        if self._door_auto_stop.is_set():
                            break
                        continue
                    total_a += t1
                    total_b += t2
                    ok_rounds += 1
                    line = f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2} {t2:.2f}s\n"
                    append_line(line)
                    flush_lines()
                    self.log(f"刀库门自动测试: {line.strip()}", "INFO")
                    counter += 1
                flush_lines()
                avg_a = total_a / ok_rounds if ok_rounds else 0
                avg_b = total_b / ok_rounds if ok_rounds else 0
                n_str = f"{'∞ 无限' if n == 0 else str(n)}"
                self.parent.insert_test_result_block(
                    tw,
                    f"\n=== 刀库门自动测试结束：完成 {ok_rounds}/{n_str} 轮 ===\n"
                    f"平均开门: {avg_a:.2f}s | 平均关门: {avg_b:.2f}s\n",
                )
                self.log(
                    f"刀库门自动测试结束: {ok_rounds}/{n_str} 轮, 均值 {avg_a:.2f}s / {avg_b:.2f}s",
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
            f"刀库门自动测试: 已启动（{'无限' if n == 0 else str(n) + ' 轮'}，MS.TD 位反向）",
            "INFO",
        )

    def _selected_tool_change_auto_tools(self) -> tuple[str, ...]:
        """返回勾选的刀号列表（1–5），按刀号升序。"""
        return tuple(
            str(i)
            for i, cb in enumerate(self._tool_change_auto_checks, start=1)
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
            self.log("反复换刀自动测试: 请至少勾选一把刀（T1–T5）", "WARNING")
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

                    from auto_test.common.state import machstate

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
        self._vise_auto_stop.set()
        self.log("虎钳自动测试: 已请求停止", "INFO")

    def _start_vise_auto_test(self) -> None:
        """按 MS.VCS 位状态发反向指令并计时（M241 松开/M242 夹紧）；次数=0 为无限循环。"""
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

        def worker() -> None:
            nonlocal total_a, total_b, ok_rounds
            try:
                counter = 0
                while True:
                    if self._vise_auto_stop.is_set():
                        break
                    if n > 0 and counter >= n:
                        break
                    cur = self._query_ms_bit(37)
                    if cur == 0:
                        cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = "M242", "夹紧", 1, "M241", "松开", 0
                    else:
                        cmd1, lbl1, tgt1, cmd2, lbl2, tgt2 = "M241", "松开", 0, "M242", "夹紧", 1
                    self._send_sync_quiet(cmd1)
                    t1 = self._wait_for_ms_bit(37, tgt1, self._vise_auto_stop)
                    if t1 < 0:
                        self.parent.insert_test_result_block(
                            ui_ctx[0], f"第 {counter + 1} 轮: {lbl1}超时/停止\n"
                        )
                        if self._vise_auto_stop.is_set():
                            break
                        continue
                    if self._vise_auto_stop.wait(interval_sec):
                        break
                    self._send_sync_quiet(cmd2)
                    t2 = self._wait_for_ms_bit(37, tgt2, self._vise_auto_stop)
                    if t2 < 0:
                        self.parent.insert_test_result_block(
                            ui_ctx[0],
                            f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2}超时/停止\n",
                        )
                        if self._vise_auto_stop.is_set():
                            break
                        continue
                    total_a += t1
                    total_b += t2
                    ok_rounds += 1
                    self.parent.insert_test_result_block(
                        ui_ctx[0],
                        f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2} {t2:.2f}s\n",
                    )
                    counter += 1
                    if n == 0 or counter < n:
                        if self._vise_auto_stop.wait(interval_sec):
                            break
                avg_a = total_a / ok_rounds if ok_rounds else 0
                avg_b = total_b / ok_rounds if ok_rounds else 0
                n_str = f"{'∞ 无限' if n == 0 else str(n)}"
                self.parent.insert_test_result_block(
                    ui_ctx[0],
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
        """按间隔与次数循环喷淋/吹渣/风扇/吸盘/照明开与关。"""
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
        )

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            self.parent.insert_test_result_block(
                ui_ctx[0],
                f"=== 辅助设备自动测试（共 {n} 轮，间隔 {interval_ms} ms）===\n\n",
            )

        self._aux_auto_stop.clear()

        def worker() -> None:
            """后台循环执行辅助设备开/关自动测试。"""
            try:
                for i in range(n):
                    if self._aux_auto_stop.is_set():
                        self.log(f"辅助设备自动测试: 在第 {i + 1}/{n} 轮前已停止", "INFO")
                        break
                    self.log(f"辅助设备自动测试: 第 {i + 1}/{n} 轮开始", "INFO")
                    stopped = False
                    for step_idx, (label, cmd) in enumerate(steps):
                        if self._aux_auto_stop.is_set():
                            stopped = True
                            break
                        self.log(
                            f"辅助设备自动测试: 第 {i + 1}/{n} 轮 — {label} ({cmd})",
                            "INFO",
                        )
                        self.send_command(cmd, ui_context=ui_ctx, clear_result=False)
                        is_last = i == n - 1 and step_idx == len(steps) - 1
                        if not is_last and self._aux_auto_stop.wait(interval_sec):
                            stopped = True
                            break
                    if stopped:
                        self.log(
                            f"辅助设备自动测试: 在第 {i + 1}/{n} 轮中已停止",
                            "INFO",
                        )
                        break
                else:
                    self.log("辅助设备自动测试: 全部轮次已完成", "INFO")
                    if ui_ctx and ui_ctx[0] is not None:
                        self.parent.insert_test_result_block(
                            ui_ctx[0],
                            f"\n=== 辅助设备自动测试结束：共完成 {n} 轮 ===\n",
                        )
            except Exception as e:
                self.log(f"辅助设备自动测试异常: {e}", "ERROR")
            finally:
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
        """切换场景时更新说明文案。"""
        sid = self._chip_screw_auto_scenario.currentData()
        hint = SCENARIO_HINT.get(str(sid or ""), "")
        if hasattr(self, "_chip_screw_auto_hint"):
            self._chip_screw_auto_hint.setText(hint)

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
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            self.parent.insert_test_result_block(
                ui_ctx[0],
                f"=== 排渣螺杆自动测试 · {scenario_title}（共 {n} 轮，间隔 {interval_ms} ms，"
                f"螺杆={','.join(screw_keys)}，步骤 {len(steps)}）===\n\n",
            )

        self._chip_screw_auto_stop.clear()

        def worker() -> None:
            """后台循环执行排渣螺杆多场景自动测试。"""
            try:
                for i in range(n):
                    if self._chip_screw_auto_stop.is_set():
                        self.log(f"排渣螺杆自动测试: 在第 {i + 1}/{n} 轮前已停止", "INFO")
                        break
                    self.log(
                        f"排渣螺杆自动测试: 第 {i + 1}/{n} 轮开始 [{scenario_title}]",
                        "INFO",
                    )
                    stopped = False
                    for step_idx, (label, cmd) in enumerate(steps):
                        if self._chip_screw_auto_stop.is_set():
                            stopped = True
                            break
                        if cmd == "" or cmd is None:
                            self.log(
                                f"排渣螺杆自动测试: 第 {i + 1}/{n} 轮 — {label}",
                                "INFO",
                            )
                            continue
                        cmd_txt = format_cmd_for_log(cmd)
                        self.log(
                            f"排渣螺杆自动测试: 第 {i + 1}/{n} 轮 — {label} ({cmd_txt})",
                            "INFO",
                        )
                        # 同步静默发令：避免 async+ui_context 每步刷测试结果框拖死 UI
                        self.parent.send_command(
                            cmd, quick_debug_ui=False, log_level="DEBUG"
                        )
                        is_last = i == n - 1 and step_idx == len(steps) - 1
                        if not is_last and self._chip_screw_auto_stop.wait(interval_sec):
                            stopped = True
                            break
                    if stopped:
                        self.log(
                            f"排渣螺杆自动测试: 在第 {i + 1}/{n} 轮中已停止",
                            "INFO",
                        )
                        break
                else:
                    self.log("排渣螺杆自动测试: 全部轮次已完成", "INFO")
                    if ui_ctx and ui_ctx[0] is not None:
                        self.parent.insert_test_result_block(
                            ui_ctx[0],
                            f"\n=== 排渣螺杆自动测试结束：{scenario_title} · 共完成 {n} 轮 ===\n",
                        )
            except Exception as e:
                self.log(f"排渣螺杆自动测试异常: {e}", "ERROR")
            finally:
                self._chip_screw_auto_stop.set()

        self._chip_screw_auto_thread = threading.Thread(
            target=worker, daemon=True, name="ChipScrewAutoTest"
        )
        self._chip_screw_auto_thread.start()
        self.log(
            f"排渣螺杆自动测试: 已启动 [{scenario_title}] "
            f"（间隔 {interval_ms} ms，共 {n} 轮，步骤 {len(steps)}）",
            "INFO",
        )

    def _on_chip_stall_mode_changed(self, *_args) -> None:
        """切换堵转测试模式时更新说明。"""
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
            return self._chip_stall_auto_stop.wait(sec)

        def send(cmd: str | bytes) -> object:
            # 工作线程同步静默发令，避免每步刷结果框导致 UI 心跳中断
            return self.parent.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

        def log_line(msg: str) -> None:
            self.log(f"堵转保护: {msg}", "INFO")

        def worker() -> None:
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
        ):
            if th is not None and th.is_alive():
                return True
        return False

    def _on_spindle_page_auto_kind_changed(self, *_args) -> None:
        """统一自动测试：按类型切换说明与参数可见性。"""
        kind = str(self._spindle_page_auto_kind.currentData() or "holder")
        is_speed = kind.startswith("speed:")
        is_probe = kind == "probe"
        is_holder = kind == "holder"
        if hasattr(self, "_spindle_speed_params_host"):
            self._spindle_speed_params_host.setVisible(is_speed)
        self._spindle_auto_repeat_count.setVisible(is_holder)
        self._probe_auto_repeat_count.setVisible(is_probe)
        self._spindle_speed_rounds.setVisible(is_speed)
        if is_holder:
            hint = (
                "按周期上报 MS.CM（0松/1紧/2中间/3运动）稳定后再反向发紧/松并计时；"
                "次数 0=无限。"
            )
        elif is_probe:
            hint = (
                "按周期上报 MS.PM（0升/1降/2中间/3运动）稳定后再反向发上/下并计时；"
                "次数 0=无限。"
            )
        else:
            sid = kind.split(":", 1)[-1]
            hint = SPINDLE_SPEED_HINT.get(sid, SPINDLE_SPEED_TITLE.get(sid, ""))
        if hasattr(self, "_spindle_page_auto_hint"):
            self._spindle_page_auto_hint.setText(hint)

    def _stop_spindle_page_auto_test(self) -> None:
        """停止主轴页任一自动测试（刀柄/探针/转速）。"""
        self._spindle_auto_stop.set()
        self._probe_auto_stop.set()
        self._spindle_speed_auto_stop.set()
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
        if kind == "holder":
            self._start_spindle_auto_test()
        elif kind == "probe":
            self._start_probe_auto_test()
        elif kind.startswith("speed:"):
            self._start_spindle_speed_auto_test(kind.split(":", 1)[-1])
        else:
            self.log(f"未知自动测试类型: {kind}", "WARNING")

    def _stop_spindle_speed_auto_test(self) -> None:
        """停止主轴转速自动测试，并请求停轴。"""
        self._spindle_speed_auto_stop.set()
        self.log("主轴转速自动测试: 已请求停止", "INFO")
        try:
            self.parent.send_command("M05", quick_debug_ui=False, log_level="DEBUG")
        except Exception:
            pass

    def _start_spindle_speed_auto_test(self, scenario: str | None = None) -> None:
        """启动主轴转速多场景自动测试。"""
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

        ui_ctx = self._peripheral_result_ui_context()
        if ui_ctx and ui_ctx[0] is not None:
            self.parent._clear_text_widget_safe(ui_ctx[0])
            self.parent.insert_test_result_block(
                ui_ctx[0],
                f"=== 主轴转速自动测试 · {title}（基准S={base}，"
                f"保持{hold_ms}ms，间隔{gap_ms}ms，{rounds}轮）===\n\n",
            )

        self._spindle_speed_auto_stop.clear()

        def stop_wait(sec: float) -> bool:
            return self._spindle_speed_auto_stop.wait(sec)

        def send(cmd: str | bytes) -> object:
            return self.parent.send_command(cmd, quick_debug_ui=False, log_level="DEBUG")

        def query_status() -> str | None:
            try:
                resp = self.parent.send_command("?", quick_debug_ui=False, log_level="DEBUG")
            except Exception:
                return None
            if isinstance(resp, (bytes, bytearray)):
                return resp.decode("utf-8", errors="replace")
            return str(resp) if resp is not None else None

        def log_line(msg: str) -> None:
            self.log(f"主轴转速: {msg}", "INFO")

        def worker() -> None:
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
                )
                level = "INFO" if report.ok else "WARNING"
                self.log(f"主轴转速自动测试结束: {report.summary()}", level)
                if ui_ctx and ui_ctx[0] is not None:
                    self.parent.insert_test_result_block(
                        ui_ctx[0],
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
                self._spindle_speed_auto_stop.set()

        self._spindle_speed_auto_thread = threading.Thread(
            target=worker, daemon=True, name="SpindleSpeedAutoTest"
        )
        self._spindle_speed_auto_thread.start()
        self.log(
            f"主轴转速自动测试: 已启动 [{title}] 基准S={base} {rounds}轮",
            "INFO",
        )

    def _stop_spindle_auto_test(self) -> None:
        """停止主轴刀柄紧刀/松刀自动测试。"""
        self._spindle_auto_stop.set()
        self.log("刀柄紧松刀自动测试: 已请求停止", "INFO")

    def _seed_ms_bits_if_empty(self) -> None:
        """周期 MS 缓存为空时补一次 ?，把结果写入 machstate（仅唤醒用）。"""
        from auto_test.common.state import machstate

        if machstate.ms_bits:
            return
        try:
            resp = self.parent.send_command("?", quick_debug_ui=False, log_level="DEBUG")
        except Exception:
            return
        text = (
            resp.decode("utf-8", errors="replace")
            if isinstance(resp, (bytes, bytearray))
            else (str(resp) if resp is not None else "")
        )
        m = re.search(r"<[^>]*MS:([0-9]+)", text) or re.search(r"MS:([0-9]+)", text)
        if m:
            machstate.ms_bits = m.group(1)

    def _query_ms_bit(self, bit_index: int) -> int | None:
        """读取周期上报缓存的 MS 指定位（支持 0～9 多值位，如 TD/CM/PM）。"""
        from auto_test.common.state import get_ms_bit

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
        """根据自动上报的周期报文等待 MS 位落入 targets；超时/停止返回 -1。"""
        from auto_test.common.state import get_ms_bit

        want = set(targets)
        t0 = time.time()
        last_seed = 0.0
        while time.time() - t0 < timeout_sec:
            if stop.is_set():
                return -1.0
            val = get_ms_bit(bit_index)
            if val is not None and val in want:
                return time.time() - t0
            # 尚无周期 MS（如串口未推送）时偶尔补一次 ?，避免干等
            now = time.time()
            if val is None and now - last_seed >= 1.0:
                self._seed_ms_bits_if_empty()
                last_seed = now
            if stop.wait(0.05):
                return -1.0
        return -1.0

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
        # CM: 0松 1紧 2中间 3运动中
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
                    # 先等到松/紧稳态，再决定下一步；中间/运动中不发令
                    if (
                        self._wait_for_ms_bit_in(
                            cm_bit, (0, 1), self._spindle_auto_stop, timeout_sec=30.0
                        )
                        < 0
                    ):
                        line = (
                            f"第 {counter + 1} 轮: 等待 CM 稳定超时"
                            f"（CM={self._query_ms_bit(cm_bit)}）\n"
                        )
                        append_line(line)
                        flush_lines()
                        self.log(f"刀柄紧松刀自动测试: {line.strip()}", "WARNING")
                        if self._spindle_auto_stop.is_set():
                            break
                        continue
                    cur = self._query_ms_bit(cm_bit)
                    if cur is None:
                        self.log(
                            f"刀柄紧松刀自动测试: 第 {counter + 1} 轮读 MS.CM 失败，重试",
                            "WARNING",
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
                        line = (
                            f"第 {counter + 1} 轮: {lbl1}超时/停止"
                            f"（CM={self._query_ms_bit(cm_bit)}）\n"
                        )
                        append_line(line)
                        flush_lines()
                        self.log(f"刀柄紧松刀自动测试: {line.strip()}", "WARNING")
                        if self._spindle_auto_stop.is_set():
                            break
                        continue
                    self._send_sync_quiet(cmd2)
                    t2 = self._wait_for_ms_bit(
                        cm_bit, tgt2, self._spindle_auto_stop, timeout_sec=45.0
                    )
                    if t2 < 0:
                        line = (
                            f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2}超时/停止"
                            f"（CM={self._query_ms_bit(cm_bit)}）\n"
                        )
                        append_line(line)
                        flush_lines()
                        self.log(f"刀柄紧松刀自动测试: {line.strip()}", "WARNING")
                        if self._spindle_auto_stop.is_set():
                            break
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

    def _stop_probe_auto_test(self) -> None:
        self._probe_auto_stop.set()
        self.log("探针自动测试: 已请求停止", "INFO")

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
        # PM: 0升 1降 2中间 3运动中
        pm_bit = 29

        def worker() -> None:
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
                    if (
                        self._wait_for_ms_bit_in(
                            pm_bit, (0, 1), self._probe_auto_stop, timeout_sec=30.0
                        )
                        < 0
                    ):
                        line = (
                            f"第 {counter + 1} 轮: 等待 PM 稳定超时"
                            f"（PM={self._query_ms_bit(pm_bit)}）\n"
                        )
                        append_line(line)
                        flush_lines()
                        self.log(f"探针自动测试: {line.strip()}", "WARNING")
                        if self._probe_auto_stop.is_set():
                            break
                        continue
                    cur = self._query_ms_bit(pm_bit)
                    if cur is None:
                        self.log(
                            f"探针自动测试: 第 {counter + 1} 轮读 MS.PM 失败，重试",
                            "WARNING",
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
                        line = (
                            f"第 {counter + 1} 轮: {lbl1}超时/停止"
                            f"（PM={self._query_ms_bit(pm_bit)}）\n"
                        )
                        append_line(line)
                        flush_lines()
                        self.log(f"探针自动测试: {line.strip()}", "WARNING")
                        if self._probe_auto_stop.is_set():
                            break
                        continue
                    self._send_sync_quiet(cmd2)
                    t2 = self._wait_for_ms_bit(
                        pm_bit, tgt2, self._probe_auto_stop, timeout_sec=45.0
                    )
                    if t2 < 0:
                        line = (
                            f"第 {counter + 1} 轮: {lbl1} {t1:.2f}s, {lbl2}超时/停止"
                            f"（PM={self._query_ms_bit(pm_bit)}）\n"
                        )
                        append_line(line)
                        flush_lines()
                        self.log(f"探针自动测试: {line.strip()}", "WARNING")
                        if self._probe_auto_stop.is_set():
                            break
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
    
    def start_probe(self):
        """开始探测"""
        distance = self.probe_distance_entry.text()
        feed = self.probe_feed_entry.text()
        if distance and feed:
            self.send_command(f"G38.2 G91 Z-{distance} F{feed}")
    
    
