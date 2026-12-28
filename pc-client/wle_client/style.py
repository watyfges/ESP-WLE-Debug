"""White-first visual language for the ESP-WLE desktop client."""

from __future__ import annotations

COLORS = {
    "bg": "#F4F7FB",
    "card": "#FFFFFF",
    "border": "#E6ECF3",
    "border_strong": "#D8E2EE",
    "text": "#0F172A",
    "text_soft": "#334155",
    "muted": "#64748B",
    "subtle": "#94A3B8",
    "primary": "#2563EB",
    "primary_dark": "#1D4ED8",
    "primary_soft": "#EEF5FF",
    "success": "#059669",
    "success_soft": "#ECFDF5",
    "warning": "#D97706",
    "warning_soft": "#FFF7ED",
    "danger": "#DC2626",
    "danger_soft": "#FEF2F2",
}


STYLE_SHEET = r"""
QWidget {
    color: #334155;
    font-size: 13px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Noto Sans SC", "DengXian", "SimHei";
}
QMainWindow, QWidget#AppRoot {
    background: #F4F7FB;
}
QWidget#PageContent, QStackedWidget, QScrollArea#PageScroll {
    background: transparent;
    border: none;
}
QScrollArea#PageScroll > QWidget > QWidget {
    background: transparent;
}
QWidget#Header {
    background: #F4F7FB;
}
QWidget#Sidebar {
    background: #FFFFFF;
}
QFrame#SidebarLine {
    background: #E6ECF3;
    border: none;
    max-width: 1px;
    min-width: 1px;
}
QFrame#BrandMark {
    background: #2563EB;
    border: none;
    border-radius: 12px;
}
QLabel#BrandMarkText {
    color: #FFFFFF;
    font-size: 18px;
    font-weight: 800;
}
QLabel#BrandTitle {
    color: #0F172A;
    font-size: 16px;
    font-weight: 800;
}
QLabel#BrandSubtitle {
    color: #94A3B8;
    font-size: 10px;
    font-weight: 500;
}
QLabel#SidebarSection {
    color: #94A3B8;
    font-size: 10px;
    font-weight: 700;
    padding-left: 10px;
}
QFrame#SideCard {
    background: #F8FAFC;
    border: 1px solid #EEF2F7;
    border-radius: 11px;
}
QLabel#SideCardTitle {
    color: #94A3B8;
    font-size: 10px;
    font-weight: 600;
}
QLabel#SideCardValue {
    color: #334155;
    font-size: 12px;
    font-weight: 600;
}
QLabel#SideCardHint {
    color: #94A3B8;
    font-size: 10px;
}
QLabel#SidebarFooter {
    color: #94A3B8;
    font-size: 10px;
}

QFrame[card="true"] {
    background: #FFFFFF;
    border: 1px solid #E6ECF3;
    border-radius: 16px;
}
QFrame[soft="true"] {
    background: #F8FAFC;
    border: 1px solid #EEF2F7;
    border-radius: 12px;
}
QFrame[infoBox="true"] {
    background: #F3F7FF;
    border: 1px solid #DCEAFF;
    border-radius: 12px;
}
QFrame[successBox="true"] {
    background: #F0FDF4;
    border: 1px solid #D3F8E2;
    border-radius: 12px;
}
QFrame[warnBox="true"] {
    background: #FFF8ED;
    border: 1px solid #FDE7C6;
    border-radius: 12px;
}
QFrame[errorBox="true"] {
    background: #FEF3F2;
    border: 1px solid #FCDAD6;
    border-radius: 12px;
}
QFrame#Divider {
    background: #EDF1F6;
    border: none;
    max-height: 1px;
    min-height: 1px;
}

QLabel[role="pageTitle"] {
    color: #0F172A;
    font-size: 25px;
    font-weight: 800;
}
QLabel[role="pageSubtitle"] {
    color: #7B8AA0;
    font-size: 12px;
}
QLabel[role="cardTitle"] {
    color: #0F172A;
    font-size: 15px;
    font-weight: 700;
}
QLabel[role="caption"] {
    color: #7B8AA0;
    font-size: 12px;
}
QLabel[role="muted"] {
    color: #64748B;
}
QLabel[role="tiny"] {
    color: #94A3B8;
    font-size: 11px;
}
QLabel[role="mono"] {
    color: #334155;
    font-family: "Cascadia Mono", "Consolas", "Courier New";
    font-size: 12px;
}
QLabel[role="value"] {
    color: #1E293B;
    font-size: 13px;
    font-weight: 600;
}
QLabel[role="feedback"] {
    color: #64748B;
    font-size: 12px;
}
QLabel[role="feedback"][tone="success"] {
    color: #047857;
}
QLabel[role="feedback"][tone="error"] {
    color: #B91C1C;
}
QLabel[role="feedback"][tone="warning"] {
    color: #B45309;
}
QLabel[role="feedback"][tone="info"] {
    color: #1D4ED8;
}
QLabel[role="tag"] {
    background: #F1F5F9;
    color: #64748B;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
    padding: 4px 9px;
    font-size: 11px;
    font-weight: 700;
}
QLabel[role="tag"][tone="success"] {
    background: #ECFDF5;
    color: #047857;
    border-color: #C7F3DD;
}
QLabel[role="tag"][tone="info"] {
    background: #EFF6FF;
    color: #1D4ED8;
    border-color: #D8E8FF;
}
QLabel[role="tag"][tone="warning"] {
    background: #FFF7ED;
    color: #B45309;
    border-color: #FEDFC2;
}
QLabel[role="tag"][tone="error"] {
    background: #FEF2F2;
    color: #B91C1C;
    border-color: #FCD5D5;
}
QLabel[role="heroEyebrow"] {
    color: #2563EB;
    font-size: 11px;
    font-weight: 800;
}
QLabel[role="heroTitle"] {
    color: #0F172A;
    font-size: 26px;
    font-weight: 800;
}
QLabel[role="heroSubtitle"] {
    color: #64748B;
    font-size: 13px;
}
QLabel[role="stepNumber"] {
    background: #EFF6FF;
    color: #1D4ED8;
    border-radius: 12px;
    font-size: 11px;
    font-weight: 800;
}

QFrame#MetricTile {
    background: #F9FBFE;
    border: 1px solid #EEF2F7;
    border-radius: 12px;
}
QLabel#MetricTitle {
    color: #7B8AA0;
    font-size: 11px;
    font-weight: 600;
}
QLabel#MetricValue {
    color: #0F172A;
    font-size: 21px;
    font-weight: 800;
}
QLabel#MetricHint {
    color: #94A3B8;
    font-size: 11px;
}

QPushButton {
    background: #FFFFFF;
    color: #334155;
    border: 1px solid #DCE4EF;
    border-radius: 9px;
    padding: 8px 15px;
    min-height: 20px;
    font-weight: 500;
}
QPushButton:hover {
    background: #F8FAFC;
    border-color: #CBD5E1;
}
QPushButton:pressed {
    background: #F1F5F9;
}
QPushButton:focus {
    outline: none;
}
QPushButton:disabled {
    background: #F8FAFC;
    color: #A3B0C2;
    border-color: #E8EDF4;
}
QPushButton[kind="primary"] {
    background: #2563EB;
    color: #FFFFFF;
    border: 1px solid #2563EB;
    font-weight: 700;
    padding: 9px 18px;
}
QPushButton[kind="primary"]:hover {
    background: #1D4ED8;
    border-color: #1D4ED8;
}
QPushButton[kind="primary"]:pressed {
    background: #1E40AF;
    border-color: #1E40AF;
}
QPushButton[kind="primary"]:disabled {
    background: #BBD1FD;
    color: #F7FAFF;
    border-color: #BBD1FD;
}
QPushButton[kind="soft"] {
    background: #EFF6FF;
    color: #1D4ED8;
    border: 1px solid #DBEAFE;
    font-weight: 600;
}
QPushButton[kind="soft"]:hover {
    background: #E3EEFF;
    border-color: #BFD8FF;
}
QPushButton[kind="ghost"] {
    background: transparent;
    color: #64748B;
    border: 1px solid transparent;
}
QPushButton[kind="ghost"]:hover {
    background: #F1F5F9;
    color: #334155;
}
QPushButton[kind="danger"] {
    background: #FFF7F7;
    color: #B91C1C;
    border: 1px solid #FCD5D5;
    font-weight: 600;
}
QPushButton[kind="danger"]:hover {
    background: #FEEFEF;
    border-color: #F8B9B9;
}
QPushButton[kind="danger"]:disabled {
    background: #F8FAFC;
    color: #A3B0C2;
    border-color: #E8EDF4;
}
QPushButton#NavButton {
    background: transparent;
    color: #64748B;
    border: none;
    border-radius: 10px;
    text-align: left;
    padding: 0 13px;
    min-height: 42px;
    max-height: 42px;
    font-size: 13px;
    font-weight: 500;
}
QPushButton#NavButton:hover {
    background: #F8FAFC;
    color: #334155;
}
QPushButton#NavButton:checked {
    background: #EEF5FF;
    color: #1D4ED8;
    font-weight: 700;
}
QPushButton#ConnectionPill {
    background: #F8FAFC;
    color: #64748B;
    border: 1px solid #E2E8F0;
    border-radius: 17px;
    padding: 7px 14px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#ConnectionPill:hover {
    background: #F1F5F9;
}
QPushButton#ConnectionPill[connected="true"] {
    background: #ECFDF5;
    color: #047857;
    border-color: #BEEFD8;
}
QPushButton#ConnectionPill[connected="false"] {
    background: #F8FAFC;
    color: #64748B;
    border-color: #E2E8F0;
}
QLabel#Toast {
    background: #0F172A;
    color: #FFFFFF;
    border-radius: 10px;
    padding: 10px 18px;
    font-weight: 600;
    font-size: 12px;
}
QLabel#Toast[tone="error"] {
    background: #B91C1C;
}
QLabel#Toast[tone="success"] {
    background: #047857;
}

QLineEdit, QComboBox, QSpinBox {
    background: #FFFFFF;
    color: #0F172A;
    border: 1px solid #DCE4EF;
    border-radius: 9px;
    padding: 8px 11px;
    min-height: 20px;
    selection-background-color: #2563EB;
    selection-color: #FFFFFF;
}
QLineEdit:hover, QComboBox:hover {
    border-color: #C5D2E2;
}
QLineEdit:focus, QComboBox:focus {
    border: 1px solid #60A5FA;
}
QLineEdit:disabled, QComboBox:disabled {
    background: #F8FAFC;
    color: #9AA8BB;
    border-color: #E8EDF4;
}
QLineEdit::placeholder {
    color: #A3B0C2;
}
QComboBox::drop-down {
    border: none;
    width: 28px;
    subcontrol-origin: padding;
    subcontrol-position: top right;
}
QComboBox QAbstractItemView {
    background: #FFFFFF;
    color: #334155;
    border: 1px solid #DCE4EF;
    outline: 0;
    padding: 4px;
    selection-background-color: #EFF6FF;
    selection-color: #1D4ED8;
}
QComboBox QAbstractItemView::item {
    min-height: 28px;
    padding: 4px 8px;
}
QCheckBox {
    color: #475569;
    spacing: 7px;
    font-size: 12px;
}
QCheckBox:disabled {
    color: #A3B0C2;
}

QProgressBar {
    background: #EAF0F7;
    border: none;
    border-radius: 5px;
    min-height: 10px;
    max-height: 10px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background: #2563EB;
    border-radius: 5px;
}

QTableWidget {
    background: #FFFFFF;
    alternate-background-color: #FFFFFF;
    border: none;
    gridline-color: transparent;
    outline: 0;
    selection-background-color: #EFF6FF;
    selection-color: #0F172A;
}
QTableWidget::item {
    padding: 8px 10px;
    border-bottom: 1px solid #F1F5F9;
}
QTableWidget::item:selected {
    background: #EFF6FF;
    color: #0F172A;
}
QHeaderView::section {
    background: #F8FAFC;
    color: #7B8AA0;
    border: none;
    border-bottom: 1px solid #E9EFF5;
    padding: 9px 10px;
    font-size: 11px;
    font-weight: 700;
}
QTableCornerButton::section {
    background: #F8FAFC;
    border: none;
}

QPlainTextEdit {
    background: #FFFFFF;
    color: #1E293B;
    border: 1px solid #E3EAF3;
    border-radius: 11px;
    padding: 10px;
    selection-background-color: #DBEAFE;
    selection-color: #0F172A;
}
QPlainTextEdit#FlashLog {
    background: #F8FAFD;
    color: #53647A;
    border: 1px solid #EDF1F7;
    border-radius: 10px;
    padding: 10px;
    font-family: "Cascadia Mono", "Consolas", "Courier New";
    font-size: 11px;
}
QPlainTextEdit#Terminal {
    background: #FFFFFF;
    color: #182235;
    border: 1px solid #E1E9F3;
    border-radius: 12px;
    padding: 12px;
    font-family: "Cascadia Mono", "Consolas", "Courier New";
    font-size: 12px;
}

QFrame#DropZone {
    background: #F9FBFF;
    border: 2px dashed #CFDDEC;
    border-radius: 13px;
}
QFrame#DropZone[drag="true"] {
    background: #EEF6FF;
    border-color: #3B82F6;
}
QLabel#DropTitle {
    color: #1E293B;
    font-size: 14px;
    font-weight: 700;
}
QLabel#DropHint {
    color: #7B8AA0;
    font-size: 12px;
}

QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px 1px;
}
QScrollBar::handle:vertical {
    background: #D4DEEB;
    border-radius: 4px;
    min-height: 32px;
}
QScrollBar::handle:vertical:hover {
    background: #B8C5D8;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 9px;
    margin: 1px 2px;
}
QScrollBar::handle:horizontal {
    background: #D4DEEB;
    border-radius: 4px;
    min-width: 32px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
QToolTip {
    background: #0F172A;
    color: #FFFFFF;
    border: none;
    padding: 6px 9px;
}
QMessageBox {
    background: #FFFFFF;
}
QMenu {
    background: #FFFFFF;
    border: 1px solid #DCE4EF;
    padding: 4px;
}
"""
