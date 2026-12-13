"""Light, dark, and system theme stylesheets for PySide6."""

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

from universal_downloader.core.constants import ThemeMode

LIGHT_STYLESHEET = """
QMainWindow, QWidget#RootContainer {
    background-color: #F7F8FA;
    color: #181A1F;
    font-family: "Segoe UI", "Inter", "Ubuntu", sans-serif;
    font-size: 13px;
}
QFrame#TopNavBar {
    background-color: #FFFFFF;
    border-bottom: 1px solid #E4E7EC;
}
QPushButton.NavButton {
    background-color: transparent;
    color: #475467;
    border: none;
    border-radius: 8px;
    padding: 8px 14px;
    font-weight: 600;
}
QPushButton.NavButton:hover {
    background-color: #F2F4F7;
    color: #101828;
}
QPushButton.NavButton[active="true"] {
    background-color: #EEF4FF;
    color: #155EEF;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #FFFFFF;
    color: #101828;
    border: 1px solid #D0D5DD;
    border-radius: 8px;
    padding: 8px 12px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 2px solid #155EEF;
}
QLineEdit#UrlInput {
    font-size: 15px;
    padding: 14px 18px;
    border-radius: 12px;
}
QPushButton.PrimaryButton {
    background-color: #155EEF;
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    padding: 10px 20px;
    font-weight: 600;
}
QPushButton.PrimaryButton:hover {
    background-color: #004EEB;
}
QPushButton.PrimaryButton:disabled {
    background-color: #B2DDFF;
    color: #FFFFFF;
}
QPushButton.SecondaryButton {
    background-color: #FFFFFF;
    color: #344054;
    border: 1px solid #D0D5DD;
    border-radius: 8px;
    padding: 8px 14px;
    font-weight: 500;
}
QPushButton.SecondaryButton:hover {
    background-color: #F9FAFB;
}
QPushButton.DangerButton {
    background-color: #FEF3F2;
    color: #B42318;
    border: 1px solid #FECDCA;
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton.DangerButton:hover {
    background-color: #FEE4E2;
}
QFrame.Card {
    background-color: #FFFFFF;
    border: 1px solid #E4E7EC;
    border-radius: 12px;
}
QLabel.MutedText {
    color: #667085;
}
QLabel.ErrorText {
    color: #B42318;
}
QLabel.SuccessText {
    color: #027A48;
}
QProgressBar {
    background-color: #EAECF0;
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
}
QProgressBar::chunk {
    background-color: #155EEF;
    border-radius: 4px;
}
QScrollArea {
    border: none;
    background-color: transparent;
}
QTabWidget::pane {
    border: 1px solid #E4E7EC;
    border-radius: 10px;
    background-color: #FFFFFF;
}
QTabBar::tab {
    background-color: transparent;
    color: #475467;
    padding: 8px 16px;
    font-weight: 600;
}
QTabBar::tab:selected {
    color: #155EEF;
    border-bottom: 2px solid #155EEF;
}
"""

DARK_STYLESHEET = """
QMainWindow, QWidget#RootContainer {
    background-color: #0F1117;
    color: #F2F4F7;
    font-family: "Segoe UI", "Inter", "Ubuntu", sans-serif;
    font-size: 13px;
}
QFrame#TopNavBar {
    background-color: #161922;
    border-bottom: 1px solid #262B36;
}
QPushButton.NavButton {
    background-color: transparent;
    color: #98A2B3;
    border: none;
    border-radius: 8px;
    padding: 8px 14px;
    font-weight: 600;
}
QPushButton.NavButton:hover {
    background-color: #202430;
    color: #F9FAFB;
}
QPushButton.NavButton[active="true"] {
    background-color: #1B2947;
    color: #84ADFF;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #161922;
    color: #F2F4F7;
    border: 1px solid #2E3442;
    border-radius: 8px;
    padding: 8px 12px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 2px solid #528BFF;
}
QLineEdit#UrlInput {
    font-size: 15px;
    padding: 14px 18px;
    border-radius: 12px;
}
QPushButton.PrimaryButton {
    background-color: #2E6BE6;
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    padding: 10px 20px;
    font-weight: 600;
}
QPushButton.PrimaryButton:hover {
    background-color: #447EF2;
}
QPushButton.PrimaryButton:disabled {
    background-color: #22304D;
    color: #667085;
}
QPushButton.SecondaryButton {
    background-color: #1C202B;
    color: #E4E7EC;
    border: 1px solid #2E3442;
    border-radius: 8px;
    padding: 8px 14px;
    font-weight: 500;
}
QPushButton.SecondaryButton:hover {
    background-color: #242938;
}
QPushButton.DangerButton {
    background-color: #2B1719;
    color: #FDA29B;
    border: 1px solid #592528;
    border-radius: 8px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton.DangerButton:hover {
    background-color: #3D1F22;
}
QFrame.Card {
    background-color: #161922;
    border: 1px solid #262B36;
    border-radius: 12px;
}
QLabel.MutedText {
    color: #98A2B3;
}
QLabel.ErrorText {
    color: #FDA29B;
}
QLabel.SuccessText {
    color: #6CE9A6;
}
QProgressBar {
    background-color: #262B36;
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
}
QProgressBar::chunk {
    background-color: #528BFF;
    border-radius: 4px;
}
QScrollArea {
    border: none;
    background-color: transparent;
}
QTabWidget::pane {
    border: 1px solid #262B36;
    border-radius: 10px;
    background-color: #161922;
}
QTabBar::tab {
    background-color: transparent;
    color: #98A2B3;
    padding: 8px 16px;
    font-weight: 600;
}
QTabBar::tab:selected {
    color: #84ADFF;
    border-bottom: 2px solid #84ADFF;
}
QCheckBox, QRadioButton, QListView, QTableView {
    color: #F2F4F7;
    background-color: transparent;
}
QComboBox QAbstractItemView {
    background-color: #161922;
    color: #F2F4F7;
    selection-background-color: #2E6BE6;
}
"""

_GLASS_OVERRIDES_LIGHT = """
QWidget#RootContainer, QStackedWidget {
    background-color: transparent;
}
QFrame#TopNavBar {
    background-color: rgba(255, 255, 255, 190);
    border-bottom: 1px solid rgba(255, 255, 255, 230);
}
QFrame.Card {
    background-color: rgba(255, 255, 255, 190);
    border: 1px solid rgba(255, 255, 255, 235);
    border-radius: 14px;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit {
    background-color: rgba(255, 255, 255, 205);
    border: 1px solid rgba(208, 213, 221, 190);
}
QTabWidget::pane {
    background-color: rgba(255, 255, 255, 185);
    border: 1px solid rgba(255, 255, 255, 230);
    border-radius: 12px;
}
QPushButton.SecondaryButton {
    background-color: rgba(255, 255, 255, 200);
    border: 1px solid rgba(208, 213, 221, 200);
}
QPushButton.SecondaryButton:hover {
    background-color: rgba(255, 255, 255, 235);
}
QPushButton.NavButton:hover {
    background-color: rgba(255, 255, 255, 140);
}
QPushButton.NavButton[active="true"] {
    background-color: rgba(21, 94, 239, 32);
    color: #155EEF;
}
"""

_GLASS_OVERRIDES_DARK = """
QWidget#RootContainer, QStackedWidget {
    background-color: transparent;
}
QFrame#TopNavBar {
    background-color: rgba(18, 22, 34, 175);
    border-bottom: 1px solid rgba(255, 255, 255, 28);
}
QFrame.Card {
    background-color: rgba(20, 25, 38, 175);
    border: 1px solid rgba(255, 255, 255, 34);
    border-radius: 14px;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit {
    background-color: rgba(22, 27, 42, 195);
    border: 1px solid rgba(255, 255, 255, 36);
}
QTabWidget::pane {
    background-color: rgba(20, 25, 38, 175);
    border: 1px solid rgba(255, 255, 255, 32);
    border-radius: 12px;
}
QPushButton.SecondaryButton {
    background-color: rgba(28, 34, 52, 190);
    border: 1px solid rgba(255, 255, 255, 34);
}
QPushButton.SecondaryButton:hover {
    background-color: rgba(40, 48, 72, 220);
}
QPushButton.NavButton:hover {
    background-color: rgba(255, 255, 255, 22);
}
QPushButton.NavButton[active="true"] {
    background-color: rgba(82, 139, 255, 45);
    color: #84ADFF;
}
"""

_SOLID_CUSTOM_BG_OVERRIDES = """
QWidget#RootContainer, QStackedWidget {
    background-color: transparent;
}
"""


def resolve_effective_theme(mode: ThemeMode, app: QApplication | None = None) -> ThemeMode:
    """Resolve SYSTEM mode into LIGHT or DARK using Qt's palette luminance."""
    if mode != ThemeMode.SYSTEM:
        return mode
    instance = app or QApplication.instance()
    if isinstance(instance, QApplication):
        window_color = instance.palette().color(QPalette.ColorRole.Window)
        if window_color.lightness() < 128:
            return ThemeMode.DARK
    return ThemeMode.LIGHT


def build_stylesheet(
    effective: ThemeMode,
    *,
    glass_effect: bool = True,
    has_custom_bg: bool = False,
) -> str:
    """Assemble base stylesheet plus optional frosted glass or custom-background rules."""
    base = DARK_STYLESHEET if effective == ThemeMode.DARK else LIGHT_STYLESHEET
    if glass_effect:
        overlay = _GLASS_OVERRIDES_DARK if effective == ThemeMode.DARK else _GLASS_OVERRIDES_LIGHT
        return base + overlay
    if has_custom_bg:
        return base + _SOLID_CUSTOM_BG_OVERRIDES
    return base


def apply_theme(
    app: QApplication,
    mode: ThemeMode,
    *,
    glass_effect: bool = True,
    has_custom_bg: bool = False,
) -> ThemeMode:
    """Apply stylesheet for the resolved theme to the QApplication."""
    effective = resolve_effective_theme(mode, app)
    stylesheet = build_stylesheet(
        effective, glass_effect=glass_effect, has_custom_bg=has_custom_bg
    )
    app.setStyleSheet(stylesheet)
    return effective

