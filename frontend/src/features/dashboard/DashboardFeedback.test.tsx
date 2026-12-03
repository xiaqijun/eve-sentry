import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DashboardPage } from "./DashboardPage";
import type { BootstrapPayload } from "../workbench/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const fetchBootstrap = vi.hoisted(() => vi.fn());
vi.mock("../workbench/api", () => ({ fetchBootstrap }));

const emptyBootstrap: BootstrapPayload = {
  schema_version: "intel_bootstrap.v1", generated_at: "2026-09-20T03:00:00Z",
  map: { schema_version: "map.v1", generated_at: "2026-09-20T03:00:00Z", systems: [], links: [], summary: {} },
  reports: [], alerts: [], clients: { count: 0, heartbeats: [], summary: { count: 0, online_count: 0, stale_count: 0 } },
  config: null, esi: { enabled: false, authenticated: false },
};

describe("dashboard data feedback", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  let queryClient: QueryClient;

  beforeEach(() => {
    fetchBootstrap.mockReset();
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  });
  afterEach(async () => {
    await act(async () => root.unmount());
    queryClient.clear();
    container.remove();
  });
  async function renderPage() {
    await act(async () => root.render(<QueryClientProvider client={queryClient}><DashboardPage /></QueryClientProvider>));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  }

  it("does not present zero counts or a clear system while the first request is pending", async () => {
    fetchBootstrap.mockReturnValue(new Promise(() => {}));
    await renderPage();
    expect(container.querySelector('[aria-busy="true"]')).toBeInTheDocument();
    expect(container).toHaveTextContent("加载中");
    expect(container).not.toHaveTextContent("监控范围内无敌对");
    expect(container.querySelector(".overview-metric:first-child dd")).toHaveTextContent("—");
    expect(container.querySelector(".overview-metric:last-child dd")).toHaveTextContent("—");
    expect(container.querySelector(".overview-events")).toBeInTheDocument();
    expect(container.querySelector(".overview-coverage")).toHaveTextContent("加载中");
    expect(container).not.toHaveTextContent("暂无告警");
    expect(container.querySelector("#coverage")).not.toHaveTextContent("0 个节点");
  });

  it("shows an explicit unavailable state after a failed initial request", async () => {
    fetchBootstrap.mockRejectedValue(new Error("offline"));
    await renderPage();
    expect(container).toHaveTextContent("数据暂不可用");
    expect(container).toHaveTextContent("尚未获取实时数据");
    expect(container.querySelector(".overview-events")).toHaveTextContent("数据暂不可用");
    expect(container.querySelector(".overview-coverage")).toHaveTextContent("数据暂不可用");
    expect(container).not.toHaveTextContent("监控范围内无敌对");
  });

  it("distinguishes no monitoring coverage from a confirmed clear system", async () => {
    fetchBootstrap.mockResolvedValue(emptyBootstrap);
    await renderPage();
    expect(container.querySelector(".overview-systems")).toHaveTextContent("暂无在线监控");
    expect(container.querySelector(".overview-coverage")).toHaveTextContent("暂无监控节点");
    expect(container).toHaveTextContent("最近成功获取");
    expect(container.querySelector("#coverage")).toHaveTextContent("暂无在线监控");
    expect(container.querySelector(".overview-metric:first-child dd")).toHaveTextContent("—");
    expect(container).not.toHaveTextContent("监控范围内无敌对");
  });

  it("labels cached data after refresh failure without discarding the last snapshot", async () => {
    const updatedAt = Date.now() - 60_000;
    queryClient.setQueryData(["bootstrap"], {
      ...emptyBootstrap,
      map: {
        ...emptyBootstrap.map,
        systems: [{ name: "S-KSWL", system_id: 30003615, x: 100, y: 120, hostile_count: 2 }],
      },
    }, { updatedAt });
    fetchBootstrap.mockRejectedValue(new Error("offline"));
    await renderPage();
    expect(container.querySelector(".overview-data-warning")).toHaveTextContent("刷新失败，当前显示上次数据");
    expect(container.querySelector(".overview-status time")).toHaveAttribute("datetime", new Date(updatedAt).toISOString());
    expect(container.querySelector(".overview-metric:first-child dd")).toHaveTextContent("2");
  });

  it("supports manual recovery and links to existing pages", async () => {
    fetchBootstrap.mockRejectedValueOnce(new Error("offline")).mockResolvedValue(emptyBootstrap);
    await renderPage();
    const events = container.querySelector(".overview-events");
    const coverage = container.querySelector(".overview-coverage");
    const refresh = [...container.querySelectorAll("button")].find((button) => button.textContent?.includes("刷新实时数据"))!;
    await act(async () => refresh.click());
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(fetchBootstrap).toHaveBeenCalledTimes(2);
    expect(container).toHaveTextContent("最近成功获取");
    expect(container.querySelector(".overview-events")).toBe(events);
    expect(events).toHaveTextContent("暂无告警");
    expect(container.querySelector(".overview-coverage")).toBe(coverage);
    expect(coverage?.querySelector(".overview-empty")).toBeVisible();
    expect(container).not.toHaveTextContent("实时态势数据加载失败");
    expect(container.querySelector('a[href="/"]')).toHaveTextContent("打开星图");
    expect(container.querySelectorAll('a[href="/reports/history"]')).toHaveLength(0);
  });
});
