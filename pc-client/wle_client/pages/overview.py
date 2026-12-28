from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ..icons import icon
from ..swd import TargetChipInfo
from ..widgets import (
    HeroArt,
    MetricTile,
    ScrollPage,
    divider,
    label,
    make_card,
)


class OverviewPage(ScrollPage):
    navigate_requested = Signal(str)
    scan_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._connected = False
        self._baud = 115200
        self._rssi = 0
        self._device_name = ""
        self._device_ip = ""

        # ------------------------------------------------------------- hero
        hero = QFrame()
        hero.setProperty("card", True)
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(28, 24, 20, 24)
        hero_layout.setSpacing(12)

        left = QVBoxLayout()
        left.setSpacing(9)
        left.addWidget(label("WIRELESS SWD DEBUGGER", "heroEyebrow"))
        hero_title = label("让无线调试，更简单一点。", "heroTitle")
        left.addWidget(hero_title)
        subtitle = label(
            "ESP-WLE-Debug 把 SWD 下载、芯片识别与串口透传带到局域网里。\n"
            "连接一次，其余工作都在这个白色工作台里完成。",
            "heroSubtitle",
            wrap=True,
        )
        subtitle.setMaximumWidth(650)
        left.addWidget(subtitle)
        left.addSpacing(6)
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.scan_button = QPushButton("搜索局域网设备")
        self.scan_button.setProperty("kind", "primary")
        self.scan_button.setIcon(icon("search", "#FFFFFF", 18))
        self.scan_button.setIconSize(QSize(18, 18))
        self.scan_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scan_button.clicked.connect(self.scan_requested.emit)
        actions.addWidget(self.scan_button)
        view_button = QPushButton("查看设备连接")
        view_button.setProperty("kind", "soft")
        view_button.setIcon(icon("arrow", "#1D4ED8", 16))
        view_button.setIconSize(QSize(16, 16))
        view_button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        view_button.setCursor(Qt.CursorShape.PointingHandCursor)
        view_button.clicked.connect(lambda: self.navigate_requested.emit("devices"))
        actions.addWidget(view_button)
        actions.addStretch(1)
        left.addLayout(actions)
        left.addStretch(1)
        hero_layout.addLayout(left, 1)
        hero_layout.addWidget(HeroArt(), 0, Qt.AlignmentFlag.AlignVCenter)
        self.body.addWidget(hero)

        # ---------------------------------------------------------- metrics
        metrics = QHBoxLayout()
        metrics.setSpacing(14)
        self.connection_tile = MetricTile("连接状态", "未连接", "等待发现 ESP-WLE 设备")
        self.signal_tile = MetricTile("无线信号", "-- dBm", "连接后由心跳实时更新")
        self.chip_tile = MetricTile("目标芯片", "未识别", "连接设备后自动探测")
        self.session_tile = MetricTile("当前会话", "空闲", "SWD 4 MHz · UART 115200")
        for tile in (self.connection_tile, self.signal_tile, self.chip_tile, self.session_tile):
            metrics.addWidget(tile, 1)
        self.body.addLayout(metrics)

        # --------------------------------------------------------- workbench
        lower = QHBoxLayout()
        lower.setSpacing(18)

        quick_card, quick_layout = make_card(
            "快捷工作台", "从这里直接进入最常用的三个页面"
        )
        quick_specs = (
            (
                "wifi",
                "设备连接",
                "发现局域网设备，建立 1 对 1 独占连接",
                "devices",
            ),
            (
                "upload",
                "固件烧录",
                "选择 HEX / BIN，一键无线烧录与回读校验",
                "firmware",
            ),
            (
                "terminal",
                "串口终端",
                "实时收发 UART，或映射成本地 TCP / COM 串口",
                "serial",
            ),
        )
        for index, (icon_name, title, description, target) in enumerate(quick_specs):
            if index:
                quick_layout.addWidget(divider())
            row = QHBoxLayout()
            row.setContentsMargins(2, 3, 0, 3)
            row.setSpacing(12)
            icon_box = QLabel()
            icon_box.setPixmap(icon(icon_name, "#2563EB", 20).pixmap(QSize(20, 20)))
            icon_box.setFixedSize(40, 40)
            icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_box.setStyleSheet("background:#F1F6FF; border-radius:10px;")
            row.addWidget(icon_box, 0, Qt.AlignmentFlag.AlignTop)
            text_block = QVBoxLayout()
            text_block.setSpacing(2)
            text_block.addWidget(label(title, "value"))
            text_block.addWidget(label(description, "caption", wrap=True))
            row.addLayout(text_block, 1)
            button = QPushButton("前往")
            button.setProperty("kind", "ghost")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda checked=False, page=target: self.navigate_requested.emit(page)
            )
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
            quick_layout.addLayout(row)
        quick_layout.addStretch(1)
        lower.addWidget(quick_card, 3)

        steps_card, steps_layout = make_card(
            "快速开始", "三步进入无线调试"
        )
        steps = (
            ("01", "搜索并连接", "在「设备连接」页选中设备或输入 IP。"),
            ("02", "识别目标芯片", "连接后自动通过 SWD 读取芯片信息。"),
            ("03", "烧录或调试", "打开发烧页 / 串口页，或在 Keil 中直接下载。"),
        )
        for number, title, description in steps:
            row = QHBoxLayout()
            row.setSpacing(12)
            badge = label(number, "stepNumber")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setFixedSize(34, 26)
            row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
            text_block = QVBoxLayout()
            text_block.setSpacing(2)
            text_block.addWidget(label(title, "value"))
            text_block.addWidget(label(description, "caption", wrap=True))
            row.addLayout(text_block, 1)
            steps_layout.addLayout(row)
        tip = QFrame()
        tip.setProperty("infoBox", True)
        tip_layout = QVBoxLayout(tip)
        tip_layout.setContentsMargins(12, 10, 12, 10)
        tip_layout.setSpacing(0)
        tip_layout.addWidget(
            label(
                "首次使用建议先在「设备连接」中扫描，设备在同一 Wi-Fi 下即可被发现。",
                "caption",
                wrap=True,
            )
        )
        steps_layout.addStretch(1)
        steps_layout.addWidget(tip)
        lower.addWidget(steps_card, 2)
        self.body.addLayout(lower)
        self.body.addStretch(1)

    def update_connection(
        self,
        connected: bool,
        device_name: str = "",
        device_ip: str = "",
        rssi: int = 0,
        baud: int = 115200,
    ) -> None:
        self._connected = connected
        self._device_name = device_name
        self._device_ip = device_ip
        self._rssi = rssi
        self._baud = baud
        self._refresh_connection_tiles()

    def set_rssi(self, rssi: int) -> None:
        self._rssi = rssi
        if self._connected:
            self._refresh_connection_tiles()

    def set_serial_baud(self, baud: int) -> None:
        self._baud = baud
        if self._connected:
            self.session_tile.set_value(
                self._device_ip, f"SWD 4 MHz · UART {baud}"
            )

    def _refresh_connection_tiles(self) -> None:
        if self._connected:
            self.connection_tile.set_value(
                "已连接", self._device_name or self._device_ip
            )
            self.signal_tile.set_value(
                f"{self._rssi} dBm" if self._rssi else "-- dBm",
                "RSSI 实时信号强度",
            )
            self.session_tile.set_value(
                self._device_ip or "已连接",
                f"SWD 4 MHz · UART {self._baud}",
            )
        else:
            self.connection_tile.set_value("未连接", "等待发现 ESP-WLE 设备")
            self.signal_tile.set_value("-- dBm", "连接后由心跳实时更新")
            self.session_tile.set_value("空闲", "SWD 4 MHz · UART 115200")

    def update_chip(self, info: TargetChipInfo) -> None:
        if info.detected:
            core_short = info.core_name.split(" (")[0]
            self.chip_tile.set_value(core_short, info.chip_family)
        else:
            self.chip_tile.set_value("未识别", info.status_msg)
