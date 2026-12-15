---
name: pr-work-on-issue
description: >
  Use when told to work on, fix, implement or pick up a GitHub issue, to
  take an issue through review and merge, or to fix a bug or build a
  feature that has no issue yet.
---

# PR Work on Issue

## Overview

The entry seat for one issue: pick a mode, then run `pr-coordinator` (Land) or `pr-implementer` (Build).

**First action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-work-on-issue` with `--seat <id>` from the brief.
For a deliberate new root only, use `--new --model <model> --effort <effort>`. On a wake verify the binding
with `aos_seats.py whoami --seat <id>` before acting or rearming. On refusal, stop and alert the owner.
Read the loader output: your
required reads and your runbook (#75, #145). On a `PAGE|…|next=` line, run the next command. Skip it only
when you read them since your last compaction. Scripts: `../pr-protocol/scripts/`.

Use the BINDING line. Export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-work-on-issue` for writes (#168).
Assign each role you run here as a child with `--issue <n>`. Load that child with its own seat.
Switch all three identity fields together on each role change. Restore your own before assigning another role.

**Time** (#103). Do not call `date` for the time: read the newest `TIME|<UTC time>` line of your `pr-sweep.sh`
monitor. If it is older than the decision needs (a `--poll` tick with no change prints nothing), run `pr-sweep.sh
--pr <pr>` again with its own `AOS_SWEEP_STATE` file, still without `date`.

**Announce at start:** "I'm using the pr-work-on-issue skill."

**Turns** (#117). Batch independent reads in one turn: parallel tool calls, or one call that reads several files
or ranges. Do not read a file again when it has not changed since your last compaction: keep what you need, or
grep the one line. When a task repeats, use a tool from your runbook's TOOLS list.

## Ask first

1. Pick the mode:
   - "implement and land", "fix and land" or "build and land", on one issue: **Build, then land**.
   - "land", "merge", "ship" or "through review": **Land**.
   - "stop at the PR", "build only", "just implement", or a dispatched seat: **Build**.
   - Neither: ask once, first, and wait: "Build only (stop at a ready PR), or land it (review and merge)?"
2. No issue? File one ({{AOS_DOC_ISSUE_TRACKER}}) with the user's words as its body.

## Land

1. Run `../pr-protocol/scripts/board.py show`. With `live=yes`, send the director "land #<n>"
   (`../pr-protocol/references/active-board.md`, "Finding the director"), tell the user, and stop. In **Build, then
   land**, run Build steps 1 to 8, send the director the PR to adopt, then do `OP|settle` on your own thread.
2. Assign `pr-coordinator` with `--issue <n>`. Load its seat with this issue as its queue (its handoff: pr-coordinator, "Handoff", an issue queue).
   Run its Setup with no monitor yet, then its Stage 1. In **Build, then land**, skip Stage 1: run Build first
   (steps 1 to 8), then come back here with that PR, and restore the coordinator binding.
3. Arm one monitor on this issue's PRs:
   `AOS_SWEEP_STATE="$(../pr-protocol/scripts/aos-workspace.sh fleet)/sweep-issue-<n>.state"
   ../pr-protocol/scripts/pr-sweep.sh --poll 300 --pr <pr>`. A split opens another PR: restart with one more
   `--pr`, same state file. Run it with `OP|background`; on `WATCH-END|rearm`, arm it again as that section says. To wait on it:
   `OP|wait`.
4. Route with Stage 2. Run Stage 3 at the first `READY`. In **Build, then land**, this seat is the implementer:
   every dispatch to it (a BLOCKS, a conflict STOP, a generated-path reopen) is `pr-implementer`, Fix rounds, run
   here with the implementer seat and its execution exported on each post. Review and merge stay with other seats.
5. On `WATCH-ERROR pr-not-in-sweep:<pr>`, run `gh pr view <pr> --json state`:
   - `OPEN`: restart with `AOS_SWEEP_MAX_PRS` above the open PR count.
   - `CLOSED`: read its last comment and tell the user why.
   - `MERGED` or `CLOSED` with another of the issue's PRs open: restart without that `--pr`. None open: step 6.
6. Stand down: stop the monitor, then follow the coordinator's Handoff (it ends with `OP|settle`).

## Build

1. Keep the `pr-work-on-issue` binding through the claim. Run `aos_seats.py track --issue <n>`,
   read `aos-message.py inbox` and run `aos-fleet.py check --issue <n>` (#189). Stop on refusal.
2. Run `../pr-protocol/scripts/board.py show`. With `live=yes`, end your last answer with
   `followups: #n, #m`, `followups: none`, or one `followups:` line per follow-up with no issue yet
   (`../pr-protocol/references/active-board.md`, "Finding the director").
3. Run `../pr-protocol/scripts/issue-brief.sh <n>`.
4. Check every claim in it against the code. Wrong: say so on the issue and stop. A decision only the user can make:
   ask in one paragraph. Any other decision: make it, and state the assumption in the PR body.
5. Claim: `../pr-protocol/scripts/aos-claim-issue.py <n> --branch issue/<n>-<slug>` (`--refs` if the issue outlives
   the PR). Non-zero exit: `../pr-protocol/references/tags.md`, "Issue claims". Link the `LINK|` URL to this
   thread: `OP|link-pr` (UNSUPPORTED: skip it).
6. Cut your worktree on `issue/<n>-<slug>` with no `--base` ({{AOS_DOC_WORKTREES}}).
7. Track the draft with `aos_seats.py track --pr <pr>`. Assign a separate `pr-implementer` seat with
   `--pr <pr> --issue <n>`. Load it with --seat and export its binding. Follow its Build steps 2 to 4,
   its Handoff after every push, and its Never list. First
   push: `git push -u origin issue/<n>-<slug>`.
8. Write the PR body under the claim's `Closes #<n>` (or `Refs`) line: every changed file, what you verified and
   assumed. Closing keyword on that line only (pr-implementer, Build step 5). Run `gh pr ready <pr>`, then
   `../pr-protocol/scripts/check-closing-intent.sh <pr> --expect '<n>'` (no `--expect` when the body only `Refs`).
9. A part a subagent builds later gets its own linked draft before an earlier part lands:
   `aos-claim-issue.py <n> --branch <name> --refs`.

Report one line (PR, head oid, each check's result line). A dispatched seat stops here. Otherwise ask: "PR #N is
ready. Hold it through independent review (default), or stand down?"

- **Hold**, or no answer:
  1. With `live=yes`, send the director the PR to adopt. Otherwise tell the user a review owner must claim it
     (`pr-review-owner`).
  2. Watch the PR (`OP|watch-pr`). This replaces `pr-implementer`'s "Arm no
     monitor".
  3. On each finding, run `pr-implementer`, Fix rounds.
  4. At signoff, stop the watch and report; the merge is the user's or a coordinator's. Then do `OP|settle` on
     your own thread.
- **Stand down**: write the handoff (`pr-implementer`, Handoff). Then do `OP|settle` on your own thread.

## Context

After a seat notice, at a safe point: append to the handoff of the role you run, then do `OP|compact`
(pr-protocol SKILL.md, "Compaction").

## Never

- Close the issue yourself when the PR says `Closes`.
- Watch or route a PR that is not this issue's.
- Start a second coordinator beside a live director.
