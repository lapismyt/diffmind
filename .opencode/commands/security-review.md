---
description: Security-review current changes touching auth, validation, internal APIs or SSRF
agent: security-reviewer
subagent: true
---

Perform a read-only security review of the current changes in DiffMind using
`.opencode/rules/security.md` and the `security-review` skill. Focus on the
security-sensitive scope in the diff, verify tests cover the security
properties, and report severity-ordered findings with `path:line`, failure
scenario and remediation. Do not edit files.

Optional scope/arguments: $ARGUMENTS
