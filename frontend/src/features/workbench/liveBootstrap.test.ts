import { QueryClient } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { fetchBootstrap } from "./api";
import { applyLiveBootstrap, bootstrapKey, fetchLiveBootstrap } from "./liveBootstrap";
import type { BootstrapPayload } from "./types";

vi.mock("./api", () => ({ fetchBootstrap: vi.fn() }));
const second = "2026-12-03T01:02:03Z";
const online = { count: 1, heartbeats: [{ online: true, client_type: "detector_client" }],
  summary: { count: 1, online_count: 1, stale_count: 0 } };
const offline = { count: 0, heartbeats: [], summary: { count: 0, online_count: 0, stale_count: 0 } };
const full: BootstrapPayload = {
  schema_version: "intel_bootstrap.v1", generated_at: second, clients: online, alerts: [], reports: [],
  esi: { enabled: false, authenticated: false }, config: null,
  map: { schema_version: "map.v1", generated_at: second, links: [], summary: {},
    systems: [{ system_id: 1, name: "Alpha", x: 0, y: 0, hostile_count: 1 }] },
};
afterEach(() => vi.resetAllMocks());

it.each([second, "2026-12-03T01:02:02Z"])("preserves an intervening empty stream snapshot over a GET stamped %s", async (stamp) => {
  const client = new QueryClient();
  client.setQueryData(bootstrapKey, full);
  let finish!: (value: BootstrapPayload) => void;
  vi.mocked(fetchBootstrap).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  const get = () => client.fetchQuery({ queryKey: bootstrapKey, queryFn: () => fetchLiveBootstrap(client) });
  const pending = get();
  applyLiveBootstrap(client, { generated_at: second, map: { systems: [] }, clients: offline, active_intel: [] });
  finish({ ...full, generated_at: stamp, reports: [{ id: "history" }], map: { ...full.map, systems: [
    ...full.map.systems, { system_id: 2, name: "Beta", x: 1, y: 0 },
  ], links: [{ from: "Alpha", to: "Beta" }] } });
  const merged = await pending;
  expect(merged.clients).toEqual(offline);
  expect(merged.active_intel).toEqual([]);
  expect(merged.reports).toEqual([{ id: "history" }]);
  expect(merged.map.systems.map(system => [system.name, system.hostile_count])).toEqual([["Alpha", 0], ["Beta", 0]]);
  expect(merged.map.links).toEqual([{ from: "Alpha", to: "Beta" }]);
  expect(applyLiveBootstrap(client, { generated_at: "2026-12-03T01:02:02Z", clients: online })).toBe(false);
  expect(client.getQueryData<BootstrapPayload>(bootstrapKey)?.clients).toEqual(offline);
  vi.mocked(fetchBootstrap).mockResolvedValueOnce(full);
  expect((await get()).clients).toEqual(online);
  client.clear();
});

it("shows a login even when an in-flight empty GET finishes in the same second", async () => {
  const client = new QueryClient();
  const quiet = { ...full, clients: offline };
  client.setQueryData(bootstrapKey, quiet);
  let finish!: (value: BootstrapPayload) => void;
  vi.mocked(fetchBootstrap).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  const pending = client.fetchQuery({ queryKey: bootstrapKey, queryFn: () => fetchLiveBootstrap(client) });
  applyLiveBootstrap(client, { generated_at: second, clients: online });
  finish(quiet);
  expect((await pending).clients).toEqual(online);
  expect(client.getQueryData<BootstrapPayload>(bootstrapKey)?.clients).toEqual(online);
  client.clear();
});
