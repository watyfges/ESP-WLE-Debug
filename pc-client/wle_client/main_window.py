from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSize, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import (
    QCloseEvent,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QIcon,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .flash import FlashJob, execute_wireless_flash_job
from .icons import icon
from .keil import auto_detect_root, update_fallback_target
from .network import NetworkSession
from .pages.chip import ChipPage
from .pages.devices import DevicesPage
from .pages.firmware import FirmwarePage
from .pages.keil_page import KeilPage
from .pages.overview import OverviewPage
from .pages.serial import SerialPage
from .pages.wiring import WiringPage
from .protocol import DeviceInfo
from .resources import asset_path
from .swd import SwdClient, SwdError, TargetChipInfo
from .tasks import Task
from .version import APP_TITLE, APP_VERSION
from .widgets import ScrollPage, Toast, label, set_prop

PAGE_INFO: dict[str, tuple[str, str]] = {
    "overview": ("概览", "无线调试工作台 · 状态总览与快捷入口"),
    "devices": ("设备连接", "搜索局域网内的 ESP-WLE 设备并建立独占会话"),
    "chip": ("芯片调试", "通过 SWD 识别目标芯片、查看容量与唯一标识"),
    "firmware": ("固件烧录", "无线烧录 Intel HEX / BIN，并回读校验"),
    "serial": ("串口终端", "无线 UART 透传、TCP 串口与虚拟 COM 桥接"),
    "keil": ("Keil 接入", "将 ESP-WLE-Debug 注册到 Keil MDK 并查看实时遥测"),
    "wiring": ("接线图", "ESP32-S3 与 ESP8266 硬件引脚图及接线说明"),
}

NAV_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("overview", "概览", "dashboard"),
    ("devices", "设备连接", "wifi"),
    ("chip", "芯片调试", "chip"),
    ("firmware", "固件烧录", "upload"),
    ("serial", "串口终端", "terminal"),
    ("keil", "Keil 接入", "tool"),
    ("wiring", "接线图", "wiring"),
)

_COLOR_NAV_MUTED = "#7B8AA0"
_COLOR_NAV_ACTIVE = "#2563EB"


class MainWindow(QMainWindow):
    def __init__(self, *, auto_scan: bool = True, use_shared_memory: bool = True) -> None:
        super().__init__()
        self._auto_scan = auto_scan
        self._closing = False
        self._scanning = False
        self._connecting = False
        self._inspecting = False
        self._flashing = False
        self._last_rssi = -999
        self._tick = 0
        self._current_page = "overview"
        self._tasks: set[Task] = set()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(4)
        self._flash_job: FlashJob | None = None

        self.network = NetworkSession(use_shared_memory=use_shared_memory)
        self.current_device: DeviceInfo | None = None
        self.devices: list[DeviceInfo] = []
        self.chip_info = TargetChipInfo()

        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(1080, 700)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(
                max(1080, min(1380, available.width() - 48)),
                max(700, min(880, available.height() - 48)),
            )
        else:  # pragma: no cover - only for unusual headless platforms
            self.resize(1380, 880)
        self.setAcceptDrops(True)
        app_icon = asset_path("app.ico")
        if app_icon.exists():
            self.setWindowIcon(QIcon(str(app_icon)))

        self._build_ui()
        self._connect_signals()
        self._init_timers()
        self._set_connected_state(False)
        self.set_page("overview")

        if auto_scan:
            QTimer.singleShot(180, self._startup)

    # ----------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("AppRoot")
        self.setCentralWidget(root)
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ----------------------------------------------------------- sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(236)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(16, 22, 16, 16)
        side_layout.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(6, 0, 0, 0)
        brand_row.setSpacing(10)
        mark = QFrame()
        mark.setObjectName("BrandMark")
        mark.setFixedSize(40, 40)
        mark_layout = QVBoxLayout(mark)
        mark_layout.setContentsMargins(0, 0, 0, 0)
        mark_text = QLabel("W")
        mark_text.setObjectName("BrandMarkText")
        mark_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark_layout.addWidget(mark_text)
        brand_row.addWidget(mark)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        brand_title = QLabel("ESP-WLE")
        brand_title.setObjectName("BrandTitle")
        brand_subtitle = QLabel("WIRELESS DEBUG")
        brand_subtitle.setObjectName("BrandSubtitle")
        brand_text.addWidget(brand_title)
        brand_text.addWidget(brand_subtitle)
        brand_row.addLayout(brand_text)
        brand_row.addStretch(1)
        side_layout.addLayout(brand_row)
        side_layout.addSpacing(22)

        section_label = QLabel("工作台")
        section_label.setObjectName("SidebarSection")
        side_layout.addWidget(section_label)
        side_layout.addSpacing(2)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        for key, title, icon_name in NAV_ITEMS:
            button = QPushButton(title)
            button.setObjectName("NavButton")
            button.setCheckable(True)
            button.setFixedHeight(42)
            button.setIconSize(QSize(20, 20))
            button.setIcon(icon(icon_name, _COLOR_NAV_MUTED, 20))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda checked=False, page_key=key: self.set_page(page_key)
            )
            self.nav_group.addButton(button)
            self.nav_buttons[key] = button
            side_layout.addWidget(button)
        self._nav_icons = {
            key: icon_name for key, _title, icon_name in NAV_ITEMS
        }
        side_layout.addStretch(1)

        status_card = QFrame()
        status_card.setObjectName("SideCard")
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(12, 10, 12, 11)
        status_layout.setSpacing(3)
        status_title = QLabel("当前连接")
        status_title.setObjectName("SideCardTitle")
        self.side_name = QLabel("未连接")
        self.side_name.setObjectName("SideCardValue")
        self.side_name.setTextFormat(Qt.TextFormat.PlainText)
        self.side_detail = QLabel("等待搜索设备")
        self.side_detail.setObjectName("SideCardHint")
        self.side_detail.setTextFormat(Qt.TextFormat.PlainText)
        self.side_detail.setWordWrap(True)
        status_layout.addWidget(status_title)
        status_layout.addWidget(self.side_name)
        status_layout.addWidget(self.side_detail)
        side_layout.addWidget(status_card)
        side_layout.addSpacing(8)

        footer = QLabel(f"v{APP_VERSION} · Python 客户端")
        footer.setObjectName("SidebarFooter")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side_layout.addWidget(footer)
        root_layout.addWidget(sidebar)

        side_line = QFrame()
        side_line.setObjectName("SidebarLine")
        side_line.setFixedWidth(1)
        root_layout.addWidget(side_line)

        # ----------------------------------------------------------- content
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        header = QWidget()
        header.setObjectName("Header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(30, 21, 30, 11)
        header_layout.setSpacing(12)
        title_block = QVBoxLayout()
        title_block.setSpacing(3)
        self.page_title = label("概览", "pageTitle")
        self.page_subtitle = label("", "pageSubtitle")
        title_block.addWidget(self.page_title)
        title_block.addWidget(self.page_subtitle)
        header_layout.addLayout(title_block, 1)
        self.connection_pill = QPushButton("● 未连接")
        self.connection_pill.setObjectName("ConnectionPill")
        self.connection_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.connection_pill.setToolTip("点击前往设备连接页")
        self.connection_pill.clicked.connect(lambda: self.set_page("devices"))
        header_layout.addWidget(self.connection_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        content_layout.addWidget(header)

        self.stack = QStackedWidget()
        self.pages: dict[str, ScrollPage] = {}
        self.pages["overview"] = OverviewPage()
        self.pages["devices"] = DevicesPage()
        self.pages["chip"] = ChipPage()
        self.pages["firmware"] = FirmwarePage()
        self.pages["serial"] = SerialPage(self.network)
        self.pages["keil"] = KeilPage(self.network, auto_detect_root())
        self.pages["wiring"] = WiringPage()
        for key, _title, _icon in NAV_ITEMS:
            self.stack.addWidget(self.pages[key])
        content_layout.addWidget(self.stack, 1)
        root_layout.addWidget(content, 1)

        self.overview_page: OverviewPage = self.pages["overview"]  # type: ignore[assignment]
        self.devices_page: DevicesPage = self.pages["devices"]  # type: ignore[assignment]
        self.chip_page: ChipPage = self.pages["chip"]  # type: ignore[assignment]
        self.firmware_page: FirmwarePage = self.pages["firmware"]  # type: ignore[assignment]
        self.serial_page: SerialPage = self.pages["serial"]  # type: ignore[assignment]
        self.keil_page: KeilPage = self.pages["keil"]  # type: ignore[assignment]
        self.wiring_page: WiringPage = self.pages["wiring"]  # type: ignore[assignment]
        self.toast = Toast(self)

    def _connect_signals(self) -> None:
        self.overview_page.navigate_requested.connect(self.set_page)
        self.overview_page.scan_requested.connect(self._overview_scan)
        self.devices_page.scan_requested.connect(self.start_scan)
        self.devices_page.connect_requested.connect(self._connect_device)
        self.devices_page.manual_connect_requested.connect(self._connect_manual)
        self.devices_page.disconnect_requested.connect(self.disconnect_device)
        self.devices_page.portal_requested.connect(self._open_device_portal)
        self.chip_page.inspect_requested.connect(self._inspect_target)
        self.chip_page.reset_requested.connect(self._reset_target)
        self.chip_page.wiring_requested.connect(lambda: self.set_page("wiring"))
        self.firmware_page.flash_requested.connect(self._start_flash)
        self.firmware_page.toast_requested.connect(self.show_toast)
        self.firmware_page.swd_clock_changed.connect(self._sync_keil_swd_clock_cap)
        self.serial_page.toast_requested.connect(self.show_toast)
        self.serial_page.serial_config_changed.connect(self._serial_baud_changed)
        self.keil_page.toast_requested.connect(self.show_toast)
        self.keil_page.root_changed.connect(self._on_keil_root_changed)

    def _init_timers(self) -> None:
        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(80)
        self._ui_timer.timeout.connect(self._poll_background)
        self._ui_timer.start()
        self._keil_timer = QTimer(self)
        self._keil_timer.setInterval(500)
        self._keil_timer.timeout.connect(self._poll_keil)
        self._keil_timer.start()

    # ------------------------------------------------------------- navigation
    def set_page(self, key: str) -> None:
        if key not in self.pages:
            return
        self._current_page = key
        self.stack.setCurrentWidget(self.pages[key])
        title, subtitle = PAGE_INFO[key]
        self.page_title.setText(title)
        self.page_subtitle.setText(subtitle)
        for page_key, button in self.nav_buttons.items():
            active = page_key == key
            button.setChecked(active)
            icon_name = self._nav_icons[page_key]
            button.setIcon(
                icon(
                    icon_name,
                    _COLOR_NAV_ACTIVE if active else _COLOR_NAV_MUTED,
                    20,
                )
            )
        self.pages[key].scroll.verticalScrollBar().setValue(0)

    def _overview_scan(self) -> None:
        self.set_page("devices")
        self.start_scan()

    def _startup(self) -> None:
        if self._closing:
            return
        self._scan_flms(self.keil_page.root)
        self.start_scan()

    def _on_keil_root_changed(self, root: str) -> None:
        self._scan_flms(root)

    # ------------------------------------------------------------ task helpers
    def _run_task(
        self,
        function: Callable[[], object],
        on_success: Callable[[object], None],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        if self._closing:
            return
        task = Task(function)
        self._tasks.add(task)

        def succeeded(result: object) -> None:
            self._tasks.discard(task)
            if not self._closing:
                on_success(result)

        def failed(message: str) -> None:
            self._tasks.discard(task)
            if self._closing:
                return
            if on_error is not None:
                on_error(message)
            else:
                self.show_toast(message, "error")

        task.signals.succeeded.connect(succeeded)
        task.signals.failed.connect(failed)
        self._pool.start(task)

    def show_toast(self, message: str, tone: str = "info") -> None:
        self.toast.show_message(message, tone)

    # ------------------------------------------------------------------- scan
    def start_scan(self) -> None:
        if self._scanning or self._closing:
            return
        self._scanning = True
        self.overview_page.scan_button.setEnabled(False)
        self.overview_page.scan_button.setText("正在扫描…")
        self.devices_page.set_scanning(True)
        self.devices_page.show_scanning_empty()
        self._run_task(
            lambda: self.network.discover(700),
            self._on_scan_success,
            self._on_scan_error,
        )

    def _finish_scan_ui(self) -> None:
        self._scanning = False
        self.overview_page.scan_button.setEnabled(True)
        self.overview_page.scan_button.setText("搜索局域网设备")
        self.devices_page.set_scanning(False)

    def _on_scan_success(self, result: object) -> None:
        self._finish_scan_ui()
        devices = list(result) if isinstance(result, (list, tuple)) else []
        self.devices = devices
        self.devices_page.set_devices(devices)
        self.devices_page.set_connected(
            self.current_device, self.network.live_rssi
        )
        if devices:
            self.devices_page.set_scan_message(
                f"扫描完成，发现 {len(devices)} 台无线调试器", "success"
            )
        else:
            self.devices_page.set_scan_message(
                "未发现设备：请确认 ESP32-S3 已配网且与电脑处于同一 Wi-Fi，或手动输入 IP。",
                "warning",
            )

    def _on_scan_error(self, message: str) -> None:
        self._finish_scan_ui()
        self.devices = []
        self.devices_page.set_devices([])
        self.devices_page.set_scan_message(f"扫描失败：{message}", "error")
        self.show_toast("局域网扫描失败", "error")

    # ---------------------------------------------------------------- connect
    def _open_device_portal(self) -> None:
        device = self.current_device
        if device is None:
            return
        if "8266" in device.fw_version.upper():
            url = f"http://{device.ip}:3240/"
        else:
            url = f"http://{device.ip}/"
        QDesktopServices.openUrl(QUrl(url))
        self.show_toast(f"已在浏览器打开管理后台：{url}", "info")

    def _connect_manual(self, ip: str) -> None:
        self._connect_device(
            DeviceInfo(
                device_name="ESP-WLE-Direct",
                ip=ip,
                dap_port=3240,
                uart_port=3241,
            )
        )

    def _connect_device(self, device: DeviceInfo) -> None:
        if self._closing or self._connecting:
            return
        if self._flashing:
            self.show_toast("固件正在烧录中，请等待完成", "warning")
            return
        if self._inspecting:
            self.show_toast("正在识别目标芯片，请稍候", "warning")
            return
        if self.network.connected:
            self.show_toast("当前已有连接，请先断开后再连接新设备", "warning")
            return
        self._connecting = True
        self.devices_page.set_manual_feedback(
            f"正在连接 {device.ip} 并申请独占会话…", "info"
        )
        self._refresh_control_states()
        target = device
        self._run_task(
            lambda: self.network.connect_device(target),
            self._on_connect_success,
            self._on_connect_error,
        )

    def _on_connect_success(self, result: object) -> None:
        self._connecting = False
        device = result if isinstance(result, DeviceInfo) else self.network.current_device
        if device is None:
            self._on_connect_error("连接成功但未获取到设备信息")
            return
        self._set_connected_state(True, device)
        self.devices_page.set_manual_feedback("连接成功，已获取独占会话", "success")
        self.devices_page.set_scan_message(
            f"已连接到 {device.device_name} · {device.ip}", "success"
        )
        self._update_fallback_target(device)
        self._sync_keil_swd_clock_cap()
        baud, data_bits, parity, stop_bits = self.serial_page.get_serial_config()
        if not self.network.apply_serial_config(baud, data_bits, parity, stop_bits):
            self.show_toast("已连接，但串口参数同步失败", "warning")
        self.show_toast(f"已连接到 {device.device_name}", "success")
        self._refresh_control_states()
        self._inspect_target()

    def _on_connect_error(self, message: str) -> None:
        self._connecting = False
        self.devices_page.set_manual_feedback(message, "error")
        self.devices_page.set_scan_message(message, "error")
        self._refresh_control_states()
        self.show_toast("连接失败，请查看设备页提示", "error")

    def disconnect_device(self) -> None:
        if self._flashing:
            self.show_toast("固件正在烧录中，请等待完成后再断开", "warning")
            return
        if self._connecting or self._inspecting:
            self.show_toast("操作进行中，请稍候再断开连接", "warning")
            return
        if not self.network.connected and self.current_device is None:
            return
        self.network.disconnect_device()
        self._set_connected_state(False)
        self._update_fallback_target(None)
        self.devices_page.set_manual_feedback(
            "默认使用 3241 端口（控制 / UART 复用）", "info"
        )
        self.devices_page.set_scan_message(
            "已断开连接，服务器已释放独占锁", "success"
        )
        self.show_toast("已断开连接，独占锁已释放", "info")

    def _handle_unexpected_disconnect(self) -> None:
        if self.current_device is None or self._closing:
            return
        self.network.disconnect_device()
        self._set_connected_state(False)
        self._update_fallback_target(None)
        self.devices_page.set_scan_message(
            "与设备的连接已断开，独占锁已释放", "warning"
        )
        self.show_toast("与设备的连接意外断开", "warning")

    def _set_connected_state(
        self, connected: bool, device: DeviceInfo | None = None
    ) -> None:
        self.current_device = device if connected else None
        self._last_rssi = self.network.live_rssi if connected else -999
        self.chip_info = TargetChipInfo()

        if connected and device is not None:
            fw_ver = device.fw_version.upper()
            if "8266" in fw_ver:
                self.wiring_page.select_board("esp01")
            elif "S3" in fw_ver:
                self.wiring_page.select_board("s3")
            self.devices_page.set_connected(device, self.network.live_rssi)
            self.chip_page.set_chip_info(self.chip_info)
            self.chip_page.set_connected(True)
            self.serial_page.set_connected(True, device)
            self.firmware_page.set_connected(True)
            self.overview_page.update_connection(
                True,
                device.device_name,
                device.ip,
                self.network.live_rssi,
                self.serial_page.current_baud(),
            )
            self.overview_page.update_chip(self.chip_info)
        else:
            self.devices_page.set_connected(None, 0)
            self.serial_page.set_connected(False)
            self.firmware_page.set_connected(False)
            self.chip_page.set_connected(False)
            self.overview_page.update_connection(False)
            self.overview_page.update_chip(self.chip_info)
        self._update_header()
        self._refresh_control_states()

    def _update_header(self) -> None:
        device = self.current_device
        connected = bool(device is not None and self.network.connected)
        if connected and device is not None:
            self.connection_pill.setText(f"● 已连接 · {device.device_name}")
            self.connection_pill.setToolTip(
                f"{device.ip} · 信号 {self.network.live_rssi} dBm · 点击管理连接"
            )
            self.side_name.setText(device.device_name)
            self.side_detail.setText(
                f"{device.ip}\n信号 {self.network.live_rssi} dBm · 独占会话"
            )
        else:
            self.connection_pill.setText("● 未连接")
            self.connection_pill.setToolTip("点击前往设备连接页")
            self.side_name.setText("未连接")
            self.side_detail.setText("等待搜索设备")
        set_prop(self.connection_pill, "connected", connected)

    def _refresh_control_states(self) -> None:
        self.devices_page.set_busy(
            self._connecting or self._inspecting or self._flashing
        )
        self.chip_page.set_busy(self._connecting or self._flashing)
        self.firmware_page.set_busy(self._connecting or self._inspecting)

    def _update_fallback_target(self, device: DeviceInfo | None) -> None:
        if device is None:
            update_fallback_target(self.keil_page.root, "", 0, "")
        else:
            update_fallback_target(
                self.keil_page.root,
                device.ip,
                device.dap_port,
                device.device_name,
            )

    def _sync_keil_swd_clock_cap(self, _hz: int = 0) -> None:
        selected = self.firmware_page.current_swd_clock_hz()
        if selected > 0:
            cap_hz = selected
        elif self.chip_info.detected and self.chip_info.swd_clock_hz > 0:
            cap_hz = self.chip_info.swd_clock_hz
        else:
            cap_hz = 1_000_000
        self.network.set_swd_clock_cap_hz(cap_hz)

    def _serial_baud_changed(self, baud: int) -> None:
        self.overview_page.set_serial_baud(baud)

    # ----------------------------------------------------------- chip inspect
    def _inspect_target(self) -> None:
        if self._closing or self._inspecting or self._flashing or self._connecting:
            return
        device = self.current_device
        if device is None or not self.network.connected:
            self.show_toast("请先连接 ESP-WLE 设备", "warning")
            return
        target = device
        clock_hz = self.firmware_page.current_swd_clock_hz()
        self._inspecting = True
        self.chip_page.set_inspecting(True)
        self._refresh_control_states()
        self._run_task(
            lambda: self._inspect_worker(target, clock_hz),
            self._on_inspect_success,
            self._on_inspect_error,
        )

    @staticmethod
    def _inspect_worker(device: DeviceInfo, clock_hz: int = 0) -> TargetChipInfo:
        swd = SwdClient()
        info = TargetChipInfo()
        try:
            swd.connect_tcp(device.ip, device.dap_port)
            info = swd.inspect_target_chip(clock_hz=clock_hz)
            try:
                swd.disconnect_swd()
            except Exception:
                pass
            return info
        except SwdError as exc:
            info = TargetChipInfo(status_msg=str(exc))
            return info
        finally:
            swd.close_tcp()

    def _on_inspect_success(self, result: object) -> None:
        if self.current_device is None or not self.network.connected:
            # The UART session dropped while the DAP inspection was running.
            self._inspecting = False
            self.chip_page.set_inspecting(False)
            self._refresh_control_states()
            return
        info = result if isinstance(result, TargetChipInfo) else TargetChipInfo(
            status_msg="芯片识别返回了无效结果"
        )
        self._inspecting = False
        self.chip_info = info
        self.chip_page.set_inspecting(False)
        self.chip_page.set_chip_info(info)
        self.overview_page.update_chip(info)
        self._sync_keil_swd_clock_cap()
        self._refresh_control_states()
        if info.detected:
            core_short = info.core_name.split(" (")[0]
            matched = False
            if info.flm_hint:
                matched = self.firmware_page.select_flm_by_hint(info.flm_hint)
            message = f"已识别目标芯片：{core_short}"
            if matched:
                message += "，并匹配 FLM 算法"
            self.show_toast(message, "success")
        else:
            self.show_toast("未识别到目标芯片，请查看芯片页提示", "error")

    def _on_inspect_error(self, message: str) -> None:
        if self.current_device is None or not self.network.connected:
            self._inspecting = False
            self.chip_page.set_inspecting(False)
            self._refresh_control_states()
            return
        self._inspecting = False
        info = TargetChipInfo(status_msg=message)
        self.chip_info = info
        self.chip_page.set_inspecting(False)
        self.chip_page.set_chip_info(info)
        self.overview_page.update_chip(info)
        self._sync_keil_swd_clock_cap()
        self._refresh_control_states()
        self.show_toast("芯片识别失败，请查看芯片页提示", "error")

    def _reset_target(self) -> None:
        if not self.network.connected or self._flashing or self._inspecting:
            return
        if self.network.trigger_target_reset():
            self.show_toast("已发送目标芯片硬件复位请求", "success")
        else:
            self.show_toast("复位请求发送失败，连接可能已断开", "error")

    # ------------------------------------------------------------- FLM scan
    def _scan_flms(self, root: str) -> None:
        from .firmware import scan_installed_flm_files

        if self._closing:
            return
        self._run_task(
            lambda: scan_installed_flm_files(root),
            self._on_flms_ready,
            lambda _message: None,
        )

    def _on_flms_ready(self, result: object) -> None:
        candidates = list(result) if isinstance(result, (list, tuple)) else []
        self.firmware_page.set_flm_candidates(candidates)  # type: ignore[arg-type]
        if self.chip_info.detected and self.chip_info.flm_hint:
            self.firmware_page.select_flm_by_hint(self.chip_info.flm_hint)

    # ---------------------------------------------------------------- flashing
    def _start_flash(self, payload: object) -> None:
        if self._closing or self._flashing:
            return
        if self._connecting or self._inspecting:
            self.show_toast("正在执行其他设备操作，请稍候", "warning")
            return
        device = self.current_device
        if device is None or not self.network.connected:
            self.show_toast("请先连接 ESP-WLE 设备", "warning")
            return
        if not isinstance(payload, dict):
            return
        self._flashing = True
        job = FlashJob()
        self._flash_job = job
        self.firmware_page.begin_flash_job()
        self.firmware_page.set_flashing(True)
        self._refresh_control_states()
        target = device
        firmware_path = str(payload["firmware_path"])
        flm_path = str(payload["flm_path"])
        base = int(payload["bin_base"])
        verify = bool(payload["verify"])
        reset = bool(payload["reset"])
        clock_hz = int(payload.get("clock_hz", 0))
        reset_before_flash = bool(payload.get("reset_before_flash", True))

        def work() -> bool:
            return execute_wireless_flash_job(
                target.ip,
                target.dap_port,
                firmware_path,
                flm_path,
                base,
                verify,
                reset,
                job,
                clock_hz=clock_hz,
                reset_before_flash=reset_before_flash,
            )

        self._run_task(work, self._on_flash_done, self._on_flash_error)

    def _on_flash_done(self, result: object) -> None:
        success = bool(result)
        if self._flash_job is not None:
            self.firmware_page.update_flash_job(self._flash_job.snapshot())
        self._flashing = False
        self.firmware_page.set_flashing(False)
        self._refresh_control_states()
        if success:
            self.show_toast("无线烧录成功，回读校验已完成", "success")
        else:
            self.show_toast("烧录失败，请查看固件页日志", "error")

    def _on_flash_error(self, message: str) -> None:
        if self._flash_job is not None:
            self._flash_job.add_log(f"[错误] {message}")
            self._flash_job.set_stage(
                f"[错误] {message}", float(self._flash_job.snapshot()["progress"])
            )
            self._flash_job.finish(False)
            self.firmware_page.update_flash_job(self._flash_job.snapshot())
        self._flashing = False
        self.firmware_page.set_flashing(False)
        self._refresh_control_states()
        self.show_toast("烧录任务发生异常", "error")

    # --------------------------------------------------------------- polling
    def _poll_background(self) -> None:
        if self._closing:
            return
        self.serial_page.poll_serial()
        self._tick += 1

        if self.current_device is not None and not self.network.connected:
            if not self._connecting:
                self._handle_unexpected_disconnect()
                return

        if self.current_device is not None and self.network.connected:
            rssi = self.network.live_rssi
            if rssi != self._last_rssi:
                self._last_rssi = rssi
                self.devices_page.set_rssi(rssi)
                self.overview_page.set_rssi(rssi)
                self._update_header()

        if self._flash_job is not None and (self._flashing or not self._flash_job.finished):
            self.firmware_page.update_flash_job(self._flash_job.snapshot())

    def _poll_keil(self) -> None:
        if not self._closing:
            self.keil_page.poll_telemetry()

    # -------------------------------------------------------------- drag & drop
    @staticmethod
    def _supported_drop(path: str) -> bool:
        return Path(path).suffix.lower() in (".hex", ".ihex", ".bin")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        mime = event.mimeData()
        if mime.hasUrls() and any(
            url.isLocalFile()
            and self._supported_drop(url.toLocalFile())
            and not self._flashing
            for url in mime.urls()
        ):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        mime = event.mimeData()
        if mime.hasUrls() and not self._flashing:
            for url in mime.urls():
                path = url.toLocalFile()
                if url.isLocalFile() and self._supported_drop(path):
                    event.acceptProposedAction()
                    self.set_page("firmware")
                    self.firmware_page.load_firmware(path)
                    return
        event.ignore()

    # ---------------------------------------------------------------- window
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast.reposition()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._flashing:
            QMessageBox.information(
                self,
                "正在烧录固件",
                "固件正在烧录中。为避免目标芯片停留在擦除状态，请等待烧录完成后再关闭窗口。",
            )
            event.ignore()
            return
        self._closing = True
        self._ui_timer.stop()
        self._keil_timer.stop()
        try:
            self.serial_page.shutdown_bridges()
        except Exception:
            pass
        try:
            self.network.shutdown()
        except Exception:
            pass
        self._pool.waitForDone(5000)
        self._tasks.clear()
        event.accept()
