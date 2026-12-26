---
description: Run Playwright E2E tests against an isolated Compose stack with Mailpit
---

Run the DiffMind Playwright E2E suite using the isolated workflow in
`.opencode/scripts/e2e.sh` (start an isolated Compose project with the `mail`
profile, run `npm run e2e`, tear down its containers/volumes). Do not modify the
user's `.env`. Report exact commands, test results, and failing Playwright
output/report path if any. If Docker or Chromium is unavailable, report the
blocker clearly instead of claiming success.

Optional Playwright arguments/spec filter: $ARGUMENTS
