import { ToastProvider } from "@/components/ui";
import "@testing-library/jest-dom/vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AccountDeviceKeys } from "./AccountDeviceKeys";
import { AdminUsersPage } from "./AdminUsersPage";

const apiMocks = vi.hoisted(() => ({
  createAdminDeviceKey: vi.fn(),
  createMyKey: vi.fn(),
  createUser: vi.fn(),
  deleteKey: vi.fn(),
  deleteUser: vi.fn(),
  enableKey: vi.fn(),
  fetchCurrentDeviceKey: vi.fn(),
  fetchSeatIntegration: vi.fn(),
  listAdminUsers: vi.fn(),
  listMyKeys: vi.fn(),
  resetUserPassword: vi.fn(),
  revokeKey: vi.fn(),
  setUserActive: vi.fn(),
  updateUserProfile: vi.fn(),
}));

const copy = vi.hoisted(() => vi.fn());
vi.mock("./api", () => apiMocks);
vi.mock("@/lib/clipboard", () => ({ copyToClipboard: copy }));
vi.mock("./AuthContext", () => ({
  useAuth: () => ({
    refresh: vi.fn().mockResolvedValue(undefined),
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
    copy.mockReset().mockResolvedValue(undefined);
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

  const openUserMenu = async (username = "admin") => {
    const trigger = container.querySelector<HTMLButtonElement>(`[aria-label="${username} 的操作"]`);
    expect(trigger).toBeInTheDocument();
    await act(async () => {
      trigger?.focus();
      trigger?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    });
    return document.querySelector('[role="menu"][aria-label="用户操作菜单"]');
  };

  const openUserAction = async (action: string, username = "admin") => {
    await openUserMenu(username);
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

  it("shows the SeAT nickname once and leaves external accounts read-only", async () => {
    const external = { ...user, user_id: "seat:41", username: "seat:41", role: "client", display_name: "晨星" };
    apiMocks.listAdminUsers.mockResolvedValue([
      external,
      { ...external, user_id: "seat:42", username: "seat:42", display_name: "" },
      user,
    ]);
    await render(<AdminUsersPage />);

    const table = container.querySelector("table")!;
    const [named, unnamed, local] = [...table.tBodies[0].rows];
    const noteColumn = [...table.tHead!.rows[0].cells].find((th) => th.textContent === "备注")!.cellIndex;
    expect(named.cells[0]).toHaveTextContent("晨星");
    expect(named.cells[noteColumn]).toHaveTextContent("—");
    expect(named).not.toHaveTextContent(external.user_id);
    expect(unnamed.cells[0]).toHaveTextContent("seat:42");
    expect(named.querySelector("button")).toBeNull();
    expect(unnamed.querySelector("button")).toBeNull();
    expect(local.querySelector('[aria-label="编辑用户 admin"]')).toBeInTheDocument();
  });

  it("shows masked device keys and opens editing directly from the user list", async () => {
    apiMocks.listAdminUsers.mockResolvedValue([
      { ...user, keys: [
        { key_type: "seat", status: "active", key_prefix: "seat_fixture" },
        { key_type: "local_client", status: "active", key_prefix: "eve_oldprefix", secret: "fixture-full-secret" },
        { key_type: "local_client", status: "revoked", key_prefix: "eve_revoked" },
      ] },
      { ...user, display_name: "scout", role: "member", user_id: "user-2", username: "scout" },
    ]);
    await render(<AdminUsersPage />);
    expect(container.querySelector(".collection-overview")).toContainElement(container.querySelector('[aria-label="用户管理摘要"]'));
    const table = container.querySelector("table")!;
    const headers = [...table.tHead!.rows[0].cells].map((header) => header.textContent);
    expect(headers).toEqual(["用户", "密钥", "备注", "权限", "状态", "最近更新", "操作"]);
    const rows = table.tBodies[0].rows;
    const adminButton = rows[0].querySelector<HTMLButtonElement>('[aria-label="编辑 admin"]')!;
    expect(adminButton).toHaveTextContent("admin");
    expect(rows[0].querySelector('[aria-label="编辑用户 admin"]')).toBeInTheDocument();
    expect(rows[0].querySelector('[aria-label="复制密钥 admin"]')).toBeInTheDocument();
    expect(rows[0].querySelector('[aria-label="更新密钥 admin"]')).toBeInTheDocument();
    const noteColumn = headers.indexOf("备注");
    const keyColumn = headers.indexOf("密钥");
    const roleColumn = headers.indexOf("权限");
    expect(rows[0].cells[roleColumn]).toHaveTextContent("管理员");
    expect(rows[1].cells[roleColumn]).toHaveTextContent("普通用户");
    expect(rows[0].cells[noteColumn]).toHaveTextContent("舰队管理员");
    expect(rows[1].cells[noteColumn]).toHaveTextContent("—");
    expect(rows[0].cells[keyColumn]).toHaveTextContent("eve_oldp••••+1");
    expect(rows[1].cells[keyColumn]).toHaveTextContent("—");
    expect(table).not.toHaveTextContent("eve_oldprefix");
    expect(table).not.toHaveTextContent("fixture-full-secret");
    expect(apiMocks.fetchCurrentDeviceKey).not.toHaveBeenCalled();
    const menu = await openUserMenu();
    expect(menu).toBeInTheDocument();
    expect(menu).not.toHaveTextContent("客户端密钥");
    await act(async () => menu?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    await act(async () => adminButton.click());
    expect(document.querySelector('form[aria-label="编辑用户"]')).toBeInTheDocument();
    expect(document.querySelector('[aria-label="用户详情"]')).not.toBeInTheDocument();
    expect(container).not.toHaveTextContent("允许军团");
    expect(container).not.toHaveTextContent("审计记录");
  });

  it("edits a user's profile and keeps the form open after a save error", async () => {
    const updated = { ...user, username: "fleet-admin", display_name: "更新备注" };
    apiMocks.listAdminUsers.mockResolvedValueOnce([user]).mockResolvedValue([updated]);
    apiMocks.updateUserProfile.mockRejectedValueOnce(new Error("用户名已存在")).mockResolvedValueOnce(updated);
    await render(<AdminUsersPage />);
    await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="编辑用户 admin"]')?.click());

    const form = document.querySelector<HTMLFormElement>('form[aria-label="编辑用户"]')!;
    const username = form.elements.namedItem("username") as HTMLInputElement;
    const note = form.elements.namedItem("display_name") as HTMLInputElement;
    expect(username).toHaveValue("admin");
    expect(note).toHaveValue("舰队管理员");
    username.value = updated.username;
    note.value = updated.display_name;
    const submit = () => act(async () => { form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });

    await submit();
    expect(form.querySelector('[role="alert"]')).toHaveTextContent("用户名已存在");
    expect(note).toHaveValue(updated.display_name);
    await submit();
    expect(apiMocks.updateUserProfile).toHaveBeenLastCalledWith("user-1", {
      username: updated.username,
      display_name: updated.display_name,
    });
    expect(form).not.toBeInTheDocument();
    expect(container.querySelector("table")).toHaveTextContent(updated.display_name);
    expect(container.querySelector('[aria-label="编辑 fleet-admin"]')).toBeInTheDocument();
  });

  it("offers deletion for another user but not the current administrator", async () => {
    apiMocks.listAdminUsers.mockResolvedValue([
      user,
      { ...user, display_name: "侦察员", role: "member", user_id: "user-2", username: "scout" },
    ]);
    await render(<AdminUsersPage />);

    await openUserAction("删除用户", "scout");
    const confirmation = document.querySelector('[role="alertdialog"]')!;
    expect(confirmation).toHaveTextContent("侦察员");
    expect(apiMocks.deleteUser).not.toHaveBeenCalled();
    await clickDialogButton(confirmation, "取消");
    expect(apiMocks.deleteUser).not.toHaveBeenCalled();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(document.activeElement).toBe(document.querySelector('[aria-label="scout 的操作"]'));

    await openUserAction("删除用户", "scout");
    await clickDialogButton(document.querySelector('[role="alertdialog"]')!, "删除");
    expect(apiMocks.deleteUser).toHaveBeenCalledTimes(1);
    expect(apiMocks.deleteUser).toHaveBeenCalledWith("user-2");
    expect(document.querySelector('[role="alertdialog"]')).toBeNull();

    expect(await openUserMenu()).not.toHaveTextContent("删除用户");
  });

  it("uses a masked password form and keeps it open on a failed reset", async () => {
    apiMocks.resetUserPassword.mockRejectedValueOnce(new Error("重置暂不可用")).mockResolvedValueOnce(undefined);
    await render(<AdminUsersPage />);
    await openUserAction("重置密码");
    const initialDialog = document.querySelector('.ui-modal')!;
    await act(async () => initialDialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    expect(initialDialog).not.toBeInTheDocument();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(document.activeElement).toBe(document.querySelector('[aria-label="admin 的操作"]'));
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

  it("places user lifecycle actions in the table row menu", async () => {
    apiMocks.listAdminUsers.mockResolvedValue([
      user,
      { ...user, display_name: "侦察员", role: "member", user_id: "user-2", username: "scout" },
    ]);
    await render(<AdminUsersPage />);

    expect(await openUserMenu("scout")).toHaveTextContent("禁用用户");
    expect(document.querySelector('[aria-label="用户详情"]')).not.toBeInTheDocument();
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

    expect(await openUserMenu("scout")).not.toHaveTextContent("客户端密钥");
  });

  it("replaces a standalone key atomically and identifies SeAT-managed keys", async () => {
    const localKey = { key_id: "old-key", key_type: "local_client", status: "active", name: "监控设备", key_prefix: "eve_old" };
    const seatKey = { ...localKey, key_id: "seat-key", key_type: "seat", name: "SeAT 设备", key_prefix: "eve_seat" };
    const newKey = { ...localKey, key_id: "new-key", key_prefix: "eve_new" };
    apiMocks.listAdminUsers.mockResolvedValueOnce([{ ...user, keys: [localKey, seatKey] }])
      .mockResolvedValue([{ ...user, keys: [{ ...localKey, status: "revoked" }, seatKey, newKey] }]);
    apiMocks.fetchSeatIntegration.mockResolvedValue({ local_issuance: true });
    apiMocks.createAdminDeviceKey.mockResolvedValue({ ...newKey, secret: "fixture-new-key" });
    await render(<AdminUsersPage />);

    const copyButton = () => container.querySelector<HTMLButtonElement>('[aria-label="复制密钥 admin"]')!;
    apiMocks.fetchCurrentDeviceKey.mockResolvedValueOnce("fixture-old-key").mockResolvedValue("fixture-new-key");
    expect(apiMocks.fetchCurrentDeviceKey).not.toHaveBeenCalled();
    await act(async () => copyButton().click());
    expect(apiMocks.fetchCurrentDeviceKey).toHaveBeenCalledWith("user-1");
    expect(copy).toHaveBeenCalledWith("fixture-old-key");
    expect(apiMocks.createAdminDeviceKey).not.toHaveBeenCalled();
    await act(async () => container.querySelector<HTMLButtonElement>('[aria-label="更新密钥 admin"]')?.click());
    const keyDialog = document.querySelector('[role="dialog"]')!;
    expect(keyDialog).toHaveTextContent("在 SeAT「预警平台」更新");
    expect([...keyDialog.querySelectorAll("button")].filter((button) => button.textContent === "更新")).toHaveLength(1);
    await clickDialogButton(keyDialog, "更新");
    expect(apiMocks.createAdminDeviceKey).not.toHaveBeenCalled();
    const resetDialog = document.querySelector('[role="dialog"]')!;
    expect(resetDialog).toHaveTextContent("更新后旧密钥立即失效");
    await clickDialogButton(resetDialog, "更新密钥");
    expect(apiMocks.createAdminDeviceKey).toHaveBeenCalledWith("user-1", "监控设备", "old-key");
    expect(apiMocks.revokeKey).not.toHaveBeenCalled();
    expect(resetDialog.querySelector('input[type="password"]')).toHaveValue("fixture-new-key");
    await clickDialogButton(resetDialog, "复制");
    expect(copy).toHaveBeenCalledWith("fixture-new-key");
    expect(apiMocks.revokeKey).not.toHaveBeenCalled();
    expect(resetDialog).toHaveTextContent("旧密钥已失效");
    await clickDialogButton(resetDialog, "返回");
    await act(async () => document.querySelector<HTMLButtonElement>('[role="dialog"] button[aria-label="关闭"]')?.click());
    await act(async () => copyButton().click());
    expect(copy).toHaveBeenCalledTimes(3);
    expect(copy).toHaveBeenLastCalledWith("fixture-new-key");

    await render(null);
    await render(<AdminUsersPage />);
    expect(apiMocks.fetchCurrentDeviceKey).toHaveBeenCalledTimes(2);
    await act(async () => copyButton().click());
    expect(apiMocks.fetchCurrentDeviceKey).toHaveBeenNthCalledWith(3, "user-1");
    expect(copy).toHaveBeenLastCalledWith("fixture-new-key");
    expect(container).not.toHaveTextContent("fixture-new-key");
  });

  it("shows the single active standalone key and hides the creation action", async () => {
    apiMocks.listMyKeys.mockResolvedValue({ localIssuance: true, keys: [{
      identity_verified: true,
      key_id: "key-1",
      key_prefix: "eve_example",
      key_type: "local_client",
      last_used_at: "2026-07-27T12:00:00Z",
      name: "主监控端",
      status: "active",
      user_id: "user-1",
    }] });
    await render(<AccountDeviceKeys accountName="admin" disabled={false} onBusyChange={vi.fn()} />);
    const keys = container.querySelector('section[aria-label="设备密钥"]');
    expect(keys).toHaveTextContent("主监控端");
    expect(keys).toHaveTextContent("eve_example…");
    expect(keys).toHaveTextContent("有效");
    expect(keys).not.toHaveTextContent("创建设备密钥");
    expect(keys?.querySelector("table")).toBeNull();
  });

  it("hides device keys for a Seat-only account", async () => {
    apiMocks.listMyKeys.mockResolvedValue({ localIssuance: false, keys: [{
      key_id: "seat-1", key_type: "seat", name: "SeAT 预警端", status: "active",
    }] });
    await render(<AccountDeviceKeys accountName="admin" disabled={false} onBusyChange={vi.fn()} />);
    expect(container.querySelector('section[aria-label="设备密钥"]')).toBeNull();
    expect(container).not.toHaveTextContent("创建设备密钥");
  });

  it("issues a standalone account key and shows the secret once", async () => {
    apiMocks.listMyKeys.mockResolvedValue({ keys: [], localIssuance: true });
    apiMocks.createMyKey.mockResolvedValue({
      key_id: "local-1",
      key_prefix: "eve_example",
      key_type: "local_client",
      name: "admin",
      status: "active",
      secret: "test-only-secret",
      user_id: "user-1",
    });
    const setBusy = vi.fn();
    await render(<AccountDeviceKeys accountName="admin" disabled={false} onBusyChange={setBusy} />);
    await clickDialogButton(container, "创建设备密钥");
    expect(apiMocks.createMyKey).toHaveBeenCalledExactlyOnceWith("admin");
    expect(setBusy.mock.calls).toEqual([[true], [false]]);
    expect(container.querySelector('input[type="password"]')).toHaveValue("test-only-secret");
    await clickDialogButton(container, "复制");
    expect(copy).toHaveBeenCalledExactlyOnceWith("test-only-secret");
    await clickDialogButton(container, "完成");
    expect(container.querySelector('input[type="password"]')).toBeNull();
    expect(container).not.toHaveTextContent("创建设备密钥");
    expect(container).toHaveTextContent("有效");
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
    await render(<AccountDeviceKeys accountName="admin" disabled={false} onBusyChange={vi.fn()} />);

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
