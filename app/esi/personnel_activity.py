"""Mutually exclusive archive activity groups and bounded, read-only lookups."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.esi.personnel_policy import ACTIVITY_WINDOWS, AFFILIATION_TTL

PAGE_SIZE = 50


@dataclass(frozen=True)
class ActivitySample:
    now: float
    ids: tuple[int, ...] = ()
    names: tuple[str, ...] = ()

    def _present(self, postgres: bool) -> tuple[str, list]:
        # Use the same confirmed IDs and normalized name keys as schedule_profiles.
        # Two array parameters keep the PostgreSQL query bounded even for large fleets.
        params = []

        def matches(column, values):
            if not values:
                return "FALSE"
            if postgres:
                params.append(list(values))
                return column + " = ANY(%s)"
            params.extend(values)
            return column + " IN (" + ",".join(["%s"] * len(values)) + ")"

        by_id = matches("character_id", self.ids)
        by_name = matches("name_key", self.names)
        return (f"(character_id IN (SELECT character_id FROM personnel_profiles WHERE {by_id}"
                f" UNION SELECT character_id FROM personnel_names WHERE active = 1 AND {by_name}))", params)

    def counts(self, connection, *, postgres: bool) -> tuple[list[int], dict[str, Any]]:
        """Count activity and affiliation freshness in the same scan, once per character."""
        present, params = self._present(postgres)
        cases = [f"WHEN {present} THEN 1"]
        for tier, age in enumerate(ACTIVITY_WINDOWS, 2):
            cases.append(f"WHEN last_seen_at >= %s THEN {tier}")
            params.append(self.now - age)
        # Match PersonnelRuntime.profile: an earlier upstream expiry wins over the one-hour cap.
        rows = connection.execute(
            "SELECT CASE " + " ".join(cases) + " ELSE 5 END AS tier, COUNT(*) AS total, "
            "COUNT(*) FILTER (WHERE affiliation_fetched_at > %s AND affiliation_fetched_at <= %s "
            "AND (affiliation_expires_at IS NULL OR affiliation_expires_at > %s)) AS fresh, "
            "COUNT(*) FILTER (WHERE affiliation_fetched_at > %s AND affiliation_fetched_at <= %s) AS recent, "
            "MAX(affiliation_fetched_at) FILTER (WHERE affiliation_fetched_at > 0 "
            "AND affiliation_fetched_at <= %s) AS latest "
            "FROM personnel_profiles GROUP BY 1",
            (*params, max(0, self.now - AFFILIATION_TTL), self.now, self.now,
             max(0, self.now - 60), self.now, self.now),
        ).fetchall()
        result = [0] * 5
        for row in rows:
            result[row["tier"] - 1] = int(row["total"])
        return result, {
            "sampled_at": self.now,
            "pending": sum(row["total"] - row["fresh"] for row in rows),
            "last_minute": sum(row["recent"] for row in rows),
            "last_at": max((row["latest"] for row in rows if row["latest"] is not None), default=None),
        }

    def page(self, connection, tier: int, before: tuple[float, int] | None, *, postgres: bool) -> dict[str, Any]:
        if tier not in range(1, 6):
            raise ValueError("invalid activity tier")
        present, params = self._present(postgres)
        conditions = [present if tier == 1 else "NOT " + present]
        # Keep timestamp ranges indexable via idx_personnel_last_seen.
        if tier > 2:
            conditions.append("last_seen_at < %s")
            params.append(self.now - ACTIVITY_WINDOWS[tier - 3])
        if 2 <= tier < 5:
            conditions.append("last_seen_at >= %s")
            params.append(self.now - ACTIVITY_WINDOWS[tier - 2])
        if before is not None:
            conditions.append("(last_seen_at, character_id) < (%s, %s)")
            params.extend(before)
        rows = connection.execute(
            "SELECT character_id, name, last_seen_at FROM personnel_profiles WHERE "
            + " AND ".join(conditions) + " ORDER BY last_seen_at DESC, character_id DESC LIMIT %s",
            (*params, PAGE_SIZE + 1),
        ).fetchall()
        items = [dict(row) for row in rows[:PAGE_SIZE]]
        cursor = None
        if len(rows) > PAGE_SIZE:
            last = items[-1]
            cursor = f"{last['last_seen_at']},{last['character_id']}"
        return {"items": items, "next_cursor": cursor}
