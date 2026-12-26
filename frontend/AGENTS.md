# Frontend (`frontend/`)

React 19 + TypeScript (strict) + Vite + TanStack Query + React Router 7.
Styling is plain CSS in `src/styles.css` using CSS custom properties; there is
no UI framework. Accessibility and robust error/loading states are part of the
product style.

## Structure

- `src/api.ts` — the only fetch wrapper; handles `Authorization`, refresh on
  401, `credentials: "include"`, timezone header, error extraction (`ApiError`).
- `src/types.ts` — API response/request TypeScript contracts.
- `src/App.tsx` — route shell, auth bootstrap/refresh, session cache clearing,
  title updates; `src/main.tsx` sets up QueryClient and router.
- `src/pages/` — `AuthPage`, `VerifyEmailPage`, `ForgotPasswordPage`,
  `ResetPasswordPage`, `DashboardPage`, `PageDetailPage`, `SettingsPage`.
- `src/components/` — reusable UI (`Dialog`, `Toast`, `PasswordInput`,
  `TagPicker`, `TagChip`, `Icons`, `BrandMark`, `ErrorBoundary`, ...).
- `src/useFeatures.ts` — feature flags fetched from `/features`, fail-closed
  until loaded.
- `e2e/` — Playwright specs and helpers; `playwright.config.ts` runs Chromium.

## Conventions and invariants

- Keep the access token only in memory via `getToken`/`setToken`/
  `refreshAccessToken`. Never persist tokens or secrets in localStorage,
  sessionStorage, cookies or URLs. Logout clears the token and React Query cache.
- Use `api<T>(path, options)` for HTTP; keep `NO_REFRESH_PATHS`, 401 retry and
  `diffmind:unauthorized` event behavior intact. If an API contract changes,
  update `types.ts` and every caller, and keep server error messages readable.
- Gate optional UI with `useFeatures()`; never assume Telegram/AI/search/reset
  availability.
- Use existing components/patterns instead of native `alert`/`confirm`/`prompt`
  (use `Dialog`), existing toast feedback, `PasswordInput`, and CSS variables in
  `styles.css`. Keep labels associated with inputs (`getByLabel` is used by E2E),
  buttons `type="button"` when not submitting, and keyboard/focus behavior
  accessible. Avoid `dangerouslySetInnerHTML`; React escaping is the default.
- Handle loading, empty, success and error states explicitly. Avoid `any`;
  strict TS and `noEmit` are enforced via `npm run build`.
- Do not add dependencies or change Vite/TS strictness without a clear reason.
- Update `e2e/` when a user-facing flow changes; use
  `frontend/e2e/helpers.ts` (`uniqueEmail`, `registerVerifyAndLogin`, `signIn`,
  `waitForEmailLink`) and role/label selectors rather than brittle CSS.

## Commands

```bash
cd frontend
npm ci                 # first time / after lockfile changes
npm run build          # tsc -b && vite build
npm audit --audit-level=high
npm run e2e            # needs full Compose stack + Mailpit, see root AGENTS.md
```

For E2E, the preferred isolated way from the repo root is:

```bash
./.opencode/scripts/e2e.sh
```

It starts an isolated Compose project with the `mail` profile and required
email/reset env flags, runs Playwright, and tears down its own containers and
volumes. Do not modify the user's `.env` to run E2E. Load the `frontend-change`
skill for the full workflow.
