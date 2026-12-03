import { ToastProvider } from "@/components/ui";
import "@testing-library/jest-dom/vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AccountKeysPage } from "./AccountKeysPage";
import { AdminUsersPage } from "./AdminUsersPage";

const apiMocks = vi.hoisted(() => ({
  createMyKey: vi.fn(),
  createUser: vi.fn(),
  deleteKey: vi.fn(),
  deleteUser: vi.fn(),
  enableKey: vi.fn(),
  listAdminUsers: vi.fn(),
  listMyKeys: vi.fn(),
  resetUserPassword: vi.fn(),
  revokeKey: vi.fn(),
  setUserActive: vi.fn(),
}));

vi.mock("./api", () => apiMocks);
vi.mock("./AuthContext", () => ({
  useAuth: () => ({
    refresh: vi.fn(),
    user: {
      display_name: "舰队管理员",
      role: "admin",
      status: "active",
      user_id: "user-1",
      username: "admin",
    },
  }),
}));

const user = {
  display_name: "舰队管理员",
  keys: [],
  must_change_password: false,
  role: "admin",
  status: "active",
  user_id: "user-1",
  username: "admin",
};

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true;

describe("split management pages", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    Object.values(apiMocks).forEach((mock) => mock.mockReset());
    apiMocks.listAdminUsers.mockResolvedValue([user]);
    apiMocks.listMyKeys.mockResolvedValue({ keys: [], localIssuance: false });
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  const render = async (component: React.ReactNode) => {
    await act(async () => {
      root.render(<ToastProvider>{component}</ToastProvider>);
      await Promise.resolve();
    });
  };

  const openUserAction = async (action: string) => {
    const trigger = document.querySelector('[aria-label="用户操作"]');
    expect(trigger).toBeInTheDocument();
    await act(async () => trigger?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true })));
    const item = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
      .find((element) => element.textContent?.includes(action));
    expect(item).toBeInTheDocument();
    await act(async () => item?.click());
  };

  const clickDialogButton = async (dialog: Element, label: string) => {
    const button = [...dialog.querySelectorAll("button")].find((element) => element.textContent === label);
    expect(button).toBeInTheDocument();
    await act(async () => button?.click());
  };

  it("keeps user lifecycle and service keys on the user page", async () => {
    apiMocks.listAdminUsers.mockResolvedValue([
      user,
      { ...user, display_name: "scout", role: "member", user_id: "user-2", username: "scout" },
    ]);
    await render(<AdminUsersPage />);
    expect(container).toHaveTextContent("用户列表");
    const table = container.querySelector("table")!;
    expect([...table.querySelectorAll("th")].map((th) => th.textContent)).toEqual(["用户", "备注", "状态", "最近更新"]);
    const rows = table.querySelectorAll("tbody tr");
    const adminButton = rows[0].querySelector<HTMLButtonElement>('[aria-label="查看 admin"]')!;
    expect(adminButton).toHaveTextContent("admin");
    expect(rows[0].querySelectorAll("td")[1]).toHaveTextContent("舰队管理员");
    expect(rows[1].querySelectorAll("td")[1]).toHaveTextContent("—");
    expect(table).not.toHaveTextContent("有效密钥");
    await act(async () => adminButton.click());
    const drawer = document.querySelector('[role="dialog"][aria-label="用户详情"]');
    expect(drawer).toHaveTextContent("@admin");
    expect(drawer).toHaveTextContent("管理员");
    expect(drawer).toHaveTextContent("有效 0 个");
    expect(container).not.toHaveTextContent("允许军团");
    expect(container).not.toHaveTextContent("审计记录");
  });

  it("offers deletion for another user but not the current administrator", async () => {
    apiMocks.listAdminUsers.mockResolvedValue([
      user,
      { ...user, display_name: "侦察员", role: "member", user_id: "user-2", username: "scout" },
    ]);
    await render(<AdminUsersPage />);

    const buttons = Array.from(container.querySelectorAll("button"));
    const viewScout = buttons.find((button) => button.getAttribute("aria-label") === "查看 scout");
    expect(viewScout).toBeDefined();
    await act(async () => viewScout?.click());

    await openUserAction("删除用户");
    const confirmation = document.querySelector('[role="alertdialog"]')!;
    expect(confirmation).toHaveTextContent("侦察员");
    expect(apiMocks.deleteUser).not.toHaveBeenCalled();
    await clickDialogButton(confirmation, "取消");
    expect(apiMocks.deleteUser).not.toHaveBeenCalled();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(document.activeElement).toBe(document.querySelector('[aria-label="用户操作"]'));

    await openUserAction("删除用户");
    await clickDialogButton(document.querySelector('[role="alertdialog"]')!, "删除");
    expect(apiMocks.deleteUser).toHaveBeenCalledTimes(1);
    expect(apiMocks.deleteUser).toHaveBeenCalledWith("user-2");
    expect(document.querySelector('[role="alertdialog"]')).toBeNull();

    await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="查看 admin"]')?.click());
    const trigger = document.querySelector('[aria-label="用户操作"]');
    await act(async () => trigger?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true })));
    expect(document.querySelector('[role="menu"]')).not.toHaveTextContent("删除用户");
  });

  it("uses a masked password form and keeps it open on a failed reset", async () => {
    apiMocks.resetUserPassword.mockRejectedValueOnce(new Error("重置暂不可用")).mockResolvedValueOnce(undefined);
    await render(<AdminUsersPage />);
    await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="查看 admin"]')?.click());
    await openUserAction("重置密码");
    const initialDialog = document.querySelector('.ui-modal')!;
    await act(async () => initialDialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    expect(initialDialog).not.toBeInTheDocument();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(document.activeElement).toBe(document.querySelector('[aria-label="用户操作"]'));
    await openUserAction("重置密码");

    const form = document.querySelector<HTMLFormElement>('form[aria-label="重置密码"]')!;
    const password = form.querySelector<HTMLInputElement>('input[name="password"]')!;
    expect(password).toHaveAttribute("type", "password");
    expect(password).toHaveAttribute("minlength", "12");
    const submit = () => act(async () => { form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
    await submit();
    expect(apiMocks.resetUserPassword).not.toHaveBeenCalled();
    password.value = "test-password-only";
    await submit();
    expect(form.querySelector('[role="alert"]')).toHaveTextContent("重置暂不可用");
    await submit();
    expect(apiMocks.resetUserPassword).toHaveBeenCalledTimes(2);
    expect(apiMocks.resetUserPassword).toHaveBeenLastCalledWith("user-1", "test-password-only");
    expect(form).not.toBeInTheDocument();
  });

  it("places user lifecycle actions in the drawer header menu", async () => {
    apiMocks.listAdminUsers.mockResolvedValue([
      user,
      { ...user, display_name: "侦察员", role: "member", user_id: "user-2", username: "scout" },
    ]);
    await render(<AdminUsersPage />);

    const viewScout = Array.from(container.querySelectorAll("button"))
      .find((button) => button.getAttribute("aria-label") === "查看 scout");
    await act(async () => viewScout?.click());

    const drawer = document.querySelector('[role="dialog"][aria-label="用户详情"]');
    const header = drawer?.querySelector(".management-drawer-header-content");
    const body = drawer?.querySelector(".management-drawer-body");
    expect(header?.querySelector('[aria-label="用户操作"]')).toBeInTheDocument();
    expect(body).not.toHaveTextContent("禁用用户");

    const actionButton = header?.querySelector('[aria-label="用户操作"]') as HTMLButtonElement | null;
    await act(async () => actionButton?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true })));
    expect(document.querySelector('[role="menu"][aria-label="用户操作菜单"]')).toHaveTextContent("禁用用户");
    expect(body).not.toHaveTextContent("禁用用户");
  });

  it("does not expose local client-key issuance for a member", async () => {
    const member = {
      ...user,
      display_name: "侦察员",
      role: "member" as const,
      user_id: "user-2",
      username: "scout",
    };
    apiMocks.listAdminUsers.mockResolvedValue([user, member]);
    await render(<AdminUsersPage />);

    const viewMember = Array.from(container.querySelectorAll("button"))
      .find((button) => button.getAttribute("aria-label") === "查看 scout");
    await act(async () => viewMember?.click());
    const actionButton = document.querySelector(
      '[aria-label="用户操作"]',
    ) as HTMLButtonElement | null;
    expect(actionButton).toBeInTheDocument();
    await act(async () => actionButton?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true })));
    expect(document.querySelector('[role="menu"][aria-label="用户操作菜单"]'))
      .not.toHaveTextContent("创建设备密钥");
  });

  it("keeps device credentials separate from password settings", async () => {
    apiMocks.listMyKeys.mockResolvedValue({ localIssuance: false, keys: [{
      identity_verified: true,
      key_id: "key-1",
      key_prefix: "eve_example",
      key_type: "desktop",
      last_used_at: "2026-07-27T12:00:00Z",
      name: "主监控端",
      status: "active",
      user_id: "user-1",
    }] });
    await render(<AccountKeysPage />);
    expect(container).toHaveTextContent("客户端访问凭据");
    expect(container).toHaveTextContent("设备名称");
    expect(container.querySelector("table")).not.toHaveTextContent("密钥前缀");
    expect(container.querySelector("table")).toHaveTextContent("最近使用");
    expect(container).toHaveTextContent("主监控端");
    expect(container).not.toHaveTextContent("当前密码");
  });

  it("shows Seat ownership instead of a local key creation form", async () => {
    await render(<AccountKeysPage />);
    expect(container).toHaveTextContent("客户端密钥统一由 GloryNavy_Seat 签发");
    expect(container.querySelector(".account-key-form")).toBeNull();
    expect(container).not.toHaveTextContent("创建设备密钥");
  });

  it("creates a standalone device key and lets the user dismiss its secret", async () => {
    apiMocks.listMyKeys.mockResolvedValue({ keys: [], localIssuance: true });
    apiMocks.createMyKey.mockResolvedValue({
      key_id: "local-1",
      key_prefix: "eve_example",
      key_type: "local_client",
      name: "本地监控端",
      status: "active",
      secret: "test-only-secret",
      user_id: "user-1",
    });
    await render(<AccountKeysPage />);

    const input = container.querySelector<HTMLInputElement>("#new-device-name")!;
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setValue.call(input, "本地监控端");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => input.form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
    expect(apiMocks.createMyKey).toHaveBeenCalledTimes(1);
    expect(apiMocks.createMyKey).toHaveBeenCalledWith("本地监控端");
    expect(container.querySelector("#created-device-key")).toHaveValue("test-only-secret");
    const done = [...container.querySelectorAll("button")].find((button) => button.textContent === "完成");
    await act(async () => done!.click());
    expect(container.querySelector("#created-device-key")).toBeNull();
    expect(container).toHaveTextContent("本地监控端");
    const name = container.querySelector<HTMLButtonElement>('[aria-label="查看 本地监控端"]')!;
    await act(async () => name.click());
    const detail = document.querySelector('[aria-label="密钥详情"]');
    expect(detail).toHaveTextContent("独立版客户端");
    expect(detail).toHaveTextContent("最后使用");
  });

  it("allows manually revoked keys to be enabled or deleted", async () => {
    apiMocks.listMyKeys.mockResolvedValue({ localIssuance: false, keys: [{
      identity_verified: true,
      key_id: "key-2",
      key_prefix: "eve_revoked",
      key_type: "desktop",
      last_used_at: "2026-07-27T12:00:00Z",
      name: "备用监控端",
      revoked_reason: "revoked by user",
      status: "revoked",
      user_id: "user-1",
    }] });
    await render(<AccountKeysPage />);

    expect(container.querySelector('[aria-label="重新启用 备用监控端"]')).toBeInTheDocument();
    expect(container.querySelector('[aria-label="删除 备用监控端"]')).toBeInTheDocument();
    apiMocks.deleteKey.mockRejectedValueOnce(new Error("删除暂不可用")).mockResolvedValueOnce(undefined);
    await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="删除 备用监控端"]')?.click());
    const confirmation = document.querySelector('[role="alertdialog"]')!;
    expect(confirmation).toHaveTextContent("备用监控端");
    expect(apiMocks.deleteKey).not.toHaveBeenCalled();
    await clickDialogButton(confirmation, "删除");
    expect(confirmation.querySelector('[role="alert"]')).toHaveTextContent("删除暂不可用");
    await clickDialogButton(confirmation, "删除");
    expect(apiMocks.deleteKey).toHaveBeenCalledTimes(2);
    expect(apiMocks.deleteKey).toHaveBeenLastCalledWith("key-2");
    expect(confirmation).not.toBeInTheDocument();
  });
});
