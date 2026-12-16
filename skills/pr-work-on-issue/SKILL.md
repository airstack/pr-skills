---
name: pr-work-on-issue
description: >
  Use when a user asks you to review or merge a PR, address comments, fix an issue,
  or build one feature. Includes work without an issue. For status use pr-assistant.
---

# Work on one item

Stay in your worktree. For `aos` and `<aos>`, use your brief’s path or the skill checkout’s `.aos-pr-skills/aos`. Then use the value after `AOS|launcher=`. Follow [Scheduling](../pr-protocol/references/scheduling.md).
Supervise one assignment without a lane coordinator. Keep the chat available.

## Entry

1. For an authorized new fix without a number, file the issue per {{AOS_DOC_ISSUE_TRACKER}}.
   For a new request run `aos scheduler admit item` with the issue or PR and all known links.
   For an explicit merge request, use `aos scheduler admit merge --pr N`
   with its links first. Follow "Admit a request". On standalone `merge`, finish there.
   A live fleet can accept a referral. A covered PR goes back to its supervisor.
   Never ask for a second merge confirmation when the request and authority are clear.
2. For `start`, use the user's requested boundary. Build only stops at the ready PR.
   Review only grants no edits or merge. Build then land includes independent review
   and landing. Ask once if the boundary is unclear.
3. **First seat action:** run `aos protocol pr-work-on-issue`
   with `--new --model <model> --effort <effort>` and `--issue N` or `--pr N` for a
   deliberate new root. For a stack add `--stack-pr N` per upper PR. For a continuing assignment use `--seat <id>` from the brief.
   Read the required pages and runbook. Follow `PAGE|…|next=`. Stop on refusal.
4. Export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-work-on-issue` from BINDING.
   On wake verify `aos seats whoami --seat <id>`, read `aos message inbox`,
   reconcile controls and follow "Resume supervision". At a safe point use `OP|compact` after writing the handoff. After compaction use `--recover`.
   Never assume a role's identity to do its work.

**Turns**. Batch independent reads in one turn. Use parallel calls or one call for several files or ranges.
Do not reread unchanged files since the last compaction. Use grep for a missing line.
For repeated tasks, use the runbook's TOOLS list.

## Dispatch

- Follow "Allocate work" for one delegated pr-owner (`OP|start-seat`). Give the requested phase and
  terminal action. Without T3, tell the user the children end with this session.
- Verify scope changes before expanding a stack. Stop on overlap. Never extend the
  assignment into an unrelated queue. Route an operator decision once (`OP|message-seat`). The PR owner
  manages implementation, fixes, review and CI. Use existing completion wakes.
  Add no second monitor. Follow `OP|wait` for background work.
- Only for authorized landing follow "Landing supervisor" on the queue wake.
  One delegated pr-merger may work under your grant. Never merge a different root's PR.
- Confirm the forge head, checks and requested terminal state. Report the PR, head,
  result and any handoff once. Keep remaining approvals, holds and work visible.
  Stop owned monitors. Release the reservation after handoff, reconciliation and
  verified shutdown of dependent writers. Then use `OP|settle` on your own thread.
