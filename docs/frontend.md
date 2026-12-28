# Frontend

`frontend/` is a React 19 + TypeScript single-page application built with Vite
and TanStack Query, using React Router and hand-written CSS (no UI framework).
It is served as static files by nginx in the frontend image, behind the edge
nginx proxy in both Compose stacks.

See also: [API reference](api.md), [Configuration — frontend](configuration.md#frontend-build-time-configuration),
[Development](development.md#frontend), [Security](security.md#authentication-and-session-model).

## Build, dev server and configuration

- Scripts (`frontend/package.json`): `dev` (Vite dev server), `build`
  (`tsc -b && vite build`), `preview`, `e2e` (`playwright test`), `e2e:install`
  (`playwright install chromium`).
- Dependencies: React 19, React DOM, React Router 7, TanStack Query 5, `qrcode`
  for local TOTP QR rendering; dev: Vite 7, TypeScript 5.9, `@vitejs/plugin-react`,
  Playwright.
- API base URL: `import.meta.env.VITE_API_BASE || "/api/v1"` (build-time). The
  production edge nginx proxies `/api/v1/` to the API and strips the prefix;
  nginx passes `X-Forwarded-Prefix: /api/v1` so FastAPI docs and redirects use the
  right root path.
- `vite.config.ts` dev server listens on `0.0.0.0:5173` and proxies `/api/v1`
  to `http://localhost:8000` (rewriting the prefix away).
- Frontend Dockerfile: `node:24-alpine` builds the app; `nginx:1.29-alpine` serves
  `/usr/share/nginx/html` with SPA fallback (`try_files $uri $uri/ /index.html`),
  immutable one-year caching for `/assets/`, and no security headers of its own —
  the edge nginx adds them once (see `deploy/frontend-nginx.conf` and
  `deploy/nginx/security-headers.conf`).
- `index.html` sets the document title/meta; `App.tsx` updates `document.title`
  per route (`Dashboard`, `Page history`, `Settings`, etc.).

## Routes and access control

Routes are defined in `frontend/src/App.tsx`:

| Path | Screen | Notes |
| --- | --- | --- |
| `/` | Dashboard (or Auth screen when signed out) | Trackers, filters, bulk actions, Telegram linking |
| `/pages/:pageId` | Page detail | History, diff viewer, comparison settings, tags, AI |
| `/activity` | Activity feed | Cross-page change history and global "Ask AI" |
| `/settings` | Account settings | Time zone, notifications (Telegram/email/webhook), password, 2FA, passkeys, trusted devices, sessions, security audit log, danger zone |
| `/forgot-password` | Password reset request | Rendered without the app shell; link only shown if feature enabled |
| `/reset-password?token=...` | Choose new password | Public, token from email link |
| `/verify-email?token=...` | Email verification | Public, calls `POST /auth/verify-email` on mount |
| `*` (inside shell) | Redirect to `/` | Unknown authenticated paths |

Session bootstrap: on load `App` calls `refreshAccessToken()` once. While it is
pending a centered "Loading..." auth card with `role="status"` is shown. When it
resolves without a token, `AuthPage` is rendered for any route (the public
`/verify-email`, `/forgot-password` and `/reset-password` paths are handled
before this check). Authenticated layout (`Shell`) shows a skip link, top bar
with brand, **Dashboard** / **Activity** / **Settings** navigation, the user's
email pill and **Log out**. Components are split into focused cards and sections
(`NotificationSettingsCard`, `PasskeySettingsCard`, `SecurityAuditCards`,
`BookmarkImport`, `SelectorPreview`, `PageCreateForm`, `PagesSection`,
`TelegramCard`, `PageDetailsCard`, `ComparisonSettingsCard`, `PageTagsCard`,
`TagManager`, `FolderManager`, `DiffView`) and shared formatters live in
`format.ts`.
Bookmark import and selector preview are available from the dashboard/page
detail; passkey sign-in is offered on the auth screen and passkey management in
settings.

When the token becomes null (logout, failed refresh, 401 handling), the React
Query cache is cleared so data from a previous account never flashes after a
different user signs in.

## API client and session handling (`src/api.ts`)

- The access token is kept **in memory only** (module variable); nothing is
  written to `localStorage` or `sessionStorage`. Reloads rely on the `httpOnly`
  refresh cookie and `POST /auth/refresh`.
- `request()` always sends `Accept: application/json`, `credentials: "include"`,
  `Content-Type: application/json` when a body exists, the browser's IANA time
  zone as `X-Timezone`, and `Authorization: Bearer <accessToken>` when present.
- `api<T>()` automatically refreshes and retries once on `401` for paths other
  than `/auth/login`, `/auth/register`, `/auth/refresh`, `/auth/logout`,
  `/auth/verify-email`, `/auth/password/forgot`, `/auth/password/reset`. If the
  retry still fails with `401`, it clears the token and dispatches
  `diffmind:unauthorized`, which returns the app to the auth screen.
- Concurrent refreshes share one in-flight `refreshPromise` and are collapsed
  into a single `POST /auth/refresh`; the refresh request itself sends
  `X-Timezone`.
- Error parsing turns JSON `{detail}` (string or FastAPI validation list) into
  an `ApiError(status, message)`. `204` responses return `undefined`.
- `errorMessage(err)` returns `err.message` or `"Something went wrong"`.
- `useFeatures()` (`src/useFeatures.ts`) queries `GET /features` with a 5-minute
  `staleTime` and **fails closed** until the data arrives: all flags default to
  `false` (`telegram_enabled`, `ai_enabled`, `password_reset_enabled`,
  `semantic_search_enabled`).
- TanStack Query defaults (`src/main.tsx`): `refetchOnWindowFocus: false`,
  `retry: 1`; `QueryClientProvider` wraps the app, inside `ErrorBoundary` and
  `ToastProvider`.

## Screens

### Auth (`pages/AuthPage.tsx`)

Single card toggling between **Sign in** and **Register** (`Create account`
button switches mode; `Register` submits). Password inputs use `PasswordInput`
with show/hide toggles (`Show characters` / `Hide characters`). On login:

- `two_factor_required` response switches to a 2FA step asking for an
  authenticator/recovery code and calls `POST /auth/login/2fa`; a back action
  returns to the password form.
- `403` (email not verified) switches to a "Check your email" view showing the
  address, a **Resend verification email** button (`POST
  /auth/verify-email/resend`, always accepted) and **Back to sign in**.
- Registration of an unverified account (`email_verified: false`) goes directly
  to the same "Check your email" view.
- If `features.password_reset_enabled` is true, a **Forgot password?** link to
  `/forgot-password` is shown; otherwise it is hidden.
- Inline `role="alert"` errors and `role="status"` info messages.

### Dashboard (`pages/DashboardPage.tsx`)

Sections in order:

1. **Track a new page** composer: required Page URL, optional Display name
   (max 200), Check every select (5 minutes, 15 minutes, 1 hour, 6 hours, 24
   hours), optional CSS selector, optional Folder select, Tags picker, optional
   ignore patterns textarea (one regex per line), **Add page** button. On success
   it invalidates pages/tags/folders queries and shows a toast.
2. **Telegram notifications** card (only when `features.telegram_enabled`): when
   unlinked shows **Link Telegram** (calls `POST /users/me/telegram/link`, then
   displays the deep link and expiry); when linked shows **Unlink**
   (`DELETE /users/me/telegram/link`); **Refresh status** refetches `/users/me`.
3. **Find pages**: search input (debounced write to URL `q`), Status select
   (`active`, `paused`, `error`), Folder select (including **Unfiled**), Sort
   select (`Newest first`, `Oldest first`, `Recently checked`, `Recently
   changed`), tag filter chips with counts and OR semantics (button `aria-pressed`),
   **Clear filters** when any filter/sort is non-default. **Manage tags** and
   **Manage folders** toggles open inline CRUD panels:
   - Tags: name (max 32), color picker with the 8 built-in colors, create/edit/
     delete; shows `page_count`.
   - Folders: name (max 64), create/edit/delete; deleting leaves pages unfiled.
   - `/` focuses search when not typing in a field; `Escape` clears the search;
     a clear (`X`) button is shown with text.
4. **Your pages** list: **Select all** checkbox for visible pages, sticky bulk
   action bar when any page is selected (Pause, Resume, Mute, Unmute, move to
   folder, add/remove tag, Delete with confirmation). Each card shows display
   name/title link to detail, URL, selector and ignore-pattern count, folder
   chip and tag chips, active/paused and muted badges, last checked/last change
   (relative with full timestamp tooltip), interval, status, `last_error` alert
   when present, and actions: **History**, **Check now** (disabled unless
   active), **Mute/Unmute**, **Rename** (prompt dialog for display name), and
   **Delete** (confirm dialog). Loading uses skeleton cards; empty states
   distinguish "No pages yet" from "No pages match your filters".
5. URL state for list filters: `q`, repeated `tag` (the UI converts to repeated
   `tag_id` API query parameters), `status`, `folder` (`none` or numeric ID),
   `sort` + `order` (`last_checked`/`last_change` with `desc`). Defaults omit
   sort/order. Invalid values fall back to defaults.

All mutations use TanStack Query `useMutation`, invalidate affected queries
(pages, tags, folders, me) and surface errors/success through the toast system.

### Page detail (`pages/PageDetailPage.tsx`)

Loads `GET /pages/{id}`, tags and folders, and an infinite change history
(`GET /pages/{id}/changes?limit=50&before=<cursor>`) with a 5-second refetch
interval. The first change is selected automatically; selecting another loads
`GET /changes/{id}`.

- Header card: display name/title, external URL link, selector line, folder
  chip and tag chips, muted badge, last checked, next check, interval, status
  and notifications state; an info alert explains when
  `baseline_reset_pending` is set. Actions: **Check now** (toast "Check queued.
  History refreshes automatically." and delayed invalidation), **Pause/Resume**,
  **Mute/Unmute notifications** (toast explains pending suppression vs future
  changes), and an Interval select (5 minutes … 24 hours) with **Save schedule**
  enabled only when changed. Deleting pages is done from the dashboard or via
  bulk actions; there is no delete button on the detail page.
- **Page details** card: Display name (max 200; empty falls back to scraped
  title), Folder select (No folder or owned folders), **Save details** disabled
  until dirty.
- **Comparison settings** card: CSS selector input and ignore patterns textarea
  (one regex per line); **Save comparison settings** disabled until dirty.
  Changing these triggers a baseline reset on the next check (the UI relies on
  the API setting `baseline_reset_pending`).
- **Tags** card: `TagPicker` checkbox list; **Save tags** disabled until dirty.
- **Change history** card: live pill "Refreshes automatically every 5 seconds",
  scrollable list of change items (summary or `Diff (<n> chars)`), **Load older
  changes** button while `next_cursor` exists, "All changes loaded." at the end.
- **Selected change** card: timestamp, notified state, **AI summary** button
  (only when `features.ai_enabled`; calls `POST /changes/{id}/summarize` and
  updates the cached change), summary box, and `DiffView` with added/removed
  line counts, **Copy diff** button and colored unified diff lines.
- **Ask AI about this page** card (only when `features.ai_enabled`): suggested
  question buttons, question input, **Ask** button, loading/error states and
  answer display. When `features.semantic_search_enabled` the subtitle says
  "The assistant finds the most relevant moments in this page's history.";
  otherwise it says "The assistant answers using the recorded change history of
  this page."

Deep links to a missing or foreign page show the API error and a **Back to
dashboard** button.

### Settings (`pages/SettingsPage.tsx`)

Section navigation (`aria-label="Settings sections"`) with anchor links:
Time zone, Notifications, Password, Two-factor, Sessions, Danger zone.

- **Time zone**: select populated from a bundled list of IANA zones plus the
  browser zone and current value; saves `PATCH /users/me {"timezone": ...}`.
- **Notifications**: mode select (Instant / Daily digest / Weekly digest);
  digest time select (when mode is not instant); Day of week select (weekly
  only); "Use quiet hours" checkbox revealing start/end `type="time"` inputs
  (required when enabled); explanatory text about windows crossing midnight;
  **Save notification settings** calls `PATCH /users/me/notifications`. Server
  errors show a Retry button.
- **Change password**: current password, new password (min 8, placeholder "At
  least 8 characters"), confirm; validates match client-side, calls
  `POST /auth/password/change`; success signs out all sessions and returns the
  user to sign-in.
- **Two-factor authentication**: when disabled shows **Enable two-factor
  authentication** flow: `POST /auth/2fa/setup` returns secret + `otpauth://`
  URI, the QR is rendered locally via `qrcode`, then the user confirms a 6-digit
  code with `POST /auth/2fa/enable`; ten recovery codes are shown once with
  copy/download actions. When enabled: status On, **Regenerate recovery codes**
  form (password + code, `POST /auth/2fa/recovery-codes/regenerate`) and
  **Disable** form (password + code, `POST /auth/2fa/disable`). All `2fa`
  management calls are rate-limited and errors are shown inline.
- **Active sessions**: list from `GET /auth/sessions` with created, last used,
  expiry, user agent, IP and "Current" badge; revoke individual sessions
  (`DELETE /auth/sessions/{id}`) or **Sign out other sessions**
  (`DELETE /auth/sessions`). Revoking the current session returns to auth.
- **Delete account** (danger zone): password input and confirmation dialog
  using `DELETE /users/me` with `{"password": ...}`; success clears the local
  token and returns to auth. The dialog warns that deletion cannot be undone.

### Public auth pages

- `ForgotPasswordPage`: email form → `POST /auth/password/forgot`; always shows
  the neutral "If an account exists..." success alert after submission; errors
  inline; **Back to sign in** link.
- `ResetPasswordPage`: reads `token` from the query string, new password +
  confirmation (min 8, match validation), calls `POST /auth/password/reset`;
  shows success ("All existing sessions were signed out.") or missing-token
  error.
- `VerifyEmailPage`: reads `token`, calls `POST /auth/verify-email` once on
  mount, shows loading/success/error with `role="status"`/`role="alert"` and a
  **Go to sign in** link.

## Components, styling and accessibility

- `components/PasswordInput.tsx`: password field with accessible **Show
  characters** / **Hide characters** button (`aria-label`).
- `components/Dialog.tsx`: portal-rendered accessible modal dialogs
  (`ConfirmDialog`, `PromptDialog`) with initial focus, Escape handling and
  focus return.
- `components/Toast.tsx`: toast context; `info`/`success` auto-dismiss after
  5 s, `error` after 9 s; stack with dismiss buttons.
- `components/TagChip.tsx`, `TagPicker.tsx`: colored tag chips and checkbox
  picker; `pageLabel.ts` chooses display name or title or URL.
- `components/ErrorBoundary.tsx`: catches render errors and offers a reload
  action.
- `components/Icons.tsx`/`BrandMark.tsx`: inline SVG icons/brand mark.
- `styles.css`: custom design system (CSS variables, cards, forms, diff viewer,
  skeleton loaders, responsive breakpoints at 960/820/720/560 px), visible
  `:focus-visible` outlines, a **Skip to main content** link, and a
  `prefers-reduced-motion` block. Diff lines use color plus `+`/`-` prefixes; the
  UI relies on semantic elements, labels, `aria-label`, `aria-pressed`,
  `aria-expanded`, `role="alert"`/`role="status"` and live regions.
- CSP: the app uses only bundled scripts/styles (no inline script/style
  attributes), matching the strict `default-src 'self'` policy; QR codes are
  rendered to `<canvas>` locally.

## End-to-end tests

Playwright config (`frontend/playwright.config.ts`): tests in `frontend/e2e`,
60 s timeout, 15 s expect timeout, one retry in CI (HTML + list reporters) and
`list` locally, Chromium only, `baseURL` from `E2E_BASE_URL` (default
`http://localhost:8080`), trace on first retry, screenshot only on failure.
`MAILPIT_URL` defaults to `http://localhost:8025`.

Specs (all run by `npm run e2e`):

| File | Coverage |
| --- | --- |
| `auth.spec.ts` | Register → verify email via Mailpit → refresh session → log out; forgot/reset password flow |
| `2fa.spec.ts` | Enable 2FA, sign in with TOTP code and a recovery code, disable |
| `features.spec.ts` | Unconfigured Telegram/AI controls hidden; forgot-password link hidden when reset disabled; semantic Ask AI copy when embeddings configured (some via route mocks) |
| `pages.spec.ts` | Create page, edit comparison settings, pause/resume, delete |
| `notifications.spec.ts` | Notification mode, digest schedule and quiet hours; mute/unmute from UI |
| `organization.spec.ts` | Folders, display names and bulk actions |
| `tags.spec.ts` | Create tags, assign to pages, filter, search, rename |
| `security.spec.ts` | Responses include strict security headers |
| `ux.spec.ts` | Password visibility toggle, auth mode switch, `/` search shortcut, clear search, settings anchor navigation (mocked API) |

`helpers.ts` provides `uniqueEmail`, `waitForEmailLink` (polls Mailpit's
`/api/v1/messages` and message detail for verification/reset links),
`signIn` and `registerVerifyAndLogin`. Tests expect a running Compose stack
with verification/reset enabled and Mailpit; CI and
`.opencode/scripts/e2e.sh` start an isolated project (`diffmind-e2e`) with
`.env.example` and the `mail` profile, raised rate limits for test traffic, and
`E2E_BASE_URL`/`MAILPIT_URL` pointing at `localhost`.

To run against an existing local stack:

```bash
cd frontend
npm ci
npx playwright install chromium
E2E_BASE_URL=http://localhost:8080 MAILPIT_URL=http://localhost:8025 npm run e2e
```

Build verification used by CI: `npm ci`, `npm audit --audit-level=high`,
`npm run build`.
