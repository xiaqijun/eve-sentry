import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ToastProvider } from "@/components/ui";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { AdminBotIntegrationsPage } from "./AdminBotIntegrationsPage";
import { apiRequest } from "./api";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
vi.mock("./api", () => ({ apiRequest: vi.fn() }));

const qq = {
  id: "qq", title: "QQ 机器人", enabled: true, credentials_configured: true, running: true,
  editable: true, revision: "current", configuration_error: false,
  fields: [
    { key: "app_id", label: "App ID", value: "12345", secret: false, configured: true, max_length: 128 },
    { key: "app_secret", label: "App Secret", secret: true, configured: true, max_length: 512 },
  ],
};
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
    <QueryClientProvider client={client}><ToastProvider><AdminBotIntegrationsPage /></ToastProvider></QueryClientProvider>
  ));
}

async function waitForContent(content: string) {
  await vi.waitFor(async () => {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)); });
    expect(container).toHaveTextContent(content);
  });
}

it("lists plugin metadata, masks saved secrets, and saves the edited configuration", async () => {
  vi.mocked(apiRequest)
    .mockResolvedValueOnce({ platforms: [qq, { ...qq, id: "other", title: "Other platform", editable: false, running: false }] })
    .mockResolvedValueOnce({ platforms: [{ ...qq, enabled: false, running: false }] });
  await openPage();
  await waitForContent("运行中");
  expect(container).toHaveTextContent("已启用");
  expect(container).toHaveTextContent("已配置");
  expect(container).toHaveTextContent("Other platform");
  expect(container).toHaveTextContent("未运行");

  const setup = container.querySelector<HTMLButtonElement>('[aria-haspopup="dialog"]')!;
  setup.focus();
  await act(async () => setup.click());
  const dialog = document.querySelector('[role="dialog"]');
  expect(dialog).toHaveAccessibleName("配置QQ 机器人");
  expect(dialog?.querySelector('input[type="password"]')).toHaveValue("");
  expect(dialog?.querySelector('input[type="text"]')).toHaveValue("12345");
  await act(async () => dialog?.querySelector<HTMLButtonElement>('[role="switch"]')?.click());
  const save = [...dialog!.querySelectorAll("button")].find(button => button.textContent === "保存")!;
  await act(async () => save.click());
  await waitForContent("未启用");
  expect(document.querySelector('[role="dialog"]')).not.toBeInTheDocument();
  expect(vi.mocked(apiRequest).mock.calls[1]).toEqual(["/api/v1/admin/bot-integrations", {
    method: "POST",
    body: JSON.stringify({ id: "qq", revision: "current", enabled: false, fields: {} }),
  }]);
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

it("edits the Feishu plugin without displaying its saved Webhook or signing secret", async () => {
  const feishu = {
    ...qq, id: "feishu", title: "飞书群机器人", revision: "feishu-config", delivery_failed: true,
    fields: [
      { key: "webhook_url", label: "Webhook 地址", secret: true, configured: true, max_length: 256 },
      { key: "signing_secret", label: "签名密钥（可选）", secret: true, configured: true, max_length: 512, clearable: true },
    ],
  };
  vi.mocked(apiRequest)
    .mockResolvedValueOnce({ platforms: [qq, feishu] })
    .mockResolvedValueOnce({ platforms: [qq, { ...feishu, delivery_failed: false }] });
  await openPage();
  await waitForContent("最近投递失败");
  await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="配置飞书群机器人"]')?.click());
  const dialog = document.querySelector('[role="dialog"]')!;
  for (const input of dialog.querySelectorAll('input[type="password"]')) expect(input).toHaveValue("");
  const button = (label: string) => [...dialog.querySelectorAll("button")].find(item => item.textContent === label)!;
  await act(async () => button("移除密钥").click());
  await act(async () => button("保存").click());
  expect(vi.mocked(apiRequest).mock.calls[1]?.[1]?.body).toBe(JSON.stringify({
    id: "feishu", revision: "feishu-config", enabled: true, fields: { signing_secret: null },
  }));
});

it("shows an empty state when the server has no platforms", async () => {
  vi.mocked(apiRequest).mockResolvedValue({ platforms: [] });
  await openPage();
  await waitForContent("暂无通知平台");
});
