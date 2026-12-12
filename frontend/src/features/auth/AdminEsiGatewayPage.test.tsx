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

  function detailsButton() {
    const button = Array.from(container.querySelectorAll<HTMLButtonElement>("button[aria-expanded]"))
      .find(button => (button.getAttribute("aria-label") ?? button.textContent)?.includes("网关详情"));
    expect(button).toBeDefined();
    return button!;
  }

  async function showDetails(section = "gateway-runtime") {
    const button = detailsButton();
    if (button.getAttribute("aria-expanded") === "false") await act(async () => button.click());
    expect(button).toHaveAttribute("aria-expanded", "true");
    const tab = container.querySelector<HTMLButtonElement>(`[role="tab"][aria-controls="${section}"]`)!;
    if (tab.getAttribute("aria-selected") !== "true") {
      await act(async () => tab.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })));
    }
    const panel = container.querySelector<HTMLElement>(`#${section}`)!;
    expect(panel).toBeVisible();
    return panel;
  }

  function expectKpis(expected: Record<string, string>) {
    const stats = container.querySelector('[aria-label="运行统计"]')!;
    expect(stats).toBeVisible();
    const fields = Object.fromEntries(Array.from(stats.querySelectorAll("dt"), label =>
      [label.textContent, label.nextElementSibling?.textContent?.trim()]));
    expect(fields).toEqual(expected);
    return stats;
  }

  it("shows gateway KPIs and observed endpoint and cache metrics before opening details", async () => {
    fetchEsiGatewayMock.mockResolvedValue({
      ...snapshot,
      gateway: { ...snapshot.gateway, health: { ...snapshot.gateway.health, total_requests: 429, upstream_requests: 30 } },
      client_metrics: { endpoints: { get_character: { requests: 73, remote_requests: 6, p95_ms: 219 }, get_system: { requests: 0 } } },
      resolver_cache: { namespaces: { name: { lookups: 54, hits: 12, hit_rate: 0.2222 }, alliance: { lookups: 0 } } },
    });
    await renderPage();
    const values = { "网关请求总数": "429", "网关缓存命中率": "67%", "平均上游延迟": "94 ms", "网关错误": "1" };
    expectKpis(values);
    const endpoints = container.querySelector('[aria-label="端点请求"]')!;
    const cache = container.querySelector('[aria-label="业务缓存"]')!;
    expect(endpoints).toBeVisible();
    const rows = (panel: Element) => Array.from(panel.querySelectorAll("tbody tr"), row =>
      Array.from(row.querySelectorAll("th,td"), cell => cell.textContent?.trim()));
    expect(rows(endpoints)).toEqual([["get_character", "73", "219"], ["get_system", "0", "—"]]);
    expect(cache).toBeVisible();
    expect(rows(cache)).toEqual([["人员名称", "54", "22%"], ["联盟资料", "0", "—"]]);
    expect(detailsButton()).toHaveAttribute("aria-expanded", "false");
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
    const panel = container.querySelector('[aria-label="业务缓存"]')!;
    expect(panel.querySelector(".esi-featured strong")).toHaveTextContent("80%");
    expect(panel.querySelector(".esi-featured small")).toHaveTextContent(/命中\s*56\s*未命中\s*14/);
    const rows = Array.from(panel.querySelectorAll("tbody tr"), row =>
      Array.from(row.querySelectorAll("th,td"), cell => cell.textContent?.trim()));
    expect(rows).toEqual([["人员名称", "50", "90%"], ["角色资料", "20", "55%"]]);
    const traffic = await showDetails("gateway-traffic");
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
    const panel = container.querySelector('[aria-label="业务缓存"]')!;
    expect(panel.querySelector(".esi-featured strong")).toHaveTextContent("—");
    expect(panel.querySelector(".esi-hit-ring")).toBeNull();
    const refresh = Array.from(container.querySelectorAll("button")).find(button => button.textContent === "刷新观测")!;
    await act(async () => refresh.click());
    expect(panel.querySelector(".esi-featured strong")).toHaveTextContent("0%");
    expect(panel.querySelector(".esi-featured small")).toHaveTextContent(/命中\s*0\s*未命中\s*2/);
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
    const transport = container.querySelector('[aria-label="传输请求"]');
    expect(transport).toBeVisible();
    expect(transport).toHaveTextContent("812");
    expect(transport).toHaveTextContent("577");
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
    const panel = container.querySelector('[aria-label="端点请求"]');
    expect(panel).toBeVisible();
    expect(panel).toHaveTextContent("调用次数");
    expect(panel).toHaveTextContent("最近 5 分钟");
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

  it("keeps the relay endpoint panel empty before the first observed call", async () => {
    fetchEsiGatewayMock.mockResolvedValue({
      ...snapshot, gateway: { ...snapshot.gateway, transport_mode: "relay" },
      client_metrics: { endpoints: {} },
      transport_metrics: { requests: 17, sample_count: 0, p95_ms: null },
    });
    await renderPage();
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
    const values = { "已建立连接": "135", "当前隧道": "0", "连接失败": "—", "流传输异常": "3" };
    expect(expectKpis(values)).not.toHaveTextContent("上次观测数据");
    await act(async () => { vi.advanceTimersByTime(15_000); });
    expect(expectKpis(values)).toHaveTextContent("上次观测数据");
  });

  it("shows a single gateway connection section while diagnostics start collapsed", async () => {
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
    expect(detailsButton()).toHaveAttribute("aria-expanded", "false");
    const tabs = container.querySelector('[role="tablist"]');
    if (tabs) expect(tabs).not.toBeVisible();
    const endpoints = container.querySelector('[aria-label="端点请求"]')!;
    const cache = container.querySelector('[aria-label="业务缓存"]')!;
    const runtime = await showDetails();
    expect(runtime).toHaveAccessibleName("运行状态");
    expect(container.querySelector('[aria-label="运行统计"]')).toBeVisible();
    expect(endpoints).not.toBeVisible();
    expect(cache).not.toBeVisible();
    await act(async () => detailsButton().click());
    expect(detailsButton()).toHaveAttribute("aria-expanded", "false");
    expect(runtime).not.toBeVisible();
    expect(container.querySelector('[aria-label="端点请求"]')).toBeVisible();
    expect(container.querySelector('[aria-label="业务缓存"]')).toBeVisible();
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
    expect(traffic).toHaveTextContent("名单命中率");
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
    await showDetails();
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
      expect(container.querySelector('[role="tab"][aria-controls="gateway-personnel"]')).toHaveAttribute("aria-selected", "true");
      expect(personnel).toHaveAccessibleName("人员档案");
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
    expect(container).toHaveTextContent("业务缓存由 Sentry 提供");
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
    expect(container).toHaveTextContent("限流冷却剩余 93 秒，探测暂停");
    const runtime = await showDetails();
    expect(runtime).toHaveTextContent("连接或传输失败");
    expect(runtime).toHaveTextContent("253 ms");
    expect(runtime).toHaveTextContent("75%（3/4）");
    const errors = await showDetails("gateway-errors");
    expect(errors).toHaveTextContent("隧道繁忙3 / 44");
    expect(errors).toHaveTextContent("连接拒绝0 / 11");
    expect(errors).toHaveTextContent("流传输异常— / 2");
    expect(errors).toHaveTextContent("HTTP 4202");
    expect(errors).toHaveTextContent("HTTP 4295");
    expect(errors).toHaveTextContent("冷却拦截24");
    expect(errors).toHaveTextContent("get_system7 次限流 · 2 次拦截");
    expect(errors).toHaveTextContent("get_character22 次拦截");
  });

  it("keeps old relay responses without probe and rolling counters readable", async () => {
    fetchEsiGatewayMock.mockResolvedValue({ ...snapshot, gateway: {
      ...snapshot.gateway, transport_mode: "relay", health: { relay: { busy: 8 } },
    } });
    await renderPage();
    expect(await showDetails()).toHaveTextContent("探测成功率—");
    expect(await showDetails("gateway-errors")).toHaveTextContent("隧道繁忙— / 8");
    expect(container).not.toHaveTextContent("探测暂停");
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
    await showDetails("gateway-personnel");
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
    await showDetails("gateway-personnel");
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
      expect(detailsButton()).toHaveAttribute("aria-expanded", "true");
      const errors = container.querySelector("#gateway-errors")!;
      expect(errors).toBeVisible();
      expect(errors).toHaveAccessibleName("异常");
      expect(errors.querySelector("tbody")).toHaveTextContent("get_character");
      expect(errors.querySelector("tbody")).not.toHaveTextContent("get_system");
      expect(container.querySelector(".esi-identity")).toHaveTextContent("网关在线");
      expect(Array.from(container.querySelectorAll(".esi-settings button")).find(btn => btn.textContent === "测试连接")).toBeVisible();
      expect(container.querySelector(".esi-settings")).toHaveTextContent("编辑设置");
      await act(async () => detailsButton().click());
      expect(detailsButton()).toHaveAttribute("aria-expanded", "false");
      expect(window.location.hash).toBe("");
      expect(window.location.search).toBe("?view=admin");
      expect(errors).not.toBeVisible();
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
    expect(detailsButton()).toHaveAttribute("aria-expanded", "false");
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
});
