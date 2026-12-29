import { expect, test, type Locator } from "@playwright/test";
import type { AuthUser, SeatIntegrationSettings } from "../src/features/auth/types";

const administrator: AuthUser = {
  user_id: "layout-admin",
  username: "layout-admin",
  display_name: "布局测试",
  role: "admin",
  status: "active",
  must_change_password: false,
};

const systems = [
  { id: 30003615, name: "S-KSWL", region_id: 10000045 },
  { id: 30003616, name: "R-YWID", region_id: 10000045 },
  { id: 30002953, name: "J1AU-9", region_id: 10000035 },
];
const map = { systems: [], links: [], summary: {} };
const scope = {
  enabled: true,
  version: "layout-test",
  region_ids: [10000045],
  system_ids: [30002953],
  excluded_system_ids: [30003616],
  regions: [{ id: 10000045, name: "Tenal" }, { id: 10000035, name: "Deklein" }],
  systems,
};
const seat: SeatIntegrationSettings = {
  enabled: false,
  local_issuance: true,
  token_configured: true,
  token_copy_available: true,
  revision: 3,
  editable: true,
  last_authenticated_at: null,
};

test.beforeEach(async ({ page, baseURL }) => {
  await page.route("**/*", async (route) => {
    const request = new URL(route.request().url());
    if (request.origin !== baseURL) {
      await route.abort();
      return;
    }
    switch (request.pathname) {
      case "/api/v1/auth/me":
        await route.fulfill({ json: { user: administrator } });
        return;
      case "/api/v1/bootstrap":
        await route.fulfill({ json: { bootstrap: { map } } });
        return;
      case "/api/v1/map":
        await route.fulfill({ json: { map } });
        return;
      case "/api/v1/events":
        await route.fulfill({ contentType: "text/event-stream", body: ": layout test\n\n" });
        return;
      case "/api/v1/admin/map-settings":
        await route.fulfill({ json: { settings: scope } });
        return;
      case "/api/v1/admin/seat-integration":
        await route.fulfill({ json: { settings: seat } });
        return;
      case "/api/v1/admin/seat-integration/activity":
        await route.fulfill({ json: { activity: [] } });
        return;
      default:
        await route.continue();
    }
  });
});

async function bounds(locator: Locator) {
  const box = await locator.boundingBox();
  if (!box) throw new Error("The expected control has no rendered bounds");
  return box;
}

test("keeps the monitoring scope controls aligned and the save button in view", async ({ page, viewport }) => {
  if (!viewport) throw new Error("An explicit viewport is required for layout checks");
  await page.goto("/");
  await page.getByRole("button", { name: "监控范围", exact: true }).click();

  const dialog = page.getByRole("dialog", { name: "星图监控范围" });
  const save = dialog.getByRole("button", { name: "保存并应用" });
  await expect(dialog.getByRole("status")).toContainText("当前星图覆盖 2 个星系");
  await expect(save).toBeInViewport({ ratio: 1 });

  const dialogBox = await bounds(dialog);
  expect(dialogBox.x).toBeGreaterThanOrEqual(0);
  expect(dialogBox.y).toBeGreaterThanOrEqual(0);
  expect(dialogBox.x + dialogBox.width).toBeLessThanOrEqual(viewport.width);
  expect(dialogBox.y + dialogBox.height).toBeLessThanOrEqual(viewport.height);

  const fields = await Promise.all(["监控星域", "额外包含星系", "排除星系"].map(async (name) => ({
    label: await bounds(dialog.getByText(name, { exact: true })),
    control: await bounds(dialog.getByRole("button", { name, exact: true })),
  })));
  if (viewport.width > 480) {
    for (const { label, control } of fields) {
      expect(control.x).toBeGreaterThan(label.x + label.width);
      expect(Math.abs(control.x - fields[0].control.x)).toBeLessThan(1);
    }
  } else {
    for (const { label, control } of fields) {
      expect(control.y).toBeGreaterThanOrEqual(label.y + label.height);
      expect(Math.abs(control.x - label.x)).toBeLessThan(1);
    }
    expect((await bounds(save)).height).toBeGreaterThanOrEqual(44);
  }

  if (viewport.height <= 420) {
    const saveTop = (await bounds(save)).y;
    const scrollTop = await dialog.locator(".map-scope-fields").evaluate((body) => {
      body.scrollTop = body.scrollHeight;
      return body.scrollTop;
    });
    expect(scrollTop).toBeGreaterThan(0);
    expect((await bounds(save)).y).toBeCloseTo(saveTop, 0);
    await expect(save).toBeInViewport({ ratio: 1 });
  }
});

test("reads only the monitoring scope summary until a system picker opens", async ({ page }) => {
  const requests: string[] = [];
  await page.route("**/api/v1/admin/map-settings*", async (route) => {
    const params = new URL(route.request().url()).searchParams;
    const view = params.get("view") ?? "full";
    requests.push(view);
    if (view === "summary") {
      await route.fulfill({ json: { settings: { ...scope, catalogue_revision: "sde1", eligible_system_count: 6400,
        regions: [{ ...scope.regions[0], system_count: 100 }], systems: systems.slice(1) } } });
    } else if (view === "systems" && params.get("revision") === "sde1") {
      const q = params.get("q");
      await route.fulfill({ json: { systems: q === "outer" ? [{ id: 4, name: "OUTER", region_id: 20 }] : systems,
        next_offset: null } });
    } else await route.abort();
  });
  await page.goto("/");
  await page.getByRole("button", { name: "监控范围", exact: true }).click();
  await expect(page.getByText("当前星图覆盖", { exact: false })).toContainText("100 个星系");
  expect(requests).toEqual(["summary"]);
  await page.getByRole("button", { name: "额外包含星系" }).click();
  await expect(page.getByRole("checkbox", { name: "J1AU-9" })).toBeChecked();
  await page.getByRole("searchbox", { name: "搜索额外包含星系" }).fill("outer");
  await page.getByRole("checkbox", { name: "OUTER" }).check();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: "额外包含星系" })).toContainText("J1AU-9、OUTER");
  await expect(page.getByText("当前星图覆盖", { exact: false })).toContainText("101 个星系");
  expect(requests).toEqual(["summary", "systems", "systems"]);
});

test("shows the SeAT mode controls inline and fits them inside the connection settings", async ({ page }) => {
  await page.goto("/admin/seat-integration");

  const settings = page.getByRole("region", { name: "接入配置" });
  const toggle = settings.getByRole("switch", { name: "启用 SeAT" });
  const save = settings.getByRole("button", { name: "保存模式" });
  await expect(toggle).toBeEnabled();
  await expect(save).toBeDisabled();
  expect(await toggle.evaluate((control) => control.closest("details") === null)).toBe(true);

  await toggle.click();
  await expect(save).toBeEnabled();
  await expect(page.getByRole("heading", { name: "独立版" })).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  const settingsBox = await bounds(settings);
  const saveBox = await bounds(save);
  expect(saveBox.x).toBeGreaterThanOrEqual(settingsBox.x);
  expect(saveBox.x + saveBox.width).toBeLessThanOrEqual(settingsBox.x + settingsBox.width);
  await save.scrollIntoViewIfNeeded();
  await expect(save).toBeInViewport({ ratio: 1 });
});
