"""Web-only views of public killmails. The bot keeps its original report format."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from datetime import UTC, datetime, timedelta
from statistics import median

from pydantic import BaseModel, Field

from app.combat_analysis.analysis import _fleet_size_for_killmail
from app.combat_analysis.clients.esi import ESIClient
from app.combat_analysis.clients.zkill import ZKillClient
from app.combat_analysis.domain import (
    AnalysisReport, FleetSizeBucket, FleetSizeWindow, Killmail, PilotShipMetric,
)
from app.combat_analysis.service import CollectedAnalysis, with_timeout

_SIZE_LABELS = ("1 人", "2–5 人", "6–15 人", "16–50 人", "51+ 人")
# A loaded charge can share the same flag as a module. Check category as well.
_SLOT_GROUPS = (
    ("高槽", range(27, 35), 7),
    ("中槽", range(19, 27), 7),
    ("低槽", range(11, 19), 7),
    ("改装件", range(92, 100), 7),
    ("子系统", range(125, 133), 32),
    ("无人机", (87,), 18),
)
_SLOTS = {flag: (name, category) for name, flags, category in _SLOT_GROUPS for flag in flags}
_MAX_REMOTE_TYPES = 64


class WebKillmail(Killmail):
    # (flag, type ID, quantity). Never keep cargo or nested containers.
    fitted: list[tuple[int, int, int]] = Field(default_factory=list, exclude=True)


class WebZKillClient(ZKillClient):
    @staticmethod
    def _parse_killmail(payload: dict[str, object]) -> WebKillmail:
        mail = ZKillClient._parse_killmail(payload)
        victim = payload.get("victim")
        fitted = []
        if isinstance(victim, dict) and isinstance(victim.get("items"), list):
            for item in victim["items"]:
                if not isinstance(item, dict):
                    continue
                flag, type_id = item.get("flag"), item.get("item_type_id")
                if not isinstance(flag, int) or flag not in _SLOTS or not isinstance(type_id, int) or type_id <= 0:
                    continue
                quantity = sum(
                    value for key in ("quantity_destroyed", "quantity_dropped")
                    if isinstance(value := item.get(key), int) and value > 0
                )
                if quantity:
                    fitted.append((flag, type_id, quantity))
        return WebKillmail(**dict(mail), fitted=fitted)


class WebFleetWindow(FleetSizeWindow):
    average_size: float | None
    median_size: float | None


class FittedType(BaseModel):
    type_id: int
    name: str
    quantity: int


class FitGroup(BaseModel):
    slot: str
    modules: list[FittedType]


class LossFit(BaseModel):
    killmail_id: int
    killmail_time: datetime
    slots: list[FitGroup]
    partial: bool


class WebShip(PilotShipMetric):
    last_fit: LossFit | None = None


class WebReport(AnalysisReport):
    fleet_size_windows: list[WebFleetWindow]
    pilot_ships: list[WebShip]


def web_fleet_windows(mails: list[Killmail], pilot_id: int, now: datetime) -> list[WebFleetWindow]:
    """Take the latest 30 reports before excluding losses, as in the shared analyzer."""
    empty: frozenset[int] = frozenset()
    samples = [
        (mail.killmail_time, _fleet_size_for_killmail(mail, {pilot_id}, empty, empty, empty))
        for mail in mails
    ]
    windows = [("最近 30 个 KM", samples[:30])]
    for days in (7, 30, 90):
        start = now - timedelta(days=days)
        windows.append((f"近 {days} 天", [row for row in samples if row[0] >= start]))

    summaries = []
    for label, rows in windows:
        sizes = [size for _, size in rows if size is not None]
        counts = Counter(bisect_left((1, 5, 15, 50), size) for size in sizes)
        n = len(sizes)
        summaries.append(WebFleetWindow(
            label=label, sample_count=n,
            average_size=round(sum(sizes) / n, 1) if n else None,
            median_size=median(sizes) if n else None,
            buckets=[
                FleetSizeBucket(label=title, count=counts[i], share=counts[i] / n if n else 0)
                for i, title in enumerate(_SIZE_LABELS)
            ],
        ))
    return summaries


async def _latest_fits(
    mails: list[Killmail], pilot_id: int, hulls: set[int], esi: ESIClient, deadline: datetime,
) -> dict[int, LossFit]:
    losses: dict[int, WebKillmail] = {}
    for mail in mails:
        if not isinstance(mail, WebKillmail):
            continue
        for pilot in mail.participants:
            if pilot.is_victim and pilot.character_id == pilot_id and pilot.ship_type_id in hulls:
                # A newer loss without a fit must not inherit an older fitting.
                losses.setdefault(pilot.ship_type_id, mail)
                break

    type_ids = list(dict.fromkeys(t for mail in losses.values() for _, t, _ in mail.fitted))
    if not type_ids:
        return {}
    metadata: dict[int, tuple[str, int | None]] = {}
    missing = []
    for type_id in type_ids:
        info = esi.sde.type_info(type_id) if esi.sde else None
        if info:
            metadata[type_id] = info[0], info[5]
        elif len(missing) < _MAX_REMOTE_TYPES:
            missing.append(type_id)
    if missing:
        await with_timeout(esi.fetch_ship_types(missing), deadline, default={})
        for type_id, item in esi.cached_ship_types(missing).items():
            metadata[type_id] = item.name, item.category_id

    result = {}
    for hull, mail in losses.items():
        counts: dict[str, Counter[int]] = {}
        partial = False
        for flag, type_id, quantity in sorted(mail.fitted):
            slot, category = _SLOTS[flag]
            if type_id not in metadata or metadata[type_id][1] is None:
                partial = True
                continue
            if metadata[type_id][1] == category:
                counts.setdefault(slot, Counter())[type_id] += quantity
        if counts:
            result[hull] = LossFit(
                killmail_id=mail.killmail_id, killmail_time=mail.killmail_time, partial=partial,
                slots=[
                    FitGroup(slot=slot, modules=[
                        FittedType(type_id=t, name=metadata[t][0], quantity=q)
                        for t, q in counts[slot].items()
                    ])
                    for slot, _, _ in _SLOT_GROUPS if slot in counts
                ],
            )
    return result


async def build_web_report(collected: CollectedAnalysis, pilot_id: int, esi: ESIClient) -> WebReport:
    report = collected.report
    now = report.generated_at
    start = now - timedelta(days=report.data_window_days)
    end = now + timedelta(minutes=5)
    unique = {m.killmail_id: m for m in collected.killmails if start <= m.killmail_time <= end}
    mails = sorted(unique.values(), key=lambda m: (m.killmail_time, m.killmail_id), reverse=True)
    fits = await _latest_fits(
        mails, pilot_id, {ship.id for ship in report.pilot_ships}, esi,
        datetime.now(UTC) + timedelta(seconds=4),
    )
    return WebReport(**{
        **dict(report),
        "fleet_size_windows": web_fleet_windows(mails, pilot_id, now),
        "pilot_ships": [WebShip(**dict(ship), last_fit=fits.get(ship.id)) for ship in report.pilot_ships],
    })
