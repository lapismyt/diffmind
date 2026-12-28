# API reference

The FastAPI service (`services/diffmind_api`) exposes a JSON API for the web
frontend, the Telegram bot (internal endpoints) and operators (health/metrics).

- **Base URL (Compose/nginx):** `http://localhost:8080/api/v1` in development;
  `https://<host>/api/v1` in production.
- **Direct API process:** `http://localhost:8000` / `http://api:8000` with routes
  at the root (nginx strips the `/api/v1` prefix). Interactive OpenAPI docs are
  at `/docs` on the API process (through the edge: `/api/v1/docs`).
- **Content type:** request bodies must be JSON (`Content-Type: application/json`).
  Responses are JSON (`204 No Content` has no body). `GET /metrics` returns
  Prometheus text; `GET /ready` returns JSON.

## Conventions

### Authentication

Most endpoints require a bearer access token:

```http
Authorization: Bearer <access_token>
```

- Access tokens are short-lived HS256 JWTs returned by login/refresh, bound to
  a refresh session via `sid`. If the session is revoked or expired, the token
  is rejected even before its `exp` time.
- The refresh token is an opaque cookie (`diffmind_refresh`), `httpOnly`,
  `SameSite=Lax`, path `/`, with `Secure` when `COOKIE_SECURE=true`. The
  frontend never stores tokens in `localStorage`/`sessionStorage`.
- Public endpoints (no bearer token): `GET /features`, `/auth/register`,
  `/auth/login`, `/auth/login/2fa`, `/auth/refresh`, `/auth/logout`,
  `/auth/verify-email`, `/auth/verify-email/resend`, `/auth/password/forgot`,
  `/auth/password/reset`, `GET /health`, `GET /ready`.
- Internal endpoints (`/internal/telegram/*`) require `X-Internal-Token` and
  reject missing/wrong tokens with `403`.
- `GET /metrics` requires `Authorization: Bearer <METRICS_TOKEN>` when metrics
  are enabled; returns `404` when `METRICS_ENABLED=false`.

Example:

```bash
curl -s http://localhost:8080/api/v1/features

curl -s -X POST http://localhost:8080/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -c cookies.txt \
  -d '{"email":"user@example.com","password":"correct horse battery staple"}'

curl -s http://localhost:8080/api/v1/users/me \
  -H "Authorization: Bearer $ACCESS_TOKEN"
```

### Headers

| Header | Direction | Purpose |
| --- | --- | --- |
| `Authorization: Bearer <jwt>` | request | Access token for user endpoints |
| `Authorization: Bearer <METRICS_TOKEN>` | request | `/metrics` only |
| `X-Internal-Token` | request | Bot/internal endpoints |
| `X-Timezone` | request | Optional IANA timezone; stored on register/login/refresh and used by the browser to keep the user timezone current. Invalid values are ignored. |
| `X-Request-ID` | request/response | Optional incoming ID (accepted if ≤128 chars and only alphanumerics, `-`, `_`, `.`); otherwise generated. Echoed on every response. |
| `Accept` | request | Must include `application/json` or `*/*`, else `406`. `/health`, `/ready`, `/metrics` are exempt. |
| `X-Forwarded-Prefix` | internal proxy | Sets FastAPI `root_path` (used by nginx `/api/v1` proxy for docs/OpenAPI URLs). |

### Response and error format

Errors use a single JSON object with a human-readable `detail` string:

```json
{ "detail": "Page limit reached (50 pages). Delete an older page before adding a new one." }
```

- `422` validation errors are normalized by the API (for example
  `"Password must be at least 8 characters"`, `"Enter a valid email address"`).
- Unhandled exceptions return `500` with `{"detail": "Internal server error"}`;
  stack traces are logged, not returned.
- `401` responses use `WWW-Authenticate: Bearer` where applicable.
- Rate-limited requests return `429` with `Retry-After` (seconds).

### Rate limits and quotas

Rate limits are keyed by hashed IP/email/user and apply as follows (defaults):

| Scope | Default limit | Window |
| --- | --- | --- |
| Register per IP | 5 | hour |
| Login per IP / per email | 10 / 5 | minute |
| Email send/resend/forgot per IP and per email | 5 | hour |
| Refresh per IP | 60 | minute |
| Verify email per IP | 10 | minute |
| Password reset per IP | 10 | minute |
| Password change per user | 10 | minute |
| AI (summary + ask) per user | 30 | hour |
| Manual page checks per user | 10 | minute |
| 2FA login per IP / per user | 10 / 5 | minute |
| 2FA management (setup/enable/disable/regenerate) per user | 10 | minute |
| Account deletion per user | 5 | hour (fixed) |

Other quotas: `MAX_PAGES_PER_USER` (50), max 20 tags per user, max 10 tags
per page, max 50 folders per user, max 200 pages per bulk request. See
[Configuration](configuration.md) for changing limits.

### Pagination

Change history uses an opaque, URL-safe base64 cursor:

- `GET /pages/{page_id}/changes?limit=50&before=<next_cursor>`
- Response envelope: `{ "items": [...], "next_cursor": "..." | null }`.
- `limit` is 1–100 (default 50). `next_cursor` is `null` when fully loaded.
- Cursors encode the page id, `created_at` and change id; they are ordered by
  `(created_at DESC, id DESC)`. A cursor from another page or malformed cursor
  returns `400 {"detail": "Invalid change cursor"}`.

## Data shapes

### User

```json
{
  "id": 1,
  "email": "user@example.com",
  "timezone": "Europe/Berlin",
  "tg_id": 123456789,
  "email_verified": true,
  "totp_enabled": false
}
```

### Tokens and 2FA challenge

```json
// 200 from /auth/login, /auth/login/2fa, /auth/refresh
{ "access_token": "<jwt>", "token_type": "bearer", "expires_in": 900 }

// 202 from /auth/login when 2FA is enabled
{ "two_factor_required": true, "challenge_token": "<jwt-like>", "expires_in": 300 }
```

### Page

`GET /pages`, `GET /pages/{id}`, `POST /pages`, `PATCH /pages/{id}` and the
internal page endpoints return `PageOut` objects:

```json
{
  "id": 10,
  "url": "https://example.com/news",
  "title": "Example News",
  "display_name": "News page",
  "selector": "#content",
  "ignore_patterns": ["^Updated:.*"],
  "wait_for_selector": ".content",
  "wait_after_load_ms": 0,
  "scroll_page": false,
  "alert_condition": { "mode": "contains", "value": "in stock" },
  "tags": [{ "id": 1, "name": "Work", "color": "blue" }],
  "folder": { "id": 2, "name": "Reading" },
  "interval_seconds": 3600,
  "is_active": true,
  "notify_enabled": true,
  "next_check_at": "2026-12-26T12:00:00+00:00",
  "last_checked_at": "2026-12-26T11:00:00+00:00",
  "last_status": "ok",
  "last_error": null,
  "created_at": "2026-12-20T10:00:00+00:00",
  "last_change_at": "2026-12-25T18:30:00+00:00",
  "baseline_reset_pending": false
}
```

`title` is the scraped HTML `<title>`; `display_name` is the optional
user-provided label that takes precedence in the UI, notifications, digests,
bot, summaries and Q&A. `last_status` is typically `"ok"` or `"error"`, or
`null` before the first check. `last_change_at` is derived from the latest
change.

### Change list item / full change

```json
// Item in GET /pages/{id}/changes
{
  "id": 100,
  "page_id": 10,
  "created_at": "2026-12-25T18:30:00+00:00",
  "summary": "The price changed from ...",
  "notified_at": null,
  "diff_length": 1234
}

// GET /changes/{id}, POST /changes/{id}/summarize
{
  "id": 100,
  "page_id": 10,
  "created_at": "2026-12-25T18:30:00+00:00",
  "diff": "--- previous\n+++ current\n...",
  "summary": "The price changed from ...",
  "notified_at": null
}
```

## Endpoints

### System

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| GET | `/health` | public | Liveness: `{ "ok": true }` |
| GET | `/ready` | public | Readiness: checks PostgreSQL and Redis (required); reports RabbitMQ and scraper for diagnostics. `200` when required checks pass, else `503`. Body: `{ "ok": bool, "checks": { "postgres": "ok"\|"error", "redis": "...", "rabbitmq": "...", "scraper": "..." } }` |
| GET | `/metrics` | metrics bearer | Prometheus text exposition; `404` if disabled, `401` if bearer token missing/wrong |
| GET | `/features` | public | `{ "telegram_enabled": bool, "ai_enabled": bool, "password_reset_enabled": bool, "semantic_search_enabled": bool }`. Derived from configuration only. |

Through the nginx edge these are under `/api/v1/...` (for example
`http://localhost:8080/api/v1/ready`, `/api/v1/metrics`).

### Authentication (`/auth`)

| Method | Path | Auth | Request | Success | Notes / errors |
| --- | --- | --- | --- | --- | --- |
| POST | `/auth/register` | public | `{email, password}` (password 8–128; email valid) | `201 UserOut` | `409` email already exists; `400` breached password when HIBP check enabled; `429` |
| POST | `/auth/login` | public | `{email, password}` | `200 TokenResponse` and refresh cookie, or `202 TwoFactorChallengeResponse` | `401` invalid email/password; `403` email not verified (when verification enabled); `429`; sets refresh cookie only when no 2FA challenge |
| POST | `/auth/login/2fa` | public | `{challenge_token, code, trust_device?}` | `200 TokenResponse` + refresh cookie | `401` invalid/expired challenge or code; `429` per IP/user; `trust_device=true` sets a 30-day `diffmind_trusted_device` httpOnly cookie |
| POST | `/auth/refresh` | refresh cookie | empty body | `200 TokenResponse` + rotated refresh cookie | `401` missing/invalid/expired/reused token (cookie cleared); `429` |
| POST | `/auth/logout` | refresh cookie | empty body | `204` | Revokes the current session if the cookie matches; clears cookie |
| POST | `/auth/verify-email` | public | `{token}` | `200 {"verified": true}` | `400` invalid/expired link; `429` |
| POST | `/auth/verify-email/resend` | public | `{email}` | `202 {"accepted": true}` (always for valid request) | Queues a new email only for an existing unverified account and after cooldown; `429` |
| POST | `/auth/password/forgot` | public | `{email}` | `202 {"accepted": true}` (always) | Queues reset email only for existing accounts when `PASSWORD_RESET_ENABLED=true` and after cooldown; `429` |
| POST | `/auth/password/reset` | public | `{token, new_password}` | `200 {"reset": true}` | `400` invalid/expired token or breached password; revokes all sessions and cancels pending reset emails; `429` |
| POST | `/auth/password/change` | bearer | `{current_password, new_password}` | `204` | `400` wrong current password or breached password; revokes **all** sessions (including current) and clears refresh cookie; `429` |
| GET | `/auth/sessions` | bearer | — | `200 SessionOut[]` | Active (unrevoked, unexpired) sessions, current one flagged `is_current` |
| DELETE | `/auth/sessions` | bearer | — | `204` | Revokes all sessions except the current one |
| DELETE | `/auth/sessions/{session_id}` | bearer | path UUID | `204` | `404` if not owned/not found; clears cookie if the revoked session is current |
| POST | `/auth/2fa/setup` | bearer | empty body | `200 {secret, otpauth_uri}` | `409` already enabled; stores encrypted secret; `429` |
| POST | `/auth/2fa/enable` | bearer | `{code}` | `200 {enabled: true, recovery_codes: [...]}` | `400` invalid code or setup not started; `409` already enabled; revokes other sessions; returns 10 single-use recovery codes once; `429` |
| POST | `/auth/2fa/disable` | bearer | `{password, code}` | `204` | `400` not enabled/wrong password/invalid code; clears TOTP + recovery codes; revokes other sessions; `429` |
| POST | `/auth/2fa/recovery-codes/regenerate` | bearer | `{password, code}` | `200 {"recovery_codes": [...]}` | `400` not enabled/wrong password/invalid code; replaces all old recovery codes; `429` |
| GET | `/auth/2fa/trusted-devices` | bearer | — | `200 TrustedDeviceOut[]` | Active "remember this device" entries |
| DELETE | `/auth/2fa/trusted-devices` | bearer | — | `204` | Revokes all trusted devices and clears the cookie |
| GET | `/auth/passkeys` | bearer | — | `200 PasskeyOut[]` | Registered WebAuthn passkeys |
| POST | `/auth/passkeys/register/options` | bearer | empty body | `200` PublicKeyCredentialCreationOptions | Generates a one-time challenge stored in Redis (300 s) |
| POST | `/auth/passkeys/register/verify` | bearer | `{name, password, credential}` | `200 PasskeyOut` | Requires current password (step-up), verifies `none` attestation, RP ID, origin, UV flag and challenge; supports ES256/RS256; max 10 passkeys |
| POST | `/auth/passkeys/login/options` | public | `{email}` | `200 PublicKeyCredentialRequestOptions` | Requests `userVerification: required`; returns an empty `allowCredentials` for unknown emails |
| POST | `/auth/passkeys/login/verify` | public | `{credential}` | `200 TokenResponse` + refresh cookie | Requires UV, verifies challenge, origin, RP ID hash, signature and monotonic non-resetting sign count; `401` on failure; rate-limited per IP and user |
| DELETE | `/auth/passkeys/{passkey_id}` | bearer | `{password}` | `204` | Requires current password (step-up); `404` not owned. Password change/reset removes all passkeys |

`SessionOut` fields: `id` (UUID string), `created_at`, `last_used_at`,
`expires_at`, `user_agent`, `ip_address`, `is_current`.

`code` accepts a 6-digit TOTP code or a recovery code formatted
`XXXX-XXXX` (case-insensitive, normalized).

### Current user (`/users/me`)

| Method | Path | Auth | Request | Success | Notes |
| --- | --- | --- | --- | --- | --- |
| GET | `/users/me` | bearer | — | `200 UserOut` | Current profile |
| PATCH | `/users/me` | bearer | `{timezone}` (valid IANA name) | `200 UserOut` | `422` unknown time zone |
| DELETE | `/users/me` | bearer | `{password}` | `204` | `400` wrong password; fixed limit 5/hour/user; cascades deletion and clears cookie |
| GET | `/users/me/notifications` | bearer | — | `200 NotificationSettingsOut` | `mode`, `digest_hour`, `digest_weekday`, quiet hours, `timezone`, `email_notifications_enabled`, `webhook_url`; `webhook_secret` is always `null` |
| PATCH | `/users/me/notifications` | bearer | optional fields: notification schedule plus `email_notifications_enabled`, `webhook_url` | `200 NotificationSettingsOut` | Partial update; enabling email requires a verified email (`409`); webhook URL must be http(s), ≤2048 chars and contain no credentials; first webhook URL generates an encrypted HMAC signing secret returned **once** in this response, later reads never return it; clearing the URL clears the secret |
| GET | `/users/me/audit` | bearer | query `limit` 1–100, `before_id` | `200 AuditEventOut[]` | User-scoped security audit events, newest first; no secrets stored |
| GET | `/users/me/audit` fields | — | — | — | `id`, `event`, `created_at`, `ip_address`, `user_agent`, `details` |
| POST | `/users/me/telegram/link` | bearer | empty body | `200 {code, deep_link, expires_at}` | Creates a single-use deep-link code valid 15 minutes; `deep_link` uses `TELEGRAM_BOT_USERNAME` |
| DELETE | `/users/me/telegram/link` | bearer | — | `200 {"linked": false, "tg_id": null}` | Unlinks Telegram and clears link code |

### Tags (`/tags`)

Tags are per-user, flat, color-coded, and unique by name case-insensitively.
Maximum 20 tags per user; maximum 10 tags per page. Tag colors: `slate`,
`blue` (default), `green`, `amber`, `red`, `purple`, `pink`, `teal`.

| Method | Path | Request | Success | Notes |
| --- | --- | --- | --- | --- |
| GET | `/tags` | — | `200 TagOut[]` | Ordered by lower(name), id; includes `page_count` |
| POST | `/tags` | `{name, color?}` (name 1–32 chars trimmed, unique per user) | `201 TagOut` | `409` duplicate name or 20-tag limit; `422` validation |
| PATCH | `/tags/{tag_id}` | `{name?, color?}` | `200 TagOut` | `404` not owned; `409` duplicate name; `422` validation |
| DELETE | `/tags/{tag_id}` | — | `204` | `404` not owned; removes assignments, keeps pages/history |

`TagOut`: `{id, name, color, page_count}`.

### Folders (`/folders`)

Flat one-level folders, optional per page. Maximum 50 folders per user;
names unique per user case-insensitively, 1–64 chars trimmed. Deleting a folder
leaves its pages unfiled (`folder_id` becomes `NULL`).

| Method | Path | Request | Success | Notes |
| --- | --- | --- | --- | --- |
| GET | `/folders` | — | `200 FolderOut[]` | Ordered by lower(name), id; includes `page_count` |
| POST | `/folders` | `{name}` | `201 FolderOut` | `409` duplicate name or 50-folder limit; `422` validation |
| PATCH | `/folders/{folder_id}` | `{name?}` | `200 FolderOut` | `404` not owned; `409` duplicate name |
| DELETE | `/folders/{folder_id}` | — | `204` | `404` not owned; pages become unfiled |

`FolderOut`: `{id, name, page_count}`.

### Pages (`/pages`)

| Method | Path | Request | Success | Notes |
| --- | --- | --- | --- | --- |
| GET | `/pages` | query filters | `200 PageOut[]` | See filters below |
| POST | `/pages` | `PageCreate` | `201 PageOut` | Quota enforced transactionally (`409` when reached); validates owned tags/folder; first check scheduled immediately |
| POST | `/pages/bulk` | `PageBulkRequest` | `200 {updated, deleted}` | Transactional bulk action on up to 200 owned pages; any missing page id → `404` |
| POST | `/pages/import` | `{urls?, bookmarks_html?, folder_id?, tag_ids?, interval_seconds?, notify_enabled?}` | `200 {created, skipped}` | Parses Netscape bookmarks HTML and URL lists; deduplicates, skips invalid/already tracked/over quota, max 500 candidates; rate-limited |
| POST | `/pages/preview` | `PagePreviewRequest` | `200 PagePreviewResponse` | Renders with scraper using selector/wait/scroll/ignore options without saving; preview content truncated to 5000 chars; scraper error codes mapped to safe `422`/`502`/`504` messages (raw scraper/DNS details only logged server-side); rate-limited |
| GET | `/pages/{page_id}` | — | `200 PageOut` | `404` if not owned |
| PATCH | `/pages/{page_id}` | `PageUpdate` | `200 PageOut` | Partial update; see semantics below |
| DELETE | `/pages/{page_id}` | — | `204` | Cascades snapshots/changes/tags links |
| POST | `/pages/{page_id}/check` | empty body | `202 {"queued": true}` | `409` if paused; rate-limited per user; sets `next_check_at=now` for the scheduler (not an immediate synchronous scrape) |

#### `GET /pages` query parameters

| Parameter | Type | Meaning |
| --- | --- | --- |
| `q` | string ≤200 | Case-insensitive substring on `display_name`, `title` or `url` (LIKE wildcards escaped) |
| `tag_id` | repeatable int | OR semantics: page must have at least one of the given owned tags |
| `folder_id` | int ≥1 | Only pages in this owned folder |
| `unfiled` | bool | Only pages with no folder; cannot combine with `folder_id` (`422`) |
| `status` | `active` \| `paused` \| `error` | `error` matches `last_status='error'` |
| `sort` | `created` (default), `last_checked`, `last_change` | Sort key |
| `order` | `asc` \| `desc` (default `desc`) | Direction; nulls last, id desc tie-breaker |

The dashboard stores its filter state in the browser URL as `q`, repeated
`tag` (converted to API `tag_id`), `folder` (`none` → API `unfiled=true`, numeric
→ `folder_id`), `status`, `sort`, `order`.

#### `POST /pages` body (`PageCreate`)

```json
{
  "url": "https://example.com/news",
  "display_name": "News page",
  "selector": "#content",
  "ignore_patterns": ["^Updated:.*", "\\d{4}-\\d{2}-\\d{2}"],
  "tag_ids": [1, 2],
  "folder_id": 3,
  "interval_seconds": 3600,
  "notify_enabled": true
}
```

- `url` must be an HTTP(S) URL (`HttpUrl`).
- `display_name`: optional, max 200 chars, trimmed; empty becomes `null`.
- `selector`: optional, max 512 chars, trimmed; empty becomes `null`.
- `ignore_patterns`: list of regex strings; each trimmed, blanks dropped,
  duplicates removed; valid Python regex; max 20 patterns, each ≤200 chars.
- `interval_seconds`: 60–604800 (default 3600).
- `tag_ids`: unique owned tag ids; max 10.
- `folder_id`: optional owned folder id.
- `notify_enabled`: default `true`.
- `wait_for_selector` (≤512 chars), `wait_after_load_ms` (0–15000), `scroll_page` (bool): render options passed to the scraper.
- `alert_condition`: optional `{mode: contains|not_contains|regex, value}`. Regex is validated on save; non-matching changes are marked filtered and not delivered.

#### `PATCH /pages/{page_id}` body (`PageUpdate`)

All fields optional; only fields present in the request are applied.

- `display_name`: set to string or `null`/empty to clear.
- `folder_id`: owned folder id or `null` to unfile.
- `selector`, `ignore_patterns`: changing either sets
  `baseline_reset_pending=true` and schedules an immediate check, so the next
  check stores a new baseline instead of producing a false change.
- `interval_seconds`: updates future scheduling and sets `next_check_at=now`.
- `is_active`: pause (`false`) or resume (`true`); resuming schedules a check
  immediately. A manual check of a paused page returns `409`.
- `tag_ids`: replaces all page tags (must be owned, ≤10).
- `notify_enabled`: toggles page notifications. Setting `false` suppresses
  pending deliveries/digests; setting `true` affects only future changes.

#### `POST /pages/bulk` body (`PageBulkRequest`)

```json
{ "page_ids": [1, 2, 3], "action": "move_folder", "folder_id": 4, "tag_ids": [] }
```

- `page_ids`: 1–200 unique positive ids; duplicates are removed; all must be
  owned (otherwise `404 "One or more pages not found"`).
- `action`: `pause`, `resume`, `mute`, `unmute`, `move_folder`, `add_tags`,
  `remove_tags`, `delete`.
- `move_folder`: uses `folder_id` (owned id) or `null` to remove from folder.
- `add_tags`/`remove_tags`: require 1–10 valid `tag_ids`. `add_tags` enforces
  the 10-tags-per-page limit for every selected page (`422` if any page would
  exceed it) and skips tags already present; `remove_tags` removes matching
  links. The whole operation is transactional.
- Response: `{ "updated": N, "deleted": M }`; `delete` returns `updated: 0`,
  `deleted: page count`.

### Changes and AI

| Method | Path | Auth | Request | Success | Notes |
| --- | --- | --- | --- | --- | --- |
| GET | `/pages/{page_id}/changes` | bearer | query `limit` 1–100 (default 50), `before` cursor | `200 ChangePage` | `404` page not owned; `400` invalid/cross-page cursor; `422` limit out of range |
| GET | `/changes` | bearer | query `limit` 1–100, `before` global cursor | `200 ChangePage` | Cross-page feed for the current user; items include `page_title` and `page_url`; `400` invalid cursor |
| POST | `/ask` | bearer | `{question}` (1–2000 chars) | `200 {"answer": "..."}` | Cross-page AI question using the user's recent/semantic changes; `429` AI limit; `503` LLM not configured; `502` provider error |
| GET | `/changes/{change_id}` | bearer | — | `200 ChangeOut` | `404` not owned |
| POST | `/changes/{change_id}/summarize` | bearer | empty body | `200 ChangeOut` with `summary` | `404` not owned; `429` AI limit; `503` LLM not configured; `502` provider error. Forces a summary even if one exists; resets embedding state so the new summary gets embedded. |
| POST | `/pages/{page_id}/ask` | bearer | `{question}` (1–2000 chars) | `200 {"answer": "..."}` | `404` page not owned; `429` AI limit; `503` LLM not configured; `502` provider error. Uses semantic retrieval when available, else latest changes. |

### Internal admin API (`/internal/admin`)

Requires `X-Internal-Token` (`403` otherwise); intended for operators, not exposed by nginx.

| Method | Path | Success | Notes |
| --- | --- | --- | --- |
| GET | `/internal/admin/outbox` | `200 AdminOutboxOverview` | Pending/failed counts and recent failed changes, digests and emails |
| POST | `/internal/admin/changes/{change_id}/retry` | `200 {"queued": true}` | Resets notification state for immediate retry; `404` missing |
| POST | `/internal/admin/digests/{digest_id}/retry` | `200 {"queued": true}` | Resets a non-sent digest; `409` already sent; `404` missing |
| POST | `/internal/admin/emails/{email_id}/retry` | `200 {"queued": true}` | Resets failed/cancelled email; `409` already sent or cleared payload; `404` missing |

### Internal Telegram API (`/internal/telegram`)

All endpoints require `X-Internal-Token: <INTERNAL_TOKEN>` (`403` otherwise)
and are intended only for the bot on the internal Compose network. They are not
exposed by the public edge nginx? They are technically part of the API router,
so do not expose the API directly to untrusted networks; the bot uses them with
the shared token.

| Method | Path | Request | Success | Notes |
| --- | --- | --- | --- | --- |
| POST | `/internal/telegram/link` | `{code, tg_id}` | `200 UserOut` | `404` invalid/expired code; `409` Telegram id already linked to another account; unique `tg_id` reassignment handled by unlinking existing owner |
| GET | `/internal/telegram/{tg_id}/pages` | — | `200 PageOut[]` | `404` Telegram account not linked; ordered newest first |
| GET | `/internal/telegram/{tg_id}/settings` | — | `200 NotificationSettingsOut` | `404` not linked |
| PATCH | `/internal/telegram/{tg_id}/pages/{page_id}/notifications` | `{notify_enabled}` | `200 PageOut` | `404` account not linked or page not owned |
| GET | `/internal/telegram/{tg_id}/pages/{page_id}/last-change` | — | `200 ChangeOut` | `404` not linked/page missing/no changes yet |
| POST | `/internal/telegram/{tg_id}/ask` | `{page_id, question}` | `200 {"answer": "..."}` | `404` not linked/page missing; `429` AI limit; `503` AI not configured; `502` provider error |

## Status codes at a glance

| Code | Typical meaning |
| --- | --- |
| `200` | Success (including idempotent updates and `ready`) |
| `201` | Resource created (register, page, tag, folder) |
| `202` | Accepted for async processing: 2FA challenge, verification/resend/forgot, manual check queued |
| `204` | Success with no body (logout, deletes, password change, 2FA enable/disable) |
| `400` | Bad request/domain rule (invalid cursor? cursor is 400; invalid/expired token; wrong current password; breached password; invalid TOTP/recovery code) |
| `401` | Missing/invalid access token or refresh token; invalid 2FA code/challenge |
| `403` | Internal token missing/wrong; email unverified at login |
| `404` | Resource not found or not owned |
| `406` | `Accept` does not allow JSON |
| `409` | Conflict: duplicate email/tag/folder, quota/limit reached, already 2FA enabled, paused page check, Telegram conflict |
| `415` | Non-JSON request body with non-zero `Content-Length` |
| `422` | Validation error or unprocessable domain input (invalid regex/selector? selector validation at scrape time; bulk tag limit; folder+unfiled conflict; invalid notification settings) |
| `429` | Rate limit exceeded (`Retry-After` header) |
| `500` | Unhandled server error |
| `502` | Bad gateway from external LLM/embedding provider (interactive AI calls) |
| `503` | AI not configured or readiness check failed |
| `504` | Scraper timeout (scraper-to-API response is stored as page error; not usually returned by API endpoints) |

## OpenAPI and Swagger

FastAPI exposes OpenAPI at `/openapi.json` and Swagger UI at `/docs` on the API
process. Through the development nginx edge these are reachable at
`http://localhost:8080/api/v1/docs` (the `X-Forwarded-Prefix` middleware keeps
generated URLs under `/api/v1`). The API title is `diffmind-api-v1`.
