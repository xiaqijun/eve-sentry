import { expect, test } from "@playwright/test";

const character = "Kestrel Vale";
const occurredAt = "2026-12-10T07:46:00Z";
const warning = "战报来源 " + "CombatReportReference".repeat(10);
const battleDescription = "交战详情 " + "StrategicFleetCombatDesignation".repeat(8);
const evidence = "评分依据 " + "CombatActivityEvidenceReference".repeat(9);
const report = {
  data_events: 4,
  data_window_days: 90,
  engagement_count: 1,
  last_activity: occurredAt,
  peak_activity: "18:00–22:00",
  fleet_size_label: "小队 / 2–5人",
  fleet_size_windows: [{
    label: "近 90 天", sample_count: 200, average_size: 1.6, median_size: 1,
    buckets: ["1 人", "2–5 人", "6–15 人", "16–50 人", "51+ 人"].map((label, i) => {
      const count = [167, 29, 3, 0, 1][i];
      return { label, count, share: count / 200 };
    }),
  }],
  threat_level: "高",
  threat_score: 62,
  threat_reasons: [evidence],
  profiles: [{
    name: character, character_id: 1001, corporation_name: "Vesper Fleet",
    alliance_name: "Outer Reach", kill_count: 3, loss_count: 1, confidence: "中",
  }],
  recent_engagements: [{
    started_at: occurredAt, system_name: "S-KSWL", solar_system_id: 30003615,
    destroyed_count: 3, loss_count: 1, fleet_size: 5, result_detail: battleDescription,
  }],
  pilot_ships: Array.from({ length: 6 }, (_, index) => ({
    id: index + 1, name: `演示舰船 ${index + 1}`, kill_count: 3, loss_count: 1,
  })),
  common_associates: Array.from({ length: 6 }, (_, index) => ({
    id: index + 20, name: `队友 ${index + 1}`, engagement_count: 2,
  })),
  top_systems: ["S-KSWL", "R-YWID", "NCG-PW", "KW-1MV"].map((name, index) => ({
    id: index + 30003615, name, value: index + 1,
  })),
  warnings: [warning],
};

test.beforeEach(async ({ page, baseURL }) => {
  await page.route("**/*", async (route) => {
    const request = new URL(route.request().url());
    if (request.origin !== new URL(baseURL!).origin) return route.abort();
    if (request.pathname === "/api/v1/auth/me") {
      return route.fulfill({ json: {
        user: { user_id: "analysis-demo", username: "demo", role: "member", status: "active" },
        csrf_token: "layout-test",
      } });
    }
    if (request.pathname === "/api/v1/bootstrap") {
      return route.fulfill({ json: { bootstrap: { hostile_personnel: [] } } });
    }
    if (request.pathname === "/api/v1/me/combat-analysis") {
      return route.fulfill({ json: { report, partial: false } });
    }
    return route.continue();
  });

  await page.goto("/combat-analysis");
  const name = page.getByRole("textbox", { name: "Tranquility 角色名" });
  await name.fill(character);
  await name.press("Enter");
});

test("keeps three-digit sample counts on one line inside the fleet chart", async ({ page }) => {
  const count = page.getByText("167 份", { exact: true });
  await expect(count).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  expect(await count.evaluate(element => {
    const range = document.createRange();
    range.selectNodeContents(element);
    // CJK and Latin glyphs can use separate font runs on the same line.
    const rects = [...range.getClientRects()];
    const top = Math.max(...rects.map(rect => rect.top));
    const bottom = Math.min(...rects.map(rect => rect.bottom));
    return top < bottom && element.scrollWidth <= element.clientWidth + 1;
  })).toBe(true);
});

test("wraps long report text inside its panels when the battle and evidence are open", async ({ page }) => {
  const result = page.getByRole("region", { name: "分析报告" });
  await result.getByRole("button", { name: "评分依据" }).click();
  for (const value of [warning, battleDescription, evidence]) {
    const content = result.getByText(value, { exact: true });
    await expect(content).toBeVisible();
    await expect.poll(() => content.evaluate(element => element.scrollWidth - element.clientWidth))
      .toBeLessThanOrEqual(1);
  }
  await expect.poll(() => result.locator(".workspace-panel").evaluateAll(panels =>
    Math.max(...panels.map(panel => panel.scrollWidth - panel.clientWidth)),
  )).toBeLessThanOrEqual(1);
  await expect.poll(() => page.evaluate(() =>
    document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )).toBeLessThanOrEqual(1);
});

test("keeps all three desktop statistics cards framed and scrolls each list independently", async ({ page, viewport }) => {
  test.skip(!viewport || viewport.width <= 1000 || viewport.height < 700, "Desktop workspace layout");
  await page.setViewportSize({ width: 1280, height: 720 });
  const result = page.getByRole("region", { name: "分析报告" });
  const statistics = result.locator(".combat-relationships");
  const timeline = result.getByRole("region", { name: "近期交战" });
  await expect(statistics).toBeVisible();
  const layout = await statistics.evaluate(element => ({
    width: element.getBoundingClientRect().right - innerWidth,
    bottom: element.getBoundingClientRect().bottom - innerHeight,
    columnOverflow: element.scrollHeight - element.clientHeight,
    pageHeight: document.documentElement.scrollHeight - innerHeight,
    cards: [...element.children].map(card => {
      const rect = card.getBoundingClientRect();
      const bounds = element.getBoundingClientRect();
      return { top: rect.top - bounds.top, bottom: rect.bottom - bounds.bottom, height: rect.height };
    }),
  }));
  expect(layout.width).toBeLessThanOrEqual(1);
  expect(layout.bottom).toBeLessThanOrEqual(1);
  expect(layout.pageHeight).toBeLessThanOrEqual(1);
  expect(layout.columnOverflow).toBeLessThanOrEqual(1);
  expect(layout.cards).toHaveLength(3);
  for (const card of layout.cards) {
    expect(card.top).toBeGreaterThanOrEqual(-1);
    expect(card.bottom).toBeLessThanOrEqual(1);
    expect(card.height).toBeGreaterThan(0);
  }

  const top = await timeline.evaluate(element => element.getBoundingClientRect().top);
  const bodies = statistics.locator(".combat-panel-scroll");
  await expect(bodies).toHaveCount(3);
  for (const [index, title, content] of [
    [0, "常用舰船", "演示舰船 6"],
    [1, "常见队友", "队友 6"],
    [2, "作战星系", "KW-1MV"],
  ] as const) {
    const heading = statistics.getByRole("heading", { name: title, exact: true });
    const headingTop = await heading.evaluate(element => element.getBoundingClientRect().top);
    const body = bodies.nth(index);
    const before = await bodies.evaluateAll(elements => elements.map(element => element.scrollTop));
    await body.focus();
    await page.keyboard.press("End");
    await expect(body.getByText(content, { exact: true })).toBeInViewport({ ratio: 1 });
    const after = await bodies.evaluateAll(elements => elements.map(element => element.scrollTop));
    expect(after[index]).toBeGreaterThan(before[index]);
    after[index] = before[index];
    expect(after).toEqual(before);
    expect(await heading.evaluate(element => element.getBoundingClientRect().top)).toBe(headingTop);
  }
  expect(await statistics.evaluate(element => element.scrollTop)).toBe(0);
  expect(await timeline.evaluate(element => element.getBoundingClientRect().top)).toBe(top);
});
