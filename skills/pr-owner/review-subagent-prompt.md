# Reviewer prompt template

Three blocks. Placeholders in [CAPS]. Contents: Dispatch — round 1 · Cold read — the last round · Resume — every
round after the first.

Replace `<aos>` with the quoted absolute path to the primary checkout’s `.aos-pr-skills/aos`.
Use the current seat ID and plan ID for every read. A read-only request still
requires a private attestation. Copy [MODE] from the plan's `edits=` field.
Use `findings-only` for review-only work. Never widen permission.

Before round 1:

1. Generate [BRIEF_FILE] and [DIFF_FILE] (pr-owner, Stage 2 step 1).
2. Generate [ISSUE_FILE] with `aos issue brief <n>` (`<n>` = the PR's `Closes #N`). Fix rounds
   reuse it.
3. Make [REVIEWER_WORKTREE], one per read: a detached tree `rev-<pr>-r<n>-<k>` at [HEAD_SHA], where `<k>` is the
   read's `PICK|` line (1, 2, …) ({{AOS_DOC_WORKTREES}}). Two reads never share a tree.
4. Fill [SKILL_FILE] with this machine's pr-reviewer SKILL.md path.
5. Fill [PICK]: run `aos models pick review-reader --pr [N]`; for a security read (one
   the PR's `Review depth:` line or {{AOS_DOC_PR_REVIEW}} names a security read), `pick security-reader --pr [N]`
   instead. Start one read per `PICK|`
   line, with its fields, as your runbook's `OP|start-read` says: `pick` gives the default ([The one rule](../pr-protocol/references/models.md#the-one-rule)). Several `PICK|`
   lines: each read gets the same block with its own tree. Only the read on the first `PICK|` line may fix the
   trivial class; every other read's block ends with "Read-only: change no files, post nothing; return a trivial
   defect as a NON-BLOCKING finding." Join their answers and post once. A `GAP|` line: that read waits ("Gaps"), and the round
   is not done until it has run or the owner approves a change.

## Dispatch — round 1

```
Start a read (`OP|start-read`):
  description: "Review PR [N] round [R]"
  route: [PICK — REQUIRED: the fields of one `PICK|` line from step 5's `pick`]
  prompt: |
    Use the pr-reviewer skill.
    Run <aos> protocol pr-reviewer --launched-by pr-owner --seat [SEAT].
    In your detached tree, keep using <aos>.
    Edits: [MODE]. Plan [PLAN_ID]. Attest your result before returning. One round only.
    If the skill loader is unavailable read [SKILL_FILE].

    BIND YOUR WORKTREE FIRST: `cd [REVIEWER_WORKTREE] && git fetch -q origin
    +pull/[N]/head && git checkout -q --detach [HEAD_SHA] && git rev-parse
    HEAD`. A mismatch is a stop.

    PR: [N]   Head: [HEAD_SHA]   Tier: [docs|code]   Round: [R]
    Scope: [FILES OR DIMENSION]
    Brief: [BRIEF_FILE]          ← the PR body and file list
    Issue: [ISSUE_FILE]          ← the closed issue's body and comments, your population
    Diff:  [DIFF_FILE]           ← commits + stat + full diff, your view of the change

    Scratch: a scratchpad subdirectory named after your agent id
    ({{AOS_DOC_TESTING}}, "Scratchpad").

    Read the diff file once; its context lines ARE the changed files. Do not
    re-pull it or crawl the codebase. Look outside it only for a concrete
    named risk (API contract, shared state, lock order): one check per risk,
    named in your report.

    Fix the trivial class only with explicit edit authority (your Minor fixes section). Mutation runs
    through the mutation tool ({{AOS_DOC_TESTING}}, "Coverage").

    Do not post to the PR: return your findings (your Return format); I post
    the verdict. Before you return, remove your tree (your skill, "Remove
    your tree"). Then stay available: I resume you for the fix round.

    Use the assigned seat even in my thread. Export your own AOS_AGENT, AOS_EXECUTION and AOS_SKILL.
```

## Cold read — the last round, when the prescope names one

A fresh dispatch from a new `pick`, never a resume. [DIFF_FILE] from `aos pr review-package <pr>` (no `--since`) at the
last fix round's head; round-1 [ISSUE_FILE]; for each read, its own detached tree `rev-<pr>-cold-<k>` at [HEAD_SHA].

```
Start a read (`OP|start-read`):
  description: "Cold read PR [N]"
  route: [PICK — REQUIRED: the fields of one `PICK|` line from step 5's `pick`]
  prompt: |
    Use the pr-reviewer skill.
    Run <aos> protocol pr-reviewer --launched-by pr-owner --seat [SEAT].
    In your detached tree, keep using <aos>.
    Edits: [MODE]. Plan [PLAN_ID]. Attest your result before returning. One round only.
    If the skill loader is unavailable read [SKILL_FILE].

    BIND YOUR WORKTREE FIRST: `cd [REVIEWER_WORKTREE] && git fetch -q origin
    +pull/[N]/head && git checkout -q --detach [HEAD_SHA] && git rev-parse
    HEAD`. A mismatch is a stop.

    PR: [N]   Head: [HEAD_SHA]   Tier: code   Round: cold read
    Scope: the whole PR
    Brief: [BRIEF_FILE]   Issue: [ISSUE_FILE]   Diff: [DIFF_FILE]

    Cold read. Do not read the PR thread, earlier verdicts or findings.
    Judge correctness, simplicity and elegance as if no one had reviewed it.

    Scratch: a scratchpad subdirectory named after your agent id
    ({{AOS_DOC_TESTING}}, "Scratchpad"). Mutation runs through the
    mutation tool ({{AOS_DOC_TESTING}}, "Coverage").

    Read-only: change no files, post nothing; return a trivial defect as
    a NON-BLOCKING finding. Do not post to the PR. Before you return, remove your tree
    (your skill, "Remove your tree"). Then stay available: I resume you to
    read the fix of a BLOCKS.
```

## Resume — every round after the first

Resume each id the dispatch returned (one per `PICK|` line), each in its own tree; never dispatch again
(exceptions: pr-owner Stage 2 step 3's fresh reader, and Cold read). Reply handling: pr-owner, Stage 2
step 3.

```
Resume the read (`OP|start-read`, resume):
  to: [AGENT_ID from the round-1 dispatch, or the cold-read dispatch for a fix of its BLOCKS]
  summary: "PR [N] round [R]: judge the fix at [HEAD_SHA]"
  message: |
    Edits: [MODE]. Round [R] on PR [N]. New head [HEAD_SHA]. Plan [PLAN_ID], seat [SEAT]. Attest before return.

    MOVE YOUR WORKTREE FIRST: `cd <your worktree> && git fetch -q origin
    +pull/[N]/head && git checkout -q --detach [HEAD_SHA] && git rev-parse
    HEAD`. Tree gone: make it again at [HEAD_SHA]. A mismatch is a stop.
    For fleet commands in that tree, use <aos>. Remove the tree again before you return.

    Package: [DIFF_FILE]  ← the FIX only, [LAST_REVIEWED_HEAD]..[HEAD_SHA].
    Fix-round scope rules: your skill.

    The implementer's answer: [REPORT_OR_ACK_SUMMARY]. Unverified claims;
    check them against the package. A stated rationale never downgrades a
    finding.

    If this package contains a commit YOU pushed, say so and return without
    judging it.

    One round, then return to me and stay available.
```
