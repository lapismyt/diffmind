import { expect, test } from "@playwright/test";
import { registerVerifyAndLogin, uniqueEmail } from "./helpers";

test("create tags, assign them to pages, filter, search and rename tags", async ({
  page,
}) => {
  const email = uniqueEmail("e2e-tags");
  const stamp = Date.now();
  const alphaUrl = `https://example.com/e2e-alpha-${stamp}`;
  const betaUrl = `https://example.com/e2e-beta-${stamp}`;
  await registerVerifyAndLogin(page, email);

  await page.getByRole("button", { name: "Manage tags" }).click();
  const manager = page.locator(".tag-manager");
  await manager.getByLabel("Name").fill("News");
  await manager.getByLabel("Color").selectOption("green");
  await manager.getByRole("button", { name: "Add tag" }).click();
  await expect(
    page.locator(".tag-filter-row").getByRole("button", { name: /News/ }),
  ).toBeVisible();

  await manager.getByLabel("Name").fill("Docs");
  await manager.getByLabel("Color").selectOption("purple");
  await manager.getByRole("button", { name: "Add tag" }).click();
  await expect(
    page.locator(".tag-filter-row").getByRole("button", { name: /Docs/ }),
  ).toBeVisible();

  await page.getByLabel("Page URL").fill(alphaUrl);
  await page
    .locator(".tag-picker")
    .getByRole("checkbox", { name: /News/ })
    .check();
  await page.getByRole("button", { name: "Add page" }).click();
  const alphaCard = page.locator(".page-card", { hasText: alphaUrl });
  await expect(alphaCard).toBeVisible();
  await expect(alphaCard.locator(".tag-chip", { hasText: "News" })).toBeVisible();

  await page.getByLabel("Page URL").fill(betaUrl);
  await page.getByRole("button", { name: "Add page" }).click();
  const betaCard = page.locator(".page-card", { hasText: betaUrl });
  await expect(betaCard).toBeVisible();

  const search = page.getByLabel("Search title or URL");
  await search.fill(`beta-${stamp}`);
  await expect(betaCard).toBeVisible();
  await expect(alphaCard).toHaveCount(0);

  await search.fill("nothing-matches-this-query");
  await expect(page.getByText("No pages match your filters.")).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).first().click();

  const tagFilters = page.locator(".tag-filter-row");
  await tagFilters.getByRole("button", { name: /News/ }).click();
  await expect(alphaCard).toBeVisible();
  await expect(betaCard).toHaveCount(0);
  await expect(page).toHaveURL(/tag=\d+/);

  await tagFilters.getByRole("button", { name: "All tags" }).click();
  await expect(betaCard).toBeVisible();

  const newsItem = page.locator(".tag-manage-item", { hasText: "News" });
  await newsItem.getByRole("button", { name: "Rename" }).click();
  await manager.getByLabel("Name").fill("Updates");
  await manager.getByRole("button", { name: "Save tag" }).click();
  await expect(
    page.locator(".tag-filter-row").getByRole("button", { name: /Updates/ }),
  ).toBeVisible();
  await expect(alphaCard.locator(".tag-chip", { hasText: "Updates" })).toBeVisible();

  await alphaCard.locator(".page-title").click();
  await expect(page.getByRole("heading", { name: "Tags" })).toBeVisible();
  await page
    .locator(".tag-picker")
    .getByRole("checkbox", { name: /Docs/ })
    .check();
  await page.getByRole("button", { name: "Save tags" }).click();
  await expect(page.getByText("Tags updated.")).toBeVisible();
  await expect(page.locator(".page-head .tag-chip", { hasText: "Docs" })).toBeVisible();

  await page.getByRole("link", { name: "Dashboard" }).click();
  await page.getByRole("button", { name: "Manage tags" }).click();
  const updatesItem = page.locator(".tag-manage-item", { hasText: "Updates" });
  await updatesItem.getByRole("button", { name: "Delete tag" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Delete tag" })
    .click();
  await expect(
    page.locator(".tag-filter-row").getByRole("button", { name: /Updates/ }),
  ).toHaveCount(0);
});
