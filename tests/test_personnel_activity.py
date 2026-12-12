"""Personnel activity is measured in profiles, independently of cache and queue size."""

import pytest

from app.esi.personnel_activity import PAGE_SIZE
from app.esi.personnel_archive import IdentityUpdate
from app.esi.personnel_policy import DAY, personnel_tier
from app.esi.personnel_runtime import PersonnelRuntime
from app.server.http_server import IntelHTTPServer
from tests.test_http_server import authenticated_request
from tests.test_personnel_archive import archive_factory  # noqa: F401
from tests.test_personnel_settings import settings_service  # noqa: F401

NOW = 50 * DAY


def test_counts_match_refresh_tiers_including_names_and_exact_cutoffs(archive_factory):
    archive = archive_factory()
    runtime = PersonnelRuntime(archive, None, now=lambda: NOW)
    assert archive.statistics(NOW)["activity_counts"] == [0] * 5
    ages = [40 * DAY, 3 * DAY, 0, DAY, DAY + 1, 7 * DAY, 7 * DAY + 1, 30 * DAY, 30 * DAY + 1]
    expected = {tier: set() for tier in range(1, 6)}
    for cid, age in enumerate(ages, start=1):
        archive.save_identity(IdentityUpdate(cid, f"Pilot {cid}", NOW, NOW - age))
        expected[personnel_tier(now=NOW, last_seen_at=NOW - age, active=cid <= 2)].add(cid)
    runtime.set_active([(1, "Other", NOW), (None, "PILOT 2", NOW), (None, "Unknown", NOW)])
    stats = archive.statistics(NOW, sample=runtime._activity_sample())
    assert stats["profiles"] == sum(stats["activity_counts"]) == len(ages)
    assert stats["activity_counts"] == [2, 2, 2, 2, 1]
    for tier, ids in expected.items():
        result = runtime.activity_page(tier)
        assert result["next_cursor"] is None
        assert {item["character_id"] for item in result["items"]} == ids
        assert all(set(item) == {"character_id", "name", "last_seen_at"} for item in result["items"])
    runtime.set_active([])
    assert runtime.activity_page(1)["items"] == []
    assert runtime.snapshot()["hot_profiles"] == 0


def test_activity_http_is_admin_only_and_pages_equal_timestamps(settings_service, archive_factory):
    _, store, auth = settings_service
    auth.create_user("activity-admin", "admin-password-123", role="admin")
    auth.create_user("activity-member", "member-password-123", role="member")

    def headers(role):
        login = auth.login(f"activity-{role}", f"{role}-password-123", "127.0.0.1")
        return {"Cookie": f"eve_sentry_session={login['session_token']}"}

    admin = headers("admin")
    server = IntelHTTPServer(store, port=0, auth_service=auth)
    server.start()
    url = server.url + "/api/v1/admin/personnel-activity"
    try:
        assert authenticated_request(url + "?tier=2")[0] == 401
        assert authenticated_request(url + "?tier=2", headers=headers("member"))[0] == 403
        assert authenticated_request(url + "?tier=2", headers=admin)[0] == 409
        runtime = PersonnelRuntime(archive_factory(), None, now=lambda: NOW)
        store._personnel_runtime = runtime
        for query in ("", "tier=0", "tier=6", "tier=1&tier=2", "tier=3&cursor=nan,5",
                      "tier=2&cursor=1,0", "tier=1&cursor=bad", "tier=1&limit=3000"):
            assert authenticated_request(url + "?" + query, headers=admin)[0] == 400
        for cid in range(1, PAGE_SIZE + 2):
            runtime.archive.save_identity(IdentityUpdate(cid, f"Member {cid}", NOW, NOW))
        status, _, data = authenticated_request(url + "?tier=2", headers=admin)
        assert status == 200
        assert [item["character_id"] for item in data["items"]] == list(range(PAGE_SIZE + 1, 1, -1))
        status, _, rest = authenticated_request(url + "?tier=2&cursor=" + data["next_cursor"], headers=admin)
        assert status == 200
        assert rest == {"items": [{"character_id": 1, "name": "Member 1", "last_seen_at": NOW}], "next_cursor": None}
    finally:
        server.stop()
