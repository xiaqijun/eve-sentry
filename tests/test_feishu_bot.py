import io
import json
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.server.auth_store import AuthRepository
from app.server.bot_integrations import BotIntegrations
from app.server.feishu_bot_plugin import FeishuBotPlugin
from app.server.feishu_notifications import CURSOR_KEY, FeishuNotifications, FeishuWebhook, _RetryDelivery
from app.server.seat_token_vault import EncryptedSettingVault
from tests.auth_test_store import AuthTestStore


URL = "https://open.feishu.cn/open-apis/bot/v2/hook/fixture-123"


@pytest.mark.parametrize("url", [
    "http://open.feishu.cn/open-apis/bot/v2/hook/fixture",
    "https://open.feishu.cn.attacker.invalid/open-apis/bot/v2/hook/fixture",
    "https://open.feishu.cn@localhost/open-apis/bot/v2/hook/fixture",
    "https://open.feishu.cn/open-apis/bot/v2/hook/fixture?extra=1",
    "https://open.feishu.cn/open-apis/bot/v2/hook/../fixture",
])
def test_only_official_feishu_hook_addresses_are_accepted(url):
    with pytest.raises(ValueError, match="飞书开放平台"):
        FeishuWebhook(url, "")


def test_feishu_uses_the_documented_signature_and_detects_platform_rate_limits(monkeypatch):
    webhook = FeishuWebhook(URL, "fixture-secret")
    calls = []
    codes = iter([0, 11232, 19021])

    def open_hook(request, *, timeout):
        calls.append((request.full_url, request.method, json.loads(request.data), timeout))
        return io.BytesIO(json.dumps({"code": next(codes)}).encode())

    monkeypatch.setattr("app.server.feishu_notifications.time.time", lambda: 1599360473)
    monkeypatch.setattr(webhook, "_open", open_hook)
    assert webhook.send("S-KSWL 来敌") is True
    assert calls[0] == (URL, "POST", {
        "timestamp": "1599360473", "sign": "HIcEaU1WCovPqjRiRKRolPDXnB9tveoDAg/OMhGINHc=",
        "msg_type": "text", "content": {"text": "S-KSWL 来敌"},
    }, 4)
    with pytest.raises(_RetryDelivery) as limited:
        webhook.send("S-KSWL 来敌")
    assert limited.value.delay == 5
    assert webhook.send("S-KSWL 来敌") is False


def test_feishu_plugin_encrypts_credentials_and_persists_enable_baseline(tmp_path, monkeypatch):
    class Worker:
        running = False
        delivery_failed = False

        def __init__(self, *_args):
            pass

        def start(self):
            self.running = True

        def stop(self):
            self.running = False

    store = AuthTestStore(tmp_path / "intel.json")
    store.read_active_event_snapshot = lambda: ([], [], 24)
    store.list_intel_event_page = lambda **_: []
    repository = AuthRepository(store._connect)
    vault = EncryptedSettingVault(repository, tmp_path / "bot-plugins.key", "bot_plugin.feishu")
    server = SimpleNamespace(store=store)
    monkeypatch.setattr("app.server.feishu_bot_plugin.FeishuNotifications", Worker)
    try:
        registry = BotIntegrations(FeishuBotPlugin(server, vault))
        [initial] = registry.snapshot()["platforms"]
        assert initial["editable"] and not initial["enabled"]
        command = {"id": "feishu", "revision": initial["revision"], "enabled": True,
                   "fields": {"webhook_url": URL, "signing_secret": "initial-signing-value"}}
        [enabled] = registry.update(command)["platforms"]
        assert enabled["running"] and enabled["credentials_configured"]
        assert repository.setting(CURSOR_KEY) == f"{enabled['revision']}:24"
        for view in (json.dumps(enabled), repository.setting("bot_plugin.feishu")):
            assert URL not in view and "initial-signing-value" not in view
        [disabled] = registry.update({"id": "feishu", "revision": enabled["revision"], "enabled": False,
                                      "fields": {"signing_secret": None}})["platforms"]
        assert not disabled["running"]
        assert not next(f for f in disabled["fields"] if f["key"] == "signing_secret")["configured"]
        reloaded = FeishuBotPlugin(server, vault)
        assert reloaded.snapshot() == disabled
    finally:
        store.close()


def test_feishu_worker_resumes_recent_transitions_without_delivering_old_events():
    now = datetime.now(UTC)
    records = [
        {"seq": seq, "event_type": event_type, "created_at": stamp.isoformat(), "payload": {
            "system_name": "S-KSWL", "hostile_count": 2,
            "hostile_personnel": [{"name": "<at user_id=all>"}],
        }}
        for seq, event_type, stamp in [
            (1, "alert.entered", now - timedelta(minutes=2)),
            (2, "alert.entered", now),
            (3, "alert.updated", now),
            (4, "alert.cleared", now),
        ]
    ]
    committed = threading.Event()
    values = {CURSOR_KEY: "current:0"}
    delivered = []
    outcomes = []

    def save(settings, _timestamp):
        values.update(settings)
        if settings[CURSOR_KEY] == "current:4":
            committed.set()

    repository = SimpleNamespace(setting=values.get, set_settings=save,
                                 record_bot_delivery=lambda platform, success, **kw: outcomes.append((platform, success)))
    store = SimpleNamespace(list_intel_event_page=lambda *, after_seq, limit: [
        event for event in records if event["seq"] > after_seq
    ][:limit])
    server = SimpleNamespace(store=store, register_embedded_listener=lambda _: lambda: None)
    hook = SimpleNamespace(send=lambda text: delivered.append(text) or True)
    worker = FeishuNotifications(server, repository, "current", hook)
    worker.start()
    try:
        assert committed.wait(8)
    finally:
        worker.stop()
    assert [text.splitlines()[0] for text in delivered] == [
        "EVE Sentry｜S-KSWL 来敌", "EVE Sentry｜S-KSWL 敌对事件", "EVE Sentry｜S-KSWL 清空",
    ]
    assert "<at " not in delivered[0] and "敌对人数｜2" in delivered[0]
    assert outcomes == [("feishu", True)] * 3
    assert FeishuNotifications(server, repository, "current", hook)._read_cursor() == 4


def test_feishu_counts_attempts_including_retries_and_preserves_stats_across_restarts(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    vault = EncryptedSettingVault(repository, tmp_path / "bot-plugins.key", "bot_plugin.feishu")
    server = SimpleNamespace(store=store)
    outcomes = iter([_RetryDelivery(5), True, False])

    def send(_text):
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    try:
        assert FeishuBotPlugin(server, vault).snapshot()["delivery_stats"] == {"success": 0, "failed": 0}
        worker = FeishuNotifications(server, repository, "test", SimpleNamespace(send=send))
        with pytest.raises(_RetryDelivery) as retry:
            worker._send("warning")
        assert retry.value.delay == 5 and worker.delivery_failed
        worker._send("warning", retry=True)
        assert not worker.delivery_failed
        worker._send("another warning")
        assert worker.delivery_failed
        repository.record_bot_delivery("other", True)
        reloaded = EncryptedSettingVault(AuthRepository(store._connect), tmp_path / "bot-plugins.key", "bot_plugin.feishu")
        status = FeishuBotPlugin(server, reloaded).snapshot()
        assert status["delivery_stats"] == {"success": 1, "failed": 2}
        metrics = status["delivery_metrics"]
        assert metrics["sample_count"] == 3 and metrics["retries"] == 1
        assert metrics["last_error"] == "rejected" and metrics["consecutive_failures"] == 1
        assert len(metrics["hourly"]) == 24
        assert sum(hour["success"] or 0 for hour in metrics["hourly"]) == 1
    finally:
        store.close()


def test_broken_feishu_stats_do_not_change_delivery_or_expose_a_false_zero(tmp_path):
    def unavailable(*_args):
        raise OSError("storage unavailable")

    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    vault = EncryptedSettingVault(repository, tmp_path / "bot-plugins.key", "bot_plugin.feishu")
    server = SimpleNamespace(store=store)
    try:
        calls = []
        repository.record_bot_delivery = unavailable
        worker = FeishuNotifications(server, repository, "test", SimpleNamespace(send=lambda text: calls.append(text) or True))
        worker._send("warning")
        assert calls == ["warning"] and not worker.delivery_failed
        repository.bot_delivery_stats = unavailable
        assert FeishuBotPlugin(server, vault).snapshot()["delivery_stats"] is None
        assert FeishuBotPlugin(server, None).snapshot()["delivery_stats"] is None
    finally:
        store.close()
