import { expect, test } from "@playwright/test";
import crypto from "node:crypto";
import { registerVerifyAndLogin, uniqueEmail } from "./helpers";

function decodeBase32(input: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const cleaned = input.toUpperCase().replace(/=+$/g, "").replace(/\s+/g, "");
  let bits = "";
  for (const character of cleaned) {
    const index = alphabet.indexOf(character);
    if (index === -1) throw new Error(`Invalid base32 character: ${character}`);
    bits += index.toString(2).padStart(5, "0");
  }
  const bytes: number[] = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) {
    bytes.push(parseInt(bits.slice(i, i + 8), 2));
  }
  return Buffer.from(bytes);
}

function totpCode(secret: string, stepOffset = 0): string {
  const key = decodeBase32(secret);
  const counter = BigInt(Math.floor(Date.now() / 1000 / 30) + stepOffset);
  const message = Buffer.alloc(8);
  message.writeBigUInt64BE(counter);
  const hmac = crypto.createHmac("sha1", key).update(message).digest();
  const offset = hmac[hmac.length - 1] & 0x0f;
  const value =
    ((hmac[offset] & 0x7f) << 24) |
    ((hmac[offset + 1] & 0xff) << 16) |
    ((hmac[offset + 2] & 0xff) << 8) |
    (hmac[offset + 3] & 0xff);
  return String(value % 1_000_000).padStart(6, "0");
}

async function signInWithPassword(
  page: import("@playwright/test").Page,
  email: string,
  password = "password123",
) {
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page
    .locator("form")
    .getByRole("button", { name: "Sign in", exact: true })
    .click();
}

test("enable two-factor authentication, sign in with code and recovery code, disable", async ({
  page,
}) => {
  const email = uniqueEmail("e2e-2fa");
  await registerVerifyAndLogin(page, email);

  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "Account settings" })).toBeVisible();
  await page.getByRole("button", { name: "Set up two-factor authentication" }).click();
  await expect(
    page.getByAltText("QR code for authenticator app"),
  ).toBeVisible();
  const secret = (await page.locator(".totp-secret").textContent())?.trim() || "";
  expect(secret.length).toBeGreaterThanOrEqual(16);

  await page.getByLabel("Authentication code").fill(totpCode(secret));
  await page
    .getByRole("button", { name: "Enable two-factor authentication" })
    .click();
  await expect(page.getByText("Two-factor authentication enabled.")).toBeVisible();

  const recoveryCodes = await page.locator(".recovery-code-grid code").allTextContents();
  expect(recoveryCodes).toHaveLength(10);
  expect(new Set(recoveryCodes).size).toBe(10);
  await page.getByRole("button", { name: "I have saved these codes" }).click();
  await expect(page.getByText("Status: Off")).toHaveCount(0);
  await expect(page.getByText("Status: On")).toBeVisible();

  await page.getByRole("button", { name: "Log out" }).click();
  await signInWithPassword(page, email);
  await expect(
    page.getByRole("heading", { name: "Two-factor authentication" }),
  ).toBeVisible();
  await page.getByLabel("Authentication code").fill("000000");
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByText("Invalid authentication code")).toBeVisible();
  await page.getByLabel("Authentication code").fill(totpCode(secret, 1));
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("heading", { name: "Account settings" })).toBeVisible();
  await page.getByRole("link", { name: "Dashboard" }).click();
  await expect(page.getByRole("heading", { name: "Track a new page" })).toBeVisible();

  await page.getByRole("button", { name: "Log out" }).click();
  await signInWithPassword(page, email);
  await expect(
    page.getByRole("heading", { name: "Two-factor authentication" }),
  ).toBeVisible();
  await page.getByLabel("Authentication code").fill(recoveryCodes[0]);
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("heading", { name: "Track a new page" })).toBeVisible();

  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByLabel("Password", { exact: true }).fill("password123");
  await page.getByLabel("Recovery or authenticator code").fill(recoveryCodes[1]);
  await page
    .getByRole("button", { name: "Disable two-factor authentication" })
    .click();
  await expect(page.getByText("Two-factor authentication disabled.")).toBeVisible();
  await expect(page.getByText("Status: Off")).toBeVisible();

  await page.getByRole("button", { name: "Log out" }).click();
  await signInWithPassword(page, email);
  await expect(page.getByRole("heading", { name: "Account settings" })).toBeVisible();
  await page.getByRole("link", { name: "Dashboard" }).click();
  await expect(page.getByRole("heading", { name: "Track a new page" })).toBeVisible();
});
