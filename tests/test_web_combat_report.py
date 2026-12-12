"""Web report projections for public Tranquility killmails."""

import asyncio
import json
import zipfile
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.combat_analysis.domain import AnalysisReport, PilotShipMetric
from app.combat_analysis.sde import SDELocalization, build_sde_index
from app.combat_analysis.service import CollectedAnalysis
from app.combat_analysis.web_report import WebZKillClient, build_web_report

NOW = datetime(2026, 12, 12, 12, tzinfo=UTC)


def mail(identifier, size=1, *, age=0, loss=False, items=None):
    attackers = [{"character_id": 100 + i} for i in range(size)]
    if loss:
        attackers = [{"character_id": 200}]
    return WebZKillClient._parse_killmail({
        "killmail_id": identifier,
        "killmail_time": (NOW - timedelta(days=age)).isoformat(),
        "solar_system_id": 30000142,
        "victim": {"character_id": 100 if loss else 200, "ship_type_id": 587, "items": items},
        "attackers": attackers + [attackers[0], {"corporation_id": 1}],
    })


def project(mails, metadata=None):
    report = AnalysisReport(
        request_id="test", requested_count=1, resolved_count=1, generated_at=NOW,
        pilot_ships=[PilotShipMetric(id=587, name="Rifter")],
    )
    esi = SimpleNamespace(sde=SimpleNamespace(type_info=lambda t: (str(t), "", 0, "", "", metadata[t])))
    result = asyncio.run(build_web_report(CollectedAnalysis(report, mails, {}, []), 100, esi))
    assert not report.fleet_size_windows
    return result.model_dump(mode="json")


def test_web_buckets_cover_all_edges_deduplicate_and_only_count_attacking_pilots():
    mails = [mail(i, n) for i, n in enumerate([1, 2, 5, 6, 15, 16, 50, 51])]
    report = project(mails + [mails[0], mail(100, loss=True), mail(101, age=91)])
    for window in report["fleet_size_windows"]:
        assert window["sample_count"] == 8
        assert window["average_size"] == 18.2
        assert window["median_size"] == 10.5
        assert [row["count"] for row in window["buckets"]] == [1, 2, 2, 2, 1]
        assert sum(row["share"] for row in window["buckets"]) == 1


def test_time_windows_and_empty_samples():
    mails = [mail(i, age=8) for i in range(30)]
    result = project(mails + [mail(31, age=30), mail(32, age=90), mail(33, loss=True)])
    latest, week, month, quarter = result["fleet_size_windows"]
    assert [w["sample_count"] for w in (latest, week, month, quarter)] == [29, 0, 31, 32]
    assert week["median_size"] is week["average_size"] is None
    assert all(bucket["share"] == 0 for bucket in week["buckets"])


def test_latest_own_fit_excludes_cargo_loaded_charges_and_other_pilots():
    items = [
        {"flag": 27, "item_type_id": 1, "quantity_destroyed": 1},
        {"flag": 28, "item_type_id": 1, "quantity_dropped": 1},
        {"flag": 27, "item_type_id": 2, "quantity_dropped": 13},
        {"flag": 5, "item_type_id": 3, "quantity_dropped": 2},
        {"flag": 92, "item_type_id": 4, "quantity_destroyed": 1},
        {"flag": 87, "item_type_id": 5, "quantity_dropped": 2, "quantity_destroyed": 1},
        {"flag": 125, "item_type_id": 6, "quantity_destroyed": 1},
        None, {}, {"flag": [], "item_type_id": 7},
    ]
    mails = [mail(2, loss=True, age=1, items=items), mail(1, loss=True, age=2), mail(3, items=items)]
    result = project(mails, {1: 7, 2: 8, 4: 7, 5: 18, 6: 32})
    fit = result["pilot_ships"][0]["last_fit"]
    assert fit["killmail_id"] == 2 and not fit["partial"]
    assert [(s["slot"], m["type_id"], m["quantity"]) for s in fit["slots"] for m in s["modules"]] == [
        ("高槽", 1, 2), ("改装件", 4, 1), ("子系统", 6, 1), ("无人机", 5, 3),
    ]
    assert project([mails[-1]])["pilot_ships"][0]["last_fit"] is None
    assert project(mails + [mail(4, loss=True)])["pilot_ships"][0]["last_fit"] is None


def test_import_current_named_sde_ids_alongside_legacy_keys(tmp_path):
    archive = tmp_path / "test.zip"
    index = tmp_path / "sde.sqlite3"
    with zipfile.ZipFile(archive, "w") as z:
        for name, item in {
            "groups": {"groupID": 14, "categoryID": 7},
            "types": {"typeID": 45, "groupID": 14, "name": {"zh": "模块"}},
            "mapRegions": {"_key": 13},
            "mapSolarSystems": {"solarSystemID": 42, "regionID": 13, "name": {"zh": "星系"}},
        }.items():
            z.writestr(name + ".jsonl", json.dumps(item))
    build_sde_index(archive, index, "test")
    sde = SDELocalization(index)
    try:
        assert sde.type_info(45)[0] == "模块"
        assert sde.type_info(45)[5] == 7
        assert sde.solar_system_name(42) == "星系"
    finally:
        sde.close()


def test_without_sde_unknown_modules_are_not_invented_and_partial_fit_is_marked():
    calls = []

    async def fetch_ship_types(ids):
        calls.append(ids)

    esi = SimpleNamespace(
        sde=None, fetch_ship_types=fetch_ship_types,
        cached_ship_types=lambda ids: {
            41: SimpleNamespace(name="Resolved", category_id=7),
            42: SimpleNamespace(name="Charge", category_id=8),
        },
    )
    report = AnalysisReport(
        request_id="partial", requested_count=1, resolved_count=1, generated_at=NOW,
        pilot_ships=[PilotShipMetric(id=587, name="Rifter")],
    )
    items = [{"flag": 27, "item_type_id": i, "quantity_destroyed": 1} for i in (41, 42, 43)]
    result = asyncio.run(build_web_report(
        CollectedAnalysis(report, [mail(4, loss=True, items=items)], {}, []), 100, esi,
    ))
    assert calls == [[41, 42, 43]]
    fit = result.pilot_ships[0].last_fit
    assert fit.partial
    assert [item.name for group in fit.slots for item in group.modules] == ["Resolved"]
