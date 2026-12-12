"""Authenticated Web Console queries for public combat reports."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from threading import Lock

import httpx

from app.combat_analysis.analysis import FleetAnalyzer
from app.combat_analysis.clients.esi import ESIClient
from app.combat_analysis.domain import AnalysisReport, SolarSystemInfo
from app.combat_analysis.sde import SDELocalization
from app.combat_analysis.service import collect_report
from app.combat_analysis.ship_roles import ShipRoleClassifier
from app.combat_analysis.web_report import WebZKillClient, build_web_report
from app.server.auth import AuthError
from app.server.map_settings import static_topology

logger = logging.getLogger(__name__)
_report_lock = Lock()
_reports: OrderedDict[str, tuple[float, AnalysisReport]] = OrderedDict()
_next_query_at = 0.0
_USER_AGENT = "EVE-Sentry/1.0 (+https://github.com/xiaqijun/eve-sentry)"
_ROLE_OVERRIDES = Path(__file__).resolve().parents[1] / "combat_analysis" / "data" / "ship_role_overrides.json"


class CharacterNotFound(LookupError):
    """ESI did not find an exact Tranquility character name."""


async def _analyze_character(name: str, systems: dict[int, SolarSystemInfo]) -> tuple[AnalysisReport, bool]:
    sde_path = os.getenv("EVE_SENTRY_SERVER_COMBAT_SDE_INDEX", "data/combat-sde.sqlite3")
    sde = SDELocalization(sde_path)
    try:
        async with (
            asyncio.timeout(36),
            httpx.AsyncClient(
                timeout=5.0,
                headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
                trust_env=False,
            ) as http,
        ):
            esi = ESIClient(
                http, "https://esi.evetech.net/latest",
                ShipRoleClassifier(_ROLE_OVERRIDES), sde=sde,
            )
            identities, invalid = await esi.resolve_characters([name])
            if not identities:
                raise CharacterNotFound
            zkill = WebZKillClient(http, None, "https://zkillboard.com/api", _USER_AGENT)
            deadline = datetime.now(UTC) + timedelta(seconds=17)
            collected = await collect_report(
                request_id=uuid.uuid4().hex,
                requested_count=1,
                identities=identities,
                invalid_names=invalid,
                esi=esi,
                zkill=zkill,
                analyzer=FleetAnalyzer(),
                sde=sde,
                deadline=deadline,
                fallback_systems=systems,
                include_lifetime_stats=False,
            )
            if not collected.fetch_results:
                raise RuntimeError("No combat feed responded")
            # Keep personal totals and engagement details on the same sample.
            # Related battle summaries include both fleets' unrelated killmails.
            report = await build_web_report(collected, identities[0].character_id, esi)
            return report, len(collected.fetch_results) < 2
    finally:
        sde.close()


def handle_combat_analysis(handler) -> None:
    """Protect the route with a browser session and bound upstream work."""
    global _next_query_at
    try:
        principal = handler._require_principal()
        if principal.auth_type != "session":
            raise AuthError("请登录网页后查询", 403, "web_session_required")
    except AuthError as exc:
        handler._send_auth_error(exc)
        return

    try:
        payload = handler._read_json()
    except ValueError as exc:
        handler._send_json(
            {"error": str(exc), "code": "invalid_analysis_request"},
            getattr(exc, "status", HTTPStatus.BAD_REQUEST),
        )
        return
    supplied_name = payload.get("character_name")
    name = " ".join(supplied_name.split()) if isinstance(supplied_name, str) else ""
    if not 1 <= len(name) <= 64 or any(
        not character.isalnum() and character not in " '-" for character in name
    ):
        handler._send_json(
            {"error": "请输入一个有效的角色名", "code": "invalid_character_name"},
            HTTPStatus.BAD_REQUEST,
        )
        return

    if not _report_lock.acquire(blocking=False):
        handler._send_json(
            {"error": "有查询正在进行，请稍后重试", "code": "analysis_busy"},
            HTTPStatus.TOO_MANY_REQUESTS,
        )
        return
    try:
        now = time.monotonic()
        key = name.casefold()
        cached = _reports.get(key)
        if cached is not None and cached[0] > now:
            _reports.move_to_end(key)
            report, partial = cached[1], False
        elif now < _next_query_at:
            handler._send_json(
                {"error": "查询过于频繁，请稍后重试", "code": "analysis_busy"},
                HTTPStatus.TOO_MANY_REQUESTS,
            )
            return
        else:
            topology = static_topology(handler._map_config_store())
            systems = {
                node["system_id"]: SolarSystemInfo(
                    solar_system_id=node["system_id"],
                    name=node["name"],
                    region_id=0,
                    region_name=node.get("region") or "",
                )
                for node in topology["systems"]
                if node.get("system_id") and node.get("name")
            }
            try:
                report, partial = asyncio.run(_analyze_character(name, systems))
            finally:
                _next_query_at = time.monotonic() + 1.2
            if not partial:
                _reports[key] = time.monotonic() + 300, report
                _reports.move_to_end(key)
                if len(_reports) > 32:
                    _reports.popitem(last=False)
    except CharacterNotFound:
        handler._send_json(
            {"error": "没有找到该 Tranquility 角色，请检查拼写", "code": "character_not_found"},
            HTTPStatus.NOT_FOUND,
        )
        return
    except TimeoutError:
        handler._send_json(
            {"error": "查询超时，请稍后重试", "code": "analysis_timeout"},
            HTTPStatus.GATEWAY_TIMEOUT,
        )
        return
    except Exception:
        logger.exception("Combat analysis failed")
        handler._send_json(
            {"error": "战报数据暂时不可用，请稍后重试", "code": "analysis_unavailable"},
            HTTPStatus.BAD_GATEWAY,
        )
        return
    finally:
        _report_lock.release()

    handler._send_json({"report": report.model_dump(mode="json"), "partial": partial})
