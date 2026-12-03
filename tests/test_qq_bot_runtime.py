import asyncio
import threading
from pathlib import Path

from app.server.qq_bot_runtime import (
    EmbeddedBotBridge,
    EmbeddedEventSource,
    QQBotRuntime,
    QQBotRuntimeConfig,
)


def test_embedded_qq_bot_config_uses_server_scoped_environment():
    config = QQBotRuntimeConfig.from_environment(
        "/srv/eve-sentry/bot/src",
        events_url="http://127.0.0.1:8765/api/v1/events",
        environment={
            "EVE_SENTRY_SERVER_QQ_BOT_APP_ID": "app-id",
            "EVE_SENTRY_SERVER_QQ_BOT_APP_SECRET": "secret",
            "EVE_SENTRY_SERVER_QQ_BOT_DATABASE_URL": "postgresql+asyncpg://bot",
            "EVE_SENTRY_SERVER_QQ_BOT_REDIS_URL": "redis://bot",
            "EVE_SENTRY_SERVER_QQ_BOT_PUBLIC_URL": "https://sentry.example",
            "EVE_SENTRY_SERVER_QQ_BOT_ALERT_MIN_LEVEL": "high",
        },
    )

    assert config.source_root == Path("/srv/eve-sentry/bot/src")
    assert config.events_url.endswith("/api/v1/events")
    assert config.app_id == "app-id"
    assert config.app_secret == "secret"
    assert config.database_url.endswith("/bot")
    assert config.redis_url == "redis://bot"
    assert config.alert_min_level == "high"


def test_embedded_qq_bot_does_not_start_without_credentials(tmp_path):
    runtime = QQBotRuntime(
        QQBotRuntimeConfig(
            source_root=tmp_path,
            events_url="http://127.0.0.1:8765/api/v1/events",
            app_id="",
            app_secret="",
            database_url="",
            redis_url="",
        )
    )

    assert runtime.start() is False
    assert runtime.running is False
    assert runtime.status()["configured"] is False


def test_embedded_event_source_coalesces_store_markers():
    class FakeServer:
        def register_embedded_listener(self, listener):
            self.listener = listener

            def unregister():
                self.listener = None

            return unregister

        def build_embedded_event_snapshot(self, after_seq):
            return {"ready": True, "bootstrap": {}, "events": [], "state_event_seq": 0}

    source = EmbeddedEventSource(FakeServer())
    source.start()
    source.notify()
    source.notify()
    assert source._wakeups.qsize() == 1
    source.close()


def test_embedded_bot_can_cancel_its_worker_without_leaving_a_live_thread(tmp_path, monkeypatch):
    (tmp_path / "eve_risk").mkdir()
    runtime = QQBotRuntime(QQBotRuntimeConfig(tmp_path, "", "app", "secret", "", ""))
    closed = threading.Event()

    async def serve():
        runtime._started.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()

    monkeypatch.setattr(runtime, "_serve", serve)
    monkeypatch.syspath_prepend(str(tmp_path))
    assert runtime.start()
    runtime.stop()
    assert closed.is_set()
    assert not runtime.running


def test_embedded_bridge_maps_durable_state_events():
    class Redis:
        async def get(self, _key):
            return None

        async def set(self, key, value):
            self.last = (key, value)

    class Relay:
        def __init__(self):
            self.redis = Redis()
            self.payloads = []

        async def process_alert_event(self, payload):
            self.payloads.append(payload)
            return True

    async def run():
        relay = Relay()
        processed = await EmbeddedBotBridge()._process_event(
            relay,
            {
                "seq": 12,
                "event_key": "alert.entered:s-kswl",
                "event_type": "alert.entered",
                "entity_key": "s-kswl",
                "occurred_at": "2026-10-01T00:00:00+00:00",
                "payload": {"hostile_count": 2, "hostile_personnel": []},
            },
        )
        return processed, relay

    processed, relay = asyncio.run(run())
    assert processed is True
    assert relay.payloads[0]["id"] == "state:12"
    assert relay.payloads[0]["system_name"] == "s-kswl"
    assert relay.payloads[0]["presence_only"] is True


def test_embedded_bridge_uses_latest_bootstrap_without_replaying_history(
    monkeypatch,
):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "bot" / "src"))

    class Redis:
        async def get(self, _key):
            return None

        async def exists(self, _key):
            return 0

        async def set(self, key, value):
            self.last = (key, value)

    class Source:
        _STOP = EmbeddedEventSource._STOP

        def __init__(self):
            self.markers = iter([True, True, self._STOP])

        async def wait(self):
            return next(self.markers)

        def events(self, _after_seq):
            return []

        def snapshot(self, _after_seq):
            return {
                "ready": True,
                "state_event_seq": 42,
                "bootstrap": {"active_intel": [], "alerts": []},
                "events": [
                    {
                        "seq": 41,
                        "event_type": "alert.entered",
                        "entity_key": "s-kswl",
                        "payload": {"hostile_count": 1},
                    }
                ],
            }

    class Relay:
        def __init__(self):
            self.redis = Redis()
            self.bootstraps = []
            self.events = []

        async def process_bootstrap(self, payload):
            self.bootstraps.append(payload)
            return True

        async def process_alert_event(self, payload):
            self.events.append(payload)
            return True

    async def run():
        relay = Relay()
        await EmbeddedBotBridge().run(Source(), relay)
        return relay

    relay = asyncio.run(run())
    assert len(relay.bootstraps) == 2
    assert relay.events == []


def test_embedded_bridge_replays_enter_clear_reenter_sequence():
    class Redis:
        async def get(self, _key):
            return "state:40"

        async def exists(self, _key):
            return 1

        async def set(self, key, value):
            self.last = (key, value)

    class Source:
        _STOP = EmbeddedEventSource._STOP

        def __init__(self):
            self.markers = iter([True, self._STOP])
            self.snapshots = [
                {
                    "ready": True,
                    "state_event_seq": 43,
                    "bootstrap": {"active_intel": [], "alerts": []},
                    "events": [
                        {
                            "seq": 41,
                            "event_type": "alert.entered",
                            "entity_key": "kw-1mv",
                            "occurred_at": "2026-10-08T13:36:00+00:00",
                            "payload": {"system_name": "KW-1MV", "hostile_count": 1},
                        },
                        {
                            "seq": 42,
                            "event_type": "alert.cleared",
                            "entity_key": "kw-1mv",
                            "occurred_at": "2026-10-08T13:37:00+00:00",
                            "payload": {"system_name": "KW-1MV", "hostile_count": 0},
                        },
                        {
                            "seq": 43,
                            "event_type": "alert.entered",
                            "entity_key": "kw-1mv",
                            "occurred_at": "2026-10-08T13:38:00+00:00",
                            "payload": {"system_name": "KW-1MV", "hostile_count": 1},
                        },
                    ],
                },
                {
                    "ready": True,
                    "state_event_seq": 43,
                    "bootstrap": {"active_intel": [], "alerts": []},
                    "events": [],
                },
            ]
            self.rows = self.snapshots[0]["events"]

        async def wait(self):
            return next(self.markers)

        def events(self, after_seq):
            return [event for event in self.rows if event["seq"] > after_seq]

        def snapshot(self, _after_seq):
            return self.snapshots.pop(0)

    class Relay:
        def __init__(self):
            self.redis = Redis()
            self.events = []
            self.bootstraps = []

        async def process_bootstrap(self, payload):
            self.bootstraps.append(payload)
            return True

        async def process_alert_event(self, payload):
            self.events.append((payload["event_type"], payload["system_name"]))
            return True

        async def process_safe_event(self, payload):
            self.events.append((payload["event_type"], payload["system_name"]))
            return True

    async def run():
        relay = Relay()
        await EmbeddedBotBridge().run(Source(), relay)
        return relay

    relay = asyncio.run(run())
    assert relay.events == [
        ("alert.entered", "KW-1MV"),
        ("alert.cleared", "KW-1MV"),
        ("alert.entered", "KW-1MV"),
    ]
    assert len(relay.bootstraps) == 1
