"""Monitoring map boundaries, persistence and wire compatibility regressions."""

import io
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.server.http_server import IntelHTTPServer, IntelRequestHandler, _monitoring_target_state
from app.server.intel_store import IntelStore
from app.server.map_config import MapConfigStore
from app.server.map_settings import update_settings, restore_monitoring_config, settings_path
from app.server.monitoring_scope import MonitoringScope, current_scope, scoped_heartbeat

SYSTEMS = [
    {"name": "A", "system_id": 1, "region_id": 10, "region": "One", "x": 1, "y": 2, "security": -0.5},
    {"name": "B", "system_id": 2, "region_id": 10, "region": "One", "x": 3, "y": 4, "security": -0.07},
    {"name": "C", "system_id": 3, "region_id": 20, "region": "Two", "x": 5, "y": 6, "security": 0.0},
]


@pytest.mark.parametrize("region_filter", [True, False])
def test_raw_security_admission_is_independent_of_region_selection(tmp_path, region_filter):
    from app.server.map_settings import install_scope, settings_payload

    systems = [
        {**SYSTEMS[0], "system_id": index, "name": name, "security": status}
        for index, (name, status) in enumerate([
            ("High", 0.45), ("Low", 0.000001), ("NoStatus", None),
            ("Zero", 0.0), ("Negative", -0.03),
        ], start=10)
    ]
    config = MapConfigStore(tmp_path / "map.json")
    config.update({"sde_path": "fixture"})
    store = IntelStore(tmp_path / "intel.json")
    all_systems = systems + SYSTEMS
    with patch("app.server.map_settings.catalogue", return_value=(all_systems, [])):
        payload = selection(enabled=region_filter, system_ids=[])
        for forbidden in [10, 11, 12]:
            with pytest.raises(ValueError, match="零安"):
                update_settings(config, store, {**payload, "system_ids": [forbidden]})
        update_settings(config, store, payload)
        assert {s["id"] for s in settings_payload(config)["systems"]}.isdisjoint({10, 11, 12})
        # Reinstall from persisted configuration to cover older clients and restarts.
        install_scope(store, config)
        scope = current_scope(store)
        for row in systems[:3]:
            assert not scope.allows(row["name"])
            assert not scope.allows("", row["system_id"])
            result = store.record_hostile_presence({"client_id": "node", "system_name": row["name"], "hostile_icon_count": 3})
            assert result["ignored"] and result["accepted"] is False
        assert scope.allows("Zero", 13)
        assert scope.allows("Negative", 14)
        assert not scope.allows("Unclassified")
        assert scope.allows("C", 3) is (not region_filter)
        wire = scope.to_dict()
        assert wire["enabled"] is region_filter and wire["security_policy"] == "verified_nullsec"
        if not region_filter:
            assert wire["systems"] == []


def test_topology_route_includes_static_out_of_scope_gate_only(configured):
    from tests.test_http_server import authenticated_request

    config, store = configured
    config.update({"sde_path": "fixture"})
    bridge = {**SYSTEMS[1], "security": 0.25, "hostile_count": 5, "client_id": "private"}
    links = [{"from": "A", "to": "B"}, {"from": "B", "to": "C"}]
    with patch("app.server.map_settings.catalogue", return_value=([SYSTEMS[0], bridge, SYSTEMS[2]], links)):
        update_settings(config, store, selection())
        server = IntelHTTPServer(store, port=0, map_config_store=config)
        server.start()
        try:
            status, _, response = authenticated_request(f"{server.url}/api/v1/map?view=topology")
            assert status == 200
            topology = response["map"]
            assert topology["schema_version"] == "static_topology.v1"
            assert {node["name"] for node in topology["systems"]} == {"A", "B", "C"}
            assert topology["links"] == links
            assert all(set(node) == {"system_id", "region", "name", "x", "y", "security"} for node in topology["systems"])
            _, _, scoped = authenticated_request(f"{server.url}/api/v1/map")
            assert {node["name"] for node in scoped["map"]["systems"]} == {"A", "C"}
            assert not current_scope(store).allows("B", 2)
        finally:
            server.stop()


def test_offline_cached_map_verifies_only_known_security(tmp_path):
    from app.server.map_settings import install_scope, static_topology

    config = MapConfigStore(tmp_path / "cached.json")
    config.update({"source": "manual", "systems": [
        SYSTEMS[0], {**SYSTEMS[1], "security": None}, {**SYSTEMS[2], "security": 0.01},
    ], "links": [{"from": "A", "to": "B"}]})
    store = IntelStore(tmp_path / "intel.json")
    install_scope(store, config, map_data=config.build_map())
    assert current_scope(store).allows("A", 1)
    assert not current_scope(store).allows("B", 2)
    assert not current_scope(store).allows("C", 3)
    assert not current_scope(store).allows("missing")
    assert static_topology(config)["links"] == [{"from": "A", "to": "B"}]


def test_legacy_region_configuration_uses_current_sde_classification(tmp_path):
    from app.server.map_settings import install_scope

    config = MapConfigStore(tmp_path / "legacy.json")
    config.update({"source": "manual", "sde_path": "local-fixture", "systems": SYSTEMS})
    config._config["monitoring_enabled"] = True
    store = IntelStore(tmp_path / "intel.json")
    current_sde = [{**SYSTEMS[0], "security": 0.4}, *SYSTEMS[1:]]
    with patch("app.server.map_settings.catalogue", return_value=(current_sde, [])):
        install_scope(store, config, map_data=config.build_map())
    assert not current_scope(store).allows("A", 1)
    assert current_scope(store).allows("B", 2)


def test_official_plane_keeps_equal_axis_scale_with_distant_3d_only_systems(tmp_path):
    from app.server.map_settings import static_topology

    config = MapConfigStore(tmp_path / "map.json")
    config.update({"sde_path": "fixture"})
    systems = [
        {**row, "sde_x": x, "sde_y": y, "sde_map_position": True}
        for row, (x, y) in zip(SYSTEMS, [(10, 30), (10, 40), (20, 40)])
    ]
    isolated = {**SYSTEMS[0], "name": "W", "system_id": 44, "sde_x": 8e18, "sde_y": -4e18}
    with patch("app.server.map_settings.catalogue", return_value=([*systems, isolated], [])):
        a, b, c, w = static_topology(config)["systems"]
    assert a["x"] == b["x"] and b["y"] == c["y"]
    assert a["y"] - b["y"] == c["x"] - b["x"] == 1200
    assert w["x"] > c["x"]


def test_same_path_sde_replacement_updates_gate_view_and_admission(tmp_path):
    from app.server.sde_map import SdeMapImporter
    from tests.test_http_server import authenticated_request
    from tests.test_map_config import _write_official_flat_sde_fixture

    sde = tmp_path / "sde"
    _write_official_flat_sde_fixture(sde)
    config = MapConfigStore(tmp_path / "map.json")
    config.update({"source": "sde", "sde_path": str(sde)})
    store = IntelStore(tmp_path / "intel.json")
    update_settings(config, store, selection(region_ids=[10000045], system_ids=[], excluded_system_ids=[]))
    server = IntelHTTPServer(store, port=0, map_config_store=config)
    server.start()
    try:
        url = f"{server.url}/api/v1/map?view=topology"
        old = current_scope(store)
        assert old.allows("1QH-0K") and authenticated_request(url)[2]["map"]["links"]
        table = sde / "mapSolarSystems.yaml"
        table.write_text(table.read_text("utf-8").replace("security: -0.1", "security: 0.02"), encoding="utf-8")
        (sde / "mapStargates.yaml").write_text("{}", encoding="utf-8")
        new = authenticated_request(f"{server.url}/api/v1/bootstrap")[2]["bootstrap"]["monitoring_scope"]
        assert new["version"] != old.version and not current_scope(store).allows("1QH-0K")
        assert current_scope(store).allows("ZJ-QOO")
        with patch.object(SdeMapImporter, "load_map", side_effect=AssertionError("unmodified SDE reparsed")):
            assert authenticated_request(url)[2]["map"]["links"] == []
            assert not authenticated_request(f"{server.url}/api/v1/bootstrap")[2]["bootstrap"]["active_intel"]
    finally:
        server.stop()


def test_settings_get_reuses_response_until_selection_or_catalogue_changes(tmp_path):
    from app.server import map_settings
    from tests.test_http_server import authenticated_request
    from tests.test_map_config import _write_official_flat_sde_fixture

    sde = tmp_path / "sde"
    _write_official_flat_sde_fixture(sde)
    config = MapConfigStore(tmp_path / "map.json")
    config.update({"source": "sde", "sde_path": str(sde)})
    store = IntelStore(tmp_path / "intel.json")
    server = IntelHTTPServer(store, port=0, map_config_store=config)
    server.start()
    try:
        url = f"{server.url}/api/v1/admin/map-settings"
        status, headers, initial = authenticated_request(url)
        assert status == 200 and headers["Cache-Control"] == "no-store"
        assert len(initial["settings"]["systems"]) == 2
        with (
            patch.object(map_settings, "_source_stamp", wraps=map_settings._source_stamp) as stamp,
            patch.object(map_settings, "settings_payload", wraps=map_settings.settings_payload) as build,
        ):
            assert authenticated_request(url)[2] == initial
            assert stamp.call_count == 1
            assert build.call_count == 0

        scope = current_scope(store)
        with patch.object(map_settings, "_source_stamp", side_effect=OSError("SDE unavailable")):
            assert authenticated_request(url)[0] == 503
        assert current_scope(store) == scope
        assert authenticated_request(url)[2] == initial

        change = selection(region_ids=[10000045], system_ids=[], excluded_system_ids=[30003618])
        status, _, saved = authenticated_request(url, "PUT", change)
        assert status == 200
        selected = authenticated_request(url)[2]["settings"]
        assert selected["version"] == saved["settings"]["version"]
        assert selected["excluded_system_ids"] == [30003618]

        table = sde / "mapSolarSystems.yaml"
        table.write_text(table.read_text("utf-8").replace("security: -0.1", "security: 0.125"), encoding="utf-8")
        refreshed = authenticated_request(url)[2]["settings"]
        assert [s["id"] for s in refreshed["systems"]] == [30003618]
        assert not current_scope(store).allows("1QH-0K")
    finally:
        server.stop()
        store.close()


def test_legacy_sde_explicit_refresh_invalidates_unchanged_directory(tmp_path):
    from app.server.map_settings import install_scope, static_topology
    from tests.test_map_config import _write_universe_sde_fixture

    sde = tmp_path / "sde"
    _write_universe_sde_fixture(sde)
    config = MapConfigStore(tmp_path / "map.json")
    config.update({"source": "sde", "sde_path": str(sde)})
    store = IntelStore(tmp_path / "intel.json")
    install_scope(store, config)
    assert current_scope(store).allows("1QH-0K")
    leaf = next(sde.glob("**/1QH-0K/solarsystem.yaml"))
    leaf.write_text(leaf.read_text("utf-8").replace("security: -0.1", "security: 0.25"), encoding="utf-8")
    config.refresh_from_source()
    install_scope(store, config)
    assert not current_scope(store).allows("1QH-0K") and current_scope(store).allows("ZJ-QOO")
    node = next(row for row in static_topology(config)["systems"] if row["name"] == "1QH-0K")
    assert node["security"] == 0.25


@pytest.fixture
def configured(tmp_path):
    config = MapConfigStore(tmp_path / "map.json")
    store = IntelStore(tmp_path / "intel.json")
    with patch("app.server.map_settings.catalogue", return_value=(SYSTEMS, [{"from": "A", "to": "B"}])):
        yield config, store


def selection(**overrides):
    return {"enabled": True, "version": "", "region_ids": [10], "system_ids": [3], "excluded_system_ids": [2], **overrides}


def test_scope_region_union_and_exclusion_persist_independently(configured):
    config, store = configured
    result = update_settings(config, store, selection())
    assert result["system_count"] == 2
    assert set(store._systems) == {"A", "C"}
    assert store._links == []
    assert current_scope(store).allows("a", 1)
    assert not current_scope(store).allows("B", 2)
    # A normal deployment may replace the packaged base map, not this sidecar.
    restored = MapConfigStore(config.path)
    assert restore_monitoring_config(restored)
    assert restored.to_dict()["monitoring_version"] == result["version"]
    assert set(restored.build_map()[0]) == {"A", "C"}


@pytest.mark.parametrize("overrides", [
    {"region_ids": [999]}, {"system_ids": [True]}, {"excluded_system_ids": [999]},
    {"region_ids": [], "system_ids": []}, {"excluded_system_ids": [1, 2, 3]},
    {"version": "stale"}, {"enabled": "true"},
])
def test_invalid_configuration_preserves_state(configured, overrides):
    config, store = configured
    before = config.to_dict()
    with pytest.raises(ValueError):
        update_settings(config, store, selection(**overrides))
    assert config.to_dict() == before
    assert not settings_path(config).exists()
    assert not current_scope(store).enabled


def test_failed_atomic_write_keeps_old_scope(configured):
    config, store = configured
    with patch("app.server.map_settings.os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            update_settings(config, store, selection())
    assert not current_scope(store).enabled
    assert not settings_path(config).exists()


def test_outside_presence_and_ocr_are_acknowledged_without_esi_or_retry(configured):
    config, store = configured
    update_settings(config, store, selection())
    payload = {"client_id": "node", "system_name": "B", "system_id": 2, "hostile_icon_count": 1, "names": ["Pilot"]}
    for method in (store.record_hostile_presence, store.record_ocr_snapshot):
        result = method(payload)
        assert result["reason"] == "outside_monitoring_scope"
        assert result["accepted"] is False
    assert not store._active_intel
    assert not store._reports


def test_heartbeat_keeps_transport_but_not_outside_monitoring(configured):
    config, store = configured
    update_settings(config, store, selection())
    heartbeat = {"client_id": "parent", "client_type": "detector_client", "details": {
        "monitoring": True, "targets": [
            {"client_id": "inside", "monitoring": True, "system_name": "A"},
            {"client_id": "outside", "monitoring": True, "system_name": "B", "hostile_icon_count": 9},
        ]}}
    view = scoped_heartbeat(store, heartbeat)
    assert view["details"]["targets"][1]["local_only"]
    assert not view["details"]["targets"][1]["monitoring"]
    assert view["details"]["monitoring"]
    assert heartbeat["details"]["targets"][1]["monitoring"]  # no destructive read
    store.record_heartbeat(heartbeat)
    nodes = _monitoring_target_state(store.heartbeat_snapshot())
    assert len(nodes) == 1


def test_scope_switch_retires_previous_enemy_not_history(configured):
    config, store = configured
    store.record_hostile_presence({"client_id": "node", "system_name": "B", "hostile_icon_count": 1})
    assert any(item.active for item in store._active_intel.values())
    update_settings(config, store, selection())
    store.expire_active_intel()
    assert not any(item.active for item in store._active_intel.values())
    assert any(item.metadata.get("left_reason") == "outside_monitoring_scope" for item in store._active_intel.values())


def test_filtered_sse_advances_cursor_without_sending_outside_intel(configured):
    config, store = configured
    update_settings(config, store, selection())
    handler = IntelRequestHandler.__new__(IntelRequestHandler)
    handler.server = SimpleNamespace(store=store)
    handler.wfile = io.BytesIO()
    handler._write_sse("alert", "state:4", {"system_name": "B", "hostile_count": 1})
    assert handler.wfile.getvalue() == b"id: state:4\n\n"


def test_identity_mismatch_unknown_and_disabled_policy():
    scope = MonitoringScope(True, "v1", (("A", 1),))
    assert not scope.allows("B", 1)
    assert not scope.allows("A", 2)
    assert not scope.allows("Unknown")
    assert scope.allows("Unknown", 1)
    assert MonitoringScope().allows("Anywhere")


def test_leaving_map_retires_previous_in_scope_presence_immediately(configured):
    config, store = configured
    update_settings(config, store, selection())
    store.record_hostile_presence({"client_id": "node", "system_name": "A", "hostile_icon_count": 2})
    result = store.record_hostile_presence({"client_id": "node", "system_name": "B", "hostile_icon_count": 2})
    assert result["scope_expired"] > 0
    assert not any(item.active for item in store._active_intel.values())


def test_remove_and_immediate_readd_never_restores_old_enemy(configured):
    config, store = configured
    store.record_hostile_presence({"client_id": "node", "system_name": "B", "hostile_icon_count": 2})
    first = update_settings(config, store, selection())
    update_settings(config, store, selection(version=first["version"], excluded_system_ids=[]))
    assert not store.list_active_intel(system="B")


def test_settings_http_requires_admin_and_csrf(configured, tmp_path):
    from app.server.auth import AuthService
    from app.server.auth_store import AuthRepository
    from tests.auth_test_store import AuthTestStore
    from tests.test_http_server import AuthTestResolver, authenticated_request

    config, _ = configured
    store = AuthTestStore(tmp_path / "auth-intel.json")
    auth = AuthService(AuthRepository(store._connect), AuthTestResolver())
    auth.create_user("admin", "admin-password-123", role="admin")
    member = auth.create_user("pilot", "pilot-password-123", role="member")
    key = auth.create_api_key(member["user_id"], "test", member["user_id"])
    server = IntelHTTPServer(store, port=0, auth_service=auth, map_config_store=config)
    server.start()
    try:
        url = f"{server.url}/api/v1/admin/map-settings"
        assert authenticated_request(url)[0] == 401
        assert authenticated_request(url, headers={"Authorization": f"Bearer {key['secret']}"})[0] == 403
        status, headers, body = authenticated_request(f"{server.url}/api/v1/auth/login", "POST",
            {"username": "admin", "password": "admin-password-123"})
        assert status == 200
        session = {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}
        assert authenticated_request(url, headers=session)[0] == 200
        assert authenticated_request(url, "PUT", selection(), session)[0] == 403
        session["X-CSRF-Token"] = body["csrf_token"]
        status, _, body = authenticated_request(url, "PUT", selection(), session)
        assert status == 200
        assert body["settings"]["system_count"] == 2
        assert authenticated_request(url, "PUT", selection(), session)[0] == 400
    finally:
        server.stop()


def test_scope_http_contract(configured):
    from tests.test_http_server import authenticated_request

    config, store = configured
    update_settings(config, store, selection())
    server = IntelHTTPServer(store, port=0, map_config_store=config)
    server.start()
    try:
        status, _, body = authenticated_request(f"{server.url}/api/v1/hostile-presence", "POST",
            {"client_id": "node", "system_name": "B", "hostile_icon_count": 2})
        assert status == 200 and body["local_only"]
        status, _, body = authenticated_request(f"{server.url}/api/v1/clients/heartbeats", "POST",
            {"client_id": "node", "client_type": "detector_client", "details": {
                "monitoring": True, "system_name": "B"}})
        assert status == 201
        assert body["monitoring_scope"]["enabled"] is True
        status, _, body = authenticated_request(f"{server.url}/api/v1/bootstrap")
        assert status == 200
        body = body["bootstrap"]
        assert body["monitoring_scope"]["version"] == current_scope(store).version
        assert not _monitoring_target_state(body["clients"])
        assert {s["name"] for s in body["map"]["systems"]} == {"A", "C"}
    finally:
        server.stop()


def test_small_selection_preserves_coordinate_precision(configured):
    config, store = configured
    # Full-universe thumbnail rounding can collapse nearby systems; retain raw SDE coordinates.
    systems = [{**s, "x": 80, "y": 80, "sde_x": 1e15 + s["system_id"] * 1e9,
                "sde_y": 2e15 + s["system_id"] * 1e9} for s in SYSTEMS]
    with patch("app.server.map_settings.catalogue", return_value=(systems, [])):
        update_settings(config, store, selection())
    assert store._systems["A"].x == 80
    assert store._systems["C"].x == 1280
    assert systems[0]["x"] == 80  # shared catalogue stays immutable


def test_settings_uses_local_sde_catalogue_and_restores_topology(tmp_path):
    from app.server.map_settings import settings_payload
    from tests.test_map_config import _write_official_flat_sde_fixture

    sde = tmp_path / "sde"
    _write_official_flat_sde_fixture(sde)
    config = MapConfigStore(tmp_path / "map.json")
    config.update({"sde_path": str(sde)})
    options = settings_payload(config)
    assert options["regions"] == [{"id": 10000045, "name": "Tenal"}]
    store = IntelStore(tmp_path / "intel.json")
    update_settings(config, store, {"enabled": True, "version": "", "region_ids": [10000045],
        "system_ids": [], "excluded_system_ids": []})
    assert set(store._systems) == {"1QH-0K", "ZJ-QOO"}
    assert store._links == [("1QH-0K", "ZJ-QOO")]
    restored = MapConfigStore(config.path)
    restore_monitoring_config(restored)
    systems, links = restored.build_map()
    assert systems == store._systems and links == store._links


def test_map_settings_summary_and_paged_search(tmp_path):
    from app.server import map_settings
    from app.server.sde_map import SdeMapImporter
    from tests.test_http_server import authenticated_request

    sde = tmp_path / "sde"
    sde.mkdir()
    for name in ("mapSolarSystems.yaml", "mapStargates.yaml"):
        (sde / name).write_text("{}", encoding="utf-8")
    config = MapConfigStore(tmp_path / "map.json")
    config.update({"source": "sde", "sde_path": str(sde)})
    store = IntelStore(tmp_path / "intel.json")
    # Mix eligible and ineligible systems with the same search prefix.
    systems = [
        {**SYSTEMS[0], "system_id": i, "name": f"AX-{i:03d}"}
        for i in range(100, 0, -1)
    ] + [
        {**SYSTEMS[2], "system_id": 101, "name": "ZZ-101"},
        *[{**SYSTEMS[2], "name": f"AX-{i}", "system_id": i, "security": value}
          for i, value in enumerate((0.001, False, None), start=102)],
    ]
    with patch.object(SdeMapImporter, "load_map", return_value=(systems, [])) as load:
        change = selection(region_ids=[10], system_ids=[1, 101], excluded_system_ids=[1, 2])
        saved = update_settings(config, store, change)
        server = IntelHTTPServer(store, port=0, map_config_store=config)
        server.start()
        try:
            url = f"{server.url}/api/v1/admin/map-settings"
            summary_url = url + "?view=summary"
            with patch.object(config, "to_dict", side_effect=AssertionError("copied full map")):
                status, headers, data = authenticated_request(summary_url)
            assert status == 200 and headers["Cache-Control"] == "no-store"
            summary = data["settings"]
            assert summary["eligible_system_count"] == 101
            assert summary["regions"] == [
                {"id": 10, "name": "One", "system_count": 100},
                {"id": 20, "name": "Two", "system_count": 1},
            ]
            assert sorted(row["id"] for row in summary["systems"]) == [1, 2, 101]
            assert summary["system_ids"] == [1, 101]
            assert summary["excluded_system_ids"] == [1, 2]
            assert summary["version"] == saved["version"]
            full = authenticated_request(url)[2]["settings"]
            assert len(full["systems"]) == 101 and "eligible_system_count" not in full
            with patch.object(map_settings, "_can_monitor", side_effect=AssertionError("rebuilt summary")):
                assert authenticated_request(summary_url)[2] == data

            page_url = url + "?view=systems&revision=" + summary["catalogue_revision"]
            first = authenticated_request(page_url)[2]
            assert first["next_offset"] == 50 and len(first["systems"]) == 50
            assert first["systems"][0] == {"id": 1, "name": "AX-001", "region_id": 10}
            second = authenticated_request(page_url + "&q=x-&offset=50")[2]
            assert [row["id"] for row in second["systems"]] == list(range(51, 101))
            assert second["next_offset"] is None
            assert authenticated_request(page_url + "&q=zZ")[2]["systems"] == [
                {"id": 101, "name": "ZZ-101", "region_id": 20},
            ]
            assert authenticated_request(page_url + "&offset=101")[2] == {"systems": [], "next_offset": None}
            assert load.call_count == 1

            change = selection(version=saved["version"], system_ids=[], excluded_system_ids=[])
            assert authenticated_request(url, "PUT", change)[0] == 200
            refreshed = authenticated_request(summary_url)[2]["settings"]
            assert refreshed["version"] != saved["version"]
            assert refreshed["systems"] == []
        finally:
            server.stop()
            store.close()


def test_map_settings_search_validates_revision_and_query(tmp_path):
    from tests.test_http_server import authenticated_request
    from tests.test_map_config import _write_official_flat_sde_fixture

    sde = tmp_path / "sde"
    _write_official_flat_sde_fixture(sde)
    config = MapConfigStore(tmp_path / "map.json")
    config.update({"source": "sde", "sde_path": str(sde)})
    store = IntelStore(tmp_path / "intel.json")
    server = IntelHTTPServer(store, port=0, map_config_store=config)
    server.start()
    try:
        url = f"{server.url}/api/v1/admin/map-settings"
        summary = authenticated_request(url + "?view=summary")[2]["settings"]
        assert summary["systems"] == [] and summary["eligible_system_count"] == 2
        page = url + "?view=systems&revision=" + summary["catalogue_revision"]
        for invalid in (
            url + "?view=unknown", url + "?view=systems", url + "?view=systems&revision=",
            url + "?view=summary&view=systems", page + "&q=" + "a" * 101,
            page + "&offset=-1", page + "&offset=foo", page + "&limit=5000",
            page + "&offset=" + "9" * 50, page + "&q=a&q=b", page + "&q=%FF",
        ):
            assert authenticated_request(invalid)[0] == 400

        assert len(authenticated_request(page)[2]["systems"]) == 2
        table = sde / "mapSolarSystems.yaml"
        table.write_text(table.read_text("utf-8").replace("security: -0.1", "security: 0.125"), encoding="utf-8")
        assert authenticated_request(page)[0] == 409
        fresh = authenticated_request(url + "?view=summary")[2]["settings"]
        assert fresh["catalogue_revision"] != summary["catalogue_revision"]
        assert fresh["eligible_system_count"] == 1
        refreshed_page = url + "?view=systems&revision=" + fresh["catalogue_revision"]
        assert [row["id"] for row in authenticated_request(refreshed_page)[2]["systems"]] == [30003618]
        assert not current_scope(store).allows("1QH-0K")
    finally:
        server.stop()
        store.close()


@pytest.mark.parametrize("legacy", [False, True], ids=["flat", "universe"])
def test_settings_put_checks_catalogue_revision_before_persisting(tmp_path, legacy):
    from tests.test_http_server import authenticated_request
    from tests.test_map_config import _write_official_flat_sde_fixture, _write_universe_sde_fixture

    sde = tmp_path / "sde"
    if legacy:
        _write_universe_sde_fixture(sde)
        table = next(sde.glob("**/1QH-0K/solarsystem.yaml"))
    else:
        _write_official_flat_sde_fixture(sde)
        table = sde / "mapSolarSystems.yaml"
    config = MapConfigStore(tmp_path / "map.json")
    config.update({"source": "sde", "sde_path": str(sde)})
    store = IntelStore(tmp_path / "intel.json")
    server = IntelHTTPServer(store, port=0, map_config_store=config)
    server.start()
    try:
        url = f"{server.url}/api/v1/admin/map-settings"
        summary = authenticated_request(url + "?view=summary")[2]["settings"]
        revision = summary["catalogue_revision"]
        change = selection(region_ids=[10000045], system_ids=[], excluded_system_ids=[],
                           version=summary["version"], catalogue_revision=revision)
        status, _, saved = authenticated_request(url, "PUT", change)
        assert status == 200 and saved["settings"]["system_count"] == 2
        assert authenticated_request(url + "?view=summary")[2]["settings"]["catalogue_revision"] == revision
        before = settings_path(config).read_bytes()
        change["version"] = saved["settings"]["version"]

        # The selected region still exists and is nonempty, but its membership changed.
        table.write_text(table.read_text("utf-8").replace("security: -0.1", "security: 0.125"), encoding="utf-8")
        assert authenticated_request(url, "PUT", change)[0] == 409
        assert settings_path(config).read_bytes() == before
        fresh = authenticated_request(url + "?view=summary")[2]["settings"]
        assert fresh["version"] == change["version"]
        assert fresh["catalogue_revision"] != revision
        assert fresh["regions"][0]["system_count"] == 1
        change["catalogue_revision"] = fresh["catalogue_revision"]
        status, _, saved = authenticated_request(url, "PUT", change)
        assert status == 200 and saved["settings"]["system_count"] == 1

        # Old clients can still omit the field entirely.
        change.pop("catalogue_revision")
        change["version"] = saved["settings"]["version"]
        assert authenticated_request(url, "PUT", change)[0] == 200
    finally:
        server.stop()
        store.close()


def test_settings_put_rejects_invalid_catalogue_revision(configured):
    from tests.test_http_server import authenticated_request

    config, store = configured
    server = IntelHTTPServer(store, port=0, map_config_store=config)
    server.start()
    try:
        url = f"{server.url}/api/v1/admin/map-settings"
        for revision in (None, "", "  ", True, 1):
            status, _, body = authenticated_request(url, "PUT", selection(catalogue_revision=revision))
            assert status == 400 and "catalogue_revision" in body["error"]
        assert not settings_path(config).exists()
    finally:
        server.stop()
        store.close()
