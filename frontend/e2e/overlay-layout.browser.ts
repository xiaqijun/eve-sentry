import { expect, test, type Locator } from "@playwright/test";

const user = { user_id: "owner", username: "aurora", display_name: "测试管理员",
  role: "admin", status: "active", must_change_password: false };
const key = { key_id: "key-1", name: "监控设备", user_id: user.user_id,
  key_type: "local_client", status: "active", key_prefix: "eve_demo" };
const values = { mode: "on", organization_mode: "shadow", background_refresh: true,
  history_backfill: true, background_max: 3 };
const fixtures: Record<string, unknown> = {
  "/auth/me": { user },
  "/me/keys": { keys: [key], local_issuance: true },
  "/admin/users": { users: [{ ...user, keys: [key] }] },
  "/admin/seat-integration": { settings: { local_issuance: true, editable: true, revision: 1 } },
  "/admin/esi-gateway": { gateway: { configured: true, reachable: true,
    health: { transport_mode: "relay", relay: { active: 2, connected: 12, max_tunnels: 8 } },
    probe: { attempts: 2, successes: 2, status: "ok", elapsed_ms: 146, history: [
      { checked_at: "2026-08-28T08:00:00Z", elapsed_ms: 142, status: "ok" },
      { checked_at: "2026-08-28T08:01:00Z", elapsed_ms: 146, status: "ok" },
    ] } },
    client_metrics: {}, resolver_cache: {} },
  "/admin/esi-gateway/settings": { settings: { url: "", editable: false, allowed_urls: [] } },
  "/admin/personnel-settings": { settings: { revision: "demo", available: true, writable: true,
    values, effective: values, source: "database" } },
  "/esi/status": { enabled: false, authenticated: false, config: {} },
  "/esi/login": { login: null },
};

test.beforeEach(async ({ page, baseURL }) => {
  await page.route("**/*", async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== baseURL || request.method() !== "GET") return route.abort();
    if (!url.pathname.startsWith("/api/v1/")) return route.continue();
    await route.fulfill({ json: fixtures[url.pathname.slice("/api/v1".length)] ?? {} });
  });
});

async function topOf(locator: Locator) {
  await expect(locator).toBeInViewport({ ratio: 1 });
  return locator.evaluate(element => Math.round(element.getBoundingClientRect().top));
}

test("keeps the personnel header and actions visible while scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 420 });
  await page.goto("/admin/esi-gateway");
  await expect(page.getByText("Relay 网关在线", { exact: true })).toBeVisible();
  const trigger = page.getByRole("button", { name: "人员档案配置" });
  await trigger.click();
  const drawer = page.getByRole("dialog", { name: "人员档案配置" });
  const close = drawer.getByRole("button", { name: "关闭", exact: true });
  const save = drawer.getByRole("button", { name: "保存配置" });
  await expect(save).toBeDisabled();
  const saveTop = await topOf(save);
  const closeTop = await topOf(close);
  await drawer.getByRole("switch", { name: "历史回填" }).click();
  await expect(save).toBeEnabled();
  await drawer.getByText("后台并发上限", { exact: true }).scrollIntoViewIfNeeded();
  expect(await topOf(close)).toBe(closeTop);
  expect(await topOf(save)).toBe(saveTop);
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
});

test("returns to the device that opened the second key step", async ({ page }) => {
  await page.goto("/admin/users");
  const trigger = page.getByRole("button", { name: "更新密钥 aurora" });
  await trigger.click();
  const update = page.getByRole("button", { name: "更新 监控设备" });
  await update.click();
  const back = page.getByRole("button", { name: "返回", exact: true });
  await expect(back).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(update).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
});

test("dims the parent dialog and restores focus after cancelling a revocation", async ({ page }) => {
  await page.goto("/admin/users");
  await page.getByRole("button", { name: "账号设置" }).click();
  const revoke = page.getByRole("button", { name: "吊销 监控设备" });
  await revoke.click();
  const alert = page.getByRole("alertdialog", { name: "吊销密钥" });
  await expect(alert.getByRole("button", { name: "取消" })).toBeFocused();
  const mask = page.locator(".ui-confirm-overlay");
  await expect(mask).toBeVisible();
  const z = (node: Locator) => node.evaluate(el => Number(getComputedStyle(el).zIndex));
  expect(await z(mask)).toBeGreaterThan(await z(page.locator(".ui-modal")));
  expect(await z(alert)).toBeGreaterThan(await z(mask));
  await page.keyboard.press("Escape");
  await expect(revoke).toBeFocused();
});

test("keeps relay readings in place when opening request details", async ({ page }) => {
  await page.goto("/admin/esi-gateway#gateway-traffic");
  const details = page.locator("#esi-traffic-details");
  await expect(details).toBeVisible();
  const tunnel = page.locator(".esi-tunnels");
  const probe = page.locator(".esi-probe");
  const failures = page.locator("#gateway-errors .esi-readings").first();
  await expect(tunnel.locator(".esi-tunnel-limit")).toBeVisible();
  await expect(tunnel.getByRole("meter")).toBeVisible();
  await expect(probe.locator(".esi-history-plot")).toBeVisible();
  const bounds = (node: Locator) => node.evaluate(el => {
    const { left, top } = el.getBoundingClientRect();
    return { left, top };
  });
  const first = await bounds(tunnel);
  expect((await bounds(probe)).top).toBeCloseTo(first.top);
  expect((await bounds(failures)).left).toBeCloseTo(first.left);
  expect((await bounds(failures)).top).toBeGreaterThan(first.top);
  await page.locator('[aria-controls="esi-traffic-details"]').click();
  await expect(details).not.toBeVisible();
  await expect(tunnel.locator(".esi-tunnel-limit")).toBeVisible();
});
