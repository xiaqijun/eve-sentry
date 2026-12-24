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
  "/esi/status": { enabled: false, authenticated: false, config: { client_id_configured: false, redirect_uri: "" } },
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

test("keeps the traffic summary static when visiting its link", async ({ page }) => {
  await page.goto("/admin/esi-gateway#gateway-traffic");
  const traffic = page.locator("#gateway-traffic");
  await expect(traffic.locator(".esi-traffic-stat")).toHaveCount(3);
  await expect(traffic.locator("button, table, [aria-expanded]")).toHaveCount(0);
  await traffic.click();
  await expect(page.locator("#esi-traffic-details")).toHaveCount(0);
  await expect(page.locator(".esi-tunnels").getByRole("meter")).toBeVisible();
});

test("keeps the authorization panel usable before connecting", async ({ page }) => {
  await page.goto("/admin/esi-gateway");
  const auth = page.getByRole("region", { name: "ESI 授权" });
  await expect(auth.getByText("未连接")).toBeVisible();
  await expect(auth.getByRole("button", { name: "连接 EVE" })).toBeDisabled();
  await expect(auth.getByText("应用 ID")).toBeVisible();
  const info = auth.getByRole("button", { name: "授权详情" });
  await info.click();
  await expect(page.getByRole("dialog", { name: "授权详情" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(info).toBeFocused();
});

test("keeps tunnel and Jita readings compact with live counters", async ({ page }) => {
  const now = Math.floor(Date.now() / 1000);
  await page.route("**/api/v1/admin/esi-gateway/settings", route => route.fulfill({ json: { settings: {
    url: "https://relay.example.org", editable: true, token_configured: true,
    allowed_urls: ["https://relay.example.org"],
  } } }));
  await page.route("**/api/v1/esi/status", route => route.fulfill({ json: {
    enabled: true, authenticated: true, refreshable: true, character_id: 1234567890,
    expires_at: now + 1200, config: { client_id_configured: true },
  } }));
  await page.route("**/api/v1/admin/esi-gateway", route => route.fulfill({ json: {
    gateway: { configured: true, reachable: true, transport_mode: "relay", checked_at: new Date().toISOString(),
      health: { uptime_seconds: 90360, relay: {
        active: 5, max_tunnels: 8, requests: 12638, attempts: 12630, connected: 12627,
        busy: 6, busy_5m: 0, rejected: 2, rejected_5m: 0, connect_errors: 3, connect_errors_5m: 1,
        stream_errors: 4, stream_errors_5m: 0,
      } },
      rate_limits: { http_420: 0, http_429: 3, remaining_seconds: 0, cooldown_blocks: 7 },
      probe: { attempts: 1240, successes: 1239, status: "ok", elapsed_ms: 146, consecutive_failures: 0,
        last_success_at: "2026-08-28T08:11:00Z",
        history: [137, 153, 142, 167, 145, 133, 170, 149, 158, 187, 163, 146].map((elapsed_ms, i) => ({
          checked_at: `2026-08-28T08:${String(i).padStart(2, "0")}:00Z`, elapsed_ms, status: "ok",
        })) },
    },
    transport_metrics: { requests: 32154, attempts: 32152, success: 32144, final_errors: 10, sample_count: 141, p95_ms: 184 },
    client_metrics: { endpoints: { get_character: { requests: 678, p95_ms: 219 } } },
    resolver_cache: { archive: { mode: "on", profiles: 200, hot_profiles: 25,
      hot_hits: 1120, hot_misses: 130, archive_hits: 40,
      scheduling: { background_refresh: true },
      affiliation_refresh: { sampled_at: now, pending: 5, last_minute: 12, last_at: now - 6, next_due_at: now - 30 },
      activity_counts: [2, 0, 5, 73, 120], pending_names: 3, refresh_success: 425, refresh_errors: 1,
    } },
  } }));
  await page.goto("/admin/esi-gateway");
  await expect(page.getByRole("meter", { name: "隧道并发占用率" })).toHaveAttribute("aria-valuenow", "5");
  await expect(page.getByRole("img", { name: "最近 12 次 Jita 探测耗时" })).toBeVisible();
  const summary = page.locator(".esi-summary > #gateway-traffic");
  await expect(summary.locator(".esi-traffic-stat strong")).toHaveText(["184 ms", "92.8%", "32,154"]);
  await expect(summary).toBeInViewport({ ratio: 1 });
  const panels = page.locator(".esi-tunnels, .esi-probe");
  const bottom = await summary.evaluate(el => el.getBoundingClientRect().bottom);
  expect(bottom).toBeLessThanOrEqual(await panels.first().evaluate(el => el.getBoundingClientRect().top) + 1);
  if (page.viewportSize()!.width <= 450) {
    const edit = page.getByRole("button", { name: "编辑设置" });
    const check = page.getByRole("button", { name: "测试连接" });
    expect(await topOf(check)).toBe(await topOf(edit));
    expect((await check.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  const auth = page.locator("#gateway-connection");
  await expect(auth.getByText("1234567890")).toBeVisible();
  await expect(auth.getByRole("button", { name: "重新授权" })).toBeEnabled();
  const personnel = page.locator("#gateway-personnel");
  await expect(personnel.getByLabel("军团归属刷新")).toBeVisible();
  for (const section of [auth, personnel]) {
    expect(await section.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  }
  const wide = await summary.evaluate(el => el.clientWidth >= 1190) && page.viewportSize()!.height >= 800;
  if (page.viewportSize()!.width >= 1010) {
    const runtime = page.locator("#gateway-runtime");
    expect(await topOf(auth)).toBe(await topOf(wide ? runtime : personnel));
    if (wide) expect(await topOf(auth.locator("h2"))).toBe(await topOf(panels.first().locator("h2")));
    expect((await auth.boundingBox())!.width).toBeLessThan((await personnel.boundingBox())!.width);
  }
  if (page.viewportSize()!.height >= 740) {
    await expect(page.locator("#gateway-personnel")).toBeInViewport({ ratio: 0.99 });
  }
  await expect(panels.locator(".esi-hit-ring")).toHaveCount(2);
  const tops = await panels.locator(".esi-reading").evaluateAll(nodes => nodes.map(el => el.getBoundingClientRect().top));
  expect(tops[0]).toBeCloseTo(tops[1], 0);
  for (const panel of await panels.all()) {
    const size = await panel.evaluate(el => ({ height: el.clientHeight, overflow: el.scrollWidth - el.clientWidth }));
    expect(size.height).toBeLessThanOrEqual(200);
    expect(size.overflow).toBeLessThanOrEqual(1);
  }

  const counters = personnel.locator(".esi-archive-counters");
  if (!wide) {
    await expect(counters).toBeHidden();
    await expect(auth.locator(".esi-auth-purpose")).toBeHidden();
  }
  // Cover full HD with and without the browser toolbar.
  if (test.info().project.name === "desktop") {
    for (const height of [940, 1080]) {
      await page.setViewportSize({ width: 1920, height });
      await expect(auth).toBeInViewport({ ratio: 1 });
      await expect(personnel).toBeInViewport({ ratio: 1 });
      const traffic = summary.locator(".esi-traffic-stat");
      const runtime = page.locator("#gateway-runtime");
      expect(await topOf(auth)).toBe(await topOf(runtime));
      expect(await topOf(auth.locator("h2"))).toBe(await topOf(panels.first().locator("h2")));
      expect(await runtime.evaluate(el => el.getBoundingClientRect().bottom)).toBeLessThan(await topOf(personnel));
      await expect(auth.locator(".esi-auth-purpose")).toBeVisible();
      await expect(counters.locator("strong")).toHaveText(["25", "3", "425", "1"]);
      const coverage = personnel.getByLabel("军团归属刷新");
      const bars = personnel.getByRole("group", { name: "按最后出现时间统计人数" });
      const left = (element: Locator) => element.evaluate(el =>
        el.getBoundingClientRect().left + parseFloat(getComputedStyle(el).paddingLeft));
      for (const [index, section] of [counters, coverage, bars].entries()) {
        expect(Math.abs(await left(section) - await left(traffic.nth(index)))).toBeLessThan(2);
        expect(await topOf(section)).toBe(await topOf(counters));
      }
      expect(Math.abs((await auth.boundingBox())!.x - (await traffic.nth(2).boundingBox())!.x)).toBeLessThan(2);
      const rows = await bars.getByRole("button").evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().y));
      expect(new Set(rows).size).toBe(5);
    }
  }
});

test("keeps relay errors and rate limits compact with a cooldown", async ({ page }) => {
  await page.route("**/api/v1/admin/esi-gateway", route => route.fulfill({ json: {
    gateway: { configured: true, reachable: true, transport_mode: "relay",
      health: { relay: { connected: 300, busy_5m: 4, busy: 1082, rejected: 8 } },
      rate_limits: { http_420: 15, http_429: 32, remaining_seconds: 89, cooldown_blocks: 154,
        operations: { get_system: 32 }, blocked_operations: {} },
    }, client_metrics: {}, resolver_cache: {},
  } }));
  await page.goto("/admin/esi-gateway");
  const errors = page.locator("#gateway-errors");
  await expect(errors).toContainText("4 / 1082");
  await expect(errors).toContainText("89 秒");
  const sizes = await errors.locator(".esi-readings").evaluateAll(panels => panels.map(el => ({
    height: el.clientHeight, overflow: el.scrollWidth - el.clientWidth,
  })));
  expect(sizes).toHaveLength(2);
  for (const panel of sizes) {
    expect(panel.height).toBeLessThanOrEqual(155);
    expect(panel.overflow).toBeLessThanOrEqual(1);
  }
  const trigger = errors.getByRole("button", { name: "受限接口 1" });
  await trigger.click();
  await expect(page.getByRole("dialog", { name: "受限接口" })).toContainText("get_system");
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
});
