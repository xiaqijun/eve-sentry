"""Light and dark appearances for the Qt alert overlay."""

OVERLAY_PALETTES = {
    "light": {
        "frame_top": "#f7f8fc",
        "frame_bottom": "#edeff5",
        "frame_border": "#a8aebb",
        "divider": "#d8dde7",
        "canvas": "#fbfcfe",
        "surface": "#ffffff",
        "button_bottom": "#f5f6fa",
        "control": "#e9edf4",
        "control_pressed": "#dce5f2",
        "border": "#ced5e1",
        "text": "#23252b",
        "secondary": "#525a69",
        "muted": "#687184",
        "focus": "#0068ce",
        "menu": "#fbfcff",
        "menu_selection": "#deebfc",
        "menu_selection_text": "#173657",
        "map_link": "#aab4c5",
        "map_node": "#7f8a9e",
        "map_offline": "#798496",
        "map_online": "#2c7e67",
        "map_warning": "#926221",
        "map_local": "#0063ba",
        "map_local_fill": "#e8f2ff",
        "map_local_border": "#b0d1f6",
        "map_border": "#d4dbe8",
        "enemy_ring": "#b93048",
        "enemy_fill": "#fbe9ed",
        "enemy_core": "#c43c55",
        "enemy_label": "#fff0f3",
        "enemy_pressed": "#f2c8d3",
        "enemy_border": "#efc3cc",
        "enemy_text": "#8f253b",
        "status_idle": "#85847e",
        "status_ok": "#2b835f",
        "status_warn": "#a47227",
        "status_danger": "#bd3c50",
    },
    "dark": {
        "frame_top": "#31343e",
        "frame_bottom": "#262933",
        "frame_border": "#595f70",
        "divider": "#454a59",
        "canvas": "#20232c",
        "surface": "#393e4b",
        "button_bottom": "#313541",
        "control": "#2e3340",
        "control_pressed": "#444e61",
        "border": "#50596a",
        "text": "#f1f3fa",
        "secondary": "#c3cad9",
        "muted": "#a4aec1",
        "focus": "#83baff",
        "menu": "#2d3240",
        "menu_selection": "#344a67",
        "menu_selection_text": "#eef4ff",
        "map_link": "#686f84",
        "map_node": "#9ea8bc",
        "map_offline": "#9297a6",
        "map_online": "#71caa9",
        "map_warning": "#f1c176",
        "map_local": "#91c3ff",
        "map_local_fill": "#2d4361",
        "map_local_border": "#5279a6",
        "map_border": "#444b5b",
        "enemy_ring": "#fb859c",
        "enemy_fill": "#542d39",
        "enemy_core": "#dc6680",
        "enemy_label": "#422833",
        "enemy_pressed": "#69404f",
        "enemy_border": "#815062",
        "enemy_text": "#ffd0da",
        "status_idle": "#9a999f",
        "status_ok": "#72cc9f",
        "status_warn": "#ecc174",
        "status_danger": "#f6869b",
    },
}

OVERLAY_STYLESHEET = """
QFrame#overlayFrame {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 %(frame_top)s, stop:1 %(frame_bottom)s);
    border: 1px solid %(frame_border)s;
    border-radius: 13px;
}
QFrame#overlayStatusDot { border: none; border-radius: 3px; background: %(status_idle)s; }
QLabel#overlayWindowTitle { color: %(text)s; font-size: 12px; font-weight: 700; }
QLabel#statusLabel {
    color: %(secondary)s;
    background: transparent;
    font-size: 11px;
    font-weight: 500;
}
QPushButton {
    color: %(text)s;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 %(surface)s, stop:1 %(button_bottom)s);
    border: 1px solid %(border)s;
    border-radius: 6px;
    min-height: 21px;
    font-size: 12px;
    font-weight: 500;
    padding: 1px 5px;
}
QPushButton:hover { background: %(control)s; }
QPushButton:pressed { background: %(control_pressed)s; }
QPushButton:disabled { color: %(muted)s; background: %(control)s; }
QPushButton#mapAccountButton { padding: 1px 15px 1px 6px; text-align: left; }
QPushButton#mapAccountButton::menu-indicator {
    subcontrol-origin: padding;
    subcontrol-position: right center;
    width: 8px;
}
QPushButton#alertSoundStopButton {
    color: %(enemy_text)s;
    background: %(enemy_label)s;
    border-color: %(enemy_border)s;
}
QPushButton#alertSoundStopButton:hover { background: %(enemy_fill)s; }
QPushButton#alertSoundStopButton:pressed { background: %(enemy_pressed)s; }
QFrame#mapRangeControl {
    background: %(control)s;
    border: 1px solid %(divider)s;
    border-radius: 6px;
}
QLabel#mapToolbarLabel { color: %(secondary)s; font-size: 11px; }
QSpinBox#mapHopsSpinBox {
    color: %(text)s;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    min-height: 21px;
    padding: 0 16px 0 2px;
}
QSpinBox#mapHopsSpinBox::up-button, QSpinBox#mapHopsSpinBox::down-button {
    subcontrol-origin: border;
    width: 14px;
    border: none;
    border-left: 1px solid %(divider)s;
    background: %(surface)s;
}
QSpinBox#mapHopsSpinBox::up-button {
    subcontrol-position: top right;
    border-top-right-radius: 4px;
    border-bottom: 1px solid %(divider)s;
}
QSpinBox#mapHopsSpinBox::down-button {
    subcontrol-position: bottom right;
    border-bottom-right-radius: 4px;
}
QSpinBox#mapHopsSpinBox::up-button:hover, QSpinBox#mapHopsSpinBox::down-button:hover {
    background: %(control_pressed)s;
}
QSpinBox#mapHopsSpinBox::up-arrow, QSpinBox#mapHopsSpinBox::down-arrow { image: none; }
QPushButton:focus, QPushButton#alertSoundStopButton:focus, QSpinBox#mapHopsSpinBox:focus {
    border-color: %(focus)s;
}
QMenu#mapAccountMenu, QMenu#overlayAppearanceMenu {
    color: %(text)s;
    background: %(menu)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    padding: 4px;
}
QMenu#mapAccountMenu::item, QMenu#overlayAppearanceMenu::item {
    padding: 5px 18px 5px 23px;
    border-radius: 4px;
}
QMenu#mapAccountMenu::item:selected, QMenu#overlayAppearanceMenu::item:selected {
    color: %(menu_selection_text)s;
    background: %(menu_selection)s;
}
QToolTip { color: %(text)s; background: %(menu)s; border: 1px solid %(border)s; }
"""
