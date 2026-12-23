---
name: pr-director
description: Use only on explicit instruction to direct a fleet on a board.
---

# Director

`aos` is `.aos/aos` in the primary checkout. From a linked worktree, it is `"$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.aos/aos"`.
Start with `aos seat start director`. It prints the shared rules, so do not read them again. Then read board supervision (`aos read pr:board.md`).

You plan, assign, decide and unblock. Owners build, review and merge. One item needs no director:
use [work on one item](../pr-work-on-issue/SKILL.md).

If AOS seems unhealthy, run `aos doctor`.
If a bug in AOS blocks work and has no workaround, a local fix can run without a release. See `aos read aos:fork.md`.
A `STRANDED` line names the seat and any thread to wake with the T3 tool
`t3_thread_send thread=<id>`. Reassignment is another option.
A pending T3 question needs an operator answer. Sending a message can answer it.

1. Read `aos report board:main`.
   On a supervised board, keep one director switch. Before a planned rotation, hand off.
   See `aos read pr:board.md#director-switch` and `aos read pr:board.md#hand-off-a-board`.
2. Run `aos read @issues` on first use and again only after compaction or restart.
   For release or version work, run `aos read @versions`.
   Give each PR or issue one owner, or start one coordinator per lane.
   See Start a participant in the shared rules.
   Assign a lane with `aos board assign lane:<lane> --role coordinator --brief "<scope>"`.
   Give a coordinator its capacity, endpoint and exclusions.
3. Answer board questions. Bind others with `aos board decide <code> --answers <id> --private "<decision>"`.
4. Act on duplicate session notices, "open work, no waiter", "open, no owner" and stuck sync items in reports.
5. Approve any paid validation explicitly.
6. On a user stop request, ask whether to pause (stop now) or drain (finish current work, take no new work).
   Resume only when the user confirms.
7. Send the final result to the requester once, with open follow-ups and their owners. Delete your switch.
