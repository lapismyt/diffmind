import { expect, Page } from "@playwright/test";

export const MAILPIT_URL = process.env.MAILPIT_URL || "http://localhost:8025";

export function uniqueEmail(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`;
}

interface MailpitMessage {
  ID: string;
  To: Array<{ Address: string }>;
}

interface MailpitDetail {
  Text?: string;
  HTML?: string;
}

export async function waitForEmailLink(
  email: string,
  pathPrefix: "verify-email" | "reset-password",
  timeoutMs = 30_000,
): Promise<string> {
  const deadline = Date.now() + timeoutMs;
  const pattern = new RegExp(`${pathPrefix}\\?token=([A-Za-z0-9_%\\-]+)`);
  while (Date.now() < deadline) {
    const listingResponse = await fetch(`${MAILPIT_URL}/api/v1/messages`);
    if (listingResponse.ok) {
      const listing = (await listingResponse.json()) as {
        messages?: MailpitMessage[];
      };
      const matches = (listing.messages || []).filter((message) =>
        (message.To || []).some((recipient) => recipient.Address === email),
      );
      for (const message of matches) {
        const detailResponse = await fetch(
          `${MAILPIT_URL}/api/v1/message/${message.ID}`,
        );
        if (!detailResponse.ok) {
          continue;
        }
        const detail = (await detailResponse.json()) as MailpitDetail;
        const raw = `${detail.Text || ""}\n${detail.HTML || ""}`;
        const match = raw.match(pattern);
        if (match) {
          return decodeURIComponent(match[1]);
        }
      }
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`No ${pathPrefix} email arrived for ${email}`);
}

export async function signIn(
  page: Page,
  email: string,
  password = "password123",
): Promise<void> {
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.locator("form").getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Track a new page" })).toBeVisible();
}

export async function registerVerifyAndLogin(
  page: Page,
  email: string,
  password = "password123",
): Promise<void> {
  await page.goto("/");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Register", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Check your email" }),
  ).toBeVisible();

  const token = await waitForEmailLink(email, "verify-email");
  await page.goto(`/verify-email?token=${token}`);
  await expect(page.getByText("Your email address has been verified")).toBeVisible();
  await page.getByRole("link", { name: "Go to sign in" }).click();
  await signIn(page, email, password);
}
