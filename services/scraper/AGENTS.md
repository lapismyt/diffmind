# Rust Scraper (`services/scraper`)

Stateless axum service that renders a URL in headless Chromium, extracts
normalized text (optional CSS selector), applies ignore regexes, hashes content
and computes unified diff against `previous_content`.

## Code layout

- `src/main.rs` — HTTP server (`POST /check`, `GET /health`), URL/SSRF checks,
  browser rendering, request interception, ignore patterns, limits, inline tests.
- `src/extract.rs` — HTML text extraction and normalization, inline tests.
- `src/diff.rs` — content truncation, SHA-256 hash and unified diff, inline tests.
- `Cargo.toml` enables strict clippy lint groups and many individual lints;
  CI runs with `-D warnings`. Use `#[allow(..., reason = "...")]` only when
  truly required.

## Critical invariants

- **SSRF protection is mandatory.** `ensure_allowed_url` must validate the
  initial URL, DNS resolution, navigations/redirects, intercepted subrequests
  and the final URL after rendering. Keep blocking loopback, private,
  link-local, CGNAT, multicast, documentation, unspecified, broadcast, IPv4
  mapped and IPv6 ULA/link-local/metadata ranges. Only `http`/`https` are
  supported. Never skip validation for redirects or subresources.
- `SCRAPER_ALLOW_PRIVATE_NETWORKS=true` exists only for explicit local smoke
  tests. Never make it the default or enable it in production/Compose defaults;
  keep the startup warning.
- Preserve request/response limits and timeouts: page render timeout (60s),
  selector wait (8s), settle delay (600ms), body limit, content/diff truncation
  constants in `diff.rs`. Reject invalid URLs/selectors with the existing JSON
  error shape `{ "error": { "code", "message" } }`; do not panic on
  request-controlled input.
- Browser processes are closed and interception tasks aborted on every path;
  avoid leaking Chromium processes or tasks on errors/timeouts.
- Ignore patterns are regexes; invalid patterns must produce a clear 4xx error
  rather than a panic. Preserve line-by-line filtering semantics before hashing.
- Log with `tracing` structured fields; do not log full page content or secrets.

## Commands and verification

Run inside `services/scraper`:

```bash
cargo fmt --check
cargo clippy --all-targets --locked -- -D warnings
cargo test --locked
```

From the repo root (optional audit, requires `cargo-audit`):

```bash
cargo audit --file services/scraper/Cargo.lock
```

Unit tests are inline `#[cfg(test)]` modules; add tests for URL blocking,
extraction, ignore patterns, truncation/diff and error handling without
requiring a live Chromium instance where possible. Load the
`rust-scraper-change` skill for the full workflow.
