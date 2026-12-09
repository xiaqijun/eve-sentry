import http.client
import hashlib
import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

import pytest

from app.core.active_intel import ActiveIntelItem
from app.core.models import Evidence, ThreatEvent
from app.esi.cache import EsiCache
from app.esi.resolver import EsiResolver
from app.esi.contact_models import ContactStanding
from app.intel.classification import CLASSIFICATION_VERSION
from app.intel.config import IntelConfigStore
from app.intel.enrichment import ThreatEnricher
from app.intel.scoring import ScoringEngine, Watchlist
from app.server.api_client import IntelApiClient
from app.server.auth import SESSION_COOKIE_NAME, AuthService
from app.server.auth_http import build_admin_clients_payload
from app.server.auth_store import AuthRepository
from app.server.client_status import monitored_system_names
from app.server.event_cache import ActiveEventSnapshot
from app.server.http_server import (
    IntelHTTPServer,
    IntelRequestHandler,
    _active_hostile_counts,
    _event_stream_generation,
    _monitoring_node_changes,
    _monitoring_nodes_version,
    _monitoring_target_state,
)
from app.server.intel_store import IntelStore, StarSystem
from app.server.map_config import MapConfigStore
from app.server.bot_integrations import BotIntegrations
from app.server.qq_bot_plugin import QQBotPlugin
from app.server.qq_bot_runtime import QQBotRuntimeConfig
from app.server.seat_token_vault import EncryptedSettingVault
from tests.auth_test_store import AuthTestStore


def _create_seat_http_key(
    auth: AuthService,
    user_id: str,
    permissions: tuple[str, ...] = ("monitor", "alert"),
    account_id: str | None = None,
) -> dict[str, str]:
    """Create the test-only representation of a Seat-issued client key."""
    key_id = f"seat-{uuid.uuid4().hex}"
    account_id = account_id or f"account-{uuid.uuid4().hex}"
    secret = f"eve_seat_{uuid.uuid4().hex}"
    created_at = "2026-09-29T00:00:00+00:00"
    auth.repository.create_seat_integration_key(
        {
            "key_id": key_id,
            "account_id": account_id,
            "name": "Seat test key",
            "key_prefix": secret[:12],
            "key_hash": hashlib.sha256(secret.encode()).hexdigest(),
            "permissions_json": json.dumps(list(permissions)),
            "protocol_version": 1,
            "status": "active",
            "created_at": created_at,
            "revoked_at": "",
            "revoked_reason": "",
        },
        f"operation-{key_id}",
        f"request-{key_id}",
        auth._audit_record("seat-integration", key_id, "seat_key.created", {}),
    )
    # ``user_id`` stays in the helper signature for call-site compatibility;
    # Seat principals are intentionally independent from local users.
    _ = user_id
    return {"secret": secret, "key_id": key_id, "account_id": account_id}


def _record_ocr_snapshot(store: IntelStore, payload: dict):
    """Record Presence before OCR for HTTP integration setup."""
    try:
        hostile_count = max(0, int(payload.get("hostile_icon_count") or 0))
    except (TypeError, ValueError):
        hostile_count = 0
    if "hostile_icon_count" not in payload:
        hostile_count = max(1, len(payload.get("names") or []))
    store.record_hostile_presence(
        {
            "client_id": payload.get("client_id"),
            "source_instance": payload.get("source_instance"),
            "system_name": payload.get("system_name") or payload.get("system"),
            "system_id": payload.get("system_id"),
            "hostile_icon_count": hostile_count,
            "seen_at": payload.get("seen_at"),
        }
    )
    return store.record_ocr_snapshot(payload)


def _post_hostile_presence(
    server_url: str,
    *,
    client_id: str,
    source_instance: str,
    system_name: str,
    hostile_count: int,
    seen_at: str,
):
    return request_json(
        f"{server_url}/api/v1/hostile-presence",
        method="POST",
        payload={
            "client_id": client_id,
            "source_instance": source_instance,
            "system_name": system_name,
            "hostile_icon_count": hostile_count,
            "seen_at": seen_at,
        },
    )


class AuthTestResolver:
    def resolve_names(self, names):
        return [
            SimpleNamespace(name=name, category="character", entity_id=101)
            for name in names
            if name == "Alice"
        ]

    def character_profile(self, character_id):
        return {
            "character_id": int(character_id),
            "name": "Alice",
            "corporation_id": 9001,
            "corporation_name": "Blue Corp",
        }

    def corporation_profile(self, corporation_id):
        return {"corporation_id": int(corporation_id), "name": "Blue Corp"}


class HostileTestResolver:
    def __init__(self, names):
        self._ids_by_name = {
            str(name): 1000 + index for index, name in enumerate(names, start=1)
        }
        self._names_by_id = {
            character_id: name for name, character_id in self._ids_by_name.items()
        }

    def enrich_observation(self, observation):
        name = observation.names[0]
        character_id = self._ids_by_name.get(name)
        observation.character_ids = [character_id] if character_id else []
        observation.metadata["esi_resolution"] = {
            "attempted": True,
            "resolved_character_names": [name] if character_id else [],
        }
        return observation

    def character_profile(self, character_id):
        return {
            "character_id": int(character_id),
            "name": self._names_by_id[int(character_id)],
            "contact_standing": -5.0,
        }


def test_active_hostile_counts_merge_case_variant_system_names():
    counts = _active_hostile_counts(
        [
            {
                "system_name": "S-KSWL",
                "detector_client_id": "detector:a",
                "hostile_count": 2,
            },
            {
                "system_name": "s-kswl",
                "detector_client_id": "detector:b",
                "hostile_count": 3,
            },
        ]
    )

    assert counts == {"S-KSWL": 3}


def test_monitoring_node_changes_describe_online_offline_and_move():
    previous = [
        {
            "client_id": "window:alpha",
            "character_name": "Pilot Alpha",
            "source_instance": "EVE - Pilot Alpha",
            "system_name": "Jita",
        },
        {
            "client_id": "window:gone",
            "character_name": "Pilot Gone",
            "source_instance": "EVE - Pilot Gone",
            "system_name": "Amarr",
        },
    ]
    current = [
        {
            "client_id": "window:alpha",
            "character_name": "Pilot Alpha",
            "source_instance": "EVE - Pilot Alpha",
            "system_name": "Tama",
        },
        {
            "client_id": "window:new",
            "character_name": "Pilot New",
            "source_instance": "EVE - Pilot New",
            "system_name": "Dodixie",
        },
    ]

    changes = _monitoring_node_changes(previous, current)
    by_change = {item["change"]: item for item in changes}

    assert by_change["online"]["character_name"] == "Pilot New"
    assert by_change["removed"]["character_name"] == "Pilot Gone"
    assert by_change["moved"]["from_system"] == "Jita"
    assert by_change["moved"]["to_system"] == "Tama"
    assert _monitoring_node_changes(current, current) == []


def test_monitoring_nodes_version_ignores_order():
    previous = [
        {
            "client_id": "window:alpha",
            "system_name": "HB-FSO",
            "health_status": "online",
        },
        {
            "client_id": "window:beta",
            "system_name": "S-KSWL",
            "health_status": "online",
        },
    ]
    current = [
        {
            "client_id": "window:beta",
            "system_name": "S-KSWL",
            "health_status": "online",
        },
        {
            "client_id": "window:alpha",
            "system_name": "HB-FSO",
            "health_status": "online",
        },
    ]

    assert _monitoring_nodes_version(current) == _monitoring_nodes_version(previous)


def test_monitoring_node_state_ignores_hostile_presence_updates():
    previous = [
        {
            "client_id": "window:alpha",
            "system_name": "HB-FSO",
            "health_status": "online",
            "hostile_count": 0,
            "presence_version": 1,
            "presence_state_id": "HB-FSO:0",
            "captured_at": "2026-09-09T03:00:00+00:00",
        }
    ]
    current = [
        {
            "client_id": "window:alpha",
            "system_name": "HB-FSO",
            "health_status": "online",
            "hostile_count": 3,
            "presence_version": 2,
            "presence_state_id": "HB-FSO:3",
            "captured_at": "2026-09-09T03:00:01+00:00",
        }
    ]

    assert _monitoring_node_changes(previous, current) == []
    assert _monitoring_nodes_version(previous) == _monitoring_nodes_version(current)


def test_monitoring_target_state_falls_back_to_heartbeat_system():
    state = _monitoring_target_state(
        {
            "heartbeats": [
                {
                    "client_id": "detector-client:test",
                    "client_type": "detector_client",
                    "online": True,
                    "details": {
                        "monitoring": True,
                        "system": "S-KSWL",
                        "targets": [
                            {
                                "client_id": "window:test",
                                "monitoring": True,
                                "system_name": "Unknown",
                            }
                        ],
                    },
                }
            ]
        }
    )

    assert len(state) == 1
    assert state[0]["system_name"] == "S-KSWL"


def test_monitoring_target_state_keeps_capture_offline_window():
    state = _monitoring_target_state(
        {
            "heartbeats": [
                {
                    "client_id": "detector-client:test",
                    "client_type": "detector_client",
                    "online": True,
                    "details": {
                        "monitoring": True,
                        "targets": [
                            {
                                "client_id": "window:test",
                                "monitoring": True,
                                "capture_online": False,
                                "system_name": "S-KSWL",
                            }
                        ],
                    },
                }
            ]
        }
    )

    assert len(state) == 1
    assert state[0]["system_name"] == "S-KSWL"
    assert state[0]["health_status"] == "offline"


def test_monitoring_targets_ignore_parent_heartbeat_delivery_jitter(tmp_path):
    store = IntelStore(tmp_path / "intel.json", systems={}, links=[])
    heartbeat = {
        "client_id": "detector-client:test",
        "client_type": "detector_client",
        "heartbeat_interval_seconds": 10,
        "seen_at": "2026-09-08T13:00:00+00:00",
        "details": {
            "monitoring": True,
            "targets": [
                {
                    "client_id": "window:one",
                    "monitoring": True,
                    "capture_online": True,
                    "system_name": "HB-FSO",
                },
                {
                    "client_id": "window:two",
                    "monitoring": True,
                    "capture_online": True,
                    "system_name": "S-KSWL",
                },
            ],
        },
    }

    store._heartbeat_age_seconds = lambda _seen_at: 14.99
    jitter_state = _monitoring_target_state(
        {"heartbeats": [store._heartbeat_view(heartbeat)]}
    )
    store._heartbeat_age_seconds = lambda _seen_at: 15.01
    stale_state = _monitoring_target_state(
        {"heartbeats": [store._heartbeat_view(heartbeat)]}
    )
    store._heartbeat_age_seconds = lambda _seen_at: 0.0
    recovered_state = _monitoring_target_state(
        {"heartbeats": [store._heartbeat_view(heartbeat)]}
    )

    assert [node["health_status"] for node in jitter_state] == ["online", "online"]
    assert [node["health_status"] for node in stale_state] == [
        "degraded",
        "degraded",
    ]
    assert [node["health_status"] for node in recovered_state] == [
        "online",
        "online",
    ]


def test_monitoring_target_state_omits_unknown_location():
    state = _monitoring_target_state(
        {
            "heartbeats": [
                {
                    "client_id": "detector-client:test",
                    "client_type": "detector_client",
                    "online": True,
                    "details": {
                        "monitoring": True,
                        "system_name": "Unknown",
                        "targets": [
                            {
                                "client_id": "window:test",
                                "monitoring": True,
                                "system_name": "Unknown",
                            }
                        ],
                    },
                }
            ]
        }
    )

    assert state == []


def test_monitoring_target_state_omits_localized_unknown_location():
    state = _monitoring_target_state(
        {
            "heartbeats": [
                {
                    "client_id": "detector-client:test",
                    "client_type": "detector_client",
                    "online": True,
                    "details": {
                        "monitoring": True,
                        "system_name": "\u672a\u77e5\u661f\u7cfb",
                        "targets": [
                            {
                                "client_id": "window:test",
                                "monitoring": True,
                                "system_name": "\u672a\u77e5\u661f\u7cfb",
                            }
                        ],
                    },
                }
            ]
        }
    )

    assert state == []


def test_admin_clients_lists_only_the_latest_heartbeat_for_an_id():
    newer = {
        "client_id": "detector-client:stable",
        "client_type": "detector_client",
        "user_id": "user-1",
        "api_key_id": "current-key",
        "seen_at": "2026-08-09T10:01:00+00:00",
        "online": True,
        "status": "running",
        "details": {"host": "renamed-pc"},
    }
    older = {
        **newer,
        "api_key_id": "old-key",
        "seen_at": "2026-08-09T10:00:00+00:00",
        "online": False,
        "status": "stopped",
        "details": {"host": "scout-pc"},
    }
    alert = {
        **newer,
        "client_id": "alert-client:stable",
        "client_type": "alert_client",
    }
    payload = build_admin_clients_payload(
        {"heartbeats": [older, newer, alert], "summary": {"count": 3}},
        [{"user_id": "user-1", "keys": [{"key_id": "current-key"}, {"key_id": "old-key"}]}],
    )

    clients = payload["clients"]
    assert clients["count"] == clients["summary"]["count"] == 2
    assert clients["summary"]["online_count"] == 2
    assert clients["summary"]["stale_count"] == 0
    assert clients["summary"]["by_type"] == {"detector_client": 1, "alert_client": 1}
    assert clients["summary"]["by_status"] == {"running": 2}
    assert clients["summary"]["hidden_duplicate_count"] == 1
    assert [item["client_id"] for item in clients["heartbeats"]] == [
        "detector-client:stable",
        "alert-client:stable",
    ]
    assert clients["heartbeats"][0]["details"]["host"] == "renamed-pc"
    assert [usage["client_count"] for usage in payload["keys"]] == [2, 0]


def test_admin_clients_matches_local_alias_but_keeps_distinct_installations():
    from hashlib import sha256

    raw = "detector-client:447a7341ed5940d7a433fbbcea74664b"
    owner_scope = sha256(b"user-1").hexdigest()
    other_scope = sha256(b"user-2").hexdigest()
    scoped = f"local:{owner_scope}:{raw}"
    other_user = f"local:{other_scope}:{raw}"
    other_install = "detector-client:b0271eaf35854a6fa635b16b8a830682"
    legacy = {
        "client_id": raw,
        "client_type": "detector_client",
        "user_id": "user-1",
        "seen_at": "2026-08-09T10:00:00+00:00",
        "online": False,
        "details": {"host": "scout-pc"},
    }
    payload = build_admin_clients_payload(
        {"heartbeats": [
            {**legacy, "client_id": other_install},
            legacy,
            {**legacy, "client_id": scoped, "online": True, "seen_at": "2026-08-09T10:01:00+00:00"},
            {**legacy, "client_id": other_user, "user_id": "user-2"},
        ]},
        [],
    )

    clients = payload["clients"]
    assert {item["client_id"] for item in clients["heartbeats"]} == {
        scoped,
        other_user,
        other_install,
    }
    assert clients["count"] == 3
    assert clients["summary"]["hidden_duplicate_count"] == 1


def test_active_hostile_counts_include_latest_presence_without_double_counting():
    counts = _active_hostile_counts(
        [
            {
                "system_name": "S-KSWL",
                "detector_client_id": "detector:a",
                "hostile_count": 2,
                "hostile_icon_seen_at": "2026-08-08T10:00:00+00:00",
            }
        ],
        [
            {
                "active": True,
                "source": "eve-sentry-detector",
                "source_instance": "EVE - Pilot",
                "system_name": "S-KSWL",
                "last_seen_at": "2026-08-08T10:00:01+00:00",
                "metadata": {
                    "client_id": "detector:a",
                    "hostile_icon_count": 1,
                    "hostile_icon_seen_at": "2026-08-08T10:00:01+00:00",
                },
            }
        ],
    )

    assert counts == {"S-KSWL": 1}


def test_active_hostile_counts_use_only_the_primary_detector_source():
    active = [
        {
            "active": True,
            "source": "eve-sentry-detector",
            "source_instance": "primary",
            "system_name": "S-KSWL",
            "first_seen_at": "2026-10-11T00:00:00+00:00",
            "metadata": {
                "client_id": "primary",
                "presence_only": True,
                "hostile_icon_count": 1,
                "source_join_order": 1,
            },
        },
        {
            "active": True,
            "source": "eve-sentry-detector",
            "source_instance": "standby",
            "system_name": "S-KSWL",
            "first_seen_at": "2026-10-11T00:00:01+00:00",
            "metadata": {
                "client_id": "standby",
                "presence_only": True,
                "hostile_icon_count": 9,
                "source_join_order": 2,
            },
        },
    ]

    assert _active_hostile_counts([], active) == {"S-KSWL": 1}


def test_integration_hostile_systems_returns_only_active_hostile_systems(tmp_path):
    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    _record_ocr_snapshot(store,
        {
            "client_id": "detector-client:one",
            "source_instance": "EVE - Pilot One",
            "system_name": "S-KSWL",
            "names": ["Enemy One"],
            "hostile_icon_count": 1,
        }
    )
    _record_ocr_snapshot(store,
        {
            "client_id": "detector-client:two",
            "source_instance": "EVE - Pilot Two",
            "system_name": "Tama",
            "names": ["Enemy Two"],
            "hostile_icon_count": 3,
        }
    )
    _record_ocr_snapshot(store,
        {
            "client_id": "detector-client:three",
            "source_instance": "EVE - Pilot Three",
            "system_name": "Jita",
            "names": ["Friendly Pilot"],
            "hostile_icon_count": 0,
        }
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, payload = request_json(
            f"{server.url}/api/v1/integrations/hostile-systems"
        )

        assert status == 200
        assert payload["schema_version"] == "hostile_systems.v1"
        assert payload["count"] == 2
        assert payload["systems"] == ["S-KSWL", "Tama"]
        assert payload["generated_at"]
    finally:
        server.stop()


def request_json(url, method="GET", payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method=method)
    with urlopen(request, timeout=3) as response:
        body = response.read().decode("utf-8")
        return response.status, json.loads(body) if body else {}


def request_text(url, headers=None, timeout=3):
    request_headers = {"Accept": "text/event-stream"}
    request_headers.update(headers or {})
    request = Request(url, headers=request_headers)
    with urlopen(request, timeout=timeout) as response:
        return response.status, response.headers, response.read().decode("utf-8")


def sse_events(body):
    events = []
    for chunk in body.split("\n\n"):
        event = {}
        for line in chunk.splitlines():
            if line.startswith("event:"):
                event["event"] = line[len("event:"):].strip()
            elif line.startswith("id:"):
                event["id"] = line[len("id:"):].strip()
            elif line.startswith("data:"):
                event["data"] = json.loads(line[len("data:"):].strip())
        # Per the EventSource algorithm, an id-only block updates the native
        # reconnect cursor but dispatches no application event.
        if "data" in event:
            events.append(event)
    return events


def authenticated_request(url, method="GET", payload=None, headers=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request_headers = dict(headers or {})
    if data is not None:
        request_headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=request_headers, method=method)
    try:
        response = urlopen(request, timeout=3)
    except HTTPError as exc:
        body = exc.read().decode("utf-8")
        return exc.code, exc.headers, json.loads(body) if body else {}
    with response:
        body = response.read().decode("utf-8")
        return response.status, response.headers, json.loads(body) if body else {}


@pytest.mark.parametrize("embedded", [False, True], ids=["http", "embedded"])
def test_ocr_query_round_trip_claims_command_and_collects_snapshot(tmp_path, embedded):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)
        api.post_heartbeat(
            client_id="detector-client:query",
            client_type="detector_client",
            status="running",
            details={
                "monitoring": True,
                "targets": [{"client_id": "detector-client:query:window-1", "monitoring": True}],
            },
        )
        api.post_ocr_snapshot(
            client_id="detector-client:query:window-1",
            source_instance="EVE - Query",
            system_name="S-KSWL",
            names=["Old Pilot"],
        )
        if embedded:
            status_view = server.build_embedded_status()
            assert status_view["clients"]["heartbeats"][0]["client_id"] == "detector-client:query"
            created = server.create_embedded_ocr_query({"name": "Alice"})
        else:
            status, created = request_json(
                f"{server.url}/api/v1/ocr/query",
                method="POST",
                payload={"name": "Alice"},
            )
            assert status == 202
        query_id = created["query_id"]

        heartbeat = api.post_heartbeat(
            client_id="detector-client:query",
            client_type="detector_client",
            status="running",
            details={"monitoring": True},
        )
        assert heartbeat["commands"][0]["query_id"] == query_id

        # Delivery must be retryable when the first heartbeat races worker
        # startup or the client drops the response before dispatching it.
        retry = api.post_heartbeat(
            client_id="detector-client:query",
            client_type="detector_client",
            status="running",
            details={"monitoring": True},
        )
        assert retry["commands"][0]["query_id"] == query_id

        api.post_ocr_snapshot(
            client_id="detector-client:query:window-1",
            source_instance="EVE - Query",
            system_name="S-KSWL",
            names=["Alice"],
            query_id=query_id,
        )
        if embedded:
            result = server.read_embedded_ocr_query(query_id)
        else:
            _, result = request_json(f"{server.url}/api/v1/ocr/query/{query_id}")
        assert result is not None
        assert result["status"] == "completed"
        assert result["results"][0]["names"] == ["Alice"]
        assert [
            item["name"] for item in result["results"][0]["recognized"]
        ] == ["Alice"]
    finally:
        server.stop()


def test_intel_and_ocr_http_routes_require_authentication_on_loopback(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        routes = (
            ("GET", "/api/v1/bootstrap", None),
            ("GET", "/api/v1/events", None),
            ("GET", "/api/v1/ocr/query/test-query", None),
            ("POST", "/api/v1/ocr/query", {"system_name": "Test System"}),
        )
        for method, path, payload in routes:
            status, _, result = authenticated_request(
                server.url + path, method=method, payload=payload,
            )
            assert status == 401
            assert result["code"] == "authentication_required"
    finally:
        server.stop()


def test_ocr_query_can_be_claimed_by_target_heartbeat_id(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)
        parent = "detector-client:query-child"
        target = f"{parent}:window-1"
        api.post_heartbeat(
            client_id=parent,
            client_type="detector_client",
            status="running",
            details={
                "monitoring": True,
                "targets": [{"client_id": target, "monitoring": True}],
            },
        )
        created = api._request("POST", "/api/v1/ocr/query", payload={})
        heartbeat = api.post_heartbeat(
            client_id=target,
            client_type="detector_client",
            status="running",
            details={"monitoring": True},
        )
        assert heartbeat["commands"][0]["target_client_id"] == target
        assert heartbeat["commands"][0]["query_id"] == created["query_id"]
    finally:
        server.stop()


def test_ocr_query_targets_each_monitored_window(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)
        parent = "detector-client:multi"
        targets = [
            {"client_id": f"{parent}:a", "monitoring": True, "system_name": "S-KSWL"},
            {"client_id": f"{parent}:b", "monitoring": True, "system_name": "R-YWID"},
        ]
        api.post_heartbeat(
            client_id=parent,
            client_type="detector_client",
            status="running",
            details={"monitoring": True, "targets": targets},
        )
        created = api._request("POST", "/api/v1/ocr/query", payload={})
        query_id = created["query_id"]
        heartbeat = api.post_heartbeat(
            client_id=parent,
            client_type="detector_client",
            status="running",
            details={"monitoring": True, "targets": targets},
        )
        commands = heartbeat["commands"]
        assert {item["target_client_id"] for item in commands} == {
            f"{parent}:a",
            f"{parent}:b",
        }
        for target, system, name in zip(("a", "b"), ("S-KSWL", "R-YWID"), ("Alice", "Bob")):
            api.post_ocr_snapshot(
                client_id=f"{parent}:{target}",
                source_instance=f"EVE - {target}",
                system_name=system,
                names=[name],
                query_id=query_id,
            )
        result = api._request("GET", f"/api/v1/ocr/query/{query_id}")
        assert result["status"] == "completed"
        assert {item["client_id"] for item in result["results"]} == {
            f"{parent}:a",
            f"{parent}:b",
        }
    finally:
        server.stop()


def test_ocr_query_can_target_one_monitored_system(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        api = IntelApiClient(server.url)
        parent = "detector-client:system-query"
        targets = [
            {"client_id": f"{parent}:a", "monitoring": True, "system_name": "S-KSWL"},
            {"client_id": f"{parent}:b", "monitoring": True, "system_name": "R-YWID"},
        ]
        api.post_heartbeat(
            client_id=parent,
            client_type="detector_client",
            status="running",
            details={"monitoring": True, "targets": targets},
        )

        created = api._request(
            "POST",
            "/api/v1/ocr/query",
            payload={"system_name": "s-kswl"},
        )

        assert created["requested_clients"] == [f"{parent}:a"]
        assert created["system_name"] == "s-kswl"
        heartbeat = api.post_heartbeat(
            client_id=parent,
            client_type="detector_client",
            status="running",
            details={"monitoring": True, "targets": targets},
        )
        assert [item["target_client_id"] for item in heartbeat["commands"]] == [
            f"{parent}:a"
        ]
        assert heartbeat["commands"][0]["system_name"] == "s-kswl"
    finally:
        server.stop()


def write_sde_fixture(root):
    bsd_dir = root / "bsd"
    bsd_dir.mkdir(parents=True)
    (bsd_dir / "mapRegions.yaml").write_text(
        """
- regionID: 10000033
  regionName: The Citadel
""".strip(),
        encoding="utf-8",
    )
    (bsd_dir / "mapConstellations.yaml").write_text(
        """
- constellationID: 20000345
  regionID: 10000033
""".strip(),
        encoding="utf-8",
    )
    (bsd_dir / "mapSolarSystems.yaml").write_text(
        """
- solarSystemID: 30002813
  solarSystemName: Tama
  constellationID: 20000345
  regionID: 10000033
  security: 0.3
  x: -10.0
  z: 50.0
- solarSystemID: 30002819
  solarSystemName: Kedama
  constellationID: 20000345
  regionID: 10000033
  security: 0.2
  x: 90.0
  z: -20.0
""".strip(),
        encoding="utf-8",
    )
    (bsd_dir / "mapSolarSystemJumps.yaml").write_text(
        """
- fromSolarSystemID: 30002813
  toSolarSystemID: 30002819
""".strip(),
        encoding="utf-8",
    )


def test_health_and_cors_preflight(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/health")
        assert status == 200
        assert payload["health"]["ok"] is True
        assert payload["health"]["schema_version"] == "health.v1"
        assert payload["health"]["storage"]["type"] == "IntelStore"
        assert payload["health"]["storage"]["writable"] is True
        assert "path" not in payload["health"]["storage"]
        assert payload["health"]["config"] == {"enabled": False}
        assert payload["health"]["esi"]["enabled"] is False
        assert payload["health"]["esi"]["authenticated"] is False
        assert payload["health"]["esi"]["config"] == {}
        assert payload["health"]["killboard"] == {"enabled": False}
        assert payload["health"]["events"]["alert_query_ok"] is True
        assert payload["health"]["events"]["sse"]["path"] == "/api/v1/events"
        assert payload["health"]["events"]["sse"]["legacy_path"] == "/api/events"

        request = Request(f"{server.url}/api/intel", method="OPTIONS")
        with urlopen(request, timeout=3) as response:
            assert response.status == 204
            assert response.headers["Access-Control-Allow-Origin"] == "*"
            assert "DELETE" in response.headers["Access-Control-Allow-Methods"]
    finally:
        server.stop()


def test_health_does_not_generate_alerts(tmp_path):
    class CountingStore(IntelStore):
        def __init__(self, filepath):
            super().__init__(filepath)
            self.list_alerts_calls = 0

        def list_alerts(self, *args, **kwargs):
            self.list_alerts_calls += 1
            return super().list_alerts(*args, **kwargs)

    store = CountingStore(tmp_path / "intel.json")
    store.add_observation(
        {
            "source": "intel_channel",
            "system_name": "Tama",
            "names": ["Alice"],
            "seen_at": "2026-06-29T12:00:00+00:00",
        }
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/health")

        assert status == 200
        assert payload["health"]["events"]["alert_query_ok"] is True
        assert payload["health"]["events"]["sse"]["enabled"] is True
        assert "latest_alert_id" not in payload["health"]["events"]
        assert store.list_alerts_calls == 0
    finally:
        server.stop()


def test_v1_active_alerts_do_not_scan_full_alert_history(tmp_path):
    class GuardedStore(IntelStore):
        def list_alerts(self, *args, **kwargs):
            raise AssertionError("active alerts must not scan full alert history")

    store = GuardedStore(tmp_path / "intel.json")
    for index in range(100):
        store.add_report("Tama", [f"Historical Pilot {index}"])
    active = store.add_observation(
        {
            "system_name": "Tama",
            "names": ["Active Pilot"],
            "source": "intel_channel",
        }
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/v1/alerts")

        assert status == 200
        assert payload["count"] == 1
        assert payload["alerts"][0]["source_observation_id"] == (
            active.observation_id
        )
    finally:
        server.stop()


def test_health_reports_config_and_json_storage(tmp_path):
    config_store = IntelConfigStore(tmp_path / "intel_config.json")
    store = IntelStore(
        tmp_path / "intel.json",
        scorer=config_store.build_scorer(),
        enricher=ThreatEnricher(),
    )
    store.add_observation(
        {
            "source": "manual",
            "source_instance": "health-test",
            "system_name": "Tama",
            "names": ["Known Hostile"],
            "raw_text": "Known Hostile in Tama",
        }
    )
    server = IntelHTTPServer(store, port=0, config_store=config_store)
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/health")
        assert status == 200
        health = payload["health"]
        assert health["storage"]["type"] == "IntelStore"
        assert health["storage"]["writable"] is True
        assert "path" not in health["storage"]
        assert health["config"]["enabled"] is True
        assert "path" not in health["config"]
        assert health["config"]["schema_version"] == "scoring_config.v1"
        assert health["config"]["scoring_version"] == CLASSIFICATION_VERSION
        assert health["config"]["evidence_rule_count"] > 0
        assert health["killboard"] == {"enabled": False}
        assert health["events"]["alert_query_ok"] is True
        assert health["events"]["sse"]["enabled"] is True
        assert "latest_alert_id" not in health["events"]
    finally:
        server.stop()


def test_health_reports_postgres_storage_without_secret(tmp_path):
    store = IntelStore(tmp_path / "intel.json")
    store._postgres_safe_dsn = "postgresql://***@db.internal:5432/eve_sentry"
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/health")
        assert status == 200
        storage = payload["health"]["storage"]
        assert storage["type"] == "IntelStore"
        assert storage["writable"] is True
        assert "path" not in storage
        assert "dsn" not in storage
        assert "db.internal" not in json.dumps(storage)
    finally:
        server.stop()


def test_public_health_reports_public_esi_only(tmp_path):
    server = IntelHTTPServer(
        IntelStore(tmp_path / "intel.json"),
        port=0,
        esi_config={
            "backend": "remote",
            "gateway_url": "http://gateway.test",
            "authenticated_esi_enabled": False,
        },
    )
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/health")

        assert status == 200
        esi = payload["health"]["esi"]
        assert esi["authenticated"] is False
        assert esi["refreshable"] is False
        assert esi["config"] == {}
    finally:
        server.stop()


def test_public_health_sanitizes_map_paths_and_error_details(tmp_path):
    class PrivateMapConfig:
        path = tmp_path / "private-map-config.json"

        def to_dict(self):
            return {
                "schema_version": "map_config.v1",
                "source": "sde",
                "layout_mode": "geographic",
                "sde_path": str(tmp_path / "private-sde"),
                "last_refreshed_at": "2026-07-30T10:00:00+00:00",
                "last_refresh_error": "credential leaked by upstream error",
            }

    server = IntelHTTPServer(
        IntelStore(tmp_path / "intel.json"),
        port=0,
        map_config_store=PrivateMapConfig(),
    )
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/health")

        assert status == 200
        map_health = payload["health"]["map"]
        assert map_health["refresh_error"] is True
        assert "path" not in map_health
        assert "sde_path" not in map_health
        assert "last_refresh_error" not in map_health
        serialized = json.dumps(map_health)
        assert "private-sde" not in serialized
        assert "credential leaked" not in serialized
    finally:
        server.stop()


def test_v1_bootstrap_and_map_routes_expose_workbench_payload(tmp_path):
    config_store = IntelConfigStore(tmp_path / "intel_config.json")
    config_store.update({"blacklist": ["Alice"]})
    server = IntelHTTPServer(
        IntelStore(
            tmp_path / "intel.json",
            systems={
                "Tama": StarSystem(name="Tama", system_id=30002813, x=10, y=20),
                "Kedama": StarSystem(name="Kedama", system_id=30002819, x=30, y=40),
            },
            links=[("Tama", "Kedama")],
            scorer=config_store.build_scorer(),
        ),
        port=0,
        config_store=config_store,
    )
    server.start()
    try:
        request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
                "raw_text": "Tama Alice",
                "seen_at": "2099-06-29T12:00:00+00:00",
            },
        )
        request_json(
            f"{server.url}/api/heartbeats",
            method="POST",
            payload={
                "client_id": "alert-client:test",
                "client_type": "alert_client",
                "label": "Alert Client",
                "heartbeat_interval_seconds": 5,
                "details": {"transport": "poll"},
            },
        )
        request_json(
            f"{server.url}/api/v1/clients/heartbeats",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "client_type": "detector_client",
                "status": "running",
                "details": {
                    "monitoring": True,
                    "targets": [
                        {
                            "client_id": "detector-client:test:window-1",
                            "system_name": "Tama",
                            "monitoring": True,
                            "hostile_icon_count": 2,
                        }
                    ],
                },
            },
        )

        status, payload = request_json(f"{server.url}/api/v1/bootstrap")
        assert status == 200
        bootstrap = payload["bootstrap"]
        assert bootstrap["schema_version"] == "intel_bootstrap.v1"
        assert bootstrap["map"]["summary"]["system_count"] == 2
        assert bootstrap["map"]["systems"][0]["name"] in {"Kedama", "Tama"}
        assert bootstrap["reports"][0]["system_name"] == "Tama"
        assert bootstrap["observations"][0]["system_name"] == "Tama"
        assert bootstrap["alerts"][0]["system_name"] == "Tama"
        assert bootstrap["alerts"][0]["classification"] == "red"
        assert bootstrap["clients"]["summary"]["count"] == 2
        assert bootstrap["monitoring_nodes"] == [
            {
                "heartbeat_client_id": "detector-client:test",
                "client_id": "detector-client:test:window-1",
                "character_name": "",
                "source_instance": "",
                "system_name": "Tama",
                "system_id": None,
                "health_status": "online",
                "hostile_count": 2,
                "presence_version": 0,
                "presence_state_id": "",
                "captured_at": "",
            }
        ]
        assert bootstrap["monitoring_nodes_version"]
        assert bootstrap["config"]["schema_version"] == "scoring_config.v1"
        assert bootstrap["esi"]["enabled"] is False
        assert bootstrap["esi"]["authenticated"] is False
        assert bootstrap["esi"]["config"] == {"authenticated_esi_enabled": False}

        status, map_payload = request_json(f"{server.url}/api/v1/map")
        assert status == 200
        assert map_payload["map"]["summary"]["system_count"] == 2
        assert map_payload["map"]["links"] == [{"from": "Tama", "to": "Kedama"}]

        status, local_payload = request_json(
            f"{server.url}/api/v1/map/neighborhood?systems=Tama&hops=0"
        )
        assert status == 200
        assert [item["name"] for item in local_payload["map"]["systems"]] == ["Tama"]
        assert local_payload["map"]["links"] == []

        status, local_payload = request_json(
            f"{server.url}/api/v1/map/neighborhood?system_ids=30002813&hops=1"
        )
        assert status == 200
        assert {item["name"] for item in local_payload["map"]["systems"]} == {
            "Tama",
            "Kedama",
        }
        assert local_payload["map"]["links"] == [{"from": "Tama", "to": "Kedama"}]
    finally:
        server.stop()


def test_map_neighborhood_includes_systems_up_to_ten_jumps(tmp_path):
    names = [f"System-{index}" for index in range(12)]
    store = IntelStore(
        tmp_path / "intel.json",
        systems={name: StarSystem(name=name, x=index, y=0) for index, name in enumerate(names)},
        links=list(zip(names, names[1:])),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        for query, expected_hops in (("", 3), ("&hops=10", 10), ("&hops=11", 10)):
            status, payload = request_json(
                f"{server.url}/api/v1/map/neighborhood?systems={names[0]}{query}"
            )
            assert status == 200
            assert payload["map"]["hops"] == expected_hops
            assert {item["name"] for item in payload["map"]["systems"]} == set(
                names[:expected_hops + 1]
            )
    finally:
        server.stop()


def test_map_snapshot_skips_unused_hostile_personnel_work():
    handler = IntelRequestHandler.__new__(IntelRequestHandler)
    captured = {}
    snapshot = {
        "generated_at": "2026-09-08T00:00:00+00:00",
        "systems": [],
        "links": [],
        "summary": {},
    }

    def runtime_snapshot(**kwargs):
        captured.update(kwargs)
        return snapshot

    handler._runtime_snapshot = runtime_snapshot
    handler._map_snapshot_from_snapshot = lambda payload: payload

    assert handler._map_snapshot_payload() == snapshot
    assert captured == {
        "include_reports": False,
        "include_alerts": False,
        "include_hostile_personnel": False,
    }


def test_v1_ocr_snapshot_endpoint_updates_active_intel(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        _post_hostile_presence(
            server.url,
            client_id="detector-client:test",
            source_instance="EVE - HaDemo6",
            system_name="S-KSWL",
            hostile_count=1,
            seen_at="2026-07-03T10:00:00+00:00",
        )
        status, result = request_json(
            f"{server.url}/api/v1/ocr/snapshot",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "source_instance": "EVE - HaDemo6",
                "system_name": "S-KSWL",
                "seen_at": "2026-07-03T10:00:00+00:00",
                "names": ["Alice"],
            },
        )
        status2, active = request_json(f"{server.url}/api/v1/active-intel")

        assert status == 201
        assert result["created"] == 1
        assert result["active_count"] == 2
        assert "active" not in result
        assert status2 == 200
        assert active["count"] == 2
        assert any(item["name"] == "Alice" for item in active["active_intel"])
    finally:
        server.stop()


@pytest.mark.parametrize(
    ("path", "upload_payload"),
    [
        (
            "/api/v1/ocr/snapshot",
            {
                "names": ["Alice"],
                "hostile_icon_count": 1,
            },
        ),
        (
            "/api/v1/hostile-presence",
            {"hostile_icon_count": 1},
        ),
    ],
)
def test_detector_upload_refreshes_parent_heartbeat(
    tmp_path,
    monkeypatch,
    path,
    upload_payload,
):
    store = IntelStore(tmp_path / "intel.json", systems={}, links=[])
    details = {
        "monitoring": True,
        "system_name": "J1-KJP",
        "targets": [
            {
                "client_id": "detector:window-a",
                "system_name": "S-KSWL",
                "monitoring": True,
            }
        ],
    }
    store.record_heartbeat(
        {
            "client_id": "detector:parent",
            "client_type": "detector_client",
            "status": "running",
            "seen_at": "2026-08-28T00:00:00+00:00",
            "heartbeat_interval_seconds": 15,
            "details": details,
        }
    )
    monkeypatch.setattr(
        "app.server.intel_store.utc_now_iso",
        lambda: "2026-08-28T00:00:30+00:00",
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        payload = {
            "client_id": "detector:window-a",
            "source_instance": "EVE - Pilot A",
            "system_name": "S-KSWL",
            "seen_at": "2026-08-28T00:00:05+00:00",
            **upload_payload,
        }

        status, _result = request_json(
            f"{server.url}{path}",
            method="POST",
            payload=payload,
        )

        assert status in {200, 201}
        heartbeat = store.management_heartbeat_snapshot()["heartbeats"][0]
        assert heartbeat["seen_at"] == "2026-08-28T00:00:30+00:00"
        assert heartbeat["status"] == "running"
        assert heartbeat["details"] == details
    finally:
        server.stop()


def test_v1_hostile_presence_updates_bootstrap_without_fabricating_alerts(tmp_path):
    server = IntelHTTPServer(
        IntelStore(tmp_path / "intel.json", systems={}, links=[]),
        port=0,
    )
    server.start()
    try:
        first_status, first = request_json(
            f"{server.url}/api/v1/hostile-presence",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "source_instance": "EVE - Pilot",
                "system_name": "S-KSWL",
                "system_id": 30004759,
                "hostile_icon_count": 2,
                "seen_at": "2026-08-07T10:00:00+00:00",
            },
        )
        second_status, second = request_json(
            f"{server.url}/api/v1/hostile-presence",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "source_instance": "EVE - Pilot",
                "system_name": "S-KSWL",
                "system_id": 30004759,
                "hostile_icon_count": 4,
                "seen_at": "2026-08-07T10:00:01+00:00",
            },
        )
        bootstrap_status, bootstrap_payload = request_json(
            f"{server.url}/api/v1/bootstrap"
        )
        alerts_status, alerts_payload = request_json(
            f"{server.url}/api/v1/alerts"
        )

        system = next(
            item
            for item in bootstrap_payload["bootstrap"]["map"]["systems"]
            if item["name"] == "S-KSWL"
        )
        active = bootstrap_payload["bootstrap"]["active_intel"]
        assert first_status == 201
        assert first["created"] == 1
        assert second_status == 200
        assert second["refreshed"] == 1
        assert bootstrap_status == 200
        assert system["hostile_count"] == 4
        assert len(active) == 1
        assert active[0]["target_type"] == "system"
        assert active[0]["metadata"]["presence_only"] is True
        assert alerts_status == 200
        assert alerts_payload["alerts"] == []

        events_status, _, events_body = request_text(
            f"{server.url}/api/v1/events?"
            f"{urlencode({'timeout': '0', 'bootstrap': '1'})}"
        )
        assert events_status == 200
        bootstrap_event = next(
            item["data"]
            for item in sse_events(events_body)
            if item.get("event") == "bootstrap"
        )
        event_system = next(
            item
            for item in bootstrap_event["map"]["systems"]
            if item["name"] == "S-KSWL"
        )
        assert event_system["hostile_count"] == 4
    finally:
        server.stop()


def test_v1_hostile_waves_returns_persisted_lifecycles(tmp_path):
    store = IntelStore(tmp_path / "intel.json")
    calls = []

    def list_hostile_waves(since="", limit=None):
        calls.append((since, limit))
        return [
            {
                "id": "wave-1",
                "system_name": "S-KSWL",
                "system_id": 30004759,
                "started_at": "2026-08-03T10:00:00+00:00",
                "last_seen_at": "2026-08-03T10:04:00+00:00",
                "cleared_at": "2026-08-03T10:05:00+00:00",
                "active": False,
            }
        ]

    store.list_hostile_waves = list_hostile_waves
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {"since": "2026-08-03T00:00:00+00:00", "limit": "25"}
        )
        status, payload = request_json(
            f"{server.url}/api/v1/hostile-waves?{query}"
        )

        assert status == 200
        assert payload["schema_version"] == "hostile_waves.v1"
        assert payload["count"] == 1
        assert payload["waves"][0]["id"] == "wave-1"
        assert calls == [("2026-08-03T00:00:00+00:00", 25)]
    finally:
        server.stop()


def test_v1_alert_history_isolated_from_realtime_alerts(tmp_path):
    class RoutedStore(IntelStore):
        def __init__(self, filepath):
            super().__init__(filepath)
            self.realtime_calls = []
            self.history_calls = []

        def list_alerts(self, *args, **kwargs):
            self.realtime_calls.append(kwargs)
            return [{"id": "realtime"}]

        def list_alert_history(self, *args, **kwargs):
            self.history_calls.append(kwargs)
            return [{"id": "historical"}]

    store = RoutedStore(tmp_path / "intel.json")
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {
                "since": "2026-08-03T00:00:00+00:00",
                "limit": "25",
                "min_score": "40",
                "min_level": "medium",
            }
        )
        history_status, history = request_json(
            f"{server.url}/api/v1/alert-history?{query}"
        )
        realtime_status, realtime = request_json(f"{server.url}/api/alerts")

        assert history_status == 200
        assert history["schema_version"] == "alert_history.v1"
        assert history["alerts"] == [{"id": "historical"}]
        assert history["count"] == 1
        assert realtime_status == 200
        assert realtime["alerts"] == [{"id": "realtime"}]
        assert len(store.history_calls) == 1
        assert store.history_calls[0]["since"] == "2026-08-03T00:00:00+00:00"
        assert store.history_calls[0]["limit"] == 25
        assert store.history_calls[0]["min_score"] == 40
        assert store.history_calls[0]["min_level"] == "medium"
        assert len(store.realtime_calls) == 1
    finally:
        server.stop()


def test_v1_alert_history_excludes_friendly_classification_records(tmp_path):
    class HistoryStore(IntelStore):
        def list_alert_history(self, *args, **kwargs):
            return [
                {
                    "id": "friendly",
                    "classification": "white",
                    "names": ["Friendly Pilot"],
                },
                {
                    "id": "friendly-evidence",
                    "evidence": [{"type": "friendly_standing"}],
                    "names": ["Blue Pilot"],
                },
                {
                    "id": "hostile",
                    "classification": "red",
                    "names": ["Hostile Pilot"],
                },
                {"id": "legacy"},
            ]

    store = HistoryStore(tmp_path / "intel.json")
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/v1/alert-history")

        assert status == 200
        assert [item["id"] for item in payload["alerts"]] == [
            "hostile",
            "legacy",
        ]
        assert payload["count"] == 2
    finally:
        server.stop()


def test_v1_alert_history_falls_back_with_bounded_limit(tmp_path):
    class FallbackStore(IntelStore):
        def __init__(self, filepath):
            super().__init__(filepath)
            self.calls = []

        def list_alerts(self, *args, **kwargs):
            self.calls.append(kwargs)
            return []

    store = FallbackStore(tmp_path / "intel.json")
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/v1/alert-history")

        assert status == 200
        assert payload["alerts"] == []
        assert store.calls[0]["limit"] == 100
        assert len(store.calls) == 1
    finally:
        server.stop()


def test_v1_alert_history_returns_bad_request_for_invalid_since(tmp_path):
    class ValidatingStore(IntelStore):
        def list_alert_history(self, *args, **kwargs):
            raise ValueError("since must be an ISO timestamp")

    server = IntelHTTPServer(ValidatingStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        try:
            request_json(f"{server.url}/api/v1/alert-history?since=invalid")
        except HTTPError as exc:
            assert exc.code == 400
            assert json.loads(exc.read())["error"] == (
                "since must be an ISO timestamp"
            )
        else:
            raise AssertionError("invalid since must return HTTP 400")

    finally:
        server.stop()


def test_legacy_event_stream_never_uses_alert_history(tmp_path):
    class GuardedStore(IntelStore):
        def list_alert_history(self, *args, **kwargs):
            pytest.fail("realtime SSE must not query historical alerts")

    store = GuardedStore(tmp_path / "intel.json")
    store.add_report("Tama", ["Pilot"])
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, _, body = request_text(
            f"{server.url}/api/events?{urlencode({'timeout': '0', 'limit': '5'})}"
        )

        assert status == 200
        assert any(event["event"] == "alert" for event in sse_events(body))
    finally:
        server.stop()


def test_remote_alert_count_uses_latest_detector_snapshot_total(tmp_path):
    names = ["Shisen Hanomaa", "AddisonW"]
    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        resolver=HostileTestResolver(names),
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()

    def post_snapshot(names, seen_at, hostile_icon_count):
        _post_hostile_presence(
            server.url,
            client_id="detector-client:test",
            source_instance="EVE - HaDemo6",
            system_name="S-KSWL",
            hostile_count=hostile_icon_count,
            seen_at=seen_at,
        )
        return request_json(
            f"{server.url}/api/v1/ocr/snapshot",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "source_instance": "EVE - HaDemo6",
                "system_name": "S-KSWL",
                "seen_at": seen_at,
                "names": names,
                "hostile_icon_count": hostile_icon_count,
            },
        )

    try:
        first_status, first = post_snapshot(
            ["Shisen Hanomaa"],
            "2026-07-24T09:09:16+00:00",
            1,
        )
        second_status, second = post_snapshot(
            ["Shisen Hanomaa", "AddisonW"],
            "2026-07-24T09:09:30+00:00",
            2,
        )

        assert first_status == 201
        assert first["created"] == 1
        assert second_status == 201
        assert second["created"] == 1
        assert second["refreshed"] == 1
        assert store.wait_for_esi_idle(timeout=1)

        status, payload = request_json(f"{server.url}/api/v1/bootstrap")
        assert status == 200
        bootstrap = payload["bootstrap"]
        system = next(
            item for item in bootstrap["map"]["systems"]
            if item["name"] == "S-KSWL"
        )
        assert system["hostile_count"] == 2
        assert {item["name"] for item in bootstrap["active_intel"] if item["name"]} == {
            "Shisen Hanomaa",
            "AddisonW",
        }
        assert len(bootstrap["alerts"]) == 2
        assert {item["hostile_count"] for item in bootstrap["alerts"]} == {2}
        assert {
            tuple(item["active_names"])
            for item in bootstrap["alerts"]
        } == {("AddisonW", "Shisen Hanomaa")}

        status, _, body = request_text(
            f"{server.url}/api/v1/events?"
            f"{urlencode({'timeout': '0', 'limit': '10', 'bootstrap': '1'})}"
        )
        assert status == 200
        events = sse_events(body)
        remote_bootstrap = next(
            item["data"] for item in events if item.get("event") == "bootstrap"
        )
        remote_system = next(
            item for item in remote_bootstrap["map"]["systems"]
            if item["name"] == "S-KSWL"
        )
        assert remote_system["hostile_count"] == 2
        assert remote_bootstrap["hostile_personnel"] == bootstrap["hostile_personnel"]
        assert bootstrap["hostile_personnel"] == [
            {
                "system_name": "S-KSWL",
                "system_id": None,
                "hostile_count": 2,
                "personnel": [
                    {
                        "name": "AddisonW",
                        "character_id": 1002,
                        "identity_status": "resolved",
                        "first_seen_at": "2026-07-24T09:09:30+00:00",
                    },
                    {
                        "name": "Shisen Hanomaa",
                        "character_id": 1001,
                        "identity_status": "resolved",
                        "first_seen_at": "2026-07-24T09:09:16+00:00",
                    },
                ],
            }
        ]
        assert {
            item["data"]["hostile_count"]
            for item in events
            if item.get("event") == "alert"
        } == {2}
    finally:
        server.stop()


def test_detector_alert_exposes_complete_active_roster_without_three_name_cap(tmp_path):
    names = ["Alpha", "Bravo", "Charlie", "Delta"]
    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        resolver=HostileTestResolver(names),
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()

    try:
        _post_hostile_presence(
            server.url,
            client_id="detector-client:four",
            source_instance="EVE - Four",
            system_name="S-KSWL",
            hostile_count=4,
            seen_at="2026-07-24T09:09:16+00:00",
        )
        status, _ = request_json(
            f"{server.url}/api/v1/ocr/snapshot",
            method="POST",
            payload={
                "client_id": "detector-client:four",
                "source_instance": "EVE - Four",
                "system_name": "S-KSWL",
                "seen_at": "2026-07-24T09:09:16+00:00",
                "names": names,
                "hostile_icon_count": 4,
            },
        )
        assert status == 201
        assert store.wait_for_esi_idle(timeout=1)

        status, payload = request_json(f"{server.url}/api/v1/alerts")
        assert status == 200
        assert payload["count"] == 4
        assert {tuple(item["active_names"]) for item in payload["alerts"]} == {
            ("Alpha", "Bravo", "Charlie", "Delta")
        }
        assert {item["hostile_count"] for item in payload["alerts"]} == {4}
    finally:
        server.stop()


def test_v1_alerts_do_not_fabricate_alerts_from_ocr_active_intel(tmp_path):
    server = IntelHTTPServer(
        IntelStore(
            tmp_path / "intel.json",
            systems={},
            links=[],
            scorer=ScoringEngine(cooldown_seconds=0),
        ),
        port=0,
    )
    server.start()
    try:
        _post_hostile_presence(
            server.url,
            client_id="detector-client:test",
            source_instance="EVE - HaDemo6",
            system_name="S-KSWL",
            hostile_count=1,
            seen_at="2026-07-08T08:00:00+00:00",
        )
        status, result = request_json(
            f"{server.url}/api/v1/ocr/snapshot",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "source_instance": "EVE - HaDemo6",
                "system_name": "S-KSWL",
                "seen_at": "2026-07-08T08:00:00+00:00",
                "names": ["Dictator 74"],
            },
        )
        status2, payload = request_json(f"{server.url}/api/v1/alerts")

        assert status == 201
        assert result["created"] == 1
        assert status2 == 200
        assert payload["alerts"] == []
    finally:
        server.stop()


def test_v1_bootstrap_includes_active_intel(tmp_path):
    store = IntelStore(tmp_path / "intel.json", systems={}, links=[])
    _record_ocr_snapshot(store,
        {
            "client_id": "detector-client:test",
            "source_instance": "EVE - HaDemo6",
            "system_name": "S-KSWL",
            "seen_at": "2026-07-03T10:00:00+00:00",
            "names": ["Alice"],
        }
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/v1/bootstrap")

        assert status == 200
        assert any(
            item["name"] == "Alice"
            for item in payload["bootstrap"]["active_intel"]
        )
    finally:
        server.stop()


def test_bootstrap_event_fingerprint_ignores_volatile_refresh_fields():
    handler = object.__new__(IntelRequestHandler)
    payload = {
        "schema_version": "intel_bootstrap.v1",
        "generated_at": "2026-07-23T01:00:00+00:00",
        "active_intel": [
            {
                "id": "ocr:alice",
                "name": "Alice",
                "last_seen_at": "2026-07-23T01:00:00+00:00",
                "metadata": {
                    "identity_checked_at": "2026-07-23T01:00:00+00:00",
                    "alliance_name": "Example Alliance",
                },
            }
        ],
        "clients": {
            "heartbeats": [
                {
                    "client_id": "detector-client:test",
                    "seen_at": "2026-07-23T01:00:00+00:00",
                    "age_seconds": 1.0,
                }
            ]
        },
    }
    refreshed = {
        **payload,
        "generated_at": "2026-07-23T01:00:05+00:00",
        "active_intel": [
            {
                **payload["active_intel"][0],
                "last_seen_at": "2026-07-23T01:00:05+00:00",
                "metadata": {
                    **payload["active_intel"][0]["metadata"],
                    "identity_checked_at": "2026-07-23T01:00:05+00:00",
                },
            }
        ],
        "clients": {
            "heartbeats": [
                {
                    "client_id": "detector-client:test",
                    "seen_at": "2026-07-23T01:00:05+00:00",
                    "age_seconds": 6.0,
                }
            ]
        },
    }

    assert handler._bootstrap_event_fingerprint(payload) == (
        handler._bootstrap_event_fingerprint(refreshed)
    )


def test_bootstrap_event_fingerprint_changes_with_monitoring_systems():
    handler = object.__new__(IntelRequestHandler)

    def payload(system_name):
        return {
            "active_intel": [],
            "alerts": [],
            "clients": {
                "heartbeats": [
                    {
                        "client_type": "detector_client",
                        "online": True,
                        "details": {
                            "monitoring": True,
                            "system": system_name,
                        },
                    }
                ]
            },
        }

    assert handler._bootstrap_event_fingerprint(payload("S-KSWL")) != (
        handler._bootstrap_event_fingerprint(payload("8-4GQM"))
    )


def test_bootstrap_event_fingerprint_tracks_account_location_mapping():
    handler = object.__new__(IntelRequestHandler)

    def payload(alice_system, bob_system):
        return {
            "active_intel": [],
            "alerts": [],
            "clients": {
                "heartbeats": [
                    {
                        "client_id": "detector-client:test",
                        "client_type": "detector_client",
                        "online": True,
                        "details": {
                            "monitoring": True,
                            "targets": [
                                {
                                    "client_id": "detector-client:test:alice",
                                    "character_name": "Alice",
                                    "system_name": alice_system,
                                },
                                {
                                    "client_id": "detector-client:test:bob",
                                    "character_name": "Bob",
                                    "system_name": bob_system,
                                },
                            ],
                        },
                    }
                ]
            },
        }

    assert handler._bootstrap_event_fingerprint(payload("Tama", "Jita")) != (
        handler._bootstrap_event_fingerprint(payload("Jita", "Tama"))
    )


def test_heartbeat_routes_and_health_summary(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/heartbeats",
            method="POST",
            payload={
                "client_id": "alert-client:test",
                "client_type": "alert_client",
                "label": "Alert Client",
                "heartbeat_interval_seconds": 5,
                "details": {"transport": "poll"},
            },
        )
        assert status == 201
        assert created["heartbeat"]["client_id"] == "alert-client:test"
        assert created["heartbeat"]["online"] is True
        assert created["heartbeat"]["details"]["transport"] == "poll"

        status, payload = request_json(f"{server.url}/api/heartbeats")
        assert status == 200
        assert payload["count"] == 1
        assert payload["heartbeats"][0]["client_type"] == "alert_client"
        assert payload["summary"]["count"] == 1
        assert payload["summary"]["online_count"] == 1
        assert payload["summary"]["stale_count"] == 0
        assert payload["summary"]["by_type"] == {"alert_client": 1}
        assert payload["summary"]["by_status"] == {"running": 1}

        status, payload = request_json(f"{server.url}/api/health")
        assert status == 200
        assert payload["health"]["clients"]["count"] == 1
        assert payload["health"]["clients"]["online_count"] == 1
        assert "items" not in payload["health"]["clients"]
        assert "alert-client:test" not in json.dumps(payload["health"])
    finally:
        server.stop()


def test_esi_status_reports_disabled_session(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/esi/status")
        assert status == 200
        assert payload["enabled"] is False
        assert payload["authenticated"] is False
        assert payload["config"] == {"authenticated_esi_enabled": False}

        try:
            request_json(f"{server.url}/api/esi/session")
        except HTTPError as exc:
            assert exc.code == 404
            error = json.loads(exc.read().decode("utf-8"))
            assert error["error"] == "not found"
        else:
            raise AssertionError("expected HTTP 404")
    finally:
        server.stop()


def test_esi_status_reports_public_resolver_without_session(tmp_path):
    class FakeResolver:
        def resolve_names(self, names):
            return []

    server = IntelHTTPServer(
        IntelStore(tmp_path / "intel.json", resolver=FakeResolver()),
        port=0,
        esi_config={
            "backend": "local",
            "authenticated_esi_enabled": False,
        },
    )
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/v1/esi/status")
        assert status == 200
        assert payload["enabled"] is True
        assert payload["public"] is True
        assert payload["authenticated"] is False
        assert payload["session"] is False
        assert payload["config"]["authenticated_esi_enabled"] is False

        status, health = request_json(f"{server.url}/api/health")
        assert status == 200
        assert health["health"]["esi"]["enabled"] is True
        assert health["health"]["esi"]["public"] is True
        assert health["health"]["esi"]["authenticated"] is False
        assert health["health"]["esi"]["config"] == {}
    finally:
        server.stop()


def test_root_path_does_not_serve_legacy_html(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        request = Request(f"{server.url}/")
        try:
            urlopen(request, timeout=3)
        except HTTPError as exc:
            body = exc.read().decode("utf-8")
            assert exc.code == 404
            assert exc.headers["Content-Type"].startswith("application/json")
            assert json.loads(body) == {"error": "not found"}
        else:
            raise AssertionError("expected root path to return 404")
    finally:
        server.stop()


def test_create_query_and_delete_report(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/intel",
            method="POST",
            payload={
                "system": "Tama",
                "names": ["Alice", "Bob"],
                "source": "test",
                "seen_at": "2026-06-29T12:00:00+00:00",
            },
        )
        assert status == 201
        report_id = created["report"]["id"]
        assert created["observation"]["id"] == report_id
        assert created["alert"]["source_observation_id"] == report_id

        status, reports = request_json(
            f"{server.url}/api/reports?{urlencode({'system': 'tama', 'limit': '5'})}"
        )
        assert status == 200
        assert reports["count"] == 1
        assert reports["reports"][0]["id"] == report_id

        status, deleted = request_json(
            f"{server.url}/api/intel/{report_id}",
            method="DELETE",
        )
        assert status == 200
        assert deleted == {"ok": True, "id": report_id}

        status, snapshot = request_json(f"{server.url}/api/intel")
        assert status == 200
        assert snapshot["summary"]["report_count"] == 0
    finally:
        server.stop()


def test_public_lookup_routes_return_profiles_without_killboard_activity(tmp_path):
    class FakeResolver:
        def resolve_names(self, names):
            if names == ["Alice"]:
                return [
                    SimpleNamespace(
                        category="character",
                        entity_id=123,
                        name="Alice",
                    )
                ]
            if names == ["Tama"]:
                return [
                    SimpleNamespace(
                        category="solar_system",
                        entity_id=30002813,
                        name="Tama",
                    )
                ]
            return []

        def character_profile(self, character_id):
            assert character_id == 123
            return {
                "character_id": 123,
                "name": "Alice",
                "corporation_id": 456,
                "alliance_id": 789,
            }

        def system_profile(self, system_id):
            assert system_id == 30002813
            return {
                "system_id": 30002813,
                "name": "Tama",
                "security_status": 0.3,
            }

    resolver = FakeResolver()
    store = IntelStore(
        tmp_path / "intel.json",
        resolver=resolver,
        enricher=ThreatEnricher(resolver=resolver),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, by_name = request_json(f"{server.url}/api/characters/by-name/Alice")
        assert status == 200
        assert by_name["character"]["character_id"] == 123
        assert by_name["character"]["corporation_id"] == 456

        status, by_id = request_json(f"{server.url}/api/characters/123")
        assert status == 200
        assert by_id["character"]["alliance_id"] == 789

        status, system = request_json(f"{server.url}/api/systems/by-name/Tama")
        assert status == 200
        assert system["system"]["system_id"] == 30002813
        assert system["system"]["security_status"] == 0.3

        status, system = request_json(f"{server.url}/api/systems/30002813")
        assert status == 200
        assert system["system"]["name"] == "Tama"
        assert system["system"]["system_id"] == 30002813

        status, by_name = request_json(
            f"{server.url}/api/v1/characters/by-name/Alice"
        )
        assert status == 200
        assert by_name["character"]["character_id"] == 123
        assert by_name["character"]["corporation_id"] == 456

        status, by_id = request_json(f"{server.url}/api/v1/characters/123")
        assert status == 200
        assert by_id["character"]["alliance_id"] == 789

        status, system = request_json(f"{server.url}/api/v1/systems/by-name/Tama")
        assert status == 200
        assert system["system"]["system_id"] == 30002813
        assert system["system"]["security_status"] == 0.3

        status, system = request_json(f"{server.url}/api/v1/systems/30002813")
        assert status == 200
        assert system["system"]["name"] == "Tama"
        assert system["system"]["system_id"] == 30002813

    finally:
        server.stop()


def test_v1_map_system_route_returns_profile_and_intel(tmp_path):
    class FakeResolver:
        def system_profile(self, system_id):
            assert system_id == 30002813
            return {
                "system_id": 30002813,
                "name": "Tama",
                "security_status": 0.3,
            }

    server = IntelHTTPServer(
        IntelStore(tmp_path / "intel.json", resolver=FakeResolver()),
        port=0,
    )
    server.start()
    try:
        request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "system_id": 30002813,
                "names": ["Alice"],
                "source": "intel_channel",
                "raw_text": "Tama Alice",
                "seen_at": "2026-06-29T12:00:00+00:00",
            },
        )

        status, payload = request_json(f"{server.url}/api/v1/map/systems/30002813")
        assert status == 200
        assert payload["system"]["profile"]["name"] == "Tama"
        assert payload["system"]["intel"]["entity"]["type"] == "system"
        assert payload["system"]["intel"]["alerts"][0]["system_id"] == 30002813
    finally:
        server.stop()


def test_public_lookup_routes_report_disabled_sources(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        try:
            request_json(f"{server.url}/api/characters/123")
        except HTTPError as exc:
            assert exc.code == 404
            payload = json.loads(exc.read().decode("utf-8"))
            assert "ESI" in payload["error"]
        else:
            raise AssertionError("expected HTTP 404")

        try:
            request_json(f"{server.url}/api/v1/characters/123")
        except HTTPError as exc:
            assert exc.code == 404
            payload = json.loads(exc.read().decode("utf-8"))
            assert "ESI" in payload["error"]
        else:
            raise AssertionError("expected HTTP 404")

        try:
            request_json(f"{server.url}/api/kill-activity/character/123")
        except HTTPError as exc:
            assert exc.code == 404
            payload = json.loads(exc.read().decode("utf-8"))
            assert "killboard" in payload["error"]
        else:
            raise AssertionError("expected HTTP 404")

        try:
            request_json(f"{server.url}/api/v1/kill-activity/character/123")
        except HTTPError as exc:
            assert exc.code == 404
            payload = json.loads(exc.read().decode("utf-8"))
            assert "killboard" in payload["error"]
        else:
            raise AssertionError("expected HTTP 404")

        try:
            request_json(f"{server.url}/api/kill-activity/corporation/456")
        except HTTPError as exc:
            assert exc.code == 404
            payload = json.loads(exc.read().decode("utf-8"))
            assert "killboard" in payload["error"]
        else:
            raise AssertionError("expected HTTP 404")

        try:
            request_json(f"{server.url}/api/v1/kill-activity/corporation/456")
        except HTTPError as exc:
            assert exc.code == 404
            payload = json.loads(exc.read().decode("utf-8"))
            assert "killboard" in payload["error"]
        else:
            raise AssertionError("expected HTTP 404")

        try:
            request_json(f"{server.url}/api/kill-activity/character/not-a-number")
        except HTTPError as exc:
            assert exc.code == 400
            payload = json.loads(exc.read().decode("utf-8"))
            assert "character_id" in payload["error"]
        else:
            raise AssertionError("expected HTTP 400")

        try:
            request_json(
                f"{server.url}/api/v1/kill-activity/character/not-a-number"
            )
        except HTTPError as exc:
            assert exc.code == 400
            payload = json.loads(exc.read().decode("utf-8"))
            assert "character_id" in payload["error"]
        else:
            raise AssertionError("expected HTTP 400")

        try:
            request_json(f"{server.url}/api/kill-activity/alliance/not-a-number")
        except HTTPError as exc:
            assert exc.code == 400
            payload = json.loads(exc.read().decode("utf-8"))
            assert "alliance_id" in payload["error"]
        else:
            raise AssertionError("expected HTTP 400")

        try:
            request_json(f"{server.url}/api/v1/kill-activity/alliance/not-a-number")
        except HTTPError as exc:
            assert exc.code == 400
            payload = json.loads(exc.read().decode("utf-8"))
            assert "alliance_id" in payload["error"]
        else:
            raise AssertionError("expected HTTP 400")
    finally:
        server.stop()


def test_alert_detail_route_returns_explanation_context(tmp_path):
    class FakeResolver:
        def character_profile(self, character_id):
            assert character_id == 123
            return {
                "character_id": 123,
                "name": "Alice",
                "corporation_id": 456,
                "alliance_id": 789,
            }

    resolver = FakeResolver()
    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        scorer=ScoringEngine(
            watchlist=Watchlist(hostile_alliance_ids={789}),
            cooldown_seconds=0,
        ),
        enricher=ThreatEnricher(resolver=resolver),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "source": "intel_channel",
                "source_instance": "Alliance Intel",
                "system_name": "Tama",
                "raw_text": "Scout A: Tama +3 reds",
                "seen_at": "2026-06-30T11:58:00+00:00",
            },
        )
        status, created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "source": "local_ocr",
                "system_name": "Tama",
                "names": ["Alice"],
                "character_ids": [123],
                "seen_at": "2026-06-30T12:00:00+00:00",
            },
        )
        assert status == 201

        status, payload = request_json(
            f"{server.url}/api/alerts/{created['alert']['id']}"
        )

        assert status == 200
        detail = payload["detail"]
        assert detail["schema_version"] == "alert_detail.v1"
        assert detail["alert"]["id"] == created["alert"]["id"]
        assert detail["observation"]["id"] == created["observation"]["id"]
        assert detail["entities"]["characters"][0]["character_id"] == 123
        assert detail["entities"]["characters"][0]["name"] == "Alice"
        assert detail["entities"]["systems"] == [
            {"system_id": None, "name": "Tama"}
        ]
        assert detail["entities"]["corporations"] == [{"corporation_id": 456}]
        assert detail["entities"]["alliances"] == [{"alliance_id": 789}]
        assert detail["context"]["resolution"] == {}
        assert detail["context"]["channel_mentions"][0]["relation"] == "same_system"
        assert detail["context"]["character_profiles"][0]["character_id"] == 123
        assert detail["context"]["kill_activities"] == []
        assert detail["context"]["group_activities"] == []
        assert detail["explanation"]["summary"].startswith(
            "CRITICAL alert for Alice in Tama"
        )
        assert "scoring" in detail["explanation"]["sources"]
        assert "enrichment" in detail["explanation"]["sources"]
        assert "Local OCR saw Alice in Tama" in detail["explanation"]["reasons"]
        assert (
            "Recent channel same-system mention in Tama 2m ago"
            in detail["explanation"]["context"]
        )
        assert "ESI profile Alice: corp 456, alliance 789" in (
            detail["explanation"]["context"]
        )
        assert detail["explanation"]["degraded_sources"] == []

        try:
            request_json(f"{server.url}/api/alerts/missing")
        except HTTPError as exc:
            assert exc.code == 404
            error = json.loads(exc.read().decode("utf-8"))
            assert "alert" in error["error"]
        else:
            raise AssertionError("expected HTTP 404")
    finally:
        server.stop()


def test_alert_detail_route_reports_degraded_sources_without_enrichment(tmp_path):
    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "source": "intel_channel",
                "system_name": "Tama",
                "names": ["Alice"],
                "character_ids": [123],
                "metadata": {"hostile_count": 1},
                "seen_at": "2026-06-30T12:00:00+00:00",
            },
        )
        assert status == 201

        status, payload = request_json(
            f"{server.url}/api/alerts/{created['alert']['id']}"
        )

        assert status == 200
        detail = payload["detail"]
        assert detail["schema_version"] == "alert_detail.v1"
        assert detail["entities"]["characters"] == [{"character_id": 123}]
        assert detail["context"]["character_profiles"] == []
        assert detail["context"]["kill_activities"] == []
        assert detail["explanation"]["degraded_sources"] == [
            {
                "source": "esi",
                "reason": "character profiles unavailable",
            },
        ]
    finally:
        server.stop()


def test_alert_detail_route_includes_esi_cache_status_in_explanation(tmp_path):
    class FakeResolver:
        def character_profile(self, character_id):
            assert character_id == 123
            return {
                "character_id": 123,
                "name": "Alice",
                "corporation_id": 456,
                "cache_status": "cached",
            }

    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        scorer=ScoringEngine(
            watchlist=Watchlist(hostile_alliance_ids={789}),
            cooldown_seconds=0,
        ),
        enricher=ThreatEnricher(resolver=FakeResolver()),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "source": "intel_channel",
                "system_name": "Tama",
                "names": ["Alice"],
                "character_ids": [123],
                "metadata": {"hostile_count": 1},
                "seen_at": "2026-06-30T12:00:00+00:00",
            },
        )
        assert status == 201

        status, payload = request_json(
            f"{server.url}/api/alerts/{created['alert']['id']}"
        )

        assert status == 200
        assert payload["detail"]["context"]["character_profiles"][0][
            "cache_status"
        ] == "cached"
        assert "ESI profile Alice: corp 456, cache cached" in (
            payload["detail"]["explanation"]["context"]
        )
    finally:
        server.stop()


def test_entity_intel_routes_return_related_alerts_and_enrichment(tmp_path):
    class FakeResolver:
        def character_profile(self, character_id):
            assert character_id == 123
            return {
                "character_id": 123,
                "name": "Alice",
                "corporation_id": 456,
                "alliance_id": 789,
            }

        def system_profile(self, system_id):
            assert system_id == 30002813
            return {"system_id": 30002813, "name": "Tama"}

    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        scorer=ScoringEngine(
            watchlist=Watchlist(hostile_alliance_ids={789}),
            cooldown_seconds=0,
        ),
        enricher=ThreatEnricher(resolver=FakeResolver()),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "source": "local_ocr",
                "system_name": "Tama",
                "system_id": 30002813,
                "names": ["Alice"],
                "character_ids": [123],
                "seen_at": "2026-06-30T12:00:00+00:00",
            },
        )
        assert status == 201

        for path, entity_type, entity_id in [
            ("/api/intel/character/123", "character", 123),
            ("/api/intel/system/30002813", "system", 30002813),
            ("/api/intel/corporation/456", "corporation", 456),
            ("/api/intel/alliance/789", "alliance", 789),
        ]:
            status, payload = request_json(f"{server.url}{path}")
            assert status == 200
            intel = payload["intel"]
            assert intel["schema_version"] == "intel_entity.v1"
            assert intel["entity"]["type"] == entity_type
            assert intel["entity"]["id"] == entity_id
            assert intel["observations"][0]["id"] == created["observation"]["id"]
            assert intel["alerts"][0]["id"] == created["alert"]["id"]
            assert intel["counts"]["observations"] == 1
            assert intel["counts"]["alerts"] == 1
            assert intel["counts"]["has_activity"] is False

        status, payload = request_json(
            f"{server.url}/api/intel/character/123?min_level=critical"
        )
        assert status == 200
        assert payload["intel"]["counts"]["observations"] == 1
        assert payload["intel"]["counts"]["alerts"] == 1

        try:
            request_json(f"{server.url}/api/intel/character/not-an-id")
        except HTTPError as exc:
            assert exc.code == 400
        else:
            raise AssertionError("expected HTTP 400")
    finally:
        server.stop()


def test_create_observation_and_query_alerts(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
                "raw_text": "Tama Alice",
                "metadata": {"hostile_count": 1, "sender": "Scout A"},
                "seen_at": "2026-06-29T12:00:00+00:00",
            },
        )
        assert status == 201
        observation_id = created["observation"]["id"]
        assert created["alert"]["id"] == f"evt_{observation_id}"

        status, observations = request_json(
            f"{server.url}/api/observations?{urlencode({'source': 'intel_channel'})}"
        )
        assert status == 200
        assert observations["count"] == 1
        assert observations["observations"][0]["raw_text"] == "Tama Alice"
        assert observations["observations"][0]["metadata"]["sender"] == "Scout A"

        status, alerts = request_json(f"{server.url}/api/alerts")
        assert status == 200
        assert alerts["count"] == 1
        assert alerts["alerts"][0]["score"] == 30
    finally:
        server.stop()


def test_create_observation_is_idempotent_for_same_channel_line(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        payload = {
            "system_name": "Tama",
            "names": [],
            "source": "intel_channel",
            "source_instance": "Alliance Intel",
            "raw_text": "Scout A: Tama +3 reds",
            "metadata": {"hostile_count": 3, "sender": "Scout A"},
            "seen_at": "2026-06-29T12:00:00+00:00",
        }
        status, first = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload=payload,
        )
        status2, second = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={**payload, "id": "duplicate-id"},
        )

        assert status == 201
        assert status2 == 201
        assert second["observation"]["id"] == first["observation"]["id"]
        assert second["alert"]["id"] == first["alert"]["id"]

        status, observations = request_json(f"{server.url}/api/observations")
        assert status == 200
        assert observations["count"] == 1

        status, alerts = request_json(f"{server.url}/api/alerts")
        assert status == 200
        assert alerts["count"] == 1
    finally:
        server.stop()


def test_create_channel_line_parses_and_deduplicates(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        payload = {
            "channel": "Alliance Intel",
            "line": "[ 2026.06.30 12:01:12 ] Scout A > Tama +3 reds",
        }
        status, first = request_json(
            f"{server.url}/api/channel-lines",
            method="POST",
            payload=payload,
        )
        status2, second = request_json(
            f"{server.url}/api/channel-lines",
            method="POST",
            payload=payload,
        )

        assert status == 201
        assert status2 == 201
        assert first["ignored"] is False
        assert first["parsed"]["system_name"] == "Tama"
        assert first["parsed"]["metadata"]["hostile_count"] == 3
        assert first["parsed"]["metadata"]["raw_line"] == payload["line"]
        assert first["parsed"]["metadata"]["parse_diagnostics"] == {
            "parse_pattern": "leading_system",
            "system_candidates": ["Tama"],
            "ignored_tokens": ["+3", "reds"],
        }
        assert first["observation"]["source_instance"] == "Alliance Intel"
        assert first["observation"]["metadata"]["sender"] == "Scout A"
        assert first["observation"]["metadata"]["parse_diagnostics"] == {
            "parse_pattern": "leading_system",
            "system_candidates": ["Tama"],
            "ignored_tokens": ["+3", "reds"],
        }
        assert first["alert"]["source_observation_id"] == first["observation"]["id"]
        assert second["observation"]["id"] == first["observation"]["id"]
        assert second["alert"]["id"] == first["alert"]["id"]

        status, observations = request_json(f"{server.url}/api/observations")
        assert status == 200
        assert observations["count"] == 1
    finally:
        server.stop()


def test_create_channel_line_ignores_non_chat_headers(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, ignored = request_json(
            f"{server.url}/api/channel-lines",
            method="POST",
            payload={"channel": "Alliance Intel", "line": "Listener: Alliance Intel"},
        )

        assert status == 200
        assert ignored == {
            "ok": True,
            "ignored": True,
            "reason": "not a chat message",
        }

        status, observations = request_json(f"{server.url}/api/observations")
        assert status == 200
        assert observations["count"] == 0
    finally:
        server.stop()


def test_create_channel_line_does_not_treat_repeated_sender_as_target(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/channel-lines",
            method="POST",
            payload={
                "channel": "Alliance Intel",
                "line": "[ 2026.06.30 12:01:12 ] Scout A > Scout A Tama +3 reds",
            },
        )

        assert status == 201
        assert created["parsed"]["system_name"] == "Tama"
        assert created["parsed"]["names"] == []
        assert created["observation"]["names"] == []
        assert created["observation"]["metadata"]["sender"] == "Scout A"
        assert created["observation"]["raw_text"] == "Scout A: Tama +3 reds"
    finally:
        server.stop()


def test_create_channel_line_does_not_treat_inline_sender_as_target(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/channel-lines",
            method="POST",
            payload={
                "channel": "Alliance Intel",
                "line": (
                    "[ 2026.06.30 12:01:12 ] Scout A > "
                    "stoneyflap: 8-4GQM Hector Audeles"
                ),
            },
        )

        assert status == 201
        assert created["parsed"]["system_name"] == "8-4GQM"
        assert created["parsed"]["names"] == ["Hector Audeles"]
        assert created["observation"]["names"] == ["Hector Audeles"]
        assert "stoneyflap" not in created["observation"]["names"]
    finally:
        server.stop()


def test_create_channel_line_keeps_low_confidence_raw_observation_without_alert(
    tmp_path,
):
    store = IntelStore(
        tmp_path / "intel.json",
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/channel-lines",
            method="POST",
            payload={
                "channel": "Alliance Intel",
                "line": "[ 2026.06.30 12:01:12 ] Scout A > no useful structure here",
            },
        )

        assert status == 201
        assert created["ignored"] is False
        assert created["parsed"]["system_name"] == "Unknown"
        assert created["parsed"]["confidence"] == 0.2
        assert created["parsed"]["metadata"]["parse_diagnostics"] == {
            "parse_pattern": "raw_unparsed",
            "system_candidates": ["useful", "structure", "here"],
            "name_candidates": ["no useful structure here"],
        }
        assert created["alert"] is None

        status, observations = request_json(f"{server.url}/api/observations")
        assert status == 200
        assert observations["count"] == 1
        assert observations["observations"][0]["raw_text"] == (
            "Scout A: no useful structure here"
        )

        status, alerts = request_json(f"{server.url}/api/alerts")
        assert status == 200
        assert alerts["count"] == 0
    finally:
        server.stop()


def test_create_channel_line_repairs_unique_esi_system_match(tmp_path):
    class FakeResolver:
        def resolve_names(self, names):
            assert names == ["Alice", "Tama"]
            return [
                SimpleNamespace(
                    name="Alice",
                    category="character",
                    entity_id=123,
                ),
                SimpleNamespace(
                    name="Tama",
                    category="solar_system",
                    entity_id=30002813,
                ),
            ]

        def enrich_observation(self, observation):
            observation.system_id = 30002813
            observation.character_ids = [123]
            return observation

    store = IntelStore(
        tmp_path / "intel.json",
        resolver=FakeResolver(),
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/channel-lines",
            method="POST",
            payload={
                "channel": "Alliance Intel",
                "line": "[ 2026.06.30 12:01:12 ] Scout A > Alice reds Tama",
            },
        )

        assert status == 201
        assert created["ignored"] is False
        assert created["observation"]["system_name"] == "Tama"
        assert created["observation"]["system_id"] == 30002813
        assert created["observation"]["names"] == ["Alice"]
        assert created["observation"]["character_ids"] == [123]
        assert created["observation"]["metadata"]["esi_resolution"] == {
            "candidate_system_names": ["Alice", "Tama"],
            "resolved_system_candidates": ["Tama"],
            "system_repair_status": "repaired",
            "system_repaired_from": "Alice",
            "system_repaired_to": "Tama",
        }
        assert created["alert"]["score"] == 30

        status, observations = request_json(f"{server.url}/api/observations")
        assert status == 200
        assert observations["observations"][0]["system_name"] == "Tama"

        status, detail_payload = request_json(
            f"{server.url}/api/alerts/{created['alert']['id']}"
        )
        assert status == 200
        assert (
            "ESI repaired channel system Alice -> Tama from candidates Alice, Tama"
            in detail_payload["detail"]["explanation"]["context"]
        )
    finally:
        server.stop()


def test_create_channel_line_can_defer_expensive_enrichment(tmp_path):
    class ExplodingResolver:
        def resolve_names(self, names):
            raise AssertionError(f"resolve_names should be deferred: {names}")

        def enrich_observation(self, observation):
            raise AssertionError("enrich_observation should be deferred")

    store = IntelStore(
        tmp_path / "intel.json",
        resolver=ExplodingResolver(),
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/channel-lines",
            method="POST",
            payload={
                "channel": "Alliance Intel",
                "line": "[ 2026.06.30 12:01:12 ] Scout A > Tama +3 reds",
                "defer_enrichment": True,
            },
        )

        assert status == 201
        assert created["ignored"] is False
        assert created["observation"]["system_name"] == "Tama"
        assert created["observation"]["metadata"]["enrichment_deferred"] is True
        assert created["observation"]["metadata"]["raw_line"] == (
            "[ 2026.06.30 12:01:12 ] Scout A > Tama +3 reds"
        )
        assert created["alert"] is None
    finally:
        server.stop()


def test_create_channel_line_suppresses_invalid_system_after_esi_resolution(tmp_path):
    class FakeResolver:
        def enrich_observation(self, observation):
            metadata = dict(observation.metadata)
            metadata["esi_resolution"] = {
                "attempted": True,
                "character_name_count": len(observation.names),
                "resolved_character_count": len(observation.character_ids),
                "system_name_matched": False,
            }
            observation.metadata = metadata
            return observation

    store = IntelStore(
        tmp_path / "intel.json",
        resolver=FakeResolver(),
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/channel-lines",
            method="POST",
            payload={
                "channel": "Alliance Intel",
                "line": "[ 2026.06.30 12:01:12 ] Scout A > Alice reds",
            },
        )

        assert status == 201
        assert created["ignored"] is False
        assert created["parsed"]["system_name"] == "Alice"
        assert created["alert"] is None
        assert created["observation"]["metadata"]["esi_resolution"] == {
            "attempted": True,
            "character_name_count": 0,
            "resolved_character_count": 0,
            "system_name_matched": False,
        }

        status, alerts = request_json(f"{server.url}/api/alerts")
        assert status == 200
        assert alerts["count"] == 0
    finally:
        server.stop()


def test_create_channel_line_keeps_ambiguous_system_candidates_in_metadata(tmp_path):
    class AmbiguousRepairClient:
        def resolve_ids(self, names):
            if names == ["Alice", "Tama", "Oijanen"]:
                return {
                    "characters": [{"id": 123, "name": "Alice"}],
                    "systems": [
                        {"id": 30002813, "name": "Tama"},
                        {"id": 30002814, "name": "Oijanen"},
                    ],
                }
            if names == ["Alice"]:
                return {
                    "characters": [{"id": 123, "name": "Alice"}],
                }
            if names == ["Tama Oijanen"]:
                return {
                    "characters": [{"id": 123, "name": "Alice"}],
                }
            raise AssertionError(names)

    store = IntelStore(
        tmp_path / "intel.json",
        resolver=EsiResolver(
            client=AmbiguousRepairClient(),
            cache=EsiCache(tmp_path / "esi.json"),
        ),
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/channel-lines",
            method="POST",
            payload={
                "channel": "Alliance Intel",
                "line": (
                    "[ 2026.06.30 12:01:12 ] Scout A > "
                    "Alice reds Tama Oijanen"
                ),
            },
        )

        assert status == 201
        assert created["ignored"] is False
        assert created["observation"]["system_name"] == "Alice"
        assert created["observation"]["names"] == []
        assert created["alert"] is None
        assert created["observation"]["metadata"]["esi_resolution"] == {
            "attempted": True,
            "candidate_system_names": ["Alice", "Tama", "Oijanen"],
            "character_name_count": 0,
            "resolved_character_count": 0,
            "resolved_system_candidates": ["Tama", "Oijanen"],
            "system_name_matched": False,
            "system_repair_status": "ambiguous",
            "suppressed_name_candidates": ["Tama Oijanen"],
        }

        status, alerts = request_json(f"{server.url}/api/alerts")
        assert status == 200
        assert alerts["count"] == 0
    finally:
        server.stop()


def test_ack_alert_routes_are_not_available(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        for path in (
            "/api/alerts/evt-1/ack",
            "/api/v1/alerts/evt-1/ack",
        ):
            try:
                request_json(f"{server.url}{path}", method="POST", payload={})
            except HTTPError as exc:
                assert exc.code == 404
            else:
                raise AssertionError("expected HTTP 404")
    finally:
        server.stop()


def test_alert_route_filters_by_score_and_level(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        _, low_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Scout"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:00:00+00:00",
            },
        )
        _, medium_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "local_ocr",
                "seen_at": "2026-06-29T12:01:00+00:00",
            },
        )

        status, default_alerts = request_json(f"{server.url}/api/alerts")
        assert status == 200
        assert default_alerts["count"] == 2

        status, min_score = request_json(
            f"{server.url}/api/alerts?{urlencode({'min_score': '40'})}"
        )
        assert status == 200
        assert [alert["id"] for alert in min_score["alerts"]] == [
            medium_created["alert"]["id"]
        ]

        status, min_level = request_json(
            f"{server.url}/api/alerts?{urlencode({'min_level': 'medium'})}"
        )
        assert status == 200
        assert [alert["id"] for alert in min_level["alerts"]] == [
            medium_created["alert"]["id"]
        ]

        for query in (
            {"min_score": "-1"},
            {"min_level": "urgent"},
        ):
            try:
                request_json(f"{server.url}/api/alerts?{urlencode(query)}")
            except HTTPError as exc:
                assert exc.code == 400
            else:
                raise AssertionError("expected HTTP 400")
    finally:
        server.stop()


def test_events_stream_returns_alert_sse(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:00:00+00:00",
            },
        )
        assert status == 201

        status, headers, body = request_text(
            f"{server.url}/api/events?{urlencode({'timeout': '0', 'limit': '5'})}"
        )

        assert status == 200
        assert headers["Content-Type"].startswith("text/event-stream")
        assert "event: alert" in body
        events = sse_events(body)
        payload = next(item["data"] for item in events if item.get("event") == "alert")
        assert payload["id"] == created["alert"]["id"]
    finally:
        server.stop()


def test_v1_events_stream_returns_alert_sse(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
            },
        )
        assert status == 201

        status, headers, body = request_text(
            f"{server.url}/api/v1/events?{urlencode({'timeout': '0', 'limit': '5'})}"
        )

        assert status == 200
        assert headers["Content-Type"].startswith("text/event-stream")
        assert headers["Cache-Control"] == "no-store, no-transform"
        assert headers["X-Accel-Buffering"] == "no"
        assert "event: bootstrap" not in body
        assert "event: alert" in body

        status, headers, body = request_text(
            f"{server.url}/api/v1/events?"
            f"{urlencode({'timeout': '0', 'limit': '5', 'bootstrap': '1'})}"
        )

        assert status == 200
        assert headers["Content-Type"].startswith("text/event-stream")
        assert "event: bootstrap" in body
        assert "event: alert" in body
        events = sse_events(body)
        bootstrap = next(
            item["data"] for item in events if item.get("event") == "bootstrap"
        )
        payload = next(item["data"] for item in events if item.get("event") == "alert")
        assert bootstrap["schema_version"] == "intel_bootstrap.v1"
        assert bootstrap["map"]["summary"]["alert_count"] == 1
        assert "reports" not in bootstrap
        assert "observations" not in bootstrap
        assert "config" not in bootstrap
        assert "esi" not in bootstrap
        assert payload["id"] == created["alert"]["id"]

        status, headers, body = request_text(
            f"{server.url}/api/v1/events?"
            f"{urlencode({'timeout': '0', 'limit': '5', 'bootstrap': '0'})}"
        )
        assert status == 200
        assert headers["Content-Type"].startswith("text/event-stream")
        assert "event: bootstrap" not in body
        assert "event: alert" in body
    finally:
        server.stop()


def test_v1_events_wake_immediately_and_emit_safe_only_after_last_hostile(tmp_path):
    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    stream_ready = threading.Event()
    safe_received = threading.Event()
    received = {}

    def post_snapshot(names, seen_at, hostile_icon_count=0):
        payload = {
            "client_id": "detector-client:test",
            "source_instance": "EVE - HaDemo6",
            "system_name": "S-KSWL",
            "seen_at": seen_at,
            "names": names,
        }
        _post_hostile_presence(
            server.url,
            client_id="detector-client:test",
            source_instance="EVE - HaDemo6",
            system_name="S-KSWL",
            hostile_count=hostile_icon_count,
            seen_at=seen_at,
        )
        return request_json(
            f"{server.url}/api/v1/ocr/snapshot",
            method="POST",
            payload=payload,
        )

    def read_until_safe():
        query = urlencode({"timeout": "3", "heartbeat": "0", "limit": "20"})
        request = Request(
            f"{server.url}/api/v1/events?{query}",
            headers={"Accept": "text/event-stream"},
        )
        with urlopen(request, timeout=4) as response:
            stream_ready.set()
            event_name = ""
            for raw_line in response:
                line = raw_line.decode("utf-8").strip()
                if line.startswith("event:"):
                    event_name = line[len("event:"):].strip()
                elif line.startswith("data:") and event_name == "safe":
                    received.update(json.loads(line[len("data:"):].strip()))
                elif not line and event_name == "safe":
                    safe_received.set()
                    return

    try:
        status, _ = post_snapshot(
            ["Alice", "Bob"],
            "2026-07-23T14:00:00+00:00",
            hostile_icon_count=2,
        )
        assert status == 201

        stream_thread = threading.Thread(target=read_until_safe, daemon=True)
        stream_thread.start()
        assert stream_ready.wait(timeout=1)

        for second in (10, 11, 12):
            post_snapshot(
                ["Alice"],
                f"2026-07-23T14:00:{second:02d}+00:00",
                hostile_icon_count=1,
            )
        assert safe_received.wait(timeout=0.2) is False

        started_at = time.monotonic()
        for second in (20, 21, 22):
            post_snapshot([], f"2026-07-23T14:00:{second:02d}+00:00")

        assert safe_received.wait(timeout=0.75)
        assert time.monotonic() - started_at < 0.75
        assert received == {
            "system_name": "S-KSWL",
            "system": "S-KSWL",
            "hostile_count": 0,
            "active": False,
            "created_at": received["created_at"],
            "message": "✅ S-KSWL 清空",
        }
        stream_thread.join(timeout=1)
    finally:
        server.stop()


def test_v1_events_push_monitoring_node_online_immediately(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    stream_ready = threading.Event()
    node_received = threading.Event()
    node_removed = threading.Event()
    snapshots = []
    node_changes = []
    node_events = []

    def read_bootstraps():
        query = urlencode(
            {
                "timeout": "2",
                "heartbeat": "0",
                "bootstrap": "1",
                "since": "9999-01-01T00:00:00+00:00",
            }
        )
        request = Request(
            f"{server.url}/api/v1/events?{query}",
            headers={"Accept": "text/event-stream"},
        )
        with urlopen(request, timeout=3) as response:
            event_name = ""
            for raw_line in response:
                line = raw_line.decode("utf-8").strip()
                if line.startswith("event:"):
                    event_name = line[len("event:"):].strip()
                elif line.startswith("data:") and event_name == "monitoring_node":
                    node_events.append(json.loads(line[len("data:"):].strip()))
                elif line.startswith("data:") and event_name == "bootstrap":
                    payload = json.loads(line[len("data:"):].strip())
                    systems = monitored_system_names(payload.get("clients"))
                    snapshots.append(systems)
                    node_changes.extend(payload.get("monitoring_node_changes") or [])
                    if len(snapshots) == 1:
                        stream_ready.set()
                    if systems == ["S-KSWL"]:
                        node_received.set()
                    elif len(snapshots) > 1 and not systems:
                        node_removed.set()
                        return

    stream_thread = threading.Thread(target=read_bootstraps, daemon=True)
    try:
        stream_thread.start()
        assert stream_ready.wait(timeout=1)
        assert snapshots == [[]]

        started_at = time.monotonic()
        status, _ = request_json(
            f"{server.url}/api/v1/clients/heartbeats",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "client_type": "detector_client",
                "heartbeat_interval_seconds": 15,
                "details": {"monitoring": True, "system_name": "S-KSWL"},
            },
        )

        assert status == 201
        assert node_received.wait(timeout=0.75)
        assert time.monotonic() - started_at < 0.75
        assert [item["change"] for item in node_changes] == ["online"]
        assert node_changes[0]["system_name"] == "S-KSWL"
        assert node_events[0]["schema_version"] == "monitoring_node_event.v1"
        assert node_events[0]["changes"][0]["change"] == "online"
        assert len(node_events[0]["nodes"]) == 1
        assert node_events[0]["nodes"][0]["system_name"] == "S-KSWL"
        assert node_events[0]["nodes_version"]

        started_at = time.monotonic()
        status, _ = request_json(
            f"{server.url}/api/v1/clients/heartbeats",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "client_type": "detector_client",
                "status": "idle",
                "heartbeat_interval_seconds": 15,
                "details": {"monitoring": False, "system_name": "S-KSWL"},
            },
        )

        assert status == 201
        assert node_removed.wait(timeout=0.75)
        assert time.monotonic() - started_at < 0.75
        assert snapshots == [[], ["S-KSWL"], []]
        assert [item["change"] for item in node_changes] == ["online", "removed"]
        assert [item["change"] for event in node_events for item in event["changes"]] == [
            "online",
            "removed",
        ]
        assert node_events[-1]["nodes"] == []
        stream_thread.join(timeout=1)
    finally:
        server.stop()


def test_monitoring_heartbeat_wakes_embedded_consumers_for_online_and_offline(
    tmp_path,
):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    wakeups = []
    online = threading.Event()
    offline = threading.Event()

    def on_state_change():
        wakeups.append(True)
        if len(wakeups) == 1:
            online.set()
        else:
            offline.set()

    unregister = server.register_embedded_listener(on_state_change)
    try:
        status, _ = request_json(
            f"{server.url}/api/v1/clients/heartbeats",
            method="POST",
            payload={
                "client_id": "detector-client:embedded-test",
                "client_type": "detector_client",
                "heartbeat_interval_seconds": 15,
                "details": {"monitoring": True, "system_name": "S-KSWL"},
            },
        )
        assert status == 201
        assert online.wait(timeout=0.75)

        status, _ = request_json(
            f"{server.url}/api/v1/clients/heartbeats",
            method="POST",
            payload={
                "client_id": "detector-client:embedded-test",
                "client_type": "detector_client",
                "status": "idle",
                "heartbeat_interval_seconds": 15,
                "details": {"monitoring": False, "system_name": "S-KSWL"},
            },
        )
        assert status == 201
        assert offline.wait(timeout=0.75)
        assert len(wakeups) >= 2
    finally:
        unregister()
        server.stop()


def test_ocr_snapshot_wakes_embedded_consumers(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    wakeup = threading.Event()
    unregister = server.register_embedded_listener(wakeup.set)
    try:
        status, _ = request_json(
            f"{server.url}/api/v1/ocr/snapshot",
            method="POST",
            payload={
                "client_id": "detector-client:ocr-wakeup",
                "source_instance": "EVE - HaDemo6",
                "system_name": "S-KSWL",
                "seen_at": "2026-10-04T00:00:00+00:00",
                "names": ["Alice"],
                "hostile_icon_count": 1,
            },
        )
        assert status in {200, 201}
        assert wakeup.wait(timeout=0.75)
    finally:
        unregister()
        server.stop()


def test_repeated_presence_without_state_change_does_not_wake_embedded_consumers(
    tmp_path,
):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    wakeups = []
    state_changed = threading.Event()

    def on_state_change():
        wakeups.append(True)
        state_changed.set()

    unregister = server.register_embedded_listener(on_state_change)
    base_payload = {
        "client_id": "detector-client:presence-test",
        "system_name": "S-KSWL",
        "hostile_icon_count": 1,
    }
    try:
        status, _ = request_json(
            f"{server.url}/api/v1/hostile-presence",
            method="POST",
            payload={**base_payload, "seen_at": "2026-10-04T00:00:00+00:00"},
        )
        assert status == 201
        assert state_changed.wait(timeout=0.75)
        assert len(wakeups) == 1

        state_changed.clear()
        status, _ = request_json(
            f"{server.url}/api/v1/hostile-presence",
            method="POST",
            payload={**base_payload, "seen_at": "2026-10-04T00:00:01+00:00"},
        )
        assert status == 200
        assert state_changed.wait(timeout=0.1) is False
        assert len(wakeups) == 1

        status, _ = request_json(
            f"{server.url}/api/v1/hostile-presence",
            method="POST",
            payload={
                **base_payload,
                "hostile_icon_count": 0,
                "seen_at": "2026-10-04T00:00:02+00:00",
            },
        )
        assert status == 200
        assert state_changed.wait(timeout=0.75)
        assert len(wakeups) == 2
    finally:
        unregister()
        server.stop()


def test_v1_events_push_hostile_presence_immediately(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    stream_ready = threading.Event()
    hostile_received = threading.Event()
    snapshots = []

    def read_bootstraps():
        query = urlencode(
            {
                "timeout": "2",
                "heartbeat": "0",
                "bootstrap": "1",
                "since": "9999-01-01T00:00:00+00:00",
            }
        )
        request = Request(
            f"{server.url}/api/v1/events?{query}",
            headers={"Accept": "text/event-stream"},
        )
        with urlopen(request, timeout=3) as response:
            event_name = ""
            for raw_line in response:
                line = raw_line.decode("utf-8").strip()
                if line.startswith("event:"):
                    event_name = line[len("event:"):].strip()
                elif line.startswith("data:") and event_name == "bootstrap":
                    payload = json.loads(line[len("data:"):].strip())
                    counts = {
                        str(item.get("name") or item.get("system_name") or ""):
                        int(item.get("hostile_count") or 0)
                        for item in payload.get("map", {}).get("systems", [])
                    }
                    snapshots.append(counts)
                    if len(snapshots) == 1:
                        stream_ready.set()
                    if counts.get("S-KSWL") == 1:
                        hostile_received.set()
                        return

    stream_thread = threading.Thread(target=read_bootstraps, daemon=True)
    try:
        stream_thread.start()
        assert stream_ready.wait(timeout=1)
        assert snapshots == [{}]

        started_at = time.monotonic()
        status, _ = request_json(
            f"{server.url}/api/v1/hostile-presence",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "source_instance": "EVE - Pilot",
                "system_name": "S-KSWL",
                "hostile_icon_count": 1,
            },
        )

        assert status == 201
        assert hostile_received.wait(timeout=0.75)
        assert time.monotonic() - started_at < 0.75
        assert snapshots == [{}, {"S-KSWL": 1}]
        stream_thread.join(timeout=1)
    finally:
        server.stop()


def test_v1_events_push_presence_only_alert_for_robot_consumers(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        query = urlencode(
            {
                "timeout": "0",
                "heartbeat": "0",
                "bootstrap": "1",
            }
        )
        status, _, initial = request_text(f"{server.url}/api/v1/events?{query}")
        assert status == 200
        assert "event: alert" not in initial

        status, _ = request_json(
            f"{server.url}/api/v1/hostile-presence",
            method="POST",
            payload={
                "client_id": "detector-client:robot-test",
                "source_instance": "EVE - Pilot",
                "system_name": "S-KSWL",
                "hostile_icon_count": 2,
            },
        )
        assert status == 201

        status, _, body = request_text(f"{server.url}/api/v1/events?{query}")
        assert status == 200
        event_blocks = [block for block in body.split("\n\n") if block.strip()]
        alert_block = next(block for block in event_blocks if "event: alert" in block)
        payload = json.loads(
            next(line[5:].strip() for line in alert_block.splitlines() if line.startswith("data:"))
        )
        assert payload["presence_only"] is True
        assert payload["hostile_count"] == 2
        assert payload["system_name"] == "S-KSWL"
        assert payload["names"] == []
    finally:
        server.stop()


def test_v1_events_push_monitoring_node_offline_at_stale_deadline(tmp_path):
    class ExpiringHeartbeatStore(IntelStore):
        def __init__(self, filepath):
            super().__init__(filepath)
            self.first_snapshot_at = None

        def heartbeat_snapshot(self):
            now = time.monotonic()
            if self.first_snapshot_at is None:
                self.first_snapshot_at = now
            age_seconds = now - self.first_snapshot_at
            if age_seconds <= 0.25:
                health_status = "online"
            elif age_seconds <= 0.5:
                health_status = "degraded"
            elif age_seconds <= 0.75:
                health_status = "offline"
            else:
                health_status = "removed"
            heartbeat = {
                "client_id": "detector-client:expiring",
                "client_type": "detector_client",
                "online": health_status == "online",
                "health_status": health_status,
                "age_seconds": age_seconds,
                "degraded_after_seconds": 0.25,
                "offline_after_seconds": 0.5,
                "remove_after_seconds": 0.75,
                "stale_after_seconds": 0.5,
                "details": {"monitoring": True, "system_name": "S-KSWL"},
            }
            return {"heartbeats": [heartbeat], "summary": {"count": 1}}

    server = IntelHTTPServer(
        ExpiringHeartbeatStore(tmp_path / "intel.json"),
        port=0,
    )
    server.start()
    stream_ready = threading.Event()
    node_removed = threading.Event()
    snapshots = []

    def read_bootstraps():
        query = urlencode(
            {
                "timeout": "1.5",
                "heartbeat": "0",
                "bootstrap": "1",
                "since": "9999-01-01T00:00:00+00:00",
            }
        )
        request = Request(
            f"{server.url}/api/v1/events?{query}",
            headers={"Accept": "text/event-stream"},
        )
        with urlopen(request, timeout=2) as response:
            event_name = ""
            for raw_line in response:
                line = raw_line.decode("utf-8").strip()
                if line.startswith("event:"):
                    event_name = line[len("event:"):].strip()
                elif line.startswith("data:") and event_name == "bootstrap":
                    payload = json.loads(line[len("data:"):].strip())
                    systems = [
                        str(node.get("system_name") or "")
                        for node in payload.get("monitoring_nodes") or []
                    ]
                    snapshots.append(systems)
                    if len(snapshots) == 1:
                        stream_ready.set()
                    elif not systems:
                        node_removed.set()
                        return

    stream_thread = threading.Thread(target=read_bootstraps, daemon=True)
    try:
        started_at = time.monotonic()
        stream_thread.start()
        assert stream_ready.wait(timeout=1)
        assert snapshots == [["S-KSWL"]]

        assert node_removed.wait(timeout=1.1)
        assert time.monotonic() - started_at < 1.1
        assert snapshots[0] == ["S-KSWL"]
        assert snapshots[-1] == []
        stream_thread.join(timeout=1)
    finally:
        server.stop()


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_auth_enforcement_accepts_valid_key_before_listener_is_discovered(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    auth.add_allowed_corporation(9001, admin["user_id"])
    member = auth.create_user("pilot", "pilot-password-123", role="member")
    key = auth.create_api_key(member["user_id"], "Desktop", member["user_id"])
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        status, _, payload = authenticated_request(f"{server.url}/api/health")
        assert status == 200
        assert payload["health"]["ok"] is True

        status, _, payload = authenticated_request(f"{server.url}/api/v1/bootstrap")
        assert status == 401
        assert payload["code"] == "authentication_required"

        headers = {"Authorization": f"Bearer {key['secret']}"}
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/bootstrap", headers=headers
        )
        assert status == 200
        assert "bootstrap" in payload

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/bootstrap",
            headers={"Authorization": "Bearer eve_invalid"},
        )
        assert status == 401
        assert payload["code"] == "invalid_api_key"

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/client/identity-check",
            method="POST",
            payload={"characters": ["Alice"]},
            headers=headers,
        )
        assert status == 200
        assert payload["identity"]["permanent"] is True

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/bootstrap", headers=headers
        )
        assert status == 200
        assert "bootstrap" in payload
    finally:
        server.stop()


def test_standalone_keys_drive_windows_traffic_without_seat(tmp_path):
    from app.server.__main__ import (
        _build_auth_service,
        _validate_args,
        build_arg_parser,
    )
    from app.server.auth import AuthError

    store = AuthTestStore(tmp_path / "intel.json")
    password = "test-admin-password"
    password_file = tmp_path / "admin-password"
    password_file.write_text(password, encoding="utf-8")
    parser = build_arg_parser()
    args = parser.parse_args([
        "--edition", "standalone", "--postgres-dsn", "postgresql://localhost/eve_sentry",
        "--config", str(tmp_path / "intel_config.json"),
        "--auth-bootstrap-admin", "operator", "--auth-bootstrap-password-file", str(password_file),
    ])
    _validate_args(parser, args)
    auth = _build_auth_service(args, store, None)
    seat_args = parser.parse_args([
        "--edition", "seat", "--postgres-dsn", "postgresql://localhost/eve_sentry",
        "--seat-integration-token", "s" * 32,
    ])
    _validate_args(parser, seat_args)
    seat_auth = _build_auth_service(seat_args, store, None)
    user = auth.repository.user_by_username("operator")
    seat = _create_seat_http_key(seat_auth, user["user_id"])
    legacy = seat_auth.create_api_key(user["user_id"], "旧设备", user["user_id"])
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    url = f"{server.url}/api/v1"
    try:
        status, headers, login = authenticated_request(f"{url}/auth/login", "POST", {
            "username": "operator", "password": password,
        })
        assert status == 200
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        session = {"Cookie": cookie, "X-CSRF-Token": login["csrf_token"]}
        status, _, response = authenticated_request(f"{url}/me/keys", headers=session)
        assert status == 200 and response["local_issuance"] is True
        status, _, _ = authenticated_request(
            f"{url}/me/keys", "POST", {"name": "监控机"}, {"Cookie": cookie},
        )
        assert status == 403
        status, headers, response = authenticated_request(
            f"{url}/me/keys", "POST", {"name": "监控机"}, session,
        )
        assert status == 201 and headers["Cache-Control"] == "no-store"
        key = response["key"]
        assert key["key_type"] == "local_client"
        with pytest.raises(AuthError, match="invalid for this server edition"):
            seat_auth.authenticate_api_key(key["secret"])
        credential = {"Authorization": f"Bearer {key['secret']}"}
        status, _, listed = authenticated_request(f"{url}/me/keys", headers=session)
        assert status == 200 and key["secret"] not in json.dumps(listed)
        status, _, identity = authenticated_request(f"{url}/auth/me", headers=credential)
        assert status == 200 and identity["user"]["role"] == "client"
        principal = auth.authenticate_api_key(key["secret"])
        assert not principal.is_seat and auth.is_principal_active(principal)

        for rejected in (seat["secret"], legacy["secret"]):
            status, _, _ = authenticated_request(
                f"{url}/bootstrap", headers={"Authorization": f"Bearer {rejected}"},
            )
            assert status == 401
        assert authenticated_request(f"{url}/bootstrap", headers=credential)[0] == 200
        status, _, stream = request_text(f"{url}/events?timeout=0.05&bootstrap=true", headers=credential)
        assert status == 200 and "event: bootstrap" in stream
        status, _, _ = authenticated_request(f"{url}/clients/heartbeats", "POST", {
            "client_id": "machine",
            "client_type": "detector_client",
            "details": {"monitoring": True, "targets": [{"client_id": "machine:user-1"}]},
        }, credential)
        assert status == 201
        heartbeat = store.management_heartbeat_snapshot()["heartbeats"][0]
        assert heartbeat["user_id"] == user["user_id"]
        assert heartbeat["client_id"].startswith("local:")
        assert heartbeat["client_id"].endswith(":machine")
        assert heartbeat["details"]["targets"][0]["client_id"] == heartbeat["client_id"] + ":user-1"

        status, _, presence = authenticated_request(f"{url}/hostile-presence", "POST", {
            "client_id": "machine:user-1",
            "system_name": "Jita",
            "hostile_icon_count": 1,
        }, credential)
        assert status == 201 and presence["ok"]
        status, _, snapshot = authenticated_request(f"{url}/ocr/snapshot", "POST", {
            "client_id": "machine:user-1",
            "system_name": "Jita",
            "names": ["Unknown pilot"],
        }, credential)
        assert status == 201 and snapshot["ok"]
        scoped_id = heartbeat["client_id"] + ":user-1"
        rows = [
            row for row in store._active_intel.values()
            if row.metadata.get("client_id") == scoped_id
        ]
        assert rows and all(not row.metadata.get("_server_seat_account_id") for row in rows)

        query = server.create_embedded_ocr_query({"name": "Test pilot"})
        status, _, receipt = authenticated_request(f"{url}/clients/heartbeats", "POST", {
            "client_id": "machine",
            "client_type": "detector_client",
            "details": {"monitoring": True},
        }, credential)
        assert status == 201
        command = next(command for command in receipt["commands"] if command["query_id"] == query["query_id"])
        assert command["target_client_id"] == "machine:user-1"
        assert authenticated_request(f"{url}/ocr/snapshot", "POST", {
            "client_id": command["target_client_id"],
            "system_name": "Jita",
            "names": ["Test pilot"],
            "query_id": query["query_id"],
        }, credential)[0] == 201
        assert server.read_embedded_ocr_query(query["query_id"])["status"] == "completed"

        for path in ("admin/users", "me/keys"):
            assert authenticated_request(f"{url}/{path}", headers=credential)[0] == 403
        status, _, integration = authenticated_request(
            f"{url}/integrations/seat/alert-consumption", headers=credential,
        )
        assert status == 503 and integration["code"] == "seat_integration_disabled"

        assert authenticated_request(f"{url}/me/keys/{key['key_id']}", "DELETE", headers=session)[0] == 200
        assert not auth.is_principal_active(principal)
        assert authenticated_request(f"{url}/bootstrap", headers=credential)[0] == 401
    finally:
        server.stop()


def test_standalone_users_can_reuse_the_same_machine_id(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), None, local_client_keys_enabled=True)
    first = auth.create_user("first", "first-password")
    second = auth.create_user("second", "second-password")
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        for owner in (first, second):
            key = auth.create_api_key(owner["user_id"], "监控机", owner["user_id"], key_type="local_client")
            status, _, _ = authenticated_request(
                f"{server.url}/api/v1/clients/heartbeats",
                "POST",
                {"client_id": "same-client", "client_type": "detector_client"},
                {"Authorization": f"Bearer {key['secret']}"},
            )
            assert status == 201
        heartbeats = store.management_heartbeat_snapshot()["heartbeats"]
        assert {heartbeat["user_id"] for heartbeat in heartbeats} == {first["user_id"], second["user_id"]}
        assert len({heartbeat["client_id"] for heartbeat in heartbeats}) == 2
    finally:
        server.stop()


def test_admin_cannot_issue_client_key_from_sentry(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), resolver=None)
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    admin_key = auth.create_api_key(admin["user_id"], "Admin", admin["user_id"])
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/users/user-missing/keys",
            method="POST",
            payload={"name": "Remote monitor", "key_type": "desktop"},
            headers={"Authorization": f"Bearer {admin_key['secret']}"},
        )

        assert status == 410
        assert payload["code"] == "seat_key_management_required"

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/bootstrap",
            headers={"Authorization": f"Bearer {admin_key['secret']}"},
        )
        assert status == 403
        assert payload["code"] == "seat_client_key_required"

        status, _, payload = authenticated_request(
            f"{server.url}/api/events?timeout=0",
            headers={"Authorization": f"Bearer {admin_key['secret']}"},
        )
        assert status == 403
        assert payload["code"] == "seat_client_key_required"

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/auth/me",
            headers={"Authorization": f"Bearer {admin_key['secret']}"},
        )
        assert status == 200
        assert payload["user"]["user_id"] == admin["user_id"]

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/me/keys",
            method="POST",
            payload={"name": "Remote monitor"},
            headers={"Authorization": f"Bearer {admin_key['secret']}"},
        )
        assert status == 410
        assert payload["code"] == "seat_key_management_required"
    finally:
        server.stop()
        auth.close()
        store.close()


def test_seat_nickname_sync_updates_both_admin_lists(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), resolver=None, seat_auth_mode="enforce")
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    key = _create_seat_http_key(auth, admin["user_id"])
    account_id = key["account_id"]
    owner_id = f"seat:{account_id}"
    token = "test-nickname-sync-" + "x" * 40
    server = IntelHTTPServer(store, port=0, auth_service=auth, seat_integration_token=token)
    server.start()
    base = f"{server.url}/api/v1"
    sync_url = f"{base}/integrations/seat/account-nicknames"
    service_headers = {"Authorization": f"Bearer {token}"}
    device_headers = {"Authorization": f"Bearer {key['secret']}"}
    try:
        login = auth.login("admin", "admin-password-123")
        browser_headers = {"Cookie": f"{SESSION_COOKIE_NAME}={login['session_token']}"}
        initial = {"accounts": [{"account_id": account_id, "nickname": "测试昵称"}]}
        for unauthorized in ({}, browser_headers, device_headers):
            status, _, body = authenticated_request(
                sync_url, method="PUT", payload=initial, headers=unauthorized,
            )
            assert (status, body["code"]) == (401, "seat_integration_unauthorized")

        status, _, _ = authenticated_request(
            f"{base}/clients/heartbeats", method="POST", headers=device_headers,
            payload={"client_id": "detector-client:nickname", "client_type": "detector_client"},
        )
        assert status == 201
        for nickname in ("测试昵称", "更新的昵称", ""):
            status, _, body = authenticated_request(
                sync_url, method="PUT", headers=service_headers,
                payload={"accounts": [{"account_id": account_id, "nickname": nickname}]},
            )
            assert (status, body) == (200, {"ok": True})
            status, _, users = authenticated_request(f"{base}/admin/users", headers=browser_headers)
            assert status == 200
            external, = [user for user in users["users"] if user["user_id"] == owner_id]
            assert external["username"] == owner_id
            assert external["display_name"] == (nickname or owner_id)
            status, _, clients = authenticated_request(f"{base}/admin/clients", headers=browser_headers)
            assert status == 200
            heartbeat, = clients["clients"]["heartbeats"]
            assert heartbeat["user_id"] == owner_id
            assert heartbeat["owner"]["display_name"] == external["display_name"]
    finally:
        server.stop()
        auth.close()
        store.close()


def test_seat_integration_key_lifecycle_is_bearer_only_and_idempotent(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    token = "seat-service-token-" + "x" * 40
    auth = AuthService(AuthRepository(store._connect), resolver=None)
    server = IntelHTTPServer(
        store,
        port=0,
        seat_integration_token=token,
        auth_service=auth,
    )
    server.start()
    url = f"{server.url}/api/v1/integrations/seat/keys"
    headers = {
        "Authorization": f"Bearer {token}",
    }
    request_payload = {
        "operation_id": "00000000-0000-0000-0000-000000000001",
        "key_id": "00000000-0000-0000-0000-000000000002",
        "account_id": "00000000-0000-0000-0000-000000000003",
        "name": "Seat monitor",
        "key_prefix": "seat_abcd",
        "key_hash": hashlib.sha256(b"seat-secret").hexdigest(),
        "permissions": ["monitor", "alert"],
        "protocol_version": 1,
    }
    try:
        status, _, payload = authenticated_request(
            url,
            method="POST",
            payload=request_payload,
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert status == 401
        assert payload["code"] == "seat_integration_unauthorized"

        status, _, payload = authenticated_request(
            url,
            method="POST",
            payload=request_payload,
            headers=headers,
        )
        assert status == 201
        assert payload["permissions"] == ["monitor", "alert"]
        key_id = payload["key_id"]
        assert payload["version"] == 1
        assert "secret" not in payload

        status, _, replay = authenticated_request(
            url,
            method="POST",
            payload=request_payload,
            headers=headers,
        )
        assert status == 200
        assert replay["key_id"] == key_id
        assert replay["idempotent_replay"] is True
        assert "secret" not in replay

        status, _, conflict = authenticated_request(
            url,
            method="POST",
            payload={**request_payload, "name": "Different"},
            headers=headers,
        )
        assert status == 409
        assert conflict["code"] == "operation_conflict"

        repository = AuthRepository(store._connect)
        stored = repository._one(
            "SELECT * FROM seat_integration_keys WHERE key_id = ?",
            (key_id,),
        )
        assert stored is not None
        assert stored["key_hash"] == request_payload["key_hash"]
        assert request_payload["key_hash"] not in json.dumps(repository.list_audit())

        revoke_url = f"{server.url}/api/v1/integrations/seat/keys/{key_id}"
        status, _, revoked = authenticated_request(
            revoke_url,
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status == 200
        assert revoked["revoked"] is True
        assert revoked["status"] == "revoked"

        status, _, revoked_again = authenticated_request(
            revoke_url,
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status == 200
        assert revoked_again["revoked_at"] == revoked["revoked_at"]

        status, _, missing = authenticated_request(
            f"{server.url}/api/v1/integrations/seat/keys/seat_missing",
            method="DELETE",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert status == 404
        assert missing["code"] == "seat_key_not_found"

        actions = [item["action"] for item in repository.list_audit()]
        assert actions.count("seat_key.created") == 1
        assert actions.count("seat_key.revoked") == 1
    finally:
        server.stop()
        auth.close()
        store.close()


def test_seat_integration_is_disabled_without_service_token(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/integrations/seat/keys",
            method="POST",
            payload={
                "operation_id": "00000000-0000-0000-0000-000000000001",
                "key_id": "00000000-0000-0000-0000-000000000002",
                "account_id": "00000000-0000-0000-0000-000000000003",
                "name": "Seat monitor",
                "key_prefix": "seat_abcd",
                "key_hash": "a" * 64,
                "permissions": ["monitor"],
                "protocol_version": 1,
            },
        )
        assert status == 503
        assert payload["code"] == "seat_integration_disabled"
    finally:
        server.stop()
        store.close()


def test_seat_principal_permission_whitelist_isolated_from_regular_auth(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    auth = AuthService(repository, resolver=None, seat_auth_mode="enforce")
    user = auth.create_user("pilot", "a-strong-password", role="member")
    alert_secret = "seat-alert-secret"
    alert_key_id = "seat-key-alert"
    created_at = "2026-09-29T00:00:00+00:00"
    repository.create_seat_integration_key(
        {
            "key_id": alert_key_id,
            "account_id": "seat-alert-account",
            "name": "Seat alert",
            "key_prefix": alert_secret[:12],
            "key_hash": hashlib.sha256(alert_secret.encode()).hexdigest(),
            "permissions_json": json.dumps(["alert"]),
            "protocol_version": 1,
            "status": "active",
            "created_at": created_at,
            "revoked_at": "",
            "revoked_reason": "",
        },
        "seat-http-op-alert",
        "seat-http-request-alert",
        auth._audit_record("seat-integration", alert_key_id, "seat_key.created", {}),
    )
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    headers = {"Authorization": f"Bearer {alert_secret}"}
    try:
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/active-intel",
            headers=headers,
        )
        assert status == 200
        assert payload["count"] == 0

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/clients/heartbeats",
            method="POST",
            payload={},
            headers=headers,
        )
        assert status == 403
        assert payload["code"] == "seat_permission_denied"

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/users",
            headers=headers,
        )
        assert status == 403
        assert payload["code"] == "seat_permission_denied"

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/config",
            headers=headers,
        )
        assert status == 403
        assert payload["code"] == "seat_permission_denied"
    finally:
        server.stop()
        auth.close()
        store.close()


def test_retired_identity_check_is_a_monitor_compatibility_noop(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(
        AuthRepository(store._connect), AuthTestResolver(), seat_auth_mode="enforce"
    )
    user = auth.create_user("pilot", "a-strong-password", role="member")
    key = _create_seat_http_key(auth, user["user_id"], ("monitor",))
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    headers = {"Authorization": f"Bearer {key['secret']}"}
    try:
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/auth/me",
            headers=headers,
        )
        assert status == 200
        assert payload["user"]["user_id"] == f"seat:{key['account_id']}"

        for path in ("/api/v1/client/identity-check", "/api/v1/client/identity-checks"):
            status, _, payload = authenticated_request(
                f"{server.url}{path}",
                method="POST",
                payload={"character_ids": [101], "client_id": "detector:test"},
                headers=headers,
            )
            assert status == 200
            assert payload["identity"] == {
                "verified": True,
                "permanent": True,
                "pending": False,
                "accepted": True,
                "status": "retired",
                "characters": [],
            }
    finally:
        server.stop()
        auth.close()
        store.close()


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_admin_can_toggle_key_risk_control_from_web(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    admin_key = auth.create_api_key(admin["user_id"], "Admin", admin["user_id"])
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    headers = {"Authorization": f"Bearer {admin_key['secret']}"}
    try:
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/security-settings",
            headers=headers,
        )
        assert status == 200
        assert payload["settings"] == {"key_risk_control": True}

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/security-settings",
            method="POST",
            payload={"key_risk_control": False},
            headers=headers,
        )
        assert status == 200
        assert payload["settings"] == {"key_risk_control": False}
        assert auth.security_settings()["key_risk_control"] is False

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/security-settings",
            method="POST",
            payload={"key_risk_control": "on"},
            headers=headers,
        )
        assert status == 400
        assert payload["code"] == "invalid_key_risk_control"
        assert auth.security_settings()["key_risk_control"] is False
    finally:
        server.stop()
        auth.close()
        store.close()


def test_bot_integrations_only_exposes_runtime_flags_to_admin_sessions(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    auth.create_user("pilot", "pilot-password-123", role="member")
    admin_key = auth.create_api_key(admin["user_id"], "admin API", admin["user_id"])
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    vault = EncryptedSettingVault(auth.repository, tmp_path / "bot-plugins.key", "bot_plugin.qq")
    config = QQBotRuntimeConfig(tmp_path, "", "existing-app", "private-startup-value", "", "")
    plugin = QQBotPlugin(server, config, False, vault)
    store._bot_integrations = BotIntegrations(plugin)
    server.start()
    try:
        def session(username):
            login = auth.login(username, f"{username}-password-123")
            return {
                "Cookie": f"{SESSION_COOKIE_NAME}={login['session_token']}",
                "X-CSRF-Token": login["csrf_token"],
            }

        url = f"{server.url}/api/v1/admin/bot-integrations"
        admin_session = session("admin")
        assert authenticated_request(url)[0] == 401
        assert authenticated_request(url, headers=session("pilot"))[0] == 403
        bearer = {"Authorization": f"Bearer {admin_key['secret']}"}
        assert authenticated_request(url, headers=bearer)[0] == 403
        status, response_headers, data = authenticated_request(url, headers=admin_session)
        assert status == 200
        assert response_headers["Cache-Control"] == "no-store"
        [initial] = data["platforms"]
        assert initial["id"] == "qq" and initial["editable"]
        assert initial["credentials_configured"] and not initial["running"]
        assert "private-startup-value" not in json.dumps(data)
        update = {"id": "qq", "enabled": False, "revision": initial["revision"],
                  "fields": {"app_secret": "private-web-value"}}
        for headers, code in ((None, 401), (bearer, 403), (session("pilot"), 403),
                              ({"Cookie": admin_session["Cookie"]}, 403)):
            assert authenticated_request(url, "POST", update, headers)[0] == code
        status, _, data = authenticated_request(url, "POST", update, admin_session)
        assert status == 200
        assert data["platforms"][0]["revision"] != initial["revision"]
        assert "private-web-value" not in json.dumps(data)
        assert "private-web-value" not in auth.repository.setting("bot_plugin.qq")
        assert QQBotPlugin(server, config, True, vault).config.app_secret == "private-web-value"
        assert not QQBotPlugin(server, config, True, vault).enabled
        assert authenticated_request(url, "POST", update, admin_session)[0] == 409
    finally:
        server.stop()
        auth.close()
        store.close()


def test_bot_integrations_unavailable_without_auth_service(tmp_path):
    store = IntelStore(tmp_path / "intel.json")
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        assert authenticated_request(f"{server.url}/api/v1/admin/bot-integrations")[0] == 404
    finally:
        server.stop()
        store.close()


def test_admin_can_read_esi_gateway_observability(tmp_path):
    class GatewayClient:
        def gateway_health(self):
            return {
                "ok": True,
                "service": "eve-sentry-esi-gateway",
                "requests": 4,
                "cache_hits": 3,
                "cache_hit_rate": 0.75,
            }

        class Metrics:
            @staticmethod
            def snapshot():
                return {"counts": {"get_system:miss:remote": 1}}

        metrics = Metrics()

    class GatewayResolver(AuthTestResolver):
        client = GatewayClient()

        class Cache:
            @staticmethod
            def snapshot():
                return {
                    "totals": {"lookups": 5, "hits": 4, "misses": 1},
                    "namespaces": {
                        "name": {"lookups": 5, "hits": 4, "misses": 1},
                    },
                }

        cache = Cache()

        def cache_snapshot(self):
            return {
                **self.cache.snapshot(),
                "personnel": {"lookups": 5, "hits": 4, "misses": 1},
            }

    resolver = GatewayResolver()
    store = AuthTestStore(tmp_path / "intel.json")
    store._resolver = resolver
    auth = AuthService(AuthRepository(store._connect), resolver)
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    admin_key = auth.create_api_key(admin["user_id"], "Admin", admin["user_id"])
    server = IntelHTTPServer(
        store,
        port=0,
        esi_config={"backend": "remote", "gateway_url": "http://gateway.test"},
        auth_service=auth,
    )
    server.start()
    try:
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/esi-gateway",
            headers={"Authorization": f"Bearer {admin_key['secret']}"},
        )
        assert status == 200
        assert payload["gateway"]["reachable"] is True
        assert payload["gateway"]["health"]["cache_hits"] == 3
        assert payload["resolver_cache"]["personnel"]["hits"] == 4
        assert payload["resolver_cache"]["namespaces"]["name"]["hits"] == 4
        assert payload["client_metrics"]["counts"]["get_system:miss:remote"] == 1
    finally:
        server.stop()
        auth.close()
        store.close()


@pytest.mark.skip(reason="EVE identity risk control was retired")
def test_async_identity_report_acknowledges_before_esi_finishes(tmp_path):
    started = threading.Event()
    release = threading.Event()

    class BlockingResolver(AuthTestResolver):
        def character_profile(self, character_id):
            started.set()
            assert release.wait(timeout=3)
            return super().character_profile(character_id)

    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), BlockingResolver())
    member = auth.create_user("pilot", "pilot-password-123", role="member")
    auth.add_allowed_corporation(9001, member["user_id"])
    key = auth.create_api_key(member["user_id"], "Desktop", member["user_id"])
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    headers = {"Authorization": f"Bearer {key['secret']}"}
    try:
        request_started = time.monotonic()
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/client/identity-checks",
            method="POST",
            payload={"character_ids": [101], "client_id": "detector:test"},
            headers=headers,
        )

        assert status == 202
        assert time.monotonic() - request_started < 1
        assert payload["identity"]["pending"] is True
        assert started.wait(timeout=1)
        release.set()

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status, _, payload = authenticated_request(
                f"{server.url}/api/v1/client/identity-checks",
                method="POST",
                payload={"character_ids": [101], "client_id": "detector:test"},
                headers=headers,
            )
            if status == 200:
                break
            time.sleep(0.02)
        assert status == 200
        assert payload["identity"]["verified"] is True
        assert payload["identity"]["characters"][0]["character_id"] == 101
    finally:
        release.set()
        server.stop()
        auth.close()
        store.close()


def test_authenticated_business_posts_preserve_their_request_body(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(
        AuthRepository(store._connect), AuthTestResolver(), seat_auth_mode="enforce"
    )
    member = auth.create_user("pilot", "pilot-password-123", role="member")
    key = _create_seat_http_key(auth, member["user_id"], ("monitor",))
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    headers = {"Authorization": f"Bearer {key['secret']}"}
    try:
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/clients/heartbeats",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "client_type": "detector_client",
                "status": "running",
            },
            headers=headers,
        )
        assert status == 201
        assert payload["heartbeat"]["client_id"] == "detector-client:test"

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/ocr/snapshot",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "source_instance": "EVE - HaDemo6",
                "system_name": "S-KSWL",
                "names": [],
            },
            headers=headers,
        )
        assert status == 200
        assert payload["created"] == 0
    finally:
        server.stop()


def test_heartbeat_credential_binding_is_server_owned_and_private(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(
        AuthRepository(store._connect), AuthTestResolver(), seat_auth_mode="enforce"
    )
    member = auth.create_user("pilot", "pilot-password-123", role="member")
    key = _create_seat_http_key(auth, member["user_id"], ("monitor", "alert"))
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    headers = {
        "Authorization": f"Bearer {key['secret']}",
        "X-Real-IP": "203.0.113.18",
    }
    try:
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/clients/heartbeats",
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "client_type": "detector_client",
                "user_id": "spoofed-user",
                "api_key_id": "spoofed-key",
                "remote_ip": "198.51.100.99",
            },
            headers=headers,
        )

        assert status == 201
        assert "user_id" not in payload["heartbeat"]
        assert "api_key_id" not in payload["heartbeat"]
        assert "remote_ip" not in payload["heartbeat"]

        managed = store.management_heartbeat_snapshot()["heartbeats"][0]
        assert managed["user_id"] == f"seat:{key['account_id']}"
        assert managed["api_key_id"] == key["key_id"]
        assert managed["remote_ip"] == "203.0.113.18"

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/clients",
            headers={"Authorization": f"Bearer {key['secret']}"},
        )
        assert status == 200
        public = payload["clients"]["heartbeats"][0]
        assert "user_id" not in public
        assert "api_key_id" not in public
        assert "remote_ip" not in public
        assert "owner" not in public
        assert "key" not in public
    finally:
        server.stop()


@pytest.mark.parametrize(
    "path",
    ["/api/v1/clients/heartbeats", "/api/heartbeats"],
)
def test_heartbeat_routes_replace_client_time_and_attribution(tmp_path, path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(
        AuthRepository(store._connect), AuthTestResolver(), seat_auth_mode="enforce"
    )
    member = auth.create_user("pilot", "pilot-password-123", role="member")
    key = _create_seat_http_key(auth, member["user_id"], ("monitor",))
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    before = datetime.now(timezone.utc) - timedelta(seconds=1)
    try:
        status, _, _ = authenticated_request(
            f"{server.url}{path}",
            method="POST",
            payload={
                "client_id": f"detector:{path.rsplit('/', 1)[-1]}",
                "seen_at": "2999-01-01T00:00:00+00:00",
                "user_id": "spoofed-user",
                "api_key_id": "spoofed-key",
                "remote_ip": "198.51.100.99",
            },
            headers={
                "Authorization": f"Bearer {key['secret']}",
                "X-Real-IP": "203.0.113.30",
            },
        )

        assert status == 201
        managed = store.management_heartbeat_snapshot()["heartbeats"][0]
        seen_at = datetime.fromisoformat(managed["seen_at"])
        assert before <= seen_at <= datetime.now(timezone.utc) + timedelta(seconds=1)
        assert managed["seen_at"] != "2999-01-01T00:00:00+00:00"
        assert managed["user_id"] == f"seat:{key['account_id']}"
        assert managed["api_key_id"] == key["key_id"]
        assert managed["remote_ip"] == "203.0.113.30"
    finally:
        server.stop()


def test_heartbeat_rejects_cross_user_takeover_and_allows_same_user_new_key(
    tmp_path,
):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(
        AuthRepository(store._connect), AuthTestResolver(), seat_auth_mode="enforce"
    )
    first = auth.create_user("pilot-one", "pilot-password-123", role="member")
    second = auth.create_user("pilot-two", "pilot-password-123", role="member")
    first_key = _create_seat_http_key(auth, first["user_id"], ("monitor",))
    replacement_key = _create_seat_http_key(
        auth, first["user_id"], ("monitor",), first_key["account_id"]
    )
    second_key = _create_seat_http_key(auth, second["user_id"], ("monitor",))
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    client_id = "detector:shared"
    try:
        for key, expected_status in (
            (first_key, 201),
            (second_key, 409),
            (replacement_key, 201),
        ):
            status, _, _ = authenticated_request(
                f"{server.url}/api/v1/clients/heartbeats",
                method="POST",
                payload={"client_id": client_id},
                headers={"Authorization": f"Bearer {key['secret']}"},
            )
            assert status == expected_status

        managed = store.management_heartbeat_snapshot()["heartbeats"][0]
        assert managed["user_id"] == f"seat:{first_key['account_id']}"
        assert managed["api_key_id"] == replacement_key["key_id"]
    finally:
        server.stop()


def test_auth_me_returns_the_status_of_the_signed_in_account(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    auth.create_user("admin", "fixture-admin-password", role="admin")
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        status, headers, login = authenticated_request(
            f"{server.url}/api/v1/auth/login",
            method="POST",
            payload={"username": "admin", "password": "fixture-admin-password"},
        )
        assert status == 200
        status, _, me = authenticated_request(
            f"{server.url}/api/v1/auth/me",
            headers={"Cookie": headers["Set-Cookie"].split(";", 1)[0]},
        )
        assert status == 200
        assert me["user"]["status"] == login["user"]["status"] == "active"
        assert me["user"]["csrf_token"] == login["csrf_token"]
    finally:
        server.stop()
        auth.close()
        store.close()


def test_heartbeat_rejects_browser_session_when_auth_is_enforced(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    auth.create_user("admin", "admin-password-123", role="admin")
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        status, response_headers, payload = authenticated_request(
            f"{server.url}/api/v1/auth/login",
            method="POST",
            payload={"username": "admin", "password": "admin-password-123"},
        )
        assert status == 200
        cookie = response_headers["Set-Cookie"].split(";", 1)[0]
        csrf_token = payload["csrf_token"]

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/clients/heartbeats",
            method="POST",
            payload={"client_id": "browser:invalid"},
            headers={"Cookie": cookie, "X-CSRF-Token": csrf_token},
        )
        assert status == 403
        assert payload["error"] == "desktop API key is required"
        assert store.management_heartbeat_snapshot()["count"] == 0
    finally:
        server.stop()


def test_admin_clients_aggregates_all_key_usage_and_rejects_members(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(
        AuthRepository(store._connect), AuthTestResolver(), seat_auth_mode="enforce"
    )
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    member = auth.create_user("pilot", "pilot-password-123", role="member")
    admin_key = _create_seat_http_key(auth, admin["user_id"], ("alert",))
    member_key = _create_seat_http_key(auth, member["user_id"], ("monitor",))
    unused_key = _create_seat_http_key(
        auth, member["user_id"], ("monitor",), member_key["account_id"]
    )
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    member_headers = {"Authorization": f"Bearer {member_key['secret']}"}
    try:
        for client_id, seen_at, remote_ip in (
            ("detector-client:one", "2999-01-01T00:00:01+00:00", "203.0.113.21"),
            ("alert-client:one", "2999-01-01T00:00:02+00:00", "203.0.113.22"),
        ):
            status, _, _ = authenticated_request(
                f"{server.url}/api/v1/clients/heartbeats",
                method="POST",
                payload={
                    "client_id": client_id,
                    "client_type": client_id.split("-", 1)[0] + "_client",
                    "seen_at": seen_at,
                },
                headers={**member_headers, "X-Real-IP": remote_ip},
            )
            assert status == 201

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/clients",
            headers=member_headers,
        )
        assert status == 403
        assert payload["code"] == "seat_permission_denied"

        status, response_headers, _ = authenticated_request(
            f"{server.url}/api/v1/auth/login",
            method="POST",
            payload={"username": "admin", "password": "admin-password-123"},
        )
        assert status == 200
        admin_session_headers = {
            "Cookie": response_headers["Set-Cookie"].split(";", 1)[0],
        }

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/clients",
            headers=admin_session_headers,
        )
        assert status == 200
        assert set(payload) == {"clients", "keys"}
        assert payload["clients"]["count"] == 2
        assert "items" not in payload["clients"]["summary"]

        clients_by_id = {
            item["client_id"]: item
            for item in payload["clients"]["heartbeats"]
        }
        assert set(clients_by_id) == {
            "alert-client:one",
            "detector-client:one",
        }
        for client in clients_by_id.values():
            assert client["user_id"] == f"seat:{member_key['account_id']}"
            assert client["api_key_id"] == member_key["key_id"]
            assert client["owner"]["username"] == f"seat:{member_key['account_id']}"
            assert client["key"]["name"] == "Seat test key"
        assert clients_by_id["alert-client:one"]["remote_ip"] == "203.0.113.22"
        assert clients_by_id["detector-client:one"]["remote_ip"] == "203.0.113.21"

        usage_by_key = {item["key"]["key_id"]: item for item in payload["keys"]}
        assert set(usage_by_key) == {
            admin_key["key_id"],
            member_key["key_id"],
            unused_key["key_id"],
        }
        usage = usage_by_key[member_key["key_id"]]
        assert usage["owner"]["username"] == f"seat:{member_key['account_id']}"
        assert usage["client_count"] == 2
        assert usage["online_count"] == 2
        assert {item["client_id"] for item in usage["linked_clients"]} == {
            "alert-client:one",
            "detector-client:one",
        }
        assert usage["last_client"]["client_id"] in clients_by_id
        assert usage["last_ip"] in {"203.0.113.21", "203.0.113.22"}
        assert usage_by_key[unused_key["key_id"]]["linked_clients"] == []
        assert usage_by_key[unused_key["key_id"]]["last_client"] is None
    finally:
        server.stop()


def test_browser_session_requires_csrf_and_service_key_is_read_only(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    service_key = auth.create_api_key(
        admin["user_id"], "QQ bot", admin["user_id"], key_type="service_readonly"
    )
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        status, response_headers, payload = authenticated_request(
            f"{server.url}/api/v1/auth/login",
            method="POST",
            payload={"username": "admin", "password": "admin-password-123"},
        )
        assert status == 200
        set_cookie = response_headers["Set-Cookie"]
        assert "HttpOnly" in set_cookie
        assert "Secure" not in set_cookie
        assert "SameSite=Strict" in set_cookie
        cookie = set_cookie.split(";", 1)[0]
        csrf = payload["csrf_token"]

        status, secure_headers, _ = authenticated_request(
            f"{server.url}/api/v1/auth/login",
            method="POST",
            payload={"username": "admin", "password": "admin-password-123"},
            headers={"X-Forwarded-Proto": "https"},
        )
        assert status == 200
        assert "Secure" in secure_headers["Set-Cookie"]

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/users",
            method="POST",
            payload={"username": "member", "password": "member-password-123"},
            headers={"Cookie": cookie},
        )
        assert status == 403
        assert payload["code"] == "invalid_csrf_token"

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/users",
            method="POST",
            payload={"username": "member", "password": "member-password-123"},
            headers={"Cookie": cookie, "X-CSRF-Token": csrf},
        )
        assert status == 201
        assert payload["user"]["username"] == "member"

        service_headers = {"Authorization": f"Bearer {service_key['secret']}"}
        status, _, _ = authenticated_request(
            f"{server.url}/api/v1/bootstrap", headers=service_headers
        )
        assert status == 403
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/auth/me", headers=service_headers
        )
        assert status == 403
        assert payload["code"] == "service_key_scope_denied"
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/clients/heartbeats",
            method="POST",
            payload={"client_id": "bot", "client_type": "bot"},
            headers=service_headers,
        )
        assert status == 403
        assert payload["code"] == "seat_client_key_required"
    finally:
        server.stop()


def test_administrator_can_edit_user_profile_over_http(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    member = auth.create_user("pilot", "pilot-password-123", display_name="原备注")
    admin_session = auth.login("admin", "admin-password-123")
    member_session = auth.login("pilot", "pilot-password-123")
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()

    def session_headers(session):
        return {
            "Cookie": f"{SESSION_COOKIE_NAME}={session['session_token']}",
            "X-CSRF-Token": session["csrf_token"],
        }

    def edit(payload, headers=None):
        return authenticated_request(
            f"{server.url}/api/v1/admin/users/{member['user_id']}/profile",
            method="POST",
            payload=payload,
            headers=headers,
        )

    try:
        profile = {"username": "Scout", "display_name": "新备注"}
        admin_headers = session_headers(admin_session)
        assert edit(profile)[0] == 401
        assert edit(profile, session_headers(member_session))[0] == 403
        status, _, payload = edit(profile, {"Cookie": admin_headers["Cookie"]})
        assert (status, payload["code"]) == (403, "invalid_csrf_token")
        assert edit({**profile, "role": "admin"}, admin_headers)[0] == 400

        status, _, payload = edit({**profile, "username": "ADMIN"}, admin_headers)
        assert (status, payload["code"]) == (409, "username_exists")
        assert auth.repository.user_by_id(member["user_id"])["display_name"] == "原备注"

        status, _, payload = edit(profile, admin_headers)
        assert status == 200
        assert payload["user"] == {**member, **profile, "updated_at": payload["user"]["updated_at"]}
        assert auth.repository.user_by_username("pilot") is None
        assert auth.login("scout", "pilot-password-123")["user"]["user_id"] == member["user_id"]
        assert auth.authenticate_session(member_session["session_token"]).user_id == member["user_id"]
        audit = next(record for record in auth.repository.list_audit() if record["action"] == "user.profile_updated")
        assert audit["actor_user_id"] == admin["user_id"]

        status, _, payload = edit({**profile, "display_name": ""}, admin_headers)
        assert status == 200
        assert payload["user"]["display_name"] == "Scout"
    finally:
        server.stop()


def test_administrator_can_delete_another_user_over_http(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    member = auth.create_user("pilot", "pilot-password-123", role="member")
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        status, response_headers, payload = authenticated_request(
            f"{server.url}/api/v1/auth/login",
            method="POST",
            payload={"username": "admin", "password": "admin-password-123"},
        )
        assert status == 200
        headers = {
            "Cookie": response_headers["Set-Cookie"].split(";", 1)[0],
            "X-CSRF-Token": payload["csrf_token"],
        }

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/users/{member['user_id']}",
            method="DELETE",
            headers=headers,
        )

        assert status == 200
        assert payload == {"ok": True}
        assert auth.repository.user_by_id(member["user_id"]) is None
        assert auth.repository.user_by_id(admin["user_id"]) is not None
    finally:
        server.stop()


def test_api_key_can_be_revoked_enabled_and_permanently_deleted_over_http(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    key = auth.create_api_key(admin["user_id"], "Desktop", admin["user_id"])
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        status, response_headers, payload = authenticated_request(
            f"{server.url}/api/v1/auth/login",
            method="POST",
            payload={"username": "admin", "password": "admin-password-123"},
        )
        assert status == 200
        headers = {
            "Cookie": response_headers["Set-Cookie"].split(";", 1)[0],
            "X-CSRF-Token": payload["csrf_token"],
        }
        key_url = f"{server.url}/api/v1/me/keys/{key['key_id']}"

        assert authenticated_request(key_url, method="DELETE", headers=headers)[0] == 200
        assert auth.repository.api_key_by_id(key["key_id"])["status"] == "revoked"
        assert authenticated_request(
            f"{key_url}/enable", method="POST", headers=headers
        )[0] == 200
        assert auth.repository.api_key_by_id(key["key_id"])["status"] == "active"
        assert authenticated_request(key_url, method="DELETE", headers=headers)[0] == 200
        assert authenticated_request(
            f"{key_url}/record", method="DELETE", headers=headers
        )[0] == 200
        assert auth.repository.api_key_by_id(key["key_id"]) is None
    finally:
        server.stop()


def test_member_session_uses_local_password_and_cannot_access_administrator_routes(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    auth.create_user("pilot", "pilot-password-123", role="member")
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        status, response_headers, payload = authenticated_request(
            f"{server.url}/api/v1/auth/login",
            method="POST",
            payload={"username": "pilot", "password": "pilot-password-123"},
        )
        assert status == 200
        assert "Set-Cookie" in response_headers
        assert payload["user"]["role"] == "member"

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/users",
            headers={"Cookie": response_headers["Set-Cookie"]},
        )
        assert status == 403
        assert payload["code"] == "forbidden"
    finally:
        server.stop()


def test_seat_alert_key_is_scoped_to_bootstrap_and_sse(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(
        AuthRepository(store._connect), AuthTestResolver(), seat_auth_mode="enforce"
    )
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    service_key = _create_seat_http_key(auth, admin["user_id"], ("alert",))
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    headers = {"Authorization": f"Bearer {service_key['secret']}"}
    try:
        status, _, _ = authenticated_request(
            f"{server.url}/api/v1/bootstrap", headers=headers
        )
        assert status == 200

        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/admin/users", headers=headers
        )
        assert status == 403
        assert payload["code"] == "seat_permission_denied"

        status, _, payload = authenticated_request(
            f"{server.url}/api/alerts", headers=headers
        )
        assert status == 403
        assert payload["code"] == "seat_permission_denied"
    finally:
        server.stop()


def test_seat_alert_key_can_read_integration_hostile_systems(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(
        AuthRepository(store._connect), AuthTestResolver(), seat_auth_mode="enforce"
    )
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    service_key = _create_seat_http_key(auth, admin["user_id"], ("alert",))
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    headers = {"Authorization": f"Bearer {service_key['secret']}"}
    try:
        status, _, payload = authenticated_request(
            f"{server.url}/api/v1/integrations/hostile-systems",
            headers=headers,
        )

        assert status == 200
        assert payload["systems"] == []
        assert payload["count"] == 0

        for path, field in (
            ("/api/v1/alert-history", "alerts"),
            ("/api/v1/hostile-waves", "waves"),
        ):
            status, _, history_payload = authenticated_request(
                f"{server.url}{path}",
                headers=headers,
            )
            assert status == 200
            assert history_payload[field] == []
    finally:
        server.stop()


def test_sse_disconnects_after_seat_key_is_revoked(tmp_path):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(
        AuthRepository(store._connect), AuthTestResolver(), seat_auth_mode="enforce"
    )
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    service_key = _create_seat_http_key(auth, admin["user_id"], ("alert",))
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    request = Request(
        f"{server.url}/api/v1/events?timeout=10&heartbeat=0&bootstrap=0",
        headers={"Authorization": f"Bearer {service_key['secret']}"},
    )
    try:
        with urlopen(request, timeout=4) as response:
            while response.readline() not in {b"\n", b"\r\n", b""}:
                pass
            started = time.monotonic()
            auth.repository.revoke_seat_integration_key(
                service_key["key_id"],
                "2026-09-29T00:01:00+00:00",
                "test revocation",
                auth._audit_record(
                    "seat-integration",
                    service_key["key_id"],
                    "seat_key.revoked",
                    {},
                ),
            )
            auth.notify_external_authorization_changed()
            assert response.read() == b""
            assert time.monotonic() - started < 2.5
    finally:
        server.stop()


def test_sse_does_not_revalidate_unchanged_service_key_every_second(
    tmp_path,
    monkeypatch,
):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(
        AuthRepository(store._connect), AuthTestResolver(), seat_auth_mode="enforce"
    )
    admin = auth.create_user("admin", "admin-password-123", role="admin")
    service_key = _create_seat_http_key(auth, admin["user_id"], ("alert",))
    active_checks = 0
    original_check = auth.is_principal_active

    def counted_check(principal):
        nonlocal active_checks
        active_checks += 1
        return original_check(principal)

    monkeypatch.setattr(auth, "is_principal_active", counted_check)
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    request = Request(
        f"{server.url}/api/v1/events?timeout=1.2&heartbeat=0&bootstrap=0",
        headers={"Authorization": f"Bearer {service_key['secret']}"},
    )
    try:
        with urlopen(request, timeout=4) as response:
            assert response.read() == b": connected\n\n"
        assert active_checks == 1
    finally:
        server.stop()


def test_v1_events_resumed_bootstrap_emits_current_snapshot(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, _ = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
            },
        )
        assert status == 201

        query = urlencode(
            {
                "timeout": "0",
                "limit": "5",
                "bootstrap": "1",
                "since": "9999-01-01T00:00:00+00:00",
            }
        )
        status, headers, body = request_text(f"{server.url}/api/v1/events?{query}")

        assert status == 200
        assert headers["Content-Type"].startswith("text/event-stream")
        assert "event: bootstrap" in body
        assert "Alice" in body
        assert "event: alert" not in body
    finally:
        server.stop()


def test_v1_active_alerts_exclude_friendly_classifications(tmp_path):
    class FriendlyScorer:
        def score(self, observation, **kwargs):
            return ThreatEvent(
                event_id=f"evt_{observation.observation_id}",
                system_name=observation.system_name,
                system_id=observation.system_id,
                names=list(observation.names),
                character_ids=list(observation.character_ids),
                score=1,
                level="low",
                evidence=[
                    Evidence(
                        "friendly_standing",
                        1,
                        "Friendly standing 10",
                    )
                ],
                source_observation_id=observation.observation_id,
                created_at=observation.received_at,
                scoring_version="classification.v1",
                classification="white",
                reason="Friendly standing 10",
            )

    store = IntelStore(tmp_path / "intel.json", scorer=FriendlyScorer())
    store.add_observation(
        {
            "system_name": "Tama",
            "names": ["Friendly Pilot"],
            "source": "intel_channel",
            "seen_at": "2026-07-10T01:46:36+00:00",
        }
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, bootstrap_payload = request_json(f"{server.url}/api/v1/bootstrap")
        assert status == 200
        bootstrap = bootstrap_payload["bootstrap"]
        assert bootstrap["alerts"] == []
        assert bootstrap["map"]["summary"]["alert_count"] == 0

        status, alerts = request_json(f"{server.url}/api/v1/alerts")
        assert status == 200
        assert alerts == {"alerts": [], "count": 0}

        status, headers, body = request_text(
            f"{server.url}/api/v1/events?{urlencode({'timeout': '0', 'limit': '5'})}"
        )
        assert status == 200
        assert headers["Content-Type"].startswith("text/event-stream")
        assert "event: alert" not in body
    finally:
        server.stop()


def test_detector_active_alert_classification_precedes_aggregate_icon_count():
    handler = IntelRequestHandler.__new__(IntelRequestHandler)
    base_item = {
        "source": "eve-sentry-detector",
        "target_type": "character",
        "name": "Resolved Pilot",
        "character_id": 101,
        "metadata": {
            "hostile_icon_count": 3,
            "identity_status": "resolved",
        },
    }

    assert not handler._active_alert_is_hostile(
        {"classification": "white"},
        base_item,
    )
    assert handler._active_alert_is_hostile(
        {"classification": "red"},
        base_item,
    )
    assert not handler._active_alert_is_hostile(
        {"classification": ""},
        {
            **base_item,
            "name": "Unresolved OCR Text",
            "metadata": {
                "hostile_icon_count": 3,
                "identity_status": "unresolved",
            },
        },
    )
    assert handler._active_alert_is_hostile(
        {"classification": ""},
        {
            **base_item,
            "target_type": "system",
            "name": "",
            "metadata": {
                "hostile_icon_count": 3,
                "presence_only": True,
            },
        },
    )


def test_v1_alerts_ignores_legacy_active_item_without_source_ids(tmp_path):
    store = IntelStore(tmp_path / "intel.json")
    store.add_observation(
        {
            "system_name": "Tama",
            "names": ["Alice"],
            "source": "intel_channel",
        }
    )
    active = store.list_active_intel()[0]
    active["source_observation_ids"] = None

    class LegacyActiveStore(IntelStore):
        def list_active_intel(self, *args, **kwargs):
            return [active]

    server = IntelHTTPServer(LegacyActiveStore(tmp_path / "legacy.json"), port=0)
    server.store._reports = store._reports
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/v1/alerts")
        assert status == 200
        assert payload["count"] == 0
        assert payload["alerts"] == []
    finally:
        server.stop()


def test_events_stream_sends_keepalive_comments_when_idle(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        status, headers, body = request_text(
            f"{server.url}/api/events?"
            f"{urlencode({'timeout': '0.05', 'heartbeat': '0.01'})}"
        )

        assert status == 200
        assert headers["Content-Type"].startswith("text/event-stream")
        assert ": keepalive" in body
        assert "event: alert" not in body
    finally:
        server.stop()
def test_retired_esi_auth_routes_are_not_exposed(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        for method, path in (
            ("GET", "/api/v1/esi/login"),
            ("POST", "/api/v1/esi/login"),
            ("GET", "/api/v1/esi/session"),
            ("GET", "/api/v1/auth/esi/start"),
            ("GET", "/api/v1/auth/esi/callback?state=retired"),
        ):
            try:
                request_json(f"{server.url}{path}", method=method)
            except HTTPError as exc:
                assert exc.code == 404
            else:
                raise AssertionError(f"retired route still exposed: {method} {path}")
    finally:
        server.stop()


def test_v1_events_durable_cursor_skips_active_report_cursor_resolution(tmp_path):
    class DurableCursorStore(IntelStore):
        def read_active_event_snapshot(self):
            return [], [], 1

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del after_seq, since, limit
            return []

        def resolve_alert_stream_cursor(self, alert_id):
            raise AssertionError(
                f"active report cursor must not be resolved after state cursor: {alert_id}"
            )

    store = DurableCursorStore(tmp_path / "intel.json", systems={}, links=[])
    store._sse_active_event_cache = {
        "lock": threading.RLock(),
        "entry": ActiveEventSnapshot(
            generation=_event_stream_generation(),
            created_at=time.monotonic(),
            state_event_seq=1,
            state=(
                [],
                [
                    {
                        "id": "evt_existing",
                        "system_name": "HB-FSO",
                        "created_at": "2026-09-09T09:55:00+00:00",
                        "score": 100,
                        "level": "critical",
                        "acknowledged": False,
                    }
                ],
                [],
            ),
        ),
    }
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {"timeout": "0.05", "heartbeat": "0.01", "bootstrap": "1"}
        )
        status, _, body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": "state:1"},
        )

        assert status == 200
        assert ": keepalive" in body
        events = sse_events(body)
        assert [event["event"] for event in events] == ["bootstrap", "alert"]
        assert [alert["id"] for alert in events[0]["data"]["alerts"]] == [
            "evt_existing"
        ]
    finally:
        server.stop()


def test_v1_events_reads_active_intel_once_per_refresh(tmp_path):
    class CountingStore(IntelStore):
        def __init__(self, filepath):
            super().__init__(filepath)
            self.active_reads = 0

        def list_active_intel(self, *args, **kwargs):
            self.active_reads += 1
            return super().list_active_intel(*args, **kwargs)

    store = CountingStore(tmp_path / "intel.json")
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        status, _, _ = request_text(
            f"{server.url}/api/v1/events?timeout=0&heartbeat=0&bootstrap=0"
        )

        assert status == 200
        assert store.active_reads == 1
    finally:
        server.stop()


def test_v1_events_reuses_active_alert_snapshot_between_connections(tmp_path):
    class CountingStore(IntelStore):
        def __init__(self, filepath):
            super().__init__(filepath)
            self.report_snapshots = 0

        def _reports_snapshot(self):
            self.report_snapshots += 1
            return super()._reports_snapshot()

    store = CountingStore(tmp_path / "intel.json")
    _record_ocr_snapshot(store,
        {
            "client_id": "detector-client:test",
            "source_instance": "EVE - Pilot",
            "system_name": "S-KSWL",
            "names": ["Enemy"],
            "hostile_icon_count": 1,
        }
    )
    store.report_snapshots = 0
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        for _ in range(2):
            status, _, body = request_text(
                f"{server.url}/api/v1/events?timeout=0&bootstrap=1"
            )
            assert status == 200
            assert ": connected" in body
        assert store.report_snapshots == 1
    finally:
        server.stop()


def test_events_stream_supports_multiple_concurrent_subscribers(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        url = (
            f"{server.url}/api/events?"
            f"{urlencode({'timeout': '0.2', 'heartbeat': '0', 'limit': '5'})}"
        )
        results: dict[str, tuple[int, str] | Exception] = {}
        errors: list[Exception] = []

        def consume(name: str) -> None:
            try:
                status, _, body = request_text(url, timeout=5)
                results[name] = (status, body)
            except Exception as exc:  # pragma: no cover - surfaced by assertions
                results[name] = exc
                errors.append(exc)

        first = threading.Thread(target=consume, args=("first",), daemon=True)
        second = threading.Thread(target=consume, args=("second",), daemon=True)
        first.start()
        second.start()

        time.sleep(0.05)
        _, created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:00:00+00:00",
            },
        )

        first.join(timeout=6)
        second.join(timeout=6)

        assert not errors
        assert "first" in results and "second" in results
        first_status, first_body = results["first"]
        second_status, second_body = results["second"]
        assert first_status == 200
        assert second_status == 200
        assert created["alert"]["id"] in first_body
        assert created["alert"]["id"] in second_body
    finally:
        server.stop()


def test_events_stream_resumes_from_last_event_id(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        _, first_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:00:00+00:00",
                "received_at": "2026-06-29T12:30:00+00:00",
            },
        )
        _, second_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Bob"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:01:00+00:00",
                "received_at": "2026-06-29T12:30:00+00:00",
            },
        )

        status, _, body = request_text(
            f"{server.url}/api/events?{urlencode({'timeout': '0', 'limit': '5'})}",
            headers={"Last-Event-ID": first_created["alert"]["id"]},
        )

        assert status == 200
        assert first_created["alert"]["id"] not in body
        assert second_created["alert"]["id"] in body
    finally:
        server.stop()


def test_events_stream_prefers_last_event_id_over_stale_since(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        _, first_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
            },
        )
        _, second_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Bob"],
                "source": "intel_channel",
            },
        )

        query = urlencode(
            {
                "timeout": "0",
                "limit": "5",
                "since": "2020-01-01T00:00:00+00:00",
            }
        )
        status, _, body = request_text(
            f"{server.url}/api/events?{query}",
            headers={"Last-Event-ID": first_created["alert"]["id"]},
        )

        assert status == 200
        assert first_created["alert"]["id"] not in body
        assert second_created["alert"]["id"] in body
    finally:
        server.stop()


def test_embedded_snapshot_preserves_monitoring_node_transitions(tmp_path):
    class MonitoringNodeStore(IntelStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._heartbeat_snapshots = [
                {
                    "heartbeats": [
                        {
                            "client_id": "detector-1",
                            "client_type": "detector_client",
                            "health_status": "online",
                            "details": {
                                "monitoring": True,
                                "targets": [
                                    {
                                        "client_id": "target-1",
                                        "monitoring": True,
                                        "system_name": "S-KSWL",
                                    }
                                ],
                            },
                        }
                    ]
                },
                {
                    "heartbeats": [
                        {
                            "client_id": "detector-1",
                            "client_type": "detector_client",
                            "health_status": "online",
                            "details": {
                                "monitoring": True,
                                "targets": [
                                    {
                                        "client_id": "target-1",
                                        "monitoring": True,
                                        "system_name": "S-KSWL",
                                        "capture_online": False,
                                    }
                                ],
                            },
                        }
                    ]
                },
            ]

        def heartbeat_snapshot(self):
            return self._heartbeat_snapshots.pop(0)

        def read_active_event_snapshot(self):
            return [], [], 1

    server = IntelHTTPServer(
        MonitoringNodeStore(tmp_path / "intel.json", systems={}, links=[]),
        port=0,
    )
    first = server.build_embedded_event_snapshot()
    second = server.build_embedded_event_snapshot()

    assert first["bootstrap"]["monitoring_node_changes"] == []
    assert second["bootstrap"]["monitoring_node_changes"] == [
        {
            "captured_at": "",
            "change": "offline",
            "character_name": "",
            "client_id": "target-1",
            "health_status": "offline",
            "heartbeat_client_id": "detector-1",
            "hostile_count": 0,
            "node_id": "client:target-1",
            "previous_health_status": "online",
            "presence_state_id": "",
            "presence_version": 0,
            "source_instance": "",
            "system_id": None,
            "system_name": "S-KSWL",
        }
    ]


def test_v1_events_prefers_state_event_id_over_stale_since(tmp_path):
    class DurableSequenceStore(IntelStore):
        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del since
            events = [
                {
                    "seq": seq,
                    "event_key": f"alert.entered:system-{seq}",
                    "event_type": "alert.entered",
                    "entity_key": f"System {seq}",
                    "occurred_at": f"2026-09-08T13:4{seq}:00+00:00",
                    "payload": {
                        "system_name": f"System {seq}",
                        "hostile_count": seq,
                    },
                }
                for seq in (1, 2)
                if seq > after_seq
            ]
            return events[:limit]

    server = IntelHTTPServer(
        DurableSequenceStore(tmp_path / "intel.json", systems={}, links=[]),
        port=0,
    )
    server.start()
    try:
        query = urlencode(
            {
                "timeout": "0",
                "heartbeat": "0",
                "bootstrap": "0",
                "limit": "5",
                "since": "2020-01-01T00:00:00+00:00",
            }
        )
        status, _, body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": "state:1"},
        )
        events = sse_events(body)

        assert status == 200
        assert [event["id"] for event in events] == ["state:2"]
    finally:
        server.stop()


def test_v1_events_state_zero_disables_timestamp_filter(tmp_path):
    class ExplicitZeroStore(IntelStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.since_values = []

        def read_active_event_snapshot(self):
            return [], [], 2

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            self.since_values.append(since)
            if since:
                return []
            event_types = {1: "alert.entered", 2: "alert.cleared"}
            return [
                {
                    "seq": seq,
                    "event_key": f"{event_types[seq]}:old-system:{seq}",
                    "event_type": event_types[seq],
                    "entity_key": "Old System",
                    "occurred_at": f"2026-08-01T00:00:0{seq}+00:00",
                    "payload": {
                        "system_name": "Old System",
                        "hostile_count": 1 if seq == 1 else 0,
                    },
                }
                for seq in (1, 2)
                if seq > after_seq
            ][:limit]

    store = ExplicitZeroStore(tmp_path / "intel.json", systems={}, links=[])
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {
                "timeout": "0",
                "heartbeat": "0",
                "bootstrap": "1",
                "limit": "5",
                "since": "2026-09-09T00:00:00+00:00",
            }
        )
        status, _, body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": "state:0"},
        )
        events = sse_events(body)

        assert status == 200
        assert store.since_values[0] == ""
        assert [event["event"] for event in events] == [
            "alert",
            "safe",
            "bootstrap",
        ]
        assert [event["id"] for event in events] == [
            "state:1",
            "state:2",
            "state:2",
        ]
    finally:
        server.stop()


def test_v1_events_drains_state_pages_through_snapshot_before_bootstrap(tmp_path):
    class PagedStateStore(IntelStore):
        def read_active_event_snapshot(self):
            return (
                [
                    ActiveIntelItem(
                        active_id="presence:detector:hb-fso",
                        source="eve-sentry-detector",
                        source_instance="EVE - Pilot",
                        system_name="HB-FSO",
                        target_type="system",
                        first_seen_at="2026-09-08T13:45:03+00:00",
                        last_seen_at="2026-09-08T13:45:03+00:00",
                        metadata={
                            "client_id": "detector-client:test",
                            "presence_only": True,
                            "hostile_icon_count": 2,
                        },
                    ).to_dict()
                ],
                [],
                3,
            )

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del since
            event_types = {
                1: "alert.entered",
                2: "alert.cleared",
                3: "alert.entered",
            }
            events = [
                {
                    "seq": seq,
                    "event_key": f"{event_types[seq]}:hb-fso:{seq}",
                    "event_type": event_types[seq],
                    "entity_key": "HB-FSO",
                    "occurred_at": f"2026-09-08T13:45:0{seq}+00:00",
                    "payload": {
                        "system_name": "HB-FSO",
                        "hostile_count": 0 if seq == 2 else seq,
                    },
                }
                for seq in (1, 2, 3)
                if seq > after_seq
            ]
            return events[:limit]

    server = IntelHTTPServer(
        PagedStateStore(tmp_path / "intel.json", systems={}, links=[]),
        port=0,
    )
    server.start()
    try:
        query = urlencode(
            {
                "timeout": "0",
                "heartbeat": "0",
                "bootstrap": "1",
                "limit": "1",
            }
        )
        status, _, body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": "state:0"},
        )
        events = sse_events(body)

        assert status == 200
        assert [event["event"] for event in events] == [
            "alert",
            "safe",
            "alert",
            "bootstrap",
        ]
        assert [event["id"] for event in events] == [
            "state:1",
            "state:2",
            "state:3",
            "state:3",
        ]
        assert events[-1]["data"]["active_intel"][0]["system_name"] == "HB-FSO"
    finally:
        server.stop()


def test_v1_events_fresh_bootstrap_skips_retained_state_history(tmp_path):
    class FreshBootstrapStore(IntelStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.event_page_calls = 0

        def read_active_event_snapshot(self):
            return [], [], 37

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del after_seq, since, limit
            self.event_page_calls += 1
            return [
                {
                    "seq": 1,
                    "event_key": "alert.entered:old:1",
                    "event_type": "alert.entered",
                    "entity_key": "Old System",
                    "occurred_at": "2026-08-26T00:00:00+00:00",
                    "payload": {
                        "system_name": "Old System",
                        "hostile_count": 1,
                    },
                }
            ]

    store = FreshBootstrapStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {"timeout": "0", "heartbeat": "0", "bootstrap": "1", "limit": "1"}
        )
        status, _, body = request_text(f"{server.url}/api/v1/events?{query}")
        events = sse_events(body)

        assert status == 200
        assert store.event_page_calls == 0
        assert [event["event"] for event in events] == ["bootstrap"]
        assert events[0]["id"] == "state:37"
    finally:
        server.stop()


def test_v1_events_fresh_bootstrap_continues_after_snapshot_watermark(tmp_path):
    class AdvancingSnapshotStore(IntelStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.snapshot_calls = 0

        def read_active_event_snapshot(self):
            self.snapshot_calls += 1
            if self.snapshot_calls == 1:
                return [], [], 37
            return (
                [
                    ActiveIntelItem(
                        active_id="presence:detector:hb-fso",
                        source="eve-sentry-detector",
                        source_instance="EVE - Pilot",
                        system_name="HB-FSO",
                        target_type="system",
                        first_seen_at="2026-09-08T13:45:03+00:00",
                        last_seen_at="2026-09-08T13:45:03+00:00",
                        metadata={
                            "client_id": "detector-client:test",
                            "presence_only": True,
                            "hostile_icon_count": 1,
                        },
                    ).to_dict()
                ],
                [],
                38,
            )

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del since, limit
            if after_seq >= 38:
                return []
            return [
                {
                    "seq": 38,
                    "event_key": "alert.entered:hb-fso:38",
                    "event_type": "alert.entered",
                    "entity_key": "HB-FSO",
                    "occurred_at": "2026-09-08T13:45:03+00:00",
                    "payload": {
                        "system_name": "HB-FSO",
                        "hostile_count": 1,
                    },
                }
            ]

    store = AdvancingSnapshotStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {
                "timeout": "1.3",
                "heartbeat": "0",
                "bootstrap": "1",
                "limit": "1",
            }
        )
        status, _, body = request_text(f"{server.url}/api/v1/events?{query}")
        events = sse_events(body)

        assert status == 200
        assert [event["event"] for event in events] == [
            "bootstrap",
            "alert",
            "bootstrap",
        ]
        assert [event["id"] for event in events] == [
            "state:37",
            "state:38",
            "state:38",
        ]
    finally:
        server.stop()


def test_v1_events_zero_watermark_keeps_sequence_cursor_in_same_connection(
    tmp_path,
):
    class ZeroWatermarkStore(IntelStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.snapshot_calls = 0
            self.since_values = []

        def read_active_event_snapshot(self):
            self.snapshot_calls += 1
            if self.snapshot_calls == 1:
                return (
                    [
                        ActiveIntelItem(
                            active_id="presence:detector:hb-fso",
                            source="eve-sentry-detector",
                            source_instance="EVE - Pilot",
                            system_name="HB-FSO",
                            target_type="system",
                            first_seen_at="2026-09-09T00:00:00+00:00",
                            last_seen_at="2026-09-09T00:00:00+00:00",
                            metadata={
                                "client_id": "detector-client:test",
                                "presence_only": True,
                                "hostile_icon_count": 1,
                            },
                        ).to_dict()
                    ],
                    [],
                    0,
                )
            return [], [], 2

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            self.since_values.append(since)
            if since or self.snapshot_calls < 2:
                return []
            event_types = {1: "alert.entered", 2: "alert.cleared"}
            return [
                {
                    "seq": seq,
                    "event_key": f"{event_types[seq]}:hb-fso:{seq}",
                    "event_type": event_types[seq],
                    "entity_key": "HB-FSO",
                    "occurred_at": f"2026-08-01T00:00:0{seq}+00:00",
                    "payload": {
                        "system_name": "HB-FSO",
                        "hostile_count": 1 if seq == 1 else 0,
                    },
                }
                for seq in (1, 2)
                if seq > after_seq
            ][:limit]

    store = ZeroWatermarkStore(tmp_path / "intel.json", systems={}, links=[])
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {
                "timeout": "1.3",
                "heartbeat": "0",
                "bootstrap": "0",
                "limit": "5",
            }
        )
        status, _, body = request_text(f"{server.url}/api/v1/events?{query}")
        events = sse_events(body)

        assert status == 200
        assert store.snapshot_calls >= 2
        assert len(store.since_values) >= 2
        assert store.since_values[:2] == ["", ""]
        assert [event["event"] for event in events] == [
            "alert",
            "alert",
            "safe",
        ]
        assert events[0]["id"].startswith("presence_")
        assert [event["id"] for event in events[1:]] == ["state:1", "state:2"]
    finally:
        server.stop()


def test_v1_events_restores_native_eventsource_state_cursor_after_presence(
    tmp_path,
):
    class SnapshotStore(IntelStore):
        def read_active_event_snapshot(self):
            return (
                [
                    ActiveIntelItem(
                        active_id="presence:detector:hb-fso",
                        source="eve-sentry-detector",
                        source_instance="EVE - Pilot",
                        system_name="HB-FSO",
                        target_type="system",
                        first_seen_at="2026-09-08T13:45:03+00:00",
                        last_seen_at="2026-09-08T13:45:03+00:00",
                        metadata={
                            "client_id": "detector-client:test",
                            "presence_only": True,
                            "hostile_icon_count": 1,
                        },
                    ).to_dict()
                ],
                [],
                5,
            )

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del after_seq, since, limit
            return []

    server = IntelHTTPServer(
        SnapshotStore(tmp_path / "intel.json", systems={}, links=[]),
        port=0,
    )
    server.start()
    try:
        query = urlencode(
            {"timeout": "0", "heartbeat": "0", "bootstrap": "1", "limit": "5"}
        )
        status, _, body = request_text(f"{server.url}/api/v1/events?{query}")
        events = sse_events(body)

        assert status == 200
        assert [event["event"] for event in events] == ["bootstrap", "alert"]
        assert events[0]["id"] == "state:5"
        assert events[1]["id"].startswith("presence_")
        assert body.endswith("id: state:5\n\n")
    finally:
        server.stop()


def test_v1_events_without_bootstrap_restores_existing_state_cursor(tmp_path):
    class SnapshotStore(IntelStore):
        def read_active_event_snapshot(self):
            return (
                [
                    ActiveIntelItem(
                        active_id="presence:detector:hb-fso",
                        source="eve-sentry-detector",
                        source_instance="EVE - Pilot",
                        system_name="HB-FSO",
                        target_type="system",
                        first_seen_at="2026-09-08T13:45:03+00:00",
                        last_seen_at="2026-09-08T13:45:03+00:00",
                        metadata={
                            "client_id": "detector-client:test",
                            "presence_only": True,
                            "hostile_icon_count": 1,
                        },
                    ).to_dict()
                ],
                [],
                5,
            )

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del after_seq, since, limit
            return []

    server = IntelHTTPServer(
        SnapshotStore(tmp_path / "intel.json", systems={}, links=[]),
        port=0,
    )
    server.start()
    try:
        query = urlencode(
            {"timeout": "0", "heartbeat": "0", "bootstrap": "0", "limit": "5"}
        )
        status, _, body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": "state:5"},
        )

        assert status == 200
        assert [event["event"] for event in sse_events(body)] == ["alert"]
        assert body.endswith("id: state:5\n\n")
    finally:
        server.stop()


def test_v1_events_database_bootstraps_keep_state_watermark_after_presence(tmp_path):
    class RefreshingSnapshotStore(IntelStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.snapshot_calls = 0

        def read_active_event_snapshot(self):
            self.snapshot_calls += 1
            active_items = []
            if self.snapshot_calls == 1:
                active_items = [
                    ActiveIntelItem(
                        active_id="presence:detector:hb-fso",
                        source="eve-sentry-detector",
                        source_instance="EVE - Pilot",
                        system_name="HB-FSO",
                        target_type="system",
                        first_seen_at="2026-09-08T13:45:03+00:00",
                        last_seen_at="2026-09-08T13:45:03+00:00",
                        metadata={
                            "client_id": "detector-client:test",
                            "presence_only": True,
                            "hostile_icon_count": 2,
                        },
                    ).to_dict()
                ]
            return active_items, [], 5

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del after_seq, since, limit
            return []

    store = RefreshingSnapshotStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {
                "timeout": "1.3",
                "heartbeat": "0",
                "bootstrap": "1",
                "limit": "5",
            }
        )
        status, _, body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": "state:0"},
        )
        events = sse_events(body)
        bootstraps = [event for event in events if event["event"] == "bootstrap"]

        assert status == 200
        assert store.snapshot_calls >= 2
        assert [event["id"] for event in bootstraps] == ["state:5", "state:5"]
        assert any(
            event["event"] == "alert" and event["id"].startswith("presence_")
            for event in events
        )
    finally:
        server.stop()


def test_events_stream_resume_drains_more_than_one_page(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        _, first_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Base"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:00:00+00:00",
                "received_at": "2026-06-29T12:00:00+00:00",
            },
        )
        expected_ids = []
        for index in range(51):
            _, created = request_json(
                f"{server.url}/api/observations",
                method="POST",
                payload={
                    "system_name": "Tama",
                    "names": [f"Pilot {index:02d}"],
                    "source": "intel_channel",
                    "seen_at": f"2026-06-29T12:00:{index + 1:02d}+00:00",
                    "received_at": f"2026-06-29T12:00:{index + 1:02d}+00:00",
                },
            )
            expected_ids.append(created["alert"]["id"])

        query = urlencode({"timeout": "0", "limit": "50", "bootstrap": "0"})
        _, _, first_body = request_text(
            f"{server.url}/api/events?{query}",
            headers={"Last-Event-ID": first_created["alert"]["id"]},
        )
        first_events = [
            event for event in sse_events(first_body) if event.get("event") == "alert"
        ]
        _, _, second_body = request_text(
            f"{server.url}/api/events?{query}",
            headers={"Last-Event-ID": first_events[-1]["id"]},
        )
        second_events = [
            event for event in sse_events(second_body) if event.get("event") == "alert"
        ]

        assert [event["id"] for event in first_events] == expected_ids[:50]
        assert [event["id"] for event in second_events] == expected_ids[50:]
    finally:
        server.stop()


def test_events_stream_resume_drains_same_timestamp_page(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        _, baseline = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Base"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:29:59+00:00",
                "received_at": "2026-06-29T12:29:59+00:00",
            },
        )
        created_ids = []
        for index in range(51):
            _, created = request_json(
                f"{server.url}/api/observations",
                method="POST",
                payload={
                    "system_name": "Tama",
                    "names": [f"Pilot {index:02d}"],
                    "source": "intel_channel",
                    "seen_at": "2026-06-29T12:30:00+00:00",
                    "received_at": "2026-06-29T12:30:00+00:00",
                },
            )
            created_ids.append(created["alert"]["id"])

        query = urlencode({"timeout": "0", "limit": "50", "bootstrap": "0"})
        _, _, first_body = request_text(
            f"{server.url}/api/events?{query}",
            headers={"Last-Event-ID": baseline["alert"]["id"]},
        )
        first_events = [
            event for event in sse_events(first_body) if event.get("event") == "alert"
        ]
        _, _, second_body = request_text(
            f"{server.url}/api/events?{query}",
            headers={"Last-Event-ID": first_events[-1]["id"]},
        )
        second_events = [
            event for event in sse_events(second_body) if event.get("event") == "alert"
        ]

        assert [event["id"] for event in first_events] == created_ids[:50]
        assert [event["id"] for event in second_events] == created_ids[50:]
    finally:
        server.stop()


def test_v1_events_resume_keeps_bootstrap_before_multi_page_backlog(tmp_path):
    reinforcement_names = [f"Reinforcement {index:02d}" for index in range(51)]
    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        resolver=HostileTestResolver(["Base Pilot", *reinforcement_names]),
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        snapshot_url = f"{server.url}/api/v1/ocr/snapshot"
        _post_hostile_presence(
            server.url,
            client_id="detector-client:test",
            source_instance="EVE - Test",
            system_name="S-KSWL",
            hostile_count=1,
            seen_at="2026-06-29T12:00:00+00:00",
        )
        request_json(
            snapshot_url,
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "source_instance": "EVE - Test",
                "system_name": "S-KSWL",
                "seen_at": "2026-06-29T12:00:00+00:00",
                "names": ["Base Pilot"],
                "hostile_icon_count": 1,
            },
        )
        assert store.wait_for_esi_idle(timeout=2)
        baseline_id = store.list_alerts(limit=1)[0]["id"]
        _post_hostile_presence(
            server.url,
            client_id="detector-client:test",
            source_instance="EVE - Test",
            system_name="S-KSWL",
            hostile_count=52,
            seen_at="2026-06-29T12:01:00+00:00",
        )
        request_json(
            snapshot_url,
            method="POST",
            payload={
                "client_id": "detector-client:test",
                "source_instance": "EVE - Test",
                "system_name": "S-KSWL",
                "seen_at": "2026-06-29T12:01:00+00:00",
                "names": ["Base Pilot", *reinforcement_names],
                "hostile_icon_count": 52,
            },
        )
        assert store.wait_for_esi_idle(timeout=2)
        expected_ids = {
            alert["id"] for alert in store.list_alerts() if alert["id"] != baseline_id
        }

        query = urlencode({"timeout": "0", "limit": "50", "bootstrap": "1"})
        _, _, first_body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": baseline_id},
        )
        first_stream = sse_events(first_body)
        first_bootstrap = next(
            event for event in first_stream if event.get("event") == "bootstrap"
        )
        first_alerts = [
            event for event in first_stream if event.get("event") == "alert"
        ]
        _, _, second_body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": first_alerts[-1]["id"]},
        )
        second_alerts = [
            event for event in sse_events(second_body) if event.get("event") == "alert"
        ]

        assert first_bootstrap["id"] == baseline_id
        assert len(first_alerts) == 50
        assert len(second_alerts) == 1
        assert {event["id"] for event in first_alerts + second_alerts} == expected_ids
    finally:
        server.stop()


def test_v1_events_timestamp_cursor_keeps_bootstrap_before_backlog(tmp_path):
    names = [f"Hostile {index:02d}" for index in range(51)]
    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        resolver=HostileTestResolver(names),
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        _post_hostile_presence(
            server.url,
            client_id="detector-client:timestamp",
            source_instance="EVE - Timestamp",
            system_name="S-KSWL",
            hostile_count=len(names),
            seen_at="2026-06-29T12:01:00+00:00",
        )
        request_json(
            f"{server.url}/api/v1/ocr/snapshot",
            method="POST",
            payload={
                "client_id": "detector-client:timestamp",
                "source_instance": "EVE - Timestamp",
                "system_name": "S-KSWL",
                "seen_at": "2026-06-29T12:01:00+00:00",
                "names": names,
                "hostile_icon_count": len(names),
            },
        )
        assert store.wait_for_esi_idle(timeout=2)
        timestamp_cursor = "2026-06-29T00:00:00+00:00"
        query = urlencode({"timeout": "0", "limit": "50", "bootstrap": "1"})

        _, _, header_body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": timestamp_cursor},
        )
        header_events = sse_events(header_body)
        header_bootstrap = next(
            event for event in header_events if event.get("event") == "bootstrap"
        )
        header_alerts = [
            event for event in header_events if event.get("event") == "alert"
        ]
        _, _, since_body = request_text(
            f"{server.url}/api/v1/events?{query}&"
            f"{urlencode({'since': timestamp_cursor})}"
        )
        since_bootstrap = next(
            event
            for event in sse_events(since_body)
            if event.get("event") == "bootstrap"
        )
        _, _, remainder_body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": header_alerts[-1]["id"]},
        )
        remainder_alerts = [
            event
            for event in sse_events(remainder_body)
            if event.get("event") == "alert"
        ]

        assert header_bootstrap["id"] == timestamp_cursor
        assert since_bootstrap["id"] == timestamp_cursor
        assert len(header_alerts) == 51
        assert header_alerts[0]["id"].startswith("presence_")
        assert len(remainder_alerts) == 1
    finally:
        server.stop()


def test_v1_events_report_page_does_not_hide_presence_alert(tmp_path):
    names = [f"Hostile {index:02d}" for index in range(50)]
    store = IntelStore(
        tmp_path / "intel.json",
        systems={},
        links=[],
        resolver=HostileTestResolver(names),
        scorer=ScoringEngine(cooldown_seconds=0),
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        _post_hostile_presence(
            server.url,
            client_id="detector-client:reports",
            source_instance="EVE - Reports",
            system_name="S-KSWL",
            hostile_count=len(names),
            seen_at="2026-08-07T10:01:00+00:00",
        )
        request_json(
            f"{server.url}/api/v1/ocr/snapshot",
            method="POST",
            payload={
                "client_id": "detector-client:reports",
                "source_instance": "EVE - Reports",
                "system_name": "S-KSWL",
                "seen_at": "2026-08-07T10:01:00+00:00",
                "names": names,
                "hostile_icon_count": len(names),
            },
        )
        assert store.wait_for_esi_idle(timeout=2)

        query = urlencode({"timeout": "0", "limit": "50", "bootstrap": "0"})
        _, _, body = request_text(f"{server.url}/api/v1/events?{query}")
        alerts = [
            event for event in sse_events(body) if event.get("event") == "alert"
        ]

        assert len(alerts) == 51
        assert sum(event["id"].startswith("presence_") for event in alerts) == 1
    finally:
        server.stop()


def test_v1_events_presence_cursor_skips_report_cursor_lookup(tmp_path):
    store = IntelStore(tmp_path / "intel.json", systems={}, links=[])

    def fail_report_cursor_lookup(_alert_id):
        raise AssertionError("presence cursor must not scan persisted reports")

    store.resolve_alert_stream_cursor = fail_report_cursor_lookup
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode({"timeout": "0", "limit": "5", "bootstrap": "1"})
        status, _, body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": "presence_deadbeef"},
        )

        assert status == 200
        assert body.startswith(": connected\n\n")
        assert any(
            event.get("event") == "bootstrap" for event in sse_events(body)
        )
    finally:
        server.stop()


def test_v1_events_presence_only_bootstrap_skips_hot_report_snapshot(tmp_path):
    store = IntelStore(tmp_path / "intel.json", systems={}, links=[])
    store.record_hostile_presence(
        {
            "client_id": "detector-client:presence-only",
            "source_instance": "EVE - Presence Only",
            "system_name": "Tama",
            "hostile_icon_count": 2,
            "seen_at": "2026-08-07T10:00:00+00:00",
        }
    )

    def fail_hot_report_snapshot():
        raise AssertionError("presence-only bootstrap must not scan hot reports")

    store._reports_snapshot = fail_hot_report_snapshot
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode({"timeout": "0", "limit": "5", "bootstrap": "1"})
        status, _, body = request_text(f"{server.url}/api/v1/events?{query}")

        assert status == 200
        events = sse_events(body)
        assert any(event.get("event") == "bootstrap" for event in events)
        assert any(
            event.get("event") == "alert"
            and event.get("id", "").startswith("presence_")
            for event in events
        )
    finally:
        server.stop()


def test_cached_active_event_state_does_not_wait_on_slow_builder(tmp_path):
    store = IntelStore(tmp_path / "intel.json", systems={}, links=[])
    cached_state = ([{"id": "active-1"}], [{"id": "alert-1"}], [])
    lock = threading.Lock()
    store._sse_active_event_cache = {
        "lock": lock,
        "entry": ActiveEventSnapshot(-1, 0.0, 0, cached_state),
    }
    lock.acquire()
    handler = object.__new__(IntelRequestHandler)
    started = time.monotonic()
    try:
        result = handler._cached_active_event_state(store)
    finally:
        lock.release()

    assert time.monotonic() - started < 0.5
    assert result == cached_state


def test_cached_active_event_snapshot_marks_lock_free_state_not_ready(tmp_path):
    store = IntelStore(tmp_path / "intel.json", systems={}, links=[])
    cached_state = ([{"id": "active-old"}], [], [])
    lock = threading.Lock()
    store._sse_active_event_cache = {
        "lock": lock,
        "entry": ActiveEventSnapshot(-1, time.monotonic(), 41, cached_state),
    }
    lock.acquire()
    handler = object.__new__(IntelRequestHandler)
    try:
        result = handler._cached_active_event_snapshot(store)
    finally:
        lock.release()

    assert result[:3] == cached_state
    assert result[3:] == (41, False)


def test_database_active_snapshot_ignores_live_same_id_alert_cache(tmp_path):
    store = IntelStore(tmp_path / "intel.json", systems={}, links=[])
    observation = store.add_observation(
        {
            "source": "intel_channel",
            "source_instance": "wc.Venal",
            "system_name": "S-KSWL",
            "names": ["Alice"],
            "raw_text": "Scout: S-KSWL Alice",
            "metadata": {"hostile_count": 1, "sender": "Scout"},
            "seen_at": "2099-09-08T13:45:03+00:00",
        }
    )
    report = next(
        item
        for item in store._reports_snapshot()
        if item.report_id == observation.observation_id
    )
    active_items = store.list_active_intel()
    store._alert_cache[report.report_id] = ThreatEvent(
        event_id="evt_poisoned",
        system_name="Poisoned System",
        names=["Mallory"],
        score=100,
        level="critical",
        evidence=[],
        source_observation_id=report.report_id,
        created_at=report.received_at,
        classification="red",
    )
    persisted_calls = []

    def persisted_alert(snapshot_report, *, snapshot_only=False):
        persisted_calls.append(snapshot_report.report_id)
        assert snapshot_only is True
        return ThreatEvent.from_observation(snapshot_report.to_observation())

    store._alert_from_persisted_report = persisted_alert
    handler = object.__new__(IntelRequestHandler)

    _, alerts, _ = handler._build_active_event_state(
        store,
        active_items=active_items,
        reports=[report],
    )

    assert persisted_calls == [report.report_id]
    assert len(alerts) == 1
    assert alerts[0]["system_name"] == "S-KSWL"
    assert alerts[0]["names"] == ["Alice"]


def test_required_active_snapshot_waiter_reuses_slow_completed_build(tmp_path):
    build_started = threading.Event()
    release_build = threading.Event()
    build_calls = 0

    class SlowSnapshotStore(IntelStore):
        def read_active_event_snapshot(self):
            nonlocal build_calls
            build_calls += 1
            build_started.set()
            assert release_build.wait(timeout=3.0)
            return [], [], 7

    store = SlowSnapshotStore(tmp_path / "intel.json", systems={}, links=[])
    handler = object.__new__(IntelRequestHandler)
    results = []
    errors = []

    def read_snapshot():
        try:
            results.append(
                handler._cached_active_event_snapshot(
                    store,
                    minimum_state_event_seq=7,
                )
            )
        except Exception as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    first = threading.Thread(target=read_snapshot)
    second = threading.Thread(target=read_snapshot)
    first.start()
    assert build_started.wait(timeout=1.0)
    # Cross the one-second cache TTL while the first builder owns the lock.
    # A waiter must evaluate freshness after acquiring the lock, not against
    # the timestamp it captured before waiting.
    time.sleep(1.05)
    second.start()
    time.sleep(0.05)
    release_build.set()
    first.join(timeout=2.0)
    second.join(timeout=2.0)

    assert not first.is_alive()
    assert not second.is_alive()
    assert errors == []
    assert build_calls == 1
    assert len(results) == 2
    assert all(result[3:] == (7, True) for result in results)


def test_v1_events_skips_bootstrap_while_cold_snapshot_is_busy(tmp_path):
    store = IntelStore(tmp_path / "intel.json", systems={}, links=[])
    cache_lock = threading.Lock()
    store._sse_active_event_cache = {
        "lock": cache_lock,
        "entry": None,
    }
    cache_lock.acquire()
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {"timeout": "0", "heartbeat": "0", "bootstrap": "1", "limit": "5"}
        )
        status, _, body = request_text(f"{server.url}/api/v1/events?{query}")

        assert status == 200
        assert sse_events(body) == []
    finally:
        cache_lock.release()
        server.stop()


def test_v1_events_rejects_bootstrap_older_than_client_state_cursor(tmp_path):
    class OlderSnapshotStore(IntelStore):
        def read_active_event_snapshot(self):
            return [], [], 1

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del after_seq, since, limit
            return []

    server = IntelHTTPServer(
        OlderSnapshotStore(tmp_path / "intel.json", systems={}, links=[]),
        port=0,
    )
    server.start()
    try:
        query = urlencode(
            {"timeout": "0", "heartbeat": "0", "bootstrap": "1", "limit": "5"}
        )
        status, _, body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": "state:2"},
        )

        assert status == 200
        assert sse_events(body) == []
    finally:
        server.stop()


def test_v1_events_bootstrap_uses_database_snapshot_not_future_memory(tmp_path):
    class DatabaseSnapshotStore(IntelStore):
        def read_active_event_snapshot(self):
            return [], [], 1

        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del after_seq, since, limit
            return []

    store = DatabaseSnapshotStore(tmp_path / "intel.json", systems={}, links=[])
    store._active_intel["future-memory-state"] = ActiveIntelItem(
        active_id="presence:detector:hb-fso",
        source="eve-sentry-detector",
        source_instance="EVE - Pilot",
        system_name="HB-FSO",
        target_type="system",
        first_seen_at="2026-09-08T13:45:03+00:00",
        last_seen_at="2026-09-08T13:45:03+00:00",
        metadata={
            "client_id": "detector-client:test",
            "presence_only": True,
            "hostile_icon_count": 2,
        },
    )
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {"timeout": "0", "heartbeat": "0", "bootstrap": "1", "limit": "5"}
        )
        status, _, body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": "state:1"},
        )
        events = sse_events(body)

        assert status == 200
        assert [event["event"] for event in events] == ["bootstrap"]
        assert events[0]["id"] == "state:1"
        assert events[0]["data"]["active_intel"] == []
    finally:
        server.stop()


def test_v1_events_refreshes_bootstrap_after_durable_clear(tmp_path):
    class DurableClearStore(IntelStore):
        def list_intel_event_page(self, *, after_seq=0, since="", limit=50):
            del since, limit
            if after_seq >= 1:
                return []
            return [
                {
                    "seq": 1,
                    "event_key": "alert.cleared:hb-fso:test",
                    "event_type": "alert.cleared",
                    "entity_key": "HB-FSO",
                    "occurred_at": "2026-09-08T13:45:37+00:00",
                    "payload": {
                        "system_name": "HB-FSO",
                        "hostile_count": 0,
                    },
                }
            ]

    store = DurableClearStore(tmp_path / "intel.json", systems={}, links=[])
    stale_item = {
        "active_id": "presence:detector:hb-fso",
        "source": "eve-sentry-detector",
        "source_instance": "EVE - Pilot",
        "system_name": "HB-FSO",
        "active": True,
        "metadata": {
            "client_id": "detector-client:test",
            "presence_only": True,
            "hostile_icon_count": 1,
        },
    }
    store._sse_active_event_cache = {
        "lock": threading.RLock(),
        "entry": ActiveEventSnapshot(
            _event_stream_generation(), time.monotonic(), 0,
            ([stale_item], [], []),
        ),
    }
    server = IntelHTTPServer(store, port=0)
    server.start()
    try:
        query = urlencode(
            {"timeout": "0", "heartbeat": "0", "bootstrap": "1", "limit": "5"}
        )
        status, _, body = request_text(
            f"{server.url}/api/v1/events?{query}",
            headers={"Last-Event-ID": "state:0"},
        )
        events = sse_events(body)

        assert status == 200
        assert [event["event"] for event in events] == ["safe", "bootstrap"]
        assert events[-1]["data"]["active_intel"] == []
    finally:
        server.stop()


def test_v1_events_bootstrap_id_is_resumable_alert_cursor(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        _, first_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
            },
        )

        query = urlencode({"timeout": "0", "limit": "5", "bootstrap": "1"})
        status, _, body = request_text(f"{server.url}/api/v1/events?{query}")
        assert status == 200
        first_events = sse_events(body)
        bootstrap_event = next(
            event for event in first_events if event.get("event") == "bootstrap"
        )
        assert bootstrap_event["id"] == first_created["alert"]["id"]

        resume_query = urlencode(
            {
                "timeout": "0",
                "limit": "5",
                "since": "2020-01-01T00:00:00+00:00",
            }
        )
        status, _, resumed_body = request_text(
            f"{server.url}/api/v1/events?{resume_query}",
            headers={"Last-Event-ID": bootstrap_event["id"]},
        )
        assert status == 200
        assert [
            event for event in sse_events(resumed_body) if event.get("event") == "alert"
        ] == []
        assert first_created["alert"]["id"] not in {
            event.get("id")
            for event in sse_events(resumed_body)
            if event.get("event") == "alert"
        }
    finally:
        server.stop()


def test_events_stream_since_parameter_remains_exclusive(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        _, first_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:00:00+00:00",
                "received_at": "2026-06-29T12:00:00+00:00",
            },
        )
        _, second_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Bob"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:01:00+00:00",
                "received_at": "2026-06-29T12:01:00+00:00",
            },
        )

        query = urlencode(
            {
                "timeout": "0",
                "limit": "5",
                "since": first_created["alert"]["created_at"],
            }
        )
        status, _, body = request_text(f"{server.url}/api/events?{query}")

        assert status == 200
        assert first_created["alert"]["id"] not in body
        assert second_created["alert"]["id"] in body
    finally:
        server.stop()


def test_json_server_restart_preserves_event_resume(tmp_path):
    data_path = tmp_path / "intel.json"
    first_server = IntelHTTPServer(
        IntelStore(data_path, systems={}, links=[]),
        port=0,
    )
    first_server.start()
    try:
        _, first_created = request_json(
            f"{first_server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:00:00+00:00",
                "received_at": "2026-06-29T12:30:00+00:00",
            },
        )
        first_alert_id = first_created["alert"]["id"]

    finally:
        first_server.stop()

    second_server = IntelHTTPServer(
        IntelStore(data_path, systems={}, links=[]),
        port=0,
    )
    second_server.start()
    try:
        _, second_created = request_json(
            f"{second_server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Bob"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:01:00+00:00",
                "received_at": first_created["alert"]["created_at"],
            },
        )
        second_alert_id = second_created["alert"]["id"]

        status, _, body = request_text(
            f"{second_server.url}/api/events?"
            f"{urlencode({'timeout': '0', 'limit': '5'})}",
            headers={"Last-Event-ID": first_alert_id},
        )

        assert status == 200
        assert first_alert_id not in body
        assert second_alert_id in body
    finally:
        second_server.stop()


def test_events_stream_applies_alert_filters(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        _, low_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Scout"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:00:00+00:00",
            },
        )
        _, medium_created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "local_ocr",
                "seen_at": "2026-06-29T12:01:00+00:00",
            },
        )

        status, _, body = request_text(
            f"{server.url}/api/events?"
            f"{urlencode({'timeout': '0', 'min_level': 'medium'})}"
        )

        assert status == 200
        assert medium_created["alert"]["id"] in body
        assert low_created["alert"]["id"] not in body
    finally:
        server.stop()


def test_config_api_updates_scoring_rules_and_clears_cached_alerts(tmp_path):
    config_store = IntelConfigStore(tmp_path / "intel_config.json")
    store = IntelStore(
        tmp_path / "intel.json",
        scorer=config_store.build_scorer(),
    )
    server = IntelHTTPServer(store, port=0, config_store=config_store)
    server.start()
    try:
        status, created = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
            },
        )
        assert status == 201
        assert created["alert"] is None

        status, updated = request_json(
            f"{server.url}/api/config",
            method="PUT",
            payload={"blacklist": ["Alice"], "cooldown_seconds": 0},
        )
        assert status == 200
        assert updated["config"]["blacklist"] == ["Alice"]
        assert updated["config"]["schema_version"] == "scoring_config.v1"
        assert updated["config"]["scoring_version"] == CLASSIFICATION_VERSION
        assert any(
            item["type"] == "blacklist_match"
            for item in updated["config"]["evidence_rules"]
        )

        status, alerts = request_json(f"{server.url}/api/alerts")
        assert status == 200
        assert alerts["count"] == 1
        assert alerts["alerts"][0]["classification"] == "red"

        status, classified = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Tama",
                "names": ["Alice"],
                "source": "intel_channel",
                "seen_at": "2026-06-29T12:01:00+00:00",
            },
        )
        assert status == 201
        assert classified["alert"]["classification"] == "red"
        assert classified["alert"]["scoring_version"] == CLASSIFICATION_VERSION

        status, observations = request_json(f"{server.url}/api/observations")
        assert status == 200
        assert observations["count"] == 2

        status, v1_observations = request_json(f"{server.url}/api/v1/observations")
        assert status == 200
        assert v1_observations["count"] == 2

        status, bootstrap_payload = request_json(f"{server.url}/api/v1/bootstrap")
        assert status == 200
        bootstrap = bootstrap_payload["bootstrap"]
        assert len(bootstrap["reports"]) == 2
        assert len(bootstrap["observations"]) == 2
        assert bootstrap["alerts"] == []

        status, config = request_json(f"{server.url}/api/config")
        assert status == 200
        assert config["config"]["blacklist"] == ["Alice"]
    finally:
        server.stop()


def test_config_api_rejects_invalid_payload(tmp_path):
    config_store = IntelConfigStore(tmp_path / "intel_config.json")
    server = IntelHTTPServer(
        IntelStore(tmp_path / "intel.json", scorer=config_store.build_scorer()),
        port=0,
        config_store=config_store,
    )
    server.start()
    try:
        try:
            request_json(
                f"{server.url}/api/config",
                method="PUT",
                payload={"cooldown_seconds": -1},
            )
        except HTTPError as exc:
            assert exc.code == 400
            payload = json.loads(exc.read().decode("utf-8"))
            assert "cooldown_seconds" in payload["error"]
        else:
            raise AssertionError("expected HTTP 400")
    finally:
        server.stop()


def test_config_api_invalidates_identity_cache_namespaces(tmp_path):
    cache = EsiCache(tmp_path / "esi_cache.json")
    cache.set("character:101", {"character_id": 101}, ttl_seconds=3600)
    cache.set("corporation:202", {"corporation_id": 202}, ttl_seconds=3600)
    cache.set("alliance:303", {"alliance_id": 303}, ttl_seconds=3600)
    cache.set("name:Alice", {"id": 101}, ttl_seconds=3600)
    resolver = EsiResolver(client=SimpleNamespace(), cache=cache)
    config_store = IntelConfigStore(tmp_path / "intel_config.json")
    store = IntelStore(
        tmp_path / "intel.json",
        resolver=resolver,
        scorer=config_store.build_scorer(),
    )
    server = IntelHTTPServer(store, port=0, config_store=config_store)
    server.start()
    try:
        status, _payload = request_json(
            f"{server.url}/api/config",
            method="PUT",
            payload={"friendly_corporation_ids": [202]},
        )
        assert status == 200
        assert cache.get("character:101") is None
        assert cache.get("corporation:202") is None
        assert cache.get("alliance:303") is None
        assert cache.get("name:Alice") == {"id": 101}
    finally:
        server.stop()


def test_map_config_api_updates_active_topology(tmp_path):
    map_config_store = MapConfigStore(tmp_path / "intel_map.json")
    server = IntelHTTPServer(
        IntelStore(tmp_path / "intel.json"),
        port=0,
        map_config_store=map_config_store,
    )
    server.start()
    try:
        status, updated = request_json(
            f"{server.url}/api/map/config",
            method="PUT",
            payload={
                "source": "manual",
                "layout_mode": "manual",
                "systems": [
                    {
                        "system_id": 30002813,
                        "name": "Tama",
                        "x": 100,
                        "y": 120,
                        "region": "The Citadel",
                        "security": 0.3,
                    },
                    {
                        "system_id": 30002819,
                        "name": "Kedama",
                        "x": 180,
                        "y": 180,
                        "region": "The Citadel",
                        "security": 0.2,
                    },
                ],
                "links": [{"from": "Tama", "to": "Kedama"}],
            },
        )
        assert status == 200
        assert updated["map"]["source"] == "manual"
        assert updated["counts"] == {"systems": 2, "links": 1}

        status, payload = request_json(f"{server.url}/api/systems")
        assert status == 200
        assert {item["name"] for item in payload["systems"]} == {"Tama", "Kedama"}
        assert payload["links"] == [{"from": "Tama", "to": "Kedama"}]

        status, report = request_json(
            f"{server.url}/api/observations",
            method="POST",
            payload={
                "system_name": "Jita",
                "names": ["Alice"],
                "source": "intel_channel",
                "raw_text": "Jita Alice",
                "seen_at": "2099-06-29T12:00:00+00:00",
            },
        )
        assert status == 201
        assert report["observation"]["system_name"] == "Jita"

        status, payload = request_json(f"{server.url}/api/systems")
        assert status == 200
        assert {item["name"] for item in payload["systems"]} == {"Tama", "Kedama"}

        status, health = request_json(f"{server.url}/api/health")
        assert status == 200
        assert health["health"]["map"]["enabled"] is True
        assert health["health"]["map"]["source"] == "manual"
        assert health["health"]["map"]["system_count"] == 2
    finally:
        server.stop()


def test_v1_map_filters_nodes_to_configured_topology(tmp_path):
    map_config_store = MapConfigStore(tmp_path / "intel_map.json")
    map_config_store.update(
        {
            "source": "manual",
            "layout_mode": "manual",
            "systems": [
                {
                    "system_id": 30002813,
                    "name": "Tama",
                    "x": 100,
                    "y": 120,
                    "region": "The Citadel",
                    "security": 0.3,
                },
                {
                    "system_id": 30002819,
                    "name": "Kedama",
                    "x": 180,
                    "y": 180,
                    "region": "The Citadel",
                    "security": 0.2,
                },
            ],
            "links": [{"from": "Tama", "to": "Kedama"}],
        }
    )
    store = IntelStore(
        tmp_path / "intel.json",
        systems={
            "Tama": StarSystem("Tama", 100, 120, "The Citadel", 0.3, 30002813),
            "Kedama": StarSystem(
                "Kedama",
                180,
                180,
                "The Citadel",
                0.2,
                30002819,
            ),
            "Jita": StarSystem("Jita", 240, 180, "The Forge", 0.9, 30000142),
        },
        links=[("Tama", "Kedama"), ("Kedama", "Jita")],
    )
    server = IntelHTTPServer(
        store,
        port=0,
        map_config_store=map_config_store,
    )
    server.start()
    try:
        status, payload = request_json(f"{server.url}/api/v1/map")
        assert status == 200
        assert {item["name"] for item in payload["map"]["systems"]} == {
            "Tama",
            "Kedama",
        }
        assert payload["map"]["links"] == [{"from": "Tama", "to": "Kedama"}]

        status, payload = request_json(f"{server.url}/api/v1/bootstrap")
        assert status == 200
        assert {item["name"] for item in payload["bootstrap"]["map"]["systems"]} == {
            "Tama",
            "Kedama",
        }
    finally:
        server.stop()


def test_map_refresh_api_imports_sde_topology(tmp_path):
    sde_root = tmp_path / "sde"
    write_sde_fixture(sde_root)
    map_config_store = MapConfigStore(tmp_path / "intel_map.json")
    server = IntelHTTPServer(
        IntelStore(tmp_path / "intel.json"),
        port=0,
        map_config_store=map_config_store,
    )
    server.start()
    try:
        status, refreshed = request_json(
            f"{server.url}/api/map/refresh",
            method="POST",
            payload={
                "source": "sde",
                "sde_path": str(sde_root),
                "region_ids": [10000033],
            },
        )
        assert status == 200
        assert refreshed["map"]["source"] == "sde"
        assert refreshed["counts"] == {"systems": 2, "links": 1}

        status, systems = request_json(f"{server.url}/api/systems")
        assert status == 200
        assert {item["name"] for item in systems["systems"]} == {"Tama", "Kedama"}
        assert systems["links"] == [{"from": "Tama", "to": "Kedama"}]

        status, config = request_json(f"{server.url}/api/map/config")
        assert status == 200
        assert config["map"]["sde_path"] == str(sde_root)
        assert config["map"]["last_refreshed_at"]
    finally:
        server.stop()


def test_invalid_post_returns_400(tmp_path):
    server = IntelHTTPServer(IntelStore(tmp_path / "intel.json"), port=0)
    server.start()
    try:
        try:
            request_json(
                f"{server.url}/api/intel",
                method="POST",
                payload={"system": "Tama", "names": []},
            )
        except HTTPError as exc:
            assert exc.code == 400
            payload = json.loads(exc.read().decode("utf-8"))
            assert "names" in payload["error"]
        else:
            raise AssertionError("expected HTTP 400")
    finally:
        server.stop()



def test_admin_can_copy_current_standalone_key_after_restart(tmp_path):
    from app.server.__main__ import _build_auth_service, build_arg_parser

    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    old_service = AuthService(repository, None, local_client_keys_enabled=True)
    old_service.ensure_bootstrap_admin("operator", "fixture-admin-password")
    member = old_service.create_user("pilot", "fixture-member-password", role="member")
    user_id = member["user_id"]
    old = old_service.create_api_key(user_id, "Monitor", user_id, key_type="local_client")
    old_service.close()
    args = build_arg_parser().parse_args([
        "--edition", "standalone", "--auth-mode", "enforce",
        "--config", str(tmp_path / "intel_config.json"),
    ])
    auth = _build_auth_service(args, store, None)
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()

    def login(username, password):
        status, headers, body = authenticated_request(f"{server.url}/api/v1/auth/login", "POST", {
            "username": username, "password": password,
        })
        assert status == 200
        return {"Cookie": headers["Set-Cookie"].split(";", 1)[0], "X-CSRF-Token": body["csrf_token"]}

    def copy_url():
        return f"{server.url}/api/v1/admin/users/{user_id}/keys/copy"

    try:
        admin = login("operator", "fixture-admin-password")
        member_session = login("pilot", "fixture-member-password")
        assert authenticated_request(copy_url(), "POST")[0] == 401
        assert authenticated_request(copy_url(), "POST", headers=member_session)[0] == 403
        assert authenticated_request(copy_url(), "POST", headers={"Cookie": admin["Cookie"]})[0] == 403
        status, _, body = authenticated_request(copy_url(), "POST", headers=admin)
        assert status == 409 and body["code"] == "local_client_key_copy_pending"

        credential = {"Authorization": f"Bearer {old['secret']}"}
        assert authenticated_request(f"{server.url}/api/v1/auth/me", headers=credential)[0] == 200
        server.stop()
        auth.close()
        auth = _build_auth_service(args, store, None)
        server = IntelHTTPServer(store, port=0, auth_service=auth)
        server.start()

        assert authenticated_request(copy_url(), "POST", headers=credential)[0] == 403
        status, headers, body = authenticated_request(copy_url(), "POST", headers=admin)
        assert status == 200 and headers["Cache-Control"] == "no-store"
        assert body["secret"] == old["secret"]
        assert repository.api_key_by_id(old["key_id"])["secret_ciphertext"] != old["secret"]
        status, _, listed = authenticated_request(f"{server.url}/api/v1/admin/users", headers=admin)
        assert status == 200 and old["secret"] not in json.dumps(listed)
        assert "secret_ciphertext" not in json.dumps(listed)
        assert any(row["action"] == "api_key.copied" for row in repository.list_audit())

        status, _, rotated = authenticated_request(
            f"{server.url}/api/v1/admin/users/{user_id}/keys", "POST",
            {"name": "Monitor", "replace_key_id": old["key_id"]}, admin,
        )
        assert status == 201
        status, _, body = authenticated_request(copy_url(), "POST", headers=admin)
        assert status == 200 and body["secret"] == rotated["key"]["secret"]
        assert authenticated_request(f"{server.url}/api/v1/auth/me", headers=credential)[0] == 401
    finally:
        server.stop()
        auth.close()
        store.close()


def test_create_standalone_user_automatically_issues_copyable_key(tmp_path):
    from app.server.seat_token_vault import SecretCipher

    store = AuthTestStore(tmp_path / "intel.json")
    repository = AuthRepository(store._connect)
    auth = AuthService(
        repository, None, local_client_keys_enabled=True,
        device_key_cipher=SecretCipher(tmp_path / "device-keys.key"),
    )
    auth.ensure_bootstrap_admin("operator", "fixture-admin-password")
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    base = f"{server.url}/api/v1"
    try:
        status, headers, login = authenticated_request(f"{base}/auth/login", "POST", {
            "username": "operator", "password": "fixture-admin-password",
        })
        assert status == 200
        admin = {"Cookie": headers["Set-Cookie"].split(";", 1)[0], "X-CSRF-Token": login["csrf_token"]}
        new_user = {"username": "new-pilot", "role": "member"}
        status, _, created = authenticated_request(f"{base}/admin/users", "POST", new_user, admin)
        assert status == 201
        user_id = created["user"]["user_id"]
        active_keys = auth.list_api_keys(user_id)
        assert [(key["key_type"], key["status"]) for key in active_keys] == [("local_client", "active")]

        status, headers, copied = authenticated_request(
            f"{base}/admin/users/{user_id}/keys/copy", "POST", headers=admin,
        )
        assert status == 200 and headers["Cache-Control"] == "no-store"
        assert copied["secret"] not in json.dumps(created)
        assert auth.authenticate_api_key(copied["secret"]).user_id == user_id
        assert authenticated_request(f"{base}/admin/users", "POST", new_user, admin)[0] == 409
        assert {key["key_id"] for key in auth.list_api_keys(user_id)} == {active_keys[0]["key_id"]}
        assert auth.authenticate_api_key(copied["secret"]).api_key_id == active_keys[0]["key_id"]
    finally:
        server.stop()
        auth.close()
        store.close()
