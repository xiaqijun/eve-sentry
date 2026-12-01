import type { AlertItem, HostilePerson } from "../workbench/types";

export interface DashboardAlert {
  key: string;
  systemName: string;
  createdAt?: string;
  count: number | null;
  pilots: HostilePerson[];
}

function visiblePilots(items: unknown[]): HostilePerson[] {
  const pilots = new Map<string, HostilePerson>();
  for (const item of items) {
    const person = typeof item === "string" ? { name: item } : item as Partial<HostilePerson> | null;
    const name = typeof person?.name === "string" ? person.name.trim() : "";
    if (!name) continue;
    const key = name.toLowerCase();
    const id = person?.character_id;
    if (!pilots.has(key) || !pilots.get(key)?.character_id) {
      pilots.set(key, { name, character_id: typeof id === "number" && Number.isSafeInteger(id) && id > 0 ? id : undefined });
    }
  }
  return [...pilots.values()];
}

export function dashboardAlert(alert: AlertItem): DashboardAlert | null {
  if (!alert || typeof alert.id !== "string" || alert.freshness === "unknown" || alert.classification === "white") return null;
  if (alert.classification !== "red" && alert.event_type !== "alert.entered" &&
    alert.event_type !== "alert.updated" && alert.event_type !== "alert.cleared") return null;

  const systemName = String(alert.system_name || alert.system || "").trim() || "未知星系";
  const count = typeof alert.hostile_count === "number" && Number.isSafeInteger(alert.hostile_count) &&
    alert.hostile_count >= 0 ? alert.hostile_count : alert.event_type === "alert.cleared" ? 0 : null;
  const verified = visiblePilots(Array.isArray(alert.verified_characters) ? alert.verified_characters : []);
  const verifiedByName = new Map(verified.map((pilot) => [pilot.name.toLowerCase(), pilot]));
  const names = Array.isArray(alert.names) ? alert.names : [];
  const pilots = Array.isArray(alert.hostile_personnel)
    ? visiblePilots(alert.hostile_personnel)
    : Array.isArray(alert.active_names)
      ? visiblePilots(alert.active_names).map((pilot) => verifiedByName.get(pilot.name.toLowerCase()) || pilot)
      : visiblePilots([...names, ...verified]);
  return {
    key: typeof alert.event_key === "string" && alert.event_key ? alert.event_key : alert.id,
    systemName, createdAt: alert.created_at, count, pilots,
  };
}

export function mergeDashboardAlerts(
  incoming: readonly DashboardAlert[],
  previous: readonly DashboardAlert[],
): DashboardAlert[] {
  const events = new Map<string, DashboardAlert>();
  for (const alert of [...incoming, ...previous]) {
    if (!events.has(alert.key)) events.set(alert.key, alert);
  }
  return [...events.values()].sort((left, right) =>
    (Date.parse(right.createdAt || "") || 0) - (Date.parse(left.createdAt || "") || 0)).slice(0, 50);
}
