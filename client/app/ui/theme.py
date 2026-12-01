"""System-aware Qt appearance shared by the Windows client windows."""

from pathlib import Path
import sys

from PyQt6.QtCore import QObject, QSize, Qt
from PyQt6.QtGui import QColor, QIcon, QPalette
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


def _resource_path(name: str) -> str:
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    return (root / "resources" / name).as_posix()


def add_sidebar_identity(layout: QVBoxLayout, edition: str) -> None:
    row = QHBoxLayout()
    row.setSpacing(9)
    mark = QLabel()
    mark.setPixmap(QIcon(_resource_path("workspace/sentry.svg")).pixmap(QSize(36, 36), mark.devicePixelRatioF()))
    row.addWidget(mark)
    names = QVBoxLayout()
    names.setSpacing(0)
    brand = QLabel("EVE Sentry")
    brand.setObjectName("brandTitle")
    name = QLabel(edition)
    name.setObjectName("brandMeta")
    names.addWidget(brand)
    names.addWidget(name)
    row.addLayout(names)
    row.addStretch()
    layout.addLayout(row)


def set_source_icon(button: QPushButton, name: str) -> None:
    button.setIcon(QIcon(_resource_path(f"workspace/{name}.svg")))
    button.setIconSize(QSize(21, 21))


# Each pair contains the light and dark appearance of the same semantic color.
_COLORS = {
    "window": ("#ffffff", "#252529"),
    "sidebar": ("#e8ebf2", "#22252d"),
    "sidebarBottom": ("#f1f2f6", "#2a2d35"),
    "chrome": ("#f6f7f9", "#303137"),
    "card": ("#ffffff", "#29292d"),
    "inset": ("#f0f1f4", "#343439"),
    "text": ("#232326", "#f3f3f5"),
    "muted": ("#5d6069", "#b5b5bf"),
    "line": ("#d4d6dc", "#45464d"),
    "accent": ("#0068ce", "#83baff"),
    "active": ("#d6e5fc", "#384b65"),
    "selection": ("#dceaff", "#344962"),
    "green": ("#1d7150", "#37d6b0"),
    "amber": ("#87580c", "#f0b35a"),
    "red": ("#b32939", "#ff9a9c"),
}

_SHEET = """
QMainWindow, QDialog, QWidget#appRoot, QWidget#workspace, QScrollArea, QWidget#settingsPanel {
    background: %(window)s;
}
QWidget {
    color: %(text)s;
    font-family: "PingFang SC", "SF Pro Text", "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QWidget#sourceSidebar {
    background: qlineargradient(x1:0, y1:0, x2:0.8, y2:1, stop:0 %(sidebar)s, stop:1 %(sidebarBottom)s);
    border-right: 1px solid %(line)s;
}
QFrame#windowToolbar, QFrame#workspaceFooter, QFrame#targetBar { background: %(chrome)s; }
QFrame#windowToolbar { border-bottom: 1px solid %(line)s; }
QFrame#workspaceFooter, QFrame#targetBar { border-top: 1px solid %(line)s; }
QFrame#sidebarDivider { background: %(line)s; border: none; }
QLabel, QCheckBox { background: transparent; }
QLabel#brandTitle { font-size: 16px; font-weight: 650; }
QLabel#pageTitle { font-size: 17px; font-weight: 650; }
QLabel#collectionTitle { font-size: 28px; font-weight: 700; }
QLabel#sectionTitle { font-size: 17px; font-weight: 650; }
QLabel#brandMeta, QLabel#fieldLabel, QLabel#inputUnit, QLabel#targetMeta,
QLabel#statusCardTitle, QLabel#authStatus { color: %(muted)s; font-size: 12px; }
QLabel#statusCardValue { font-weight: 550; font-size: 12px; }
QLabel[messageTone="warning"], QLabel[stateTone="warn"] { color: %(amber)s; }
QLabel[messageTone="danger"], QLabel[stateTone="danger"] { color: %(red)s; }
QLabel[stateTone="ok"] { color: %(green)s; }
QLabel[stateTone="idle"] { color: %(muted)s; }
QLabel#fieldTitle { font-weight: 600; }
QGroupBox {
    border: 0; padding: 9px 0 3px;
    margin-top: 25px; border-radius: 10px; background: %(chrome)s; font-weight: 600;
}
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 2px; }
QScrollArea { border: none; }
QLineEdit, QComboBox, QSpinBox {
    background: %(card)s; color: %(text)s; border: 1px solid %(line)s;
    border-radius: 7px; min-height: 24px; padding: 2px 8px;
    selection-background-color: %(selection)s; selection-color: %(text)s;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus,
QPushButton:focus, QToolButton:focus, QCheckBox:focus { border: 1px solid %(accent)s; }
QLineEdit[validationState="error"] { border-color: %(red)s; }
QSpinBox { padding: 1px 20px 1px 6px; }
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border; width: 20px; border: none;
    border-left: 1px solid %(line)s; background: %(inset)s;
}
QSpinBox::up-button { subcontrol-position: top right; border-top-right-radius: 7px; }
QSpinBox::down-button { subcontrol-position: bottom right; border-bottom-right-radius: 7px; }
QSpinBox::up-arrow { image: url("%(up)s"); width: 8px; height: 5px; }
QSpinBox::down-arrow, QComboBox::down-arrow { image: url("%(down)s"); width: 8px; height: 5px; }
QComboBox::drop-down { border: 0; width: 22px; }
QComboBox QAbstractItemView, QMenu {
    background: %(card)s; color: %(text)s; border: 1px solid %(line)s;
    border-radius: 8px; padding: 5px; selection-background-color: %(selection)s;
    selection-color: %(text)s;
}
QMenu::item { padding: 6px 22px 6px 9px; }
QMenu::item:selected { background: %(selection)s; border-radius: 5px; }
QMenu::item:disabled { color: %(muted)s; }
QMenu::separator { height: 1px; margin: 4px; background: %(line)s; }
QCheckBox { spacing: 8px; padding: 2px; }
QCheckBox::indicator { width: 16px; height: 16px; }
QWidget#settingsPanel QCheckBox::indicator { width: 31px; height: 19px; image: url("%(switchOff)s"); }
QWidget#settingsPanel QCheckBox::indicator:checked { image: url("%(switchOn)s"); }
QWidget#settingsPanel QCheckBox:disabled { color: %(muted)s; }
QListWidget, QTableWidget, QTextEdit {
    border: 1px solid %(line)s; border-radius: 10px; padding: 3px;
    background: %(card)s; color: %(text)s; alternate-background-color: %(inset)s;
    selection-background-color: %(selection)s; selection-color: %(text)s;
}
QHeaderView { background: %(card)s; }
QHeaderView::section {
    background: %(card)s; color: %(muted)s; border: none;
    border-bottom: 1px solid %(line)s; padding: 6px; font-weight: 500;
}
QTableWidget::item { padding: 2px 5px; }
QTableWidget#sourceTable, QTextEdit#runtimeLog {
    background: %(window)s; alternate-background-color: %(chrome)s; border: 0; padding: 0;
}
QTableWidget#sourceTable:focus { border: 1px solid %(accent)s; }
QTableWidget#sourceTable::item { padding: 2px 8px; }
QTableWidget#sourceTable QHeaderView::section {
    background: %(window)s; font-size: 12px; padding: 5px 8px; border-bottom: 1px solid %(line)s;
}
QPushButton, QToolButton {
    background: %(card)s; color: %(text)s; border: 1px solid %(line)s;
    border-radius: 7px; padding: 4px 10px; min-height: 22px;
}
QPushButton:hover, QToolButton:hover { background: %(inset)s; }
QPushButton:pressed, QToolButton:pressed { background: %(selection)s; }
QPushButton:disabled, QToolButton:disabled { color: %(muted)s; background: %(inset)s; }
QPushButton#sourceItem {
    text-align: left; border: 1px solid transparent; border-radius: 8px;
    padding: 6px 9px; background: transparent;
}
QPushButton#sourceItem:hover { background: %(active)s; }
QPushButton#sourceItem:checked { background: #176bc3; color: white; font-weight: 600; }
QPushButton#sourceItem:focus { border-color: %(accent)s; }
QPushButton#sourceItem:checked:focus { border: 2px solid #a5ceff; }
QPushButton#compactAction, QToolButton#iconButton { padding: 1px 5px; min-height: 0; }
QPushButton#primaryAction {
    background: #0068ce; color: white; border: 2px solid transparent; font-weight: 600;
}
QPushButton#primaryAction:hover { background: #0059b2; }
QPushButton#primaryAction:pressed { background: #00468c; }
QPushButton#primaryAction:focus { border-color: #bfdefe; }
QPushButton#primaryAction:disabled { color: %(muted)s; background: %(inset)s; }
QToolButton#monitorWindowButton, QToolButton#inventoryColumns { padding: 3px 20px 3px 10px; }
QToolButton#monitorWindowButton[selectionState="empty"] { color: %(red)s; }
QToolButton#monitorWindowButton[selectionState="offline"] { color: %(amber)s; }
QToolButton#monitorWindowButton::menu-indicator, QToolButton#inventoryColumns::menu-indicator {
    subcontrol-position: right center; subcontrol-origin: padding; right: 5px;
    image: url("%(down)s"); width: 8px; height: 5px;
}
QTextEdit#runtimeLog { font-family: "Cascadia Mono", Consolas, monospace; padding: 10px; }
QStatusBar { background: %(card)s; border-top: 1px solid %(line)s; }
QStatusBar::item { border: 0; }
QScrollBar:vertical, QScrollBar:horizontal { background: %(window)s; border: none; margin: 0; }
QScrollBar:vertical { width: 10px; }
QScrollBar:horizontal { height: 10px; }
QScrollBar::handle:vertical { min-height: 26px; border-radius: 4px; background: %(line)s; }
QScrollBar::handle:horizontal { min-width: 26px; border-radius: 4px; background: %(line)s; }
QScrollBar::handle:hover { background: %(muted)s; }
QScrollBar::add-line, QScrollBar::sub-line { border: none; width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSlider::groove:horizontal { border: 0; height: 4px; border-radius: 2px; background: %(line)s; }
QSlider::sub-page:horizontal { background: %(accent)s; border-radius: 2px; }
QSlider::handle:horizontal {
    width: 16px; margin: -6px 0; border-radius: 8px; border: 1px solid %(line)s; background: %(card)s;
}
QSlider:focus::handle:horizontal { border-color: %(accent)s; }

QToolTip { background: %(card)s; color: %(text)s; border: 1px solid %(line)s; padding: 4px 6px; }
"""


def _colors(dark: bool) -> dict[str, str]:
    return {name: pair[int(dark)] for name, pair in _COLORS.items()}


def _stylesheet(colors: dict[str, str]) -> str:
    return _SHEET % dict(
        colors, up=_resource_path("spin-up.svg"), down=_resource_path("spin-down.svg"),
        switchOn=_resource_path("workspace/switch-on.svg"), switchOff=_resource_path("workspace/switch-off.svg"),
    )


APP_QSS = _stylesheet(_colors(False))


class _WindowAppearance(QObject):
    """Listen with the window's lifetime, including for runtime system changes."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self._window = window
        hints = QApplication.styleHints()
        hints.colorSchemeChanged.connect(self.apply)
        self.apply(hints.colorScheme())

    def apply(self, scheme: Qt.ColorScheme) -> None:
        dark = scheme == Qt.ColorScheme.Dark or (
            scheme == Qt.ColorScheme.Unknown and QApplication.palette().window().color().lightness() < 128
        )
        colors = _colors(dark)
        palette = QPalette(QApplication.palette())
        roles = {
            "Window": "window", "WindowText": "text", "Base": "card", "AlternateBase": "inset",
            "Button": "card", "ButtonText": "text", "Text": "text", "PlaceholderText": "muted",
            "Highlight": "selection", "HighlightedText": "text", "Link": "accent", "Mid": "line",
        }
        for role, token in roles.items():
            palette.setColor(getattr(QPalette.ColorRole, role), QColor(colors[token]))
        self._window.setProperty("appearance", "dark" if dark else "light")
        self._window.setPalette(palette)
        self._window.setStyleSheet(_stylesheet(colors))


def install_window_theme(window: QWidget) -> None:
    """Apply the shared appearance to one window without altering the game overlay."""
    _WindowAppearance(window)


def set_label_tone(label, tone: str) -> None:
    """Color a status label for the light or dark window it belongs to."""
    token = {"ok": "green", "warn": "amber", "danger": "red"}.get(tone, "muted")
    light, dark = _COLORS[token]
    label.setStyleSheet(
        f"QLabel {{ color: {light}; }}"
        f'QWidget[appearance="dark"] QLabel {{ color: {dark}; }}'
    )


def monitor_button_style(active: bool) -> str:
    """Keep start and stop actions distinct in both appearances."""
    fill, hover, pressed = (
        ("#b8313e", "#a52a36", "#85232c") if active else ("#0068ce", "#0059b2", "#00468c")
    )
    style = (
        f"QPushButton {{ background: {fill}; color: white; border: 2px solid transparent; "
        "border-radius: 8px; padding: 5px 13px; font-weight: 600; }"
        f"QPushButton:hover {{ background: {hover}; }}"
        f"QPushButton:pressed {{ background: {pressed}; }}"
        "QPushButton:focus { border-color: #bfdefe; }"
    )
    for dark in (False, True):
        colors = _colors(dark)
        scope = 'QWidget[appearance="dark"] ' if dark else ""
        if not active:
            selector = f"{scope}QPushButton#alertAction"
            style += (
                f"{selector} {{ background: {colors['card']}; color: {colors['text']}; "
                f"border: 1px solid {colors['line']}; }}"
                f"{selector}:hover {{ background: {colors['inset']}; }}"
                f"{selector}:pressed {{ background: {colors['selection']}; }}"
                f"{selector}:focus {{ border: 2px solid {colors['accent']}; }}"
            )
        style += (
            f"{scope}QPushButton:disabled {{ color: {colors['muted']}; background: {colors['inset']}; }}"
        )
    return style


def status_card_style(tone: str) -> str:
    """Show the status tone on a small marker without boxing the text."""
    accents = {"idle": "#86868b", "ok": "#33926d", "warn": "#b17d32", "danger": "#cf4853", "active": "#468cde"}
    marker = accents.get(tone, accents["idle"])
    return (
        "QFrame { border: 0; background: transparent; }"
        f"QLabel#statusLight {{ background: {marker}; border-radius: 3px; }}"
    )
