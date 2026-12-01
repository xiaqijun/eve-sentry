import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QStyle, QStyleOptionButton, QVBoxLayout, QWidget

from app.alert_client import AlertOverlay
from app.ui.alert_dialog import AlertDialog
from app.ui.theme import _WindowAppearance, install_window_theme, monitor_button_style, status_card_style


def test_cards_and_secondary_actions_follow_live_system_appearance():
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.setObjectName("workspace")
    install_window_theme(window)
    layout = QVBoxLayout(window)
    card = QFrame()
    card.setMinimumSize(160, 44)
    card.setStyleSheet(status_card_style("active"))
    marker = QLabel(card)
    marker.setObjectName("statusLight")
    marker.setFixedSize(6, 6)
    marker.move(20, 16)
    layout.addWidget(card)
    alert = QPushButton("开启预警")
    alert.setObjectName("alertAction")
    alert.setStyleSheet(monitor_button_style(False))
    layout.addWidget(alert)
    window.show()
    theme = window.findChild(_WindowAppearance)

    for scheme, background in ((Qt.ColorScheme.Light, "#ffffff"), (Qt.ColorScheme.Dark, "#29292d")):
        theme.apply(scheme)
        app.processEvents()
        window_image = window.grab().toImage()
        assert window_image.pixelColor(card.mapTo(window, QPoint(10, 16))) == window.palette().window().color()
        assert window_image.pixelColor(marker.mapTo(window, QPoint(3, 3))).name() == "#468cde"
        rendered = alert.grab().toImage()
        assert rendered.pixelColor(12, rendered.height() // 2).name() == background

    window.close()


def _button_state_colors(button, state):
    option = QStyleOptionButton()
    button.initStyleOption(option)
    flags = QStyle.StateFlag
    option.state &= ~(flags.State_HasFocus | flags.State_MouseOver | flags.State_Sunken)
    option.state |= state
    image = QImage(button.size(), QImage.Format.Format_ARGB32)
    image.fill(QColor("transparent"))
    painter = QPainter(image)
    button.style().drawControl(QStyle.ControlElement.CE_PushButton, option, painter, button)
    painter.end()
    center = image.width() // 2
    return image.pixelColor(center, 0), image.pixelColor(center, 4)


def _check_button_feedback(button):
    flags = QStyle.StateFlag
    border, fill = _button_state_colors(button, flags.State_None)
    assert _button_state_colors(button, flags.State_HasFocus)[0] != border
    hover = _button_state_colors(button, flags.State_MouseOver)[1]
    pressed = _button_state_colors(button, flags.State_MouseOver | flags.State_Sunken)[1]
    assert pressed != hover and pressed != fill and hover != fill


def test_primary_and_monitor_actions_show_keyboard_and_pointer_feedback(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(AlertDialog, "_play_sound", lambda self: None)
    dialog = AlertDialog(["Scout"])
    button = dialog.findChild(QPushButton, "primaryAction")
    dialog.show()
    try:
        for scheme in (Qt.ColorScheme.Light, Qt.ColorScheme.Dark):
            dialog.findChild(_WindowAppearance).apply(scheme)
            for style in ("", monitor_button_style(False), monitor_button_style(True)):
                button.setStyleSheet(style)
                app.processEvents()
                _check_button_feedback(button)
    finally:
        dialog.close()


def test_map_sound_stop_shows_keyboard_and_pointer_feedback():
    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    overlay.set_sound_stop_available(True)
    overlay.show()
    try:
        app.processEvents()
        _check_button_feedback(overlay.findChild(QPushButton, "alertSoundStopButton"))
    finally:
        overlay.close()


def test_map_uses_server_screen_coordinates_without_mirroring():
    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    overlay.set_map_payload({
        "systems": [{"name": "North", "x": 0, "y": 10}, {"name": "South", "x": 0, "y": 50}],
        "links": [{"from": "North", "to": "South"}],
    })
    overlay.set_map_alerts([
        {"system_name": "North", "hostile_count": 1},
        {"system_name": "South", "hostile_count": 2},
    ])
    overlay.show()
    try:
        app.processEvents()
        overlay._map_widget.grab()
        labels = overlay._map_widget._node_tooltips
        assert len(labels) == 2
        assert labels[0][0].center().y() < labels[1][0].center().y()
    finally:
        overlay.close()
