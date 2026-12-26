# Security Rules

DiffMind stores users' accounts, tracked pages, page history, Telegram links,
sessions, TOTP secrets, recovery codes, email outbox messages and optional AI
embeddings. Treat every change touching identity, transport, URLs, secrets or
data exposure as security-sensitive.

## Secrets and sensitive data

- Never read real `.env` / `.env.prod` files, never commit secrets, and never
  place real tokens/keys/passwords in code, tests, fixtures, comments, logs or
  frontend bundles.
- Use placeholders or environment variables in examples; keep `.env.example`
  and `.env.prod.example` free of real credentials.
- Never log access/refresh tokens, passwords, TOTP secrets, recovery codes,
  Authorization/Cookie headers, SMTP credentials or raw LLM API keys.
- Frontend code must not contain server secrets. Only `VITE_*` values are
  exposed to the browser; never put secrets in them.

## Authentication and sessions

Preserve these invariants unless the task is explicitly to change them:

- Access JWTs are short-lived, carry a session ID (`sid`), and are invalidated
  when the session is revoked. The browser keeps the access token in memory only
  (`frontend/src/api.ts`), never in localStorage/sessionStorage.
- Refresh tokens are opaque, stored only as SHA-256 hashes in
  `refresh_sessions`, delivered in an `httpOnly`, `SameSite=Lax` cookie (with
  `Secure` via `COOKIE_SECURE=true` on HTTPS), rotated on every refresh, and
  grouped into families. Reuse of a rotated token revokes the family; logout,
  password reset and password change revoke sessions.
- TOTP secrets are encrypted at rest (Fernet with `TOTP_ENCRYPTION_KEY`);
  recovery codes are stored only as hashes and are single-use. 2FA challenge
  tokens are short-lived and bound to the user/login attempt.
- Registration/login/verification/reset flows avoid account enumeration:
  forgot/resend endpoints return the same accepted response for known and
  unknown emails, and reset/verification tokens are stored hashed with expiry
  and cooldown.
- Internal API endpoints require `X-Internal-Token`; `/metrics` requires
  `METRICS_TOKEN`; never weaken these checks or expose internal endpoints
  through nginx.
- Every auth/email/AI/check/2FA/refresh endpoint must keep its rate limiting
  behavior. Redis failure semantics (`RATE_LIMIT_FAIL_CLOSED`) are intentional;
  do not silently bypass limits.

## Input, data and API safety

- Validate all client input at the API boundary (Pydantic models), normalize
  where existing code does, and return the established error shape. Do not leak
  stack traces, SQL errors or internal details to clients.
- Use SQLAlchemy parameterized expressions; never interpolate user input into
  raw SQL. Keep multi-row operations transactional where existing code does.
- Enforce ownership checks for every user-scoped resource (pages, changes,
  tags, folders, sessions, AI questions). Cross-user access should look like
  not-found where that is the current contract.
- Email/Telegram/AI/embedding delivery goes through the transactional outbox /
  retry/lock machinery; preserve idempotency, attempt caps, backoff, quiet-hours
  and per-page mute semantics. Do not send directly from API handlers where an
  outbox exists.
- Error responses and logs must not reveal whether another user's resource
  exists. Keep CORS origins allowlisted from configuration; do not broaden to
  `*` with credentials.

## Scraper / SSRF

- The scraper must block non-public destinations by default: loopback, private,
  link-local, CGNAT, multicast, documentation, unspecified, broadcast, IPv4
  mapped, IPv6 ULA/link-local/metadata ranges, and resolve DNS before navigation.
- Validate the initial URL, redirects, intercepted subrequests and the final URL
  after rendering. `SCRAPER_ALLOW_PRIVATE_NETWORKS=true` is only for explicit
  local testing and must never become the default or be enabled in production.
- Only `http`/`https` are accepted. Keep request/body limits, timeouts,
  selector limits and content/diff truncation in place; do not panic on
  request-controlled input.

## Review and verification

- For security-sensitive changes, load the `security-review` skill and use the
  `security-reviewer` subagent for an independent read-only review.
- Add regression tests for security fixes (auth/session replay, enumeration,
  token expiry/revocation, rate limits, ownership, SSRF blocking, TOTP/recovery
  code single-use, header/cookie behavior). Prefer testing observable HTTP/DB
  behavior over implementation details.
- Run the backend test suite and relevant static checks. If the change touches
  dependencies or containers, mention audit/image-scan implications from CI.
