---
name: pr-owner
description: >
  Use when assigned one PR, reserved issue set or stack by a director, lane or
  work-on-issue root. Drive implementation, independent review, fixes and handoff.
---

# PR Owner

Manage one assignment to its requested boundary. The implementer writes code.
Independent reviewers read the diff. Only the root grants landing.

From the checkout root, `aos` means `.aos-pr-skills/aos`.

**First action:** run `aos protocol pr-owner` with `--seat <id>` from the brief.
Never open a root.
On wake, verify the binding with `aos seats whoami --seat <id>` before acting or rearming.
On refusal, alert the owner and stop.
Read required pages and runbook. Run each `PAGE|…|next=` command.
Skip only material read since compaction.

**Announce at start:** "I'm using the pr-owner skill."

**Turns**. Batch independent reads in one turn. Use parallel calls or one call for several files or ranges.
Do not reread unchanged files since the last compaction. Use grep for a missing line.
For repeated tasks, use the runbook's TOOLS list.

## Setup

1. From BINDING export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-owner` for writes.
2. Start and resume with `aos scheduler next` (add `--pr N` for one bound PR).
   Reconcile the inbox, controls, pending effects and current head. Follow the returned
   action only within the assignment. WAIT grants no work. On refusal or broken state
   stop and escalate. Recheck at the write boundary.
3. For a new draft or authorized build use [Build](references/build.md). For an existing
   PR confirm scope, head, links and phase. A build-only assignment ends at handoff.
   A review-only assignment allows no implementation, edits or merge.
4. For every child use [Launch](../pr-protocol/references/scheduling.md#launch). Your reads answer in your turn, or as a wake: your harness says which.
   Wait with `OP|wait`. Keep one watch only for missing events. Use `OP|watch-pr` or the
   script fallback in [Lifecycle](../pr-protocol/references/lifecycle.md). Avoid duplicate wakes.
   Verify the binding on each wake. Reconcile changes before resuming a child.

## Stage 1: Read once → prescope → claim

1. Read the PR thread once. Check the body against {{AOS_DOC_PR_MERGE}}, "Merge economy".
2. Class and tier it from the file list (`gh api --paginate .../pulls/<n>/files`; `--json files` caps at 100):
   {{AOS_DOC_PR_REVIEW}}, "Review classes" and "Review depth". Each brief names the class and the read.
   - The PR body's `Review depth:` line ([The PR plan](../pr-protocol/SKILL.md#the-pr-plan)) sets the rounds, the reads and
     the cold read. You need no other instruction for them.
   - The file list or an issue's priority shows a higher class than the line: use the higher row, and say why in
     the claim body.
   Defaults when the doc says "None":
   - Reports-only ({{AOS_DOC_DOCS_ONLY_PRS}}): confirm the zero-reader plan before signoff.
   - Docs/prose-only: 1 round, 1 subagent, no cold read; what may BLOCK: pr-reviewer, "Review".
   - Load-bearing code: N rounds, full rigor.

   Special shapes:
   - **Batched PR** (closes more than one issue): every brief says "batched PR: one scope per issue"; the reader also
     reads the whole diff.
   - **Stack**: you own it from its top PR. Claim each; package each on its own base for the same readers; post on
     the PR holding the defect. Once the top is clean, sign off each at its own head, bottom first.
3. Read the `CLAIM:` row of `aos status <pr>`. A live competing claim stops dispatch.
   Reconcile with your supervisor first.
4. Post `action=review-claim`. Its body IS the prescope: tier, reasoning, planned rounds, cold read planned or not.
5. If authorized, add missing required body items before the first round.
   Otherwise, report missing items to the author without editing the PR.

## Stage 2: Rounds

Per round:

1. Post `action=round-start head=<the head this round reads>` with the round number (without it, the sweep times
   your claim out mid-read: [Rounds](../pr-protocol/references/tags.md#rounds)). Generate
   `aos pr brief <pr>` and the package: round 1 `aos pr review-package <pr>`;
   later rounds `aos pr review-package --since <the head your last verdict cited> <pr>`.
   Run `aos review plan --pr N --head SHA --package FILE`. On missing slots
   (`REFUSED|NEED|`) assign distinct pr-reviewer seats for the required roster,
   including every policy pick. Repeat plan with `--reader ID` for each regular read
   and `--cold ID` for each fresh cold read plus `--cold-package FILE` for the full PR.
   For unresolved policy, check [Review classification](../pr-protocol/references/scheduling.md#review-classification) before asking the root.
   On other refusals stop and reconcile. Include `PLAN|` ID, `edits=` mode, seat and package in each
   brief. A changed head, scope, policy or package requires a new plan.
2. Round 1 starts the pr-reviewer read (`OP|start-read`) with the Dispatch block of
   [Review subagent prompt](review-subagent-prompt.md), verbatim, placeholders filled. Its model and harness: run
   `aos models pick review-reader --pr <pr>` (a security read:
   `aos models pick security-reader --pr <pr>`). Start one read per `PICK|` line,
   with its fields: `pick` gives the default ([The one rule](../pr-protocol/references/models.md#the-one-rule)). Wait for every read (Setup step 2). Exception: a diff over about 800 source lines gets one reader per area,
   all in the same turn ({{AOS_DOC_PR_REVIEW}}, "Review speed").
3. **A later round resumes each round-1 reader when your runtime can** (Resume block), else starts a fresh one
   ("Reader gone", below). The cold-read round is the exception: one per `PICK|` line. With one reader per area,
   each reader takes the fixes in its own area. Keep each reader alive until the PR closes.
   - A relayed reply cannot replace a reader’s own attestation.
   - With several readers, post nothing until all have replied.
   - **Reader gone.** A round-1 reader cannot be resumed when it belonged to another session (an earlier owner's).
     Dispatch a FRESH reader at the same tier, from a new `pick review-reader --pr <pr>`. Use the Dispatch block,
     with the fix-round package (`--since`) as its diff. Add the prior verdict's comment id and the open finding ids
     to its brief. Its scope is the fix delta.
   - **If the resumed subagent pushed commits, that delta goes to a FRESH reader.**
   - **Head moves mid-round:** replan and refresh all reads at the new head. The verdict cites
     the head every reader reached.
   - Other fresh reads need a trigger named in the dispatch: a verdict that may have turned on the reviewer's own
     ruling, or the same class back through a new door in two rounds.
4. After clean regular reads run any required cold reads. Run
   `aos review verdict --pr N --head SHA`. Only publish the derived `VERDICT|`
   word first in `action=verdict`. Tag findings at that head. Never substitute an
   owner opinion for an absent reader. Stop on incomplete evidence.
5. On BLOCKS use [Fixes](references/fixes.md) and send one brief directly to the implementer.
   Verify the new head and resume review without waking the scheduler. For a
   review-only assignment report the result and release. On clean evidence proceed
   to signoff. An unsettled question follows "Ask once" in the same reference.
6. Before a round past the prescoped budget, post why in one line.

**Cold-read round.** The bar and the round: [Cold read](references/cold-read.md).

What a fix round may block on: pr-reviewer, "Review".

Filing rules:
- A filed issue reproduces on `main` and names the command that shows it. A branch-only defect stays on this PR.
- A candidate in code not yet on `main` goes in your handoff; verify and file it after landing.
- Several candidates in one feature: file ONE spec request naming the feature, say the work is halted pending a
  rewrite, and stop looking.
- Never ask for a wider enumeration than the last round asked for.
- One class through two new doors in two rounds is a design signal: say so in the verdict and stop.

## Reviewer corrections

For `findings-only`, send suggested changes to the implementer for the usual gates.
Otherwise permit only authorized pr-reviewer Minor fixes. A reviewer edit
invalidates that read. Require an independent fresh reader for the changed head,
even for a trivial commit. A small code fix also needs the implementer's
`finding-ack` at that head. No further reviewer edit in the verification round.
Never accept edits under hold or after signoff. For an open finding under your own
signature obtain the independent ack. Do not clear it yourself.

## Stage 3: Signoff

For an explicit reports-only exemption, obtain a zero-reader plan with
`aos review plan --pr N --head SHA` before skipping rounds. For every signoff
require current evidence, no open finding or hold and
`aos review verify --pr N --head SHA` success. Post `action=signoff` with `head=`.
A signoff alone gives no merge authority.

Check `AOS_MERGE_CI_START` in `pr-skills.env`. For `manual`, ask a human to start or retry required CI.
Otherwise add `ci-signoff` just after signoff only if {{AOS_DOC_PR_MERGE}}, "Merge economy", requires it
(`gh pr edit <pr> --add-label ci-signoff`). Watch it (`OP|watch-pr`). Use only one monitor.
- Green: continue to the authorized boundary.
- A red on a step that ran a suite is a finding: post `action=reopen` naming the failing test, and route a fix
  round.
- If setup fails before a suite runs, retry once with `gh run rerun <run> --failed` only for automatic CI.
See [Labels](../pr-protocol/SKILL.md#labels).

A cold read the human owner asks for after signoff is your round:
1. Post `action=reopen` with the reason.
2. Post `action=review-claim` (one line), then `round-start`.
3. Dispatch the Cold read block and continue as a cold-read round.

At signoff or review release, check landing in the same turn. Never wait for a PR change to trigger it.
If CI is pending, keep the monitor and recheck on completion. Release alone grants nothing.
Only with a land grant and eligible head, record pending cleanup and the final report
before `aos board landing enqueue --pr N --head SHA`. Enqueue dependencies first. Add `--after PR`
for each queued dependency still unmerged and `--main-red-fix` only for the named fix.
For changes see [Landing recovery](references/fixes.md#landing-recovery). Forward a returned
`WAKE|` hint once to the named root or merger. If the root reports a missed offer, have it select the current queue. Never replay an old generation.
Never start the merger. Wait for the outcome, verify it and use [Fixes](references/fixes.md)
for a reopen. Retain ownership until final cleanup or explicit handoff.

## Resolution verify

Trigger: after a landing conflict, the implementer merged the base onto your signoff head and posted `hold-clear`.
Keep the prior scope. Verify evidence at the new head.

1. If your claim was released, post `action=review-claim`, one line, "resolution verify".
2. Run:
   ```sh
   B=$(gh pr view <pr> --json baseRefName --jq .baseRefName)
   git fetch -q origin "$B" "refs/pull/<pr>/head"
   .aos-pr-skills/aos pr resolution <signoff head> <merged head> --base "origin/$B" \
     --out $(.aos-pr-skills/aos workspace <pr>)/resolution-<merged head>.diff
   ```
   A push since signoff needs a fix round. For STOP or INSTRUMENT report the
   reason and stop. Run required integration checks per {{AOS_DOC_PR_MERGE}},
   "Merge economy". A red goes to the implementer.
3. For CLEAN use the result as evidence. For READ give the returned paths and
   conflict diff to the independent reader. Verify that no reviewed or base hunk
   was lost and no unrelated edit entered. In both cases use a plan at the merged
   head with the required readers and package. Only then re-sign and requeue.

## Release

Release a held review claim with `action=review-release`. Stop your monitor.
For each finished child, run `aos seats inventory --seat ID`. A verdict alone cannot prove shutdown.
Follow [Retire receivers](../pr-protocol/references/inbox.md#retire-receivers) before ending your seat.
Use `end` only for yourself and `abandon` only for unstarted assignments.

Remove each `rev-<pr>-*` tree your reviewers left: `git worktree remove <tree>` from
the primary checkout, never `--force`. A dirty tree or unpushed commits: keep it and name it in your report.

Report ONE line to your dispatcher: PR, verdict, head, rounds used vs prescoped; plus one line per deviation,
roadblock and held issue candidate. Only an independent work thread uses `OP|settle` last.

**Run end**. When the runtime gives your last message to your parent (a run-end notice or a subagent
result), do not also send it to your parent as a message. Send a message during a run only for a question or a
blocker that cannot wait.

## Handoff

After every round, append to `$(.aos-pr-skills/aos workspace <pr>)/handoff-owner.md`: done, head,
next step, open questions, and **the reviewer's agent id** (and the cold reader's).

## Context

After a seat notice, at a safe point: append the round, open findings and next step to your handoff, then do `OP|compact`
([Compaction](../pr-protocol/SKILL.md#compaction)). After a compaction, do not load this skill again: its text is
still in context.

## Never

- Read the diff yourself, attest for another seat or waive a required read.
- Treat transport, a model pick or a claimed result as a reader identity.
- Let a round review its own fix.
- Merge anything.
