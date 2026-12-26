import { expect, Page, test } from "@playwright/test";

const user = {
  id: 1,
  email: "ux@example.com",
  timezone: "UTC",
  tg_id: null,
  email_verified: true,
  totp_enabled: false,
};

interface MockOptions {
  authenticated: boolean;
}

async function mockApi(page: Page, { authenticated }: MockOptions) {
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/v1", "");
    const json = (body: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });

    if (path === "/auth/refresh" && request.method() === "POST") {
      return authenticated
        ? json({ access_token: "ux-test-token" })
        : json({ detail: "no session" }, 401);
    }
    if (path === "/features") {
      return json({
        telegram_enabled: false,
        ai_enabled: false,
        password_reset_enabled: false,
        semantic_search_enabled: false,
      });
    }
    if (path === "/users/me") return json(user);
    if (path === "/pages") return json([]);
    if (path === "/tags") return json([]);
    if (path === "/folders") return json([]);
    if (path === "/users/me/notifications") {
      return json({
        mode: "instant",
        digest_hour: 9,
        digest_weekday: 0,
        quiet_hours_start: null,
        quiet_hours_end: null,
        timezone: "UTC",
      });
    }
    if (path === "/auth/sessions") return json([]);
    return json({ detail: "not mocked" }, 404);
  });
}

test("password visibility toggle and auth mode switch", async ({ page }) => {
  await mockApi(page, { authenticated: false });
  await page.goto("/");

  const password = page.getByLabel("Password");
  await password.fill("password123");
  await expect(password).toHaveAttribute("type", "password");
  await page.getByRole("button", { name: "Show characters" }).click();
  await expect(password).toHaveAttribute("type", "text");
  await page.getByRole("button", { name: "Hide characters" }).click();
  await expect(password).toHaveAttribute("type", "password");

  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("button", { name: "Register" })).toBeVisible();
});

test("search shortcut, clear action, settings navigation and password toggles", async ({
  page,
}) => {
  await mockApi(page, { authenticated: true });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Track a new page" }),
  ).toBeVisible();

  const search = page.getByLabel("Search title or URL");
  await page.keyboard.press("/");
  await expect(search).toBeFocused();

  await search.fill("anything");
  const clear = page.getByRole("button", { name: "Clear search" });
  await expect(clear).toBeVisible();
  await clear.click();
  await expect(search).toHaveValue("");
  await expect(search).toBeFocused();

  await page.getByRole("link", { name: "Settings" }).click();
  await expect(
    page.getByRole("heading", { name: "Account settings" }),
  ).toBeVisible();

  const nav = page.getByRole("navigation", { name: "Settings sections" });
  await expect(nav.getByRole("link")).toHaveCount(6);
  await nav.getByRole("link", { name: "Danger zone" }).click();
  await expect(page).toHaveURL(/#danger-zone$/);
  await expect(
    page.getByRole("heading", { name: "Delete account" }),
  ).toBeVisible();

  await expect(
    page.getByRole("button", { name: "Show characters" }).first(),
  ).toBeVisible();
});
