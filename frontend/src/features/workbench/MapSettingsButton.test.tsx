import { ToastProvider } from "@/components/ui";
import "@testing-library/jest-dom/vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MapSettingsButton } from "./MapSettingsButton";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const api = vi.hoisted(() => ({ apiRequest: vi.fn(), useAuth: vi.fn() }));
vi.mock("../auth/api", () => api);
vi.mock("../auth/AuthContext", () => ({ useAuth: api.useAuth }));
const settings = { enabled: true, version: "v1", region_ids: [10], system_ids: [3], excluded_system_ids: [2],
  regions: [{ id: 10, name: "Tenal" }], systems: [{ id: 1, name: "A", region_id: 10 }, { id: 2, name: "B", region_id: 10 }, { id: 3, name: "C", region_id: 20 }] };
let container: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let query: QueryClient;
beforeEach(() => {
  vi.clearAllMocks(); container = document.createElement("div"); document.body.append(container); root = createRoot(container);
  query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  api.useAuth.mockReturnValue({ user: { user_id: "first", role: "admin" } });
  api.apiRequest.mockResolvedValue({ settings });
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  container.remove();
  query.clear();
});
async function render(scopeVersion: string | null = "v1") {
  await act(async () => root.render(<ToastProvider><QueryClientProvider client={query}><MapSettingsButton scopeVersion={scopeVersion} /></QueryClientProvider></ToastProvider>));
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
}
async function click(text: string) {
  const button = [...document.querySelectorAll("button")].find((item) => item.textContent?.includes(text));
  expect(button).toBeTruthy(); await act(async () => button!.click());
}
describe("map region settings", () => {
  it("is visible only to administrators", async () => {
    api.useAuth.mockReturnValue({ user: { user_id: "member", role: "member" } });
    await render();
    expect(container).not.toHaveTextContent("监控范围"); expect(api.apiRequest).not.toHaveBeenCalled();
  });
  it("retries a failed prefetch on demand without showing a stale error", async () => {
    api.apiRequest.mockRejectedValueOnce(new Error("预取失败"));
    await render();
    await click("监控范围");
    expect(api.apiRequest).toHaveBeenCalledTimes(2);
    expect(document.body).toHaveTextContent("当前星图覆盖 2 个星系");
    expect(document.body).not.toHaveTextContent("预取失败");
  });
  it("drops the prefetched selection after a minute", async () => {
    await render();
    api.apiRequest.mockResolvedValue({ settings: { ...settings, excluded_system_ids: [] } });
    const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 61_000);
    try {
      await click("监控范围");
      expect(api.apiRequest).toHaveBeenCalledTimes(2);
      expect(document.body).toHaveTextContent("当前星图覆盖 3 个星系");
    } finally {
      clock.mockRestore();
    }
  });
  it("starts the first read before opening and shares the in-flight request", async () => {
    let finish!: (data: { settings: typeof settings }) => void;
    api.apiRequest.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    await render();
    expect(api.apiRequest).toHaveBeenCalledTimes(1);
    expect(api.apiRequest.mock.calls[0][0]).toBe("/api/v1/admin/map-settings?view=summary");
    await click("监控范围");
    expect(document.body).toHaveTextContent("正在读取星域和星系");
    await act(async () => finish({ settings }));
    expect(document.body).toHaveTextContent("当前星图覆盖 2 个星系");
    expect(api.apiRequest).toHaveBeenCalledTimes(1);
  });
  it("does not read twice when bootstrap arrives after opening", async () => {
    let finish!: (data: { settings: typeof settings }) => void;
    api.apiRequest.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    await render(null);
    expect(api.apiRequest).not.toHaveBeenCalled();
    await click("监控范围");
    await render("v1");
    await act(async () => finish({ settings }));
    expect(api.apiRequest).toHaveBeenCalledTimes(1);
    expect(document.body).toHaveTextContent("当前星图覆盖 2 个星系");
  });
  it("replaces a prefetch when the scope version changes before opening", async () => {
    await render("v1");
    api.apiRequest.mockResolvedValue({ settings: { ...settings, version: "v2", excluded_system_ids: [] } });
    await render("v2");
    await click("监控范围");
    expect(api.apiRequest).toHaveBeenCalledTimes(2);
    expect(document.body).toHaveTextContent("当前星图覆盖 3 个星系");
  });
  it("aborts a pending read when the administrator leaves", async () => {
    api.apiRequest.mockReturnValueOnce(new Promise(() => {}));
    await render();
    const { signal } = api.apiRequest.mock.calls[0][1];
    expect(signal.aborted).toBe(false);
    api.useAuth.mockReturnValue({ user: null });
    await render();
    expect(signal.aborted).toBe(true);
  });
  it("previews the summary without a catalogue and only pages systems in the open picker", async () => {
    const settle = async (ms = 10) => act(async () => { await new Promise(resolve => setTimeout(resolve, ms)); });
    const summary = { ...settings, catalogue_revision: "cat1", eligible_system_count: 6400,
      regions: [{ ...settings.regions[0], system_count: 100 }], systems: settings.systems.slice(1) };
    api.apiRequest.mockResolvedValueOnce({ settings: summary });
    await render(); await click("监控范围");
    expect(document.body).toHaveTextContent("当前星图覆盖 100 个星系");
    expect(api.apiRequest).toHaveBeenCalledTimes(1);
    const trigger = document.querySelector<HTMLButtonElement>('button[aria-label="额外包含星系"]')!;
    expect(trigger).toHaveTextContent("C");
    api.apiRequest.mockResolvedValueOnce({ systems: [settings.systems[0]], next_offset: 50 });
    await act(async () => trigger.click());
    await settle(); expect(document.body).toHaveTextContent("下一页");
    const first = new URL(api.apiRequest.mock.calls[1][0], "http://localhost");
    expect(first.searchParams.get("view")).toBe("systems");
    expect(first.searchParams.get("revision")).toBe("cat1");
    expect(first.searchParams.get("offset")).toBe("0");
    api.apiRequest.mockResolvedValueOnce({ systems: [{ id: 4, name: "Outer", region_id: null }], next_offset: null });
    await click("下一页");
    await settle(); expect(document.body).toHaveTextContent("Outer");
    expect(api.apiRequest.mock.calls[2][0]).toContain("offset=50");
    await act(async () => document.querySelector<HTMLInputElement>('.ui-multi-options input[type="checkbox"]')!.click());
    expect(trigger).toHaveTextContent("Outer");
    expect(document.body).toHaveTextContent("当前星图覆盖 101 个星系");
    api.apiRequest.mockResolvedValueOnce({ systems: [settings.systems[0]], next_offset: null });
    const search = document.querySelector<HTMLInputElement>('input[role="searchbox"]')!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(search, "A");
      search.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await settle(250);
    await settle(); expect(api.apiRequest).toHaveBeenCalledTimes(4);
    const filtered = new URL(api.apiRequest.mock.calls[3][0], "http://localhost");
    expect(filtered.searchParams.get("q")).toBe("A");
    expect(filtered.searchParams.get("offset")).toBe("0");
    await settle(); expect(document.querySelector(".ui-multi-options")).toHaveTextContent("A");
    await act(async () => document.querySelector<HTMLInputElement>('.ui-multi-options input[type="checkbox"]')!.click());
    expect(document.body).toHaveTextContent("当前星图覆盖 101 个星系");
    await act(async () => trigger.click());
    await click("保存并应用");
    expect(JSON.parse(api.apiRequest.mock.lastCall![1].body)).toEqual({
      enabled: true, version: "v1", catalogue_revision: "cat1", region_ids: [10], system_ids: [3, 4, 1], excluded_system_ids: [2],
    });
  });
  it.each(["search conflict", "server rollback", "save conflict"])("blocks stale saves after a %s until reloaded", async scenario => {
    api.apiRequest.mockResolvedValueOnce({ settings: { ...settings, catalogue_revision: "cat1", eligible_system_count: 3,
      regions: [{ ...settings.regions[0], system_count: 2 }], systems: settings.systems.slice(1) } });
    await render(); await click("监控范围");
    const save = [...document.querySelectorAll("button")].find(item => item.textContent?.includes("保存并应用"))!;
    expect(save).toBeEnabled();
    if (scenario === "server rollback") api.apiRequest.mockResolvedValueOnce({ settings });
    else api.apiRequest.mockRejectedValueOnce(Object.assign(new Error("星图数据已更新"), { status: 409 }));
    if (scenario === "save conflict") {
      await click("保存并应用");
    } else {
      const trigger = document.querySelector<HTMLButtonElement>('button[aria-label="额外包含星系"]')!;
      await act(async () => trigger.click());
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)); });
      await act(async () => trigger.click());
    }
    expect(save).toBeDisabled();
    await click("保存并应用");
    expect(api.apiRequest).toHaveBeenCalledTimes(2);
    await click("重新加载配置");
    expect(document.body).toHaveTextContent("当前星图覆盖 2 个星系");
    expect(save).toBeEnabled();
    await click("保存并应用");
    expect(JSON.parse(api.apiRequest.mock.lastCall![1].body)).not.toHaveProperty("catalogue_revision");
  });
  it("deduplicates memberships, gives exclusions priority and distinguishes an empty selection", async () => {
    api.apiRequest.mockResolvedValueOnce({ settings: { ...settings, catalogue_revision: "cat", eligible_system_count: 100,
      regions: [{ ...settings.regions[0], system_count: 2 }], system_ids: [1, 3], excluded_system_ids: [1, 2, 3] } });
    await render(); await click("监控范围");
    expect(document.body).toHaveTextContent("请至少选择一个可监控星系");
    expect(document.body).not.toHaveTextContent("本地 SDE 没有");
  });
  it("does not reuse another administrator's draft and reloads after conflicts", async () => {
    await render();
    await click("监控范围");
    api.useAuth.mockReturnValue({ user: { user_id: "second", role: "admin" } });
    api.apiRequest.mockResolvedValue({ settings: { ...settings, excluded_system_ids: [], version: "v2" } });
    await render();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    await click("监控范围");
    expect(document.body).toHaveTextContent("当前星图覆盖 3 个星系");
    api.apiRequest.mockRejectedValueOnce(new Error("配置已被修改"));
    await click("保存并应用");
    api.apiRequest.mockResolvedValue({ settings });
    await click("重新加载配置");
    expect(document.body).toHaveTextContent("当前星图覆盖 2 个星系");
  });
  it("ignores a delayed response after cancellation and reopening", async () => {
    let finish!: (data: { settings: typeof settings }) => void;
    api.apiRequest.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    await render();
    await click("监控范围");
    await click("取消");
    api.apiRequest.mockResolvedValue({ settings: { ...settings, excluded_system_ids: [] } });
    await click("监控范围");
    await act(async () => finish({ settings }));
    expect(document.body).toHaveTextContent("当前星图覆盖 3 个星系");
  });
  it("previews union minus exclusions and submits IDs with revision", async () => {
    await render(); await click("监控范围");
    expect(document.body).toHaveTextContent("当前星图覆盖 2 个星系");
    await click("保存并应用");
    expect(api.apiRequest).toHaveBeenLastCalledWith("/api/v1/admin/map-settings", { method: "PUT", body: JSON.stringify({ enabled: true, version: "v1", region_ids: [10], system_ids: [3], excluded_system_ids: [2] }) });
  });
  it("shows official Chinese region names and searches both names without changing the saved IDs", async () => {
    api.apiRequest.mockResolvedValue({ settings: {
      ...settings,
      region_ids: [10000045],
      regions: [
        { id: 10000045, name: "Tenal" },
        { id: 10000035, name: "Deklein" },
        { id: 99999999, name: "New Region" },
      ],
    } });
    await render(); await click("监控范围");
    const trigger = document.querySelector<HTMLButtonElement>('button[aria-label="监控星域"]')!;
    expect(trigger).toHaveTextContent("特纳");
    await act(async () => trigger.click());
    expect(document.body).toHaveTextContent("New Region");

    const search = document.querySelector<HTMLInputElement>('input[role="searchbox"][aria-label="搜索监控星域"]')!;
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    for (const term of ["德克", "deKLEIN"]) {
      await act(async () => {
        setValue.call(search, term);
        search.dispatchEvent(new Event("input", { bubbles: true }));
      });
      const options = [...document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')];
      expect(options).toHaveLength(1);
      expect(options[0].closest("label")).toHaveTextContent("德克廉");
      expect(options[0].closest("label")).toHaveTextContent("Deklein");
    }

    await act(async () => document.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click());
    expect(trigger).toHaveTextContent("特纳");
    expect(trigger).toHaveTextContent("德克廉");
    await click("保存并应用");
    const [, request] = api.apiRequest.mock.lastCall!;
    expect(JSON.parse(request.body).region_ids).toEqual([10000045, 10000035]);
  });
  it("does not close the dialog when save fails", async () => {
    await render(); await click("监控范围");
    api.apiRequest.mockRejectedValueOnce(new Error("配置已被修改")); await click("保存并应用");
    expect(document.querySelector('.toast-error[role="alert"]')).toHaveTextContent("配置已被修改");
    expect(document.body).toHaveTextContent("重新加载配置");
  });
  it("disables saving an empty effective scope", async () => {
    api.apiRequest.mockResolvedValue({ settings: { ...settings, region_ids: [], system_ids: [] } });
    await render(); await click("监控范围");
    expect([...document.querySelectorAll("button")].find((item) => item.textContent?.includes("保存并应用"))).toBeDisabled();
  });
  it("shows why no remote monitoring systems are available", async () => {
    api.apiRequest.mockResolvedValue({ settings: { ...settings, enabled: false, systems: [], regions: [] } });
    await render(); await click("监控范围");
    expect(document.body).toHaveTextContent("本地 SDE 没有可监控的零安星系");
    expect([...document.querySelectorAll("button")].find((item) => item.textContent?.includes("保存并应用"))).toBeDisabled();
  });
  it("keeps regional filtering optional while limiting remote alerts to confirmed nullsec", async () => {
    api.apiRequest.mockResolvedValue({ settings: { ...settings, enabled: false } });
    await render(); await click("监控范围");
    expect(document.body).toHaveTextContent("区域限制已关闭，所有已确认的零安星系可参与远端预警");
  });
});
