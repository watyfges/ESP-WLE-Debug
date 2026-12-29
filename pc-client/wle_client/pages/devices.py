from __future__ import annotations

import ipaddress

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
)

from ..icons import icon
from ..protocol import DeviceInfo
from ..widgets import (
    ScrollPage,
    label,
    make_card,
    make_tag,
    set_prop,
)


class DevicesPage(ScrollPage):
    scan_requested = Signal()
    connect_requested = Signal(object)
    manual_connect_requested = Signal(str)
    disconnect_requested = Signal()
    portal_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._devices: list[DeviceInfo] = []
        self._selected_ip = ""
        self._connected_device: DeviceInfo | None = None
        self._connected_ip = ""
        self._connected_rssi = 0
        self._scanning = False
        self._busy = False
        self._filling = False

        # -------------------------------------------------------------- note
        note = QFrame()
        note.setProperty("infoBox", True)
        note_layout = QHBoxLayout(note)
        note_layout.setContentsMargins(16, 11, 16, 11)
        note_layout.setSpacing(10)
        bolt = QLabel()
        bolt.setPixmap(icon("bolt", "#2563EB", 17).pixmap(QSize(17, 17)))
        note_layout.addWidget(bolt)
        note_layout.addWidget(
            label(
                "1 对 1 独占连接：连接成功后其他客户端无法抢占；断开连接后服务器会立即释放独占锁。",
                "caption",
                wrap=True,
            ),
            1,
        )
        self.body.addWidget(note)

        # ------------------------------------------------------- devices card
        self.scan_button = QPushButton("搜索设备")
        self.scan_button.setProperty("kind", "primary")
        self.scan_button.setIcon(icon("search", "#FFFFFF", 17))
        self.scan_button.setIconSize(QSize(17, 17))
        self.scan_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scan_button.clicked.connect(self.scan_requested.emit)

        card, layout = make_card(
            "局域网设备",
            "通过 UDP 32400 自动发现同一 Wi-Fi 下的 ESP-WLE 设备",
            trailing=self.scan_button,
            spacing=13,
        )
        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.scan_status = label("尚未扫描局域网", "feedback", wrap=True)
        status_row.addWidget(self.scan_status, 1)
        self.count_label = label("", "tiny")
        status_row.addWidget(self.count_label)
        layout.addLayout(status_row)

        self._stack = QStackedWidget()
        self._stack.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["设备名称", "IP 地址", "MAC 地址", "无线信号", "状态", "延迟"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setMinimumHeight(235)
        self.table.setStyleSheet("QTableWidget { border: 1px solid #EEF2F7; border-radius: 10px; }")
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3, 4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.cellDoubleClicked.connect(self._row_double_clicked)
        self._stack.addWidget(self.table)

        self.empty_label = QLabel(
            "尚未发现设备\n点击右上角「搜索设备」，或在下方手动输入设备 IP 直接连接"
        )
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setTextFormat(Qt.TextFormat.PlainText)
        self.empty_label.setWordWrap(True)
        self.empty_label.setMinimumHeight(235)
        self.empty_label.setStyleSheet(
            "background:#FAFCFF; color:#8A99AD; border:1px dashed #D5E1EF; "
            "border-radius:12px; font-size:13px; line-height:1.6;"
        )
        self._stack.addWidget(self.empty_label)
        layout.addWidget(self._stack, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.selection_hint = label("选择一台空闲设备后点击连接", "tiny")
        footer.addWidget(self.selection_hint)
        footer.addStretch(1)
        self.connect_button = QPushButton("连接所选设备")
        self.connect_button.setProperty("kind", "primary")
        self.connect_button.setIcon(icon("arrow", "#FFFFFF", 16))
        self.connect_button.setIconSize(QSize(16, 16))
        self.connect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.connect_button.clicked.connect(self._connect_selected)
        footer.addWidget(self.connect_button)
        layout.addLayout(footer)
        self.body.addWidget(card)

        # ------------------------------------------------------ bottom cards
        bottom = QHBoxLayout()
        bottom.setSpacing(18)

        manual_card, manual_layout = make_card(
            "手动连接", "已知设备 IP 时可直接建立连接，无需等待扫描"
        )
        manual_row = QHBoxLayout()
        manual_row.setSpacing(9)
        self.manual_ip = QLineEdit()
        self.manual_ip.setPlaceholderText("输入设备 IPv4 地址，例如 192.168.1.100")
        self.manual_ip.setClearButtonEnabled(True)
        self.manual_ip.returnPressed.connect(self._manual_connect)
        manual_row.addWidget(self.manual_ip, 1)
        self.manual_button = QPushButton("直接连接")
        self.manual_button.setProperty("kind", "soft")
        self.manual_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.manual_button.clicked.connect(self._manual_connect)
        manual_row.addWidget(self.manual_button)
        manual_layout.addLayout(manual_row)
        self.manual_feedback = label("默认使用 3241 端口（控制 / UART 复用）", "feedback")
        self.manual_feedback.setWordWrap(True)
        manual_layout.addWidget(self.manual_feedback)
        manual_layout.addStretch(1)
        bottom.addWidget(manual_card, 1)

        session_card, session_layout = make_card("当前会话", "独占状态与设备信息")
        session_header = QHBoxLayout()
        self.session_tag = make_tag("未连接", "neutral")
        session_header.addWidget(self.session_tag)
        session_header.addStretch(1)
        session_layout.addLayout(session_header)
        self.session_name = label("尚未连接设备", "cardTitle", wrap=True)
        session_layout.addWidget(self.session_name)
        self.session_ip = label("—", "mono")
        session_layout.addWidget(self.session_ip)
        self.session_meta = label(
            "连接后可查看固件版本、无线信号并安全断开。", "caption", wrap=True
        )
        session_layout.addWidget(self.session_meta)
        session_layout.addStretch(1)
        disconnect_row = QHBoxLayout()
        disconnect_row.addStretch(1)
        self.portal_button = QPushButton("打开后台")
        self.portal_button.setProperty("kind", "soft")
        self.portal_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.portal_button.setToolTip("在浏览器打开当前调试器的 Web 管理后台（重新配网/改名）")
        self.portal_button.clicked.connect(self.portal_requested.emit)
        disconnect_row.addWidget(self.portal_button)
        self.disconnect_button = QPushButton("断开连接")
        self.disconnect_button.setProperty("kind", "danger")
        self.disconnect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.disconnect_button.clicked.connect(self.disconnect_requested.emit)
        disconnect_row.addWidget(self.disconnect_button)
        session_layout.addLayout(disconnect_row)
        bottom.addWidget(session_card, 1)
        self.body.addLayout(bottom)
        self.body.addStretch(1)

        self._update_session_card()
        self._update_actions()
        self._update_table()

    # --------------------------------------------------------------- helpers
    @property
    def selected_device(self) -> DeviceInfo | None:
        for device in self._devices:
            if device.ip == self._selected_ip:
                return device
        return None

    def _selection_changed(self) -> None:
        if self._filling:
            return
        rows = self.table.selectionModel().selectedRows()
        if rows:
            row = rows[0].row()
            if 0 <= row < len(self._devices):
                self._selected_ip = self._devices[row].ip
        else:
            self._selected_ip = ""
        self._update_actions()

    def _row_double_clicked(self, row: int, _column: int) -> None:
        if 0 <= row < len(self._devices):
            self._selected_ip = self._devices[row].ip
            self._connect_selected()

    def _connect_selected(self) -> None:
        device = self.selected_device
        if device is not None and self._connected_device is None and not self._busy:
            self.connect_requested.emit(device)

    def _manual_connect(self) -> None:
        text = self.manual_ip.text().strip()
        try:
            ip = str(ipaddress.ip_address(text))
        except ValueError:
            self.set_manual_feedback(
                "请输入正确的 IPv4 地址，例如 192.168.1.100", "error"
            )
            return
        if self._connected_device is not None:
            self.set_manual_feedback("当前已有连接，请先断开后再连接新设备", "warning")
            return
        if self._busy:
            return
        self.set_manual_feedback("正在连接设备…", "info")
        self.manual_connect_requested.emit(ip)

    # --------------------------------------------------------------- state API
    def set_scan_message(self, text: str, tone: str = "info") -> None:
        self.scan_status.setText(text)
        set_prop(self.scan_status, "tone", tone)

    def set_manual_feedback(self, text: str, tone: str = "info") -> None:
        self.manual_feedback.setText(text)
        set_prop(self.manual_feedback, "tone", tone)

    def set_scanning(self, scanning: bool) -> None:
        self._scanning = scanning
        self.scan_button.setEnabled(not scanning)
        self.scan_button.setText("正在扫描…" if scanning else "搜索设备")
        if scanning:
            self.set_scan_message("正在广播发现请求并等待设备响应…", "info")
        self._update_actions()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_actions()
        self._update_table()

    def set_devices(self, devices: list[DeviceInfo]) -> None:
        self._devices = list(devices)
        # Update the current UI representation of the connected device if present.
        if self._connected_device is not None:
            self._connected_ip = self._connected_device.ip
            for device in self._devices:
                if device.ip == self._connected_ip:
                    self._connected_device = device
                    break
        available = [d for d in self._devices if not d.busy]
        if self._selected_ip not in {d.ip for d in available}:
            self._selected_ip = available[0].ip if available else ""
        self._update_table()
        self._fill_table()
        self._update_actions()

    def set_connected(self, device: DeviceInfo | None, rssi: int = 0) -> None:
        self._connected_device = device
        self._connected_ip = device.ip if device else ""
        self._connected_rssi = rssi
        self._update_session_card()
        self._fill_table()
        self._update_actions()

    def set_rssi(self, rssi: int) -> None:
        self._connected_rssi = rssi
        self._update_session_card()

    def _update_session_card(self) -> None:
        device = self._connected_device
        if device is None:
            self.session_tag.setText("未连接")
            set_prop(self.session_tag, "tone", "neutral")
            self.session_name.setText("尚未连接设备")
            self.session_ip.setText("—")
            self.session_meta.setText("连接后可查看固件版本、无线信号并安全断开。")
        else:
            self.session_tag.setText("独占会话已建立")
            set_prop(self.session_tag, "tone", "success")
            self.session_name.setText(device.device_name)
            self.session_ip.setText(f"{device.ip}  ·  UART {device.uart_port}")
            version = device.fw_version or "未知版本"
            mac = device.mac or "未知 MAC"
            self.session_meta.setText(
                f"固件 {version}  ·  MAC {mac}\n"
                f"无线信号 {self._connected_rssi} dBm  ·  DAP 端口 {device.dap_port}"
            )

    def _update_table(self) -> None:
        self._stack.setCurrentIndex(0 if self._devices else 1)
        if not self._devices:
            self.count_label.setText("0 台设备")
        else:
            self.count_label.setText(f"{len(self._devices)} 台设备")

    def _fill_table(self) -> None:
        self._filling = True
        try:
            self.table.clearContents()
            self.table.setRowCount(len(self._devices))
            selected_row = -1
            for row, device in enumerate(self._devices):
                is_current = device.ip == self._connected_ip
                if device.ip == self._selected_ip:
                    selected_row = row
                values = [
                    device.device_name,
                    device.ip,
                    device.mac or "—",
                    f"{device.rssi} dBm",
                    "已连接" if is_current else ("已占用" if device.busy else "空闲"),
                    f"{device.latency_ms:.0f} ms",
                ]
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if column in (1, 2, 5):
                        item.setTextAlignment(
                            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
                        )
                    if column == 4:
                        if is_current:
                            item.setForeground(QColor("#059669"))
                            item.setText("● 已连接")
                        elif device.busy:
                            item.setForeground(QColor("#D97706"))
                            item.setText("● 已占用")
                        else:
                            item.setForeground(QColor("#0EA371"))
                            item.setText("● 空闲")
                    self.table.setItem(row, column, item)
            if selected_row >= 0:
                self.table.selectRow(selected_row)
            else:
                self.table.clearSelection()
        finally:
            self._filling = False

    def _update_actions(self) -> None:
        connected = self._connected_device is not None
        selected = self.selected_device
        available = selected is not None and not selected.busy
        self.connect_button.setEnabled(
            not connected and not self._busy and available
        )
        self.connect_button.setText(
            "已连接" if connected else ("连接所选设备" if available else "选择空闲设备")
        )
        self.portal_button.setEnabled(connected)
        self.disconnect_button.setEnabled(connected and not self._busy)
        self.manual_ip.setEnabled(not connected and not self._busy)
        self.manual_button.setEnabled(not connected and not self._busy)
        self.scan_button.setEnabled(not self._scanning)
        if connected:
            self.selection_hint.setText("当前已建立独占连接")
        elif not available:
            self.selection_hint.setText("没有可用的空闲设备")
        elif self._busy:
            self.selection_hint.setText("正在执行操作，请稍候…")
        else:
            self.selection_hint.setText("双击设备或点击右侧按钮即可连接")

    def show_scanning_empty(self) -> None:
        self._devices = []
        self._selected_ip = ""
        self._update_table()
        self._fill_table()
