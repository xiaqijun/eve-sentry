from types import SimpleNamespace

from app.ui.main_window import MainWindow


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
