---
description: Run change-aware verification and report exact evidence
agent: verifier
subagent: true
---

Verify the current working tree changes in DiffMind.

Read `AGENTS.md` and the relevant nested `AGENTS.md` files, inspect
`git status --short` and the diff, then run `./.opencode/scripts/verify.sh`
(auto-detect) or targeted flags/commands. Do not edit files. Report a clear
PASS/FAIL/SKIP table with exact commands and failing excerpts if any, plus the
remaining unverified risks.

Optional user arguments: $ARGUMENTS
