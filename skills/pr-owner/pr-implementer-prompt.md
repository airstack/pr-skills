# Implementer Dispatch Prompt Template

One per draft PR. Placeholders in [CAPS].

```
Start as a seat (`OP|start-seat`), in its own worktree:
  description: "Implement PR [N]: [title]"
  model: [PICK — REQUIRED: the fields of one `PICK|` line from `pick implementer --pr N`]
  prompt: |
    Use the pr-implementer skill. Load it through the harness's skill tool;
    read [SKILL_FILE] in full only when the harness has none. Follow it
    exactly. One PR: [N].
    [LOADER_LINE]

    Brief: [BRIEF_FILE]   ← the draft PR's scope. Its claims are UNVERIFIED:
    check each against the code (one command per claim).
    Design: [DESIGN — the spec file and the sections this PR builds, or
    "none"]. Do not search other specs.

    Worktree: [DIR]  Branch: [BRANCH]  (exists; push to it, never force)
    Scratch files: a subdirectory named after your agent id in the shared
    session scratchpad ({{AOS_DOC_TESTING}}, "Scratchpad").
    Rate-limit reset last known: [RESET_TIME — UTC, or "unknown"].

    Standing rules:
    - Before `gh pr ready`, merge the PR's own base only when
      {{AOS_DOC_PR_MERGE}}, "Merge economy", says so. A
      stacked PR merges its base first, before it builds: `B=$(gh pr view
      [N] --json baseRefName --jq .baseRefName)`, then `git fetch -q origin
      "$B" && git merge --no-edit "origin/$B"`. Never rebase.
    - Before pushing a guard, grep for the sibling arm and fix it in the same
      commit.

    Run the checks in {{AOS_DOC_TESTING}}, "Checks before a push", with
    [WORKERS] workers ({{AOS_DOC_TESTING}}, "Running a suite"), in the
    foreground, and no whole suite beyond what "Test economy" in that file
    allows. On the final head, run the PR body's `Test plan:` line
    (pr-protocol, "The PR plan"). Start no subagent that inherits this brief or
    your context; research only with a read-only one.

    [CONTEXT: where this fits, dependencies — 2-3 lines max]

    Unclear: ask NOW. While working, report NEEDS_CONTEXT to me, never a
    question on the thread. BLOCKED is a valid report too. A wrong scope is
    action=split-request on the PR, not a bigger build.

    Dispatch no review subagents. Self-review = run the checks and one grep
    per factual claim your diff adds.

    Stop at: PR marked ready, nothing running. Fix rounds come back by
    message with the finding ids. Never end a turn on a plan or a
    "next:" line: do the step (pr-implementer, Stop).
    Report one line: PR, head oid, state, each check's result line verbatim.
```

- [PICK]: `aos models pick implementer --pr <pr>`; start it as the runbook's
  `OP|start-seat` says for that line. A `GAP|` line: hold this dispatch ([Gaps](../pr-protocol/references/models.md#gaps)).
- [BRIEF_FILE]: `aos pr brief <pr>`.
- [DESIGN]: the spec the PR body or its issue names, with its sections.
- [WORKERS]: lower while other seats run suites.
- [RESET_TIME]: the reset fixed at Setup, unchanged until a 429 moves it.
- [SKILL_FILE]: the pr-implementer SKILL.md path on this machine.
- [LOADER_LINE]: the brief's loader line, as your runbook's `OP|start-seat` gives it (`--launched-by pr-owner`).
  Replace `<aos>` with the quoted absolute path to the primary checkout’s `.aos-pr-skills/aos`.
