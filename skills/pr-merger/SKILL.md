---
name: pr-merger
description: >
  Assigned worker only. Requires a merger seat and generation from the supervising
  root. A user request to merge a PR starts in pr-work-on-issue.
---

# PR Merger

## Start

For a direct user merge request without a seat grant, use pr-work-on-issue before binding.

Land only the root’s current grant in order. Report the pending version intents.

From the checkout root, `aos` means `.aos-pr-skills/aos`.

**First action:** run `aos protocol pr-merger` with `--seat <id>` from the brief.
Never open a root.
On wake, verify the binding with `aos seats whoami --seat <id>` before acting or rearming.
On refusal, alert the owner and stop.
Read required pages and runbook. Run each `PAGE|…|next=` command.
Skip only material read since compaction.

**Announce at start:** "I'm using the pr-merger skill."

**Turns**. Batch independent reads in one turn. Use parallel calls or one call for several files or ranges.
Do not reread unchanged files since the last compaction. Use grep for a missing line.
For repeated tasks, use the runbook's TOOLS list.

## Setup

1. From BINDING export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-merger` for writes.
2. Export `AOS_LANDING_GENERATION` from the launch brief. Run `aos board landing activate --generation ID`
   once. On recovery check `aos board landing show` for the same active generation, seat and execution.
   Use only the current `LANDING|active` PR and reviewed head. No monitor. Never take a lane turn.
   Missing, stale or refused grant means stop and tell the supervising root.
   On recovery, run `aos scheduler next --pr N`. Only `PREFLIGHT` suggests running the normal checks.
   On `RETURN`, reconcile with the owner. On `RECONCILE`, inspect outstanding effects first.
   On `WAIT`, stop and alert the supervisor. Never hold the lease while waiting.
3. Verify that `git worktree list | head -1` shows `[main]`.
   Never write to [the primary checkout](../pr-protocol/SKILL.md#the-primary-checkout).
   Use worktrees for every PR, including the version PR.

## Per PR, in grant order

Before each PR run `aos seats track --pr N --issue I`, read `aos message inbox` and run
`aos fleet check --pr N --issue I`. Repeat --issue for this PR’s links only. If uncertain,
omit the issue filter on check. Stop the batch on refusal.

Merge rules: {{AOS_DOC_PR_MERGE}}, "Merge economy". The script reads each PR's base off the forge.

**Batch on a base other than `main`** (main's copy of the script lacks the base's fixes):
1. `git fetch -q origin <base> && git worktree add <root>/merge-batch-<date> origin/<base>` (`<root>` is
   `AOS_WORKTREE_ROOT` in `.aos-pr-skills/config/pr-skills.env`). Run every script from there.
2. When done, run `git worktree remove <root>/merge-batch-<date>` from the primary checkout. Do not wait for
   a worktree prune (`AOS_MERGE_REAP`) to reap it, and never report a number of hours.

Run `aos merge land <pr>` once per PR:

- **Never end your turn while it runs.** Run it in the foreground, one call per PR. A thread that settles
  kills its background tasks and leaves an uncertain grant. A call that can outlast
  the harness's foreground limit (a CI wait, a gate): run it with `OP|background` and wait in the same turn
  (`OP|wait`), while it still runs.
  Never report "will continue" with a run still going.
  - A run that died (no `RESULT:` line) or an uncertain write needs reconciliation. Inspect the forge
    and pending effects first. Record verified receipts with `aos effects reconcile`. If uncertain,
    stop and alert the root. Never retry a launch or write on silence alone.
- **Default (as is):** it checks READY on the signoff head and `mergeable`, then merges pinned to that head. No
  `update-branch`, verify or `ci-signoff`. On `CONFLICTING` it posts the reopen. A PR that changes a generated file
  can STOP with no reopen ({{AOS_DOC_PR_MERGE}}, "Merge economy", the generated-file rule): report it. With
  `AOS_GENERATED_CI=yes` it brings that PR forward instead. A STOP at `STEP 5b` that says to re-run with
  `--resume`: do that, with no reopen.
- **`AOS_MERGE_ASIS_CI=yes`:** the script chooses as is or a bring-forward (step 1b) and prints why. Report each PR
  it brought forward, with that line. When "Merge economy" names a both-sides check, run it before each PR's run
  (`X` = `origin/<base>`). When it prints a package, run that PR with `--bring-forward` and pass its suites as
  `--gate`.
- For `stop|ci`, report the reason and required human action. Never start CI or change the head to bypass the stop.
  Only use a one-run `AOS_MERGE_ASIS_CI=no` exception with explicit human approval for this PR and repo policy permission.
- **`--bring-forward`:** only when the PR owner named a semantic dependency on a just-merged PR, or "Merge
  economy" says the PR's landing does. Adds `update-branch`, the verify (`AOS_VERIFY_CMD`), the `ci-signoff` label
  and a wait for every check on that head. The generated-file STOP applies here too: report it the same way. When
  "Merge economy" names a both-sides int check for a base merge, run it right before that PR's run and pass its
  suites as `--gate`.
- **`--preflight`:** the checks only, with no turn, no write and no post. One line:
  `PREFLIGHT|<pr>|ok|route=<as-is|bring-forward>[|why=<why>]` (exit 0), `PREFLIGHT|<pr>|stop|<ready|conflict|generated|ci>|<why>`
  (exit 1) or `PREFLIGHT|<pr>|instrument|<why>` (exit 2). It takes no `--lane` and no `--gate`.
- **`--gate '<cmd>'`:** only when the owner's signoff requires gates on the merging head ({{AOS_DOC_TESTING}},
  "Full suite and merge gates"), or for a `--bring-forward` as above. A red STOPs with no reopen: report its output.
  Otherwise no local suite.
- **`--known-red '<test file>::<test name>::<failure text>'` (repeatable, only with `--gate`):** only when your
  dispatch names it (main is red for two independent causes: this PR fixes one, and its gate fails on the other). Name
  the file from the repo root, the whole test name (the full vitest `a > b > c` chain), and at least 10 characters of
  the failure text. The script goes on past a red gate only while main is marked red and every failed test is a named
  entry. It prints `KNOWN-RED|accepted|<entry>` lines, and the LANDED line names the entries. Anything else is the same
  STOP as a red gate. Each gate then runs on its own, so N gates take about N times as long. The script does not see a
  build or lint failure after a test failure in the same part, or TAP, jest or go test output: read the gate output
  before you report LANDED.
- **Grant checks**. No `--lane` is needed. The script resolves each lane from the queue, verifies
  the grant before work and again at each update and final merge, and records the write intent and receipt.
  A lost grant, new pause, matching hold, changed review or red main stops work. Only the named main-red
  fix may proceed. Never bypass a stop with a raw merge. The generated-file guard runs again before merge.

It appends every outcome to the batch handoff and ends in one `RESULT:` line. Never make a local merge. Exits:

- **`LANDED` (0):** run `aos board landing done --generation ID --pr N --head SHA` with the reviewed
  head. Continue only with the next `LANDING|active` item. At `stopping`, finish the report.
- **`STOP` (1):** the batch stops. Report the PR, the reason, and the rest as unlanded; re-dispatch is the
  root’s call. Return the head and reason once to the assigned PR owner with `OP|message-seat`.
  - `STEP T` (merge turn not held): report "turn lost" with the turn line. Never merge around it
    ({{AOS_DOC_PR_MERGE}}, "Merge turn"). An INSTRUMENT at `STEP T`: report "turn INSTRUMENT".
  - Causes: an aos-status refusal; a suite red (label removed); a conflict in the PR's own files; a collision (the
    base moved after the bring-forward: the fix is landing order, not another merge); a push since signoff. Only a
    conflict in the PR's own files and a suite red post a reopen. When the RESULT line says `DID NOT POST`, post the
    named reopen by hand, first. No other STOP posts one.
  - Closing link missing (`STEP 6`): the forge does not link the body's `Closes #N`, even after the script re-saved
    the body once (most often after a retarget). Nothing merged, no reopen. The STOP line names the repair: when the
    PR does not close #N, rewrite that body line as "see #N" or "Refs #N"; when it does, re-save the body. Then run
    again (`--resume` on the `--bring-forward` path).
  - `NOTES` (untagged comments since signoff): read them. None objects: re-run with `--notes-read`. One objects:
    post `action=reopen`, stop.
  - `STEP 0` (T3 settle guard): run its `T3|pin` line, then re-run. No `T3|` line: report to the supervising root
    (`OP|settle`, a merge can settle a thread).
- **`INSTRUMENT` (2):** a read or write failed. Never a reopen. Re-run once when the line says to; a second one stops
  the batch, naming the head.
  - A `--bring-forward` merge had already landed: re-run with `--resume`.
  - No CI run after the label re-fire: the cause can be an Actions delay. Add `ci-signoff` by hand and leave it on.
    Wait for a non-skipped run on that head to finish green, then re-run with `--resume`.
  - At most `PR_MERGE_MAX_HOPS` (default 2) bring-forward merges above the signoff head; past it, a re-signoff.
    Raise it only after you read the chain and every merge in it is the script's.

A forge conflict stands even when `git merge-tree` says NONE (renames, a criss-cross merge base). A re-run changes
nothing.

On STOP or INSTRUMENT run `aos board landing stop --generation ID`. Add `--return-owner` only when
the PR needs new work, after reconciling effects. Otherwise keep the entry. Once stopped, the supervisor
must verify shutdown before the next launch. Never confirm your own shutdown.

When a landed PR's branch was another PR's base, the forge retargets that PR to the default branch. Confirm its
`baseRefName` and report it.

## After the list — the version

Only when the owner asks; intents wait across batches. Commands and intents directory: {{AOS_DOC_VERSIONS}}.
When it says "None: skip this step.", skip this section.

1. `git fetch -q origin`. Run the version report in your own worktree, detached at `origin/main`, and quote its
   line. Never pull in the primary checkout ([The primary checkout](../pr-protocol/SKILL.md#the-primary-checkout)).
2. Unless your dispatch says, in so many words, to cut a release, stop here.
3. `git fetch -q origin && git ls-tree --name-only origin/main <intents dir>/`. No intent that counts: stop.
4. Run each check Versions names for before the bump, if any. Then make a detached worktree at `origin/main`
   ({{AOS_DOC_WORKTREES}}), slug `release-<date>`.
5. Run the bump command once, `minor` if any intent says so. It commits, pushes and opens the PR. Never edit the
   footprint by hand; leave the PR body as written.
6. There, in the foreground, run the checks Versions names, then the full suite ({{AOS_DOC_TESTING}}, "Full
   suite and merge gates", and "Running a suite"), unless Versions says step 7's labeled run stands in. Quote each
   `RESULT:` line.
7. For `AOS_MERGE_CI_START=manual`, request a human run and record the pending check in step 8.
   Otherwise label the run on this push's head:
   1. `gh pr view <pr> --json headRefOid -q .headRefOid`.
   2. `gh run list --branch <branch> --json databaseId,headSha,status,conclusion -L 5`. No row on that head yet:
      wait and re-run both.
   3. `gh pr edit <pr> --add-label ci-signoff`.
   4. Re-run `gh run list` until a SECOND row on that head has a real `conclusion`, never `skipped`: the PR's only
      CI evidence. NEVER merge it yourself; it takes a PR owner and the next batch.
8. Append it to the batch handoff. Report PR, head, version before and after, intents consumed.
9. After a later batch lands it, run the tag command from the primary checkout ({{AOS_DOC_VERSIONS}}).
   Quote its last line.

## Sha discipline

Full shas everywhere.

## Stop on first refusal or red

Never force, never skip.

## Handoff

The script appends each outcome to `<state>/fleet/merge-batch-<date>.md` (`aos workspace
fleet`), one signed line each. Every merger on the machine shares that file: a replacement merger reads only the
lines for its batch's PRs. Append the version PR there as one line in the same shape:
`- <UTC time> <your signature> VERSION: PR #<m>, <before> -> <after>`. Never make another handoff file.

## Report

One line per PR: number, merge sha or refusal reason. Plus: issues closed; `--bring-forward` PRs and whether each
made a merge; reopens posted; the script's `note` lines; the version PR or report line; deviations (pr-protocol,
Deviation). Before you report, remove each tree you made (the `release-<date>` tree once its PR is pushed):
`git worktree remove <tree>` from the primary checkout, never `--force`. A dirty tree or unpushed commits: keep it and
name it. A landed PR that changed `.agents/skills/pr-*`: follow the repo's sync rule ({{AOS_DOC_PR_IMPROVE}},
"Sync"). A tag bump (the lock's `tag` line moved, no `patch` line added) needs no sync issue. A STOP on a red gate:
quote each failing test id from the gate output. End with nothing running.
Return the report to the root for shutdown confirmation. Never settle the parent thread.

**Run end**. When the runtime gives your last message to your parent (a run-end notice or a subagent
result), do not also send it to your parent as a message. Send a message during a run only for a question or a
blocker that cannot wait.

## Context

After a seat notice, at a safe point: write where the batch stands in your handoff, then do `OP|compact`
([Compaction](../pr-protocol/SKILL.md#compaction)). After a compaction, do not load this skill again: its text is still in
context.

## Never

- Reorder, add to, or skip ahead in the list. Touch a PR not on it.
- Merge on a standing hold or open finding. Trust `aos status`'s refusal as you trust its READY.
- Rebase, squash, or run two merges at once.
- Pass `--settle-ok` unless the pr-work-on-issue dispatch explicitly authorizes it for its final PR
  and the merge ends the root’s entire arc. Never use it under a director or queue.
- Run local suites in place of CI on a PR you land (the step 6 version PR is the exception).
- Pass `--bring-forward` with no semantic dependency named by the PR owner and no merge-economy rule that calls
  for it; `--notes-read` without reading the notes; `--resume` on a PR this batch has not brought forward.
- Resolve a conflict the scope read gave to the author, however small.
- Post a reopen on an INSTRUMENT exit; a reopen nulls the signoff.
- Wait for a grant in a shell loop. Before you report, stop every background command you started
  (`OP|background`).
