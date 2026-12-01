"""Short, interruptible transitions for navigation in the native clients."""

import ctypes
import sys
from ctypes import wintypes

from PyQt6.QtCore import QEasingCurve, QEvent, QObject, QPropertyAnimation, Qt
from PyQt6.QtWidgets import QApplication, QGraphicsOpacityEffect, QStackedWidget, QWidget


def motion_allowed() -> bool:
    """Read the current system preference so runtime setting changes take effect."""
    if sys.platform == "win32":
        enabled = wintypes.BOOL()
        get_client_area_animation = 0x1042
        if ctypes.windll.user32.SystemParametersInfoW(
            get_client_area_animation, 0, ctypes.byref(enabled), 0
        ):
            return bool(enabled.value)
    return QApplication.isEffectEnabled(Qt.UIEffect.UI_AnimateMenu)


class _PaneTransition(QObject):
    def __init__(self, pages: QStackedWidget):
        super().__init__(pages)
        self._pages = pages
        self._page: QWidget | None = None
        self._animation = QPropertyAnimation(self)
        self._animation.setPropertyName(b"opacity")
        self._animation.setDuration(140)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.finished.connect(self.clear)
        pages.currentChanged.connect(self.show_page)
        pages.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Hide:
            self._animation.stop()
            self.clear()
        return False

    def show_page(self, index: int) -> None:
        self._animation.stop()
        self.clear()
        page = self._pages.widget(index)
        if page is None or not self._pages.isVisible() or not motion_allowed():
            return
        # Leave any effect owned by the content itself intact.
        if page.graphicsEffect() is not None:
            return
        effect = QGraphicsOpacityEffect(page)
        effect.setOpacity(0.82)
        page.setGraphicsEffect(effect)
        self._page = page
        self._animation.setTargetObject(effect)
        self._animation.setStartValue(0.82)
        self._animation.setEndValue(1.0)
        self._animation.start()

    def clear(self) -> None:
        if self._page is not None:
            self._animation.setTargetObject(None)
            self._page.setGraphicsEffect(None)
            self._page = None


def install_pane_transition(pages: QStackedWidget) -> None:
    """Animate navigation while letting the new page receive input immediately."""
    _PaneTransition(pages)
