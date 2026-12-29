from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from ..icons import icon
from ..keil import (
    check_status,
    install_debugger,
    normalize_root,
    remove_debugger,
    update_fallback_target,
)
from ..network import NetworkSession
from ..protocol import human_bytes
from ..resources import asset_path
from ..shared_state import tick_count64
from ..widgets import (
    MetricTile,
    ScrollPage,
    divider,
    label,
    make_card,
    make_tag,
    set_prop,
)


class KeilPage(ScrollPage):
    root_changed = Signal(str)
    toast_requested = Signal(str, str)

    def __init__(self, network: NetworkSession, initial_root: str) -> None:
        super().__init__()
        self._network = network
        self._root = normalize_root(initial_root)
        self._status = check_status(self._root)
        self._telemetry_alive = False

        # ------------------------------------------------------------- top row
        top = QHBoxLayout()
        top.setSpacing(18)

        self.status_tag = make_tag("检查中", "neutral")
        integration_card, integration_layout = make_card(
            "Keil MDK 调试器接入",
            "将「ESP-WLE-Debug」注册到 Keil，即可按 F8 无线下载或在线调试",
            trailing=self.status_tag,
            spacing=10,
        )
        integration_layout.addWidget(label("Keil 根目录（包含 TOOLS.INI）", "caption"))
        root_row = QHBoxLayout()
        root_row.setSpacing(8)
        self.root_edit = QLineEdit()
        self.root_edit.setPlaceholderText("例如 C:\\Keil_v5")
        self.root_edit.setText(self._root)
        self.root_edit.editingFinished.connect(self._root_edited)
        root_row.addWidget(self.root_edit, 1)
        self.browse_button = QPushButton("浏览…")
        self.browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_button.clicked.connect(self._browse_root)
        root_row.addWidget(self.browse_button)
        integration_layout.addLayout(root_row)

        self.status_message = label("", "feedback", wrap=True)
        integration_layout.addWidget(self.status_message)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.install_button = QPushButton("添加调试器")
        self.install_button.setProperty("kind", "primary")
        self.install_button.setIcon(icon("tool", "#FFFFFF", 16))
        self.install_button.setIconSize(QSize(16, 16))
        self.install_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.install_button.clicked.connect(self._install)
        action_row.addWidget(self.install_button)
        self.remove_button = QPushButton("删除调试器")
        self.remove_button.setProperty("kind", "danger")
        self.remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_button.clicked.connect(self._remove)
        action_row.addWidget(self.remove_button)
        action_row.addStretch(1)
        self.refresh_button = QPushButton("刷新状态")
        self.refresh_button.setProperty("kind", "ghost")
        self.refresh_button.setIcon(icon("refresh", "#64748B", 15))
        self.refresh_button.setIconSize(QSize(15, 15))
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.clicked.connect(self._refresh_from_button)
        action_row.addWidget(self.refresh_button)
        integration_layout.addLayout(action_row)

        warning = QFrame()
        warning.setProperty("warnBox", True)
        warning_layout = QHBoxLayout(warning)
        warning_layout.setContentsMargins(12, 9, 12, 9)
        warning_layout.setSpacing(8)
        warn_icon = QLabel()
        warn_icon.setPixmap(icon("bolt", "#D97706", 15).pixmap(QSize(15, 15)))
        warning_layout.addWidget(warn_icon)
        warning_layout.addWidget(
            label(
                "操作前请关闭 Keil uVision。安装仅写入 ARM\\ESP_WLE 目录并在 TOOLS.INI 注册调试器。",
                "caption",
                wrap=True,
            ),
            1,
        )
        integration_layout.addWidget(warning)
        top.addWidget(integration_card, 3)

        steps_card, steps_layout = make_card("接入步骤", "完成后在 Keil 中即可使用")
        steps = (
            ("01", "定位 Keil", "自动识别或手动选择 Keil_v5 根目录。"),
            ("02", "添加调试器", "点击「添加调试器」，部署无线驱动并注册。"),
            ("03", "选择调试器", "Options for Target → Debug 中选择 ESP-WLE-Debug。Settings 里确认 Port = SW，两线/ESP-01 无 NRST 时务必将 Reset 设为 SYSRESETREQ；SWD 时钟会自动跟随客户端上限（可在「固件烧录 → SWD 时钟」调节）。"),
            ("04", "开始调试", "按 F8 无线下载，或用 Debug 在线单步调试。"),
        )
        for number, title, description in steps:
            row = QHBoxLayout()
            row.setSpacing(10)
            badge = label(number, "stepNumber")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setFixedSize(32, 25)
            row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
            text_block = QVBoxLayout()
            text_block.setSpacing(1)
            text_block.addWidget(label(title, "value"))
            text_block.addWidget(label(description, "caption", wrap=True))
            row.addLayout(text_block, 1)
            steps_layout.addLayout(row)
        steps_layout.addStretch(1)
        steps_layout.addWidget(
            label(
                "删除调试器会恢复 TOOLS.INI 并清理 ARM\\ESP_WLE 目录，不留驱动文件。",
                "tiny",
                wrap=True,
            )
        )
        top.addWidget(steps_card, 2)
        self.body.addLayout(top)

        # ------------------------------------------------------- telemetry card
        self.telemetry_tag = make_tag("空闲", "neutral")
        telemetry_card, telemetry_layout = make_card(
            "Keil 实时同步监控",
            "Keil 通过无线调试器下载或调试时，本地共享内存会把遥测实时显示在这里",
            trailing=self.telemetry_tag,
            spacing=11,
        )
        self.telemetry_stage = label("尚未检测到 Keil 会话", "cardTitle", wrap=True)
        telemetry_layout.addWidget(self.telemetry_stage)
        self.telemetry_sub = label(
            "在 Keil → Options for Target → Debug 中选择「ESP-WLE-Debug」后点击 Download 或 Debug。",
            "caption",
            wrap=True,
        )
        telemetry_layout.addWidget(self.telemetry_sub)
        telemetry_layout.addWidget(divider())

        metrics = QHBoxLayout()
        metrics.setSpacing(12)
        self.clock_tile = MetricTile("SWD 时钟", "--", "Keil 配置调试时钟", compact=True)
        self.dpidr_tile = MetricTile("目标 DPIDR", "--", "Keil 读到的 SWD DP ID", compact=True)
        self.session_tile = MetricTile("本次写入", "--", "当前烧录传输字节", compact=True)
        self.io_tile = MetricTile("累计写入", "--", "RX --", compact=True)
        for tile in (
            self.clock_tile,
            self.dpidr_tile,
            self.session_tile,
            self.io_tile,
        ):
            tile.value_label.setWordWrap(True)
            metrics.addWidget(tile, 1)
        telemetry_layout.addLayout(metrics)

        progress_row = QHBoxLayout()
        progress_row.setSpacing(12)
        self.telemetry_progress = QProgressBar()
        self.telemetry_progress.setRange(0, 100)
        self.telemetry_progress.setValue(0)
        self.telemetry_progress.setTextVisible(False)
        self.telemetry_progress.setFixedHeight(10)
        progress_row.addWidget(self.telemetry_progress, 1)
        self.progress_label = label("空闲", "tiny")
        progress_row.addWidget(self.progress_label)
        telemetry_layout.addLayout(progress_row)
        self.telemetry_hint = label(
            "数据来源：Keil ESP-WLE 桥接驱动写入的本地共享内存。",
            "tiny",
            wrap=True,
        )
        telemetry_layout.addWidget(self.telemetry_hint)
        self.body.addWidget(telemetry_card)
        self.body.addStretch(1)

        self._refresh_status_ui()
        self.poll_telemetry()

    # --------------------------------------------------------------- root logic
    @property
    def root(self) -> str:
        return self._root

    def apply_root(self, root: str, *, emit: bool = True) -> None:
        normalized = normalize_root(root)
        if normalized == self._root and self._status.keil_root == normalized:
            return
        self._root = normalized
        if self.root_edit.text() != normalized:
            self.root_edit.setText(normalized)
        self._status = check_status(normalized)
        self._refresh_status_ui()
        if emit:
            self.root_changed.emit(normalized)

    def _root_edited(self) -> None:
        candidate = normalize_root(self.root_edit.text())
        if candidate != self._root:
            self.apply_root(candidate, emit=True)

    def _browse_root(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self,
            "选择 Keil_v5 安装根目录（包含 TOOLS.INI）",
            self._root if Path(self._root).is_dir() else "",
        )
        if directory:
            self.apply_root(directory, emit=True)

    def _refresh_from_button(self) -> None:
        self.apply_root(normalize_root(self.root_edit.text()), emit=True)
        # Force a re-check even if the path did not change.
        self._status = check_status(self._root)
        self._refresh_status_ui()

    def _refresh_status_ui(self) -> None:
        status = self._status
        if status.debugger_installed:
            self.status_tag.setText("已安装")
            set_prop(self.status_tag, "tone", "success")
            message_tone = "success"
        elif status.keil_found:
            self.status_tag.setText("未安装")
            set_prop(self.status_tag, "tone", "warning")
            message_tone = "warning"
        else:
            self.status_tag.setText("未找到 Keil")
            set_prop(self.status_tag, "tone", "error")
            message_tone = "error"
        self.status_message.setText(status.detail_msg)
        set_prop(self.status_message, "tone", message_tone)
        self.install_button.setEnabled(status.keil_found)
        self.install_button.setText(
            "重新安装调试器" if status.debugger_installed else "添加调试器"
        )
        self.remove_button.setEnabled(status.keil_found)

    # ------------------------------------------------------------- install/remove
    def _set_feedback(self, message: str, tone: str) -> None:
        self.status_message.setText(message)
        set_prop(self.status_message, "tone", tone)

    def _install(self) -> None:
        self._status = check_status(self._root)
        if not self._status.keil_found:
            self._refresh_status_ui()
            return
        driver_path = asset_path("CMSIS_DAP.dll")
        try:
            embedded = driver_path.read_bytes()
        except OSError as exc:
            self._set_feedback(f"内置 32 位无线驱动不可用：{exc}", "error")
            self.toast_requested.emit("内置无线驱动不可用", "error")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, message = install_debugger(self._root, embedded)
        finally:
            QApplication.restoreOverrideCursor()
        self._status = check_status(self._root)
        self._refresh_status_ui()
        self._set_feedback(message, "success" if ok else "error")
        if ok:
            device = self._network.current_device
            if device is not None:
                update_fallback_target(
                    self._root, device.ip, device.dap_port, device.device_name
                )
            self.toast_requested.emit("已向 Keil 注册 ESP-WLE-Debug 调试器", "success")
        else:
            self.toast_requested.emit("添加调试器失败，请查看页面说明", "error")

    def _remove(self) -> None:
        self._status = check_status(self._root)
        if not self._status.keil_found:
            self._refresh_status_ui()
            return
        answer = QMessageBox.question(
            self,
            "确认删除调试器",
            "将从 Keil 中移除「ESP-WLE-Debug」，清理 ARM\\ESP_WLE 目录并恢复 TOOLS.INI。\n\n"
            "删除前请先关闭 Keil uVision。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, message = remove_debugger(self._root)
        finally:
            QApplication.restoreOverrideCursor()
        self._status = check_status(self._root)
        self._refresh_status_ui()
        self._set_feedback(message, "success" if ok else "error")
        self.toast_requested.emit(
            "已删除 ESP-WLE-Debug 调试器" if ok else "删除调试器未完成",
            "success" if ok else "error",
        )

    # ------------------------------------------------------------- telemetry poll
    def _reset_telemetry(self, message: str = "尚未检测到 Keil 会话") -> None:
        self.telemetry_tag.setText("空闲")
        set_prop(self.telemetry_tag, "tone", "neutral")
        self.telemetry_stage.setText(message)
        self.telemetry_sub.setText(
            "在 Keil → Options for Target → Debug 中选择「ESP-WLE-Debug」后点击 Download 或 Debug。"
        )
        self.clock_tile.set_value("--", "Keil 配置调试时钟")
        self.dpidr_tile.set_value("--", "Keil 读到的 SWD DP ID")
        self.session_tile.set_value("--", "当前烧录传输字节")
        self.io_tile.set_value("--", "RX --")
        self.telemetry_progress.setRange(0, 100)
        self.telemetry_progress.setValue(0)
        self.progress_label.setText("空闲")

    def poll_telemetry(self) -> None:
        telemetry = self._network.read_keil_telemetry()
        alive = False
        if telemetry is not None and telemetry.session_active and telemetry.last_update_ms:
            try:
                alive = (tick_count64() - telemetry.last_update_ms) < 15000
            except Exception:
                alive = False
        self._telemetry_alive = alive
        if not alive or telemetry is None:
            self._reset_telemetry()
            if self._network.shm_error:
                self.telemetry_hint.setText(
                    "共享内存不可用：" + self._network.shm_error
                )
            else:
                self.telemetry_hint.setText(
                    "数据来源：Keil ESP-WLE 桥接驱动写入的本地共享内存。"
                )
            return

        self.telemetry_tag.setText("会话活跃")
        set_prop(self.telemetry_tag, "tone", "success")
        stage_names = {
            0: "Keil 已连接，等待操作",
            1: "Keil 正在连接目标…",
            2: telemetry.status_text or "Keil 正在烧录传输…",
            3: telemetry.status_text or "Keil 调试连接就绪",
        }
        self.telemetry_stage.setText(
            stage_names.get(telemetry.stage, telemetry.status_text or "Keil 会话活跃中")
        )
        self.telemetry_sub.setText(
            f"Keil PID {telemetry.keil_pid}  ·  最近更新 {telemetry.last_update_ms} ms  ·  "
            f"块写入次数 {telemetry.block_write_cnt}"
        )
        if telemetry.swj_clock_hz >= 1_000_000:
            clock_text = f"{telemetry.swj_clock_hz / 1_000_000:.2f} MHz"
        elif telemetry.swj_clock_hz > 0:
            clock_text = f"{telemetry.swj_clock_hz // 1000} kHz"
        else:
            clock_text = "--"
        self.clock_tile.set_value(clock_text, "Keil 配置调试时钟")
        self.dpidr_tile.set_value(
            f"0x{telemetry.target_dpidr:08X}", "Keil 读到的 SWD DP ID"
        )
        self.session_tile.set_value(
            human_bytes(telemetry.session_bytes), "当前烧录传输字节"
        )
        self.io_tile.set_value(
            human_bytes(telemetry.tx_bytes),
            f"RX {human_bytes(telemetry.rx_bytes)}",
        )
        if telemetry.stage == 2:
            self.telemetry_progress.setRange(0, 0)
            self.progress_label.setText("正在烧录传输…")
        else:
            self.telemetry_progress.setRange(0, 100)
            self.telemetry_progress.setValue(100 if telemetry.stage == 3 else 0)
            self.progress_label.setText(
                "调试就绪" if telemetry.stage == 3 else "连接 / 等待"
            )
        self.telemetry_hint.setText(
            "数据来源：Keil ESP-WLE 桥接驱动写入的本地共享内存（15 秒无更新视为空闲）。"
        )
