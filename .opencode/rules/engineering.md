# Engineering Workflow Rules

These rules apply to every agent in the DiffMind repository unless a more
specific nested `AGENTS.md` overrides them.

## Before editing

1. Read the root `AGENTS.md` and the nearest nested `AGENTS.md` for the area.
2. Run `git status --short` and inspect existing changes. Treat pre-existing
   modifications and untracked files as the user's work.
3. If `.codegraph/` exists, use CodeGraph (`codegraph_explore` or
   `codegraph explore "<query>"`) before broad grep/read loops. Otherwise use
   targeted search and read the relevant implementation plus its tests.
4. For multi-file, behavior-changing, or ambiguous tasks, form a short plan and
   identify the impacted layers: shared model/migration, API, worker/bot,
   frontend, scraper, deployment/env, tests, docs.

## While implementing

- Prefer the smallest cohesive diff that solves the task. Match surrounding
  style, naming, error shapes, logging and component patterns. Do not do
  unrelated cleanup or reformatting.
- Preserve public contracts unless the task explicitly changes them. If a
  contract changes, update every consumer and its tests.
- Add or update tests for every behavior change and bug fix. Do not weaken,
  delete, or skip tests to make a run pass.
- Do not add dependencies or edit lockfiles unless required; if required,
  explain why and run the matching audit check.
- Never suppress lint/type errors without a specific, minimal, reasoned
  suppression. Never hide a real failure behind a broad catch or fallback.
- Do not read or modify real `.env` / `.env.prod` files. Configuration changes
  go in `.env.example`, `.env.prod.example`, settings modules, Compose files and
  README where relevant.
- Do not commit, push, reset, clean, or rewrite git history unless the user
  explicitly asks.

## Verification and definition of done

A change is done only when:

1. The implementation satisfies the request and preserves unrelated behavior.
2. Tests cover the new/changed behavior (or the change is docs/config-only).
3. The checks covering every touched area pass, or any inability to run them is
   explicitly reported with the reason and the exact command that was skipped.
4. A self-review of the final diff reveals no debug leftovers, unintended files,
   secrets, dead code or unrelated edits.

Use `./.opencode/scripts/verify.sh` (auto-detect) or targeted flags
(`--backend`, `--rust`, `--frontend`, `--all`). For auth, session, input
validation, internal API, outbox, rate-limit or scraper URL changes, also apply
`.opencode/rules/security.md` and consider the `security-reviewer` subagent.

If integration tests need PostgreSQL/Redis and they are not running, either
start them with the dev Compose file (and report that you did) or report the
tests as SKIPPED with the reason. Never describe skipped tests as passed.

## Final response format

Keep the final answer clear and concise:

- **Summary** — what changed and why, with file paths.
- **Verification** — exact commands run and their results (PASS/FAIL/SKIP); if
  relevant, mention reviewer findings and their resolution.
- **Notes** — unrun checks, residual risks, migration/env/deployment follow-ups,
  or anything the user must do manually.

Do not claim a check passed unless you saw its successful output. Do not dump
full logs unless the user asks; include the failing excerpt when something fails.
