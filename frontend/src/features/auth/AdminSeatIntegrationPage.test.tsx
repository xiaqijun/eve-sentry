import { ToastProvider } from "@/components/ui";
import "@testing-library/jest-dom/vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSeatIntegrationPage } from "./AdminSeatIntegrationPage";

const api = vi.hoisted(() => ({
  apiPath: (path: string) => path,
  fetchCurrentSeatServiceToken: vi.fn(),
  fetchSeatActivity: vi.fn(),
  fetchSeatErrors: vi.fn(),
  fetchSeatUsage: vi.fn(),
  fetchSeatIntegration: vi.fn(),
  updateSeatIntegration: vi.fn(),
  saveSeatServiceToken: vi.fn(),
}));
const clipboard = vi.hoisted(() => vi.fn());
vi.mock("./api", () => api);
vi.mock("../../lib/clipboard", () => ({ copyToClipboard: clipboard }));

const standalone = {
  enabled: false,
  local_issuance: true,
  token_configured: true,
  token_copy_available: true,
  revision: 2,
  editable: true,
  last_authenticated_at: null,
};

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true;

describe("SeAT integration page", () => {
  let element: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    element = document.createElement("div");
    document.body.appendChild(element);
    root = createRoot(element);
    api.fetchSeatActivity.mockReset().mockResolvedValue([]);
    api.fetchSeatErrors.mockReset().mockResolvedValue([]);
    api.fetchSeatUsage.mockReset().mockResolvedValue([]);
    api.fetchSeatIntegration.mockReset();
    api.fetchCurrentSeatServiceToken.mockReset();
    api.updateSeatIntegration.mockReset();
    api.saveSeatServiceToken.mockReset();
    clipboard.mockReset().mockResolvedValue(undefined);
  });

  afterEach(async () => {
    await act(async () => {

      root.unmount();
    });
    element.remove();
  });

  async function render() {
    await act(async () => root.render(<ToastProvider><AdminSeatIntegrationPage /></ToastProvider>));
  }

  function modeControls() {
    const panel = element.querySelector('section[aria-labelledby="seat-config-title"]')!;
    const toggle = panel.querySelector<HTMLButtonElement>('[role="switch"]')!;
    const save = Array.from(panel.querySelectorAll("button")).find((button) => button.textContent === "保存模式")!;
    return { panel, toggle, save };
  }

  async function selectLogTab(label: string) {
    const tab = Array.from(element.querySelectorAll<HTMLButtonElement>('[role="tab"]'))
      .find((button) => button.textContent?.includes(label))!;
    expect(tab).toBeInTheDocument();
    await act(async () => tab.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })));
    expect(tab).toHaveAttribute("aria-selected", "true");
    const panel = document.getElementById(tab.getAttribute("aria-controls")!)!;
    expect(panel).toBeVisible();
    return panel;
  }

  it("shows the mode controls directly in connection settings and saves the chosen revision", async () => {
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    api.updateSeatIntegration.mockResolvedValue({ ...standalone, enabled: true, local_issuance: false, revision: 3 });
    await render();
    const { panel, toggle, save } = modeControls();
    expect(panel).toHaveTextContent(window.location.origin);
    expect(toggle).toBeVisible();
    expect(toggle.closest("details")).toBeNull();
    expect(save).toBeVisible();
    expect(toggle).toHaveAccessibleName("启用 SeAT");
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(save).toBeDisabled();
    await act(async () => toggle.click());
    expect(save).toBeEnabled();
    expect(api.updateSeatIntegration).not.toHaveBeenCalled();
    await act(async () => save.click());
    expect(api.updateSeatIntegration).toHaveBeenCalledWith(true, 2);
    expect(element.querySelector(".connection-mode h2")).toHaveTextContent("SeAT 版");
    expect(api.fetchSeatActivity).toHaveBeenCalledTimes(2);
    expect(document.body.querySelector('.toast-success[role="status"]')).toHaveTextContent("已切换至 SeAT 版");
  });

  it("keeps the mode controls visible during loading and enables editing after settings load", async () => {
    let finish!: (value: typeof standalone) => void;
    api.fetchSeatIntegration.mockReturnValue(new Promise<typeof standalone>((resolve) => { finish = resolve; }));
    await render();
    const { toggle, save } = modeControls();
    const token = element.querySelector(".connection-token-value");
    expect(toggle).toBeVisible();
    expect(toggle).toBeDisabled();
    expect(save).toBeDisabled();
    expect(token).toHaveTextContent("—");
    await act(async () => finish({ ...standalone, token_configured: false, token_copy_available: false }));
    expect(modeControls().toggle).toBe(toggle);
    expect(toggle).toBeEnabled();
    expect(save).toBeDisabled();
    expect(element.querySelector(".connection-token-value")).toBe(token);
    expect(token).toHaveTextContent("—");
    expect(element.querySelector('[aria-label="已隐藏的服务令牌"]')).not.toBeInTheDocument();
  });

  it("copies the current token without generating a replacement", async () => {
    const token = "f".repeat(64);
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    api.fetchCurrentSeatServiceToken.mockResolvedValue(token);
    await render();
    const buttons = Array.from(element.querySelectorAll("button"));
    const copy = buttons.find((button) => button.textContent === "复制令牌")!;
    const update = buttons.find((button) => button.textContent === "更新令牌")!;
    const refresh = buttons.find((button) => button.textContent === "刷新状态")!;
    expect(update.closest(".ui-card")?.querySelectorAll("button")).toHaveLength(2);
    expect(element).not.toHaveTextContent("导入现有令牌");
    expect(element.querySelector('[aria-label="已隐藏的服务令牌"]')).toHaveTextContent("••••••••");
    expect(copy).toBeEnabled();
    expect(element).not.toHaveTextContent(token);
    expect(api.fetchCurrentSeatServiceToken).not.toHaveBeenCalled();
    await act(async () => copy.click());
    expect(clipboard).toHaveBeenCalledWith(token);
    expect(document.body.querySelector('.toast-success[role="status"]')).toHaveTextContent("令牌已复制");
    expect(element.querySelector(".seat-integration-page")).not.toHaveTextContent("令牌已复制");
    expect(element).not.toHaveTextContent(token);
    expect(api.saveSeatServiceToken).not.toHaveBeenCalled();
    expect(api.fetchSeatActivity).toHaveBeenCalledTimes(2);
    await act(async () => refresh.click());
    expect(copy).toBeEnabled();
    await act(async () => copy.click());
    expect(api.fetchCurrentSeatServiceToken).toHaveBeenCalledTimes(2);
  });

  it("shows when a legacy token is pending recovery and enables copy after refreshing", async () => {
    api.fetchSeatIntegration.mockResolvedValueOnce({ ...standalone, token_copy_available: false });
    api.fetchSeatIntegration.mockResolvedValueOnce(standalone);
    await render();
    const buttons = Array.from(element.querySelectorAll("button"));
    const copy = buttons.find((button) => button.textContent === "复制令牌")!;
    const refresh = buttons.find((button) => button.textContent === "刷新状态")!;
    expect(element).toHaveTextContent("待恢复");
    expect(copy).toBeDisabled();
    await act(async () => refresh.click());
    expect(element).not.toHaveTextContent("待恢复");
    expect(copy).toBeEnabled();
  });

  it("requires confirmation before replacing a configured token, then refreshes the audit list", async () => {
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    api.saveSeatServiceToken.mockResolvedValue({ ...standalone, revision: 3 });
    await render();
    const update = Array.from(element.querySelectorAll("button")).find(button => button.textContent === "更新令牌")!;
    await act(async () => update.click());
    const confirmation = document.querySelector('[role="alertdialog"]')!;
    expect(confirmation).toHaveAccessibleName("更新服务令牌？");
    expect(api.saveSeatServiceToken).not.toHaveBeenCalled();
    const confirm = Array.from(confirmation.querySelectorAll("button")).find(button => button.textContent === "更新令牌")!;
    await act(async () => confirm.click());
    expect(api.saveSeatServiceToken).toHaveBeenCalledWith(2);
    expect(api.fetchSeatActivity).toHaveBeenCalledTimes(2);
    expect(api.fetchCurrentSeatServiceToken).not.toHaveBeenCalled();
  });

  it("confirms an address copy only after the clipboard write succeeds", async () => {
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    clipboard.mockRejectedValueOnce(new DOMException("Clipboard unavailable", "NotAllowedError"));
    await render();
    const copyAddress = element.querySelector<HTMLButtonElement>('[aria-label="复制地址"]')!;
    const successMessages = () => Array.from(document.querySelectorAll(".toast-success"), (toast) => toast.textContent);
    await act(async () => copyAddress.click());
    expect(document.querySelector('.toast-error[role="alert"]')).toHaveTextContent("复制地址失败");
    expect(successMessages()).not.toContain("Sentry 地址已复制");
    await act(async () => copyAddress.click());
    expect(clipboard).toHaveBeenLastCalledWith(window.location.origin);
    expect(successMessages()).toContain("Sentry 地址已复制");
    expect(element.querySelector(".seat-integration-page")).not.toHaveTextContent("Sentry 地址已复制");
    expect(api.fetchCurrentSeatServiceToken).not.toHaveBeenCalled();
  });

  it("shows the missing token and prevents enabling before setup", async () => {
    api.fetchSeatIntegration.mockResolvedValue({ ...standalone, token_configured: false, token_copy_available: false });
    await render();
    const { panel, toggle, save } = modeControls();
    await act(async () => toggle.click());
    expect(panel).toHaveTextContent("请先更新令牌");
    expect(save).toBeDisabled();
  });

  it("switches an active SeAT integration back to standalone without rotating its token", async () => {
    api.fetchSeatIntegration.mockResolvedValue({ ...standalone, enabled: true, local_issuance: false });
    api.updateSeatIntegration.mockResolvedValue({ ...standalone, revision: 3 });
    await render();

    const { toggle, save } = modeControls();
    expect(toggle).toHaveAttribute("aria-checked", "true");
    await act(async () => toggle.click());
    expect(element.querySelector(".connection-mode h2")).toHaveTextContent("SeAT 版");
    expect(api.updateSeatIntegration).not.toHaveBeenCalled();

    await act(async () => save.click());
    expect(api.updateSeatIntegration).toHaveBeenCalledExactlyOnceWith(false, 2);
    expect(element.querySelector(".connection-mode h2")).toHaveTextContent("独立版");
    expect(save).toBeDisabled();
    expect(api.saveSeatServiceToken).not.toHaveBeenCalled();
  });

  it("disables the switch and save button for read-only settings", async () => {
    api.fetchSeatIntegration.mockResolvedValue({ ...standalone, editable: false });
    await render();

    const { panel, toggle, save } = modeControls();
    expect(panel).toHaveTextContent("只读");
    expect(toggle).toBeDisabled();
    expect(save).toBeDisabled();
    await act(async () => { toggle.click(); save.click(); });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(api.updateSeatIntegration).not.toHaveBeenCalled();
  });

  it("blocks repeated saves while pending and retains the selected mode after a failure", async () => {
    let rejectRequest!: (error: Error) => void;
    const request = new Promise<typeof standalone>((_, reject) => { rejectRequest = reject; });
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    api.updateSeatIntegration.mockReturnValueOnce(request)
      .mockResolvedValueOnce({ ...standalone, enabled: true, local_issuance: false, revision: 3 });
    await render();

    const { toggle, save } = modeControls();
    await act(async () => toggle.click());
    await act(async () => save.click());
    expect(toggle).toBeDisabled();
    expect(save).toBeDisabled();
    await act(async () => save.click());
    expect(api.updateSeatIntegration).toHaveBeenCalledExactlyOnceWith(true, 2);

    await act(async () => rejectRequest(new Error("保存请求超时")));
    expect(document.querySelector('.toast-error[role="alert"]')).toBeInTheDocument();
    expect(element.querySelector(".connection-mode h2")).toHaveTextContent("独立版");
    expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(save).toBeEnabled();

    await act(async () => save.click());
    expect(api.updateSeatIntegration).toHaveBeenCalledTimes(2);
    expect(api.updateSeatIntegration).toHaveBeenLastCalledWith(true, 2);
    expect(element.querySelector(".connection-mode h2")).toHaveTextContent("SeAT 版");
  });

  it("separates service authentication from audit activity", async () => {
    const authenticatedAt = "2026-12-05T19:32:18+00:00";
    const copiedAt = "2026-12-05T20:14:09+00:00";
    api.fetchSeatIntegration.mockResolvedValue({ ...standalone, enabled: true, last_authenticated_at: authenticatedAt });
    api.fetchSeatActivity.mockResolvedValue([{ id: "audit-4", action: "seat.integration.token_copy", created_at: copiedAt }]);
    await render();

    expect(element).toHaveTextContent("接入日志");
    expect(element.querySelector(`time[datetime="${authenticatedAt}"]`)).toBeVisible();
    const copyTime = element.querySelector(`time[datetime="${copiedAt}"]`);
    expect(copyTime).toBeVisible();
    expect(copyTime).toHaveTextContent(/\d/);
    expect(element).not.toHaveTextContent("暂无记录");
    expect(api.fetchCurrentSeatServiceToken).not.toHaveBeenCalled();
  });

  it("keeps configured mode and credential controls available if loading activity fails", async () => {
    api.fetchSeatIntegration.mockResolvedValue({ ...standalone, enabled: true });
    api.fetchSeatActivity.mockRejectedValueOnce(new Error("unavailable"));
    await render();
    expect(element).toHaveTextContent("等待鉴权");
    expect(element).toHaveTextContent("加载失败");
    expect(element).not.toHaveTextContent("暂无记录");
    expect(Array.from(element.querySelectorAll("button")).find(button => button.textContent === "复制令牌")).toBeEnabled();
    const retry = Array.from(element.querySelectorAll("button")).find(button => button.textContent?.includes("重试"))!;
    await act(async () => retry.click());
    expect(api.fetchSeatActivity).toHaveBeenCalledTimes(2);
    expect(element).not.toHaveTextContent("加载失败");
    expect(element).toHaveTextContent("暂无记录");
  });

  it("keeps historical events visible when the integration is disabled", async () => {
    const revokedAt = "2026-12-04T12:16:44Z";
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    api.fetchSeatActivity.mockResolvedValue([{ id: "audit-5", action: "seat_key.revoked", created_at: revokedAt }]);
    await render();
    expect(element).toHaveTextContent("独立版");
    expect(element).not.toHaveTextContent("等待鉴权");
    expect(element.querySelector(`time[datetime="${revokedAt}"]`)).toBeVisible();
  });

  it("distinguishes the operator from the account affected by an automated key action", async () => {
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    const created_at = "2026-12-04T12:16:44Z";
    api.fetchSeatActivity.mockResolvedValue([
      { id: "admin", action: "seat.integration.token_copy", created_at, actor_name: "值班员" },
      { id: "account", action: "seat_key.created", created_at, account_name: "HaDemo1" },
      { id: "historical", action: "seat_key.revoked", created_at },
    ]);
    await render();
    const [admin, account, historical] = element.querySelectorAll(".seat-activity-list li");
    expect(admin).toHaveTextContent("操作人值班员");
    expect(account).toHaveTextContent("来源SeAT 服务");
    expect(account).toHaveTextContent("关联账号HaDemo1");
    expect(historical).toHaveTextContent("关联账号未记录");
  });

  it("shows recorded events even if reading the settings fails", async () => {
    const issuedAt = "2026-12-03T09:00:00Z";
    api.fetchSeatIntegration.mockRejectedValue(new Error("无法读取配置"));
    api.fetchSeatActivity.mockResolvedValue([{ id: "audit-6", action: "seat_key.created", created_at: issuedAt }]);
    await render();
    expect(element).toHaveTextContent("无法读取配置");
    expect(element.querySelector(`time[datetime="${issuedAt}"]`)).toBeVisible();
    expect(Array.from(element.querySelectorAll("button")).find(button => button.textContent === "复制令牌")).toBeDisabled();
  });

  it("loads usage on demand with account, system, both timestamps and actual seconds", async () => {
    const started = "2026-12-05T22:14:00Z";
    const ended = "2026-12-05T22:15:15Z";
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    api.fetchSeatUsage.mockResolvedValue([
      { id: "session-a", account_name: "HaDemo6", system_id: "30000001", system_name: "S-KSWL",
        started_at: started, ended_at: ended, duration_seconds: 75 },
      { id: "session-b", account_name: "HaDemo1", system_id: "30034992", system_name: null,
        started_at: "2026-12-04T00:00:00Z", ended_at: "2026-12-04T00:00:08Z", duration_seconds: 8 },
    ]);
    await render();
    expect(element.querySelector('[role="tab"][aria-selected="true"]')).toHaveAccessibleName(/接入日志/);
    expect(api.fetchSeatUsage).not.toHaveBeenCalled();
    const usage = await selectLogTab("消费日志");
    expect(api.fetchSeatUsage).toHaveBeenCalledOnce();
    expect(usage).toHaveTextContent("HaDemo6");
    expect(usage).toHaveTextContent("S-KSWL");
    expect(usage).toHaveTextContent(/75\s*秒/);
    expect(usage).toHaveTextContent("HaDemo1");
    expect(usage).toHaveTextContent("30034992");
    expect(usage).toHaveTextContent(/8\s*秒/);
    for (const stamp of [started, ended]) {
      const time = usage.querySelector(`time[datetime="${stamp}"]`);
      expect(time).toBeVisible();
      expect(time).toHaveTextContent(/\d/);
    }
    expect(usage).not.toHaveTextContent(/金额|扣款|ISK/i);
  });

  it("retries a failed usage request independently and refreshes only the active history", async () => {
    const created_at = "2026-12-05T22:00:11Z";
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    api.fetchSeatActivity.mockResolvedValue([{ id: "audit-2", action: "seat_key.created", created_at }]);
    api.fetchSeatUsage.mockRejectedValueOnce(new Error("404"));
    await render();
    const usage = await selectLogTab("消费日志");
    const error = element.querySelector('[role="alert"]')!;
    expect(error).toHaveTextContent("加载失败");
    expect(usage).not.toHaveTextContent("暂无记录");
    const retry = Array.from(error.querySelectorAll("button")).find(button => button.textContent?.includes("重试"))!;
    await act(async () => retry.click());
    expect(usage).toHaveTextContent("暂无记录");
    expect(element).not.toHaveTextContent("加载失败");
    expect(api.fetchSeatUsage).toHaveBeenCalledTimes(2);
    expect(api.fetchSeatActivity).toHaveBeenCalledOnce();

    const refresh = Array.from(element.querySelectorAll("button")).find(button => button.textContent === "刷新状态")!;
    await act(async () => refresh.click());
    expect(api.fetchSeatUsage).toHaveBeenCalledTimes(3);
    const activity = await selectLogTab("接入日志");
    expect(activity.querySelector(`time[datetime="${created_at}"]`)).toBeVisible();
    expect(activity).not.toHaveTextContent("加载失败");
    const activityRequests = api.fetchSeatActivity.mock.calls.length;
    await act(async () => refresh.click());
    expect(api.fetchSeatActivity).toHaveBeenCalledTimes(activityRequests + 1);
    expect(api.fetchSeatUsage).toHaveBeenCalledTimes(3);
  });

  it("loads failures on demand and shows their time, reason and verified account", async () => {
    const created = "2026-12-05T22:00:11Z";
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    api.fetchSeatErrors.mockResolvedValue([
      { id: "one", created_at: created, operation: "保存接入配置", reason: "配置版本冲突", account_name: "值班员" },
      { id: "two", created_at: created, operation: "查询预警用时", reason: "服务令牌无效", account_name: null },
    ]);
    await render();
    expect(api.fetchSeatErrors).not.toHaveBeenCalled();
    const panel = await selectLogTab("异常日志");
    const [known, unknown] = panel.querySelectorAll("li");
    expect(known.querySelector(`time[datetime="${created}"]`)).toBeVisible();
    expect(known).toHaveTextContent("配置版本冲突");
    expect(known).toHaveTextContent("值班员");
    expect(unknown).toHaveTextContent("服务令牌无效");
    expect(unknown).toHaveTextContent("关联账号—");
    expect(api.fetchSeatUsage).not.toHaveBeenCalled();
  });

  it("offers a separate retry when error history is unavailable", async () => {
    api.fetchSeatIntegration.mockResolvedValue(standalone);
    api.fetchSeatErrors.mockRejectedValueOnce(new Error("unavailable"));
    await render();
    const panel = await selectLogTab("异常日志");
    const alert = element.querySelector('[role="alert"]')!;
    expect(alert).toHaveTextContent("加载失败");
    expect(panel).not.toHaveTextContent("暂无记录");
    await act(async () => alert.querySelector("button")!.click());
    expect(panel).toHaveTextContent("暂无记录");
    expect(api.fetchSeatErrors).toHaveBeenCalledTimes(2);
    expect(api.fetchSeatActivity).toHaveBeenCalledOnce();
  });
});
