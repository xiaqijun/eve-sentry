import sys
from types import SimpleNamespace

import pytest

from app.server.auth import AuthError
from app.server.bot_integrations import BotIntegrations
from app.server.qq_bot_plugin import QQBotPlugin
from app.server.qq_bot_runtime import QQBotRuntimeConfig


def test_plugin_reuses_existing_credentials_and_reloads_only_its_worker(tmp_path, monkeypatch):
    class Worker:
        def __init__(self, config, *, event_source):
            self.config = config
            self.running = False

        def start(self):
            self.running = True
            transitions.append(("start", self.config.app_id))

        def stop(self):
            transitions.append(("stop", self.config.app_id))
            self.running = False

    class Vault:
        raw = ""
        failing = False

        def load(self):
            return self.raw

        def save(self, raw, _now):
            if self.failing:
                raise OSError("unavailable")
            self.raw = raw

    transitions = []
    monkeypatch.setattr("app.server.qq_bot_plugin.QQBotRuntime", Worker)
    reads = []

    def read_stats(redis_url, app_id, *, include_metrics):
        assert include_metrics
        reads.append((redis_url, app_id))
        return {"success": 3, "failed": 1}

    monkeypatch.setattr("bot.src.eve_risk.delivery_stats.read_delivery_stats", read_stats)
    vault = Vault()
    server = SimpleNamespace(url="http://127.0.0.1:19000")
    config = QQBotRuntimeConfig(tmp_path, "", "first-app", "startup-secret", "", "redis://private-db/0")
    plugin = QQBotPlugin(server, config, True, vault)
    integrations = BotIntegrations(plugin)
    integrations.start()
    revision = "environment"

    def save(enabled=True, **fields):
        return integrations.update({"id": "qq", "revision": revision, "enabled": enabled, "fields": fields})["platforms"][0]

    with pytest.raises(ValueError, match="已配置的主机"):
        save(redis_url="redis://other-host/0")
    with pytest.raises(ValueError, match="地址无效"):
        save(database_url="postgresql+asyncpg://localhost/data?host=other-host")
    assert transitions == [("start", "first-app")]

    [before] = integrations.snapshot()["platforms"]
    assert before["delivery_stats"] == {"success": 3, "failed": 1}
    assert reads[-1] == ("redis://private-db/0", "first-app")
    assert save()["revision"] == before["revision"]
    changed = save(app_id="second-app", app_secret="", redis_url="redis://private-db/1")
    assert reads[-1] == ("redis://private-db/1", "second-app")
    assert plugin.config.app_secret == "startup-secret"
    assert plugin.config.redis_url.endswith("/1")
    assert plugin.runtime.config.events_url == "http://127.0.0.1:19000/api/v1/events"
    assert changed["running"]
    assert transitions == [("start", "first-app"), ("stop", "first-app"), ("start", "second-app")]

    revision = changed["revision"]
    vault.failing = True
    with pytest.raises(AuthError, match="设置保存失败"):
        save(enabled=False)
    assert plugin.enabled and plugin.runtime.running and plugin.revision == revision
    assert transitions[-2:] == [("stop", "second-app"), ("start", "second-app")]

    vault.failing = False
    assert not save(enabled=False)["running"]
    restored = QQBotPlugin(server, config, True, vault)
    restored.start()
    assert restored.runtime is None and not restored.enabled
    assert restored.config.app_id == "second-app" and restored.config.app_secret == "startup-secret"


def test_unreadable_config_does_not_reenable_the_startup_bot(tmp_path):
    config = QQBotRuntimeConfig(tmp_path, "", "startup-app", "startup-secret", "", "")
    vault = SimpleNamespace(load=lambda: '{"fields":[],"enabled":true,"revision":"saved"}')
    plugin = QQBotPlugin(None, config, True, vault)
    plugin.start()
    status = plugin.snapshot()
    assert not status["enabled"] and not status["editable"] and status["configuration_error"]
    assert status["delivery_stats"] is None
    assert plugin.runtime is None


def test_missing_bundled_stats_keeps_reads_and_config_saves_available(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "bot.src.eve_risk.delivery_stats", None)
    saved = []
    vault = SimpleNamespace(load=lambda: "", save=lambda raw, now: saved.append(raw))
    config = QQBotRuntimeConfig(tmp_path / "external-bot", "", "old-app", "secret", "", "")
    integrations = BotIntegrations(QQBotPlugin(None, config, False, vault))

    before, = integrations.snapshot()["platforms"]
    assert before["delivery_stats"] is None
    assert before["editable"]

    after, = integrations.update({
        "id": "qq", "revision": before["revision"], "enabled": False, "fields": {"app_id": "new-app"},
    })["platforms"]
    assert len(saved) == 1
    assert after["revision"] != before["revision"]
    assert after["delivery_stats"] is None
    assert next(field["value"] for field in after["fields"] if field["key"] == "app_id") == "new-app"
