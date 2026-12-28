"""In-process subscriptions to lightweight state-change markers."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable


logger = logging.getLogger(__name__)


class EmbeddedListeners:
    """Fan out wakeups only. Subscribers own snapshot reads and delivery."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: set[Callable[[], None]] = set()

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        if not callable(listener):
            raise TypeError("embedded listener must be callable")
        with self._lock:
            self._listeners.add(listener)

        def unregister() -> None:
            with self._lock:
                self._listeners.discard(listener)

        return unregister

    def notify(self) -> None:
        # Plugins can unsubscribe themselves while a change is being delivered.
        with self._lock:
            listeners = tuple(self._listeners)
        for listener in listeners:
            try:
                listener()
            except Exception:
                logger.exception("Embedded event listener failed")
