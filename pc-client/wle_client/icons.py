"""Dependency-free, recolorable line icons rendered from inline SVG."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_ICONS: dict[str, str] = {
    "dashboard": (
        '<rect x="3" y="3" width="7" height="7" rx="1.6"/>'
        '<rect x="14" y="3" width="7" height="7" rx="1.6"/>'
        '<rect x="14" y="14" width="7" height="7" rx="1.6"/>'
        '<rect x="3" y="14" width="7" height="7" rx="1.6"/>'
    ),
    "wifi": (
        '<path d="M5 12.55a11 11 0 0 1 14.08 0"/>'
        '<path d="M1.42 9a16 16 0 0 1 21.16 0"/>'
        '<path d="M8.53 16.11a6 6 0 0 1 6.95 0"/>'
        '<path d="M12 20h.01"/>'
    ),
    "chip": (
        '<rect x="6" y="6" width="12" height="12" rx="2"/>'
        '<rect x="9.5" y="9.5" width="5" height="5" rx="0.8"/>'
        '<path d="M9 1v3M15 1v3M9 20v3M15 20v3M1 9h3M1 15h3M20 9h3M20 15h3"/>'
    ),
    "upload": (
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<path d="M17 8l-5-5-5 5"/>'
        '<path d="M12 3v12"/>'
    ),
    "terminal": (
        '<path d="M4 17l6-5-6-5"/>'
        '<path d="M12 19h8"/>'
    ),
    "tool": (
        '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77'
        'a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91'
        'a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>'
    ),
    "search": (
        '<circle cx="11" cy="11" r="7"/>'
        '<path d="M21 21l-4.35-4.35"/>'
    ),
    "refresh": (
        '<path d="M21 12a9 9 0 0 1-15.5 6.2L3 16"/>'
        '<path d="M3 21v-5h5"/>'
        '<path d="M3 12a9 9 0 0 1 15.5-6.2L21 8"/>'
        '<path d="M21 3v5h-5"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="12" height="12" rx="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
    ),
    "check": (
        '<path d="M20 6L9 17l-5-5"/>'
    ),
    "arrow": (
        '<path d="M5 12h14"/>'
        '<path d="M13 6l6 6-6 6"/>'
    ),
    "folder": (
        '<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'
    ),
    "bolt": (
        '<path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>'
    ),
    "wiring": (
        '<circle cx="5" cy="6" r="2.2"/>'
        '<circle cx="5" cy="18" r="2.2"/>'
        '<circle cx="19" cy="6" r="2.2"/>'
        '<circle cx="19" cy="18" r="2.2"/>'
        '<path d="M7.2 6h3.3a2 2 0 0 1 2 2v8a2 2 0 0 0 2 2h2.3"/>'
        '<path d="M7.2 18h3.3a2 2 0 0 0 2-2V8a2 2 0 0 1 2-2h2.3"/>'
    ),
}


def svg_bytes(name: str, color: str) -> bytes:
    body = _ICONS.get(name, _ICONS["chip"])
    markup = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="1.8" '
        'stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</svg>"
    )
    return markup.encode("ascii", errors="ignore")


def icon(name: str, color: str = "#64748B", size: int = 22) -> QIcon:
    ratio = 2
    pixmap = QPixmap(size * ratio, size * ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(svg_bytes(name, color)))
    painter = QPainter(pixmap)
    # Render at device resolution before assigning the pixel ratio. Passing an
    # explicit target rect avoids clipping that Qt's SVG renderer otherwise
    # exhibits when the pixmap already carries a devicePixelRatio.
    renderer.render(painter, QRectF(0, 0, size * ratio, size * ratio))
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return QIcon(pixmap)


def pixmap(name: str, color: str = "#64748B", size: int = 22) -> QPixmap:
    return icon(name, color, size).pixmap(QSize(size, size))
