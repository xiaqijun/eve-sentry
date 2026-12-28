"""Translate committed events for SSE and bound replay to one snapshot."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from app.core.models import utc_now_iso
from app.server.system_state import realtime_event_payload


_EVENT_NAMES = {
    "alert.entered": "alert",
    "alert.updated": "alert",
    "alert.cleared": "safe",
}


class ReplayStalled(Exception):
    """A page repeated without advancing the client's durable cursor."""


def events_through_snapshot(
    first_page: list[dict[str, Any]],
    *,
    after_seq: int,
    watermark: int,
    list_events: Callable[..., list[dict[str, Any]]],
    limit: int,
) -> Iterator[dict[str, Any]]:
    """Continue from the first page without replaying newer concurrent writes."""
    page = first_page
    while page:
        previous = after_seq
        for event in page:
            seq = int(event.get("seq") or 0)
            if seq <= after_seq:
                continue
            if seq > watermark:
                return
            after_seq = seq
            yield event
        if after_seq >= watermark:
            return
        if after_seq == previous:
            # An invalid page must neither spin the request thread nor
            # acknowledge a watermark whose intervening events were not read.
            raise ReplayStalled(f"no progress after state:{after_seq}")
        page = list_events(after_seq=after_seq, since="", limit=limit)


def state_message(event: dict[str, Any]) -> tuple[str, str, dict[str, Any]] | None:
    """Render one durable alert identically for legacy and active-only streams."""
    payload = dict(event.get("payload") or {})
    system = str(payload.get("system_name") or event.get("entity_key") or "").strip()
    event_type = str(event.get("event_type") or "").strip()
    name = _EVENT_NAMES.get(event_type)
    if not system or not name:
        return None
    event_id = f"state:{int(event.get('seq') or 0)}"
    active = event_type != "alert.cleared"
    payload.update(
        id=event_id,
        event_key=event.get("event_key"),
        event_type=event_type,
        system_name=system,
        system=system,
        created_at=event.get("occurred_at") or utc_now_iso(),
        active=active,
        message=f"❗ {system} 来敌" if active else f"✅ {system} 清空",
        hostile_count=max(0, int(payload.get("hostile_count") or 0)),
        presence_only=not bool(payload.get("hostile_personnel")),
    )
    return name, event_id, realtime_event_payload(payload)
