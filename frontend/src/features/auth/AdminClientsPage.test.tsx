import "@testing-library/jest-dom/vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminClientsPage, filterAdminClients } from "./AdminClientsPage";
import type { AdminClientHeartbeatRecord, AdminClientsSnapshot } from "./types";

const listAdminClientsMock = vi.hoisted(() => vi.fn());

vi.mock("./api", () => ({
  listAdminClients: listAdminClientsMock,
}));

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true;

const owner = {
  display_name: "舰队管理员",
  must_change_password: false,
  role: "admin" as const,
  status: "active" as const,
  user_id: "user-1",
  username: "admin",
};

const clients: AdminClientHeartbeatRecord[] = [
  {
    client_id: "detector-client:alpha",
    client_type: "detector_client",
    label: "阿尔法监控端",
    online: true,
    owner,
    key: {
      created_at: "2026-08-01T08:00:00Z",
      key_id: "key-1",
      key_prefix: "eve_alpha",
      key_type: "desktop",
      name: "阿尔法设备",
      status: "active",
      user_id: "user-1",
    },
    api_key_id: "key-1",
    remote_ip: "10.0.0.8",
    seen_at: "2026-08-04T08:00:00Z",
    status: "running",
    details: {
      client_version: "1.0.20",
      host: "SCOUT-PC",
      last_action: "ocr_snapshot:3",
      targets: [{ character_name: "Alice", system_name: "Tama", monitoring: true }],
    },
  },
  {
    client_id: "alert-client:bravo",
    client_type: "alert_client",
    label: "布拉沃预警端",
    online: false,
    seen_at: "2026-08-03T08:00:00Z",
    status: "idle",
    user_id: "user-2",
    details: { client_version: "1.0.19", host: "ALERT-PC", last_error: "heartbeat timeout" },
  },
];

const snapshot: AdminClientsSnapshot = {
  clients: { count: clients.length, heartbeats: clients },
  keys: [{
    key: clients[0].key!,
    owner,
    client_count: 2,
    linked_clients: clients,
    online_count: 1,
    last_client: clients[0],
    last_ip: "10.0.0.8",
  }],
};

describe("AdminClientsPage", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    listAdminClientsMock.mockReset();
    vi.spyOn(window, "matchMedia").mockReturnValue({ matches: true } as MediaQueryList);
  });

  afterEach(async () => {
    if (root) await act(async () => root?.unmount());
    vi.useRealTimers();
    vi.restoreAllMocks();
    container.remove();
  });

  async function renderPage(entry = "/admin/clients") {
    await act(async () => {
      root?.render(<MemoryRouter initialEntries={[entry]}><AdminClientsPage /></MemoryRouter>);
      await Promise.resolve();
      await Promise.resolve();
    });
  }

  function cellByHeader(row: HTMLTableRowElement, name: string) {
    const headers = [...row.closest("table")!.tHead!.rows[0].cells];
    const header = headers.find((cell) => cell.textContent === name);
    if (!header) throw new Error(`Missing table header: ${name}`);
    return row.cells[header.cellIndex];
  }

  it("switches clients in a desktop drawer while preserving the inventory", async () => {
    listAdminClientsMock.mockResolvedValue(snapshot);
    await renderPage();

    const table = container.querySelector("table")!;
    expect([...table.querySelectorAll("th")].map((th) => th.textContent)).toEqual(["客户端", "类型", "用户", "版本", "状态", "最近心跳"]);
    const rows = [...table.tBodies[0].rows];
    const owners = rows.map((row) => cellByHeader(row, "用户").textContent);
    expect(owners).toEqual(["admin", "user-2"]);
    const types = rows.map((row) => cellByHeader(row, "类型").textContent);
    expect(types).toEqual(["监控端", "预警端"]);
    expect(rows.map((row) => cellByHeader(row, "版本").textContent)).toEqual(["1.0.20", "1.0.19"]);
    expect(table).toHaveTextContent("阿尔法监控端");
    expect(table).not.toHaveTextContent("舰队管理员");
    expect(table.querySelector("time")).toHaveAttribute("datetime", snapshot.clients.heartbeats[0].seen_at);
    expect(table).not.toHaveTextContent("SCOUT-PC");
    expect(table).not.toHaveTextContent("ocr_snapshot:3");

    const alpha = table.querySelector<HTMLButtonElement>('[aria-label="查看 阿尔法监控端"]')!;
    const bravo = table.querySelector<HTMLButtonElement>('[aria-label="查看 布拉沃预警端"]')!;
    await act(async () => alpha.click());

    expect(table).toBeVisible();
    const detail = document.querySelector<HTMLElement>(".client-detail-sheet")!;
    expect(detail).toHaveAttribute("role", "dialog");
    expect(detail).toHaveAttribute("data-side", "right");
    const tableRegion = table.closest(".client-list-body");
    expect(tableRegion).toContainElement(detail);
    expect(tableRegion?.previousElementSibling).toHaveClass("client-list-toolbar");
    expect(tableRegion?.nextElementSibling).toHaveClass("client-list-footer");
    expect(detail).toHaveAccessibleName("阿尔法监控端");
    expect(alpha).toHaveAttribute("aria-expanded", "true");
    expect(detail).toHaveTextContent("舰队管理员");
    expect(detail).toHaveTextContent("1.0.20");
    expect(detail).toHaveTextContent("SCOUT-PC");
    const target = detail.querySelector(".client-detail-targets li")!;
    expect(target).toHaveTextContent("Alice");
    expect(target).toHaveTextContent("Tama");
    const technical = detail.querySelector("details")!;
    expect(technical).not.toHaveAttribute("open");
    expect(technical).toHaveTextContent("ocr_snapshot:3");
    await act(async () => technical.querySelector("summary")!.click());
    expect(technical).toHaveAttribute("open");

    const filters = tableRegion?.previousElementSibling?.querySelector('[aria-label="客户端筛选"]');
    expect(filters?.querySelector('input[aria-label="搜索客户端"]')).toBeInTheDocument();
    expect(filters?.querySelector('[role="combobox"][aria-label="客户端类型"]')).toHaveTextContent("类型");
    expect(filters?.querySelector('[role="combobox"][aria-label="在线状态"]')).toHaveTextContent("状态");
    expect(filters?.querySelector('[role="combobox"][aria-label="所属用户"]')).toHaveTextContent("用户");
    expect(detail).toBeVisible();

    await act(async () => bravo.click());
    expect(detail).toHaveAccessibleName("布拉沃预警端");
    expect(detail).toHaveTextContent("heartbeat timeout");
    expect(alpha).toHaveAttribute("aria-expanded", "false");
    expect(bravo).toHaveAttribute("aria-controls", detail.id);
    expect(detail.querySelector("details")).not.toHaveAttribute("open");
    await act(async () => detail.querySelector<HTMLButtonElement>('[data-slot="sheet-close"]')!.click());
    await vi.waitFor(() => expect(bravo).toHaveFocus());
    expect(table).toBeVisible();
    expect(detail).not.toBeInTheDocument();

    expect(container.querySelector('[aria-label="搜索客户端"]')).toBeInTheDocument();
  });

  it("shows and searches by the SeAT nickname while filtering by stable account ID", async () => {
    const seatOwner = { ...owner, role: "client" as const, user_id: "seat:41", username: "seat:41", display_name: "晨星" };
    const device = { ...clients[0], owner: seatOwner, user_id: seatOwner.user_id };
    const second = { ...clients[1], owner: { ...seatOwner, user_id: "seat:42", username: "seat:42", display_name: "" }, user_id: "seat:42" };
    listAdminClientsMock.mockResolvedValue({ clients: { count: 2, heartbeats: [device, second] }, keys: [] });
    await renderPage();

    const rows = [...container.querySelectorAll<HTMLTableRowElement>("tbody tr")];
    expect(cellByHeader(rows[0], "用户")).toHaveTextContent("晨星");
    expect(cellByHeader(rows[1], "用户")).toHaveTextContent("seat:42");
    const filters = { clientType: "all", online: "all" as const, userId: seatOwner.user_id };
    expect(filterAdminClients([device, second], { ...filters, search: "晨星" })).toEqual([device]);
    expect(filterAdminClients([device, second], { ...filters, search: "seat:41" })).toEqual([device]);
    await act(async () => rows[0].querySelector("button")!.click());
    const dialog = document.querySelector('[role="dialog"]')!;
    const ownerTerm = [...dialog.querySelectorAll("dt")].find((term) => term.textContent === "所属账号");
    expect(ownerTerm?.nextElementSibling).toHaveTextContent("晨星");
  });

  it("filters by search, type, online state and owner", () => {
    expect(filterAdminClients(clients, {
      search: "Tama",
      clientType: "detector_client",
      online: "online",
      userId: "user-1",
    })).toEqual([clients[0]]);

    expect(filterAdminClients(clients, {
      search: "",
      clientType: "alert_client",
      online: "offline",
      userId: "user-2",
    })).toEqual([clients[1]]);

    expect(filterAdminClients(clients, {
      search: "不存在",
      clientType: "all",
      online: "all",
      userId: "all",
    })).toEqual([]);

    expect(filterAdminClients(clients, {
      search: "eve_alpha",
      clientType: "all",
      online: "all",
      userId: "all",
    })).toEqual([]);

    const unclassified = { ...clients[0], client_type: undefined };
    expect(filterAdminClients([unclassified], {
      search: "",
      clientType: "client",
      online: "all",
      userId: "all",
    })).toEqual([unclassified]);
  });

  it("distinguishes delayed heartbeats, normal shutdown and active faults", async () => {
    const sample = { ...clients[0], age_seconds: 2, details: {} };
    const heartbeats: AdminClientHeartbeatRecord[] = [
      { ...sample, client_id: "stopped", label: "已退出设备", status: "stopped", health_status: "online" },
      { ...sample, client_id: "idle", label: "空闲设备", status: "idle", online: false, age_seconds: 40, health_status: "removed" },
      { ...sample, client_id: "delayed", label: "迟到设备", online: false, age_seconds: 17, health_status: "degraded" },
      { ...sample, client_id: "dropped", label: "失联设备", online: false, age_seconds: 27, health_status: "offline" },
      { ...sample, client_id: "failed", label: "采集失败设备", status: "error", details: { last_error: "采集失败" } },
      { ...sample, client_id: "online", label: "在线设备" },
    ];
    listAdminClientsMock
      .mockResolvedValueOnce({ clients: { count: heartbeats.length, heartbeats }, keys: [] })
      .mockResolvedValueOnce({
        clients: { count: heartbeats.length, heartbeats: heartbeats.map((client) => client.client_id === "delayed"
          ? { ...client, online: true, health_status: "online", age_seconds: 0 }
          : client) },
        keys: [],
      });

    await renderPage();
    const stateFor = (label: string) => cellByHeader(container.querySelector('[aria-label="查看 ' + label + '"]')!.closest("tr")!, "状态");
    const summary = container.querySelector('[aria-label="客户端状态"]');
    expect(stateFor("已退出设备")).toHaveTextContent("已停止");
    expect(stateFor("空闲设备")).toHaveTextContent("离线");
    expect(stateFor("迟到设备")?.querySelector('[title="心跳延迟"]')).toHaveTextContent("延迟");
    expect(stateFor("失联设备")).toHaveTextContent("离线");
    expect(stateFor("采集失败设备")).toHaveTextContent("异常");
    expect(summary).toHaveTextContent("在线2异常3");

    const filters = { search: "", clientType: "all", userId: "all" };
    expect(filterAdminClients(heartbeats, { ...filters, online: "online" }).map((client) => client.client_id))
      .toEqual(["failed", "online"]);
    expect(filterAdminClients(heartbeats, { ...filters, online: "offline" }).map((client) => client.client_id))
      .toEqual(["stopped", "idle", "dropped"]);

    const refresh = [...container.querySelectorAll("button")].find((button) => button.textContent === "刷新客户端");
    await act(async () => refresh?.click());
    expect(stateFor("迟到设备")).toHaveTextContent("在线");
    expect(summary).toHaveTextContent("在线3异常2");
  });

  it("lists one device for an installation and switches between its roles", async () => {
    const installation = "f616689c47c24ff4aec71b67b6488f53";
    const detector = {
      ...clients[0],
      client_id: "detector-client:" + installation,
      label: "Detector Client",
      user_id: "user-1",
      details: { ...clients[0].details, host: "SCOUT-PC" },
    };
    const alert = {
      ...clients[1],
      client_id: "alert-client:" + installation,
      label: "Alert Client",
      user_id: "user-1",
      details: { ...clients[1].details, host: "SCOUT-PC" },
    };
    const namesake = {
      ...detector,
      client_id: "detector-client:e7d5c95bf1964fbe84d48636746a0bb7",
    };
    const otherOwner = {
      ...alert,
      client_id: "local:" + "a".repeat(64) + ":alert-client:" + installation,
      user_id: "user-2",
      details: { ...alert.details, host: "OTHER-PC" },
    };
    const heartbeats = [detector, alert, namesake, otherOwner];
    listAdminClientsMock.mockResolvedValue({ clients: { count: heartbeats.length, heartbeats }, keys: [] });
    await renderPage();

    const rows = [...container.querySelectorAll<HTMLTableRowElement>("tbody tr")];
    expect(rows).toHaveLength(3);
    expect(cellByHeader(rows[0], "类型")).toHaveTextContent("监控端预警端");
    expect(cellByHeader(rows[1], "类型")).toHaveTextContent("监控端");
    expect(cellByHeader(rows[0], "客户端").textContent).not.toBe(cellByHeader(rows[1], "客户端").textContent);
    expect(container).toHaveTextContent("3 / 3 台设备");
    expect(container.querySelector('[aria-label="客户端状态"]')).toHaveTextContent("在线2");

    const trigger = rows[0].querySelector("button")!;
    await act(async () => trigger.click());
    const sheet = document.querySelector(".client-detail-sheet")!;
    expect(sheet.querySelector('[role="tablist"]')).toBeInTheDocument();
    expect(sheet).toHaveTextContent("Alice");
    const alertTab = [...sheet.querySelectorAll('[role="tab"]')].find((tab) => tab.textContent === "预警端")!;
    await act(async () => alertTab.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })));
    expect(alertTab).toHaveAttribute("aria-selected", "true");
    expect(sheet).toHaveTextContent("heartbeat timeout");
    expect(sheet).not.toHaveTextContent("Alice");
    expect(trigger).toHaveAttribute("aria-expanded", "true");

    await act(async () => sheet.querySelector<HTMLButtonElement>('[data-slot="sheet-close"]')!.click());
    await vi.waitFor(() => expect(trigger).toHaveFocus());
  });

  it("keeps one mini-program row and follows its latest heartbeat in open details", async () => {
    const host = "mobile-fixture-firstdevice";
    const first: AdminClientHeartbeatRecord = {
      client_id: host + "-0",
      client_type: "alert_client",
      label: "EVE Sentry 移动预警",
      owner,
      user_id: owner.user_id,
      seen_at: "2026-12-05T12:06:45Z",
      online: true,
      details: { host, last_action: "first-slot" },
    };
    const second: AdminClientHeartbeatRecord = {
      ...first,
      client_id: host + "-1",
      seen_at: "2026-12-05T12:07:26Z",
      online: false,
      details: { host, last_action: "second-slot" },
    };
    const otherHost = "mobile-fixture-otherdevice";
    const otherDevice = {
      ...first, client_id: otherHost + "-0", label: "另一台小程序",
      details: { host: otherHost },
    };
    const otherAccount = {
      ...first, client_id: "local:" + "a".repeat(64) + ":" + first.client_id,
      label: "其他账号的小程序", user_id: "user-2", owner: null,
    };
    const latest = {
      ...first, seen_at: "2026-12-05T12:08:00Z",
      details: { host, last_action: "latest-heartbeat" },
    };
    listAdminClientsMock
      .mockResolvedValueOnce({ clients: { count: 4, heartbeats: [first, otherDevice, otherAccount, second] }, keys: [] })
      .mockResolvedValueOnce({ clients: { count: 3, heartbeats: [latest, otherDevice, otherAccount] }, keys: [] });
    await renderPage();

    expect(container.querySelectorAll("tbody tr")).toHaveLength(3);
    const trigger = container.querySelector<HTMLButtonElement>('[aria-label="查看 EVE Sentry 移动预警"]')!;
    const row = trigger.closest("tr")!;
    expect(row.querySelector("time")).toHaveAttribute("datetime", second.seen_at);
    expect(cellByHeader(row, "状态")).toHaveTextContent("离线");
    await act(async () => trigger.click());

    const detail = document.querySelector(".client-detail-sheet");
    expect(detail).toHaveTextContent("second-slot");
    const refresh = [...container.querySelectorAll("button")].find((button) => button.textContent === "刷新客户端");
    await act(async () => refresh?.click());
    expect(container.querySelectorAll("tbody tr")).toHaveLength(3);
    expect(row.querySelector("time")).toHaveAttribute("datetime", latest.seen_at);
    expect(cellByHeader(row, "状态")).toHaveTextContent("在线");
    expect(detail).toHaveTextContent("latest-heartbeat");
    expect(trigger).toHaveAttribute("aria-expanded", "true");
  });

  it("shows an explicit empty state when no heartbeat has been received", async () => {
    listAdminClientsMock.mockResolvedValue({
      clients: { count: 0, heartbeats: [] },
      keys: [],
    });
    await renderPage();

    expect(container).toHaveTextContent("没有符合筛选条件的客户端");
    expect(container).toHaveTextContent("0 / 0 台设备");
  });

  it("keeps key usage and credentials out of the client inventory", async () => {
    listAdminClientsMock.mockResolvedValue(snapshot);
    await renderPage();
    expect(container.querySelector('[role="tablist"]')).not.toBeInTheDocument();
    expect(container).not.toHaveTextContent("密钥使用");
    expect(container.querySelector('[aria-label="搜索密钥使用"]')).not.toBeInTheDocument();

    await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="查看 阿尔法监控端"]')!.click());
    const detail = document.querySelector(".client-detail-sheet");
    expect(detail).toHaveTextContent("舰队管理员");
    expect(detail).not.toHaveTextContent("使用密钥");
    expect(detail).not.toHaveTextContent("阿尔法设备");
    expect(detail).not.toHaveTextContent("eve_alpha");
  });

  it("refreshes client status in the background and clears the timer on unmount", async () => {
    vi.useFakeTimers();
    const refreshedSnapshot: AdminClientsSnapshot = {
      ...snapshot,
      clients: {
        ...snapshot.clients,
        heartbeats: [{
          ...clients[0],
          online: false,
          details: { ...clients[0].details, last_action: "heartbeat_refreshed" },
        }, clients[1]],
      },
    };
    let resolveRefresh: (value: AdminClientsSnapshot) => void = () => undefined;
    listAdminClientsMock
      .mockResolvedValueOnce(snapshot)
      .mockImplementationOnce(() => new Promise((resolve) => { resolveRefresh = resolve; }));
    await renderPage();

    expect(listAdminClientsMock).toHaveBeenCalledTimes(1);
    await act(async () => {
      container.querySelector<HTMLButtonElement>('[aria-label="查看 阿尔法监控端"]')?.click();
    });
    const detail = document.querySelector(".client-detail-sheet");
    expect(detail).toHaveTextContent("ocr_snapshot:3");

    await act(async () => {
      vi.advanceTimersByTime(15_000);
      await Promise.resolve();
    });

    expect(listAdminClientsMock).toHaveBeenCalledTimes(2);
    const refreshButton = Array.from(container.querySelectorAll("button"))
      .find((button) => button.textContent?.includes("刷新客户端"));
    expect(refreshButton).not.toHaveClass("ui-btn-loading");
    expect(detail).toHaveTextContent("ocr_snapshot:3");

    await act(async () => {
      resolveRefresh(refreshedSnapshot);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container).toHaveTextContent("阿尔法监控端");
    expect(detail).toHaveTextContent("heartbeat_refreshed");

    await act(async () => root?.unmount());
    root = null;
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    expect(listAdminClientsMock).toHaveBeenCalledTimes(2);
  });

  it("paginates clients and returns to the first page when filters change", async () => {
    const pagedClients = Array.from({ length: 25 }, (_, index) => ({
      ...clients[0],
      client_id: `detector-client:${index + 1}`,
      label: `巡逻客户端 ${String(index + 1).padStart(2, "0")}`,
    }));
    listAdminClientsMock.mockResolvedValue({
      clients: { count: pagedClients.length, heartbeats: pagedClients },
      keys: [],
    });
    await renderPage();

    const secondPage = Array.from(container.querySelectorAll<HTMLElement>(".ui-pagination-item"))
      .find((item) => item.textContent?.trim() === "2");
    expect(secondPage).toBeDefined();
    expect(container).toHaveTextContent("巡逻客户端 01");
    expect(container).not.toHaveTextContent("巡逻客户端 21");

    await act(async () => secondPage?.click());
    expect(container).toHaveTextContent("巡逻客户端 21");
    expect(container).not.toHaveTextContent("巡逻客户端 01");

    const client = container.querySelector<HTMLButtonElement>('[aria-label="查看 巡逻客户端 21"]')!;
    await act(async () => client.click());
    expect(document.querySelector(".client-detail-sheet")).toHaveTextContent("巡逻客户端 21");
    await act(async () => document.querySelector<HTMLButtonElement>('.client-detail-sheet [data-slot="sheet-close"]')!.click());
    expect(container.querySelector(".ui-pagination-item-active")).toHaveTextContent("2");
    await vi.waitFor(() => expect(client).toHaveFocus());

    const searchInput = container.querySelector<HTMLInputElement>('[aria-label="搜索客户端"]');
    await act(async () => {
      const valueSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      valueSetter?.call(searchInput, "巡逻客户端");
      searchInput?.dispatchEvent(new Event("input", { bubbles: true }));
    });

    expect(container.querySelector(".ui-pagination-item-active")).toHaveTextContent("1");
    expect(container).toHaveTextContent("巡逻客户端 01");
    expect(container).not.toHaveTextContent("巡逻客户端 21");
  });
});
