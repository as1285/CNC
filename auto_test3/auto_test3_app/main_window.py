import json
import re
import time
from pathlib import Path

from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo

from PySide6.QtWidgets import (QWidget, QTabWidget, QVBoxLayout, QHBoxLayout,
                               QApplication, QTableWidgetItem, QPlainTextEdit, QDialog,
                               QTableWidget, QMessageBox, QHeaderView, QRadioButton,
                               QSplitter, QButtonGroup, QCheckBox, QFileDialog,
                               QMenu, QStackedWidget, QStyledItemDelegate, QStyle,
                               QStyleOptionButton, QStyleOptionViewItem, QSizePolicy,
                               QLabel)
from PySide6.QtCore import QModelIndex, QTimer, Qt, QObject, Signal, QDateTime, QSize, QEvent, QPoint, QRect, QThread
from PySide6.QtGui import QIcon, QPainter, QPixmap, QCursor, QAction, QTransform, QPen, QColor, QFont
from qfluentwidgets import (FluentWidget, PrimaryBorderToggleButton, LineEdit, PrimaryBorderPushButton,
                            InfoTextPushButton, InfoFilledPushButton, RadioButton, ComboBox,Action,
                            InfoLevel, BodyLabel, SegmentedWidget, PlainTextEdit,setTheme,Theme,
                            RoundMenu,InfoBar,InfoBarPosition,ColorDialog,setThemeColor)
from qframelesswindow import StandardTitleBar
    

from .clients import GrpcClient, SerialClient
from .config import ALARM, ERROR, load_config, save_config
from .executor import CommandExecutor, executor_is_connected
from .result_windows import (
    MachineParamsWindow,
    MachineStateWindow,
    SearchResultWindow,
    SubmitResultwindow,
)
from .signals import SignalBridge
from .sn_hwtd import SnHwtdSendWorker
from .state import machstate
from .tool_path import ToolPathViewerWindow
from .widgets_complete_machine import CompleteMachine
from .widgets_modules import (AutoBurnWidget, ElectricTigerPliersWidget,
                              FourthAxisWidget, SpindleCoolingWidget,
                              ZAxisProbeWidget)
from .controllers import CenteringController,DefaultMainControllerParamsWorker
from .widgets_tool_library import DaoLlibraryWidget
from .widgets_xyz import XYZAxisWidget
import resource_rc


class SelectableImageLabel(QLabel):
    """Image label with draggable/resizable selection rectangles for platform and object."""

    SELECTION_PLATFORM = "platform"
    SELECTION_OBJECT = "object"
    SELECTION_STYLES = {
        SELECTION_PLATFORM: {"color": QColor(0, 120, 215), "label": "平台"},
        SELECTION_OBJECT: {"color": QColor(255, 193, 7), "label": "加工物体"},
    }

    HANDLE_SIZE = 8
    MIN_SIZE = 10

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setText(text)
        self.selection_mode = None
        self._selection_rects = {
            self.SELECTION_PLATFORM: QRect(),
            self.SELECTION_OBJECT: QRect(),
        }
        self._drag_mode = None
        self._drag_start_pos = QPoint()
        self._drag_start_rect = QRect()
        self.setMouseTracking(True)

    def set_selection_mode(self, mode: str | None):
        self.selection_mode = mode
        self.setCursor(
            Qt.CursorShape.CrossCursor if mode else Qt.CursorShape.ArrowCursor
        )

    def clear_selections(self):
        for mode in self._selection_rects:
            self._selection_rects[mode] = QRect()
        self._drag_mode = None
        self.update()

    def get_platform_rect(self) -> QRect:
        return self._selection_rects[self.SELECTION_PLATFORM].normalized()

    def get_object_rect(self) -> QRect:
        return self._selection_rects[self.SELECTION_OBJECT].normalized()

    def image_content_rect(self) -> QRect:
        pixmap = self.pixmap()
        if pixmap is None or pixmap.isNull():
            return self.rect()

        size = pixmap.size()
        x = (self.width() - size.width()) // 2
        y = (self.height() - size.height()) // 2
        return QRect(x, y, size.width(), size.height())

    def _active_rect(self) -> QRect:
        if self.selection_mode is None:
            return QRect()
        return self._selection_rects[self.selection_mode].normalized()

    def _set_active_rect(self, rect: QRect):
        if self.selection_mode is not None:
            self._selection_rects[self.selection_mode] = rect.normalized()

    def _draw_selection_label(self, painter: QPainter, rect: QRect, color: QColor, label: str):
        font_metrics = painter.fontMetrics()
        text_height = font_metrics.height()
        text_width = font_metrics.horizontalAdvance(label)
        padding = 4
        label_rect = QRect(
            rect.left(),
            rect.top() - text_height - padding * 2,
            text_width + padding * 2,
            text_height + padding,
        )
        if label_rect.top() < 0:
            label_rect.moveTop(rect.bottom() + padding)

        bg_color = QColor(0, 0, 0, 140)
        painter.fillRect(label_rect, bg_color)
        painter.setPen(color)
        painter.drawText(
            label_rect.adjusted(padding, 0, -padding, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            label,
        )

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        label_font = QFont()
        label_font.setBold(True)
        label_font.setPointSize(10)
        painter.setFont(label_font)

        for mode, rect in self._selection_rects.items():
            rect = rect.normalized()
            if rect.isNull() or rect.width() <= 0 or rect.height() <= 0:
                continue

            style = self.SELECTION_STYLES[mode]
            color = style["color"]
            painter.setPen(QPen(color, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
            painter.setBrush(color)
            for handle in self._handle_rects(rect):
                painter.drawRect(handle)

            self._draw_selection_label(painter, rect, color, style["label"])

    def mousePressEvent(self, event):
        if self.selection_mode is None or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        pos = event.position().toPoint()
        rect = self._active_rect()
        self._drag_start_pos = pos
        self._drag_start_rect = rect
        self._drag_mode = self._hit_test(pos, rect)

        if self._drag_mode is None:
            self._drag_mode = "create"
            self._set_active_rect(QRect(pos, pos))
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self.selection_mode is None:
            super().mouseMoveEvent(event)
            return

        if self._drag_mode is None:
            self._update_hover_cursor(pos)
            return

        rect = QRect(self._drag_start_rect)
        delta = pos - self._drag_start_pos

        if self._drag_mode == "create":
            self._set_active_rect(QRect(self._drag_start_pos, pos))
        elif self._drag_mode == "move":
            rect.translate(delta)
            self._set_active_rect(self._clamp_rect(rect))
        else:
            self._set_active_rect(self._resize_rect(rect, pos, self._drag_mode))
        self.update()

    def mouseReleaseEvent(self, event):
        if self.selection_mode is not None and event.button() == Qt.MouseButton.LeftButton:
            self._set_active_rect(self._active_rect())
            self._drag_mode = None
            self.update()
            return
        super().mouseReleaseEvent(event)

    def _handle_rects(self, rect: QRect):
        size = self.HANDLE_SIZE
        half = size // 2
        points = [
            rect.topLeft(),
            QPoint(rect.center().x(), rect.top()),
            rect.topRight(),
            QPoint(rect.right(), rect.center().y()),
            rect.bottomRight(),
            QPoint(rect.center().x(), rect.bottom()),
            rect.bottomLeft(),
            QPoint(rect.left(), rect.center().y()),
        ]
        return [QRect(p.x() - half, p.y() - half, size, size) for p in points]

    def _hit_test(self, pos: QPoint, rect: QRect):
        if rect.isNull():
            return None

        handle_names = ("nw", "n", "ne", "e", "se", "s", "sw", "w")
        for name, handle in zip(handle_names, self._handle_rects(rect)):
            if handle.contains(pos):
                return name

        if rect.contains(pos):
            return "move"
        return None

    def _update_hover_cursor(self, pos: QPoint):
        mode = self._hit_test(pos, self._active_rect())
        cursors = {
            "nw": Qt.CursorShape.SizeFDiagCursor,
            "se": Qt.CursorShape.SizeFDiagCursor,
            "ne": Qt.CursorShape.SizeBDiagCursor,
            "sw": Qt.CursorShape.SizeBDiagCursor,
            "n": Qt.CursorShape.SizeVerCursor,
            "s": Qt.CursorShape.SizeVerCursor,
            "e": Qt.CursorShape.SizeHorCursor,
            "w": Qt.CursorShape.SizeHorCursor,
            "move": Qt.CursorShape.SizeAllCursor,
        }
        self.setCursor(cursors.get(mode, Qt.CursorShape.CrossCursor))

    def _resize_rect(self, rect: QRect, pos: QPoint, mode: str) -> QRect:
        if "n" in mode:
            rect.setTop(pos.y())
        if "s" in mode:
            rect.setBottom(pos.y())
        if "w" in mode:
            rect.setLeft(pos.x())
        if "e" in mode:
            rect.setRight(pos.x())

        rect = rect.normalized()
        if rect.width() < self.MIN_SIZE:
            rect.setWidth(self.MIN_SIZE)
        if rect.height() < self.MIN_SIZE:
            rect.setHeight(self.MIN_SIZE)
        return self._clamp_rect(rect)

    def _clamp_rect(self, rect: QRect) -> QRect:
        rect = rect.normalized()
        if rect.left() < 0:
            rect.moveLeft(0)
        if rect.top() < 0:
            rect.moveTop(0)
        if rect.right() >= self.width():
            rect.moveRight(self.width() - 1)
        if rect.bottom() >= self.height():
            rect.moveBottom(self.height() - 1)
        return rect


class MainWindow(FluentWidget):
    """
    主窗口：连接方式（gRPC/串口）、各功能 Tab、日志区与 CommandExecutor；
    解析设备上报更新 machstate，并把 executor 分发给子控件。
    """

    MACHINING_PLATFORM_X_LEFT = -220.0
    MACHINING_PLATFORM_X_RIGHT = 40.0
    MACHINING_PLATFORM_Y_TOP = 20.0
    MACHINING_PLATFORM_Y_BOTTOM = -220.0
    MACHINING_PLATFORM_WIDTH_MM = 260.0
    MACHINING_PLATFORM_HEIGHT_MM = 240.0
    MACHINING_LASER_PROBE_X_OFFSET_MM = 100.0
    MACHINING_PLATFORM_LASER_HEIGHT_MM = 193.0
    MACHINING_LASER_SETTLE_MS = 800
    MACHINING_SIZE_SCALE_TABLE = (
        (15.0, 1.16),
        (50.0, 1.4),
        (65.0, 1.6),
        (100.0, 2.2),
    )

    def __init__(self):
        super().__init__()
        self.setWindowTitle("CNC生产用测试软件")
        self.setWindowIcon(QIcon(":logo/image/logo.png"))
        self.resize(1200, 800)
        self.config = load_config()
        self.project_root = Path(__file__).resolve().parent.parent
        self._log_file = None
        self._init_session_log_file()
        self._apply_saved_theme_color()

        # setTheme(Theme.DARK)
        # 线程到 UI 的信号桥
        self.signal = SignalBridge(self)
        self._last_received_text = None
        # 当前连接：GrpcClient 或 SerialClient
        self.client = None
        self.executor = None
        self.gcode_toolpath_window = None
        self.machine_state_window = None
        self.machine_params_window = None
        self.context_console_window = None
        self.sn_entry_window = None
        self._sn_hwtd_worker = None
        self._default_params_worker = None
        self.machining_center_window = None
        self.machining_center_image_label = None
        self._machining_confirm_ctx = None
        self._machining_confirm_timer = QTimer(self)
        self._machining_confirm_timer.setInterval(200)
        self._machining_confirm_timer.timeout.connect(self._poll_machining_confirm_laser)
        self.centering_controller = None
        self._machining_centering_ctx = None
        self._machining_centering_timer = QTimer(self)
        self._machining_centering_timer.setInterval(1000)
        self._machining_centering_timer.timeout.connect(self._poll_machining_centering_start)
        self.error_alarm_infobars = []
        # gRPC 小屏连接自动重连状态：
        # - attempts 记录当前连续重试次数
        # - pending 防止同一次断线重复安排多个重连定时器
        # - manual_disconnect 用来区分“用户手动断开”和“意外断开”
        self.grpc_reconnect_attempts = 0
        self.grpc_max_reconnect_attempts = 3
        self.grpc_reconnect_pending = False
        self.manual_disconnect = False
        # 小屏 gRPC：超过该时长未收到 handle_message 数据则判定断连（秒）
        self.grpc_message_timeout_sec = 300.0
        self.grpc_last_message_time = 0.0
        self.grpc_homing_silence_exempt = False
        self.grpc_message_watchdog = QTimer(self)
        self.grpc_message_watchdog.setInterval(200)
        self.grpc_message_watchdog.timeout.connect(self._check_grpc_message_timeout)
        self.connected = False
        # 解析 <...>T:... 类状态行时的缓冲
        self.t_info_buffer=""
        self.receiving_t_info = False
        self.context_press_axis = None
        self.context_press_direction = None
        self.context_press_feed_combo = None
        self.context_press_speed_combo = None
        self.context_is_long_press = False
        # 串口连接后周期性发 '?' 查询机器状态。
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self._poll_machine_status)
        self.context_jog_press_timer = QTimer(self)
        self.context_jog_press_timer.setSingleShot(True)
        self.context_jog_press_timer.timeout.connect(self._start_context_long_press_move)

        self._build_ui()
        self._bind_signals()
        self._center_on_screen()

    def _init_session_log_file(self):
        logs_dir = self.project_root / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        filename = QDateTime.currentDateTime().toString("yyyy-MM-dd_HH-mm") + ".txt"
        log_path = logs_dir / filename
        self._log_file = open(log_path, "w", encoding="utf-8")

    def _write_session_log(self, text: str, timestamp: float | None = None):
        if self._log_file is None:
            return
        try:
            self._log_file.write(self._format_log_message(text, timestamp) + "\n")
            # self._log_file.flush()
        except OSError:
            pass

    def _close_session_log_file(self):
        if self._log_file is None:
            return
        try:
            self._log_file.flush()
            self._log_file.close()
        except OSError:
            pass
        finally:
            self._log_file = None

    def closeEvent(self, event):
        self._close_session_log_file()
        super().closeEvent(event)

    def _apply_saved_theme_color(self):
        theme_color = self.config.get("theme_color", "").strip()
        if theme_color:
            setThemeColor(QColor(theme_color))

    def _center_on_screen(self):
        """Move the main window to the center of the primary screen."""
        screen = QApplication.primaryScreen()
        if screen is None:
            return

        screen_center = screen.availableGeometry().center()
        window_geometry = self.frameGeometry()
        window_geometry.moveCenter(screen_center)
        self.move(window_geometry.topLeft())

    def _build_ui(self):
        """拼装 Tab、输出区、串口选择与连接按钮等。"""
        layout = QVBoxLayout()
        layout.setContentsMargins(8, self.titleBar.height()+2, 8, 8)
        splitter = QSplitter(Qt.Orientation.Vertical)
        # 用户信息
        user_layout = QHBoxLayout()
        self.user_edit = LineEdit()
        self.user_edit.setPlaceholderText("ip")
        self.pass_edit = LineEdit()
        self.pass_edit.setPlaceholderText("access code")
        self.user_edit.setText(self.config.get("ip", ""))
        self.pass_edit.setText(self.config.get("access_code", ""))
        
        self.connect_btn = PrimaryBorderToggleButton("连接")
        self.connect_btn.setCheckable(True)
        self.connect_btn.setFixedSize(60,28)
        user_layout.addWidget(BodyLabel("User:"))
        user_layout.addWidget(self.user_edit)
        user_layout.addWidget(BodyLabel("Pass:"))
        user_layout.addWidget(self.pass_edit)
        user_layout.addStretch()
        
        self.content_segmented_widget = SegmentedWidget(self)
        self.content_segmented_widget.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Fixed,
        )
        content_stacked_widget = QStackedWidget(self)
        self._content_route_indexes = {}

        def add_content_page(route_key: str, title: str, widget: QWidget):
            index = content_stacked_widget.addWidget(widget)
            self._content_route_indexes[route_key] = index
            self.content_segmented_widget.addItem(route_key, title)

        self.xyz_widget = XYZAxisWidget()
        self.xyz_widget.progress.connect(self.append_result)
        self.xyz_widget.travel_survey_finished.connect(self.on_travel_survey_finished)
        add_content_page("xyz", "三轴模组", self.xyz_widget)

        self.daollibrary_widget = DaoLlibraryWidget()
        self.daollibrary_widget.progress.connect(self.append_result)
        self.daollibrary_widget.probe_finished.connect(self.on_probe_finished)
        self.daollibrary_widget.rfid_rd_finished.connect(self.on_rfid_rd_finished)
        self.daollibrary_widget.rfid_wr_finished.connect(self.on_rfid_wr_finished)
        self.daollibrary_widget.toolchange_finished.connect(self.on_toolchange_finished)
        add_content_page("tool_library", "刀库模组", self.daollibrary_widget)

        self.fourth_axis_widget = FourthAxisWidget()
        add_content_page("fourth_axis", "第四轴", self.fourth_axis_widget)

        self.electric_tigerpliers_widget = ElectricTigerPliersWidget()
        add_content_page("electric_vise", "电动虎钳", self.electric_tigerpliers_widget)

        self.z_axis_probe_widget = ZAxisProbeWidget()
        self.z_axis_probe_widget.progress.connect(self.append_result)
        add_content_page("z_axis_probe", "Z轴探针", self.z_axis_probe_widget)

        self.complete_machine = CompleteMachine()
        self.complete_machine.progress.connect(self.append_result)
        add_content_page("complete_machine", "整机", self.complete_machine)

        self.auto_burn_widget = AutoBurnWidget()
        self.auto_burn_widget.progress.connect(self.append_result)
        add_content_page("auto_burn", "自动烧录", self.auto_burn_widget)

        self.spindle_cooling_widget = SpindleCoolingWidget()
        add_content_page("spindle_cooling", "主轴散热", self.spindle_cooling_widget)
        self.content_segmented_widget.currentItemChanged.connect(
            lambda route_key: self._on_content_page_changed(route_key, content_stacked_widget)
        )
        self.content_segmented_widget.setCurrentItem("xyz")


        # 消息显示
        self.output = PlainTextEdit()
        self.output.setMaximumBlockCount(2000)
        self.output.setReadOnly(True)
        self._setup_plaintext_context_menu(self.output, export_enabled=True)

        self.result_message_output = PlainTextEdit()
        self.result_message_output.setMinimumHeight(120)
        self.result_message_output.setMaximumBlockCount(2000)
        self.result_message_output.setReadOnly(True)
        self._setup_plaintext_context_menu(self.result_message_output, export_enabled=True)

        self.input_edit = LineEdit()
        self.input_edit.setPlaceholderText("输入指令")
        self.send_btn = PrimaryBorderPushButton("发送")
        self.send_btn.setFixedSize(60,28)
        self.unlock_btn = InfoFilledPushButton("解锁")
        self.unlock_btn.setLevel(InfoLevel.SUCCESS)

        self.return_zero_btn = InfoFilledPushButton("回零")
        self.return_zero_btn.setLevel(InfoLevel.INFOAMTION)
        self.return_zero_btn.setFixedSize(60,28)
        self.emergency_stop_btn = InfoFilledPushButton("急停")
        self.emergency_stop_btn.setLevel(InfoLevel.ERROR)
        self.emergency_stop_btn.setFixedSize(60,28)

        self.unlock_btn.setFixedSize(120,28)
        user_layout.addWidget(self.input_edit)
        user_layout.addWidget(self.send_btn)
        user_layout.addWidget(self.return_zero_btn)
        user_layout.addWidget(self.unlock_btn)
        user_layout.addWidget(self.emergency_stop_btn)
        layout.addLayout(user_layout)

        layout_h = QHBoxLayout()
        self.reflash_port_btn = PrimaryBorderPushButton("刷新串口")
        self.port_combobox = ComboBox()
        baud_label = BodyLabel("波特率")
        self.baud_rate_combobox = ComboBox()
        common_raud_rates = (
            1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200,
            230400, 460800, 921600, 1000000, 1500000, 2000000,
        )
        self.baud_rate_combobox.addItems([str(i) for i in common_raud_rates])
        self.baud_rate_combobox.setCurrentText("115200")
        self.grpc_link_radio = RadioButton("小屏连接")
        self.serial_link_radio = RadioButton("串口连接")
        self.serial_link_radio.setChecked(True)
        link_group = QButtonGroup()
        link_group.addButton(self.grpc_link_radio)
        link_group.addButton(self.serial_link_radio)
        layout_h.addWidget(self.reflash_port_btn)
        layout_h.addWidget(self.port_combobox)
        layout_h.addWidget(baud_label)
        layout_h.addWidget(self.baud_rate_combobox)
        layout_h.addStretch()
        layout_h.addWidget(BodyLabel("选择连接方式："))
        layout_h.addWidget(self.grpc_link_radio)
        layout_h.addWidget(self.serial_link_radio)
        layout_h.addWidget(self.connect_btn)
        self.poll_status_btn = PrimaryBorderToggleButton("轮询关闭")
        self.poll_status_btn.setFixedSize(100,28)
        self.poll_status_btn.setCheckable(True)
        self.poll_status_btn.setChecked(True)
        layout_h.addWidget(self.poll_status_btn)
        self.auto_unlock_btn = PrimaryBorderToggleButton("自动解锁开")
        self.auto_unlock_btn.setFixedSize(100,28)
        self.auto_unlock_btn.setCheckable(True)
        self.auto_unlock_btn.setChecked(False)
        layout_h.addWidget(self.auto_unlock_btn)
        layout.addLayout(layout_h)
        self.reflash_port_btn.clicked.connect(self.refresh_ports)

        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(self.content_segmented_widget)
        content_layout.addWidget(content_stacked_widget, 1)
        splitter.addWidget(content_widget)

        splitter2 = QSplitter(Qt.Orientation.Horizontal)
        splitter2.addWidget(self.output)
        splitter2.addWidget(self.result_message_output)


        splitter.addWidget(splitter2)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter,1)


        self.setLayout(layout)

    def _on_content_page_changed(self, route_key: str, content_stacked_widget: QStackedWidget):
        content_stacked_widget.setCurrentIndex(self._content_route_indexes[route_key])
        if route_key == "fourth_axis" and machstate.fourth_axis == 0:
            QMessageBox.warning(self, "提示", "第四轴未被检测到，请先烧录第四轴")

    def _setup_plaintext_context_menu(self, text_edit: PlainTextEdit, export_enabled: bool = False):
        text_edit.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        text_edit.customContextMenuRequested.connect(
            lambda pos, editor=text_edit, can_export=export_enabled: (
                self._show_plaintext_context_menu(editor, pos, can_export)
            )
        )

    def _show_plaintext_context_menu(self, text_edit: PlainTextEdit, pos, export_enabled: bool):
        menu = RoundMenu(parent=text_edit)
        clear_action = Action("清空", text_edit)
        clear_action.triggered.connect(text_edit.clear)
        menu.addAction(clear_action)
        if export_enabled:
            export_action = Action("导出日志", text_edit)
            export_action.triggered.connect(lambda: self._export_plaintext_log(text_edit))
            menu.addAction(export_action)
        menu.exec(text_edit.mapToGlobal(pos))

    def _export_plaintext_log(self, text_edit: PlainTextEdit):
        content = text_edit.toPlainText()
        if not content:
            QMessageBox.information(self, "提示", "当前日志为空")
            return

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "导出日志",
            "log.txt",
            "Text Files (*.txt);;All Files (*)",
        )
        if not file_path:
            return

        try:
            with open(file_path, "w", encoding="utf-8") as file:
                file.write(content)
        except Exception as exc:
            QMessageBox.warning(self, "提示", f"导出日志失败：{exc}")
            return

        QMessageBox.information(self, "提示", f"日志已导出：{file_path}")
    
    def refresh_ports(self):
        ports = QSerialPortInfo.availablePorts()
        names = [p.portName() for p in ports]
        if names:
            self.port_combobox.clear()
            self.port_combobox.addItems(names)
            self.port_combobox.setCurrentText(names[0])
        
    def _bind_signals(self):
        self.connect_btn.clicked.connect(self.toggle_connection)
        self.send_btn.clicked.connect(self.send_message)
        self.input_edit.returnPressed.connect(self.send_message)
        self.signal.message_received.connect(
            self.handle_message,
            Qt.ConnectionType.QueuedConnection,
        )
        self.signal.divide_image_received.connect(self.update_machining_center_image)
        self.signal.command_sent.connect(self.append_sent_command)
        self.signal.status.connect(self.handle_connection_status)
        self.unlock_btn.clicked.connect(self.do_unlock)
        self.emergency_stop_btn.clicked.connect(self.do_emergency_stop)
        self.poll_status_btn.toggled.connect(self.do_toggle_status_polling)
        self.auto_unlock_btn.toggled.connect(self.do_toggle_auto_unlock)
        self.return_zero_btn.clicked.connect(self.do_return_zero)

    def do_emergency_stop(self):
        if not self.client or not executor_is_connected(self.executor):
            self.append_result("未连接")
            return
        self.executor.client.send_text("0x18")
        self.executor.clear()

    def do_return_zero(self):
        if not self.client or not executor_is_connected(self.executor):
            self.append_result("未连接")
            return
        self.executor.client.send_text("$H")

    def toggle_connection(self):
        if not self.connected:
            self.connect_server()
        else:
            self.disconnect_server()
    
    def _poll_machine_status(self):
        if not self.connected or self.client is None:
            return

        if not self.serial_link_radio.isChecked():
            return

        self.client.send_text("?")
            
    def _set_child_controllers(self, executor):
        """统一给各功能页注入/清空 executor，连接、断开、重连都复用这里。"""
        self.xyz_widget.set_controller(executor)
        self.daollibrary_widget.set_controller(executor)
        self.fourth_axis_widget.set_controller(executor)
        self.z_axis_probe_widget.set_controller(executor)
        self.complete_machine.set_controller(executor)
        self.electric_tigerpliers_widget.set_controller(executor)
        self.spindle_cooling_widget.set_controller(executor)
        if executor is None:
            self.centering_controller = None
            return
        if self.centering_controller is None:
            self.centering_controller = CenteringController(executor)
            self.centering_controller.progress.connect(self.append_result)
        else:
            self.centering_controller.executor = executor

    def connect_server(self, reset_reconnect: bool = True):
        """建立连接；自动重连时 reset_reconnect=False，保留已经重试的次数。"""
        if reset_reconnect:
            self.grpc_reconnect_attempts = 0
            self.grpc_reconnect_pending = False
        self.manual_disconnect = False

        if self.grpc_link_radio.isChecked():
            ip = self.user_edit.text()
            password = self.pass_edit.text()

            if not ip or not password:
                self.append_result("请输入用户名和密码")
                return
            save_config({"ip": ip, "access_code": password})
            self.client = GrpcClient(ip, password, self.signal)
        else:
            port = self.port_combobox.currentText()
            baud_rate = self.baud_rate_combobox.currentText()
            self.client = SerialClient(port,int(baud_rate),self.signal)
            if self.poll_status_btn.isChecked():
                self.status_timer.start(100)
            QTimer.singleShot(200,lambda:self.client.send_text("$H"))
            

        self.executor = CommandExecutor(self.client)
        self.executor.set_unlock_btn(self.unlock_btn)
        self.executor.auto_unlock_enabled = self.auto_unlock_btn.isChecked()
        try:
            self.client.start()
            self.connect_btn.setText("断开")
            self._set_child_controllers(self.executor)
            
        except Exception as e:
            QMessageBox.critical(self,"错误,请检查是否连接",str(e))
            self.connect_btn.setChecked(False)

    def _is_homing_command(self, cmd: str) -> bool:
        return bool(re.match(r"^\$H[XYZA]?$", str(cmd).strip(), re.I))

    def _mark_grpc_homing_started(self):
        if not self.grpc_link_radio.isChecked():
            return
        self.grpc_homing_silence_exempt = True
        self.grpc_last_message_time = time.time()

    def _is_grpc_homing_silence_exempt(self) -> bool:
        if self.grpc_homing_silence_exempt:
            return True
        if self.executor and self.executor.state == CommandExecutor.State.HOMING:
            return True
        return False

    def _start_grpc_message_watchdog(self):
        if not self.grpc_link_radio.isChecked():
            return
        self.grpc_last_message_time = time.time()
        self.grpc_homing_silence_exempt = False
        self.grpc_message_watchdog.start()

    def _stop_grpc_message_watchdog(self):
        self.grpc_message_watchdog.stop()
        self.grpc_homing_silence_exempt = False

    def _check_grpc_message_timeout(self):
        """小屏已连接时，若 handle_message 超过 1 秒无数据则判定意外断开（回零期间除外）。"""
        if (
            not self.connected
            or not self.grpc_link_radio.isChecked()
            or self.manual_disconnect
            or self.grpc_reconnect_pending
        ):
            return

        if self._is_grpc_homing_silence_exempt():
            self.grpc_last_message_time = time.time()
            return

        if time.time() - self.grpc_last_message_time > self.grpc_message_timeout_sec:
            self.append_result("小屏连接超过3秒未收到数据，判定为意外断开")
            self._schedule_grpc_reconnect()

    def handle_connection_status(self, text: str):
        """处理客户端状态消息，并在 gRPC 小屏意外断连时触发自动重连。"""
        self.append_result(text)

        if text == "已连接":
            self.connected = True
            self._last_received_text = None

            # 刚连上先不马上清零重试次数，避免“连上立刻断”造成无限重试。
            # 稳定 10 秒后再认为连接恢复正常。
            self.grpc_reconnect_pending = False
            if self.grpc_link_radio.isChecked():
                self._start_grpc_message_watchdog()
            QTimer.singleShot(10000, self._reset_grpc_reconnect_attempts_if_connected)
            return

        # 只对小屏 gRPC 连接做自动重连；用户主动断开时不要重连。
        if not self.grpc_link_radio.isChecked() or self.manual_disconnect:
            return

        is_disconnect_status = (
            text == "连接关闭"
            or text.startswith("连接错误:")
            or text.startswith("运行错误:")
        )
        if is_disconnect_status:
            was_connected = self.connected
            self.connected = False
            self._stop_grpc_message_watchdog()
            if was_connected:
                self._schedule_grpc_reconnect()

    def _schedule_grpc_reconnect(self):
        """安排下一次 gRPC 自动重连，最多重试 self.grpc_max_reconnect_attempts 次。"""
        if self.grpc_reconnect_pending:
            return

        if self.grpc_reconnect_attempts >= self.grpc_max_reconnect_attempts:
            self.append_result("小屏连接已断开，自动重连达到3次上限")
            self._clear_connection_state(stop_client=False)
            return

        self.grpc_reconnect_attempts += 1
        self.grpc_reconnect_pending = True
        # 第 1/2/3 次分别延迟 1/2/3 秒，给小屏服务一点恢复时间。
        delay_ms = self.grpc_reconnect_attempts * 1000
        self.append_result(
            f"小屏连接意外断开，{delay_ms // 1000}秒后自动重连 "
            f"({self.grpc_reconnect_attempts}/{self.grpc_max_reconnect_attempts})"
        )
        self._clear_connection_state(stop_client=True)
        QTimer.singleShot(delay_ms, self._retry_grpc_connection)

    def _retry_grpc_connection(self):
        """定时器触发后真正执行重连；如果期间用户手动断开，就取消。"""
        self.grpc_reconnect_pending = False
        if self.manual_disconnect or not self.grpc_link_radio.isChecked():
            return
        self.connect_server(reset_reconnect=False)

    def _reset_grpc_reconnect_attempts_if_connected(self):
        """连接稳定一段时间后清零重试次数，后续再断线仍可重新重试 3 次。"""
        if (
            self.connected
            and self.grpc_link_radio.isChecked()
            and not self.grpc_reconnect_pending
        ):
            self.grpc_reconnect_attempts = 0

    def _clear_connection_state(self, stop_client: bool):
        """清理主窗口连接状态；stop_client=True 时也会主动停止底层 client。"""
        self._stop_grpc_message_watchdog()
        if stop_client and self.client:
            try:
                self.client.stop()
            except Exception:
                pass
        self.client = None
        self.executor = None
        self.status_timer.stop()
        self._set_child_controllers(None)
        self.connected = False
        self.connect_btn.setText("连接")

    def do_toggle_status_polling(self, checked: bool):
        self.poll_status_btn.setText("轮询关闭" if checked else "轮询开启")
        if not checked:
            self.status_timer.stop()
            return
        if self.connected and self.serial_link_radio.isChecked() and self.client is not None:
            self.status_timer.start(100)

    def do_toggle_auto_unlock(self, checked: bool):
        self.auto_unlock_btn.setText("自动解锁关" if checked else "自动解锁开")
        if self.executor is not None:
            self.executor.auto_unlock_enabled = checked
        if checked:
            self.executor.client.send_text("$X")
            self.clear_error_alarm_infobars()
            
    def disconnect_server(self):
        # 标记为用户主动断开，避免客户端发出“连接关闭”状态时触发自动重连。
        self.manual_disconnect = True
        self.grpc_reconnect_pending = False
        self._clear_connection_state(stop_client=True)

        self.append_result("已断开连接")
    
    def send_message(self):
        if not self.client:
            self.append_result("未连接")
            return

        text = self.input_edit.text().strip()
        if not text:
            return

        self.executor.client.send_text(text)
        self.input_edit.clear()
    
    def do_unlock(self):
        if not self.client or not executor_is_connected(self.executor):
            self.append_result("未连接")
            return
        self.executor.client.send_text("$X")

    def handle_message(self, text: str, timestamp: float):
        self.parse_machine_info(text)
        if self.connected and self.grpc_link_radio.isChecked():
            self.grpc_last_message_time = timestamp
            t_lower = text.lower()
            if "ready" in t_lower or "alarm" in t_lower:
                self.grpc_homing_silence_exempt = False
            elif "homing" in t_lower:
                self.grpc_homing_silence_exempt = True

        self.append_text(text, timestamp)
        self._try_show_hwtd_ack(text)

        self.parse_probe_result(text)
        self.parse_rd_rfid_result(text)
        self.parse_version_result(text)
        self.parse_machine_params(text)

        if "$210=" in text or "$228=" in text:
            print(6019,text)
            self.receiving_t_info = True
        
        if self.receiving_t_info:
            self.t_info_buffer += text
            self.parse_t_info()

    def _try_show_hwtd_ack(self, text: str):
        if "HWTDACK" not in text:
            return
        hwtd_ack_dict = {"00":"成功","01":"CRC 校验失败","02":"帧格式错误","03":"魔数/版本错误","04":"EEPROM 写入失败","05":"参数非法","06":"设备忙/保护状态"}
        for match in re.finditer(r"\[HWTDAck:([^\]]+)\]", text, re.IGNORECASE):
            ack = match.group(1).strip().encode("utf-8").hex()
            content = hwtd_ack_dict[ack[-2:]]
            QMessageBox.information(None, "HWTD 应答", f"{ack},{content}")
        
    def parse_t_info(self):
        buffer = self.t_info_buffer

        # ==========================================
        # 横向刀库
        # ==========================================
        if machstate.knife_magazine_orientation == 0:

            start = 228
            end = 245

        # ==========================================
        # 纵向刀库
        # ==========================================
        else:

            start = 210
            end = 227

        # ==========================================
        # 判断数据是否收完整
        # ==========================================
        if f"${end}=" not in buffer:
            return

        values = {}

        # ==========================================
        # 提取所有参数
        # ==========================================
        for i in range(start, end + 1):

            m = re.search(rf"\${i}=(-?\d+(?:\.\d+)?)", buffer)

            if m:
                values[i] = m.group(1).strip()
            else:
                return

        # ==========================================
        # 回调
        # ==========================================
        self.daollibrary_widget.callback_t_info(

            values[start + 0],
            values[start + 1],
            values[start + 2],

            values[start + 3],
            values[start + 4],
            values[start + 5],

            values[start + 6],
            values[start + 7],
            values[start + 8],

            values[start + 9],
            values[start + 10],
            values[start + 11],

            values[start + 12],
            values[start + 13],
            values[start + 14],

            values[start + 15],
            values[start + 16],
            values[start + 17],
        )

        # ==========================================
        # 清空缓存
        # ==========================================
        self.receiving_t_info = False
        self.t_info_buffer = ""

    def parse_machine_info(self,text:str):
        if "MPos" in text:
            parts = text.strip("<>").split("|")
            if ":" in (status:=parts[0]):
                self._show_error_or_alarm_info(status)
                status_name, _, status_value = status.partition(":")
                machstate.idle_status = status_name
                if status_value.isdigit():
                    code = int(status_value)
                    if status_name.lower() == "alarm":
                        machstate.alarm_code = code
                    else:
                        machstate.alarm_code = 0
                else:
                    machstate.alarm_code = 0
            else:
                machstate.idle_status = status
                machstate.alarm_code = 0
            data = {}
            for part in parts:
                if ":" in part:
                    key, value = part.split(":", 1)
                    data[key] = value
            
                    # MPos：机械坐标
            machstate.mpos_x, machstate.mpos_y, machstate.mpos_z, machstate.mpos_a = map(
                float, data["MPos"].split(",")
            )
            # WPos：工件坐标
            machstate.wpos_x, machstate.wpos_y, machstate.wpos_z, machstate.wpos_a = map(
                float, data["WPos"].split(",")
            )
            # try:
            # T：当前刀号
            if "T" in data:
                machstate.current_knife_number = int(data.get("T",0))

            # F：进给速度
            if "F" in data:
                machstate.current_speed = float(data.get("F",0))
            if "S" in data:
                machstate.spindle_speed = float(data.get("S",0))
            if "M" in data:
                machstate.spindle_status = int(data.get("M",0))
            if "G" in data:
                machstate.current_workpiece_coordinates = int(data.get("G",0))
            if "ST" in data:
                machstate.spindle_temperature = float(data.get("ST",0))

            if "LD" in data:
                machstate.laser_ranging_value = float(data.get("LD",0))
            if "Ln" in data:
                machstate.current_run_line = int(data.get("Ln",0))
            if "MS" in data:
                ms = data.get("MS") or ""
                # 固件版本不同时 MS 位宽可能偏短，缺位按 0 处理，避免 IndexError
                def _ms_bit(index: int, default: int = 0) -> int:
                    if index < len(ms) and ms[index].isdigit():
                        return int(ms[index])
                    return default

                machstate.left_water_status = _ms_bit(0)
                machstate.right_water_status = _ms_bit(1)
                machstate.run_gcode_status = _ms_bit(2)
                machstate.laser_ranging_status = _ms_bit(3)
                machstate.protect_door = _ms_bit(4)
                machstate.light_lamp = _ms_bit(5)
                machstate.air_filtration = _ms_bit(6)
                machstate.if_home_status = _ms_bit(7)
                machstate.spindle_fan_status = _ms_bit(8)
                machstate.suction_cup_status = _ms_bit(9)
                machstate.knife_magazine_orientation = _ms_bit(10)
                machstate.brush_status = _ms_bit(11)
                machstate.handwheel = _ms_bit(12)
                machstate.sub_controller = _ms_bit(13)
                machstate.fourth_axis = _ms_bit(14)
                machstate.electric_vise = _ms_bit(15)
                machstate.spindle_end_plate = _ms_bit(16)
                machstate.rfid_communication = _ms_bit(17)
                machstate.laser_device = _ms_bit(18)
                machstate.knife_magazine = _ms_bit(19)
                machstate.front_screw_motor_switch = _ms_bit(20)
                machstate.left_screw_motor_switch = _ms_bit(21)
                machstate.right_screw_motor_switch = _ms_bit(22)
                machstate.front_screw_motor_status = _ms_bit(23)
                machstate.left_screw_motor_status = _ms_bit(24)
                machstate.right_screw_motor_status = _ms_bit(25)
                machstate.communication_reset_status = _ms_bit(26)
                machstate.knife_magazine_servo_status = _ms_bit(27)
                machstate.drawbar_spindle_status = _ms_bit(28)
                machstate.probe_lift_status = _ms_bit(29)
                machstate.cooling_spray_status = _ms_bit(30)
                machstate.slag_blow_nozzle_status = _ms_bit(31)
                machstate.safety_mode = _ms_bit(32)
                machstate.slag_discharge_door_sensor = _ms_bit(33)
                machstate.slag_discharge_pipe_sensor = _ms_bit(34)
                machstate.external_eeprom_exists = _ms_bit(35)
                machstate.engraving_laser_exists = _ms_bit(36)
                machstate.vise_clamp_status = _ms_bit(37)
                machstate.vise_motor_alarm = _ms_bit(38)
                machstate.inverter_communication_status = _ms_bit(39)

    def parse_machine_params(self, text: str):
        matches = re.findall(r"\$(\d+)=([^\s\r\n\'$]+)", text)
        if not matches:
            return
        values = {
            int(param): value.strip()
            for param, value in matches
        }
        if self.machine_params_window is not None:
            self.machine_params_window.update_params(values)
        soft = getattr(self.xyz_widget, "soft_limit_xy_controller", None)
        if soft is not None and soft.running:
            soft.on_machine_params(values)

    def parse_version_result(self, text:str):
        """
        固件返回格式：
        [version:1.0.1]
        仅在用户主动点击「读取固件版本」后处理，避免 $X 解锁时反复刷日志。
        """

        if "version:" not in text.lower():
            return

        waiting = (
            hasattr(self, "complete_machine")
            and getattr(self.complete_machine, "waiting_version", False)
        )
        if not waiting:
            return

        try:
            raw = text.strip()

            raw = raw.strip("[]")
            versions = {}
            for item in raw.split(","):
                if ":" not in item:
                    continue
                key, value = item.split(":", 1)
                versions[key.strip().lower()] = value.strip()

            main_version = versions.get("main-version", versions.get("version", ""))
            magazine_tool_version = versions.get("magazine_tool-version", "")
            vice_version = versions.get("vice-version", "")
            spindle_end_version = versions.get("spindle_end-version", "")
            extended_axis_version = versions.get("extended-axis-version", "")
            vise_version = versions.get("extended-vise-version", "")
            handwheel_version = versions.get("handwheel-version", "")

            self.append_result(f"读取到固件版本：{raw}")

            self.complete_machine.on_version_result(
                main_version,
                magazine_tool_version,
                vice_version,
                spindle_end_version,
                extended_axis_version,
                vise_version,
                handwheel_version,
            )

        except Exception as e:
            print("解析版本失败：", e)

    def parse_probe_result(self, text): 
        if "[PROBE:" not in text:
            return
        try:
            raw = text.split("[PROBE:")[1].split("]")[0]
            self.append_result(text)

            # 分成两部分
            part1, part2 = raw.split(":")

            values = part1.split(",")
            z = float(values[2])   # 👈 关键：Z值
            x,y,z,a = map(float,values)

            print(f"[PROBE Z] {z}")

            # 👇 通知分中控制器（加工中心自动分中 / 整机页手动分中）
            if self.centering_controller is not None:
                self.centering_controller.on_probe(x, y, z)
            if hasattr(self, "complete_machine"):
                self.complete_machine.centering_controller.on_probe(x, y, z)
            self.daollibrary_widget.probe_controller.on_probe_result(z)

        except Exception as e:
            print("解析PROBE失败:", e)
    
    def parse_rd_rfid_result(self,text):
        if "toolData" not in text:
            return
        try:
            self.append_result(text)
            ok,tool_data = self._parse_toolData(text)
            self.daollibrary_widget.rfid_controller.on_rfid_result(ok, tool_data)
            if self.daollibrary_widget.rfid_wr_controller is not None:
                self.daollibrary_widget.rfid_wr_controller.on_rfid_result(ok, tool_data)
            self.daollibrary_widget.tool_change_controller.on_rfid_result(tool_data)

        except Exception as e:
            print("解析RFID失败", e)
        
    def _parse_toolData(self,text:str):
        tool_data = None
        try:
            data = json.loads(text.strip("'").replace("'",'"'))
            tool_data = data.get("toolData")
            print(3179,tool_data)
            if not isinstance(tool_data, list):
                return False, tool_data
            for item in tool_data:
                # 每一个item都不能是空
                if item == [None]:
                    return False, tool_data
            return True, tool_data

        except Exception as e:
            print("解析RFID数据失败:", e)
            return False, tool_data

    def _format_log_message(self, text: str, timestamp: float | None = None) -> str:
        if timestamp is None:
            dt = QDateTime.currentDateTime()
        else:
            dt = QDateTime.fromMSecsSinceEpoch(int(timestamp * 1000))
        return f"[{dt.toString('yyyy-MM-dd HH:mm:ss.zzz')}] {text}"

    def append_result(self, text):
        self.result_message_output.appendPlainText(self._format_log_message(str(text)))

    def append_sent_command(self, text: str, timestamp: float):
        text = str(text).strip()
        if not text or text == "?":
            return
        if self.connected and self.grpc_link_radio.isChecked() and self._is_homing_command(text):
            self._mark_grpc_homing_started()
        message = f"[SEND] PC: {text}"
        self._write_session_log(message, timestamp)
        self.output.appendPlainText(self._format_log_message(message, timestamp))

    def append_text(self, text: str, timestamp: float):
        text = str(text)
        if not text:
            return

        # 小屏 gRPC 会高频推送相同状态，去重避免刷屏；串口保留每条回包便于排查。
        if (
            self.grpc_link_radio.isChecked()
            and text == self._last_received_text
        ):
            return
        self._last_received_text = text
        # self._show_error_or_alarm_info(text)
        self._write_session_log(text, timestamp)
        self.output.appendPlainText(self._format_log_message(text, timestamp))
        
    def _show_error_or_alarm_info(self, text: str):
        match = re.search(r"\b(error|alarm)\s*:\s*(\d+)", text, re.IGNORECASE)
        if not match:
            return

        kind = match.group(1).lower()
        code = int(match.group(2))
        if kind == "error":
            content = ERROR.get(code, "未知错误")
            if self.auto_unlock_btn.isChecked():
                self.createErrorInfoBar(f"error:{code} {content}",3000)
            else:
                self.createErrorInfoBar(f"error:{code} {content}",-1)
        else:
            content = ALARM.get(code, "未知报警")
            if self.auto_unlock_btn.isChecked():
                self.createAlarmInfoBar(f"alarm:{code} {content}",3000)
            else:
                self.createAlarmInfoBar(f"alarm:{code} {content}",-1)


    def on_probe_finished(self, result):
        self.append_result("===== 对刀测试完成 =====")
        self.append_result(f"最大值: {result['max']}")
        self.append_result(f"最小值: {result['min']}")
        self.append_result(f"重复误差: {result['repeat_error']:.4f} mm")
        self.append_result(f"结果: {result['result']}")
        self.append_result(f"稳定性: {result['stability']}")
    
    def on_rfid_rd_finished(self,result):
        self.append_result("======读取rfid 10次完成=====")
        tool_numbers = result.get("tool_numbers") or []
        if tool_numbers:
            self.append_result(
                "tool_numbers:" + ",".join(f"T{n}" for n in tool_numbers)
            )
        self.append_result(f"total:{result['total']}")
        self.append_result(f"success_count:{result['success']}")
        self.append_result(f"result:{result['result']}")

    def on_rfid_wr_finished(self, result):
        self.append_result("======RFID 读写测试完成=====")
        tool_numbers = result.get("tool_numbers") or []
        if tool_numbers:
            self.append_result(
                "tool_numbers:" + ",".join(f"T{n}" for n in tool_numbers)
            )
        self.append_result(f"write_count:{result['write_count']}")
        if "round_total" in result:
            self.append_result(f"round_total:{result['round_total']}")
            self.append_result(f"round_success:{result['round_success']}")
        self.append_result(f"read_total:{result['read_total']}")
        self.append_result(f"read_success:{result['read_success']}")
        tool_stats = result.get("tool_stats") or {}
        if tool_stats:
            self.append_result(
                "tool_stats:"
                + ",".join(f"{name}={score}" for name, score in tool_stats.items())
            )
        tool_total = int(result.get("tool_check_total") or 0)
        tool_ok = int(result.get("tool_check_success") or 0)
        tool_fail = int(result.get("tool_check_fail") or max(tool_total - tool_ok, 0))
        success_rate = result.get("success_rate")
        failure_rate = result.get("failure_rate")
        if success_rate is None:
            denom = max(tool_total, 1)
            success_rate = tool_ok / denom * 100.0
            failure_rate = tool_fail / denom * 100.0
        self.append_result(
            f"success_rate:{success_rate:.1f}% ({tool_ok}/{tool_total})"
        )
        self.append_result(
            f"failure_rate:{failure_rate:.1f}% ({tool_fail}/{tool_total})"
        )
        self.append_result(f"result:{result['result']}")
    
    def on_toolchange_finished(self,result):
        self.append_result("刀号："+result["tool_no"])
        self.append_result("总轮数："+result["total_count"])
        self.append_result("成功轮数："+result["pass_count"])
        self.append_result("失败轮数："+result["fail_count"])
        self.append_result("结果："+result["result"])

    def on_travel_survey_finished(self, result):
        self.append_result("======行程摸底测试完成=====")
        axes = result.get("axes") or list((result.get("travels") or {}).keys())
        if axes:
            self.append_result("axes:" + ",".join(axes))
        repeat_total = result.get("repeat_total")
        repeat_done = result.get("repeat_done")
        if repeat_total is not None:
            self.append_result(f"repeat:{repeat_done}/{repeat_total}")
        samples = result.get("samples") or {}
        travels = result.get("travels") or {}
        limits = result.get("limits") or {}
        axis_ok = result.get("axis_ok") or {}
        criteria = result.get("criteria") or {}
        for axis in axes:
            axis_samples = samples.get(axis) or []
            if axis_samples:
                self.append_result(
                    f"{axis}_samples:"
                    + ",".join(f"{float(v):.4f}" for v in axis_samples)
                )
            travel = travels.get(axis)
            sides = limits.get(axis) or {}
            need = criteria.get(axis, "")
            status = "OK" if axis_ok.get(axis) else "NG"
            travel_text = "—" if travel is None else f"{float(travel):.4f}"
            self.append_result(
                f"{axis}: avg={travel_text} mm "
                f"(last pos={sides.get('pos')}, neg={sides.get('neg')}) "
                f"要求{need} -> {status}"
            )
        if result.get("detail"):
            self.append_result(f"detail:{result['detail']}")
        self.append_result(f"result:{result.get('result')}")

    def contextMenuEvent(self, event):
        menu = RoundMenu(title=None,parent=self)
        console_ac = Action("控制台", self)
        action_ac = Action("加工中心", self)
        sn_entry_ac = Action("sn录入小屏", self)
        write_result_ac = Action("填写测试结果",self)
        check_result_ac = Action("查看测试结果",self)
        machine_state_ac = Action("查看机器状态",self)
        machine_params_ac = Action("查看/修改 主控机器参数",self)
        restore_default_params_ac = Action("恢复主控默认参数", self)
        gcode_toolpath_ac = Action("查看/播放 gcode刀路",self)
        change_theme_color_ac = Action("更改主题色", self)
        clear_infobar_ac = Action("清空错误弹窗和报警弹窗", self)

        console_ac.triggered.connect(self.do_show_context_console)
        action_ac.triggered.connect(self.do_show_machining_center)
        sn_entry_ac.triggered.connect(self.do_show_sn_entry_window)
        write_result_ac.triggered.connect(self.do_write_result)
        check_result_ac.triggered.connect(self.do_check_result)
        machine_state_ac.triggered.connect(self.do_show_machine_state)
        machine_params_ac.triggered.connect(self.do_show_machine_params)
        restore_default_params_ac.triggered.connect(self.do_restore_default_main_controller_params)
        gcode_toolpath_ac.triggered.connect(self.do_show_gcode_toolpath)
        change_theme_color_ac.triggered.connect(self.do_change_theme_color)
        clear_infobar_ac.triggered.connect(self.clear_error_alarm_infobars)
        menu.addAction(console_ac)
        menu.addAction(action_ac)
        menu.addSeparator()
        menu.addAction(sn_entry_ac)
        menu.addSeparator()
        menu.addAction(write_result_ac)
        menu.addAction(check_result_ac)
        menu.addAction(machine_state_ac)
        menu.addAction(machine_params_ac)
        menu.addAction(restore_default_params_ac)
        menu.addAction(gcode_toolpath_ac)
        menu.addSeparator()
        menu.addAction(change_theme_color_ac)
        menu.addAction(clear_infobar_ac)

        menu.exec(QCursor.pos())

        return super().contextMenuEvent(event)

    def do_change_theme_color(self):
        dialog = ColorDialog(
            QColor(self.config.get("theme_color", "") or "#00ffff"),
            "Choose Theme Color",
            self,
            enableAlpha=False,
        )
        dialog.colorChanged.connect(self._on_theme_color_changed)
        dialog.exec()

    def do_restore_default_main_controller_params(self):
        if not self.client or not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        if self._default_params_worker is not None and self._default_params_worker.isRunning():
            QMessageBox.warning(self, "提示", "正在恢复主控默认参数，请稍候")
            return
        if self._sn_hwtd_worker is not None and self._sn_hwtd_worker.isRunning():
            QMessageBox.warning(self, "提示", "正在发送 HWTD，请稍候")
            return

        worker = DefaultMainControllerParamsWorker(self.client, parent=self)
        worker.progress.connect(self.append_result)
        worker.finished.connect(self._on_default_params_restore_finished)
        self._default_params_worker = worker
        worker.start()

    def _on_default_params_restore_finished(self, ok: bool, message: str):
        self._default_params_worker = None
        self.append_result(message)
        if ok:
            QMessageBox.information(self, "提示", message)
        else:
            QMessageBox.warning(self, "提示", message)

    def _on_theme_color_changed(self, color: QColor):
        setThemeColor(color)
        color_name = color.name()
        self.config["theme_color"] = color_name
        save_config({"theme_color": color_name})

    def do_show_sn_entry_window(self):
        if self.sn_entry_window is None:
            self.sn_entry_window = QDialog(self)
            self.sn_entry_window.setWindowTitle("sn录入小屏")
            self.sn_entry_window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)

            layout = QHBoxLayout(self.sn_entry_window)
            sn_edit = LineEdit()
            sn_edit.setPlaceholderText("整机 SN 号")
            send_btn = PrimaryBorderPushButton("发送")

            send_sn = lambda: self._send_screen_sn(sn_edit, send_btn)
            send_btn.clicked.connect(send_sn)
            sn_edit.returnPressed.connect(send_sn)

            layout.addWidget(sn_edit)
            layout.addWidget(send_btn)
            self.sn_entry_window.sn_edit = sn_edit
            self.sn_entry_window.send_btn = send_btn

        self.sn_entry_window.show()
        self.sn_entry_window.raise_()
        self.sn_entry_window.activateWindow()
        self.sn_entry_window.sn_edit.setFocus()

    def _send_screen_sn(self, sn_edit: LineEdit, send_btn: PrimaryBorderPushButton):
        if not self.client or not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接小屏")
            return
        if not self.grpc_link_radio.isChecked():
            QMessageBox.warning(self, "提示", "SN 录入小屏需使用小屏连接")
            return
        if self._sn_hwtd_worker is not None and self._sn_hwtd_worker.isRunning():
            QMessageBox.warning(self, "提示", "正在发送 HWTD，请稍候")
            return

        serial_number = sn_edit.text().strip()
        if not serial_number:
            QMessageBox.warning(self, "提示", "请输入整机 SN 号")
            return

        send_btn.setEnabled(False)
        self.append_result(f"开始 SN 录入小屏：{serial_number}")

        worker = SnHwtdSendWorker(self.executor.client, serial_number, self)
        worker.progress.connect(self.append_result)
        worker.finished.connect(
            lambda ok, msg, btn=send_btn, edit=sn_edit: self._on_sn_hwtd_finished(
                ok, msg, btn, edit
            )
        )
        self._sn_hwtd_worker = worker
        worker.start()

    def _on_sn_hwtd_finished(
        self,
        ok: bool,
        message: str,
        send_btn: PrimaryBorderPushButton,
        sn_edit: LineEdit,
    ):
        send_btn.setEnabled(True)
        self._sn_hwtd_worker = None
        self.append_result(message)
        if ok:
            sn_edit.clear()
            QMessageBox.information(self, "提示", message)
        else:
            QMessageBox.warning(self, "提示", message)

    def do_show_machining_center(self):
        if not self.client or not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return

        if self.machining_center_window is None:
            self.machining_center_window = QDialog(self)
            self.machining_center_window.setWindowTitle("加工中心")
            self.machining_center_window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.machining_center_window.destroyed.connect(self._on_machining_center_closed)
            self._build_machining_center_window(self.machining_center_window)

        self.machining_center_window.show()
        self.machining_center_window.raise_()
        self.machining_center_window.activateWindow()
        self._open_machining_center_camera()
        self.executor.enqueue("G53 G90 G1 X-190 Y-70 Z-5 F3000")

    def _build_machining_center_window(self, window: QDialog):
        layout_h = QHBoxLayout(window)
        layout_h.setContentsMargins(8, 8, 8, 8)

        self.machining_center_image_label = SelectableImageLabel("显示区域")
        self.machining_center_image_label.setFixedSize(582, 352)
        self.machining_center_image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout_h.addWidget(self.machining_center_image_label, 0)

        control_layout = QVBoxLayout()
        self.machining_select_plat_area_btn = PrimaryBorderPushButton("框选平台")
        self.machining_select_object_area_btn = PrimaryBorderPushButton("框选物体")
        self.machining_confirm_selection_btn = PrimaryBorderPushButton("确认框选")

        select_layout= QHBoxLayout()
        select_layout.addWidget(self.machining_select_plat_area_btn)
        select_layout.addWidget(self.machining_select_object_area_btn)
        select_layout.addWidget(self.machining_confirm_selection_btn)
        control_layout.addLayout(select_layout)

        self.workpiece_coordinate_x_point = PrimaryBorderPushButton("设置工件X零点")
        self.workpiece_coordinate_y_point = PrimaryBorderPushButton("设置工件Y零点")
        self.workpiece_coordinate_z_point = PrimaryBorderPushButton("设置工件Z零点")

        workpiece_coordinate_layout= QHBoxLayout()
        workpiece_coordinate_layout.addWidget(self.workpiece_coordinate_x_point)
        workpiece_coordinate_layout.addWidget(self.workpiece_coordinate_y_point)
        workpiece_coordinate_layout.addWidget(self.workpiece_coordinate_z_point)
        control_layout.addLayout(workpiece_coordinate_layout)

        work_layout = QHBoxLayout()
        self.upload_file_btn = PrimaryBorderPushButton("上传gcode文件")
        self.start_running_btn = PrimaryBorderPushButton("GCODE开始")
        self.stop_running_btn = PrimaryBorderPushButton("GCODE结束")

        work_layout.addWidget(self.upload_file_btn)
        work_layout.addWidget(self.start_running_btn)
        work_layout.addWidget(self.stop_running_btn)
        control_layout.addLayout(work_layout)


        control_layout.addStretch()
        layout_h.addLayout(control_layout, 0)

        self.machining_select_plat_area_btn.clicked.connect(self.do_start_machining_plat_selection)
        self.machining_select_object_area_btn.clicked.connect(self.do_start_machining_object_selection)
        self.machining_confirm_selection_btn.clicked.connect(self.do_confirm_machining_selection)
        self.workpiece_coordinate_x_point.clicked.connect(self.do_set_workpiece_x_zero)
        self.workpiece_coordinate_y_point.clicked.connect(self.do_set_workpiece_y_zero)
        self.workpiece_coordinate_z_point.clicked.connect(self.do_set_workpiece_z_zero)
        self.upload_file_btn.clicked.connect(self.do_upload_gcode_file)
        self.start_running_btn.clicked.connect(self.do_start_running)
        self.stop_running_btn.clicked.connect(self.do_stop_running)

        window.resize(760, 390)

    def do_start_machining_plat_selection(self):
        if self.machining_center_image_label is None:
            return
        self.machining_center_image_label.set_selection_mode(
            SelectableImageLabel.SELECTION_PLATFORM
        )
        self.append_result("加工中心：请在视频区域框选平台（蓝色）")

    def do_start_machining_object_selection(self):
        if self.machining_center_image_label is None:
            return
        self.machining_center_image_label.set_selection_mode(
            SelectableImageLabel.SELECTION_OBJECT
        )
        self.append_result("加工中心：请在视频区域框选加工物体（黄色）")

    def do_set_workpiece_x_zero(self):
        self._enqueue_workpiece_zero("X")

    def do_set_workpiece_y_zero(self):
        self._enqueue_workpiece_zero("Y")

    def do_set_workpiece_z_zero(self):
        self._enqueue_workpiece_zero("Z")

    def _enqueue_workpiece_zero(self, axis: str):
        if not self.client or not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        if axis !="Z":
            cmd = f"G10 L20 P1 {axis}0"
        else:
            cmd = f"G10 L20 P1 {axis}10"
        self.executor.enqueue(cmd)
        self.append_result(f"加工中心：{cmd}")

    def do_upload_gcode_file(self):
        if not self.client or not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        if not isinstance(self.client, GrpcClient):
            QMessageBox.warning(self, "提示", "上传 G-code 文件需使用小屏 gRPC 连接")
            return

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 G-code 文件",
            str(Path.cwd()),
            "G-code Files (*.nc *.gcode *.tap *.txt);;All Files (*)",
        )
        if not file_path:
            return

        try:
            self.client.send_gcode_file(file_path)
            self.append_result(f"加工中心：已上传 G-code 文件 {file_path}")
        except Exception as exc:
            QMessageBox.warning(self, "提示", f"上传 G-code 文件失败：{exc}")

    def do_start_running(self):
        if not self.client or not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        if not self.grpc_link_radio.isChecked():
            QMessageBox.warning(self, "提示", "开始运行需使用小屏 gRPC 连接")
            return

        self.executor.client.send_text("$BS")
        self.append_result("加工中心：发送 $BS 进入加工模式")

    def do_stop_running(self):
        if not self.client or not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        if not self.grpc_link_radio.isChecked():
            QMessageBox.warning(self, "提示", "结束运行需使用小屏 gRPC 连接")
            return

        self.executor.client.send_text("$BE")
        self.append_result("加工中心：发送 $BE 退出加工模式")

    def _machining_pixel_to_machine_xy(self, px: int, py: int, platform_rect: QRect) -> tuple[float, float]:
        plat = platform_rect.normalized()
        u = (px - plat.left()) / max(plat.width(), 1)
        v = (py - plat.top()) / max(plat.height(), 1)
        u = max(0.0, min(1.0, u))
        v = max(0.0, min(1.0, v))
        machine_x = self.MACHINING_PLATFORM_X_LEFT + u * self.MACHINING_PLATFORM_WIDTH_MM
        machine_y = self.MACHINING_PLATFORM_Y_TOP - v * self.MACHINING_PLATFORM_HEIGHT_MM
        return machine_x, machine_y

    def _machining_object_size_scale_factor(self, object_height_mm: float) -> float:
        """根据物体高度对视觉尺寸做分段线性插值缩放。"""
        points = self.MACHINING_SIZE_SCALE_TABLE
        height = max(0.0, float(object_height_mm))
        if height <= points[0][0]:
            h0, s0 = points[0]
            h1, s1 = points[1]
            return s0 + (s1 - s0) * (height - h0) / (h1 - h0)
        if height >= points[-1][0]:
            h0, s0 = points[-2]
            h1, s1 = points[-1]
            return s0 + (s1 - s0) * (height - h0) / (h1 - h0)
        for index in range(len(points) - 1):
            h0, s0 = points[index]
            h1, s1 = points[index + 1]
            if h0 <= height <= h1:
                return s0 + (s1 - s0) * (height - h0) / (h1 - h0)
        return points[-1][1]

    def _executor_idle(self) -> bool:
        if self.executor is None:
            return False
        with self.executor.lock:
            return not self.executor.waiting and not self.executor.queue

    def _machining_move_ready(self) -> bool:
        if not self._executor_idle():
            return False
        return self.executor.state == CommandExecutor.State.READY

    def do_confirm_machining_selection(self):
        if self.machining_center_image_label is None:
            return
        if not self.client or not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return
        if self._machining_confirm_ctx is not None:
            QMessageBox.warning(self, "提示", "加工中心确认流程正在进行中")
            return

        plat_rect = self.machining_center_image_label.get_platform_rect()
        obj_rect = self.machining_center_image_label.get_object_rect()
        if plat_rect.isNull() or plat_rect.width() <= 0 or plat_rect.height() <= 0:
            QMessageBox.warning(self, "提示", "请先框选平台")
            return
        if obj_rect.isNull() or obj_rect.width() <= 0 or obj_rect.height() <= 0:
            QMessageBox.warning(self, "提示", "请先框选加工物体")
            return

        obj_center = obj_rect.center()
        target_x, target_y = self._machining_pixel_to_machine_xy(
            obj_center.x(), obj_center.y(), plat_rect
        )
        scale_x = self.MACHINING_PLATFORM_WIDTH_MM / max(plat_rect.width(), 1)
        scale_y = self.MACHINING_PLATFORM_HEIGHT_MM / max(plat_rect.height(), 1)
        obj_width_mm = obj_rect.width() * scale_x
        obj_height_mm = obj_rect.height() * scale_y
        laser_x = target_x - self.MACHINING_LASER_PROBE_X_OFFSET_MM

        self.machining_center_image_label.set_selection_mode(None)
        self.machining_center_image_label.clear_selections()
        self._machining_confirm_ctx = {
            "target_x": target_x,
            "target_y": target_y,
            "obj_width_mm": obj_width_mm,
            "obj_height_mm": obj_height_mm,
            "obj_center": (obj_center.x(), obj_center.y()),
            "plat_size": (plat_rect.width(), plat_rect.height()),
        }

        self.append_result(
            "加工中心框选确认："
            f"平台像素 {plat_rect.width()}x{plat_rect.height()}，"
            f"物体中心像素 ({obj_center.x()}, {obj_center.y()})，"
            f"视觉尺寸 {obj_width_mm:.2f}x{obj_height_mm:.2f}mm，"
            f"打开激光并移动到 X{laser_x:.4f} Y{target_y:.4f} 测距"
        )

        self.executor.enqueue("0xB4")
        self.executor.enqueue(
            f"G53 G90 G1 X{laser_x:.4f} Y{target_y:.4f} F1000"
        )
        self._machining_confirm_timer.setInterval(1000)
        self._machining_confirm_deadline = time.time() + 60.0
        self._machining_confirm_timer.start()


    def _poll_machining_confirm_laser(self):
        if self._machining_confirm_ctx is None:
            self._machining_confirm_timer.stop()
            return
        if time.time() > self._machining_confirm_deadline:
            self._machining_confirm_timer.stop()
            self._machining_confirm_ctx = None
            QMessageBox.warning(self, "提示", "激光测距流程超时")
            return
        if not self._machining_move_ready():
            return

        self._machining_confirm_timer.stop()
        self._finish_machining_confirm_with_laser()

    def _finish_machining_confirm_with_laser(self):
        ctx = self._machining_confirm_ctx
        self._machining_confirm_ctx = None
        if ctx is None or not self.executor:
            return

        laser_reading = float(machstate.laser_ranging_value)
        if laser_reading <=25:
            QMessageBox.warning(self, "提示", f"激光读数小于25mm，读数{laser_reading:.2f}mm，请重新框选加工物体")
            return
        
        object_height = self.MACHINING_PLATFORM_LASER_HEIGHT_MM - laser_reading
        size_scale = self._machining_object_size_scale_factor(object_height)
        actual_width = ctx["obj_width_mm"] / size_scale
        actual_height = ctx["obj_height_mm"] / size_scale
        target_x = ctx["target_x"]
        target_y = ctx["target_y"]

        self.executor.enqueue("M116")
        self.executor.enqueue(
            f"G53 G90 G1 X{target_x:.4f} Y{target_y:.4f} "
            f"Z{-112 + object_height + 20:.4f} F1000"
        )
        self.append_result(
            "加工中心激光测距完成："
            f"激光读数 {laser_reading:.2f}mm，"
            f"物体高度 {object_height:.2f}mm，"
            f"尺寸缩放系数 {size_scale:.3f}，"
            f"实际尺寸 {actual_width:.2f}x{actual_height:.2f}mm，"
            f"探针下移后移动到 X{target_x:.4f} Y{target_y:.4f}"
        )
        self._machining_centering_ctx = {
            "actual_width": actual_width,
            "actual_height": actual_height,
        }
        self._machining_centering_deadline = time.time() + 120.0
        self._machining_centering_timer.start()

    def _poll_machining_centering_start(self):
        if self._machining_centering_ctx is None:
            self._machining_centering_timer.stop()
            return
        if time.time() > self._machining_centering_deadline:
            self._machining_centering_timer.stop()
            self._machining_centering_ctx = None
            QMessageBox.warning(self, "提示", "加工中心分中前置移动超时")
            return
        if not self._machining_move_ready():
            return

        ctx = self._machining_centering_ctx
        self._machining_centering_ctx = None
        self._machining_centering_timer.stop()
        if self.centering_controller is None:
            self.centering_controller = CenteringController(self.executor)
            self.centering_controller.progress.connect(self.append_result)

        self.append_result(
            f"前置移动完成，开始自动分中："
            f"宽 {ctx['actual_width']:.2f}mm，高 {ctx['actual_height']:.2f}mm"
        )
        self.centering_controller.start(
            ctx["actual_width"],
            ctx["actual_height"],
            1,
        )


    def _open_machining_center_camera(self):
        if hasattr(self.client, "open_camera"):
            self.client.open_camera("TOPVIEW")

    def _on_machining_center_closed(self):
        if self.client is not None and hasattr(self.client, "close_camera"):
            self.client.close_camera("TOPVIEW")
        self.machining_center_window = None
        self.machining_center_image_label = None

    def update_machining_center_image(self, image_bytes):
        if self.machining_center_image_label is None:
            return

        try:
            if not image_bytes:
                return

            pixmap = QPixmap()
            ok = pixmap.loadFromData(image_bytes)
            if not ok or pixmap.isNull():
                return

            rotated_pixmap = pixmap.transformed(
                QTransform().rotate(-90),
                Qt.TransformationMode.SmoothTransformation,
            )
            scaled_pixmap = rotated_pixmap.scaled(
                QSize(580, 350),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.machining_center_image_label.setPixmap(scaled_pixmap)
        except Exception as exc:
            print("update_machining_center_image 异常：", exc)

    def do_show_context_console(self):
        if self.context_console_window is None:
            self.context_console_window = QDialog(self)
            self.context_console_window.setWindowTitle("控制台")
            self.context_console_window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.context_console_window.destroyed.connect(
                lambda: setattr(self, "context_console_window", None)
            )
            self._build_context_console_window(self.context_console_window)

        self.context_console_window.show()
        self.context_console_window.raise_()
        self.context_console_window.activateWindow()

    def _build_context_console_window(self, window):
        layout_v = QVBoxLayout(window)
        layout_v.setContentsMargins(8, 8, 8, 8)

        feed_list = ["0.01mm", "0.1mm", "1mm", "5mm", "10mm", "50mm"]
        speed_list = ["10", "50", "100", "200", "500", "1000", "2000", "3000", "4000"]
        feed_combo = ComboBox()
        feed_combo.addItems(feed_list)
        feed_combo.setCurrentText("5mm")
        speed_combo = ComboBox()
        speed_combo.addItems(speed_list)
        speed_combo.setCurrentText("1000")

        move_layout = QHBoxLayout()
        for text, axis, direction in (
            ("X-", "X", "-"),
            ("X+", "X", "+"),
            ("Y-", "Y", "-"),
            ("Y+", "Y", "+"),
            ("Z-", "Z", "-"),
            ("Z+", "Z", "+"),
        ):
            btn = PrimaryBorderPushButton(text)
            btn.setFixedWidth(48)
            move_layout.addWidget(btn)
            btn.pressed.connect(
                lambda axis=axis, direction=direction: self._handle_context_move_pressed(
                    axis,
                    direction,
                    feed_combo,
                    speed_combo,
                )
            )
            btn.released.connect(self._handle_context_move_released)
        layout_v.addLayout(move_layout)

        control_layout = QHBoxLayout()
        control_layout.addWidget(BodyLabel("给进："))
        control_layout.addWidget(feed_combo)
        control_layout.addWidget(BodyLabel("速率："))
        control_layout.addWidget(speed_combo)
        context_homing_btn = InfoFilledPushButton("回零")
        context_homing_btn.setLevel(InfoLevel.INFOAMTION)
        context_homing_btn.clicked.connect(self.do_homing)
        context_unlock_btn = InfoFilledPushButton("解锁")
        context_unlock_btn.setLevel(InfoLevel.SUCCESS)
        context_unlock_btn.clicked.connect(self.do_unlock)
        context_emergency_stop_btn = InfoFilledPushButton("急停")
        context_emergency_stop_btn.setLevel(InfoLevel.ERROR)
        context_emergency_stop_btn.clicked.connect(self.do_emergency_stop)
        control_layout.addWidget(context_homing_btn)
        control_layout.addWidget(context_unlock_btn)
        control_layout.addWidget(context_emergency_stop_btn)
        layout_v.addLayout(control_layout)
        window.resize(540, 120)
    
    def do_homing(self):
        if not self.client or not executor_is_connected(self.executor):
            self.append_result("未连接")
            return
        self.executor.client.send_text("$H")

    def _handle_context_move_pressed(self, axis: str, direction: str, feed_combo, speed_combo):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return

        self.context_press_axis = axis
        self.context_press_direction = direction
        self.context_press_feed_combo = feed_combo
        self.context_press_speed_combo = speed_combo
        self.context_is_long_press = False
        self.context_jog_press_timer.start(300)

    def _handle_context_move_released(self):
        if not executor_is_connected(self.executor):
            self._reset_context_move_state()
            return

        if self.context_jog_press_timer.isActive():
            self.context_jog_press_timer.stop()
            self._send_context_xyz_relative_move(
                self.context_press_axis,
                self.context_press_direction,
                self.context_press_feed_combo,
                self.context_press_speed_combo,
            )
        elif self.context_is_long_press:
            self._stop_context_jog_move()

        self._reset_context_move_state()

    def _reset_context_move_state(self):
        self.context_jog_press_timer.stop()
        self.context_press_axis = None
        self.context_press_direction = None
        self.context_press_feed_combo = None
        self.context_press_speed_combo = None
        self.context_is_long_press = False

    def _start_context_long_press_move(self):
        if not executor_is_connected(self.executor):
            self._reset_context_move_state()
            return

        self.context_is_long_press = True
        self._send_context_xyz_jog_move(
            self.context_press_axis,
            self.context_press_direction,
            self.context_press_speed_combo,
        )

    def _send_context_xyz_relative_move(self, axis: str, direction: str, feed_combo, speed_combo):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return

        step = feed_combo.currentText().replace("mm", "").strip()
        speed = speed_combo.currentText().strip()
        sign = "" if direction == "+" else "-"
        gcode = f"$J=G21G91{axis}{sign}{step} F{speed}"
        self.append_result(f"相对移动指令：\n{gcode}")
        self.executor.client.send_text(gcode)

    def _send_context_xyz_jog_move(self, axis: str, direction: str, speed_combo):
        if not executor_is_connected(self.executor):
            QMessageBox.warning(self, "提示", "请先连接设备")
            return

        speed = speed_combo.currentText().strip()
        sign = "" if direction == "+" else "-"
        if axis == "X" and direction == "+":
            max_value = abs(machstate.mpos_x)
        elif axis == "X" and direction == "-":
            max_value = abs(-240 - machstate.mpos_x)
        elif axis == "Y" and direction == "+":
            max_value = abs(machstate.mpos_y)
        elif axis == "Y" and direction == "-":
            max_value = abs(-200 - machstate.mpos_y)
        elif axis == "Z" and direction == "+":
            max_value = abs(machstate.mpos_z)
        elif axis == "Z" and direction == "-":
            max_value = abs(-120 - machstate.mpos_z)
        else:
            return

        gcode = f"$J=G21 G91 {axis}{sign}{max_value} F{speed}"
        self.append_result(f"连续移动指令：{gcode}")
        self.executor.client.send_text(gcode)

    def _stop_context_jog_move(self):
        if not executor_is_connected(self.executor):
            return
        self.append_result("停止连续移动指令：0x85")
        self.executor.client.send_text("0x85")
    
    def do_write_result(self):
        r_window = SubmitResultwindow(self)
        r_window.show()
    
    def do_check_result(self):
        search_window = SearchResultWindow(self)
        search_window.show()

    def do_show_machine_state(self):
        self.machine_state_window = MachineStateWindow(self)
        self.machine_state_window.show()
        self.machine_state_window.raise_()
        self.machine_state_window.activateWindow()

    def do_show_machine_params(self):
        if self.machine_params_window is None:
            self.machine_params_window = MachineParamsWindow(self)
            self.machine_params_window.param_change_requested.connect(
                self.do_update_machine_param
            )
        self.machine_params_window.clear_values()
        self.machine_params_window.show()
        self.machine_params_window.raise_()
        self.machine_params_window.activateWindow()
        if not self.client:
            self.append_result("未连接，无法读取主控机器参数")
            return
        self.client.send_text("$$")

    def do_show_gcode_toolpath(self):
        if self.gcode_toolpath_window is None:
            self.gcode_toolpath_window = ToolPathViewerWindow()
            self.gcode_toolpath_window.destroyed.connect(
                lambda: setattr(self, "gcode_toolpath_window", None)
            )
        self.gcode_toolpath_window.show()
        self.gcode_toolpath_window.raise_()
        self.gcode_toolpath_window.activateWindow()

    def do_update_machine_param(self, param: int, value: str):
        if not self.client:
            self.append_result(f"未连接，无法设置主控机器参数：${param}={value}")
            return

        command = f"${param}={value}"
        self.client.send_text(command)
        self.append_result(f"已发送主控机器参数设置：{command}")
    
    def createErrorInfoBar(self,content,duration=5000):
        # convenient class mothod
        info_bar = InfoBar.error(
            title='提示',
            content=content,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP,
            duration=duration,
            parent=self
        )
        self.error_alarm_infobars.append(info_bar)
    
    def createAlarmInfoBar(self,content,duration=5000):
        # convenient class mothod
        info_bar = InfoBar.warning(
            title='错误提示',
            content=content,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP_LEFT,
            duration=duration,
            parent=self
        )
        self.error_alarm_infobars.append(info_bar)

    def clear_error_alarm_infobars(self):
        for info_bar in self.error_alarm_infobars:
            try:
                info_bar.close()
                info_bar.deleteLater()
            except RuntimeError:
                pass
        self.error_alarm_infobars.clear()
