# Security

This page describes DiffMind's authentication and session model, password and 2FA
policies, rate limits, request hardening, scraper SSRF controls, secrets handling
and production hardening. It complements [Configuration](configuration.md) and
[Deployment](deployment.md).

Threat model in one line: DiffMind is a multi-user web application that stores
tracked page content and optional Telegram/AI data. The main risks are account
takeover, cross-user data access (IDOR), server-side request forgery through the
page tracker, abuse of outbound Telegram/SMTP/LLM quota, and secret leakage.

## Authentication and session model

### Passwords

- Passwords are hashed with **Argon2** via `pwdlib` (`Argon2Hasher` in
  `services/diffmind_api/src/diffmind_api/security.py`); plaintext passwords are
  never stored or logged.
- Login verifies unknown accounts against a dummy hash so response timing does
  not reveal whether an email is registered.
- With `PASSWORD_BREACH_CHECK_ENABLED=true`, registration, password reset and
  password change check Have I Been Pwned range API using k-anonymity: only the
  first 5 hex characters of the password's SHA-1 hash are sent, the request
  sets `Add-Padding: true`, ignores proxy environment variables and **fails
  open** on network errors/timeouts (the third-party outage does not block
  account creation). A match returns `400` asking for another password.
- Password change and account deletion require the current password; account
  deletion is limited to 5 attempts per user per hour.

### Access and refresh tokens

- Access tokens are short-lived HS256 JWTs (`ACCESS_TOKEN_TTL_MINUTES`, default
  15) signed with `JWT_SECRET`. Claims: `sub` (user ID), `sid` (refresh-session
  UUID), `type: "access"`, `iat`, `exp`. The frontend keeps the token **in
  memory only**; it is never written to `localStorage` or `sessionStorage`.
- Every authenticated request loads the session row by `sid` and requires the
  user to match, the session to be unrevoked and unexpired
  (`get_current_auth`). Logout, session revocation, password change/reset and
  account deletion therefore invalidate existing access JWTs immediately — there
  is no stateless-only window.
- Refresh tokens are opaque `secrets.token_urlsafe(48)` values delivered in an
  `httpOnly`, `SameSite=Lax`, `Path=/` cookie named `diffmind_refresh` with
  `Max-Age` = `REFRESH_TOKEN_TTL_DAYS` and `Secure` when `COOKIE_SECURE=true`.
  Only the SHA-256 hash is stored in `refresh_sessions`.
- Refresh rotates on every use: the old row is revoked and a new token in the
  same `family_id` is issued. Two concurrent refreshes are tolerated within
  `REFRESH_REUSE_GRACE_SECONDS` (default 5 s); the frontend also collapses
  concurrent refresh calls into one request. Replaying a revoked token outside
  the grace window is treated as token theft and revokes **the whole token
  family** (all rotations of that login), without logging out unrelated devices.
  An expired token is revoked and rejected.
- Session rows record user agent (truncated to 512 chars), IP and timestamps;
  users can list and revoke sessions from `/settings` or the `/auth/sessions`
  endpoints. "Sign out other sessions" keeps the current one.
- The refresh cookie is accepted only as a cookie; logout clears it and revokes
  the session. `COOKIE_SECURE=true` is mandatory in production (validated at
  startup).

### Password reset and email verification

- `POST /auth/password/forgot` and `POST /auth/verify-email/resend` always
  return `202` regardless of whether the account exists (no account
  enumeration). Reset/verification tokens are random, single-use, stored only as
  SHA-256 hashes with expiry and `*_sent_at` timestamps; request rate limits and
  per-user cooldowns apply.
- Emails are transactional outbox rows in `email_messages`; the API never talks
  to SMTP directly and the worker sends with SMTP timeouts. Successful reset
  clears the token, cancels pending reset emails and revokes all refresh
  sessions. Once used or superseded, old tokens no longer match.
- `EMAIL_VERIFICATION_ENABLED` blocks login with `403` until confirmed.

### Two-factor authentication (TOTP)

- TOTP secrets are encrypted at rest with Fernet using `TOTP_ENCRYPTION_KEY`
  (mandatory unique, valid key in production). Losing or rotating that key makes
  enrolled secrets undecryptable; back it up with the database.
- Setup returns a one-time secret/`otpauth://` URI; the browser renders the QR
  code locally (no third-party image request). 2FA activates only after a valid
  6-digit code is confirmed. Enabling/disabling revokes other sessions.
- Codes are 30-second TOTP with a ±1 step window. A matched time step is stored
  in `totp_last_used_step` and any step `<=` that value is rejected, preventing
  replay. Recovery codes are 10 single-use codes stored only as SHA-256 hashes
  and consumed transactionally; regenerating replaces all old codes.
- Login with 2FA enabled returns `202` and a short-lived `challenge_token`
  (`TWO_FACTOR_CHALLENGE_TTL_SECONDS`, default 300 s) backed by a Redis
  `jti` entry. `POST /auth/login/2fa` consumes it atomically with `GETDEL`; if
  Redis is unavailable the challenge is rejected (fail closed). Failed attempts
  are rate-limited per IP and per user in addition to the per-IP login limit.
- Password reset/change does **not** disable 2FA. Users may opt into "remember
  this device" during 2FA login: an opaque token is stored only as a SHA-256
  hash in `trusted_devices`, delivered in an `httpOnly`, `SameSite=Lax` cookie
  (Secure with `COOKIE_SECURE=true`), expires after
  `TWO_FACTOR_TRUSTED_DEVICE_DAYS` (default 30), and is limited to 10 per user.
  Users can list/revoke trusted devices; password change/reset and disabling
  2FA revoke them.
- **Passkeys (WebAuthn)** are supported as an alternative sign-in method:
  registration requires an authenticated session plus current-password
  step-up and verifies origin, RP ID hash, challenge (single-use in Redis),
  user presence/verification/attested credential data and `none` attestation;
  only ES256 (P-256) and RS256 (≥2048-bit) keys are accepted. Login requires
  user verification, verifies the assertion signature over authenticator data
  + client data hash, RP ID hash, origin and a non-resetting sign counter, and
  is rate limited per IP and user. Challenges are single-use (`GETDEL`) and
  fail closed when Redis is unavailable. Registration/removal require the
  current password, and password change/reset removes all passkeys. Credentials
  are stored as public keys only; private keys never leave the user's
  device/authenticator.
- **Security audit log:** authentication and account-security events (register,
  login methods, 2FA toggles, password changes, session revocation, email
  verification, Telegram linking, notification settings, passkey changes) are
  recorded in `audit_events` with IP/user-agent and non-secret details, exposed
  to the owner via `GET /users/me/audit`.

### Authorization / tenant isolation

- Every page, folder, tag, change and embedding lookup is scoped to the
  authenticated user (ownership checks in routers; `404` is returned for missing
  or foreign resources). Bulk operations validate ownership of every page,
  folder and tag in one transaction.
- Internal bot endpoints under `/internal/telegram/*` require
  `X-Internal-Token`, compared with `secrets.compare_digest`; they are only for
  the bot and must not be routed publicly. In production the edge nginx only
  proxies `/api/v1/` to the API, and Compose keeps infrastructure internal.
- `GET /features` exposes only boolean capability flags derived from settings;
  no secrets or internal URLs.

## Rate limits, quotas and CSRF considerations

- Rate limits use atomic Redis Lua `INCR`/`EXPIRE` counters keyed by hashed
  scope+identifier (IP, email or user ID) and return `429` with `Retry-After`.
  Login, registration, email sends, AI, manual checks, password reset/change,
  refresh, verification and 2FA all have separate limits (see
  [Configuration](configuration.md#rate-limits-and-quotas)).
- With the default `RATE_LIMIT_FAIL_CLOSED=true`, a Redis outage makes
  rate-limited requests fail with `503 {"detail": "Rate limiting is temporarily
  unavailable"}` instead of silently allowing abuse. Production requires
  `RATE_LIMIT_FAIL_CLOSED=true`. Setting it false is only for local debugging.
- Behind nginx, client IPs are taken from `X-Real-IP`/first `X-Forwarded-For`
  only when `TRUST_PROXY_HEADERS=true` (Compose sets it). Do not enable it when
  clients can reach the API directly, or clients could spoof the header and
  bypass IP limits. The edge nginx overwrites the forwarding headers.
- Quotas beyond rate limits: `MAX_PAGES_PER_USER` (default 50, checked under a
  per-user row lock, `409` over quota), 20 tags/user, 50 folders/user, 10
  tags/page, 20 ignore patterns/page, 200 pages/bulk request. Bulk tag additions
  enforce the per-page tag limit for every page and roll back the request if
  any page would exceed it.
- Cookies: the refresh cookie is `SameSite=Lax`, which prevents cross-site
  POST/PUT/DELETE requests from carrying it. The API also requires JSON: non-GET
  requests with a body must use `Content-Type: application/json` (otherwise
  `415`), and clients must accept JSON (`Accept` containing `application/json`
  or `*/*`, otherwise `406`). CORS is restricted to `CORS_ORIGINS` with
  credentials enabled; in production set it to the exact public HTTPS origin.
  These controls make simple cross-site form-based CSRF ineffective; still avoid
  exposing bearer tokens to third-party scripts.

## Outbound notification channels

- Users can enable **email** change notifications (only with a verified email
  address) and an **HTTPS/HTTP webhook**. The worker sends webhooks with a
  `sha256=<hex>` HMAC-SHA256 signature in `X-DiffMind-Signature`, computed over
  the exact JSON body using the per-user secret. Webhook signing secrets are
  encrypted at rest with Fernet (`TOTP_ENCRYPTION_KEY`), returned only once when
  first generated by the owner's `PATCH /users/me/notifications`, never returned
  by `GET` or internal Telegram settings, and never logged.
- Webhook delivery applies SSRF protections: URL scheme and host validation in
  the API, a single DNS resolution/rejection of non-public addresses (loopback,
  private, link-local, CGNAT, multicast, reserved, unspecified, IPv4-mapped) in
  the worker with the validated IP pinned for the actual connection (Host
  header/SNI preserved), disabled redirects, response size cap and timeout.
  `WEBHOOK_ALLOW_PRIVATE_NETWORKS=true` is test-only and must stay `false` in
  production.
- Conditional alerts (`contains` / `not_contains` / `regex`) filter diffs
  before any channel is called; regex matching runs off the event loop with a
  timeout and bounded input and never executes user code.

## HTTP and browser hardening

- **Security headers:** the edge nginx (dev and prod) and the frontend nginx
  send `deploy/nginx/security-headers.conf`: a strict CSP
  `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'
  data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri
  'self'; form-action 'self'; frame-ancestors 'none'`, `X-Content-Type-Options:
  nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`,
  `Permissions-Policy` disabling camera/microphone/geolocation,
  `X-Frame-Options: DENY` and `Cross-Origin-Opener-Policy: same-origin`; nginx
  server tokens are off. Production HTTPS also sends HSTS for one year with
  `includeSubDomains`. The React app is bundled (no inline scripts/styles), so
  it runs under `script-src 'self'`. The API itself sets `nosniff`,
  `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer` as a fallback.
- **TLS:** production nginx listens with TLS 1.2/1.3 and HTTP/2, redirects HTTP
  to HTTPS (`301`), and mounts certificates read-only from `TLS_CERTS_DIR`.
- **Request IDs and errors:** incoming `X-Request-ID` values are accepted only
  if ≤128 chars of alphanumerics/`-`/`_`/`.`; otherwise a fresh ID is
  generated. Unhandled exceptions return a generic `500 {"detail": "Internal
  server error"}` with the request ID, never stack traces or secrets. Validation
  errors return friendly `422` messages. Oversized/oversized-scope requests are
  bounded by FastAPI/Pydantic field limits (URL 2048, selector 512, page content
  from the scraper capped at 500,000 chars). Page preview maps scraper error
  codes to fixed user-facing messages and never forwards raw scraper errors,
  resolver details or internal addresses.
- **Secrets:** no server secrets are sent to the browser; `/features` booleans
  only. The user's own webhook signing secret is shown once at creation.
  Error messages stored in `last_error`/`notification_error` are truncated to
  2,000 chars. Logs never intentionally include secrets; review log output when
  adding features.
- **Frontend:** React escapes rendered text by default; the app avoids
  `dangerouslySetInnerHTML`, and the diff viewer renders lines as text nodes.
  Tokens are memory-only, refresh is http-only cookie, and feature flags fail
  closed until `/features` loads.
- **Outbound links:** user-supplied URLs in the UI are rendered as links; the
  API validates schemes to `http`/`https`.

## Scraper SSRF controls

`services/scraper` is the only component that fetches arbitrary user-supplied
URLs. It is isolated on the internal Compose network with no published port,
read-only root filesystem, dropped capabilities, `no-new-privileges`, PID/memory
limits, tmpfs and a non-root user (uid 10001).

- Before navigation and for **every** intercepted Chromium request (navigation,
  redirects and subresources) and again for the final URL, hostnames are
  resolved and every resolved IP is checked. Unless
  `SCRAPER_ALLOW_PRIVATE_NETWORKS=true`, loopback, private,
  link-local (including `169.254.169.254`), CGNAT, multicast, broadcast,
  documentation, benchmarking, unspecified/reserved IPv4 ranges and IPv6
  loopback/unspecified/ULA/link-local/documentation ranges are rejected;
  IPv4-mapped IPv6 addresses are validated as IPv4. DNS failures are rejected.
- Only HTTP(S) schemes are allowed; non-network browser schemes (`about:`,
  `data:`, `blob:`) are permitted because they cannot reach network services.
  Blocked requests are failed through CDP and the render aborts.
- `SCRAPER_ALLOW_PRIVATE_NETWORKS=true` is strictly a local smoke-test escape
  hatch and is hard-coded `false` in the production Compose file. Do not enable
  it in production.
- This is application-level protection. For untrusted multi-tenant use, also
  restrict container egress with a firewall or outbound proxy (defense in
  depth).
- Rendering limits (60 s timeout, 8 s selector wait, 600 ms settle, 10 MB body,
  output caps) bound resource consumption per check; browser memory is bounded
  by the 2 GB container limit and `shm_size` 1 GB.

## Production hardening checklist

- Start from `.env.prod.example`; replace every placeholder. The API refuses to
  start under `ENVIRONMENT=production` unless `JWT_SECRET` (≥32 chars),
  `INTERNAL_TOKEN` (≥24 chars) and `TOTP_ENCRYPTION_KEY` (valid Fernet key) are
  unique non-placeholder values, `COOKIE_SECURE=true`, and
  `RATE_LIMIT_FAIL_CLOSED=true`.
- `METRICS_ENABLED=true` requires a strong `METRICS_TOKEN`; metrics endpoints
  require it as a bearer token and are compared in constant time. Do not expose
  worker/scheduler metrics ports or the API `/metrics` publicly; Prometheus
  scrapes them internally.
- Set `TRUST_PROXY_HEADERS=true` behind the edge nginx and never expose the API
  port directly. Production Compose publishes only nginx HTTP/HTTPS.
- Configure `FRONTEND_URL` and `CORS_ORIGINS` to the public HTTPS origin so
  cookies, links and CORS match.
- Set `PASSWORD_BREACH_CHECK_ENABLED=true` for public deployments.
- Do not publish PostgreSQL/Redis/RabbitMQ ports; production Compose does not.
  Redis requires `REDIS_PASSWORD`, RabbitMQ and PostgreSQL require their
  passwords, which are embedded in connection URLs. Use URL-safe generated
  secrets.
- Keep `.env.prod`, TLS private keys and database backups encrypted and
  off-host; never commit them. Rotate leaked secrets immediately. Rotating
  `TOTP_ENCRYPTION_KEY` breaks existing 2FA enrollment and webhook signing
  secret decryption (users must re-save webhook URLs); rotating `JWT_SECRET`
  invalidates current access tokens (refresh continues to work); changing
  `INTERNAL_TOKEN` requires restarting API and bot together.
- Supply chain: dependencies are locked (`uv.lock`, `Cargo.lock`,
  `package-lock.json`); CI runs `pip-audit`, `cargo audit`, `npm audit
  --audit-level=high`, and Trivy HIGH/CRITICAL image scans for API, scraper and
  frontend. Dependabot proposes weekly updates.
- Back up and restore-test PostgreSQL (see [Deployment — backup and
  restore](deployment.md#backup-and-restore)) and monitor alerts from
  [Operations](operations.md#alert-rules).

## Reporting and known limitations

- There is no admin role, audit log or per-IP account lockout beyond rate
  limits; 2FA has no device memory and no WebAuthn/passkeys.
- The Telegram bot is a thin API client; bot tokens must be kept secret and
  revoked via BotFather if leaked. Telegram "forbidden" errors unlink the chat
  automatically, but other delivery errors are only surfaced in
  `notification_error` and metrics.
- Headless Chromium cannot solve CAPTCHAs or log in; do not use it against
  sites that prohibit automated access.
- Email/SMTP, Telegram and LLM integrations send data to third parties by
  design; choose providers and retention settings accordingly. Page content is
  stored in PostgreSQL until retention/deletion.
- No WAF or DDoS protection is bundled; use a reverse proxy/CDN in front of the
  production stack for public internet exposure.
