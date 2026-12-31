"""Validated, atomic monitoring-map configuration and SDE catalogue."""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
from collections import Counter
from itertools import islice
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from app.server.monitoring_scope import MonitoringScope

_SETTINGS_LOCK = threading.RLock()
_SYSTEM_PAGE_SIZE = 50
logger = logging.getLogger(__name__)


def settings_path(config) -> Path:
    # A runtime sidecar is not part of the immutable deployment archive.
    return config.path.with_suffix(".monitoring.json")


def restore_monitoring_config(config) -> bool:
    path = settings_path(config)
    if not path.exists():
        return False
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("monitoring_enabled"), bool):
        raise ValueError("invalid persisted monitoring map configuration")
    config._config = config._finalize(raw)
    return True


def _can_monitor(security: object) -> bool:
    # CCP security classes use the unrounded value. Even 0.001 is low-sec.
    return type(security) in (int, float) and math.isfinite(security) and security <= 0


def install_scope(store, config, *, all_systems=None, map_data=None) -> None:
    if config is None:
        return
    data = config.to_dict()
    # A disabled regional filter still admits only verified null-security systems.
    if getattr(config, "sde_path", "") and all_systems is None:
        try:
            all_systems, _ = catalogue(config)
        except (ValueError, OSError, RuntimeError):
            # Offline deployments can use the last saved, classified systems.
            all_systems = None
    with store._lock:
        if map_data is not None:
            systems, links = map_data
            store.set_map_data(systems, links, allow_unmapped_systems=False)
        if all_systems is None:
            eligible = [(s.name, s.system_id) for s in store._systems.values() if _can_monitor(s.security)]
        else:
            rows = all_systems
            if data.get("monitoring_enabled"):
                regions, included, excluded = (set(data.get(key, ())) for key in
                                               ("region_ids", "system_ids", "excluded_system_ids"))
                if regions or included:
                    rows = [s for s in rows if s["system_id"] not in excluded
                            and (s.get("region_id") in regions or s["system_id"] in included)]
                else:
                    selected = {(s.name.casefold(), s.system_id) for s in store._systems.values()}
                    rows = [s for s in rows if (s["name"].casefold(), s["system_id"]) in selected]
            eligible = [(s["name"], s["system_id"]) for s in rows if _can_monitor(s.get("security"))]
        store._monitoring_scope = MonitoringScope(
            enabled=bool(data.get("monitoring_enabled")),
            version=":".join(filter(None, (data.get("monitoring_version"), getattr(config, "_sde_revision", "")))),
            systems=tuple(sorted(eligible)),
            require_nullsec=True,
        )
        store._installed_sde_revision = getattr(config, "_sde_revision", "")
    if not eligible:
        logger.warning("Remote monitoring has no verified null-security systems; check the map source and selected regions.")


def _source_stamp(importer) -> tuple:
    # Bounded stat calls only. Legacy per-system directories can include tens
    # of thousands of files; inspect their root and publisher version markers.
    files = [importer._resolve_table_path(name) for name in
             ("mapSolarSystems.yaml", "mapSolarSystemJumps.yaml", "mapStargates.yaml",
              "mapConstellations.yaml", "mapRegions.yaml", "invNames.yaml")]
    legacy = files[0] is None or not any(files[1:3])
    if legacy:
        files.append(importer._resolve_universe_root())
    for name in ("_sde.yaml", "_sde.jsonl", "sde/_sde.yaml"):
        files.append(importer.root / name)
    stamp = []
    for path in files:
        if path is None:
            continue
        try:
            st = path.stat()
        except FileNotFoundError:
            continue
        stamp.append((str(path), st.st_ino, st.st_size, st.st_mtime_ns))
    return legacy, tuple(stamp)


def catalogue(config, *, refresh_legacy=False) -> tuple[list[dict], list[dict]]:
    """Share the read-only SDE catalogue across settings, policy and map views."""
    from app.server.sde_map import SdeMapImporter

    path = config.sde_path
    if not path:
        raise ValueError("请先配置服务端 SDE 数据目录，再配置监控区域")
    with _SETTINGS_LOCK:
        importer = SdeMapImporter(path)
        legacy, stamp = _source_stamp(importer)
        cached = getattr(config, "_sde_catalogue", None)
        if cached is None or cached[0] != stamp or (legacy and refresh_legacy):
            result = importer.load_map()
            if (legacy, stamp) != _source_stamp(importer):
                raise ValueError("SDE 正在更新，请稍后重试")
            # A forced legacy read checks leaf files the root stamp cannot see.
            # Keep the preview revision when the reloaded catalogue is identical.
            if cached is not None and cached[0] == stamp and cached[1] == result:
                return cached[1]
            config._sde_catalogue = (stamp, result)
            config._sde_revision = uuid4().hex[:12]
        return config._sde_catalogue[1]


def sync_catalogue_scope(store, config, *, systems=None) -> None:
    """Apply a replaced catalogue on the next full map/bootstrap/settings read."""
    if not getattr(config, "sde_path", ""):
        return
    with _SETTINGS_LOCK:
        if systems is None:
            try:
                systems, _ = catalogue(config)
            except (ValueError, OSError, RuntimeError):
                return  # Keep the last complete runtime policy until a new SDE loads.
        if getattr(config, "_sde_revision", "") != getattr(store, "_installed_sde_revision", ""):
            install_scope(store, config, all_systems=systems)


def system_names_for_ids(store, config, system_ids: set[str]) -> dict[str, str]:
    """Resolve historical IDs from the configured server map or full SDE."""
    with store._lock:
        names = {
            str(system.system_id): system.name for system in store._systems.values()
            if str(system.system_id) in system_ids
            and system.name and system.name != f"System {system.system_id}"
        }
    missing = system_ids.difference(names)
    if missing and getattr(config, "sde_path", ""):
        try:
            systems, _ = catalogue(config)
        except (ValueError, OSError, RuntimeError):
            return names
        for row in systems:
            system_id = str(row["system_id"])
            if system_id in missing and row.get("name"):
                names[system_id] = row["name"]
    return names


def static_topology(config) -> dict:
    """Expose navigation data only, independent of current intel and monitor scope."""
    data = config.to_dict() if config is not None else {}
    systems, links = data.get("systems", []), data.get("links", [])
    full_sde = False
    if getattr(config, "sde_path", ""):
        try:
            systems, links = catalogue(config)
            full_sde = True
        except (ValueError, OSError, RuntimeError):
            # Use the persisted static map while the full SDE is unavailable.
            pass
    if not full_sde and data.get("source") == "builtin":
        # Built-in demo connections are illustrative, not official stargates.
        links = []
    fields = ("system_id", "name", "region", "security", "x", "y")
    nodes = [{key: row.get(key) for key in fields} for row in systems]
    if full_sde:
        # position2D is the official map plane. Legacy exports and disconnected
        # systems such as wormholes give X/Z in a different coordinate space.
        offset = 0.0
        for flat_map in (True, False):
            group = [(node, row["sde_x"], row["sde_y"]) for node, row in zip(nodes, systems)
                     if bool(row.get("sde_map_position")) == flat_map
                     and row.get("sde_x") is not None and row.get("sde_y") is not None]
            if not group:
                continue
            xs = [x for _, x, _ in group]
            ys = [y for _, _, y in group]
            left, top = min(xs), max(ys)
            width = max(xs) - left
            scale = 1200 / max(width, top - min(ys), 1)
            for node, x, y in group:
                node.update(x=offset + (x - left) * scale, y=(top - y) * scale)
            offset += width * scale + 80
    return {"schema_version": "static_topology.v1", "systems": nodes,
            "links": [{"from": link["from"], "to": link["to"]} for link in links]}


def _system_option(row: dict) -> dict:
    return {"id": row["system_id"], "name": row["name"], "region_id": row.get("region_id")}


def settings_payload(config, *, systems=None, summary=False) -> dict:
    if systems is None:
        systems, _ = catalogue(config)
    eligible = {s["system_id"]: s for s in systems if _can_monitor(s.get("security"))}
    regions = {s["region_id"]: s["region"] for s in eligible.values() if s.get("region_id")}
    current = config._config if summary else config.to_dict()
    included = [sid for sid in current["system_ids"] if sid in eligible]
    excluded = [sid for sid in current.get("excluded_system_ids", []) if sid in eligible]
    result = {
        "enabled": bool(current.get("monitoring_enabled")),
        "version": str(current.get("monitoring_version") or ""),
        "region_ids": [rid for rid in current["region_ids"] if rid in regions],
        "system_ids": included,
        "excluded_system_ids": excluded,
        "regions": [{"id": key, "name": value} for key, value in sorted(regions.items())],
    }
    if summary:
        counts = Counter(row.get("region_id") for row in eligible.values())
        for region in result["regions"]:
            region["system_count"] = counts[region["id"]]
        result["eligible_system_count"] = len(eligible)
        result["catalogue_revision"] = getattr(config, "_sde_revision", "")
        result["systems"] = [_system_option(eligible[sid]) for sid in sorted(set(included).union(excluded))]
    else:
        result["systems"] = [_system_option(row) for row in eligible.values()]
    return result


def _settings_json(store, config, *, summary=False) -> str:
    """Cache the legacy response and the summary separately for the current scope."""
    with _SETTINGS_LOCK:
        systems, _ = catalogue(config)
        sync_catalogue_scope(store, config, systems=systems)
        current = config._config
        revision = getattr(config, "_sde_revision", "")
        key = (
            revision, current.get("monitoring_version"), current.get("monitoring_enabled"),
            tuple(current["region_ids"]), tuple(current["system_ids"]),
            tuple(current.get("excluded_system_ids", ())),
        )
        slot = "_settings_summary_cache" if summary else "_settings_json_cache"
        cached = getattr(config, slot, None)
        if revision and cached is not None and cached[0] == key:
            return cached[1]
        body = json.dumps({"settings": settings_payload(config, systems=systems, summary=summary)}, ensure_ascii=False)
        if revision:
            setattr(config, slot, (key, body))
        return body


class _CatalogueChanged(Exception):
    """Search results must refer to the same catalogue as the open dialog."""


def _system_page(store, config, revision: str, search: str, offset: int) -> dict:
    with _SETTINGS_LOCK:
        systems, _ = catalogue(config)
        sync_catalogue_scope(store, config, systems=systems)
        if revision != getattr(config, "_sde_revision", ""):
            raise _CatalogueChanged
        cached = getattr(config, "_settings_search_cache", None)
        if cached is None or cached[0] != revision:
            # One sorted index per SDE, never a cache of individual user searches.
            options = [(row["name"].casefold(), row) for row in systems if _can_monitor(row.get("security"))]
            options.sort(key=lambda option: (option[0], option[1]["system_id"]))
            config._settings_search_cache = cached = (revision, options)
    matches = (row for name, row in cached[1] if search in name)
    page = list(islice(matches, offset, offset + _SYSTEM_PAGE_SIZE + 1))
    return {
        "systems": [_system_option(row) for row in page[:_SYSTEM_PAGE_SIZE]],
        "next_offset": offset + _SYSTEM_PAGE_SIZE if len(page) > _SYSTEM_PAGE_SIZE else None,
    }


def _settings_get(store, config, raw_query: str) -> str:
    if not raw_query:
        return _settings_json(store, config)
    try:
        fields = parse_qs(raw_query, keep_blank_values=True, strict_parsing=True, max_num_fields=4, errors="strict")
    except ValueError as exc:
        raise ValueError("invalid map settings query") from exc
    if fields == {"view": ["summary"]}:
        return _settings_json(store, config, summary=True)
    if (fields.get("view") != ["systems"] or fields.keys() - {"view", "q", "revision", "offset"}
            or any(len(values) != 1 for values in fields.values())):
        raise ValueError("invalid map settings query")
    revision = fields.get("revision", [""])[0].strip()
    search = fields.get("q", [""])[0]
    offset = fields.get("offset", ["0"])[0]
    if not revision or len(search) > 100 or len(offset) > 9 or not offset.isascii() or not offset.isdecimal():
        raise ValueError("invalid system search")
    page = _system_page(store, config, revision, search.strip().casefold(), int(offset))
    return json.dumps(page, ensure_ascii=False)


def _ids(payload: dict, key: str, allowed: set[int]) -> list[int]:
    values = payload.get(key)
    if not isinstance(values, list) or len(values) > 15000:
        raise ValueError(f"{key} must be a bounded array of IDs")
    if any(type(value) is not int or value not in allowed for value in values):
        raise ValueError(f"{key} contains an unknown ID")
    return sorted(set(values))


def _project_selection(systems: list[dict]) -> list[dict]:
    """Project the selection before rounding, not the whole universe thumbnail."""
    if not systems or any(s.get("sde_x") is None or s.get("sde_y") is None for s in systems):
        return systems
    min_x, max_x = min(s["sde_x"] for s in systems), max(s["sde_x"] for s in systems)
    min_y, max_y = min(s["sde_y"] for s in systems), max(s["sde_y"] for s in systems)
    return [{**s, "x": round(80 + (s["sde_x"] - min_x) / max(max_x - min_x, 1.0) * 1200, 1),
             "y": round(80 + (max_y - s["sde_y"]) / max(max_y - min_y, 1.0) * 820, 1)} for s in systems]


def update_settings(config, store, payload: dict) -> dict:
    """Validate everything before replacing the durable and in-memory configuration."""
    from app.server.intel_store import StarSystem

    if not isinstance(payload, dict) or type(payload.get("enabled")) is not bool:
        raise ValueError("enabled must be a boolean")
    with _SETTINGS_LOCK:
        current = config.to_dict()
        if payload.get("version", "") != current.get("monitoring_version", ""):
            raise ValueError("配置已被其他管理员修改，请重新加载后保存")
        revision = payload.get("catalogue_revision")
        if "catalogue_revision" in payload and (not isinstance(revision, str) or not revision.strip()):
            raise ValueError("catalogue_revision must be a nonempty string")
        all_systems, all_links = catalogue(config, refresh_legacy=True)
        if revision is not None and revision != getattr(config, "_sde_revision", ""):
            raise _CatalogueChanged
        region_ids = _ids(payload, "region_ids", {s["region_id"] for s in all_systems if s.get("region_id")})
        known_ids = {s["system_id"] for s in all_systems}
        system_ids = _ids(payload, "system_ids", known_ids)
        eligible = [s for s in all_systems if _can_monitor(s.get("security"))]
        if set(system_ids).difference(s["system_id"] for s in eligible):
            raise ValueError("仅可添加已确认的零安星系")
        excluded = _ids(payload, "excluded_system_ids", known_ids)
        if not region_ids and not system_ids:
            raise ValueError("请至少选择一个星域或星系")
        selected = [s for s in eligible if s["system_id"] not in excluded
                    and (s.get("region_id") in region_ids or s["system_id"] in system_ids)]
        if not selected:
            raise ValueError("排除后没有可监控星系，请调整范围")
        selected = _project_selection(selected)
        names = {s["name"] for s in selected}
        links = [link for link in all_links if link["from"] in names and link["to"] in names]
        candidate = config._finalize({**current, "source": "sde", "layout_mode": "sde",
            "region_ids": region_ids, "system_ids": system_ids, "excluded_system_ids": excluded,
            "systems": selected, "links": links, "monitoring_enabled": payload["enabled"],
            "monitoring_version": uuid4().hex})
        systems = {s["name"]: StarSystem(s["name"], s["x"], s["y"], s["region"], s.get("security"), s["system_id"])
                   for s in selected}
        # Finish retiring the previous scope before expanding it again. This
        # prevents rapid remove/re-add from resurrecting old current intel.
        store.expire_active_intel()
        path = settings_path(config)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
                temp_path = Path(stream.name)
                json.dump(candidate, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            # No ESI/network work or database wait under the real-time store lock.
            with store._lock:
                os.replace(temp_path, path)
                config._config = candidate
                install_scope(store, config, all_systems=all_systems,
                              map_data=(systems, [(l["from"], l["to"]) for l in links]))
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()
        return {"enabled": candidate["monitoring_enabled"], "version": candidate["monitoring_version"],
                "region_ids": region_ids, "system_ids": system_ids, "excluded_system_ids": excluded,
                "system_count": len(systems)}


def handle_settings(handler, *, save: bool = False) -> None:
    config = handler._map_config_store()
    if config is None:
        handler._send_json({"error": "map configuration is unavailable"}, 503)
        return
    try:
        if save:
            result = update_settings(config, handler._store(), handler._read_json())
        else:
            body = _settings_get(handler._store(), config, urlsplit(handler.path).query)
    except _CatalogueChanged:
        handler._send_json({"error": "星图数据已更新，请重新加载配置"}, 409)
        return
    except ValueError as exc:
        handler._send_json({"error": str(exc)}, 400)
        return
    except Exception:
        handler._send_json({"error": "星图配置加载或保存失败，请检查 SDE 和配置目录权限"}, 503)
        return
    if save:
        from app.server.http_server import _notify_event_streams
        _notify_event_streams()
        handler._send_json({"settings": result})
    else:
        try:
            handler._send_text(body, "application/json; charset=utf-8")
        except (BrokenPipeError, ConnectionResetError):
            return
