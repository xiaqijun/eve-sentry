import "@testing-library/jest-dom/vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DashboardPage } from "./DashboardPage";
import type { BootstrapPayload } from "../workbench/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const api = vi.hoisted(() => ({ fetchBootstrap: vi.fn() }));
vi.mock("../workbench/api", () => api);
const snapshot: BootstrapPayload = {
  schema_version: "intel_bootstrap.v1", generated_at: new Date().toISOString(),
  map: { schema_version: "map.v1", generated_at: new Date().toISOString(), systems: [], links: [], summary: {} },
  reports: [], alerts: [{ id: "a", system_name: "S-KSWL", classification: "red", verified_characters: [{ name: "Alice", character_id: 101 }] }],
  clients: { count: 1, summary: { count: 1, online_count: 1, stale_count: 0 }, heartbeats: [{
    client_id: "client-1", client_type: "detector_client", online: true, label: "演示设备",
    details: { monitoring: true, targets: [{ character_name: "Scout", system_name: "S-KSWL", monitoring: true }] },
  }] }, config: null, esi: { enabled: false, authenticated: false },
};
let container: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let query: QueryClient;
beforeEach(() => {
  container = document.createElement("div"); document.body.append(container); root = createRoot(container);
  query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  api.fetchBootstrap.mockResolvedValue(snapshot);
});
afterEach(async () => { await act(async () => root.unmount()); container.remove(); query.clear(); });
async function flush() { await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); }
async function renderPage() {
  await act(async () => root.render(<QueryClientProvider client={query}><DashboardPage /></QueryClientProvider>));
  await flush();
}
describe("dashboard direct actions", () => {
  it("opens node details from the snapshot and handles a disappearing node", async () => {
    await renderPage();
    await act(async () => (container.querySelector('[aria-label="查看监控节点 1详情"]') as HTMLButtonElement).click());
    expect(document.body).toHaveTextContent("Scout");
    expect(document.body).toHaveTextContent("监控节点详情");
    await act(async () => { query.setQueryData(["bootstrap"], { ...snapshot, clients: { ...snapshot.clients, heartbeats: [] } }); });
    await flush();
    expect(document.body).toHaveTextContent("该节点已不在当前列表中，请关闭后刷新查看");
  });
  it("offers the alert roster from its scrolling summary", async () => {
    await renderPage();
    const events = container.querySelector(".overview-timeline");
    expect(events?.querySelector("li")).toHaveTextContent("Alice");
    expect(events?.querySelector("button")).toHaveAccessibleName("查看 S-KSWL 告警名单，1 人");
    expect(container.querySelector("h1")).toHaveTextContent("工作台");
    expect(container).not.toHaveTextContent("最高威胁度");
  });

  it("keeps all monitoring nodes in one keyboard-focusable list", async () => {
    const original = snapshot.clients!.heartbeats[0];
    const heartbeats = Array.from({ length: 12 }, (_, index) => ({
      ...original,
      client_id: `client-${index + 1}`,
    }));
    api.fetchBootstrap.mockResolvedValue({
      ...snapshot,
      clients: { ...snapshot.clients, heartbeats, count: heartbeats.length },
    });

    await renderPage();
    const region = container.querySelector('[aria-label="监控节点列表"]');
    expect(region).toHaveAttribute("tabindex", "0");
    expect(region?.querySelectorAll("tbody tr")).toHaveLength(12);
    expect(region?.querySelector(".ui-pagination")).toBeNull();
  });
});
