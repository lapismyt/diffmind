# DiffMind Agent Workflow (`.opencode/`)

This directory configures the project-local OpenCode setup for agents working
on DiffMind. It is designed to be useful with any model/provider; no model or
provider overrides are set here, so your global config remains in effect.

## Map

| Path | Purpose |
| --- | --- |
| `../AGENTS.md` | Root project guide: architecture, commands, non-negotiable rules, change-surface checklist, workflow |
| `../services/AGENTS.md`, `../packages/diffmind_core/AGENTS.md`, `../services/scraper/AGENTS.md`, `../frontend/AGENTS.md`, `../migrations/AGENTS.md`, `../tests/AGENTS.md` | Area-specific guides loaded when those directories are explored |
| `opencode.jsonc` | Project config: permission guardrails and additional rules loaded via `instructions` |
| `rules/engineering.md` | Always-on workflow/definition-of-done rules |
| `rules/security.md` | Always-on security invariants (secrets, sessions, validation, SSRF, etc.) |
| `agents/` | Read-only subagents: `reviewer`, `verifier`, `security-reviewer` |
| `skills/` | On-demand workflows: `backend-change`, `db-migration`, `frontend-change`, `rust-scraper-change`, `security-review`, `verify-changes` |
| `commands/` | Slash commands: `/verify`, `/review`, `/security-review`, `/migrate`, `/e2e` |
| `scripts/verify.sh` | Change-aware verification entrypoint with PASS/FAIL/SKIP summary |
| `scripts/e2e.sh` | Isolated Playwright E2E run (project `diffmind-e2e`, Mailpit profile, own volumes) |

## Usage

- Start normally: OpenCode loads root `AGENTS.md`, `opencode.jsonc` rules,
  `.opencode/skills/`, `.opencode/agents/` and `.opencode/commands/`.
- Before finishing a change, run `/verify` (or
  `./.opencode/scripts/verify.sh`) and `/review` for nontrivial diffs.
- For auth/session/input/SSRF changes, run `/security-review`.
- Create/modify DB migrations with `/migrate` (uses the `db-migration` skill).
- Run E2E only when relevant: `/e2e` or
  `./.opencode/scripts/e2e.sh [spec]`.
- Skills can be loaded explicitly by mentioning `@<skill-id>` (e.g.
  `@backend-change`) or automatically when the description matches the task.

## Permission guardrails

`opencode.jsonc` denies edits to `.env*` files (except `.env.example` /
`.env.prod.example`), `.git/*` and `frontend/dist/*`; asks before reading `.env`
files; denies `git push`, hard resets, `git clean`, `git checkout -- *`,
`docker system prune`; asks before `rm -rf` and `docker compose ... down -v`;
asks for access outside the project (`/tmp/opencode/*` is allowed).

These are project-level rules merged over your global config. Do not weaken them
without reason.

## Validation / maintenance

When changing agent workflow files, verify:

```bash
# Config is valid JSON and matches the published schema (if jsonschema available)
curl -fsSL -A "opencode-schema-check" https://opencode.ai/config.json \
  -o /tmp/opencode-config-schema.json
uvx --with jsonschema python - <<'PY'
import json, jsonschema
schema = json.load(open("/tmp/opencode-config-schema.json"))
config = json.load(open(".opencode/opencode.jsonc"))
jsonschema.validate(config, schema)
print("opencode config schema OK")
PY

# Script syntax
bash -n .opencode/scripts/verify.sh .opencode/scripts/e2e.sh

# OpenCode sees the project agents/commands/config
opencode debug agents
opencode debug config
```

Also run the workflow's own verification:

```bash
./.opencode/scripts/verify.sh --all
```

Keep `AGENTS.md` and this README in sync when adding/removing skills, agents,
commands, scripts or guardrails.
