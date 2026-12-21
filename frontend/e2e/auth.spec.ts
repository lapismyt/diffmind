import { expect, test } from "@playwright/test";
import {
  registerVerifyAndLogin,
  uniqueEmail,
  waitForEmailLink,
} from "./helpers";

test("register, verify email, refresh session and log out", async ({ page }) => {
  const email = uniqueEmail("e2e-auth");
  await registerVerifyAndLogin(page, email);

  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Track a new page" }),
  ).toBeVisible();
  await expect(page.getByText(email)).toBeVisible();

  await page.getByRole("button", { name: "Log out" }).click();
  await expect(
    page.locator("form").getByRole("button", { name: "Sign in", exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(
    page.locator("form").getByRole("button", { name: "Sign in", exact: true }),
  ).toBeVisible();
});

test("forgot password and reset password flow", async ({ page }) => {
  const email = uniqueEmail("e2e-reset");
  await registerVerifyAndLogin(page, email);
  await page.getByRole("button", { name: "Log out" }).click();

  await page.goto("/forgot-password");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Send reset link" }).click();
  await expect(page.getByText("If an account exists")).toBeVisible();

  const token = await waitForEmailLink(email, "reset-password");
  await page.goto(`/reset-password?token=${token}`);
  await page.getByLabel("New password").fill("newpassword123");
  await page.getByLabel("Confirm password").fill("newpassword123");
  await page.getByRole("button", { name: "Reset password" }).click();
  await expect(page.getByText("Your password has been reset")).toBeVisible();

  await page.getByRole("link", { name: "Back to sign in" }).click();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("password123");
  await page.locator("form").getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByText("Invalid email or password")).toBeVisible();

  await page.getByLabel("Password").fill("newpassword123");
  await page.locator("form").getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Track a new page" }),
  ).toBeVisible();
});
