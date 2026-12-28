"""Feishu event outcomes are distinct from webhook attempts."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.server import feishu_notifications as notifications
from app.server.auth_store import AuthRepository
from app.server.feishu_bot_plugin import FeishuBotPlugin
from app.server.feishu_notifications import CURSOR_KEY, FeishuNotifications
from tests.auth_test_store import AuthTestStore


def run_events(tmp_path, monkeypatch, count, *, throttle=False, reject=False):
    started = datetime.now(UTC)
    elapsed = 0.0

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return started + timedelta(seconds=elapsed)

    store = AuthTestStore(tmp_path / "intel.json")
    repo = AuthRepository(store._connect)
    repo.set_setting(CURSOR_KEY, "fixture:0", started.isoformat())
    events = [
        {"seq": seq, "event_type": "alert.entered", "created_at": started.isoformat(),
         "entity_key": f"hidden-{seq}", "payload": {"system_name": f"hidden-{seq}", "hostile_count": 1}}
        for seq in range(1, count + 1)
    ]
    calls = []
    live = []

    def send(text):
        calls.append(text)
        if throttle and len(calls) == 1:
            events.append({**events[0], "seq": count + 1, "event_type": "alert.cleared"})
            raise notifications._RateLimited(5)
        return not reject

    def page(*, after_seq, limit):
        return events[after_seq:after_seq + limit]

    def version(key):
        return max(event["seq"] for event in events if event["entity_key"] == key)

    server = SimpleNamespace(
        store=SimpleNamespace(list_intel_event_page=page, system_event_version=version),
        register_embedded_listener=lambda _: lambda: None,
    )
    worker = FeishuNotifications(server, repo, "fixture", SimpleNamespace(send=send))
    plugin = FeishuBotPlugin(server, None)
    plugin.vault = SimpleNamespace(repository=repo)
    plugin.runtime = worker

    def advance(delay):
        nonlocal elapsed
        elapsed += delay
        if delay == 5:
            live.append(plugin.snapshot()["event_delivery"]["oldest_pending_seconds"])
        if elapsed > 130:
            worker._stop.set()
        return worker._stop.is_set()

    monkeypatch.setattr(notifications, "datetime", Clock)
    monkeypatch.setattr(notifications, "time", SimpleNamespace(monotonic=lambda: elapsed))
    monkeypatch.setattr(worker._stop, "wait", advance)
    monkeypatch.setattr(worker._wake, "wait", lambda _: worker._stop.set())
    try:
        worker._run()
        assert repo.setting(CURSOR_KEY) == f"fixture:{len(events)}"
        plugin.runtime = None
        result = plugin.snapshot()
        assert "hidden-" not in str(result)
        return result, calls, live
    finally:
        store.close()


def test_burst_explains_expired_events_even_when_every_attempt_succeeds(tmp_path, monkeypatch):
    result, calls, _ = run_events(tmp_path, monkeypatch, 100)
    assert len(calls) == 86
    assert result["delivery_stats"] == {"success": 86, "failed": 0}
    assert result["event_delivery"] == {
        "total": 100, "delivered": 86, "expired": 14, "rejected": 0,
        "superseded": 0, "oldest_pending_seconds": None,
    }


def test_limit_recovery_drops_obsolete_alert_and_keeps_other_systems(tmp_path, monkeypatch):
    result, calls, live = run_events(tmp_path, monkeypatch, 2, throttle=True)
    assert live == [5]
    assert len(calls) == 3 and "hidden-2" in calls[1] and "清空" in calls[2]
    assert result["delivery_stats"] == {"success": 2, "failed": 1}
    assert result["event_delivery"]["total"] == 3
    assert result["event_delivery"]["superseded"] == 1
    assert result["event_delivery"]["delivered"] == 2


def test_permanent_rejection_counts_as_one_final_event(tmp_path, monkeypatch):
    result, calls, _ = run_events(tmp_path, monkeypatch, 1, reject=True)
    assert len(calls) == 1
    assert result["event_delivery"]["rejected"] == result["event_delivery"]["total"] == 1
    assert result["delivery_stats"]["failed"] == 1
