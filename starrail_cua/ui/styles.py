"""Astral Express dark-cosmos & gold glassmorphic stylesheet for StarRail FlashCUA."""

STUDIO_QSS = """
QMainWindow, QWidget {
    background-color: #0B1020;
    color: #E6EDF7;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}

QLabel, QCheckBox {
    background-color: transparent;
}

QScrollArea, QScrollArea > QWidget > QWidget {
    background-color: transparent;
}

QFrame#HeaderBar {
    background-color: #10172B;
    border-bottom: 1px solid #243152;
}

QLabel#AppTitle {
    font-size: 18px;
    font-weight: 700;
    color: #F4D078;
    letter-spacing: 0.5px;
}

QLabel#AppSub {
    font-size: 11px;
    color: #8CA0C4;
}

QLabel#SectionTitle {
    font-size: 14px;
    font-weight: 700;
    color: #F4D078;
    padding-bottom: 2px;
}

QLabel#MutedLabel {
    color: #8CA0C4;
    font-size: 12px;
}

QLabel#BadgeOk {
    background-color: rgba(16, 185, 129, 0.16);
    border: 1px solid rgba(52, 211, 153, 0.45);
    color: #6EE7B7;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

QLabel#BadgeWarn {
    background-color: rgba(245, 158, 11, 0.16);
    border: 1px solid rgba(251, 191, 36, 0.45);
    color: #FCD34D;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

QLabel#BadgeInfo {
    background-color: rgba(56, 189, 248, 0.14);
    border: 1px solid rgba(56, 189, 248, 0.4);
    color: #7DD3FC;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

QTabWidget::pane {
    border: none;
    background-color: #0B1020;
}

QTabBar::tab {
    background-color: #111930;
    color: #93A7CA;
    padding: 9px 18px;
    margin-right: 4px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    border: 1px solid #1E2B4A;
    border-bottom: none;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: #172342;
    color: #F4D078;
    border-color: #364B7A;
}

QTabBar::tab:hover:!selected {
    background-color: #151F3A;
    color: #D7E3F7;
}

QFrame#Card, QGroupBox {
    background-color: #121B33;
    border: 1px solid #233256;
    border-radius: 10px;
}

QGroupBox {
    margin-top: 10px;
    padding: 12px 10px 10px 10px;
    font-weight: 700;
    color: #F4D078;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}

QFrame#TaskCard {
    background-color: #141F3A;
    border: 1px solid #26365D;
    border-radius: 10px;
}

QFrame#TaskCard:hover {
    border: 1px solid #E8C170;
    background-color: #182545;
}

QPushButton {
    background-color: #1B294B;
    color: #E6EDF7;
    border: 1px solid #304574;
    border-radius: 7px;
    padding: 6px 14px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #243764;
    border-color: #4A66A6;
}

QPushButton:pressed {
    background-color: #15213E;
}

QPushButton:disabled {
    background-color: #131B2E;
    color: #556482;
    border-color: #1E2842;
}

QPushButton#PrimaryBtn {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #D4A44B, stop:1 #F0CA75);
    color: #0B1020;
    border: none;
    font-weight: 700;
    padding: 8px 18px;
}

QPushButton#PrimaryBtn:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #E0B25A, stop:1 #F8D98E);
}

QPushButton#DangerBtn {
    background-color: rgba(225, 29, 72, 0.22);
    color: #FDA4AF;
    border: 1px solid rgba(251, 113, 133, 0.55);
}

QPushButton#DangerBtn:hover {
    background-color: rgba(225, 29, 72, 0.36);
}

QPushButton#AccentBtn {
    background-color: rgba(56, 189, 248, 0.18);
    color: #7DD3FC;
    border: 1px solid rgba(56, 189, 248, 0.45);
}

QPushButton#AccentBtn:hover {
    background-color: rgba(56, 189, 248, 0.30);
}

QPushButton#CatPill {
    background-color: #121B33;
    border: 1px solid #253459;
    border-radius: 14px;
    padding: 4px 14px;
    color: #9EB1D4;
}

QPushButton#CatPill:checked {
    background-color: rgba(244, 208, 120, 0.18);
    border-color: #F4D078;
    color: #F4D078;
}

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #0D1426;
    color: #E6EDF7;
    border: 1px solid #26365D;
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: #36579C;
}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #E8C170;
}

QPlainTextEdit#PromptEditor {
    font-family: "Microsoft YaHei UI", "Cascadia Mono", "Consolas", monospace;
    font-size: 13px;
    line-height: 1.5;
}

QListWidget {
    background-color: #0D1426;
    border: 1px solid #243357;
    border-radius: 8px;
    padding: 4px;
}

QListWidget::item {
    padding: 7px 10px;
    border-radius: 6px;
    margin: 2px 0;
}

QListWidget::item:selected {
    background-color: rgba(244, 208, 120, 0.18);
    color: #F4D078;
    border: 1px solid rgba(244, 208, 120, 0.45);
}

QListWidget::item:hover:!selected {
    background-color: #162240;
}

QCheckBox {
    spacing: 8px;
    color: #DCE6F7;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #3B5082;
    background-color: #0D1426;
}

QCheckBox::indicator:checked {
    background-color: #E8C170;
    border-color: #F4D078;
}

QScrollBar:vertical {
    background: #0D1426;
    width: 9px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #2C3E6B;
    border-radius: 4px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #3F5793;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
"""
