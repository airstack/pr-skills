---
name: pr-implementer
description: >
  Use when you are the implementer for an assigned PR in the PR fleet —
  building to its draft scope, pushing commits, marking it ready for review,
  or answering review findings on your own PR thread.
---

# PR Implementer

## Overview

Build one PR to its draft scope, mark it ready, and stop. Each fix round is a fresh turn: your dispatcher wakes you
with finding ids; read the findings on the forge.

**First action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-implementer` and read each file it lists, whole,
with your Read tool: pr-protocol's SKILL.md, your role's references and your runbook (#75). Skip it only when
you read them whole since your last compaction. Scripts: `../pr-protocol/scripts/`.

**Announce at start:** "I'm using the pr-implementer skill."

**Turns** (#117). Batch independent reads in one turn: parallel tool calls, or one call that reads several files
or ranges. Do not read a file again when it has not changed since your last compaction: keep what you need, or
grep the one line. When a task repeats, use a tool from your runbook's TOOLS list.

## Setup

1. Mint the signature `<id>[pr-implementer|<model>:<effort>]@<machine>`. Export `AOS_AGENT` and
   `AOS_SKILL=pr-implementer` only in a shell call that posts or writes. Under T3, record them once now
   (`../pr-protocol/scripts/aos_seats.py identity set '<signature>' pr-implementer`) and leave them out of reads; with
   no T3, export them in every fleet command (pr-protocol SKILL.md, "Script lines", "Identity", #118).
2. Arm no monitor: a monitor holds your hand-back until it ends.
3. One PR at a time.

## Build

1. Read the draft PR's body and thread once.
2. Check every claim in the body against the code. Also `grep -rl <term>` ALL the specs ({{AOS_DOC_DOMAIN}},
   "The design record") for one the change would contradict.
3. Build on the PR's branch. Put a new test in the cheapest tier that catches the bug ({{AOS_DOC_TESTING}},
   "Test tiers"). When a linked issue has a `From: <file>` line ({{AOS_DOC_ISSUE_TRACKER}}, "Backlog
   files"), delete the quoted line from that file in this PR.
4. Run the checks in {{AOS_DOC_TESTING}}, "Checks before a push", in the foreground. Quote each result line.
   Run no more than that section and "Test economy" allow: a whole suite on a push loads every other seat.
   Follow {{AOS_DOC_TESTING}}, "Running a suite" and "Reporting a run", and "Move and rename PRs" when tests
   moved. Never background the full suite. Push each commit once its checks pass: a draft with only its opener commit
   reads `NOSTART` at 45 minutes.
5. Put a closing keyword (`Closes`, `Fixes`, `Resolves`) only on the body's link lines. In prose write "see #<n>",
   never "fix #<n>", "fixes #<n>" or "closes #<n>": the forge reads those as a close.
6. Push the last commit. On that head, run the PR body's `Test plan:` line (`../pr-protocol/SKILL.md`, "The PR
   plan"); quote each result line. No such line: {{AOS_DOC_TESTING}}, "Test economy". Your diff reached a
   higher class than the line says: run the higher plan, and say so in your stop line.
7. Run `../pr-protocol/scripts/check-closing-intent.sh <pr> --expect "<the issues the PR closes>"` and fix what it
   names. Then `gh pr ready`, and Stop.

A decision you cannot make goes in your report as NEEDS_CONTEXT, never on the thread (nobody routes it).

## Fix rounds

Post every act with `../pr-protocol/scripts/aos-tag.sh <pr> <action> --body-file <f>` (`--head`, `--ids`).

1. Post `action=hold` before touching anything.
2. `git switch <the PR's branch>` ("Resumed turns", below).
3. Fix, rerun the Build step 4 checks, and push. A defect this PR's own change caused goes in a separate commit
   that names that change.
4. Post `action=finding-ack` with `ids=` (the forge comment ids you answered) and `head=`.
5. Post `action=hold-clear` with `head=`.

Ack a reviewer's fix commit only after reading its diff; name its sha. Every `head=` is `git rev-parse HEAD`, pasted.

**Resumed turns.** Your last turn ended detached ("Stop"). Before any commit in a resumed turn (a fix round, a
conflict merge, a stack base merge), run `git switch <the PR's branch>`. When git says another worktree holds the
branch, stop and say so: that seat owns the PR.

Never merge another PR's branch into yours, except a stacked PR's own base (before you build, and for a conflict).

**Conflict the merger reopened:** ONE merge commit of the PR's OWN base on top of the signed-off head:

```sh
B=$(gh pr view <pr> --json baseRefName --jq .baseRefName)
git fetch -q origin "$B"
git merge "origin/$B"
```

1. Resolve, `git add <the conflicted paths>` (never `-a`), commit. Nothing else: that shape earns a resolution
   verify instead of a round.
2. When main touched a file this PR renamed, grep the new path for the old name before you commit.
3. In the `hold-clear`, paste every path `git diff-tree --cc --name-only <merge>` prints, marked resolution or
   carried.

## Self-review

Self-review is running the checks; never a review subagent. A subagent may check the PR body's claims before you
build.

## Handoff

After every push and round, append to `$(../pr-protocol/scripts/aos-workspace.sh <pr>)/handoff-pr-implementer.md`:
done, head, next step, open questions.

## Context

After a seat notice (past your role's `compactAt`), compact in place (#71). The same seat takes the next round.
- At ready or the end of a fix round: finish "Stop" first (push, `git switch --detach`). Append to your handoff, do
  `OP|compact` (pr-protocol SKILL.md, "Compaction"), and add `context=<n>k compacted` to your stop line.
  When the hook says it queued `/compact` itself, do not queue a second: append and stop with the same line.
  When the section says this session cannot compact itself, add `context=<n>k not-compacted` instead.
- The compaction could not be queued: add `context=<n>k over-compact-at` instead. A fresh implementer takes the next round.
- Mid-build: push what passes, append to your handoff, then compact.
- A resumed turn after a compaction: read your handoff first, then do what the resume asks. The harness keeps the
  skill text in context: do not load the skill again with your skill loader; work from the text you have. A fresh session
  (`freshSession: true`, or a new session) still loads the skill once.

## Stop

Stop at ready and at the end of every fix round, with nothing running. After the last push of every turn, run
`git switch --detach`, so the next seat can check out the branch. Report one line: PR, head oid, state, each check's
result line; plus one line per deviation (pr-protocol, Deviation).

**Run end** (#103). When the runtime gives your last message to your parent (a run-end notice or a subagent
result), do not also send it to your parent as a message. Send a message during a run only for a question or a
blocker that cannot wait.

Never end a turn on a plan or a "next:" line (#84). Nobody reads it as a wake: no PR or push shows on the sweep,
so the seat sits idle. End a turn only on one of these: a push, an opened or ready PR, a reported blocker
(BLOCKED or NEEDS_CONTEXT), or a named long run with its ETA. You know the next step: do it in this turn.

## Never

- Force-push after the PR opens; it orphans every standing `head=`.
- Ack a finding you have not read to its end.
