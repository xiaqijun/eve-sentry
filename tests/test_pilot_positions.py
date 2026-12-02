from types import SimpleNamespace

from app.server.http_server import IntelRequestHandler, _monitoring_target_state, _next_monitoring_heartbeat_stale_in
from app.server.intel_store import IntelStore
from app.server.monitoring_scope import MonitoringScope, scoped_heartbeat
from app.server.state_maintenance import pilot_position_state


def heartbeat(system_name, seen_at="2026-12-02T01:00:00Z", **changes):
    return {
        "client_id": "detector",
        "client_type": "detector_client",
        "online": True,
        "seen_at": seen_at,
        "health_status": "online",
        "age_seconds": 2,
        "degraded_after_seconds": 15,
        "details": {"monitoring": False, "pilot_positions": [
            {"character_name": "One", "system_name": system_name, "alerts": False}
        ]},
        **changes,
    }


def test_idle_positions_wake_the_stream_on_move_expiry_or_alert_change_only():
    original = heartbeat("A")
    tick = heartbeat("A", "2026-12-02T01:00:05Z")
    moved = heartbeat("B", "2026-12-02T01:00:09Z")
    state = lambda *items: pilot_position_state({"heartbeats": list(items)})
    assert state(original) == state(tick)
    assert state(original, moved) == state(moved, original) == state(moved)
    assert state(tick) != state(moved)
    moved["details"]["pilot_positions"][0]["alerts"] = True
    assert state(moved) != state(heartbeat("B"))
    assert state(heartbeat("B", online=False)) == ()
    assert _next_monitoring_heartbeat_stale_in({"heartbeats": [tick]}) == 13.01


def test_projected_pilot_positions_respect_server_scope_without_mutating_diagnostics():
    store = SimpleNamespace(_monitoring_scope=MonitoringScope(enabled=True, systems=(("A", 1),)))
    sample = heartbeat("A")
    sample["details"]["pilot_positions"].append({"character_name": "Unknown", "system_name": "B"})
    projected = scoped_heartbeat(store, sample)
    assert [row["character_name"] for row in projected["details"]["pilot_positions"]] == ["One"]
    assert len(sample["details"]["pilot_positions"]) == 2


def test_an_idle_pilot_move_updates_web_bootstrap_without_a_monitoring_node_event():
    handler = IntelRequestHandler.__new__(IntelRequestHandler)
    def bootstrap(position):
        return {"clients": {"heartbeats": [position]}}
    a = bootstrap(heartbeat("A"))
    same_position = bootstrap(heartbeat("A", "2026-12-02T01:00:05Z"))
    b = bootstrap(heartbeat("B"))
    assert handler._bootstrap_event_fingerprint(a) == handler._bootstrap_event_fingerprint(same_position)
    assert handler._bootstrap_event_fingerprint(a) != handler._bootstrap_event_fingerprint(b)
    assert _monitoring_target_state(a["clients"]) == _monitoring_target_state(b["clients"]) == []


def test_an_ocr_upload_cannot_keep_an_old_window_snapshot_online(tmp_path, monkeypatch):
    store = IntelStore(tmp_path / "intel.json", systems={}, links=[])
    first = "2026-12-02T01:00:00+00:00"
    later = "2026-12-02T01:00:12+00:00"
    future = "2099-12-31T00:00:00Z"
    ages = {first: 0.0, later: 0.0, future: 0.0}
    monkeypatch.setattr(store, "_heartbeat_age_seconds", ages.get)
    monkeypatch.setattr("app.server.intel_store.utc_now_iso", lambda: first)
    payload = heartbeat("A", future)
    payload["server_received_at"] = future
    payload["details"]["pilot_positions_at"] = future
    payload["details"]["_server_pilot_positions_received_at"] = future
    current = store.record_heartbeat(payload)
    assert current["details"]["pilot_positions_at"] == first
    assert current["details"]["pilot_positions"]
    # A pre-upgrade record has no server-owned receipt. Its cached, public
    # timestamp cannot revive positions until a complete snapshot arrives.
    old = heartbeat("A", first)
    old["details"]["pilot_positions_at"] = future
    legacy_view = store._heartbeat_view(old)
    assert legacy_view["details"]["pilot_positions"] == []
    assert "pilot_positions_at" not in legacy_view["details"]
    ages[first] = 12.0
    monkeypatch.setattr("app.server.intel_store.utc_now_iso", lambda: later)
    refreshed = store.refresh_detector_heartbeat("detector")
    assert refreshed["details"]["pilot_positions_at"] == first
    assert _next_monitoring_heartbeat_stale_in({"heartbeats": [refreshed]}) == 3.01
    ages[first] = 16.0
    refreshed = store.refresh_detector_heartbeat("detector")
    assert refreshed["online"] is True
    assert refreshed["details"]["pilot_positions"] == []
