from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QWidget,
)

from ..firmware import (
    FirmwareError,
    FirmwareImage,
    FlmCandidate,
    load_firmware_file,
    parse_keil_flm_file,
)
from ..icons import icon
from ..widgets import (
    DropZone,
    ScrollPage,
    label,
    make_card,
    set_prop,
)


class FirmwarePage(ScrollPage):
    flash_requested = Signal(object)
    toast_requested = Signal(str, str)
    swd_clock_changed = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self._connected = False
        self._busy = False
        self._flashing = False
        self._firmware_path = ""
        self._image: FirmwareImage | None = None
        self._flm_candidates: list[FlmCandidate] = []
        self._external_flms: list[FlmCandidate] = []
        self._log_count = 0

        # ------------------------------------------------------- firmware file
        self.choose_button = QPushButton("选择文件")
        self.choose_button.setProperty("kind", "soft")
        self.choose_button.setIcon(icon("folder", "#1D4ED8", 16))
        self.choose_button.setIconSize(QSize(16, 16))
        self.choose_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.choose_button.clicked.connect(self._choose_file)

        file_card, file_layout = make_card(
            "固件文件",
            "选择或拖入要烧录的固件，页面会立即解析分段与地址范围",
            trailing=self.choose_button,
        )
        self.drop_zone = DropZone()
        self.drop_zone.clicked.connect(self._choose_file)
        self.drop_zone.file_dropped.connect(self.load_firmware)
        file_layout.addWidget(self.drop_zone)
        self.file_detail = label("尚未选择固件", "feedback", wrap=True)
        file_layout.addWidget(self.file_detail)
        self.body.addWidget(file_card)

        # ---------------------------------------------------- flash configuration
        config_card, config_layout = make_card(
            "烧录配置", "选择 Flash 算法，并决定烧录完成后是否校验与复位"
        )

        algo_row = QHBoxLayout()
        algo_row.setSpacing(9)
        algo_label = label("烧录算法", "caption")
        algo_label.setFixedWidth(92)
        algo_row.addWidget(algo_label)
        self.algo_combo = QComboBox()
        self.algo_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.algo_combo.currentIndexChanged.connect(self._algorithm_changed)
        algo_row.addWidget(self.algo_combo, 1)
        self.flm_button = QPushButton("加载外部 .FLM…")
        self.flm_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.flm_button.clicked.connect(self._choose_external_flm)
        algo_row.addWidget(self.flm_button)
        config_layout.addLayout(algo_row)
        self.algo_hint = label(
            "内置引擎为 STM32F1 / GD32F1 免依赖兜底方案；若本机已安装 Keil，客户端会自动匹配官方 .FLM 算法（推荐，如 STM32F10x_128.FLM）。",
            "tiny",
            wrap=True,
        )
        config_layout.addWidget(self.algo_hint)

        option_row = QHBoxLayout()
        option_row.setSpacing(10)
        base_label = label("BIN 起始地址", "caption")
        base_label.setFixedWidth(92)
        option_row.addWidget(base_label)
        self.base_edit = QLineEdit("0x08000000")
        self.base_edit.setFixedWidth(135)
        self.base_edit.setToolTip("仅原始 BIN 固件使用此地址；HEX 固件使用文件内记录的实际地址")
        self.base_edit.editingFinished.connect(self._base_address_edited)
        option_row.addWidget(self.base_edit)
        option_row.addSpacing(12)
        self.verify_check = QCheckBox("烧录后全量回读校验")
        self.verify_check.setChecked(True)
        option_row.addWidget(self.verify_check)
        self.reset_check = QCheckBox("完成后自动复位运行")
        self.reset_check.setChecked(True)
        option_row.addWidget(self.reset_check)
        option_row.addStretch(1)
        config_layout.addLayout(option_row)

        swd_row = QHBoxLayout()
        swd_row.setSpacing(10)
        swd_label = label("SWD 时钟", "caption")
        swd_label.setFixedWidth(92)
        swd_row.addWidget(swd_label)
        self.swd_clock_combo = QComboBox()
        self.swd_clock_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        for text, hz in (
            ("自动降频抗干扰 (1MHz → 50kHz 推荐)", 0),
            ("4 MHz (裸板高速)", 4_000_000),
            ("1 MHz (标准)", 1_000_000),
            ("400 kHz (长线/抗干扰)", 400_000),
            ("100 kHz (强干扰/小车系统)", 100_000),
            ("50 kHz (极限稳定)", 50_000),
        ):
            self.swd_clock_combo.addItem(text, hz)
        self.swd_clock_combo.setCurrentIndex(0)
        self.swd_clock_combo.currentIndexChanged.connect(
            lambda _idx: self.swd_clock_changed.emit(self.current_swd_clock_hz())
        )
        swd_row.addWidget(self.swd_clock_combo, 1)
        self.reset_halt_check = QCheckBox("烧录前两线软复位停机（防外设/DMA干扰）")
        self.reset_halt_check.setChecked(True)
        swd_row.addWidget(self.reset_halt_check)
        config_layout.addLayout(swd_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self.config_feedback = label("", "feedback", wrap=True)
        action_row.addWidget(self.config_feedback, 1)
        self.flash_button = QPushButton("开始无线烧录")
        self.flash_button.setProperty("kind", "primary")
        self.flash_button.setIcon(icon("upload", "#FFFFFF", 18))
        self.flash_button.setIconSize(QSize(18, 18))
        self.flash_button.setMinimumWidth(164)
        self.flash_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.flash_button.clicked.connect(self._start_flash)
        action_row.addWidget(self.flash_button)
        config_layout.addLayout(action_row)
        self.body.addWidget(config_card)

        # ---------------------------------------------------------- flash progress
        self.percent_label = label("0%", "cardTitle")
        progress_card, progress_layout = make_card(
            "烧录进度", trailing=self.percent_label
        )
        progress_head = QHBoxLayout()
        progress_head.setSpacing(10)
        self.stage_label = label("等待选择固件并开始烧录", "value", wrap=True)
        progress_head.addWidget(self.stage_label, 1)
        self.speed_label = label("速率 -- KB/s", "tiny")
        progress_head.addWidget(self.speed_label, 0, Qt.AlignmentFlag.AlignTop)
        progress_layout.addLayout(progress_head)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        progress_layout.addWidget(self.progress)
        self.log_box = QPlainTextEdit()
        self.log_box.setObjectName("FlashLog")
        self.log_box.setReadOnly(True)
        self.log_box.setMinimumHeight(150)
        self.log_box.setMaximumHeight(240)
        self.log_box.setPlaceholderText("烧录日志会显示在这里…")
        progress_layout.addWidget(self.log_box)
        self.body.addWidget(progress_card)
        self.body.addStretch(1)

        self._config_widgets: list[QWidget] = [
            self.algo_combo,
            self.flm_button,
            self.base_edit,
            self.verify_check,
            self.reset_check,
            self.swd_clock_combo,
            self.reset_halt_check,
        ]
        self._rebuild_flm_combo()
        self._refresh_actions()

    # -------------------------------------------------------------- file loading
    def _choose_file(self) -> None:
        if self._busy or self._flashing:
            return
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "选择要无线烧录的 HEX / BIN 固件",
            str(Path(self._firmware_path).parent) if self._firmware_path else "",
            "固件文件 (*.hex *.ihex *.bin);;所有文件 (*.*)",
        )
        if path:
            self.load_firmware(path)

    def load_firmware(self, path: str) -> None:
        if self._busy or self._flashing:
            return
        self._firmware_path = path
        name = Path(path).name
        base = self._parse_base()
        if base is None:
            self._set_file_error("BIN 起始地址格式无效，请输入如 0x08000000 的地址")
            return
        try:
            image = load_firmware_file(path, base)
        except FirmwareError as exc:
            self._set_file_error(f"无法加载 {name}：{exc}")
            return
        self._image = image
        self.drop_zone.set_file(
            name,
            f"{len(image.segments)} 个分段  ·  {image.total_bytes:,} 字节  ·  "
            f"0x{image.min_addr:08X} – 0x{image.max_addr:08X}",
        )
        self.file_detail.setText(
            f"已解析固件：{len(image.segments)} 个分段，共 {image.total_bytes:,} 字节，"
            f"地址范围 0x{image.min_addr:08X} – 0x{image.max_addr:08X}"
        )
        set_prop(self.file_detail, "tone", "success")
        self._set_config_feedback("")
        self._refresh_actions()
        self.toast_requested.emit(f"已加载固件：{name}", "success")

    def _set_file_error(self, message: str) -> None:
        self._image = None
        name = Path(self._firmware_path).name if self._firmware_path else ""
        self.drop_zone.set_file(name or None, "请检查文件格式或重新选择固件")
        self.file_detail.setText(message)
        set_prop(self.file_detail, "tone", "error")
        self._refresh_actions()
        self.toast_requested.emit(message, "error")

    def _base_address_edited(self) -> None:
        if self._firmware_path and not self._flashing and not self._busy:
            self.load_firmware(self._firmware_path)

    def _parse_base(self) -> int | None:
        text = self.base_edit.text().strip()
        if not text:
            return 0x08000000
        try:
            value = int(text, 0)
        except ValueError:
            return None
        if not (0 <= value <= 0xFFFFFFFF) or value % 4:
            return None
        return value

    # ---------------------------------------------------------------- algorithm
    def set_flm_candidates(self, candidates: list[FlmCandidate]) -> None:
        self._flm_candidates = list(candidates)
        self._rebuild_flm_combo()

    def _flm_choices(self) -> list[tuple[str, str]]:
        choices: list[tuple[str, str]] = [
            ("内置高速引擎 · STM32F1 / GD32F1", "")
        ]
        seen: set[str] = set()
        for candidate in [*self._flm_candidates, *self._external_flms]:
            if candidate.full_path in seen:
                continue
            seen.add(candidate.full_path)
            choices.append((f"Keil FLM · {candidate.display_name}", candidate.full_path))
        return choices

    def _rebuild_flm_combo(self) -> None:
        previous = self.algo_combo.currentData() if self.algo_combo.count() else ""
        choices = self._flm_choices()
        with QSignalBlocker(self.algo_combo):
            self.algo_combo.clear()
            for text, path in choices:
                self.algo_combo.addItem(text, path)
                index = self.algo_combo.count() - 1
                if path:
                    self.algo_combo.setItemData(index, path, Qt.ItemDataRole.ToolTipRole)
            index = self.algo_combo.findData(previous) if previous else 0
            if index < 0:
                index = 0
            self.algo_combo.setCurrentIndex(index)
        self._algorithm_changed(self.algo_combo.currentIndex())

    def _algorithm_changed(self, _index: int) -> None:
        path = self.current_flm_path
        if not path:
            self.algo_hint.setText(
                "内置引擎为 STM32F1 / GD32F1 免依赖兜底方案；若本机已安装 Keil，客户端会自动匹配官方 .FLM 算法（推荐，如 STM32F10x_128.FLM）。"
            )
        else:
            self.algo_hint.setText(
                f"将在烧录时校验并运行 Keil FLM：{Path(path).name}。"
                " 请确认算法与目标芯片、Flash 地址范围匹配。"
            )

    @property
    def current_flm_path(self) -> str:
        value = self.algo_combo.currentData()
        return str(value) if value else ""

    def current_swd_clock_hz(self) -> int:
        value = self.swd_clock_combo.currentData()
        return int(value) if value is not None else 0

    def select_flm_by_hint(self, hint: str) -> bool:
        if not hint:
            return False
        needle = hint.casefold()
        for candidate in [*self._flm_candidates, *self._external_flms]:
            if needle in candidate.display_name.casefold():
                index = self.algo_combo.findData(candidate.full_path)
                if index >= 0:
                    self.algo_combo.setCurrentIndex(index)
                    return True
        return False

    def _choose_external_flm(self) -> None:
        if self._busy or self._flashing:
            return
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "选择 Keil .FLM 烧录算法文件",
            "",
            "Keil Flash Algorithm (*.FLM *.flm);;所有文件 (*.*)",
        )
        if path:
            self.add_external_flm(path)

    def add_external_flm(self, path: str) -> None:
        try:
            parsed = parse_keil_flm_file(path)
        except FirmwareError as exc:
            self._set_config_feedback(f"无法加载 .FLM：{exc}", "error")
            self.toast_requested.emit("无法加载所选 .FLM 算法", "error")
            return
        candidate = FlmCandidate(Path(path).name, path)
        self._external_flms = [
            item for item in self._external_flms if item.full_path != path
        ]
        self._external_flms.append(candidate)
        self._rebuild_flm_combo()
        index = self.algo_combo.findData(path)
        if index >= 0:
            self.algo_combo.setCurrentIndex(index)
        self._set_config_feedback(
            f"已加载 FLM：{parsed.device_name} · 页大小 {parsed.page_size} B · "
            f"算法代码 {len(parsed.ram_image)} B",
            "success",
        )
        self.toast_requested.emit(f"已加载外部 FLM：{parsed.device_name}", "success")

    # ---------------------------------------------------------- state / actions
    def _set_config_feedback(self, text: str, tone: str = "info") -> None:
        self.config_feedback.setText(text)
        set_prop(self.config_feedback, "tone", tone)

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._refresh_actions()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._refresh_actions()

    def set_flashing(self, flashing: bool) -> None:
        self._flashing = flashing
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        busy = self._busy or self._flashing
        self.choose_button.setEnabled(not busy)
        for widget in self._config_widgets:
            widget.setEnabled(not busy)
        base_valid = self._parse_base() is not None
        can_flash = (
            self._connected
            and not busy
            and self._image is not None
            and base_valid
        )
        self.flash_button.setEnabled(can_flash)
        if self._flashing:
            self.flash_button.setText("正在烧录…")
        elif not self._connected:
            self.flash_button.setText("请先连接设备")
        elif self._image is None:
            self.flash_button.setText("请先选择固件")
        else:
            self.flash_button.setText("开始无线烧录")

    def _start_flash(self) -> None:
        if self._flashing or self._busy:
            return
        if not self._connected:
            self._set_config_feedback("请先在「设备连接」页连接 ESP-WLE 设备", "error")
            return
        if self._image is None or not self._firmware_path:
            self._set_config_feedback("请先选择有效的 HEX / BIN 固件", "error")
            return
        base = self._parse_base()
        if base is None:
            self._set_config_feedback(
                "BIN 起始地址无效，请输入 4 字节对齐的地址，例如 0x08000000", "error"
            )
            return
        self._set_config_feedback("")
        self.flash_requested.emit(
            {
                "firmware_path": self._firmware_path,
                "flm_path": self.current_flm_path,
                "bin_base": base,
                "verify": self.verify_check.isChecked(),
                "reset": self.reset_check.isChecked(),
                "clock_hz": self.current_swd_clock_hz(),
                "reset_before_flash": self.reset_halt_check.isChecked(),
            }
        )

    # --------------------------------------------------------------- job updates
    def begin_flash_job(self) -> None:
        self.progress.setValue(0)
        self.percent_label.setText("0%")
        self.stage_label.setText("正在准备烧录…")
        self.speed_label.setText("速率 -- KB/s")
        self.log_box.clear()
        self._log_count = 0

    def update_flash_job(self, snapshot: dict[str, object]) -> None:
        progress = float(snapshot.get("progress", 0.0))
        percent = max(0, min(100, int(round(progress * 100))))
        self.progress.setValue(percent)
        self.percent_label.setText(f"{percent}%")
        self.stage_label.setText(str(snapshot.get("stage_text", "")))
        speed = float(snapshot.get("speed_kbps", 0.0))
        self.speed_label.setText(
            f"速率 {speed:.1f} KB/s" if speed > 0.01 else "速率 -- KB/s"
        )
        logs = snapshot.get("logs", ())
        if isinstance(logs, (list, tuple)):
            if len(logs) < self._log_count:
                self.log_box.clear()
                self._log_count = 0
            for message in logs[self._log_count :]:
                self.log_box.appendPlainText(str(message))
            self._log_count = len(logs)
            scrollbar = self.log_box.verticalScrollBar()
            if scrollbar is not None:
                scrollbar.setValue(scrollbar.maximum())
