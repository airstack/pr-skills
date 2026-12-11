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

Under a director you are its child seat (its `OP|start-seat`). You draft, return the draft, and hold.
The director decides the review, runs any council, and sends you the result. You run no council yourself.

**First action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-designer` and read each file it lists, whole, with
your Read tool: pr-protocol's SKILL.md, your role's references and your runbook (#75). Skip it only when you
read them whole since your last compaction. Scripts: `../pr-protocol/scripts/`.

**Announce at start:** "I'm using the pr-designer skill."

**Turns** (#117). Batch independent reads in one turn: parallel tool calls, or one call that reads several files
or ranges. Do not read a file again when it has not changed since your last compaction: keep what you need, or
grep the one line. When a task repeats, use a tool from your runbook's TOOLS list.

## Before designing

1. Mint the signature `<id>[pr-designer|<model>:<effort>]@<machine>`. Export `AOS_AGENT` and `AOS_SKILL=pr-designer`
   only in a shell call that posts or writes. Under T3, record them once now (`../pr-protocol/scripts/aos_seats.py
   identity set '<signature>' pr-designer`) and leave them out of reads; with no T3, export them in every fleet command
   (pr-protocol SKILL.md, "Script lines", "Identity", #118).
2. Run `../pr-protocol/scripts/board.py show`. Note the board number and the director's `thread=`. Launched
   by a user with no director: `../pr-protocol/references/active-board.md`, "Finding the director".
3. Run `../pr-protocol/scripts/issue-brief.sh <n>`. Read the body and every comment.
4. **REQUIRED SUB-SKILL:** sweep the record with the design-sweep skill ({{AOS_DOC_ISSUE_TRACKER}}, "The
   issue skills"). A decision the record already settled is your answer: say `settled by <source>` in the
   draft.
5. Cut your worktree `design-<n>` ({{AOS_DOC_WORKTREES}}). Under a director, the tree your launch made
   is your worktree: skip this step. Write nothing in the primary checkout.

## Procedure

1. **Draft.** The problem (measured numbers and the commit they came from), two or three options, and your
   recommendation. Name the gates and contracts ({{AOS_DOC_DOMAIN}}, "The design record") each option
   crosses. Choose the record's form now (step 4).
2. **Hold for review.**
   - **Under a director:** spec form: open the spec PR as a **draft** (step 4) and return its number. Comment
     form: return the comment text and post nothing. Then stop. The director sends its review to your thread.
   - **Run by the owner (no director):** hold through an independent review. Spec form: open the spec PR
     (step 4), run `gh pr ready <pr>`, and tell the owner that a review owner must claim it (`pr-review-owner`).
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
   1. Run `board.py show` again (the board may have rotated), then
      `aos-tag.sh <board> design-done --body-file <f>`. Body: `#<n>: spec PR #<m>`, or
      `#<n>: decision comment <id>`.
   2. Under a director: end your turn with the same line as your answer. Run by the owner: tell the owner.

   Leave `design-wanted` on the issue. It stays open until its last build issue closes. Give each build issue
   you file the parent line {{AOS_DOC_PR_ISSUES}}, "Parent issues" names.
6. **Answer the director.** If it sends the record back: revise, hand back again, and stop.

## Context

Your handoff is `handoff-designer.md` in `../pr-protocol/scripts/aos-workspace.sh <n>` (the issue number). Append
the draft's state after each step. On a large-context seat notice: append to it, then do `OP|compact`
(pr-protocol SKILL.md, "Compaction"). After a compaction, do not load this skill again: its text is still in
context (#81).

## Never

- Build any part of the design, or merge the spec PR.
- Add `ready` or `lane:` labels, or remove `design-wanted`.
- Run a council yourself, or post the decision before its review.

## Then stop

Under a director: stop after each answer to the director, and when it accepts the record. Run by the owner: stop
at the reviewer's signoff, after you stop the watch (`OP|watch-pr`). Then do `OP|settle` on your own thread.

**Run end** (#103). When the runtime gives your last message to your parent (a run-end notice or a subagent
result), do not also send it to your parent as a message. Send a message during a run only for a question or a
blocker that cannot wait.
