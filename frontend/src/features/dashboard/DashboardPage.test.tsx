import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DashboardPage } from "./DashboardPage";
import type { BootstrapPayload } from "../workbench/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true;

const apiMocks = vi.hoisted(() => ({
  fetchBootstrap: vi.fn(),
}));

vi.mock("../workbench/api", () => ({
  fetchBootstrap: apiMocks.fetchBootstrap,
}));

describe("DashboardPage", () => {
  afterEach(() => {
    document.body.innerHTML = "";
    vi.clearAllMocks();
  });

  it("summarizes live systems and verified hostile intelligence", async () => {
    const now = Date.now();
    const bootstrap: BootstrapPayload = {
      schema_version: "intel_bootstrap.v1",
      generated_at: new Date(now).toISOString(),
      map: {
        schema_version: "map_snapshot.v1",
        generated_at: new Date(now).toISOString(),
        systems: [{
          name: "S-KSWL",
          system_id: 30003615,
          x: 100,
          y: 120,
          hostile_count: 1,
          kill_count: 2,
        }],
        links: [],
        summary: {},
      },
      reports: [],
      hostile_personnel: [{
        system_name: "S-KSWL",
        system_id: 30003615,
        personnel: [{ name: "Alice", character_id: 101 }],
      }],
      alerts: [{
        id: "live-alert",
        system_name: "S-KSWL",
        system_id: 30003615,
        hostile_count: 7,
        names: ["Alice", "Bob", "Carol", "Dave", "Eve Long Name"],
        verified_characters: [
          {
            character_id: 101,
            name: "Alice",
            zkill: { danger_ratio: 86, ships_destroyed: 420, ships_lost: 23 },
          },
          { character_id: 102, name: "Bob" },
          { character_id: 103, name: "Carol" },
          { character_id: 104, name: "Dave" },
          { character_id: 105, name: "Eve Long Name" },
        ],
        classification: "red",
        level: "high",
        created_at: new Date(now - 5 * 60 * 1000).toISOString(),
      }],
      clients: {
        count: 2,
        heartbeats: [{
          client_id: "monitor-1",
          label: "监控客户端 · 不应被省略的完整名称",
          client_type: "detector_client",
          online: true,
          seen_at: new Date(now - 30_000).toISOString(),
          details: {
            client_version: "1.0.19",
            monitoring: true,
            targets: [
              { character_name: "Scout One", client_id: "target-1", monitoring: true, system_name: "S-KSWL" },
              { character_name: "Scout Two", client_id: "target-2", monitoring: true, system_name: "Kedama" },
            ],
          },
        }, {
          client_id: "alert-1",
          client_type: "alert_client",
          label: "预警端不属于监控覆盖",
          online: true,
          seen_at: new Date(now - 30_000).toISOString(),
        }],
        summary: { count: 2, online_count: 2, stale_count: 0 },
      },
      config: null,
      esi: { enabled: true, authenticated: true },
    };
    apiMocks.fetchBootstrap.mockResolvedValue(bootstrap);
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    await act(async () => {
      root.render(
        <QueryClientProvider client={queryClient}>
          <DashboardPage />
        </QueryClientProvider>,
      );
    });
    await act(async () => {
      await new Promise((resolve) => window.setTimeout(resolve, 0));
    });

    expect(container).toHaveTextContent("工作台");
    expect(container.querySelector('a[href="#coverage"]')).toHaveAccessibleName("跳到监控覆盖");
    expect(container.querySelector(".dashboard-header .overview-metrics")).toBeNull();
    expect(container.querySelector("#coverage")).toHaveTextContent(/在线监控 \d+ 个星系/);
    expect(container.querySelector(".overview-systems-header .overview-metric:first-child dt")).toHaveTextContent("敌对人数");
    expect(container.querySelector(".overview-systems-header .overview-metric:last-child dt")).toHaveTextContent("有敌星系");
    const coverage = container.querySelector(".overview-coverage");
    expect(coverage).toHaveAccessibleName("监控覆盖");
    expect(coverage?.querySelector("summary")).toBeNull();
    expect(coverage?.querySelector('[aria-label="监控节点列表"]')).toBeVisible();
    expect(container.querySelector(".overview-systems-header .overview-metric:first-child dd")).toHaveTextContent("1");
    expect(container.querySelector(".overview-systems-header .overview-metric:last-child dd")).toHaveTextContent("1");
    expect(container).not.toHaveTextContent("监控节点异常");
    expect(container).toHaveTextContent("当前敌对星系");
    expect(container).toHaveTextContent("S-KSWL");
    expect(container).not.toHaveTextContent("威胁度");
    expect(container).toHaveTextContent("最新告警事件");
    expect(container).not.toHaveTextContent("级别");
    expect(container).toHaveTextContent("监控覆盖");
    expect(container.querySelector("#coverage")).toHaveTextContent("2 个节点");
    expect(container).toHaveTextContent("监控节点");
    expect(container).toHaveTextContent("所在星系");
    expect(container).toHaveTextContent("监控节点 1");
    expect(container).toHaveTextContent("监控节点 2");
    expect(container).not.toHaveTextContent("Scout One");
    expect(container).not.toHaveTextContent("Scout Two");
    expect(container).toHaveTextContent("Kedama");
    expect(container).toHaveTextContent("监控中");
    const systemRow = container.querySelector(".overview-system");
    expect(systemRow?.querySelector('a[href="/?system=S-KSWL"]')).toHaveAccessibleName("在星图查看 S-KSWL");
    expect(systemRow?.querySelectorAll("button, a")).toHaveLength(1);
    expect(systemRow?.querySelector(".overview-hostiles")).toHaveTextContent("1 人");
    expect(systemRow).not.toHaveTextContent("Alice");
    expect(container.querySelector(".overview-timeline")).toHaveTextContent("Alice");
    expect(container.querySelector(".overview-timeline")).not.toHaveTextContent("Eve Long Name");
    const eventDetails = container.querySelector<HTMLButtonElement>(".overview-event-roster");
    await act(async () => eventDetails?.click());
    expect(document.body.querySelector('[role="dialog"] .overview-roster-total')).toHaveTextContent("敌对 7 人 · 名单 5 人");
    expect(document.body.querySelector('[role="dialog"] a[href="https://zkillboard.com/character/105/"]')).toHaveTextContent("Eve Long Name");
    expect(container).toHaveTextContent("监控客户端 · 不应被省略的完整名称 · 1.0.19");
    expect(container).not.toHaveTextContent("预警端不属于监控覆盖");

    await act(async () => root.unmount());
  });
});
