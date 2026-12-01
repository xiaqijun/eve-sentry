import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPropertyAnimation
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLineEdit, QStackedWidget

from app.ui import motion


def test_switching_pages_cancels_stale_effects_and_keeps_the_new_page_editable(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(motion, "motion_allowed", lambda: True)
    stack = QStackedWidget()
    first, second, third = (QLineEdit() for _ in range(3))
    for page in (first, second, third):
        stack.addWidget(page)
    motion.install_pane_transition(stack)
    stack.show()
    app.processEvents()

    stack.setCurrentWidget(second)
    assert second.graphicsEffect() is not None
    stack.setCurrentWidget(third)
    assert second.graphicsEffect() is None
    assert third.graphicsEffect() is not None
    animation = stack.findChild(QPropertyAnimation)
    assert animation.state() == QPropertyAnimation.State.Running
    QTest.keyClicks(third, "S-KSWL")
    assert third.text() == "S-KSWL"
    # Exercise completion independently of Qt's process-wide animation clock.
    animation.setCurrentTime(animation.duration())
    assert third.graphicsEffect() is None
    stack.close()


def test_reduced_motion_applies_immediately_on_the_next_navigation(monkeypatch):
    app = QApplication.instance() or QApplication([])
    stack = QStackedWidget()
    for _ in range(3):
        stack.addWidget(QLineEdit())
    motion.install_pane_transition(stack)
    stack.show()
    app.processEvents()

    monkeypatch.setattr(motion, "motion_allowed", lambda: True)
    stack.setCurrentIndex(1)
    assert stack.currentWidget().graphicsEffect() is not None
    monkeypatch.setattr(motion, "motion_allowed", lambda: False)
    stack.setCurrentIndex(2)
    assert stack.currentIndex() == 2
    assert all(stack.widget(i).graphicsEffect() is None for i in range(stack.count()))
    stack.close()


def test_hiding_a_window_finishes_any_visible_transition(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(motion, "motion_allowed", lambda: True)
    pages = QStackedWidget()
    for _ in range(2):
        pages.addWidget(QLineEdit())
    motion.install_pane_transition(pages)
    pages.show()
    app.processEvents()
    pages.setCurrentIndex(1)
    assert pages.currentWidget().graphicsEffect() is not None
    pages.hide()
    assert pages.currentWidget().graphicsEffect() is None
    assert pages.findChild(QPropertyAnimation).state() == QPropertyAnimation.State.Stopped
