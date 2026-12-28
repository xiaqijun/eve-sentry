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
  const deadline = Date.now() + 2500;
  while (!container.textContent?.includes(content) && Date.now() < deadline) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)); });
  }
  expect(container).toHaveTextContent(content);
}

it("lists plugin metadata, masks saved secrets, and saves the edited configuration", async () => {
  vi.mocked(apiRequest)
    .mockResolvedValueOnce({ platforms: [qq, { ...qq, id: "other", title: "Other platform", editable: false, running: false }] })
    .mockResolvedValueOnce({ platforms: [{ ...qq, enabled: false, running: false }] });
  await openPage();
  await waitForContent("QQ 机器人");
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
  await waitForContent("QQ 机器人");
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

it("summarizes running processes and groups only reported problems by platform", async () => {
  vi.mocked(apiRequest).mockResolvedValue({ platforms: [
    { ...qq, configuration_error: true, delivery_failed: true, editable: false },
    { ...qq, id: "paused", title: "暂停平台", enabled: false, running: false },
    { ...qq, id: "offline", title: "待启动平台", running: false },
  ] });
  await openPage();
  await waitForContent("暂停平台");
  const overview = container.querySelector('[aria-label="接入概况"]');
  expect(overview).toHaveTextContent(/运行中\s*1/);
  expect(overview).toHaveTextContent(/通知平台\s*3/);
  expect(overview).toHaveTextContent(/异常平台\s*2/);
  const [first, paused, offline] = container.querySelectorAll(".bot-platform-row");
  expect(first.querySelector('[role="status"]')).toHaveTextContent("配置读取失败、最近投递失败");
  expect(paused.querySelector('[role="status"]')).toBeNull();
  expect(offline.querySelector('[role="status"]')).toHaveTextContent("已启用，进程未运行");
  expect(first.querySelector("button")).toBeNull();
});

it("does not show a problem panel or imply successful deliveries without statistics", async () => {
  vi.mocked(apiRequest).mockResolvedValue({ platforms: [qq] });
  await openPage();
  await waitForContent("QQ 机器人");
  expect(container.querySelector('[aria-label="接入概况"]')).toHaveTextContent(/异常平台\s*0/);
  expect(container).not.toHaveTextContent("当前异常");
  expect(container).toHaveTextContent("暂无统计");
  expect(container).not.toHaveTextContent("%");
});

it("separates delivery rates, zero attempts and missing statistics without exposing configuration", async () => {
  vi.mocked(apiRequest).mockResolvedValue({ platforms: [
    { ...qq, delivery_stats: { success: 1256, failed: 3 } },
    { ...qq, id: "feishu", title: "飞书群机器人", delivery_stats: { success: 0, failed: 0 } },
    { ...qq, id: "other", title: "其他平台", delivery_stats: null },
  ] });
  await openPage();
  await waitForContent("飞书群机器人");
  const [sent, idle, unknown] = container.querySelectorAll('[aria-label="发送统计"]');
  expect(sent).toHaveTextContent("99.8%");
  expect(sent).toHaveTextContent("共 1,259 次");
  expect(sent).toHaveTextContent("成功1,256失败3");
  expect(idle).toHaveTextContent("暂无发送");
  expect(idle).toHaveTextContent("共 0 次");
  expect(idle).toHaveTextContent("成功0失败0");
  expect(idle).not.toHaveTextContent("%");
  expect(unknown).toHaveTextContent("暂无统计");
  expect(unknown).not.toHaveTextContent("共 0 次");
  expect(unknown).toHaveTextContent("成功—失败—");
  expect(container).not.toHaveTextContent("App ID");
  expect(container).not.toHaveTextContent("12345");
  expect(container.querySelector('[aria-label="接入概况"]')).toHaveTextContent(/异常平台\s*0/);
});

it("distinguishes all successes and failures from rounded partial rates", async () => {
  vi.mocked(apiRequest).mockResolvedValue({ platforms: [
    [1, 0], [0, 1], [9999, 1], [1, 9999],
  ].map(([success, failed], i) => ({ ...qq, id: String(i), delivery_stats: { success, failed } })) });
  await openPage();
  await waitForContent("QQ 机器人");
  const rates = container.querySelectorAll('[aria-label="发送统计"] strong');
  expect(Array.from(rates, item => item.textContent)).toEqual(["100%", "0%", ">99.9%", "<0.1%"]);
});

it("shows read-only public details on demand and never renders a saved secret", async () => {
  vi.mocked(apiRequest).mockResolvedValue({ platforms: [
    { ...qq, editable: false, fields: [qq.fields[0], { ...qq.fields[1], value: "private-value" }] },
  ] });
  await openPage();
  await waitForContent("QQ 机器人");
  expect(container).not.toHaveTextContent("12345");
  await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="查看QQ 机器人配置"]')!.click());
  const dialog = document.querySelector('[role="dialog"]')!;
  expect(dialog).toHaveAccessibleName("QQ 机器人配置（只读）");
  expect(dialog).toHaveTextContent("App ID12345App Secret已配置");
  expect(dialog.innerHTML).not.toContain("private-value");
  expect(dialog.querySelector("input")).toBeNull();
  expect(dialog).not.toHaveTextContent("保存");
});

it("shows weighted latency, retries, runtime failures and interactive hourly counts", async () => {
  const at = Date.UTC(2026, 11, 13, 8) / 1000;
  const hourly = Array.from({ length: 24 }, (_, index) => ({
    at: at + index * 3600, success: index === 0 ? null : index, failed: index === 0 ? null : 0,
  }));
  const metrics = {
    today: 7, sample_count: 3, avg_latency_ms: 100, retries: 2, consecutive_failures: 1,
    last_attempt_at: at, last_failure_at: at, last_error: "rate_limited", hourly,
  };
  vi.mocked(apiRequest).mockResolvedValue({ platforms: [
    { ...qq, delivery_metrics: metrics, runtime_error: "worker_stopped" },
    { ...qq, id: "feishu", title: "飞书群机器人",
      delivery_metrics: { ...metrics, today: 5, sample_count: 1, avg_latency_ms: 700 } },
  ] });
  await openPage();
  await waitForContent("QQ 机器人");
  const overview = container.querySelector('[aria-label="接入概况"]');
  expect(overview).toHaveTextContent("今日发送12");
  expect(overview).toHaveTextContent("平均延迟250 ms");
  const first = container.querySelector(".bot-platform-row")!;
  expect(first).toHaveTextContent("最近运行异常");
  expect(first).toHaveTextContent("平台限流 12/13 16:00");
  expect(first).toHaveTextContent("重试2连续失败1最后发送16:00");
  const chart = first.querySelector<HTMLElement>('[role="slider"]')!;
  expect(chart.children).toHaveLength(24);
  await act(async () => chart.focus());
  await act(async () => { chart.dispatchEvent(new KeyboardEvent("keydown", { key: "Home", bubbles: true })); });
  expect(chart).toHaveAttribute("aria-valuetext", "16:00 未采集");
  await act(async () => { chart.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })); });
  expect(chart).toHaveAttribute("aria-valuetext", "17:00 成功 1 · 失败 0");
});

it("explains skipped events separately from successful attempts", async () => {
  vi.mocked(apiRequest).mockResolvedValue({ platforms: [
    { ...qq, id: "feishu", title: "飞书群机器人", delivery_stats: { success: 86, failed: 0 },
      event_delivery: { total: 100, delivered: 86, expired: 10, rejected: 1, superseded: 3, oldest_pending_seconds: 32 } },
    { ...qq, delivery_stats: { success: 7, failed: 0 } },
  ] });
  await openPage();
  await waitForContent("飞书群机器人");
  const [feishu, other] = container.querySelectorAll('[aria-label="发送统计"]');
  expect(feishu).toHaveTextContent("发送成功率100%");
  expect(feishu).toHaveTextContent("事件覆盖率86%");
  expect(feishu).toHaveTextContent("86 / 100 条");
  expect(feishu).toHaveTextContent("过期10拒收1已替代3最久待发32 s");
  expect(other).not.toHaveTextContent("事件覆盖率");
});
