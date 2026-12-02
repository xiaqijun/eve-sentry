import type { BootstrapPayload, MapSystem } from "./types";

export interface OnlinePilot {
  name: string;
  characterId: number | null;
  monitoring: boolean;
  alerts: boolean | null;
}

type RecordData = Record<string, unknown>;

function isRecord(value: unknown): value is RecordData {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function positiveId(value: unknown): number | null {
  if (typeof value !== "number" && typeof value !== "string") return null;
  const id = Number(value);
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

interface LocationIndex {
  byId: ReadonlyMap<number | undefined, MapSystem>;
  byName: ReadonlyMap<string, MapSystem>;
}

function observationTime(heartbeat: RecordData): number {
  const details = heartbeat.details;
  const seen = isRecord(details) ? details.pilot_positions_at : null;
  return Date.parse(String(seen || heartbeat.seen_at)) || 0;
}

export function pilotsBySystem(bootstrap: BootstrapPayload, topology?: LocationIndex): Map<number, OnlinePilot[]> {
  const systems = bootstrap.map.systems ?? [];
  const byId = topology?.byId ?? new Map(systems.map(system => [system.system_id, system]));
  const byName = topology?.byName ?? new Map(systems.map(system => [system.name, system]));
  let folded: Map<string, MapSystem> | undefined;
  const fresh = (bootstrap.clients?.heartbeats ?? []).filter(heartbeat =>
    heartbeat.client_type === "detector_client" && heartbeat.online === true &&
    heartbeat.status !== "stopped" && heartbeat.status !== "offline"
  ).sort((a, b) =>
    observationTime(b) - observationTime(a) ||
    String(a.client_id).localeCompare(String(b.client_id))
  );
  const seenIds = new Set<number>();
  const seenNames = new Set<string>();
  const result = new Map<number, OnlinePilot[]>();
  for (const heartbeat of fresh) {
    const details = heartbeat.details;
    if (!isRecord(details)) continue;
    const snapshot = Array.isArray(details.pilot_positions);
    const rows = Array.isArray(details.pilot_positions) ? details.pilot_positions
      : details.monitoring === true ? (Array.isArray(details.targets) ? details.targets : [details]) : [];
    for (const item of rows) {
      if (!isRecord(item)) continue;
      if (!snapshot && (item.monitoring === false || item.capture_online === false)) continue;
      const name = String(item.character_name || "").trim() ||
        (!snapshot ? String(item.window_title || item.window || "").match(/^EVE - (.+)$/i)?.[1].trim() : "");
      if (!name) continue;
      const characterId = positiveId(item.character_id);
      const key = name.toLowerCase();
      if (seenNames.has(key) || (characterId !== null && seenIds.has(characterId))) continue;
      seenNames.add(key);
      if (characterId !== null) seenIds.add(characterId);
      if (item.local_only === true) continue;
      const systemName = String(item.system_name || item.system || "").trim();
      const id = positiveId(item.system_id);
      let system = id === null ? byName.get(systemName) : byId.get(id);
      if (id === null && !system && systemName && systemName.toLowerCase() !== "unknown") {
        folded ??= new Map([...byName.values()].map(gate => [gate.name.toLowerCase(), gate]));
        system = folded.get(systemName.toLowerCase());
      }
      if (!system?.system_id || (systemName && systemName.toLowerCase() !== "unknown" &&
          systemName.toLowerCase() !== system.name.toLowerCase())) continue;
      const systemId = system.system_id;
      const pilot = {
        name, characterId,
        monitoring: snapshot ? item.monitoring === true : true,
        alerts: snapshot && typeof item.alerts === "boolean" ? item.alerts : null,
      };
      const group = result.get(systemId);
      if (group) group.push(pilot);
      else result.set(systemId, [pilot]);
    }
  }
  for (const pilots of result.values()) pilots.sort((a, b) => a.name.localeCompare(b.name));
  return result;
}
