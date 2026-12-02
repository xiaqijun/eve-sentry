import { ToastProvider } from "@/components/ui";
import "@testing-library/jest-dom/vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminEsiGatewayPage } from "./AdminEsiGatewayPage";
import type { EsiGatewaySnapshot } from "./types";

const fetchEsiGatewayMock = vi.hoisted(() => vi.fn());
const fetchEsiStatusMock = vi.hoisted(() => vi.fn());
const fetchEsiLoginStatusMock = vi.hoisted(() => vi.fn());
const startEsiLoginMock = vi.hoisted(() => vi.fn());
const apiRequestMock = vi.hoisted(() => vi.fn());

vi.mock("./api", () => ({
  fetchEsiGateway: fetchEsiGatewayMock,
  fetchEsiStatus: fetchEsiStatusMock,
  fetchEsiLoginStatus: fetchEsiLoginStatusMock,
  startEsiLogin: startEsiLoginMock,
  apiRequest: apiRequestMock,
}));

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true;

const snapshot: EsiGatewaySnapshot = {
  gateway: {
    configured: true,
    reachable: true,
    url: "http://10.233.53.17:8787",
    checked_at: "2026-08-28T08:00:00Z",
    health: {
      service: "eve-sentry-esi-gateway",
      version: "1.0",
      uptime_seconds: 3661,
      requests: 12,
      errors: 1,
      cache_hits: 8,
      cache_entries: 4,
      cache_hit_rate: 0.6667,
      rate_limit_per_second: 2,
      latency_ms: { last: 31, average: 94 },
    },
  },
  resolver_cache: {
    personnel: { lookups: 16, hits: 12, misses: 4, hit_rate: 0.75 },
    totals: { lookups: 20, hits: 15, misses: 5, hit_rate: 0.75 },
    entries: { total: 30, active: 28, stale: 2 },
    namespaces: {
      name: {
        lookups: 16,
        hits: 12,
        misses: 4,
        hit_rate: 0.75,
        active_entries: 20,
        stale_entries: 1,
      },
    },
  },
  client_metrics: {
    durations_ms: { get_system: { count: 3, last: 31, p50: 40, p95: 160 } },
  },
};

describe("AdminEsiGatewayPage", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    fetchEsiGatewayMock.mockReset();
    fetchEsiStatusMock.mockReset();
    fetchEsiLoginStatusMock.mockReset();
    startEsiLoginMock.mockReset();
    apiRequestMock.mockReset().mockImplementation(async (path: string) => {
      if (path.endsWith("/personnel-settings")) {
        const values = { mode: "off", background_refresh: true, history_backfill: true, background_max: 4 };
        return { settings: { revision: "environment", values, effective: values, available: true } };
      }
      if (path.endsWith("/test")) return { ok: true };
      return { settings: {
        url: "http://10.233.53.17:8787",
        token_configured: true,
        revision: "environment",
        allowed_urls: ["http://10.233.53.17:8787"],
        editable: true,
      } };
    });
    fetchEsiStatusMock.mockResolvedValue({
      enabled: false,
      authenticated: false,
      config: { client_id_configured: false },
    });
  });

  afterEach(async () => {
    await act(async () => {

      root?.unmount();
    });
    vi.useRealTimers();
    container.remove();
  });

  async function renderPage() {
    await act(async () => {
      root?.render(<ToastProvider><AdminEsiGatewayPage /></ToastProvider>);
      await Promise.resolve();
      await Promise.resolve();
    });
  }

  it("renders gateway status, metrics and endpoint latency", async () => {
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();

    expect(container).toHaveTextContent("网关在线");
    expect(container).toHaveTextContent("ESI 网关接入");
    expect(container).toHaveTextContent("http://10.233.53.17:8787");
    expect(container).toHaveTextContent("12");
    expect(container).toHaveTextContent("67%");
    expect(container).toHaveTextContent("114 名单命中率");
    expect(container).toHaveTextContent("人员名称");
    expect(container).toHaveTextContent("75%");
    expect(container).toHaveTextContent("eve-sentry-esi-gateway");
    expect(container).toHaveTextContent("get_system");
    expect(container).toHaveTextContent("P95 (ms)");
  });

  it("keeps three columns per traffic table and opens the rest of each record in its details", async () => {
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();
    const tables = container.querySelectorAll("#gateway-traffic table");
    expect(Array.from(tables, (table) => Array.from(table.querySelectorAll("th"), (th) => th.textContent))).toEqual([
      ["缓存类型", "查询次数", "命中率"], ["端点", "调用次数", "P95 (ms)"],
    ]);
    for (const [index, label, metric, value] of [[0, "人员名称", "过期条目", "1"], [1, "get_system", "P50 (ms)", "40"]] as const) {
      const trigger = tables[index].querySelector<HTMLButtonElement>("tbody button")!;
      expect(trigger).toHaveAccessibleName(`查看 ${label} 详情`);
      await act(async () => trigger.click());
      const detail = document.querySelector<HTMLElement>('[role="dialog"]')!;
      expect(detail).toHaveAccessibleName(label);
      const field = Array.from(detail.querySelectorAll("dt")).find((item) => item.textContent === metric);
      expect(field?.nextElementSibling).toHaveTextContent(value);
      if (label === "get_system") {
        const cacheHits = Array.from(detail.querySelectorAll("dt")).find((item) => item.textContent === "命中");
        expect(cacheHits?.nextElementSibling).toHaveTextContent("—");
      }
      await act(async () => detail.querySelector<HTMLButtonElement>('button[aria-label="关闭"]')!.click());
    }
  });

  it("opens runtime first and follows a linked section without losing the other panels", async () => {
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();
    const runtime = container.querySelector("#gateway-runtime");
    const personnel = container.querySelector("#gateway-personnel");
    expect(runtime).toBeVisible();
    expect(personnel).not.toBeVisible();
    try {
      await act(async () => {
        window.history.replaceState(null, "", "#gateway-personnel");
        window.dispatchEvent(new HashChangeEvent("hashchange"));
      });
      expect(runtime).not.toBeVisible();
      expect(personnel).toBeVisible();
      expect(container.querySelector('a[href="#gateway-personnel"]')).toHaveAttribute("aria-current", "location");
    } finally {
      window.history.replaceState(null, "", window.location.pathname);
    }
  });

  it("tests the active gateway without submitting settings or a token", async () => {
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();
    const testButton = [...container.querySelectorAll("button")].find((button) => button.textContent === "测试连接");
    expect(testButton).toBeDefined();
    await act(async () => testButton?.click());
    expect(apiRequestMock).toHaveBeenLastCalledWith("/api/v1/admin/esi-gateway/test", { method: "POST" });
    expect(document.querySelector('.toast-success[role="status"]')).toHaveTextContent("连接与鉴权通过");
    expect(container.querySelector(".admin-shell")).not.toHaveTextContent("连接与鉴权通过");
  });

  it("prefills the active address and leaves the token blank when editing", async () => {
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();
    const edit = [...container.querySelectorAll("button")].find((button) => button.textContent === "编辑设置");
    expect(edit).toBeDefined();
    await act(async () => edit?.click());
    const form = document.querySelector('form[aria-label="ESI 网关设置"]');
    expect(form).not.toBeNull();
    expect(form?.querySelector("input[type=password]")).toHaveValue("");
    await act(async () => form?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
    expect(apiRequestMock).toHaveBeenLastCalledWith("/api/v1/admin/esi-gateway/settings", {
      method: "POST",
      body: JSON.stringify({ url: "http://10.233.53.17:8787", revision: "environment" }),
    });
    expect(document.querySelector('.toast-success[role="status"]')).toHaveTextContent("网关设置已保存");
    expect(container.querySelector(".admin-shell")).not.toHaveTextContent("网关设置已保存");
  });

  it("recognizes relay and does not display legacy zero cache or latency", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      ...snapshot.gateway, transport_mode: "relay", health: {
        transport_mode: "relay", relay: { connected: 632, active: 2 },
      },
    } });
    await renderPage();
    expect(container).toHaveTextContent("Relay 网关在线");
    expect(container).toHaveTextContent("当前隧道");
    expect(container).toHaveTextContent("632");
    expect(container).toHaveTextContent("网关业务缓存命中率与上游请求延迟不适用");
    expect(container).not.toHaveTextContent("未启用远端网关");
    expect(container).not.toHaveTextContent("最近上游延迟");
  });

  it("distinguishes direct transport from an unavailable relay", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      configured: false, reachable: false, transport_mode: "direct",
    } });
    await renderPage();
    expect(container).toHaveTextContent("ESI 直连模式");
    expect(container).toHaveTextContent("这不是网关启动失败");
    expect(container).not.toHaveTextContent("网关不可达");
  });

  it("labels retained relay data as old after a failed health probe", async () => {
    vi.useFakeTimers();
    const gateway = { configured: true, reachable: true, transport_mode: "relay" as const,
      health: { relay: { connected: 632, active: 2 } } };
    fetchEsiGatewayMock.mockResolvedValueOnce({ ...snapshot, gateway }).mockResolvedValueOnce({
      ...snapshot, gateway: { configured: true, reachable: false, transport_mode: "relay", error: "timeout" },
    });
    await renderPage();
    await act(async () => { vi.advanceTimersByTime(15_000); await Promise.resolve(); });
    expect(container).toHaveTextContent("Relay 网关不可达");
    expect(container).toHaveTextContent("不代表当前在线");
    expect(container).toHaveTextContent("632");
  });

  it("shows archive disabled and shadow states without inventing counts", async () => {
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();
    expect(container).toHaveTextContent("未启用人员档案");
    const activity = container.querySelector("#gateway-personnel .archive-activity");
    expect(activity?.querySelectorAll("dd")).toHaveLength(7);
    expect(Array.from(activity!.querySelectorAll("dd"), (value) => value.textContent)).toEqual(Array(7).fill("—"));
    expect(activity?.querySelector("table")).toHaveTextContent("暂无任务数据");
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: {
      archive: { mode: "shadow", profiles: 120, due_by_priority: [] },
    } });
    await act(async () => { root?.unmount(); });
    root = createRoot(container);
    await renderPage();
    expect(container).toHaveTextContent("影子模式");
    expect(container).toHaveTextContent("暂无到期刷新任务");
    expect(container).toHaveTextContent("120");
  });

  it("shows archive backoff while retaining successful profile counts", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: {
      archive: { mode: "on", degraded: true, profiles: 42,
        due_by_priority: [{ priority: 1, kind: "affiliation", count: 3, oldest_due_at: 1 }] },
    } });
    await renderPage();
    expect(container).toHaveTextContent("刷新退避中，保留成功缓存");
    expect(container).toHaveTextContent("42");
    expect(container).toHaveTextContent("P1");
    expect(container).toHaveTextContent("affiliation");
  });

  it("shows a recoverable warning when gateway is unavailable", async () => {
    fetchEsiGatewayMock.mockResolvedValue({
      ...snapshot,
      gateway: { ...snapshot.gateway, reachable: false, error: "connection refused" },
    });
    await renderPage();

    expect(container).toHaveTextContent("网关不可达");
    expect(container).toHaveTextContent("connection refused");
  });

  it("keeps the last health snapshot when a later probe cannot reach the gateway", async () => {
    vi.useFakeTimers();
    fetchEsiGatewayMock
      .mockResolvedValueOnce(snapshot)
      .mockResolvedValueOnce({
        gateway: { configured: true, reachable: false, error: "timeout" },
        client_metrics: {},
      });
    await renderPage();

    await act(async () => {
      vi.advanceTimersByTime(15_000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container).toHaveTextContent("网关不可达");
    expect(container).toHaveTextContent("12");
    expect(container).toHaveTextContent("timeout");
  });
});
