"""Report retrieval through the authenticated Web Console API."""

import json
from collections import Counter
from datetime import UTC, datetime

import httpx

from app.server import combat_analysis_http
from app.server.auth import AuthService
from app.server.auth_store import AuthRepository
from app.server.http_server import IntelHTTPServer
from tests.auth_test_store import AuthTestStore

PATH = "/api/v1/me/combat-analysis"


def test_web_combat_analysis_requires_browser_session_and_returns_shared_report(tmp_path, monkeypatch):
    store = AuthTestStore(tmp_path / "intel.json")
    auth = AuthService(AuthRepository(store._connect), None, enforce_requests=False)
    member = auth.create_user("pilot", "local-test-password-123", role="member")
    key = auth.create_api_key(member["user_id"], "Test key", member["user_id"])
    monkeypatch.setattr(combat_analysis_http, "_reports", combat_analysis_http.OrderedDict())
    monkeypatch.setattr(combat_analysis_http, "_next_query_at", 0)
    requests = Counter()
    real_async_client = httpx.AsyncClient

    def upstream(request):
        path = request.url.path
        requests[path] += 1
        killmail = {
            "killmail_id": 42,
            "killmail_time": datetime.now(UTC).isoformat(),
            "solar_system_id": 30000142,
            "victim": {"character_id": 200, "ship_type_id": 587},
            "attackers": [
                {"character_id": 100, "ship_type_id": 587, "final_blow": True},
            ],
            "zkb": {"solo": True, "totalValue": 1000000},
        }
        if path.endswith("/universe/ids/"):
            data = {"characters": [{"id": 100, "name": "Sample Pilot"}]}
        elif path.endswith("/characters/100/"):
            data = {"corporation_id": 2000}
        elif path.endswith("/universe/names/"):
            names = {2000: "Sample Corp", 587: "Rifter"}
            data = [{"id": entity_id, "name": names[entity_id]} for entity_id in json.loads(request.content)
                    if entity_id in names]
        elif path.endswith("/corporations/2000/"):
            data = {"name": "Sample Corp"}
        elif path.endswith("/universe/types/587/"):
            return httpx.Response(404, json={"error": "type details temporarily unavailable"})
        elif path == "/api/kills/characterID/100/":
            data = [killmail]
        elif path == "/api/losses/characterID/100/":
            data = []
        elif path == "/api/stats/characterID/100/":
            data = {"shipsDestroyed": 1}
        elif path.startswith("/api/related/"):
            data = {}
        else:
            raise AssertionError(path)
        return httpx.Response(200, json=data)

    monkeypatch.setattr(
        combat_analysis_http.httpx, "AsyncClient",
        lambda **options: real_async_client(transport=httpx.MockTransport(upstream), **options),
    )
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    try:
        with httpx.Client(base_url=server.url, timeout=35, trust_env=False) as client:
            query = {"character_name": "Sample Pilot"}
            assert client.post(PATH, json=query).status_code == 401
            denied = client.post(PATH, json=query, headers={"Authorization": f"Bearer {key['secret']}"})
            assert denied.status_code == 403
            login = client.post(
                "/api/v1/auth/login",
                json={"username": "pilot", "password": "local-test-password-123"},
            )
            assert login.status_code == 200
            assert client.post(PATH, json=query).json()["code"] == "invalid_csrf_token"
            headers = {"X-CSRF-Token": login.json()["csrf_token"]}
            bad = client.post(PATH, json={"character_name": " "}, headers=headers)
            assert bad.status_code == 400
            assert not requests
            response = client.post(PATH, json=query, headers=headers)
            assert response.status_code == 200, response.text
            assert response.json()["partial"] is False
            report = response.json()["report"]
            assert report["profiles"][0]["name"] == "Sample Pilot"
            assert report["profiles"][0]["corporation_name"] == "Sample Corp"
            assert report["profiles"][0]["kill_count"] == 1
            assert report["data_events"] == 1
            assert report["recent_engagements"][0]["solar_system_id"] == 30000142
            assert report["pilot_ships"][0]["name"] == "Rifter"
            assert report["pilot_ships"][0]["last_fit"] is None
            latest = report["fleet_size_windows"][0]
            assert [bucket["count"] for bucket in latest["buckets"]] == [1, 0, 0, 0, 0]
            assert latest["average_size"] == latest["median_size"] == 1
            assert client.post(PATH, json={"character_name": "sample pilot"}, headers=headers).json()["report"] == report
            assert requests["/api/kills/characterID/100/"] == 1
            assert requests["/api/stats/characterID/100/"] == 0
            assert not any(path.startswith("/api/related/") for path in requests)
    finally:
        server.stop()
