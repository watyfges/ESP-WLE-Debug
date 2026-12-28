from __future__ import annotations

import time

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..network import NetworkError, NetworkSession, list_system_com_ports
from ..protocol import (
    WLE_LOCAL_TCP_SERIAL_PORT,
    ProtocolError,
    human_bytes,
    parse_hex_input,
)
from ..widgets import (
    ScrollPage,
    label,
    make_card,
    make_tag,
    set_prop,
)

BAUD_PRESETS = (
    9600,
    19200,
    38400,
    57600,
    115200,
    230400,
    460800,
    921600,
    1000000,
    2000000,
)


class SerialPage(ScrollPage):
    serial_config_changed = Signal(int)
    toast_requested = Signal(str, str)

    def __init__(self, network: NetworkSession) -> None:
        super().__init__()
        self.network = network
        self._connected = False
        self._buffer = bytearray()
        self._com_ports: list[str] = []
        self._rendering = False

        # ------------------------------------------------------- terminal card
        trailing = QWidget()
        trailing_layout = QHBoxLayout(trailing)
        trailing_layout.setContentsMargins(0, 0, 0, 0)
        trailing_layout.setSpacing(7)
        self.rx_tag = make_tag("RX 0 B", "info")
        self.tx_tag = make_tag("TX 0 B", "neutral")
        self.clear_button = QPushButton("清空")
        self.clear_button.setProperty("kind", "ghost")
        self.clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_button.clicked.connect(self._clear_terminal)
        trailing_layout.addWidget(self.rx_tag)
        trailing_layout.addWidget(self.tx_tag)
        trailing_layout.addWidget(self.clear_button)

        terminal_card, terminal_layout = make_card(
            "无线串口终端",
            "与目标单片机全双工透传；波特率变更会实时同步到 ESP32-S3 硬件 UART",
            trailing=trailing,
            spacing=11,
        )

        controls = QHBoxLayout()
        controls.setSpacing(9)
        controls.addWidget(label("波特率", "caption"))
        self.baud_combo = QComboBox()
        for baud in BAUD_PRESETS:
            self.baud_combo.addItem(str(baud), baud)
        self.baud_combo.setCurrentText("115200")
        self.baud_combo.setFixedWidth(112)
        self.baud_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.baud_combo.activated.connect(self._apply_serial_config)
        controls.addWidget(self.baud_combo)

        controls.addSpacing(4)
        controls.addWidget(label("校验", "caption"))
        self.parity_combo = QComboBox()
        self.parity_combo.addItem("无校验 (N)", 0)
        self.parity_combo.addItem("奇校验 (O)", 1)
        self.parity_combo.addItem("偶校验 (E)", 2)
        self.parity_combo.setFixedWidth(118)
        self.parity_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.parity_combo.activated.connect(self._apply_serial_config)
        controls.addWidget(self.parity_combo)

        controls.addSpacing(4)
        controls.addWidget(label("停止位", "caption"))
        self.stop_combo = QComboBox()
        self.stop_combo.addItem("1 位", 1)
        self.stop_combo.addItem("2 位", 2)
        self.stop_combo.setFixedWidth(82)
        self.stop_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_combo.activated.connect(self._apply_serial_config)
        controls.addWidget(self.stop_combo)
        controls.addSpacing(10)

        self.hex_view_check = QCheckBox("HEX 显示")
        self.hex_view_check.toggled.connect(self._view_options_changed)
        controls.addWidget(self.hex_view_check)
        self.timestamp_check = QCheckBox("时间戳")
        self.timestamp_check.setChecked(True)
        self.timestamp_check.toggled.connect(self._view_options_changed)
        controls.addWidget(self.timestamp_check)
        self.autoscroll_check = QCheckBox("自动滚屏")
        self.autoscroll_check.setChecked(True)
        self.autoscroll_check.toggled.connect(self._view_options_changed)
        controls.addWidget(self.autoscroll_check)
        controls.addStretch(1)
        terminal_layout.addLayout(controls)

        self.terminal = QPlainTextEdit()
        self.terminal.setObjectName("Terminal")
        self.terminal.setReadOnly(True)
        self.terminal.setPlaceholderText(
            "连接设备后，串口收到的数据会显示在这里…\n可在上方切换 HEX 显示与时间戳。"
        )
        self.terminal.setMinimumHeight(285)
        self.terminal.setMaximumHeight(430)
        terminal_layout.addWidget(self.terminal, 1)

        send_row = QHBoxLayout()
        send_row.setSpacing(9)
        self.hex_send_check = QCheckBox("HEX 发送")
        self.hex_send_check.toggled.connect(self._hex_send_toggled)
        send_row.addWidget(self.hex_send_check)
        self.append_newline_check = QCheckBox("追加换行")
        self.append_newline_check.setChecked(True)
        self.append_newline_check.setToolTip("文本发送时在末尾追加 CRLF（\\r\\n）")
        send_row.addWidget(self.append_newline_check)
        self.send_edit = QLineEdit()
        self.send_edit.setPlaceholderText("输入要发送给目标单片机的文本…")
        self.send_edit.setClearButtonEnabled(True)
        self.send_edit.returnPressed.connect(self._send)
        send_row.addWidget(self.send_edit, 1)
        self.send_button = QPushButton("发送")
        self.send_button.setProperty("kind", "primary")
        self.send_button.setMinimumWidth(78)
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.clicked.connect(self._send)
        send_row.addWidget(self.send_button)
        terminal_layout.addLayout(send_row)
        self.send_feedback = label("", "feedback", wrap=True)
        terminal_layout.addWidget(self.send_feedback)
        self.body.addWidget(terminal_card)

        # ---------------------------------------------------------- bridge card
        bridge_card, bridge_layout = make_card(
            "本地串口桥接",
            "把无线串口共享给其他上位机、脚本或虚拟串口工具",
            spacing=12,
        )
        bridges = QHBoxLayout()
        bridges.setSpacing(14)

        tcp_frame = QFrame()
        tcp_frame.setProperty("soft", True)
        tcp_layout = QVBoxLayout(tcp_frame)
        tcp_layout.setContentsMargins(16, 14, 16, 14)
        tcp_layout.setSpacing(7)
        tcp_top = QHBoxLayout()
        tcp_top.addWidget(label("零驱动 TCP 串口", "value"))
        tcp_top.addStretch(1)
        tcp_top.addWidget(make_tag("127.0.0.1:3242", "info"))
        tcp_layout.addLayout(tcp_top)
        tcp_layout.addWidget(
            label(
                "其他程序连接此 TCP 地址即可收发无线串口数据，无需安装虚拟串口驱动。",
                "caption",
                wrap=True,
            )
        )
        tcp_controls = QHBoxLayout()
        tcp_controls.setSpacing(8)
        self.tcp_check = QCheckBox("启用本地 TCP 串口")
        self.tcp_check.toggled.connect(self._toggle_tcp)
        tcp_controls.addWidget(self.tcp_check)
        tcp_controls.addStretch(1)
        self.copy_tcp_button = QPushButton("复制地址")
        self.copy_tcp_button.setProperty("kind", "ghost")
        self.copy_tcp_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_tcp_button.clicked.connect(self._copy_tcp_address)
        tcp_controls.addWidget(self.copy_tcp_button)
        tcp_layout.addLayout(tcp_controls)
        self.tcp_state_label = label("未启用", "feedback")
        tcp_layout.addWidget(self.tcp_state_label)
        tcp_layout.addStretch(1)
        bridges.addWidget(tcp_frame, 1)

        com_frame = QFrame()
        com_frame.setProperty("soft", True)
        com_layout = QVBoxLayout(com_frame)
        com_layout.setContentsMargins(16, 14, 16, 14)
        com_layout.setSpacing(7)
        com_top = QHBoxLayout()
        com_top.addWidget(label("虚拟 COM 桥接", "value"))
        com_top.addStretch(1)
        com_top.addWidget(make_tag("8N1", "neutral"))
        com_layout.addLayout(com_top)
        com_layout.addWidget(
            label(
                "先创建一对虚拟 COM 端口，再把其中一端绑定到这里，另一端交给串口工具使用。",
                "caption",
                wrap=True,
            )
        )
        com_controls = QHBoxLayout()
        com_controls.setSpacing(7)
        self.com_combo = QComboBox()
        self.com_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        com_controls.addWidget(self.com_combo, 1)
        self.refresh_com_button = QPushButton("刷新")
        self.refresh_com_button.setProperty("kind", "ghost")
        self.refresh_com_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_com_button.clicked.connect(self.refresh_com_ports)
        com_controls.addWidget(self.refresh_com_button)
        self.com_button = QPushButton("开启桥接")
        self.com_button.setProperty("kind", "soft")
        self.com_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.com_button.clicked.connect(self._toggle_com)
        com_controls.addWidget(self.com_button)
        com_layout.addLayout(com_controls)
        self.com_state_label = label("未桥接", "feedback", wrap=True)
        com_layout.addWidget(self.com_state_label)
        com_layout.addStretch(1)
        bridges.addWidget(com_frame, 1)

        bridge_layout.addLayout(bridges)
        self.body.addWidget(bridge_card)
        self.body.addStretch(1)

        self._connection_widgets: list[QWidget] = [
            self.baud_combo,
            self.parity_combo,
            self.stop_combo,
            self.hex_send_check,
            self.append_newline_check,
            self.send_edit,
            self.send_button,
            self.tcp_check,
            self.com_combo,
            self.refresh_com_button,
            self.com_button,
        ]
        self.refresh_com_ports()
        self._set_connected_widgets(False)
        self._update_bridge_texts()
        self._update_counters()

    # --------------------------------------------------------------- connection
    def set_connected(self, connected: bool, _device=None) -> None:
        was_connected = self._connected
        self._connected = connected
        if was_connected and not connected:
            self._stop_bridges()
        self._set_connected_widgets(connected)
        self.send_feedback.setText("")
        set_prop(self.send_feedback, "tone", "error")
        if connected:
            self.send_edit.setFocus()
        self._update_bridge_texts()

    def _set_connected_widgets(self, connected: bool) -> None:
        for widget in self._connection_widgets:
            widget.setEnabled(connected)
        self.append_newline_check.setEnabled(
            connected and not self.hex_send_check.isChecked()
        )
        self.send_edit.setPlaceholderText(
            "输入要发送给目标单片机的文本…"
            if not self.hex_send_check.isChecked()
            else "输入十六进制字节，例如 AA 55 01 02…"
        )

    def current_baud(self) -> int:
        data = self.baud_combo.currentData()
        try:
            return int(data)
        except (TypeError, ValueError):
            return 115200

    def get_serial_config(self) -> tuple[int, int, int, int]:
        return (
            self.current_baud(),
            8,
            int(self.parity_combo.currentData() or 0),
            int(self.stop_combo.currentData() or 1),
        )

    def _apply_serial_config(self, *_args) -> None:
        if not self._connected:
            return
        baud, data_bits, parity, stop_bits = self.get_serial_config()
        if self.network.apply_serial_config(baud, data_bits, parity, stop_bits):
            self.serial_config_changed.emit(baud)
        else:
            self.send_feedback.setText("串口参数同步失败，连接可能已断开")
            set_prop(self.send_feedback, "tone", "error")

    # --------------------------------------------------------------- incoming
    def poll_serial(self) -> None:
        chunk = self.network.drain_serial()
        if chunk:
            self._buffer.extend(chunk)
            if len(self._buffer) > 65536:
                del self._buffer[: len(self._buffer) - 65536]
            self._render_terminal()
        self._update_counters()

    def _format_text(self, raw: bytes) -> str:
        text = raw.decode("utf-8", errors="replace").replace("\r", "")
        chars = []
        for char in text:
            code = ord(char)
            if char in "\n\t" or code >= 32:
                chars.append(char)
            else:
                chars.append("·")
        return "".join(chars)

    def _render_terminal(self) -> None:
        if self._rendering:
            return
        self._rendering = True
        try:
            raw = bytes(self._buffer)
            if not raw:
                self.terminal.clear()
                return
            prefix = time.strftime("[%H:%M:%S] ")
            if self.hex_view_check.isChecked():
                lines = [
                    " ".join(f"{byte:02X}" for byte in raw[offset : offset + 16])
                    for offset in range(0, len(raw), 16)
                ]
                if self.timestamp_check.isChecked():
                    text = "\n".join(prefix + line for line in lines)
                else:
                    text = "\n".join(lines)
            else:
                text = self._format_text(raw)
                if self.timestamp_check.isChecked():
                    lines = text.split("\n")
                    rendered = []
                    for index, line in enumerate(lines):
                        if index == len(lines) - 1 and line == "" and text.endswith("\n"):
                            rendered.append("")
                        else:
                            rendered.append(prefix + line)
                    text = "\n".join(rendered)
            self.terminal.setPlainText(text)
            if self.autoscroll_check.isChecked():
                bar = self.terminal.verticalScrollBar()
                if bar is not None:
                    bar.setValue(bar.maximum())
        finally:
            self._rendering = False

    def _view_options_changed(self, *_args) -> None:
        self._render_terminal()

    def _update_counters(self) -> None:
        self.rx_tag.setText(f"RX {human_bytes(self.network.rx_total)}")
        self.tx_tag.setText(f"TX {human_bytes(self.network.tx_total)}")

    def _clear_terminal(self) -> None:
        self._buffer.clear()
        self.terminal.clear()
        self.network.reset_serial_counters()
        self._update_counters()

    # --------------------------------------------------------------- send data
    def _hex_send_toggled(self, checked: bool) -> None:
        self.append_newline_check.setEnabled(self._connected and not checked)
        self.send_edit.setPlaceholderText(
            "输入十六进制字节，例如 AA 55 01 02…"
            if checked
            else "输入要发送给目标单片机的文本…"
        )
        self.send_feedback.setText("")

    def _send(self) -> None:
        if not self._connected:
            return
        text = self.send_edit.text()
        if self.hex_send_check.isChecked():
            try:
                payload = parse_hex_input(text)
            except ProtocolError as exc:
                self.send_feedback.setText(str(exc))
                set_prop(self.send_feedback, "tone", "error")
                return
            if not payload:
                self.send_feedback.setText("请输入要发送的十六进制字节，例如 AA 55 01 02")
                set_prop(self.send_feedback, "tone", "error")
                return
        else:
            payload = text.encode("utf-8")
            if self.append_newline_check.isChecked():
                payload += b"\r\n"
            if not payload:
                return
        if self.network.send_serial_bytes(payload):
            self.send_feedback.setText("")
            self._update_counters()
        else:
            self.send_feedback.setText("发送失败：设备连接可能已断开")
            set_prop(self.send_feedback, "tone", "error")

    # --------------------------------------------------------------- TCP bridge
    def _toggle_tcp(self, checked: bool) -> None:
        if checked:
            if not self._connected:
                self._set_tcp_checked(False)
                return
            try:
                self.network.start_local_tcp_server(WLE_LOCAL_TCP_SERIAL_PORT)
            except NetworkError as exc:
                self._set_tcp_checked(False)
                self.tcp_state_label.setText(str(exc))
                set_prop(self.tcp_state_label, "tone", "error")
                self.toast_requested.emit("本地 TCP 串口启动失败", "error")
                return
            self.tcp_state_label.setText("监听中：其他程序可连接 127.0.0.1:3242")
            set_prop(self.tcp_state_label, "tone", "success")
            self.toast_requested.emit("已开启 127.0.0.1:3242 本地串口透传", "success")
        else:
            self.network.stop_local_tcp_server()
            self.tcp_state_label.setText("未启用")
            set_prop(self.tcp_state_label, "tone", "info")
        self._update_bridge_texts()

    def _set_tcp_checked(self, checked: bool) -> None:
        with QSignalBlocker(self.tcp_check):
            self.tcp_check.setChecked(checked)

    def _copy_tcp_address(self) -> None:
        address = f"127.0.0.1:{WLE_LOCAL_TCP_SERIAL_PORT}"
        QGuiApplication.clipboard().setText(address)
        self.toast_requested.emit(f"已复制 {address}", "info")

    # --------------------------------------------------------------- COM bridge
    def refresh_com_ports(self) -> None:
        previous = self.com_combo.currentData()
        self._com_ports = list_system_com_ports()
        with QSignalBlocker(self.com_combo):
            self.com_combo.clear()
            if self._com_ports:
                for port in self._com_ports:
                    self.com_combo.addItem(port, port)
                index = self.com_combo.findData(previous)
                if index >= 0:
                    self.com_combo.setCurrentIndex(index)
            else:
                self.com_combo.addItem("未检测到 COM 端口", None)
        self._update_bridge_texts()

    def _toggle_com(self) -> None:
        if self.network.com_bridge_running:
            self.network.stop_com_bridge()
            self.com_state_label.setText("未桥接")
            set_prop(self.com_state_label, "tone", "info")
        else:
            if not self._connected:
                return
            port = self.com_combo.currentData()
            if not port:
                self.com_state_label.setText("未检测到可用的 COM 端口")
                set_prop(self.com_state_label, "tone", "warning")
                return
            try:
                self.network.start_com_bridge(str(port))
            except NetworkError as exc:
                self.com_state_label.setText(str(exc))
                set_prop(self.com_state_label, "tone", "error")
                self.toast_requested.emit("虚拟 COM 桥接启动失败", "error")
            else:
                self.com_state_label.setText(
                    f"已桥接至 {port} · {self.current_baud()} 8N1"
                )
                set_prop(self.com_state_label, "tone", "success")
                self.toast_requested.emit(f"已桥接无线串口到 {port}", "success")
        self._update_bridge_texts()

    def _update_bridge_texts(self) -> None:
        tcp_running = self.network.local_tcp_running
        if not self.tcp_check.isChecked() and tcp_running:
            self._set_tcp_checked(True)
        elif self.tcp_check.isChecked() and not tcp_running:
            self._set_tcp_checked(False)
            self.tcp_state_label.setText("未启用")
            set_prop(self.tcp_state_label, "tone", "info")

        com_running = self.network.com_bridge_running
        if com_running:
            self.com_button.setText("断开桥接")
            active = self.network.active_com_port
            if active:
                self.com_state_label.setText(
                    f"已桥接至 {active} · {self.current_baud()} 8N1"
                )
                set_prop(self.com_state_label, "tone", "success")
        else:
            self.com_button.setText("开启桥接")
            if self.com_state_label.property("tone") == "success":
                self.com_state_label.setText("未桥接")
                set_prop(self.com_state_label, "tone", "info")
            self.com_button.setEnabled(
                bool(self._connected and self.com_combo.currentData())
            )
        self.refresh_com_button.setEnabled(self._connected)
        self.copy_tcp_button.setEnabled(True)

    def _stop_bridges(self) -> None:
        if self.network.local_tcp_running or self.tcp_check.isChecked():
            self.network.stop_local_tcp_server()
            self._set_tcp_checked(False)
        self.tcp_state_label.setText("未启用")
        set_prop(self.tcp_state_label, "tone", "info")
        if self.network.com_bridge_running:
            self.network.stop_com_bridge()
        self.com_state_label.setText("未桥接")
        set_prop(self.com_state_label, "tone", "info")
        self._update_bridge_texts()

    def shutdown_bridges(self) -> None:
        self._stop_bridges()
