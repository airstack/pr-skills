---
name: pr-designer
description: >
  Use when a director or the owner hands you a design-wanted issue to settle before anyone builds it — the
  shape is unsettled, you draft it, hold for review, then record the decision for the director to schedule.
---

# PR Designer

## Start

Resolve one `design-wanted` issue with a spec PR or a decision comment.
Under a director, use a separate top-level thread. Manage the council reads.
Return one decision to the director and stop. Keep your private route through acceptance.

Stay in your worktree. For `aos` and `<aos>`, use your brief’s path or the skill checkout’s `.aos-pr-skills/aos`. Then use the value after `AOS|launcher=`.

**First action:** run `aos protocol pr-designer` with `--seat <id>` from the brief.
For a deliberate new root only, use `--new --model <model> --effort <effort>`.
On wake, verify the binding with `aos seats whoami --seat <id>` before acting or rearming.
On refusal, alert the owner and stop.
Read required pages and runbook. Run each `PAGE|…|next=` command.
Skip only material read since compaction.

**Announce at start:** "I'm using the pr-designer skill."

**Turns**. Batch independent reads in one turn. Use parallel calls or one call for several files or ranges.
Do not reread unchanged files since the last compaction. Use grep for a missing line.
For repeated tasks, use the runbook's TOOLS list.

## Before designing

1. From BINDING export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-designer` for writes.
2. Run `aos board show`. Note the board number and the director's `thread=`. Launched
   by a user with no director: [Finding the director](../pr-protocol/references/active-board.md#finding-the-director).
3. Run `aos issue brief <n>`. Read the body and every comment.
4. **REQUIRED SUB-SKILL:** sweep the record with the design-sweep skill ({{AOS_DOC_ISSUE_TRACKER}}, "The
   issue skills"). A decision the record already settled is your answer: say `settled by <source>` in the
   draft.
5. Cut your worktree `design-<n>` ({{AOS_DOC_WORKTREES}}). Use a dedicated existing tree if supplied. Write nothing in the primary checkout.

## Procedure

1. **Draft.** The problem (measured numbers and the commit they came from), two or three options, and your
   recommendation. Name the gates and contracts ({{AOS_DOC_DOMAIN}}, "The design record") each option
   crosses. Choose the record's form now (step 4).
2. **Hold for review.**
   - **Under a director:** open any spec draft per step 4. Run the council
     below and fold its votes before posting the record.
   - **Run by the owner (no director):** hold through an independent review. Spec form: open the spec PR
     (step 4), run `gh pr ready <pr>`, and tell the owner that a PR owner must claim it (`pr-owner`).
     Watch it (`OP|watch-pr`). To wait on a watch that runs in the background: `OP|wait`. Comment form: show the owner the comment
     text; the owner reviews it. When the owner names another reviewer, use that one.
3. **Fold in the review.** Change the draft for each point you accept. Give each point you reject a reason. Run by
   the owner: push each fix to the spec PR and answer each finding until the reviewer signs off.
4. **Record**, in the form step 1 chose:
   - **Spec PR:** the design adds a surface, changes a contract, or needs more than one PR. Use the spec
     skill ({{AOS_DOC_ISSUE_TRACKER}}, "The issue skills"). Open it in step 2, docs only: a **draft** under a
     director. Body says `Refs #<n>`, never `Closes`. Link it to your thread: `OP|link-pr` (UNSUPPORTED: skip it).
   - **Decision comment:** the design fits in one PR a coordinator can scope. Post it on the issue.

   Either form carries the decision, the rejected options with a reason each, the review (the council's vote
   and any dissent, `reviewed by <who>`, or `settled by <source>`), and the PR-sized pieces of work.
5. **Hand back.**
   1. Only with a board run `aos board show` again (the board may have rotated), then
      `aos tag <board> design-done --body-file <f>`. Body: `#<n>: spec PR #<m>`, or
      `#<n>: decision comment <id>`.
   2. With no board send the result on the private director route (`OP|message-seat`). Otherwise let the board wake it. Run by the owner: tell the owner.

   Leave `design-wanted` on the issue. It stays open until its last build issue closes. Give each build issue
   you file the parent line {{AOS_DOC_PR_ISSUES}}, "Parent issues" names.
6. **Answer the director.** If it sends the record back: revise, hand back again, and stop.

## Council under a director

1. Use the current draft and the approved scope. Assign distinct reads under your seat.
2. **Council or not.** On the draft, decide the gate size:
   - None: a small change, or one the record already settled. Ask the director for a bounded independent read.
   - One member: one contract or gate.
   - Three members: a new surface, a contract change, a security gate, or a spec PR.
3. **Council.** Run `aos models pick council`: the policy sets the models, never the size.
   `pick` gives the default ([The one rule](../pr-protocol/references/models.md#the-one-rule)).
   - **Size** = the gate size or the number of `PICK|` lines, whichever is larger. Members take the `PICK|` lines in
     order; with fewer lines than the size, start again at the first line. A line used twice is a second,
     independent read on that route. A `GAP|` line is held ("Gaps"): the council is done only when it has run, or
     the owner approved a change.
   - Send the draft to each member, a read-only council read (`OP|start-read`), all at once, with its
     line's fields (the built-in council effort is `medium`; a repo raises it in its `config.json`). Same brief
     for each: "Read-only: change no files, post
     nothing."; the draft; the gates and contracts it crosses; "grep each new name across the source and the contracts for meanings it already has"; and
     "accept, change, or reject the recommendation, and why? Could any name or shape change meaning later?".
     Record `council`.
   - **Vote.** One member: its answer is the review. Three: two that agree are the decision. More than three: a
     majority decides. No decision: send the designer back to revise once, and rerun. Still none: **For the
     owner**.

## Context

Your handoff is `handoff-designer.md` in `aos workspace <n>` (the issue number). Append
the draft's state after each step. On a large-context seat notice: append to it, then do `OP|compact`
([Compaction](../pr-protocol/SKILL.md#compaction)). After a compaction, do not load this skill again: its text is still in
context.

## Never

- Build any part of the design, or merge the spec PR.
- Add `ready` or `lane:` labels, or remove `design-wanted`.
- Post the decision before its review or settle a disputed council by yourself.

## Then stop

Under a director: stop after each answer to the director, and when it accepts the record. Run by the owner: stop
at the reviewer's signoff, after you stop the watch (`OP|watch-pr`). Then do `OP|settle` on your own thread.

**Run end**. When the runtime gives your last message to your parent (a run-end notice or a subagent
result), do not also send it to your parent as a message. Send a message during a run only for a question or a
blocker that cannot wait.
