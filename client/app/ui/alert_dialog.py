"""Alert dialog shown when threats are detected."""

from pathlib import Path

from PyQt6.QtCore import QUrl, Qt
from PyQt6.QtMultimedia import QSoundEffect
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
)

from app.ui.theme import install_window_theme


class AlertDialog(QDialog):
    """Popup listing detected hostile player names."""

    def __init__(self, threats: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("敌对预警")
        self.setMinimumSize(300, 200)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        install_window_theme(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        header = QLabel(f"发现 {len(threats)} 个敌对目标")
        header.setObjectName("pageTitle")
        layout.addWidget(header)

        list_widget = QListWidget()
        list_widget.setAccessibleName("敌对人员名单")
        list_widget.setAlternatingRowColors(True)
        list_widget.addItems(threats)
        layout.addWidget(list_widget, 1)

        actions = QHBoxLayout()
        actions.addStretch()
        btn = QPushButton("确认")
        btn.setObjectName("primaryAction")
        btn.setMinimumWidth(76)
        btn.setDefault(True)
        btn.clicked.connect(self.accept)
        actions.addWidget(btn)
        layout.addLayout(actions)

        self._play_sound()

    def _play_sound(self) -> None:
        """Play the alert wav file if it exists."""
        sound_path = Path(__file__).parent.parent.parent / "resources" / "alert.wav"
        if sound_path.exists():
            try:
                self._sound = QSoundEffect()
                self._sound.setSource(QUrl.fromLocalFile(str(sound_path.resolve())))
                self._sound.setVolume(1.0)
                self._sound.play()
            except Exception:
                pass  # Sound is non-critical
