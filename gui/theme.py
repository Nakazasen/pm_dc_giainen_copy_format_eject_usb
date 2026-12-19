"""Light card-based stylesheet tokens matching clean Windows 11 PE desktop aesthetics."""

from __future__ import annotations

BASE_STYLESHEET = """
QMainWindow, QWidget#rootBg {
    background-color: #F4F6F9;
    color: #0F172A;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 10pt;
}
QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    margin-top: 10px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: #1E293B;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    background-color: #FFFFFF;
}
QLineEdit, QTextEdit, QComboBox {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 5px 8px;
    color: #0F172A;
}
QLineEdit:focus, QTextEdit:focus, QComboBox:focus {
    border: 1.5px solid #0078D4;
}
QTableWidget {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    gridline-color: #E2E8F0;
    selection-background-color: #E0F2FE;
    selection-color: #0F172A;
}
QHeaderView::section {
    background-color: #E2E8F0;
    color: #0F172A;
    font-weight: 600;
    border: none;
    border-bottom: 1px solid #CBD5E1;
    padding: 6px;
}
QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    padding: 6px 12px;
    color: #0F172A;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #F1F5F9;
}
QPushButton:disabled {
    background-color: #E2E8F0;
    color: #94A3B8;
}
QPushButton#primaryTechBtn {
    background-color: #0078D4;
    border: none;
    color: #FFFFFF;
    font-size: 11pt;
    font-weight: 700;
    padding: 12px 18px;
    border-radius: 8px;
}
QPushButton#primaryTechBtn:hover {
    background-color: #0263B0;
}
QPushButton#primaryTechBtn:disabled {
    background-color: #93C5FD;
}
QPushButton#primaryOfficeBtn {
    background-color: #0F766E;
    border: none;
    color: #FFFFFF;
    font-size: 11pt;
    font-weight: 700;
    padding: 12px 18px;
    border-radius: 8px;
}
QPushButton#primaryOfficeBtn:hover {
    background-color: #0D5E58;
}
QPushButton#urgentBtn {
    background-color: #FFFBEB;
    border: 1.5px solid #D97706;
    color: #92400E;
    font-weight: 700;
    padding: 8px 14px;
    border-radius: 6px;
}
QPushButton#urgentBtn:hover {
    background-color: #FEF3C7;
}
QPushButton#extractZipBtn {
    background-color: #EFF6FF;
    border: 1.5px solid #0284C7;
    color: #0369A1;
    font-weight: 700;
    padding: 7px 14px;
    border-radius: 6px;
}
QPushButton#extractZipBtn:hover {
    background-color: #E0F2FE;
}
QPushButton#helpBtn {
    background-color: #FEF2F2;
    border: 1.5px solid #DC2626;
    color: #B91C1C;
    font-weight: 700;
    padding: 6px 12px;
    border-radius: 6px;
}
QPushButton#helpBtn:hover {
    background-color: #FEE2E2;
}
QPushButton#modeBtnActiveTech {
    background-color: #0078D4;
    color: #FFFFFF;
    border: none;
    font-weight: 600;
}
QPushButton#modeBtnActiveOffice {
    background-color: #0F766E;
    color: #FFFFFF;
    border: none;
    font-weight: 600;
}
QProgressBar {
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    background-color: #E2E8F0;
    text-align: center;
    height: 22px;
    font-weight: 600;
}
QProgressBar::chunk {
    background-color: #0078D4;
    border-radius: 5px;
}
QTabWidget::pane {
    border: 1px solid #CBD5E1;
    border-radius: 6px;
    background-color: #FFFFFF;
    top: -1px;
}
QTabBar::tab {
    background-color: #E2E8F0;
    color: #334155;
    padding: 8px 16px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 4px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #0F766E;
    color: #FFFFFF;
}
"""
