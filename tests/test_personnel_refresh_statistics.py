"""Affiliation coverage uses durable per-pilot timestamps, not job or request counts."""

# ruff: noqa: F811 -- pytest injects the shared archive_factory fixture by name.

from app.esi.personnel_archive import AffiliationUpdate, IdentityUpdate
from app.esi.personnel_policy import AFFILIATION_TTL, DAY
from app.esi.personnel_runtime import PersonnelRuntime
from tests.test_personnel_archive import archive_factory  # noqa: F401
from tests.test_personnel_runtime import Client

NOW = 50 * DAY


def test_affiliation_sample_separates_coverage_from_job_counts(archive_factory):
    archive = archive_factory()
    assert archive.statistics(NOW)["affiliation_refresh"] == {
        "sampled_at": NOW, "pending": 0, "last_minute": 0, "last_at": None, "next_due_at": None,
    }
    for cid in range(1, 8):
        archive.save_identity(IdentityUpdate(cid, f"Pilot {cid}", NOW, NOW - cid * DAY))
    # Pilot 1 has no affiliation. Boundary expiry and future timestamps are not fresh.
    archive.save_affiliation(AffiliationUpdate(2, 10, NOW - AFFILIATION_TTL))
    archive.save_affiliation(AffiliationUpdate(3, 10, NOW - 100, expires_at=NOW))
    archive.save_affiliation(AffiliationUpdate(4, 10, NOW + 1))
    archive.save_affiliation(AffiliationUpdate(5, 10, NOW - 60))
    archive.save_affiliation(AffiliationUpdate(6, 10, NOW - 59))
    archive.save_affiliation(AffiliationUpdate(6, 11, NOW - 10))
    archive.save_affiliation(AffiliationUpdate(7, 10, NOW))
    archive.request_refresh("identity", 1, priority=1, due_at=NOW - 30)
    archive.request_refresh("affiliation", 2, priority=2, due_at=NOW + 15)
    stats = archive.statistics(NOW)
    assert stats["profiles"] == 7
    assert stats["affiliation_refresh"] == {
        "sampled_at": NOW, "pending": 4, "last_minute": 2, "last_at": NOW, "next_due_at": NOW + 15,
    }


def test_idle_archive_refreshes_again_when_due_and_rate_decays(archive_factory):
    archive = archive_factory()
    clock = [NOW]
    runtime = PersonnelRuntime(archive, Client(), now=lambda: clock[0])
    for cid in (1, 2):
        archive.save_identity(IdentityUpdate(cid, f"Pilot {cid}", NOW, NOW - 31 * DAY))
    runtime.maintenance()
    assert archive.statistics(NOW)["affiliation_refresh"]["pending"] == 2
    assert runtime.run_batch("affiliation", realtime=False) == 2
    refresh = archive.statistics(NOW)["affiliation_refresh"]
    assert refresh["pending"] == 0
    assert refresh["last_minute"] == 2
    assert refresh["next_due_at"] == NOW + AFFILIATION_TTL
    clock[0] += 60
    assert archive.statistics(clock[0])["affiliation_refresh"]["last_minute"] == 0
    assert runtime.run_batch("affiliation", realtime=False) == 0
    clock[0] = refresh["next_due_at"]
    assert archive.statistics(clock[0])["affiliation_refresh"]["pending"] == 2
    assert runtime.run_batch("affiliation", realtime=False) == 2
    assert archive.statistics(clock[0])["affiliation_refresh"]["last_at"] == clock[0]
