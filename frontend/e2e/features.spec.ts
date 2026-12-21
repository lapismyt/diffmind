import { expect, test } from "@playwright/test";
import { registerVerifyAndLogin, uniqueEmail } from "./helpers";

test("unconfigured Telegram and AI controls are hidden", async ({ page }) => {
  const email = uniqueEmail("e2e-features");
  await registerVerifyAndLogin(page, email);

  await expect(
    page.getByRole("heading", { name: "Telegram notifications" }),
  ).toHaveCount(0);

  const url = `https://example.com/ai-hidden-${Date.now()}`;
  await page.getByLabel("Page URL").fill(url);
  await page.getByRole("button", { name: "Add page" }).click();
  await page
    .locator(".page-card", { hasText: url })
    .locator(".page-title")
    .click();
  await expect(
    page.getByRole("heading", { name: "Comparison settings" }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "AI summary" })).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "Ask AI about this page" }),
  ).toHaveCount(0);
});

test("forgot password link is hidden when password reset is disabled", async ({
  page,
}) => {
  await page.route("**/api/v1/features", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        telegram_enabled: false,
        ai_enabled: false,
        password_reset_enabled: false,
        semantic_search_enabled: false,
      }),
    }),
  );
  await page.goto("/");
  await expect(
    page.locator("form").getByRole("button", { name: "Sign in", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Forgot password?" }),
  ).toHaveCount(0);
});

test("Ask AI mentions semantic retrieval when embeddings are configured", async ({
  page,
}) => {
  await page.route("**/api/v1/features", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        telegram_enabled: false,
        ai_enabled: true,
        password_reset_enabled: false,
        semantic_search_enabled: true,
      }),
    }),
  );
  await registerVerifyAndLogin(page, uniqueEmail("e2e-semantic"));
  const url = `https://example.com/semantic-${Date.now()}`;
  await page.getByLabel("Page URL").fill(url);
  await page.getByRole("button", { name: "Add page" }).click();
  await page
    .locator(".page-card", { hasText: url })
    .locator(".page-title")
    .click();
  await expect(
    page.getByRole("heading", { name: "Ask AI about this page" }),
  ).toBeVisible();
  await expect(
    page.getByText(
      "The assistant finds the most relevant moments in this page's history.",
    ),
  ).toBeVisible();
});
