---
name: Security Review
description: Security review checklist and workflow for DiffMind changes touching auth, sessions, TOTP, password reset, rate limits, internal APIs, outbox, scraper SSRF, secrets or frontend tokens
---

# Security Review Workflow

Use for security-sensitive changes (auth, sessions/refresh tokens, TOTP,
password reset, email verification, rate limits, internal API, metrics, outbox,
scraper URL handling, frontend auth/storage, dependencies/deployment). Read
`.opencode/rules/security.md` and `AGENTS.md` first.

## 1. Scope and evidence

- Inspect `git status --short` and the relevant diff (or the commit/path range
  specified by the user). Read the affected code and tests.
- Identify entry points (public API, internal API, bot, worker task, scraper
  HTTP endpoint), trust boundaries and assets (credentials, sessions, tokens,
  TOTP secrets/recovery codes, user data, page content, outbound requests).
- Verify actual tests cover the security property; if not, mark as a gap.

## 2. Checklist

**Secrets and data exposure**
- No real secrets in code/tests/docs/frontend/repo; `.env*` example files only
  contain placeholders.
- No tokens/passwords/cookies/TOTP secrets/API keys in logs, errors, frontend
  state/storage, URLs or API responses.
- Frontend only uses in-memory access token; refresh cookie is `httpOnly`,
  `SameSite=Lax`, `Secure` in production; no secrets in `VITE_*`.
- Error responses are generic (no stack traces, SQL, internal details).

**Authentication / sessions**
- Access JWT carries `sid` and is short-lived; logout/password reset/password
  change revoke sessions and invalidate access tokens.
- Refresh tokens are opaque, stored hashed, rotated on refresh, grouped in
  families; replay of a rotated token revokes the family; grace window is
  intentional and concurrency-safe; cookies set/cleared with correct flags.
- Login/2FA challenge flow binds challenge tokens to the user/attempt, enforces
  expiry/attempt limits and rate limits; TOTP secrets encrypted via Fernet;
  recovery codes hashed and single-use; replayed codes rejected.
- Registration/verification/reset/forgot/resend flows are enumeration-safe
  (consistent status/body/timing where applicable), tokens stored hashed with
  expiry/cooldown, single-use, superseded/cleared on use.
- Password hashing uses the configured argon2/pwdlib path; breach check stays
  opt-in and fails open only as designed.

**Authorization and input**
- Every user-scoped query filters by owner/user; cross-user resources return
  not-found/forbidden consistently without leaking existence.
- Pydantic validation covers types/lengths/enums; URLs/regex/timezones/colors
  validated; no raw SQL string interpolation; transactions/atomicity preserved.
- Rate limiters cover auth/email/AI/check/2FA/refresh endpoints; fail-closed
  behavior (`RATE_LIMIT_FAIL_CLOSED`) and trusted proxy header handling remain
  safe (don't trust client headers unless configured).
- Internal endpoints verify `X-Internal-Token` in constant-time comparison;
  metrics require `METRICS_TOKEN`; nginx doesn't expose internal endpoints;
  CORS origins come from config (no wildcard with credentials).

**Outbox / worker / bot**
- Email/notification/embedding side effects go through locked, transactional
  outbox/retry flows with attempt caps, backoff, no duplicate sends on retries,
  and proper failure accounting; no secret leakage in message logs/errors.
- Redis lock tokens are unique and release is safe (compare-and-delete);
  scheduler claiming uses safe locking (`FOR UPDATE SKIP LOCKED` semantics).

**Scraper / SSRF**
- Scheme restricted to http/https; DNS resolved and all addresses checked
  before navigation; redirects, intercepted subresources and final URL validated;
  loopback/private/link-local/CGNAT/multicast/documentation/unspecified/IPv4
  mapped/IPv6 ULA/link-local/metadata blocked by default;
  `SCRAPER_ALLOW_PRIVATE_NETWORKS` only explicit local test opt-in; request
  timeouts/body/size limits present; no panics on hostile input.

**Frontend / deployment / dependencies**
- No XSS via `dangerouslySetInnerHTML`/unsanitized content; links/redirects
  safe; auth gating doesn't hide server-side checks; feature flags fail closed.
- Security headers/nginx config preserved; container runs non-root/least
  privilege where configured; private services not exposed publicly.
- Dependency changes justified and audited (`pip-audit`, `cargo audit`,
  `npm audit`, CI Trivy scans remain applicable).

## 3. Verify

Run relevant tests and static checks (backend pytest, ruff/ty; scraper
fmt/clippy/test; frontend build) and inspect that regression tests were added
for each fix. For security-sensitive changes, have the `security-reviewer`
subagent perform an independent pass; it is read-only.

## 4. Report

List findings by severity with exact `path:line`, concrete exploit/failure
scenario and remediation. Explicitly list checked areas with no findings and
gaps/unverified areas. Do not include real secrets in the report.
