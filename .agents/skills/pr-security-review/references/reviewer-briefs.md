# The lead, and the slices

## The lead

The director starts one lead seat (pr-director `references/seats.md`, "Security review"): a child seat in a
worktree of its own, on the seat on the `PICK|` line that `../pr-protocol/scripts/aos-models.py pick security-lead`
prints, with exactly its fields. `NOTE|` and `GAP|` go as the runbook says (`../pr-protocol/references/models.md`).
It never chooses a model. The brief:

> Use the pr-security-review skill as the security lead for issue #<n>.
> Director thread: <the director's thread id>. Review <scope> at
> origin/main `<sha>` (pin it). Weight <what landed since the last
> report>. Model: <model>, effort <effort>. No code changes; never call
> a live deployment. Open the report PR, then send me
> "SECURITY REVIEW DONE: PR #<m>, <n> findings (c/h/m/l/i)" and stop.

## Slices (one read per slice and `PICK|` line, read-only, all at once)

Every brief starts with:

> You review one slice of a security review (issue #<n>) of <the
> system, in the words of `docs/agents/pr-security.md`, "The system">.
> Read-only: change no files, post nothing.
> Work in the current directory (commit `<sha>`). Do not change branch,
> edit a file, call a live deployment, run tests, start subagents,
> or read `<state>/security-review/`. Read first: `AGENTS.md`, the named
> contract-doc sections, the named specs. Code search: <the line from
> `docs/agents/pr-security.md`, "Code search">. Every finding needs a
> concrete path (who, what they send, what they get) and code you read
> end to end; drop or mark "unconfirmed" the rest. An accepted residual
> in the contract docs is not a finding unless the code is weaker; a doc
> promise the code breaks is one. Return at most 1200 words: findings
> (title, severity, service, file:line, path, short evidence, fix,
> confidence), then "checked and sound" with file:line, then what you did
> not reach.

Then the slice and its checklist sections (`docs/agents/pr-security.md`, "Slices" and "Checklist").

## Cost

Each slice runs once per model `pick security-slice` prints. A weekly review can drop each slice whose code did not
change (`git log <last sha>..HEAD -- <paths>` is empty) and re-check only its open findings.
