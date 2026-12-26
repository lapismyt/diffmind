---
name: Rust Scraper Change
description: Implement and verify Rust changes in the DiffMind scraper while preserving SSRF protections, error-shape, limits and strict clippy compliance
---

# Rust Scraper Change Workflow

Use for any change under `services/scraper/`. Read `AGENTS.md` and
`services/scraper/AGENTS.md` first.

## 1. Orient

- Run `git status --short`; preserve unrelated changes.
- Read `services/scraper/src/main.rs`, `extract.rs` or `diff.rs` depending on
  the change, plus inline `#[cfg(test)]` tests.
- Understand the request flow: URL parse → `ensure_allowed_url` → Chromium
  render with request interception → wait selector/settle → final URL check →
  extract → ignore patterns → truncate/hash/diff → JSON response.
- Use `grep`/read; CodeGraph may not index Rust if absent.

## 2. Implement with invariants

- **Never weaken SSRF protection**: validate scheme (`http`/`https`), resolve
  DNS and block all non-public ranges for the initial URL, every intercepted
  subrequest/navigation, and the final URL. Keep `SCRAPER_ALLOW_PRIVATE_NETWORKS`
  as an explicit local-test opt-in only (never default or enabled in prod).
- Preserve timeouts/limits/body limits/content & diff truncation, selector/ignore
  pattern validation, and the JSON error shape
  `{ "error": { "code", "message" } }` with appropriate status codes.
- Do not panic on request-controlled input; return `ApiError` where possible.
- Ensure browser/interception resources are closed on success, error and
  timeout paths; avoid leaking tasks/processes.
- Match existing module style. Clippy enables pedantic/complexity/style/perf
  groups plus individual lints and CI treats warnings as errors
  (`-D warnings`). Use `#[allow(..., reason = "...")]` only when necessary and
  keep it narrow.
- Add inline unit tests for new URL blocking, extraction, ignore patterns,
  diff/truncation or error cases without requiring a live Chromium where
  possible.

## 3. Verify

From `services/scraper`:

```bash
cargo fmt --check
cargo clippy --all-targets --locked -- -D warnings
cargo test --locked
```

From repo root (optional audit; requires `cargo-audit`):

```bash
cargo audit --file services/scraper/Cargo.lock
```

Or `./.opencode/scripts/verify.sh --rust` (audit with `--audit`). If a live
Chromium smoke test is needed, explain the setup; unit tests must still pass
without one.

## 4. Finish

Report changed files, exact fmt/clippy/test results, SSRF/behavior invariants
preserved, and any unverified browser-level behavior. Ask `reviewer` /
`security-reviewer` for URL-handling changes. Do not commit/push unless asked.
