import { ToastProvider } from "@/components/ui";
import "@testing-library/jest-dom/vitest";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ManagementShell } from "./ManagementShell";

const useAuthMock = vi.fn();
const changePasswordMock = vi.hoisted(() => vi.fn());
const listMyKeysMock = vi.hoisted(() => vi.fn());

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean })
  .IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => useAuthMock(),
}));
vi.mock("../auth/api", () => ({
  changePassword: changePasswordMock,
  listMyKeys: listMyKeysMock,
}));

describe("ManagementShell", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    useAuthMock.mockReset();
    changePasswordMock.mockReset();
    listMyKeysMock.mockReset().mockResolvedValue({ keys: [], localIssuance: false });
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  it("renders the shared management navigation for an administrator", async () => {
    useAuthMock.mockReturnValue({
      authEnabled: true,
      logout: vi.fn(),
      refresh: vi.fn(),
      user: { display_name: "管理员", role: "admin", status: "active", username: "admin" },
    });

    await act(async () => {
      root.render(
        <ToastProvider><MemoryRouter initialEntries={["/dashboard"]}>
          <Routes>
            <Route element={<ManagementShell />} path="/">
              <Route element={<div>工作台内容</div>} path="dashboard" />
            </Route>
          </Routes>
        </MemoryRouter></ToastProvider>,
      );
    });

    expect(container).toHaveTextContent("EVE Sentry");
    expect(container).toHaveTextContent("工作台");
    expect(container).toHaveTextContent("星图态势");
    expect(container).not.toHaveTextContent("来袭分析");
    expect(container).not.toHaveTextContent("来袭历史");
    expect(container.querySelector('a[href="/account/keys"]')).not.toBeInTheDocument();
    expect(container).not.toHaveTextContent("账号安全");
    expect(container).toHaveTextContent("用户管理");
    expect(container).toHaveTextContent("客户端管理");
    expect(container).not.toHaveTextContent("审计日志");
    expect(container).toHaveTextContent("工作台内容");
    expect(container.querySelector('a[href="/dashboard"]')).toHaveAttribute("aria-current", "page");
    expect(container.querySelector('a[href="/admin/clients"]')).toBeInTheDocument();
    expect(container.querySelector('[aria-label="设置"] a[href="/admin/bot-integrations"]')).toHaveAccessibleName("BOT 接入");
    expect(container.querySelector('a[href="/account/security"]')).not.toBeInTheDocument();

    const accountButton = container.querySelector('[aria-label="账号设置"]') as HTMLButtonElement;
    await act(async () => accountButton.click());
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog).toHaveAccessibleName("账号设置");
    expect(dialog).toHaveTextContent("修改登录密码");
    expect(dialog).toHaveTextContent("退出登录");
  });

  it("requires matching new passwords before submitting an account password change", async () => {
    useAuthMock.mockReturnValue({
      authEnabled: true,
      logout: vi.fn(),
      refresh: vi.fn().mockResolvedValue(undefined),
      user: { role: "admin", status: "active", username: "admin" },
    });
    changePasswordMock.mockResolvedValue(undefined);

    await act(async () => {
      root.render(<ToastProvider><MemoryRouter><Routes>
        <Route element={<ManagementShell />} path="/" />
      </Routes></MemoryRouter></ToastProvider>);
    });

    const accountButton = container.querySelector<HTMLButtonElement>('[aria-label="账号设置"]')!;
    await act(async () => accountButton.click());
    const dialog = document.querySelector('[role="dialog"]')!;
    const input = (label: string) => {
      const fieldLabel = [...dialog.querySelectorAll("label")].find((item) => item.textContent === label)!;
      return document.getElementById(fieldLabel.htmlFor) as HTMLInputElement;
    };
    const setNativeValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    const fill = async (field: HTMLInputElement, value: string) => {
      await act(async () => {
        setNativeValue.call(field, value);
        field.dispatchEvent(new Event("input", { bubbles: true }));
      });
    };
    const submit = dialog.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    const newPassword = input("新密码");

    await fill(input("当前密码"), "fixture-current");
    expect(newPassword).toHaveAccessibleDescription("至少 10 个字符");
    await fill(newPassword, "shortpass");
    const confirmation = input("确认新密码");
    await fill(confirmation, "shortpass");
    expect(newPassword).toBeInvalid();
    expect(submit).toBeDisabled();

    await fill(newPassword, "new-pass10");
    await fill(confirmation, "fixture-wrong");
    expect(confirmation).toHaveAccessibleDescription("两次输入的新密码不一致");
    expect(submit).toBeDisabled();
    await act(async () => submit.click());
    expect(changePasswordMock).not.toHaveBeenCalled();

    await fill(confirmation, "new-pass10");
    expect(submit).toBeEnabled();
    await act(async () => submit.click());
    expect(changePasswordMock).toHaveBeenCalledExactlyOnceWith("fixture-current", "new-pass10");
    expect(confirmation).toHaveValue("");
  });

  it("hides account administration in public mode", async () => {
    useAuthMock.mockReturnValue({ authEnabled: false, logout: vi.fn(), refresh: vi.fn(), user: null });

    await act(async () => {
      root.render(
        <ToastProvider><MemoryRouter>
          <Routes>
            <Route element={<ManagementShell />} path="/">
              <Route index element={<div>工作台内容</div>} />
            </Route>
          </Routes>
        </MemoryRouter></ToastProvider>,
      );
    });

    expect(container).toHaveTextContent("公开模式");
    expect(container.querySelector('a[href="/admin/bot-integrations"]')).not.toBeInTheDocument();
    expect(container).toHaveTextContent("工作台内容");
    expect(container).not.toHaveTextContent("设备密钥");
    expect(container).not.toHaveTextContent("账号安全");
    expect(container).not.toHaveTextContent("用户管理");
    expect(container).not.toHaveTextContent("客户端管理");
    expect(container).not.toHaveTextContent("审计日志");
    expect(container.querySelector('[aria-label="账号设置"]')).not.toBeInTheDocument();
  });

  it("shows the standalone device key action in the member account settings", async () => {
    listMyKeysMock.mockResolvedValue({ keys: [], localIssuance: true });
    useAuthMock.mockReturnValue({
      authEnabled: true,
      logout: vi.fn(),
      refresh: vi.fn(),
      user: { display_name: "值班员", role: "member", status: "active", username: "watcher" },
    });

    await act(async () => {
      root.render(
        <ToastProvider><MemoryRouter>
          <Routes>
            <Route element={<ManagementShell />} path="/">
              <Route index element={<div>工作台内容</div>} />
            </Route>
          </Routes>
        </MemoryRouter></ToastProvider>,
      );
    });

    expect(container.querySelector('a[href="/account/keys"]')).not.toBeInTheDocument();
    expect(container.querySelector('a[href="/admin/bot-integrations"]')).not.toBeInTheDocument();
    expect(container).not.toHaveTextContent("账号安全");
    expect(container).not.toHaveTextContent("用户管理");
    expect(container).not.toHaveTextContent("客户端管理");

    const accountButton = container.querySelector('[aria-label="账号设置"]') as HTMLButtonElement;
    await act(async () => accountButton.click());
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog).toHaveTextContent("账号密码");
    expect(dialog).toHaveTextContent("创建设备密钥");
    expect(dialog).toHaveTextContent("退出登录");
    expect(dialog).not.toHaveTextContent("修改登录密码");
  });
});
