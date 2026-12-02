"""Expiry and source failover run independently of HTTP readers."""

import logging
import threading

logger = logging.getLogger(__name__)


def pilot_position_state(snapshot):
    """Stable public pilot snapshot; normal heartbeat ticks do not change it."""
    if not isinstance(snapshot, dict):
        return ()
    pilots = {}
    for heartbeat in snapshot.get("heartbeats") or []:
        if not isinstance(heartbeat, dict) or heartbeat.get("client_type") != "detector_client":
            continue
        details = heartbeat.get("details")
        if heartbeat.get("online") is not True or not isinstance(details, dict):
            continue
        positions = details.get("pilot_positions")
        if not isinstance(positions, list):
            continue
        for pilot in positions:
            if not isinstance(pilot, dict):
                continue
            name = str(pilot.get("character_name") or "").strip()
            key = name.casefold()
            if not key:
                continue
            seen = str(details.get("pilot_positions_at") or heartbeat.get("seen_at") or "")
            client_id = str(heartbeat.get("client_id") or "")
            if key in pilots:
                previous_seen, previous_client = pilots[key][:2]
                if seen < previous_seen or (seen == previous_seen and client_id >= previous_client):
                    continue
            fields = (
                name,
                str(pilot.get("character_id") or ""),
                str(pilot.get("system_name") or ""),
                str(pilot.get("system_id") or ""),
                pilot.get("monitoring") is True,
                pilot.get("alerts") if isinstance(pilot.get("alerts"), bool) else None,
            )
            pilots[key] = (seen, client_id, fields)
    return tuple(pilots[key][2] for key in sorted(pilots))


def _monitoring_heartbeat_fingerprint(snapshot):
    """Return the stable node fields used to detect heartbeat transitions."""
    if not isinstance(snapshot, dict):
        return ()
    heartbeats = snapshot.get("heartbeats")
    if not isinstance(heartbeats, list):
        return ()
    states = []
    for heartbeat in heartbeats:
        if not isinstance(heartbeat, dict):
            continue
        if str(heartbeat.get("client_type") or "").strip() != "detector_client":
            continue
        details = heartbeat.get("details")
        details = details if isinstance(details, dict) else {}
        targets = details.get("targets")
        if not isinstance(targets, list) or not targets:
            targets = [details]
        target_states = []
        for target in targets:
            if not isinstance(target, dict):
                continue
            capture_online = target.get("capture_online")
            capture_state = "" if capture_online is None else (
                "1" if bool(capture_online) else "0"
            )
            target_states.append(
                (
                    str(target.get("client_id") or "").strip(),
                    str(
                        target.get("system_name") or target.get("system") or ""
                    ).strip().casefold(),
                    bool(target.get("monitoring", True)),
                    capture_state,
                )
            )
        states.append(
            (
                str(heartbeat.get("client_id") or "").strip(),
                str(heartbeat.get("health_status") or "").strip().casefold(),
                bool(details.get("monitoring")),
                tuple(sorted(target_states)),
            )
        )
    return tuple(sorted(states)), pilot_position_state(snapshot)


class StateMaintenance:
    def __init__(self, store, *, interval: float = 1.0):
        self.store = store
        self.interval = interval
        self.stopped = threading.Event()
        self.thread = threading.Thread(
            target=self.run, name="system-state-maintenance", daemon=True
        )
        self.thread.start()

    def run(self):
        heartbeat_fingerprint = _monitoring_heartbeat_fingerprint(
            self.store.heartbeat_snapshot()
            if callable(getattr(self.store, "heartbeat_snapshot", None))
            else None
        )
        while not self.stopped.wait(self.interval):
            try:
                repair = getattr(self.store, "_state_repair", None)
                changed = repair.run() if repair is not None else 0
                changed += self.store.expire_active_intel()
                heartbeat_snapshot = getattr(self.store, "heartbeat_snapshot", None)
                current_heartbeat_fingerprint = (
                    _monitoring_heartbeat_fingerprint(heartbeat_snapshot())
                    if callable(heartbeat_snapshot)
                    else heartbeat_fingerprint
                )
                heartbeat_changed = (
                    current_heartbeat_fingerprint != heartbeat_fingerprint
                )
                heartbeat_fingerprint = current_heartbeat_fingerprint
                notifier = getattr(self.store, "_change_notifier", None)
                if (changed or heartbeat_changed) and callable(notifier):
                    notifier()
            except Exception:
                logger.exception(
                    "System state maintenance failed; retrying next interval"
                )

    def close(self, *, wait: bool = True):
        self.stopped.set()
        if wait:
            self.thread.join(timeout=5.0)
