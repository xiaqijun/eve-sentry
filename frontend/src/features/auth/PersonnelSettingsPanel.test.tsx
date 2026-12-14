import { ToastProvider } from "@/components/ui";
import "@testing-library/jest-dom/vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PersonnelSettingsPanel } from "./PersonnelSettingsPanel";
import type { PersonnelSettingsSnapshot } from "./personnelSettingsApi";

const mocks = vi.hoisted(() => ({ fetch: vi.fn(), update: vi.fn() }));
vi.mock("./personnelSettingsApi", () => ({ fetchPersonnelSettings: mocks.fetch, updatePersonnelSettings: mocks.update }));
(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const initial: PersonnelSettingsSnapshot = {
  values: { mode: "off", background_refresh: true, history_backfill: true, background_max: 4 },
  effective: { mode: "off", background_refresh: false, history_backfill: false, background_max: 0 },
  revision: "environment", source: "environment", restart_required: false, available: true,
  unavailable_reason: "", writable: true,
};

describe("PersonnelSettingsPanel", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  beforeEach(() => {
    container = document.createElement("div"); document.body.appendChild(container);
    root = createRoot(container); mocks.fetch.mockReset(); mocks.update.mockReset();
    mocks.fetch.mockResolvedValue(initial);
  });
  afterEach(async () => {
    await act(async () => { root.unmount(); });
    container.remove();
  });
  const render = async () => { await act(async () => { root.render(<ToastProvider><PersonnelSettingsPanel /></ToastProvider>); }); };
  const button = (text: string) => Array.from(container.querySelectorAll("button")).find((b) => b.textContent?.includes(text))!;
  const click = async (element: HTMLElement) => { await act(async () => element.click()); };

  it("keeps active rules in details and removes both selectors and comparison statistics", async () => {
    const values = { ...initial.values, mode: "on" as const, organization_mode: "on" as const };
    mocks.fetch.mockResolvedValue({ ...initial, values, effective: values, organization_shadow: { compared: 12, different: 2 } });
    await render();
    const help = container.querySelector("details")!;
    expect(help.open).toBe(false);
    expect(container.querySelector('[aria-label="人员档案模式"]')).toBeNull();
    expect(container).not.toHaveTextContent(/档案模式|影子运行|影子验证|启用档案/);
    expect(container.querySelector('[aria-label="组织关系分类"]')).toBeNull();
    expect(container).not.toHaveTextContent(/旧规则|仅比较|已比较|启用军团/);
    expect(help).toHaveTextContent("组织关系：军团 / 联盟");
    expect(help).toHaveTextContent("来源：启动默认值");
    expect(container.querySelector(".personnel-settings-actions [role=status]")).toBeEmptyDOMElement();
    await click(help.querySelector("summary")!);
    expect(help.open).toBe(true);
    expect(mocks.update).not.toHaveBeenCalled();
  });

  it("offers only explicit activation for inactive archives and waits for save", async () => {
    await render();
    expect(container).toHaveTextContent("当前运行：关闭");
    expect(container.querySelector('[aria-label="人员档案模式"]')).toBeNull();
    expect(button("保存配置")).toBeDisabled();
    await click(button("启用档案"));
    expect(mocks.update).not.toHaveBeenCalled();
    expect(container).toHaveTextContent("当前运行：关闭");
    expect(container).toHaveTextContent("待保存：正式启用");
    expect(button("保存配置")).not.toBeDisabled();
    expect(container).toHaveTextContent("有未保存修改");
  });
  it.each(["off", "shadow", "on"] as const)("preserves %s when saving scheduling changes", async (mode) => {
    const values = { ...initial.values, mode };
    const updated = { ...values, history_backfill: false };
    mocks.fetch.mockResolvedValue({ ...initial, values, effective: values });
    mocks.update.mockResolvedValue({ ...initial, values: updated, effective: updated });
    await render();
    expect(container.querySelector('[aria-label="人员档案模式"]')).toBeNull();
    await click(container.querySelector<HTMLElement>('[aria-label="历史回填"]')!);
    await click(button("保存配置"));
    expect(mocks.update).toHaveBeenCalledWith(updated, "environment");
  });
  it("shows a mode as effective only after the server confirms hot activation", async () => {
    const values = { ...initial.values, mode: "on" as const };
    mocks.update.mockResolvedValue({ ...initial, values, effective: values, revision: "v2", source: "database" });
    await render(); await click(button("启用档案")); await click(button("保存配置"));
    expect(mocks.update).toHaveBeenCalledWith(values, "environment");
    expect(container).toHaveTextContent("当前运行：正式启用");
    expect(button("启用档案")).toBeUndefined();
    expect(document.querySelector('.toast-success[role="status"]')).toHaveTextContent("配置已保存并生效");
    expect(container.querySelector(".personnel-settings-panel")).not.toHaveTextContent("配置已保存并生效");
    expect(button("保存配置")).toBeDisabled();
  });
  it("permits retrying saved but unapplied configuration without editing", async () => {
    const saved = { ...initial, values: { ...initial.values, mode: "on" as const }, apply_required: true };
    mocks.fetch.mockResolvedValue(saved);
    mocks.update.mockResolvedValue({ ...saved, effective: saved.values, apply_required: false });
    await render();
    expect(button("重试应用")).not.toBeDisabled();
    expect(container).toHaveTextContent("当前运行：关闭");
    expect(container).toHaveTextContent("已保存：正式启用");
    expect(button("启用档案")).toBeUndefined();
    await click(button("重试应用"));
    expect(container).toHaveTextContent("当前运行：正式启用");
    expect(button("保存配置")).toBeDisabled();
  });
  it("retains a failed draft and permits discard and reload after a conflict", async () => {
    mocks.update.mockRejectedValue(new Error("配置已被其他管理员修改，请重新读取后保存"));
    await render(); await click(button("启用档案")); await click(button("保存配置"));
    expect(container).toHaveTextContent("待保存：正式启用");
    expect(document.querySelector('.toast-error[role="alert"]')).toHaveTextContent("其他管理员");
    expect(container.querySelector(".personnel-settings-panel")).not.toHaveTextContent("其他管理员");
    expect(button("重新读取配置")).toBeDisabled();
    await click(button("撤销未保存修改"));
    expect(button("启用档案")).not.toBeDisabled();
    expect(container).not.toHaveTextContent("待保存：正式启用");
    await click(button("重新读取配置"));
    expect(mocks.fetch).toHaveBeenCalledTimes(2);
  });
  it("locks controls during save and does not duplicate submissions", async () => {
    let finish!: (value: PersonnelSettingsSnapshot) => void;
    mocks.update.mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    await render(); await click(button("启用档案")); await click(button("保存配置"));
    expect(container.querySelector('[aria-label="历史回填"]')).toBeDisabled();
    await act(async () => container.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
    expect(mocks.update).toHaveBeenCalledTimes(1);
    await act(async () => finish(initial));
  });
  it("does not invent configuration when loading fails", async () => {
    mocks.fetch.mockRejectedValue(new Error("服务端尚未升级"));
    await render(); expect(container).toHaveTextContent("配置未加载");
    expect(container.querySelector("form")).toBeNull();
    mocks.fetch.mockResolvedValue(initial); await click(button("重新读取配置"));
    expect(container).toHaveTextContent("当前运行：关闭");
  });
  it("hides unavailable activation and switches background settings explicitly", async () => {
    mocks.fetch.mockResolvedValue({ ...initial, available: false, unavailable_reason: "需要 PostgreSQL 存储并启用 ESI" });
    await render();
    expect(button("启用档案")).toBeUndefined();
    expect(container).toHaveTextContent("需要 PostgreSQL 存储并启用 ESI");
    await click(container.querySelector('[aria-label="档案后台刷新"]')!);
    expect(container.querySelector('input[type=radio][value="1"]')).toBeDisabled();
    await click(button("撤销未保存修改"));
    expect(container.querySelector('input[type=radio][value="1"]')).not.toBeDisabled();
  });
  it.each(["off", "shadow"] as const)("offers only explicit activation from %s", async (organization_mode) => {
    const values = { ...initial.values, mode: "on" as const, organization_mode };
    mocks.fetch.mockResolvedValue({ ...initial, values, effective: values,
      organization_shadow: { compared: 10, different: 8, comparable: 4, pending: 6, decision_different: 2 } });
    const updated = { ...values, organization_mode: "on" as const };
    mocks.update.mockResolvedValue({ ...initial, values: updated, effective: updated });
    await render();
    expect(container.querySelector('[aria-label="组织关系分类"]')).toBeNull();
    expect(container).not.toHaveTextContent(/旧规则|仅比较|差异率|有效比较/);
    expect(container).toHaveTextContent("个人声望例外不再生效");
    expect(button("保存配置")).toBeDisabled();
    await click(button("启用军团 / 联盟"));
    expect(container).toHaveTextContent("待保存：军团 / 联盟");
    expect(container).not.toHaveTextContent("组织关系：军团 / 联盟");
    expect(mocks.update).not.toHaveBeenCalled();
    await click(button("撤销未保存修改"));
    expect(button("保存配置")).toBeDisabled();
    await click(button("启用军团 / 联盟"));
    await click(button("保存配置"));
    expect(mocks.update).toHaveBeenCalledWith(updated, "environment");
    expect(container).toHaveTextContent("组织关系：军团 / 联盟");
    expect(button("启用军团 / 联盟")).toBeUndefined();
  });
  it("offers organization activation only after archive activation", async () => {
    const values = { ...initial.values, organization_mode: "off" as const };
    mocks.fetch.mockResolvedValue({ ...initial, values, effective: values });
    await render();
    expect(button("启用军团 / 联盟")).toBeUndefined();
    await click(button("启用档案"));
    expect(button("启用军团 / 联盟")).not.toBeDisabled();
    await click(button("撤销未保存修改"));
    expect(button("启用军团 / 联盟")).toBeUndefined();
  });

  it.each(["off", "shadow", "on"] as const)("preserves organization mode %s for scheduling edits", async (organization_mode) => {
    const values = { ...initial.values, mode: "on" as const, organization_mode };
    const updated = { ...values, background_max: 2 };
    mocks.fetch.mockResolvedValue({ ...initial, values, effective: values });
    mocks.update.mockResolvedValue({ ...initial, values: updated, effective: updated });
    await render();
    await click(container.querySelector<HTMLInputElement>('input[type=radio][value="2"]')!);
    await click(button("保存配置"));
    expect(mocks.update).toHaveBeenCalledWith(updated, "environment");
  });

  it("prevents activation when the server is read-only", async () => {
    const values = { ...initial.values, mode: "on" as const, organization_mode: "shadow" as const };
    mocks.fetch.mockResolvedValue({ ...initial, values, effective: values, writable: false });
    await render();
    expect(button("启用军团 / 联盟")).toBeDisabled();
    expect(button("保存配置")).toBeDisabled();
  });

  it("waits for confirmation before displaying saved organization rules as active", async () => {
    const values = { ...initial.values, mode: "on" as const, organization_mode: "on" as const };
    mocks.fetch.mockResolvedValue({ ...initial, values, effective: { ...values, organization_mode: "shadow" }, apply_required: true });
    mocks.update.mockResolvedValue({ ...initial, values, effective: values });
    await render();
    expect(container).toHaveTextContent("军团 / 联盟尚未生效");
    expect(container).not.toHaveTextContent("组织关系：军团 / 联盟");
    await click(button("重试应用"));
    expect(mocks.update).toHaveBeenCalledWith(values, "environment");
    expect(container).toHaveTextContent("组织关系：军团 / 联盟");
    expect(container).not.toHaveTextContent("军团 / 联盟尚未生效");
  });
});
