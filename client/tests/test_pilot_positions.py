from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.ui.main_window import MainWindow


def test_background_heartbeat_cannot_restore_positions_after_quit():
    submitted = {}
    posted = []
    started = Event()
    release = Event()

    def post_heartbeat(**payload):
        names = [pilot["character_name"] for pilot in payload["details"]["pilot_positions"]]
        if names:
            started.set()
            assert release.wait(2)
        posted.append(names)

    window = SimpleNamespace(
        _intel_client=SimpleNamespace(post_heartbeat=post_heartbeat),
        _network_tasks=SimpleNamespace(submit_latest=lambda key, task, _metadata: submitted.update({key: task})),
        _detected_window_contexts={"pilot": {"character_name": "Pilot"}},
        _is_monitoring=lambda: False,
        _intel_system="R-YWID", _intel_system_source="chatlog",
        _heartbeat_runtime={"client_version": "test", "host": "test"},
        _heartbeat_client_id="detector-client:test", _heartbeat_interval=10,
        _heartbeat_last_action="startup", _heartbeat_last_error="", _heartbeat_last_success_at="",
        _window_combo=SimpleNamespace(currentText=lambda: "EVE - Pilot"),
        _popup_alerts_enabled=False,
    )
    MainWindow._publish_heartbeat(window, task_key="heartbeat:pilot_positions")
    with ThreadPoolExecutor(max_workers=2) as pool:
        earlier = pool.submit(submitted["heartbeat"])
        assert started.wait(1)
        window._shutdown_in_progress = True
        MainWindow._publish_heartbeat(window, monitoring_override=False, task_key="heartbeat:offline")
        terminal = pool.submit(submitted["heartbeat:offline"])
        release.set()
        earlier.result(timeout=2)
        terminal.result(timeout=2)
    submitted["heartbeat"]()  # Delayed callback from before the user clicked Quit.
    assert posted == [["Pilot"], []]


def test_window_and_location_changes_send_latest_roster_before_periodic_tick():
    window = MainWindow.__new__(MainWindow)
    window._intel_client = Mock()
    window._upload_manager = Mock()
    window._intel_system = "Unknown"
    window._intel_system_source = "default"
    window._heartbeat_runtime = {"client_version": "test", "host": "test"}
    window._heartbeat_client_id = "detector-client:test"
    window._heartbeat_interval = 10
    window._heartbeat_last_success_at = window._heartbeat_last_error = ""
    window._heartbeat_last_action = "startup"
    window._popup_alerts_enabled = False
    window._window_combo = SimpleNamespace(currentText=lambda: "EVE - Pilot", currentData=lambda: 1)
    window._worker_contexts = window._workers = {}
    window._worker = None
    window._location_refresh_ttl = 5
    window._apply_local_system_detection = Mock()
    window._refresh_monitor_window_action_labels = Mock()
    window._refresh_window_status_table = Mock()
    window._refresh_status_cards = Mock()
    open_windows = [{"title": "EVE - Pilot", "hwnd": 1}]
    context = {"cache_key": "pilot", "character_name": "Pilot"}
    submit = window._upload_manager.submit_heartbeat

    window._refresh_detected_window_contexts([])
    window._refresh_detected_window_contexts(open_windows)
    window._refresh_detected_window_contexts(open_windows)
    for system in ("R-YWID", "R-YWID", "S-KSWL", None, "S-KSWL"):
        detection = SimpleNamespace(system_name=system) if system else None
        window._handle_local_system_result(detection, context)
    window._local_system_pending = {"pilot"}
    window._refresh_detected_window_contexts([])
    window._refresh_detected_window_contexts(open_windows)
    window._handle_local_system_result(SimpleNamespace(system_name="S-KSWL"), context)
    window._handle_local_system_result(SimpleNamespace(system_name="R-YWID"), context)
    window._local_system_pending = {"pilot"}
    window._refresh_detected_window_contexts([{"title": "EVE - Pilot", "hwnd": 2}])
    window._handle_local_system_result(SimpleNamespace(system_name="R-YWID"), context)
    window._handle_local_system_result(SimpleNamespace(system_name="S-KSWL"), context)
    window._refresh_detected_window_contexts([])

    snapshots = []
    for call in submit.call_args_list:
        payload, metadata = call.args
        assert metadata["task_key"] == "heartbeat:pilot_positions"
        snapshots.append([(p["character_name"], p["system_name"]) for p in payload["details"]["pilot_positions"]])
    assert snapshots == [
        [("Pilot", "Unknown")], [("Pilot", "R-YWID")], [("Pilot", "S-KSWL")],
        [("Pilot", "Unknown")], [("Pilot", "S-KSWL")], [],
        [("Pilot", "Unknown")], [("Pilot", "R-YWID")],
        [("Pilot", "Unknown")], [("Pilot", "S-KSWL")], [],
    ]
    window._publish_heartbeat()
    assert submit.call_args.args[1]["task_key"] == "heartbeat"
    window._shutdown_in_progress = True
    window._refresh_detected_window_contexts(open_windows)
    window._publish_heartbeat()
    window._publish_heartbeat(monitoring_override=True, task_key="heartbeat:online")
    assert submit.call_count == len(snapshots) + 1


@pytest.mark.parametrize(
    ("monitoring", "quitting", "remaining_pilots"),
    [(False, True, []), (True, True, []), (True, False, ["Pilot"])],
)
def test_final_heartbeat_withdraws_open_pilots_only_when_quitting(
    monitoring, quitting, remaining_pilots
):
    window = MainWindow.__new__(MainWindow)
    window._uploads_enabled = monitoring
    window._shutdown_in_progress = quitting
    window._detected_window_contexts = {"pilot": {"character_name": "Pilot"}}
    window._local_system_cache = {"pilot": (float("inf"), SimpleNamespace(system_name="R-YWID"))}
    window._workers = {}
    window._worker_contexts = {}
    window._intel_client = Mock()
    window._upload_manager = Mock()
    window._intel_system = "R-YWID"
    window._intel_system_source = "chatlog"
    window._heartbeat_runtime = {"client_version": "test", "host": "test"}
    window._heartbeat_client_id = "detector-client:test"
    window._heartbeat_interval = 10
    window._heartbeat_last_success_at = ""
    window._heartbeat_last_error = ""
    window._popup_alerts_enabled = False
    window._window_combo = SimpleNamespace(currentText=lambda: "EVE - Pilot")
    window._monitor_btn = Mock()
    window._status_label = Mock()
    window._stop_monitor_workers = Mock()
    window._refresh_status_cards = Mock()
    window._log_message = Mock()

    window._stop_monitor()

    window._upload_manager.submit_heartbeat.assert_called_once()
    payload, metadata = window._upload_manager.submit_heartbeat.call_args.args
    assert metadata["task_key"] == "heartbeat:offline"
    assert payload["details"]["monitoring"] is False
    assert [pilot["character_name"] for pilot in payload["details"]["pilot_positions"]] == remaining_pilots


def test_report_actual_windows_independent_of_monitoring_and_selected_alert_accounts(monkeypatch):
    monkeypatch.setattr("app.ui.main_window.time.monotonic", lambda: 50.0)
    idle = {"character_name": "Idle", "system_name": "R-YWID", "system_source": "chatlog"}
    monitored = {"character_name": "Active", "system_name": "S-KSWL", "system_source": "chatlog"}
    overlay = SimpleNamespace(map_selection=lambda: (["local-account:idle"], 3))
    window = SimpleNamespace(
        _detected_window_contexts={"idle": idle, "active": monitored},
        _local_system_cache={"idle": (52, SimpleNamespace(system_name="R-YWID")),
                             "active": (53, SimpleNamespace(system_name="S-KSWL"))},
        _worker_contexts={
            "active": {**monitored, "character_id": 34},
            "closed-window": {"character_name": "Closed", "system_name": "S-KSWL"},
        },
        _workers={"active": object()},
        _alert_controller=SimpleNamespace(overlay=overlay, _local_map_accounts=[
            {"character_name": "Idle", "key": "local-account:idle"},
            {"character_name": "Active", "key": "local-account:active"},
        ]),
    )
    assert MainWindow._pilot_positions(window, True) == [
        {"character_name": "Idle", "character_id": None, "system_name": "R-YWID",
         "system_id": None, "monitoring": False, "alerts": True},
        {"character_name": "Active", "character_id": 34, "system_name": "S-KSWL",
         "system_id": None, "monitoring": True, "alerts": False},
    ]
    window._alert_controller = None
    window._local_system_cache["idle"] = (52, SimpleNamespace(system_name="HB-FSO"))
    window._detected_window_contexts.pop("active")
    assert MainWindow._pilot_positions(window, False) == [
        {"character_name": "Idle", "character_id": None, "system_name": "HB-FSO",
         "system_id": None, "monitoring": False, "alerts": False},
    ]
    window._local_system_cache["idle"] = (42, SimpleNamespace(system_name="HB-FSO"))
    assert MainWindow._pilot_positions(window, False)[0]["system_name"] == "Unknown"
    window._local_system_cache["idle"] = (52, None)
    assert MainWindow._pilot_positions(window, False)[0]["system_name"] == "Unknown"
    window._detected_window_contexts.clear()
    assert MainWindow._pilot_positions(window, False) == []
