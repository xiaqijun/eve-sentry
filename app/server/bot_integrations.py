"""Lifecycle and settings boundary for bundled notification plugins."""

from __future__ import annotations

from contextlib import ExitStack
from typing import Any, Protocol

from app.server.auth import AuthError


class BotPlugin(Protocol):
    id: str

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def snapshot(self) -> dict[str, Any]: ...
    def update(self, payload: dict[str, Any]) -> None: ...


class BotIntegrations:
    def __init__(self, *plugins: BotPlugin) -> None:
        self._plugins = {plugin.id: plugin for plugin in plugins}
        if len(self._plugins) != len(plugins):
            raise ValueError("duplicate bot plugin ID")

    def start(self) -> None:
        for plugin in self._plugins.values():
            plugin.start()

    def stop(self) -> None:
        """Unwind every plugin in reverse order even if one fails to stop."""
        with ExitStack() as cleanup:
            for plugin in self._plugins.values():
                cleanup.callback(plugin.stop)

    def snapshot(self) -> dict[str, Any]:
        return {"platforms": [plugin.snapshot() for plugin in self._plugins.values()]}

    def update(self, payload: dict[str, Any]) -> dict[str, Any]:
        plugin_id = payload.get("id")
        if not isinstance(plugin_id, str) or plugin_id not in self._plugins:
            raise AuthError("通知插件不存在", 404, "bot_plugin_not_found")
        self._plugins[plugin_id].update({key: value for key, value in payload.items() if key != "id"})
        return self.snapshot()
