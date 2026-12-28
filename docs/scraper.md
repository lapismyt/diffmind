# Scraper

`services/scraper` is a stateless Rust (edition 2024, axum + tokio) HTTP service
that renders a URL in headless Chromium, extracts normalized visible text,
filters it, hashes it and optionally computes a unified diff against the
previous content. It stores nothing; the worker sends the previous content with
each request and persists the result. Only the worker calls `/check`; Compose
exposes the port only on the internal network.

See also: [Architecture](architecture.md#creating-and-checking-a-page),
[Worker and scheduler](worker.md#check_pagepage_id--queue-checks),
[Security](security.md#scraper-ssrf-controls).

## Configuration

| Variable | Default in Compose | Purpose |
| --- | --- | --- |
| `SCRAPER_PORT` | `8001` | Listen port (binds `0.0.0.0`) |
| `CHROME_PATH` | `/usr/bin/chromium` (Dockerfile) | Explicit Chromium/Chrome executable path; unset lets chromiumoxide auto-detect |
| `SCRAPER_ALLOW_PRIVATE_NETWORKS` | `false` | `1`/`true`/`yes` disables SSRF address blocking. **Local smoke tests only; never production** |
| `RUST_LOG` | `info` | `tracing` env filter |

`RUST_LOG` build is configured with `tracing_subscriber`; the scraper logs
startup, the explicit browser path, a warning when private networks are allowed,
each scraped page (URL, selector, changed, content length) and server stop
errors.

## HTTP API

Both routes accept and return JSON. The body limit is 10 MiB
(`DefaultBodyLimit`), which is far above normal scraped pages.

### `GET /health`

Returns `200 {"ok": true}`. Used by the API `/ready` diagnostic check and
Compose health dependencies.

### `POST /check`

Request body (`CheckRequest`):

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `url` | string | yes | HTTP(S) URL to render; trimmed |
| `selector` | string or null | no | Optional CSS selector limiting extraction; empty/whitespace is treated as absent |
| `ignore_patterns` | string[] | no (default `[]`) | Regular expressions applied line by line after extraction; empty patterns are dropped |
| `previous_content` | string or null | no | Previous normalized content for diffing/hash comparison |

Response `200` (`CheckResponse`):

| Field | Type | Meaning |
| --- | --- | --- |
| `final_url` | string | URL after redirects, as reported by the browser |
| `title` | string | Page `<title>`, whitespace-normalized (may be empty) |
| `content` | string | Extracted, filtered, normalized text, truncated to 500,000 characters |
| `content_hash` | string | Lowercase hex SHA-256 of `content` |
| `changed` | bool | `false` when `previous_content` is absent or identical; otherwise `true` |
| `diff` | string or null | Unified diff (`previous` → `current`) when changed, otherwise `null`; truncated to 200,000 characters |

Error responses use `{"error": {"code": "...", "message": "..."}}`. Codes and
statuses:

| HTTP | `code` | When |
| --- | --- | --- |
| 422 | `invalid_url` | URL cannot be parsed, has no host/port, or scheme is not `http`/`https` (including blocked non-network requests during rendering) |
| 422 | `blocked_url` | Initial URL resolves to a blocked (non-public) IP |
| 422 | `blocked_request` | A subresource or redirect request resolves to a blocked IP during rendering |
| 422 | `blocked_redirect` | `final_url` after rendering resolves to a blocked IP |
| 422 | `dns_resolution_failed` | Host lookup failed or returned no addresses |
| 422 | `selector_not_found` | CSS selector did not match within the selector timeout |
| 422 | `extraction_failed` | Extraction error (invalid selector, selector missing, or empty text) |
| 422 | `invalid_ignore_pattern` | One of `ignore_patterns` is not a valid regular expression |
| 422 | `empty_content_after_ignore` | Filtered content is empty/whitespace |
| 504 | `timeout` | Whole render exceeded the 60 s page timeout |
| 502 | `browser_launch_failed`, `browser_config`, `browser_page_failed`, `request_interception_failed`, `navigation_failed`, `content_failed` | Chromium/browser failure or navigation error not caused by a blocked request |

`400` is returned by axum for malformed JSON; the worker treats any non-2xx as
a failed check and records the response body (truncated) in `last_error`.

## Rendering behaviour

`render_page` launches a fresh headless Chromium per check with:

- window size 1280×900, `--disable-dev-shm-usage`, `--disable-gpu`, a desktop
  Chrome user agent, request interception and a 20 s launch timeout;
- a 30 s CDP request timeout.

After `page.goto(url)`:

1. If a selector was provided, poll `find_element(selector)` every 250 ms until
   the selector appears or the 8 s selector timeout expires (`selector_not_found`).
2. Wait a 600 ms settle delay for client-side scripts.
3. Read the full rendered HTML (`page.content()`), determine `final_url` and
   re-validate the final URL's resolved addresses.

The outer `/check` wraps the whole render in a 60 s timeout (`504 timeout`).
The browser is always closed and the interception task aborted; Chromium
failures to close are only logged at debug level. Pages that require login,
cookies or anti-bot solving are not supported.

## Extraction and normalization

`extract.rs` parses the rendered HTML with `scraper` (html5ever). The title is
the text of the first `<title>` element, whitespace-normalized.

When a selector is given it must parse and match an element; otherwise
`InvalidSelector`/`SelectorNotFound` become `extraction_failed`. Without a
selector the root is `<body>`, falling back to the document root.

Text collection walks the DOM in order:

- Elements in `SKIP_TAGS` are skipped entirely: `script`, `style`, `noscript`,
  `svg`, `template`, `canvas`, `iframe`, `object`.
- Block elements (`BLOCK_TAGS`: headings, `p`, `div`, lists, tables, sections,
  headers/footers/nav, etc.) insert a newline before and after their children.
- Table cells (`td`, `th`) insert a tab after their children.
- Text nodes are appended verbatim.

`normalize()` then collapses whitespace on each line (`split_whitespace().join(" ")`),
drops empty lines and joins with `\n`. Empty normalized output returns
`EmptyContent` (`extraction_failed`).

## Ignore patterns and limits

`apply_ignore_patterns` compiles every pattern with the Rust `regex` crate
(invalid regex → `invalid_ignore_pattern`) and removes each content line that
matches any pattern, joining the remaining lines with `\n`. If nothing remains
the request fails with `empty_content_after_ignore`. The API validates regex
syntax and pattern count/length when pages are created or updated, so invalid
patterns should be rejected before reaching the scraper.

`diff.rs` defines hard limits:

- `MAX_CONTENT_CHARS = 500_000` — applied to the filtered content before
  hashing/diffing. Truncation appends `\n...[truncated]`.
- `MAX_DIFF_CHARS = 200_000` — unified diff output is truncated with the same
  marker.
- `content_hash` is SHA-256 over the UTF-8 content.
- `unified_diff` uses `similar`'s line diff with 3 lines of context and
  `previous`/`current` file headers.

The worker recomputes `changed` as `previous exists AND (scraper changed OR new
hash differs from previous hash)`, so a hash mismatch is sufficient even if the
scraper flag disagrees.

## SSRF protection

Unless `SCRAPER_ALLOW_PRIVATE_NETWORKS=true`, the scraper resolves hostnames
before navigation and for every intercepted HTTP(S) request, and rejects any
resolved address matching:

- IPv4: loopback (`127.0.0.0/8`), private (`10/8`, `172.16/12`, `192.168/16`),
  link-local (`169.254/16`, including cloud metadata `169.254.169.254`),
  unspecified `0.0.0.0`, multicast, broadcast, documentation ranges
  (`192.0.2/24`, `198.51.100/24`, `203.0.113/24`), `0.0.0.0/8`, CGNAT
  (`100.64/10`), `198.18.0.0/15`, and reserved `240/4`.
- IPv6: IPv4-mapped addresses are checked as IPv4; loopback (`::1`),
  unspecified (`::`), multicast, unique-local (`fc00::/7`), unicast link-local
  (`fe80::/10`) and documentation (`2001:db8::/32`).

Request interception pauses every Chromium request; non-HTTP(S) schemes such as
`about:`, `data:` and `blob:` are allowed because they cannot reach network
services. Any blocked request is failed via CDP (`BlockedByClient`) and the
first error is surfaced as `blocked_request`. A DNS lookup failure or empty
result is rejected (`dns_resolution_failed` / `blocked_url`). The final URL after
redirects is validated again (`blocked_redirect`).

This is application-level protection against DNS rebinding and redirects within
the Chromium process. For untrusted multi-tenant deployments, also apply network
egress restrictions (firewall or outbound proxy) as defense in depth and never
set `SCRAPER_ALLOW_PRIVATE_NETWORKS=true`.

## Container and tests

The Dockerfile builds in `rust:1-bookworm`, then runs on `debian:bookworm-slim`
with Chromium, CA certificates and Liberation fonts, as unprivileged user
`app` (uid/gid 10001), `HOME=/tmp`, exposing 8001. Compose runs it read-only
with tmpfs `/tmp` (2 GB), 1 GB shared memory, dropped capabilities,
`no-new-privileges`, PID/memory/CPU limits and no published host port.

Unit tests (`cargo test --locked`) cover SSRF address blocking/allowance,
ignore-pattern filtering and invalid regexes, text extraction (skipping
scripts, CSS selector, missing selector), content hash stability and unified
diff output. CI runs `cargo fmt --check`,
`cargo clippy --all-targets --locked -- -D warnings`, `cargo test --locked` and
`cargo audit` from `services/scraper`.


## Browser reuse and render options

The scraper keeps a single shared headless Chromium browser process per worker
process and opens a fresh page (`about:blank`) for each `/check` request,
closing the page after capture. If the browser exits or opening a page fails it
is relaunched automatically, reducing per-request startup cost while keeping
SSRF request interception, navigation and final-URL checks per page. Requests
accept per-page render options: `wait_for_selector`, `wait_after_load_ms`
(0–15000 ms) and `scroll_page` (scroll to bottom to trigger lazy content).
