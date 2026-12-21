import { expect, test } from "@playwright/test";
import { registerVerifyAndLogin, uniqueEmail } from "./helpers";

test("configure notification mode, digest schedule and quiet hours", async ({
  page,
}) => {
  const email = uniqueEmail("e2e-notifications");
  await registerVerifyAndLogin(page, email);

  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "Account settings" })).toBeVisible();

  await page.getByLabel("Notification mode").selectOption("weekly_digest");
  await page.getByLabel("Digest time").selectOption("18");
  await page.getByLabel("Day of week").selectOption("4");
  await page.getByLabel("Use quiet hours").check();
  await page.getByLabel("Quiet hours start").fill("22:30");
  await page.getByLabel("Quiet hours end").fill("08:00");
  await page
    .getByRole("button", { name: "Save notification settings" })
    .click();
  await expect(page.getByText("Notification settings saved.")).toBeVisible();

  await page.reload();
  await expect(page.getByLabel("Notification mode")).toHaveValue("weekly_digest");
  await expect(page.getByLabel("Digest time")).toHaveValue("18");
  await expect(page.getByLabel("Day of week")).toHaveValue("4");
  await expect(page.getByLabel("Use quiet hours")).toBeChecked();
  await expect(page.getByLabel("Quiet hours start")).toHaveValue("22:30");
  await expect(page.getByLabel("Quiet hours end")).toHaveValue("08:00");

  await page.getByLabel("Use quiet hours").uncheck();
  await page
    .getByRole("button", { name: "Save notification settings" })
    .click();
  await expect(page.getByText("Notification settings saved.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Use quiet hours")).not.toBeChecked();
});

test("mute and unmute page notifications from the UI", async ({ page }) => {
  const email = uniqueEmail("e2e-page-mute");
  await registerVerifyAndLogin(page, email);
  const url = `https://example.com/e2e-mute-${Date.now()}`;

  await page.getByLabel("Page URL").fill(url);
  await page.getByRole("button", { name: "Add page" }).click();
  const card = page.locator(".page-card", { hasText: url });
  await expect(card).toBeVisible();

  await card.locator(".page-title").click();
  await expect(page.getByText("Notifications", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Mute notifications" }).click();
  await expect(page.getByText("Page notifications muted.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Unmute notifications" })).toBeVisible();

  await page.getByRole("link", { name: "Dashboard" }).click();
  const mutedCard = page.locator(".page-card", { hasText: url });
  await expect(mutedCard.locator(".badge", { hasText: "muted" })).toBeVisible();
  await mutedCard.getByRole("button", { name: "Unmute" }).click();
  await expect(mutedCard.locator(".badge", { hasText: "muted" })).toHaveCount(0);

  await mutedCard.locator(".page-title").click();
  await expect(page.getByRole("button", { name: "Mute notifications" })).toBeVisible();
});
