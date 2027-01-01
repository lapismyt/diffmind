import { expect, test } from "@playwright/test";
import { registerVerifyAndLogin, uniqueEmail } from "./helpers";

test("create, edit comparison settings, pause, resume and delete a page", async ({
  page,
}) => {
  const email = uniqueEmail("e2e-pages");
  await registerVerifyAndLogin(page, email);
  const url = `https://example.com/e2e-${Date.now()}`;

  await page.getByLabel("Page URL").fill(url);
  await page.getByLabel("CSS selector (optional)").fill("#main");
  await page
    .getByLabel(/Ignore patterns/)
    .fill("^Updated:\n\\d{4}-\\d{2}-\\d{2}");
  await page.getByRole("button", { name: "Add page" }).click();
  await expect(page.getByText("Ignore patterns: 2")).toBeVisible();

  await page.locator(".page-card", { hasText: url }).locator(".page-title").click();
  await expect(
    page.getByRole("heading", { name: "Comparison settings" }),
  ).toBeVisible();

  await page.getByLabel("CSS selector", { exact: true }).fill("#content");
  await page.getByLabel("Ignore patterns").fill("^Updated:");
  await page.getByRole("button", { name: "Save comparison settings" }).click();
  await expect(page.getByText("Selector and ignore patterns updated.")).toBeVisible();
  await expect(page.getByText("Selector: #content")).toBeVisible();

  await page.getByRole("button", { name: "Pause" }).click();
  await expect(page.getByRole("button", { name: "Resume" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Check now" })).toBeDisabled();
  await page.getByRole("button", { name: "Resume" }).click();
  await expect(page.getByRole("button", { name: "Pause" })).toBeVisible();

  await page.getByRole("link", { name: "Dashboard" }).click();
  await page.getByRole("button", { name: "Delete" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Delete page" })
    .click();
  await expect(page.getByText("No pages yet")).toBeVisible();
});
