---
name: Frontend Change
description: Implement and verify React + TypeScript changes in the DiffMind frontend, sync API contracts, follow UI/accessibility conventions and update Playwright E2E coverage
---

# Frontend Change Workflow

Use for any change under `frontend/` (source, styles, config or E2E). Read
`AGENTS.md` and `frontend/AGENTS.md` first.

## 1. Orient

- Run `git status --short`; preserve unrelated changes (the tree may already
  contain frontend work).
- Inspect the relevant page/component, `frontend/src/api.ts`,
  `frontend/src/types.ts` and `frontend/src/styles.css`.
- If the backend contract changes, read the FastAPI router/model on the backend
  side so types, validation messages and status codes match.
- Use CodeGraph if `.graph`/`.codegraph` exists; otherwise targeted search.

## 2. Implement

- Call the API through `api<T>(path, options)` in `src/api.ts`; do not add a
  second fetch/auth layer. Keep access tokens in memory only, refresh handling
  intact, and `NO_REFRESH_PATHS` correct for auth endpoints.
- Update `src/types.ts` when request/response shapes change and update all
  callers; avoid `any` and type casts that hide mismatches.
- Gate optional features via `useFeatures()` (fail-closed); do not assume
  Telegram/AI/search/password-reset is configured.
- Use existing UI primitives (`Dialog` instead of native dialogs, `Toast`,
  `PasswordInput`, `TagPicker`, icons, CSS variables/classes in
  `styles.css`). Preserve accessible labels/roles, keyboard/focus behavior,
  `type="button"` on non-submit buttons, and loading/empty/error states.
- Do not persist tokens or secrets in storage/cookies/URLs; do not use
  `dangerouslySetInnerHTML` with user content.
- Keep dependencies unchanged unless required and justified.

## 3. Verify

```bash
cd frontend
npm run build          # tsc -b && vite build (strict type/build check)
npm audit --audit-level=high   # if dependencies/lockfile or when doing a full check
```

Or from repo root: `./.opencode/scripts/verify.sh --frontend` (runs build, and
audit with `--audit`).

E2E (only when a user flow changes or the task asks for it; slow, needs Docker
and Chromium):

```bash
./.opencode/scripts/e2e.sh                    # all specs
./.opencode/scripts/e2e.sh e2e/ux.spec.ts     # one spec (extra args pass to Playwright)
```

The script runs an isolated Compose project (`diffmind-e2e`) with the `mail`
profile and required email/reset flags, so it does not modify the user's `.env`
or the default dev stack/volumes. Use existing helpers in
`frontend/e2e/helpers.ts` and accessible selectors. If Docker/Chromium is not
available, report E2E as SKIPPED with the reason.

## 4. Finish

Report changed files, exact build/test results, any E2E gaps and residual risks.
For significant UI changes, ask `reviewer` to check for regressions and
accessibility/API-contract issues. Do not commit/push unless asked.
