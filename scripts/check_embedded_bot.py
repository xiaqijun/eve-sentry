"""Start the packaged embedded QQ client up to the network boundary."""

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch


async def check_embedded_bot() -> None:
    backend = Path(__file__).resolve().parents[1]
    source = backend / "bot" / "src"
    sys.path[:0] = [str(backend), str(source)]

    from app.server.qq_bot_runtime import EmbeddedEventSource, QQBotRuntime, QQBotRuntimeConfig
    from eve_risk import bot

    if not Path(bot.__file__).resolve().is_relative_to(source):
        raise RuntimeError("QQ bot was not loaded from the deployment package")
    config = QQBotRuntimeConfig(
        source, "http://127.0.0.1:8765/api/v1/events", "fixture", "fixture",
        "postgresql+asyncpg://localhost/fixture", "redis://localhost/0",
    )
    runtime = QQBotRuntime(config, event_source=EmbeddedEventSource(object()))
    # Exercise production settings, imports and client construction. Never log in.
    with patch.object(bot.RiskBotClient, "start", autospec=True) as start:
        await runtime._serve()
        start.assert_awaited_once()
        client = start.await_args.args[0]
        if client.embedded_event_bridge_source is not runtime.event_source:
            raise RuntimeError("Embedded event bridge is not connected")


if __name__ == "__main__":
    asyncio.run(check_embedded_bot())
