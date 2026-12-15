---
name: pr-owner
description: >
  Use when assigned one PR, reserved issue set or stack by a director, lane or
  work-on-issue root. Drive implementation, independent review, fixes and handoff.
---

# PR Owner

Own the assignment through its requested boundary (#237). The implementer writes
code. Independent pr-reviewer seats read the diff. The root grants landing.
**First action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-owner` with `--seat <id>` from the brief.
Never open a root. On a wake verify the binding
with `aos_seats.py whoami --seat <id>` before acting or rearming. On refusal, stop and alert the owner.
Read the loader output: your
required reads and your runbook (#75, #145). On a `PAGE|…|next=` line, run the next command. Skip it only
when you read them since your last compaction. Scripts: `../pr-protocol/scripts/`.

**Announce at start:** "I'm using the pr-owner skill."

**Turns** (#117). Batch independent reads in one turn: parallel tool calls, or one call that reads several files
or ranges. Do not read a file again when it has not changed since your last compaction: keep what you need, or
grep the one line. When a task repeats, use a tool from your runbook's TOOLS list.

## Setup

1. Use the BINDING line. Export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-owner` for writes (#168).
2. Start and resume with `aos_scheduler.py next` (add `--pr N` for one bound PR).
   Reconcile the inbox, controls, pending effects and current head. Follow the returned
   action only within the assignment. WAIT grants no work. On refusal or broken state
   stop and escalate. Recheck at the write boundary.
3. For a new draft or authorized build use `references/build.md`. For an existing
   PR confirm scope, head, links and phase. A build-only assignment ends at handoff.
   A review-only assignment allows no implementation, edits or merge.
4. For every child use `../pr-protocol/references/scheduling.md`, "Launch". Your reads answer in your turn, or as a wake: your harness says which.
   Wait with `OP|wait`. Keep one watch only for missing events. Use `OP|watch-pr` or the
   script fallback in `../pr-protocol/references/lifecycle.md`. Avoid duplicate wakes.
   Verify the binding on each wake. Reconcile changes before resuming a child.

## Stage 1: Read once → prescope → claim

1. Read the PR thread ONCE.
2. Class and tier it from the file list (`gh api --paginate .../pulls/<n>/files`; `--json files` caps at 100):
   {{AOS_DOC_PR_REVIEW}}, "Review classes" and "Review depth". Each brief names the class and the read.
   - The PR body's `Review depth:` line (`../pr-protocol/SKILL.md`, "The PR plan") sets the rounds, the reads and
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
3. Read the `CLAIM:` row of `../pr-protocol/scripts/aos-status.sh <pr>`. A live competing claim stops dispatch.
   Reconcile with your supervisor first.
4. Post `action=review-claim`. Its body IS the prescope: tier, reasoning, planned rounds, cold read planned or not.

## Stage 2: Rounds

Per round:

1. Post `action=round-start head=<the head this round reads>` with the round number (without it, the sweep times
   your claim out mid-read: `../pr-protocol/references/tags.md`, "Rounds"). Generate
   `../pr-protocol/scripts/pr-brief.sh <pr>` and the package: round 1 `../pr-protocol/scripts/review-package.sh <pr>`;
   later rounds `../pr-protocol/scripts/review-package.sh --since <the head your last verdict cited> <pr>`.
   Run `aos_review.py plan --pr N --head SHA --package FILE`. On missing slots
   (`REFUSED|NEED|`) assign distinct pr-reviewer seats for the required roster,
   including every policy pick. Repeat plan with `--reader ID` for each regular read
   and `--cold ID` for each fresh cold read plus `--cold-package FILE` for the full PR.
   Only the assignment root can classify unresolved prose policy with
   `aos_review.py classify --pr N --head SHA --class CLASS --reads N --cold N`.
   On other refusals stop and reconcile. Include `PLAN|` ID, seat and package in each
   brief. A changed head, scope, policy or package requires a new plan.
2. Round 1 starts the pr-reviewer read (`OP|start-read`) with the Dispatch block of
   `review-subagent-prompt.md`, verbatim, placeholders filled. Its model and harness: run
   `../pr-protocol/scripts/aos-models.py pick review-reader --pr <pr>` (a security read:
   `../pr-protocol/scripts/aos-models.py pick security-reader --pr <pr>`, #113). Start one read per `PICK|` line,
   with its fields: `pick` gives the default (`../pr-protocol/references/models.md`, "The one rule"). Wait for every read (Setup step 2). Exception: a diff over about 800 source lines gets one reader per area,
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
   `aos_review.py verdict --pr N --head SHA`. Only publish the derived `VERDICT|`
   word first in `action=verdict`. Tag findings at that head. Never substitute an
   owner opinion for an absent reader. Stop on incomplete evidence.
5. On BLOCKS use `references/fixes.md` and send one brief directly to the implementer.
   Verify the new head and resume review without waking the scheduler. For a
   review-only assignment report the result and release. On clean evidence proceed
   to signoff. An unsettled question follows "Ask once" in the same reference.
6. Before a round past the prescoped budget, post why in one line.

**Cold-read round.** The bar and the round: `references/cold-read.md`.

What a fix round may block on: pr-reviewer, "Review".

Filing rules:
- A filed issue reproduces on `main` and names the command that shows it. A branch-only defect stays on this PR.
- A candidate in code not yet on `main` goes in your handoff; verify and file it after landing.
- Several candidates in one feature: file ONE spec request naming the feature, say the work is halted pending a
  rewrite, and stop looking.
- Never ask for a wider enumeration than the last round asked for.
- One class through two new doors in two rounds is a design signal: say so in the verdict and stop.

## Reviewer corrections

Permit only pr-reviewer Minor fixes within the authorized scope. A reviewer edit
invalidates that read. Require an independent fresh reader for the changed head,
even for a trivial commit. A small code fix also needs the implementer's
`finding-ack` at that head. No further reviewer edit in the verification round.
Never accept edits under hold or after signoff. For an open finding under your own
signature obtain the independent ack. Do not clear it yourself.

## Stage 3: Signoff

For an explicit reports-only exemption, obtain a zero-reader plan with
`aos_review.py plan --pr N --head SHA` before skipping rounds. For every signoff
require current evidence, no open finding or hold and
`aos_review.py verify --pr N --head SHA` success. Post `action=signoff` with `head=`.
A signoff alone gives no merge authority.

The `ci-signoff` label: when {{AOS_DOC_PR_MERGE}}, "Merge economy", says the PR owner adds it, add it
right after the signoff tag (`gh pr edit <pr> --add-label ci-signoff`). CI then runs on the signoff head while the
PR waits. Watch it (`OP|watch-pr`). Use only one monitor.
- Green: continue to the authorized boundary.
- A red on a step that ran a suite is a finding: post `action=reopen` naming the failing test, and route a fix
  round.
- A red that ran no suite (a setup step): `gh run rerun <run> --failed` once.
With no such rule, never add it (pr-protocol, "Labels").

A cold read the human owner asks for after signoff is your round:
1. Post `action=reopen` with the reason.
2. Post `action=review-claim` (one line), then `round-start`.
3. Dispatch the Cold read block and continue as a cold-read round.

Only with a land grant and eligible head, record pending cleanup and the final report
before `board.py landing enqueue --pr N --head SHA`. Enqueue dependencies first. Add `--after PR`
for each queued dependency still unmerged and `--main-red-fix` only for the named fix.
For changes see `references/fixes.md`, Landing recovery. Forward a returned
`WAKE|` hint once to the named root or merger. Respect the queue's current generation.
Never start the merger. Wait for the outcome, verify it and use `references/fixes.md`
for a reopen. Retain ownership until final cleanup or explicit handoff.

## Resolution verify

Trigger: after a landing conflict, the implementer merged the base onto your signoff head and posted `hold-clear`.
Keep the prior scope. Verify evidence at the new head.

1. If your claim was released, post `action=review-claim`, one line, "resolution verify".
2. Run:
   ```sh
   B=$(gh pr view <pr> --json baseRefName --jq .baseRefName)
   git fetch -q origin "$B" "refs/pull/<pr>/head"
   ../pr-protocol/scripts/resolution-verify.sh <signoff head> <merged head> --base "origin/$B" \
     --out $(../pr-protocol/scripts/aos-workspace.sh <pr>)/resolution-<merged head>.diff
   ```
   A push since signoff needs a fix round. For STOP or INSTRUMENT report the
   reason and stop. Run required integration checks per {{AOS_DOC_PR_MERGE}},
   "Merge economy". A red goes to the implementer.
3. For CLEAN use the result as evidence. For READ give the returned paths and
   conflict diff to the independent reader. Verify that no reviewed or base hunk
   was lost and no unrelated edit entered. In both cases use a plan at the merged
   head with the required readers and package. Only then re-sign and requeue.

## Release

Release a held review claim with `action=review-release`. Stop your monitor and retire finished children. Remove each `rev-<pr>-*` tree your reviewers left: `git worktree remove <tree>` from
the primary checkout, never `--force`. A dirty tree or unpushed commits: keep it and name it in your report.

Report ONE line to your dispatcher: PR, verdict, head, rounds used vs prescoped; plus one line per deviation,
roadblock and held issue candidate. Only an independent work thread uses `OP|settle` last.

**Run end** (#103). When the runtime gives your last message to your parent (a run-end notice or a subagent
result), do not also send it to your parent as a message. Send a message during a run only for a question or a
blocker that cannot wait.

## Handoff

After every round, append to `$(../pr-protocol/scripts/aos-workspace.sh <pr>)/handoff-owner.md`: done, head,
next step, open questions, and **the reviewer's agent id** (and the cold reader's).

## Context

After a seat notice, at a safe point: append the round, open findings and next step to your handoff, then do `OP|compact`
(pr-protocol SKILL.md, "Compaction"). After a compaction, do not load this skill again: its text is
still in context (#81).

## Never

- Read the diff yourself, attest for another seat or waive a required read.
- Treat transport, a model pick or a claimed result as a reader identity.
- Let a round review its own fix.
- Merge anything.
