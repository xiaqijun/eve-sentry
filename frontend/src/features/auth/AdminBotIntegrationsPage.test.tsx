import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { AdminBotIntegrationsPage } from "./AdminBotIntegrationsPage";
import { apiRequest } from "./api";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
vi.mock("./api", () => ({ apiRequest: vi.fn() }));

const qq = { id: "qq", enabled: true, credentials_configured: true, running: true };
let container: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
let client: QueryClient;

beforeEach(() => {
  vi.mocked(apiRequest).mockReset();
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  client = new QueryClient();
});

afterEach(async () => {
  await act(async () => root.unmount());
  client.clear();
  container.remove();
});

async function openPage() {
  await act(async () => root.render(
    <QueryClientProvider client={client}><AdminBotIntegrationsPage /></QueryClientProvider>
  ));
}

async function waitForContent(content: string) {
  await vi.waitFor(async () => {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
    expect(container).toHaveTextContent(content);
  });
}

it("shows each platform from the server and keeps credential values out of the setup dialog", async () => {
  vi.mocked(apiRequest).mockResolvedValue({ platforms: [qq, { ...qq, id: "other-platform", enabled: false, running: false }] });
  await openPage();
  await waitForContent("运行中");
  expect(container).toHaveTextContent("已启用");
  expect(container).toHaveTextContent("已配置");
  expect(container).toHaveTextContent("other-platform");
  expect(container).toHaveTextContent("未运行");

  const setup = container.querySelector<HTMLButtonElement>('[aria-haspopup="dialog"]')!;
  setup.focus();
  await act(async () => setup.click());
  const dialog = document.querySelector('[role="dialog"]');
  expect(dialog).toHaveAccessibleName("QQ 机器人接入方式");
  expect(dialog).toHaveTextContent("EVE_SENTRY_SERVER_QQ_BOT_APP_SECRET");
  await act(async () => dialog?.querySelector<HTMLButtonElement>('button[aria-label="关闭"]')?.click());
  expect(dialog).not.toBeInTheDocument();
});

it("can refresh after an unsuccessful status request", async () => {
  vi.mocked(apiRequest).mockRejectedValueOnce(new Error("failed")).mockResolvedValueOnce({ platforms: [qq] });
  await openPage();
  await waitForContent("读取 BOT 接入状态失败");
  const refresh = [...container.querySelectorAll("button")].find(button => button.textContent?.includes("刷新状态"))!;
  await act(async () => refresh.click());
  await waitForContent("运行中");
  expect(container).not.toHaveTextContent("读取 BOT 接入状态失败");
  expect(apiRequest).toHaveBeenCalledTimes(2);
});

it("shows an empty state when the server has no platforms", async () => {
  vi.mocked(apiRequest).mockResolvedValue({ platforms: [] });
  await openPage();
  await waitForContent("暂无通知平台");
});
