from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ..icons import icon
from ..swd import TargetChipInfo
from ..widgets import (
    MetricTile,
    ScrollPage,
    divider,
    label,
    make_card,
    make_tag,
    set_prop,
)


class ChipPage(ScrollPage):
    inspect_requested = Signal()
    reset_requested = Signal()
    wiring_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._connected = False
        self._busy = False
        self._inspecting = False
        self._info = TargetChipInfo()

        # -------------------------------------------------------- status card
        status_card = QFrame()
        status_card.setProperty("card", True)
        status_layout = QHBoxLayout(status_card)
        status_layout.setContentsMargins(22, 20, 22, 20)
        status_layout.setSpacing(14)

        icon_box = QLabel()
        icon_box.setPixmap(icon("chip", "#2563EB", 28).pixmap(QSize(28, 28)))
        icon_box.setFixedSize(56, 56)
        icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_box.setStyleSheet("background:#EEF5FF; border-radius:14px;")
        status_layout.addWidget(icon_box, 0, Qt.AlignmentFlag.AlignVCenter)

        text_block = QVBoxLayout()
        text_block.setSpacing(5)
        title_row = QHBoxLayout()
        title_row.setSpacing(9)
        title_row.addWidget(label("目标芯片", "cardTitle"))
        self.state_tag = make_tag("尚未识别", "neutral")
        title_row.addWidget(self.state_tag)
        title_row.addStretch(1)
        text_block.addLayout(title_row)
        self.status_label = label(
            "连接 ESP-WLE 设备后，将自动通过 SWD 探测目标芯片。",
            "caption",
            wrap=True,
        )
        text_block.addWidget(self.status_label)
        status_layout.addLayout(text_block, 1)

        self.reset_button = QPushButton("硬件复位")
        self.reset_button.setProperty("kind", "secondary")
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_button.setToolTip("向目标芯片发送 NRST / SWD 复位请求")
        self.reset_button.clicked.connect(self.reset_requested.emit)
        status_layout.addWidget(self.reset_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.inspect_button = QPushButton("识别芯片")
        self.inspect_button.setProperty("kind", "primary")
        self.inspect_button.setIcon(icon("search", "#FFFFFF", 17))
        self.inspect_button.setIconSize(QSize(17, 17))
        self.inspect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.inspect_button.clicked.connect(self.inspect_requested.emit)
        status_layout.addWidget(self.inspect_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.body.addWidget(status_card)

        # ----------------------------------------------------------- metrics
        metrics = QHBoxLayout()
        metrics.setSpacing(14)
        self.core_tile = MetricTile("处理器内核", "—", "CoreSight CPUID", compact=True)
        self.family_tile = MetricTile("芯片型号", "未检测", "通过 DBGMCU_IDCODE 识别", compact=True)
        self.flash_tile = MetricTile("Flash 容量", "—", "用于烧录地址校验", compact=True)
        self.sram_tile = MetricTile("SRAM 容量", "—", "FLM 算法运行空间", compact=True)
        for tile in (
            self.core_tile,
            self.family_tile,
            self.flash_tile,
            self.sram_tile,
        ):
            tile.value_label.setWordWrap(True)
            metrics.addWidget(tile, 1)
        self.body.addLayout(metrics)

        # ----------------------------------------------------------- identity
        detail_card, detail_layout = make_card(
            "设备标识", "SWD DP、DBGMCU 与 96 位唯一设备标识"
        )
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(13)
        grid.setColumnStretch(1, 1)
        self.dpidr_value = self._identity_row(grid, 0, "SWD DPIDR")
        self.idcode_value = self._identity_row(grid, 1, "DBGMCU IDCODE")
        self.devrev_value = self._identity_row(grid, 2, "DEV_ID / REV_ID")

        uid_key = label("96 位唯一 UID", "caption")
        uid_key.setFixedWidth(150)
        grid.addWidget(uid_key, 3, 0)
        uid_row = QHBoxLayout()
        uid_row.setSpacing(8)
        self.uid_value = label("—", "mono", selectable=True)
        uid_row.addWidget(self.uid_value, 1)
        self.copy_button = QPushButton("复制")
        self.copy_button.setProperty("kind", "soft")
        self.copy_button.setIcon(icon("copy", "#1D4ED8", 15))
        self.copy_button.setIconSize(QSize(15, 15))
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.clicked.connect(self._copy_uid)
        uid_row.addWidget(self.copy_button)
        grid.addLayout(uid_row, 3, 1)
        self.memory_value = self._identity_row(grid, 4, "存储映射")
        detail_layout.addLayout(grid)
        detail_layout.addWidget(divider())
        self.detail_note = label(
            "识别使用独立的 DAP 通道（TCP 3240），不会占用当前 UART 会话。",
            "tiny",
            wrap=True,
        )
        detail_layout.addWidget(self.detail_note)
        self.body.addWidget(detail_card)

        # --------------------------------------------------------------- tips
        tip = QFrame()
        tip.setProperty("infoBox", True)
        tip_outer = QHBoxLayout(tip)
        tip_outer.setContentsMargins(16, 13, 16, 13)
        tip_outer.setSpacing(12)
        tip_layout = QVBoxLayout()
        tip_layout.setSpacing(5)
        tip_layout.addWidget(label("接线与识别提示", "value"))
        tip_layout.addWidget(
            label(
                "SWCLK → GPIO4，SWDIO → GPIO5，NRST（可选）→ GPIO6，并请从目标芯片 GND 就近直连一根短线到 ESP GND（与 SWCLK/SWDIO 并排走线，避免绕经电源模块引起地弹）。"
                "装在小车/强干扰系统上时，建议在「固件烧录」页使用自动降频或 100kHz/50kHz 低速模式并保持「烧录前两线软复位停机」开启。",
                "caption",
                wrap=True,
            )
        )
        tip_outer.addLayout(tip_layout, 1)
        wiring_btn = QPushButton("查看接线图")
        wiring_btn.setProperty("kind", "soft")
        wiring_btn.setIcon(icon("wiring", "#1D4ED8", 16))
        wiring_btn.setIconSize(QSize(16, 16))
        wiring_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        wiring_btn.clicked.connect(self.wiring_requested.emit)
        tip_outer.addWidget(wiring_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self.body.addWidget(tip)
        self.body.addStretch(1)
        self._refresh()

    @staticmethod
    def _identity_row(grid: QGridLayout, row: int, key: str) -> QLabel:
        key_label = label(key, "caption")
        key_label.setFixedWidth(150)
        grid.addWidget(key_label, row, 0, Qt.AlignmentFlag.AlignVCenter)
        value = label("—", "mono", selectable=True, wrap=True)
        grid.addWidget(value, row, 1, Qt.AlignmentFlag.AlignVCenter)
        return value

    # --------------------------------------------------------------- state API
    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        if not connected:
            self._inspecting = False
            self._info = TargetChipInfo()
            self.status_label.setText("请先连接 ESP-WLE 设备，再进行芯片识别。")
        self._refresh()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._refresh_buttons()

    def set_inspecting(self, inspecting: bool) -> None:
        self._inspecting = inspecting
        if inspecting:
            self.state_tag.setText("探测中")
            set_prop(self.state_tag, "tone", "info")
            self.status_label.setText("正在通过 SWD 读取目标芯片 ID 与存储信息…")
        self._refresh()

    def set_chip_info(self, info: TargetChipInfo) -> None:
        self._info = info
        self._refresh()

    def reset_chip(self) -> None:
        self._info = TargetChipInfo()
        self.status_label.setText("请先连接 ESP-WLE 设备，再进行芯片识别。")
        self._refresh()

    def _refresh_buttons(self) -> None:
        available = self._connected and not self._busy and not self._inspecting
        self.inspect_button.setEnabled(available)
        self.reset_button.setEnabled(available)
        self.inspect_button.setText("探测中…" if self._inspecting else "识别芯片")

    def _refresh(self) -> None:
        info = self._info
        if self._inspecting:
            pass
        elif info.detected:
            self.state_tag.setText("已识别")
            set_prop(self.state_tag, "tone", "success")
            self.status_label.setText(info.status_msg)
        elif info.status_msg != TargetChipInfo().status_msg:
            self.state_tag.setText("识别失败")
            set_prop(self.state_tag, "tone", "error")
            self.status_label.setText(info.status_msg)
        else:
            self.state_tag.setText("尚未识别")
            set_prop(self.state_tag, "tone", "neutral")
            if self._connected and not self.status_label.text().startswith("正在"):
                self.status_label.setText("已连接设备，点击「识别芯片」读取目标信息。")

        if info.detected:
            self.core_tile.set_value(
                info.core_name,
                (
                    f"CPUID 0x{info.cpuid:08X}"
                    if info.cpuid
                    else "无法读取 CPUID（可能处于读保护）"
                ),
            )
            self.family_tile.set_value(info.chip_family, "来自 DBGMCU_IDCODE")
            self.flash_tile.set_value(
                f"{info.flash_kb} KB" if info.flash_kb else "由 FLM 决定",
                f"Flash 基址 0x{info.flash_base:08X}",
            )
            self.sram_tile.set_value(
                f"{info.sram_kb} KB" if info.sram_kb else "—",
                f"SRAM 基址 0x{info.sram_base:08X}",
            )
            self.dpidr_value.setText(
                f"0x{info.dpidr:08X}  ·  {info.swd_clock_hz // 1000} kHz"
                if info.swd_clock_hz > 0
                else f"0x{info.dpidr:08X}"
            )
            self.idcode_value.setText(
                f"0x{info.dbgmcu_idcode:08X}" if info.dbgmcu_idcode else "—"
            )
            self.devrev_value.setText(
                f"DEV 0x{info.dev_id:03X}  ·  REV 0x{info.rev_id:04X}"
                if info.dev_id
                else "—"
            )
            self.uid_value.setText(info.uid_str)
            self.memory_value.setText(
                f"Flash 0x{info.flash_base:08X}  ·  SRAM 0x{info.sram_base:08X}"
                f"  ·  FLM 提示 {info.flm_hint or '无'}"
            )
        else:
            self.core_tile.set_value("—", "CoreSight CPUID")
            self.family_tile.set_value("未检测", "通过 DBGMCU_IDCODE 识别")
            self.flash_tile.set_value("—", "用于烧录地址校验")
            self.sram_tile.set_value("—", "FLM 算法运行空间")
            for widget in (
                self.dpidr_value,
                self.idcode_value,
                self.devrev_value,
                self.uid_value,
                self.memory_value,
            ):
                widget.setText("—")
        self.copy_button.setEnabled(info.detected and info.uid_str not in ("", "-"))
        self._refresh_buttons()

    def _copy_uid(self) -> None:
        if not self._info.detected or self._info.uid_str in ("", "-"):
            return
        QGuiApplication.clipboard().setText(self._info.uid_str)
        self.copy_button.setText("已复制")
        QTimer.singleShot(1500, lambda: self.copy_button.setText("复制"))
