---
name: pr-work-on-issue
description: >
  Use for an explicit request to build one fix, work on a named issue or PR, review it
  or land it. Includes a single bug or feature without an issue. Send questions to pr-assistant.
---

# Work on one item

Use `../pr-protocol/scripts/` and `../pr-protocol/references/scheduling.md` (#237).
You supervise one assignment. Keep the chat available. No lane coordinator is needed.

## Entry

1. For an authorized new fix without a number, file the issue per {{AOS_DOC_ISSUE_TRACKER}}.
   For a new request run `aos_scheduler.py admit item` with the issue or PR and all known links.
   For an explicit request to merge an existing PR use `aos_scheduler.py admit merge --pr N`
   with its links first. Follow "Admit a request". On standalone `merge`, finish there.
   A live fleet can accept a referral. A covered PR goes back to its supervisor.
   Never ask for a second merge confirmation when the request and authority are clear.
2. For `start`, use the user's requested boundary. Build only stops at the ready PR.
   Review only grants no edits or merge. Build then land includes independent review
   and landing. Ask once if the boundary is unclear.
3. **First seat action:** run `../pr-protocol/scripts/aos-read-protocol.py pr-work-on-issue`
   with `--new --model <model> --effort <effort>` and `--issue N` or `--pr N` for a
   deliberate new root. For a stack add `--stack-pr N` per upper PR. For a continuing assignment use `--seat <id>` from the brief.
   Read the required pages and runbook. Follow `PAGE|…|next=`. Stop on refusal.
4. Export `AOS_AGENT`, `AOS_EXECUTION` and `AOS_SKILL=pr-work-on-issue` from BINDING.
   On wake verify `aos_seats.py whoami --seat <id>`, read `aos-message.py inbox`,
   reconcile controls and follow "Resume supervision". At a safe point use `OP|compact` after writing the handoff. After compaction use `--recover`.
   Never assume a role's identity to do its work.

**Turns** (#117). Batch independent reads in one turn: parallel tool calls, or one call that reads several files
or ranges. Do not read a file again when it has not changed since your last compaction: keep what you need, or
grep the one line. When a task repeats, use a tool from your runbook's TOOLS list.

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
