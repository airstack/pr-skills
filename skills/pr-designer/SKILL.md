---
name: pr-designer
description: >
  Use when a director or the owner hands you a design-wanted issue to settle before anyone builds it — the
  shape is unsettled, you draft it, hold for review, then record the decision for the director to schedule.
---

# PR Designer

## Overview

One `design-wanted` issue in, one design record out: a spec PR, or a decision comment on the issue. Hand it
back to the director and stop.

Under a director use your own top-level thread (#237). Own the council reads and
return one decision to the director. Keep your private route through acceptance.

**First action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-designer` with `--seat <id>` from the brief.
For a deliberate new root only, use `--new --model <model> --effort <effort>`. On a wake verify the binding
with `aos_seats.py whoami --seat <id>` before acting or rearming. On refusal, stop and alert the owner.
Read the loader output: your
required reads and your runbook (#75, #145). On a `PAGE|…|next=` line, run the next command. Skip it only
when you read them since your last compaction. Scripts: `../pr-protocol/scripts/`.

**Announce at start:** "I'm using the pr-designer skill."

**Turns** (#117). Batch independent reads in one turn: parallel tool calls, or one call that reads several files
or ranges. Do not read a file again when it has not changed since your last compaction: keep what you need, or
grep the one line. When a task repeats, use a tool from your runbook's TOOLS list.

## Before designing

1. Use the BINDING line. Export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-designer` for writes (#168).
2. Run `../pr-protocol/scripts/board.py show`. Note the board number and the director's `thread=`. Launched
   by a user with no director: `../pr-protocol/references/active-board.md`, "Finding the director".
3. Run `../pr-protocol/scripts/issue-brief.sh <n>`. Read the body and every comment.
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
   1. Only with a board run `board.py show` again (the board may have rotated), then
      `aos-tag.sh <board> design-done --body-file <f>`. Body: `#<n>: spec PR #<m>`, or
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
3. **Council.** Run `../pr-protocol/scripts/aos-models.py pick council`: the policy sets the models, never the size.
   `pick` gives the default (`../pr-protocol/references/models.md`, "The one rule").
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

Your handoff is `handoff-designer.md` in `../pr-protocol/scripts/aos-workspace.sh <n>` (the issue number). Append
the draft's state after each step. On a large-context seat notice: append to it, then do `OP|compact`
(pr-protocol SKILL.md, "Compaction"). After a compaction, do not load this skill again: its text is still in
context (#81).

## Never

- Build any part of the design, or merge the spec PR.
- Add `ready` or `lane:` labels, or remove `design-wanted`.
- Post the decision before its review or settle a disputed council by yourself.

## Then stop

Under a director: stop after each answer to the director, and when it accepts the record. Run by the owner: stop
at the reviewer's signoff, after you stop the watch (`OP|watch-pr`). Then do `OP|settle` on your own thread.

**Run end** (#103). When the runtime gives your last message to your parent (a run-end notice or a subagent
result), do not also send it to your parent as a message. Send a message during a run only for a question or a
blocker that cannot wait.
