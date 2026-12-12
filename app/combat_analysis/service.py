"""Collect a structured combat report from public EVE data."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.combat_analysis.analysis import FleetAnalyzer
from app.combat_analysis.clients.esi import ESIClient
from app.combat_analysis.clients.zkill import (
    ZKillClient,
    ZKillFetchResult,
    aggregate_character_stats,
)
from app.combat_analysis.domain import (
    AnalysisReport,
    CharacterIdentity,
    Killmail,
    ShipTypeInfo,
    SolarSystemInfo,
    ZKillStats,
)
from app.combat_analysis.sde import SDELocalization


@dataclass
class CollectedAnalysis:
    report: AnalysisReport
    killmails: list[Killmail]
    ship_types: dict[int, ShipTypeInfo]
    fetch_results: list[ZKillFetchResult]


async def collect_report(
    *,
    request_id: str,
    requested_count: int,
    identities: list[CharacterIdentity],
    invalid_names: list[str],
    esi: ESIClient,
    zkill: ZKillClient,
    analyzer: FleetAnalyzer,
    sde: SDELocalization,
    deadline: datetime,
    fallback_systems: dict[int, SolarSystemInfo] | None = None,
    include_lifetime_stats: bool = True,
) -> CollectedAnalysis:
    lifetime_stats = None
    if include_lifetime_stats:
        fetch_pair, lifetime_stats = await asyncio.gather(
            _fetch_with_deadline(zkill, identities, deadline),
            with_timeout(_fetch_lifetime_stats(zkill, identities), deadline, default=None),
        )
    else:
        fetch_pair = await _fetch_with_deadline(zkill, identities, deadline)
    fetch_results, fetch_warnings = fetch_pair
    covered_ids = {result.character_id for result in fetch_results}
    truncated_ids = {result.character_id for result in fetch_results if result.truncated}
    if truncated_ids:
        fetch_warnings.append(f"{len(truncated_ids)} 个角色达到上游单次返回上限，样本可能截断")

    now = datetime.now(UTC)
    killmails, analysis_window_days = _select_analysis_window(
        _dedupe_killmails(fetch_results),
        now,
        analyzer.window_days,
    )
    if analysis_window_days > analyzer.window_days:
        fetch_warnings.append(
            f"近 {analyzer.window_days} 天没有公开战报，已展示可获取的历史样本"
        )
    input_ids = {identity.character_id for identity in identities}
    ship_counts: Counter[int] = Counter()
    pilot_ship_counts: Counter[int] = Counter()
    for mail in killmails:
        for participant in mail.participants:
            type_id = participant.ship_type_id
            if type_id is not None:
                ship_counts[type_id] += 1
                if participant.character_id in input_ids:
                    pilot_ship_counts[type_id] += 1
    type_ids = sorted(
        ship_counts, key=lambda type_id: (-pilot_ship_counts[type_id], -ship_counts[type_id], type_id),
    )
    associate_ids = analyzer.top_associate_ids(killmails, input_ids)
    _, associate_names, ship_names = await asyncio.gather(
        with_timeout(esi.fetch_ship_types(type_ids), deadline, default={}),
        with_timeout(esi.resolve_entity_names(associate_ids), deadline, default={}),
        with_timeout(esi.resolve_entity_names(type_ids[:100]), deadline, default={}),
    )
    ship_types = esi.cached_ship_types(type_ids)
    for type_id, ship_name in ship_names.items():
        if type_id not in ship_types:
            ship_types[type_id] = ShipTypeInfo(
                type_id=type_id, name=ship_name, group_id=0, group_name="未知",
            )
    system_ids = {mail.solar_system_id for mail in killmails}
    solar_systems = {
        system_id: info
        for system_id, info in (fallback_systems or {}).items()
        if system_id in system_ids
    }
    solar_systems.update(sde.solar_systems(system_ids))

    report = analyzer.analyze(
        request_id=request_id,
        requested_count=requested_count,
        identities=identities,
        invalid_names=invalid_names,
        killmails=killmails,
        ship_types=ship_types,
        covered_character_ids=covered_ids,
        associate_names=associate_names,
        solar_systems=solar_systems,
        warnings=fetch_warnings,
        window_days=analysis_window_days,
    )
    if isinstance(lifetime_stats, ZKillStats):
        report.lifetime_stats = lifetime_stats

    return CollectedAnalysis(report, killmails, ship_types, fetch_results)


async def _fetch_with_deadline(
    zkill: ZKillClient, identities: list[CharacterIdentity], deadline: datetime
) -> tuple[list[ZKillFetchResult], list[str]]:
    tasks = [
        asyncio.create_task(zkill.fetch_character(identity.character_id, direction))
        for identity in identities
        for direction in ("kills", "losses")
    ]
    timeout = max(0.1, (deadline - datetime.now(UTC)).total_seconds())
    try:
        done, pending = await asyncio.wait(tasks, timeout=timeout)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    results: list[ZKillFetchResult] = []
    failures = 0
    for task in done:
        try:
            results.append(task.result())
        except Exception:
            failures += 1
    warnings = [f"{failures} 个战报方向抓取失败"] if failures else []
    if pending:
        warnings.append(f"达到抓取截止时间，跳过 {len(pending)} 个未完成请求")
    return results, warnings


async def _fetch_lifetime_stats(
    zkill: ZKillClient,
    identities: list[CharacterIdentity],
) -> ZKillStats | None:
    results = await asyncio.gather(
        *(zkill.fetch_character_stats(identity.character_id) for identity in identities),
        return_exceptions=True,
    )
    return aggregate_character_stats([item for item in results if isinstance(item, ZKillStats)])


async def with_timeout[T, D](awaitable: Awaitable[T], deadline: datetime, default: D) -> T | D:
    remaining = max(0.1, (deadline - datetime.now(UTC)).total_seconds())
    try:
        return await asyncio.wait_for(awaitable, timeout=remaining)
    except Exception:
        return default


def _dedupe_killmails(results: list[ZKillFetchResult]) -> list[Killmail]:
    return list(
        {mail.killmail_id: mail for result in results for mail in result.killmails}.values()
    )


def _filter_window(killmails: list[Killmail], now: datetime, window_days: int) -> list[Killmail]:
    start = now - timedelta(days=window_days)
    future_tolerance = now + timedelta(minutes=5)
    return [mail for mail in killmails if start <= mail.killmail_time <= future_tolerance]


def _select_analysis_window(
    killmails: list[Killmail], now: datetime, default_window_days: int
) -> tuple[list[Killmail], int]:
    recent = _filter_window(killmails, now, default_window_days)
    if recent or not killmails:
        return recent, default_window_days

    future_tolerance = now + timedelta(minutes=5)
    historical = [mail for mail in killmails if mail.killmail_time <= future_tolerance]
    if not historical:
        return [], default_window_days
    oldest = min(mail.killmail_time for mail in historical)
    historical_window_days = max(default_window_days, (now - oldest).days + 1)
    return historical, historical_window_days
