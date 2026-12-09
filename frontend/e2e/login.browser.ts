import { expect, test } from "@playwright/test";

test("keeps login usable with a single password focus outline", async ({ page }) => {
  await page.route("**/api/v1/auth/me", (route) => route.fulfill({
    status: 401,
    json: { error: "authentication is required" },
  }));
  await page.goto("/login");

  const password = page.getByLabel("密码", { exact: true });
  await expect(page.getByRole("heading", { name: "EVE Sentry" })).toBeVisible();
  await expect(page.getByRole("button", { name: "登录", exact: true })).toBeInViewport({ ratio: 1 });

  await password.focus();
  await expect(password).toBeFocused();
  await expect(password).toHaveCSS("box-shadow", "none");
  await expect(password).toHaveCSS("outline-style", "none");
  await expect(password.locator("..")).toHaveCSS("outline-style", "solid");

  await page.getByRole("button", { name: "显示密码" }).click();
  await expect(password).toHaveAttribute("type", "text");
  await page.getByRole("button", { name: "隐藏密码" }).click();
  await expect(password).toHaveAttribute("type", "password");
});
