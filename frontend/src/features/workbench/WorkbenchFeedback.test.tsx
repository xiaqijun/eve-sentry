import { ToastProvider } from "@/components/ui";
import "@testing-library/jest-dom/vitest";
import { act, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { WorkbenchPage } from "./WorkbenchPage";
import { useWorkbenchStore } from "./store";
import { intelFeedback } from "./intelFeedback";
import type { GateMap } from "./activityMap";
import type { BootstrapPayload } from "./types";
import type { TacticalGraphData } from "./tacticalGraph";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const api = vi.hoisted(() => ({ fetchBootstrap: vi.fn(), fetchGateMap: vi.fn(), connectAlerts: vi.fn(), close: vi.fn() }));
vi.mock("../auth/AuthContext", () => ({ useAuth: () => ({ user: { role: "member" } }) }));
vi.mock("./api", () => api);
vi.mock("./TacticalStarMap", () => ({ TacticalStarMap: ({ emptyContent, graphData, focusSystemId, onSelectSystem }: {
  emptyContent: ReactNode; graphData: TacticalGraphData; focusSystemId?: number; onSelectSystem: (id: number) => void;
}) =>
  <div data-testid="map" data-focus={focusSystemId} data-links={graphData.links.length}>{graphData.nodes.length === 0 ? emptyContent :
    graphData.nodes.map(node => <button key={node.id} data-system={node.name} data-hostiles={node.hostileCount}
      aria-pressed={node.isSelected} onClick={() => onSelectSystem(node.systemId!)}>
      {node.onlinePilots?.length ?? 0}
    </button>)}</div> }));
const empty: BootstrapPayload = {
  schema_version: "intel_bootstrap.v1", generated_at: new Date().toISOString(),
  map: { schema_version: "map.v1", generated_at: new Date().toISOString(), systems: [], links: [], summary: {} },
  reports: [], alerts: [], config: null, esi: { enabled: false, authenticated: false },
  clients: { count: 0, heartbeats: [], summary: { count: 0, online_count: 0, stale_count: 0 } },
};
let query: QueryClient;
let container: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let fail: (() => void) | undefined;
let update: ((data: BootstrapPayload) => void) | undefined;
beforeEach(() => {
  container = document.createElement("div"); document.body.append(container); root = createRoot(container);
  query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  api.fetchBootstrap.mockReset(); api.fetchGateMap.mockReset(); api.connectAlerts.mockReset(); api.close.mockReset();
  api.fetchGateMap.mockImplementation(async () => (await api.fetchBootstrap.mock.results[0].value).map);
  useWorkbenchStore.setState({ selectedSystemId: null });
  api.connectAlerts.mockImplementation((_alert, _since, onError, onBootstrap) => {
    fail = onError; update = onBootstrap; return { close: api.close };
  });
});
afterEach(async () => { await act(async () => root.unmount()); container.remove(); query.clear(); });
async function flush() { await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); }
async function open(path = "/") {
  await act(async () => root.render(<ToastProvider><MemoryRouter initialEntries={[path]}><QueryClientProvider client={query}><WorkbenchPage /></QueryClientProvider></MemoryRouter></ToastProvider>));
  await flush();
}
function delayTopology() {
  let resolveTopology!: (map: GateMap) => void;
  api.fetchGateMap.mockReturnValue(new Promise<GateMap>(resolve => { resolveTopology = resolve; }));
  return async (map: GateMap) => {
    await act(async () => resolveTopology(map));
    await flush();
  };
}
describe("star map feedback and location", () => {
  it("does not report zeros or safety before data arrives", async () => {
    api.fetchBootstrap.mockReturnValue(new Promise(() => {})); await open();
    expect(container).toHaveTextContent("正在获取监控与敌情数据…");
    expect(container.querySelector('[aria-label="态势统计"] .workspace-metric-value')).toHaveTextContent("—");
    expect(container).not.toHaveTextContent("暂无实时敌对目标");
  });
  it("leaves the map canvas clear when there is no activity", async () => {
    api.fetchBootstrap.mockResolvedValue(empty); await open();
    expect(container.querySelector('[data-testid="map"]')).toBeEmptyDOMElement();
    expect(container.querySelector('[aria-label="态势统计"]')).toHaveTextContent("未覆盖");
  });
  it("shows initial failure and clears the canvas after data recovers", async () => {
    api.fetchBootstrap.mockRejectedValueOnce(new Error("offline")).mockResolvedValue(empty); await open();
    expect(container).toHaveTextContent("实时态势数据加载失败，请刷新后重试");
    const canvas = container.querySelector('[data-testid="map"]');
    expect(canvas).not.toHaveTextContent("查看监控覆盖");
    expect(canvas).not.toHaveTextContent("刷新数据");
    await act(async () => query.refetchQueries({ queryKey: ["bootstrap"] })); await flush();
    expect(container.querySelector('[data-testid="map"]')).toBeEmptyDOMElement();
  });
  it("keeps stream failure visible until a new snapshot arrives without reconnecting on renders", async () => {
    api.fetchBootstrap.mockResolvedValue(empty); await open();
    expect(api.connectAlerts).toHaveBeenCalledTimes(1);
    await act(async () => fail?.());
    expect(container).toHaveTextContent("数据更新异常，当前显示上次数据，不代表最新态势");
    await act(async () => update?.(empty)); await flush();
    expect(container.querySelector('[data-testid="map"]')).toBeEmptyDOMElement();
    expect(api.connectAlerts).toHaveBeenCalledTimes(1);
  });
  it("selects a system from the URL and clears the location on reset", async () => {
    api.fetchBootstrap.mockResolvedValue({ ...empty, map: { ...empty.map, systems: [{ name: "S-KSWL", system_id: 30003615, x: 1, y: 1 }] } });
    await open("/?system=S-KSWL");
    expect(container.querySelector('[data-testid="map"]')).toHaveAttribute("data-focus", "30003615");
    expect(useWorkbenchStore.getState().selectedSystemId).toBe(30003615);
    await act(async () => (container.querySelector('[aria-label="重置视图"]') as HTMLButtonElement).click());
    expect(container.querySelector('[data-testid="map"]')).not.toHaveAttribute("data-focus");
    expect(useWorkbenchStore.getState().selectedSystemId).toBeNull();
  });
  it("explains a missing target instead of claiming it was located", async () => {
    const finishTopology = delayTopology();
    api.fetchBootstrap.mockResolvedValue(empty); await open("/?system=Missing");
    expect(container).toHaveTextContent("正在加载星门拓扑");
    expect(container).not.toHaveTextContent("未定位到该星系");
    await finishTopology(empty.map);
    expect(container).toHaveTextContent("当前星图没有 Missing，未定位到该星系。");
  });
  it("shows active systems before topology and fills in gates without remounting the map", async () => {
    const finishTopology = delayTopology();
    const hostile = { name: "S-KSWL", system_id: 1, x: 0, y: 0, hostile_count: 3 };
    const pilot = { name: "R-YWID", system_id: 2, x: 20, y: 0 };
    const neighbor = { name: "Transit", system_id: 3, x: 10, y: 0 };
    api.fetchBootstrap.mockResolvedValue({
      ...empty,
      map: { ...empty.map, systems: [hostile] },
      monitoring_scope: { enabled: false, version: "current", systems: [hostile, pilot] },
      clients: { ...empty.clients, heartbeats: [{
        client_type: "detector_client", online: true,
        details: { pilot_positions: [{ character_name: "Scout", system_id: pilot.system_id }] },
      }] },
    });
    await open("/?system=R-YWID");
    const node = (name: string) => container.querySelector(`[data-system="${name}"]`);
    await flush();
    expect(node("R-YWID")).toHaveTextContent("1");
    const map = container.querySelector('[data-testid="map"]');
    expect(node("R-YWID")).toHaveAttribute("aria-pressed", "true");
    expect(node("S-KSWL")).toHaveAttribute("data-hostiles", "3");
    expect(node("Transit")).not.toBeInTheDocument();
    expect(map).toHaveAttribute("data-links", "0");

    await finishTopology({
      systems: [hostile, neighbor, pilot],
      links: [{ from: hostile.name, to: neighbor.name }, { from: neighbor.name, to: pilot.name }],
    });
    expect(container.querySelector('[data-testid="map"]')).toBe(map);
    expect(map).toHaveAttribute("data-links", "2");
    expect(node("Transit")).toBeInTheDocument();
    expect(node("R-YWID")).toHaveAttribute("aria-pressed", "true");
  });
  it("clears the last active selection during loading and ignores a later topology result", async () => {
    const finishTopology = delayTopology();
    const system = { name: "S-KSWL", system_id: 1, x: 0, y: 0 };
    const quiet = { ...empty, map: { ...empty.map, systems: [system] } };
    api.fetchBootstrap.mockResolvedValue({ ...quiet, clients: { ...empty.clients, heartbeats: [{
      client_type: "detector_client", online: true, details: { pilot_positions: [{ character_name: "Scout", system_id: 1 }] },
    }] } });
    await open("/?system=S-KSWL");
    const node = () => container.querySelector('[data-system="S-KSWL"]');
    await flush();
    expect(node()).toHaveAttribute("aria-pressed", "true");
    await act(async () => update?.(quiet)); await flush();
    expect(node()).not.toBeInTheDocument();
    expect(useWorkbenchStore.getState().selectedSystemId).toBeNull();

    await finishTopology({ systems: [system], links: [] });
    expect(node()).not.toBeInTheDocument();
    expect(container.querySelector('[data-testid="map"]')).not.toHaveAttribute("data-focus");
  });
  it.each(["map", "URL"])("releases the %s selection when the last pilot leaves", async (selection) => {
    const systems = [
      { name: "S-KSWL", system_id: 1, x: 1, y: 1 },
      { name: "R-YWID", system_id: 2, x: 2, y: 2 },
    ];
    function snapshot(pilots: [string, number][]): BootstrapPayload {
      return {
        ...empty, map: { ...empty.map, systems },
        clients: { ...empty.clients, heartbeats: pilots.map(([character_name, system_id]) => ({
          client_type: "detector_client", online: true, details: { pilot_positions: [{ character_name, system_id }] },
        })) },
      };
    }
    const away: [string, number] = ["Away", 2];
    const local: [string, number] = ["Local", 1];
    api.fetchBootstrap.mockResolvedValue(snapshot([away, local, ["Second", 1]]));
    await open(selection === "URL" ? "/?system=S-KSWL" : "/");
    const node = (name: string) => container.querySelector<HTMLButtonElement>(`[data-system="${name}"]`);
    await vi.waitFor(async () => { await flush(); expect(node("S-KSWL")).toHaveTextContent("2"); });
    if (selection === "map") await act(async () => node("S-KSWL")!.click());
    await act(async () => update?.(snapshot([away, local]))); await flush();
    expect(node("S-KSWL")).toHaveTextContent("1");
    expect(useWorkbenchStore.getState().selectedSystemId).toBe(1);
    await act(async () => update?.(snapshot([away]))); await flush();
    expect(node("S-KSWL")).not.toBeInTheDocument();
    expect(node("R-YWID")).toHaveTextContent("1");
    expect(container.querySelector('[data-testid="map"]')).not.toHaveAttribute("data-focus");
    expect(useWorkbenchStore.getState().selectedSystemId).toBeNull();
    await act(async () => update?.(snapshot([]))); await flush();
    expect(container.querySelector('[data-testid="map"]')).toBeEmptyDOMElement();
    await act(async () => update?.(snapshot([local]))); await flush();
    expect(node("S-KSWL")).toHaveTextContent("1");
    expect(useWorkbenchStore.getState().selectedSystemId).toBeNull();
  });
  it("drops a previous map selection when returning after the client went offline", async () => {
    const quiet = { ...empty, map: { ...empty.map, systems: [{ name: "S-KSWL", system_id: 1, x: 1, y: 1 }] } };
    api.fetchBootstrap.mockResolvedValue({ ...quiet, clients: { ...empty.clients, heartbeats: [{
      client_type: "detector_client", online: true, details: { pilot_positions: [{ character_name: "Local", system_id: 1 }] },
    }] } });
    await open();
    const node = () => container.querySelector<HTMLButtonElement>('[data-system="S-KSWL"]');
    await vi.waitFor(async () => { await flush(); expect(node()).toHaveTextContent("1"); });
    await act(async () => node()!.click());
    expect(useWorkbenchStore.getState().selectedSystemId).toBe(1);
    await act(async () => root.render(null));
    api.fetchBootstrap.mockResolvedValue(quiet);
    query.setQueryData(["bootstrap"], quiet);
    await open();
    await vi.waitFor(async () => {
      await flush();
      expect(container.querySelector('[data-testid="map"]')).toBeEmptyDOMElement();
      expect(node()).not.toBeInTheDocument();
      expect(useWorkbenchStore.getState().selectedSystemId).toBeNull();
    });
  });
  it.each(["map", "URL", "outside"])("clears a quiet %s selection when the whole map loses activity", async (selection) => {
    const quiet = { ...empty, map: { ...empty.map, systems: [
      { name: "Origin", system_id: 1, x: 0, y: 0 }, { name: "Transit", system_id: 2, x: 1, y: 0 },
    ], links: selection === "outside" ? [] : [{ from: "Origin", to: "Transit" }] } };
    api.fetchBootstrap.mockResolvedValue({ ...quiet, clients: { ...empty.clients, heartbeats: [{
      client_type: "detector_client", online: true, details: { pilot_positions: [{ character_name: "Local", system_id: 1 }] },
    }] } });
    await open(selection === "map" ? "/" : "/?system=Transit");
    const transit = () => container.querySelector<HTMLButtonElement>('[data-system="Transit"]');
    await vi.waitFor(async () => { await flush(); expect(transit()).toHaveTextContent("0"); });
    if (selection === "map") await act(async () => transit()!.click());
    expect(useWorkbenchStore.getState().selectedSystemId).toBe(2);
    await act(async () => update?.(quiet)); await flush();
    expect(container.querySelector('[data-system="Origin"]')).not.toBeInTheDocument();
    expect(transit()).not.toBeInTheDocument();
    expect(useWorkbenchStore.getState().selectedSystemId).toBeNull();
    expect(container.querySelector('[data-testid="map"]')).not.toHaveAttribute("data-focus");
  });
  it("clears a stale selection on successful polling during a stream outage and shows the next login", async () => {
    const quiet = { ...empty, map: { ...empty.map, systems: [{ name: "A", system_id: 1, x: 0, y: 0 }] } };
    const online = { ...quiet, clients: { ...quiet.clients, heartbeats: [{
      client_type: "detector_client", online: true, details: { pilot_positions: [{ character_name: "Local", system_id: 1 }] },
    }] } };
    api.fetchBootstrap.mockResolvedValue(online);
    await open("/?system=A");
    const node = () => container.querySelector('[data-system="A"]');
    await vi.waitFor(async () => { await flush(); expect(node()).toHaveTextContent("1"); });
    await act(async () => fail?.());
    api.fetchBootstrap.mockResolvedValue(quiet);
    await act(async () => { await query.refetchQueries({ queryKey: ["bootstrap"] }); }); await flush();
    expect(node()).not.toBeInTheDocument();
    expect(useWorkbenchStore.getState().selectedSystemId).toBeNull();
    expect(container.querySelector('[data-testid="map"]')).not.toHaveAttribute("data-focus");
    api.fetchBootstrap.mockResolvedValue(online);
    await act(async () => { await query.refetchQueries({ queryKey: ["bootstrap"] }); }); await flush();
    expect(node()).toHaveTextContent("1");
  });
  it("keeps the existing stream during a failed background GET and ignores its events after unmount", async () => {
    const quiet = { ...empty, map: { ...empty.map, systems: [{ name: "A", system_id: 1, x: 0, y: 0 }] } };
    const online = { ...quiet, clients: { ...quiet.clients, heartbeats: [{
      client_type: "detector_client", online: true, details: { pilot_positions: [{ character_name: "Local", system_id: 1 }] },
    }] } };
    api.fetchBootstrap.mockResolvedValue(quiet);
    await open();
    await vi.waitFor(async () => { await flush(); expect(api.connectAlerts).toHaveBeenCalledTimes(1); });
    const oldStream = update!;
    api.fetchBootstrap.mockRejectedValueOnce(new Error("poll failed"));
    await act(async () => { await query.refetchQueries({ queryKey: ["bootstrap"] }); }); await flush();
    expect(query.getQueryState(["bootstrap"])?.status).toBe("error");
    expect(api.close).not.toHaveBeenCalled();
    await act(async () => oldStream(online)); await flush();
    expect(container.querySelector('[data-system="A"]')).toHaveTextContent("1");
    expect(api.connectAlerts).toHaveBeenCalledTimes(1);
    await act(async () => root.render(null));
    expect(api.close).toHaveBeenCalledOnce();
    query.clear();
    query.setQueryData(["bootstrap"], quiet);
    await act(async () => oldStream(online));
    expect(query.getQueryData<BootstrapPayload>(["bootstrap"])?.clients).toEqual(quiet.clients);
  });
  it.each(["intel_channel", "eve-sentry-detector"])("keeps a system with ongoing %s intel after its pilot goes offline", async (source) => {
    const intel = { ...empty, active_intel: [{ id: "intel", source, system_name: "A", name: "Hostile",
      active: true, metadata: { contact_standing: -5 } }],
      map: { ...empty.map, systems: [{ name: "A", system_id: 1, x: 0, y: 0 }] } };
    api.fetchBootstrap.mockResolvedValue({ ...intel, clients: { ...empty.clients, heartbeats: [{
      client_type: "detector_client", online: true, details: { pilot_positions: [{ character_name: "Local", system_id: 1 }] },
    }] } });
    await open("/?system=A");
    const node = () => container.querySelector('[data-system="A"]');
    await vi.waitFor(async () => { await flush(); expect(node()).toHaveTextContent("1"); });
    await act(async () => update?.(intel)); await flush();
    expect(node()).toHaveTextContent("0");
    expect(useWorkbenchStore.getState().selectedSystemId).toBe(1);
  });
  it("only describes a clear monitoring area when coverage exists", () => {
    expect(intelFeedback(true, false, 1)).toBe("当前监控范围内没有敌对");
    expect(intelFeedback(true, true, 1)).toContain("不代表最新态势");
  });
});
