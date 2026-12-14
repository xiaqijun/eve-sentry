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
    url: "http://10.42.53.17:8787",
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
  let originalUrl: string;

  beforeEach(() => {
    originalUrl = window.location.href;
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
        url: "http://10.42.53.17:8787",
        token_configured: true,
        revision: "environment",
        allowed_urls: ["http://10.42.53.17:8787"],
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
    window.history.replaceState(null, "", originalUrl);
  });

  async function renderPage() {
    await act(async () => {
      root?.render(<ToastProvider><AdminEsiGatewayPage /></ToastProvider>);
      await Promise.resolve();
      await Promise.resolve();
    });
  }

  async function showDetails(section = "gateway-runtime") {
    const panel = container.querySelector<HTMLElement>(`#${section}`)!;
    expect(panel).toBeVisible();
    if (section === "gateway-traffic") {
      const toggle = panel.querySelector<HTMLButtonElement>('[aria-controls="esi-traffic-details"]')!;
      if (toggle.getAttribute("aria-expanded") === "false") await act(async () => toggle.click());
      expect(panel.querySelector("#esi-traffic-details")).toBeVisible();
    }
    return panel;
  }

  async function openDrawer(label: string) {
    const trigger = container.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!;
    expect(trigger).toBeVisible();
    await act(async () => trigger.click());
    const drawer = document.querySelector<HTMLElement>('[role="dialog"]')!;
    expect(drawer).toHaveAccessibleName(label);
    return drawer;
  }

  function expectKpis(expected: Record<string, string>) {
    const stats = container.querySelector('[aria-label="运行统计"]')!;
    expect(stats).toBeVisible();
    const fields = Object.fromEntries(Array.from(stats.querySelectorAll("dt"), label =>
      [label.textContent, label.nextElementSibling?.textContent?.trim()]));
    expect(fields).toEqual(expected);
    return stats;
  }

  it("keeps requests and cache in a single summary until requested", async () => {
    vi.useFakeTimers();
    fetchEsiGatewayMock.mockResolvedValueOnce(snapshot).mockRejectedValueOnce(new Error("暂时不可用"));
    await renderPage();
    const toggle = container.querySelector<HTMLButtonElement>('[aria-controls="esi-traffic-details"]')!;
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveTextContent("160 ms");
    expect(toggle).toHaveTextContent("75%");
    expect(container.querySelector("#gateway-traffic table")).toBeNull();
    expect(container.querySelector("#gateway-connection")).toBeVisible();
    expect(container.querySelector("#gateway-personnel")).toBeVisible();
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(toggle).toHaveTextContent("上次");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await act(async () => toggle.click());
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(container.querySelectorAll("#gateway-traffic table")).toHaveLength(2);
    await act(async () => toggle.click());
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(container.querySelector("#esi-traffic-details")).not.toBeVisible();
  });

  it("opens diagnostics directly from the traffic link", async () => {
    window.history.replaceState(null, "", "#gateway-traffic");
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();
    expect(container.querySelector("#esi-traffic-details")).toBeVisible();
    expect(container.querySelectorAll("#gateway-traffic table")).toHaveLength(2);
  });

  it("shows gateway KPIs and interactive request and cache metrics together", async () => {
    fetchEsiGatewayMock.mockResolvedValue({
      ...snapshot,
      gateway: { ...snapshot.gateway, health: { ...snapshot.gateway.health, total_requests: 429, upstream_requests: 30 } },
      client_metrics: { endpoints: { get_character: { requests: 73, remote_requests: 6, p95_ms: 219 }, get_system: { requests: 0 } } },
      resolver_cache: { namespaces: { name: { lookups: 54, hits: 12, hit_rate: 0.2222 }, alliance: { lookups: 0 } } },
    });
    await renderPage();
    const values = { "网关请求总数": "429", "网关缓存命中率": "67%", "平均上游延迟": "94 ms", "网关错误": "1" };
    expectKpis(values);
    await showDetails("gateway-traffic");
    const endpoints = container.querySelector('[aria-label="端点请求"]')!;
    const cache = container.querySelector('[aria-label="业务缓存"]')!;
    expect(endpoints).toBeVisible();
    const rows = (panel: Element) => Array.from(panel.querySelectorAll("tbody tr"), row =>
      Array.from(row.querySelectorAll("th,td"), cell => cell.textContent?.trim()));
    expect(rows(endpoints)).toEqual([["get_character", "73", "219"], ["get_system", "0", "—"]]);
    expect(cache).toBeVisible();
    expect(rows(cache)).toEqual([["人员名称", "54", "22%"], ["联盟资料", "0", "—"]]);
    expect(container.querySelectorAll("#gateway-traffic table")).toHaveLength(2);
  });

  it("shows foreground archive usage without double counting memory misses that hit PostgreSQL", async () => {
    fetchEsiGatewayMock.mockResolvedValue({
      ...snapshot,
      gateway: { ...snapshot.gateway, transport_mode: "relay" },
      resolver_cache: {
        totals: { lookups: 0, hits: 0, misses: 0, hit_rate: 0 },
        personnel: { lookups: 0, hits: 0, misses: 0, hit_rate: 0 },
        archive: {
          mode: "on",
          hot_hits: 30, hot_misses: 20, archive_hits: 15,
          hot_profile_hits: 10, hot_profile_misses: 10, archive_profile_hits: 1,
        },
      },
    });
    await renderPage();
    await showDetails("gateway-traffic");
    const panel = container.querySelector('[aria-label="业务缓存"]')!;
    expect(container.querySelector(".esi-traffic-stat:nth-child(2) strong")).toHaveTextContent("80%");
    expect(panel.querySelector(".esi-legend")).toHaveTextContent(/命中\s*56\s*未命中\s*14/);
    const rows = Array.from(panel.querySelectorAll("tbody tr"), row =>
      Array.from(row.querySelectorAll("th,td"), cell => cell.textContent?.trim()));
    expect(rows).toEqual([["人员名称", "50", "90%"], ["角色资料", "20", "55%"]]);
    const traffic = await openDrawer("档案命中统计");
    expect(traffic).toHaveTextContent(/名称查询\s*50/);
    expect(traffic).toHaveTextContent(/名称命中率\s*90%/);
  });

  it("distinguishes archive cold start from real lookups with zero hits", async () => {
    const empty = { ...snapshot, resolver_cache: {
      totals: { lookups: 300, hits: 300, misses: 0, hit_rate: 1 },
      archive: { mode: "on" as const, profiles: 2464 },
    } };
    fetchEsiGatewayMock.mockResolvedValueOnce(empty).mockResolvedValueOnce({
      ...empty, resolver_cache: { ...empty.resolver_cache, archive: { ...empty.resolver_cache.archive, hot_misses: 2 } },
    });
    await renderPage();
    await showDetails("gateway-traffic");
    const panel = container.querySelector('[aria-label="业务缓存"]')!;
    expect(container.querySelector(".esi-traffic-stat:nth-child(2) strong")).toHaveTextContent("—");
    expect(container.querySelector(".esi-traffic-stat:nth-child(2)")).not.toHaveTextContent("0%");
    const refresh = Array.from(container.querySelectorAll("button")).find(button => button.textContent === "刷新观测")!;
    await act(async () => refresh.click());
    expect(container.querySelector(".esi-traffic-stat:nth-child(2) strong")).toHaveTextContent("0%");
    expect(panel.querySelector(".esi-legend")).toHaveTextContent(/命中\s*0\s*未命中\s*2/);
  });

  it("keeps measured zeros and unavailable gateway values distinct", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: { ...snapshot.gateway, health: {
      requests: 0, upstream_requests: 25, cache_hit_rate: 0,
    } } });
    await renderPage();
    expectKpis({ "网关请求总数": "0", "网关缓存命中率": "0%", "平均上游延迟": "—", "网关错误": "—" });
  });

  it("shows aggregate direct transport requests without inventing endpoints", async () => {
    fetchEsiGatewayMock.mockResolvedValue({
      ...snapshot,
      gateway: { configured: false, reachable: true, transport_mode: "direct" },
      client_metrics: {},
      transport_metrics: { requests: 812, attempts: 804, success: 790, final_errors: 22, sample_count: 14, p95_ms: 577 },
    });
    await renderPage();
    await showDetails("gateway-traffic");
    const transport = container.querySelector('[aria-label="传输请求"]');
    expect(transport).toBeVisible();
    expect(transport).toHaveTextContent("812");
    expect(container.querySelector(".esi-traffic-toggle")).toHaveTextContent("577 ms");
    expect(container.querySelector('[aria-label="端点请求"]')).toBeNull();
  });

  it("shows measured relay endpoint calls and windowed P95 without substituting transport totals", async () => {
    const gateway = { ...snapshot.gateway, transport_mode: "relay" as const };
    fetchEsiGatewayMock.mockResolvedValueOnce({
      ...snapshot, gateway,
      transport_metrics: { requests: 812, sample_count: 14, p95_ms: 577 },
      client_metrics: { endpoints: {
        get_character: { requests: 21, p95_ms: 0 }, get_system: { requests: 9, p95_ms: null },
      } },
    }).mockResolvedValueOnce({
      ...snapshot, gateway: { ...gateway, reachable: false, health: undefined }, client_metrics: {},
      transport_metrics: { requests: 812, sample_count: 14, p95_ms: 577 },
    });
    await renderPage();
    await showDetails("gateway-traffic");
    const panel = container.querySelector('[aria-label="端点请求"]');
    expect(panel).toBeVisible();
    expect(panel).toHaveTextContent("调用次数");
    expect(panel).toHaveTextContent("近 5 分钟");
    const rows = Array.from(panel!.querySelectorAll("tbody tr"), row =>
      Array.from(row.querySelectorAll("th,td"), cell => cell.textContent?.trim()));
    expect(rows).toEqual([["get_character", "21", "0"], ["get_system", "9", "—"]]);
    expect(panel).not.toHaveTextContent("812");
    const refresh = Array.from(container.querySelectorAll("button")).find(button => button.textContent === "刷新观测")!;
    await act(async () => refresh.click());
    expect(panel).toHaveTextContent("暂无端点统计");
    expect(panel).not.toHaveTextContent("get_character");
    expect(container.querySelector('[aria-label="传输请求"]')).toBeNull();
  });

  it("ranks measured P95 above missing samples and preserves the selected metric on refresh", async () => {
    const gateway = { ...snapshot.gateway, transport_mode: "relay" as const };
    const endpoints = {
      unknown: { requests: 40, p95_ms: null }, fast: { requests: 20, p95_ms: 0 },
      normal: { requests: 12, p95_ms: 50 }, slow: { requests: 1, p95_ms: 100 },
    };
    fetchEsiGatewayMock.mockResolvedValueOnce({ ...snapshot, gateway, client_metrics: { endpoints } })
      .mockResolvedValueOnce({ ...snapshot, gateway, client_metrics: { endpoints: {
        ...endpoints, normal: { requests: 13, p95_ms: 200 },
      } } });
    await renderPage();
    await showDetails("gateway-traffic");
    const panel = container.querySelector('[aria-label="端点请求"]')!;
    const names = () => Array.from(panel.querySelectorAll("tbody button"), row => row.textContent);
    const latency = panel.querySelector<HTMLButtonElement>('button[aria-label="按 P95 延迟降序"]')!;
    const count = panel.querySelector<HTMLButtonElement>('button[aria-label="按调用次数降序"]')!;
    expect(names()).toEqual(["unknown", "fast", "normal", "slow"]);
    expect(count).toHaveAttribute("aria-pressed", "true");
    await act(async () => latency.click());
    expect(names()).toEqual(["slow", "normal", "fast", "unknown"]);
    expect(panel.querySelectorAll(".esi-latency .esi-data-bar")).toHaveLength(3);
    expect(panel.querySelector("tbody tr:nth-child(2) .esi-data-bar span")).toHaveStyle({ width: "50%" });
    expect(panel.querySelector("tbody tr:nth-child(3) .esi-data-bar span")).toHaveStyle({ width: "0%" });
    const refresh = container.querySelector<HTMLButtonElement>('button[aria-label="刷新观测"]')!;
    await act(async () => refresh.click());
    expect(container.querySelector("#esi-traffic-details")).toBeVisible();
    expect(latency).toHaveAttribute("aria-pressed", "true");
    expect(names()).toEqual(["normal", "slow", "fast", "unknown"]);
    await act(async () => count.click());
    expect(names()).toEqual(["unknown", "fast", "normal", "slow"]);
  });

  it("keeps the relay endpoint panel empty before the first observed call", async () => {
    fetchEsiGatewayMock.mockResolvedValue({
      ...snapshot, gateway: { ...snapshot.gateway, transport_mode: "relay" },
      client_metrics: { endpoints: {} },
      transport_metrics: { requests: 17, sample_count: 0, p95_ms: null },
    });
    await renderPage();
    await showDetails("gateway-traffic");
    const panel = container.querySelector('[aria-label="端点请求"]');
    expect(panel).toBeVisible();
    expect(panel).toHaveTextContent("暂无端点统计");
    expect(panel?.querySelector("tbody")).toBeNull();
    expect(container.querySelector('[aria-label="传输请求"]')).toBeNull();
  });

  it("labels legacy endpoint duration counts as samples, even with an empty endpoint map", async () => {
    fetchEsiGatewayMock.mockResolvedValue({
      ...snapshot,
      client_metrics: { endpoints: {}, durations_ms: { get_system: { count: 13, p95: 74 } } },
    });
    await renderPage();
    await showDetails("gateway-traffic");
    const endpoints = container.querySelector('[aria-label="端点请求"]');
    expect(endpoints).toBeVisible();
    expect(endpoints).toHaveTextContent("样本数");
    expect(endpoints).toHaveTextContent("get_system");
    expect(endpoints).toHaveTextContent("13");
    expect(endpoints).toHaveTextContent("74");
    expect(container.querySelector('[aria-label="传输请求"]')).toBeNull();
  });

  it("uses the Sentry cache for direct or local transport", async () => {
    const direct = { ...snapshot, gateway: { ...snapshot.gateway, configured: false, transport_mode: "direct" } };
    fetchEsiGatewayMock.mockResolvedValueOnce(direct)
      .mockResolvedValueOnce({ ...direct, gateway: { configured: false, reachable: false },
        resolver_cache: { totals: { lookups: 0, hit_rate: 0 }, entries: { active: 0 } } });
    await renderPage();
    expectKpis({ "缓存查询": "20", "缓存命中率": "75%", "有效条目": "28", "过期条目": "2" });
    const refresh = Array.from(container.querySelectorAll("button")).find(button => button.textContent === "刷新观测")!;
    await act(async () => refresh.click());
    expectKpis({ "缓存查询": "0", "缓存命中率": "—", "有效条目": "0", "过期条目": "—" });
  });

  it("marks retained relay KPIs after an unsuccessful health probe", async () => {
    vi.useFakeTimers();
    const relay = { ...snapshot.gateway, transport_mode: "relay", health: { relay: {
      connected: 135, active: 0, stream_errors: 3,
    } } };
    fetchEsiGatewayMock.mockResolvedValueOnce({ ...snapshot, gateway: relay })
      .mockResolvedValueOnce({ ...snapshot, gateway: { configured: true, reachable: false, transport_mode: "relay", error: "timeout" } });
    await renderPage();
    const runtime = await showDetails();
    expect(runtime).not.toHaveTextContent("上次观测数据");
    expect(runtime).toHaveTextContent("累计连接135");
    expect(runtime).toHaveTextContent("当前隧道0");
    await act(async () => { vi.advanceTimersByTime(15_000); });
    expect(runtime).toHaveTextContent("上次观测数据");
    expect(runtime.querySelector('dt[aria-label="连接失败"] + dd')).toHaveTextContent("— / —");
    expect(runtime.querySelector('dt[aria-label="流传输异常"] + dd')).toHaveTextContent("— / 3");
  });

  it("shows the connection, runtime, errors and traffic summary without tabs", async () => {
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();
    const regions = container.querySelectorAll('section[aria-label="ESI 网关接入"]');
    expect(regions).toHaveLength(1);
    const connection = regions[0];
    expect(connection.querySelector(".esi-identity")).toHaveTextContent("网关在线");
    expect(connection.querySelector(".esi-settings")).toHaveTextContent(snapshot.gateway.url!);
    expect(connection.querySelector(".esi-settings")).toHaveTextContent("已配置");
    for (const label of ["编辑设置", "测试连接"]) {
      const button = Array.from(connection.querySelectorAll("button")).find(button => button.textContent === label);
      expect(button).toBeVisible();
      expect(button).toBeEnabled();
    }
    expect(container.querySelector('[role="tablist"]')).toBeNull();
    expect(container.querySelector("#gateway-runtime")).toHaveAccessibleName("运行状态");
    for (const selector of ["#gateway-runtime", "#gateway-errors", '[aria-label="运行统计"]',
      '[aria-controls="esi-traffic-details"]']) {
      expect(container.querySelector(selector)).toBeVisible();
    }
    for (const id of ["gateway-connection", "gateway-personnel"]) {
      const service = container.querySelector(`#${id}`)!;
      expect(service.tagName).toBe("SECTION");
      expect(service).toBeVisible();
      expect(service.querySelector("summary, details, [aria-expanded]")).toBeNull();
    }
  });

  it("shows the authorization action and keeps personnel settings open on refresh", async () => {
    vi.useFakeTimers();
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    fetchEsiStatusMock.mockResolvedValue({ authenticated: true, character_id: 123, config: { client_id_configured: true } });
    startEsiLoginMock.mockResolvedValue({ status: "pending" });
    fetchEsiLoginStatusMock.mockResolvedValue({ status: "authenticated" });
    await renderPage();
    const auth = container.querySelector("#gateway-connection")!;
    expect(auth).toHaveTextContent("123");
    const authorize = Array.from(auth.querySelectorAll("button")).find(button => button.textContent === "重新授权")!;
    expect(authorize).toBeEnabled();
    await act(async () => authorize.click());
    expect(auth).toHaveTextContent("等待授权");
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(auth).toHaveTextContent("已连接");
    const drawer = await openDrawer("人员档案配置");
    expect(drawer.querySelector("form")).toBeVisible();
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(drawer).toBeVisible();
    expect(fetchEsiGatewayMock).toHaveBeenCalledTimes(2);
  });

  it("updates affiliation coverage on the gateway poll without resetting unsaved switches", async () => {
    vi.useFakeTimers();
    const now = Date.parse(snapshot.gateway.checked_at!) / 1000;
    const values = { mode: "on", organization_mode: "on", background_refresh: true, history_backfill: true, background_max: 4 };
    apiRequestMock.mockImplementation(async () => ({ settings: {
      revision: "test", values, effective: values, available: true, writable: true,
    } }));
    const sample = { sampled_at: now, pending: 25, last_minute: 12, last_at: now - 6, next_due_at: now - 30 };
    const archive = { profiles: 100, hot_profiles: 8, mode: "on", pending_names: 45, refresh_success: 300,
      scheduling: { background_refresh: true }, affiliation_refresh: sample };
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: { archive } });
    await renderPage();
    const summary = container.querySelector('#gateway-personnel [aria-label="军团归属刷新"]')!;
    expect(summary).toBeVisible();
    expect(apiRequestMock.mock.calls.filter(([path]) => path.endsWith("/personnel-settings"))).toHaveLength(0);
    expect(summary).toHaveTextContent("75%");
    const heading = container.querySelector("#gateway-personnel h2");
    expect(heading).toHaveTextContent("100 人");
    expect(heading).not.toHaveTextContent("内存缓存");
    expect(heading).toHaveTextContent("自动刷新");
    expect(summary).toHaveTextContent("归属有效");
    expect(summary.querySelector('[role="progressbar"]')).toHaveAccessibleName("军团归属有效占比");
    expect(summary).toHaveTextContent("75 人");
    expect(summary).toHaveTextContent("待刷新25");
    expect(summary).toHaveTextContent("刷新/分12");
    expect(summary).toHaveTextContent(new Date((now - 6) * 1000).toLocaleTimeString("zh-CN", { hour12: false }));
    const drawer = await openDrawer("人员档案配置");
    expect(drawer.querySelector('[aria-label="军团归属刷新"]')).toBeNull();
    const toggle = drawer.querySelector<HTMLButtonElement>('[aria-label="档案后台刷新"]')!;
    await act(async () => toggle.click());
    expect(drawer).toHaveTextContent("有未保存修改");
    expect(summary).not.toHaveTextContent("后台已暂停");
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: { archive: {
      ...archive, affiliation_refresh: { ...sample, pending: 0, last_minute: 0, next_due_at: now + 900 },
    } } });
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(summary.querySelector('[role="progressbar"]')).toHaveAttribute("aria-valuenow", "100");
    expect(summary).toHaveTextContent("待刷新0");
    expect(summary).toHaveTextContent("刷新/分0");
    expect(summary).not.toHaveTextContent("等待刷新");
    expect(summary).toHaveTextContent("到期");
    expect(drawer).toHaveTextContent("有未保存修改");
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(apiRequestMock.mock.calls.filter(([path]) => path.endsWith("/personnel-settings"))).toHaveLength(1);
  });

  it("distinguishes empty, paused, backoff and stale affiliation observations", async () => {
    vi.useFakeTimers();
    const now = Date.parse(snapshot.gateway.checked_at!) / 1000;
    const sample = { sampled_at: now, pending: 0, last_minute: 0, last_at: null, next_due_at: null };
    const archive = { profiles: 0, affiliation_refresh: sample, scheduling: { background_refresh: false } };
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: { archive } });
    await renderPage();
    const panel = container.querySelector('#gateway-personnel [aria-label="军团归属刷新"]')!;
    expect(container.querySelector("#gateway-personnel h2")).toHaveTextContent("后台已暂停");
    expect(panel).toHaveTextContent("暂无档案");
    expect(panel.querySelector('[role="progressbar"]')).not.toHaveAttribute("aria-valuenow");
    expect(panel.querySelector('[role="progressbar"]')).toHaveTextContent(/^0$/);
    expect(panel).toHaveTextContent("上次刷新—");
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: { archive: {
      ...archive, scheduling: { background_refresh: true }, degraded: true,
    } } });
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(container.querySelector("#gateway-personnel h2")).toHaveTextContent("刷新退避中");
    expect(panel).not.toHaveTextContent("100%");
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: { archive: {
      ...archive, affiliation_refresh: { ...sample, sampled_at: now - 91 },
    } } });
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(panel).toHaveTextContent("统计已过期");
  });

  it("renders gateway status, metrics and endpoint latency", async () => {
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();

    expect(container).toHaveTextContent("网关在线");
    expect(container).toHaveTextContent("http://10.42.53.17:8787");
    const runtime = await showDetails();
    expect(runtime).toHaveTextContent("eve-sentry-esi-gateway");
    expect(runtime).toHaveTextContent("67%");
    const traffic = await showDetails("gateway-traffic");
    expect(container).toHaveTextContent("12");
    expect(await openDrawer("名单缓存统计")).toHaveTextContent("名单命中率");
    expect(traffic).toHaveTextContent("人员名称");
    expect(traffic).toHaveTextContent("75%");
    expect(traffic).toHaveTextContent("get_system");
    expect(traffic).toHaveTextContent("P95 (ms)");
  });

  it("keeps three columns per traffic table and opens the rest of each record in its details", async () => {
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();
    await showDetails("gateway-traffic");
    const tables = container.querySelectorAll("#gateway-traffic table");
    expect(Array.from(tables, (table) => Array.from(table.querySelectorAll("th"), (th) => th.textContent))).toEqual([
      ["端点", "样本数", "P95 (ms)"], ["缓存类型", "查询次数", "命中率"],
    ]);
    for (const [index, label, metric, value] of [[1, "人员名称", "过期条目", "1"], [0, "get_system", "P50 (ms)", "40"]] as const) {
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

  it("navigates to linked settings and keeps the rest of the page visible across refreshes", async () => {
    vi.useFakeTimers();
    window.history.replaceState(null, "", "#gateway-connection");
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();
    const auth = container.querySelector("#gateway-connection");
    expect(auth).toBeVisible();
    await act(async () => {
      window.history.replaceState(null, "", "#gateway-personnel");
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    const personnel = container.querySelector("#gateway-personnel");
    expect(personnel).toHaveAccessibleName("人员档案");
    expect(personnel).toBeVisible();
    await act(async () => { vi.advanceTimersByTime(15_000); });
    expect(auth).toBeVisible();
    expect(personnel).toBeVisible();
    expect(container.querySelector("#gateway-runtime")).toBeVisible();
    expect(container.querySelector("#gateway-traffic")).toBeVisible();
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
      body: JSON.stringify({ url: "http://10.42.53.17:8787", revision: "environment" }),
    });
    expect(document.querySelector('.toast-success[role="status"]')).toHaveTextContent("网关设置已保存");
    expect(container.querySelector(".admin-shell")).not.toHaveTextContent("网关设置已保存");
  });

  describe("inline gateway settings", () => {
    const settingsPath = "/api/v1/admin/esi-gateway/settings";
    const current = snapshot.gateway.url!;
    const alternate = "http://10.42.53.18:8787";

    function configureSettings(editable = true) {
      const fallback = apiRequestMock.getMockImplementation()!;
      apiRequestMock.mockImplementation(async (path, options) => {
        if (path !== settingsPath) return fallback(path, options);
        const updated = options?.body ? JSON.parse(options.body) : undefined;
        return { settings: {
          url: updated?.url ?? current, token_configured: true, revision: "configured-1",
          allowed_urls: [current, alternate], editable,
        } };
      });
      fetchEsiGatewayMock.mockResolvedValue(snapshot);
    }

    function buttonIn(parent: Element, label: string) {
      const button = [...parent.querySelectorAll("button")].find(item => item.textContent?.trim() === label);
      expect(button).toBeDefined();
      return button!;
    }

    async function editSettings() {
      const connection = container.querySelector('section[aria-label="ESI 网关接入"]')!;
      await act(async () => buttonIn(connection, "编辑设置").click());
      const form = connection.querySelector<HTMLFormElement>('form[aria-label="ESI 网关设置"]');
      expect(form).toBeVisible();
      expect(form!.closest('[role="dialog"], dialog')).toBeNull();
      return form!;
    }

    async function selectAlternate(form: HTMLFormElement) {
      // Radix scrolls the active option into view when keyboard focus changes.
      const scroll = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollIntoView");
      if (!scroll) Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
      try {
        const trigger = form.querySelector<HTMLButtonElement>('[role="combobox"][aria-label="网关地址"]')!;
        const pressEnter = (element: Element) => act(async () => {
          element.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
        });
        await pressEnter(trigger);
        const option = [...document.querySelectorAll('[role="option"]')].find(item => item.textContent === alternate);
        expect(option).toBeDefined();
        await pressEnter(option!);
        expect(trigger).toHaveTextContent(alternate);
      } finally {
        if (!scroll) Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
      }
    }

    async function enterToken(form: HTMLFormElement, value: string) {
      const input = form.querySelector<HTMLInputElement>('input[type="password"]')!;
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    }

    it("discards the draft address and token on cancel and returns focus to edit", async () => {
      configureSettings();
      await renderPage();
      const form = await editSettings();
      await selectAlternate(form);
      await enterToken(form, "a".repeat(32));
      await act(async () => buttonIn(form, "取消").click());
      expect(form).not.toBeInTheDocument();
      await vi.waitFor(() => expect(buttonIn(container, "编辑设置")).toHaveFocus());
      expect(apiRequestMock.mock.calls.some(([, options]) => options?.method === "POST")).toBe(false);
      const reopened = await editSettings();
      expect(reopened.querySelector('[role="combobox"]')).toHaveTextContent(current);
      expect(reopened.querySelector('input[type="password"]')).toHaveValue("");
    });

    it("requires a new valid token for a different address and submits the configuration revision", async () => {
      configureSettings();
      await renderPage();
      const form = await editSettings();
      await selectAlternate(form);
      const save = buttonIn(form, "测试并保存");
      expect(save).toBeDisabled();
      await enterToken(form, "t".repeat(31));
      expect(save).toBeDisabled();
      await enterToken(form, "令".repeat(32));
      expect(save).toBeDisabled();
      const token = "t".repeat(32);
      await enterToken(form, token);
      expect(save).toBeEnabled();
      await act(async () => save.click());
      const writes = apiRequestMock.mock.calls.filter(([, options]) => options?.method === "POST");
      expect(writes).toHaveLength(1);
      expect(writes[0][0]).toBe(settingsPath);
      expect(JSON.parse(writes[0][1].body)).toEqual({ url: alternate, revision: "configured-1", token });
      expect(form).not.toBeInTheDocument();
    });

    it("shows the configured address and token state without actions when settings are read-only", async () => {
      configureSettings(false);
      await renderPage();
      const settings = container.querySelector('[aria-label="网关设置"]')!;
      expect(settings).toHaveTextContent(current);
      expect(settings).toHaveTextContent("已配置");
      expect(settings).not.toHaveTextContent("编辑设置");
      expect(settings).not.toHaveTextContent("测试连接");
    });
  });

  it("uses health for missing transport mode but respects explicit modes on refresh", async () => {
    vi.useFakeTimers();
    const gateway = {
      ...snapshot.gateway,
      health: { ...snapshot.gateway.health, transport_mode: "relay", relay: { connected: 25, active: 2 } },
    };
    fetchEsiGatewayMock
      .mockResolvedValueOnce({ ...snapshot, gateway })
      .mockResolvedValueOnce({ ...snapshot, gateway: { ...gateway, transport_mode: "legacy" } })
      .mockResolvedValueOnce({ ...snapshot, gateway: { ...gateway, transport_mode: "direct" } });
    await renderPage();
    expect(container).toHaveTextContent("Relay 网关在线");
    expect(container).toHaveTextContent("当前隧道2");
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(container).not.toHaveTextContent("Relay 网关在线");
    expect(container).not.toHaveTextContent("当前隧道");
    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(container).toHaveTextContent("ESI 直连模式");
    expect(container).not.toHaveTextContent("当前隧道");
  });

  it("recognizes relay and does not display legacy zero cache or latency", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      ...snapshot.gateway, transport_mode: "relay", health: {
        transport_mode: "relay", relay: { connected: 632, active: 2 },
      },
    } });
    await renderPage();
    expect(container).toHaveTextContent("Relay 网关在线");
    await showDetails();
    expect(container).toHaveTextContent("当前隧道");
    expect(container).toHaveTextContent("632");
    await showDetails("gateway-traffic");
    expect(container.querySelector('[aria-label="业务缓存"]')).toHaveTextContent("Sentry");
    expect(container).not.toHaveTextContent("未启用远端网关");
    expect(container).not.toHaveTextContent("最近上游延迟");
  });

  it("separates Relay reachability, upstream probes and recent errors from cumulative counts", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      ...snapshot.gateway, transport_mode: "relay",
      health: { relay: { busy: 44, busy_5m: 3, rejected: 11, rejected_5m: 0, stream_errors: 2 } },
      probe: { status: "transport", elapsed_ms: 253, attempts: 4, successes: 3 },
      rate_limits: { http_420: 2, http_429: 5, remaining_seconds: 93, cooldown_blocks: 24,
        operations: { get_system: 7 }, blocked_operations: { get_system: 2, get_character: 22 } },
    } });
    await renderPage();
    expect(container).toHaveTextContent("Relay 网关在线");
    expect(container).toHaveTextContent("Jita 探测已暂停");
    const runtime = await showDetails();
    expect(runtime).toHaveTextContent("连接或传输失败");
    expect(runtime).toHaveTextContent("253 ms");
    expect(runtime).toHaveTextContent("75%（3/4）");
    const errors = await showDetails("gateway-errors");
    expect(runtime.querySelector(".esi-probe .esi-hit-ring")).toHaveStyle({ "--esi-hit-angle": "0.75turn" });
    const busy = errors.querySelector('dt[aria-label="隧道繁忙"] + dd')!;
    expect(busy).toHaveTextContent("3 / 44");
    expect(busy.querySelector("i")).toHaveStyle({ width: "100%" });
    expect(errors.querySelector('dt[aria-label="连接拒绝"] + dd')).toHaveTextContent("0 / 11");
    expect(errors.querySelector('dt[aria-label="流传输异常"] + dd')).toHaveTextContent("— / 2");
    expect(errors).toHaveTextContent("HTTP 4202");
    expect(errors).toHaveTextContent("HTTP 4295");
    expect(errors).toHaveTextContent("冷却拦截24");
    expect(errors).toHaveTextContent("冷却剩余93 秒");
    const limitBars = errors.querySelectorAll<HTMLElement>(".esi-limits .esi-error-bar i");
    expect(limitBars).toHaveLength(3);
    expect(parseFloat(limitBars[0].style.width)).toBeCloseTo(2 / 24 * 100);
    expect(parseFloat(limitBars[1].style.width)).toBeCloseTo(5 / 24 * 100);
    expect(limitBars[2]).toHaveStyle({ width: "100%" });
    const toggle = errors.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')!;
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(toggle).toHaveAccessibleName("受限接口 2");
    await act(async () => toggle.click());
    const affected = document.querySelector('[role="dialog"]')!;
    expect(affected).toHaveAccessibleName("受限接口");
    expect(affected).toHaveTextContent("get_system7 次限流 · 2 次拦截");
    expect(affected).toHaveTextContent("get_character22 次拦截");
  });

  it("distinguishes requests and attempts from completed connections and skipped probes", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      ...snapshot.gateway, transport_mode: "relay",
      health: { relay: { requests: 25, attempts: 21, connected: 19, connect_errors: 1, stream_errors: 2 } },
      probe: { status: "busy", attempts: 7, successes: 6 },
    } });
    await renderPage();
    const tunnel = container.querySelector(".esi-tunnels")!;
    expect(tunnel).toHaveTextContent("请求 25");
    expect(tunnel).toHaveTextContent("尝试 21");
    expect(tunnel.querySelector(".esi-ratio")).toHaveTextContent("建连率95%（19/20）");
    expect(tunnel.querySelector(".esi-hit-ring")).toHaveStyle({ "--esi-hit-angle": "0.95turn" });
    const probe = container.querySelector(".esi-probe")!;
    expect(probe).toHaveTextContent("累计探测7");
    expect(probe).toHaveTextContent("已跳过");
    expect(probe.querySelector(".esi-ratio")).toHaveTextContent("85.7%（6/7）");
    expect(probe.querySelector(".esi-totals")).toHaveTextContent("成功6失败1");
  });

  it("does not round a real failure to a perfect connection rate", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      ...snapshot.gateway, transport_mode: "relay",
      health: { relay: { requests: 12001, attempts: 12001, connected: 12000, connect_errors: 1 } },
      probe: { status: "transport", attempts: 4, successes: 0 },
    } });
    await renderPage();
    const tunnel = container.querySelector(".esi-tunnels")!;
    expect(tunnel.querySelector(".esi-ratio")).toHaveTextContent(">99.9%");
    expect(tunnel.querySelector('.esi-count[title="12,000"]')).toHaveTextContent("1.2万");
    expect(container.querySelector(".esi-probe .esi-ratio")).toHaveTextContent("成功率0%");
    expect(container.querySelector(".esi-probe .esi-totals")).toHaveTextContent("成功0失败4");
  });

  it("leaves incomplete or empty outcomes unscored and preserves measured zeroes", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      ...snapshot.gateway, transport_mode: "relay",
      health: { relay: { requests: 5, attempts: 0, connected: 3 } },
      probe: { status: "pending", attempts: 0, successes: 0 },
    } });
    await renderPage();
    expect(container.querySelector(".esi-tunnels .esi-ratio")).toHaveTextContent("建连率—");
    expect(container.querySelector(".esi-tunnels")).toHaveTextContent("尝试 0");
    expect(container.querySelector(".esi-probe .esi-ratio")).toHaveTextContent("成功率—");
    expect(container.querySelector(".esi-reading .esi-hit-ring")).toBeNull();
  });

  it("shows the configured tunnel capacity and real probe samples with the latest success", async () => {
    const successAt = "2026-09-01T02:00:00Z";
    const lastCheck = "2026-09-01T02:10:00Z";
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      ...snapshot.gateway, transport_mode: "relay",
      health: { relay: { active: 2, max_tunnels: 5 } },
      probe: { status: "transport", elapsed_ms: 480, attempts: 19, successes: 16,
        checked_at: lastCheck, last_success_at: successAt, consecutive_failures: 2,
        history: [
          { checked_at: successAt, status: "ok", elapsed_ms: 120 },
          { checked_at: "2026-09-01T02:05:00Z", status: "upstream_http", elapsed_ms: 320 },
          { checked_at: lastCheck, status: "transport", elapsed_ms: 480 },
        ] },
    } });
    await renderPage();
    const meter = container.querySelector('[role="meter"]');
    expect(meter).toHaveAttribute("aria-valuetext", "2 / 5 · 40%");
    expect(meter?.querySelectorAll('[data-used="true"]')).toHaveLength(2);
    expect(container.querySelector(".esi-history-plot")).toHaveAccessibleName("最近 3 次 Jita 探测耗时");
    expect(container.querySelectorAll(".esi-history-plot [data-failed=true]")).toHaveLength(2);
    expect(container.querySelector(".esi-streak")).toHaveTextContent("连败 2");
    expect(container.querySelector(".esi-last-success time")).toHaveAttribute("datetime", successAt);
    expect(container.querySelector(".esi-probe")).toHaveTextContent("连接或传输失败");
  });

  it("shows zero use and a single real point without filling in missing probe history", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      ...snapshot.gateway, transport_mode: "relay",
      health: { relay: { active: 0, max_tunnels: 8 } },
      probe: { status: "busy", attempts: 1, successes: 0, consecutive_failures: 1, last_success_at: null,
        history: [{ checked_at: "2026-09-01T02:00:00Z", status: "transport", elapsed_ms: 0 }] },
    } });
    await renderPage();
    expect(container.querySelector(".esi-usage")).toHaveTextContent("0%");
    expect(container.querySelectorAll(".esi-history-plot i")).toHaveLength(1);
    expect(container.querySelector(".esi-history-plot polyline")).toBeNull();
    expect(container.querySelector(".esi-last-success")).toHaveTextContent("最近成功—");
    expect(container.querySelector(".esi-probe")).toHaveTextContent("已跳过");
  });

  it("keeps old relay responses without probe and rolling counters readable", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      ...snapshot.gateway, transport_mode: "relay", health: { relay: { busy: 8 } },
    } });
    await renderPage();
    expect(await showDetails()).toHaveTextContent("成功率—");
    expect(container.querySelector(".esi-limits .esi-error-bar i")).toBeNull();
    expect(container.querySelector('dt[aria-label="隧道繁忙"] + dd')).toHaveTextContent("— / 8");
    expect(container.querySelector(".esi-ratio i")).toBeNull();
    expect(container.querySelector(".esi-runtime-extra, .esi-last-success, .esi-tunnel-limit")).toBeNull();
    expect(container).not.toHaveTextContent("已暂停");
  });

  it("distinguishes direct transport from an unavailable relay", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      configured: false, reachable: false, transport_mode: "direct",
    } });
    await renderPage();
    expect(container).toHaveTextContent("ESI 直连模式");
    await showDetails();
    expect(container).toHaveTextContent("通过 ESI 直连处理请求");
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
    expect(container).toHaveTextContent("上次成功检查的数据");
    expect(await showDetails()).toHaveTextContent("632");
  });

  it("shows archive disabled and shadow states without inventing counts", async () => {
    fetchEsiGatewayMock.mockResolvedValue(snapshot);
    await renderPage();
    await showDetails("gateway-personnel");
    expect(container.querySelector("#gateway-personnel")).toHaveTextContent("暂无指标");
    const activity = await openDrawer("档案统计");
    expect(activity).toHaveTextContent("未启用人员档案");
    expect(activity?.querySelectorAll("dd")).toHaveLength(7);
    expect(Array.from(activity!.querySelectorAll("dd"), (value) => value.textContent)).toEqual(Array(7).fill("—"));
    expect(activity?.querySelector("table")).toHaveTextContent("暂无任务数据");
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: {
      archive: { mode: "shadow", profiles: 120, due_by_priority: [] },
    } });
    await act(async () => { root?.unmount(); });
    root = createRoot(container);
    await renderPage();
    await showDetails("gateway-personnel");
    expect(container).toHaveTextContent("影子模式");
    expect(container.querySelector("#gateway-personnel")).toHaveTextContent("120");
    expect(container.querySelector('#gateway-personnel [aria-label="军团归属刷新"]')).toBeNull();
    expect(await openDrawer("档案统计")).toHaveTextContent("暂无到期刷新任务");
  });

  it("shows archive backoff while retaining successful profile counts", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: {
      archive: { mode: "on", degraded: true, profiles: 42,
        due_by_priority: [{ priority: 1, kind: "affiliation", count: 3, oldest_due_at: 1 }] },
    } });
    await renderPage();
    await showDetails("gateway-personnel");
    expect(container.querySelector("#gateway-personnel")).toHaveTextContent("刷新退避中");
    expect(container.querySelector("#gateway-personnel")).toHaveTextContent("42");
    const drawer = await openDrawer("档案统计");
    expect(drawer).toHaveTextContent("刷新退避中，保留成功缓存");
    expect(drawer).toHaveTextContent("P1");
    expect(drawer).toHaveTextContent("affiliation");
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

  it("keeps the connection controls visible while inspecting reported endpoint errors", async () => {
    window.history.replaceState(null, "", "?view=admin#gateway-errors");
    try {
      fetchEsiGatewayMock.mockResolvedValue({
        ...snapshot,
        gateway: { ...snapshot.gateway, health: {
          ...snapshot.gateway.health, errors: 4, last_error_at: 1_780_000_000,
          endpoints: { get_character: { errors: 4 }, get_system: { errors: 0 } },
        } },
      });
      await renderPage();
      expect(container.querySelector("#gateway-traffic")).toBeVisible();
      const errors = container.querySelector("#gateway-errors")!;
      expect(errors).toBeVisible();
      expect(errors).toHaveAccessibleName("异常");
      expect(errors.querySelector("tbody")).toHaveTextContent("get_character");
      expect(errors.querySelector("tbody")).not.toHaveTextContent("get_system");
      expect(container.querySelector(".esi-identity")).toHaveTextContent("网关在线");
      expect(Array.from(container.querySelectorAll(".esi-settings button")).find(btn => btn.textContent === "测试连接")).toBeVisible();
      expect(container.querySelector(".esi-settings")).toHaveTextContent("编辑设置");
      expect(window.location.hash).toBe("#gateway-errors");
      expect(window.location.search).toBe("?view=admin");
      expect(errors).toBeVisible();
    } finally {
      window.history.replaceState(null, "", window.location.pathname);
    }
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
    expect(container).toHaveTextContent("timeout");
    expect(container.querySelector("#gateway-traffic")).toBeVisible();
    await showDetails();
    expect(container).toHaveTextContent("12");
  });

  it("marks the last snapshot stale when observation fails and restores fresh status on recovery", async () => {
    vi.useFakeTimers();
    fetchEsiGatewayMock.mockResolvedValueOnce(snapshot)
      .mockRejectedValueOnce(new Error("观测服务暂不可用"))
      .mockResolvedValueOnce(snapshot);
    await renderPage();
    await act(async () => { vi.advanceTimersByTime(15_000); });
    const identity = container.querySelector(".esi-identity")!;
    expect(identity.querySelector("h2")).toHaveTextContent("状态待确认");
    expect(identity).toHaveTextContent("上次检查：网关在线");
    expect(container).toHaveTextContent("观测服务暂不可用");
    const values = { "网关请求总数": "12", "网关缓存命中率": "67%", "平均上游延迟": "94 ms", "网关错误": "1" };
    expect(expectKpis(values)).toHaveTextContent("上次观测数据");
    await act(async () => { vi.advanceTimersByTime(15_000); });
    expect(identity.querySelector("h2")).toHaveTextContent("网关在线");
    expect(identity).not.toHaveTextContent("上次检查：");
    expect(expectKpis(values)).not.toHaveTextContent("上次观测数据");
  });

  it("accepts a slow initial response spanning two polling intervals before polling again", async () => {
    vi.useFakeTimers();
    let finish: (value: EsiGatewaySnapshot) => void = () => {};
    fetchEsiGatewayMock.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce(snapshot);
    await renderPage();
    await act(async () => { vi.advanceTimersByTime(31_000); });
    expect(fetchEsiGatewayMock).toHaveBeenCalledTimes(1);
    await act(async () => { finish(snapshot); });
    expect(container.querySelector(".esi-identity h2")).toHaveTextContent("网关在线");
    await act(async () => { vi.advanceTimersByTime(15_000); });
    expect(fetchEsiGatewayMock).toHaveBeenCalledTimes(2);
  });

  it("keeps a manual refresh when an older background observation arrives later", async () => {
    vi.useFakeTimers();
    let finish: (value: EsiGatewaySnapshot) => void = () => {};
    fetchEsiGatewayMock.mockResolvedValueOnce(snapshot)
      .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce({ ...snapshot, gateway: { ...snapshot.gateway, reachable: false, error: "timeout" } });
    await renderPage();
    await act(async () => { vi.advanceTimersByTime(15_000); });
    const refresh = Array.from(container.querySelectorAll("button")).find(btn => btn.textContent === "刷新观测")!;
    await act(async () => { refresh.click(); });
    await act(async () => { finish(snapshot); });
    expect(fetchEsiGatewayMock).toHaveBeenCalledTimes(3);
    expect(container.querySelector(".esi-identity h2")).toHaveTextContent("网关不可达");
  });

  it("uses activity counts rather than cache hits and loads a tier only on demand", async () => {
    const archive = { profiles: 200, hot_profiles: 25, activity_counts: [2, 0, 5, 73, 120] };
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: { archive } });
    await renderPage();
    const buttons = container.querySelectorAll<HTMLButtonElement>(".esi-activity button");
    expect(container.querySelector(".esi-activity")).toHaveAccessibleName("按最后出现时间统计人数");
    expect(Array.from(buttons, button => button.querySelector("strong")?.textContent)).toEqual(["2", "0", "5", "73", "120"]);
    expect(buttons[1]).toHaveTextContent("24小时内");
    expect(buttons).toHaveLength(5);
    expect(buttons[0]).toHaveAccessibleName("当前在场 · 2 人 · 1%");
    expect(buttons[1]).toHaveAccessibleName(/0 人 · 0%/);
    expect(buttons[4].style.getPropertyValue("--share")).toBe("60%");
    expect(apiRequestMock.mock.calls.some(([path]) => path.includes("personnel-activity"))).toBe(false);
    const page = { items: [{ character_id: 5, name: "Pilot Five", last_seen_at: 100 }], next_cursor: "100,5" };
    apiRequestMock.mockResolvedValueOnce(page);
    await act(async () => buttons[4].click());
    expect(apiRequestMock).toHaveBeenLastCalledWith("/api/v1/admin/personnel-activity?tier=5", expect.anything());
    const dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
    expect(dialog).toHaveTextContent("Pilot Five");
    expect(dialog).toHaveTextContent("ID 5");
    apiRequestMock.mockResolvedValueOnce({ items: [{ character_id: 4, name: "Pilot Four", last_seen_at: 100 }], next_cursor: null });
    await act(async () => dialog.querySelector<HTMLButtonElement>('[aria-label="下一页"]')!.click());
    expect(apiRequestMock).toHaveBeenLastCalledWith("/api/v1/admin/personnel-activity?tier=5&cursor=100%2C5", expect.anything());
    expect(dialog).toHaveTextContent("Pilot Four");
    expect(dialog).not.toHaveTextContent("Pilot Five");
    apiRequestMock.mockResolvedValueOnce(page);
    await act(async () => dialog.querySelector<HTMLButtonElement>('[aria-label="上一页"]')!.click());
    expect(dialog).toHaveTextContent("Pilot Five");
  });

  it("supports an empty archive and a failed activity request without breaking the dashboard", async () => {
    const archive = { profiles: 0, activity_counts: [0, 0, 0, 0, 0] };
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, resolver_cache: { archive } });
    await renderPage();
    const button = container.querySelector<HTMLButtonElement>(".esi-activity button")!;
    expect(Array.from(container.querySelectorAll(".esi-activity button strong"), el => el.textContent))
      .toEqual(["0", "0", "0", "0", "0"]);
    expect(button).toHaveAccessibleName("当前在场 · 0 人 · 0%");
    apiRequestMock.mockRejectedValueOnce(new Error("offline"));
    await act(async () => button.click());
    const dialog = document.querySelector<HTMLElement>('[role="dialog"]')!;
    expect(dialog).toHaveTextContent("名单加载失败");
    apiRequestMock.mockResolvedValueOnce({ items: [], next_cursor: null });
    await act(async () => dialog.querySelector<HTMLButtonElement>('[role="alert"] button')!.click());
    expect(dialog).toHaveTextContent("暂无人员");
  });
});
