"""Visual hardware wiring diagrams for ESP32-S3 and ESP8266 probes."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..widgets import ScrollPage, divider, label, make_card, make_tag

# Wire color palette (consistent across diagrams and tables)
_C_3V3 = "#DC2626"     # Red - 3.3V power
_C_5V = "#EA580C"      # Orange - 5V power
_C_GND = "#334155"     # Slate - Ground
_C_CLK = "#2563EB"     # Blue - SWCLK
_C_DIO = "#059669"     # Emerald - SWDIO
_C_RST = "#7C3AED"     # Violet - NRST
_C_TX = "#D97706"      # Amber - UART TX -> RX
_C_RX = "#0891B2"      # Cyan - UART RX <- TX
_C_AUX = "#64748B"     # Gray - Strap / note


@dataclass(frozen=True, slots=True)
class PinRow:
    signal: str
    color: str
    esp_label: str
    esp_gpio: str
    target_pin: str
    note: str


@dataclass(frozen=True, slots=True)
class BoardWiringSpec:
    key: str
    button_title: str
    badge: str
    subtitle: str
    rows: tuple[PinRow, ...]
    tips: tuple[str, ...]


BOARD_SPECS: dict[str, BoardWiringSpec] = {
    "s3": BoardWiringSpec(
        key="s3",
        button_title="ESP32-S3 · 44引脚标准板",
        badge="DevKitC-1",
        subtitle="USB 口朝下放置，全部对外调试与供电信号集中在左侧 J1 排针，杜邦线整洁出线。",
        rows=(
            PinRow("VCC 3.3V", _C_3V3, "左侧 J1 · 第 1/2 脚", "3V3", "3V3", "供 3.3V 目标板（已有外部供电时勿并接）"),
            PinRow("SWCLK", _C_CLK, "左侧 J1 · 第 4 脚 (丝印 4)", "GPIO4", "SWCLK", "SWD 时钟线（固件默认最低驱动强度防振铃）"),
            PinRow("SWDIO", _C_DIO, "左侧 J1 · 第 5 脚 (丝印 5)", "GPIO5", "SWDIO", "SWD 双向数据线（内部上拉）"),
            PinRow("NRST", _C_RST, "左侧 J1 · 第 6 脚 (丝印 6)", "GPIO6", "NRST", "可选；不接也支持两线软复位停机"),
            PinRow("UART TX", _C_TX, "左侧 J1 · 第 10 脚 (丝印 17)", "GPIO17", "RX (如 PA10)", "交叉连接：ESP U1TXD → 目标板 RX"),
            PinRow("UART RX", _C_RX, "左侧 J1 · 第 11 脚 (丝印 18)", "GPIO18", "TX (如 PA9)", "交叉连接：ESP U1RXD ← 目标板 TX"),
            PinRow("VCC 5V", _C_5V, "左侧 J1 · 第 21 脚 (丝印 5V)", "5V", "5V (可选)", "仅供电用，注意 IO 仍为 3.3V 电平"),
            PinRow("GND", _C_GND, "左侧 J1 · 第 22 脚 (丝印 G)", "GND", "GND", "必须就近共地，并与 SWCLK/SWDIO 并排走线"),
        ),
        tips=(
            "板载状态灯为 WS2812 RGB 彩灯：v1.0 在 GPIO48（J3-16），v1.1 在 GPIO38（J3-10），固件默认双引脚同步驱动，上电即用。",
            "ESP32-S3 GPIO 仅为 3.3V 逻辑电平（不耐受 5V），直连 STM32/GD32 等 3.3V 芯片完全安全。",
            "小车/多板共电场景下，请从目标 STM32 的 GND 就近拉一根短线直连 ESP GND，不要只靠电源模块绕远路共地。",
        ),
    ),
    "esp01": BoardWiringSpec(
        key="esp01",
        button_title="ESP8266 · ESP-01 / 01S",
        badge="8引脚迷你版",
        subtitle="仅引出 4 个可用 IO（UART0 占用 GPIO1/3），因此 SWD 复用启动引脚 GPIO0/GPIO2。",
        rows=(
            PinRow("SWCLK", _C_CLK, "2×4 排针 · IO2", "GPIO2", "SWCLK", "启动脚，上电时须保持高电平"),
            PinRow("SWDIO", _C_DIO, "2×4 排针 · IO0", "GPIO0", "SWDIO", "启动脚，上电时勿被目标板拉低"),
            PinRow("UART TX", _C_TX, "2×4 排针 · TX", "GPIO1", "RX (如 PA10)", "固定 U0TXD，交叉接目标 RX"),
            PinRow("UART RX", _C_RX, "2×4 排针 · RX", "GPIO3", "TX (如 PA9)", "固定 U0RXD，交叉接目标 TX"),
            PinRow("VCC 3.3V", _C_3V3, "2×4 排针 · 3V3", "3V3", "3V3 (限 3.3V!)", "ESP8266 严禁接 5V，否则立即烧毁"),
            PinRow("CH_PD (EN)", _C_AUX, "2×4 排针 · EN", "CH_PD", "接 3.3V", "ESP-01 必须拉高/接 3.3V 才能启动（01S 已内置上拉）"),
            PinRow("GND", _C_GND, "2×4 排针 · GND", "GND", "GND", "就近与目标板共地"),
            PinRow("NRST", _C_RST, "未引出", "无", "不接", "ESP-01S 无多余 IO，客户端自动走两线软复位"),
        ),
        tips=(
            "ESP-01 接通电源前必须保证 CH_PD 接 3.3V、GPIO0 和 GPIO2 处于高电平（未被目标芯片下拉），否则会进入下载模式或启动失败。",
            "严禁给 ESP-01/01S 接入 5V 电源；WiFi 发射瞬间电流可达 300mA+，建议在 3V3/GND 就近并联 100µF~470µF 电容。",
            "若与小车等强干扰系统共用电源，建议将 SWD 设为「自动降频抗干扰」或 100kHz/50kHz，并确保短线直连 GND。",
        ),
    ),
    "esp12e": BoardWiringSpec(
        key="esp12e",
        button_title="ESP8266 · ESP-12E / NodeMCU",
        badge="引脚充裕",
        subtitle="固件默认与 ESP-01 保持同一套引脚；可在 Web 后台自定义 SWD 引脚或开启 UART0 Swap。",
        rows=(
            PinRow("SWCLK", _C_CLK, "丝印 D4 (默认)", "GPIO2", "SWCLK", "可在 Web 后台改用 D1(GPIO5)/D5(GPIO14) 等"),
            PinRow("SWDIO", _C_DIO, "丝印 D3 (默认)", "GPIO0", "SWDIO", "可在 Web 后台改用 D2(GPIO4)/D6(GPIO12) 等"),
            PinRow("UART TX", _C_TX, "丝印 TX (默认)", "GPIO1", "RX (如 PA10)", "开启 Swap 后为 D8 (GPIO15)"),
            PinRow("UART RX", _C_RX, "丝印 RX (默认)", "GPIO3", "TX (如 PA9)", "开启 Swap 后为 D7 (GPIO13)"),
            PinRow("NRST", _C_RST, "可选 (默认未启用)", "可配", "NRST", "可在 Web 后台指定 D0(GPIO16) 或其他安全 IO"),
            PinRow("VCC 3.3V", _C_3V3, "丝印 3V3", "3V3", "3V3", "ESP8266 逻辑电平与供电为 3.3V"),
            PinRow("GND", _C_GND, "丝印 G / GND", "GND", "GND", "就近与目标板共地"),
        ),
        tips=(
            "GPIO6–GPIO11 连接内部 SPI Flash，严禁用于 SWD 或外接信号；GPIO16 为慢速 RTC 引脚，仅适合做 NRST 或单色 LED。",
            "如果觉得 GPIO0/GPIO2 影响上电启动，推荐在 Web 管理后台将 SWCLK/SWDIO 切换到 D5(GPIO14)/D6(GPIO12) 或 D1(GPIO5)/D2(GPIO4)。",
            "小车等强干扰系统同样建议短线就近共地，并保持客户端「烧录前两线软复位停机」开启。",
        ),
    ),
}


def _mono_font(size: float, bold: bool = False) -> QFont:
    font = QFont("Consolas")
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSizeF(size)
    font.setBold(bold)
    return font


def _ui_font(size: float, bold: bool = False) -> QFont:
    font = QFont("Microsoft YaHei UI")
    font.setPointSizeF(size)
    font.setBold(bold)
    return font


class WiringDiagramWidget(QWidget):
    """High-DPI vector wiring diagram drawn with QPainter."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._board = "s3"
        self.setMinimumHeight(330)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_board(self, board_key: str) -> None:
        if board_key in BOARD_SPECS and board_key != self._board:
            self._board = board_key
            self.update()

    @property
    def board(self) -> str:
        return self._board

    def sizeHint(self) -> QSize:
        return QSize(820, 340)

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        painter.setBrush(QColor("#F8FAFC"))
        painter.setPen(QPen(QColor("#E2E8F0"), 1.2))
        painter.drawRoundedRect(rect, 14, 14)

        # Subtle dot grid background
        painter.setPen(QPen(QColor("#E2E8F0"), 1.4))
        step = 22.0
        y = rect.top() + 18
        while y < rect.bottom() - 12:
            x = rect.left() + 18
            while x < rect.right() - 12:
                painter.drawPoint(QPointF(x, y))
                x += step
            y += step

        if self._board == "s3":
            self._draw_s3(painter, rect)
        elif self._board == "esp01":
            self._draw_esp01(painter, rect)
        else:
            self._draw_esp12e(painter, rect)
        painter.end()

    # -------------------------------------------------------- helper primitives
    @staticmethod
    def _draw_wire(
        painter: QPainter,
        start: QPointF,
        end: QPointF,
        color: str,
        elbow_x: float,
        tag_text: str = "",
        dashed: bool = False,
    ) -> None:
        pen = QPen(QColor(color), 2.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if dashed:
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        path = QPainterPath(start)
        path.lineTo(QPointF(elbow_x, start.y()))
        path.lineTo(QPointF(elbow_x, end.y()))
        path.lineTo(end)
        painter.drawPath(path)

        # Endpoint pads
        painter.setBrush(QColor(color))
        painter.setPen(QPen(QColor("#FFFFFF"), 1.4))
        painter.drawEllipse(start, 4.4, 4.4)
        painter.drawEllipse(end, 4.4, 4.4)

        if tag_text:
            mx = (start.x() + elbow_x) * 0.5
            my = start.y() - 9
            painter.setFont(_ui_font(8.0, True))
            metrics = painter.fontMetrics()
            tw = metrics.horizontalAdvance(tag_text) + 10
            pill = QRectF(mx - tw / 2, my - 8, tw, 15)
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(QPen(QColor(color), 1.0))
            painter.drawRoundedRect(pill, 4, 4)
            painter.setPen(QColor(color))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, tag_text)

    @staticmethod
    def _draw_target_box(
        painter: QPainter,
        box: QRectF,
        pin_specs: list[tuple[str, str, float]],
    ) -> dict[str, QPointF]:
        """Draw the right-hand Target MCU block and return pin connection anchors."""
        painter.setBrush(QColor("#FFFFFF"))
        painter.setPen(QPen(QColor("#CBD5E1"), 1.6))
        painter.drawRoundedRect(box, 12, 12)

        header = QRectF(box.left(), box.top(), box.width(), 44)
        clip = QPainterPath()
        clip.addRoundedRect(box, 12, 12)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(header, QColor("#0F172A"))
        painter.restore()

        painter.setPen(QColor("#FFFFFF"))
        painter.setFont(_ui_font(10.0, True))
        painter.drawText(
            QRectF(box.left() + 14, box.top() + 5, box.width() - 28, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "目标单片机 (MCU)",
        )
        painter.setPen(QColor("#94A3B8"))
        painter.setFont(_ui_font(7.8))
        painter.drawText(
            QRectF(box.left() + 14, box.top() + 23, box.width() - 28, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "STM32 / GD32 / Cortex-M",
        )

        anchors: dict[str, QPointF] = {}
        for key, label_txt, color_hex_y in pin_specs:
            # pin_specs tuple is (key, label_text, y_coord)
            pt = QPointF(box.left(), color_hex_y)
            anchors[key] = pt
            painter.setBrush(QColor("#F1F5F9"))
            painter.setPen(QPen(QColor("#94A3B8"), 1.1))
            painter.drawRoundedRect(QRectF(box.left() + 10, color_hex_y - 10, box.width() - 20, 20), 5, 5)
            painter.setPen(QColor("#1E293B"))
            painter.setFont(_mono_font(8.6, True))
            painter.drawText(
                QRectF(box.left() + 16, color_hex_y - 10, box.width() - 32, 20),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label_txt,
            )
        return anchors

    # ------------------------------------------------------------ ESP32-S3 view
    def _draw_s3(self, painter: QPainter, rect: QRectF) -> None:
        w = rect.width()
        h = rect.height()
        left_x = rect.left() + max(24.0, w * 0.04)
        board_w = min(295.0, max(255.0, w * 0.31))
        board_h = h - 38.0
        board = QRectF(left_x, rect.top() + 19.0, board_w, board_h)

        target_w = min(225.0, max(180.0, w * 0.24))
        target_x = rect.right() - target_w - max(24.0, w * 0.04)
        target = QRectF(target_x, rect.top() + 19.0, target_w, board_h)

        # Board PCB silhouette
        painter.setBrush(QColor("#1E293B"))
        painter.setPen(QPen(QColor("#0F172A"), 1.8))
        painter.drawRoundedRect(board, 12, 12)

        # Left content column inside PCB (zero overlap with right-edge pin pills)
        info_w = board.width() - 114.0
        info_x = board.left() + 14.0

        mod = QRectF(info_x, board.top() + 26, info_w, 86)
        painter.setBrush(QColor("#E2E8F0"))
        painter.setPen(QPen(QColor("#94A3B8"), 1.2))
        painter.drawRoundedRect(mod, 6, 6)
        painter.setPen(QColor("#0F172A"))
        painter.setFont(_ui_font(8.5, True))
        painter.drawText(mod, Qt.AlignmentFlag.AlignCenter, "ESP32-S3\n44引脚标准板\nDevKitC-1")

        # RGB LED badge
        rgb = QRectF(info_x, board.top() + 128, info_w, 48)
        painter.setBrush(QColor("#0F172A"))
        painter.setPen(QPen(QColor("#F59E0B"), 1.1))
        painter.drawRoundedRect(rgb, 6, 6)
        painter.setPen(QColor("#FBBF24"))
        painter.setFont(_ui_font(7.5, True))
        painter.drawText(rgb, Qt.AlignmentFlag.AlignCenter, "WS2812 RGB 灯\nv1.0 IO48\nv1.1 IO38")

        # Orientation hint + bottom USB ports indicator
        painter.setPen(QColor("#CBD5E1"))
        painter.setFont(_ui_font(7.1))
        painter.drawText(
            QRectF(info_x, board.bottom() - 56, info_w, 30),
            Qt.AlignmentFlag.AlignCenter,
            "USB 口朝下\n左侧 J1 排针出线",
        )
        cx_usb = info_x + info_w * 0.5
        for dx in (-22, 22):
            usb = QRectF(cx_usb + dx - 13, board.bottom() - 16, 26, 16)
            painter.setBrush(QColor("#94A3B8"))
            painter.setPen(QPen(QColor("#475569"), 1.0))
            painter.drawRoundedRect(usb, 3, 3)

        # J1 pins along right edge, vertically aligned with right target anchors
        pins = [
            ("3v3", "J1-1/2 · 3V3", _C_3V3, False, "3.3V供电"),
            ("clk", "J1-4 · IO4", _C_CLK, False, "SWCLK"),
            ("dio", "J1-5 · IO5", _C_DIO, False, "SWDIO"),
            ("rst", "J1-6 · IO6", _C_RST, True, "NRST(可选)"),
            ("tx", "J1-10 · IO17", _C_TX, False, "TX→RX"),
            ("rx", "J1-11 · IO18", _C_RX, False, "RX←TX"),
            ("5v", "J1-21 · 5V", _C_5V, True, "5V(可选)"),
            ("gnd", "J1-22 · GND", _C_GND, False, "就近GND"),
        ]
        t_start = target.top() + 62
        t_step = (target.height() - 80) / (len(pins) - 1)

        target_pin_defs = [
            ("3v3", "3V3 (供电)", t_start + 0 * t_step),
            ("clk", "SWCLK", t_start + 1 * t_step),
            ("dio", "SWDIO", t_start + 2 * t_step),
            ("rst", "NRST (可选)", t_start + 3 * t_step),
            ("tx", "UART RX (如PA10)", t_start + 4 * t_step),
            ("rx", "UART TX (如PA9)", t_start + 5 * t_step),
            ("5v", "5V (可选)", t_start + 6 * t_step),
            ("gnd", "GND (短线直连)", t_start + 7 * t_step),
        ]
        t_anchors = self._draw_target_box(painter, target, target_pin_defs)

        gap_left = board.right() + 18
        gap_right = target.left() - 18
        for idx, (pkey, plabel, color, dashed, tag) in enumerate(pins):
            py = t_anchors[pkey].y()
            p_anchor = QPointF(board.right(), py)
            painter.setBrush(QColor(color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(board.right() - 92, py - 9, 86, 18), 4, 4)
            painter.setPen(QColor("#FFFFFF"))
            painter.setFont(_mono_font(7.4, True))
            painter.drawText(
                QRectF(board.right() - 90, py - 9, 82, 18),
                Qt.AlignmentFlag.AlignCenter,
                plabel,
            )
            elbow = (gap_left + gap_right) * 0.5
            self._draw_wire(painter, p_anchor, t_anchors[pkey], color, elbow, tag, dashed=dashed)

    # ------------------------------------------------------------- ESP-01 view
    def _draw_esp01(self, painter: QPainter, rect: QRectF) -> None:
        w = rect.width()
        h = rect.height()
        left_x = rect.left() + max(28.0, w * 0.05)
        board_w = min(250.0, max(205.0, w * 0.27))
        board_h = h - 54.0
        board = QRectF(left_x, rect.top() + 27.0, board_w, board_h)

        target_w = min(220.0, max(175.0, w * 0.23))
        target_x = rect.right() - target_w - max(28.0, w * 0.05)
        target = QRectF(target_x, rect.top() + 34.0, target_w, board_h - 14.0)

        # PCB body
        painter.setBrush(QColor("#0F172A"))
        painter.setPen(QPen(QColor("#020617"), 1.6))
        painter.drawRoundedRect(board, 10, 10)

        # PCB antenna pattern at top
        ant_box = QRectF(board.left() + 18, board.top() + 14, board.width() - 36, 40)
        painter.setPen(QPen(QColor("#F59E0B"), 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        ap = QPainterPath(QPointF(ant_box.left(), ant_box.bottom() - 4))
        seg = ant_box.width() / 8
        for i in range(4):
            x0 = ant_box.left() + i * 2 * seg
            ap.lineTo(x0, ant_box.top() + 4)
            ap.lineTo(x0 + seg, ant_box.top() + 4)
            ap.lineTo(x0 + seg, ant_box.bottom() - 4)
            ap.lineTo(x0 + 2 * seg, ant_box.bottom() - 4)
        painter.drawPath(ap)

        painter.setPen(QColor("#E2E8F0"))
        painter.setFont(_ui_font(9.2, True))
        painter.drawText(
            QRectF(board.left(), board.top() + 62, board.width(), 22),
            Qt.AlignmentFlag.AlignCenter,
            "ESP-01 / ESP-01S (俯视 2×4)",
        )

        # Exact 2x4 physical header layout (bottom half of board)
        hdr_box = QRectF(board.left() + 18, board.top() + 94, board.width() - 36, 132)
        painter.setBrush(QColor("#1E293B"))
        painter.setPen(QPen(QColor("#475569"), 1.2))
        painter.drawRoundedRect(hdr_box, 8, 8)

        row_defs = [
            [("TX", "GPIO1", _C_TX), ("CH_PD", "接3.3V", _C_AUX), ("RST", "悬空", _C_AUX), ("3V3", "3.3V", _C_3V3)],
            [("GND", "GND", _C_GND), ("IO2", "SWCLK", _C_CLK), ("IO0", "SWDIO", _C_DIO), ("RX", "GPIO3", _C_RX)],
        ]
        col_w = hdr_box.width() / 4
        row_h = hdr_box.height() / 2
        for r_idx, cols in enumerate(row_defs):
            for c_idx, (top_txt, sub_txt, col) in enumerate(cols):
                cx = hdr_box.left() + c_idx * col_w + col_w / 2
                cy = hdr_box.top() + r_idx * row_h + row_h / 2
                painter.setBrush(QColor(col))
                painter.setPen(QPen(QColor("#FFFFFF"), 1.4))
                painter.drawEllipse(QPointF(cx, cy - 8), 8, 8)
                painter.setPen(QColor("#FFFFFF"))
                painter.setFont(_mono_font(7.3, True))
                painter.drawText(QRectF(cx - col_w / 2, cy + 2, col_w, 13), Qt.AlignmentFlag.AlignCenter, top_txt)
                painter.setPen(QColor("#CBD5E1"))
                painter.setFont(_ui_font(6.8))
                painter.drawText(QRectF(cx - col_w / 2, cy + 14, col_w, 13), Qt.AlignmentFlag.AlignCenter, sub_txt)

        # Bottom warning pill
        warn_box = QRectF(board.left() + 14, board.bottom() - 40, board.width() - 28, 28)
        painter.setBrush(QColor("#451A03"))
        painter.setPen(QPen(QColor("#F59E0B"), 1.0))
        painter.drawRoundedRect(warn_box, 6, 6)
        painter.setPen(QColor("#FDE68A"))
        painter.setFont(_ui_font(7.5, True))
        painter.drawText(warn_box, Qt.AlignmentFlag.AlignCenter, "严禁接 5V！IO0/IO2 上电须高电平")

        # Right target MCU box
        t_pins = [
            ("3v3", "3V3 (严禁5V)", target.top() + 66),
            ("clk", "SWCLK", target.top() + 104),
            ("dio", "SWDIO", target.top() + 142),
            ("tx", "UART RX (如PA10)", target.top() + 180),
            ("rx", "UART TX (如PA9)", target.top() + 218),
            ("gnd", "GND (短线直连)", target.top() + 256),
        ]
        t_anchors = self._draw_target_box(painter, target, t_pins)

        # Clean wire fan-out from right side of board representation
        out_pins = [
            ("3v3", "3V3", _C_3V3, False, "3.3V供电"),
            ("clk", "IO2 (SWCLK)", _C_CLK, False, "SWCLK"),
            ("dio", "IO0 (SWDIO)", _C_DIO, False, "SWDIO"),
            ("tx", "TX (GPIO1)", _C_TX, False, "TX→RX"),
            ("rx", "RX (GPIO3)", _C_RX, False, "RX←TX"),
            ("gnd", "GND", _C_GND, False, "就近GND"),
        ]
        gap_left = board.right() + 18
        gap_right = target.left() - 18
        for idx, (pkey, _lbl, color, dashed, tag) in enumerate(out_pins):
            py = t_pins[idx][2]
            elbow = gap_left + (gap_right - gap_left) * (0.45 + 0.05 * (idx % 3))
            self._draw_wire(painter, QPointF(board.right(), py), t_anchors[pkey], color, elbow, tag, dashed=dashed)

    # ------------------------------------------------------------ ESP-12E view
    def _draw_esp12e(self, painter: QPainter, rect: QRectF) -> None:
        w = rect.width()
        h = rect.height()
        left_x = rect.left() + max(24.0, w * 0.04)
        board_w = min(295.0, max(255.0, w * 0.31))
        board_h = h - 38.0
        board = QRectF(left_x, rect.top() + 19.0, board_w, board_h)

        target_w = min(225.0, max(180.0, w * 0.24))
        target_x = rect.right() - target_w - max(24.0, w * 0.04)
        target = QRectF(target_x, rect.top() + 19.0, target_w, board_h)

        painter.setBrush(QColor("#1E293B"))
        painter.setPen(QPen(QColor("#0F172A"), 1.6))
        painter.drawRoundedRect(board, 12, 12)

        info_w = board.width() - 108.0
        info_x = board.left() + 14.0

        mod = QRectF(info_x, board.top() + 26, info_w, 72)
        painter.setBrush(QColor("#E2E8F0"))
        painter.setPen(QPen(QColor("#94A3B8"), 1.2))
        painter.drawRoundedRect(mod, 6, 6)
        painter.setPen(QColor("#0F172A"))
        painter.setFont(_ui_font(8.1, True))
        painter.drawText(mod, Qt.AlignmentFlag.AlignCenter, "ESP-12E / NodeMCU\n(默认兼容 ESP-01)")

        note_box = QRectF(info_x, board.top() + 114, info_w, 96)
        painter.setBrush(QColor("#0F172A"))
        painter.setPen(QPen(QColor("#38BDF8"), 1.0))
        painter.drawRoundedRect(note_box, 6, 6)
        painter.setPen(QColor("#BAE6FD"))
        painter.setFont(_ui_font(7.2, True))
        painter.drawText(
            note_box.adjusted(6, 6, -6, -6),
            Qt.AlignmentFlag.AlignCenter,
            "Web 后台可改引脚：\n"
            "SWD 推荐：\nD5(IO14) / D6(IO12)\n"
            "UART Swap：\nD8(TX) / D7(RX)\n"
            "避开 IO6–IO11",
        )

        # Pins on right edge of board
        pins = [
            ("3v3", "3V3", _C_3V3, False, "3.3V供电"),
            ("clk", "D4 · IO2", _C_CLK, False, "SWCLK"),
            ("dio", "D3 · IO0", _C_DIO, False, "SWDIO"),
            ("rst", "D0 · IO16", _C_RST, True, "NRST(可配)"),
            ("tx", "TX · IO1", _C_TX, False, "TX→RX"),
            ("rx", "RX · IO3", _C_RX, False, "RX←TX"),
            ("gnd", "G · GND", _C_GND, False, "就近GND"),
        ]
        t_start = target.top() + 62
        t_step = (target.height() - 80) / (len(pins) - 1)
        t_pins = [
            ("3v3", "3V3 (供电)", t_start + 0 * t_step),
            ("clk", "SWCLK", t_start + 1 * t_step),
            ("dio", "SWDIO", t_start + 2 * t_step),
            ("rst", "NRST (可选)", t_start + 3 * t_step),
            ("tx", "UART RX (如PA10)", t_start + 4 * t_step),
            ("rx", "UART TX (如PA9)", t_start + 5 * t_step),
            ("gnd", "GND (短线直连)", t_start + 6 * t_step),
        ]
        t_anchors = self._draw_target_box(painter, target, t_pins)

        gap_left = board.right() + 18
        gap_right = target.left() - 18
        for idx, (pkey, plabel, color, dashed, tag) in enumerate(pins):
            py = t_anchors[pkey].y()
            painter.setBrush(QColor(color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(board.right() - 86, py - 9, 80, 18), 4, 4)
            painter.setPen(QColor("#FFFFFF"))
            painter.setFont(_mono_font(7.4, True))
            painter.drawText(
                QRectF(board.right() - 84, py - 9, 76, 18),
                Qt.AlignmentFlag.AlignCenter,
                plabel,
            )
            elbow = (gap_left + gap_right) * 0.5
            self._draw_wire(painter, QPointF(board.right(), py), t_anchors[pkey], color, elbow, tag, dashed=dashed)


class WiringPage(ScrollPage):
    """Board pinout selector, vector wiring diagram, table, and hardware tips."""

    def __init__(self) -> None:
        super().__init__()
        self._current_board = "s3"

        # ----------------------------------------------------- diagram card
        self.board_tag = make_tag(BOARD_SPECS["s3"].badge, "info")
        diagram_card, diagram_layout = make_card(
            "硬件接线图",
            "点击切换板卡型号，无需再翻找文档对照引脚",
            trailing=self.board_tag,
        )

        selector_row = QHBoxLayout()
        selector_row.setSpacing(8)
        self._board_group = QButtonGroup(self)
        self._board_group.setExclusive(True)
        self._board_buttons: dict[str, QPushButton] = {}
        for key in ("s3", "esp01", "esp12e"):
            spec = BOARD_SPECS[key]
            btn = QPushButton(spec.button_title)
            btn.setCheckable(True)
            btn.setProperty("kind", "soft")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton { padding: 7px 14px; border-radius: 9px; font-weight: 600; }"
                "QPushButton:checked { background: #2563EB; color: #FFFFFF; border: 1px solid #2563EB; }"
            )
            btn.clicked.connect(lambda _checked=False, b=key: self.select_board(b))
            self._board_group.addButton(btn)
            self._board_buttons[key] = btn
            selector_row.addWidget(btn)
        selector_row.addStretch(1)
        diagram_layout.addLayout(selector_row)

        self.board_subtitle = label(BOARD_SPECS["s3"].subtitle, "caption", wrap=True)
        diagram_layout.addWidget(self.board_subtitle)

        self.diagram = WiringDiagramWidget()
        diagram_layout.addWidget(self.diagram)
        self.body.addWidget(diagram_card)

        # ------------------------------------------------------- pin table
        table_card, table_layout = make_card(
            "引脚对应表", "与当前所选开发板固件默认映射保持一致"
        )
        self._table_host = QWidget()
        self._table_grid = QGridLayout(self._table_host)
        self._table_grid.setContentsMargins(0, 0, 0, 0)
        self._table_grid.setHorizontalSpacing(14)
        self._table_grid.setVerticalSpacing(8)
        self._table_grid.setColumnStretch(4, 1)
        table_layout.addWidget(self._table_host)
        self.body.addWidget(table_card)

        # ------------------------------------------------------------ tips
        tip_frame = QFrame()
        tip_frame.setProperty("infoBox", True)
        tip_layout = QVBoxLayout(tip_frame)
        tip_layout.setContentsMargins(16, 13, 16, 13)
        tip_layout.setSpacing(6)
        tip_layout.addWidget(label("接线与抗干扰注意事项", "value"))
        self._tips_container = QVBoxLayout()
        self._tips_container.setSpacing(4)
        tip_layout.addLayout(self._tips_container)
        self.body.addWidget(tip_frame)
        self.body.addStretch(1)

        self.select_board("s3")

    def select_board(self, board_key: str) -> None:
        if board_key not in BOARD_SPECS:
            return
        self._current_board = board_key
        spec = BOARD_SPECS[board_key]
        self._board_buttons[board_key].setChecked(True)
        self.board_tag.setText(spec.badge)
        self.board_subtitle.setText(spec.subtitle)
        self.diagram.set_board(board_key)
        self._rebuild_table(spec)
        self._rebuild_tips(spec)

    def _rebuild_table(self, spec: BoardWiringSpec) -> None:
        while self._table_grid.count():
            item = self._table_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        headers = ("功能信号", "ESP 排针 / 丝印", "ESP GPIO", "目标板引脚", "说明")
        for col, text in enumerate(headers):
            hdr = label(text, "caption")
            hdr.setStyleSheet("font-weight: 700; color: #64748B;")
            self._table_grid.addWidget(hdr, 0, col)

        sep = divider()
        self._table_grid.addWidget(sep, 1, 0, 1, 5)

        for idx, row in enumerate(spec.rows):
            grid_row = idx + 2
            sig_widget = QWidget()
            sig_layout = QHBoxLayout(sig_widget)
            sig_layout.setContentsMargins(0, 0, 0, 0)
            sig_layout.setSpacing(7)
            dot = QLabel()
            dot.setFixedSize(10, 10)
            dot.setStyleSheet(f"background: {row.color}; border-radius: 5px;")
            sig_layout.addWidget(dot)
            sig_lbl = label(row.signal, "value")
            sig_lbl.setStyleSheet("font-weight: 600;")
            sig_layout.addWidget(sig_lbl)
            sig_layout.addStretch(1)
            self._table_grid.addWidget(sig_widget, grid_row, 0)

            self._table_grid.addWidget(label(row.esp_label, "caption"), grid_row, 1)

            gpio_lbl = label(row.esp_gpio, "mono")
            gpio_lbl.setStyleSheet(
                f"color: {row.color}; background: #F1F5F9; border-radius: 5px; padding: 2px 7px; font-weight: 700;"
            )
            self._table_grid.addWidget(gpio_lbl, grid_row, 2, Qt.AlignmentFlag.AlignLeft)
            self._table_grid.addWidget(label(row.target_pin, "mono"), grid_row, 3)
            self._table_grid.addWidget(label(row.note, "caption", wrap=True), grid_row, 4)

    def _rebuild_tips(self, spec: BoardWiringSpec) -> None:
        while self._tips_container.count():
            item = self._tips_container.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        for tip_text in spec.tips:
            self._tips_container.addWidget(label(f"•  {tip_text}", "caption", wrap=True))
