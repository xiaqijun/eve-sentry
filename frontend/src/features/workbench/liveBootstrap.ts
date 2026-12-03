import type { QueryClient } from "@tanstack/react-query";
import { fetchBootstrap } from "./api";
import { mergeBootstrapStreamUpdate } from "./bootstrapStream";
import type { BootstrapPayload } from "./types";

export const bootstrapKey = ["bootstrap"] as const;
type StreamUpdate = Parameters<typeof mergeBootstrapStreamUpdate>[1];

// Key by the actual query so logout or cache eviction also forgets its stream.
const latestStream = new WeakMap<object, StreamUpdate>();

export async function fetchLiveBootstrap(client: QueryClient): Promise<BootstrapPayload> {
  const query = client.getQueryCache().find({ queryKey: bootstrapKey, exact: true });
  const atStart = query && latestStream.get(query);
  const full = await fetchBootstrap();
  const current = client.getQueryData<BootstrapPayload>(bootstrapKey);
  if (!query || !current) return full;

  const incoming = Date.parse(full.generated_at);
  const cached = Date.parse(current.generated_at);
  const stream = latestStream.get(query);
  // The server timestamps snapshots to the second. An SSE received during the GET
  // wins a tie, but a subsequent GET can report a genuine change in that second.
  if (stream && stream !== atStart && !(incoming > cached)) {
    if (full.monitoring_scope?.version !== current.monitoring_scope?.version) return current;
    // Apply the latest live state to the full response; keep its reports,
    // observations, configuration, and complete gate topology.
    const systems = stream.map?.systems ?? current.map.systems;
    return mergeBootstrapStreamUpdate(full, {
      generated_at: current.generated_at, clients: current.clients, alerts: current.alerts,
      map: { systems: systems.map(({ name, system_name, system_id, hostile_count }) =>
        ({ name, system_name, system_id, hostile_count })), summary: stream.map?.summary },
      active_intel: current.active_intel, hostile_personnel: current.hostile_personnel,
      monitoring_scope: current.monitoring_scope,
    });
  }
  return incoming < cached ? current : full;
}

export function applyLiveBootstrap(client: QueryClient, update: StreamUpdate): boolean {
  const query = client.getQueryCache().find({ queryKey: bootstrapKey, exact: true });
  const current = client.getQueryData<BootstrapPayload>(bootstrapKey);
  if (!query || !current || (update.generated_at && Date.parse(update.generated_at) < Date.parse(current.generated_at))) {
    return false;
  }
  latestStream.set(query, update);
  client.setQueryData(bootstrapKey, mergeBootstrapStreamUpdate(current, update));
  const scope = update.monitoring_scope?.version;
  if (scope !== undefined && scope !== current.monitoring_scope?.version) {
    void client.invalidateQueries({ queryKey: bootstrapKey });
  }
  return true;
}
