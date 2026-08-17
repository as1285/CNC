from __future__ import annotations

import re
import time
from pathlib import Path

from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QApplication,
                               QTableWidgetItem, QPlainTextEdit, QDialog, QTableWidget,
                               QMessageBox, QHeaderView, QRadioButton, QSplitter,
                               QButtonGroup, QCheckBox, QMenu, QFileDialog,
                               QStyledItemDelegate, QStyle, QStyleOptionButton,
                               QStyleOptionViewItem, QGroupBox,QProgressBar)
from PySide6.QtCore import QModelIndex, QTimer, Qt, QObject, Signal, QSize, QEvent
from PySide6.QtGui import QPainter, QPixmap, QCursor, QAction
from qfluentwidgets import (SubtitleLabel, PrimaryPushButton, SearchLineEdit, CaptionLabel,
                            TitleLabel, LineEdit, SwitchButton, setTheme,
                            BodyLabel, ComboBox, PrimaryBorderPushButton, ProgressBar)
from .controllers import (
    BacklashGapController,
    HomingAccuracyController,
    TravelSurveyController,
    XAbsG53RepeatController,
    set_grating_scale_reader,
)
from .limit_trigger_repeat import LimitTriggerRepeatController
from .soft_limit_xy import SoftLimitXYHitController
from .config import LIMIT_AGING_CYCLES, LIMIT_AGING_FILENAMES
from .executor import CommandExecutor, executor_is_connected
from .state import machstate
from .widgets_pivot_tab import PivotTabWidget

GRATING_DEVICE_ID = 0


def grating_bytes_hex(data: bytes):
    return " ".join(f"{x:02X}" for x in data)


def grating_crc_rtu(data: bytes):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1

    # 光栅尺协议要求 CRC 高位在前。
    return bytes([(crc >> 8) & 0xFF, crc & 0xFF])


class GratingScaleDevice:
    def __init__(self):
        self.ser = None

    def open(self, port):
        self.close()
        self.ser = QSerialPort()
        self.ser.setPortName(port)
        self.ser.setBaudRate(57600)
        self.ser.setDataBits(QSerialPort.DataBits.Data8)
        self.ser.setParity(QSerialPort.Parity.NoParity)
        self.ser.setStopBits(QSerialPort.StopBits.OneStop)
        self.ser.setFlowControl(QSerialPort.FlowControl.NoFlowControl)
        if not self.ser.open(QSerialPort.OpenModeFlag.ReadWrite):
            error = self.ser.errorString()
            self.ser.deleteLater()
            self.ser = None
            raise RuntimeError(f"串口打开失败：{error}")

    def close(self):
        if self.ser:
            if self.ser.isOpen():
                self.ser.close()
            self.ser.deleteLater()
            self.ser = None

    def _ensure_open(self):
        if not self.ser or not self.ser.isOpen():
            raise RuntimeError("串口未连接")

    def _read_exactly(self, size: int, timeout_ms: int = 500) -> bytes:
        data = bytearray()
        while len(data) < size:
            chunk = bytes(self.ser.read(size - len(data)))
            if chunk:
                data.extend(chunk)
                continue
            if not self.ser.waitForReadyRead(timeout_ms):
                break
        return bytes(data)

    def send(self, payload):
        self._ensure_open()
        frame = payload + grating_crc_rtu(payload)
        self.ser.clear(QSerialPort.Direction.Input)
        self.ser.write(frame)
        self.ser.flush()

        header = self._read_exactly(4)
        if len(header) < 4:
            raise RuntimeError(f"头长度不足 recv={len(header)}")

        remain = header[3] + 2
        body = self._read_exactly(remain)
        rx = header + body
        return frame, rx

    def read_xyz(self):
        payload = bytes([GRATING_DEVICE_ID, 0x41, 0x64, 0x00])
        tx, rx = self.send(payload)
        if len(rx) < 22:
            raise RuntimeError(f"返回异常 {grating_bytes_hex(rx)}")

        x_raw = int.from_bytes(rx[8:12], byteorder="big", signed=True)
        y_raw = int.from_bytes(rx[12:16], byteorder="big", signed=True)
        z_raw = int.from_bytes(rx[16:20], byteorder="big", signed=True)
        return tx, rx, x_raw / 1000.0, y_raw / 1000.0, z_raw / 1000.0

    def zero_axis(self, axis):
        self._ensure_open()
        payload = bytes([GRATING_DEVICE_ID, 0x42, ord(axis), 0x00])
        frame = payload + grating_crc_rtu(payload)
        self.ser.clear(QSerialPort.Direction.Input)
        self.ser.write(frame)
        self.ser.flush()
        return frame

    def is_open(self) -> bool:
        return self.ser is not None and self.ser.isOpen()

    def read_axis(self, axis: str) -> float:
        axis = axis.strip().upper()
        if axis not in ("X", "Y", "Z"):
            raise ValueError(f"无效轴: {axis}")
        _tx, _rx, x, y, z = self.read_xyz()
        return {"X": x, "Y": y, "Z": z}[axis]


class HomingScaleButtonDelegate(QStyledItemDelegate):
    """
    回零精度表「刻度回零」行（第 0 行）的单元格委托。
    不显示普通文本，而用系统风格绘制为按钮；左键释放时发出 scale_clicked(列索引)，
    由 XYZAxisWidget 读取当前轴/进给后调用 HomingAccuracyController.run_point。
    切换轴时通过 set_steps_mm 更新各列对应表头刻度（已不含 0 mm 列）。
    """

    # 用户点击某列按钮时发出，参数为表格列索引（0 对应表头第一个可测刻度，如 25 mm）
    scale_clicked = Signal(int)

    # 使用本委托绘制的表格行号，须与 HomingAccuracyController.ROW_BUTTON 一致
    ROW_BUTTON = 0

    def __init__(self, parent=None):
        super().__init__(parent)
        # 当前轴各列表头刻度（mm），不含 0；切换轴时由 set_steps_mm 刷新
        self._steps_mm: tuple[int, ...] = XAbsG53RepeatController.STEP_MM_XY
        # True 时按钮呈禁用态且忽略点击（单刻度回零流程进行中）
        self._busy = False

    def set_steps_mm(self, steps: tuple[int, ...]):
        """切换 X/Y/Z 时更新可测刻度元组，并触发按钮行重绘。"""
        self._steps_mm = steps
        if self.parent() and isinstance(self.parent(), QTableWidget):
            self.parent().viewport().update()

    def set_busy(self, busy: bool):
        """流程运行中置 True，禁止重复点击；结束后置 False。"""
        if self._busy != busy:
            self._busy = busy
            if self.parent() and isinstance(self.parent(), QTableWidget):
                self.parent().viewport().update()

    def _button_text(self, col: int) -> str:
        """按钮两行文案：回零 + G53 目标坐标（负的表头刻度）。"""
        if col < 0 or col >= len(self._steps_mm):
            return ""
        return f"{self._steps_mm[col]}->回零"
    

    def paint(self, painter:QPainter, option:QStyleOptionViewItem, index:QModelIndex):
        """第 0 行画成 PrimaryBorderPushButton 外观；其余行走默认委托绘制。"""
        # 非按钮行（如光栅读数行）交还给基类默认绘制
        if index.row() != self.ROW_BUTTON:
            super().paint(painter, option, index)
            return
        col = index.column()
        # 列数多于当前轴刻度数时不绘制（例如 Z 轴仅 4 列有效）
        if col >= len(self._steps_mm):
            return
        # 按 Qt 标准按钮样式绘制，而非普通表格单元格文本
        btn = QStyleOptionButton()
        # 相对单元格矩形内缩 3 px，留出边距更像独立按钮
        btn.rect = option.rect.adjusted(3, 3, -3, -3)
        # 按钮上显示的两行字（回零 + G53 −刻度）
        btn.text = self._button_text(col)
        # 默认启用态；下方 _busy 时再改为 State_None 呈灰色
        btn.state = QStyle.StateFlag.State_Enabled
        # 回零流程进行中：去掉 Enabled，呈现灰色按钮
        if self._busy:
            btn.state = QStyle.StateFlag.State_None
        if option.state & QStyle.StateFlag.State_MouseOver:
            btn.state |= QStyle.StateFlag.State_MouseOver
        if option.state & QStyle.StateFlag.State_Selected:
            btn.state |= QStyle.StateFlag.State_HasFocus
        # 取表格（或 viewport）作为 style 的绘制上下文
        w = option.widget
        if w is not None:
            # 用当前控件主题绘制标准 PushButton 外观到单元格区域
            w.style().drawControl(QStyle.ControlElement.CE_PushButton, btn, painter, w)

    def editorEvent(self, event:QEvent, model, option:QStyleOptionViewItem, index:QModelIndex):
        """处理鼠标：仅第 0 行左键释放时发射 scale_clicked，busy 或越界列不响应。"""
        if index.row() != self.ROW_BUTTON:
            return super().editorEvent(event, model, option, index)
        if self._busy:
            return True
        col = index.column()
        # 列数多于当前轴刻度数时不响应（例如 Z 轴仅 4 列有效）
        if col >= len(self._steps_mm):
            return False
        # 左键在单元格内释放视为点击，发出列号供界面启动 run_point
        if (
            event.type() == event.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.scale_clicked.emit(col)
            return True
        return super().editorEvent(event, model, option, index)


class XYZAxisWidget(QWidget):
    progress = Signal(str)
    travel_survey_finished = Signal(dict)
    # 对应主控 $110/$111/$112 最大速度（mm/min）
    EMERGENCY_IMPACT_FEED_X = 5000
    EMERGENCY_IMPACT_FEED_Y = 5000
    EMERGENCY_IMPACT_FEED_Z = 3500
    EMERGENCY_IMPACT_DEFAULT_NAME = "急停冲击Gcode.txt"
    # 行程范围：X -200~0、Y -200~0、Z -120~0，默认在 0 位。
    # 以各轴最大速度临近限位后软急停(0x85)，每轴正反方向各一次。
    EMERGENCY_IMPACT_CYCLE_LINES = (
        "G53 G90 G0 X0",
        f"$J=G21 G91 X-200 F{EMERGENCY_IMPACT_FEED_X}",
        "0x85",
        "G53 G90 G0 X-200",
        f"$J=G21 G91 X200 F{EMERGENCY_IMPACT_FEED_X}",
        "0x85",
        "G53 G90 G0 Y0",
        f"$J=G21 G91 Y-200 F{EMERGENCY_IMPACT_FEED_Y}",
        "0x85",
        "G53 G90 G0 Y-200",
        f"$J=G21 G91 Y200 F{EMERGENCY_IMPACT_FEED_Y}",
        "0x85",
        "G53 G90 G0 Z0",
        f"$J=G21 G91 Z-120 F{EMERGENCY_IMPACT_FEED_Z}",
        "0x85",
        "G53 G90 G0 Z-120",
        f"$J=G21 G91 Z120 F{EMERGENCY_IMPACT_FEED_Z}",
        "0x85",
        "G53 G90 G0 X0 Y0 Z0",
    )

    """
    「三轴模组」Tab 内 UI：点动、进给/速率、XYZ 精度页（G53 行程表）等；
    通过 set_controller 注入 CommandExecutor 与各 QObject 测试器。
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        # 点动按钮长按判定后启动连续移动
        self.jog_press_timer = QTimer()
        self.jog_press_timer.setSingleShot(True)
        self.jog_press_timer.timeout.connect(self._start_long_press_move)

        self.press_axis = None
        self.press_direction = None
        self.is_long_press = False

        # 连接后由 set_controller 注入；未连接时为 None
        self.executor = None
        # G53 行程测试控制器（连接设备后创建）
        self.x_abs_repeat_controller = None
        self.backlash_gap_controller = None
        self.homing_accuracy_controller = None
        self.travel_survey_controller = None
        self.soft_limit_xy_controller = None
        self.limit_trigger_controller = None
        self.grating_device = GratingScaleDevice()
        set_grating_scale_reader(self._read_grating_axis_for_test)
        self._last_limit_aging_dir = Path.cwd()
        self._last_gcode_dir = Path.cwd()
        self._gcode_run_active = False
        self._gcode_finish_reported = False
        self._was_alarm1 = False
        self._alarm1_mpos_records: list[tuple[float, float, float]] = []
        self._gcode_msg_client = None
        self._gcode_actions: list[tuple[str, str]] = []
        self._gcode_action_index = 0
        self._gcode_phase = "idle"
        self._gcode_jog_deadline = 0.0
        self._gcode_ready_since = 0.0
        self._gcode_play_mode = False

        self.tab = PivotTabWidget()
        layout = QVBoxLayout(self)
        layout.addWidget(self.tab)
        self.line_timer = QTimer()
        self.line_timer.setInterval(100)
        self.line_timer.timeout.connect(self._on_line_timeout)

        self._build_tabs()

    # ===== 对外接口 =====
    def set_controller(self, executor: CommandExecutor | None):
        """由主窗口注入执行器；非 None 时创建 XAbsG53RepeatController 并绑定信号。"""
        if self._gcode_msg_client is not None:
            try:
                self._gcode_msg_client.signal.message_received.disconnect(
                    self._on_gcode_device_message
                )
            except (RuntimeError, TypeError):
                pass
            self._gcode_msg_client = None

        self.executor = executor
        if executor is not None:
            self._gcode_msg_client = executor.client
            executor.client.signal.message_received.connect(
                self._on_gcode_device_message,
                Qt.ConnectionType.QueuedConnection,
            )
            self.x_abs_repeat_controller = XAbsG53RepeatController(executor)
            self.x_abs_repeat_controller.progress.connect(self.progress.emit)
            self.x_abs_repeat_controller.cell_measured.connect(
                self._on_x_abs_cell_measured
            )
            self.x_abs_repeat_controller.finished.connect(self._on_x_abs_g53_finished)
            self.backlash_gap_controller = BacklashGapController(executor)
            self.backlash_gap_controller.progress.connect(self.progress.emit)
            self.backlash_gap_controller.cell_measured.connect(
                self._on_backlash_gap_cell_measured
            )
            self.backlash_gap_controller.finished.connect(
                self._on_backlash_gap_finished
            )
            self.homing_accuracy_controller = HomingAccuracyController(executor)
            self.homing_accuracy_controller.progress.connect(self.progress.emit)
            self.homing_accuracy_controller.cell_measured.connect(
                self._on_homing_accuracy_cell_measured
            )
            self.homing_accuracy_controller.running_changed.connect(
                self._on_homing_accuracy_running_changed
            )
            self.travel_survey_controller = TravelSurveyController(executor)
            self.travel_survey_controller.progress.connect(self.progress.emit)
            self.travel_survey_controller.finished.connect(
                self._on_travel_survey_finished
            )
            self.soft_limit_xy_controller = SoftLimitXYHitController(executor)
            self.soft_limit_xy_controller.progress.connect(self.progress.emit)
            self.limit_trigger_controller = LimitTriggerRepeatController(executor)
            self.limit_trigger_controller.progress.connect(self.progress.emit)
            self.limit_trigger_controller.finished.connect(self._on_limit_trigger_finished)
        else:
            self._abort_precision_controllers()
            self.x_abs_repeat_controller = None
            self.backlash_gap_controller = None
            self.homing_accuracy_controller = None
            self.travel_survey_controller = None
            self.soft_limit_xy_controller = None
            self.limit_trigger_controller = None

    def _abort_precision_controllers(self):
        """断开连接时停止三轴精度/回程/回零流程并恢复按钮。"""
        for ctrl in (
            self.x_abs_repeat_controller,
            self.backlash_gap_controller,
            self.homing_accuracy_controller,
            self.travel_survey_controller,
            self.soft_limit_xy_controller,
            self.limit_trigger_controller,
        ):
            if ctrl is not None and ctrl.running:
                if hasattr(ctrl, "stop"):
                    ctrl.stop()
                else:
                    ctrl.running = False
                    ctrl.phase = "idle"
                    if hasattr(ctrl, "_set_running"):
                        ctrl._set_running(False)
                    if hasattr(ctrl, "_settle_phase"):
                        ctrl._settle_phase = None
        if hasattr(self, "x_abs_g53_btn"):
            self.x_abs_g53_btn.setEnabled(True)
        if hasattr(self, "backlash_gap_btn"):
            self.backlash_gap_btn.setEnabled(True)
        if hasattr(self, "_homing_btn_delegate"):
            self._homing_btn_delegate.set_busy(False)
        if hasattr(self, "travel_survey_btn"):
            self.travel_survey_btn.setEnabled(True)
        if hasattr(self, "stop_travel_survey_btn"):
            self.stop_travel_survey_btn.setEnabled(False)
        if hasattr(self, "soft_limit_xy_btn"):
            self.soft_limit_xy_btn.setEnabled(True)
        if hasattr(self, "stop_soft_limit_xy_btn"):
            self.stop_soft_limit_xy_btn.setEnabled(False)
        if hasattr(self, "limit_trigger_btn"):
            self.limit_trigger_btn.setEnabled(True)
        if hasattr(self, "stop_limit_trigger_btn"):
            self.stop_limit_trigger_btn.setEnabled(False)

    def _ensure_grating_connected(self) -> bool:
        if not self.grating_device.is_open():
            QMessageBox.warning(self, "提示", "请先在「光栅尺功能」页打开光栅尺串口")
            return False
        return True

    def _read_grating_axis_for_test(self, axis: str) -> float:
        if not self.grating_device.is_open():
            raise RuntimeError("请先在「光栅尺功能」页打开光栅尺串口")
        return self.grating_device.read_axis(axis)

    def _ensure_connected(self) -> bool:
        """未连接设备时弹窗并返回 False。"""
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return False
        return True

    def do_x_abs_g53_repeat_test(self):
        """从精度页读取轴与 F，准备表格后启动 G53 行程测试。"""
        if not self._ensure_connected():
            return
        if not self._ensure_grating_connected():
            return
        if self.x_abs_repeat_controller is None:
            QMessageBox.warning(self, "提示", "控制器未初始化")
            return
        if self.x_abs_repeat_controller.running:
            QMessageBox.warning(self, "提示", "测试正在进行中")
            return
        axis = self.x_abs_axis_combo.currentText().strip().upper()
        if axis not in ("X", "Y", "Z"):
            QMessageBox.warning(self, "提示", "请选择 X / Y / Z 轴")
            return
        self._prepare_x_abs_table_for_axis(axis)
        self._clear_x_abs_result_cells()
        try:
            feed = float(self.x_abs_feed_combo.currentText())
        except ValueError:
            QMessageBox.warning(self, "提示", "进给速度无效")
            return
        if feed <= 0:
            QMessageBox.warning(self, "提示", "进给速度须大于 0")
            return
        self.x_abs_g53_btn.setEnabled(False)
        self.x_abs_repeat_controller.start(axis=axis, feed_mm_min=feed)

    def _prepare_x_abs_table_for_axis(self, axis: str):
        """按轴调整结果表列数与表头（XY 9 列 / Z 5 列），并补全缺失的 QTableWidgetItem。"""
        if not hasattr(self, "x_abs_result_table"):
            return
        steps = XAbsG53RepeatController.steps_for_axis(axis)
        n = len(steps)
        tbl = self.x_abs_result_table
        tbl.setColumnCount(n)
        tbl.setHorizontalHeaderLabels([str(x) for x in steps])
        for r in range(XAbsG53RepeatController.TOTAL_ROWS):
            for c in range(n):
                if tbl.item(r, c) is None:
                    tbl.setItem(r, c, QTableWidgetItem(""))

    def _clear_x_abs_result_cells(self):
        """开测前清空精度表所有单元格文本。"""
        if not hasattr(self, "x_abs_result_table"):
            return
        cols = self.x_abs_result_table.columnCount()
        for r in range(XAbsG53RepeatController.TOTAL_ROWS):
            for c in range(cols):
                it = self.x_abs_result_table.item(r, c)
                if it is None:
                    self.x_abs_result_table.setItem(r, c, QTableWidgetItem(""))
                else:
                    it.setText("")
        self._reset_x_abs_stat_summary_labels()

    def _reset_x_abs_stat_summary_labels(self):
        """表格外八项统计恢复为占位「—」。"""
        if not hasattr(self, "_x_abs_stat_line_widgets"):
            return
        for lab, spec in zip(
            self._x_abs_stat_line_widgets,
            XAbsG53RepeatController.STAT_SUMMARY_SPECS,
        ):
            _dk, _mk, dcn, mcn = spec
            lab.setText(f"{dcn} {mcn}（mm）：—")

    def _on_x_abs_cell_measured(self, row: int, col: int, v: float):
        """控制器每读完一格光栅时刷新表格对应单元。"""
        if not hasattr(self, "x_abs_result_table"):
            return
        txt = f"{v:.4f}"
        it = self.x_abs_result_table.item(row, col)
        if it is None:
            self.x_abs_result_table.setItem(row, col, QTableWidgetItem(txt))
        else:
            it.setText(txt)

    def _on_x_abs_g53_finished(self, axis: str, full: list, stats: dict):
        """一次测试结束：恢复按钮、写表格、更新表格外八项统计标签。"""
        self.x_abs_g53_btn.setEnabled(True)
        if hasattr(self, "x_abs_result_table"):
            nrows = min(len(full), XAbsG53RepeatController.TOTAL_ROWS)
            for r in range(nrows):
                row = full[r]
                ncols = min(len(row), self.x_abs_result_table.columnCount())
                for c in range(ncols):
                    v = row[c]
                    txt = "" if v is None else f"{float(v):.4f}"
                    it = self.x_abs_result_table.item(r, c)
                    if it is None:
                        self.x_abs_result_table.setItem(r, c, QTableWidgetItem(txt))
                    else:
                        it.setText(txt)
        if hasattr(self, "_x_abs_stat_line_widgets"):
            for lab, spec in zip(
                self._x_abs_stat_line_widgets,
                XAbsG53RepeatController.STAT_SUMMARY_SPECS,
            ):
                dk, mk, dcn, mcn = spec
                block = stats.get(dk) or {}
                v = block.get(mk)
                lab.setText(
                    f"{dcn} {mcn}（mm）："
                    f"{XAbsG53RepeatController.format_stat_mm(v)}"
                )
        self.progress.emit(
            f"{axis} 轴 G53 行程（5 来回）测试完成，已更新表格与八项统计"
        )

    def do_backlash_gap_test(self):
        """回程间隙页：按轴与主进给启动测量。"""
        if not self._ensure_connected():
            return
        if not self._ensure_grating_connected():
            return
        if self.backlash_gap_controller is None:
            QMessageBox.warning(self, "提示", "控制器未初始化")
            return
        if self.backlash_gap_controller.running:
            QMessageBox.warning(self, "提示", "测试正在进行中")
            return
        axis = self.backlash_axis_combo.currentText().strip().upper()
        if axis not in ("X", "Y", "Z"):
            QMessageBox.warning(self, "提示", "请选择 X / Y / Z 轴")
            return
        self._prepare_backlash_gap_table_for_axis(axis)
        self._clear_backlash_gap_result_cells()
        try:
            feed = float(self.backlash_feed_combo.currentText())
        except ValueError:
            QMessageBox.warning(self, "提示", "进给速度无效")
            return
        if feed <= 0:
            QMessageBox.warning(self, "提示", "进给速度须大于 0")
            return
        self.backlash_gap_btn.setEnabled(False)
        self.backlash_gap_controller.start(axis=axis, feed_mm_min=feed)

    def _prepare_backlash_gap_table_for_axis(self, axis: str):
        if not hasattr(self, "backlash_gap_result_table"):
            return
        steps = BacklashGapController.steps_for_axis(axis)
        n = len(steps)
        tbl = self.backlash_gap_result_table
        tbl.setColumnCount(n)
        tbl.setHorizontalHeaderLabels([str(x) for x in steps])
        for r in range(BacklashGapController.TOTAL_ROWS):
            for c in range(n):
                if tbl.item(r, c) is None:
                    tbl.setItem(r, c, QTableWidgetItem(""))

    def _clear_backlash_gap_result_cells(self):
        if not hasattr(self, "backlash_gap_result_table"):
            return
        cols = self.backlash_gap_result_table.columnCount()
        for r in range(BacklashGapController.TOTAL_ROWS):
            for c in range(cols):
                it = self.backlash_gap_result_table.item(r, c)
                if it is None:
                    self.backlash_gap_result_table.setItem(r, c, QTableWidgetItem(""))
                else:
                    it.setText("")

    def _on_backlash_gap_cell_measured(self, row: int, col: int, v: float):
        if not hasattr(self, "backlash_gap_result_table"):
            return
        txt = f"{v:.4f}"
        it = self.backlash_gap_result_table.item(row, col)
        if it is None:
            self.backlash_gap_result_table.setItem(row, col, QTableWidgetItem(txt))
        else:
            it.setText(txt)

    def _on_backlash_gap_finished(self, axis: str, full: list, stats: dict):
        self.backlash_gap_btn.setEnabled(True)
        if hasattr(self, "backlash_gap_result_table"):
            nrows = min(len(full), BacklashGapController.TOTAL_ROWS)
            for r in range(nrows):
                row = full[r]
                ncols = min(len(row), self.backlash_gap_result_table.columnCount())
                for c in range(ncols):
                    v = row[c]
                    txt = "" if v is None else f"{float(v):.4f}"
                    it = self.backlash_gap_result_table.item(r, c)
                    if it is None:
                        self.backlash_gap_result_table.setItem(r, c, QTableWidgetItem(txt))
                    else:
                        it.setText(txt)
        self.progress.emit(f"{axis} 轴回程间隙测试完成，已更新表格")

    def _on_homing_scale_button_clicked(self, col: int):
        """表格按钮行：触发该列刻度回零并读光栅。"""
        if not self._ensure_connected():
            return
        if not self._ensure_grating_connected():
            return
        if self.homing_accuracy_controller is None:
            QMessageBox.warning(self, "提示", "控制器未初始化")
            return
        axis = self.homing_axis_combo.currentText().strip().upper()
        if axis not in ("X", "Y", "Z"):
            QMessageBox.warning(self, "提示", "请选择 X / Y / Z 轴")
            return
        try:
            feed = float(self.homing_feed_combo.currentText())
        except ValueError:
            QMessageBox.warning(self, "提示", "进给速度无效")
            return
        if feed <= 0:
            QMessageBox.warning(self, "提示", "进给速度须大于 0")
            return
        self.homing_accuracy_controller.run_point(
            col=col, axis=axis, feed_mm_min=feed
        )

    def _rebuild_homing_accuracy_table_for_axis(self, axis: str):
        """切换轴时更新表头列数、按钮委托刻度与结果行占位。"""
        if not hasattr(self, "homing_accuracy_result_table"):
            return
        steps = HomingAccuracyController.measure_steps_for_axis(axis)
        n = len(steps)
        tbl = self.homing_accuracy_result_table
        tbl.setColumnCount(n)
        tbl.setHorizontalHeaderLabels([str(x) for x in steps])
        if hasattr(self, "_homing_btn_delegate"):
            self._homing_btn_delegate.set_steps_mm(steps)
        for c in range(n):
            it = QTableWidgetItem("")
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            tbl.setItem(HomingAccuracyController.ROW_VALUE, c, it)
        tbl.viewport().update()

    def _on_homing_accuracy_cell_measured(self, row: int, col: int, v: float):
        if not hasattr(self, "homing_accuracy_result_table"):
            return
        if row != HomingAccuracyController.ROW_VALUE:
            return
        txt = f"{v:.4f}"
        it = self.homing_accuracy_result_table.item(row, col)
        if it is None:
            self.homing_accuracy_result_table.setItem(row, col, QTableWidgetItem(txt))
        else:
            it.setText(txt)

    def _on_homing_accuracy_running_changed(self, busy: bool):
        if hasattr(self, "_homing_btn_delegate"):
            self._homing_btn_delegate.set_busy(busy)
        if hasattr(self, "homing_axis_combo"):
            self.homing_axis_combo.setEnabled(not busy)
        if hasattr(self, "homing_feed_combo"):
            self.homing_feed_combo.setEnabled(not busy)

    # ===== 构建 Tab =====
    def _build_tabs(self):
        self.control_xyz_widget = QWidget()
        self.tab.addTab(self.control_xyz_widget,"控制台")

        # ===== Tab1：三轴模组 =====
        self.xsy_module_widget = QWidget()
        self.tab.addTab(self.xsy_module_widget, "三模组测试")

        self.grating_scale_widget = QWidget()
        self.tab.addTab(self.grating_scale_widget, "光栅尺功能")

        # ===== Tab2（占位）=====
        self.xsy_precision_widget = QWidget()
        self.tab.addTab(self.xsy_precision_widget,"XYZ精度测试")

        self.backlash_gap_widget = QWidget()
        self.tab.addTab(self.backlash_gap_widget, "回程间隙")

        self.homing_accuracy_widget = QWidget()
        self.tab.addTab(self.homing_accuracy_widget, "回零精度测试")

        self._build_control_xsy_page()
        self._build_xsy_module_page()
        self._build_grating_scale_page()
        self._build_xsy_precision_page()
        self._build_backlash_gap_page()
        self._build_homing_accuracy_page()
        self._bind_signals()


    def _build_control_xsy_page(self):
        layout_v = QVBoxLayout(self.control_xyz_widget)

        relative_move_group = QGroupBox("XYZ相对移动，（支持长按移动）")
        relative_move_layout = QVBoxLayout(relative_move_group)
        h_layout = QHBoxLayout()
        self.x_reduce_lineedit = LineEdit()
        self.x_reduce_btn = PrimaryBorderPushButton("X-")
        self.x_plus_lineedit = LineEdit()
        self.x_plus_btn = PrimaryBorderPushButton("X+")
        h_layout.addWidget(self.x_reduce_lineedit)
        h_layout.addWidget(self.x_reduce_btn)
        h_layout.addStretch()
        h_layout.addWidget(self.x_plus_lineedit)
        h_layout.addWidget(self.x_plus_btn)

        h_layout2 = QHBoxLayout()
        self.y_reduce_lineedit = LineEdit()
        self.y_reduce_btn = PrimaryBorderPushButton("Y-")
        self.y_plus_lineedit = LineEdit()
        self.y_plus_btn = PrimaryBorderPushButton("Y+")
        h_layout2.addWidget(self.y_reduce_lineedit)
        h_layout2.addWidget(self.y_reduce_btn)
        h_layout2.addStretch()
        h_layout2.addWidget(self.y_plus_lineedit)
        h_layout2.addWidget(self.y_plus_btn)

        h_layout3 = QHBoxLayout()
        self.z_reduce_lineedit = LineEdit()
        self.z_reduce_btn = PrimaryBorderPushButton("Z-")
        self.z_plus_lineedit = LineEdit()
        self.z_plus_btn = PrimaryBorderPushButton("Z+")
        h_layout3.addWidget(self.z_reduce_lineedit)
        h_layout3.addWidget(self.z_reduce_btn)
        h_layout3.addStretch()
        h_layout3.addWidget(self.z_plus_lineedit)
        h_layout3.addWidget(self.z_plus_btn)

        relative_move_layout.addLayout(h_layout)
        relative_move_layout.addLayout(h_layout2)
        relative_move_layout.addLayout(h_layout3)
        layout_v.addWidget(relative_move_group)

        absolute_move_group = QGroupBox("XYZ绝对移动")
        absolute_move_layout = QHBoxLayout()
        absolute_move_group.setLayout(absolute_move_layout)
        self.absolute_x_lineedit = LineEdit()
        self.absolute_x_lineedit.setPlaceholderText("X的绝对坐标")
        self.absolute_y_lineedit = LineEdit()
        self.absolute_y_lineedit.setPlaceholderText("Y的绝对坐标")
        self.absolute_z_lineedit = LineEdit()
        self.absolute_z_lineedit.setPlaceholderText("Z的绝对坐标")
        self.absolute_move_btn = PrimaryBorderPushButton("移动到该绝对坐标")
        absolute_move_layout.addWidget(self.absolute_x_lineedit)
        absolute_move_layout.addWidget(self.absolute_y_lineedit)
        absolute_move_layout.addWidget(self.absolute_z_lineedit)
        absolute_move_layout.addWidget(self.absolute_move_btn)
        layout_v.addWidget(absolute_move_group)

        layout_v.addStretch()

        feed_list = ["0.01mm","0.1mm","1mm","5mm","10mm","50mm"]
        speed_list = ["10","50","100","200","500","1000","2000","3000","4000"]
        self.feed_combobox = ComboBox()
        self.feed_combobox.addItems(feed_list)
        self.feed_combobox.setCurrentText("5mm")
        self.speed_combobox=ComboBox()
        self.speed_combobox.addItems(speed_list)
        self.speed_combobox.setCurrentText("1000")
        bottom_control_layout = QHBoxLayout()
        feed_label = BodyLabel("给进：")
        bottom_control_layout.addWidget(feed_label)
        bottom_control_layout.addWidget(self.feed_combobox)
        speed_label = BodyLabel("速率：")
        bottom_control_layout.addWidget(speed_label)
        bottom_control_layout.addWidget(self.speed_combobox)
        bottom_control_layout.addStretch()
        self.reset_btn = PrimaryPushButton("XYZ三轴原点复归")
        bottom_control_layout.addWidget(self.reset_btn)
        layout_v.addLayout(bottom_control_layout)
        layout_v.addStretch()


    def _build_xsy_precision_page(self):
        layout_v = QVBoxLayout(self.xsy_precision_widget)
        hint = SubtitleLabel(
            "G53 单轴行程：X/Y 表头 0～200（步距 25）；Z 表头 0～100。"
            "每个来回：负向从 0 走到最远，**不在 0 读光栅**，在 25～最大行程各读；"
            "正向从最远回到 0，**不在最远端读**，在 0～倒数第二档各读（X/Y 每向 8 次，Z 每向 4 次）。"
            "5 个来回共 10 行数据；结束后表格下方显示负向/正向各四项统计（单位 mm）。"
            "统计约定：名义值为表头刻度；重复定位为每列极差 max−min 的列平均/列最大；"
            "定位精度为每列「各次读数相对名义值绝对误差的平均」的列平均/列最大。"
            "请先在「光栅尺功能」页打开光栅尺串口；测试时按所选轴读取对应光栅数值。"
        )
        hint.setWordWrap(True)
        layout_v.addWidget(hint)
        row_x_abs = QHBoxLayout()
        row_x_abs.addWidget(BodyLabel("轴:"))
        self.x_abs_axis_combo = ComboBox()
        self.x_abs_axis_combo.addItems(["X", "Y", "Z"])
        self.x_abs_axis_combo.setCurrentText("X")
        self.x_abs_axis_combo.setFixedWidth(72)
        row_x_abs.addWidget(self.x_abs_axis_combo)
        row_x_abs.addWidget(BodyLabel("进给 F (mm/min):"))
        self.x_abs_feed_combo = ComboBox()
        self.x_abs_feed_combo.addItems(["500", "1500", "3000"])
        self.x_abs_feed_combo.setCurrentText("1500")
        self.x_abs_feed_combo.setFixedWidth(100)
        row_x_abs.addWidget(self.x_abs_feed_combo)
        self.x_abs_g53_btn = PrimaryPushButton("开始 G53 行程（5 来回）")
        row_x_abs.addWidget(self.x_abs_g53_btn)
        row_x_abs.addStretch()
        layout_v.addLayout(row_x_abs)

        self.x_abs_result_table = QTableWidget(
            XAbsG53RepeatController.TOTAL_ROWS,
            XAbsG53RepeatController.MAX_NUM_COLS,
        )
        self.x_abs_result_table.setHorizontalHeaderLabels(
            [str(x) for x in XAbsG53RepeatController.STEP_MM_XY]
        )
        self.x_abs_result_table.setVerticalHeaderLabels(
            list(XAbsG53RepeatController.ROW_LABELS)
        )
        self.x_abs_result_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        for r in range(XAbsG53RepeatController.TOTAL_ROWS):
            for c in range(XAbsG53RepeatController.MAX_NUM_COLS):
                self.x_abs_result_table.setItem(r, c, QTableWidgetItem(""))
        layout_v.addWidget(self.x_abs_result_table, 1)

        # 表格外统计：横向两列，左负向、右正向，各 4 个纵向标签
        self._x_abs_stat_line_widgets: list[BodyLabel] = []
        stat_h = QHBoxLayout()
        minus_v = QVBoxLayout()
        plus_v = QVBoxLayout()
        for spec in XAbsG53RepeatController.STAT_SUMMARY_SPECS:
            _dk, _mk, dcn, mcn = spec
            lab = BodyLabel(f"{dcn} {mcn}（mm）：—")
            self._x_abs_stat_line_widgets.append(lab)
            if spec[0] == "minus":
                minus_v.addWidget(lab)
            else:
                plus_v.addWidget(lab)
        stat_h.addLayout(minus_v, 1)
        stat_h.addSpacing(32)
        stat_h.addLayout(plus_v, 1)
        layout_v.addLayout(stat_h)

    def _build_backlash_gap_page(self):
        layout_v = QVBoxLayout(self.backlash_gap_widget)
        hint = SubtitleLabel(
            "表头刻度与「XYZ精度测试」G53 行程表一致：X/Y 为 0～200 mm（步距 25）；Z 为 0～100 mm。"
            "**一个来回** 两行：**去程** 先到 G53 0，再逐档走向最大负行程；**回程** 再逐档回到 G53 0。"
            "光栅测量与精度页负向一致：**从表头 25 mm 列起测**，**0 mm 列不测**（表格该列留空）。"
            "每档：主进给定位后 **F50** 微动——**第一次步进 1 mm 读 R1**，**第二次步进 1 mm 不读**，"
            "**返回 1 mm 读 R2**（去程 −1/−1/+1 mm，回程 +1/+1/−1 mm）；记入 **|R1−R2|**（mm）。"
        )
        hint.setWordWrap(True)
        layout_v.addWidget(hint)
        row_bl = QHBoxLayout()
        row_bl.addWidget(BodyLabel("轴:"))
        self.backlash_axis_combo = ComboBox()
        self.backlash_axis_combo.addItems(["X", "Y", "Z"])
        self.backlash_axis_combo.setCurrentText("X")
        self.backlash_axis_combo.setFixedWidth(72)
        row_bl.addWidget(self.backlash_axis_combo)
        row_bl.addWidget(BodyLabel("主定位进给 F (mm/min):"))
        self.backlash_feed_combo = ComboBox()
        self.backlash_feed_combo.addItems(["500", "1500", "3000"])
        self.backlash_feed_combo.setCurrentText("1500")
        self.backlash_feed_combo.setFixedWidth(100)
        row_bl.addWidget(self.backlash_feed_combo)
        self.backlash_gap_btn = PrimaryPushButton("开始回程间隙测量")
        row_bl.addWidget(self.backlash_gap_btn)
        row_bl.addStretch()
        layout_v.addLayout(row_bl)

        self.backlash_gap_result_table = QTableWidget(
            BacklashGapController.TOTAL_ROWS,
            BacklashGapController.MAX_NUM_COLS,
        )
        self.backlash_gap_result_table.setHorizontalHeaderLabels(
            [str(x) for x in XAbsG53RepeatController.STEP_MM_XY]
        )
        self.backlash_gap_result_table.setVerticalHeaderLabels(
            list(BacklashGapController.ROW_LABELS)
        )
        self.backlash_gap_result_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        for r in range(BacklashGapController.TOTAL_ROWS):
            for c in range(BacklashGapController.MAX_NUM_COLS):
                self.backlash_gap_result_table.setItem(r, c, QTableWidgetItem(""))
        layout_v.addWidget(self.backlash_gap_result_table, 1)

    def _build_homing_accuracy_page(self):
        layout_v = QVBoxLayout(self.homing_accuracy_widget)
        hint = SubtitleLabel(
            "表头刻度与「XYZ精度测试」一致，**不含 0 mm**：X/Y 为 25～200 mm；Z 为 25～100 mm。"
            "光栅尺不能通信回零：请先选 **轴** 与 **主定位进给 F**，再点表格 **第一行** 对应刻度按钮；"
            "将自动 G53 定位到 −表头值、发 **$HX/$HY/$HZ** 回零，读光栅后填入 **第二行**。"
        )
        hint.setWordWrap(True)
        layout_v.addWidget(hint)
        row_hm = QHBoxLayout()
        row_hm.addWidget(BodyLabel("轴:"))
        self.homing_axis_combo = ComboBox()
        self.homing_axis_combo.addItems(["X", "Y", "Z"])
        self.homing_axis_combo.setCurrentText("X")
        self.homing_axis_combo.setFixedWidth(72)
        row_hm.addWidget(self.homing_axis_combo)
        row_hm.addWidget(BodyLabel("主定位进给 F (mm/min):"))
        self.homing_feed_combo = ComboBox()
        self.homing_feed_combo.addItems(["500", "1500", "3000"])
        self.homing_feed_combo.setCurrentText("1500")
        self.homing_feed_combo.setFixedWidth(100)
        row_hm.addWidget(self.homing_feed_combo)
        row_hm.addStretch()
        layout_v.addLayout(row_hm)

        self.homing_accuracy_result_table = QTableWidget(
            HomingAccuracyController.TOTAL_ROWS,
            HomingAccuracyController.MAX_MEASURE_COLS,
        )
        self.homing_accuracy_result_table.setVerticalHeaderLabels(
            list(HomingAccuracyController.ROW_LABELS)
        )
        self.homing_accuracy_result_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.homing_accuracy_result_table.verticalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self._homing_btn_delegate = HomingScaleButtonDelegate(
            self.homing_accuracy_result_table
        )
        self._homing_btn_delegate.scale_clicked.connect(
            self._on_homing_scale_button_clicked
        )
        self.homing_accuracy_result_table.setItemDelegateForRow(
            HomingAccuracyController.ROW_BUTTON,
            self._homing_btn_delegate,
        )
        self.homing_axis_combo.currentTextChanged.connect(
            self._on_homing_axis_changed
        )
        self.homing_accuracy_result_table.setRowHeight(
            HomingAccuracyController.ROW_BUTTON, 56
        )
        self._rebuild_homing_accuracy_table_for_axis("X")
        layout_v.addWidget(self.homing_accuracy_result_table, 1)

    def _on_homing_axis_changed(self, axis: str):
        if self.homing_accuracy_controller and self.homing_accuracy_controller.running:
            return
        self._rebuild_homing_accuracy_table_for_axis(axis)

    # ===== 构建分页内容 =====
    def _build_xsy_module_page(self):
        layout_v = QVBoxLayout(self.xsy_module_widget)

        ggcode_layout = QHBoxLayout()
        ggcode_layout.addWidget(BodyLabel("来回次数："))
        self.number_of_cycles_edit = LineEdit()
        self.number_of_cycles_edit.setFixedWidth(120)
        self.number_of_cycles_edit.setPlaceholderText("请输入来回次数")
        self.number_of_cycles_edit.setText("100")
        self.normal_old_btn = PrimaryBorderPushButton("生成普通老化gcode")
        self.x_limit_old_btn = PrimaryBorderPushButton("生成X轴限位触发gcode")
        self.y_limit_old_btn = PrimaryBorderPushButton("生成Y轴限位触发gcode")
        self.z_limit_old_btn = PrimaryBorderPushButton("生成Z轴限位触发gcode")
        self.xyz_limit_old_btn = PrimaryBorderPushButton("生成XYZ轴限位触发gcode")
        self.emergency_impact_btn = PrimaryBorderPushButton("生成急停冲击Gcode")
        self.emergency_impact_btn.setMinimumWidth(150)
        ggcode_layout.addWidget(self.number_of_cycles_edit)
        ggcode_layout.addWidget(self.emergency_impact_btn)
        ggcode_layout.addWidget(self.normal_old_btn)
        ggcode_layout.addWidget(self.x_limit_old_btn)
        ggcode_layout.addWidget(self.y_limit_old_btn)
        ggcode_layout.addWidget(self.z_limit_old_btn)
        ggcode_layout.addWidget(self.xyz_limit_old_btn)
        ggcode_layout.addStretch()
        layout_v.addLayout(ggcode_layout)

        run_gcode_layout = QHBoxLayout()
        self.run_gcode_btn = PrimaryBorderPushButton("运行Gcode")
        self.stop_gcode_btn = PrimaryBorderPushButton("停止运行Gcode")
        run_gcode_layout.addWidget(self.run_gcode_btn)
        run_gcode_layout.addWidget(self.stop_gcode_btn)
        layout_v.addLayout(run_gcode_layout)
        self.process = QProgressBar()
        layout_v.addWidget(self.process)

        self.travel_tip_label = SubtitleLabel("")
        self.travel_tip_label.setWordWrap(True)
        layout_v.addWidget(self.travel_tip_label)

        travel_select_layout = QHBoxLayout()
        travel_select_layout.addWidget(BodyLabel("参与测试的轴："))
        self.travel_axis_checks: dict[str, QCheckBox] = {}
        for axis in ("X", "Y", "Z"):
            checkbox = QCheckBox(axis)
            checkbox.setChecked(True)
            checkbox.stateChanged.connect(self._update_travel_survey_tip)
            self.travel_axis_checks[axis] = checkbox
            travel_select_layout.addWidget(checkbox)
        travel_select_layout.addWidget(BodyLabel("测试次数："))
        self.travel_repeat_count_edit = LineEdit()
        self.travel_repeat_count_edit.setText("1")
        self.travel_repeat_count_edit.setPlaceholderText("次数，默认1")
        self.travel_repeat_count_edit.setFixedWidth(80)
        self.travel_repeat_count_edit.textChanged.connect(self._update_travel_survey_tip)
        travel_select_layout.addWidget(self.travel_repeat_count_edit)
        travel_select_layout.addStretch()
        layout_v.addLayout(travel_select_layout)
        self._update_travel_survey_tip()

        travel_layout = QHBoxLayout()
        self.travel_survey_btn = PrimaryBorderPushButton("开始行程摸底测试")
        self.stop_travel_survey_btn = PrimaryBorderPushButton("停止行程摸底")
        self.stop_travel_survey_btn.setEnabled(False)
        travel_layout.addWidget(self.travel_survey_btn)
        travel_layout.addWidget(self.stop_travel_survey_btn)
        travel_layout.addStretch()
        layout_v.addLayout(travel_layout)

        self.limit_tip_label = SubtitleLabel("")
        self.limit_tip_label.setWordWrap(True)
        layout_v.addWidget(self.limit_tip_label)
        limit_select_layout = QHBoxLayout()
        limit_select_layout.addWidget(BodyLabel("限位触发轴："))
        self.limit_axis_checks: dict[str, QCheckBox] = {}
        for axis in ("X", "Y", "Z"):
            checkbox = QCheckBox(axis)
            checkbox.setChecked(True)
            checkbox.stateChanged.connect(self._update_limit_trigger_tip)
            self.limit_axis_checks[axis] = checkbox
            limit_select_layout.addWidget(checkbox)
        limit_select_layout.addWidget(BodyLabel("每侧次数："))
        self.limit_repeat_count_edit = LineEdit()
        self.limit_repeat_count_edit.setText("100")
        self.limit_repeat_count_edit.setPlaceholderText("每侧次数")
        self.limit_repeat_count_edit.setFixedWidth(80)
        self.limit_repeat_count_edit.textChanged.connect(self._update_limit_trigger_tip)
        limit_select_layout.addWidget(self.limit_repeat_count_edit)
        limit_select_layout.addStretch()
        layout_v.addLayout(limit_select_layout)
        self._update_limit_trigger_tip()
        limit_layout = QHBoxLayout()
        self.limit_trigger_btn = PrimaryBorderPushButton("开始限位触发测试")
        self.stop_limit_trigger_btn = PrimaryBorderPushButton("停止限位触发")
        self.stop_limit_trigger_btn.setEnabled(False)
        limit_layout.addWidget(self.limit_trigger_btn)
        limit_layout.addWidget(self.stop_limit_trigger_btn)
        limit_layout.addStretch()
        layout_v.addLayout(limit_layout)

        soft_tip = SubtitleLabel(
            "XY 软限位持续撞击：先读取 $130/$131 最大行程，"
            "撞击目标与行程一致；再回零、发送 $20=1，"
            "在 X0/Y0 与该目标之间持续往返（F1500），"
            "报警后自动解锁并继续，直到手动停止。"
        )
        soft_tip.setWordWrap(True)
        layout_v.addWidget(soft_tip)
        soft_layout = QHBoxLayout()
        self.soft_limit_xy_btn = PrimaryBorderPushButton("开始XY软限位撞击")
        self.stop_soft_limit_xy_btn = PrimaryBorderPushButton("停止XY软限位撞击")
        self.stop_soft_limit_xy_btn.setEnabled(False)
        soft_layout.addWidget(self.soft_limit_xy_btn)
        soft_layout.addWidget(self.stop_soft_limit_xy_btn)
        soft_layout.addStretch()
        layout_v.addLayout(soft_layout)
        layout_v.addStretch()

    def _build_grating_scale_page(self):
        layout_v = QVBoxLayout(self.grating_scale_widget)

        connection_layout = QHBoxLayout()
        self.grating_port_combo = ComboBox()
        self.grating_refresh_btn = PrimaryBorderPushButton("刷新串口")
        self.grating_open_btn = PrimaryBorderPushButton("打开串口")
        self.grating_close_btn = PrimaryBorderPushButton("关闭串口")
        connection_layout.addWidget(self.grating_port_combo)
        connection_layout.addWidget(self.grating_refresh_btn)
        connection_layout.addWidget(self.grating_open_btn)
        connection_layout.addWidget(self.grating_close_btn)
        layout_v.addLayout(connection_layout)

        self.grating_status_label = BodyLabel("未连接")
        self.grating_x_label = BodyLabel("X: ---")
        self.grating_y_label = BodyLabel("Y: ---")
        self.grating_z_label = BodyLabel("Z: ---")
        layout_v.addWidget(self.grating_status_label)
        layout_v.addWidget(self.grating_x_label)
        layout_v.addWidget(self.grating_y_label)
        layout_v.addWidget(self.grating_z_label)

        self.grating_read_btn = PrimaryBorderPushButton("读取XYZ")
        layout_v.addWidget(self.grating_read_btn)

        zero_axis_layout = QHBoxLayout()
        self.grating_zero_x_btn = PrimaryBorderPushButton("X清零")
        self.grating_zero_y_btn = PrimaryBorderPushButton("Y清零")
        self.grating_zero_z_btn = PrimaryBorderPushButton("Z清零")
        zero_axis_layout.addWidget(self.grating_zero_x_btn)
        zero_axis_layout.addWidget(self.grating_zero_y_btn)
        zero_axis_layout.addWidget(self.grating_zero_z_btn)
        layout_v.addLayout(zero_axis_layout)

        self.grating_zero_all_btn = PrimaryBorderPushButton("全部清零")
        layout_v.addWidget(self.grating_zero_all_btn)

        self.grating_log = QPlainTextEdit()
        self.grating_log.setReadOnly(True)
        layout_v.addWidget(self.grating_log, 1)

        self.refresh_grating_ports()

    # ===== 信号绑定 =====
    def _bind_signals(self):
        self.reset_btn.clicked.connect(self.reset)
        self.absolute_move_btn.clicked.connect(self.do_absolute_move)

        # X轴
        self.x_plus_btn.pressed.connect(
            lambda: self.handle_move_pressed("X", "+")
        )
        self.x_plus_btn.released.connect(self.handle_move_released)

        self.x_reduce_btn.pressed.connect(
            lambda: self.handle_move_pressed("X", "-")
        )
        self.x_reduce_btn.released.connect(self.handle_move_released)

        #Y轴
        self.y_plus_btn.pressed.connect(
            lambda: self.handle_move_pressed("Y", "+")
        )
        self.y_plus_btn.released.connect(self.handle_move_released)

        self.y_reduce_btn.pressed.connect(
            lambda: self.handle_move_pressed("Y", "-")
        )
        self.y_reduce_btn.released.connect(self.handle_move_released)
        #Z轴
        self.z_plus_btn.pressed.connect(
            lambda: self.handle_move_pressed("Z", "+")
        )
        self.z_plus_btn.released.connect(self.handle_move_released)

        self.z_reduce_btn.pressed.connect(
            lambda: self.handle_move_pressed("Z", "-")
        )
        self.z_reduce_btn.released.connect(self.handle_move_released)

        self.x_abs_g53_btn.clicked.connect(self.do_x_abs_g53_repeat_test)
        self.backlash_gap_btn.clicked.connect(self.do_backlash_gap_test)
        self.grating_refresh_btn.clicked.connect(self.refresh_grating_ports)
        self.grating_open_btn.clicked.connect(self.open_grating_port)
        self.grating_close_btn.clicked.connect(self.close_grating_port)
        self.grating_read_btn.clicked.connect(self.read_grating_xyz)
        self.grating_zero_x_btn.clicked.connect(lambda: self.zero_grating_axis("X"))
        self.grating_zero_y_btn.clicked.connect(lambda: self.zero_grating_axis("Y"))
        self.grating_zero_z_btn.clicked.connect(lambda: self.zero_grating_axis("Z"))
        self.grating_zero_all_btn.clicked.connect(self.zero_all_grating_axes)

        self.normal_old_btn.clicked.connect(lambda: self.do_generate_limit_aging_gcode("XYZ"))
        self.x_limit_old_btn.clicked.connect(lambda: self.do_generate_limit_aging_gcode("X"))
        self.y_limit_old_btn.clicked.connect(lambda: self.do_generate_limit_aging_gcode("Y"))
        self.z_limit_old_btn.clicked.connect(lambda: self.do_generate_limit_aging_gcode("Z"))
        self.xyz_limit_old_btn.clicked.connect(self.do_generate_xyz_limit_aging_gcode)
        self.emergency_impact_btn.clicked.connect(self.do_generate_emergency_impact_gcode)

        self.run_gcode_btn.clicked.connect(self.do_run_gcode)
        self.stop_gcode_btn.clicked.connect(self.do_stop_gcode)
        self.travel_survey_btn.clicked.connect(self.do_travel_survey)
        self.stop_travel_survey_btn.clicked.connect(self.do_stop_travel_survey)
        self.soft_limit_xy_btn.clicked.connect(self.do_soft_limit_xy_hit)
        self.stop_soft_limit_xy_btn.clicked.connect(self.do_stop_soft_limit_xy_hit)
        self.limit_trigger_btn.clicked.connect(self.do_limit_trigger)
        self.stop_limit_trigger_btn.clicked.connect(self.do_stop_limit_trigger)

    def _on_line_timeout(self):
        if self._gcode_play_mode and self._gcode_run_active:
            self._tick_gcode_player()
            return

        if machstate.current_run_line != 0:
            self.process.setValue(machstate.current_run_line)

        if not self._gcode_run_active or self._gcode_finish_reported:
            return

        maximum = self.process.maximum()
        if maximum > 0 and self.process.value() >= maximum:
            self._on_gcode_run_finished()

    def _on_gcode_device_message(self, text: str, timestamp: float):
        if not self._gcode_run_active or "MPos" not in text:
            return

        is_alarm1 = (
            machstate.idle_status.lower() == "alarm"
            and machstate.alarm_code == 1
        )
        if is_alarm1 and not self._was_alarm1:
            self._record_alarm1_mpos()
        self._was_alarm1 = is_alarm1

    def _record_alarm1_mpos(self):
        record = (machstate.mpos_x, machstate.mpos_y, machstate.mpos_z)
        self._alarm1_mpos_records.append(record)
        index = len(self._alarm1_mpos_records)
        self.progress.emit(
            f"alarm:1 记录 MPos #{index}: "
            f"X={record[0]:.4f} Y={record[1]:.4f} Z={record[2]:.4f}"
        )

    def _calc_axis_range(
        self, values: list[float]
    ) -> tuple[tuple[float, float, float] | None, tuple[float, float, float] | None]:
        """分别计算 >0 与 <0 两部分的极差，返回 (正侧, 负侧)。"""

        def _range(part: list[float]) -> tuple[float, float, float] | None:
            if not part:
                return None
            minimum = min(part)
            maximum = max(part)
            return maximum - minimum, minimum, maximum

        positive = [v for v in values if v > 0]
        negative = [v for v in values if v < 0]
        return _range(positive), _range(negative)

    def _emit_axis_range_report(self, axis: str, values: list[float]):
        pos_range, neg_range = self._calc_axis_range(values)

        if pos_range is not None:
            span, minimum, maximum = pos_range
            self.progress.emit(
                f"{axis} >0 极差: {span:.4f} mm (min={minimum:.4f}, max={maximum:.4f})"
            )
        else:
            self.progress.emit(f"{axis} >0 极差: 无数据")

        if neg_range is not None:
            span, minimum, maximum = neg_range
            self.progress.emit(
                f"{axis} <0 极差: {span:.4f} mm (min={minimum:.4f}, max={maximum:.4f})"
            )
        else:
            self.progress.emit(f"{axis} <0 极差: 无数据")

    def _on_gcode_run_finished(self):
        if self._gcode_finish_reported:
            return
        self._gcode_finish_reported = True
        self._gcode_run_active = False
        self.line_timer.stop()

        records = self._alarm1_mpos_records
        self.progress.emit("===== Gcode 运行完成 =====")
        if not records:
            self.progress.emit("未记录到 alarm:1 触发点，无法计算 MPos 极差")
            return

        xs = [item[0] for item in records]
        ys = [item[1] for item in records]
        zs = [item[2] for item in records]

        self.progress.emit(f"alarm:1 共触发 {len(records)} 次")
        self._emit_axis_range_report("X", xs)
        self._emit_axis_range_report("Y", ys)
        self._emit_axis_range_report("Z", zs)

    def _reset_gcode_run_tracking(self):
        self._gcode_run_active = False
        self._gcode_finish_reported = False
        self._was_alarm1 = False
        self._alarm1_mpos_records = []
        self._gcode_actions = []
        self._gcode_action_index = 0
        self._gcode_phase = "idle"
        self._gcode_jog_deadline = 0.0
        self._gcode_ready_since = 0.0
        self._gcode_play_mode = False

    @staticmethod
    def _prepare_gcode_actions(raw_lines: list[str]) -> list[tuple[str, str]]:
        lines = [line.strip() for line in raw_lines if line.strip()]
        actions: list[tuple[str, str]] = []
        index = 0
        while index < len(lines):
            line = lines[index]
            next_line = lines[index + 1] if index + 1 < len(lines) else ""
            if line.upper().startswith("$J=") and next_line.lower() == "0x85":
                actions.append(("jog_soft_stop", line))
                index += 2
            elif line.lower() == "0x85":
                actions.append(("soft_stop", line))
                index += 1
            else:
                actions.append(("cmd", line))
                index += 1
        return actions

    @staticmethod
    def _estimate_jog_soft_stop_delay_ms(jog_cmd: str) -> int:
        """根据行程/进给估算接近终点前发送软急停的时间。"""
        feed_match = re.search(r"F\s*([0-9.]+)", jog_cmd, re.IGNORECASE)
        axis_match = re.search(r"([XYZ])\s*([-+]?[0-9.]+)", jog_cmd, re.IGNORECASE)
        feed = float(feed_match.group(1)) if feed_match else 4000.0
        distance = abs(float(axis_match.group(2))) if axis_match else 200.0
        if feed <= 0:
            feed = 4000.0
        # mm / (mm/min) * 60s * 1000ms，临近终点约 80% 行程处软急停
        move_ms = distance / feed * 60.0 * 1000.0
        return max(300, int(move_ms * 0.8))

    def _tick_gcode_player(self):
        if not self._gcode_run_active or self._gcode_finish_reported:
            return

        idle = machstate.idle_status.strip().lower()
        now = time.time()

        if self._gcode_phase == "wait_ready":
            if idle == "ready":
                if self._gcode_ready_since <= 0:
                    self._gcode_ready_since = now
                elif now - self._gcode_ready_since >= 0.4:
                    self._gcode_ready_since = 0.0
                    self._gcode_phase = "idle"
                    self._play_next_gcode_action()
            else:
                self._gcode_ready_since = 0.0
            return

        if self._gcode_phase == "wait_jog_soft_stop":
            if now >= self._gcode_jog_deadline:
                self.executor.client.send_text("0x85")
                self.progress.emit("点动过程中发送软急停：0x85")
                self._gcode_phase = "wait_ready"
                self._gcode_ready_since = 0.0
            return

        if self._gcode_phase == "wait_executor":
            if not self.executor.waiting and not self.executor.queue and idle == "ready":
                if self._gcode_ready_since <= 0:
                    self._gcode_ready_since = now
                elif now - self._gcode_ready_since >= 0.3:
                    self._gcode_ready_since = 0.0
                    self._gcode_phase = "idle"
                    self._play_next_gcode_action()
            else:
                self._gcode_ready_since = 0.0

    def _play_next_gcode_action(self):
        if not self._gcode_run_active or self._gcode_finish_reported:
            return

        if self._gcode_action_index >= len(self._gcode_actions):
            self.process.setValue(self.process.maximum())
            self._on_gcode_run_finished()
            return

        kind, payload = self._gcode_actions[self._gcode_action_index]
        self._gcode_action_index += 1
        self.process.setValue(self._gcode_action_index)
        self.progress.emit(
            f"运行 Gcode [{self._gcode_action_index}/{len(self._gcode_actions)}] {payload}"
        )

        if kind == "cmd":
            self.executor.enqueue(payload)
            self._gcode_phase = "wait_executor"
            self._gcode_ready_since = 0.0
        elif kind == "jog_soft_stop":
            self.executor.client.send_text(payload)
            delay_ms = self._estimate_jog_soft_stop_delay_ms(payload)
            self._gcode_jog_deadline = time.time() + delay_ms / 1000.0
            self._gcode_phase = "wait_jog_soft_stop"
            self.progress.emit(f"点动已发送，约 {delay_ms}ms 后软急停")
        elif kind == "soft_stop":
            self.executor.client.send_text("0x85")
            self._gcode_phase = "wait_ready"
            self._gcode_ready_since = 0.0

    def do_run_gcode(self):
        if not self._ensure_connected():
            return

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 G-code 文件",
            str(self._last_gcode_dir),
            "G-code Files (*.txt *.nc *.gcode);;All Files (*)",
        )
        if not file_path:
            return

        path = Path(file_path)
        self._last_gcode_dir = path.parent
        try:
            raw_text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raw_text = path.read_text(encoding="gbk")
        raw_lines = raw_text.splitlines()
        actions = self._prepare_gcode_actions(raw_lines)
        if not actions:
            QMessageBox.warning(self, "提示", "G-code 文件为空")
            return

        self._reset_gcode_run_tracking()
        self._gcode_run_active = True
        self._gcode_actions = actions
        self._gcode_action_index = 0
        self.process.setRange(0, len(actions))
        self.process.setValue(0)
        self.executor.clear()

        # 急停冲击等含 $J/0x85 的脚本用专用播放器；普通老化仍走队列并加 N 行号
        needs_player = any(kind != "cmd" for kind, _ in actions)
        self._gcode_play_mode = needs_player
        self.progress.emit(f"开始运行 Gcode：{path.name}，共 {len(actions)} 步")
        self.line_timer.start()

        if needs_player:
            self._play_next_gcode_action()
        else:
            self.executor.enqueue_list([payload for _, payload in actions])

    def do_stop_gcode(self):
        if self.executor is not None and executor_is_connected(self.executor):
            self.executor.client.send_text("0x85")
            self.executor.clear()
        self._reset_gcode_run_tracking()
        self.line_timer.stop()
        self.process.setValue(0)
        self.progress.emit("已停止运行 Gcode")

    def do_travel_survey(self):
        if not self._ensure_connected():
            return
        if not self.travel_survey_controller:
            QMessageBox.warning(self, "错误", "未连接测试控制器")
            return
        if self.travel_survey_controller.running:
            QMessageBox.warning(self, "提示", "行程摸底测试正在进行中")
            return
        if self._gcode_run_active:
            QMessageBox.warning(self, "提示", "请先停止运行 Gcode")
            return
        if self.soft_limit_xy_controller and self.soft_limit_xy_controller.running:
            QMessageBox.warning(self, "提示", "请先停止 XY 软限位撞击")
            return
        axes = self._selected_travel_axes()
        if not axes:
            QMessageBox.warning(self, "提示", "请至少勾选一根轴（X/Y/Z）")
            return
        repeat_count = self._parse_travel_repeat_count()
        if repeat_count is None:
            QMessageBox.warning(self, "提示", "测试次数请输入不小于 1 的整数")
            return
        self.travel_survey_btn.setEnabled(False)
        self.stop_travel_survey_btn.setEnabled(True)
        self.travel_survey_controller.start(
            axes=axes,
            repeat_count=repeat_count,
        )

    def do_stop_travel_survey(self):
        if self.travel_survey_controller:
            self.travel_survey_controller.stop()
        self.travel_survey_btn.setEnabled(True)
        self.stop_travel_survey_btn.setEnabled(False)

    def _selected_travel_axes(self) -> list[str]:
        return [
            axis
            for axis, checkbox in self.travel_axis_checks.items()
            if checkbox.isChecked()
        ]

    def _parse_travel_repeat_count(self) -> int | None:
        text = self.travel_repeat_count_edit.text().strip()
        if not text:
            return 1
        try:
            value = int(text)
        except ValueError:
            return None
        if value < 1:
            return None
        return value

    def _update_travel_survey_tip(self, *_args):
        axes = self._selected_travel_axes()
        if not axes:
            self.travel_tip_label.setText(
                "行程摸底测试：请至少勾选一根轴（X/Y/Z）。"
            )
            return
        repeat_count = self._parse_travel_repeat_count()
        if repeat_count is None:
            self.travel_tip_label.setText(
                "行程摸底测试：测试次数请输入不小于 1 的整数。"
            )
            return
        names = "/".join(axes)
        rules = []
        for axis in axes:
            op, limit = TravelSurveyController.CRITERIA[axis]
            rules.append(
                f"{axis}≥{limit:g}mm" if op == "ge" else f"{axis}>{limit:g}mm"
            )
        self.travel_tip_label.setText(
            f"行程摸底测试：共 {repeat_count} 次。"
            f"每次先回零，{names} 以 F50 分别触发两侧限位并测行程；"
            f"全部次数完成后取平均值判定；要求 {'，'.join(rules)}。"
        )

    def _on_travel_survey_finished(self, result: dict):
        self.travel_survey_btn.setEnabled(True)
        self.stop_travel_survey_btn.setEnabled(False)
        self.travel_survey_finished.emit(result)

    def _selected_limit_axes(self) -> list[str]:
        return [axis for axis, cb in self.limit_axis_checks.items() if cb.isChecked()]

    def _update_limit_trigger_tip(self, *_args) -> None:
        axes = self._selected_limit_axes()
        if not axes:
            self.limit_tip_label.setText("限位触发：请至少勾选一根轴。")
            return
        text = self.limit_repeat_count_edit.text().strip() or "100"
        try:
            repeat = int(text)
        except ValueError:
            self.limit_tip_label.setText("限位触发：每侧次数须为不小于 1 的整数。")
            return
        if repeat < 1:
            self.limit_tip_label.setText("限位触发：每侧次数须为不小于 1 的整数。")
            return
        tol = LimitTriggerRepeatController.TOLERANCE_MM
        self.limit_tip_label.setText(
            f"限位触发：回零后以 F50 触发 {'/'.join(axes)} 两侧限位；"
            f"每侧 {repeat} 次；同侧坐标极差 ≤ {tol:.2f} mm 判定 OK。"
        )

    def do_limit_trigger(self):
        if not self._ensure_connected():
            return
        if not self.limit_trigger_controller:
            QMessageBox.warning(self, "错误", "未连接测试控制器")
            return
        if self.limit_trigger_controller.running:
            QMessageBox.warning(self, "提示", "限位触发测试正在进行中")
            return
        axes = self._selected_limit_axes()
        text = self.limit_repeat_count_edit.text().strip() or "100"
        try:
            repeat = int(text)
        except ValueError:
            repeat = 0
        if not axes or repeat < 1:
            QMessageBox.warning(self, "提示", "请检查轴选择与每侧次数")
            return
        self.limit_trigger_btn.setEnabled(False)
        self.stop_limit_trigger_btn.setEnabled(True)
        self.limit_trigger_controller.start(axes=axes, repeat_count=repeat)

    def do_stop_limit_trigger(self):
        if self.limit_trigger_controller:
            self.limit_trigger_controller.stop()
        self.limit_trigger_btn.setEnabled(True)
        self.stop_limit_trigger_btn.setEnabled(False)

    def _on_limit_trigger_finished(self, result: dict):
        self.limit_trigger_btn.setEnabled(True)
        self.stop_limit_trigger_btn.setEnabled(False)
        self.progress.emit(f"限位触发结果: {result.get('result')}")

    def do_soft_limit_xy_hit(self):
        if not self._ensure_connected():
            return
        if not self.soft_limit_xy_controller:
            QMessageBox.warning(self, "错误", "未连接测试控制器")
            return
        if self.soft_limit_xy_controller.running:
            QMessageBox.warning(self, "提示", "XY 软限位撞击正在进行中")
            return
        if self._gcode_run_active:
            QMessageBox.warning(self, "提示", "请先停止运行 Gcode")
            return
        if self.travel_survey_controller and self.travel_survey_controller.running:
            QMessageBox.warning(self, "提示", "请先停止行程摸底测试")
            return
        self.soft_limit_xy_btn.setEnabled(False)
        self.stop_soft_limit_xy_btn.setEnabled(True)
        self.soft_limit_xy_controller.start()

    def do_stop_soft_limit_xy_hit(self):
        if self.soft_limit_xy_controller:
            self.soft_limit_xy_controller.stop()
        self.soft_limit_xy_btn.setEnabled(True)
        self.stop_soft_limit_xy_btn.setEnabled(False)

    # ===== 业务逻辑 =====
    def reset(self):
        if not self._ensure_connected():
            return
        self.executor.client.send_text("$H")

    def _parse_limit_aging_cycles(self) -> int | None:
        text = self.number_of_cycles_edit.text().strip()
        if not text:
            QMessageBox.warning(self, "提示", "请输入来回次数")
            return None
        try:
            cycles = int(text)
        except ValueError:
            QMessageBox.warning(self, "提示", "来回次数必须是整数")
            return None
        if cycles <= 0:
            QMessageBox.warning(self, "提示", "来回次数必须大于 0")
            return None
        return cycles

    def do_generate_limit_aging_gcode(self, axis: str):
        cycles = self._parse_limit_aging_cycles()
        if cycles is None:
            return

        axis = axis.upper()
        cycle_lines = LIMIT_AGING_CYCLES.get(axis)
        if not cycle_lines:
            QMessageBox.warning(self, "提示", f"config.json 中未配置 limit_aging_cycles.{axis}")
            return

        is_normal_aging = axis == "XYZ"
        default_name = LIMIT_AGING_FILENAMES.get(
            axis,
            "普通老化.txt" if is_normal_aging else f"{axis}轴限位老化.txt",
        )
        dialog_title = (
            "保存普通老化 G-code"
            if is_normal_aging
            else f"保存 {axis} 轴限位老化 G-code"
        )
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            dialog_title,
            str(self._last_limit_aging_dir / default_name),
            "Text Files (*.txt);;All Files (*)",
        )
        if not file_path:
            return

        file_path = Path(file_path)
        if file_path.suffix.lower() != ".txt":
            file_path = file_path.with_suffix(".txt")

        lines: list[str] = []
        if axis == "Z":
            lines.append("G53 G90 G0 X-200")
        for _ in range(cycles):
            lines.extend(cycle_lines)

        output_lines = [line.strip() for line in lines if line.strip()]

        try:
            file_path.write_text("\n".join(output_lines) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "提示", f"写入文件失败：{exc}")
            return

        self._last_limit_aging_dir = file_path.parent
        aging_label = "普通老化" if is_normal_aging else f"{axis} 轴限位老化"
        self.progress.emit(
            f"三模组测试：已生成 {aging_label} G-code，"
            f"来回 {cycles} 次，文件 {file_path}"
        )
        QMessageBox.information(
            self,
            "提示",
            f"已生成：{file_path}\n来回次数：{cycles}",
        )

    def do_generate_emergency_impact_gcode(self):
        cycles = self._parse_limit_aging_cycles()
        if cycles is None:
            return

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "保存急停冲击 G-code",
            str(self._last_limit_aging_dir / self.EMERGENCY_IMPACT_DEFAULT_NAME),
            "Text Files (*.txt);;All Files (*)",
        )
        if not file_path:
            return

        file_path = Path(file_path)
        if file_path.suffix.lower() != ".txt":
            file_path = file_path.with_suffix(".txt")

        lines: list[str] = []
        for _ in range(cycles):
            lines.extend(self.EMERGENCY_IMPACT_CYCLE_LINES)

        output_lines = [line.strip() for line in lines if line.strip()]

        try:
            file_path.write_text("\n".join(output_lines) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "提示", f"写入文件失败：{exc}")
            return

        self._last_limit_aging_dir = file_path.parent
        speed_text = (
            f"X F{self.EMERGENCY_IMPACT_FEED_X} / "
            f"Y F{self.EMERGENCY_IMPACT_FEED_Y} / "
            f"Z F{self.EMERGENCY_IMPACT_FEED_Z}"
        )
        self.progress.emit(
            f"三模组测试：已生成急停冲击 G-code，"
            f"来回 {cycles} 次，速度 {speed_text}，文件 {file_path}"
        )
        QMessageBox.information(
            self,
            "提示",
            f"已生成：{file_path}\n来回次数：{cycles}\n速度：{speed_text}",
        )

    def do_generate_xyz_limit_aging_gcode(self):
        cycles = self._parse_limit_aging_cycles()
        if cycles is None:
            return

        axes = ("X", "Y", "Z")
        missing_axes = [axis for axis in axes if not LIMIT_AGING_CYCLES.get(axis)]
        if missing_axes:
            QMessageBox.warning(
                self,
                "提示",
                f"config.json 中未配置 limit_aging_cycles.{','.join(missing_axes)}",
            )
            return

        default_name = LIMIT_AGING_FILENAMES.get("XYZ轴限位", "XYZ轴限位老化.txt")
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "保存 XYZ 轴限位老化 G-code",
            str(self._last_limit_aging_dir / default_name),
            "Text Files (*.txt);;All Files (*)",
        )
        if not file_path:
            return

        file_path = Path(file_path)
        if file_path.suffix.lower() != ".txt":
            file_path = file_path.with_suffix(".txt")

        cycle_lines: list[str] = []
        for axis in axes:
            cycle_lines.extend(LIMIT_AGING_CYCLES[axis])

        lines: list[str] = []
        for _ in range(cycles):
            lines.extend(cycle_lines)

        output_lines = [line.strip() for line in lines if line.strip()]

        try:
            file_path.write_text("\n".join(output_lines) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "提示", f"写入文件失败：{exc}")
            return

        self._last_limit_aging_dir = file_path.parent
        self.progress.emit(
            f"三模组测试：已生成 XYZ 轴限位老化 G-code，"
            f"来回 {cycles} 次，文件 {file_path}"
        )
        QMessageBox.information(
            self,
            "提示",
            f"已生成：{file_path}\n来回次数：{cycles}",
        )

    def refresh_grating_ports(self):
        self.grating_port_combo.clear()
        for port in QSerialPortInfo.availablePorts():
            self.grating_port_combo.addItem(port.portName())

    def open_grating_port(self):
        port = self.grating_port_combo.currentText()
        if not port:
            QMessageBox.warning(self, "提示", "未找到可用串口")
            return

        try:
            self.grating_device.open(port)
        except Exception as exc:
            QMessageBox.warning(self, "错误", str(exc))
            return

        self.grating_status_label.setText("串口已连接")
        self.grating_log.appendPlainText(f"串口已连接：{port}")

    def close_grating_port(self):
        try:
            self.grating_device.close()
        except Exception as exc:
            QMessageBox.warning(self, "错误", str(exc))
            return

        self.grating_status_label.setText("未连接")
        self.grating_log.appendPlainText("串口已关闭")

    def read_grating_xyz(self):
        try:
            tx, rx, x, y, z = self.grating_device.read_xyz()
            log = f"TX: {grating_bytes_hex(tx)}\nRX: {grating_bytes_hex(rx)}"
            self.update_grating_xyz(x, y, z, log)
        except Exception as exc:
            QMessageBox.warning(self, "错误", str(exc))

    def update_grating_xyz(self, x, y, z, log):
        self.grating_x_label.setText(f"X: {x:.3f}")
        self.grating_y_label.setText(f"Y: {y:.3f}")
        self.grating_z_label.setText(f"Z: {z:.3f}")
        self.grating_log.appendPlainText(log)
        self.grating_log.appendPlainText("")

    def zero_grating_axis(self, axis):
        try:
            tx = self.grating_device.zero_axis(axis)
        except Exception as exc:
            QMessageBox.warning(self, "错误", str(exc))
            return

        self.grating_log.appendPlainText(f"{axis}清零")
        self.grating_log.appendPlainText(f"TX: {grating_bytes_hex(tx)}")
        self.grating_log.appendPlainText("RX: 无返回(设备已执行)")
        self.grating_log.appendPlainText("")

    def zero_all_grating_axes(self):
        for axis in ("X", "Y", "Z"):
            self.zero_grating_axis(axis)

    def do_absolute_move(self):
        if not self._ensure_connected():
            return

        try:
            x = float(self.absolute_x_lineedit.text().strip())
            y = float(self.absolute_y_lineedit.text().strip())
            z = float(self.absolute_z_lineedit.text().strip())
        except ValueError:
            QMessageBox.warning(self, "提示", "请填写有效的XYZ绝对坐标")
            return

        speed = self.speed_combobox.currentText()
        gcode = f"G53 G90 G0 X{x:g} Y{y:g} Z{z:g} F{speed}"
        self.progress.emit(f"绝对坐标移动指令：{gcode}")
        self.executor.client.send_text(gcode)

    def handle_move_pressed(self, axis, direction):
        if not self._ensure_connected():
            return
        self.press_axis = axis
        self.press_direction = direction
        self.is_long_press = False

        # 300ms 判断是否长按
        self.jog_press_timer.start(300)

    def handle_move_released(self):
        if not executor_is_connected(self.executor):
            self.jog_press_timer.stop()
            self.press_axis = None
            self.press_direction = None
            self.is_long_press = False
            return
        # 情况1：短按（定时器还没触发）
        if self.jog_press_timer.isActive():
            self.jog_press_timer.stop()
            self.do_single_step_move(
                self.press_axis,
                self.press_direction
            )

        # 情况2：长按结束
        elif self.is_long_press:
            self.stop_jog_move()
        
        self.press_axis = None
        self.press_direction = None
        self.is_long_press = False

    def _start_long_press_move(self):
        if not self._ensure_connected():
            return
        self.is_long_press = True
        self.start_jog_move(
            self.press_axis,
            self.press_direction
        )
    
    def do_single_step_move(self, axis:str, direction):
        if not self._ensure_connected():
            return
        sign = "" if direction == "+" else "-"
        sign_name = "plus" if direction == "+" else "reduce"


        if step:=getattr(self,f"{axis.lower()}_{sign_name}_lineedit").text():
            try:
                float(step)
            except:
                QMessageBox.critical(self,"警告","填写的值必须是数字")
                return

        else:
            step = self.feed_combobox.currentText().replace("mm", "")
        speed = self.speed_combobox.currentText()

        gcode = f"$J=G21G91{axis}{sign}{step}F{speed}"
        print(gcode)

        print("单步移动：", gcode)
        self.progress.emit(f"单步移动指令：\n{gcode}")
        self.executor.client.send_text(gcode)

    
    def start_jog_move(self, axis, direction):
        if not self._ensure_connected():
            return
        speed = self.speed_combobox.currentText()
        sign = "" if direction == "+" else "-"
        if axis=="X" and direction=="+":
            max_value = abs(machstate.mpos_x)
        elif axis=="X" and direction=="-":
            max_value = abs(-230-machstate.mpos_x)
        elif axis=="Y" and direction=="+":
            max_value = abs(machstate.mpos_y)
        elif axis=="Y" and direction=="-":
            max_value = abs(-200-machstate.mpos_y)
        elif axis=="Z" and direction=="+":
            max_value = abs(machstate.mpos_z)
        elif axis=="Z" and direction=="-":
            max_value = abs(-100-machstate.mpos_z)

        gcode = f"$J=G21 G91 {axis}{sign}{max_value} F{speed}"

        print("连续移动：", gcode)
        self.progress.emit(f"连续移动指令：{gcode}")
        self.executor.client.send_text(gcode)


    def stop_jog_move(self):
        if not self._ensure_connected():
            return
        self.progress.emit("停止连续移动指令：0x85")
        self.executor.client.send_text("0x85")

