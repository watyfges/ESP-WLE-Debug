"""Reusable layout helpers, cards, tags, drop zone and toast."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QDragEnterEvent, QDropEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .icons import pixmap


def label(
    text: str = "",
    role: str | None = None,
    *,
    wrap: bool = False,
    selectable: bool = False,
    object_name: str | None = None,
) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        widget.setProperty("role", role)
    if object_name:
        widget.setObjectName(object_name)
    if wrap:
        widget.setWordWrap(True)
    if selectable:
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def set_prop(widget: QWidget, name: str, value: object) -> None:
    widget.setProperty(name, value)
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def make_tag(text: str, tone: str = "neutral") -> QLabel:
    tag = label(text, "tag")
    set_prop(tag, "tone", tone)
    return tag


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("Divider")
    line.setFixedHeight(1)
    return line


def make_card(
    title: str | None = None,
    subtitle: str | None = None,
    *,
    trailing: QWidget | None = None,
    margins: tuple[int, int, int, int] = (22, 20, 22, 20),
    spacing: int = 12,
) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setProperty("card", True)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    if title:
        header = QHBoxLayout()
        header.setSpacing(12)
        title_block = QVBoxLayout()
        title_block.setSpacing(3)
        title_block.addWidget(label(title, "cardTitle"))
        if subtitle:
            title_block.addWidget(label(subtitle, "caption", wrap=True))
        header.addLayout(title_block, 1)
        if trailing is not None:
            header.addWidget(trailing, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)
    return card, layout


class ScrollPage(QWidget):
    """Every page lives in a frameless, transparent, mouse-wheel-friendly scroll area."""

    def __init__(self) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("PageContent")
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(30, 8, 30, 28)
        self.body.setSpacing(18)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        self.scroll = scroll
        self.content = content


class MetricTile(QFrame):
    """Compact metric card used on overview and telemetry panels."""

    def __init__(self, title: str, value: str = "--", hint: str = "", *, compact: bool = False) -> None:
        super().__init__()
        self.setObjectName("MetricTile")
        self.setProperty("compact", compact)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 13 if compact else 15, 16, 13 if compact else 15)
        layout.setSpacing(4)
        self.title_label = label(title, object_name="MetricTitle")
        self.value_label = label(value, object_name="MetricValue")
        self.hint_label = label(hint, object_name="MetricHint", wrap=True)
        if compact:
            self.value_label.setStyleSheet("font-size: 17px;")
        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)
        layout.addWidget(self.hint_label)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def set_value(self, value: str, hint: str | None = None) -> None:
        self.value_label.setText(value)
        if hint is not None:
            self.hint_label.setText(hint)


class DropZone(QFrame):
    """Clickable or drag-and-drop firmware selection area."""

    file_dropped = Signal(str)
    clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setMinimumHeight(112)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._dragging = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(14)
        self._icon = QLabel()
        self._icon.setPixmap(pixmap("upload", "#2563EB", 26))
        self._icon.setFixedSize(46, 46)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon.setStyleSheet("background:#EFF6FF; border-radius:12px;")
        self._icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignVCenter)

        text_block = QVBoxLayout()
        text_block.setSpacing(4)
        self.title_label = label("拖拽固件到这里，或点击选择文件", object_name="DropTitle")
        self.hint_label = label(
            "支持 Intel HEX（.hex / .ihex）和原始 BIN（.bin）",
            object_name="DropHint",
            wrap=True,
        )
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hint_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        text_block.addWidget(self.title_label)
        text_block.addWidget(self.hint_label)
        layout.addLayout(text_block, 1)

        self._format_badge = make_tag("HEX · BIN", "info")
        self._format_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._format_badge, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_file(self, title: str | None, hint: str | None = None) -> None:
        self.title_label.setText(title or "拖拽固件到这里，或点击选择文件")
        self.hint_label.setText(
            hint or "支持 Intel HEX（.hex / .ihex）和原始 BIN（.bin）"
        )

    @staticmethod
    def _supported(path: str) -> bool:
        return Path(path).suffix.lower() in (".hex", ".ihex", ".bin")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        mime = event.mimeData()
        if mime.hasUrls() and any(
            url.isLocalFile() and self._supported(url.toLocalFile())
            for url in mime.urls()
        ):
            event.acceptProposedAction()
            self._set_dragging(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_dragging(False)
        super().dragLeaveEvent(event)

    def _set_dragging(self, value: bool) -> None:
        if self._dragging != value:
            self._dragging = value
            set_prop(self, "drag", value)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        self._set_dragging(False)
        mime = event.mimeData()
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile() and self._supported(url.toLocalFile()):
                    event.acceptProposedAction()
                    self.file_dropped.emit(url.toLocalFile())
                    return
        event.ignore()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class Toast(QLabel):
    """Floating bottom-center notification owned by the main window."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self._tone = "info"

    def show_message(self, text: str, tone: str = "info", duration_ms: int = 2800) -> None:
        self._tone = tone
        set_prop(self, "tone", tone)
        self.setText(text)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(duration_ms)

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        x = max(12, (parent.width() - self.width()) // 2)
        y = max(12, parent.height() - self.height() - 32)
        self.move(x, y)


class HeroArt(QWidget):
    """Quiet white/blue vector illustration for the overview hero card."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(270, 168)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        cx, cy = w * 0.52, h * 0.51

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#F3F8FF"))
        painter.drawEllipse(int(cx - 82), int(cy - 82), 164, 164)
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(int(cx - 62), int(cy - 62), 124, 124)

        ring_pen = QPen(QColor("#D6E6FF"), 2)
        painter.setPen(ring_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(int(cx - 76), int(cy - 76), 152, 152)
        painter.drawArc(int(cx - 46), int(cy - 46), 92, 92, 35 * 16, 110 * 16)

        # Soft drop shadow
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(37, 99, 235, 22))
        painter.drawRoundedRect(int(cx - 38), int(cy - 30), 82, 70, 16, 16)

        # White MCU package
        painter.setBrush(QColor("#FFFFFF"))
        painter.setPen(QPen(QColor("#BBD4FF"), 2))
        painter.drawRoundedRect(int(cx - 42), int(cy - 34), 78, 64, 13, 13)

        # Pins
        pin_pen = QPen(QColor("#7BA7EF"), 2)
        pin_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pin_pen)
        for i in range(4):
            x = cx - 26 + i * 15
            painter.drawLine(int(x), int(cy - 42), int(x), int(cy - 34))
            painter.drawLine(int(x), int(cy + 30), int(x), int(cy + 38))
        for i in range(3):
            y = cy - 19 + i * 17
            painter.drawLine(int(cx - 50), int(y), int(cx - 42), int(y))
            painter.drawLine(int(cx + 36), int(y), int(cx + 44), int(y))

        # Inner chip core
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#2563EB"))
        painter.drawRoundedRect(int(cx - 21), int(cy - 16), 36, 28, 7, 7)
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(int(cx - 11), int(cy - 9), 5, 5)
        painter.drawEllipse(int(cx + 4), int(cy - 9), 5, 5)
        painter.drawRoundedRect(int(cx - 8), int(cy), 15, 3, 1, 1)

        # Wireless arcs
        arc_pen = QPen(QColor("#3B82F6"), 3)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(arc_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(int(cx + 27), int(cy - 68), 62, 62, -50 * 16, 70 * 16)
        painter.drawArc(int(cx + 33), int(cy - 82), 92, 92, -50 * 16, 70 * 16)
        dot_pen = QPen(QColor("#60A5FA"), 3)
        dot_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(dot_pen)
        painter.drawPoint(int(cx + 59), int(cy - 40))

        # Tiny status pill
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ECFDF5"))
        painter.drawRoundedRect(12, h - 34, 84, 24, 12, 12)
        painter.setBrush(QColor("#10B981"))
        painter.drawEllipse(24, h - 25, 7, 7)
        painter.setPen(QColor("#047857"))
        font = painter.font()
        font.setPointSize(8)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(37, h - 18, "SWD · UART")
        painter.end()
