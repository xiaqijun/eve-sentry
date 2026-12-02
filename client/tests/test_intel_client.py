import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.alert_client import (
    AlertClientState,
    AlertEventConsumer,
    AlertOverlay,
    AlertTrayController,
    LocalStarMapWidget,
    OVERLAY_MIN_WIDTH,
    RESIZE_BOTTOM,
    RESIZE_RIGHT,
    active_alert_keys_from_bootstrap,
    aggregate_alert_summaries,
    alert_hostile_count,
    build_heartbeat_details,
    format_alert_time,
    parse_args,
    prune_inactive_alert_summaries,
    summarize_alert,
    sync_alert_summaries_from_bootstrap,
    update_alert_summaries_active,
)
from app.intel_client import AlertPoller, IntelApiClient, IntelApiError, ReportPoller

# The monorepo keeps the client and server in separate ``app`` roots. Client
# modules are imported first above; extend their package paths only for this
# integration module so the real server package can participate in the tests.
import app as app_package
import app.channels as app_channels
import app.core as app_core
import app.engine as app_engine


_SERVER_APP_ROOT = Path(__file__).resolve().parents[2] / "app"
for package, path in (
    (app_package, _SERVER_APP_ROOT),
    (app_channels, _SERVER_APP_ROOT / "channels"),
    (app_core, _SERVER_APP_ROOT / "core"),
    (app_engine, _SERVER_APP_ROOT / "engine"),
):
    resolved = str(path)
    if resolved not in package.__path__:
        package.__path__.insert(0, resolved)

from app.server.http_server import IntelHTTPServer
from app.server.intel_store import IntelStore


def eve_chat_timestamp(offset_seconds: int = 0) -> str:
    return (
        datetime.now(timezone.utc).replace(microsecond=0)
        + timedelta(seconds=offset_seconds)
    ).strftime("%Y.%m.%d %H:%M:%S")


class FakeApi:
    def __init__(self, batches):
        self.batches = list(batches)
        self.alert_filters = []
        self.stream_since = []
        self.stream_last_event_ids = []

    def list_reports(self, limit=50):
        _ = limit
        if not self.batches:
            return []
        return self.batches.pop(0)

    def list_alerts(
        self,
        limit=50,
        min_score=None,
        min_level="",
    ):
        self.alert_filters.append((min_score, min_level))
        return self.list_reports(limit=limit)

    def stream_alerts(
        self,
        since="",
        last_event_id="",
        limit=50,
        timeout=30.0,
        min_score=None,
        min_level="",
    ):
        _ = timeout
        self.stream_since.append(since)
        self.stream_last_event_ids.append(last_event_id)
        self.alert_filters.append((min_score, min_level))
        return self.list_reports(limit=limit)

    def iter_alert_events(self, **kwargs):
        for alert in self.stream_alerts(**kwargs):
            yield alert

class RecordingClient(IntelApiClient):
    def __init__(self):
        super().__init__("http://example.invalid")
        self.calls = []

    def _request(self, method, path, payload=None, params=None):
        self.calls.append(
            {
                "method": method,
                "path": path,
                "payload": payload,
                "params": params,
            }
        )
        if path.endswith("/clients/heartbeats"):
            return {"heartbeat": {"client_id": "client-1", "online": True}}
        if path.endswith("/heartbeats"):
            return {"heartbeats": [], "summary": {"count": 0}, "count": 0}
        if path.endswith("/esi/status"):
            return {"enabled": False, "authenticated": False}
        if path.endswith("/esi/session"):
            return {"snapshot": {"location": None}}
        if "/alerts/" in path:
            return {"detail": {"alert": {"id": "evt-1"}}}
        if path.endswith("/reports"):
            return {"reports": []}
        if path.endswith("/observations"):
            return {"observations": []}
        if path.endswith("/alerts"):
            return {"alerts": []}
        if path.endswith("/clients"):
            return {"clients": {"heartbeats": [], "summary": {"count": 0}}}
        if path.endswith("/config"):
            return {"config": {"schema_version": "scoring_config.v1"}}
        if path.endswith("/bootstrap"):
            return {"bootstrap": {"schema_version": "intel_bootstrap.v1"}}
        if path.endswith("/map/neighborhood"):
            return {"map": {"systems": [], "links": [], "centers": []}}
        if path.endswith("/map"):
            return {"map": {"systems": [], "links": [], "summary": {}}}
        if "/map/systems/" in path:
            return {
                "system": {
                    "profile": {"system_id": 30002813, "name": "Tama"},
                    "intel": {"entity": {"entity_type": "system"}},
                }
            }
        if "/characters/by-name/" in path or path.endswith("/characters/123"):
            return {"character": {"character_id": 123, "name": "Alice Prime"}}
        if path.endswith("/systems/by-name/S-KSWL"):
            return {"system": {"system_id": 30002814, "name": "S-KSWL"}}
        if path.endswith("/systems/30002813"):
            return {"system": {"system_id": 30002813, "name": "Tama"}}
        return {"ok": True, "report": {"id": "r-1"}, "observation": {"id": "o-1"}}


def test_intel_api_client_targets_v1_routes_for_http_requests():
    api = RecordingClient()

    api.post_report(system="Tama", names=["Alice"])
    api.post_observation(system_name="Tama", names=["Alice"])
    api.post_channel_line("Tama Alice", channel="Alliance Intel")
    api.post_heartbeat("client-1", "channel_client")
    api.list_heartbeats()
    api.esi_status()
    api.system_profile(30002813)
    api.character_profile(123)
    api.character_by_name("Alice Prime")
    api.system_by_name("S-KSWL")
    api.list_reports()
    api.list_observations()
    api.list_alerts()
    api.alert_detail("evt-1")
    api.bootstrap()
    api.map_snapshot()
    api.map_neighborhood(["Tama"], [30002813], hops=10)
    api.map_system(30002813)

    assert [call["path"] for call in api.calls] == [
        "/api/v1/reports",
        "/api/v1/observations",
        "/api/v1/channel-lines",
        "/api/v1/clients/heartbeats",
        "/api/v1/clients",
        "/api/v1/esi/status",
        "/api/v1/systems/30002813",
        "/api/v1/characters/123",
        "/api/v1/characters/by-name/Alice%20Prime",
        "/api/v1/systems/by-name/S-KSWL",
        "/api/v1/reports",
        "/api/v1/observations",
        "/api/v1/alerts",
        "/api/v1/alerts/evt-1",
        "/api/v1/bootstrap",
        "/api/v1/map",
        "/api/v1/map/neighborhood",
        "/api/v1/map/systems/30002813",
    ]
    assert api.calls[-2]["params"] == {
        "systems": "Tama",
        "system_ids": "30002813",
        "hops": "10",
    }


def test_intel_api_client_can_defer_channel_line_enrichment():
    api = RecordingClient()

    api.post_channel_line(
        "Tama Alice",
        channel="Alliance Intel",
        defer_enrichment=True,
    )

    assert api.calls == [
        {
            "method": "POST",
            "path": "/api/v1/channel-lines",
            "payload": {
                "line": "Tama Alice",
                "channel": "Alliance Intel",
                "defer_enrichment": True,
            },
            "params": None,
        }
    ]


def test_intel_api_client_targets_v1_event_stream(monkeypatch):
    captured = {}

    class FakeResponse:
        def __init__(self):
            self.lines = iter(
                [
                    b"id: evt-1\n",
                    b"event: alert\n",
                    b'data: {"id": "evt-1"}\n',
                    b"\n",
                    b"",
                ]
            )

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return b'id: evt-1\nevent: alert\ndata: {"id": "evt-1"}\n\n'

        def readline(self):
            return next(self.lines)

    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["headers"] = dict(request.header_items())
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr("app.intel_client.urlopen", fake_urlopen)
    api = IntelApiClient("http://example.invalid", timeout=3.0)

    alerts = api.stream_alerts(
        last_event_id="evt-0",
        timeout=0,
        ack_capability="alert-ack.v1",
        connection_id="connection-1",
        client_id="client-1",
    )

    assert alerts == [{"id": "evt-1"}]
    assert captured["url"] == "http://example.invalid/api/v1/events?limit=50&timeout=0"
    assert captured["headers"]["Last-event-id"] == "evt-0"
    assert captured["headers"]["X-eve-sentry-alert-ack"] == "alert-ack.v1"
    assert captured["headers"]["X-eve-sentry-connection-id"] == "connection-1"
    assert captured["headers"]["X-eve-sentry-client-id"] == "client-1"


def test_intel_api_client_uses_keepalive_as_sse_liveness_watchdog(monkeypatch):
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def readline(self):
            return b""

    def fake_urlopen(_request, timeout=0):
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr("app.intel_client.urlopen", fake_urlopen)
    api = IntelApiClient("http://example.invalid", timeout=15.0)

    assert list(api.iter_events(timeout=30.0, heartbeat=1.0)) == []
    assert captured["timeout"] == 15.0


def test_intel_api_client_iterates_sse_alerts_incrementally(monkeypatch):
    class FakeResponse:
        def __init__(self):
            self.lines = iter(
                [
                    b"id: evt-1\n",
                    b"event: alert\n",
                    b'data: {"id": "evt-1", "names": ["Alice"]}\n',
                    b"\n",
                    b"",
                ]
            )

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            raise AssertionError("incremental SSE must not call read()")

        def readline(self):
            return next(self.lines)

    monkeypatch.setattr(
        "app.intel_client.urlopen",
        lambda request, timeout=0: FakeResponse(),
    )
    api = IntelApiClient("http://example.invalid", timeout=3.0)

    first = next(api.iter_alert_events(timeout=0))

    assert first == {"id": "evt-1", "names": ["Alice"]}


def test_intel_api_client_iterates_bootstrap_and_alert_events(monkeypatch):
    class FakeResponse:
        def __init__(self):
            self.lines = iter(
                [
                    b"id: boot-1\n",
                    b"event: bootstrap\n",
                    b'data: {"alerts": []}\n',
                    b"\n",
                    b"id: state:5\n",
                    b"\n",
                    b"id: evt-1\n",
                    b"event: alert\n",
                    b'data: {"id": "evt-1"}\n',
                    b"\n",
                    b"",
                ]
            )

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def readline(self):
            return next(self.lines)

    monkeypatch.setattr(
        "app.intel_client.urlopen",
        lambda request, timeout=0: FakeResponse(),
    )
    api = IntelApiClient("http://example.invalid", timeout=3.0)

    events = list(api.iter_events(timeout=0))

    assert events == [
        {"id": "boot-1", "event": "bootstrap", "data": {"alerts": []}},
        {"id": "evt-1", "event": "alert", "data": {"id": "evt-1"}},
    ]


def test_intel_api_client_stops_sse_after_keepalive(monkeypatch):
    captured = {}

    class FakeResponse:
        def __init__(self):
            self.readline_calls = 0

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def readline(self):
            self.readline_calls += 1
            return b": keepalive\n"

    response = FakeResponse()

    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        return response

    stop_checks = 0

    def should_stop():
        nonlocal stop_checks
        stop_checks += 1
        return stop_checks >= 4

    monkeypatch.setattr("app.intel_client.urlopen", fake_urlopen)
    api = IntelApiClient("http://example.invalid", timeout=3.0)

    events = list(
        api.iter_events(
            timeout=30,
            heartbeat=1.0,
            should_stop=should_stop,
            include_bootstrap=True,
        )
    )

    assert events == []
    assert "heartbeat=1.0" in captured["url"]
    assert "bootstrap=true" in captured["url"]
    assert response.readline_calls == 1


def test_intel_api_client_posts_and_lists_reports(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)

        created = api.post_report(
            system="Tama",
            names=["Alice"],
            source="test-detector",
            seen_at="2026-06-29T12:00:00+00:00",
        )
        report_id = created["report"]["id"]

        reports = api.list_reports(system="tama", limit=10)

        assert [report["id"] for report in reports] == [report_id]
        assert reports[0]["names"] == ["Alice"]

        observations = api.list_observations(system="tama", limit=10)
        alerts = api.list_alerts(limit=10)

        assert [item["id"] for item in observations] == [report_id]
        assert alerts == []
    finally:
        server.stop()


def test_intel_api_client_posts_observations(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)

        created = api.post_observation(
            system_name="Tama",
            names=["Alice"],
            source="intel_channel",
            raw_text="Tama Alice",
            metadata={"hostile_count": 1, "sender": "Scout A"},
            seen_at="2026-06-29T12:00:00+00:00",
        )

        observation_id = created["observation"]["id"]
        assert created["alert"]["id"] == f"evt_{observation_id}"
        assert created["alert"]["score"] == 30
        assert created["observation"]["metadata"]["sender"] == "Scout A"

    finally:
        server.stop()


def test_intel_api_client_posts_ocr_snapshot(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url, timeout=1)
        api.post_hostile_presence(
            client_id="detector-client:test",
            source_instance="EVE - Hajimi6",
            system_name="S-KSWL",
            hostile_icon_count=1,
            seen_at="2026-07-03T10:00:00+00:00",
        )

        result = api.post_ocr_snapshot(
            client_id="detector-client:test",
            source_instance="EVE - Hajimi6",
            system_name="S-KSWL",
            names=["Alice"],
            seen_at="2026-07-03T10:00:00+00:00",
        )

        assert result["created"] == 1
        assert api.get_active_intel()["count"] == 2
    finally:
        server.stop()


def test_intel_api_client_retries_transient_ocr_snapshot_failure():
    class FlakyClient(IntelApiClient):
        def __init__(self):
            super().__init__("http://example.invalid")
            self.attempts = 0

        def _request(self, method, path, payload=None, params=None):
            _ = method, path, payload, params
            self.attempts += 1
            if self.attempts == 1:
                try:
                    raise TimeoutError("timed out")
                except TimeoutError as exc:
                    raise IntelApiError("timed out") from exc
            return {"refreshed": 1}

    api = FlakyClient()

    result = api.post_ocr_snapshot(
        client_id="detector-client:test",
        source_instance="EVE - Hajimi6",
        system_name="S-KSWL",
        names=["Alice"],
    )

    assert result == {"refreshed": 1}
    assert api.attempts == 2


def test_intel_api_client_posts_hostile_icon_count():
    class RecordingClient(IntelApiClient):
        def __init__(self):
            super().__init__("http://example.invalid")
            self.payload = None

        def _request(self, method, path, payload=None, params=None):
            _ = method, path, params
            self.payload = payload
            return {"created": 1}

    api = RecordingClient()

    api.post_ocr_snapshot(
        client_id="detector-client:test",
        source_instance="EVE - Hajimi6",
        system_name="S-KSWL",
        names=["Alice"],
        hostile_icon_count=1,
    )

    assert "hostile_icon_count" not in api.payload


def test_intel_api_client_posts_full_frame_ocr_evidence():
    class RecordingClient(IntelApiClient):
        def __init__(self):
            super().__init__("http://example.invalid")
            self.payload = None

        def _request(self, method, path, payload=None, params=None):
            _ = method, path, params
            self.payload = payload
            return {"created": 1}

    api = RecordingClient()
    api.post_ocr_snapshot(
        client_id="detector-client:test",
        source_instance="EVE - Hajimi6",
        system_name="S-KSWL",
        names=["Friendly Pilot", "Enemy Pilot"],
        hostile_icon_count=1,
        ocr_candidates=[
            {"text": "Friendly Pilot", "left": 20, "top": 4, "right": 100, "bottom": 14},
            {"text": "Enemy Pilot", "left": 20, "top": 20, "right": 100, "bottom": 30},
        ],
        hostile_icons=[{"left": 6, "top": 20, "right": 16, "bottom": 30}],
    )

    assert "ocr_candidates" not in api.payload
    assert "hostile_icons" not in api.payload


def test_intel_api_client_posts_zero_hostile_presence_to_clear_state():
    class RecordingPresenceClient(IntelApiClient):
        def __init__(self):
            super().__init__("http://example.invalid")
            self.call = None

        def _request(self, method, path, payload=None, params=None):
            self.call = (method, path, payload, params)
            return {"hostile_icon_count": 0}

    api = RecordingPresenceClient()

    result = api.post_hostile_presence(
        client_id="detector-client:test",
        source_instance="EVE - Hajimi6",
        system_name="S-KSWL",
        system_id=30000001,
        hostile_icon_count=0,
        snapshot_id="presence-1",
        sequence=7,
        captured_at="2026-08-07T00:00:00+00:00",
    )

    assert result == {"hostile_icon_count": 0}
    assert api.call == (
        "POST",
        "/api/v1/hostile-presence",
        {
            "client_id": "detector-client:test",
            "source_instance": "EVE - Hajimi6",
            "system_name": "S-KSWL",
            "hostile_icon_count": 0,
            "system_id": 30000001,
            "snapshot_id": "presence-1",
            "sequence": 7,
            "captured_at": "2026-08-07T00:00:00+00:00",
        },
        None,
    )


def test_intel_api_client_does_not_retry_non_transport_ocr_snapshot_failure():
    class RejectingClient(IntelApiClient):
        def __init__(self):
            super().__init__("http://example.invalid")
            self.attempts = 0

        def _request(self, method, path, payload=None, params=None):
            _ = method, path, payload, params
            self.attempts += 1
            raise IntelApiError("client_id is required")

    api = RejectingClient()

    with pytest.raises(IntelApiError, match="client_id is required"):
        api.post_ocr_snapshot(
            client_id="",
            source_instance="EVE - Hajimi6",
            system_name="S-KSWL",
            names=[],
        )

    assert api.attempts == 1


def test_intel_api_client_posts_and_lists_heartbeats(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)

        heartbeat = api.post_heartbeat(
            client_id="channel-client:test",
            client_type="channel_client",
            label="Channel Client",
            heartbeat_interval_seconds=5,
            details={"server_parse": True},
        )
        heartbeats = api.list_heartbeats()

        assert heartbeat["client_id"] == "channel-client:test"
        assert heartbeat["details"]["server_parse"] is True
        assert heartbeats[0]["client_type"] == "channel_client"
    finally:
        server.stop()


def test_intel_api_client_filters_alerts_by_score_and_level(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)

        low = api.post_channel_line(
            f"[ {eve_chat_timestamp()} ] Scout A > Tama +1 reds",
            channel="Alliance Intel",
        )
        medium = api.post_channel_line(
            f"[ {eve_chat_timestamp(1)} ] Scout B > Tama +3 reds",
            channel="Alliance Intel",
        )
        assert {item["id"] for item in api.list_alerts(min_score=20)} == {
            low["alert"]["id"],
            medium["alert"]["id"],
        }
        assert {item["id"] for item in api.stream_alerts(timeout=0, min_level="low")} == {
            low["alert"]["id"],
            medium["alert"]["id"],
        }
    finally:
        server.stop()


def test_intel_api_client_ignores_sse_keepalive_comments():
    api = IntelApiClient("http://example.invalid")
    body = (
        ": keepalive\n\n"
        "id: evt-1\n"
        "event: alert\n"
        'data: {"id": "evt-1", "names": ["Alice"]}\n\n'
        ": keepalive\n\n"
    )

    assert api._parse_alert_events(body) == [
        {"id": "evt-1", "names": ["Alice"]},
    ]


def test_intel_api_client_posts_raw_channel_lines(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)

        created = api.post_channel_line(
            f"[ {eve_chat_timestamp()} ] Scout A > Tama +3 reds",
            channel="Alliance Intel",
        )

        assert created["observation"]["system_name"] == "Tama"
        assert created["observation"]["source"] == "intel_channel"
        assert created["observation"]["metadata"]["hostile_count"] == 3
        assert created["alert"]["score"] == 30
        assert api.list_observations(source="intel_channel")[0]["id"] == (
            created["observation"]["id"]
        )
    finally:
        server.stop()


def test_intel_api_client_reports_public_esi_only(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)
        status = api.esi_status()
        assert status["authenticated"] is False
        assert status["refreshable"] is False
        assert api.current_esi_system() is None
        with pytest.raises(IntelApiError, match="authenticated ESI is disabled"):
            api.esi_session(include_location=True, include_contacts=False)
    finally:
        server.stop()


def test_intel_api_client_fetches_alert_details(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)

        created = api.post_observation(
            system_name="Tama",
            names=["Alice"],
            source="intel_channel",
            raw_text="Tama Alice",
            seen_at="2026-06-29T12:00:00+00:00",
        )
        detail = api.alert_detail(created["alert"]["id"])

        assert detail["schema_version"] == "alert_detail.v1"
        assert detail["alert"]["id"] == created["alert"]["id"]
        assert detail["observation"]["id"] == created["observation"]["id"]
        assert detail["entities"]["systems"] == [
            {"system_id": None, "name": "Tama"}
        ]
        assert detail["context"]["channel_mentions"] == []
        assert isinstance(detail["explanation"]["degraded_sources"], list)
    finally:
        server.stop()


def test_report_poller_ignores_seeded_reports_and_returns_newest_batch_in_order():
    existing = [{"id": "old", "seen_at": "1", "names": ["Old"]}]
    latest_first = [
        {"id": "new-2", "seen_at": "3", "names": ["Carol"]},
        {"id": "new-1", "seen_at": "2", "names": ["Bob"]},
        {"id": "old", "seen_at": "1", "names": ["Old"]},
    ]
    api = FakeApi([existing, latest_first])
    poller = ReportPoller(api)

    poller.seed_existing()

    assert [report["id"] for report in poller.poll_new()] == ["new-1", "new-2"]


def test_alert_poller_ignores_seeded_alerts_and_returns_newest_batch_in_order():
    existing = [{"id": "old", "created_at": "1", "names": ["Old"]}]
    latest_first = [
        {"id": "new-2", "created_at": "3", "names": ["Carol"]},
        {"id": "new-1", "created_at": "2", "names": ["Bob"]},
        {"id": "old", "created_at": "1", "names": ["Old"]},
    ]
    api = FakeApi([existing, latest_first])
    poller = AlertPoller(api)

    poller.seed_existing()

    assert [alert["id"] for alert in poller.poll_new()] == ["new-1", "new-2"]


def test_alert_poller_accepts_initial_seen_ids():
    latest_first = [
        {"id": "new", "created_at": "2", "names": ["Bob"]},
        {"id": "old", "created_at": "1", "names": ["Old"]},
    ]
    api = FakeApi([latest_first])
    poller = AlertPoller(api, seen_ids=["old"])

    assert [alert["id"] for alert in poller.poll_new()] == ["new"]


def test_alert_poller_reads_event_stream_in_stream_order():
    stream_order = [
        {"id": "new-1", "created_at": "2", "names": ["Bob"]},
        {"id": "new-2", "created_at": "3", "names": ["Carol"]},
    ]
    api = FakeApi([stream_order])
    poller = AlertPoller(api)

    assert [alert["id"] for alert in poller.stream_new(timeout=0)] == [
        "new-1",
        "new-2",
    ]


def test_alert_poller_sends_since_cursor_to_event_stream():
    api = FakeApi(
        [
            [
                {"id": "new-1", "created_at": "2", "names": ["Bob"]},
                {"id": "new-2", "created_at": "3", "names": ["Carol"]},
            ],
            [
                {"id": "new-3", "created_at": "4", "names": ["Dora"]},
            ],
        ]
    )
    poller = AlertPoller(api)

    assert [alert["id"] for alert in poller.stream_new(timeout=0)] == [
        "new-1",
        "new-2",
    ]
    assert [alert["id"] for alert in poller.stream_new(timeout=0)] == ["new-3"]
    assert api.stream_since == ["", ""]
    assert api.stream_last_event_ids == ["", "new-2"]


def test_alert_poller_seed_and_polling_advance_stream_cursor():
    api = FakeApi(
        [
            [
                {"id": "existing-2", "created_at": "2", "names": ["Old 2"]},
                {"id": "existing-1", "created_at": "1", "names": ["Old 1"]},
            ],
            [
                {"id": "new-3", "created_at": "3", "names": ["New"]},
            ],
            [
                {"id": "new-4", "created_at": "4", "names": ["Stream"]},
            ],
        ]
    )
    poller = AlertPoller(api)

    poller.seed_existing()
    assert [alert["id"] for alert in poller.poll_new()] == ["new-3"]
    assert [alert["id"] for alert in poller.stream_new(timeout=0)] == ["new-4"]
    assert api.stream_since == [""]
    assert api.stream_last_event_ids == ["new-3"]


def test_alert_poller_resumes_real_event_stream_with_last_event_id(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)
        poller = AlertPoller(api)

        first = api.post_channel_line(
            f"[ {eve_chat_timestamp()} ] Scout A > Tama +1 reds",
            channel="Alliance Intel",
        )
        first_alert_id = first["alert"]["id"]

        assert [alert["id"] for alert in poller.stream_new(timeout=0)] == [
            first_alert_id
        ]

        second = api.post_channel_line(
            f"[ {eve_chat_timestamp(1)} ] Scout B > Oijanen +1 reds",
            channel="Alliance Intel",
        )
        second_alert_id = second["alert"]["id"]

        assert [alert["id"] for alert in poller.stream_new(timeout=0)] == [
            second_alert_id
        ]
    finally:
        server.stop()


def test_intel_api_client_ignores_bootstrap_sse_and_yields_alert():
    api = IntelApiClient("http://example.invalid")
    body = (
        "id: bootstrap-1\n"
        "event: bootstrap\n"
        'data: {"schema_version": "intel_bootstrap.v1"}\n\n'
        ": keepalive\n\n"
        "id: evt-1\n"
        "event: alert\n"
        'data: {"id": "evt-1", "system_name": "S-KSWL", "names": ["Pilot"]}\n\n'
    )

    assert api._parse_alert_events(body) == [
        {"id": "evt-1", "system_name": "S-KSWL", "names": ["Pilot"]},
    ]


def test_alert_client_state_persists_recent_seen_ids(tmp_path):
    state_path = tmp_path / "alert_state.json"
    state = AlertClientState(state_path, max_seen_ids=2)

    assert state.load_seen_ids() == []
    assert state.loaded is False
    assert state.record_alert({"id": "evt-1"}) is True
    assert state.record_alert({"id": "evt-2"}) is True
    assert state.record_alert({"id": "evt-2"}) is False
    assert state.record_alert({"id": "evt-3"}) is True
    assert state.record_alert({"names": ["missing"]}) is False

    reloaded = AlertClientState(state_path, max_seen_ids=2)
    assert reloaded.load_seen_ids() == ["evt-2", "evt-3"]
    assert reloaded.loaded is True
    assert reloaded.has_seen("evt-2") is True


def test_alert_client_state_corruption_falls_back_to_empty(tmp_path):
    state_path = tmp_path / "alert_state.json"
    state_path.write_text("{bad json", encoding="utf-8")

    state = AlertClientState(state_path)

    assert state.load_seen_ids() == []
    assert state.loaded is True


def test_alert_client_state_persists_explicit_map_account_selection(tmp_path):
    state_path = tmp_path / "alert_state.json"
    state = AlertClientState(state_path)

    assert state.load_seen_ids() == []
    assert state.map_selected_account_keys() is None

    state.save_map_selected_account_keys(["alice", "bob", "alice", " "])
    assert state.record_alert({"id": "evt-1"}) is True

    reloaded = AlertClientState(state_path)
    assert reloaded.load_seen_ids() == ["evt-1"]
    assert reloaded.map_selected_account_keys() == ["alice", "bob"]


def test_alert_event_consumer_deduplicates_before_ui(tmp_path):
    state = AlertClientState(tmp_path / "alert_state.json")
    state.load_seen_ids()
    consumer = AlertEventConsumer(state)

    assert consumer.accept({"id": "evt-1", "system_name": "S-KSWL"}) is True
    assert consumer.accept({"id": "evt-1", "system_name": "S-KSWL"}) is False
    assert consumer.accept({"system_name": "S-KSWL"}) is False


def test_alert_client_summarizes_location_and_enemy_count():
    assert summarize_alert(
        {
            "id": "evt-1",
            "system_name": "S-KSWL",
            "names": ["Pilot A", "Pilot B"],
            "created_at": "2026-07-10T00:00:00Z",
        }
    ) == {
        "id": "evt-1",
        "system_name": "S-KSWL",
        "hostile_count": 2,
        "created_at": "2026-07-10T00:00:00Z",
        "source_observation_id": "",
        "active_intel_id": "",
        "active": True,
    }
    assert alert_hostile_count({"metadata": {"hostile_count": 9}}) == 9


def test_alert_client_aggregates_overlay_rows_by_system():
    rows = aggregate_alert_summaries(
        [
            {"system_name": "S-KSWL", "hostile_count": 2, "created_at": "1"},
            {"system_name": "8-4GQM", "hostile_count": 1, "created_at": "2"},
            {"system_name": "S-KSWL", "hostile_count": 3, "created_at": "3"},
        ]
    )

    assert rows[0]["system_name"] == "S-KSWL"
    assert rows[0]["hostile_count"] == 3
    assert rows[0]["created_at"] == "1"
    assert rows[1]["system_name"] == "8-4GQM"


def test_alert_client_syncs_counts_and_drops_unmonitored_safe_systems():
    rows = sync_alert_summaries_from_bootstrap(
        [
            {"system_name": "S-KSWL", "hostile_count": 9, "created_at": "1"},
            {"system_name": "OLD", "hostile_count": 4, "created_at": "2"},
        ],
        {
            "map": {
                "systems": [
                    {"name": "8-4GQM", "hostile_count": 2},
                    {"name": "OLD", "hostile_count": 0},
                    {"name": "S-KSWL", "hostile_count": 3},
                ]
            },
            "active_intel": [
                {
                    "system_name": "S-KSWL",
                    "first_seen_at": "2026-07-22T10:00:00Z",
                    "active": True,
                },
                {
                    "system_name": "8-4GQM",
                    "first_seen_at": "2026-07-22T10:05:00Z",
                    "active": True,
                },
            ],
        },
        now=100.0,
    )

    assert [
        (item["system_name"], item["hostile_count"], item["active"])
        for item in rows
    ] == [
        ("S-KSWL", 3, True),
        ("8-4GQM", 2, True),
    ]

    rows = sync_alert_summaries_from_bootstrap(
        rows,
        {
            "map": {
                "systems": [
                    {"name": "S-KSWL", "hostile_count": 1},
                    {"name": "8-4GQM", "hostile_count": 0},
                ]
            },
            "active_intel": [],
        },
        now=110.0,
    )

    assert [(item["system_name"], item["active"]) for item in rows] == [
        ("S-KSWL", True),
    ]
    assert len(prune_inactive_alert_summaries(rows, now=159.9)) == 1
    rows = prune_inactive_alert_summaries(rows, now=170.0)
    assert [item["system_name"] for item in rows] == ["S-KSWL"]


def test_alert_client_syncs_presence_only_hostile_system_from_map():
    rows = sync_alert_summaries_from_bootstrap(
        [],
        {
            "map": {"systems": [{"name": "S-KSWL", "hostile_count": 2}]},
            "active_intel": [
                {
                    "id": "presence:client-1:S-KSWL",
                    "system_name": "S-KSWL",
                    "active": True,
                    "metadata": {
                        "presence_only": True,
                        "hostile_icon_count": 2,
                    },
                }
            ],
            "alerts": [],
        },
    )

    assert rows == [
        {
            "system_name": "S-KSWL",
            "hostile_count": 2,
            "active_hostile_count": 2,
            "created_at": "",
            "active": True,
        }
    ]

    rows = sync_alert_summaries_from_bootstrap(
        [],
        {
            "map": {"systems": []},
            "alerts": [
                {"active_intel_id": "unmapped:1"},
                {"active_intel_id": "unmapped:2"},
            ],
            "active_intel": [
                {
                    "id": "unmapped:1",
                    "system_name": "UNMAPPED",
                    "first_seen_at": "2026-07-22T10:10:00Z",
                    "metadata": {"hostile_count": 2},
                    "active": True,
                },
                {
                    "id": "unmapped:2",
                    "system_name": "UNMAPPED",
                    "first_seen_at": "2026-07-22T10:11:00Z",
                    "metadata": {},
                    "active": True,
                },
            ],
        },
        now=200.0,
    )

    assert [(item["system_name"], item["hostile_count"]) for item in rows] == [
        ("UNMAPPED", 3)
    ]


def test_alert_client_merges_case_variant_monitoring_node_into_hostile_tile():
    rows = sync_alert_summaries_from_bootstrap(
        [
            {
                "system_name": "s-kswl",
                "hostile_count": 0,
                "active_hostile_count": 0,
                "active": False,
            }
        ],
        {
            "map": {
                "systems": [
                    {"name": "S-KSWL", "hostile_count": 3},
                ]
            },
            "active_intel": [],
            "clients": {
                "heartbeats": [
                    {
                        "client_type": "detector_client",
                        "online": True,
                        "details": {
                            "monitoring": True,
                            "system": "s-kswl",
                        },
                    }
                ]
            },
        },
    )

    assert rows == [
        {
            "system_name": "S-KSWL",
            "hostile_count": 3,
            "active_hostile_count": 3,
            "created_at": "",
            "active": True,
        }
    ]


def test_alert_summary_aggregation_merges_case_variant_system_names():
    rows = aggregate_alert_summaries(
        [
            {"system_name": "s-kswl", "hostile_count": 0, "active": False},
            {"system_name": "S-KSWL", "hostile_count": 2, "active": True},
        ]
    )

    assert rows == [
        {
            "system_name": "s-kswl",
            "hostile_count": 2,
            "active_hostile_count": 2,
            "created_at": "",
            "active": True,
        }
    ]


def test_alert_client_adds_green_tiles_for_online_monitoring_nodes():
    rows = sync_alert_summaries_from_bootstrap(
        [],
        {
            "map": {"systems": []},
            "active_intel": [],
            "clients": {
                "heartbeats": [
                    {
                        "client_type": "detector_client",
                        "online": True,
                        "details": {
                            "monitoring": True,
                            "system": "S-KSWL",
                            "targets": [
                                {
                                    "system_name": "S-KSWL",
                                    "monitoring": True,
                                }
                            ],
                        },
                    }
                ]
            },
        },
    )

    assert rows == [
        {
            "system_name": "S-KSWL",
            "hostile_count": 0,
            "active_hostile_count": 0,
            "created_at": "",
            "active": False,
        }
    ]


def test_alert_client_removes_green_tile_when_monitoring_node_stops():
    rows = sync_alert_summaries_from_bootstrap(
        [
            {
                "system_name": "S-KSWL",
                "hostile_count": 0,
                "active_hostile_count": 0,
                "created_at": "",
                "active": False,
            }
        ],
        {
            "map": {"systems": []},
            "active_intel": [],
            "clients": {
                "heartbeats": [
                    {
                        "client_type": "detector_client",
                        "online": True,
                        "details": {
                            "monitoring": False,
                            "system": "S-KSWL",
                        },
                    }
                ]
            },
        },
    )

    assert rows == []


def test_alert_client_marks_summaries_inactive_from_bootstrap():
    summaries = [
        {
            "id": "evt-active",
            "source_observation_id": "obs-active",
            "system_name": "S-KSWL",
            "hostile_count": 1,
            "created_at": "2026-07-10T00:00:00Z",
            "active": True,
        },
        {
            "id": "evt-left",
            "source_observation_id": "obs-left",
            "system_name": "5-O8B1",
            "hostile_count": 1,
            "created_at": "2026-07-10T00:01:00Z",
            "active": True,
        },
    ]
    active_keys = active_alert_keys_from_bootstrap(
        {"alerts": [{"id": "evt-active", "source_observation_id": "obs-active"}]}
    )

    updated = update_alert_summaries_active(summaries, active_keys)

    assert updated[0]["active"] is True
    assert updated[1]["active"] is False


def test_alert_client_formats_alert_time_as_local_clock():
    expected = datetime(2026, 7, 10, 3, 59, tzinfo=timezone.utc).astimezone()

    assert format_alert_time("2026-07-10T03:59:00+00:00") == expected.strftime("%H:%M")
    assert format_alert_time("") == ""
    assert format_alert_time("11:59") == "11:59"


def test_alert_overlay_hides_unresolved_system_rows(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    try:
        overlay.show_summaries(
            [
                {"system_name": "Unknown", "hostile_count": 1},
                {"system_name": "", "hostile_count": 2},
            ]
        )
        app.processEvents()

        assert overlay._map_alerts == []
    finally:
        overlay.close()


def test_alert_overlay_uses_one_toolbar_above_the_map(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea, QSpinBox

    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    changes = []
    overlay.map_options_changed.connect(lambda selected, hops: changes.append((selected, hops)))
    try:
        overlay.set_map_accounts([
            {"key": "alice", "label": "Alice", "system_name": "Tama", "local": True},
            {"key": "bob", "label": "Bob", "system_name": "Unknown", "local": True},
            {"key": "remote", "label": "Remote Scout", "system_name": "Jita", "local": False},
        ])
        overlay.resize(OVERLAY_MIN_WIDTH, 250)
        overlay.show()
        overlay.set_sound_stop_available(True)
        app.processEvents()

        account = overlay.findChild(QPushButton, "mapAccountButton")
        range_label = overlay.findChild(QLabel, "mapToolbarLabel")
        spin = overlay.findChild(QSpinBox, "mapHopsSpinBox")
        stop = overlay.findChild(QPushButton, "alertSoundStopButton")
        status = overlay.findChild(QLabel, "statusLabel")
        assert account.text() == "账号 2/2"
        assert overlay._account_actions[1].text() == "Bob · 定位中"
        assert range_label.text() == spin.accessibleName() == "预警范围"
        assert (spin.minimum(), spin.value(), spin.maximum()) == (0, 5, 10)
        assert not overlay.findChildren(QScrollArea)
        assert not overlay.findChildren(QPushButton, "overlayViewButton")
        assert not overlay.findChildren(QPushButton, "overlayClose")
        assert not overlay.findChildren(QPushButton, "overlayMinimize")
        assert not overlay.findChildren(QPushButton, "overlayZoom")
        assert overlay._map_widget.isVisible()
        title = overlay.findChild(QLabel, "overlayWindowTitle")
        assert title.text() == "预警星图"
        map_top = overlay._map_widget.mapTo(overlay, QPoint()).y()
        assert map_top < 38
        centers = []
        for widget in (account, range_label, spin, stop, status):
            assert widget.isVisible()
            centers.append(widget.mapTo(overlay, widget.rect().center()).y())
            bottom_right = widget.mapTo(overlay, widget.rect().bottomRight())
            assert bottom_right.y() < map_top
            assert bottom_right.x() < overlay.width()
        assert max(centers) - min(centers) <= 2
        overlay.resize(460, 250)
        app.processEvents()
        assert title.width() >= title.sizeHint().width()

        overlay._account_menu.popup(QPoint(100, 100))
        app.processEvents()
        bob = overlay._account_actions[1]
        QTest.mouseClick(
            overlay._account_menu,
            Qt.MouseButton.LeftButton,
            pos=overlay._account_menu.actionGeometry(bob).center(),
        )
        assert overlay._account_menu.isVisible()
        overlay._account_menu.hide()
        assert account.text() == "账号 1/2"
        assert changes[-1] == (["alice"], 5)

        spin.setFocus()
        QTest.keyClick(spin, Qt.Key.Key_Down)
        assert changes[-1] == (["alice"], 4)
        assert overlay.map_selection() == (["alice"], 4)
        size = overlay.size()
        overlay.show_summaries([{"system_name": "Tama", "hostile_count": 2}])
        app.processEvents()
        assert overlay._map_widget._alerts[0]["hostile_count"] == 2
        assert overlay.size() == size
    finally:
        overlay.close()


def test_alert_overlay_appearance_updates_map_and_is_saved(monkeypatch, tmp_path):
    from PyQt6.QtCore import QPoint, QSettings
    from PyQt6.QtGui import QColor
    from PyQt6.QtWidgets import QApplication

    from app.ui.overlay_theme import OVERLAY_PALETTES

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    settings_path = str(tmp_path / "alert.ini")
    monkeypatch.setattr(
        "app.alert_client.QSettings",
        lambda *_: QSettings(settings_path, QSettings.Format.IniFormat),
    )
    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    try:
        overlay.show()
        app.processEvents()
        light, dark = overlay.appearance_menu.actions()
        assert light.isChecked()
        overlay.set_status("连接异常", "warn")
        overlay._map_widget.customContextMenuRequested.emit(QPoint(16, 16))
        assert overlay.appearance_menu.isVisible()
        overlay.appearance_menu.hide()
        dark.trigger()
        app.processEvents()

        palette = OVERLAY_PALETTES["dark"]
        assert dark.isChecked() and not light.isChecked()
        assert overlay._status.text() == "连接异常"
        assert palette["status_warn"] in overlay._status_dot.styleSheet()
        image = overlay._map_widget.grab().toImage()
        assert image.pixelColor(12, 12) == QColor(palette["canvas"])
    finally:
        overlay.close()

    reopened = AlertOverlay()
    try:
        light, dark = reopened.appearance_menu.actions()
        assert dark.isChecked()
        light.trigger()
        assert light.isChecked() and not dark.isChecked()
        assert QSettings(settings_path, QSettings.Format.IniFormat).value("appearance") == "light"
    finally:
        reopened.close()


def test_alert_overlay_defaults_all_and_remembers_map_account_selection(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    accounts = [
        {
            "key": "alice",
            "label": "Alice",
            "system_name": "Tama",
            "local": True,
        },
        {
            "key": "bob",
            "label": "Bob",
            "system_name": "Kedama",
            "local": True,
        },
    ]
    try:
        overlay.set_map_accounts(accounts)
        assert overlay.map_selection() == (["alice", "bob"], 5)
        overlay._account_actions[0].setChecked(False)
        app.processEvents()

        assert overlay.map_selection() == (["bob"], 5)
        assert overlay.map_selection_memory() == ["bob"]

        overlay.set_map_accounts([accounts[1]])
        assert overlay.map_selection() == (["bob"], 5)
        overlay.set_map_accounts(accounts)
        assert overlay.map_selection() == (["bob"], 5)
    finally:
        overlay.close()


def test_local_star_map_only_labels_key_nodes_and_prefers_local_account():
    label, tooltip = LocalStarMapWidget._node_annotation(
        "Tama",
        [
            {
                "key": "remote",
                "label": "Remote Scout",
                "selected": True,
                "local": False,
            },
            {
                "key": "local",
                "label": "Alice",
                "selected": True,
                "local": True,
            },
            {
                "key": "other",
                "label": "Other Pilot",
                "selected": False,
                "local": False,
            },
        ],
        3,
    )

    assert label == "Alice"
    assert "星系：Tama" in tooltip
    assert "本地账号：Alice" in tooltip
    assert "监控节点：正常" in tooltip
    assert "节点数量：2" in tooltip
    assert "Remote Scout" not in tooltip
    assert "Other Pilot" not in tooltip
    assert "来敌：3 人" in tooltip
    assert LocalStarMapWidget._node_annotation("Kedama", [], 0) == ("", "")
    assert LocalStarMapWidget._node_annotation("Kedama", [], 2)[0] == "Kedama"

    monitor_label, monitor_tooltip = LocalStarMapWidget._node_annotation(
        "Kedama",
        [{"key": "remote", "label": "Remote Scout", "selected": False}],
        0,
    )
    assert monitor_label == "Kedama"
    assert "监控节点：正常" in monitor_tooltip
    assert "节点数量：1" in monitor_tooltip
    assert "Remote Scout" not in monitor_tooltip


def test_local_star_map_does_not_claim_stopped_local_monitor_is_online():
    label, tooltip = LocalStarMapWidget._node_annotation(
        "Tama",
        [
            {
                "key": "local",
                "label": "Alice",
                "selected": True,
                "local": True,
                "monitoring": False,
            }
        ],
        0,
    )

    assert label == "Alice"
    assert "本地账号：Alice" in tooltip
    assert "监控：在线" not in tooltip
    assert "监控节点：在线" not in tooltip


def test_local_star_map_centers_a_lone_pilot_and_keeps_close_neighbors_in_context(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    widget = LocalStarMapWidget()
    try:
        widget.resize(480, 220)
        home = {"name": "Home", "x": 810.0, "y": 550.0}
        next_gate = {"name": "Next", "x": 816.0, "y": 550.0}
        widget.set_accounts([
            {"key": "alice", "local": True, "system_name": "Home"},
            {"key": "bob", "local": True, "system_name": "Next"},
        ])
        widget.set_payload({"systems": [home], "links": []})
        widget.show()
        app.processEvents()
        widget.grab()
        assert widget._node_tooltips[0][0].center() == widget.rect().center()

        widget.set_payload({"systems": [home, next_gate], "links": [{"from": "Home", "to": "Next"}]})
        widget.grab()
        centers = [rect.center() for rect, _ in widget._node_tooltips]
        assert len(centers) == 2
        left, right = centers
        assert left.y() == right.y() == widget.rect().center().y()
        assert left.x() + right.x() == widget.rect().center().x() * 2
        assert 40 <= right.x() - left.x() <= widget.width() // 3
    finally:
        widget.close()


def test_local_star_map_visually_distinguishes_online_and_warning_nodes(monkeypatch):
    from PyQt6.QtCore import QPoint

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    widget = LocalStarMapWidget()
    try:
        widget.resize(420, 160)
        widget.set_payload(
            {
                "systems": [
                    {"name": "Online", "x": 0, "y": 0},
                    {"name": "Focused", "x": 1, "y": 0},
                    {"name": "Warning", "x": 2, "y": 0},
                    {"name": "Both", "x": 3, "y": 0},
                ],
                "links": [],
            }
        )
        widget.set_accounts(
            [
                {
                    "key": "alice",
                    "label": "Alice",
                    "system_name": "Online",
                    "selected": False,
                    "local": True,
                },
                {
                    "key": "carol",
                    "label": "Carol",
                    "system_name": "Focused",
                    "selected": True,
                    "local": True,
                },
                {
                    "key": "bob",
                    "label": "Bob",
                    "system_name": "Both",
                    "selected": True,
                    "local": True,
                },
                {
                    "key": "remote",
                    "label": "Remote Scout",
                    "system_name": "Both",
                    "selected": False,
                    "local": False,
                },
            ]
        )
        widget.set_alerts(
            [
                {"system_name": "Warning", "active": True, "active_hostile_count": 2},
                {"system_name": "Both", "active": True, "active_hostile_count": 1},
            ]
        )
        widget.show()
        app.processEvents()

        image = widget.grab().toImage()
        centers = {
            tooltip.splitlines()[0].removeprefix("星系："): rect.center() + QPoint(1, 1)
            for rect, tooltip in widget._node_tooltips
        }
        online_center = image.pixelColor(centers["Online"])
        focused_monitor_ring = image.pixelColor(centers["Focused"] + QPoint(7, 0))
        focused_marker = image.pixelColor(centers["Focused"])
        warning_center = image.pixelColor(centers["Warning"])
        warning_body = image.pixelColor(centers["Warning"] + QPoint(6, 0))
        both_center = image.pixelColor(centers["Both"])
        both_body = image.pixelColor(centers["Both"] + QPoint(6, 0))

        assert online_center.green() > online_center.red() * 1.5
        assert focused_monitor_ring.green() > focused_monitor_ring.red() * 1.5
        assert focused_marker.blue() > focused_marker.green() * 1.2
        assert focused_marker.blue() > focused_marker.red() * 1.2
        assert warning_center.red() > warning_center.green() * 1.5
        assert warning_body.red() > warning_body.green()
        assert both_center.red() > both_center.green() * 1.5
        assert both_body.red() > both_body.green()
        assert any(
            "本地账号：Bob" in tooltip
            and "监控节点：正常" in tooltip
            and "节点数量：1" in tooltip
            and "Remote Scout" not in tooltip
            and "来敌：1 人" in tooltip
            for _rect, tooltip in widget._node_tooltips
        )
        assert all(
            rect.width() == 24 and rect.height() == 24
            for rect, _tooltip in widget._node_tooltips
        )
    finally:
        widget.close()


def test_alert_overlay_resizes_from_bottom_right_corner(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    saved_geometries = []
    overlay.geometry_changed.connect(saved_geometries.append)

    def pointer_event(event_type, position, button, buttons):
        event = QMouseEvent(
            event_type,
            QPointF(overlay.mapFromGlobal(position)),
            QPointF(position),
            button,
            buttons,
            Qt.KeyboardModifier.NoModifier,
        )
        assert overlay.eventFilter(overlay, event)

    try:
        overlay.show()
        overlay.move(100, 100)
        app.processEvents()
        start_geometry = overlay.geometry()
        start_position = overlay.frameGeometry().bottomRight()
        end_position = start_position + QPoint(40, 30)
        toolbar_alignment = overlay._status.alignment()

        assert overlay._resize_edges_at(start_position) == RESIZE_RIGHT | RESIZE_BOTTOM
        pointer_event(
            QEvent.Type.MouseButtonPress, start_position,
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        )
        pointer_event(
            QEvent.Type.MouseMove, end_position,
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
        )
        app.processEvents()

        assert overlay.width() == start_geometry.width() + 40
        assert overlay.height() == start_geometry.height() + 30
        assert overlay._status.alignment() == toolbar_alignment
        assert saved_geometries == []

        pointer_event(
            QEvent.Type.MouseButtonRelease, end_position,
            Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
        )
        assert saved_geometries == [overlay.geometry_state()]
    finally:
        overlay.close()


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("width_delta", [48, -48])
def test_alert_overlay_resizes_from_visible_side_border(monkeypatch, side, width_delta):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    saved_geometries = []
    overlay.geometry_changed.connect(saved_geometries.append)
    try:
        overlay.setGeometry(140, 100, 500, 250)
        overlay.show()
        app.processEvents()
        initial = overlay.geometry()
        x = 10 if side == "left" else overlay.width() - 11
        start = QPoint(x, overlay.height() // 2)
        delta = QPoint(-width_delta if side == "left" else width_delta, 0)
        end = overlay.mapToGlobal(start) + delta
        window = overlay.windowHandle()

        QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(window, start + delta)
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=overlay.mapFromGlobal(end))
        app.processEvents()

        updated = overlay.geometry()
        assert updated.width() == initial.width() + width_delta
        assert (updated.top(), updated.height()) == (initial.top(), initial.height())
        if side == "left":
            assert updated.right() == initial.right()
        else:
            assert updated.left() == initial.left()
        assert saved_geometries == [overlay.geometry_state()]
    finally:
        overlay.close()


def test_alert_overlay_map_fits_at_minimum_size(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    try:
        overlay.resize(overlay.minimumSize())
        overlay.set_sound_stop_available(True)
        overlay.show()
        app.processEvents()

        assert overlay.size() == overlay.minimumSize()
        assert overlay._sound_stop_button.isVisible()
        star_map = overlay._map_widget
        assert star_map.height() > 0
        bottom_right = star_map.mapTo(overlay, star_map.rect().bottomRight())
        assert overlay.rect().contains(bottom_right)
    finally:
        overlay.close()


def test_alert_overlay_stays_on_a_left_hand_monitor(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QRect
    from PyQt6.QtWidgets import QApplication

    class FakeScreen:
        def availableGeometry(self):
            return QRect(-1920, 0, 1920, 1080)

    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    overlay._screen_for_anchor = lambda: FakeScreen()
    try:
        overlay.move_to_default_position()
        app.processEvents()

        assert -1920 <= overlay.x() < 0
        assert overlay.y() >= 0
    finally:
        overlay.close()


def test_alert_overlay_can_drag_from_header(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtWidgets import QApplication, QLabel

    class FakeMouseEvent:
        def __init__(self, event_type, global_x, global_y, button, buttons):
            self._type = event_type
            self._global_position = QPointF(global_x, global_y)
            self._button = button
            self._buttons = buttons
            self.accepted = False

        def type(self):
            return self._type

        def globalPosition(self):
            return self._global_position

        def button(self):
            return self._button

        def buttons(self):
            return self._buttons

        def accept(self):
            self.accepted = True

    app = QApplication.instance() or QApplication([])
    overlay = AlertOverlay()
    try:
        overlay.show_summaries(
            [
                {
                    "system_name": "S-KSWL",
                    "hostile_count": 1,
                    "created_at": "2026-07-10T00:00:00Z",
                }
            ]
        )
        overlay.move(100, 100)
        app.processEvents()
        label = overlay.findChild(QLabel, "mapToolbarLabel")

        press = FakeMouseEvent(
            QEvent.Type.MouseButtonPress,
            120,
            120,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
        )
        move = FakeMouseEvent(
            QEvent.Type.MouseMove,
            160,
            170,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
        )
        release = FakeMouseEvent(
            QEvent.Type.MouseButtonRelease,
            160,
            170,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
        )

        assert overlay.eventFilter(label, press) is True
        assert overlay.eventFilter(label, move) is True
        assert overlay.pos().x() == 140
        assert overlay.pos().y() == 150
        assert overlay.eventFilter(label, release) is True
        overlay.show_summaries(
            [
                {
                    "system_name": "S-KSWL",
                    "hostile_count": 2,
                    "created_at": "2026-07-10T00:01:00Z",
                }
            ]
        )
        assert overlay.pos().x() == 140
        assert overlay.pos().y() == 150
        assert press.accepted is True
        assert move.accepted is True
        assert release.accepted is True
    finally:
        overlay.close()


def test_alert_client_parse_args_requires_server():
    with pytest.raises(SystemExit):
        parse_args([])


def test_alert_client_parse_args_supports_sse_overlay_mode():
    args = parse_args(
        [
            "--server",
            "http://example.invalid",
            "--state",
            "alerts.json",
            "--timeout",
            "12",
            "--heartbeat-interval",
            "15",
            "--reconnect-max-delay",
            "20",
            "--hidden",
        ]
    )

    assert args.server == "http://example.invalid"
    assert args.state == "alerts.json"
    assert args.timeout == 12
    assert args.heartbeat_interval == 15
    assert args.reconnect_max_delay == 20
    assert args.hidden is True


def test_embedded_alert_controller_uses_host_notification_without_second_tray(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    notifications = []
    args = SimpleNamespace(
        server="http://example.invalid",
        state=str(tmp_path / "alerts.json"),
        timeout=1.0,
        heartbeat_interval=5.0,
        reconnect_max_delay=1.0,
    )
    app = QApplication.instance() or QApplication([])
    controller = AlertTrayController(
        app,
        args,
        tray_enabled=False,
        notification_callback=lambda title, message: notifications.append(
            (title, message)
        ),
    )
    try:
        controller._notify("EVE Sentry Alert", "S-KSWL 敌:2")

        assert controller._tray is None
        assert notifications == [("EVE Sentry Alert", "S-KSWL 敌:2")]
    finally:
        controller.overlay.close()


def test_alert_client_heartbeat_details_are_events_overlay_only():
    details = build_heartbeat_details(
        "connected",
        client_version="test-version",
        host="test-host",
        last_success_at="2026-07-10T00:00:00Z",
    )

    assert details["mode"] == "events"
    assert details["transport"] == "events"
    assert details["popup"] is True
    assert details["overlay"] is True
    assert details["details"] is False
    assert details["last_action"] == "connected"
    assert details["client_version"] == "test-version"
    assert details["host"] == "test-host"
    assert details["last_success_at"] == "2026-07-10T00:00:00Z"


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_intel_api_client_sends_api_key_for_json_and_identity_requests(monkeypatch):
    requests = []
    responses = iter(
        [
            {"user": {"user_id": "user-1"}},
            {"identity": {"verified": True, "permanent": True}},
            {"identity": {"accepted": True, "status": "queued", "pending": True}},
            {"clients": {"heartbeats": [], "summary": {}}},
        ]
    )

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(self.payload).encode("utf-8")

    def fake_urlopen(request, timeout):
        requests.append(request)
        return Response(next(responses))

    monkeypatch.setattr("app.intel_client.urlopen", fake_urlopen)
    client = IntelApiClient("https://sentry.test", api_key="eve_secret")

    assert client.validate_api_key()["user_id"] == "user-1"
    assert client.verify_eve_characters(["Alice"])["permanent"] is True
    assert client.ensure_eve_character_check(
        [101], client_id="detector:test"
    )["pending"] is True
    assert client.client_status()["heartbeats"] == []
    assert [request.get_header("Authorization") for request in requests] == [
        "Bearer eve_secret",
        "Bearer eve_secret",
        "Bearer eve_secret",
        "Bearer eve_secret",
    ]
    assert requests[0].full_url.endswith("/api/v1/auth/me")
    assert requests[2].full_url.endswith("/api/v1/client/identity-checks")
    identity_payload = json.loads(requests[2].data.decode("utf-8"))
    assert identity_payload["client_id"] == "detector:test"
    assert identity_payload["character_ids"] == [101]


def test_intel_api_client_allows_api_key_over_configured_http_server():
    client = IntelApiClient("http://sentry.test:8765", api_key="eve_secret")
    assert client.api_key == "eve_secret"


def test_intel_api_client_requires_an_explicit_server_url():
    with pytest.raises(TypeError):
        IntelApiClient()

    with pytest.raises(IntelApiError, match="服务端地址未配置"):
        IntelApiClient("")


def test_intel_api_client_omits_authorization_when_api_key_is_empty(monkeypatch):
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"user":{"user_id":"anonymous"}}'

    def fake_urlopen(request, timeout):
        requests.append(request)
        return Response()

    monkeypatch.setattr("app.intel_client.urlopen", fake_urlopen)
    client = IntelApiClient("https://sentry.test", api_key="")

    assert client.validate_api_key()["user_id"] == "anonymous"
    assert requests[0].get_header("Authorization") is None


def test_intel_api_client_rejects_invalid_api_key_before_building_header():
    client = IntelApiClient(
        "https://sentry.test",
        api_key="Vargur\tCargo Hold\nRepublic Fleet Phased Plasma",
    )

    with pytest.raises(IntelApiError) as exc_info:
        client.validate_api_key()

    assert str(exc_info.value) == "设备密钥格式无效，请重新复制完整密钥"
    assert "Vargur" not in str(exc_info.value)
