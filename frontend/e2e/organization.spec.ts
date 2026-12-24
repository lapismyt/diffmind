import { expect, test } from "@playwright/test";
import { registerVerifyAndLogin, uniqueEmail } from "./helpers";

test("organize pages with folders, display names and bulk actions", async ({
  page,
}) => {
  const stamp = Date.now();
  const firstUrl = `https://example.com/e2e-org-one-${stamp}`;
  const secondUrl = `https://example.com/e2e-org-two-${stamp}`;
  await registerVerifyAndLogin(page, uniqueEmail("e2e-org"));

  await page.getByRole("button", { name: "Manage folders" }).click();
  const manager = page.locator(".tag-manager");
  await manager.getByLabel("Name").fill("Research");
  await manager.getByRole("button", { name: "Add folder" }).click();
  await expect(
    page.locator(".tag-manage-item .folder-chip", { hasText: "Research" }),
  ).toBeVisible();

  await page.getByLabel("Display name (optional)").fill("Research page");
  await page.getByLabel("Page URL").fill(firstUrl);
  await page.getByLabel("Folder (optional)").selectOption({ label: "Research" });
  await page.getByRole("button", { name: "Add page" }).click();

  const firstCard = page.locator(".page-card", { hasText: firstUrl });
  await expect(firstCard.locator(".page-title")).toHaveText("Research page");
  await expect(
    firstCard.locator(".folder-chip", { hasText: "Research" }),
  ).toBeVisible();

  await page.getByLabel("Display name (optional)").fill("Second page");
  await page.getByLabel("Page URL").fill(secondUrl);
  await page.getByRole("button", { name: "Add page" }).click();
  const secondCard = page.locator(".page-card", { hasText: secondUrl });
  await expect(secondCard.locator(".page-title")).toHaveText("Second page");

  const folderFilter = page.getByRole("combobox", {
    name: "Folder",
    exact: true,
  });
  await folderFilter.selectOption({ label: "Research" });
  await expect(firstCard).toBeVisible();
  await expect(secondCard).toHaveCount(0);
  await expect(page).toHaveURL(/folder=\d+/);
  await folderFilter.selectOption({ label: "Unfiled" });
  await expect(secondCard).toBeVisible();
  await expect(firstCard).toHaveCount(0);
  await folderFilter.selectOption({ label: "All folders" });
  await expect(firstCard).toBeVisible();

  await secondCard.getByLabel("Select Second page").check();
  await expect(
    page.getByRole("region", { name: "Bulk actions" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Pause selected" }).click();
  await expect(secondCard.locator(".badge.paused")).toBeVisible();

  await secondCard.getByLabel("Select Second page").check();
  await page.getByRole("button", { name: "Mute selected", exact: true }).click();
  await expect(
    secondCard.locator(".badge.paused", { hasText: "muted" }),
  ).toBeVisible();

  await secondCard.getByLabel("Select Second page").check();
  await page
    .getByLabel("Move selected pages to folder")
    .selectOption({ label: "Research" });
  await expect(
    secondCard.locator(".folder-chip", { hasText: "Research" }),
  ).toBeVisible();

  await firstCard.getByRole("button", { name: "Rename" }).click();
  const renameDialog = page.getByRole("dialog");
  await renameDialog.getByLabel("Display name").fill("Renamed research");
  await renameDialog.getByRole("button", { name: "Save name" }).click();
  await expect(firstCard.locator(".page-title")).toHaveText("Renamed research");

  const folderItem = page.locator(".tag-manage-item", { hasText: "Research" });
  await expect(folderItem).toContainText("2 pages");
  await folderItem.getByRole("button", { name: "Delete folder" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Delete folder" })
    .click();
  await expect(page.locator(".tag-manage-item .folder-chip")).toHaveCount(0);

  await firstCard.locator(".page-title").click();
  await expect(
    page.getByRole("heading", { name: "Page details" }),
  ).toBeVisible();
  await page.getByLabel("Display name").fill("Detail renamed");
  await page.getByRole("button", { name: "Save page details" }).click();
  await expect(page.getByText("Page details updated.")).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Detail renamed" }),
  ).toBeVisible();
});
