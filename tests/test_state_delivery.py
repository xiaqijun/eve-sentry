"""Failure boundaries between committed intel, stream replay and bot wakeups."""

from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import pytest

from app.server.bot_integrations import BotIntegrations
from app.server.event_replay import ReplayStalled, events_through_snapshot, state_message
from app.server.http_server import IntelRequestHandler
from app.server.intel_store import IntelStore
from app.server.postgres_store import PostgreSQLIntelStore
from app.server.state_commit import ordered_state_write
from app.server.state_notifications import EmbeddedListeners


def test_replay_stays_on_one_snapshot_across_overlapping_pages():
    calls = []

    def next_page(**kwargs):
        calls.append(kwargs)
        return [{"seq": 4}, {"seq": 6}, {"seq": 9}]

    events = events_through_snapshot(
        [{"seq": 2}, {"seq": 4}], after_seq=2, watermark=6,
        list_events=next_page, limit=3,
    )
    assert [event["seq"] for event in events] == [4, 6]
    assert calls == [{"after_seq": 4, "since": "", "limit": 3}]


def test_replay_stops_on_stale_page_without_acknowledging_newer_events():
    events = events_through_snapshot(
        [{"seq": 4}], after_seq=3, watermark=7,
        list_events=lambda **kwargs: [{"seq": 4}], limit=1,
    )
    assert next(events) == {"seq": 4}
    with pytest.raises(ReplayStalled, match="state:4"):
        next(events)


@pytest.mark.parametrize("kind,name", [
    ("alert.entered", "alert"), ("alert.updated", "alert"), ("alert.cleared", "safe"),
])
def test_stream_message_filters_unknown_rosters_without_mutating_event(kind, name):
    payload = {"freshness": "unknown", "hostile_count": 2, "hostile_personnel": ["Pilot"]}
    event = {"seq": 8, "event_type": kind, "entity_key": " Jita ", "payload": payload}
    wire_name, event_id, data = state_message(event)
    assert (wire_name, event_id, data["system_name"]) == (name, "state:8", "Jita")
    assert data["active"] == (name == "alert")
    assert data["hostile_count"] == 0 and data["hostile_personnel"] == []
    assert payload["hostile_count"] == 2 and "id" not in payload
    assert state_message({**event, "event_type": "unsupported"}) is None


def test_empty_snapshot_does_not_read_whitelist_sources_from_live_memory():
    class Store:
        _scorer = SimpleNamespace(
            suppress_whitelisted_reports=True, watchlist=SimpleNamespace(whitelist=["Friendly"]),
        )

        def _visible_reports(self, reports):
            assert reports == []
            return []

    handler = object.__new__(IntelRequestHandler)
    items = [{"name": "Friendly"}, {"name": "Pilot", "source_observation_ids": ["new"]}]
    assert handler._visible_active_items_from_reports(Store(), items, []) == [items[1]]


def test_embedded_callbacks_can_unsubscribe_and_fail_independently(caplog):
    listeners = EmbeddedListeners()
    calls = []

    def once():
        calls.append("once")
        unregister()
        unregister()
        listeners.subscribe(lambda: calls.append("next"))
        raise RuntimeError("broken consumer")

    unregister = listeners.subscribe(once)
    listeners.subscribe(lambda: calls.append("stable"))
    listeners.notify()
    assert sorted(calls) == ["once", "stable"]
    calls.clear()
    listeners.notify()
    assert sorted(calls) == ["next", "stable"]
    assert "Embedded event listener failed" in caplog.text


def test_shutdown_runs_all_plugins_even_if_one_fails():
    stopped = []

    def fail():
        stopped.append("second")
        raise RuntimeError("stop failed")

    registry = BotIntegrations(
        SimpleNamespace(id="first", stop=lambda: stopped.append("first")),
        SimpleNamespace(id="second", stop=fail),
    )
    with pytest.raises(RuntimeError, match="stop failed"):
        registry.stop()
    assert stopped == ["second", "first"]


@pytest.mark.parametrize("failure", ["connect", "write", "commit"])
def test_failed_state_write_marks_repair_and_releases_next_ticket(failure):
    store = PostgreSQLIntelStore.__new__(PostgreSQLIntelStore)
    repairs = []
    store._state_repair = SimpleNamespace(mark=lambda: repairs.append(store._db_write_serving_ticket))

    @contextmanager
    def connection():
        if failure == "connect":
            raise RuntimeError(failure)
        yield object()
        if failure == "commit":
            raise RuntimeError(failure)

    store._connect = connection
    ticket = store._reserve_db_write()
    next_ticket = store._reserve_db_write()
    with pytest.raises(RuntimeError, match=failure):
        with ordered_state_write(store, ticket):
            if failure == "write":
                raise RuntimeError(failure)
    assert repairs == [ticket]
    assert store._db_write_serving_ticket == next_ticket
    store._connect = lambda: nullcontext(object())
    with ordered_state_write(store, next_ticket):
        pass
    assert store._db_write_serving_ticket == next_ticket + 1
    assert repairs == [ticket]


@pytest.mark.parametrize("success", [False, True])
def test_ocr_worker_wakes_consumers_only_after_persistence(tmp_path, success):
    class Resolver:
        def enrich_observation(self, observation):
            observation.character_ids = [123]
            return observation

    calls = []

    def persist(*args, **kwargs):
        calls.append("persist")
        if not success:
            raise RuntimeError("write failed")

    store = IntelStore(tmp_path / "intel.json", systems={}, links=[], resolver=Resolver())
    tasks = []
    store._esi_worker.submit = lambda key, task: tasks.append(task) or True
    store.set_change_notifier(lambda: calls.append("notify"))
    store._persist_ocr_esi_result = persist
    try:
        presence = {
            "client_id": "detector-client:test", "system_name": "S-KSWL",
            "hostile_icon_count": 1,
        }
        store.record_hostile_presence(presence)
        store.record_ocr_snapshot({**presence, "names": ["Pilot"]})
        task, = tasks
        if success:
            store._process_ocr_esi_task(task)
            assert calls == ["persist", "notify"]
        else:
            with pytest.raises(RuntimeError, match="write failed"):
                store._process_ocr_esi_task(task)
            assert calls == ["persist"]
    finally:
        store.close()
